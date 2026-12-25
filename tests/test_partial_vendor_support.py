"""Verified vendor support bindings and the exceptional dump-info version gap."""
import base64
import copy
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
import uuid
from xml.etree import ElementTree as ET

import test_partial_resources as fixtures
from crs_tools.metadata.native_configuration_reader import ROOT_FEATURE_CLASS
from crs_tools.exports import configuration_export
from crs_tools.exports import export_coverage
from crs_tools.formats import cf_records
from crs_tools.formats import native_metadata as native
from crs_tools.changes import object_resources
from crs_tools.formats.xml_qnames import DUMP_INFO
from crs_tools.workspace import partial_workspace
from crs_tools.exports import partial_baseline
from crs_tools.build import partial_preparation
from crs_tools.workspace import partial_receipts
from crs_tools.exports import partial_vendor_support as vendor
from crs_tools.workspace import baseline_publication
from crs_tools.workspace import repository_baseline
from crs_tools.cache import repository_cache
from crs_tools.repository import repository_metadata
from crs_tools.repository.cf_versions import digest, service_versions
from crs_tools.cache.repository_cache import inventory
from crs_tools.exports.export_snapshot import expected_versions, verify_complete_versions, version_map
from test_repository_cache import context
from test_partial_structure_preparation import packet_objects
from crs_tools.formats import xml_namespaces


ROOT = '2ef520e2-1d62-4c88-a220-6305e04ad785'
FEATURE = '65ec8e35-0b25-4785-b45e-d8c90faa31a0'
VENDOR = 'dc4a0cd5-c417-4d7a-bc77-e21403123fd5'
SECOND_VENDOR = 'aa09d6b1-0e90-4373-b2ff-53b73e914906'
STAMP = 'c120dfae-1f78-4c07-aa46-b76412b60b9d'
CF_PATH = vendor.CF_PREFIX+'ТестовыйПоставщик.cf'


class VendorBindingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        (self.directory/'Ext').mkdir()
        self.root = ET.fromstring(f'<Configuration xmlns="{vendor.MD[1:-1]}" uuid="{ROOT}">'
            f'<InternalInfo><ContainedObject xmlns="{vendor.XR[1:-1]}">'
            f'<ClassId>{ROOT_FEATURE_CLASS}</ClassId><ObjectId>{FEATURE}</ObjectId>'
            '</ContainedObject></InternalInfo></Configuration>')
        self.list_key = FEATURE+'.4'
        self.cf_key = ROOT+'.'+VENDOR
        self.bindings = {vendor.LIST_PATH:self.list_key, CF_PATH:self.cf_key}
        self.entries = {key:dict(owner_id=ROOT,status='supported',outputs=[name],version=STAMP)
                        for name,key in self.bindings.items()}
        self.files = {CF_PATH:dict(bytes=100,sha256='0'*64)}
        (self.directory/CF_PATH).parent.mkdir()
        (self.directory/CF_PATH).write_bytes(b'\0'*100)
        self.set_list(f'{{6,0,1,{VENDOR},0,{ROOT},"1.0","Тест","ТестовыйПоставщик",{{1,0}}}}')

    def set_list(self, text):
        self.raw = text.encode('utf-8-sig')
        (self.directory/vendor.LIST_PATH).write_bytes(self.raw)
        self.files[vendor.LIST_PATH] = dict(bytes=len(self.raw),sha256=digest(self.raw))

    def bind(self):
        bindings,opaque=vendor.bind_partial(self.root,self.entries,self.files,self.directory)
        self.assertFalse(opaque)
        return bindings

    def opaque_list(self):
        first=f'{VENDOR},0,{STAMP},"1.0","First","FirstConfig",1,1,0,{ROOT},{ROOT},0,0'
        second=f'{SECOND_VENDOR},0,{STAMP},"1.1","Second","SecondConfig",0,0,0'
        self.set_list('{6,0,2,'+first+','+second+',0,1,0}')
        self.files.pop(CF_PATH)
        keys=sorted(ROOT+'.'+value for value in (VENDOR,SECOND_VENDOR))
        for key in keys:
            self.entries[key]=dict(owner_id=ROOT,status='opaque',outputs=[],version=STAMP)
        return keys

    def test_opaque_groups_bind_only_to_the_root_inventory(self):
        keys=self.opaque_list()
        expected={vendor.LIST_PATH:self.list_key}
        self.assertEqual(vendor.bind_partial(self.root,self.entries,self.files,self.directory),(expected,keys))
        for field,value in (('owner_id',FEATURE),('status','failed'),('outputs',[CF_PATH]),('version',None)):
            with self.subTest(field=field):
                entries=copy.deepcopy(self.entries);entries[keys[0]][field]=value
                with self.assertRaisesRegex(ValueError,'Invalid opaque vendor support ownership or version'):
                    vendor.bind_partial(self.root,entries,self.files,self.directory)
        with self.assertRaisesRegex(ValueError,'Unexpected output for opaque vendor support'):
            vendor.bind_partial(self.root,self.entries,dict(self.files,**{CF_PATH:{}}),self.directory)

    def test_opaque_list_requires_complete_nonoverlapping_supplier_groups(self):
        self.opaque_list()
        raw=self.raw
        for broken in (raw[:-1],raw.replace(SECOND_VENDOR.encode(),VENDOR.encode()),
                       raw.replace(b'SecondConfig',b'FIRSTCONFIG'),raw.replace(b'FirstConfig",1',b'FirstConfig",999')):
            with self.subTest(broken=broken[-64:]),self.assertRaises(ValueError):
                vendor.opaque_parent_ids(broken)
        self.assertEqual(vendor.opaque_parent_ids(raw.replace(b'{6,0,2,',b'{7,0,2,')),())

    def test_opaque_version_exemption_is_limited_to_verified_attachment_keys(self):
        keys=self.opaque_list()
        bindings,opaque=vendor.bind_partial(self.root,self.entries,self.files,self.directory)
        versions={ROOT:STAMP,self.list_key:STAMP,**dict.fromkeys(keys,STAMP)}
        image={'root':b'root','version':b'version',ROOT:b'configuration',self.list_key:self.raw,
            **dict.fromkeys(keys,native.compress(b'supplier data'))}
        state={'objects':{ROOT:dict(local=STAMP,externals={name:value for name,value in versions.items() if name!=ROOT})}}
        image['versions']=service_versions(image,state['objects'])
        packaged=self.directory/'native.cf'
        cf_records.write_cf(packaged,image)
        vendor.verify_native(packaged,bindings,self.files,opaque_versions=dict.fromkeys(keys,STAMP))
        with self.assertRaisesRegex(ValueError,'Opaque vendor support version differs'):
            vendor.verify_native(packaged,bindings,self.files,opaque_versions={keys[0]:VENDOR})
        wanted=expected_versions(state);gaps=vendor.permitted_version_gap(bindings,opaque)
        actual={key:value for key,value in wanted.items() if key not in opaque}
        partial_baseline.check_dump_versions(actual,wanted,gaps)
        for required in (ROOT,self.list_key):
            with self.assertRaisesRegex(ValueError,required):
                partial_baseline.check_dump_versions({k:v for k,v in actual.items() if k!=required},wanted,gaps)
        with self.assertRaisesRegex(ValueError,keys[0]):
            partial_baseline.check_dump_versions(dict(actual,**{keys[0]:'0'*40}),wanted,gaps)

    def test_opaque_support_rejects_submitted_changes_including_an_empty_list(self):
        keys=self.opaque_list()
        data=dict(vendor_support={vendor.LIST_PATH:self.list_key},opaque_vendor_streams=keys,files=copy.deepcopy(self.files))
        self.assertEqual(vendor.editable_snapshot(data,self.files,self.directory),{})
        self.set_list('{6,0,0,0,1,0}')
        with self.assertRaisesRegex(ValueError,'Cannot edit vendor support file with opaque attachments'):
            vendor.editable_snapshot(data,self.files,self.directory)

    def test_binds_measured_identity_and_preserves_opaque_tail(self):
        self.assertEqual(self.bind(),self.bindings)

    def test_double_deflate_proves_nested_cf_bytes(self):
        content=b'a vendor configuration payload'*100000
        packaged=self.directory/'native.cf'
        cf_records.write_cf(packaged,{'root':b'root','version':b'version','versions':b'versions',
            self.list_key:self.raw,self.cf_key:native.compress(content)})
        self.files[CF_PATH]=dict(bytes=len(content),sha256=digest(content))
        vendor.verify_native(packaged,self.bindings,self.files)
        self.files[CF_PATH]['sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'Exported vendor CF differs from native record'):
            vendor.verify_native(packaged,self.bindings,self.files)

    def test_large_vendor_stream_limits_inputs_and_rejects_corruption(self):
        from unittest import mock
        import zlib
        data=os.urandom(3*1024*1024)+b'x'*(3*1024*1024)
        packed=native.compress(data)
        expected=dict(bytes=len(data),sha256=digest(data))
        decoder=zlib.decompressobj(-15)
        class Limited:
            def decompress(inner,chunk,limit):
                self.assertLessEqual(len(chunk),1024*1024)
                self.assertLessEqual(limit,1024*1024)
                return decoder.decompress(chunk,limit)
            def __getattr__(inner,key):
                return getattr(decoder,key)
        with mock.patch.object(zlib,'decompressobj',return_value=Limited()):
            vendor.verify_payload(self.cf_key,(packed,),expected)
        for blocks in ((packed[:-1],),(packed+b'extra',),(packed,b'extra')):
            with self.assertRaises(ValueError):
                vendor.verify_payload(self.cf_key,blocks,expected)
        for invalid in (dict(expected,bytes=len(data)-1),dict(expected,bytes=len(data)+1),dict(expected,sha256='0'*64)):
            with self.assertRaises(ValueError):
                vendor.verify_payload(self.cf_key,(packed,),invalid)

    def test_binds_list_only_and_checks_native_bytes(self):
        self.files.pop(CF_PATH)
        self.entries.pop(self.cf_key)
        self.set_list(f'{{6,1,1,{VENDOR},1,{ROOT},"1.0","Тест","ТестовыйПоставщик",9,1,0}}')
        self.assertEqual(self.bind(),{vendor.LIST_PATH:self.list_key})
        self.assertEqual(vendor.permitted_version_gap(self.bind()),set())
        packaged=self.directory/'native.cf'
        image = {'root':b'root','version':b'version',ROOT:b'configuration',self.list_key:self.raw}
        image['versions'] = service_versions(image,{ROOT:dict(local=STAMP,externals={self.list_key:STAMP})})
        cf_records.write_cf(packaged,image)
        vendor.verify_native(packaged,self.bind(),self.files,list_version=STAMP)
        with self.assertRaisesRegex(ValueError,'list version differs from native record: '+self.list_key):
            vendor.verify_native(packaged,self.bind(),self.files,list_version=VENDOR)
        self.set_list(self.raw.decode('utf-8-sig').replace('"1.0"','"2.0"'))
        with self.assertRaisesRegex(ValueError,'differs from native record: '+self.list_key):
            vendor.verify_native(packaged,self.bind(),self.files)
        self.entries[self.list_key]['version']=None
        with self.assertRaisesRegex(ValueError,'ownership or version: '+self.list_key):
            self.bind()

    def test_absent_nested_file_does_not_change_list_format(self):
        self.files.pop(CF_PATH)
        with self.assertRaisesRegex(ValueError,'Vendor support output inventory differs'):
            self.bind()
        self.set_list(f'{{6,1,1,{VENDOR},1,{ROOT},"1.0","Тест","ТестовыйПоставщик"}}')
        with self.assertRaisesRegex(ValueError,'Unexpected nested vendor CF'):
            self.bind()
        self.entries.pop(self.cf_key)
        self.set_list('{8,0,0}')
        self.assertEqual(self.bind(),{})

    def test_empty_support_list_binds_to_the_versioned_root_feature(self):
        with self.assertRaisesRegex(ValueError,'Unexpected nested vendor CF'):
            vendor.bind_paths(self.root,vendor.EMPTY_LIST,self.files)
        self.files.pop(CF_PATH)
        self.entries.pop(self.cf_key)
        self.set_list('{6,0,0,0,1,0}')
        self.assertEqual(self.raw,vendor.EMPTY_LIST)
        self.assertEqual(self.bind(),{vendor.LIST_PATH:self.list_key})
        self.assertEqual(vendor.permitted_version_gap(self.bind()),set())
        self.entries[self.list_key]['version']=None
        with self.assertRaisesRegex(ValueError,'ownership or version: '+self.list_key):
            self.bind()

    def test_support_delta_accounts_for_native_key_at_unchanged_attachment_path(self):
        new_key=ROOT+'.'+STAMP
        after={vendor.LIST_PATH:self.list_key,CF_PATH:new_key}
        self.assertEqual(vendor.native_delta(self.bindings,after,lambda old,new:new==CF_PATH),dict(
            added={new_key:CF_PATH},changed={self.list_key:vendor.LIST_PATH},removed={self.cf_key:CF_PATH}))
        with self.assertRaisesRegex(ValueError,'Missing confirmed target vendor support list'):
            vendor.native_delta(self.bindings,{},lambda old,new:False)
        with self.assertRaisesRegex(ValueError,'changed native owner'):
            vendor.native_delta(self.bindings,dict(after,**{vendor.LIST_PATH:ROOT+'.4'}),lambda old,new:False)

    def test_support_delta_separates_target_paths_from_changed_payloads(self):
        target=vendor.CF_PREFIX+'New.cf'
        bindings={vendor.LIST_PATH:self.list_key,target:self.cf_key}
        for equal in (True,False):
            with self.subTest(equal=equal):
                delta=vendor.native_delta(self.bindings,bindings,lambda old,new:equal and (old,new)==(CF_PATH,target))
                self.assertEqual(delta['renamed'],{self.cf_key:dict(before=CF_PATH,after=target)})
                changed={self.list_key:vendor.LIST_PATH}
                if not equal:changed[self.cf_key]=target
                self.assertEqual(delta['changed'],changed)
                self.assertFalse(delta['added'] or delta['removed'])

    def test_retired_record_must_disappear_from_both_version_map_and_contents(self):
        target={vendor.LIST_PATH:self.list_key}
        names={self.list_key};versions={self.list_key:STAMP}
        vendor.verify_topology(target,{self.cf_key},names,versions)
        for actual_names,actual_versions in ((names|{self.cf_key},versions),(names,dict(versions,**{self.cf_key:STAMP}))):
            with self.assertRaisesRegex(ValueError,'Retired vendor support record'):
                vendor.verify_topology(target,{self.cf_key},actual_names,actual_versions)
        with self.assertRaisesRegex(ValueError,'Missing versioned vendor support record'):
            vendor.verify_topology(target,{self.cf_key},names,{})

    def test_complete_export_checks_both_payloads_and_only_exempts_embedded_version(self):
        content=b'a stored supplier CF'
        files={vendor.LIST_PATH:self.raw,CF_PATH:content}
        image={self.list_key:self.raw,self.cf_key:native.compress(content)}
        records={ROOT:dict(id=ROOT,kind='Configuration',path='Configuration.xml',node=self.root)}
        state=dict(objects={ROOT:dict(local=STAMP,externals={key:STAMP for key in self.bindings.values()})})
        info=ET.Element(configuration_export.D+'ConfigDumpInfo',format='Hierarchical')
        for key,value in expected_versions(state).items():
            if key!=self.cf_key:ET.SubElement(info,configuration_export.D+'Metadata',id=key,configVersion=value)
        files['ConfigDumpInfo.xml']=ET.tostring(info)
        bindings=export_coverage.require_complete_export(image,records,files)
        self.assertEqual(bindings,self.bindings)
        verify_complete_versions(files,state,bindings,error='Versions differ')
        wrong_root=copy.deepcopy(self.root)
        wrong_root.set('uuid',str(uuid.uuid4()))
        with self.assertRaisesRegex(ValueError,'Missing native vendor support record'):
            export_coverage.require_complete_export(image,{ROOT:dict(records[ROOT],node=wrong_root)},files)
        with self.assertRaisesRegex(ValueError,'Exported vendor CF differs'):
            export_coverage.require_complete_export(image,records,dict(files,**{CF_PATH:b'x'*len(content)}))
        with self.assertRaisesRegex(ValueError,'list differs from native record'):
            export_coverage.require_complete_export(dict(image,**{self.list_key:b'other list'}),records,files)
        for missing in (vendor.LIST_PATH,CF_PATH):
            with self.subTest(missing=missing),self.assertRaisesRegex(ValueError,'vendor support|Vendor support|owner'):
                export_coverage.require_complete_export(image,records,{name:raw for name,raw in files.items() if name!=missing})
        nested=ET.SubElement(info,configuration_export.D+'Metadata',id=self.cf_key,configVersion='0'*40)
        with self.assertRaisesRegex(ValueError,self.cf_key):
            verify_complete_versions(dict(files,**{'ConfigDumpInfo.xml':ET.tostring(info)}),state,bindings,error='Versions differ')
        info.remove(nested)
        info.remove(next(row for row in info if row.get('id')==self.list_key))
        with self.assertRaisesRegex(ValueError,self.list_key):
            verify_complete_versions(dict(files,**{'ConfigDumpInfo.xml':ET.tostring(info)}),state,bindings,error='Versions differ')

    def test_compiled_pair_must_match_each_submitted_file_proof(self):
        content=b'exact content of the vendor CF'
        data=dict(vendor_support=self.bindings)
        inputs={self.list_key:(vendor.LIST_PATH,self.raw),self.cf_key:(CF_PATH,content)}
        replacement={key:dict(path=name,bytes=len(raw),sha256=digest(raw)) for key,(name,raw) in inputs.items()}
        compiled={self.list_key:self.raw,self.cf_key:native.compress(content)}
        vendor.verify_replacement(data,replacement,compiled,compiled)
        with self.assertRaisesRegex(ValueError,'differs from submitted file'):
            vendor.verify_replacement(data,replacement,compiled,dict(compiled,**{self.list_key:b'different list'}))
        payload=dict(compiled,**{self.cf_key:native.compress(b'X'*len(content))})
        with self.assertRaisesRegex(ValueError,'Exported vendor CF differs'):
            vendor.verify_replacement(data,replacement,payload,payload)

    def test_rejects_wrong_owner_mismatched_uuid_extra_output_and_ambiguous_list(self):
        for label in ('owner','uuid','output','count'):
            with self.subTest(label=label):
                self.entries = {key:dict(owner_id=ROOT,status='supported',outputs=[name],version=STAMP)
                                for name,key in self.bindings.items()}
                self.files.pop(vendor.CF_PREFIX+'Extra.cf',None)
                self.set_list(f'{{6,0,1,{VENDOR},0,{ROOT},"1.0","Тест","ТестовыйПоставщик"}}')
                if label=='owner':self.entries[self.cf_key]['owner_id']=FEATURE
                elif label=='uuid':self.set_list(self.raw.decode('utf-8-sig').replace(VENDOR,FEATURE))
                elif label=='output':self.files[vendor.CF_PREFIX+'Extra.cf']=self.files[CF_PATH]
                else:self.set_list(self.raw.decode('utf-8-sig').replace('{6,0,1,','{6,0,2,'))
                with self.assertRaisesRegex(ValueError,'vendor support|Vendor support'):self.bind()

    def test_dump_info_allows_only_the_confirmed_vendor_cf_version_gap(self):
        state = dict(objects={ROOT:dict(local=STAMP,externals={key:STAMP for key in self.bindings.values()})})
        wanted = expected_versions(state)
        permitted = vendor.permitted_version_gap(self.bind())
        old = {key:value for key,value in wanted.items() if key!=self.cf_key}
        partial_baseline.check_dump_versions(old,wanted,permitted)
        with self.assertRaisesRegex(ValueError,self.list_key):
            partial_baseline.check_dump_versions({ROOT:wanted[ROOT]},wanted,permitted)
        with self.assertRaisesRegex(ValueError,self.cf_key):
            partial_baseline.check_dump_versions(dict(wanted,**{self.cf_key:'0'*40}),wanted,permitted)
        with self.assertRaisesRegex(ValueError,'extra'):
            partial_baseline.check_dump_versions(dict(old,extra='0'*40),wanted,permitted)
        info = ET.Element(DUMP_INFO+'ConfigDumpInfo',format='Hierarchical')
        for key,value in old.items():
            ET.SubElement(info,DUMP_INFO+'Metadata',id=key,configVersion=value)
        state['objects'][ROOT]['local'] = ROOT
        refreshed = partial_baseline.dump_info(ET.tostring(info),state,permitted=permitted)
        self.assertEqual(version_map({'ConfigDumpInfo.xml':refreshed}),
            {key:value for key,value in expected_versions(state).items() if key!=self.cf_key})


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class VendorPartialTests(unittest.TestCase):
    embedded = True

    def setUp(self):
        self.case = fixtures.PartialResourceFamilyTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        life = self.case.life
        root_path = life.root_source()
        self.oid = life.oid
        root = partial_baseline.metadata(root_path,self.oid)
        routes = object_resources.routes({self.oid:dict(id=self.oid,kind='Configuration',path='Configuration.xml',node=root)})
        list_key, = (key for key in routes if key.endswith('.4'))
        cf_key = self.oid+'.'+VENDOR
        self.bindings = {vendor.LIST_PATH:list_key}
        mode = int(not self.embedded)
        raw_list = f'{{6,{mode},1,{VENDOR},{mode},{ROOT},"1.0","Тест","ТестовыйПоставщик"}}'.encode('utf-8')
        support = {list_key:raw_list}
        if self.embedded:
            _, objects, _ = inventory(life.case.fixture['context'])
            image = dict(life.model.image)
            image['versions'] = service_versions(image,objects)
            nested = life.case.work/'vendor-source.cf'
            cf_records.write_cf(nested,image)
            support[cf_key] = native.compress(nested.read_bytes())
            self.bindings[CF_PATH] = cf_key
        body = life.case.objects[self.oid][0]
        for key, raw in support.items():
            life.model.image[key] = raw
            body[11].extend([native.atom(key,True),native.atom(str(uuid.uuid4()))])
        body[11][0] = native.atom((len(body[11])-1)//2)
        life.case.fixture['context'] = context(life.case.objects)
        life.case.sources['context'] = life.case.fixture['context']
        self.case.initialize(self.oid)
        self.working = self.case.working
        self.assertEqual(self.case.coverage['vendor_support'],self.bindings)
        self.assertTrue(all(not (self.working/name).exists() for name in self.bindings))
        dump = (Path(self.case.basis['baseline_directory'])/'ConfigDumpInfo.xml').read_bytes()
        versions = version_map({'ConfigDumpInfo.xml':dump})
        self.assertNotIn(cf_key,versions)
        self.assertIn(list_key,versions)

    def edit_comment(self):
        path = self.working/'Configuration.xml'
        raw = path.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(raw)
        tree[0].find(vendor.MD+'Properties/'+vendor.MD+'Comment').text = 'Ordinary edit with vendor support'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

    def assert_preserved(self, dto, compiled):
        keys = set(self.bindings.values())
        self.assertFalse(keys & set(compiled['changed_records']))
        self.assertFalse(keys & set(compiled.get('removed_records',())))
        self.assertFalse(keys & packet_objects(dto)[self.oid][2].keys())
        actions = {row['name']:row['action'] for row in dto['externals']}
        self.assertEqual({key:actions.get(key) for key in keys},{key:0 for key in keys})
        state, source = self.case.cache.load_state()
        compiled_cf = Path(compiled['compiled_cf'])
        self.assertEqual(cf_records.read_records(source,keys),cf_records.read_records(compiled_cf,keys))
        before = state['objects'][self.oid]['externals']
        versions = repository_cache.versions(cf_records.read_records(compiled_cf,{'versions'})['versions'])
        self.assertEqual({key:versions[key] for key in keys},{key:before[key] for key in keys})

    def test_root_edit_and_promotion_without_working_vendor_copies(self):
        self.edit_comment()
        dto, compiled = self.case.prepare(compiler='ibcmd-bootstrap-stored-lifecycle')
        self.assert_preserved(dto,compiled)
        original = {key:self.case.coverage['entries'][key]['version'] for key in self.bindings.values()}
        original_hashes = {name:self.case.coverage['files'][name]['sha256'] for name in self.bindings}
        self.case.advance(dto,compiled)
        self.assertEqual(self.case.coverage['vendor_support'],self.bindings)
        self.assertTrue(all(not (self.working/name).exists() for name in self.bindings))
        current = {key:self.case.coverage['entries'][key]['version'] for key in self.bindings.values()}
        self.assertEqual(original,current)
        self.assertEqual({name:self.case.coverage['files'][name]['sha256'] for name in self.bindings},original_hashes)

    def test_root_edit_retains_an_identical_copy_and_ignores_an_absent_copy(self):
        frozen = Path(self.case.basis['baseline_directory'])
        name = CF_PATH if self.embedded else vendor.LIST_PATH
        old_copy = self.working/name
        old_copy.parent.mkdir(parents=True,exist_ok=True)
        content = (frozen/name).read_bytes()
        old_copy.write_bytes(content)
        if self.embedded:
            old_list = self.working/vendor.LIST_PATH
            old_list.write_bytes((frozen/vendor.LIST_PATH).read_bytes())
            old_list.unlink()
        self.edit_comment()
        dto, compiled = self.case.prepare(compiler='ibcmd-bootstrap-stored-lifecycle')
        self.assert_preserved(dto,compiled)
        self.case.advance(dto,compiled)
        self.assertEqual(old_copy.read_bytes(),content)
        if self.embedded:
            self.assertFalse(old_list.exists())

    def test_vendor_changes_fail_before_package_creation(self):
        self.edit_comment()
        for name in (*self.bindings,vendor.CF_PREFIX+'Новый.cf',vendor.CF_PREFIX.lower()+'Alias.cf'):
            with self.subTest(name=name):
                path = self.working/name
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b'edited')
                with self.assertRaisesRegex(ValueError,'Cannot edit vendor support file.*'+path.name):
                    repository_baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),
                        baseline_id=self.case.basis['baseline_id']))
                path.unlink()

    def test_root_child_creation_preserves_vendor_records(self):
        child = self.case.clone_catalog()
        dto, compiled = self.case.prepare(stored=True)
        self.assertIn(child,dto['new_ids'])
        self.assert_preserved(dto,compiled)
        self.case.advance(dto,compiled)
        self.assertIn(child,self.case.coverage['objects'])
        self.assertEqual(self.case.coverage['vendor_support'],self.bindings)
        self.assertTrue(all(not (self.working/name).exists() for name in self.bindings))


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class VendorEmbeddedChangeTests(unittest.TestCase):
    def setUp(self):
        fixture=VendorPartialTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.case=fixture.case
        self.root=fixture.oid
        self.bindings=fixture.bindings
        self.working=fixture.working

    def submit(self, *, edit_list=True, edit_cf=True):
        frozen=Path(self.case.basis['baseline_directory'])
        files={name:(frozen/name).read_bytes() for name in self.bindings}
        if edit_list:
            files[vendor.LIST_PATH]=files[vendor.LIST_PATH].replace(b'"1.0"',b'"2.0"')
        if edit_cf:
            image=cf_records.read_cf(frozen/CF_PATH)
            versions=repository_cache.versions(image['versions'])
            root_id=native.val(native.Parser(image['root'].decode('utf-8-sig')).documents()[0][1])
            old=versions[root_id]
            image['versions']=image['versions'].replace(old.encode(),str(uuid.uuid4()).encode())
            candidate=self.case.life.case.work/(uuid.uuid4().hex+'.cf')
            cf_records.write_cf(candidate,image)
            files[CF_PATH]=candidate.read_bytes()
        for name,raw in files.items():
            path=self.working/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(raw)
        return files

    def plan(self):
        return repository_baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),
            baseline_id=self.case.basis['baseline_id']))

    def rename_attachment(self,*,edit_cf=False):
        files=self.submit(edit_list=False,edit_cf=edit_cf)
        new=vendor.CF_PREFIX+'НовоеИмяПоставщика.cf'
        old_name=('"'+Path(CF_PATH).stem+'"').encode()
        new_name=('"'+Path(new).stem+'"').encode()
        raw=files[vendor.LIST_PATH].replace(old_name,new_name)
        (self.working/vendor.LIST_PATH).write_bytes(raw)
        (self.working/CF_PATH).replace(self.working/new)
        return new,raw,files[CF_PATH]

    def test_attachment_rename_sends_only_the_list_and_promotes_the_new_path(self):
        new,raw,attachment=self.rename_attachment()
        key=self.bindings[CF_PATH];list_key=self.bindings[vendor.LIST_PATH]
        self.assertEqual(self.plan()['vendor_support_delta'],dict(added={},removed={},changed={list_key:vendor.LIST_PATH},
            renamed={key:dict(before=CF_PATH,after=new)}))
        state,before=self.case.cache.load_state()
        dto,compiled=self.case.prepare(stored=True)
        self.assertEqual(packet_objects(dto)[self.root][2],{list_key:raw})
        self.assertEqual(compiled['renamed_paths'],{CF_PATH:new})
        names={key,'versions'}
        saved=cf_records.read_records(before,names)
        result=cf_records.read_records(Path(compiled['compiled_cf']),names)
        self.assertEqual(result[key],saved[key])
        self.assertEqual(repository_cache.versions(result['versions'])[key],state['objects'][self.root]['externals'][key])
        directory=Path(compiled['review_file']).parent
        staged=directory/'submitted'/new
        staged.write_bytes(attachment+b'replaced')
        request=dict(cache_directory=str(self.case.cache.directory),compilation_directory=str(directory),
            review_sha256=compiled['review_sha256'],repository_id=state['repository_id'],repository='fixture',
            platform=state['platform'],repository_version=state['repository_version'],repository_version_after=state['repository_version'],
            context=self.case.ctx,snapshots=self.case.snapshots)
        with self.assertRaisesRegex(ValueError,'Submitted stored lifecycle files changed'):
            partial_preparation.prepare(request)
        staged.write_bytes(attachment)
        self.case.advance(dto,compiled)
        self.assertEqual(self.case.coverage['vendor_support'],{vendor.LIST_PATH:list_key,new:key})
        source=Path(self.case.basis['baseline_directory'])
        self.assertFalse((source/CF_PATH).exists())
        self.assertEqual((source/new).read_bytes(),attachment)

    def test_attachment_rename_with_content_change_and_new_child_sends_both_payloads(self):
        new,raw,attachment=self.rename_attachment(edit_cf=True)
        child=self.case.clone_catalog()
        key=self.bindings[CF_PATH];list_key=self.bindings[vendor.LIST_PATH]
        self.assertEqual(self.plan()['vendor_support_delta']['changed'],{list_key:vendor.LIST_PATH,key:new})
        dto,compiled=self.case.prepare(stored=True)
        self.assertEqual(dto['new_ids'],[child])
        payload=packet_objects(dto)[self.root][2]
        self.assertEqual(set(payload),{list_key,key})
        self.assertEqual(payload[list_key],raw)
        self.assertEqual(native.inflate(payload[key]),attachment)
        self.case.advance(dto,compiled)
        self.assertEqual(self.case.coverage['vendor_support'][new],key)

    def test_attachment_rename_requires_exactly_the_target_file(self):
        new,_,attachment=self.rename_attachment()
        path=self.working/new
        path.unlink()
        with self.assertRaisesRegex(ValueError,'Vendor support output inventory differs'):
            self.plan()
        path.write_bytes(attachment)
        (self.working/CF_PATH).write_bytes(attachment)
        with self.assertRaisesRegex(ValueError,'Vendor support output inventory differs'):
            self.plan()

    def check_packet(self,dto,compiled,files,changed):
        keys={self.bindings[name] for name in changed}
        streams=packet_objects(dto)[self.root][2]
        self.assertEqual(streams.keys(),keys)
        self.assertEqual({row['name'] for row in dto['externals'] if row['action']==1 and row['object_id']==self.root},keys)
        self.assertEqual(set(compiled['changed_records'])&set(self.bindings.values()),keys)
        for name in changed:
            raw=streams[self.bindings[name]]
            self.assertEqual(native.inflate(raw) if name==CF_PATH else raw,files[name])

    def test_both_files_can_be_replaced_with_a_stored_child_and_promoted(self):
        files=self.submit()
        child=self.case.clone_catalog()
        self.assertEqual(set(self.plan()['vendor_support_records']),set(self.bindings.values()))
        dto,compiled=self.case.prepare(stored=True)
        self.assertIn(child,dto['new_ids'])
        self.check_packet(dto,compiled,files,self.bindings)
        self.case.advance(dto,compiled)
        self.assertEqual(self.case.coverage['vendor_support'],self.bindings)
        for name,raw in files.items():
            self.assertEqual((Path(self.case.basis['baseline_directory'])/name).read_bytes(),raw)
        self.assertFalse(self.plan()['has_changes'])

    def test_unchanged_companion_keeps_original_native_bytes_and_version(self):
        for changed in (CF_PATH,vendor.LIST_PATH):
            with self.subTest(changed=changed):
                files=self.submit(edit_list=changed==vendor.LIST_PATH,edit_cf=changed==CF_PATH)
                before=self.case.cache.load_state()[1]
                other,=self.bindings.keys()-{changed}
                key=self.bindings[other]
                dto,compiled=self.case.prepare(compiler='ibcmd-bootstrap-stored-lifecycle')
                self.check_packet(dto,compiled,files,{changed})
                self.assertEqual(cf_records.read_records(before,{key}),
                    cf_records.read_records(compiled['compiled_cf'],{key}))
                source_versions=repository_cache.versions(cf_records.read_records(before,{'versions'})['versions'])
                result_versions=repository_cache.versions(cf_records.read_records(compiled['compiled_cf'],{'versions'})['versions'])
                self.assertEqual(source_versions[key],result_versions[key])

    def test_missing_companion_is_rejected_and_rekeyed_pair_is_planned(self):
        self.submit()
        path=self.working/CF_PATH
        path.unlink()
        with self.assertRaisesRegex(ValueError,'Vendor support output inventory differs'):
            self.plan()
        files=self.submit()
        path=self.working/vendor.LIST_PATH
        identifier=str(uuid.uuid4())
        path.write_bytes(files[vendor.LIST_PATH].replace(VENDOR.encode(),identifier.encode()))
        delta=self.plan()['vendor_support_delta']
        self.assertEqual(delta,dict(added={self.root+'.'+identifier:CF_PATH},
            changed={self.bindings[vendor.LIST_PATH]:vendor.LIST_PATH},removed={self.bindings[CF_PATH]:CF_PATH}))

    def test_explicit_empty_list_plans_detachment_without_an_attachment_copy(self):
        path=self.working/vendor.LIST_PATH
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(vendor.EMPTY_LIST)
        plan=self.plan()
        self.assertEqual(plan['vendor_support_delta'],dict(added={},
            changed={self.bindings[vendor.LIST_PATH]:vendor.LIST_PATH},removed={self.bindings[CF_PATH]:CF_PATH}))
        self.assertIn(self.root,plan['external_snapshot_ids'])

    def test_detach_then_attach_uses_exact_packet_and_promotes_support_inventory(self):
        original=self.submit(edit_list=False,edit_cf=False)
        (self.working/CF_PATH).unlink()
        (self.working/vendor.LIST_PATH).write_bytes(vendor.EMPTY_LIST)
        list_key=self.bindings[vendor.LIST_PATH];old_key=self.bindings[CF_PATH]
        dto,compiled=self.case.prepare(stored=True)
        self.assertEqual(compiled['removed_records'],[old_key])
        self.assertEqual(packet_objects(dto)[self.root][2],{list_key:vendor.EMPTY_LIST})
        self.assertNotIn(old_key,{row['name'] for row in dto['externals']})
        self.case.advance(dto,compiled)
        self.assertEqual(self.case.coverage['vendor_support'],{vendor.LIST_PATH:list_key})
        self.assertNotIn(CF_PATH,self.case.coverage['files'])
        identifier=str(uuid.uuid4());new_key=self.root+'.'+identifier
        (self.working/vendor.LIST_PATH).write_bytes(original[vendor.LIST_PATH].replace(VENDOR.encode(),identifier.encode()))
        (self.working/CF_PATH).write_bytes(original[CF_PATH])
        dto,compiled=self.case.prepare(stored=True)
        self.assertEqual(compiled['added_records'],[new_key])
        payload=packet_objects(dto)[self.root][2]
        self.assertEqual(set(payload),{list_key,new_key})
        self.assertEqual(native.inflate(payload[new_key]),original[CF_PATH])
        self.case.advance(dto,compiled)
        self.assertEqual(self.case.coverage['vendor_support'],{vendor.LIST_PATH:list_key,CF_PATH:new_key})

    def test_rekey_keeps_attachment_bytes_and_can_include_a_new_child(self):
        files=self.submit(edit_list=False,edit_cf=False)
        identifier=str(uuid.uuid4());key=self.root+'.'+identifier
        (self.working/vendor.LIST_PATH).write_bytes(files[vendor.LIST_PATH].replace(VENDOR.encode(),identifier.encode()))
        child=self.case.clone_catalog()
        prepared,reads,_=self.case.agent_prepare()
        self.assertEqual(prepared['plan']['vendor_support_delta']['added'],{key:CF_PATH})
        self.assertEqual({row['name'] for row in reads['streams']},set(self.bindings.values()))
        dto,compiled=self.case.prepare(stored=True)
        self.assertEqual(dto['new_ids'],[child])
        self.assertEqual(compiled['removed_records'],[self.bindings[CF_PATH]])
        self.assertEqual(native.inflate(packet_objects(dto)[self.root][2][key]),files[CF_PATH])
        self.case.advance(dto,compiled)
        self.assertEqual(self.case.coverage['vendor_support'][CF_PATH],key)

    def test_reviewed_support_transition_rejects_missing_source_payload_and_replaced_input(self):
        files=self.submit(edit_list=False,edit_cf=False)
        (self.working/vendor.LIST_PATH).write_bytes(files[vendor.LIST_PATH].replace(VENDOR.encode(),str(uuid.uuid4()).encode()))
        _,compiled=self.case.prepare(stored=True)
        directory=Path(compiled['review_file']).parent
        state=self.case.state
        request=dict(cache_directory=str(self.case.cache.directory),compilation_directory=str(directory),
            review_sha256=compiled['review_sha256'],repository_id=state['repository_id'],repository='fixture',
            platform=state['platform'],repository_version=state['repository_version'],repository_version_after=state['repository_version'],
            context=self.case.ctx,snapshots=self.case.snapshots)
        _,image,_=self.case.cache.load()
        _,_,objects=inventory(self.case.ctx)
        from test_repository_cache import snapshot
        stale=snapshot(self.root,objects[self.root],image[self.root])
        with self.assertRaisesRegex(ValueError,'streams need matching current payloads'):
            partial_preparation.prepare(dict(request,snapshots={**self.case.snapshots,self.root:stale}))
        (directory/'submitted'/CF_PATH).write_bytes(files[CF_PATH]+b'replaced')
        with self.assertRaisesRegex(ValueError,'Submitted stored lifecycle files changed'):
            partial_preparation.prepare(request)

    def test_receipt_rejects_an_embedded_file_version_reused_from_the_source(self):
        files=self.submit()
        dto,compiled=self.case.prepare(compiler='ibcmd-bootstrap-stored-lifecycle')
        self.check_packet(dto,compiled,files,self.bindings)
        key=self.bindings[CF_PATH]
        original=self.case.coverage['entries'][key]['version']
        next(row for row in dto['externals'] if row['name']==key)['version']=uuid.UUID(original).bytes_le.hex()+'00000000'
        request=dict(cache_directory=str(self.case.cache.directory),
            compilation_directory=str(Path(compiled['review_file']).parent),review_sha256=compiled['review_sha256'],
            executable=self.case.life.request['executable'])
        with self.assertRaisesRegex(ValueError,'Replacement vendor support kept its source version'):
            partial_receipts.register(request,dto,base64.b64decode(dto['data']))


class VendorListOnlyPartialTests(VendorPartialTests):
    embedded = False

    def replace_list(self, *, nested=False, version='2.0'):
        mode=int(not nested)
        raw=f'{{6,{mode},1,{VENDOR},{mode},{ROOT},"{version}","Тест","ТестовыйПоставщик",9,1,0}}'.encode('utf-8-sig')
        path=self.working/vendor.LIST_PATH
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(raw)
        return raw

    def plan(self):
        return repository_baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),
            baseline_id=self.case.basis['baseline_id']))

    def assert_replacement(self,dto,compiled,raw):
        key=self.bindings[vendor.LIST_PATH]
        self.assertIn(key,compiled['changed_records'])
        self.assertEqual(packet_objects(dto)[self.oid][2],{key:raw})
        self.assertEqual(cf_records.read_records(compiled['compiled_cf'],{key})[key],raw)
        row,=[row for row in dto['externals'] if row['name']==key]
        self.assertEqual(row['action'],1)
        self.assertNotEqual(repository_metadata.cached_version(row['version'],packed=False),self.case.coverage['entries'][key]['version'])
        return key,row

    def test_replace_only_list_locally_then_promote_without_a_second_diff(self):
        raw=self.replace_list()
        key=self.bindings[vendor.LIST_PATH]
        plan=self.plan()
        self.assertEqual(plan['changed_files'],[vendor.LIST_PATH])
        self.assertEqual(plan['routed_records'],[dict(name=key,owner_id=self.oid,option='bootstrap-resource',path=vendor.LIST_PATH)])
        dto,compiled=self.case.prepare(compiler='ibcmd-bootstrap-stored-lifecycle')
        _,row=self.assert_replacement(dto,compiled,raw)
        self.assertEqual(compiled['changed_records'],[key])
        self.case.advance(dto,compiled)
        self.assertEqual(self.case.coverage['vendor_support'],self.bindings)
        self.assertEqual(self.case.coverage['entries'][key]['version'],repository_metadata.cached_version(row['version'],packed=False))
        self.assertEqual((Path(self.case.basis['baseline_directory'])/vendor.LIST_PATH).read_bytes(),raw)
        self.assertFalse(self.plan()['has_changes'])

    def test_replace_list_and_change_root(self):
        raw=self.replace_list()
        self.edit_comment()
        dto,compiled=self.case.prepare(compiler='ibcmd-bootstrap-stored-lifecycle')
        key,_=self.assert_replacement(dto,compiled,raw)
        self.assertEqual(set(compiled['changed_records']),{key,self.oid})
        self.case.advance(dto,compiled)
        self.assertFalse(self.plan()['has_changes'])

    def test_replace_list_with_root_child_creation_and_removal(self):
        raw=self.replace_list()
        child=self.case.clone_catalog()
        key=self.bindings[vendor.LIST_PATH]
        plan=self.plan()
        self.assertEqual(plan['vendor_support_record'],key)
        self.assertIn(self.oid,plan['external_snapshot_ids'])
        dto,compiled=self.case.prepare(stored=True)
        self.assert_replacement(dto,compiled,raw)
        self.assertIn(child,dto['new_ids'])
        self.case.advance(dto,compiled)
        self.assertIn(child,self.case.coverage['objects'])
        self.assertFalse(self.plan()['has_changes'])
        raw=self.replace_list(version='3.0')
        path=self.working/'Configuration.xml'
        source=path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(source)
        children=tree[0].find(vendor.MD+'ChildObjects')
        entry=next(item for item in children if item.tag==vendor.MD+'Catalog' and item.text=='CompoundResourceCatalog')
        children.remove(entry)
        path.write_text(xml_namespaces.render(tree,source,scopes),encoding='utf-8')
        dto,compiled=self.case.prepare(stored=True)
        self.assert_replacement(dto,compiled,raw)
        self.assertEqual(dto['removed_ids'],[child])
        self.case.advance(dto,compiled)
        self.assertNotIn(child,self.case.coverage['objects'])
        self.assertFalse(self.plan()['has_changes'])

    def test_list_declaring_nested_cf_requires_the_source_file(self):
        self.replace_list(nested=True)
        with self.assertRaisesRegex(ValueError,'Vendor support output inventory differs'):
            self.plan()

    def test_receipt_requires_the_new_version_of_the_changed_list(self):
        raw=self.replace_list()
        dto,compiled=self.case.prepare(compiler='ibcmd-bootstrap-stored-lifecycle')
        key,_=self.assert_replacement(dto,compiled,raw)
        stale=copy.deepcopy(dto)
        original=self.case.coverage['entries'][key]['version']
        next(value for value in stale['externals'] if value['name']==key)['version']=uuid.UUID(original).bytes_le.hex()+'00000000'
        request=dict(cache_directory=str(self.case.cache.directory),compilation_directory=str(Path(compiled['review_file']).parent),
            review_sha256=compiled['review_sha256'],executable=self.case.life.request['executable'])
        with self.assertRaisesRegex(ValueError,'Replacement vendor support kept its source version'):
            partial_receipts.register(request,stale,base64.b64decode(dto['data']))

    def test_binding_rejects_compiled_list_different_from_submitted_bytes(self):
        raw=self.replace_list()
        self.assertIn(b'"2.0"',raw)
        _,compiled=self.case.prepare(compiler='ibcmd-bootstrap-stored-lifecycle')
        key=self.bindings[vendor.LIST_PATH]
        cf=Path(compiled['compiled_cf'])
        changed=cf.with_name('changed.cf')
        cf_records.replace_records(cf,changed,{key:raw.replace(b'"2.0"',b'"3.0"')})
        changed.replace(cf)
        review_path=Path(compiled['review_file'])
        review=json.loads(review_path.read_bytes())
        review['compiled_cf_sha256']=digest(cf.read_bytes())
        partial_baseline.json_file(review_path,review)
        state=self.case.state
        with self.assertRaisesRegex(ValueError,'Compiled vendor support differs from submitted file'):
            partial_preparation.prepare(dict(cache_directory=str(self.case.cache.directory),
                compilation_directory=str(cf.parent),review_sha256=digest(review_path.read_bytes()),
                repository='fixture',repository_id=state['repository_id'],platform=state['platform'],
                repository_version=state['repository_version'],repository_version_after=state['repository_version'],
                context=self.case.ctx,snapshots=self.case.snapshots))

    def test_list_is_bound_by_native_version_when_export_skips_whole_version_map(self):
        folder = Path(self.case.basis['manifest_file']).parent
        output = self.case.life.case.work/'export-without-version-map'
        shutil.copytree(folder/'xml',output)
        version_map_path = output/'ConfigDumpInfo.xml'
        original = version_map_path.read_bytes()
        version_map_path.unlink()
        report = json.loads((folder/'export-report.json').read_bytes())
        report['output_dir'] = str(output)
        report['export']['files_written'] -= 1
        state, cf = self.case.cache.load_state()
        data = partial_baseline.coverage(state,cf,output,report)
        self.assertEqual(data['vendor_support'],self.bindings)

        tree = ET.fromstring(original)
        key = self.bindings[vendor.LIST_PATH]
        for node in tree.iter():
            if node.get('id')==key:
                node.attrib.pop('configVersion')
        version_map_path.write_bytes(ET.tostring(tree))
        report['export']['files_written'] += 1
        with self.assertRaisesRegex(ValueError,'versions differ from native cache: '+key):
            partial_baseline.coverage(state,cf,output,report)

    def test_existing_basis_without_bindings_recovers_and_ignores_removed_copy(self):
        folder = Path(self.case.basis['manifest_file']).parent
        manifest = json.loads((folder/'manifest.json').read_bytes())
        coverage = partial_baseline.verify(folder,self.case.basis)
        coverage.pop('vendor_support')
        partial_baseline.json_file(folder/'coverage.json',coverage)
        manifest['coverage_sha256'] = digest((folder/'coverage.json').read_bytes())
        marker = dict(schema=1,baseline_id=manifest['baseline_id'],coverage_sha256=manifest['coverage_sha256'])
        for directory in (folder/'xml',self.working):
            partial_baseline.json_file(directory/partial_baseline.MARKER,marker)
        self.case.basis = baseline_publication.publish(self.case.cache,folder,manifest)
        self.assertEqual(partial_baseline.verify(folder,self.case.basis)['vendor_support'],self.bindings)
        partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),
            baseline_id=self.case.basis['baseline_id'],object_ids=[self.oid]))
        old_list = self.working/vendor.LIST_PATH
        self.assertFalse(old_list.exists())
        old_list.write_bytes((folder/'xml'/vendor.LIST_PATH).read_bytes())
        old_list.unlink()
        self.edit_comment()
        dto, compiled = self.case.prepare(compiler='ibcmd-bootstrap-stored-lifecycle')
        self.assert_preserved(dto,compiled)
        self.case.advance(dto,compiled)
        self.assertEqual(self.case.coverage['vendor_support'],self.bindings)
        self.assertFalse(old_list.exists())
