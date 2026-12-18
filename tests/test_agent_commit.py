"""Approved immutable packets and Python commits to a loopback fixture."""
import base64
import copy
import io
import json
import os
from pathlib import Path
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
import uuid
from unittest import mock
from xml.etree import ElementTree as E

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from crs_tools.formats import cf_records
from crs_tools.agent import cli
from crs_tools.agent.mcp import PROTOCOL
from crs_tools.agent.reports import publish_packet
from crs_tools.changes import commit_artifacts as api
from crs_tools.agent import commit_execution
from crs_tools.changes import commit_graph_check
from crs_tools.repository import repository_user_rpc
from crs_tools.changes import commit_inspection
from crs_tools.changes import commit_journal
from crs_tools.changes import compiled_metadata
from crs_tools.repository import metadata_context
from crs_tools.metadata.metadata_identifiers import class_id
from crs_tools.metadata import metadata_structure
from crs_tools.formats import native_metadata as s
from crs_tools.build import addressed_content
from crs_tools.changes import packet_builder
from crs_tools.repository import repository_commit_rpc as rpc
import test_module_commit as module_tests
from test_repository_cache import docs, joined_snapshots, snapshot, CHILD, OLD, REPO, NEW, OTHER
from test_version_labels import Q,END
from test_label_write import history_response
from test_agent_mcp import crs_reply, repository_socket
from crs_tools.repository.repository_connection import RepositorySession
from crs_tools.repository.repository_objects import RepositoryObjects
from crs_tools.repository import file_exchange
from crs_tools.runtime import resource_limits

USER='77777777-7777-4777-8777-777777777777'
ZERO=str(uuid.UUID(int=0))
ADDED='88888888-8888-4888-8888-888888888888'


class ReorderedLanguageTests(unittest.TestCase):
    def test_equal_versions_require_a_proven_language_position_change(self):
        version = 'a' * 40
        source = dict(id=CHILD, class_id=class_id('Language'), parent_id=REPO, owner_id=ZERO,
                      name='English', pos=0, original=version, local=version)
        target = dict(source, pos=1)
        proof = dict(id=CHILD, position=1, streams=[])

        def validate(target, proof):
            packet = dict(descriptions=[target], requested=[target], verification=[proof], removed_ids=[])
            commit_graph_check.validate_descriptions(packet, {CHILD: source})

        validate(target, proof)
        for invalid, evidence in ((dict(target, pos=0), dict(proof, position=0)),
                                  (target, dict(proof, position=2)),
                                  (target, dict(proof, streams=[{'name': 'module'}])),
                                  (dict(target, name='Spanish'), proof)):
            with self.subTest(target=invalid, proof=evidence):
                with self.assertRaisesRegex(ValueError, 'descriptor boundary'):
                    validate(invalid, evidence)


def artifact(folder,url='tcp://127.0.0.1:1/test',*,relations=None):
    case=module_tests.ModuleCommitTests();case.setUp()
    try:
        compiled={}
        def overlay(compiler,*args):
            reply=case.overlay(compiler,*args);compiled.update(cf_records.read_fragment(args[3]));return reply
        if relations is not None:
            case.saved[0][14]=[s.atom(len(relations)),*(s.atom(key) for key in relations),
                               *(s.atom(value) for value in relations.values())]
            case.request['snapshot']=snapshot(CHILD,case.saved,case.body,case.streams)
        result=case.prepare(overlay=overlay)
        if relations is not None:
            result['verification'][0]['relations']=relations
        original=case.request['source']
        source=dict(original,version=original['version_number'],own_version=original['self_version_number'],deleted=False)
        result=dict(result,version_code='Synthetic version',version_code_resolved=True)
        packet={k:result[k] for k in ('repository_version','repository','platform','version_code','version_code_resolved',
                                     'changed_ids','new_ids','removed_ids','descriptions','requested','externals','verification')}
        for row in packet['descriptions']+packet['requested']:row.update(version=0,own_version=0,deleted=False)
        folder.mkdir();(folder/'packet.bin').write_bytes(base64.b64decode(result['data']))
        api.save(dict(directory=str(folder),binding=dict(url=url,repository='test',platform='8.5.1.1529',repository_id=REPO),
                      sources=[source],packet=packet))
        (folder/'review.json').write_text(json.dumps(dict(has_changes=True,diff=result['review']['diff'])),encoding='utf-8')
        result.update(fixture_streams=dict(case.streams,**{case.name:compiled[case.name]}),fixture_body=case.body,fixture_saved=case.saved)
        return source,result
    finally:case.doCleanups()


def group_artifact(folder, parent, saved, body, streams):
    data=api.unseal(folder/'prepared.json');packet=data['packet']
    removed=docs(OTHER,CHILD);created=docs(ADDED,CHILD)
    created[0][9]=s.atom('New child',True);created[0][5]=created[0][6]=s.atom(2)
    new_body=b'{1,"new object"}'
    version=packet_builder.content_version(new_body)
    created[0][7]=created[0][8]=s.atom(uuid.UUID(bytes_le=version[:16]))
    old_version=uuid.UUID(OLD).bytes_le+bytes(4)
    data['sources'].append(dict(packet_builder.description(removed[0],old_version,old_version),
                                version=1,own_version=1,deleted=False))
    new=dict(packet_builder.description(created[0],version,version),version=2,own_version=2,deleted=False)
    packet['new_ids']=[ADDED];packet['removed_ids']=[OTHER]
    packet['descriptions'].append(new);packet['requested'].append(new)
    packet['verification'].append(dict(id=ADDED,body_sha256=api.digest(new_body),streams=[]))
    parent_docs=copy.deepcopy(saved);new_docs=copy.deepcopy(created)
    for docs_,row in ((parent_docs,parent),(new_docs,new)):
        packet_builder.commit_metadata(docs_[0],bytes.fromhex(row['original']),bytes.fromhex(row['local']))
    for index,name in enumerate(parent_docs[0][11][1::2]):
        external=next(row for row in packet['externals'] if row['name']==s.val(name))
        parent_docs[0][11][2+2*index]=s.atom(base64.b64encode(bytes.fromhex(external['version'])).decode('ascii'))
    parent_docs[0][12]=metadata_context.children_row({s.val(new_docs[0][2]):[ADDED]})
    graph=packet_builder.final_graph({CHILD:saved,OTHER:removed},{CHILD:parent_docs,ADDED:new_docs},
                                           [CHILD,ADDED],{OTHER},[ADDED])
    supplied=tuple((row['name'],s.compress(streams[row['name']])) for row in packet['externals'] if row['action'])
    payload=packet_builder.assemble(graph,[packet_builder.ObjectRecord(CHILD,s.text_bytes(parent_docs),s.compress(body),supplied),
                                          packet_builder.ObjectRecord(ADDED,s.text_bytes(new_docs),s.compress(new_body))])
    (folder/'packet.bin').write_bytes(payload)
    data['packet_sha256']=api.digest(payload);api.validate(data);api.seal(folder/'prepared.json',data)
    return data['sources'][1],new,created,new_body


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.folder=Path(self.tmp.name)
        self.prepared=self.folder/'prepared';self.source,self.native=artifact(self.prepared)
        self.config=dict(url='tcp://127.0.0.1:1/test',repository='test',platform='8.5.1.1529',username='test',state_directory=str(self.folder/'state'))
        self.probe=dict(repository_id=REPO,user_id=USER,configuration_version='Synthetic version',captures=[],ready=True,conflicts=[])

    def plan(self,**kwargs):return api.make_plan(dict(prepared_directory=str(self.prepared),comment='Synthetic commit',**kwargs),self.config,lambda *_:self.probe)
    def execute(self,plan,runner):return api.execute(dict(plan_file=plan['plan_file'],approved_plan_sha256=plan['plan_sha256'],execute=True),self.config,runner)

    def test_request_must_match_written_descriptors_before_publication_or_inspection(self):
        path = self.prepared/'prepared.json'
        original = api.unseal(path)
        row = original['packet']['requested'][0]
        mutations = {'class_id': OTHER, 'parent_id': CHILD, 'owner_id': OTHER,
                     'name': row['name']+'Old', 'pos': row['pos']+1,
                     'original': row['original'][:-2]+'ff', 'local': row['local'][:-2]+'ff'}
        for field in ('original', 'local'):
            if mutations[field] == row[field]:
                mutations[field] = row[field][:-2]+'00'
        cases = [('duplicate requested', [dict(row, name='Stale'), row]),
                 ('Missing requested', [])]
        cases.extend(('Requested '+field, [dict(row, **{field: value})])
                     for field, value in mutations.items())
        output = self.folder/'invalid'
        output.mkdir()
        shutil.copyfile(self.prepared/'packet.bin', output/'packet.bin')
        for message, requested in cases:
            with self.subTest(message=message):
                data = copy.deepcopy(original)
                data['packet']['requested'] = requested
                with self.assertRaisesRegex(api.CommitError, message):
                    api.save(dict(data, directory=str(output)))
                self.assertFalse((output/'prepared.json').exists())
                checksum = api.seal(path, data)
                connect = mock.Mock()
                with self.assertRaisesRegex(api.CommitError, message):
                    commit_inspection.inspect(connect, dict(prepared_directory=self.prepared,
                        prepared_sha256=checksum), self.config, self.folder)
                connect.assert_not_called()
                with self.assertRaisesRegex(api.CommitError, message):
                    api.validate_packet_metadata(self.prepared, data['packet'], self.folder)

    def test_source_boundary_is_checked_before_probing_the_plan(self):
        path = self.prepared/'prepared.json'
        data = api.unseal(path)
        data['sources'][0]['parent_id'] = CHILD
        api.seal(path, data)
        runner = mock.Mock()
        with self.assertRaisesRegex(api.CommitError, 'descriptor boundary'):
            api.make_plan(dict(prepared_directory=self.prepared, comment='scope'), self.config, runner)
        runner.assert_not_called()

    def test_context_and_numeric_history_fields_do_not_expand_write_scope(self):
        data = api.unseal(self.prepared/'prepared.json')
        packet = data['packet']
        row = packet['requested'][0]
        packet['requested'] = [dict(row, id=OTHER), dict(row, version=52, own_version=38)]
        scope = api.reviewed_scope(data)
        self.assertEqual(scope['capture_ids'], [CHILD])
        self.assertEqual(scope['changes'], packet['descriptions'])
        self.assertNotIn('requested_only_languages', scope)

    def test_mismatched_review_does_not_consume_a_commit_attempt(self):
        result = self.plan()
        plan = result['plan']
        runner = mock.Mock()
        for field, value in [('source_repository_version', OTHER), ('sources', []), ('changes', []),
                             ('capture_ids', [OTHER]), ('removed_ids', [OTHER]),
                             ('requested_only_languages', [])]:
            with self.subTest(field=field):
                sha = api.seal(Path(result['plan_file']), dict(plan, **{field: value}))
                with self.assertRaisesRegex(api.CommitError, 'Approved scope.*'+field):
                    self.execute(dict(result, plan_sha256=sha), runner)
                runner.assert_not_called()
                self.assertFalse((Path(plan['operation_directory'])/'attempt.json').exists())

    def test_publication_rejects_a_file_that_differs_from_the_assembled_hash(self):
        stage=self.folder/'staged.bin';stage.write_bytes(b'changed after assembly')
        output=self.folder/'out';output.mkdir()
        dto=dict(self.native,packet_file=str(stage),packet_sha256=api.digest(b'original'))
        with self.assertRaisesRegex(api.CommitError,'changed before publication'):
            publish_packet(output,dto,REPO,[self.source],self.config)
        self.assertEqual(list(output.iterdir()),[])

    def test_retained_form_survives_publication_and_is_verified_without_requesting_its_stream(self):
        body = b'{1,"unchanged form"}'
        form = docs(OTHER, CHILD, streams={OTHER+'.0': OLD})
        form[0][2] = s.atom(class_id('CatalogForm'))
        owner = class_id('Catalog')
        target_path = f'{owner}.Renamed.{class_id("CatalogForm")}.Object'
        proof = compiled_metadata.implicit_form_proof(form[0], target_path, body)
        source = dict(self.source, class_id=owner, name='Original')
        target = dict(self.native['descriptions'][0], class_id=owner, name='Renamed')
        parent_proof = dict(self.native['verification'][0], metadata_name='Renamed')
        stage = self.prepared/'packet.bin'
        dto = dict(self.native, packet_file=str(stage), packet_sha256=api.digest(stage.read_bytes()),
                   descriptions=[target], requested=[target], verification=[parent_proof],
                   retained_form_verification=[proof])
        output = self.folder/'out'
        output.mkdir()
        publish_packet(output,dto,REPO,[source],self.config)
        artifact = api.artifact(output)
        packet = artifact['packet']
        self.assertEqual(packet['retained_form_verification'],[proof])
        self.assertNotIn(OTHER,packet['changed_ids'])
        self.assertNotIn(OTHER,{row['id'] for row in packet['requested']})
        bad = copy.deepcopy(artifact)
        bad['packet']['requested'].append(dict(target,id=OTHER))
        with self.assertRaisesRegex(api.CommitError,'retained form proof scope'):
            api.validate(bad)

        repository = mock.Mock()
        repository.descriptions.return_value = {OTHER: {'id': OTHER}}
        source_path = f'{owner}.Original.{class_id("CatalogForm")}.Object'
        form[0][15] = s.atom(source_path,True)

        def verify_source(current, current_body=body):
            def snapshots():
                yield OTHER, base64.b64decode(snapshot(OTHER,current,current_body)), None
            repository.readback_snapshots.return_value = snapshots()
            commit_inspection.verify_retained_source_records(repository, packet, {CHILD:source}, OLD)

        verify_source(form)
        repository.readback_snapshots.assert_called_once_with({OTHER:{'id':OTHER}}, OLD, {OTHER:set()})
        for field, headers, raw in (
                ('body_sha256', form, b'{1,"unexpected body"}'),
                ('stream_version', copy.deepcopy(form), body),
                ('descriptor', copy.deepcopy(form), body)):
            if field == 'stream_version':
                headers[0][11][2] = s.atom(NEW)
            elif field == 'descriptor':
                headers[0][15] = s.atom(target_path,True)
            with self.subTest(source_field=field), self.assertRaises(api.PacketContentMismatch) as mismatch:
                verify_source(headers, raw)
            expected = dict(status='mismatch', object_id=OTHER, field=field)
            if field == 'stream_version':
                expected['stream'] = OTHER+'.0'
            self.assertEqual(mismatch.exception.details, expected)
        repository.reset_mock()
        form[0][15] = s.atom(target_path,True)
        desc = {CHILD: target}
        parent = self.native['fixture_saved']
        parent[0][9] = s.atom('Renamed',True)
        expected_streams = {row['name']:self.native['fixture_streams'][row['name']]
                            for row in packet['verification'][0]['streams'] if 'sha256' in row}
        parent_snapshot = base64.b64decode(snapshot(CHILD,parent,self.native['fixture_body'],expected_streams))
        def verify(current, current_body=body):
            def snapshots():
                yield CHILD, parent_snapshot, None
                yield OTHER, base64.b64decode(snapshot(OTHER,current,current_body)), None
            repository.readback_snapshots.return_value = snapshots()
            return commit_inspection.observe_native_readback(repository,packet,NEW,desc)

        self.assertEqual(verify(form),{'status':'verified'})
        repository.descriptions.assert_called_once_with({OTHER},allow_missing=True)
        self.assertEqual(repository.readback_snapshots.call_args.args[2][OTHER],set())
        repository.check_version.assert_called_once_with(NEW)
        expected = {'status':'mismatch','object_id':OTHER}
        for slot, value, detail in ((15,s.atom('old path',True),{'field':'descriptor'}),
                                    (6,s.atom(2),{'field':'own_version'}),
                                    (11,[s.atom(1),s.atom(OTHER+'.0',True),s.atom(NEW)],
                                     {'field':'stream_version','stream':OTHER+'.0'})):
            with self.subTest(slot=slot):
                changed = copy.deepcopy(form)
                changed[0][slot] = value
                self.assertEqual(verify(changed),dict(expected,**detail))
        self.assertEqual(verify(form,b'{1,"unexpected body"}'),dict(expected,field='body_sha256'))
        repository.descriptions.return_value = {}
        self.assertEqual(verify(form),dict(expected,field='missing_description'))

    def test_strict_preflight_rejects_stale_descriptor_before_repository_reads(self):
        path=self.prepared/'prepared.json'
        data=api.unseal(path)
        proof=data['packet']['verification'][0]
        proof['descriptor']=f'{data["packet"]["descriptions"][0]["class_id"]}.OldName'
        sealed=api.seal(path,data)
        repository=mock.Mock()
        with self.assertRaisesRegex(api.CommitError,'descriptor proof differs from prepared name'):
            commit_inspection.inspect(lambda: repository,dict(prepared_directory=self.prepared,prepared_sha256=sealed),
                                      self.config,self.folder)
        self.assertEqual(repository.mock_calls,[])

    def test_strict_preflight_rejects_descriptor_that_only_matches_target_name(self):
        path=self.prepared/'prepared.json'
        data=api.unseal(path)
        packet=data['packet']
        proof=packet['verification'][0]
        proof['descriptor']=s.val(self.native['fixture_saved'][0][15])
        api.validate_packet_metadata(self.prepared,packet,self.folder)
        name=packet['descriptions'][0]['name']
        proof['descriptor']=f'StaleOwner.{name}'
        sealed=api.seal(path,data)
        repository=mock.Mock(work=self.folder)
        repository.session.version.side_effect=AssertionError('Repository read before packet verification')
        with self.assertRaisesRegex(api.CommitError,'descriptor proof differs from prepared packet'):
            commit_inspection.inspect(lambda: repository,dict(prepared_directory=self.prepared,prepared_sha256=sealed),
                                      self.config,self.folder)
        self.assertEqual(repository.mock_calls,[])

    def test_strict_preflight_binds_target_description_and_stable_proofs_to_binary(self):
        path = self.prepared/'prepared.json'
        original = api.unseal(path)
        api.validate_packet_metadata(self.prepared, original['packet'], self.folder)
        for field in ('position', 'local', 'features', 'relations'):
            with self.subTest(field=field):
                data = copy.deepcopy(original)
                packet = data['packet']
                proof, = packet['verification']
                if field == 'position':
                    proof[field] = packet['descriptions'][0]['pos']+1
                    for row in packet['descriptions']+packet['requested']:
                        row['pos'] = proof[field]
                elif field == 'local':
                    for row in packet['descriptions']+packet['requested']:
                        row['local'] = '12'*20
                elif field == 'features':
                    proof[field] = [OTHER]
                else:
                    proof[field] = {OTHER:0}
                sealed = api.seal(path, data)
                with mock.patch('crs_tools.repository.repository_connection.RepositorySession') as session:
                    request = dict(action='commit.inspect', profile='lab',
                                   params=dict(prepared_directory=self.prepared, prepared_sha256=sealed))
                    with self.assertRaisesRegex(cli.CLIError, f'{field} .*prepared packet: {CHILD}') as raised:
                        cli.backend(request, self.config)
                    self.assertEqual(raised.exception.code, 'commit_conflict')
                session.assert_not_called()

    def test_strict_preflight_rejects_body_and_active_stream_content_mismatches(self):
        path = self.prepared/'prepared.json'
        original = api.unseal(path)
        api.validate_packet_metadata(self.prepared, original['packet'], self.folder)
        for field in ('body_sha256', 'stream_sha256'):
            with self.subTest(field=field):
                data = copy.deepcopy(original)
                proof, = data['packet']['verification']
                where = CHILD
                if field == 'body_sha256':
                    proof[field] = '01'*32
                else:
                    stream, = (row for row in proof['streams'] if 'sha256' in row)
                    stream['sha256'] = '01'*32
                    where += ' '+stream['name']
                sealed = api.seal(path, data)
                request = dict(action='commit.inspect', profile='lab',
                               params=dict(prepared_directory=self.prepared, prepared_sha256=sealed))
                config = dict(self.config, password_env='CRS_CONTENT_PROOF_TEST_PASSWORD')
                with mock.patch.dict(os.environ, CRS_CONTENT_PROOF_TEST_PASSWORD=''), \
                        mock.patch('crs_tools.repository.repository_connection.RepositorySession') as session:
                    with self.assertRaisesRegex(cli.CLIError, f'{field} .*prepared packet: {where}') as raised:
                        cli.backend(request, config)
                    self.assertEqual(raised.exception.code, 'commit_conflict')
                session.assert_not_called()

    def test_execution_records_approved_content_mismatch_before_capture(self):
        path = self.prepared/'prepared.json'
        original = api.unseal(path)
        for field in ('body_sha256', 'stream_sha256', 'stream_version', 'stream_packed_sha1'):
            with self.subTest(field=field):
                data = copy.deepcopy(original)
                packet = data['packet']
                proof, = packet['verification']
                expected = dict(status='mismatch', object_id=CHILD, field=field)
                if field == 'body_sha256':
                    proof[field] = '01'*32
                else:
                    active, = (row for row in packet['externals'] if row['action']==1)
                    expected['stream'] = active['name']
                    if field == 'stream_sha256':
                        stream, = (row for row in proof['streams'] if 'sha256' in row)
                        stream['sha256'] = '01'*32
                    elif field == 'stream_version':
                        active['version'] = '12'*20
                    else:
                        packet['source_metadata_revision'] = 6
                api.seal(path, data)
                config = dict(self.config, state_directory=str(self.folder/field))
                params = dict(prepared_directory=str(self.prepared), comment='Synthetic commit')
                open_repository = mock.Mock()
                with self.assertRaises(api.PacketContentMismatch) as mismatch:
                    api.make_plan(params, config, lambda _, args: commit_inspection.inspect(
                        open_repository, args, config, self.folder))
                self.assertEqual(mismatch.exception.details, expected)
                open_repository.assert_not_called()

                # Model an approval issued without checking the decoded content.
                probe = dict(self.probe, captures=[dict(id=CHILD)])
                plan = api.make_plan(params, config, lambda *_: probe)
                repository = mock.Mock(work=self.folder)
                repository.session.platform = config['platform']
                args = dict(plan_file=plan['plan_file'], approved_plan_sha256=plan['plan_sha256'], execute=True)
                with mock.patch.object(rpc, 'revise') as revise, mock.patch.object(rpc, 'send') as send:
                    with self.assertRaisesRegex(api.CommitError, 'Commit was not confirmed'):
                        api.execute(args, config, lambda _, params: commit_execution.execute(repository, params, config))
                    revise.assert_not_called()
                    send.assert_not_called()
                self.assertEqual(repository.mock_calls, [])
                status = api.status(dict(plan_file=plan['plan_file'], plan_sha256=plan['plan_sha256']),
                                    config, lambda *_: {})
                self.assertEqual(status['result']['phase'], 'preflight_failed')
                self.assertEqual(status['result']['packet_preflight'], expected)
                self.assertFalse(status['result']['committed'])
                self.assertNotIn('journal', status)

    def test_preflight_validates_retained_stream_against_source(self):
        for legacy_hash in (False, True):
            with self.subTest(legacy_hash=legacy_hash):
                self.check_retained_stream_at_source(legacy_hash)

    def check_retained_stream_at_source(self, legacy_hash):
        config = dict(self.config, state_directory=str(self.folder/str(legacy_hash)))
        path = self.prepared/'prepared.json'
        data = api.unseal(path)
        packet = data['packet']
        stream, = (row for row in packet['verification'][0]['streams'] if 'version' in row)
        name = stream['name']
        raw = self.native['fixture_streams'][name]
        if legacy_hash:
            stream.pop('version')
            stream['sha256'] = api.digest(raw)
        api.seal(path, data)
        metadata = self.native['fixture_saved']
        body = self.native['fixture_body']
        repository = mock.Mock(work=self.folder)
        repository.session.platform = self.config['platform']
        version = packet['repository_version']
        repository.session.version.return_value = version
        repository.repository_id.return_value = REPO
        state = dict(captured=False, user=ZERO, date_token='', version=self.source['version'])
        repository.described_state.return_value = {CHILD:self.source}, {CHILD:state}

        def snapshots(current, streams):
            payload = base64.b64decode(snapshot(CHILD, current, body, streams))

            def read(*_):
                yield CHILD, payload, None

            repository.readback_snapshots.side_effect = read

        def plan():
            return api.make_plan(dict(prepared_directory=str(self.prepared), comment='Synthetic commit'),
                config, lambda _, params: commit_inspection.inspect(
                    lambda: repository, params, config, self.folder))

        with mock.patch.object(repository_user_rpc, 'current_user', return_value=(USER,1)):
            selected = {name:raw} if legacy_hash else {}
            snapshots(metadata, selected)
            approved = plan()
            self.assertTrue(approved['plan']['ready'])
            repository.readback_snapshots.assert_called_once_with({CHILD:self.source}, version, {CHILD:set(selected)})
            changed = copy.deepcopy(metadata)
            versions = changed[0][11]
            offset = next(i for i in range(1,len(versions),2) if s.val(versions[i])==name)
            versions[offset+1] = s.atom(OTHER)
            absent = copy.deepcopy(metadata)
            versions = absent[0][11]
            versions[0] = s.atom(int(s.val(versions[0]))-1)
            del versions[offset:offset+2]
            cases = [('streams', absent, {}), ('stream_version', changed, selected)]
            if legacy_hash:
                cases += [('streams', metadata, {}), ('stream_sha256', metadata, {name:raw+b' changed'})]
            for field, headers, streams in cases:
                with self.subTest(field=field):
                    snapshots(headers, streams)
                    with self.assertRaisesRegex(api.CommitError, f'{field} .*source snapshot: {CHILD} {name}'):
                        plan()

            args = dict(plan_file=approved['plan_file'], approved_plan_sha256=approved['plan_sha256'], execute=True)
            with mock.patch.object(rpc, 'revise') as revise, mock.patch.object(rpc, 'send') as send:
                with self.assertRaisesRegex(api.CommitError, 'Commit was not confirmed'):
                    api.execute(args, config, lambda _, params: commit_execution.execute(repository, params, config))
                revise.assert_not_called()
                send.assert_not_called()
            repository.capture_state.assert_not_called()
            status = api.status(dict(plan_file=approved['plan_file'], plan_sha256=approved['plan_sha256']),
                                config, lambda *_: {})
            self.assertEqual(status['result']['phase'], 'preflight_failed')
            self.assertEqual(status['result']['packet_preflight'],
                             dict(status='mismatch', object_id=CHILD, field=cases[-1][0], stream=name))
            self.assertNotIn('journal', status)

    def test_preflight_compares_all_twenty_bytes_of_retained_stream_version(self):
        case = module_tests.ModuleCommitTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        saved, _, _, _, _ = case.revision6_source()
        from crs_tools.repository.repository_metadata import stream_versions
        name, version = next(iter(stream_versions(saved[0]).items()))
        packet = dict(descriptions=[], verification=[dict(id=CHILD, streams=[dict(name=name, version=version)])],
                      externals=[dict(object_id=CHILD, action=0, name=name, version=version)])
        repository = mock.Mock()
        descriptions = {CHILD:self.source}

        def verify():
            storage = base64.b64decode(snapshot(CHILD, saved, case.body))
            repository.readback_snapshots.return_value = (row for row in [(CHILD,storage,None)])
            commit_inspection.verify_source_streams(repository, {}, packet, descriptions, OLD)

        verify()
        repository.readback_snapshots.assert_called_once_with(descriptions, OLD, {CHILD:set()})
        refs = saved[0][11]
        offset = next(i+1 for i in range(1,len(refs),2) if s.val(refs[i])==name)
        changed = version[:32] + ('00000000' if version[32:]!='00000000' else 'ffffffff')
        refs[offset] = s.atom(base64.b64encode(bytes.fromhex(changed)).decode('ascii'))
        with self.assertRaisesRegex(api.CommitError, f'stream_version .*source snapshot: {CHILD} {name}'):
            verify()

    def test_strict_preflight_rejects_extra_and_missing_object_payloads(self):
        from crs_tools.changes.configuration_version import _extract_packet_storage
        from crs_tools.repository import external_data
        from crs_tools.formats.native_storage_file import FileStorage

        packet = api.artifact(self.prepared)['packet']
        binary = self.prepared/'packet.bin'
        storage = self.folder/'storage.bin'
        with binary.open('rb') as source:
            _extract_packet_storage(source, storage)
        index = external_data.VersionIndex(FileStorage(storage))
        (oid, metadata, body, _), = index.select(None)
        original = packet_builder.ObjectRecord(oid, index.payloads[metadata], index.payloads[body],
                                               tuple(index.stream_records(oid)))
        extra = packet_builder.ObjectRecord(OTHER, s.text_bytes(docs(OTHER, ZERO)), s.compress(b'{0}'))
        graph = [[s.atom(0)] for _ in range(15)]
        for expected, records in ((OTHER, (original, extra)), (CHILD, (extra,))):
            with self.subTest(object_id=expected):
                binary.write_bytes(packet_builder.assemble(graph, records))
                with self.assertRaises(api.PacketContentMismatch) as mismatch:
                    api.validate_packet_metadata(self.prepared, packet, self.folder)
                self.assertEqual(mismatch.exception.details, dict(status='mismatch', object_id=expected,
                                                                  field='object_payload'))

        binary.write_bytes(packet_builder.assemble(graph, [packet_builder.ObjectRecord(
            oid, original.metadata, original.body)]))
        with self.assertRaises(api.PacketContentMismatch) as mismatch:
            api.validate_packet_metadata(self.prepared, packet, self.folder)
        name, = (row['name'] for row in packet['externals'] if row['action']==1)
        self.assertEqual(mismatch.exception.details, dict(status='mismatch', object_id=CHILD, field='streams',
                                                          stream=name))

    def test_strict_preflight_checks_graph_against_the_reviewed_packet(self):
        packet = api.artifact(self.prepared)['packet']
        binary = self.prepared/'packet.bin'
        envelope = s.inflate(binary.read_bytes()[len(s.SERIALIZER):])
        packed_graph, end = s.read_record(envelope, 0)
        graph, = s.Parser(packed_graph.decode('utf-8-sig')).documents()
        changes = (
            ('pos', (0, 2, 4), s.atom(packet['descriptions'][0]['pos']+1)),
            ('local', (0, 2, 10), s.atom(base64.b64encode(bytes(20)).decode())),
            ('parent_id', (3, 2), s.atom(OTHER)),
            ('presence', (4, 2), s.atom(0)),
            ('features', (1, 1), [s.atom(CHILD), s.atom(1), s.atom(OTHER)]),
            ('relations', (2, 1), s.graph_relations(CHILD, [s.atom(1), s.atom(OTHER), s.atom(1)])),
            ('children', (5, 2), packet_builder.child_map([(OTHER, class_id('CommonForm'))])),
            ('externals', (7, 2), [s.atom(0)]),
            ('active', (8, 2), s.atom(0)),
            ('requested', (9, 2), s.atom(0)),
            ('removal_flag', (10,), s.atom(1)),
        )
        for field, path, value in changes:
            with self.subTest(field=field):
                target = copy.deepcopy(graph)
                row = target
                for slot in path[:-1]:
                    row = row[slot]
                row[path[-1]] = value
                binary.write_bytes(s.SERIALIZER+s.compress(s.record(s.text_bytes([target]))+envelope[end:]))
                expected = f'Graph {field} .*: {CHILD}' if len(path)>1 else 'Graph removal_flag differs'
                with self.assertRaisesRegex(api.CommitError, expected):
                    api.validate_packet_metadata(self.prepared, packet, self.folder)

        # A context descriptor cannot appear in the graph without RPC review.
        extra = copy.deepcopy(graph[0][2])
        extra[0] = s.atom(OTHER)
        graph[0][0] = s.atom(2)
        graph[0].extend((s.atom(OTHER), extra))
        binary.write_bytes(s.SERIALIZER+s.compress(s.record(s.text_bytes([graph]))+envelope[end:]))
        with self.assertRaisesRegex(api.CommitError, f'Graph descriptor has an unexpected object: {OTHER}'):
            api.validate_packet_metadata(self.prepared, packet, self.folder)

    def test_preflight_binds_legacy_shaped_stream_to_the_original_revision(self):
        path=self.prepared/'prepared.json'
        data=api.unseal(path)
        packet=data['packet']
        self.assertNotIn('source_metadata_revision',packet)
        active,=(row for row in packet['externals'] if row['action']==1)
        repository=mock.Mock(work=self.folder)
        repository.session.version.return_value=packet['repository_version']
        repository.repository_id.return_value=REPO
        state=dict(captured=False,user=ZERO,date_token='',version=self.source['version'])
        repository.described_state.return_value={CHILD:self.source},{CHILD:state}
        params=dict(prepared_directory=self.prepared,prepared_sha256=resource_limits.file_digest(path))
        saved=self.native['fixture_saved']
        legacy=base64.b64decode(snapshot(CHILD,saved,self.native['fixture_body']))
        native_docs=copy.deepcopy(saved)
        metadata=native_docs[0]
        metadata[0]=s.atom(6)
        for field,slot in (('original',7),('local',8)):
            metadata[slot]=s.atom(base64.b64encode(bytes.fromhex(self.source[field])).decode())
        for slot in range(2,len(metadata[11]),2):
            token=uuid.UUID(s.val(metadata[11][slot])).bytes_le+bytes(4)
            metadata[11][slot]=s.atom(base64.b64encode(token).decode())
        native=base64.b64decode(snapshot(CHILD,native_docs,self.native['fixture_body']))
        with mock.patch.object(repository_user_rpc, 'current_user',return_value=(USER,1)):
            repository.readback_snapshots.return_value=(row for row in [(CHILD,legacy,None)])
            self.assertTrue(commit_inspection.inspect(lambda: repository,params,self.config,self.folder)['ready'])
            repository.readback_snapshots.return_value=(row for row in [(CHILD,native,None)])
            with self.assertRaisesRegex(api.PacketContentMismatch,'stream_packed_sha1 .*source snapshot: .*'+active['name']):
                commit_inspection.inspect(lambda: repository,params,self.config,self.folder)
        repository.readback_snapshots.assert_called_with({CHILD:self.source},packet['repository_version'],{CHILD:set()})
        repository.capture_state.assert_not_called()
        repository.prepare_payload.assert_not_called()

        packet['source_metadata_revision']=6
        with self.assertRaisesRegex(api.PacketContentMismatch,'stream_packed_sha1 .*prepared packet: .*'+active['name']):
            api.validate_packet_metadata(self.prepared,packet,self.folder)
        active['version']='12'*20
        with self.assertRaisesRegex(api.PacketContentMismatch,'stream_version .*prepared packet: .*'+active['name']):
            api.validate_packet_metadata(self.prepared,packet,self.folder)

    def test_readback_refuses_matching_unpacked_content_with_bad_native_version(self):
        from crs_tools.changes.configuration_version import _extract_packet_storage
        from crs_tools.formats.native_storage_file import FileStorage

        packet=api.artifact(self.prepared)['packet']
        storage=self.folder/'readback-storage.bin'
        with (self.prepared/'packet.bin').open('rb') as binary:
            _extract_packet_storage(binary,storage)
        source=FileStorage(storage)
        active,=(row for row in packet['externals'] if row['action']==1)
        repository=mock.Mock()
        repository.readback_snapshots.return_value=(row for row in [(CHILD,source,None)])
        observed=commit_inspection.observe_native_readback(repository,packet,NEW,
                                                           {CHILD:packet['descriptions'][0]})
        self.assertEqual(observed,dict(status='mismatch',object_id=CHILD,field='stream_packed_sha1',stream=active['name']))

    def test_revision_six_readback_checks_the_approved_version_even_when_content_matches(self):
        import hashlib
        import zlib

        packet=api.artifact(self.prepared)['packet']
        active,=(row for row in packet['externals'] if row['action']==1)
        name=active['name']
        raw=self.native['fixture_streams'][name]
        approved=s.compress(raw)
        store_only=zlib.compressobj(0,zlib.DEFLATED,-15)
        repacked=store_only.compress(raw)+store_only.flush()
        self.assertNotEqual(approved,repacked)
        self.assertEqual(s.inflate(approved),s.inflate(repacked))
        active['version']=hashlib.sha1(approved).hexdigest()

        saved=copy.deepcopy(self.native['fixture_saved'])
        metadata=saved[0]
        metadata[0]=s.atom(6)
        for field,slot in (('original',7),('local',8)):
            metadata[slot]=s.atom(base64.b64encode(bytes.fromhex(self.source[field])).decode())
        refs=metadata[11]
        versions={row['name']:row['version'] for row in packet['externals']}
        description={CHILD:packet['descriptions'][0]}
        repository=mock.Mock()
        for packed,expected in ((approved,dict(status='verified')),
                                (repacked,dict(status='mismatch',object_id=CHILD,field='stream_version',stream=name))):
            with self.subTest(expected=expected):
                versions[name]=hashlib.sha1(packed).hexdigest()
                for slot in range(1,len(refs),2):
                    token=versions[s.val(refs[slot])]
                    refs[slot+1]=s.atom(base64.b64encode(bytes.fromhex(token)).decode())
                current=s.decode_storage(snapshot(CHILD,saved,self.native['fixture_body'],{name:raw},
                                                  packed_streams={name:packed}))
                repository.readback_snapshots.return_value=(row for row in [(CHILD,current,None)])
                self.assertEqual(commit_inspection.observe_native_readback(repository,packet,NEW,description),expected)

    def test_group_wire_streams_packet_and_includes_removals_and_features(self):
        created=str(uuid.uuid4());removed=str(uuid.uuid4())
        packet=copy.deepcopy(self.native)
        packet['descriptions'].append(dict(packet['descriptions'][0],id=created,parent_id=CHILD))
        packet['new_ids']=[created];packet['removed_ids']=[removed]
        payload=bytes(range(256))*530+b'\xff\x80'
        checksum=api.digest(payload);expected=base64.b64encode(payload).decode('ascii')
        path=self.folder/'packet.bin';sources={removed:dict(self.source,id=removed,parent_id=CHILD)}
        for protocol in ('http','tcp'):
            with self.subTest(protocol=protocol), repository_socket(protocol, {rpc.COMMIT:(200,crs_reply('<crs:result/>'))}) as (url,seen):
                path.write_bytes(payload)
                repository=RepositoryObjects(RepositorySession(url,None,'8.5.1.1529','test','',10),self.folder)
                with resource_limits.scope({}),mock.patch.dict(resource_limits.DEFAULTS,message_bytes=4096,packet_bytes=4096):
                    with rpc.prepare_request(repository,packet,sources,path,checksum,'Версия','Тест <crs:data />') as request:
                        path.write_bytes(b'changed after staging')
                        rpc.send(repository,request)
                self.assertEqual(len(seen),1)
                _,root,marker=seen[0];parsed=root.find(Q+'params')
                self.assertEqual(marker,END if protocol=='tcp' else None)
                self.assertEqual(parsed.findtext(Q+'data'),expected)
                self.assertEqual(parsed.findtext(Q+'comment'),'Тест <crs:data />')
                self.assertEqual(parsed.find(Q+'code').get('value'),'Версия')
                self.assertEqual([row.get('value') for row in parsed.findall(f'{Q}features/{Q}value/{Q}first')],
                                 [created,CHILD])
                self.assertEqual(parsed.find(f'{Q}objectsToRemove/{Q}value/{Q}first').get('value'),removed)
                self.assertEqual(parsed.find(f'{Q}requested/{Q}value/{Q}second/{Q}version/{Q}local').get('value'),
                                 packet['requested'][0]['local'])

    def test_stage_rejects_modified_packet_limits_and_insufficient_disk(self):
        path=self.prepared/'packet.bin';size=path.stat().st_size
        checksum=resource_limits.file_digest(path)
        room=shutil.disk_usage(self.folder)._replace(free=size-1)
        cases=[(dict(packet_bytes=size-1),checksum,None,'packet size'),
               (dict(message_bytes=size),checksum,None,'message byte limit'),
               ({},'0'*64,None,'changed before capture'),
               ({},checksum,room,'Insufficient disk space')]
        for policy,expected,disk,error in cases:
            with self.subTest(policy=policy,error=error),resource_limits.scope(policy),self.assertRaisesRegex(ValueError,error):
                with mock.patch.object(resource_limits.shutil,'disk_usage',return_value=disk or shutil.disk_usage(self.folder)):
                    with file_exchange.stage_packet(path,expected,self.folder,b'<data>',b'</data>',lambda:None):
                        self.fail('Invalid packet was staged')

    def test_file_backed_plan_and_envelope_apply_only_explicit_packet_limits(self):
        path=self.prepared/'packet.bin';size=path.stat().st_size
        envelope=dict(bytes=size,header=base64.b64encode(s.SERIALIZER).decode('ascii'),
                      repository_version=api.artifact(self.prepared)['packet']['repository_version'])
        with resource_limits.scope({}),mock.patch.dict(resource_limits.DEFAULTS,packet_bytes=size-1):
            self.assertEqual(api.check_packet_envelope(envelope)['error_code'],'')
            self.assertEqual(self.plan()['plan']['packet_sha256'],resource_limits.file_digest(path))
        with resource_limits.scope({'packet_bytes':size-1}):
            self.assertEqual(api.check_packet_envelope(envelope)['error_code'],'invalid_packet')
            with self.assertRaisesRegex(api.CommitError,'exceeds packet_bytes'):
                self.plan()

    def test_python_inspection_blocks_stale_sources_and_foreign_capture(self):
        repository=mock.Mock(work=self.folder)
        repository.repository_id.return_value=REPO
        prepared=api.artifact(self.prepared)
        version=prepared['packet']['repository_version']
        repository.session.version.return_value=version
        state=dict(captured=True,user=USER,date_token='@2026-01-01T00:00:00',version=self.source['version'])
        params=dict(prepared_directory=str(self.prepared),prepared_sha256=api.limits.file_digest(self.prepared/'prepared.json'))
        original=base64.b64decode(snapshot(CHILD,self.native['fixture_saved'],self.native['fixture_body']))
        repository.readback_snapshots.side_effect=lambda *_:(row for row in [(CHILD,original,None)])
        cases=[(self.source,state,1,version,[]),
               (dict(self.source,own_version=self.source['own_version']+1),state,1,version,[CHILD]),
               (self.source,dict(state,user=REPO),1,version,[CHILD]),
               (self.source,state,0,version,['repository_version_or_permissions']),
               (self.source,state,1,NEW,['repository_version_or_permissions'])]
        for description,capture,rights,current,conflicts in cases:
            with self.subTest(conflicts=conflicts,rights=rights,current=current), mock.patch.object(
                    repository_user_rpc, 'current_user',return_value=(USER,rights)):
                repository.session.version.return_value=current
                repository.described_state.return_value=({CHILD:description},{CHILD:capture})
                probe=commit_inspection.inspect(lambda: repository,params,self.config,self.folder)
                self.assertEqual(probe['conflicts'],conflicts)
                self.assertEqual(probe['ready'],not conflicts)
                self.assertEqual(probe['configuration_version'],None if conflicts else 'Synthetic version')
                self.assertEqual(probe['captures'][0]['date_token'],state['date_token'])
        repository.readback_snapshots.assert_called_once_with({CHILD:self.source},version,{CHILD:set()})

    def test_changes_plan_reads_the_version_of_a_registered_extension_root(self):
        from test_configuration_version import extension_root_documents

        config=dict(self.config,platform='8.3.27.1936')
        prepared=api.artifact(self.prepared)
        packet=prepared['packet']
        packet.update(platform=config['platform'],version_code='',version_code_resolved=False)
        prepared['binding']['platform']=config['platform']
        api.seal(self.prepared/'prepared.json',prepared)
        revision=packet['repository_version']
        root_id=self.source['parent_id']
        root=dict(id=root_id,class_id=class_id('Configuration'),parent_id=ZERO)
        repository=mock.Mock(work=self.folder)
        repository.session.platform=config['platform']
        repository.session.version.return_value=revision
        repository.repository_id.return_value=REPO
        repository.described_state.return_value=({CHILD:self.source},{CHILD:dict(
            captured=False,user=ZERO,date_token='@',version=self.source['version'])})
        repository.descriptions.return_value={root_id:root}
        saved=self.native['fixture_saved']
        original=s.decode_storage(snapshot(CHILD,saved,self.native['fixture_body']))
        repository.readback_snapshots.side_effect=lambda *_:(row for row in [(CHILD,original,None)])

        def backend(request, settings):
            self.assertEqual(request['action'],'commit.inspect')
            return commit_inspection.inspect(lambda: repository,request['params'],settings,self.folder)

        def root_snapshot(body_id, *, missing_pairs=False):
            description=docs(root_id,ZERO)
            documents=extension_root_documents(body_id)
            if missing_pairs:
                common=documents[0][3][1][1][1][1]
                del common[7:-2]
            body=s.text_bytes(documents)
            return s.decode_storage(snapshot(root_id,description,body))

        request=dict(schema=1,action='changes.plan',profile='test',params=dict(
            prepared_directory=str(self.prepared),comment='Registered extension module'))
        with mock.patch.object(cli,'backend',side_effect=backend), mock.patch.object(
                repository_user_rpc, 'current_user',return_value=(USER,1)):
            repository.read_snapshot.return_value=root_snapshot(OTHER)
            with self.assertRaisesRegex(ValueError,'Configuration root UUID mismatch'):
                cli.agent_commit(request,config)
            repository.read_snapshot.return_value=root_snapshot(root_id,missing_pairs=True)
            with self.assertRaisesRegex(ValueError,'Invalid retained Configuration identity'):
                cli.agent_commit(request,config)
            repository.read_snapshot.return_value=root_snapshot(root_id)
            result=cli.agent_commit(request,config)
        self.assertTrue(result['plan']['ready'])
        self.assertFalse(result['captured'] or result['committed'])
        self.assertEqual(result['plan']['configuration_version'],'1')
        repository.read_snapshot.assert_called_with(root,revision,with_streams=False)

    def test_partial_promotion_is_an_explicit_sealed_plan_effect(self):
        data=api.artifact(self.prepared)
        data['baseline_update']=dict(kind='partial-baseline-update',cache_directory=str(self.folder/'cache'),
            receipt_id='a'*32,receipt_sha256='b'*64,executable='compiler',python=sys.executable)
        api.seal(self.prepared/'prepared.json',data)
        result=self.plan();effect=result['plan']['baseline_effect']
        self.assertEqual(effect,dict(updated=False,update_planned=True,receipt_id='a'*32,preserve_working_files=True))
        data['baseline_update']['workspace_policy']='update_clean_unselected_files'
        api.seal(self.prepared/'prepared.json',data)
        self.assertEqual(self.plan()['plan']['baseline_effect'],dict(updated=False,update_planned=True,receipt_id='a'*32,
            workspace_policy='update_clean_unselected_files',preserve_local_edits=True))
        previous=self.plan()['plan_sha256'];data['baseline_update']['refresh_representations']=True
        api.seal(self.prepared/'prepared.json',data);structural=self.plan()
        self.assertTrue(structural['plan']['baseline_effect']['refresh_representations'])
        plan = copy.deepcopy(structural['plan'])
        plan['baseline_effect']['updated'] = 0
        sha = api.seal(Path(structural['plan_file']), plan)
        runner = mock.Mock()
        with self.assertRaisesRegex(api.CommitError, 'Approved scope.*baseline_effect'):
            self.execute(dict(structural, plan_sha256=sha), runner)
        runner.assert_not_called()
        self.assertFalse((Path(plan['operation_directory'])/'attempt.json').exists())
        self.assertNotEqual(previous,structural['plan_sha256'])
        data['baseline_update']['refresh_representations']='true';api.seal(self.prepared/'prepared.json',data)
        with self.assertRaisesRegex(api.CommitError,'representation refresh'):self.plan()
        data['baseline_update']['refresh_representations']=True
        data['baseline_update']['receipt_sha256']='invalid'
        api.seal(self.prepared/'prepared.json',data)
        with self.assertRaisesRegex(api.CommitError,'SHA256'):self.plan()

    def test_exact_approval_and_packet_review_metadata_tamper_prevent_backend_calls(self):
        for name in ('plan','packet.bin','review.json','prepared.json'):
            with self.subTest(name=name):
                plan=self.plan();path=Path(plan['plan_file']) if name=='plan' else self.prepared/name
                original=path.read_bytes();path.write_bytes(original+b' ');runner=mock.Mock()
                try:
                    with self.assertRaises(api.CommitError):self.execute(plan,runner)
                    runner.assert_not_called()
                finally:path.write_bytes(original)

    def test_file_backed_plan_keeps_exact_approval_and_rechecks_full_diff(self):
        diff=self.prepared/'plan.diff';diff.write_bytes(b'full reviewed diff')
        metadata=dict(has_changes=True,diff_file=str(diff),diff_sha256=api.limits.file_digest(diff))
        (self.prepared/'review.json').write_text(json.dumps(metadata),encoding='utf-8')
        details='x'*65536
        self.probe['captures']=[dict(id=str(uuid.UUID(int=i+1)),name=details) for i in range(2050)]
        request=dict(schema=1,action='changes.plan',profile='test',params=dict(
            prepared_directory=str(self.prepared),comment='Synthetic commit'))
        stdin=SimpleNamespace(buffer=io.BytesIO(json.dumps(request).encode()))
        stdout=SimpleNamespace(buffer=io.BytesIO())
        with mock.patch.object(cli.sys,'stdin',stdin),mock.patch.object(cli.sys,'stdout',stdout), \
                mock.patch.object(cli,'configuration',return_value=dict(self.config,limits={})), \
                mock.patch.object(cli,'backend',return_value=self.probe) as inspect:
            response=cli.main(['--config','unused'])
        self.assertEqual(response,0,stdout.buffer.getvalue())
        self.assertLess(len(stdout.buffer.getvalue()),8192)
        self.assertEqual(inspect.call_args.args[0]['action'],'commit.inspect')
        structured=json.loads(stdout.buffer.getvalue())['result']
        self.assertTrue(structured['summary_only'])
        self.assertGreater(Path(structured['plan_file']).stat().st_size,api.MAX_JSON)
        self.assertEqual(structured['plan_sha256'],api.limits.file_digest(structured['plan_file']))
        self.assertEqual(structured['plan']['diff_sha256'],metadata['diff_sha256'])
        full=api.unseal(structured['plan_file'])
        self.assertEqual(full['captures'],self.probe['captures'])
        operation=Path(full['operation_directory'])
        del full
        diff.write_bytes(b'changed after approval')
        runner=mock.Mock()
        with self.assertRaisesRegex(api.CommitError,'Prepared diff changed'):
            self.execute(structured,runner)
        runner.assert_not_called()
        self.assertFalse(operation.exists())
        with self.assertRaisesRegex(api.CommitError,'Prepared diff changed'):
            self.plan()

    def test_streamed_json_preserves_the_legacy_canonical_hash_and_rejects_bad_json(self):
        from crs_tools.formats import commit_json
        path=self.folder/'local.json'
        value=dict(choices=[True,False,None,1,1.5,-21.0,'A]\tЖ\n"'],empty={},rows=[{'id':i} for i in range(20)])
        expected=api.digest(api.encoded(value))
        with mock.patch.object(commit_json,'BLOCK_CHARS',23),mock.patch.object(api,'MAX_JSON',1):
            checksum=api.seal(path,value)
            self.assertEqual(api.limits.file_digest(path),checksum)
            self.assertEqual(json.loads(path.read_bytes())['sha256'],expected)
            self.assertEqual(api.unseal(path,checksum),value)
            path.write_bytes(path.read_bytes()+b'\n')
            self.assertEqual(api.unseal(path),value)
            with self.assertRaisesRegex(api.CommitError,'Approved commit file changed'):
                api.unseal(path,checksum)
            plain_hash=commit_json.write_document(path,value)
            self.assertEqual(api.read_document(path,plain_hash),(value,plain_hash))
            for raw in (b'{\n"a":1,"a":2\n}',b'[\n1,\n]',b'[\n01\n]',b'[\n1e1000\n]',b'{}\n{}',
                        b'{\n"a":1,"b":\n',b'{"v":"broken\nline"}'):
                with self.subTest(raw=raw):
                    path.write_bytes(raw)
                    with self.assertRaises(api.CommitError):
                        api.read_document(path)
        legacy=api.encoded(dict(data=value,schema=1,sha256=expected))
        path.write_bytes(legacy)
        self.assertEqual(api.unseal(path,api.digest(legacy)),value)

    def test_seal_keeps_previous_file_if_stream_write_runs_out_of_space(self):
        path=self.folder/'local.json'
        previous=api.seal(path,dict(value='previous'))
        with mock.patch.object(api.limits.OutputSpace,'consume',side_effect=ValueError('Insufficient disk space')):
            with self.assertRaisesRegex(ValueError,'Insufficient disk space'):
                api.seal(path,dict(value='replacement'))
        self.assertEqual(api.unseal(path,previous),dict(value='previous'))
        self.assertFalse(any(self.folder.glob('.commit-*')))

    def test_execute_required_and_same_packet_under_another_plan_cannot_resend(self):
        plan=self.plan();runner=mock.Mock(return_value=dict(committed=True,outcome_unknown=False))
        with self.assertRaisesRegex(api.CommitError,'execute'):
            api.execute(dict(plan_file=plan['plan_file'],approved_plan_sha256=plan['plan_sha256']),self.config,runner)
        result=self.execute(plan,runner);self.assertFalse(result['already_executed'])
        self.assertTrue(self.execute(plan,runner)['already_executed']);self.assertEqual(runner.call_count,1)
        with self.assertRaisesRegex(api.CommitError,'already has'):self.execute(self.plan(),runner)
        self.assertEqual(runner.call_count,1)

    def test_cleanup_rejects_an_unconfirmed_commit_before_calling_backend(self):
        plan=self.plan()
        operation=Path(plan['plan']['operation_directory'])
        operation.mkdir(parents=True)
        api.seal(operation/'result.json',dict(committed=None,outcome_unknown=True,version=None))
        runner=mock.Mock()
        args=dict(plan_file=plan['plan_file'],approved_plan_sha256=plan['plan_sha256'],execute=True)
        with self.assertRaisesRegex(api.CommitError,'confirmed commit version'):
            api.cleanup(args,self.config,runner)
        runner.assert_not_called()
        self.assertFalse((operation/'capture-cleanup.json').exists())

    def test_journal_grows_linearly_and_recovers_an_interrupted_tail(self):
        operation=self.folder/'events';operation.mkdir()
        approved='a'*64
        initial=dict(state='Подготовка',captures=[],order=[],created=[])
        writer=commit_journal.EventWriter(operation,approved,os.getpid(),initial)
        header=operation/'journal.json'
        original=header.read_bytes()
        sizes=[]
        for i in range(256):
            entry=dict(id=str(uuid.UUID(int=i+1)),new=True,date='',version=1)
            writer.append('Подготовка',entry,ordered=True,intent='capture')
            writer.append('Подготовка',dict(entry,date='2026-01-01T00:00:00'))
            if i in (127,255):sizes.append(writer.path.stat().st_size)
        self.assertEqual(header.read_bytes(),original)
        self.assertLess(sizes[1],sizes[0]*2.05)
        writer.append('Помещено',dict(entry,date='2026-01-01T00:00:00'),intent='release')
        with writer.path.open('ab') as stream:stream.write(b'{"incomplete"')
        final=api.read_commit_journal(operation,approved)
        self.assertEqual(final['revision'],513)
        self.assertTrue(final['incomplete_tail'])
        self.assertEqual(len(final['snapshot']['captures']),256)
        self.assertEqual(final['snapshot']['pending'],{entry['id']:'release'})
        with self.assertRaisesRegex(ValueError,'Cannot resume an incomplete'):
            commit_journal.EventWriter.resume(operation,api.unseal(header),approved)
        with self.assertRaisesRegex(ValueError,'changed during execution'):
            writer.append('Помещено')
        with writer.path.open('ab') as stream:stream.write(b'\n')
        with self.assertRaises(ValueError):api.read_commit_journal(operation,approved)

    def test_status_uses_current_repository_even_if_local_events_are_corrupt(self):
        plan=self.plan()
        operation=Path(plan['plan']['operation_directory']);operation.mkdir(parents=True)
        approved=plan['plan_sha256']
        snapshot=dict(state='Подготовка',captures=[],order=[],created=[])
        api.seal(operation/'journal.json',dict(schema=1,revision=2,owner={},snapshot=snapshot))
        self.assertEqual(api.read_commit_journal(operation,approved)['revision'],2)
        (operation/'journal.json').unlink()
        writer=commit_journal.EventWriter(operation,approved,os.getpid(),snapshot)
        writer.append('Готово')
        event=writer.path.read_bytes().replace('Готово'.encode(),'Отмена'.encode())
        writer.path.write_bytes(event)
        with self.assertRaisesRegex(ValueError,'chain mismatch'):
            api.read_commit_journal(operation,approved)
        runner=mock.Mock(return_value=self.probe)
        status=api.status(dict(plan_file=plan['plan_file'],plan_sha256=approved),self.config,runner)
        self.assertIn('journal_error',status)
        self.assertTrue(status['observed']['ready'])
        self.assertEqual(runner.call_args.args[0],'commit.inspect')

    def test_scoped_child_header_keeps_the_complete_native_children_proof(self):
        source=docs(CHILD,REPO)[0]
        cls=s.val(source[2])
        expected={cls:[ADDED,OTHER]}
        source[12]=metadata_context.children_row({cls:[ADDED]})
        with mock.patch('crs_tools.metadata.native_object_reader.stored_collections',return_value=expected) as body:
            self.assertTrue(api.verified_children(source,b'{0}',expected,descriptor_scope={CHILD,ADDED}))
            self.assertFalse(api.verified_children(source,b'{0}',expected,descriptor_scope={CHILD,OTHER}))
            self.assertFalse(api.verified_children(source,b'{0}',expected))
            self.assertEqual(body.call_count,1)
        with mock.patch('crs_tools.metadata.native_object_reader.stored_collections',return_value={cls:[ADDED]}):
            self.assertFalse(api.verified_children(source,b'{0}',expected,descriptor_scope={CHILD,ADDED}))

    def test_addressed_packet_proves_stored_collections_with_an_empty_header(self):
        for kind in ('DataProcessor','AccumulationRegister'):
            with self.subTest(kind=kind):
                docs_=docs(CHILD,REPO)
                header=docs_[0]
                header[2]=s.atom(class_id(kind))
                cls=next(row['item_class_id'] for row in metadata_structure.profile(kind)['collections']
                         if row['storage']=='stored_name')
                body=s.text_bytes([[s.atom(cls),s.atom(2),s.atom(ADDED),s.atom(OTHER)]])
                fields=addressed_content.addressed_child_group_proof(header,body)
                self.assertEqual(fields,dict(metadata_kind=kind,children={},
                                             native_children={cls:[ADDED,OTHER]},partial_children=True))
                proof=dict(id=CHILD,class_id=class_id(kind),body_sha256=api.digest(body),streams=[],**fields)
                api.validate_metadata_proof(proof)
                self.assertIsNone(api.child_proof_mismatch(header,body,proof))
                record=packet_builder.ObjectRecord(CHILD,s.text_bytes(docs_),s.compress(body))
                graph=packet_builder.final_graph({CHILD:docs_},{CHILD:docs_},[CHILD],set())
                packet=packet_builder.assemble(graph,[record])
                (self.prepared/'packet.bin').write_bytes(packet)
                descriptions=[packet_builder.describe_header(header)]
                dto=dict(verification=[proof],descriptions=descriptions,requested=descriptions,removed_ids=[])
                api.validate_packet_metadata(self.prepared,dto,self.folder)
                legacy={key:value for key,value in proof.items() if key not in ('native_children','partial_children')}
                with self.assertRaisesRegex(api.CommitError,'native_children proof differs from prepared packet'):
                    api.validate_packet_metadata(self.prepared,dict(dto,verification=[legacy]),self.folder)
                header[12]=metadata_context.children_row({cls:[ADDED]})
                self.assertIsNone(api.child_proof_mismatch(header,body,proof,descriptor_scope={ADDED}))
                self.assertEqual(api.child_proof_mismatch(header,body,proof,descriptor_scope={OTHER}),'children')
                header[12]=metadata_context.children_row({cls:[ADDED,OTHER]})
                reversed_body=s.text_bytes([[s.atom(cls),s.atom(2),s.atom(OTHER),s.atom(ADDED)]])
                self.assertEqual(api.child_proof_mismatch(header,reversed_body,proof),'native_children')
                current=base64.b64decode(snapshot(CHILD,docs_,reversed_body))
                with self.assertRaises(api.ReadbackMismatch) as raised:
                    api.verify_contents(current,CHILD,proof)
                self.assertEqual(raised.exception.field,'native_children')

    def test_lost_process_and_recorded_unknown_outcomes_never_resend(self):
        plan=self.plan();runner=mock.Mock(side_effect=RuntimeError('lost process'))
        with self.assertRaises(RuntimeError):self.execute(plan,runner)
        with self.assertRaises(api.CommitError) as raised:self.execute(plan,runner)
        self.assertEqual(raised.exception.code,'outcome_unknown');self.assertEqual(runner.call_count,1)

    def test_status_uses_send_intent_if_commit_process_left_no_result(self):
        plan=self.plan()
        with self.assertRaises(RuntimeError):self.execute(plan,mock.Mock(side_effect=RuntimeError('lost process')))
        operation=Path(plan['plan']['operation_directory'])
        approved=plan['plan_sha256']
        writer=commit_journal.EventWriter(operation,approved,os.getpid(),
            dict(state='Подготовка',captures=[],order=[],created=[]))
        params=dict(plan_file=plan['plan_file'],plan_sha256=approved)
        runner=mock.Mock(return_value=self.probe)
        api.status(params,self.config,runner)
        self.assertNotIn('verify_native',runner.call_args.args[1])
        writer.append('Отправка')
        api.status(params,self.config,runner)
        self.assertTrue(runner.call_args.args[1]['verify_native'])
        self.assertFalse((operation/'result.json').exists())

    def test_status_keeps_local_evidence_when_prepared_files_have_disappeared(self):
        plan=self.plan();self.execute(plan,lambda *_:dict(committed=True,outcome_unknown=False))
        (self.prepared/'packet.bin').unlink();runner=mock.Mock()
        result=api.status(dict(plan_file=plan['plan_file'],plan_sha256=plan['plan_sha256']),self.config,runner)
        self.assertTrue(result['result']['committed']);self.assertIn('observation_error',result);runner.assert_not_called()

    def test_status_reconciles_a_label_by_the_confirmed_version_without_writing(self):
        plan=self.plan(label='#STATUS')
        self.execute(plan,lambda *_:dict(committed=True,outcome_unknown=False,version=2,fully_completed=False))
        row=dict(name='#STATUS',comment='Synthetic commit',version=2)
        runner=mock.Mock(return_value=dict(version_labels=[row],commit_comment='Synthetic commit'))
        status=api.status(dict(plan_file=plan['plan_file'],plan_sha256=plan['plan_sha256']),self.config,runner)
        self.assertTrue(status['label_observed_verified'])
        self.assertTrue(status['commit_comment_verified'])
        self.assertEqual(runner.call_args.args[0],'commit.inspect')
        self.assertEqual(runner.call_args.args[1]['label_version'],2)

    def test_jira_comment_label_and_conflicts_are_reviewed(self):
        plan=api.make_plan(dict(prepared_directory=str(self.prepared),comment='#DEMO-42: Synthetic change'),self.config,lambda *_:self.probe)
        self.assertEqual(plan['plan']['label'],dict(name='#DEMO-42',comment='#DEMO-42: Synthetic change',status='planned',existing=[]))
        with self.assertRaises(api.CommitError):api.make_plan(dict(prepared_directory=str(self.prepared),comment='DEMO-42: Missing hash'),self.config,lambda *_:self.probe)
        self.probe.update(ready=False,conflicts=[CHILD]);runner=mock.Mock()
        with self.assertRaises(api.CommitError):self.execute(self.plan(),runner)
        runner.assert_not_called()

    def test_partial_baseline_effect_is_validated_and_included_in_approval(self):
        data=api.unseal(self.prepared/'prepared.json')
        data['partial_basis']=dict(baseline_id='a'*32,cache_directory=str(self.folder/'cache'),refresh_required=True)
        api.validate(data);api.seal(self.prepared/'prepared.json',data)
        plan=self.plan()['plan']
        self.assertEqual(plan['baseline_effect'],dict(updated=False,refresh_required=True,baseline_id='a'*32))
        for field,value in [('refresh_required',False),('baseline_id','bad'),('cache_directory','relative')]:
            wrong=copy.deepcopy(data);wrong['partial_basis'][field]=value
            with self.subTest(field=field),self.assertRaises(api.CommitError):api.validate(wrong)


class ReceiptRefreshTests(unittest.TestCase):
    def test_advancement_uses_receipt_cache_and_verified_packet(self):
        settings = dict(cache_directory='receipt-cache', receipt_id='a'*32)
        operation = SimpleNamespace(repo=object(), config=dict(cache_directory='other-cache'),
                                    data=dict(baseline_update=settings, packet_sha256='b'*64), result={})
        with mock.patch('crs_tools.cache.repository_cache.refresh', return_value=(None, {'generation': 'c'*32}, None)) as refresh, \
                mock.patch('crs_tools.workspace.repository_baseline.advance', return_value={'updated': True}) as advance:
            commit_execution.Execution._advance(operation)
        refresh.assert_called_once_with(operation.repo, 'receipt-cache')
        advance.assert_called_once_with(dict(settings, generation='c'*32), packet_sha256='b'*64)
        self.assertTrue(operation.result['baseline_updated'])


class LoopbackCommitTests(unittest.TestCase):
    def call_via_mcp(self, work, config, tool, args):
        path=work/'mcp-config.json'
        profile={key:config[key] for key in ('url','repository','platform','username','password_env','operation_timeout_seconds')}
        path.write_text(json.dumps(dict(schema=1,repositories=dict(lab=profile),
                        runtime=dict(state_directory=config['state_directory'],oscript=str(work/'missing-oscript.exe')))),
                        encoding='utf-8')
        messages=[dict(jsonrpc='2.0',id=1,method='initialize',
                       params=dict(protocolVersion=PROTOCOL,capabilities={},clientInfo={})),
                  dict(jsonrpc='2.0',method='notifications/initialized'),
                  dict(jsonrpc='2.0',id=2,method='tools/call',
                       params=dict(name=tool,arguments=dict(args,profile='lab')))]
        done=subprocess.run([sys.executable,str(ROOT/'tools/crs_mcp.py'),'--config',str(path),
                             '--workspace',str(work),'--allow-configuration-writes'],
                            input=b''.join(json.dumps(message).encode()+b'\n' for message in messages),
                            capture_output=True,timeout=60,check=True)
        reply=next(json.loads(line) for line in done.stdout.splitlines() if json.loads(line).get('id')==2)['result']
        self.assertFalse(reply['isError'],reply)
        return reply['structuredContent']['result']

    def run_case(self,fault='',owned=False,with_label=False,legacy_label=False,partial=False,legacy_hashes=False,
                 relation_proof=False,via_mcp=False,grouped=False,platform='8.5.1.1529',recover=False):
        calls=[];errors=[];state=dict(commits=0,captures=[],releases=[],full_statistics=0,head_after_release=NEW,
                                     capture_date='2026-01-01T00:00:00',readback_fixed=False,
                                     history_user=USER,extra_history_object=False)
        capture_counter_offset=1000 if platform=='8.5.1.1529' else 0
        missing_stream=fault=='missing_readback_stream'
        readback_failed=fault in ('readback','readback_group_changed') or missing_stream
        automatic=fault in ('lost_reply_recovered','lost_reply_capture_changed','lost_reply_wrong_history')
        lost_reply=automatic or fault in ('lost_reply','lost_reply_changed','lost_reply_unavailable')
        recovered_inline=automatic and fault!='lost_reply_wrong_history'
        unknown=lost_reply and not recovered_inline
        proven_capture=automatic or recover=='automatic_captures'
        state['history_unavailable']=lost_reply and not automatic
        state['head_not_visible']=fault=='lost_reply_recovered'
        captured={CHILD} if owned else set()
        labels={1:('#CRS-MCP','Previous version label')} if with_label else {}
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp);prepared=work/'prepared'
            source,native=artifact(prepared,relations={REPO:1} if relation_proof else None)
            after=dict(source,**native['descriptions'][0]);after.update(version=2,own_version=2,deleted=False)
            streams=native['fixture_streams'];body=native['fixture_body'];saved=copy.deepcopy(native['fixture_saved'])
            if legacy_hashes:native['verification'][0]['streams']=[dict(name=key,sha256=api.digest(raw)) for key,raw in streams.items()]
            saved[0][5]=saved[0][6]=s.atom(2)
            saved[0][7]=s.atom(uuid.UUID(bytes_le=bytes.fromhex(after['original'])[:16]))
            saved[0][8]=s.atom(uuid.UUID(bytes_le=bytes.fromhex(after['local'])[:16]))
            external_versions={row['name']:row['version'] for row in native['externals']}
            retained_hashes={row['name'] for row in native['externals'] if row['action']==0 and legacy_hashes}
            for i in range(1,len(saved[0][11]),2):
                version=external_versions[s.val(saved[0][11][i])]
                saved[0][11][i+1]=s.atom(uuid.UUID(bytes_le=bytes.fromhex(version)[:16]))
            hashes={row['name'] for row in native['verification'][0]['streams'] if 'sha256' in row}
            if missing_stream:
                missing,=hashes
                missing_snapshot=copy.deepcopy(saved)
                versions=missing_snapshot[0][11]
                remaining=[item for index in range(1,len(versions),2)
                           if s.val(versions[index])!=missing for item in versions[index:index+2]]
                missing_snapshot[0][11]=[s.atom(len(remaining)//2),*remaining]
                mismatch=dict(status='mismatch',object_id=CHILD,field='streams',stream=missing)
            before_rows={CHILD:source};after_rows={CHILD:after}
            if grouped:
                removed,created,created_docs,created_body=group_artifact(prepared,after,saved,body,streams)
                before_rows[OTHER]=removed;after_rows[ADDED]=created
                if fault=='retained_removal':after_rows[OTHER]=removed
            readback_requests=[];readback_batches=[];source_stream_requests=[]
            test=self
            class Handler(socketserver.BaseRequestHandler):
                def handle(inner):
                    try:
                        inner.request.settimeout(10);inner.request.sendall(bytes.fromhex('53f5c61a7b'));raw=b''
                        while not raw.endswith(END):
                            part=inner.request.recv(65536)
                            if not part:raise AssertionError('Truncated request')
                            raw+=part
                        request=E.fromstring(raw.split(b'\r\n\r\n',1)[1][:-4]);method=request.get('name');calls.append(method)
                        params=request.find(Q+'params');root=E.Element(Q+'call_return')
                        def value(node,key,v):return E.SubElement(node,Q+key,value=str(v).lower() if isinstance(v,bool) else str(v))
                        if method=='DevDepot_depotInfo':
                            value(E.SubElement(E.SubElement(root,Q+'info'),Q+'info'),'depotID',REPO)
                        elif method=='UserManager_depotUserByName':
                            user=E.SubElement(root,Q+'user');info=E.SubElement(user,Q+'info')
                            for k,v in dict(id=USER,name='test',password='synthetic',rights='1').items():value(info,k,v)
                            value(user,'online',False);value(user,'removed',False)
                        elif method=='DevDepot_latestVerID':
                            if state['commits'] and state['head_not_visible']:
                                state['head_not_visible']=False
                                value(root,'verID',OLD)
                            else:value(root,'verID',state['head_after_release'] if state['commits'] else OLD)
                        elif method=='DevDepot_devObjectsStatistic':
                            rows=after_rows if state['commits'] else before_rows;group=E.SubElement(root,Q+'statMap')
                            selected=params.find(Q+'objRefs/'+Q+'value')
                            if selected is None:state['full_statistics']+=1
                            for oid,r in rows.items():
                                if selected is not None and oid!=selected.get('value'):continue
                                item=E.SubElement(group,Q+'value');value(item,'first',oid);info=E.SubElement(item,Q+'second')
                                number=r['version']+capture_counter_offset if selected is not None and oid in captured else r['version']
                                date=state['capture_date']
                                if oid==ADDED and proven_capture:
                                    date='2026-01-01T00:00:30' if fault=='lost_reply_capture_changed' else '2026-01-01T00:00:03'
                                    if selected is not None and oid in captured and capture_counter_offset:number=1
                                for k,v in dict(verNum=number,revised=oid in captured,revisorID=USER if oid in captured else ZERO,
                                                reviseDate=date).items():value(info,k,v)
                        elif method=='DevDepot_versionObjects':
                            rows=after_rows if state['commits'] else before_rows;group=E.SubElement(root,Q+'objects')
                            if lost_reply and grouped and state['commits']:
                                rows=rows|{OTHER:dict(before_rows[OTHER],version=2,deleted=True)}
                            if state['extra_history_object']:
                                rows=rows|{OTHER:dict(after,id=OTHER)}
                            for oid,r in rows.items():
                                if str(r['version'])!=params.find(Q+'verNum').get('value'):continue
                                item=E.SubElement(group,Q+'value');value(item,'first',oid);info=E.SubElement(E.SubElement(item,Q+'second'),Q+'info')
                                ident=E.SubElement(info,Q+'_super');value(ident,'id',oid);value(ident,'classID',r['class_id'])
                                for k,f in [('name','name'),('pos','pos'),('verNum','version'),('selfVerNum','own_version'),('parentID','parent_id'),('ownerID','owner_id')]:value(info,k,r[f])
                                versions=E.SubElement(info,Q+'version');value(versions,'original',r['original']);value(versions,'local',r['local']);value(info,'removed',r.get('deleted',False))
                        elif method=='DevDepot_reviseDevObjects':
                            capture=params.find(Q+'revise').get('value')=='true'
                            oid=params.find(Q+'objects/'+Q+'value/'+Q+'first').get('value')
                            operation=Path(plan['plan']['operation_directory'])
                            evidence=api.read_commit_journal(operation,plan['plan_sha256'])
                            test.assertEqual(evidence['snapshot']['pending'][oid],'capture' if capture else 'release')
                            description=params.find(f'{Q}objects/{Q}value/{Q}second')
                            rows=after_rows if state['commits'] else before_rows
                            expected=rows[oid]['version']+(0 if capture else capture_counter_offset)
                            if oid==ADDED and proven_capture and not capture and capture_counter_offset:expected=1
                            test.assertEqual(description.find(Q+'verNum').get('value'),str(expected))
                            if capture:captured.add(oid)
                            else:captured.remove(oid)
                            state['captures' if capture else 'releases'].append(oid)
                            if fault=='release_head_advanced' and not capture:
                                state['head_after_release']=str(uuid.UUID(int=700))
                            if (fault=='capture_lost' and capture) or (fault=='release_lost' and not capture):return
                            E.SubElement(root,Q+'exc');result=E.SubElement(root,Q+'result');E.SubElement(result,Q+'unprocessed')
                            value(E.SubElement(E.SubElement(result,Q+'requested'),Q+'value'),'first',oid)
                        elif method=='DevDepot_commitObjects':
                            state['commits']+=1
                            test.assertEqual(params.find(Q+'code').get('value'),'Synthetic version')
                            test.assertEqual(params.find(Q+'comment').text,'Synthetic commit')
                            test.assertEqual(params.find(Q+'clientVerID').get('value'),OLD)
                            if grouped:
                                test.assertEqual(captured,{CHILD,OTHER})
                                test.assertEqual([row.get('value') for row in params.findall(f'{Q}features/{Q}value/{Q}first')],[ADDED,CHILD])
                                test.assertEqual(params.find(f'{Q}objectsToRemove/{Q}value/{Q}first').get('value'),OTHER)
                                test.assertEqual(base64.b64decode(params.findtext(Q+'data')),(prepared/'packet.bin').read_bytes())
                                captured.add(ADDED)
                                if fault!='retained_removal':captured.discard(OTHER)
                            if lost_reply:return
                            E.SubElement(root,Q+'exc');result=E.SubElement(root,Q+'result');E.SubElement(result,Q+'unprocessed')
                        elif method=='DevDepot_updateObjects' and not state['commits']:
                            requested=params.findall(f'{Q}changes/{Q}value')
                            entry,=requested
                            test.assertEqual(entry.find(Q+'first').get('value'),CHILD)
                            external=entry.find(f'{Q}second/{Q}externals')
                            selected={node.find(Q+'first').get('value'):node.find('.//'+Q+'verID').get('value')
                                      for node in external}
                            if selected:
                                test.assertEqual(selected,{name:external_versions[name] for name in retained_hashes})
                            source_stream_requests.append(set(selected))
                            E.SubElement(E.SubElement(root,Q+'snapshots'),Q+'data').text=snapshot(
                                CHILD,native['fixture_saved'],body,{name:streams[name] for name in selected})
                        elif method=='DevDepot_updateObjects':
                            changes=params.findall(f'{Q}changes/{Q}value')
                            readback_batches.append([row.find(Q+'first').get('value') for row in changes])
                            if fault=='lost_reply_unavailable':
                                inner.request.sendall(b'HTTP/1.1 503 Unavailable\r\nContent-Length: 0\r\n\r\n'+END)
                                return
                            if fault=='readback_limit' and len(changes)>1:
                                inner.request.sendall(b'HTTP/1.1 413 Too Large\r\nContent-Length: 0\r\n\r\n'+END)
                                return
                            parts=[]
                            for row in changes:
                                oid=row.find(Q+'first').get('value')
                                externals=row.find(f'{Q}second/{Q}externals')
                                requested={node.find(Q+'first').get('value') for node in externals}
                                if requested:
                                    test.assertEqual(requested,hashes)
                                    for node in externals:
                                        name=node.find(Q+'first').get('value')
                                        test.assertEqual(node.find('.//'+Q+'verID').get('value'),external_versions[name])
                                readback_requests.append((oid,requested))
                                if oid==ADDED:
                                    parts.append(snapshot(oid,created_docs,created_body))
                                else:
                                    changed_body=(fault in ('readback','lost_reply_changed') and not state['readback_fixed']
                                                  or fault=='readback_group_changed' and requested)
                                    raw_body=b'{1,"wrong"}' if changed_body else body
                                    header=missing_snapshot if missing_stream else saved
                                    parts.append(snapshot(oid,header,raw_body,{key:streams[key] for key in requested}))
                            if fault=='readback_subset' and len(parts)>1:
                                parts=parts[:1]
                            E.SubElement(E.SubElement(root,Q+'snapshots'),Q+'data').text=(
                                parts[0] if len(parts)==1 else joined_snapshots(parts))
                        elif method=='DevDepot_devDepotVersions':
                            if state['commits'] and state['history_unavailable']:
                                inner.request.sendall(b'HTTP/1.1 503 Unavailable\r\nContent-Length: 0\r\n\r\n'+END)
                                return
                            root=history_response([1,2,3] if state['commits'] else [1],labels,params.find(Q+'filter/'+Q+'onlyLabels').get('value')=='true')
                            for row in root.find(Q+'versions'):
                                if row.find(Q+'first').get('value')=='2':
                                    info=row.find(Q+'second/'+Q+'info')
                                    info.find(Q+'comment').text='Synthetic commit'
                                    info.find(Q+'userID').set('value',state['history_user'])
                                    info.find(Q+'code').set('value','Different' if fault=='lost_reply_wrong_history' else 'Synthetic version')
                                    info.find(Q+'date').set('value','2026-01-01T00:00:00')
                        elif method=='DevDepot_createVersionLabel':
                            test.assertEqual(params.find(Q+'verNum').get('value'),'2')
                            label=params.find(Q+'label');test.assertEqual(label.find(Q+'verNum').get('value'),'2')
                            test.assertEqual(label.find(Q+'name').get('value'),'#CRS-MCP')
                            test.assertEqual(label.find(Q+'comment').text,'Synthetic commit')
                            labels[2]=('#CRS-MCP','Synthetic commit')
                            if fault=='label_lost':return
                        else:raise AssertionError('Unexpected RPC '+str(method))
                        response=b'\xef\xbb\xbf'+E.tostring(root,encoding='utf-8')
                        inner.request.sendall(('HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n'%len(response)).encode()+response+END);inner.request.recv(1)
                    except BaseException as exc:errors.append(exc)
            class Server(socketserver.ThreadingTCPServer):allow_reuse_address=True;daemon_threads=True
            with Server(('127.0.0.1',0),Handler) as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    url='tcp://127.0.0.1:'+str(server.server_address[1])+'/test'
                    data=api.unseal(prepared/'prepared.json')
                    data['binding'].update(url=url,platform=platform);data['packet']['platform']=platform
                    if legacy_hashes:data['packet']['verification']=native['verification']
                    if partial:data['partial_basis']=dict(baseline_id='a'*32,cache_directory=str(work/'cache'),refresh_required=True)
                    api.seal(prepared/'prepared.json',data)
                    config=dict(url=url,repository='test',platform=platform,username='test',password_env='CRS_COMMIT_SYNTHETIC',
                                state_directory=str(work/'state'),python=sys.executable,operation_timeout_seconds=120)
                    def run(action,params):
                        try:return cli.backend(dict(schema=1,action=action,profile='lab',params=params),config)
                        except cli.CLIError as exc:raise AssertionError((exc.code,calls,errors)) from exc
                    with mock.patch.dict(os.environ,CRS_COMMIT_SYNTHETIC='loopback'):
                        params=dict(prepared_directory=str(prepared),comment='Synthetic commit')
                        if with_label:params['label']='#CRS-MCP'
                        plan=api.make_plan(params,config,run)
                        if legacy_label:
                            saved_plan=api.unseal(plan['plan_file']);saved_plan['label']=dict(name='#CRS-MCP',status='not_supported')
                            plan['plan_sha256']=api.seal(plan['plan_file'],saved_plan)
                        self.assertTrue(plan['plan']['ready'],plan)
                        if fault=='capture_race':captured.add(CHILD)
                        args=dict(plan_file=plan['plan_file'],approved_plan_sha256=plan['plan_sha256'],execute=True)
                        if fault=='staging_space':
                            require=file_exchange.OutputSpace.require
                            def without_space(space, size):
                                if space.purpose=='commit packet':
                                    raise ValueError('Insufficient disk space for commit packet')
                                require(space,size)
                            with mock.patch.object(file_exchange.OutputSpace,'require',without_space), self.assertRaises(api.CommitError) as raised:
                                api.execute(args,config,run)
                            self.assertEqual(raised.exception.code,'commit_failed')
                        elif fault=='journal_space':
                            consume=resource_limits.OutputSpace.consume
                            def without_journal_space(space,size):
                                if space.purpose=='commit journal':
                                    raise ValueError('Insufficient disk space for commit journal')
                                consume(space,size)
                            with mock.patch.object(resource_limits.OutputSpace,'consume',without_journal_space), \
                                    self.assertRaises(api.CommitError) as raised:
                                api.execute(args,config,run)
                            self.assertEqual(raised.exception.code,'commit_failed')
                        elif unknown or fault in ('capture_lost','capture_race','retained_removal'):
                            with self.assertRaises(api.CommitError) as raised:api.execute(args,config,run)
                            self.assertEqual(raised.exception.code,'outcome_unknown' if lost_reply or fault=='retained_removal' else 'commit_failed')
                            with self.assertRaises(api.CommitError):api.execute(args,config,run)
                        else:
                            result=self.call_via_mcp(work,config,'crs_changes_commit',args) if via_mcp else api.execute(args,config,run)
                            self.assertTrue(result['committed'],result)
                            self.assertEqual(result['version'],2)
                            self.assertEqual(result['readback_verified'],not readback_failed,result)
                            if fault=='readback':
                                self.assertEqual(result['native_readback'],
                                                 {'status':'mismatch','object_id':CHILD,'field':'body_sha256'})
                            if missing_stream:
                                self.assertEqual(result.get('native_readback'),mismatch)
                            self.assertEqual(result['fully_completed'],not readback_failed and not partial and not legacy_label
                                             and fault not in ('label_lost','release_lost','lost_reply_capture_changed'),result)
                            if partial:
                                self.assertFalse(result['baseline_updated']);self.assertEqual(result['phase'],'baseline_refresh_required')
                            if with_label:
                                expected=('not_supported' if legacy_label else 'outcome_unknown' if fault=='label_lost'
                                          else 'planned' if fault=='lost_reply_capture_changed' else 'verified')
                                self.assertEqual(result['label']['status'],expected,result)
                                if expected=='verified':self.assertEqual(result['label']['observed']['version'],2)
                            self.assertTrue(api.execute(args,config,run)['already_executed'])
                        state['history_unavailable']=False
                        before_status=len(calls)
                        operation=Path(plan['plan']['operation_directory'])
                        evidence={name:(operation/name).read_bytes()
                                  for name in ('attempt.json','result.json','journal.json','journal.events.jsonl','label.json')
                                  if (operation/name).is_file()}
                        status_args=dict(plan_file=plan['plan_file'],plan_sha256=plan['plan_sha256'])
                        if via_mcp and grouped:
                            status=self.call_via_mcp(work,config,'crs_changes_status',status_args)
                        else:
                            status=api.status(status_args,config,run)
                        self.assertEqual(evidence,{name:(operation/name).read_bytes() for name in evidence})
                        self.assertFalse({'DevDepot_reviseDevObjects','DevDepot_commitObjects','DevDepot_createVersionLabel'}
                                         & set(calls[before_status:]))
                        if unknown:
                            self.assertTrue(status['result']['outcome_unknown'])
                        native_readback=status['observed']['postconditions'].get('native_readback')
                        if fault in ('lost_reply_unavailable','readback_group_changed'):
                            self.assertEqual(native_readback,{'status':'unavailable'})
                        elif missing_stream:
                            self.assertEqual(native_readback,mismatch)
                        elif readback_failed or fault=='lost_reply_changed':
                            self.assertEqual(native_readback,{'status':'mismatch','object_id':CHILD,'field':'body_sha256'})
                        elif unknown:
                            self.assertEqual(native_readback,{'status':'verified'})
                        else:
                            self.assertIsNone(native_readback)
                        self.assertTrue(status['attempted'])
                        if fault=='staging_space':
                            self.assertEqual(status['result']['failure_code'],'staging_failed')
                            self.assertNotIn('journal',status)
                        elif fault!='capture_race':self.assertIn('journal',status)
                        if fault=='journal_space':
                            self.assertIn('journal_error',status['result'])
                            self.assertEqual(status['journal']['revision'],0)
                        if fault in ('capture_lost','release_lost'):
                            expected_intent='capture' if fault=='capture_lost' else 'release'
                            self.assertEqual(status['journal']['snapshot']['pending'],{CHILD:expected_intent})
                            self.assertFalse(status['journal']['incomplete_tail'])
                        elif fault not in ('staging_space','capture_race'):
                            self.assertEqual(status['journal']['snapshot']['pending'],{})
                        if with_label and not legacy_label and fault not in ('lost_reply_capture_changed','lost_reply_wrong_history') and not unknown:
                            self.assertEqual(status['label_attempt']['status'],'sending' if fault=='label_lost' else 'verified')
                        if legacy_label:self.assertNotIn('label_attempt',status)
                        if grouped:
                            postconditions=status['observed']['postconditions']
                            self.assertEqual(postconditions['matched_ids'],[CHILD,ADDED])
                            self.assertEqual(status['observed']['conflicts'],[])
                            kept=fault=='retained_removal'
                            self.assertEqual(postconditions['descriptors_match'],not kept)
                            self.assertEqual(postconditions['remaining_removed_ids'],[OTHER] if kept else [])
                            self.assertEqual(postconditions['version'],None if kept else 2)
                        if recover:
                            state['readback_fixed']=True
                            if recover=='changed':
                                state['capture_date']='2026-01-01T00:00:01'
                            if recover=='unconfirmed_release':
                                captured.add(CHILD)
                            if recover=='missing_reply_record':
                                (operation/'result.json').unlink()
                            if recover=='foreign_history':
                                state['history_user']=str(uuid.uuid4())
                            if recover=='foreign_objects':
                                state['extra_history_object']=True
                            before_cleanup=len(calls)
                            if recover in ('foreign_history','foreign_objects'):
                                with self.assertRaisesRegex(AssertionError,'commit_history_conflict'):
                                    api.cleanup(args,config,run)
                                self.assertNotIn('DevDepot_reviseDevObjects',calls[before_cleanup:])
                                self.assertFalse((operation/'capture-cleanup.json').exists())
                            else:
                                result=self.call_via_mcp(work,config,'crs_changes_cleanup',args) if via_mcp else api.cleanup(args,config,run)
                                self.assertTrue(result['readback_verified'])
                                self.assertEqual(result['version'],2)
                                if recover in ('changed','unconfirmed_release'):
                                    cleanup=dict(released=[],retained=[CHILD])
                                elif recover=='label_observed':
                                    cleanup=dict(released=[],retained=[])
                                elif recover=='automatic_captures':
                                    cleanup=dict(released=[ADDED,OTHER,CHILD],retained=[])
                                elif grouped:
                                    cleanup=dict(released=[OTHER],retained=[ADDED])
                                else:
                                    cleanup=dict(released=[CHILD],retained=[])
                                self.assertEqual(result['capture_cleanup'],cleanup)
                                if recover=='missing_reply_record':
                                    self.assertFalse((operation/'result.json').exists())
                                else:
                                    self.assertEqual((operation/'result.json').read_bytes(),evidence['result.json'])
                                self.assertNotIn(rpc.COMMIT,calls[before_cleanup:])
                                if with_label:
                                    self.assertEqual(result['label']['status'],'verified')
                                    self.assertEqual(calls[before_cleanup:].count('DevDepot_createVersionLabel'),
                                                     int(recover=='automatic_captures'))
                                else:
                                    self.assertNotIn('DevDepot_createVersionLabel',calls[before_cleanup:])
                                self.assertEqual(api.status(status_args,config,run)['cleanup'],result)
                                if not cleanup['retained']:
                                    after_cleanup=len(calls)
                                    self.assertTrue(api.cleanup(args,config,run)['already_executed'])
                                    self.assertEqual(len(calls),after_cleanup)
                finally:server.shutdown();thread.join()
            self.assertEqual(errors,[])
            if recover:
                self.assertEqual(state['commits'],1)
                if recover=='automatic_captures':
                    self.assertEqual(state['releases'],[ADDED,CHILD])
                    self.assertEqual(captured,set())
                    return calls
                unchanged=recover in ('changed','unconfirmed_release','foreign_history','foreign_objects')
                self.assertEqual(state['releases'],[] if recover in ('changed','foreign_history','foreign_objects')
                                 or grouped else [CHILD])
                self.assertEqual(captured,{CHILD,ADDED} if grouped else
                                 {CHILD} if unchanged else set())
                return calls
            if fault in ('staging_space','journal_space'):
                self.assertEqual((state['commits'],state['captures'],state['releases']),(0,[],[]))
                self.assertNotIn('DevDepot_reviseDevObjects',calls)
                self.assertNotIn(rpc.COMMIT,calls)
                return calls
            if fault in ('capture_race','capture_lost'):
                self.assertEqual((state['commits'],state['releases'],captured),(0,[],{CHILD}))
                self.assertEqual(state['captures'],[CHILD] if fault=='capture_lost' else [])
                return calls
            self.assertEqual(state['commits'],1)
            expected_captures=[] if owned else [CHILD]
            if grouped:expected_captures.append(OTHER)
            self.assertEqual(state['captures'],expected_captures)
            if grouped:
                if automatic:
                    changed=fault=='lost_reply_capture_changed'
                    wrong=fault=='lost_reply_wrong_history'
                    self.assertEqual(state['releases'],[] if wrong else [CHILD] if changed else [ADDED,CHILD])
                    self.assertEqual(captured,{ADDED,CHILD} if wrong else {ADDED} if changed else set())
                    self.assertEqual(calls.count('DevDepot_createVersionLabel'),0 if changed or wrong else 1)
                    return calls
                self.assertEqual(state['releases'],[] if fault=='retained_removal' or readback_failed or lost_reply
                                 else [ADDED] if owned else [ADDED,CHILD])
                remaining={CHILD,OTHER,ADDED} if fault=='retained_removal' else {CHILD,ADDED} if readback_failed or lost_reply else {CHILD} if owned else set()
                self.assertEqual(captured,remaining)
                if fault=='retained_removal':
                    self.assertEqual(readback_requests,[])
                elif fault=='lost_reply_unavailable':
                    self.assertEqual(readback_batches,[[CHILD,ADDED]])
                    self.assertEqual(readback_requests,[])
                elif missing_stream:
                    self.assertEqual(readback_batches,[[CHILD,ADDED]]*2)
                    self.assertEqual(readback_requests,[(CHILD,set()),(ADDED,set())]*2)
                elif fault in ('readback_limit','readback_subset'):
                    self.assertEqual(readback_batches,[[CHILD,ADDED],[CHILD],[CHILD],[ADDED]])
                    initial=[] if fault=='readback_limit' else [(CHILD,set()),(ADDED,set())]
                    self.assertEqual(readback_requests,initial+[(CHILD,set()),(CHILD,hashes),(ADDED,set())])
                else:
                    times=2 if readback_failed else 1
                    self.assertEqual(readback_batches,[[CHILD,ADDED],[CHILD]]*times)
                    self.assertEqual(readback_requests,[(CHILD,set()),(ADDED,set()),(CHILD,hashes)]*times)
                if fault=='':
                    self.assertLessEqual(state['full_statistics'],12)
                return calls
            self.assertEqual(state['releases'],[] if owned or readback_failed or lost_reply else [CHILD])
            self.assertEqual(captured,{CHILD} if owned or readback_failed or lost_reply else set())
            times=2 if readback_failed else 1
            self.assertEqual(readback_requests,[(CHILD,set())]*times if missing_stream else
                             [(CHILD,set()),(CHILD,hashes)]*times)
            self.assertEqual(source_stream_requests,([set(),retained_hashes] if legacy_hashes else [set()])*2)
            if legacy_hashes:self.assertEqual(hashes,streams.keys())
            else:self.assertLess(hashes,streams.keys())
            if with_label:
                self.assertEqual(calls.count('DevDepot_createVersionLabel'),0 if legacy_label else 1)
                self.assertEqual(labels[1],('#CRS-MCP','Previous version label'))
            return calls

    def test_mcp_capture_commit_native_readback_release_and_idempotent_result(self):self.run_case(via_mcp=True)

    def test_missing_readback_stream_reports_the_object_and_stream(self):
        for grouped in (False,True):
            with self.subTest(grouped=grouped):
                self.run_case('missing_readback_stream',grouped=grouped)

    def test_staging_space_failure_sends_no_capture_or_commit(self):self.run_case('staging_space')
    def test_journal_space_failure_sends_no_capture_or_commit(self):self.run_case('journal_space')
    def test_group_commit_creates_and_removes_objects_and_observes_postconditions(self):self.run_case(grouped=True,via_mcp=True)
    def test_group_commit_splits_only_the_readback_when_the_server_limits_the_batch(self):self.run_case('readback_limit',grouped=True)
    def test_group_commit_splits_a_valid_subset_response(self):self.run_case('readback_subset',grouped=True)
    def test_group_readback_rejects_a_changed_body_without_resending_packet(self):self.run_case('readback_group_changed',grouped=True)
    def test_group_release_refreshes_description_after_repository_head_changes(self):self.run_case('release_head_advanced',grouped=True)
    def test_newer_profile_uses_content_versions_when_rechecking_captures(self):self.run_case(platform='8.5.4.1878')
    def test_group_commit_with_retained_removal_is_unknown_and_reports_remaining_id(self):self.run_case('retained_removal',grouped=True)
    def test_prepared_legacy_hashes_still_verify_every_stream(self):self.run_case(legacy_hashes=True)

    def test_prepared_uuid_relation_readback_preserves_the_proof(self):self.run_case(relation_proof=True)
    def test_partial_basis_is_reported_as_refresh_required_without_repeating_put(self):self.run_case(partial=True)
    def test_preexisting_own_capture_is_preserved(self):self.run_case(owned=True)
    def test_group_cleanup_releases_only_operation_captures(self):self.run_case(owned=True,grouped=True)
    def test_lost_put_reply_retains_capture_and_never_resends(self):self.run_case('lost_reply')
    def test_lost_reply_finishes_commit_releases_new_capture_and_labels_version(self):
        self.run_case('lost_reply_recovered',grouped=True,with_label=True,via_mcp=True)

    def test_lost_reply_retains_a_new_capture_outside_the_commit_time(self):
        self.run_case('lost_reply_capture_changed',grouped=True,with_label=True)

    def test_lost_reply_with_wrong_configuration_version_does_not_finalize(self):
        self.run_case('lost_reply_wrong_history',grouped=True,with_label=True)

    def test_later_cleanup_releases_proven_automatic_capture_and_labels_version(self):
        self.run_case('lost_reply',grouped=True,with_label=True,recover='automatic_captures')

    def test_later_cleanup_confirms_a_lost_label_reply_without_retrying_it(self):
        self.run_case('label_lost',with_label=True,recover='label_observed')
    def test_group_lost_put_reply_is_verified_by_read_only_mcp_status(self):self.run_case('lost_reply',grouped=True,via_mcp=True)
    def test_group_lost_put_reply_reports_native_mismatch_or_missing_read(self):
        for fault in ('lost_reply_changed','lost_reply_unavailable'):
            with self.subTest(fault=fault):self.run_case(fault,grouped=True)
    def test_lost_capture_reply_retains_unconfirmed_capture_and_stops_before_commit(self):self.run_case('capture_lost')
    def test_lost_release_reply_keeps_the_release_intent_for_status(self):self.run_case('release_lost')
    def test_capture_by_same_user_after_plan_is_not_claimed_or_released(self):self.run_case('capture_race')
    def test_readback_mismatch_reports_committed_but_incomplete(self):self.run_case('readback')
    def test_confirmed_cleanup_rechecks_readback_and_releases_only_once(self):
        self.run_case('readback',recover=True,via_mcp=True)

    def test_confirmed_cleanup_keeps_a_new_capture_of_the_same_user(self):
        self.run_case('readback',recover='changed')

    def test_confirmed_cleanup_keeps_previous_and_unproven_captures(self):
        self.run_case('readback',owned=True,grouped=True,recover=True)

    def test_confirmed_cleanup_observes_a_lost_release_without_sending_again(self):
        self.run_case('release_lost',recover=True)

    def test_confirmed_cleanup_does_not_repeat_an_unconfirmed_release(self):
        self.run_case('release_lost',recover='unconfirmed_release')

    def test_cleanup_confirms_a_lost_commit_reply_without_sending_the_packet_again(self):
        self.run_case('lost_reply',recover=True)

    def test_cleanup_confirms_a_journaled_send_without_a_result_file(self):
        self.run_case('lost_reply',owned=True,grouped=True,recover='missing_reply_record')

    def test_cleanup_rejects_a_version_with_another_history_author(self):
        self.run_case('lost_reply',recover='foreign_history')

    def test_cleanup_rejects_a_version_with_an_unapproved_history_object(self):
        self.run_case('lost_reply',recover='foreign_objects')
    def test_label_targets_committed_version_and_preserves_previous_same_name(self):self.run_case(with_label=True)
    def test_lost_label_reply_keeps_commit_confirmed_and_never_resends(self):self.run_case('label_lost',with_label=True)
    def test_old_approved_plan_does_not_gain_an_unapproved_label_write(self):self.run_case(with_label=True,legacy_label=True)


if __name__=='__main__':unittest.main()
