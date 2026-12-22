"""Verify the Python collector's choice of bodies, streams and metadata names."""
import base64
from collections import Counter
from contextlib import nullcontext
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
from uuid import UUID
from xml.etree import ElementTree as E

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.repository import external_data
from crs_tools.formats import native_metadata as native
from crs_tools.formats.native_storage_file import FileStorage
from crs_tools.build import repository_xml_view as view
from crs_tools.repository import repository_metadata
from crs_tools.runtime import resource_limits as limits
from test_repository_cache import CHILD, ROOT, OLD, NEW, docs, snapshot
from test_repository_objects import Q, element
import test_agent_mcp as protocol


REFERENCE = str(UUID(int=1000))
FORM = str(UUID(int=1001))
UNRELATED = str(UUID(int=1002))


class Fixture:
    def __init__(self, path):
        self.work = Path(path)
        self.session = SimpleNamespace(platform='8.5.1.1529', alias='Lab', version=lambda: NEW)
        self.lookups = []
        self.reads = []
        self.graph_versions = []
        self.descriptors = {}
        self.metadata = {}
        self.current = NEW
        definitions = [(ROOT, native.ZERO), (CHILD, ROOT), (REFERENCE, ROOT), (FORM, CHILD), (UNRELATED, ROOT)]
        for oid, parent in definitions:
            row = docs(oid, parent, streams={oid + '.0': OLD})
            self.metadata[oid] = row
            self.descriptors[oid] = dict(id=oid, parent_id=parent, owner_id=native.ZERO,
                class_id=native.val(row[0][2]), name='Object', pos=0, version=1, own_version=1,
                original=UUID(OLD).bytes_le.hex() + '00000000', local=UUID(OLD).bytes_le.hex() + '00000000',
                deleted=False)

    def descriptions(self, object_ids=None, *, allow_missing=False):
        self.lookups.append(object_ids)
        wanted = self.descriptors.keys() if object_ids is None else object_ids
        return {oid: self.descriptors[oid] for oid in sorted(wanted) if oid in self.descriptors or not allow_missing}

    def pinned_descriptions(self, revision):
        self.check_version(revision)
        return nullcontext(self.descriptions)

    def read_snapshot(self, description, version, *, with_streams, stream_names=()):
        oid = description['id']
        self.reads.append((oid, version, with_streams))
        keep = {oid + '.0': b'Module'} if with_streams or stream_names else {}
        raw = native.decode_storage(snapshot(oid, self.metadata[oid], b'Body', keep))
        output = self.work / (oid + '.bin')
        output.write_bytes(raw)
        return external_data.VersionIndex(FileStorage(output))

    def check_version(self, expected):
        if expected != self.current:
            raise ValueError('Repository changed')

    def context_graph(self, version):
        self.graph_versions.append(version)
        return b'graph'

    def repository_id(self):
        return OLD


def plan(oid, platform, body, metadata, streams):
    if oid == CHILD:
        return dict(references=[REFERENCE], dependencies=[UNRELATED], collections=[dict(tag='Recalculation', ids=[FORM])])
    return dict(references=[], dependencies=[], collections=[])


class RepositoryXMLViewTests(unittest.TestCase):
    def test_addressed_batches_preserve_owner_projection_and_total_snapshot_budget(self):
        from crs_tools.repository.repository_connection import RepositorySession
        from crs_tools.repository.repository_objects import RepositoryObjects, SnapshotBatchTooLarge
        from test_repository_cache import joined_snapshots
        objects={ROOT:docs(ROOT,native.ZERO),CHILD:docs(CHILD,ROOT),REFERENCE:docs(REFERENCE,ROOT)}
        image={oid:b'identical packed body' for oid in objects}
        server=ReadRepository(objects,image)
        methods=('DevDepot_depotInfo','DevDepot_latestVerID','DevDepot_devObjectsStatistic',
                 'DevDepot_versionObjects','DevDepot_updateObjects')
        expected={oid:snapshot(oid,row,image[oid]) for oid,row in objects.items()}
        siblings=[CHILD,REFERENCE]
        with tempfile.TemporaryDirectory() as work, protocol.repository_socket(
                'tcp',dict.fromkeys(methods,server.reply)) as (url,calls):
            repo=RepositoryObjects(RepositorySession(url,None,'8.3.27.1936','fixture','',20),work)
            def read(ids):
                return repo.sources(dict(snapshot_ids=ids,streams=[],include_context=False,
                                         expected_repository_version=NEW))['snapshots']
            for ids in ([ROOT,*siblings],[*siblings,ROOT]):
                calls.clear()
                self.assertEqual(read(ids),expected)
                portions=[[row.find(Q+'first').get('value') for row in call.find(Q+'params/'+Q+'changes')]
                          for _,call,_ in calls if call.get('name')=='DevDepot_updateObjects']
                self.assertCountEqual(portions,[[ROOT],siblings])
                self.assertFalse(list(Path(work).rglob('*.bin')))
            # The first snapshot fits. Reject the next before loading its whole file.
            budget=max(len(base64.b64decode(value)) for value in expected.values())
            original=Path.read_bytes
            with limits.scope(dict(storage_bytes=budget)), mock.patch.object(
                    Path,'read_bytes',autospec=True,side_effect=original) as reads:
                with self.assertRaises(SnapshotBatchTooLarge):
                    read([ROOT,CHILD])
                self.assertEqual(reads.call_count,1)
            self.assertFalse(list(Path(work).rglob('*.bin')))
            group=[expected[key] for key in siblings]
            budget=len(base64.b64decode(joined_snapshots(group)))
            self.assertLess(budget,sum(len(base64.b64decode(value)) for value in group))
            with limits.scope(dict(storage_bytes=budget)), self.assertRaises(SnapshotBatchTooLarge):
                read(siblings)
            self.assertFalse(list(Path(work).rglob('*.bin')))

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.export = self.enter_patch(mock.patch.object(view.object_xml_changes, 'export', return_value={'Object.xml': b'xml'}))
        self.enter_patch(mock.patch.object(view.object_xml_changes, 'snapshot_context', side_effect=plan))

    def enter_patch(self, patch):
        value = patch.start()
        self.addCleanup(patch.stop)
        return value

    def test_scoped_read_reads_only_target_streams_and_preserves_child_names(self):
        repository = Fixture(self.path)
        reading = view.RepositoryXMLView(repository, dict(object_id=CHILD, scoped=True))
        output = reading.read('ibcmd')
        self.assertEqual(output['representation']['status'], 'available')
        self.assertEqual({oid: streams for oid, _, streams in repository.reads},
                         {CHILD: True, REFERENCE: False, ROOT: False})
        self.assertEqual({version for _, version, _ in repository.reads}, {NEW})
        inputs = self.export.call_args.args[2]
        self.assertIn(FORM, inputs['descriptions'])
        self.assertEqual(set(inputs['_native_input']['image']), {CHILD, CHILD + '.0', REFERENCE, ROOT})
        self.assertTrue(self.export.call_args.kwargs['verify_form_owner'])
        sources = reading.sources()
        self.assertEqual((sources['repository_id'], sources['repository'], sources['repository_version']),
                         (OLD, 'Lab', NEW))
        self.assertEqual(len(sources['snapshots']), 3)
        self.assertEqual(sources['description'], output['description'])

    def test_ordinary_read_gets_stored_children_and_related_full_snapshots(self):
        repository = Fixture(self.path)
        reading = view.RepositoryXMLView(repository, dict(object_id=CHILD))
        self.assertEqual(reading.read('ibcmd')['representation']['status'], 'available')
        self.assertEqual({oid: streams for oid, _, streams in repository.reads},
                         {CHILD: True, FORM: True, REFERENCE: True, ROOT: True})
        self.assertEqual(repository.lookups, [None])
        self.assertFalse(self.export.call_args.kwargs['verify_form_owner'])

    def test_scoped_form_donor_requests_only_its_managed_stream_and_ancestor_bodies(self):
        repository=Fixture(self.path)
        from crs_tools.metadata import metadata_identifiers

        cls=metadata_identifiers.class_id('CatalogForm')
        repository.metadata[FORM][0][2]=native.atom(cls)
        repository.descriptors[FORM]['class_id']=cls
        with mock.patch.object(repository,'read_snapshot',wraps=repository.read_snapshot) as read:
            reading=view.RepositoryXMLView(repository,
                dict(object_id=FORM,scoped=True,managed_form_stream_only=True),sources_only=True)
        self.assertEqual(read.call_args_list[0].kwargs,dict(with_streams=False,stream_names=[FORM+'.0']))
        self.assertEqual([call.args[0]['id'] for call in read.call_args_list],[FORM,CHILD,ROOT])
        self.assertTrue(all(call.kwargs==dict(with_streams=False,stream_names=()) for call in read.call_args_list[1:]))
        self.assertFalse(repository.graph_versions)
        self.assertEqual(len(reading.sources()['snapshots']),3)

    def test_revision6_uses_temporary_compiler_uuids_and_keeps_native_tokens(self):
        repository = Fixture(self.path)
        name = CHILD+'.0'
        original, local, version = 'a1'*20, 'b1'*20, 'c1'*20
        header=repository.metadata[CHILD][0]
        header[0]=native.atom(6)

        def atom(value):
            return native.atom(base64.b64encode(bytes.fromhex(value)).decode('ascii'))

        header[7:9]=[atom(original),atom(local)]
        header[11][2]=atom(version)
        repository.descriptors[CHILD].update(original=original,local=local)
        reading=view.RepositoryXMLView(repository,dict(object_id=CHILD,scoped=True))
        result=reading.read('ibcmd')
        self.assertEqual(result['representation']['status'],'available')
        self.assertEqual(result['native']['after']['local'],local)
        self.assertEqual(result['native']['after']['externals'][0]['version'],version)
        inputs=self.export.call_args.args[2]['_native_input']
        row=inputs['versions'][CHILD]
        self.assertEqual(set(row['externals']),{name})
        self.assertEqual(row['local'],str(UUID(row['local'])))
        self.assertEqual(row['externals'][name],str(UUID(row['externals'][name])))
        self.assertEqual(inputs['versions'][ROOT]['local'],OLD)
        serialized=view.object_xml_changes.snapshot_rows(reading.sources()['snapshots'],CHILD)
        self.assertEqual(serialized['versions'][CHILD],row)
        self.assertEqual(repository_metadata.version_bytes(inputs['objects'][CHILD][0],8).hex(),local)
        header[11][2]=atom(version[:32]+'d2'*4)
        revised=view.object_xml_changes.compiler_record_versions(header)
        self.assertNotEqual(revised['externals'][name],row['externals'][name])
        with self.assertRaisesRegex(ValueError,'fields=11'):
            view.object_xml_changes.serialization_context.validate_metadata(inputs['objects'][CHILD][0],header,CHILD)

    def test_declaration_only_and_context_limits_preserve_result_contract(self):
        repository = Fixture(self.path)
        reading = view.RepositoryXMLView(repository, dict(object_id=CHILD, declaration_only=True))
        output = reading.read('ibcmd')
        self.assertNotIn('native', output)
        self.assertTrue(all(not streams for _, _, streams in repository.reads))
        self.assertTrue(self.export.call_args.kwargs['declaration_only'])
        self.export.reset_mock()
        with limits.scope(dict(read_context_bodies=1)):
            limited = view.RepositoryXMLView(Fixture(self.path), dict(object_id=CHILD, scoped=True))
            limited_result = limited.read('ibcmd')
        self.assertEqual(limited_result['representation']['status'], 'unavailable')
        self.assertIn('read_context_bodies', limited_result['representation']['reason'])
        self.assertIn('native', limited_result)
        self.export.assert_not_called()

    def test_graph_reads_only_selected_descriptors_and_rejects_version_change(self):
        repository = Fixture(self.path)
        candidates = [str(UUID(int=n)) for n in range(5000, 5260)]
        with mock.patch.object(view.object_xml_changes, 'snapshot_context',
                               return_value=dict(references=[], dependencies=candidates, collections=[])), \
                mock.patch.object(view.object_xml_changes, 'addressed_context',
                    return_value=dict(body_ids=[ROOT], descriptions=[repository.descriptors[ROOT]])) as resolve:
            reading = view.RepositoryXMLView(repository, dict(object_id=CHILD, scoped=True))
            self.assertEqual(repository.graph_versions, [NEW])
            self.assertEqual(repository.lookups, [{CHILD}, {ROOT}])
            self.assertEqual(set(reading.snapshots), {CHILD, ROOT})
            self.assertEqual(resolve.call_args.args[0], b'graph')
            repository.current = OLD
            with self.assertRaisesRegex(ValueError, 'Repository changed'):
                view.RepositoryXMLView(repository, dict(object_id=CHILD, scoped=True))
        self.export.assert_not_called()

    def test_scoped_context_larger_than_one_transport_batch(self):
        repository = Fixture(self.path)
        children = [str(UUID(int=n)) for n in range(5000, 5260)]
        for oid in children:
            repository.metadata[oid] = docs(oid, ROOT)
            repository.descriptors[oid] = dict(repository.descriptors[REFERENCE], id=oid)
        with limits.scope({}), mock.patch.object(limits, 'available_memory', return_value=2**30), \
                mock.patch.object(view.object_xml_changes, 'snapshot_context',
                                  return_value=dict(references=[], dependencies=children, collections=[])), \
                mock.patch.object(view.object_xml_changes, 'addressed_context',
                                  return_value=dict(body_ids=[ROOT, *children], descriptions=[])):
            reading = view.RepositoryXMLView(repository, dict(object_id=CHILD, scoped=True))
            self.assertEqual(len(reading.snapshots), 262)
            self.assertEqual(reading.read('ibcmd')['representation']['status'], 'available')
            self.assertEqual({version for _, version, _ in repository.reads}, {NEW})
            with limits.scope(dict(read_context_bodies=256)):
                limited = view.RepositoryXMLView(Fixture(self.path), dict(object_id=CHILD, scoped=True))
            self.assertEqual(limited.context_limit, 'read_context_bodies')

    def test_image_budget_returns_native_fallback(self):
        repository = Fixture(self.path)
        reading = view.RepositoryXMLView(repository, dict(object_id=CHILD, scoped=True))
        with limits.scope(dict(image_bytes=1)):
            result = reading.read('ibcmd')
        self.assertIn('native', result)
        self.assertEqual(result['representation']['status'], 'unavailable')
        self.export.assert_not_called()

    def test_compiler_failure_keeps_the_native_result(self):
        repository = Fixture(self.path)
        reading = view.RepositoryXMLView(repository, dict(object_id=CHILD, scoped=True))
        self.export.side_effect = RuntimeError('Compiler fixture failure')
        result = reading.read('ibcmd')
        self.assertIn('native', result)
        self.assertEqual(result['representation']['status'], 'unavailable')
        self.assertIn('Native contents are present', result['representation']['reason'])
        self.export.assert_called_once()


class ReadRepository:
    def __init__(self, objects, image, *, race=False, repository_id=OLD):
        self.objects, self.image = objects, image
        self.race = race
        self.version = NEW
        self.repository_id = repository_id
        self.snapshots = []
        self.descriptor_suffixes = {}

    def reply(self, call):
        from test_repository_cache import context, joined_snapshots

        method = call.get('name')
        root = E.Element(Q + 'call_return')
        params = call.find(Q + 'params')
        if method == 'DevDepot_depotInfo':
            element(root, 'ok', 'true')
            element(element(element(root, 'info'), 'info'), 'depotID', self.repository_id)
        elif method == 'DevDepot_latestVerID':
            element(root, 'verID', self.version)
        elif method == 'UserManager_depotUserByName':
            user = element(root, 'user')
            element(user, 'removed', 'false')
            info = element(user, 'info')
            element(info, 'id', REFERENCE)
            element(info, 'rights', '1')
        elif method == 'DevDepot_devObjectsStatistic':
            refs = {node.get('value') for node in params.find(Q + 'objRefs')}
            group = element(root, 'statMap')
            for oid in sorted(refs or self.objects.keys()):
                row = element(group, 'value')
                element(row, 'first', oid)
                element(element(row, 'second'), 'verNum', native.val(self.objects[oid][0][5]))
        elif method == 'DevDepot_versionObjects':
            version = params.find(Q + 'verNum').get('value')
            group = element(root, 'objects')
            for oid, (metadata, *_) in self.objects.items():
                if native.val(metadata[5]) != version:
                    continue
                row = element(group, 'value')
                element(row, 'first', oid)
                info = element(element(row, 'second'), 'info')
                identity = element(info, '_super')
                element(identity, 'id', oid)
                element(identity, 'classID', native.val(metadata[2]))
                for name, index in [('parentID', 3), ('ownerID', 4), ('verNum', 5), ('selfVerNum', 6),
                                    ('name', 9), ('pos', 10)]:
                    element(info, name, native.val(metadata[index]))
                element(info, 'removed', 'false')
                versions = element(info, 'version')
                for name, index in [('original', 7), ('local', 8)]:
                    token = repository_metadata.version_bytes(metadata,index).hex()
                    suffix = self.descriptor_suffixes.get((oid, name), token[32:])
                    element(versions, name, token[:32] + suffix)
        elif method == 'DevDepot_updateInfo':
            element(root, 'info')
            element(root, 'file').text = context(self.objects)
            if self.race:
                self.version = OLD
        elif method == 'DevDepot_updateObjects':
            pinned = params.find(Q + 'clientVerID').get('value')
            rows = params.findall(f'{Q}changes/{Q}value')
            snapshots = []
            for row in rows:
                oid = row.find(Q + 'first').get('value')
                names = [entry.get('value') for entry in row.findall(f'{Q}second/{Q}externals/{Q}value/{Q}first')]
                self.snapshots.append((pinned, oid, names))
                payload = {name: self.image[name] for name in names}
                snapshots.append(snapshot(oid, self.objects[oid], self.image[oid], payload))
            element(element(root, 'snapshots'), 'data').text = joined_snapshots(snapshots)
        else:
            raise AssertionError('Unexpected read RPC: ' + method)
        return 200, E.tostring(root, encoding='utf-8')


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class RepositoryVerifiedReadTests(unittest.TestCase):
    def call_mcp(self, runner, name, args):
        output = io.BytesIO()
        server = protocol.mcp.Server(runner, output)
        try:
            protocol.start(server)
            server.receive(protocol.request('tools/call', 2, name=name, arguments=dict(profile='lab', **args)))
        finally:
            server.pool.shutdown(wait=True)
        return json.loads(output.getvalue().splitlines()[-1])['result']['structuredContent']

    def test_grouped_and_individual_module_sources_give_identical_packets(self):
        from crs_tools.agent import cli
        from crs_tools.changes import packet_builder
        from test_object_lifecycle import ObjectLifecycleTests

        life=ObjectLifecycleTests()
        self.addCleanup(life.doCleanups)
        life.setUp()
        owner,key,path=life.metadata_module_group(root_edit=False,owner_edit=False,with_common=True)
        other='CommonModules/AddressedBatch/Ext/Module.bsl'
        repo=ReadRepository(life.case.objects,life.model.image)
        methods=('DevDepot_depotInfo','DevDepot_latestVerID','DevDepot_devObjectsStatistic',
                 'DevDepot_versionObjects','DevDepot_updateInfo','DevDepot_updateObjects')
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ,CRS_MCP_EMPTY_PASSWORD=''), \
                protocol.repository_socket('tcp',dict.fromkeys(methods,repo.reply)) as (url,calls):
            folder=Path(tmp)
            working=folder/'modules'
            for name in (path,other):
                target=working/name
                target.parent.mkdir(parents=True)
                target.write_bytes((life.working/name).read_bytes())
            config=protocol.connection_config(folder,url)
            doc=json.loads(config.read_bytes())
            doc['repositories']['lab']['platform']=life.request['platform']
            doc['runtime']['ibcmd']=life.request['executable']
            packets=[]
            original=packet_builder.content_version
            for limit in (1,16):
                calls.clear()
                output=folder/str(limit)
                request=cli.validate(dict(schema=1,action='changes.prepare',profile='lab',params=dict(
                    object_id=owner,expected_version=int(native.val(repo.objects[owner][0][5])),
                    directory=str(working),output_directory=str(output))))
                cfg=cli.configuration(config,'lab',request['action'],request['params'],document=doc)
                cfg['limits']=dict(read_context_bodies=limit)
                ids=iter(UUID(int=i) for i in range(1,10))
                with mock.patch.object(packet_builder,'content_version',side_effect=lambda raw:original(raw,next(ids))), \
                        mock.patch.object(packet_builder,'external_version',side_effect=lambda:next(ids).bytes_le+bytes(4)):
                    result=cli.run_configured(request,cfg)
                self.assertFalse(result['captured'] or result['committed'])
                packets.append((output/'packet.bin').read_bytes())
                selections=[{entry.get('value') for entry in call.findall(f'.//{Q}externals/{Q}value/{Q}first')}
                            for _,call,_ in calls if call.get('name')=='DevDepot_updateObjects']
                expected=[{key},{life.common_module_id+'.0'}]
                if limit>1:expected=[set.union(*expected)]
                self.assertCountEqual([row for row in selections if row],expected)
            self.assertEqual(*packets)

    def test_revision6_module_group_prepares_and_plans_with_full_versions(self):
        from crs_tools.changes import commit_artifacts
        from test_object_lifecycle import ObjectLifecycleTests
        from test_partial_structure_preparation import packet_objects

        life = ObjectLifecycleTests()
        life.setUp()
        self.addCleanup(life.doCleanups)
        catalog, object_key, object_name = life.metadata_module_group(root_edit=False,owner_edit=False,with_common=True)
        common = life.common_module_id
        bindings = {object_name:(catalog,object_key), 'CommonModules/AddressedBatch/Ext/Module.bsl':(common,common+'.0')}
        repository = ReadRepository(life.case.objects,life.model.image)
        atom=lambda value:native.atom(base64.b64encode(value).decode('ascii'))
        for oid,(header,*_) in repository.objects.items():
            header[0] = native.atom(6)
            header[7:9] = [atom(UUID(native.val(header[slot])).bytes_le+bytes([slot])*4) for slot in (7,8)]
            for slot in range(2,len(header[11]),2):
                name = native.val(header[11][slot-1])
                raw = repository.image[name] if name in repository.image else name.encode('ascii')
                header[11][slot] = atom(hashlib.sha1(native.compress(raw)).digest())
        methods = ('DevDepot_depotInfo','DevDepot_latestVerID','UserManager_depotUserByName',
                   'DevDepot_devObjectsStatistic','DevDepot_versionObjects','DevDepot_updateInfo','DevDepot_updateObjects')
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ,CRS_MCP_EMPTY_PASSWORD=''), \
                protocol.repository_socket('tcp',dict.fromkeys(methods,repository.reply)) as (url,calls):
            folder=Path(tmp);working=folder/'modules';output=folder/'prepared'
            for number,path in enumerate(bindings,1):
                target=working/path
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(f'Procedure Edited{number}()\nEndProcedure\n'.encode())
            config=protocol.connection_config(folder,url)
            profile=json.loads(config.read_text(encoding='utf-8'))
            profile['repositories']['lab']['platform']='8.3.27.1936'
            profile['runtime']['ibcmd']=os.environ['CRS_IBCMD_TEST_EXE']
            config.write_text(json.dumps(profile),encoding='utf-8')
            runner=protocol.mcp.CLIRunner(config,tmp)
            response=self.call_mcp(runner,'crs_changes_prepare',dict(object_id=catalog,
                expected_version=int(native.val(repository.objects[catalog][0][5])),directory=str(working),output_directory=str(output)))
            self.assertTrue(response['ok'],response)
            self.assertEqual(Counter(call.get('name') for _,call,_ in calls)['DevDepot_updateInfo'],1)
            self.assertEqual({name for _,_,names in repository.snapshots for name in names},{object_key,common+'.0'})
            groups=[{entry.get('value') for entry in call.findall(f'.//{Q}externals/{Q}value/{Q}first')}
                    for _,call,_ in calls if call.get('name')=='DevDepot_updateObjects']
            self.assertEqual([keys for keys in groups if keys],[{object_key,common+'.0'}])
            artifact=commit_artifacts.artifact(output)
            self.assertEqual(artifact['packet']['source_metadata_revision'],6)
            self.assertEqual({row['id'] for row in artifact['sources']},{catalog,common})
            for row in artifact['sources']:
                header=repository.objects[row['id']][0]
                for field,slot in [('original',7),('local',8)]:
                    self.assertEqual(row[field],repository_metadata.version_bytes(header,slot).hex())
            packet=base64.b64encode((output/'packet.bin').read_bytes()).decode()
            written=packet_objects(dict(data=packet))
            for oid,key in bindings.values():
                previous=repository_metadata.stream_versions(repository.objects[oid][0]);previous.pop(key)
                retained=repository_metadata.stream_versions(written[oid][0][0]);retained.pop(key)
                self.assertEqual(retained,previous)
            args=dict(prepared_directory=str(output),comment='Verify revision 6 modules')
            plan=self.call_mcp(runner,'crs_changes_plan',args)
            self.assertTrue(plan['ok'],plan)
            self.assertTrue(plan['result']['plan']['ready'],plan)
            repository.descriptor_suffixes[common,'local']='cafeface'
            changed=self.call_mcp(runner,'crs_changes_plan',args)
            self.assertTrue(changed['ok'],changed)
            self.assertFalse(changed['result']['plan']['ready'])
            self.assertEqual(changed['result']['plan']['conflicts'],[common])

            repository.descriptor_suffixes.clear()
            (working/object_name).unlink()
            removal=working/'Configuration.Resources.json'
            version=repository_metadata.stream_versions(repository.objects[catalog][0])[object_key]
            wrong=version[:-8]+('ab'*4 if not version.endswith('ab'*4) else 'cd'*4)
            removal_args=dict(object_id=catalog,expected_version=int(native.val(repository.objects[catalog][0][5])),
                              directory=str(working),output_directory=str(folder/'removed'))
            removal.write_text(json.dumps(dict(schema=1,remove={object_name:wrong})),encoding='utf-8')
            stale=self.call_mcp(runner,'crs_changes_prepare',removal_args)
            self.assertFalse(stale['ok'],stale)
            self.assertIn('Module stream version changed',stale['error']['message'])
            self.assertFalse((folder/'removed'/'packet.bin').exists())
            removal.write_text(json.dumps(dict(schema=1,remove={object_name:version})),encoding='utf-8')
            removal_args['output_directory']=str(folder/'remove-ready')
            ready=self.call_mcp(runner,'crs_changes_prepare',removal_args)
            self.assertTrue(ready['ok'],ready)
            packet=base64.b64encode((folder/'remove-ready'/'packet.bin').read_bytes()).decode()
            written=packet_objects(dict(data=packet))
            self.assertNotIn(object_key,repository_metadata.stream_versions(written[catalog][0][0]))
            self.assertEqual(set(written[common][2]),{common+'.0'})

    def test_prepare_multiple_form_modules_keeps_full_source_versions(self):
        from crs_tools.changes import commit_artifacts
        from crs_tools.metadata.forms import native_form_reader
        from crs_tools.changes import partial_form_files
        from test_object_lifecycle import ObjectLifecycleTests
        from test_partial_structure_preparation import packet_objects

        life = ObjectLifecycleTests()
        life.setUp()
        self.addCleanup(life.doCleanups)
        first, first_xml = life.add_form('ModuleFirst')
        second, second_xml = life.add_form('ModuleSecond')
        unchanged, third_xml = life.add_form('ModuleUnchanged')
        life.promote_locally(life.prepare())
        repository = ReadRepository(life.case.objects, life.model.image)
        repository.descriptor_suffixes.update({
            (first, 'original'): '11223344', (first, 'local'): '55667788',
            (second, 'original'): '12345678', (second, 'local'): '87654321',
        })
        methods = ('DevDepot_depotInfo', 'DevDepot_latestVerID', 'UserManager_depotUserByName', 'DevDepot_devObjectsStatistic',
                   'DevDepot_versionObjects', 'DevDepot_updateInfo', 'DevDepot_updateObjects')
        targets = {first: b'Procedure First()\nEndProcedure\n',
                   second: b'Procedure Second()\nEndProcedure\n', unchanged: b''}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''), \
                protocol.repository_socket('tcp', dict.fromkeys(methods, repository.reply)) as (url, calls):
            folder = Path(tmp)
            working = folder/'modules'
            paths = {}
            for oid, source in ((first, first_xml), (second, second_xml), (unchanged, third_xml)):
                path = source.relative_to(life.working).with_suffix('')/'Ext/Form/Module.bsl'
                (working/path).parent.mkdir(parents=True)
                (working/path).write_bytes(targets[oid])
                paths[oid] = path.as_posix()
            config = protocol.connection_config(folder, url)
            profile = json.loads(config.read_text(encoding='utf-8'))
            profile['runtime']['ibcmd'] = os.environ['CRS_IBCMD_TEST_EXE']
            config.write_text(json.dumps(profile), encoding='utf-8')
            runner = protocol.mcp.CLIRunner(config, tmp)
            args = dict(object_id=first, expected_version=int(native.val(life.case.objects[first][0][5])),
                        directory=str(working))
            output = folder/'prepared'
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(args, output_directory=str(output)))
            self.assertTrue(response['ok'], response)
            result = response['result']
            self.assertFalse(result['captured'] or result['committed'])
            self.assertEqual(result['plan']['changed_files'], sorted((paths[first], paths[second])))
            self.assertEqual({name for _, _, names in repository.snapshots for name in names},
                             {oid+'.0' for oid in targets})
            self.assertEqual(Counter(call.get('name') for _, call, _ in calls)['DevDepot_updateInfo'], 1)
            artifact = commit_artifacts.artifact(output)
            self.assertEqual({row['id'] for row in artifact['sources']}, {first, second})
            for row in artifact['sources']:
                for field in ('original', 'local'):
                    self.assertTrue(row[field].endswith(repository.descriptor_suffixes[row['id'], field]), row)
            packet = base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
            sent = packet_objects(dict(data=packet))
            self.assertEqual(set(sent), {first, second})
            for oid, (_, body, streams) in sent.items():
                key = oid+'.0'
                self.assertEqual(body, life.model.image[oid])
                self.assertEqual(set(streams), {key})
                self.assertEqual(native.val(native_form_reader.bundle(life.model.image[key])[2]), '')
                partial_form_files.verify_module_only(life.model.image[key], streams[key], paths[oid], targets[oid])

            plan_args = dict(prepared_directory=str(output), comment='Verify two form modules')
            plan = self.call_mcp(runner, 'crs_changes_plan', plan_args)
            self.assertTrue(plan['ok'], plan)
            self.assertTrue(plan['result']['plan']['ready'], plan)
            self.assertEqual({row['id'] for row in plan['result']['plan']['captures']}, {first, second})
            repository.descriptor_suffixes[second, 'local'] = '01010101'
            stale = self.call_mcp(runner, 'crs_changes_plan', plan_args)
            self.assertTrue(stale['ok'], stale)
            self.assertFalse(stale['result']['plan']['ready'])
            self.assertEqual(stale['result']['plan']['conflicts'], [second])

            (working/paths[first]).unlink()
            failed = folder/'unbound'
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(args, output_directory=str(failed)))
            self.assertFalse(response['ok'], response)
            self.assertEqual(response['error']['code'], 'preparation_conflict')
            self.assertFalse((failed/'packet.bin').exists())

    def test_prepare_form_and_standalone_modules_in_one_packet(self):
        from crs_tools.changes import commit_artifacts
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.changes import partial_form_files
        from crs_tools.changes.module_commit import default_module_companions, module_companions, source_text
        from test_module_commit import native_module
        from test_object_lifecycle import ObjectLifecycleTests
        from test_partial_structure_preparation import packet_objects
        from crs_tools.changes.xml_compare import file_equal

        life = ObjectLifecycleTests()
        life.setUp()
        self.addCleanup(life.doCleanups)
        catalog, object_key, object_name = life.metadata_module_group(root_edit=False, owner_edit=False, with_common=True)
        root = life.oid
        common = life.common_module_id
        form, declaration = life.add_form('MixedModulesForm')
        manager_name = str(Path(object_name).with_name('ManagerModule.bsl').as_posix())
        root_name = 'Ext/SessionModule.bsl'
        for path in (manager_name, root_name):
            target = life.working/path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b'Procedure BeforeChange()\nEndProcedure\n')
        life.promote_locally(life.prepare())
        documents = native.Parser(life.model.image[root].decode('utf-8-sig')).documents()
        feature = native_configuration_reader.contained_objects(
            documents, root, life.request['platform'])[native_configuration_reader.ROOT_FEATURE_CLASS]
        bindings = {
            object_name: (catalog, object_key),
            manager_name: (catalog, catalog+'.3'),
            'CommonModules/AddressedBatch/Ext/Module.bsl': (common, common+'.0'),
            declaration.relative_to(life.working).with_suffix('').as_posix()+'/Ext/Form/Module.bsl': (form, form+'.0'),
            root_name: (root, feature+'.7'),
        }
        custom_info = b'\xef\xbb\xbf{3,1,0,"original-mixed-info",0}'
        life.model.image[object_key] = native_module(source_text(life.model.image[object_key]), info=custom_info)
        manager_key = bindings[manager_name][1]
        life.model.image[manager_key] = source_text(life.model.image[manager_key]).encode('utf-8-sig')
        repository = ReadRepository(life.case.objects, life.model.image)
        for oid in (form, catalog, common, root):
            repository.descriptor_suffixes[oid, 'local'] = '12345678'
        methods = ('DevDepot_depotInfo', 'DevDepot_latestVerID', 'UserManager_depotUserByName',
                   'DevDepot_devObjectsStatistic', 'DevDepot_versionObjects', 'DevDepot_updateInfo', 'DevDepot_updateObjects')
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''), \
                protocol.repository_socket('tcp', dict.fromkeys(methods, repository.reply)) as (url, calls):
            folder = Path(tmp)
            working = folder/'modules'
            targets = {}
            for index, path in enumerate(bindings, 1):
                target = working/path
                target.parent.mkdir(parents=True, exist_ok=True)
                targets[path] = b'' if path==manager_name else f'Procedure Mixed{index}()\nEndProcedure\n'.encode()
                target.write_bytes(targets[path])
            config = protocol.connection_config(folder, url)
            profile = json.loads(config.read_text(encoding='utf-8'))
            profile['runtime']['ibcmd'] = os.environ['CRS_IBCMD_TEST_EXE']
            config.write_text(json.dumps(profile), encoding='utf-8')
            runner = protocol.mcp.CLIRunner(config, tmp)
            output = folder/'prepared'
            args = dict(object_id=form, expected_version=int(native.val(life.case.objects[form][0][5])),
                        directory=str(working), output_directory=str(output))
            response = self.call_mcp(runner, 'crs_changes_prepare', args)
            self.assertTrue(response['ok'], response)
            result = response['result']
            self.assertFalse(result['captured'] or result['committed'])
            self.assertEqual(result['plan']['changed_files'], sorted(bindings))
            self.assertEqual({name for _, _, names in repository.snapshots for name in names},
                             {key for _, key in bindings.values()})
            self.assertEqual(Counter(call.get('name') for _, call, _ in calls)['DevDepot_updateInfo'], 1)
            artifact = commit_artifacts.artifact(output)
            self.assertEqual({row['id'] for row in artifact['sources']}, {form, catalog, common, root})
            self.assertTrue(all(row['local'].endswith('12345678') for row in artifact['sources']))
            stored = base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
            sent = packet_objects(dict(data=stored))
            self.assertEqual(set(sent), {form, catalog, common, root})
            for oid, (_, body, streams) in sent.items():
                self.assertEqual(body, life.model.image[oid])
                self.assertEqual(set(streams), {key for owner, key in bindings.values() if owner==oid})
            for path, (oid, key) in bindings.items():
                before, after = life.model.image[key], sent[oid][2][key]
                if oid==form:
                    partial_form_files.verify_module_only(before, after, path, targets[path])
                else:
                    self.assertTrue(file_equal(path, source_text(after).encode(), targets[path]))
                    if path==manager_name:
                        self.assertTrue(default_module_companions(module_companions(after)))
                    else:
                        self.assertEqual(module_companions(after), module_companions(before))
            plan = self.call_mcp(runner, 'crs_changes_plan', dict(
                prepared_directory=str(output), comment='Verify mixed modules'))
            self.assertTrue(plan['ok'], plan)
            self.assertTrue(plan['result']['plan']['ready'], plan)
            self.assertEqual({row['id'] for row in plan['result']['plan']['captures']}, set(sent))
            repository.image[object_key] = b'protected module'
            failed = folder/'protected'
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(args, output_directory=str(failed)))
            self.assertFalse(response['ok'], response)
            self.assertIn('Protected or unsupported source module representation', response['error']['message'])
            self.assertFalse((failed/'packet.bin').exists())

    def test_prepare_inline_command_module_keeps_owner_and_sibling(self):
        from crs_tools.changes import commit_artifacts
        from crs_tools.changes import module_commit
        from crs_tools.changes import partial_form_files
        from crs_tools.changes import serialization_context
        from test_object_lifecycle import ObjectLifecycleTests
        from test_partial_structure_preparation import packet_objects
        from crs_tools.changes.xml_compare import file_equal

        life = ObjectLifecycleTests()
        life.setUp()
        self.addCleanup(life.doCleanups)
        owner = life.oid
        form, declaration = life.add_form('WithInlineModule')
        life.promote_locally(life.prepare())
        definition = E.fromstring((life.working/life.model.name).read_bytes())[0]
        q = life.model.inline.q
        commands = {node.findtext(q+'Properties/'+q+'Name'): node.get('uuid')
                    for node in definition.findall(q+'ChildObjects/'+q+'Command')}
        command = 'CRSAPI_EmbeddedCommand'
        key = commands[command]+'.2'
        sibling = commands['CRSAPI_NeighborCommand']+'.2'
        sibling_version = serialization_context.external_versions(life.case.objects[owner][0][11])[sibling]
        repository = ReadRepository(life.case.objects, life.model.image)
        repository.descriptor_suffixes[owner, 'original'] = '88776655'
        methods = ('DevDepot_depotInfo', 'DevDepot_latestVerID', 'UserManager_depotUserByName',
                   'DevDepot_devObjectsStatistic', 'DevDepot_versionObjects', 'DevDepot_updateInfo', 'DevDepot_updateObjects')
        path = life.model.name.removesuffix('.xml')+'/Commands/'+command+'/Ext/CommandModule.bsl'
        form_path = declaration.relative_to(life.working).with_suffix('').as_posix()+'/Ext/Form/Module.bsl'
        files = {path: b'Procedure EditedCommand()\nEndProcedure\n',
                 form_path: b'Procedure EditedForm()\nEndProcedure\n'}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''), \
                protocol.repository_socket('tcp', dict.fromkeys(methods, repository.reply)) as (url, calls):
            folder = Path(tmp)
            working = folder/'modules'
            for name, raw in files.items():
                target = working/name
                target.parent.mkdir(parents=True)
                target.write_bytes(raw)
            config = protocol.connection_config(folder, url)
            profile = json.loads(config.read_text(encoding='utf-8'))
            profile['runtime']['ibcmd'] = os.environ['CRS_IBCMD_TEST_EXE']
            config.write_text(json.dumps(profile), encoding='utf-8')
            runner = protocol.mcp.CLIRunner(config, tmp)
            output = folder/'prepared'
            args = dict(object_id=owner, expected_version=int(native.val(life.case.objects[owner][0][5])),
                        directory=str(working), output_directory=str(output))
            response = self.call_mcp(runner, 'crs_changes_prepare', args)
            self.assertTrue(response['ok'], response)
            result = response['result']
            self.assertFalse(result['captured'] or result['committed'])
            self.assertEqual(result['plan']['changed_files'], sorted(files))
            self.assertEqual({name for _, _, names in repository.snapshots for name in names}, {key, form+'.0'})
            self.assertEqual(Counter(call.get('name') for _, call, _ in calls)['DevDepot_updateInfo'], 1)
            artifact = commit_artifacts.artifact(output)
            self.assertEqual({row['id'] for row in artifact['sources']}, {owner, form})
            saved_owner = next(row for row in artifact['sources'] if row['id']==owner)
            self.assertTrue(saved_owner['original'].endswith('88776655'))
            proof = next(row for row in artifact['packet']['verification'] if row['id']==owner)
            self.assertIn(dict(name=sibling, version=(UUID(sibling_version).bytes_le+bytes(4)).hex()), proof['streams'])
            stored = base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
            sent = packet_objects(dict(data=stored))
            self.assertEqual(set(sent), {owner, form})
            self.assertEqual(sent[owner][1], life.model.image[owner])
            self.assertEqual(set(sent[owner][2]), {key})
            raw = sent[owner][2][key]
            self.assertTrue(file_equal(path, module_commit.source_text(raw).encode(), files[path]))
            self.assertEqual(module_commit.module_companions(raw), module_commit.module_companions(life.model.image[key]))
            partial_form_files.verify_module_only(life.model.image[form+'.0'], sent[form][2][form+'.0'],
                                                 form_path, files[form_path])
            plan = self.call_mcp(runner, 'crs_changes_plan', dict(
                prepared_directory=str(output), comment='Verify inline command module'))
            self.assertTrue(plan['ok'], plan)
            self.assertTrue(plan['result']['plan']['ready'], plan)
            self.assertEqual({row['id'] for row in plan['result']['plan']['captures']}, {owner, form})

            unknown = working/path.replace(command, 'MissingCommand')
            unknown.parent.mkdir(parents=True)
            (working/path).rename(unknown)
            rejected = folder/'rejected'
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(args, output_directory=str(rejected)))
            self.assertFalse(response['ok'], response)
            self.assertIn('Unknown native inline command', response['error']['message'])
            self.assertFalse((rejected/'packet.bin').exists())

    def test_prepare_first_standalone_modules_with_existing_form(self):
        import copy
        from crs_tools.changes import commit_artifacts
        from crs_tools.changes import module_commit
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.changes import partial_form_files
        from crs_tools.changes import serialization_context
        from crs_tools.formats import xml_namespaces
        from test_object_lifecycle import ObjectLifecycleTests
        from test_partial_structure_preparation import packet_objects
        from crs_tools.changes.xml_compare import file_equal

        life = ObjectLifecycleTests()
        life.setUp()
        self.addCleanup(life.doCleanups)
        owner = life.oid
        root = native.val(life.case.objects[owner][0][3])
        catalog = life.working/life.model.name
        raw = catalog.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(raw)
        q = life.model.inline.q
        children = tree[0].find(q+'ChildObjects')
        commands = children.findall(q+'Command')
        command = copy.deepcopy(commands[0])
        command_id = str(UUID(int=6501))
        command.set('uuid', command_id)
        command.find(q+'Properties/'+q+'Name').text = 'FirstModuleCommand'
        children.append(command)
        catalog.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
        form, declaration = life.add_form('FirstStreamsForm')
        life.promote_locally(life.prepare())

        platform = life.request['platform']
        root_body = native.Parser(life.model.image[root].decode('utf-8-sig')).documents()
        feature = native_configuration_reader.contained_objects(
            root_body, root, platform)[native_configuration_reader.ROOT_FEATURE_CLASS]
        prefix = life.model.name.removesuffix('.xml')
        form_path = declaration.relative_to(life.working).with_suffix('').as_posix()+'/Ext/Form/Module.bsl'
        first = {
            prefix+'/Ext/ObjectModule.bsl': (owner, owner+'.0'),
            prefix+'/Commands/FirstModuleCommand/Ext/CommandModule.bsl': (owner, command_id+'.2'),
            'Ext/SessionModule.bsl': (root, feature+'.7'),
        }
        empty_path = prefix+'/Ext/ManagerModule.bsl'
        for oid, key in [*first.values(), (owner, owner+'.3')]:
            self.assertNotIn(key, life.model.image)
            self.assertNotIn(key, serialization_context.external_versions(life.case.objects[oid][0][11]))
        sibling = commands[0].get('uuid')+'.2'
        old_sibling = serialization_context.external_versions(life.case.objects[owner][0][11])[sibling]
        repository = ReadRepository(life.case.objects, life.model.image)
        repository.descriptor_suffixes[root, 'local'] = '57051369'
        methods = ('DevDepot_depotInfo', 'DevDepot_latestVerID', 'UserManager_depotUserByName',
                   'DevDepot_devObjectsStatistic', 'DevDepot_versionObjects', 'DevDepot_updateInfo', 'DevDepot_updateObjects')
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''), \
                protocol.repository_socket('tcp', dict.fromkeys(methods, repository.reply)) as (url, calls):
            folder = Path(tmp)
            working = folder/'modules'
            files = {path: f'Procedure FirstAddressed{index}()\nEndProcedure\n'.encode()
                     for index, path in enumerate((*first, form_path), 1)}
            files[empty_path] = b''
            for path, target in files.items():
                source = working/path
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_bytes(target)
            config = protocol.connection_config(folder, url)
            profile = json.loads(config.read_text(encoding='utf-8'))
            profile['runtime']['ibcmd'] = os.environ['CRS_IBCMD_TEST_EXE']
            config.write_text(json.dumps(profile), encoding='utf-8')
            runner = protocol.mcp.CLIRunner(config, tmp)
            output = folder/'prepared'
            args = dict(object_id=owner, expected_version=int(native.val(life.case.objects[owner][0][5])),
                        directory=str(working), output_directory=str(output))
            response = self.call_mcp(runner, 'crs_changes_prepare', args)
            self.assertTrue(response['ok'], response)
            result = response['result']
            self.assertFalse(result['captured'] or result['committed'])
            self.assertEqual({row['path']: row['action'] for row in result['files']},
                             {path: 'create' for path in (*first, form_path)})
            self.assertEqual({name for _, _, names in repository.snapshots for name in names}, {form+'.0'})
            self.assertEqual(Counter(call.get('name') for _, call, _ in calls)['DevDepot_updateInfo'], 1)
            artifact = commit_artifacts.artifact(output)
            source_root = next(row for row in artifact['sources'] if row['id']==root)
            self.assertTrue(source_root['local'].endswith('57051369'))
            self.assertEqual(artifact['packet']['new_ids'], [])
            stored = base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
            sent = packet_objects(dict(data=stored))
            self.assertEqual(set(sent), {owner, root, form})
            for oid, (docs, body, _) in sent.items():
                self.assertEqual(body, life.model.image[oid])
                self.assertEqual(native.render(docs[0][13]), native.render(life.case.objects[oid][0][13]))
            self.assertEqual(set(sent[owner][2]), {owner+'.0', command_id+'.2'})
            for path, (oid, key) in first.items():
                module = sent[oid][2][key]
                self.assertTrue(file_equal(path, module_commit.source_text(module).encode(), files[path]))
                self.assertTrue(module_commit.default_module_companions(module_commit.module_companions(module)))
            partial_form_files.verify_module_only(life.model.image[form+'.0'], sent[form][2][form+'.0'],
                                                 form_path, files[form_path])
            proof = next(row for row in artifact['packet']['verification'] if row['id']==owner)
            self.assertIn(dict(name=sibling, version=(UUID(old_sibling).bytes_le+bytes(4)).hex()), proof['streams'])
            self.assertNotIn(owner+'.3', {row['name'] for row in proof['streams']})
            plan = self.call_mcp(runner, 'crs_changes_plan', dict(
                prepared_directory=str(output), comment='Verify first addressed modules'))
            self.assertTrue(plan['ok'], plan)
            self.assertTrue(plan['result']['plan']['ready'], plan)
            self.assertEqual({row['id'] for row in plan['result']['plan']['captures']}, set(sent))

            for path in (*first, form_path):
                (working/path).unlink()
            noop = folder/'empty'
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(args, output_directory=str(noop)))
            self.assertTrue(response['ok'], response)
            self.assertFalse(response['result']['has_changes'])
            self.assertIsNone(response['result']['packet_file'])

            repository.objects[form][0][11] = [native.atom(0)]
            form_file = working/form_path
            form_file.write_bytes(files[form_path])
            failed = folder/'missing-layout'
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(args, object_id=form,
                expected_version=int(native.val(life.case.objects[form][0][5])), output_directory=str(failed)))
            self.assertFalse(response['ok'], response)
            self.assertIn('module slot cannot be bound', response['error']['message'])
            self.assertFalse((failed/'packet.bin').exists())

    def test_explicit_module_removal_shares_addressed_packet_with_form_edit(self):
        from crs_tools.changes import commit_artifacts
        from crs_tools.changes import partial_form_files
        from crs_tools.changes import serialization_context
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN
        from test_object_lifecycle import ObjectLifecycleTests
        from test_partial_structure_preparation import packet_objects

        life = ObjectLifecycleTests()
        life.setUp()
        self.addCleanup(life.doCleanups)
        owner, object_key, object_name = life.metadata_module_group(root_edit=False, owner_edit=False)
        form, declaration = life.add_form('WithRemovedModules')
        life.promote_locally(life.prepare())
        definition = E.fromstring((life.working/life.model.name).read_bytes())[0]
        q = life.model.inline.q
        commands = {node.findtext(q+'Properties/'+q+'Name'): node.get('uuid')
                    for node in definition.findall(q+'ChildObjects/'+q+'Command')}
        command = 'CRSAPI_EmbeddedCommand'
        command_key = commands[command]+'.2'
        sibling = commands['CRSAPI_NeighborCommand']+'.2'
        versions = serialization_context.external_versions(life.case.objects[owner][0][11])
        remove_key = life.model.name.removesuffix('.xml')+'/Commands/'+command+'/Ext/CommandModule.bsl'
        form_path = declaration.relative_to(life.working).with_suffix('').as_posix()+'/Ext/Form/Module.bsl'
        repository = ReadRepository(life.case.objects, life.model.image)
        methods = ('DevDepot_depotInfo', 'DevDepot_latestVerID', 'UserManager_depotUserByName',
                   'DevDepot_devObjectsStatistic', 'DevDepot_versionObjects', 'DevDepot_updateInfo', 'DevDepot_updateObjects')
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''), \
                protocol.repository_socket('tcp', dict.fromkeys(methods, repository.reply)) as (url, calls):
            folder = Path(tmp)
            working = folder/'modules'
            target = working/form_path
            target.parent.mkdir(parents=True)
            bsl = b'Procedure FormWithRemovedModules()\nEndProcedure\n'
            target.write_bytes(bsl)
            control = working/ROOT_RESOURCE_PLAN
            removed = {object_name: versions[object_key],
                       remove_key: (UUID(versions[command_key]).bytes_le+bytes(4)).hex()}
            control.write_text(json.dumps(dict(schema=1, remove=removed)), encoding='utf-8')
            config = protocol.connection_config(folder, url)
            profile = json.loads(config.read_text(encoding='utf-8'))
            profile['runtime']['ibcmd'] = os.environ['CRS_IBCMD_TEST_EXE']
            config.write_text(json.dumps(profile), encoding='utf-8')
            runner = protocol.mcp.CLIRunner(config, tmp)
            args = dict(object_id=owner, expected_version=int(native.val(life.case.objects[owner][0][5])),
                        directory=str(working))
            output = folder/'prepared'
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(args, output_directory=str(output)))
            self.assertTrue(response['ok'], response)
            result = response['result']
            self.assertFalse(result['captured'] or result['committed'])
            self.assertEqual({row['path']: row['action'] for row in result['files']},
                             {object_name: 'delete', remove_key: 'delete', form_path: 'create'})
            self.assertEqual(result['plan']['module_removals'],
                             {object_name: versions[object_key], remove_key: versions[command_key]})
            self.assertEqual({name for _, _, names in repository.snapshots for name in names},
                             {object_key, command_key, form+'.0'})
            self.assertEqual(Counter(call.get('name') for _, call, _ in calls)['DevDepot_updateInfo'], 1)
            artifact = commit_artifacts.artifact(output)
            self.assertEqual(artifact['packet']['removed_ids'], [])
            stored = base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
            sent = packet_objects(dict(data=stored))
            self.assertEqual(set(sent), {owner, form})
            selected = {owner, form}
            self.assertTrue(selected < life.case.objects.keys())
            self.assertEqual({row['id'] for row in artifact['packet']['requested']}, selected)
            self.assertEqual({row['id'] for row in artifact['packet']['descriptions']}, selected)
            graph_raw, _ = native.read_record(native.inflate(base64.b64decode(stored)[len(native.SERIALIZER):]), 0)
            graph, = native.Parser(graph_raw.decode('utf-8-sig')).documents()
            for section in (0, 3, 4):
                self.assertEqual(native.val(graph[section][0]), '2')
                self.assertEqual({native.val(key) for key in graph[section][1::2]}, selected)
            self.assertFalse(sent[owner][2])
            self.assertEqual(sent[owner][1], life.model.image[owner])
            self.assertEqual(native.render(sent[owner][0][0][13]), native.render(life.case.objects[owner][0][13]))
            proof = next(row for row in artifact['packet']['verification'] if row['id']==owner)
            self.assertIn(dict(name=sibling, version=(UUID(versions[sibling]).bytes_le+bytes(4)).hex()), proof['streams'])
            self.assertFalse({object_key, command_key} & {row['name'] for row in proof['streams']})
            partial_form_files.verify_module_only(life.model.image[form+'.0'], sent[form][2][form+'.0'], form_path, bsl)
            plan = self.call_mcp(runner, 'crs_changes_plan', dict(
                prepared_directory=str(output), comment='Verify explicit module removal'))
            self.assertTrue(plan['ok'], plan)
            self.assertTrue(plan['result']['plan']['ready'], plan)
            self.assertCountEqual(plan['result']['plan']['capture_ids'], selected)
            self.assertCountEqual([row['id'] for row in plan['result']['plan']['changes']], selected)

            control.write_text(json.dumps(dict(schema=1, remove={object_name: str(UUID(int=6601))})), encoding='utf-8')
            rejected = folder/'stale'
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(args, output_directory=str(rejected)))
            self.assertFalse(response['ok'], response)
            self.assertIn('Module stream version changed', response['error']['message'])
            self.assertFalse((rejected/'packet.bin').exists())

            control.write_text(json.dumps(dict(schema=1, remove=removed)), encoding='utf-8')
            competing = working/object_name
            competing.parent.mkdir(parents=True, exist_ok=True)
            competing.write_bytes(bsl)
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(args, output_directory=str(folder/'competing')))
            self.assertFalse(response['ok'], response)
            self.assertIn('competing BSL file', response['error']['message'])
            competing.unlink()
            target.unlink()

            repository.image[object_key] = b'protected module'
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(args, output_directory=str(folder/'opaque')))
            self.assertTrue(response['ok'], response)
            self.assertEqual(response['result']['plan']['deleted_files'], sorted(removed))

            form_version = serialization_context.external_versions(life.case.objects[form][0][11])[form+'.0']
            control.write_text(json.dumps(dict(schema=1, remove={form_path: form_version})), encoding='utf-8')
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(args, object_id=form,
                expected_version=int(native.val(life.case.objects[form][0][5])), output_directory=str(folder/'form')))
            self.assertFalse(response['ok'], response)
            self.assertIn('Embedded form module shares its layout stream', response['error']['message'])

    def test_addressed_xml_and_module_removals_share_one_verified_plan(self):
        from crs_tools.changes import commit_artifacts
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.exports import partial_baseline
        from crs_tools.changes import root_registration_edits
        from crs_tools.changes import serialization_context
        from crs_tools.formats import xml_namespaces
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN
        from test_object_lifecycle import ObjectLifecycleTests
        from test_partial_structure_preparation import packet_objects, source_docs

        life = ObjectLifecycleTests()
        life.setUp()
        self.addCleanup(life.doCleanups)
        catalog, object_key, object_name = life.metadata_module_group(root_edit=False, owner_edit=False, with_common=True)
        common = life.common_module_id
        common_key = common+'.0'
        common_name = 'CommonModules/AddressedBatch/Ext/Module.bsl'
        catalog_versions = serialization_context.external_versions(life.case.objects[catalog][0][11])
        common_versions = serialization_context.external_versions(life.case.objects[common][0][11])
        removed = {object_name: catalog_versions[object_key], common_name: common_versions[common_key]}
        before = (life.working/life.model.name).read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(before)
        q = life.model.inline.q
        properties = tree[0].find(q+'Properties')
        code = properties.find(q+'CodeLength')
        code.text = str(int(code.text)+1)
        properties.find(q+'Comment').text = 'Changed with explicit module removal'
        edited = xml_namespaces.render(tree, before, scopes)
        repository = ReadRepository(life.case.objects, life.model.image)
        repository.descriptor_suffixes[common, 'local'] = '13375577'
        methods = ('DevDepot_depotInfo', 'DevDepot_latestVerID', 'UserManager_depotUserByName',
                   'DevDepot_devObjectsStatistic', 'DevDepot_versionObjects', 'DevDepot_updateInfo', 'DevDepot_updateObjects')
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''), \
                protocol.repository_socket('tcp', dict.fromkeys(methods, repository.reply)) as (url, calls):
            folder = Path(tmp)
            working = folder/'changes'
            target = working/life.model.name
            target.parent.mkdir(parents=True)
            target.write_bytes(edited.encode())
            control = working/ROOT_RESOURCE_PLAN
            control.write_text(json.dumps(dict(schema=1, remove=removed)), encoding='utf-8')
            config = protocol.connection_config(folder, url)
            profile = json.loads(config.read_text(encoding='utf-8'))
            profile['runtime']['ibcmd'] = os.environ['CRS_IBCMD_TEST_EXE']
            config.write_text(json.dumps(profile), encoding='utf-8')
            runner = protocol.mcp.CLIRunner(config, tmp)
            args = dict(object_id=catalog, expected_version=int(native.val(life.case.objects[catalog][0][5])),
                        directory=str(working))
            output = folder/'prepared'
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(args, output_directory=str(output)))
            self.assertTrue(response['ok'], response)
            result = response['result']
            self.assertFalse(result['captured'] or result['committed'])
            self.assertEqual({row['path']: row['action'] for row in result['files']},
                             {life.model.name: 'modify', object_name: 'delete', common_name: 'delete'})
            self.assertEqual(result['plan']['module_removals'], removed)
            self.assertEqual({name for _, _, names in repository.snapshots for name in names}, {object_key, common_key})
            self.assertEqual(Counter(call.get('name') for _, call, _ in calls)['DevDepot_updateInfo'], 1)
            self.assertEqual(set(partial_baseline.scan(working)), {life.model.name, ROOT_RESOURCE_PLAN})
            artifact = commit_artifacts.artifact(output)
            common_source = next(row for row in artifact['sources'] if row['id']==common)
            self.assertTrue(common_source['local'].endswith('13375577'))
            stored = base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
            sent = packet_objects(dict(data=stored))
            self.assertEqual(set(sent), {catalog, common})
            self.assertEqual(sent[common][1], life.model.image[common])
            self.assertNotEqual(sent[catalog][1], life.model.image[catalog])
            for oid, versions, dropped in ((catalog, catalog_versions, object_key), (common, common_versions, common_key)):
                self.assertFalse(sent[oid][2])
                self.assertEqual(serialization_context.external_versions(source_docs(sent[oid][0])[0][11]),
                                 {key: version for key, version in versions.items() if key!=dropped})
            plan = self.call_mcp(runner, 'crs_changes_plan', dict(
                prepared_directory=str(output), comment='Verify XML and exact module removals'))
            self.assertTrue(plan['ok'], plan)
            self.assertTrue(plan['result']['plan']['ready'], plan)
            self.assertEqual({row['id'] for row in plan['result']['plan']['captures']}, set(sent))

            properties.find(q+'Name').text = 'RenamedWithExplicitRemoval'
            new_catalog = target.with_name('RenamedWithExplicitRemoval.xml')
            target.unlink()
            new_catalog.write_bytes(xml_namespaces.render(tree, before, scopes).encode())
            competing = new_catalog.with_suffix('')/'Ext/ObjectModule.bsl'
            competing.parent.mkdir(parents=True)
            competing.write_bytes(b'Procedure CompetingModule()\nEndProcedure\n')
            failed = folder/'conflict'
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(args, output_directory=str(failed)))
            self.assertFalse(response['ok'], response)
            self.assertIn('competing BSL file', response['error']['message'])
            self.assertFalse((failed/'packet.bin').exists())

            new_catalog.unlink()
            competing.unlink()
            configuration = (life.working/'Configuration.xml').read_text(encoding='utf-8-sig')
            root, root_scopes = xml_namespaces.parse(configuration)
            children = root[0].find(q+'ChildObjects')
            child, = [node for node in children.findall(q+'CommonModule') if node.text=='AddressedBatch']
            children.remove(child)
            (working/'Configuration.xml').write_bytes(xml_namespaces.render(root, configuration, root_scopes).encode())
            control.write_text(json.dumps(dict(schema=1, remove={common_name: common_versions[common_key]})), encoding='utf-8')
            root_id = root[0].get('uuid')
            deleted_owner = folder/'deleted-owner'
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(args, object_id=root_id,
                expected_version=int(native.val(life.case.objects[root_id][0][5])), output_directory=str(deleted_owner)))
            self.assertTrue(response['ok'], response)
            packet = commit_artifacts.artifact(deleted_owner)['packet']
            self.assertEqual(packet['removed_ids'], [common])
            self.assertEqual(packet['changed_ids'], [root_id])

            (working/'Configuration.xml').unlink()
            collections = working/root_registration_edits.PLAN_FILE
            native_root = native.Parser(life.model.image[root_id].decode('utf-8-sig')).documents()
            groups = native_configuration_reader.stored_collections(native_root, root_id, life.request['platform'])
            common_members = groups[root_registration_edits.classes()['CommonModule']]
            self.assertIn(common, common_members)
            control.write_text(json.dumps(dict(schema=1, remove={object_name: catalog_versions[object_key]})),
                               encoding='utf-8')
            root_args = dict(args, object_id=root_id, expected_version=int(native.val(life.case.objects[root_id][0][5])))
            for name, members, deleted in (('unchanged', common_members, []),
                                           ('updated', [oid for oid in common_members if oid != common], [common])):
                collections.write_text(json.dumps(dict(schema=1, collections={
                    'CommonModule': dict(before=common_members, after=members)})), encoding='utf-8')
                folder_plan = folder/('native-root-'+name)
                response = self.call_mcp(runner, 'crs_changes_prepare', dict(root_args, output_directory=str(folder_plan)))
                self.assertTrue(response['ok'], response)
                self.assertEqual(response['result']['plan']['module_removals'], {object_name: catalog_versions[object_key]})
                difference = response['result']['diff']
                self.assertNotIn('"DefaultRoles"', difference)
                if deleted:
                    self.assertIn('"CommonModule"', difference)
                packet = commit_artifacts.artifact(folder_plan)['packet']
                self.assertEqual(packet['removed_ids'], deleted)
                self.assertEqual(set(packet['changed_ids']), {catalog, root_id} if deleted else {catalog})
                plan = self.call_mcp(runner, 'crs_changes_plan', dict(
                    prepared_directory=str(folder_plan), comment='Verify native root and module removal'))
                self.assertTrue(plan['ok'], plan)
                self.assertTrue(plan['result']['plan']['ready'], plan)

            control.write_text(json.dumps(dict(schema=1, remove={
                object_name: str(UUID(int=999))})), encoding='utf-8')
            stale = folder/'stale-native-stream'
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(root_args, output_directory=str(stale)))
            self.assertFalse(response['ok'], response)
            self.assertIn('Module stream version changed', response['error']['message'])
            self.assertFalse((stale/'packet.bin').exists())

    def test_mixed_root_and_module_removals_reach_ready_mcp_plan(self):
        from crs_tools.changes import commit_artifacts
        from crs_tools.changes import partial_resource_files
        from crs_tools.changes import serialization_context
        from crs_tools.changes.standalone_exchange import PATH as standalone
        from test_object_lifecycle import ObjectLifecycleTests
        from test_partial_structure_preparation import packet_objects, source_docs

        life = ObjectLifecycleTests()
        life.setUp()
        self.addCleanup(life.doCleanups)
        owner, module_key, module = life.metadata_module_group(root_edit=False, owner_edit=False)
        life.root_source().unlink()
        root = life.oid
        root_versions = serialization_context.external_versions(life.case.objects[root][0][11])
        root_key, = [name for name in root_versions if name.endswith('.f')]
        module_versions = serialization_context.external_versions(life.case.objects[owner][0][11])
        remove = {standalone: root_versions[root_key], module: module_versions[module_key]}
        repository = ReadRepository(life.case.objects, life.model.image)
        methods = ('DevDepot_depotInfo', 'DevDepot_latestVerID', 'UserManager_depotUserByName',
                   'DevDepot_devObjectsStatistic', 'DevDepot_versionObjects', 'DevDepot_updateInfo', 'DevDepot_updateObjects')
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''), \
                protocol.repository_socket('tcp', dict.fromkeys(methods, repository.reply)) as (url, calls):
            folder = Path(tmp)
            working = folder/'changes'
            working.mkdir()
            control = working/partial_resource_files.ROOT_RESOURCE_PLAN
            control.write_text(json.dumps(dict(schema=1, remove=remove)), encoding='utf-8')
            config = protocol.connection_config(folder, url)
            profile = json.loads(config.read_text(encoding='utf-8'))
            profile['runtime']['ibcmd'] = os.environ['CRS_IBCMD_TEST_EXE']
            config.write_text(json.dumps(profile), encoding='utf-8')
            runner = protocol.mcp.CLIRunner(config, tmp)
            output = folder/'prepared'
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(
                object_id=root, expected_version=life.request['expected_version'],
                directory=str(working), output_directory=str(output)))
            self.assertTrue(response['ok'], response)
            result = response['result']
            self.assertFalse(result['captured'] or result['committed'])
            self.assertEqual(result['plan']['module_removals'], {module: remove[module]})
            self.assertEqual(result['plan']['root_resource_removals'], {standalone: remove[standalone]})
            self.assertEqual({row['path']: row['action'] for row in result['files']},
                             {module: 'delete', standalone: 'delete'})
            manifest = commit_artifacts.artifact(output)['packet']
            self.assertEqual(set(manifest['changed_ids']), {root, owner})
            packet = base64.b64encode(Path(result['packet_file']).read_bytes()).decode()
            for oid, (docs, body, payloads) in packet_objects(dict(data=packet)).items():
                versions, dropped = (root_versions, root_key) if oid == root else (module_versions, module_key)
                self.assertEqual(body, life.model.image[oid])
                self.assertFalse(payloads)
                self.assertEqual(serialization_context.external_versions(source_docs(docs)[0][11]),
                                 {key: version for key, version in versions.items() if key != dropped})
            plan = self.call_mcp(runner, 'crs_changes_plan', dict(
                prepared_directory=str(output), comment='Verify pinned native removals'))
            self.assertTrue(plan['ok'], plan)
            self.assertTrue(plan['result']['plan']['ready'], plan)
            self.assertEqual({row['id'] for row in plan['result']['plan']['captures']}, {root, owner})
            refused = folder/'wrong-anchor'
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(
                object_id=owner, expected_version=int(native.val(life.case.objects[owner][0][5])),
                directory=str(working), output_directory=str(refused)))
            self.assertFalse(response['ok'], response)
            self.assertIn('requires the selected configuration root', response['error']['message'])
            self.assertFalse((refused/'packet.bin').exists())
            self.assertEqual(set(call.get('name') for _, call, _ in calls), set(methods))

    def test_mcp_prepares_partial_workspace_with_root_and_module_removals(self):
        from crs_tools.repository import metadata_context
        from test_partial_structure_preparation import PartialStoredPreparationTests

        life = PartialStoredPreparationTests()
        life.setUp()
        self.addCleanup(life.doCleanups)
        case = life.case
        owner = case.ids['Catalog']
        declaration = case.materialize('Catalog')
        target = declaration.with_suffix('')/'Ext/ObjectModule.bsl'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b'// Initial module for MCP partial preparation\r\n')
        dto, compiled = life.prepare()
        life.advance(dto, compiled)
        page = 'Ext/HomePageWorkArea.xml'
        module = target.relative_to(case.working).as_posix()
        entries = case.coverage['entries']
        home, = [name for name, row in entries.items() if row['outputs']==[page]]
        stream = owner+'.0'
        remove = {page: entries[home]['version'], module: entries[stream]['version']}
        repository = ReadRepository(metadata_context.context_objects(case.data['context']), case.image,
                                    repository_id=case.data['repository_id'])
        repository.version = case.data['repository_version']
        self.check_removal_plan(case.work, case.cache, case.compiler, repository, case.coverage['root_id'],
                                owner, remove, page, module, {home, stream}, case.working)

    def test_mcp_prepares_complete_workspace_with_root_and_module_removals(self):
        from crs_tools.exports import configuration_export
        from crs_tools.changes import object_resources
        from test_configuration_commit import CompleteStandaloneTests

        life = CompleteStandaloneTests()
        life.setUp()
        self.addCleanup(life.doCleanups)
        module = life.catalog_path.with_suffix('')/'Ext/ObjectModule.bsl'
        module.parent.mkdir(parents=True, exist_ok=True)
        module.write_bytes(b'// Initial module for MCP complete preparation\r\n')
        life.prepare_and_advance(direct_cache=True)
        page = 'Ext/HomePageWorkArea.xml'
        module_path = module.relative_to(life.working).as_posix()
        routes=object_resources.routes(configuration_export.inventory(life.working)[2])
        home, = [name for name, row in routes.items() if row['path']==page]
        remove = {page: life.state['objects'][life.root]['externals'][home],
                  module_path: life.state['objects'][life.catalog]['externals'][life.catalog+'.0']}
        repository = ReadRepository(life.objects, life.image,repository_id=life.state['repository_id'])
        repository.version = life.state['repository_version']
        self.check_removal_plan(life.fixture.case.work, life.cache, life.executable, repository, life.root,
                                life.catalog, remove, page, module_path, {home, life.catalog+'.0'}, life.working)

    def check_removal_plan(self, folder, cache, compiler, repository, root, owner, remove, page, module, streams, working):
        from crs_tools.changes.partial_resource_files import ROOT_RESOURCE_PLAN
        methods = ('DevDepot_depotInfo', 'DevDepot_latestVerID', 'UserManager_depotUserByName',
                   'DevDepot_devObjectsStatistic', 'DevDepot_versionObjects', 'DevDepot_updateInfo', 'DevDepot_updateObjects')
        with mock.patch.dict(os.environ, CRS_MCP_EMPTY_PASSWORD=''), \
                protocol.repository_socket('tcp', dict.fromkeys(methods, repository.reply)) as (url, calls):
            config = protocol.connection_config(folder, url, cache_directory=str(cache.directory))
            profile = json.loads(config.read_text(encoding='utf-8'))
            profile['runtime']['ibcmd'] = compiler
            config.write_text(json.dumps(profile), encoding='utf-8')
            runner = protocol.mcp.CLIRunner(config, folder)
            output = folder/'prepared-removals'
            implicit = self.call_mcp(runner, 'crs_changes_prepare', dict(
                directory=str(working), output_directory=str(output)))
            self.assertFalse(implicit['ok'])
            self.assertIn('baseline_directory', implicit['error']['message'])
            self.assertFalse(calls)
            self.assertFalse(output.exists())
            selected = folder/'selected-removals'
            selected.mkdir()
            (selected/ROOT_RESOURCE_PLAN).write_text(json.dumps(dict(schema=1, remove=remove)), encoding='utf-8')
            response = self.call_mcp(runner, 'crs_changes_prepare', dict(
                object_id=root, expected_version=int(native.val(repository.objects[root][0][5])),
                directory=str(selected), output_directory=str(output)))
            self.assertTrue(response['ok'], response)
            result = response['result']
            self.assertTrue(result['has_changes'])
            self.assertFalse(result['captured'] or result['committed'] or result.get('baseline_update_planned'))
            self.assertEqual(result['plan']['module_removals'], {module: remove[module]})
            self.assertEqual(result['plan']['root_resource_removals'], {page: remove[page]})
            self.assertEqual({row['path'] for row in result['files'] if row['action']=='delete'}, set(remove))
            self.assertEqual({name for _, _, names in repository.snapshots for name in names}, streams)
            plan = self.call_mcp(runner, 'crs_changes_plan', dict(
                prepared_directory=str(output), comment='Verify pinned native removals'))
            self.assertTrue(plan['ok'], plan)
            self.assertTrue(plan['result']['plan']['ready'], plan)
            self.assertEqual({row['id'] for row in plan['result']['plan']['captures']}, {root, owner})
            self.assertTrue(set(call.get('name') for _, call, _ in calls) <= set(methods))

    def test_scoped_named_values_are_read_and_feed_addressed_preparation(self):
        import copy
        from crs_tools.changes import metadata_references
        from crs_tools.metadata import native_resource_references
        from crs_tools.formats import xml_namespaces
        from test_business_process_flowchart import BusinessProcessFlowchartTests
        from test_partial_structure_preparation import packet_objects
        from test_predefined_resources import PredefinedResourceTests

        fixture=PredefinedResourceTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.graph.predefined_cycle()
        life=fixture.life
        life.promote_locally(life.prepare())
        declaration_state=copy.deepcopy(life.case.objects),dict(life.model.image)
        (fixture.graph.paths['CycleB'].with_suffix('')/'Ext/Predefined.xml').unlink()
        fixture.form_files()
        route=BusinessProcessFlowchartTests()
        route.life=life
        route.create_files(fixture.base)
        provider,consumer=(fixture.graph.created[name] for name in ('CycleB','CycleA'))
        creation=life.prepare()
        self.assertIn(fixture.form_id,creation['new_ids'])
        self.assertNotIn(provider,packet_objects(creation))
        life.promote_locally(creation)
        stream=provider+'.1c'
        form_path=fixture.layout.relative_to(life.working).as_posix()
        route_path=route.relative_path.as_posix()
        declaration=fixture.graph.paths['CycleA'].relative_to(life.working).as_posix()
        methods=('DevDepot_depotInfo','DevDepot_latestVerID','DevDepot_devObjectsStatistic',
                 'DevDepot_versionObjects','DevDepot_updateInfo','DevDepot_updateObjects')
        cases=(('form',fixture.form_id,form_path,True,False,'.0'),
               ('route',route.process_id,route_path,True,False,'.7'),
               ('declaration',consumer,declaration,True,True,''),
               ('full-form',fixture.form_id,form_path,False,False,'.0'),
               ('full-route',route.process_id,route_path,False,False,'.7'),
               ('full-catalog',consumer,declaration,False,False,''),
               ('missing-item',fixture.form_id,form_path,True,False,'.0'))
        for label,oid,path,scoped,declaration_only,suffix in cases:
            with self.subTest(mode=label), tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ,CRS_MCP_EMPTY_PASSWORD=''):
                state=declaration_state if declaration_only else (life.case.objects,life.model.image)
                repository=ReadRepository(*state)
                if label=='missing-item':
                    original=state[1][stream]
                    invalid=original.replace(fixture.graph.predefined_id.encode(),str(UUID(int=1007)).encode())
                    self.assertNotEqual(original,invalid)
                    repository.image=dict(state[1],**{stream:invalid})
                with protocol.repository_socket('http',dict.fromkeys(methods,repository.reply)) as (url,calls):
                    config=protocol.connection_config(Path(tmp),url)
                    profile=json.loads(config.read_text(encoding='utf-8'))
                    profile['runtime']['ibcmd']=os.environ['CRS_IBCMD_TEST_EXE']
                    config.write_text(json.dumps(profile),encoding='utf-8')
                    runner=protocol.mcp.CLIRunner(config,tmp)
                    reply=self.call_mcp(runner,'crs_objects_read',dict(object_id=oid,format='xml',scoped=scoped,
                                                                      declaration_only=declaration_only))
                    self.assertTrue(reply['ok'],reply)
                    result=reply['result']
                    self.assertEqual(result['repository_version'],NEW)
                    self.assertEqual('native' in result,not declaration_only)
                    representation=result['representation']
                    if label=='missing-item':
                        self.assertEqual(representation['status'],'unavailable')
                        continue
                    self.assertEqual(representation['status'],'available',representation)
                    files={row['path']:row['text'] for row in representation['files']}
                    self.assertIn(path,files)
                    self.assertIn(route.ref,metadata_references.required(files[path]))
                    self.assertNotIn('Catalogs/CycleB/Ext/Predefined.xml',files)
                    self.assertEqual({version for version,_,_ in repository.snapshots},{NEW})
                    streams={name for _,_,names in repository.snapshots for name in names}
                    self.assertIn(stream,streams)
                    if scoped:
                        self.assertEqual(streams,{stream}|({oid+suffix} if suffix else set()))
                        self.assertEqual(Counter(call.get('name') for _,call,_ in calls)['DevDepot_updateInfo'],1)
                    if declaration_only:self.assertEqual(set(files),{path})
                    if label=='full-catalog':self.assertIn(form_path,files)
                    if label!='route':continue

                    directory=Path(tmp)/'working'
                    for name,text in files.items():
                        target=directory/name
                        target.parent.mkdir(parents=True,exist_ok=True)
                        target.write_bytes(text.encode())
                    target=directory/path
                    text=files[path]
                    tree,scopes=xml_namespaces.parse(text)
                    tree.find('{http://v8.1c.ru/8.3/xcf/scheme}GridHorizontalStep').text='30'
                    target.write_bytes(xml_namespaces.render(tree,text,scopes).encode())
                    response=self.call_mcp(runner,'crs_changes_prepare',dict(object_id=oid,
                        expected_version=result['description']['version'],directory=str(directory),
                        output_directory=str(Path(tmp)/'prepared')))
                    self.assertTrue(response['ok'],response)
                    prepared=response['result']
                    packet=Path(prepared['packet_file']).read_bytes()
                    sent=packet_objects(dict(data=base64.b64encode(packet).decode()))
                    self.assertEqual(set(sent),{oid})
                    self.assertEqual(set(sent[oid][2]),{oid+suffix})
                    self.assertEqual(native_resource_references.flowchart_links(sent[oid][2][oid+suffix]),
                                     native_resource_references.flowchart_links(life.model.image[oid+suffix]))
                    self.assertFalse(prepared['captured'] or prepared['committed'])

    def test_scoped_catalog_reads_its_files_and_child_bodies(self):
        from test_object_resources import ObjectResourceTests
        from test_owned_templates import OwnedTemplateTests

        fixture = ObjectResourceTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        catalog, _ = fixture.predefined_source()
        self.assertEqual(fixture.help_source(kind='Catalog', with_attachment=True), catalog)
        life = fixture.life
        form, _ = life.add_form('AddressedForm')
        definition = life.model.name
        templates = OwnedTemplateTests()
        templates.life = life
        template, _ = templates.write_template(life.working/definition, 'Catalog', 'TextDocument', b'Template contents')
        life.promote_locally(life.prepare())
        prefix = definition.removesuffix('.xml') + '/Ext/'
        expected_streams = {native.val(atom) for atom in life.case.objects[catalog][0][11][1::2]}
        self.assertTrue({catalog + '.1', catalog + '.1c'} <= expected_streams)
        methods = ('DevDepot_depotInfo', 'DevDepot_latestVerID', 'DevDepot_devObjectsStatistic',
                   'DevDepot_versionObjects', 'DevDepot_updateInfo', 'DevDepot_updateObjects')

        for mode in ('mcp', 'declaration', 'budget'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
                    os.environ, CRS_MCP_EMPTY_PASSWORD=''):
                repository = ReadRepository(life.case.objects, life.model.image)
                with protocol.repository_socket('http', dict.fromkeys(methods, repository.reply)) as (url, calls):
                    options = dict(limits=dict(read_context_bodies=2)) if mode == 'budget' else {}
                    config = protocol.connection_config(Path(tmp), url, **options)
                    profile = json.loads(config.read_text(encoding='utf-8'))
                    profile['runtime']['ibcmd'] = os.environ['CRS_IBCMD_TEST_EXE']
                    config.write_text(json.dumps(profile), encoding='utf-8')
                    runner = protocol.mcp.CLIRunner(config, tmp)
                    args = dict(object_id=catalog, format='xml', scoped=True, declaration_only=mode == 'declaration')
                    if mode == 'mcp':
                        reply = self.call_mcp(runner, 'crs_objects_read', args)
                    else:
                        reply = runner(dict(schema=1, action='objects.read', profile='lab', params=args))
                self.assertTrue(reply['ok'], reply)
                result = reply['result']
                representation = result['representation']
                self.assertEqual('native' in result, mode != 'declaration')
                self.assertEqual(result['repository_version'], NEW)
                self.assertEqual({version for version, _, _ in repository.snapshots}, {NEW})
                streams = {oid: set(names) for _, oid, names in repository.snapshots if names}
                self.assertEqual(streams, {} if mode == 'declaration' else {catalog: expected_streams})
                if mode == 'budget':
                    self.assertEqual(representation['status'], 'unavailable')
                    self.assertIn('read_context_bodies', representation['reason'])
                    self.assertLessEqual(len({oid for _, oid, _ in repository.snapshots}), 2)
                    continue
                self.assertEqual(representation['status'], 'available', representation)
                self.assertIn((NEW, form, []), repository.snapshots)
                self.assertIn((NEW, template, []), repository.snapshots)
                self.assertEqual(Counter(call.get('name') for _, call, _ in calls)['DevDepot_updateInfo'], 1)
                files = {row['path']: row for row in representation['files']}
                expected = {definition}
                if mode == 'mcp':
                    expected.update(prefix + name for name in ('Predefined.xml', 'Help.xml', 'Help/ru.html',
                                    'Help/_files/attachment.bin'))
                    expected.update(definition.removesuffix('.xml') + '/Commands/' + name + '/Ext/CommandModule.bsl'
                                    for name in ('CRSAPI_EmbeddedCommand', 'CRSAPI_NeighborCommand'))
                    self.assertEqual(base64.b64decode(files[prefix + 'Help/_files/attachment.bin']['data']),
                                     b'\x00\xffattachment data')
                self.assertEqual(set(files), expected)
                declaration = E.fromstring(files[definition]['text'])
                self.assertEqual(declaration.findtext('.//{*}ChildObjects/{*}Form'), 'AddressedForm')
                self.assertEqual(declaration.findtext('.//{*}ChildObjects/{*}Template'), 'OwnedTemplate')

    def assert_rights_only_preparation(self, runner, tmp, role, role_path, reading):
        from test_partial_structure_preparation import packet_objects
        from crs_tools.changes import role_rights_native

        self.assertTrue(reading['ok'], reading)
        path = role_path + '/Ext/Rights.xml'
        source = next(row['text'] for row in reading['result']['representation']['files'] if row['path'] == path)
        version = reading['result']['description']['version']
        for operation in ('unchanged', 'edit', 'wrong_owner', 'stale_version'):
            with self.subTest(operation=operation):
                working = Path(tmp) / (operation + '-working')
                selected = 'Roles/DifferentRole/Ext/Rights.xml' if operation == 'wrong_owner' else path
                file = working / selected
                file.parent.mkdir(parents=True)
                target = source if operation == 'unchanged' else source.replace(
                    '<setForNewObjects>false', '<setForNewObjects>true')
                file.write_bytes(target.encode())
                params = dict(
                    object_id=role, expected_version=version + (operation == 'stale_version'),
                    directory=str(working), output_directory=str(Path(tmp) / (operation + '-result')))
                if operation == 'edit':
                    reply = self.call_mcp(runner, 'crs_changes_prepare', params)
                else:
                    reply = runner(dict(schema=1, action='changes.prepare', profile='lab', params=params))
                self.assertEqual(list(working.rglob('*.xml')), [file])
                self.assertEqual(file.read_bytes(), target.encode())
                if operation in ('wrong_owner', 'stale_version'):
                    self.assertFalse(reply['ok'], reply)
                    continue
                self.assertTrue(reply['ok'], reply)
                prepared = reply['result']
                self.assertEqual(prepared['has_changes'], operation == 'edit')
                if operation == 'edit':
                    self.assertEqual(prepared['files'], [dict(path=path, action='modify')])
                    self.assertIn('<setForNewObjects>true', prepared['diff'])
                    packet = Path(prepared['packet_file']).read_bytes()
                    sent = packet_objects(dict(data=base64.b64encode(packet).decode()))
                    self.assertEqual(set(sent), {role})
                    self.assertEqual(set(sent[role][2]), {role + '.0'})
                    self.assertEqual(len(role_rights_native.file_references(sent[role][2][role + '.0'])), 2)

    def test_cli_and_mcp_read_and_prepare_role_rights(self):
        from test_object_resources import ObjectResourceTests
        from test_partial_structure_preparation import add_calculation_register

        fixture = ObjectResourceTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        life = fixture.life
        unrelated = life.oid
        target = 'CalculationRegister.FixtureCalculation'
        reference = target + '.Dimension.Key'
        role, rights = fixture.add_role(reference, 'View', 'false')
        register, plan, _ = add_calculation_register(life.working / 'Configuration.xml')
        restriction = (f'<object><name>{target}</name><right><name>Read</name><value>true</value>'
                       '<restrictionByCondition><field>Key</field><condition>TRUE</condition></restrictionByCondition>'
                       '</right></object>').encode()
        rights.write_bytes(rights.read_bytes().replace(b'</Rights>', restriction + b'</Rights>'))
        life.promote_locally(life.prepare())
        root = life.oid
        namespace = '{http://v8.1c.ru/8.2/roles}'
        role_path = 'Roles/AddressedReader'
        methods = ('DevDepot_depotInfo', 'DevDepot_latestVerID', 'DevDepot_devObjectsStatistic',
                   'DevDepot_versionObjects', 'DevDepot_updateInfo', 'DevDepot_updateObjects')

        for mode in ('cli', 'mcp', 'budget', 'race'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
                    os.environ, CRS_MCP_EMPTY_PASSWORD=''):
                repository = ReadRepository(life.case.objects, life.model.image, race=mode == 'race')
                with protocol.repository_socket('http', dict.fromkeys(methods, repository.reply)) as (url, calls):
                    options = dict(limits=dict(read_context_bodies=2)) if mode == 'budget' else {}
                    config = protocol.connection_config(Path(tmp), url, **options)
                    profile = json.loads(config.read_text(encoding='utf-8'))
                    profile['runtime']['ibcmd'] = os.environ['CRS_IBCMD_TEST_EXE']
                    config.write_text(json.dumps(profile), encoding='utf-8')
                    runner = protocol.mcp.CLIRunner(config, tmp)
                    args = dict(object_id=role, format='xml', scoped=mode != 'cli')
                    if mode == 'mcp':
                        reply = self.call_mcp(runner, 'crs_objects_read', args)
                    else:
                        reply = runner(dict(schema=1, action='objects.read', profile='lab', params=args))
                    observed = Counter(call.get('name') for _, call, _ in calls)
                    snapshots = repository.snapshots[:]
                    if mode == 'cli':
                        self.assert_rights_only_preparation(runner, tmp, role, role_path, reply)
                self.assertEqual(observed['DevDepot_updateInfo'], 1)
                self.assertEqual(observed['DevDepot_devObjectsVersionEx'], 0)
                self.assertEqual({version for version, _, _ in snapshots}, {NEW})
                streams = [(oid, names) for _, oid, names in snapshots if names]
                self.assertEqual(streams, [(role, [role + '.0'])])
                if mode == 'race':
                    self.assertFalse(reply['ok'], reply)
                    self.assertEqual(reply['error']['code'], 'backend_error')
                    continue
                self.assertTrue(reply['ok'], reply)
                result = reply['result']
                self.assertEqual(result['repository_version'], NEW)
                self.assertEqual(result['description']['id'], role)
                self.assertIn('native', result)
                representation = result['representation']
                if mode == 'budget':
                    self.assertEqual(representation['status'], 'unavailable')
                    self.assertIn('read_context_bodies', representation['reason'])
                    self.assertLessEqual(len({oid for _, oid, _ in snapshots}), 2)
                    continue
                self.assertEqual(representation['status'], 'available', representation)
                files = {row['path']: row for row in representation['files']}
                self.assertEqual(set(files), {role_path + '.xml', role_path + '/Ext/Rights.xml'})
                rights_xml = E.fromstring(files[role_path + '/Ext/Rights.xml']['text'])
                grants = {row.findtext(namespace + 'name'): row.find(namespace + 'right')
                          for row in rights_xml.findall(namespace + 'object')}
                self.assertEqual(grants[reference].findtext(namespace + 'value'), 'false')
                self.assertEqual(grants[target].findtext(namespace + 'restrictionByCondition/' + namespace + 'condition'), 'TRUE')
                seen = {oid for _, oid, _ in snapshots}
                self.assertTrue({role, root, register, plan} <= seen)
                self.assertNotIn(unrelated, seen)


if __name__ == '__main__':
    unittest.main()
