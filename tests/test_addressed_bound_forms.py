"""Compile a whole owner and its bound managed form from historical lab data."""
import base64
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import uuid
from unittest import mock
from xml.etree import ElementTree as ET
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.repository import metadata_context
from crs_tools.formats import native_metadata as native
from crs_tools.metadata.forms import native_form_reader
from crs_tools.metadata import native_object_reader
from crs_tools.changes import object_bootstrap
from crs_tools.build import object_commit
from crs_tools.changes import object_resources
from crs_tools.changes import packet_builder
from crs_tools.cache import repository_cache
from crs_tools.formats import xml_namespaces
from test_partial_structure_preparation import packet_objects
from test_repository_cache import context as encode_context, snapshot


FIXTURES=Path(__file__).with_name('fixtures')
FORM='{http://v8.1c.ru/8.3/xcf/logform}'
MD='{'+xml_namespaces.MD+'}'


class Fixture:
    def __init__(self,work,number):
        source=json.loads((FIXTURES/'native_addressed_bound_forms.json').read_text(encoding='utf-8'))
        data=json.loads(zlib.decompress(base64.b64decode(source['zlib'])))[str(number)]
        _,_,self.objects=repository_cache.inventory(data['context'])
        cf=work/'native.cf'
        cf.write_bytes(base64.b64decode(data['source_cf']))
        self.image=cf_records.read_cf(cf)
        ids={native.val(docs[0][9]):key for key,docs in self.objects.items()}
        self.catalog=ids['CRSAPI_TestCatalog']
        self.form=ids['CRSAPI_TestCatalogForm']
        self.stream=self.form+'.0'
        self.working=work/'submitted';self.working.mkdir()
        header=self.objects[self.catalog][0]
        # Historical per-object headers omit the catalog collection section.
        # Reconstruct the coherent graph from the historic CF and child headers.
        body=native.Parser(self.image[self.catalog].decode('utf-8-sig')).documents()
        groups=native_object_reader.stored_collections(body,'Catalog')
        stored={(oid,cls) for cls,ids in groups.items() for oid in ids}
        described={(oid,native.val(docs[0][2])) for oid,docs in self.objects.items()
                   if native.val(docs[0][3])==self.catalog}
        if stored!=described:raise ValueError('Historical catalog children differ from the fixture CF')
        header[12]=metadata_context.children_row(groups)
        self.platform='8.5.1.1529'
        self.source=dict(context=encode_context(self.objects),snapshots=[],repository_id=str(uuid.uuid4()),
                         repository_version=str(uuid.uuid4()),repository='fixture',
                         description=dict(id=self.catalog,class_id=native.val(header[2]),parent_id=native.val(header[3]),
                                          name=native.val(header[9]),version=int(native.val(header[5])),deleted=False))
        self.request=dict(sources=self.source,object_id=self.catalog,expected_version=int(native.val(header[5])),
                          platform=self.platform,executable=os.environ['CRS_IBCMD_TEST_EXE'],directory=str(self.working))
        view=object_bootstrap.Context(self.request,self.catalog,None,None,work/'view',self.fetch)
        view.declaration(self.catalog)
        object_resources.read_source(view,self.form,{self.stream})
        for path,row in view.data['files'].items():
            if row['owner_ids'][0] not in {self.catalog,self.form}:continue
            target=self.working/path;target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes((view.frozen/path).read_bytes())
        self.declaration=self.working/view.data['objects'][self.catalog]['definition']['path']
        self.layout=view.data['objects'][self.form]['definition']['path'][:-4]+'/Ext/Form.xml'

    def fetch(self,ids,streams):
        snapshots={key:snapshot(key,self.objects[key],self.image[key],
            {row['name']:self.image[row['name']] for row in streams if row['owner_id']==key}) for key in ids}
        return dict(self.source,platform=self.platform,snapshots=snapshots)

    def change(self,control_path):
        text=self.declaration.read_text(encoding='utf-8-sig')
        tree,scope=xml_namespaces.parse(text)
        example=json.loads((FIXTURES/'compiled_attribute_types.json').read_text(encoding='utf-8'))
        source=json.loads(zlib.decompress(base64.b64decode(example['zlib'])))['stages']['before']['owner_xml']
        attr=copy.deepcopy(ET.fromstring(source).find('.//'+MD+'Attribute'))
        identity=str(uuid.uuid4())
        attr.set('uuid',identity)
        attr.find(MD+'Properties/'+MD+'Name').text='AdditionalField'
        children=tree[0].find(MD+'ChildObjects')
        children.insert(0,attr)
        tree.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
        self.declaration.write_text(xml_namespaces.render(tree,text,scope),encoding='utf-8')
        layout=self.working/self.layout
        text=layout.read_text(encoding='utf-8-sig')
        tree,scope=xml_namespaces.parse(text)
        # Include the form defaults emitted by the complete stock XML export.
        for position, (name, value) in enumerate((('WindowOpeningMode','DontBlock'),('Group','Vertical'))):
            if tree.find(FORM+name) is None:
                node=ET.Element(FORM+name);node.text=value;tree.insert(position,node)
        element=next(node for node in tree.iter() if node.findtext(FORM+'DataPath')==control_path)
        old=element.get('name')
        element.set('name',old+'Edited')
        if element.tag==FORM+'Table':
            for position, (name, value) in enumerate((('RowSelectionMode','Cell'),('UseAlternationRowColorBWA','false'))):
                if element.find(FORM+name) is None:
                    node=ET.Element(FORM+name);node.text=value;element.insert(position,node)
        for node in tree.iter(FORM+'AdditionSource'):
            item=node.find(FORM+'Item')
            if item is not None and item.text==old:item.text=old+'Edited'
        layout.write_text(xml_namespaces.render(tree,text,scope),encoding='utf-8')
        return identity


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class AddressedBoundFormTests(unittest.TestCase):
    def test_retained_form_donor_keeps_nested_native_owner(self):
        from crs_tools.changes import module_commit

        with tempfile.TemporaryDirectory() as work:
            work=Path(work)
            fixture=Fixture(work,43)
            oid,stream=fixture.form,fixture.stream
            base=work/'native.cf'
            row=fixture.objects[oid][0]
            help_name=oid+'.1'
            help_version=str(uuid.uuid4())
            self.assertNotIn(help_name,{native.val(value) for value in row[11][1::2]})
            row[11]=[native.atom(int(native.val(row[11][0]))+1),*row[11][1:],
                     native.atom(help_name,True),native.atom(help_version)]
            root=str(cf_records.root_identity(fixture.image['root']))
            metadata={key:fixture.objects[key][0] for key in (oid,fixture.catalog,root)}
            descriptions={key:dict(class_id=native.val(header[2]),parent_id=native.val(header[3]),name=native.val(header[9]))
                          for key,header in metadata.items()}
            snapshots=[snapshot(key,fixture.objects[key],fixture.image[key],{stream:fixture.image[stream]} if key==oid else {})
                       for key in metadata]
            source={key:fixture.source[key] for key in ('repository_id','repository_version','repository')}
            source.update(snapshots=snapshots,descriptions=descriptions,context_unavailable=False,
                          description=dict(descriptions[oid],id=oid,version=int(native.val(row[5])),deleted=False))
            target=work/'only-form'
            layout=target/fixture.layout
            layout.parent.mkdir(parents=True)
            layout.write_bytes((fixture.working/fixture.layout).read_bytes())
            module=layout.with_suffix('')/'Module.bsl'
            module.parent.mkdir()
            old=fixture.image[stream]
            original=native.val(native_form_reader.bundle(old)[2]).encode('utf-8')
            module.write_bytes(original+b'\r\n// retained nested form\r\n')
            options=dict(backend='ibcmd',executable=fixture.request['executable'],base_cf=str(base))
            with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                updated=module_commit.edit_embedded_form(compiler,stream,str(module.relative_to(target)).replace('\\','/'),
                    old,old,original,module.read_bytes(),fixture.platform)
            donor=work/'donor.cf'
            foreign_root=native.text_bytes([[native.atom(2),native.atom(str(uuid.uuid4()))]])
            cf_records.replace_records(base,donor,{stream:updated,'root':foreign_root})
            request=dict(fixture.request,object_id=oid,expected_version=source['description']['version'],sources=source,
                         directory=str(target),form_cf=str(donor),_scoped_form_donor=True)
            with mock.patch.object(object_bootstrap.Context,'__init__',side_effect=AssertionError('Full graph requested')):
                dto=object_commit.prepare(request)
            self.assertEqual(dto['changed_ids'],[oid])
            self.assertEqual(dto['verification'][0]['parent_id'],fixture.catalog)
            self.assertEqual(packet_objects(dto)[oid][1:],(fixture.image[oid],{stream:updated}))
            self.assertIn(dict(object_id=oid,name=help_name,version=uuid.UUID(help_version).bytes_le.hex()+'00000000',
                               action=0),dto['externals'])

    def test_existing_form_combines_with_inline_metadata_creation(self):
        for number,path in ((29,'Object.CRSAPI_DocumentReference'),(43,'Object.CRSAPI_Rows')):
            with self.subTest(version=number), tempfile.TemporaryDirectory() as work:
                fixture=Fixture(Path(work),number)
                added=fixture.change(path)
                with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('No complete source CF')), \
                        mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
                    dto=object_commit.prepare(fixture.request,fetcher=fixture.fetch)
                assemble.assert_called_once()
                self.assertEqual(set(dto['changed_ids']),{fixture.catalog,fixture.form})
                self.assertFalse(dto['new_ids'] or dto['removed_ids'])
                self.assertEqual([row['name'] for row in dto['externals'] if row['action']==1],[fixture.stream])
                self.assertIn(added,next(row for row in dto['verification'] if row['id']==fixture.catalog)['features'])
                sent=packet_objects(dto)
                self.assertEqual(sent[fixture.form][1],fixture.image[fixture.form])
                self.assertEqual(native.val(native_form_reader.bundle(sent[fixture.form][2][fixture.stream])[2]),
                                 native.val(native_form_reader.bundle(fixture.image[fixture.stream])[2]))
