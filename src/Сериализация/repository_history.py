"""Version history and addressed historical snapshots for the direct package."""

import base64
import binascii
from pathlib import Path
import tempfile
from uuid import uuid4
from xml.etree import ElementTree as ET

from direct_packet_graph import description, guid, require
from native_metadata import ZERO
from repository_connection import RepositorySession
from repository_commit_rpc import label_params
from repository_objects import Q, RepositoryObjects, _description, _element, _value, encoded_snapshot, numeric_field


VERSION_LIST = 'DevDepot_devDepotVersions'
VERSION_OBJECTS = 'DevDepot_versionObjects'
OBJECT_FILTER_MASK = 4
DIFF_FIELDS = {'Имя': 'name', 'ИдентификаторКласса': 'class_id', 'Позиция': 'pos',
               'ИдентификаторРодителя': 'parent_id', 'ИдентификаторВладельца': 'owner_id'}


class HistoryStateError(ValueError):
    def __init__(self, message, code='history_changed'):
        super().__init__(message)
        self.code = code


def version_identities(rows, *, last, first=1):
    versions = {}
    for row in rows:
        number = row['number']
        if first <= number <= last:
            identifier = guid(row['id'])
            if number in versions or identifier == ZERO:
                raise HistoryStateError('The repository returned an ambiguous version identity', 'invalid_history')
            versions[number] = identifier
    return versions


def version_filter(root, number=-1, *, only_labels=False, object_id=None):
    group = _element(root, 'filter')
    for key, arg in (
        ('mask', OBJECT_FILTER_MASK if object_id is not None else 0),
        ('beginDate', '0001-01-01T00:00:00'), ('endDate', '0001-01-01T00:00:00'),
        ('beginVerNum', number), ('endVerNum', number), ('userIDs', None), ('objRefs', None),
        ('recursive', 'false'), ('labels', 'true'), ('onlyLabels', 'true' if only_labels else 'false'),
        ('configVersion', ''), ('externals', None), ('noExternals', None),
    ):
        if key == 'objRefs' and object_id is not None:
            _value(_element(group, key), 'value', guid(object_id))
        elif arg is None:
            _element(group, key)
        else:
            _value(group, key, arg)


def checked_root(root):
    for node in root.iter():
        if node.tag in (Q + 'exc', Q + 'exception', Q + 'call_exception'):
            value = (node.get('value') or node.text or '').strip()
            if value:
                try:
                    value = base64.b64decode(value, validate=True).decode('utf-8-sig')
                except (binascii.Error, UnicodeError):
                    pass
                raise ValueError(value)
    if root.tag != Q + 'call_return' or any(n.get('value') not in ('true', '1') for n in root.findall(Q + 'ok')):
        raise ValueError('Сервер отклонил запрос.')
    return root


def attributes(node, *, include_file=True):
    result = {}
    for child in node:
        key = child.tag.removeprefix(Q)
        if key in ('verNum', 'cvermajor', 'cverminor'):
            if key in result:
                raise ValueError('Duplicate history number')
            result[key] = numeric_field(child)
        elif 'value' in child.attrib:
            result[key] = child.get('value')
    comment = node.find(Q + 'comment')
    if comment is not None:
        result['comment'] = comment.text or ''
    file_node = node.find(Q + 'file')
    if include_file and file_node is not None:
        result['file'] = file_value(file_node)
    return result


def file_value(node):
    fields = {}
    if node.attrib:
        fields['_Атрибуты'] = node.attrib
    children = [(child.tag.rsplit('}', 1)[-1], file_value(child)) for child in node]
    if children:
        elements = dict(children)
        fields['_Элементы'] = (elements if len(elements) == len(children)
                                else [{key: value} for key, value in children])
    text = (node.text or '') if not children else ''.join([node.text or '', *(child.tail or '' for child in node)])
    if text.strip():
        fields['_Значение'] = text
    if len(fields) == 1:
        for key in ('_Значение', '_Элементы'):
            if key in fields:
                return fields[key]
    return fields or None


def version_record(info, labels):
    return dict(id=info['versionID'], number=int(info['verNum']), date=info['date'], user=info['userID'],
                version=info['code'], internal='.'.join(info['cver' + part] for part in ('major', 'minor')),
                platform='.'.join(info['pver' + part] for part in ('major', 'minor', 'build', 'revis')),
                comment=info.get('comment'), file=info.get('file'),
                labels=[dict(name=row['name'], comment=row.get('comment') or '', date=row['date'],
                             user=row['userID'], number=int(row['verNum'])) for row in labels])


def parse_versions(root, number=None, *, include_file=True):
    groups = checked_root(root).findall(Q + 'versions')
    require(len(groups) == 1, 'Сервер не вернул список версий.')
    result = []
    for row in groups[0].findall(f'{Q}value/{Q}second'):
        info = row.findall(Q + 'info')
        require(len(info) == 1, 'В записи истории нужен один элемент info версии.')
        values = attributes(info[0], include_file=include_file)
        if number is None or int(values['verNum']) == number:
            record = version_record(values, [attributes(label, include_file=False) for label in row.findall(Q + 'label')])
            if not include_file:
                del record['file']
            result.append(record)
    return result


def parse_objects(root):
    return [_description(row, allow_deleted=True) for group in checked_root(root)
            for row in group.findall(Q + 'value') if row.find(f'{Q}second/{Q}info') is not None]


def change(after, before=None):
    if after['deleted']:
        require(before is not None, 'Для удаления не найдено предыдущее описание объекта.')
        require(not before['deleted'], 'Повторное удаление объекта в истории.')
        operation = 'Удаление'
    else:
        operation = 'Создание' if before is None or before['deleted'] else 'Изменение'
    left = before if before is not None and not before['deleted'] else {}
    right = after if not after['deleted'] else {}
    fields = [dict(Свойство=label, До=left.get(field), После=right.get(field))
              for label, field in DIFF_FIELDS.items() if left.get(field) != right.get(field)]
    return dict(action=operation, before=before, after=after, fields=fields)


class History:
    def __init__(self, session, work):
        self.repository = RepositoryObjects(session, work)
        self.headers = {}
        self.snapshots = {}
        self.plans = {}
        self.platform = session.platform

    def response(self, method, params, *, bind=True):
        path = self.repository._xml(method, params, authenticated=bind)
        return ET.parse(path).getroot()

    def supports_object_filter(self):
        # A false negative would hide an edit or deletion. Only narrow the scan
        # on a build verified against the full CF and CFE change lists.
        return self.platform == '8.5.1.1529'

    def versions(self, number=None, *, only_labels=False, include_file=True, candidate_object=None):
        if number is not None:
            require(type(number) is int and number > 0, 'Нужен положительный целый номер версии метки.')
        require(type(only_labels) is bool, 'Нужен булев фильтр меток.')
        selector = candidate_object if self.supports_object_filter() else None
        root = self.response(VERSION_LIST, lambda p: version_filter(
            p, -1 if number is None else number, only_labels=only_labels, object_id=selector), bind=False)
        return parse_versions(root, number, include_file=include_file)

    def check_version_identities(self, expected, *, last, first=1, candidate_object=None):
        number = first if first == last and candidate_object is None else None
        rows = self.versions(number, include_file=False, candidate_object=candidate_object)
        current = version_identities(rows, first=first, last=last)
        if current != expected:
            raise HistoryStateError('The selected version history changed during the read')

    def objects(self, number, *, cache=True):
        require(type(number) is int and number >= 0, 'Номер версии должен быть целым неотрицательным числом.')
        if number in self.headers:
            return self.headers[number]
        rows = parse_objects(self.response(VERSION_OBJECTS, lambda p: _value(p, 'verNum', number)))
        if cache:
            self.headers[number] = rows
        return rows

    def labels(self, name, number):
        require(isinstance(name, str) and name.strip(), 'Нужно непустое имя метки.')
        return [label for row in self.versions(number, only_labels=True)
                for label in row['labels'] if label['name'].lower() == name.lower()]

    def set_label(self, number, name, comment, expected_comment):
        require(type(number) is int and number > 0, 'Нужен положительный целый номер версии метки.')
        require(isinstance(comment, str), 'Нужен строковый комментарий метки.')
        require(isinstance(name, str) and name.strip(), 'Нужно непустое имя метки.')
        before = self.versions(number, include_file=False)
        require(len(before) == 1, 'Не найдена конкретная версия для метки.')
        require(expected_comment is None or before[0]['comment'] == expected_comment,
                'Комментарий помещения не совпадает с одобренным.')
        labels = before[0]['labels']

        if labels:
            require(len(labels) == 1 and (labels[0]['number'], labels[0]['name'], labels[0]['comment'])
                    == (number, name, comment),
                    'Метка уже существует; перенос и замена требуют отдельного решения.')
            return labels[0]
        return self.write_and_verify_label(number, name, comment, before[0])

    def write_and_verify_label(self, number, name, comment, before):
        """Set a label after the caller has verified the target version and label state."""
        expected_id = guid(before['id'])
        checked_root(self.response('DevDepot_createVersionLabel', lambda p: label_params(p, number, name, comment)))
        labels = self.labels_after_write(number, expected_id, before['comment'])
        require(len(labels) == 1, 'Не подтверждена единственная метка после записи; повторная отправка запрещена.')
        require((labels[0]['number'], labels[0]['name'], labels[0]['comment']) == (number, name, comment),
                'Содержимое метки не подтверждено; повторная отправка запрещена.')
        return labels[0]

    def remove_and_verify_label(self, number, before):
        """Remove the label after the caller has approved the selected version."""
        expected_id = guid(before['id'])
        checked_root(self.response('DevDepot_removeVersionLabel', lambda p: _value(p, 'verNum', number)))
        require(not self.labels_after_write(number, expected_id, before['comment']),
                'Удаление метки не подтверждено; повторная отправка запрещена.')

    def labels_after_write(self, number, expected_id, expected_comment):
        after = self.versions(number, include_file=False)
        require(len(after) == 1, 'Версия метки не подтверждена после записи.')
        require(guid(after[0]['id']) == expected_id,
                'UUID версии изменился; повторная отправка метки запрещена.')
        require(after[0]['comment'] == expected_comment,
                'Комментарий помещения изменился; повторная отправка метки запрещена.')
        return after[0]['labels']

    def snapshot(self, row, version=None, *, with_streams, selected=None):
        import object_changes

        description(row)
        require(type(with_streams) is bool, 'Нужен булев признак получения потоков.')
        if version is None:
            version = self.repository.session.version()
        oid = guid(row['id'])

        def fetch(streams, complete=False):
            path = self.repository.work / (uuid4().hex + '.bin')
            try:
                index = self.repository._receive_snapshots(path, [(row, streams)], version)
                raw = encoded_snapshot(index)
                report = object_changes.stream_manifest(dict(object_id=oid, snapshot=raw, complete=complete))
                require(report['original'] == row['original'].lower()[:len(report['original'])]
                        and report['local'] == row['local'].lower()[:len(report['local'])],
                        'Исторический снимок не соответствует хешам описания объекта.')
                if streams:
                    received=index.entries[oid][1][3]
                    revisions={item['name']:item['version'] for item in report['streams']}
                    require(received.keys()==dict(streams).keys()
                            and all(revisions.get(name)==token for name,token in streams),
                            'Исторический снимок не соответствует выбранным версиям потоков.')
                return raw, report['streams']
            finally:
                path.unlink(missing_ok=True)

        raw, manifest = fetch(())
        if with_streams:
            streams = {item['name']: item['version'] for item in manifest}
            requested = streams.keys() if selected is None else selected
            require(set(requested) <= streams.keys(), 'Выбранный внешний поток отсутствует в текущем снимке.')
            if requested:
                raw, _ = fetch([(name,streams[name]) for name in sorted(requested)], complete=selected is None)
            elif selected is None:
                object_changes.stream_manifest(dict(object_id=oid, snapshot=raw, complete=True))
        return dict(snapshot=raw, version=version)

    @staticmethod
    def key(row):
        return row['id'], row['version'], row['own_version']

    def cached(self, row, client_version=None):
        key = self.key(row)
        if key not in self.snapshots:
            self.snapshots[key] = self.snapshot(row, client_version, with_streams=True)['snapshot']
        return self.snapshots[key]

    def description_at(self, oid, boundary, numbers, *, required=True, cache=True):
        row = self.descriptions_at((oid,), boundary, numbers, cache=cache).get(oid)
        if required:
            require(row is not None, 'Не найдено историческое описание родителя объекта на выбранный момент.')
        return row

    def descriptions_at(self, object_ids, boundary, numbers, *, cache=True, include_deleted=False):
        pending = set(object_ids)
        found = {}
        for number in numbers:
            if not pending:
                break
            if number > boundary:
                continue
            seen = set()
            for row in self.objects(number, cache=cache):
                oid = row['id']
                if oid in pending:
                    require(oid not in seen, 'Повторный UUID объекта в версии.')
                    seen.add(oid)
                    if include_deleted or not row['deleted']:
                        found[oid] = row
            pending.difference_update(seen)
        return found

    def view_context(self, row, boundary, numbers, *, client_version=None, declaration_children=False):
        import metadata_identifiers
        import native_predefined_reader
        import object_xml_changes

        descriptions, bodies, snapshots = {}, {}, []
        declaration_context = {}
        owners = {row['id']}

        def remember(item):
            descriptions[item['id']] = {key: item[key] for key in ('class_id', 'parent_id', 'name')}

        def add(item):
            chain = set()
            while True:
                oid = item['id']
                require(oid not in chain and len(chain) < 256, 'Циклическая или слишком глубокая цепочка родителей снимка.')
                if oid in bodies:
                    break
                require(len(bodies) < 4096, 'Слишком большой контекст исторического объекта.')
                chain.add(oid)
                bodies[oid] = item
                remember(item)
                snapshots.append(self.cached(item, client_version))
                if item['parent_id'] == ZERO:
                    break
                item = self.description_at(item['parent_id'], boundary, numbers)

        add(row)
        pending = list(bodies)
        seen = set(pending)
        for oid in pending:
            item = bodies[oid]
            key = self.key(item)
            if key not in self.plans:
                self.plans[key] = object_xml_changes.read_context(dict(
                    object_id=oid, snapshot=self.cached(item, client_version), platform=self.platform))
            plan = self.plans[key]
            for collection in plan['collections']:
                for child in collection['ids']:
                    entry = self.description_at(child, boundary, numbers)
                    require(entry['parent_id'] == oid and entry['class_id'] == collection['class_id'],
                            'Дочерний объект не соответствует нативной коллекции.')
                    remember(entry)
                    if oid in owners and item['parent_id'] != ZERO:
                        owners.add(child)
                        add(entry)
                    elif declaration_children and collection['tag'] in ('Form','Template'):
                        declaration_context[child]=entry
            for ref in plan['references']:
                if ref not in bodies:
                    entry = self.description_at(ref, boundary, numbers, required=False)
                    if entry is not None:
                        add(entry)
            providers=set(plan.get('predefined_resource_dependencies',()))-bodies.keys()
            if providers:
                classes={metadata_identifiers.class_id(kind) for kind in native_predefined_reader.FAMILIES}
                for entry in self.descriptions_at(providers,boundary,numbers).values():
                    if entry['class_id'] in classes:add(entry)
            pending.extend(key for key in bodies if key not in seen)
            seen.update(bodies)
        extra=declaration_context.keys()-bodies.keys()
        require(len(extra)+len(bodies)<=4096, 'Слишком большой контекст исторического объекта.')
        for oid in sorted(extra):
            item=declaration_context[oid]
            payload=self.snapshots.get(self.key(item))
            if payload is None:payload=self.snapshot(item,client_version,with_streams=False)['snapshot']
            snapshots.append(payload)
        return dict(snapshots=snapshots, descriptions=descriptions)

    def compare_object(self, oid, before, after, format, *, executable=None):
        last = max(before, after)
        versions = version_identities(self.versions(include_file=False), last=last)
        endpoints = {}
        for side, boundary in (('before', before), ('after', after)):
            require(boundary in versions, 'Historical comparison version is missing')
            endpoints[side] = dict(number=boundary, id=versions[boundary], object=None)
        numbers = sorted(versions, reverse=True)
        pending = set(endpoints)
        for number in numbers:
            eligible = {side for side in pending if number <= endpoints[side]['number']}
            if not eligible:
                continue
            matches = [row for row in self.objects(number, cache=False) if row['id'] == oid]
            require(len(matches) <= 1, 'Duplicate object UUID in a historical version')
            if matches:
                for side in eligible:
                    endpoints[side]['object'] = None if matches[0]['deleted'] else matches[0]
                pending -= eligible
                if not pending:
                    break

        old, new = endpoints['before']['object'], endpoints['after']['object']
        if old == new:
            action = 'unchanged' if old else 'absent'
        else:
            action = 'added' if old is None else 'removed' if new is None else 'modified'
        content = self.compare_content(oid, before, after, old, new, numbers, format, executable=executable)
        self.check_version_identities(versions, last=last)
        return dict(object_id=oid, **endpoints, action=action, **content)

    def compare_content(self, oid, before, after, old, new, numbers, format, *, executable=None,
                        client_version=None, include_payloads=False):
        import object_changes

        result = dict(representation=format, status='available')
        items = 'streams' if format == 'native' else 'files'
        if old == new:
            return dict(result, **{items: []}, content_changed=False)

        if client_version is None:
            client_version = self.repository.session.version()
        request = dict(object_id=oid, include_payloads=include_payloads)
        for side, number, row in (('before', before, old), ('after', after, new)):
            if row is not None:
                request[side] = (self.cached(row, client_version) if format == 'native' else
                                 self.view_context(row, number, numbers, client_version=client_version))
        if format == 'native':
            streams = object_changes.compare(request)['streams']
            return dict(result, streams=streams, content_changed=bool(streams))
        import object_xml_changes

        comparison = object_xml_changes.compare(dict(request, executable=executable, platform=self.platform))
        if comparison['status'] != 'available':
            return dict(result, **{key: comparison[key] for key in ('status', 'side', 'reason')},
                        content_changed=None)
        return dict(result, files=comparison['files'], content_changed=bool(comparison['files']))

    def changes(self, version, *, content, executable=None):
        if content:
            import object_changes
            if executable is not None:
                import object_xml_changes
        require(type(version) is int and version > 0, 'Номер версии должен быть положительным целым числом.')
        require(type(content) is bool, 'ПолучатьСодержимое должно быть булевым значением.')
        numbers = sorted({row['number'] for row in self.versions()}, reverse=True)
        require(version in numbers, 'Версия хранилища не найдена.')
        current = self.objects(version)
        missing = {row['id'] for row in current}
        require(len(current) == len(missing), 'Повторный UUID объекта в версии.')
        previous = {}
        for number in numbers:
            if not missing:
                break
            if number < version:
                for row in self.objects(number):
                    if row['id'] in missing:
                        previous[row['id']] = row
                        missing.remove(row['id'])
        result = []
        for row in current:
            item = change(row, previous.get(row['id']))
            if content:
                native_request = dict(object_id=row['id'])
                xml_request = dict(object_id=row['id'], executable=executable, platform=self.platform)
                for side, boundary in (('before', version - 1), ('after', version)):
                    side_row = item[side]
                    if side_row is not None and not side_row['deleted']:
                        native_request[side] = self.cached(side_row)
                        if executable is not None:
                            xml_request[side] = self.view_context(side_row, boundary, numbers)
                item['content'] = dict(ok=True, **object_changes.compare(native_request))
                if executable is not None:
                    item['representation'] = dict(ok=True, **object_xml_changes.compare(xml_request))
            result.append(item)
        return result


def run(data):
    mode = data['mode']
    if mode == 'history-change':
        return change(data['after'], data.get('before'))
    if mode == 'history-version-record':
        return version_record(data['info'], data['labels'])
    if mode == 'history-parse-objects':
        return dict(objects=parse_objects(ET.fromstring(data['xml'])))
    args = data['connection']
    session = RepositorySession.from_password_digest(args['url'], args['alias'], args['platform'],
                                                     args['user'], args['digest'], 580)
    with tempfile.TemporaryDirectory(prefix='crs-history-') as work:
        history = History(session, Path(work))
        if mode == 'history-versions':
            return dict(versions=history.versions(data.get('number'), only_labels=data['only_labels']))
        if mode == 'history-objects':
            return dict(objects=history.objects(data['number']))
        if mode == 'history-labels':
            return dict(labels=history.labels(data['name'], data.get('number')))
        if mode == 'history-set-label':
            return dict(label=history.set_label(data['number'], data['name'], data['comment'], data.get('expected_comment')))
        if mode == 'history-snapshot':
            return history.snapshot(data['object'], data.get('version'), with_streams=data['with_streams'],
                                    selected=data.get('selected'))
        if mode == 'history-changes':
            return dict(changes=history.changes(data['number'], content=data['content'],
                                                executable=data.get('executable')))
    raise ValueError('Unknown history operation')
