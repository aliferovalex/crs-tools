"""Offline checks for a compiler fragment bound to an immutable larger CF."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import uuid

from crs_tools.formats import cf_records
from crs_tools.changes import partial_cf
from crs_tools.cache import repository_cache as cache


class PartialFragmentTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name)/'source.cf'
        self.target = self.source.with_name('compiled.cf')
        root, parent, owner, linked, unrelated = [str(uuid.uuid4()) for _ in range(5)]
        self.root, self.owner, self.parent = root, owner, parent
        self.stream, self.unrelated = owner+'.0', unrelated
        self.route = {self.stream:[('--module', 'Module.bsl', b'new')]}
        self.owners = {owner}
        self.data = dict(root_id=root, objects={}, entries={})
        self.state = dict(objects={}, entries={}, platform='8.5.1.1529')
        image = {'version':b'version', 'root':('{2,'+root+'}').encode()}
        for oid in (root, parent, owner, linked, unrelated):
            streams = {self.stream:str(uuid.uuid4())} if oid==owner else {}
            self.state['objects'][oid] = dict(local=str(uuid.uuid4()), externals=streams, class_id=str(uuid.uuid4()))
            entries = [oid,*streams]
            self.data['objects'][oid] = dict(definition={'path':oid+'.xml'},entries=entries,
                                              parent_id=parent if oid==owner else root)
            for key in entries:
                self.data['entries'][key] = dict(owner_id=oid,status='supported')
                image[key] = linked.encode() if key==owner else b'old'
        image['versions'] = cache.service_versions(image,self.state['objects'])
        self.state['entries'] = {k:cache.digest(v) for k,v in image.items()}
        for k in cache.SERVICE:
            self.data['entries'][k] = dict(owner_id=None)
        self.expected = set(image)-{unrelated}
        cf_records.write_cf(self.source,image)

    def build(self):
        return partial_cf.build(self.source,self.target,self.data,self.state,self.owners,self.route)

    def bind(self, names):
        review = dict(object_ids=[self.owner],fragment_records=names)
        return partial_cf.bind(self.source,self.target,self.data,self.state,review,self.route)

    def test_nested_type_provider_uses_qualified_parent_and_preserves_simple_types(self):
        from crs_tools.formats import xml_namespaces
        def row(parent, kind, name):
            return dict(parent_id=parent, definition=dict(kind=kind, name=name))
        objects = dict(left=row('root','ExternalDataSource','A'),right=row('root','ExternalDataSource','B'),
                       table_a=row('left','Table','Items'),table_b=row('right','Table','Items'),
                       catalog=row('root','Catalog','Products'))
        data = dict(root_id='root',objects=objects)
        xml = (f'<Types xmlns="{xml_namespaces.CORE}" xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config">'
               '<Type>cfg:ExternalDataSourceTableRef.B.Items</Type>'
               '<Type>cfg:CatalogRef.Products</Type></Types>').encode()
        self.assertEqual(partial_cf.xml_providers(data,[xml]),{'right','table_b','catalog'})
        objects['duplicate'] = row('right','Table','Items')
        with self.assertRaisesRegex(partial_cf.ProjectionError,'Ambiguous'):
            partial_cf.xml_providers(data,[xml])

    def test_fragment_preserves_parent_reference_and_packed_context(self):
        self.assertTrue(partial_cf.eligible(self.data,self.owners,self.route))
        with patch.object(cf_records,'read_cf',side_effect=AssertionError('Full CF decoded')):
            names = self.build()
            self.assertEqual(set(names),self.expected)
            full = cf_records.record_fingerprints(self.source)[0]
            before, after = self.bind(names)
            self.assertEqual(before,after)
            for k in self.expected-{'versions'}:
                self.assertEqual(after[k],full[k])

    def test_scoped_offsets_reopen_input_and_recheck_inventory_and_file_identity(self):
        with patch.object(cf_records,'primary_container_offset',wraps=cf_records.primary_container_offset) as scan:
            with cf_records.source_catalog(self.source):
                first=cf_records.read_records(self.source,{self.owner})
                self.assertEqual(first,cf_records.read_records(self.source,{self.owner}))
                with self.assertRaisesRegex(ValueError,'inventory'):
                    cf_records.read_records(self.source,{self.owner},expected_names={self.owner})
                self.assertEqual(scan.call_count,1)
                self.target.write_bytes(self.source.read_bytes())
                self.target.replace(self.source)
                with self.assertRaisesRegex(ValueError,'changed'):
                    cf_records.read_records(self.source,{self.owner})
            self.assertEqual(first,cf_records.read_records(self.source,{self.owner}))
            self.assertEqual(scan.call_count,2)

    def test_packed_checksum_is_checked_even_when_raw_data_matches(self):
        fingerprints=cf_records.record_fingerprints(self.source)[0]
        self.state['packed_entries']=fingerprints
        self.build()
        self.target.unlink()
        fingerprints[self.owner]['sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'packed source checksum'):
            self.build()

    def test_scope_and_unselected_versions_are_verified_again(self):
        names = self.build()
        with self.assertRaisesRegex(ValueError,'scope changed'):
            self.bind(names[:-1])
        image = cf_records.read_cf(self.target)
        for key in (self.parent,self.unrelated):
            modified = dict(image)
            if key in modified:
                del modified[key]
            else:
                modified[key] = b'extra'
            cf_records.write_cf(self.target, modified)
            with self.assertRaisesRegex(ValueError,'inventory changed'):
                self.bind(names)
        versions = cache.versions(image['versions'])
        versions[self.parent] = str(uuid.uuid4())
        image['versions'] = cache.version_bytes(versions)
        cf_records.write_cf(self.target,image)
        with self.assertRaisesRegex(ValueError,'unselected CF versions'):
            self.bind(names)

    def test_disagreeing_cache_or_foreign_stream_fails_closed(self):
        self.state['entries'][self.stream] = '0'*64
        with self.assertRaisesRegex(ValueError,'checksum'):
            self.build()
        self.data['entries'][self.stream]['owner_id'] = self.unrelated
        self.assertFalse(partial_cf.eligible(self.data,self.owners,self.route))
        with self.assertRaisesRegex(ValueError,'ownership'):
            self.build()

    def test_root_opaque_and_non_overlay_routes_stay_outside_fragment(self):
        self.assertFalse(partial_cf.eligible(self.data,{self.root},self.route))
        self.assertFalse(partial_cf.eligible(self.data,self.owners,{self.stream:[('bootstrap-resource','',b'')]}))
        self.data['entries'][self.stream]['status']='opaque'
        self.assertFalse(partial_cf.eligible(self.data,self.owners,self.route))
