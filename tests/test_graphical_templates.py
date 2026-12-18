"""Graphical template packets preserve whole assets and their native links."""
import base64
import os
import shutil
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree as ET

import test_business_process_flowchart as flowchart
import test_object_resources as resource_fixtures
import test_owned_templates as owned_templates
import test_partial_resources as partial_fixtures
import test_predefined_rebinding as predefined_fixtures
from crs_tools.metadata import compiled_graph
from crs_tools.build import configuration_commit
from crs_tools.changes import graphical_template_compile
from crs_tools.exports import graphical_template_export as graphical
from crs_tools.formats.native_metadata import splice
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.metadata import metadata_structure
from crs_tools.formats.native_metadata import Parser,metadata_relations,val
from crs_tools.metadata import native_resource_references
from crs_tools.changes import object_bootstrap
from crs_tools.changes import packet_builder
from crs_tools.workspace import partial_workspace
from crs_tools.workspace import repository_baseline
from crs_tools.cache import repository_cache
from crs_tools.changes import serialization_context
from crs_tools.formats import xml_namespaces
from crs_tools.changes.xml_compare import file_equal
from test_partial_structure_preparation import packet_objects, source_docs


def subprocess_xml():
    xml = flowchart.flowchart_xml(str(uuid.uuid4()))
    xml = xml.replace(b'<Start ', b'<SubBusinessProcess ').replace(b'</Start>', b'</SubBusinessProcess>')
    properties = b'<Subprocess>BusinessProcess.CRSFormOwnerBusinessProcess</Subprocess><TaskDescription/>'
    handlers = (b'BeforeCreateTasks', b'OnCreateTask', b'OnCreateSubBusinessProcesses',
                b'OnExecute', b'BeforeExecute', b'BeforeCreateSubBusinessProcesses')
    events = b''.join(b'<Event name="' + name + b'"/>' for name in handlers)
    return xml.replace(b'</Properties><Events><Event name="BeforeStart"/>',
                       properties + b'</Properties><Events>' + events)


def decoration_xml():
    raw = flowchart.flowchart_xml(str(uuid.uuid4()))
    raw = raw.replace(raw[raw.index(b'<Start '):raw.index(b'<Properties>')], b'<Decoration id="1">')
    return raw.replace(b'<Border width="1" gap="false"><v8ui:style xsi:type="sch:ConnectorLineType">Solid</v8ui:style></Border>',
                       b'').replace(b'</Properties><Events><Event name="BeforeStart"/></Events></Start>',
                       b'<Shape>None</Shape><FlipMode>0</FlipMode><Angle>0</Angle></Properties></Decoration>')


def replaced_process_files(life,oid,files,new):
    """Allocate distinct process, generated type and route point identities."""
    namespace=life.model.inline.q
    declaration,=(name for name in files if name.endswith('.xml') and '/Ext/' not in name)
    graph,=(name for name in files if name.endswith('/Ext/Flowchart.xml'))
    root=ET.fromstring(files[declaration])
    assert root[0].tag==namespace+'BusinessProcess'
    replacements={oid:new}
    replacements.update((key,str(uuid.uuid4())) for key in compiled_graph.generated(dict(id=oid,node=root[0])))
    replacements.update((node.get('uuid'),str(uuid.uuid4())) for node in ET.fromstring(files[graph]).iter() if node.get('uuid'))
    result=dict(files)
    for name in (declaration,graph):
        raw=files[name]
        for before,after in replacements.items():raw=raw.replace(before.encode(),after.encode())
        result[name]=raw
    return result


class GraphicalProjectionTests(unittest.TestCase):
    def test_refuses_a_mismatched_declaration_and_projected_value(self):
        source = decoration_xml()
        prop = graphical.Property('1', 'BeginRoute', 'Decoration', 'Shape', 'None', 'File')
        restored = ET.fromstring(graphical.restore(source, [prop]))
        self.assertEqual(restored.findtext('.//{*}Shape'), 'File')
        for before, after in ((b'BeginRoute', b'Different'), (b'id="1"', b'id="2"'),
                              (b'<Shape>None<', b'<Shape>Block<')):
            with self.subTest(after=after), self.assertRaisesRegex(ValueError, 'differs'):
                graphical.restore(source.replace(before, after), [prop])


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

    def normalized_decoration(self):
        options = dict(compiler=dict(backend='ibcmd', executable=os.environ['CRS_IBCMD_TEST_EXE']))
        with ibcmd_backend.Compiler(options, base_free=True) as compiler:
            fixture = Path(__file__).with_name('fixtures')/'ibcmd_document/baseline'
            directory = compiler.work/'source'
            shutil.copytree(fixture, directory)
            with mock.patch.object(self.life, 'working', directory):
                self.add_common_template(decoration_xml())
            baseline, before = compiler.work/'before.cf', compiler.work/'before'
            compiler.execute('cf', 'bootstrap', directory, baseline, '--platform', '8.5.1.1529', '--base-free')
            compiler.export_configuration(baseline, before, '8.5.1.1529')
            return (before/'CommonTemplates/RouteScheme/Ext/Template.xml').read_bytes()

    def styled_template_source(self):
        style=flowchart.style_fixture(self.life)
        color=style.style_item_source()
        self.life.root_source()
        self.add_common_template(self.normalized_decoration().replace(b'>style:FormTextColor<',b'>style:TemplateColor<'))
        dto=self.life.prepare()
        oid=self.template_id
        key=oid+'.0'
        docs,_,streams=packet_objects(dto)[oid]
        self.assertEqual(native_resource_references.graphical_template_links(streams[key])[0],{color})
        self.assertEqual(metadata_relations(docs[0][14])[color],0)
        self.life.promote_locally(dto)
        return style,color,self.primary.relative_to(self.life.working)

    def assert_rebound_style(self,dto,color,replacement):
        oid=self.template_id
        key=oid+'.0'
        docs,body,streams=packet_objects(dto)[oid]
        self.assertEqual(body,self.life.model.image[oid])
        self.assertEqual(streams[key],self.life.model.image[key].replace(color.encode(),replacement.encode()))
        self.assertEqual(native_resource_references.graphical_template_links(streams[key])[0],{replacement})
        self.assertEqual(metadata_relations(docs[0][14])[replacement],0)
        self.assertNotIn(color,metadata_relations(docs[0][14]))

    def test_addressed_style_replacement_loads_a_frozen_graphical_template(self):
        style,color,relative=self.styled_template_source()
        replacement=style.style_item_replacement(color)
        self.assertFalse((self.life.working/relative).exists())
        self.assert_rebound_style(self.life.prepare(),color,replacement)

    def test_partial_style_replacement_loads_a_frozen_graphical_template(self):
        _,color,relative=self.styled_template_source()
        case=partial_fixtures.PartialResourceFamilyTests()
        case.life=self.life
        root=val(self.life.case.objects[self.template_id][0][3])
        case.initialize(root)
        partial_workspace.materialize(dict(cache_directory=str(case.cache.directory),baseline_id=case.basis['baseline_id'],object_ids=[color]))
        definition=case.working/case.coverage['objects'][color]['definition']['path']
        replacement=str(uuid.uuid4())
        definition.write_bytes(definition.read_bytes().replace(color.encode(),replacement.encode(),1))
        self.assertFalse((case.working/relative).exists())
        dto,compiled=case.prepare(stored=True)
        self.assert_rebound_style(dto,color,replacement)
        case.advance(dto,compiled)

    def test_addressed_subprocess_addition_uses_existing_process_as_context(self):
        self.route.create_files()
        blank=subprocess_xml().replace(b'<Subprocess>BusinessProcess.CRSFormOwnerBusinessProcess</Subprocess>',b'<Subprocess/>')
        self.add_common_template(blank)
        self.add_subprocess_caller(chart=blank)
        self.life.promote_locally(self.life.prepare())
        resource=resource_fixtures.ObjectResourceTests()
        resource.life=self.life
        for oid,key in ((self.template_id,self.template_id+'.0'),(self.caller_id,self.caller_id+'.7')):
            with self.subTest(key=key):
                view=resource.source_resource(oid,{key})
                name,=view.data['entries'][key]['outputs']
                path=self.life.working/name
                raw=path.read_bytes()
                path.write_bytes(raw.replace(b'<Subprocess/>',b'<Subprocess>BusinessProcess.CRSFormOwnerBusinessProcess</Subprocess>'))
                dto=self.life.prepare()
                self.assertEqual(dto['changed_ids'],[oid])
                docs,body,streams=packet_objects(dto)[oid]
                self.assertEqual(body,self.life.model.image[oid])
                self.assertEqual(native_resource_references.graphical_template_links(streams[key])[0],{self.route.process_id})
                self.assertEqual(metadata_relations(docs[0][14])[self.route.process_id],0)
                self.life.promote_locally(dto)
                resource.source_resource(oid,{key})
                (self.life.working/name).write_bytes(raw)
                docs,_,streams=packet_objects(self.life.prepare())[oid]
                self.assertNotIn(self.route.process_id,native_resource_references.graphical_template_links(streams[key])[0])
                self.assertNotIn(self.route.process_id,metadata_relations(docs[0][14]))

    def add_subprocess_caller(self,*,chart=None):
        namespace=self.life.model.inline.q
        primary=self.route.relative_path.as_posix()
        declaration=self.route.relative_path.parents[1].with_suffix('.xml').as_posix()
        files={name:(self.life.working/name).read_bytes() for name in (declaration,primary)}
        self.caller_id=str(uuid.uuid4())
        generated=replaced_process_files(self.life,self.route.process_id,files,self.caller_id)
        name='SubprocessCaller'
        target=self.life.working/'BusinessProcesses'/(name+'.xml')
        target.write_bytes(generated[declaration].replace(Path(declaration).stem.encode(),name.encode()))
        self.caller_chart=target.with_suffix('')/'Ext'/'Flowchart.xml'
        self.caller_chart.parent.mkdir(parents=True)
        self.caller_chart.write_bytes(chart if chart is not None else subprocess_xml())
        root=self.life.working/'Configuration.xml'
        original=root.read_text(encoding='utf-8-sig')
        xml,scopes=xml_namespaces.parse(original)
        children=xml[0].find(namespace+'ChildObjects')
        ET.SubElement(children,namespace+'BusinessProcess').text=name
        order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        children[:]=sorted(children,key=lambda item:order.index(item.tag.removeprefix(namespace)))
        root.write_text(xml_namespaces.render(xml,original,scopes),encoding='utf-8')

    def subprocess_dependents(self):
        self.route.create_files()
        self.add_subprocess_caller()
        self.add_common_template(subprocess_xml())
        self.life.promote_locally(self.life.prepare())
        return {self.caller_id:('.7',self.caller_chart.relative_to(self.life.working)),
                self.template_id:('.0',self.primary.relative_to(self.life.working))}

    def assert_rebound_subprocess(self,dto,old,new,consumers):
        self.assertEqual(dto['new_ids'],[new])
        self.assertEqual(dto['removed_ids'],[old])
        sent=packet_objects(dto)
        for oid,(suffix,_) in consumers.items():
            docs,body,streams=sent[oid]
            key=oid+suffix
            self.assertEqual(body,self.life.model.image[oid])
            self.assertEqual(streams[key],self.life.model.image[key].replace(old.encode(),new.encode()))
            links=metadata_relations(docs[0][14])
            original=metadata_relations(self.life.case.objects[oid][0][14])
            self.assertEqual(original.pop(old),0)
            self.assertEqual(links,original|{new:0})

    def test_addressed_replacement_loads_the_frozen_subprocess_consumers(self):
        consumers=self.subprocess_dependents()
        old=self.route.process_id
        new=str(uuid.uuid4())
        resource=resource_fixtures.ObjectResourceTests()
        resource.life=self.life
        source=resource.source_resource(old,{old+'.7'})
        files={name:(source.frozen/name).read_bytes() for name,row in source.data['files'].items() if row['owner_ids']==[old]}
        files=replaced_process_files(self.life,old,files,new)
        self.life.root_source()
        for name,raw in files.items():
            path=self.life.working/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(raw)
        self.assertFalse(any((self.life.working/path).exists() for _,path in consumers.values()))
        self.assert_rebound_subprocess(self.life.prepare(),old,new,consumers)

    def test_partial_replacement_loads_and_promotes_the_frozen_subprocess_consumers(self):
        consumers=self.subprocess_dependents()
        old=self.route.process_id
        new=str(uuid.uuid4())
        case=partial_fixtures.PartialResourceFamilyTests()
        case.life=self.life
        case.initialize(val(self.life.case.objects[old][0][3]))
        partial_workspace.materialize(dict(cache_directory=str(case.cache.directory),baseline_id=case.basis['baseline_id'],object_ids=[old]))
        files={name:(case.working/name).read_bytes() for name,row in case.coverage['files'].items() if row['owner_ids']==[old]}
        for name,raw in replaced_process_files(self.life,old,files,new).items():(case.working/name).write_bytes(raw)
        self.assertFalse(any((case.working/path).exists() for _,path in consumers.values()))
        dto,compiled=case.prepare(stored=True)
        self.assert_rebound_subprocess(dto,old,new,consumers)
        case.advance(dto,compiled)

    def test_complete_replacement_recompiles_the_subprocess_consumers(self):
        consumers=self.subprocess_dependents()
        old=self.route.process_id
        new=str(uuid.uuid4())
        case=partial_fixtures.PartialResourceFamilyTests()
        case.life=self.life
        case.initialize(old)
        state,source=case.cache.load_state()
        basis=repository_baseline.run(dict(mode='initialize',cache_directory=str(case.cache.directory),
            generation=state['generation'],executable=self.life.request['executable'],
            working_directory=str(self.life.case.work/'complete-subprocess-replacement')))
        working=Path(basis['working_directory'])
        files={name:(working/name).read_bytes() for name,row in case.coverage['files'].items() if row['owner_ids']==[old]}
        for name,raw in replaced_process_files(self.life,old,files,new).items():(working/name).write_bytes(raw)
        request=dict(context=case.ctx,repository_id=state['repository_id'],repository='fixture',
            platform=state['platform'],repository_version=state['repository_version'],
            repository_version_after=state['repository_version'],directory=str(working),
            baseline_directory=basis['baseline_directory'],
            compiler=dict(backend='ibcmd',executable=self.life.request['executable'],base_cf=str(source)))
        plan,_=configuration_commit.prepare(request)
        request.update(target_fingerprint=plan['target_fingerprint'],baseline_fingerprint=plan['baseline_fingerprint'])
        with ibcmd_backend.Compiler(request) as compiler:
            dto=configuration_commit.compile_configuration(request,compiler,cache_source=(case.cache,state['generation']))
        self.assert_rebound_subprocess(dto,old,new,consumers)

    def complete_subprocess_rename(self, *, change_grid=False, reassign=False, promote=False):
        from test_repository_cache import context

        consumers = self.subprocess_dependents()
        oid = self.route.process_id
        old = val(self.life.case.objects[oid][0][9])
        new = 'RenamedSubprocessProbe'
        case = partial_fixtures.PartialResourceFamilyTests()
        case.life = self.life
        case.initialize(oid)
        state, source = case.cache.load_state()
        basis = repository_baseline.run(dict(mode='initialize', cache_directory=str(case.cache.directory),
            generation=state['generation'], executable=self.life.request['executable'],
            working_directory=str(self.life.case.work/'complete-subprocess-rename')))
        working = Path(basis['working_directory'])
        root = working/'Configuration.xml'
        root.write_bytes(root.read_bytes().replace(f'>{old}<'.encode(), f'>{new}<'.encode()))
        declaration = case.coverage['objects'][oid]['definition']['path']
        for path, row in case.coverage['files'].items():
            if row['owner_ids'] != [oid]:
                continue
            original = working/path
            moved = working/path.replace(old, new, 1)
            moved.parent.mkdir(parents=True, exist_ok=True)
            raw = original.read_bytes()
            moved.write_bytes(raw.replace(old.encode(), new.encode()) if path == declaration else raw)
            original.unlink()
        chart = working/consumers[self.caller_id][1]
        template = working/consumers[self.template_id][1]
        old_link = f'BusinessProcess.{old}'.encode()
        new_link = f'BusinessProcess.{new}'.encode()
        if change_grid:
            chart.write_bytes(chart.read_bytes().replace(b'<GridHorizontalStep>20<', b'<GridHorizontalStep>30<'))
        if reassign:
            template.write_bytes(template.read_bytes().replace(old_link, b'BusinessProcess.SubprocessCaller'))
        submitted = {path: path.read_bytes() for path in (chart, template)}
        request = dict(context=case.ctx, repository_id=state['repository_id'], repository='fixture',
            platform=state['platform'], repository_version=state['repository_version'],
            repository_version_after=state['repository_version'], directory=str(working),
            baseline_directory=basis['baseline_directory'],
            compiler=dict(backend='ibcmd', executable=self.life.request['executable'], base_cf=str(source)))
        if promote:
            request['baseline_update'] = dict(cache_directory=str(case.cache.directory),
                baseline_id=basis['baseline_id'], generation=state['generation'])
        plan, _ = configuration_commit.prepare(request)
        request.update(target_fingerprint=plan['target_fingerprint'], baseline_fingerprint=plan['baseline_fingerprint'])
        expected = {oid} | ({self.caller_id} if change_grid else set()) | ({self.template_id} if reassign else set())
        with ibcmd_backend.Compiler(request) as compiler:
            dto = configuration_commit.compile_configuration(request, compiler, cache_source=(case.cache, state['generation']))
            self.assertEqual(set(dto['changed_ids']), expected)
            self.assertEqual(dto['new_ids'], [])
            self.assertEqual(dto['removed_ids'], [])
            self.assertEqual(set(dto['projected_reference_files']),
                {chart.relative_to(working).as_posix()} | (set() if reassign else {template.relative_to(working).as_posix()}))
            before_versions = repository_cache.versions(compiler.before['versions'])
            after_versions = repository_cache.versions(compiler.after['versions'])
            for consumer, (suffix, _) in consumers.items():
                key = consumer + suffix
                links = native_resource_references.graphical_template_links(compiler.after[key])[0]
                self.assertEqual(links, {self.caller_id if consumer == self.template_id and reassign else oid})
                if consumer in expected:
                    self.assertNotEqual(before_versions[key], after_versions[key])
                else:
                    self.assertEqual(compiler.before[key], compiler.after[key])
                    self.assertEqual(before_versions[key], after_versions[key])
            if promote:
                image = dict(compiler.after)
        self.assertEqual({path: path.read_bytes() for path in submitted}, submitted)
        if promote:
            docs = dict(self.life.case.objects)
            docs.update({key: source_docs(rows) for key, (rows, _, _) in packet_objects(dto).items()})
            state = dict(state, objects=repository_cache.inventory(context(docs))[1], repository_version=str(uuid.uuid4()))
            image['versions'] = repository_cache.service_versions(image, state['objects'])
            generation = case.cache.publish(image, state)['generation']
            receipt = dict(dto['baseline_update'], generation=generation, packet=dto['data'])
            later = submitted[chart] + b'<!-- later edit -->'
            chart.write_bytes(later)
            with self.assertRaisesRegex(ValueError, 'Workspace'):
                repository_baseline.advance(receipt)
            self.assertEqual(chart.read_bytes(), later)
            chart.write_bytes(submitted[chart])
            confirmed = repository_baseline.advance(receipt)
            for path, raw in submitted.items():
                projected = raw.replace(old_link, new_link)
                self.assertEqual(path.read_bytes(), projected)
                self.assertEqual((Path(confirmed['baseline_directory'])/path.relative_to(working)).read_bytes(), projected)
            _, confirmed_cf = case.cache.load_state()
            next_plan, _ = configuration_commit.prepare(dict(request, context=context(docs),
                repository_version=state['repository_version'], repository_version_after=state['repository_version'],
                baseline_directory=confirmed['baseline_directory'],
                compiler=dict(request['compiler'], base_cf=str(confirmed_cf))))
            self.assertEqual(next_plan['operations'], [])

    def test_complete_subprocess_rename_keeps_graphical_streams_and_promotes_xml(self):
        self.complete_subprocess_rename(promote=True)

    def test_complete_subprocess_rename_keeps_graphical_edits_and_reassignment(self):
        self.complete_subprocess_rename(change_grid=True, reassign=True)

    def scoped_subprocess_rename(self, *, partial, edit, reassign=False):
        consumers = self.subprocess_dependents()
        oid = self.route.process_id
        header = self.life.case.objects[oid][0]
        root_id, old = val(header[3]), val(header[9])
        new = 'RenamedScopedSubprocess'
        original_streams = {owner+suffix:self.life.model.image[owner+suffix]
                            for owner,(suffix,_) in consumers.items()}
        if partial:
            case = partial_fixtures.PartialResourceFamilyTests()
            case.life = self.life
            case.initialize(oid)
            partial_workspace.materialize(dict(cache_directory=str(case.cache.directory),
                baseline_id=case.basis['baseline_id'],object_ids=[root_id]))
            working, frozen, coverage = case.working, Path(case.basis['baseline_directory']), case.coverage
            source_cf = case.cache.load_state()[1]
            old_versions = repository_cache.versions(cf_records.read_records(source_cf,{'versions'})['versions'])
        else:
            from crs_tools.changes import object_resources

            resource = resource_fixtures.ObjectResourceTests()
            resource.life = self.life
            source = resource.source_resource(oid,{oid+'.7'})
            if edit:
                for owner,(suffix,_) in consumers.items():
                    source.declaration(owner)
                    object_resources.read_source(source,owner,{owner+suffix})
            self.life.root_source()
            working, frozen, coverage = self.life.working, source.frozen, source.data
        root = working/'Configuration.xml'
        root.write_bytes(root.read_bytes().replace(f'>{old}<'.encode(),f'>{new}<'.encode()))
        declaration = coverage['objects'][oid]['definition']['path']
        for name, row in coverage['files'].items():
            if row['owner_ids'] != [oid]:
                continue
            moved = working/name.replace(old,new,1)
            moved.parent.mkdir(parents=True,exist_ok=True)
            raw = (frozen/name).read_bytes()
            moved.write_bytes(raw.replace(old.encode(),new.encode()) if name == declaration else raw)
            (working/name).unlink(missing_ok=True)
        old_link = f'BusinessProcess.{old}'.encode()
        new_link = f'BusinessProcess.{new}'.encode()
        submitted, expected = {}, {}
        if edit:
            for owner, (_,relative) in consumers.items():
                raw = (frozen/relative).read_bytes()
                target = raw.replace(b'<GridHorizontalStep>20<',b'<GridHorizontalStep>30<')
                self.assertNotEqual(target,raw)
                if reassign and owner == self.template_id:
                    target = target.replace(old_link,b'BusinessProcess.SubprocessCaller')
                path = working/relative
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(target)
                submitted[relative.as_posix()] = target
                expected[relative.as_posix()] = target.replace(old_link,new_link)
        self.life.calls.clear()
        if partial:
            dto, compiled = case.prepare(stored=True)
            review = compiled
        else:
            with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Addressed preparation needs no complete CF')):
                dto = self.life.prepare()
            review = dto['review']
        sent = packet_objects(dto)
        self.assertEqual(set(sent), {oid}|(set(consumers) if edit else set()))
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual({name:(working/name).read_bytes() for name in submitted},submitted)
        self.assertEqual(set(review.get('projected_reference_files',{})),
                         {name for name,raw in submitted.items() if raw != expected[name]})
        if edit:
            for owner,(suffix,relative) in consumers.items():
                _,body,streams = sent[owner]
                stream = owner+suffix
                self.assertEqual(body,self.life.model.image[owner])
                self.assertNotEqual(streams[stream],original_streams[stream])
                target = self.caller_id if reassign and owner == self.template_id else oid
                self.assertEqual(native_resource_references.graphical_template_links(streams[stream])[0],{target})
                if not partial:
                    self.assertEqual(dto['target_files'][relative.as_posix()],expected[relative.as_posix()])
        elif not partial:
            self.assertFalse(any(row['name'] in original_streams for _,streams in self.life.calls for row in streams))
            for _,relative in consumers.values():
                self.assertNotIn(relative.as_posix(),dto['target_files'])
                self.assertFalse((working/relative).exists())
        if partial:
            if not edit:
                records = cf_records.read_records(compiled['compiled_cf'], original_streams.keys()|{'versions'})
                versions = repository_cache.versions(records.pop('versions'))
                self.assertEqual(records,original_streams)
                self.assertEqual({key:versions[key] for key in original_streams},{key:old_versions[key] for key in original_streams})
            case.advance(dto,compiled)
            confirmed = Path(case.basis['baseline_directory'])
            for _,relative in consumers.values():
                name = relative.as_posix()
                if edit:
                    self.assertEqual((working/name).read_bytes(),expected[name])
                    self.assertEqual((confirmed/name).read_bytes(),expected[name])
                else:
                    self.assertIn(new_link,(confirmed/name).read_bytes())
                    self.assertFalse((working/name).exists())

    def test_partial_subprocess_rename_preserves_graphical_edits_and_promotes_xml(self):
        self.scoped_subprocess_rename(partial=True,edit=True)

    def test_partial_subprocess_rename_preserves_unmaterialized_native_schemes(self):
        self.scoped_subprocess_rename(partial=True,edit=False)

    def test_addressed_subprocess_rename_keeps_edited_schemes_and_explicit_reassignment(self):
        self.scoped_subprocess_rename(partial=False,edit=True,reassign=True)

    def test_addressed_subprocess_rename_does_not_fetch_omitted_schemes(self):
        self.scoped_subprocess_rename(partial=False,edit=False)

    def created_legacy_template(self):
        source = self.normalized_decoration()
        self.assertIn(b'<Shape>None<', source)
        target = source.replace(b'<Shape>None<', b'<Shape>File<')
        self.route.create_files()
        self.add_common_template(target)
        relative = self.primary.relative_to(self.life.working)
        result = self.life.prepare()
        self.assertIn(self.template_id, result['new_ids'])
        _, _, streams = packet_objects(result)[self.template_id]
        self.assertEqual(graphical.project(streams[self.template_id+'.0'])[1][0].original, 'File')
        self.life.promote_locally(result)
        return relative

    def assert_shape_packet(self, result, choice):
        self.assertEqual(result['changed_ids'], [self.template_id])
        _, body, streams = packet_objects(result)[self.template_id]
        key = self.template_id+'.0'
        self.assertEqual(set(streams), {key})
        self.assertEqual(body, self.life.model.image[self.template_id])
        self.assertEqual(graphical.project(streams[key])[1][0].original, choice)

    def test_addressed_shape_only_edit_uses_a_new_native_version(self):
        relative = self.created_legacy_template()
        key = self.template_id+'.0'
        resource = resource_fixtures.ObjectResourceTests()
        resource.life = self.life
        resource.source_resource(self.template_id, {key})
        working = self.life.working/relative
        old = working.read_bytes()
        target, scopes = xml_namespaces.parse(old.decode('utf-8-sig'))
        target.find('.//'+graphical.Q+'Shape').text = 'Folder'
        working.write_text(xml_namespaces.render(target, old.decode('utf-8-sig'), scopes), encoding='utf-8')
        result = self.life.prepare()
        self.assert_shape_packet(result, 'Folder')
        metadata, _, streams = packet_objects(result)[self.template_id]
        body = streams[key]
        _, properties = graphical.project(body)
        for invalid in (
                body, graphical.project(body)[0].replace(b'"BeginRoute"', b'"WrongItem"')):
            with self.assertRaisesRegex(ValueError, 'differs'):
                graphical_template_compile.restore_native(invalid, properties)
        self.assertNotEqual(body, self.life.model.image[key])
        self.assertNotEqual(serialization_context.external_versions(source_docs(metadata)[0][11])[key],
                            serialization_context.external_versions(self.life.case.objects[self.template_id][0][11])[key])

    def test_partial_shape_and_picture_use_one_native_stream(self):
        relative = self.created_legacy_template()
        case = partial_fixtures.PartialResourceFamilyTests()
        case.life = self.life
        case.initialize(self.template_id)
        path = case.working/relative
        text = path.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(text)
        tree.find('.//'+graphical.Q+'Shape').text = 'Ellipse'
        picture = tree.find('.//'+graphical.Q+'Picture')
        xr = '{http://v8.1c.ru/8.3/xcf/readable}'
        ET.SubElement(picture, xr+'Abs').text = 'Picture.png'
        ET.SubElement(picture, xr+'LoadTransparent').text = 'false'
        path.write_text(xml_namespaces.render(tree, text, scopes), encoding='utf-8')
        companion = path.with_suffix('')/'Items/BeginRoute/Picture.png'
        companion.parent.mkdir(parents=True)
        image = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=')
        companion.write_bytes(image)
        result, compiled = case.prepare()
        self.assert_shape_packet(result, 'Ellipse')
        self.assertIn(companion.relative_to(case.working).as_posix(), compiled['submitted_files'])
        case.advance(result, compiled)
        self.assertEqual(companion.read_bytes(), image)

    def test_complete_preparation_keeps_shape_when_grid_changes(self):
        relative = self.created_legacy_template()
        case = partial_fixtures.PartialResourceFamilyTests()
        case.life = self.life
        case.initialize(self.template_id)
        state, source = case.cache.load_state()
        basis = repository_baseline.run(dict(mode='initialize', cache_directory=str(case.cache.directory),
            generation=state['generation'], executable=self.life.request['executable'],
            working_directory=str(self.life.case.work/'complete-graphical-work')))
        working = Path(basis['working_directory'])
        path = working/relative
        text = path.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(text)
        tree.find(graphical.Q+'GridHorizontalStep').text = '30'
        path.write_text(xml_namespaces.render(tree, text, scopes), encoding='utf-8')
        request = dict(context=case.ctx, repository_id=state['repository_id'], repository='fixture',
            platform=state['platform'], repository_version=state['repository_version'],
            repository_version_after=state['repository_version'], directory=str(working),
            baseline_directory=basis['baseline_directory'],
            compiler=dict(backend='ibcmd', executable=self.life.request['executable'], base_cf=str(source)))
        plan, _ = configuration_commit.prepare(request)
        request.update(target_fingerprint=plan['target_fingerprint'], baseline_fingerprint=plan['baseline_fingerprint'])
        with ibcmd_backend.Compiler(request) as compiler:
            result = configuration_commit.compile_configuration(request, compiler,
                cache_source=(case.cache, state['generation']))
            self.assert_shape_packet(result, 'File')
            key = self.template_id+'.0'
            self.assertNotEqual(repository_cache.versions(compiler.before['versions'])[key],
                                repository_cache.versions(compiler.after['versions'])[key])
            self.assertEqual({name for name in compiler.after if name not in {key, 'versions'}
                              and compiler.after[name] != compiler.before[name]}, set())

    def test_legacy_shape_export_recovers_whole_template_with_index(self):
        options = dict(compiler=dict(backend='ibcmd', executable=os.environ['CRS_IBCMD_TEST_EXE']))
        with ibcmd_backend.Compiler(options, base_free=True) as compiler:
            fixture = Path(__file__).with_name('fixtures')/'ibcmd_document/baseline'
            self.life.working = compiler.work/'source'
            shutil.copytree(fixture, self.life.working)
            self.add_common_template(decoration_xml())
            key = self.template_id + '.0'
            baseline, before = compiler.work/'before.cf', compiler.work/'before'
            compiler.execute('cf', 'bootstrap', self.life.working, baseline, '--platform', '8.5.1.1529', '--base-free')
            compiler.export_configuration(baseline, before, '8.5.1.1529')
            original = cf_records.read_records(baseline, {key})[key]
            text = original.decode('utf-8-sig')
            shape = Parser(text).documents()[0][4][2][0][9]
            self.assertEqual(shape.value, '0')
            changed = splice(original, text, [(shape.start, shape.end, '13')])
            cf, output = compiler.work/'graphical.cf', compiler.work/'xml'
            cf_records.replace_records(baseline, cf, {key: changed}, file_backed=True)
            report = compiler.export_configuration(cf, output, '8.5.1.1529', indexed=True)
            row, = (row for row in report['export']['storage']['entries'] if row['logical_key'] == key)
            path, = row['outputs']
            self.assertEqual(row['disposition'], 'supported')
            source = (before / path).read_bytes()
            self.assertIn(b'<Shape>None', source)
            self.assertTrue(file_equal(path, source.replace(b'<Shape>None', b'<Shape>Ellipse'),
                                       (output / path).read_bytes()))
            index = (output / '.ibcmd/index.tsv').read_text(encoding='utf-8')
            self.assertIn('\t'+key+'\t0.0\t'+path+'\n', index)

            target_xml = source.replace(b'<Shape>None', b'<Shape>Ellipse')
            self.primary.write_bytes(target_xml)
            invalid = compiler.work/'invalid.cf'
            restore = graphical_template_compile.restore_native

            def mismatched_item(raw, properties):
                return restore(raw, [replace(properties[0], item_name='Mismatched')])

            with mock.patch.object(graphical_template_compile, 'restore_native', side_effect=mismatched_item):
                with self.assertRaisesRegex(ValueError, 'Compiled graphical template item identity differs'):
                    compiler.execute('cf', 'bootstrap', self.life.working, invalid, '--platform', '8.5.1.1529', '--base-free')
            self.assertFalse(invalid.exists())
            self.assertEqual(self.primary.read_bytes(), target_xml)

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
        new = str(uuid.uuid4())
        files={name:(view.frozen/name).read_bytes() for name,row in view.data['files'].items() if row['owner_ids']==[old]}
        for name,raw in replaced_process_files(self.life,old,files,new).items():(self.life.working/name).write_bytes(raw)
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
        legacy = self.normalized_decoration().replace(b'<Shape>None<', b'<Shape>Folder<')
        parent, oid, primary = fixture.create('Catalog', 'GraphicalSchema', legacy)
        self.life = fixture.life
        text = primary.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(text)
        tree.find(graphical.Q+'GridHorizontalStep').text = '30'
        primary.write_text(xml_namespaces.render(tree, text, scopes), encoding='utf-8')
        result = self.life.prepare()
        self.assertEqual(result['changed_ids'], [oid])
        _, body, streams = packet_objects(result)[oid]
        self.assertEqual(body, self.life.model.image[oid])
        self.assertEqual(set(streams), {oid + '.0'})
        self.assertEqual(graphical.project(streams[oid+'.0'])[1][0].original, 'Folder')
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
