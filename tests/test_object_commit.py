"""Addressed compiler/packet checks over saved native demo, without a server."""
import base64,copy,hashlib,json,os,re,sys,tempfile,unittest
from unittest import mock
from pathlib import Path
sys.path.insert(0,str(next((Path(__file__).resolve().parents[1]/'src').glob('*/native_metadata.py')).parent))
import commit_artifacts,metadata_context,native_metadata as native,object_commit
import object_bootstrap,object_xml_changes,packet_builder,metadata_identifiers,ibcmd_backend
from test_repository_cache import snapshot


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class AddressedCfeFormTests(unittest.TestCase):
    def test_scoped_form_files_preserve_body_and_hash_the_packed_stream(self):
        import external_data
        import repository_metadata
        from configuration_version import _extract_packet_storage

        fixture=json.loads((Path(__file__).parent/'fixtures/native_addressed_cfe_form.json').read_text(encoding='utf-8'))
        files=fixture.pop('files')
        oid=fixture['object_id']
        with tempfile.TemporaryDirectory() as temporary:
            work=Path(temporary)
            directory=work/'xml'
            for name,value in files.items():
                path=directory/name
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(base64.b64decode(value))
            packet=work/'packet.bin'
            request=dict(fixture,directory=str(directory),packet_output=str(packet),executable=os.environ['CRS_IBCMD_TEST_EXE'])
            with mock.patch.object(object_bootstrap.Context,'__init__',side_effect=AssertionError('Full graph requested')):
                result=object_commit.prepare(request)
            self.assertEqual(result['changed_ids'],[oid])
            self.assertEqual(result['source_metadata_revision'],6)
            self.assertTrue(result['version_code_resolved'])
            self.assertEqual(result['version_code'],'1.0.0.0')
            self.assertEqual(set(result['review']['changed_files']),files.keys())
            self.assertEqual(len(result['externals']),1)

            _,source,source_body,_=next(
                row for encoded in fixture['sources']['snapshots']
                for row in external_data.iter_native(native.decode_storage(encoded),partial_externals=True) if row[0]==oid)
            storage=work/'storage.bin'
            with packet.open('rb') as handle:
                _extract_packet_storage(handle,storage)
            (key,header,body,streams),=external_data.iter_native(external_data.VersionIndex(storage.read_bytes()))
            self.assertEqual((key,body),(oid,source_body))
            stream=oid+'.0'
            self.assertEqual(set(streams),{stream})
            digest=hashlib.sha1(streams[stream]).hexdigest()
            self.assertEqual(repository_metadata.stream_versions(header[0]),{stream:digest})
            self.assertEqual(result['externals'],[dict(object_id=oid,name=stream,version=digest,action=1)])
            for slot in (1,2,3,4,9,10,12,13,14,15,16):
                self.assertEqual(native.render(header[0][slot]),native.render(source[0][slot]))

            rejected=work/'rejected.bin'
            def preserve_source(request,work,root,root_body,route,stream,saved,before,original,target):
                return before
            with mock.patch.object(object_commit,'bootstrap_addressed_form',side_effect=preserve_source):
                with self.assertRaisesRegex(ValueError,'reverse export differs from whole target files'):
                    object_commit.prepare(dict(request,packet_output=str(rejected)))
            self.assertFalse(rejected.exists())

    def test_descriptor_revision_six_checks_the_last_four_bytes(self):
        import repository_metadata

        fixture=json.loads((Path(__file__).parent/'fixtures/native_addressed_cfe_form.json').read_text(encoding='utf-8'))
        description=fixture['sources']['description']
        _,saved,_,_=object_commit.source(fixture,complete=False)
        expected=description['local']
        self.assertEqual(repository_metadata.version_bytes(saved[0],8).hex(),expected)
        description['local']=expected[:32]+('ffffffff' if expected.endswith('00000000') else '00000000')
        with self.assertRaisesRegex(ValueError,'local version differs from snapshot'):
            object_commit.source(fixture,complete=False)

    def test_scoped_module_only_matches_preparation_with_original_layout(self):
        import agent_object
        import external_data
        from configuration_version import _extract_packet_storage

        fixture=json.loads((Path(__file__).parent/'fixtures/native_addressed_cfe_form.json').read_text(encoding='utf-8'))
        files=fixture['files']
        oid=fixture['object_id']
        executable=os.environ['CRS_IBCMD_TEST_EXE']
        sources=fixture['sources']
        version=sources['repository_version']
        snapshot,source_body=next((encoded,row[2]) for encoded in sources['snapshots']
            for row in external_data.iter_native(native.decode_storage(encoded),partial_externals=True) if row[0]==oid)
        probe=dict(snapshots={oid:snapshot},repository_version_after=version,platform=fixture['platform'],**{
            field:sources[field] for field in ('repository_version','repository_id','repository')})
        scoped=dict(object_id=oid,format='xml',scoped=True,context_names=[])

        def reader(params):
            if params==dict(snapshot_ids=[oid],streams=[],include_context=False):return probe
            self.assertEqual(params,scoped,'Scoped form preparation requested the full graph')
            return sources

        def checker(key):
            self.assertEqual(key,oid)
            return {field:sources[field] for field in ('repository_id','repository_version','description')}

        config=dict(platform=fixture['platform'],ibcmd=executable,url='tcp://127.0.0.1:1/fixture')
        module,=(name for name in files if name.endswith('.bsl'))
        layout,=(name for name in files if name.endswith('.xml'))
        with tempfile.TemporaryDirectory() as temporary:
            work=Path(temporary)
            original=object_xml_changes.export(Path(executable),fixture['platform'],sources,oid,work/'original',verify_form_owner=True)
            packets=[]
            working=work/'xml'
            path=working/module
            path.parent.mkdir(parents=True)
            path.write_bytes(base64.b64decode(files[module]))
            params=dict(object_id=oid,expected_version=fixture['expected_version'],directory=str(working))
            for name,include_layout in (('module-only',False),('module-and-layout',True)):
                if include_layout:(working/layout).write_bytes(original[layout])
                output=work/name
                output.mkdir()
                result=agent_object.prepare(dict(params,output_directory=str(output)),config,reader,checker)
                self.assertEqual(result['plan']['changed_files'],[module])
                packet=commit_artifacts.artifact(output)['packet']
                self.assertEqual(packet['changed_ids'],[oid])
                storage=work/(name+'.bin')
                with (output/'packet.bin').open('rb') as handle:
                    _extract_packet_storage(handle,storage)
                (key,_,body,streams),=external_data.iter_native(external_data.VersionIndex(storage.read_bytes()))
                self.assertEqual((key,body,set(streams)),(oid,source_body,{oid+'.0'}))
                digest=hashlib.sha1(streams[oid+'.0']).hexdigest()
                self.assertEqual(packet['externals'],[dict(object_id=oid,name=oid+'.0',version=digest,action=1)])
                packets.append(streams)
            self.assertEqual(packets[0],packets[1])

            (working/layout).unlink()
            foreign=working/'CommonForms/Other/Ext/Form/Module.bsl'
            foreign.parent.mkdir(parents=True)
            path.rename(foreign)
            output=work/'rejected'
            output.mkdir()
            with self.assertRaisesRegex(ValueError,'do not belong to the selected managed form'):
                agent_object.prepare(dict(params,output_directory=str(output)),config,reader,checker)
            self.assertFalse(any(output.iterdir()))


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

    def test_scoped_form_donor_uses_the_repository_registration_and_stream(self):
        import uuid
        import agent_object
        import external_data
        import native_form_reader
        from configuration_version import _extract_packet_storage

        layout=next(name for name in self.original if name.endswith('/Ext/Form.xml'))
        module=layout.removesuffix('.xml')+'/Module.bsl'
        (self.directory/layout).write_bytes(self.original[layout].replace(
            b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar',1))
        (self.directory/module).parent.mkdir(exist_ok=True)
        (self.directory/module).write_bytes(b'// scoped form donor\r\n')
        compiled_packet=self.work/'compiled.bin'
        object_commit.prepare(dict(self.request,packet_output=str(compiled_packet)))
        storage=self.work/'storage.bin'
        with compiled_packet.open('rb') as handle:
            _extract_packet_storage(handle,storage)
        (oid,_,source_body,streams),=external_data.iter_native(external_data.VersionIndex(storage.read_bytes()))
        self.assertEqual(oid,self.oid)
        stream=self.oid+'.0'
        foreign_root=native.text_bytes([[native.atom(2),native.atom(str(uuid.uuid4()))]])
        donor=self.work/'donor.cf'
        ibcmd_backend.replace_records(self.work/'source.cf',donor,{'root':foreign_root,stream:native.inflate(streams[stream])})
        declaration=layout.removesuffix('/Ext/Form.xml')+'.xml'
        (self.directory/declaration).unlink()
        request=dict(self.request,form_cf=str(donor),_scoped_form_donor=True)
        with mock.patch.object(object_bootstrap.Context,'__init__',side_effect=AssertionError('Full graph requested')):
            result=object_commit.prepare(request)
        self.assertEqual(result['changed_ids'],[self.oid])
        self.assertEqual(result['requested'][0]['id'],self.oid)
        self.assertEqual(result['review']['supplied_form_records'],[stream])
        self.assertEqual(set(result['review']['changed_files']),{layout,module})
        self.assertEqual(result['verification'][0]['body_sha256'],hashlib.sha256(native.inflate(source_body)).hexdigest())
        self.assertEqual([row['name'] for row in result['externals'] if row['action']==1],[stream])

        def reader(params):
            self.assertEqual(params,dict(object_id=self.oid,format='xml',scoped=True,context_names=[],
                                         managed_form_stream_only=True))
            return self.sources

        def checker(key):
            self.assertEqual(key,self.oid)
            return {field:self.sources[field] for field in ('repository_id','repository_version','description')}

        output=self.work/'published'
        output.mkdir()
        params=dict(object_id=self.oid,expected_version=request['expected_version'],directory=str(self.directory),
                    form_cf=str(donor),output_directory=str(output))
        config=dict(platform=request['platform'],ibcmd=request['executable'],url='tcp://127.0.0.1:1/fixture')
        published=agent_object.prepare(params,config,reader,checker)
        artifact=commit_artifacts.artifact(output)
        self.assertEqual(artifact['packet']['changed_ids'],[self.oid])
        self.assertEqual(published['plan']['supplied_form_records'],[stream])
        self.assertFalse(published['captured'] or published['committed'])

        import native_collections
        parent=self.sources['description']['parent_id']
        body=ibcmd_backend.read_records(donor,{parent})[parent]
        registration=native_collections.project_members(body,parent,'Configuration',self.fixture['platform'],set())
        wrong=self.work/'wrong-parent.cf'
        ibcmd_backend.replace_records(donor,wrong,{parent:registration})
        with self.assertRaisesRegex(ValueError,'did not register the existing form'):
            object_commit.prepare(dict(request,form_cf=str(wrong)))

        def changed_stream(edit,name,error):
            body=native_form_reader.bundle(native.inflate(streams[stream]))
            edit(body)
            bad=self.work/name
            ibcmd_backend.replace_records(donor,bad,{stream:native.text_bytes([body])})
            with self.assertRaisesRegex(ValueError,error):
                object_commit.prepare(dict(request,form_cf=str(bad)))

        changed_stream(lambda body:body.append(native.atom(0)),'service.cf','changed native service fields')
        changed_stream(lambda body:body[1].append(native.atom(uuid.uuid4())),'link.cf','changed native metadata dependencies')

    def test_extra_file_and_standalone_form_without_context_are_rejected(self):
        extra=self.directory/'Configuration.xml';extra.write_bytes(b'<MetaDataObject/>')
        with self.assertRaisesRegex(ValueError,'whole selected object'):object_commit.prepare(self.request)
        extra.unlink();definition=next(name for name in self.original if name.endswith('.xml') and '/Ext/' not in name)
        (self.directory/definition).unlink()
        with self.assertRaises(object_bootstrap.ContextRequired):object_commit.prepare(self.request)

    def test_lost_layout_edit_requires_fallback_context(self):
        name=next(name for name in self.original if name.endswith('/Ext/Form.xml'))
        raw=self.original[name].decode('utf-8-sig');(self.directory/name).write_text(raw.replace('<AutoCommandBar','<AutoTitle>false</AutoTitle><AutoCommandBar'),encoding='utf-8')
        def ignored(request,platform,oid,source_objects,before,*args):
            return before
        with mock.patch.object(object_commit,'overlay',side_effect=ignored) as overlay:
            with self.assertRaises(object_bootstrap.ContextRequired):object_commit.prepare(self.request)
        overlay.assert_called_once()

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
