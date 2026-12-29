"""Scoped local exports; only the independent oracle sees the complete input."""
import base64
import copy
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.formats import cf_records
from crs_tools.exports import export_snapshot
from crs_tools.build import ibcmd_backend
from crs_tools.exports import partial_baseline
from crs_tools.metadata import compiled_graph
from crs_tools.storage import workspace_index
from crs_tools.workspace import partial_delta
from crs_tools.exports import partial_delta_export as scoped
from crs_tools.changes import partial_refresh
from crs_tools.workspace import baseline_publication
from crs_tools.workspace import repository_baseline as baseline
from crs_tools.workspace.environment_export import partial_component
from crs_tools.cache import repository_cache as native
from crs_tools.runtime import resource_limits


class RoleDeltaTests(unittest.TestCase):
    """Use a real fragment and inventory with a simulated failed root export."""

    def setUp(self):
        self.root, self.role, version = (str(uuid.uuid4()) for _ in range(3))
        self.key = self.role + '.0'
        self.path = 'Roles/Reader/Ext/Rights.xml'
        self.objects = {
            self.root: dict(local=version, class_id='root', parent_id=None, externals={}),
            self.role: dict(local=version, class_id='role', parent_id=self.root, externals={self.key: version})}
        self.state = dict(root_id=self.root, objects=self.objects, platform='8.3.27.1936',
                          generation='local', repository_id='test', repository_version=version)
        definition = dict(name='Reader', kind='Role', path='Roles/Reader.xml')
        self.data = dict(root_id=self.root, objects={self.role: dict(definition=definition)},
                         entries={self.key: dict(owner_id=self.role, outputs=[self.path])})
        self.rows = {k: dict(logical_name=k, logical_key=k, part_count=1, disposition='opaque', outputs=[])
                     for k in native.SERVICE | {self.root, self.role, self.key}}
        self.rows[self.role].update(disposition='supported', outputs=[definition['path']])
        self.rows[self.key].update(disposition='supported', outputs=[self.path])
        self.errors = [dict(code='missing_root_descriptor')]

    def export_configuration(self, fragment, target, platform, *, allow_partial, suffix=''):
        self.assertTrue(allow_partial)
        (target / self.path).parent.mkdir(parents=True)
        (target / self.path).write_text('<Rights/>' + suffix, encoding='utf8')
        (target / 'Roles/Reader.xml').write_text(
            f'<MetaDataObject xmlns="{partial_baseline.Q[1:-1]}"><Role uuid="{self.role}">'
            '<Properties><Name>Reader</Name></Properties></Role></MetaDataObject>' + suffix, encoding='utf8')
        size = len(self.rows)
        storage = dict(schema_version=1, logical_entries=size, physical_entries=size, entries=list(self.rows.values()))
        for status in ('supported', 'opaque', 'failed'):
            storage[status] = sum(row['disposition'] == status for row in self.rows.values())
        report = dict(schema_version=1, command='export', ok=False, errors=self.errors,
                      input=str(fragment), output_dir=str(target), export=dict(files_written=2, storage=storage))
        raise scoped.CompilationRejected.from_report(report)

    def read(self, key):
        return None, ('{2,' + self.root + '}').encode() if key == 'root' else b'{1,0}'

    def fragment(self, *extra, result=None):
        with tempfile.TemporaryDirectory() as work:
            return scoped.export_fragment(self, Path(work), self.data, self.state, self.read, self.objects,
                                          set(self.objects), {self.key, *extra}, result=result)

    def test_context_root_may_be_opaque_for_existing_and_new_records(self):
        self.assertEqual(self.fragment(), {self.path: b'<Rights/>'})
        self.data['entries'].clear()
        self.data['objects'].clear()
        view = {}
        self.assertEqual(set(self.fragment(self.role, result=view)), {'Roles/Reader.xml', self.path})
        self.assertEqual(view['entries'][self.key]['owner_id'], self.role)
        self.assertEqual(view['objects'][self.role]['definition']['name'], 'Reader')

    def test_required_root_or_resource_and_other_errors_still_fail(self):
        with self.assertRaises(scoped.CompilationRejected):
            self.fragment(self.root)
        resource = self.root + '.1'
        self.objects[self.root]['externals'][resource] = str(uuid.uuid4())
        with self.assertRaises(scoped.CompilationRejected):
            self.fragment(resource)
        self.errors.append(dict(code='entry_export_failed'))
        with self.assertRaises(scoped.CompilationRejected):
            self.fragment()

    def direct_case(self):
        data = {}
        original = self.fragment(self.role, result=data)
        data['objects'][self.root]['definition'] = dict(kind='Configuration', name='Example', path='Configuration.xml')
        data['cache_index_sha256'] = 'bound'
        raw = ('{10,{1,{{1,' + self.root + ',0,0},{0,' + str(uuid.uuid4()) +
               ',1,' + str(uuid.uuid4()) + ',-1}}},{0},4294967295,1,0,4294967295}').encode()
        prior = dict(entries={key: native.digest(self.read(key)[1]) for key in (self.key, self.role)})
        self.state['entries'] = dict(prior['entries'], **{self.key: native.digest(raw)})
        xml = (b'<Rights xmlns="http://v8.1c.ru/8.2/roles"><setForNewObjects>false</setForNewObjects>'
               b'<setForAttributesByDefault>true</setForAttributesByDefault>'
               b'<independentRightsOfChildObjects>false</independentRightsOfChildObjects>'
               b'<object><name>Configuration.Example</name><right><name>View</name>'
               b'<value>true</value></right></object></Rights>')
        return data, prior, original, raw, xml

    def test_pinned_rights_convert_only_target_and_check_both_sides(self):
        data, prior, original, raw, xml = self.direct_case()

        def new(key):
            return (None, raw) if key == self.key else self.read(key)

        with tempfile.TemporaryDirectory() as work, mock.patch.object(scoped.ibcmd_runtime, 'require'):
            factory = mock.MagicMock()
            driver = factory.return_value.__enter__.return_value
            driver.work = work
            source = Path(work)
            frozen = source / self.path
            frozen.parent.mkdir(parents=True)
            frozen.write_bytes(original[self.path])

            def export(fragment, target, platform, **kwargs):
                self.assertEqual(cf_records.read_cf(fragment)[self.key], raw)
                try:
                    self.export_configuration(fragment, target, platform, **kwargs)
                finally:
                    (target / self.path).write_bytes(xml)

            driver.export_configuration.side_effect = export

            def project():
                return scoped.project(data, self.state, self.objects, self.read, new, {self.key},
                                      dict(ibcmd='test'), source, set(), set(), set(),
                                      compiler_factory=factory, prior=prior)

            self.assertEqual(project(), {self.path: xml})
            driver.export_configuration.assert_called_once()
            for index in (prior, self.state):
                with mock.patch.dict(index['entries'], {self.key: '0' * 64}), self.assertRaisesRegex(
                        ValueError, 'native index'):
                    project()
            frozen.write_bytes(b'<Rights>edited</Rights>')
            with self.assertRaises(ValueError):
                project()
            driver.export_configuration.assert_called_once()
            frozen.write_bytes(original[self.path])
            self.rows[self.key].update(disposition='opaque', outputs=[])
            with self.assertRaises(ValueError):
                project()

    def test_direct_grants_reject_missing_duplicate_or_unverified_targets(self):
        from crs_tools.changes import partial_role_rights as rights
        data, prior, _, raw, xml = self.direct_case()
        expected = rights.direct_targets(data, raw, set())
        self.assertEqual(expected, {'Configuration.Example': 1})
        for candidate in (xml.replace(b'Example', b'Other'), xml.replace(b'true</value>', b'false</value>'),
                          xml.replace(b'</object>', b'<right><name>View</name><value>true</value></right></object>'),
                          xml.replace(b'<right><name>View</name><value>true</value></right>', b'')):
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                rights.verify_direct_export(self.path, candidate, expected)
        self.assertIsNone(rights.direct_targets(data, raw, {self.root}))
        self.assertIsNone(rights.direct_targets(data, raw.replace(b',0,0}', b',0,1}'), set()))
        self.assertIsNone(rights.direct_targets(data, raw.replace(b'{0},4294967295', b'{1},4294967295'), set()))
        prior['entries'][self.role] = 'changed'
        self.assertEqual(scoped._pinned_rights(data, prior, self.state, self.read, self.read,
                                              {self.path: self.key}, {self.key}), {})

    def test_mixed_projection_compares_both_files_before_accepting_target(self):
        data = {}
        original = self.fragment(self.role, result=data)
        updated = {name: raw + b' ' for name, raw in original.items()}
        with tempfile.TemporaryDirectory() as work, mock.patch.object(scoped.ibcmd_runtime, 'require'):
            source = Path(work)
            for name, raw in original.items():
                (source / name).parent.mkdir(parents=True, exist_ok=True)
                (source / name).write_bytes(raw)
            factory = mock.MagicMock()
            driver = factory.return_value.__enter__.return_value
            driver.work = work

            def export(fragment, target, platform, **kwargs):
                suffix = ' ' if driver.export_configuration.call_count == 2 else ''
                self.export_configuration(fragment, target, platform, suffix=suffix, **kwargs)

            driver.export_configuration.side_effect = export

            def project():
                return scoped.project(data, self.state, self.objects, self.read, self.read,
                                      {self.role, self.key}, dict(ibcmd='test'), source,
                                      set(), set(), set(), compiler_factory=factory)

            self.assertEqual(project(), updated)
            driver.export_configuration.reset_mock()
            (source / self.path).write_bytes(updated[self.path])
            data['files'][self.path].update(sha256=native.digest(updated[self.path]), bytes=len(updated[self.path]))
            with self.assertRaisesRegex(scoped.ProjectionError, 'does not reproduce'):
                project()
            driver.export_configuration.assert_called_once()

    def test_missing_root_cannot_hide_invalid_inventory_or_missing_rights(self):
        for key, status in ((self.root, 'supported'), (self.key, 'opaque'), ('version', 'failed')):
            with self.subTest(key=key), mock.patch.dict(self.rows[key], disposition=status, outputs=[]):
                with self.assertRaises(ValueError) as error:
                    self.fragment()
                self.assertNotIsInstance(error.exception, scoped.CompilationRejected)
        self.rows.pop('versions')
        with self.assertRaisesRegex(ValueError, 'incomplete or inconsistent'):
            self.fragment()


class RoleBatchTests(unittest.TestCase):
    def test_unified_when_available_and_split_only_for_capacity(self):
        from crs_tools.changes import partial_cf

        limit = resource_limits.DEFAULTS['read_context_bodies']
        large = set(range(limit + 1))
        related = {'a': {1, 2}, 'b': large, 'c': {2, 3}}

        def resolve(keys):
            return set().union(*(related[k] for k in keys))

        def grouped(budget, keys='cba'):
            def check(selected, bodies):
                budget.require(len(bodies) + len(selected), len(bodies))
            return partial_cf.context_groups(keys, resolve, check)

        with resource_limits.scope({}), mock.patch.object(resource_limits, 'available_memory', return_value=2**30):
            budget = resource_limits.ContextBudget()
            self.assertEqual(grouped(budget), [({'a', 'b', 'c'}, large)])
            budget.capacity = limit + 2
            expected = [({'a', 'c'}, {1, 2, 3}), ({'b'}, large)]
            self.assertEqual(grouped(budget), expected)
            self.assertEqual(grouped(budget, 'abc'), expected)
            budget.capacity -= 1
            with self.assertRaises(resource_limits.ContextCapacityExceeded):
                grouped(budget)
            self.assertEqual(resource_limits.overrides(), {})
        with resource_limits.scope(dict(read_context_bodies=limit)):
            with self.assertRaisesRegex(ValueError, 'read_context_bodies'):
                grouped(resource_limits.ContextBudget())
        broken = mock.Mock(side_effect=partial_cf.ProjectionError('Missing owner'))
        with self.assertRaisesRegex(partial_cf.ProjectionError, 'Missing owner'):
            partial_cf.context_groups('abc', broken, mock.Mock())
        broken.assert_called_once()

    def test_both_versions_keep_inline_provider_and_reject_a_partial_result(self):
        root, service, a, b = [str(uuid.uuid4()) for _ in range(4)]
        objects = {oid: dict(class_id=kind, parent_id=root if oid != root else None,
                             definition=dict(kind=kind, name=name), entries=[oid, oid + '.0'], externals={})
                   for oid, kind, name in [(root, 'Configuration', 'Test'), (service, 'WebService', 'API'),
                                           (a, 'Role', 'First'), (b, 'Role', 'Second')]}
        raw = (b'<Rights xmlns="http://v8.1c.ru/8.2/roles"><object>'
               b'<name>WebService.API.Operation.Read</name></object></Rights>')
        paths = {i + '.0': 'Roles/' + objects[i]['definition']['name'] + '/Ext/Rights.xml' for i in (a, b)}
        entries = {k: dict(owner_id=k[:-2], outputs=[p], status='supported') for k, p in paths.items()}
        files = {p: dict(owner_ids=[k[:-2]], sha256=native.digest(raw)) for k, p in paths.items()}
        data = dict(root_id=root, objects=objects, entries=entries, files=files)
        state = dict(objects=objects, platform='8.3.27.1936')
        old, new = (mock.Mock(return_value=(None, b'')) for _ in range(2))
        calls = []

        def export(driver, folder, basis, state, read, records, bodies, selection, **opts):
            key, = selection
            self.assertEqual(bodies, {root, service, key[:-2]})
            calls.append((read, key))
            return {paths[key]: raw if read is old else raw + b' '}

        with tempfile.TemporaryDirectory() as work, resource_limits.scope(dict(read_context_bodies=3)), \
                mock.patch.object(scoped.ibcmd_runtime, 'require'), \
                mock.patch.object(scoped, 'frozen_bytes', return_value=raw) as frozen, \
                mock.patch.object(scoped, 'export_fragment', side_effect=export) as fragment:
            factory = mock.MagicMock()
            factory.return_value.__enter__.return_value.work = work

            def project():
                return scoped.project(data, state, objects, old, new, set(entries), dict(ibcmd='test'),
                                      None, set(), set(), set(), compiler_factory=factory)

            self.assertEqual(project(), {p: raw + b' ' for p in paths.values()})
            self.assertEqual(calls, [(r, k) for r in (old, new) for k in sorted(entries)])
            self.assertEqual(frozen.call_count, 2)
            fragment.side_effect = [*({paths[k]: raw} for k in sorted(entries)),
                                    {paths[min(entries)]: raw + b' '}, scoped.ProjectionError('last group')]
            with self.assertRaisesRegex(scoped.ProjectionError, 'last group'):
                project()
            files[paths[max(entries)]]['sha256'] = '0' * 64
            fragment.reset_mock()
            fragment.side_effect = export
            with self.assertRaisesRegex(scoped.ProjectionError, 'reproduce'):
                project()
            self.assertEqual(fragment.call_count, 2)
            files[paths[max(entries)]]['sha256'] = native.digest(raw)
            fragment.reset_mock()

            def underestimation(*args, **kwargs):
                if len(args[7]) > 1:
                    raise resource_limits.ContextCapacityExceeded('decoded size')
                return export(*args, **kwargs)

            fragment.side_effect = underestimation
            with resource_limits.scope({}):
                self.assertEqual(project(), {p: raw + b' ' for p in paths.values()})
            self.assertEqual(fragment.call_count, 5)


class SchemaDeltaTests(unittest.TestCase):
    def setUp(self):
        self.root, self.template, self.a, self.b, self.x, self.y = (str(uuid.uuid4()) for _ in range(6))
        self.key = self.template + '.0'
        self.data = dict(root_id=self.root, entries={self.key: dict(owner_id=self.template)}, files={},
                         objects={self.root: dict(definition=None), self.template: dict(
                             parent_id=self.root, definition=dict(kind='Template', path='template.xml'))})
        self.xml = {}
        self.data.update(repository_id=str(uuid.uuid4()), repository_version='v1', cache_generation='gen1', cf_sha256='1'*64)
        self.source = mock.Mock()
        self.source.blob.side_effect = self.xml.__getitem__
        self.store('template.xml', b'<template/>')
        self.declare(self.a, self.x)
        self.declare(self.b, self.y)

    def store(self, path, raw):
        self.xml[path] = raw
        self.data['files'][path] = dict(bytes=len(raw), sha256=scoped.digest(raw))

    def declare(self, oid, identity):
        path = oid + '.xml'
        self.data['objects'][oid] = dict(parent_id=self.root, definition=dict(kind='DefinedType', path=path))
        self.store(path, (f'<MetaDataObject xmlns="{partial_baseline.Q[1:-1]}" xmlns:x="{compiled_graph.XR[1:-1]}">'
                          f'<DefinedType uuid="{oid}"><InternalInfo><x:GeneratedType name="DefinedType.A">'
                          f'<x:TypeId>{identity}</x:TypeId><x:ValueId>{self.b}</x:ValueId></x:GeneratedType>'
                          f'</InternalInfo></DefinedType></MetaDataObject>').encode())

    def stream(self, identity):
        import struct
        core = scoped.schema_content.CORE
        first = (f'<schema xmlns:x="{core}"><x:TypeId>{identity.upper()}</x:TypeId>'
                 f'<TypeId>{uuid.uuid4()}</TypeId><note>{self.y}</note></schema>').encode()
        variant = f'<v><TypeId xmlns="{core}">{identity}</TypeId></v>'.encode()
        return struct.pack('<IIQQ', 0, 1, len(first), len(variant)) + first + variant + b'<layout/>'

    def test_selected_stream_uses_each_side_and_only_the_type_declaration(self):
        for kind, body in [('Template', b'{1,{2,6,{}},0}'), ('CommonTemplate', b'{1,{2,{},6},0}')]:
            with self.subTest(kind=kind):
                objects = {oid: dict(row, class_id='other', externals={})
                           for oid, row in self.data['objects'].items()}
                objects[self.template].update(class_id=scoped.metadata_identifiers.class_id(kind),
                                              externals={self.key:'v'})
                objects[self.a]['externals'][self.a+'.0'] = 'another'
                state = dict(objects=objects, platform='8.3.27.1936')
                def read(identity):
                    values = {self.template: body, self.key: self.stream(identity), self.b: b'owner'}
                    return lambda key: (None, values[key])
                keys = {self.key}
                groups = scoped._projection_groups(self.data, state, objects, read(self.x), read(self.y),
                                                    keys, {}, self.source, set(), set(), set())
                base = {self.template, self.root}
                self.assertEqual(groups, [(keys, base | {self.a}, base | {self.b})])
                self.assertEqual(scoped._fragment_keys(self.data, objects, groups[0][1], keys), keys)
                self.data['cache_index_sha256'] = '1'*64
                with self.assertRaisesRegex(scoped.ProjectionError, 'target schema type owner'):
                    scoped._projection_groups(self.data, state, objects, read(self.x),
                        lambda key: (None, b'changed') if key == self.b else read(self.y)(key),
                        keys, {}, self.source, set(), set(), set())
                self.assertEqual(self.data['type_owners'][self.x], [self.a])

    def test_type_index_is_bound_to_snapshot_and_tracks_added_changed_and_removed_owners(self):
        scoped.rebuild_types(self.data, self.source)
        with tempfile.TemporaryDirectory() as work:
            def snapshot():
                path = Path(work)/'baselines'/uuid.uuid4().hex/workspace_index.XML
                raw = workspace_index.store(path, self.data, inline=True)
                return workspace_index.decode(path, raw, keyed=('objects',))
            before = snapshot()
            other, added = str(uuid.uuid4()), str(uuid.uuid4())
            del self.data['objects'][self.b]
            self.declare(self.a, other)
            self.declare(added, self.x)
            self.data.update(cache_generation='gen2', repository_version='v2')
            changes = {oid+'.xml': self.xml[oid+'.xml'] for oid in (self.a, added)}
            scoped.update_types(self.data, changes)
            after = snapshot()
            with mock.patch.object(scoped, '_read_sources', side_effect=AssertionError):
                self.assertEqual(scoped._type_owners(before, self.source, {self.x}), {self.x: self.a})
                self.assertEqual(scoped._type_owners(after, self.source, {self.x, other}),
                                 {self.x: added, other: self.a})
            self.assertNotIn(self.y, after['type_owners'])
            self.assertEqual(before['type_owners'][self.y], [self.b])
            with self.assertRaisesRegex(ValueError, 'checksum'):
                scoped.update_types(self.data, {self.a+'.xml': b'changed'})

    def test_stale_incomplete_and_duplicate_type_index(self):
        scoped.rebuild_types(self.data, self.source)
        self.data['type_owners'][self.x] = [self.a, self.b]
        with self.assertRaisesRegex(scoped.ProjectionError, 'Ambiguous'):
            scoped._type_owners(self.data, self.source, {self.x})
        for key in ('repository_id', 'root_id', 'cache_generation', 'repository_version', 'cf_sha256'):
            stale = dict(self.data, **{key: 'different'})
            self.assertEqual(scoped._type_owners(stale, self.source, {self.x}), {self.x: self.a})
        del self.data['type_owners'][self.x]
        self.assertEqual(scoped._type_owners(self.data, self.source, {self.x}), {self.x: self.a})

    def test_only_unique_frozen_type_declarations_are_accepted(self):
        with self.assertRaisesRegex(scoped.ProjectionError, 'Missing schema TypeId'):
            scoped._type_owners(self.data, self.source, {self.b})
        self.declare(self.b, self.x)
        with self.assertRaisesRegex(scoped.ProjectionError, 'Ambiguous schema TypeId'):
            scoped._type_owners(self.data, self.source, {self.x})
        self.xml[self.b+'.xml'] += b' '
        with self.assertRaisesRegex(ValueError, 'modified'):
            scoped._type_owners(self.data, self.source, {self.x})

    def test_non_schema_template_does_not_read_external_content(self):
        objects = {self.template:dict(class_id=scoped.metadata_identifiers.class_id('Template'))}
        read = mock.Mock(return_value=(None, b'{1,{2,1,{}},0}'))
        self.assertEqual(scoped._schema_types({self.key}, objects, read), set())
        read.assert_called_once_with(self.template)
        self.assertEqual(scoped._type_owners(self.data, self.source, set()), {})
        self.source.blob.assert_not_called()


class RegisteredNameTests(unittest.TestCase):
    def setUp(self):
        from crs_tools.changes import partial_delta_inventory as inventory
        self.inventory = inventory
        self.root, self.opaque, self.visible = (str(uuid.uuid4()) for _ in range(3))
        self.kind = 'Catalog'
        cls = next(row['item_class_id'] for row in inventory.metadata_structure.profile('Configuration')['collections']
                   if row['xml_name'] == self.kind)
        self.objects = {
            self.root: dict(definition=dict(kind='Configuration',path='Configuration.xml')),
            self.opaque: dict(parent_id=self.root,class_id=cls,definition=None),
            self.visible: dict(parent_id=self.root,class_id=cls,definition=dict(kind=self.kind,name='Visible')),
        }

    def body(self, name, oid=None):
        return ('{3,{1,0,' + (oid or self.opaque) + '},"' + name + '"}').encode()

    def names(self, read):
        return self.inventory.names(self.objects,self.kind,[self.opaque,self.visible],
                                    parent=self.root,read=read)

    def test_root_uses_each_snapshot_only_for_the_opaque_sibling(self):
        original = (f'<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses"><Configuration uuid="{self.root}">'
                    '<ChildObjects>\r\n\t\t\t<Catalog>Скрытый</Catalog>\r\n'
                    '</ChildObjects></Configuration></MetaDataObject>').encode('utf-8-sig')
        source = mock.Mock()
        source.blob.return_value = original
        data = dict(root_id=self.root, objects=self.objects,
                    files={'Configuration.xml':dict(bytes=len(original),sha256=native.digest(original))})
        plan = {self.kind:([self.opaque],[self.visible,self.opaque])}
        before = mock.Mock(return_value=(None,self.body('Скрытый')))
        after = mock.Mock(return_value=(None,self.body('Скрытый')))
        def render():
            return self.inventory.root_xml(source,data,self.objects,plan,read_before=before,read_after=after)
        name, raw = render()
        self.assertEqual(name,'Configuration.xml')
        self.assertEqual(raw,original.replace(b'<Catalog>',b'<Catalog>Visible</Catalog>\r\n\t\t\t<Catalog>'))
        before.assert_called_once_with(self.opaque)
        after.assert_called_once_with(self.opaque)
        self.assertIsNone(self.objects[self.opaque]['definition'])
        after.return_value = (None,self.body('Скрытый',self.visible))
        with self.assertRaisesRegex(ValueError,self.opaque):
            render()
        after.return_value = (None,self.body('Скрытый'))
        before.return_value = (None,self.body('Other'))
        with self.assertRaisesRegex(ValueError,'native order'):
            render()

    def test_nested_form_uses_its_owner_collection_and_registered_uuid(self):
        from crs_tools.metadata.metadata_identifiers import class_id
        self.objects[self.opaque].update(parent_id=self.visible,class_id=class_id('CatalogForm'))
        read = mock.Mock(return_value=(None,self.body('ФормаСписка')))
        names = self.inventory.names(self.objects,'Form',[self.opaque],parent=self.visible,read=read)
        self.assertEqual(names,['ФормаСписка'])
        read.assert_called_once_with(self.opaque)

    def test_ambiguous_invalid_or_missing_native_identity_is_rejected(self):
        valid = self.body('Hidden')
        for raw in (b'{',self.body(''),self.body('Bad/Name'),self.body('Hidden',self.visible),
                    b'{' + valid + b',' + valid + b'}',valid + b'\n' + valid):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError,self.opaque):
                self.names(lambda key:(None,raw))
        with self.assertRaisesRegex(ValueError,self.opaque):
            self.names({}.__getitem__)
        with self.assertRaisesRegex(ValueError,'Duplicate registration'):
            self.names(lambda key:(None,self.body('visible')))

    def test_invalid_registration_or_present_definition_cannot_fall_back(self):
        reader = mock.Mock(side_effect=AssertionError('unexpected native read'))
        original = self.objects[self.opaque]
        for changed in (dict(parent_id=self.visible),dict(class_id='wrong'),dict(definition={}),
                        dict(definition=dict(kind='Document',name='Wrong'))):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError,self.opaque):
                self.objects[self.opaque] = dict(original,**changed)
                self.names(reader)
        self.objects[self.opaque] = original
        with self.assertRaisesRegex(ValueError,self.opaque):
            self.names(None)


class SelectionTests(unittest.TestCase):
    def test_existing_form_only_gains_or_loses_a_verified_module(self):
        oid = str(uuid.uuid4())
        key = oid + '.0'
        base = 'InformationRegisters/Queue/Forms/List/Ext/Form'
        form, module = base + '.xml', base + '/Module.bsl'
        definition = dict(kind='Form', path='InformationRegisters/Queue/Forms/List.xml')
        data = dict(entries={key: dict(owner_id=oid, outputs=[form])}, files={form: {}},
                    objects={oid:dict(definition=definition)})
        empty = lambda k: (None, b'{3,0,""}')
        filled = lambda k: (None, b'{3,0,"code"}')
        left, right = {form:b'xml'}, {form:b'xml', module:b'code'}
        def check(paths, read=filled):
            return scoped._companion_delta(data, {key:dict.fromkeys(paths)}, empty, read, left, right)
        self.assertEqual(check([module, form]), ({module:key}, set()))
        for paths in ([module], [form, module, 'extra'], [form, 'Elsewhere/Module.bsl']):
            with self.assertRaises(scoped.ProjectionError):
                check(paths)
        with self.assertRaises(scoped.ProjectionError):
            check(right, empty)
        with mock.patch.dict(definition,kind='Role'), self.assertRaises(scoped.ProjectionError):
            check(right)
        data['files'][module] = {}
        with self.assertRaisesRegex(scoped.ProjectionError,'Conflicting'):
            check(right)
        data['entries'][key]['outputs'] = list(right)
        def remove(read):
            return scoped._companion_delta(data, {key:{form:{}}}, filled, read, right, left)
        self.assertEqual(remove(empty), ({}, {module}))
        with self.assertRaisesRegex(scoped.ProjectionError,'after ManagedForm'):
            remove(filled)
        del data['files'][module]
        foreign = str(uuid.uuid4())
        data['objects'][foreign] = data['objects'][oid]
        data['entries'][key].update(owner_id=foreign, outputs=[form])
        with self.assertRaisesRegex(scoped.ProjectionError,'owner'):
            check(right)

    def test_help_language_change_requires_exact_native_contents(self):
        oid = str(uuid.uuid4())
        key = oid + '.1'
        path = 'CommonForms/Menu/Ext/Help.xml'
        page = path[:-4] + '/ru.html'
        old = lambda k: (None, b'{5,0}')
        new = lambda k: (None, b'{5,1,"ru",{#base64:YWJj}}')
        before = {path:b'<Help/>'}
        after = {path:b'<Help><Page>ru</Page></Help>',page:b'abc'}
        data = dict(entries={key:dict(owner_id=oid,outputs=[path])},files={path:{}},
                    objects={oid:dict(definition=dict(kind='CommonForm',path='CommonForms/Menu.xml'))})
        def check():
            return scoped._companion_delta(data,{key:dict.fromkeys(after)},old,new,before,after)
        self.assertEqual(check(), ({page:key},set()))
        with mock.patch.dict(after,{page:b'wrong'}), self.assertRaises(scoped.ProjectionError):
            check()
        with mock.patch.dict(after,{'unrelated':b'extra'}), self.assertRaises(scoped.ProjectionError):
            check()

    def test_removing_help_attachment_requires_its_exact_old_bytes(self):
        oid = str(uuid.uuid4())
        key = oid + '.1'
        path = 'CommonForms/Menu/Ext/Help.xml'
        image = path[:-4] + '/_files/icon.png'
        old = lambda k: (None, b'{5,0,1,"icon.png",{#base64:YWJj}}')
        new = lambda k: (None, b'{5,0}')
        before = {path:b'<Help/>', image:b'abc'}
        after = {path:b'<Help/>'}
        data = dict(entries={key:dict(owner_id=oid,outputs=list(before))},files=dict.fromkeys(before),
                    objects={oid:dict(definition=dict(kind='CommonForm',path='CommonForms/Menu.xml'))})
        def check():
            return scoped._companion_delta(data,{key:dict.fromkeys(after)},old,new,before,after)
        self.assertEqual(check(), ({}, {image}))
        with mock.patch.dict(before,{image:b'changed'}), self.assertRaises(scoped.ProjectionError):
            check()

    def test_pinned_rights_projection_requires_an_exact_unchanged_selector(self):
        from crs_tools.workspace import git_baseline
        from crs_tools.changes import partial_role_rights as rights
        from crs_tools.workspace.git_repository import Git
        tag = rights.RIGHTS_TAG[1:-1]
        raw = (f'<Rights xmlns="{tag}"><object><name>Catalog.Items.Attribute.ПолеА</name>'
               '</object></Rights>').encode()
        path = 'Roles/Reader/Ext/Rights.xml'
        edits = {'Catalog.Items.Attribute.ПолеА':'Catalog.Items.Attribute.ПолеБ'}
        key = 'role' + rights.RIGHTS_STREAM
        data = dict(files={path:dict(owner_ids=['role'],bytes=len(raw),sha256=native.digest(raw))},
                    entries={key:dict(outputs=[path],owner_id='role',status='supported')})
        def read(k):
            self.assertEqual(k, key)
            return None,b'original'
        with tempfile.TemporaryDirectory() as work:
            git = Git(Path(work)/'xml.git')
            git.initialize()
            source = git_baseline.Tree(git,git.tree({path:raw}))
            def project(src, new=read):
                return scoped.dependent_files(data, src, edits, {}, set(), read, new)
            expected = raw.replace('ПолеА'.encode(),'ПолеБ'.encode())
            proofs = {}
            self.assertEqual(scoped.dependent_files(data, source, edits, {}, set(), read, read, proofs),
                             {path:expected})
            self.assertEqual(proofs[path], (native.digest(raw), native.digest(expected),
                                             sorted(edits.keys() | set(edits.values()))))
            with self.assertRaisesRegex(ValueError,'role stream'):
                project(source,lambda k:(None,b'changed'))
            other = git_baseline.Tree(git,git.tree({'Other.xml':raw}))
            with self.assertRaisesRegex(ValueError,'Unverified dependency'):
                project(other)
            with self.assertRaisesRegex(ValueError,'Unverified occurrence'):
                rights.project_selectors(raw.replace(b'</object>', '<note>ПолеА</note></object>'.encode()),
                                         edits,{'ПолеА'})

    def test_role_byte_ranges_respect_namespace_collisions_and_xml_boundaries(self):
        from crs_tools.changes import partial_role_rights as rights
        ns = rights.RIGHTS_TAG[1:-1]
        def apply(body, prefix=''):
            raw = (prefix + f'<Rights xmlns="{ns}">' + body + '</Rights>').encode()
            return rights.project_selectors(raw, {'A.X':'A.Y', 'A.Y':'A.Z'}, {'X','Y'})
        first = '<object><name k=">">A.X</name></object>'
        second = '<object><name>A.Y</name></object>'
        raw = apply(first + second)
        self.assertIn((first.replace('A.X','A.Y') + second.replace('A.Y','A.Z')).encode(),raw)
        for bad in [first + first, second + '<object><name>A.Z</name></object>',
                    first + '<!--X-->', first.replace('A.X','<![CDATA[A.X]]>'),
                    first.replace('A.X','A.<x/>X'), first.replace('<object>', '<object xmlns="unknown">'),
                    first[:-1]]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                apply(bad)
        with self.assertRaisesRegex(ValueError,'Unsupported role'):
            apply(first, '<!DOCTYPE Rights>')

    def test_inline_rename_keeps_identity_and_parent(self):
        from xml.etree import ElementTree as ET
        owner, child = str(uuid.uuid4()), str(uuid.uuid4())
        def node(name, identity=child):
            return ET.fromstring(f'<Catalog xmlns="{partial_baseline.Q[1:-1]}" uuid="{owner}">'
                '<Properties><Name>Items</Name></Properties><ChildObjects>'
                f'<Attribute uuid="{identity}"><Properties><Name>{name}</Name></Properties></Attribute>'
                '</ChildObjects></Catalog>')
        data = dict(root_id='root',objects={owner:dict(parent_id='root',definition=dict(kind='Catalog',name='Items'))})
        self.assertEqual(scoped.inline_renames(data,owner,node('Old'),node('New')),
                         {'Catalog.Items.Attribute.Old':'Catalog.Items.Attribute.New'})
        with self.assertRaises(ValueError):
            scoped.inline_renames(data,owner,node('Old'),node('New',str(uuid.uuid4())))

    def test_registration_frontier_and_groups_use_native_bindings_on_each_side(self):
        from crs_tools.changes import partial_delta_inventory as inventory
        from crs_tools.workspace import complete_delta as complete

        def records(child):
            return {'root':dict(parent_id=None, class_id='root', externals={}),
                    'doc':dict(parent_id='root', class_id='doc', externals={'foreign.0':'v'}),
                    child:dict(parent_id='doc', class_id='form', externals={}),
                    child+'child':dict(parent_id=child, class_id='sub', externals={})}

        left, right = records('old'), records('new')
        links = inventory.dependencies(left, right, 'root')
        self.assertEqual(links.parents, {'doc'})
        self.assertEqual(links.groups({'old','foreign.0'}, previous=True),
                         {'old':{'old'}, 'doc':{'foreign.0'}})
        self.assertEqual(links.groups({'doc','foreign.0','newchild'}),
                         {'doc':{'doc','foreign.0'}, 'newchild':{'newchild'}})
        with self.assertRaisesRegex(ValueError, 'Missing native record'):
            links.groups({'old'})
        entries = {key:dict(owner_id=oid) for key,oid in links.before.items()}
        entries['foreign.0']['owner_id'] = 'root'
        with self.assertRaisesRegex(ValueError, 'Invalid source'):
            inventory.dependencies(left, right, 'root', entries)
        right['new']['parent_id'] = 'newchild'
        with self.assertRaisesRegex(ValueError, 'parent chain'):
            inventory.dependencies(left, right, 'root')
        names = {'root':'Configuration.Main', 'doc':'Document.D', 'foreign.0':'Document.D.Module'}
        state = dict(root_id='root', objects=left, entries=dict.fromkeys(names))
        plan = complete._selection(('2', names, dict.fromkeys(names,'v1')),
                                   ('2', names, dict.fromkeys(names,'v1') | {'foreign.0':'v2'}),
                                   state, state)
        self.assertEqual(plan, ({'doc'}, {'foreign.0'}, ['Document.D', 'Document.D.Module']))

    def test_external_record_cannot_change_owner(self):
        from crs_tools.changes import partial_delta_inventory as inventory
        previous = {oid:dict(parent_id='',class_id='class',externals={}) for oid in ('root','old')}
        previous['old']['externals']['stream'] = 'v1'
        current = copy.deepcopy(previous)
        current['root']['externals'] = current['old'].pop('externals')
        current['old']['externals'] = {}
        for remove in (False, True):
            if remove:
                del current['old']
            with self.assertRaisesRegex(ValueError, 'stream ownership'):
                inventory.dependencies(previous, current, 'root')

    def test_compact_root_proves_reorder_with_new_and_existing_collections(self):
        from crs_tools.changes import partial_delta_inventory as inventory
        classes = {r['xml_name']:r['item_class_id'] for r in
                   inventory.metadata_structure.profile('Configuration')['collections']
                   if r['storage']=='stored_name'}
        a,b = classes['Role'],classes['CommonModule']
        left = {a:['r1','r2'],b:['m1','m2']}
        right = {a:['r2','r3','r1'],b:['m2','m1']}
        def records(groups):
            return {key:dict(parent_id='root',class_id=cls) for cls,keys in groups.items() for key in keys}
        def changes(after,compact=True):
            with mock.patch.object(inventory.native_collections,'groups',
                                   side_effect=[('',left,{}),('',after,{})]):
                return inventory.registrations('root','Configuration',b'old',b'new',
                    records(left),records(right),'platform',compact_root=compact)
        plan = changes(right)
        self.assertEqual(plan,{'Role':(left[a],right[a]),'CommonModule':(left[b],right[b])})
        with self.assertRaisesRegex(ValueError,'reorder'):
            changes(right,False)
        for invalid in (['r1','r2'],['r1','r2','r2'],['r1','r2','m1']):
            with self.subTest(invalid=invalid),self.assertRaisesRegex(ValueError,'Incomplete'):
                changes({a:invalid,b:right[b]})

    def test_reorder_within_replaced_membership_uses_both_complete_lists(self):
        from crs_tools.changes import partial_delta_inventory as inventory
        left, right = ['first','old','last'], ['last','new','first']
        self.assertTrue(inventory.reordered(left,right,set(left),set(right)))
        self.assertFalse(inventory.reordered(left,['new','first','last'],set(left),set(right)))
        root = str(uuid.uuid4())
        def declaration(names):
            members = ''.join(f'\t\t\t<Role>{name}</Role>\r\n' for name in names)
            return (f'<MetaDataObject xmlns="{inventory.Q[1:-1]}"><Configuration uuid="{root}">'
                    '<Properties><Name>Test</Name></Properties><ChildObjects>\r\n'
                    + members + '</ChildObjects></Configuration></MetaDataObject>').encode()
        def definitions(names):
            return {key:dict(definition=dict(name=key,kind='Role')) for key in names}
        def project(old, names):
            return inventory.replace_registrations(declaration(old),root,definitions(left),
                                                   definitions(names),{'Role':(left,names)})
        self.assertEqual(project(left,right),declaration(right))
        with self.assertRaisesRegex(ValueError,'native order'):
            project(left[::-1],right)
        with self.assertRaisesRegex(ValueError,'Duplicate registration'):
            project(left,['last','LAST','first'])

    def test_order_only_is_a_registration_without_membership_change(self):
        from crs_tools.changes import partial_delta_inventory as inventory
        cls = next(r['item_class_id'] for r in inventory.metadata_structure.profile('Configuration')['collections']
                   if r['xml_name'] == 'Role')
        records = {key: dict(class_id=cls, parent_id='root', externals={}) for key in ('one', 'two')}
        records['root'] = dict(class_id='root', parent_id=None, externals={})
        self.assertEqual(inventory.dependencies(records, records, 'root').parents, set())
        data = dict(root_id='root', objects={'root': dict(definition=dict(kind='Configuration'))})
        factory = mock.Mock()
        with mock.patch.object(scoped.limits, 'get', return_value=2), \
                mock.patch.object(scoped.native_collections, 'project_root_members', return_value=b'same'), \
                mock.patch.object(scoped.native_collections, 'groups',
                                  side_effect=[('', {cls: ['one', 'two']}, {}), ('', {cls: ['two', 'one']}, {})]), \
                mock.patch.object(inventory, 'root_xml', return_value=('Configuration.xml', b'ordered')) as write:
            result = scoped.project(data, dict(objects=records, platform='platform'), records,
                                    lambda k: (None, b'old'), lambda k: (None, b'new'), {'root'}, {}, None,
                                    set(), set(), set(), compiler_factory=factory)
        self.assertEqual(result, {'Configuration.xml': b'ordered'})
        self.assertEqual(write.call_args.args[3], {'Role': (['one', 'two'], ['two', 'one'])})
        factory.assert_not_called()

    def test_compact_root_cannot_hide_a_property_change_during_reorder(self):
        records = {'doc':dict(parent_id='root'),'module':dict(parent_id='root')}
        with mock.patch.object(scoped.limits,'get',return_value=1), \
                mock.patch.object(scoped.native_collections,'project_root_members',side_effect=[b'a',b'b']), \
                self.assertRaisesRegex(scoped.ProjectionError,'Root properties changed'):
            scoped.project(dict(root_id='root'),dict(objects=records,platform='platform'),records,
                lambda oid:(None,b'old'),lambda oid:(None,b'new'),{'root'},{},None,{'doc'},set(),{'root'}, compiler_factory=ibcmd_backend.Compiler)

    def setUp(self):
        self.data = dict(entries={'a':dict(owner_id='a', status='supported', outputs=['A.xml'])},
                         files={'A.xml':dict(owner_ids=['a'])},
                         objects={'a':dict(entries=['a'], definition={'path':'A.xml'})})

    def test_require_unique_producer_including_outside_selection(self):
        self.assertEqual(scoped.selected_outputs(self.data, {'a'}), {'A.xml':'a'})
        self.data['entries']['other'] = dict(outputs=['A.xml'])
        with self.assertRaisesRegex(ValueError, 'Another native record'):
            scoped.selected_outputs(self.data, {'a'})

    def test_platform_type_sets_do_not_require_a_metadata_owner(self):
        self.data.update(root_id='root')
        self.data['objects']['a'].update(parent_id='root', definition=dict(kind='Catalog',name='Items'))
        types = {'cfg:DynamicList', 'cfg:AnyIBRef', 'cfg:CatalogRef.Items'}
        with mock.patch.object(scoped, 'frozen_bytes', return_value=b'<Form/>'), \
                mock.patch('crs_tools.changes.xml_metadata_references.read', return_value=([], types)):
            self.assertEqual(scoped.providers(self.data, ['A.xml'], None), {'a'})
            types.add('cfg:UnknownPlatformType')
            with self.assertRaisesRegex(ValueError, 'Unsupported metadata reference type'):
                scoped.providers(self.data, ['A.xml'], None)

    def test_generated_type_resolves_xml_class_of_its_owner(self):
        self.data.update(root_id='root')
        self.data['objects']['a'].update(parent_id='root', definition=dict(kind='ChartOfCharacteristicTypes',name='Items'))
        for token in ('cfg:ChartOfCharacteristicTypesRef.Items', 'cfg:Characteristic.Items'):
            with mock.patch('crs_tools.changes.xml_metadata_references.read', return_value=([], {token})):
                self.assertEqual(scoped.xml_providers(self.data,[b'<doc/>']), {'a'})

    def test_decline_incomplete_or_shared_records(self):
        for status in ('opaque', 'failed'):
            self.data['entries']['a']['status'] = status
            with self.assertRaisesRegex(ValueError, 'Missing covered'):
                scoped.selected_outputs(self.data, {'a'})
        self.data['entries']['a']['status'] = 'supported'
        self.data['files']['A.xml']['owner_ids'].append('b')
        with self.assertRaisesRegex(ValueError, 'Ambiguous'):
            scoped.selected_outputs(self.data, {'a'})

    def test_references_from_both_versions_and_nested_owner(self):
        parent, old, new, unused = [str(uuid.uuid4()) for _ in range(4)]
        self.data['root_id'] = 'root'
        self.data['objects']['a']['parent_id'] = parent
        for oid in (parent, old, new, unused):
            self.data['objects'][oid] = dict(parent_id='root')
        read_old = lambda key: (None, old.encode())
        read_new = lambda key: (None, new.upper().encode())
        self.assertEqual(scoped.context(self.data, {'a'}, read_old, read_new),
                         {'a', parent, old, new, 'root'})
        self.data['objects'][parent]['parent_id'] = 'a'
        with self.assertRaisesRegex(ValueError, 'chain'):
            scoped.context(self.data, {'a'}, read_old, read_new)


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class CoveredWorkspaceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.working = self.work / 'working'
        self.cache = native.Cache(self.work / 'cache')
        fixture = Path(__file__).parent / 'fixtures' / 'partial_packet_native.json'
        seed = json.loads(fixture.read_bytes())
        self.base = self.work / 'input.cf'
        self.base.write_bytes(base64.b64decode(seed['source_cf']))
        self.original = cf_records.read_cf(self.base)
        root, records, _ = native.inventory(seed['context'])
        self.platform = seed['platform']
        self.state = dict(repository_id=seed['repository_id'], root_id=root, objects=records,
                          repository_version=seed['repository_version'], platform=self.platform)
        self.repository = mock.Mock()
        self.repository.session.platform = self.platform
        self.repository.repository_id.return_value = seed['repository_id']
        self.params = dict(directory=str(self.working), allow_partial=True)
        self.executable = os.environ['CRS_IBCMD_TEST_EXE']
        self.config = dict(cache_directory=str(self.cache.directory), ibcmd=self.executable)
        self.driver = ibcmd_backend.Compiler(dict(compiler=dict(
            backend='ibcmd', executable=self.executable, base_cf=str(self.base))))
        self.driver.__enter__()
        self.addCleanup(self.driver.__exit__, None, None, None)
        self.form = 'CommonForms/CRSAPI_StartPage/Ext/Form.xml'
        self.module = self.form[:-4] + '/Module.bsl'
        self.content = 'ExchangePlans/CRSFormOwnerExchangePlan/Ext/Content.xml'

    def compile(self, source, edits):
        tree = self.work / uuid.uuid4().hex
        self.driver.execute('cf','export',source,tree,'--platform',self.platform,'--index')
        for path, transform in edits.items():
            dest = tree / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            prior = dest.read_bytes() if dest.exists() else b''
            current = transform(prior)
            self.assertNotEqual(prior, current, path)
            dest.write_bytes(current)
        output = tree.with_suffix('.cf')
        self.driver.execute('cf','load',tree,output,'--base',source,'--platform',self.platform)
        return cf_records.read_cf(output)

    def start(self, with_module=False, *, git_export=None):
        if with_module:
            self.original = self.compile(self.base, {self.module: lambda _: b'// previous\r\n'})
            self.original['versions'] = native.service_versions(self.original, self.state['objects'])
        published = self.cache.publish(self.original, self.state)
        layout = (dict(workspace_layout='git', git_export=git_export) if git_export
                  else dict(working_directory=str(self.working)))
        self.first = baseline.initialize(dict(self.config, executable=self.executable,
            allow_partial=True, generation=published['generation'], **layout))
        self.source = self.cache.directory / 'baselines' / self.first['baseline_id'] / 'xml'
        self.data = partial_baseline.verify(self.source.parent, self.first)
        self.paths = {row['definition']['kind']:row['definition']['path']
                      for row in self.data['objects'].values() if row['definition']}

    def update(self, edits):
        image = self.compile(self.first['base_cf'], edits)
        self.assertEqual(self.original.keys(), image.keys())
        state = copy.deepcopy(self.state)
        state['repository_version'] = str(uuid.uuid4())
        for oid, obj in state['objects'].items():
            if self.original[oid] != image[oid]:
                obj['local'] = str(uuid.uuid4())
            for key in obj['externals']:
                if self.original[key] != image[key]:
                    obj['externals'][key] = str(uuid.uuid4())
        image['versions'] = native.service_versions(image, state['objects'])
        self.next = self.cache.publish(image, state)
        self.repository.session.version.return_value = state['repository_version']

    def refresh(self):
        self.fragments = []
        self.row_inputs = []
        exporter = ibcmd_backend.Compiler.export_configuration
        convert = scoped.partial_rows._convert

        def observe_rows(driver, folder, image, selected, platform):
            self.assertLess(image.keys(), self.original.keys())
            self.row_inputs.append(set(image))
            return convert(driver, folder, image, selected, platform)

        def observe(driver, source, *args, **kwargs):
            self.assertNotIn(Path(source), [Path(self.first['base_cf']), Path(self.next['base_cf'])])
            members = set(cf_records.record_fingerprints(source)[0])
            self.assertLess(members, self.original.keys())
            self.fragments.append(members)
            return exporter(driver, source, *args, **kwargs)

        with mock.patch.object(scoped.partial_rows, '_convert', observe_rows), \
             mock.patch.object(ibcmd_backend.Compiler, 'export_configuration', observe), \
             mock.patch.object(cf_records, 'read_cf', side_effect=AssertionError('Complete decode')), \
             mock.patch.object(native, 'refresh_delta', side_effect=AssertionError('Extra repository request')), \
             mock.patch.object(baseline, 'initialize', side_effect=AssertionError('Full initialization')):
            return baseline.initialize_workspace(self.repository, self.params, self.config)

    def verify(self, result, paths, *, rows=False):
        if rows and scoped.ibcmd_runtime.require(self.executable) == scoped.ibcmd_runtime.SUPPORTED_PREVIEW:
            self.assertEqual(len(self.row_inputs), 1)
            self.assertFalse(self.fragments)
        else:
            self.assertEqual(len(self.fragments), 2)
            self.assertEqual(*self.fragments)
        self.assertTrue(result['incremental'])
        destination = Path(result['baseline_directory'])
        oracle = self.work / 'reference'
        self.driver.export_configuration(self.next['base_cf'], oracle, self.platform, allow_partial=True)
        written = {f.relative_to(oracle).as_posix() for f in oracle.rglob('*') if f.is_file()}
        self.assertEqual(written, self.data['files'].keys())
        self.assertEqual(set(result['changed_files']), set(paths) | {'ConfigDumpInfo.xml'})
        for name in written:
            actual = (destination/name).read_bytes()
            reference = (oracle/name).read_bytes()
            if name == 'ConfigDumpInfo.xml':
                self.assertEqual(export_snapshot.version_map({name:actual}),
                                 export_snapshot.version_map({name:reference}))
            else:
                self.assertEqual(actual, reference, name)
            self.assertEqual(os.path.samefile(destination/name, self.source/name),
                             name not in result['changed_files'], name)
        baseline.read(self.cache.directory, verify_all_files=True)
        self.assertTrue(self.refresh()['reused'])
        self.assertFalse(self.fragments)
        self.assertFalse(self.row_inputs)
        self.repository.context_graph.assert_not_called()

    def unchanged(self):
        self.assertEqual(baseline.read(self.cache.directory)['baseline_id'], self.first['baseline_id'])
        partial_baseline.verify_working_directory(self.source.parent, self.working)
        self.assertEqual(list(self.source.parent.parent.iterdir()), [self.source.parent])

    @staticmethod
    def title(raw):
        return raw.replace(b'<AutoCommandBar ', b'<AutoTitle>false</AutoTitle>\r\n\t<AutoCommandBar ')

    @staticmethod
    def comment(raw):
        return re.sub(b'<Comment(?:/>|>.*?</Comment>)', b'<Comment>Updated</Comment>', raw, count=1)

    def test_each_record_reproduces_its_own_outputs(self):
        self.start()
        state, _, cf = self.cache.load_metadata()
        covered = {key for key, row in self.data['entries'].items() if row['outputs']}
        self.assertEqual(len(covered), 13)
        with cf_records.open_cf_records(cf) as read:
            for key in sorted(covered):
                with self.subTest(key=key), tempfile.TemporaryDirectory(dir=self.work) as work:
                    bodies = scoped.context(self.data, {key}, read, read)
                    outputs = scoped.export_fragment(self.driver, Path(work), self.data, state,
                                                     read, state['objects'], bodies, {key})
                    for name, raw in outputs.items():
                        self.assertEqual(raw, (self.source/name).read_bytes(), name)

    def test_multiple_classes_and_shared_context(self):
        self.start()
        self.assertEqual(len(self.paths), 7)
        edits = {path:self.comment for path in self.paths.values()}
        edits[self.content] = lambda raw: raw.replace(b'>Allow<', b'>Deny<')
        edits[self.form] = self.title
        self.update(edits)
        result = self.refresh()
        self.assertEqual(set(result['updated_files']), {'Configuration.xml','ConfigDumpInfo.xml'})
        self.assertFalse(os.path.samefile(self.working/'Configuration.xml', Path(result['baseline_directory'])/'Configuration.xml'))
        self.verify(result, edits)

    def test_exchange_plan_requires_named_references(self):
        self.start()
        edits = {self.content:lambda raw:raw.replace(b'>Allow<', b'>Deny<')}
        self.update(edits)
        owner, = self.data['files'][self.content]['owner_ids']
        with mock.patch.object(scoped, 'context', return_value={self.state['root_id'], owner}), \
                mock.patch.object(scoped,'providers',return_value=set()):
            with self.assertRaises(partial_delta.UnsupportedDelta) as caught:
                self.refresh()
            self.assertIn('reproduce', str(caught.exception))
        self.unchanged()
        result = self.refresh()
        for kind in ('Document', 'Catalog'):
            provider, = self.data['files'][self.paths[kind]]['owner_ids']
            self.assertIn(provider, self.fragments[0])
        self.verify(result, edits)

    def test_form_gains_first_module_and_reproduces_complete_export(self):
        self.start()
        self.assertNotIn(self.module, self.data['files'])
        self.update({self.module: lambda _: b'// new\r\n'})
        result = self.refresh()
        self.assertIn(self.module, result['changed_files'])
        rows = self.assert_oracle(result)
        self.assertEqual(rows['files'][self.module]['owner_ids'], rows['files'][self.form]['owner_ids'])
        self.assertFalse((self.source/self.module).exists())

    def test_form_loses_only_module_and_reproduces_complete_export(self):
        self.start(with_module=True)
        oid, = self.data['files'][self.module]['owner_ids']
        key, = [k for k in self.data['objects'][oid]['entries']
                if self.module in self.data['entries'][k]['outputs']]
        image = self.original.copy()
        text = scoped.export_coverage._form_module(image[key]).encode()
        self.assertTrue(text)
        self.assertEqual(image[key].count(text), 1)
        image[key] = image[key].replace(text, b'')
        with mock.patch.object(self, 'compile', return_value=image):
            self.update({})
        result = self.refresh()
        self.assertTrue(result['incremental'])
        self.assertIn(self.module, result['changed_files'])
        self.assertNotIn(self.form, result['changed_files'])
        self.assertTrue((self.source/self.module).exists())
        rows = self.assert_oracle(result)
        self.assertNotIn(self.module, rows['files'])
        self.assertEqual(rows['entries'][key]['outputs'], [self.form])
        self.assertTrue(self.refresh()['reused'])

    def test_form_layout_and_module(self):
        self.start(with_module=True)
        edits = {self.form:self.title, self.module:lambda _:b'// after\r\n'}
        self.update(edits)
        self.verify(self.refresh(), edits, rows=True)

    def test_form_layout_only_keeps_existing_module(self):
        self.start(with_module=True)
        self.update({self.form:self.title})
        self.verify(self.refresh(), [self.form], rows=True)

    def test_unrelated_records_stay_out_and_local_edit_blocks_publication(self):
        self.start()
        name = self.paths['Document']
        self.update({name:self.comment})
        (self.working/name).parent.mkdir(parents=True, exist_ok=True)
        (self.working/name).write_bytes(b'local edits')
        with self.assertRaises(partial_refresh.WorkspaceConflict):
            self.refresh()
        self.unchanged()
        self.assertEqual((self.working/name).read_bytes(), b'local edits')
        self.assertEqual(len((self.fragments or self.row_inputs)[0]), len(native.SERVICE)+2)

    def test_context_limit_stops_before_export(self):
        self.start()
        self.update({self.paths['Document']:self.comment})
        with resource_limits.scope(dict(read_context_bodies=1)), self.assertRaises(partial_delta.UnsupportedDelta):
            self.refresh()
        self.assertFalse(self.fragments)
        self.unchanged()

    def test_mismatched_target_output_rejected(self):
        self.start()
        self.update({self.paths['Document']:self.comment})
        coverage = partial_baseline.coverage
        convert = scoped.partial_rows._convert

        def missing(*args):
            report, target = convert(*args)
            (target / self.paths['Document']).unlink()
            return report, target

        def drift(*a, **kw):
            result = coverage(*a, **kw)
            if len(self.fragments) == 2:
                oid, = self.data['files'][self.paths['Document']]['owner_ids']
                result['entries'][oid]['outputs'].append('Another.xml')
            return result
        with mock.patch.object(scoped.partial_rows, '_convert', side_effect=missing), \
                mock.patch.object(partial_baseline,'coverage',side_effect=drift), self.assertRaises(partial_delta.UnsupportedDelta) as caught:
            self.refresh()
        for piece in ('after', self.paths['Document'], self.state['repository_version'],
                      self.repository.session.version.return_value):
            self.assertIn(piece, str(caught.exception))
        self.assertEqual(len(self.fragments), 2)
        self.unchanged()

    def structural_pair(self, *, git_export=None):
        # Remove unrelated resources referring to the form before making the fixture.
        from crs_tools.metadata import native_collections
        root = self.state['root_id']
        for k in self.state['objects'][root]['externals']:
            del self.original[k]
        self.state['objects'][root]['externals'] = {}
        self.original['versions'] = native.service_versions(self.original,self.state['objects'])
        self.start(git_export=git_export)
        self.small = copy.deepcopy(self.state)
        image = self.original.copy()
        form_id, = self.data['files'][self.form]['owner_ids']
        record = self.small['objects'].pop(form_id)
        for k in (form_id,*record['externals']):
            del image[k]
        image[root] = native_collections.project_root_members(
            image[root],root,self.platform,self.small['objects'])
        self.small['objects'][root]['local'] = str(uuid.uuid4())
        self.small['repository_version'] = str(uuid.uuid4())
        image['versions'] = native.service_versions(image,self.small['objects'])
        self.next = self.cache.publish(image,self.small)
        self.repository.session.version.return_value = self.small['repository_version']
        return form_id

    def assert_oracle(self, result, projection=None):
        oracle = self.work / uuid.uuid4().hex
        self.driver.export_configuration(self.next['base_cf'],oracle,self.platform,allow_partial=True)
        folder = self.cache.directory / 'baselines' / result['baseline_id']
        target = projection or folder / 'xml'
        rows = partial_baseline.verify(folder, result, all_files=True)
        self.assertEqual(len(rows['files']), result['file_count'])
        self.assertEqual(len(rows['objects']), result['object_count'])
        self.assertEqual(set(rows['files']), {p.relative_to(oracle).as_posix() for p in oracle.rglob('*') if p.is_file()})
        for name in rows['files']:
            reference,actual = (oracle/name).read_bytes(), (target/name).read_bytes()
            if name == 'ConfigDumpInfo.xml':
                self.assertEqual(export_snapshot.version_map({name:reference}),export_snapshot.version_map({name:actual}))
            else:
                self.assertEqual(reference,actual,name)
        return rows

    def test_git_structural_delta_preserves_conflict_and_replays_both_trees(self):
        from crs_tools.workspace import sync as agent_sync
        from crs_tools.agent import cli as agent_cli
        from crs_tools.workspace import environment_snapshot as snapshot
        from crs_tools.workspace import environment_sources
        from crs_tools.workspace import git_baseline
        from crs_tools.workspace.git_repository import Git

        cache = self.cache.directory
        src = self.work/'src'
        sync = dict(environment='test', git_directory=self.work/'xml.git', source_directory=src)
        endpoint = 'tcp://localhost/test'
        sync.update(components={'src/cf':'test'}, document=dict(repositories={
            'test':dict(url=endpoint, platform=self.platform)}))
        self.config['environment_sync'] = sync
        oid = self.structural_pair(git_export=sync)
        git = Git(sync['git_directory'], 'storage/test')

        def publish(number, *, evidence=None):
            header = baseline.header(cache)
            def probe(profile, prior):
                return dict(number=number, repository_id=header['repository_id'],
                            repository_version=header['repository_version'])
            def export(row, folder):
                return partial_component(cache/'baselines'/header['baseline_id'], binding=header,
                    profile='test', endpoint=endpoint, number=number), {}
            pin = header if evidence is None else dict(header, git_xml=dict(header['git_xml'], removal_sha256=evidence))
            return agent_sync.synchronize(sync, dict(dry_run=False, commit_mode='combined'), probe, export, agent_cli.CLIError,
                                          prepare_main=lambda target:pin)

        environment_sources.refresh(sync, self.config, publish(1))
        first = git_baseline.Source(baseline.header(cache))
        original = first.blob(self.form)
        local = src/'cf'/self.form
        self.assertEqual(local.read_bytes(), original)
        local.write_bytes(b'local edits')
        drop = baseline.initialize_workspace(self.repository, {}, self.config)
        self.assertIn(self.form, drop['changed_files'])
        head = git.head()
        # A newer version arrives after staging, before publication.
        self.small['repository_version'] = str(uuid.uuid4())
        self.next = self.cache.publish(cf_records.read_cf(self.next['base_cf']), self.small)
        self.repository.session.version.return_value = self.small['repository_version']

        def pending_trees():
            return git.execute('for-each-ref', '--format=%(refname)', 'refs/crs/xml-trees/').stdout.decode().splitlines()

        original_ref = 'refs/crs/xml-trees/' + drop['baseline_id']
        self.assertEqual(pending_trees(), [original_ref])
        stale = baseline.header(cache)
        stale['git_xml'].pop('removal_sha256')
        before = partial_baseline.verify(cache/'baselines'/stale['baseline_id'], stale)['files']
        with self.assertRaisesRegex(ValueError, 'Invalid pending deletion evidence'):
            git_baseline._publication_base(stale, before, before, set())
        with mock.patch.object(baseline_publication, 'publish', side_effect=OSError('pointer failed')), \
                self.assertRaisesRegex(OSError, 'pointer failed'):
            baseline.initialize_workspace(self.repository, {}, self.config)
        self.assertEqual(pending_trees(), [original_ref])
        newer = baseline.initialize_workspace(self.repository, {}, self.config)
        self.assertEqual(pending_trees(), ['refs/crs/xml-trees/' + newer['baseline_id']])
        self.assertEqual(newer['changed_files'], [])
        with self.assertRaisesRegex(ValueError, 'confirmed deletion'):
            publish(3, evidence=drop['git_xml']['removal_sha256'])
        self.assertEqual(git.head(), head)
        pending = publish(3)
        self.assertEqual(pending['resumed_components'], ['src/cf'])
        with self.assertRaisesRegex(ValueError, 'edited RLM file'):
            environment_sources.refresh(sync, self.config, pending)
        self.assertEqual(local.read_bytes(), b'local edits')
        self.assertEqual(json.loads((src/'.crs-sources.json').read_bytes())['status'], 'pending')
        local.write_bytes(original)
        report = environment_sources.refresh(sync, self.config, pending)
        deleted = baseline.header(cache)
        self.assertFalse(local.exists())
        self.assertNotIn(oid, self.assert_oracle(deleted, src/'cf')['objects'])
        missing = self.data['files'].keys() - git.files(pending['commit']+':src/cf').keys()
        self.assertIn(self.form, missing)
        self.assertEqual(report['path_counts']['src/cf']['removed'], len(missing))

        self.next = self.cache.publish(self.original, self.state)
        self.repository.session.version.return_value = self.state['repository_version']
        add = baseline.initialize_workspace(self.repository, {}, self.config)
        self.assertIn(self.form, add['changed_files'])
        report = environment_sources.refresh(sync, self.config, publish(4))
        self.assertEqual(report['path_counts']['src/cf']['added'], len(missing))
        self.assertIn(oid, self.assert_oracle(baseline.header(cache), src/'cf')['objects'])
        self.assertEqual(first.blob(self.form), original)
        self.assertNotIn(self.form, git_baseline.Source(deleted).inventory())
        self.assertEqual(pending_trees(), [])
        self.assertFalse((cache/'baselines').exists())

    def test_existing_owner_loses_and_regains_one_command_stream(self):
        self.start()
        oid, = [oid for oid, row in self.data['objects'].items() if row['definition']['kind']=='Catalog']
        key, sibling = sorted(self.state['objects'][oid]['externals'])
        reduced = copy.deepcopy(self.state)
        reduced['repository_version'] = str(uuid.uuid4())
        del reduced['objects'][oid]['externals'][key]
        image = self.original.copy()
        del image[key]
        image['versions'] = native.service_versions(image, reduced['objects'])
        for content, state in ((image, reduced), (self.original, self.state)):
            self.next = self.cache.publish(content, state)
            self.repository.session.version.return_value = state['repository_version']
            result = baseline.initialize_workspace(self.repository, self.params, self.config)
            rows = self.assert_oracle(result)
            expected = state['objects'][oid]['externals']
            self.assertEqual(rows['objects'][oid]['entries'], [oid] + sorted(expected))
            self.assertEqual(rows['entries'][sibling], self.data['entries'][sibling])
            self.assertEqual(key in rows['entries'], key in expected)
            self.assertEqual(rows['objects'][oid]['representation'], 'exported')

    def test_remove_restore_and_add_from_two_indexed_generations(self):
        oid = self.structural_pair()
        local = self.working / self.form
        local.parent.mkdir(parents=True)
        local.write_bytes((self.source/self.form).read_bytes())
        hashed = []
        digest = resource_limits.file_digest
        def monitored(path,*a,**kw):
            if Path(path).name == 'base.cf':
                hashed.append(path)
            return digest(path,*a,**kw)
        with mock.patch.object(resource_limits,'file_digest',monitored), \
                mock.patch.object(cf_records,'record_fingerprints',side_effect=AssertionError('Rebuilt complete index')):
            drop = baseline.initialize_workspace(self.repository,self.params,self.config)
        self.assertEqual(len(hashed),2)
        self.assertEqual(len(set(hashed)),2)
        self.assertFalse(local.exists())
        self.assertTrue((self.source/self.form).is_file())
        self.assertNotIn(oid,self.assert_oracle(drop)['objects'])
        self.assertIn(self.form,drop['changed_files'])
        self.next = self.cache.publish(self.original,self.state)
        self.repository.session.version.return_value = self.state['repository_version']
        add = baseline.initialize_workspace(self.repository,self.params,self.config)
        self.assertIn(oid,self.assert_oracle(add)['objects'])
        self.assertFalse(local.exists())
        self.assertIn(self.form,add['changed_files'])
        self.assertTrue(baseline.initialize_workspace(self.repository,self.params,self.config)['reused'])

    def test_removal_preserves_local_edits_and_reverts_failed_publication(self):
        self.structural_pair()
        local = self.working / self.form
        local.parent.mkdir(parents=True)
        local.write_bytes(b'local edits')
        with self.assertRaises(partial_refresh.WorkspaceConflict):
            baseline.initialize_workspace(self.repository,self.params,self.config)
        self.assertEqual(local.read_bytes(),b'local edits')
        self.unchanged()
        original = (self.source/self.form).read_bytes()
        local.write_bytes(original)
        with mock.patch.object(baseline_publication, 'publish',side_effect=OSError('publication failed')), self.assertRaises(OSError):
            baseline.initialize_workspace(self.repository,self.params,self.config)
        self.assertEqual(local.read_bytes(),original)
        self.unchanged()

    def test_tampered_old_index_cannot_hide_entry_changes(self):
        self.start()
        self.update({self.paths['Document']:self.comment})
        index = Path(self.first['base_cf']).with_name('repository-state.json')
        index.write_bytes(index.read_bytes()+b' ')
        with self.assertRaises(partial_delta.UnsupportedDelta) as caught:
            self.refresh()
        self.assertIn('index was modified',str(caught.exception.__cause__))
        self.unchanged()

    def test_digest_is_only_reused_inside_operation_and_rechecks_file_identity(self):
        with mock.patch.object(resource_limits,'file_digest',wraps=resource_limits.file_digest) as checked:
            with native.verified_generations() as verify:
                first = native.cf_digest(self.base)
                self.assertEqual(native.cf_digest(self.base),first)
                self.assertEqual(checked.call_count,1)
                self.base.write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError,'generation changed'):
                    verify()
                with self.assertRaisesRegex(ValueError,'generation changed'):
                    native.cf_digest(self.base)
            self.assertNotEqual(native.cf_digest(self.base),first)
            self.assertEqual(checked.call_count,2)

    def test_new_path_cannot_replace_a_local_file(self):
        self.structural_pair()
        baseline.initialize_workspace(self.repository,self.params,self.config)
        self.next = self.cache.publish(self.original,self.state)
        self.repository.session.version.return_value = self.state['repository_version']
        local = self.working / self.form
        local.parent.mkdir(parents=True)
        local.write_bytes(b'created locally')
        with self.assertRaises(partial_refresh.WorkspaceConflict):
            baseline.initialize_workspace(self.repository,self.params,self.config)
        self.assertEqual(local.read_bytes(),b'created locally')

    def test_compact_registration_round_trip_preserves_original_bytes(self):
        from crs_tools.changes import partial_delta_inventory as inventory
        self.start()
        root = self.state['root_id']
        oid, = self.data['files'][self.paths['Document']]['owner_ids']
        new = str(uuid.uuid4())
        target = dict(self.data['objects'])
        target[new] = dict(definition=dict(name='AnotherDocument',kind='Document'))
        name, raw = inventory.root_xml(self.source,self.data,target,{'Document':([oid],[new,oid])})
        self.assertIn(b'<Document>AnotherDocument</Document>',raw)
        intermediate = self.work/'middle'
        intermediate.mkdir()
        (intermediate/name).write_bytes(raw)
        middle = dict(self.data,objects=target,files={name:dict(bytes=len(raw),sha256=native.digest(raw))})
        _, restored = inventory.root_xml(intermediate,middle,self.data['objects'],{'Document':([new,oid],[oid])})
        self.assertEqual(restored,(self.source/name).read_bytes())
        with self.assertRaisesRegex(ValueError,'native order'):
            inventory.root_xml(intermediate,middle,self.data['objects'],{'Document':([oid,new],[oid])})

    def test_nested_registration_must_match_native_and_xml_children(self):
        from crs_tools.changes import partial_delta_inventory as inventory
        objects = {'parent':dict(parent_id='root',definition=dict(kind='DataProcessor',path='P.xml')),
                   'child':dict(parent_id='parent',class_id='class',definition=dict(kind='Form',name='Main'))}
        xml = b'<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses"><DataProcessor uuid="parent"><ChildObjects><Form>Main</Form></ChildObjects></DataProcessor></MetaDataObject>'
        def check(value):
            inventory.verify_subtrees(objects,set(objects),lambda key:(None,b''),objects,{'P.xml':value},self.platform)
        with mock.patch.object(inventory.native_collections,'groups',return_value=('',{'class':['child']},{})):
            check(xml)
            with self.assertRaisesRegex(ValueError,'native order'):
                check(xml.replace(b'Main',b'Other'))
        with mock.patch.object(inventory.native_collections,'groups',return_value=('',{},{})):
            with self.assertRaisesRegex(ValueError,'nested registration'):
                check(xml)
