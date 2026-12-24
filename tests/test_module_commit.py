"""One addressed module: compiler boundary, immutable object content and fail closed."""
import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import random
import sys
import tempfile
from types import SimpleNamespace
import unittest
import uuid
import zlib
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import module_commit as module
from crs_tools.formats import cf_records
from crs_tools.ibcmd import Driver
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import native_content
from crs_tools.formats import native_metadata as s
from crs_tools.build import addressed_modules, addressed_content
from crs_tools.changes import packet_builder
from crs_tools.repository import external_data
from crs_tools.formats.native_storage_file import FileStorage
from crs_tools.runtime import resource_limits
from crs_tools.formats import cf_container
from test_repository_cache import docs, snapshot, snapshot_descriptor, CHILD, ROOT, OLD, REPO
from crs_tools.agent import preparation as agent_preparation
from crs_tools.direct import workspace as direct_workspace
from crs_tools.changes import commit_artifacts
from crs_tools.changes import commit_inspection
from crs_tools.repository import repository_metadata


def native_module(text, info=b'\xef\xbb\xbf{3,1,0,"",0}'):
    with tempfile.TemporaryFile() as output:
        writer = cf_container.Container()
        writer.file = output
        writer.write_header(2)
        for name, raw in [('info', info), ('text', text.encode('utf-8-sig'))]:
            with tempfile.TemporaryFile() as member:
                member.write(raw)
                member.seek(0)
                writer.add_file(member, name, False)
        writer.write_table_off_content()
        output.seek(0)
        return output.read()


def long_module_text():
    rng = random.Random(387462)
    assignments = ''.join(f'    Результат = "Строка {index:05} {rng.getrandbits(52):013x}";\r\n'
                          for index in range(1300))
    return 'Процедура Тест()\r\n' + assignments + 'КонецПроцедуры\r\n'


class ModuleCommitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.exe = Path(self.tmp.name)/'compiler.exe'
        self.exe.write_bytes(b'placeholder')
        self.name = CHILD+'.0'
        self.other = CHILD+'.1'
        self.source_text = 'Процедура Тест()\r\nКонецПроцедуры\r\n'
        self.streams = {self.name: native_module(self.source_text), self.other: b'untouched opaque stream'}
        self.saved = docs(CHILD, ROOT, streams={name: OLD for name in self.streams})
        self.body = b'{1,"unchanged body"}'
        self.original = uuid.UUID(OLD).bytes_le+bytes(4)
        source = packet_builder.description(self.saved[0], self.original, self.original)
        source.update(version_number=1, self_version_number=1)
        self.request = dict(object_id=CHILD, platform='8.5.1.1529', repository='test', repository_version=OLD,
                            snapshot=snapshot(CHILD, self.saved, self.body, self.streams), source=source,
                            module_path='Ext/ObjectModule.bsl', module_text='Процедура НовыйТест()\r\nКонецПроцедуры\r\n',
                            compiler=dict(backend='ibcmd', executable=str(self.exe)))

    def pack(self, compiler, *args, info=None, target=None):
        self.assertEqual(args[0], 'module-blob-pack')
        self.assertIsNone(compiler.base)
        source = args[args.index('--text')+1].read_bytes()
        if '--base-blob' in args:
            base = s.inflate(args[args.index('--base-blob')+1].read_bytes())
            self.assertEqual(base, self.streams[self.name])
        # Two independent fake compiler runs must not encode the wall clock in member headers.
        with mock.patch.object(cf_container, 'epoch2int', return_value=638000000000000):
            raw = native_module(target or source.decode('utf-8-sig'), **({} if info is None else dict(info=info)))
        payload = s.compress(raw)
        args[-1].write_bytes(payload)
        return dict(output_bytes=len(payload), text_bytes=len(source), inner_bytes=len(raw),
                    info_bytes=len(module.module_companions(raw)['info']),
                    output_sha256=hashlib.sha256(payload).hexdigest())

    def prepare(self, request=None, execute=None):
        with mock.patch.object(Driver, 'execute', autospec=True, side_effect=execute or self.pack):
            return module.prepare(request or self.request)

    def test_plain_bsl_and_container_pack_without_cf(self):
        for plain in (False, True):
            streams = dict(self.streams)
            if plain:
                streams[self.name] = self.source_text.encode('utf-8-sig')
            request = dict(self.request, snapshot=snapshot(CHILD, self.saved, self.body, streams))
            with mock.patch.object(cf_records, 'write_fragment', side_effect=AssertionError), \
                    mock.patch.object(Driver, 'execute', autospec=True, side_effect=self.pack) as run:
                self.assertTrue(module.prepare(request)['has_changes'])
                run.assert_called_once()
                self.assertEqual('--base-blob' in run.call_args.args, not plain)

    def test_default_companions_reject_non_default_module_info_and_other_files(self):
        self.assertTrue(module.default_module_companions({}))
        self.assertTrue(module.default_module_companions(module.module_companions(self.streams[self.name])))
        custom=native_module(self.source_text,info=b'{3,1,0,"custom",0}')
        self.assertFalse(module.default_module_companions(module.module_companions(custom)))
        self.assertFalse(module.default_module_companions({'debug':b'other data'}))

    def test_text_only_module_accepts_the_stock_default_info(self):
        source={**self.streams,self.name:self.source_text.encode('utf-8-sig')}
        prepared=self.prepare(dict(self.request,snapshot=snapshot(CHILD,self.saved,self.body,source)))
        self.assertTrue(prepared['has_changes'])

    def test_module_blob_must_match_report_and_preserve_info(self):
        source_info = b'{3,1,0,"source-info",0}'
        source = native_module(self.source_text, info=source_info)
        target = self.request['module_text']
        for issue in ('hash', 'info'):
            with self.subTest(issue=issue):
                def pack(*args):
                    self.assertEqual(args[0], 'module-blob-pack')
                    info = b'{3,1,0,"edited-info",0}' if issue == 'info' else source_info
                    raw = native_module(target, info=info)
                    packed = s.compress(raw)
                    args[-1].write_bytes(packed)
                    return dict(output_bytes=len(packed), text_bytes=len(target.encode('utf-8-sig')),
                                info_bytes=len(info), inner_bytes=len(raw),
                                output_sha256='0'*64 if issue == 'hash' else hashlib.sha256(packed).hexdigest())

                compiler = mock.Mock()
                compiler.execute.side_effect = pack
                with self.assertRaisesRegex(ValueError, 'differs from its report' if issue == 'hash' else 'non-text'):
                    module.pack_with_source_info(compiler, Path(self.tmp.name)/issue, source, target)

    def test_module_recovery_requires_matching_origin_and_target_bsl(self):
        source = native_module(self.source_text, info=b'{3,1,0,"source-info",0}')
        compiled = native_module(self.request['module_text'])
        old, new = self.source_text.encode(), self.request['module_text'].encode()
        compiler = mock.Mock()
        for baseline, target, message in (
                (b'// wrong source', new, 'baseline differs'),
                (old, b'// wrong target', 'differs from requested BSL')):
            with self.subTest(message=message), self.assertRaisesRegex(module.ModuleCompanionMismatch, message):
                module.recover_source_info(compiler, Path(self.tmp.name)/'recover', source, compiled, baseline, target)
        compiler.execute.assert_not_called()

    def test_one_final_packet_preserves_exact_body_metadata_and_other_stream_versions(self):
        self.request['expected_source_sha256'] = hashlib.sha256(self.source_text.encode('utf-8')).hexdigest()
        with mock.patch.object(module.packet_builder, 'assemble', wraps=packet_builder.assemble) as assemble:
            result = self.prepare()
        self.assertEqual(assemble.call_count, 1)
        obj = assemble.call_args[0][1][0]
        self.assertEqual(obj.body, s.compress(self.body))
        self.assertEqual([name for name, _ in obj.externals], [self.name])
        m = s.Parser(obj.metadata.decode('utf-8-sig')).documents()[0]
        for index in (1,2,3,4,9,10,12,13,14,15,16):
            self.assertEqual(s.render(m[index]), s.render(self.saved[0][index]))
        self.assertEqual([(v['name'], v['action']) for v in result['externals']], [(self.name,1),(self.other,0)])
        self.assertEqual(result['externals'][1]['version'], self.original.hex())
        self.assertEqual(result['changed_ids'], [CHILD])
        self.assertFalse(result['new_ids'] or result['removed_ids'])
        self.assertFalse(result['review']['captured'] or result['review']['committed'])

    def revision6_source(self):
        source=copy.deepcopy(self.saved)
        m=source[0]
        original=bytes(range(20))
        local=bytes(range(20,40))
        kept=bytes(range(40,60))
        m[0]=s.atom(6)
        for index,value in ((7,original),(8,local)):
            m[index]=s.atom(base64.b64encode(value).decode())
        refs=m[11]
        refs[2]=s.atom(base64.b64encode(hashlib.sha1(s.compress(self.streams[self.name])).digest()).decode())
        refs[4]=s.atom(base64.b64encode(kept).decode())
        description=packet_builder.description(m,original,local)
        description.update(version_number=1,self_version_number=1)
        return source, description, original, local, kept

    def test_revision6_module_preserves_owner_and_hashes_only_the_changed_stream(self):
        source, description, original, local, kept = self.revision6_source()
        request=dict(self.request,source=description,snapshot=snapshot(CHILD,source,self.body,self.streams))
        with mock.patch.object(module.packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
            result=self.prepare(request)
        packet=assemble.call_args[0][1][0]
        sent=s.Parser(packet.metadata.decode('utf-8-sig')).documents()
        self.assertEqual(result['source_metadata_revision'],6)
        self.assertEqual(packet.body,s.compress(self.body))
        self.assertEqual(repository_metadata.version_bytes(sent[0],7),original)
        new_local=repository_metadata.version_bytes(sent[0],8)
        self.assertNotEqual(new_local,local)
        self.assertEqual(result['descriptions'][0]['local'],new_local.hex())
        (key,payload),=packet.externals
        self.assertEqual(key,self.name)
        self.assertEqual(repository_metadata.stream_versions(sent[0]),{
            self.name:hashlib.sha1(payload).hexdigest(),self.other:kept.hex(),
        })
        self.assertEqual({row['name']:row['version'] for row in result['externals']},{
            self.name:hashlib.sha1(payload).hexdigest(),self.other:kept.hex(),
        })
        data=s.decode_storage(snapshot(CHILD,sent,self.body,{self.name:s.inflate(payload)}))
        commit_artifacts.verify_contents(data,CHILD,result['verification'][0],source_metadata_revision=6)
        row=dict(result['descriptions'][0],version=2)
        source_rows={CHILD:dict(version=1)}
        self.assertTrue(commit_inspection.target_state(result,source_rows,REPO,{CHILD:row},{})['descriptors_match'])
        row['local']=row['local'][:32]+'ff'*4
        self.assertFalse(commit_inspection.target_state(result,source_rows,REPO,{CHILD:row},{})['descriptors_match'])

        # A long module distinguishes the platform setting from zlib's default.
        target = long_module_text()
        request.update(platform='8.3.27.1936', module_text=target)
        with mock.patch.object(module.packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
            result = self.prepare(request)
        packet = assemble.call_args[0][1][0]
        self.assertEqual(packet.body,s.compress(self.body))
        (name, payload), = packet.externals
        raw = s.inflate(payload)
        self.assertEqual(module.snapshot_module_text(raw,request['module_path']),target)
        encoder = zlib.compressobj(6, zlib.DEFLATED, -15, 9)
        expected = encoder.compress(raw) + encoder.flush()
        self.assertNotEqual(expected, s.compress(raw))
        self.assertEqual((name, payload), (self.name, expected))
        stream_version = hashlib.sha1(expected).hexdigest()
        sent = s.Parser(packet.metadata.decode('utf-8-sig')).documents()
        self.assertEqual(repository_metadata.stream_versions(sent[0]), {
            self.name:stream_version, self.other:kept.hex(),
        })
        self.assertEqual({row['name']:row['version'] for row in result['externals']}, {
            self.name:stream_version, self.other:kept.hex(),
        })
        for field in ('original','local'):
            wrong=dict(description,**{field:description[field][:32]+'ff'*4})
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,'version mismatch'):
                self.prepare(dict(request,source=wrong))

    def test_addressed_module_group_uses_the_same_revision6_packing_as_single_module(self):
        saved, description, _, _, kept = self.revision6_source()
        target = long_module_text()
        working = Path(self.tmp.name)
        path = 'Catalogs/Sample/Ext/ObjectModule.bsl'
        (working/path).parent.mkdir(parents=True)
        (working/path).write_bytes(target.encode('utf-8'))
        context = SimpleNamespace(oid=CHILD, owners={self.name: CHILD}, frames={CHILD: None},
            image={CHILD: self.body}, objects={CHILD: saved}, snapshot_descriptors={CHILD: description},
            read=lambda selected: {key: self.streams[key] for key in selected})
        bindings = {path: (CHILD, self.name, False)}
        platform = '8.3.27.1936'
        request = dict(self.request,platform=platform,module_text=target,source=description,
                       snapshot=snapshot(CHILD,saved,self.body,self.streams))
        with mock.patch.object(module.packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
            self.prepare(request)
        (stream, expected), = assemble.call_args[0][1][0].externals
        raw = s.inflate(expected)
        self.assertEqual(stream, self.name)
        self.assertNotEqual(expected, s.compress(raw))

        request['executable'] = str(self.exe)
        with mock.patch.object(addressed_modules,'bind_module_paths',return_value=bindings), \
             mock.patch.object(cf_records,'write_fragment',side_effect=AssertionError), \
             mock.patch.object(Driver,'execute',autospec=True,side_effect=self.pack), \
             mock.patch.object(addressed_content,'finalize') as finalize:
            addressed_modules.prepare_module_group(request,context,working,addressed_modules.partial_baseline.scan(working),
                                               {path},working,{})
        content = finalize.call_args.args[1][CHILD]
        (name, payload), = content.streams
        self.assertEqual(name, stream)
        self.assertTrue(payload == expected, 'Addressed group packed the same compiler output differently')
        self.assertEqual(content.body, self.body)
        self.assertEqual(repository_metadata.stream_versions(content.docs[0]), {
            self.name: hashlib.sha1(expected).hexdigest(), self.other: kept.hex()})
        self.assertEqual([(row['name'],row['action']) for row in content.externals], [(self.name,1),(self.other,0)])

    def test_existing_cfe_module_is_repacked_before_writing_the_native_packet(self):
        from crs_tools.changes import extension_commit
        from crs_tools.changes import extension_image
        from test_extension_preparation import build

        saved, _, _, _, kept = self.revision6_source()
        raw = native_module(long_module_text())
        platform = '8.3.27.1936'
        candidate = Path(self.tmp.name)/'target.cfe'
        build(candidate,layout='{216,0,{80327,0}}',**{self.name:raw})
        image = extension_image.read(candidate)
        source = snapshot(CHILD,saved,self.body,self.streams)
        binding = SimpleNamespace(index=external_data.VersionIndex(s.decode_storage(source)),
                                  records={self.name:dict(object_id=CHILD)})
        with mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
            dto, _ = extension_commit.prepare(binding,candidate,image,[self.name],repository='Test',version=REPO,
                                               platform=platform,configuration_version='1',output=None)
        cfe_input = dict(extension_image.read_packed(candidate,image,{self.name}))[self.name]
        record, = assemble.call_args.args[1]
        (name, payload), = record.externals
        encoder = zlib.compressobj(6,zlib.DEFLATED,-15,9)
        expected = encoder.compress(raw)+encoder.flush()
        self.assertNotEqual(cfe_input,expected)
        self.assertEqual(name,self.name)
        self.assertTrue(payload == expected, 'CFE packet does not use the native module compression')
        self.assertEqual(record.body,s.compress(self.body))
        versions = {self.name:hashlib.sha1(expected).hexdigest(),self.other:kept.hex()}
        self.assertEqual(repository_metadata.stream_versions(s.Parser(record.metadata.decode('utf-8-sig')).documents()[0]),versions)
        self.assertEqual({row['name']:row['version'] for row in dto['externals']},versions)

    def test_module_packing_validates_supplied_payloads_and_preserves_other_asset_bytes(self):
        saved, _, _, _, _ = self.revision6_source()
        raw = native_module(long_module_text())
        platform = '8.3.27.1936'
        packed_asset = s.compress(self.streams[self.other],mem_level=5)
        updates = {self.name:raw,self.other:self.streams[self.other]}
        packed = {self.name:s.compress(raw),self.other:packed_asset}
        cfe = native_content.compiled_stream_updates(copy.deepcopy(saved),saved,self.body,CHILD,updates,
            packed_versions=True,packed_updates=packed,platform=platform)
        self.assertEqual(dict(cfe.streams)[self.other],packed_asset)
        self.assertEqual(repository_metadata.stream_versions(cfe.docs[0]),
            {name:hashlib.sha1(payload).hexdigest() for name,payload in cfe.streams})
        with self.assertRaisesRegex(ValueError,'Packed stream differs'):
            native_content.compiled_stream_updates(copy.deepcopy(saved),saved,self.body,CHILD,updates,
                packed_versions=True,packed_updates=dict(packed,**{self.name:packed_asset}),platform=platform)

    def test_addressed_root_module_uses_the_verified_feature_and_keeps_sibling_versions(self):
        from crs_tools.build import addressed_root_resources
        from test_configuration_root import FEATURE, OID, OTHER, body, frame

        platform = '8.3.27.2342'
        root, _ = frame()
        root_body = s.text_bytes(body())
        edited = {FEATURE+suffix for suffix in ('.0', '.5', '.6', '.7')}
        other = OTHER+'.7'
        sibling = FEATURE+'.8'
        kept = '31'*20
        root.docs[0][0] = s.atom(6)
        root.docs[0][13] = [s.atom(2), s.atom(FEATURE), s.atom(OTHER)]
        root.docs[0][11] = [s.atom(1), s.atom(sibling, True), s.atom(base64.b64encode(bytes.fromhex(kept)).decode())]
        root.saved = copy.deepcopy(root.docs)
        context = SimpleNamespace(root=OID, frames={OID: root})
        raw = native_module(long_module_text())
        encoder = zlib.compressobj(6, zlib.DEFLATED, -15, 9)
        expected = encoder.compress(raw)+encoder.flush()
        default = s.compress(raw)
        self.assertNotEqual(default, expected)

        with mock.patch.object(addressed_root_resources.lifecycle, 'opaque_root_links', return_value={}):
            bound = addressed_root_resources.bind_root_resources(
                dict(platform=platform), context, {OID: root_body}, dict.fromkeys(edited | {other}, raw),
                {}, {}, {}, native_snapshot=None)
        content = bound.contents[OID]
        packed = {**dict.fromkeys(edited, expected), other: default}
        self.assertEqual(dict(content.streams), packed)
        versions = {key: hashlib.sha1(data).hexdigest() for key, data in packed.items()}
        versions[sibling] = kept
        self.assertEqual(repository_metadata.stream_versions(content.docs[0]), versions)
        self.assertEqual({row['name']: row['version'] for row in content.externals}, versions)
        self.assertEqual([row['name'] for row in content.externals if row['action'] == 0], [sibling])
        self.assertEqual(content.body, root_body)

        root.docs[0][13] = root.saved[0][13] = [s.atom(1), s.atom(OTHER)]
        root.docs[0][11] = root.saved[0][11] = [s.atom(0)]
        with self.assertRaisesRegex(ValueError, 'Invalid native configuration module owner'):
            native_content.compiled_stream_updates(root.docs, root.saved, root_body, OID, {other: raw}, platform=platform)

    def test_native_packet_file_matches_memory_and_checks_limits_before_publication(self):
        graph=[[s.atom(0)] for _ in range(15)]
        body=random.Random(23).randbytes(2*1024*1024+1)
        records=[packet_builder.ObjectRecord(CHILD,b'metadata',body,((CHILD+'.0',body),))]
        expected=packet_builder.assemble(graph,records)
        output=Path(self.tmp.name)/'packet.bin'
        with resource_limits.scope({}),mock.patch.dict(resource_limits.DEFAULTS,packet_bytes=1024,storage_bytes=1024):
            fields,payload=packet_builder.preparation_payload(graph,iter(records),output)
        self.assertEqual(fields,dict(packet_file=str(output),packet_sha256=hashlib.sha256(expected).hexdigest()))
        self.assertEqual(output.read_bytes(),expected)
        self.assertEqual(packet_builder.payload_digest(payload),hashlib.sha256(expected).hexdigest())
        with self.assertRaisesRegex(ValueError,'already exists'):
            packet_builder.assemble(graph,records,output=output)
        self.assertEqual(output.read_bytes(),expected)
        failed=output.with_name('failed.bin')
        for policy in (dict(packet_bytes=len(expected)-1),dict(storage_bytes=len(body)),dict(record_bytes=len(body)-1)):
            with self.subTest(policy=policy),resource_limits.scope(policy),self.assertRaises(ValueError):
                packet_builder.assemble(graph,iter(records),output=failed)
            self.assertFalse(failed.exists())
            self.assertFalse(list(output.parent.glob('crs-package-*')))

        require_space=resource_limits.OutputSpace.require
        def reserve_space(space,size):
            if space.purpose=='prepared commit packet':
                raise ValueError('Insufficient disk space for packet')
            require_space(space,size)

        with mock.patch.object(resource_limits.OutputSpace,'require',reserve_space),self.assertRaisesRegex(ValueError,'Insufficient disk space'):
            packet_builder.assemble(graph,iter(records),output=failed)
        self.assertFalse(failed.exists())
        self.assertFalse(list(output.parent.glob('crs-package-*')))

    def test_module_preparation_returns_a_file_without_base64_packet(self):
        output=Path(self.tmp.name)/'packet.bin'
        result=self.prepare(dict(self.request,packet_output=output))
        self.assertNotIn('data',result)
        self.assertEqual(Path(result['packet_file']),output)
        self.assertEqual(result['review']['packet_sha256'],resource_limits.file_digest(output))

    def file_index(self, streams):
        path=Path(self.tmp.name)/'selected-snapshot.bin'
        path.write_bytes(base64.b64decode(snapshot(CHILD,self.saved,self.body,streams)))
        return external_data.VersionIndex(FileStorage(path))

    def test_agent_requests_only_module_and_preserves_every_sibling_version(self):
        index=self.file_index({self.name:self.streams[self.name]})
        repository=mock.Mock()
        repository.session.platform=self.request['platform']
        repository.session.alias=self.request['repository']
        repository.session.version.return_value=OLD
        descriptor=dict(snapshot_descriptor(CHILD,self.saved),deleted=False)
        repository.descriptions.return_value={CHILD:descriptor}
        repository.repository_id.return_value=REPO
        repository.read_snapshot.return_value=index
        output=Path(self.tmp.name)/'prepare';output.mkdir()
        params=dict(object_id=CHILD,module_path=self.request['module_path'],module_text=self.request['module_text'],
                    expected_source_sha256=hashlib.sha256(self.source_text.encode('utf-8')).hexdigest(),
                    output_directory=output)
        config=dict(ibcmd=str(self.exe),url='tcp://127.0.0.1:1/test')
        with mock.patch.object(Driver,'execute',autospec=True,side_effect=self.pack), \
                mock.patch.object(s,'decode_storage',side_effect=AssertionError('Unexpected base64 snapshot')):
            prepared=agent_preparation.prepare_module(repository,params,config)
        repository.read_snapshot.assert_called_once_with(descriptor,OLD,with_streams=False,stream_names={self.name})
        self.assertEqual(prepared['plan']['preserved_streams'],[self.other])
        self.assertEqual(prepared['plan']['source_snapshot_sha256'],resource_limits.file_digest(index.payloads.path))
        from crs_tools.changes import commit_artifacts
        saved=commit_artifacts.artifact(output)
        externals=saved['packet']['externals']
        self.assertEqual([(row['name'],row['action']) for row in externals],[(self.name,1),(self.other,0)])
        self.assertEqual(externals[1]['version'],self.original.hex())
        self.assertEqual(saved['packet']['verification'][0]['body_sha256'],hashlib.sha256(self.body).hexdigest())

    def test_direct_module_compiles_only_selected_stream_and_checks_input_descriptor(self):
        repository = mock.Mock()
        repository.session.platform = self.request['platform']
        repository.session.alias = self.request['repository']
        repository.session.version.return_value = OLD
        descriptor = dict(snapshot_descriptor(CHILD, self.saved), deleted=False)
        repository.descriptions.return_value = {CHILD: descriptor}
        repository.read_snapshot.return_value = self.file_index({self.name: self.streams[self.name]})
        output = Path(self.tmp.name) / 'direct-packet.bin'
        data = dict(object=descriptor, module_path=self.request['module_path'],
                    module_text=self.request['module_text'], compiler=self.request['compiler'], packet_output=output)
        with mock.patch.object(Driver, 'execute', autospec=True, side_effect=self.pack):
            result = direct_workspace.prepare_module(repository, data)
        self.assertTrue(result['has_changes'])
        self.assertNotIn('data', result)
        self.assertEqual(Path(result['packet_file']),output)
        self.assertEqual(result['review']['packet_sha256'],resource_limits.file_digest(output))
        self.assertEqual(result['source'], descriptor)
        self.assertEqual(result['review']['preserved_streams'], [self.other])
        repository.read_snapshot.assert_called_once_with(descriptor, OLD, with_streams=False, stream_names={self.name})
        repository.check_version.assert_called_once_with(OLD)
        with self.assertRaisesRegex(ValueError, 'устарело'):
            direct_workspace.prepare_module(repository, dict(data, object=dict(descriptor, version=2)))

        unchanged = output.with_name('unchanged.bin')
        with mock.patch.object(Driver, 'execute') as compile:
            result = direct_workspace.prepare_module(repository,dict(data,module_text=self.source_text,packet_output=unchanged))
        compile.assert_not_called()
        self.assertFalse(result['has_changes'])
        self.assertFalse(unchanged.exists())

        rejected = output.with_name('rejected.bin')
        repository.check_version.side_effect = ValueError('Repository changed')
        with mock.patch.object(Driver, 'execute', autospec=True, side_effect=self.pack):
            with self.assertRaisesRegex(ValueError,'Repository changed'):
                direct_workspace.prepare_module(repository,dict(data,packet_output=rejected))
        self.assertFalse(rejected.exists())
        self.assertFalse(list(output.parent.glob('crs-workspace-packet-*')))

    def test_module_read_requires_a_current_descriptor_and_never_replaces_output(self):
        repository=mock.Mock()
        repository.session.platform=self.request['platform']
        repository.session.alias=self.request['repository']
        repository.session.version.return_value=OLD
        descriptor=dict(snapshot_descriptor(CHILD,self.saved),deleted=False)
        destination=Path(self.tmp.name)/'original.bsl'
        params=dict(object_id=CHILD,module_path=self.request['module_path'],output_file=destination)
        for scenario in ('descriptor','version','destination'):
            with self.subTest(scenario=scenario):
                repository.descriptions.side_effect=[{CHILD:descriptor}] * 2
                repository.check_version.side_effect=[None,None]
                index=self.file_index({self.name:self.streams[self.name]})
                repository.read_snapshot.return_value=index
                if scenario=='descriptor':
                    repository.descriptions.side_effect=[{CHILD:descriptor},{CHILD:dict(descriptor,version=2)}]
                    expected=ValueError
                elif scenario=='version':
                    repository.check_version.side_effect=[None,ValueError('Repository changed during object read')]
                    expected=ValueError
                else:
                    def competing_output(_):
                        if repository.check_version.call_count==2:
                            destination.write_bytes(b'local edit')
                    repository.check_version.reset_mock()
                    repository.check_version.side_effect=competing_output
                    expected=FileExistsError
                with self.assertRaises(expected):
                    agent_preparation.read_module(repository,params)
                self.assertFalse(index.payloads.path.exists())
                if scenario=='destination':
                    self.assertEqual(destination.read_bytes(),b'local edit')
                else:
                    self.assertFalse(destination.exists())

    def test_file_backed_module_requires_exactly_selected_stream(self):
        request=dict(self.request)
        request.pop('snapshot')
        for streams in ({self.other:self.streams[self.other]},self.streams):
            with self.subTest(streams=streams.keys()),mock.patch.object(Driver,'execute') as execute:
                with self.assertRaisesRegex(ValueError,'exactly the selected module'):
                    module.prepare(request,snapshot_index=self.file_index(streams))
                execute.assert_not_called()

    def test_noop_returns_no_packet_and_does_not_invoke_compiler(self):
        request = dict(self.request, module_text=self.source_text)
        with mock.patch.object(Driver, 'execute') as execute:
            result = module.prepare(request)
        execute.assert_not_called()
        self.assertFalse(result['has_changes'])
        self.assertNotIn('data', result)
        self.assertEqual(result['review']['diff'], '')

    def test_source_hash_is_checked_before_compilation_even_for_noop(self):
        for target in (self.request['module_text'], self.source_text):
            with mock.patch.object(Driver, 'execute') as execute:
                with self.assertRaisesRegex(ValueError, 'hash differs'):
                    module.prepare(dict(self.request, expected_source_sha256='0'*64, module_text=target))
            execute.assert_not_called()

    def test_stale_descriptor_rejects_changes_to_identity_names_versions_and_graph_position(self):
        for key, value in dict(name='renamed', pos=1, original='0'*40, local='0'*40,
                               class_id=ROOT, parent_id=CHILD, owner_id=ROOT,
                               version_number=2, self_version_number=2).items():
            request = copy.deepcopy(self.request)
            request['source'][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError): self.prepare(request)

    def test_missing_corrupt_incomplete_and_foreign_snapshots_are_rejected(self):
        candidates = ['bad base64', base64.b64encode(base64.b64decode(self.request['snapshot'])[:-2]).decode(),
                      snapshot(CHILD, self.saved, self.body, {self.name: self.streams[self.name]}),
                      snapshot(ROOT, docs(ROOT, s.ZERO), self.body)]
        for candidate in candidates:
            with self.subTest(candidate=candidate[:12]), self.assertRaises((ValueError, KeyError)):
                self.prepare(dict(self.request, snapshot=candidate))

    def test_module_routes_are_exact_and_forms_do_not_fall_back_to_raw_assets(self):
        for path in ('Ext/Unknown.bsl','Ext/Form.xml','Ext/../Ext/ObjectModule.bsl', 'Ext\\ObjectModule.bsl','/Ext/ObjectModule.bsl'):
            with self.subTest(path=path), self.assertRaises(ValueError): self.prepare(dict(self.request, module_path=path))
        for kind in ('CatalogForm','CommonForm'):
            with self.assertRaises(ValueError): module.route(kind, 'Ext/Form/Module.bsl')
            self.assertEqual(module.module_stream(CHILD,metadata_identifiers.class_id(kind),module.FORM_MODULE_PATH),
                             (kind,self.name))
        with self.assertRaisesRegex(ValueError,'does not match a managed form'):
            module.module_stream(CHILD,metadata_identifiers.class_id('Catalog'),module.FORM_MODULE_PATH)

    def managed_form_request(self):
        stored=Path(__file__).with_name('fixtures')/'native_pvr_standard_tables.json'
        fixture=json.loads(zlib.decompress(base64.b64decode(json.loads(stored.read_text(encoding='utf-8'))['zlib'])))
        case=next(row for row in fixture['cases'] if row['phase']=='leading-cross-linked')
        native=b'\xef\xbb\xbf'+case['interface'].encode('utf-8')
        saved=copy.deepcopy(self.saved)
        saved[0][2]=s.atom(metadata_identifiers.class_id('ChartOfCalculationTypesForm'))
        streams=dict(self.streams,**{self.name:native})
        source=packet_builder.description(saved[0],self.original,self.original)
        source.update(version_number=1,self_version_number=1)
        original=module.snapshot_module_text(native,module.FORM_MODULE_PATH)
        request=dict(self.request,source=source,snapshot=snapshot(CHILD,saved,self.body,streams),
                     module_path=module.FORM_MODULE_PATH,module_text='\r\n'+original,
                     expected_source_sha256=hashlib.sha256(original.encode()).hexdigest())
        return request,native

    def test_embedded_module_compiler_must_keep_all_surrounding_bytes(self):
        request,native=self.managed_form_request()

        def altered_layout(compiler,*args):
            self.assertEqual(args[:2],('cf','load'))
            source=cf_records.read_fragment(args[5])
            self.assertEqual(source[self.name],native)
            source[self.name]=native+b'\n'
            cf_records.write_fragment(args[3],source)

        output=Path(self.tmp.name)/'forbidden.bin'
        with self.assertRaisesRegex(ValueError,'changed native layout'):
            self.prepare(dict(request,packet_output=output),execute=altered_layout)
        self.assertFalse(output.exists())

    def test_historical_embedded_module_reads_the_form_stream(self):
        request,native=self.managed_form_request()
        _,_,saved,_,_,_,_,_=module.read_source(request)
        source=dict(snapshot_descriptor(CHILD,saved),deleted=False)
        path=Path(self.tmp.name)/'historical-snapshot.bin'
        path.write_bytes(base64.b64decode(snapshot(CHILD,saved,self.body,{self.name:native})))
        repository=mock.Mock()
        repository.session.platform=request['platform']
        repository.session.alias=request['repository']
        repository.session.version.return_value=OLD
        repository.read_snapshot.return_value=external_data.VersionIndex(FileStorage(path))
        params=dict(object_id=CHILD,module_path=module.FORM_MODULE_PATH,version=2,
                    output_directory=Path(self.tmp.name)/'restore')
        row=dict(id=OLD,number=2)
        with mock.patch('crs_tools.changes.native_history.History') as history, \
                mock.patch.object(agent_preparation,'prepare_module',return_value={}) as prepare:
            history.return_value.versions.return_value=[row]
            history.return_value.description_at.return_value=source
            result=agent_preparation.restore_module(repository,params,{})
        repository.read_snapshot.assert_called_once_with(source,OLD,with_streams=False,stream_names={self.name})
        self.assertEqual(prepare.call_args.args[1]['module_text'],module.snapshot_module_text(native,module.FORM_MODULE_PATH))
        self.assertEqual(result['restored_from']['sha256'],request['expected_source_sha256'])
        self.assertFalse(path.exists())

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_embedded_module_uses_only_the_native_snapshot_and_preserves_the_layout(self):
        from crs_tools.changes.partial_form_files import verify_module_only

        request,native=self.managed_form_request()
        request['compiler']=dict(backend='ibcmd',executable=os.environ['CRS_IBCMD_TEST_EXE'])
        with mock.patch.object(module.packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
            result=module.prepare(request)
        sent=assemble.call_args.args[1][0]
        self.assertEqual(sent.body,s.compress(self.body))
        self.assertEqual([name for name,_ in sent.externals],[self.name])
        verify_module_only(native,s.inflate(sent.externals[0][1]),module.FORM_MODULE_PATH,request['module_text'].encode())
        self.assertEqual(result['review']['compiler'],'ibcmd-indexed-form-module')
        self.assertEqual([(row['name'],row['action']) for row in result['externals']],[(self.name,1),(self.other,0)])
        self.assertFalse(result['review']['captured'] or result['review']['committed'])

    def test_missing_existing_module_is_not_implicitly_created(self):
        request = dict(self.request, snapshot=snapshot(CHILD, docs(CHILD,ROOT), self.body))
        request['source'] = dict(self.request['source'])
        with self.assertRaisesRegex(ValueError, 'absent'):
            self.prepare(request)

    def test_binary_modules_and_oversized_or_nul_bsl_are_rejected(self):
        streams = dict(self.streams, **{self.name: b'protected binary'})
        with self.assertRaisesRegex(ValueError, 'Protected'):
            self.prepare(dict(self.request, snapshot=snapshot(CHILD, self.saved, self.body, streams)))
        for target in ('a\0b', 'x'*32):
            with mock.patch.object(module, 'MAX_MODULE_BYTES', 16), self.assertRaises(ValueError):
                self.prepare(dict(self.request, module_text=target))

    def test_compiler_errors_readback_mismatches_and_changed_companions_do_not_produce_packets(self):
        for callback in (lambda *args: self.pack(*args, target=self.source_text),
                         lambda *args: self.pack(*args, info=b'changed companion'),
                         mock.Mock(side_effect=ValueError('compiler refused'))):
            with mock.patch.object(module.packet_builder, 'assemble') as assemble:
                with self.assertRaises(ValueError):
                    self.prepare(execute=callback)
            assemble.assert_not_called()

    def test_fragment_never_passes_as_complete_cf_and_compiler_requires_no_supplied_base(self):
        path = Path(self.tmp.name)/'fragment.cf'
        cf_records.write_fragment(path, module.fragment(self.name, self.streams[self.name], OLD))
        with self.assertRaisesRegex(ValueError, 'Incomplete'): cf_records.read_cf(path)
        with self.assertRaisesRegex(ValueError, 'no base CF'):
            self.prepare(dict(self.request, compiler=dict(self.request['compiler'], base_cf=str(path))))

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_real_ibcmd_overlay_on_an_addressed_fragment(self):
        request = dict(self.request, compiler=dict(backend='ibcmd', executable=os.environ['CRS_IBCMD_TEST_EXE']))
        result = module.prepare(request)
        self.assertTrue(result['has_changes'])
        self.assertEqual(result['review']['changed_streams'], [self.name])

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_real_ibcmd_preserves_source_info_on_an_addressed_edit(self):
        from test_partial_structure_preparation import packet_objects

        info = b'\xef\xbb\xbf{3,1,0,"source-info",0}'
        streams = dict(self.streams, **{self.name: native_module(self.source_text, info=info)})
        request = dict(self.request, snapshot=snapshot(CHILD, self.saved, self.body, streams),
                       compiler=dict(backend='ibcmd', executable=os.environ['CRS_IBCMD_TEST_EXE']))
        result = module.prepare(request)
        _, body, updated = packet_objects(result)[CHILD]
        self.assertEqual(body, self.body)
        self.assertEqual(set(updated), {self.name})
        self.assertEqual(module.export_coverage._module(updated[self.name]), request['module_text'])
        self.assertEqual(module.module_companions(updated[self.name]), {'info': info})
        self.assertEqual(result['review']['preserved_streams'], [self.other])


if __name__ == '__main__': unittest.main()
