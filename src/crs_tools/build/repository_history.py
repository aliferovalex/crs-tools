"""Historical comparisons and XML context for the direct package."""
from pathlib import Path
import tempfile
from xml.etree import ElementTree as ET

from crs_tools.changes.direct_packet_graph import require
from crs_tools.changes.native_history import History as NativeHistory, change, parse_objects, version_identities, version_record
from crs_tools.formats.native_metadata import ZERO
from crs_tools.repository.repository_connection import RepositorySession


class History(NativeHistory):
    def __init__(self, session, work):
        super().__init__(session, work)
        self.plans = {}

    def view_context(self, row, boundary, numbers, *, client_version=None, declaration_children=False):
        from crs_tools.metadata import metadata_identifiers
        from crs_tools.metadata import native_predefined_reader
        from crs_tools.exports import object_xml_changes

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
        from crs_tools.changes import object_changes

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
            streams = object_changes.compare(request, module_diffs=True)['streams']
            return dict(result, streams=streams, content_changed=bool(streams))
        from crs_tools.exports import object_xml_changes

        comparison = object_xml_changes.compare(dict(request, executable=executable, platform=self.platform))
        if comparison['status'] != 'available':
            return dict(result, **{key: comparison[key] for key in ('status', 'side', 'reason')},
                        content_changed=None)
        return dict(result, files=comparison['files'], content_changed=bool(comparison['files']))

    def changes(self, version, *, content, executable=None):
        if content:
            from crs_tools.changes import object_changes
            if executable is not None:
                from crs_tools.exports import object_xml_changes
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
