"""Use the stock compiler to exercise style links in whole managed forms."""
import os
from pathlib import Path
import unittest
from uuid import uuid4

import test_partial_resources as resource_fixtures
import test_template_resources as style_fixtures
from test_partial_structure_preparation import packet_objects
from test_repository_cache import context

from crs_tools.build import configuration_commit
from crs_tools.exports import export_coverage
from crs_tools.build import ibcmd_backend
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as native
from crs_tools.workspace import partial_workspace
from crs_tools.workspace import repository_baseline
from crs_tools.changes import xml_compare


ORIGINAL_MODULE=b'Procedure StyleProbeOriginal()\r\nEndProcedure\r\n'
EDITED_MODULE=b'Procedure StyleProbe()\r\nEndProcedure\r\n'
STYLE_LAYOUT=b'<ChildItems><UsualGroup name="Popup" id="22"><TitleTextColor>style:TemplateColor</TitleTextColor></UsualGroup></ChildItems>'


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class ManagedFormStyleTests(unittest.TestCase):
    def setUp(self):
        self.basis=resource_fixtures.PartialResourceFamilyTests()
        self.basis.setUp()
        self.addCleanup(self.basis.doCleanups)
        self.life=self.basis.life
        self.style=style_fixtures.TemplateResourceTests()
        self.style.life=self.life
        self.style.resource=self.basis.resource

    def styled_form(self,*,catalog=None):
        color=self.style.style_item_source()
        if catalog is None:
            form_class=metadata_identifiers.class_id('CommonForm')
            oid=next(key for key,docs in self.life.case.objects.items() if native.val(docs[0][2])==form_class)
            view=self.basis.resource.source_resource(oid,{oid+'.0'})
            name,=(path for path in view.data['entries'][oid+'.0']['outputs'] if path.endswith('/Form.xml'))
            layout=self.life.working/name
        else:
            view=self.basis.resource.source_resource(catalog,set())
            declaration=view.data['objects'][catalog]['definition']['path']
            oid,path=self.life.add_form('StyleProbe',owner=self.life.working/declaration)
            layout=path.with_suffix('')/'Ext'/'Form.xml'
            name=layout.relative_to(self.life.working).as_posix()
        original=layout.read_bytes()
        layout.write_bytes(original.replace(b'<Attributes/>',STYLE_LAYOUT+b'<Attributes/>'))
        module=layout.with_suffix('')/'Module.bsl'
        module.parent.mkdir(exist_ok=True)
        module.write_bytes(ORIGINAL_MODULE)
        self.life.promote_locally(self.life.prepare())
        return oid,color,name,original

    def assert_rebound(self,dto,oid,old,new,*,module=None):
        docs,body,streams=packet_objects(dto)[oid]
        key=oid+'.0'
        self.assertEqual(body,self.life.model.image[oid])
        self.assertEqual(set(streams),{key})
        original=self.life.model.image[key]
        self.assertIn(old.encode(),original)
        self.assertIn(new.encode(),streams[key])
        self.assertNotIn(old.encode(),streams[key])
        parent=native.val(docs[0][3])
        self.assertEqual(native.metadata_relations(docs[0][14]),{parent:1,new:0})
        if module is None:
            self.assertEqual(streams[key],original.replace(old.encode(),new.encode()))
        else:
            text=export_coverage._form_module(streams[key]).encode('utf-8')
            self.assertTrue(xml_compare.file_equal('Module.bsl',text,module))
        update,=(entry for entry in dto['externals'] if entry['name']==key)
        self.assertEqual(update['action'],1)
        proof,=(proof for proof in dto['verification'] if proof['id']==oid)
        self.assertEqual(proof['relations'][new],0)

    def test_form_graph_tracks_removal_of_the_style_property(self):
        oid,color,name,original=self.styled_form()
        before=self.life.case.objects[oid][0]
        self.assertEqual(native.metadata_relations(before[14])[color],0)
        self.basis.resource.source_resource(oid,{oid+'.0'})
        (self.life.working/name).write_bytes(original)
        dto=self.life.prepare()
        docs,body,streams=packet_objects(dto)[oid]
        self.assertNotIn(color,native.metadata_relations(docs[0][14]))
        self.assertNotIn(color.encode(),streams[oid+'.0'])
        self.assertEqual(body,self.life.model.image[oid])
        self.assertTrue(xml_compare.file_equal('Module.bsl',ORIGINAL_MODULE,
            export_coverage._form_module(streams[oid+'.0']).encode('utf-8')))

    def test_addressed_style_replacement_finds_the_form_and_keeps_its_module(self):
        oid,color,name,_=self.styled_form()
        replacement=self.style.style_item_replacement(color)
        self.assertFalse((self.life.working/name).exists())
        self.assert_rebound(self.life.prepare(),oid,color,replacement)

    def test_addressed_style_replacement_keeps_catalog_owner_out_of_packet(self):
        catalog=self.life.oid
        oid,color,_,_=self.styled_form(catalog=catalog)
        replacement=self.style.style_item_replacement(color)
        dto=self.life.prepare()
        self.assertNotIn(catalog,dto['changed_ids'])
        self.assert_rebound(dto,oid,color,replacement)

    def test_addressed_style_replacement_can_share_the_stream_with_a_module_edit(self):
        oid,color,name,_=self.styled_form()
        replacement=self.style.style_item_replacement(color)
        module=self.life.working/Path(name).with_suffix('')/'Module.bsl'
        module.parent.mkdir(parents=True,exist_ok=True)
        module.write_bytes(EDITED_MODULE)
        self.assertFalse((self.life.working/name).exists())
        self.assert_rebound(self.life.prepare(),oid,color,replacement,module=EDITED_MODULE)

    def omit_style_graph_edge(self,oid):
        # Older CRS packets could have the UUID in the stream but no graph edge.
        metadata=self.life.case.objects[oid][0]
        root=native.val(metadata[3])
        metadata[14]=[native.atom(1),native.atom(root),native.atom(1)]
        current=context(self.life.case.objects)
        self.life.case.fixture['context']=current
        self.life.case.sources['context']=current
        return root

    def test_addressed_replacement_accepts_only_form_xml_with_an_old_graph(self):
        oid,color,name,_=self.styled_form()
        self.omit_style_graph_edge(oid)
        view=self.basis.resource.source_resource(oid,{oid+'.0'})
        raw=(view.frozen/name).read_bytes()
        replacement=self.style.style_item_replacement(color)
        path=self.life.working/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(raw)
        dto=self.life.prepare()
        self.assert_rebound(dto,oid,color,replacement)
        module=Path(name).with_suffix('').joinpath('Module.bsl').as_posix()
        self.assertNotIn(module,dto['review']['deleted_files'])
        self.assertNotIn(module,dto['review']['changed_files'])

    def test_partial_style_replacement_uses_native_form_link_without_a_graph_edge(self):
        oid,color,name,_=self.styled_form()
        root=self.omit_style_graph_edge(oid)
        self.check_partial_replacement(oid,color,name,root)

    def test_partial_style_replacement_combines_the_frozen_layout_with_an_edited_module(self):
        oid,color,name,_=self.styled_form()
        root=native.val(self.life.case.objects[oid][0][3])
        self.check_partial_replacement(oid,color,name,root,edit_module=EDITED_MODULE)

    def check_partial_replacement(self,oid,color,name,root,*,edit_module=None):
        self.basis.initialize(root)
        partial_workspace.materialize(dict(cache_directory=str(self.basis.cache.directory),
            baseline_id=self.basis.basis['baseline_id'],object_ids=[color]))
        replacement=str(uuid4())
        path=self.basis.working/self.basis.coverage['objects'][color]['definition']['path']
        path.write_bytes(path.read_bytes().replace(color.encode(),replacement.encode(),1))
        if edit_module is not None:
            module=self.basis.working/Path(name).with_suffix('')/'Module.bsl'
            module.parent.mkdir(parents=True,exist_ok=True)
            module.write_bytes(edit_module)
        self.assertFalse((self.basis.working/name).exists())
        dto,compiled=self.basis.prepare(stored=True)
        self.assert_rebound(dto,oid,color,replacement,module=edit_module)
        self.basis.advance(dto,compiled)
        self.assertIn(replacement,self.basis.coverage['objects'])

    def test_complete_style_replacement_recompiles_the_form(self):
        oid,color,_,_=self.styled_form()
        self.basis.initialize(oid)
        state,source=self.basis.cache.load_state()
        basis=repository_baseline.run(dict(mode='initialize',cache_directory=str(self.basis.cache.directory),
            generation=state['generation'],executable=self.life.request['executable'],
            working_directory=str(self.life.case.work/'complete-form-style')))
        working=Path(basis['working_directory'])
        definition=working/'StyleItems/TemplateColor.xml'
        replacement=str(uuid4())
        definition.write_bytes(definition.read_bytes().replace(color.encode(),replacement.encode(),1))
        request=dict(context=self.basis.ctx,repository_id=state['repository_id'],repository='fixture',
            platform=state['platform'],repository_version=state['repository_version'],
            repository_version_after=state['repository_version'],directory=str(working),
            baseline_directory=basis['baseline_directory'],
            compiler=dict(backend='ibcmd',executable=self.life.request['executable'],base_cf=str(source)))
        plan,_=configuration_commit.prepare(request)
        request.update(target_fingerprint=plan['target_fingerprint'],baseline_fingerprint=plan['baseline_fingerprint'])
        with ibcmd_backend.Compiler(request) as compiler:
            dto=configuration_commit.compile_configuration(request,compiler,cache_source=(self.basis.cache,state['generation']))
        self.assert_rebound(dto,oid,color,replacement)


if __name__=='__main__':
    unittest.main()
