"""Whole native assets cannot silently disappear from complete CF exports."""
import base64
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.formats import cf_container
from crs_tools.exports import export_coverage as coverage
from crs_tools.build import ibcmd_backend
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import native_streams
from crs_tools.metadata import native_configuration_reader

OID='11111111-1111-4111-8111-111111111111'


class ExportCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures=Path(__file__).parent/'fixtures'
        saved=json.loads((fixtures/'native_multistream_form.json').read_text(encoding='utf-8'))
        cls.form=json.loads(zlib.decompress(base64.b64decode(saved['zlib'])))
        cls.module=base64.b64decode(json.loads((fixtures/'native_module.json').read_text(encoding='utf-8'))['stream'])

    def check(self,kind,streams,files,path='Catalogs/Test.xml',node=None):
        image={OID+suffix:raw for suffix,raw in streams.items()}
        coverage.require_complete_export(image,{OID:dict(kind=kind,path=path,node=node)},files)

    def test_opaque_recalculation_removal_identifies_native_generated_pairs(self):
        from crs_tools.metadata import compiled_graph
        from crs_tools.metadata import metadata_identifiers
        from crs_tools.changes import opaque_root_removals

        fixture=json.loads((Path(__file__).parent/'fixtures'/'native_recalculation_module.json').read_text(encoding='utf-8'))
        oid=fixture['object_id']
        body=base64.b64decode(fixture['body'])
        node=ET.fromstring(fixture['xml'])[0]
        data=dict(objects={oid:dict(parent_id=OID,class_id=metadata_identifiers.class_id('Recalculation'),
                                   definition=None,entries=[oid,oid+'.0'])})
        proof=opaque_root_removals.prove(data,{oid:body},{oid},'8.5.1.1529')[oid]
        self.assertEqual(set(proof['generated']),compiled_graph.generated(dict(node=node)))
        self.assertEqual(len(proof['generated']),6)
        self.assertEqual(proof['children'],{})
        invalid=body.replace(b'{0,\r\n{3,',b'{1,\r\n{3,',1)
        self.assertNotEqual(invalid,body)
        with self.assertRaisesRegex(ValueError,'common identity container'):
            opaque_root_removals.prove(data,{oid:invalid},{oid},'8.5.1.1529')

    def test_opaque_template_removal_requires_the_measured_header(self):
        from crs_tools.metadata import metadata_identifiers
        from crs_tools.changes import opaque_root_removals

        identity=f'{{3,{{1,0,{OID}}},"TextDocument",{{0}},"",0,0,{s.ZERO},0}}'
        headers={'CommonTemplate':f'{{4,{identity},4}}','Template':f'{{2,4,{identity}}}'}
        for kind,header in headers.items():
            with self.subTest(kind=kind):
                data=dict(objects={OID:dict(parent_id=s.ZERO,class_id=metadata_identifiers.class_id(kind),
                                            entries=[OID,OID+'.0'])})
                body=f'{{1,{header},0}}'.encode('utf-8-sig')
                proof=opaque_root_removals.prove(data,{OID:body},{OID},'8.5.1.1529')[OID]
                self.assertEqual((proof['name'],proof['generated']),('TextDocument',[]))
                unexpected=f'{{1,{header},1,{{0}}}}'.encode('utf-8-sig')
                with self.assertRaisesRegex(ValueError,'Unsupported reference type native layout'):
                    opaque_root_removals.prove(data,{OID:unexpected},{OID},'8.5.1.1529')

    def test_root_picture_decoder_requires_the_exact_binary_inventory(self):
        from crs_tools.exports import root_asset_export

        route=native_streams.routes('Configuration')['.2'];name=route['path']
        raw=b'<ExtPicture xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" version="2.21"><Picture><xr:Abs>Picture.png</xr:Abs></Picture></ExtPicture>'
        with tempfile.TemporaryDirectory() as directory:
            output=Path(directory);primary=output/name;binary=primary.with_suffix('')/'Picture.png'
            binary.parent.mkdir(parents=True);primary.write_bytes(raw)
            with self.assertRaisesRegex(ValueError,'binary inventory'):
                root_asset_export.read_bundle(output,route,[name])
            binary.write_bytes(b'test PNG payload')
            self.assertEqual(root_asset_export.read_bundle(output,route,[name]),{name:raw,'Ext/Splash/Picture.png':binary.read_bytes()})
            (binary.parent/'unexpected.bin').write_bytes(b'extra')
            with self.assertRaisesRegex(ValueError,'binary inventory'):
                root_asset_export.read_bundle(output,route,[name])

    def test_compound_index_correction_binds_only_descendants_of_known_resources(self):
        for tag,namespace in [('Help','extrnprops'),('ExtPicture','extrnprops'),('Form','logform')]:
            primary='Objects/Test/Ext/'+tag+'.xml';child=primary[:-4]+'/data.bin'
            raw=('<'+tag+' xmlns="http://v8.1c.ru/8.3/xcf/'+namespace+'" version="2.21"/>').encode()
            with self.subTest(tag=tag):
                result=coverage.companion_outputs({OID+'.0':[primary]},[primary,child,primary[:-4]+'Other/data.bin'],lambda name:raw)
                self.assertEqual(result,{OID+'.0':[primary,child]})

    def test_compound_index_does_not_infer_ownership_from_arbitrary_xml(self):
        primary='Objects/Test/Ext/Picture.xml';paths=[primary,primary[:-4]+'/data.bin']
        for raw in (b'<ExtPicture version="2.21"/>',b'<ExtPicture xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="99"/>',
                    b'<Unknown xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>'):
            self.assertEqual(coverage.companion_outputs({OID+'.0':[primary]},paths,lambda name:raw),{OID+'.0':[primary]})

    def test_compound_index_rejects_competing_owners_and_entities(self):
        primary='Objects/Test/Ext/Picture.xml';child=primary[:-4]+'/data.bin'
        raw=b'<ExtPicture xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>'
        with self.assertRaisesRegex(ValueError,'competing native owners'):
            coverage.companion_outputs({OID+'.0':[primary],OID+'.1':[child]},[primary,child],lambda name:raw)
        with self.assertRaisesRegex(ValueError,'Unsafe compound'):
            coverage.companion_outputs({OID+'.0':[primary]},[primary,child],lambda name:b'<!DOCTYPE Test>'+raw)

    def test_fully_bound_companions_do_not_reread_the_primary(self):
        primary='Objects/Test/Ext/Form.xml';paths=[primary,primary[:-4]+'/Module.bsl']
        def read(name):raise AssertionError('No missing ownership')
        self.assertEqual(coverage.companion_outputs({OID+'.0':paths},paths,read),{OID+'.0':paths})

    def test_bootstrap_route_accepts_known_resources_without_opening_unknown_or_deferred_formats(self):
        for kind,suffix,codec in [('CommonPicture','.0','Picture'),('XDTOPackage','.0','RawBinary'),('ScheduledJob','.0','Deferred'),
                                  ('Catalog','.1','Help'),('Configuration','.8','HomePageWorkArea'),('BusinessProcess','.7','Flowchart'),
                                  ('AccumulationRegister','.3','Aggregates'),('Configuration','.b','ClientApplicationInterface')]:
            with self.subTest(kind=kind):
                self.assertEqual(native_streams.bootstrap_route({OID:dict(kind=kind)},OID+suffix)['codec'],codec)
        for kind,suffix in [('Configuration','.4'),('Catalog','.future')]:
            with self.subTest(kind=kind,suffix=suffix):
                self.assertIsNone(native_streams.bootstrap_route({OID:dict(kind=kind)},OID+suffix))
        self.assertIsNone(native_streams.bootstrap_route({},OID+'.0'))

    def test_flowchart_picture_coverage_requires_the_declared_file(self):
        primary='BusinessProcesses/Test/Ext/Flowchart.xml'
        picture='BusinessProcesses/Test/Ext/Flowchart/Items/Start/Picture.png'
        raw=(b'<GraphicalSchema xmlns="http://v8.1c.ru/8.3/xcf/scheme" version="2.21">'
             b'<Items><Start><Properties><Name>Start</Name><Picture>'
             b'<Abs xmlns="http://v8.1c.ru/8.3/xcf/readable">Picture.png</Abs>'
             b'</Picture></Properties></Start></Items></GraphicalSchema>')
        stream=OID+'.7'
        self.assertEqual(coverage.companion_outputs({stream:[primary]},[primary,picture],lambda _:raw),
                         {stream:[primary,picture]})
        with self.assertRaisesRegex(ValueError,'picture inventory differs'):
            coverage.companion_outputs({stream:[primary]},[primary],lambda _:raw)
        with self.assertRaisesRegex(ValueError,'asset filename'):
            coverage.companion_outputs({stream:[primary]},[primary],lambda _:raw.replace(b'Picture.png',b'../Picture.png'))

    def test_measured_module_container_requires_bsl_and_binary_module_requires_bin(self):
        self.assertTrue(coverage._module(self.module))
        path='Catalogs/Test/Ext/ObjectModule.bsl'
        with self.assertRaisesRegex(ValueError,'omitted native asset.*ObjectModule.bsl'):
            self.check('Catalog',{'.0':self.module},{})
        self.check('Catalog',{'.0':self.module},{path:b'exported'})
        with self.assertRaisesRegex(ValueError,'ObjectModule.bin'):
            self.check('Catalog',{'.0':b'protected'},{path:b'exported'})
        self.check('Catalog',{'.0':b'protected'},{path[:-3]+'bin':b'protected'})

    def test_native_recalculation_module_is_required_and_classified_without_property_writers(self):
        case=json.loads(Path(__file__).parent.joinpath('fixtures/native_recalculation_module.json').read_text(encoding='utf-8'))
        oid=case['object_id'];raw=base64.b64decode(case['stream']);module=base64.b64decode(case['module'])
        path=str(Path(case['path']).with_suffix('')/'Ext/RecordSetModule.bsl').replace('\\','/')
        record=dict(kind='Recalculation',path=case['path'],node=ET.fromstring(case['xml'])[0])
        self.assertEqual(native_streams.roles('Recalculation',oid,[oid+'.0',oid+'.extra']),
                         {oid+'.0':'module',oid+'.extra':'opaque'})
        self.assertEqual(coverage._module(raw).replace('\r\n','\n'),module.decode('utf-8-sig').replace('\r\n','\n'))
        coverage.require_complete_export({oid+'.0':raw},{oid:record},{path:module})
        with self.assertRaisesRegex(ValueError,'omitted native asset.*RecordSetModule.bsl'):
            coverage.require_complete_export({oid+'.0':raw},{oid:record},{})
        with self.assertRaisesRegex(ibcmd_backend.ExportMismatch,'omitted native asset.*RecordSetModule.bsl'):
            ibcmd_backend.require_complete_export({oid+'.0':raw},{oid:record},{})

    def test_known_empty_module_and_command_interface_can_be_omitted(self):
        self.check('Catalog',{'.0':b'\xef\xbb\xbf'},{})
        self.check('Subsystem',{'.1':b'{7,0,0,0,0,0,0}'},{})
        with self.assertRaisesRegex(ValueError,'CommandInterface.xml'):
            self.check('Subsystem',{'.1':b'{7,1,0,0,0,0,0}'},{})

    def test_main_section_interface_is_omitted_only_when_confirmed_empty(self):
        self.check('Configuration',{'.9':b'{7,0,0,0,0,0,0}'},{},'Configuration.xml')
        fixture=json.loads(Path(__file__).parent.joinpath('fixtures/native_main_section_interface.json').read_text())
        raw=base64.b64decode(fixture['native']);path='Ext/MainSectionCommandInterface.xml'
        with self.assertRaisesRegex(ValueError,'omitted native asset.*MainSectionCommandInterface.xml'):
            self.check('Configuration',{'.9':raw},{},'Configuration.xml')
        self.check('Configuration',{'.9':raw},{path:fixture['xml'].encode()},'Configuration.xml')
        for invalid in (b'{7,0}',b'{7,0,0,0,0,0,0,0}',b'{6,0,0,0,0,0,0}'):
            with self.subTest(raw=invalid),self.assertRaisesRegex(ValueError,'MainSectionCommandInterface.xml'):
                self.check('Configuration',{'.9':invalid},{},'Configuration.xml')

    def test_home_page_and_exchange_content_require_their_complete_xml_files(self):
        fixture=json.loads(Path(__file__).parent.joinpath('fixtures/native_resource_references.json').read_text())
        for role,kind,suffix,path,definition in [('home-page','Configuration','.8','Ext/HomePageWorkArea.xml','Configuration.xml'),
                ('exchange-plan-content','ExchangePlan','.1','ExchangePlans/Test/Ext/Content.xml','ExchangePlans/Test.xml')]:
            raw=base64.b64decode(fixture['streams'][role]['native'])
            with self.subTest(role=role):
                with self.assertRaisesRegex(ValueError,'omitted native asset'):
                    self.check(kind,{suffix:raw},{},definition)
                self.check(kind,{suffix:raw},{path:b'<Resource/>'},definition)

    def test_standalone_resource_remains_required_when_compiler_skips_it(self):
        fixture=json.loads(Path(__file__).parent.joinpath('fixtures/native_standalone_content.json').read_text())
        raw=base64.b64decode(fixture['stream']['native']);path='Ext/StandaloneConfigurationContent.bin'
        with self.assertRaisesRegex(ValueError,'omitted native asset.*StandaloneConfigurationContent.bin'):
            self.check('Configuration',{'.f':raw},{},'Configuration.xml')
        self.check('Configuration',{'.f':raw},{path:fixture['xml'].encode()},'Configuration.xml')

    def test_format16_module_container_and_empty_container_text(self):
        for raw in (b'',b'Procedure Test()\nEndProcedure'):
            output=io.BytesIO();writer=cf_container.Container64();writer.file=output;writer.write_header(1)
            with tempfile.TemporaryFile() as source:
                source.write(raw);source.seek(0);writer.add_file(source,'text')
            writer.write_table_off_content()
            self.assertEqual(coverage._module(output.getvalue()),raw.decode())
            if not raw:self.check('Catalog',{'.0':output.getvalue()},{})

    def test_real_form_module_is_required_in_addition_to_interface(self):
        raw=base64.b64decode(self.form['streams'][self.form['object_id']+'.0'])
        files={'Catalogs/Test/Ext/Form.xml':b'<Form/>'}
        with self.assertRaisesRegex(ValueError,'Ext/Form/Module.bsl'):
            self.check('Form',{'.0':raw},files)
        files['Catalogs/Test/Ext/Form/Module.bsl']=b'exported'
        self.check('Form',{'.0':raw},files)
        form=coverage._group(raw);form[2]=s.atom('',True)
        files.pop('Catalogs/Test/Ext/Form/Module.bsl')
        self.check('CatalogForm',{'.0':s.native_body_bytes([form])},files)

    def test_form_interface_empty_native_fields_do_not_affect_module_detection(self):
        raw=b'{4,{59,0,,{1,2}},"Procedure Test()\nEndProcedure",0}'
        self.assertEqual(coverage._form_module(raw),'Procedure Test()\nEndProcedure')
        with self.assertRaisesRegex(ValueError,'module slot'):
            coverage._form_module(b'{4,{59,0},0,0}')

    def test_legacy_form_module_must_still_be_exported(self):
        raw=b'\xef\xbb\xbf{2,{37,0,,{1,"a,b}"}}, "Test(""ok"")",0}'
        self.assertEqual(coverage._form_module(raw),'Test("ok")')
        files={'Catalogs/Test/Ext/Form.xml':b'<Form/>'}
        with self.assertRaisesRegex(ValueError,'Module.bsl'):
            self.check('Form',{'.0':raw},files)
        files['Catalogs/Test/Ext/Form/Module.bsl']=b'Test("ok")'
        self.check('Form',{'.0':raw},files)
        for invalid in (b'{1,{0},"text"}',b'{2,{0},"text"junk}',b'{2,{0},"text"',b'{2,{0},0}'):
            with self.assertRaises(ValueError):
                coverage._form_module(invalid)

    def test_legacy_form_compares_slot_even_with_whitespace_and_rejects_binary(self):
        raw=b'\xef\xbb\xbf \n{ \t2 ,{0,,{1,"a,b}"}}, "one\r\ntwo",0}'
        path='Catalogs/Test/Ext/Form'
        module=path+'/Module.bsl'
        files={path+'.xml':b'<Form/>',module:b'\xef\xbb\xbfone\ntwo'}
        self.check('Form',{'.0':raw},files)
        for extra in ({module:b'one\ntwo '},{module:b''},{path+'.bin':raw},{path+'/Module.bin':b'code'}):
            with self.assertRaises(ValueError):
                self.check('Form',{'.0':raw},{**files,**extra})

    def test_only_exact_empty_table_module_may_be_omitted(self):
        def container(members):
            output=io.BytesIO()
            writer=cf_container.Container()
            writer.file=output
            writer.write_header(len(members))
            for name,data in members.items():
                with tempfile.TemporaryFile() as source:
                    source.write(data)
                    source.seek(0)
                    writer.add_file(source,name)
            writer.write_table_off_content()
            return output.getvalue()
        empty=dict(info=b'\xef\xbb\xbf{3,1,0,"",0}',text=b'\xef\xbb\xbf')
        self.check('Table',{'.1':container(empty)},{})
        path='ExternalDataSources/Test/Tables/Example/Ext/ManagerModule.bsl'
        record=dict(kind='Table',path='ExternalDataSources/Test/Tables/Example.xml')
        image={OID+'.1':container(empty)}
        self.assertEqual(coverage.require_complete_export(image,{OID:record},{path:empty['text']}),
                         {path:OID+'.1'})
        for bad in (b'',b'code',empty['text']+b' '):
            with self.assertRaisesRegex(ValueError,'empty table module'):
                coverage.require_complete_export(image,{OID:record},{path:bad})
        for raw in (b'',b'\xef\xbb\xbf',container(dict(empty,info=b'other')),
                    container(dict(empty,text=b'')),container(dict(empty,text=b'code')),
                    container(dict(empty,extra=b'x')),container(dict(text=empty['text']))):
            with self.assertRaises(ValueError):
                self.check('Table',{'.1':raw},{})
        with self.assertRaises(ValueError):
            self.check('Table',{'.unknown':container(empty)},{})

    def test_ordinary_form_preserves_the_whole_container(self):
        def container(names):
            output=io.BytesIO()
            writer=cf_container.Container()
            writer.file=output
            writer.write_header(len(names))
            for name in names:
                with tempfile.TemporaryFile() as source:
                    source.write(b'content')
                    source.seek(0)
                    writer.add_file(source,name)
            writer.write_table_off_content()
            return output.getvalue()
        raw=container(['form','module'])
        binary='Catalogs/Test/Ext/Form.bin'
        self.check('Form',{'.0':raw},{binary:raw})
        for invalid in ({},{binary:raw+b'changed'},{binary:raw,binary[:-4]+'.xml':b'<Form/>'}):
            with self.assertRaises(ValueError):
                self.check('Form',{'.0':raw},invalid)
        other=container(['form','other'])
        with self.assertRaisesRegex(ValueError,'ordinary form container'):
            self.check('Form',{'.0':other},{binary:other})

    def test_geographical_schema_requires_platform_xml(self):
        node=ET.fromstring('<CommonTemplate><Properties><TemplateType>GeographicalSchema</TemplateType></Properties></CommonTemplate>')
        path='Catalogs/Test/Ext/Template.xml'
        files={path:b'<GeographicalScheme xmlns="http://v8.1c.ru/8.3/xcf/extrnprops"/>'}
        self.check('CommonTemplate',{'.0':b'native'},files,node=node)
        for invalid in ({},{path:b'<GraphicalSchema/>'}):
            with self.assertRaises(ValueError):
                self.check('CommonTemplate',{'.0':b'native'},invalid,node=node)

    def test_real_help_requires_index_and_every_page(self):
        raw=base64.b64decode(self.form['streams'][self.form['object_id']+'.1'])
        files={'Catalogs/Test/Ext/Help.xml':b'<Help><Page>ru</Page></Help>'}
        with self.assertRaisesRegex(ValueError,'Help/ru.html'):
            self.check('Catalog',{'.1':raw},files)
        files['Catalogs/Test/Ext/Help/ru.html']=b'html'
        self.check('Catalog',{'.1':raw},files)
        files['Catalogs/Test/Ext/Help.xml']=b'<Help/>'
        with self.assertRaisesRegex(ValueError,'Help index differs'):
            self.check('Catalog',{'.1':raw},files)

    def test_help_attachments_and_empty_help(self):
        raw=b'{5,1,"ru",{#base64:YWJj},1,"pic.png",0,{#base64:eHl6}}'
        files={'Catalogs/Test/Ext/Help.xml':b'<Help><Page>ru</Page></Help>',
               'Catalogs/Test/Ext/Help/ru.html':b'abc'}
        with self.assertRaisesRegex(ValueError,'Help/_files/pic.png'):
            self.check('Catalog',{'.1':raw},files)
        files['Catalogs/Test/Ext/Help/_files/pic.png']=b'xyz'
        self.check('Catalog',{'.1':raw},files)
        self.check('Catalog',{'.1':b'{5,0,0}'},{})
        with self.assertRaisesRegex(ValueError,'filename'):
            self.check('Catalog',{'.1':raw.replace(b'pic.png',b'../pic.png')},files)

    def test_configuration_paths_are_root_relative_and_opaque_assets_are_required(self):
        self.check('Configuration',{'.6':b'\xef\xbb\xbfmessage();'},{'Ext/ManagedApplicationModule.bsl':b'text'},'Configuration.xml')
        with self.assertRaisesRegex(ValueError,'Ext/ParentConfigurations.bin'):
            self.check('Configuration',{'.4':b'opaque'},{},'Configuration.xml')
        self.check('Configuration',{'.4':b'opaque'},{'Ext/ParentConfigurations.bin':b'opaque'},'Configuration.xml')

    def test_unknown_nonempty_stream_and_missing_owner_are_rejected(self):
        with self.assertRaisesRegex(ValueError,'Unmapped nonempty native stream'):
            self.check('Catalog',{'.future':b'unknown'},{})
        self.check('Catalog',{'.future':b''},{})
        with self.assertRaisesRegex(ValueError,'Unmapped empty native stream'):
            self.check('Catalog',{'.future':b''},{'ConfigDumpInfo.xml':b'<ConfigDumpInfo/>'})
        with self.assertRaisesRegex(ValueError,'Unmapped nonempty native stream'):
            self.check('Configuration',{'.d':b'unknown'},{},'Configuration.xml')
        with self.assertRaisesRegex(ValueError,'owner is absent'):
            coverage.require_complete_export({OID+'.0':self.module},{},{})

    def test_inline_command_and_configuration_feature_own_their_streams(self):
        other='22222222-2222-4222-8222-222222222222'
        node=ET.fromstring('<Catalog xmlns="'+coverage.Q[1:-1]+'"><ChildObjects><Command uuid="'+other+'"><Properties><Name>Run</Name></Properties></Command></ChildObjects></Catalog>')
        records={OID:dict(kind='Catalog',path='Catalogs/Test.xml',node=node)}
        coverage.require_complete_export({other+'.2':self.module},records,
            {'Catalogs/Test/Commands/Run/Ext/CommandModule.bsl':b'exported'})
        node=ET.fromstring('<Configuration xmlns="'+coverage.Q[1:-1]+'" xmlns:xr="'+coverage.XR[1:-1]+'"><InternalInfo><xr:ContainedObject><xr:ClassId>'+native_configuration_reader.ROOT_FEATURE_CLASS+'</xr:ClassId><xr:ObjectId>'+other+'</xr:ObjectId></xr:ContainedObject></InternalInfo></Configuration>')
        records={OID:dict(kind='Configuration',path='Configuration.xml',node=node)}
        coverage.require_complete_export({other+'.6':self.module},records,
            {'Ext/ManagedApplicationModule.bsl':b'exported'})

    def test_picture_index_requires_its_binary_file(self):
        files={'Catalogs/Test/Ext/Picture.xml':('<ExtPicture xmlns:xr="'+coverage.XR[1:-1]+'"><xr:Abs>Picture.zip</xr:Abs></ExtPicture>').encode()}
        with self.assertRaisesRegex(ValueError,'Picture/Picture.zip'):
            self.check('CommonPicture',{'.0':b'native picture'},files)
        files['Catalogs/Test/Ext/Picture/Picture.zip']=b'zip'
        self.check('CommonPicture',{'.0':b'native picture'},files)

    def test_template_definition_selects_the_file_extension(self):
        node=ET.fromstring('<Template><TemplateType>TextDocument</TemplateType></Template>')
        with self.assertRaisesRegex(ValueError,'Template.txt'):
            self.check('Template',{'.0':b'text'},{'Catalogs/Test/Ext/Template.xml':b'wrong'},node=node)
        self.check('Template',{'.0':b'text'},{'Catalogs/Test/Ext/Template.txt':b'text'},node=node)

    def test_backend_reports_coverage_failure_as_export_mismatch(self):
        with self.assertRaises(ibcmd_backend.ExportMismatch):
            ibcmd_backend.require_complete_export({OID+'.future':b'unknown'},
                {OID:dict(kind='Catalog',path='Catalogs/Test.xml')},{})

    def test_route_map_is_unique_and_all_families_resolve(self):
        rows=native_streams._ROUTES
        self.assertEqual(len(rows),len({(row['family'],row['suffix']) for row in rows}))
        for row in rows:
            with self.subTest(family=row['family']):
                self.assertIn(row['suffix'],native_streams.routes(row['family']))


if __name__=='__main__':unittest.main()
