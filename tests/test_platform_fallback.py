"""Bound platform retries must not turn integrity or infrastructure failures into success."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

from crs_tools.agent import cli, config
from crs_tools.build import direct_xml, extension_preparation
from crs_tools.changes import extension_property_states as states
from crs_tools.compiler import platform_export
from crs_tools.compiler.compiler_report import CompilationRejected, ExportMismatch
from crs_tools.exports import extension_export, platform_extension, platform_fallback as fallback
from crs_tools.formats.xml_qnames import DUMP_INFO, MD, XR
from crs_tools.repository.cf_versions import SERVICE, digest


class PlatformFallbackTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name).resolve()
        self.source = self.work/'source.cf'
        self.source.write_bytes(b'original')
        self.out = self.work/'target'
        self.tool = self.work/'ibcmd.exe'
        self.tool.touch()
        self.state = dict(platform='8.3.27.1936', objects={'body':dict(externals={})}, cf_sha256=digest(b'original'))
        self.driver = Mock(timeout_seconds=123, work=self.work)

    def rejected(self):
        code = 'entry_export_failed'
        rows = [dict(logical_key=k, logical_name=k, part_count=1, outputs=[], disposition='opaque') for k in SERVICE]
        rows.append(dict(logical_key='body', logical_name='body', part_count=1, outputs=[],
                         disposition='failed', message='Unsupported property'))
        storage = dict(schema_version=1, entries=rows, physical_entries=4, logical_entries=4,
                       opaque=3, supported=0, failed=1)
        return dict(command='export', ok=False, schema_version=1, input=str(self.source),
                    output_dir=str(self.out), export=dict(storage=storage),
                    errors=[dict(code=code, message='1 CF storage entry could not be exported')])

    def invoke(self):
        return fallback.configuration(self.driver, self.source, self.out, self.state)

    def test_primary_success_and_disabled_fallback(self):
        self.driver.export_configuration.return_value = dict(ok=True)
        with platform_export.fallback_scope(self.tool) as log, patch.object(platform_export,'export') as run:
            self.assertEqual(self.invoke(), dict(ok=True))
            self.assertEqual(log, [])
        self.driver.export_configuration.side_effect = CompilationRejected.from_report(self.rejected())
        with self.assertRaises(CompilationRejected):
            self.invoke()
        run.assert_not_called()
        self.assertIsNone(platform_export.fallback_tool())

    def test_only_clean_platform_output_is_returned(self):
        def reject(*args):
            self.out.mkdir()
            (self.out/'stale').touch()
            raise CompilationRejected.from_report(self.rejected())

        def export(source, output, tool, timeout):
            self.assertEqual((source, tool, timeout), (self.source, self.tool, 123))
            output.mkdir()
            (output/'clean').touch()

        self.driver.export_configuration.side_effect = reject
        with platform_export.fallback_scope(self.tool) as log, patch.object(platform_export,'export',export):
            self.assertIsNone(self.invoke())
            self.assertEqual(log, [dict(operation='cf.export', tool='ibcmd', reason='entry_export_failed')])
        self.assertEqual(list(self.out.iterdir()), [self.out/'clean'])

    def test_foreign_mixed_and_incomplete_reports_do_not_start_platform(self):
        for kind in ('foreign','mixed','incomplete','io','unknown','disk','timeout','checksum','success'):
            report = self.rejected()
            storage = report['export']['storage']
            if kind=='foreign':
                report['input'] += '.other'
            elif kind=='mixed':
                report['errors'].append(dict(code='wrong_uuid'))
            elif kind=='incomplete':
                storage['entries'].pop()
            elif kind=='success':
                report['ok'] = True
            else:
                storage['entries'][-1]['message'] = dict(io='unsupported I/O error', unknown='unexpected',
                    disk='cannot export (os error 112)',timeout='cannot export: timed out',
                    checksum='unsupported checksum mismatch')[kind]
            self.driver.export_configuration.side_effect = CompilationRejected.from_report(report)
            with self.subTest(kind=kind), platform_export.fallback_scope(self.tool), patch.object(platform_export,'export') as run:
                with self.assertRaises(ValueError):
                    self.invoke()
                run.assert_not_called()

    def test_integrity_errors_do_not_start_platform(self):
        for error in (ExportMismatch('body'), ValueError('invalid report'), TimeoutError()):
            with self.subTest(error=error), platform_export.fallback_scope(self.tool), patch.object(platform_export,'export') as run:
                self.driver.export_configuration.side_effect = error
                with self.assertRaises(type(error)):
                    self.invoke()
                run.assert_not_called()

    def test_failed_or_changed_conversion_cannot_publish(self):
        self.driver.export_configuration.side_effect = CompilationRejected.from_report(self.rejected())
        def changed(*args):
            self.source.write_bytes(b'changed')
        with platform_export.fallback_scope(self.tool) as events:
            for failure in (platform_export.PlatformExportError('create'), changed):
                with patch.object(platform_export, 'export', side_effect=failure) as run, self.assertRaises(ValueError):
                    self.invoke()
                run.assert_called_once()
                self.assertFalse(self.out.exists())
            self.assertEqual(events, [])

    def test_opaque_requires_matching_counts(self):
        report = self.rejected()
        report['errors'][0]['code'] = 'opaque_export_refused'
        storage = report['export']['storage']
        storage['entries'][-1]['disposition'] = 'opaque'
        storage.update(opaque=4, failed=0)
        error = CompilationRejected.from_report(report)
        args = error, self.source, self.out, SERVICE | {'body'}
        self.assertEqual(fallback._reason(*args), 'opaque_export_refused')
        storage['opaque'] -= 1
        with self.assertRaises(ValueError):
            fallback._reason(*args)

    def test_property_failure_is_bound_to_attempt(self):
        report = dict(root=str(self.work/'input'),rows=str(self.work/'stored'),stored_rows=1,
                      failures=1, totals=dict(failed=1),multipart_rows=[],
                      failure_reasons={'Constant | descriptor | Constant@V8_3_27: unrecognized XML property <Explanation>':1})
        self.assertTrue(direct_xml._unsupported_property(report,self.work,'Constant'))
        for invalid in (dict(root='other'),dict(stored_rows=0),dict(failures=2),dict(errors=['disk']),
                        dict(failure_reasons={'invalid UUID':1})):
            self.assertFalse(direct_xml._unsupported_property(dict(report,**invalid),self.work,'Constant'))

    def test_unselected_native_change_is_rejected(self):
        @contextmanager
        def database(*args):
            def command(step, options, *params):
                if step=='export':
                    path = Path(params[-1])
                    (path/'owner.xml').write_bytes(b'old' if path.name=='before' else b'new')
            yield command
        image = dict(body=b'old', other=b'unchanged')
        with platform_export.fallback_scope(self.tool) as log, patch.object(platform_export,'database',database), \
                patch.object(direct_xml.cf_projection,'scoped_members',return_value=image), \
                patch.object(direct_xml.cf_records,'write_cf'), \
                patch.object(direct_xml.cf_records,'read_cf',return_value=dict(body=b'new',other=b'wrong')):
            with self.assertRaisesRegex(ValueError,'unselected'):
                direct_xml._platform_record(self.driver, image, 'body', 'owner.xml', b'old', b'new', 'root', '8.3.27.1936')
            self.assertEqual(log, [])

    def test_cli_runtime_scope_is_reset_after_success_and_failure(self):
        runtime = config.runtime_paths(dict(runtime=dict(ibcmd_fallback='ibcmd.exe')),self.work/'config.json')
        def operation(request, settings):
            self.assertEqual(Path(platform_export.fallback_tool()), self.tool)
            platform_export.converted('cfe.export', 'opaque_export_refused')
            return dict(done=True)
        with patch.object(cli, '_configured_operation', operation):
            result = cli.run_configured({},runtime)
        self.assertEqual(result['platform_conversions'][0]['operation'],'cfe.export')
        with patch.object(cli, '_configured_operation', side_effect=ValueError()), self.assertRaises(ValueError):
            cli.run_configured({},runtime)
        self.assertIsNone(platform_export.fallback_tool())
        with self.assertRaises(ValueError):
            platform_export.ibcmd_path(self.source)

    def test_platform_xml_does_not_pass_through_projection_repairs(self):
        error = CompilationRejected.from_report(self.rejected())
        def finish(*args):
            self.out.mkdir()
            (self.out/'Configuration.xml').write_bytes(b'<Native/>')
            return dict(tool='ibcmd')
        with platform_export.fallback_scope(self.tool), patch.object(
                extension_export,'recoverable_extension_export',side_effect=error), patch.object(
                fallback,'extension',side_effect=finish), patch.object(
                states,'restore_assignment_states',side_effect=AssertionError):
            files, report = extension_export.reverse_export(self.driver,self.source,'8.3.27.1936',self.out)
        self.assertEqual(report['tool'],'ibcmd')
        self.assertEqual(files['Configuration.xml'],b'<Native/>')

    def test_unresolved_references_never_prove_ownership(self):
        records = {'root':dict(path='Configuration.xml')}
        files = {'Configuration.xml':b'<Ref>0:00000000-0000-0000-0000-000000000001</Ref>', 'ConfigDumpInfo.xml':b''}
        with patch.object(fallback.export_coverage,'require_complete_export',return_value={}):
            with self.assertRaisesRegex(ValueError,'Unresolved'):
                fallback._ownership({'root'}, files, records, dict(id='root'), 'root', {})


class InactiveExtensionTests(unittest.TestCase):
    oid = '11111111-1111-1111-1111-111111111111'
    base = '22222222-2222-2222-2222-222222222222'
    platform = '8.3.27.1936'

    def fixture(self, kind='Document', suffix='.0', flags=(), target=states.native.ZERO):
        key = self.oid+suffix
        registration = ''.join(f',{states.STATE_IDS[role]},{flag}' for role,flag in flags)
        body = ('{3,{1,0,'+self.oid+'},"Example",0,0,1,'+str(len(flags))+registration+','+target+',0}')
        node = ET.Element(MD+kind,uuid=self.oid)
        props = ET.SubElement(node,MD+'Properties')
        ET.SubElement(props,MD+'ObjectBelonging').text = 'Adopted'
        if kind == 'Template':
            ET.SubElement(props,MD+'TemplateType').text = 'DataCompositionSchema'
            ET.SubElement(props,MD+'ExtendedConfigurationObject').text = target
            body = '{1,{'+body+',6,0},0}'
        self.node = node
        self.key = key
        self.records = {self.oid:dict(id=self.oid,kind=kind,name='Example',node=node,path=kind+'s/Example.xml')}
        self.native = {self.oid:body.encode(),key:b'\xef\xbb\xbfExample();'}
        self.entries = {k:bytes([i])*20 for i,k in enumerate(self.native,1)}
        self.image = SimpleNamespace(manifest=SimpleNamespace(entries=self.entries,root_id=self.oid),
                                     records=dict(self.entries))
        dump = ET.Element(DUMP_INFO+'ConfigDumpInfo',format='Hierarchical')
        for k,digest in self.entries.items():
            ET.SubElement(dump,DUMP_INFO+'Metadata',id=k,configVersion=digest.hex())
        self.files = {'ConfigDumpInfo.xml':ET.tostring(dump)}

    def view(self):
        return platform_extension.visible_records(self.image,self.native,self.records,self.files,self.platform)

    def test_only_the_requested_module_state_counts(self):
        for kind,suffix,role,other in [('Catalog','.0','ObjectModule','ManagerModule'),
                                       ('Document','.2','ManagerModule','ObjectModule')]:
            with self.subTest(kind=kind):
                self.fixture(kind,suffix,[(other,3)])
                info = ET.SubElement(self.node, MD+'InternalInfo')
                prop = ET.SubElement(ET.SubElement(info, XR+'PropertyState'),XR+'Property')
                prop.text = other
                self.assertEqual(self.view().removed,{self.key})
                self.assertIn(self.key,self.native)
                self.assertIsNone(states.native_state(self.native[self.oid],self.oid))
                prop.text = role
                self.assertFalse(self.view().removed)
                self.fixture(kind,suffix,[(role,3)])
                with self.assertRaisesRegex(ValueError,'omitted native asset'):
                    fallback.export_coverage.require_complete_export(self.view(),self.records,self.files)

    def test_unverified_owner_or_binary_is_not_hidden(self):
        self.fixture(target=self.base)
        self.assertFalse(self.view().removed)
        self.fixture()
        self.native[self.key] = b'unknown'
        self.assertFalse(self.view().removed)
        self.fixture()
        self.native[self.oid] = self.native[self.oid].replace(self.oid.encode(),self.base.encode())
        with self.assertRaisesRegex(ValueError,'identity'):
            self.view()

    def test_visible_files_keep_their_binding(self):
        self.fixture()
        path = 'Documents/Example/Ext/ObjectModule.bsl'
        self.files[path] = self.native[self.key]
        self.assertFalse(self.view().removed)
        self.assertEqual(fallback.export_coverage.require_complete_export(
            self.view(), self.records, self.files), {path:self.key})

    def test_template_requires_native_inheritance_and_matching_binding(self):
        self.fixture('Template','.0',[('Template',0)],self.base)
        self.assertEqual(self.view().removed,{self.key})
        self.node.find(MD+'Properties/'+MD+'ExtendedConfigurationObject').text = self.oid
        with self.assertRaisesRegex(ValueError,'binding'):
            self.view()
        self.fixture('Template','.0',[('Template',3)],self.base)
        with self.assertRaisesRegex(ValueError,'state'):
            self.view()

    def test_exact_inventory_and_no_edits_of_inactive_records(self):
        self.fixture()
        report = fallback._bindings({self.key:[]},1,'opaque_export_refused',tool='designer',inactive=self.view().removed)
        with self.assertRaisesRegex(ValueError,'no active XML'):
            extension_preparation.export_bindings(report,{}, {self.key})
        for key in self.entries:
            with self.subTest(key=key):
                self.fixture()
                self.entries[key] = bytes(20)
                with self.assertRaisesRegex(ValueError,'inventory'):
                    self.view()

    def test_existing_literals_need_full_binding_and_unchanged_owner_stream_and_xml(self):
        self.fixture()
        path, raw = 'Documents/Example.xml', b'<Ref>0:'+self.base.encode()+b'</Ref>'
        self.image.manifest.root_id = self.base
        self.records[self.oid]['parent_id'] = self.base
        with TemporaryDirectory() as temp:
            folder=Path(temp).resolve()
            source=folder/'source.cfe'
            source.write_bytes(b'archive')
            pinned=SimpleNamespace(records=dict(self.entries),manifest=self.image.manifest,
                                   stamp=platform_extension.extension_image.stamp(source.stat()))
            bound=SimpleNamespace(root_id=self.base,image=pinned)
            proof=(bound,source)
            calls=[]
            @contextmanager
            def database(*args,**kwargs):
                def config(step,op,target,*names):
                    calls.append((op,names))
                    output=Path(target.split('=',1)[1])/path
                    output.parent.mkdir()
                    output.write_bytes(raw)
                yield config
            def verify(proof, relative=path, data=raw, cache=None):
                with TemporaryDirectory(dir=temp) as stage:
                    platform_extension.verify_references(self.image,proof,{relative:self.key},
                        self.records,{relative:data},self.platform,Path(stage),tool,10,cache=cache)
            tool = folder/'ibcmd.exe'
            tool.touch()
            with patch.object(platform_extension,'extension_identity',return_value=(pinned,'Example')), \
                    patch.object(platform_export,'database',database):
                verify(proof)
                self.assertEqual(calls,[(('export','objects'),('Document.Example',))])
                def scope(cache, binding, keys, platform, candidate):
                    candidate.write_bytes(b'scope')
                    return SimpleNamespace(stamp=platform_extension.extension_image.stamp(candidate.stat()))
                with patch.object(platform_extension,'reference_scope',side_effect=scope):
                    calls.clear()
                    verify(proof, cache=object())
                    self.assertEqual(len(calls),1)
                    calls.clear()
                    with self.assertRaisesRegex(ValueError,'Unresolved'):
                        verify(proof,data=raw+b' ',cache=object())
                    self.assertEqual(len(calls),2)
                with patch.object(platform_extension,'reference_scope',side_effect=ValueError('bad index')):
                    calls.clear()
                    verify(proof, cache=object())
                    self.assertEqual(len(calls),1)
                with self.assertRaisesRegex(ValueError,'Unresolved'):
                    verify(proof, data=raw+b' ')
                with self.assertRaisesRegex(ValueError,'Unresolved'):
                    verify(proof,'other.xml')
                for k in self.entries:
                    with patch.dict(self.image.records,{k:bytes(20)}), self.assertRaisesRegex(ValueError,'changed'):
                        verify(proof)
                bound.image.records.pop(self.key)
                with self.assertRaisesRegex(ValueError,'inventory'):
                    verify(proof)
                with self.assertRaisesRegex(ValueError,'bound'):
                    verify(None)
                self.assertEqual(len(calls),3)
