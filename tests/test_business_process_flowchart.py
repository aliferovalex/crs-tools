"""Whole maps of business-process routes through the ordinary CRS entry points."""
import base64
import json
import os
from pathlib import Path
import unittest
import uuid
from unittest import mock
from xml.etree import ElementTree as ET

import test_object_lifecycle as fixtures
import test_other_standard as metadata_fixtures
import test_partial_resources as partial_fixtures
import test_predefined_rebinding as predefined_fixtures
from crs_tools.build import configuration_commit
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.metadata import metadata_structure
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_resource_references
from crs_tools.changes import object_bootstrap
from crs_tools.changes import object_resources
from crs_tools.changes import packet_builder
from crs_tools.workspace import partial_workspace
from crs_tools.exports import partial_baseline
from crs_tools.workspace import repository_baseline
from crs_tools.cache import repository_cache
from crs_tools.formats import xml_namespaces
from test_partial_structure_preparation import packet_objects


def flowchart_xml(point_id):
    return ('''<GraphicalSchema xmlns="http://v8.1c.ru/8.3/xcf/scheme"
 xmlns:sch="http://v8.1c.ru/8.2/data/graphscheme"
 xmlns:style="http://v8.1c.ru/8.1/data/ui/style" xmlns:v8ui="http://v8.1c.ru/8.1/data/ui"
 xmlns:sys="http://v8.1c.ru/8.1/data/ui/fonts/system"
 xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" version="2.21">
 <BackColor>style:FieldBackColor</BackColor><GridEnabled>true</GridEnabled><DrawGridMode>Lines</DrawGridMode>
 <GridHorizontalStep>20</GridHorizontalStep><GridVerticalStep>20</GridVerticalStep>
 <PrintParameters><TopMargin>10</TopMargin><LeftMargin>10</LeftMargin><BottomMargin>10</BottomMargin><RightMargin>10</RightMargin>
 <BlackAndWhite>false</BlackAndWhite><FitPageMode>Auto</FitPageMode></PrintParameters>
 <Items><Start id="1" uuid="''' + point_id + '''"><Properties><Name>BeginRoute</Name><Title/><ToolTip/>
 <TabOrder>0</TabOrder><BackColor>auto</BackColor><TextColor>style:FormTextColor</TextColor><LineColor>style:BorderColor</LineColor>
 <GroupNumber>0</GroupNumber><ZOrder>0</ZOrder><Hyperlink>false</Hyperlink><Transparent>false</Transparent>
 <Font ref="sys:DefaultGUIFont" kind="WindowsFont"/><HorizontalAlign>Center</HorizontalAlign><VerticalAlign>Center</VerticalAlign>
 <PictureLocation>Left</PictureLocation><Location top="20" left="20" bottom="60" right="60"/>
 <Border width="1" gap="false"><v8ui:style xsi:type="sch:ConnectorLineType">Solid</v8ui:style></Border>
 <Picture/><PictureSize>AutoSize</PictureSize></Properties><Events><Event name="BeforeStart"/></Events></Start></Items>
 </GraphicalSchema>''').encode()


def style_fixture(life):
    import test_object_resources as resources
    import test_template_resources as templates

    style=templates.TemplateResourceTests()
    style.life=life
    style.resource=resources.ObjectResourceTests()
    style.resource.life=life
    return style


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class BusinessProcessFlowchartTests(unittest.TestCase):
    def setUp(self):
        self.life = fixtures.ObjectLifecycleTests()
        self.life.setUp()
        self.addCleanup(self.life.doCleanups)

    def create_files(self, predefined=None):
        root = self.life.root_source() if predefined is None else self.life.working / 'Configuration.xml'
        namespace = metadata_fixtures.Q
        metadata_fixtures.OtherStandardTests.setUpClass()
        cases = metadata_fixtures.OtherStandardTests.cases
        raw = root.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(raw)
        children = tree[0].find(namespace + 'ChildObjects')
        declarations_to_create = [(kind, folder, next(row['xml'] for row in cases
                                   if (row['kind'], row['phase']) == (kind, 'default')))
                                  for kind, folder in (('Task', 'Tasks'), ('BusinessProcess', 'BusinessProcesses'))]
        if predefined is not None:
            fixture = Path(__file__).with_name('fixtures') / 'native_register_collections_851.json'
            declarations_to_create.append(('InformationRegister', 'InformationRegisters',
                json.loads(fixture.read_text(encoding='utf-8'))['request']['object_xml']))
        for kind, folder, sample in declarations_to_create:
            document, bindings = xml_namespaces.parse(sample)
            body = document[0]
            declarations = body.find(namespace + 'ChildObjects')
            declarations.clear()
            name = body.findtext(namespace + 'Properties/' + namespace + 'Name')
            properties = body.find(namespace + 'Properties')
            if kind == 'Task' and predefined is not None:
                self.address_id = str(uuid.uuid4())
                attribute = predefined.graph.attribute('self-reference', 'RouteRole', self.address_id, 'CycleB', owner_kind='Document')
                attribute.tag = namespace + 'AddressingAttribute'
                declarations.append(attribute)
                properties.find(namespace + 'Addressing').text = 'InformationRegister.CRSAPI_CollectionRegister'
                properties.find(namespace + 'MainAddressingAttribute').text = 'Task.CRSFormOwnerTask.AddressingAttribute.RouteRole'
                address_properties = attribute.find(namespace + 'Properties')
                dimension_link = ET.Element(namespace + 'AddressingDimension')
                dimension_link.text = 'InformationRegister.CRSAPI_CollectionRegister.Dimension.RouteRole'
                address_properties.insert(list(address_properties).index(address_properties.find(namespace + 'FullTextSearch')), dimension_link)
                document.set('xmlns:cfg', 'http://v8.1c.ru/8.1/data/enterprise/current-config')
                document.set('xmlns:xs', 'http://www.w3.org/2001/XMLSchema')
            elif kind == 'InformationRegister':
                dimension = predefined.graph.attribute('self-reference', 'RouteRole', str(uuid.uuid4()), 'CycleB', owner_kind='Document')
                dimension.tag = namespace + 'Dimension'
                declarations.append(dimension)
                props = dimension.find(namespace + 'Properties')
                tail_position = list(props).index(props.find(namespace + 'Indexing'))
                for offset, (property_name, value) in enumerate((('Master', 'false'), ('MainFilter', 'true'),
                                                                ('DenyIncompleteValues', 'false'))):
                    element = ET.Element(namespace + property_name)
                    element.text = value
                    props.insert(tail_position + offset, element)
                ET.SubElement(props, namespace + 'TypeReductionMode').text = 'TransformValues'
                document.set('xmlns:cfg', 'http://v8.1c.ru/8.1/data/enterprise/current-config')
            ET.SubElement(children, namespace + kind).text = name
            path = self.life.working / folder / (name + '.xml')
            path.parent.mkdir()
            path.write_text(xml_namespaces.render(document, sample, bindings), encoding='utf-8')
            if kind == 'BusinessProcess':
                self.process_id = body.get('uuid')
                self.relative_path = path.relative_to(self.life.working).with_suffix('') / 'Ext/Flowchart.xml'
        order = [row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        children[:] = sorted(children, key=lambda node: order.index(node.tag.removeprefix(namespace)))
        root.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
        self.path = self.life.working / self.relative_path
        self.path.parent.mkdir(parents=True)
        flowchart = flowchart_xml(str(uuid.uuid4()))
        if predefined is not None:
            self.ref = 'Catalog.CycleB.' + predefined.graph.predefined_name
            addressing = ('<TaskDescription/><Explanation/><Group>false</Group><AddressingAttributes>'
                '<AddressingAttribute ref="Task.CRSFormOwnerTask.AddressingAttribute.RouteRole">'
                '<Value xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" xsi:type="xr:DesignTimeRef">'
                + self.ref + '</Value></AddressingAttribute></AddressingAttributes>').encode()
            flowchart = flowchart.replace(b'<Start ', b'<Activity ').replace(b'</Start>', b'</Activity>')
            handlers = ('InteractiveActivationProcessing', 'BeforeCreateTasks', 'OnCreateTask', 'OnExecute',
                        'CheckExecutionProcessing', 'BeforeExecute', 'BeforeExecuteInteractively')
            events = ''.join('<Event name="'+name+'"/>' for name in handlers).encode()
            flowchart = flowchart.replace(b'</Properties><Events><Event name="BeforeStart"/>',
                                         addressing + b'</Properties><Events>' + events)
        self.path.write_bytes(flowchart)

    def source(self):
        self.create_files()
        self.life.promote_locally(self.life.prepare())
        view = object_bootstrap.Context(self.life.request, self.life.oid, None, None,
            self.life.case.work / 'flowchart-source', self.life.model.fetch)
        view.resources(self.process_id, codec='Flowchart')
        self.path.write_bytes((view.frozen / self.relative_path).read_bytes())

    def styled_source(self,*,with_picture=False):
        style=style_fixture(self.life)
        color=style.style_item_source()
        self.create_files()
        raw=self.path.read_bytes().replace(b'>style:FormTextColor<',b'>style:TemplateColor<')
        if with_picture:
            picture=(b'<Picture><Abs xmlns="http://v8.1c.ru/8.3/xcf/readable">Picture.png</Abs>'
                     b'<LoadTransparent xmlns="http://v8.1c.ru/8.3/xcf/readable">false</LoadTransparent></Picture>')
            raw=raw.replace(b'<Picture/>',picture)
            companion=self.path.with_suffix('')/'Items'/'BeginRoute'/'Picture.png'
            companion.parent.mkdir(parents=True)
            companion.write_bytes(base64.b64decode(
                'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII='))
        self.path.write_bytes(raw)
        dto=self.life.prepare()
        docs,_,streams=packet_objects(dto)[self.process_id]
        self.assertIn(color,native_resource_references.flowchart(streams[self.process_id+'.7']))
        self.assertEqual(native.metadata_relations(docs[0][14])[color],0)
        self.life.promote_locally(dto)
        return style,color

    def assert_rebound_style(self,dto,old,new):
        oid=self.process_id
        key=oid+'.7'
        docs,body,streams=packet_objects(dto)[oid]
        self.assertEqual(body,self.life.model.image[oid])
        self.assertEqual(set(streams),{key})
        self.assertEqual(streams[key],self.life.model.image[key].replace(old.encode(),new.encode()))
        self.assertEqual(native_resource_references.flowchart(streams[key]),{new})
        expected=native.metadata_relations(self.life.case.objects[oid][0][14])
        self.assertEqual(expected.pop(old),0)
        expected[new]=0
        self.assertEqual(native.metadata_relations(docs[0][14]),expected)
        self.assertEqual(dto['new_ids'],[new])
        self.assertEqual(dto['removed_ids'],[old])

    def test_addressed_flowchart_adds_and_retires_its_custom_style_link(self):
        style,color=self.styled_source()
        view=style.resource.source_resource(self.process_id,{self.process_id+'.7'})
        name=self.relative_path.as_posix()
        raw=(view.frozen/name).read_bytes()
        (self.life.working/name).write_bytes(raw.replace(b'>style:TemplateColor<',b'>style:FormTextColor<'))
        dto=self.life.prepare()
        docs,body,streams=packet_objects(dto)[self.process_id]
        self.assertEqual(body,self.life.model.image[self.process_id])
        self.assertNotIn(color,native.metadata_relations(docs[0][14]))
        self.assertNotIn(color,native_resource_references.flowchart(streams[self.process_id+'.7']))

    def test_addressed_style_replacement_loads_the_frozen_flowchart(self):
        style,color=self.styled_source(with_picture=True)
        replacement=style.style_item_replacement(color)
        self.assertFalse((self.life.working/self.relative_path).exists())
        self.assert_rebound_style(self.life.prepare(),color,replacement)

    def test_partial_style_replacement_loads_and_promotes_the_frozen_flowchart(self):
        _,color=self.styled_source()
        case=partial_fixtures.PartialResourceFamilyTests()
        case.life=self.life
        root=native.val(self.life.case.objects[self.process_id][0][3])
        case.initialize(root)
        partial_workspace.materialize(dict(cache_directory=str(case.cache.directory),baseline_id=case.basis['baseline_id'],object_ids=[color]))
        name=case.coverage['objects'][color]['definition']['path']
        path=case.working/name
        replacement=str(uuid.uuid4())
        path.write_bytes(path.read_bytes().replace(color.encode(),replacement.encode(),1))
        self.assertFalse((case.working/self.relative_path).exists())
        dto,compiled=case.prepare(stored=True)
        self.assert_rebound_style(dto,color,replacement)
        case.advance(dto,compiled)
        self.assertIn(replacement,case.coverage['objects'])

    def test_complete_style_replacement_recompiles_the_flowchart(self):
        _,color=self.styled_source()
        case=partial_fixtures.PartialResourceFamilyTests()
        case.life=self.life
        case.initialize(self.process_id)
        state,source=case.cache.load_state()
        basis=repository_baseline.run(dict(mode='initialize',cache_directory=str(case.cache.directory),
            generation=state['generation'],executable=self.life.request['executable'],
            working_directory=str(self.life.case.work/'complete-flowchart-style')))
        working=Path(basis['working_directory'])
        definition=working/'StyleItems/TemplateColor.xml'
        replacement=str(uuid.uuid4())
        definition.write_bytes(definition.read_bytes().replace(color.encode(),replacement.encode(),1))
        request=dict(context=case.ctx,repository_id=state['repository_id'],repository='fixture',
            platform=state['platform'],repository_version=state['repository_version'],
            repository_version_after=state['repository_version'],directory=str(working),
            baseline_directory=basis['baseline_directory'],
            compiler=dict(backend='ibcmd',executable=self.life.request['executable'],base_cf=str(source)))
        plan,_=configuration_commit.prepare(request)
        request.update(target_fingerprint=plan['target_fingerprint'],baseline_fingerprint=plan['baseline_fingerprint'])
        with ibcmd_backend.Compiler(request) as compiler:
            dto=configuration_commit.compile_configuration(request,compiler,cache_source=(case.cache,state['generation']))
        self.assert_rebound_style(dto,color,replacement)

    def change_grid(self, path):
        before = path.read_bytes()
        after = before.replace(b'<GridHorizontalStep>20<', b'<GridHorizontalStep>30<')
        self.assertNotEqual(before, after)
        path.write_bytes(after)

    def assert_packet(self, result):
        key = self.process_id + '.7'
        self.assertEqual(result['changed_ids'], [self.process_id])
        _, body, streams = packet_objects(result)[self.process_id]
        self.assertEqual(body, self.life.model.image[self.process_id])
        self.assertNotEqual(streams[key], self.life.model.image[key])
        self.assertEqual(set(streams), {key})
        self.assertEqual(native_resource_references.flowchart_links(streams[key]), (set(), set()))

    def test_addressed_edit_of_existing_flowchart(self):
        self.source()
        self.change_grid(self.path)
        result = self.life.prepare()
        self.assert_packet(result)
        self.assertEqual(result['target_files'][self.relative_path.as_posix()], self.path.read_bytes())

    def test_partial_edit_of_existing_flowchart_and_promotion(self):
        self.source()
        case = partial_fixtures.PartialResourceFamilyTests()
        case.life = self.life
        case.initialize(self.process_id)
        self.change_grid(case.working / self.relative_path)
        result, compiled = case.prepare()
        self.assert_packet(result)
        case.advance(result, compiled)

    def test_partial_flowchart_embeds_its_declared_picture(self):
        self.source()
        case = partial_fixtures.PartialResourceFamilyTests()
        case.life = self.life
        case.initialize(self.process_id)
        path = case.working / self.relative_path
        before = path.read_bytes()
        picture = (b'<Picture><Abs xmlns="http://v8.1c.ru/8.3/xcf/readable">Picture.png</Abs>'
                   b'<LoadTransparent xmlns="http://v8.1c.ru/8.3/xcf/readable">false</LoadTransparent></Picture>')
        self.assertIn(b'<Picture/>', before)
        path.write_bytes(before.replace(b'<Picture/>', picture))
        companion = path.with_suffix('') / 'Items/BeginRoute/Picture.png'
        companion.parent.mkdir(parents=True)
        image = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=')
        companion.write_bytes(image)
        result, compiled = case.prepare()
        self.assertEqual(result['changed_ids'], [self.process_id])
        name = companion.relative_to(case.working).as_posix()
        self.assertIn(name, compiled['submitted_files'])
        case.advance(result, compiled)
        self.assertEqual(companion.read_bytes(), image)

    def predefined_source(self):
        predefined = predefined_fixtures.PredefinedRebindingTests()
        predefined.setUp()
        self.addCleanup(predefined.doCleanups)
        self.life = predefined.life
        predefined.graph.predefined_cycle()
        self.create_files(predefined)
        self.life.promote_locally(self.life.prepare())
        owner, consumer, old, new = predefined.replace_current_value()
        self.value_owner, self.value_consumer, self.predefined = owner, consumer, predefined
        view = object_bootstrap.Context(self.life.request, self.life.oid, None, None,
            self.life.case.work / 'flowchart-predefined-source', self.life.model.fetch)
        view.resources(owner, codec='Predefined')
        view.resources(self.process_id, codec='Flowchart')
        before = (view.frozen / self.relative_path).read_bytes()
        self.path.write_bytes(before)
        self.life.case.sources['snapshots'] = list(view.encoded.values())
        return old, new, before

    def test_unchanged_addressing_value_is_rebound(self):
        old, new, before = self.predefined_source()
        result = self.life.prepare()
        key = self.process_id + '.7'
        raw = packet_objects(result)[self.process_id][2][key]
        links, pairs = native_resource_references.flowchart_links(raw)
        self.assertIn(self.address_id, links)
        self.assertEqual({value for _,value in pairs}, {new})
        self.assertNotIn(old, {value for _,value in pairs})
        self.assertEqual(result['review']['retargeted_values']['streams'][key], [self.ref])
        self.assertEqual(result['target_files'][self.relative_path.as_posix()], before)
        self.native_preserved = {self.relative_path.as_posix(): before}

    def test_predefined_rename_preserves_flowchart_addressing_pair(self):
        from test_predefined_resources import PredefinedResourceTests

        old,new,original=self.predefined_source()
        path=self.life.working/'Catalogs/CycleB/Ext/Predefined.xml'
        raw=path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        item,=(node for node in tree if node.get('id')==new)
        item.set('id',old)
        item.find('{*}Name').text='RenamedFirst'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        name=self.relative_path.as_posix()
        key=self.process_id+'.7'
        pair,=native_resource_references.flowchart_links(self.life.model.image[key])[1]
        self.assertEqual(pair[1],old)

        result=self.life.prepare()
        self.assertEqual(set(packet_objects(result)),{self.value_owner})
        self.assertIn(b'Catalog.CycleB.RenamedFirst',result['target_files'][name])
        self.assertEqual(self.path.read_bytes(),original)

        complete=PredefinedResourceTests()
        complete.life=self.life
        image,working,request_for=complete.complete_source(self.value_owner)
        resource=working/path.relative_to(self.life.working)
        resource.write_bytes(path.read_bytes())
        request=request_for('flowchart-value-name')
        with ibcmd_backend.Compiler(request) as compiler:
            packet=packet_objects(configuration_commit.compile_configuration(request,compiler))
            self.assertEqual(set(packet),{self.value_owner})
            self.assertEqual(compiler.after[key],image[key])
            self.assertIn(name,compiler.projected_reference_files)

        self.predefined.partial_working(self.value_owner,self.value_consumer)
        case=self.predefined.case
        layout=case.working/name
        raw=layout.read_bytes()
        edited=raw.replace(b'<GridHorizontalStep>20<',b'<GridHorizontalStep>30<')
        self.assertNotEqual(edited,raw)
        layout.write_bytes(edited)
        result,compiled=case.prepare(stored=True,compiler='ibcmd-bootstrap-resources')
        packet=packet_objects(result)
        self.assertEqual(set(packet),{self.value_owner,self.process_id})
        self.assertEqual(native_resource_references.flowchart_links(packet[self.process_id][2][key])[1],{pair})
        self.assertIn(name,compiled['projected_reference_files'])
        self.assertEqual(layout.read_bytes(),edited)

    def test_task_form_binds_its_addressing_attribute_in_the_native_body(self):
        import copy
        from crs_tools.metadata.forms import native_form_reader
        from test_form_reference_types import platform_form

        predefined=predefined_fixtures.PredefinedRebindingTests()
        predefined.setUp()
        self.addCleanup(predefined.doCleanups)
        self.life=predefined.life
        predefined.graph.predefined_cycle()
        self.create_files(predefined)
        task=next((self.life.working/'Tasks').glob('*.xml'))
        metadata=ET.fromstring(task.read_bytes())[0]
        q=metadata_fixtures.Q
        task_name=metadata.findtext(q+'Properties/'+q+'Name')
        oid,form_owner=self.life.add_form('AddressingBound',owner=task)
        path=form_owner.with_suffix('')/'Ext/Form.xml'
        xml=platform_form(path.read_text(encoding='utf-8-sig'),'cfg:TaskObject.'+task_name,main=True)
        controls=('\t<ChildItems>\n\t\t<InputField name="RouteAssignee" id="101">\n'
                  '\t\t\t<DataPath>PlatformValue.RouteRole</DataPath>\n'
                  '\t\t\t<ContextMenu name="RouteAssigneeContextMenu" id="102"/>\n'
                  '\t\t\t<ExtendedTooltip name="RouteAssigneeExtendedTooltip" id="103"/>\n'
                  '\t\t</InputField>\n\t</ChildItems>\n')
        path.write_text(xml.replace('\t<Attributes>',controls+'\t<Attributes>',1),encoding='utf-8')

        dto=self.life.prepare()
        sent=packet_objects(dto)
        self.assertIn(oid,dto['new_ids'])
        self.assertIn(self.address_id.encode(),sent[oid][2][oid+'.0'])
        body=native.Parser(sent[metadata.get('uuid')][1].decode('utf-8-sig')).documents()[0]
        fields=native_form_reader.object_paths(body,'Task')
        self.assertEqual(native.val(fields['Object.RouteRole'][2][1]),self.address_id)

        duplicate=copy.deepcopy(body[6][2])
        duplicate[0][1][1][1][1][2]=native.atom(uuid.uuid4())
        body[5].append(duplicate)
        body[5][1]=native.atom(len(body[5])-2)
        with self.assertRaisesRegex(ValueError,'Duplicate or invalid register field identity'):
            native_form_reader.object_paths(body,'Task')

    def test_partial_unchanged_addressing_value_is_rebound(self):
        old, new, _ = self.predefined_source()
        self.predefined.partial_working(self.value_owner, self.value_consumer)
        case = self.predefined.case
        basis = Path(case.basis['baseline_directory'])
        name = self.relative_path.as_posix()
        for filename in (name, case.coverage['objects'][self.process_id]['definition']['path']):
            path = case.working / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((basis / filename).read_bytes())
        result, compiled = case.prepare(stored=True)
        key = self.process_id + '.7'
        self.assertEqual(result['review']['retargeted_values']['streams'][key], [self.ref])
        raw = packet_objects(result)[self.process_id][2][key]
        _, pairs = native_resource_references.flowchart_links(raw)
        self.assertEqual({value for _, value in pairs}, {new})
        self.assertNotIn(old, {value for _, value in pairs})
        self.native_preserved = {name: (case.working / name).read_bytes()}
        case.advance(result, compiled)

    def assert_inferred_flowchart(self, result, old, new):
        key = self.process_id + '.7'
        packet = packet_objects(result)
        self.assertCountEqual(result['changed_ids'], (self.value_owner, self.value_consumer, self.process_id))
        _, body, streams = packet[self.process_id]
        self.assertEqual(body, self.life.model.image[self.process_id])
        self.assertEqual(set(streams), {key})
        original = self.life.model.image[key]
        self.assertEqual(original.count(old.encode()), 1)
        self.assertEqual(streams[key], original.replace(old.encode(), new.encode()))
        links, values = native_resource_references.flowchart_links(streams[key])
        self.assertIn(self.address_id, links)
        self.assertEqual({value for _, value in values}, {new})
        self.assertEqual(result['review']['retargeted_values']['streams'][key], [self.ref])

    def test_addressed_infers_unsubmitted_flowchart(self):
        old, new, before = self.predefined_source()
        self.path.unlink()
        result = self.life.prepare()
        self.assert_inferred_flowchart(result, old, new)
        name = self.relative_path.as_posix()
        self.assertEqual(result['target_files'][name], before)
        self.assertFalse(self.path.exists())

    def test_partial_infers_unsubmitted_flowchart(self):
        old, new, _ = self.predefined_source()
        self.predefined.partial_working(self.value_owner, self.value_consumer, omit_consumer=True)
        case = self.predefined.case
        provider_file = 'Catalogs/CycleB/Ext/Predefined.xml'
        for name in set(partial_baseline.scan(case.working)) - {provider_file}:
            (case.working / name).unlink()
        result, compiled = case.prepare(stored=True, object_ids=[self.value_owner])
        self.assert_inferred_flowchart(result, old, new)
        key = self.process_id + '.7'
        name = self.relative_path.as_posix()
        self.assertEqual(compiled['predefined_flowchart_retargets'], {key: dict(owner_id=self.process_id, path=name)})
        self.assertCountEqual(compiled['changed_records'], (self.value_owner + '.1c', self.value_consumer, key))
        review = Path(compiled['review_file']).parent
        self.assertEqual((review / 'submitted' / name).read_bytes(),
                         (Path(case.basis['baseline_directory']) / name).read_bytes())
        self.assertFalse((case.working / name).exists())

    def test_omitted_flowchart_with_deleted_addressing_value_blocks_packet(self):
        _, new, _ = self.predefined_source()
        self.predefined.graph.default_value('Catalog.CycleB.EmptyRef')
        resource = self.life.working / 'Catalogs/CycleB/Ext/Predefined.xml'
        raw = resource.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(raw)
        tree.remove(next(item for item in tree if item.get('id') == new))
        resource.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
        self.path.unlink()
        with mock.patch.object(packet_builder, 'assemble', side_effect=AssertionError('Retired value reached packet')):
            with self.assertRaisesRegex(ValueError, 'references retired predefined values: .*Flowchart.xml'):
                self.life.prepare()

    def test_inferred_flowchart_rebinds_addressing_and_style_together(self):
        predefined = predefined_fixtures.PredefinedRebindingTests()
        predefined.setUp()
        self.addCleanup(predefined.doCleanups)
        self.life = predefined.life
        predefined.graph.predefined_cycle()
        self.create_files(predefined)
        self.life.promote_locally(self.life.prepare())
        style = style_fixture(self.life)
        color = style.style_item_source()
        key = self.process_id + '.7'
        view = style.resource.source_resource(self.process_id, {key})
        path = self.life.working / self.relative_path
        path.write_bytes((view.frozen / self.relative_path).read_bytes().replace(
            b'>style:FormTextColor<', b'>style:TemplateColor<'))
        self.life.promote_locally(self.life.prepare())

        provider, consumer = (predefined.graph.created[name] for name in ('CycleB', 'CycleA'))
        old, new = predefined.graph.predefined_id, str(uuid.uuid4())
        view = style.resource.source_resource(provider, {provider + '.1c'})
        primary = 'Catalogs/CycleB/Ext/Predefined.xml'
        original = (view.frozen / primary).read_bytes()
        replacement = style.style_item_replacement(color)
        resource = self.life.working / primary
        resource.parent.mkdir(parents=True, exist_ok=True)
        resource.write_bytes(original.replace(old.encode(), new.encode()))

        addressed = self.life.prepare()
        predefined.partial_working(provider, consumer, omit_consumer=True)
        case = predefined.case
        root = case.state['root_id']
        page = 'Ext/HomePageWorkArea.xml'
        declaration = case.working / 'Configuration.xml'
        declaration.unlink(missing_ok=True)
        stream, = (name for name, row in case.coverage['entries'].items()
                   if row['owner_id'] == root and page in row['outputs'])
        self.assertFalse((case.working / page).exists())
        stored, compiled = case.prepare(stored=True)
        review = Path(compiled['review_file']).parent
        self.assertEqual((review / 'submitted/Configuration.xml').read_bytes(),
                         (Path(case.basis['baseline_directory']) / 'Configuration.xml').read_bytes())
        self.assertFalse(declaration.exists())
        self.assertEqual((review / 'submitted' / page).read_bytes(),
                         (Path(case.basis['baseline_directory']) / page).read_bytes())
        self.assertFalse((case.working / page).exists())
        self.assertNotIn(stream, compiled['changed_records'])
        self.assertNotIn(stream, packet_objects(stored)[root][2])
        read = cf_records.read_records
        before = repository_cache.versions(read(case.cache.load_state()[1], {'versions'})['versions'])
        after = repository_cache.versions(read(compiled['compiled_cf'], {'versions'})['versions'])
        self.assertEqual(before[stream], after[stream])
        expected = self.life.model.image[key].replace(old.encode(), new.encode()).replace(color.encode(), replacement.encode())
        for result in (addressed, stored):
            self.assertEqual(packet_objects(result)[self.process_id][2][key], expected)
            self.assertEqual(result['review']['retargeted_values']['streams'][key], [self.ref])


if __name__ == '__main__':
    unittest.main()
