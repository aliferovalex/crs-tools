"""Whole resource files use the same stock bootstrap in a partial CF basis."""
import os,unittest,uuid,json
from pathlib import Path
import test_partial_dependencies as fixtures
import test_object_resources as resource_fixtures
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import xml_compare
from crs_tools.changes import object_resources
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.workspace import baseline_publication
from crs_tools.workspace import repository_baseline as baseline
from crs_tools.formats import xml_namespaces
from crs_tools.repository import metadata_context
from crs_tools.formats import native_metadata as native
from crs_tools.build import partial_preparation
from crs_tools.cache import repository_cache
from crs_tools.workspace import partial_workspace
from crs_tools.exports import partial_baseline as partial
from test_repository_cache import snapshot


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class PartialResourceTests(unittest.TestCase):
    def setUp(self):
        self.case=fixtures.NativePartialDependencyTests();self.case.setUp();self.addCleanup(self.case.doCleanups)
        for oid,docs in metadata_context.context_objects(self.case.data['context']).items():
            if oid==self.case.hidden:continue
            streams={native.val(key):self.case.image[native.val(key)] for key in docs[0][11][1::2]}
            self.case.data['snapshots'][oid]=snapshot(oid,docs,self.case.image[oid],streams)

    def change_home_page(self):
        self.case.materialize('Configuration');path=self.case.working/'Ext/HomePageWorkArea.xml'
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree.find('.//{http://v8.1c.ru/8.3/xcf/extrnprops}Height').text='20'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        return path

    def compile(self):
        return baseline.run(dict(mode='compile_partial',cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],
            executable=self.case.compiler,output_directory=str(self.case.work/('resources-'+uuid.uuid4().hex))))

    def request(self,compiled):
        return dict(cache_directory=str(self.case.cache.directory),compilation_directory=str(Path(compiled['review_file']).parent),
            review_sha256=compiled['review_sha256'],repository_id=self.case.data['repository_id'],repository='fixture',platform=self.case.data['platform'],
            repository_version=self.case.data['repository_version'],repository_version_after=self.case.data['repository_version'],
            context=self.case.data['context'],snapshots=self.case.data['snapshots'])

    def test_home_page_resource_does_not_compile_unrepresented_root_children(self):
        self.change_home_page();dto,compiled=self.case.prepare()
        root=self.case.ids['Configuration'];self.assertEqual(dto['changed_ids'],[root])
        self.assertEqual(compiled['compiler'],'ibcmd-bootstrap-resources')
        self.assertNotIn(self.case.hidden,compiled['compilation_context']['object_ids'])
        self.assertNotIn(root,compiled['compilation_context']['selected_ids'])
        self.assertEqual(compiled['compilation_context']['owner_ids'],[root])
        before,_=cf_records.record_fingerprints(self.case.cache.load_state()[1]);after,_=cf_records.record_fingerprints(compiled['compiled_cf'])
        self.assertEqual(before[root],after[root]);self.assertEqual(before[self.case.hidden],after[self.case.hidden])
        self.assertEqual(len(dto['externals']),2)

    def test_resource_plan_uses_bootstrap_without_running_the_compiler(self):
        self.change_home_page()
        from unittest import mock
        with mock.patch.object(ibcmd_backend.Compiler,'execute',side_effect=AssertionError('No compiler in plan')):
            result=baseline.run(dict(mode='plan_partial',cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id']))
        self.assertEqual(result['compiler'],'ibcmd-bootstrap-resources')
        self.assertEqual({row['option'] for row in result['routed_records']},{'bootstrap-resource'})

    def test_home_page_can_clear_its_whole_column_with_unrepresented_metadata_preserved(self):
        path=self.change_home_page();raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        for column in tree.findall('{http://v8.1c.ru/8.3/xcf/extrnprops}Column'):column[:]=[]
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto,compiled=self.case.prepare();self.assertEqual(dto['changed_ids'],[self.case.ids['Configuration']])
        self.assertNotIn(self.case.hidden,compiled['compilation_context']['object_ids'])

    def test_resource_context_cannot_be_removed_by_forging_the_compiler_label(self):
        self.change_home_page();compiled=self.compile();path=Path(compiled['review_file'])
        review=json.loads(path.read_text(encoding='utf-8'));review.pop('compilation_context');review['compiler']='ibcmd-overlay'
        path.write_text(json.dumps(review),encoding='utf-8');request=self.request(compiled);request['review_sha256']=repository_cache.digest(path.read_bytes())
        with self.assertRaisesRegex(ValueError,'Missing or unexpected bootstrap compilation context'):partial_preparation.prepare(request)

    def test_resource_context_is_recomputed_instead_of_trusting_the_saved_object_list(self):
        self.change_home_page();compiled=self.compile();path=Path(compiled['review_file'])
        review=json.loads(path.read_text(encoding='utf-8'));review['compilation_context']['object_ids'].remove(self.case.ids['Language'])
        path.write_text(json.dumps(review),encoding='utf-8');request=self.request(compiled);request['review_sha256']=repository_cache.digest(path.read_bytes())
        with self.assertRaisesRegex(ValueError,'differs from verified declarations'):partial_preparation.prepare(request)

    def test_resource_review_cannot_drop_submission_and_context_together(self):
        self.change_home_page();compiled=self.compile();path=Path(compiled['review_file'])
        review=json.loads(path.read_text(encoding='utf-8'));review.pop('compilation_context');review.pop('submitted_files');review['compiler']='ibcmd-overlay'
        path.write_text(json.dumps(review),encoding='utf-8');request=self.request(compiled);request['review_sha256']=repository_cache.digest(path.read_bytes())
        with self.assertRaisesRegex(ValueError,'Bootstrap or supplied streams require submitted whole files'):
            partial_preparation.prepare(request)


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class PartialResourceFamilyTests(unittest.TestCase):
    def setUp(self):
        self.resource=resource_fixtures.ObjectResourceTests();self.resource.setUp();self.addCleanup(self.resource.doCleanups)
        self.life=self.resource.life

    def initialize(self,oid,*,legacy=False,working_name='partial-resource-working'):
        self.oid=oid;self.ctx=self.life.case.fixture['context'];root,rows,_=repository_cache.inventory(self.ctx)
        image=dict(self.life.model.image);image['versions']=repository_cache.service_versions(image,rows)
        self.state=dict(repository_id=self.life.case.sources['repository_id'],repository_version=self.life.case.sources['repository_version'],
            platform=self.life.request['platform'],root_id=root,objects=rows)
        self.cache=repository_cache.Cache(self.life.case.work/'partial-resource-cache');generation=self.cache.publish(image,self.state)['generation']
        self.basis=baseline.run(dict(mode='initialize',allow_partial=True,cache_directory=str(self.cache.directory),generation=generation,
            working_directory=str(self.life.case.work/working_name),executable=self.life.request['executable']))
        if legacy:
            folder=Path(self.basis['manifest_file']).parent;coverage=partial.verify(folder,self.basis)
            for name,row in coverage['files'].items():
                if oid in row['owner_ids'] and name.endswith('.png'):
                    row['owner_ids']=[]
                    for entry in coverage['entries'].values():
                        if name in entry['outputs']:entry['outputs'].remove(name)
            partial.json_file(folder/'coverage.json',coverage);manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
            manifest['coverage_sha256']=repository_cache.digest((folder/'coverage.json').read_bytes())
            marker=dict(schema=1,baseline_id=manifest['baseline_id'],coverage_sha256=manifest['coverage_sha256'])
            partial.json_file(folder/'xml'/partial.MARKER,marker);partial.json_file(Path(manifest['working_directory'])/partial.MARKER,marker)
            self.basis=baseline_publication.publish(self.cache,folder,manifest)
        self.coverage=partial.verify(Path(self.basis['manifest_file']).parent,self.basis);self.working=Path(self.basis['working_directory'])
        partial_workspace.materialize(dict(cache_directory=str(self.cache.directory),baseline_id=self.basis['baseline_id'],object_ids=[oid]))
        self.snapshots={key:snapshot(key,docs,image[key],{native.val(name):image[native.val(name)] for name in docs[0][11][1::2]})
            for key,docs in metadata_context.context_objects(self.ctx).items()}

    def preparation_request(self,path,review_sha256):
        return dict(cache_directory=str(self.cache.directory),compilation_directory=str(path.parent),
            review_sha256=review_sha256,repository_id=self.state['repository_id'],repository='fixture',platform=self.state['platform'],
            repository_version=self.state['repository_version'],repository_version_after=self.state['repository_version'],context=self.ctx,snapshots=self.snapshots)

    def prepare(self,*,stored=False,compiler=None,**options):
        compiled=baseline.run(dict(mode='compile_partial',cache_directory=str(self.cache.directory),baseline_id=self.basis['baseline_id'],
            executable=self.life.request['executable'],output_directory=str(self.life.case.work/('partial-resource-'+uuid.uuid4().hex)),
            **options))
        dto=partial_preparation.prepare(self.preparation_request(Path(compiled['review_file']),compiled['review_sha256']))
        if stored:
            self.assertIn(self.oid,dto['changed_ids']);self.assertEqual(compiled['compiler'],compiler or 'ibcmd-bootstrap-stored-lifecycle')
        else:
            self.assertEqual(dto['changed_ids'],[self.oid]);self.assertEqual(compiled['compiler'],compiler or 'ibcmd-bootstrap-resources')
        before,_=cf_records.record_fingerprints(self.cache.load_state()[1]);after,_=cf_records.record_fingerprints(compiled['compiled_cf'])
        self.assertTrue(all(before[key]==after[key] for key in before.keys()-set(compiled['changed_records'])-set(compiled.get('removed_records',()))-{'versions'}))
        return dto,compiled

    def add_help(self):
        oid=next(key for key,row in self.life.case.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('CommonForm'))
        self.resource.source_resource(oid,set());self.initialize(oid)
        self.assertNotIn(oid+'.1',self.coverage['entries'])
        primary=self.working/(self.coverage['objects'][oid]['definition']['path'][:-4]+'/Ext/Help.xml')
        primary.parent.mkdir(parents=True,exist_ok=True)
        primary.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
        page=primary.with_suffix('')/'ru.html';page.parent.mkdir();page.write_bytes(xml_compare.HELP_DOCTYPE+b'<html><body>New resource</body></html>')
        return oid,primary

    def clear_help(self):
        oid=self.resource.help_source(with_attachment=True);self.initialize(oid)
        primary=next(self.working.rglob('Help.xml'))
        for path in primary.with_suffix('').rglob('*'):
            if path.is_file():path.unlink()
        primary.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>')
        return oid,primary

    def unmaterialize_outside_resource(self,oid,primary):
        frozen=Path(self.basis['baseline_directory'])
        resource=primary.relative_to(self.working)
        folder=resource.with_suffix('')
        originals={name:(frozen/name).read_bytes() for name,row in self.coverage['files'].items()
                   if row['owner_ids']==[oid] and Path(name)!=resource and folder not in Path(name).parents}
        for name in originals:
            (self.working/name).unlink(missing_ok=True)
        return originals

    def verify_sparse_unchanged_files(self,originals):
        frozen=Path(self.basis['baseline_directory'])
        self.assertEqual({name:(frozen/name).read_bytes() for name in originals},originals)
        self.assertFalse(any((self.working/name).exists() for name in originals))

    def test_new_help_creates_a_stream_on_an_existing_owner_and_promotes(self):
        oid,primary=self.add_help();originals=self.unmaterialize_outside_resource(oid,primary)
        dto,compiled=self.prepare(stored=True)
        self.assertEqual(compiled['added_records'],[oid+'.1']);self.assertEqual(compiled['changed_records'],[])
        self.assertEqual(compiled['preserved_body_ids'],[oid]);self.assertEqual(dto['new_ids'],[])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.1'])
        self.advance(dto,compiled);self.assertIn(oid+'.1',self.coverage['entries'])
        self.assertIn(primary.relative_to(self.working).as_posix(),self.coverage['files'])
        self.verify_sparse_unchanged_files(originals)

    def test_partial_module_preserves_info_with_and_without_stored_creation(self):
        from crs_tools.exports.export_coverage import _module
        from crs_tools.changes.module_commit import module_companions
        from test_module_commit import native_module
        from test_partial_structure_preparation import packet_objects

        owner,key,name=self.life.metadata_module_group(root_edit=False,owner_edit=False)
        info=b'\xef\xbb\xbf{3,1,0,"source-info",0}'
        self.life.model.image[key]=native_module(_module(self.life.model.image[key]),info=info)
        self.initialize(owner)
        target=(self.life.working/name).read_bytes()
        frozen=Path(self.basis['baseline_directory'])
        sparse={path:(frozen/path).read_bytes() for path,row in self.coverage['files'].items()
                if row['owner_ids']==[owner] and path!=name}
        for path in sparse:
            (self.working/path).unlink()
        (self.working/name).write_bytes(target)
        dto,compiled=self.prepare(compiler='ibcmd-overlay')
        self.assertEqual(compiled['changed_records'],[key])
        self.assertEqual(compiled['changed_files'],[name])
        raw=packet_objects(dto)[owner][2][key]
        self.assertEqual(module_companions(raw),{'info':info})
        self.assertEqual(_module(raw),target.decode('utf-8-sig'))

        created=self.clone_catalog()
        plan=baseline.run(dict(mode='plan_partial',cache_directory=str(self.cache.directory),baseline_id=self.basis['baseline_id']))
        self.assertIn(owner,plan['external_snapshot_ids'])
        self.assertIn(dict(name=key,owner_id=owner,path=name,option='bootstrap-resource'),plan['routed_records'])
        dto,compiled=self.prepare(stored=True)
        self.assertEqual(dto['new_ids'],[created])
        self.assertNotIn(owner,compiled['changed_records'])
        self.assertFalse(set(sparse)&set(compiled['changed_files']))
        raw=packet_objects(dto)[owner][2][key]
        self.assertEqual(module_companions(raw),{'info':info})
        self.assertTrue(xml_compare.file_equal(name,_module(raw).encode(),target))
        self.advance(dto,compiled)
        frozen=Path(self.basis['baseline_directory'])
        self.assertEqual({path:(frozen/path).read_bytes() for path in sparse},sparse)
        self.assertFalse(any((self.working/path).exists() for path in sparse))

    def test_partial_inline_command_module_can_be_edited_without_the_owner_declaration(self):
        from crs_tools.exports.export_coverage import _module
        from test_partial_structure_preparation import packet_objects

        owner,_,_=self.life.metadata_module_group(root_edit=False,owner_edit=False)
        self.initialize(owner)
        key,name=next((key,path) for key,row in self.coverage['entries'].items() if row['owner_id']==owner
                      for path in row['outputs'] if path.endswith('/Ext/CommandModule.bsl'))
        source=(self.working/name).read_bytes()+b'\r\n// Changed command module\r\n'
        for path,row in self.coverage['files'].items():
            if row['owner_ids']==[owner] and path!=name:
                (self.working/path).unlink()
        (self.working/name).write_bytes(source)
        dto,compiled=self.prepare(compiler='ibcmd-overlay')
        self.assertEqual(compiled['changed_files'],[name])
        self.assertEqual(compiled['changed_records'],[key])
        self.assertTrue(dto['review']['reference_graph_unchanged'])
        raw=packet_objects(dto)[owner][2][key]
        self.assertTrue(xml_compare.file_equal(name,source,_module(raw).encode()))

    def test_explicit_empty_help_removes_its_native_stream_and_retains_the_empty_xml(self):
        oid,primary=self.clear_help();originals=self.unmaterialize_outside_resource(oid,primary)
        dto,compiled=self.prepare(stored=True)
        self.assertEqual(compiled['removed_records'],[oid+'.1']);self.assertEqual(compiled['changed_records'],[])
        self.assertNotIn(oid+'.1',[row['name'] for row in dto['externals']]);self.assertEqual(dto['removed_ids'],[])
        self.advance(dto,compiled);self.assertNotIn(oid+'.1',self.coverage['entries'])
        self.assertEqual((Path(self.basis['baseline_directory'])/primary.relative_to(self.working)).read_bytes(),primary.read_bytes())
        self.verify_sparse_unchanged_files(originals)

    def test_removed_stream_requires_its_actual_current_source_payload(self):
        oid,_=self.clear_help();self.snapshots[oid]=snapshot(oid,metadata_context.context_objects(self.ctx)[oid],self.life.model.image[oid],{})
        with self.assertRaisesRegex(ValueError,'streams need matching current payloads'):self.prepare(stored=True)

    def test_saved_stream_deletion_intent_cannot_be_removed_from_the_review(self):
        self.clear_help()
        compiled=baseline.run(dict(mode='compile_partial',cache_directory=str(self.cache.directory),baseline_id=self.basis['baseline_id'],
            executable=self.life.request['executable'],output_directory=str(self.life.case.work/'tampered-clear')))
        path=Path(compiled['review_file']);review=json.loads(path.read_text(encoding='utf-8'));review.pop('resource_lifecycle')
        path.write_text(json.dumps(review),encoding='utf-8')
        request=dict(cache_directory=str(self.cache.directory),compilation_directory=str(path.parent),review_sha256=repository_cache.digest(path.read_bytes()),
            repository_id=self.state['repository_id'],repository='fixture',platform=self.state['platform'],repository_version=self.state['repository_version'],
            repository_version_after=self.state['repository_version'],context=self.ctx,snapshots=self.snapshots)
        with self.assertRaisesRegex(ValueError,'review differs from whole source/target'):partial_preparation.prepare(request)

    def agent_prepare(self,**params):
        import sys
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
        from crs_tools.agent import partial as agent_partial
        from crs_tools.changes import commit_artifacts
        from unittest import mock
        image=self.cache.load()[1];objects=metadata_context.context_objects(self.ctx)
        def read(request):
            encoded={oid:snapshot(oid,objects[oid],image[oid],{row['name']:image[row['name']] for row in request['streams'] if row['owner_id']==oid})
                     for oid in request['snapshot_ids']}
            return dict(repository_id=self.state['repository_id'],repository='fixture',platform=self.state['platform'],
                repository_version=self.state['repository_version'],repository_version_after=self.state['repository_version'],context=self.ctx,snapshots=encoded)
        reader=mock.Mock(side_effect=read);output=self.life.case.work/'agent-resource';output.mkdir()
        config=dict(cache_directory=str(self.cache.directory),platform=self.state['platform'],ibcmd=self.life.request['executable'],python=sys.executable,
                    url='tcp://127.0.0.1:1/fixture',repository='fixture')
        result=agent_partial.prepare(dict(directory=str(self.working),output_directory=str(output),**params),config,self.basis,reader)
        self.assertFalse(result['captured'] or result['committed'])
        return result,(reader.call_args.args[0] if reader.call_args else None),(commit_artifacts.artifact(output) if result['has_changes'] else None)

    def test_common_entry_requests_only_the_deleted_stream_payload_before_sealing(self):
        oid,_=self.clear_help();result,reads,artifact=self.agent_prepare()
        self.assertTrue(result['has_changes']);self.assertEqual(reads['streams'],[dict(name=oid+'.1',owner_id=oid)])
        self.assertNotIn(oid+'.1',[row['name'] for row in artifact['packet']['externals']])
        self.assertTrue(artifact['baseline_update']['refresh_representations'])

    def test_common_entry_does_not_request_a_nonexistent_source_stream_when_creating_help(self):
        oid,_=self.add_help();result,reads,artifact=self.agent_prepare()
        self.assertTrue(result['has_changes']);self.assertEqual(reads['streams'],[]);self.assertIn(oid,reads['snapshot_ids'])
        self.assertIn(oid+'.1',[row['name'] for row in artifact['packet']['externals'] if row['action']==1])

    def test_common_entry_reports_a_removed_attachment_once_as_delete(self):
        oid=self.resource.help_source(with_attachment=True);self.initialize(oid)
        attachment=next(self.working.rglob('attachment.bin'));name=attachment.relative_to(self.working).as_posix();attachment.unlink()
        result,_,_=self.agent_prepare()
        self.assertEqual([row for row in result['files'] if row['path']==name],[dict(path=name,action='delete')])

    def test_attachment_deletion_requests_its_stream_also_with_a_root_edit(self):
        from test_settings_storage import set_property

        oid = self.resource.help_source(with_attachment=True)
        self.initialize(oid)
        root = self.state['root_id']
        attachment = next(self.working.rglob('attachment.bin'))
        name = attachment.relative_to(self.working).as_posix()
        attachment.unlink()
        request = dict(cache_directory=str(self.cache.directory), baseline_id=self.basis['baseline_id'])
        single = baseline.run(dict(request, mode='plan_partial'))
        partial_workspace.materialize(dict(request, object_ids=[root]))
        set_property(self.working / 'Configuration.xml', 'Comment', 'another edit')
        mixed = baseline.run(dict(request, mode='plan_partial'))
        self.assertIn(oid, single['external_snapshot_ids'])
        self.assertIn(oid, mixed['external_snapshot_ids'])
        self.assertEqual(mixed['deleted_files'], [name])
        self.assertIn(oid+'.1', {r['name'] for r in mixed['routed_records']})
        dto, compiled = self.prepare(stored=True)
        self.assertEqual(set(compiled['changed_records']), {root, oid+'.1'})
        self.assertIn(name, Path(compiled['diff_file']).read_text('utf-8'))
        self.advance(dto, compiled)
        self.assertNotIn(name, self.coverage['files'])
        self.assertNotIn(name, self.coverage['entries'][oid+'.1']['outputs'])

    def test_new_empty_help_is_noop_without_compiler_or_source_rpc(self):
        from unittest import mock
        oid,primary=self.add_help();primary.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>')
        for path in primary.with_suffix('').rglob('*'):
            if path.is_file():path.unlink()
        with mock.patch.object(ibcmd_backend.Compiler,'execute',side_effect=AssertionError('No compiler for an empty absent resource')):
            for mode in ('plan_partial','compile_partial'):
                result=baseline.run(dict(mode=mode,cache_directory=str(self.cache.directory),baseline_id=self.basis['baseline_id'],
                    executable=self.life.request['executable'],output_directory=str(self.life.case.work/('noop-'+mode))))
                self.assertFalse(result['has_changes']);self.assertEqual(result['ignored_empty_files'],[primary.relative_to(self.working).as_posix()])
        self.assertNotIn(oid+'.1',self.cache.load_state()[0]['objects'][oid]['externals'])
        result,reads,artifact=self.agent_prepare()
        self.assertFalse(result['has_changes']);self.assertIsNone(reads);self.assertIsNone(artifact)
        self.assertEqual(result['ignored_empty_files'],[primary.relative_to(self.working).as_posix()])

    def test_empty_new_help_cannot_hide_supplied_page_data(self):
        _,primary=self.add_help();primary.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>')
        with self.assertRaisesRegex(ValueError,'Empty resource has supplied companion files'):self.agent_prepare()

    def test_ignored_empty_help_becoming_nonempty_during_compilation_is_not_lost(self):
        from unittest import mock
        oid,primary=self.add_help();page=next(primary.with_suffix('').rglob('*.html'));page.unlink()
        empty=b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>';primary.write_bytes(empty)
        path=self.working/self.coverage['objects'][oid]['definition']['path'];raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0].find(partial.Q+'Properties/'+partial.Q+'Comment').text='Metadata while help is empty'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        execute=ibcmd_backend.Compiler.execute
        def late(driver,*args):
            result=execute(driver,*args)
            if args[:2]==('cf','overlay'):
                primary.write_bytes(empty.replace(b'/>',b'><Page>ru</Page></Help>'))
                page.write_bytes(xml_compare.HELP_DOCTYPE+b'<html><body>Late help edit</body></html>')
            return result
        destination=self.life.case.work/'late-help'
        with mock.patch.object(ibcmd_backend.Compiler,'execute',late):
            with self.assertRaisesRegex(ValueError,'Partial source or working files changed'):
                baseline.run(dict(mode='compile_partial',cache_directory=str(self.cache.directory),baseline_id=self.basis['baseline_id'],
                    executable=self.life.request['executable'],output_directory=str(destination)))
        self.assertFalse(destination.exists());self.assertTrue(page.is_file())

    def test_new_empty_root_module_does_not_create_a_native_record(self):
        from unittest import mock
        oid=next(key for key,row in self.life.case.objects.items() if native.val(row[0][3])==native.ZERO);self.initialize(oid)
        path=self.working/'Ext/ExternalConnectionModule.bsl';path.parent.mkdir(exist_ok=True);path.write_bytes(b'\xef\xbb\xbf')
        with mock.patch.object(ibcmd_backend.Compiler,'execute',side_effect=AssertionError('No compiler for empty BSL')):
            result=baseline.run(dict(mode='compile_partial',cache_directory=str(self.cache.directory),baseline_id=self.basis['baseline_id'],
                executable=self.life.request['executable'],output_directory=str(self.life.case.work/'empty-module-noop')))
        self.assertFalse(result['has_changes']);self.assertEqual(result['ignored_empty_files'],['Ext/ExternalConnectionModule.bsl'])

    def test_empty_help_from_a_previous_clear_does_not_block_a_later_metadata_edit(self):
        oid,_=self.clear_help();dto,compiled=self.prepare(stored=True);self.advance(dto,compiled)
        path=self.working/self.coverage['objects'][oid]['definition']['path'];raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0].find(partial.Q+'Properties/'+partial.Q+'Comment').text='Metadata after help clear'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto,compiled=self.prepare(compiler='ibcmd-overlay')
        self.assertTrue(compiled['has_changes']);self.assertEqual(compiled['changed_records'],[oid])
        self.advance(dto,compiled)

    def test_cleared_help_can_be_created_again_from_the_promoted_empty_representation(self):
        oid,primary=self.clear_help();dto,compiled=self.prepare(stored=True);self.advance(dto,compiled)
        primary.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
        page=primary.with_suffix('')/'ru.html';page.write_bytes(xml_compare.HELP_DOCTYPE+b'<html><body>Restored</body></html>')
        dto,compiled=self.prepare(stored=True);self.assertEqual(compiled['added_records'],[oid+'.1']);self.advance(dto,compiled)

    def test_binary_template_clear_removes_the_stream_without_serializing_an_empty_native_blob(self):
        oid,source=self.resource.binary_template_source();name=source.relative_to(self.life.working).as_posix();self.initialize(oid)
        (self.working/name).write_bytes(b'');dto,compiled=self.prepare(stored=True)
        self.assertEqual(compiled['removed_records'],[oid+'.0']);self.assertNotIn(oid+'.0',[row['name'] for row in dto['externals']])
        self.advance(dto,compiled);self.assertEqual((Path(self.basis['baseline_directory'])/name).read_bytes(),b'')

    def test_new_configuration_module_uses_the_declared_feature_uuid_and_preserves_the_root_body(self):
        oid=next(key for key,row in self.life.case.objects.items() if native.val(row[0][3])==native.ZERO);self.initialize(oid)
        definition=self.coverage['objects'][oid]['definition'];path=Path(self.basis['baseline_directory'])/definition['path']
        records={oid:dict(id=oid,**definition,node=partial.metadata(path,oid))}
        key=next(key for key,row in object_resources.routes(records).items() if row['path']=='Ext/ExternalConnectionModule.bsl')
        self.assertNotIn(key,self.coverage['entries'])
        module=self.working/'Ext/ExternalConnectionModule.bsl';module.parent.mkdir(exist_ok=True)
        module.write_text('// Test fixture: new resource stream\n',encoding='utf-8')
        dto,compiled=self.prepare(stored=True);self.assertEqual(compiled['added_records'],[key]);self.assertEqual(compiled['preserved_body_ids'],[oid])
        self.assertIn(oid,compiled['compilation_context']['owner_ids']);self.assertEqual(compiled['compilation_context']['selected_ids'],[])
        self.advance(dto,compiled)

    def test_existing_root_module_can_be_cleared_without_deleting_its_native_key(self):
        self.test_new_configuration_module_uses_the_declared_feature_uuid_and_preserves_the_root_body()
        path=self.working/'Ext/ExternalConnectionModule.bsl';path.write_bytes(b'\xef\xbb\xbf')
        dto,compiled=self.prepare(compiler='ibcmd-bootstrap-stored-lifecycle')
        self.assertTrue(compiled['has_changes']);self.assertEqual(len(compiled['changed_records']),1)
        self.assertNotIn(self.oid,compiled['changed_records'])
        self.advance(dto,compiled)

    def remove_embedded_command(self,*,remove_files=False,replace=False):
        oid=next(key for key,row in self.life.case.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('Catalog'))
        self.initialize(oid);path=self.working/self.coverage['objects'][oid]['definition']['path']
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q=partial.Q
        children=tree[0].find(q+'ChildObjects');command=next(row for row in children if row.tag==q+'Command')
        key=command.get('uuid')+'.2';files=list(self.coverage['entries'][key]['outputs'])
        if replace:command.set('uuid',str(uuid.uuid4()))
        else:children.remove(command)
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        if remove_files:
            for name in files:(self.working/name).unlink()
        return oid,key,files

    def rename_embedded_command(self,*,keep_old=False,edit=False):
        oid=next(key for key,row in self.life.case.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('Catalog'))
        self.initialize(oid);path=self.working/self.coverage['objects'][oid]['definition']['path']
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q=partial.Q
        command=next(row for row in tree[0].find(q+'ChildObjects') if row.tag==q+'Command');key=command.get('uuid')+'.2'
        name=command.find(q+'Properties/'+q+'Name');old=name.text;name.text='CRSAPI_RenamedCommand'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        old_path=self.coverage['entries'][key]['outputs'][0];new_path=old_path.replace('/Commands/'+old+'/', '/Commands/'+name.text+'/')
        source=self.working/old_path;target=self.working/new_path;target.parent.mkdir(parents=True)
        target.write_bytes(source.read_bytes()+(b'\n' if edit else b''))
        if not keep_old:source.unlink()
        return oid,key,old_path,new_path

    def test_inline_command_rename_preserves_module_bytes_and_version_then_promotes_paths(self):
        oid,key,old,new=self.rename_embedded_command();dto,compiled=self.prepare(stored=True)
        self.assertEqual(compiled['added_records'],[]);self.assertEqual(compiled['removed_records'],[])
        self.assertEqual(compiled['changed_records'],[oid]);self.assertEqual(compiled['renamed_paths'],{old:new})
        self.assertEqual(next(row for row in dto['externals'] if row['name']==key)['action'],0)
        self.advance(dto,compiled);self.assertEqual(self.coverage['entries'][key]['outputs'],[new]);self.assertFalse((self.working/old).exists())

    def test_inline_command_rename_can_keep_a_clean_obsolete_source_copy(self):
        _,key,old,new=self.rename_embedded_command(keep_old=True);dto,compiled=self.prepare(stored=True)
        self.advance(dto,compiled);self.assertEqual(self.coverage['entries'][key]['outputs'],[new]);self.assertFalse((self.working/old).exists())

    def test_inline_command_rename_with_module_edit_resends_the_same_stream_key(self):
        _,key,_,_=self.rename_embedded_command(edit=True);dto,compiled=self.prepare(stored=True)
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[key]);self.advance(dto,compiled)

    def test_inline_rename_rejects_competing_edits_in_the_obsolete_module_copy(self):
        _,_,old,new=self.rename_embedded_command(keep_old=True);path=self.working/old
        (self.working/new).unlink()
        path.write_bytes(path.read_bytes()+b'\n')
        with self.assertRaisesRegex(ValueError,'relocated partial object has competing local edits'):self.prepare(stored=True)

    def test_inline_rename_uses_the_frozen_module_at_its_new_path(self):
        oid,key,old,new=self.rename_embedded_command(keep_old=True)
        (self.working/new).unlink()
        frozen=Path(self.basis['baseline_directory'])
        original=(frozen/old).read_bytes()
        _,source=self.cache.load_state()
        before,service=cf_records.record_fingerprints(source)
        plan=baseline.run(dict(mode='plan_partial',cache_directory=str(self.cache.directory),baseline_id=self.basis['baseline_id']))
        self.assertNotIn(oid,plan['external_snapshot_ids'])
        self.assertIn(dict(name=key,owner_id=oid,path=new,option='preserve-resource'),plan['routed_records'])
        dto,compiled=self.prepare(stored=True)
        self.assertEqual(compiled['changed_records'],[oid])
        self.assertEqual(compiled['renamed_paths'],{old:new})
        after,compiled_service=cf_records.record_fingerprints(compiled['compiled_cf'])
        self.assertEqual(after[key],before[key])
        self.assertEqual(repository_cache.versions(compiled_service['versions'])[key],repository_cache.versions(service['versions'])[key])
        result=self.advance(dto,compiled)
        self.assertEqual(self.coverage['entries'][key]['outputs'],[new])
        self.assertEqual((Path(result['baseline_directory'])/new).read_bytes(),original)
        self.assertFalse((self.working/old).exists() or (self.working/new).exists())

    def swap_inline_commands(self,*,edit=False,sparse=False):
        oid=next(key for key,row in self.life.case.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('Catalog'))
        self.initialize(oid);path=self.working/self.coverage['objects'][oid]['definition']['path']
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q=partial.Q
        commands=[row for row in tree[0].find(q+'ChildObjects') if row.tag==q+'Command'][:2]
        self.assertEqual(len(commands),2);names=[row.find(q+'Properties/'+q+'Name') for row in commands]
        keys=[row.get('uuid')+'.2' for row in commands];files=[self.coverage['entries'][key]['outputs'][0] for key in keys]
        contents=[(self.working/name).read_bytes() for name in files]
        names[0].text,names[1].text=names[1].text,names[0].text
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        for name,content in zip(files,reversed(contents)):
            if sparse:(self.working/name).unlink()
            else:(self.working/name).write_bytes(content)
        if edit:(self.working/files[1]).write_bytes(contents[0]+b'\n')
        dto,compiled=self.prepare(stored=True);self.assertEqual(compiled['changed_records'],sorted([oid,*([keys[0]] if edit else [])]))
        self.assertEqual(compiled['renamed_paths'],dict(zip(files,reversed(files))))
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[keys[0]] if edit else [])
        self.advance(dto,compiled)
        for key,name in zip(keys,reversed(files)):self.assertEqual(self.coverage['entries'][key]['outputs'],[name])
        if sparse:
            frozen=Path(self.basis['baseline_directory'])
            self.assertEqual([(frozen/name).read_bytes() for name in reversed(files)],contents)
            self.assertFalse(any((self.working/name).exists() for name in files))

    def test_two_inline_command_names_can_swap_without_changing_their_module_versions(self):
        self.swap_inline_commands()

    def test_two_inline_command_names_can_swap_with_both_modules_sparse(self):
        self.swap_inline_commands(sparse=True)

    def test_swapping_inline_command_names_with_one_edited_module_resends_only_its_uuid(self):
        self.swap_inline_commands(edit=True)

    def test_renamed_inline_command_can_release_its_old_name_for_a_new_uuid(self):
        import copy
        oid,key,old,_=self.rename_embedded_command(keep_old=True);path=self.working/self.coverage['objects'][oid]['definition']['path']
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q=partial.Q
        children=tree[0].find(q+'ChildObjects');command=copy.deepcopy(next(row for row in children if row.get('uuid')==key.split('.')[0]))
        fresh=str(uuid.uuid4());command.set('uuid',fresh);command.find(q+'Properties/'+q+'Name').text=old.split('/Commands/')[1].split('/')[0]
        children.append(command);path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto,compiled=self.prepare(stored=True);self.assertEqual(compiled['added_records'],[fresh+'.2']);self.assertEqual(compiled['removed_records'],[])
        self.assertEqual(next(row for row in dto['externals'] if row['name']==key)['action'],0)
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[fresh+'.2'])
        self.advance(dto,compiled);self.assertEqual(self.coverage['entries'][fresh+'.2']['outputs'],[old])

    def test_removed_inline_command_retires_its_stream_and_clean_obsolete_file(self):
        oid,key,files=self.remove_embedded_command();dto,compiled=self.prepare(stored=True)
        self.assertEqual(compiled['removed_records'],[key]);self.assertEqual(compiled['deleted_files'],files)
        self.assertEqual(compiled['resource_lifecycle']['removed_streams'][key]['reason'],'retired-feature')
        self.assertNotIn(key,[row['name'] for row in dto['externals']]);self.assertNotIn(key.split('.')[0],dto['verification'][0]['features'])
        self.advance(dto,compiled);self.assertNotIn(key,self.coverage['entries'])
        self.assertTrue(all(not (self.working/name).exists() for name in files))

    def test_removed_inline_command_allows_its_module_file_to_be_absent(self):
        _,key,_=self.remove_embedded_command(remove_files=True);dto,compiled=self.prepare(stored=True)
        self.assertEqual(compiled['removed_records'],[key]);self.advance(dto,compiled)

    def test_retired_command_does_not_discard_a_competing_local_module_edit(self):
        _,_,files=self.remove_embedded_command();path=self.working/files[0];path.write_bytes(path.read_bytes()+b'\n')
        with self.assertRaisesRegex(ValueError,'Retired feature has competing local file edits'):self.prepare(stored=True)

    def test_replacing_inline_uuid_under_the_same_name_replaces_streams_without_deleting_the_reused_file(self):
        _,key,files=self.remove_embedded_command(replace=True);dto,compiled=self.prepare(stored=True)
        self.assertEqual(compiled['removed_records'],[key]);self.assertEqual(len(compiled['added_records']),1)
        self.assertNotEqual(compiled['added_records'][0],key);self.assertEqual(compiled['deleted_files'],[])
        self.assert_replaced_module(compiled,Path(compiled['diff_file']).read_text(encoding='utf-8'),files[0],key)
        self.advance(dto,compiled);self.assertTrue(all((self.working/name).is_file() for name in files))
        self.assertNotIn(key,self.coverage['entries'])
        self.assertEqual(self.coverage['entries'][compiled['added_records'][0]]['outputs'],files)

    def assert_replaced_module(self,review,diff,name,old_key):
        self.assertEqual(review['replaced_paths'],[name])
        self.assertIn(name,review['changed_files'])
        self.assertIn('deleted file '+name+'\n',diff)
        self.assertIn('added file '+name+'\n',diff)
        self.assertNotIn('['+old_key+']',diff)

    def check_move_onto_retired_module(self,*,addressed,edited,sparse=False):
        oid=self.life.oid
        q=partial.Q
        if addressed:
            tree,_=xml_namespaces.parse((self.life.working/self.life.model.name).read_text(encoding='utf-8-sig'))
            keys={row.get('uuid')+'.2' for row in tree[0].find(q+'ChildObjects') if row.tag==q+'Command'}
            data=self.resource.source_resource(oid,keys).data
            work=self.life.working
        else:
            self.initialize(oid)
            data,work=self.coverage,self.working
        declaration=work/data['objects'][oid]['definition']['path']
        raw=declaration.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(q+'ChildObjects')
        first,second=[row for row in children if row.tag==q+'Command'][:2]
        kept,retired=(row.get('uuid')+'.2' for row in (first,second))
        previous,current=(data['entries'][key]['outputs'][0] for key in (kept,retired))
        target=(work/previous).read_bytes()+(b'\n' if edited else b'')
        children.remove(second)
        first.find(q+'Properties/'+q+'Name').text=second.findtext(q+'Properties/'+q+'Name')
        declaration.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        if sparse:(work/current).unlink()
        else:(work/current).write_bytes(target)
        (work/previous).unlink()
        if addressed:
            dto=self.life.prepare()
            review=dto['review']
            diff=review['diff']
        else:
            dto,review=self.prepare(stored=True)
            diff=Path(review['diff_file']).read_text(encoding='utf-8')
        self.assertEqual(dto['review']['file_moves'][current],dict(previous_path=previous,content_changed=edited))
        self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual({row['name']:row['action'] for row in dto['externals'] if row['name'] in (kept,retired)},
                         {kept:int(edited)})
        self.assertEqual(review['renamed_paths'][previous],current)
        self.assertIn('deleted file '+current+'\n',diff)
        self.assertIn('rename from '+previous+'\nrename to '+current+'\n',diff)
        self.assertNotIn('['+retired+']',diff)
        self.assertNotIn(current,review['deleted_files'])
        if not addressed:
            self.assertIn(retired,review['removed_records'])
            self.advance(dto,review)
            self.assertNotIn(retired,self.coverage['entries'])
            self.assertEqual(self.coverage['entries'][kept]['outputs'],[current])
            for directory in (work,Path(self.basis['baseline_directory'])):
                if sparse and directory==work:self.assertFalse((directory/current).exists())
                else:self.assertEqual((directory/current).read_bytes(),target)
                self.assertFalse((directory/previous).exists())

    def test_partial_move_onto_retired_module(self):
        self.check_move_onto_retired_module(addressed=False,edited=False)

    def test_sparse_move_onto_retired_module_uses_only_the_surviving_frozen_stream(self):
        self.check_move_onto_retired_module(addressed=False,edited=False,sparse=True)

    def test_partial_edit_while_moving_onto_retired_module(self):
        self.check_move_onto_retired_module(addressed=False,edited=True)

    def test_addressed_move_onto_retired_module(self):
        self.check_move_onto_retired_module(addressed=True,edited=False)

    def test_addressed_edit_while_moving_onto_retired_module(self):
        self.check_move_onto_retired_module(addressed=True,edited=True)

    def addressed_command(self,*,keep_file=False,replace=False):
        oid=self.life.oid;path=self.life.working/self.life.model.name
        tree,_=xml_namespaces.parse(path.read_text(encoding='utf-8-sig'));q=partial.Q
        key=next(row for row in tree[0].find(q+'ChildObjects') if row.tag==q+'Command').get('uuid')+'.2'
        self.resource.source_resource(oid,{key} if keep_file else set())
        path=self.life.working/self.resource.source_view.data['objects'][oid]['definition']['path']
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(q+'ChildObjects');command=next(row for row in children if row.tag==q+'Command' and row.get('uuid')==key.split('.')[0])
        if replace:command.set('uuid',str(uuid.uuid4()))
        else:children.remove(command)
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid]);self.assertFalse(dto['review']['complete_cf_required'])
        self.assertNotIn(key,[row['name'] for row in dto['externals']]);return dto,key

    def test_addressed_metadata_alone_retires_the_deleted_command_stream(self):
        self.addressed_command()

    def test_addressed_deleted_command_can_leave_its_clean_module_file(self):
        dto,_=self.addressed_command(keep_file=True)
        self.assertTrue(any(name.endswith('/Ext/CommandModule.bsl') for name in dto['review']['deleted_files']))

    def test_addressed_inline_uuid_replacement_reuses_the_whole_module_file(self):
        dto,key=self.addressed_command(keep_file=True,replace=True)
        new=[row['name'] for row in dto['externals'] if row['action']==1]
        self.assertEqual(len(new),1);self.assertNotEqual(new[0],key);self.assertEqual(dto['review']['deleted_files'],[])
        module=self.resource.source_view.data['entries'][key]['outputs'][0]
        self.assert_replaced_module(dto['review'],dto['review']['diff'],module,key)

    def addressed_rename(self,*,with_module=False,edit=False):
        oid=self.life.oid;path=self.life.working/self.life.model.name;q=partial.Q
        tree,_=xml_namespaces.parse(path.read_text(encoding='utf-8-sig'))
        command=next(row for row in tree[0].find(q+'ChildObjects') if row.tag==q+'Command');key=command.get('uuid')+'.2'
        view=self.resource.source_resource(oid,{key} if with_module else set())
        path=self.life.working/view.data['objects'][oid]['definition']['path'];raw=path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        command=next(row for row in tree[0].find(q+'ChildObjects') if row.tag==q+'Command' and row.get('uuid')==key.split('.')[0])
        name=command.find(q+'Properties/'+q+'Name');old=name.text;name.text='CRSAPI_RenamedCommand'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        if with_module:
            source=next(self.life.working.rglob('CommandModule.bsl'))
            target=self.life.working/source.relative_to(self.life.working).as_posix().replace('/Commands/'+old+'/', '/Commands/'+name.text+'/')
            target.parent.mkdir(parents=True);target.write_bytes(source.read_bytes()+(b'\n' if edit else b''));source.unlink()
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid]);self.assertFalse(dto['review']['complete_cf_required'])
        self.assertEqual(dto['new_ids'],[]);self.assertEqual(dto['removed_ids'],[])
        self.assertEqual(next(row for row in dto['externals'] if row['name']==key)['action'],1 if edit else 0)
        return dto

    def test_addressed_inline_rename_preserves_unmentioned_module(self):
        self.addressed_rename()

    def test_addressed_inline_rename_preserves_moved_whole_module(self):
        self.addressed_rename(with_module=True)

    def test_addressed_inline_rename_and_module_edit_updates_the_same_stream(self):
        self.addressed_rename(with_module=True,edit=True)

    def advance(self,dto,compiled,*,incoming=False):
        from types import SimpleNamespace
        import test_partial_form_modules as form_fixtures
        if compiled['kind']=='partial-structure-compilation':
            import test_partial_structure_preparation as stored_fixtures
            helper=stored_fixtures.PartialStoredPreparationTests();helper.fixture=SimpleNamespace()
        else:helper=form_fixtures.OptionalPartialFormModuleTests()
        helper.oid=self.oid
        helper.case=SimpleNamespace(cache=self.cache,work=self.life.case.work,basis=self.basis,working=self.working,
            compiler=self.life.request['executable'],data=dict(context=self.ctx,snapshots=self.snapshots,
                repository_id=self.state['repository_id'],repository_version=self.state['repository_version'],platform=self.state['platform']))
        result=helper.advance(dto,compiled) if compiled['kind']=='partial-structure-compilation' else helper.advance(dto,compiled,incoming=incoming)
        self.basis=helper.case.basis
        self.coverage=helper.case.coverage;self.ctx=helper.case.data['context'];self.snapshots=helper.case.data['snapshots']
        self.state=self.cache.load_state()[0]
        plan=baseline.run(dict(mode='plan_partial',cache_directory=str(self.cache.directory),baseline_id=result['baseline_id']))
        self.assertFalse(plan['has_changes']);return result

    def clone_catalog(self):
        from types import SimpleNamespace
        import test_partial_structure_compilation as stored_fixtures
        root=self.state['root_id'];partial_workspace.materialize(dict(cache_directory=str(self.cache.directory),baseline_id=self.basis['baseline_id'],object_ids=[root]))
        helper=stored_fixtures.PartialStoredCompilationTests();helper.root=self.working/'Configuration.xml'
        helper.case=SimpleNamespace(coverage=self.coverage,basis=self.basis,working=self.working)
        return helper.clone('Catalog','CompoundResourceCatalog')[0]

    def test_attachment_addition_can_accompany_creation_of_a_stored_object(self):
        oid=self.resource.help_source();self.initialize(oid)
        primary=next(self.working.rglob('Help.xml'));attachment=primary.with_suffix('')/'_files/new.bin'
        attachment.parent.mkdir(parents=True);attachment.write_bytes(b'\x00\xffnew attachment');new=self.clone_catalog()
        dto,compiled=self.prepare(stored=True);self.assertIn(new,dto['new_ids']);self.advance(dto,compiled)
        self.assertIn(attachment.relative_to(self.working).as_posix(),self.coverage['files'])

    def test_attachment_removal_can_accompany_creation_of_a_stored_object(self):
        oid=self.resource.help_source(with_attachment=True);self.initialize(oid)
        originals=self.unmaterialize_outside_resource(oid,next(self.working.rglob('Help.xml')))
        attachment=next(self.working.rglob('attachment.bin'));name=attachment.relative_to(self.working).as_posix();attachment.unlink();self.clone_catalog()
        dto,compiled=self.prepare(stored=True);self.assertEqual(compiled['deleted_files'],[name]);self.advance(dto,compiled)
        self.assertNotIn(name,self.coverage['files'])
        self.verify_sparse_unchanged_files(originals)

    def rename_help_owner(self,*,with_attachment=False):
        from types import SimpleNamespace
        import test_partial_rename
        oid=self.resource.help_source(with_attachment=with_attachment);self.initialize(oid)
        helper=test_partial_rename.PartialRenameTests()
        helper.case=SimpleNamespace(cache=self.cache,basis=self.basis,coverage=self.coverage,working=self.working)
        helper.rename(oid,'CRSAPI_RenamedHelpOwner')
        return oid,self.working/'CommonForms/CRSAPI_RenamedHelpOwner/Ext/Help.xml'

    def test_renamed_owner_can_add_a_help_attachment_and_promote_the_new_paths(self):
        oid,primary=self.rename_help_owner();attachment=primary.with_suffix('')/'_files/new.bin'
        attachment.parent.mkdir(parents=True);attachment.write_bytes(b'\x00\xffnew attachment')
        dto,compiled=self.prepare(stored=True)
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.1'])
        self.advance(dto,compiled);self.assertIn(attachment.relative_to(self.working).as_posix(),self.coverage['entries'][oid+'.1']['outputs'])

    def test_renamed_owner_can_remove_a_help_attachment_and_promote_the_remaining_page(self):
        oid,primary=self.rename_help_owner(with_attachment=True);attachment=primary.with_suffix('')/'_files/attachment.bin';attachment.unlink()
        dto,compiled=self.prepare(stored=True)
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.1'])
        self.assertTrue(set(compiled['deleted_files'])<=self.coverage['files'].keys())
        self.assertIn('attachment.bin',Path(compiled['diff_file']).read_text(encoding='utf-8'))
        self.advance(dto,compiled);self.assertFalse(any(name.endswith('attachment.bin') for name in self.coverage['entries'][oid+'.1']['outputs']))
        self.assertTrue(primary.with_suffix('').joinpath('ru.html').is_file())

    def test_renamed_owner_can_clear_the_whole_help_stream(self):
        oid,primary=self.rename_help_owner(with_attachment=True)
        primary.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>')
        for path in primary.with_suffix('').rglob('*'):
            if path.is_file():path.unlink()
        dto,compiled=self.prepare(stored=True);self.assertIn(oid+'.1',compiled['removed_records'])
        self.assertNotIn(oid+'.1',[row['name'] for row in dto['externals']])
        self.assertTrue(set(compiled['deleted_files'])<=self.coverage['files'].keys())
        self.assertIn('attachment.bin',Path(compiled['diff_file']).read_text(encoding='utf-8'))
        self.advance(dto,compiled);self.assertTrue(primary.is_file());self.assertNotIn(oid+'.1',self.coverage['entries'])

    def omit_renamed_resource(self, oid, key, target):
        source = self.coverage['objects'][oid]['definition']['path']
        origin = Path(source).with_suffix('')
        paths = {old:target / Path(old).relative_to(origin) for old in self.coverage['entries'][key]['outputs']}
        for path in paths.values():
            self.assertIn(self.working.resolve(), path.resolve().parents)
            path.unlink()
        return {old:path.relative_to(self.working).as_posix() for old,path in paths.items()}

    def test_renamed_owner_preserves_fully_omitted_help(self):
        self.verify_sparse_renamed_help(edit=False)

    def test_renamed_owner_accepts_only_an_edited_existing_attachment(self):
        self.verify_sparse_renamed_help(edit=True)

    def verify_sparse_renamed_help(self, *, edit):
        from functools import partial as bind
        from unittest.mock import patch
        from crs_tools.changes import packet_builder

        oid, primary = self.rename_help_owner(with_attachment=True)
        key = oid+'.1'
        attachment = primary.with_suffix('')/'_files/attachment.bin'
        submitted = {}
        if edit:
            attachment.write_bytes(b'\x00\xffchanged existing attachment')
            submitted[attachment.relative_to(self.working).as_posix()] = attachment.read_bytes()
        # Match the generated IDs only. Content, CRC and source versions remain real.
        version_for = bind(packet_builder.content_version, identifier=uuid.uuid4())
        stream_version = packet_builder.external_version()
        def plan():
            return baseline.run(dict(mode='plan_partial', cache_directory=str(self.cache.directory),
                                     baseline_id=self.basis['baseline_id']))

        def prepare():
            with patch.object(packet_builder, 'content_version', version_for), patch.object(
                    packet_builder, 'external_version', return_value=stream_version):
                return self.prepare(stored=True)

        control = plan()
        full, expanded = prepare()
        moves = self.omit_renamed_resource(oid, key, primary.parent.parent)
        self.assertEqual(len(moves), 3)
        frozen = Path(self.basis['baseline_directory'])
        expected = {new:(frozen/old).read_bytes() for old,new in moves.items()}
        for name, raw in submitted.items():
            (self.working/name).write_bytes(raw)
            expected[name] = raw
        version = self.coverage['entries'][key]['version']
        sparse = plan()
        for field in ('object_ids', 'external_snapshot_ids', 'routed_records', 'new_ids', 'removed_ids'):
            self.assertEqual(sparse[field], control[field], field)
        dto, compiled = prepare()
        self.assertEqual(set(compiled['inherited_relocation_files']), expected.keys()-submitted.keys())
        self.assertEqual(set(compiled['changed_records']), {oid,key} if edit else {oid})
        self.assertEqual(dto['requested'], full['requested'])
        self.assertEqual(dto['changed_ids'], full['changed_ids'])
        self.assertEqual(dto['externals'], full['externals'])
        self.assertEqual(dto['data'], full['data'])
        self.assertEqual(cf_records.read_records(compiled['compiled_cf'], {oid,key}),
                         cf_records.read_records(expanded['compiled_cf'], {oid,key}))
        result = self.advance(dto, compiled)
        self.assertEqual(self.coverage['entries'][key]['version'] != version, edit)
        self.assertEqual(set(self.coverage['entries'][key]['outputs']), expected.keys())
        for name, raw in expected.items():
            self.assertEqual((Path(result['baseline_directory'])/name).read_bytes(), raw)
            self.assertEqual((self.working/name).exists(), name in submitted)

    def test_renamed_resource_cannot_add_unknown_file_alongside_known_edit_without_primary(self):
        _, primary = self.rename_help_owner(with_attachment=True)
        primary.unlink()
        files = primary.with_suffix('')/'_files'
        (files/'attachment.bin').write_bytes(b'changed existing')
        (files/'new.bin').write_bytes(b'unregistered file')
        with self.assertRaisesRegex(ValueError, 'New companion requires its whole primary'):
            self.prepare(stored=True)

    def test_renamed_resource_rejects_modified_frozen_companion(self):
        oid, primary = self.rename_help_owner(with_attachment=True)
        moves = self.omit_renamed_resource(oid, oid+'.1', primary.parent.parent)
        attachment = Path(self.basis['baseline_directory'])/next(p for p in moves if p.endswith('attachment.bin'))
        raw = attachment.read_bytes()
        attachment.write_bytes(bytes([raw[0]^1])+raw[1:])
        with self.assertRaisesRegex(ValueError, 'Frozen source file was modified'):
            self.prepare(stored=True)

    def test_renamed_help_cannot_omit_companions_without_its_whole_primary(self):
        _,primary=self.rename_help_owner(with_attachment=True);primary.unlink()
        primary.with_suffix('').joinpath('_files/attachment.bin').unlink()
        with self.assertRaisesRegex(ValueError,'Materialize every selected owner file'):self.prepare(stored=True)

    def addressed_renamed_help(self,*,remove=False,clear=False):
        oid=self.resource.help_source(with_attachment=remove or clear,kind='Catalog')
        root=next(key for key,row in self.life.case.objects.items() if native.val(row[0][3])==native.ZERO)
        view=self.resource.source_resource(root,set());root_xml=(view.frozen/'Configuration.xml').read_bytes()
        view=self.resource.source_resource(oid,{oid+'.1'});name=view.data['objects'][oid]['definition']['path']
        old=self.life.working/name;raw=old.read_text(encoding='utf-8-sig');q=partial.Q
        tree,scopes=xml_namespaces.parse(raw);prop=tree[0].find(q+'Properties/'+q+'Name');before=prop.text;prop.text='CRSAPI_RenamedHelpOwner'
        target=old.with_name(prop.text+'.xml');target.write_text(xml_namespaces.render(tree,raw,scopes).replace(before,prop.text),encoding='utf-8')
        source=old.with_suffix('');destination=target.with_suffix('')
        self.assertIn(self.life.working.resolve(),destination.resolve().parents);source.rename(destination);old.unlink()
        (self.life.working/'Configuration.xml').write_bytes(root_xml.replace(('>'+before+'<').encode(),('>'+prop.text+'<').encode()))
        primary=destination/'Ext/Help.xml';attachment=primary.with_suffix('')/'_files'/('attachment.bin' if remove else 'new.bin')
        if clear:
            primary.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>')
            for path in primary.with_suffix('').rglob('*'):
                if path.is_file():path.unlink()
        elif remove:attachment.unlink()
        else:attachment.parent.mkdir(parents=True);attachment.write_bytes(b'\x00\xffnew attachment')
        dto=self.life.prepare();self.assertFalse(dto['review']['complete_cf_required']);self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertIn(oid,dto['changed_ids']);self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[] if clear else [oid+'.1'])
        if clear:self.assertNotIn(oid+'.1',[row['name'] for row in dto['externals']])
        return dto

    def test_addressed_renamed_owner_can_add_a_help_attachment_without_a_source_cf(self):
        self.addressed_renamed_help()

    def test_addressed_renamed_owner_can_remove_a_help_attachment_without_a_source_cf(self):
        self.addressed_renamed_help(remove=True)

    def test_addressed_renamed_owner_can_clear_help_without_a_source_cf(self):
        self.addressed_renamed_help(clear=True)

    def test_picture_filename_normalization_is_reported_instead_of_silently_losing_the_submitted_name(self):
        oid,source=self.resource.picture_source();old=source.relative_to(self.life.working).as_posix();self.initialize(oid)
        path=self.working/old;new=path.with_name('Renamed.png');path.rename(new)
        primary=next(self.working.rglob('Picture.xml'));primary.write_text(primary.read_text(encoding='utf-8-sig').replace(path.name,new.name),encoding='utf-8')
        pointer=(self.cache.directory/'baseline.json').read_bytes()
        with self.assertRaisesRegex(ValueError,'file inventory.*Renamed.png.*Picture.png'):self.prepare()
        self.assertEqual((self.cache.directory/'baseline.json').read_bytes(),pointer)

    def test_whole_help_can_add_a_page(self):
        oid=self.resource.help_source();self.initialize(oid)
        primary=next(self.working.rglob('Help.xml'));page=primary.with_suffix('')/'en.html'
        page.write_bytes(b'<html><body>New page</body></html>')
        raw=primary.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        from xml.etree import ElementTree as E
        E.SubElement(tree,'{http://v8.1c.ru/8.3/xcf/extrnprops}Page').text='en'
        primary.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto,compiled=self.prepare();self.assertIn(page.relative_to(self.working).as_posix(),compiled['changed_files'])

    def test_help_adds_a_binary_attachment_and_promotes_the_new_file(self):
        oid=self.resource.help_source();self.initialize(oid)
        primary=next(self.working.rglob('Help.xml'));attachment=primary.with_suffix('')/'_files/new.bin'
        originals=self.unmaterialize_outside_resource(oid,primary)
        attachment.parent.mkdir(parents=True);attachment.write_bytes(b'\x00\xffnew attachment')
        dto,compiled=self.prepare();name=attachment.relative_to(self.working).as_posix()
        self.assertIn(name,compiled['changed_files']);result=self.advance(dto,compiled)
        self.assertEqual((Path(result['baseline_directory'])/name).read_bytes(),attachment.read_bytes())
        self.verify_sparse_unchanged_files(originals)

    def test_multiple_new_attachments_have_stable_ownership_and_share_one_native_record(self):
        oid=self.resource.help_source();self.initialize(oid)
        primary=next(self.working.rglob('Help.xml'));folder=primary.with_suffix('')/'_files';folder.mkdir()
        for name in ('z.bin','a.bin'):(folder/name).write_bytes(b'\x00'+name.encode())
        dto,compiled=self.prepare();self.assertEqual(compiled['changed_records'],[oid+'.1'])
        result=self.advance(dto,compiled)
        added=[name for name in self.coverage['entries'][oid+'.1']['outputs'] if name.endswith(('/z.bin','/a.bin'))]
        self.assertEqual(added,sorted(added));self.assertTrue((Path(result['baseline_directory'])/added[0]).is_file())

    def test_help_whole_primary_can_remove_one_attachment_without_erasing_the_page(self):
        oid=self.resource.help_source(with_attachment=True);self.initialize(oid)
        originals=self.unmaterialize_outside_resource(oid,next(self.working.rglob('Help.xml')))
        attachment=next(self.working.rglob('attachment.bin'));name=attachment.relative_to(self.working).as_posix();attachment.unlink()
        dto,compiled=self.prepare();self.assertEqual(compiled['deleted_files'],[name])
        self.advance(dto,compiled);self.assertNotIn(name,self.coverage['files']);self.assertTrue(list(self.working.rglob('*.html')))
        self.verify_sparse_unchanged_files(originals)

    def test_help_removing_a_companion_is_also_checked_during_incoming_refresh(self):
        oid=self.resource.help_source(with_attachment=True);self.initialize(oid)
        attachment=next(self.working.rglob('attachment.bin'));name=attachment.relative_to(self.working).as_posix();attachment.unlink()
        dto,compiled=self.prepare();self.advance(dto,compiled,incoming=True);self.assertNotIn(name,self.coverage['files'])

    def test_companion_addition_without_its_whole_primary_is_rejected(self):
        oid=self.resource.help_source();self.initialize(oid)
        primary=next(self.working.rglob('Help.xml'));attachment=primary.with_suffix('')/'_files/new.bin'
        self.unmaterialize_outside_resource(oid,primary)
        attachment.parent.mkdir(parents=True);attachment.write_bytes(b'new attachment');primary.unlink()
        page=next(self.working.rglob('*.html'))
        page.write_bytes(page.read_bytes().replace(b'</body>',b'<p>Also changed the known page</p></body>'))
        with self.assertRaisesRegex(ValueError,'New partial files require explicit creation support'):self.prepare()

    def test_known_attachment_builds_the_frozen_help_bundle_in_both_paths(self):
        oid=self.resource.help_source(with_attachment=True);self.initialize(oid)
        attachment=next(self.working.rglob('attachment.bin'))
        name=attachment.relative_to(self.working).as_posix()
        frozen=Path(self.basis['baseline_directory'])
        originals={path:(frozen/path).read_bytes() for path,row in self.coverage['files'].items()
                   if row['owner_ids']==[oid] and path!=name}
        self.assertTrue(any(path.endswith('/Help.xml') for path in originals))
        self.assertTrue(any(path.endswith('.html') for path in originals))
        for path in originals:
            (self.working/path).unlink()
        for stored in (False,True):
            with self.subTest(stored=stored):
                payload=b'\x00\xffsecond edit' if stored else b'\x00\xfffirst edit'
                attachment.write_bytes(payload)
                if stored:
                    created=self.clone_catalog()
                plan=baseline.run(dict(mode='plan_partial',cache_directory=str(self.cache.directory),baseline_id=self.basis['baseline_id']))
                self.assertIn(oid,plan['external_snapshot_ids'])
                dto,compiled=self.prepare(stored=stored)
                self.assertEqual(dto['new_ids'],[created] if stored else [])
                self.assertIn(name,compiled['changed_files'])
                self.assertFalse(set(originals)&set(compiled['changed_files']))
                self.assertTrue(oid+'.1' in compiled['changed_records'] and oid not in compiled['changed_records'])
                self.assertEqual([row['name'] for row in dto['externals'] if row['object_id']==oid and row['action']==1],[oid+'.1'])
                result=self.advance(dto,compiled)
                self.assertEqual((Path(result['baseline_directory'])/name).read_bytes(),payload)
                self.verify_sparse_unchanged_files(originals)

    def test_known_help_page_and_metadata_edit_preserve_absent_files(self):
        oid=self.resource.help_source(with_attachment=True);self.initialize(oid)
        page=next(self.working.rglob('*.html'));page_name=page.relative_to(self.working).as_posix()
        declaration=self.working/self.coverage['objects'][oid]['definition']['path']
        metadata_name=declaration.relative_to(self.working).as_posix()
        frozen=Path(self.basis['baseline_directory'])
        originals={path:(frozen/path).read_bytes() for path,row in self.coverage['files'].items()
                   if row['owner_ids']==[oid] and path not in (page_name,metadata_name)}
        for path in originals:
            (self.working/path).unlink()
        page.write_bytes(page.read_bytes().replace(b'</body>',b'<p>Partial edit</p></body>'))
        text=declaration.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        tree[0].find(partial.Q+'Properties/'+partial.Q+'Comment').text='Edited with a help page'
        declaration.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        dto,compiled=self.prepare()
        self.assertEqual(set(compiled['changed_records']),{oid,oid+'.1'})
        self.assertEqual(set(compiled['changed_files']),{page_name,metadata_name})
        self.advance(dto,compiled);self.verify_sparse_unchanged_files(originals)

    def test_sparse_attachment_rejects_an_unverified_primary_file(self):
        oid=self.resource.help_source(with_attachment=True);self.initialize(oid)
        primary=next(self.working.rglob('Help.xml'))
        name=primary.relative_to(self.working)
        primary.unlink()
        next(self.working.rglob('attachment.bin')).write_bytes(b'changed attachment')
        frozen=Path(self.basis['baseline_directory'])/name
        raw=frozen.read_bytes()
        changed=raw.replace(b'<Page>ru</Page>',b'<Page>en</Page>')
        self.assertNotEqual(changed,raw)
        frozen.write_bytes(changed)
        with self.assertRaisesRegex(ValueError,'Frozen source file was modified'):self.prepare()

    def test_unknown_new_file_under_a_materialized_owner_is_rejected(self):
        oid=self.resource.help_source();self.initialize(oid)
        (self.working/'CommonForms/unowned.bin').write_bytes(b'unknown')
        with self.assertRaisesRegex(ValueError,'New partial files require explicit creation support'):self.prepare()

    def test_deleted_companion_still_requires_an_unmodified_frozen_source(self):
        oid=self.resource.help_source(with_attachment=True);self.initialize(oid)
        attachment=next(self.working.rglob('attachment.bin'));name=attachment.relative_to(self.working).as_posix();attachment.unlink()
        (Path(self.basis['baseline_directory'])/name).write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError,'unsafe frozen partial file'):self.prepare()

    def test_reverse_export_rejects_a_compiler_that_loses_a_new_attachment(self):
        from unittest import mock
        oid=self.resource.help_source();self.initialize(oid)
        primary=next(self.working.rglob('Help.xml'));attachment=primary.with_suffix('')/'_files/new.bin'
        attachment.parent.mkdir(parents=True);attachment.write_bytes(b'\x00\xffnew attachment')
        execute=ibcmd_backend.Compiler.execute
        def lost(driver,*args):
            result=execute(driver,*args)
            if args[:2]==('cf','bootstrap'):
                output=Path(args[3]);replacement=output.with_suffix('.lost.cf')
                old=cf_records.read_records(self.cache.load_state()[1],{oid+'.1'})
                cf_records.replace_records(output,replacement,old);output.unlink();replacement.rename(output)
            return result
        with mock.patch.object(ibcmd_backend.Compiler,'execute',lost):
            with self.assertRaisesRegex(ValueError,'file inventory.*new.bin'):self.prepare()

    def test_picture_binary_uses_whole_file_bootstrap_and_binary_diff(self):
        oid,source=self.resource.picture_source();name=source.relative_to(self.life.working).as_posix();self.initialize(oid)
        frozen=Path(self.basis['baseline_directory'])
        originals={path:(frozen/path).read_bytes() for path,row in self.coverage['files'].items()
                   if row['owner_ids']==[oid] and path!=name}
        for path in originals:
            (self.working/path).unlink()
        (self.working/name).write_bytes(self.resource.png((0,255,0)));dto,compiled=self.prepare()
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])
        self.assertIn('Binary file '+name,Path(compiled['diff_file']).read_text(encoding='utf-8'))
        self.advance(dto,compiled);self.verify_sparse_unchanged_files(originals)

    def test_existing_basis_recovers_companion_ownership_without_rewriting_its_frozen_map(self):
        oid,source=self.resource.picture_source();name=source.relative_to(self.life.working).as_posix();self.initialize(oid,legacy=True)
        path=Path(self.basis['coverage_file']);before=path.read_bytes()
        self.assertEqual(json.loads(before)['files'][name]['owner_ids'],[])
        self.assertEqual(self.coverage['files'][name]['owner_ids'],[oid])
        self.assertTrue((self.working/name).is_file());self.assertEqual(path.read_bytes(),before)

    def test_help_page_and_binary_attachment_share_one_bootstrap_record(self):
        oid=self.resource.help_source(with_attachment=True);self.initialize(oid)
        page=next(self.working.rglob('*.html'));page.write_bytes(page.read_bytes().replace(b'</body>',b'<p>Partial resource edit</p></body>'))
        attachment=next(self.working.rglob('attachment.bin'));attachment.write_bytes(b'\x00\xffnew attachment')
        dto,compiled=self.prepare();self.assertEqual(len(compiled['changed_records']),1)
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.1'])

    def test_binary_template_uses_the_same_resource_route(self):
        oid,source=self.resource.binary_template_source();name=source.relative_to(self.life.working).as_posix();self.initialize(oid)
        (self.working/name).write_bytes(b'\x00\xffpartial template payload')
        dto,compiled=self.prepare();self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])

    def test_binary_template_can_be_filled_after_its_stream_was_cleared(self):
        oid,source=self.resource.binary_template_source();name=source.relative_to(self.life.working).as_posix();self.initialize(oid)
        (self.working/name).write_bytes(b'');dto,compiled=self.prepare(stored=True);self.advance(dto,compiled)
        self.assertNotIn(oid+'.0',self.coverage['entries']);(self.working/name).write_bytes(b'new binary payload')
        dto,compiled=self.prepare(stored=True);self.assertEqual(compiled['added_records'],[oid+'.0']);self.advance(dto,compiled)
        self.assertEqual((self.working/name).read_bytes(),b'new binary payload')

    def test_binary_template_without_declaration_can_be_cleared_and_refilled(self):
        from test_partial_structure_preparation import PartialStoredPreparationTests, packet_objects

        oid,source=self.resource.binary_template_source()
        name=source.relative_to(self.life.working).as_posix()
        root,_,_=repository_cache.inventory(self.life.case.fixture['context'])
        body=self.life.model.image[oid]
        key=oid+'.0'
        with PartialStoredPreparationTests.hide_from_export(self,{oid,root}):
            self.initialize(oid)
            self.assertIsNone(self.coverage['objects'][oid]['definition'])
            (self.working/name).write_bytes(b'')
            dto,compiled=self.prepare(stored=True)
            self.assertEqual(compiled['removed_records'],[key])
            self.assertEqual(dto['changed_ids'],[oid])
            self.assertEqual(packet_objects(dto)[oid][1],body)
            self.assertFalse(any(row['name']==key for row in dto['externals']))
            self.advance(dto,compiled)
            self.assertNotIn(key,self.coverage['entries'])
            self.assertEqual((Path(self.basis['baseline_directory'])/name).read_bytes(),b'')
            no_op=baseline.run(dict(mode='plan_partial',cache_directory=str(self.cache.directory),
                baseline_id=self.basis['baseline_id'],executable=self.life.request['executable']))
            self.assertFalse(no_op['has_changes'])

            # A fresh export of the cleared template omits even the empty file.
            self.basis=baseline.run(dict(mode='initialize',allow_partial=True,cache_directory=str(self.cache.directory),
                generation=self.state['generation'],working_directory=str(self.life.case.work/'cleared-template-fresh'),
                executable=self.life.request['executable']))
            self.working=Path(self.basis['working_directory'])
            self.coverage=partial.verify(Path(self.basis['manifest_file']).parent,self.basis)
            self.assertNotIn(name,self.coverage['files'])
            (self.working/name).parent.mkdir(parents=True,exist_ok=True)
            (self.working/name).write_bytes(b'')
            no_op=baseline.run(dict(mode='plan_partial',cache_directory=str(self.cache.directory),
                baseline_id=self.basis['baseline_id'],executable=self.life.request['executable']))
            self.assertFalse(no_op['has_changes'])

            refill=b'\x00\xffopaque binary refill'
            (self.working/name).write_bytes(refill)
            dto,compiled=self.prepare(stored=True)
            self.assertEqual(compiled['added_records'],[key])
            self.assertEqual(dto['changed_ids'],[oid])
            self.assertEqual(packet_objects(dto)[oid][1],body)
            self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[key])
            self.advance(dto,compiled)
            self.assertEqual((Path(self.basis['baseline_directory'])/name).read_bytes(),refill)

    def change_template_type(self,oid,new_type,new_contents,*,definition=None):
        path=self.working/(definition or self.coverage['objects'][oid]['definition']['path']);raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0].find(partial.Q+'Properties/'+partial.Q+'TemplateType').text=new_type
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        previous=next(self.working.rglob('Template.txt' if new_type=='BinaryData' else 'Template.bin'))
        target=previous.with_suffix('.bin' if new_type=='BinaryData' else '.txt');previous.unlink();target.write_bytes(new_contents)
        return previous.relative_to(self.working).as_posix(),target.relative_to(self.working).as_posix()

    def test_text_template_can_change_to_binary_with_the_same_stream_key(self):
        oid,_=self.text_template_source();self.initialize(oid);old,new=self.change_template_type(oid,'BinaryData',b'new binary payload')
        dto,compiled=self.prepare(stored=True);self.assertEqual(compiled['added_records'],[]);self.assertEqual(compiled['removed_records'],[])
        self.assertEqual(compiled['deleted_files'],[old]);self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])
        self.advance(dto,compiled);self.assertIn(new,self.coverage['entries'][oid+'.0']['outputs'])

    def test_template_representation_change_can_leave_a_clean_obsolete_file(self):
        oid,source=self.text_template_source();contents=source.read_bytes();self.initialize(oid);old,_=self.change_template_type(oid,'BinaryData',b'new binary payload')
        (self.working/old).write_bytes(contents);dto,compiled=self.prepare(stored=True);self.advance(dto,compiled)
        self.assertFalse((self.working/old).exists())

    def test_template_representation_change_rejects_competing_edits_to_the_old_file(self):
        oid,_=self.text_template_source();self.initialize(oid);old,_=self.change_template_type(oid,'BinaryData',b'new binary payload')
        (self.working/old).write_bytes(b'competing old text')
        with self.assertRaisesRegex(ValueError,'Obsolete resource representation has competing local edits'):self.prepare(stored=True)

    def rename_template(self, oid, name):
        from types import SimpleNamespace
        import test_partial_rename

        self.initialize(oid)
        helper = test_partial_rename.PartialRenameTests()
        helper.case = SimpleNamespace(cache=self.cache,basis=self.basis,coverage=self.coverage,working=self.working)
        return helper.rename(oid, name)[1]

    def test_renamed_html_template_with_only_an_edited_page(self):
        oid, _ = self.resource.html_template_source(with_attachment=True)
        declaration = self.rename_template(oid, 'RenamedHtmlTemplate')
        key = oid+'.0'
        moves = self.omit_renamed_resource(oid, key, declaration.with_suffix(''))
        page = next(name for name in moves.values() if name.endswith('/index.html'))
        raw = b'<html><body>Edited relocated page</body></html>'
        (self.working/page).write_bytes(raw)
        dto, compiled = self.prepare(stored=True)
        self.assertEqual(set(compiled['inherited_relocation_files']), set(moves.values())-{page})
        self.assertEqual(set(compiled['changed_records']), {oid,key})
        frozen = Path(self.basis['baseline_directory'])
        expected = {new:(raw if new==page else (frozen/old).read_bytes()) for old,new in moves.items()}
        result = self.advance(dto, compiled)
        for path, content in expected.items():
            self.assertEqual((Path(result['baseline_directory'])/path).read_bytes(), content)

    def test_renamed_template_retains_omitted_text_stream(self):
        oid, _ = self.text_template_source()
        declaration = self.rename_template(oid, 'RenamedTextTemplate')
        key = oid+'.0'
        moves = self.omit_renamed_resource(oid, key, declaration.with_suffix(''))
        version = self.coverage['entries'][key]['version']
        dto, compiled = self.prepare(stored=True)
        self.assertEqual(compiled['inherited_relocation_files'], sorted(moves.values()))
        self.assertEqual(compiled['changed_records'], [oid])
        self.advance(dto, compiled)
        self.assertEqual(self.coverage['entries'][key]['version'], version)
        self.assertEqual(self.coverage['entries'][key]['outputs'], sorted(moves.values()))

    def test_template_rename_can_accompany_a_representation_change(self):
        oid,_=self.text_template_source()
        path=self.rename_template(oid,'RenamedBinaryTemplate')
        _,new=self.change_template_type(oid,'BinaryData',b'new binary payload',definition=path.relative_to(self.working).as_posix())
        dto,compiled=self.prepare(stored=True);self.assertEqual(compiled['added_records'],[]);self.assertEqual(compiled['removed_records'],[])
        self.advance(dto,compiled);self.assertIn(new,self.coverage['entries'][oid+'.0']['outputs'])

    def test_conversion_to_empty_binary_template_removes_the_previous_text_stream(self):
        oid,_=self.text_template_source();self.initialize(oid);self.change_template_type(oid,'BinaryData',b'')
        dto,compiled=self.prepare(stored=True);self.assertEqual(compiled['removed_records'],[oid+'.0'])
        self.advance(dto,compiled);self.assertNotIn(oid+'.0',self.coverage['entries'])

    def test_unrepresented_empty_text_template_can_change_to_binary(self):
        oid,source=self.text_template_source();name=source.relative_to(self.life.working).as_posix()
        source.write_bytes(b'');self.life.promote_locally(self.life.prepare());self.initialize(oid)
        if self.coverage['entries'][oid+'.0']['outputs']:self.omit_legacy_representation(oid+'.0')
        old=self.working/name;old.parent.mkdir(parents=True,exist_ok=True);old.write_bytes(b'')
        _,new=self.change_template_type(oid,'BinaryData',b'new binary payload');dto,compiled=self.prepare(stored=True)
        self.assertIn(oid+'.0',compiled['resource_lifecycle']['source_streams']);self.assertIn(oid+'.0',compiled['resource_lifecycle']['replacement_streams'])
        self.assertEqual(compiled['added_records'],[]);self.assertEqual(compiled['removed_records'],[])
        self.advance(dto,compiled);self.assertIn(new,self.coverage['entries'][oid+'.0']['outputs'])

    def test_binary_template_can_change_to_text_with_the_same_stream_key(self):
        oid,_=self.resource.binary_template_source();self.initialize(oid);old,new=self.change_template_type(oid,'TextDocument',b'new text payload')
        dto,compiled=self.prepare(stored=True);self.assertEqual(compiled['deleted_files'],[old])
        self.assertEqual(compiled['added_records'],[]);self.assertEqual(compiled['removed_records'],[])
        self.advance(dto,compiled);self.assertIn(new,self.coverage['entries'][oid+'.0']['outputs'])

    def text_template_source(self):
        oid,_,_=self.resource.add_template();self.life.promote_locally(self.life.prepare());self.resource.source_resource(oid,{oid+'.0'})
        return oid,next(self.life.working.rglob('Template.txt'))

    def test_html_template_whole_bundle_changes_and_promotes_without_owner_body(self):
        oid,path=self.resource.html_template_source(with_attachment=True,attachment_name='a.xml');name=path.relative_to(self.life.working)
        self.initialize(oid);path=self.working/name;folder=path.with_suffix('')
        originals=self.unmaterialize_outside_resource(oid,path)
        (folder/'index.html').write_bytes(b'<html><body>Partial HTML change</body></html>')
        (folder/'_files/a.xml').unlink();(folder/'_files/b.xml').write_bytes(b'\xffnew partial attachment')
        path.write_bytes(path.read_bytes().replace(b'</Help>',b'<Page>details</Page></Help>'))
        (folder/'details.html').write_bytes(b'<html><body>Second page</body></html>')
        dto,compiled=self.prepare();self.assertEqual(compiled['changed_records'],[oid+'.0'])
        self.assertEqual(compiled['compilation_context']['selected_ids'],[])
        self.assertIn((folder/'_files/a.xml').relative_to(self.working).as_posix(),compiled['deleted_files'])
        self.advance(dto,compiled)
        self.assertEqual((folder/'_files/b.xml').read_bytes(),b'\xffnew partial attachment')
        self.verify_sparse_unchanged_files(originals)

    def test_known_html_template_page_builds_with_the_other_files_only_in_the_basis(self):
        oid,path=self.resource.html_template_source(with_attachment=True,attachment_name='a.xml')
        name=path.relative_to(self.life.working)
        self.initialize(oid)
        page=(self.working/name).with_suffix('')/'index.html'
        relative=page.relative_to(self.working).as_posix()
        frozen=Path(self.basis['baseline_directory'])
        originals={path:(frozen/path).read_bytes() for path,row in self.coverage['files'].items()
                   if row['owner_ids']==[oid] and path!=relative}
        for path in originals:
            (self.working/path).unlink()
        page.write_bytes(b'<html><body>Only the known page changed</body></html>')
        dto,compiled=self.prepare()
        self.assertEqual(compiled['changed_records'],[oid+'.0'])
        self.assertEqual(compiled['changed_files'],[relative])
        self.advance(dto,compiled);self.verify_sparse_unchanged_files(originals)

    def test_existing_html_template_page_without_metadata_declaration(self):
        from test_partial_structure_preparation import PartialStoredPreparationTests, packet_objects

        oid,path=self.resource.html_template_source(with_attachment=True,attachment_name='a.xml')
        primary=path.relative_to(self.life.working)
        root,_,_=repository_cache.inventory(self.life.case.fixture['context'])
        with PartialStoredPreparationTests.hide_from_export(self,{oid,root}):
            self.initialize(oid)
            self.assertIsNone(self.coverage['objects'][oid]['definition'])
            self.assertIsNone(self.coverage['objects'][root]['definition'])
            page=primary.with_suffix('')/'index.html'
            frozen=Path(self.basis['baseline_directory'])
            companions={name:(frozen/name).read_bytes() for name,row in self.coverage['files'].items()
                        if oid in row['owner_ids'] and name!=page.as_posix()}
            for name in companions:(self.working/name).unlink()
            edited=b'<html><body>Edited without a declaration</body></html>'
            (self.working/page).write_bytes(edited)
            plan=baseline.run(dict(mode='plan_partial',cache_directory=str(self.cache.directory),
                baseline_id=self.basis['baseline_id'],executable=self.life.request['executable']))
            self.assertEqual(plan['external_snapshot_ids'],[oid])
            self.assertEqual(plan['routed_records'],[dict(name=oid+'.0',owner_id=oid,
                path=page.as_posix(),option='bootstrap-opaque-template')])
            dto,compiled=self.prepare(stored=True)
            self.assertEqual(dto['changed_ids'],[oid])
            self.assertEqual(compiled['changed_records'],[oid+'.0'])
            self.assertEqual(compiled['changed_files'],[page.as_posix()])
            self.assertEqual(packet_objects(dto)[oid][1],self.life.model.image[oid])
            self.advance(dto,compiled)
            self.assertEqual((Path(self.basis['baseline_directory'])/page).read_bytes(),edited)
            self.verify_sparse_unchanged_files(companions)

            partial_workspace.materialize(dict(cache_directory=str(self.cache.directory),
                baseline_id=self.basis['baseline_id'],object_ids=[oid]))
            files=(self.working/primary).with_suffix('')/'_files'
            (files/'a.xml').unlink()
            (files/'b.xml').write_bytes(b'\x00\xffreplacement')
            dto,compiled=self.prepare(stored=True)
            self.assertEqual(compiled['deleted_files'],[(primary.with_suffix('')/'_files/a.xml').as_posix()])
            self.assertEqual(compiled['changed_records'],[oid+'.0'])
            self.advance(dto,compiled)
            stored=Path(self.basis['baseline_directory'])/primary.with_suffix('')/'_files'
            self.assertFalse((stored/'a.xml').exists())
            self.assertEqual((stored/'b.xml').read_bytes(),b'\x00\xffreplacement')

    def test_html_template_page_reordering_does_not_create_a_packet(self):
        oid,path=self.resource.html_template_source();name=path.relative_to(self.life.working)
        path.write_bytes(path.read_bytes().replace(b'</Help>',b'<Page>details</Page></Help>'))
        (path.with_suffix('')/'details.html').write_bytes(b'<html><body>Second page</body></html>')
        self.life.promote_locally(self.life.prepare());self.resource.source_resource(oid,{oid+'.0'})
        self.initialize(oid);path=self.working/name;raw=path.read_bytes()
        path.write_bytes(raw.replace(b'<Page>index</Page>',b'<Page>temporary</Page>').replace(b'<Page>details</Page>',b'<Page>index</Page>').replace(b'<Page>temporary</Page>',b'<Page>details</Page>'))
        plan=baseline.run(dict(mode='plan_partial',cache_directory=str(self.cache.directory),baseline_id=self.basis['baseline_id']))
        self.assertFalse(plan['has_changes'])

    def test_text_template_can_change_to_a_whole_html_bundle(self):
        oid,_=self.text_template_source();self.initialize(oid)
        definition=self.working/self.coverage['objects'][oid]['definition']['path'];raw=definition.read_bytes()
        definition.write_bytes(raw.replace(b'<TemplateType>TextDocument</TemplateType>',b'<TemplateType>HTMLDocument</TemplateType>'))
        old=next(self.working.rglob('Template.txt'));old.unlink();primary=old.with_suffix('.xml')
        primary.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>index</Page></Help>')
        folder=primary.with_suffix('');folder.mkdir();(folder/'index.html').write_bytes(b'<html><body>Converted HTML</body></html>')
        (folder/'_files').mkdir();(folder/'_files/a.bin').write_bytes(b'\x00\xffconverted attachment')
        dto,compiled=self.prepare(stored=True);self.assertEqual(compiled['deleted_files'],[old.relative_to(self.working).as_posix()])
        self.assertEqual(compiled['added_records'],[]);self.assertEqual(compiled['removed_records'],[])
        self.advance(dto,compiled)

    def test_html_template_can_change_to_text_and_retire_all_its_old_files(self):
        oid,source=self.resource.html_template_source(with_attachment=True);name=source.relative_to(self.life.working)
        self.initialize(oid);primary=self.working/name
        definition=self.working/self.coverage['objects'][oid]['definition']['path'];raw=definition.read_bytes()
        definition.write_bytes(raw.replace(b'<TemplateType>HTMLDocument</TemplateType>',b'<TemplateType>TextDocument</TemplateType>'))
        obsolete={path.relative_to(self.working).as_posix() for path in primary.with_suffix('').rglob('*') if path.is_file()}|{name.as_posix()}
        # Unchanged obsolete files may remain beside the new representation.
        primary.with_suffix('.txt').write_bytes(b'Converted plain text')
        dto,compiled=self.prepare(stored=True);self.assertEqual(set(compiled['deleted_files']),obsolete)
        self.assertEqual(compiled['added_records'],[]);self.assertEqual(compiled['removed_records'],[])
        self.advance(dto,compiled);self.assertEqual(self.coverage['entries'][oid+'.0']['outputs'],[primary.with_suffix('.txt').relative_to(self.working).as_posix()])

    def test_empty_text_template_preserves_its_native_key_and_promotes_the_whole_file(self,*,incoming=False):
        oid,source=self.text_template_source();name=source.relative_to(self.life.working).as_posix();self.initialize(oid)
        (self.working/name).write_bytes(b'');dto,compiled=self.prepare()
        self.assertEqual(compiled.get('removed_records',[]),[]);self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])
        self.advance(dto,compiled,incoming=incoming);self.assertEqual((self.working/name).read_bytes(),b'')

    def test_empty_text_template_survives_an_incoming_unselected_change(self):
        self.test_empty_text_template_preserves_its_native_key_and_promotes_the_whole_file(incoming=True)

    def clear_xml_collection(self,source):
        oid,path=source();name=path.relative_to(self.life.working).as_posix();self.initialize(oid)
        target=self.working/name;raw=target.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);tree[:]=[]
        target.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8');return oid,name

    def test_empty_predefined_collection_promotes_then_allows_an_owner_metadata_edit(self):
        oid,name=self.clear_xml_collection(self.resource.predefined_source);dto,compiled=self.prepare(stored=True);self.advance(dto,compiled)
        path=self.working/self.coverage['objects'][oid]['definition']['path'];raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0].find(partial.Q+'Properties/'+partial.Q+'Comment').text='Metadata after predefined clear'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8');dto,compiled=self.prepare(compiler='ibcmd-overlay');self.advance(dto,compiled)
        self.assertTrue((self.working/name).is_file())

    def test_empty_predefined_collection_survives_an_incoming_unselected_change(self):
        _,name=self.clear_xml_collection(self.resource.predefined_source);dto,compiled=self.prepare(stored=True);self.advance(dto,compiled,incoming=True)
        self.assertTrue((self.working/name).is_file())

    def test_empty_file_restoration_cannot_hide_nonempty_native_predefined_data(self):
        import copy
        from crs_tools.changes import partial_resource_files
        oid,name=self.clear_xml_collection(self.resource.predefined_source);current=copy.deepcopy(self.coverage)
        current['files'].pop(name);current['entries'][oid+'.1c'].update(outputs=[],status='opaque')
        received=self.life.case.work/'empty-received';received.mkdir();definition=current['objects'][oid]['definition']['path']
        target=received/definition;target.parent.mkdir(parents=True);target.write_bytes((Path(self.basis['baseline_directory'])/definition).read_bytes())
        pending=self.life.case.work/'empty-pending';raw=(self.working/name).read_bytes();target=pending/'submitted'/name
        target.parent.mkdir(parents=True);target.write_bytes(raw)
        row=dict(bytes=len(raw),sha256=repository_cache.digest(raw),owner_ids=[oid])
        with self.assertRaisesRegex(ValueError,'Native resource is nonempty'):
            partial_resource_files.restore_empty_files(self.cache.load_state()[1],current,self.coverage,received,{name:row},pending,Path(self.basis['baseline_directory']).parent)
        self.assertFalse((received/name).exists());self.assertNotIn(name,current['files'])

    def test_first_additional_indexes_without_owner_declaration(self):
        from test_partial_structure_preparation import PartialStoredPreparationTests,packet_objects
        from crs_tools.metadata import native_resource_references

        empty=b'<AdditionalIndexes xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>'
        for kind,suffix in (('Catalog','.1d'),('Document','.3'),('AccumulationRegister','.4')):
            with self.subTest(kind=kind):
                fixture=PartialResourceFamilyTests()
                fixture.setUp()
                self.addCleanup(fixture.doCleanups)
                oid,path=fixture.resource.index_source(kind=kind,inline=True,create_index=False)
                relative=path.relative_to(fixture.life.working)
                metadata=fixture.resource.source_view.data['objects'][oid]['definition']
                key=oid+suffix
                root,_,_=repository_cache.inventory(fixture.life.case.fixture['context'])
                with PartialStoredPreparationTests.hide_from_export(fixture,{oid,root}):
                    fixture.initialize(oid)
                    self.assertIsNone(fixture.coverage['objects'][oid]['definition'])
                    self.assertNotIn(key,fixture.coverage['entries'])
                    target=fixture.working/relative
                    target.parent.mkdir(parents=True,exist_ok=True)
                    target.write_bytes(empty)
                    plan=baseline.run(dict(mode='plan_partial',cache_directory=str(fixture.cache.directory),
                        baseline_id=fixture.basis['baseline_id'],executable=fixture.life.request['executable']))
                    self.assertFalse(plan['has_changes'])

                    local_id=str(uuid.uuid4())
                    table=kind+'.'+metadata['name']
                    changed=empty[:-2]+('><AdditionalIndex id="'+local_id+'"><Name>FirstOpaqueIndex</Name>'
                        '<Table>'+table+'</Table><IndexedFields><Field>InlineA</Field></IndexedFields>'
                        '<AdditionalFields/></AdditionalIndex></AdditionalIndexes>').encode('utf-8')
                    target.write_bytes(changed)
                    dto,compiled=fixture.prepare(stored=True)
                    self.assertEqual(compiled['added_records'],[key])
                    self.assertFalse(compiled['changed_records'] or compiled['removed_records'] or dto['new_ids'])
                    _,body,streams=packet_objects(dto)[oid]
                    self.assertEqual(body,fixture.life.model.image[oid])
                    ids=set()
                    self.assertEqual(native_resource_references.additional_indexes(streams[key],index_ids=ids),
                        {oid,fixture.life.model.inline.feature})
                    self.assertEqual(ids,{local_id})
                    fixture.advance(dto,compiled)
                    saved=(Path(fixture.basis['baseline_directory'])/relative).read_bytes()
                    self.assertTrue(xml_compare.file_equal(relative.as_posix(),changed,saved))

    def test_unrepresented_additional_indexes_require_an_empty_native_source(self):
        from test_partial_structure_preparation import PartialStoredPreparationTests,packet_objects
        from crs_tools.metadata import native_resource_references

        oid,path=self.resource.index_source(inline=True)
        relative=path.relative_to(self.life.working)
        contents=path.read_bytes()
        key=oid+'.3'
        with PartialStoredPreparationTests.hide_from_export(self,{oid,key}):
            self.initialize(oid)
            target=self.working/relative
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(contents.replace(b'AddressedIndex',b'RefuseUnrepresentedIndex'))
            with self.assertRaisesRegex(ValueError,'unrepresented AdditionalIndexes source is not empty'):
                self.prepare(stored=True)

        empty=b'<AdditionalIndexes xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>'
        path.write_bytes(empty)
        self.life.promote_locally(self.life.prepare())
        # Reuse the current cache fixture with a fresh export that omits the empty index file.
        with PartialStoredPreparationTests.hide_from_export(self,{oid,key}):
            self.initialize(oid,working_name='unrepresented-empty-index')
            self.assertIn(key,self.coverage['entries'])
            self.assertNotIn(relative.as_posix(),self.coverage['files'])
            target=self.working/relative
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(empty)
            plan=baseline.run(dict(mode='plan_partial',cache_directory=str(self.cache.directory),
                baseline_id=self.basis['baseline_id'],executable=self.life.request['executable']))
            self.assertFalse(plan['has_changes'])
        target.write_bytes(contents)
        dto,compiled=self.prepare(stored=True)
        self.assertEqual(compiled['changed_records'],[key])
        self.assertFalse(compiled['added_records'])
        self.assertEqual(native_resource_references.additional_indexes(packet_objects(dto)[oid][2][key]),
            {oid,self.life.model.inline.feature})
        self.advance(dto,compiled)

    def test_tabular_additional_indexes_use_native_fields_without_owner_declaration(self):
        from test_partial_structure_preparation import PartialStoredPreparationTests,packet_objects
        from crs_tools.metadata import native_resource_references

        oid,path=self.resource.tabular_index_source()
        relative=path.relative_to(self.life.working)
        with PartialStoredPreparationTests.hide_from_export(self,{oid}):
            self.initialize(oid)
            self.assertIsNone(self.coverage['objects'][oid]['definition'])
            source=(self.working/relative).read_text(encoding='utf-8-sig')
            target=source.replace('<Field>Text</Field>','<Field>Active</Field><Field>Text</Field>')
            self.assertNotEqual(source,target)
            foreign=target.replace('<Table>Document.','<Table>Document.Foreign')
            (self.working/relative).write_text(foreign,encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'table does not belong to the native owner'):
                self.prepare(stored=True)
            (self.working/relative).write_text(target,encoding='utf-8')
            dto,compiled=self.prepare(stored=True)
            self.assertEqual(compiled['changed_records'],[oid+'.3'])
            _,body,streams=packet_objects(dto)[oid]
            self.assertEqual(body,self.life.model.image[oid])
            self.assertEqual(set(streams),{oid+'.3'})
            expected={self.resource.index_section,self.resource.index_fields['Active'],self.resource.index_fields['Text']}
            self.assertEqual(native_resource_references.additional_indexes(streams[oid+'.3']),expected)
            self.advance(dto,compiled)
            saved=(Path(self.basis['baseline_directory'])/relative).read_bytes()
            self.assertTrue(xml_compare.file_equal(relative.as_posix(),target.encode(),saved))

            empty=b'<AdditionalIndexes xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>'
            (self.working/relative).write_bytes(empty)
            with PartialStoredPreparationTests.hide_from_export(self,{oid+'.3'}):
                dto,compiled=self.prepare(stored=True)
                self.assertIn(relative.as_posix(),compiled['omitted_empty_files'])
                self.advance(dto,compiled)
            self.assertEqual(compiled['changed_records'],[oid+'.3'])
            ids=set()
            _,body,streams=packet_objects(dto)[oid]
            self.assertEqual(body,self.life.model.image[oid])
            self.assertFalse(native_resource_references.additional_indexes(streams[oid+'.3'],index_ids=ids) or ids)
            self.assertTrue(xml_compare.file_equal(relative.as_posix(),empty,
                (Path(self.basis['baseline_directory'])/relative).read_bytes()))

    def test_accumulation_additional_indexes_use_native_fields_without_owner_declaration(self):
        from test_partial_structure_preparation import PartialStoredPreparationTests,packet_objects
        from crs_tools.metadata import native_resource_references

        oid,path=self.resource.index_source(kind='AccumulationRegister')
        relative=path.relative_to(self.life.working)
        with PartialStoredPreparationTests.hide_from_export(self,{oid}):
            self.initialize(oid)
            source=(self.working/relative).read_text(encoding='utf-8-sig')
            target=source.replace('<Field>InlineA</Field>','<Field>Period</Field><Field>InlineA</Field>')
            self.assertNotEqual(source,target)
            (self.working/relative).write_text(target,encoding='utf-8')
            dto,compiled=self.prepare(stored=True)
            self.assertEqual(compiled['changed_records'],[oid+'.4'])
            _,body,streams=packet_objects(dto)[oid]
            self.assertEqual(body,self.life.model.image[oid])
            standards=set()
            self.assertEqual(native_resource_references.additional_indexes(streams[oid+'.4'],standard_fields=standards),
                {oid,self.life.model.inline.feature})
            self.assertTrue(standards)
            self.advance(dto,compiled)

    def test_catalog_additional_indexes_use_native_fields_without_owner_declaration(self):
        from test_partial_structure_preparation import PartialStoredPreparationTests,packet_objects
        from crs_tools.metadata import native_resource_references

        oid,path=self.resource.index_source(kind='Catalog',inline=True)
        relative=path.relative_to(self.life.working)
        root,_,_=repository_cache.inventory(self.life.case.fixture['context'])
        with PartialStoredPreparationTests.hide_from_export(self,{oid,root}):
            self.initialize(oid)
            self.assertIsNone(self.coverage['objects'][root]['definition'])
            source=(self.working/relative).read_text(encoding='utf-8-sig')
            target=source.replace('<Field>InlineA</Field>','<Field>Code</Field><Field>InlineA</Field>')
            self.assertNotEqual(source,target)
            (self.working/relative).write_text(target,encoding='utf-8')
            dto,compiled=self.prepare(stored=True)
            self.assertEqual(compiled['changed_records'],[oid+'.1d'])
            _,body,streams=packet_objects(dto)[oid]
            self.assertEqual(body,self.life.model.image[oid])
            standards=set()
            self.assertEqual(native_resource_references.additional_indexes(streams[oid+'.1d'],standard_fields=standards),
                {oid,self.life.model.inline.feature})
            self.assertTrue(standards)
            self.advance(dto,compiled)

    def test_empty_additional_indexes_promote_then_allow_an_owner_metadata_edit(self):
        oid,name=self.clear_xml_collection(self.resource.index_source)
        dto,compiled=self.prepare(compiler='ibcmd-information-indexes')
        self.assertEqual(compiled['compiled_information_index_records'],[oid+'.3'])
        self.advance(dto,compiled)
        path=self.working/self.coverage['objects'][oid]['definition']['path'];raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0].find(partial.Q+'Properties/'+partial.Q+'Comment').text='Metadata after index clear'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8');dto,compiled=self.prepare(compiler='ibcmd-overlay');self.advance(dto,compiled)
        self.assertTrue((self.working/name).is_file())

    def unrepresented_predefined(self):
        oid,path=self.resource.predefined_source();name=path.relative_to(self.life.working).as_posix();contents=path.read_bytes()
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);tree[:]=[]
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8');self.life.promote_locally(self.life.prepare());self.initialize(oid)
        self.assertEqual(self.coverage['entries'][oid+'.1c']['outputs'],[]);self.assertNotIn(name,self.coverage['files'])
        return oid,name,contents,path.read_bytes()

    def test_initially_unrepresented_predefined_stream_can_receive_a_whole_nonempty_xml(self):
        oid,name,contents,_=self.unrepresented_predefined()
        target=self.working/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(contents)
        dto,compiled=self.prepare(stored=True);self.assertEqual(compiled['added_records'],[]);self.assertEqual(compiled['removed_records'],[])
        self.assertEqual(compiled['changed_records'],[oid+'.1c']);self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.1c'])
        self.advance(dto,compiled);self.assertIn(name,self.coverage['entries'][oid+'.1c']['outputs'])

    def test_empty_file_for_an_initially_unrepresented_empty_stream_is_noop(self):
        _,name,_,empty=self.unrepresented_predefined();target=self.working/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(empty)
        output=self.life.case.work/'unrepresented-noop'
        result=baseline.run(dict(mode='compile_partial',cache_directory=str(self.cache.directory),baseline_id=self.basis['baseline_id'],
            executable=self.life.request['executable'],output_directory=str(output)))
        self.assertFalse(result['has_changes']);self.assertFalse(output.exists())

    def test_common_entry_reads_and_seals_the_existing_unrepresented_stream(self):
        oid,name,contents,_=self.unrepresented_predefined();target=self.working/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(contents)
        result,reads,artifact=self.agent_prepare();self.assertTrue(result['has_changes'])
        self.assertEqual(reads['streams'],[dict(name=oid+'.1c',owner_id=oid)])
        self.assertEqual([row['name'] for row in artifact['packet']['externals'] if row['action']==1],[oid+'.1c'])

    def test_common_entry_does_not_read_the_server_for_empty_unrepresented_noop(self):
        _,name,_,empty=self.unrepresented_predefined();target=self.working/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(empty)
        result,reads,artifact=self.agent_prepare();self.assertFalse(result['has_changes']);self.assertIsNone(reads);self.assertIsNone(artifact)

    def test_unrepresented_source_proof_is_checked_even_if_its_hash_is_updated(self):
        from crs_tools.runtime import resource_limits as limits
        oid,name,contents,_=self.unrepresented_predefined();target=self.working/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(contents)
        compiled=baseline.run(dict(mode='compile_partial',cache_directory=str(self.cache.directory),baseline_id=self.basis['baseline_id'],
            executable=self.life.request['executable'],output_directory=str(self.life.case.work/'changed-proof')))
        directory=Path(compiled['review_file']).parent;proof=directory/'source-proof.cf';replacement=directory/'changed-source.cf'
        image=cf_records.read_records(proof,{oid+'.1c'});rows=native.Parser(image[oid+'.1c'].decode('utf-8-sig')).documents();rows[0][0]=native.atom(999)
        cf_records.replace_records(proof,replacement,{oid+'.1c':native.text_bytes(rows)});proof.unlink();replacement.rename(proof)
        review=json.loads(Path(compiled['review_file']).read_text(encoding='utf-8'));review['source_proof']['cf_sha256']=limits.file_digest(proof)
        Path(compiled['review_file']).write_text(json.dumps(review),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'source proof changed native values'):
            partial_preparation.prepare(dict(cache_directory=str(self.cache.directory),compilation_directory=str(directory),
                review_sha256=limits.file_digest(Path(compiled['review_file'])),repository_id=self.state['repository_id'],repository='fixture',platform=self.state['platform'],
                repository_version=self.state['repository_version'],repository_version_after=self.state['repository_version'],context=self.ctx,snapshots=self.snapshots))

    def test_missing_representation_does_not_authorize_overwriting_nonempty_native_data(self):
        import copy
        from crs_tools.changes import partial_resource_files
        from unittest import mock
        oid,path=self.resource.predefined_source();self.initialize(oid);data=copy.deepcopy(self.coverage)
        data['entries'][oid+'.1c'].update(outputs=[],status='opaque')
        with mock.patch.object(ibcmd_backend.Compiler,'execute',side_effect=AssertionError('Unknown source must fail before compilation')):
            with self.assertRaisesRegex(ValueError,'not a proven empty source'):
                partial_resource_files.prove_sources(self.life.request,data,Path(self.basis['baseline_directory']),self.cache.load_state()[1],
                    {oid+'.1c'},self.life.case.work/'rejected-source')

    def omit_legacy_representation(self,key):
        folder=Path(self.basis['manifest_file']).parent;data=partial.verify(folder,self.basis)
        paths=list(data['entries'][key]['outputs'])
        for name in paths:
            data['files'].pop(name);(folder/'xml'/name).unlink()
            if (self.working/name).is_file():(self.working/name).unlink()
        old=data['entries'][key]['status'];data['counts'][old]-=1;data['counts']['opaque']+=1
        data['entries'][key].update(outputs=[],status='opaque',reason='Saved export omitted an empty known resource')
        partial.json_file(folder/'coverage.json',data);manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
        manifest.update(coverage_sha256=repository_cache.digest((folder/'coverage.json').read_bytes()),file_count=len(data['files']),export_counts=data['counts'])
        marker=dict(schema=1,baseline_id=manifest['baseline_id'],coverage_sha256=manifest['coverage_sha256'])
        partial.json_file(folder/'xml'/partial.MARKER,marker);partial.json_file(self.working/partial.MARKER,marker)
        self.basis=baseline_publication.publish(self.cache,folder,manifest);self.coverage=partial.verify(folder,self.basis,all_files=True)

    def test_unrepresented_empty_text_template_can_receive_whole_text(self):
        oid,source=self.text_template_source();name=source.relative_to(self.life.working).as_posix();text=source.read_bytes()
        source.write_bytes(b'');self.life.promote_locally(self.life.prepare());self.initialize(oid)
        if self.coverage['entries'][oid+'.0']['outputs']:self.omit_legacy_representation(oid+'.0')
        target=self.working/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(text)
        dto,compiled=self.prepare(stored=True);self.assertEqual(compiled['changed_records'],[oid+'.0'])
        self.advance(dto,compiled);self.assertEqual((self.working/name).read_bytes(),text)

    def test_unrepresented_empty_common_module_can_receive_whole_bsl(self):
        oid,path=self.resource.add_object('CommonModule','UnrepresentedModule',[('Global','false'),('ClientManagedApplication','false'),
            ('Server','true'),('ExternalConnection','false'),('ClientOrdinaryApplication','false'),('ServerCall','false'),
            ('Privileged','false'),('ReturnValuesReuse','DontUse')])
        module=path.with_suffix('')/'Ext/Module.bsl';module.parent.mkdir(parents=True)
        # Explicit task placeholder in an isolated BSL fixture.
        module.write_text('// Тест восстановления представления модуля\n',encoding='utf-8')
        self.life.promote_locally(self.life.prepare())
        self.resource.source_resource(oid,{oid+'.0'});source=next(self.life.working.rglob('Module.bsl'));text=source.read_bytes()
        name=source.relative_to(self.life.working).as_posix();source.write_bytes(b'');self.life.promote_locally(self.life.prepare());self.initialize(oid)
        if self.coverage['entries'][oid+'.0']['outputs']:self.omit_legacy_representation(oid+'.0')
        definition=self.working/self.coverage['objects'][oid]['definition']['path']
        definition.unlink()
        target=self.working/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(text)
        dto,compiled=self.prepare(stored=True);self.assertEqual(compiled['changed_records'],[oid+'.0'])
        self.advance(dto,compiled);self.assertEqual((self.working/name).read_bytes(),text)
        self.assertFalse(definition.exists())


if __name__=='__main__':unittest.main()
