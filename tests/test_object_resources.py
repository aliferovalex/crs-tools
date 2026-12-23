"""Addressed whole resources use stock compilation and exact stream ownership."""
import base64,json,os,re,sys,unittest,uuid,zlib,struct
from pathlib import Path
from xml.etree import ElementTree as E
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.exports import export_coverage
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import object_bootstrap
from crs_tools.build import object_lifecycle
from crs_tools.metadata import metadata_structure
from crs_tools.changes import object_resources
from crs_tools.formats import xml_namespaces
from crs_tools.exports import configuration_export
from crs_tools.metadata import compiled_graph
from unittest import mock
from crs_tools.exports import object_xml_changes
from test_repository_cache import context
import test_object_lifecycle as fixtures
from test_partial_structure_preparation import packet_objects


def compiler_xml_output(args):
    if args[1:3]==['objects','export']:return Path(args[args.index('--target-dir')+1])
    if args[1:3]==['cf','export']:return Path(args[4])
    return None


class ResourceOwnershipTests(unittest.TestCase):
    def test_only_a_retired_exclusive_source_releases_its_path(self):
        name='Catalogs/Owner/Commands/Example/Ext/CommandModule.bsl'
        route=dict(owner_id='owner',path=name,codec='Module')
        data=dict(objects={'owner':dict(entries=['old','other'])},files={name:dict(owner_ids=['owner'])},
                  entries={'old':dict(owner_id='owner',outputs=[name]),'other':dict(owner_id='owner',outputs=[])})
        binding=dict(owner_id='owner',target_streams=['new'])
        resources=dict(retired={},routes={'new':route},files={name:binding})
        self.assertEqual(object_resources.reoccupied_outputs(data,resources),set())
        resources['retired']['old']=dict(route,reason='retired-feature')
        self.assertEqual(object_resources.reoccupied_outputs(data,resources),{name})
        for targets in (['new','other'],['old'],['unknown']):
            with self.subTest(targets=targets),self.assertRaisesRegex(ValueError,'Ambiguous retired'):
                binding['target_streams']=targets
                object_resources.reoccupied_outputs(data,resources)
        binding['target_streams']=['new']
        data['entries']['other']['outputs']=[name]
        with self.assertRaisesRegex(ValueError,'Ambiguous retired'):
            object_resources.reoccupied_outputs(data,resources)

    def test_indexed_plan_matches_exhaustive_route_selection(self):
        examples = [
            ('Module', 'Ext/ObjectModule.bsl', None),
            ('WSDefinition', 'Web/Ext/Definition.xml', None),
            ('ManagedForm', 'Forms/Main/Ext/Form.xml', None),
            ('Help', 'Ext/Help.xml', None),
            ('Picture', 'Ext/Picture.xml', None),
            ('Flowchart', 'Ext/Flowchart.xml', None),
            ('Template', 'Templates/Html/Ext/Template.xml', 'HTMLDocument'),
            ('Template', 'Templates/Graph/Ext/Template.xml', 'GraphicalSchema'),
            ('Template', 'Templates/Table/Ext/Template.xml', 'SpreadsheetDocument'),
        ]
        prior = {}
        future = {}
        paths = {'Other.xml', 'Web/Ext/schema.xsd', 'Web/Ext/nested/schema.xsd', 'Ext/ObjectModule.bin'}
        for i, (codec, path, template_type) in enumerate(examples):
            route = dict(owner_id='same', path=path, codec=codec, template_type=template_type)
            prior[i] = route
            future[i] = dict(route, path='Moved/'+path)
            for name in (path, 'Moved/'+path):
                paths.add(name)
                prefix = name.rsplit('.',1)[0]
                paths.update(prefix+'/'+tail for tail in ('file','_files/a','Items/A/file','Items/file','child/file'))
        # A new owner takes over the old module path. Keep the prior key requested.
        future[20] = dict(prior[0], owner_id='replacement')
        future[21] = dict(future[20])
        paths.update(('Moved/Web/Ext/schema.xsd', 'Moved/Ext/ObjectModule.bin'))
        with mock.patch.object(object_resources, 'routes', side_effect=[prior, future]):
            plan = object_resources.plan_records({}, {}, paths)
        bindings, requested = {}, set()
        for name in paths:
            src = {k for k,row in prior.items() if object_resources.matches(row, name)}
            dst = {k for k,row in future.items() if object_resources.matches(row, name)}
            if not (src or dst):
                continue
            requested.update(src | dst)
            selected = dst or src
            owners = {(future if dst else prior)[k]['owner_id'] for k in selected}
            self.assertEqual(len(owners), 1)
            bindings[name] = dict(owner_id=owners.pop(), streams=sorted(selected), target_streams=sorted(dst))
        whole = {k for k in requested if k in future and future[k]['path'] in paths}
        self.assertEqual(plan, dict(prior_routes=prior, routes=future, files=bindings, requested=requested, whole=whole))
        future[21]['owner_id'] = 'other'
        with mock.patch.object(object_resources, 'routes', side_effect=[prior, future]):
            with self.assertRaisesRegex(ValueError, 'ambiguous native resource ownership'):
                object_resources.plan_records({}, {}, paths)

    def test_matching_excludes_unrelated_owners_before_codec_checks(self):
        records = {str(i):dict(id=str(i), kind='Catalog', path=f'Catalogs/Item{i}.xml') for i in range(120)}
        paths = {f'Catalogs/Item{i}/Ext/Help/ru.html' for i in range(120)}
        with mock.patch.object(object_resources, 'matches', wraps=object_resources.matches) as check:
            plan = object_resources.plan_records(records, records, paths)
        self.assertEqual(plan['files'].keys(), paths)
        self.assertLessEqual(check.call_count, 2*len(paths))

    def test_resource_owner_must_be_unique_before_reading_declarations(self):
        path='Catalogs/Items.xml'
        view=mock.Mock(data=dict(objects={oid:dict(definition=dict(path=path,kind='Catalog'))
                                         for oid in ('first','second')}))
        with self.assertRaisesRegex(ValueError,'Ambiguous addressed resource declaration'):
            object_lifecycle.resource_declarations(view,{}, {'Catalogs/Items/Ext/Help.xml':{}},'8.5.1.1529')
        view.declaration.assert_not_called()

    def test_metadata_retargeting_ignores_quoted_guids_and_unsubmitted_bodies(self):
        owner='11111111-1111-4111-8111-111111111111';retired='22222222-2222-4222-8222-222222222222'
        node=E.fromstring('<CommonModule xmlns="http://v8.1c.ru/8.3/MDClasses" uuid="'+owner+'"><Properties><Name>Existing</Name></Properties></CommonModule>')
        records={owner:dict(id=owner,kind='CommonModule',path='CommonModules/Existing.xml',node=node)}
        read=mock.Mock(return_value={owner:('{1,"'+retired+'"}').encode()})
        self.assertEqual(object_resources.retargeted_metadata(records,records,set(),read,{retired}),{});read.assert_not_called()
        self.assertEqual(object_resources.retargeted_metadata(records,records,{owner},read,{retired}),{})
        read.return_value={owner:('{1,'+retired+'}').encode()}
        self.assertEqual(object_resources.retargeted_metadata(records,records,{owner},read,{retired}),{owner:[retired]})

    def test_retargeting_reads_only_whole_submitted_structured_streams(self):
        from crs_tools.changes import external_dependencies
        owner='11111111-1111-4111-8111-111111111111';removed='22222222-2222-4222-8222-222222222222';key=owner+'.0'
        node=E.fromstring('<CommonForm xmlns="http://v8.1c.ru/8.3/MDClasses" uuid="'+owner+'"><Properties><Name>Existing</Name></Properties></CommonForm>')
        records={owner:dict(id=owner,kind='CommonForm',path='CommonForms/Existing.xml',node=node)}
        entries={key:dict(owner_id=owner)};read=mock.Mock(return_value={owner:b'body',key:b'layout'})
        with mock.patch.object(external_dependencies,'stream_references',return_value={removed}):
            self.assertEqual(object_resources.retargeted(records,records,entries,set(),read,{removed}),{})
            read.assert_not_called()
            self.assertEqual(object_resources.retargeted(records,records,entries,{key},read,{removed}),{key:[removed]})
            read.assert_called_once_with({owner,key})
        node.tag='{http://v8.1c.ru/8.3/MDClasses}CommonModule';records[owner].update(kind='CommonModule',path='CommonModules/Existing.xml')
        read.reset_mock();self.assertEqual(object_resources.retargeted(records,records,entries,{key},read,{removed}),{});read.assert_not_called()

    def test_template_type_change_is_detected_even_when_extension_is_unchanged(self):
        oid='11111111-1111-4111-8111-111111111111';q='{http://v8.1c.ru/8.3/MDClasses}'
        node=E.fromstring('<CommonTemplate xmlns="'+q[1:-1]+'"><Properties><TemplateType>BinaryData</TemplateType></Properties></CommonTemplate>')
        before={oid:dict(kind='CommonTemplate',path='CommonTemplates/Test.xml',node=node)}
        after={oid:dict(before[oid],node=E.fromstring(E.tostring(node)))};after[oid]['node'].find(q+'Properties/'+q+'TemplateType').text='AddIn'
        key=oid+'.0';path='CommonTemplates/Test/Ext/Template.bin'
        result=object_resources.plan_records(before,after,{path:{}},entries={key:dict(owner_id=oid,outputs=[path])})
        self.assertEqual(result['prior_routes'][key]['path'],result['routes'][key]['path']);self.assertEqual(set(result['replacements']),{key})

    def test_standard_field_index_is_nonempty_and_its_local_id_is_not_a_metadata_link(self):
        from crs_tools.metadata import native_resource_references as refs
        from test_native_resource_references import ResourceReferencesTests
        raw=ResourceReferencesTests().index_resource();rows=native.Parser(raw.decode()).documents()
        payload=rows[0][1][1][2];payload[2]=[native.atom(1),payload[2][2]];raw=native.text_bytes(rows)
        links=refs.additional_indexes(raw);self.assertEqual(len(links),1);local=set();refs.additional_indexes(raw,index_ids=local)
        self.assertEqual(len(local),1);self.assertFalse(local&links)
        oid='11111111-1111-4111-8111-111111111111';key=oid+'.3';path='Documents/Test/Ext/AdditionalIndexes.xml'
        resources=dict(routes={key:dict(codec='AdditionalIndexes',kind='Document',path=path)},files={path:dict(owner_id=oid,streams=[key])})
        expected=b'<AdditionalIndexes xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>'
        with self.assertRaisesRegex(ValueError,'Native resource is nonempty'):
            object_resources.normalize_empty_exports(resources,{path:expected},{},{key:raw},{oid:dict(kind='Document')})

    def test_predefined_xml_types_follow_the_shared_family_map(self):
        from crs_tools.metadata import native_streams
        expected=dict(Catalog='CatalogPredefinedItems',ChartOfCharacteristicTypes='PlanOfCharacteristicKindPredefinedItems',
            ChartOfAccounts='ChartOfAccountsPredefinedItems',ChartOfCalculationTypes='CalculationTypePredefinedItems')
        for kind,typ in expected.items():
            with self.subTest(kind=kind):
                self.assertEqual(native_streams.predefined_xml_type(kind),typ)
                raw=('<PredefinedData xmlns="http://v8.1c.ru/8.3/xcf/predef" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                    'xsi:type="'+typ+'" version="2.21"/>').encode()
                route=dict(kind=kind,codec='Predefined',path='Ext/Predefined.xml');self.assertTrue(object_resources.empty_file(route,raw))
                self.assertFalse(object_resources.empty_file(route,raw.replace(typ.encode(),b'UnknownPredefinedItems')))

    def test_complete_moved_help_requires_exact_ownership_and_whole_membership(self):
        oid='11111111-1111-4111-8111-111111111111'
        key=oid+'.1'
        source={'Catalogs/Old/Ext/Help.xml':b'<Help/>', 'Catalogs/Old/Ext/Help/_files/data.xml':b'<data/>'}
        target={name.replace('/Old/', '/New/'):raw for name,raw in source.items()}
        bindings=dict.fromkeys(source,key)
        def retained():
            return object_resources.complete_moved_streams({oid},
                {oid:dict(kind='Catalog',path='Catalogs/Old.xml',files=list(source))},
                {oid:dict(kind='Catalog',path='Catalogs/New.xml',files=list(target))},
                source,target,bindings)
        self.assertEqual(retained(),{key})
        attachment='Catalogs/New/Ext/Help/_files/data.xml'
        target[attachment]=b'<data />'
        self.assertFalse(retained())
        target.pop(attachment)
        self.assertFalse(retained())
        target[attachment]=b'<data/>'
        bindings['Catalogs/Old/Ext/Help/_files/data.xml']=oid+'.2'
        self.assertFalse(retained())
        self.assertFalse(object_resources.equivalent_compound_move(
            dict(codec='ManagedForm'),['a'],['b'],{'a':'b'},lambda _:True))

    def test_swapped_paths_select_the_target_owner_but_request_both_real_source_keys(self):
        first='11111111-1111-4111-8111-111111111111';second='22222222-2222-4222-8222-222222222222'
        before={first:dict(kind='CommonModule',path='CommonModules/First.xml'),second:dict(kind='CommonModule',path='CommonModules/Second.xml')}
        after={first:dict(before[first],path=before[second]['path']),second:dict(before[second],path=before[first]['path'])}
        name='CommonModules/First/Ext/Module.bsl';result=object_resources.plan_records(before,after,{name:{}})
        self.assertEqual(result['files'][name],dict(owner_id=second,streams=[second+'.0'],target_streams=[second+'.0']))
        self.assertEqual(result['requested'],{first+'.0',second+'.0'})
        after[first]['path']=after[second]['path']
        with self.assertRaisesRegex(ValueError,'ambiguous native resource ownership'):object_resources.plan_records(before,after,{name:{}})

    def test_empty_command_interface_requires_empty_xml_and_the_exact_empty_native_shape(self):
        oid='11111111-1111-4111-8111-111111111111';key=oid+'.a';path='Ext/CommandInterface.xml'
        resources=dict(routes={key:dict(codec='CommandInterface',path=path,kind='Configuration')},files={path:dict(owner_id=oid,streams=[key])})
        records={oid:dict(kind='Configuration')};raw=b'<CommandInterface xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><CommandsVisibility/></CommandInterface>'
        rendered,admitted=object_resources.normalize_empty_exports(resources,{path:raw},{},{key:b'{7,0,0,0,0,0,0}'},records)
        self.assertEqual(rendered,{path:raw});self.assertEqual(admitted,[path])
        saved=json.loads(Path(__file__).parent.joinpath('fixtures/native_command_interface.json').read_text(encoding='utf-8'))
        with self.assertRaisesRegex(ValueError,'Native resource is nonempty'):
            object_resources.normalize_empty_exports(resources,{path:raw},{},{key:base64.b64decode(saved['native'])},records)
        for value in (raw.replace(b'<CommandsVisibility/>',b'<Unknown/>'),raw.replace(b'version="2.21"',b'version="2.21" xml:space="preserve"')):
            self.assertFalse(object_resources.empty_file(resources['routes'][key],value))

    def test_empty_form_module_admission_checks_the_actual_outer_module_slot(self):
        oid='11111111-1111-4111-8111-111111111111';key=oid+'.0'
        primary='CommonForms/Test/Ext/Form.xml';path='CommonForms/Test/Ext/Form/Module.bsl'
        resources=dict(routes={key:dict(codec='ManagedForm',path=primary,kind='CommonForm')},files={path:dict(owner_id=oid,streams=[key])})
        records={oid:dict(kind='CommonForm')}
        # Minimal reader fixtures exercise only the outer quoted module slot.
        empty=b'{4,{0},""}';nonempty=b'{4,{0},"DoWork();"}'
        rendered,admitted=object_resources.normalize_empty_exports(resources,{path:b''},{},{key:empty},records)
        self.assertEqual(rendered,{path:b''});self.assertEqual(admitted,[path])
        for rendered in ({},{path:b''}):
            with self.assertRaisesRegex(ValueError,'nonempty'):
                object_resources.normalize_empty_exports(resources,{path:b''},rendered,{key:nonempty},records)

    def test_empty_export_admission_requires_empty_native_data_and_known_target_shape(self):
        oid='11111111-1111-4111-8111-111111111111';key=oid+'.0';path='CommonModules/Test/Ext/Module.bsl'
        resources=dict(routes={key:dict(codec='Module',path=path,kind='CommonModule')},files={path:dict(owner_id=oid,streams=[key])})
        records={oid:dict(kind='CommonModule')}
        for image in ({},{key:b'\xef\xbb\xbf'}):
            rendered,admitted=object_resources.normalize_empty_exports(resources,{path:b''},{},image,records)
            self.assertEqual(rendered,{path:b''});self.assertEqual(admitted,[path])
        with self.assertRaisesRegex(ValueError,'nonempty'):
            object_resources.normalize_empty_exports(resources,{path:b''},{},{key:b'\xef\xbb\xbfMessage();'},records)
        with self.assertRaisesRegex(ValueError,'nonempty'):
            object_resources.normalize_empty_exports(resources,{path:b''},{path:b''},{key:b'\xef\xbb\xbfMessage();'},records)
        unbound=dict(resources,files={path:dict(owner_id=oid,streams=[])})
        self.assertEqual(object_resources.normalize_empty_exports(unbound,{path:b''},{},{},records),({},[]))
        self.assertFalse(object_resources.empty_file(dict(codec='Help',path='Help.xml'),b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Future/></Help>'))

    def test_empty_resources_cannot_discard_binary_data_or_unknown_xml_semantics(self):
        binary=dict(codec='Template',path='CommonTemplates/Test/Ext/Template.bin')
        self.assertTrue(object_resources.empty_file(binary,b''))
        self.assertFalse(object_resources.empty_file(binary,b'\xef\xbb\xbf'))
        route=dict(codec='Predefined',kind='Catalog',path='Catalogs/Test/Ext/Predefined.xml')
        original=(b'<PredefinedData xmlns="http://v8.1c.ru/8.3/xcf/predef" '
            b'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            b'xmlns:p="http://v8.1c.ru/8.3/xcf/predef" version="2.21" '
            b'xsi:type="p:CatalogPredefinedItems"/>')
        self.assertTrue(object_resources.empty_file(route,original))
        for raw in (original.replace(b'p:CatalogPredefinedItems',b'p:DocumentPredefinedItems'),
                original.replace(b'xmlns:p="http://v8.1c.ru/8.3/xcf/predef"',b'xmlns:p="urn:unknown"'),
                original.replace(b'/>',b' future="true"/>'),
                original.replace(b'/>',b'><Item/></PredefinedData>')):
            with self.subTest(raw=raw):self.assertFalse(object_resources.empty_file(route,raw))

    def test_native_help_proof_preserves_page_text_and_exact_attachment_bytes(self):
        from crs_tools.changes import xml_compare

        oid='11111111-1111-4111-8111-111111111111';page=b'<p>one\r\ntwo</p>'
        raw=b'{5,1,"ru",{#base64:'+base64.b64encode(page)+b'},1,"data.html",0,{#base64:YWJj}}'
        path='Catalogs/Test/Ext/Help/ru.html'
        attachment='Catalogs/Test/Ext/Help/_files/data.html'
        files={'Catalogs/Test/Ext/Help.xml':b'<Help><Page>ru</Page></Help>',
            path:b'\xef\xbb\xbf'+xml_compare.HELP_DOCTYPE+page.replace(b'\r\n',b'\n'),attachment:b'abc'}
        record={oid:dict(kind='Catalog',path='Catalogs/Test.xml')}
        export_coverage.require_complete_export({oid+'.1':raw},record,files,exact_streams={oid+'.1'})
        different=({path:files[path]+b'changed'},{path:b'<!DOCTYPE html>'+page},
                   {attachment:b'\xef\xbb\xbf'+xml_compare.HELP_DOCTYPE+b'abc'})
        for edit in different:
            with self.subTest(edit=edit), self.assertRaisesRegex(ValueError,'changed native help content'):
                changed={**files,**edit}
                export_coverage.require_complete_export({oid+'.1':raw},record,changed,exact_streams={oid+'.1'})
        flattened={name:data for name,data in files.items() if name!=attachment}
        flattened['Catalogs/Test/Ext/Help/data.html']=different[-1][attachment]
        with self.assertRaisesRegex(ValueError,'changed native help content'):
            export_coverage.require_complete_export({oid+'.1':raw},record,flattened,exact_streams={oid+'.1'})

    def test_picture_and_help_companions_share_their_proven_native_stream(self):
        oid='11111111-1111-4111-8111-111111111111'
        xml=b'<Picture xmlns:xr="http://v8.1c.ru/8.3/xcf/readable"><xr:Abs>data.bin</xr:Abs></Picture>'
        files={'CommonPictures/Test/Ext/Picture.xml':xml,'CommonPictures/Test/Ext/Picture/data.bin':b'contents'}
        bindings=export_coverage.require_complete_export({oid+'.0':b'picture'},
            {oid:dict(kind='CommonPicture',path='CommonPictures/Test.xml')},files)
        self.assertEqual(bindings,{name:oid+'.0' for name in files})
        files={'Catalogs/Test/Ext/Help.xml':b'<Help><Page>ru</Page></Help>',
            'Catalogs/Test/Ext/Help/ru.html':b'html','Catalogs/Test/Ext/Help/pic.png':b'png'}
        bindings=export_coverage.require_complete_export({oid+'.1':b'{5,1,"ru",{#base64:aHRtbA==},1,"pic.png",0,{#base64:cG5n}}'},
            {oid:dict(kind='Catalog',path='Catalogs/Test.xml')},files)
        self.assertEqual(bindings,{name:oid+'.1' for name in files})

    def test_rebuilt_help_uses_page_comparison_and_preserves_other_native_fields(self):
        from crs_tools.changes import xml_compare

        route=dict(codec='Help',path='ExchangePlans/Test/Ext/Help.xml')
        def stream(page,attachment=b'abc'):
            return (b'{5,1,"ru",{#base64:'+base64.b64encode(page)+b'},1,"data.html",1,{#base64:'
                    +base64.b64encode(attachment)+b'}}')

        html=b'<p>one\r\ntwo</p>'
        source=stream(html)
        prefix=b'\xef\xbb\xbf'+xml_compare.HELP_DOCTYPE
        rebuilt=stream(prefix+html.replace(b'\r\n',b'\n'))
        self.assertTrue(object_resources.source_values_equal(route,source,rebuilt))
        for changed in (stream(prefix+html+b'changed'),stream(b'<!DOCTYPE html>'+html),
                        stream(prefix+html,prefix+b'abc'),rebuilt.replace(b'"ru"',b'"en"'),
                        rebuilt.replace(b'"data.html",1,',b'"data.html",2,')):
            with self.subTest(changed=changed):
                self.assertFalse(object_resources.source_values_equal(route,source,changed))

    def test_template_path_comes_from_its_whole_declaration(self):
        node=E.fromstring('<CommonTemplate><Properties><TemplateType>TextDocument</TemplateType></Properties></CommonTemplate>')
        record=dict(kind='CommonTemplate',path='CommonTemplates/Text.xml',node=node)
        oid='11111111-1111-4111-8111-111111111111';routes=object_resources.routes({oid:record})
        self.assertEqual(routes[oid+'.0']['path'],'CommonTemplates/Text/Ext/Template.txt')


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class ObjectResourceTests(unittest.TestCase):
    def setUp(self):
        self.life=fixtures.ObjectLifecycleTests();self.life.setUp();self.addCleanup(self.life.doCleanups)

    def select(self,oid):
        life=self.life;case=life.case;m=case.objects[oid][0];life.oid=oid
        case.sources=dict(case.sources,snapshots=[],context=case.fixture['context'],description=dict(id=oid,
            class_id=native.val(m[2]),parent_id=native.val(m[3]),name=native.val(m[9]),version=int(native.val(m[5])),deleted=False))
        life.working=case.work/('resource-'+uuid.uuid4().hex);life.working.mkdir()
        life.request=dict(life.request,object_id=oid,expected_version=int(native.val(m[5])),sources=case.sources,directory=str(life.working))
        return life

    def add_source_stream(self,oid,suffix,raw):
        life=self.life;name=oid+suffix;m=life.case.objects[oid][0];life.model.image[name]=raw
        if name not in [native.val(key) for key in m[11][1::2]]:
            m[11].extend([native.atom(name,True),native.atom(str(uuid.uuid4()))]);m[11][0]=native.atom((len(m[11])-1)//2)
        life.case.fixture['context']=context(life.case.objects);life.case.sources['context']=life.case.fixture['context']

    def source_resource(self,oid,keys):
        life=self.select(oid);view=object_bootstrap.Context(life.request,oid,None,None,
            life.case.work/('resource-source-'+uuid.uuid4().hex),life.model.fetch)
        view.declaration(oid);object_resources.read_source(view,oid,keys)
        for name,row in view.data['files'].items():
            if row['owner_ids']!=[oid]:continue
            path=life.working/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes((view.frozen/name).read_bytes())
        self.source_view=view;return view

    def first_help(self,*,with_attachment=False,kind='CommonForm'):
        oid=next(key for key,row in self.life.case.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id(kind))
        self.source_resource(oid,set())
        path=self.life.working/(self.source_view.data['objects'][oid]['definition']['path'][:-4]+'/Ext/Help.xml');path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
        page=path.with_suffix('')/'ru.html';page.parent.mkdir();page.write_bytes(b'\xef\xbb\xbf<!DOCTYPE html PUBLIC "-//W3C//DTD HTML 4.0 Transitional//EN"><html><body>Original addressed help</body></html>')
        if with_attachment:
            attachment=page.parent/'_files/attachment.bin';attachment.parent.mkdir();attachment.write_bytes(b'\x00\xffattachment data')
        return oid

    def help_source(self,**options):
        oid=self.first_help(**options)
        created=self.life.prepare();self.life.promote_locally(created)
        self.assertEqual([row['name'] for row in created['externals'] if row['action']==1],[oid+'.1'])
        self.source_resource(oid,{oid+'.1'})
        return oid

    def test_help_page_change_updates_the_help_bundle_and_preserves_the_form(self):
        oid=self.help_source();page=next(self.life.working.rglob('*.html'))
        page.write_bytes(page.read_bytes().replace(b'</body>',b'<p>Addressed help change</p></body>'))
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.1'])
        self.assertIn(oid+'.1',packet_objects(dto)[oid][2]);self.assertNotIn(oid+'.0',packet_objects(dto)[oid][2])

    def test_catalog_help_uses_the_same_whole_bundle_proof_and_preserves_its_modules(self):
        oid=self.help_source(with_attachment=True,kind='Catalog');page=next(self.life.working.rglob('*.html'))
        page.write_bytes(page.read_bytes().replace(b'</body>',b'<p>Catalog help change</p></body>'))
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.1'])

    def test_first_catalog_resources_can_share_one_packet_without_its_declaration(self):
        from crs_tools.metadata import native_predefined_reader

        oid=self.life.oid
        source=self.source_resource(oid,set())
        definition=source.data['objects'][oid]['definition']['path']
        declaration=self.life.working/definition
        declaration.unlink()
        folder=declaration.with_suffix('')/'Ext'
        folder.mkdir(parents=True)
        keys={oid+'.1',oid+'.1c'}
        self.assertTrue(keys.isdisjoint(source.rows[oid]['externals']))
        predefined_id=str(uuid.uuid4())
        (folder/'Predefined.xml').write_text(
            '<PredefinedData xmlns="http://v8.1c.ru/8.3/xcf/predef" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
            ' xsi:type="CatalogPredefinedItems" version="2.21"><Item id="'+predefined_id+'"><Name>FirstValue</Name>'
            '<Code>000000901</Code><Description>First value</Description><IsFolder>false</IsFolder></Item></PredefinedData>',
            encoding='utf-8')
        (folder/'Help.xml').write_text(
            '<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>',encoding='utf-8')
        page=folder/'Help/ru.html'
        page.parent.mkdir()
        page.write_bytes(b'\xef\xbb\xbf<!DOCTYPE html PUBLIC "-//W3C//DTD HTML 4.0 Transitional//EN"><html><body>First help page</body></html>')
        attachment=folder/'Help/_files/attachment.bin'
        attachment.parent.mkdir()
        attachment.write_bytes(b'\x00\xffattachment data')

        dto=self.life.prepare()
        sent=packet_objects(dto)
        self.assertEqual(set(sent),{oid})
        self.assertEqual(sent[oid][1],self.life.model.image[oid])
        self.assertEqual(set(sent[oid][2]),keys)
        self.assertEqual(native_predefined_reader.read(sent[oid][2][oid+'.1c'],'Catalog'),{'FirstValue':predefined_id})
        bundle={name:raw for name,raw in dto['target_files'].items() if '/Ext/Help' in name}
        export_coverage.require_complete_export(
            {oid+'.1':sent[oid][2][oid+'.1']},{oid:dict(kind='Catalog',path=definition)},bundle,exact_streams={oid+'.1'})
        self.assertFalse(declaration.exists())

    def test_existing_catalog_resources_can_share_one_packet_without_its_declaration(self):
        oid,_=self.predefined_source()
        self.assertEqual(self.help_source(with_attachment=True,kind='Catalog'),oid)
        keys={oid+'.1',oid+'.1c'}
        source=self.source_resource(oid,keys)
        declaration=self.life.working/source.data['objects'][oid]['definition']['path']
        declaration.unlink()
        page=next(self.life.working.rglob('*.html'))
        page.write_bytes(page.read_bytes().replace(b'</body>',b'<p>Modified standalone help</p></body>'))
        predefined=next(self.life.working.rglob('Predefined.xml'))
        text=predefined.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        next(node for node in tree.iter() if node.tag.rsplit('}',1)[-1]=='Description').text='Standalone predefined change'
        predefined.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        before=self.life.model.image[oid]
        dto=self.life.prepare()
        sent=packet_objects(dto)
        self.assertEqual(set(sent),{oid})
        self.assertEqual(sent[oid][1],before)
        self.assertEqual(set(sent[oid][2]),keys)
        self.assertFalse(declaration.exists())
        record={oid:dict(kind='Catalog',path=declaration.relative_to(self.life.working).as_posix())}
        bundle={name:raw for name,raw in dto['target_files'].items() if '/Ext/Help' in name}
        export_coverage.require_complete_export({oid+'.1':sent[oid][2][oid+'.1']},record,bundle,exact_streams={oid+'.1'})

        binding=next(self.life.working.rglob('Help.xml'))
        content=binding.read_bytes()
        binding.unlink()
        with self.assertRaises(ValueError):self.life.prepare()
        binding.write_bytes(content)
        foreign=self.life.working/'Catalogs/Other/Ext/Predefined.xml'
        foreign.parent.mkdir(parents=True)
        predefined.rename(foreign)
        with self.assertRaises(ValueError):self.life.prepare()

    def test_known_help_warning_does_not_hide_another_diagnostic_on_the_same_stream(self):
        import subprocess
        from crs_tools.changes import packet_builder
        oid=self.help_source(kind='Catalog');page=next(self.life.working.rglob('*.html'));page.write_bytes(page.read_bytes()+b'\n')
        execute=subprocess.run;injected=[]
        def diagnostic(args,*pos,**kw):
            result=execute(args,*pos,**kw)
            if isinstance(args,(list,tuple)) and 'mssql-dump-config' in args and result.returncode==0:
                report=json.loads(result.stdout.decode('utf-8-sig'))
                for table in report.get('tables',[]):
                    rows=table.get('source_assets',{}).get('affected_assets',[])
                    if any(row.get('source_row_id')==oid+'.1' and row.get('code')=='source_asset.discovery.help_decoder_failed' for row in rows):
                        rows.append(dict(source_row_id=oid+'.1',code='source_asset.unknown',classification='source_asset_candidate_missing'));injected.append(True)
                result.stdout=json.dumps(report).encode('utf-8')
            return result
        with mock.patch.object(subprocess,'run',side_effect=diagnostic), \
                mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('No packet from unsupported source')):
            with self.assertRaisesRegex(ValueError,'unsupported properties'):self.life.prepare()
        self.assertTrue(injected)

    def test_explicit_empty_help_index_clears_pages_but_preserves_the_interface(self):
        oid=self.help_source();path=self.life.working/'CommonForms/CRSAPI_StartPage/Ext/Help.xml'
        path.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>')
        for page in path.with_suffix('').glob('*.html'):page.unlink()
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertTrue(all(row['name']!=oid+'.0' or row['action']==0 for row in dto['externals']))

    def test_missing_help_files_leave_the_resource_unchanged(self):
        oid=self.help_source();before=self.life.model.image[oid+'.1']
        for path in list(self.life.working.rglob('*')):
            if path.is_file() and '/Ext/Help' in path.as_posix():path.unlink()
        dto=self.life.prepare();self.assertFalse(dto['has_changes']);self.assertEqual(self.life.model.image[oid+'.1'],before)

    def test_empty_help_index_cannot_hide_a_supplied_page(self):
        self.help_source();path=self.life.working/'CommonForms/CRSAPI_StartPage/Ext/Help.xml'
        path.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>')
        with self.assertRaisesRegex(ValueError,'supplied companion files'):self.life.prepare()

    def test_help_attachment_can_be_removed_by_replacing_the_whole_bundle(self):
        oid=self.help_source(with_attachment=True);path=next(self.life.working.rglob('attachment.bin'))
        name=path.relative_to(self.life.working).as_posix();path.unlink()
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid]);self.assertIn(name,dto['review']['deleted_files'])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.1'])

    def add_object(self,kind,name,extra):
        root=self.life.root_source();q=self.life.model.inline.q;oid=str(uuid.uuid4())
        wrapper=E.Element(q+'MetaDataObject',dict(version='2.21'));node=E.SubElement(wrapper,q+kind,dict(uuid=oid))
        properties=E.SubElement(node,q+'Properties')
        for prop,value in [('Name',name),('Synonym',None),('Comment',None),*extra]:
            E.SubElement(properties,q+prop).text=value
        path=self.life.working/metadata_structure.folder(kind)/(name+'.xml');path.parent.mkdir(parents=True)
        path.write_text(E.tostring(wrapper,encoding='unicode'),encoding='utf-8')
        raw=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(q+'ChildObjects');E.SubElement(children,q+kind).text=name
        order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        children[:]=sorted(children,key=lambda child:order.index(child.tag.removeprefix(q)))
        root.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        return oid,path

    def add_template(self):
        oid,path=self.add_object('CommonTemplate','AddressedTemplate',[('TemplateType','TextDocument')])
        text=path.with_suffix('')/'Ext/Template.txt';text.parent.mkdir(parents=True);text.write_bytes(b'Original addressed template')
        return oid,path,text

    def html_template_source(self,*,with_attachment=False,attachment_name='a.bin'):
        oid,path=self.add_object('CommonTemplate','AddressedHtml',[('TemplateType','HTMLDocument')])
        primary=path.with_suffix('')/'Ext/Template.xml';primary.parent.mkdir(parents=True)
        primary.write_bytes(b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>index</Page></Help>')
        page=primary.with_suffix('')/'index.html';page.parent.mkdir();page.write_bytes(b'<html><body>Original HTML template</body></html>')
        if with_attachment:
            attachment=page.parent/'_files'/attachment_name;attachment.parent.mkdir();attachment.write_bytes(b'\x00\xffattachment')
        created=self.life.prepare();self.life.promote_locally(created);self.source_resource(oid,{oid+'.0'})
        return oid,self.life.working/'CommonTemplates/AddressedHtml/Ext/Template.xml'

    def test_html_template_whole_page_and_binary_attachment_use_one_stream(self):
        oid,path=self.html_template_source(with_attachment=True,attachment_name='a.xml')
        page=path.with_suffix('')/'index.html';page.write_bytes(b'<html><body>Changed HTML template</body></html>')
        attachment=path.with_suffix('')/'_files/a.xml';attachment.write_bytes(b'\x00\xffchanged attachment')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])
        self.assertIn('Binary file ',dto['review']['diff'])

    def test_html_template_whole_index_controls_removed_pages_and_attachments(self):
        oid,path=self.html_template_source(with_attachment=True);folder=path.with_suffix('')
        (folder/'index.html').unlink();(folder/'_files/a.bin').unlink()
        path.write_bytes(path.read_bytes().replace(b'<Page>index</Page>',b'<Page>details</Page>'))
        (folder/'details.html').write_bytes(b'<html><body>Replacement page</body></html>')
        (folder/'_files/b.bin').write_bytes(b'\xffnew attachment')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])
        self.assertEqual(set(dto['review']['deleted_files']),{(folder/name).relative_to(self.life.working).as_posix() for name in ('index.html','_files/a.bin')})

    def test_html_template_attachment_urls_survive_whole_source_proof(self):
        oid,path=self.html_template_source(with_attachment=True);page=path.with_suffix('')/'index.html'
        page.write_bytes(b'<html><body><a href="_files/a.bin">Attachment</a></body></html>')
        self.life.promote_locally(self.life.prepare());self.source_resource(oid,{oid+'.0'})
        page=self.life.working/'CommonTemplates/AddressedHtml/Ext/Template/index.html'
        self.assertIn(b'_files/a.bin',page.read_bytes());page.write_bytes(page.read_bytes().replace(b'Attachment',b'Updated link'))
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])

    def test_html_template_missing_page_does_not_reuse_the_source_page(self):
        _,path=self.html_template_source();(path.with_suffix('')/'index.html').unlink()
        with self.assertRaises(ValueError):self.life.prepare()

    def test_empty_html_template_is_not_filled_with_a_dummy_page(self):
        from crs_tools.build import ibcmd_backend
        _,path=self.html_template_source();(path.with_suffix('')/'index.html').unlink()
        path.write_bytes(path.read_bytes().replace(b'<Page>index</Page>',b''))
        with self.assertRaisesRegex(ibcmd_backend.CompilationRejected,'at least one.*page'):self.life.prepare()

    def test_text_template_creation_and_later_whole_file_change(self):
        oid,path,text=self.add_template();created=self.life.prepare();self.life.promote_locally(created)
        self.assertEqual(created['new_ids'],[oid]);self.source_resource(oid,{oid+'.0'})
        self.life.case.sources['snapshots']=list(self.source_view.encoded.values())
        text=self.life.working/'CommonTemplates/AddressedTemplate/Ext/Template.txt'
        text.write_bytes(b'Changed whole addressed template')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])

    def test_template_representation_change_removes_the_previous_source_file(self):
        oid,_,_=self.add_template();self.life.promote_locally(self.life.prepare());self.source_resource(oid,{oid+'.0'})
        path=self.life.working/'CommonTemplates/AddressedTemplate.xml';text=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        tree[0].find(self.life.model.inline.q+'Properties/'+self.life.model.inline.q+'TemplateType').text='BinaryData'
        path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        old=path.with_suffix('')/'Ext/Template.txt';old.unlink();old.with_suffix('.bin').write_bytes(b'\x00\x01\xffbinary template')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertIn(old.relative_to(self.life.working).as_posix(),dto['review']['deleted_files'])
        self.assertIn(old.relative_to(self.life.working).as_posix(),dto['source_files'])

    def test_addressed_representation_change_can_leave_a_clean_previous_file(self):
        self.test_template_representation_change_removes_the_previous_source_file()
        path=self.life.working/'CommonTemplates/AddressedTemplate/Ext/Template.txt'
        path.write_bytes((self.source_view.frozen/'CommonTemplates/AddressedTemplate/Ext/Template.txt').read_bytes())
        dto=self.life.prepare();self.assertNotIn(path.relative_to(self.life.working).as_posix(),dto['target_files'])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[self.life.oid+'.0'])

    def test_addressed_representation_change_rejects_competing_previous_file_edits(self):
        self.test_template_representation_change_removes_the_previous_source_file()
        path=self.life.working/'CommonTemplates/AddressedTemplate/Ext/Template.txt';path.write_bytes(b'competing old text')
        with self.assertRaisesRegex(ValueError,'Obsolete resource representation has competing local edits'):self.life.prepare()

    def test_text_template_can_be_cleared_with_an_explicit_empty_file(self):
        oid,_,_=self.add_template();self.life.promote_locally(self.life.prepare());self.source_resource(oid,{oid+'.0'})
        (self.life.working/'CommonTemplates/AddressedTemplate/Ext/Template.txt').write_bytes(b'')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])

    def test_new_empty_manager_module_is_a_noop(self):
        oid=self.life.oid;self.assertNotIn(oid+'.3',{native.val(value) for value in self.life.case.objects[oid][0][11][1::2]})
        self.source_resource(oid,set());path=self.life.working/self.life.model.name[:-4]/'Ext/ManagerModule.bsl'
        path.parent.mkdir(parents=True);path.write_bytes(b'')
        dto=self.life.prepare();self.assertFalse(dto['has_changes']);self.assertNotIn('data',dto)

    def test_new_empty_optional_xml_resources_are_noop_without_compilation(self):
        from crs_tools.ibcmd import Driver
        oid=self.life.oid;prefix=self.life.model.name[:-4]+'/Ext/'
        cases=[('Help.xml','<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>'),
            ('Predefined.xml','<PredefinedData xmlns="http://v8.1c.ru/8.3/xcf/predef" version="2.21"/>'),
            ('AdditionalIndexes.xml','<AdditionalIndexes xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"/>')]
        for name,raw in cases:
            with self.subTest(resource=name):
                self.source_resource(oid,set());target=self.life.working/(prefix+name);target.parent.mkdir(parents=True,exist_ok=True)
                target.write_text(raw,encoding='utf-8')
                with mock.patch.object(Driver,'execute',side_effect=AssertionError('Empty absent resource must not compile')):
                    dto=self.life.prepare()
                self.assertFalse(dto['has_changes']);self.assertNotIn('data',dto)

    def test_new_empty_text_template_uses_the_stock_representation(self):
        oid,_,text=self.add_template();text.write_bytes(b'');dto=self.life.prepare()
        self.assertIn(oid,dto['new_ids']);self.assertFalse(dto['review']['complete_cf_required'])
        self.assertEqual(dto['target_files'][text.relative_to(self.life.working).as_posix()],b'')

    def test_new_empty_binary_template_preserves_the_empty_payload(self):
        oid,path=self.add_object('CommonTemplate','AddressedEmptyBinary',[('TemplateType','BinaryData')])
        resource=path.with_suffix('')/'Ext/Template.bin';resource.parent.mkdir(parents=True);resource.write_bytes(b'')
        dto=self.life.prepare()
        self.assertEqual(dto['target_files'][resource.relative_to(self.life.working).as_posix()],b'')
        self.assertEqual(packet_objects(dto)[oid][2],{oid+'.0':b'\xef\xbb\xbf{1,\r\n{#base64:}\r\n}'})

    def binary_template_source(self):
        oid,path=self.add_object('CommonTemplate','AddressedBinary',[('TemplateType','BinaryData')])
        binary=path.with_suffix('')/'Ext/Template.bin';binary.parent.mkdir(parents=True);binary.write_bytes(b'original binary')
        self.life.promote_locally(self.life.prepare());self.source_resource(oid,{oid+'.0'})
        return oid,self.life.working/'CommonTemplates/AddressedBinary/Ext/Template.bin'

    def add_role(self,reference,right,value):
        oid,path=self.add_object('Role','AddressedReader',[])
        rights=path.with_suffix('')/'Ext/Rights.xml';rights.parent.mkdir(parents=True)
        rights.write_text('<Rights xmlns="http://v8.1c.ru/8.2/roles" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:type="Rights" version="2.21">'
            '<setForNewObjects>false</setForNewObjects><setForAttributesByDefault>true</setForAttributesByDefault>'
            '<independentRightsOfChildObjects>false</independentRightsOfChildObjects>'
            f'<object><name>{reference}</name><right><name>{right}</name><value>{value}</value></right></object></Rights>',encoding='utf-8')
        return oid,rights

    def role_source(self):
        catalog=self.life.oid;name=Path(self.life.model.name).stem
        oid,rights=self.add_role('Catalog.'+name,'Read','true')
        relative=rights.relative_to(self.life.working)
        created=self.life.prepare();self.assertIn(oid,created['new_ids']);self.life.promote_locally(created)
        self.source_resource(oid,{oid+'.0'})
        return oid,catalog,self.life.working/relative

    def test_role_rights_preserve_existing_denial_on_a_calculation_register_dimension(self):
        from crs_tools.formats import cf_records
        from crs_tools.changes import role_rights_native
        from test_partial_structure_preparation import add_calculation_register

        reference='CalculationRegister.FixtureCalculation.Dimension.Key'
        role,rights=self.add_role(reference,'View','false')
        relative=rights.relative_to(self.life.working)
        register,plan,register_path=add_calculation_register(self.life.working/'Configuration.xml')
        dimension=E.parse(self.life.working/register_path).getroot().find('.//'+configuration_export.Q+'Dimension').get('uuid')
        self.life.promote_locally(self.life.prepare())
        key=role+'.0';saved=self.life.model.image
        self.assertIn(dimension,role_rights_native.file_references(saved[key]))
        sources={oid:saved[oid] for oid in (register,plan)}
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Addressed preparation needs no complete CF')):
            self.source_resource(role,{key})
            path=self.life.working/relative
            raw=path.read_bytes()
            self.assertEqual(set(object_resources.partial.scan(self.life.working)),{'Roles/AddressedReader.xml',relative.as_posix()})
            q='{http://v8.1c.ru/8.2/roles}'
            node=E.fromstring(raw).find(q+'object')
            self.assertEqual(node.findtext(q+'name'),reference)
            self.assertEqual(node.findtext(q+'right/'+q+'value'),'false')
            path.write_bytes(raw.replace(b'<setForNewObjects>false',b'<setForNewObjects>true'))
            dto=self.life.prepare()
        sent=packet_objects(dto)
        self.assertEqual(set(sent),{role})
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[key])
        changed=sent[role][2][key]
        self.assertIn(dimension,role_rights_native.file_references(changed))
        before,after=(native.Parser(raw.decode('utf-8-sig')).documents()[0] for raw in (saved[key],changed))
        self.assertEqual(after[1],before[1])
        self.assertEqual({oid:saved[oid] for oid in sources},sources)

    def test_role_rights_change_loads_referenced_declarations_and_preserves_other_objects(self):
        oid,catalog,path=self.role_source();before=self.life.model.image[catalog]
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        namespace='{http://v8.1c.ru/8.2/roles}'
        right=E.SubElement(tree.find(namespace+'object'),namespace+'right')
        E.SubElement(right,namespace+'name').text='View';E.SubElement(right,namespace+'value').text='true'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid]);self.assertIn(catalog,dto['review']['compilation_context']['object_ids'])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])
        self.assertEqual(self.life.model.image[catalog],before)

    def addressed_resource_rename_with_rights(self, *, edit=True, explicit=False):
        from crs_tools.formats import cf_records
        from crs_tools.cache import repository_cache
        from crs_tools.changes import role_rights_native
        from crs_tools.changes.serialization_context import external_versions
        from test_partial_structure_preparation import add_calculation_register

        reference = 'CalculationRegister.FixtureCalculation'
        role, rights = self.add_role(reference, 'Read', 'true')
        rights_path = rights.relative_to(self.life.working).as_posix()
        register, _, register_path = add_calculation_register(self.life.working/'Configuration.xml')
        q = configuration_export.Q
        node = E.parse(self.life.working/register_path).getroot()[0]
        resource = node.find(q+'ChildObjects/'+q+'Resource')
        field_id = resource.get('uuid')
        old_name = resource.findtext(q+'Properties/'+q+'Name')
        dimension = node.find(q+'ChildObjects/'+q+'Dimension')
        dimension_id = dimension.get('uuid')
        dimension_name = dimension.findtext(q+'Properties/'+q+'Name')
        raw = rights.read_bytes().replace(b'</right>',
            f'<restrictionByCondition><field>{old_name}</field><condition>TRUE</condition></restrictionByCondition></right>'.encode(), 1)
        raw = raw.replace(b'</Rights>',
            (f'<object><name>{reference}.Resource.{old_name}</name>'
             '<right><name>View</name><value>false</value></right>'
             '<right><name>Edit</name><value>false</value></right></object></Rights>').encode())
        rights.write_bytes(raw)
        self.life.promote_locally(self.life.prepare())
        stream = role+'.0'
        before = self.life.model.image
        original_stream = before[stream]
        original_body = before[role]
        original_version = external_versions(self.life.case.objects[role][0][11])[stream]
        self.assertEqual(role_rights_native.file_references(original_stream), {register, field_id})

        view = self.source_resource(register, set())
        owner = self.life.working/register_path
        rights = self.life.working/rights_path
        original_owner = owner.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(original_owner)
        new_name = 'AddressedRenamedResource'
        tree[0].find(q+'ChildObjects/'+q+'Resource/'+q+'Properties/'+q+'Name').text = new_name
        owner.write_text(xml_namespaces.render(tree, original_owner, scopes), encoding='utf-8')
        expected_native_ids = {register, field_id}
        if edit:
            view.declaration(role)
            object_resources.read_source(view,role,{stream})
            original = (view.frozen/rights_path).read_bytes()
            submitted = original.replace(b'<condition>TRUE<', b'<condition>FALSE<')
            self.assertNotEqual(submitted,original)
            if explicit:
                submitted = submitted.replace(f'<field>{old_name}<'.encode(),f'<field>{dimension_name}<'.encode())
                expected_native_ids.add(dimension_id)
            rights.parent.mkdir(parents=True)
            rights.write_bytes(submitted)
            effective = submitted.replace(f'.Resource.{old_name}<'.encode(),f'.Resource.{new_name}<'.encode())
            effective = effective.replace(f'<field>{old_name}<'.encode(),f'<field>{new_name}<'.encode())

        self.life.calls.clear()
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Addressed preparation needs no complete CF')):
            dto = self.life.prepare()
        sent = packet_objects(dto)
        self.assertEqual(set(sent), {register, role} if edit else {register})
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertIn(field_id.encode(),sent[register][1])
        self.assertEqual(before[stream],original_stream)
        if not edit:
            self.assertFalse(any(row['name']==stream for _,streams in self.life.calls for row in streams))
            self.assertNotIn(rights_path,dto['target_files'])
            self.assertNotIn('projected_reference_files',dto['review'])
            self.life.promote_locally(dto)
            current = self.life.case.objects[role][0][11]
            self.assertEqual(external_versions(current)[stream],original_version)
            return
        self.assertIn(stream,sent[role][2])
        self.assertEqual(sent[role][1], original_body)
        self.assertIn(b'"FALSE"', sent[role][2][stream])
        self.assertEqual(role_rights_native.file_references(sent[role][2][stream]), expected_native_ids)
        self.assertEqual(dto['target_files'][rights_path],effective)
        self.assertEqual(dto['source_files'][rights_path],original)
        self.assertEqual(rights.read_bytes(),submitted)
        self.assertEqual(set(object_resources.partial.scan(self.life.working)),{register_path,rights_path})
        self.assertIn(new_name,dto['review']['diff'])
        self.assertEqual(dto['review']['projected_reference_files'][rights_path]['sha256'],repository_cache.digest(submitted))
        return register, role, rights_path

    def test_addressed_field_rename_projects_role_selectors_without_role_declaration(self):
        from test_agent_addressed_sources import AddressedAgentSourceTests

        register, role, rights_path = self.addressed_resource_rename_with_rights()
        driver = AddressedAgentSourceTests()
        driver.life = self.life
        result, saved, streams = driver.invoke(mcp_call=True)
        self.assertIn(role+'.0',streams)
        self.assertEqual(set(saved['packet']['changed_ids']),{register,role})
        self.assertIn(rights_path,result['plan']['changed_files'])

    def test_addressed_field_rename_preserves_explicit_restriction_field(self):
        self.addressed_resource_rename_with_rights(explicit=True)

    def test_addressed_field_rename_keeps_unsubmitted_role_stream(self):
        self.addressed_resource_rename_with_rights(edit=False)

    def test_backend_rights_denial_loss_is_rejected_before_packet_creation(self):
        oid,_,path=self.role_source();raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree.find('{http://v8.1c.ru/8.2/roles}object/{http://v8.1c.ru/8.2/roles}right/{http://v8.1c.ru/8.2/roles}value').text='false'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        # A non-reversible rights stream must also fail if detected during the inverse proof.
        with self.assertRaisesRegex(ValueError,
                r'different Rights\.xml|^Compiler source export loses native resource values: '+re.escape(oid)+r'\.0$'):
            self.life.prepare()

    def test_role_rights_can_remove_permissions_by_replacing_the_whole_file(self):
        from crs_tools.changes import role_rights_native
        oid,catalog,path=self.role_source();raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        for node in tree.findall('{http://v8.1c.ru/8.2/roles}object'):tree.remove(node)
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertNotIn(catalog,role_rights_native.file_references(packet_objects(dto)[oid][2][oid+'.0']))

    def test_role_rights_can_replace_a_catalog_reference_with_a_form_reference(self):
        oid,catalog,path=self.role_source();raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        namespace='{http://v8.1c.ru/8.2/roles}'
        tree.find(namespace+'object/'+namespace+'name').text='CommonForm.CRSAPI_StartPage'
        tree.find(namespace+'object/'+namespace+'right/'+namespace+'name').text='View'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        form=next(key for key,row in self.life.case.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('CommonForm'))
        self.assertIn(form,dto['review']['compilation_context']['object_ids'])
        self.assertEqual(set(packet_objects(dto)),{oid})

    def test_role_rights_support_a_standard_attribute_reference(self):
        oid,catalog,path=self.role_source();raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        namespace='{http://v8.1c.ru/8.2/roles}'
        node=tree.find(namespace+'object/'+namespace+'name');node.text+='.StandardAttribute.Description'
        tree.find(namespace+'object/'+namespace+'right/'+namespace+'name').text='Edit'
        tree.find(namespace+'object/'+namespace+'right/'+namespace+'value').text='false'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertIn(catalog,dto['review']['compilation_context']['object_ids'])
        self.assertEqual(set(packet_objects(dto)),{oid})

    def test_incomplete_rights_export_cannot_pass_the_native_inverse(self):
        execute=object_xml_changes.subprocess.run;changed=[]
        def corrupt(args,**kwargs):
            result=execute(args,**kwargs)
            if not changed and (folder:=compiler_xml_output(args)) is not None:
                for path in folder.rglob('Rights.xml'):
                    text=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
                    value=tree.find('{http://v8.1c.ru/8.2/roles}object/{http://v8.1c.ru/8.2/roles}right/{http://v8.1c.ru/8.2/roles}name')
                    value.text='View';path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8');changed.append(path)
            return result
        with mock.patch.object(object_xml_changes.subprocess,'run',corrupt):
            with self.assertRaisesRegex(ValueError,'loses native resource values'):self.role_source()
        self.assertTrue(changed)

    def test_rights_discovery_warning_requires_an_explicit_native_proof(self):
        oid,_,_=self.role_source()
        with self.assertRaisesRegex(object_xml_changes.ExportUnavailable,'unsupported properties'):
            object_xml_changes.export(Path(self.life.request['executable']),self.life.request['platform'],
                self.source_view.sources(),oid,self.life.case.work/'unproved-rights',selected_assets={oid+'.0'})
        execute=object_xml_changes.subprocess.run;injected=[]
        def extra_diagnostic(args,**kwargs):
            result=execute(args,**kwargs)
            if not result.returncode and args[1]=='mssql-dump-config':
                report=json.loads(result.stdout.decode('utf-8-sig'))
                rows=report['tables'][0]['source_assets']['affected_assets']
                if any(row.get('code')=='source_asset.discovery.role_rights_decoder_failed' for row in rows):
                    rows.append(dict(source_row_id=oid+'.0',code='source_asset.unknown',classification='source_asset_candidate_missing'))
                    result.stdout=json.dumps(report).encode('utf-8');injected.append(True)
            return result
        with mock.patch.object(object_xml_changes.subprocess,'run',extra_diagnostic), \
                mock.patch.object(object_resources,'verify_source') as verifier:
            with self.assertRaisesRegex(object_xml_changes.ExportUnavailable,'unsupported properties'):
                object_resources.read_source(self.source_view,oid,{oid+'.0'})
            verifier.assert_not_called()
        self.assertTrue(injected)

    def test_binary_template_can_be_cleared_without_inventing_native_bytes(self):
        oid,path=self.binary_template_source();path.write_bytes(b'')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])

    def test_binary_clear_and_metadata_edit_share_the_same_packet(self):
        oid,binary=self.binary_template_source();binary.write_bytes(b'')
        path=self.life.working/'CommonTemplates/AddressedBinary.xml';text=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        tree[0].find(self.life.model.inline.q+'Properties/'+self.life.model.inline.q+'Comment').text='Clear binary with metadata'
        path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid]);self.assertIn('Clear binary with metadata',dto['review']['diff'])
        docs,_,streams=packet_objects(dto)[oid]
        self.assertNotIn(oid+'.0',{native.val(value) for value in docs[0][11][1::2]});self.assertNotIn(oid+'.0',streams)

    @staticmethod
    def png(rgb):
        def chunk(tag,raw):return struct.pack('>I',len(raw))+tag+raw+struct.pack('>I',zlib.crc32(tag+raw)&0xffffffff)
        return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',1,1,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b'\0'+bytes(rgb)))+chunk(b'IEND',b'')

    def picture_source(self):
        oid,path=self.add_object('CommonPicture','AddressedPicture',[('AvailabilityForChoice','true'),('AvailabilityForAppearance','true')])
        picture=path.with_suffix('')/'Ext/Picture.xml';picture.parent.mkdir(parents=True)
        picture.write_bytes(b'<ExtPicture xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" version="2.21"><Picture><xr:Abs>Picture.png</xr:Abs><xr:LoadTransparent>false</xr:LoadTransparent></Picture></ExtPicture>')
        binary=picture.with_suffix('')/'Picture.png';binary.parent.mkdir();binary.write_bytes(self.png((255,0,0)))
        created=self.life.prepare();self.life.promote_locally(created);self.source_resource(oid,{oid+'.0'})
        return oid,self.life.working/'CommonPictures/AddressedPicture/Ext/Picture/Picture.png'

    def test_picture_binary_change_updates_its_whole_native_stream(self):
        oid,path=self.picture_source();path.write_bytes(self.png((0,255,0)));dto=self.life.prepare()
        self.assertEqual(dto['changed_ids'],[oid]);self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])
        self.assertIn(path.relative_to(self.life.working).as_posix(),dto['review']['changed_files'])

    def test_unreferenced_picture_companion_is_rejected_by_whole_export(self):
        _,path=self.picture_source();path.with_name('unexpected.bin').write_bytes(b'not referenced by Picture.xml')
        with self.assertRaisesRegex(ValueError,'reverse export differs'):self.life.prepare()

    def test_compound_resource_without_its_primary_file_is_not_a_replacement(self):
        _,path=self.picture_source();(path.parent.parent/'Picture.xml').unlink()
        path.write_bytes(self.png((0,255,0)))
        with self.assertRaisesRegex(ValueError,'Materialize every selected owner file'):self.life.prepare()

    def predefined_source(self):
        saved=json.loads(Path(__file__).parent.joinpath('fixtures/compiled_predefined_references.json').read_text())
        case=json.loads(zlib.decompress(base64.b64decode(saved['zlib'])))
        oid=self.life.oid;self.add_source_stream(oid,'.1c',base64.b64decode(case['image'][case['owner_id']+'.1c']))
        self.source_resource(oid,{oid+'.1c'})
        return oid,next(self.life.working.rglob('Predefined.xml'))

    def xdtopackage_source(self):
        namespace='urn:crs:addressed-package'
        oid,path=self.add_object('XDTOPackage','AddressedPackage',[('Namespace',namespace)])
        binary=path.with_suffix('')/'Ext/Package.bin';binary.parent.mkdir(parents=True)
        binary.write_bytes(b'\xef\xbb\xbf<package xmlns="http://v8.1c.ru/8.1/xdto" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" targetNamespace="'+namespace.encode()+b'"/>')
        self.life.promote_locally(self.life.prepare());self.source_resource(oid,{oid+'.0'})
        return oid,self.life.working/'XDTOPackages/AddressedPackage/Ext/Package.bin'

    def test_xdto_package_is_replaced_as_a_whole_file(self):
        oid,path=self.xdtopackage_source()
        path.write_bytes(path.read_bytes().replace(b'/>',b'><valueType name="AddressedCode" base="xs:string"/></package>'))
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])

    def scheduled_job_source(self,*,assigned=True):
        if assigned:
            _,module=self.add_object('CommonModule','AddressedJobs',[('Global','false'),('ClientManagedApplication','false'),
                ('Server','true'),('ExternalConnection','false'),('ClientOrdinaryApplication','false'),('ServerCall','false'),
                ('Privileged','false'),('ReturnValuesReuse','DontUse')])
            handler=module.with_suffix('')/'Ext/Module.bsl';handler.parent.mkdir(parents=True)
            # This is a test-only input fixture, not a production task handler.
            handler.write_text('// Тестовый обработчик расписания\nProcedure Run() Export\nEndProcedure\n',encoding='utf-8')
            self.life.promote_locally(self.life.prepare())
        oid,path=self.add_object('ScheduledJob','AddressedJob',[('MethodName','CommonModule.AddressedJobs.Run' if assigned else None),('Description',None),('Key',None),
            ('Use','false'),('Predefined','false'),('RestartCountOnFailure','0'),('RestartIntervalOnFailure','0')])
        schedule=path.with_suffix('')/'Ext/Schedule.xml';schedule.parent.mkdir(parents=True)
        schedule.write_bytes(b'<JobSchedule xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:ent="http://v8.1c.ru/8.1/data/enterprise" version="2.21">'
            b'<Schedule BeginDate="0001-01-01" EndDate="0001-01-01" BeginTime="08:00:00" EndTime="00:00:00" CompletionTime="00:00:00" CompletionInterval="0" RepeatPeriodInDay="60" RepeatPause="0" WeekDayInMonth="0" DayInMonth="0" WeeksPeriod="1" DaysRepeatPeriod="1">'
            b'<ent:WeekDays>1 2 3 4 5 6 7</ent:WeekDays><ent:Months>1 2 3 4 5 6 7 8 9 10 11 12</ent:Months></Schedule></JobSchedule>')
        self.life.promote_locally(self.life.prepare());self.source_resource(oid,{oid+'.0'})
        return oid,self.life.working/'ScheduledJobs/AddressedJob/Ext/Schedule.xml'

    def index_source(self,*,inline=False,kind='Document',create_index=True):
        q=self.life.model.inline.q
        if kind=='Document':
            oid=next(key for key,row in self.life.case.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('Document'))
        elif kind!='Catalog':
            fixture=Path(__file__).parent/'fixtures/ibcmd_indexes/AccumulationRegister.xml'
            raw=fixture.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
            old=tree[0].findtext(q+'Properties/'+q+'Name');name='AddressedIndex'+kind
            oid,definition=self.add_object(kind,name,[])
            children=tree[0].find(q+'ChildObjects')
            if children is not None:tree[0].remove(children)
            tree[0].set('uuid',oid)
            raw=xml_namespaces.render(tree,raw,scopes).replace(old,name)
            xr='{http://v8.1c.ru/8.3/xcf/readable}'
            for node in tree[0].iter():
                if node.tag in (xr+'TypeId',xr+'ValueId') and node.text:raw=raw.replace(node.text,str(uuid.uuid4()))
            definition.write_text(raw,encoding='utf-8');self.life.promote_locally(self.life.prepare())
        else:oid=self.life.oid
        self.source_resource(oid,set())
        if inline or kind!='Catalog':
            self.life.model.inline.path=self.life.working/self.source_view.data['objects'][oid]['definition']['path']
            self.life.model.inline.owner_name=self.source_view.data['objects'][oid]['definition']['name']
            def insert(node):
                properties=node.find(q+'Properties')
                excluded={'Use'} if kind=='Document' else {'Use','DataHistory','FillFromFillingValue','FillValue'} if kind=='AccumulationRegister' else set()
                for child in list(properties):
                    if child.tag.removeprefix(q) in excluded:properties.remove(child)
                owner=self.life.model.inline.path;raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
                tree.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
                children=tree[0].find(q+'ChildObjects')
                if children is None:children=E.SubElement(tree[0],q+'ChildObjects')
                children.append(node);owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
            with mock.patch.object(self.life.model.inline,'insert',insert):self.life.model.inline.add_attribute()
            self.life.promote_locally(self.life.prepare());self.source_resource(oid,set())
        definition=self.source_view.data['objects'][oid]['definition'];self.index_definition=definition['path']
        name=definition['name'];suffix={'Catalog':'.1d','Document':'.3','AccumulationRegister':'.4'}[kind]
        path=self.life.working/(self.index_definition[:-4]+'/Ext/AdditionalIndexes.xml')
        if not create_index:return oid,path
        path.parent.mkdir(parents=True)
        index=str(uuid.uuid4())
        path.write_text('<AdditionalIndexes xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21">'
            '<AdditionalIndex id="'+index+'"><Name>AddressedIndex</Name><Table>'+kind+'.'+name+'</Table>'
            '<IndexedFields><Field>'+('Code' if kind=='Catalog' and not inline else 'InlineA')+'</Field></IndexedFields>'
            '<AdditionalFields/></AdditionalIndex></AdditionalIndexes>',encoding='utf-8')
        self.life.promote_locally(self.life.prepare());self.source_resource(oid,{oid+suffix})
        return oid,self.life.working/(self.index_definition[:-4]+'/Ext/AdditionalIndexes.xml')

    def test_additional_index_is_changed_as_a_whole_file(self):
        oid,path=self.index_source();raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        namespace='{http://v8.1c.ru/8.3/xcf/extrnprops}'
        tree[0].find(namespace+'Name').text='AddressedRenamedIndex'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.3'])
        local=tree[0].get('id')
        self.assertNotIn(local,dto['verification'][0]['features'])

    def test_omitted_index_is_preserved_when_only_owner_metadata_changes(self):
        oid,path=self.index_source();path.unlink()
        owner=self.life.working/self.index_definition;raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0].find(self.life.model.inline.q+'Properties/'+self.life.model.inline.q+'Comment').text='Keep the existing index'
        owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertTrue(all(row['name']!=oid+'.3' or row['action']==0 for row in dto['externals']))
        self.assertNotIn(oid+'.3',packet_objects(dto)[oid][2])

    def remove_indexed_attribute(self):
        owner=self.life.working/self.index_definition;raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(self.life.model.inline.q+'ChildObjects')
        for node in list(children):
            if node.get('uuid')==self.life.model.inline.feature:children.remove(node)
        owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')

    def test_retained_index_blocks_deletion_of_its_attribute(self):
        _,path=self.index_source(inline=True);path.unlink();self.remove_indexed_attribute()
        with self.assertRaisesRegex(ValueError,'references deleted metadata'):self.life.prepare()

    def test_submitted_index_rebinds_replaced_attribute_with_same_name(self):
        from crs_tools.metadata import native_resource_references

        for kind,suffix in (('Catalog','.1d'),('Document','.3'),('AccumulationRegister','.4')):
            with self.subTest(kind=kind):
                fixture=ObjectResourceTests()
                fixture.setUp()
                self.addCleanup(fixture.doCleanups)
                oid,path=fixture.index_source(inline=True,kind=kind)
                original_index=path.read_bytes()
                owner=fixture.life.working/fixture.index_definition
                before=fixture.life.model.inline.feature
                after=str(uuid.uuid4())
                raw=owner.read_text(encoding='utf-8-sig')
                owner.write_text(raw.replace(before,after),encoding='utf-8')
                dto=fixture.life.prepare()
                self.assertEqual(dto['changed_ids'],[oid])
                self.assertEqual(path.read_bytes(),original_index)
                indexes=set()
                key=oid+suffix
                updated=native_resource_references.additional_indexes(packet_objects(dto)[oid][2][key],index_ids=indexes)
                self.assertEqual(updated,{oid,after})
                self.assertEqual(len(indexes),1)

    def test_clearing_the_whole_index_collection_allows_attribute_deletion(self):
        oid,path=self.index_source(inline=True);self.remove_indexed_attribute()
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);tree[:]=[]
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertNotIn(self.life.model.inline.feature,dto['verification'][0]['features'])

    def test_catalog_index_write_uses_the_registered_suffix_and_code_field(self):
        from crs_tools.metadata import native_resource_references

        oid,path=self.index_source(kind='Catalog')
        path.write_bytes(path.read_bytes().replace(b'AddressedIndex',b'RenamedCatalogIndex'))
        dto=self.life.prepare()
        key=oid+'.1d'
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[key])
        standard=set()
        self.assertEqual(native_resource_references.additional_indexes(packet_objects(dto)[oid][2][key],standard_fields=standard),{oid})
        self.assertTrue(standard)

    def tabular_index_source(self):
        oid,path=self.index_source();q=self.life.model.inline.q
        owner=self.life.working/self.index_definition
        self.life.model.inline.path=owner
        self.life.model.inline.owner_name=self.source_view.data['objects'][oid]['definition']['name']
        def insert(section):
            # The saved section is a Catalog fixture. Use Document identities
            # and properties for this independently compiled test input.
            properties=section.find(q+'Properties')
            properties.remove(properties.find(q+'Use'))
            for node in section.iter():
                if node.tag==compiled_graph.XR+'GeneratedType':node.set('name',node.get('name').replace('CatalogTabularSection','DocumentTabularSection'))
            raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
            tree.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
            tree[0].find(q+'ChildObjects').append(section)
            owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        with mock.patch.object(self.life.model.inline,'insert',insert):self.life.model.inline.add_tabular()
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        ns='{http://v8.1c.ru/8.3/xcf/extrnprops}'
        tree[0].find(ns+'Table').text+='.Rows'
        tree[0].find(ns+'IndexedFields/'+ns+'Field').text='Text'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        self.life.promote_locally(self.life.prepare());self.source_resource(oid,{oid+'.3'})
        owner=self.life.working/self.index_definition
        section=E.fromstring(owner.read_bytes())[0].find(q+'ChildObjects/'+q+'TabularSection')
        self.index_section=section.get('uuid')
        self.index_fields={node.findtext(q+'Properties/'+q+'Name'):node.get('uuid') for node in section.findall(q+'ChildObjects/'+q+'Attribute')}
        return oid,self.life.working/(self.index_definition[:-4]+'/Ext/AdditionalIndexes.xml')

    def test_tabular_index_keeps_ordered_declared_and_additional_fields(self):
        from crs_tools.metadata import native_resource_references
        oid,path=self.tabular_index_source();raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        ns='{http://v8.1c.ru/8.3/xcf/extrnprops}'
        indexed=tree[0].find(ns+'IndexedFields');indexed.insert(0,E.Element(ns+'Field'));indexed[0].text='Active'
        E.SubElement(tree[0].find(ns+'AdditionalFields'),ns+'Field').text='Quantity'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.3'])
        self.assertEqual(native_resource_references.additional_indexes(packet_objects(dto)[oid][2][oid+'.3']),
            {self.index_section,self.index_fields['Active'],self.index_fields['Text'],self.index_fields['Quantity']})

    def test_tabular_index_projects_table_and_field_rename(self):
        from crs_tools.metadata import native_resource_references

        oid,path=self.tabular_index_source()
        key=oid+'.3'
        original,=native_resource_references.additional_index_rows(self.life.model.image[key])
        declaration=self.life.working/self.index_definition
        raw=declaration.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        q=self.life.model.inline.q
        section=tree[0].find(q+'ChildObjects/'+q+'TabularSection')
        section.find(q+'Properties/'+q+'Name').text='RenamedRows'
        for node in section.findall('.//'+compiled_graph.XR+'GeneratedType'):
            node.set('name',node.get('name').removesuffix('.Rows')+'.RenamedRows')
        field=next(node for node in section.findall(q+'ChildObjects/'+q+'Attribute')
                   if node.get('uuid')==self.index_fields['Text'])
        field.find(q+'Properties/'+q+'Name').text='RenamedText'
        declaration.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        relative=path.relative_to(self.life.working).as_posix()
        before=path.read_bytes()
        pure=self.life.prepare()
        self.assertNotIn(key,packet_objects(pure)[oid][2])
        self.assertIn(b'.RenamedRows<',pure['target_files'][relative])
        self.assertIn(b'>RenamedText<',pure['target_files'][relative])
        path.write_bytes(before.replace(b'AddressedIndex',b'EditedIndex').replace(b'.Rows</',b'.RenamedRows</'))
        edited=self.life.prepare()
        actual,=native_resource_references.additional_index_rows(packet_objects(edited)[oid][2][key])
        self.assertEqual(actual,original._replace(name='EditedIndex'))
        self.assertIn(b'.RenamedRows<',edited['target_files'][relative])
        self.assertIn(b'>RenamedText<',edited['target_files'][relative])

    def test_tabular_index_preserves_the_native_line_number_encoding(self):
        from crs_tools.metadata import native_resource_references

        oid,path=self.tabular_index_source();raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        ns='{http://v8.1c.ru/8.3/xcf/extrnprops}'
        indexed=tree[0].find(ns+'IndexedFields');indexed.insert(0,E.Element(ns+'Field'));indexed[0].text='LineNumber'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare()
        row,=native_resource_references.additional_index_rows(packet_objects(dto)[oid][2][oid+'.3'])
        self.assertEqual(row.indexed_fields,(-10,self.index_fields['Text']))

    def remove_indexed_section(self):
        owner=self.life.working/self.index_definition;raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        q=self.life.model.inline.q;children=tree[0].find(q+'ChildObjects')
        section=children.find(q+'TabularSection');removed={node.get('uuid') for node in section.iter() if node.get('uuid')}
        children.remove(section);owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        return removed

    def test_retained_index_blocks_deletion_of_its_tabular_section(self):
        _,path=self.tabular_index_source();path.unlink();self.remove_indexed_section()
        with self.assertRaisesRegex(ValueError,'references deleted metadata'):self.life.prepare()

    def test_deleting_tabular_section_and_its_indexes_is_one_whole_object_change(self):
        oid,path=self.tabular_index_source();removed=self.remove_indexed_section()
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);tree[:]=[]
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid]);self.assertFalse(dto['removed_ids'])
        self.assertFalse(removed & set(dto['verification'][0]['features']))
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.3'])

    def test_accumulation_register_index_uses_the_registered_route(self):
        oid,path=self.index_source(kind='AccumulationRegister');raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0].find('{http://v8.1c.ru/8.3/xcf/extrnprops}Name').text='RegisterIndexRenamed'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.4'])

    def style_source(self):
        oid,path=self.add_object('Style','AddressedStyle',[])
        style=path.with_suffix('')/'Ext/Style.xml';style.parent.mkdir(parents=True)
        style.write_bytes(b'<Style xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" xmlns:web="http://v8.1c.ru/8.1/data/ui/colors/web" version="2.21"><Item name="FormBackColor"><Color>web:Cream</Color></Item></Style>')
        self.life.promote_locally(self.life.prepare());self.source_resource(oid,{oid+'.0'})
        return oid,self.life.working/'Styles/AddressedStyle/Ext/Style.xml'

    def test_style_is_replaced_as_a_whole_file(self):
        oid,path=self.style_source();raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0][0].text='#FFC8C8';path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])

    def test_unassigned_job_requires_a_complete_compiler_declaration(self):
        try:
            oid,path=self.scheduled_job_source(assigned=False)
        except object_xml_changes.ExportUnavailable as error:
            self.assertIn('metadata_source.scheduledjob.unknown.legacy_option_none',str(error))
            return
        declaration=E.parse(self.life.working/'ScheduledJobs/AddressedJob.xml').getroot()
        q=self.life.model.inline.q
        self.assertEqual(declaration[0].findtext(q+'Properties/'+q+'MethodName'),'')
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0].set('RepeatPeriodInDay','120')
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare()
        self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])

    def style_custom_item_change(self,*,brand=False):
        color,definition=self.add_object('StyleItem','AddressedColor',[('Type','Color')])
        raw=definition.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree.set('xmlns:ui','http://v8.1c.ru/8.1/data/ui')
        value=E.SubElement(tree[0].find(self.life.model.inline.q+'Properties'),self.life.model.inline.q+'Value')
        value.set('{http://www.w3.org/2001/XMLSchema-instance}type','ui:Color');value.text='#FFFFFF'
        definition.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        self.life.promote_locally(self.life.prepare())
        oid,path=self.style_source();raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        item=E.SubElement(tree,'{http://v8.1c.ru/8.3/xcf/extrnprops}Item',dict(name='StyleItem.AddressedColor'))
        E.SubElement(item,'{http://v8.1c.ru/8.3/xcf/extrnprops}Color').text='#FFC8C8'
        if brand:
            ns='{http://v8.1c.ru/8.3/xcf/extrnprops}';tree.set('xmlns:style','http://v8.1c.ru/8.1/data/ui/style')
            font=E.SubElement(tree,ns+'Item',dict(name='TextFont'));E.SubElement(font,ns+'Font',dict(ref='style:TextFont',kind='StyleItem',bold='true'))
            border=E.SubElement(tree,ns+'Item',dict(name='ControlBorder'));E.SubElement(border,ns+'Border',dict(ref='style:ControlBorder'))
            brand_item=E.SubElement(tree,ns+'Item',dict(name='FirstBrand'));E.SubElement(brand_item,ns+'Color').text='style:AddressedColor'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        return oid,color,self.life.prepare()

    def test_style_custom_item_loads_its_real_declaration_as_context(self):
        oid,color,dto=self.style_custom_item_change();self.assertEqual(dto['changed_ids'],[oid])
        self.assertIn(color,dto['review']['compilation_context']['object_ids'])
        self.assertEqual(set(packet_objects(dto)),{oid})
        self.assertEqual(native.metadata_relations(packet_objects(dto)[oid][0][0][14]).get(color),0)

    def test_style_brand_revision_keeps_custom_references_and_font_border_values(self):
        from crs_tools.metadata import native_resource_references
        oid,color,dto=self.style_custom_item_change(brand=True)
        stream=packet_objects(dto)[oid][2][oid+'.0']
        self.assertEqual(native.val(native.Parser(stream.decode('utf-8-sig')).documents()[0][0]),'2')
        self.assertEqual(native_resource_references.style(stream),{color})
        self.assertEqual(dto['changed_ids'],[oid])

    def test_retained_style_blocks_deletion_of_its_custom_item(self):
        _,_,dto=self.style_custom_item_change();self.life.promote_locally(dto)
        root=self.life.root_source();raw=root.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        children=tree[0].find(self.life.model.inline.q+'ChildObjects')
        for node in list(children):
            if node.tag==self.life.model.inline.q+'StyleItem' and node.text=='AddressedColor':children.remove(node)
        root.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'references deleted metadata'):self.life.prepare()

    def test_job_schedule_is_replaced_as_a_whole_file(self):
        oid,path=self.scheduled_job_source();raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0].set('BeginTime','09:30:00');tree[0].set('RepeatPeriodInDay','120')
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.0'])

    def test_catalog_predefined_data_uses_the_same_whole_resource_entry(self):
        oid,path=self.predefined_source();text=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        description=next(node for node in tree.iter() if node.tag.rsplit('}',1)[-1]=='Description')
        description.text='CRS predefined change';path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[oid+'.1c'])

    def test_explicit_empty_predefined_collection_clears_its_items(self):
        oid,path=self.predefined_source();text=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
        tree[:]=[];path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid])

    def cleared_predefined_source(self):
        oid,path=self.predefined_source();raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);tree[:]=[]
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8');self.life.promote_locally(self.life.prepare())
        return oid,path

    def test_addressed_metadata_edit_after_predefined_clear_keeps_the_empty_file(self):
        oid,_=self.cleared_predefined_source()
        owner=self.life.working/self.life.model.name;raw=owner.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0].find(self.life.model.inline.q+'Properties/'+self.life.model.inline.q+'Comment').text='Addressed metadata after predefined clear'
        owner.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8');dto=self.life.prepare()
        self.assertEqual(dto['changed_ids'],[oid]);self.assertTrue(all(row['action']==0 for row in dto['externals']))

    def test_empty_predefined_source_still_requires_the_exact_native_inverse(self):
        from crs_tools.formats import cf_records
        oid,path=self.cleared_predefined_source();name=path.relative_to(self.life.working).as_posix()
        view=self.source_resource(oid,set());execute=cf_records.read_records;changed=[]
        def corrupt(cf,names,*args,**kwargs):
            values=execute(cf,names,*args,**kwargs)
            if Path(cf).name=='proof.cf' and oid+'.1c' in values:
                rows=native.Parser(values[oid+'.1c'].decode('utf-8-sig')).documents();rows[0][0]=native.atom('999')
                values[oid+'.1c']=native.text_bytes(rows);changed.append(True)
            return values
        with mock.patch.object(cf_records,'read_records',side_effect=corrupt):
            with self.assertRaisesRegex(ValueError,'loses native resource values'):view.resources(oid,codec='Predefined')
        self.assertTrue(changed);self.assertNotIn(name,view.data['files'])

    def test_incomplete_predefined_source_export_cannot_pass_the_native_inverse(self):
        execute=object_xml_changes.subprocess.run;changed=[]
        def corrupt(args,**kwargs):
            result=execute(args,**kwargs)
            if not changed and (folder:=compiler_xml_output(args)) is not None:
                for path in folder.rglob('Predefined.xml'):
                    text=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(text)
                    node=next(node for node in tree.iter() if node.tag.rsplit('}',1)[-1]=='Description')
                    node.text='Lost original native description';path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8');changed.append(path)
            return result
        with mock.patch.object(object_xml_changes.subprocess,'run',corrupt):
            with self.assertRaisesRegex(ValueError,'loses native resource values'):
                self.test_catalog_predefined_data_uses_the_same_whole_resource_entry()
        self.assertTrue(changed)


if __name__=='__main__':unittest.main()
