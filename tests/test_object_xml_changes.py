"""Readable diffs delegate conversion and refuse partial compiler results."""
import base64
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
from test_repository_cache import snapshot, docs, ROOT, CHILD
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as s
from crs_tools.exports import object_xml_changes as view


def frame(oid, parent, kind=None, name='Object'):
    description = docs(oid, parent)
    if kind: description[0][2] = s.atom(metadata_identifiers.class_id(kind))
    description[0][9] = s.atom(name, True)
    return snapshot(oid, description, b'body')


class ObjectXMLChangesTests(unittest.TestCase):
    def setUp(self):
        version_check = patch.object(view.ibcmd_runtime, 'require', return_value=(0, 7, 0))
        version_check.start()
        self.addCleanup(version_check.stop)

    def context(self): return [frame(ROOT, s.ZERO), frame(CHILD, ROOT)]

    def test_minimal_context_names_and_missing_ancestor(self):
        image, name = view.rows(self.context(), CHILD)
        self.assertEqual(name, 'Catalog.Object')
        self.assertEqual(set(image), {ROOT, CHILD, 'root', 'version', 'versions'})
        with self.assertRaises(view.ExportUnavailable): view.rows([frame(CHILD, ROOT)], CHILD)
        with self.assertRaises(ValueError): view.rows(self.context()*2, CHILD)

    def test_form_uses_owner_chain_without_other_objects(self):
        form_id = '66666666-6666-4666-8666-666666666666'
        _, name = view.rows(self.context()+[frame(form_id, CHILD, 'CatalogForm', 'ItemForm')], form_id)
        self.assertEqual(name, 'Catalog.Object.Form.ItemForm')

    def test_native_class_names_use_xml_compiler_selectors(self):
        for storage_name, expected in (
                ('Sequences', 'Sequence.Object'),
                ('DocumentNumerators', 'DocumentNumerator.Object'),
                ('ChartOfCharacteristicType', 'ChartOfCharacteristicTypes.Object')):
            with self.subTest(kind=storage_name):
                _, name = view.rows([frame(ROOT, s.ZERO), frame(CHILD, ROOT, storage_name)], CHILD)
                self.assertEqual(name, expected)

    def test_compact_standalone_read_preserves_the_file_and_requires_every_item(self):
        from crs_tools.changes.standalone_exchange import restore_settings

        source=s.text_bytes([[s.atom(2),s.atom(1),s.atom(CHILD)]])
        raw=(b'<StandaloneContent xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.20">'
             b'<UsedItem><Metadata>Catalog.Object</Metadata></UsedItem></StandaloneContent>\n')
        self.assertEqual(restore_settings(raw,source,ROOT,[],{}),raw)
        missing=raw.replace(b'<UsedItem><Metadata>Catalog.Object</Metadata></UsedItem>',b'')
        with self.assertRaisesRegex(ValueError,'omitted standalone content references'):
            restore_settings(missing,source,ROOT,[],{})

    def test_large_addressed_context_closes_body_dependencies_and_checks_selected_metadata(self):
        from test_repository_cache import context,OTHER

        root=docs(ROOT,s.ZERO);owner=docs(CHILD,ROOT);child=docs(OTHER,CHILD)
        child[0][2]=s.atom(metadata_identifiers.class_id('CatalogForm'))
        collection=dict(class_id=s.val(owner[0][2]),ids=[CHILD])
        graph=context({ROOT:root,CHILD:owner,OTHER:child})
        plan=dict(collections=[collection],dependencies=[],references=[OTHER])
        result=view.addressed_context(graph,ROOT,root[0],plan,[])
        self.assertEqual(result['body_ids'],[CHILD,OTHER])
        owner[0][9]=s.atom('NewName',True)
        with self.assertRaisesRegex(ValueError,'Snapshot/context mismatch'):
            view.addressed_context(graph,CHILD,owner[0],dict(collections=[],dependencies=[],references=[]),[])

    def test_addressed_filter_feature_selects_its_unique_descriptor_owner(self):
        from test_repository_cache import context,OTHER

        feature='77777777-7777-4777-8777-777777777777'
        root=docs(ROOT,s.ZERO);owner=docs(CHILD,ROOT);criterion=docs(OTHER,ROOT)
        owner[0][13]=[s.atom(1),s.atom(feature)]
        rows={ROOT:root,CHILD:owner,OTHER:criterion}
        plan=dict(collections=[],dependencies=[],references=[feature],feature_references=[feature])
        result=view.addressed_context(context(rows),OTHER,criterion[0],plan,[])
        self.assertEqual(result['body_ids'],[ROOT,CHILD])
        root[0][13]=[s.atom(1),s.atom(feature)]
        with self.assertRaisesRegex(ValueError,'multiple native owners'):
            view.addressed_context(context(rows),OTHER,criterion[0],plan,[])

    def test_retained_configuration_envelope_is_available_for_structural_checks(self):
        from crs_tools.metadata import native_configuration_reader as reader
        from test_repository_cache import OTHER

        a=s.atom;feature=OTHER;catalog=metadata_identifiers.class_id('Catalog')
        common=[a(3),[a(1),a(0),a(feature)],a(0),a(0),a('Config',True),*([a(0)]*4)]
        props=[a(68),[a(0),common],*([a(0)]*59)]
        props[reader.PROPERTY_SLOTS['Version']]=a('1.2.3',True)
        body=[[a(2),[a(ROOT)],a(0),[a(reader.ROOT_FEATURE_CLASS),[a(1),props,[a(catalog),a(1),a(CHILD)]]]]]
        platform='8.3.27.1936'
        self.assertEqual(reader.stored_collections(body,ROOT,platform),{catalog:[CHILD]})
        self.assertEqual(reader.contained_objects(body,ROOT,platform),{reader.ROOT_FEATURE_CLASS:feature})
        self.assertEqual(reader.configuration_version(body,ROOT,platform),'1.2.3')
        with self.assertRaisesRegex(ValueError,'Unsupported Configuration property layout'):
            reader.common_properties(body,ROOT,platform)
        with self.assertRaises(ValueError):
            reader.stored_collections(body,CHILD,platform)
        common[1][2]=a(s.ZERO)
        with self.assertRaisesRegex(ValueError,'Invalid retained Configuration identity'):
            reader.stored_collections(body,ROOT,platform)

    def test_xml_properties_keep_stable_element_identity(self):
        before = b'<Form><Items><Field id="1" name="A"/><Field id="2" name="B"/></Items></Form>'
        reordered = b'<Form><Items><Field id="2" name="B"/><Field id="1" name="A"/></Items></Form>'
        self.assertEqual(view.properties(before), view.properties(reordered))
        after = before.replace(b'name="A"', b'name="Changed"')
        a, b = view.properties(before), view.properties(after)
        changed = [key for key in a if a[key] != b[key]]
        self.assertEqual(changed, ['Form/Items[1]/Field[id=1]/@name'])
        with self.assertRaises(ValueError): view.properties(b'<Form><F id="1"/><F id="1"/></Form>')
        with self.assertRaises(ValueError): view.properties(b'<!DOCTYPE F><F/>')

    def request(self, executable):
        return dict(object_id=CHILD, executable=str(executable), platform='8.5.1.1529', before=self.context(), after=self.context())

    def test_readable_module_properties_and_binary_without_native_profiles(self):
        old = {'Object.xml': b'<Object><Properties><Comment>old</Comment></Properties></Object>',
               'Ext/Module.bsl': b'old\n', 'Ext/Image.bin': b'\0\xff'}
        new = {'Object.xml': b'<Object><Properties><Comment>new</Comment></Properties></Object>',
               'Ext/Module.bsl': b'new\n', 'Ext/Image.bin': b'\0\xfe'}
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory)/'ibcmd'; exe.write_bytes(b'fake')
            with patch.object(view, 'export', side_effect=[old, new]): result = view.compare(self.request(exe))
        self.assertEqual(result['status'], 'available')
        files = {r['path']: r for r in result['files']}
        self.assertIn('-old\n+new\n', files['Ext/Module.bsl']['diff'])
        self.assertEqual(files['Object.xml']['properties'], [dict(path='Object/Properties[1]/Comment[1]', before='old', after='new')])
        self.assertEqual(files['Ext/Image.bin']['after']['format'], 'binary')

    def test_creation_deletion_and_failure_are_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory)/'ibcmd'; exe.write_bytes(b'fake')
            for absent, action in [('before', 'create'), ('after', 'delete')]:
                request = self.request(exe); request[absent] = None
                with patch.object(view, 'export', return_value={'Ext/Module.bsl': b'code'}): result = view.compare(request)
                self.assertEqual(result['files'][0]['action'], action)
            with patch.object(view, 'export', side_effect=view.ExportUnavailable('unsupported property')):
                result = view.compare(self.request(exe))
            self.assertEqual(result, dict(status='unavailable', side='before', reason='unsupported property', representation='xml'))

    def test_persistent_history_reuses_the_other_side_in_a_new_comparison(self):
        old = self.context()
        middle = [old[0], frame(CHILD, ROOT, name='Second')]
        new = [old[0], frame(CHILD, ROOT, name='Third')]
        outputs = [{'Ext/Module.bsl': value} for value in (b'one\n', b'two\n', b'three\n')]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exe = root/'ibcmd'; exe.write_bytes(b'first compiler')
            first = dict(self.request(exe), before=old, after=middle)
            second = dict(first, before=middle, after=new)
            cache = root/'cache'
            with patch.dict(os.environ, CRS_HISTORY_XML_CACHE=str(cache)):
                with patch.object(view, 'export', side_effect=outputs[:2]) as export:
                    view.compare(first)
                    self.assertEqual(export.call_count, 2)
                with patch.object(view, 'export', return_value=outputs[2]) as export:
                    comparison = view.compare(second)
                    export.assert_called_once()
                    self.assertEqual(export.call_args.args[2], new)
                with patch.object(view, 'export', side_effect=AssertionError('warm cache must be read')):
                    self.assertEqual(view.compare(second), comparison)
                with closing(sqlite3.connect(cache/'history-xml-v1.sqlite3')) as db, db:
                    db.execute("UPDATE exports SET payload = X'7B7D'")
                with patch.object(view, 'export', side_effect=outputs[1:]) as export:
                    self.assertEqual(view.compare(second), comparison)
                    self.assertEqual(export.call_count, 2)
                exe.write_bytes(b'next compiler')
                with patch.object(view, 'export', side_effect=outputs[1:]) as export:
                    self.assertEqual(view.compare(second), comparison)
                    self.assertEqual(export.call_count, 2)

    def test_failed_historical_export_can_be_retried(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exe = root/'ibcmd'; exe.write_bytes(b'fake')
            with patch.dict(os.environ, CRS_HISTORY_XML_CACHE=str(root/'cache')):
                request = dict(self.request(exe), before=None)
                with patch.object(view, 'export', side_effect=view.ExportUnavailable('unsupported data')):
                    self.assertEqual(view.compare(request)['status'], 'unavailable')
                with patch.object(view, 'export', return_value={'Ext/Module.bsl': b'code'}) as export:
                    self.assertEqual(view.compare(request)['status'], 'available')
                    export.assert_called_once()

    def test_history_cache_evicts_older_payloads_at_the_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = view.history_xml_cache.Cache(Path(directory)/'cache.sqlite3', b'exporter')
            old, new = cache.key('old'), cache.key('new')
            payload = {'Data.bin': bytes(32)}
            with patch.object(view.history_xml_cache, 'BUDGET', 100):
                cache.write(old, payload)
                self.assertEqual(cache.read(old), payload)
                cache.write(new, payload)
                self.assertIsNone(cache.read(old))
                self.assertEqual(cache.read(new), payload)

    def test_export_checks_asset_coverage_and_selected_uuid(self):
        good = dict(tables=[dict(source_assets=dict(status='complete', candidate_set_complete=True,
                        expected=0, emitted=0, opaque=0, missing=0, opaque_property_count=0))])
        def run_case(report, written, raw):
            with tempfile.TemporaryDirectory() as directory:
                work = Path(directory)/'work'
                def compiler(args, **kwargs):
                    if args[1] == 'mssql-dump-config': return subprocess.CompletedProcess(args, 0, json.dumps(report).encode(), b'')
                    target = Path(args[args.index('--target-dir')+1]); target.mkdir()
                    if written:
                        (target/'Object.xml').write_bytes(raw)
                    response = dict(objects=[dict(object='Catalog.Object', written=written)])
                    return subprocess.CompletedProcess(args, 0, json.dumps(response).encode(), b'')
                with patch.object(view.subprocess, 'run', side_effect=compiler), patch.object(view.object_view_context, 'plan', return_value=dict(collections=[], references=[])):
                    return view.export(Path('ibcmd'), '8.5.1.1529', self.context(), CHILD, work)
        xml = ('<MetaDataObject xmlns="urn:test"><Catalog uuid="'+CHILD+'"/></MetaDataObject>').encode()
        self.assertEqual(run_case(good, ['Object.xml'], xml), {'Object.xml': xml})
        for written, raw in [([], xml), (['Object.xml'], b'<Other/>')]:
            with self.assertRaises(view.ExportUnavailable): run_case(good, written, raw)
        bad = json.loads(json.dumps(good)); bad['tables'][0]['source_assets']['opaque_property_count'] = 1
        with self.assertRaises(view.ExportUnavailable): run_case(bad, ['Object.xml'], xml)
        bad = json.loads(json.dumps(good)); bad['tables'][0]['source_assets']['expected'] = 1
        with self.assertRaises(view.ExportUnavailable): run_case(bad, ['Object.xml'], xml)
        with self.assertRaises(ValueError): run_case(good, ['../Object.xml'], xml)

    def test_scoped_unknown_declaration_error_stops_before_stream_export(self):
        key=CHILD+'.1c'
        source=self.context()[:1]+[snapshot(CHILD,docs(CHILD,ROOT,streams={key:ROOT}),b'body',{key:b'asset'})]
        warning=dict(source_row_id=CHILD,classification='source_asset_candidate_missing',code='unknown.error')
        coverage=dict(status='unknown',affected_assets=[warning],reasons={'unknown.error':1})
        inventory=dict(candidate_set_complete=True,expected=1,emitted=1,missing=0,entries=[])
        report=dict(tables=[dict(source_assets=coverage,metadata_root_inventory=inventory)])
        checked=subprocess.CompletedProcess([],0,json.dumps(report).encode(),b'')
        for selection in (dict(declaration_only=True),dict(selected_assets={key})):
            with self.subTest(selection=selection), tempfile.TemporaryDirectory() as directory, \
                 patch.object(view.subprocess,'run',side_effect=[checked]) as run, \
                 patch.object(view.object_view_context,'plan',return_value=dict(collections=[],references=[])):
                with self.assertRaisesRegex(view.ExportUnavailable,'declaration: unexpected diagnostics'):
                    view.export(Path('ibcmd'),'8.5.1.1529',source,CHILD,Path(directory)/'work',**selection)
                run.assert_called_once()

    def test_scope_diagnostic_can_use_a_verified_cf_with_the_same_resource_inverse(self):
        from crs_tools.exports import scoped_cf_export

        key=CHILD+'.1c'
        source=self.context()[:1]+[snapshot(CHILD,docs(CHILD,ROOT,streams={key:ROOT}),b'body',{key:b'asset'})]
        inventory=dict(candidate_set_complete=True,expected=1,emitted=1,missing=0,entries=[])
        warning=dict(source_row_id=key,classification='source_asset_candidate_missing',
                     code='source_asset.discovery.predefined_data_decoder_failed')
        coverage=dict(status='unknown',candidate_set_complete=False,expected=1,emitted=1,opaque=0,missing=0,
                      opaque_property_count=0,affected_assets=[warning])
        report=dict(tables=[dict(source_assets=coverage,metadata_root_inventory=inventory)])
        checked=subprocess.CompletedProcess([],0,json.dumps(report).encode(),b'')
        rejected=subprocess.CompletedProcess([],1,b'',b'Error: selected source asset conversion is incomplete: 0 opaque, 0 missing')
        files={'Catalogs/Object.xml':b'declaration','Catalogs/Object/Ext/Predefined.xml':b'complete data'}
        inverse=Mock()
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(view.subprocess,'run',side_effect=[checked,rejected]), \
             patch.object(view.object_view_context,'plan',return_value=dict(collections=[],references=[])), \
             patch.object(scoped_cf_export,'selected',return_value=files) as fragment:
            result=view.export(Path('ibcmd'),'8.5.1.1529',source,CHILD,Path(directory)/'work',
                               selected_assets={key},diagnostic_verifier=inverse)
            self.assertEqual(result,files)
            self.assertEqual(fragment.call_args.args[4],{key})
            self.assertEqual(fragment.call_args.kwargs['inverse_streams'],{key})
            inverse.assert_called_once_with(files,{key})

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(view.subprocess,'run',side_effect=[checked,rejected]), \
             patch.object(view.object_view_context,'plan',return_value=dict(collections=[],references=[])), \
             patch.object(scoped_cf_export,'selected',side_effect=ValueError('Missing requested row')) as fragment:
            with self.assertRaisesRegex(view.ExportUnavailable,'Missing requested row'):
                view.export(Path('ibcmd'),'8.5.1.1529',source,CHILD,Path(directory)/'work',
                            selected_assets={key},diagnostic_verifier=lambda *_:self.fail('Unchecked inverse'))
            fragment.assert_called_once()

    def test_scoped_cf_does_not_admit_unproved_or_nonempty_predefined_stream(self):
        from crs_tools.exports import scoped_cf_export as fragment
        from crs_tools.repository import cf_versions

        key=CHILD+'.1c'
        versions=cf_versions.version_bytes(dict.fromkeys(('', 'root', 'versions', CHILD, key),ROOT))
        image={'root':s.text_bytes([[s.atom(2),s.atom(ROOT)]]),CHILD:b'catalog',key:b'nonempty predefined','versions':versions}
        report={'export':{'storage':{'entries':[
            {'logical_key':CHILD,'disposition':'supported','outputs':['Catalogs/Object.xml']},
            {'logical_key':key,'disposition':'opaque','outputs':[]},
        ]}}}
        for approved in (set(),{key}):
            with self.subTest(inverse=bool(approved)), tempfile.TemporaryDirectory() as directory, \
                 patch.object(fragment.cf_records,'write_cf'), \
                 patch.object(fragment.native_predefined_reader,'read',return_value={'Item':ROOT}) as read:
                compiler=unittest.mock.MagicMock()
                active=compiler.return_value.__enter__.return_value
                active.work=Path(directory);active.export_configuration.return_value=report
                with self.assertRaisesRegex(ValueError,'did not support every selected record'):
                    fragment.selected(Path('ibcmd'),'8.5.1.1529',image,CHILD,{key},{},{},
                        kind='Catalog',definition='Catalogs/Object.xml',inverse_streams=approved,compiler_factory=compiler)
                self.assertEqual(read.call_count,int(bool(approved)))

    def test_missing_scoped_root_uses_the_original_collection_plan(self):
        from crs_tools.exports import scoped_cf_export

        descriptor=dict(uuid=ROOT,emitted_path=None,
                        diagnostic=dict(code='metadata_source.unknown.malformed.legacy_option_none'))
        inventory=dict(candidate_set_complete=True,expected=1,emitted=0,missing=1,entries=[descriptor])
        report=dict(tables=[dict(metadata_root_inventory=inventory)])
        checked=subprocess.CompletedProcess([],0,json.dumps(report).encode(),b'')
        original=dict(collections=[dict(ids=[CHILD],class_id=metadata_identifiers.class_id('Catalog'),tag='Catalog')],
                      references=[])
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(view.subprocess,'run',return_value=checked) as compiler, \
             patch.object(view.object_view_context,'plan',return_value=original), \
             patch.object(scoped_cf_export,'selected',return_value={'Configuration.xml':b'complete root'}) as fragment:
            result=view.export(Path('ibcmd'),'8.5.1.1529',self.context(),ROOT,Path(directory)/'work',
                               declaration_only=True)
            self.assertEqual(result,{'Configuration.xml':b'complete root'})
            compiler.assert_called_once()
            self.assertIs(fragment.call_args.args[5],original)
            self.assertTrue(fragment.call_args.kwargs['project_root'])

    def test_current_root_reads_every_declared_stream_with_projected_collections(self):
        from crs_tools.exports import scoped_cf_export

        key=ROOT+'.8'
        for streams in ({},{key:b'home page'}):
            with self.subTest(streams=bool(streams)), tempfile.TemporaryDirectory() as directory, \
                 patch.object(view.object_view_context,'plan',return_value=dict(collections=[],references=[])), \
                 patch.object(scoped_cf_export,'selected',return_value={'Configuration.xml':b'complete root'}) as fragment:
                header=docs(ROOT,s.ZERO,streams={name:ROOT for name in streams})
                sources=[snapshot(ROOT,header,b'native configuration',streams)]
                result=view.export(Path('ibcmd'),'8.5.1.1529',sources,ROOT,Path(directory)/'work',current_read=True)
                self.assertEqual(result,{'Configuration.xml':b'complete root'})
                self.assertEqual(fragment.call_args.args[4],set(streams))
                self.assertTrue(fragment.call_args.kwargs['project_root'])

        missing_header=docs(ROOT,s.ZERO,streams={key:ROOT})
        missing=dict(snapshots=[],_native_input=dict(image={ROOT:b'root'},objects={ROOT:missing_header},
            versions={ROOT:dict(local=ROOT,externals={key:ROOT})}))
        with tempfile.TemporaryDirectory() as directory, patch.object(scoped_cf_export,'selected') as fragment:
            with self.assertRaisesRegex(ValueError,'Missing selected native assets'):
                view.export(Path('ibcmd'),'8.5.1.1529',missing,ROOT,Path(directory)/'work',current_read=True)
            fragment.assert_not_called()

    def test_read_context_resolves_home_page_references_without_standalone(self):
        from test_native_resource_references import COMMAND, ROLE, page

        key=ROOT+'.8'
        header=docs(ROOT,s.ZERO,streams={key:ROOT})
        request=dict(object_id=ROOT,platform='8.5.1.1529',snapshot=snapshot(ROOT,header,b'root',{key:page()}))
        with patch.object(view.object_view_context,'plan',return_value=dict(collections=[],references=[])):
            result=view.read_context(request)
        self.assertEqual(result['references'],sorted((COMMAND,ROLE)))
        self.assertEqual(result['dependencies'],sorted((COMMAND,ROLE)))

    def test_cycles_and_non_configuration_root_are_rejected(self):
        form_id = '66666666-6666-4666-8666-666666666666'
        with self.assertRaises(ValueError):
            view.rows([frame(ROOT, s.ZERO), frame(CHILD, form_id), frame(form_id, CHILD, 'CatalogForm')], CHILD)
        with self.assertRaises(ValueError):
            view.rows([frame(ROOT, s.ZERO, 'Catalog'), frame(CHILD, ROOT)], CHILD)

    def test_invalid_executable_is_not_an_empty_diff(self):
        with self.assertRaises(ValueError): view.compare(self.request(Path('/nonexistent/ibcmd')))
