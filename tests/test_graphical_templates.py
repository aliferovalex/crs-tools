"""Graphical template packets preserve whole assets and their native links."""
import os
import unittest
import uuid
from unittest import mock
from xml.etree import ElementTree as ET

import test_business_process_flowchart as flowchart
import test_owned_templates as owned_templates
import test_partial_resources as partial_fixtures
import test_predefined_rebinding as predefined_fixtures
import compiled_graph
import metadata_structure
import native_resource_references
import object_bootstrap
import packet_builder
import xml_namespaces
from test_partial_structure_preparation import packet_objects


def subprocess_xml():
    xml = flowchart.flowchart_xml(str(uuid.uuid4()))
    xml = xml.replace(b'<Start ', b'<SubBusinessProcess ').replace(b'</Start>', b'</SubBusinessProcess>')
    properties = b'<Subprocess>BusinessProcess.CRSFormOwnerBusinessProcess</Subprocess><TaskDescription/>'
    handlers = (b'BeforeCreateTasks', b'OnCreateTask', b'OnCreateSubBusinessProcesses',
                b'OnExecute', b'BeforeExecute', b'BeforeCreateSubBusinessProcesses')
    events = b''.join(b'<Event name="' + name + b'"/>' for name in handlers)
    return xml.replace(b'</Properties><Events><Event name="BeforeStart"/>',
                       properties + b'</Properties><Events>' + events)


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class GraphicalTemplateTests(unittest.TestCase):
    def setUp(self):
        self.route = flowchart.BusinessProcessFlowchartTests()
        self.route.setUp()
        self.addCleanup(self.route.doCleanups)
        self.life = self.route.life

    def add_common_template(self, payload):
        self.template_id = str(uuid.uuid4())
        root = self.life.working / 'Configuration.xml'
        raw = root.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(raw)
        namespace = self.life.model.inline.q
        children = tree[0].find(namespace + 'ChildObjects')
        ET.SubElement(children, namespace + 'CommonTemplate').text = 'RouteScheme'
        order = [row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        children[:] = sorted(children, key=lambda row: order.index(row.tag.removeprefix(namespace)))
        root.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
        self.definition = 'CommonTemplates/RouteScheme.xml'
        self.path = self.life.working / self.definition
        self.path.parent.mkdir()
        self.path.write_text(
            '<MetaDataObject xmlns="' + namespace[1:-1] + '" version="2.21"><CommonTemplate uuid="' + self.template_id +
            '"><Properties><Name>RouteScheme</Name><Synonym/><Comment/><TemplateType>GraphicalSchema</TemplateType>'
            '</Properties></CommonTemplate></MetaDataObject>', encoding='utf-8')
        self.primary = self.path.with_suffix('') / 'Ext/Template.xml'
        self.primary.parent.mkdir(parents=True)
        self.primary.write_bytes(payload)

    def test_retained_graphical_template_prevents_removing_its_subprocess(self):
        self.route.create_files()
        self.add_common_template(subprocess_xml())
        created = self.life.prepare()
        body = packet_objects(created)[self.template_id][2][self.template_id + '.0']
        self.assertEqual(native_resource_references.graphical_template_links(body), ({self.route.process_id}, set()))
        relation = next(row['relations'] for row in created['verification'] if row['id'] == self.template_id)
        self.assertIn(self.route.process_id, relation)
        with mock.patch.object(packet_builder, 'assemble', wraps=packet_builder.assemble) as assembled:
            self.life.promote_locally(created)
            root = self.life.root_source()
            raw = root.read_text(encoding='utf-8-sig')
            tree, scopes = xml_namespaces.parse(raw)
            namespace = self.life.model.inline.q
            children = tree[0].find(namespace + 'ChildObjects')
            entry = next(node for node in children if node.tag == namespace + 'BusinessProcess'
                         and node.text == 'CRSFormOwnerBusinessProcess')
            children.remove(entry)
            root.write_text(xml_namespaces.render(tree, raw, scopes), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'references deleted metadata'):
                self.life.prepare()
            assembled.assert_not_called()

    def test_partial_graphical_template_removes_the_subprocess_relation(self):
        self.route.create_files()
        self.add_common_template(subprocess_xml())
        self.life.promote_locally(self.life.prepare())
        self.case = partial_fixtures.PartialResourceFamilyTests()
        self.case.life = self.life
        self.case.initialize(self.template_id)
        primary = self.case.working / self.primary.relative_to(self.life.working)
        before = primary.read_bytes()
        after = before.replace(
            b'<Subprocess>BusinessProcess.CRSFormOwnerBusinessProcess</Subprocess>', b'<Subprocess/>')
        self.assertNotEqual(before, after)
        primary.write_bytes(after)
        result, compiled = self.case.prepare()
        self.assertEqual(result['changed_ids'], [self.template_id])
        relation = result['verification'][0]['relations']
        self.assertNotIn(self.route.process_id, relation)
        _, body, streams = packet_objects(result)[self.template_id]
        self.assertEqual(body, self.life.model.image[self.template_id])
        self.assertEqual(native_resource_references.graphical_template_links(streams[self.template_id+'.0']), (set(), set()))
        self.case.advance(result, compiled)

    def test_same_named_subprocess_rebinds_unchanged_template(self):
        self.route.create_files()
        self.add_common_template(subprocess_xml())
        self.life.promote_locally(self.life.prepare())
        old = self.route.process_id
        view = object_bootstrap.Context(self.life.request,self.life.oid,None,None,
            self.life.case.work/'graphical-replacement-source',self.life.model.fetch)
        view.resources(old, codec='Flowchart')
        view.resources(self.template_id, codec='Template')
        definition = view.data['objects'][old]['definition']
        process_path = self.life.working / definition['path']
        source = (view.frozen / definition['path']).read_text(encoding='utf-8-sig')
        node, _ = xml_namespaces.parse(source)
        generated = compiled_graph.generated(dict(id=old,node=node[0]))
        new = str(uuid.uuid4())
        for identifier in sorted({old} | generated):
            source = source.replace(identifier, new if identifier==old else str(uuid.uuid4()))
        process_path.write_text(source,encoding='utf-8')
        source_chart = (view.frozen / self.route.relative_path).read_bytes()
        graph = ET.fromstring(source_chart)
        for point in graph.iter():
            identifier = point.get('uuid')
            if identifier:
                source_chart = source_chart.replace(identifier.encode(),str(uuid.uuid4()).encode())
        self.route.path.write_bytes(source_chart)
        name = self.primary.relative_to(self.life.working).as_posix()
        baseline = (view.frozen / name).read_bytes()
        self.primary.write_bytes(baseline)
        self.life.case.sources['snapshots'] = list(view.encoded.values())
        result = self.life.prepare()
        self.assertEqual(result['new_ids'], [new])
        self.assertEqual(result['removed_ids'], [old])
        key = self.template_id + '.0'
        self.assertEqual(result['review']['retargeted_streams'][key], [old])
        shape = packet_objects(result)[self.template_id][2][key]
        self.assertEqual(native_resource_references.graphical_template_links(shape), ({new}, set()))
        self.assertEqual(result['target_files'][name], baseline)
        self.native_preserved = {name: baseline}

    def test_owned_graphical_template_changes_one_native_stream(self):
        fixture = owned_templates.OwnedTemplateTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        parent, oid, primary = fixture.create('Catalog', 'GraphicalSchema', flowchart.flowchart_xml(str(uuid.uuid4())))
        self.life = fixture.life
        original = primary.read_bytes()
        primary.write_bytes(original.replace(b'<GridHorizontalStep>20<', b'<GridHorizontalStep>30<'))
        result = self.life.prepare()
        self.assertEqual(result['changed_ids'], [oid])
        _, body, streams = packet_objects(result)[oid]
        self.assertEqual(body, self.life.model.image[oid])
        self.assertEqual(set(streams), {oid + '.0'})
        self.assertEqual(result['verification'][0]['relations'], {parent: 1})

    def test_graphical_template_rejects_addressing_the_platform_will_drop(self):
        predefined = predefined_fixtures.PredefinedRebindingTests()
        predefined.setUp()
        self.addCleanup(predefined.doCleanups)
        self.life = self.route.life = predefined.life
        predefined.graph.predefined_cycle()
        self.route.create_files(predefined)
        activity = self.route.path.read_bytes()
        self.route.path.write_bytes(flowchart.flowchart_xml(str(uuid.uuid4())))
        self.add_common_template(activity)
        with mock.patch.object(packet_builder, 'assemble', side_effect=AssertionError('Lossy template reached packet')):
            with self.assertRaisesRegex(ValueError, 'Graphical template addressing is lost on platform export'):
                self.life.prepare()
