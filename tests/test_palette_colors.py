"""Palette colours use the generic metadata lifecycle, never a colour writer."""
import json,os,unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from xml.etree import ElementTree as E
import test_object_resources as fixtures
import test_partial_resources as partial_fixtures
from crs_tools.formats import cf_records
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata as native
from crs_tools.build import partial_preparation
from crs_tools.cache import repository_cache
from crs_tools.formats import xml_namespaces
from crs_tools.metadata import native_object_reader, native_resource_references
from crs_tools.workspace import partial_workspace
from test_partial_structure_preparation import packet_objects


def assert_style_replacement(test, dto, image, root, palette, style, previous, replacement):
    sent = packet_objects(dto)
    test.assertEqual(dto['new_ids'],[replacement])
    test.assertEqual(dto['removed_ids'],[previous])
    test.assertEqual(set(sent),{root,replacement,palette,style})
    for oid in (palette,style):
        relations = native.metadata_relations(sent[oid][0][0][14])
        test.assertIn(replacement,relations)
        test.assertNotIn(previous,relations)
    body = sent[palette][1]
    nodes = native.Parser(body.decode('utf-8-sig')).documents()
    test.assertEqual(native_object_reader.palette_style_reference(nodes),replacement)
    test.assertEqual(body,image[palette].replace(previous.encode(),replacement.encode()))
    key = style+'.0'
    test.assertEqual(native_resource_references.style(sent[style][2][key]),{replacement})
    test.assertEqual(sent[style][2][key],image[key].replace(previous.encode(),replacement.encode()))


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class PaletteColorTests(unittest.TestCase):
    def setUp(self):
        self.resource=fixtures.ObjectResourceTests();self.resource.setUp();self.addCleanup(self.resource.doCleanups)
        self.life=self.resource.life

    def create(self):
        oid,_=self.resource.add_object('PaletteColor','TestPaletteColor',[('Color','#123456')])
        dto=self.life.prepare();self.assertEqual(dto['new_ids'],[oid]);self.assertFalse(any(row['action']==1 for row in dto['externals']))
        self.assertEqual(packet_objects(dto)[oid][2],{})
        self.assertEqual(native.val(packet_objects(dto)[oid][0][0][2]),metadata_identifiers.class_id('PaletteColor'))
        self.life.promote_locally(dto);return oid

    def test_create_palette_color_as_a_stored_root_child(self):
        self.create()

    @patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete CF read is forbidden'))
    def test_edit_whole_palette_declaration_without_a_base_cf(self,_read_cf):
        oid=self.create();self.resource.source_resource(oid,set())
        path=self.life.working/self.resource.source_view.data['objects'][oid]['definition']['path']
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        tree[0].find(self.life.model.inline.q+'Properties/'+self.life.model.inline.q+'Color').text='#ABCDEF'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid]);self.assertFalse(dto['externals'])

    def test_delete_palette_by_changing_the_whole_root_collection(self):
        oid=self.create();root=self.life.root_source();raw=root.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw);q=self.life.model.inline.q;children=tree[0].find(q+'ChildObjects')
        children.remove(next(node for node in children if node.tag==q+'PaletteColor' and node.text=='TestPaletteColor'))
        root.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertEqual(dto['removed_ids'],[oid]);self.assertEqual(set(packet_objects(dto)),{self.life.oid})

    def test_rename_palette_keeps_uuid_class_and_uses_whole_declarations(self):
        oid=self.create();self.resource.source_resource(oid,set());definition=self.resource.source_view.data['objects'][oid]['definition']['path']
        raw=(self.life.working/definition).read_bytes();root=self.life.root_source()
        root.write_bytes(root.read_bytes().replace(b'>TestPaletteColor<',b'>RenamedPaletteColor<'))
        target=self.life.working/definition.replace('TestPaletteColor','RenamedPaletteColor');target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(raw.replace(b'>TestPaletteColor<',b'>RenamedPaletteColor<'))
        dto=self.life.prepare();self.assertEqual(dto['changed_ids'],[oid]);self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        self.assertEqual(native.val(packet_objects(dto)[oid][0][0][9]),'RenamedPaletteColor')

    def style_source(self):
        color,definition=self.resource.add_object('StyleItem','PaletteSourceColor',[('Type','Color')])
        raw=definition.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);q=self.life.model.inline.q
        tree.set('xmlns:ui','http://v8.1c.ru/8.1/data/ui')
        value=E.SubElement(tree[0].find(q+'Properties'),q+'Value');value.set('{http://www.w3.org/2001/XMLSchema-instance}type','ui:Color');value.text='#FFFFFF'
        definition.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8');self.life.promote_locally(self.life.prepare())
        return color

    def palette_with_style(self):
        color=self.style_source();oid=self.create();self.resource.source_resource(oid,set())
        path=self.life.working/self.resource.source_view.data['objects'][oid]['definition']['path'];q=self.life.model.inline.q
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw);tree.set('xmlns:style','http://v8.1c.ru/8.1/data/ui/style')
        tree[0].find(q+'Properties/'+q+'Color').text='style:PaletteSourceColor'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8');dto=self.life.prepare()
        return color,oid,dto

    def test_palette_style_reference_uses_a_proven_style_declaration(self):
        color,oid,dto=self.palette_with_style();self.assertEqual(dto['changed_ids'],[oid])
        self.assertIn(color,native.metadata_relations(packet_objects(dto)[oid][0][0][14]))
        self.assertIn(color,dto['review']['compilation_context']['object_ids'])

    def test_palette_style_reference_is_added_and_retired_through_the_common_graph(self):
        color,oid,dto=self.palette_with_style()
        self.assertIn(color,native.metadata_relations(packet_objects(dto)[oid][0][0][14]));self.life.promote_locally(dto)
        self.resource.source_resource(oid,set());path=self.life.working/self.resource.source_view.data['objects'][oid]['definition']['path']
        raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        q=self.life.model.inline.q;tree[0].find(q+'Properties/'+q+'Color').text='#ABCDEF';path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=self.life.prepare();self.assertNotIn(color,native.metadata_relations(packet_objects(dto)[oid][0][0][14]))

    def linked_style_and_palette(self):
        color,palette,dto = self.palette_with_style()
        self.life.promote_locally(dto)
        style,path = self.resource.style_source()
        raw = path.read_text(encoding='utf-8-sig')
        tree,scopes = xml_namespaces.parse(raw)
        tree.set('xmlns:style','http://v8.1c.ru/8.1/data/ui/style')
        tree[0][0].text = 'style:PaletteSourceColor'
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        self.life.promote_locally(self.life.prepare())
        return color,palette,style

    def test_addressed_style_item_replacement_reads_whole_frozen_consumers(self):
        color,palette,style = self.linked_style_and_palette()
        view = self.resource.source_resource(color,set())
        path = view.data['objects'][color]['definition']['path']
        original = (view.frozen/path).read_bytes()
        self.life.root_source()
        replacement = str(uuid4())
        declaration = self.life.working/path
        declaration.parent.mkdir(parents=True,exist_ok=True)
        declaration.write_bytes(original.replace(color.encode(),replacement.encode(),1))
        dto = self.life.prepare()
        assert_style_replacement(self,dto,self.life.model.image,self.life.oid,palette,style,color,replacement)


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class PartialPaletteColorTests(unittest.TestCase):
    def setUp(self):
        self.case=partial_fixtures.PartialResourceFamilyTests();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.life=self.case.life;self.palette=PaletteColorTests();self.palette.life=self.life;self.palette.resource=self.case.resource

    def test_palette_edit_promotes_without_changing_unselected_records(self):
        oid=self.palette.create();self.case.initialize(oid);definition=self.case.coverage['objects'][oid]['definition']['path']
        path=self.case.working/definition;path.write_bytes(path.read_bytes().replace(b'#123456',b'#ABCDEF'))
        dto,compiled=self.case.prepare(compiler='ibcmd-bootstrap-metadata');self.assertEqual(compiled['changed_records'],[oid])
        self.case.advance(dto,compiled)

    def test_metadata_bootstrap_context_is_recomputed_from_whole_files(self):
        oid=self.palette.create();self.case.initialize(oid);path=self.case.working/self.case.coverage['objects'][oid]['definition']['path']
        path.write_bytes(path.read_bytes().replace(b'#123456',b'#ABCDEF'));_,compiled=self.case.prepare(compiler='ibcmd-bootstrap-metadata')
        review_path=Path(compiled['review_file']);review=json.loads(review_path.read_text(encoding='utf-8'))
        original=json.loads(review_path.read_text(encoding='utf-8'))
        review['compilation_context']['object_ids'].remove(self.case.state['root_id']);review_path.write_text(json.dumps(review),encoding='utf-8')
        request=dict(cache_directory=str(self.case.cache.directory),compilation_directory=str(review_path.parent),
            review_sha256=repository_cache.digest(review_path.read_bytes()),repository_id=self.case.state['repository_id'],repository='fixture',platform=self.case.state['platform'],
            repository_version=self.case.state['repository_version'],repository_version_after=self.case.state['repository_version'],context=self.case.ctx,snapshots=self.case.snapshots)
        with self.assertRaisesRegex(ValueError,'differs from verified declarations'):partial_preparation.prepare(request)
        review=original;review.pop('compilation_context');review_path.write_text(json.dumps(review),encoding='utf-8');request['review_sha256']=repository_cache.digest(review_path.read_bytes())
        with self.assertRaisesRegex(ValueError,'Missing or unexpected bootstrap compilation context'):partial_preparation.prepare(request)
        review.pop('submitted_files');review_path.write_text(json.dumps(review),encoding='utf-8');request['review_sha256']=repository_cache.digest(review_path.read_bytes())
        with self.assertRaisesRegex(ValueError,'Bootstrap or supplied streams require submitted whole files'):partial_preparation.prepare(request)

    def test_palette_deletion_promotes_the_root_collection(self):
        oid=self.palette.create();root=next(key for key,docs in self.life.case.objects.items() if native.val(docs[0][3])==native.ZERO)
        self.case.initialize(root);path=self.case.working/'Configuration.xml';raw=path.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        q=self.life.model.inline.q;children=tree[0].find(q+'ChildObjects')
        children.remove(next(node for node in children if node.tag==q+'PaletteColor' and node.text=='TestPaletteColor'))
        path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto,compiled=self.case.prepare(stored=True);self.assertEqual(dto['removed_ids'],[oid]);self.case.advance(dto,compiled)
        self.assertNotIn(oid,self.case.coverage['objects'])

    def test_partial_style_item_replacement_uses_frozen_style_and_palette(self):
        color,palette,style = self.palette.linked_style_and_palette()
        root = next(key for key,docs in self.life.case.objects.items() if native.val(docs[0][3])==native.ZERO)
        self.case.initialize(root)
        partial_workspace.materialize(dict(cache_directory=str(self.case.cache.directory),
                                         baseline_id=self.case.basis['baseline_id'],object_ids=[color]))
        replacement = str(uuid4())
        declaration = self.case.working/self.case.coverage['objects'][color]['definition']['path']
        declaration.write_bytes(declaration.read_bytes().replace(color.encode(),replacement.encode(),1))
        palette_path = self.case.coverage['objects'][palette]['definition']['path']
        style_path, = self.case.coverage['entries'][style+'.0']['outputs']
        for path in (palette_path,style_path):
            self.assertFalse((self.case.working/path).exists())
        dto,compiled = self.case.prepare(stored=True)
        assert_style_replacement(self,dto,self.life.model.image,root,palette,style,color,replacement)
        self.case.advance(dto,compiled)
        self.assertNotIn(color,self.case.coverage['objects'])
        self.assertIn(replacement,self.case.coverage['objects'])


if __name__=='__main__':unittest.main()
