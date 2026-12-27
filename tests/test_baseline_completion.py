"""Offline checks for widening coverage without changing component revisions."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from crs_tools.exports.configuration_inventory import ExportFiles
from crs_tools.formats.xml_qnames import DUMP_INFO, XR
from crs_tools.repository.cf_versions import expected_versions
from crs_tools.workspace import baseline_completion as completion


ROOT = '00000000-0000-4000-8000-000000000001'
FORM = '00000000-0000-4000-8000-000000000002'
KEY = FORM+'.0'
REV = '00000000-0000-4000-8000-000000000003'
PATH = 'Catalogs/Example/Forms/Choice'


class CompletionTests(unittest.TestCase):
    def setUp(self):
        self.state = dict(root_id=ROOT, objects={
            ROOT:dict(local=REV, externals={}),
            FORM:dict(local=REV, externals={KEY:REV})})
        self.records = {ROOT:dict(kind='Configuration',name='Example',path='Configuration.xml'),
                        FORM:dict(kind='Form',name='Choice',parent_id=ROOT,path=PATH+'.xml')}
        labels = {ROOT:'Configuration.Example',FORM:'Form.Choice',KEY:'Form.Choice.Form'}
        entries = ''.join(f'<Metadata name="{labels[k]}" id="{k}" configVersion="{v}"/>'
                          for k,v in expected_versions(self.state).items())
        self.raw = (f'<ConfigDumpInfo xmlns="{DUMP_INFO[1:-1]}" format="Hierarchical" version="2.21">'
                    f'<ConfigVersions>{entries}</ConfigVersions></ConfigDumpInfo>').encode()
        self.session = Mock()
        self.session.inventory.side_effect = lambda dest:(dest/'ConfigDumpInfo.xml').write_bytes(self.raw)
        self.files = ExportFiles(None, {})

    def supplement(self, forms):
        with tempfile.TemporaryDirectory() as work:
            completion._supplement(self.session,Path(work),self.state,self.records,self.files,forms,{},None)
        self.session.dump.assert_not_called()

    def test_picture_references_are_bound_to_named_items(self):
        path = PATH+'/Ext/Form.xml'
        form = (f'<Form xmlns:xr="{XR[1:-1]}"><PictureDecoration name="Logo">'
                '<Picture><xr:Abs>icon.png</xr:Abs></Picture></PictureDecoration></Form>').encode()
        self.assertEqual(completion._pictures(path,form), {PATH+'/Ext/Form/Items/Logo/icon.png'})
        with self.assertRaises(ValueError):
            completion._pictures(path,form.replace(b'icon.png',b'../outside'))
        with self.assertRaises(ValueError):
            completion._pictures(path,form.replace(b' name="Logo"',b''))

    def test_workspace_init_requires_explicit_same_head_and_never_reinitializes(self):
        from crs_tools.workspace import repository_baseline as baseline
        binding = dict(repository_id=ROOT, platform='8.3.27.1936', repository_version=REV)
        repo = Mock()
        active = dict(binding, kind='partial', working_directory=None)
        with tempfile.TemporaryDirectory() as work, \
                patch.object(baseline.repository_cache,'repository_binding',return_value=binding), \
                patch.object(baseline,'header',return_value=active), \
                patch.object(baseline,'reuse_current',return_value={'kind':'partial'}) as reuse, \
                patch.object(baseline,'initialize',side_effect=AssertionError('unexpected full export')), \
                patch.object(baseline.shared_native,'refresh_workspace',side_effect=AssertionError('unexpected download')), \
                patch.object(completion,'promote',return_value={'kind':'complete'}) as promote:
            (Path(work)/'baseline.json').touch()
            config = dict(cache_directory=work,environment_sync={'environment':'test'},expected_workspace_head=binding)
            self.assertEqual(baseline.initialize_workspace(repo,{},config)['kind'], 'partial')
            self.assertTrue(reuse.call_args.kwargs['allow_partial'])
            promote.assert_not_called()
            self.assertEqual(baseline.initialize_workspace(repo,{'allow_partial':False},config)['kind'],'complete')
            promote.assert_called_once()
            active['repository_version'] = FORM
            with self.assertRaisesRegex(ValueError, 'Synchronize'):
                baseline.initialize_workspace(repo,{'allow_partial':False},config)
            promote.assert_called_once()

    def test_common_template_keeps_its_representation_during_stream_checks(self):
        from crs_tools.formats.xml_qnames import MD
        from crs_tools.metadata import metadata_identifiers
        from crs_tools.formats.native_metadata import ZERO
        from crs_tools.exports.export_coverage import require_complete_export
        from crs_tools.repository.cf_versions import digest

        template = 'CommonTemplates/Example.xml'
        target = 'CommonTemplates/Example/Ext/Template.txt'
        class_id = metadata_identifiers.class_id('CommonTemplate')
        raw = (f'<MetaDataObject xmlns="{MD[1:-1]}"><CommonTemplate uuid="{ROOT}">'
               '<Properties><Name>Example</Name><TemplateType>TextDocument</TemplateType>'
               '</Properties></CommonTemplate></MetaDataObject>').encode()
        key = ROOT+'.0'
        native = dict(class_id=class_id, parent_id=ZERO, local=REV, externals={key:REV})
        state = dict(root_id=ROOT,objects={ROOT:native},entries={ROOT:'sha',key:'sha'})
        files = {template:raw,target:b'text'}
        rows = {p:dict(bytes=len(v),sha256=digest(v)) for p,v in files.items()}
        data = dict(objects={ROOT:dict(parent_id=ZERO,class_id=class_id,local_version=REV,
                     definition=dict(kind='CommonTemplate',name='Example',path=template))},files=rows,
                    entries={k:dict(version=REV,status='supported',owner_id=ROOT) for k in state['entries']})
        def scan(*,observe):
            observe[1](template,raw)
            return rows
        records = completion._audit(Mock(inventory=scan),data,state)[1]
        self.assertEqual(require_complete_export({key:b'text'},records,files),{target:key})

    def test_unbound_asset_names_the_file_and_blocks_completion(self):
        files = {r['path']:{} for r in self.records.values()}
        files['Ext/Unexpected.dat'] = {}
        with self.assertRaisesRegex(ValueError, 'Incomplete native file bindings .*Ext/Unexpected.dat'):
            completion.xml_inventory.complete(self.state, files, self.records, {})

    def test_inventory_only_and_selected_form(self):
        self.supplement(set())
        self.assertEqual(self.files['ConfigDumpInfo.xml'], self.raw)
        self.session.objects.assert_not_called()
        def export(dest, selection):
            self.assertEqual(selection, ['Form.Choice','Form.Choice.Form'])
            form = dest/PATH/'Ext/Form.xml'
            form.parent.mkdir(parents=True)
            form.write_bytes(b'<Form/>')
        self.session.objects.side_effect = export
        self.supplement({FORM})
        self.assertEqual(self.files[PATH+'/Ext/Form.xml'],b'<Form/>')

    def test_rejects_bad_versions_wrong_owner_and_ambiguous_names(self):
        original = self.raw
        for bad in (original.replace(b'Hierarchical',b'Linear'),
                    original.replace(b'Form.Choice.Form',b'Form.Other.Form'),
                    original.replace(b'Form.Choice.Form',b'Form.Choice'),
                    original.replace(expected_versions(self.state)[KEY].encode(), b'f'*40)):
            self.raw = bad
            with self.assertRaises(ValueError):
                self.supplement({FORM})
        self.session.objects.assert_not_called()
        self.assertFalse(self.files)

    def test_rejects_missing_or_foreign_output(self):
        with self.assertRaisesRegex(ValueError,'Incomplete'):
            self.supplement({FORM})
        self.session.objects.side_effect = lambda dest, names:(dest/'Another.xml').write_bytes(b'other')
        with self.assertRaisesRegex(ValueError,'Unexpected platform output'):
            self.supplement({FORM})

    def test_version_or_ownership_drift_stops_before_platform(self):
        obj = self.state['objects'][ROOT]
        obj.update(parent_id='root', class_id='configuration')
        state = dict(objects={ROOT:obj}, entries={ROOT:'sha'})
        data = dict(objects={ROOT:dict(definition={'kind':'Configuration'}, parent_id='root',
                                       class_id='configuration',local_version=REV)},
                    entries={ROOT:dict(owner_id=ROOT, status='supported', version=REV)})
        completion._check_map(data,state)
        for changes in (dict(owner_id=FORM),dict(version=FORM),dict(status='failed')):
            with patch.dict(data['entries'][ROOT], changes), self.assertRaisesRegex(ValueError, 'stream identity'):
                completion._check_map(data,state)
