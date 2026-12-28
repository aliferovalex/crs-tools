"""Frozen XML baselines, optional working directories and failed-publication isolation."""
import base64
import copy
from contextlib import contextmanager, nullcontext
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import uuid
from xml.etree import ElementTree as E
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.exports import configuration_export as export
from crs_tools.repository.cf_versions import expected_versions
from crs_tools.changes.native_content import ObjectContent
from crs_tools.workspace import baseline_publication
from crs_tools.workspace import repository_baseline as baseline
from crs_tools.cache import repository_cache
from crs_tools.formats import native_metadata as s


@contextmanager
def cached_image(state,image,cf):
    state=dict(copy.deepcopy(state),entries={name:repository_cache.digest(raw) for name,raw in image.items()})
    with mock.patch.object(repository_cache.Cache,'load_state',return_value=(state,cf)), \
         mock.patch.object(repository_cache.Cache,'load',side_effect=AssertionError('Full CF image loaded')), \
         mock.patch.object(repository_cache.Cache,'open_image',side_effect=lambda *_:nullcontext(image)) as opened:
        yield opened


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class PackedBaselinePreparationTests(unittest.TestCase):
    def setUp(self):
        from crs_tools.formats import cf_records
        from crs_tools.repository import metadata_context
        from crs_tools.metadata import metadata_identifiers
        from crs_tools.repository import repository_metadata
        from test_module_commit import native_module
        from test_partial_structure_preparation import PartialStoredPreparationTests
        from test_repository_cache import context,joined_snapshots,snapshot

        fixture=PartialStoredPreparationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        case=fixture.case
        self.work=case.work
        self.compiler=case.compiler
        self.catalog=case.ids['Catalog']
        state,seed=case.cache.load_state()
        self.objects=metadata_context.context_objects(case.data['context'])
        self.document,=(oid for oid,docs in self.objects.items()
                        if s.val(docs[0][2])==metadata_identifiers.class_id('Document'))
        self.snapshots={};self.streams={};self.bodies={};self.compressed={}
        with cf_records.open_cf_records(seed) as read:
            for oid,(header,*_) in self.objects.items():
                original,local=(repository_metadata.version_bytes(header,slot) for slot in (7,8))
                header[0]=s.atom(6)
                header[7:9]=[s.atom(base64.b64encode(value[:16]+b'\x11\x22\x33\x44').decode())
                             for value in (original,local)]
                self.bodies[oid]=read(oid)[1]
                streams={s.val(key):read(s.val(key)) for key in header[11][1::2]}
                if oid==self.catalog:
                    raw=native_module('Procedure Sample() Export\r\nEndProcedure\r\n')
                    streams[oid+'.0']=(s.compress(raw),raw)
                self.compressed[oid]={name:packed for name,(packed,_) in streams.items()}
                self.streams[oid]={name:raw for name,(_,raw) in streams.items()}
                header[11]=[s.atom(len(streams))]
                for name,(packed,_) in streams.items():
                    header[11].extend((s.atom(name,True),s.atom(base64.b64encode(hashlib.sha1(packed).digest()).decode())))
                self.snapshots[oid]=snapshot(oid,self.objects[oid],self.bodies[oid],self.streams[oid],packed_streams=self.compressed[oid])
        archive=self.work/'revision6.bin';archive.write_bytes(base64.b64decode(joined_snapshots(self.snapshots.values())))
        self.cache=repository_cache.Cache(self.work/'cache6')
        self.context=dict(context=context(self.objects),platform=state['platform'],repository='fixture',
                          repository_id=state['repository_id'],repository_version=state['repository_version'],
                          repository_version_after=state['repository_version'])
        self.state=self.cache.bootstrap(dict(self.context,storage_file=str(archive)))

    def basis(self,partial):
        return baseline.initialize(dict(allow_partial=partial,cache_directory=str(self.cache.directory),
            executable=self.compiler,generation=self.state['generation'],working_directory=str(self.work/('partial6' if partial else 'full6'))))

    def read(self,selection):
        from test_repository_cache import snapshot

        selected={}
        for oid in selection['snapshot_ids']:
            names={row['name'] for row in selection['streams'] if row['owner_id']==oid}
            selected[oid]=snapshot(oid,self.objects[oid],self.bodies[oid],
                {name:self.streams[oid][name] for name in names},packed_streams=self.compressed[oid])
        return dict(self.context,snapshots=selected)

    def check_packet_content(self,folder,packet,oid):
        from crs_tools.changes.commit_artifacts import PacketContentMismatch, validate_packet_metadata
        from crs_tools.repository import repository_metadata
        from test_partial_structure_preparation import packet_objects

        self.assertEqual(packet['source_metadata_revision'],6)
        self.assertEqual(validate_packet_metadata(folder,packet,self.work),{})
        streams={row['name']:row for row in packet['externals'] if row['object_id']==oid}
        retained=repository_metadata.stream_versions(self.objects[oid][0]) if oid in self.objects else {}
        retained.pop(oid+'.0',None)
        self.assertEqual({name:row['version'] for name,row in streams.items() if row['action']==0},retained)
        encoded=base64.b64encode((folder/'packet.bin').read_bytes()).decode()
        raw=packet_objects(dict(data=encoded))[oid][2][oid+'.0']
        expected=hashlib.sha1(s.compress(raw)).hexdigest()
        self.assertEqual(streams[oid+'.0']['version'],expected)
        with self.assertRaises(PacketContentMismatch) as mismatch:
            wrong=copy.deepcopy(packet)
            row=next(row for row in wrong['externals'] if row['name']==oid+'.0')
            row['version']=row['version'][:-8]+('ab'*4 if not row['version'].endswith('ab'*4) else 'cd'*4)
            validate_packet_metadata(folder,wrong,self.work)
        self.assertEqual(mismatch.exception.details, dict(status='mismatch', object_id=oid,
                                                          field='stream_version', stream=oid+'.0'))
        return streams

    def check_package(self,folder,packet,oid):
        streams = self.check_packet_content(folder,packet,oid)
        update=packet['baseline_update']
        saved=self.cache.directory/'pending'/update['receipt_id']/'receipt.json'
        receipt=json.loads(saved.read_text(encoding='utf-8'))
        expected=receipt['expected_objects'][oid]
        self.assertEqual(expected['externals'],{name:row['version'] for name,row in streams.items()})
        self.assertEqual(expected['local'],next(row['local'] for row in packet['descriptions'] if row['id']==oid))

    def test_one_off_cli_without_git_preserves_revision6_and_skips_workspace_receipt(self):
        from crs_tools.agent import cli as agent_cli
        from crs_tools.changes import commit_artifacts
        from test_module_commit import long_module_text

        full = self.basis(False)
        source = self.work/'original'
        shutil.copytree(full['baseline_directory'],source)
        dump = E.Element(export.D+'ConfigDumpInfo',format='Hierarchical')
        versions = E.SubElement(dump,export.D+'ConfigVersions')
        for key,value in export.source_versions(self.objects).items():
            E.SubElement(versions,export.D+'Metadata',id=key,configVersion=value)
        E.ElementTree(dump).write(source/'ConfigDumpInfo.xml',encoding='utf-8')
        edited = self.work/'edited'
        shutil.copytree(source,edited)
        module = next((edited/'Catalogs').glob('*/Ext/ObjectModule.bsl'))
        module.write_bytes(long_module_text().encode('utf-8'))
        output = self.work/'one-off'
        params = dict(directory=str(edited),baseline_directory=str(source),output_directory=str(output))
        req = agent_cli.validate(dict(schema=1,action='changes.prepare',profile='fixture',params=params))
        cfg = dict(platform=self.context['platform'],username='test',password_env='LOCAL_TEST',repository='fixture',
                   limits={},ibcmd=self.compiler,python=sys.executable,url='tcp://localhost:1542/fixture')
        repository = mock.Mock(work=self.work)
        repository.session.alias = 'fixture'
        with mock.patch.dict(os.environ,PATH=str(self.work),LOCAL_TEST=''), \
                mock.patch('crs_tools.repository.repository_connection.RepositorySession.authenticate'), \
                mock.patch('crs_tools.repository.repository_objects.RepositoryObjects',return_value=repository), \
                mock.patch.object(repository_cache,'refresh',return_value=(self.cache,self.state,dict(self.context))):
            self.assertIsNone(shutil.which('git'))
            result = agent_cli.run_configured(req,cfg)
        self.assertTrue(result['has_changes'])
        self.assertFalse(result['committed'])
        artifact = commit_artifacts.artifact(output)
        self.assertFalse(artifact.get('baseline_update'))
        self.check_packet_content(output,artifact['packet'],self.catalog)
        self.assertFalse((self.cache.directory/'pending').exists())
        self.assertEqual(module.read_bytes(),long_module_text().encode('utf-8'))

    def test_revision6_packets_from_complete_partial_and_structural_xml(self):
        from crs_tools.agent import partial as agent_partial
        from crs_tools.changes import commit_artifacts
        from crs_tools.build import configuration_commit
        from crs_tools.metadata import metadata_structure
        from crs_tools.workspace import partial_workspace
        from crs_tools.exports import partial_baseline
        from crs_tools.formats import xml_namespaces
        from test_module_commit import long_module_text

        full=self.basis(False)
        working=Path(full['working_directory'])
        module=next((working/'Catalogs').glob('*/Ext/ObjectModule.bsl'))
        path=module.relative_to(working)
        code=long_module_text().encode('utf-8')
        module.write_bytes(code)
        binding=dict(cache_directory=str(self.cache.directory),baseline_id=full['baseline_id'],generation=self.state['generation'])
        output=self.work/'full-packet';output.mkdir()
        req=dict(self.context,directory=str(working),baseline_directory=full['baseline_directory'],baseline_update=binding)
        plan=export.plan(req)
        req.update(target_fingerprint=plan['target_fingerprint'],baseline_fingerprint=plan['baseline_fingerprint'],
            compiler=dict(backend='ibcmd',executable=self.compiler,base_cf=self.state['base_cf']),packet_output=output/'packet.bin')
        complete=configuration_commit.serialize(req,cache_source=(self.cache,self.state['generation']))
        self.check_package(output,complete,self.catalog)

        partial=self.basis(True)
        coverage=partial_baseline.verify(Path(partial['manifest_file']).parent,partial)
        partial_workspace.materialize(dict(cache_directory=str(self.cache.directory),baseline_id=partial['baseline_id'],
                                         object_ids=[self.catalog,self.document,self.state['root_id']]))
        working=Path(partial['working_directory']);(working/path).write_bytes(code)
        config=dict(platform=partial['platform'],cache_directory=str(self.cache.directory),ibcmd=self.compiler,
                    python=sys.executable,url='tcp://127.0.0.1:1542/fixture')
        for structural in (False,True):
            oid=self.document if structural else self.catalog
            if structural:
                document=coverage['objects'][self.document]['definition']['path']
                created=working/(document[:-4]+'/Ext/ObjectModule.bsl')
                created.parent.mkdir(parents=True,exist_ok=True);created.write_bytes(code)
                new_id=str(uuid.uuid4());name='PackedModule';q=export.Q
                wrapper=E.Element(q+'MetaDataObject',version='2.21')
                module=E.SubElement(wrapper,q+'CommonModule',uuid=new_id)
                properties=E.SubElement(module,q+'Properties')
                for prop,value in [('Name',name),('Synonym',None),('Comment',None),('Global','false'),
                        ('ClientManagedApplication','false'),('Server','true'),('ExternalConnection','false'),
                        ('ClientOrdinaryApplication','false'),('ServerCall','false'),('Privileged','false'),('ReturnValuesReuse','DontUse')]:
                    E.SubElement(properties,q+prop).text=value
                module_path=working/'CommonModules'/name
                source=module_path/'Ext/Module.bsl';source.parent.mkdir(parents=True);source.write_bytes(code)
                module_path.with_suffix('.xml').write_bytes(E.tostring(wrapper,encoding='utf-8'))
                root_path=working/'Configuration.xml';raw=root_path.read_text(encoding='utf-8-sig')
                tree,scopes=xml_namespaces.parse(raw);children=tree[0].find(q+'ChildObjects')
                E.SubElement(children,q+'CommonModule').text=name
                order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
                children[:]=sorted(children,key=lambda item:order.index(item.tag.removeprefix(q)))
                root_path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
            output=self.work/('structural-packet' if structural else 'partial-packet');output.mkdir()
            result=agent_partial.prepare(dict(directory=str(working),output_directory=str(output)),config,partial,self.read)
            self.assertTrue(result['has_changes'])
            self.assertEqual(result['plan']['kind'],'partial-structure-preparation' if structural else 'partial-preparation')
            artifact=commit_artifacts.artifact(output)
            self.check_package(output,dict(artifact['packet'],baseline_update=artifact['baseline_update']),oid)
            if structural:
                self.assertEqual(artifact['packet']['new_ids'],[new_id])
                self.check_package(output,dict(artifact['packet'],baseline_update=artifact['baseline_update']),new_id)


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.work=Path(self.temp.name);self.cache=self.work/'.crs-cache'
        self.fixture=Path(__file__).with_name('fixtures')/'ibcmd_document'
        request=json.loads((self.fixture/'request.json').read_text(encoding='utf-8'))['request']
        root,objects,_=repository_cache.inventory(request['context'])
        self.state=dict(generation='f'*32,root_id=root,objects=objects,platform=request['platform'],
                        repository_id='77777777-7777-4777-8777-777777777777',
                        repository_version='55555555-5555-4555-8555-555555555555')
        self.cf=self.cache/'generations'/self.state['generation']/'base.cf'
        self.cf.parent.mkdir(parents=True);self.cf.write_bytes(b'placeholder')
        self.exe=self.work/'compiler.exe';self.exe.write_bytes(b'placeholder')
        self.request=dict(cache_directory=str(self.cache),generation=self.state['generation'],executable=str(self.exe))

    def initialize(self,native_image=None,**extra):
        def execute(compiler,*args):
            self.assertEqual(args[:2],('cf','export'))
            loaded.assert_not_called()  # The decoded image must not coexist with ibcmd.
            shutil.copytree(self.fixture/'baseline',args[3])
            return dict(ok=True)
        with cached_image(self.state,native_image or {},self.cf) as loaded, \
             mock.patch.object(baseline.ibcmd_backend.Compiler,'execute',autospec=True,side_effect=execute):
            return baseline.initialize(dict(self.request,**extra))

    @unittest.skipUnless(shutil.which('git'), 'Git is required')
    def test_promote_real_partial_tree_and_reopen_sqlite_after_publication(self):
        from crs_tools.workspace import baseline_completion as completion, git_baseline, environment_snapshot
        from crs_tools.cache import baseline_state
        from crs_tools.exports import xml_inventory
        from crs_tools.workspace.git_repository import Git

        cache = repository_cache.Cache(self.cache)
        state = dict(self.state, entries={oid:'f'*64 for oid in self.state['objects']},
                     cf_sha256=None, shared_generation='b'*32)
        folder = self.work/'src'/'cf'
        shutil.copytree(self.fixture/'baseline',folder)
        _,files,records,_ = export.inventory(folder)
        info = (folder/'ConfigDumpInfo.xml').read_bytes()
        (folder/'ConfigDumpInfo.xml').unlink()
        del files['ConfigDumpInfo.xml']
        rows = {k:dict(bytes=len(v),sha256=repository_cache.digest(v)) for k,v in files.items()}
        definitions = {oid:{k:r[k] for k in ('path','name','kind')} for oid,r in records.items()}
        data = xml_inventory.complete(state,rows,definitions,{})
        data['cache_index_sha256'] = 'f'*64
        git = Git(self.work/'xml.git','storage/test')
        git.initialize()
        component = git_baseline.component(profile='main',endpoint='tcp://localhost/main',number=7,
                          binding=state,directory=folder,files=rows,coverage='partial')
        start = environment_snapshot.publish(git,'test',[component],expected=None)
        meta = environment_snapshot.read_snapshot(git,start,'test')['src/cf']
        link = dict(directory=str(git.directory), environment='test',commit=start,
                    tree=meta['tree'],index_sha256=meta['index_sha256'])
        basis = dict(schema=1,kind='partial',git_xml=link,baseline_id='1'*32,file_count=len(files),
                     cache_generation=state['generation'],cf_sha256=None,**self.state,**baseline_state.git_layout())
        baseline_state.activate(cache,baseline_state.git_pointer(basis))
        settings = dict(environment_sync=dict(environment='test',git_directory=git.directory,
                        source_directory=folder.parent),shared_native_directory=self.work/'pool')
        session = mock.Mock()
        store = mock.Mock()
        store.reader.side_effect = lambda state:nullcontext(None)
        pointer = self.cache/'baseline.json'
        original = pointer.read_bytes()
        with mock.patch.object(cache,'load_index',return_value=state), \
                mock.patch.object(cache,'index_checksum',return_value='f'*64), \
                mock.patch.object(completion.partial_baseline,'verify',return_value=data), \
                mock.patch.object(completion.shared_native,'SharedCache',return_value=store), \
                mock.patch.object(completion.complete_delta,'exporter',return_value=self.exe), \
                mock.patch.object(completion.platform_export,'loaded',side_effect=lambda *a:nullcontext(session)):
            session.inventory.side_effect = lambda out:(out/'ConfigDumpInfo.xml').write_bytes(
                info.replace(b'configVersion="',b'configVersion="0',1))
            with self.assertRaisesRegex(ValueError,'XML versions'):
                completion.promote(cache,basis,settings,mock.Mock())
            self.assertEqual(pointer.read_bytes(),original)
            self.assertEqual(git.head(),start)
            session.inventory.side_effect = lambda out:(out/'ConfigDumpInfo.xml').write_bytes(info)
            result = completion.promote(cache,basis,settings,mock.Mock())
        session.dump.assert_not_called()
        session.objects.assert_not_called()
        self.assertEqual(git.head(),start)
        current = baseline_state.header(self.cache)
        self.assertEqual(current['kind'],'complete')
        self.assertEqual(current['baseline_id'],result['baseline_id'])
        tree = git_baseline.Source(current)
        self.assertEqual(tree.changed(meta['tree']),{'ConfigDumpInfo.xml'})
        self.assertEqual(tree.blob('ConfigDumpInfo.xml'),info)
        self.assertEqual(baseline.complete_inventory(self.cache/'baselines'/current['baseline_id'],current,audit=True),
                         tree.inventory())

    def test_initialize_without_git_and_read_frozen_basis(self):
        result=self.initialize();loaded=baseline.read(self.cache)
        self.assertEqual(loaded,result)
        self.assertEqual(export.inventory(result['working_directory'])[1],export.inventory(result['baseline_directory'])[1])
        self.assertFalse((self.cache/'xml.git').exists())
        file=next((Path(result['working_directory'])/'Catalogs').glob('*.xml'))
        file.write_bytes(file.read_bytes()+b'\n')
        self.assertEqual(baseline.read(self.cache),result)

    def test_platform_export_still_requires_matching_dump_versions_before_publication(self):
        def export_platform(cf, xml, tool, timeout):
            self.assertEqual(cf, self.cf)
            shutil.copytree(self.fixture/'baseline',xml)
            info=xml/'ConfigDumpInfo.xml'
            contents=info.read_text(encoding='utf-8-sig')
            info.write_text(contents.replace('configVersion="','configVersion="0',1),encoding='utf-8')
        with cached_image(self.state,{},self.cf), \
             mock.patch.object(baseline.platform_export,'export',side_effect=export_platform), \
             mock.patch.object(baseline.ibcmd_backend,'Compiler') as compiler:
            with self.assertRaisesRegex(ValueError,'XML versions'):
                baseline.initialize(dict(self.request,cf_exporter='ibcmd.exe'))
            compiler.assert_not_called()
        self.assertFalse((self.cache/'baseline.json').exists())
        self.assertTrue(self.cf.is_file())

    def test_full_export_inventory_includes_restored_settings(self):
        files = export.ExportFiles(self.work, {'settings':(3, 'obsolete')})
        files['settings'] = b'updated'
        self.assertEqual(baseline._file_rows(files),
                         {'settings':dict(bytes=7, sha256=hashlib.sha256(b'updated').hexdigest())})

    @unittest.skipUnless(shutil.which('git'), 'Git is required')
    def test_managed_complete_git_baseline_pins_without_xml_copy(self):
        from crs_tools.workspace import git_baseline
        from crs_tools.workspace import environment_snapshot as snapshot
        from crs_tools.workspace import rlm_workspace
        from crs_tools.workspace.git_repository import Git
        git = Git(self.work/'xml.git', 'storage/test')
        settings = dict(git_directory=str(git.directory), environment='test')
        self.state['cf_sha256'] = repository_cache.cf_digest(self.cf)
        result = self.initialize(workspace_layout='git', working_directory=None, git_export=settings)
        self.assertNotIn('manifest_file', result)
        self.assertEqual(baseline.header(self.cache), result)
        folder = self.cache/'baselines'/result['baseline_id']
        self.assertFalse(folder.exists())
        self.assertEqual(baseline.read(self.cache), baseline.locate(self.cache, result))
        files, _ = rlm_workspace._inventory(folder, result)
        source = git_baseline.component(profile='main', endpoint='tcp://localhost:1542/example', number=1,
                                    binding=result, directory=git_baseline.Source(result),
                                    files=files, coverage='complete')
        commit = snapshot.publish(git, 'test', [source], expected=None)
        row = snapshot.read_snapshot(git, commit, 'test')['src/cf']
        baseline_publication.pin_git(self.cache, baseline.header(self.cache), git, 'test', commit, row)
        pinned = baseline.read(self.cache)
        self.assertEqual(pinned['git_xml']['commit'], commit)
        self.assertFalse(folder.exists())
        self.assertEqual(git_baseline.Source(pinned).blob('Configuration.xml'),
                         (self.fixture/'baseline/Configuration.xml').read_bytes())
        with self.assertRaisesRegex(ValueError, 'modified'):
            baseline.verify_xml(folder, dict(pinned, xml_fingerprint='0'*64))

    def test_complete_git_baseline_keeps_only_the_frozen_tree(self):
        result = self.initialize(workspace_layout='git', working_directory=None)
        self.assertIsNone(result['working_directory'])
        self.assertEqual(result['workspace_layout'], 'git')
        self.assertFalse((self.cache/'workspaces').exists())
        self.assertEqual(baseline.read(self.cache), result)
        self.assertTrue((Path(result['baseline_directory'])/'Configuration.xml').is_file())

    def test_existing_current_xml_preserved_and_old_basis_survives_reinitialize(self):
        working=self.work/'existing';shutil.copytree(self.fixture/'baseline',working)
        file=next((working/'Catalogs').glob('*.xml'));file.write_bytes(file.read_bytes()+b'\n')
        original=export.inventory(working)[1]
        first=self.initialize(working_directory=str(working));second=self.initialize(working_directory=str(working))
        self.assertFalse(second['working_directory_created'])
        self.assertEqual(export.inventory(working)[1],original)
        self.assertNotEqual(first['baseline_id'],second['baseline_id'])
        self.assertTrue(Path(first['manifest_file']).is_file())
        self.assertEqual(baseline.read(self.cache)['baseline_id'],second['baseline_id'])

    def test_foreign_versions_fail_without_replacing_active_baseline(self):
        first=self.initialize();pointer=(self.cache/'baseline.json').read_bytes()
        working=Path(first['working_directory']);path=working/'ConfigDumpInfo.xml'
        path.write_text(path.read_text(encoding='utf-8-sig').replace('configVersion="','configVersion="f',1),encoding='utf-8')
        with self.assertRaises(ValueError):self.initialize(working_directory=str(working))
        self.assertEqual((self.cache/'baseline.json').read_bytes(),pointer)
        self.assertEqual(baseline.read(self.cache)['baseline_id'],first['baseline_id'])

    def test_tampering_and_missing_initialization_have_clear_errors(self):
        with self.assertRaisesRegex(ValueError,'Initialize'):baseline.read(self.cache)
        first=self.initialize();file=next((Path(first['baseline_directory'])/'Catalogs').glob('*.xml'))
        file.write_bytes(file.read_bytes()+b'\n')
        with self.assertRaisesRegex(ValueError,'modified'):baseline.read(self.cache)

    def test_implicit_basis_requires_its_working_directory(self):
        result=self.initialize()
        loaded=baseline.run(dict(mode='read',cache_directory=str(self.cache),working_directory=result['working_directory']))
        self.assertEqual(loaded['baseline_id'],result['baseline_id'])
        with self.assertRaisesRegex(ValueError,'working_directory'):
            baseline.run(dict(mode='read',cache_directory=str(self.cache),working_directory=str(self.work/'unrelated')))

    def test_failed_export_and_stale_generation_leave_active_pointer(self):
        self.initialize();pointer=(self.cache/'baseline.json').read_bytes()
        with mock.patch.object(baseline.ibcmd_backend.Compiler,'__enter__',side_effect=ValueError('compiler failed')):
            with self.assertRaisesRegex(ValueError,'compiler failed'):self.initialize()
        with self.assertRaisesRegex(ValueError,'Cache changed'):self.initialize(generation='a'*32)
        self.assertEqual((self.cache/'baseline.json').read_bytes(),pointer)

    def test_unrepresented_native_stream_does_not_publish_a_new_baseline(self):
        first=self.initialize();pointer=(self.cache/'baseline.json').read_bytes()
        working=export.inventory(first['working_directory'])[1]
        with self.assertRaisesRegex(ValueError,'Unmapped nonempty native stream'):
            self.initialize(native_image={self.state['root_id']+'.future':b'unrepresented content'})
        self.assertEqual((self.cache/'baseline.json').read_bytes(),pointer)
        self.assertEqual(export.inventory(first['working_directory'])[1],working)


class PromotionTests(unittest.TestCase):
    setUp=BaselineTests.setUp
    initialize=BaselineTests.initialize
    def prepare_receipt(self,use_git=False,source_branch=None):
        self.first=self.initialize();self.working=Path(self.first['working_directory'])
        self.images={oid:('body '+oid).encode() for oid in self.state['objects']}
        for row in self.state['objects'].values():
            for name in row['externals']:self.images[name]=('stream '+name).encode()
        request=json.loads((self.fixture/'request.json').read_text(encoding='utf-8'))['request']
        objects=repository_cache.inventory(request['context'])[2]
        self.oid=next(oid for oid,row in export.inventory(self.working)[2].items() if row['kind']=='Document')
        docs=copy.deepcopy(objects[self.oid]);self.version='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
        docs[0][8]=s.atom(base64.b64encode(uuid.UUID(self.version).bytes_le+bytes(4)).decode())
        refs=docs[0][11]
        for i in range(2,len(refs),2):refs[i]=s.atom(base64.b64encode(uuid.UUID(s.val(refs[i])).bytes_le+bytes(4)).decode())
        file=next((self.working/'Documents').glob('*.xml'))
        file.write_bytes(file.read_bytes().replace(b'<Comment/>',b'<Comment>Submitted</Comment>'))
        self.submitted=export.inventory(self.working)[1]
        self.payload=b'compiled packet'
        req=dict(baseline_update=dict(cache_directory=str(self.cache),baseline_id=self.first['baseline_id'],generation=self.state['generation'],use_git=use_git),
                 repository_version=self.state['repository_version'],directory=str(self.working),target_fingerprint=export.fingerprint(self.submitted),
                 compiler=dict(executable=str(self.exe)))
        if source_branch is not None:req['baseline_update']['source_branch']=source_branch
        with cached_image(self.state,self.images,self.cf):
            self.receipt=baseline.register(req,{self.oid:ObjectContent(docs,b'submitted body',[],[])},self.payload)
        self.after=copy.deepcopy(self.state);self.after.update(generation='e'*32,repository_version='bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb')
        self.after['objects'][self.oid]['local']=self.version
        self.after_image=dict(self.images);self.after_image[self.oid]=b'submitted body'
        self.after_cf=self.cache/'generations'/self.after['generation']/'base.cf';self.after_cf.parent.mkdir();self.after_cf.write_bytes(b'new CF')
        self.promote=dict(self.receipt,generation=self.after['generation'],packet=base64.b64encode(self.payload).decode())

    def advance(self,*,packet_sha256=None,**extra):
        def execute(compiler,*args):
            shutil.copytree(self.fixture/'baseline',args[3])
            path=Path(args[3])/'ConfigDumpInfo.xml';tree=E.parse(path)
            versions=expected_versions(self.after)
            for node in tree.getroot().iter(export.D+'Metadata'):
                if node.get('configVersion') is not None:node.set('configVersion',versions[node.get('id')])
            tree.write(path,encoding='utf-8',xml_declaration=True)
            return dict(ok=True)
        with cached_image(self.after,self.after_image,self.after_cf), \
             mock.patch.object(baseline.ibcmd_backend.Compiler,'execute',autospec=True,side_effect=execute):
            request=dict(self.promote,**extra)
            if packet_sha256 is not None:request.pop('packet')
            return baseline.advance(request,packet_sha256=packet_sha256)

    def test_promotion_with_verified_packet_digest_still_checks_receipt(self):
        self.prepare_receipt()
        with self.assertRaisesRegex(ValueError,'Packet differs from commit receipt'):
            self.advance(packet_sha256='0'*64)
        self.assertTrue(self.advance(packet_sha256=repository_cache.digest(self.payload))['updated'])

    def test_promotion_preserves_submitted_xml_and_later_working_edits(self):
        self.prepare_receipt()
        file=next((self.working/'Documents').glob('*.xml'));file.write_bytes(file.read_bytes()+b'<!-- next edit -->')
        working=export.inventory(self.working)[1];result=self.advance()
        self.assertTrue(result['updated']);self.assertNotEqual(result['baseline_id'],self.first['baseline_id'])
        files=export.inventory(result['baseline_directory'])[1]
        self.assertEqual({k:v for k,v in files.items() if k!='ConfigDumpInfo.xml'},{k:v for k,v in self.submitted.items() if k!='ConfigDumpInfo.xml'})
        self.assertEqual(baseline.version_map(files),expected_versions(self.after))
        self.assertEqual(export.inventory(self.working)[1],working)
        self.assertEqual(self.advance()['baseline_id'],result['baseline_id'])

    def test_git_records_the_confirmed_put_and_retries_do_not_duplicate_it(self):
        if shutil.which('git') is None:self.skipTest('Git is required')
        from crs_tools.workspace import xml_git
        self.prepare_receipt(use_git=True);result=self.advance()
        git=xml_git.Git(result['git_directory'])
        self.assertEqual(git.head(),result['repository_commit'])
        self.assertEqual(git.history(self.after)[1],{self.after['repository_version']:result['repository_commit']})
        self.assertEqual(self.advance()['repository_commit'],result['repository_commit'])
        self.assertEqual(git.execute('rev-list','--count',git.source_ref).stdout.strip(),b'1')

    def test_custom_git_branch_survives_receipt_and_baseline_promotion(self):
        if shutil.which('git') is None:self.skipTest('Git is required')
        from crs_tools.workspace import xml_git
        self.prepare_receipt(use_git=True,source_branch='refs/heads/storage/incoming')
        receipt=json.loads((self.cache/'pending'/self.promote['receipt_id']/'receipt.json').read_text(encoding='utf-8'))
        self.assertEqual(receipt['source_branch'],'storage/incoming')
        result=self.advance();self.assertEqual(result['source_branch'],'storage/incoming')
        git=xml_git.Git(result['git_directory'],'storage/incoming')
        self.assertEqual(git.head(),result['repository_commit'])
        self.assertIsNone(xml_git.Git(result['git_directory']).head())
        self.assertEqual(self.advance()['repository_commit'],result['repository_commit'])

    def test_git_failure_keeps_old_basis_and_can_be_retried(self):
        if shutil.which('git') is None:self.skipTest('Git is required')
        from crs_tools.workspace import xml_git
        self.prepare_receipt(use_git=True);pointer=(self.cache/'baseline.json').read_bytes()
        with mock.patch.object(xml_git.Git,'commit',side_effect=ValueError('Git unavailable')):
            with self.assertRaisesRegex(ValueError,'Git unavailable'):self.advance()
        self.assertEqual((self.cache/'baseline.json').read_bytes(),pointer)
        self.assertTrue(self.advance()['updated'])

    def test_interruption_after_git_commit_reuses_it_on_retry(self):
        if shutil.which('git') is None:self.skipTest('Git is required')
        from crs_tools.workspace import xml_git
        self.prepare_receipt(use_git=True);pointer=(self.cache/'baseline.json').read_bytes()
        with mock.patch.object(baseline_publication, 'publish',side_effect=OSError('pointer write failed')):
            with self.assertRaisesRegex(OSError,'pointer write failed'):self.advance()
        git=xml_git.Git(self.cache/'xml.git');head=git.head()
        self.assertIsNotNone(head);self.assertEqual((self.cache/'baseline.json').read_bytes(),pointer)
        result=self.advance()
        self.assertEqual(result['repository_commit'],head)
        self.assertEqual(git.execute('rev-list','--count',git.source_ref).stdout.strip(),b'1')

    def test_receipt_excludes_removed_objects_and_all_their_streams(self):
        self.prepare_receipt()
        _,_,records,_=export.inventory(self.working)
        record=next(r for r in records.values() if r['kind']=='Constant');removed=record['id']
        (self.working/record['path']).unlink()
        path=self.working/'Configuration.xml';tree=E.parse(path);children=tree.getroot()[0].find(export.Q+'ChildObjects')
        children.remove(next(n for n in children if n.tag==export.Q+'Constant'));tree.write(path,encoding='utf-8')
        self.state['objects'][removed]['externals']={removed+'.0':self.version};self.images[removed+'.0']=b'removed stream'
        req=dict(baseline_update=dict(cache_directory=str(self.cache),baseline_id=self.first['baseline_id'],generation=self.state['generation']),
                 repository_version=self.state['repository_version'],directory=str(self.working),target_fingerprint=export.fingerprint(export.inventory(self.working)[1]),compiler=dict(executable=str(self.exe)))
        with cached_image(self.state,self.images,self.cf):
            result=baseline.register(req,{},b'deletion packet',{removed})
        receipt=json.loads((self.cache/'pending'/result['receipt_id']/'receipt.json').read_text(encoding='utf-8'))
        self.assertNotIn(removed,receipt['expected_objects']);self.assertNotIn(removed,receipt['expected_entries']);self.assertNotIn(removed+'.0',receipt['expected_entries'])
        self.assertEqual(baseline.read(self.cache)['baseline_id'],self.first['baseline_id'])

    def test_receipt_registers_new_object_identity_and_compiled_module(self):
        self.prepare_receipt();new='cccccccc-cccc-4ccc-8ccc-cccccccccccc'
        records=export.inventory(self.working)[2];source=next(r for r in records.values() if r['kind']=='Catalog')
        text=(self.working/source['path']).read_text(encoding='utf-8-sig').replace(source['id'],new).replace(source['name'],'ReceiptExtra')
        path=self.working/'Catalogs/ReceiptExtra.xml';path.write_text(text,encoding='utf-8')
        root=self.working/'Configuration.xml';tree=E.parse(root);E.SubElement(tree.getroot()[0].find(export.Q+'ChildObjects'),export.Q+'Catalog').text='ReceiptExtra';tree.write(root,encoding='utf-8')
        source_request=json.loads((self.fixture/'request.json').read_text(encoding='utf-8'))['request']
        docs=copy.deepcopy(repository_cache.inventory(source_request['context'])[2][source['id']])
        encoded=base64.b64encode(uuid.UUID(self.version).bytes_le+bytes(4)).decode()
        docs[0][0]=s.atom(6);docs[0][1]=s.atom(new);docs[0][7]=docs[0][8]=s.atom(encoded);docs[0][9]=s.atom('ReceiptExtra',True)
        name=new+'.0';docs[0][11]=[s.atom(1),s.atom(name,True),s.atom(encoded)]
        req=dict(baseline_update=dict(cache_directory=str(self.cache),baseline_id=self.first['baseline_id'],generation=self.state['generation']),
                 repository_version=self.state['repository_version'],directory=str(self.working),target_fingerprint=export.fingerprint(export.inventory(self.working)[1]),compiler=dict(executable=str(self.exe)))
        with cached_image(self.state,self.images,self.cf):
            entry=ObjectContent(docs,b'new object',[(name,s.compress(b'new module'))],[],
                                ((name,repository_cache.digest(b'new module')),))
            result=baseline.register(req,{new:entry},b'creation packet')
        receipt=json.loads((self.cache/'pending'/result['receipt_id']/'receipt.json').read_text(encoding='utf-8'))
        self.assertEqual(receipt['expected_objects'][new]['local'],self.version)
        self.assertEqual(receipt['expected_objects'][new]['parent_id'],self.state['root_id'])
        self.assertEqual(receipt['expected_entries'][name],repository_cache.digest(b'new module'))
        self.assertEqual(baseline.read(self.cache)['baseline_id'],self.first['baseline_id'])

    def test_unconfirmed_mismatched_or_concurrent_versions_do_not_advance(self):
        self.prepare_receipt();pointer=(self.cache/'baseline.json').read_bytes()
        self.after['repository_version']=self.state['repository_version']
        with self.assertRaisesRegex(ValueError,'not confirmed'):self.advance()
        self.after['repository_version']='bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
        self.after_image[self.oid]=b'different server content'
        with self.assertRaisesRegex(ValueError,'differ'):self.advance()
        self.after_image[self.oid]=b'submitted body'
        other=next(oid for oid in self.after['objects'] if oid!=self.oid);self.after['objects'][other]['local']=self.version
        with self.assertRaisesRegex(ValueError,'differ'):self.advance()
        self.assertEqual((self.cache/'baseline.json').read_bytes(),pointer)

    def test_tampered_receipt_packet_failed_export_and_superseded_basis_are_safe(self):
        self.prepare_receipt();pointer=(self.cache/'baseline.json').read_bytes()
        with self.assertRaisesRegex(ValueError,'checksum'):self.advance(receipt_sha256='bad')
        with self.assertRaisesRegex(ValueError,'Packet differs'):self.advance(packet=base64.b64encode(b'other').decode())
        with mock.patch.object(baseline.ibcmd_backend.Compiler,'__enter__',side_effect=ValueError('export failed')):
            with self.assertRaisesRegex(ValueError,'export failed'):self.advance()
        self.assertEqual((self.cache/'baseline.json').read_bytes(),pointer)
        newer=self.initialize()
        with self.assertRaisesRegex(ValueError,'Active baseline changed'):self.advance()
        self.assertEqual(baseline.read(self.cache)['baseline_id'],newer['baseline_id'])


if __name__=='__main__':unittest.main()
