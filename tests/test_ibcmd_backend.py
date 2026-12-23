"""Compiler admission, effective CF images and lossless XML staging."""
import io
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import types
import unittest
import uuid
from unittest import mock

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend as backend
from crs_tools import ibcmd
from crs_tools.formats import native_metadata as s


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.exe = self.root / 'ibcmd.exe'
        self.exe.write_bytes(b'placeholder')
        self.base = self.root / 'base.cf'
        self.image = {'root': b'root', 'version': b'version', 'versions': b'versions', 'object': b'original'}
        cf_records.write_cf(self.base, self.image)
        self.request = {'compiler': dict(backend='ibcmd', executable=str(self.exe), base_cf=str(self.base))}
        version_check = mock.patch.object(ibcmd.ibcmd_runtime, 'require', return_value=(0, 7, 0))
        version_check.start()
        self.addCleanup(version_check.stop)

    def compiler(self):
        return backend.Compiler(self.request)

    def test_nested_driver_has_its_own_workspace_without_preparation_state(self):
        self.request['compiler_timeout_seconds'] = 137
        with ibcmd.Driver(self.request) as parent:
            with parent.with_base(self.base) as child:
                self.assertIs(type(child), ibcmd.Driver)
                self.assertEqual(child.timeout_seconds, 137)
                self.assertIsNot(child.indexed_roots, parent.indexed_roots)
                self.assertNotEqual(parent.work, child.work)
                self.assertTrue(child.work.is_dir())
            self.assertFalse(child.work.exists())
            self.assertTrue(parent.work.is_dir())
        self.assertFalse(parent.work.exists())

    def test_nested_compiler_keeps_tool_and_timeout_but_isolates_state(self):
        self.request['compiler_timeout_seconds'] = 137
        other = self.root / 'staged.cfe'
        other.write_bytes(b'staged')
        with self.compiler() as parent:
            parent.native_file_changes['a'] = b'original'
            with parent.with_base(other) as child:
                self.assertIs(type(child), backend.Compiler)
                self.assertEqual(child.base, other.resolve())
                self.assertEqual(child.executable, parent.executable)
                self.assertEqual(child.timeout_seconds, 137)
                self.assertNotEqual(child.work, parent.work)
                self.assertEqual(child.native_file_changes, {})
                child.native_file_changes['b'] = b'new'
            self.assertFalse(child.work.exists())
            self.assertTrue(parent.work.is_dir())
            self.assertEqual(parent.base, self.base.resolve())
            self.assertEqual(parent.native_file_changes, {'a': b'original'})
            with self.assertRaisesRegex(ValueError, 'Missing ibcmd executable or base CF'):
                parent.with_base(self.root / 'absent.cfe')

    def test_explicit_base_free_compiler_does_not_admit_whole_base_preparation(self):
        options=dict(compiler=dict(backend='ibcmd',executable=str(self.exe)))
        with self.assertRaisesRegex(ValueError,'base_cf'):backend.Compiler(options)
        compiler=backend.Compiler(options,base_free=True);self.assertIsNone(compiler.base)
        with self.assertRaisesRegex(ValueError,'requires a base CF'):compiler.bind_source({}, {}, [], {}, None)

    def test_partial_tree_is_rejected_before_full_cf_load_or_any_compiler_call(self):
        directory=self.root/'partial';directory.mkdir();(directory/'.crs-partial.json').write_text('{}')
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Do not decode full CF')),\
             mock.patch.object(ibcmd.subprocess,'run',side_effect=AssertionError('Do not compile/bootstrap')):
            with self.assertRaisesRegex(ValueError,'Partial XML'):
                self.compiler().bind_source(dict(directory=str(directory)),{},[],{},None)

    def test_diagnostic_verification_override_never_reaches_the_compiler(self):
        with mock.patch.dict(backend.os.environ,{'IBCMD_RS_LOAD_NO_VERIFY':'1'}),mock.patch.object(ibcmd.subprocess,'run') as run:
            with self.assertRaisesRegex(ValueError,'diagnostic mode'):
                self.compiler().execute('cf','load','source','target')
            run.assert_not_called()

    def test_cf_normalization_preserves_all_records(self):
        self.assertEqual(cf_records.read_cf(self.base), self.image)

    def test_file_backed_compiler_reads_past_defaults_but_respects_profile_limits(self):
        sizes = {'cf_bytes': self.base.stat().st_size, 'image_bytes': sum(map(len,self.image.values()))}
        with mock.patch.multiple(cf_records,MAX_CF_BYTES=1,MAX_IMAGE_BYTES=1):
            with self.assertRaisesRegex(ValueError,'oversized'):
                cf_records.read_cf(self.base)
            with cf_records.open_compiler_image(self.base) as image:
                self.assertEqual(image.sizes,{})
                self.assertEqual(image['object'],self.image['object'])
                self.assertEqual(image.sizes,{'object':len(self.image['object'])})
                result = self.root/'normal.cf'
                cf_records.write_cf(result,image,file_backed=True)
            with cf_records.open_compiler_image(result) as image:
                self.assertEqual(dict(image),self.image)
        for name,limit in sizes.items():
            with self.subTest(name=name),backend.limits.scope({name:limit-1}):
                with self.assertRaisesRegex(ValueError,'[Oo]versized'):
                    with cf_records.open_compiler_image(self.base) as image:
                        self.assertEqual(image['object'],self.image['object'])
        with backend.limits.scope({'record_bytes':1}),self.assertRaisesRegex(ValueError,'Oversized CF record'):
            with cf_records.open_compiler_image(self.base) as image:
                image['object']
        service = self.root/'large-service.cf'
        cf_records.write_cf(service,dict(self.image,versions=b'x'*128))
        with backend.limits.scope({'record_bytes':32}),self.assertRaisesRegex(ValueError,'Oversized CF record: versions'):
            with cf_records.open_compiler_image(service) as image:
                image['versions']

    def test_compiler_accepts_supported_release_without_requiring_exact_build_catalog(self):
        with mock.patch.object(ibcmd.subprocess,'run',return_value=subprocess.CompletedProcess([],0,b'{"ok":true}',b'')) as run:
            for version,expected in [('8.3.26.1000','8.3.27'),('8.3.27.1936','8.3.27'),
                                     ('8.5.1.1529','8.5.1'),('8.5.4.1878','8.5.4.1878')]:
                self.compiler().execute('cf','export',self.base,self.root/'xml','--platform',version)
                self.assertEqual(run.call_args.args[0][-1],expected)

    def test_extension_roundtrip_retry_only_stages_reported_equivalent_xml(self):
        source=self.root/'xml'
        source.mkdir()
        output=self.root/'compiled.cfe'
        raw=(f'<MetaDataObject xmlns="{ibcmd.xml_compare.Q[1:-1]}" version="2.21">'
             '<IntegrationService><ChildObjects>\n\t\n\t<IntegrationServiceChannel>'
             '<Properties><Name>Outgoing</Name></Properties></IntegrationServiceChannel>'
             '</ChildObjects></IntegrationService></MetaDataObject>').encode()
        for path in ('Changed.xml','Other.xml'):
            (source/path).write_bytes(raw)
        expected=ibcmd.xml_compare.stage_metadata_layout('Changed.xml',raw)
        self.assertNotEqual(raw,expected)
        (source/'Unchanged.xml').write_bytes(expected)
        summary=dict(code='extension_compile_failed',message='extension build found 1 errors')
        changed=dict(code='extension_roundtrip_file_changed',element='Changed.xml')

        def rejection(*errors):
            return ibcmd.CompilationRejected.from_report(dict(command='bootstrap',errors=[summary,*errors]))

        def execute(command,operation,folder,*args,**kwargs):
            if folder==source:
                raise rejection(changed)
            self.assertEqual((Path(folder)/'Changed.xml').read_bytes(),expected)
            self.assertEqual((Path(folder)/'Other.xml').read_bytes(),raw)
            return {'ok':True}

        with self.compiler() as compiler:
            with mock.patch.object(compiler,'_execute',side_effect=execute) as run:
                self.assertTrue(compiler.bootstrap_extension(source,output,'8.5.1.1529')['ok'])
                self.assertEqual(run.call_count,2)
            self.assertEqual((source/'Changed.xml').read_bytes(),raw)
            for other in (dict(code='unknown'),dict(changed,element='../Changed.xml'),
                          dict(changed,element='Unchanged.xml'),dict(changed,element=None)):
                with self.subTest(other=other),mock.patch.object(compiler,'_execute',side_effect=rejection(changed,other)) as run:
                    with self.assertRaises(ibcmd.CompilationRejected):
                        compiler.bootstrap_extension(source,output,'8.5.1.1529')
                    self.assertEqual(run.call_count,1)
            with mock.patch.object(compiler,'_execute',side_effect=rejection(changed)) as run:
                with self.assertRaises(ibcmd.CompilationRejected):
                    compiler.bootstrap_extension(source,output,'8.5.1.1529')
                self.assertEqual(run.call_count,2)

    def test_extension_retries_older_build_without_xml_profile_only_on_argument_error(self):
        version = '8.3.24.1819'
        message = (f"error: invalid value '{version}' for '--platform <VERSION>': "
                   f"platform {version} is not supported: ibcmd-rs reads and writes only the XML of the platforms it knows")
        rejected = subprocess.CompletedProcess([], 2, b'', message.encode())
        success = subprocess.CompletedProcess([], 0, b'{"ok":true}', b'')
        args = ('cf', 'export', self.base, self.root/'xml', '--platform', version)
        with mock.patch.object(ibcmd.subprocess, 'run', side_effect=[rejected, success]) as run:
            self.compiler()._execute(*args, preserve_platform=True)
            self.assertEqual([call.args[0][-1] for call in run.call_args_list], [version, '8.3.27'])
        with mock.patch.object(ibcmd.subprocess, 'run', return_value=success) as run:
            self.compiler()._execute(*args, preserve_platform=True)
            self.assertEqual(run.call_args.args[0][-1], version)
            run.assert_called_once()

    def test_compiler_timeout_is_configurable_and_invalid_values_never_launch(self):
        with mock.patch.object(ibcmd.subprocess,'run',return_value=subprocess.CompletedProcess([],0,b'{"ok":true}',b'')) as run:
            with mock.patch.dict(backend.os.environ,CRS_COMPILER_TIMEOUT_SECONDS='3600'):
                self.compiler().execute('cf','export','source','target')
            self.assertEqual(run.call_args.kwargs['timeout'],3600)
            run.reset_mock()
            for value in ('0','-1','True','1.5','86401'):
                with mock.patch.dict(backend.os.environ,CRS_COMPILER_TIMEOUT_SECONDS=value),self.assertRaisesRegex(ValueError,'CRS_COMPILER_TIMEOUT_SECONDS'):
                    self.compiler().execute('cf','export','source','target')
            run.assert_not_called()

    def test_explicit_profile_timeout_does_not_require_process_environment_mutation(self):
        with mock.patch.object(ibcmd.subprocess,'run',return_value=subprocess.CompletedProcess([],0,b'{"ok":true}',b'')) as run,\
             mock.patch.dict(backend.os.environ,CRS_COMPILER_TIMEOUT_SECONDS='240'):
            backend.Compiler(dict(self.request,compiler_timeout_seconds=1200)).execute('cf','export','source','target')
            self.assertEqual(run.call_args.kwargs['timeout'],1200)
            self.assertEqual(backend.os.environ['CRS_COMPILER_TIMEOUT_SECONDS'],'240')

    def test_large_image_uses_64_bit_offsets_and_preserves_records(self):
        from crs_tools.formats.cf_container import Container,Container64,detect_format
        with self.base.open('rb') as source:
            self.assertIs(type(detect_format(source)),Container)
        with mock.patch.object(cf_records,'FORMAT15_OFFSET_LIMIT',1):
            cf_records.write_cf(self.base,self.image)
        with self.base.open('rb') as source:
            self.assertIs(type(detect_format(source)),Container)
            offset=cf_records.primary_container_offset(source)
            self.assertEqual(offset,0x1359)
            self.assertIs(type(detect_format(source,offset)),Container64)
        self.assertEqual(cf_records.read_cf(self.base),self.image)

    def test_format16_compatibility_envelope_has_native_payloads_and_marker(self):
        from crs_tools.formats.cf_container import Container
        import base64
        raw=cf_records.format16_preamble();reader=Container();reader.read(io.BytesIO(raw))
        self.assertEqual(reader.size,0x1359);self.assertEqual(len(reader.files),5)
        self.assertTrue(all(item.size>0 for item in reader.files.values()))
        root=s.Parser(s.inflate(b''.join(reader.files['root'].data)).decode('utf-8-sig')).documents()[0]
        self.assertEqual(s.val(root[0]),'2');self.assertIn(s.val(root[1]),reader.files)
        self.assertEqual(len(base64.b64decode(s.val(root[2]))),64)

    def test_corrupted_format16_envelope_is_rejected_before_use(self):
        profile=json.loads(Path(cf_records.__file__).with_name('cf_format16_envelope.json').read_text(encoding='utf-8'))
        profile['sha256']='0'*64
        with mock.patch.object(ibcmd.json,'loads',return_value=profile),self.assertRaisesRegex(ValueError,'compatibility envelope'):
            cf_records.format16_preamble()

    def test_cf_catalog_does_not_retain_all_compressed_payloads(self):
        from crs_tools.formats.cf_container import detect_format
        image=dict(self.image,object=backend.os.urandom(128*1024))
        cf_records.write_cf(self.base,image)
        class CountingReader(io.BytesIO):
            bytes_read=0
            def read(self,size=-1):
                data=super().read(size);self.bytes_read+=len(data);return data
        source=CountingReader(self.base.read_bytes());container=detect_format(source);container.read(source)
        self.assertLess(source.bytes_read,16384)
        self.assertEqual({name:s.inflate(b''.join(item.data)) for name,item in container.files.items()},image)
        self.assertGreater(source.bytes_read,128*1024)

    def test_cf_deflate_writes_bounded_chunks_and_matches_native_encoding(self):
        raw=backend.os.urandom(128*1024)
        class Sink(io.BytesIO):
            largest_write=0
            def write(self,data):
                self.largest_write=max(self.largest_write,len(data));return super().write(data)
        output=Sink()
        with mock.patch.object(cf_records,'CF_IO_CHUNK_BYTES',16*1024):cf_records._deflate_to_file(output,raw)
        self.assertEqual(output.getvalue(),s.compress(raw))
        self.assertLess(output.largest_write,64*1024)

    def test_last_container_is_effective_and_does_not_merge_compatibility_objects(self):
        from crs_tools.formats.cf_container import Container64
        image = dict(self.image, object=b'active')
        image.pop('object')
        image['active'] = b'new'
        path = self.root / 'dual.cf'
        compatibility = self.base.read_bytes()
        from crs_tools.formats.cf_container import detect_format
        with self.base.open('rb') as source:
            first = detect_format(source, 0)
            first.read(source, 0)
            for item in first.files.values():
                b''.join(item.data)
        # Match the fixed-block image extent reported by the container reader.
        compatibility += bytes(max(0, first.size - len(compatibility)))
        # A real Format16 header has an offset, not a Format15-style magic.
        with tempfile.TemporaryFile() as buffer:
            writer = Container64()
            writer.file = buffer
            writer.write_header(len(image))
            for name, value in image.items():
                with tempfile.TemporaryFile() as item:
                    item.write(s.compress(value)); item.seek(0)
                    writer.add_file(item, name, False)
            writer.write_table_off_content()
            buffer.seek(0)
            active = bytearray(buffer.read())
            struct.pack_into('<Q', active, 0, 100)
        path.write_bytes(compatibility + active)
        self.assertEqual(cf_records.read_cf(path), image)
        with cf_records.open_compiler_image(path) as indexed:
            self.assertEqual(dict(indexed),image)

    def test_missing_cf_and_non_cf_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Missing'):
            cf_records.read_cf(self.root / 'missing.cf')
        self.base.write_bytes(b'not a configuration')
        with self.assertRaisesRegex(ValueError, 'header'):
            cf_records.read_cf(self.base)

    def test_unused_namespace_is_aligned_without_changing_complete_xml(self):
        text = '<Form xmlns="urn:form" xmlns:unused="urn:unused"><Title>Entire file</Title></Form>'
        template = '<Form xmlns="urn:form"><Title>old</Title></Form>'
        result = backend.align_xml(text, template)
        self.assertNotIn('unused', result)
        self.assertIn('Entire file', result)
        self.assertEqual(backend.canonical(text), backend.canonical(result))

    def test_used_qname_binding_cannot_be_discarded_or_rebound(self):
        text = '<Form xmlns="urn:form" xmlns:cfg="urn:cfg"><Type>cfg:CatalogRef.Test</Type></Form>'
        for template in ('<Form xmlns="urn:form"/>', '<Form xmlns="urn:form" xmlns:cfg="urn:other"/>'):
            with self.assertRaisesRegex(ValueError, 'namespace'):
                backend.align_xml(text, template)
        with self.assertRaisesRegex(ValueError, 'namespace'):
            backend.align_xml("<Form xmlns='urn:form' xmlns:cfg='urn:cfg'><Type>cfg:CatalogRef.Test</Type></Form>",
                              '<Form xmlns="urn:form" xmlns:cfg="urn:other"/>')

    def test_xml_header_attributes_and_doctype_cannot_be_silently_changed(self):
        with self.assertRaisesRegex(ValueError, 'changed'):
            backend.align_xml('<Form version="2.21"/>', '<Form version="2.20"/>')
        with self.assertRaisesRegex(ValueError, 'DOCTYPE'):
            backend.canonical('<!DOCTYPE Form><Form/>')

    def test_invalid_backend_and_unknown_options_are_rejected(self):
        for options in ({'backend': 'other'}, dict(self.request['compiler'], unexpected=True)):
            with self.assertRaisesRegex(ValueError, 'requires'):
                backend.Compiler({'compiler': options})

    def test_external_process_is_argv_and_has_a_bounded_timeout(self):
        result = types.SimpleNamespace(returncode=0, stdout=b'{"ok":true}', stderr=b'')
        with mock.patch.object(ibcmd.subprocess, 'run', return_value=result) as execute:
            self.compiler().execute('cf', 'load', 'a path/with spaces')
        args, kwargs = execute.call_args
        self.assertEqual(args[0], [str(self.exe), 'cf', 'load', 'a path/with spaces'])
        self.assertEqual(kwargs['timeout'], 240)
        self.assertNotIn('shell', kwargs)

    def test_rejected_overlay_uses_base_free_compiler_and_preserves_bound_service_headers(self):
        with self.compiler() as compiler:
            source=compiler.work/'source';source.mkdir();(source/'Configuration.xml').write_text('whole target')
            (source/'.ibcmd').mkdir();(source/'.ibcmd/index.tsv').write_text('overlay index')
            candidate=dict(self.image,version=b'bootstrap selector',object=b'compiled target')
            def execute(*args):
                if args[:2]==('cf','load'):raise backend.CompilationRejected('missing nested entry')
                self.assertEqual(args[:2],('cf','bootstrap'))
                self.assertEqual(Path(args[2]).joinpath('Configuration.xml').read_text(),'whole target')
                self.assertFalse(Path(args[2]).joinpath('.ibcmd').exists())
                cf_records.write_cf(Path(args[3]),candidate)
            output=compiler.work/'target.cf'
            with mock.patch.object(compiler,'execute',side_effect=execute):
                compiler.compile_tree(source,self.base,output,self.image,'8.5.1.1529')
            self.assertEqual(compiler.route,'bootstrap')
            self.assertEqual(cf_records.read_cf(output),dict(candidate,version=self.image['version']))


    def test_metadata_overlay_requires_verified_files_and_preserves_unselected_records(self):
        for outcome in ('accepted', 'compiled-wrong-files', 'changed-unselected'):
            with self.subTest(outcome=outcome), self.compiler() as compiler:
                source = compiler.work / 'source'
                source.mkdir()
                declaration = source / 'Object.xml'
                declaration.write_text('<Whole/>')
                output = compiler.work / 'out.cf'
                verified = []
                base = dict(self.image, unrelated=b'original unrelated')
                cf_records.write_cf(self.base.with_name('with-unrelated.cf'), base)
                normalized = self.base.with_name('with-unrelated.cf')
                expected = dict(base, object=b'edited declaration')

                def execute(*args):
                    if args[:2] == ('cf', 'load'):
                        raise backend.CompilationRejected('whole load rejected')
                    if args[:2] == ('cf', 'overlay'):
                        self.assertEqual(args[2], normalized)
                        self.assertEqual(args[-2:], ('--metadata-xml', 'object=' + str(declaration)))
                        candidate = dict(expected)
                        if outcome == 'changed-unselected':
                            candidate['unrelated'] = b'changed unrelated'
                        cf_records.write_cf(Path(args[3]), candidate)
                    else:
                        self.assertEqual(args[:2], ('cf', 'bootstrap'))
                        cf_records.write_cf(Path(args[3]), expected)

                def verify(path):
                    verified.append(compiler.route)
                    if compiler.route == 'metadata-overlay' and outcome == 'compiled-wrong-files':
                        raise backend.ExportMismatch('compiler left the wrong XML')
                    self.assertEqual(cf_records.read_cf(path), expected)

                edits = {'object': ('--metadata-xml', 'Object.xml')}
                with mock.patch.object(compiler, 'execute', side_effect=execute):
                    compiler.compile_tree(source, normalized, output, base, '8.5.1.1529', verify,
                                          metadata_edits=edits)
                self.assertEqual(verified, {
                    'accepted': ['metadata-overlay'],
                    'compiled-wrong-files': ['metadata-overlay', 'bootstrap'],
                    'changed-unselected': ['bootstrap'],
                }[outcome])
                self.assertEqual(cf_records.read_cf(output), expected)

    def test_metadata_remainder_rejects_rewritten_confirmed_body(self):
        with self.compiler() as compiler:
            def execute(*args):
                self.assertEqual(args[:2], ('cf', 'load'))
                cf_records.write_cf(Path(args[3]), dict(self.image, object=b'different native value'))

            with mock.patch.object(compiler, 'execute', side_effect=execute):
                with self.assertRaisesRegex(backend.ExportMismatch, 'changed a confirmed metadata overlay body'):
                    compiler.load_overlay_remainder(compiler.work / 'source', self.base, '8.5.1.1529', {'object'})

    def test_metadata_remainder_checks_the_native_layout_when_updating_a_confirmed_form(self):
        source = dict(self.image, object=b'{3,{1},"old"}')
        cf_records.write_cf(self.base, source)
        planned = {'object':('Forms/Test/Ext/Form/Module.bsl', b'new')}
        for result, valid in ((b'{3,{1},"new"}',True), (b'{3,{2},"new"}',False)):
            with self.subTest(valid=valid), self.compiler() as compiler:
                def execute(*args):
                    self.assertEqual(args[:2], ('cf', 'load'))
                    cf_records.write_cf(Path(args[3]), dict(source, object=result))

                with mock.patch.object(compiler, 'execute', side_effect=execute):
                    args = (compiler.work / 'source', self.base, '8.5.1.1529', {'object'})
                    if valid:
                        candidate = compiler.load_overlay_remainder(*args, form_modules=planned)
                        self.assertEqual(cf_records.read_cf(candidate)['object'], result)
                    else:
                        with self.assertRaisesRegex(backend.ExportMismatch, 'changed native layout'):
                            compiler.load_overlay_remainder(*args, form_modules=planned)

    def test_base_free_cannot_change_root_and_cannot_hide_two_rejections(self):
        for foreign in (True,False):
            with self.subTest(foreign=foreign),self.compiler() as compiler:
                source=compiler.work/'source';source.mkdir()
                def execute(*args):
                    if args[:2]==('cf','load'):raise backend.CompilationRejected('overlay rejection')
                    if not foreign:raise backend.CompilationRejected('bootstrap rejection')
                    cf_records.write_cf(Path(args[3]),dict(self.image,root=b'foreign root'))
                with mock.patch.object(compiler,'execute',side_effect=execute):
                    with self.assertRaisesRegex(ValueError,'root identity' if foreign else 'overlay rejection.*bootstrap rejection'):
                        compiler.compile_tree(source,self.base,compiler.work/'target.cf',self.image,'8.5.1.1529')

    def test_base_free_keeps_bound_root_bytes_when_only_the_line_ending_changes(self):
        with self.compiler() as compiler:
            source=compiler.work/'source';source.mkdir()
            before=dict(self.image,root=b'\xef\xbb\xbf{2,11111111-1111-4111-8111-111111111111}')
            def execute(*args):
                if args[:2]==('cf','load'):raise backend.ExportMismatch('retired record')
                cf_records.write_cf(Path(args[3]),dict(before,root=before['root']+b'\n'))
            output=compiler.work/'target.cf'
            with mock.patch.object(compiler,'execute',side_effect=execute):
                compiler.compile_tree(source,self.base,output,before,'8.5.1.1529')
            self.assertEqual(cf_records.read_cf(output)['root'],before['root'])

    def test_base_free_assembly_is_followed_by_full_export_verification(self):
        for matches in (True,False):
            with self.subTest(matches=matches),self.compiler() as compiler:
                source=compiler.work/'source';source.mkdir();events=[]
                def execute(*args):
                    if args[:2]==('cf','load'):raise backend.CompilationRejected('overlay rejected')
                    cf_records.write_cf(Path(args[3]),self.image)
                def assemble(image):
                    events.append('assemble');return dict(image,object=b'preserved source')
                def verify(path):
                    events.append('verify');self.assertEqual(cf_records.read_cf(path)['object'],b'preserved source')
                    if not matches:raise backend.ExportMismatch('target still differs')
                with mock.patch.object(compiler,'execute',side_effect=execute):
                    if matches:compiler.compile_tree(source,self.base,compiler.work/'out.cf',self.image,'8.5.1.1529',verify,assemble)
                    else:
                        with self.assertRaisesRegex(backend.CompilationRejected,'target still differs'):
                            compiler.compile_tree(source,self.base,compiler.work/'out.cf',self.image,'8.5.1.1529',verify,assemble)
                self.assertEqual(events,['assemble','verify'])

    def test_base_free_preserves_all_records_only_for_completely_unchanged_owners(self):
        records={'object':dict(path='Object.xml',files=['Object.xml','Object/Module.bsl']),
                 'other':dict(path='Other.xml',files=['Other.xml','Other/Form.xml'])}
        files={'Object.xml':b'<Object>old</Object>','Object/Module.bsl':b'old module','Other.xml':b'<Other/>','Other/Form.xml':b'<Form/>'}
        before=dict(self.image,other=b'original other',**{'other.0':b'original form','other.1':b'original binary'})
        candidate=dict(self.image,object=b'compiled edit',other=b'normalized other',**{'other.0':b'normalized form','other.extra':b'compiler addition'})
        target=dict(files,**{'Object.xml':b'<Object>edited</Object>'})
        result=backend.retain_unchanged_objects(before,candidate,records,records,{},files,target)
        self.assertEqual(result,dict(before,object=b'compiled edit'))
        # A companion-only edit makes the owner changed too; none of its
        # native streams may be silently restored from the source.
        target['Other/Form.xml']=b'<Form>edited</Form>'
        self.assertEqual(backend.retain_unchanged_objects(before,candidate,records,records,{},files,target),candidate)
        candidate['unclassified']=b'cannot be hidden'
        with self.assertRaisesRegex(ValueError,'Unclassified native CF record'):
            backend.retain_unchanged_objects(before,candidate,records,records,{},files,target)

    def test_base_free_keeps_unchanged_owner_despite_xml_and_module_formatting(self):
        records={'object':dict(path='Object.xml',files=['Object.xml','Object/Module.bsl'])}
        files={'Object.xml':b'<Object><Name>Same</Name></Object>','Object/Module.bsl':b'// unchanged\r\n'}
        target={'Object.xml':b'\xef\xbb\xbf<Object>\n  <Name>Same</Name>\n</Object>','Object/Module.bsl':b'\xef\xbb\xbf// unchanged\n'}
        candidate=dict(self.image,object=b'compiler normalization',**{'object.0':b'new stream'})
        self.assertEqual(backend.retain_unchanged_objects(self.image,candidate,records,records,{},files,target),self.image)

    def test_base_free_reuses_unchanged_module_only_with_native_text_proof(self):
        from test_module_commit import native_module

        oid, key = 'object', 'object.0'
        definition, path = 'CommonModules/Original.xml', 'CommonModules/Original/Ext/Module.bsl'
        records = {oid: dict(kind='CommonModule', path=definition, files=[definition, path])}
        bsl = '// retained\r\n'
        original = native_module(bsl, info=b'{3,1,0,"source-info",0}')
        before = dict(self.image, **{key: original})
        compiled = native_module(bsl)
        for old_text, target_text, candidate_module, expected in (
                (bsl, bsl.replace('\r\n', '\n'), compiled, original),
                (bsl, bsl, None, original),
                (bsl, '// reviewed replacement', compiled, compiled),
                ('// unrelated baseline text', '// unrelated baseline text', compiled, compiled)):
            with self.subTest(old_text=old_text, target_text=target_text, present=candidate_module is not None):
                source = {definition: b'<Before/>', path: old_text.encode()}
                target = {definition: b'<After/>', path: target_text.encode()}
                candidate = dict(self.image, object=b'edited declaration')
                if candidate_module is not None:
                    candidate[key] = candidate_module
                result = backend.retain_unchanged_objects(
                    before, candidate, records, records, {}, source, target, bindings={path: key})
                self.assertEqual(result[key], expected)

    def test_staging_keeps_indexed_asset_only_for_an_unchanged_owner_and_matching_stream(self):
        definition = 'Documents/Document/Forms/DocumentForm.xml'
        path = 'Documents/Document/Forms/DocumentForm/Ext/Form.xml'
        records = {'other': dict(path=definition, files=[definition, path])}
        root = b'<Form xmlns="http://v8.1c.ru/8.3/xcf/logform" version="2.21">'
        authored = root + b'<AutoTime>CurrentOrLast</AutoTime></Form>'
        indexed = root + b'</Form>'
        baseline = {definition: b'<Other/>', path: authored}
        self.assertTrue(backend.xml_compare.file_equal(path, authored, indexed))
        directory = self.root / 'target'
        (directory / path).parent.mkdir(parents=True)
        for changed_owner, indexed_key in ((False, 'other.0'), (True, 'other.0'), (False, 'other.2')):
            with self.subTest(changed_owner=changed_owner, indexed_key=indexed_key), self.compiler() as compiler:
                target = dict(baseline)
                if changed_owner:
                    target[definition] = b'<Other><Name>Changed</Name></Other>'
                for name, raw in target.items():
                    (directory / name).write_bytes(raw)
                unchanged = backend.unchanged_export_owners(records, records, baseline, target)
                retained = {path: ('other', 'other.0')} if 'other' in unchanged else {}

                def export_index(*args):
                    source = args[3]
                    (source / path).parent.mkdir(parents=True)
                    (source / path).write_bytes(indexed)
                    return {'export':{'storage':{'entries':[]}}}

                with mock.patch.object(compiler, 'execute', side_effect=export_index), \
                     mock.patch.object(backend, 'require_complete_export', return_value={path: indexed_key}):
                    stage, projected, assets, _, _ = compiler.stage_tree(dict(directory=directory, platform='8.5.1.1529'),
                        self.base, self.image, records, baseline, target, set(), retained)
                if not changed_owner and indexed_key == 'other.0':
                    self.assertEqual(projected, {path: 'other'})
                    self.assertEqual(dict(assets),{path:indexed})
                    self.assertEqual((stage / path).read_bytes(), indexed)
                else:
                    self.assertEqual(projected, {})
                    self.assertEqual((stage / path).read_bytes(), authored)

    def test_staging_indents_edited_form_and_reuses_equivalent_indexed_bytes(self):
        definition='Catalogs/Items/Forms/ItemForm.xml'
        path='Catalogs/Items/Forms/ItemForm/Ext/Form.xml'
        records={'other':dict(path=definition,files=[definition,path])}
        root=b'<Form xmlns="http://v8.1c.ru/8.3/xcf/logform" version="2.21">'
        indexed=root+b'\r\n\t<Attributes/>\r\n</Form>'
        edited=root+b'<AutoTitle>false</AutoTitle><Attributes/></Form>'
        expected=root+b'\r\n\t<AutoTitle>false</AutoTitle>\r\n\t<Attributes/>\r\n</Form>'
        baseline={definition:b'<Other/>',path:indexed}

        def export_index(*args):
            file=args[3]/path
            file.parent.mkdir(parents=True)
            file.write_bytes(indexed)
            return {'export':{'storage':{'entries':[]}}}

        for raw,staged in ((edited,expected),(root+b'<Attributes/></Form>',indexed)):
            with self.subTest(raw=raw),self.compiler() as compiler:
                target=dict(baseline)
                target[path]=raw
                with mock.patch.object(compiler,'execute',side_effect=export_index), \
                     mock.patch.object(backend,'require_complete_export',return_value={path:'other.0'}):
                    source,*_=compiler.stage_tree(dict(platform='8.5.1.1529'),self.base,self.image,records,baseline,
                                                  target,set(),{})
                self.assertEqual((source/path).read_bytes(),staged)
                self.assertEqual(target[path],raw)

    def test_retained_asset_requires_unchanged_body_and_stream_inventory(self):
        path = 'Other/Ext/Form.xml'
        target = {path: b'<Form><AutoTime>CurrentOrLast</AutoTime></Form>', 'Other.xml': b'<Other/>'}
        projected = {path: 'other'}
        indexed = {path: b'<Form/>'}
        before = dict(self.image, other=b'original body', **{'other.0': b'original stream'})
        owners = {'object', 'other'}
        for updates, removed in (({}, ()), ({'object': b'edited sibling'}, ()),
                                 ({'other': b'changed body'}, ()), ({'other.0': b'changed stream'}, ()),
                                 ({'other.1': b'new stream'}, ()), ({}, ('other.0',))):
            with self.subTest(updates=updates, removed=removed):
                candidate = {name: raw for name, raw in dict(before, **updates).items() if name not in removed}
                delta = backend.compiled_image.Delta(before, candidate, owners, owners, {})
                if updates.keys() <= {'object'} and not removed:
                    self.assertEqual(backend.retained_asset_targets(target, projected, indexed, delta),
                                     {**target, path: b'<Form/>'})
                else:
                    with self.assertRaisesRegex(backend.ExportMismatch, 'changed native records'):
                        backend.retained_asset_targets(target, projected, indexed, delta)

    def test_form_inputs_use_remaining_edits_and_preserve_explicit_module_clearing(self):
        layout = 'CommonForms/Form/Ext/Form.xml'
        module = 'CommonForms/Form/Ext/Form/Module.bsl'
        supplied = {layout: b'layout'}
        paths = {'owner.0': layout}
        both = {module, layout}
        edits = {'owner.0': ('--form-xml', layout)}
        modules, sources, companions, covered = backend._staged_forms(paths, edits, both, supplied)
        self.assertEqual(modules, {})
        self.assertEqual(sources, {'owner.0': dict(owner_id='owner', paths=(layout,))})
        self.assertEqual(companions, {'owner.0': (module, b'')})
        self.assertEqual(covered, both)
        self.assertEqual(backend._staged_forms(paths, {}, {module}, supplied),
                         (companions, {}, {}, {module}))
        self.assertEqual(backend._staged_forms(paths, {}, set(), supplied), ({}, {}, {}, set()))

    def test_partial_versions_exclude_deleted_and_require_each_updated_record(self):
        from crs_tools.build import partial_structure_compilation as partial
        from crs_tools.cache import repository_cache
        original, compiled = str(uuid.uuid4()), str(uuid.uuid4())
        before = dict.fromkeys(('keep', 'retire', 'versions', ''), original)
        updates = {'added': b'data'}
        with self.assertRaisesRegex(ValueError, 'retains compiled'):
            partial._apply_versions(updates, before, {}, {'added'})
        with self.assertRaisesRegex(ValueError, 'omitted record version'):
            partial._apply_versions(updates, before, {}, {'retire'})
        self.assertNotIn('versions', updates)
        result = partial._apply_versions(updates, before, {'added': compiled}, {'retire'})
        expected = {'': original, 'added': compiled, 'keep': original, 'versions': original}
        self.assertEqual(result, expected)
        self.assertEqual(repository_cache.versions(updates['versions']), expected)
        self.assertEqual(updates['versions'], s.text_bytes([[s.atom(1), s.atom(4)] + [
            atom for key, value in expected.items() for atom in (s.atom(key, True), s.atom(value))]]))

    def test_reassembled_cf_retains_source_versions_and_matches_final_record_inventory(self):
        from crs_tools.cache import repository_cache

        original = '11111111-1111-4111-8111-111111111111'
        compiled = '22222222-2222-4222-8222-222222222222'

        def version_record(keys, version):
            return s.text_bytes([[s.atom(1), s.atom(len(keys))] + [
                atom for key in keys for atom in (s.atom(key, True), s.atom(version))]])

        before = dict(self.image, retained=b'retained', restored=b'restored', deleted=b'deleted')
        source_keys = before.keys() | {''}
        before['versions'] = version_record(source_keys, original)
        image = dict(self.image, object=b'changed', retained=b'retained', restored=b'restored', added=b'added')
        compiled_keys = (image.keys() | {'', 'obsolete'}) - {'restored'}
        image['versions'] = version_record(compiled_keys, compiled)

        unchanged = {'root', 'version', 'retained', 'restored'}
        expected = {key: original if key in unchanged else compiled for key in image.keys() | {''}}
        self.assertEqual(repository_cache.versions(backend.reassembled_versions(before, image)), expected)

        missing = dict(before, versions=version_record(source_keys - {'retained'}, original))
        with self.assertRaisesRegex(backend.ExportMismatch, 'reassembled CF record: retained'):
            backend.reassembled_versions(missing, image)
        image['versions'] = version_record(compiled_keys - {'added'}, compiled)
        with self.assertRaisesRegex(backend.ExportMismatch, 'reassembled CF record: added'):
            backend.reassembled_versions(before, image)

    def test_invalid_reports_and_timeouts_do_not_trigger_another_route(self):
        with self.compiler() as compiler,mock.patch.object(compiler,'execute',side_effect=ValueError('invalid JSON')) as execute:
            with self.assertRaisesRegex(ValueError,'invalid JSON'):
                compiler.compile_tree(compiler.work/'source',self.base,compiler.work/'out.cf',self.image,'8.5.1.1529')
            self.assertEqual(execute.call_count,1)

    def test_no_changes_does_not_rebuild_unchanged_configuration(self):
        with self.compiler() as compiler,mock.patch.object(compiler,'execute',side_effect=backend.CompilationRejected('no changes',['no_changes'])) as execute:
            verify_source = mock.Mock()
            output = compiler.work/'out.cf'
            with self.assertRaisesRegex(ValueError,'no changes'):
                compiler.compile_tree(compiler.work/'source',self.base,output,self.image,'8.5.1.1529',
                                      verify_source=verify_source)
            verify_source.assert_called_once_with()
            execute.assert_called_once()
            self.assertFalse(output.exists())

    def test_successful_overlay_with_wrong_output_rebuilds_and_reverifies_the_target(self):
        for bootstrap_matches in (True,False):
            with self.subTest(bootstrap_matches=bootstrap_matches),self.compiler() as compiler:
                source=compiler.work/'source';source.mkdir();routes=[]
                def execute(*args):
                    if args[:2]==('cf','bootstrap'):cf_records.write_cf(Path(args[3]),self.image)
                def verify(path):
                    routes.append(compiler.route)
                    if compiler.route=='overlay' or not bootstrap_matches:raise backend.ExportMismatch('wrong target XML')
                with mock.patch.object(compiler,'execute',side_effect=execute):
                    if bootstrap_matches:
                        compiler.compile_tree(source,self.base,compiler.work/'out.cf',self.image,'8.5.1.1529',verify)
                    else:
                        with self.assertRaisesRegex(ValueError,'base-free verification'):
                            compiler.compile_tree(source,self.base,compiler.work/'out.cf',self.image,'8.5.1.1529',verify)
                self.assertEqual(routes,['overlay','bootstrap'])

    def test_complete_export_cannot_gain_drop_or_change_an_unrequested_binary(self):
        output=self.root/'exported';output.mkdir()
        xml=b'<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses" version="2.21"><Configuration uuid="11111111-1111-4111-8111-111111111111"><Properties><Name>Cfg</Name></Properties><ChildObjects/></Configuration></MetaDataObject>'
        (output/'Configuration.xml').write_bytes(xml);(output/'Ext').mkdir()
        target={'Configuration.xml':xml,'Ext/data.bin':b'\x00\xff'}
        binary=output/'Ext/data.bin';binary.write_bytes(target['Ext/data.bin'])
        backend.verify_export(target,output)
        binary.write_bytes(b'wrong bytes')
        with self.assertRaisesRegex(ValueError,'differs from target XML/file'):backend.verify_export(target,output)
        binary.unlink()
        with self.assertRaisesRegex(ValueError,'file set differs'):backend.verify_export(target,output)
        binary.write_bytes(target['Ext/data.bin']);(output/'Ext/extra.bin').write_bytes(b'unrequested')
        with self.assertRaisesRegex(ValueError,'file set differs'):backend.verify_export(target,output)

    def test_failed_or_invalid_compiler_reports_and_timeouts_are_rejected(self):
        for result in (types.SimpleNamespace(returncode=2, stdout=b'{"ok":false,"errors":[{"message":"unsupported form"}]}'),
                       types.SimpleNamespace(returncode=0, stdout=b'not JSON')):
            with mock.patch.object(ibcmd.subprocess, 'run', return_value=result), self.assertRaises(ValueError):
                self.compiler().execute('cf', 'load')
        with mock.patch.object(ibcmd.subprocess, 'run', side_effect=subprocess.TimeoutExpired('ibcmd', 240)):
            with self.assertRaisesRegex(ValueError, 'timed out'):
                self.compiler().execute('cf', 'load')

    def test_compiler_has_no_per_class_xml_admission_policy(self):
        with self.compiler() as compiler,mock.patch.object(ibcmd.subprocess,'run') as execute,mock.patch.object(backend.configuration_export,'inventory',return_value=(self.root,{}, {},None)),mock.patch.object(cf_records,'open_compiler_image',side_effect=RuntimeError('admitted')):
            with self.assertRaisesRegex(RuntimeError,'admitted'):
                compiler.bind_source(dict(directory=str(self.root)),dict(new_ids=['new'],removed_ids=[]),[dict(kind='Constant',object_id='new')],{},None)
            execute.assert_not_called()

    def test_structured_error_on_stderr_is_reported(self):
        result = types.SimpleNamespace(returncode=2, stdout=b'', stderr=b'{"ok":false,"errors":[{"message":"unsupported Document layout"}]}')
        with mock.patch.object(ibcmd.subprocess, 'run', return_value=result):
            with self.assertRaisesRegex(backend.CompilationRejected, 'unsupported Document layout') as failed:
                self.compiler().execute('cf', 'load')
        self.assertEqual(failed.exception.report,json.loads(result.stderr))

    def test_cf_failure_reports_can_follow_model_diagnostics(self):
        diagnostics = b'model export: first entry: unsupported layout\r\nmodel export: second entry: unsupported type\n'
        for command, code in [('export', 'entry_export_failed'), ('load', 'load_failed')]:
            report = dict(command=command, ok=False, errors=[dict(code=code, message='unsupported layout')])
            result = types.SimpleNamespace(returncode=2, stdout=b'', stderr=diagnostics + json.dumps(report).encode())
            with self.subTest(command=command), mock.patch.object(ibcmd.subprocess, 'run', return_value=result):
                with self.assertRaises(backend.CompilationRejected) as failed:
                    self.compiler().execute('cf', command)
                self.assertEqual(failed.exception.report, report)
                self.assertEqual(failed.exception.codes, {code})

    def test_model_diagnostics_do_not_mask_invalid_reports_or_other_commands(self):
        prefix = b'model export: no name for the Catalog\n'
        report = b'{"ok":false,"errors":[{"code":"load_failed"}]}'
        for command in ('load', 'export'):
            for payload in (b'unrelated output\n' + prefix + report, prefix + b'noise\n' + report,
                            prefix, prefix + b'{', prefix + report + b'{}', prefix + report + b'trailer'):
                result = types.SimpleNamespace(returncode=2, stdout=b'', stderr=payload)
                with self.subTest(command=command, payload=payload), mock.patch.object(ibcmd.subprocess, 'run', return_value=result):
                    with self.assertRaisesRegex(ValueError, 'invalid JSON report'):
                        self.compiler().execute('cf', command)
        for args, stdout in [(('cf', 'bootstrap'), b''), (('cf', 'load'), prefix + report)]:
            result = types.SimpleNamespace(returncode=2, stdout=stdout, stderr=prefix + report)
            with self.subTest(args=args), mock.patch.object(ibcmd.subprocess, 'run', return_value=result):
                with self.assertRaisesRegex(ValueError, 'invalid JSON report'):
                    self.compiler().execute(*args)

    def test_export_rejection_reports_failed_and_refused_entries(self):
        summary='1 CF storage entries could not be exported'
        detail='failed to project ExternalDataSources/Probe/Tables/ProbeTable.xml: unknown property UUID'
        opaque='native form layout is not recognized'
        report=dict(command='export',ok=False,errors=[dict(code='entry_export_failed',message=summary)],
                    export=dict(storage=dict(entries=[dict(disposition='failed',message=detail),
                        dict(disposition='failed',message=detail),dict(disposition='opaque',message=opaque),
                        dict(disposition='supported',message='unrelated successful export')])))
        error=backend.CompilationRejected.from_report(report)
        self.assertEqual(str(error),'ibcmd failed: '+summary+'\n'+detail)
        self.assertEqual(error.codes,{'entry_export_failed'})
        self.assertIs(error.report,report)

        report['errors'].append(dict(code='opaque_export_refused',message='opaque export refused'))
        error=backend.CompilationRejected.from_report(report)
        self.assertEqual(error.codes,{'entry_export_failed','opaque_export_refused'})
        self.assertEqual(str(error),'ibcmd failed: '+summary+'\nopaque export refused\n'+detail+'\n'+opaque)

    def test_stale_base_object_is_rejected_before_execution(self):
        from test_repository_cache import ROOT, OLD, docs, snapshot
        objects = {ROOT: docs(ROOT, s.ZERO)}
        request = dict(self.request, snapshots={ROOT: snapshot(ROOT, objects[ROOT], b'changed on repository')},
                       originals={ROOT: uuid.UUID(OLD).bytes_le.hex()+'00000000'})
        base = self.root/'stale.cf'
        cf_records.write_cf(base, {'root':s.text_bytes([[s.atom(2),s.atom(ROOT)]]),
                                   'version':b'v', 'versions':b'vs', ROOT:b'old'})
        request['compiler'] = dict(request['compiler'], base_cf=str(base))
        for removed in ([], [ROOT]):
            plan = dict(new_ids=[], removed_ids=removed, snapshot_ids=[ROOT])
            with self.subTest(removed=removed), backend.Compiler(request) as compiler, mock.patch.object(ibcmd.subprocess,'run') as execute:
                with self.assertRaisesRegex(ValueError,'Stale or foreign.*object'):
                    compiler.bind_source(request, plan, [], objects, ROOT)
                execute.assert_not_called()

    def test_implicit_dependent_form_cannot_receive_an_uncompiled_stream(self):
        compiler = self.compiler()
        compiler.object_ids = {'planned-catalog'}
        with self.assertRaisesRegex(ValueError, 'implicit dependent-object'):
            compiler.content({}, {'object_id': 'additional-dependent-form'}, {})

    def test_compiler_workspace_is_removed_on_failure(self):
        with self.assertRaisesRegex(ValueError, 'failure'):
            with self.compiler() as compiler:
                directory = compiler.work
                (directory / 'input').write_bytes(b'data')
                raise ValueError('failure')
        self.assertFalse(directory.exists())


if __name__ == '__main__':
    unittest.main()
