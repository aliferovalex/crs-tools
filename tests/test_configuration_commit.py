"""ibcmd-only preparation, source guards and one final repository package."""
import base64,os,types,uuid
import copy
import json
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'Сериализация'))
import configuration_commit as commit
import compiled_metadata
import ibcmd_backend
import metadata_context
import native_metadata as s
import serialization_context
import compiled_image,native_content,metadata_identifiers


class ConfigurationCommitTests(unittest.TestCase):
    def setUp(self):
        self.fixture = Path(__file__).with_name('fixtures') / 'ibcmd_document'
        self.case = json.loads((self.fixture / 'request.json').read_text(encoding='utf-8'))
        self.request = copy.deepcopy(self.case['request'])
        for key in ('directory', 'baseline_directory'):
            self.request[key] = str(self.fixture / self.request[key])
        for oid,docs in metadata_context.context_objects(self.request['context']).items():
            if oid not in self.request['snapshots']:
                self.request['snapshots'][oid]=base64.b64encode(s.storage([s.text_bytes(docs),s.compress(s.native_body_bytes([[s.atom(oid)]]))],s.text_bytes([[s.atom(0)]]))).decode()
                self.request['originals'][oid]=uuid.UUID(s.val(docs[0][7])).bytes_le.hex()+'00000000'
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        placeholder = Path(self.temp.name) / 'compiler'
        placeholder.write_bytes(b'placeholder')
        self.request['compiler'] = dict(backend='ibcmd', executable=str(placeholder), base_cf=str(placeholder))

    def prepared(self, compiler, request, plan, changes, objects):
        compiler.object_ids = {row['object_id'] for row in changes}
        compiler.before = {key: value.encode('utf-8') for key, value in self.case['before'].items()}
        compiler.after = {key: value.encode('utf-8') for key, value in self.case['after'].items()}
        compiler.delta=compiled_image.Delta(compiler.before,compiler.after,compiler.before,compiler.after,{})
        target = commit.export.inventory(request['directory'])[2]
        for row in changes:
            compiled_metadata.validate_xml(row, Path(request['baseline_directory']),
                                          Path(request['directory']), Path(target[row['object_id']]['path']))

    def test_no_default_compiler_or_fallback(self):
        self.request.pop('compiler')
        with self.assertRaisesRegex(ValueError, 'Compiler requires'):
            commit.serialize(self.request)

    def test_history_version_comes_from_verified_target_root(self):
        request=copy.deepcopy(self.request)
        for key in ('directory','baseline_directory'):
            folder=Path(self.temp.name)/key;shutil.copytree(request[key],folder);request[key]=str(folder)
            root=folder/'Configuration.xml';raw=root.read_bytes()
            self.assertIn(b'<Version/>',raw)
            root.write_bytes(raw.replace(b'<Version/>',b'<Version>2.6 &amp; new</Version>'))
        plan=commit.export.plan(request)
        for key in ('target_fingerprint','baseline_fingerprint'):request[key]=plan[key]
        with mock.patch.object(ibcmd_backend.Compiler,'prepare',autospec=True,side_effect=self.prepared):
            result=commit.serialize(request)
        self.assertEqual(result['version_code'],'2.6 & new')
        self.assertTrue(result['version_code_resolved'])

    def test_compiler_error_propagates_without_building_a_packet(self):
        with mock.patch.object(ibcmd_backend.Compiler, 'prepare', side_effect=ValueError('upstream rejected type')), \
                mock.patch.object(commit.packets, 'assemble') as assemble:
            with self.assertRaisesRegex(ValueError, 'upstream rejected type'):
                commit.serialize(self.request)
            assemble.assert_not_called()

    def test_native_content_is_packed_once_using_the_verified_context_index(self):
        with mock.patch.object(ibcmd_backend.Compiler, 'prepare', autospec=True, side_effect=self.prepared), \
                mock.patch.object(metadata_context,'context_metadata',side_effect=AssertionError('Unexpected context rescan')), \
                mock.patch.object(metadata_context,'context_objects',wraps=metadata_context.context_objects) as read_context, \
                mock.patch.object(commit.packets, 'assemble', wraps=commit.packets.assemble) as assemble:
            result = commit.serialize(self.request)
        self.assertEqual(assemble.call_count, 1)
        self.assertEqual(read_context.call_count,1)
        records = assemble.call_args.args[1]
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(s.inflate(record.body), self.case['after'][record.object_id].encode('utf-8'))
        self.assertEqual(result['changed_ids'], [record.object_id])
        self.assertEqual(result['new_ids'], [])
        self.assertEqual(result['removed_ids'], [])
        self.assertEqual(len(result['requested']), len(metadata_context.context_objects(self.request['context'])))

    def test_changed_directory_fingerprint_rejected_before_compilation(self):
        self.request['target_fingerprint'] = 'changed'
        with mock.patch.object(ibcmd_backend.Compiler, 'prepare') as prepare:
            with self.assertRaisesRegex(ValueError, 'directories changed'):
                commit.serialize(self.request)
            prepare.assert_not_called()

    def test_rename_keeps_uuid_and_updates_committed_name_and_descriptor(self):
        target=Path(self.temp.name)/'renamed';shutil.copytree(self.request['directory'],target)
        old='CRSAPI_TestDocument';new='RenamedDocument'
        for path in target.rglob('*.xml'):
            if path.name=='ConfigDumpInfo.xml':continue
            path.write_text(path.read_text(encoding='utf-8-sig').replace(old,new),encoding='utf-8')
        (target/'Documents'/(old+'.xml')).rename(target/'Documents'/(new+'.xml'))
        self.request['directory']=str(target)
        self.request['target_fingerprint']=commit.export.plan(self.request)['target_fingerprint']
        oid=next(iter(self.case['after']))
        def prepare(compiler,request,plan,changes,objects):
            self.prepared(compiler,request,plan,changes,objects)
            compiler.after[oid]=compiler.after[oid].replace(old.encode(),new.encode())
        context_read=commit.contexts.read
        for empty_descriptor in (False,True):
            def read(*args,**kwargs):
                frame=context_read(*args,**kwargs)
                if empty_descriptor:frame.saved[0][15]=s.atom('',True)
                return frame
            with self.subTest(empty_descriptor=empty_descriptor),mock.patch.object(commit.contexts,'read',side_effect=read),mock.patch.object(ibcmd_backend.Compiler,'prepare',autospec=True,side_effect=prepare),mock.patch.object(commit.packets,'assemble',wraps=commit.packets.assemble) as assemble:
                result=commit.serialize(self.request)
                record=next(row for row in assemble.call_args.args[1] if row.object_id==oid)
                metadata=s.Parser(record.metadata.decode('utf-8-sig')).documents()[0]
                self.assertEqual(s.val(metadata[9]),new)
                if empty_descriptor:self.assertEqual(s.val(metadata[15]),'')
                else:self.assertTrue(s.val(metadata[15]).endswith(new))
                self.assertEqual(result['new_ids'],[]);self.assertEqual(result['removed_ids'],[])

    def test_compiler_rebuilt_object_is_included_even_when_its_xml_did_not_change(self):
        from native_storage_file import write

        objects=metadata_context.context_objects(self.request['context'])
        dependent=next(oid for oid,docs in objects.items() if s.val(docs[0][2])==metadata_identifiers.class_id('Catalog'))
        changed_body=s.native_body_bytes([[s.atom(dependent),s.atom(1)]])
        source_body=s.native_body_bytes([[s.atom(dependent),s.atom(0)]])
        original_content=ibcmd_backend.Compiler.content
        def prepare(compiler,request,plan,changes,objects):
            self.prepared(compiler,request,plan,changes,objects)
            compiler.before[dependent]=source_body
            compiler.after[dependent]=changed_body
            compiler.delta=compiled_image.Delta(compiler.before,compiler.after,compiler.before,compiler.after,{})
            compiler.object_ids.update(compiler.delta.objects)
        def content(compiler,request,change,objects):
            if change['object_id']!=dependent:return original_content(compiler,request,change,objects)
            frame=serialization_context.complete_frame(request,dependent,objects)
            return native_content.ObjectContent(copy.deepcopy(frame.docs),compiler.after[dependent],[],[])

        import hashlib
        manifest=[s.atom(0),s.atom(len(objects))]
        payloads=[]
        for oid,docs in objects.items():
            frame=serialization_context.complete_frame(self.request,oid,objects)
            metadata=s.text_bytes(docs)
            body=s.compress(source_body) if oid==dependent else frame.data
            streams=serialization_context.external_versions(docs[0][11])
            payloads.extend((metadata,body))
            manifest.extend([s.atom(oid),s.atom(hashlib.sha1(metadata).hexdigest(),True),
                             s.atom(hashlib.sha1(body).hexdigest(),True),s.atom(len(streams))])
            for name in streams:
                packed=s.compress(b'cached test stream')
                manifest.extend([s.atom(name,True),s.atom(hashlib.sha1(packed).hexdigest(),True)])
                payloads.append(packed)
        path=Path(self.temp.name)/'version.bin'
        write(path,payloads,s.text_bytes([manifest]))
        cached=dict(self.request,cached_version_source=True,storage_file=str(path))
        for key in ('snapshots','originals','storage'):
            cached.pop(key,None)

        for request in (self.request,cached):
            with self.subTest(cached=request is cached), \
                 mock.patch.object(ibcmd_backend.Compiler,'prepare',autospec=True,side_effect=prepare), \
                 mock.patch.object(ibcmd_backend.Compiler,'content',autospec=True,side_effect=content), \
                 mock.patch.object(commit.packets,'assemble',wraps=commit.packets.assemble) as assemble:
                result=commit.serialize(request)
                self.assertIn(dependent,result['changed_ids'])
                records={row.object_id:row for row in assemble.call_args.args[1]}
                self.assertEqual(len(records),2)
                self.assertEqual(s.inflate(records[dependent].body),changed_body)
                if request is cached:
                    self.assertIn(dependent,{row['id'] for row in result['source_descriptions']})

    def test_xml_change_without_native_or_position_change_does_not_make_a_packet(self):
        def prepare(compiler,request,plan,changes,objects):
            self.prepared(compiler,request,plan,changes,objects)
            compiler.after=dict(compiler.before)
            compiler.delta=compiled_image.Delta(compiler.before,compiler.after,compiler.before,compiler.after,{})
        with mock.patch.object(ibcmd_backend.Compiler,'prepare',autospec=True,side_effect=prepare),mock.patch.object(commit.packets,'assemble') as assemble:
            with self.assertRaisesRegex(ValueError,'no native or position changes'):commit.serialize(self.request)
            assemble.assert_not_called()

    def test_stale_repository_version_rejected_before_compilation(self):
        oid = next(iter(self.request['originals']))
        self.request['originals'][oid] = '00' * 20
        with mock.patch.object(ibcmd_backend.Compiler, 'prepare') as prepare:
            with self.assertRaises(ValueError):
                commit.serialize(self.request)
            prepare.assert_not_called()

    def test_context_and_snapshot_mismatch_rejected(self):
        oid = next(iter(self.request['snapshots']))
        frame = serialization_context.read(dict(self.request, snapshot=self.request['snapshots'][oid]), oid)
        index=metadata_context.context_objects(self.request['context'])
        indexed=serialization_context.read(dict(snapshot=self.request['snapshots'][oid]),oid,context_objects=index)
        self.assertEqual((indexed.saved,indexed.docs,indexed.data),(frame.saved,frame.docs,frame.data))
        index[oid][0][9]=s.atom('Different object',True)
        with self.assertRaisesRegex(ValueError, 'fields=9'):
            serialization_context.read(dict(snapshot=self.request['snapshots'][oid]),oid,context_objects=index)

    def test_cli_reports_missing_compiler_without_success_payload(self):
        self.request.pop('compiler')
        source = Path(self.temp.name) / 'request.json'
        target = Path(self.temp.name) / 'result.json'
        source.write_text(json.dumps(self.request), encoding='utf-8')
        result = subprocess.run([sys.executable, str(Path(commit.__file__)), str(source), str(target)],
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0)
        report = json.loads(target.read_text(encoding='utf-8'))
        self.assertFalse(report['ok'])
        self.assertIn('Compiler requires', report['error'])
        self.assertNotIn('data', report)


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class StructuralPlanningTests(unittest.TestCase):
    def test_plan_assigns_only_each_parents_structural_changes_in_order(self):
        from test_repository_cache import docs

        root, left, right, old_left, old_right, added_left, added_right, another_left = (
            str(uuid.UUID(int=i)) for i in range(1, 9))
        old = {left: root, right: root, old_left: left, old_right: right}
        new = {left: root, right: root, added_left: left, added_right: right, another_left: left}
        objects = {oid: docs(oid, parent) for oid, parent in old.items()}
        baseline = {oid: dict(parent_id=parent) for oid, parent in old.items()}
        target = {oid: dict(parent_id=parent) for oid, parent in new.items()}
        order = [left, right, added_right, another_left, added_left]
        plan = dict(
            operations=[dict(operation='Изменение' if oid in old else 'Создание',
                             object_id=oid, kind='Catalog', xml_path=oid) for oid in order]
                       + [dict(operation='Удаление', object_id=oid) for oid in (old_right, old_left)],
            removed_ids=[old_right, old_left],
            new_ids=[added_right, another_left, added_left],
        )
        request = dict(directory='target', baseline_directory='baseline')
        with mock.patch.object(commit.export, 'plan', return_value=plan), \
             mock.patch.object(commit.export, 'inventory', side_effect=[(None,None,baseline,None),(None,None,target,None)]), \
             mock.patch.object(commit.preparation, 'read', return_value='XML'):
            _, changes = commit.prepare(request, objects=objects)
        self.assertEqual([row['object_id'] for row in changes], order)
        self.assertEqual(list(changes[0]['_removed_children']), [old_left])
        self.assertEqual(list(changes[0]['_new_children']), [another_left, added_left])
        self.assertEqual(list(changes[1]['_removed_children']), [old_right])
        self.assertEqual(list(changes[1]['_new_children']), [added_right])
        self.assertTrue(all(row['_new'] and not row['_removed_children'] and not row['_new_children'] for row in changes[2:]))

    def test_new_graph_keeps_descriptor_preorder_and_rejects_duplicate_descendant(self):
        from test_repository_cache import docs

        root, left, right, child = (str(uuid.UUID(int=i)) for i in range(1, 5))
        objects = {root:docs(root,s.ZERO), left:docs(left,root), right:docs(right,root)}
        kept = copy.deepcopy(objects)
        kept[child] = docs(child,left)
        kind = metadata_identifiers.class_id('Catalog')
        kept[root][0][12] = metadata_context.children_row({kind:[left,right]})
        kept[left][0][12] = metadata_context.children_row({kind:[child]})
        graph = commit.final_graph(objects, kept, [root], set(), [child])
        row = graph[6][2]
        self.assertEqual(int(s.val(row[0])), 4)
        self.assertEqual([s.val(value) for value in row[1::2]], [root,left,child,right])
        kept[right][0][12] = metadata_context.children_row({kind:[child]})
        with self.assertRaisesRegex(ValueError, 'Cyclic final creation tree'):
            commit.final_graph(objects, kept, [root], set(), [child])


class CompleteStandaloneTests(unittest.TestCase):
    def setUp(self):
        import repository_baseline,repository_cache
        from test_partial_structure_preparation import PartialStoredPreparationTests,packet_objects,source_docs
        from test_repository_cache import context

        fixture=PartialStoredPreparationTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture=fixture
        case=fixture.case
        self.cache=case.cache;self.executable=case.compiler;self.root=case.ids['Configuration']
        self.objects=metadata_context.context_objects(case.data['context'])
        self.state,_=self.cache.load_state()
        fixture.initialize_opaque_root('complete-standalone-seed',{self.root})
        module=case.working/'Ext/SessionModule.bsl'
        module.parent.mkdir(parents=True,exist_ok=True)
        module.write_bytes(b'// module for stock standalone export\r\n')
        with fixture.hide_from_export({self.root}):
            dto,compiled=fixture.prepare()
        self.objects[self.root]=source_docs(packet_objects(dto)[self.root][0])
        self.state['objects']=repository_cache.inventory(context(self.objects))[1]
        self.state['repository_version']=str(uuid.uuid4())
        self.image=ibcmd_backend.read_cf(compiled['compiled_cf'])
        self.image['versions']=repository_cache.service_versions(self.image,self.state['objects'])
        generation=self.cache.publish(self.image,self.state)['generation']
        self.basis=repository_baseline.run(dict(mode='initialize',cache_directory=str(self.cache.directory),
            generation=generation,executable=self.executable,working_directory=str(case.work/'complete-standalone-work')))
        self.working=Path(self.basis['working_directory'])
        records=commit.export.inventory(self.working)[2]
        self.plan_id=next(oid for oid,row in records.items() if row['kind']=='ExchangePlan')
        self.plan_name='ExchangePlan.'+records[self.plan_id]['name']
        self.catalog=case.ids['Catalog']
        self.catalog_path=self.working/records[self.catalog]['path']
        self.key=next(key for key in self.state['objects'][self.root]['externals'] if key.endswith('.f'))
        self.module_key=next(key for key in self.state['objects'][self.root]['externals'] if key.endswith('.7'))

    def prepare_and_advance(self,*,use_git=False,original_crcs=None,file_storage=False,expected_route=None):
        import repository_baseline,repository_cache
        from test_partial_structure_preparation import packet_objects,source_docs
        from test_repository_cache import context

        old_state,source=self.cache.load_state()
        request=dict(context=context(self.objects),repository_id=old_state['repository_id'],
            repository='fixture',platform=old_state['platform'],repository_version=old_state['repository_version'],
            repository_version_after=old_state['repository_version'],directory=str(self.working),
            baseline_directory=self.basis['baseline_directory'],
            compiler=dict(backend='ibcmd',executable=self.executable,base_cf=str(source)),
            baseline_update=dict(cache_directory=str(self.cache.directory),baseline_id=self.basis['baseline_id'],
                generation=old_state['generation'],use_git=use_git))
        plan,_=commit.prepare(request)
        request.update(target_fingerprint=plan['target_fingerprint'],baseline_fingerprint=plan['baseline_fingerprint'])
        source_request=dict(request,snapshot_ids=[] if file_storage else plan['snapshot_ids'])
        if file_storage:source_request['storage_output']=str(self.fixture.case.work/(uuid.uuid4().hex+'.bin'))
        source_data=self.cache.source(source_request)
        if file_storage:
            self.assertFalse(source_data['snapshots'])
            request.update(storage_file=source_data['storage_file'],cached_version_source=True)
        else:
            request['storage']=source_data['storage']
            request['snapshots']={row['object_id']:row['snapshot'] for row in source_data['snapshots']}
            crcs=original_crcs or {}
            request['originals']={oid:uuid.UUID(row['original']).bytes_le.hex()+crcs.get(oid,'00000000') for oid,row in old_state['objects'].items()}
        with ibcmd_backend.Compiler(request) as driver:
            dto=commit.compile_configuration(request,driver)
            if expected_route is not None:self.assertEqual(driver.route,expected_route)
            image=driver.after
        if file_storage:
            source_ids=dto['changed_ids']+dto['removed_ids']
            self.assertEqual([row['id'] for row in dto['source_descriptions']],source_ids)
            for row in dto['source_descriptions']:
                oid=row['id'];header=self.objects[oid][0]
                self.assertEqual(row['original'],uuid.UUID(old_state['objects'][oid]['original']).bytes_le.hex()+'00000000')
                self.assertEqual(row['local'],uuid.UUID(old_state['objects'][oid]['local']).bytes_le.hex()+'00000000')
                self.assertEqual((row['version_number'],row['self_version_number']),(int(s.val(header[5])),int(s.val(header[6]))))
        sent=packet_objects(dto)
        for oid in dto['removed_ids']:self.objects.pop(oid)
        for oid,(docs,body,streams) in sent.items():
            self.assertEqual(body,image[oid])
            self.assertEqual(streams,{key:image[key] for key in streams})
            self.objects[oid]=source_docs(docs)
        state=dict(old_state,objects=repository_cache.inventory(context(self.objects))[1],repository_version=str(uuid.uuid4()))
        image['versions']=repository_cache.service_versions(image,state['objects'])
        generation=self.cache.publish(image,state)['generation']
        self.basis=repository_baseline.run(dict(dto['baseline_update'],mode='advance',generation=generation,packet=dto['data']))
        self.state=state;self.image=image
        return dto,sent

    def test_complete_xml_retains_verified_root_owner_of_changed_catalog(self):
        from xml.etree import ElementTree as E
        import commit_artifacts,repository_cache,xml_namespaces
        from test_partial_inline import PartialInlineTests
        from test_repository_cache import context,snapshot

        catalog=self.catalog
        row=self.objects[catalog]
        position=int(s.val(row[0][10]))+100
        row[0][10]=s.atom(position)
        retained=self.objects[self.plan_id][0]
        retained_position=int(s.val(retained[10]))+200
        retained[4]=s.atom(self.root);retained[10]=s.atom(retained_position)
        def set_owner(owner):
            row[0][4]=s.atom(owner)
            self.state['objects']=repository_cache.inventory(context(self.objects))[1]
            self.cache.publish(self.image,self.state)
        inline=PartialInlineTests()
        inline.path=self.catalog_path;inline.q=commit.export.Q;inline.feature=str(uuid.uuid4())
        inline.add_attribute()
        raw=self.catalog_path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        attribute=next(node for node in tree.iter(inline.q+'Attribute') if node.get('uuid')==inline.feature)
        props=attribute.find(inline.q+'Properties')
        types=props.find(inline.q+'Type');types[:]=[]
        E.SubElement(types,'{http://v8.1c.ru/8.1/data/core}Type').text='cfg:CatalogRef.'+s.val(row[0][9])
        fill=props.find(inline.q+'FillValue');fill.clear()
        fill.set('{http://www.w3.org/2001/XMLSchema-instance}nil','true')
        tree.set('xmlns:cfg','http://v8.1c.ru/8.1/data/enterprise/current-config')
        self.catalog_path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

        set_owner(str(uuid.uuid4()))
        with self.assertRaisesRegex(ValueError,'Unsupported repository owner'):
            self.prepare_and_advance()
        set_owner(self.root)
        dto,sent=self.prepare_and_advance()
        self.assertEqual(dto['changed_ids'],[catalog])
        self.assertEqual(next(item['pos'] for item in dto['requested'] if item['id']==self.plan_id),retained_position)
        proof,=dto['verification']
        self.assertEqual((proof['parent_id'],proof['owner_id']),(self.root,self.root))
        self.assertEqual(proof['position'],position)
        docs=self.objects[catalog]
        self.assertEqual(int(s.val(docs[0][10])),position)
        self.assertIn(inline.feature,{s.val(value) for value in docs[0][13][1:]})
        streams={s.val(name):self.image[s.val(name)] for name in docs[0][11][1::2]}
        commit_artifacts.verify_contents(s.decode_storage(snapshot(catalog,docs,sent[catalog][1],streams)),catalog,proof)
        for slot,value in ((4,s.ZERO),(10,position+1)):
            wrong=copy.deepcopy(docs);wrong[0][slot]=s.atom(value)
            with self.assertRaisesRegex(ValueError,'differ from the reviewed packet'):
                commit_artifacts.verify_contents(s.decode_storage(snapshot(catalog,wrong,sent[catalog][1],streams)),catalog,proof)

    def test_complete_rename_updates_descriptor_only_form_with_root_owner(self):
        import commit_artifacts,repository_cache,standalone_exchange
        from test_repository_cache import context,snapshot

        owner=self.catalog;header=self.objects[owner][0]
        old=s.val(header[9]);name='CRSCompleteRenamedOwner'
        header[15]=s.atom(s.val(header[2])+'.'+old,True)
        form=self.fixture.add_owned_form(self.catalog_path,'CompleteRenameForm')
        self.prepare_and_advance()
        old_descriptors={oid:s.val(self.objects[oid][0][15]) for oid in (owner,form)}
        self.assertIn(old,old_descriptors[form])
        form_body=self.image[form]
        form_versions=serialization_context.external_versions(self.objects[form][0][11])
        positions={}
        for oid in (owner,form):
            header=self.objects[oid][0]
            positions[oid]=int(s.val(header[10]))+100
            header[4]=s.atom(self.root);header[10]=s.atom(positions[oid])
        self.state['objects']=repository_cache.inventory(context(self.objects))[1]
        self.cache.publish(self.image,self.state)

        paths=[*self.working.rglob('*.xml'),self.working/standalone_exchange.PATH]
        for path in paths:
            if path.name=='ConfigDumpInfo.xml':continue
            text=path.read_text(encoding='utf-8-sig')
            if old in text:path.write_text(text.replace(old,name),encoding='utf-8')
        self.catalog_path.rename(self.catalog_path.with_name(name+'.xml'))
        owner_folder=self.catalog_path.with_suffix('')
        owner_folder.rename(owner_folder.with_name(name))
        plan=commit.export.plan(dict(context=context(self.objects),directory=str(self.working),
            baseline_directory=self.basis['baseline_directory']))
        operations={row['object_id']:row for row in plan['operations']}
        self.assertIn(form,operations)
        self.assertTrue(operations[form]['relocated'])
        self.assertEqual(operations[form]['changed_files'],[])
        self.assertIn(form,plan['capture_ids'])

        dto,sent=self.prepare_and_advance()
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertTrue({owner,form}<=set(dto['changed_ids']))
        self.assertEqual(sent[form][1],form_body)
        self.assertEqual(serialization_context.external_versions(self.objects[form][0][11]),form_versions)
        for oid,parent in ((owner,self.root),(form,owner)):
            docs=self.objects[oid];header=docs[0]
            proof=next(row for row in dto['verification'] if row['id']==oid)
            self.assertEqual((proof['parent_id'],proof['owner_id'],proof['position']),(parent,self.root,positions[oid]))
            self.assertEqual(s.val(header[15]),old_descriptors[oid].replace(old,name))
            self.assertFalse(sent[oid][2])
            streams={s.val(key):self.image[s.val(key)] for key in header[11][1::2]}
            commit_artifacts.verify_contents(s.decode_storage(snapshot(oid,docs,sent[oid][1],streams)),oid,proof)
            wrong=copy.deepcopy(docs);wrong[0][15]=s.atom(old_descriptors[oid],True)
            with self.assertRaisesRegex(ValueError,'differ from the reviewed packet'):
                commit_artifacts.verify_contents(s.decode_storage(snapshot(oid,wrong,sent[oid][1],streams)),oid,proof)

    def test_complete_reorders_root_owned_forms_with_retained_streams(self):
        import repository_cache,xml_namespaces
        from test_repository_cache import context

        catalog=self.catalog
        first=self.fixture.add_owned_form(self.catalog_path,'CompleteFirstForm')
        second=self.fixture.add_owned_form(self.catalog_path,'CompleteSecondForm')
        third=self.fixture.add_owned_form(self.catalog_path,'CompleteThirdForm')
        fourth=self.fixture.add_owned_form(self.catalog_path,'CompleteFourthForm')
        self.prepare_and_advance()
        before={oid:self.image[oid] for oid in (first,second)}
        old_versions={oid:serialization_context.external_versions(self.objects[oid][0][11]) for oid in before}
        for oid in (catalog,first,second,fourth):
            self.objects[oid][0][4]=s.atom(self.root)
        self.objects[third][0][10]=s.atom(23)
        self.objects[fourth][0][10]=s.atom(20)
        form_class=s.val(self.objects[first][0][2])
        parent_groups=metadata_context.child_groups(self.objects[catalog][0])
        self.assertEqual(parent_groups[form_class],[first,second,third,fourth])
        parent_groups[form_class]=[first,second,fourth,third]
        self.objects[catalog][0][12]=metadata_context.children_row(parent_groups)
        self.state['objects']=repository_cache.inventory(context(self.objects))[1]
        self.cache.publish(self.image,self.state)
        raw=self.catalog_path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(commit.export.Q+'ChildObjects')
        old,new,*_=children.findall(commit.export.Q+'Form')
        children.remove(new);children.insert(list(children).index(old),new)
        self.catalog_path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

        for oid,position in ((first,100),(third,0)):
            with self.subTest(oid=oid,position=position):
                mismatched=copy.deepcopy(self.objects)
                mismatched[oid][0][10]=s.atom(position)
                with self.assertRaisesRegex(ValueError,'requires matching source header positions'):
                    commit.export.plan(dict(context=context(mismatched),directory=str(self.working),
                        baseline_directory=self.basis['baseline_directory']))
        conflicting=copy.deepcopy(self.objects)
        groups=metadata_context.child_groups(conflicting[catalog][0])
        groups[form_class]=[third,second,fourth,first]
        conflicting[catalog][0][12]=metadata_context.children_row(groups)
        with self.assertRaisesRegex(ValueError,'requires matching source header positions'):
            commit.export.plan(dict(context=context(conflicting),directory=str(self.working),
                baseline_directory=self.basis['baseline_directory']))
        dto,sent=self.prepare_and_advance()
        self.assertEqual(set(sent),{catalog,first,second})
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual(metadata_context.child_groups(self.objects[catalog][0])[form_class],[second,first,fourth,third])
        proof=next(row for row in dto['verification'] if row['id']==catalog)
        self.assertEqual(proof['native_children'][form_class],[second,first,third,fourth])
        self.assertEqual([s.val(self.objects[oid][0][10]) for oid in (third,fourth)],['23','20'])
        for position,oid in enumerate((second,first)):
            self.assertEqual(sent[oid][1],before[oid]);self.assertFalse(sent[oid][2])
            header=self.objects[oid][0]
            self.assertEqual((s.val(header[3]),s.val(header[4]),int(s.val(header[10]))),(catalog,self.root,position))
            self.assertEqual(serialization_context.external_versions(header[11]),old_versions[oid])

    def test_complete_inserts_and_removes_form_next_to_fixed_repository_positions(self):
        import repository_cache,xml_namespaces
        from test_repository_cache import context

        names=('StableFirst','StableSecond','ShiftFirst','ShiftSecond')
        first,second,left,right=[self.fixture.add_owned_form(self.catalog_path,name) for name in names]
        self.prepare_and_advance()
        for oid in (first,left,right):self.objects[oid][0][4]=s.atom(self.root)
        self.objects[first][0][10]=s.atom(24)
        self.objects[second][0][10]=s.atom(20)
        form_class=s.val(self.objects[left][0][2])
        header=self.objects[self.catalog][0]
        descriptor=metadata_context.child_groups(header)
        descriptor[form_class]=[second,first,left,right]
        header[12]=metadata_context.children_row(descriptor)
        self.state['objects']=repository_cache.inventory(context(self.objects))[1]
        self.cache.publish(self.image,self.state)
        original=self.catalog_path.read_bytes()
        added=self.fixture.add_owned_form(self.catalog_path,'BetweenForms')
        raw=self.catalog_path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(commit.export.Q+'ChildObjects')
        forms=children.findall(commit.export.Q+'Form')
        children.remove(forms[-1]);children.insert(list(children).index(forms[2]),forms[-1])
        self.catalog_path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

        source=copy.deepcopy(self.objects)
        source[first][0][10]=s.atom(2)
        with self.assertRaisesRegex(ValueError,'requires matching source header positions'):
            commit.export.plan(dict(context=context(source),directory=str(self.working),
                baseline_directory=self.basis['baseline_directory']))

        dto,sent=self.prepare_and_advance()
        self.assertEqual(set(sent),{self.catalog,added,left,right})
        self.assertEqual(dto['new_ids'],[added])
        self.assertEqual(metadata_context.child_groups(sent[self.catalog][0][0])[form_class],
                         [second,first,added,left,right])
        self.assertEqual([s.val(self.objects[oid][0][10]) for oid in (first,second,added,left,right)],
                         ['24','20','2','3','4'])
        for oid in (left,right):self.assertFalse(sent[oid][2])

        self.catalog_path.write_bytes(original)
        definition=self.catalog_path.with_suffix('')/'Forms/BetweenForms.xml'
        definition.unlink()
        for path in definition.with_suffix('').rglob('*'):
            if path.is_file():path.unlink()
        dto,sent=self.prepare_and_advance()
        self.assertEqual(dto['removed_ids'],[added])
        self.assertEqual(set(sent),{self.catalog,left,right})
        self.assertEqual(metadata_context.child_groups(sent[self.catalog][0][0])[form_class],
                         [second,first,left,right])
        self.assertEqual([s.val(self.objects[oid][0][10]) for oid in (first,second,left,right)],['24','20','2','3'])
        for oid in (left,right):self.assertFalse(sent[oid][2])

    def test_complete_reorders_forms_without_service_owner(self):
        import commit_artifacts,external_data,native_object_reader,repository_cache,xml_namespaces
        from test_repository_cache import context,snapshot

        parent=self.catalog
        first=self.fixture.add_owned_form(self.catalog_path,'CompleteFirstForm')
        second=self.fixture.add_owned_form(self.catalog_path,'CompleteSecondForm')
        self.prepare_and_advance()
        self.assertTrue(all(s.val(self.objects[oid][0][4])==s.ZERO for oid in (parent,first,second)))
        original={oid:self.objects[oid][0] for oid in (first,second)}
        original_bodies={oid:self.image[oid] for oid in original}

        def swap_forms():
            text=self.catalog_path.read_text(encoding='utf-8-sig')
            tree,scopes=xml_namespaces.parse(text)
            children=tree[0].find(commit.export.Q+'ChildObjects')
            left,right=children.findall(commit.export.Q+'Form')
            children.remove(right);children.insert(list(children).index(left),right)
            self.catalog_path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')

        def verify_parent_order(dto,sent,order):
            docs,body,_=sent[parent]
            self.assertEqual([oid for oid,_ in metadata_context.children(docs[0])],order)
            cls=s.val(self.objects[first][0][2])
            groups=native_object_reader.stored_collections(s.Parser(body.decode('utf-8-sig')).documents(),'Catalog')
            self.assertEqual(groups[cls],order)
            envelope=s.inflate(base64.b64decode(dto['data'])[len(s.SERIALIZER):])
            head,_=s.read_record(envelope,0)
            graph,=s.Parser(head.decode('utf-8-sig')).documents()
            parents={s.val(key):row for key,row in zip(graph[5][1::2],graph[5][2::2])}
            self.assertEqual([s.val(value) for value in parents[parent][1::2]],order)
            proof=next(row for row in dto['verification'] if row['id']==parent)
            saved=self.objects[parent]
            commit_artifacts.verify_contents(s.decode_storage(snapshot(parent,saved,body)),parent,proof)
            wrong=copy.deepcopy(saved);wrong[0][12]=metadata_context.children_row({cls:list(reversed(order))})
            with self.assertRaisesRegex(commit_artifacts.CommitError,'native contents differ'):
                commit_artifacts.verify_contents(s.decode_storage(snapshot(parent,wrong,body)),parent,proof)

        swap_forms()
        full_source=self.cache.source(dict(context=context(self.objects),repository_id=self.state['repository_id'],
            platform=self.state['platform'],repository_version=self.state['repository_version'],snapshot_ids=[]))
        packed_source=base64.b64decode(full_source['storage'],validate=True)
        indexed=[]
        read_records=external_data.records
        def measure(storage):
            payloads,manifest=read_records(storage)
            if storage==packed_source:indexed.append(storage)
            return payloads,manifest
        with mock.patch.object(compiled_metadata,'validate_form_interface',side_effect=AssertionError('Unchanged form content')), \
                mock.patch.object(external_data,'records',side_effect=measure):
            dto,sent=self.prepare_and_advance()
        self.assertEqual(len(indexed),1)
        self.assertEqual(set(sent),{parent,first,second})
        verify_parent_order(dto,sent,[second,first])
        for position,oid in enumerate((second,first)):
            _,body,streams=sent[oid];header=self.objects[oid][0]
            self.assertEqual(int(s.val(header[10])),position)
            self.assertEqual(body,original_bodies[oid]);self.assertFalse(streams)
            self.assertEqual(s.render(header[14]),s.render(original[oid][14]))
            self.assertEqual(serialization_context.external_versions(header[11]),serialization_context.external_versions(original[oid][11]))
            proof=next(row for row in dto['verification'] if row['id']==oid)
            self.assertEqual(proof['position'],position)
            self.assertTrue(all('version' in stream for stream in proof['streams']))
            commit_artifacts.verify_contents(s.decode_storage(snapshot(oid,self.objects[oid],body)),oid,proof)

        # Coherent snapshots can already have the positions of the next order.
        # Only the native collection and the parent's descriptor then change.
        for position,oid in enumerate((first,second)):
            self.objects[oid][0][10]=s.atom(position)
        self.objects[parent][0][4]=s.atom(self.root)
        self.state['objects']=repository_cache.inventory(context(self.objects))[1]
        self.cache.publish(self.image,self.state)
        swap_forms()
        dto,sent=self.prepare_and_advance(file_storage=True)
        self.assertEqual(set(sent),{parent})
        verify_parent_order(dto,sent,[first,second])
        self.assertEqual(s.val(sent[parent][0][0][4]),self.root)
        self.assertEqual({row['id']:row['pos'] for row in dto['requested'] if row['id'] in original},{first:0,second:1})

    def test_full_source_container_must_match_current_object_versions(self):
        import external_data,hashlib

        text=self.catalog_path.read_text(encoding='utf-8-sig')
        self.catalog_path.write_text(text.replace('<Comment/>','<Comment>Source version check</Comment>',1),encoding='utf-8')
        self.assertNotEqual(self.catalog_path.read_text(encoding='utf-8-sig'),text)
        source=self.cache.source
        def stale_version(request):
            result=source(request)
            raw=base64.b64decode(result['storage'],validate=True)
            payloads,manifest=external_data.records(raw)
            _,key,_,_=next(row for row in external_data.manifest_entries(payloads,manifest) if row[3])
            docs=s.Parser(payloads[key].decode('utf-8-sig')).documents()
            docs[0][7]=s.atom(uuid.uuid4())
            replacement=s.text_bytes(docs)
            slot=next(index for index,value in enumerate(manifest) if s.val(value)==key)
            manifest[slot]=s.atom(hashlib.sha1(replacement).hexdigest(),True)
            packed=s.storage([replacement if name==key else payloads[name] for name in payloads],s.text_bytes([manifest]))
            return dict(result,storage=base64.b64encode(packed).decode())
        with mock.patch.object(self.cache,'source',side_effect=stale_version), \
                mock.patch.object(commit.packets,'assemble',side_effect=AssertionError('Packet from stale version container')):
            with self.assertRaisesRegex(ValueError,'Version storage/context mismatch.*fields=7'):self.prepare_and_advance()

    def test_cached_file_validates_metadata_body_and_stream_before_compilation(self):
        import external_data,hashlib
        from native_storage_file import FileStorage

        text=self.catalog_path.read_text(encoding='utf-8-sig')
        self.catalog_path.write_text(text.replace('<Comment/>','<Comment>Cached source check</Comment>',1),encoding='utf-8')
        self.assertNotEqual(self.catalog_path.read_text(encoding='utf-8-sig'),text)
        source=self.cache.source

        for slot,reason in [('inventory','Cached version object inventory differs from context'),
                            ('metadata','Cached version/context mismatch.*documents differ'),
                            ('body','Stale or foreign ibcmd base CF object'),
                            ('stream','Stale or foreign ibcmd base CF stream')]:
            def substituted(request):
                result=source(request)
                path=Path(result['storage_file'])
                payloads,manifest=external_data.records(FileStorage(path))
                if slot=='inventory':
                    path.write_bytes(s.storage([],s.text_bytes([[s.atom(0),s.atom(0)]])))
                    return result
                _,meta,body,streams=next(row for row in external_data.manifest_entries(payloads,manifest) if row[3])
                if slot=='metadata':
                    key=meta;docs=s.Parser(payloads[key].decode('utf-8-sig')).documents()
                    docs[0][15]=s.atom('foreign descriptor',True);replacement=s.text_bytes(docs)
                else:
                    key=body if slot=='body' else next(iter(streams.values()))
                    replacement=s.compress(b'different source data')
                digest=hashlib.sha1(replacement).hexdigest()
                updated=[s.atom(digest,True) if s.val(value)==key else value for value in manifest]
                packed=s.storage([replacement if name==key else payloads[name] for name in payloads],s.text_bytes([updated]))
                path.write_bytes(packed)
                return result

            with self.subTest(slot=slot), mock.patch.object(self.cache,'source',side_effect=substituted):
                with mock.patch.object(ibcmd_backend.Compiler,'execute',side_effect=AssertionError('Stale version reached the compiler')):
                    with self.assertRaisesRegex(ValueError,reason):
                        self.prepare_and_advance(file_storage=True)

    def test_onescript_builds_mixed_group_from_cache_file_without_snapshots(self):
        from test_repository_cache import context
        from test_version_labels import OSCRIPT, ROOT
        import xml_namespaces

        if not OSCRIPT or not Path(OSCRIPT).is_file():
            self.skipTest('OneScript unavailable')
        previous=self.fixture.add_owned_form(self.catalog_path,'PreviousForm')
        self.prepare_and_advance(file_storage=True)
        old_xml=self.catalog_path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(old_xml)
        children=tree[0].find(commit.export.Q+'ChildObjects')
        children.remove(next(child for child in children if child.text=='PreviousForm'))
        self.catalog_path.write_text(xml_namespaces.render(tree,old_xml,scopes),encoding='utf-8')
        old_form=self.catalog_path.with_suffix('')/'Forms/PreviousForm.xml'
        old_form.unlink()
        shutil.rmtree(old_form.with_suffix(''))
        new_form=self.fixture.add_owned_form(self.catalog_path,'NewForm')

        state,source_cf=self.cache.load_state()
        work=self.fixture.case.work
        raw=context(self.objects)
        context_file=work/'version-context.bin'
        context_file.write_bytes(base64.b64decode(raw,validate=True))
        request=dict(context=raw,repository_id=state['repository_id'],platform=state['platform'],
                     repository_version=state['repository_version'],directory=str(self.working),
                     baseline_directory=self.basis['baseline_directory'])
        plan=commit.prepare(request)[0]
        version=self.cache.source(dict(request,snapshot_ids=[],storage_output=str(work/'cache-version.bin')))
        self.assertEqual(version['snapshots'],[])
        del request['context']
        request.update(storage_file=version['storage_file'],context_file=str(context_file),
                       target_fingerprint=plan['target_fingerprint'],baseline_fingerprint=plan['baseline_fingerprint'],
                       changed_id=self.catalog,removed_id=previous,new_id=new_form,
                       changed_version=int(s.val(self.objects[self.catalog][0][5])),
                       removed_self_version=int(s.val(self.objects[previous][0][6])),
                       compiler=dict(backend='ibcmd',executable=self.executable,base_cf=str(source_cf)))
        input_file=work/'onescript-package.json'
        input_file.write_text(json.dumps(request),encoding='utf-8')
        result=subprocess.run([OSCRIPT,str(ROOT/'tests/check-cached-version-package.os'),str(input_file),sys.executable],
                              cwd=ROOT,capture_output=True,timeout=90)
        self.assertEqual(result.returncode,0,(result.stdout+result.stderr).decode('utf-8',errors='replace'))

    def test_whole_form_binds_constants_set_and_retires_its_native_links(self):
        import metadata_references
        import metadata_type_sets
        import native_form_reader
        from test_repository_cache import context
        from test_form_reference_types import constants_set_form

        records=commit.export.inventory(self.working)[2]
        form_id,form=next((oid,row) for oid,row in records.items() if row['kind']=='CommonForm')
        constant_id,constant=next((oid,row) for oid,row in records.items() if row['kind']=='Constant')
        path=(self.working/form['path']).with_suffix('')/'Ext/Form.xml'
        original=path.read_text(encoding='utf-8-sig')
        group_class=metadata_identifiers.group_id('Main')
        group=next(node.findtext(commit.compiled_graph.XR+'ObjectId')
                   for node in records[self.root]['node'].iter(commit.compiled_graph.XR+'ContainedObject')
                   if node.findtext(commit.compiled_graph.XR+'ClassId')==group_class)
        type_id=metadata_type_sets.profile()[metadata_type_sets.CONSTANTS_SET]
        key=form_id+'.0'
        for declared,is_main,has_field in ((True,False,False),(True,True,True),(True,True,False),(False,False,False)):
            with self.subTest(main=is_main,field=has_field,declared=declared):
                xml=constants_set_form(original,main=is_main,constant=constant['name'] if has_field else None) if declared else original
                path.write_text(xml,encoding='utf-8')
                dto,sent=self.prepare_and_advance(file_storage=True)
                self.assertEqual(dto['changed_ids'],[form_id])
                docs,_,streams=sent[form_id]
                dependencies=s.metadata_relations(docs[0][14])
                self.assertEqual(dependencies[self.root],1)
                self.assertEqual(dependencies.get(group),1 if declared else None)
                self.assertEqual(dependencies.get(constant_id),1 if has_field else None)
                raw=streams[key]
                attrs=native_form_reader.attribute_entries(native_form_reader.interface(raw))
                matches=[entry for entry in attrs if s.val(entry[3])=='FormConstants']
                if not declared:
                    self.assertFalse(matches)
                else:
                    self.assertEqual(len(matches),1)
                    self.assertEqual(s.render(matches[0][5]),'{"Pattern",{"#",'+type_id+'}}')
                    self.assertEqual(s.val(matches[0][10]),'1' if is_main else '0')
                if has_field:
                    index=commit.compiled_graph.TypeIndex(records,self.image,self.state['platform'])
                    request=dict(context=context(self.objects),platform=self.state['platform'],_compiled_types=index)
                    wrong=raw.replace(constant_id.encode(),str(uuid.uuid4()).encode())
                    with self.assertRaisesRegex(ValueError,'missing a declared constant binding'):
                        metadata_references.form_relations(xml,request,self.root,{},target_raw=wrong)
                    wrong=raw.replace(type_id.encode(),str(uuid.uuid4()).encode())
                    with self.assertRaisesRegex(ValueError,'missing a declared constants set attribute'):
                        metadata_references.form_relations(xml,request,self.root,{},target_raw=wrong)

    def test_whole_form_retargets_dynamic_list_and_preserves_platform_type_dependencies(self):
        import form_attribute_types
        import metadata_type_sets as types
        import native_form_reader
        from test_form_reference_types import independent_main_form,platform_form

        records=commit.export.inventory(self.working)[2]
        form_id,form=next((oid,row) for oid,row in records.items() if row['kind']=='CommonForm')
        document=next(oid for oid,row in records.items() if row['kind']=='Document')
        path=(self.working/form['path']).with_suffix('')/'Ext/Form.xml'
        original=path.read_text(encoding='utf-8-sig')
        group_class=metadata_identifiers.group_id('General')
        group=next(node.findtext(commit.compiled_graph.XR+'ObjectId')
                   for node in records[self.root]['node'].iter(commit.compiled_graph.XR+'ContainedObject')
                   if node.findtext(commit.compiled_graph.XR+'ClassId')==group_class)
        foreign='cfg:CatalogObject.'+records[self.catalog]['name']
        steps=[(types.ANY_IB_REF,False,None),(types.DYNAMIC_LIST,False,self.catalog),
               (types.DYNAMIC_LIST,True,self.catalog),(types.DYNAMIC_LIST,True,document),
               (types.DYNAMIC_LIST,True,None),(foreign,True,None),('xs:string',True,None),(None,False,None)]
        for type_name,main,table in steps:
            with self.subTest(type_name=type_name,main=main,table=table):
                table_path=records[table]['kind']+'.'+records[table]['name'] if table else None
                query='ВЫБРАТЬ 1 КАК Значение' if type_name==types.DYNAMIC_LIST and table is None else None
                if type_name in (foreign,'xs:string'):
                    xml=independent_main_form(original,type_name)
                else:
                    xml=platform_form(original,type_name,main=main,table=table_path,query=query) if type_name else original
                path.write_text(xml,encoding='utf-8')
                with mock.patch.object(native_form_reader,'object_paths',
                        side_effect=AssertionError('An independent form must not inspect owner fields')):
                    dto,sent=self.prepare_and_advance(file_storage=True)
                self.assertEqual(dto['changed_ids'],[form_id])
                docs,_,streams=sent[form_id]
                links=s.metadata_relations(docs[0][14])
                self.assertEqual(links[self.root],1)
                self.assertEqual(links.get(group),1 if type_name==types.ANY_IB_REF else None)
                for oid in (self.catalog,document):
                    self.assertEqual(links.get(oid),1 if table==oid or (type_name==foreign and oid==self.catalog) else None)
                if type_name in (foreign,'xs:string'):
                    raw=streams[form_id+'.0']
                    form=native_form_reader.interface(raw)
                    attribute=next(entry for entry in native_form_reader.attribute_entries(form) if s.val(entry[10])=='1')
                    index=commit.compiled_graph.TypeIndex(records,self.image,self.state['platform'])
                    code=native_form_reader.scalar_type(attribute[5])
                    self.assertEqual(code,'#' if type_name==foreign else 'S')
                    if type_name==foreign:
                        type_id,owner=index.reference(foreign)
                        self.assertEqual((s.val(attribute[5][1][1]),owner),(type_id,self.catalog))
                        damaged=raw.replace(type_id.encode(),str(uuid.uuid4()).encode())
                    else:
                        self.assertEqual(s.render(attribute[5][1]),'{"S",48,1}')
                        damaged=raw.replace(b'{"S",48,1}',b'{"B"}',1)
                    self.assertTrue(damaged!=raw,'Expected main attribute bytes were not replaced')
                    with self.assertRaisesRegex(ValueError,'native main type differs'):
                        commit.compiled_metadata.validate_form_interface(
                            xml,None,'CommonForm',damaged,{'_compiled_types':index},parent=self.root)
                if type_name==types.DYNAMIC_LIST:
                    raw=streams[form_id+'.0']
                    native=native_form_reader.interface(raw)
                    self.assertEqual(native_form_reader.dynamic_list_tables(native),
                                     {'PlatformValue':('1' if main else '0',table or s.ZERO)})
                if table:
                    alternate=document if table==self.catalog else self.catalog
                    tampered=native_form_reader.interface(raw.replace(table.encode(),alternate.encode()))
                    index=commit.compiled_graph.TypeIndex(records,self.image,self.state['platform'])
                    with self.assertRaisesRegex(ValueError,'main table differs from its declaration'):
                        form_attribute_types.dynamic_table_bindings(xml,tampered,index.metadata_path)

    def test_whole_form_accepts_revision_three_and_retires_the_old_list_dependency(self):
        import metadata_type_sets
        import native_form_reader
        from test_form_reference_types import platform_form

        records=commit.export.inventory(self.working)[2]
        form_id,form=next((oid,row) for oid,row in records.items() if row['kind']=='CommonForm')
        path=(self.working/form['path']).with_suffix('')/'Ext/Form.xml'
        original=path.read_text(encoding='utf-8-sig')
        table='Catalog.'+records[self.catalog]['name']
        xml=platform_form(original,metadata_type_sets.DYNAMIC_LIST,main=True,table=table)
        path.write_text(xml,encoding='utf-8')
        stream_key=form_id+'.0'
        execute=ibcmd_backend.Compiler.execute

        def use_revision_three(driver,*args):
            report=execute(driver,*args)
            if args[:2] in (('cf','load'),('cf','bootstrap')):
                output=Path(args[3])
                image=ibcmd_backend.read_cf(output)
                stream=image[stream_key]
                self.assertTrue(stream.startswith(b'\xef\xbb\xbf{4,'))
                image[stream_key]=stream.replace(b'{4,',b'{3,',1)
                ibcmd_backend.write_cf(output,image)
            return report

        # Change just the outer revision of a real compiler-produced stream.
        # The ordinary reverse export then checks the resulting revision-3 CF.
        with mock.patch.object(ibcmd_backend.Compiler,'execute',use_revision_three):
            dto,sent=self.prepare_and_advance(file_storage=True)
        self.assertEqual(dto['changed_ids'],[form_id])
        docs,_,streams=sent[form_id]
        native=native_form_reader.interface(streams[stream_key])
        self.assertEqual(s.val(native[0]),'3')
        self.assertEqual(native_form_reader.dynamic_list_tables(native),{'PlatformValue':('1',self.catalog)})
        self.assertEqual(s.metadata_relations(docs[0][14])[self.catalog],1)
        self.assertEqual(self.image[stream_key],streams[stream_key])

        path.write_text(original,encoding='utf-8')
        dto,sent=self.prepare_and_advance(file_storage=True)
        self.assertEqual(dto['changed_ids'],[form_id])
        self.assertEqual(s.metadata_relations(sent[form_id][0][0][14]),{self.root:1})

    def test_settings_composer_main_type_uses_the_compiler_native_stream(self):
        import form_attribute_types
        import native_form_reader
        from test_form_reference_types import settings_composer_form

        records=commit.export.inventory(self.working)[2]
        form_id,form=next((oid,row) for oid,row in records.items() if row['kind']=='CommonForm')
        path=(self.working/form['path']).with_suffix('')/'Ext/Form.xml'
        xml=settings_composer_form(path.read_text(encoding='utf-8-sig'))
        path.write_text(xml,encoding='utf-8')
        with mock.patch.object(native_form_reader,'object_paths',
                side_effect=AssertionError('A platform main type does not inspect owner fields')):
            dto,sent=self.prepare_and_advance(file_storage=True)
        self.assertEqual(dto['changed_ids'],[form_id])
        docs,_,streams=sent[form_id]
        self.assertEqual(s.metadata_relations(docs[0][14]),{self.root:1})
        raw=streams[form_id+'.0']
        native=native_form_reader.interface(raw)
        self.assertEqual(len(native),7)
        expected=form_attribute_types.SETTINGS_COMPOSER_UUID.encode()
        self.assertIn(expected,raw)
        with self.assertRaisesRegex(ValueError,'native main type differs'):
            commit.compiled_metadata.validate_form_interface(xml,None,'CommonForm',
                raw.replace(expected,str(uuid.uuid4()).encode()),{})
        with self.assertRaisesRegex(ValueError,'main attribute type differs'):
            commit.compiled_metadata.validate_form_interface(
                xml.replace(form_attribute_types.DCS_SETTINGS,'urn:other'),None,'CommonForm',raw,{})

    def test_document_form_accepts_a_field_through_its_standard_ref(self):
        import xml_compare
        from test_form_reference_types import platform_form

        document=next(row for row in commit.export.inventory(self.working)[2].values() if row['kind']=='Document')
        owner=self.working/document['path']
        form_id=self.fixture.add_owned_form(owner,'SelfReferenceForm')
        path=owner.with_suffix('')/'Forms/SelfReferenceForm/Ext/Form.xml'
        xml=platform_form(path.read_text(encoding='utf-8-sig'),'cfg:DocumentObject.'+document['name'],main=True)
        defaults=('\t<AutoTime>CurrentOrLast</AutoTime>\n\t<UsePostingMode>Auto</UsePostingMode>\n'
                  '\t<RepostOnWrite>true</RepostOnWrite>\n')
        xml=xml.replace('\t<AutoCommandBar',defaults+'\t<AutoCommandBar',1)
        field=('\t<ChildItems>\n\t\t<InputField name="NumberThroughRef" id="101">\n'
               '\t\t\t<DataPath>PlatformValue.Ref.Number</DataPath>\n'
               '\t\t\t<ContextMenu name="NumberThroughRefContextMenu" id="102"/>\n'
               '\t\t\t<ExtendedTooltip name="NumberThroughRefExtendedTooltip" id="103"/>\n'
               '\t\t</InputField>\n\t</ChildItems>\n')
        xml=xml.replace('\t<Attributes>',field+'\t<Attributes>',1)
        path.write_text(xml,encoding='utf-8')
        dto,sent=self.prepare_and_advance(file_storage=True)
        self.assertEqual(dto['new_ids'],[form_id])
        self.assertEqual(s.metadata_relations(sent[form_id][0][0][14]),{document['id']:1})

        raw_body=self.image[document['id']]
        body=s.Parser(raw_body.decode('utf-8-sig')).documents()[0]
        invalid=xml.replace('PlatformValue.Ref.Number','PlatformValue.Ref.Absent')
        with self.assertRaisesRegex(ValueError,'unavailable final DataPath'):
            commit.compiled_metadata.validate_form_paths(invalid,body,'Document')
        body[1][12]=s.atom(0)
        with self.assertRaisesRegex(ValueError,'unavailable final DataPath'):
            commit.compiled_metadata.validate_form_paths(xml,body,'Document')
        self.assertTrue(xml_compare.file_equal('Form.xml',xml.encode(),path.read_bytes()))

    def test_document_form_keeps_compiled_short_tabular_header(self):
        from xml.etree import ElementTree as E
        import native_tabular
        import xml_namespaces
        from test_form_reference_types import platform_form
        from test_partial_inline import tabular_section

        record=next(row for row in commit.export.inventory(self.working)[2].values() if row['kind']=='Document')
        doc=self.working/record['path']
        source=doc.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(source)
        q=commit.export.Q
        section=tabular_section('Document',record['name'])
        properties=section.find(q+'Properties')
        length=properties.find(q+'LineNumberLength')
        if length is None:
            length=E.SubElement(properties,q+'LineNumberLength')
        length.text='5'
        tree[0].find(q+'ChildObjects').append(section)
        doc.write_text(xml_namespaces.render(tree,source,scopes),encoding='utf-8')
        form_id=self.fixture.add_owned_form(doc,'ShortTabularForm')
        form=doc.with_suffix('')/'Forms/ShortTabularForm/Ext/Form.xml'
        xml=platform_form(form.read_text(encoding='utf-8-sig'),'cfg:DocumentObject.'+record['name'],main=True)
        defaults=('\t<AutoTime>CurrentOrLast</AutoTime>\n\t<UsePostingMode>Auto</UsePostingMode>\n'
                  '\t<RepostOnWrite>true</RepostOnWrite>\n')
        xml=xml.replace('\t<AutoCommandBar',defaults+'\t<AutoCommandBar',1)
        table=properties.findtext(q+'Name')
        controls=('\t<ChildItems>\n\t\t<InputField name="StandardRowNumber" id="101">\n'
                  f'\t\t\t<DataPath>PlatformValue.{table}.LineNumber</DataPath>\n'
                  '\t\t\t<ContextMenu name="StandardRowNumberContextMenu" id="102"/>\n'
                  '\t\t\t<ExtendedTooltip name="StandardRowNumberExtendedTooltip" id="103"/>\n'
                  '\t\t</InputField>\n\t</ChildItems>\n')
        form.write_text(xml.replace('\t<Attributes>',controls+'\t<Attributes>',1),encoding='utf-8')
        execute=ibcmd_backend.Compiler.execute

        def shorten_header(driver,*args):
            report=execute(driver,*args)
            if args[:2] in (('cf','load'),('cf','bootstrap')):
                path=Path(args[3])
                image=ibcmd_backend.read_cf(path)
                body=s.Parser(image[record['id']].decode('utf-8-sig')).documents()[0]
                native,=native_tabular.collection(body,'Document')
                native[0][:]=[s.atom(1),native[0][1]]
                image[record['id']]=s.native_body_bytes([body])
                ibcmd_backend.write_cf(path,image)
            return report

        # ibcmd-rs reverse-exports the actual compact native variant before packaging.
        with mock.patch.object(ibcmd_backend.Compiler,'execute',shorten_header):
            dto,sent=self.prepare_and_advance(file_storage=True)
        self.assertEqual(dto['new_ids'],[form_id])
        key=form_id+'.0'
        self.assertEqual(sent[form_id][2][key],self.image[key])
        body=s.Parser(sent[record['id']][1].decode('utf-8-sig')).documents()[0]
        native,=native_tabular.collection(body,'Document')
        self.assertEqual((s.val(native[0][0]),len(native[0])),('1',2))

    def test_document_form_checks_movement_paths_and_retires_the_old_register_link(self):
        from test_partial_structure_preparation import document_movement_form

        initial=commit.export.inventory(self.working)[2]
        document=next(row for row in initial.values() if row['kind']=='Document')
        document_id,register_id,form_id,path,plain=document_movement_form(
            self.working/'Configuration.xml',self.working/document['path'],self.fixture.add_owned_form)
        dto,sent=self.prepare_and_advance(file_storage=True)
        self.assertEqual(set(dto['new_ids']),{register_id,form_id})
        self.assertEqual(s.metadata_relations(sent[document_id][0][0][14])[register_id],0)
        self.assertEqual(s.metadata_relations(sent[form_id][0][0][14]),{document_id:1,register_id:1})
        raw=sent[form_id][2][form_id+'.0']
        xml=path.read_text(encoding='utf-8')
        declarations=commit.export.inventory(self.working)[2]
        index=commit.compiled_graph.TypeIndex(declarations,self.image,self.state['platform'])
        owner=s.Parser(self.image[document_id].decode('utf-8-sig')).documents()[0]
        request=dict(_compiled_types=index)
        broken_xml=xml.replace('.RegisterRecords.'+declarations[register_id]['name'],'.RegisterRecords.MissingRegister')
        with self.assertRaisesRegex(ValueError,'Register not registered for document movements'):
            commit.compiled_metadata.validate_form_interface(broken_xml,owner,'Document',raw,request,parent=document_id)
        with self.assertRaisesRegex(ValueError,'missing a declared native document movement'):
            commit.compiled_metadata.validate_form_interface(
                xml,owner,'Document',raw.replace(register_id.encode(),self.catalog.encode()),request,parent=document_id)

        table='PlatformValue.RegisterRecords.'+declarations[register_id]['name']
        required='<UseAlways><Field>'+table+'</Field></UseAlways>'
        path.write_text(plain.replace('</Attribute>',required+'</Attribute>',1),encoding='utf-8')
        dto,sent=self.prepare_and_advance(file_storage=True)
        self.assertEqual(dto['changed_ids'],[form_id])
        self.assertEqual(s.metadata_relations(sent[form_id][0][0][14]),{document_id:1,register_id:1})

        path.write_text(plain,encoding='utf-8')
        dto,sent=self.prepare_and_advance(file_storage=True)
        self.assertEqual(dto['changed_ids'],[form_id])
        self.assertEqual(s.metadata_relations(sent[form_id][0][0][14]),{document_id:1})
        self.assertEqual(s.metadata_relations(self.objects[document_id][0][14])[register_id],0)

    def test_document_form_reconciles_a_proven_catalog_ref_path(self):
        import native_form_reader
        from test_partial_structure_preparation import document_tabular_form

        records=commit.export.inventory(self.working)[2]
        doc=next(row for row in records.values() if row['kind']=='Document')
        owner,form,path,binding=document_tabular_form(self.working/doc['path'],self.fixture.add_owned_form,
                                                    catalog_name=records[self.catalog]['name'])
        dto,sent=self.prepare_and_advance(file_storage=True)
        self.assertEqual(dto['new_ids'],[form])
        self.assertEqual(s.metadata_relations(sent[owner][0][0][14])[self.catalog],0)
        self.assertEqual(s.metadata_relations(sent[form][0][0][14]),{owner:1,self.catalog:1})

        xml=path.read_text(encoding='utf-8')
        inventory=commit.export.inventory(self.working)[2]
        index=commit.compiled_graph.TypeIndex(inventory,self.image,self.state['platform'])
        catalog_type=index.reference('cfg:CatalogRef.'+inventory[self.catalog]['name'])[0]
        raw=sent[form][2][form+'.0']
        body=s.Parser(self.image[owner].decode('utf-8-sig')).documents()[0]
        request=dict(_compiled_types=index)
        with self.assertRaisesRegex(ValueError,'unavailable final DataPath'):
            commit.compiled_metadata.validate_form_interface(
                xml.replace(binding+'.Code',binding+'.Unknown'),body,'Document',raw,request,parent=owner)
        wrong=self.image[owner].replace(catalog_type.encode(),str(uuid.uuid4()).encode())
        bad_owner=s.Parser(wrong.decode('utf-8-sig')).documents()[0]
        with self.assertRaisesRegex(ValueError,'unavailable final DataPath'):
            commit.compiled_metadata.validate_form_interface(xml,bad_owner,'Document',raw,request,parent=owner)
        native=native_form_reader.interface(raw)
        parts=binding.split('.',1)[1]
        components=native_form_reader.object_paths(body,'Document')['Object.'+parts][2:]
        chain=[s.atom(4),[s.atom(300)],*components,[s.atom(-2)]]
        from test_tabular_standard import lists
        row=next(item for item in lists(native) if s.render(item)==s.render(chain))
        catalog_body=s.Parser(self.image[self.catalog].decode('utf-8-sig')).documents()[0]
        row[-1]=native_form_reader.object_paths(catalog_body,'Catalog')['Object.Description'][-1]
        with self.assertRaisesRegex(ValueError,'missing a native reference path'):
            commit.compiled_metadata.validate_form_interface(
                xml,body,'Document',s.native_body_bytes([native]),request,parent=owner)

        path.write_text(xml.replace(binding+'.Code',binding),encoding='utf-8')
        dto,sent=self.prepare_and_advance(file_storage=True)
        self.assertEqual(dto['changed_ids'],[form])
        self.assertEqual(s.metadata_relations(sent[form][0][0][14]),{owner:1})
        self.assertEqual(s.metadata_relations(self.objects[owner][0][14])[self.catalog],0)

    def test_document_form_proves_tabular_aggregate_bindings(self):
        import native_form_reader
        from test_partial_structure_preparation import document_tabular_form
        from test_tabular_standard import lists

        doc=next(row for row in commit.export.inventory(self.working)[2].values() if row['kind']=='Document')
        owner,form,path,binding=document_tabular_form(self.working/doc['path'],self.fixture.add_owned_form)
        dto,sent=self.prepare_and_advance(file_storage=True)
        self.assertEqual(dto['new_ids'],[form])
        self.assertEqual(s.metadata_relations(sent[form][0][0][14]),{owner:1})
        raw=sent[form][2][form+'.0']
        xml=path.read_text(encoding='utf-8')
        body=s.Parser(self.image[owner].decode('utf-8-sig')).documents()[0]
        table,column=binding.split('.')[1:]
        paths=native_form_reader.object_paths(body,'Document')
        for alias in ('Total'+column,'RowsCount'):
            form_tree=native_form_reader.interface(raw)
            expected=[*paths.binding('Object.'+table+'.'+alias)]
            expected[1]=[s.atom(300)]
            row=next(item for item in lists(form_tree) if s.render(item)==s.render(expected))
            if alias=='RowsCount':row[-2]=[s.atom(0),s.atom(str(uuid.uuid4()))]
            else:row[-1]=[row[-1][0],s.atom(str(uuid.uuid4()))]
            with self.assertRaisesRegex(ValueError,'missing a native reference path'):
                commit.compiled_metadata.validate_form_paths(xml,body,'Document',
                    native_form=native_form_reader.interface(s.native_body_bytes([form_tree])))

    def test_document_form_proves_indexed_tabular_paths_and_local_columns(self):
        import native_form_reader
        from test_partial_structure_preparation import document_tabular_form
        from test_tabular_standard import lists

        doc=next(row for row in commit.export.inventory(self.working)[2].values() if row['kind']=='Document')
        owner,form,path,binding=document_tabular_form(self.working/doc['path'],self.fixture.add_owned_form)
        table,column=binding.split('.')[1:]
        whole=path.read_text(encoding='utf-8')
        local=(f'<Columns><AdditionalColumns table="PlatformValue.{table}">'
               '<Column name="ExtraCell" id="45"><Type><v8:Type>xs:boolean</v8:Type></Type></Column>'
               '</AdditionalColumns></Columns>')
        xml=whole.replace('</Attribute>',local+'</Attribute>',1).replace(
            f'PlatformValue.{table}.Total{column}',f'PlatformValue.{table}[0].{column}').replace(
            f'PlatformValue.{table}.RowsCount',f'PlatformValue.{table}[3].ExtraCell')
        path.write_text(xml,encoding='utf-8')
        dto,sent=self.prepare_and_advance(file_storage=True)
        self.assertEqual(dto['new_ids'],[form])
        self.assertEqual(s.metadata_relations(sent[form][0][0][14]),{owner:1})
        body=s.Parser(self.image[owner].decode('utf-8-sig')).documents()[0]
        raw=sent[form][2][form+'.0']
        form_tree=native_form_reader.interface(raw)
        with self.assertRaisesRegex(ValueError,'unavailable final DataPath'):
            commit.compiled_metadata.validate_form_paths(
                xml.replace(f'{table}[0].{column}',f'{table}.{column}[0]'),body,'Document',native_form=form_tree)
        with self.assertRaisesRegex(ValueError,'indexed binding'):
            commit.compiled_metadata.validate_form_paths(
                xml.replace(f'{table}[0].{column}',f'{table}[1].{column}'),body,'Document',native_form=form_tree)
        native_column=next(row for row in lists(form_tree) if s.render(row)=='{45,5bdad865-f2c5-434b-8041-ba4aad3b6687}')
        native_column[0]=s.atom(46)
        with self.assertRaisesRegex(ValueError,'indexed binding'):
            commit.compiled_metadata.validate_form_paths(xml,body,'Document',native_form=form_tree)

    def test_document_form_checks_common_attribute_membership(self):
        import native_form_reader
        from test_partial_structure_preparation import common_attribute_form
        from test_tabular_standard import lists

        doc=next(row for row in commit.export.inventory(self.working)[2].values() if row['kind']=='Document')
        owner,form,attribute,path,declaration=common_attribute_form(self.working,self.working/doc['path'],
                                                                  self.fixture.add_owned_form)
        dto,sent=self.prepare_and_advance(file_storage=True)
        self.assertEqual(set(dto['new_ids']),{attribute,form})
        self.assertEqual(s.metadata_relations(sent[form][0][0][14]),{owner:1,attribute:1})
        self.assertNotIn(attribute,s.metadata_relations(self.objects[owner][0][14]))
        raw=sent[form][2][form+'.0']
        body=s.Parser(self.image[owner].decode('utf-8-sig')).documents()[0]
        index=commit.compiled_graph.TypeIndex(commit.export.inventory(self.working)[2],self.image,self.state['platform'])
        form_tree=native_form_reader.interface(raw)
        binding=next(row for row in lists(form_tree) if s.render(row)=='{0,'+attribute+'}')
        binding[1]=s.atom(str(uuid.uuid4()))
        xml=path.read_text(encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'missing a native common attribute binding'):
            commit.compiled_metadata.validate_form_paths(xml,body,'Document',index=index,parent=owner,native_form=form_tree)
        settings=declaration.read_text(encoding='utf-8')
        declaration.write_text(settings.replace('<xr:Use>Use</xr:Use>','<xr:Use>DontUse</xr:Use>'),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'Unavailable native common attribute in form'):
            self.prepare_and_advance(file_storage=True)
        path.write_text(xml.replace('name="TotalValue"','name="SharedValue"'),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'Unavailable common attribute'):
            self.prepare_and_advance(file_storage=True)
        path.write_text(xml.replace('PlatformValue.FixtureShared','PlatformValue.Number'),encoding='utf-8')
        dto,sent=self.prepare_and_advance(file_storage=True)
        self.assertIn(form,dto['changed_ids'])
        self.assertEqual(s.metadata_relations(sent[form][0][0][14]),{owner:1})

    def test_complete_packet_includes_direct_and_additional_main_columns(self):
        from test_form_reference_types import local_column_form
        from test_partial_inline import append_catalog_table
        from test_partial_structure_preparation import add_information_register

        catalog_name,table=append_catalog_table(self.catalog_path)
        register_id,register_name,register_path=add_information_register(self.working/'Configuration.xml')

        layouts={}
        for owner,kind,tabular in ((self.catalog_path,'CatalogObject.'+catalog_name,table),
                                   (register_path,'InformationRegisterRecordSet.'+register_name,None)):
            form_id=self.fixture.add_owned_form(owner,'LocalColumnForm')
            layout=owner.with_suffix('')/'Forms/LocalColumnForm/Ext/Form.xml'
            target=local_column_form(layout.read_text(encoding='utf-8-sig'),'cfg:'+kind,'LocalFlag',tabular)
            layout.write_text(target,encoding='utf-8')
            layouts[form_id]=layout

        dto,sent=self.prepare_and_advance(file_storage=True)
        self.assertEqual(set(dto['new_ids']),{register_id,*layouts})
        for form_id in layouts:
            self.assertEqual(sent[form_id][2][form_id+'.0'],self.image[form_id+'.0'])
        for layout in layouts.values():
            target=layout.read_text(encoding='utf-8').replace('LocalFlag','RenamedFlag')
            layout.write_text(target,encoding='utf-8')
        dto,sent=self.prepare_and_advance(file_storage=True)
        self.assertEqual(set(dto['changed_ids']),set(layouts))
        for form_id in layouts:
            self.assertEqual(sent[form_id][2][form_id+'.0'],self.image[form_id+'.0'])

    def test_any_reference_alias_compiles_and_its_canonical_spelling_creates_no_plan(self):
        import metadata_type_sets as types
        from test_form_reference_types import platform_form
        from test_repository_cache import context

        records=commit.export.inventory(self.working)[2]
        oid,form=next((oid,row) for oid,row in records.items() if row['kind']=='CommonForm')
        path=(self.working/form['path']).with_suffix('')/'Ext/Form.xml'
        canonical=platform_form(path.read_text(encoding='utf-8-sig'),types.ANY_IB_REF)
        path.write_text(canonical.replace(types.ANY_IB_REF,'cfg:AnyRef'),encoding='utf-8')
        result,sent=self.prepare_and_advance(file_storage=True)
        self.assertEqual(result['changed_ids'],[oid])
        group_class=metadata_identifiers.group_id('General')
        group=next(node.findtext(commit.compiled_graph.XR+'ObjectId')
                   for node in records[self.root]['node'].iter(commit.compiled_graph.XR+'ContainedObject')
                   if node.findtext(commit.compiled_graph.XR+'ClassId')==group_class)
        self.assertEqual(s.metadata_relations(sent[oid][0][0][14])[group],1)
        path.write_text(canonical,encoding='utf-8')
        request=dict(context=context(self.objects),platform=self.state['platform'],directory=str(self.working),
                     baseline_directory=self.basis['baseline_directory'])
        self.assertEqual(commit.prepare(request)[0]['operations'],[])

    def test_whole_form_switches_grouped_reference_sets_and_retires_old_groups(self):
        import form_attribute_types
        import metadata_type_references
        import metadata_type_sets as types
        import native_form_reader
        from test_form_reference_types import platform_form
        from test_repository_cache import context

        records=commit.export.inventory(self.working)[2]
        form_id,record=next((oid,row) for oid,row in records.items() if row['kind']=='CommonForm')
        path=(self.working/record['path']).with_suffix('')/'Ext/Form.xml'
        original=path.read_text(encoding='utf-8-sig')
        groups={node.findtext(commit.compiled_graph.XR+'ClassId'):node.findtext(commit.compiled_graph.XR+'ObjectId')
                for node in records[self.root]['node'].iter(commit.compiled_graph.XR+'ContainedObject')}
        mixed_refs=('cfg:CatalogRef','cfg:ReportBuilder')
        steps=(
            (('cfg:CatalogRef',),('Main',)),
            (('cfg:DocumentRef',),('Main',)),
            (('cfg:EnumRef',),('Main',)),
            (('cfg:ExchangePlanRef',),('General',)),
            (('cfg:BusinessProcessRef',),('DocFlow',)),
            (('cfg:BusinessProcessRoutePointRef',),('DocFlow',)),
            (('cfg:TaskRef','cfg:BusinessProcessRoutePointRef'),('DocFlow',)),
            (('cfg:ChartOfAccountsRef',),('Accounting',)),
            (('cfg:TaskRef','cfg:ChartOfCharacteristicTypesRef','cfg:ChartOfCalculationTypesRef'),
             ('DocFlow','Main','Calculation')),
            (('cfg:ChartOfCharacteristicTypesRef','cfg:CatalogRef'),('Main',)),
            (('cfg:CatalogRef',),('Main',)),
            (mixed_refs,('Main',)),
            (('cfg:CatalogRef',),('Main',)),
            (('cfg:ReportBuilder',),()),
            ((types.REPORT_OBJECT,),()),
            ((),()),
        )
        for refs,required_groups in steps:
            with self.subTest(refs=refs):
                main=refs==(types.REPORT_OBJECT,)
                xml=platform_form(original,*refs,main=main) if refs else original
                path.write_text(xml,encoding='utf-8')
                before=path.read_bytes()
                dto,sent=self.prepare_and_advance(file_storage=True,
                                                  expected_route='overlay' if refs==mixed_refs else None)
                if refs==mixed_refs:self.assertEqual(path.read_bytes(),before)
                self.assertEqual(dto['changed_ids'],[form_id])
                docs,_,streams=sent[form_id]
                expected={self.root:1}
                expected.update((groups[metadata_identifiers.group_id(group)],1) for group in required_groups)
                self.assertEqual(s.metadata_relations(docs[0][14]),expected)
                native=native_form_reader.interface(streams[form_id+'.0'])
                attributes=native_form_reader.attribute_entries(native)
                if refs:
                    self.assertEqual(len(attributes),1)
                    self.assertEqual(metadata_type_references.type_ids(attributes[0][5]),
                                     {types.profile()[name] for name in refs})
                    self.assertEqual(s.val(attributes[0][10]),'1' if main else '0')
                else:self.assertFalse(attributes)
                if refs==mixed_refs:
                    path.write_text(platform_form(original,*reversed(refs)),encoding='utf-8')
                    plan=commit.export.plan(dict(context=context(self.objects),directory=str(self.working),
                                                 baseline_directory=self.basis['baseline_directory']))
                    self.assertFalse(plan['operations'])
                if main:
                    attributes[0][10]=s.atom(0)
                    with self.assertRaisesRegex(ValueError,'missing a declared ReportObject attribute'):
                        form_attribute_types.verify_report_attributes(xml,native)

    def test_complete_attributes_preserve_workflow_type_and_weak_group(self):
        from xml.etree import ElementTree as E
        import metadata_type_references
        import metadata_type_sets
        import xml_namespaces
        from test_partial_inline import PartialInlineTests

        alias='cfg:BusinessProcessRoutePointRef'
        records=commit.export.inventory(self.working)[2]
        groups={node.findtext(commit.compiled_graph.XR+'ClassId'):node.findtext(commit.compiled_graph.XR+'ObjectId')
                for node in records[self.root]['node'].iter(commit.compiled_graph.XR+'ContainedObject')}
        docflow=groups[metadata_identifiers.group_id('DocFlow')]
        document=next(oid for oid,row in records.items() if row['kind']=='Document')
        paths={oid:self.working/records[oid]['path'] for oid in (self.catalog,document)}
        originals={path:path.read_bytes() for path in paths.values()}
        for oid,path in paths.items():
            inline=PartialInlineTests()
            inline.path=path;inline.q=commit.export.Q;inline.feature=str(uuid.uuid4())
            inline.add_attribute()
            raw=path.read_text(encoding='utf-8-sig')
            tree,scopes=xml_namespaces.parse(raw)
            attribute=next(node for node in tree.iter(inline.q+'Attribute') if node.get('uuid')==inline.feature)
            properties=attribute.find(inline.q+'Properties')
            if oid==document:properties.remove(properties.find(inline.q+'Use'))
            declared=properties.find(inline.q+'Type')
            declared[:]=[]
            E.SubElement(declared,'{http://v8.1c.ru/8.1/data/core}TypeSet').text=alias
            fill=properties.find(inline.q+'FillValue')
            fill.clear()
            fill.set('{http://www.w3.org/2001/XMLSchema-instance}nil','true')
            tree.set('xmlns:cfg','http://v8.1c.ru/8.1/data/enterprise/current-config')
            path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

        dto,sent=self.prepare_and_advance()
        self.assertEqual(set(dto['changed_ids']),set(paths))
        for docs,body,_ in sent.values():
            self.assertEqual(s.metadata_relations(docs[0][14])[docflow],0)
            values=metadata_type_references.type_ids(s.Parser(body.decode('utf-8-sig')).documents())
            self.assertIn(metadata_type_sets.profile()[alias],values)

        for path,raw in originals.items():path.write_bytes(raw)
        dto,sent=self.prepare_and_advance()
        self.assertEqual(set(dto['changed_ids']),set(paths))
        for docs,_,_ in sent.values():
            self.assertNotIn(docflow,s.metadata_relations(docs[0][14]))

    def test_complete_xml_clears_help_with_an_explicit_empty_index(self):
        import object_resources,xml_git
        from test_repository_cache import context

        records=commit.export.inventory(self.working)[2]
        owner,row=next((oid,row) for oid,row in records.items() if row['kind']=='CommonForm')
        name=row['path'][:-4]+'/Ext/Help.xml'
        path=self.working/name
        page=path.with_suffix('')/'ru.html'
        page.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
        page.write_bytes(b'\xef\xbb\xbf<!DOCTYPE html PUBLIC "-//W3C//DTD HTML 4.0 Transitional//EN"><html><body>Test help</body></html>')
        _,sent=self.prepare_and_advance()
        key=owner+'.1'
        self.assertIn(key,sent[owner][2])
        retained={name:version for name,version in serialization_context.external_versions(self.objects[owner][0][11]).items()
                  if name!=key}
        self.assertIn(owner+'.0',retained)
        original=self.image.copy()

        empty=b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>'
        path.write_bytes(empty)
        with mock.patch.object(commit.packets,'assemble',side_effect=AssertionError('Packet with a page left over')):
            with self.assertRaisesRegex(ValueError,'Page or attachment remains for cleared help'):self.prepare_and_advance()
        page.unlink()
        with self.assertRaisesRegex(ValueError,'Native resource remains for cleared file'):
            object_resources.restore_removed_resources({name:key},{name:empty},{},original)

        git_available=shutil.which('git') is not None
        dto,sent=self.prepare_and_advance(use_git=git_available)
        self.assertEqual(dto['changed_ids'],[owner])
        self.assertEqual(set(sent),{owner})
        self.assertFalse(sent[owner][2])
        self.assertEqual(serialization_context.external_versions(self.objects[owner][0][11]),retained)
        self.assertNotIn(key,self.image)
        self.assertEqual({name:raw for name,raw in self.image.items() if name!='versions'},
                         {name:raw for name,raw in original.items() if name not in (key,'versions')})
        self.assertEqual((Path(self.basis['baseline_directory'])/name).read_bytes(),empty)
        if git_available:
            git=xml_git.Git(self.basis['git_directory'],self.basis['source_branch'])
            self.assertEqual(git.files(self.basis['repository_commit'])[name],empty)
        plan=commit.export.plan(dict(context=context(self.objects),directory=str(self.working),
            baseline_directory=self.basis['baseline_directory']))
        self.assertFalse(plan['operations'])

        text=self.catalog_path.read_text(encoding='utf-8-sig')
        self.assertIn('<Comment/>',text)
        self.catalog_path.write_text(text.replace('<Comment/>','<Comment>After help clear</Comment>',1),encoding='utf-8')
        dto,_=self.prepare_and_advance(use_git=git_available)
        self.assertEqual(dto['changed_ids'],[self.catalog])
        self.assertEqual((Path(self.basis['baseline_directory'])/name).read_bytes(),empty)
        if git_available:self.assertEqual(git.files(self.basis['repository_commit'])[name],empty)

    def test_complete_xml_clears_predefined_items_and_keeps_neighbor_modules(self):
        import native_predefined_reader,object_resources,repository_baseline,repository_cache,xml_namespaces,zlib
        from test_repository_cache import context

        owner=self.catalog
        key=owner+'.1c'
        fixture=Path(__file__).with_name('fixtures')/'compiled_predefined_references.json'
        saved=json.loads(fixture.read_text(encoding='utf-8'))
        native=json.loads(zlib.decompress(base64.b64decode(saved['zlib'])))
        original=base64.b64decode(native['image'][native['owner_id']+'.1c'])
        self.image[key]=original
        refs=self.objects[owner][0][11]
        refs.extend([s.atom(key,True),s.atom(uuid.uuid4())])
        refs[0]=s.atom((len(refs)-1)//2)
        self.state['objects']=repository_cache.inventory(context(self.objects))[1]
        self.image['versions']=repository_cache.service_versions(self.image,self.state['objects'])
        generation=self.cache.publish(self.image,self.state)['generation']
        self.basis=repository_baseline.run(dict(mode='initialize',cache_directory=str(self.cache.directory),
            generation=generation,executable=self.executable,working_directory=str(self.working.with_name('complete-predefined'))))
        self.working=Path(self.basis['working_directory'])
        _,_,records,_=commit.export.inventory(self.working)
        name=records[owner]['path'][:-4]+'/Ext/Predefined.xml'
        path=self.working/name
        raw=path.read_text(encoding='utf-8-sig')
        root,scopes=xml_namespaces.parse(raw)
        self.assertTrue(len(root))
        root[:]=[]
        empty=xml_namespaces.render(root,raw,scopes).encode('utf-8')
        path.write_bytes(empty)
        with self.assertRaisesRegex(ValueError,'Native resource is nonempty'):
            object_resources.restore_complete_empty_resources(records,{name:empty},{},self.image)
        previous=self.image.copy()
        retained={name:version for name,version in serialization_context.external_versions(self.objects[owner][0][11]).items()
                  if name!=key}
        self.assertTrue(any(name.endswith('.2') for name in retained))
        dto,sent=self.prepare_and_advance()
        self.assertEqual(dto['changed_ids'],[owner])
        self.assertEqual(set(sent[owner][2]),{key})
        self.assertFalse(native_predefined_reader.read(self.image[key],'Catalog'))
        self.assertEqual({name:raw for name,raw in self.image.items() if name not in (key,'versions')},
                         {name:raw for name,raw in previous.items() if name not in (key,'versions')})
        versions=serialization_context.external_versions(self.objects[owner][0][11])
        self.assertEqual({name:versions[name] for name in retained},retained)
        self.assertEqual((Path(self.basis['baseline_directory'])/name).read_bytes(),empty)
        plan=commit.export.plan(dict(context=context(self.objects),directory=str(self.working),
            baseline_directory=self.basis['baseline_directory']))
        self.assertFalse(plan['operations'])

        definition=self.working/records[owner]['path']
        text=definition.read_text(encoding='utf-8-sig')
        self.assertIn('<Comment/>',text)
        definition.write_text(text.replace('<Comment/>','<Comment>After predefined clear</Comment>',1),encoding='utf-8')
        dto,sent=self.prepare_and_advance()
        self.assertEqual(dto['changed_ids'],[owner])
        self.assertFalse(sent[owner][2])
        self.assertEqual(serialization_context.external_versions(self.objects[owner][0][11]),versions)

    def register_root_child(self,kind,name):
        import metadata_structure,xml_namespaces
        from xml.etree import ElementTree as E

        q=commit.export.Q
        root=self.working/'Configuration.xml';text=root.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(text);children=tree[0].find(q+'ChildObjects')
        E.SubElement(children,q+kind).text=name
        order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        children[:]=sorted(children,key=lambda child:order.index(child.tag.removeprefix(q)))
        root.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')

    def test_complete_xml_clears_binary_template_with_metadata_and_then_refills_it(self):
        import object_resources,xml_git,xml_namespaces
        from test_repository_cache import context
        from xml.etree import ElementTree as E

        q=commit.export.Q;kind='CommonTemplate';name='CompleteBinaryTemplate'
        owner=str(uuid.uuid4());key=owner+'.0'
        node=E.Element(q+'MetaDataObject',dict(version='2.21'))
        properties=E.SubElement(E.SubElement(node,q+kind,dict(uuid=owner)),q+'Properties')
        for field,value in (('Name',name),('Synonym',None),('Comment',None),('TemplateType','BinaryData')):
            E.SubElement(properties,q+field).text=value
        definition=self.working/'CommonTemplates'/(name+'.xml')
        binary=definition.with_suffix('')/'Ext/Template.bin'
        binary.parent.mkdir(parents=True,exist_ok=True)
        binary.write_bytes(b'')
        definition.write_text(E.tostring(node,encoding='unicode'),encoding='utf-8')
        self.register_root_child(kind,name)
        dto,sent=self.prepare_and_advance()
        self.assertEqual(dto['new_ids'],[owner])
        self.assertFalse(sent[owner][2])
        self.assertNotIn(key,self.image)

        binary.write_bytes(b'Original binary payload')
        dto,sent=self.prepare_and_advance()
        self.assertEqual(dto['changed_ids'],[owner])
        self.assertIn(key,sent[owner][2])

        path=binary.relative_to(self.working).as_posix()
        original_version=serialization_context.external_versions(self.objects[owner][0][11])[key]
        binary.write_bytes(b'')
        text=definition.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        tree[0].find(q+'Properties/'+q+'Comment').text='Clear binary with metadata'
        definition.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'Native resource remains for cleared file'):
            object_resources.restore_removed_resources({path:key},{path:b''},{},self.image)

        use_git=shutil.which('git') is not None
        dto,sent=self.prepare_and_advance(use_git=use_git)
        self.assertEqual(dto['changed_ids'],[owner])
        self.assertFalse(dto['removed_ids'] or sent[owner][2])
        self.assertNotIn(key,self.image)
        self.assertNotIn(key,serialization_context.external_versions(self.objects[owner][0][11]))
        self.assertEqual((Path(self.basis['baseline_directory'])/path).read_bytes(),b'')
        if use_git:
            source=xml_git.Git(self.basis['git_directory'],self.basis['source_branch'])
            self.assertEqual(source.files(self.basis['repository_commit'])[path],b'')
        plan=commit.export.plan(dict(context=context(self.objects),directory=str(self.working),
            baseline_directory=self.basis['baseline_directory']))
        self.assertFalse(plan['operations'])

        text=definition.read_text(encoding='utf-8-sig')
        definition.write_text(text.replace('Clear binary with metadata','Metadata after clear'),encoding='utf-8')
        dto,sent=self.prepare_and_advance(use_git=use_git)
        self.assertEqual(dto['changed_ids'],[owner])
        self.assertFalse(sent[owner][2])
        self.assertNotIn(key,self.image)

        binary.write_bytes(b'Refilled binary payload')
        dto,sent=self.prepare_and_advance(use_git=use_git)
        self.assertEqual(dto['changed_ids'],[owner])
        self.assertIn(key,sent[owner][2])
        final_version=serialization_context.external_versions(self.objects[owner][0][11])[key]
        self.assertNotEqual(final_version,original_version)
        self.assertEqual((Path(self.basis['baseline_directory'])/path).read_bytes(),b'Refilled binary payload')

    def test_complete_xml_preserves_empty_aggregate_table_and_allows_later_metadata_change(self):
        import native_resource_references,object_resources,xml_git,xml_namespaces
        from xml.etree import ElementTree as E

        q=commit.export.Q;kind='AccumulationRegister';owner=str(uuid.uuid4());key=owner+'.3'
        fixture=Path(__file__).with_name('fixtures')/'ibcmd_indexes/AccumulationRegisterAggregatesOwner.xml'
        text=fixture.read_text(encoding='utf-8-sig');declaration=E.fromstring(text)[0]
        name=declaration.findtext(q+'Properties/'+q+'Name')
        definition=self.working/'AccumulationRegisters'/(name+'.xml')
        aggregate=definition.with_suffix('')/'Ext/Aggregates.xml'
        aggregate.parent.mkdir(parents=True,exist_ok=True)
        definition.write_text(text.replace(declaration.get('uuid'),owner,1),encoding='utf-8')
        opening='<AccumulationRegisterAggregates xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21">'
        closing='</AccumulationRegisterAggregates>'
        row=(f'<Aggregate id="{uuid.uuid4()}"><Use>Always</Use><Periodicity>Month</Periodicity>'
             f'<Dimensions><Dimension ref="{kind}.{name}.Dimension.Key">true</Dimension></Dimensions></Aggregate>')
        aggregate.write_bytes((opening+row+closing).encode())
        self.register_root_child(kind,name)
        dto,sent=self.prepare_and_advance()
        self.assertEqual(dto['new_ids'],[owner])
        self.assertIn(key,sent[owner][2])

        empty=(opening+closing).encode()
        aggregate.write_bytes(empty)
        path=aggregate.relative_to(self.working).as_posix()
        records=commit.export.inventory(self.working)[2]
        with self.assertRaisesRegex(ValueError,'Native resource is nonempty'):
            object_resources.restore_complete_empty_resources(records,{path:empty},{},self.image)
        use_git=shutil.which('git') is not None
        dto,sent=self.prepare_and_advance(use_git=use_git)
        self.assertEqual(dto['changed_ids'],[owner])
        self.assertEqual(set(sent[owner][2]),{key})
        contents=self.image[key]
        self.assertTrue(native_resource_references.empty_aggregates(contents))
        version=serialization_context.external_versions(self.objects[owner][0][11])[key]
        self.assertEqual((Path(self.basis['baseline_directory'])/path).read_bytes(),empty)
        if use_git:
            source=xml_git.Git(self.basis['git_directory'],self.basis['source_branch'])
            self.assertEqual(source.files(self.basis['repository_commit'])[path],empty)

        text=definition.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        tree[0].find(q+'Properties/'+q+'Comment').text='Metadata after aggregate clear'
        definition.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        dto,sent=self.prepare_and_advance(use_git=use_git)
        self.assertEqual(dto['changed_ids'],[owner])
        self.assertFalse(sent[owner][2])
        self.assertEqual(self.image[key],contents)
        self.assertEqual(serialization_context.external_versions(self.objects[owner][0][11])[key],version)

    def test_complete_xml_preserves_empty_configuration_and_subsystem_interfaces(self):
        import compiled_graph,export_coverage,object_resources,xml_git,xml_namespaces
        from test_repository_cache import context
        from xml.etree import ElementTree as E

        q=commit.export.Q;xr=compiled_graph.XR
        catalog=E.parse(self.catalog_path).getroot()[0]
        name=catalog.findtext(q+'Properties/'+q+'Name')
        command=catalog.find(q+'ChildObjects/'+q+'Command')
        selector='Catalog.'+name+'.Command.'+command.findtext(q+'Properties/'+q+'Name')
        opening=('<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" '
                 'xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" version="2.21">')
        closing='</CommandInterface>'
        content=(opening+f'<CommandsVisibility><Command name="{selector}"><Visibility><xr:Common>true</xr:Common>'
                 '</Visibility></Command></CommandsVisibility>'+closing).encode()

        subsystem=str(uuid.uuid4());filename='CommandScope'
        xml=E.Element(q+'MetaDataObject',version='2.21')
        props=E.SubElement(E.SubElement(xml,q+'Subsystem',uuid=subsystem),q+'Properties')
        for field,value in (('Name',filename),('Synonym',None),('Comment',None),('IncludeHelpInContents','false'),
                           ('IncludeInCommandInterface','true'),('UseOneCommand','false'),
                           ('Explanation',None),('Picture',None),('Content',None)):
            E.SubElement(props,q+field).text=value
        entry=E.SubElement(props.find(q+'Content'),xr+'Item',
                           {'{http://www.w3.org/2001/XMLSchema-instance}type':'xr:MDObjectRef'})
        entry.text='Catalog.'+name;xml.set('xmlns:xr',xr[1:-1])
        definition=self.working/'Subsystems'/(filename+'.xml')
        resource=definition.with_suffix('')/'Ext/CommandInterface.xml'
        resource.parent.mkdir(parents=True)
        definition.write_text(E.tostring(xml,encoding='unicode'),encoding='utf-8')
        self.register_root_child('Subsystem',filename)
        paths=[self.working/'Ext'/name for name in ('CommandInterface.xml','MainSectionCommandInterface.xml')]
        paths.append(resource)
        for path in paths:path.write_bytes(content)
        dto,sent=self.prepare_and_advance()
        self.assertEqual(dto['new_ids'],[subsystem])
        keys={oid:set(sent[oid][2]) for oid in (self.root,subsystem)}
        self.assertEqual({key.rsplit('.',1)[-1] for key in keys[self.root]},{'9','a'})
        self.assertEqual(keys[subsystem],{subsystem+'.1'})

        empty=(opening+closing).encode()
        relative={path.relative_to(self.working).as_posix():empty for path in paths}
        for path in paths:path.write_bytes(empty)
        records=commit.export.inventory(self.working)[2]
        with self.assertRaisesRegex(ValueError,'Native resource is nonempty'):
            object_resources.restore_complete_empty_resources(records,relative,{},self.image)
        use_git=shutil.which('git') is not None
        dto,sent=self.prepare_and_advance(use_git=use_git)
        self.assertEqual(set(dto['changed_ids']),{self.root,subsystem})
        self.assertFalse(dto['removed_ids'])
        self.assertEqual({oid:set(sent[oid][2]) for oid in keys},keys)
        contents={key:self.image[key] for group in keys.values() for key in group}
        self.assertTrue(all(export_coverage.empty_command_interface(raw) for raw in contents.values()))
        versions={oid:serialization_context.external_versions(self.objects[oid][0][11]) for oid in keys}
        for path in relative:self.assertEqual((Path(self.basis['baseline_directory'])/path).read_bytes(),empty)
        if use_git:
            git=xml_git.Git(self.basis['git_directory'],self.basis['source_branch'])
            files=git.files(self.basis['repository_commit'])
            self.assertEqual({path:files[path] for path in relative},relative)
        plan=commit.export.plan(dict(context=context(self.objects),directory=str(self.working),
            baseline_directory=self.basis['baseline_directory']))
        self.assertFalse(plan['operations'])

        for declaration in (self.working/'Configuration.xml',definition):
            text=declaration.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
            tree[0].find(q+'Properties/'+q+'Comment').text='After interface clear'
            declaration.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        dto,sent=self.prepare_and_advance(use_git=use_git)
        self.assertEqual(set(dto['changed_ids']),{self.root,subsystem})
        self.assertTrue(all(not sent[oid][2] for oid in keys))
        self.assertEqual({key:self.image[key] for key in contents},contents)
        self.assertEqual({oid:serialization_context.external_versions(self.objects[oid][0][11]) for oid in keys},versions)

    def test_complete_xml_deletes_root_owned_form_and_updates_its_catalog(self):
        import repository_cache,xml_namespaces
        from test_repository_cache import context

        catalog=self.catalog
        def publish():
            self.state['objects']=repository_cache.inventory(context(self.objects))[1]
            self.cache.publish(self.image,self.state)
        self.objects[catalog][0][4]=s.atom(self.root)
        publish()
        form=self.fixture.add_owned_form(self.catalog_path,'CompleteDeletedForm')
        created,sent=self.prepare_and_advance()
        self.assertEqual(created['new_ids'],[form])
        self.assertEqual(set(sent),{catalog,form})
        self.assertIn(form,dict(metadata_context.children(self.objects[catalog][0])))
        self.assertEqual(s.val(self.objects[catalog][0][4]),self.root)
        catalog_xml=self.catalog_path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(catalog_xml)
        children=tree[0].find(commit.export.Q+'ChildObjects')
        children.remove(next(child for child in children if child.tag==commit.export.Q+'Form' and child.text=='CompleteDeletedForm'))
        self.catalog_path.write_text(xml_namespaces.render(tree,catalog_xml,scopes),encoding='utf-8')
        path=self.catalog_path.with_suffix('')/'Forms/CompleteDeletedForm.xml'
        for file in [path,*path.with_suffix('').rglob('*')]:
            if file.is_file():file.unlink()

        self.objects[form][0][4]=s.atom(str(uuid.uuid4()))
        publish()
        with self.assertRaisesRegex(ValueError,'Unsupported repository owner'):
            self.prepare_and_advance()
        self.objects[form][0][4]=s.atom(self.root)
        publish()
        dto,sent=self.prepare_and_advance(original_crcs={form:'A1B2C3D4'})
        self.assertEqual(dto['removed_ids'],[form])
        self.assertEqual(set(sent),{catalog})
        raw=s.inflate(base64.b64decode(dto['data'])[len(s.SERIALIZER):])
        flags=s.Parser(s.read_record(raw,0)[0].decode('utf-8-sig')).documents()[0][4]
        self.assertEqual({s.val(oid):s.val(flag) for oid,flag in zip(flags[1::2],flags[2::2])}[form],'0')
        deleted=next(row for row in dto['requested'] if row['id']==form)
        self.assertEqual((deleted['parent_id'],deleted['owner_id']),(catalog,self.root))
        self.assertTrue(deleted['original'].endswith('a1b2c3d4'))
        self.assertEqual(s.val(self.objects[catalog][0][4]),self.root)
        self.assertNotIn(form,self.image)
        self.assertNotIn(form+'.0',self.image)
        self.assertNotIn(form,dict(metadata_context.children(self.objects[catalog][0])))

    def test_whole_standalone_changes_and_preserves_exchange_settings_across_receipts(self):
        import standalone_exchange
        import xml_git
        from native_resource_references import standalone_layout
        from xml.etree import ElementTree as E
        import xml_namespaces

        path=self.working/standalone_exchange.PATH
        original=self.image.copy()
        raw=path.read_text(encoding='utf-8-sig')
        node,scopes=xml_namespaces.parse(raw)
        for old in node.findall(standalone_exchange.SETTINGS):node.remove(old)
        settings=E.SubElement(node,standalone_exchange.SETTINGS)
        E.SubElement(settings,standalone_exchange.SELECTOR).text=self.plan_name
        values=('false','600','1500','30')
        for name,value in zip(standalone_exchange.OPTION_NAMES,values):
            E.SubElement(settings,standalone_exchange.Q+name).text=value
        explicit=xml_namespaces.render(node,raw,scopes).encode('utf-8')
        path.write_bytes(explicit)
        git_available=shutil.which('git') is not None
        dto,sent=self.prepare_and_advance(use_git=git_available)
        self.assertEqual(dto['changed_ids'],[self.root])
        self.assertEqual(set(sent[self.root][2]),{self.key})
        self.assertEqual({key for key in original if self.image[key]!=original[key]},{self.key,'versions'})
        self.assertEqual(standalone_exchange.native_settings(standalone_layout(self.image[self.key])),
                         [self.plan_id,'0','600','1500','0','30'])
        self.assertEqual((Path(self.basis['baseline_directory'])/standalone_exchange.PATH).read_bytes(),explicit)
        if git_available:
            git=xml_git.Git(self.basis['git_directory'],self.basis['source_branch'])
            self.assertEqual(git.files(self.basis['repository_commit'])[standalone_exchange.PATH],explicit)

        old=self.image.copy()
        root_path=self.working/'Configuration.xml'
        raw_root=root_path.read_text(encoding='utf-8-sig')
        root_node,root_scopes=xml_namespaces.parse(raw_root)
        root_node[0].find(commit.export.Q+'Properties/'+commit.export.Q+'Version').text='9.1.5'
        root_path.write_text(xml_namespaces.render(root_node,raw_root,root_scopes),encoding='utf-8')
        dto,sent=self.prepare_and_advance(use_git=git_available)
        self.assertEqual(dto['changed_ids'],[self.root])
        self.assertEqual(dto['version_code'],'9.1.5')
        self.assertNotIn(self.key,sent[self.root][2])
        self.assertEqual(next(row['action'] for row in dto['externals'] if row['name']==self.key),0)
        self.assertEqual(self.image[self.key],old[self.key])

        xml=self.catalog_path.read_bytes()
        self.assertIn(b'<CodeLength>9</CodeLength>',xml)
        self.catalog_path.write_bytes(xml.replace(b'<CodeLength>9</CodeLength>',b'<CodeLength>12</CodeLength>'))
        updated=explicit.replace(b'>600<',b'>900<')
        path.write_bytes(updated)
        dto,sent=self.prepare_and_advance(use_git=git_available)
        self.assertEqual(set(dto['changed_ids']),{self.catalog,self.root})
        self.assertEqual(set(sent[self.root][2]),{self.key})
        self.assertEqual(standalone_exchange.native_settings(standalone_layout(self.image[self.key]))[2],'900')
        if git_available:self.assertEqual(git.files(self.basis['repository_commit'])[standalone_exchange.PATH],updated)

        path.unlink()
        dto,sent=self.prepare_and_advance(use_git=git_available)
        self.assertEqual(dto['changed_ids'],[self.root])
        self.assertFalse(sent[self.root][2])
        self.assertNotIn(self.key,self.image)
        self.assertFalse((Path(self.basis['baseline_directory'])/standalone_exchange.PATH).exists())
        if git_available:self.assertNotIn(standalone_exchange.PATH,git.files(self.basis['repository_commit']))

        module=self.working/'Ext/SessionModule.bsl'
        module.unlink()
        dto,_=self.prepare_and_advance()
        self.assertEqual(dto['changed_ids'],[self.root])
        self.assertNotIn(self.module_key,self.image)

        path.write_bytes(explicit)
        dto,sent=self.prepare_and_advance()
        self.assertEqual(dto['changed_ids'],[self.root])
        self.assertEqual(set(sent[self.root][2]),{self.key})
        self.assertNotIn(self.module_key,self.image)
        self.assertEqual(standalone_exchange.native_settings(standalone_layout(self.image[self.key])),
                         [self.plan_id,'0','600','1500','0','30'])
        path.write_bytes(updated)
        dto,sent=self.prepare_and_advance(use_git=git_available)
        self.assertEqual(set(sent[self.root][2]),{self.key})
        self.assertNotIn(self.module_key,self.image)
        self.assertEqual(standalone_exchange.native_settings(standalone_layout(self.image[self.key]))[2],'900')
        self.assertEqual((Path(self.basis['baseline_directory'])/standalone_exchange.PATH).read_bytes(),updated)

    def test_last_root_module_removal_preserves_full_standalone_and_allows_next_change(self):
        import repository_baseline
        from export_snapshot import version_map
        import standalone_exchange as exchange
        import xml_git

        raw=(self.working/exchange.PATH).read_bytes()
        original=self.image.copy()
        version=self.state['objects'][self.root]['externals'][self.key]
        (self.working/'Ext/SessionModule.bsl').unlink()
        dto,sent=self.prepare_and_advance()
        self.assertEqual(dto['changed_ids'],[self.root])
        self.assertEqual(sent[self.root][1],original[self.root])
        self.assertFalse(sent[self.root][2])
        self.assertNotIn(self.module_key,self.image)
        self.assertEqual({key for key in original if original[key]!=self.image.get(key)},{self.module_key,'versions'})
        self.assertEqual(self.state['objects'][self.root]['externals'][self.key],version)
        self.assertEqual((Path(self.basis['baseline_directory'])/exchange.PATH).read_bytes(),raw)

        xml=self.catalog_path.read_bytes()
        self.assertIn(b'<CodeLength>9</CodeLength>',xml)
        self.catalog_path.write_bytes(xml.replace(b'<CodeLength>9</CodeLength>',b'<CodeLength>12</CodeLength>'))
        git_available=shutil.which('git') is not None
        dto,_=self.prepare_and_advance(use_git=git_available)
        self.assertEqual(dto['changed_ids'],[self.catalog])
        self.assertEqual(self.image[self.key],original[self.key])
        self.assertEqual(self.state['objects'][self.root]['externals'][self.key],version)
        self.assertEqual((Path(self.basis['baseline_directory'])/exchange.PATH).read_bytes(),raw)
        if git_available:
            git=xml_git.Git(self.basis['git_directory'],self.basis['source_branch'])
            files=git.files(self.basis['repository_commit'])
            self.assertEqual(files[exchange.PATH],raw)
            self.assertNotIn('Ext/SessionModule.bsl',files)

        state,cf=self.cache.load_state()
        initialized=repository_baseline.run(dict(mode='initialize',cache_directory=str(self.cache.directory),
            generation=state['generation'],executable=self.executable,
            working_directory=str(self.cache.directory.parent/'reinitialized-without-module')))
        fresh=Path(initialized['baseline_directory'])
        self.assertTrue((fresh/exchange.PATH).is_file())
        self.assertFalse((fresh/'Ext/SessionModule.bsl').exists())
        versions=version_map({'ConfigDumpInfo.xml':(fresh/'ConfigDumpInfo.xml').read_bytes()})
        self.assertIn(self.key,versions)
        self.assertNotIn(self.module_key,versions)
        self.assertEqual(self.cache.load_state(),(state,cf))

    def test_complete_picture_remains_editable_after_the_last_root_module_is_removed(self):
        from test_object_resources import ObjectResourceTests

        (self.working/'Ext/SessionModule.bsl').unlink()
        picture=self.working/'Ext/Splash.xml';payload=picture.with_suffix('')/'Picture.png'
        payload.parent.mkdir()
        picture.write_bytes(b'<ExtPicture xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" version="2.21"><Picture><xr:Abs>Picture.png</xr:Abs><xr:LoadTransparent>false</xr:LoadTransparent></Picture></ExtPicture>')
        payload.write_bytes(ObjectResourceTests.png((255,0,0)))
        key=self.module_key.removesuffix('.7')+'.2'
        _,sent=self.prepare_and_advance()
        self.assertEqual(set(sent[self.root][2]),{key});self.assertNotIn(self.module_key,self.image)
        expected=ObjectResourceTests.png((0,255,0));payload.write_bytes(expected)
        _,sent=self.prepare_and_advance()
        self.assertEqual(set(sent[self.root][2]),{key});self.assertNotIn(self.module_key,self.image)
        promoted=Path(self.basis['baseline_directory'])/'Ext/Splash/Picture.png'
        self.assertEqual(promoted.read_bytes(),expected)

    def test_unknown_unchanged_native_standalone_layout_stays_byte_identical(self):
        import standalone_exchange

        original=self.image[self.key]
        xml=self.catalog_path.read_bytes()
        self.catalog_path.write_bytes(xml.replace(b'<CodeLength>9</CodeLength>',b'<CodeLength>11</CodeLength>'))
        with mock.patch.object(standalone_exchange,'native_settings',side_effect=ValueError('Unknown native settings layout')):
            dto,_=self.prepare_and_advance()
        self.assertEqual(dto['changed_ids'],[self.catalog])
        self.assertEqual(self.image[self.key],original)

    def test_replacement_uuid_rebinds_full_root_registration_and_unchanged_resources(self):
        from xml.etree import ElementTree as ET

        from native_resource_references import home_page,standalone_content
        import standalone_exchange as exchange
        from test_repository_cache import context
        import xml_namespaces

        old,form=next((oid,row) for oid,row in commit.export.inventory(self.working)[2].items() if row['kind']=='CommonForm')
        standalone=self.working/exchange.PATH
        raw=standalone.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        item=ET.Element(exchange.Q+'UsedItem');tree.insert(0,item)
        ET.SubElement(item,exchange.Q+'Metadata').text='CommonForm.'+form['name']
        standalone.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        (self.working/'Ext/SessionModule.bsl').unlink()
        self.prepare_and_advance()

        files={name:(self.working/name).read_bytes() for name in ('Configuration.xml','Ext/HomePageWorkArea.xml',exchange.PATH)}
        page,=(key for key in self.state['objects'][self.root]['externals'] if key.endswith('.8'))
        source=self.image.copy()
        self.assertIn(old,home_page(source[page]));self.assertIn(old,standalone_content(source[self.key]))
        new=str(uuid.uuid4());definition=self.working/form['path']
        definition.write_bytes(definition.read_bytes().replace(old.encode(),new.encode()))
        plan,_=commit.prepare(dict(context=context(self.objects),directory=str(self.working),
            baseline_directory=self.basis['baseline_directory']))
        root_change=next(row for row in plan['operations'] if row['object_id']==self.root)
        self.assertTrue(root_change['child_membership_changed'])
        self.assertEqual(root_change['changed_files'],[])
        self.assertIn(self.root,plan['capture_ids'])

        dto,sent=self.prepare_and_advance(use_git=shutil.which('git') is not None)
        self.assertEqual(dto['new_ids'],[new]);self.assertEqual(dto['removed_ids'],[old])
        self.assertEqual(dto['changed_ids'],[self.root]);self.assertEqual(set(sent),{new,self.root})
        children=dict(metadata_context.children(sent[self.root][0][0]))
        self.assertIn(new,children);self.assertNotIn(old,children)
        self.assertEqual(set(sent[self.root][2]),{page,self.key})
        self.assertNotIn(self.module_key,self.image)
        self.assertEqual(home_page(sent[self.root][2][page]),{new})
        self.assertEqual(standalone_content(sent[self.root][2][self.key]),(standalone_content(source[self.key])-{old})|{new})
        self.assertEqual(self.image[self.catalog],source[self.catalog])
        self.assertNotIn(old,self.image)
        for name,expected in files.items():
            self.assertEqual((Path(self.basis['baseline_directory'])/name).read_bytes(),expected,name)

        root_file=self.working/'Configuration.xml'
        raw=root_file.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        registrations=tree[0].find(commit.export.Q+'ChildObjects')
        registrations.remove(next(node for node in registrations if node.tag==commit.export.Q+'CommonForm' and node.text==form['name']))
        root_file.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        for name in form['files']:(self.working/name).unlink()
        with self.assertRaisesRegex(ValueError,'(CommonForm|standalone|dependency|referenc)'):
            self.prepare_and_advance()

    def test_replacement_catalog_rebinds_unchanged_type_and_exchange_plan(self):
        import compiled_graph
        import metadata_type_references
        import native_streams
        from native_resource_references import exchange_plan,standalone_content
        import xml_namespaces

        objects=commit.export.inventory(self.working)[2]
        catalog=objects[self.catalog]
        constant=next(row for row in objects.values() if row['kind']=='Constant')
        plan=next(row for row in objects.values() if row['kind']=='ExchangePlan')
        suffix,=(suffix for suffix,route in native_streams.routes('ExchangePlan').items() if route['codec']=='ExchangePlanContent')
        content_key=plan['id']+suffix
        constant_path=self.working/constant['path']
        text=constant_path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        type_node=tree[0].find('.//'+commit.export.Q+'Type')
        field=type_node.find('{http://v8.1c.ru/8.1/data/core}Type')
        field.text='cfg:CatalogRef.'+catalog['name']
        type_node[:]=[field]
        constant_xml=xml_namespaces.render(tree,text,scopes).encode('utf-8')
        constant_path.write_bytes(constant_xml)
        self.prepare_and_advance()
        self.assertIn(self.catalog,exchange_plan(self.image[content_key]))
        self.assertIn(self.catalog,standalone_content(self.image[self.key]))
        old_type,=metadata_type_references.type_ids(s.Parser(self.image[constant['id']].decode('utf-8-sig')).documents())
        identities={self.catalog,*compiled_graph.features(catalog),*compiled_graph.generated(catalog)}
        rebound={oid:str(uuid.uuid4()) for oid in identities}
        self.assertIn(old_type,rebound)
        raw=self.catalog_path.read_bytes()
        for old,new in rebound.items():raw=raw.replace(old.encode(),new.encode())
        self.catalog_path.write_bytes(raw)

        dto,sent=self.prepare_and_advance()
        new=rebound[self.catalog]
        self.assertEqual(dto['new_ids'],[new]);self.assertEqual(dto['removed_ids'],[self.catalog])
        self.assertEqual(set(dto['changed_ids']),{self.root,constant['id'],plan['id']})
        types=metadata_type_references.type_ids(s.Parser(sent[constant['id']][1].decode('utf-8-sig')).documents())
        self.assertEqual(types,{rebound[old_type]})
        self.assertIn(new,exchange_plan(sent[plan['id']][2][content_key]))
        self.assertNotIn(self.catalog,exchange_plan(sent[plan['id']][2][content_key]))
        self.assertIn(new,standalone_content(sent[self.root][2][self.key]))
        self.assertEqual((Path(self.basis['baseline_directory'])/constant['path']).read_bytes(),constant_xml)

    def test_replacement_exchange_plan_rebinds_selector_from_stock_export(self):
        from xml.etree import ElementTree as ET

        import compiled_graph
        from native_resource_references import standalone_layout
        import repository_baseline
        import standalone_exchange as exchange
        import xml_namespaces

        resource=self.working/exchange.PATH
        raw=resource.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        for previous in tree.findall(exchange.SETTINGS):tree.remove(previous)
        settings=ET.SubElement(tree,exchange.SETTINGS)
        ET.SubElement(settings,exchange.SELECTOR).text=self.plan_name
        for tag,value in zip(exchange.OPTION_NAMES,('false','600','1500','30')):
            ET.SubElement(settings,exchange.Q+tag).text=value
        resource.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        self.prepare_and_advance()

        state,_=self.cache.load_state()
        self.basis=repository_baseline.run(dict(mode='initialize',cache_directory=str(self.cache.directory),generation=state['generation'],
            executable=self.executable,working_directory=str(self.cache.directory.parent/'stock-selector')))
        self.working=Path(self.basis['working_directory'])
        exported=(self.working/exchange.PATH).read_bytes()
        tree,_,selector,_=exchange.settings(exported)
        self.assertIsNone(selector)
        self.assertIn(self.plan_name,{item.findtext(exchange.Q+'Metadata') for item in tree.findall(exchange.Q+'PriorityItem')})

        plan=commit.export.inventory(self.working)[2][self.plan_id]
        identities={self.plan_id,*compiled_graph.features(plan),*compiled_graph.generated(plan)}
        mapping={oid:str(uuid.uuid4()) for oid in identities}
        path=self.working/plan['path'];xml=path.read_bytes()
        for old,new in mapping.items():xml=xml.replace(old.encode(),new.encode())
        path.write_bytes(xml)
        dto,sent=self.prepare_and_advance()
        new=mapping[self.plan_id]
        self.assertEqual(dto['removed_ids'],[self.plan_id]);self.assertEqual(dto['new_ids'],[new])
        layout=standalone_layout(sent[self.root][2][self.key])
        self.assertEqual(exchange.native_settings(layout),[new,'0','600','1500','0','30'])
        self.assertNotIn(self.plan_id,layout.references)
        self.assertEqual((Path(self.basis['baseline_directory'])/exchange.PATH).read_bytes(),exported)


if __name__ == '__main__':
    unittest.main()
