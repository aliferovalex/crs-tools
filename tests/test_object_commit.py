"""Addressed compiler/packet checks over saved native demo, without a server."""
import base64,copy,json,os,re,sys,tempfile,unittest
from unittest import mock
from pathlib import Path
sys.path.insert(0,str(next((Path(__file__).resolve().parents[1]/'src').glob('*/native_metadata.py')).parent))
import commit_artifacts,metadata_context,native_metadata as native,object_commit
import object_xml_changes,packet_builder,metadata_identifiers,ibcmd_backend
from test_repository_cache import snapshot


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class ObjectCommitTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.work=Path(self.temp.name)
        self.fixture=json.loads((Path(__file__).parent/'fixtures/partial_packet_native.json').read_text())
        self.objects=metadata_context.context_objects(self.fixture['context'])
        self.oid=next(key for key,row in self.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('CommonForm'))
        self.set_source(self.oid)

    def set_source(self,oid):
        self.oid=oid;m=self.objects[oid][0]
        snapshots=dict(self.fixture['snapshots'])
        # The saved catalog capture intentionally contains its body only.
        # Hydrate this addressed test from the saved native source CF, not
        # by reading any repository or assuming absent modules are empty.
        cf=self.work/'source.cf';cf.write_bytes(base64.b64decode(self.fixture['source_cf']))
        image=ibcmd_backend.read_cf(cf)
        versions={native.val(value) for value in m[11][1::2]}
        snapshots[oid]=snapshot(oid,copy.deepcopy(self.objects[oid]),image[oid],{key:image[key] for key in versions})
        parent=native.val(m[3])
        while parent!=native.ZERO:
            if parent not in snapshots:snapshots[parent]=snapshot(parent,copy.deepcopy(self.objects[parent]),image[parent],{})
            parent=native.val(self.objects[parent][0][3])
        descriptions={key:dict(class_id=native.val(row[0][2]),parent_id=native.val(row[0][3]),name=native.val(row[0][9])) for key,row in self.objects.items()}
        self.sources=dict(snapshots=list(snapshots.values()),context_unavailable=False,descriptions=descriptions,repository='fixture',
            repository_id=self.fixture['repository_id'],repository_version=self.fixture['repository_version'],
            description=dict(id=oid,class_id=native.val(m[2]),parent_id=native.val(m[3]),name=native.val(m[9]),version=int(native.val(m[5])),deleted=False))
        executable=Path(os.environ['CRS_IBCMD_TEST_EXE'])
        self.original=object_xml_changes.export(executable,self.fixture['platform'],self.sources,oid,self.work/('source-'+oid),verify_form_owner=True)
        self.directory=self.work/('target-'+oid);self.directory.mkdir()
        for name,raw in self.original.items():
            path=self.directory/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        self.request=dict(object_id=oid,expected_version=int(native.val(m[5])),platform=self.fixture['platform'],sources=self.sources,
            executable=str(executable),directory=str(self.directory))

    def test_noop_has_no_packet(self):
        result=object_commit.prepare(self.request);self.assertFalse(result['has_changes']);self.assertNotIn('data',result)

    def test_form_layout_change_uses_only_selected_fragment_records(self):
        name=next(name for name in self.original if name.endswith('/Ext/Form.xml'))
        raw=self.original[name].decode('utf-8-sig');(self.directory/name).write_text(raw.replace('<AutoCommandBar','<AutoTitle>false</AutoTitle><AutoCommandBar'),encoding='utf-8')
        result=object_commit.prepare(self.request)
        self.assertTrue(result['has_changes']);self.assertEqual(result['changed_ids'],[self.oid]);self.assertEqual(result['review']['changed_files'],[name])
        self.assertEqual([row['name'] for row in result['externals'] if row['action']==1],[self.oid+'.0'])

    def test_module_can_be_added_to_existing_form_without_configuration_cf(self):
        name=next(name for name in self.original if name.endswith('/Ext/Form.xml'))
        module=str(Path(name).with_suffix('')/'Module.bsl').replace('\\','/')
        path=self.directory/module;path.parent.mkdir(parents=True);path.write_bytes(b'// addressed form module\r\n')
        result=object_commit.prepare(self.request)
        self.assertTrue(result['has_changes']);self.assertEqual(result['review']['changed_files'],[module])

    def test_catalog_metadata_change_uses_same_object_entry(self):
        oid=next(key for key,row in self.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('Catalog'))
        self.set_source(oid)
        name=next(name for name in self.original if name.endswith('.xml') and '/Ext/' not in name)
        raw=self.original[name].decode('utf-8-sig')
        raw,count=re.subn(r'<((?:\w+:)?Comment)\s*/>',lambda m:'<'+m[1]+'>Addressed metadata</'+m[1]+'>',raw,count=1)
        self.assertEqual(count,1);(self.directory/name).write_text(raw,encoding='utf-8')
        result=object_commit.prepare(self.request);self.assertEqual(result['changed_ids'],[oid])

    def test_stale_version_is_rejected_before_compiler(self):
        with self.assertRaisesRegex(ValueError,'version changed'):object_commit.prepare(dict(self.request,expected_version=999))

    def test_original_and_local_descriptor_crc_bytes_are_preserved(self):
        m=self.objects[self.oid][0]
        import uuid
        self.sources['description'].update(original=uuid.UUID(native.val(m[7])).bytes_le.hex()+'11223344',local=uuid.UUID(native.val(m[8])).bytes_le.hex()+'aabbccdd')
        name=next(name for name in self.original if name.endswith('/Ext/Form.xml'))
        (self.directory/name).write_bytes(self.original[name].replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar'))
        result=object_commit.prepare(self.request)
        self.assertEqual(result['source_descriptions'][0]['original'],self.sources['description']['original'])
        self.assertEqual(result['source_descriptions'][0]['local'],self.sources['description']['local'])

    def test_form_and_module_can_change_together_and_packet_has_one_payload(self):
        name=next(name for name in self.original if name.endswith('/Ext/Form.xml'))
        raw=self.original[name].decode('utf-8-sig');(self.directory/name).write_text(raw.replace('<AutoCommandBar','<AutoTitle>false</AutoTitle><AutoCommandBar'),encoding='utf-8')
        module=str(Path(name).with_suffix('')/'Module.bsl').replace('\\','/')
        path=self.directory/module;path.parent.mkdir(parents=True);path.write_bytes(b'// new module\r\n')
        with mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
            result=object_commit.prepare(self.request)
        assemble.assert_called_once();record=assemble.call_args[0][1][0]
        self.assertEqual(len(record.externals),1)
        self.assertEqual(set(result['review']['changed_files']),{name,module})

    def test_wrong_extra_file_and_missing_definition_are_rejected(self):
        extra=self.directory/'Configuration.xml';extra.write_bytes(b'<MetaDataObject/>')
        with self.assertRaisesRegex(ValueError,'whole selected object'):object_commit.prepare(self.request)
        extra.unlink();definition=next(name for name in self.original if name.endswith('.xml') and '/Ext/' not in name)
        (self.directory/definition).unlink()
        with self.assertRaisesRegex(ValueError,'whole selected object'):object_commit.prepare(self.request)

    def test_lost_layout_edit_is_rejected_by_reverse_export(self):
        name=next(name for name in self.original if name.endswith('/Ext/Form.xml'))
        raw=self.original[name].decode('utf-8-sig');(self.directory/name).write_text(raw.replace('<AutoCommandBar','<AutoTitle>false</AutoTitle><AutoCommandBar'),encoding='utf-8')
        def ignored(driver,*args):
            import shutil
            shutil.copyfile(args[2],args[3]);return dict(ok=True)
        with mock.patch.object(ibcmd_backend.Compiler,'execute',ignored):
            with self.assertRaisesRegex(ValueError,'reverse export differs'):object_commit.prepare(self.request)

    def test_source_owner_child_map_must_prove_form_owner(self):
        parent=native.val(self.objects[self.oid][0][3]);sources=copy.deepcopy(self.sources)
        sources['snapshots']=[encoded for encoded in sources['snapshots']
                              if native.val(native.Parser(native.read_record(native.decode_storage(encoded),12)[0].decode('utf-8-sig')).documents()[0][1])!=parent]
        with self.assertRaises(ValueError):object_commit.prepare(dict(self.request,sources=sources))

    def test_current_packet_can_be_sealed_for_common_plan_and_commit(self):
        name=next(name for name in self.original if name.endswith('/Ext/Form.xml'))
        (self.directory/name).write_bytes(self.original[name].replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar'))
        result=object_commit.prepare(self.request);output=self.work/'prepared';output.mkdir();(output/'packet.bin').write_bytes(base64.b64decode(result['data']))
        fields=('repository_version','repository','platform','version_code','version_code_resolved','changed_ids','new_ids','removed_ids','descriptions','requested','externals','verification')
        saved=commit_artifacts.save(dict(directory=str(output),binding=dict(url='tcp://127.0.0.1:1/fixture',repository='fixture',platform=self.fixture['platform'],repository_id=self.fixture['repository_id']),
            packet={key:result[key] for key in fields},sources=result['source_descriptions']))
        self.assertTrue(saved['prepared_sha256'])

    def test_root_context_does_not_require_root_external_payloads(self):
        import external_data
        parent=native.val(self.objects[self.oid][0][3])
        encoded=self.fixture['snapshots'][parent]
        row=external_data.extract_many(native.decode_storage(encoded),{parent},partial_externals=True)[parent]
        self.assertEqual(row['externals'],[]);self.assertGreater(int(native.val(self.objects[parent][0][11][0])),0)
        name=next(name for name in self.original if name.endswith('/Ext/Form.xml'))
        raw=self.original[name].decode('utf-8-sig');(self.directory/name).write_text(raw.replace('<AutoCommandBar','<AutoTitle>false</AutoTitle><AutoCommandBar'),encoding='utf-8')
        result=object_commit.prepare(self.request);self.assertEqual(result['changed_ids'],[self.oid])


if __name__=='__main__':unittest.main()
