"""Verify Task with a native Template registration at ordinary CRS entry points."""

import os
import unittest
from uuid import UUID
from xml.etree import ElementTree as ET

from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.metadata import metadata_structure
from crs_tools.formats import native_metadata as native
from crs_tools.exports import object_view_context
from crs_tools.cache import repository_cache
from crs_tools.changes import serialization_context
from crs_tools.exports import task_template_export
import test_other_standard as task_fixtures
import test_owned_templates as fixtures
from crs_tools.formats import xml_namespaces
from test_partial_structure_preparation import packet_objects, source_docs
from test_settings_storage import set_property


Q = '{'+xml_namespaces.MD+'}'


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class TaskTemplateExportTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.OwnedTemplateTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.life = self.case.life
        root_path = self.life.root_source()
        task_fixtures.OtherStandardTests.setUpClass()
        sample = next(row['xml'] for row in task_fixtures.OtherStandardTests.cases
                      if (row['kind'], row['phase']) == ('Task', 'default'))
        task, scopes = xml_namespaces.parse(sample)
        task[0].find(Q+'ChildObjects').clear()
        self.name = task[0].findtext(Q+'Properties/'+Q+'Name')
        self.oid = task[0].get('uuid')
        self.path = 'Tasks/'+self.name+'.xml'
        path = self.life.working / self.path
        path.parent.mkdir()
        path.write_text(xml_namespaces.render(task, sample, scopes), encoding='utf-8')
        original = root_path.read_text(encoding='utf-8-sig')
        root, scopes = xml_namespaces.parse(original)
        children = root[0].find(Q+'ChildObjects')
        ET.SubElement(children, Q+'Task').text = self.name
        order = [row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        children[:] = sorted(children, key=lambda node: order.index(node.tag.removeprefix(Q)))
        root_path.write_text(xml_namespaces.render(root, original, scopes), encoding='utf-8')
        self.life.promote_locally(self.life.prepare())

    def add_template(self):
        self.case.resource.source_resource(self.oid, set())
        owner = self.life.working / self.path
        tid, primary = self.case.write_template(owner, 'Task', 'TextDocument', b'Task template original',
                                               name='TaskTemplate')
        result = self.life.prepare()
        self.assertEqual(result['changed_ids'], [self.oid])
        self.assertEqual(result['new_ids'], [tid])
        sent = packet_objects(result)
        self.assert_template_registration(sent[self.oid][1], [tid])
        self.assertIn(tid+'.0', sent[tid][2])
        self.life.promote_locally(result)
        return tid, primary.relative_to(owner.parent.parent)

    def assert_template_registration(self, raw, expected):
        plan = object_view_context.plan(raw, self.oid, 'Task', self.life.request['platform'])
        registered, = [group['ids'] for group in plan['collections'] if group['tag']=='Template']
        self.assertEqual(registered, expected)

    def test_owner_comment_and_template_content_use_separate_native_records(self):
        template, primary = self.add_template()
        view = self.case.resource.source_resource(self.oid, set())
        self.assertNotIn(template+'.0', view.image)
        original = ET.parse(view.frozen / self.path).getroot()
        self.assertEqual(original[0].findtext(Q+'ChildObjects/'+Q+'Template'), 'TaskTemplate')
        set_property(self.life.working / self.path, 'Comment', 'Prepared task owner comment')

        packet = self.life.prepare()

        docs, body, streams = packet_objects(packet)[self.oid]
        self.assertEqual(packet['changed_ids'], [self.oid])
        self.assert_template_registration(body, [template])
        self.assertFalse(streams)
        origin = self.life.case.objects[self.oid][0]
        saved = source_docs(docs)[0]
        self.assertEqual(native.render(saved[13:15]), native.render(origin[13:15]))
        self.assertEqual(serialization_context.external_versions(saved[11]),
                         serialization_context.external_versions(origin[11]))
        self.life.promote_locally(packet)

        self.case.resource.source_resource(template, {template+'.0'})
        (self.life.working / primary).write_bytes(b'Task template edited')
        packet = self.life.prepare()
        self.assertEqual(packet['changed_ids'], [template])
        _, _, streams = packet_objects(packet)[template]
        self.assertEqual(set(streams), {template+'.0'})

    def test_removing_the_template_updates_the_native_owner_collection(self):
        template, _ = self.add_template()
        self.case.resource.source_resource(self.oid, set())
        owner = self.life.working / self.path
        original = owner.read_text(encoding='utf-8-sig')
        root, scopes = xml_namespaces.parse(original)
        children = root[0].find(Q+'ChildObjects')
        children.remove(children.find(Q+'Template'))
        owner.write_text(xml_namespaces.render(root, original, scopes), encoding='utf-8')

        packet = self.life.prepare()

        self.assertEqual(packet['changed_ids'], [self.oid])
        self.assertEqual(packet['removed_ids'], [template])
        self.assert_template_registration(packet_objects(packet)[self.oid][1], [])

    def test_indexed_export_preserves_template_order_and_source_versions(self):
        self.case.resource.source_resource(self.oid, set())
        owner = self.life.working / self.path
        names = ('SecondTemplate', 'FirstTemplate')
        keys = [self.case.write_template(owner, 'Task', 'TextDocument', name.encode(), name=name)[0]
                for name in names]
        packet = self.life.prepare()
        self.life.promote_locally(packet)
        image = dict(self.life.model.image)
        self.assert_template_registration(image[self.oid], keys)
        _, rows, _ = repository_cache.inventory(self.life.case.fixture['context'])
        image['versions'] = repository_cache.service_versions(image, rows)
        source = self.life.case.work/'tasks-with-templates.cf'
        output = self.life.case.work/'task-template-export'
        cf_records.write_cf(source, image)

        options = dict(compiler=dict(backend='ibcmd', executable=self.life.request['executable']))
        with ibcmd_backend.Compiler(options, base_free=True) as compiler:
            report = compiler.export_configuration(source, output, self.life.request['platform'], indexed=True)

        rows = {row['logical_key']: row for row in report['export']['storage']['entries']}
        self.assertEqual(rows[self.oid]['disposition'], 'supported')
        self.assertEqual(rows[self.oid]['outputs'], [self.path])
        declaration = ET.parse(output/self.path).getroot()[0]
        self.assertEqual(declaration.get('uuid'), self.oid)
        self.assertEqual([node.text for node in declaration.findall(Q+'ChildObjects/'+Q+'Template')], list(names))
        originals = repository_cache.versions(image['versions'])
        index = ET.parse(output/'ConfigDumpInfo.xml').getroot()
        versions = {node.get('id'): node.get('configVersion') for node in index.iter()}
        for key in [self.oid, *keys]:
            self.assertEqual(versions[key], UUID(originals[key]).bytes_le.hex()+'00000000')
        self.assertEqual(cf_records.read_records(source, {self.oid})[self.oid], image[self.oid])

        with cf_records.open_cf_records(source) as read:
            _, proof = task_template_export.project(image[self.oid], self.oid)
            with self.assertRaisesRegex(ValueError, 'outside its native owner'):
                mixed = {**rows, keys[0]: {**rows[keys[0]], 'outputs': rows[keys[1]]['outputs']}}
                task_template_export.indexed_bindings(proof, read, output, mixed)
