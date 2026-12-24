"""Repository versions, labels and native snapshots without XML comparison."""

from contextlib import contextmanager
from contextvars import ContextVar
from uuid import uuid4
from xml.etree import ElementTree as ET

from crs_tools.changes.direct_packet_graph import description, guid, require
from crs_tools.formats.native_metadata import ZERO
from crs_tools.repository.repository_commit_rpc import label_params
from crs_tools.repository.repository_objects import Q, RepositoryObjects, checked_root, _description, _element, _value, encoded_snapshot, numeric_field


VERSION_LIST = 'DevDepot_devDepotVersions'
VERSION_OBJECTS = 'DevDepot_versionObjects'
VERSION_RANGE_MASK = 1
OBJECT_FILTER_MASK = 4
_preview = ContextVar('checked_workspace_versions', default=None)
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


@contextmanager
def version_scope():
    """Keep only verified UUID/number pairs until this synchronization finishes."""
    token = _preview.set({})
    try:
        yield
    finally:
        _preview.reset(token)


def remember_versions(repository, platform, head, identities):
    scope = _preview.get()
    if scope is not None:
        numbers = {oid: number for number, oid in identities.items()}
        if len(numbers) != len(identities):
            raise HistoryStateError('Ambiguous repository version identity', 'invalid_history')
        scope[repository, platform, head] = numbers


def preview_numbers(binding):
    scope = _preview.get()
    if not scope:
        return {}
    return scope.get((binding['repository_id'], binding['platform'], binding['repository_version']), {})


def version_filter(root, number=-1, *, only_labels=False, object_id=None, since=None):
    if since is not None:
        require(type(since) is int and since > 0 and number in (-1, since)
                and object_id is None and not only_labels, 'Неверная граница истории версий.')
    mask = VERSION_RANGE_MASK if since is not None else (OBJECT_FILTER_MASK if object_id is not None else 0)
    group = _element(root, 'filter')
    for key, arg in (
        ('mask', mask),
        ('beginDate', '0001-01-01T00:00:00'), ('endDate', '0001-01-01T00:00:00'),
        ('beginVerNum', since if since is not None else number), ('endVerNum', number),
        ('userIDs', None), ('objRefs', None),
        ('recursive', 'false'), ('labels', 'true'), ('onlyLabels', 'true' if only_labels else 'false'),
        ('configVersion', ''), ('externals', None), ('noExternals', None),
    ):
        if key == 'objRefs' and object_id is not None:
            _value(_element(group, key), 'value', guid(object_id))
        elif arg is None:
            _element(group, key)
        else:
            _value(group, key, arg)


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
        self.platform = session.platform

    def response(self, method, params, *, bind=True):
        path = self.repository._xml(method, params, authenticated=bind)
        return ET.parse(path).getroot()

    def supports_object_filter(self):
        # A false negative would hide an edit or deletion. Only narrow the scan
        # on a build verified against the full CF and CFE change lists.
        return self.platform == '8.5.1.1529'

    def versions(self, number=None, *, only_labels=False, include_file=True, candidate_object=None, since=None):
        if number is not None:
            require(type(number) is int and number > 0, 'Нужен положительный целый номер версии метки.')
        require(type(only_labels) is bool, 'Нужен булев фильтр меток.')
        selector = candidate_object if self.supports_object_filter() else None
        root = self.response(VERSION_LIST, lambda p: version_filter(
            p, -1 if number is None else number, only_labels=only_labels, object_id=selector, since=since), bind=False)
        return parse_versions(root, number, include_file=include_file)

    def check_version_identities(self, expected, *, last, first=1, candidate_object=None):
        number = first if first == last and candidate_object is None else None
        rows = self.versions(number, include_file=False, candidate_object=candidate_object, since=number)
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
        from crs_tools.changes import object_changes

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
