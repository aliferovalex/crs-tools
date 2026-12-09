"""Verify CFE containers independently of the ordinary CF service records."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import patch
from xml.etree import ElementTree as ET

SERIALIZATION=Path(__file__).resolve().parents[1]/'src'/'Сериализация'
sys.path.insert(0,str(SERIALIZATION))

import extension_image
import extension_preparation
import extension_commit
import extension_properties
import compiled_graph
import external_dependencies
import ibcmd_backend
import metadata_identifiers
import native_metadata as native
import resource_limits


ROOT='00000000-0000-4000-8000-000000000001'
MODULE='00000000-0000-4000-8000-000000000002.0'
FORM='00000000-0000-4000-8000-000000000003.0'
EXE=os.environ.get('CRS_IBCMD_TEST_EXE')
REAL_CFE=os.environ.get('CRS_IBCMD_TEST_CFE')


def build(path, *, manifest_records=None, descriptor=None, root_id=ROOT,
          layout='{216,0,{80501,0}}', **resources):
    root=f'{{2,{{{root_id}}},7}}'.encode()
    members={ROOT:root,**resources}
    checksums=members if manifest_records is None else manifest_records
    identity=f'{{2,{ROOT}'+('' if descriptor is None else ','+base64.b64encode(descriptor).decode())+'}'
    entries=','.join(f'"{name}",'+base64.b64encode(hashlib.sha1(native.compress(raw)).digest()).decode()
                     for name,raw in sorted(checksums.items()))
    manifest=f'{{0,{layout}}},{identity},{{{len(checksums)},{entries}}}'
    ibcmd_backend.write_container_image(path,{**members,'configinfo':manifest.encode()},{'configinfo'})
    return members


class CfeImageTests(unittest.TestCase):
    def setUp(self):
        scratch=TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder=Path(scratch.name)

    def test_cfe_object_boundary_by_platform_and_belonging(self):
        import configuration_export
        import xml_namespaces

        source=self.folder/'original.cfe'
        output=self.folder/'result.cfe'
        build(source)
        scenarios=(('Bot','8.5.1.1529','8.5.5.1','',80501,80501,'platform'),
                   ('WebSocketClient','8.5.4.1878','8.5.5.1','',80501,80501,'platform'),
                   ('IntegrationService','8.3.19.1','8.3.20.1','',80319,80320,'platform'),
                   ('ExternalDataSource','8.3.23.1','8.3.24.1','',80323,80324,'platform'),
                   ('BusinessProcess','8.3.24.1','8.3.25.1','',80324,80325,'platform'),
                   ('Task','8.3.24.1','8.3.25.1','',80324,80325,'platform'),
                   ('DefinedType','8.5.1.1529','8.5.1.1529','Version8_3_19',80319,80320,'extension compatibility'))
        for kind,old,supported,mode,old_format,supported_format,boundary in scenarios:
            with self.subTest(kind=kind):
                xml=self.folder/kind
                declarations=xml/configuration_export.folder(kind)
                declarations.mkdir(parents=True)
                prefix=f'<MetaDataObject xmlns="{xml_namespaces.MD}">'
                compatibility=f'<ConfigurationExtensionCompatibilityMode>{mode}</ConfigurationExtensionCompatibilityMode>' if mode else ''
                (xml/'Configuration.xml').write_text(
                    prefix+f'<Configuration uuid="{ROOT}"><Properties><Name>Lab</Name>{compatibility}</Properties>'
                    f'<ChildObjects><{kind}>Sample</{kind}></ChildObjects></Configuration></MetaDataObject>',
                    encoding='utf-8')
                node=declarations/'Sample.xml'
                declaration=(prefix+f'<{kind} uuid="{uuid.uuid4()}"><Properties><Name>Sample</Name>'
                             f'{{belonging}}</Properties></{kind}></MetaDataObject>')
                request=dict(base_cfe=str(source),directory=str(xml),output_cfe=str(output),
                             executable='unused',platform=old)
                for belonging in ('own','adopted'):
                    with self.subTest(belonging=belonging):
                        marker='<ObjectBelonging>Adopted</ObjectBelonging>' if belonging=='adopted' else ''
                        node.write_text(declaration.format(belonging=marker),encoding='utf-8')
                        files=extension_preparation.extension_files(xml)
                        root=extension_preparation.verify_xml_root(files,ROOT)
                        extension_preparation.verify_platform_objects(files,root,supported,supported_format)
                        if belonging=='own' or kind in {'IntegrationService','ExternalDataSource','BusinessProcess','Task'}:
                            with patch.object(ibcmd_backend,'Compiler') as compiler:
                                compiler.side_effect=AssertionError('Compiler started on an unsupported platform')
                                with self.assertRaisesRegex(ValueError,rf'CFE {belonging} object {kind}\.Sample requires {boundary}'):
                                    extension_preparation.prepare(request)
                                compiler.assert_not_called()
                            self.assertFalse(output.exists())
                        else:
                            extension_preparation.verify_platform_objects(files,root,old,old_format)

    def test_cfe_index_resource_boundary(self):
        import xml_namespaces

        source=self.folder/'original.cfe'
        output=self.folder/'result.cfe'
        build(source)
        working=self.folder/'xml'
        register=working/'AccumulationRegisters'/'Sample'
        resources=register/'Ext'
        resources.mkdir(parents=True)
        prefix=f'<MetaDataObject xmlns="{xml_namespaces.MD}">'
        (working/'Configuration.xml').write_text(
            prefix+f'<Configuration uuid="{ROOT}"><Properties><Name>Lab</Name></Properties>'
            '<ChildObjects><AccumulationRegister>Sample</AccumulationRegister></ChildObjects>'
            '</Configuration></MetaDataObject>',encoding='utf-8')
        declaration=register.with_suffix('.xml')
        template=(prefix+f'<AccumulationRegister uuid="{uuid.uuid4()}"><Properties><Name>Sample</Name>'
                  '{}</Properties></AccumulationRegister></MetaDataObject>')
        declaration.write_text(template.format('<ObjectBelonging>Own</ObjectBelonging>'),encoding='utf-8')
        namespace='http://v8.1c.ru/8.3/xcf/extrnprops'
        originals=(
            ('AdditionalIndexes','AdditionalIndexes','AdditionalIndex'),
            ('Aggregates','AccumulationRegisterAggregates','Aggregate'),
        )
        for resource,wrapper,item in originals:
            path=resources/(resource+'.xml')
            raw=f'<{wrapper} xmlns="{namespace}" version="2.21">{{}}</{wrapper}>'
            path.write_text(raw.format(f'<{item}/>'),encoding='utf-8')
            try:
                for platform in ('8.5.1.1529','8.5.4.1878'):
                    for donor in (False,True):
                        with self.subTest(resource=resource,platform=platform,donor=donor):
                            request=dict(base_cfe=str(source),directory=str(working),output_cfe=str(output),
                                         executable='unused',platform=platform)
                            if donor:
                                request['resource_cf']=str(source)
                            with patch.object(ibcmd_backend,'Compiler',side_effect=AssertionError('Compiler started')) as compiler:
                                with self.assertRaisesRegex(ValueError,rf'{resource}.*AccumulationRegister\.Sample'):
                                    extension_preparation.prepare(request)
                                compiler.assert_not_called()
                            self.assertFalse(output.exists())
                files=extension_preparation.extension_files(working)
                root=extension_preparation.verify_xml_root(files,ROOT)
                extension_preparation.verify_platform_objects(files,root,'8.5.5.1',80501)
                if resource=='Aggregates':
                    declaration.write_text(template.format('<ObjectBelonging>Adopted</ObjectBelonging>'),encoding='utf-8')
                    extension_preparation.verify_platform_objects(extension_preparation.extension_files(working),
                                                                  root,'8.5.1.1529',80501)
                    declaration.write_text(template.format(''),encoding='utf-8')
                path.write_text(raw.format(''),encoding='utf-8')
                extension_preparation.verify_platform_objects(extension_preparation.extension_files(working),
                                                              root,'8.5.1.1529',80501)
            finally:
                path.unlink()

    def test_unknown_required_feature_cannot_be_removed_for_compiler(self):
        source=self.folder/'unknown.cfe'
        output=self.folder/'projected.cfe'
        unknown='00000000-0000-4000-8000-000000000005'
        build(source,layout=f'{{217,0,{{80501,1,{{{unknown}}}}}}}')
        self.assertEqual(extension_image.read_manifest(source).required_features,(unknown,))
        with self.assertRaisesRegex(ValueError,'Unsupported CFE required feature'):
            extension_image.write_required_features(source,output,())
        self.assertFalse(output.exists())

    def test_native_delta_rejects_palette_feature_without_collection_change(self):
        source=self.folder/'original.cfe'
        output=self.folder/'altered.cfe'
        build(source)
        before=extension_image.read(source)
        after=extension_image.write_required_features(source,output,(extension_image.PALETTE_FEATURE,))
        self.assertEqual(before.records,after.records)
        with self.assertRaisesRegex(ValueError,'required features differ from the verified root collections'):
            extension_image.delta(before,after)

    def test_digest_and_native_delta_under_two_manifest_shapes(self):
        path=self.folder/'original.cfe'
        result=self.folder/'result.cfe'
        for descriptor in (None,b'opaque descriptor'):
            with self.subTest(descriptor=descriptor):
                build(path,descriptor=descriptor,**{MODULE:b'module'})
                build(result,descriptor=descriptor,**{MODULE:b'edited',FORM:b'new'})
                before,after=extension_image.read(path),extension_image.read(result)
                self.assertEqual(before.manifest.identity,(ROOT,80501,descriptor))
                self.assertEqual(extension_image.delta(before,after),dict(added=[FORM],changed=[MODULE],removed=[]))
                self.assertEqual(extension_image.delta(after,before),dict(added=[],changed=[MODULE],removed=[FORM]))
                self.assertEqual(before.records[ROOT],after.records[ROOT])
        build(path,**{MODULE:b'module'})
        with self.assertRaisesRegex(ValueError,'identity or format'):
            extension_image.delta(extension_image.read(path),extension_image.read(result))
        with self.assertRaisesRegex(ValueError,'Incomplete CF'):
            ibcmd_backend.read_cf(path)

    def test_declared_checksum_is_for_packed_payload(self):
        path=self.folder/'corrupted.cfe'
        original=build(path,**{MODULE:b'original'})
        build(path,manifest_records=original,**{MODULE:b'corrupted'})
        with self.assertRaisesRegex(ValueError,'packed SHA-1.*'+MODULE):
            extension_image.read(path)

    def test_reads_a_cfe_with_a_format16_preamble(self):
        path=self.folder/'wide.cfe'
        with patch.object(ibcmd_backend,'FORMAT15_OFFSET_LIMIT',1):
            build(path,**{MODULE:b'module'})
        self.assertEqual(extension_image.read(path).manifest.root_id,ROOT)

    def test_restoration_preserves_exact_payloads_in_a_wide_cfe(self):
        source=self.folder/'source.cfe'
        candidate=self.folder/'candidate.cfe'
        result=self.folder/'restored.cfe'
        build(source,descriptor=b'extension',**{MODULE:b'old module',FORM:b'original form'})
        build(candidate,descriptor=b'extension',**{MODULE:b'new module',FORM:b'normalized form'})
        before,after=extension_image.read(source),extension_image.read(candidate)
        with patch.object(ibcmd_backend,'FORMAT15_OFFSET_LIMIT',1):
            image=extension_image.restore_packed(source,before,candidate,after,{FORM},result)
        self.assertEqual(image.manifest.identity,before.manifest.identity)
        self.assertEqual(image.manifest.entries[FORM],before.manifest.entries[FORM])
        self.assertEqual(image.manifest.entries[MODULE],after.manifest.entries[MODULE])
        self.assertEqual(image.records[FORM],before.records[FORM])
        self.assertEqual(image.records[MODULE],after.records[MODULE])
        with result.open('rb') as handle:
            self.assertEqual(ibcmd_backend.primary_container_offset(handle),ibcmd_backend.FORMAT16_BASE_OFFSET)

    def test_unlisted_member_and_wrong_root_are_rejected(self):
        path=self.folder/'corrupted.cfe'
        original=build(path)
        build(path,manifest_records=original,**{MODULE:b'unlisted'})
        with self.assertRaisesRegex(ValueError,'records differ from configinfo'):
            extension_image.read(path)
        build(path,root_id='00000000-0000-4000-8000-000000000008')
        with self.assertRaisesRegex(ValueError,'root differs from configinfo'):
            extension_image.read(path)

    def test_unmapped_body_and_inventory_changes_are_rejected(self):
        source={'Configuration.xml':b'<Configuration/>'}
        target={'Configuration.xml':b'<Configuration><Version>1</Version></Configuration>'}
        change=dict(added=[],removed=[],changed=[ROOT])
        with self.assertRaisesRegex(ValueError,'no changed XML or BSL file'):
            extension_commit.changed_files(source,target,change,{ROOT:[]})
        with self.assertRaisesRegex(ValueError,'cannot add or remove stored objects'):
            extension_commit.changed_files(source,target,dict(change,added=[FORM.split('.')[0]]),{})
        with self.assertRaisesRegex(ValueError,'body has no reviewed declaration'):
            extension_commit.prepare(None,None,None,[ROOT],repository='Test',version='',platform='8.5.1.1529',
                                     configuration_version='',output=self.folder/'packet.bin')

    def test_inventory_changes_require_exact_bsl_file_addition_or_removal(self):
        declarations={'Reports/Sample.xml':b'<Report/>'}
        path='Reports/Sample/Ext/ObjectModule.bsl'
        before=dict(declarations,**{path:b'// before'})
        after=dict(declarations,**{path:b'// after'})
        for action in ('added','removed'):
            change=dict(added=[],removed=[],changed=[])
            change[action]=[MODULE]
            with self.subTest(action=action),self.assertRaisesRegex(ValueError,'file inventory differs'):
                extension_commit.changed_files(before,after,change,{MODULE:[path]})
        path='CommonForms/Sample/Ext/Form/Module.bsl'
        before=dict(declarations,**{path:b'// before'})
        with self.assertRaisesRegex(ValueError,'file inventory differs'):
            extension_commit.changed_files(before,declarations,dict(added=[],changed=[],removed=[FORM]),{FORM:[path]})

    def test_inventory_module_rejects_another_native_slot(self):
        from test_repository_cache import docs

        oid=MODULE.partition('.')[0]
        declaration=(f'<MetaDataObject xmlns="{extension_properties.Q[1:-1]}"><Report uuid="{oid}">'
                     '<Properties><Name>Object</Name></Properties></Report></MetaDataObject>').encode()
        edit=extension_commit.ModuleInventoryEdit('Reports/Object/Ext/ObjectModule.bsl',declaration,b'// test',True)
        header=docs(oid,ROOT)[0]
        raw=b'\xef\xbb\xbf// test'
        extension_commit.verify_module_inventory_edit(oid,'Report',MODULE,header,edit,raw)
        with self.assertRaisesRegex(ValueError,'native owner or slot'):
            extension_commit.verify_module_inventory_edit(oid,'Report',oid+'.2',header,edit,raw)
        with self.assertRaisesRegex(ValueError,'whole BSL file'):
            extension_commit.verify_module_inventory_edit(oid,'Report',MODULE,header,edit,raw+b' extra')

    def test_form_restoration_requires_unchanged_files_and_unique_bindings(self):
        oid=FORM.partition('.')[0]
        declaration='CommonForms/Sample.xml'
        layout='CommonForms/Sample/Ext/Form.xml'
        module='CommonForms/Sample/Ext/Form/Module.bsl'
        declaration_xml=(f'<MetaDataObject xmlns="{extension_properties.Q[1:-1]}">'
                         f'<CommonForm uuid="{oid}"/></MetaDataObject>').encode()
        original={declaration:declaration_xml,layout:b'<Form/>',module:b'// Form source'}
        actual=dict(original,**{layout:b'<Form><Changed/></Form>'})
        binding=SimpleNamespace(records={FORM:dict(object_id=oid,class_id=metadata_identifiers.class_id('CommonForm'))})
        row=dict(logical_key=FORM,outputs=[layout,module])

        def report(*entries):
            return dict(export=dict(storage=dict(entries=list(entries))))

        def restored(expected,candidate_report):
            return extension_preparation.unchanged_forms(
                [FORM],binding,original,expected,actual,report(row),candidate_report)

        self.assertEqual(restored(original,report(row)),{FORM})
        for path,raw in ((declaration,declaration_xml.replace(b'/>',b'><Properties/></CommonForm>')),
                         (layout,b'<Form><Requested/></Form>'),(module,b'// Edited module')):
            with self.subTest(path=path):
                self.assertEqual(restored(dict(original,**{path:raw}),report(row)),set())
        self.assertEqual(restored(original,report(row,dict(logical_key=MODULE,outputs=[layout]))),set())


@unittest.skipUnless(EXE and REAL_CFE,'Set CRS_IBCMD_TEST_EXE and CRS_IBCMD_TEST_CFE to the 8.5.1 form witness')
class ExtensionPreparationTests(unittest.TestCase):
    def setUp(self):
        scratch=TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder=Path(scratch.name)
        self.base=self.folder/'native-version.bin'
        shutil.copyfile(REAL_CFE,self.base)
        self.working=self.folder/'xml'
        self.output=self.folder/'updated.cfe'
        self.platform='8.5.1.1529'
        report=subprocess.run([EXE,'cf','export',str(self.base),str(self.working),'--platform',self.platform,'--index'],
                              check=True,capture_output=True)
        rows=json.loads(report.stdout)['export']['storage']['entries']
        self.form,=({row['logical_key']:name} for row in rows for name in row['outputs']
                     if name.endswith('/Ext/Form.xml'))
        self.module,=({row['logical_key']:name} for row in rows for name in row['outputs']
                       if name.startswith('CommonModules/') and name.endswith('.bsl'))

    def request(self):
        return dict(base_cfe=str(self.base),directory=str(self.working),output_cfe=str(self.output),
                    platform=self.platform,executable=EXE)

    def edit_form(self):
        xml=self.working/next(iter(self.form.values()))
        before=xml.read_bytes()
        if b'<ShowCommandBar>true' in before:
            self.assertIn(b'<CommandBarLocation>Bottom',before)
            edited=before.replace(b'<ShowCommandBar>true',b'<ShowCommandBar>false',1)
            edited=edited.replace(b'<CommandBarLocation>Bottom',b'<CommandBarLocation>None',1)
        else:
            self.assertIn(b'<ShowCommandBar>false',before)
            self.assertIn(b'<CommandBarLocation>None',before)
            edited=before.replace(b'<ShowCommandBar>false',b'<ShowCommandBar>true',1)
            edited=edited.replace(b'<CommandBarLocation>None',b'<CommandBarLocation>Bottom',1)
        xml.write_bytes(edited)

    def write_form_help(self, layout):
        import xml_compare

        primary=layout.with_name('Help.xml')
        page=primary.with_suffix('')/'ru.html'
        attachment=page.parent/'_files/example.bin'
        attachment.parent.mkdir(parents=True)
        primary.write_bytes(b'\xef\xbb\xbf<?xml version="1.0" encoding="UTF-8"?>\r\n'
            b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xs="http://www.w3.org/2001/XMLSchema" '
            b'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" version="2.21">\r\n\t<Page>ru</Page>\r\n</Help>')
        page.write_bytes(b'\xef\xbb\xbf'+xml_compare.HELP_DOCTYPE+b'<html><body>First help page</body></html>')
        attachment.write_bytes(b'\x00\xffhelp attachment')
        return primary,page,attachment

    def test_prepares_help_lifecycle_for_existing_extension_form(self):
        import commit_artifacts

        self.versioned_source()
        work=self.folder
        layout_key,layout_path=next(iter(self.form.items()))
        oid=layout_key.partition('.')[0]
        help_key=oid+'.1'
        primary,page,attachment=self.write_form_help(self.working/layout_path)
        expected_paths={path.relative_to(self.working).as_posix() for path in (primary,page,attachment)}
        record_name=primary.parent.parent.name
        for operation in ('added','changed','removed'):
            with self.subTest(operation=operation):
                self.folder=work/operation
                self.folder.mkdir()
                if operation=='changed':
                    page.write_bytes(page.read_bytes().replace(b'First help page',b'Updated help page'))
                elif operation=='removed':
                    for path in (primary,page,attachment):path.unlink()
                result,planned=self.prepare_and_plan({oid:'CommonForm'},{oid:record_name})
                expected=dict(added=[],changed=[],removed=[])
                expected[operation]=[help_key]
                self.assertEqual(result['plan']['native_records'],expected)
                self.assertEqual(set(result['plan']['record_outputs'][help_key]),expected_paths)
                self.assertEqual(result['plan']['verified_help_streams'],[help_key])
                self.assertEqual(planned['plan']['capture_ids'],[oid])
                packet=commit_artifacts.artifact(self.folder/'prepared')['packet']
                actions={layout_key:0}
                if operation!='removed':actions[help_key]=1
                self.assertEqual({row['name']:row['action'] for row in packet['externals']},actions)
                if operation=='added':
                    target=work/'with-help.cfe'
                    extension_preparation.prepare(dict(self.request(),output_cfe=str(target)))
                    self.base=target
                elif operation=='changed':
                    direct=extension_preparation.prepare(dict(self.request(),output_cfe=str(work/'edited-help.cfe')))
                    self.assertEqual(direct['native_records'],expected)

        path=primary.relative_to(self.working).as_posix()
        primary.write_bytes(b'<Help/>')
        with self.assertRaisesRegex(ValueError,'Invalid native compound resource binding'):
            extension_preparation.compound_resources({layout_key:[path]},extension_preparation.extension_files(self.working))

    def test_prepares_own_catalog_predefined_changes_from_donor(self):
        self.verify_own_catalog_predefined_changes(use_donor=True)

    def test_prepares_own_catalog_predefined_changes_from_xml(self):
        self.verify_own_catalog_predefined_changes(use_donor=False)

    def test_prepares_own_characteristic_predefined_lifecycle(self):
        self.verify_own_predefined_changes(
            'ChartOfCharacteristicTypes','ChartOfCharacteristicType','cfe_characteristic_predefined_851',
            'ChartsOfCharacteristicTypes/CRSAPI_PredefinedChartOfCharacteristicTypes.xml',
            {'First':'201f7092-93eb-45c8-b012-f9b29fa5f357'})

    def test_prepares_own_account_predefined_lifecycle(self):
        self.verify_own_predefined_changes('ChartOfAccounts','ChartOfAccounts','cfe_account_predefined_851',
            'ChartsOfAccounts/CRSAPI_PredefinedChartOfAccounts.xml',
            {'First':'c3dd5a62-da4c-45a4-b7fe-2e3743805fcd'})

    def test_prepares_own_zero_subkonto_account_changes(self):
        import configuration_export
        from external_data import VersionIndex,iter_native
        from native_predefined_reader import account_dimension_cells,read as predefined_values
        from native_storage_file import FileStorage
        import xml_namespaces

        fixtures=Path(__file__).with_name('fixtures')/'cfe_zero_subkonto_851'
        work=self.folder
        kind='ChartOfAccounts'
        owner='8276477d-3856-4c77-8ae0-3b6ab75fabe3'
        stream=owner+'.9'
        resource='ChartsOfAccounts/CRSAPI_PredefinedChartOfAccounts/Ext/Predefined.xml'
        reference=(fixtures/'reference.xml').read_bytes()
        for variant in ('linked','none'):
            for action,source in (('added','base'),('changed','items'),('removed','items'),('retained','items')):
                with self.subTest(variant=variant,action=action):
                    self.folder=work/f'{variant}-{action}'
                    self.folder.mkdir()
                    self.base=fixtures/f'{variant}-{source}.cfe'
                    self.working=self.folder/'working'
                    options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
                    with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                        files,report=extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
                    if source=='items':
                        self.assertEqual(report['recovered_zero_subkonto'],{stream:resource})
                        self.assertTrue(configuration_export.file_equal(resource,{resource:reference},files))
                    self.assertFalse(any('CRSZeroSubkonto' in path for path in files))
                    target=self.working/resource
                    if action=='retained':
                        root=self.working/'Configuration.xml'
                        raw=root.read_bytes()
                        self.assertIn(b'</Version>',raw)
                        root.write_bytes(raw.replace(b'</Version>',b'.100</Version>'))
                        output=self.folder/'candidate.cfe'
                        initial=extension_image.read(self.base)
                        result=extension_preparation.prepare(dict(self.request(),output_cfe=str(output)))
                        self.assertEqual(result['native_records'],dict(added=[],changed=[initial.manifest.root_id],removed=[]))
                        previous=list(extension_image.read_packed(self.base,initial,{stream}))
                        updated=list(extension_image.read_packed(output,extension_image.read(output),{stream}))
                        self.assertEqual(updated,previous)
                        continue
                    if action=='added':
                        target.parent.mkdir(parents=True,exist_ok=True)
                        target.write_bytes(reference)
                    elif action=='changed':
                        raw=target.read_text(encoding='utf-8-sig')
                        tree,scopes=xml_namespaces.parse(raw)
                        tree[0].find('{*}Description').text='CRSZeroChanged'
                        target.write_bytes(xml_namespaces.render(tree,raw,scopes).encode('utf-8'))
                    else:
                        target.unlink()
                    result,planned=self.prepare_and_plan({owner:kind},self.extension_names())
                    expected=dict(added=[],changed=[],removed=[])
                    expected[action]=[stream]
                    self.assertEqual(result['plan']['native_records'],expected)
                    self.assertEqual(result['plan']['verified_predefined_streams'],[stream])
                    self.assertEqual(planned['plan']['capture_ids'],[owner])
                    payload=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                    (_,_,_,streams),=iter_native(payload,{owner},partial_externals=True)
                    self.assertEqual(streams.keys(),{stream} if action!='removed' else set())
                    if stream in streams:
                        raw=native.inflate(streams[stream])
                        self.assertEqual(predefined_values(raw,kind),{'First':'c3dd5a62-da4c-45a4-b7fe-2e3743805fcd'})
                        self.assertTrue(all(native.render(cell)=='{"U"}' for *_,cell in account_dimension_cells(raw)))

    def test_prepares_cfe_subkonto_limit_changes(self):
        from external_data import VersionIndex,iter_native
        from native_predefined_reader import account_dimension_cells,account_dimension_configuration
        from native_storage_file import FileStorage
        import zero_subkonto_predefined

        fixtures=Path(__file__).with_name('fixtures')
        zero=fixtures/'cfe_zero_subkonto_851'
        positive=fixtures/'cfe_account_predefined_851'
        owner='8276477d-3856-4c77-8ae0-3b6ab75fabe3'
        stream=owner+'.9'
        resource='ChartsOfAccounts/CRSAPI_PredefinedChartOfAccounts/Ext/Predefined.xml'
        provider='e337c69a-8c44-4e1e-b0e0-d00ccedc4a50'
        work=self.folder
        cases=(('enable',zero/'linked-items.cfe',positive/'with-items.cfe',1),
               ('disable',positive/'with-items.cfe',zero/'linked-items.cfe',0),
               ('same-xml',zero/'linked-items.cfe',positive/'with-items.cfe',1),
               ('no-items',zero/'linked-base.cfe',positive/'base.cfe',1))
        for action,source,witness,limit in cases:
            with self.subTest(action=action):
                self.folder=work/action
                self.folder.mkdir()
                self.base=source
                self.working=self.folder/'working'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(witness))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    extension_preparation.reverse_export(compiler,witness,self.platform,self.working)
                if action=='same-xml':
                    (self.working/resource).write_bytes((zero/'reference.xml').read_bytes())
                result,planned=self.prepare_and_plan({owner:'ChartOfAccounts'},self.extension_names())
                expected=[owner] if action=='no-items' else [owner,stream]
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=expected,removed=[]))
                self.assertEqual(planned['plan']['capture_ids'],[owner])
                snapshot=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,_,body,streams),=iter_native(snapshot,{owner},partial_externals=True)
                name,observed,linked=account_dimension_configuration(native.inflate(body),owner,self.platform)
                self.assertEqual((name,observed,native.val(linked)),('CRSAPI_PredefinedChartOfAccounts',limit,provider))
                self.assertEqual(streams.keys(),{stream} if action!='no-items' else set())
                if stream not in streams:
                    continue
                actual=account_dimension_cells(native.inflate(streams[stream]))
                with extension_image.open_records(witness,extension_image.read(witness)) as records:
                    reference=account_dimension_cells(records[stream])
                self.assertEqual([row[:3] for row in actual],[row[:3] for row in reference])
                if action=='same-xml':
                    self.assertTrue(all(zero_subkonto_predefined.empty_table(cell) for *_,cell in actual))
                elif action=='enable':
                    for (_,_,_,cell),(_,_,_,native_cell) in zip(actual,reference):
                        self.assertEqual(native.render(cell[2][1]),native.render(native_cell[2][1]))
                        self.assertEqual(native.render(cell[2][2][6]),native.render(native_cell[2][2][6]))
                else:
                    self.assertEqual([native.render(row[-1]) for row in actual],
                                     [native.render(row[-1]) for row in reference])

    def test_reassigns_cfe_account_subkonto_provider(self):
        from external_data import VersionIndex,iter_native
        from native_predefined_reader import account_dimension_cells,account_dimension_configuration,read
        from native_storage_file import FileStorage
        import zero_subkonto_predefined

        fixtures=Path(__file__).with_name('fixtures')/'cfe_account_provider_851'
        work=self.folder
        owner='8276477d-3856-4c77-8ae0-3b6ab75fabe3'
        old_provider='e337c69a-8c44-4e1e-b0e0-d00ccedc4a50'
        new_provider='ed17a769-7159-5234-b058-dc74cb3b5e28'
        stream=owner+'.9'
        resource='ChartsOfAccounts/CRSAPI_PredefinedChartOfAccounts/Ext/Predefined.xml'
        for action,start,end,prior,final in (
                ('replace','before.cfe','after.cfe',old_provider,new_provider),
                ('reverse','after.cfe','before.cfe',new_provider,old_provider),
                ('enable','zero.cfe','after.cfe',old_provider,new_provider)):
            with self.subTest(action=action):
                self.folder=work/action
                self.folder.mkdir()
                self.working=self.folder/'working'
                self.base=fixtures/start
                witness=fixtures/end
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(witness))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    extension_preparation.reverse_export(compiler,witness,self.platform,self.working)
                if action=='enable':
                    reference_xml=fixtures.parent/'cfe_zero_subkonto_851'/'reference.xml'
                    shutil.copyfile(reference_xml,self.working/resource)
                root=extension_image.read(self.base).manifest.root_id
                result,plan=self.prepare_and_plan({owner:'ChartOfAccounts'},self.extension_names(),
                    incoming={owner:{prior:0}},relations={owner:{root:1,final:0}})
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[owner,stream],removed=[]))
                self.assertEqual(plan['plan']['capture_ids'],[owner])
                snapshot=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,_,body,streams),=iter_native(snapshot,{owner},partial_externals=True)
                name,limit,provider=account_dimension_configuration(native.inflate(body),owner,self.platform)
                self.assertEqual((name,limit,native.val(provider)),('CRSAPI_PredefinedChartOfAccounts',1,final))
                raw=native.inflate(streams[stream])
                self.assertEqual(read(raw,'ChartOfAccounts'),{'First':'c3dd5a62-da4c-45a4-b7fe-2e3743805fcd'})
                with extension_image.open_records(witness,extension_image.read(witness)) as records:
                    actual=account_dimension_cells(raw)
                    reference=account_dimension_cells(records[stream])
                self.assertEqual([row[:3] for row in actual],[row[:3] for row in reference])
                if action=='enable':
                    self.assertTrue(all(zero_subkonto_predefined.empty_table(cell) for *_,cell in actual))
                else:
                    self.assertEqual([native.render(cell[2][2][6]) for *_,cell in actual],
                                     [native.render(cell[2][2][6]) for *_,cell in reference])

        self.base=fixtures/'before.cfe'
        self.working=work/'replace'/'working'
        wrong_resource=work/'reverse'/'working'/resource
        shutil.copyfile(wrong_resource,self.working/resource)
        with self.assertRaisesRegex(ibcmd_backend.CompilationRejected,'Predefined.xml'):
            extension_preparation.prepare(self.request())
        self.assertFalse(self.output.exists())

    def test_creates_and_assigns_cfe_account_subkonto_provider(self):
        from external_data import VersionIndex,iter_native
        from native_predefined_reader import account_dimension_configuration,account_dimension_values,read
        from native_storage_file import FileStorage

        fixtures=Path(__file__).with_name('fixtures')
        work=self.folder
        self.base=fixtures/'cfe_account_predefined_851'/'with-items.cfe'
        witness=fixtures/'cfe_account_provider_851'/'after.cfe'
        owner='8276477d-3856-4c77-8ae0-3b6ab75fabe3'
        old='e337c69a-8c44-4e1e-b0e0-d00ccedc4a50'
        new='ed17a769-7159-5234-b058-dc74cb3b5e28'
        root=extension_image.read(self.base).manifest.root_id
        stream=owner+'.9'
        provider_stream=new+'.7'
        account_id='c3dd5a62-da4c-45a4-b7fe-2e3743805fcd'
        subkonto_id=str(uuid.uuid5(uuid.UUID('57140861-c8d8-4581-80bf-8f326e59b2ed'),
                                   '201f7092-93eb-45c8-b012-f9b29fa5f357'))
        for operation in ('create','replace','same-name','clear-old'):
            with self.subTest(operation=operation):
                self.folder=work/operation
                self.folder.mkdir()
                self.working=self.folder/'working'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(witness))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    extension_preparation.reverse_export(compiler,witness,self.platform,self.working)
                owners={root:'Configuration',owner:'ChartOfAccounts'}
                names=self.extension_names()
                removed=set()
                if operation in ('replace','same-name'):
                    removed.add(old)
                    owners[old]='ChartOfCharacteristicType'
                    stem=self.working/'ChartsOfCharacteristicTypes'/names[old]
                    stem.with_suffix('.xml').unlink()
                    (stem/'Ext'/'Predefined.xml').unlink()
                    root_xml=self.working/'Configuration.xml'
                    registration=f'<ChartOfCharacteristicTypes>{names[old]}</ChartOfCharacteristicTypes>'.encode()
                    raw=root_xml.read_bytes()
                    self.assertEqual(raw.count(registration),1)
                    root_xml.write_bytes(raw.replace(registration,b''))
                if operation=='same-name':
                    replacement=stem.with_name(names[new])
                    for path in (root_xml,replacement.with_suffix('.xml'),
                                 self.working/'ChartsOfAccounts'/'CRSAPI_PredefinedChartOfAccounts.xml',
                                 self.working/'ChartsOfAccounts'/'CRSAPI_PredefinedChartOfAccounts'/'Ext'/'Predefined.xml'):
                        path.write_bytes(path.read_bytes().replace(names[new].encode(),names[old].encode()))
                    (stem/'Ext').rmdir()
                    stem.rmdir()
                    replacement.rename(stem)
                    replacement.with_suffix('.xml').rename(stem.with_suffix('.xml'))
                    names[new]=names[old]
                if operation=='clear-old':
                    owners[old]='ChartOfCharacteristicType'
                    (self.working/'ChartsOfCharacteristicTypes'/names[old]/'Ext'/'Predefined.xml').unlink()
                result,plan=self.prepare_and_plan(owners,names,created={new},removed=removed,
                    incoming={owner:{old:0}},relations={owner:{root:1,new:0}})
                removed_records=[old,old+'.7'] if removed else [old+'.7'] if operation=='clear-old' else []
                self.assertEqual(result['plan']['native_records'],dict(added=[new,provider_stream],
                    changed=[root,owner,stream],removed=removed_records))
                self.assertCountEqual(plan['plan']['capture_ids'],owners)
                payload=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                rows={oid:(body,streams) for oid,_,body,streams in iter_native(payload,{owner,new},partial_externals=True)}
                body,streams=rows[owner]
                _,limit,linked=account_dimension_configuration(native.inflate(body),owner,self.platform)
                self.assertEqual((limit,native.val(linked)),(1,new))
                account_rows=native.inflate(streams[stream])
                self.assertEqual(read(account_rows,'ChartOfAccounts'),{'First':account_id})
                self.assertEqual(account_dimension_values(account_rows)[native.ZERO,account_id,'First'],((subkonto_id,True),))
                self.assertEqual(read(native.inflate(rows[new][1][provider_stream]),'ChartOfCharacteristicTypes'),
                                 {'First':subkonto_id})

    def test_rebinds_cfe_predefined_subkonto_values(self):
        from external_data import VersionIndex,iter_native
        from native_predefined_reader import account_dimension_values,read
        from native_storage_file import FileStorage

        fixtures=Path(__file__).with_name('fixtures')
        self.base=fixtures/'cfe_account_predefined_851'/'with-items.cfe'
        resource='ChartsOfAccounts/CRSAPI_PredefinedChartOfAccounts/Ext/Predefined.xml'
        values='ChartsOfCharacteristicTypes/CRSAPI_PredefinedChartOfCharacteristicTypes/Ext/Predefined.xml'
        owner='8276477d-3856-4c77-8ae0-3b6ab75fabe3'
        provider='e337c69a-8c44-4e1e-b0e0-d00ccedc4a50'
        account='c3dd5a62-da4c-45a4-b7fe-2e3743805fcd'
        old='201f7092-93eb-45c8-b012-f9b29fa5f357'
        new='7ebbfa98-40cc-477c-8875-028fa425c3b4'
        stream,key=owner+'.9',provider+'.7'
        root=extension_image.read(self.base).manifest.root_id
        work=self.folder
        for action in ('replace','rename','clear','dangling'):
            with self.subTest(action=action):
                self.folder=work/action
                self.folder.mkdir()
                self.working=self.folder/'working'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
                provider_xml=self.working/values
                account_xml=self.working/resource
                previous=account_xml.read_bytes()
                if action=='replace':
                    provider_xml.write_bytes(provider_xml.read_bytes().replace(old.encode(),new.encode()))
                elif action=='rename':
                    provider_xml.write_bytes(provider_xml.read_bytes().replace(b'<Name>First',b'<Name>Renamed'))
                    account_xml.write_bytes(previous.replace(b'CharacteristicTypes.First',b'CharacteristicTypes.Renamed'))
                else:
                    provider_xml.unlink()
                    if action=='dangling':
                        with self.assertRaisesRegex(ValueError,'Predefined account retains a deleted subkonto name'):
                            extension_preparation.prepare(self.request())
                        self.assertFalse(self.output.exists())
                        continue
                    shutil.copyfile(fixtures/'cfe_zero_subkonto_851'/'reference.xml',account_xml)
                owners={provider:'ChartOfCharacteristicType'}
                if action!='rename':
                    owners[owner]='ChartOfAccounts'
                result,plan=self.prepare_and_plan(owners,self.extension_names(),
                    incoming={owner:{provider:0}} if action!='rename' else None)
                expected=dict(added=[],changed=[stream,key],removed=[])
                if action=='clear':
                    expected.update(changed=[stream],removed=[key])
                if action=='rename':
                    expected['changed']=[key]
                self.assertEqual(result['plan']['native_records'],expected)
                self.assertCountEqual(plan['plan']['capture_ids'],owners)
                payload=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                if action=='rename':
                    (_,_,_,streams),=iter_native(payload,{provider},partial_externals=True)
                    self.assertEqual(read(native.inflate(streams[key]),'ChartOfCharacteristicTypes'),{'Renamed':old})
                    continue
                rows={oid:(fields,owned) for oid,fields,_,owned in iter_native(payload,{owner,provider},partial_externals=True)}
                self.assertEqual(native.metadata_relations(rows[owner][0][0][14]),{root:1,provider:0})
                streams={oid:owned for oid,(_,owned) in rows.items()}
                replacement=new if action=='replace' else old
                subkonto=account_dimension_values(native.inflate(streams[owner][stream]))[native.ZERO,account,'First']
                self.assertEqual(subkonto,() if action=='clear' else ((replacement,True),))
                if action=='clear':
                    self.assertNotIn(key,streams[provider])
                else:
                    self.assertEqual(read(native.inflate(streams[provider][key]),'ChartOfCharacteristicTypes'),
                                     {'First':replacement})

    def test_projects_stable_subkonto_name_in_account_stream(self):
        from native_predefined_reader import account_dimension_values,read

        self.base=Path(__file__).with_name('fixtures')/'cfe_account_predefined_851'/'with-items.cfe'
        resource='ChartsOfAccounts/CRSAPI_PredefinedChartOfAccounts/Ext/Predefined.xml'
        values='ChartsOfCharacteristicTypes/CRSAPI_PredefinedChartOfCharacteristicTypes/Ext/Predefined.xml'
        owner='8276477d-3856-4c77-8ae0-3b6ab75fabe3'
        provider='e337c69a-8c44-4e1e-b0e0-d00ccedc4a50'
        account='c3dd5a62-da4c-45a4-b7fe-2e3743805fcd'
        subkonto='201f7092-93eb-45c8-b012-f9b29fa5f357'
        account_key,provider_key=owner+'.9',provider+'.7'
        work=self.folder
        image=extension_image.read(self.base)
        for edit in (False,True):
            with self.subTest(edit=edit):
                self.folder=work/str(edit)
                self.folder.mkdir()
                self.output=self.folder/'result.cfe'
                self.working=self.folder/'working'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    files,_=extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
                raw=files[values]
                self.assertIn(b'<Name>First',raw)
                (self.working/values).write_bytes(raw.replace(b'<Name>First',b'<Name>Renamed'))
                consumer=files[resource]
                if edit:
                    literal=b'ChartOfCharacteristicTypes.CRSAPI_PredefinedChartOfCharacteristicTypes.First'
                    edited=re.sub(rb'>First</((?:\w+:)?Description)>',b'>'+literal+rb'</\1>',consumer,count=1)
                    self.assertNotEqual(edited,consumer)
                    consumer=edited
                    (self.working/resource).write_bytes(consumer)
                owners={provider:'ChartOfCharacteristicType'}
                if edit:
                    owners[owner]='ChartOfAccounts'
                result,plan=self.prepare_and_plan(owners,self.extension_names(),incoming={owner:{provider:0}} if edit else None)
                changed=[account_key,provider_key] if edit else [provider_key]
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=changed,removed=[]))
                self.assertCountEqual(plan['plan']['capture_ids'],owners)
                self.assertEqual((self.working/resource).read_bytes(),consumer)
                extension_preparation.prepare(self.request())
                after=extension_image.read(self.output)
                with extension_image.open_records(self.output,after) as records:
                    self.assertEqual(read(records[provider_key],'ChartOfCharacteristicTypes'),{'Renamed':subkonto})
                    self.assertEqual(account_dimension_values(records[account_key])[native.ZERO,account,'First'],
                                     ((subkonto,True),))
                    if edit:
                        self.assertIn(literal,records[account_key])
                if not edit:
                    self.assertEqual(after.manifest.entries[account_key],image.manifest.entries[account_key])

    def test_unused_cfe_predefined_subkonto_value_keeps_the_account_stream(self):
        fixtures=Path(__file__).with_name('fixtures')
        self.base=fixtures/'cfe_account_predefined_851'/'with-items.cfe'
        values='ChartsOfCharacteristicTypes/CRSAPI_PredefinedChartOfCharacteristicTypes/Ext/Predefined.xml'
        provider='e337c69a-8c44-4e1e-b0e0-d00ccedc4a50'
        account='8276477d-3856-4c77-8ae0-3b6ab75fabe3'
        unused=b'c1838c27-f7b8-48f6-999f-029d41813dee'
        original_work=self.folder
        self.working=self.folder/'with-unused-value'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
        path=self.working/values
        raw=path.read_bytes()
        item=raw[raw.index(b'<Item id='):raw.index(b'</Item>')+len(b'</Item>')]
        new_item=item.replace(b'201f7092-93eb-45c8-b012-f9b29fa5f357',unused)
        new_item=new_item.replace(b'First',b'Unused').replace(b'<Code>1',b'<Code>2')
        path.write_bytes(raw.replace(item,item+b'\r\n\t'+new_item))
        seed=self.folder/'seed.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed
        self.folder=original_work/'replace-unused'
        self.folder.mkdir()
        self.working=self.folder/'working'
        options['base_cf']=str(seed)
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,seed,self.platform,self.working)
        path=self.working/values
        path.write_bytes(path.read_bytes().replace(unused,b'9809d67d-44d0-4cc7-844e-b30ff094ec3c'))
        result,plan=self.prepare_and_plan({provider:'ChartOfCharacteristicType'},self.extension_names(),
                                          incoming={account:{provider:0}})
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[provider+'.7'],removed=[]))
        self.assertEqual(plan['plan']['capture_ids'],[provider])

    def test_prepares_own_calculation_predefined_lifecycle(self):
        import configuration_export
        import ibcmd_backend
        from external_data import VersionIndex,iter_native
        from native_predefined_reader import calculation_items
        from native_storage_file import FileStorage

        fixtures=Path(__file__).with_name('fixtures')/'cfe_calculation_predefined_851'
        work=self.folder
        kind='ChartOfCalculationTypes'
        resource='ChartsOfCalculationTypes/CRSAPI_PredefinedChartOfCalculationTypes/Ext/Predefined.xml'
        for action,source,donor,xml in (
                ('added','base.cfe','with-items.cfe','ChartsOfCalculationTypes.xml'),
                ('changed','with-items.cfe','edited-items.cfe','edited-calculation.xml'),
                ('removed','edited-items.cfe',None,None)):
            with self.subTest(action=action):
                self.folder=work/action
                self.folder.mkdir()
                self.base=fixtures/source
                self.working=self.folder/'working'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    files,report=extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
                    if action!='added':
                        previous=fixtures/('ChartsOfCalculationTypes.xml' if action=='changed' else 'edited-calculation.xml')
                        self.assertTrue(configuration_export.file_equal(resource,{resource:previous.read_bytes()},files))
                        self.assertIn(resource,report['recovered_calculation_predefined'].values())
                path=self.working/resource
                owner=ET.parse(path.parents[1].with_suffix('.xml')).getroot()[0].get('uuid')
                stream=owner+'.2'
                if xml:
                    path.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copyfile(fixtures/xml,path)
                else:
                    path.unlink()
                result,planned=self.prepare_and_plan({owner:kind},self.extension_names())
                expected=dict(added=[],changed=[],removed=[])
                expected[action]=[stream]
                self.assertEqual(result['plan']['native_records'],expected)
                self.assertEqual(result['plan']['verified_predefined_streams'],[stream])
                self.assertEqual(planned['plan']['capture_ids'],[owner])
                snapshot=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,_,_,streams),=iter_native(snapshot,{owner},partial_externals=True)
                if donor is None:
                    self.assertNotIn(stream,streams)
                    continue
                witness=fixtures/donor
                def values(raw):
                    return [(identity,name,{section:refs for section,(_,refs) in tables.items()})
                            for identity,name,tables in calculation_items(raw,owner)]

                with extension_image.open_records(witness,extension_image.read(witness)) as native_witness:
                    self.assertEqual(values(native.inflate(streams[stream])),values(native_witness[stream]))

    def test_prepares_calculation_links_or_base_plan_order(self):
        import calculation_base_plans
        import configuration_export
        import ibcmd_backend
        import xml_namespaces
        from external_data import VersionIndex,iter_native
        from native_predefined_reader import calculation_items
        from native_storage_file import FileStorage

        fixtures=Path(__file__).with_name('fixtures')/'cfe_calculation_cross_links_851'
        work=self.folder
        kind='ChartOfCalculationTypes'
        declaration='ChartsOfCalculationTypes/CRSAPI_PredefinedChartOfCalculationTypes.xml'
        resource=declaration.removesuffix('.xml')+'/Ext/Predefined.xml'
        owner='483dbd62-8df7-4901-bf21-1e375f70a2eb'
        provider='3ef3fe75-f459-51ef-8c71-973ec11c17f3'
        stream=owner+'.2'
        for edit_links in (True,False):
            with self.subTest(edit_links=edit_links):
                self.folder=work/str(edit_links)
                self.folder.mkdir()
                self.base=fixtures/('base.cfe' if edit_links else 'target.cfe')
                self.working=self.folder/'working'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    files,report=extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
                self.assertEqual(report['recovered_calculation_declarations'],{owner:declaration})
                self.assertTrue(configuration_export.file_equal(declaration,
                    {declaration:(fixtures/Path(declaration).name).read_bytes()},files))
                if edit_links:
                    shutil.copyfile(fixtures/'reference.xml',self.working/resource)
                else:
                    self.assertTrue(configuration_export.file_equal(resource,{resource:(fixtures/'reference.xml').read_bytes()},files))
                    raw=files[declaration].decode('utf-8-sig')
                    doc,scopes=xml_namespaces.parse(raw)
                    field=doc[0].find(calculation_base_plans.FIELD)
                    field[:]=reversed(list(field))
                    (self.working/declaration).write_bytes(xml_namespaces.render(doc,raw,scopes).encode('utf-8'))
                result,planned=self.prepare_and_plan({owner:kind},self.extension_names(),incoming={owner:{provider:0}})
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[stream if edit_links else owner],removed=[]))
                self.assertEqual(planned['plan']['capture_ids'],[owner])
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,_,body,streams),=iter_native(storage,{owner},partial_externals=True)
                raw=native.inflate(body)
                _,plans=calculation_base_plans.native_list(raw,owner,self.platform)
                if edit_links:
                    with extension_image.open_records(self.base,extension_image.read(self.base)) as original:
                        self.assertEqual(raw,original[owner])
                    self.assertEqual(plans.plans,(owner,provider))
                    rows=calculation_items(native.inflate(streams[stream]),owner)
                    second,=(tables for _,name,tables in rows if name=='Second')
                    self.assertEqual(second['Base'][1],((provider,'6188ddac-aa06-5669-9628-8764acfb8796'),))
                    self.assertEqual(second['Leading'][1],second['Base'][1])
                    self.assertEqual(second['Displaced'][1],((owner,'8db626f3-4c38-445b-959b-5bb49e02d7d9'),))
                else:
                    self.assertEqual(plans.plans,(provider,owner))
                    self.assertNotIn(stream,streams)

    def test_reconciles_calculation_predefined_dependencies_in_cfe(self):
        import ibcmd_backend

        fixtures=Path(__file__).with_name('fixtures')/'cfe_calculation_cross_links_851'
        work=self.folder
        owner='483dbd62-8df7-4901-bf21-1e375f70a2eb'
        provider='3ef3fe75-f459-51ef-8c71-973ec11c17f3'
        stream=owner+'.2'
        empty=work/'empty.cfe'
        base=fixtures/'self-only.cfe'
        image=extension_image.read(base)
        extension_image.restore_packed(base,image,base,image,set(),empty,omitted={stream})
        cases=(('self-only','cross-leading',False,True,'changed',[stream]),
               ('cross-leading','self-only',True,False,'changed',[stream]),
               ('target','base',True,True,'changed',[stream]),
               ('self-only','target',False,True,'changed',[owner,stream]),
               ('target','self-only',True,False,'changed',[owner,stream]),
               ('empty','cross-leading',False,True,'added',[stream]),
               ('cross-leading','empty',True,False,'removed',[stream]))
        for source,target,had_provider,has_provider,operation,records in cases:
            with self.subTest(source=source,target=target):
                self.folder=work/f'{source}-to-{target}'
                self.folder.mkdir()
                self.base=empty if source=='empty' else fixtures/(source+'.cfe')
                self.working=self.folder/'working'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    donor=empty if target=='empty' else fixtures/(target+'.cfe')
                    extension_preparation.reverse_export(compiler,donor,self.platform,self.working)
                root=extension_image.read(self.base).manifest.root_id
                expected={root:1}
                if has_provider:
                    expected[provider]=0
                result,planned=self.prepare_and_plan({owner:'ChartOfCalculationTypes'},self.extension_names(),
                    incoming={owner:{provider:0}} if had_provider else None,relations={owner:expected})
                delta=dict(added=[],changed=[],removed=[])
                delta[operation]=records
                self.assertEqual(result['plan']['native_records'],delta)
                self.assertEqual(planned['plan']['capture_ids'],[owner])

    def test_rebinds_extension_calculation_items_from_provider_xml(self):
        import ibcmd_backend
        from external_data import VersionIndex,iter_native
        from native_predefined_reader import calculation_items
        from native_storage_file import FileStorage

        fixtures=Path(__file__).with_name('fixtures')/'cfe_calculation_cross_links_851'
        work=self.folder
        kind='ChartOfCalculationTypes'
        owner='483dbd62-8df7-4901-bf21-1e375f70a2eb'
        provider='3ef3fe75-f459-51ef-8c71-973ec11c17f3'
        old='6188ddac-aa06-5669-9628-8764acfb8796'
        replacement='cc2d4542-7f0d-4c96-98ac-fdf7fb127fb7'
        provider_path='ChartsOfCalculationTypes/CRSPredefinedProvider/Ext/Predefined.xml'
        consumer_path='ChartsOfCalculationTypes/CRSAPI_PredefinedChartOfCalculationTypes/Ext/Predefined.xml'
        consumer_key,provider_key=owner+'.2',provider+'.2'
        for action in ('replace','unused','retired'):
            with self.subTest(action=action):
                self.folder=work/action
                self.folder.mkdir()
                self.output=self.folder/'result.cfe'
                self.base=fixtures/('self-only.cfe' if action=='unused' else 'target.cfe')
                self.working=self.folder/'working'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    files,_=extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
                path=self.working/provider_path
                if action=='retired':
                    path.unlink()
                    with self.assertRaisesRegex(ValueError,'Predefined calculation resource retains a deleted item'):
                        extension_preparation.prepare(self.request())
                    self.assertFalse(self.output.exists())
                    continue
                self.assertIn(old.encode(),files[provider_path])
                path.write_bytes(files[provider_path].replace(old.encode(),replacement.encode()))
                owners={provider:kind,owner:kind} if action=='replace' else {provider:kind}
                incoming={owner:{provider:0}} if action=='replace' else None
                result,plan=self.prepare_and_plan(owners,self.extension_names(),incoming=incoming)
                changed=[provider_key,consumer_key] if action=='replace' else [provider_key]
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=changed,removed=[]))
                self.assertCountEqual(plan['plan']['capture_ids'],owners)
                self.assertEqual((self.working/consumer_path).read_bytes(),files[consumer_path])
                payload=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                with extension_image.open_records(self.base,extension_image.read(self.base)) as original:
                    for oid,_,body,streams in iter_native(payload,set(owners),partial_externals=True):
                        self.assertEqual(native.inflate(body),original[oid])
                        stream=oid+'.2'
                        self.assertEqual(set(streams),{stream})
                        rows=calculation_items(native.inflate(streams[stream]),oid)
                        if oid==provider:
                            self.assertEqual({name:identity for identity,name,_ in rows}['First'],replacement)
                        else:
                            second,=(tables for _,name,tables in rows if name=='Second')
                            self.assertEqual(second['Base'][1],((provider,replacement),))
                            self.assertEqual(second['Leading'][1],second['Base'][1])
                            self.assertEqual(second['Displaced'][1],((owner,'8db626f3-4c38-445b-959b-5bb49e02d7d9'),))

    def test_projects_stable_calculation_item_names_across_plans(self):
        from native_predefined_reader import calculation_items

        self.base=Path(__file__).with_name('fixtures')/'cfe_calculation_cross_links_851'/'target.cfe'
        kind='ChartOfCalculationTypes'
        owner='483dbd62-8df7-4901-bf21-1e375f70a2eb'
        provider='3ef3fe75-f459-51ef-8c71-973ec11c17f3'
        item='6188ddac-aa06-5669-9628-8764acfb8796'
        provider_path='ChartsOfCalculationTypes/CRSPredefinedProvider/Ext/Predefined.xml'
        consumer_path='ChartsOfCalculationTypes/CRSAPI_PredefinedChartOfCalculationTypes/Ext/Predefined.xml'
        consumer_key,provider_key=owner+'.2',provider+'.2'
        work=self.folder
        image=extension_image.read(self.base)
        for edit in (False,True):
            with self.subTest(edit=edit):
                self.folder=work/str(edit)
                self.folder.mkdir()
                self.output=self.folder/'result.cfe'
                self.working=self.folder/'working'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    files,_=extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
                (self.working/provider_path).write_bytes(files[provider_path].replace(b'<Name>First',b'<Name>Renamed'))
                consumer=files[consumer_path]
                if edit:
                    edited=re.sub(rb'>Second</((?:\w+:)?Description)>',rb'>Edited</\1>',consumer,count=1)
                    self.assertNotEqual(edited,consumer)
                    consumer=re.sub(rb'>First</((?:\w+:)?Name)>',rb'>RenamedLocal</\1>',edited,count=1)
                    self.assertNotEqual(consumer,edited)
                    (self.working/consumer_path).write_bytes(consumer)
                owners={provider:kind,owner:kind} if edit else {provider:kind}
                result,plan=self.prepare_and_plan(owners,self.extension_names(),
                                                  incoming={owner:{provider:0}} if edit else None)
                changed=[provider_key,consumer_key] if edit else [provider_key]
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=changed,removed=[]))
                self.assertCountEqual(plan['plan']['capture_ids'],owners)
                self.assertEqual((self.working/consumer_path).read_bytes(),consumer)
                extension_preparation.prepare(self.request())
                after=extension_image.read(self.output)
                with extension_image.open_records(self.output,after) as records:
                    second,=(tables for _,name,tables in calculation_items(records[consumer_key],owner)
                             if name=='Second')
                    self.assertEqual(second['Base'][1],((provider,item),))
                    self.assertEqual(second['Leading'][1],second['Base'][1])
                    self.assertEqual(second['Displaced'][1],((owner,'8db626f3-4c38-445b-959b-5bb49e02d7d9'),))
                if not edit:
                    self.assertEqual(after.manifest.entries[consumer_key],image.manifest.entries[consumer_key])

    def test_prepares_extension_module_with_retained_or_edited_calculation_predefined(self):
        import ibcmd_backend

        fixtures=Path(__file__).with_name('fixtures')/'cfe_calculation_predefined_851'
        self.base=fixtures/'with-items.cfe'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
        for edit_calculations in (False,True):
            with self.subTest(edit_calculations=edit_calculations):
                self.working=self.folder/str(edit_calculations)
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    _,report=extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
                (stream,resource),=report['recovered_calculation_predefined'].items()
                module,=self.working.glob('CommonModules/*/Ext/Module.bsl')
                path=module.relative_to(self.working).as_posix()
                module_key,=(row['logical_key'] for row in report['export']['storage']['entries'] if path in row['outputs'])
                module.write_bytes(module.read_bytes()+b'\r\n// CRS local fixture\r\n')
                if edit_calculations:
                    shutil.copyfile(fixtures/'edited-calculation.xml',self.working/resource)
                out=self.folder/f'module-edit-{edit_calculations}.cfe'
                result=extension_preparation.prepare(dict(self.request(),output_cfe=str(out)))
                expected={module_key,stream} if edit_calculations else {module_key}
                self.assertEqual(result['native_records'],dict(added=[],changed=sorted(expected),removed=[]))
                if not edit_calculations:
                    self.assertEqual(extension_image.read(out).records[stream],extension_image.read(self.base).records[stream])

    def test_creates_extension_characteristic_chart_with_predefined_xml(self):
        self.verify_extension_chart_creation_with_predefined_xml('ChartOfCharacteristicTypes',
            'cfe_catalog_predefined_851/base.cfe','cfe_characteristic_predefined_851/edited-items.cfe')

    def test_creates_extension_account_chart_with_predefined_xml(self):
        self.verify_extension_chart_creation_with_predefined_xml('ChartOfAccounts',
            'cfe_characteristic_predefined_851/with-items.cfe','cfe_account_predefined_851/edited-items.cfe')

    def test_creates_extension_calculation_chart_with_predefined_xml(self):
        self.verify_extension_chart_creation_with_predefined_xml('ChartOfCalculationTypes',
            'cfe_account_predefined_851/with-items.cfe','cfe_calculation_predefined_851/with-items.cfe')

    def verify_extension_chart_creation_with_predefined_xml(self, kind, base, donor):
        import configuration_export
        import ibcmd_backend
        from native_predefined_reader import FAMILIES

        fixtures=Path(__file__).with_name('fixtures')
        self.base=fixtures/base
        self.working=self.folder/'with-new-chart'
        native_target=fixtures/donor
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(native_target))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,native_target,self.platform,self.working)
        declaration,=(self.working/configuration_export.folder(kind)).glob('*.xml')
        chart=ET.parse(declaration).getroot()[0].get('uuid')
        stream=chart+FAMILIES[kind][1]
        root=extension_image.read(self.base).manifest.root_id
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created={chart})
        self.assertEqual(result['plan']['new_ids'],[chart])
        self.assertEqual(result['plan']['native_records'],dict(added=[chart,stream],changed=[root],removed=[]))
        self.assertEqual(result['plan']['verified_predefined_streams'],[stream])
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def verify_own_catalog_predefined_changes(self, *, use_donor):
        self.verify_own_predefined_changes('Catalog','Catalog','cfe_catalog_predefined_851',
            'Catalogs/CRSExtensionCatalog.xml',
            {'First':'75cc49c3-da10-44ec-a767-16e862c93009','Second':'1309597e-e93e-478d-9219-283b155c0c7b'},
            use_donor=use_donor)

    def verify_own_predefined_changes(self, kind, runtime_kind, fixture, declaration, values, *, use_donor=False):
        import commit_artifacts
        from external_data import VersionIndex,iter_native
        from native_predefined_reader import FAMILIES,account_dimension_cells,read as predefined_values
        from native_storage_file import FileStorage
        import object_resources

        fixture=Path(__file__).with_name('fixtures')/fixture
        work=self.folder
        declaration=Path(declaration)
        resource=declaration.with_suffix('')/'Ext/Predefined.xml'
        stages=(('added','base.cfe','with-items.cfe'),('changed','with-items.cfe','edited-items.cfe'),
                ('removed','edited-items.cfe','base.cfe'))
        for action,source,target in stages:
            with self.subTest(action=action):
                self.folder=work/action
                self.folder.mkdir()
                self.working=self.folder/'working'
                self.base=fixture/source
                donor=fixture/target
                subprocess.run([EXE,'cf','export',str(donor),str(self.working),'--platform',self.platform,'--index'],
                               check=True,capture_output=True)
                oid=ET.parse(self.working/declaration).getroot()[0].get('uuid')
                stream=oid+FAMILIES[kind][1]
                result,planned=self.prepare_and_plan({oid:runtime_kind},self.extension_names(),resource_cf=donor if use_donor else None)
                expected=dict(added=[],changed=[],removed=[])
                expected[action]=[stream]
                self.assertEqual(result['plan']['native_records'],expected)
                self.assertEqual(result['plan']['verified_predefined_streams'],[stream])
                self.assertEqual(result['plan']['record_outputs'][stream],[resource.as_posix()])
                self.assertEqual(planned['plan']['capture_ids'],[oid])
                packet=commit_artifacts.artifact(self.folder/'prepared')['packet']
                self.assertEqual({row['name'] for row in packet['externals'] if row['action']==1},
                                 {stream} if action!='removed' else set())
                payload=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,_,_,streams),=iter_native(payload,{oid},partial_externals=True)
                self.assertEqual(streams.keys(),{stream} if action!='removed' else set())
                if stream in streams:
                    raw=native.inflate(streams[stream])
                    self.assertEqual(predefined_values(raw,kind),values)
                    with extension_image.open_records(donor,extension_image.read(donor)) as witness:
                        if kind=='ChartOfAccounts':
                            expected=[(parent,oid,name,native.render(cell))
                                      for parent,oid,name,cell in account_dimension_cells(witness[stream]) if oid!=native.ZERO]
                            observed=[(parent,oid,name,native.render(cell))
                                      for parent,oid,name,cell in account_dimension_cells(raw) if oid!=native.ZERO]
                            self.assertEqual(observed,expected)
                        else:
                            self.assertTrue(object_resources.source_values_equal(dict(path=resource.as_posix(),codec='Predefined'),
                                                                                witness[stream],raw))

    def test_prepares_predefined_xml_with_a_dependent_cfe_form(self):
        from external_data import VersionIndex,iter_native
        from metadata_references import form_value_pairs
        from native_storage_file import FileStorage

        fixture=Path(__file__).with_name('fixtures')/'cfe_catalog_predefined_851'
        self.base=fixture/'base.cfe'
        self.working=self.folder/'form-choice-input'
        subprocess.run([EXE,'cf','export',str(self.base),str(self.working),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)
        key,layout_path=next(iter(self.form.items()))
        layout=self.working/layout_path
        choice=json.loads((fixture.parent/'predefined_form_choice.json').read_text(encoding='utf-8'))['form_xml']
        desired=choice.replace('CycleB','CRSExtensionCatalog')
        source=desired.replace('Catalog.CRSExtensionCatalog.First','Catalog.CRSExtensionCatalog.EmptyRef')
        layout.write_bytes('\r\n'.join(source.splitlines()).encode('utf-8-sig'))
        baseline=self.folder/'before-choice.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(baseline)))
        self.base=baseline

        donor_xml=self.folder/'donor-xml'
        subprocess.run([EXE,'cf','export',str(fixture/'with-items.cfe'),str(donor_xml),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)
        catalog=Path('Catalogs/CRSExtensionCatalog.xml')
        predefined=catalog.with_suffix('')/'Ext/Predefined.xml'
        shutil.copyfile(donor_xml/predefined,self.working/predefined)
        layout.write_bytes('\r\n'.join(desired.splitlines()).encode('utf-8-sig'))
        declaration=ET.parse(self.working/catalog).getroot()[0]
        owner=declaration.get('uuid')
        ref_type=declaration.findtext('.//{*}GeneratedType[@category="Ref"]/{*}TypeId')
        form=key.partition('.')[0]
        root=extension_image.read(self.base).manifest.root_id
        result,planned=self.prepare_and_plan({owner:'Catalog',form:'CommonForm'},self.extension_names(),
            incoming={form:{owner:1}},relations={form:{root:1,owner:1}})
        self.assertEqual(result['plan']['native_records'],dict(added=[owner+'.1c'],removed=[],changed=[key]))
        self.assertCountEqual(planned['plan']['capture_ids'],[owner,form])
        storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,_,streams),=iter_native(storage,{form},partial_externals=True)
        self.assertIn((ref_type,'75cc49c3-da10-44ec-a767-16e862c93009'),form_value_pairs(native.inflate(streams[key])))

    def test_creates_extension_catalog_with_predefined_xml(self):
        root,branches=self.add_catalog_and_document(form_kinds=())
        catalog,_,declaration=branches['Catalog']
        donor=Path(__file__).with_name('fixtures')/'cfe_catalog_predefined_851/with-items.cfe'
        source=self.folder/'catalog-predefined-xml'
        subprocess.run([EXE,'cf','export',str(donor),str(source),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)
        predefined=declaration.with_suffix('')/'Ext/Predefined.xml'
        relative=predefined.relative_to(self.working)
        shutil.copyfile(source/relative,predefined)
        created={oid for oid,_,_ in branches.values()}
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created=created)
        self.assertCountEqual(result['plan']['new_ids'],created)
        self.assertIn(catalog+'.1c',result['plan']['native_records']['added'])
        self.assertEqual(result['plan']['record_outputs'][catalog+'.1c'],[relative.as_posix()])
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def cfe_with_predefined_form_choice(self):
        fixture=Path(__file__).with_name('fixtures')/'cfe_catalog_predefined_851'
        self.base=fixture/'with-items.cfe'
        self.working=self.folder/'form-choice-input'
        subprocess.run([EXE,'cf','export',str(self.base),str(self.working),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)
        layout=self.working/next(iter(self.form.values()))
        choice=json.loads((fixture.parent/'predefined_form_choice.json').read_text(encoding='utf-8'))['form_xml']
        layout.write_bytes('\r\n'.join(choice.replace('CycleB','CRSExtensionCatalog').splitlines()).encode('utf-8-sig'))
        extension_preparation.prepare(self.request())
        return self.output

    def test_rebinds_predefined_values_in_unchanged_cfe_form(self):
        from external_data import VersionIndex,iter_native
        from metadata_references import form_value_pairs,verify_native_substitutions
        from native_storage_file import FileStorage

        source=self.cfe_with_predefined_form_choice()
        work,source_xml=self.folder,self.working
        catalog='Catalogs/CRSExtensionCatalog.xml'
        predefined='Catalogs/CRSExtensionCatalog/Ext/Predefined.xml'
        declaration=ET.parse(source_xml/catalog).getroot()[0]
        provider=declaration.get('uuid')
        ref_type=declaration.findtext('.//{*}GeneratedType[@category="Ref"]/{*}TypeId')
        form_stream,layout=next(iter(self.form.items()))
        form=form_stream.partition('.')[0]
        module_stream,module=next(iter(self.module.items()))
        module_owner=module_stream.partition('.')[0]
        embedded=layout.removesuffix('.xml')+'/Module.bsl'
        before=extension_image.read(source)
        old='75cc49c3-da10-44ec-a767-16e862c93009'
        new='cc2d4542-7f0d-4c96-98ac-fdf7fb127fb7'
        self.assertTrue((source_xml/embedded).read_bytes())
        with extension_image.open_records(source,before) as original:
            for mixed in (False,True):
                with self.subTest(mixed=mixed):
                    self.folder=work/f'rebind-{mixed}'
                    self.folder.mkdir()
                    self.base=source
                    self.working=self.folder/'working'
                    shutil.copytree(source_xml,self.working)
                    path=self.working/predefined
                    raw=path.read_bytes()
                    self.assertIn(old.encode(),raw)
                    path.write_bytes(raw.replace(old.encode(),new.encode()))
                    owners={provider:'Catalog',form:'CommonForm'}
                    expected={provider+'.1c',form_stream}
                    if mixed:
                        target=self.working/module
                        target.write_bytes(target.read_bytes()+b'\r\n// CRS named value probe\r\n')
                        owners[module_owner]='CommonModule'
                        expected.add(module_stream)
                    result,plan=self.prepare_and_plan(owners,self.extension_names(),incoming={form:{provider:1}})
                    self.assertEqual(result['plan']['native_records'],dict(added=[],changed=sorted(expected),removed=[]))
                    self.assertCountEqual(result['plan']['rebound_form_records'],(form_stream,))
                    self.assertCountEqual(plan['plan']['capture_ids'],owners)
                    payload=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                    (_,_,body,streams),=iter_native(payload,{form},partial_externals=True)
                    updated=native.inflate(streams[form_stream])
                    self.assertEqual(native.inflate(body),original[form])
                    self.assertEqual(set(streams),{form_stream})
                    self.assertIn((ref_type,new),form_value_pairs(updated))
                    self.assertNotIn((ref_type,old),form_value_pairs(updated))
                    verify_native_substitutions(original[form_stream],updated,{(ref_type,old):new},form=True)

    def test_stable_predefined_name_keeps_pair_in_cfe_form(self):
        from external_data import VersionIndex,iter_native
        from metadata_references import form_value_pairs
        from native_storage_file import FileStorage
        from test_stable_reference_type_rename import set_form_title

        work=self.folder
        self.base=self.cfe_with_predefined_form_choice()
        names=self.extension_names()
        catalog=self.working/'Catalogs/CRSExtensionCatalog.xml'
        provider=ET.parse(catalog).getroot()[0].get('uuid')
        resource=catalog.with_suffix('')/'Ext/Predefined.xml'
        raw=resource.read_bytes()
        self.assertIn(b'<Name>First</Name>',raw)
        resource.write_bytes(raw.replace(b'<Name>First</Name>',b'<Name>RenamedFirst</Name>',1))
        key,name=next(iter(self.form.items()))
        form=key.partition('.')[0]
        layout=self.working/name
        image=extension_image.read(self.base)
        with extension_image.open_records(self.base,image) as records:
            original=records[key]
        for edit in (False,True):
            with self.subTest(edit=edit):
                self.folder=work/f'rename-predefined-{edit}'
                self.folder.mkdir()
                owners={provider:'Catalog'}
                changed={provider+'.1c'}
                if edit:
                    owners[form]='CommonForm'
                    changed.add(key)
                    submitted=set_form_title(layout)
                else:
                    submitted=layout.read_bytes()
                result,plan=self.prepare_and_plan(owners,names,incoming={form:{provider:1}})
                self.assertEqual(set(result['plan']['projected_value_name_files']),{name})
                self.assertCountEqual(result['plan']['native_records']['changed'],changed)
                self.assertCountEqual(plan['plan']['capture_ids'],owners)
                self.assertEqual(layout.read_bytes(),submitted)
                if edit:
                    payload=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                    (_,_,_,streams),=iter_native(payload,{form})
                    self.assertEqual(set(form_value_pairs(native.inflate(streams[key]))),set(form_value_pairs(original)))

    def test_refuses_retired_predefined_value_in_retained_cfe_form(self):
        import extension_repository_base
        import extension_resource_relations
        from test_extension_repository_base import archive_for_cfe

        source=self.cfe_with_predefined_form_choice()
        source_image=extension_image.read(source)
        catalog=Path('Catalogs/CRSExtensionCatalog.xml')
        oid=ET.parse(self.working/catalog).getroot()[0].get('uuid')
        form=next(iter(self.form)).partition('.')[0]
        archive=self.folder/'source-version.bin'
        archive_for_cfe(source,archive,kinds={oid:'Catalog',form:'CommonForm'},names=self.extension_names())
        binding=extension_repository_base.bind(source_image,archive)
        target=self.folder/'dangling-choice.cfe'
        stream=oid+'.1c'
        target_image=extension_image.restore_packed(source,source_image,source,source_image,set(),target,omitted={stream})
        target_xml=self.folder/'without-items'
        shutil.copytree(self.working,target_xml)
        (target_xml/catalog.with_suffix('')/'Ext/Predefined.xml').unlink()
        before,after=map(extension_preparation.extension_files,(self.working,target_xml))
        with self.assertRaisesRegex(ValueError,'Final native content references retired predefined values: '+form):
            extension_resource_relations.verify_predefined_changes(binding,source,target,target_image,before,after,{stream})

    def test_rebinds_predefined_addressing_in_an_unchanged_cfe_flowchart(self):
        from external_data import VersionIndex,iter_native
        from metadata_references import resource_value_pairs,verify_native_substitutions
        from native_storage_file import FileStorage
        from repository_metadata import stream_versions
        import xml_namespaces

        self.base=Path(__file__).with_name('fixtures')/'cfe_predefined_flowchart_851.cfe'
        self.working=self.folder/'flowchart-values'
        subprocess.run([EXE,'cf','export',str(self.base),str(self.working),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)
        provider_path=self.working/'Catalogs/CRSExtensionCatalog.xml'
        provider=ET.parse(provider_path).getroot()[0].get('uuid')
        process_path=self.working/'BusinessProcesses/CRSFormOwnerBusinessProcess.xml'
        process=ET.parse(process_path).getroot()[0].get('uuid')
        key=process+'.7'
        flowchart=process_path.with_suffix('')/'Ext/Flowchart.xml'
        original_xml=flowchart.read_bytes()
        predefined=provider_path.with_suffix('')/'Ext/Predefined.xml'
        source=predefined.read_bytes()
        old='75cc49c3-da10-44ec-a767-16e862c93009'
        new=str(uuid.uuid4())
        self.assertEqual(source.count(old.encode()),1)
        predefined.write_bytes(source.replace(old.encode(),new.encode()))

        owners={provider:'Catalog',process:'BusinessProcess'}
        result,planned=self.prepare_and_plan(owners,self.extension_names(),incoming={process:{provider:0}})
        self.assertEqual(result['plan']['rebound_flowchart_records'],[key])
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=sorted((provider+'.1c',key)),removed=[]))
        self.assertCountEqual(planned['plan']['capture_ids'],owners)
        self.assertEqual(flowchart.read_bytes(),original_xml)
        storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,docs,body,streams),=iter_native(storage,{process},partial_externals=True)
        self.assertEqual(set(streams),{key})
        packed=streams[key]
        self.assertEqual(stream_versions(docs[0])[key],hashlib.sha1(packed).hexdigest())
        updated=native.inflate(packed)
        (type_id,value),=resource_value_pairs('Flowchart',updated)
        self.assertEqual(value,new)
        before=extension_image.read(self.base)
        with extension_image.open_records(self.base,before) as original:
            self.assertEqual(native.inflate(body),original[process])
            verify_native_substitutions(original[key],updated,{(type_id,old):new})

        text=source.decode('utf-8-sig')
        tree,scopes=xml_namespaces.parse(text)
        tree.remove(next(item for item in tree if item.get('id')==old))
        predefined.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8-sig')
        rejected=self.folder/'dangling-flowchart.cfe'
        with self.assertRaisesRegex(ValueError,'references retired predefined values: .*Flowchart.xml'):
            extension_preparation.prepare(dict(self.request(),output_cfe=str(rejected)))
        self.assertFalse(rejected.exists())

    def test_projects_stable_value_name_in_cfe_flowchart(self):
        from external_data import VersionIndex,iter_native
        from metadata_references import resource_value_pairs
        from native_storage_file import FileStorage

        work=self.folder
        self.base=Path(__file__).with_name('fixtures')/'cfe_predefined_flowchart_851.cfe'
        self.working=work/'flowchart-rename-xml'
        subprocess.run([EXE,'cf','export',str(self.base),str(self.working),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)
        provider_path=self.working/'Catalogs/CRSExtensionCatalog.xml'
        provider=ET.parse(provider_path).getroot()[0].get('uuid')
        process_path=self.working/'BusinessProcesses/CRSFormOwnerBusinessProcess.xml'
        process=ET.parse(process_path).getroot()[0].get('uuid')
        task=ET.parse(self.working/'Tasks/CRSFormOwnerTask.xml').getroot()[0].get('uuid')
        key=process+'.7'
        flowchart=process_path.with_suffix('')/'Ext/Flowchart.xml'
        raw=flowchart.read_bytes()
        predefined=provider_path.with_suffix('')/'Ext/Predefined.xml'
        source=predefined.read_bytes()
        self.assertIn(b'<Name>First</Name>',source)
        predefined.write_bytes(source.replace(b'<Name>First</Name>',b'<Name>RenamedFirst</Name>',1))
        with extension_image.open_records(self.base,extension_image.read(self.base)) as original:
            pair,=resource_value_pairs('Flowchart',original[key])
        names=self.extension_names()
        for edit in (False,True):
            with self.subTest(edit=edit):
                self.folder=work/f'flowchart-rename-{edit}'
                self.folder.mkdir()
                owners={provider:'Catalog'}
                changed={provider+'.1c'}
                submitted=raw
                if edit:
                    owners[process]='BusinessProcess'
                    changed.add(key)
                    submitted=raw.replace(b'<GridHorizontalStep>20<',b'<GridHorizontalStep>30<')
                    self.assertNotEqual(submitted,raw)
                    flowchart.write_bytes(submitted)
                result,plan=self.prepare_and_plan(owners,names,incoming={process:{provider:0,task:0}})
                self.assertEqual(set(result['plan']['projected_value_name_files']),
                                 {flowchart.relative_to(self.working).as_posix()})
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=sorted(changed),removed=[]))
                self.assertCountEqual(plan['plan']['capture_ids'],owners)
                self.assertEqual(flowchart.read_bytes(),submitted)
                if edit:
                    payload=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                    (_,_,_,streams),=iter_native(payload,{process},partial_externals=True)
                    self.assertEqual(set(resource_value_pairs('Flowchart',native.inflate(streams[key]))),{pair})

    def test_prepares_explicit_cfe_flowchart_edits(self):
        from external_data import VersionIndex,iter_native
        from metadata_references import resource_value_pairs
        from native_storage_file import FileStorage
        from repository_metadata import stream_versions

        work=self.folder
        self.base=Path(__file__).with_name('fixtures')/'cfe_predefined_flowchart_851.cfe'
        before=extension_image.read(self.base)
        old='75cc49c3-da10-44ec-a767-16e862c93009'
        for edit in ('grid','addressing','grid_and_predefined'):
            with self.subTest(edit=edit):
                self.folder=work/edit
                self.folder.mkdir()
                self.working=self.folder/'xml'
                subprocess.run([EXE,'cf','export',str(self.base),str(self.working),'--platform',self.platform,'--index'],
                               check=True,capture_output=True)
                provider_path=self.working/'Catalogs/CRSExtensionCatalog.xml'
                provider=ET.parse(provider_path).getroot()[0].get('uuid')
                process_path=self.working/'BusinessProcesses/CRSFormOwnerBusinessProcess.xml'
                process=ET.parse(process_path).getroot()[0].get('uuid')
                task=ET.parse(self.working/'Tasks/CRSFormOwnerTask.xml').getroot()[0].get('uuid')
                key=process+'.7'
                flowchart=process_path.with_suffix('')/'Ext/Flowchart.xml'
                original_xml=flowchart.read_bytes()
                target=(original_xml.replace(b'Catalog.CRSExtensionCatalog.First',b'Catalog.CRSExtensionCatalog.EmptyRef')
                        if edit=='addressing' else original_xml.replace(b'<GridHorizontalStep>20<',b'<GridHorizontalStep>30<'))
                self.assertNotEqual(target,original_xml)
                flowchart.write_bytes(target)
                owners={process:'BusinessProcess'}
                changed={key}
                value=old
                if edit=='grid_and_predefined':
                    value=str(uuid.uuid4())
                    predefined=provider_path.with_suffix('')/'Ext/Predefined.xml'
                    predefined.write_bytes(predefined.read_bytes().replace(old.encode(),value.encode()))
                    owners[provider]='Catalog'
                    changed.add(provider+'.1c')
                    direct=extension_preparation.prepare(dict(self.request(),output_cfe=str(self.folder/'direct.cfe')))
                    self.assertEqual(direct['native_records'],dict(added=[],changed=sorted(changed),removed=[]))

                result,planned=self.prepare_and_plan(owners,self.extension_names(),incoming={process:{provider:0,task:0}})
                self.assertEqual(result['plan']['verified_flowchart_streams'],[key])
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=sorted(changed),removed=[]))
                self.assertCountEqual(planned['plan']['capture_ids'],owners)
                self.assertEqual(flowchart.read_bytes(),target)
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,docs,body,streams),=iter_native(storage,{process},partial_externals=True)
                self.assertEqual(set(streams),{key})
                packed=streams[key]
                self.assertEqual(stream_versions(docs[0])[key],hashlib.sha1(packed).hexdigest())
                updated=native.inflate(packed)
                with extension_image.open_records(self.base,before) as original:
                    self.assertEqual(native.inflate(body),original[process])
                    self.assertNotEqual(updated,original[key])
                actual_values={identity for _,identity in resource_value_pairs('Flowchart',updated)}
                self.assertEqual(actual_values,set() if edit=='addressing' else {value})

    def test_removes_and_restores_cfe_flowchart_of_existing_process(self):
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage
        from repository_metadata import stream_versions

        work=self.folder
        source=Path(__file__).with_name('fixtures')/'cfe_predefined_flowchart_851.cfe'
        self.base=source
        self.working=work/'flowchart-xml'
        subprocess.run([EXE,'cf','export',str(source),str(self.working),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)
        process_path=self.working/'BusinessProcesses/CRSFormOwnerBusinessProcess.xml'
        process=ET.parse(process_path).getroot()[0].get('uuid')
        provider=ET.parse(self.working/'Catalogs/CRSExtensionCatalog.xml').getroot()[0].get('uuid')
        task=ET.parse(self.working/'Tasks/CRSFormOwnerTask.xml').getroot()[0].get('uuid')
        before=extension_image.read(source)
        root=before.manifest.root_id
        key=process+'.7'
        flowchart=process_path.with_suffix('')/'Ext/Flowchart.xml'
        original_xml=flowchart.read_bytes()
        owners={process:'BusinessProcess'}
        names=self.extension_names()
        flowchart.unlink()
        result,planned=self.prepare_and_plan(owners,names,incoming={process:{provider:0,task:0}},
                                             relations={process:{root:1,task:0}})
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[],removed=[key]))
        self.assertEqual(planned['plan']['capture_ids'],[process])
        storage=VersionIndex(FileStorage(work/'prepared-storage.bin'))
        (_,docs,body,streams),=iter_native(storage,{process},partial_externals=True)
        self.assertEqual(streams,{})
        self.assertNotIn(key,stream_versions(docs[0]))
        with extension_image.open_records(source,before) as original:
            self.assertEqual(native.inflate(body),original[process])
            original_map=original[key]

        without_flowchart=work/'without-flowchart.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(without_flowchart)))
        self.base=without_flowchart
        self.folder=work/'restore'
        self.folder.mkdir()
        flowchart.write_bytes(original_xml)
        result,planned=self.prepare_and_plan(owners,names,incoming={process:{task:0}},
                                             relations={process:{root:1,task:0,provider:0}})
        self.assertEqual(result['plan']['native_records'],dict(added=[key],changed=[],removed=[]))
        self.assertEqual(result['plan']['verified_flowchart_streams'],[key])
        self.assertEqual(planned['plan']['capture_ids'],[process])
        storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,docs,body,streams),=iter_native(storage,{process},partial_externals=True)
        self.assertEqual(set(streams),{key})
        packed=streams[key]
        self.assertEqual(stream_versions(docs[0])[key],hashlib.sha1(packed).hexdigest())
        self.assertEqual(native.inflate(packed),original_map)

    def test_removes_and_creates_cfe_business_process_with_flowchart_and_task(self):
        from external_data import VersionIndex,iter_native
        from metadata_references import resource_value_pairs
        from native_storage_file import FileStorage
        from repository_metadata import stream_versions

        work=self.folder
        source=Path(__file__).with_name('fixtures')/'cfe_predefined_flowchart_851.cfe'
        self.base=source
        self.working=self.folder/'flowchart-xml'
        subprocess.run([EXE,'cf','export',str(self.base),str(self.working),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)
        process_path=self.working/'BusinessProcesses/CRSFormOwnerBusinessProcess.xml'
        task_path=self.working/'Tasks/CRSFormOwnerTask.xml'
        process=ET.parse(process_path).getroot()[0].get('uuid')
        provider=ET.parse(self.working/'Catalogs/CRSExtensionCatalog.xml').getroot()[0].get('uuid')
        task=ET.parse(task_path).getroot()[0].get('uuid')
        before=extension_image.read(source)
        root=before.manifest.root_id
        key=process+'.7'
        branches=[process,task]
        records=sorted([*branches,key])
        names=self.extension_names()
        flowchart=process_path.with_suffix('')/'Ext/Flowchart.xml'
        configuration=self.working/'Configuration.xml'
        bundle={path:path.read_bytes() for path in (process_path, task_path, flowchart, configuration)}
        without_branches=bundle[configuration]
        for kind, path in (('BusinessProcess',process_path),('Task',task_path)):
            registration=f'<{kind}>{path.stem}</{kind}>'.encode()
            self.assertEqual(without_branches.count(registration),1)
            without_branches=without_branches.replace(registration,b'')
            path.unlink()
        flowchart.unlink()
        configuration.write_bytes(without_branches)

        result,planned=self.prepare_and_plan({root:'Configuration',process:'BusinessProcess',task:'Task'},names,
                                             incoming={process:{provider:0,task:0}},removed=branches)
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[root],removed=records))
        self.assertCountEqual(planned['plan']['capture_ids'],[root,*branches])
        self.base=work/'without-process.cfe'
        extension_preparation.prepare(dict(self.request(),base_cfe=str(source),output_cfe=str(self.base)))
        self.folder=work/'creation'
        self.folder.mkdir()
        for path,raw in bundle.items():
            path.write_bytes(raw)
        result,planned=self.prepare_and_plan({root:'Configuration'},names,created=branches,
                                             relations={process:{root:1,provider:0,task:0}})
        self.assertEqual(result['plan']['native_records'],dict(added=records,changed=[root],removed=[]))
        self.assertEqual(planned['plan']['capture_ids'],[root])
        storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        self.assertEqual(set(storage.entries),{root,*branches})
        (_,docs,_,streams),=iter_native(storage,{process},partial_externals=True)
        self.assertEqual(set(streams),{key})
        packed=streams[key]
        self.assertEqual(stream_versions(docs[0])[key],hashlib.sha1(packed).hexdigest())
        with extension_image.open_records(source,before) as original:
            self.assertEqual(native.inflate(packed),original[key])
        self.assertEqual({value for _,value in resource_value_pairs('Flowchart',native.inflate(packed))},
                         {'75cc49c3-da10-44ec-a767-16e862c93009'})

    def test_prepares_adopted_business_process_task_and_flowchart(self):
        import agent_cli
        import extension_property_states
        import xml_compare
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage
        from repository_metadata import stream_versions

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        seed=fixtures/'cfe_adopted_catalog_and_renamed_document_851.cfe'
        plain=fixtures/'cfe_adopted_flowchart_plain_851.cfe'
        active=fixtures/'cfe_adopted_flowchart_active_851.cfe'
        root=extension_image.read(seed).manifest.root_id
        process='dca6ab90-c336-4af0-9969-fe5c7dcb1d7b'
        task='14b90c5c-83dd-4f13-a0dc-ddb74c720a02'
        owners={process:'BusinessProcess',task:'Task'}
        bindings={process:'ae5d11d4-ed34-4889-9052-f5f181d2b13a',task:'7477df8f-b2fa-4346-b7ff-362c6135c36c'}
        key=process+'.7'
        cases=(
            ('adopt',seed,active,{root:'Configuration'},[task,process,key],[root],[],dict(created=owners)),
            ('native-adopt',seed,active,{root:'Configuration'},[task,process,key],[root],[],
             dict(created=owners,resource_cf=active)),
            ('enable',plain,active,{process:'BusinessProcess'},[key],[process],[],{}),
            ('edit',active,active,{process:'BusinessProcess'},[],[key],[],{}),
            ('disable',active,plain,{process:'BusinessProcess'},[],[process],[key],{}),
            ('unadopt',active,seed,{root:'Configuration',**owners},[],[root],[task,process,key],dict(removed=owners)),
        )
        for label,base,target,affected,added,changed,removed,options in cases:
            with self.subTest(case=label):
                self.folder=work/label
                self.folder.mkdir()
                self.base=base
                self.working=self.folder/'xml'
                compiler_options=dict(backend='ibcmd',executable=EXE,base_cf=str(base))
                with ibcmd_backend.Compiler(dict(compiler=compiler_options)) as compiler:
                    extension_preparation.reverse_export(compiler,target,self.platform,self.working)
                declaration=self.working/'BusinessProcesses/CRSFormOwnerBusinessProcess.xml'
                flowchart=declaration.with_suffix('')/'Ext/Flowchart.xml'
                if label=='edit':
                    raw=flowchart.read_bytes()
                    edited=raw.replace(b'<GridHorizontalStep>36</GridHorizontalStep>',
                                       b'<GridHorizontalStep>42</GridHorizontalStep>')
                    self.assertNotEqual(edited,raw)
                    flowchart.write_bytes(edited)
                names=self.extension_names()
                names.update({process:declaration.stem,task:'CRSFormOwnerTask'})

                result,planned=self.prepare_and_plan(affected,names,**options)
                self.assertEqual(result['plan']['native_records'],dict(added=added,changed=changed,removed=removed))
                self.assertCountEqual(planned['plan']['capture_ids'],affected)
                if key in added+changed:
                    self.assertEqual(result['plan']['verified_flowchart_streams'],[key])
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                surviving=owners.keys() & storage.entries.keys()
                with extension_image.open_records(target,extension_image.read(target)) as expected:
                    for oid,meta,body,streams in iter_native(storage,surviving,partial_externals=True):
                        body=native.inflate(body)
                        docs,_,binding,flags=extension_property_states.native_state(body,oid)
                        self.assertEqual(binding,bindings[oid])
                        if label in {'enable','disable'}:
                            native_expected=native.Parser(expected[oid].decode('utf-8-sig')).documents()
                            self.assertEqual([native.render(doc) for doc in docs],
                                             [native.render(doc) for doc in native_expected])
                        if label in {'edit','native-adopt'}:
                            self.assertEqual(body,expected[oid])
                        versions=stream_versions(meta[0])
                        flag=extension_property_states.STATE_IDS['Flowchart']
                        if oid!=process or label=='disable':
                            self.assertNotIn(flag,flags)
                            self.assertEqual((versions,streams),({},{}))
                            continue
                        self.assertEqual(flags[flag],'3')
                        self.assertEqual(set(streams),{key})
                        self.assertEqual(versions,{key:hashlib.sha1(streams[key]).hexdigest()})
                        if label=='edit':
                            self.assertNotEqual(native.inflate(streams[key]),expected[key])
                        else:
                            self.assertEqual(native.inflate(streams[key]),expected[key])

                if label=='enable':
                    raw=declaration.read_bytes()
                    xml=ET.fromstring(raw)
                    state=xml.find('.//{*}PropertyState')
                    start,end=xml_compare.element_spans(raw,xml,{state})[state]
                    declaration.write_bytes(raw[:start]+raw[end:])
                    self.folder=work/'missing-state'
                    self.folder.mkdir()
                    with self.assertRaisesRegex(agent_cli.CLIError,'flowchart requires an Extended property state'):
                        self.prepare_and_plan(affected,names)

    def test_assigns_task_to_adopted_business_process(self):
        import agent_cli
        import extension_property_states
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage
        from repository_metadata import stream_versions

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        targets={label:fixtures/f'cfe_process_task_{label}_851.cfe' for label in ('inherited','adopted','own')}
        tasks=dict(inherited=None,adopted='14b90c5c-83dd-4f13-a0dc-ddb74c720a02',own='328ae19c-15c7-4e31-bd86-289b82a36f8f')
        process='dca6ab90-c336-4af0-9969-fe5c7dcb1d7b'
        route=process+'.7'
        root=extension_image.read(targets['inherited']).manifest.root_id
        owners={process:'BusinessProcess'}
        cases=(('activate','inherited','adopted',False),('replace','adopted','own',False),
               ('explicit-empty','own','own',False),('empty-from-inherited','inherited','own',False),
               ('restore','own','inherited',False),
               ('native','adopted','own',True),('mixed','inherited','adopted',False))
        for label,source,target,donor in cases:
            with self.subTest(case=label):
                self.folder=work/label
                self.folder.mkdir()
                self.base=targets[source]
                self.working=self.folder/'xml'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    extension_preparation.reverse_export(compiler,targets[target],self.platform,self.working)
                declaration=self.working/'BusinessProcesses/CRSFormOwnerBusinessProcess.xml'
                names=self.extension_names()
                prior,final=tasks[source],tasks[target]
                if label in {'explicit-empty','empty-from-inherited'}:
                    raw=declaration.read_bytes()
                    edited=raw.replace(b'<Task>Task.CRSAlternativeTask</Task>',b'<Task/>')
                    self.assertNotEqual(raw,edited)
                    declaration.write_bytes(edited)
                    final=native.ZERO
                if label=='mixed':
                    flowchart=declaration.with_suffix('')/'Ext/Flowchart.xml'
                    raw=flowchart.read_bytes()
                    edited=raw.replace(b'<GridHorizontalStep>36</GridHorizontalStep>',b'<GridHorizontalStep>42</GridHorizontalStep>')
                    self.assertNotEqual(raw,edited)
                    flowchart.write_bytes(edited)
                incoming={process:{prior:0}} if prior else None
                relations={root:1}
                if final not in (None,native.ZERO):
                    relations[final]=0
                result,planned=self.prepare_and_plan(owners,names,incoming=incoming,relations={process:relations},
                                                     resource_cf=targets[target] if donor else None)
                changed=[process,route] if label=='mixed' else [process]
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=changed,removed=[]))
                self.assertEqual(planned['plan']['capture_ids'],[process])
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,meta,packed,streams),=iter_native(storage,{process},partial_externals=True)
                previous=dict(extension_image.read_packed(self.base,extension_image.read(self.base),{route}))
                self.assertEqual(set(streams),{route} if label=='mixed' else set())
                if label=='mixed':
                    self.assertNotEqual(streams[route],previous[route])
                    self.assertEqual(result['plan']['verified_flowchart_streams'],[route])
                active_stream=streams.get(route,previous[route])
                self.assertEqual(stream_versions(meta[0]),{route:hashlib.sha1(active_stream).hexdigest()})
                docs,_,binding,flags=extension_property_states.native_state(native.inflate(packed),process)
                self.assertEqual(binding,'ae5d11d4-ed34-4889-9052-f5f181d2b13a')
                self.assertEqual(extension_property_states.native_assignments(docs,process,'BusinessProcess',flags).get('Task'),final)
                with extension_image.open_records(targets[target],extension_image.read(targets[target])) as oracle:
                    expected=native.Parser(oracle[process].decode('utf-8-sig')).documents()
                if label in {'explicit-empty','empty-from-inherited'}:
                    import native_object_reader

                    native_object_reader.declaration_assignment_fields(expected,process,'BusinessProcess')['Task'].value=native.ZERO
                self.assertEqual([native.render(doc) for doc in docs],[native.render(doc) for doc in expected])

                if label=='activate':
                    xml=declaration.read_bytes()
                    invalid=xml.replace(b'<Task>Task.CRSFormOwnerTask</Task>',b'<Task>Task.Unknown</Task>')
                    self.assertNotEqual(xml,invalid)
                    declaration.write_bytes(invalid)
                    self.folder=work/'unknown-task'
                    self.folder.mkdir()
                    with self.assertRaisesRegex(agent_cli.CLIError,'Task is not a registered Task'):
                        self.prepare_and_plan(owners,names)

    def test_prepares_addressing_of_an_adopted_task(self):
        import agent_cli
        import extension_property_states
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        states={name:fixtures/f'cfe_task_addressing_{name}_851.cfe'
                for name in ('inherited','direct','addressing','addressing-main','explicit-empty')}
        task='14b90c5c-83dd-4f13-a0dc-ddb74c720a02'
        root=extension_image.read(states['inherited']).manifest.root_id
        owners={task:'Task'}
        register='845c1460-7d05-4729-ae3d-8c2748852af1'
        attribute='d7a524af-7a27-408e-9961-8af2a72e36f7'
        performer='d1e96c7c-9e3f-4f4c-adc0-e9cabc0bec81'
        overrides={
            'inherited':{},
            'direct':dict(Addressing=register,MainAddressingAttribute=attribute,CurrentPerformer=performer),
            'addressing':dict(Addressing=register),
            'addressing-main':dict(Addressing=register,MainAddressingAttribute=attribute),
            'explicit-empty':dict.fromkeys(('Addressing','MainAddressingAttribute','CurrentPerformer'),native.ZERO),
        }
        cases=(
            ('enable','inherited','direct',False),
            ('remove-one','direct','addressing-main',False),
            ('remove-main','addressing-main','addressing',False),
            ('empty','direct','explicit-empty',True),
            ('inherit','direct','inherited',False),
        )
        for label,source,target,donor in cases:
            with self.subTest(case=label):
                self.folder=work/label
                self.folder.mkdir()
                self.base=states[source]
                self.working=self.folder/'xml'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    extension_preparation.reverse_export(compiler,states[target],self.platform,self.working)
                names=self.extension_names()
                catalog=ET.parse(self.working/'Catalogs/CRSExtensionCatalog.xml').getroot()[0].get('uuid')
                prior={catalog:0,**dict.fromkeys(set(overrides[source].values())&{register,performer},0)}
                final={root:1,catalog:0,**dict.fromkeys(set(overrides[target].values())&{register,performer},0)}
                result,planned=self.prepare_and_plan(owners,names,incoming={task:prior},relations={task:final},
                                                     resource_cf=states[target] if donor else None)
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[task],removed=[]))
                self.assertEqual(planned['plan']['capture_ids'],[task])
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,_,packed,streams),=iter_native(storage,{task},partial_externals=True)
                self.assertEqual(streams,{})
                docs,_,binding,flags=extension_property_states.native_state(native.inflate(packed),task)
                self.assertEqual(binding,'7477df8f-b2fa-4346-b7ff-362c6135c36c')
                self.assertEqual(extension_property_states.native_assignments(docs,task,'Task',flags),overrides[target])
                with extension_image.open_records(states[target],extension_image.read(states[target])) as oracle:
                    expected=native.Parser(oracle[task].decode('utf-8-sig')).documents()
                self.assertEqual([native.render(doc) for doc in docs],[native.render(doc) for doc in expected])

                if label=='enable':
                    declaration=self.working/'Tasks/CRSFormOwnerTask.xml'
                    xml=declaration.read_bytes()
                    invalid=xml.replace(b'Task.CRSFormOwnerTask.AddressingAttribute.RouteRole',
                                        b'Task.Other.AddressingAttribute.RouteRole')
                    self.assertNotEqual(xml,invalid)
                    declaration.write_bytes(invalid)
                    self.folder=work/'foreign-attribute'
                    self.folder.mkdir()
                    with self.assertRaisesRegex(agent_cli.CLIError,'addressing attribute of this task'):
                        self.prepare_and_plan(owners,names,incoming={task:prior})

    def test_prepares_task_addressing_with_an_existing_module(self):
        import extension_property_states as states
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage
        from repository_metadata import stream_versions

        fixtures=Path(__file__).with_name('fixtures')
        task='14b90c5c-83dd-4f13-a0dc-ddb74c720a02'
        module_key=task+'.6'
        module_id=states.STATE_IDS['ObjectModule']
        donor=fixtures/'cfe_adopted_process_task_modules_851.cfe'
        with extension_image.open_records(donor,extension_image.read(donor)) as records:
            module=records['14c81cea-88e9-5355-b016-4d6da63cb104.6']
        candidates={}
        for label in ('inherited','direct'):
            source=fixtures/f'cfe_task_addressing_{label}_851.cfe'
            target=self.folder/(label+'.cfe')
            image=extension_image.read(source)
            with extension_image.open_records(source,image) as records:
                docs,common,_,_=states.native_state(records[task],task)
                body=states.write_states(docs,common,{module_id:3})
            extension_image.install_records(source,image,target,{task:body,module_key:module})
            candidates[label]=target

        self.base=candidates['inherited']
        self.working=self.folder/'with-task-addressing'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,candidates['direct'],self.platform,self.working)
        root=extension_image.read(self.base).manifest.root_id
        catalog=ET.parse(self.working/'Catalogs/CRSExtensionCatalog.xml').getroot()[0].get('uuid')
        register='845c1460-7d05-4729-ae3d-8c2748852af1'
        performer='d1e96c7c-9e3f-4f4c-adc0-e9cabc0bec81'
        result,_=self.prepare_and_plan({task:'Task'},self.extension_names(),incoming={task:{catalog:0}},
                                       relations={task:{root:1,catalog:0,register:0,performer:0}})
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[task],removed=[]))
        source=VersionIndex(FileStorage(self.folder/'repository-version.bin'))
        (_,previous,_,_),=iter_native(source,{task},stream_filter=lambda *_:False)
        packet=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,header,body,streams),=iter_native(packet,{task},partial_externals=True)
        self.assertFalse(streams)
        self.assertEqual(stream_versions(header[0]),{module_key:stream_versions(previous[0])[module_key]})
        docs,_,_,flags=states.native_state(native.inflate(body),task)
        self.assertEqual(states.native_assignments(docs,task,'Task',flags)['CurrentPerformer'],performer)
        self.assertLess(list(flags).index(states.STATE_IDS['CurrentPerformer']),list(flags).index(states.BASE_OBJECT_STATE))
        self.assertEqual(flags[module_id],'3')

    def test_prepares_own_data_in_adopted_process_and_task(self):
        import configuration_export
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        initial=fixtures/'cfe_task_inline_retained_851.cfe'
        edited=fixtures/'cfe_adopted_process_task_data_851.cfe'
        task='14b90c5c-83dd-4f13-a0dc-ddb74c720a02'
        process='dca6ab90-c336-4af0-9969-fe5c7dcb1d7b'
        register='845c1460-7d05-4729-ae3d-8c2748852af1'
        catalog='56017ba1-ffe2-436c-af16-5743dfc5d318'
        owners={task:'Task',process:'BusinessProcess'}
        root=extension_image.read(initial).manifest.root_id
        relations={task:{root:1,register:0,catalog:0},process:{root:1}}
        addressing=['385e646c-6466-49e3-8a08-90108d4c86f8','d7a524af-7a27-408e-9961-8af2a72e36f7']
        groups=('Attribute','TabularSection')

        for edit,source,target in (('add',initial,edited),('remove',edited,initial)):
            for donor in (False,True):
                with self.subTest(edit=edit,native_cfe=donor):
                    self.folder=work/f'{edit}-{donor}'
                    self.folder.mkdir()
                    self.base=source
                    self.working=self.folder/'xml'
                    options=dict(backend='ibcmd',executable=EXE,base_cf=str(source))
                    with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                        extension_preparation.reverse_export(compiler,target,self.platform,self.working)
                    _,_,inventory,_=configuration_export.inventory(self.working)
                    features={oid:list(extension_properties.inline_features(inventory[oid]['node'],groups))
                              for oid in owners}
                    self.assertEqual([len(values) for values in features.values()],[6,6] if edit=='add' else [0,0])
                    features[task]=addressing+features[task]
                    result,planned=self.prepare_and_plan(
                        owners,self.extension_names(),incoming={task:{register:0,catalog:0}},
                        relations=relations,features=features,resource_cf=target if donor else None)
                    self.assertEqual(result['plan']['native_records'],dict(added=[],changed=sorted(owners),removed=[]))
                    self.assertCountEqual(planned['plan']['capture_ids'],owners)

                    storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                    with extension_image.open_records(target,extension_image.read(target)) as expected:
                        for oid,_,packed,streams in iter_native(storage,set(owners),partial_externals=True):
                            self.assertEqual(streams,{})
                            actual_body=native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
                            expected_body=native.Parser(expected[oid].decode('utf-8-sig')).documents()
                            self.assertEqual(list(map(native.render,actual_body)),list(map(native.render,expected_body)))

    def test_prepares_assigning_and_clearing_main_addressing_in_an_own_task(self):
        import agent_cli
        import native_object_reader
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        assigned=fixtures/'cfe_own_task_main_assigned_851.cfe'
        cleared=fixtures/'cfe_own_task_main_cleared_851.cfe'
        task='7477df8f-b2fa-4346-b7ff-362c6135c36c'
        register='845c1460-7d05-4729-ae3d-8c2748852af1'
        catalog='10f7f922-79fd-414c-b06f-9db49335050f'
        root=extension_image.read(assigned).manifest.root_id
        incoming={task:{register:0,catalog:0}}
        relations={task:{root:1,**incoming[task]}}
        slots=native_object_reader.TASK_ADDRESSING_COMPANION_SLOTS
        donor=work/'native-target.cfe'
        image=extension_image.read(assigned)
        with extension_image.open_records(assigned,image) as records:
            docs=native.Parser(records[task].decode('utf-8-sig')).documents()
        docs[0][1][slots]=[native.atom(value) for value in native_object_reader.TASK_ADDRESSING_COMPANIONS]
        extension_image.install_records(assigned,image,donor,{task:native.text_bytes(docs)})

        cases=(('clear',assigned,cleared,None),('restore',cleared,assigned,None),('donor',cleared,assigned,donor))
        for label,source,target,resource in cases:
            with self.subTest(case=label):
                self.folder=work/label
                self.folder.mkdir()
                self.base=source
                self.working=self.folder/'xml'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(source))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    extension_preparation.reverse_export(compiler,target,self.platform,self.working)
                result,planned=self.prepare_and_plan({task:'Task'},self.extension_names(),incoming=incoming,
                                                      relations=relations,resource_cf=resource)
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[task],removed=[]))
                self.assertEqual(planned['plan']['capture_ids'],[task])
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,_,packed,streams),=iter_native(storage,{task},partial_externals=True)
                self.assertEqual(streams,{})
                actual=native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
                with extension_image.open_records(target,extension_image.read(target)) as expected:
                    wanted=native.Parser(expected[task].decode('utf-8-sig')).documents()
                self.assertEqual(native.render(actual[0]),native.render(wanted[0]))

                if label=='restore':
                    declaration=self.working/'Tasks/CRSFormOwnerTask.xml'
                    raw=declaration.read_bytes()
                    edited=raw.replace(b'Task.CRSFormOwnerTask.AddressingAttribute.RouteRole',
                                       b'Task.OtherTask.AddressingAttribute.RouteRole')
                    self.assertNotEqual(raw,edited)
                    declaration.write_bytes(edited)
                    self.folder=work/'foreign-attribute'
                    self.folder.mkdir()
                    with self.assertRaisesRegex(agent_cli.CLIError,'addressing attribute of this task'):
                        self.prepare_and_plan({task:'Task'},self.extension_names(),incoming=incoming)

    def test_prepares_own_addressing_attributes_in_an_adopted_task(self):
        import agent_cli
        import extension_task_addressing
        import native_inline
        import native_object_profiles
        import native_object_reader
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        states={name:fixtures/f'cfe_task_inline_{name}_851.cfe' for name in ('retained','added','removed','mixed')}
        task='14b90c5c-83dd-4f13-a0dc-ddb74c720a02'
        root=extension_image.read(states['retained']).manifest.root_id
        register='845c1460-7d05-4729-ae3d-8c2748852af1'
        catalog='56017ba1-ffe2-436c-af16-5743dfc5d318'
        adopted='385e646c-6466-49e3-8a08-90108d4c86f8'
        own='d7a524af-7a27-408e-9961-8af2a72e36f7'
        added='2b3888d3-9617-4af0-bb98-decc1ace528c'
        features={'added':[adopted,own,added],'removed':[adopted],'mixed':[adopted,own,added]}
        rule=native_object_profiles.layout('Task',self.platform)['structured_collections']['AddressingAttribute']

        for source,target in (('retained','added'),('added','removed'),('retained','mixed')):
            for donor in (False,True):
                with self.subTest(target=target,native_cfe=donor):
                    self.folder=work/f'{target}-{donor}'
                    self.folder.mkdir()
                    self.base=states[source]
                    self.working=self.folder/'xml'
                    options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
                    with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                        extension_preparation.reverse_export(compiler,states[target],self.platform,self.working)
                    target_relations={root:1,register:0}
                    if own in features[target]:
                        target_relations[catalog]=0
                    result,planned=self.prepare_and_plan(
                        {task:'Task'},self.extension_names(),incoming={task:{register:0,catalog:0}},
                        relations={task:target_relations},features={task:features[target]},
                        resource_cf=states[target] if donor else None)
                    self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[task],removed=[]))
                    self.assertEqual(planned['plan']['capture_ids'],[task])

                    storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                    (_,_,packed,streams),=iter_native(storage,{task},partial_externals=True)
                    self.assertEqual(streams,{})
                    body=native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
                    docs=[]
                    for image_path in (states[source],states[target]):
                        with extension_image.open_records(image_path,extension_image.read(image_path)) as records:
                            docs.append(native.Parser(records[task].decode('utf-8-sig')).documents())
                    original,expected=docs
                    before=native_inline.entries(original[0],rule)
                    after=native_inline.entries(body[0],rule)
                    if target=='mixed':
                        retained=extension_task_addressing.native_rows(body,task)[adopted]
                        self.assertEqual(retained.binding,'87432603-7456-47a8-a9af-3efc898e20b1')
                        self.assertFalse(retained.active)
                        self.assertEqual(native.val(retained.slot),native.ZERO)
                    else:
                        self.assertEqual(native.render(after[0]),native.render(before[0]))
                    if own in features[target]:
                        self.assertEqual(native.render(after[1]),native.render(before[1]))
                    self.assertEqual([native_inline.identities(row,rule)[0][0] for row in after],features[target])
                    for documents in (body,expected):
                        native_object_reader.task_addressing_companions(documents,set(),reset=True)
                    self.assertEqual(native.render(body[0]),native.render(expected[0]))

                    if target=='added' and donor:
                        expected[0][1][13]=native.atom(task)
                        invalid=work/'invalid-companion.cfe'
                        image=extension_image.read(states[target])
                        extension_image.install_records(states[target],image,invalid,{task:native.text_bytes(expected)})
                        self.folder=work/'invalid-companion'
                        self.folder.mkdir()
                        with self.assertRaisesRegex(agent_cli.CLIError,'Invalid native Task addressing companion'):
                            self.prepare_and_plan({task:'Task'},self.extension_names(),resource_cf=invalid)

    def test_prepares_dimensions_for_own_and_adopted_task_addressing_attributes(self):
        import agent_cli
        import extension_property_states
        import extension_task_addressing
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage
        from test_integration_clients import register

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        states={name:fixtures/f'cfe_task_dimension_{name}_851.cfe' for name in ('inherited','linked','adopted-only')}
        task='14b90c5c-83dd-4f13-a0dc-ddb74c720a02'
        root=extension_image.read(states['inherited']).manifest.root_id
        register_id='845c1460-7d05-4729-ae3d-8c2748852af1'
        catalog='56017ba1-ffe2-436c-af16-5743dfc5d318'
        adopted='385e646c-6466-49e3-8a08-90108d4c86f8'
        own='d7a524af-7a27-408e-9961-8af2a72e36f7'
        bindings={adopted:('InheritedRole','87432603-7456-47a8-a9af-3efc898e20b1'),own:('RouteRole',None)}
        dimensions={
            'inherited':{},
            'linked':{adopted:(*bindings[adopted],'cebb67df-5afd-4950-8ca0-cfbb830ca81d'),
                      own:(*bindings[own],'c68496d8-a2e4-48a4-93ff-cb3d22088734')},
            'adopted-only':{adopted:(*bindings[adopted],'cebb67df-5afd-4950-8ca0-cfbb830ca81d')},
        }
        cases=(('enable','inherited','linked',False),('drop-own','linked','adopted-only',False),
               ('inherit','adopted-only','inherited',False),('donor','linked','adopted-only',True))
        for label,source,target,donor in cases:
            with self.subTest(case=label):
                self.folder=work/label
                self.folder.mkdir()
                self.base=states[source]
                self.working=self.folder/'xml'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    extension_preparation.reverse_export(compiler,states[target],self.platform,self.working)
                names=self.extension_names()
                incoming={task:{register_id:0,catalog:0}}
                relations={task:{root:1,register_id:0,catalog:0}}
                result,planned=self.prepare_and_plan({task:'Task'},names,incoming=incoming,relations=relations,
                                                     resource_cf=states[target] if donor else None)
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[task],removed=[]))
                self.assertEqual(planned['plan']['capture_ids'],[task])
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,_,packed,streams),=iter_native(storage,{task},partial_externals=True)
                self.assertEqual(streams,{})
                docs=native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
                self.assertEqual(extension_task_addressing.native_projection(docs,task),dimensions[target])
                with extension_image.open_records(states[target],extension_image.read(states[target])) as oracle:
                    expected=native.Parser(oracle[task].decode('utf-8-sig')).documents()
                self.assertEqual([native.render(doc) for doc in docs],[native.render(doc) for doc in expected])

                if label=='enable':
                    register_path=self.working/'InformationRegisters/CRSAPI_CollectionRegister.xml'
                    alternate=register_path.read_bytes().replace(b'CRSAPI_CollectionRegister',b'CRSAlternateRegister')
                    namespace=uuid.UUID('949e6c63-5870-4b79-9bd1-232a3d8e6e8f')
                    alternate=re.sub(rb'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',
                                     lambda match:str(uuid.uuid5(namespace,match[0].decode('ascii'))).encode('ascii'),
                                     alternate)
                    register_path.with_name('CRSAlternateRegister.xml').write_bytes(alternate)
                    register(self.working/'Configuration.xml','InformationRegister','CRSAlternateRegister')
                    declaration=self.working/'Tasks/CRSFormOwnerTask.xml'
                    raw=declaration.read_bytes()
                    invalid=raw.replace(b'InformationRegister.CRSAPI_CollectionRegister.Dimension.RouteRole',
                                        b'InformationRegister.CRSAlternateRegister.Dimension.RouteRole')
                    self.assertNotEqual(raw,invalid)
                    declaration.write_bytes(invalid)
                    self.folder=work/'foreign-register'
                    self.folder.mkdir()
                    with self.assertRaisesRegex(agent_cli.CLIError,'AddressingDimension does not belong to the assigned register'):
                        self.prepare_and_plan({task:'Task'},names,incoming=incoming)

        source=states['linked']
        image=extension_image.read(source)
        with extension_image.open_records(source,image) as records:
            docs,common,_,_=extension_property_states.native_state(records[task],task)
        extension_property_states.write_assignments(docs,task,'Task',{})
        body=extension_property_states.write_states(docs,common,{extension_property_states.STATE_IDS['Addressing']:None})
        inherited_register=work/'inherited-register.cfe'
        extension_image.install_records(source,image,inherited_register,{task:body})
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(inherited_register))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            export,_=extension_preparation.reverse_export(compiler,inherited_register,self.platform,work/'inherited-register')
        task_xml=ET.fromstring(export['Tasks/CRSFormOwnerTask.xml'])
        self.assertIsNone(task_xml[0].findtext('{*}Properties/{*}Addressing'))
        self.assertEqual([node.text for node in task_xml.findall('.//{*}AddressingDimension')],
                         ['InformationRegister.CRSAPI_CollectionRegister.Dimension.InheritedRole',
                          'InformationRegister.CRSAPI_CollectionRegister.Dimension.RouteRole'])

    def test_creates_adopted_document_in_cfe(self):
        import agent_cli
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        self.base=fixtures/'cfe_adopted_document_base_851.cfe'
        donor=fixtures/'cfe_adopted_document_target_851.cfe'
        self.working=work/'adopted-xml'
        subprocess.run([EXE,'cf','export',str(donor),str(self.working),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)
        path=self.working/'Documents/CRSAPI_TestDocument.xml'
        document=ET.parse(path).getroot()[0]
        oid=document.get('uuid')
        main_id='bd2e066c-477a-4961-aa2d-7041016a3bd0'
        root=extension_image.read(self.base).manifest.root_id
        names=self.extension_names()
        owners={root:'Configuration'}
        with extension_image.open_records(donor,extension_image.read(donor)) as records:
            expected=records[oid]
        for label,resource in (('compile',None),('native',donor)):
            with self.subTest(route=label):
                self.folder=work/label
                self.folder.mkdir()
                result,planned=self.prepare_and_plan(owners,names,created=[oid],resource_cf=resource,
                                                     relations={oid:{root:1}})
                self.assertEqual(result['plan']['native_records'],dict(added=[oid],changed=[root],removed=[]))
                self.assertEqual(planned['plan']['capture_ids'],[root])
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                self.assertEqual(set(storage.entries),{root,oid})
                (_,_,body,_),=iter_native(storage,{oid},partial_externals=True)
                raw_body=native.inflate(body)
                docs=native.Parser(raw_body.decode('utf-8-sig')).documents()
                common=compiled_graph.common_identity(docs,oid,'CRSAPI_TestDocument')
                self.assertEqual(native.render(common[-2]),main_id)
                if resource is not None:
                    self.assertEqual(raw_body,expected)

        self.folder=work/'collision'
        self.folder.mkdir()
        raw=path.read_bytes()
        self.assertEqual(raw.count(main_id.encode()),1)
        path.write_bytes(raw.replace(main_id.encode(),root.encode()))
        with self.assertRaisesRegex(agent_cli.CLIError,'adoption overlaps a local CFE identity'):
            self.prepare_and_plan(owners,names,created=[oid])

        self.folder=work/'inconsistent-native'
        self.folder.mkdir()
        with self.assertRaisesRegex(agent_cli.CLIError,'reverse export differs from target'):
            self.prepare_and_plan(owners,names,created=[oid],resource_cf=donor)

    def test_creates_adopted_catalog_and_renamed_document_in_cfe(self):
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        self.base=fixtures/'cfe_adopted_document_base_851.cfe'
        donor=fixtures/'cfe_adopted_catalog_and_renamed_document_851.cfe'
        self.working=work/'adopted-xml'
        subprocess.run([EXE,'cf','export',str(donor),str(self.working),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)
        paths={
            'Documents/CRSAPI_RenamedBaseDocument.xml':'bd2e066c-477a-4961-aa2d-7041016a3bd0',
            'Catalogs/CRSAPI_TestCatalog.xml':'b4b86818-cac6-4297-91ac-892430772b59',
        }
        adopted={ET.parse(self.working/path).getroot()[0].get('uuid'):(Path(path).stem,base_id)
                 for path,base_id in paths.items()}
        root=extension_image.read(self.base).manifest.root_id
        names=self.extension_names()
        for label,resource in (('compile',None),('native',donor)):
            with self.subTest(route=label):
                self.folder=work/label
                self.folder.mkdir()
                result,planned=self.prepare_and_plan({root:'Configuration'},names,created=adopted,
                    relations={oid:{root:1} for oid in adopted},resource_cf=resource)
                self.assertEqual(result['plan']['native_records'],dict(added=sorted(adopted),changed=[root],removed=[]))
                self.assertEqual(planned['plan']['capture_ids'],[root])
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                self.assertEqual(set(storage.entries),{root,*adopted})
                for oid,_,body,_ in iter_native(storage,set(adopted),partial_externals=True):
                    name,base_id=adopted[oid]
                    docs=native.Parser(native.inflate(body).decode('utf-8-sig')).documents()
                    common=compiled_graph.common_identity(docs,oid,name)
                    self.assertEqual(native.render(common[-2]),base_id)

    def test_prepares_verified_adopted_module_states_and_removal(self):
        work=self.folder
        cases=(
            ('Document','CRSAPI_TestDocument','bd2e066c-477a-4961-aa2d-7041016a3bd0'),
            ('Catalog','CRSAPI_TestCatalog','b4b86818-cac6-4297-91ac-892430772b59'),
            ('CommonModule','CRSAPI_TestModule','7354b83b-032a-4af7-9ac6-43cf483c0db2'),
        )
        for kind,name,base in cases:
            with self.subTest(kind=kind):
                self.folder=work/kind
                self.folder.mkdir()
                self.verify_adopted_module_states(kind,name,base)

    def verify_adopted_module_states(self,kind,name,expected_base):
        import agent_cli
        import configuration_export
        import extension_property_states
        import module_commit
        import xml_compare
        import xml_namespaces
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage
        from repository_metadata import stream_versions

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        seed=fixtures/'cfe_adopted_document_base_851.cfe'
        donor=fixtures/f'cfe_adopted_{kind.lower()}_modules_851.cfe'
        self.base=seed
        self.working=work/'adopted-xml'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(donor.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,donor,self.platform,self.working)
        path=self.working/configuration_export.folder(kind)/(name+'.xml')
        oid=ET.parse(path).getroot()[0].get('uuid')
        root=extension_image.read(seed).manifest.root_id
        names=self.extension_names()
        owners={root:'Configuration'}
        result,planned=self.prepare_and_plan(owners,names,created=[oid],relations={oid:{root:1}},resource_cf=donor)
        properties={role:extension_property_states.STATE_IDS[role]
                    for role in extension_property_states.OWNER_ROUTES[kind]}
        routes={role:oid+module_commit.route(kind,'Ext/'+role+'.bsl')['suffix'] for role in properties}
        modules={key:role for role,key in routes.items()}
        self.assertEqual(result['plan']['native_records'],dict(added=sorted([oid,*modules]),changed=[root],removed=[]))
        self.assertEqual(planned['plan']['capture_ids'],[root])
        storage=VersionIndex(FileStorage(work/'prepared-storage.bin'))
        (_,docs,body,streams),=iter_native(storage,{oid},partial_externals=True)
        self.assertEqual(set(streams),set(modules))
        with extension_image.open_records(donor,extension_image.read(donor)) as original:
            self.assertEqual(native.inflate(body),original[oid])
            for key,role in modules.items():
                self.assertEqual(stream_versions(docs[0])[key],hashlib.sha1(streams[key]).hexdigest())
                self.assertEqual(native.inflate(streams[key]),original[key])
                bsl=path.with_suffix('')/'Ext'/(role+'.bsl')
                self.assertEqual(module_commit.source_text(native.inflate(streams[key])).replace('\r\n','\n'),
                                 bsl.read_text(encoding='utf-8-sig'))

        self.folder=work/'direct'
        self.folder.mkdir()
        result,planned=self.prepare_and_plan(owners,names,created=[oid],relations={oid:{root:1}})
        self.assertEqual(result['plan']['native_records'],dict(added=sorted([oid,*modules]),changed=[root],removed=[]))
        self.assertEqual(planned['plan']['capture_ids'],[root])
        compiled=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,direct_body,direct_streams),=iter_native(compiled,{oid},partial_externals=True)
        _,_,base,flags=extension_property_states.native_state(native.inflate(direct_body),oid)
        self.assertEqual(base,expected_base)
        self.assertEqual({role:flags[identity] for role,identity in properties.items()},
                         dict.fromkeys(modules.values(),'3'))
        self.assertEqual(set(direct_streams),set(modules))
        for key in modules:
            self.assertEqual(module_commit.source_text(native.inflate(direct_streams[key])),
                             module_commit.source_text(native.inflate(streams[key])))

        self.folder=work/'missing-state'
        self.folder.mkdir()
        q,xr=configuration_export.Q,'{'+xml_namespaces.READABLE+'}'
        raw=path.read_bytes()
        definition=ET.parse(path)
        internal=definition.getroot()[0].find(q+'InternalInfo')
        states={entry.findtext(xr+'Property'):entry for entry in internal.findall(xr+'PropertyState')}
        self.assertEqual(set(states),set(modules.values()))
        first_role=next(iter(routes))
        internal.remove(states[first_role])
        definition.write(path,encoding='utf-8')
        with self.assertRaisesRegex(agent_cli.CLIError,'requires an Extended property state: .*'+first_role):
            self.prepare_and_plan(owners,names,created=[oid],resource_cf=donor)

        self.base=donor
        self.folder=work/'remove-module'
        self.folder.mkdir()
        defined=ET.fromstring(raw)
        removed_role='ManagerModule' if 'ManagerModule' in routes else 'Module'
        internal=defined[0].find(q+'InternalInfo')
        node,=(entry for entry in internal.findall(xr+'PropertyState') if entry.findtext(xr+'Property')==removed_role)
        section,replacement=(node,b'') if len(routes)>1 else (internal,b'<InternalInfo/>')
        start,end=xml_compare.element_spans(raw,defined,{section})[section]
        path.write_bytes(raw[:start]+replacement+raw[end:])
        (path.with_suffix('')/'Ext'/(removed_role+'.bsl')).unlink()
        removed=routes[removed_role]
        result,planned=self.prepare_and_plan({oid:kind},names)
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[oid],removed=[removed]))
        self.assertEqual(planned['plan']['capture_ids'],[oid])
        compiled=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,updated_docs,updated_body,updated_streams),=iter_native(compiled,{oid},partial_externals=True)
        _,_,updated_base,updated_flags=extension_property_states.native_state(native.inflate(updated_body),oid)
        self.assertEqual(updated_base,base)
        self.assertNotIn(properties[removed_role],updated_flags)
        self.assertEqual(updated_streams,{})
        self.assertEqual(stream_versions(updated_docs[0]),
                         {key:version for key,version in stream_versions(docs[0]).items() if key!=removed})

        self.folder=work/'remove'
        self.folder.mkdir()
        self.working=work/'without-adoption'
        subprocess.run([EXE,'cf','export',str(seed),str(self.working),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)
        result,planned=self.prepare_and_plan({root:'Configuration',oid:kind},names,removed=[oid])
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[root],removed=sorted([oid,*modules])))
        self.assertCountEqual(planned['plan']['capture_ids'],[root,oid])

    def test_prepares_modules_of_adopted_report_and_processor(self):
        self.verify_adopted_modules(
            '8.3.27.2342','cfe_adopted_report_processor_module_source_8327.cfe',
            'cfe_adopted_report_processor_modules_8327.cfe',
            {'Report':('.0','.2'),'DataProcessor':('.0','.2')},repack=True)

    def test_prepares_modules_of_adopted_process_and_task(self):
        self.verify_adopted_modules(
            '8.5.1.1529','cfe_adopted_process_task_reference_types_before_851.cfe',
            'cfe_adopted_process_task_modules_851.cfe',
            {'BusinessProcess':('.6','.8'),'Task':('.6','.7')})

    def test_prepares_modules_of_adopted_registers(self):
        self.verify_adopted_modules(
            '8.5.1.1529','cfe_adopted_register_module_source_851.cfe',
            'cfe_adopted_register_modules_851.cfe',
            {'AccountingRegister':('.6','.7'),'CalculationRegister':('.1','.2'),
             'InformationRegister':('.1','.2'),'AccumulationRegister':('.1','.2')},first_module='RecordSetModule')

    def test_prepares_modules_of_adopted_charts_and_manager_only_owners(self):
        self.verify_adopted_modules(
            '8.5.1.1529','cfe_adopted_chart_manager_module_source_851.cfe',
            'cfe_adopted_chart_manager_modules_851.cfe',
            {'ChartOfCharacteristicTypes':('.15','.16'),'SettingsStorage':('.8',),
             'ChartOfAccounts':('.14','.15'),'ChartOfCalculationTypes':('.0','.3'),
             'Enum':('.0',),'DocumentJournal':('.1',),'FilterCriterion':('.0',)})

    def test_prepares_first_adoption_of_chart_and_manager_module_owners(self):
        import configuration_export
        import extension_body_relations
        import extension_resource_relations
        import native_streams

        kinds={'ChartOfAccounts','ChartOfCalculationTypes','ChartOfCharacteristicTypes',
               'Enum','DocumentJournal','FilterCriterion','SettingsStorage'}
        donor=self.verify_first_adoption_of_module_owners(
            'cfe_adopted_chart_manager_module_source_851.cfe',
            'cfe_adopted_chart_manager_modules_851.cfe',kinds,17)

        _,_,inventory,_=configuration_export.inventory(self.working)
        chart,=(row for row in inventory.values() if row['kind']=='ChartOfCalculationTypes')
        route=extension_resource_relations.resource_route(chart['kind'])
        resource=native_streams.export_path(chart,route)
        with self.assertRaisesRegex(ValueError,'requires an own calculation chart declaration'):
            extension_resource_relations.export_path(chart,{resource})
        xml=(self.working/chart['path']).read_bytes()
        explicit=xml.replace(b'</Properties>',b'<BaseCalculationTypes/></Properties>',1)
        self.assertNotEqual(xml,explicit)
        with extension_image.open_records(donor,extension_image.read(donor)) as records:
            with self.assertRaisesRegex(ValueError,'Unsupported inherited extension .* BaseCalculationTypes'):
                extension_body_relations.verify_fields(SimpleNamespace(platform=self.platform),chart,
                    records[chart['id']],explicit,allow_inherited=True)

    def test_prepares_first_adoption_of_scalar_sequence_service_and_command(self):
        self.verify_first_adoption_of_module_owners(
            'cfe_adopted_scalar_sequence_service_command_module_source_851.cfe',
            'cfe_adopted_scalar_sequence_service_command_modules_851.cfe',
            {'Constant','Sequence','IntegrationService','CommonCommand'},9)

    def verify_first_adoption_of_module_owners(self, source_name, donor_name, kinds, records):
        import configuration_export

        fixtures=Path(__file__).with_name('fixtures')
        self.base=fixtures/source_name
        donor=fixtures/donor_name
        self.working=self.folder/'without-adoptions'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
        _,_,inventory,_=configuration_export.inventory(self.working)
        selected={oid:row for oid,row in inventory.items() if row['kind'] in kinds}
        self.assertCountEqual([row['kind'] for row in selected.values()],kinds)
        configuration=self.working/'Configuration.xml'
        raw=configuration.read_bytes()
        for row in selected.values():
            path=self.working/row['path']
            path.unlink()
            registration=f'<{row["kind"]}>{row["name"]}</{row["kind"]}>'.encode()
            self.assertEqual(raw.count(registration),1)
            raw=raw.replace(registration,b'',1)
        configuration.write_bytes(raw)
        empty=self.folder/'empty.cfe'
        result=extension_preparation.prepare(dict(self.request(),output_cfe=str(empty)))
        self.assertCountEqual(result['native_records']['removed'],selected)

        self.base=empty
        self.working=self.folder/'with-adoptions'
        root=extension_image.read(empty).manifest.root_id
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,donor,self.platform,self.working)
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created=set(selected),
                                            relations={oid:{root:1} for oid in selected},resource_cf=donor)
        self.assertEqual(planned['plan']['capture_ids'],[root])
        self.assertEqual(result['plan']['native_records']['changed'],[root])
        self.assertEqual(len(result['plan']['native_records']['added']),records)
        return donor

    def test_prepares_modules_of_adopted_scalar_sequence_service_and_command(self):
        self.verify_adopted_modules('8.5.1.1529',
            'cfe_adopted_scalar_sequence_service_command_module_source_851.cfe',
            'cfe_adopted_scalar_sequence_service_command_modules_851.cfe',
            {'Constant':('.0','.1'), 'CommonCommand':('.2',), 'Sequence':('.0',), 'IntegrationService':('.0',)},
            first_module='ValueManagerModule', removed_module='CommandModule')

    def verify_adopted_modules(self, platform, source_name, donor_name, suffixes, *, repack=False,
                               first_module='ObjectModule', removed_module='ManagerModule'):
        import configuration_export
        import extension_property_states as states
        import module_commit
        import xml_compare
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage
        from repository_metadata import stream_versions

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        self.platform=platform
        self.base=fixtures/source_name
        donor=fixtures/donor_name
        self.working=work/'native-target'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(donor.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,donor,self.platform,self.working)
        _,_,inventory,_=configuration_export.inventory(self.working)
        owners={oid:row['kind'] for oid,row in inventory.items()
                if row['kind'] in suffixes and row['node'].findtext(states.Q+'Properties/'+states.Q+'ObjectBelonging')=='Adopted'}
        self.assertCountEqual(owners.values(),suffixes.keys())
        ids={kind:oid for oid,kind in owners.items()}
        edit_owner,remove_owner=(ids[kind] for kind in tuple(suffixes)[:2])
        paths={oid:self.working/inventory[oid]['path'] for oid in owners}
        streams={oid+suffix for oid,kind in owners.items() for suffix in suffixes[kind]}
        names=self.extension_names()
        result,planned=self.prepare_and_plan(owners,names,repacked_modules=streams if repack else ())
        self.assertEqual(result['plan']['native_records'],dict(added=sorted(streams),changed=sorted(owners),removed=[]))
        self.assertCountEqual(planned['plan']['capture_ids'],owners)
        packet=VersionIndex(FileStorage(work/'prepared-storage.bin'))
        donor_image=extension_image.read(donor)
        with extension_image.open_records(donor,donor_image) as original:
            original_flags={oid:states.native_state(original[oid],oid)[3] for oid in owners}
            for oid,header,body,modules in iter_native(packet,set(owners),partial_externals=True):
                prepared=states.native_state(native.inflate(body),oid)
                self.assertEqual(prepared[2:],states.native_state(original[oid],oid)[2:])
                self.assertEqual(set(modules),{oid+suffix for suffix in suffixes[owners[oid]]})
                self.assertEqual(stream_versions(header[0]),
                                 {key:hashlib.sha1(packed).hexdigest() for key,packed in modules.items()})
                for key,packed in modules.items():
                    self.assertEqual(module_commit.source_text(native.inflate(packed)).replace('\r\n','\n'),
                                     module_commit.source_text(original[key]).replace('\r\n','\n'))

        declaration=paths[remove_owner]
        raw=declaration.read_bytes()
        xml=ET.fromstring(raw)
        state,=(node for node in xml[0].findall(states.Q+'InternalInfo/'+states.XR+'PropertyState')
                if node.findtext(states.XR+'Property')==removed_module)
        start,end=xml_compare.element_spans(raw,xml,{state})[state]
        declaration.write_bytes(raw[:start]+raw[end:])
        with self.assertRaisesRegex(ValueError,'requires an Extended property state: .*'+removed_module):
            extension_preparation.prepare(self.request())
        (declaration.with_suffix('')/'Ext'/(removed_module+'.bsl')).unlink()

        module=paths[edit_owner].with_suffix('')/'Ext'/(first_module+'.bsl')
        previous=module.read_bytes()
        edited=previous.replace(b'"ObjectModule"',b'"EditedObjectModule"')
        self.assertNotEqual(previous,edited)
        module.write_bytes(edited)
        self.base=donor
        self.folder=work/'edit-and-remove'
        self.folder.mkdir()
        written=edit_owner+suffixes[owners[edit_owner]][0]
        removed=remove_owner+suffixes[owners[remove_owner]][-1]
        modified={oid:owners[oid] for oid in (edit_owner,remove_owner)}
        result,planned=self.prepare_and_plan(modified,names,repacked_modules={written} if repack else ())
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=sorted([written,remove_owner]),removed=[removed]))
        self.assertCountEqual(planned['plan']['capture_ids'],modified)
        source=VersionIndex(FileStorage(self.folder/'repository-version.bin'))
        source_versions={oid:stream_versions(header[0]) for oid,header,_,_ in
                         iter_native(source,set(modified),stream_filter=lambda *_:False)}
        packet=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        for oid,header,body,modules in iter_native(packet,set(modified),partial_externals=True):
            expected=source_versions[oid]
            if oid==edit_owner:
                self.assertEqual(set(modules),{written})
                self.assertEqual(module_commit.source_text(native.inflate(modules[written])).replace('\r\n','\n'),
                                 module.read_text(encoding='utf-8-sig'))
                expected[written]=hashlib.sha1(modules[written]).hexdigest()
            else:
                self.assertFalse(modules)
                del expected[removed]
                _,_,_,flags=states.native_state(native.inflate(body),oid)
                removed_state=states.OWNER_STATES[owners[oid]][removed_module]
                self.assertEqual(list(flags.items()),
                                 [(key,value) for key,value in original_flags[oid].items() if key!=removed_state])
            self.assertEqual(stream_versions(header[0]),expected)

    def test_prepares_modules_of_adopted_exchange_plan(self):
        import configuration_export
        import extension_property_states as states
        import module_commit
        import native_object_profiles
        import xml_compare
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage
        from repository_metadata import stream_versions

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        self.base=fixtures/'cfe_adopted_exchange_data_retained_851.cfe'
        donor=fixtures/'cfe_adopted_exchange_modules_851.cfe'
        self.working=work/'native-target'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(donor.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,donor,self.platform,self.working)
        path,=(self.working/'ExchangePlans').glob('*.xml')
        raw=path.read_bytes()
        xml=ET.fromstring(raw)
        oid=xml[0].get('uuid')
        owners={oid:'ExchangePlan'}
        names=self.extension_names()
        object_module,manager_module=oid+'.2',oid+'.3'
        with extension_image.open_records(self.base,extension_image.read(self.base)) as original:
            docs,_,binding,flags=states.native_state(original[oid],oid)
        slot=native_object_profiles.layout('ExchangePlan',self.platform)['inline_collections']['Attribute']['slot']
        attributes=native.render(docs[0][slot])

        result,planned=self.prepare_and_plan(owners,names)
        self.assertEqual(result['plan']['native_records'],dict(added=[object_module,manager_module],changed=[oid],removed=[]))
        self.assertEqual(planned['plan']['capture_ids'],[oid])
        packet=VersionIndex(FileStorage(work/'prepared-storage.bin'))
        (_,header,body,streams),=iter_native(packet,{oid},partial_externals=True)
        prepared,_,prepared_binding,prepared_flags=states.native_state(native.inflate(body),oid)
        self.assertEqual(prepared_binding,binding)
        self.assertEqual(prepared_flags,flags|{states.STATE_IDS[role]:'3' for role in ('ObjectModule','ManagerModule')})
        self.assertEqual(native.render(prepared[0][slot]),attributes)
        self.assertEqual(set(streams),{object_module,manager_module})
        self.assertEqual(stream_versions(header[0]),{name:hashlib.sha1(blob).hexdigest() for name,blob in streams.items()})
        donor_image=extension_image.read(donor)
        with extension_image.open_records(donor,donor_image) as native_target:
            module_flags=states.native_state(native_target[oid],oid)[3]
            for name,packed in streams.items():
                self.assertEqual(module_commit.source_text(native.inflate(packed)).replace('\r\n','\n'),
                                 module_commit.source_text(native_target[name]).replace('\r\n','\n'))

        state,=(node for node in xml[0].findall(states.Q+'InternalInfo/'+states.XR+'PropertyState')
                if node.findtext(states.XR+'Property')=='ManagerModule')
        start,end=xml_compare.element_spans(raw,xml,{state})[state]
        without_manager=raw[:start]+raw[end:]
        path.write_bytes(without_manager)
        with self.assertRaisesRegex(ValueError,'requires an Extended property state: .*ManagerModule'):
            extension_preparation.prepare(self.request())
        path.write_bytes(raw)

        self.base=donor
        self.folder=work/'edit'
        self.folder.mkdir()
        assets=path.with_suffix('')/'Ext'
        module=assets/'ObjectModule.bsl'
        previous=module.read_bytes()
        edited=previous.replace(b'"ObjectModule"',b'"ExchangeModule"')
        self.assertNotEqual(previous,edited)
        module.write_bytes(edited)
        result,_=self.prepare_and_plan(owners,names)
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[object_module],removed=[]))
        source=VersionIndex(FileStorage(self.folder/'repository-version.bin'))
        (_,previous_header,_,_),=iter_native(source,{oid},stream_filter=lambda *_:False)
        versions=stream_versions(previous_header[0])
        packet=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,header,_,streams),=iter_native(packet,{oid},partial_externals=True)
        self.assertEqual(set(streams),{object_module})
        self.assertEqual(module_commit.source_text(native.inflate(streams[object_module])).replace('\r\n','\n'),
                         module.read_text(encoding='utf-8-sig'))
        self.assertEqual(stream_versions(header[0])[manager_module],versions[manager_module])

        self.folder=work/'remove'
        self.folder.mkdir()
        module.write_bytes(previous)
        path.write_bytes(without_manager)
        (assets/'ManagerModule.bsl').unlink()
        result,_=self.prepare_and_plan(owners,names)
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[oid],removed=[manager_module]))
        packet=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,header,body,streams),=iter_native(packet,{oid},partial_externals=True)
        self.assertFalse(streams)
        self.assertEqual(stream_versions(header[0]),{object_module:versions[object_module]})
        prepared,_,prepared_binding,prepared_flags=states.native_state(native.inflate(body),oid)
        self.assertEqual(prepared_binding,binding)
        self.assertEqual(prepared_flags,flags|{states.STATE_IDS['ObjectModule']:'3'})
        self.assertEqual(list(prepared_flags),[key for key in module_flags if key!=states.STATE_IDS['ManagerModule']])
        self.assertEqual(native.render(prepared[0][slot]),attributes)

    def test_prepares_modules_of_adopted_http_and_web_services(self):
        import agent_cli
        import configuration_export
        import extension_property_states
        import module_commit
        import repository_metadata
        import xml_compare
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        seed=fixtures/'cfe_adopted_catalog_and_renamed_document_851.cfe'
        plain=fixtures/'cfe_adopted_service_modules_plain_851.cfe'
        active=fixtures/'cfe_adopted_service_modules_modules_851.cfe'
        http='b0337bb5-adfa-4bf8-853b-362fa243da00'
        services={
            http:('HTTPService','CRSAPI_HTTPService','97bcb64f-fc20-4a1a-884b-ad3668fa4c47'),
            '93d16705-7445-4db4-baae-441a707e7d36':('WebService','AddressedPing','6c53d397-bcd4-4125-a94f-cd9c4c9b5276'),
        }
        owners={oid:kind for oid,(kind,_,_) in services.items()}
        root=extension_image.read(seed).manifest.root_id
        streams=[oid+'.0' for oid in owners]
        service_records=[*owners,*streams]
        cases=(
            ('adopt',seed,active,{root:'Configuration'},
             dict(added=service_records,changed=[root],removed=[]),dict(created=owners,resource_cf=active)),
            ('enable',plain,active,owners,
             dict(added=streams,changed=owners,removed=[]),{}),
            ('edit',active,active,{http:owners[http]},
             dict(added=[],changed=[http+'.0'],removed=[]),{}),
            ('disable',active,plain,owners,
             dict(added=[],changed=owners,removed=streams),{}),
            ('unadopt',active,seed,{root:'Configuration',**owners},
             dict(added=[],changed=[root],removed=service_records),dict(removed=owners)),
        )
        for label,base,target,affected,delta,plan_options in cases:
            with self.subTest(case=label):
                self.folder=work/label
                self.folder.mkdir()
                self.base=base
                self.working=self.folder/'xml'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(base))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    extension_preparation.reverse_export(compiler,target,self.platform,self.working)
                names=self.extension_names()
                names.update({oid:name for oid,(_,name,_) in services.items()})

                http_declaration=self.working/'HTTPServices/CRSAPI_HTTPService.xml'
                if label=='edit':
                    bsl=http_declaration.with_suffix('')/'Ext/Module.bsl'
                    bsl.write_bytes(bsl.read_bytes()+b'\r\n')

                result,planned=self.prepare_and_plan(affected,names,**plan_options)
                self.assertEqual(result['plan']['native_records'],{key:sorted(records) for key,records in delta.items()})
                self.assertCountEqual(planned['plan']['capture_ids'],affected)
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                surviving=owners.keys() & storage.entries.keys()
                with extension_image.open_records(target,extension_image.read(target)) as expected:
                    for oid,meta,body,externals in iter_native(storage,surviving,partial_externals=True):
                        kind,name,base_id=services[oid]
                        body=native.inflate(body)
                        docs,_,binding,flags=extension_property_states.native_state(body,oid,name)
                        expected_docs=native.Parser(expected[oid].decode('utf-8-sig')).documents()
                        self.assertEqual([native.render(doc) for doc in docs],
                                         [native.render(doc) for doc in expected_docs])
                        if label in {'adopt','edit'}:
                            self.assertEqual(body,expected[oid])
                        self.assertEqual(native.metadata_relations(meta[0][14]),{root:1})
                        self.assertEqual(binding,base_id)
                        role=extension_property_states.STATE_IDS['Module']
                        self.assertEqual(flags.get(role),None if label=='disable' else '3')
                        key=oid+'.0'
                        versions=repository_metadata.stream_versions(meta[0])
                        if label=='disable':
                            self.assertEqual((versions,externals),({},{}))
                            continue
                        self.assertEqual(set(externals),{key})
                        self.assertEqual(versions,{key:hashlib.sha1(externals[key]).hexdigest()})
                        bsl=self.working/configuration_export.folder(kind)/name/'Ext/Module.bsl'
                        self.assertEqual(module_commit.source_text(native.inflate(externals[key])).replace('\r\n','\n'),
                                         bsl.read_text(encoding='utf-8-sig'))
                        if label=='adopt':
                            self.assertEqual(native.inflate(externals[key]),expected[key])

                if label=='enable':
                    raw=http_declaration.read_bytes()
                    xml=ET.fromstring(raw)
                    internal=xml[0].find(configuration_export.Q+'InternalInfo')
                    start,end=xml_compare.element_spans(raw,xml,{internal})[internal]
                    http_declaration.write_bytes(raw[:start]+b'<InternalInfo/>'+raw[end:])
                    self.folder=work/'missing-state'
                    self.folder.mkdir()
                    with self.assertRaisesRegex(agent_cli.CLIError,'requires an Extended property state: .*Module'):
                        self.prepare_and_plan(owners,names)

    def test_cli_prepares_form_and_module_together(self):
        from test_extension_repository_base import archive_for_cfe

        self.edit_form()
        module=self.working/next(iter(self.module.values()))
        module.write_bytes(module.read_bytes()+b'\r\n// CRS local CFE test\r\n')
        request=self.folder/'request.json'
        response=self.folder/'response.json'
        archive=self.folder/'repository-version.bin'
        archive_for_cfe(self.base,archive)
        request.write_text(json.dumps(dict(self.request(),base_version_storage=str(archive))),encoding='utf-8')
        subprocess.run([sys.executable,str(SERIALIZATION/'extension_preparation.py'),str(request),str(response)],check=True)
        result=json.loads(response.read_text(encoding='utf-8'))
        self.assertTrue(result['ok'],result)
        self.assertEqual(result['native_records'],dict(added=[],removed=[],changed=sorted(self.form.keys()|self.module.keys())))
        for key,path in (self.form|self.module).items():
            self.assertIn(path,result['record_outputs'][key])
        self.assertEqual(result['output_sha256'],resource_limits.file_digest(self.output))
        self.assertEqual(extension_image.read(self.output).manifest.identity,extension_image.read(self.base).manifest.identity)
        base=result['repository_base']
        self.assertEqual(base['archive_sha256'],resource_limits.file_digest(archive))
        self.assertEqual(base['affected_records'].keys(),self.form.keys()|self.module.keys())
        self.assertTrue(all(key.partition('.')[0]==record['object_id']
                            for key,record in base['affected_records'].items()))
        old=self.output.read_bytes()
        with self.assertRaisesRegex(ValueError,'already exists'):
            extension_preparation.prepare(self.request())
        self.assertEqual(self.output.read_bytes(),old)

    def test_extension_preserves_conditional_binding_with_a_module_edit(self):
        self.verify_conditional_binding_with_module_edit('native_form_boolean_appearance.json', b'true', b'false')

    def table_form_record(self):
        import zlib

        fixture = Path(__file__).with_name('fixtures')/'native_form_portable_appearance.json'
        sample = json.loads(fixture.read_bytes())
        return zlib.decompress(base64.b64decode(sample['without_rules_zlib_base64']))

    def seed_implicit_panels(self):
        import form_layout_properties as properties
        import legacy_form_visual_export as legacy
        import native_form_reader

        key, = self.form
        raw = self.table_form_record()
        bundle = native_form_reader.bundle(raw)
        visual = bundle[1]
        _,slots = properties.root_trailer_slots(visual)
        templates = legacy.implicit_records()
        for offset,panel in reversed(list(zip(slots,(*templates['root_bars'],templates['fab_bar'])))):
            self.assertEqual(native.render(visual[offset]),'0')
            visual[offset:offset+1] = [native.atom(1),native.Parser(panel).documents()[0]]
        with_panels = native.text_bytes([bundle])
        seeded = self.folder/'with-panels.cfe'
        image = extension_image.read(self.base)
        extension_image.restore_packed(self.base,image,self.base,image,set(),seeded,replacements={key:with_panels})
        self.base = seeded
        self.working = self.folder/'panel-source'
        options = dict(compiler=dict(backend='ibcmd',executable=EXE))
        with ibcmd_backend.Compiler(options,base_free=True) as compiler:
            with self.assertRaises(ibcmd_backend.CompilationRejected) as rejected:
                compiler.export_extension(seeded,self.folder/'panel-stock',self.platform)
            rows = rejected.exception.report['export']['storage']['entries']
            row, = (row for row in rows if row['logical_key']==key)
            self.assertIn('form root trailer is unsupported',row['message'])
            _, report = extension_preparation.reverse_export(compiler,seeded,self.platform,self.working)
        self.assertEqual(report['recovered_form_panels'],self.form)
        return key,with_panels

    def test_extension_preserves_empty_implicit_form_panels(self):
        self.verify_extension_form_with_implicit_panels()

    def test_extension_prepares_projected_form_and_composite_constant_together(self):
        case,self.base,_,_=self.extension_composite_constant()
        self.verify_extension_form_with_implicit_panels(constant_case=case)

    def test_extension_prepares_projected_form_and_help_together(self):
        self.versioned_source()
        self.write_form_help(self.working/next(iter(self.form.values())))
        source=self.folder/'with-help.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base=source
        self.verify_extension_form_with_implicit_panels(edit_help=True)

    def verify_extension_form_with_implicit_panels(self, *, constant_case=None, edit_help=False):
        from external_data import VersionIndex, iter_native
        import legacy_form_visual_export as legacy
        import metadata_type_references
        from native_object_reader import declaration_type_pattern
        from native_storage_file import FileStorage

        key,with_panels = self.seed_implicit_panels()
        proof = legacy.project_implicit_panels(with_panels)
        self.assertEqual(len(proof.panels),3)
        self.assertEqual(proof.restore(proof.stream),with_panels)
        custom = with_panels.replace('ФормаВерхняяКоманднаяПанель'.encode(),b'CustomCommandBar',1)
        self.assertNotEqual(custom,with_panels)
        self.assertIsNone(legacy.project_implicit_panels(custom))
        layout = self.working/self.form[key]
        desired,count = re.subn(rb'<AutoCommandBar name="FormCommandBar"',
                                b'<AutoTitle>false</AutoTitle>\n\t<AutoCommandBar name="FormCommandBar"',
                                layout.read_bytes(),count=1)
        self.assertEqual(count,1)
        layout.write_bytes(desired)
        oid = key.removesuffix('.0')
        owners = {oid:'CommonForm'}
        changed = [key]
        relations = {}
        if edit_help:
            page=layout.parent/'Help/ru.html'
            page.write_bytes(page.read_bytes().replace(b'First help page',b'Updated help page'))
            changed.append(oid+'.1')
        if constant_case is not None:
            constant,root,defined = (constant_case[name] for name in ('constant','root','defined'))
            path = self.working/'Constants'/constant_case['constant_path'].name
            boolean = b'<v8:Type>xs:boolean</v8:Type>'
            string = (b'<v8:Type>xs:string</v8:Type>\r\n\t\t\t\t<v8:StringQualifiers>\r\n\t\t\t\t\t'
                      b'<v8:Length>9</v8:Length>\r\n\t\t\t\t\t<v8:AllowedLength>Fixed</v8:AllowedLength>'
                      b'\r\n\t\t\t\t</v8:StringQualifiers>')
            raw,count = re.subn(re.escape(boolean),string,path.read_bytes(),count=1)
            self.assertEqual(count,1)
            path.write_bytes(raw)
            owners[constant] = 'Constant'
            changed.append(constant)
            relations[constant] = {root:1,defined:0}

        result = extension_preparation.prepare(self.request())
        self.assertEqual(result['native_records'],dict(added=[],removed=[],changed=sorted(changed)))
        image = extension_image.read(self.output)
        with extension_image.open_records(self.output,image) as records:
            actual = legacy.project_implicit_panels(records[key])
        self.assertEqual(actual.panels,proof.panels)
        prepared,planned = self.prepare_and_plan(owners,self.extension_names(),incoming=relations,relations=relations)
        self.assertEqual(prepared['plan']['native_records'],result['native_records'])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)
        index = VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,_,streams), = iter_native(index,{oid})
        packed = legacy.project_implicit_panels(native.inflate(streams[key]))
        self.assertEqual(packed.panels,proof.panels)
        if edit_help:
            import export_coverage
            import xml_compare

            fields,=native.Parser(native.inflate(streams[oid+'.1']).decode('utf-8-sig')).documents()
            pages,attachments=export_coverage.help_slots(fields)
            self.assertEqual(set(pages),{'ru'})
            self.assertEqual(set(attachments),{'example.bin'})
            updated_page=export_coverage.help_payload(fields[pages['ru']])
            self.assertTrue(xml_compare.file_equal(page.relative_to(self.working).as_posix(),page.read_bytes(),updated_page))
            self.assertEqual(export_coverage.help_payload(fields[attachments['example.bin']]),b'\x00\xffhelp attachment')
        if constant_case is not None:
            (_,_,packed,_), = iter_native(index,{constant},stream_filter=lambda *_:False)
            documents = native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
            pattern = declaration_type_pattern(documents,constant,'Constant')
            self.assertEqual(metadata_type_references.type_ids(pattern),{'01010101-a63a-4b80-8101-7c84db010101'})
            self.assertIn('{"S",9,0}',[native.render(arm) for arm in pattern[1:]])

    def remove_projected_common_form(self):
        key,_ = self.seed_implicit_panels()
        root = extension_image.read(self.base).manifest.root_id
        oid = key.removesuffix('.0')
        names = self.extension_names()
        config = self.working/'Configuration.xml'
        registration = f'<CommonForm>{names[oid]}</CommonForm>'.encode()
        updated,count = re.subn(rb'(?m)^[\t ]*'+re.escape(registration)+rb'\r?\n',b'',config.read_bytes(),count=1)
        self.assertEqual(count,1)
        config.write_bytes(updated)
        declaration = self.working/'CommonForms'/(names[oid]+'.xml')
        declaration.unlink()
        shutil.rmtree(declaration.with_suffix(''))
        return root,oid,names

    def test_extension_removes_projected_common_form(self):
        root,oid,names = self.remove_projected_common_form()
        result,planned = self.prepare_and_plan({root:'Configuration',oid:'CommonForm'},names,removed={oid})
        plan = result['plan']
        self.assertEqual(plan['removed_ids'],[oid])
        self.assertEqual(plan['native_records'],dict(added=[],removed=[oid,oid+'.0'],changed=[root]))
        self.assertCountEqual(planned['plan']['capture_ids'],[root,oid])

    def test_extension_removal_of_projected_form_checks_incoming_references(self):
        from agent_cli import CLIError

        root,oid,names = self.remove_projected_common_form()
        module = next(iter(self.module)).removesuffix('.0')
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan({root:'Configuration',oid:'CommonForm'},names,removed={oid},incoming={module:{oid:0}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def rename_projected_common_form(self, *, change_layout=False):
        self.seed_implicit_panels()
        return self.rename_common_form(change_layout=change_layout)

    def rename_common_form(self, *, change_layout=False):
        key, = self.form
        oid = key.removesuffix('.0')
        names = self.extension_names()
        old,new = names[oid],'PanelFormRenamed'
        config = self.working/'Configuration.xml'
        registration = f'<CommonForm>{old}</CommonForm>'.encode()
        raw = config.read_bytes()
        self.assertEqual(raw.count(registration),1)
        config.write_bytes(raw.replace(registration,f'<CommonForm>{new}</CommonForm>'.encode()))
        declaration = self.working/'CommonForms'/(old+'.xml')
        raw = declaration.read_bytes().replace(f'<Name>{old}</Name>'.encode(),f'<Name>{new}</Name>'.encode())
        target = declaration.with_name(new+'.xml')
        declaration.rename(target)
        target.write_bytes(raw)
        declaration.with_suffix('').rename(target.with_suffix(''))
        if change_layout:
            form = target.with_suffix('')/'Ext/Form.xml'
            raw,count = re.subn(rb'<AutoCommandBar name="FormCommandBar"',
                                b'<AutoTitle>false</AutoTitle>\n\t<AutoCommandBar name="FormCommandBar"',
                                form.read_bytes(),count=1)
            self.assertEqual(count,1)
            form.write_bytes(raw)
        return oid,old,new,names

    def test_extension_renames_projected_common_form_without_rewriting_stream(self):
        oid,old,new,names = self.rename_projected_common_form()
        result,_ = self.prepare_and_plan({oid:'CommonForm'},names,renamed={oid:new})
        plan = result['plan']
        self.assertEqual(plan['changed_ids'],[oid])
        self.assertEqual(plan['native_records'],dict(added=[],removed=[],changed=[oid]))
        self.assertEqual(plan['renamed_forms'][oid]['old_name'],old)
        self.assertEqual(plan['renamed_forms'][oid]['name'],new)

    def test_extension_renames_projected_common_form_and_edits_layout(self):
        from external_data import VersionIndex, iter_native
        import legacy_form_visual_export as legacy
        from native_storage_file import FileStorage

        oid,_,new,names = self.rename_projected_common_form(change_layout=True)
        key = oid+'.0'
        before = extension_image.read(self.base)
        with extension_image.open_records(self.base,before) as records:
            original = legacy.project_implicit_panels(records[key])
        result,_ = self.prepare_and_plan({oid:'CommonForm'},names,renamed={oid:new})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[oid,key]))
        self.assertEqual(result['plan']['renamed_forms'][oid]['name'],new)
        index = VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,_,streams), = iter_native(index,{oid})
        updated = legacy.project_implicit_panels(native.inflate(streams[key]))
        self.assertEqual(updated.panels,original.panels)

    def rename_default_report_form(self, *, change_layout=False):
        self.versioned_source()
        name,owner = self.add_form_owner(kind='Report')
        declaration = self.working/'Reports'/(name+'.xml')
        oid,form = self.add_owned_form(declaration)
        names = self.extension_names()
        initial = self.folder/'with-default-form.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(initial)))
        self.base = initial
        old,new = form.stem,'NestedFormRenamed'
        raw = declaration.read_bytes()
        self.assertEqual(raw.count(old.encode()),2)
        declaration.write_bytes(raw.replace(old.encode(),new.encode()))
        rename = form.with_name(new+'.xml')
        form.rename(rename)
        rename.write_bytes(rename.read_bytes().replace(f'<Name>{old}</Name>'.encode(),f'<Name>{new}</Name>'.encode()))
        form.with_suffix('').rename(rename.with_suffix(''))
        if change_layout:
            layout = rename.with_suffix('')/'Ext/Form.xml'
            raw = layout.read_bytes()
            self.assertIn(b'<CommandBarLocation>Bottom',raw)
            self.assertIn(b'<ShowCommandBar>true',raw)
            raw = raw.replace(b'<CommandBarLocation>Bottom',b'<CommandBarLocation>None',1)
            raw = raw.replace(b'<ShowCommandBar>true',b'<ShowCommandBar>false',1)
            layout.write_bytes(raw)
        return oid,owner,new,names

    def test_extension_renames_default_report_form_without_rewriting_owner_or_stream(self):
        oid,owner,new,names = self.rename_default_report_form()
        result,_ = self.prepare_and_plan({oid:'ReportForm'},names,renamed={oid:new})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[oid]))
        self.assertEqual(result['plan']['changed_ids'],[oid])
        self.assertEqual(result['plan']['renamed_forms'][oid]['owner_path'],f'Reports/{names[owner]}.xml')

    def test_extension_renames_default_report_form_and_edits_layout(self):
        oid,_,new,names = self.rename_default_report_form(change_layout=True)
        result,_ = self.prepare_and_plan({oid:'ReportForm'},names,renamed={oid:new})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[oid,oid+'.0']))
        self.assertEqual(result['plan']['changed_ids'],[oid])

    def rename_extension_report_with_form(self):
        self.versioned_source()
        name,owner = self.add_form_owner(kind='Report')
        declaration = self.working/'Reports'/(name+'.xml')
        form,_ = self.add_owned_form(declaration)
        names = self.extension_names()
        seeded = self.folder/'with-report-form.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base = seeded
        path = self.rename_extension_root_declaration(declaration,'RenamedReportOwner')
        return owner,form,names,path

    def rename_extension_root_declaration(self, declaration, renamed):
        return self.rename_extension_declaration(self.working/'Configuration.xml',declaration,renamed)

    def rename_extension_declaration(self, owner, declaration, renamed):
        name = declaration.stem
        owner.write_bytes(owner.read_bytes().replace(name.encode(),renamed.encode()))
        path = declaration.with_name(renamed+'.xml')
        declaration.rename(path)
        path.write_bytes(path.read_bytes().replace(name.encode(),renamed.encode()))
        companions = declaration.with_suffix('')
        if companions.is_dir():
            companions.rename(path.with_suffix(''))
        return path

    def test_compiles_extension_report_rename_preserving_default_form_records(self):
        import extension_lifecycle
        import native_form_roles

        owner,form,names,path = self.rename_extension_report_with_form()
        source = extension_image.read(self.base)
        stream = owner+'.2'
        for edit_module in (False,True):
            with self.subTest(edit_module=edit_module):
                if edit_module:
                    module = path.with_suffix('')/'Ext/ManagerModule.bsl'
                    module.write_bytes(module.read_bytes()+b'\r\n// CRS owner rename regression\r\n')
                output = self.folder/f'renamed-{edit_module}.cfe'
                result = extension_preparation.prepare(dict(self.request(),output_cfe=str(output)))
                changed = [owner,stream] if edit_module else [owner]
                self.assertEqual(result['native_records'],dict(added=[],removed=[],changed=changed))
                rename = result['renamed_declarations'][owner]
                self.assertEqual((rename['old_path'],rename['path']),
                                 (f'Reports/{names[owner]}.xml',f'Reports/{path.stem}.xml'))
                self.assertNotIn('renamed_forms',result)
                compiled = extension_image.read(output)
                for key in source.records.keys()-set(changed):
                    self.assertEqual(source.records[key],compiled.records[key])
                with extension_image.open_records(output,compiled) as records:
                    body = native.Parser(records[owner].decode('utf-8-sig')).documents()
                role = next(iter(native_form_roles.profiles()['Report']['properties']))
                self.assertEqual(extension_lifecycle.read_form_roles(owner,'Report',body,[role],self.platform),{role:form})

    def assert_extension_report_rename_packet(self, *, edit_module=False, edit_form=False, rename_form=False):
        owner,form,names,path = self.rename_extension_report_with_form()
        owners = {owner:'Report'}
        renames = {owner:path.stem}
        changed = [owner]
        if edit_module:
            module = path.with_suffix('')/'Ext/ManagerModule.bsl'
            module.write_bytes(module.read_bytes()+b'\r\n// CRS owner rename regression\r\n')
            changed.append(owner+'.2')
        if edit_form:
            layout = path.with_suffix('')/'Forms'/names[form]/'Ext/Form.xml'
            raw = layout.read_bytes()
            self.assertIn(b'<ShowCommandBar>true',raw)
            self.assertIn(b'<CommandBarLocation>Bottom',raw)
            layout.write_bytes(raw.replace(b'<ShowCommandBar>true',b'<ShowCommandBar>false',1)
                               .replace(b'<CommandBarLocation>Bottom',b'<CommandBarLocation>None',1))
            owners[form] = 'ReportForm'
            changed.append(form+'.0')
        if rename_form:
            old,new = names[form],'RenamedNestedForm'
            form_file = path.with_suffix('')/'Forms'/(old+'.xml')
            new_file = form_file.with_name(new+'.xml')
            form_file.rename(new_file)
            new_file.write_bytes(new_file.read_bytes().replace(old.encode(),new.encode()))
            form_file.with_suffix('').rename(new_file.with_suffix(''))
            path.write_bytes(path.read_bytes().replace(old.encode(),new.encode()))
            owners[form] = 'ReportForm'
            renames[form] = new
            changed.append(form)
        result,planned = self.prepare_and_plan(owners,names,renamed=renames)
        plan = result['plan']
        self.assertEqual(plan['native_records'],dict(added=[],removed=[],changed=sorted(changed)))
        self.assertCountEqual(plan['changed_ids'],owners)
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_prepares_extension_report_rename_preserving_default_form_records(self):
        self.assert_extension_report_rename_packet()

    def test_prepares_extension_report_rename_with_module_edit(self):
        self.assert_extension_report_rename_packet(edit_module=True)

    def test_prepares_extension_report_rename_with_form_edit(self):
        self.assert_extension_report_rename_packet(edit_form=True)

    def test_prepares_extension_report_and_nested_form_renames(self):
        self.assert_extension_report_rename_packet(rename_form=True)

    def test_prepares_extension_report_rename_and_replaces_its_default_form(self):
        owner,old,names,path = self.rename_extension_report_with_form()
        form = path.with_suffix('')/'Forms'/(names[old]+'.xml')
        _,new = self.replace_extension_declaration_identity(form)
        names[new] = names[old]
        root = extension_image.read(self.base).manifest.root_id
        result,_ = self.prepare_and_plan({owner:'Report',old:'ReportForm'},names,renamed={owner:path.stem},
                                         created={new},removed={old},
                                         relations={owner:{root:1,new:1},new:{owner:1}})
        self.assertEqual(result['plan']['replaced_forms'],{old:new})
        self.assertEqual(result['plan']['native_records'],dict(added=[new,new+'.0'],removed=[old,old+'.0'],changed=[owner]))

    def test_prepares_extension_document_rename_preserving_default_form_records(self):
        import extension_lifecycle
        from external_data import VersionIndex, iter_native
        from native_storage_file import FileStorage

        _,branches = self.add_catalog_and_document(form_kinds=('Document',))
        owner,form,declaration = branches['Document']
        names = self.extension_names()
        seeded = self.folder/'with-document-form.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base = seeded
        path = self.rename_extension_root_declaration(declaration,'RenamedDocumentOwner')
        result,_ = self.prepare_and_plan({owner:'Document'},names,renamed={owner:path.stem})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[owner]))
        payload = VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,packed,streams), = iter_native(payload,{owner},partial_externals=True)
        self.assertFalse(streams)
        body = native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
        role = 'DefaultObjectForm'
        self.assertEqual(extension_lifecycle.read_form_roles(owner,'Document',body,[role],self.platform),{role:form})

    def replace_extension_declaration_identity(self, declaration):
        old = ET.parse(declaration).getroot()[0].get('uuid')
        new = str(uuid.uuid4())
        raw = declaration.read_bytes()
        self.assertEqual(raw.count(old.encode()),1)
        declaration.write_bytes(raw.replace(old.encode(),new.encode()))
        return old,new

    def renew_extension_owner_identity(self, declaration):
        old,new=self.replace_extension_declaration_identity(declaration)
        raw=declaration.read_bytes()
        definition=ET.fromstring(raw)[0]
        for node in definition.iter():
            if node.tag.endswith(('}TypeId','}ValueId')):
                raw=raw.replace(node.text.encode(),str(uuid.uuid4()).encode())
            if node is not definition and 'uuid' in node.attrib:
                raw=raw.replace(node.get('uuid').encode(),str(uuid.uuid4()).encode())
        declaration.write_bytes(raw)
        return old,new

    def replace_projected_common_form(self):
        key,_ = self.seed_implicit_panels()
        root = extension_image.read(self.base).manifest.root_id
        names = self.extension_names()
        declaration = self.working/'CommonForms'/(names[key.removesuffix('.0')]+'.xml')
        old,new = self.replace_extension_declaration_identity(declaration)
        names[new] = names[old]
        return root,old,new,names

    def test_extension_replaces_projected_common_form_at_the_same_name(self):
        root,old,new,names = self.replace_projected_common_form()
        result,_ = self.prepare_and_plan({root:'Configuration',old:'CommonForm'},names,created={new},removed={old})
        plan = result['plan']
        self.assertEqual(plan['replaced_forms'],{old:new})
        self.assertEqual(plan['native_records'],dict(added=[new,new+'.0'],removed=[old,old+'.0'],changed=[root]))
        self.assertEqual(plan['new_ids'],[new])
        self.assertEqual(plan['removed_ids'],[old])

    def replace_default_report_form(self):
        self.versioned_source()
        root = extension_image.read(self.base).manifest.root_id
        name,owner = self.add_form_owner(kind='Report')
        declaration = self.working/'Reports'/(name+'.xml')
        _,form = self.add_owned_form(declaration)
        names = self.extension_names()
        initial = self.folder/'with-report-form.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(initial)))
        self.base = initial
        old,new = self.replace_extension_declaration_identity(form)
        names[new] = names[old]
        return root,owner,old,new,names

    def test_extension_replaces_default_report_form_at_the_same_name(self):
        from external_data import VersionIndex, iter_native
        import extension_lifecycle
        import native_form_roles
        from native_storage_file import FileStorage

        root,owner,old,new,names = self.replace_default_report_form()
        result,_ = self.prepare_and_plan({owner:'Report',old:'ReportForm'},names,created={new},removed={old},
                                         relations={owner:{root:1,new:1},new:{owner:1}})
        plan = result['plan']
        self.assertEqual(plan['replaced_forms'],{old:new})
        self.assertEqual(plan['native_records'],dict(added=[new,new+'.0'],removed=[old,old+'.0'],changed=[owner]))
        payload = VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,packed,streams), = iter_native(payload,{owner},partial_externals=True)
        self.assertFalse(streams)
        body = native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
        role = next(iter(native_form_roles.profiles()['Report']['properties']))
        self.assertEqual(extension_lifecycle.read_form_roles(owner,'Report',body,[role],self.platform),{role:new})

    def test_extension_renames_one_form_and_replaces_another_in_one_packet(self):
        root,owner,old,new,names = self.replace_default_report_form()
        common,_,name,_ = self.rename_common_form()
        owners = {common:'CommonForm',owner:'Report',old:'ReportForm'}
        result,_ = self.prepare_and_plan(owners,names,created={new},removed={old},renamed={common:name},
                                         relations={owner:{root:1,new:1},new:{owner:1}})
        plan = result['plan']
        self.assertEqual(plan['replaced_forms'],{old:new})
        self.assertEqual(plan['native_records'],dict(added=[new,new+'.0'],removed=[old,old+'.0'],changed=sorted([owner,common])))

    def test_extension_form_replacement_refuses_retained_incoming_reference(self):
        from agent_cli import CLIError

        root,old,new,names = self.replace_projected_common_form()
        module = next(iter(self.module)).removesuffix('.0')
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan({root:'Configuration',old:'CommonForm'},names,created={new},removed={old},
                                  incoming={module:{old:0}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def test_extension_sets_and_clears_measured_form_properties(self):
        from external_data import VersionIndex, iter_native
        import form_layout_properties as properties
        from native_storage_file import FileStorage
        import xml_compare

        key, = self.form
        raw = self.table_form_record()
        seeded = self.folder/'with-table.cfe'
        image = extension_image.read(self.base)
        extension_image.restore_packed(self.base,image,self.base,image,set(),seeded,replacements={key:raw})
        self.base = seeded
        self.working = self.folder/'table-source'
        options = dict(compiler=dict(backend='ibcmd',executable=EXE))
        with ibcmd_backend.Compiler(options,base_free=True) as compiler:
            extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
        layout = self.working/self.form[key]
        desired = properties.edit_properties(layout.read_bytes(),{
            (None,properties.TITLE):'Top',(('1','OptionRows'),properties.REQUIRED):'false',
        })
        desired,count = re.subn(rb'<AutoCommandBar name="FormCommandBar"',
                               b'<AutoTitle>false</AutoTitle>\n\t<AutoCommandBar name="FormCommandBar"',desired,count=1)
        self.assertEqual(count,1)
        layout.write_bytes(desired)

        for label,native_codes in [('set',('3','0')),('clear',('0','2'))]:
            with self.subTest(operation=label):
                result = extension_preparation.prepare(self.request())
                self.assertEqual(result['native_records'],dict(added=[],removed=[],changed=[key]))
                image = extension_image.read(self.output)
                with extension_image.open_records(self.output,image) as records:
                    codes = tuple(native.render(slot) for slot,_ in properties.slots(records[key],strict=True).values())
                self.assertEqual(codes,native_codes)
                with ibcmd_backend.Compiler(options,base_free=True) as compiler:
                    actual,_ = extension_preparation.reverse_export(compiler,self.output,self.platform,self.folder/label)
                self.assertTrue(xml_compare.file_equal(self.form[key],desired,actual[self.form[key]]))
                if label=='set':
                    oid = key.removesuffix('.0')
                    prepared,_ = self.prepare_and_plan({oid:'CommonForm'},self.extension_names())
                    self.assertEqual(prepared['plan']['native_records'],result['native_records'])
                    index = VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                    (_,_,_,streams), = iter_native(index,{oid})
                    packed = properties.slots(native.inflate(streams[key]),strict=True)
                    self.assertEqual(tuple(native.render(slot) for slot,_ in packed.values()),native_codes)
                self.base = self.output
                self.output = self.folder/'cleared.cfe'
                if label=='set':
                    desired = properties.edit_properties(desired,dict.fromkeys(properties.explicit_properties(desired)))
                    layout.write_bytes(desired)

    def test_extension_recovers_account_type_rule_and_prepares_it_with_a_module_edit(self):
        self.verify_conditional_binding_with_module_edit('native_form_account_type_appearance.json',
                                                         b'ActivePassive', b'Passive', stock_failure=True)

    def test_extension_prepares_account_type_rule_with_the_same_forms_module(self):
        self.verify_conditional_binding_with_module_edit('native_form_account_type_appearance.json',
                                                         b'ActivePassive', b'Passive', stock_failure=True,
                                                         embedded_module=True)

    def test_extension_prepares_grouped_conditional_appearance(self):
        self.verify_conditional_binding_with_module_edit('native_form_grouped_appearance.json',
                                                         b'ActivePassive', b'Passive', stock_failure=True,
                                                         embedded_module=True, additional_operands=((b'true',b'false'),))

    def test_extension_prepares_restructured_conditional_appearance(self):
        self.verify_conditional_binding_with_module_edit('native_form_grouped_appearance.json',
                                                         stock_failure=True, embedded_module=True,
                                                         structure_variant='regrouped')

    def test_extension_prepares_first_conditional_appearance(self):
        self.verify_conditional_binding_with_module_edit('native_first_form_appearance.json',
                                                         embedded_module=True, layout_edit=True,
                                                         structure_variant='typed')

    def test_extension_prepares_rule_for_compiled_form_attribute(self):
        self.verify_conditional_binding_with_module_edit('native_first_form_appearance.json',
                                                         embedded_module=True, layout_edit=True,
                                                         structure_variant='typed', compiled_field='EnabledRule')

    def test_extension_prepares_rule_for_compiled_value_table_column(self):
        self.verify_conditional_binding_with_module_edit('native_first_form_appearance.json',
                                                         embedded_module=True, layout_edit=True,
                                                         structure_variant='column', compiled_field='Options.Flag')

    def test_extension_prepares_typed_conditional_appearance(self):
        self.verify_conditional_binding_with_module_edit('native_form_scalar_appearance.json',
                                                         embedded_module=True, layout_edit=True,
                                                         structure_variant='additional')

    def test_extension_prepares_portable_appearance_parameters(self):
        self.verify_conditional_binding_with_module_edit('native_form_portable_appearance.json',
                                                         embedded_module=True, layout_edit=True,
                                                         structure_variant='styles')

    def test_extension_retargets_conditional_style_color(self):
        import zlib

        import external_dependencies
        import form_conditional_appearance as conditional
        import xml_compare
        from external_data import VersionIndex, iter_native
        from native_storage_file import FileStorage

        metadata = json.loads((Path(__file__).with_name('fixtures')/'native_form_style_appearance.json').read_text(encoding='utf-8'))
        style_files = {'StyleItems/'+name+'.xml':zlib.decompress(base64.b64decode(raw))
                       for name,raw in metadata['styles'].items()}
        styles = conditional.style_colors(style_files)
        by_name = {name:oid for oid,name in styles.items()}
        old,new = (by_name[name] for name in ('CRSRuleColorOne','CRSRuleColorTwo'))
        self.versioned_source()
        for path,raw in style_files.items():
            target = self.working/path
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(raw)
            self.register_extension_child(self.working/'Configuration.xml','StyleItem',target.stem)
        with_styles = self.folder/'with-style-items.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(with_styles)))
        key, = self.form
        oid = key.removesuffix('.0')
        original = zlib.decompress(base64.b64decode(metadata['streams']['style-one']))
        target = zlib.decompress(base64.b64decode(metadata['streams']['style-two']))
        image = extension_image.read(with_styles)
        seeded = self.folder/'with-native-style-rule.cfe'
        extension_image.restore_packed(with_styles,image,with_styles,image,set(),seeded,replacements={key:original})
        self.base = seeded
        self.working = self.folder/'conditional-style-xml'
        with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd',executable=EXE,base_cf=str(seeded)))) as compiler:
            extension_preparation.reverse_export(compiler,seeded,self.platform,self.working)
        layout = self.working/self.form[key]
        baseline = layout.read_bytes()
        self.assertIn(b'style:CRSRuleColorOne',baseline)
        desired = conditional.restore(conditional.project_xml(baseline),conditional.project(target),styles=styles)
        layout.write_bytes(desired)
        result,_ = self.prepare_and_plan({oid:'CommonForm'},self.extension_names(),incoming={oid:{old:0}},
                                         relations={oid:{image.manifest.root_id:1,new:0}})
        self.assertEqual(result['plan']['preserved_form_appearance_bindings'],[key])
        index = VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,_,streams), = iter_native(index,{oid})
        compiled = native.inflate(streams[key])
        self.assertEqual(external_dependencies.form_ids(compiled)&styles.keys(),{new})
        block,settings,scopes,_ = conditional.inspect(compiled)
        expected,expected_settings,expected_scopes,_ = conditional.inspect(target)
        self.assertEqual(list(map(native.render,block[:-1])),list(map(native.render,expected[:-1])))
        self.assertEqual(xml_compare.canonical(settings,scopes),xml_compare.canonical(expected_settings,expected_scopes))

    def test_extension_combines_verified_rules_with_the_compiled_form_layout(self):
        self.verify_conditional_binding_with_module_edit('native_form_account_type_appearance.json',
                                                         b'ActivePassive', b'Passive', stock_failure=True,
                                                         embedded_module=True, layout_edit=True)

    def verify_conditional_binding_with_module_edit(self, fixture_name, before_value=None, target_value=None, *,
                                                    stock_failure=False, embedded_module=False, layout_edit=False,
                                                    additional_operands=(), structure_variant=None, compiled_field=None):
        import zlib

        import export_coverage
        import form_conditional_appearance as conditional
        from external_data import VersionIndex, iter_native
        from native_storage_file import FileStorage

        key, = self.form
        fixture = Path(__file__).with_name('fixtures') / fixture_name
        metadata = json.loads(fixture.read_text(encoding='utf-8'))
        source_key = {'EnabledRule':'compiled_source_zlib_base64','Options.Flag':'column_source_zlib_base64'}.get(
            compiled_field,'record_zlib_base64')
        raw = zlib.decompress(base64.b64decode(metadata[source_key]))
        seeded = self.folder / 'with-form-appearance.cfe'
        before = extension_image.read(self.base)
        extension_image.restore_packed(self.base, before, self.base, before, set(), seeded, replacements={key: raw})
        self.base = seeded
        self.working = self.folder / 'appearance-xml'
        with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd',executable=EXE,base_cf=str(seeded)))) as compiler:
            if stock_failure:
                with self.assertRaises(ibcmd_backend.CompilationRejected):
                    compiler.export_extension(seeded,self.folder/'stock-appearance-xml',self.platform)
            _, report = extension_preparation.reverse_export(compiler,seeded,self.platform,self.working)
            self.assertEqual(report.get('recovered_form_appearance',{}), self.form if stock_failure else {})
        layout = self.working / self.form[key]
        source = layout.read_bytes()
        target = source
        expected_structure = None
        if structure_variant is not None:
            import xml_compare

            def rules_proof(raw):
                block, settings, scopes, _ = conditional.inspect(raw)
                return list(map(native.render,block[:-1])), xml_compare.canonical(settings,scopes)

            projected = zlib.decompress(base64.b64decode(metadata['compiled_projected_xml_zlib_base64'])) if compiled_field else conditional.project_xml(source)
            variants = {'column':metadata['column_target_zlib_base64']} if compiled_field=='Options.Flag' else metadata['structure_variants']
            for name, encoded in variants.items():
                with self.subTest(structure=name):
                    native_witness = zlib.decompress(base64.b64decode(encoded))
                    requested = conditional.restore(projected,conditional.project(native_witness))
                    if compiled_field:
                        edit = conditional.prepare_layout_change(self.form[key],raw,source,requested)
                        edited = edit.restore(conditional.compiler_base(native_witness))
                    else:
                        edited = conditional.edit_rules(raw,source,requested)
                    self.assertEqual(rules_proof(edited),rules_proof(native_witness))
                    if name==structure_variant:
                        target = requested
                        expected_structure = native_witness
            self.assertIsNotNone(expected_structure)
        operands = ((before_value,target_value),*additional_operands) if before_value is not None else ()
        for before, after in operands:
            pattern = rb'(<(?:\w+:)?right[^>]*>)'+re.escape(before)+rb'(</(?:\w+:)?right>)'
            target, count = re.subn(pattern, lambda match: match[1]+after+match[2], target)
            self.assertEqual(count, 1)
        if layout_edit:
            import form_layout_properties as properties
            from test_legacy_form_visual_export import add_form_parameter_and_command

            target = properties.edit_properties(target,{
                (None,properties.TITLE):'Top',(('1','OptionRows'),properties.REQUIRED):'false',
            })
            target, count = re.subn(rb'<AutoCommandBar name="FormCommandBar"',
                                    b'<AutoTitle>false</AutoTitle>\n\t<AutoCommandBar name="FormCommandBar"',
                                    target, count=1)
            self.assertEqual(count, 1)
            ids = [int(node.get('id')) for node in ET.fromstring(target).findall('{*}Attributes/{*}Attribute')]
            number = str(max(ids,default=0)+1).encode('ascii')
            attribute = (b'\t<Attribute name="ExtraFlag" id="'+number+b'">\n\t\t\t<Type>\n'
                         b'\t\t\t\t<v8:Type>xs:boolean</v8:Type>\n\t\t\t</Type>\n\t\t</Attribute>\n\t')
            target, count = re.subn(rb'<(?:\w+:)?ConditionalAppearance\b',
                                    lambda match: attribute+match[0], target, count=1)
            self.assertEqual(count, 1)
            target = add_form_parameter_and_command(target)
        layout.write_bytes(target)
        oid = key.removesuffix('.0')
        owners = {oid: 'CommonForm'}
        names = {oid: ET.parse(self.working / (self.form[key].split('/Ext/')[0]+'.xml')).findtext('.//{*}Properties/{*}Name')}
        changed = {key}
        if embedded_module:
            module = layout.with_suffix('') / 'Module.bsl'
            module.parent.mkdir(exist_ok=True)
        else:
            module_key, = self.module
            module_name = self.module[module_key]
            module_id = module_key.removesuffix('.0')
            owners[module_id] = 'CommonModule'
            names[module_id] = ET.parse(self.working / (module_name.split('/Ext/')[0]+'.xml')).findtext('.//{*}Properties/{*}Name')
            changed.add(module_key)
            module = self.working / module_name
        previous_bsl = module.read_bytes() if module.is_file() else b''
        module.write_bytes(previous_bsl + b'\r\n// Synthetic module edit\r\n')

        result, _ = self.prepare_and_plan(owners, names)
        self.assertEqual(result['plan']['preserved_form_appearance_bindings'], [key])
        self.assertEqual(result['plan']['native_records'], dict(added=[], removed=[], changed=sorted(changed)))
        index = VersionIndex(FileStorage(self.folder / 'prepared-storage.bin'))
        (_, _, _, streams), = iter_native(index, {oid})
        compiled = native.inflate(streams[key])
        if layout_edit:
            self.assertEqual(properties.native_properties(compiled),{
                (None,properties.TITLE):'Top',(('1','OptionRows'),properties.REQUIRED):'false',
            })
        updated, _, _, rules = conditional.inspect(compiled)
        saved = conditional.inspect(raw if expected_structure is None else expected_structure)[0]
        self.assertEqual(list(map(native.render, updated[:-1])), list(map(native.render, saved[:-1])))
        if target_value is not None:
            self.assertEqual(next(rules.iter(conditional.SETTINGS+'right')).text, target_value.decode('ascii'))
        if expected_structure is not None:
            self.assertEqual(rules_proof(compiled),rules_proof(expected_structure))
        elif expected := metadata.get('target_record_zlib_base64'):
            changed_field = target.replace(b'>Options.Flag<',b'>Options.Unknown<',1)
            self.assertNotEqual(target,changed_field)
            with self.assertRaisesRegex(ValueError,'requires a native binding'):
                conditional.edit_rules(raw,source,changed_field)
            expected_raw = zlib.decompress(base64.b64decode(expected))
            expected_block, _, _, _ = conditional.inspect(expected_raw)

            def decoded_settings(node):
                payload = native.render(node).removeprefix(conditional.BASE64_MARKER).removesuffix('}')
                return base64.b64decode(payload)

            self.assertEqual(decoded_settings(updated[-1]),decoded_settings(expected_block[-1]))
        if embedded_module:
            self.assertIn('Synthetic module edit', export_coverage._form_module(compiled))
        if layout_edit:
            import external_dependencies
            import native_collections
            import native_form_reader
            from metadata_identifiers import group_id

            projected = conditional.project(compiled).stream
            before_form = native_form_reader.bundle(raw)
            before_layout = before_form[1]
            form = native_form_reader.bundle(compiled)
            after_layout = form[1]
            self.assertNotEqual(native.render(before_layout), native.render(after_layout))
            expected_attributes = [(node.get('id'),node.get('name')) for node in
                                   ET.fromstring(target).findall('{*}Attributes/{*}Attribute')]
            self.assertEqual(native_form_reader.attribute_identities(native_form_reader.attribute_entries(form)),
                             expected_attributes)
            self.assertIn('"ExtraParameter"',native.render(form[4]))
            self.assertIn('"ExtraCommand"',native.render(form[5]))
            self.assertNotIn(group_id('ManagedFormCommand'),external_dependencies.form_ids(compiled))
            blank_parameters = native_form_reader.bundle(raw)[4]
            parameters = native_form_reader.bundle(projected)[4]
            changed_interface = native_collections.splice(projected,projected.decode('utf-8-sig'),
                [(parameters.start,parameters.end,native.render(blank_parameters))])
            with self.assertRaisesRegex(ValueError,'changed unrequested native form fields'):
                conditional.compose_layout(projected,changed_interface,compiled,changed_sections={5})
            bound_name = next(iter(conditional.binding_paths(updated))).split('.')[0]
            bound = next(row for row in native_form_reader.attribute_entries(native_form_reader.bundle(projected))
                         if native.val(row[3])==bound_name)
            name = bound[3]
            invalid = native_collections.splice(projected, projected.decode('utf-8-sig'),
                                                [(name.start, name.end, '"Unbound'+bound_name+'"')])
            # Compare with a baseline that keeps the same embedded module.
            with self.assertRaisesRegex(ValueError, 'changed native attribute bindings'):
                conditional.compose_layout(projected, invalid, compiled)

    def test_candidate_missing_the_requested_edit_does_not_publish(self):
        self.edit_form()

        def publish_without_edit(compiler,source,output,platform):
            shutil.copyfile(compiler.base,output)

        with patch.object(ibcmd_backend.Compiler,'compile_extension',new=publish_without_edit):
            with self.assertRaisesRegex(ValueError,'CFE reverse export differs from target'):
                extension_preparation.prepare(self.request())
        self.assertFalse(self.output.exists())

    def edit_extension_synonyms(self):
        config=self.working/'Configuration.xml'
        raw=config.read_bytes()
        previous='<v8:content>ТестРасширение</v8:content>'.encode('utf-8')
        self.assertIn(previous,raw)
        config.write_bytes(raw.replace(previous,b'<v8:content>CRS extension</v8:content>',1))
        for folder in ('CommonModules','CommonForms'):
            declaration,=(self.working/folder).glob('*.xml')
            raw=declaration.read_bytes()
            lines=(b'<Synonym>',b'\t\t\t\t<v8:item>',b'\t\t\t\t\t<v8:lang>ru</v8:lang>',
                   b'\t\t\t\t\t<v8:content>CRS synonym</v8:content>',b'\t\t\t\t</v8:item>',b'\t\t\t</Synonym>')
            self.assertIn(b'<Synonym/>',raw)
            newline=b'\r\n' if b'\r\n' in raw else b'\n'
            declaration.write_bytes(raw.replace(b'<Synonym/>',newline.join(lines),1))

    def test_updates_extension_synonyms_without_changing_modules_or_layouts(self):
        root=extension_image.read(self.base).manifest.root_id
        module=next(iter(self.module)).partition('.')[0]
        form=next(iter(self.form)).partition('.')[0]
        self.edit_extension_synonyms()
        owners={root:'Configuration',module:'CommonModule',form:'CommonForm'}
        result,planned=self.prepare_and_plan(owners,self.extension_names())
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertCountEqual(result['plan']['changed_ids'],owners)
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_edits_extension_root_prefix_and_purpose_with_synonyms(self):
        import native_configuration_reader as configuration

        self.edit_extension_synonyms()
        config=self.working/'Configuration.xml'
        raw=config.read_bytes()
        for field,value in ((b'NamePrefix',b'CRSNewPrefix_'),(b'ConfigurationExtensionPurpose',b'Patch')):
            raw,count=re.subn(rb'<'+field+rb'>[^<]*</'+field+rb'>',b'<'+field+b'>'+value+b'</'+field+b'>',raw)
            self.assertEqual(count,1)
        config.write_bytes(raw)
        root=extension_image.read(self.base).manifest.root_id
        module=next(iter(self.module)).partition('.')[0]
        form=next(iter(self.form)).partition('.')[0]
        owners={root:'Configuration',module:'CommonModule',form:'CommonForm'}
        result,_=self.prepare_and_plan(owners,self.extension_names())
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)

        from external_data import VersionIndex, iter_native
        from native_storage_file import FileStorage
        index=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,packed,_),=iter_native(index,{root},stream_filter=lambda *_:False)
        def properties(body):
            docs=native.Parser(body.decode('utf-8-sig')).documents()
            return configuration.reference_properties(docs,root,self.platform,include_extension=True)
        with extension_image.open_records(self.base,extension_image.read(self.base)) as original:
            before=properties(original[root])
        after=properties(native.inflate(packed))
        self.assertEqual({i for i,(old,new) in enumerate(zip(before,after)) if native.render(old)!=native.render(new)},
                         {1,42,44})
        self.assertEqual(native.val(after[42]),'CRSNewPrefix_')
        self.assertEqual(native.val(after[44]),'0')

    def edit_extension_root_modes(self):
        path=self.working/'Configuration.xml'
        raw=path.read_bytes()
        changes=((b'<ConfigurationExtensionCompatibilityMode>Version8_3_27',
                  b'<ConfigurationExtensionCompatibilityMode>Version8_3_24'),
                 (b'<DefaultRunMode>ManagedApplication',b'<DefaultRunMode>Auto'),
                 (b'<KeepMappingToExtendedConfigurationObjectsByIDs>true',
                  b'<KeepMappingToExtendedConfigurationObjectsByIDs>false'),
                 (b'<Vendor/>',b'<Vendor>CRS Laboratory</Vendor>'))
        for before,after in changes:
            self.assertIn(before,raw)
            raw=raw.replace(before,after,1)
        path.write_bytes(raw)

    def test_packs_extension_compatibility_run_mode_mapping_and_vendor(self):
        import configuration_version
        import external_data
        import native_configuration_reader as configuration
        from native_storage_file import FileStorage

        self.edit_extension_root_modes()
        root=extension_image.read(self.base).manifest.root_id
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names())
        self.assertEqual(result['plan']['base_storage_format'],80327)
        self.assertEqual(result['plan']['storage_format'],80324)
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[root]))
        self.assertEqual(planned['plan']['capture_ids'],[root])
        storage=FileStorage(self.folder/'prepared-storage.bin')
        (_,_,packed,_),=external_data.iter_native(external_data.VersionIndex(storage),{root},stream_filter=lambda *_:False)
        docs=native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
        fields=configuration.reference_properties(docs,root,self.platform,include_extension=True)
        self.assertEqual({i:native.val(fields[i]) for i in (14,21,26,43,49)},
                         {14:'CRS Laboratory',21:'2',26:'80324',43:'80324',49:'0'})
        fields[26].value='80327'
        with self.assertRaisesRegex(ValueError,'differs from the declared ConfigurationExtensionCompatibilityMode'):
            extension_properties.root_scalar_atoms(docs,root,self.platform,
                'ConfigurationExtensionCompatibilityMode','Version8_3_24')

    def test_rejects_compatibility_edit_with_unchanged_cfe_format(self):
        self.edit_extension_root_modes()

        def copy_source(compiler,source,output,platform):
            shutil.copyfile(compiler.base,output)

        with patch.object(ibcmd_backend.Compiler,'compile_extension',new=copy_source):
            with self.assertRaisesRegex(ValueError,'Compiler changed CFE identity or format'):
                extension_preparation.prepare(self.request())
        self.assertFalse(self.output.exists())

    def test_form_with_changed_native_references_cannot_be_packaged(self):
        image=extension_image.read(self.base)
        name,packed=next(extension_image.read_packed(self.base,image,self.form))
        raw=native.inflate(packed)
        references=external_dependencies.form_ids(raw)
        self.assertTrue(references)
        original=min(references)
        self.assertIn(original.encode(),raw)
        edited=raw.replace(original.encode(),b'11223344-2222-4422-8222-222222222222')
        with self.assertRaisesRegex(ValueError,'Extension form references changed'):
            extension_commit.verify_stream_changes(name.partition('.')[0],'CommonForm',{name:raw},{name:edited})

    def test_body_requires_the_requested_values_at_their_exact_native_slots(self):
        image=extension_image.read(self.base)
        oid=next(iter(self.module)).partition('.')[0]
        _,body=next(extension_image.read_packed(self.base,image,{oid}))
        xml=self.working/(next(iter(self.module.values())).split('/Ext/')[0]+'.xml')
        before=xml.read_bytes()
        name=ET.parse(xml).findtext('.//{*}Properties/{*}Name')
        after=before.replace(b'<Comment/>',b'<Comment>Verified comment</Comment>',1)
        old=native.inflate(body)
        docs=native.Parser(old.decode('utf-8-sig')).documents()
        common=compiled_graph.common_identity(docs,oid,name)
        common[4].value='Verified comment'
        edited=native.text_bytes(docs)
        args=(oid,name,'CommonModule',self.platform)
        extension_properties.verify(before,after,old,edited,*args)
        docs[0][1][5].value='1'
        with self.assertRaisesRegex(ValueError,'outside verified properties'):
            extension_properties.verify(before,after,old,native.text_bytes(docs),*args)
        marked=after.replace(b'<Global>false</Global>',b'<Global>true</Global>',1)
        self.assertNotEqual(marked,after)
        with self.assertRaisesRegex(ValueError,'declared Global'):
            extension_properties.verify(before,marked,old,edited,*args)
        changed_tree=after.replace(b'</Properties>',b'<Unexpected>true</Unexpected></Properties>',1)
        with self.assertRaisesRegex(ValueError,'require graph reconciliation'):
            extension_properties.verify(before,changed_tree,old,edited,*args)

    def versioned_source(self):
        root=self.working/'Configuration.xml'
        root_xml=root.read_bytes()
        self.assertIn(b'<Version/>',root_xml)
        root.write_bytes(root_xml.replace(b'<Version/>',b'<Version>1.2.3.4</Version>',1))
        versioned_source=self.folder/'versioned.cfe'
        subprocess.run([EXE,'cf','load',str(self.working),str(versioned_source),'--base',str(self.base),
                        '--platform',self.platform],check=True,capture_output=True)
        self.base=versioned_source
        self.working=self.folder/'versioned-xml'
        subprocess.run([EXE,'cf','export',str(self.base),str(self.working),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)

    def test_grouped_extension_bodies_and_streams_reach_standard_plan(self):
        self.versioned_source()
        root_id=extension_image.read(self.base).manifest.root_id
        module_id=next(iter(self.module)).partition('.')[0]
        form_id=next(iter(self.form)).partition('.')[0]
        declarations={root_id:self.working/'Configuration.xml',
                      module_id:self.working/(next(iter(self.module.values())).split('/Ext/')[0]+'.xml'),
                      form_id:self.working/(next(iter(self.form.values())).split('/Ext/')[0]+'.xml')}
        names={oid:ET.parse(path).findtext('.//{*}Properties/{*}Name') for oid,path in declarations.items()}
        for path in declarations.values():
            raw=path.read_bytes()
            self.assertIn(b'<Comment/>',raw)
            edited=raw.replace(b'<Comment/>',b'<Comment>Prepared extension object</Comment>',1)
            if path==declarations[root_id]:
                edited=edited.replace(b'<Version>1.2.3.4</Version>',b'<Version>1.2.3.5</Version>',1)
            if path==declarations[module_id]:
                edited=edited.replace(b'<Privileged>false</Privileged>',b'<Privileged>true</Privileged>',1)
            path.write_bytes(edited)
        self.edit_form()
        module=self.working/next(iter(self.module.values()))
        module.write_bytes(module.read_bytes()+b'\r\n// CRS local CFE test\r\n')
        owners={root_id:'Configuration',form_id:'CommonForm',module_id:'CommonModule'}
        result,planned=self.prepare_and_plan(owners,names)
        self.assertEqual(len(result['files']),5)
        self.assertEqual(set(result['plan']['native_records']['changed']),owners.keys() | self.form.keys() | self.module.keys())
        self.assertEqual(planned['plan']['configuration_version'],'1.2.3.5')

    def test_extension_adds_and_removes_standalone_modules_in_one_packet(self):
        self.versioned_source()
        layout=self.working/next(iter(self.form.values()))
        self.assertIn(b'<ButtonImportance>Main</ButtonImportance>',layout.read_bytes())
        common=next(iter(self.module))
        module=self.working/next(iter(self.module.values()))
        module.unlink()
        common_xml=self.working/(next(iter(self.module.values())).split('/Ext/')[0]+'.xml')
        report=next((self.working/'Reports').glob('*.xml'))
        report_node=ET.parse(report).getroot()[0]
        report_id=report_node.get('uuid')
        ext=report.with_suffix('')/'Ext'
        ext.mkdir(parents=True,exist_ok=True)
        (ext/'ObjectModule.bsl').write_bytes('Procedure Sample() Export\r\nEndProcedure\r\n'.encode('utf-8-sig'))
        (ext/'ManagerModule.bsl').write_bytes('Procedure ManagerSample() Export\r\nEndProcedure\r\n'.encode('utf-8-sig'))
        owners={common.partition('.')[0]:'CommonModule',report_id:'Report'}
        names={common.partition('.')[0]:ET.parse(common_xml).findtext('.//{*}Properties/{*}Name'),
               report_id:report_node.findtext('{*}Properties/{*}Name')}
        result,planned=self.prepare_and_plan(owners,names)
        self.assertEqual(result['plan']['native_records'],
                         dict(added=[report_id+'.0',report_id+'.2'],changed=[],removed=[common]))
        self.assertCountEqual([row['action'] for row in result['files']],['create','create','delete'])
        self.assertEqual(planned['plan']['configuration_version'],'1.2.3.4')

    def test_exact_extension_export_falls_back_only_for_an_unknown_build(self):
        opts=dict(compiler=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base)))
        with ibcmd_backend.Compiler(opts) as compiler:
            exact=self.folder/'exact'
            unknown=self.folder/'unknown'
            report=compiler.export_extension(self.base,exact,'8.5.1.1529')
            self.assertTrue(report['ok'])
            report=compiler.export_extension(self.base,unknown,'8.5.1.9999')
            self.assertTrue(report['ok'])
            layout=next(iter(self.form.values()))
            self.assertIn(b'<ButtonImportance>Main</ButtonImportance>',(exact/layout).read_bytes())
            self.assertNotIn(b'<ButtonImportance>Main</ButtonImportance>',(unknown/layout).read_bytes())

    def test_unchanged_form_stream_is_restored_before_cfe_packet_preparation(self):
        self.versioned_source()
        layout=self.working/next(iter(self.form.values()))
        original_layout=layout.read_bytes()
        self.edit_form()
        donor=self.folder/'donor.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(donor)))
        layout.write_bytes(original_layout)
        name,path=next(iter(self.module.items()))
        oid=name.partition('.')[0]
        declaration=self.working/(path.split('/Ext/')[0]+'.xml')
        (self.working/path).write_bytes((self.working/path).read_bytes()+b'\r\n// Changed module\r\n')
        compile_extension=ibcmd_backend.Compiler.compile_extension

        def recompile_unrelated_form(compiler,source,output,platform):
            compile_extension(compiler,source,output,platform)
            changed=output.with_name('with-form.cfe')
            extension_image.restore_packed(donor,extension_image.read(donor),output,
                                           extension_image.read(output),self.form.keys(),changed)
            changed.replace(output)

        names={oid:ET.parse(declaration).findtext('.//{*}Properties/{*}Name')}
        with patch.object(ibcmd_backend.Compiler,'compile_extension',new=recompile_unrelated_form):
            result,planned=self.prepare_and_plan({oid:'CommonModule'},names)
        self.assertEqual(result['plan']['restored_native_records'],list(self.form))
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[name],removed=[]))
        self.assertEqual(planned['plan']['configuration_version'],'1.2.3.4')

    def test_empty_standalone_bsl_keeps_its_stream_in_extension_packet(self):
        self.edit_form()
        self.versioned_source()
        stream,path=next(iter(self.module.items()))
        oid=stream.partition('.')[0]
        declaration=self.working/(path.split('/Ext/')[0]+'.xml')
        name=ET.parse(declaration).findtext('.//{*}Properties/{*}Name')
        (self.working/path).write_bytes(b'')
        result,_=self.prepare_and_plan({oid:'CommonModule'},{oid:name})
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[stream],removed=[]))

    def edit_common_module_collection(self,*,create=True,remove=True):
        self.versioned_source()
        root=self.working/'Configuration.xml'
        root_id=extension_image.read(self.base).manifest.root_id
        declaration=next((self.working/'CommonModules').glob('*.xml'))
        old=declaration.stem
        old_id=ET.parse(declaration).getroot()[0].get('uuid')
        new='CRSLifecycleProbe'
        new_id=str(uuid.uuid4())
        raw=declaration.read_bytes().replace(old_id.encode(),new_id.encode()).replace(old.encode(),new.encode())
        switched=declaration.with_name(new+'.xml')
        registration=lambda name:f'<CommonModule>{name}</CommonModule>'.encode()
        root_xml=root.read_bytes()
        if create:
            switched.write_bytes(raw)
            shutil.copytree(declaration.with_suffix(''),switched.with_suffix(''))
            replacement=registration(new)
            if not remove:
                replacement=registration(old)+b'\r\n\t\t\t'+replacement
            root_xml=root_xml.replace(registration(old),replacement,1)
        if remove:
            if not create:
                root_xml=re.sub(rb'(?m)^[\t ]*'+re.escape(registration(old))+rb'\r?\n',b'',root_xml,count=1)
            declaration.unlink()
            shutil.rmtree(declaration.with_suffix(''))
        root.write_bytes(root_xml)
        names={root_id:ET.parse(root).findtext('.//{*}Properties/{*}Name'),old_id:old}
        return root_id,old_id,new_id,names

    def test_replaces_extension_common_module_in_one_packet(self):
        root,old,new,names=self.edit_common_module_collection()
        configuration=self.working/'Configuration.xml'
        configuration.write_bytes(configuration.read_bytes().replace(
            b'<Version>1.2.3.4</Version>',b'<Version>1.2.3.5</Version>',1))
        result,planned=self.prepare_and_plan({root:'Configuration',old:'CommonModule'},names,
                                             created={new},removed={old})
        self.assertEqual(result['plan']['changed_ids'],[root])
        self.assertEqual(result['plan']['new_ids'],[new])
        self.assertEqual(result['plan']['removed_ids'],[old])
        self.assertEqual(planned['plan']['removed_ids'],[old])
        self.assertEqual(planned['plan']['configuration_version'],'1.2.3.5')

    def test_creates_extension_common_module(self):
        root,_,new,names=self.edit_common_module_collection(remove=False)
        result,planned=self.prepare_and_plan({root:'Configuration'},names,created={new})
        self.assertEqual(result['plan']['new_ids'],[new])
        self.assertEqual(planned['plan']['capture_ids'],[root])
        self.assertEqual(planned['plan']['removed_ids'],[])

    def test_renames_extension_common_module_preserving_the_module_stream(self):
        self.versioned_source()
        names = self.extension_names()
        oid, = (key.removesuffix('.0') for key in self.module)
        path = self.working/'CommonModules'/(names[oid]+'.xml')
        renamed = self.rename_extension_root_declaration(path,'RenamedCommonModule')
        result,planned = self.prepare_and_plan({oid:'CommonModule'},names,renamed={oid:renamed.stem})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[oid]))
        self.assertEqual(planned['plan']['capture_ids'],[oid])

    def replace_extension_common_module_at_same_name(self):
        self.versioned_source()
        root = extension_image.read(self.base).manifest.root_id
        names = self.extension_names()
        declaration, = (self.working/'CommonModules').glob('*.xml')
        old,new = self.replace_extension_declaration_identity(declaration)
        names[new] = names[old]
        return root,old,new,names

    def test_replaces_extension_common_module_under_the_same_name(self):
        root,old,new,names = self.replace_extension_common_module_at_same_name()
        result,planned = self.prepare_and_plan({root:'Configuration',old:'CommonModule'},names,
                                               created={new},removed={old},relations={new:{root:1}})
        plan = result['plan']
        self.assertEqual(plan['replaced_declarations'],{old:new})
        self.assertEqual(plan['native_records'],dict(added=[new,new+'.0'],removed=[old,old+'.0'],changed=[root]))
        for suffix in ('','.0'):
            self.assertEqual(plan['record_outputs'][old+suffix],plan['record_outputs'][new+suffix])
        self.assertCountEqual(planned['plan']['capture_ids'],[root,old])

    def test_rejects_replacing_an_extension_common_module_with_a_retained_incoming_link(self):
        from agent_cli import CLIError

        root,old,new,names = self.replace_extension_common_module_at_same_name()
        form = next(iter(self.form)).removesuffix('.0')
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan({root:'Configuration',old:'CommonModule'},names,created={new},removed={old},
                                  incoming={form:{old:0}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def test_removes_extension_common_module(self):
        root,old,_,names=self.edit_common_module_collection(create=False)
        result,planned=self.prepare_and_plan({root:'Configuration',old:'CommonModule'},names,removed={old})
        self.assertEqual(result['plan']['new_ids'],[])
        self.assertEqual(planned['plan']['removed_ids'],[old])

    def test_removal_updates_a_retained_extension_module_position(self):
        root,old,retained,names=self.edit_common_module_collection(remove=False)
        seeded=self.folder/'with-two-modules.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base=seeded
        self.working=self.folder/'after-deletion'
        subprocess.run([EXE,'cf','export',str(self.base),str(self.working),'--platform',self.platform],
                       check=True,capture_output=True)
        names[retained]='CRSLifecycleProbe'
        old_declaration=self.working/'CommonModules'/(names[old]+'.xml')
        old_declaration.unlink()
        shutil.rmtree(old_declaration.with_suffix(''))
        config=self.working/'Configuration.xml'
        registration=f'<CommonModule>{names[old]}</CommonModule>'.encode()
        config.write_bytes(re.sub(rb'(?m)^[\t ]*'+re.escape(registration)+rb'\r?\n',b'',config.read_bytes(),count=1))
        result,_=self.prepare_and_plan({root:'Configuration',old:'CommonModule',retained:'CommonModule'},names,
                                       removed={old},positions={retained:0})
        self.assertCountEqual(result['plan']['changed_ids'],[root,retained])

    def test_extension_common_module_removal_rejects_an_incoming_reference(self):
        from agent_cli import CLIError

        root,old,_,names=self.edit_common_module_collection(create=False)
        form_id=next(iter(self.form)).partition('.')[0]
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan({root:'Configuration',old:'CommonModule'},names,
                                  removed={old},incoming={form_id:{old:0}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def create_common_form(self):
        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        configuration=self.working/'Configuration.xml'
        names={root:ET.parse(configuration).findtext('.//{*}Properties/{*}Name')}
        declaration,=(self.working/'CommonForms').glob('*.xml')
        original=declaration.stem
        old_id=ET.parse(declaration).getroot()[0].get('uuid')
        names[old_id]=original
        name,oid='CRSExtensionFormCreation',str(uuid.uuid4())
        target=declaration.with_name(name+'.xml')
        target.write_bytes(declaration.read_bytes().replace(original.encode(),name.encode()).replace(old_id.encode(),oid.encode()))
        shutil.copytree(declaration.with_suffix(''),target.with_suffix(''))
        registration=f'<CommonForm>{original}</CommonForm>'.encode()
        current=configuration.read_bytes()
        updated=current.replace(registration,registration+b'\r\n\t\t\t'+f'<CommonForm>{name}</CommonForm>'.encode(),1)
        self.assertNotEqual(current,updated)
        configuration.write_bytes(updated)
        return root,oid,names,target.with_suffix('')/'Ext'/'Form.xml'

    def test_creates_extension_common_form_with_embedded_module(self):
        root,created,names,_=self.create_common_form()
        result,planned=self.prepare_and_plan({root:'Configuration'},names,created={created})
        plan=result['plan']
        self.assertEqual(plan['changed_ids'],[root])
        self.assertEqual(plan['new_ids'],[created])
        self.assertCountEqual(plan['native_records']['added'],[created,created+'.0'])
        self.assertEqual(plan['record_outputs'][created+'.0'],[
            'CommonForms/CRSExtensionFormCreation/Ext/Form.xml',
            'CommonForms/CRSExtensionFormCreation/Ext/Form/Module.bsl'])
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def test_creates_replaces_and_removes_extension_form_with_help(self):
        from agent_cli import CLIError
        import extension_lifecycle

        root,owner,names,layout=self.create_common_form()
        work=self.folder
        declaration=layout.parent.parent.with_suffix('.xml')
        names[owner]=declaration.stem
        help_files=self.write_form_help(layout)
        expected_paths={path.relative_to(self.working).as_posix() for path in help_files}
        expected_records=[owner,owner+'.0',owner+'.1']

        prepare=extension_lifecycle.prepare
        def drop_proof(*args, **kwargs):
            return prepare(*args,**dict(kwargs,verified_resources={}))

        self.folder=work/'missing-proof'
        self.folder.mkdir()
        with patch.object(extension_lifecycle,'prepare',side_effect=drop_proof):
            with self.assertRaisesRegex(CLIError,'Help stream has no verified bundle'):
                self.prepare_and_plan({root:'Configuration'},names,created={owner})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

        self.folder=work/'create'
        self.folder.mkdir()
        result,_=self.prepare_and_plan({root:'Configuration'},names,created={owner})
        self.assertEqual(result['plan']['native_records'],dict(added=expected_records,removed=[],changed=[root]))
        self.assertEqual(set(result['plan']['record_outputs'][owner+'.1']),expected_paths)

        target=work/'owner-with-help.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(target)))
        self.base=target
        self.folder=work/'replace'
        self.folder.mkdir()
        old,new=self.replace_extension_declaration_identity(declaration)
        self.assertEqual(old,owner)
        names[new]=names[old]
        result,_=self.prepare_and_plan({root:'Configuration',owner:'CommonForm'},names,created={new},removed={owner})
        self.assertEqual(result['plan']['native_records'],dict(added=[new,new+'.0',new+'.1'],removed=expected_records,changed=[root]))
        self.assertCountEqual(result['plan']['verified_help_streams'],[old+'.1',new+'.1'])

        self.folder=work/'remove'
        self.folder.mkdir()
        configuration=self.working/'Configuration.xml'
        registration=f'\t\t\t<CommonForm>{names[owner]}</CommonForm>\r\n'.encode()
        registered=configuration.read_bytes()
        self.assertIn(registration,registered)
        configuration.write_bytes(registered.replace(registration,b'',1))
        for path in (declaration,layout,layout.with_suffix('')/'Module.bsl',*help_files):path.unlink()
        result,_=self.prepare_and_plan({root:'Configuration',owner:'CommonForm'},names,removed={owner})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=expected_records,changed=[root]))
        self.assertEqual(set(result['plan']['record_outputs'][owner+'.1']),expected_paths)

    def reorder_root_extension_collection(self,kind):
        import native_object_reader

        seed=self.folder/'reorder-source.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed
        self.working=self.folder/'reorder-xml'
        subprocess.run([EXE,'cf','export',str(seed),str(self.working),'--platform',self.platform,'--index'],
                       check=True,capture_output=True,timeout=60)
        path=self.working/'Configuration.xml'
        raw=path.read_bytes()
        tag=kind.encode('ascii')
        left,right=re.finditer(rb'(?m)^\t\t\t<'+tag+rb'>[^<]+</'+tag+rb'>\r?\n',raw)
        path.write_bytes(raw[:left.start()]+right[0]+raw[left.end():right.start()]+left[0]+raw[right.end():])
        image=extension_image.read(seed)
        root=image.manifest.root_id
        with extension_image.open_records(seed,image) as records:
            nodes=native.Parser(records[root].decode('utf-8-sig')).documents()
        groups={cls:ids for cls,ids in native_object_reader.stored_collections(nodes,'Configuration').items() if ids}
        cls=metadata_identifiers.class_id(kind)
        first,second=groups[cls]
        groups[cls]=[second,first]
        return root,first,second,{root:groups}

    def test_reorders_extension_common_forms_and_retains_native_streams(self):
        self.create_common_form()
        root,first,second,collections=self.reorder_root_extension_collection('CommonForm')
        owners={root:'Configuration',first:'CommonForm',second:'CommonForm'}
        result,_=self.prepare_and_plan(owners,self.extension_names(),positions={first:1,second:0},collections=collections)
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[root],removed=[]))

    def test_reorders_extension_common_forms_with_one_edited_module(self):
        self.create_common_form()
        root,first,second,collections=self.reorder_root_extension_collection('CommonForm')
        names=self.extension_names()
        module=self.working/'CommonForms'/names[second]/'Ext/Form/Module.bsl'
        module.write_bytes(module.read_bytes()+b'\r\n// CRS form order probe\r\n')
        owners={root:'Configuration',first:'CommonForm',second:'CommonForm'}
        result,_=self.prepare_and_plan(owners,names,positions={first:1,second:0},collections=collections)
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=sorted([root,second+'.0']),removed=[]))

    def test_reorders_extension_common_modules_and_retains_native_streams(self):
        self.edit_common_module_collection(remove=False)
        root,first,second,collections=self.reorder_root_extension_collection('CommonModule')
        owners={root:'Configuration',first:'CommonModule',second:'CommonModule'}
        result,_=self.prepare_and_plan(owners,self.extension_names(),positions={first:1,second:0},collections=collections)
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[root],removed=[]))

    def test_new_extension_common_form_binds_generated_report_type(self):
        root,created,_,layout=self.create_common_form()
        report,=(self.working/'Reports').glob('*.xml')
        report_id=ET.parse(report).getroot()[0].get('uuid')
        self.add_report_attribute(layout,report.stem)
        names=self.extension_names()
        result,planned=self.prepare_and_plan({root:'Configuration'},names,created={created},
                                             relations={created:{root:1,report_id:1}})
        self.assertEqual(result['plan']['changed_ids'],[root])
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def test_creates_extension_report_and_dependent_common_form_in_one_packet(self):
        root,form,_,layout=self.create_common_form()
        name,report=self.add_form_owner()
        self.add_report_attribute(layout,name)
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),
                                             created={form,report},relations={form:{root:1,report:1}})
        self.assertCountEqual(result['plan']['new_ids'],[form,report])
        self.assertCountEqual(result['plan']['native_records']['added'],
                              [form,form+'.0',report,report+'.0',report+'.2'])
        self.assertEqual(result['plan']['changed_ids'],[root])
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def test_new_extension_report_cannot_reuse_another_reports_generated_types(self):
        from agent_cli import CLIError

        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        _,report=self.add_form_owner(reuse_types=True)
        with self.assertRaisesRegex(CLIError,'New extension UUID overlaps a native identity'):
            self.prepare_and_plan({root:'Configuration'},self.extension_names(),created={report})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def test_creates_extension_report_with_its_default_managed_form(self):
        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        name,report=self.add_form_owner()
        parent=self.working/'Reports'/(name+'.xml')
        form,_=self.add_owned_form(parent)
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created={form,report},
                                             relations={report:{root:1,form:1},form:{report:1}})
        self.assertEqual(result['plan']['new_ids'],[report,form])
        self.assertCountEqual(result['plan']['native_records']['added'],
                              [report,report+'.0',report+'.2',form,form+'.0'])
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def test_existing_extension_report_adds_its_default_form(self):
        self.verify_owned_form_edit(False)

    def test_existing_extension_report_removes_its_default_form(self):
        self.verify_owned_form_edit(True)

    def test_creates_extension_data_processor_with_its_default_managed_form(self):
        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        name,processor=self.add_form_owner(kind='DataProcessor')
        declaration=self.working/'DataProcessors'/(name+'.xml')
        form,_=self.add_owned_form(declaration,kind='DataProcessor')
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created={form,processor},
                                             relations={processor:{root:1,form:1},form:{processor:1}})
        self.assertEqual(result['plan']['new_ids'],[processor,form])
        self.assertCountEqual(result['plan']['native_records']['added'],
                              [processor,processor+'.0',processor+'.2',form,form+'.0'])
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def test_existing_extension_data_processor_adds_its_default_form(self):
        self.verify_owned_form_edit(False,kind='DataProcessor')

    def test_existing_extension_data_processor_removes_its_default_form(self):
        self.verify_owned_form_edit(True,kind='DataProcessor')

    def test_removes_extension_data_processor_branch(self):
        root,owner,forms,names=self.remove_form_owner_branch('DataProcessor')
        owners={root:'Configuration',owner:'DataProcessor',**dict.fromkeys(forms,'DataProcessorForm')}
        result,planned=self.prepare_and_plan(owners,names,removed=[owner,*forms])
        self.assertEqual(result['plan']['changed_ids'],[root])
        self.assertCountEqual(result['plan']['removed_ids'],[owner,*forms])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_creates_extension_catalog_and_document_with_default_forms(self):
        root,branches=self.add_catalog_and_document()
        created={oid for owner,form,_ in branches.values() for oid in (owner,form)}
        relations={owner:{root:1,form:1} for owner,form,_ in branches.values()}
        relations.update({form:{owner:1} for owner,form,_ in branches.values()})
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created=created,relations=relations)
        expected={key for kind,(owner,form,_) in branches.items()
                  for key in (owner,owner+'.0',owner+('.3' if kind=='Catalog' else '.2'),form,form+'.0')}
        self.assertCountEqual(result['plan']['new_ids'],created)
        self.assertCountEqual(result['plan']['native_records']['added'],expected)
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def test_removes_extension_catalog_and_document_with_their_forms(self):
        root,branches=self.add_catalog_and_document()
        names=self.extension_names()
        seeded=self.folder/'with-catalog-and-document.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base=seeded
        configuration=self.working/'Configuration.xml'
        config=configuration.read_bytes()
        owners={root:'Configuration'}
        removed=set()
        expected=set()
        for kind,(owner,form,declaration) in branches.items():
            registration=f'<{kind}>{declaration.stem}</{kind}>'.encode()
            config,count=re.subn(rb'(?m)^[\t ]*'+re.escape(registration)+rb'\r?\n',b'',config,count=1)
            self.assertEqual(count,1)
            declaration.unlink()
            shutil.rmtree(declaration.with_suffix(''))
            owners.update({owner:kind,form:kind+'Form'})
            removed.update((owner,form))
            expected.update((owner,owner+'.0',owner+('.3' if kind=='Catalog' else '.2'),form,form+'.0'))
        configuration.write_bytes(config)
        result,planned=self.prepare_and_plan(owners,names,removed=removed)
        self.assertCountEqual(result['plan']['removed_ids'],removed)
        self.assertCountEqual(result['plan']['native_records']['removed'],expected)
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_removes_and_adds_default_forms_on_existing_owners(self):
        root,branches=self.add_catalog_and_document(form_kinds=('Catalog',))
        catalog,old_form,catalog_xml=branches['Catalog']
        document,_,document_xml=branches['Document']
        names=self.extension_names()
        seeded=self.folder/'with-catalog-form.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base=seeded

        raw=catalog_xml.read_bytes()
        raw=re.sub(rb'<DefaultObjectForm>[^<]+</DefaultObjectForm>',b'<DefaultObjectForm/>',raw)
        raw=re.sub(rb'(?s)<ChildObjects>.*</ChildObjects>',b'<ChildObjects/>',raw)
        catalog_xml.write_bytes(raw)
        shutil.rmtree(catalog_xml.with_suffix('')/'Forms')
        new_form,_=self.add_owned_form(document_xml,kind='Document')
        names.update(self.extension_names())
        owners={catalog:'Catalog',document:'Document',old_form:'CatalogForm'}
        relations={catalog:{root:1},document:{root:1,new_form:1},new_form:{document:1}}
        result,planned=self.prepare_and_plan(owners,names,created=[new_form],removed=[old_form],relations=relations)
        self.assertCountEqual(result['plan']['changed_ids'],[catalog,document])
        self.assertCountEqual(result['plan']['native_records']['changed'],[catalog,document])
        self.assertCountEqual(result['plan']['native_records']['added'],[new_form,new_form+'.0'])
        self.assertCountEqual(result['plan']['native_records']['removed'],[old_form,old_form+'.0'])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def add_catalog_and_document(self, *, form_kinds=('Catalog','Document')):
        from test_configuration_commit import CompleteStandaloneTests
        import configuration_export

        model=CompleteStandaloneTests()
        self.addCleanup(model.doCleanups)
        model.setUp()
        _,_,records,_=configuration_export.inventory(model.working)
        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        configuration=self.working/'Configuration.xml'
        config=configuration.read_bytes()
        marker=re.search(rb'(?m)^\t\t\t<Report>[^\r\n]+?</Report>',config)[0]
        branches={}
        for kind in ('Catalog','Document'):
            source=next(row for row in records.values() if row['kind']==kind)
            name,owner='CRSExtension'+kind,str(uuid.uuid4())
            raw=(model.working/source['path']).read_bytes()
            raw=raw.replace(source['id'].encode(),owner.encode()).replace(source['name'].encode(),name.encode())
            for node in source['node'].iter():
                if node.tag.endswith(('}TypeId','}ValueId')):
                    raw=raw.replace(node.text.encode(),str(uuid.uuid4()).encode())
            raw=re.sub(rb'(?s)<ChildObjects>.*</ChildObjects>',b'<ChildObjects/>',raw)
            declaration=self.working/(kind+'s')/(name+'.xml')
            declaration.parent.mkdir()
            declaration.write_bytes(raw)
            modules=declaration.with_suffix('')/'Ext'
            modules.mkdir(parents=True)
            for module in ('ObjectModule.bsl','ManagerModule.bsl'):
                (modules/module).write_bytes(b'// CRS owner module\r\n')
            form=None
            if kind in form_kinds:
                form,_=self.add_owned_form(declaration,kind=kind)
            config=config.replace(marker,f'\t\t\t<{kind}>{name}</{kind}>\r\n'.encode()+marker,1)
            branches[kind]=owner,form,declaration
        configuration.write_bytes(config)
        return root,branches

    def test_creates_extension_form_owner_profiles_with_native_dependencies(self):
        root,branches=self.add_profile_form_owners()
        created={oid for owner,form,_ in branches.values() for oid in (owner,form)}
        relations={owner:{root:1,form:1} for owner,form,_ in branches.values()}
        relations.update({form:{owner:1} for owner,form,_ in branches.values()})
        relations[branches['BusinessProcess'][0]][branches['Task'][0]]=0
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created=created,relations=relations)
        self.assertCountEqual(result['plan']['new_ids'],created)
        self.assertCountEqual(result['plan']['native_records']['added'],created|{form+'.0' for _,form,_ in branches.values()})
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def test_removes_extension_form_owner_profiles(self):
        root,branches=self.add_profile_form_owners()
        names=self.extension_names()
        seeded=self.folder/'with-profile-form-owners.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base=seeded
        configuration=self.working/'Configuration.xml'
        config=configuration.read_bytes()
        owners={root:'Configuration'}
        for kind,(owner,form,declaration) in branches.items():
            registration=f'<{kind}>{declaration.stem}</{kind}>'.encode()
            config,count=re.subn(rb'(?m)^\t\t\t'+re.escape(registration)+rb'\r?\n',b'',config,count=1)
            self.assertEqual(count,1)
            declaration.unlink()
            shutil.rmtree(declaration.with_suffix(''))
            owners.update({owner:kind,form:kind+'Form'})
        configuration.write_bytes(config)
        removed=owners.keys()-{root}
        incoming={branches['BusinessProcess'][0]:{branches['Task'][0]:0}}
        result,planned=self.prepare_and_plan(owners,names,removed=removed,incoming=incoming)
        self.assertCountEqual(result['plan']['removed_ids'],removed)
        self.assertCountEqual(result['plan']['native_records']['removed'],removed|{form+'.0' for _,form,_ in branches.values()})
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_creates_and_removes_own_children_of_adopted_owner(self):
        work=self.folder
        form_template,=(self.working/'CommonForms').glob('*.xml')
        report_fixture='cfe_adopted_report_processor_before_851.cfe'
        for kind,name,fixture in (
                ('Document','CRSAPI_TestDocument','cfe_adopted_document_target_851.cfe'),
                ('Catalog','CRSAPI_TestCatalog','cfe_adopted_catalog_modules_851.cfe'),
                ('Report','CRSAdoptedReport',report_fixture),
                ('DataProcessor','CRSAdoptedDataProcessor',report_fixture)):
            with self.subTest(kind=kind):
                self.folder=work/kind
                self.folder.mkdir()
                self.check_own_children_of_adopted_owner(kind,name,fixture,form_template)

    def test_plans_first_adoption_with_own_forms_and_template(self):
        self.verify_first_adoption_with_owned_resources(
            'cfe_adopted_document_base_851.cfe','cfe_first_adopted_form_owners_with_children_851.cfe',
            {'Catalog','Document'},templates=1)

    def test_plans_first_report_processor_adoption_with_own_resources(self):
        self.verify_first_adoption_with_owned_resources(
            'cfe_adopted_register_module_source_851.cfe','cfe_first_adopted_report_processor_with_children_851.cfe',
            {'Report','DataProcessor'},templates=2)

    def test_plans_first_report_adoption_with_own_main_composition_schema(self):
        self.verify_first_adoption_with_owned_resources(
            'cfe_adopted_register_module_source_851.cfe','cfe_adopted_report_main_composition_851.cfe',
            {'Report','DataProcessor'},templates=4)

    def verify_first_adoption_with_owned_resources(self,source_name,donor_name,owner_kinds,*,templates):
        import configuration_export
        import extension_property_states as states
        import external_data
        import module_commit
        import native_object_reader
        from native_storage_file import FileStorage

        fixtures=Path(__file__).with_name('fixtures')
        initial=fixtures/source_name
        donor=fixtures/donor_name
        scratch=self.folder
        target_xml=scratch/'first-adoption-xml'
        initial_xml=scratch/'first-adoption-source'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(initial.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,donor,self.platform,target_xml)
            extension_preparation.reverse_export(compiler,initial,self.platform,initial_xml)
        _,_,inventory,_=configuration_export.inventory(target_xml)
        parents={oid:row['kind'] for oid,row in inventory.items() if row['kind'] in owner_kinds
                 and row['node'].findtext(states.Q+'Properties/'+states.Q+'ObjectBelonging')=='Adopted'}
        children={oid:row['parent_id'] for oid,row in inventory.items() if row['parent_id'] in parents}
        kinds={**parents,**{oid:configuration_export.runtime_kind(inventory[oid],inventory) for oid in children}}
        expected_kinds=[*owner_kinds,*(kind+'Form' for kind in owner_kinds)]
        self.assertCountEqual(kinds.values(),expected_kinds+['Template']*templates)
        branch=set(kinds)
        streams={oid+'.0' for oid in children}
        root=extension_image.read(initial).manifest.root_id
        names={oid:row['name'] for oid,row in inventory.items()}
        relations={oid:{owner:1} for oid,owner in children.items()}
        relations.update({owner:{root:1,**{oid:1 for oid in children if children[oid]==owner}} for owner in parents})
        for label,source,target,added,removed,resource in (
                ('xml',initial,target_xml,branch,set(),None),
                ('donor',initial,target_xml,branch,set(),donor),
                ('remove',donor,initial_xml,set(),branch,None)):
            with self.subTest(stage=label):
                self.folder=scratch/('first-form-owner-'+label)
                self.folder.mkdir()
                self.base=source
                self.working=target
                owners={root:'Configuration',**{oid:kinds[oid] for oid in removed}}
                result,plan=self.prepare_and_plan(owners,names,created=added,removed=removed,
                                                  relations=relations if added else None,resource_cf=resource)
                self.assertEqual(result['plan']['native_records'],dict(
                    added=sorted(added|streams) if added else [],removed=sorted(removed|streams) if removed else [],
                    changed=[root]))
                self.assertCountEqual(plan['plan']['capture_ids'],owners)
                if not added:
                    continue
                packet=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                self.assertEqual(set(packet.entries),{root,*branch})
                with extension_image.open_records(donor,extension_image.read(donor)) as witness:
                    for oid,_,body,owned in external_data.iter_native(packet,branch,partial_externals=True):
                        if oid in parents:
                            docs,_,binding,flags=states.native_state(native.inflate(body),oid)
                            expected=states.native_state(witness[oid],oid)
                            self.assertEqual((binding,list(flags.items())),(expected[2],list(expected[3].items())))
                            kind=parents[oid]
                            groups=native_object_reader.stored_collections(docs,kind)
                            self.assertEqual(groups,native_object_reader.stored_collections(expected[0],kind))
                            form,=groups[metadata_identifiers.class_id(kind+'Form')]
                            default_role=next(iter(states.REFERENCE_TARGETS[kind]))
                            assignments=states.verify_assignments(inventory[oid],inventory,witness[oid])
                            self.assertEqual(assignments[default_role],form)
                            self.assertEqual(states.native_assignments(docs,oid,kind,flags),assignments)
                        else:
                            key=oid+'.0'
                            self.assertEqual(set(owned),{key})
                            actual=native.inflate(owned[key])
                            if kinds[oid]=='Template':
                                self.assertEqual(actual,witness[key])
                            else:
                                module=module_commit.FORM_MODULE_PATH
                                self.assertEqual(module_commit.snapshot_module_text(actual,module).replace('\r\n','\n'),
                                                 module_commit.snapshot_module_text(witness[key],module).replace('\r\n','\n'))

        image=extension_image.read(donor)
        invalid=scratch/'unactivated-adoption.cfe'
        owner=next(iter(parents))
        with extension_image.open_records(donor,image) as records:
            docs,common,_,_=states.native_state(records[owner],owner)
            wrong=states.write_states(docs,common,{states.FORM_OWNER_ADOPTION_STATE:2})
        extension_image.install_records(donor,image,invalid,{owner:wrong})
        self.base=initial
        self.working=target_xml
        with self.assertRaisesRegex(ValueError,'adoption state differs from the native declaration'):
            extension_preparation.prepare(dict(self.request(),resource_cf=str(invalid)))

    def check_own_children_of_adopted_owner(self,kind,name,fixture,form_template):
        import external_data
        from extension_lifecycle import allows_stored_child
        from native_storage_file import FileStorage

        self.base=Path(__file__).with_name('fixtures')/fixture
        self.working=self.folder/'adopted-owner-xml'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
        owner_xml=self.working/(kind+'s')/(name+'.xml')
        original=owner_xml.read_bytes()
        owner=ET.parse(owner_xml).getroot()[0].get('uuid')
        root=extension_image.read(self.base).manifest.root_id
        form,declaration=self.add_owned_form(owner_xml,'CRSLocalForm',kind=kind,make_default=False,
                                            template=form_template)
        form_class=metadata_identifiers.class_id(kind+'Form')
        children={form:kind+'Form'}
        orders={form_class:[form]}
        declarations=[declaration]
        if kind=='Catalog':
            header=owner_xml.read_bytes().partition(b'\r\n\t<Catalog ')[0]
            template,definition,_=self.add_extension_template(owner_xml,'Template',header,'TextDocument',
                                                               'Template.txt',b'CRS adopted catalog template')
            children[template]='Template'
            orders[metadata_identifiers.class_id('Template')]=[template]
            declarations.append(definition)
        names=self.extension_names()
        owner_classes={owner:kind}
        source_owner=dict(id=owner,kind=kind,parent_id=root,node=ET.fromstring(original)[0])
        target_owner=dict(source_owner,node=ET.parse(owner_xml).getroot()[0])
        own_form=dict(kind='Form',parent_id=owner,node=ET.parse(declaration).getroot()[0])
        self.assertTrue(allows_stored_child(own_form,{owner:target_owner},{owner:source_owner},root,False))
        target_owner['node'].find('{*}Properties/{*}ExtendedConfigurationObject').text=str(uuid.uuid4())
        self.assertFalse(allows_stored_child(own_form,{owner:target_owner},{owner:source_owner},root,False))
        relations={owner:{root:1,**dict.fromkeys(children,1)},**{child:{owner:1} for child in children}}
        result,_=self.prepare_and_plan(owner_classes,names,created=children,relations=relations,
                                       retained_collections={owner:orders})
        native_records=children.keys()|{child+'.0' for child in children}
        self.assertCountEqual(result['plan']['native_records']['added'],native_records)
        payload=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,owner_body,_),=external_data.iter_native(payload,{owner},partial_externals=True,
                                                      stream_filter=lambda *_:False)
        compiled=self.folder/'with-own-form-compiled.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(compiled)))
        image=extension_image.read(compiled)
        self.base=self.folder/'with-own-form.cfe'
        extension_image.restore_packed(compiled,image,compiled,image,set(),self.base,
                                      replacements={owner:native.inflate(owner_body)})
        owner_xml.write_bytes(original)
        for definition in declarations:
            definition.unlink()
            shutil.rmtree(definition.with_suffix(''))
        self.folder=self.folder/'form-removal'
        self.folder.mkdir()
        result,_=self.prepare_and_plan({**owner_classes,**children},names,removed=children,
            relations={owner:{root:1}},retained_collections={owner:{cls:[] for cls in orders}})
        self.assertCountEqual(result['plan']['native_records']['removed'],native_records)

    def test_reorders_adopted_catalog_forms_and_templates(self):
        self.base=Path(__file__).with_name('fixtures')/'cfe_adopted_catalog_modules_851.cfe'
        self.working=self.folder/'adopted-catalog'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
        owner_xml,=(self.working/'Catalogs').glob('*.xml')
        owner=ET.parse(owner_xml).getroot()[0].get('uuid')
        forms=[self.add_owned_form(owner_xml,name,kind='Catalog',make_default=False)[0]
               for name in ('CRSFirstForm','CRSSecondForm')]
        header=owner_xml.read_bytes().partition(b'\r\n\t<Catalog ')[0]
        templates=[self.add_extension_template(owner_xml,'Template',header,kind,file,data)[0]
                   for kind,file,data in (('TextDocument','Template.txt',b'first'),('BinaryData','Template.bin',b'\0second'))]
        baseline=self.folder/'registered-children.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(baseline)))
        self.base=baseline
        raw=owner_xml.read_bytes()
        for kind in (b'Form',b'Template'):
            pattern=rb'(?m)^\t\t\t<'+kind+rb'>[^<]+</'+kind+rb'>'
            registrations=re.findall(pattern,raw)
            self.assertEqual(len(registrations),2)
            target=iter(reversed(registrations))
            raw=re.sub(pattern,lambda _:next(target),raw)
        owner_xml.write_bytes(raw)
        children={**dict.fromkeys(forms,'CatalogForm'),**dict.fromkeys(templates,'Template')}
        orders={metadata_identifiers.class_id('CatalogForm'):forms[::-1],
                metadata_identifiers.class_id('Template'):templates[::-1]}
        positions={oid:index for members in orders.values() for index,oid in enumerate(members)}
        result,_=self.prepare_and_plan({owner:'Catalog',**children},self.extension_names(),positions=positions,
                                      retained_collections={owner:orders},collections={owner:orders})
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[owner],removed=[]))

    def test_prepares_default_object_form_of_adopted_catalog(self):
        import external_data
        import extension_property_states as states
        from native_storage_file import FileStorage

        work=self.folder
        self.base=Path(__file__).with_name('fixtures')/'cfe_adopted_catalog_modules_851.cfe'
        self.working=work/'adopted-catalog'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
        parent,=(self.working/'Catalogs').glob('*.xml')
        owner=ET.parse(parent).getroot()[0].get('uuid')
        forms={name:self.add_owned_form(parent,name,kind='Catalog',make_default=False)[0]
               for name in ('CRSFirstForm','CRSSecondForm')}
        seed=work/'registered-forms.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed
        initial=parent.read_bytes()
        role='DefaultObjectForm'
        state=(b'<xr:PropertyState><xr:Property>DefaultObjectForm</xr:Property>'
               b'<xr:State>Extended</xr:State></xr:PropertyState>')
        with extension_image.open_records(seed,extension_image.read(seed)) as records:
            _,_,base,baseline=states.native_state(records[owner],owner)
        for label,name in (('assign','CRSFirstForm'),('replace','CRSSecondForm'),('clear',None)):
            with self.subTest(operation=label):
                self.folder=work/label
                self.folder.mkdir()
                target=initial
                if name is not None:
                    reference=f'<{role}>Catalog.{parent.stem}.Form.{name}</{role}>'.encode()
                    target=target.replace(b'</InternalInfo>',state+b'</InternalInfo>').replace(
                        b'</Properties>',reference+b'</Properties>')
                parent.write_bytes(target)
                result,_=self.prepare_and_plan({owner:'Catalog'},self.extension_names())
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[owner],removed=[]))
                payload=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,_,packed,_),=external_data.iter_native(payload,{owner},partial_externals=True)
                docs,_,binding,flags=states.native_state(native.inflate(packed),owner)
                self.assertEqual(binding,base)
                expected={role:forms[name]} if name is not None else {}
                self.assertEqual(states.native_assignments(docs,owner,'Catalog',flags),expected)
                expected_flags=baseline|({states.STATE_IDS[role]:'3'} if name is not None else {})
                self.assertEqual(list(flags.items()),list(expected_flags.items()))
                next_base=self.folder/'with-assignment.cfe'
                extension_preparation.prepare(dict(self.request(),output_cfe=str(next_base)))
                self.base=next_base
        unregistered=f'<{role}>Catalog.AnotherCatalog.Form.CRSFirstForm</{role}>'.encode()
        parent.write_bytes(initial.replace(b'</InternalInfo>',state+b'</InternalInfo>').replace(
            b'</Properties>',unregistered+b'</Properties>'))
        with self.assertRaisesRegex(ValueError,'is not a registered Form'):
            states.target_projection(extension_preparation.extension_files(self.working))

    def test_creates_and_assigns_default_form_of_adopted_catalog(self):
        work=self.folder
        role='DefaultObjectForm'
        cls=metadata_identifiers.class_id('CatalogForm')
        for existing in (False,True):
            with self.subTest(existing_children=existing):
                self.folder=work/str(existing)
                self.folder.mkdir()
                self.base=Path(__file__).with_name('fixtures')/'cfe_adopted_catalog_modules_851.cfe'
                self.working=self.folder/'adopted-catalog'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base.resolve()))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
                parent,=(self.working/'Catalogs').glob('*.xml')
                owner=ET.parse(parent).getroot()[0].get('uuid')
                root=extension_image.read(self.base).manifest.root_id
                previous_forms=[]
                siblings={}
                if existing:
                    form,_=self.add_owned_form(parent,'CRSInitialForm',kind='Catalog',make_default=False)
                    header=parent.read_bytes().partition(b'\r\n\t<Catalog ')[0]
                    template,_,_=self.add_extension_template(parent,'Template',header,'TextDocument',
                                                               'Template.txt',b'unchanged template')
                    previous_forms.append(form)
                    siblings.update({form:1,template:1})
                    baseline=self.folder/'registered-children.cfe'
                    extension_preparation.prepare(dict(self.request(),output_cfe=str(baseline)))
                    self.base=baseline
                name='CRSZAssignedForm'
                form,_=self.add_owned_form(parent,name,kind='Catalog',make_default=False)
                raw=parent.read_bytes()
                state=(b'<xr:PropertyState><xr:Property>DefaultObjectForm</xr:Property>'
                        b'<xr:State>Extended</xr:State></xr:PropertyState>')
                reference=f'<{role}>Catalog.{parent.stem}.Form.{name}</{role}>'.encode()
                parent.write_bytes(raw.replace(b'</InternalInfo>',state+b'</InternalInfo>').replace(
                    b'</Properties>',reference+b'</Properties>'))
                result,planned=self.prepare_and_plan({owner:'Catalog'},self.extension_names(),created={form},
                    relations={owner:{root:1,**siblings,form:1},form:{owner:1}},
                    retained_collections={owner:{cls:[*previous_forms,form]}},
                    retained_assignments={owner:{role:(None,form)}})
                self.assertEqual(result['plan']['native_records'],dict(added=[form,form+'.0'],changed=[owner],removed=[]))
                self.assertEqual(planned['plan']['capture_ids'],[owner])

    def test_prepares_adopted_owner_form_roles(self):
        import configuration_export
        import external_data
        import extension_property_states as states
        import native_form_roles
        from extension_lifecycle import collection_order
        from native_storage_file import FileStorage

        work=self.folder
        default_template,=(self.working/'CommonForms').glob('*.xml')
        report_fixture='cfe_adopted_report_processor_before_851.cfe'
        older_report_fixture='cfe_adopted_report_processor_form_roles_source_8327.cfe'
        fixtures=(('8.5.1.1529','2.21','Catalog','cfe_adopted_catalog_modules_851.cfe'),
                  ('8.5.1.1529','2.21','Document','cfe_adopted_document_target_851.cfe'),
                  ('8.5.1.1529','2.21','Report',report_fixture),
                  ('8.5.1.1529','2.21','DataProcessor',report_fixture),
                  ('8.3.27.2342','2.20','Catalog','cfe_adopted_catalog_form_roles_source_8327.cfe'),
                  ('8.3.27.2342','2.20','Document','cfe_adopted_document_form_roles_source_8327.cfe'),
                  ('8.3.27.2342','2.20','Report',older_report_fixture),
                  ('8.3.27.2342','2.20','DataProcessor',older_report_fixture))
        for platform,xml_version,kind,fixture in fixtures:
            with self.subTest(platform=platform,kind=kind):
                self.platform=platform
                self.folder=work/(kind+'-'+platform)
                self.folder.mkdir()
                self.base=Path(__file__).with_name('fixtures')/fixture
                self.working=self.folder/'adopted-owner'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base.resolve()))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
                parent,=(self.working/(kind+'s')).glob('*.xml')
                declaration=ET.parse(parent).getroot()
                self.assertEqual(declaration.get('version'),xml_version)
                local_template=next(parent.with_suffix('').glob('Forms/*.xml'),default_template)
                form_template=next((self.working/'CommonForms').glob('*.xml'),local_template)
                self.assertEqual(ET.parse(form_template).getroot().get('version'),xml_version)
                owner=declaration[0].get('uuid')
                root=extension_image.read(self.base).manifest.root_id
                _,_,inventory,_=configuration_export.inventory(self.working)
                initial_forms=collection_order(inventory,owner,'Form')
                siblings={oid:1 for oid,row in inventory.items() if row['parent_id']==owner}
                forms={name:self.add_owned_form(parent,name,kind=kind,make_default=False,template=form_template)[0]
                       for name in ('CRSZFirstForm','CRSZSecondForm')}
                roles=list(native_form_roles.profiles()[kind]['properties'])
                short_report=kind=='Report' and platform=='8.3.27.2342'
                if short_report:
                    roles.remove('AuxiliaryVariantForm')
                names=list(forms)
                assigned={role:names[index%2] for index,role in enumerate(roles)}
                source=parent.read_bytes()

                def set_roles(values):
                    registrations=''.join(f'<xr:PropertyState><xr:Property>{role}</xr:Property>'
                        '<xr:State>Extended</xr:State></xr:PropertyState>' for role in values)
                    properties=''.join(f'<{role}>{kind}.{parent.stem}.Form.{name}</{role}>' for role,name in values.items())
                    raw,count=re.subn(rb'(?m)^\t\t</InternalInfo>',lambda match:registrations.encode()+match[0],source)
                    self.assertEqual(count,1)
                    raw,count=re.subn(rb'(?m)^\t\t</Properties>',lambda match:properties.encode()+match[0],raw)
                    self.assertEqual(count,1)
                    parent.write_bytes(raw)

                if short_report:
                    set_roles(dict(assigned,AuxiliaryVariantForm=names[0]))
                    with self.assertRaisesRegex(ValueError,'no assignment slot: AuxiliaryVariantForm'):
                        extension_preparation.prepare(self.request())
                set_roles(assigned)
                targets={role:forms[name] for role,name in assigned.items()}
                form_class=metadata_identifiers.class_id(kind+'Form')
                child_ids=set(forms.values())
                relations={owner:{root:1,**siblings,**dict.fromkeys(child_ids,1)},**{oid:{owner:1} for oid in child_ids}}
                result,_=self.prepare_and_plan({owner:kind},self.extension_names(),created=child_ids,relations=relations,
                    retained_collections={owner:{form_class:[*initial_forms,*forms.values()]}},
                    retained_assignments={owner:{role:(None,oid) for role,oid in targets.items()}})
                self.assertCountEqual(result['plan']['native_records']['added'],child_ids|{oid+'.0' for oid in child_ids})
                current=self.folder/'assigned.cfe'
                extension_preparation.prepare(dict(self.request(),output_cfe=str(current)))
                self.base=current

                self.folder=self.folder/'change-roles'
                self.folder.mkdir()
                changed={roles[0]:names[1]}
                set_roles(changed)
                result,_=self.prepare_and_plan({owner:kind},self.extension_names())
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[owner],removed=[]))
                payload=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,_,packed,_),=external_data.iter_native(payload,{owner},partial_externals=True)
                docs,_,_,flags=states.native_state(native.inflate(packed),owner)
                if short_report:
                    self.assertEqual(native.val(docs[0][1][0]),'19')
                    self.assertEqual(len(docs[0][1]),18)
                self.assertEqual(states.native_assignments(docs,owner,kind,flags),
                                 {role:forms[name] for role,name in changed.items()})

    def test_assigns_switches_and_clears_adopted_report_main_composition_schema(self):
        import configuration_export
        import extension_property_states as states
        import external_data
        from extension_lifecycle import collection_order
        from native_storage_file import FileStorage

        fixtures=Path(__file__).with_name('fixtures')
        self.base=fixtures/'cfe_first_adopted_report_processor_with_children_851.cfe'
        donor=fixtures/'cfe_adopted_report_main_composition_851.cfe'
        work=self.folder
        self.working=work/'assigned-report'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,donor,self.platform,self.working)
        _,_,inventory,_=configuration_export.inventory(self.working)
        parent=self.working/'Reports'/'CRSFormOwnerReport.xml'
        report=inventory[ET.parse(parent).getroot()[0].get('uuid')]
        owner=report['id']
        text,first,second=collection_order(inventory,owner,'Template')
        form,=collection_order(inventory,owner,'Form')
        root=extension_image.read(self.base).manifest.root_id
        relations={owner:dict.fromkeys((root,form,text,first,second),1),
                   first:{owner:1},second:{owner:1}}
        added={first,second}
        field='MainDataCompositionSchema'
        state=states.STATE_IDS[field]
        original=parent.read_bytes()

        def verify(folder, schema, new_ids):
            payload=external_data.VersionIndex(FileStorage(folder/'prepared-storage.bin'))
            self.assertEqual(payload.entries.keys(),{owner,*new_ids})
            (_,_,packed,_),=external_data.iter_native(payload,{owner},partial_externals=True)
            docs,_,_,flags=states.native_state(native.inflate(packed),owner)
            expected={'DefaultForm':form}
            if schema is not None:
                expected[field]=schema
            self.assertEqual(states.native_assignments(docs,owner,'Report',flags),expected)
            self.assertEqual(flags.get(state),'3' if schema else None)
            self.assertEqual(flags[states.FORM_OWNER_ADOPTION_STATE],'3')

        for label,resource in (('assign-xml',None),('assign-donor',donor)):
            with self.subTest(stage=label):
                self.folder=work/label
                self.folder.mkdir()
                result,plan=self.prepare_and_plan({owner:'Report'},self.extension_names(),created=added,
                    relations=relations,resource_cf=resource,
                    retained_collections={owner:{metadata_identifiers.class_id('Template'):[text,first,second]}},
                    retained_assignments={owner:{field:(None,first),'DefaultForm':(form,form)}})
                self.assertEqual(plan['plan']['capture_ids'],[owner])
                self.assertCountEqual(result['plan']['native_records']['added'],added|{oid+'.0' for oid in added})
                self.assertEqual(result['plan']['native_records']['changed'],[owner])
                verify(self.folder,first,added)

        self.base=donor
        assignment=report['node'].findtext(f'{states.Q}Properties/{states.Q}{field}')
        self.assertTrue(assignment.endswith('.'+inventory[first]['name']))
        prefix=assignment.rsplit('.',1)[0]+'.'
        for label,target in (('wrong-template',text),('switch',second),('clear',None)):
            with self.subTest(stage=label):
                self.folder=work/label
                self.folder.mkdir()
                replacement=(f'<{field}>{prefix}{inventory[target]["name"]}</{field}>'
                             if target else '')
                raw,count=re.subn(f'<{field}>[^<]*</{field}>'.encode(),replacement.encode(),original)
                self.assertEqual(count,1)
                if target is None:
                    flag=rf'<xr:PropertyState[^>]*>\s*<xr:Property>{field}</xr:Property>\s*<xr:State>Extended</xr:State>\s*</xr:PropertyState>'
                    raw,count=re.subn(flag.encode(),b'',raw)
                    self.assertEqual(count,1)
                parent.write_bytes(raw)
                if target==text:
                    with self.assertRaisesRegex(ValueError,'not a registered Template'):
                        extension_preparation.prepare(self.request())
                    continue
                result,plan=self.prepare_and_plan({owner:'Report'},self.extension_names())
                self.assertEqual(plan['plan']['capture_ids'],[owner])
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[owner],removed=[]))
                verify(self.folder,target,set())
                if target:
                    compiled=self.folder/'switched.cfe'
                    extension_preparation.prepare(dict(self.request(),output_cfe=str(compiled)))
                    self.base=compiled

    def test_composes_adopted_inline_data_and_stored_templates_in_one_packet(self):
        self.verify_adopted_report_child_edits('cfe_adopted_report_inline_data_and_schema_851.cfe')

    def test_composes_adopted_report_properties_and_child_edits(self):
        self.verify_adopted_report_child_edits('cfe_adopted_report_properties_data_and_schema_851.cfe')

    def test_composes_adopted_report_rename_and_child_edits(self):
        self.verify_adopted_report_child_edits('cfe_renamed_adopted_report_with_children_851.cfe')

    def test_prepares_adopted_report_rename_without_rewriting_children(self):
        import extension_identity_projection
        import extension_property_states as states

        fixtures=Path(__file__).with_name('fixtures')
        self.base=fixtures/'cfe_first_adopted_report_processor_with_children_851.cfe'
        self.working=self.folder/'adopted-report-xml'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
        path=self.working/'Reports'/'CRSFormOwnerReport.xml'
        declaration=ET.parse(path).getroot()[0]
        owner=declaration.get('uuid')
        binding=declaration.findtext(states.Q+'Properties/'+states.Q+'ExtendedConfigurationObject')
        names=self.extension_names()
        renamed='CRSRenamedBorrowedReport'
        changed=self.rename_extension_root_declaration(path,renamed)
        with extension_image.open_records(self.base,extension_image.read(self.base)) as original:
            expected=extension_identity_projection.change_name(original[owner],owner,names[owner],renamed)
        documents=native.Parser(expected.decode('utf-8-sig')).documents()
        result,plan=self.prepare_and_plan({owner:'Report'},names,renamed={owner:renamed},
                                          expected_bodies={owner:documents})
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[owner],removed=[]))
        self.assertEqual(plan['plan']['capture_ids'],[owner])
        self.assertEqual(states.native_state(expected,owner,renamed)[2],binding)

        raw=changed.read_bytes()
        altered=raw.replace(binding.encode(),str(uuid.uuid4()).encode(),1)
        self.assertNotEqual(altered,raw)
        changed.write_bytes(altered)
        with self.assertRaisesRegex(ValueError,'rename changes the adopted base binding'):
            extension_preparation.prepare(self.request())

    def verify_adopted_report_child_edits(self,donor_name):
        import configuration_export
        import extension_property_states as states
        import external_data
        import native_features
        from extension_lifecycle import collection_order
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        initial=fixtures/'cfe_first_adopted_report_processor_with_children_851.cfe'
        donor=fixtures/donor_name
        images={path:extension_image.read(path) for path in (initial,donor)}
        targets={path:work/label for path,label in ((initial,'source-xml'),(donor,'combined-xml'))}
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(initial.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            for path,target in targets.items():
                extension_preparation.reverse_export(compiler,path,self.platform,target)
        report='Reports/CRSFormOwnerReport.xml'
        owner=ET.parse(targets[initial]/report).getroot()[0].get('uuid')
        root=images[initial].manifest.root_id
        inventories={path:configuration_export.inventory(target)[2] for path,target in targets.items()}
        owned=set(collection_order(inventories[donor],owner,'Template'))-set(images[initial].records)
        streams=owned|{oid+'.0' for oid in owned}
        layout=extension_properties.data_layout('Report',self.platform)

        for label,source,target,added,removed,resource in (
                ('add',initial,donor,owned,set(),None),
                ('resource-cfe',initial,donor,owned,set(),donor),
                ('remove',donor,initial,set(),owned,None)):
            with self.subTest(stage=label):
                self.folder=work/label
                self.folder.mkdir()
                self.base=source
                self.working=targets[target]
                inventory=inventories[target]
                children={oid for oid,row in inventory.items() if row['parent_id']==owner}
                relations={owner:dict.fromkeys({root,*children},1),**{oid:{owner:1} for oid in added}}
                with extension_image.open_records(target,images[target]) as records:
                    expected=records[owner]
                expected_docs=native.Parser(expected.decode('utf-8-sig')).documents()
                features=list(native_features.features(expected_docs[0],layout))
                owners={owner:'Report',**dict.fromkeys(removed,'Template')}
                names={oid:row['name'] for oid,row in (inventory|inventories[source]).items()}
                renamed={owner:inventory[owner]['name']} if inventory[owner]['name']!=names[owner] else {}
                result,plan=self.prepare_and_plan(owners,names,created=added,
                    removed=removed,resource_cf=resource,relations=relations,features={owner:features},
                    expected_bodies={owner:expected_docs},renamed=renamed)
                self.assertCountEqual(plan['plan']['capture_ids'],{owner,*removed})
                self.assertEqual({oid:item['name'] for oid,item in
                                  result['plan'].get('renamed_declarations',{}).items()},renamed)
                self.assertEqual(result['plan']['native_records'],dict(
                    added=sorted(streams) if added else [],removed=sorted(streams) if removed else [],
                    changed=[owner]))
                storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                self.assertEqual(storage.entries.keys(),{owner,*added})
                self.assertIn('DefaultForm',states.verify_assignments(inventory[owner],inventory,expected))

    def test_creates_extension_templates_with_complete_assets(self):
        import external_data
        from native_storage_file import FileStorage

        root,owner,templates=self.add_extension_templates(native_report=True)
        with extension_image.open_records(self.base,extension_image.read(self.base)) as original:
            old_fields=native.Parser(original[owner].decode('utf-8-sig')).documents()[0][1]
        self.assertEqual(native.val(old_fields[0]),'20')
        parents={root:'Configuration',owner:'Report'}
        relations={oid:{root if kind=='CommonTemplate' else owner:1} for oid,(kind,_,_) in templates.items()}
        relations[owner]={root:1,**{oid:1 for oid,(kind,_,_) in templates.items() if kind=='Template'}}
        result,planned=self.prepare_and_plan(parents,self.extension_names(),created=templates,relations=relations)
        self.assertCountEqual(result['plan']['new_ids'],templates)
        self.assertCountEqual(result['plan']['native_records']['added'],set(templates)|{oid+'.0' for oid in templates})
        self.assertCountEqual(planned['plan']['capture_ids'],parents)
        self.assertEqual(result['plan']['preserved_report_layout_ids'],[owner])
        storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,packed,_),=external_data.iter_native(storage,{owner},stream_filter=lambda *_:False)
        fields=native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()[0][1]
        self.assertEqual(native.render(fields),native.render(old_fields))
        self.assertEqual(native.val(fields[-1]),native.ZERO)
        for oid,(_,definition,asset) in templates.items():
            if definition.stem.endswith('HTMLDocument'):
                expected=[asset,asset.with_suffix('')/'index.html',asset.with_suffix('')/'_files/a.bin']
                self.assertCountEqual(result['plan']['record_outputs'][oid+'.0'],
                                      [path.relative_to(self.working).as_posix() for path in expected])

    def test_existing_extension_report_keeps_layout_20_when_adding_default_form(self):
        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        report,=(self.working/'Reports').glob('*.xml')
        owner=ET.parse(report).getroot()[0].get('uuid')
        form,_=self.add_owned_form(report)
        relations={owner:{root:1,form:1},form:{owner:1}}
        result,planned=self.prepare_and_plan({owner:'Report'},self.extension_names(),created=[form],relations=relations)
        self.assertEqual(result['plan']['preserved_report_layout_ids'],[owner])
        self.assertCountEqual(result['plan']['native_records']['added'],[form,form+'.0'])
        self.assertEqual(result['plan']['native_records']['changed'],[owner])
        self.assertEqual(planned['plan']['capture_ids'],[owner])

    def test_report_layout_preservation_rejects_an_occupied_auxiliary_variant_slot(self):
        report,=(self.working/'Reports').glob('*.xml')
        owner=ET.parse(report).getroot()[0].get('uuid')
        with extension_image.open_records(self.base,extension_image.read(self.base)) as original:
            docs=native.Parser(original[owner].decode('utf-8-sig')).documents()
        fields=docs[0][1]
        self.assertEqual(native.val(fields[0]),'20')
        fields[-1]=native.atom(str(uuid.uuid4()))
        source=native.native_body_bytes(docs)
        fields[0]=native.atom('19')
        fields.pop()
        candidate=native.native_body_bytes(docs)
        with self.assertRaisesRegex(ValueError,'unverified AuxiliaryVariantForm'):
            extension_properties.preserve_report_layout(source,candidate,report.read_bytes(),owner)

    def test_updates_extension_templates_from_complete_assets(self):
        _,_,templates=self.add_extension_templates()
        seeded=self.folder/'with-extension-templates.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base=seeded
        for _,definition,asset in templates.values():
            if definition.stem.endswith('HTMLDocument'):
                html=asset.with_suffix('')/'index.html'
                html.write_bytes(html.read_bytes().replace(b'Original',b'Updated'))
                attachment=html.parent/'_files/a.bin'
                attachment.write_bytes(b'\x00\xffchanged attachment')
            elif definition.stem.endswith('SpreadsheetDocument'):
                original=asset.read_bytes()
                updated=original.replace(b'Original cell',b'Changed cell')
                self.assertNotEqual(original,updated)
                asset.write_bytes(updated)
            else:
                asset.write_bytes(asset.read_bytes()+b' updated')
        owners={oid:kind for oid,(kind,_,_) in templates.items()}
        result,planned=self.prepare_and_plan(owners,self.extension_names())
        self.assertCountEqual(result['plan']['changed_ids'],owners)
        self.assertCountEqual(result['plan']['native_records']['changed'],[oid+'.0' for oid in owners])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_removes_extension_templates_and_owner_branch(self):
        root,owner,templates=self.add_extension_templates(report_form=True)
        report=self.working/'Reports/CRSExtensionNewReport.xml'
        declaration,=report.with_suffix('').glob('Forms/*.xml')
        form=ET.parse(declaration).getroot()[0].get('uuid')
        names=self.extension_names()
        seeded=self.folder/'extension-template-branch.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base=seeded
        config=self.working/'Configuration.xml'
        registrations=[('Report',report.stem),*((kind,path.stem) for kind,path,_ in templates.values() if kind=='CommonTemplate')]
        raw=config.read_bytes()
        for kind,name in registrations:
            entry=f'<{kind}>{name}</{kind}>'.encode()
            raw,count=re.subn(rb'(?m)^\t\t\t'+re.escape(entry)+rb'\r?\n',b'',raw,count=1)
            self.assertEqual(count,1)
        config.write_bytes(raw)
        report.unlink()
        shutil.rmtree(report.with_suffix(''))
        shutil.rmtree(self.working/'CommonTemplates')
        owners={root:'Configuration',owner:'Report',form:'ReportForm',
                **{oid:kind for oid,(kind,_,_) in templates.items()}}
        removed=owners.keys()-{root}
        result,planned=self.prepare_and_plan(owners,names,removed=removed)
        self.assertCountEqual(result['plan']['removed_ids'],removed)
        streams={oid+'.0' for oid in removed}|{owner+'.2'}
        self.assertCountEqual(result['plan']['native_records']['removed'],removed|streams)
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_creates_extension_schemas_with_generated_catalog_type(self):
        root,owner,catalog,templates,_,_=self.add_extension_schemas()
        relations={oid:{root if kind=='CommonTemplate' else owner:1,catalog:0} for oid,(kind,_,_) in templates.items()}
        relations[owner]={root:1,**{oid:1 for oid,(kind,_,_) in templates.items() if kind=='Template'}}
        parents={root:'Configuration',owner:'Report'}
        result,planned=self.prepare_and_plan(parents,self.extension_names(),created=templates,relations=relations)
        self.assertCountEqual(result['plan']['new_ids'],templates)
        self.assertCountEqual(result['plan']['native_records']['added'],set(templates)|{oid+'.0' for oid in templates})
        self.assertCountEqual(planned['plan']['capture_ids'],parents)

    def test_updates_extension_schema_type_relations_in_both_directions(self):
        root,owner,catalog,templates,typed,untyped=self.add_extension_schemas()
        common,=(oid for oid,(kind,_,_) in templates.items() if kind=='CommonTemplate')
        owned,=(oid for oid in templates if oid!=common)
        templates[common][2].write_bytes(untyped)
        seeded=self.folder/'with-extension-schemas.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base=seeded
        templates[common][2].write_bytes(typed)
        templates[owned][2].write_bytes(untyped)
        module=next(iter(self.module)).partition('.')[0]
        incoming={common:{module:0},owned:{catalog:0,module:0}}
        relations={common:{root:1,catalog:0,module:0},owned:{owner:1,module:0}}
        owners={oid:kind for oid,(kind,_,_) in templates.items()}
        result,planned=self.prepare_and_plan(owners,self.extension_names(),incoming=incoming,relations=relations)
        self.assertCountEqual(result['plan']['changed_ids'],owners)
        self.assertCountEqual(result['plan']['native_records']['changed'],[oid+'.0' for oid in owners])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_removes_extension_schema_templates_and_streams(self):
        root,owner,catalog,templates,_,_=self.add_extension_schemas()
        names=self.extension_names()
        seeded=self.folder/'extension-schemas-to-remove.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base=seeded
        report,=(self.working/'Reports').glob('*.xml')
        self.remove_extension_templates(templates,report)
        owners={root:'Configuration',owner:'Report',**{oid:kind for oid,(kind,_,_) in templates.items()}}
        incoming={oid:{catalog:0} for oid in templates}
        result,planned=self.prepare_and_plan(owners,names,removed=templates,incoming=incoming,relations={owner:{root:1}})
        self.assertCountEqual(result['plan']['removed_ids'],templates)
        self.assertCountEqual(result['plan']['native_records']['removed'],set(templates)|{oid+'.0' for oid in templates})
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_extension_schema_edit_rejects_missing_source_relation(self):
        from agent_cli import CLIError

        _,_,_,templates,typed,_=self.add_extension_schemas()
        seeded=self.folder/'schemas-with-source-types.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base=seeded
        oid,=(oid for oid,(kind,_,_) in templates.items() if kind=='CommonTemplate')
        updated=typed.replace('ВЫБРАТЬ 1 КАК Code'.encode(),'ВЫБРАТЬ 2 КАК Code'.encode())
        self.assertNotEqual(updated,typed)
        templates[oid][2].write_bytes(updated)
        with self.assertRaisesRegex(CLIError,'template source relations differ from its verified stream'):
            self.prepare_and_plan({oid:'CommonTemplate'},self.extension_names())
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def add_extension_schemas(self):
        from test_template_resources import schema_xml

        _,branches=self.add_catalog_and_document(form_kinds=())
        catalog,_,declaration=branches['Catalog']
        seeded=self.folder/'with-extension-catalog.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base=seeded
        header=b'\xef\xbb\xbf<?xml version="1.0" encoding="UTF-8"?>\r\n'
        typed=header+schema_xml(parameter_type='CatalogRef.'+declaration.stem)
        untyped=header+schema_xml()
        root,owner,templates=self.add_extension_templates(native_report=True,versioned=False,
            variants=(('DataCompositionSchema','Template.xml',typed),))
        return root,owner,catalog,templates,typed,untyped

    def test_creates_extension_appearance_and_graphical_templates(self):
        root,owner,style,templates,_=self.add_extension_graphical_templates()
        parents={root:'Configuration',owner:'Report'}
        relations={oid:{root if kind=='CommonTemplate' else owner:1,style:0} for oid,(kind,_,_) in templates.items()}
        relations[owner]={root:1,**{oid:1 for oid,(kind,_,_) in templates.items() if kind=='Template'}}
        result,planned=self.prepare_and_plan(parents,self.extension_names(),created=templates,relations=relations)
        self.assertCountEqual(result['plan']['new_ids'],templates)
        self.assertCountEqual(result['plan']['native_records']['added'],set(templates)|{oid+'.0' for oid in templates})
        self.assertCountEqual(planned['plan']['capture_ids'],parents)
        for oid,(_,declaration,asset) in templates.items():
            if declaration.stem.endswith('GraphicalSchema'):
                files=[asset,asset.with_suffix('')/'Items/BeginRoute/Picture.png']
                self.assertCountEqual(result['plan']['record_outputs'][oid+'.0'],
                                      [path.relative_to(self.working).as_posix() for path in files])

    def test_updates_extension_template_styles_and_graphical_companions(self):
        import struct
        import zlib

        root,owner,style,templates,picture_tag=self.add_extension_graphical_templates()
        seeded=self.folder/'with-extension-graphical-templates.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base=seeded
        module=next(iter(self.module)).partition('.')[0]
        owners={oid:kind for oid,(kind,_,_) in templates.items()}
        incoming={oid:{style:0,module:0} for oid in owners}
        relations={}
        removed_picture=None
        for oid,(kind,declaration,asset) in templates.items():
            relations[oid]={root if kind=='CommonTemplate' else owner:1,module:0}
            if declaration.stem.endswith('DataCompositionAppearanceTemplate'):
                asset.write_bytes(asset.read_bytes().replace(b'style:TemplateColor',b'#123456'))
            else:
                picture=asset.with_suffix('')/'Items/BeginRoute/Picture.png'
                if kind=='CommonTemplate':
                    # Preserve the image format while changing only the companion payload.
                    tag=b'tEXtComment\0Edited by CRS'
                    chunk=struct.pack('>I',len(tag)-4)+tag+struct.pack('>I',zlib.crc32(tag))
                    raw=picture.read_bytes()
                    picture.write_bytes(raw[:-12]+chunk+raw[-12:])
                    relations[oid][style]=0
                else:
                    asset.write_bytes(asset.read_bytes().replace(picture_tag,b'<Picture/>').replace(
                        b'>style:TemplateColor<',b'>style:FormTextColor<'))
                    picture.unlink()
                    removed_picture=(oid,picture.relative_to(self.working).as_posix())
        result,planned=self.prepare_and_plan(owners,self.extension_names(),incoming=incoming,relations=relations)
        self.assertCountEqual(result['plan']['changed_ids'],owners)
        self.assertCountEqual(result['plan']['native_records']['changed'],[oid+'.0' for oid in owners])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)
        oid,path=removed_picture
        self.assertIn(path,result['plan']['record_outputs'][oid+'.0'])

    def test_removes_extension_appearance_and_graphical_templates(self):
        root,owner,style,templates,_=self.add_extension_graphical_templates()
        names=self.extension_names()
        seeded=self.folder/'with-templates-to-remove.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base=seeded
        report,=(self.working/'Reports').glob('*.xml')
        self.remove_extension_templates(templates,report)
        owners={root:'Configuration',owner:'Report',**{oid:kind for oid,(kind,_,_) in templates.items()}}
        incoming={oid:{style:0} for oid in templates}
        result,planned=self.prepare_and_plan(owners,names,removed=templates,incoming=incoming,relations={owner:{root:1}})
        self.assertCountEqual(result['plan']['removed_ids'],templates)
        self.assertCountEqual(result['plan']['native_records']['removed'],set(templates)|{oid+'.0' for oid in templates})
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def remove_extension_templates(self,templates,report):
        for kind,declaration,_ in templates.values():
            parent=self.working/'Configuration.xml' if kind=='CommonTemplate' else report
            entry=f'<{kind}>{declaration.stem}</{kind}>'.encode()
            raw,count=re.subn(rb'(?m)^\t\t\t'+re.escape(entry)+rb'\r?\n',b'',parent.read_bytes(),count=1)
            self.assertEqual(count,1)
            parent.write_bytes(raw.replace(b'<ChildObjects>\r\n\t\t</ChildObjects>',b'<ChildObjects/>',1))
            declaration.unlink()
            shutil.rmtree(declaration.with_suffix(''))

    def add_extension_graphical_templates(self):
        from test_graphical_templates import GraphicalTemplateTests
        from test_template_resources import TemplateResourceTests,appearance_xml

        graph=GraphicalTemplateTests()
        self.addCleanup(graph.doCleanups)
        graph.setUp()
        graphical=graph.normalized_decoration().replace(b'>style:FormTextColor<',b'>style:TemplateColor<')
        picture_tag=(b'<Picture>\r\n\t\t\t\t\t<Abs xmlns="http://v8.1c.ru/8.3/xcf/readable">Picture.png</Abs>\r\n'
                     b'\t\t\t\t\t<LoadTransparent xmlns="http://v8.1c.ru/8.3/xcf/readable">false</LoadTransparent>\r\n\t\t\t\t</Picture>')
        with_picture=graphical.replace(b'<Picture/>',picture_tag,1)
        self.assertNotEqual(graphical,with_picture)
        appearance_fixture=TemplateResourceTests()
        self.addCleanup(appearance_fixture.doCleanups)
        appearance_fixture.setUp()
        _,source=appearance_fixture.source('DataCompositionAppearanceTemplate',appearance_xml())
        appearance=source.read_bytes().replace(b'#123456',b'style:TemplateColor')

        self.versioned_source()
        style,_=self.add_extension_style_item()
        source=self.folder/'with-extension-style.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base=source

        root,owner,templates=self.add_extension_templates(native_report=True,versioned=False,variants=(
            ('DataCompositionAppearanceTemplate','Template.xml',appearance),('GraphicalSchema','Template.xml',with_picture)))
        for _,declaration,asset in templates.values():
            if declaration.stem.endswith('GraphicalSchema'):
                picture=asset.with_suffix('')/'Items/BeginRoute/Picture.png'
                picture.parent.mkdir(parents=True)
                picture.write_bytes(base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII='))
        return root,owner,style,templates,picture_tag

    def add_extension_style_item(self):
        report,=(self.working/'Reports').glob('*.xml')
        prefix=report.read_bytes().partition(b'\r\n\t<Report ')[0]
        style=str(uuid.uuid4())
        path=self.working/'StyleItems/TemplateColor.xml'
        path.parent.mkdir()
        definition=(f'\r\n\t<StyleItem uuid="{style}">\r\n\t\t<Properties>\r\n\t\t\t<Name>TemplateColor</Name>\r\n'
                    '\t\t\t<Synonym/>\r\n\t\t\t<Comment/>\r\n\t\t\t<Type>Color</Type>\r\n'
                    '\t\t\t<Value xsi:type="v8ui:Color">#FFFFFF</Value>\r\n\t\t</Properties>\r\n\t</StyleItem>\r\n</MetaDataObject>')
        path.write_bytes(prefix+definition.encode())
        self.register_extension_child(self.working/'Configuration.xml','StyleItem',path.stem)
        return style,path

    def add_extension_common_picture(self):
        from test_object_resources import ObjectResourceTests

        report,=(self.working/'Reports').glob('*.xml')
        prefix=report.read_bytes().partition(b'\r\n\t<Report ')[0]
        picture=str(uuid.uuid4())
        path=self.working/'CommonPictures/ExtensionPicture.xml'
        path.parent.mkdir()
        definition=(f'\r\n\t<CommonPicture uuid="{picture}">\r\n\t\t<Properties>\r\n\t\t\t<Name>ExtensionPicture</Name>\r\n'
                    '\t\t\t<Synonym/>\r\n\t\t\t<Comment/>\r\n\t\t\t<AvailabilityForChoice>true</AvailabilityForChoice>\r\n'
                    '\t\t\t<AvailabilityForAppearance>true</AvailabilityForAppearance>\r\n\t\t</Properties>\r\n\t</CommonPicture>\r\n</MetaDataObject>')
        path.write_bytes(prefix+definition.encode())
        self.register_extension_child(self.working/'Configuration.xml','CommonPicture',path.stem)
        primary=path.with_suffix('')/'Ext/Picture.xml'
        binary=primary.with_suffix('')/'Picture.png'
        binary.parent.mkdir(parents=True)
        primary.write_bytes(b'\xef\xbb\xbf<?xml version="1.0" encoding="UTF-8"?>\r\n'
            b'<ExtPicture xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" '
            b'xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" version="2.21">\r\n'
            b'\t<Picture>\r\n\t\t<xr:Abs>Picture.png</xr:Abs>\r\n\t\t<xr:LoadTransparent>false</xr:LoadTransparent>\r\n\t</Picture>\r\n</ExtPicture>')
        binary.write_bytes(ObjectResourceTests.png((255,0,0)))
        return picture,path,binary

    def test_creates_extension_common_picture_and_style_item(self):
        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        style,_=self.add_extension_style_item()
        picture,_,binary=self.add_extension_common_picture()
        created={style,picture}
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created=created,
                                             relations={oid:{root:1} for oid in created})
        self.assertCountEqual(result['plan']['new_ids'],created)
        self.assertCountEqual(result['plan']['native_records']['added'],created|{picture+'.0'})
        self.assertCountEqual(result['plan']['record_outputs'][picture+'.0'],
            [path.relative_to(self.working).as_posix() for path in (binary,binary.parent.with_suffix('.xml'))])
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def test_updates_extension_visual_assets_with_retained_templates_and_root_edit(self):
        from test_object_resources import ObjectResourceTests

        root,_,style,templates,_=self.add_extension_graphical_templates()
        picture,picture_path,binary=self.add_extension_common_picture()
        source=self.folder/'with-visual-assets-and-dependents.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base=source
        style_path=self.working/'StyleItems/TemplateColor.xml'
        style_path.write_bytes(style_path.read_bytes().replace(b'#FFFFFF',b'#123456'))
        picture_path.write_bytes(picture_path.read_bytes().replace(b'<Comment/>',b'<Comment>Updated picture</Comment>',1))
        binary.write_bytes(ObjectResourceTests.png((0,255,0)))
        config=self.working/'Configuration.xml'
        config.write_bytes(config.read_bytes().replace(b'<Version>1.2.3.4</Version>',b'<Version>1.2.3.5</Version>',1))
        owners={root:'Configuration',picture:'CommonPicture',style:'StyleItem'}
        incoming={oid:{style:0} for oid in templates}
        result,planned=self.prepare_and_plan(owners,self.extension_names(),incoming=incoming)
        self.assertCountEqual(result['plan']['changed_ids'],owners)
        self.assertCountEqual(result['plan']['native_records']['changed'],[root,picture,picture+'.0',style])
        self.assertCountEqual(result['plan']['recompiled_visual_records'],[picture+'.0',style])
        self.assertEqual(planned['plan']['configuration_version'],'1.2.3.5')

    def test_removes_extension_common_picture_and_style_item(self):
        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        style,style_path=self.add_extension_style_item()
        picture,picture_path,_=self.add_extension_common_picture()
        names=self.extension_names()
        source=self.folder/'with-visual-assets-to-remove.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base=source
        config=self.working/'Configuration.xml'
        raw=config.read_bytes()
        for kind,path in (('StyleItem',style_path),('CommonPicture',picture_path)):
            registration=f'\t\t\t<{kind}>{path.stem}</{kind}>\r\n'.encode()
            self.assertIn(registration,raw)
            raw=raw.replace(registration,b'',1)
            path.unlink()
        config.write_bytes(raw)
        shutil.rmtree(picture_path.with_suffix(''))
        owners={root:'Configuration',style:'StyleItem',picture:'CommonPicture'}
        result,planned=self.prepare_and_plan(owners,names,removed=[style,picture])
        self.assertCountEqual(result['plan']['removed_ids'],[style,picture])
        self.assertCountEqual(result['plan']['native_records']['removed'],[style,picture,picture+'.0'])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def add_extension_role(self):
        config=self.working/'Configuration.xml'
        prefix=config.read_bytes().partition(b'\r\n\t<Configuration ')[0]
        role=str(uuid.uuid4())
        definition=self.working/'Roles/ExtensionFormRole.xml'
        definition.parent.mkdir()
        body=(f'\r\n\t<Role uuid="{role}">\r\n\t\t<Properties>\r\n\t\t\t<Name>{definition.stem}</Name>\r\n'
              '\t\t\t<Synonym/>\r\n\t\t\t<Comment/>\r\n\t\t</Properties>\r\n\t</Role>\r\n</MetaDataObject>')
        definition.write_bytes(prefix+body.encode())
        self.register_extension_child(config,'Role',definition.stem)
        rights=definition.with_suffix('')/'Ext/Rights.xml'
        rights.parent.mkdir(parents=True)
        form_name=next(iter(self.form.values())).split('/')[1]
        empty=(b'\xef\xbb\xbf<?xml version="1.0" encoding="UTF-8"?>\r\n'
               b'<Rights xmlns="http://v8.1c.ru/8.2/roles" xmlns:xs="http://www.w3.org/2001/XMLSchema" '
               b'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:type="Rights" version="2.21">\r\n'
               b'\t<setForNewObjects>false</setForNewObjects>\r\n'
               b'\t<setForAttributesByDefault>true</setForAttributesByDefault>\r\n'
               b'\t<independentRightsOfChildObjects>false</independentRightsOfChildObjects>\r\n</Rights>')
        view=(f'\t<object>\r\n\t\t<name>CommonForm.{form_name}</name>\r\n\t\t<right>\r\n\t\t\t<name>View</name>\r\n'
              '\t\t\t<value>true</value>\r\n\t\t</right>\r\n\t</object>\r\n')
        rights.write_bytes(empty.replace(b'</Rights>',view.encode()+b'</Rights>'))
        return role,definition,rights,empty

    def test_creates_extension_role_with_form_rights(self):
        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        form=next(iter(self.form)).partition('.')[0]
        role,_,rights,_=self.add_extension_role()
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created={role},
                                             relations={role:{root:1,form:0}})
        self.assertEqual(result['plan']['new_ids'],[role])
        self.assertCountEqual(result['plan']['native_records']['added'],[role,role+'.0'])
        self.assertEqual(result['plan']['record_outputs'][role+'.0'],[rights.relative_to(self.working).as_posix()])
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def test_updates_extension_role_rights_preserving_unrelated_graph_links(self):
        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        form=next(iter(self.form)).partition('.')[0]
        module=next(iter(self.module)).partition('.')[0]
        role,_,rights,empty=self.add_extension_role()
        source=self.folder/'with-extension-role.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base=source
        rights.write_bytes(empty)
        result,planned=self.prepare_and_plan({role:'Role'},self.extension_names(),
            incoming={role:{root:1,form:0,module:0}},relations={role:{root:1,module:0}})
        self.assertEqual(result['plan']['changed_ids'],[role])
        self.assertEqual(result['plan']['native_records']['changed'],[role+'.0'])
        self.assertEqual(planned['plan']['capture_ids'],[role])

    def test_renames_extension_role_and_edits_its_rights(self):
        self.versioned_source()
        role,definition,rights,empty = self.add_extension_role()
        names = self.extension_names()
        source = self.folder/'with-extension-role.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base = source
        path = self.rename_extension_root_declaration(definition,'RenamedExtensionRole')
        (path.with_suffix('')/rights.relative_to(definition.with_suffix(''))).write_bytes(empty)
        root = extension_image.read(source).manifest.root_id
        form = next(iter(self.form)).removesuffix('.0')
        result,planned = self.prepare_and_plan({role:'Role'},names,renamed={role:path.stem},
                                               incoming={role:{root:1,form:0}},relations={role:{root:1}})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[role,role+'.0']))
        self.assertEqual(planned['plan']['capture_ids'],[role])

    def extension_catalog_role_fixture(self):
        root,branches=self.add_catalog_and_document(form_kinds=())
        catalog,_,declaration=branches['Catalog']
        role,_,rights,empty=self.add_extension_role()
        restriction=(f'\t<object>\r\n\t\t<name>Catalog.{declaration.stem}</name>\r\n'
                     '\t\t<right>\r\n\t\t\t<name>Read</name>\r\n\t\t\t<value>true</value>\r\n'
                     '\t\t\t<restrictionByCondition>\r\n\t\t\t\t<field>Description</field>\r\n'
                     '\t\t\t\t<condition>WHERE FALSE</condition>\r\n\t\t\t</restrictionByCondition>\r\n'
                     '\t\t</right>\r\n\t</object>\r\n')
        before=empty.replace(b'</Rights>',restriction.encode()+b'</Rights>')
        rights.write_bytes(before)
        return root,catalog,declaration,role,rights,before

    def test_updates_extension_role_field_restriction(self):
        import external_data
        import role_rights_native
        from native_storage_file import FileStorage

        root,catalog,_,role,rights,before=self.extension_catalog_role_fixture()
        source=self.folder/'with-extension-restricted-role.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base=source
        rights.write_bytes(before.replace(b'WHERE FALSE',b'WHERE TRUE'))
        relations={role:{root:1,catalog:0}}
        result,_=self.prepare_and_plan({role:'Role'},self.extension_names(),incoming=relations,relations=relations)
        self.assertEqual(result['plan']['native_records']['changed'],[role+'.0'])
        storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,_,streams),=external_data.iter_native(storage,{role})
        raw=native.inflate(streams[role+'.0'])
        self.assertEqual(role_rights_native.file_references(raw),{catalog})
        self.assertIn(b'"WHERE TRUE"',raw)
        self.assertNotIn(b'"WHERE FALSE"',raw)

    def test_retargets_extension_rights_stream_with_unchanged_xml(self):
        from external_data import VersionIndex, iter_native
        import extension_resource_relations
        from native_storage_file import FileStorage
        import role_rights_native

        root,old,declaration,role,rights,original_xml = self.extension_catalog_role_fixture()
        source = self.folder/'with-extension-role.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base = source

        names = self.extension_names()
        _,new = self.replace_extension_declaration_identity(declaration)
        raw = declaration.read_bytes()
        for node in ET.fromstring(raw).iter():
            if node.tag.endswith(('}TypeId','}ValueId')):
                raw = raw.replace(node.text.encode(),str(uuid.uuid4()).encode())
        declaration.write_bytes(raw)
        names[new] = names[old]
        stream = role+'.0'
        result,_ = self.prepare_and_plan(
            {root:'Configuration',role:'Role',old:'Catalog'},names,created={new},removed={old},
            incoming={role:{root:1,old:0}},relations={role:{root:1,new:0},new:{root:1}})
        self.assertEqual(rights.read_bytes(),original_xml)
        self.assertEqual(result['plan']['retargeted_resource_streams'],{stream:{old:new}})
        image = extension_image.read(source)
        retired = sorted(key for key in image.records if key.partition('.')[0]==old)
        self.assertEqual(result['plan']['native_records'],dict(
            added=[new+key[len(old):] for key in retired],removed=retired,changed=sorted([root,stream])))
        payload = VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,_,streams), = iter_native(payload,{role})
        raw = native.inflate(streams[stream])
        self.assertEqual(role_rights_native.file_references(raw),{new})
        self.assertIn(b'"WHERE FALSE"',raw)
        with extension_image.open_records(source,image) as records:
            previous = records[stream]
        changed = raw.replace(b'"WHERE FALSE"',b'"WHERE TRUE"',1)
        with self.assertRaisesRegex(ValueError,'differs beyond its verified UUID substitutions'):
            extension_resource_relations.verify_reference_substitution('rights',stream,previous,changed,{old:new})

    def test_retargets_extension_rights_after_replacing_a_common_form(self):
        self.versioned_source()
        root = extension_image.read(self.base).manifest.root_id
        role,_,rights,_ = self.add_extension_role()
        original_xml = rights.read_bytes()
        source = self.folder/'with-extension-role.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base = source

        names = self.extension_names()
        old = next(iter(self.form)).removesuffix('.0')
        _,new = self.replace_extension_declaration_identity(self.working/'CommonForms'/(names[old]+'.xml'))
        names[new] = names[old]
        result,_ = self.prepare_and_plan(
            {root:'Configuration',role:'Role',old:'CommonForm'},names,created={new},removed={old},
            incoming={role:{root:1,old:0}},relations={role:{root:1,new:0},new:{root:1}})
        self.assertEqual(rights.read_bytes(),original_xml)
        self.assertEqual(result['plan']['retargeted_resource_streams'],{role+'.0':{old:new}})
        self.assertEqual(result['plan']['native_records'],
                         dict(added=[new,new+'.0'],removed=[old,old+'.0'],changed=sorted([root,role+'.0'])))

    def test_removes_extension_role_with_its_rights_stream(self):
        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        form=next(iter(self.form)).partition('.')[0]
        role,definition,_,_=self.add_extension_role()
        names=self.extension_names()
        source=self.folder/'with-role-to-remove.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base=source
        config=self.working/'Configuration.xml'
        registration=f'\t\t\t<Role>{definition.stem}</Role>\r\n'.encode()
        config.write_bytes(config.read_bytes().replace(registration,b'',1))
        definition.unlink()
        shutil.rmtree(definition.with_suffix(''))
        result,planned=self.prepare_and_plan({root:'Configuration',role:'Role'},names,removed=[role],
                                             incoming={role:{root:1,form:0}})
        self.assertEqual(result['plan']['removed_ids'],[role])
        self.assertCountEqual(result['plan']['native_records']['removed'],[role,role+'.0'])
        self.assertCountEqual(planned['plan']['capture_ids'],[root,role])

    def add_extension_subsystems(self, *, sibling=False):
        fixture=json.loads(Path(__file__).with_name('fixtures').joinpath('compiled_subsystems.json').read_text(encoding='utf-8'))
        config=self.working/'Configuration.xml'
        root=extension_image.read(self.base).manifest.root_id
        paths={fixture['root_id']:config}
        form_name=next(iter(self.form.values())).split('/')[1]
        parent,child,grandchild=fixture['objects'][::-1]
        for row in (parent,child,grandchild):
            owner=paths[row['parent_id']]
            folder=self.working if owner==config else owner.with_suffix('')
            path=folder/'Subsystems'/(row['name']+'.xml')
            path.parent.mkdir(parents=True,exist_ok=True)
            raw=row['xml']
            if owner==config:
                self.register_extension_child(config,'Subsystem',row['name'])
                raw=raw.replace('<Content/>','<Content>\r\n'
                    f'\t\t\t\t<xr:Item xsi:type="xr:MDObjectRef">CommonForm.{form_name}</xr:Item>\r\n\t\t\t</Content>')
            path.write_bytes(b'\xef\xbb\xbf'+'\r\n'.join(raw.splitlines()).encode())
            paths[row['id']]=path
        if sibling:
            peer=str(uuid.uuid4())
            owner=paths[parent['id']]
            name='ExtensionPeerSubsystem'
            path=owner.with_suffix('')/'Subsystems'/(name+'.xml')
            raw=paths[grandchild['id']].read_bytes().replace(grandchild['id'].encode(),peer.encode(),1)
            path.write_bytes(raw.replace(grandchild['name'].encode(),name.encode(),1))
            self.register_extension_child(owner,'Subsystem',name)
            paths[peer]=path
        return root,parent['id'],child['id'],grandchild['id'],paths

    def test_creates_nested_extension_subsystems(self):
        self.versioned_source()
        root,parent,child,grandchild,_=self.add_extension_subsystems()
        form=next(iter(self.form)).partition('.')[0]
        relations={parent:{root:1,child:1,form:0},child:{parent:1,grandchild:1},grandchild:{child:1}}
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created=relations,relations=relations)
        self.assertCountEqual(result['plan']['new_ids'],relations)
        self.assertCountEqual(result['plan']['native_records']['added'],relations)
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def test_plans_own_children_of_adopted_subsystem(self):
        import configuration_export
        import extension_property_states as states
        import external_data
        from native_storage_file import FileStorage

        fixtures=Path(__file__).with_name('fixtures')
        initial,added,removed=(fixtures/f'cfe_own_branches_under_adopted_subsystem_{stage}_851.cfe'
                              for stage in ('source','added','removed'))
        owner='387da73b-8a38-5572-8ba0-2693d403ded5'
        cls=metadata_identifiers.class_id('Subsystem')
        parent='6f09b61c-08b8-4681-8664-70bb6746508e'
        children=['e9c8df38-1886-42d1-8908-8993a189fc3b','0db1ac64-7859-425e-8085-c453db1d31cc']
        scratch=self.folder
        for label,source,target,added_ids,removed_ids,resource_cf in (
                ('xml',initial,added,children,[],None),
                ('donor',initial,added,children,[],added),
                ('remove',added,removed,[],children,None)):
            with self.subTest(stage=label):
                self.folder=scratch/('adopted-subsystem-'+label)
                self.folder.mkdir()
                self.working=self.folder/'xml'
                self.base=source
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(source.resolve()))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    old,_=extension_preparation.reverse_export(compiler,source,self.platform,self.folder/'old')
                    files,_=extension_preparation.reverse_export(compiler,target,self.platform,self.working)
                if label=='xml':
                    configuration=ET.fromstring(files['Configuration.xml'])[0]
                    extension_preparation.verify_platform_objects(files,configuration,self.platform,80324)
                    with self.assertRaisesRegex(ValueError,'requires platform 8.3.25'):
                        extension_preparation.verify_platform_objects(files,configuration,'8.3.24.1201',80327)
                _,_,inventory,_=configuration_export.inventory(old.base)
                names={oid:row['name'] for oid,row in inventory.items()}|self.extension_names()
                root=extension_image.read(source).manifest.root_id
                owners=dict.fromkeys([owner,*removed_ids],'Subsystem')
                relations={owner:{root:1,**dict.fromkeys(added_ids,1)},
                           **{key:{owner:1} for key in added_ids}}
                result,plan=self.prepare_and_plan(owners,names,created=added_ids,removed=removed_ids,
                    relations=relations,retained_collections={owner:{cls:added_ids}},resource_cf=resource_cf)
                self.assertEqual(result['plan']['native_records'],
                    dict(added=sorted(added_ids),removed=sorted(removed_ids),changed=[owner]))
                self.assertCountEqual(plan['plan']['capture_ids'],owners)
                data=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,_,packed,_),=external_data.iter_native(data,{owner},stream_filter=lambda *_:False)
                _,_,binding,flags=states.native_state(native.inflate(packed),owner)
                with extension_image.open_records(target,extension_image.read(target)) as witness:
                    expected=states.native_state(witness[owner],owner)[3]
                self.assertEqual(binding,parent)
                self.assertEqual(list(flags.items()),list(expected.items()))

        # A supplied donor must already have the native marker with the correct flag.
        bad=scratch/'wrong-state.cfe'
        image=extension_image.read(added)
        with extension_image.open_records(added,image) as records:
            docs,common,_,_=states.native_state(records[owner],owner)
            body=states.write_states(docs,common,{states.SUBSYSTEM_COLLECTION_STATE:2})
        extension_image.install_records(added,image,bad,{owner:body})
        self.base=initial
        self.working=scratch/'adopted-subsystem-xml'/'xml'
        with self.assertRaisesRegex(ValueError,'Subsystem collection state differs'):
            extension_preparation.prepare(dict(self.request(),resource_cf=str(bad)))

    def test_composes_adopted_subsystem_content_and_child_edits(self):
        import configuration_export
        import extension_property_states as states
        import native_object_reader
        from extension_lifecycle import collection_order

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        initial=fixtures/'cfe_own_branches_under_adopted_subsystem_source_851.cfe'
        content=fixtures/'cfe_adopted_subsystem_content_851.cfe'
        combined=fixtures/'cfe_adopted_subsystem_content_and_children_851.cfe'
        cleared=fixtures/'cfe_own_branches_under_adopted_subsystem_removed_851.cfe'
        assets=(initial,content,combined,cleared)
        images={path:extension_image.read(path) for path in assets}
        xml={path:work/('xml-'+path.stem) for path in assets}
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(initial.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            for path,target in xml.items():
                extension_preparation.reverse_export(compiler,path,self.platform,target)
        inventories={path:configuration_export.inventory(target)[2] for path,target in xml.items()}
        owner,=(oid for oid,row in inventories[initial].items() if row['kind']=='Subsystem')
        form,=(oid for oid,row in inventories[initial].items() if row['kind']=='CommonForm')
        root=images[initial].manifest.root_id
        children=set(collection_order(inventories[combined],owner,'Subsystem'))
        self.assertEqual(len(children),2)

        for label,source,target,added,removed,resource in (
                ('content',initial,content,set(),set(),None),
                ('clear-content',content,cleared,set(),set(),None),
                ('joint',initial,combined,children,set(),None),
                ('joint-cfe',initial,combined,children,set(),combined),
                ('cleared',combined,cleared,set(),children,None)):
            with self.subTest(stage=label):
                self.folder=work/label
                self.folder.mkdir()
                self.base=source
                self.working=xml[target]
                names={oid:row['name'] for oid,row in (inventories[target]|inventories[source]).items()}
                owners=dict.fromkeys({owner,*removed},'Subsystem')
                relations={owner:dict.fromkeys({root,*added},1),**{oid:{owner:1} for oid in added}}
                if target!=cleared:
                    relations[owner][form]=0
                incoming={owner:{form:0}} if source in (content,combined) else None
                with extension_image.open_records(target,images[target]) as records:
                    expected=records[owner]
                documents=native.Parser(expected.decode('utf-8-sig')).documents()
                self.assertEqual(native_object_reader.subsystem_content(expected),() if target==cleared else (form,))
                self.assertEqual(states.native_state(expected,owner)[3][states.SUBSYSTEM_COLLECTION_STATE],'3')
                result,plan=self.prepare_and_plan(owners,names,created=added,removed=removed,resource_cf=resource,
                    incoming=incoming,relations=relations,expected_bodies={owner:documents})
                self.assertCountEqual(plan['plan']['capture_ids'],owners)
                self.assertEqual(result['plan']['native_records'],dict(added=sorted(added),removed=sorted(removed),
                                                                      changed=[owner]))

    def test_plans_first_subsystem_adoption_with_children_and_removes_branch(self):
        import configuration_export
        import extension_property_states as states
        import external_data
        import native_object_reader
        from native_storage_file import FileStorage

        fixtures=Path(__file__).with_name('fixtures')
        initial,added,removed=(fixtures/f'cfe_subsystem_adoption_with_neighbor_{stage}_851.cfe'
                              for stage in ('source','target','removed'))
        owner='387da73b-8a38-5572-8ba0-2693d403ded5'
        cls=metadata_identifiers.class_id('Subsystem')
        initial_id='6f09b61c-08b8-4681-8664-70bb6746508e'
        children=['e9c8df38-1886-42d1-8908-8993a189fc3b','0db1ac64-7859-425e-8085-c453db1d31cc']
        branch={owner,*children}
        neighbor='0677a6fc-a367-5cdc-b73c-2a6051249922'
        scratch=self.folder
        authored=fixtures/'cfe_own_branches_under_adopted_subsystem_added_851.cfe'
        donor=scratch/'activated-collection.cfe'
        with extension_image.open_records(authored,extension_image.read(authored)) as records:
            extension_image.install_records(added,extension_image.read(added),donor,{owner:records[owner]})
        for label,source,target,added_ids,removed_ids,resource_cf in (
                ('xml',initial,added,branch,set(),None),
                ('donor',initial,added,branch,set(),added),
                ('activated-donor',initial,added,branch,set(),donor),
                ('remove',added,removed,set(),branch,None),
                ('retain-owner',added,added,set(),{children[-1]},None)):
            with self.subTest(stage=label):
                self.folder=scratch/('first-subsystem-'+label)
                self.folder.mkdir()
                self.working=self.folder/'xml'
                self.base=source
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(source.resolve()))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    old,_=extension_preparation.reverse_export(compiler,source,self.platform,self.folder/'old')
                    extension_preparation.reverse_export(compiler,target,self.platform,self.working)
                _,_,inventory,_=configuration_export.inventory(old.base)
                root=extension_image.read(source).manifest.root_id
                retained=label=='retain-owner'
                if retained:
                    child=inventory[children[-1]]
                    declaration=self.working/inventory[owner]['path']
                    raw=declaration.read_bytes()
                    registration=f'<Subsystem>{child["name"]}</Subsystem>'.encode()
                    self.assertEqual(raw.count(registration),1)
                    declaration.write_bytes(raw.replace(registration,b'',1))
                    (self.working/child['path']).unlink()
                names={oid:row['name'] for oid,row in inventory.items()}|self.extension_names()
                changed=owner if retained else root
                owners={changed:'Subsystem' if retained else 'Configuration',**dict.fromkeys(removed_ids,'Subsystem')}
                actual_children=children[:-1] if retained else children
                relations={owner:{root:1,**dict.fromkeys(actual_children,1)}}
                if added_ids:
                    relations.update({key:{owner:1} for key in actual_children})
                result,plan=self.prepare_and_plan(owners,names,created=added_ids,removed=removed_ids,
                    relations=relations,resource_cf=resource_cf,
                    retained_collections={owner:{cls:actual_children}} if retained else None)
                self.assertEqual(result['plan']['native_records'],
                    dict(added=sorted(added_ids),removed=sorted(removed_ids),changed=[changed]))
                self.assertCountEqual(plan['plan']['capture_ids'],owners)
                packet=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                self.assertNotIn(neighbor,packet.entries)
                if added_ids or retained:
                    (_,_,packed,_),=external_data.iter_native(packet,{owner},stream_filter=lambda *_:False)
                    docs,_,binding,flags=states.native_state(native.inflate(packed),owner)
                    self.assertEqual(tuple(native.val(docs[0][1][i]) for i in (2,4)),('1','1'))
                    self.assertEqual(binding,initial_id)
                    self.assertEqual(native_object_reader.stored_collections(docs,'Subsystem',{cls}),{cls:actual_children})
                    expected='3' if retained or label=='activated-donor' else None
                    self.assertEqual(flags.get(states.SUBSYSTEM_COLLECTION_STATE),expected)

    def test_plans_first_adopted_subsystem_with_content_and_children(self):
        import configuration_export
        import extension_property_states as states
        import external_data
        import native_object_reader
        from extension_lifecycle import collection_order
        from extension_scoped_records import write_files
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        initial=fixtures/'cfe_subsystem_adoption_with_neighbor_source_851.cfe'
        donor=fixtures/'cfe_first_adopted_subsystem_with_content_851.cfe'
        self.working=work/'target-subsystem-content-xml'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(initial.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            initial_xml,_=extension_preparation.reverse_export(compiler,initial,self.platform,work/'base')
            extension_preparation.reverse_export(compiler,donor,self.platform,self.working)
        _,_,source,_=configuration_export.inventory(initial_xml.base)
        _,_,target,_=configuration_export.inventory(self.working)
        root=extension_image.read(initial).manifest.root_id
        donor_image=extension_image.read(donor)
        owner,=(oid for oid,row in target.items() if row['kind']=='Subsystem' and oid not in source
                and row['parent_id']==root)
        children=collection_order(target,owner,'Subsystem')
        self.assertEqual(len(children),2)
        references=tuple(next(oid for oid,row in source.items() if row['kind']==kind)
                         for kind in ('Report','CommonForm'))
        form=references[1]
        with extension_image.open_records(donor,donor_image) as records:
            expected=records[owner]
        docs,common,binding,flags=states.native_state(expected,owner)
        self.assertEqual(native_object_reader.subsystem_content(expected),references)
        self.assertEqual(flags[states.SUBSYSTEM_COLLECTION_STATE],'3')
        self.assertEqual(binding,target[owner]['node'].findtext(f'{states.Q}Properties/{states.Q}ExtendedConfigurationObject'))
        relations={owner:{**dict.fromkeys(references,0),**dict.fromkeys([root,*children],1)},
                   **{oid:{owner:1} for oid in children}}
        branch={owner,*children}

        # A separate base without the common form exercises a new reference target in the same packet.
        reduced_xml=work/'without-form'
        write_files(reduced_xml,initial_xml,initial_xml.keys()-set(source[form]['files'])-{'Configuration.xml'})
        registration=f"<CommonForm>{source[form]['name']}</CommonForm>".encode()
        configuration=initial_xml['Configuration.xml']
        self.assertEqual(configuration.count(registration),1)
        (reduced_xml/'Configuration.xml').write_bytes(configuration.replace(registration,b'',1))
        reduced=work/'without-form.cfe'
        extension_preparation.prepare(dict(base_cfe=str(initial),directory=str(reduced_xml),output_cfe=str(reduced),
                                           platform=self.platform,executable=EXE))

        for label,base,resource,new_ids,streams in (
                ('xml',initial,None,branch,set()),('native',initial,donor,branch,set()),
                ('new-reference',reduced,None,branch|{form},{form+'.0'})):
            with self.subTest(stage=label):
                self.folder=work/('first-subsystem-content-'+label)
                self.folder.mkdir()
                self.base=base
                result,plan=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created=new_ids,
                    relations=relations,resource_cf=resource)
                self.assertEqual(plan['plan']['capture_ids'],[root])
                self.assertEqual(result['plan']['native_records'],dict(added=sorted(new_ids|streams),
                                                                      removed=[],changed=[root]))
                packet=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,_,packed,_),=external_data.iter_native(packet,{owner},stream_filter=lambda *_:False)
                body=native.inflate(packed)
                actual,_,base_binding,actual_flags=states.native_state(body,owner)
                self.assertEqual(native_object_reader.subsystem_content(body),references)
                self.assertEqual(native_object_reader.stored_collections(actual,'Subsystem'),
                                 native_object_reader.stored_collections(docs,'Subsystem'))
                self.assertEqual((base_binding,list(actual_flags.items())),(binding,list(flags.items())))
                self.assertEqual(native.render(actual),native.render(docs))

        invalid=work/'unmarked-subsystem.cfe'
        altered=states.write_states(docs,common,{states.SUBSYSTEM_COLLECTION_STATE:None})
        extension_image.install_records(donor,donor_image,invalid,{owner:altered})
        self.base=initial
        with self.assertRaisesRegex(ValueError,'Subsystem collection state differs'):
            extension_preparation.prepare(dict(self.request(),resource_cf=str(invalid)))

    def test_retains_supplied_native_subsystem_defaults(self):
        import extension_property_states as states

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        initial=fixtures/'cfe_subsystem_adoption_with_neighbor_source_851.cfe'
        donor=fixtures/'cfe_first_adopted_subsystem_with_content_851.cfe'
        edit=fixtures/'cfe_adopted_subsystem_content_851.cfe'
        established=fixtures/'cfe_own_branches_under_adopted_subsystem_source_851.cfe'
        owner='387da73b-8a38-5572-8ba0-2693d403ded5'

        def nondefaults(source,label):
            image=extension_image.read(source)
            with extension_image.open_records(source,image) as records:
                docs,_,_,_=states.native_state(records[owner],owner)
            for slot in (2,4):
                docs[0][1][slot]=native.atom(0)
            output=work/(label+'.cfe')
            extension_image.install_records(source,image,output,{owner:native.text_bytes(docs)})
            return output

        for label,base,target,supplied in (('donor',initial,nondefaults(donor,'supplied'),True),
                ('edit',nondefaults(established,'established'),edit,False)):
            with self.subTest(stage=label):
                directory=work/(label+'-xml')
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(base.resolve()))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    extension_preparation.reverse_export(compiler,target,self.platform,directory)
                result=work/(label+'-result.cfe')
                request=dict(base_cfe=str(base),directory=str(directory),output_cfe=str(result),
                             platform=self.platform,executable=EXE)
                if supplied:
                    request['resource_cf']=str(target)
                extension_preparation.prepare(request)
                with extension_image.open_records(result,extension_image.read(result)) as records:
                    docs,_,_,_=states.native_state(records[owner],owner)
                self.assertEqual(tuple(native.val(docs[0][1][i]) for i in (2,4)),('0','0'))

    def test_renames_root_extension_subsystem_preserving_the_nested_branch(self):
        self.versioned_source()
        root,parent,child,_,paths = self.add_extension_subsystems()
        names = self.extension_names()
        source = self.folder/'with-subsystem-branch.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base = source
        path = self.rename_extension_root_declaration(paths[parent],'RenamedRootSubsystem')
        form = next(iter(self.form)).removesuffix('.0')
        relations = {parent:{root:1,child:1,form:0}}
        result,planned = self.prepare_and_plan({parent:'Subsystem'},names,renamed={parent:path.stem},
                                               incoming=relations,relations=relations)
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[parent]))
        self.assertEqual(planned['plan']['capture_ids'],[parent])

    def test_renames_nested_extension_subsystem_preserving_its_owner_and_children(self):
        self.versioned_source()
        _,parent,child,grandchild,paths = self.add_extension_subsystems()
        names = self.extension_names()
        source = self.folder/'with-subsystem-branch.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base = source

        renamed = self.rename_extension_declaration(paths[parent],paths[child],'RenamedChildSubsystem')
        relations = {child:{parent:1,grandchild:1}}
        result,planned = self.prepare_and_plan({child:'Subsystem'},names,renamed={child:renamed.stem},
                                               incoming=relations,relations=relations)
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[child]))
        self.assertEqual(planned['plan']['capture_ids'],[child])

    def test_renames_extension_subsystem_and_a_descendant_through_a_retained_parent(self):
        self.versioned_source()
        root,parent,child,grandchild,paths = self.add_extension_subsystems()
        names = self.extension_names()
        source = self.folder/'with-subsystem-branch.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base = source

        renamed_parent = self.rename_extension_root_declaration(paths[parent],'RenamedRootSubsystem')
        def relocated(oid):
            return renamed_parent.with_suffix('')/paths[oid].relative_to(paths[parent].with_suffix(''))

        renamed_grandchild = self.rename_extension_declaration(relocated(child),relocated(grandchild),'RenamedGrandchild')
        renames = {parent:renamed_parent.stem,grandchild:renamed_grandchild.stem}
        form = next(iter(self.form)).removesuffix('.0')
        relations = {parent:{root:1,child:1,form:0},grandchild:{child:1}}
        result,planned = self.prepare_and_plan(dict.fromkeys(renames,'Subsystem'),names,renamed=renames,
                                               incoming=relations,relations=relations)
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=sorted(renames)))
        self.assertCountEqual(planned['plan']['capture_ids'],renames)

    def test_rejects_reparenting_a_renamed_extension_subsystem_with_its_old_uuid(self):
        self.versioned_source()
        _,_,child,grandchild,paths = self.add_extension_subsystems(sibling=True)
        peer, = (path for path in paths.values() if path.stem=='ExtensionPeerSubsystem')
        source = self.folder/'with-subsystem-branch.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base = source

        old = paths[grandchild].stem
        renamed = 'MovedSubsystem'
        raw = paths[child].read_bytes()
        registration = f'<Subsystem>{old}</Subsystem>'.encode()
        self.assertIn(registration,raw)
        paths[child].write_bytes(raw.replace(registration,b'',1))
        target = peer.with_suffix('')/'Subsystems'/(renamed+'.xml')
        target.parent.mkdir(parents=True)
        target.write_bytes(paths[grandchild].read_bytes().replace(old.encode(),renamed.encode()))
        paths[grandchild].unlink()
        self.register_extension_child(peer,'Subsystem',renamed)

        with self.assertRaisesRegex(ValueError,'verified ownership and the same parent'):
            extension_preparation.prepare(self.request())
        self.assertFalse(self.output.exists())

    def test_renames_nested_extension_template_and_edits_its_resource(self):
        _,owner,templates = self.add_extension_templates(variants=(('TextDocument','Template.txt',b'Original'),))
        names = self.extension_names()
        oid, = (oid for oid,(kind,_,_) in templates.items() if kind=='Template')
        _,declaration,asset = templates[oid]
        source = self.folder/'with-template.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base = source

        parent = self.working/'Reports'/(names[owner]+'.xml')
        renamed = self.rename_extension_declaration(parent,declaration,'RenamedTextTemplate')
        (renamed.with_suffix('')/asset.relative_to(declaration.with_suffix(''))).write_bytes(b'Edited resource')
        relations = {oid:{owner:1}}
        result,planned = self.prepare_and_plan({oid:'Template'},names,renamed={oid:renamed.stem},
                                               incoming=relations,relations=relations)
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[oid,oid+'.0']))
        self.assertEqual(planned['plan']['capture_ids'],[oid])

    def assert_replaces_nested_extension_template(self, *, rename_owner=False):
        root,owner,templates = self.add_extension_templates(variants=(('TextDocument','Template.txt',b'Original'),))
        names = self.extension_names()
        _,declaration,asset = next(row for row in templates.values() if row[0]=='Template')
        source = self.folder/'with-template.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base = source

        old,new = self.replace_extension_declaration_identity(declaration)
        names[new] = names[old]
        asset.write_bytes(b'Edited resource for the new template')
        renames = {}
        if rename_owner:
            owner_path = self.working/'Reports'/(names[owner]+'.xml')
            renamed = self.rename_extension_root_declaration(owner_path,'RenamedTemplateOwner')
            renames[owner] = renamed.stem
        result,planned = self.prepare_and_plan({owner:'Report',old:'Template'},names,created={new},removed={old},
                                               renamed=renames,relations={owner:{root:1,new:1},new:{owner:1}})
        self.assertEqual(result['plan']['replaced_declarations'],{old:new})
        self.assertEqual(result['plan']['native_records'],dict(added=[new,new+'.0'],removed=[old,old+'.0'],changed=[owner]))
        for oid,name in ((old,names[owner]),(new,renames.get(owner,names[owner]))):
            self.assertEqual(result['plan']['record_outputs'][oid],
                             [f'Reports/{name}/Templates/{names[oid]}.xml'])
        self.assertCountEqual(planned['plan']['capture_ids'],[owner,old])

    def test_replaces_nested_extension_template_under_the_same_name(self):
        self.assert_replaces_nested_extension_template()

    def test_replaces_nested_extension_template_in_a_renamed_owner(self):
        self.assert_replaces_nested_extension_template(rename_owner=True)

    def test_renames_common_form_preserving_subsystem_content_and_role_rights(self):
        self.versioned_source()
        _,parent,_,_,paths = self.add_extension_subsystems()
        _,_,rights,_ = self.add_extension_role()
        names = self.extension_names()
        source = self.folder/'with-form-references.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base = source

        form,old,new,_ = self.rename_common_form()
        for path in (paths[parent],rights):
            previous = ('CommonForm.'+old).encode()
            raw = path.read_bytes()
            self.assertIn(previous,raw)
            path.write_bytes(raw.replace(previous,('CommonForm.'+new).encode()))

        result,planned = self.prepare_and_plan({form:'CommonForm'},names,renamed={form:new})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[form]))
        self.assertEqual(result['plan']['renamed_forms'][form]['name'],new)
        self.assertEqual(planned['plan']['capture_ids'],[form])

    def remove_extension_subsystem_branch(self):
        self.versioned_source()
        root,parent,child,grandchild,paths=self.add_extension_subsystems()
        form=next(iter(self.form)).partition('.')[0]
        names=self.extension_names()
        source=self.folder/'with-extension-subsystems-to-remove.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base=source
        config=self.working/'Configuration.xml'
        declaration=paths[parent]
        registration=f'\t\t\t<Subsystem>{declaration.stem}</Subsystem>\r\n'.encode()
        config.write_bytes(config.read_bytes().replace(registration,b'',1))
        declaration.unlink()
        shutil.rmtree(declaration.with_suffix(''))
        removed={parent,child,grandchild}
        owners={root:'Configuration',**dict.fromkeys(removed,'Subsystem')}
        return owners,names,removed,{parent:{form:0}}

    def test_removes_nested_extension_subsystem_branch(self):
        owners,names,removed,incoming=self.remove_extension_subsystem_branch()
        result,planned=self.prepare_and_plan(owners,names,removed=removed,incoming=incoming)
        self.assertCountEqual(result['plan']['removed_ids'],removed)
        self.assertCountEqual(result['plan']['native_records']['removed'],removed)
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_extension_subsystem_branch_removal_rejects_retained_reference(self):
        from agent_cli import CLIError

        owners,names,removed,incoming=self.remove_extension_subsystem_branch()
        module=next(iter(self.module)).partition('.')[0]
        incoming[module]={min(removed):0}
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan(owners,names,removed=removed,incoming=incoming)
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def test_changes_extension_subsystem_content_and_reorders_children(self):
        import external_data
        import native_object_reader
        from native_storage_file import FileStorage

        _,branches=self.add_catalog_and_document(form_kinds=())
        root,parent,child,_,paths=self.add_extension_subsystems(sibling=True)
        peer,=(oid for oid,path in paths.items() if path.stem=='ExtensionPeerSubsystem')
        form=next(iter(self.form)).partition('.')[0]
        module=next(iter(self.module)).partition('.')[0]
        source=self.folder/'with-extension-subsystems.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base=source
        parent_file=paths[parent]
        raw=parent_file.read_bytes()
        a,b=(f'\t\t\t<Subsystem>{paths[oid].stem}</Subsystem>\r\n'.encode() for oid in (child,peer))
        self.assertIn(a+b,raw)
        form_item=re.search(rb'(?m)^\t\t\t\t<xr:Item [^\r\n]+>CommonForm\.[^\r\n]+\r\n',raw)[0]
        contents=b''.join(f'\t\t\t\t<xr:Item xsi:type="xr:MDObjectRef">{kind}.{row[2].stem}</xr:Item>\r\n'.encode()
                          for kind,row in branches.items())
        parent_file.write_bytes(raw.replace(a+b,b+a).replace(form_item,contents))
        targets=[row[0] for row in branches.values()]
        owners=dict.fromkeys((parent,child,peer),'Subsystem')
        relations={parent:{root:1,child:1,peer:1,module:0,**dict.fromkeys(targets,0)}}
        result,planned=self.prepare_and_plan(owners,self.extension_names(),incoming={parent:{form:0,module:0}},
            relations=relations,positions={child:1,peer:0},
            collections={parent:{metadata_identifiers.class_id('Subsystem'):[peer,child]}})
        self.assertEqual(result['plan']['native_records']['changed'],[parent])
        self.assertCountEqual(result['plan']['changed_ids'],owners)
        self.assertCountEqual(planned['plan']['capture_ids'],owners)
        storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,packed,_),=external_data.iter_native(storage,{parent},stream_filter=lambda *_:False)
        self.assertEqual(native_object_reader.subsystem_content(native.inflate(packed)),tuple(targets))

    def test_prepares_own_subsystem_flags_with_or_without_content(self):
        import commit_artifacts
        import configuration_export
        import native_object_reader
        from extension_scoped_records import write_files

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        initial=fixtures/'cfe_own_branches_under_adopted_subsystem_added_851.cfe'
        donor=fixtures/'cfe_own_subsystem_flags_and_content_851.cfe'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(initial.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            base,_=extension_preparation.reverse_export(compiler,initial,self.platform,work/'base')
            edited,_=extension_preparation.reverse_export(compiler,donor,self.platform,work/'edited')
        _,_,inventory,_=configuration_export.inventory(base.base)
        row,=(item for item in inventory.values() if item['name']=='CRSAPI_ChildSubsystem')
        form,=(item['id'] for item in inventory.values() if item['kind']=='CommonForm')
        owner,parent,path=(row[key] for key in ('id','parent_id','path'))
        names={oid:item['name'] for oid,item in inventory.items()}

        with extension_image.open_records(donor,extension_image.read(donor)) as records:
            body=records[owner]
        self.assertEqual(native_object_reader.subsystem_content(body),(form,))
        expected=native.Parser(body.decode('utf-8-sig')).documents()
        self.assertEqual(tuple(native.val(expected[0][1][slot]) for slot in (2,4,8)),('1','0','1'))
        flags_only=work/'flags-only'
        write_files(flags_only,edited,edited.keys()-{path})
        raw,count=re.subn(rb'<Content>.*?</Content>',b'<Content/>',edited[path],count=1,flags=re.S)
        self.assertEqual(count,1)
        (flags_only/path).write_bytes(raw)
        pure=native.Parser(body.decode('utf-8-sig')).documents()
        native_object_reader.subsystem_content_field(pure)[1:]=[native.atom(0)]

        for label,target,resource,documents,relations in (
                ('flags',flags_only,None,pure,{parent:1}),
                ('fields-content',edited.base,None,expected,{parent:1,form:0}),
                ('fields-content-cfe',edited.base,donor,expected,{parent:1,form:0})):
            with self.subTest(stage=label):
                self.folder=work/('prepared-'+label)
                self.folder.mkdir()
                self.base=initial
                self.working=target
                result,plan=self.prepare_and_plan({owner:'Subsystem'},names,resource_cf=resource,
                    relations={owner:relations} if form in relations else None,expected_bodies={owner:documents})
                self.assertEqual(plan['plan']['capture_ids'],[owner])
                self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[owner]))
                proof,=commit_artifacts.artifact(self.folder/'prepared')['packet']['verification']
                self.assertEqual(proof['relations'],relations)

    def test_prepares_own_subsystem_explanation_and_picture(self):
        import commit_artifacts
        import configuration_export
        import native_object_reader
        import native_picture
        from extension_scoped_records import write_files
        from owner_declaration_export import pairs

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        initial=fixtures/'cfe_own_branches_under_adopted_subsystem_added_851.cfe'
        native_target=fixtures/'cfe_own_subsystem_explanation_picture_content_851.cfe'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(initial.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            base,_=extension_preparation.reverse_export(compiler,initial,self.platform,work/'base')
            edited,_=extension_preparation.reverse_export(compiler,native_target,self.platform,work/'edited')
        _,_,inventory,_=configuration_export.inventory(edited.base)
        root=extension_image.read(initial).manifest.root_id
        record,=(row for row in inventory.values() if row['name']=='CRSAPI_ChildSubsystem')
        picture,=(row['id'] for row in inventory.values() if row['kind']=='CommonPicture')
        form,=(row['id'] for row in inventory.values() if row['kind']=='CommonForm')
        owner,parent,path=(record[key] for key in ('id','parent_id','path'))
        names={oid:row['name'] for oid,row in inventory.items()}

        with extension_image.open_records(initial,extension_image.read(initial)) as source, \
                extension_image.open_records(native_target,extension_image.read(native_target)) as target:
            original,expected=(native.Parser(records[owner].decode('utf-8-sig')).documents()
                               for records in (source,target))
        properties=native_object_reader.subsystem_properties(expected)
        self.assertEqual(pairs(properties[6]),(('ru','Subsystem explanation'),))
        wrong=native.Parser(native.text_bytes(expected).decode('utf-8-sig')).documents()
        native_object_reader.subsystem_properties(wrong)[6][2]=native.atom('Changed by compiler',True)
        with self.assertRaisesRegex(ValueError,'differs from the declared Explanation'):
            extension_properties.verify(base[path],edited[path],native.text_bytes(original),native.text_bytes(wrong),
                owner,record['name'],'Subsystem',self.platform,masked_fields=('Picture','Content'))
        self.assertEqual(tuple(value for value,_ in native_object_reader.subsystem_content_atoms(expected)),(form,))
        node=ET.fromstring(edited[path]).find('.//{*}Properties/{*}Picture')
        self.assertEqual(native_picture.verify_reference(node,properties[5],
                         lambda oid:{picture:'CommonPicture.ExtensionPicture'}[oid],lambda _:None),(picture,False))
        node.find(native_picture.XR+'LoadTransparent').text='true'
        with self.assertRaisesRegex(ValueError,'differs from the XML picture layout or transparency'):
            native_picture.verify_reference(node,properties[5],lambda _: 'CommonPicture.ExtensionPicture',lambda _:None)
        node.find(native_picture.XR+'LoadTransparent').text='false'
        with self.assertRaisesRegex(ValueError,'differs from the XML common picture'):
            native_picture.verify_reference(node,properties[5],lambda _: 'CommonPicture.Different',lambda _:None)

        self.base=initial
        self.working=work/'explanation-only'
        write_files(self.working,base,base.keys()-{path})
        explanation=re.search(rb'<Explanation>.*?</Explanation>',edited[path],re.S)[0]
        raw,count=re.subn(rb'<Explanation\s*/>',lambda _:explanation,base[path],count=1)
        self.assertEqual(count,1)
        (self.working/path).write_bytes(raw)
        self.folder=work/'localized'
        self.folder.mkdir()
        original_picture=native_object_reader.subsystem_properties(original)[5]
        native_object_reader.subsystem_properties(original)[6]=properties[6]
        _,plan=self.prepare_and_plan({owner:'Subsystem'},names,expected_bodies={owner:original})
        self.assertEqual(plan['plan']['capture_ids'],[owner])
        proof,=commit_artifacts.artifact(self.folder/'prepared')['packet']['verification']
        self.assertEqual(proof['relations'],{parent:1})

        self.working=edited.base
        self.folder=work/'added'
        self.folder.mkdir()
        relations={parent:1,form:0,picture:0}
        result,plan=self.prepare_and_plan({root:'Configuration',owner:'Subsystem'},names,created={picture},
            relations={owner:relations,picture:{root:1}},expected_bodies={owner:expected})
        self.assertCountEqual(plan['plan']['capture_ids'],[root,owner])
        self.assertEqual(result['plan']['new_ids'],[picture])

        self.base=native_target
        self.folder=work/'removed'
        self.folder.mkdir()
        self.working=work/'without-picture'
        write_files(self.working,edited,edited.keys()-{path})
        raw,count=re.subn(rb'<Picture>.*?</Picture>',b'<Picture/>',edited[path],count=1,flags=re.S)
        self.assertEqual(count,1)
        (self.working/path).write_bytes(raw)
        properties[5]=original_picture
        _,plan=self.prepare_and_plan({owner:'Subsystem'},names,incoming={owner:relations},
            relations={owner:{parent:1,form:0}},expected_bodies={owner:expected})
        self.assertEqual(plan['plan']['capture_ids'],[owner])
        proof,=commit_artifacts.artifact(self.folder/'prepared')['packet']['verification']
        self.assertNotIn(picture,proof['relations'])

    def test_replaces_extension_subsystem_standard_picture(self):
        import commit_artifacts
        import configuration_export
        import native_object_reader
        import native_picture
        from extension_scoped_records import write_files

        work=self.folder
        source=Path(__file__).with_name('fixtures')/'cfe_own_subsystem_explanation_picture_content_851.cfe'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(source.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            base,_=extension_preparation.reverse_export(compiler,source,self.platform,work/'base')
        _,_,inventory,_=configuration_export.inventory(base.base)
        record,=(row for row in inventory.values() if row['name']=='CRSAPI_ChildSubsystem')
        picture,=(oid for oid,row in inventory.items() if row['kind']=='CommonPicture')
        form,=(oid for oid,row in inventory.items() if row['kind']=='CommonForm')
        owner,parent,path=(record[key] for key in ('id','parent_id','path'))
        names={oid:row['name'] for oid,row in inventory.items()}
        with extension_image.open_records(source,extension_image.read(source)) as records:
            expected=native.Parser(records[owner].decode('utf-8-sig')).documents()
        properties=native_object_reader.subsystem_properties(expected)
        preserved={parent:1,form:0}
        incoming=preserved|{picture:0}

        for name,address in (('Refresh','{0,fc4f29e0-d168-4fe0-8e64-e982fabf2595}'),('Print','{-13}')):
            with self.subTest(picture=name):
                self.base=source
                self.folder=work/name
                self.folder.mkdir()
                self.working=self.folder/'xml'
                write_files(self.working,base,base.keys()-{path})
                xml,count=re.subn(rb'(<xr:Ref>)[^<]+(</xr:Ref>)',
                    lambda match:match[1]+f'StdPicture.{name}'.encode()+match[2],base[path],count=1)
                self.assertEqual(count,1)
                (self.working/path).write_bytes(xml)
                properties[5]=native.Parser(f'{{4,1,{address},"",-1,-1,0,0,""}}').documents()[0]
                _,plan=self.prepare_and_plan({owner:'Subsystem'},names,incoming={owner:incoming},
                    relations={owner:preserved},expected_bodies={owner:expected})
                self.assertEqual(plan['plan']['capture_ids'],[owner])
                proof,=commit_artifacts.artifact(self.folder/'prepared')['packet']['verification']
                self.assertEqual(proof['relations'],preserved)
                if name=='Refresh':
                    source=self.folder/'with-refresh.cfe'
                    extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
                    incoming=preserved
                else:
                    with self.assertRaisesRegex(ValueError,'differs'):
                        extension_preparation.prepare(dict(self.request(),resource_cf=str(source),
                            output_cfe=str(self.folder/'mismatched-picture.cfe')))

        with self.assertRaisesRegex(ValueError,'platform UUID'):
            address=native.Parser('{0,'+picture+'}').documents()[0]
            native_picture.standard_address(address,lambda oid:oid if oid==picture else None)
        with self.assertRaisesRegex(ValueError,'standard picture code'):
            native_picture.standard_address([native.atom(0)],lambda _:None)

    def reorder_extension_subsystem_collections(self):
        import native_object_reader

        self.versioned_source()
        root,parent,child,grandchild,paths=self.add_extension_subsystems(sibling=True)
        peer,=(oid for oid,path in paths.items() if path.stem=='ExtensionPeerSubsystem')
        declaration=paths[grandchild].read_bytes()
        siblings={}
        for name in ('CRSRootSubsystemOne','CRSRootSubsystemTwo'):
            oid=str(uuid.uuid4())
            path=self.working/'Subsystems'/(name+'.xml')
            raw=declaration.replace(grandchild.encode(),oid.encode(),1)
            path.write_bytes(raw.replace(paths[grandchild].stem.encode(),name.encode(),1))
            self.register_extension_child(self.working/'Configuration.xml','Subsystem',name)
            siblings[oid]=name
        first,second=siblings
        seed=self.folder/'subsystem-order-source.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed
        self.working=self.folder/'subsystem-order-xml'
        subprocess.run([EXE,'cf','export',str(seed),str(self.working),'--platform',self.platform,'--index'],
                       check=True,capture_output=True,timeout=60)
        names=self.extension_names()
        edits={root:(self.working/'Configuration.xml',first,second),
               parent:(self.working/'Subsystems'/(names[parent]+'.xml'),child,peer)}
        subsystem=metadata_identifiers.class_id('Subsystem')
        collections={}
        with extension_image.open_records(seed,extension_image.read(seed)) as records:
            for oid,(path,left,right) in edits.items():
                raw=path.read_bytes()
                a,b=(re.search(rb'(?m)^\t\t\t<Subsystem>'+re.escape(names[key].encode())+rb'</Subsystem>\r?\n',raw)
                     for key in (left,right))
                self.assertEqual(a.end(),b.start())
                path.write_bytes(raw[:a.start()]+b[0]+a[0]+raw[b.end():])
                groups=native_object_reader.stored_collections(native.Parser(records[oid].decode('utf-8-sig')).documents(),
                    'Configuration' if oid==root else 'Subsystem')
                self.assertEqual(groups[subsystem][-2:],[left,right])
                collections[oid]={**{cls:ids for cls,ids in groups.items() if ids},
                                  subsystem:[*groups[subsystem][:-2],right,left]}
        return root,parent,child,peer,first,second,collections

    def test_reorders_root_and_nested_extension_subsystems(self):
        root,parent,child,peer,first,second,collections=self.reorder_extension_subsystem_collections()
        form=next(iter(self.form)).partition('.')[0]
        owners={root:'Configuration',**dict.fromkeys((parent,child,peer,first,second),'Subsystem')}
        result,planned=self.prepare_and_plan(owners,self.extension_names(),incoming={parent:{form:0}},
            relations={parent:{root:1,child:1,peer:1,form:0}},positions={first:2,second:1,child:1,peer:0},
            collections=collections)
        self.assertCountEqual(result['plan']['native_records']['changed'],[root,parent])
        self.assertCountEqual(result['plan']['changed_ids'],owners)
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def write_extension_command_interface(self, definition, commands, *, visible=True):
        path=definition.with_suffix('')/'Ext/CommandInterface.xml'
        path.parent.mkdir(parents=True,exist_ok=True)
        value=str(visible).lower()
        rows=''.join(f'\t\t<Command name="{name}">\r\n\t\t\t<Visibility>\r\n'
                     f'\t\t\t\t<xr:Common>{value}</xr:Common>\r\n\t\t\t</Visibility>\r\n\t\t</Command>\r\n'
                     for name in commands)
        text=('<?xml version="1.0" encoding="UTF-8"?>\r\n'
              '<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" '
              'xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" version="2.21">\r\n'
              f'\t<CommandsVisibility>\r\n{rows}\t</CommandsVisibility>\r\n</CommandInterface>')
        path.write_bytes(b'\xef\xbb\xbf'+text.encode())
        return path

    def subsystem_interface_fixture(self, *, existing=True, with_interface=False):
        _,branches=self.add_catalog_and_document(form_kinds=())
        if not existing:
            built=self.folder/'with-command-owners.cfe'
            extension_preparation.prepare(dict(self.request(),output_cfe=str(built)))
            self.base=built
        root,parent,child,grandchild,paths=self.add_extension_subsystems()
        definition=paths[parent]
        commands={row[0]:f'{kind}.{row[2].stem}.StandardCommand.OpenList' for kind,row in branches.items()}
        if existing:
            if with_interface:
                self.write_extension_command_interface(definition,commands.values())
            built=self.folder/'with-command-subsystem.cfe'
            extension_preparation.prepare(dict(self.request(),output_cfe=str(built)))
            self.base=built
        form=next(iter(self.form)).partition('.')[0]
        return root,parent,child,grandchild,form,definition,commands

    def test_creates_subsystem_branch_with_command_interface(self):
        root,parent,child,grandchild,form,definition,commands=self.subsystem_interface_fixture(existing=False)
        path=self.write_extension_command_interface(definition,commands.values())
        relations={parent:{root:1,child:1,form:0,**dict.fromkeys(commands,0)},
                   child:{parent:1,grandchild:1},grandchild:{child:1}}
        result,_=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created=relations,relations=relations)
        self.assertCountEqual(result['plan']['native_records']['added'],[*relations,parent+'.1'])
        self.assertEqual(result['plan']['record_outputs'][parent+'.1'],[path.relative_to(self.working).as_posix()])

    def test_retargets_extension_command_interface_with_unchanged_xml(self):
        from external_data import VersionIndex, iter_native
        from native_storage_file import FileStorage
        import native_resource_references

        _,old,group,command_xml,_,_ = self.extension_common_command_fixture()
        root,subsystem,child,_,paths = self.add_extension_subsystems()
        form = next(iter(self.form)).removesuffix('.0')
        interface = self.write_extension_command_interface(paths[subsystem],['CommonCommand.'+command_xml.stem])
        original_xml = interface.read_bytes()
        source = self.folder/'with-command-interface.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base = source

        names = self.extension_names()
        _,new = self.replace_extension_declaration_identity(command_xml)
        names[new] = names[old]
        stream = subsystem+'.1'
        result,_ = self.prepare_and_plan(
            {root:'Configuration',subsystem:'Subsystem',old:'CommonCommand'},names,created={new},removed={old},
            incoming={subsystem:{root:1,child:1,old:0,form:0}},
            relations={subsystem:{root:1,child:1,new:0,form:0},new:{root:1,group:0}})
        self.assertEqual(interface.read_bytes(),original_xml)
        self.assertEqual(result['plan']['retargeted_resource_streams'],{stream:{old:new}})
        self.assertEqual(result['plan']['native_records'],
                         dict(added=[new,new+'.2'],removed=[old,old+'.2'],changed=sorted([root,stream])))
        payload = VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,_,streams), = iter_native(payload,{subsystem})
        _,commands = native_resource_references.command_interface_slots(native.inflate(streams[stream]))
        self.assertEqual(commands,{(0,new)})

    def test_adds_command_interface_to_existing_extension_subsystem(self):
        root,parent,child,_,form,definition,commands=self.subsystem_interface_fixture()
        self.write_extension_command_interface(definition,commands.values())
        relations={parent:{root:1,child:1,form:0,**dict.fromkeys(commands,0)}}
        result,_=self.prepare_and_plan({parent:'Subsystem'},self.extension_names(),incoming={parent:{form:0}},
                                       relations=relations)
        self.assertEqual(result['plan']['native_records'],dict(added=[parent+'.1'],removed=[],changed=[]))

    def test_updates_extension_subsystem_command_visibility(self):
        import external_data
        import native_resource_references
        from native_storage_file import FileStorage

        root,parent,child,_,form,definition,commands=self.subsystem_interface_fixture(with_interface=True)
        self.write_extension_command_interface(definition,commands.values(),visible=False)
        relations={parent:{root:1,child:1,form:0,**dict.fromkeys(commands,0)}}
        result,_=self.prepare_and_plan({parent:'Subsystem'},self.extension_names(),incoming=relations,relations=relations)
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[parent+'.1']))
        storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,_,streams),=external_data.iter_native(storage,{parent})
        raw=native.inflate(streams[parent+'.1'])
        self.assertEqual(native_resource_references.command_interface_references(raw)[1],commands.keys())
        self.assertIn('{"B",0}',native.render(native.Parser(raw.decode('utf-8-sig')).documents()[0]))

    def test_removes_interface_with_simultaneous_extension_subsystem_content_edit(self):
        root,parent,child,_,form,definition,commands=self.subsystem_interface_fixture(with_interface=True)
        interface=definition.with_suffix('')/'Ext/CommandInterface.xml'
        interface.unlink()
        raw=definition.read_bytes()
        catalog,target=next(iter(commands.items()))
        label=target.partition('.StandardCommand.')[0]
        raw=re.sub(rb'(>)(CommonForm\.[^<]+)(</xr:Item>)',lambda match:match[1]+label.encode()+match[3],raw,count=1)
        definition.write_bytes(raw)
        before={parent:{root:1,child:1,form:0,**dict.fromkeys(commands,0)}}
        after={parent:{root:1,child:1,catalog:0}}
        result,_=self.prepare_and_plan({parent:'Subsystem'},self.extension_names(),incoming=before,relations=after)
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[parent+'.1'],changed=[parent]))

    def extension_root_declaration(self, kind, name, properties):
        config=self.working/'Configuration.xml'
        prefix=config.read_bytes().partition(b'\r\n\t<Configuration ')[0]
        oid=str(uuid.uuid4())
        definition=self.working/(kind+'s')/(name+'.xml')
        definition.parent.mkdir(exist_ok=True)
        fields=''.join(f'\t\t\t<{key}>{value}</{key}>\r\n' if value else f'\t\t\t<{key}/>\r\n'
                       for key,value in [('Name',name),('Synonym',''),('Comment',''),*properties])
        body=(f'\r\n\t<{kind} uuid="{oid}">\r\n\t\t<Properties>\r\n{fields}'
              f'\t\t</Properties>\r\n\t</{kind}>\r\n</MetaDataObject>')
        definition.write_bytes(prefix+body.encode())
        self.register_extension_child(config,kind,name)
        return oid,definition

    def extension_command_group(self, name):
        return self.extension_root_declaration('CommandGroup',name,[
            ('Representation','Auto'),('ToolTip',''),('Picture',''),('Category','NavigationPanel')])

    def extension_common_command_fixture(self, *, existing=False):
        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        group,group_xml=self.extension_command_group('ExtensionCommandGroup')
        command,command_xml=self.extension_root_declaration('CommonCommand','ExtensionCommand',[
            ('Group','CommandGroup.'+group_xml.stem),('Representation','Auto'),('ToolTip',''),('Picture',''),
            ('Shortcut',''),('IncludeHelpInContents','false'),('CommandParameterType',''),('ParameterUseMode','Single'),
            ('ModifiesData','false'),('OnMainServerUnavalableBehavior','Auto')])
        module=command_xml.with_suffix('')/'Ext/CommandModule.bsl'
        module.parent.mkdir(parents=True)
        fixture=json.loads(Path(__file__).with_name('fixtures').joinpath('compiled_embedded_command.json').read_text(encoding='utf-8'))
        module.write_bytes(fixture['module_text'].replace('\n','\r\n').encode('utf-8-sig'))
        if existing:
            source=self.folder/'with-extension-command.cfe'
            extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
            self.base=source
        return root,command,group,command_xml,group_xml,module

    def remove_extension_root_declaration(self, kind, definition):
        config=self.working/'Configuration.xml'
        registration=f'\t\t\t<{kind}>{definition.stem}</{kind}>\r\n'.encode()
        raw=config.read_bytes()
        self.assertIn(registration,raw)
        config.write_bytes(raw.replace(registration,b'',1))
        definition.unlink()

    def test_prepares_extension_command_and_group_pictures(self):
        import commit_artifacts
        import configuration_export
        from extension_scoped_records import write_files

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        source=fixtures/'cfe_command_pictures_source_851.cfe'
        target=fixtures/'cfe_command_pictures_target_851.cfe'
        image=extension_image.read(source)
        root=image.manifest.root_id
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(source.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            base,_=extension_preparation.reverse_export(compiler,source,self.platform,work/'base')
            edited,_=extension_preparation.reverse_export(compiler,target,self.platform,work/'edited')
        _,_,inventory,_=configuration_export.inventory(edited.base)
        command,command_path=next((oid,row['path']) for oid,row in inventory.items() if row['name']=='ExtensionCommand')
        group,=(oid for oid,row in inventory.items() if row['name']=='ExtensionCommandGroup')
        picture,=(oid for oid,row in inventory.items() if row['name']=='ExtensionPicture')
        names={oid:row['name'] for oid,row in inventory.items()}
        owners={command:'CommonCommand',group:'CommandGroup'}
        with extension_image.open_records(target,extension_image.read(target)) as records:
            expected={oid:native.Parser(records[oid].decode('utf-8-sig')).documents() for oid in owners}
        with extension_image.open_records(source,image) as records:
            module=command+'.2'
            self.assertIn(module,records)
        relations={command:{root:1,group:0,picture:0},group:{root:1}}
        self.base=source
        command_only=work/'xml-command'
        write_files(command_only,base,base.keys()-{command_path})
        (command_only/command_path).write_bytes(edited[command_path])
        for active,target_xml,resource in (({command:'CommonCommand'},command_only,None),
                                           (owners,edited.base,target)):
            with self.subTest(active=tuple(active)):
                self.folder=work/('prepared-'+str(len(active)))
                self.folder.mkdir()
                self.working=target_xml
                result,plan=self.prepare_and_plan(active,names,resource_cf=resource,incoming={command:{group:0}},
                    relations={oid:relations[oid] for oid in active},expected_bodies=expected)
                self.assertCountEqual(result['plan']['native_records']['changed'],active)
                self.assertCountEqual(plan['plan']['capture_ids'],active)
                packet=commit_artifacts.artifact(self.folder/'prepared')['packet']
                command_proof,=(row for row in packet['verification'] if row['id']==command)
                stream,=(row for row in command_proof['streams'] if row['name']==module)
                self.assertIn('version',stream)
                self.assertNotIn('sha256',stream)

    def test_projects_extension_picture_rename_without_writing_unchanged_consumers(self):
        import commit_artifacts
        import configuration_export

        work=self.folder
        examples=(('cfe_command_pictures_target_851.cfe','CommonCommand','ExtensionCommand'),
                  ('cfe_own_subsystem_explanation_picture_content_851.cfe','Subsystem','CRSAPI_ChildSubsystem'))
        for filename,kind,name in examples:
            source=Path(__file__).with_name('fixtures')/filename
            image=extension_image.read(source)
            options=dict(backend='ibcmd',executable=EXE,base_cf=str(source.resolve()))
            with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                target,_=extension_preparation.reverse_export(compiler,source,self.platform,work/kind)
            _,_,inventory,_=configuration_export.inventory(target.base)
            consumer,=(row for row in inventory.values() if row['name']==name)
            picture,=(oid for oid,row in inventory.items() if row['kind']=='CommonPicture')
            self.base=source
            self.working=target.base
            names=self.extension_names()
            previous=names[picture]
            renamed=previous+'Renamed'
            self.rename_extension_root_declaration(self.working/inventory[picture]['path'],renamed)
            path=self.working/consumer['path']
            original=path.read_bytes()
            old_reference=f'CommonPicture.{previous}'.encode()
            self.assertIn(old_reference,original)
            self.folder=work/f'prepared-{kind}'
            self.folder.mkdir()
            result,plan=self.prepare_and_plan({picture:'CommonPicture'},names,renamed={picture:renamed})
            self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[picture]))
            self.assertEqual(set(result['plan']['projected_picture_files']),{consumer['path']})
            self.assertEqual(plan['plan']['capture_ids'],[picture])
            self.assertEqual(path.read_bytes(),original)

            if kind=='CommonCommand':
                command=consumer['id']
                group,=(oid for oid,row in inventory.items() if row['kind']=='CommandGroup')
                parent=consumer['parent_id']
                relations={parent:1,group:0,picture:0}
                edited=original.replace(b'<Comment/>',b'<Comment>Keep picture on rename</Comment>',1)
                for label,definition,expected_links in (
                        ('comment',edited,relations),
                        ('explicit',edited.replace(old_reference,b'StdPicture.Refresh'),{parent:1,group:0})):
                    with self.subTest(picture=label):
                        path.write_bytes(definition)
                        self.folder=work/label
                        self.folder.mkdir()
                        result,plan=self.prepare_and_plan(
                            {picture:'CommonPicture',command:kind},names,renamed={picture:renamed},
                            incoming={command:relations},relations={command:expected_links})
                        self.assertCountEqual(result['plan']['native_records']['changed'],[picture,command])
                        self.assertCountEqual(plan['plan']['capture_ids'],[picture,command])
                        self.assertEqual(bool(result['plan'].get('projected_picture_files')),label=='comment')
                        packet=commit_artifacts.artifact(self.folder/'prepared')['packet']
                        proof,=(row for row in packet['verification'] if row['id']==command)
                        self.assertEqual([row['name'] for row in proof['streams'] if 'version' in row],[command+'.2'])
                        self.assertEqual(path.read_bytes(),definition)

    def test_projects_extension_type_rename_without_writing_unchanged_consumer(self):
        import commit_artifacts
        import configuration_export
        import metadata_type_references
        import native_object_reader

        work=self.folder
        source=Path(__file__).with_name('fixtures')/'cfe_command_parameter_type_target_851.cfe'
        image=extension_image.read(source)
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(source.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            target,_=extension_preparation.reverse_export(compiler,source,self.platform,work/'working')
        _,_,inventory,_=configuration_export.inventory(target.base)
        command,=(oid for oid,row in inventory.items() if row['name']=='ExtensionCommand')
        enum,=(oid for oid,row in inventory.items() if row['kind']=='Enum')
        group,=(oid for oid,row in inventory.items() if row['kind']=='CommandGroup')
        self.base=source
        self.working=target.base
        names=self.extension_names()
        renamed=names[enum]+'Renamed'
        self.rename_extension_root_declaration(self.working/inventory[enum]['path'],renamed)
        path=self.working/inventory[command]['path']
        original=path.read_bytes()
        self.assertIn(f'EnumRef.{names[enum]}'.encode(),original)
        relations={command:{image.manifest.root_id:1,group:0,enum:0}}
        with extension_image.open_records(source,image) as records:
            docs=native.Parser(records[command].decode('utf-8-sig')).documents()
        expected_types=metadata_type_references.type_ids(
            native_object_reader.declaration_type_pattern(docs,command,'CommonCommand'))
        self.assertEqual(len(expected_types),1)
        edited=original.replace(b'<Comment/>',b'<Comment>Verified retained type</Comment>',1)
        self.assertNotEqual(edited,original)

        for label,definition,owners in (
                ('rename',original,{enum:'Enum'}),('edit',edited,{enum:'Enum',command:'CommonCommand'})):
            with self.subTest(case=label):
                self.folder=work/label
                self.folder.mkdir()
                path.write_bytes(definition)
                result,plan=self.prepare_and_plan(owners,names,renamed={enum:renamed},
                    incoming=relations,relations={oid:links for oid,links in relations.items() if oid in owners})
                self.assertCountEqual(result['plan']['native_records']['changed'],owners)
                self.assertEqual(set(result['plan']['projected_type_name_files']),{inventory[command]['path']})
                self.assertCountEqual(plan['plan']['capture_ids'],owners)
                self.assertEqual(path.read_bytes(),definition)
                packet=commit_artifacts.artifact(self.folder/'prepared')['packet']
                self.assertEqual({row['id'] for row in packet['verification']},owners.keys())
                if command in owners:
                    import external_data
                    from native_storage_file import FileStorage

                    proof,=(row for row in packet['verification'] if row['id']==command)
                    self.assertEqual([row['name'] for row in proof['streams'] if 'version' in row],[command+'.2'])
                    storage=FileStorage(self.folder/'prepared-storage.bin')
                    (_,_,packed,_),=external_data.iter_native(storage,{command},partial_externals=True)
                    docs=native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
                    pattern=native_object_reader.declaration_type_pattern(docs,command,'CommonCommand')
                    self.assertEqual(metadata_type_references.type_ids(pattern),expected_types)

    def test_prepares_extension_command_declaration_properties(self):
        import commit_artifacts
        import configuration_export
        import module_commit
        import native_object_profiles
        from native_inline import at

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        source=fixtures/'cfe_command_pictures_source_851.cfe'
        target=fixtures/'cfe_command_declaration_properties_851.cfe'
        image=extension_image.read(source)
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(source.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            base,_=extension_preparation.reverse_export(compiler,source,self.platform,work/'base')
            edited,_=extension_preparation.reverse_export(compiler,target,self.platform,work/'edited')
        _,_,inventory,_=configuration_export.inventory(edited.base)
        owners={oid:row['kind'] for oid,row in inventory.items()
                if row['name'] in ('ExtensionCommand','ExtensionCommandGroup')}
        command,=(oid for oid,kind in owners.items() if kind=='CommonCommand')
        group,=(oid for oid,kind in owners.items() if kind=='CommandGroup')
        root=image.manifest.root_id
        names={oid:row['name'] for oid,row in inventory.items()}
        with extension_image.open_records(source,image) as original, \
                extension_image.open_records(target,extension_image.read(target)) as witness:
            bodies={oid:native.Parser(witness[oid].decode('utf-8-sig')).documents() for oid in owners}
            self.assertEqual(module_commit.source_text(original[command+'.2']),
                             module_commit.source_text(witness[command+'.2']))
            failures=((command,'ToolTip','Unexpected tooltip'),(group,'Representation','1'))
            for oid,field,value in failures:
                row=inventory[oid]
                layout=native_object_profiles.layout(row['kind'],self.platform)
                damaged=native.Parser(witness[oid].decode('utf-8-sig')).documents()
                if field=='ToolTip':
                    at(damaged[0],layout['localized_properties'][field])[2].value=value
                else:
                    at(damaged[0],layout['scalar_properties'][field]['path']).value=value
                with self.assertRaisesRegex(ValueError,f'differs from the declared {field}'):
                    extension_properties.verify(base[row['path']],edited[row['path']],original[oid],
                        native.text_bytes(damaged),oid,row['name'],row['kind'],self.platform)

        self.base=source
        self.working=edited.base
        for label,donor in (('xml',None),('cfe',target)):
            with self.subTest(route=label):
                self.folder=work/('prepared-'+label)
                self.folder.mkdir()
                result,plan=self.prepare_and_plan(owners,names,resource_cf=donor,expected_bodies=bodies,
                                                  incoming={command:{group:0}})
                self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=sorted(owners)))
                self.assertCountEqual(plan['plan']['capture_ids'],owners)
                packet=commit_artifacts.artifact(self.folder/'prepared')['packet']
                proofs={row['id']:row for row in packet['verification']}
                self.assertEqual(proofs[group]['relations'],{root:1})
                self.assertEqual(proofs[command]['relations'],{root:1,group:0})
                stream,=proofs[command]['streams']
                self.assertEqual(set(stream),{'name','version'})
                self.assertEqual(stream['name'],command+'.2')
                self.assertIn(dict(object_id=command,action=0,**stream),packet['externals'])

    def test_prepares_extension_command_parameter_type_from_verified_cfe(self):
        import commit_artifacts
        import configuration_export
        import extension_body_relations
        import metadata_type_references
        import native_object_reader
        from extension_scoped_records import write_files

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        source=fixtures/'cfe_command_parameter_type_source_851.cfe'
        target=fixtures/'cfe_command_parameter_type_target_851.cfe'
        image=extension_image.read(source)
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(source.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            base,_=extension_preparation.reverse_export(compiler,source,self.platform,work/'base')
            edited,_=extension_preparation.reverse_export(compiler,target,self.platform,work/'edited')
        _,_,inventory,_=configuration_export.inventory(edited.base)
        command,=(oid for oid,row in inventory.items() if row['name']=='ExtensionCommand')
        group,=(oid for oid,row in inventory.items() if row['name']=='ExtensionCommandGroup')
        enum,=(oid for oid,row in inventory.items() if row['name']=='ExtensionState')
        root=image.manifest.root_id
        name=inventory[command]['name']
        path=inventory[command]['path']
        kind='CommonCommand'
        names={oid:row['name'] for oid,row in inventory.items()}
        plain={root:1,group:0}
        typed=plain|{enum:0}
        with extension_image.open_records(source,image) as original, \
                extension_image.open_records(target,extension_image.read(target)) as witness:
            bodies=[native.Parser(records[command].decode('utf-8-sig')).documents()
                    for records in (original,witness)]
            pattern=native_object_reader.declaration_type_pattern(bodies[1],command,kind)
            enum_type,=metadata_type_references.type_ids(pattern)
            self.assertNotEqual(enum_type,enum)
            self.assertIn('{"S",42,1}',[native.render(item) for item in pattern[1:]])
            bad=native.Parser(witness[command].decode('utf-8-sig')).documents()
            field=native_object_reader.declaration_type_pattern(bad,command,kind)
            reference,=(item for item in field[1:] if native.val(item[0])=='#')
            reference[1]=native.atom(enum)
            index=compiled_graph.TypeIndex(inventory,witness,self.platform,include_extension=True)
            with self.assertRaisesRegex(ValueError,'CommandParameterType UUIDs differ'):
                extension_body_relations.verify_fields(index,inventory[command],native.text_bytes(bad),edited[path])

        for label,initial,donor,xml,previous,relations,expected in (
                ('composite',source,target,edited,plain,typed,bodies[1]),
                ('clear',target,source,base,typed,plain,bodies[0])):
            with self.subTest(route=label):
                self.base=initial
                self.working=xml.base
                self.folder=work/label
                self.folder.mkdir()
                result,plan=self.prepare_and_plan({command:kind},names,resource_cf=donor,
                    incoming={command:previous},relations={command:relations},expected_bodies={command:expected})
                self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[command]))
                self.assertEqual(plan['plan']['capture_ids'],[command])
                packet=commit_artifacts.artifact(self.folder/'prepared')['packet']
                proof,=packet['verification']
                stream,=proof['streams']
                self.assertEqual(stream['name'],command+'.2')
                self.assertIn(dict(object_id=command,action=0,**stream),packet['externals'])

        self.base=source
        self.working=work/'incorrect-qualifier'
        write_files(self.working,edited,edited.keys()-{path})
        changed=edited[path].replace(b'<v8:Length>42</v8:Length>',b'<v8:Length>43</v8:Length>',1)
        self.assertNotEqual(changed,edited[path])
        (self.working/path).write_bytes(changed)
        with self.assertRaisesRegex(ValueError,'differs'):
            extension_preparation.prepare(dict(self.request(),resource_cf=str(target),
                output_cfe=str(work/'incorrect-qualifier.cfe')))

    def test_creates_extension_common_command_with_its_group_and_module(self):
        root,command,group,_,_,module=self.extension_common_command_fixture()
        relations={command:{root:1,group:0},group:{root:1}}
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created=relations,relations=relations)
        self.assertCountEqual(result['plan']['new_ids'],relations)
        self.assertCountEqual(result['plan']['native_records']['added'],[command,group,command+'.2'])
        self.assertEqual(result['plan']['record_outputs'][command+'.2'],[module.relative_to(self.working).as_posix()])
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def test_reassigns_extension_command_to_platform_group_with_module_edit(self):
        import external_data
        import module_commit
        import native_commands
        from native_resource_references import STANDARD_COMMAND_GROUP_IDS
        from native_storage_file import FileStorage

        root,command,group,command_xml,group_xml,module=self.extension_common_command_fixture(existing=True)
        names=self.extension_names()
        form=next(iter(self.form)).partition('.')[0]
        value=b'NavigationPanelOrdinary'
        command_xml.write_bytes(command_xml.read_bytes().replace(b'CommandGroup.ExtensionCommandGroup',value,1))
        module.write_bytes(module.read_bytes().replace(b'EndProcedure',b'    Message("Updated");\r\nEndProcedure',1))
        self.remove_extension_root_declaration('CommandGroup',group_xml)
        owners={root:'Configuration',command:'CommonCommand',group:'CommandGroup'}
        result,planned=self.prepare_and_plan(owners,names,removed=[group],
            incoming={command:{group:0,form:0}},relations={command:{root:1,form:0}})
        self.assertEqual(result['plan']['removed_ids'],[group])
        self.assertCountEqual(result['plan']['native_records']['changed'],[root,command,command+'.2'])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)
        storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,packed,streams),=external_data.iter_native(storage,{command})
        docs=native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
        self.assertEqual(native.val(native_commands.common_group_atom(docs)),STANDARD_COMMAND_GROUP_IDS[value.decode()])
        self.assertIn('Message("Updated")',module_commit.source_text(native.inflate(streams[command+'.2'])))

    def replace_extension_common_command_group(self):
        root,command,group,command_xml,group_xml,_=self.extension_common_command_fixture(existing=True)
        names=self.extension_names()
        replacement,replacement_xml=self.extension_command_group('ReplacementCommandGroup')
        command_xml.write_bytes(command_xml.read_bytes().replace(
            group_xml.stem.encode(),replacement_xml.stem.encode(),1))
        self.remove_extension_root_declaration('CommandGroup',group_xml)
        owners={root:'Configuration',command:'CommonCommand',group:'CommandGroup'}
        relations={command:{root:1,replacement:0},replacement:{root:1}}
        return root,command,group,replacement,owners,names,relations

    def test_reassigns_extension_command_to_a_new_group_in_same_packet(self):
        root,command,group,replacement,owners,names,relations=self.replace_extension_common_command_group()
        result,_=self.prepare_and_plan(owners,names,created=[replacement],removed=[group],
            incoming={command:{group:0}},relations=relations)
        self.assertEqual(result['plan']['new_ids'],[replacement])
        self.assertEqual(result['plan']['removed_ids'],[group])
        self.assertCountEqual(result['plan']['native_records']['changed'],[root,command])

    def test_retargets_extension_command_group_with_unchanged_xml(self):
        from external_data import VersionIndex, iter_native
        import native_commands
        from native_storage_file import FileStorage

        root,command,old,command_xml,group_xml,_ = self.extension_common_command_fixture(existing=True)
        names = self.extension_names()
        original_command = command_xml.read_bytes()
        _,new = self.replace_extension_declaration_identity(group_xml)
        names[new] = names[old]
        result,planned = self.prepare_and_plan(
            {root:'Configuration',command:'CommonCommand',old:'CommandGroup'},names,
            created={new},removed={old},incoming={command:{root:1,old:0}},
            relations={command:{root:1,new:0},new:{root:1}})
        self.assertEqual(command_xml.read_bytes(),original_command)
        self.assertEqual(result['plan']['retargeted_body_fields'],{command:['Group']})
        self.assertEqual(result['plan']['native_records'],dict(added=[new],removed=[old],changed=sorted([root,command])))
        self.assertCountEqual(planned['plan']['capture_ids'],[root,command,old])
        payload = VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,packed,streams), = iter_native(payload,{command},partial_externals=True)
        self.assertFalse(streams)
        body = native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
        self.assertEqual(native.val(native_commands.common_group_atom(body)),new)

    def test_retargets_extension_subsystem_ordered_content_with_unchanged_xml(self):
        from external_data import VersionIndex, iter_native
        import native_object_reader
        from native_storage_file import FileStorage

        _,retained,_,_ = self.create_common_form()
        root,subsystem,child,_,paths = self.add_extension_subsystems()
        declaration = paths[subsystem]
        names = self.extension_names()
        registered = f'\t\t\t\t<xr:Item xsi:type="xr:MDObjectRef">CommonForm.{names[retained]}</xr:Item>\r\n'.encode()
        closing = b'\t\t\t</Content>'
        raw = declaration.read_bytes().replace(closing,registered+closing,1)
        declaration.write_bytes(raw)
        source = self.folder/'with-subsystem-content.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base = source

        original_content = declaration.read_bytes()
        old = next(iter(self.form)).removesuffix('.0')
        _,new = self.replace_extension_declaration_identity(self.working/'CommonForms'/(names[old]+'.xml'))
        names[new] = names[old]
        before_links = {root:1,child:1,old:0,retained:0}
        after_links = {root:1,child:1,new:0,retained:0}
        result,_ = self.prepare_and_plan({root:'Configuration',subsystem:'Subsystem',old:'CommonForm'},names,
                                         created={new},removed={old},incoming={subsystem:before_links},
                                         relations={subsystem:after_links,new:{root:1}})
        self.assertEqual(declaration.read_bytes(),original_content)
        self.assertEqual(result['plan']['retargeted_body_fields'],{subsystem:['Content']})
        self.assertEqual(result['plan']['native_records'],
                         dict(added=[new,new+'.0'],removed=[old,old+'.0'],changed=sorted([root,subsystem])))
        payload = VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,packed,_), = iter_native(payload,{subsystem})
        self.assertEqual(native_object_reader.subsystem_content(native.inflate(packed)),(new,retained))

    def test_refuses_unreviewed_native_reference_substitution_for_unchanged_command(self):
        from agent_cli import CLIError

        root,command,old,_,group_xml,_ = self.extension_common_command_fixture(existing=True)
        names = self.extension_names()
        _,new = self.replace_extension_declaration_identity(group_xml)
        names[new] = names[old]
        compile_verified = extension_preparation.compile_verified

        def incorrect_replacement(*args,**kwargs):
            report,image,binding = compile_verified(*args,**kwargs)
            if old in report.get('replaced_declarations',{}):
                report['replaced_declarations'][old] = root
            return report,image,binding

        with patch.object(extension_preparation,'compile_verified',side_effect=incorrect_replacement):
            with self.assertRaisesRegex(CLIError,'substitution for Group differs from the verified replacements'):
                self.prepare_and_plan({root:'Configuration',command:'CommonCommand',old:'CommandGroup'},names,
                                      created={new},removed={old},incoming={command:{root:1,old:0}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def test_keeps_extension_group_when_another_retained_object_references_it(self):
        from agent_cli import CLIError

        _,command,group,replacement,owners,names,_=self.replace_extension_common_command_group()
        form=next(iter(self.form)).partition('.')[0]
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan(owners,names,created=[replacement],removed=[group],
                                  incoming={command:{group:0},form:{group:0}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def test_removes_extension_common_command_and_its_group(self):
        root,command,group,command_xml,group_xml,module=self.extension_common_command_fixture(existing=True)
        names=self.extension_names()
        self.remove_extension_root_declaration('CommonCommand',command_xml)
        self.remove_extension_root_declaration('CommandGroup',group_xml)
        shutil.rmtree(module.parent.parent)
        owners={root:'Configuration',command:'CommonCommand',group:'CommandGroup'}
        result,_=self.prepare_and_plan(owners,names,removed=[command,group],incoming={command:{group:0}})
        self.assertCountEqual(result['plan']['removed_ids'],[command,group])
        self.assertCountEqual(result['plan']['native_records']['removed'],[command,group,command+'.2'])

    def test_adds_interface_to_existing_extension_common_command(self):
        root,command,group,definition,_,module=self.extension_common_command_fixture()
        other=str(uuid.uuid4())
        other_xml=definition.with_name('AnotherExtensionCommand.xml')
        other_xml.write_bytes(definition.read_bytes().replace(command.encode(),other.encode(),1).replace(
            b'<Name>ExtensionCommand</Name>',b'<Name>AnotherExtensionCommand</Name>',1))
        other_module=other_xml.with_suffix('')/'Ext/CommandModule.bsl'
        other_module.parent.mkdir(parents=True)
        shutil.copyfile(module,other_module)
        self.register_extension_child(self.working/'Configuration.xml','CommonCommand',other_xml.stem)
        source=self.folder/'with-two-extension-commands.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base=source
        path=self.write_extension_command_interface(definition,['CommonCommand.'+other_xml.stem])
        result,_=self.prepare_and_plan({command:'CommonCommand'},self.extension_names(),
            incoming={command:{group:0},other:{group:0}},relations={command:{root:1,group:0,other:0}})
        self.assertEqual(result['plan']['native_records'],dict(added=[command+'.0'],removed=[],changed=[]))
        self.assertEqual(result['plan']['record_outputs'][command+'.0'],[path.relative_to(self.working).as_posix()])

    def test_removes_module_from_existing_extension_common_command(self):
        root,command,group,_,_,module=self.extension_common_command_fixture(existing=True)
        module.unlink()
        relations={command:{root:1,group:0}}
        result,_=self.prepare_and_plan({command:'CommonCommand'},self.extension_names(),incoming=relations)
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[command+'.2'],changed=[]))

    def extension_boolean_constant(self, name):
        from test_functional_options import boolean_type

        fixture=Path(__file__).with_name('fixtures')/'ibcmd_document/baseline/Constants/CRSAPI_XML851Constant.xml'
        path=self.working/'Constants'/(name+'.xml')
        path.parent.mkdir(exist_ok=True)
        oid=str(uuid.uuid4())
        raw=boolean_type(fixture.read_text(encoding='utf-8-sig')).replace(fixture.stem,name)
        raw=re.sub(r'uuid="[^"]+"',f'uuid="{oid}"',raw)
        raw=re.sub(r'(<xr:(?:TypeId|ValueId)>)[^<]+',lambda match:match[1]+str(uuid.uuid4()),raw)
        path.write_bytes(b'\xef\xbb\xbf'+'\r\n'.join(raw.splitlines()).encode())
        self.register_extension_child(self.working/'Configuration.xml','Constant',name)
        return oid,path

    def extension_option_fixture(self, *, existing=False):
        from test_functional_options import boolean_attribute_xml

        root,branches=self.add_catalog_and_document(form_kinds=())
        catalog,catalog_path=branches['Catalog'][0],branches['Catalog'][2]
        field=str(uuid.uuid4())
        attribute=re.sub(r'uuid="[^"]+"',f'uuid="{field}"',boolean_attribute_xml(),count=1)
        attribute='\r\n'.join(attribute.splitlines()).encode()
        catalog_path.write_bytes(catalog_path.read_bytes().replace(
            b'<ChildObjects/>',b'<ChildObjects>\r\n\t\t\t'+attribute+b'\r\n\t\t</ChildObjects>',1))
        stock=self.folder/'with-option-targets.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(stock)))
        self.base=stock
        form_stream,form_path=next(iter(self.form.items()))
        form=form_stream.partition('.')[0]
        constant,constant_path=self.extension_boolean_constant('ExtensionFeatureFlag')
        option,option_path=self.extension_root_declaration('FunctionalOption','ExtensionFeature',[
            ('Location','Constant.'+constant_path.stem),('PrivilegedGetMode','false'),
            ('Content',f'\r\n\t\t\t\t<xr:Object>CommonForm.{form_path.split("/")[1]}</xr:Object>\r\n\t\t\t')])
        parameter,parameter_path=self.extension_root_declaration('FunctionalOptionsParameter','ExtensionFeatureKey',[
            ('Use',f'\r\n\t\t\t\t<xr:Item xsi:type="xr:MDObjectRef">Catalog.{catalog_path.stem}</xr:Item>\r\n\t\t\t')])
        if existing:
            fixture=self.folder/'with-extension-options.cfe'
            extension_preparation.prepare(dict(self.request(),output_cfe=str(fixture)))
            self.base=fixture
        info=dict(root=root,catalog=catalog,catalog_path=catalog_path,field=field,document=branches['Document'][0],
                  document_path=branches['Document'][2],form=form,constant=constant,constant_path=constant_path,
                  option=option,option_path=option_path,parameter=parameter,parameter_path=parameter_path)
        return info

    def test_creates_extension_functional_option_parameter_and_constant(self):
        source=self.extension_option_fixture()
        root,constant,option,parameter=[source[key] for key in ('root','constant','option','parameter')]
        relations={constant:{root:1},option:{root:1,constant:0,source['form']:0},
                   parameter:{root:1,source['catalog']:0}}
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created=relations,relations=relations)
        self.assertCountEqual(result['plan']['new_ids'],relations)
        self.assertCountEqual(result['plan']['native_records']['added'],relations)
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def test_changes_extension_option_location_content_privilege_and_parameter_use(self):
        import external_data
        import native_object_reader
        from native_storage_file import FileStorage

        source=self.extension_option_fixture(existing=True)
        root,constant,option,parameter=[source[key] for key in ('root','constant','option','parameter')]
        option_path,parameter_path=source['option_path'],source['parameter_path']
        names=self.extension_names()
        module=next(iter(self.module)).partition('.')[0]
        catalog_label='Catalog.'+source['catalog_path'].stem
        document_label='Document.'+source['document_path'].stem
        raw=option_path.read_bytes().replace(b'Constant.ExtensionFeatureFlag',(catalog_label+'.Attribute.FeatureEnabled').encode())
        raw=raw.replace(b'<PrivilegedGetMode>false',b'<PrivilegedGetMode>true')
        item=re.search(rb'\t\t\t\t<xr:Object>CommonForm\.[^<]+</xr:Object>\r\n',raw)[0]
        contents=''.join(f'\t\t\t\t<xr:Object>{label}</xr:Object>\r\n' for label in (document_label,catalog_label))
        raw=raw.replace(item,contents.encode(),1)
        option_path.write_bytes(raw)
        parameter_path.write_bytes(parameter_path.read_bytes().replace(catalog_label.encode(),document_label.encode()))
        self.remove_extension_root_declaration('Constant',source['constant_path'])
        owners={root:'Configuration',constant:'Constant',option:'FunctionalOption',parameter:'FunctionalOptionsParameter'}
        incoming={option:{constant:0,source['form']:0,module:0},parameter:{source['catalog']:0}}
        relations={option:{root:1,source['catalog']:0,source['document']:0,module:0},
                   parameter:{root:1,source['document']:0}}
        result,_=self.prepare_and_plan(owners,names,removed=[constant],incoming=incoming,relations=relations)
        self.assertEqual(result['plan']['removed_ids'],[constant])
        self.assertCountEqual(result['plan']['native_records']['changed'],[root,option,parameter])
        storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,packed,_),=external_data.iter_native(storage,{option},stream_filter=lambda *_:False)
        docs=native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
        fields=native_object_reader.functional_option_fields(docs,option,'FunctionalOption')
        self.assertEqual(native.val(fields[2]),source['field'])
        self.assertEqual(native_object_reader.metadata_reference_list_values(fields[3],wrapped=True),
                         (source['document'],source['catalog']))
        self.assertEqual(native.val(fields[4]),'1')

    def test_removes_extension_option_parameter_and_constant_together(self):
        source=self.extension_option_fixture(existing=True)
        root,constant,option,parameter=[source[key] for key in ('root','constant','option','parameter')]
        names=self.extension_names()
        kinds={constant:'Constant',option:'FunctionalOption',parameter:'FunctionalOptionsParameter'}
        for key in ('constant','option','parameter'):
            self.remove_extension_root_declaration(kinds[source[key]],source[key+'_path'])
        incoming={option:{constant:0,source['form']:0},parameter:{source['catalog']:0}}
        result,_=self.prepare_and_plan({root:'Configuration',**kinds},names,removed=kinds,incoming=incoming)
        self.assertCountEqual(result['plan']['removed_ids'],kinds)
        self.assertCountEqual(result['plan']['native_records']['removed'],kinds)

    def test_changes_extension_constant_to_a_catalog_reference_type(self):
        self.verify_extension_constant_references(include_primitive=False)

    def test_adds_catalog_reference_to_extension_primitive_constant(self):
        self.verify_extension_constant_references(include_primitive=True)

    def test_adds_catalog_and_document_references_to_extension_constant(self):
        self.verify_extension_constant_references(include_primitive=True,reference_kinds=('Catalog','Document'))

    def test_prepares_extension_constant_with_only_reference_alternatives(self):
        self.verify_extension_constant_references(include_primitive=False,reference_kinds=('Catalog','Document'),
                                                  include_type_set=True)

    def verify_extension_constant_references(self, *, include_primitive, reference_kinds=('Catalog',),
                                              include_type_set=False):
        import external_data
        import metadata_type_references
        import native_object_reader
        from native_storage_file import FileStorage

        typed=self.extension_typed_declarations(with_catalog=True) if include_type_set else None
        root,branches=(typed['root'],typed['branches']) if typed else self.add_catalog_and_document(form_kinds=())
        dependencies={root:1}
        target_types=set()
        declarations=[]
        for offset,kind in enumerate(reference_kinds):
            provider,_,provider_path=branches[kind]
            raw=provider_path.read_bytes()
            label=('cfg:'+kind+'Ref.'+provider_path.stem).encode()
            original_type=re.search(rb'(?s)name="'+kind.encode()+rb'Ref\.[^"]+".*?<xr:TypeId>([^<]+)',raw)[1]
            target_type=f'eeeeeeee-82e4-48b0-8eee-29d52beeeee{offset}'
            provider_path.write_bytes(raw.replace(original_type,target_type.encode(),1))
            declarations.append(b'<v8:Type>'+label+b'</v8:Type>')
            dependencies[provider]=0
            target_types.add(target_type)
        if typed:
            target_type=f'eeeeeeee-82e4-48b0-8eee-29d52beeeee{len(target_types)}'
            path=typed['type_path']
            path.write_bytes(path.read_bytes().replace(typed['type_id'].encode(),target_type.encode(),1))
            declarations.append(typed['type_ref'].encode())
            dependencies[typed['defined']]=0
            target_types.add(target_type)
        constant,path=self.extension_boolean_constant('ExtensionTypedValue')
        module=path.with_suffix('')/'Ext/ValueManagerModule.bsl'
        module.parent.mkdir(parents=True)
        shutil.copyfile(self.working/next(iter(self.module.values())),module)
        source=self.folder/'with-extension-constant.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base=source
        boolean=b'<v8:Type>xs:boolean</v8:Type>'
        if include_primitive:
            declarations.insert(0,boolean)
        reference=b'\r\n\t\t\t\t'.join(declarations)
        path.write_bytes(path.read_bytes().replace(boolean,reference,1))
        relations={constant:dependencies}
        result,planned=self.prepare_and_plan({constant:'Constant'},self.extension_names(),relations=relations)
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[constant]))
        self.assertEqual(planned['plan']['capture_ids'],[constant])
        storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,packed,_),=external_data.iter_native(storage,{constant},partial_externals=True,stream_filter=lambda *_:False)
        docs=native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
        pattern=native_object_reader.declaration_type_pattern(docs,constant,'Constant')
        self.assertEqual(metadata_type_references.type_ids(pattern),target_types)
        self.assertEqual(len(pattern),1+len(target_types)+int(include_primitive))
        if include_primitive:
            self.assertTrue(any(native.render(arm)=='{"B"}' for arm in pattern[1:]))

    def extension_typed_declarations(self, *, existing=False, with_catalog=False):
        branches={}
        if with_catalog:
            root,branches=self.add_catalog_and_document(form_kinds=())
        else:
            self.versioned_source()
            root=extension_image.read(self.base).manifest.root_id
        configuration=self.working/'Configuration.xml'
        prefix=configuration.read_bytes().partition(b'\r\n\t<Configuration ')[0]
        name='ExtensionCodeType'
        defined,type_id,value_id=(str(uuid.uuid4()) for _ in range(3))
        type_path=self.working/'DefinedTypes'/(name+'.xml')
        type_path.parent.mkdir(exist_ok=True)
        raw=(f'\r\n\t<DefinedType uuid="{defined}">\r\n\t\t<InternalInfo>\r\n'
             f'\t\t\t<xr:GeneratedType name="DefinedType.{name}" category="DefinedType">\r\n'
             f'\t\t\t\t<xr:TypeId>{type_id}</xr:TypeId>\r\n\t\t\t\t<xr:ValueId>{value_id}</xr:ValueId>\r\n'
             '\t\t\t</xr:GeneratedType>\r\n\t\t</InternalInfo>\r\n\t\t<Properties>\r\n'
             f'\t\t\t<Name>{name}</Name>\r\n\t\t\t<Synonym/>\r\n\t\t\t<Comment/>\r\n\t\t\t<Type>\r\n'
             '\t\t\t\t<v8:Type>xs:string</v8:Type>\r\n\t\t\t\t<v8:StringQualifiers>\r\n'
             '\t\t\t\t\t<v8:Length>32</v8:Length>\r\n\t\t\t\t\t<v8:AllowedLength>Variable</v8:AllowedLength>\r\n'
             '\t\t\t\t</v8:StringQualifiers>\r\n\t\t\t</Type>\r\n\t\t</Properties>\r\n\t</DefinedType>\r\n</MetaDataObject>')
        type_path.write_bytes(prefix+raw.encode())
        self.register_extension_child(configuration,'DefinedType',name)
        constant,constant_path=self.extension_boolean_constant('ExtensionCodeValue')
        type_ref=f'<v8:TypeSet>cfg:DefinedType.{name}</v8:TypeSet>'
        constant_path.write_bytes(constant_path.read_bytes().replace(b'<v8:Type>xs:boolean</v8:Type>',type_ref.encode(),1))
        parameter,parameter_path=self.extension_root_declaration('SessionParameter','ExtensionCodeParameter',[
            ('Type',f'\r\n\t\t\t\t{type_ref}\r\n\t\t\t')])
        if existing:
            source=self.folder/'with-extension-typed-declarations.cfe'
            extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
            self.base=source
        return dict(root=root,defined=defined,type_id=type_id,value_id=value_id,type_path=type_path,
                    constant=constant,constant_path=constant_path,parameter=parameter,parameter_path=parameter_path,
                    branches=branches,type_ref=type_ref)

    def test_creates_extension_defined_type_with_constant_and_session_parameter(self):
        case=self.extension_typed_declarations()
        root,defined,constant,parameter=[case[key] for key in ('root','defined','constant','parameter')]
        relations={defined:{root:1},constant:{root:1,defined:0},parameter:{root:1,defined:0}}
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created=relations,relations=relations)
        self.assertCountEqual(result['plan']['new_ids'],relations)
        self.assertCountEqual(result['plan']['native_records']['added'],relations)
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def test_plans_adopted_defined_type_and_its_type_extension(self):
        from agent_cli import CLIError
        import configuration_export
        import extension_adopted_type
        import metadata_type_references
        from external_data import VersionIndex,iter_native
        from native_object_reader import declaration_type_pattern
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        empty=fixtures/'cfe_adopted_catalog_and_renamed_document_851.cfe'
        plain,extended,reference=(fixtures/f'cfe_adopted_definedtype_{case}_851.cfe'
                                  for case in ('plain','extended','reference'))
        root=extension_image.read(empty).manifest.root_id
        oid='d92450d3-832f-4b2f-92b5-31d21695e13e'
        name='AddressedCodeType'
        binding='ac4987e0-bd7f-4f82-bdd1-fa71ee316966'
        root_owner={root:'Configuration'}
        defined={oid:'DefinedType'}

        def case(label, base, target):
            self.folder=work/label
            self.folder.mkdir()
            self.base=base
            self.working=self.folder/'export'
            options=dict(backend='ibcmd',executable=EXE,base_cf=str(base))
            with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                extension_preparation.reverse_export(compiler,target,self.platform,self.working)
            return self.extension_names()

        setups=(('adopt',empty,plain,None),('adopt-extended',empty,extended,None),
                ('extend',plain,extended,None),('donor',plain,extended,extended),
                ('reference',extended,reference,None),('clear',reference,plain,None))
        for label,base,target,resource in setups:
            with self.subTest(route=label):
                names=case(label,base,target)
                _,_,inventory,_=configuration_export.inventory(self.working,file_backed=True)
                catalog,=(key for key,row in inventory.items() if row['name']=='CRSAPI_TestCatalog')
                catalog_type=compiled_graph.generated_type_aliases(inventory[catalog])['cfg:CatalogRef.CRSAPI_TestCatalog']
                created=base==empty
                owners=root_owner if created else defined
                incoming={oid:{catalog:0}} if base==reference else None
                relations={root:1,catalog:0} if target==reference else {root:1}
                result,planned=self.prepare_and_plan(
                    owners,names,created=defined if created else (),resource_cf=resource,incoming=incoming,
                    relations={oid:relations})
                self.assertEqual(result['plan']['native_records'],dict(
                    added=[oid] if created else [],removed=[],changed=[root if created else oid]))
                self.assertEqual(planned['plan']['capture_ids'],list(owners))
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,_,body,_),=iter_native(storage,{oid},partial_externals=True)
                docs=native.Parser(native.inflate(body).decode('utf-8-sig')).documents()
                state=extension_adopted_type.registration(compiled_graph.common_identity(docs,oid,name))
                self.assertEqual(state.binding,binding)
                pattern=state.addition
                if not created:
                    self.assertEqual(native.render(declaration_type_pattern(docs,oid,'DefinedType')),'{"Pattern",{"S",10,1}}')
                if target==reference:
                    self.assertEqual(metadata_type_references.type_ids(pattern),{catalog_type})
                elif target==extended:
                    self.assertEqual(native.render(pattern),'{"Pattern",{"B"}}')
                else:
                    self.assertIsNone(pattern)

        image=extension_image.read(extended)
        with extension_image.open_records(extended,image) as records:
            docs=native.Parser(records[oid].decode('utf-8-sig')).documents()
        declaration_type_pattern(docs,oid,'DefinedType')[1][1].value='11'
        modified=work/'changed-base-type.cfe'
        extension_image.restore_packed(extended,image,extended,image,set(),modified,
            replacements={oid:native.text_bytes(docs)})
        names=case('changed-base-type',plain,extended)
        with self.assertRaisesRegex(CLIError,'Compiled extension body changed outside verified properties'):
            self.prepare_and_plan(defined,names,resource_cf=modified)

        names=case('remove-adoption',plain,empty)|{oid:name}
        result,planned=self.prepare_and_plan(root_owner|defined,names,removed=defined)
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[oid],changed=[root]))
        self.assertCountEqual(planned['plan']['capture_ids'],root_owner|defined)

    def test_plans_checked_and_added_adopted_type_values(self):
        from agent_cli import CLIError
        import configuration_export
        import extension_adopted_type
        import metadata_type_references
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        plain,checked,combined,added=(fixtures/f'cfe_checked_defined_type_{kind}_851.cfe'
                                     for kind in ('plain','checked','combined','added'))
        root=extension_image.read(plain).manifest.root_id
        oid='d92450d3-832f-4b2f-92b5-31d21695e13e'
        name,kind='AddressedCodeType','DefinedType'
        owners={oid:kind}

        def case(label, base, target):
            self.folder=work/label
            self.folder.mkdir()
            self.base=base
            self.working=self.folder/'export'
            options=dict(backend='ibcmd',executable=EXE,base_cf=str(base))
            with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                extension_preparation.reverse_export(compiler,target,self.platform,self.working)
            return self.extension_names()

        def raw_body(path):
            with extension_image.open_records(path,extension_image.read(path)) as records:
                return native.Parser(records[oid].decode('utf-8-sig')).documents()

        cases=(('check-only',plain,checked,None),('add',checked,combined,None),
               ('combine',plain,combined,None),('donor',plain,combined,combined),
               ('drop-check',combined,added,None),('drop-addition',combined,checked,None),
               ('clear',combined,plain,None))
        for label,base,target,resource in cases:
            with self.subTest(route=label):
                names=case(label,base,target)
                _,_,inventory,_=configuration_export.inventory(self.working,file_backed=True)
                catalog,=(key for key,entry in names.items() if entry=='CRSAPI_TestCatalog')
                doc,=(key for key,entry in names.items() if entry=='CRSAPI_RenamedBaseDocument')
                catalog_type=compiled_graph.generated_type_aliases(inventory[catalog])['cfg:CatalogRef.CRSAPI_TestCatalog']
                doc_type=compiled_graph.generated_type_aliases(inventory[doc])['cfg:DocumentRef.CRSAPI_RenamedBaseDocument']
                graph={plain:{root:1},checked:{root:1,catalog:0},
                       combined:{root:1,catalog:0,doc:0},added:{root:1,doc:0}}
                result,planned=self.prepare_and_plan(
                    owners,names,resource_cf=resource,incoming={oid:graph[base]},relations={oid:graph[target]})
                self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[oid]))
                self.assertEqual(planned['plan']['capture_ids'],[oid])
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,_,body,_),=iter_native(storage,{oid},partial_externals=True)
                docs=native.Parser(native.inflate(body).decode('utf-8-sig')).documents()
                state=extension_adopted_type.registration(compiled_graph.common_identity(docs,oid,name))
                self.assertEqual(state.checked,target in (checked,combined))
                pattern=extension_adopted_type.base_pattern(docs,oid,kind,self.platform)
                self.assertEqual(metadata_type_references.type_ids(pattern),{catalog_type} if state.checked else set())
                if target in (added,combined):
                    self.assertEqual(metadata_type_references.type_ids(state.addition),{doc_type})
                else:
                    self.assertIsNone(state.addition)
                self.assertEqual(native.render(docs),native.render(raw_body(target)))

        stale=raw_body(added)
        extension_adopted_type.base_pattern(stale,oid,kind,self.platform)[:]=extension_adopted_type.base_pattern(
            raw_body(combined),oid,kind,self.platform)
        invalid=work/'hidden-reference.cfe'
        image=extension_image.read(added)
        extension_image.restore_packed(added,image,added,image,set(),invalid,
            replacements={oid:native.text_bytes(stale)})
        names=case('hidden-reference',combined,invalid)
        with self.assertRaisesRegex(CLIError,'Inactive adopted Type has an unexpected native Pattern'):
            self.prepare_and_plan(owners,names,resource_cf=invalid,incoming={oid:graph[combined]})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def test_creates_extension_constant_with_composite_type(self):
        self.verify_extension_constant_acquires_composite_type(create=True)

    def test_changes_extension_primitive_constant_to_composite_type(self):
        self.verify_extension_constant_acquires_composite_type(create=False)

    def verify_extension_constant_acquires_composite_type(self, *, create):
        import external_data
        from native_object_reader import declaration_type_pattern
        from native_storage_file import FileStorage

        case=self.extension_typed_declarations()
        root,defined,constant=(case[name] for name in ('root','defined','constant'))
        type_id='eeeeeeee-82e4-48b0-8eee-29d52beeeeee'
        definition=case['type_path']
        definition.write_bytes(definition.read_bytes().replace(case['type_id'].encode(),type_id.encode(),1))
        type_set=case['type_ref'].encode()
        primitive=b'<v8:Type>xs:boolean</v8:Type>'
        path=case['constant_path']
        path.write_bytes(path.read_bytes().replace(type_set,primitive,1))
        source=self.folder/'with-primitive-constant.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base=source

        if create:
            constant,path=self.extension_boolean_constant('ExtensionCompositeValue')
        path.write_bytes(path.read_bytes().replace(primitive,primitive+b'\r\n\t\t\t\t'+type_set,1))
        owners={root:'Configuration'} if create else {constant:'Constant'}
        result,planned=self.prepare_and_plan(owners,self.extension_names(),created={constant} if create else (),
                                             relations={constant:{root:1,defined:0}})
        self.assertEqual(result['plan']['native_records'],dict(added=[constant] if create else [],removed=[],
                                                               changed=[root if create else constant]))
        self.assertEqual(planned['plan']['capture_ids'],[root if create else constant])
        payload=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,packed,_),=external_data.iter_native(payload,{constant},partial_externals=True)
        documents=native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
        self.assertEqual(native.render(declaration_type_pattern(documents,constant,'Constant')),
                         f'{{"Pattern",{{"B"}},{{"#",{type_id}}}}}')

    def test_changes_extension_defined_type_shape_without_editing_users(self):
        import external_data
        import metadata_type_references
        import native_object_reader
        from native_storage_file import FileStorage

        case=self.extension_typed_declarations(existing=True,with_catalog=True)
        root,defined,constant,parameter=[case[key] for key in ('root','defined','constant','parameter')]
        catalog,_,catalog_path=case['branches']['Catalog']
        path=case['type_path']
        tag=f'<v8:Type>cfg:CatalogRef.{catalog_path.stem}</v8:Type>'.encode()
        raw=re.sub(rb'<v8:Type>xs:string</v8:Type>\s*<v8:StringQualifiers>.*?</v8:StringQualifiers>',
                   tag,path.read_bytes(),flags=re.S)
        path.write_bytes(raw)
        target_type=re.search(rb'(?s)name="CatalogRef\.[^"]+".*?<xr:TypeId>([^<]+)',catalog_path.read_bytes())[1].decode()
        result,planned=self.prepare_and_plan({defined:'DefinedType'},self.extension_names(),
            incoming={constant:{defined:0},parameter:{defined:0}},relations={defined:{root:1,catalog:0}})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[defined]))
        self.assertEqual(planned['plan']['capture_ids'],[defined])
        storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,packed,_),=external_data.iter_native(storage,{defined},stream_filter=lambda *_:False)
        docs=native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
        pattern=native_object_reader.declaration_type_pattern(docs,defined,'DefinedType')
        self.assertEqual(metadata_type_references.type_ids(pattern),{target_type})
        self.assertEqual([native.val(atom) for atom in docs[0][1][1:3]],[case['type_id'],case['value_id']])

    def retype_extension_defined_type_users(self):
        case=self.extension_typed_declarations(existing=True)
        names=self.extension_names()
        for path in (case['constant_path'],case['parameter_path']):
            path.write_bytes(path.read_bytes().replace(case['type_ref'].encode(),b'<v8:Type>xs:boolean</v8:Type>',1))
        self.remove_extension_root_declaration('DefinedType',case['type_path'])
        return case,names

    def test_retargets_extension_declared_types_with_unchanged_xml(self):
        self.verify_extension_declared_types_with_unchanged_xml()

    def test_retargets_extension_type_set_across_a_primitive(self):
        self.verify_extension_declared_types_with_unchanged_xml(mixed=True)

    def extension_composite_constant(self, *, alternate=False):
        from native_collections import splice
        from native_object_reader import declaration_type_pattern

        case=self.extension_typed_declarations()
        constant,parameter=case['constant'],case['parameter']
        type_id='01010101-a63a-4b80-8101-7c84db010101'
        path=case['type_path']
        path.write_bytes(path.read_bytes().replace(case['type_id'].encode(),type_id.encode(),1))
        if alternate:
            name='ExtensionOtherCodeType'
            other,value=(str(uuid.uuid4()) for _ in range(2))
            reference='22222222-7214-45df-8222-1c878a222222'
            raw=path.read_bytes().replace(path.stem.encode(),name.encode())
            for previous,updated in ((case['defined'],other),(type_id,reference),(case['value_id'],value)):
                raw=raw.replace(previous.encode(),updated.encode(),1)
            path.with_name(name+'.xml').write_bytes(raw)
            self.register_extension_child(self.working/'Configuration.xml','DefinedType',name)
            case.update(other=other,other_ref=reference,other_alias='cfg:DefinedType.'+name)
        type_set=case['type_ref'].encode()
        boolean=b'<v8:Type>xs:boolean</v8:Type>'
        path=case['parameter_path']
        path.write_bytes(path.read_bytes().replace(type_set,type_set+b'\r\n\t\t\t\t'+boolean,1))
        seed=self.folder/'with-composite-parameter.cfe'
        authored=self.working
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            compiler.bootstrap_extension(authored,seed,self.platform)
            image=extension_image.read(seed)
            with extension_image.open_records(seed,image) as records:
                original=records[constant]
                text=original.decode('utf-8-sig')
                pattern=declaration_type_pattern(native.Parser(text).documents(),constant,'Constant')
                donor=declaration_type_pattern(native.Parser(records[parameter].decode('utf-8-sig')).documents(),
                                               parameter,'SessionParameter')
                self.assertEqual(native.render(donor),f'{{"Pattern",{{"#",{type_id}}},{{"B"}}}}')
                updated=splice(original,text,[(pattern.start,pattern.end,native.render(donor))])
            source=self.folder/'with-composite-constant.cfe'
            extension_image.restore_packed(seed,image,seed,image,set(),source,replacements={constant:updated})
        return case,source,updated,type_id

    def test_reads_cfe_composite_constant_in_native_type_order(self):
        import configuration_export

        case,source,updated,type_id=self.extension_composite_constant()
        constant=case['constant']
        authored=self.working
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(source))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            source_image=extension_image.read(source)
            with self.assertRaises(ibcmd_backend.CompilationRejected) as refused:
                compiler.export_extension(source,self.folder/'stock-export',self.platform)
            self.assertIn('opaque_export_refused',refused.exception.codes)
            files,report=extension_preparation.reverse_export(compiler,source,self.platform,self.folder/'recovered')
            bad=self.folder/'unknown-type.cfe'
            unregistered=updated.replace(type_id.encode(),b'11111111-2222-4333-8444-555555555555',1)
            extension_image.restore_packed(source,source_image,source,source_image,set(),bad,
                                           replacements={constant:unregistered})
            with self.assertRaises(ibcmd_backend.CompilationRejected) as refused:
                extension_preparation.reverse_export(compiler,bad,self.platform,self.folder/'unverified-export')
            self.assertIn('opaque_export_refused',refused.exception.codes)
        relative='Constants/'+case['constant_path'].name
        type_set=case['type_ref'].encode()
        boolean=b'<v8:Type>xs:boolean</v8:Type>'
        expected=case['constant_path'].read_bytes().replace(type_set,type_set+b'\r\n\t\t\t\t'+boolean,1)
        authored_files=configuration_export.index_files(authored,exclude={'ConfigDumpInfo.xml'})
        expected_files=authored_files.select(name for name in authored_files if not name.startswith('.ibcmd/'))
        expected_files[relative]=expected
        extension_preparation.verify_export(files,expected_files)
        row=next(row for row in report['export']['storage']['entries'] if row['logical_key']==constant)
        self.assertEqual(row['outputs'],[relative])
        self.assertEqual(row['disposition'],'supported')
        self.assertEqual(extension_image.read(source),source_image)

    def test_prepares_extension_composite_constant_with_an_edited_comment(self):
        self.verify_extension_composite_constant_packet(edit_constant=True)

    def test_prepares_module_and_preserves_extension_composite_constant(self):
        self.verify_extension_composite_constant_packet(edit_constant=False)

    def test_changes_extension_composite_constant_alternatives(self):
        self.verify_extension_composite_constant_packet(edit_constant=True,edit_type=True)

    def test_adds_second_primitive_to_extension_composite_constant(self):
        self.verify_extension_composite_constant_packet(edit_constant=True,add_primitive=True)

    def test_replaces_extension_defined_type_alternative_with_a_primitive(self):
        self.verify_extension_composite_constant_packet(edit_constant=True,add_primitive=True,remove_type_set=True)

    def verify_extension_composite_constant_packet(self, *, edit_constant, edit_type=False, add_primitive=False,
                                                   remove_type_set=False):
        import external_data
        from native_object_reader import declaration_type_pattern
        from native_storage_file import FileStorage

        case,source,body,type_id=self.extension_composite_constant(alternate=edit_type)
        constant,root,defined=(case[name] for name in ('constant','root','defined'))
        self.base=source
        self.working=self.folder/'composite-edit'
        source_image=extension_image.read(source)
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(source))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,source,self.platform,self.working)
        module_key,module_path=next(iter(self.module.items()))
        module=module_key.partition('.')[0]
        file=self.working/'Constants'/case['constant_path'].name
        if edit_constant:
            text,count=re.subn(rb'<Comment\s*/>|<Comment>[^<]*</Comment>',
                               b'<Comment>CRS verified composite constant</Comment>',file.read_bytes(),count=1)
            self.assertEqual(count,1)
            if edit_type or add_primitive:
                qualifier=(b'<v8:StringQualifiers>\r\n\t\t\t\t\t<v8:Length>9</v8:Length>\r\n\t\t\t\t\t'
                           b'<v8:AllowedLength>Fixed</v8:AllowedLength>\r\n\t\t\t\t</v8:StringQualifiers>')
                boolean=b'<v8:Type>xs:boolean</v8:Type>'
                string=b'<v8:Type>xs:string</v8:Type>\r\n\t\t\t\t'+qualifier
                if edit_type:
                    text=text.replace(b'cfg:DefinedType.ExtensionCodeType',case['other_alias'].encode(),1)
                else:
                    string=boolean+b'\r\n\t\t\t\t'+string
                text=text.replace(boolean,string,1)
                if remove_type_set:
                    self.assertIn(case['type_ref'].encode(),text)
                    text=text.replace(case['type_ref'].encode(),b'',1)
            file.write_bytes(text)
        else:
            path=self.working/module_path
            path.write_bytes(path.read_bytes()+b'\r\n// CRS independent edit\r\n')
        owners={constant:'Constant'} if edit_constant else {module:'CommonModule'}
        relations={constant:{root:1,case['other'] if edit_type else defined:0}} if edit_type or add_primitive else {}
        if remove_type_set:
            relations={constant:{root:1}}
        result,planned=self.prepare_and_plan(owners,self.extension_names(),incoming={constant:{root:1,defined:0}},
                                             relations=relations)
        changed,capture=(constant,constant) if edit_constant else (module_key,module)
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[changed]))
        self.assertEqual(planned['plan']['capture_ids'],[capture])
        candidate=self.output
        extension_preparation.prepare(self.request())
        if edit_constant:
            self.assertEqual(file.read_bytes(),text)
        after=extension_image.read(candidate)
        self.assertEqual(extension_image.delta(source_image,after),dict(added=[],removed=[],changed=[changed]))
        with extension_image.open_records(candidate,after) as records:
            if edit_constant:
                storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,_,packed,_),=external_data.iter_native(storage,{constant},partial_externals=True)
                committed=native.inflate(packed)
                self.assertEqual(committed,records[constant])
                self.assertIn(b'CRS verified composite constant',committed)
                def pattern(raw):
                    return native.render(declaration_type_pattern(native.Parser(raw.decode('utf-8-sig')).documents(),
                                                                  constant,'Constant'))
                expected=pattern(body)
                if edit_type:
                    expected=f'{{"Pattern",{{"#",{case["other_ref"]}}},{{"S",9,0}}}}'
                    self.assertNotIn(type_id.encode(),committed)
                if add_primitive:
                    reference='' if remove_type_set else f'{{"#",{type_id}}},'
                    expected=f'{{"Pattern",{reference}{{"B"}},{{"S",9,0}}}}'
                self.assertEqual(pattern(records[constant]),expected)
            else:
                self.assertEqual(after.records[constant],source_image.records[constant])
        self.assertEqual(extension_image.read(source),source_image)

    def test_refuses_unverified_extension_composite_type_change(self):
        case,self.base,_,_=self.extension_composite_constant()
        self.working=self.folder/'composite-type-edit'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
        file=self.working/'Constants'/case['constant_path'].name
        raw=file.read_bytes()
        self.assertIn(b'cfg:DefinedType.ExtensionCodeType',raw)
        file.write_bytes(raw.replace(b'cfg:DefinedType.ExtensionCodeType',b'cfg:DefinedType.UnregisteredType',1))
        with self.assertRaisesRegex(ValueError,'only single-type Constant values|UnregisteredType'):
            extension_preparation.prepare(self.request())
        self.assertFalse(self.output.exists())

    def test_replaces_type_provider_of_unchanged_composite_constant(self):
        import external_data
        from native_object_reader import declaration_type_pattern
        from native_storage_file import FileStorage

        case,self.base,_,old_type=self.extension_composite_constant()
        root,old,constant,parameter=(case[key] for key in ('root','defined','constant','parameter'))
        self.working=self.folder/'composite-provider-replacement'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
        names=self.extension_names()
        source_image=extension_image.read(self.base)
        paths={oid:folder+'/'+case[role].name for oid,folder,role in (
            (constant,'Constants','constant_path'),(parameter,'SessionParameters','parameter_path'))}
        originals={name:(self.working/name).read_bytes() for name in paths.values()}
        type_path=self.working/'DefinedTypes'/case['type_path'].name
        _,new=self.replace_extension_declaration_identity(type_path)
        new_type='eeeeeeee-82e4-48b0-8eee-29d52beeeeee'
        type_path.write_bytes(type_path.read_bytes().replace(old_type.encode(),new_type.encode(),1)
                              .replace(case['value_id'].encode(),str(uuid.uuid4()).encode(),1))
        names[new]=names[old]
        kinds={constant:'Constant',parameter:'SessionParameter'}
        result,planned=self.prepare_and_plan({root:'Configuration',old:'DefinedType',**kinds},names,created={new},removed={old},
            incoming={owner:{root:1,old:0} for owner in kinds},
            relations={new:{root:1},**{owner:{root:1,new:0} for owner in kinds}})
        self.assertCountEqual(result['plan']['native_records']['changed'],[root,constant,parameter])
        self.assertCountEqual(result['plan']['projected_type_order_files'],paths.values())
        self.assertCountEqual(planned['plan']['capture_ids'],[root,old,constant,parameter])
        self.assertEqual({name:(self.working/name).read_bytes() for name in paths.values()},originals)
        storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        for owner,_,packed,_ in external_data.iter_native(storage,set(kinds),partial_externals=True):
            documents=native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
            self.assertEqual(native.render(declaration_type_pattern(documents,owner,kinds[owner])),
                             f'{{"Pattern",{{"B"}},{{"#",{new_type}}}}}')
        self.assertEqual(extension_image.read(self.base),source_image)

    def test_removes_extension_composite_constant(self):
        case,self.base,_,_=self.extension_composite_constant()
        root,constant,defined=(case[key] for key in ('root','constant','defined'))
        self.working=self.folder/'composite-removal'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
        names=self.extension_names()
        self.remove_extension_root_declaration('Constant',self.working/'Constants'/case['constant_path'].name)
        result,planned=self.prepare_and_plan({root:'Configuration',constant:'Constant'},names,removed={constant},
                                             incoming={constant:{root:1,defined:0}})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[constant],changed=[root]))
        self.assertCountEqual(planned['plan']['capture_ids'],[root,constant])

    def test_changes_extension_composite_constant_to_primitive_type(self):
        import external_data
        from native_object_reader import declaration_type_pattern
        from native_storage_file import FileStorage

        case,self.base,_,_=self.extension_composite_constant()
        root,constant,defined=(case[key] for key in ('root','constant','defined'))
        self.working=self.folder/'composite-to-primitive'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
        path=self.working/'Constants'/case['constant_path'].name
        body,count=re.subn(rb'\t{4}<v8:TypeSet\b[^>]*>[^<]+</v8:TypeSet>\r\n',b'',path.read_bytes(),count=1)
        self.assertEqual(count,1)
        path.write_bytes(body)
        result,planned=self.prepare_and_plan({constant:'Constant'},self.extension_names(),
            incoming={constant:{root:1,defined:0}},relations={constant:{root:1}})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[constant]))
        self.assertEqual(planned['plan']['capture_ids'],[constant])
        storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,packed,_),=external_data.iter_native(storage,{constant},partial_externals=True)
        documents=native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
        self.assertEqual(native.render(declaration_type_pattern(documents,constant,'Constant')),'{"Pattern",{"B"}}')

    def verify_extension_declared_types_with_unchanged_xml(self,*,mixed=False):
        import external_data
        import metadata_type_references
        import native_object_reader
        from native_storage_file import FileStorage

        case=self.extension_typed_declarations()
        root,old,constant,parameter=[case[key] for key in ('root','defined','constant','parameter')]
        declarations={constant:case['constant_path'],parameter:case['parameter_path']}
        target=case['type_path']
        old_type=case['type_id']
        if mixed:
            old_type='eeeeeeee-82e4-48b0-8eee-29d52beeeeee'
            target.write_bytes(target.read_bytes().replace(case['type_id'].encode(),old_type.encode(),1))
            type_set=case['type_ref'].encode()
            path=declarations[parameter]
            path.write_bytes(path.read_bytes().replace(type_set,b'<v8:Type>xs:boolean</v8:Type>\r\n\t\t\t\t'+type_set,1))
        module=case['constant_path'].with_suffix('')/'Ext/ValueManagerModule.bsl'
        module.parent.mkdir(parents=True)
        shutil.copyfile(self.working/next(iter(self.module.values())),module)
        source=self.folder/'with-extension-type-users.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base=source
        names=self.extension_names()
        original={oid:path.read_bytes() for oid,path in declarations.items()}
        _,new=self.replace_extension_declaration_identity(case['type_path'])
        new_type,new_value=(str(uuid.uuid4()) for _ in range(2))
        if mixed:
            new_type='01010101-a63a-4b80-8101-7c84db010101'
            with extension_image.open_records(source,extension_image.read(source)) as records:
                docs=native.Parser(records[parameter].decode('utf-8-sig')).documents()
                pattern=native_object_reader.declaration_type_pattern(docs,parameter,'SessionParameter')
                self.assertEqual(native.render(pattern),'{{"Pattern",{{"B"}},{{"#",{}}}}}'.format(old_type))
        target.write_bytes(target.read_bytes().replace(old_type.encode(),new_type.encode())
                           .replace(case['value_id'].encode(),new_value.encode()))
        names[new]=names[old]
        kinds={constant:'Constant',parameter:'SessionParameter'}
        result,planned=self.prepare_and_plan(
            {root:'Configuration',old:'DefinedType',**kinds},names,created={new},removed={old},
            incoming={oid:{root:1,old:0} for oid in kinds},
            relations={new:{root:1},**{oid:{root:1,new:0} for oid in kinds}})
        self.assertEqual(result['plan']['retargeted_body_fields'],{oid:['Type'] for oid in kinds})
        if mixed:
            self.assertEqual(result['plan']['projected_type_order_files'],['SessionParameters/'+declarations[parameter].name])
        else:
            self.assertNotIn('projected_type_order_files',result['plan'])
        self.assertCountEqual(result['plan']['native_records']['changed'],[root,constant,parameter])
        self.assertTrue(kinds.keys()<=set(planned['plan']['capture_ids']))
        self.assertEqual({oid:path.read_bytes() for oid,path in declarations.items()},original)
        storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        for oid,_,body,streams in external_data.iter_native(storage,set(kinds),partial_externals=True):
            docs=native.Parser(native.inflate(body).decode('utf-8-sig')).documents()
            pattern=native_object_reader.declaration_type_pattern(docs,oid,kinds[oid])
            self.assertEqual(metadata_type_references.type_ids(pattern),{new_type})
            if mixed and oid==parameter:
                self.assertEqual(native.render(pattern),'{{"Pattern",{{"#",{}}},{{"B"}}}}'.format(new_type))
            self.assertFalse(streams)

    def test_removes_extension_defined_type_after_retyping_users(self):
        case,names=self.retype_extension_defined_type_users()
        root,defined,constant,parameter=[case[key] for key in ('root','defined','constant','parameter')]
        owners={root:'Configuration',defined:'DefinedType',constant:'Constant',parameter:'SessionParameter'}
        result,planned=self.prepare_and_plan(owners,names,removed=[defined],
            incoming={constant:{defined:0},parameter:{defined:0}},relations={constant:{root:1},parameter:{root:1}})
        self.assertEqual(result['plan']['removed_ids'],[defined])
        self.assertCountEqual(result['plan']['native_records']['changed'],[root,constant,parameter])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_extension_defined_type_removal_rejects_retained_reference(self):
        from agent_cli import CLIError

        case,names=self.retype_extension_defined_type_users()
        root,defined,constant,parameter=[case[key] for key in ('root','defined','constant','parameter')]
        form=next(iter(self.form)).partition('.')[0]
        owners={root:'Configuration',defined:'DefinedType',constant:'Constant',parameter:'SessionParameter'}
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan(owners,names,removed=[defined],
                incoming={constant:{defined:0},parameter:{defined:0},form:{defined:0}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def add_extension_enum(self):
        name='ExtensionState'
        enum,path=self.extension_root_declaration('Enum',name,[
            ('UseStandardCommands','false'),('Characteristics',''),('QuickChoice','true'),('ChoiceMode','BothWays'),
            ('DefaultListForm',''),('DefaultChoiceForm',''),('AuxiliaryListForm',''),('AuxiliaryChoiceForm',''),
            ('ListPresentation',''),('ExtendedListPresentation',''),('Explanation',''),('ChoiceHistoryOnInput','Auto')])
        generated=''.join(f'\t\t\t<xr:GeneratedType name="Enum{category}.{name}" category="{category}">\r\n'
                          f'\t\t\t\t<xr:TypeId>{uuid.uuid4()}</xr:TypeId>\r\n'
                          f'\t\t\t\t<xr:ValueId>{uuid.uuid4()}</xr:ValueId>\r\n\t\t\t</xr:GeneratedType>\r\n'
                          for category in ('Ref','Manager','List'))
        ids=[str(uuid.uuid4()) for _ in range(2)]
        values=[(f'\t\t\t<EnumValue uuid="{key}">\r\n\t\t\t\t<Properties>\r\n'
                 f'\t\t\t\t\t<Name>{label}</Name>\r\n\t\t\t\t\t<Synonym/>\r\n\t\t\t\t\t<Comment/>\r\n'
                 '\t\t\t\t\t<Color>auto</Color>\r\n\t\t\t\t</Properties>\r\n\t\t\t</EnumValue>\r\n').encode()
                for key,label in zip(ids,('Opened','Closed'))]
        raw=path.read_bytes().replace(b'\t\t<Properties>',f'\t\t<InternalInfo>\r\n{generated}\t\t</InternalInfo>\r\n\t\t<Properties>'.encode(),1)
        path.write_bytes(raw.replace(b'\t</Enum>',b'\t\t<ChildObjects>\r\n'+b''.join(values)+b'\t\t</ChildObjects>\r\n\t</Enum>',1))
        return enum,path,ids,values

    def extension_enum_fixture(self, *, existing=False):
        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        enum,path,ids,values=self.add_extension_enum()
        constant,constant_path=self.extension_boolean_constant('ExtensionStateValue')
        type_ref=f'cfg:EnumRef.{path.stem}'.encode()
        constant_path.write_bytes(constant_path.read_bytes().replace(b'xs:boolean',type_ref,1))
        if existing:
            source=self.folder/'with-extension-enum.cfe'
            extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
            self.base=source
        return root,enum,path,ids,values,constant,constant_path,type_ref

    def extension_inline_data_fixture(self, *, table=False, existing=False):
        import zlib

        root,branches=self.add_catalog_and_document(form_kinds=())
        enum,values=None,[]
        folder=Path(__file__).with_name('fixtures')
        fixture=json.loads((folder/('native_tabular_standard.json' if table else 'compiled_attribute_types.json')).read_bytes())
        data=json.loads(zlib.decompress(base64.b64decode(fixture['zlib'])))
        if not table:
            enum,_,values,_=self.add_extension_enum()
        if not existing:
            target=self.folder/'with-inline-owners.cfe'
            extension_preparation.prepare(dict(self.request(),output_cfe=str(target)))
            self.base=target
        before,features={},{}
        for kind,(owner,_,path) in branches.items():
            if table:
                sample=next(row['xml'] for row in data['cases'] if row['kind']==kind and row['phase']=='default')
                name=re.search(r'<Name>([^<]+)',sample)[1]
                child=re.search(r'<TabularSection uuid="[^"]+">.*?</TabularSection>',sample,re.S)[0].replace(name,path.stem)
            else:
                sample=data['stages']['before']['owner_xml']
                child=re.search(r'<Attribute uuid="[^"]+">.*?</Attribute>',sample,re.S)[0]
                child=child.replace('CRSAPI_TestAttribute','ExtensionStateAttribute')
                child=re.sub(r'<Type>.*?</Type>','<Type>\n\t\t\t\t\t\t<v8:Type>cfg:EnumRef.ExtensionState</v8:Type>\n\t\t\t\t\t</Type>',child,flags=re.S)
                child=child.replace('<FillValue xsi:type="xs:string"/>',
                                    '<FillValue xsi:type="xr:DesignTimeRef">Enum.ExtensionState.EnumValue.Closed</FillValue>')
                if kind=='Document':
                    child=re.sub(r'\t+<Use>[^<]+</Use>\n','',child)
            ids={identity:str(uuid.uuid4()) for identity in re.findall(r'uuid="([^"]+)"',child)}
            features[owner]=list(ids.values())
            ids.update({value:str(uuid.uuid4()) for value in re.findall(r'<xr:(?:TypeId|ValueId)>([^<]+)',child)})
            for old,new in ids.items():
                child=child.replace(old,new)
            before[owner]=path.read_bytes()
            children=b'<ChildObjects>\r\n\t\t\t'+'\r\n'.join(child.splitlines()).encode()+b'\r\n\t\t</ChildObjects>'
            path.write_bytes(before[owner].replace(b'<ChildObjects/>',children,1))
        if existing:
            target=self.folder/'with-inline-data.cfe'
            extension_preparation.prepare(dict(self.request(),output_cfe=str(target)))
            self.base=target
        return root,enum,values,branches,before,features

    def test_adds_enum_attributes_to_own_extension_catalog_and_document(self):
        import external_data
        import metadata_references
        from native_storage_file import FileStorage

        root,enum,values,branches,_,features=self.extension_inline_data_fixture()
        owners={owner:kind for kind,(owner,_,_) in branches.items()}
        result,planned=self.prepare_and_plan(owners,self.extension_names(),features=features,
                                             relations={owner:{root:1,enum:0} for owner in owners})
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertCountEqual(planned['plan']['capture_ids'],owners)
        index=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        for _,_,body_key,_ in index.select(set(owners)):
            pairs=metadata_references.native_value_pairs(native.Parser(native.inflate(index.payloads[body_key]).decode('utf-8-sig')).documents())
            self.assertEqual({value for _,value in pairs},{values[-1]})

    def test_changes_existing_extension_inline_fill_values(self):
        import external_data
        import metadata_references
        from native_storage_file import FileStorage

        root,enum,values,branches,_,features=self.extension_inline_data_fixture(existing=True)
        owners={owner:kind for kind,(owner,_,_) in branches.items()}
        for _,_,path in branches.values():
            path.write_bytes(path.read_bytes().replace(b'EnumValue.Closed',b'EnumValue.Opened'))
        result,planned=self.prepare_and_plan(owners,self.extension_names(),features=features,
            incoming={owner:{enum:0} for owner in owners},relations={owner:{root:1,enum:0} for owner in owners})
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertCountEqual(planned['plan']['capture_ids'],owners)
        index=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        for _,_,body_key,_ in index.select(set(owners)):
            pairs=metadata_references.native_value_pairs(native.Parser(native.inflate(index.payloads[body_key]).decode('utf-8-sig')).documents())
            self.assertEqual({value for _,value in pairs},{values[0]})

    def test_rebinds_unchanged_inline_fill_values_after_enum_value_replacement(self):
        import external_data
        import metadata_references
        from native_storage_file import FileStorage

        root,enum,values,branches,_,features=self.extension_inline_data_fixture(existing=True)
        owners={owner:kind for kind,(owner,_,_) in branches.items()}
        original={path:path.read_bytes() for _,_,path in branches.values()}
        new_id=str(uuid.uuid4())
        path=self.working/'Enums/ExtensionState.xml'
        path.write_bytes(path.read_bytes().replace(values[-1].encode(),new_id.encode(),1))
        result,planned=self.prepare_and_plan({**owners,enum:'Enum'},self.extension_names(),
            features={**features,enum:[values[0],new_id]},incoming={owner:{enum:0} for owner in owners},
            relations={owner:{root:1,enum:0} for owner in owners})
        self.assertCountEqual(result['plan']['rebound_data_records'],owners)
        self.assertCountEqual(planned['plan']['capture_ids'],[*owners,enum])
        self.assertEqual({path:path.read_bytes() for path in original},original)
        index=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        for _,_,body_key,_ in index.select(set(owners)):
            pairs=metadata_references.native_value_pairs(native.Parser(native.inflate(index.payloads[body_key]).decode('utf-8-sig')).documents())
            self.assertEqual({value for _,value in pairs},{new_id})

    def test_composes_extension_inline_type_and_enum_value_replacements(self):
        self.verify_extension_inline_type_and_enum_value_replacements('ffffffff-a63a-4b80-8fff-7c84dbffffff')

    def test_composes_extension_inline_replacement_that_changes_type_order(self):
        self.verify_extension_inline_type_and_enum_value_replacements('01010101-a63a-4b80-8101-7c84db010101')

    def test_reorders_extension_inline_type_without_another_substitution(self):
        self.verify_extension_inline_type_and_enum_value_replacements('01010101-a63a-4b80-8101-7c84db010101',
                                                                     replace_value=False)

    def test_reorders_extension_inline_type_across_a_qualified_primitive(self):
        self.verify_extension_inline_type_and_enum_value_replacements('01010101-a63a-4b80-8101-7c84db010101',
                                                                     replace_value=False,mixed=True)

    def verify_extension_inline_type_and_enum_value_replacements(self,new_type,*,replace_value=True,mixed=False):
        import external_data
        import metadata_references
        import metadata_type_references
        from native_storage_file import FileStorage

        root,enum,values,branches,_,features=self.extension_inline_data_fixture(existing=True)
        catalog,_,catalog_path=branches['Catalog']
        old,_,document_path=branches['Document']
        self.working=self.folder/'canonical-inline-source'
        seed=self.folder/'with-composed-inline-types.cfe'
        with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base)))) as compiler:
            extension_preparation.reverse_export(compiler,self.base,self.platform,self.working)
            document=self.working/'Documents'/document_path.name
            enum_path=self.working/'Enums/ExtensionState.xml'
            stable_enum_type='22222222-7214-45df-8222-1c878a222222'
            stable_document_type='eeeeeeee-82e4-48b0-8eee-29d52beeeeee'
            for path,type_id in ((enum_path,stable_enum_type),(document,stable_document_type)):
                previous=ET.parse(path).findtext('.//{*}GeneratedType[@category="Ref"]/{*}TypeId')
                self.assertIsNotNone(previous)
                path.write_bytes(path.read_bytes().replace(previous.encode(),type_id.encode(),1))
            declaration=self.working/'Catalogs'/catalog_path.name
            enum_type=b'<v8:Type>cfg:EnumRef.ExtensionState</v8:Type>'
            document_type=f'<v8:Type>cfg:DocumentRef.{document_path.stem}</v8:Type>'.encode()
            raw=declaration.read_bytes()
            self.assertIn(enum_type,raw)
            nl=b'\r\n\t\t\t\t\t\t'
            alternatives=[enum_type,document_type]
            if mixed:
                alternatives[1:1]=[b'<v8:Type>xs:string</v8:Type>']
                alternatives.extend([b'<v8:StringQualifiers>',b'\t<v8:Length>9</v8:Length>',
                                     b'\t<v8:AllowedLength>Fixed</v8:AllowedLength>',b'</v8:StringQualifiers>'])
            declaration.write_bytes(raw.replace(enum_type,nl.join(alternatives),1))
            compiler.bootstrap_extension(self.working,seed,self.platform)
        self.base=seed
        with extension_image.open_records(seed,extension_image.read(seed)) as records:
            original_body=records[catalog]

        names=self.extension_names()
        _,new=self.renew_extension_owner_identity(document)
        names[new]=names[old]
        generated=ET.parse(document).findtext('.//{*}GeneratedType[@category="Ref"]/{*}TypeId')
        document.write_bytes(document.read_bytes().replace(generated.encode(),new_type.encode(),1))
        new_value=str(uuid.uuid4()) if replace_value else values[-1]
        if replace_value:
            enum_path.write_bytes(enum_path.read_bytes().replace(values[-1].encode(),new_value.encode(),1))
        before=declaration.read_bytes()
        owners={root:'Configuration',old:'Document',catalog:'Catalog'}
        if replace_value:
            owners[enum]='Enum'
        result,_=self.prepare_and_plan(
            owners,names,created={new},removed={old},
            incoming={old:{root:1,enum:0},catalog:{root:1,enum:0,old:0}},
            relations={new:{root:1,enum:0},catalog:{root:1,enum:0,new:0}},
            features={catalog:features[catalog],enum:[values[0],new_value]})
        if replace_value:
            self.assertIn(catalog,result['plan']['rebound_data_records'])
            self.assertIn(new,result['plan']['recompiled_reference_bodies'])
        else:
            self.assertEqual(result['plan']['retargeted_body_fields'],{catalog:['Type']})
        self.assertEqual(declaration.read_bytes(),before)
        storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        bodies={oid:native.inflate(body) for oid,_,body,_ in external_data.iter_native(storage,{catalog,new},
                                                                                     partial_externals=True)}
        self.assertEqual(original_body.count(stable_document_type.encode()),1)
        self.assertEqual(original_body.count(values[-1].encode()),1)
        expected=original_body.replace(stable_document_type.encode(),new_type.encode()).replace(
            values[-1].encode(),new_value.encode())
        if new_type<stable_enum_type:
            old_arms=[b'{"#",'+stable_enum_type.encode()+b'}']
            if mixed:
                old_arms.append(b'{"S",9,0}')
            old_arms.append(b'{"#",'+new_type.encode()+b'}')
            pattern=rb'(,\s*)'.join(map(re.escape,old_arms))
            match,=re.finditer(pattern,expected)
            reordered=[old_arms[-1],*old_arms[:-1]]
            replacement=b''.join(arm+separator for arm,separator in zip(reordered,(*match.groups(),b'')))
            expected=expected[:match.start()]+replacement+expected[match.end():]
            self.assertEqual(result['plan']['projected_type_order_files'],['Catalogs/'+catalog_path.name])
        self.assertEqual(bodies[catalog],expected)
        data=native.Parser(bodies[catalog].decode('utf-8-sig')).documents()
        self.assertEqual(metadata_type_references.type_ids(data),{stable_enum_type,new_type})
        for oid in (catalog,new):
            data=native.Parser(bodies[oid].decode('utf-8-sig')).documents()
            self.assertEqual(set(metadata_references.native_value_pairs(data)),{(stable_enum_type,new_value)})

    def test_adds_extension_tabular_sections_with_nested_features(self):
        root,_,_,branches,_,features=self.extension_inline_data_fixture(table=True)
        owners={owner:kind for kind,(owner,_,_) in branches.items()}
        result,_=self.prepare_and_plan(owners,self.extension_names(),features=features,
                                       relations={owner:{root:1} for owner in owners})
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)

    def test_prepares_own_inline_data_of_adopted_catalog_and_document(self):
        from agent_cli import CLIError
        import configuration_export
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage
        from native_object_reader import extension_registration_target

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        seed=fixtures/'cfe_adopted_catalog_and_renamed_document_851.cfe'
        donor=fixtures/'cfe_adopted_catalog_document_data_851.cfe'
        self.base=seed
        self.working=work/'adopted-data-xml'
        options=dict(backend='ibcmd',executable=EXE,base_cf=str(seed.resolve()))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,donor,self.platform,self.working)
        q=configuration_export.Q
        paths={
            'Catalogs/CRSAPI_TestCatalog.xml':('Catalog','b4b86818-cac6-4297-91ac-892430772b59'),
            'Documents/CRSAPI_RenamedBaseDocument.xml':('Document','bd2e066c-477a-4961-aa2d-7041016a3bd0'),
        }
        sources={}
        features={}
        for path,(kind,base) in paths.items():
            node=ET.parse(self.working/path).getroot()[0]
            oid=node.get('uuid')
            sources[oid]=kind,Path(path).stem,base
            children=node.find(q+'ChildObjects')
            self.assertEqual([child.tag for child in children],[q+'Attribute',q+'TabularSection'])
            features[oid]=[child.get('uuid') for child in children.iter() if 'uuid' in child.attrib]
            self.assertGreater(len(features[oid]),2)
        owners={oid:kind for oid,(kind,_,_) in sources.items()}
        root=extension_image.read(seed).manifest.root_id
        relations={oid:{root:1} for oid in owners}
        names=self.extension_names()
        for route,resource in (('compile',None),('native',donor)):
            with self.subTest(route=route):
                self.folder=work/route
                self.folder.mkdir()
                result,planned=self.prepare_and_plan(owners,names,features=features,relations=relations,
                                                     resource_cf=resource)
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=sorted(owners),removed=[]))
                self.assertCountEqual(planned['plan']['capture_ids'],owners)
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                for oid,_,body,streams in iter_native(storage,set(owners),partial_externals=True):
                    self.assertEqual(streams,{})
                    docs=native.Parser(native.inflate(body).decode('utf-8-sig')).documents()
                    common=compiled_graph.common_identity(docs,oid,sources[oid][1])
                    self.assertEqual(extension_registration_target(common),sources[oid][2])

        self.base=fixtures/'cfe_adopted_document_base_851.cfe'
        self.folder=work/'create-adoptions'
        self.folder.mkdir()
        result,planned=self.prepare_and_plan({root:'Configuration'},names,created=owners,relations=relations)
        self.assertEqual(result['plan']['native_records'],dict(added=sorted(owners),changed=[root],removed=[]))
        self.assertEqual(planned['plan']['capture_ids'],[root])
        storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        for oid,docs,body,_ in iter_native(storage,set(owners),partial_externals=True):
            self.assertEqual([native.val(value) for value in docs[0][13][1:]],features[oid])
            documents=native.Parser(native.inflate(body).decode('utf-8-sig')).documents()
            common=compiled_graph.common_identity(documents,oid,sources[oid][1])
            self.assertEqual(extension_registration_target(common),sources[oid][2])

        self.base=donor
        self.working=work/'without-data'
        subprocess.run([EXE,'cf','export',str(seed),str(self.working),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)
        self.folder=work/'remove'
        self.folder.mkdir()
        result,planned=self.prepare_and_plan(owners,names,features={oid:[] for oid in owners},relations=relations)
        self.assertEqual(result['plan']['native_records'],dict(added=[],changed=sorted(owners),removed=[]))
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

        self.folder=work/'retained-reference'
        self.folder.mkdir()
        form=next(iter(self.form)).partition('.')[0]
        retired=next(iter(features.values()))[0]
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan(owners,names,incoming={form:{retired:1}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def test_removes_extension_attribute_and_its_enum_dependency(self):
        root,enum,_,branches,before,_=self.extension_inline_data_fixture(existing=True)
        oid,_,path=branches['Catalog']
        path.write_bytes(before[oid])
        result,planned=self.prepare_and_plan({oid:'Catalog'},self.extension_names(),features={oid:[]},
                                             incoming={oid:{enum:0}},relations={oid:{root:1}})
        self.assertEqual(result['plan']['native_records']['changed'],[oid])
        self.assertEqual(planned['plan']['capture_ids'],[oid])

    def test_preserves_adopted_inline_rows_when_adding_and_removing_own_entries(self):
        self.verify_retained_adopted_inline_rows('cfe_mixed_adopted_inline')

    def test_prepares_own_data_in_an_adopted_exchange_plan(self):
        import configuration_export
        import native_object_profiles
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        initial=fixtures/'cfe_adopted_exchange_data_retained_851.cfe'
        edited=fixtures/'cfe_adopted_exchange_data_added_851.cfe'
        oid='a5082fb2-f418-582b-a6a5-7a321f8f33f8'
        adopted='aa6c8119-2058-5ab9-89fd-0c2379101493'
        kind='ExchangePlan'
        root=extension_image.read(initial).manifest.root_id
        attribute_slot=native_object_profiles.layout(kind,self.platform)['inline_collections']['Attribute']['slot']

        for edit,source,target in (('add',initial,edited),('remove',edited,initial)):
            for donor in (False,True):
                with self.subTest(edit=edit,native_cfe=donor):
                    self.folder=work/f'{edit}-{donor}'
                    self.folder.mkdir()
                    self.base=source
                    self.working=self.folder/'xml'
                    options=dict(backend='ibcmd',executable=EXE,base_cf=str(source))
                    with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                        extension_preparation.reverse_export(compiler,target,self.platform,self.working)
                    _,_,inventory,_=configuration_export.inventory(self.working)
                    features=list(extension_properties.inline_features(inventory[oid]['node'],('Attribute','TabularSection')))
                    self.assertEqual(len(features),7 if edit=='add' else 1)
                    self.assertEqual(features[0],adopted)
                    result,planned=self.prepare_and_plan(
                        {oid:kind},self.extension_names(),relations={oid:{root:1}},
                        features={oid:features},resource_cf=target if donor else None)
                    self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[oid],removed=[]))
                    self.assertEqual(planned['plan']['capture_ids'],[oid])

                    storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                    (_,_,packed,streams),=iter_native(storage,{oid},partial_externals=True)
                    self.assertEqual(streams,{})
                    body,=native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()
                    with extension_image.open_records(source,extension_image.read(source)) as source_records:
                        original,=native.Parser(source_records[oid].decode('utf-8-sig')).documents()
                    self.assertEqual(native.render(body[attribute_slot][2]),native.render(original[attribute_slot][2]))
                    with extension_image.open_records(target,extension_image.read(target)) as expected_records:
                        expected,=native.Parser(expected_records[oid].decode('utf-8-sig')).documents()
                    self.assertEqual(native.render(body),native.render(expected))

    def test_prepares_own_attributes_in_an_adopted_tabular_section(self):
        self.verify_retained_adopted_inline_rows('cfe_adopted_tabular_fields',
                                                adopted_column='0351749c-21fe-49e1-b78c-3d51aa1c05d2')

    def test_prepares_own_columns_in_an_adopted_exchange_table(self):
        self.verify_retained_adopted_inline_rows(
            'cfe_adopted_exchange_table',path='ExchangePlans/CRSFormOwnerExchangePlan.xml',
            kind='ExchangePlan',source_id='a5082fb2-f418-582b-a6a5-7a321f8f33f8',
            adopted_column='fc750a0c-c9e6-55ae-b42d-ff9a6f900f5a',
            retained={'Attribute':'aa6c8119-2058-5ab9-89fd-0c2379101493',
                      'TabularSection':'9c215da6-2f2e-58f8-a710-9b20129d0352'},
            edit_own=(b'>CRSExtraColumn<',b'>CRSRenamedExtraColumn<'))

    def test_prepares_own_data_of_adopted_report_and_processor(self):
        from agent_cli import CLIError
        import configuration_export
        import native_features
        import native_tabular
        import xml_compare
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        before=fixtures/'cfe_adopted_report_processor_before_851.cfe'
        after=fixtures/'cfe_adopted_report_processor_after_851.cfe'
        owners={'fa033e29-2e42-5d85-9d26-32385f8d7d15':'Report',
                '1128fc94-fb5c-5380-b83b-fa5090c85a45':'DataProcessor'}
        groups=('Attribute','TabularSection')
        root=extension_image.read(before).manifest.root_id
        q=configuration_export.Q

        def verify_borrowed(oid,kind,old,final):
            layout=extension_properties.data_layout(kind,self.platform)
            attribute_slot=layout['inline_collections']['Attribute']['slot']
            self.assertEqual(native.render(old[0][attribute_slot][2]),
                             native.render(final[0][attribute_slot][2]))
            old_table=native_tabular.collection(old[0],kind)[0]
            final_table=native_tabular.collection(final[0],kind)[0]
            self.assertEqual(native.render(old_table[:2]),native.render(final_table[:2]))
            self.assertEqual(native.render(native_tabular.attributes(old_table)[0]),
                             native.render(native_tabular.attributes(final_table)[0]))
            common=[compiled_graph.common_identity(body,oid,'CRSAdopted'+kind) for body in (old,final)]
            self.assertEqual(native.render(common[0]),native.render(common[1]))

        for label,source,target,resource in (
                ('add',before,after,None),('donor',before,after,after),
                ('rename',after,after,None),('remove',after,before,None)):
            with self.subTest(operation=label):
                self.folder=work/label
                self.folder.mkdir()
                self.base=source
                self.working=self.folder/'xml'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(source))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    extension_preparation.reverse_export(compiler,target,self.platform,self.working)
                _,_,inventory,_=configuration_export.inventory(self.working)
                if label=='rename':
                    for oid in owners:
                        path=self.working/inventory[oid]['path']
                        raw=path.read_bytes()
                        self.assertEqual(raw.count(b'>CRSExtraColumn<'),1)
                        path.write_bytes(raw.replace(b'>CRSExtraColumn<',b'>CRSRenamedExtraColumn<',1))
                declared={oid:extension_properties.inline_features(inventory[oid]['node'],groups) for oid in owners}
                features={}
                with extension_image.open_records(source,extension_image.read(source)) as source_records:
                    original={oid:native.Parser(source_records[oid].decode('utf-8-sig')).documents() for oid in owners}
                for oid,kind in owners.items():
                    prior=native_features.features(original[oid][0],extension_properties.data_layout(kind,self.platform))
                    features[oid]=[key for key in prior if key in declared[oid]]
                    features[oid].extend(key for key in declared[oid] if key not in prior)
                    self.assertEqual(len(features[oid]),3 if label=='remove' else 7)
                result,planned=self.prepare_and_plan(
                    owners,self.extension_names(),features=features,relations={oid:{root:1} for oid in owners},
                    resource_cf=resource)
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=sorted(owners),removed=[]))
                self.assertCountEqual(planned['plan']['capture_ids'],owners)
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                with extension_image.open_records(target,extension_image.read(target)) as expected:
                    for oid,_,body,streams in iter_native(storage,set(owners),partial_externals=True):
                        self.assertEqual(streams,{})
                        body=native.inflate(body)
                        final=native.Parser(body.decode('utf-8-sig')).documents()
                        verify_borrowed(oid,owners[oid],original[oid],final)
                        if label=='rename':
                            table=native_tabular.collection(final[0],owners[oid])[0]
                            column=native_tabular.attributes(table)[1]
                            self.assertEqual(native.val(column[0][1][1][1][2]),'CRSRenamedExtraColumn')
                            self.assertEqual(native_features.attribute_id(column),declared[oid][4])
                        else:
                            documents=native.Parser(expected[oid].decode('utf-8-sig')).documents()
                            self.assertEqual(native.render(final),native.render(documents))

        self.folder=work/'delete-adopted'
        self.folder.mkdir()
        self.base=before
        self.working=work/'add/xml'
        path=self.working/'Reports/CRSAdoptedReport.xml'
        raw=path.read_bytes()
        declaration=ET.fromstring(raw)
        borrowed=declaration.find('.//'+q+'Attribute[@uuid="678bbd0d-5276-59d0-a72d-c0720083969d"]')
        start,end=xml_compare.element_spans(raw,declaration,{borrowed})[borrowed]
        path.write_bytes(raw[:start]+raw[end:])
        with self.assertRaisesRegex(CLIError,'Adopted inline declarations must be retained for own data changes'):
            self.prepare_and_plan(owners,self.extension_names())
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def test_prepares_checked_and_extended_types_of_adopted_inline_fields(self):
        from agent_cli import CLIError
        import configuration_export
        import extension_member_types
        import xml_compare
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        before=fixtures/'cfe_adopted_report_processor_before_851.cfe'
        typed=fixtures/'cfe_adopted_report_processor_types_851.cfe'
        added=fixtures/'cfe_adopted_report_processor_after_851.cfe'
        owners={'fa033e29-2e42-5d85-9d26-32385f8d7d15':'Report',
                '1128fc94-fb5c-5380-b83b-fa5090c85a45':'DataProcessor'}
        groups=('Attribute','TabularSection')
        root=extension_image.read(before).manifest.root_id
        q=configuration_export.Q

        for label,source,target,resource in (
                ('apply',before,typed,None),('donor',before,typed,typed),
                ('remove',typed,before,None),('combined',before,typed,None)):
            with self.subTest(operation=label):
                self.folder=work/label
                self.folder.mkdir()
                self.base=source
                self.working=self.folder/'xml'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(source))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    extension_preparation.reverse_export(compiler,target,self.platform,self.working)
                    if label=='combined':
                        extension_preparation.reverse_export(compiler,added,self.platform,self.folder/'own')
                _,_,inventory,_=configuration_export.inventory(self.working)
                features={oid:list(extension_properties.inline_features(inventory[oid]['node'],groups)) for oid in owners}
                if label=='combined':
                    for oid in owners:
                        path=self.working/inventory[oid]['path']
                        extra=(self.folder/'own'/inventory[oid]['path']).read_bytes()
                        donor=ET.fromstring(extra)
                        field=next(field for field in donor.findall('.//'+q+'Attribute')
                                   if field.findtext(q+'Properties/'+q+'Name')=='CRSExtraField')
                        start,end=xml_compare.element_spans(extra,donor,{field})[field]
                        raw=path.read_bytes()
                        destination=ET.fromstring(raw)
                        first=destination[0].find(q+'ChildObjects/'+q+'Attribute')
                        _,position=xml_compare.element_spans(raw,destination,{first})[first]
                        path.write_bytes(raw[:position]+b'\r\n\t\t\t'+extra[start:end]+raw[position:])
                        features[oid].append(field.get('uuid'))

                result,planned=self.prepare_and_plan(
                    owners,self.extension_names(),features=features,relations={oid:{root:1} for oid in owners},
                    resource_cf=resource)
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=sorted(owners),removed=[]))
                self.assertCountEqual(planned['plan']['capture_ids'],owners)
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                with extension_image.open_records(target,extension_image.read(target)) as expected:
                    for oid,_,body,streams in iter_native(storage,set(owners),partial_externals=True):
                        self.assertEqual(streams,{})
                        body=native.inflate(body)
                        final=native.Parser(body.decode('utf-8-sig')).documents()
                        documents=native.Parser(expected[oid].decode('utf-8-sig')).documents()
                        if label!='combined':
                            self.assertEqual(native.render(final),native.render(documents))
                            continue
                        for field in extension_member_types.adopted_fields(inventory[oid]['node']):
                            self.assertEqual(native.render(list(extension_member_types.member(final,owners[oid],self.platform,field))),
                                             native.render(list(extension_member_types.member(documents,owners[oid],self.platform,field))))
                        self.assertIn(b'CRSExtraField',body)

        self.folder=work/'changed-borrowed'
        self.folder.mkdir()
        self.base=before
        self.working=work/'apply/xml'
        path=self.working/'Reports/CRSAdoptedReport.xml'
        raw=path.read_bytes()
        owner=ET.fromstring(raw)
        attribute=owner[0].find(q+'ChildObjects/'+q+'Attribute')
        field=attribute.find(q+'Properties/'+q+'Name')
        start,end=xml_compare.element_spans(raw,owner,{field})[field]
        path.write_bytes(raw[:start]+b'<Name>ChangedBorrowedField</Name>'+raw[end:])
        with self.assertRaises(CLIError):
            self.prepare_and_plan(owners,self.extension_names())
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def test_tracks_references_from_adopted_inline_field_type_additions(self):
        self.verify_adopted_inline_field_type_additions(
            'cfe_adopted_report_processor_reference_types',
            {'fa033e29-2e42-5d85-9d26-32385f8d7d15':'Report',
             '1128fc94-fb5c-5380-b83b-fa5090c85a45':'DataProcessor'})

    def test_prepares_types_of_adopted_catalog_document_exchange_fields(self):
        self.verify_adopted_inline_field_type_additions(
            'cfe_adopted_catalog_document_exchange_reference_types',
            {'7ebac8f3-3faf-51c8-8e03-fefc84c4aadf':'Catalog',
             'a4362ed6-5598-5824-bce0-7e9a75441ed5':'Document',
             '9b5f45d2-8093-5d4f-806c-90a109cdd691':'ExchangePlan'},
            combined=True)

    def test_prepares_types_of_adopted_process_and_task_fields(self):
        self.verify_adopted_inline_field_type_additions(
            'cfe_adopted_process_task_reference_types',
            {'bc61752d-499d-5311-900f-a4bc3054362b':'BusinessProcess',
             '14c81cea-88e9-5355-b016-4d6da63cb104':'Task'})

    def verify_adopted_inline_field_type_additions(self,fixture,owners,*,combined=False):
        import configuration_export
        import native_features
        import native_object_profiles
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        before=fixtures/f'{fixture}_before_851.cfe'
        after=fixtures/f'{fixture}_after_851.cfe'
        root=extension_image.read(before).manifest.root_id
        catalog='62ff66c0-e0ad-5377-a013-cc7842890bed'
        groups=('Attribute','TabularSection')
        routes=[('apply',True,before,after,None),('donor',True,before,after,after),
                ('remove',False,after,before,None)]
        if combined:
            routes.append(('combined',True,before,fixtures/f'{fixture}_combined_851.cfe',None))
        for label,add,source,target,resource in routes:
            with self.subTest(route=label):
                self.folder=work/label
                self.folder.mkdir()
                self.base=source
                self.working=self.folder/'xml'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(source))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    extension_preparation.reverse_export(compiler,target,self.platform,self.working)
                _,_,inventory,_=configuration_export.inventory(self.working)
                features={oid:list(extension_properties.inline_features(inventory[oid]['node'],groups)) for oid in owners}
                if label=='combined':
                    with extension_image.open_records(source,extension_image.read(source)) as records:
                        for oid,kind in owners.items():
                            body,=native.Parser(records[oid].decode('utf-8-sig')).documents()
                            prior=native_features.features(body,extension_properties.data_layout(kind,self.platform))
                            features[oid]=[*prior,*(key for key in features[oid] if key not in prior)]
                relation={root:1,**({catalog:0} if add else {})}
                result,planned=self.prepare_and_plan(
                    owners,self.extension_names(),features=features,
                    incoming=None if add else {oid:{catalog:0} for oid in owners},
                    relations={oid:relation for oid in owners},resource_cf=resource)
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=sorted(owners),removed=[]))
                self.assertCountEqual(planned['plan']['capture_ids'],owners)
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                with extension_image.open_records(target,extension_image.read(target)) as expected:
                    for oid,metadata,body,streams in iter_native(storage,set(owners),partial_externals=True):
                        self.assertEqual(streams,{})
                        self.assertEqual(native.metadata_relations(metadata[0][14]),relation)
                        final=native.Parser(native.inflate(body).decode('utf-8-sig')).documents()
                        documents=native.Parser(expected[oid].decode('utf-8-sig')).documents()
                        if label=='combined' and owners[oid]=='ExchangePlan':
                            # Designer and ibcmd-rs export these two defaults as nil FillValue.
                            slot=native_object_profiles.layout('ExchangePlan',self.platform)['inline_collections']['Attribute']['slot']
                            value_id='649e5933-7b48-5d6b-a00d-c424c3ae5ecc'
                            values=[]
                            for image in (documents,final):
                                row,=(entry for entry in image[0][slot][2:] if native_features.attribute_id(entry)==value_id)
                                values.append(row[0][1])
                            self.assertEqual(native.render(values[0][19]),'{"S",""}')
                            self.assertIn(native.render(values[1][19]),('{"U"}','{"S",""}'))
                            values[0][19]=values[1][19]
                        self.assertEqual(native.render(final),native.render(documents))

    def test_prepares_own_values_of_an_adopted_enum(self):
        self.verify_retained_adopted_inline_rows(
            'cfe_adopted_enum_values',path='Enums/CRSAdoptedState.xml',
            kind='Enum',source_id='66eef673-c945-5d82-aa3c-742a99e5ea69',
            retained={'EnumValue':'eb703294-a697-59e6-923a-739f64a525e0'},
            edit_own=(b'>CRSExtraValue<',b'>CRSRenamedExtraValue<'))

    def test_prepares_own_channels_of_an_adopted_integration_service(self):
        self.verify_retained_adopted_inline_rows(
            'cfe_adopted_integration_channels',path='IntegrationServices/AddressedChannels.xml',
            kind='IntegrationService',source_id='c82474d9-f908-40c3-9c7d-85f9877060a5',
            retained={'IntegrationServiceChannel':'0a969c98-3613-468e-979c-dcec81cf9c44'},
            edit_own=(b'>external.output<',b'>external.updated<'))

    def test_plans_first_adoption_and_removal_of_an_integration_service(self):
        from agent_cli import CLIError
        from external_data import VersionIndex,iter_native
        from native_object_reader import extension_registration_target
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        empty=fixtures/'cfe_adopted_catalog_and_renamed_document_851.cfe'
        own=fixtures/'cfe_first_adopted_integration_service_851.cfe'
        mixed=fixtures/'cfe_adopted_integration_channels_after_851.cfe'
        root=extension_image.read(empty).manifest.root_id
        service='c82474d9-f908-40c3-9c7d-85f9877060a5'
        channel='c8f083e6-825a-43fd-930a-6aab71e61144'
        inherited='0a969c98-3613-468e-979c-dcec81cf9c44'
        source_binding='9ea4ac8a-7110-41f0-b02b-ab0734111117'
        channel_binding='5793f04f-b913-48bb-912a-baca1426c752'
        root_owner={root:'Configuration'}

        def case(label, base, target):
            self.folder=work/label
            self.folder.mkdir()
            self.base=base
            self.working=self.folder/'xml'
            options=dict(backend='ibcmd',executable=EXE,base_cf=str(base))
            with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                extension_preparation.reverse_export(compiler,target,self.platform,self.working)
            return self.extension_names()

        for label,target,resource,features in (('from-xml',own,None,[channel]),('from-cfe',mixed,mixed,[inherited,channel])):
            with self.subTest(route=label):
                names=case(label,empty,target)
                result,planned=self.prepare_and_plan(
                    root_owner,names,created={service:'IntegrationService'},resource_cf=resource,
                    relations={service:{root:1}})
                self.assertEqual(result['plan']['native_records'],dict(added=[service],removed=[],changed=[root]))
                self.assertEqual(planned['plan']['capture_ids'],[root])
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,header,body,_),=iter_native(storage,{service},partial_externals=True)
                self.assertEqual([native.val(value) for value in header[0][13][1:]],features)
                docs=native.Parser(native.inflate(body).decode('utf-8-sig')).documents()
                self.assertEqual(extension_registration_target(compiled_graph.common_identity(docs,service)),source_binding)
                if resource:
                    self.assertEqual(extension_registration_target(compiled_graph.common_identity(docs,inherited)),
                                     channel_binding)

        image=extension_image.read(mixed)
        with extension_image.open_records(mixed,image) as records:
            body=records[service]
        self.assertEqual(body.count(channel_binding.encode()),1)
        collision=work/'overlapping-adoption.cfe'
        extension_image.restore_packed(mixed,image,mixed,image,set(),collision,
            replacements={service:body.replace(channel_binding.encode(),root.encode())})
        names=case('collision',empty,collision)
        with self.assertRaisesRegex(CLIError,'adoption overlaps a local CFE identity'):
            self.prepare_and_plan(root_owner,names,created={service:'IntegrationService'},resource_cf=collision)
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

        removed={service:'IntegrationService'}
        owners=root_owner|removed
        names=case('remove',mixed,empty)|{service:'AddressedChannels'}
        result,planned=self.prepare_and_plan(owners,names,removed=removed)
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[service],changed=[root]))
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

        names=case('retained-reference',mixed,empty)|{service:'AddressedChannels'}
        module=next(iter(self.module)).partition('.')[0]
        self.assertIn(module,names)
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan(owners,names,removed=removed,incoming={module:{channel:1}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def verify_retained_adopted_inline_rows(
            self,fixture,*,adopted_column=None,path='Documents/CRSAPI_RenamedBaseDocument.xml',
            kind='Document',source_id='510a9dc5-dedc-4707-8baa-fa24893395c3',retained=None,edit_own=None):
        from agent_cli import CLIError
        import configuration_export
        import native_features
        import native_tabular
        import xml_compare
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        before=fixtures/f'{fixture}_before_851.cfe'
        after=fixtures/f'{fixture}_after_851.cfe'
        q=configuration_export.Q
        if retained is None:
            retained={
                'Attribute':'69619ab5-e670-4a81-83b8-2aa28ab7a331',
                'TabularSection':'f000c59e-37a2-4c64-b681-47dbcbfe6e9a',
            }
        layout=extension_properties.data_layout(kind,self.platform)
        structured=layout.get('structured_collections',{})
        previous=[*retained.values()]
        if adopted_column:
            previous.append(adopted_column)

        def native_rows(body,features,*,column_order=None):
            docs=native.Parser(body.decode('utf-8-sig')).documents()
            collections=extension_properties.verified_data_collections(docs,retained,tuple(features),layout,source_id,kind)
            kept={group:next(entry for entry in collections[group][2:]
                             if native_features.data_entry_uuid(entry,group,structured.get(group))==key)
                  for group,key in retained.items()}
            if adopted_column:
                table=kept['TabularSection']
                attributes=native_tabular.attribute_row(table)
                if column_order is not None:
                    self.assertEqual([native_features.attribute_id(entry) for entry in attributes[2:]],column_order)
                kept['Column']=next(entry for entry in attributes[2:] if native_features.attribute_id(entry)==adopted_column)
                kept['TabularSection']=[*table[:2],attributes[0]]
            if structured:
                for collection in collections.values():
                    collection[1:]=[native.atom(0)]
                kept['Owner']=docs
            return {group:native.render(entry) for group,entry in kept.items()}

        with extension_image.open_records(before,extension_image.read(before)) as records:
            original=native_rows(records[source_id],previous)
        root=extension_image.read(before).manifest.root_id
        owners={source_id:kind}
        cases=(('compile',before,after,None),('native',before,after,after),('remove',after,before,None))
        if edit_own:
            cases+=(('edit',after,after,None),)
        for label,source,target,resource in cases:
            with self.subTest(route=label):
                self.folder=work/label
                self.folder.mkdir()
                self.base=source
                self.working=self.folder/'target-xml'
                options=dict(backend='ibcmd',executable=EXE,base_cf=str(source.resolve()))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    extension_preparation.reverse_export(compiler,target,self.platform,self.working)
                if label=='edit':
                    declaration=self.working/path
                    raw=declaration.read_bytes()
                    self.assertIn(edit_own[0],raw)
                    declaration.write_bytes(raw.replace(*edit_own,1))
                owner=ET.parse(self.working/path).getroot()[0]
                children=owner.find(q+'ChildObjects')
                declared=[item.get('uuid') for item in children.iter() if item.get('uuid')]
                expected=declared if label=='edit' else [*previous,*(key for key in declared if key not in previous)]
                result,planned=self.prepare_and_plan(owners,self.extension_names(),features={source_id:expected},
                                                     relations={source_id:{root:1}},resource_cf=resource)
                self.assertEqual(result['plan']['native_records'],dict(added=[],changed=[source_id],removed=[]))
                self.assertEqual(planned['plan']['capture_ids'],[source_id])
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,documents,body,_),=iter_native(storage,{source_id},partial_externals=True)
                self.assertEqual([native.val(value) for value in documents[0][13][1:]],expected)
                body=native.inflate(body)
                column_order=None
                if adopted_column:
                    table=next(table for table in children.findall(q+'TabularSection')
                               if table.get('uuid')==retained['TabularSection'])
                    column_order=list(extension_properties.inline_features(table,('Attribute',)))
                self.assertEqual(native_rows(body,expected,column_order=column_order),original)
                if label=='edit':
                    self.assertIn(edit_own[1][1:-1],body)

        self.folder=work/'changed-adopted'
        self.folder.mkdir()
        self.base=before
        self.working=work/'compile/target-xml'
        target=self.working/path
        raw=target.read_bytes()
        document=ET.fromstring(raw)
        protected_id=adopted_column or next(iter(retained.values()))
        node=next(item for item in document.iter() if item.get('uuid')==protected_id)
        name=node.find(q+'Properties/'+q+'Name')
        start,end=xml_compare.element_spans(raw,document,{name})[name]
        target.write_bytes(raw[:start]+b'<Name>ChangedAdoptedEntry</Name>'+raw[end:])
        with self.assertRaisesRegex(CLIError,'Adopted inline declarations must be retained for own data changes'):
            self.prepare_and_plan(owners,self.extension_names())
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def test_extension_attribute_removal_rejects_a_retained_graph_reference(self):
        from agent_cli import CLIError

        _,enum,_,branches,before,features=self.extension_inline_data_fixture(existing=True)
        oid,_,path=branches['Catalog']
        form=next(iter(self.form)).partition('.')[0]
        path.write_bytes(before[oid])
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan({oid:'Catalog'},self.extension_names(),
                                  incoming={oid:{enum:0},form:{features[oid][0]:1}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def test_plans_adopted_characteristic_chart_type(self):
        from agent_cli import CLIError
        import configuration_export
        import extension_adopted_type
        import metadata_type_references
        from external_data import VersionIndex,iter_native
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        empty=fixtures/'cfe_adopted_catalog_and_renamed_document_851.cfe'
        plain,reference=(fixtures/f'cfe_adopted_characteristic_type_{case}_851.cfe' for case in ('plain','reference'))
        root=extension_image.read(empty).manifest.root_id
        oid='a792130b-c986-4c09-9a05-ce0793cd78c2'
        doc='510a9dc5-dedc-4707-8baa-fa24893395c3'
        base_id='723f1c77-2b76-4294-8414-7422ea2788eb'
        name,kind='ProbeString','ChartOfCharacteristicTypes'
        root_owner={root:'Configuration'}
        chart={oid:kind}

        def case(label, base, target):
            self.folder=work/label
            self.folder.mkdir()
            self.base=base
            self.working=self.folder/'export'
            options=dict(backend='ibcmd',executable=EXE,base_cf=str(base))
            with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                extension_preparation.reverse_export(compiler,target,self.platform,self.working)
            return self.extension_names()

        cases=(('adopt',empty,plain,plain),('adopt-with-type',empty,reference,reference),
               ('extend-xml',plain,reference,None),('extend-native',plain,reference,reference),
               ('clear-xml',reference,plain,None))
        observed_bodies={}
        for label,base,target,resource in cases:
            with self.subTest(route=label):
                names=case(label,base,target)
                _,_,inventory,_=configuration_export.inventory(self.working,file_backed=True)
                doc_type=compiled_graph.generated_type_aliases(inventory[doc])['cfg:DocumentRef.CRSAPI_RenamedBaseDocument']
                created=base==empty
                owners=root_owner if created else chart
                incoming={oid:{doc:0}} if base==reference else None
                relations={root:1,**({doc:0} if target==reference else {})}
                result,planned=self.prepare_and_plan(
                    owners,names,created=chart if created else (),resource_cf=resource,incoming=incoming,
                    relations={oid:relations})
                self.assertEqual(result['plan']['native_records'],dict(
                    added=[oid] if created else [],removed=[],changed=list(owners)))
                self.assertEqual(planned['plan']['capture_ids'],list(owners))
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,_,body,_),=iter_native(storage,{oid},partial_externals=True)
                docs=native.Parser(native.inflate(body).decode('utf-8-sig')).documents()
                observed_bodies[label]=native.render(docs)
                common=compiled_graph.common_identity(docs,oid,name)
                state=extension_adopted_type.registration(common)
                self.assertEqual(state.binding,base_id)
                pattern=state.addition
                self.assertEqual(native.render(extension_adopted_type.base_pattern(docs,oid,kind,self.platform)),
                                 '{"Pattern",{"S",10,1}}')
                if target==reference:
                    self.assertEqual(metadata_type_references.type_ids(pattern),{doc_type})
                else:
                    self.assertIsNone(pattern)
        self.assertEqual(observed_bodies['extend-xml'],observed_bodies['extend-native'])
        self.assertEqual(observed_bodies['clear-xml'],observed_bodies['adopt'])

        image=extension_image.read(reference)
        with extension_image.open_records(reference,image) as records:
            docs=native.Parser(records[oid].decode('utf-8-sig')).documents()
        extension_adopted_type.base_pattern(docs,oid,kind,self.platform)[1][1].value='11'
        invalid=work/'changed-base-type.cfe'
        extension_image.restore_packed(reference,image,reference,image,set(),invalid,
            replacements={oid:native.text_bytes(docs)})
        names=case('changed-base-type',plain,invalid)
        with self.assertRaisesRegex(CLIError,'Compiled extension body changed outside verified properties'):
            self.prepare_and_plan(chart,names,resource_cf=invalid)
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

        names=case('remove-adoption',reference,empty)|{oid:name}
        result,planned=self.prepare_and_plan(root_owner|chart,names,removed=chart,
                                            resource_cf=empty,incoming={oid:{doc:0}})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[oid],changed=[root]))
        self.assertCountEqual(planned['plan']['capture_ids'],root_owner|chart)

    def extension_extra_data_fixture(self, *, existing=False):
        import zlib

        root,branches=self.add_profile_form_owners(kinds={'InformationRegister','AccumulationRegister'})
        name,oid=self.add_form_owner(kind='DataProcessor')
        branches['DataProcessor']=(oid,None,self.working/'DataProcessors'/(name+'.xml'))
        report,=(self.working/'Reports').glob('*.xml')
        branches['Report']=(ET.fromstring(report.read_bytes())[0].get('uuid'),None,report)
        enum,_,_,_=self.add_extension_enum()
        seed=self.folder/'with-extra-data-owners.cfe'
        if not existing:
            extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
            self.base=seed

        fixtures=Path(__file__).with_name('fixtures')
        tabs=json.loads((fixtures/'native_tabular_standard.json').read_bytes())
        tables=json.loads(zlib.decompress(base64.b64decode(tabs['zlib'])))['cases']
        info=json.loads((fixtures/'native_information_register_indexes.json').read_bytes())
        source=self.folder/'information-fields.cf'
        source.write_bytes(zlib.decompress(base64.b64decode(info['cf_zlib'])))
        info_export=self.folder/'information-fields'
        subprocess.run([EXE,'cf','export',str(source),str(info_export),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)
        information,=(info_export/'InformationRegisters').glob('*.xml')
        data={'InformationRegister':information.read_text(encoding='utf-8-sig'),
              'AccumulationRegister':(fixtures/'ibcmd_indexes/AccumulationRegisterAggregatesOwner.xml').read_text(encoding='utf-8-sig')}
        info_declaration=json.loads((fixtures/'native_register_collections_851.json').read_bytes())['request']['object_xml']
        info_attr=re.search(r'<Attribute uuid="[^"]+">.*?</Attribute>',info_declaration,re.S)[0]
        info_attr=re.sub(r'<Type>.*?</Type>','<Type>\n\t\t\t\t\t\t<v8:Type>cfg:EnumRef.ExtensionState</v8:Type>\n\t\t\t\t\t</Type>',info_attr,flags=re.S)
        info_attr=re.sub(r'<FillValue[^>]*(?:/>|>[^<]*</FillValue>)',
            '<FillValue xsi:type="xr:DesignTimeRef">Enum.ExtensionState.EnumValue.Closed</FillValue>',info_attr)

        before,features={},{}
        for kind,(owner,_,path) in branches.items():
            if kind in data:
                fields=re.findall(r'<(?:Resource|Dimension) uuid="[^"]+">.*?</(?:Resource|Dimension)>',data[kind],re.S)
                if kind=='InformationRegister':
                    attribute=info_attr
                else:
                    attribute=fields[0].replace('Resource','Attribute').replace('<Name>Amount</Name>','<Name>OtherAmount</Name>')
                    attribute=attribute.replace('<FullTextSearch>Use</FullTextSearch>',
                                                '<Indexing>DontIndex</Indexing>\n\t\t\t\t\t<FullTextSearch>Use</FullTextSearch>')
                fields.insert(1,attribute)
            else:
                sample=next(row['xml'] for row in tables if row['kind']==kind and row['phase']=='default')
                original_name=re.search(r'<Name>([^<]+)',sample)[1]
                section=re.search(r'<TabularSection uuid="[^"]+">.*?</TabularSection>',sample,re.S)[0]
                fields=[section.replace(original_name,path.stem)]
            entries=[]
            features[owner]=[]
            for field in fields:
                ids={value:str(uuid.uuid4()) for value in re.findall(r'uuid="([^"]+)"',field)}
                features[owner].extend(ids.values())
                ids.update({value:str(uuid.uuid4()) for value in re.findall(r'<xr:(?:TypeId|ValueId)>([^<]+)',field)})
                for old,new in ids.items():
                    field=field.replace(old,new)
                entries.append(('\t\t\t'+'\r\n'.join(field.splitlines())+'\r\n').encode())
            raw=path.read_bytes()
            before[owner]=raw
            native_children=b''.join(entries)
            if b'<ChildObjects/>' in raw:
                raw=raw.replace(b'<ChildObjects/>',b'<ChildObjects>\r\n'+native_children+b'\t\t</ChildObjects>',1)
            else:
                raw=re.sub(rb'(?m)^\t\t\t<(?:Form|Template)>',lambda marker:native_children+marker[0],raw,count=1)
            path.write_bytes(raw)
        if existing:
            extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
            self.base=seed
            canonical=self.folder/'with-extra-data-xml'
            subprocess.run([EXE,'cf','export',str(seed),str(canonical),'--platform',self.platform,'--index'],
                           check=True,capture_output=True)
            for _,_,path in branches.values():
                path.write_bytes((canonical/path.relative_to(self.working)).read_bytes())
        return root,enum,branches,before,features

    def test_expanded_extension_data_collections_share_one_packet(self):
        root,enum,branches,_,features=self.extension_extra_data_fixture()
        owners={owner:kind for kind,(owner,_,_) in branches.items()}
        relations={owner:{root:1,**({form:1} if form else {})} for owner,form,_ in branches.values()}
        relations[branches['InformationRegister'][0]][enum]=0
        result,planned=self.prepare_and_plan(owners,self.extension_names(),features=features,relations=relations)
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_changes_and_removes_expanded_extension_data_collections(self):
        root,enum,branches,before,features=self.extension_extra_data_fixture(existing=True)
        report,_,report_path=branches['Report']
        processor,_,processor_path=branches['DataProcessor']
        info,info_form,info_path=branches['InformationRegister']
        accumulation,accumulation_form,accumulation_path=branches['AccumulationRegister']
        raw=report_path.read_bytes()
        offset=raw.index(b'<TabularSection uuid=')
        report_path.write_bytes(raw[:offset]+raw[offset:].replace(b'<Comment/>',b'<Comment>CRS report table</Comment>',1))
        processor_path.write_bytes(before[processor])
        raw=info_path.read_bytes()
        attribute=features[info][1]
        raw,count=re.subn(rb'(?ms)^\t\t\t<Attribute uuid="'+attribute.encode()+rb'">.*?^\t\t\t</Attribute>\r?\n',b'',raw,count=1)
        self.assertEqual(count,1)
        info_path.write_bytes(raw)
        accumulation_path.write_bytes(accumulation_path.read_bytes().replace(b'<v8:Digits>15</v8:Digits>',b'<v8:Digits>17</v8:Digits>',1))
        owners={owner:kind for kind,(owner,_,_) in branches.items()}
        features[processor]=[]
        features[info].remove(attribute)
        result,planned=self.prepare_and_plan(owners,self.extension_names(),features=features,
            incoming={info:{enum:0}},relations={report:{root:1},processor:{root:1},
                      info:{root:1,info_form:1},accumulation:{root:1,accumulation_form:1}})
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def append_extension_table(self,path,kind,*,name_suffix=''):
        import metadata_structure
        import zlib

        archive=Path(__file__).with_name('fixtures')/'native_tabular_standard.json'
        data=json.loads(zlib.decompress(base64.b64decode(json.loads(archive.read_bytes())['zlib'])))
        source=next(row['xml'] for row in data['cases'] if row['kind']==kind and row['phase']=='default')
        old_name=re.search(r'<Name>([^<]+)',source)[1]
        section=re.search(r'<TabularSection uuid="[^"]+">.*?</TabularSection>',source,re.S)[0].replace(old_name,path.stem)
        if name_suffix:
            table=re.search(r'<Name>([^<]+)',section)[1]
            section=section.replace(table,table+name_suffix)
        ids={value:str(uuid.uuid4()) for value in re.findall(r'uuid="([^"]+)"',section)}
        features=list(ids.values())
        ids.update({value:str(uuid.uuid4()) for value in re.findall(r'<xr:(?:TypeId|ValueId)>([^<]+)',section)})
        for old,new in ids.items():
            section=section.replace(old,new)
        raw=path.read_bytes()
        entry=('\t\t\t'+'\r\n'.join(section.splitlines())+'\r\n').encode()
        if b'<ChildObjects/>' in raw:
            updated=raw.replace(b'<ChildObjects/>',b'<ChildObjects>\r\n'+entry+b'\t\t</ChildObjects>',1)
        else:
            order=[row['xml_name'] for row in metadata_structure.profile(kind)['collections']]
            start=raw.index(b'<ChildObjects>')
            end=start+re.search(rb'(?m)^\t\t</ChildObjects>',raw[start:]).start()
            children=re.finditer(rb'(?m)^\t\t\t<(\w+)(?: uuid="[^"]+")?>',raw[start:end])
            following=next((m for m in children if order.index(m[1].decode())>order.index('TabularSection')),None)
            index=start+following.start() if following else end
            updated=raw[:index]+entry+raw[index:]
        path.write_bytes(updated)
        return features

    def extension_other_tables_fixture(self,*,existing=False):
        kinds={'BusinessProcess','Task','ChartOfCalculationTypes','ExchangePlan'}
        root,branches=self.add_profile_form_owners(kinds=kinds)
        seed=self.folder/'with-other-table-owners.cfe'
        if not existing:
            extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
            self.base=seed
        features={oid:self.append_extension_table(path,kind) for kind,(oid,_,path) in branches.items()}
        if existing:
            extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
            self.base=seed
            exported=self.folder/'table-owners-xml'
            subprocess.run([EXE,'cf','export',str(seed),str(exported),'--platform',self.platform,'--index'],
                           check=True,capture_output=True)
            for _,_,path in branches.values():
                path.write_bytes((exported/path.relative_to(self.working)).read_bytes())
        return root,branches,features

    def test_adds_extension_tables_using_native_profiles_of_other_owners(self):
        root,branches,features=self.extension_other_tables_fixture()
        process=branches['BusinessProcess'][0]
        task=branches['Task'][0]
        owners={oid:kind for kind,(oid,_,_) in branches.items()}
        relations={oid:{root:1,form:1} for oid,form,_ in branches.values()}
        relations[process][task]=0
        result,planned=self.prepare_and_plan(owners,self.extension_names(),features=features,
                                             relations=relations,incoming={process:{task:0}})
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_edits_and_removes_extension_table_features_with_stored_forms(self):
        root,branches,features=self.extension_other_tables_fixture(existing=True)
        process,process_form,process_path=branches['BusinessProcess']
        task,task_form,task_path=branches['Task']
        exchange,exchange_form,exchange_path=branches['ExchangePlan']
        removed=features[process][-1]
        self.assertNotEqual(removed,features[process][0])
        data=process_path.read_bytes()
        field=re.search(rb'(?ms)^\t\t\t\t\t<Attribute uuid="'+removed.encode()+rb'">.*?^\t\t\t\t\t</Attribute>\r?\n',data)
        if field is None:
            self.fail('Missing last nested attribute in the business-process table')
        process_path.write_bytes(data[:field.start()]+data[field.end():])
        raw=task_path.read_bytes()
        start=raw.index(b'<Attribute uuid=')
        updated=raw[:start]+raw[start:].replace(b'<Comment/>',b'<Comment>CRS table field</Comment>',1)
        self.assertNotEqual(updated,raw)
        task_path.write_bytes(updated)
        raw=exchange_path.read_bytes()
        updated,count=re.subn(rb'(?ms)^\t\t\t<TabularSection uuid="[^"]+">.*?^\t\t\t</TabularSection>\r?\n',b'',raw,count=1)
        self.assertEqual(count,1)
        exchange_path.write_bytes(updated)
        fields={process:features[process][:-1],task:features[task],exchange:[]}
        owners={process:'BusinessProcess',task:'Task',exchange:'ExchangePlan'}
        result,planned=self.prepare_and_plan(owners,self.extension_names(),features=fields,incoming={process:{task:0}},
            relations={process:{root:1,process_form:1,task:0},task:{root:1,task_form:1},exchange:{root:1,exchange_form:1}})
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_extension_table_removal_rejects_retained_field_reference(self):
        from agent_cli import CLIError

        root,branches,features=self.extension_other_tables_fixture(existing=True)
        oid,form,path=branches['ExchangePlan']
        raw=path.read_bytes()
        updated,count=re.subn(rb'(?ms)^\t\t\t<TabularSection uuid="[^"]+">.*?^\t\t\t</TabularSection>\r?\n',b'',raw,count=1)
        self.assertEqual(count,1)
        path.write_bytes(updated)
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan({oid:'ExchangePlan'},self.extension_names(),relations={oid:{root:1,form:1}},
                                  incoming={form:{features[oid][-1]:1}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def extension_linked_register_fixture(self):
        import configuration_export
        import metadata_structure
        import xml_namespaces
        from test_account_flag_forms import linked_register
        from test_account_standard_table import AccountStandardTableTests
        from test_configuration_commit import CompleteStandaloneTests
        from test_partial_structure_preparation import add_calculation_register

        standard=CompleteStandaloneTests()
        self.addCleanup(standard.doCleanups)
        standard.setUp()
        config=standard.working/'Configuration.xml'
        calculation,calculation_chart,calculation_path=add_calculation_register(config)
        q=configuration_export.Q
        raw=config.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        registrations=tree[0].find(q+'ChildObjects')
        AccountStandardTableTests.setUpClass()
        charts={row['kind']:row for row in AccountStandardTableTests.cases['disabled-linked']['records']
                if row['kind'] in ('ChartOfAccounts','ChartOfCharacteristicTypes')}
        for kind,row in charts.items():
            declaration,source_scopes=xml_namespaces.parse(row['xml'])
            fields=declaration[0].find(q+'ChildObjects')
            fields[:]=[node for node in fields if node.tag in (q+'AccountingFlag',q+'ExtDimensionAccountingFlag')]
            for prop in declaration[0].find(q+'Properties'):
                if '.Form.' in (prop.text or ''):
                    prop.text=None
            path=standard.working/row['path']
            path.parent.mkdir(exist_ok=True)
            path.write_text(xml_namespaces.render(declaration,row['xml'],source_scopes),encoding='utf-8')
            ET.SubElement(registrations,q+kind).text=row['name']
        accounting_chart=charts['ChartOfAccounts']
        accounting_name='FixtureAccounting'
        accounting,definition=linked_register('ChartOfAccounts.'+accounting_chart['name'],accounting_name,flags=False)
        accounting_path='AccountingRegisters/'+accounting_name+'.xml'
        path=standard.working/accounting_path
        path.parent.mkdir(exist_ok=True)
        path.write_text(definition,encoding='utf-8')
        ET.SubElement(registrations,q+'AccountingRegister').text=accounting_name
        order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        registrations[:]=sorted(registrations,key=lambda item:order.index(item.tag.removeprefix(q)))
        config.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

        source=self.folder/'linked-registers-seed.cf'
        subprocess.run([EXE,'cf','bootstrap',str(standard.working),str(source),'--base-free','--platform',self.platform],
                       check=True,capture_output=True)
        exported=self.folder/'linked-registers-xml'
        subprocess.run([EXE,'cf','export',str(source),str(exported),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)

        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        owners={calculation:'CalculationRegister',accounting:'AccountingRegister'}
        paths={calculation:calculation_path,accounting:accounting_path}
        declarations={**{row['path']:kind for kind,row in charts.items()},
                      'ChartsOfCalculationTypes/FixtureCalculationPlan.xml':'ChartOfCalculationTypes',
                      **{path:owners[oid] for oid,path in paths.items()}}
        for path,kind in declarations.items():
            definition=self.working/path
            definition.parent.mkdir(exist_ok=True)
            definition.write_bytes((exported/path).read_bytes())
            self.register_extension_child(self.working/'Configuration.xml',kind,definition.stem)
        seed=self.folder/'with-linked-registers.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed
        return root,owners,paths,{calculation:calculation_chart,accounting:accounting_chart['id']},charts

    def test_existing_extension_accounting_and_calculation_registers_keep_their_charts(self):
        root,owners,paths,targets,_=self.extension_linked_register_fixture()
        for path in paths.values():
            definition=self.working/path
            raw=definition.read_bytes()
            offset=raw.index(b'<Dimension uuid=')
            changed=raw[:offset]+raw[offset:].replace(b'<Comment/>',b'<Comment>Fixture field edit</Comment>',1)
            self.assertNotEqual(raw,changed)
            definition.write_bytes(changed)
        result,planned=self.prepare_and_plan(owners,self.extension_names(),
            incoming={owner:{chart:0} for owner,chart in targets.items()},
            relations={owner:{root:1,chart:0} for owner,chart in targets.items()})
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_plans_extension_recalculation_creation_and_removal_using_native_cfe(self):
        self.assert_recalculation_lifecycle()

    def test_plans_extension_recalculation_with_module_and_version_changes(self):
        self.assert_recalculation_lifecycle(mixed=True)

    def use_recalculation_cfe(self, *, removing=False):
        fixture = Path(__file__).with_name('fixtures')/'cfe_recalculation_851'
        base, target = 'native-base.cfe', 'native-target.cfe'
        if removing:
            base, target = target, base
        self.base = fixture/base
        self.working = self.folder/'edited'
        subprocess.run([EXE, 'cf', 'export', str(fixture/target), str(self.working),
                        '--platform', self.platform], check=True, capture_output=True)

    def test_plans_extension_http_service_lifecycle_with_structured_methods(self):
        from export_coverage import _module

        fixture_path = Path(__file__).with_name('fixtures')/'compiled_http_service.json'
        fixture = json.loads(fixture_path.read_bytes())
        owner = fixture['object_id']
        stream = owner+'.0'
        kind = 'HTTPService'
        name = 'CRSAPI_HTTPService'
        configuration = self.working/'Configuration.xml'
        declaration = self.working/'HTTPServices'/(name+'.xml')
        module = declaration.with_suffix('')/'Ext'/'Module.bsl'
        module.parent.mkdir(parents=True)
        names = self.extension_names()
        self.register_extension_child(configuration, kind, name)
        root = extension_image.read(self.base).manifest.root_id
        identities = fixture['ids']
        retained = [identities['URLTemplate'], identities['Method']]
        scratch = self.folder

        for action in ('create', 'edit', 'prune', 'rename', 'delete'):
            with self.subTest(action=action):
                self.folder = scratch/action
                self.folder.mkdir()
                self.output = self.folder/'compiled.cfe'
                owners = {owner: kind}
                options = {}
                added, removed, changed = [], [], [owner]
                if action in ('create', 'edit', 'prune'):
                    row = fixture['stages'][action]
                    declaration.write_bytes(row['xml'].replace('\n','\r\n').encode('utf-8-sig'))
                    if action != 'prune':
                        module.write_bytes(_module(bytes.fromhex(row['stream_hex'])).encode('utf-8'))
                    if action == 'create':
                        options['created'] = owners
                        owners = {root: 'Configuration'}
                        added, changed = [owner, stream], [root]
                    else:
                        features = retained+[identities['SecondMethod']] if action == 'edit' else retained
                        options['features'] = {owner: features}
                        if action == 'edit':
                            changed.append(stream)
                elif action == 'rename':
                    declaration = self.rename_extension_declaration(configuration, declaration, 'RenamedHTTPService')
                    module = declaration.with_suffix('')/'Ext'/'Module.bsl'
                    options['renamed'] = {owner: declaration.stem}
                else:
                    module.unlink()
                    declaration.unlink()
                    registration = f'<{kind}>{declaration.stem}</{kind}>'.encode()
                    raw = configuration.read_bytes()
                    self.assertIn(registration, raw)
                    configuration.write_bytes(raw.replace(registration, b'', 1))
                    options['removed'] = owners.copy()
                    owners[root] = 'Configuration'
                    removed, changed = [owner, stream], [root]
                result, planned = self.prepare_and_plan(owners, names, **options)
                self.assertEqual(result['plan']['native_records'], dict(added=added, removed=removed, changed=changed))
                self.assertCountEqual(planned['plan']['capture_ids'], owners)
                if action != 'delete':
                    extension_preparation.prepare(self.request())
                    self.base = self.output
                    names = self.extension_names()

    def test_plans_extension_integration_service_with_inline_channels(self):
        import configuration_export
        from test_integration_clients import channel

        # Native CFE saved by Designer 8.5.1.1529 in a disposable file infobase.
        native_cfe=Path(__file__).with_name('fixtures')/'cfe_integration_service_851.cfe'
        scratch=self.folder
        names=self.extension_names()
        self.working=scratch/'integration-xml'
        request=dict(compiler=dict(backend='ibcmd',executable=EXE,base_cf=str(native_cfe)))
        with ibcmd_backend.Compiler(request) as compiler:
            compiler.export_extension(native_cfe,self.working,self.platform)
        _,_,inventory,configuration=configuration_export.inventory(self.working,file_backed=True)
        root=configuration['id']
        service,=(row for row in inventory.values() if row['kind']=='IntegrationService')
        oid=service['id']
        stream=oid+'.0'
        kind=service['kind']
        owner={oid:kind}
        result,planned=self.prepare_and_plan({root:'Configuration'},names,created=owner)
        self.assertEqual(result['plan']['native_records'],dict(added=[oid,stream],removed=[],changed=[root]))
        self.assertEqual(planned['plan']['capture_ids'],[root])

        self.base=native_cfe
        names=self.extension_names()
        q=configuration_export.Q
        retained,=service['node'].findall(q+'ChildObjects/'+q+'IntegrationServiceChannel')
        retained_id=retained.get('uuid')
        generated,=retained.iter('{http://v8.1c.ru/8.3/xcf/readable}GeneratedType')
        stable_pair=[field.text for field in generated]
        declaration=self.working/service['path']
        raw=declaration.read_bytes()
        module=declaration.with_suffix('')/'Ext'/'Module.bsl'
        initial_module=module.read_bytes()

        self.folder=scratch/'address'
        self.folder.mkdir()
        addressed=raw.replace(b'https://example.invalid/integration',b'https://example.invalid/updated',1)
        self.assertNotEqual(addressed,raw)
        declaration.write_bytes(addressed)
        result,planned=self.prepare_and_plan(owner,names)
        body_only=dict(added=[],removed=[],changed=[oid])
        self.assertEqual(result['plan']['native_records'],body_only)
        self.assertEqual(planned['plan']['capture_ids'],[oid])

        self.folder=scratch/'channels'
        self.folder.mkdir()
        edited=addressed.replace(b'external.input',b'external.changed',1)
        self.assertNotEqual(edited,addressed)
        added=tuple(str(uuid.uuid4()) for _ in range(3))
        extra=channel('Outgoing',added,'external.output','Send').encode()
        declaration.write_bytes(edited.replace(b'</ChildObjects>',extra+b'</ChildObjects>',1))
        result,planned=self.prepare_and_plan(owner,names,features={oid:[retained_id,added[0]]})
        self.assertEqual(result['plan']['native_records'],body_only)
        self.assertEqual(planned['plan']['capture_ids'],[oid])
        self.output=self.folder/'compiled.cfe'
        extension_preparation.prepare(self.request())
        before,after=(extension_image.read(path) for path in (self.base,self.output))
        self.assertEqual(extension_image.delta(before,after),body_only)
        with extension_image.open_records(self.output,after) as records:
            body=records[oid]
            self.assertTrue(all(value.encode() in body for value in (retained_id,*stable_pair,*added)))

        self.base=self.output
        self.folder=scratch/'prune'
        self.folder.mkdir()
        declaration.write_bytes(edited)
        result,planned=self.prepare_and_plan(owner,names,features={oid:[retained_id]})
        self.assertEqual(result['plan']['native_records'],body_only)
        self.assertEqual(planned['plan']['capture_ids'],[oid])
        self.output=self.folder/'compiled.cfe'
        extension_preparation.prepare(self.request())
        self.base=self.output

        self.folder=scratch/'module'
        self.folder.mkdir()
        self.assertIn(b'Before',initial_module)
        module.write_bytes(initial_module.replace(b'Before',b'After',1))
        result,planned=self.prepare_and_plan(owner,names)
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[stream]))
        self.assertEqual(planned['plan']['capture_ids'],[oid])

        self.folder=scratch/'remove'
        self.folder.mkdir()
        shutil.rmtree(declaration.with_suffix(''))
        declaration.unlink()
        config=self.working/'Configuration.xml'
        registration=f"<IntegrationService>{service['name']}</IntegrationService>".encode()
        raw=config.read_bytes()
        self.assertIn(registration,raw)
        config.write_bytes(raw.replace(registration,b'',1))
        result,planned=self.prepare_and_plan({root:'Configuration',**owner},names,removed=owner)
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[oid,stream],changed=[root]))
        self.assertCountEqual(planned['plan']['capture_ids'],[root,oid])

    def test_plans_native_extension_cube_creation_and_removal(self):
        import configuration_export

        fixtures=Path(__file__).with_name('fixtures')
        source=fixtures/'cfe_external_source_empty_851.cfe'
        supplied=fixtures/'cfe_external_source_cube_851.cfe'
        platform=self.platform
        scratch=self.folder
        root=extension_image.read(source).manifest.root_id
        cube_xml=scratch/'cube-xml'
        empty_xml=scratch/'empty-xml'
        request=dict(compiler=dict(backend='ibcmd',executable=EXE,base_cf=str(source)))
        with ibcmd_backend.Compiler(request) as compiler:
            for path,directory in ((source,empty_xml),(supplied,cube_xml)):
                extension_preparation.reverse_export(compiler,path,platform,directory)
        _,_,inventory,_=configuration_export.inventory(cube_xml,file_backed=True)
        provider,=(oid for oid,row in inventory.items() if row['kind']=='ExternalDataSource')
        cube,=(oid for oid,row in inventory.items() if row['kind']=='Cube')
        names={oid:row['name'] for oid,row in inventory.items()}
        owner_kind={provider:'ExternalDataSource'}
        cube_kind={cube:'Cube'}
        for adding,base,target,working in ((True,source,supplied,cube_xml),(False,supplied,source,empty_xml)):
            with self.subTest(adding=adding):
                self.folder=scratch/('add' if adding else 'remove')
                self.folder.mkdir()
                self.base,self.working=base,working
                relations={root:1}
                if adding:
                    relations[cube]=1
                result,plan=self.prepare_and_plan(
                    owner_kind if adding else owner_kind|cube_kind,names,resource_cf=target,
                    created=cube_kind if adding else (),removed=() if adding else cube_kind,
                    relations={provider:relations})
                changes=dict(added=[cube] if adding else [],removed=[] if adding else [cube],changed=[provider])
                self.assertEqual(result['plan']['native_records'],changes)
                self.assertEqual(set(result['plan']['restored_native_records']),{root,*self.module})
                self.assertCountEqual(plan['plan']['capture_ids'],[provider] if adding else [provider,cube])
        self.base,self.working=source,cube_xml
        self.output=scratch/'prepared.cfe'
        extension_preparation.prepare(dict(self.request(),resource_cf=str(supplied)))
        before,after=(extension_image.read(path) for path in (source,self.output))
        self.assertEqual(extension_image.delta(before,after),dict(added=[cube],removed=[],changed=[provider]))

        self.working=empty_xml
        self.output=scratch/'rejected.cfe'
        with self.assertRaisesRegex(ValueError,'reverse export file set differs'):
            extension_preparation.prepare(dict(self.request(),resource_cf=str(supplied)))
        self.assertFalse(self.output.exists())
        self.output=scratch/'unchanged.cfe'
        unchanged=extension_preparation.prepare(dict(self.request(),resource_cf=str(source)))
        self.assertEqual(unchanged['native_records'],dict(added=[],removed=[],changed=[]))

    def test_plans_native_extension_table_with_managed_form(self):
        import configuration_export
        import external_form_export

        fixtures=Path(__file__).with_name('fixtures')
        source=fixtures/'cfe_external_source_empty_851.cfe'
        supplied=fixtures/'cfe_external_source_table_form_851.cfe'
        scratch=self.folder
        empty_xml,table_xml=scratch/'empty-xml',scratch/'table-xml'
        root=extension_image.read(source).manifest.root_id
        request=dict(compiler=dict(backend='ibcmd',executable=EXE,base_cf=str(source)))
        with ibcmd_backend.Compiler(request) as compiler:
            extension_preparation.reverse_export(compiler,source,self.platform,empty_xml)
            files,report=extension_preparation.reverse_export(compiler,supplied,self.platform,table_xml)
            ((canonical,short),)=report['recovered_external_form_paths'].items()
            self.assertNotIn(short,files)
            self.assertIn(canonical,files)

            conflicting_xml=scratch/'conflicting-xml'
            conflicting=compiler.export_extension(supplied,conflicting_xml,self.platform)
            rows=conflicting['export']['storage']['entries']
            existing=next(row for row in rows if any(path.startswith('CommonModules/') for path in row['outputs']))
            existing['outputs'].append(short.removesuffix('.xml')+'/Ext/Form.xml')
            with self.assertRaisesRegex(ValueError,'Conflicting claim on external source form files'):
                external_form_export.recover_cfe(supplied,conflicting_xml,self.platform,conflicting)
            self.assertTrue((conflicting_xml/short).is_file())
            self.assertFalse((conflicting_xml/canonical).exists())
        _,_,inventory,_=configuration_export.inventory(table_xml,file_backed=True)
        kinds={row['kind']:oid for oid,row in inventory.items()}
        provider,table,form=(kinds[kind] for kind in ('ExternalDataSource','Table','Form'))
        names={oid:row['name'] for oid,row in inventory.items()}
        owner_kind={provider:'ExternalDataSource'}
        branch={table:'Table',form:'TableForm'}
        self.base,self.working=source,table_xml
        result,plan=self.prepare_and_plan(owner_kind,names,resource_cf=supplied,created=branch,
            relations={provider:{root:1,table:1},table:{provider:1,form:1},form:{table:1}})
        keys=sorted((table,form,form+'.0'))
        self.assertEqual(result['plan']['native_records'],dict(added=keys,removed=[],changed=[provider]))
        self.assertEqual(result['plan']['record_outputs'][form+'.0'],
                         [canonical.removesuffix('.xml')+suffix for suffix in ('/Ext/Form.xml','/Ext/Form/Module.bsl')])
        self.assertEqual(plan['plan']['capture_ids'],[provider])

        self.folder=scratch/'remove-table'
        self.folder.mkdir()
        self.base,self.working=supplied,empty_xml
        result,plan=self.prepare_and_plan(owner_kind|branch,names,resource_cf=source,removed=branch,
            relations={provider:{root:1}})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=keys,changed=[provider]))
        self.assertCountEqual(plan['plan']['capture_ids'],owner_kind|branch)

    def test_plans_native_cfe_branch_with_colliding_short_form_paths(self):
        import configuration_export
        import external_form_export

        fixtures=Path(__file__).with_name('fixtures')
        self.base=fixtures/'cfe_external_source_table_form_851.cfe'
        supplied=fixtures/'cfe_external_source_form_collision_851.cfe'
        self.working=self.folder/'colliding-forms'
        before=extension_image.read(self.base)
        root=before.manifest.root_id
        request=dict(compiler=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base)))
        with ibcmd_backend.Compiler(request) as compiler:
            files,report=extension_preparation.reverse_export(compiler,supplied,self.platform,self.working)
            relocated=report['recovered_external_form_paths']
            self.assertEqual(len(relocated),2)
            short,=set(relocated.values())
            self.assertNotIn(short,files)
            for path in relocated:
                self.assertIn(path,files)
                self.assertIn(path[:-4]+'/Ext/Form.xml',files)
                self.assertIn(path[:-4]+'/Ext/Form/Module.bsl',files)
            self.assertEqual(report['export']['storage']['opaque'],0)

            rejected=self.folder/'rejected-collision'
            with self.assertRaises(ibcmd_backend.CompilationRejected) as error:
                compiler.export_extension(supplied,rejected,self.platform)
            invalid=error.exception.report
            storage=invalid['export']['storage']
            unrelated=next(row for row in storage['entries'] if any(path.startswith('CommonModules/') for path in row['outputs']))
            unrelated.update(disposition='opaque',outputs=[],message='Unrelated opaque record')
            storage['opaque']+=1
            storage['supported']-=1
            self.assertIsNone(external_form_export.recover_cfe(supplied,rejected,self.platform,invalid,compiler=compiler))
            self.assertTrue(all(not (rejected/path).exists() for path in relocated))
        _,_,inventory,_=configuration_export.inventory(files.base,file_backed=True,files=files)
        new={oid:configuration_export.runtime_kind(row,inventory) for oid,row in inventory.items() if oid not in before.records}
        form,=(oid for oid,kind in new.items() if kind=='TableForm')
        names={oid:row['name'] for oid,row in inventory.items()}
        result,plan=self.prepare_and_plan({root:'Configuration'},names,resource_cf=supplied,created=new)
        self.assertEqual(result['plan']['native_records'],dict(added=sorted(new.keys()|{form+'.0'}),removed=[],changed=[root]))
        self.assertEqual(plan['plan']['capture_ids'],[root])

    def test_plans_native_extension_table_form_and_default_assignment(self):
        import configuration_export

        fixtures=Path(__file__).with_name('fixtures')
        self.base=fixtures/'cfe_external_source_table_form_851.cfe'
        supplied=fixtures/'cfe_external_source_table_form_edit_851.cfe'
        self.working=self.folder/'edited-form'
        request=dict(compiler=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base)))
        with ibcmd_backend.Compiler(request) as compiler:
            files,_=extension_preparation.reverse_export(compiler,supplied,self.platform,self.working)
        _,_,inventory,_=configuration_export.inventory(files.base,file_backed=True,files=files)
        kinds={row['kind']:oid for oid,row in inventory.items()}
        provider,table,form=(kinds[kind] for kind in ('ExternalDataSource','Table','Form'))
        names={oid:row['name'] for oid,row in inventory.items()}
        owners={table:'Table',form:'TableForm'}
        self.assertIn(b'<AutoTitle>false</AutoTitle>',files[inventory[form]['path'][:-4]+'/Ext/Form.xml'])
        result,plan=self.prepare_and_plan(owners,names,resource_cf=supplied,
            relations={table:{provider:1,form:1},form:{table:1}})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=sorted((table,form+'.0'))))
        self.assertCountEqual(plan['plan']['capture_ids'],owners)

    def test_plans_native_extension_tables_under_two_owners(self):
        import configuration_export

        fixtures=Path(__file__).with_name('fixtures')
        source=fixtures/'cfe_external_source_cube_851.cfe'
        supplied=fixtures/'cfe_external_source_tables_851.cfe'
        scratch=self.folder
        cube_xml,tables_xml=scratch/'cube-xml',scratch/'tables-xml'
        root=extension_image.read(source).manifest.root_id
        request=dict(compiler=dict(backend='ibcmd',executable=EXE,base_cf=str(source)))
        with ibcmd_backend.Compiler(request) as compiler:
            for path,directory in ((source,cube_xml),(supplied,tables_xml)):
                extension_preparation.reverse_export(compiler,path,self.platform,directory)
        _,_,inventory,_=configuration_export.inventory(tables_xml,file_backed=True)
        kinds={row['kind']:oid for oid,row in inventory.items()}
        provider,cube,table,dimension=(kinds[kind] for kind in ('ExternalDataSource','Cube','Table','DimensionTable'))
        names={oid:row['name'] for oid,row in inventory.items()}
        owners={provider:'ExternalDataSource',cube:'Cube'}
        tables={table:'Table',dimension:'DimensionTable'}
        self.base,self.working=source,tables_xml
        result,plan=self.prepare_and_plan(owners,names,resource_cf=supplied,created=tables,
            relations={provider:{root:1,cube:1,table:1},cube:{provider:1,dimension:1}})
        self.assertEqual(result['plan']['native_records'],dict(added=sorted(tables),removed=[],changed=sorted(owners)))
        self.assertEqual(set(result['plan']['restored_native_records']),{root,*self.module})
        self.assertCountEqual(plan['plan']['capture_ids'],owners)

        self.folder=scratch/'remove-tables'
        self.folder.mkdir()
        self.base,self.working=supplied,cube_xml
        result,plan=self.prepare_and_plan(owners|tables,names,resource_cf=source,removed=tables,
            relations={provider:{root:1,cube:1},cube:{provider:1}})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=sorted(tables),changed=sorted(owners)))
        self.assertCountEqual(plan['plan']['capture_ids'],owners|tables)

    def test_plans_extension_external_source_with_inline_functions(self):
        import bootstrap_context
        import configuration_export
        import native_collections

        native_cfe=Path(__file__).with_name('fixtures')/'cfe_external_source_functions_851.cfe'
        scratch=self.folder
        names=self.extension_names()
        self.working=scratch/'external-source-xml'
        request=dict(compiler=dict(backend='ibcmd',executable=EXE,base_cf=str(native_cfe)))
        with ibcmd_backend.Compiler(request) as compiler:
            compiler.export_extension(native_cfe,self.working,self.platform)
        _,_,inventory,configuration=configuration_export.inventory(self.working,file_backed=True)
        root=configuration['id']
        provider,=(row for row in inventory.values() if row['kind']=='ExternalDataSource')
        oid=provider['id']
        owner={oid:'ExternalDataSource'}
        result,planned=self.prepare_and_plan({root:'Configuration'},names,created=owner)
        self.assertEqual(result['plan']['native_records'],dict(added=[oid],removed=[],changed=[root]))
        self.assertEqual(planned['plan']['capture_ids'],[root])

        self.base=native_cfe
        names=self.extension_names()
        declaration=self.working/provider['path']
        raw=declaration.read_bytes()
        (retained,_),=bootstrap_context.external_function_declarations(raw,oid)[0]
        self.folder=scratch/'edit'
        self.folder.mkdir()
        edited=raw.replace(b'schema.changed',b'schema.updated',1).replace(b'>Automatic<',b'>Managed<',1)
        self.assertIn(b'schema.updated',edited)
        self.assertIn(b'<DataLockControlMode>Managed</DataLockControlMode>',edited)
        function,=re.findall(rb'<Function\b[\s\S]*?</Function>',edited)
        extra=str(uuid.uuid4())
        second=function.replace(retained.encode(),extra.encode()).replace(b'ProbeFunction0',b'AdditionalFunction',1)
        declaration.write_bytes(edited.replace(b'</ChildObjects>',second+b'</ChildObjects>',1))
        delta=dict(added=[],removed=[],changed=[oid])
        result,planned=self.prepare_and_plan(owner,names,features={oid:[retained,extra]})
        self.assertEqual(result['plan']['native_records'],delta)
        self.assertEqual(planned['plan']['capture_ids'],[oid])
        self.output=self.folder/'compiled.cfe'
        extension_preparation.prepare(self.request())
        before,after=(extension_image.read(path) for path in (self.base,self.output))
        self.assertEqual(extension_image.delta(before,after),delta)
        with extension_image.open_records(self.output,after) as records:
            members,_=bootstrap_context.external_function_declarations(declaration.read_bytes(),oid)
            block=native_collections.external_function_bytes(records[oid],oid,members)
            self.assertIn('schema.updated',block)

        self.base=self.output
        self.folder=scratch/'remove-function'
        self.folder.mkdir()
        declaration.write_bytes(edited)
        result,_=self.prepare_and_plan(owner,names,features={oid:[retained]})
        self.assertEqual(result['plan']['native_records'],delta)

        self.folder=scratch/'remove-source'
        self.folder.mkdir()
        declaration.unlink()
        config=self.working/'Configuration.xml'
        registration=f"<ExternalDataSource>{provider['name']}</ExternalDataSource>".encode()
        source=config.read_bytes()
        self.assertIn(registration,source)
        config.write_bytes(source.replace(registration,b'',1))
        result,planned=self.prepare_and_plan({root:'Configuration',**owner},names,removed=owner)
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[oid],changed=[root]))
        self.assertCountEqual(planned['plan']['capture_ids'],[root,oid])

    def test_plans_extension_web_service_and_its_xdto_package(self):
        from configuration_export import Q

        # Captured from a temporary file infobase using Designer 8.5.1.1529.
        native_cfe = Path(__file__).with_name('fixtures')/'cfe_web_service_851.cfe'
        original_names = self.extension_names()
        root = extension_image.read(self.base).manifest.root_id
        self.working = self.folder/'web-service-xml'
        subprocess.run([EXE, 'cf', 'export', str(native_cfe), str(self.working),
                        '--platform', self.platform], check=True, capture_output=True)
        config = self.working/'Configuration.xml'
        service_xml = self.working/'WebServices/AddressedPing.xml'
        package_xml = self.working/'XDTOPackages/AddressedMessages.xml'
        original = service_xml.read_bytes()
        namespace = b' xmlns:message="urn:crs:addressed-messages"'
        aliased = original.replace(b' version="2.21"', namespace+b' version="2.21"', 1)
        for prefix in (b'd6p1', b'd8p1'):
            binding = namespace.replace(b'xmlns:message', b'xmlns:'+prefix)
            self.assertIn(binding, aliased)
            aliased = aliased.replace(binding, b'', 1).replace(prefix+b':TextValue', b'message:TextValue', 1)
        service_xml.write_bytes(aliased)
        service = ET.parse(service_xml).getroot().find(Q+'WebService')
        service_id = service.get('uuid')
        package_id = ET.parse(package_xml).getroot().find(Q+'XDTOPackage').get('uuid')
        operation = service.find(f'{Q}ChildObjects/{Q}Operation')
        parameter = operation.find(f'{Q}ChildObjects/{Q}Parameter')
        features = [operation.get('uuid'), parameter.get('uuid')]
        added = {service_id:'WebService', package_id:'XDTOPackage'}
        records = [key+suffix for key in sorted(added) for suffix in ('','.0')]
        relations = {service_id:{root:1, package_id:0}}
        owners = {root:'Configuration'}
        result, planned = self.prepare_and_plan(
            owners, original_names, created=added, relations=relations, features={service_id:features})
        self.assertEqual(result['plan']['native_records'], dict(added=records, removed=[], changed=[root]))
        self.assertEqual(planned['plan']['capture_ids'], [root])
        self.assertEqual(service_xml.read_bytes(), aliased)
        compiler_request = dict(compiler=dict(executable=EXE, backend='ibcmd', base_cf=str(self.base)))
        with ibcmd_backend.Compiler(compiler_request) as compiler:
            compiler.bootstrap_extension(self.working, self.folder/'bootstrapped.cfe', self.platform)

        self.base = native_cfe
        self.output = self.folder/'unchanged.cfe'
        no_changes = extension_preparation.prepare(self.request())
        self.assertEqual(no_changes['native_records'], dict(added=[], removed=[], changed=[]))
        self.assertEqual(service_xml.read_bytes(), aliased)
        names = self.extension_names()
        scratch = self.folder
        self.folder = scratch/'edit'
        self.folder.mkdir()
        self.output = self.folder/'edited.cfe'
        raw = service_xml.read_bytes()
        self.assertIn(b'<TransferDirection>In<', raw)
        edited = raw.replace(b'<TransferDirection>In<', b'<TransferDirection>InOut<', 1)
        service_xml.write_bytes(edited)
        result, planned = self.prepare_and_plan(
            {service_id:'WebService'}, names, incoming=relations, relations=relations,
            features={service_id:features})
        self.assertEqual(result['plan']['native_records'], dict(added=[], removed=[], changed=[service_id]))
        self.assertEqual(planned['plan']['capture_ids'], [service_id])
        self.assertEqual(service_xml.read_bytes(), edited)

        self.folder = scratch/'remove'
        self.folder.mkdir()
        self.output = self.folder/'removed.cfe'
        package_xml.unlink()
        shutil.rmtree(package_xml.with_suffix(''))
        declaration = b'<XDTOPackage>AddressedMessages</XDTOPackage>'
        raw = config.read_bytes()
        self.assertIn(declaration, raw)
        config.write_bytes(raw.replace(declaration, b'', 1))
        with self.assertRaisesRegex(ValueError, 'unresolved reference XDTOPackage.AddressedMessages'):
            extension_preparation.prepare(self.request())
        self.assertFalse(self.output.exists())

        service_xml.unlink()
        shutil.rmtree(service_xml.with_suffix(''))
        declaration = b'<WebService>AddressedPing</WebService>'
        raw = config.read_bytes()
        self.assertIn(declaration, raw)
        config.write_bytes(raw.replace(declaration, b'', 1))
        result, planned = self.prepare_and_plan({**owners, **added}, names, removed=added, incoming=relations)
        self.assertEqual(result['plan']['native_records'], dict(added=[], removed=records, changed=[root]))
        self.assertCountEqual(planned['plan']['capture_ids'], {root, *added})

    def test_plans_extension_handlers_and_preserves_independent_schedule(self):
        from metadata_type_sets import groups
        import native_configuration_reader
        from test_method_handlers import JOB, MODULE, SUBSCRIPTION

        native_cfe = Path(__file__).with_name('fixtures')/'cfe_method_handlers_851.cfe'
        original_names = self.extension_names()
        root = extension_image.read(self.base).manifest.root_id
        self.working = self.folder/'handler-xml'
        subprocess.run([EXE, 'cf', 'export', str(native_cfe), str(self.working),
                        '--platform', self.platform], check=True, capture_output=True)
        config = self.working/'Configuration.xml'
        module_xml = self.working/'CommonModules'/(MODULE+'.xml')
        subscription_xml = self.working/'EventSubscriptions'/(SUBSCRIPTION+'.xml')
        job_xml = self.working/'ScheduledJobs'/(JOB+'.xml')
        module, subscription, job = (ET.parse(path).getroot()[0].get('uuid')
                                     for path in (module_xml, subscription_xml, job_xml))
        with extension_image.open_records(native_cfe, extension_image.read(native_cfe)) as members:
            documents = native.Parser(members[root].decode('utf-8-sig')).documents()
        class_id = metadata_identifiers.group_id(groups()['cfg:CatalogObject'])
        catalog_group = native_configuration_reader.contained_objects(
            documents, root, self.platform, include_extension=True)[class_id]
        handlers = {subscription:'EventSubscription', job:'ScheduledJob'}
        additions = {module:'CommonModule', **handlers}
        relations = {subscription:{root:1, module:0, catalog_group:0}, job:{root:1, module:0}}
        result, planned = self.prepare_and_plan(
            {root:'Configuration'}, original_names, created=additions, relations=relations)
        records = sorted([*additions, module+'.0', job+'.0'])
        self.assertEqual(result['plan']['native_records'], dict(added=records, removed=[], changed=[root]))
        self.assertEqual(planned['plan']['capture_ids'], [root])

        self.base = native_cfe
        names = self.extension_names()
        scratch = self.folder
        self.folder = scratch/'retarget'
        self.folder.mkdir()
        original_job, original_config = job_xml.read_bytes(), config.read_bytes()
        new_name = 'RetargetedHandlers'
        new_id = str(uuid.uuid4())
        new_module = module_xml.with_name(new_name+'.xml')
        new_module.write_bytes(module_xml.read_bytes().replace(module.encode(), new_id.encode(), 1)
                               .replace(MODULE.encode(), new_name.encode(), 1))
        shutil.copytree(module_xml.with_suffix(''), new_module.with_suffix(''))
        self.register_extension_child(config, 'CommonModule', new_name)
        job_xml.write_bytes(original_job.replace(MODULE.encode(), new_name.encode(), 1))
        owners = {root:'Configuration', job:'ScheduledJob'}
        result, planned = self.prepare_and_plan(owners, names, created={new_id:'CommonModule'},
            incoming=relations, relations={job:{root:1, new_id:0}})
        self.assertEqual(result['plan']['native_records'],
                         dict(added=[new_id, new_id+'.0'], removed=[], changed=sorted(owners)))
        self.assertCountEqual(planned['plan']['capture_ids'], owners)

        new_module.unlink()
        shutil.rmtree(new_module.with_suffix(''))
        config.write_bytes(original_config)
        job_xml.write_bytes(original_job)
        self.folder = scratch/'schedule'
        self.folder.mkdir()
        schedule = job_xml.with_suffix('')/'Ext/Schedule.xml'
        raw = schedule.read_bytes()
        self.assertIn(b'BeginTime="08:00:00"', raw)
        schedule.write_bytes(raw.replace(b'BeginTime="08:00:00"', b'BeginTime="09:00:00"', 1))
        result, planned = self.prepare_and_plan({job:'ScheduledJob'}, names, incoming=relations)
        self.assertEqual(result['plan']['native_records'], dict(added=[], removed=[], changed=[job+'.0']))
        self.assertEqual(planned['plan']['capture_ids'], [job])

        self.folder = scratch/'properties'
        self.folder.mkdir()
        schedule.write_bytes(raw)
        event = subscription_xml.read_bytes()
        self.assertIn(b'<Event>BeforeWrite<', event)
        subscription_xml.write_bytes(event.replace(b'<Event>BeforeWrite<', b'<Event>OnWrite<', 1))
        self.assertIn(b'<RestartCountOnFailure>0<', original_job)
        job_xml.write_bytes(original_job.replace(b'<RestartCountOnFailure>0<', b'<RestartCountOnFailure>2<', 1))
        result, planned = self.prepare_and_plan(handlers, names, incoming=relations)
        self.assertEqual(result['plan']['native_records'], dict(added=[], removed=[], changed=sorted(handlers)))
        self.assertCountEqual(planned['plan']['capture_ids'], handlers)

        self.folder = scratch/'remove'
        self.folder.mkdir()
        subscription_xml.unlink()
        job_xml.unlink()
        shutil.rmtree(job_xml.with_suffix(''))
        for kind,name in (('EventSubscription',SUBSCRIPTION),('ScheduledJob',JOB)):
            text = f'<{kind}>{name}</{kind}>'.encode()
            self.assertIn(text, original_config)
            original_config = original_config.replace(text, b'', 1)
        config.write_bytes(original_config)
        owners = {root:'Configuration', **handlers}
        result, planned = self.prepare_and_plan(owners, names, removed=handlers, incoming=relations)
        records = sorted([*handlers, job+'.0'])
        self.assertEqual(result['plan']['native_records'], dict(added=[], removed=records, changed=[root]))
        self.assertCountEqual(planned['plan']['capture_ids'], owners)

    def test_plans_extension_ws_reference_with_owned_imports(self):
        from test_ws_reference import DECLARATION, NAME, NEW_IMPORT, OLD_IMPORT, WSDL

        native_cfe = Path(__file__).with_name('fixtures')/'cfe_ws_reference_851.cfe'
        original_names = self.extension_names()
        root = extension_image.read(self.base).manifest.root_id
        self.working = self.folder/'ws-reference-xml'
        subprocess.run([EXE, 'cf', 'export', str(native_cfe), str(self.working),
                        '--platform', self.platform], check=True, capture_output=True)
        declaration = self.working/DECLARATION
        oid = ET.parse(declaration).getroot()[0].get('uuid')
        stream = oid+'.0'
        owners = {oid:'WSReference'}
        result, planned = self.prepare_and_plan({root:'Configuration'}, original_names, created=owners)
        self.assertEqual(result['plan']['native_records'], dict(added=[oid, stream], removed=[], changed=[root]))
        self.assertEqual(result['plan']['record_outputs'][stream], sorted([WSDL, OLD_IMPORT]))
        self.assertEqual(planned['plan']['capture_ids'], [root])

        self.base = native_cfe
        names = self.extension_names()
        scratch = self.folder
        raw = declaration.read_bytes()
        self.assertIn(b'reference.wsdl', raw)
        self.folder = scratch/'url'
        self.folder.mkdir()
        declaration.write_bytes(raw.replace(b'reference.wsdl', b'edited.wsdl', 1))
        result, planned = self.prepare_and_plan(owners, names)
        self.assertEqual(result['plan']['native_records'], dict(added=[], removed=[], changed=[oid]))
        self.assertEqual(planned['plan']['capture_ids'], [oid])

        self.folder = scratch/'rename'
        self.folder.mkdir()
        declaration.write_bytes(raw)
        config = self.working/'Configuration.xml'
        new_name = 'RenamedWebReference'
        renamed = self.rename_extension_declaration(config, declaration, new_name)
        result, planned = self.prepare_and_plan(owners, names, renamed={oid:new_name})
        self.assertEqual(result['plan']['native_records'], dict(added=[], removed=[], changed=[oid]))
        self.assertEqual(planned['plan']['capture_ids'], [oid])
        self.rename_extension_declaration(config, renamed, NAME)

        self.folder = scratch/'definition'
        self.folder.mkdir()
        declaration.write_bytes(raw)
        wsdl = self.working/WSDL
        original_wsdl = wsdl.read_bytes()
        self.assertIn(b'1.xsd', original_wsdl)
        wsdl.write_bytes(original_wsdl.replace(b'1.xsd', b'2.xsd', 1))
        original_import = self.working/OLD_IMPORT
        replacement = self.working/NEW_IMPORT
        replacement.write_bytes(original_import.read_bytes()+b'\n')
        original_import.unlink()
        result, planned = self.prepare_and_plan(owners, names)
        self.assertEqual(result['plan']['native_records'], dict(added=[], removed=[], changed=[stream]))
        self.assertEqual(result['plan']['record_outputs'][stream], sorted([WSDL, OLD_IMPORT, NEW_IMPORT]))
        self.assertEqual(planned['plan']['capture_ids'], [oid])

        self.folder = scratch/'delete'
        self.folder.mkdir()
        declaration.unlink()
        shutil.rmtree(declaration.with_suffix(''))
        registration = f'<WSReference>{NAME}</WSReference>'.encode()
        raw = config.read_bytes()
        self.assertIn(registration, raw)
        config.write_bytes(raw.replace(registration, b'', 1))
        result, planned = self.prepare_and_plan({root:'Configuration', **owners}, names, removed=owners)
        self.assertEqual(result['plan']['native_records'], dict(added=[], removed=[oid, stream], changed=[root]))
        self.assertEqual(result['plan']['record_outputs'][stream], sorted([WSDL, OLD_IMPORT]))
        self.assertCountEqual(planned['plan']['capture_ids'], [root, oid])

    def test_plans_extension_common_attribute_type_and_content(self):
        import configuration_export

        native_cfe = Path(__file__).with_name('fixtures')/'cfe_common_attribute_851.cfe'
        self.versioned_source()
        original_names = self.extension_names()
        self.working = self.folder/'common-attribute-xml'
        subprocess.run([EXE, 'cf', 'export', str(native_cfe), str(self.working),
                        '--platform', self.platform], check=True, capture_output=True)
        _, _, inventory, root_record = configuration_export.inventory(self.working, file_backed=True)
        root = root_record['id']
        records = {row['kind']:row for row in inventory.values()
                   if row['kind'] in ('CommonAttribute','Document','Catalog')}
        created = {row['id']:kind for kind,row in records.items()}
        attribute, doc, catalog = (records[kind]['id'] for kind in ('CommonAttribute','Document','Catalog'))
        declaration = self.working/records['CommonAttribute']['path']
        original_relations = {attribute:{root:1, doc:1}}
        result, planned = self.prepare_and_plan(
            {root:'Configuration'}, original_names, created=created, relations=original_relations)
        source = extension_image.read(self.base)
        target = extension_image.read(native_cfe)
        self.assertEqual(result['plan']['native_records'],
                         dict(added=sorted(target.records.keys()-source.records.keys()), removed=[], changed=[root]))
        self.assertEqual(planned['plan']['capture_ids'], [root])

        self.base = native_cfe
        names = self.extension_names()
        scratch = self.folder
        self.folder = scratch/'edit'
        self.folder.mkdir()
        raw = declaration.read_bytes()
        document_name = records['Document']['name'].encode()
        catalog_name = records['Catalog']['name'].encode()
        self.assertIn(b'Document.'+document_name, raw)
        scoped = re.compile(rb'<v8:Type>xs:string</v8:Type>.*?</v8:StringQualifiers>', re.S)
        target, count = scoped.subn(b'<v8:Type>cfg:CatalogRef.'+catalog_name+b'</v8:Type>', raw, count=1)
        self.assertEqual(count, 1)
        declaration.write_bytes(target.replace(b'Document.'+document_name, b'Catalog.'+catalog_name, 1))
        owners = {attribute:'CommonAttribute'}
        result, planned = self.prepare_and_plan(owners, names, incoming=original_relations,
                                                relations={attribute:{root:1, catalog:1}})
        self.assertEqual(result['plan']['native_records'], dict(added=[], removed=[], changed=[attribute]))
        self.assertEqual(planned['plan']['capture_ids'], [attribute])

        self.folder = scratch/'delete'
        self.folder.mkdir()
        declaration.unlink()
        config = self.working/'Configuration.xml'
        name = records['CommonAttribute']['name']
        registration = f'<CommonAttribute>{name}</CommonAttribute>'.encode()
        raw = config.read_bytes()
        self.assertIn(registration, raw)
        config.write_bytes(raw.replace(registration, b'', 1))
        result, planned = self.prepare_and_plan({root:'Configuration', **owners}, names,
                                                removed=owners, incoming=original_relations)
        self.assertEqual(result['plan']['native_records'], dict(added=[], removed=[attribute], changed=[root]))
        self.assertCountEqual(planned['plan']['capture_ids'], [root, attribute])

    def test_plans_adopted_common_attribute_type_and_control(self):
        from agent_cli import CLIError
        import configuration_export
        import extension_adopted_type
        import metadata_type_references
        from external_data import VersionIndex,iter_native
        from native_object_reader import declaration_type_pattern
        from native_storage_file import FileStorage

        work=self.folder
        fixtures=Path(__file__).with_name('fixtures')
        empty=fixtures/'cfe_adopted_catalog_and_renamed_document_851.cfe'
        plain,controlled,reference=(fixtures/f'cfe_adopted_common_attribute_{case}_851.cfe'
                                    for case in ('plain','controlled','reference'))
        root=extension_image.read(empty).manifest.root_id
        oid='e162d7bc-2a3a-46a1-a39b-e3b9abcea014'
        doc='510a9dc5-dedc-4707-8baa-fa24893395c3'
        binding='e3b18ac0-ea72-4dc7-bd3c-745e1fb7ccaf'
        name='FixtureShared'
        root_owner={root:'Configuration'}
        attribute={oid:'CommonAttribute'}

        def case(label, base, target):
            self.folder=work/label
            self.folder.mkdir()
            self.base=base
            self.working=self.folder/'export'
            options=dict(backend='ibcmd',executable=EXE,base_cf=str(base))
            with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                extension_preparation.reverse_export(compiler,target,self.platform,self.working)
            return self.extension_names()

        cases=(('adopt',empty,plain,plain),('adopt-expanded',empty,reference,reference),
               ('control-xml',plain,controlled,None),('extend',plain,reference,reference),
               ('extend-xml',plain,reference,None),('extend-with-comment',plain,reference,None),('clear',reference,plain,plain),
               ('clear-xml',reference,plain,None),('mixed',reference,plain,None))
        observed_bodies={}
        for label,base,target,resource in cases:
            with self.subTest(route=label):
                names=case(label,base,target)
                _,_,inventory,_=configuration_export.inventory(self.working,file_backed=True)
                doc_type=compiled_graph.generated_type_aliases(inventory[doc])['cfg:DocumentRef.CRSAPI_RenamedBaseDocument']
                created=base==empty
                owners=root_owner if created else attribute
                if label in ('mixed','extend-with-comment'):
                    path='Configuration.xml' if label=='mixed' else inventory[oid]['path']
                    declaration=self.working/path
                    raw=declaration.read_bytes()
                    modified,count=re.subn(rb'<Comment(?:/>|>.*?</Comment>)',
                                           b'<Comment>CRS common attribute update</Comment>',raw,count=1,flags=re.S)
                    self.assertEqual(count,1)
                    declaration.write_bytes(modified)
                    if label=='mixed':
                        owners=root_owner|attribute
                incoming={oid:{doc:0}} if base==reference else None
                relations={root:1,**({doc:0} if target==reference else {})}
                result,planned=self.prepare_and_plan(
                    owners,names,created=attribute if created else (),resource_cf=resource,incoming=incoming,
                    relations={oid:relations})
                self.assertEqual(result['plan']['native_records'],dict(
                    added=[oid] if created else [],removed=[],changed=sorted(owners)))
                self.assertCountEqual(planned['plan']['capture_ids'],owners)
                storage=VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                (_,_,body,_),=iter_native(storage,{oid},partial_externals=True)
                docs=native.Parser(native.inflate(body).decode('utf-8-sig')).documents()
                observed_bodies[label]=native.render(docs)
                common=compiled_graph.common_identity(docs,oid,name)
                if label=='extend-with-comment':
                    self.assertEqual(native.val(common[4]),'CRS common attribute update')
                state=extension_adopted_type.registration(common)
                self.assertEqual(state.binding,binding)
                pattern=state.addition
                self.assertEqual(extension_adopted_type.separation_control(docs,common),
                                 None if target==plain else 'DontUse')
                self.assertEqual(native.render(declaration_type_pattern(docs,oid,'CommonAttribute')),'{"Pattern",{"S",10,1}}')
                if target==reference:
                    self.assertEqual(metadata_type_references.type_ids(pattern),{doc_type})
                else:
                    self.assertIsNone(pattern)
        self.assertEqual(observed_bodies['extend-xml'],observed_bodies['extend'])
        self.assertEqual(observed_bodies['clear-xml'],observed_bodies['clear'])
        self.assertEqual(observed_bodies['mixed'],observed_bodies['clear'])

        image=extension_image.read(reference)
        with extension_image.open_records(reference,image) as records:
            body=records[oid]
        for violation,diagnostic in (
                ('unchecked','requires controlled DataSeparation=DontUse'),
                ('changed-base-pattern','Compiled extension body changed outside verified properties')):
            with self.subTest(violation=violation):
                docs=native.Parser(body.decode('utf-8-sig')).documents()
                if violation=='unchecked':
                    common=compiled_graph.common_identity(docs,oid,name)
                    common[:]=extension_adopted_type.without_separation_control(common)
                else:
                    declaration_type_pattern(docs,oid,'CommonAttribute')[1][1].value='11'
                invalid=work/(violation+'.cfe')
                extension_image.restore_packed(reference,image,reference,image,set(),invalid,
                    replacements={oid:native.text_bytes(docs)})
                names=case(violation,plain,invalid)
                with self.assertRaisesRegex(CLIError,diagnostic):
                    self.prepare_and_plan(attribute,names,resource_cf=invalid)
                self.assertFalse((self.folder/'prepared'/'prepared.json').exists())
                if violation=='unchecked':
                    names=case('unchecked-xml',plain,invalid)
                    with self.assertRaisesRegex(CLIError,diagnostic):
                        self.prepare_and_plan(attribute,names)
                    self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

        names=case('remove-adoption',reference,empty)|{oid:name}
        result,planned=self.prepare_and_plan(root_owner|attribute,names,removed=attribute,
                                            resource_cf=empty,incoming={oid:{doc:0}})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[oid],changed=[root]))
        self.assertCountEqual(planned['plan']['capture_ids'],root_owner|attribute)

    def test_prepares_extension_version_with_native_palette_capability(self):
        self.base=Path(__file__).with_name('fixtures')/'cfe_palette_851.cfe'
        self.working=self.folder/'palette-xml'
        before=extension_image.read(self.base)
        feature=extension_image.PALETTE_FEATURE
        self.assertEqual(before.manifest.required_features,(feature,))
        source_digest=resource_limits.file_digest(self.base)
        request=dict(compiler=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base)))
        with ibcmd_backend.Compiler(request) as compiler:
            compiler.export_extension(self.base,self.working,self.platform)
        names=self.extension_names()
        colors=list((self.working/'PaletteColors').glob('*.xml'))
        self.assertEqual(len(colors),1)
        root=self.working/'Configuration.xml'
        original=root.read_bytes()
        self.assertIn(b'<Version>1.2.3.4</Version>',original)
        root.write_bytes(original.replace(b'<Version>1.2.3.4</Version>',b'<Version>1.2.3.5</Version>',1))
        result=extension_preparation.prepare(self.request())
        self.assertEqual(result['native_records'],dict(added=[],changed=[before.manifest.root_id],removed=[]))
        after=extension_image.read(self.output)
        self.assertEqual(after.manifest.required_features,(feature,))
        self.assertEqual(extension_image.delta(before,after),result['native_records'])
        self.assertEqual(resource_limits.file_digest(self.base),source_digest)
        prepared,planned=self.prepare_and_plan({before.manifest.root_id:'Configuration'},names)
        self.assertEqual(prepared['plan']['native_records'],result['native_records'])
        self.assertEqual(planned['plan']['capture_ids'],[before.manifest.root_id])

    def test_plans_extension_palette_color_lifecycle_with_retained_style_dependency(self):
        import configuration_export
        import native_object_reader

        native_cfe=Path(__file__).with_name('fixtures')/'cfe_palette_851.cfe'
        self.base=native_cfe
        scratch=self.folder
        self.working=scratch/'palette-xml'
        request=dict(compiler=dict(backend='ibcmd',executable=EXE,base_cf=str(self.base)))
        with ibcmd_backend.Compiler(request) as compiler:
            compiler.export_extension(self.base,self.working,self.platform)
        _,_,inventory,configuration=configuration_export.inventory(self.working,file_backed=True)
        root=configuration['id']
        palette,=(oid for oid,row in inventory.items() if row['kind']=='PaletteColor')
        style,=(oid for oid,row in inventory.items() if row['kind']=='StyleItem')
        source=extension_image.read(self.base)
        links={palette:{root:1,style:0}}
        names=self.extension_names()
        color=self.working/inventory[palette]['path']
        original_color=color.read_bytes()
        registration=f"<PaletteColor>{inventory[palette]['name']}</PaletteColor>".encode()
        config=self.working/'Configuration.xml'
        original_config=config.read_bytes()
        self.assertIn(b'style:TemplateColor',original_color)
        self.assertIn(registration,original_config)

        def verify_candidate(delta,features):
            self.output=self.folder/'result.cfe'
            compiled=extension_preparation.prepare(self.request())
            self.assertEqual(compiled['native_records'],delta)
            image=extension_image.read(self.output)
            self.assertEqual(image.manifest.required_features,features)
            old=extension_image.read(self.base)
            self.assertEqual(extension_image.delta(old,image),delta)
            return image

        self.folder=scratch/'edit'
        self.folder.mkdir()
        color.write_bytes(original_color.replace(b'style:TemplateColor',b'#123456',1))
        edited=dict(added=[],removed=[],changed=[palette])
        image=verify_candidate(edited,source.manifest.required_features)
        with extension_image.open_records(self.output,image) as records:
            docs=native.Parser(records[palette].decode('utf-8-sig')).documents()
            self.assertIsNone(native_object_reader.palette_style_reference(docs))
        result,planned=self.prepare_and_plan({palette:'PaletteColor'},names,incoming=links,relations={palette:{root:1}})
        self.assertEqual(result['plan']['native_records'],edited)
        self.assertEqual(planned['plan']['capture_ids'],[palette])

        self.folder=scratch/'remove'
        self.folder.mkdir()
        color.unlink()
        config.write_bytes(original_config.replace(registration,b'',1))
        removed=dict(added=[],removed=[palette],changed=[root])
        verify_candidate(removed,())
        result,planned=self.prepare_and_plan({root:'Configuration',palette:'PaletteColor'},names,
                                             incoming=links,removed={palette:'PaletteColor'})
        self.assertEqual(result['plan']['native_records'],removed)
        self.assertCountEqual(planned['plan']['capture_ids'],[root,palette])

        self.base=self.output
        self.folder=scratch/'add'
        self.folder.mkdir()
        config.write_bytes(original_config)
        color.write_bytes(original_color)
        added=dict(added=[palette],removed=[],changed=[root])
        image=verify_candidate(added,source.manifest.required_features)
        with extension_image.open_records(self.output,image) as records:
            docs=native.Parser(records[palette].decode('utf-8-sig')).documents()
            self.assertEqual(native_object_reader.palette_style_reference(docs),style)
        result,planned=self.prepare_and_plan({root:'Configuration'},names,created={palette:'PaletteColor'},relations=links)
        self.assertEqual(result['plan']['native_records'],added)
        self.assertEqual(planned['plan']['capture_ids'],[root])

        self.base=native_cfe
        self.folder=scratch/'replace-style-item'
        self.folder.mkdir()
        attached_style,=(oid for oid,row in inventory.items() if row['kind']=='Style')
        previous,replacement=self.replace_extension_declaration_identity(self.working/inventory[style]['path'])
        self.assertEqual(previous,style)
        owners={root:'Configuration',palette:'PaletteColor',attached_style:'Style',style:'StyleItem'}
        result,planned=self.prepare_and_plan(
            owners,names,created={replacement:'StyleItem'},removed={style:'StyleItem'},
            incoming={**links,attached_style:{root:1,style:0}},
            relations={oid:{root:1,replacement:0} for oid in (palette,attached_style)})
        self.assertEqual(result['plan']['native_records'],
                         dict(added=[replacement],removed=[style],changed=sorted([root,palette,attached_style+'.0'])))
        self.assertCountEqual(planned['plan']['capture_ids'],owners)
        self.assertEqual(color.read_bytes(),original_color)

    def test_plans_extension_style_and_retains_its_native_dependencies(self):
        import configuration_export

        native_cfe = Path(__file__).with_name('fixtures')/'cfe_style_851.cfe'
        self.versioned_source()
        original_names = self.extension_names()
        self.working = self.folder/'style-xml'
        subprocess.run([EXE, 'cf', 'export', str(native_cfe), str(self.working),
                        '--platform', self.platform], check=True, capture_output=True)
        _, _, inventory, root_record = configuration_export.inventory(self.working, file_backed=True)
        root = root_record['id']
        created = {oid:row['kind'] for oid,row in inventory.items() if row['kind'] in ('Style','StyleItem')}
        style, = (oid for oid,kind in created.items() if kind=='Style')
        color, = (oid for oid,kind in created.items() if kind=='StyleItem')
        stream = style+'.0'
        relations = {style:{root:1, color:0}}
        result, planned = self.prepare_and_plan(
            {root:'Configuration'}, original_names, created=created, relations=relations)
        self.assertEqual(result['plan']['native_records'],
                         dict(added=sorted([style, stream, color]), removed=[], changed=[root]))
        self.assertEqual(planned['plan']['capture_ids'], [root])

        self.base = native_cfe
        names = self.extension_names()
        scratch = self.folder
        self.folder = scratch/'edit'
        self.folder.mkdir()
        declaration = self.working/inventory[style]['path']
        resource = declaration.with_suffix('')/'Ext/Style.xml'
        original = resource.read_bytes()
        style_reference = b'style:'+inventory[color]['name'].encode()
        self.assertIn(style_reference, original)
        resource.write_bytes(original.replace(style_reference, b'#123456', 1))
        result, planned = self.prepare_and_plan({style:'Style'}, names, incoming=relations, relations={style:{root:1}})
        self.assertEqual(result['plan']['native_records'], dict(added=[], removed=[], changed=[stream]))
        self.assertEqual(planned['plan']['capture_ids'], [style])

        self.folder = scratch/'replace'
        self.folder.mkdir()
        resource.write_bytes(original)
        color_xml = self.working/inventory[color]['path']
        original_color = color_xml.read_bytes()
        old, replacement = self.replace_extension_declaration_identity(color_xml)
        self.assertEqual(old, color)
        owners = {root:'Configuration', color:'StyleItem', style:'Style'}
        result, planned = self.prepare_and_plan(owners, names, incoming=relations,
            relations={style:{root:1, replacement:0}}, created={replacement:'StyleItem'}, removed={color:'StyleItem'})
        self.assertEqual(result['plan']['native_records'],
                         dict(added=[replacement], removed=[color], changed=sorted([root, stream])))
        self.assertCountEqual(planned['plan']['capture_ids'], owners)
        self.assertEqual(resource.read_bytes(), original)
        color_xml.write_bytes(original_color)

        self.folder = scratch/'remove'
        self.folder.mkdir()
        declaration.unlink()
        shutil.rmtree(declaration.with_suffix(''))
        config = self.working/'Configuration.xml'
        raw = config.read_bytes()
        registration = f"<Style>{inventory[style]['name']}</Style>".encode()
        self.assertIn(registration, raw)
        config.write_bytes(raw.replace(registration, b'', 1))
        result, planned = self.prepare_and_plan({root:'Configuration', style:'Style'}, names,
                                                incoming=relations, removed={style:'Style'})
        self.assertEqual(result['plan']['native_records'], dict(added=[], removed=[style, stream], changed=[root]))
        self.assertCountEqual(planned['plan']['capture_ids'], [root, style])

    def test_load_compact_extension_metadata_preserves_the_version_edit(self):
        self.use_recalculation_cfe()
        self.base = self.base.with_name('native-target.cfe')
        declaration = self.working/'Configuration.xml'
        original = declaration.read_bytes()
        self.assertIn(b'<Version/>', original)
        canonical = original.replace(b'<Version/>', b'<Version>1.2.3</Version>', 1)
        declaration.write_bytes(canonical)
        compiled = extension_preparation.prepare(self.request())
        root = extension_image.read(self.base).manifest.root_id
        self.assertEqual(compiled['native_records'], dict(added=[], removed=[], changed=[root]))

        compact, count = re.subn(rb'</Version>\r?\n[ \t]+(?=<)', b'</Version>', canonical)
        self.assertEqual(count, 1)
        declaration.write_bytes(compact)
        result, planned = self.prepare_and_plan({root: 'Configuration'}, self.extension_names())
        self.assertEqual(result['plan']['native_records'], compiled['native_records'])
        self.assertEqual(result['plan']['compiled_cfe_sha256'], compiled['output_sha256'])
        self.assertEqual(planned['plan']['configuration_version'], '1.2.3')
        self.assertEqual(declaration.read_bytes(), compact)

    def test_extension_formatting_only_returns_an_empty_plan(self):
        from unittest.mock import Mock
        import agent_preparation
        import packet_builder
        from test_extension_repository_base import archive_for_cfe
        from test_repository_cache import NEW, REPO

        self.use_recalculation_cfe()
        self.base = self.base.with_name('native-target.cfe')
        declaration = self.working/'Configuration.xml'
        compact, count = re.subn(rb'<Version/>\r?\n[ \t]+(?=<)', b'<Version/>', declaration.read_bytes())
        self.assertEqual(count, 1)
        declaration.write_bytes(compact)
        archive = self.folder/'repository-version.bin'
        archive_for_cfe(self.base, archive)
        repository = Mock()
        repository.session.platform = self.platform
        repository.session.alias = 'lab'
        repository.session.version.return_value = NEW
        repository.repository_id.return_value = REPO
        repository.version_storage.return_value = archive
        output = self.folder/'prepared'
        output.mkdir()

        with patch.object(packet_builder, 'assemble', side_effect=AssertionError('No packet for formatting')):
            result = agent_preparation.prepare_extension(
                repository, dict(base_cfe=str(self.base), directory=str(self.working),
                                 output_directory=str(output)), dict(ibcmd=EXE))
        self.assertFalse(result['has_changes'])
        self.assertIsNone(result['packet_file'])
        self.assertEqual(result['plan']['native_records'], dict(added=[], removed=[], changed=[]))
        repository.descriptions.assert_not_called()
        self.assertEqual(declaration.read_bytes(), compact)

    def test_refuses_false_no_changes_when_the_extension_version_differs(self):
        self.use_recalculation_cfe()
        self.base = self.base.with_name('native-target.cfe')
        declaration = self.working/'Configuration.xml'
        original = declaration.read_bytes()
        self.assertIn(b'<Version/>', original)
        declaration.write_bytes(original.replace(b'<Version/>', b'<Version>1.2.3</Version>', 1))
        rejected = ibcmd_backend.CompilationRejected('No changes', {'no_changes'})
        with patch.object(ibcmd_backend.Compiler, 'compile_extension', side_effect=rejected), \
                self.assertRaisesRegex(ValueError, 'CFE reverse export differs from target: Configuration.xml'):
            extension_preparation.prepare(self.request())
        self.assertFalse(self.output.exists())

    def test_plans_extension_recalculation_and_register_renames(self):
        scratch = self.folder
        owner_id = 'c8821943-def5-4b6d-a260-819260b5dad8'
        child_id = 'da257021-a623-404c-82f1-0ad88e813092'
        chart_id = '9398dee2-8f21-4e51-b5ec-7b5dbc65f35b'
        for action in ('child', 'owner', 'both-with-dimension'):
            with self.subTest(action=action):
                self.folder = scratch/action
                self.folder.mkdir()
                self.use_recalculation_cfe()
                self.base = self.base.with_name('native-target.cfe')
                declaration, = self.working.glob('CalculationRegisters/*/Recalculations/*.xml')
                register = declaration.parent.parent.with_suffix('.xml')
                names = self.extension_names()
                renames = {}
                owners = {}
                if action != 'owner':
                    declaration = self.rename_extension_declaration(register, declaration, 'RenamedRecalculation')
                    owners[child_id] = 'Recalculation'
                    renames[child_id] = declaration.stem
                if action != 'child':
                    prior = register.stem.encode()
                    register = self.rename_extension_root_declaration(register, 'RenamedCalculationRegister')
                    declaration = register.with_suffix('')/'Recalculations'/declaration.name
                    document, = self.working.glob('Documents/*.xml')
                    for path in (declaration, document):
                        path.write_bytes(path.read_bytes().replace(prior, register.stem.encode()))
                    owners[owner_id] = 'CalculationRegister'
                    renames[owner_id] = register.stem
                if action == 'both-with-dimension':
                    raw = declaration.read_bytes()
                    self.assertIn(b'<Name>KeyDimension</Name>', raw)
                    declaration.write_bytes(raw.replace(b'<Name>KeyDimension</Name>', b'<Name>RenamedDimension</Name>', 1))
                result, planned = self.prepare_and_plan(
                    owners, names, renamed=renames, incoming={owner_id: {chart_id: 0}})
                self.assertEqual(result['plan']['native_records'], dict(added=[], removed=[], changed=sorted(owners)))
                self.assertEqual({oid: row['name'] for oid, row in result['plan']['renamed_declarations'].items()}, renames)
                self.assertCountEqual(planned['plan']['capture_ids'], owners)

    def test_prepares_extension_recalculation_dimension_edits_without_replacing_module(self):
        self.use_recalculation_cfe()
        self.base = self.base.with_name('native-target.cfe')
        declaration, = self.working.glob('CalculationRegisters/*/Recalculations/*.xml')
        original = declaration.read_bytes()
        self.assertIn(b'<Name>KeyDimension</Name>', original)
        empty, count = re.subn(rb'<ChildObjects>.*?</ChildObjects>', b'<ChildObjects/>', original, flags=re.S)
        self.assertEqual(count, 1)
        owner = 'da257021-a623-404c-82f1-0ad88e813092'
        feature = '117feb05-0f71-4636-ab58-16597d7f2145'

        renamed = original.replace(b'<Name>KeyDimension</Name>', b'<Name>RenamedDimension</Name>', 1)
        scratch = self.folder
        edited_base = self.output
        for action, target, features in (('rename', renamed, [feature]), ('remove', empty, []),
                                         ('add', original, [feature])):
            with self.subTest(action=action):
                declaration.write_bytes(target)
                self.folder = scratch/action
                self.folder.mkdir()
                result, planned = self.prepare_and_plan(
                    {owner: 'Recalculation'}, self.extension_names(), features={owner: features})
                self.assertEqual(result['plan']['native_records'], dict(added=[], removed=[], changed=[owner]))
                self.assertEqual(planned['plan']['capture_ids'], [owner])
                if action == 'remove':
                    extension_preparation.prepare(self.request())
                    self.base = edited_base

    def test_prepares_linked_extension_register_and_recalculation_dimensions(self):
        import native_features

        self.use_recalculation_cfe()
        self.base = self.base.with_name('native-target.cfe')
        declaration, = self.working.glob('CalculationRegisters/*/Recalculations/*.xml')
        register_file = declaration.parent.parent.with_suffix('.xml')
        register = 'c8821943-def5-4b6d-a260-819260b5dad8'
        recalculation = 'da257021-a623-404c-82f1-0ad88e813092'
        chart = '9398dee2-8f21-4e51-b5ec-7b5dbc65f35b'
        new_register_field = '495dfba6-51b4-45e3-95b2-edca83b859be'
        new_recalculation_field = 'd567328d-26ba-4ec5-879f-b6e5f3886730'
        owners = {register: 'CalculationRegister', recalculation: 'Recalculation'}
        source_xml = declaration.read_bytes()
        for path, oid in ((register_file, new_register_field), (declaration, new_recalculation_field)):
            raw = path.read_bytes()
            match = re.search(rb'(?m)^([ \t]*)<Dimension uuid="([0-9a-f-]{36})">(?s:.*?)</Dimension>', raw)
            self.assertIsNotNone(match)
            entry = match[0].replace(match[2], oid.encode()).replace(b'KeyDimension', b'AdditionalDimension')
            end = match.end()
            newline = b'\r\n' if b'\r\n' in raw else b'\n'
            path.write_bytes(raw[:end]+newline+entry+raw[end:])
        image = extension_image.read(self.base)
        with extension_image.open_records(self.base, image) as records:
            bodies = {oid: records[oid] for oid in owners}
        features = {oid: native_features.features(native.Parser(bodies[oid].decode('utf-8-sig')).documents()[0],
                                                   extension_properties.data_layout(kind,self.platform))
                    for oid,kind in owners.items()}
        features[register].append(new_register_field)
        features[recalculation].append(new_recalculation_field)
        result, planned = self.prepare_and_plan(
            owners, self.extension_names(), incoming={register: {chart: 0}}, features=features)
        self.assertEqual(result['plan']['native_records'], dict(added=[], removed=[], changed=sorted(owners)))
        self.assertCountEqual(planned['plan']['capture_ids'], owners)

        extension_preparation.prepare(self.request())
        image = extension_image.read(self.output)
        with extension_image.open_records(self.output, image) as records:
            documents = native.Parser(records[recalculation].decode('utf-8-sig')).documents()
        layout = extension_properties.data_layout('Recalculation', self.platform)
        group = documents[0][layout['structured_collections']['Dimension']['slot']]
        group[2:] = group[2:][::-1]
        with self.assertRaisesRegex(ValueError, 'inline data order differs'):
            extension_properties.verify(source_xml, declaration.read_bytes(), bodies[recalculation],
                                        native.text_bytes(documents), recalculation, 'CRSAPI_Recalculation',
                                        'Recalculation', self.platform)

        compact_files = {}
        for path in (register_file, declaration):
            raw = path.read_bytes()
            compact, count = re.subn(rb'</Dimension>\r?\n[ \t]+(?=<Dimension uuid=)', b'</Dimension>', raw)
            self.assertEqual(count, 1)
            compact_files[path] = compact
            path.write_bytes(compact)
        compact_cfe = self.folder/'compact.cfe'
        extension_preparation.prepare(dict(self.request(), output_cfe=str(compact_cfe)))
        self.assertEqual(extension_image.delta(image, extension_image.read(compact_cfe)),
                         dict(added=[], removed=[], changed=[]))
        self.assertEqual({path: path.read_bytes() for path in compact_files}, compact_files)

    def change_existing_module_and_extension_version(self):
        key, path = next(iter(self.module.items()))
        module = self.working/path
        module.write_bytes(module.read_bytes() +
                           b'\r\n// Mixed fixture\r\n')
        config = self.working/'Configuration.xml'
        raw = config.read_bytes()
        self.assertIn(b'<Version/>', raw)
        config.write_bytes(raw.replace(b'<Version/>', b'<Version>1.2.3</Version>', 1))
        return key

    def assert_recalculation_lifecycle(self, *, mixed=False):
        import metadata_identifiers

        scratch = self.folder
        register = 'c8821943-def5-4b6d-a260-819260b5dad8'
        chart = '9398dee2-8f21-4e51-b5ec-7b5dbc65f35b'
        child = 'da257021-a623-404c-82f1-0ad88e813092'
        child_class = metadata_identifiers.class_id('Recalculation')
        child_kind = {child: 'Recalculation'}
        records = [child, child+'.0']
        for removing in (False, True):
            with self.subTest(removing=removing):
                self.folder = scratch/('remove' if removing else 'create')
                self.folder.mkdir()
                self.use_recalculation_cfe(removing=removing)
                root = extension_image.read(self.base).manifest.root_id
                names = self.extension_names()
                names.setdefault(child, 'CRSAPI_Recalculation')
                created, removed = ({}, child_kind) if removing else (child_kind, {})
                parent_relations = {root: 1, chart: 0}
                if not removing:
                    parent_relations[child] = 1
                owners = {register: 'CalculationRegister', **removed}
                changed = [register]
                if mixed:
                    module = self.change_existing_module_and_extension_version()
                    changed.extend([root, module])
                    owners.update({root: 'Configuration', module.partition('.')[0]: 'CommonModule'})
                result, planned = self.prepare_and_plan(
                    owners, names, created=created, removed=removed,
                    incoming={register: {chart: 0}}, relations={register: parent_relations, child: {register: 1}},
                    collections={register: {} if removing else {child_class: [child]}},
                )
                self.assertEqual(result['plan']['native_records'],
                                 dict(added=[] if removing else records, removed=records if removing else [],
                                      changed=sorted(changed)))
                self.assertCountEqual(planned['plan']['capture_ids'], owners)
                if mixed:
                    self.assertEqual(planned['plan']['configuration_version'], '1.2.3')

    def test_plans_extension_recalculation_and_new_root_module(self):
        self.use_recalculation_cfe()
        module_key, module_path = next(iter(self.module.items()))
        original = self.working/module_path
        definition = original.parents[1].with_suffix('.xml')
        new_id = str(uuid.uuid4())
        new_name = 'NewModuleAlongsideRecalculation'
        raw = definition.read_bytes().replace(module_key.split('.')[0].encode(), new_id.encode())
        (definition.parent/(new_name+'.xml')).write_bytes(raw.replace(definition.stem.encode(), new_name.encode()))
        imported = definition.parent/new_name/'Ext'/'Module.bsl'
        imported.parent.mkdir(parents=True)
        imported.write_bytes(original.read_bytes())
        self.register_extension_child(self.working/'Configuration.xml', 'CommonModule', new_name)

        root = extension_image.read(self.base).manifest.root_id
        register = 'c8821943-def5-4b6d-a260-819260b5dad8'
        chart = '9398dee2-8f21-4e51-b5ec-7b5dbc65f35b'
        child = 'da257021-a623-404c-82f1-0ad88e813092'
        result, planned = self.prepare_and_plan(
            {root: 'Configuration', register: 'CalculationRegister'}, self.extension_names(),
            created={child: 'Recalculation', new_id: 'CommonModule'}, incoming={register: {chart: 0}},
            relations={register: {root: 1, chart: 0, child: 1}, child: {register: 1}, new_id: {root: 1}},
            collections={register: {metadata_identifiers.class_id('Recalculation'): [child]}},
        )
        self.assertEqual(result['plan']['native_records'],
                         dict(added=sorted([child, child+'.0', new_id, new_id+'.0']), removed=[],
                              changed=sorted([root, register])))
        self.assertCountEqual(planned['plan']['capture_ids'], [root, register])

    def test_refuses_overlay_that_changes_a_compiled_recalculation_owner(self):
        from dataclasses import replace

        self.use_recalculation_cfe()
        self.change_existing_module_and_extension_version()
        read = extension_image.read
        owner = 'c8821943-def5-4b6d-a260-819260b5dad8'

        def altered(path):
            image = read(path)
            if Path(path).name == 'candidate.cfe':
                return replace(image, records={**image.records, owner: '0'*64})
            return image

        with patch.object(extension_image, 'read', side_effect=altered), \
                self.assertRaisesRegex(ValueError, 'overlap a compiled child collection'):
            extension_preparation.prepare(self.request())
        self.assertFalse(self.output.exists())

    def extension_accounting_branches_fixture(self):
        root,registers,_,targets,charts=self.extension_linked_register_fixture()
        chart=charts['ChartOfAccounts']['id']
        characteristic=charts['ChartOfCharacteristicTypes']['id']
        calculation=next(targets[key] for key,kind in registers.items() if kind=='CalculationRegister')
        owners={**registers,chart:'ChartOfAccounts',characteristic:'ChartOfCharacteristicType',calculation:'ChartOfCalculationTypes'}
        links={chart:{characteristic:0},**{key:{target:0} for key,target in targets.items()}}
        return root,owners,links

    def test_creates_linked_extension_charts_and_registers(self):
        root,owners,links=self.extension_accounting_branches_fixture()
        self.base=self.folder/'versioned.cfe'
        relations={oid:{root:1,**links.get(oid,{})} for oid in owners}
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created=owners,relations=relations)
        self.assertCountEqual(result['plan']['native_records']['added'],owners)
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def remove_extension_accounting_branches(self):
        root,owners,links=self.extension_accounting_branches_fixture()
        names=self.extension_names()
        self.working=self.folder/'before-linked-branch'
        subprocess.run([EXE,'cf','export',str(self.folder/'versioned.cfe'),str(self.working),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)
        return root,owners,links,names

    def test_removes_linked_extension_charts_and_registers(self):
        root,owners,links,names=self.remove_extension_accounting_branches()
        result,planned=self.prepare_and_plan({root:'Configuration',**owners},names,removed=owners,incoming=links)
        self.assertCountEqual(result['plan']['removed_ids'],owners)
        self.assertCountEqual(result['plan']['native_records']['removed'],owners)
        self.assertCountEqual(planned['plan']['capture_ids'],[root,*owners])

    def test_rejects_removing_extension_chart_with_retained_reference(self):
        from agent_cli import CLIError

        root,owners,links,names=self.remove_extension_accounting_branches()
        form=next(iter(self.form)).partition('.')[0]
        chart=next(oid for oid,kind in owners.items() if kind=='ChartOfAccounts')
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan({root:'Configuration',**owners},names,removed=owners,incoming={**links,form:{chart:0}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def extension_accounting_forms_fixture(self, *, existing=False):
        import configuration_export

        root,owners,links=self.extension_accounting_branches_fixture()
        owners={oid:kind for oid,kind in owners.items() if kind!='ChartOfCalculationTypes'}
        _,_,inventory,_=configuration_export.inventory(self.working,file_backed=True,
                                                        files=extension_preparation.extension_files(self.working))
        forms={}
        alternates={}
        for oid,kind in owners.items():
            path=self.working/inventory[oid]['path']
            form,declaration=self.add_owned_form(path,'AccountCard',kind=kind)
            forms[oid]=path,form,declaration
            if existing:
                alternates[oid],_=self.add_owned_form(path,'AlternateCard',kind=kind,make_default=False)
        if existing:
            seed=self.folder/'with-accounting-forms.cfe'
            extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
            self.base=seed
        return root,owners,links,forms,alternates

    def test_adds_default_forms_to_existing_extension_accounting_owners(self):
        root,owners,links,forms,_=self.extension_accounting_forms_fixture()
        added={form for _,form,_ in forms.values()}
        relations={oid:{root:1,form:1,**links.get(oid,{})} for oid,(_,form,_) in forms.items()}
        relations.update({form:{oid:1} for oid,(_,form,_) in forms.items()})
        result,planned=self.prepare_and_plan(owners,self.extension_names(),created=added,incoming=links,relations=relations)
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertCountEqual(result['plan']['native_records']['added'],added|{form+'.0' for form in added})
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_creates_linked_extension_accounting_owners_with_default_forms(self):
        root,owners,links,forms,_=self.extension_accounting_forms_fixture()
        self.base=self.folder/'versioned.cfe'
        added={form for _,form,_ in forms.values()}
        relations={oid:{root:1,form:1,**links.get(oid,{})} for oid,(_,form,_) in forms.items()}
        relations.update({form:{oid:1} for oid,(_,form,_) in forms.items()})
        # The calculation chart has no form, but the new calculation register references it.
        for targets in links.values():
            for oid in targets.keys()-owners.keys():
                relations[oid]={root:1}
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created=set(relations),relations=relations)
        self.assertCountEqual(result['plan']['native_records']['added'],set(relations)|{form+'.0' for form in added})
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def test_removes_default_forms_from_extension_accounting_owners(self):
        import native_form_roles

        root,owners,links,forms,alternates=self.extension_accounting_forms_fixture(existing=True)
        names=self.extension_names()
        relations={}
        removed={}
        retained={}
        for oid,(path,form,declaration) in forms.items():
            kind=owners[oid]
            role=next(iter(native_form_roles.profiles()[kind]['properties']))
            raw,count=re.subn(rb'(?m)^\t\t\t<Form>AccountCard</Form>\r?\n',b'',path.read_bytes(),count=1)
            self.assertEqual(count,1)
            if kind=='ChartOfCharacteristicType':
                raw=raw.replace(b'.Form.AccountCard',b'.Form.AlternateCard',1)
            else:
                raw=re.sub(f'<{role}>[^<]+</{role}>'.encode(),f'<{role}/>'.encode(),raw,count=1)
            path.write_bytes(raw)
            declaration.unlink()
            shutil.rmtree(declaration.with_suffix(''))
            removed[form]=kind+'Form'
            relations[oid]={root:1,alternates[oid]:1,**links.get(oid,{})}
            retained[alternates[oid]]=kind+'Form'
            relations[alternates[oid]]={oid:1}
        result,planned=self.prepare_and_plan({**owners,**removed,**retained},names,removed=removed,incoming=links,relations=relations,
                                             positions=dict.fromkeys(retained,0))
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertCountEqual(result['plan']['native_records']['removed'],set(removed)|{form+'.0' for form in removed})
        self.assertCountEqual(planned['plan']['capture_ids'],[*owners,*removed,*retained])

    def test_switches_extension_accounting_default_forms_without_rewriting_streams(self):
        root,owners,links,forms,alternates=self.extension_accounting_forms_fixture(existing=True)
        relations={}
        for oid,(path,form,_) in forms.items():
            raw=path.read_bytes()
            updated=raw.replace(b'.Form.AccountCard',b'.Form.AlternateCard',1)
            self.assertNotEqual(raw,updated)
            path.write_bytes(updated)
            relations[oid]={root:1,form:1,alternates[oid]:1,**links.get(oid,{})}
        result,planned=self.prepare_and_plan(owners,self.extension_names(),incoming=links,relations=relations)
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertEqual(result['plan']['native_records']['added'],[])
        self.assertEqual(result['plan']['native_records']['removed'],[])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def extension_standard_owners(self):
        import configuration_export
        from test_configuration_commit import CompleteStandaloneTests
        from test_document_collections import COLLECTIONS,add_document_attribute,reference
        from test_filter_and_external_source import declaration
        from test_web_services import register

        ordinary=CompleteStandaloneTests()
        ordinary.setUp()
        self.addCleanup(ordinary.doCleanups)
        _,_,inventory,_=configuration_export.inventory(ordinary.working)
        document,=(row for row in inventory.values() if row['kind']=='Document')
        object_ref='Document.'+document['name']
        type_xml=f'<Type><v8:Type>cfg:DocumentRef.{document["name"]}</v8:Type></Type>'
        add_document_attribute(ordinary.working/document['path'],'OriginKey',type_xml=type_xml)
        definitions={
            'DocumentJournal':(COLLECTIONS['DocumentJournal'][1],COLLECTIONS['DocumentJournal'][2].format(document=reference(object_ref))),
            'FilterCriterion':(('Manager','List'),type_xml+'<UseStandardCommands>true</UseStandardCommands>'
                '<Content>'+reference(object_ref+'.Attribute.OriginKey')+'</Content><DefaultForm/><AuxiliaryForm/>'
                '<ListPresentation/><ExtendedListPresentation/><Explanation/>'),
            'SettingsStorage':(('Manager',),'<DefaultSaveForm/><DefaultLoadForm/><AuxiliarySaveForm/><AuxiliaryLoadForm/>'),
        }
        owners={}
        for kind,(categories,properties) in definitions.items():
            name,oid='Extension'+kind,str(uuid.uuid4())
            path=Path(configuration_export.folder(kind))/(name+'.xml')
            source=ordinary.working/path
            source.parent.mkdir(exist_ok=True)
            source.write_bytes(declaration(kind,name,oid,categories,properties)[0])
            register(ordinary.working/'Configuration.xml',kind,name)
            owners[oid]=kind,path
        cf=self.folder/'canonical-owners.cf'
        target=self.folder/'canonical-owners-xml'
        subprocess.run([EXE,'cf','bootstrap',str(ordinary.working),str(cf),'--base-free','--platform',self.platform],
                       check=True,capture_output=True)
        subprocess.run([EXE,'cf','export',str(cf),str(target),'--index','--platform',self.platform],
                       check=True,capture_output=True)

        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        config=self.working/'Configuration.xml'
        document_path=self.working/document['path']
        document_path.parent.mkdir(exist_ok=True)
        document_path.write_bytes((target/document['path']).read_bytes())
        self.register_extension_child(config,'Document',document['name'])
        seed=self.folder/'with-standard-owner-dependencies.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed
        for oid,(kind,relative) in owners.items():
            path=self.working/relative
            path.parent.mkdir(exist_ok=True)
            path.write_bytes((target/relative).read_bytes())
            self.register_extension_child(config,kind,path.stem)
            owners[oid]=kind,path
        enum,path,values,_=self.add_extension_enum()
        owners[enum]='Enum',path
        links={oid:{document['id']:0} for oid,(kind,_) in owners.items() if kind in ('DocumentJournal','FilterCriterion')}
        return root,owners,links,{enum:values}

    def test_creates_extension_standard_owners_with_default_forms(self):
        root,owners,links,features=self.extension_standard_owners()
        forms={oid:self.add_owned_form(path,'DefaultCard',kind=kind)[0] for oid,(kind,path) in owners.items()}
        relations={oid:{root:1,form:1,**links.get(oid,{})} for oid,form in forms.items()}
        relations.update({form:{oid:1} for oid,form in forms.items()})
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created=relations,relations=relations,
                                             features=features)
        self.assertCountEqual(result['plan']['native_records']['added'],set(relations)|{form+'.0' for form in forms.values()})
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def test_adds_default_forms_to_existing_extension_standard_owners(self):
        root,owners,links,features=self.extension_standard_owners()
        seed=self.folder/'with-standard-owners.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed
        forms={oid:self.add_owned_form(path,'DefaultCard',kind=kind)[0] for oid,(kind,path) in owners.items()}
        relations={oid:{root:1,form:1,**links.get(oid,{})} for oid,form in forms.items()}
        relations.update({form:{oid:1} for oid,form in forms.items()})
        result,planned=self.prepare_and_plan({oid:kind for oid,(kind,_) in owners.items()},self.extension_names(),
            created=forms.values(),incoming=links,relations=relations,features=features)
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertCountEqual(result['plan']['native_records']['added'],set(forms.values())|{form+'.0' for form in forms.values()})
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def extension_standard_owners_with_forms(self):
        root,owners,links,features=self.extension_standard_owners()
        forms={}
        for oid,(kind,path) in owners.items():
            form,declaration=self.add_owned_form(path,'DefaultCard',kind=kind)
            alternate,_=self.add_owned_form(path,'AlternateCard',kind=kind,make_default=False)
            forms[oid]=form,alternate,declaration
        seed=self.folder/'with-standard-owner-forms.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed
        return root,owners,links,features,forms

    def test_switches_extension_standard_owner_forms_and_keeps_native_links(self):
        root,owners,links,features,forms=self.extension_standard_owners_with_forms()
        for oid,(kind,path) in owners.items():
            raw=path.read_bytes()
            updated=raw.replace(b'.Form.DefaultCard',b'.Form.AlternateCard',1)
            self.assertNotEqual(updated,raw)
            if kind=='Enum':
                value=str(uuid.uuid4())
                entry=re.search(rb'(?ms)^\t\t\t<EnumValue uuid="[^\"]+">.*?^\t\t\t</EnumValue>\r?\n',raw)[0]
                entry=entry.replace(features[oid][0].encode(),value.encode()).replace(b'<Name>Opened</Name>',b'<Name>Archived</Name>')
                registration=b'\t\t\t<Form>DefaultCard</Form>'
                self.assertIn(registration,updated)
                updated=updated.replace(registration,entry+registration,1)
                features[oid]=[*features[oid],value]
            path.write_bytes(updated)
        relations={oid:{root:1,form:1,alternate:1,**links.get(oid,{})} for oid,(form,alternate,_) in forms.items()}
        result,planned=self.prepare_and_plan({oid:kind for oid,(kind,_) in owners.items()},self.extension_names(),
                                             incoming=links,relations=relations,features=features)
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertEqual(result['plan']['native_records']['added'],[])
        self.assertEqual(result['plan']['native_records']['removed'],[])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_removes_extension_standard_owner_forms_and_keeps_alternate_forms(self):
        root,owners,links,features,forms=self.extension_standard_owners_with_forms()
        names=self.extension_names()
        graph={}
        relations={}
        removed=set()
        retained=set()
        for oid,(kind,path) in owners.items():
            form,alternate,declaration=forms[oid]
            raw,count=re.subn(rb'(?m)^\t\t\t<Form>DefaultCard</Form>\r?\n',b'',path.read_bytes(),count=1)
            self.assertEqual(count,1)
            updated=raw.replace(b'.Form.DefaultCard',b'.Form.AlternateCard',1)
            self.assertNotEqual(updated,raw)
            path.write_bytes(updated)
            declaration.unlink()
            shutil.rmtree(declaration.with_suffix(''))
            graph.update({oid:kind,form:kind+'Form',alternate:kind+'Form'})
            relations.update({oid:{root:1,alternate:1,**links.get(oid,{})},alternate:{oid:1}})
            removed.add(form)
            retained.add(alternate)
        result,planned=self.prepare_and_plan(graph,names,removed=removed,incoming=links,relations=relations,
                                             features=features,positions=dict.fromkeys(retained,0))
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertCountEqual(result['plan']['native_records']['removed'],removed|{form+'.0' for form in removed})
        self.assertCountEqual(planned['plan']['capture_ids'],graph)

    def remove_extension_standard_owners(self):
        root,owners,links,_=self.extension_standard_owners()
        forms={oid:self.add_owned_form(path,'DefaultCard',kind=kind)[0] for oid,(kind,path) in owners.items()}
        seed=self.folder/'with-standard-owner-forms.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed
        names=self.extension_names()
        removed={}
        for oid,(kind,path) in owners.items():
            self.remove_extension_root_declaration(kind,path)
            shutil.rmtree(path.with_suffix(''))
            removed.update({oid:kind,forms[oid]:kind+'Form'})
        return root,removed,links,names,forms

    def test_removes_extension_standard_owners_and_their_forms(self):
        root,removed,links,names,forms=self.remove_extension_standard_owners()
        result,planned=self.prepare_and_plan({root:'Configuration',**removed},names,removed=removed,incoming=links)
        self.assertCountEqual(result['plan']['removed_ids'],removed)
        self.assertCountEqual(result['plan']['native_records']['removed'],set(removed)|{form+'.0' for form in forms.values()})
        self.assertCountEqual(planned['plan']['capture_ids'],[root,*removed])

    def test_rejects_removing_extension_settings_storage_with_retained_report_link(self):
        import configuration_export
        from agent_cli import CLIError

        root,removed,links,names,_=self.remove_extension_standard_owners()
        _,_,inventory,_=configuration_export.inventory(self.working,file_backed=True,
                                                        files=extension_preparation.extension_files(self.working))
        report=next(row['id'] for row in inventory.values() if row['kind']=='Report')
        storage=next(oid for oid,kind in removed.items() if kind=='SettingsStorage')
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan({root:'Configuration',**removed},names,removed=removed,incoming={**links,report:{storage:0}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def retarget_extension_standard_owner_references(self):
        import configuration_export

        root,owners,links,_,forms=self.extension_standard_owners_with_forms()
        _,_,inventory,_=configuration_export.inventory(self.working,file_backed=True,
                                                        files=extension_preparation.extension_files(self.working))
        document,=(row for row in inventory.values() if row['kind']=='Document')
        alternate_id,alternate_name=str(uuid.uuid4()),'AlternateSourceDocument'
        source=(self.working/document['path']).read_bytes()
        alternate=source.replace(document['id'].encode(),alternate_id.encode()).replace(document['name'].encode(),alternate_name.encode())
        for identity in set(re.findall(rb'(?:uuid="|<xr:(?:TypeId|ValueId)>)([a-f0-9-]{36})',alternate))-{alternate_id.encode()}:
            alternate=alternate.replace(identity,str(uuid.uuid4()).encode())
        (self.working/'Documents'/(alternate_name+'.xml')).write_bytes(alternate)
        self.register_extension_child(self.working/'Configuration.xml','Document',alternate_name)
        seed=self.folder/'with-alternate-source.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed

        retargeted={oid:kind for oid,(kind,_) in owners.items() if kind in ('DocumentJournal','FilterCriterion')}
        enum=next(oid for oid,(kind,_) in owners.items() if kind=='Enum')
        relations={}
        for oid,kind in retargeted.items():
            _,path=owners[oid]
            raw=path.read_bytes()
            updated=raw.replace(document['name'].encode(),alternate_name.encode())
            self.assertNotEqual(updated,raw)
            if kind=='FilterCriterion':
                updated=updated.replace(b'.Form.DefaultCard',b'.Form.AlternateCard',1)
            path.write_bytes(updated)
            form,alternate_form,_=forms[oid]
            links[oid][enum]=0
            relations[oid]={root:1,form:1,alternate_form:1,alternate_id:0,enum:0}
        return retargeted,links,relations,document['id'],owners

    def test_retargets_extension_journal_and_criterion_references_with_default_form(self):
        owners,links,relations,_,_=self.retarget_extension_standard_owner_references()
        result,planned=self.prepare_and_plan(owners,self.extension_names(),incoming=links,relations=relations)
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertEqual(result['plan']['native_records']['added'],[])
        self.assertEqual(result['plan']['native_records']['removed'],[])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_retargets_extension_criterion_and_journal_on_same_name_document_replacement(self):
        root,owners,links,_=self.extension_standard_owners()
        source=self.folder/'with-extension-criterion-source.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base=source
        names=self.extension_names()
        journal=next(oid for oid,(kind,_) in owners.items() if kind=='DocumentJournal')
        criterion=next(oid for oid,(kind,_) in owners.items() if kind=='FilterCriterion')
        old,=links[criterion]
        declaration=self.working/'Documents'/(names[old]+'.xml')
        _,new=self.renew_extension_owner_identity(declaration)
        names[new]=names[old]
        unchanged={oid:owners[oid][1].read_bytes() for oid in (journal,criterion)}
        kinds={root:'Configuration',old:'Document',journal:'DocumentJournal',criterion:'FilterCriterion'}
        result,_=self.prepare_and_plan(kinds,names,created={new},removed={old},
            incoming={oid:{root:1,**row} for oid,row in links.items()},
            relations={new:{root:1},journal:{root:1,new:0},criterion:{root:1,new:0}})
        self.assertEqual(result['plan']['recompiled_reference_bodies'],sorted((journal,criterion)))
        self.assertEqual(result['plan']['retargeted_body_fields'],{journal:['RegisteredDocuments'],criterion:['Content','Type']})
        self.assertCountEqual(result['plan']['native_records']['changed'],[root,journal,criterion])
        self.assertEqual({oid:owners[oid][1].read_bytes() for oid in (journal,criterion)},unchanged)

    def test_rejects_extension_declaration_retargeting_with_wrong_source_flag(self):
        from agent_cli import CLIError

        owners,links,_,source,_=self.retarget_extension_standard_owner_references()
        journal=next(oid for oid,kind in owners.items() if kind=='DocumentJournal')
        links[journal][source]=1
        with self.assertRaisesRegex(CLIError,'reference flags differ from their verified source'):
            self.prepare_and_plan(owners,self.extension_names(),incoming=links)
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def test_rejects_extension_criterion_retargeting_to_missing_field(self):
        from agent_cli import CLIError

        owners,links,_,_,records=self.retarget_extension_standard_owner_references()
        criterion=next(oid for oid,kind in owners.items() if kind=='FilterCriterion')
        _,path=records[criterion]
        raw=path.read_bytes()
        updated=raw.replace(b'.Attribute.OriginKey',b'.Attribute.MissingField')
        self.assertNotEqual(updated,raw)
        path.write_bytes(updated)
        with self.assertRaisesRegex(CLIError,'MissingField|does not export back|differs'):
            self.prepare_and_plan(owners,self.extension_names(),incoming=links)
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def extension_document_collections_fixture(self, *, existing=False):
        import configuration_export
        from test_configuration_commit import CompleteStandaloneTests
        from test_document_collections import COLLECTIONS,SEQUENCE_MODULE,add_document_attribute,reference,write_collection
        from test_web_services import register

        root,owners,links,_=self.extension_standard_owners()
        journal=next(oid for oid,(kind,_) in owners.items() if kind=='DocumentJournal')
        journal_path=owners[journal][1]
        document,=links[journal]
        _,_,inventory,_=configuration_export.inventory(self.working,file_backed=True,
                                                        files=extension_preparation.extension_files(self.working))
        doc=inventory[document]
        doc_ref='Document.'+doc['name']
        reference_type=f'<Type><v8:Type>cfg:DocumentRef.{doc["name"]}</v8:Type></Type>'

        ordinary=CompleteStandaloneTests()
        ordinary.setUp()
        self.addCleanup(ordinary.doCleanups)
        (ordinary.working/doc['path']).write_bytes((self.working/doc['path']).read_bytes())
        add_document_attribute(ordinary.working/doc['path'],'AlternateKey',type_xml=reference_type)
        journal_relative=journal_path.relative_to(self.working)
        journal_input=ordinary.working/journal_relative
        journal_input.parent.mkdir(exist_ok=True)
        column=str(uuid.uuid4())
        child=(f'<Column uuid="{column}"><Properties><Name>Origin</Name><Synonym/><Comment/>'
               f'<Indexing>DontIndex</Indexing><References>{reference(doc_ref+".Attribute.OriginKey")}'
               '</References></Properties></Column>')
        raw=journal_path.read_bytes()
        self.assertIn(b'<ChildObjects/>',raw)
        journal_input.write_bytes(raw.replace(b'<ChildObjects/>',f'<ChildObjects>{child}</ChildObjects>'.encode(),1))
        register(ordinary.working/'Configuration.xml','DocumentJournal',journal_path.stem)

        sequence=str(uuid.uuid4())
        sequence_relative=Path('Sequences/ExtensionSequence.xml')
        sequence_path=self.working/sequence_relative
        child_kind,categories,properties,child_properties,_=COLLECTIONS['Sequence']
        dimension=write_collection(ordinary.working/sequence_relative,sequence,'Sequence',child_kind,categories,
            properties.format(document=reference(doc_ref)),
            child_properties.format(type=reference_type,field=reference(doc_ref+'.Attribute.OriginKey')),module_path=SEQUENCE_MODULE)
        register(ordinary.working/'Configuration.xml','Sequence',sequence_path.stem)
        cf=self.folder/'document-inline.cf'
        target=self.folder/'document-inline-xml'
        subprocess.run([EXE,'cf','bootstrap',str(ordinary.working),str(cf),'--base-free','--platform',self.platform],
                       check=True,capture_output=True)
        subprocess.run([EXE,'cf','export',str(cf),str(target),'--index','--platform',self.platform],check=True,capture_output=True)
        (self.working/doc['path']).write_bytes((target/doc['path']).read_bytes())
        seed=self.folder/'with-document-collections.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed
        journal_path.write_bytes((target/journal_relative).read_bytes())
        sequence_path.parent.mkdir(exist_ok=True)
        sequence_path.write_bytes((target/sequence_relative).read_bytes())
        shutil.copytree((target/sequence_relative).with_suffix(''),sequence_path.with_suffix(''))
        self.register_extension_child(self.working/'Configuration.xml','Sequence',sequence_path.stem)
        if existing:
            compiled=self.folder/'with-document-inline-fields.cfe'
            extension_preparation.prepare(dict(self.request(),output_cfe=str(compiled)))
            self.base=compiled
        return root,document,(journal,column,journal_path),(sequence,dimension,sequence_path)

    def test_adds_extension_journal_column_and_creates_sequence_with_dimension(self):
        import native_streams

        root,document,(journal,column,_),(sequence,dimension,_)=self.extension_document_collections_fixture()
        relations={journal:{root:1,document:0},sequence:{root:1,document:0}}
        result,planned=self.prepare_and_plan({root:'Configuration',journal:'DocumentJournal'},self.extension_names(),
            created={sequence},incoming={journal:{document:0}},relations=relations,features={journal:[column],sequence:[dimension]})
        sequence_slot,=native_streams.routes('Sequence')
        self.assertCountEqual(result['plan']['native_records']['added'],[sequence,sequence+sequence_slot])
        self.assertCountEqual(result['plan']['native_records']['changed'],[root,journal])
        self.assertCountEqual(planned['plan']['capture_ids'],[root,journal])

    def remove_extension_journal_column(self,journal_path,column):
        raw,count=re.subn(rb'(?ms)^\t\t\t<Column uuid="'+column.encode()+rb'">.*?^\t\t\t</Column>\r?\n',b'',journal_path.read_bytes())
        self.assertEqual(count,1)
        journal_path.write_bytes(re.sub(rb'<ChildObjects>\s*</ChildObjects>',b'<ChildObjects/>',raw))

    def test_edits_extension_sequence_mapping_and_removes_journal_column(self):
        root,document,(journal,column,journal_path),(sequence,dimension,sequence_path)=self.extension_document_collections_fixture(existing=True)
        self.remove_extension_journal_column(journal_path,column)
        before=sequence_path.read_bytes()
        after=before.replace(b'.Attribute.OriginKey',b'.Attribute.AlternateKey',1)
        self.assertNotEqual(before,after)
        sequence_path.write_bytes(after)
        incoming={journal:{document:0},sequence:{document:0}}
        relations={oid:{root:1,**row} for oid,row in incoming.items()}
        result,planned=self.prepare_and_plan({journal:'DocumentJournal',sequence:'Sequence'},self.extension_names(),
            incoming=incoming,relations=relations,features={journal:[],sequence:[dimension]})
        self.assertCountEqual(result['plan']['native_records']['changed'],[journal,sequence])
        self.assertEqual(result['plan']['native_records']['removed'],[])
        self.assertCountEqual(planned['plan']['capture_ids'],[journal,sequence])

    def test_rejects_removing_extension_journal_column_with_retained_reference(self):
        from agent_cli import CLIError

        _,document,(journal,column,path),_=self.extension_document_collections_fixture(existing=True)
        form=next(iter(self.form)).partition('.')[0]
        self.remove_extension_journal_column(path,column)
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan({journal:'DocumentJournal'},self.extension_names(),incoming={journal:{document:0},form:{column:0}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def test_replaces_extension_sequence_dimension_without_rewriting_module(self):
        root,document,_,(sequence,dimension,path)=self.extension_document_collections_fixture(existing=True)
        added=str(uuid.uuid4())
        before=path.read_bytes()
        after=before.replace(dimension.encode(),added.encode(),1).replace(b'<Name>Key</Name>',b'<Name>Alternate</Name>',1)
        after=after.replace(b'.Attribute.OriginKey',b'.Attribute.AlternateKey',1)
        self.assertNotEqual(before,after)
        path.write_bytes(after)
        result,planned=self.prepare_and_plan({sequence:'Sequence'},self.extension_names(),incoming={sequence:{document:0}},
            relations={sequence:{root:1,document:0}},features={sequence:[added]})
        self.assertEqual(result['plan']['native_records']['changed'],[sequence])
        self.assertEqual(result['plan']['native_records']['added'],[])
        self.assertEqual(result['plan']['native_records']['removed'],[])
        self.assertEqual(planned['plan']['capture_ids'],[sequence])

    def remove_extension_sequence(self):
        root,document,_,(sequence,_,path)=self.extension_document_collections_fixture(existing=True)
        names=self.extension_names()
        self.remove_extension_root_declaration('Sequence',path)
        shutil.rmtree(path.with_suffix(''))
        return root,document,sequence,names

    def test_removes_extension_sequence_with_dimension_and_record_set_module(self):
        import native_streams

        root,document,sequence,names=self.remove_extension_sequence()
        result,planned=self.prepare_and_plan({root:'Configuration',sequence:'Sequence'},names,removed={sequence},
                                             incoming={sequence:{document:0}})
        sequence_slot,=native_streams.routes('Sequence')
        self.assertCountEqual(result['plan']['native_records']['removed'],[sequence,sequence+sequence_slot])
        self.assertCountEqual(planned['plan']['capture_ids'],[root,sequence])

    def test_rejects_removing_extension_sequence_with_retained_reference(self):
        from agent_cli import CLIError

        root,document,sequence,names=self.remove_extension_sequence()
        form=next(iter(self.form)).partition('.')[0]
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan({root:'Configuration',sequence:'Sequence'},names,removed={sequence},
                                  incoming={sequence:{document:0},form:{sequence:0}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def extension_numbering_fixture(self, *, existing=False):
        import configuration_export as export
        from test_configuration_commit import CompleteStandaloneTests
        from test_web_services import register

        root,branches=self.add_catalog_and_document(form_kinds=())
        document,_,definition=branches['Document']
        relative=definition.relative_to(self.working)
        seeded=self.folder/'with-numbered-document.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base=seeded
        self.working=self.folder/'with-numbered-document-xml'
        subprocess.run([EXE,'cf','export',str(self.base),str(self.working),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)

        ordinary=CompleteStandaloneTests()
        ordinary.setUp()
        self.addCleanup(ordinary.doCleanups)
        settings={
            'Language':{'LanguageCode':'es'},
            'DocumentNumerator':{'NumberType':'String','NumberLength':'9','NumberAllowedLength':'Variable',
                                 'NumberPeriodicity':'Nonperiodical','CheckUnique':'true'},
        }
        config=self.working/'Configuration.xml'
        document_path=self.working/relative
        original_root,original_document=config.read_bytes(),document_path.read_bytes()
        q=export.Q
        created={}
        for kind,properties in settings.items():
            name='CRSExtension'+kind
            oid=str(uuid.uuid4())
            wrapper=ET.Element(q+'MetaDataObject',{'version':'2.21'})
            row=ET.SubElement(wrapper,q+kind,{'uuid':oid})
            fields=ET.SubElement(row,q+'Properties')
            for name_field,value in [('Name',name),('Synonym',None),('Comment',None),*properties.items()]:
                ET.SubElement(fields,q+name_field).text=value
            path=Path(export.folder(kind))/(name+'.xml')
            destination=ordinary.working/path
            destination.parent.mkdir(exist_ok=True)
            destination.write_bytes(ET.tostring(wrapper,encoding='utf-8'))
            register(ordinary.working/'Configuration.xml',kind,name)
            self.register_extension_child(config,kind,name)
            created[kind]=oid,self.working/path
        source,dump=self.folder/'canonical-numbering.cf',self.folder/'canonical-numbering'
        subprocess.run([EXE,'cf','bootstrap',str(ordinary.working),str(source),'--base-free','--platform',self.platform],
                       check=True,capture_output=True)
        subprocess.run([EXE,'cf','export',str(source),str(dump),'--index','--platform',self.platform],
                       check=True,capture_output=True)
        for _,path in created.values():
            path.parent.mkdir(exist_ok=True)
            path.write_bytes((dump/path.relative_to(self.working)).read_bytes())

        edited,count=re.subn(rb'<DefaultLanguage>[^<]+</DefaultLanguage>',
                            b'<DefaultLanguage>Language.CRSExtensionLanguage</DefaultLanguage>',config.read_bytes(),count=1)
        self.assertEqual(count,1)
        config.write_bytes(edited)
        self.assertIn(b'<Numerator/>',original_document)
        document_path.write_bytes(original_document.replace(
            b'<Numerator/>',b'<Numerator>DocumentNumerator.CRSExtensionDocumentNumerator</Numerator>',1))
        if existing:
            linked=self.folder/'with-language-and-numerator.cfe'
            extension_preparation.prepare(dict(self.request(),output_cfe=str(linked)))
            self.base=linked
        return root,document,created,{config:original_root,document_path:original_document}

    def test_creates_extension_language_and_numerator_with_assignments(self):
        root,document,created,_=self.extension_numbering_fixture()
        language,numerator=(created[kind][0] for kind in ('Language','DocumentNumerator'))
        config=self.working/'Configuration.xml'
        raw=config.read_bytes()
        self.assertIn(b'<Version>1.2.3.4</Version>',raw)
        config.write_bytes(raw.replace(b'<Version>1.2.3.4</Version>',b'<Version>1.2.3.5</Version>',1))
        owner_kinds={root:'Configuration',document:'Document'}
        result,planned=self.prepare_and_plan(owner_kinds,self.extension_names(),created={language,numerator},
                                            relations={root:{language:0},document:{root:1,numerator:0}})
        self.assertCountEqual(result['plan']['native_records']['added'],[language,numerator])
        self.assertCountEqual(result['plan']['native_records']['changed'],owner_kinds)
        self.assertEqual(result['plan']['configuration_version'],'1.2.3.5')
        self.assertCountEqual(planned['plan']['capture_ids'],owner_kinds)

    def test_edits_extension_language_and_numerator_without_rewriting_their_consumers(self):
        _,_,created,_=self.extension_numbering_fixture(existing=True)
        language,language_path=created['Language']
        numerator,numerator_path=created['DocumentNumerator']
        language_path.write_bytes(language_path.read_bytes().replace(b'<LanguageCode>es',b'<LanguageCode>pt',1))
        raw=numerator_path.read_bytes()
        for old,new in (('NumberType>String','NumberType>Number'),('NumberLength>9','NumberLength>12'),('CheckUnique>true','CheckUnique>false'),
                        ('NumberAllowedLength>Variable','NumberAllowedLength>Fixed'),
                        ('NumberPeriodicity>Nonperiodical','NumberPeriodicity>Year')):
            self.assertIn(old.encode(),raw)
            raw=raw.replace(old.encode(),new.encode(),1)
        numerator_path.write_bytes(raw)
        owners={language:'Language',numerator:'DocumentNumerators'}
        result,planned=self.prepare_and_plan(owners,self.extension_names())
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_edits_extension_language_at_its_registered_position_after_reorder(self):
        import commit_artifacts
        import native_collections

        root, _, created, _ = self.extension_numbering_fixture(existing=True)
        language, path = created['Language']
        with extension_image.open_records(self.base, extension_image.read(self.base)) as original:
            _, groups, _ = native_collections.groups(original[root], root, 'Configuration', self.platform,
                                                       include_extension=True)
        order = groups[metadata_identifiers.class_id('Language')]
        self.assertEqual(len(order), 2)
        position = order.index(language)
        path.write_bytes(path.read_bytes().replace(b'<LanguageCode>es', b'<LanguageCode>pt', 1))

        result, planned = self.prepare_and_plan(
            {language:'Language'}, self.extension_names(), positions={language:position},
            source_positions={language:1-position})
        self.assertEqual(result['plan']['native_records']['changed'], [language])
        self.assertEqual(planned['plan']['capture_ids'], [language])
        self.assertEqual(planned['plan']['changes'][0]['pos'], position)
        artifact = commit_artifacts.artifact(self.folder/'prepared')
        source, = artifact['sources']
        proof, = artifact['packet']['verification']
        self.assertEqual((source['id'], source['pos']), (language, 1-position))
        self.assertEqual((proof['id'], proof['position']), (language, position))

    def assert_extension_language_reorder(self, *, edit_language=None, stale_positions=False):
        import external_data
        import native_collections
        from native_storage_file import FileStorage

        root,_,created,_=self.extension_numbering_fixture(existing=True)
        language,path=created['Language']
        self.working=self.folder/'language-permutation-xml'
        subprocess.run([EXE,'cf','export',str(self.base),str(self.working),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)
        cls=metadata_identifiers.class_id('Language')
        with extension_image.open_records(self.base,extension_image.read(self.base)) as original:
            source=original[root]
        old_text,old_groups,old_nodes=native_collections.groups(source,root,'Configuration',self.platform,
                                                              include_extension=True)
        original_order=old_groups[cls]
        self.assertEqual(len(original_order),2)
        order=list(reversed(original_order))
        config=self.working/'Configuration.xml'
        raw=config.read_bytes()
        left,right=re.finditer(rb'(?m)^\t\t\t<Language>[^<]+</Language>\r?\n',raw)
        self.assertEqual(left.end(),right.start())
        config.write_bytes(raw[:left.start()]+right[0]+left[0]+raw[right.end():])
        changed=[root]
        preserved=set(order)
        if edit_language:
            declaration=self.working/'Languages'/path.name
            raw=declaration.read_bytes()
            if edit_language=='Synonym':
                previous=b'<Synonym/>'
                target=(b'<Synonym>\n\t\t\t\t<v8:item>\n\t\t\t\t\t<v8:lang>es</v8:lang>'
                        b'\n\t\t\t\t\t<v8:content>Lab Spanish</v8:content>\n\t\t\t\t</v8:item>\n\t\t\t</Synonym>')
                if b'\r\n' in raw:
                    target=target.replace(b'\n',b'\r\n')
            else:
                previous,target=b'<LanguageCode>es',b'<LanguageCode>pt'
            self.assertIn(previous,raw)
            declaration.write_bytes(raw.replace(previous,target,1))
            preserved.remove(language)
            changed.append(language)
        expected_positions={oid:position for position,oid in enumerate(order)}
        owner_kinds={root:'Configuration',**dict.fromkeys(order,'Language')}
        final_groups={kind:members for kind,members in old_groups.items() if members}
        final_groups[cls]=order
        result,planned=self.prepare_and_plan(owner_kinds,self.extension_names(),positions=expected_positions,
            relations={root:{language:0}},incoming={root:{language:0}},collections={root:final_groups},
            requested_only=preserved,source_positions=expected_positions if stale_positions else None)
        self.assertEqual(set(result['plan']['changed_ids']),set(changed))
        self.assertCountEqual(result['plan']['native_records']['changed'],changed)
        self.assertFalse(result['plan']['native_records']['added'] or result['plan']['native_records']['removed'])
        descriptors=planned['plan']['changes']+planned['plan']['requested_only_languages']
        self.assertEqual({row['id']:row['pos'] for row in descriptors if row['id'] in order},expected_positions)
        storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,packed,_),=external_data.iter_native(storage,{root},stream_filter=lambda *_:False)
        new_text,new_groups,new_nodes=native_collections.groups(native.inflate(packed),root,'Configuration',self.platform,
                                                              include_extension=True)
        self.assertEqual(new_groups,{**old_groups,cls:order})
        self.assertEqual((new_text[:new_nodes[cls].start],new_text[new_nodes[cls].end:]),
                         (old_text[:old_nodes[cls].start],old_text[old_nodes[cls].end:]))

    def test_reorders_extension_languages_preserving_bodies_and_versions(self):
        self.assert_extension_language_reorder()

    def test_reorders_extension_languages_and_versions_only_the_edited_language(self):
        self.assert_extension_language_reorder(edit_language='LanguageCode')

    def test_reorders_extension_languages_and_changes_one_synonym(self):
        self.assert_extension_language_reorder(edit_language='Synonym')

    def test_reorders_extension_languages_after_a_requested_only_change(self):
        self.assert_extension_language_reorder(stale_positions=True)

    def test_replaces_extension_language_after_a_requested_only_reorder(self):
        import external_data
        import native_collections
        from native_storage_file import FileStorage

        root, _, _, _ = self.extension_numbering_fixture(existing=True)
        self.working = self.folder/'language-replacement-xml'
        subprocess.run([EXE, 'cf', 'export', str(self.base), str(self.working), '--platform', self.platform, '--index'],
                       check=True, capture_output=True)
        names = self.extension_names()
        ids = {name: oid for oid, name in names.items()}
        config = self.working/'Configuration.xml'
        raw = config.read_bytes()
        left, right = re.finditer(rb'(?m)^\t\t\t<Language>([^<]+)</Language>\r?\n', raw)
        self.assertEqual(left.end(), right.start())
        retained, removed = (ids[entry[1].decode()] for entry in (left, right))
        default = ids[re.search(rb'<DefaultLanguage>Language\.([^<]+)</DefaultLanguage>', raw)[1].decode()]
        created = str(uuid.uuid4())
        replacement = 'CRSReplacementLanguage'
        row = right[0].replace(right[1], replacement.encode())
        target = raw[:left.start()]+row+left[0]+raw[right.end():]
        target = re.sub(rb'<DefaultLanguage>Language\.[^<]+</DefaultLanguage>',
                        f'<DefaultLanguage>Language.{names[retained]}</DefaultLanguage>'.encode(), target, count=1)
        config.write_bytes(target)
        retired_file = self.working/'Languages'/(names[removed]+'.xml')
        new_file = retired_file.with_name(replacement+'.xml')
        new_file.write_bytes(retired_file.read_bytes().replace(removed.encode(), created.encode(), 1)
                             .replace(f'<Name>{names[removed]}</Name>'.encode(),
                                      f'<Name>{replacement}</Name>'.encode(), 1))
        retired_file.unlink()

        owners = {root:'Configuration', retained:'Language', removed:'Language'}
        result, planned = self.prepare_and_plan(
            owners, names, created={created}, removed={removed}, requested_only={retained},
            positions={retained:1}, source_positions={retained:1},
            incoming={root:{default:0}}, relations={root:{retained:0}})
        self.assertEqual(result['plan']['native_records']['changed'], [root])
        self.assertCountEqual(result['plan']['native_records']['added'], [created])
        self.assertCountEqual(result['plan']['native_records']['removed'], [removed])
        self.assertCountEqual(planned['plan']['capture_ids'], {root, removed})
        storage = external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_, _, packed, _), = external_data.iter_native(storage, {root}, stream_filter=lambda *_:False)
        _, groups, _ = native_collections.groups(native.inflate(packed), root, 'Configuration', self.platform,
                                                  include_extension=True)
        self.assertEqual(groups[metadata_identifiers.class_id('Language')], [created, retained])

    def remove_extension_numbering(self):
        root,document,created,originals=self.extension_numbering_fixture(existing=True)
        names=self.extension_names()
        root_path=self.working/'Configuration.xml'
        language,numerator=(created[kind][0] for kind in ('Language','DocumentNumerator'))
        default=re.search(rb'<DefaultLanguage>([^<]+)</DefaultLanguage>',originals[root_path])[1].decode()
        retained,=(oid for oid,name in names.items() if name==default.removeprefix('Language.'))
        for path,raw in originals.items():
            path.write_bytes(raw)
        for _,path in created.values():
            path.unlink()
        owners={root:'Configuration',document:'Document',language:'Language',numerator:'DocumentNumerators'}
        return root,document,owners,names,language,numerator,retained

    def test_removes_extension_language_and_numerator_with_their_assignments(self):
        root,document,owners,names,language,numerator,retained=self.remove_extension_numbering()
        result,planned=self.prepare_and_plan(owners,names,removed={language,numerator},
            incoming={document:{numerator:0},root:{language:0}},relations={root:{retained:0},document:{root:1}})
        self.assertCountEqual(result['plan']['native_records']['removed'],[language,numerator])
        self.assertCountEqual(result['plan']['native_records']['changed'],[root,document])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_rejects_removing_extension_numerator_with_a_retained_reference(self):
        from agent_cli import CLIError

        root,document,owners,names,language,numerator,_=self.remove_extension_numbering()
        form=next(iter(self.form)).partition('.')[0]
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan(owners,names,removed={language,numerator},
                                 incoming={form:{numerator:0},document:{numerator:0},root:{language:0}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def extension_inline_commands_fixture(self, *, existing=False):
        root,branches=self.add_catalog_and_document(form_kinds=())
        enum,path,values,_=self.add_extension_enum()
        branches['Enum']=enum,None,path
        seed=self.folder/'without-embedded-commands.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed
        commands,features=self.canonical_extension_commands(branches,{enum:values})
        if existing:
            seeded=self.folder/'with-embedded-commands.cfe'
            extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
            self.base=seeded
        return root,commands,features

    def canonical_extension_commands(self, branches, features, *, support=()):
        import configuration_export
        import metadata_structure
        import xml_namespaces
        from test_configuration_commit import CompleteStandaloneTests
        from test_web_services import register

        ordinary=CompleteStandaloneTests()
        ordinary.setUp()
        self.addCleanup(ordinary.doCleanups)
        fixture=json.loads(Path(__file__).with_name('fixtures').joinpath('compiled_embedded_command.json').read_bytes())
        q=configuration_export.Q
        commands={}
        for kind,path in support:
            destination=ordinary.working/path.relative_to(self.working)
            destination.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(path,destination)
            register(ordinary.working/'Configuration.xml',kind,path.stem)
        for kind,(owner,_,path) in branches.items():
            command=ET.fromstring(fixture['catalog_xml'])[0].find(q+'ChildObjects/'+q+'Command')
            identity=str(uuid.uuid4())
            command.set('uuid',identity)
            name=command.findtext(q+'Properties/'+q+'Name')
            raw=path.read_text(encoding='utf-8-sig')
            tree,scopes=xml_namespaces.parse(raw)
            tree[0].find(q+'ChildObjects').append(command)
            source=ordinary.working/path.relative_to(self.working)
            source.parent.mkdir(parents=True,exist_ok=True)
            source.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
            if path.with_suffix('').exists():
                shutil.copytree(path.with_suffix(''),source.with_suffix(''))
            module=path.with_suffix('')/'Commands'/name/'Ext/CommandModule.bsl'
            source_module=ordinary.working/module.relative_to(self.working)
            source_module.parent.mkdir(parents=True)
            source_module.write_bytes(fixture['module_text'].encode('utf-8-sig'))
            register(ordinary.working/'Configuration.xml',kind,path.stem)
            commands[owner]=metadata_structure.profile(kind)['runtime_name'],path,module,identity
            features[owner]=[*features.get(owner,()),identity]

        cf=self.folder/'canonical-inline-commands.cf'
        dump=self.folder/'canonical-inline-commands-xml'
        subprocess.run([EXE,'cf','bootstrap',str(ordinary.working),str(cf),'--base-free','--platform',self.platform],
                       check=True,capture_output=True)
        subprocess.run([EXE,'cf','export',str(cf),str(dump),'--index','--platform',self.platform],check=True,capture_output=True)
        for _,path,module,_ in commands.values():
            path.write_bytes((dump/path.relative_to(self.working)).read_bytes())
            module.parent.mkdir(parents=True)
            module.write_bytes((dump/module.relative_to(self.working)).read_bytes())
        return commands,features

    def test_adds_inline_extension_commands_with_modules(self):
        root,commands,features=self.extension_inline_commands_fixture()
        self.assert_inline_extension_command_additions(root,commands,features)

    def assert_inline_extension_command_additions(self, root, commands, features, *, children=None, references=None):
        owners={oid:kind for oid,(kind,_,_,_) in commands.items()}
        children=children or {}
        references=references or {}
        relations={oid:{root:1,**children.get(oid,{}),**references.get(oid,{})} for oid in owners}
        result,planned=self.prepare_and_plan(owners,self.extension_names(),features=features,
                                             incoming=references,relations=relations)
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertCountEqual(result['plan']['native_records']['added'],[identity+'.2' for *_,identity in commands.values()])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_adds_inline_commands_to_extension_report_processor_and_registers(self):
        root,branches=self.add_profile_form_owners(kinds={'InformationRegister','AccumulationRegister'})
        name,oid=self.add_form_owner(kind='DataProcessor')
        branches['DataProcessor']=oid,None,self.working/'DataProcessors'/(name+'.xml')
        report,=(self.working/'Reports').glob('*.xml')
        branches['Report']=ET.fromstring(report.read_bytes())[0].get('uuid'),None,report
        seed=self.folder/'without-embedded-commands.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed
        commands,features=self.canonical_extension_commands(branches,{})
        children={owner:{form:1} for owner,form,_ in branches.values() if form}
        self.assert_inline_extension_command_additions(root,commands,features,children=children)

    def test_adds_inline_commands_to_linked_extension_register_and_chart(self):
        from configuration_export import Q

        root,owners,paths,targets,charts=self.extension_linked_register_fixture()
        accounting=next(oid for oid,kind in owners.items() if kind=='AccountingRegister')
        branch=charts['ChartOfCharacteristicTypes']
        support=[('ChartOfAccounts',self.working/charts['ChartOfAccounts']['path'])]
        declaration=self.working/paths[accounting]
        fields=ET.parse(declaration).getroot()[0].find(Q+'ChildObjects')
        features={accounting:[fields.find(Q+kind).get('uuid') for kind in ('Resource','Dimension')]}
        branches={'AccountingRegister':(accounting,None,declaration),
                  'ChartOfCharacteristicTypes':(branch['id'],None,self.working/branch['path'])}
        commands,features=self.canonical_extension_commands(branches,features,support=support)
        self.assert_inline_extension_command_additions(root,commands,features,references={accounting:{targets[accounting]:0}})

    def test_creates_extension_branches_with_embedded_commands(self):
        root,commands,features=self.extension_inline_commands_fixture()
        self.base=self.folder/'versioned.cfe'
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created=set(commands),
                                             features=features,relations={oid:{root:1} for oid in commands})
        additions=result['plan']['native_records']['added']
        self.assertTrue(set(commands)<=set(additions))
        self.assertTrue({identity+'.2' for *_,identity in commands.values()}<=set(additions))
        self.assertEqual(planned['plan']['capture_ids'],[root])

    def test_changes_inline_extension_command_body_and_module(self):
        root,commands,features=self.extension_inline_commands_fixture(existing=True)
        catalog=next(oid for oid,(kind,_,_,_) in commands.items() if kind=='Catalog')
        other_module=self.working/next(iter(self.module.values()))
        for oid,(_,path,module,identity) in commands.items():
            if oid==catalog:
                raw=path.read_bytes()
                start=raw.index(f'<Command uuid="{identity}">'.encode())
                updated=raw[:start]+raw[start:].replace(b'<Comment/>',b'<Comment>Updated command</Comment>',1)
                self.assertNotEqual(updated,raw)
                path.write_bytes(updated)
            supplied=other_module.read_bytes()
            self.assertNotEqual(module.read_bytes(),supplied)
            module.write_bytes(supplied)
        owners={oid:kind for oid,(kind,_,_,_) in commands.items()}
        result,planned=self.prepare_and_plan(owners,self.extension_names(),features=features,
                                             relations={oid:{root:1} for oid in owners})
        self.assertCountEqual(result['plan']['native_records']['changed'],[catalog,*(identity+'.2' for *_,identity in commands.values())])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def rename_inline_extension_command(self, path, module, *, edit_module=False):
        original=module.parents[1].name
        renamed=original+'Renamed'
        raw=path.read_bytes()
        updated=raw.replace(f'<Name>{original}</Name>'.encode(),f'<Name>{renamed}</Name>'.encode(),1)
        self.assertNotEqual(updated,raw)
        path.write_bytes(updated)
        if edit_module:
            supplied=(self.working/next(iter(self.module.values()))).read_bytes()
            self.assertNotEqual(supplied,module.read_bytes())
            module.write_bytes(supplied)
        target=module.parents[2]/renamed
        module.parents[1].rename(target)
        return target/'Ext'/module.name

    def assert_inline_extension_command_rename(self, *, edit_module, edit_root_mode=False):
        root,commands,features=self.extension_inline_commands_fixture(existing=True)
        owner,(_,path,module,identity)=next((oid,row) for oid,row in commands.items() if row[0]=='Catalog')
        target=self.rename_inline_extension_command(path,module,edit_module=edit_module)
        form=next(iter(self.form)).partition('.')[0]
        owners={owner:'Catalog'}
        changed=[owner,identity+'.2'] if edit_module else [owner]
        if edit_root_mode:
            self.edit_extension_root_modes()
            owners[root]='Configuration'
            changed.append(root)
        result,planned=self.prepare_and_plan(owners,self.extension_names(),features={owner:features[owner]},
            incoming={form:{identity:1}},relations={owner:{root:1}})
        key=identity+'.2'
        native_changes=result['plan']['native_records']
        self.assertFalse(native_changes['added'] or native_changes['removed'])
        self.assertCountEqual(native_changes['changed'],changed)
        self.assertEqual(list(result['plan']['renamed_command_modules'][key]),
            [module.relative_to(self.working).as_posix(),target.relative_to(self.working).as_posix()])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)
        if edit_root_mode:
            self.assertEqual((result['plan']['base_storage_format'],result['plan']['storage_format']),(80327,80324))

    def test_renames_inline_extension_command_reusing_current_module(self):
        self.assert_inline_extension_command_rename(edit_module=False)

    def test_renames_inline_extension_command_and_edits_module(self):
        self.assert_inline_extension_command_rename(edit_module=True)

    def test_renames_inline_extension_command_with_compatibility_change(self):
        self.assert_inline_extension_command_rename(edit_module=False,edit_root_mode=True)

    def test_renames_and_edits_inline_extension_command_with_compatibility_change(self):
        self.assert_inline_extension_command_rename(edit_module=True,edit_root_mode=True)

    def assert_inline_extension_command_rename_with_rights(self, *, edit_rights):
        import role_rights_native

        root,commands,features=self.extension_inline_commands_fixture(existing=True)
        owner,(_,path,module,identity)=next((oid,row) for oid,row in commands.items() if row[0]=='Catalog')
        role,_,rights,_=self.add_extension_role()
        original=f'Catalog.{path.stem}.Command.{module.parents[1].name}'
        form_name=next(iter(self.form.values())).split('/')[1]
        rights.write_bytes(rights.read_bytes().replace(f'CommonForm.{form_name}'.encode(),original.encode(),1))
        seed=self.folder/'with-command-rights.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed
        with extension_image.open_records(seed,extension_image.read(seed)) as records:
            self.assertEqual(role_rights_native.file_references(records[role+'.0']),{identity})
        target=self.rename_inline_extension_command(path,module)
        selector=f'Catalog.{path.stem}.Command.{target.parents[1].name}'
        raw=rights.read_bytes().replace(original.encode(),selector.encode(),1)
        if edit_rights:
            raw=raw.replace(b'<setForNewObjects>false',b'<setForNewObjects>true',1)
        rights.write_bytes(raw)
        owners={owner:'Catalog'}
        relations={owner:{root:1}}
        if edit_rights:
            owners[role]='Role'
            relations[role]={root:1,owner:0}
        result,planned=self.prepare_and_plan(owners,self.extension_names(),features={owner:features[owner]},
            incoming={role:{owner:0}},relations=relations)
        expected=[] if edit_rights else [rights.relative_to(self.working).as_posix()]
        self.assertEqual(result['plan'].get('projected_reference_files',[]),expected)
        self.assertCountEqual(result['plan']['native_records']['changed'],[owner,role+'.0'] if edit_rights else [owner])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_renames_inline_extension_command_preserving_native_role_rights(self):
        self.assert_inline_extension_command_rename_with_rights(edit_rights=False)

    def test_renames_inline_extension_command_and_edits_role_rights(self):
        self.assert_inline_extension_command_rename_with_rights(edit_rights=True)

    def assert_inline_extension_command_rename_with_interface(self, *, edit_visibility):
        import native_resource_references

        root,commands,features=self.extension_inline_commands_fixture(existing=True)
        owner,(_,path,module,identity)=next((oid,row) for oid,row in commands.items() if row[0]=='Catalog')
        _,parent,child,_,paths=self.add_extension_subsystems()
        original=f'Catalog.{path.stem}.Command.{module.parents[1].name}'
        interface=self.write_extension_command_interface(paths[parent],[original])
        seed=self.folder/'with-command-interface.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed
        key=parent+'.1'
        with extension_image.open_records(seed,extension_image.read(seed)) as records:
            self.assertEqual(native_resource_references.command_interface_slots(records[key])[1],{(0,identity)})
        target=self.rename_inline_extension_command(path,module)
        selector=f'Catalog.{path.stem}.Command.{target.parents[1].name}'
        raw=interface.read_bytes().replace(original.encode(),selector.encode(),1)
        if edit_visibility:
            raw=raw.replace(b'<xr:Common>true',b'<xr:Common>false',1)
        interface.write_bytes(raw)
        owners={owner:'Catalog'}
        relations={owner:{root:1}}
        form=next(iter(self.form)).partition('.')[0]
        dependencies={owner:0,form:0}
        if edit_visibility:
            owners[parent]='Subsystem'
            relations[parent]={root:1,child:1,**dependencies}
        result,planned=self.prepare_and_plan(owners,self.extension_names(),features={owner:features[owner]},
            incoming={parent:dependencies},relations=relations)
        expected=[] if edit_visibility else [interface.relative_to(self.working).as_posix()]
        self.assertEqual(result['plan'].get('projected_reference_files',[]),expected)
        self.assertCountEqual(result['plan']['native_records']['changed'],[owner,key] if edit_visibility else [owner])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_renames_inline_extension_command_preserving_native_interface(self):
        self.assert_inline_extension_command_rename_with_interface(edit_visibility=False)

    def test_renames_inline_extension_command_and_edits_interface_visibility(self):
        self.assert_inline_extension_command_rename_with_interface(edit_visibility=True)

    def assert_inline_extension_command_rename_with_form(self, *, edit_layout):
        import form_layout_properties

        root,commands,features=self.extension_inline_commands_fixture(existing=True)
        owner,(_,path,module,identity)=next((oid,row) for oid,row in commands.items() if row[0]=='Catalog')
        key,relative=next(iter(self.form.items()))
        form=key.partition('.')[0]
        layout=self.working/relative
        original=f'Catalog.{path.stem}.Command.{module.parents[1].name}'
        button=(f'\t\t<Button name="InvokeEmbeddedCommand" id="543">\r\n'
                f'\t\t\t<Type>UsualButton</Type>\r\n\t\t\t<CommandName>{original}</CommandName>\r\n'
                '\t\t\t<ExtendedTooltip name="InvokeEmbeddedCommandExtendedTooltip" id="544"/>\r\n\t\t</Button>\r\n').encode()
        raw=layout.read_bytes()
        self.assertIn(b'<ChildItems>\r\n',raw)
        layout.write_bytes(raw.replace(b'<ChildItems>\r\n',b'<ChildItems>\r\n'+button,1))
        seed=self.folder/'with-command-form.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed
        with extension_image.open_records(seed,extension_image.read(seed)) as records:
            self.assertEqual(form_layout_properties.button_command_slots(records[key])[('543','InvokeEmbeddedCommand')],(0,identity))
        target=self.rename_inline_extension_command(path,module)
        selector=f'Catalog.{path.stem}.Command.{target.parents[1].name}'
        layout.write_bytes(layout.read_bytes().replace(original.encode(),selector.encode()))
        owners={owner:'Catalog'}
        relations={owner:{root:1}}
        if edit_layout:
            self.edit_form()
            owners[form]='CommonForm'
            relations[form]={root:1,owner:0}
        result,planned=self.prepare_and_plan(owners,self.extension_names(),features={owner:features[owner]},
            incoming={form:{owner:0}},relations=relations)
        self.assertEqual(result['plan'].get('projected_reference_files',[]),[] if edit_layout else [relative])
        self.assertCountEqual(result['plan']['native_records']['changed'],[owner,key] if edit_layout else [owner])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_renames_inline_extension_command_preserving_native_form_button(self):
        self.assert_inline_extension_command_rename_with_form(edit_layout=False)

    def test_renames_inline_extension_command_and_edits_form_layout(self):
        self.assert_inline_extension_command_rename_with_form(edit_layout=True)

    def remove_inline_extension_commands(self):
        root,commands,features=self.extension_inline_commands_fixture(existing=True)
        for oid,(_,path,module,identity) in commands.items():
            raw,count=re.subn(rb'(?ms)^\t\t\t<Command uuid="'+identity.encode()+rb'">.*?^\t\t\t</Command>\r?\n',b'',path.read_bytes())
            self.assertEqual(count,1)
            path.write_bytes(re.sub(rb'<ChildObjects>\s*</ChildObjects>',b'<ChildObjects/>',raw))
            shutil.rmtree(module.parent.parent)
            features[oid].remove(identity)
        return root,commands,features

    def test_removes_inline_extension_commands_and_modules(self):
        root,commands,features=self.remove_inline_extension_commands()
        owners={oid:kind for oid,(kind,_,_,_) in commands.items()}
        result,planned=self.prepare_and_plan(owners,self.extension_names(),features=features,
                                             relations={oid:{root:1} for oid in owners})
        self.assertCountEqual(result['plan']['native_records']['changed'],owners)
        self.assertCountEqual(result['plan']['native_records']['removed'],[identity+'.2' for *_,identity in commands.values()])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_removes_extension_branches_with_embedded_commands(self):
        root,commands,_=self.extension_inline_commands_fixture(existing=True)
        names=self.extension_names()
        self.working=self.folder/'without-command-branches'
        subprocess.run([EXE,'cf','export',str(self.folder/'versioned.cfe'),str(self.working),'--platform',self.platform,'--index'],
                       check=True,capture_output=True)
        owners={oid:kind for oid,(kind,_,_,_) in commands.items()}
        result,planned=self.prepare_and_plan({root:'Configuration',**owners},names,removed=set(owners))
        deletions=result['plan']['native_records']['removed']
        self.assertTrue(set(owners)<=set(deletions))
        self.assertTrue({identity+'.2' for *_,identity in commands.values()}<=set(deletions))
        self.assertCountEqual(planned['plan']['capture_ids'],[root,*owners])

    def test_rejects_removing_inline_extension_command_with_retained_reference(self):
        from agent_cli import CLIError

        _,commands,_=self.remove_inline_extension_commands()
        form=next(iter(self.form)).partition('.')[0]
        identity=next(iter(commands.values()))[-1]
        owners={oid:kind for oid,(kind,_,_,_) in commands.items()}
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan(owners,self.extension_names(),incoming={form:{identity:1}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def test_adds_table_to_existing_extension_characteristic_chart(self):
        import extension_properties
        import native_features

        root,_,_,_,charts=self.extension_linked_register_fixture()
        row=charts['ChartOfCharacteristicTypes']
        oid=row['id']
        kind='ChartOfCharacteristicType'
        with extension_image.open_records(self.base,extension_image.read(self.base)) as original:
            body=native.Parser(original[oid].decode('utf-8-sig')).documents()[0]
        before=native_features.features(body,extension_properties.data_layout(kind,self.platform))
        added=self.append_extension_table(self.working/row['path'],kind)
        result,planned=self.prepare_and_plan({oid:kind},self.extension_names(),features={oid:before+added},
                                             relations={oid:{root:1}})
        self.assertEqual(result['plan']['native_records']['changed'],[oid])
        self.assertEqual(planned['plan']['capture_ids'],[oid])

    def test_compiles_extension_account_table_through_exchange_plan(self):
        import chart_tabular_compile
        import extension_properties
        import native_features

        root,registers,_,targets,charts=self.extension_linked_register_fixture()
        chart=charts['ChartOfAccounts']
        oid,path=chart['id'],self.working/chart['path']
        with extension_image.open_records(self.base,extension_image.read(self.base)) as original:
            body=native.Parser(original[oid].decode('utf-8-sig')).documents()[0]
        before=native_features.features(body,extension_properties.data_layout('ChartOfAccounts',self.platform))
        added=self.append_extension_table(path,'ChartOfAccounts')
        raw=path.read_bytes()
        start=raw.index(b'<TabularSection uuid=')
        data,count=re.subn(rb'<Type>\s*<v8:Type>xs:string</v8:Type>\s*<v8:StringQualifiers>.*?</v8:StringQualifiers>\s*</Type>',
            b'<Type><v8:Type>cfg:ChartOfCalculationTypesRef.FixtureCalculationPlan</v8:Type></Type>',raw[start:],count=1,flags=re.S)
        self.assertEqual(count,1)
        path.write_bytes(raw[:start]+data)
        characteristic=charts['ChartOfCharacteristicTypes']['id']
        calculation=next(targets[key] for key,kind in registers.items() if kind=='CalculationRegister')
        with patch.object(chart_tabular_compile,'compile_collections',wraps=chart_tabular_compile.compile_collections) as donor:
            result,planned=self.prepare_and_plan({oid:'ChartOfAccounts'},self.extension_names(),features={oid:before+added},
                incoming={oid:{characteristic:0}},relations={oid:{root:1,characteristic:0,calculation:0}})
        self.assertEqual(donor.call_count,1)
        self.assertEqual(result['plan']['native_records']['changed'],[oid])
        self.assertEqual(planned['plan']['capture_ids'],[oid])

    def test_edits_extension_account_table_and_linked_register_together(self):
        import chart_tabular_compile
        import native_features
        import extension_properties

        root,registers,paths,targets,charts=self.extension_linked_register_fixture()
        chart=charts['ChartOfAccounts']
        oid,path=chart['id'],self.working/chart['path']
        self.append_extension_table(path,'ChartOfAccounts')
        seed=self.folder/'with-account-table.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed
        with extension_image.open_records(seed,extension_image.read(seed)) as original:
            body=native.Parser(original[oid].decode('utf-8-sig')).documents()[0]
        features=native_features.features(body,extension_properties.data_layout('ChartOfAccounts',self.platform))
        initial=path.read_bytes()
        start=initial.index(b'<TabularSection uuid=')
        field=initial.index(b'<Attribute uuid=',start)
        updated=initial[:field]+initial[field:].replace(b'<Comment/>',b'<Comment>Account table column</Comment>',1)
        self.assertNotEqual(initial,updated)
        path.write_bytes(updated)
        added=self.append_extension_table(path,'ChartOfAccounts',name_suffix='Дополнительная')
        register=next(key for key,kind in registers.items() if kind=='AccountingRegister')
        definition=self.working/paths[register]
        original=definition.read_bytes()
        offset=original.index(b'<Dimension uuid=')
        changed=original[:offset]+original[offset:].replace(b'<Comment/>',b'<Comment>Linked register field</Comment>',1)
        self.assertNotEqual(original,changed)
        definition.write_bytes(changed)
        characteristic=charts['ChartOfCharacteristicTypes']['id']
        relations={oid:{root:1,characteristic:0},register:{root:1,targets[register]:0}}
        with patch.object(chart_tabular_compile,'compile_collections',wraps=chart_tabular_compile.compile_collections) as donor:
            result,planned=self.prepare_and_plan({oid:'ChartOfAccounts',register:'AccountingRegister'},self.extension_names(),
                incoming={oid:{characteristic:0},register:{targets[register]:0}},relations=relations,features={oid:features+added})
        self.assertEqual(donor.call_count,1)
        self.assertCountEqual(result['plan']['native_records']['changed'],[oid,register])
        self.assertCountEqual(planned['plan']['capture_ids'],[oid,register])

    def test_creates_extension_enum_and_its_typed_constant(self):
        import external_data
        from native_storage_file import FileStorage

        root,enum,_,ids,_,constant,_,_=self.extension_enum_fixture()
        relations={enum:{root:1},constant:{root:1,enum:0}}
        result,planned=self.prepare_and_plan({root:'Configuration'},self.extension_names(),created=relations,relations=relations)
        self.assertCountEqual(result['plan']['new_ids'],relations)
        self.assertCountEqual(result['plan']['native_records']['added'],relations)
        self.assertEqual(planned['plan']['capture_ids'],[root])
        index=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,docs,_,_),=external_data.iter_native(index,{enum},stream_filter=lambda *_:False)
        self.assertEqual([native.val(value) for value in docs[0][13][1:]],ids)

    def test_reorders_extension_enum_values_with_a_retained_user(self):
        import external_data
        from native_storage_file import FileStorage

        root,enum,path,ids,values,constant,_,_=self.extension_enum_fixture(existing=True)
        renamed=values[1].replace(b'<Name>Closed</Name>',b'<Name>Completed</Name>',1)
        path.write_bytes(path.read_bytes().replace(b''.join(values),renamed+values[0],1))
        result,planned=self.prepare_and_plan({enum:'Enum'},self.extension_names(),incoming={constant:{enum:0}})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[enum]))
        self.assertEqual(planned['plan']['capture_ids'],[enum])
        index=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,packed,_),=external_data.iter_native(index,{enum},stream_filter=lambda *_:False)
        values=native.Parser(native.inflate(packed).decode('utf-8-sig')).documents()[0][6][2:]
        self.assertEqual([(native.val(row[0][1][1][2]),native.val(row[0][1][2])) for row in values],
                         [(ids[1],'Completed'),(ids[0],'Opened')])

    def test_removes_extension_enum_after_retyping_constant(self):
        root,enum,path,_,_,constant,constant_path,type_ref=self.extension_enum_fixture(existing=True)
        names=self.extension_names()
        self.remove_extension_root_declaration('Enum',path)
        constant_path.write_bytes(constant_path.read_bytes().replace(type_ref,b'xs:boolean',1))
        owners={root:'Configuration',enum:'Enum',constant:'Constant'}
        result,planned=self.prepare_and_plan(owners,names,removed=[enum],incoming={constant:{enum:0}},
                                             relations={constant:{root:1}})
        self.assertEqual(result['plan']['removed_ids'],[enum])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_extension_enum_removal_rejects_retained_reference(self):
        from agent_cli import CLIError

        root,enum,path,_,_,constant,constant_path,type_ref=self.extension_enum_fixture(existing=True)
        form=next(iter(self.form)).partition('.')[0]
        names=self.extension_names()
        self.remove_extension_root_declaration('Enum',path)
        constant_path.write_bytes(constant_path.read_bytes().replace(type_ref,b'xs:boolean',1))
        owners={root:'Configuration',enum:'Enum',constant:'Constant'}
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan(owners,names,removed=[enum],incoming={constant:{enum:0},form:{enum:0}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def test_appends_value_to_existing_extension_enum(self):
        _,enum,path,ids,values,constant,_,_=self.extension_enum_fixture(existing=True)
        new_id=str(uuid.uuid4())
        new_value=values[-1].replace(ids[-1].encode(),new_id.encode()).replace(b'<Name>Closed</Name>',b'<Name>Paused</Name>')
        path.write_bytes(path.read_bytes().replace(values[-1],values[-1]+new_value,1))
        result,planned=self.prepare_and_plan({enum:'Enum'},self.extension_names(),
                                             incoming={constant:{enum:0}},features={enum:[*ids,new_id]})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[enum]))
        self.assertEqual(planned['plan']['capture_ids'],[enum])

    def test_removes_unused_value_from_existing_extension_enum(self):
        _,enum,path,ids,values,constant,_,_=self.extension_enum_fixture(existing=True)
        path.write_bytes(path.read_bytes().replace(values[-1],b'',1))
        result,planned=self.prepare_and_plan({enum:'Enum'},self.extension_names(),
                                             incoming={constant:{enum:0}},features={enum:ids[:1]})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[enum]))
        self.assertEqual(planned['plan']['capture_ids'],[enum])

    def test_replaces_existing_extension_enum_value_under_same_name(self):
        _,enum,path,ids,_,constant,_,_=self.extension_enum_fixture(existing=True)
        new_id=str(uuid.uuid4())
        path.write_bytes(path.read_bytes().replace(ids[-1].encode(),new_id.encode(),1))
        self.prepare_and_plan({enum:'Enum'},self.extension_names(),
                              incoming={constant:{enum:0}},features={enum:[ids[0],new_id]})

    def extension_enum_choice_fixture(self):
        enum=self.extension_enum_fixture()
        key,layout=next(iter(self.form.items()))
        path=self.working/layout
        self.write_enum_choice_layout(path)
        source=self.folder/'with-extension-enum-choice.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base=source
        return enum,key,path

    def write_enum_choice_layout(self,path):
        fixture=json.loads(Path(__file__).with_name('fixtures').joinpath('predefined_form_choice.json').read_text(encoding='utf-8'))
        xml=fixture['form_xml'].replace('Catalog.CycleB.First','Enum.ExtensionState.EnumValue.Closed')
        xml=xml.replace('cfg:CatalogRef.CycleB','cfg:EnumRef.ExtensionState')
        path.write_bytes('\r\n'.join(xml.splitlines()).encode('utf-8-sig'))

    def test_composes_extension_document_and_enum_value_replacements(self):
        import external_data
        import extension_scoped_records
        import metadata_references
        import metadata_type_references
        import native_collections
        import native_form_reader
        from native_storage_file import FileStorage

        root,owners,links,features=self.extension_standard_owners()
        journal=next(oid for oid,(kind,_) in owners.items() if kind=='DocumentJournal')
        criterion=next(oid for oid,(kind,_) in owners.items() if kind=='FilterCriterion')
        enum=next(iter(features))
        old,=links[criterion]
        document,=self.working.glob('Documents/*.xml')
        key,layout=next(iter(self.form.items()))
        form=key.partition('.')[0]
        path=self.working/layout
        self.write_enum_choice_layout(path)
        self.add_typed_form_attribute(path,'DocumentChoice',20,'DocumentRef.'+document.stem)
        role,_,rights,empty=self.add_extension_role()
        read=(f'\t<object>\r\n\t\t<name>Document.{document.stem}</name>\r\n'
              '\t\t<right>\r\n\t\t\t<name>Read</name>\r\n\t\t\t<value>true</value>\r\n'
              '\t\t</right>\r\n\t</object>\r\n')
        rights.write_bytes(empty.replace(b'</Rights>',read.encode()+b'</Rights>'))
        seed=self.folder/'before-composed-replacements.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seed)))
        self.base=seed
        with extension_image.open_records(seed,extension_image.read(seed)) as records:
            original_layout=records[key]
        (enum_type,actual_old_value),=metadata_references.form_value_pairs(original_layout)

        names=self.extension_names()
        _,new=self.renew_extension_owner_identity(document)
        new_type=ET.parse(document).findtext('.//{*}GeneratedType[@category="Ref"]/{*}TypeId')
        self.assertIsNotNone(new_type)
        enum_path=owners[enum][1]
        old_value=features[enum][-1]
        self.assertEqual(old_value,actual_old_value)
        new_value=str(uuid.uuid4())
        enum_path.write_bytes(enum_path.read_bytes().replace(old_value.encode(),new_value.encode(),1))
        names[new]=names[old]
        retained=(path,rights,owners[journal][1],owners[criterion][1])
        before={file:file.read_bytes() for file in retained}
        kinds={root:'Configuration',old:'Document',enum:'Enum',form:'CommonForm',role:'Role',
               journal:'DocumentJournal',criterion:'FilterCriterion'}
        with patch.object(extension_scoped_records,'open_bootstrapped_records',
                          wraps=extension_scoped_records.open_bootstrapped_records) as rebuild:
            result,_=self.prepare_and_plan(kinds,names,created={new},removed={old},
                incoming={form:{root:1,enum:1,old:1},role:{root:1,old:0},
                          **{oid:{root:1,**row} for oid,row in links.items()}},
                relations={new:{root:1},form:{root:1,enum:1,new:1},role:{root:1,new:0},
                           journal:{root:1,new:0},criterion:{root:1,new:0}},
                features={enum:[features[enum][0],new_value]})
        self.assertEqual(rebuild.call_count,1)
        self.assertEqual({file:file.read_bytes() for file in retained},before)
        self.assertEqual(result['plan']['recompiled_reference_bodies'],sorted((journal,criterion)))
        self.assertEqual(result['plan']['rebound_form_records'],[key])
        types=result['plan']['retargeted_form_types'][key]
        self.assertEqual(set(types.values()),{new_type})
        self.assertCountEqual(result['plan']['native_records']['changed'],[root,enum,journal,criterion,key,role+'.0'])
        index=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,_,streams),=external_data.iter_native(index,{form})
        final_layout=native.inflate(streams[key])
        target_bundle=native_form_reader.bundle(final_layout)
        self.assertIn(new_type,metadata_type_references.type_ids(target_bundle))
        self.assertEqual(set(metadata_references.form_value_pairs(final_layout)),{(enum_type,new_value)})
        module=target_bundle[2]
        damaged=native_collections.splice(final_layout,final_layout.decode('utf-8-sig'),
                                          [(module.start,module.end,'"Changed by unrelated edit"')])
        self.assertNotEqual(damaged,final_layout)
        with self.assertRaisesRegex(ValueError,'outside verified value or TypeId slots'):
            metadata_references.verify_native_substitutions(original_layout,damaged,
                {(enum_type,old_value):new_value},form=True,types=types)

    def test_projects_stable_enum_value_name_in_retained_form(self):
        import external_data
        import metadata_references
        import native_form_reader
        from native_storage_file import FileStorage

        work=self.folder
        (root,enum,path,ids,_,constant,_,_),key,form_path=self.extension_enum_choice_fixture()
        names=self.extension_names()
        form=key.partition('.')[0]
        original=form_path.read_bytes()
        with extension_image.open_records(self.base,extension_image.read(self.base)) as records:
            source_form=records[key]
        pair,=set(metadata_references.form_value_pairs(source_form))
        self.assertEqual(pair[1],ids[-1])
        path.write_bytes(path.read_bytes().replace(b'<Name>Closed</Name>',b'<Name>Completed</Name>',1))
        baseline={constant:{enum:0},form:{enum:1}}
        for label in ('value','manual','layout','owner'):
            with self.subTest(case=label):
                self.folder=work/label
                self.folder.mkdir()
                owners={enum:'Enum'}
                changed={enum}
                relations={}
                renames={}
                submitted=original
                if label=='manual':
                    submitted=original.replace(b'EnumValue.Closed',b'EnumValue.Completed',1)
                    self.assertNotEqual(submitted,original)
                elif label=='layout':
                    submitted=original.replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle>\r\n\t<AutoCommandBar',1)
                    self.assertNotEqual(submitted,original)
                    owners[form]='CommonForm'
                    relations[form]={root:1,enum:1}
                    changed.add(key)
                elif label=='owner':
                    new='RenamedStateEnum'
                    config=self.working/'Configuration.xml'
                    raw=config.read_bytes()
                    registration=f'<Enum>{path.stem}</Enum>'.encode()
                    self.assertIn(registration,raw)
                    config.write_bytes(raw.replace(registration,f'<Enum>{new}</Enum>'.encode(),1))
                    target=path.with_name(new+'.xml')
                    target.write_bytes(path.read_bytes().replace(path.stem.encode(),new.encode()))
                    path.unlink()
                    renames[enum]=new
                form_path.write_bytes(submitted)
                result,plan=self.prepare_and_plan(owners,names,features={enum:ids},incoming=baseline,
                    relations=relations,renamed=renames)
                projected={form_path.relative_to(self.working).as_posix()}
                self.assertEqual(set(result['plan'].get('projected_value_name_files',{})),
                                 set() if label=='manual' else projected)
                self.assertEqual(set(result['plan']['projected_value_comparison_files']),
                                 {form_path.relative_to(self.working).as_posix()})
                self.assertCountEqual(result['plan']['native_records']['changed'],changed)
                self.assertCountEqual(plan['plan']['capture_ids'],owners)
                self.assertEqual(form_path.read_bytes(),submitted)
                if label=='layout':
                    storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                    (_,_,_,streams),=external_data.iter_native(storage,{form})
                    compiled=native.inflate(streams[key])
                    self.assertEqual(set(metadata_references.form_value_pairs(compiled)),{pair})
                    self.assertEqual(native.val(native_form_reader.bundle(source_form)[2]),
                                     native.val(native_form_reader.bundle(compiled)[2]))

    def test_projects_stable_enum_value_name_in_inline_defaults(self):
        _,enum,values,branches,_,_=self.extension_inline_data_fixture(existing=True)
        path=self.working/'Enums/ExtensionState.xml'
        path.write_bytes(path.read_bytes().replace(b'<Name>Closed</Name>',b'<Name>Completed</Name>',1))
        original={file:file.read_bytes() for _,_,file in branches.values()}
        result,plan=self.prepare_and_plan({enum:'Enum'},self.extension_names(),features={enum:values},
            incoming={owner:{enum:0} for owner,_,_ in branches.values()})
        self.assertEqual(set(result['plan']['projected_value_name_files']),
                         {file.relative_to(self.working).as_posix() for file in original})
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[enum]))
        self.assertEqual(plan['plan']['capture_ids'],[enum])
        self.assertEqual({file:file.read_bytes() for file in original},original)

    def test_removes_enum_value_and_refers_to_another_value_in_one_packet(self):
        (root,enum,path,ids,values,constant,_,_),key,form_path=self.extension_enum_choice_fixture()
        form=key.partition('.')[0]
        path.write_bytes(path.read_bytes().replace(values[-1],b'',1))
        form_path.write_bytes(form_path.read_bytes().replace(b'EnumValue.Closed',b'EnumValue.Opened',1))
        result,planned=self.prepare_and_plan({enum:'Enum',form:'CommonForm'},self.extension_names(),
            incoming={constant:{enum:0},form:{enum:1}},relations={form:{root:1,enum:1}},features={enum:ids[:1]})
        self.assertCountEqual(result['plan']['native_records']['changed'],[enum,key])
        self.assertCountEqual(planned['plan']['capture_ids'],[enum,form])

    def test_replaces_enum_value_and_rebinds_unchanged_form_under_same_name(self):
        import external_data
        import metadata_references
        from native_storage_file import FileStorage

        (root,enum,path,ids,_,constant,_,_),key,form_path=self.extension_enum_choice_fixture()
        form=key.partition('.')[0]
        before=form_path.read_bytes()
        new_id=str(uuid.uuid4())
        path.write_bytes(path.read_bytes().replace(ids[-1].encode(),new_id.encode(),1))
        result,planned=self.prepare_and_plan({enum:'Enum',form:'CommonForm'},self.extension_names(),
            incoming={constant:{enum:0},form:{enum:1}},relations={form:{root:1,enum:1}},features={enum:[ids[0],new_id]})
        self.assertCountEqual(result['plan']['native_records']['changed'],[enum,key])
        self.assertEqual(result['plan']['rebound_form_records'],[key])
        self.assertCountEqual(planned['plan']['capture_ids'],[enum,form])
        self.assertEqual(form_path.read_bytes(),before)
        index=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        (_,_,_,streams),=external_data.iter_native(index,{form})
        self.assertEqual({value for _,value in metadata_references.form_value_pairs(native.inflate(streams[key]))},{new_id})

    def test_retired_enum_guard_checks_retained_native_form_stream(self):
        import extension_lifecycle
        from test_extension_repository_base import archive_for_cfe

        (_,enum,path,ids,values,_,_,_),key,form_path=self.extension_enum_choice_fixture()
        names=self.extension_names()
        path.write_bytes(path.read_bytes().replace(values[-1],b'',1))
        form_path.write_bytes(form_path.read_bytes().replace(b'EnumValue.Closed',b'EnumValue.Opened',1))
        archive=self.folder/'enum-source.bin'
        archive_for_cfe(self.base,archive,names=names)
        original=self.folder/'enum-original'
        request=dict(self.request(),base_version_storage=str(archive))
        plan,image,binding=extension_preparation.compile_verified(request,self.base,self.working,self.output,original_xml=original)
        before,after=map(extension_preparation.extension_files,(original,self.working))
        lifecycle=extension_lifecycle.prepare(binding,before,after,plan['native_records'],plan['record_outputs'])
        stale=self.folder/'with-stale-form.cfe'
        stale_image=extension_image.restore_packed(self.base,binding.image,self.output,image,{key},stale)
        with self.assertRaisesRegex(ValueError,'Final extension references retired Enum values in '+re.escape(key)+': '+ids[-1]):
            lifecycle.verify_inline_references(stale,stale_image)

    def register_extension_child(self,parent,kind,name):
        import metadata_structure

        raw=parent.read_bytes().replace(b'<ChildObjects/>',b'<ChildObjects>\r\n\t\t</ChildObjects>',1)
        position=raw.index(b'\t\t</ChildObjects>')
        if parent.name=='Configuration.xml':
            order={row['xml_name']:number for number,row in enumerate(metadata_structure.profile('Configuration')['collections'])}
            begin=raw.index(b'<ChildObjects>')
            following=next((m for m in re.finditer(rb'(?m)^\t\t\t<(\w+)>',raw[begin:position]) if order[m[1].decode()]>order[kind]),None)
            if following:
                position=begin+following.start()
        parent.write_bytes(raw[:position]+f'\t\t\t<{kind}>{name}</{kind}>\r\n'.encode()+raw[position:])

    def add_extension_template(self,parent,kind,header,content,file,data):
        folder=(self.working/'CommonTemplates' if kind=='CommonTemplate' else parent.with_suffix('')/'Templates')
        folder.mkdir(parents=True,exist_ok=True)
        name='CRSExtension'+content
        oid=str(uuid.uuid4())
        declaration=folder/(name+'.xml')
        body=(f'\r\n\t<{kind} uuid="{oid}">\r\n\t\t<Properties>\r\n\t\t\t<Name>{name}</Name>\r\n'
              f'\t\t\t<Synonym/>\r\n\t\t\t<Comment/>\r\n\t\t\t<TemplateType>{content}</TemplateType>\r\n'
              f'\t\t</Properties>\r\n\t</{kind}>\r\n</MetaDataObject>')
        declaration.write_bytes(header+body.encode())
        asset=declaration.with_suffix('')/'Ext'/file
        asset.parent.mkdir(parents=True)
        asset.write_bytes(data)
        self.register_extension_child(parent,kind,name)
        return oid,declaration,asset

    def add_extension_templates(self, *, report_form=False, native_report=False, versioned=True, variants=None):
        from test_template_resources import spreadsheet_xml

        if versioned:
            self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        config=self.working/'Configuration.xml'
        if native_report:
            report,=(self.working/'Reports').glob('*.xml')
            owner=ET.parse(report).getroot()[0].get('uuid')
        else:
            name,owner=self.add_form_owner()
            report=self.working/'Reports'/(name+'.xml')
            report_cfe=self.folder/'with-extension-report.cfe'
            extension_preparation.prepare(dict(self.request(),output_cfe=str(report_cfe)))
            self.base=report_cfe
        if report_form:
            self.add_owned_form(report)
        header=report.read_bytes().partition(b'\r\n\t<Report ')[0]
        html=(b'\xef\xbb\xbf<?xml version="1.0" encoding="UTF-8"?>\r\n'
              b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xs="http://www.w3.org/2001/XMLSchema" '
              b'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" version="2.21">\r\n\t<Page>index</Page>\r\n</Help>')
        if variants is None:
            variants=(('TextDocument','Template.txt',b'Original extension text'),
                      ('BinaryData','Template.bin',b'\x00\xfforiginal binary'),
                      ('SpreadsheetDocument','Template.xml',spreadsheet_xml()),('HTMLDocument','Template.xml',html))
        templates={}
        for kind,parent in (('CommonTemplate',config),('Template',report)):
            for content,file,data in variants:
                oid,declaration,asset=self.add_extension_template(parent,kind,header,content,file,data)
                if content=='HTMLDocument':
                    page=asset.with_suffix('')/'index.html'
                    attachment=page.parent/'_files/a.bin'
                    attachment.parent.mkdir(parents=True)
                    page.write_bytes(b'<html><body>Original extension HTML</body></html>')
                    attachment.write_bytes(b'\x00\xfforiginal attachment')
                templates[oid]=kind,declaration,asset
        return root,owner,templates

    def add_profile_form_owners(self, *, kinds=None):
        import configuration_export
        import metadata_structure
        import native_form_roles
        from test_configuration_commit import CompleteStandaloneTests
        from test_other_standard import OtherStandardTests

        model=CompleteStandaloneTests()
        self.addCleanup(model.doCleanups)
        model.setUp()
        _,_,records,_=configuration_export.inventory(model.working)
        exchange=next(row for row in records.values() if row['kind']=='ExchangePlan')
        fixtures=Path(__file__).with_name('fixtures')
        OtherStandardTests.setUpClass()
        sources={row['kind']:row['xml'] for row in OtherStandardTests.cases if row['phase']=='default'}
        sources['ExchangePlan']=(model.working/exchange['path']).read_text(encoding='utf-8-sig')
        sources['InformationRegister']=json.loads((fixtures/'native_register_collections_851.json').read_bytes())['request']['object_xml']
        sources['AccumulationRegister']=(fixtures/'ibcmd_indexes/AccumulationRegisterAggregatesOwner.xml').read_text(encoding='utf-8-sig')
        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        configuration=self.working/'Configuration.xml'
        config=configuration.read_bytes()
        collections=metadata_structure.profile('Configuration')['collections']
        order={row['xml_name']:position for position,row in enumerate(collections)}
        q=configuration_export.Q
        branches={}
        for kind,source in sources.items():
            if kinds is not None and kind not in kinds:
                continue
            raw=b'\xef\xbb\xbf'+source.removeprefix('\ufeff').rstrip('\r\n').encode('utf-8')
            node=ET.fromstring(raw)[0]
            name=node.findtext(q+'Properties/'+q+'Name')
            declaration=self.working/configuration_export.folder(kind)/(name+'.xml')
            declaration.parent.mkdir()
            raw,count=re.subn(rb'(?ms)^\t\t<ChildObjects(?:[ \t]*/>|>.*?^\t\t</ChildObjects>)',b'\t\t<ChildObjects/>',raw,count=1)
            self.assertEqual(count,1)
            props=native_form_roles.profiles()[kind]['properties']
            for role in props:
                tag=role.encode()
                raw=re.sub(rb'<'+tag+rb'>[^<]+</'+tag+rb'>',b'<'+tag+b'/>',raw)
            declaration.write_bytes(raw)
            form,_=self.add_owned_form(declaration,'CRSExtensionOwnerForm',kind=kind)
            start=config.index(b'<ChildObjects>')
            end=config.index(b'</ChildObjects>',start)
            after=next((m for m in re.finditer(rb'(?m)^\t\t\t<(\w+)>',config[start:end]) if order[m[1].decode()]>order[kind]),None)
            position=start+after.start() if after else end-2
            config=config[:position]+f'\t\t\t<{kind}>{name}</{kind}>\r\n'.encode()+config[position:]
            branches[kind]=node.get('uuid'),form,declaration
        configuration.write_bytes(config)
        return root,branches

    def test_removes_extension_report_with_its_entire_form_collection(self):
        root,report,forms,names=self.remove_form_owner_branch()
        owners={root:'Configuration',report:'Report',**dict.fromkeys(forms,'ReportForm')}
        result,planned=self.prepare_and_plan(owners,names,removed=[report,*forms])
        self.assertEqual(result['plan']['changed_ids'],[root])
        self.assertCountEqual(result['plan']['removed_ids'],[report,*forms])
        records={report,report+'.0',report+'.2',*forms,*(form+'.0' for form in forms)}
        self.assertCountEqual(result['plan']['native_records']['removed'],records)
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_extension_report_branch_removal_rejects_an_incoming_form_reference(self):
        from agent_cli import CLIError

        root,report,forms,names=self.remove_form_owner_branch()
        module=next(iter(self.module)).partition('.')[0]
        owners={root:'Configuration',report:'Report',**dict.fromkeys(forms,'ReportForm')}
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan(owners,names,removed=[report,*forms],incoming={module:{forms[0]:1}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def remove_form_owner_branch(self, kind='Report'):
        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        name,owner=self.add_form_owner(kind=kind)
        declaration=self.working/(kind+'s')/(name+'.xml')
        main_form,_=self.add_owned_form(declaration,kind=kind)
        extra_form,_=self.add_owned_form(declaration,'CRSExtensionReportFormExtra',kind=kind,make_default=False)
        names=self.extension_names()
        source=self.folder/'with-report-branch.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(source)))
        self.base=source
        config=self.working/'Configuration.xml'
        registration=f'<{kind}>{name}</{kind}>'.encode()
        root_xml,count=re.subn(rb'(?m)^[\t ]*'+re.escape(registration)+rb'\r?\n',b'',config.read_bytes(),count=1)
        self.assertEqual(count,1)
        config.write_bytes(root_xml)
        declaration.unlink()
        shutil.rmtree(declaration.with_suffix(''))
        return root,owner,[main_form,extra_form],names

    def verify_owned_form_edit(self, remove, *, kind='Report'):
        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        name,report=self.add_form_owner(kind=kind)
        report_source=self.folder/'with-report.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(report_source)))
        self.base=report_source
        parent=self.working/(kind+'s')/(name+'.xml')
        previous=parent.read_bytes()
        form,declaration=self.add_owned_form(parent,kind=kind)
        names=self.extension_names()
        owners={report:kind}
        relations={report:{root:1,form:1},form:{report:1}}
        if remove:
            with_form=self.folder/'with-report-form.cfe'
            extension_preparation.prepare(dict(self.request(),output_cfe=str(with_form)))
            self.base=with_form
            parent.write_bytes(previous)
            declaration.unlink()
            shutil.rmtree(declaration.with_suffix(''))
            owners[form]=kind+'Form'
            relations={report:{root:1}}
        result,planned=self.prepare_and_plan(owners,names,created=[] if remove else [form],
                                             removed=[form] if remove else [],relations=relations)
        expected=[form,form+'.0']
        self.assertEqual(result['plan']['changed_ids'],[report])
        self.assertCountEqual(result['plan']['native_records']['removed' if remove else 'added'],expected)
        self.assertEqual(result['plan']['native_records']['changed'],[report])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def add_owned_form(self, parent, form_name='CRSExtensionReportForm', *, kind='Report', make_default=True,
                       template=None):
        import metadata_structure
        import native_form_roles

        if template is None:
            template,=(self.working/'CommonForms').glob('*.xml')
        form=str(uuid.uuid4())
        original_id=ET.parse(template).getroot()[0].get('uuid')
        declaration=parent.with_suffix('')/'Forms'/(form_name+'.xml')
        declaration.parent.mkdir(parents=True,exist_ok=True)
        raw=template.read_bytes().replace(b'<CommonForm ',b'<Form ').replace(b'</CommonForm>',b'</Form>')
        raw=raw.replace(template.stem.encode(),form_name.encode()).replace(original_id.encode(),form.encode())
        raw=re.sub(rb'(?m)^\t\t\t<(?:UseStandardCommands|Explanation)(?:/>|>[^\r\n]*</[^>]+>)\r?\n',b'',raw)
        if kind not in ('Report','DataProcessor'):
            raw=re.sub(rb'(?ms)^\t\t\t<ExtendedPresentation(?:/>|>.*?</ExtendedPresentation>)\r?\n',b'',raw)
        declaration.write_bytes(raw)
        shutil.copytree(template.with_suffix(''),declaration.with_suffix(''))
        raw=parent.read_bytes().replace(b'<ChildObjects/>',b'<ChildObjects>\r\n\t\t</ChildObjects>')
        raw,count=re.subn(rb'(?m)^\t\t</ChildObjects>',f'\t\t\t<Form>{form_name}</Form>\r\n\t\t</ChildObjects>'.encode(),raw,count=1)
        self.assertEqual(count,1)
        if make_default:
            role=next(iter(native_form_roles.profiles()[kind]['properties']))
            xml_kind=metadata_structure.xml_name(kind)
            raw,matched=re.subn(f'<{role}/>'.encode(),
                f'<{role}>{xml_kind}.{parent.stem}.Form.{form_name}</{role}>'.encode(),raw,count=1)
            self.assertEqual(matched,1)
        parent.write_bytes(raw)
        return form,declaration

    def add_form_owner(self, *, kind='Report', reuse_types=False):
        original,=(self.working/'Reports').glob('*.xml')
        declaration=ET.parse(original).getroot()[0]
        name,report='CRSExtensionNew'+kind,str(uuid.uuid4())
        raw=original.read_bytes().replace(original.stem.encode(),name.encode())
        raw=raw.replace(declaration.get('uuid').encode(),report.encode())
        if not reuse_types:
            for node in declaration.iter():
                if node.tag.endswith(('}TypeId','}ValueId')):
                    raw=raw.replace(node.text.encode(),str(uuid.uuid4()).encode())
        if kind=='DataProcessor':
            raw=raw.replace(b'<Report ',b'<DataProcessor ').replace(b'</Report>',b'</DataProcessor>')
            raw=raw.replace(b'xr:GeneratedType name="Report',b'xr:GeneratedType name="DataProcessor')
            raw=re.sub(rb'(?m)^\t\t\t<(?:MainDataCompositionSchema|(?:Default|Auxiliary)(?:Settings|Variant)Form|'
                       rb'VariantsStorage|SettingsStorage)/>\r?\n',b'',raw)
        target=self.working/(kind+'s')/(name+'.xml')
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(raw)
        modules=target.with_suffix('')/'Ext'
        modules.mkdir(parents=True)
        for module in ('ObjectModule.bsl','ManagerModule.bsl'):
            (modules/module).write_bytes(b'// CRS report module\r\n')
        config=self.working/'Configuration.xml'
        registration=f'<Report>{original.stem}</Report>'.encode()
        root_xml=config.read_bytes()
        self.assertIn(registration,root_xml)
        config.write_bytes(root_xml.replace(
            registration,registration+b'\r\n\t\t\t'+f'<{kind}>{name}</{kind}>'.encode(),1))
        return name,report

    def add_report_attribute(self, layout, report_name):
        return self.add_typed_form_attribute(layout,'ReportValue',1,'ReportObject.'+report_name)

    def add_typed_form_attribute(self, layout, name, ident, type_name, *, main=False):
        attribute=(f'\t\t<Attribute name="{name}" id="{ident}">\r\n'
                   f'\t\t\t<Type>\r\n\t\t\t\t<v8:Type>cfg:{type_name}</v8:Type>\r\n\t\t\t</Type>\r\n')
        if main:
            attribute+='\t\t\t<MainAttribute>true</MainAttribute>\r\n'
        attribute+='\t\t</Attribute>\r\n'
        current=layout.read_bytes()
        if b'<Attributes/>' in current:
            updated=current.replace(b'<Attributes/>',b'<Attributes>\r\n'+attribute.encode()+b'\t</Attributes>',1)
        else:
            updated=current.replace(b'\t</Attributes>',attribute.encode()+b'\t</Attributes>',1)
        self.assertNotEqual(current,updated)
        layout.write_bytes(updated)
        return current

    def test_existing_owned_extension_forms_reconcile_generated_types(self):
        _,branches=self.add_catalog_and_document()
        module=next(iter(self.module)).partition('.')[0]
        report,=(self.working/'Reports').glob('*.xml')
        report_id=ET.parse(report).getroot()[0].get('uuid')
        layouts={}
        object_form_options={
            'Catalog':b'\t<UseForFoldersAndItems>Items</UseForFoldersAndItems>\r\n',
            'Document':(b'\t<AutoTime>CurrentOrLast</AutoTime>\r\n'
                        b'\t<UsePostingMode>Auto</UsePostingMode>\r\n\t<RepostOnWrite>true</RepostOnWrite>\r\n'),
        }
        for kind,(_,_,declaration) in branches.items():
            layout,=declaration.with_suffix('').glob('Forms/*/Ext/Form.xml')
            self.add_typed_form_attribute(layout,'Object',20,kind+'Object.'+declaration.stem,main=True)
            layout.write_bytes(layout.read_bytes().replace(b'\t<AutoCommandBar',object_form_options[kind]+b'\t<AutoCommandBar',1))
            layouts[kind]=layout
        document_before=self.add_report_attribute(layouts['Document'],report.stem)
        seeded=self.folder/'with-owned-form-types.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base=seeded
        self.add_report_attribute(layouts['Catalog'],report.stem)
        layouts['Document'].write_bytes(document_before)

        catalog,catalog_form,_=branches['Catalog']
        document,document_form,_=branches['Document']
        owners={catalog_form:'CatalogForm',document_form:'DocumentForm'}
        incoming={catalog_form:{module:0},document_form:{module:0,report_id:1}}
        relations={catalog_form:{catalog:1,module:0,report_id:1},document_form:{document:1,module:0}}
        result,planned=self.prepare_and_plan(owners,self.extension_names(),incoming=incoming,relations=relations)
        self.assertCountEqual(result['plan']['changed_ids'],owners)
        self.assertCountEqual(result['plan']['native_records']['changed'],[oid+'.0' for oid in owners])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def extension_names(self):
        import configuration_export

        _,_,inventory,_=configuration_export.inventory(self.working,file_backed=True,
                                                        files=extension_preparation.extension_files(self.working))
        return {oid:row['name'] for oid,row in inventory.items()}

    def test_existing_extension_common_form_adds_generated_report_type(self):
        self.verify_report_type_edit(False)

    def test_projects_stable_type_name_in_retained_extension_forms(self):
        import external_data
        import metadata_type_references
        import native_form_reader
        from native_storage_file import FileStorage

        work=self.folder
        root,branches=self.add_catalog_and_document(form_kinds=('Document',))
        catalog,_,declaration=branches['Catalog']
        document,owned,document_path=branches['Document']
        common_stream,path=next(iter(self.form.items()))
        common=common_stream.removesuffix('.0')
        owned_path,=document_path.with_suffix('').glob('Forms/*/Ext/Form.xml')
        layouts={common:self.working/path,owned:owned_path}
        old=declaration.stem
        for layout in layouts.values():
            self.add_typed_form_attribute(layout,'ReferencedCatalog',20,'CatalogRef.'+old)
        seeded=work/'with-catalog-form-type.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base=seeded
        image=extension_image.read(seeded)
        with extension_image.open_records(seeded,image) as records:
            original_forms={oid:native_form_reader.bundle(records[oid+'.0']) for oid in layouts}
        references=metadata_type_references.type_ids(original_forms[common])
        self.assertEqual(len(references),1)
        self.assertEqual(metadata_type_references.type_ids(original_forms[owned]),references)
        names=self.extension_names()
        untouched={layout:layout.read_bytes() for layout in layouts.values()}
        raw=untouched[owned_path]
        self.assertIn(b'<ShowCommandBar>true',raw)
        misplaced=raw.replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle>\r\n\t<AutoCommandBar',1)
        self.assertNotEqual(misplaced,raw)
        self.assertGreater(misplaced.index(b'<AutoTitle>'),misplaced.index(b'<ShowCommandBar>'))
        relations={common:{root:1,catalog:1},owned:{document:1,catalog:1}}
        self.folder=work/'title-only'
        self.folder.mkdir()
        owned_path.write_bytes(misplaced)
        result,plan=self.prepare_and_plan({owned:'DocumentForm'},names,incoming=relations)
        self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=[owned+'.0']))
        self.assertEqual(plan['plan']['capture_ids'],[owned])
        self.assertEqual(owned_path.read_bytes(),misplaced)
        owned_path.write_bytes(raw)

        renamed=old+'Renamed'
        self.rename_extension_root_declaration(declaration,renamed)
        projected_paths={layout.relative_to(self.working).as_posix() for layout in layouts.values()}

        for edit in (False,True):
            with self.subTest(edit=edit):
                self.folder=work/f'prepared-{edit}'
                self.folder.mkdir()
                owners={catalog:'Catalog'}
                changed=[catalog]
                submitted=untouched.copy()
                if edit:
                    owners[owned]='DocumentForm'
                    changed.append(owned+'.0')
                    self.assertIn(b'<CommandBarLocation>Bottom',raw)
                    submitted[owned_path]=misplaced.replace(b'<ShowCommandBar>true',b'<ShowCommandBar>false',1).replace(
                        b'<CommandBarLocation>Bottom',b'<CommandBarLocation>None',1)
                    owned_path.write_bytes(submitted[owned_path])
                result,plan=self.prepare_and_plan(owners,names,renamed={catalog:renamed},incoming=relations,
                    relations={oid:relations[oid] for oid in owners if oid in relations})
                self.assertEqual(set(result['plan']['projected_type_name_files']),projected_paths)
                self.assertEqual(result['plan']['native_records'],dict(added=[],removed=[],changed=sorted(changed)))
                self.assertCountEqual(plan['plan']['capture_ids'],owners)
                self.assertEqual({layout:layout.read_bytes() for layout in layouts.values()},submitted)
                if edit:
                    storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
                    (_,_,_,streams),=external_data.iter_native(storage,{owned})
                    compiled=native_form_reader.bundle(native.inflate(streams[owned+'.0']))
                    self.assertEqual(metadata_type_references.type_ids(compiled),references)
                    self.assertEqual(native.val(compiled[2]),native.val(original_forms[owned][2]))

    def test_retargets_extension_form_type_with_unchanged_xml(self):
        self.verify_extension_form_type_retarget('Catalog','CatalogRef','Ref')

    def test_retargets_extension_report_object_type_with_unchanged_xml(self):
        self.verify_extension_form_type_retarget('Report','ReportObject','Object')

    def verify_extension_form_type_retarget(self, target_kind, type_prefix, category):
        import extension_form_relations
        import external_data
        import metadata_type_references
        import native_form_reader
        from native_storage_file import FileStorage

        root,branches=self.add_catalog_and_document(form_kinds=('Document',))
        if target_kind=='Catalog':
            old,_,declaration=branches['Catalog']
        else:
            declaration,=(self.working/'Reports').glob('*.xml')
            old=ET.parse(declaration).getroot()[0].get('uuid')
        document,owned,document_path=branches['Document']
        common_stream,path=next(iter(self.form.items()))
        common=common_stream.removesuffix('.0')
        owned_path,=document_path.with_suffix('').glob('Forms/*/Ext/Form.xml')
        layouts={common:self.working/path,owned:owned_path}
        expected={}
        module=self.working/next(iter(self.module.values()))
        for form,layout in layouts.items():
            self.add_typed_form_attribute(layout,'ReplacementValue',20,type_prefix+'.'+declaration.stem)
            form_module=layout.with_suffix('')/'Module.bsl'
            form_module.parent.mkdir(exist_ok=True)
            shutil.copyfile(module,form_module)
            expected[form]=layout.read_bytes(),form_module.read_bytes()
        seeded=self.folder/'with-catalog-form-type.cfe'
        extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
        self.base=seeded
        source=extension_image.read(seeded)
        with extension_image.open_records(seeded,source) as records:
            originals={form:records[form+'.0'] for form in layouts}
        old_type,=metadata_type_references.type_ids(native_form_reader.bundle(originals[common]))
        names=self.extension_names()
        _,new=self.replace_extension_declaration_identity(declaration)
        raw=declaration.read_bytes()
        for node in ET.fromstring(raw).iter():
            if node.tag.endswith(('}TypeId','}ValueId')):
                raw=raw.replace(node.text.encode(),str(uuid.uuid4()).encode())
        declaration.write_bytes(raw)
        new_type=ET.parse(declaration).findtext(f'.//{{*}}GeneratedType[@category="{category}"]/{{*}}TypeId')
        self.assertIsNotNone(new_type)
        self.assertNotEqual(old_type,new_type)
        names[new]=names[old]
        result,planned=self.prepare_and_plan(
            {root:'Configuration',common:'CommonForm',owned:'DocumentForm',old:target_kind},names,created={new},removed={old},
            incoming={common:{root:1,old:1},owned:{document:1,old:1}},
            relations={common:{root:1,new:1},owned:{document:1,new:1},new:{root:1}})
        self.assertEqual(result['plan']['retargeted_form_types'],{form+'.0':{old_type:new_type} for form in layouts})
        self.assertTrue(layouts.keys()<=set(planned['plan']['capture_ids']))
        storage=external_data.VersionIndex(FileStorage(self.folder/'prepared-storage.bin'))
        for form,_,_,streams in external_data.iter_native(storage,set(layouts)):
            layout=layouts[form]
            self.assertEqual((layout.read_bytes(),(layout.with_suffix('')/'Module.bsl').read_bytes()),expected[form])
            self.assertIn(form+'.0',result['plan']['native_records']['changed'])
            raw=native.inflate(streams[form+'.0'])
            compiled=native_form_reader.bundle(raw)
            self.assertEqual(metadata_type_references.type_ids(compiled),{new_type})
            previous_module=native.val(native_form_reader.bundle(originals[form])[2])
            self.assertTrue(previous_module.strip())
            self.assertEqual(native.val(compiled[2]),previous_module)
            modified=raw.replace(native.render(compiled[2]).encode(),b'""',1)
            self.assertNotEqual(raw,modified)
            with self.assertRaisesRegex(ValueError,'beyond its verified TypeId substitutions'):
                extension_form_relations.verify_type_substitution(form+'.0',originals[form],modified,{old_type:new_type})

    def test_existing_extension_common_form_removes_generated_report_type(self):
        self.verify_report_type_edit(True)

    def test_existing_extension_common_form_can_release_report_in_same_packet(self):
        self.verify_report_type_edit(True,delete_report=True)

    def test_extension_report_removal_rejects_another_retained_reference(self):
        from agent_cli import CLIError

        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.verify_report_type_edit(True,delete_report=True,remaining_reference=True)
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def test_existing_extension_common_form_rejects_an_unverified_reference_change(self):
        from agent_cli import CLIError

        self.versioned_source()
        key,layout=next(iter(self.form.items()))
        oid=key.partition('.')[0]
        report,=(self.working/'Reports').glob('*.xml')
        report_type=ET.parse(report).findtext('.//{*}GeneratedType[@category="Object"]/{*}TypeId')
        self.assertIsNotNone(report_type)
        self.add_report_attribute(self.working/layout,report.stem)
        form_ids=external_dependencies.form_ids

        def unexpected_reference(raw):
            references=form_ids(raw)
            if report_type in references:
                references.add('11223344-2222-4422-8222-222222222222')
            return references

        with patch.object(external_dependencies,'form_ids',side_effect=unexpected_reference):
            with self.assertRaisesRegex(CLIError,'Extension form references changed outside verified types'):
                self.prepare_and_plan({oid:'CommonForm'},self.extension_names())
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def verify_report_type_edit(self, remove, *, delete_report=False, remaining_reference=False):
        self.versioned_source()
        root=extension_image.read(self.base).manifest.root_id
        key,layout=next(iter(self.form.items()))
        oid=key.partition('.')[0]
        module=next(iter(self.module)).partition('.')[0]
        report,=(self.working/'Reports').glob('*.xml')
        report_id=ET.parse(report).getroot()[0].get('uuid')
        original=self.add_report_attribute(self.working/layout,report.stem)
        prior={module:0}
        expected={root:1,module:0,report_id:1}
        if remove:
            seeded=self.folder/'with-report-type.cfe'
            extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
            self.base=seeded
            (self.working/layout).write_bytes(original)
            prior[report_id]=1
            del expected[report_id]
        names=self.extension_names()
        owners={oid:'CommonForm'}
        incoming={oid:prior}
        removed=[]
        changed={key}
        if delete_report:
            config=self.working/'Configuration.xml'
            registration=f'<Report>{report.stem}</Report>'.encode()
            config.write_bytes(re.sub(rb'(?m)^[\t ]*'+re.escape(registration)+rb'\r?\n',b'',config.read_bytes(),count=1))
            report.unlink()
            owners.update({root:'Configuration',report_id:'Report'})
            removed.append(report_id)
            changed.add(root)
        if remaining_reference:
            incoming[module]={report_id:1}
        result,planned=self.prepare_and_plan(owners,names,removed=removed,incoming=incoming,relations={oid:expected})
        self.assertCountEqual(result['plan']['changed_ids'],owners.keys()-set(removed))
        delta=result['plan']['native_records']
        self.assertEqual(delta['added'],[])
        self.assertCountEqual(delta['changed'],changed)
        self.assertEqual(delta['removed'],removed)
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def remove_report_and_common_form(self, *, report_modules=False):
        self.versioned_source()
        if report_modules:
            report,=(self.working/'Reports').glob('*.xml')
            modules=report.with_suffix('')/'Ext'
            modules.mkdir(parents=True)
            for name in ('ObjectModule.bsl','ManagerModule.bsl'):
                (modules/name).write_bytes(b'// CRS report module\r\n')
            seeded=self.folder/'with-report-modules.cfe'
            extension_preparation.prepare(dict(self.request(),output_cfe=str(seeded)))
            self.base=seeded
            self.working=self.folder/'with-report-modules'
            subprocess.run([EXE,'cf','export',str(self.base),str(self.working),'--platform',self.platform],
                           check=True,capture_output=True)
        root=extension_image.read(self.base).manifest.root_id
        configuration=self.working/'Configuration.xml'
        root_xml=configuration.read_bytes()
        owners={root:'Configuration'}
        names={root:ET.parse(configuration).findtext('.//{*}Properties/{*}Name')}
        for folder,kind in (('Reports','Report'),('CommonForms','CommonForm')):
            declaration,=(self.working/folder).glob('*.xml')
            oid=ET.parse(declaration).getroot()[0].get('uuid')
            owners[oid]=kind
            names[oid]=declaration.stem
            registration=f'<{kind}>{declaration.stem}</{kind}>'.encode()
            root_xml,count=re.subn(rb'(?m)^[\t ]*'+re.escape(registration)+rb'\r?\n',b'',root_xml,count=1)
            self.assertEqual(count,1)
            declaration.unlink()
            exported_files=declaration.with_suffix('')
            if exported_files.exists():
                shutil.rmtree(exported_files)
        configuration.write_bytes(root_xml)
        return root,owners,names

    def test_removes_extension_report_and_common_form_in_one_packet(self):
        root,owners,names=self.remove_report_and_common_form(report_modules=True)
        removed=owners.keys()-{root}
        result,planned=self.prepare_and_plan(owners,names,removed=removed)
        self.assertEqual(result['plan']['changed_ids'],[root])
        self.assertCountEqual(result['plan']['removed_ids'],removed)
        report,=(oid for oid in removed if owners[oid]=='Report')
        self.assertCountEqual(result['plan']['native_records']['removed'],
                              [*removed,next(iter(self.form)),report+'.0',report+'.2'])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)

    def test_removed_extension_common_form_keeps_incoming_reference_guard(self):
        from agent_cli import CLIError

        root,owners,names=self.remove_report_and_common_form()
        removed=owners.keys()-{root}
        form=next(iter(self.form)).partition('.')[0]
        module=next(iter(self.module)).partition('.')[0]
        with self.assertRaisesRegex(CLIError,'Final extension has incoming deletion references'):
            self.prepare_and_plan(owners,names,removed=removed,incoming={module:{form:0}})
        self.assertFalse((self.folder/'prepared'/'prepared.json').exists())

    def prepare_and_plan(self,owners,names,*,created=(),removed=(),incoming=None,positions=None,relations=None,collections=None,
                         features=None,requested_only=(),source_positions=None,renamed=None,resource_cf=None,
                         retained_collections=None,retained_assignments=None,repacked_modules=(),expected_bodies=None):
        import agent_cli
        import commit_artifacts
        import commit_inspection
        import configuration_version
        import extension_property_states
        import external_data
        import metadata_context
        import native_collections
        from native_storage_file import FileStorage
        import packet_builder
        import repository_metadata
        from test_agent_mcp import connection_config, repository_socket
        from test_repository_objects import Q, element
        from test_extension_repository_base import archive_for_cfe
        from test_repository_cache import NEW, REPO, OLD, joined_snapshots, snapshot

        positions=positions or {}
        relations=relations or {}
        collections=collections or {}
        features=features or {}
        renamed=renamed or {}
        retained_collections=retained_collections or {}
        retained_assignments=retained_assignments or {}
        expected_bodies=expected_bodies or {}
        archive=self.folder/'repository-version.bin'
        form_id=next(iter(self.form)).partition('.')[0]
        archive_for_cfe(self.base,archive,kinds={form_id:'CommonForm',**owners},names=names,incoming=incoming,
                        positions=source_positions)
        index=external_data.VersionIndex(FileStorage(archive))
        originals={}
        bodies={}
        sources={}
        for oid,saved,body,_ in external_data.iter_native(index,set(owners)):
            header=saved[0]
            row=packet_builder.description(header,repository_metadata.version_bytes(header,7),
                                           repository_metadata.version_bytes(header,8))
            sources[oid]=dict(row,version=1,own_version=1,deleted=False)
            originals[oid]=saved
            bodies[oid]=body

        mismatched_source = None
        source_reads=set(requested_only)
        inspected_sources=[]

        def reply(call):
            root=ET.Element(Q+'call_return')
            method=call.get('name')
            if method=='DevDepot_depotInfo':
                element(root,'ok','true')
                element(element(element(root,'info'),'info'),'depotID',REPO)
            elif method=='DevDepot_latestVerID':
                element(root,'verID',NEW)
            elif method=='DevDepot_devObjectsVersionEx':
                self.assertEqual(call.find(f'{Q}params/{Q}verNum').get('value'),'-1')
                element(element(root,'info'),'file').text=base64.b64encode(archive.read_bytes()).decode('ascii')
            elif method=='DevDepot_updateObjects':
                params=call.find(Q+'params')
                self.assertEqual(params.find(Q+'clientVerID').get('value'),NEW)
                snapshots=[]
                for row in params.findall(f'{Q}changes/{Q}value'):
                    oid=row.find(Q+'first').get('value')
                    self.assertIn(oid,source_reads)
                    inspected_sources.append(oid)
                    self.assertFalse(list(row.find(f'{Q}second/{Q}externals')))
                    body=native.inflate(bodies[oid])
                    if oid==mismatched_source:
                        body+=b' changed'
                    snapshots.append(snapshot(oid,originals[oid],body))
                element(element(root,'snapshots'),'data').text=joined_snapshots(snapshots)
            elif method=='DevDepot_devObjectsStatistic':
                group=element(root,'statMap')
                for oid,row in sources.items():
                    item=element(group,'value')
                    element(item,'first',oid)
                    element(element(item,'second'),'verNum',row['version'])
            elif method=='DevDepot_versionObjects':
                group=element(root,'objects')
                for oid,row in sources.items():
                    item=element(group,'value')
                    element(item,'first',oid)
                    info=element(element(item,'second'),'info')
                    identity=element(info,'_super')
                    element(identity,'id',oid)
                    element(identity,'classID',row['class_id'])
                    fields=dict(parentID='parent_id',ownerID='owner_id',verNum='version',
                                selfVerNum='own_version',name='name',pos='pos')
                    for field,key in fields.items():
                        element(info,field,row[key])
                    element(info,'removed','false')
                    version=element(info,'version')
                    element(version,'original',row['original'])
                    element(version,'local',row['local'])
            elif method=='UserManager_depotUserByName':
                user=element(root,'user')
                info=element(user,'info')
                element(info,'id',OLD)
                element(info,'rights','3')
                element(user,'removed','false')
            return 200,ET.tostring(root,encoding='utf-8')

        methods=dict.fromkeys(('DevDepot_depotInfo','DevDepot_latestVerID','DevDepot_devObjectsVersionEx',
                               'DevDepot_devObjectsStatistic','DevDepot_versionObjects',
                               'DevDepot_updateObjects','UserManager_depotUserByName'),reply)
        output=self.folder/'prepared'
        params=dict(base_cfe=str(self.base),directory=str(self.working),output_directory=str(output))
        if resource_cf is not None:
            params['resource_cf']=str(resource_cf)
        request=agent_cli.validate(dict(schema=1,profile='lab',action='changes.prepare',params=params))
        output.mkdir()

        prepared_records={}
        prepare=extension_commit.prepare

        def capture(binding,candidate,image,changes,**options):
            prepared_records.update(extension_image.read_packed(candidate,image,set(changes)&image.records.keys()))
            return prepare(binding,candidate,image,changes,**options)

        with repository_socket('tcp',methods) as (url,calls), \
                patch.dict(os.environ,CRS_MCP_EMPTY_PASSWORD=''), \
                patch.object(extension_commit,'prepare',side_effect=capture), \
                patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
            cfg=connection_config(self.folder,url)
            settings=json.loads(cfg.read_text(encoding='utf-8'))
            settings['repositories']['lab']['platform']=self.platform
            settings['runtime']['ibcmd']=EXE
            cfg.write_text(json.dumps(settings),encoding='utf-8')
            config=agent_cli.configuration(cfg,'lab',request['action'],request['params'])
            result=agent_cli.enrich(request,agent_cli.backend(request,config),config)
            self.assertTrue(result['has_changes'])
            self.assertEqual(assemble.call_count,1)
            graph,packet_objects=assemble.call_args.args
            graph_descriptors={native.val(key):fields for key,fields in zip(graph[0][1::2],graph[0][2::2])}
            self.assertTrue(graph_descriptors.keys().isdisjoint(removed))
            self.assertEqual({row.object_id for row in packet_objects},set(owners)-set(removed)-set(requested_only)|set(created))
            candidate_streams={key:blob for key,blob in prepared_records.items() if '.' in key}
            self.assertLessEqual(set(repacked_modules),candidate_streams.keys())
            expected_streams={key:native.compress(native.inflate(blob),mem_level=9) if key in repacked_modules else blob
                              for key,blob in candidate_streams.items()}
            self.assertEqual(dict(pair for row in packet_objects for pair in row.externals),expected_streams)
            artifact=commit_artifacts.artifact(output)
            source_reads.update(row['object_id'] for row in artifact['packet']['externals'] if row['action']==0)
            self.assertCountEqual(artifact['sources'],[row for oid,row in sources.items() if oid not in requested_only])
            self.assertEqual(artifact['packet']['source_metadata_revision'],6)
            storage=self.folder/'prepared-storage.bin'
            with Path(result['packet_file']).open('rb') as packet:
                configuration_version._extract_packet_storage(packet,storage)
            payload=external_data.VersionIndex(FileStorage(storage))
            for proof in artifact['packet']['verification']:
                if proof['id'] in renamed:
                    self.assertEqual(proof['metadata_name'],renamed[proof['id']])
                commit_artifacts.verify_contents(payload,proof['id'],proof,source_metadata_revision=6)
            if requested_only:
                self.assertTrue(payload.entries.keys().isdisjoint(requested_only))
                proof_list=artifact['packet']['retained_language_verification']
                self.assertEqual({row['id'] for row in proof_list},set(requested_only))
                for proof in proof_list:
                    oid=proof['id']
                    saved=list(originals[oid][0])
                    saved[10]=native.atom(positions[oid])
                    packet_builder.commit_metadata(saved,bytes.fromhex(sources[oid]['original']),bytes.fromhex(sources[oid]['local']))
                    self.assertEqual(native.render(graph_descriptors[oid]),native.render(packet_builder.descriptor(saved)))
                    commit_artifacts.verify_contents(index,oid,proof,source_metadata_revision=6)
                for section in (8,9):
                    self.assertLessEqual(set(requested_only),{native.val(key) for key in graph[section][1::2]})
                root_proof,=(proof for proof in artifact['packet']['verification'] if 'unordered_children' in proof)
                root_id=root_proof['id']
                (_,docs,packed,_),=external_data.iter_native(payload,{root_id},stream_filter=lambda *_:False)
                if not created and not removed:
                    docs[0][12]=originals[root_id][0][12]
                self.assertTrue(commit_artifacts.verified_children(docs[0],native.inflate(packed),root_proof['children'],
                    'Configuration',native_children=root_proof.get('native_children'),unordered=root_proof['unordered_children']))
                current={row['id']:row for row in artifact['packet']['descriptions']}
                retained={oid:sources[oid].copy() for oid in requested_only}

                class Readback:
                    def descriptions(self, ids, *, allow_missing):
                        return {oid:retained[oid] for oid in ids}

                    def readback_snapshots(self, descriptions, version, streams):
                        for oid in descriptions:
                            yield oid,index if oid in retained else payload,None

                    def check_version(self, version):
                        pass

                commit_inspection.verify_retained_source_records(Readback(),artifact['packet'],sources,NEW)
                commit_inspection.verify_native_readback(Readback(),artifact['packet'],NEW,current)
                changed_language=next(iter(retained))
                retained[changed_language]['version']+=1
                with self.assertRaises(commit_artifacts.PacketContentMismatch) as mismatch:
                    commit_inspection.verify_retained_source_records(Readback(),artifact['packet'],sources,NEW)
                self.assertEqual(mismatch.exception.details,
                                 dict(status='mismatch',object_id=changed_language,field='version'))
                with self.assertRaises(commit_inspection.NativeReadbackMismatch):
                    commit_inspection.verify_native_readback(Readback(),artifact['packet'],NEW,current)
            for record in packet_objects:
                observed=repository_metadata.documents(record.metadata,record.object_id)[0]
                if record.object_id in relations:
                    expected=relations[record.object_id]
                    self.assertEqual(native.metadata_relations(observed[14]),expected)
                    self.assertIn(native.render(native.graph_relations(record.object_id,observed[14])),
                                  [native.render(row) for row in graph[2][1:]])
                    if removed and record.object_id in originals:
                        source_relations=originals[record.object_id][0][14]
                        self.assertIn(native.render(native.graph_relations(record.object_id,source_relations)),
                                      [native.render(row) for row in graph[11][1:]])
                    retained=set(expected)-set(owners)-set(created)
                    feature_refs=retained-index.entries.keys()
                    if feature_refs:
                        import native_configuration_reader

                        root_id=extension_image.read(self.base).manifest.root_id
                        (_,_,root_body,_),=external_data.iter_native(index,{root_id},stream_filter=lambda *_:False)
                        docs=native.Parser(native.inflate(root_body).decode('utf-8-sig')).documents()
                        groups=native_configuration_reader.contained_objects(
                            docs,root_id,self.platform,include_extension=True)
                        self.assertLessEqual(feature_refs,set(groups.values()))
                        self.assertTrue(feature_refs.isdisjoint(graph_descriptors))
                    for dependency,prior,_,_ in external_data.iter_native(
                            index,retained-feature_refs,stream_filter=lambda *_:False):
                        header=list(prior[0])
                        packet_builder.commit_metadata(header,repository_metadata.version_bytes(header,7),
                                                       repository_metadata.version_bytes(header,8))
                        self.assertEqual(native.render(graph_descriptors[dependency]),
                                         native.render(packet_builder.descriptor(header)))
                if record.object_id in created:
                    self.assertEqual(record.body,prepared_records[record.object_id])
                    self.assertEqual(repository_metadata.stream_versions(observed),
                                     {key:hashlib.sha1(blob).hexdigest() for key,blob in record.externals})
                    continue
                saved=originals[record.object_id][0]
                if record.object_id in expected_bodies:
                    actual=native.Parser(native.inflate(record.body).decode('utf-8-sig')).documents()
                    self.assertEqual(native.render(actual),native.render(expected_bodies[record.object_id]))
                elif record.object_id in retained_collections:
                    orders=retained_collections[record.object_id]
                    source,target=(native.inflate(blob) for blob in (bodies[record.object_id],record.body))
                    kind=owners[record.object_id]
                    assignments=retained_assignments.get(record.object_id,{})
                    if kind=='Subsystem':
                        masked=[]
                        for raw in (source,target):
                            docs,common,_,_=extension_property_states.native_state(raw,record.object_id)
                            marker=extension_property_states.SUBSYSTEM_COLLECTION_STATE
                            masked.append(extension_property_states.write_states(docs,common,{marker:None}))
                        source,target=masked
                    if assignments:
                        normalized=[]
                        for side,raw in enumerate((source,target)):
                            docs,common,_,flags=extension_property_states.native_state(raw,record.object_id)
                            values=extension_property_states.native_assignments(docs,record.object_id,kind,flags)
                            expected={field:pair[side] for field,pair in assignments.items() if pair[side] is not None}
                            self.assertEqual(values,expected)
                            extension_property_states.write_assignment_slots(docs,record.object_id,kind,{})
                            state_ids=(extension_property_states.STATE_IDS[field] for field in assignments)
                            normalized.append(extension_property_states.write_states(docs,common,dict.fromkeys(state_ids)))
                        source,target=normalized
                    prior,final=(native_collections.groups(raw,record.object_id,kind,self.platform) for raw in (source,target))
                    self.assertEqual(final[1],prior[1]|orders)
                    masked=[native_collections.splice(raw,text,[(nodes[cls].start,nodes[cls].end,'') for cls in orders])
                            for raw,(text,_,nodes) in zip((source,target),(prior,final))]
                    self.assertEqual(*masked)
                else:
                    self.assertEqual(record.body,prepared_records.get(record.object_id,bodies[record.object_id]))
                slots=(1,2,3,4,9,10,13,14,15,16) if created or removed else (1,2,3,4,9,10,12,13,14,15,16)
                for slot in slots:
                    if slot==9 and record.object_id in renamed:
                        self.assertEqual(native.val(observed[slot]),renamed[record.object_id])
                        continue
                    if slot==14 and record.object_id in relations:
                        continue
                    if slot==13 and record.object_id in features:
                        expected=features[record.object_id]
                        self.assertEqual([native.val(value) for value in observed[13][1:]],expected)
                        row,=(row for row in graph[1][1:] if native.val(row[0])==record.object_id)
                        self.assertEqual(native.render(row[1:]),native.render(observed[13]))
                        continue
                    if slot==10 and record.object_id in positions:
                        self.assertEqual(native.val(observed[slot]),str(positions[record.object_id]))
                        continue
                    if slot==12 and record.object_id in collections:
                        self.assertEqual(metadata_context.child_groups(observed),collections[record.object_id])
                        continue
                    self.assertEqual(native.render(observed[slot]),native.render(saved[slot]))
                self.assertEqual(repository_metadata.version_bytes(saved,7),repository_metadata.version_bytes(observed,7))
                self.assertNotEqual(repository_metadata.version_bytes(saved,8),repository_metadata.version_bytes(observed,8))
                versions=repository_metadata.stream_versions(saved)
                for key in result['plan']['native_records']['removed']:
                    versions.pop(key,None)
                versions.update({key:hashlib.sha1(blob).hexdigest() for key,blob in record.externals})
                self.assertEqual(repository_metadata.stream_versions(observed),versions)
            planned=agent_cli.agent_commit(dict(action='changes.plan',profile='lab',
                params=dict(prepared_directory=str(output),comment='Local extension test')),config)
            self.assertTrue(planned['plan']['ready'],planned)
            self.assertCountEqual(planned['plan']['capture_ids'],set(owners)-set(requested_only))
            self.assertEqual({row['id'] for row in planned['plan'].get('requested_only_languages',())},set(requested_only))
            for row in planned['plan'].get('requested_only_languages',()):
                self.assertEqual((row['original'],row['local']),(sources[row['id']]['original'],sources[row['id']]['local']))
                self.assertEqual(row['pos'],positions[row['id']])
            self.assertFalse(planned['executed'] or planned['captured'] or planned['committed'])
            if requested_only:
                mismatched_source=min(requested_only)
                plan_request=dict(action='changes.plan',profile='lab',
                    params=dict(prepared_directory=str(output),comment='Local extension test'))
                with self.assertRaisesRegex(agent_cli.CLIError, f'body_sha256 .*source snapshot: {mismatched_source}'):
                    agent_cli.agent_commit(plan_request,config)
                with self.assertRaisesRegex(agent_cli.CLIError, 'Commit was not confirmed'):
                    agent_cli.agent_commit(dict(action='changes.commit',profile='lab',params=dict(
                        plan_file=planned['plan_file'],approved_plan_sha256=planned['plan_sha256'],execute=True)),config)
                operation=Path(planned['plan']['operation_directory'])
                execution=commit_artifacts.unseal(operation/'result.json')
                self.assertEqual(execution['phase'],'preflight_failed')
                self.assertFalse(execution['committed'])
                self.assertEqual(execution['packet_preflight'],
                    dict(status='mismatch',object_id=mismatched_source,field='body_sha256'))
        observed=[call.get('name') for _,call,_ in calls]
        self.assertEqual(observed.count('DevDepot_devObjectsVersionEx'),1)
        self.assertCountEqual(inspected_sources,list(source_reads)*(3 if requested_only else 1))
        self.assertLessEqual(set(observed),methods.keys())
        return result,planned
