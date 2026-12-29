"""Type ownership on complete Git baselines uses the normal workspace SQLite blocks."""
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from crs_tools.compiler import export_xml
from crs_tools.exports import complete_types as types, partial_baseline as partial
from crs_tools.formats import xml_namespaces
from crs_tools.storage import workspace_index
from crs_tools.workspace import baseline_reader


def uid():
    return str(uuid4())


def xml(oid, token):
    generated = (f'<xr:GeneratedType name="CatalogRef.A"><xr:TypeId>{token}</xr:TypeId>'
                 '</xr:GeneratedType>') if token else ''
    return (f'<MetaDataObject xmlns="{xml_namespaces.MD}" xmlns:xr="{xml_namespaces.READABLE}">'
            f'<Catalog uuid="{oid}"><Properties><Name>A</Name></Properties>'
            f'<InternalInfo>{generated}</InternalInfo></Catalog></MetaDataObject>').encode()


class CompleteTypes(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.a, self.b, self.x, self.y = (uid() for _ in range(4))
        self.pin = dict(kind='complete', repository_id=uid(), repository_version=uid(), root_id=uid(),
                        cache_generation=uuid4().hex, cache_index_sha256='1'*64, platform='8.3.25.1445',
                        baseline_id=uuid4().hex, cf_sha256=None,
                        git_xml=dict(environment='dev', tree='2'*40, index_sha256='3'*64))
        self.folder = self.root/'baselines'/self.pin['baseline_id']
        self.idx = {self.x:[self.a], self.y:[self.b]}

    def test_initial_and_legacy_declarations_match(self):
        data = xml(self.a, self.x)
        _, node = export_xml.declaration(data.decode())
        initial = types.from_records({self.a:dict(node=node)})
        self.assertEqual(initial, {self.x:[self.a]})
        parsed = types.Declarations({self.a:dict(externals={})})
        parsed.collect('Catalogs/A.xml', data)
        self.assertEqual(initial, partial.replace_types({}, {self.a}, parsed.types))
        self.assertFalse(types.declaration('Catalogs/A/Forms/B/Ext/Form.xml'))
        self.assertTrue(types.declaration('Catalogs/Ext/Forms/B.xml'))
        self.assertFalse(types.declaration('ConfigDumpInfo.xml'))
        self.assertFalse(types.declaration('CommonModules/C/Ext/Module.bsl'))

    def test_delta_rejects_reassigned_existing_stream(self):
        prior = dict(type_owners={}, objects={}, entries={self.x:dict(owner_id=self.a, outputs=[])})
        state = dict(objects={self.a:dict(externals={}), self.b:dict(externals={self.x:uid()})})
        with self.assertRaisesRegex(ValueError, 'stream owner'):
            types.advance(None, prior, state, {}, {})

    def test_inventory_preserves_multiple_partial_claims(self):
        from crs_tools.exports import xml_inventory
        native = {oid:dict(local=uid(), class_id=uid(), parent_id=self.pin['root_id'], externals={})
                  for oid in (self.a, self.b)}
        entries = {oid:dict(owner_id=oid, outputs=['A.xml'], status='supported') for oid in native}
        objects = xml_inventory.build(native, entries, {}, {'A.xml':{}})
        self.assertEqual(objects['files']['A.xml']['owner_ids'], sorted(native))
        native[self.a]['externals'][self.x] = uid()
        native[self.b]['externals'][self.x] = uid()
        with self.assertRaisesRegex(ValueError, 'Ambiguous'):
            xml_inventory.owners(native)

    def test_native_stream_requires_unique_route_even_with_a_vendor_binding(self):
        from crs_tools.exports import xml_inventory
        state = dict(objects={self.a:dict(externals={self.x:uid(), self.y:uid()})})
        selected = {self.a:['Ext/Form.bin']}
        route = dict(codec='ManagedForm', path='Ext/Form.xml')
        routes = {self.a:{self.x:route}}
        bindings = {}
        xml_inventory.bind_streams(state, selected, routes, bindings)
        self.assertEqual(bindings, {'Ext/Form.bin':self.x})
        with self.assertRaisesRegex(ValueError, 'ownership'):
            xml_inventory.bind_streams(state, selected, routes, {'Ext/Form.bin':self.y})
        with self.assertRaisesRegex(ValueError, 'ownership'):
            xml_inventory.bind_streams(state, selected, {}, {})

    def test_change_add_remove_and_old_snapshot(self):
        types.save(self.folder, self.pin, self.idx)
        old = types.load(self.folder, self.pin)
        other, token = uid(), uid()
        changes = {'Catalogs/A.xml':xml(self.a, token), 'Catalogs/C.xml':xml(other, self.x),
                   'Catalogs/C/Ext/Predefined.xml':b'unrelated'}
        files = {path:dict(sha256=types.digest(raw)) for path,raw in changes.items()}
        updated = types.update(old, {oid:dict(externals={}) for oid in (self.a,other)}, changes, files)
        self.assertEqual(updated, {token:[self.a], self.x:[other]})
        current = dict(self.pin, baseline_id=uuid4().hex, repository_version=uid(), cache_generation=uuid4().hex)
        folder = self.root/'baselines'/current['baseline_id']
        types.save(folder, current, updated)
        self.assertEqual(types.load(folder, current, keyed=False), updated)
        self.assertEqual(types.load(self.folder, self.pin, keyed=False), self.idx)
        self.assertFalse(self.folder.exists())
        workspace_index.release_xml(self.root,current['baseline_id'])
        self.assertEqual(types.load(self.folder,self.pin)[self.x], [self.a])

    def test_loss_of_last_type_and_bad_checksum(self):
        changes = {'Catalogs/A.xml':xml(self.a, None)}
        files = {path:dict(sha256=types.digest(raw)) for path,raw in changes.items()}
        objects = {oid:dict(externals={}) for oid in (self.a,self.b)}
        self.assertEqual(types.update(self.idx,objects,changes,files),{self.y:[self.b]})
        changes['Catalogs/A.xml'] += b' '
        with self.assertRaisesRegex(ValueError,'checksum'):
            types.update(self.idx,objects,changes,files)

    def test_read_only_requested_blocks_and_reject_duplicate_types(self):
        types.save(self.folder,self.pin,self.idx)
        index = types.load(self.folder,self.pin)
        self.assertFalse(index.loaded)
        self.assertEqual(partial.unique_type_owners(index,{self.x}),{self.x:self.a})
        self.assertEqual(len(index.loaded),1)
        with self.assertRaisesRegex(ValueError,'Ambiguous'):
            partial.unique_type_owners({self.x:[self.a,self.b]}, {self.x})

    def test_retry_after_interrupted_upgrade_and_binding(self):
        types.save(self.folder,self.pin,self.idx)
        ref = self.pin.pop('type_index_ref')
        types.save(self.folder,self.pin,self.idx)
        self.assertEqual(self.pin['type_index_ref'],ref)
        with self.assertRaisesRegex(ValueError,'already stored'):
            types.save(self.folder,self.pin,{})
        for key in ('repository_id','repository_version','root_id','cache_generation','cache_index_sha256',
                    'cf_sha256','platform','environment','tree','index_sha256'):
            pin = dict(self.pin,git_xml=dict(self.pin['git_xml']))
            (pin if key in pin else pin['git_xml'])[key] = 'other'
            with self.subTest(key=key), self.assertRaisesRegex(ValueError,'frozen baseline'):
                types.load(self.folder,pin)

    def test_corrupt_payload_is_not_a_legacy_snapshot(self):
        types.save(self.folder,self.pin,self.idx)
        with closing(sqlite3.connect(self.root/workspace_index.DATABASE)) as db, db:
            db.execute("UPDATE blocks SET payload=x'00'")
        with self.assertRaises(ValueError):
            types.load(self.folder,self.pin)[self.x]
        with patch.object(baseline_reader,'complete_inventory',side_effect=AssertionError):
            with self.assertRaises(ValueError):
                baseline_reader.complete_index(self.folder,self.pin,{})
