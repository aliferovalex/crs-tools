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
import metadata_structure
import native_metadata as native
import native_resource_references
import object_bootstrap
import object_resources
import packet_builder
import xml_namespaces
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

    def test_task_form_binds_its_addressing_attribute_in_the_native_body(self):
        import copy
        import native_form_reader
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

    def test_omitted_flowchart_with_retired_addressing_value_blocks_packet(self):
        self.predefined_source()
        self.path.unlink()
        with mock.patch.object(packet_builder, 'assemble', side_effect=AssertionError('Retired value reached packet')):
            with self.assertRaisesRegex(ValueError, 'references retired predefined values: ' + self.process_id):
                self.life.prepare()


if __name__ == '__main__':
    unittest.main()
