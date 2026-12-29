"""Recompute the export seal after tampering. Neither the seal nor counts prove content."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

import test_historical_rows as titles
import test_historical_xml as conditions
from crs_tools.changes import native_picture
from crs_tools.exports import partial_baseline, partial_rows, row_contents
from crs_tools.formats.xml_qnames import MD
from crs_tools.workspace import historical_rows


class ContentTests(TestCase):
    def convert(self, kind, value, outputs, *, old=None, original=None, changed=None, template='', suffix='.0'):
        oid = str(uuid4())
        key = oid+suffix
        base = kind+'s/Test'
        path = base+'.xml'
        decl = dict(kind=kind, name='Test', path=path)
        property_xml = f'<TemplateType>{template}</TemplateType>' if template else ''
        xml = (f'<MetaDataObject xmlns="{MD[1:-1]}"><{kind} uuid="{oid}"><Properties><Name>Test</Name>'
               f'{property_xml}</Properties></{kind}></MetaDataObject>').encode()

        def tree(items):
            return {path:xml, **{base+'/Ext/'+p:v for p,v in items.items()}}

        prior = tree(outputs if original is None else original)
        result = tree({**outputs, **(changed or {})})
        files = {p:oid if p == path else key for p in prior}
        inventory = dict(scope='scoped', candidate_set_complete=True, expected=1, emitted=1, missing=0,
                         entries=[dict(uuid=oid, expected_path=path, emitted_path=path, reason=None)])
        modules = sum(p.endswith('.bsl') for p in result)
        count = int(len(result)-1 > modules)
        assets = dict(schema_version=2, scope='scoped', status='complete', candidate_set_complete=True,
                      expected=count, emitted=count, missing=0, opaque=0, opaque_property_count=0,
                      affected_assets=[], reasons={})
        table = dict(table='Config', metadata_root_inventory=inventory, source_assets=assets,
                     module_text_rows=modules, metadata_xml_rows=1, source_asset_rows=count)
        with TemporaryDirectory() as work:
            folder = Path(work)
            for name, raw in result.items():
                target = folder/name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(raw)
            return partial_rows._verify(dict(tables=[table]), folder, {oid:decl}, files,
                                        {oid:b'body',key:value}, prior, {oid:b'body',key:old or value},
                                        {oid}, index=partial_baseline.scan(folder))

    def test_direct_and_compound_resources(self):
        help_stream = b'{5,2,"ru",{#base64:YWJj},"en",{#base64:ZGVm},1,"pic.png",0,{#base64:eHl6}}'
        help_files = {'Help.xml':b'<Help><Page>ru</Page><Page>en</Page></Help>',
                      'Help/ru.html':b'abc','Help/en.html':b'def','Help/_files/pic.png':b'xyz'}
        picture = (f'<ExtPicture xmlns="{native_picture.Q[1:-1]}" xmlns:xr="{native_picture.XR[1:-1]}">'
                   '<Picture><xr:Abs>Picture.png</xr:Abs><xr:LoadTransparent>true</xr:LoadTransparent>'
                   '<xr:TransparentPixel x="1" y="2"/></Picture></ExtPicture>').encode()
        cases = [
            ('CommonModule','Write();'.encode('utf-8-sig'),{'Module.bsl':b'Write();'},{}),
            ('CommonTemplate',b'abc',{'Template.txt':b'abc'},dict(template='TextDocument')),
            ('CommonTemplate',b'{1,{#base64:YWJj}}',{'Template.bin':b'abc'},dict(template='BinaryData')),
            ('XDTOPackage',b'abc',{'Package.bin':b'abc'},{}),
            ('CommonForm',help_stream,help_files,dict(suffix='.1')),
            ('CommonPicture',b'{1,{1,0,1,2},{{#base64:eHl6}}}',
             {'Picture.xml':picture,'Picture/Picture.png':b'xyz'},{}),
        ]
        for kind, raw, files, options in cases:
            with self.subTest(kind=kind,options=options):
                self.assertIsNotNone(self.convert(kind,raw,files,**options))
                for path, data in files.items():
                    forged = (picture.replace(b'x="1"',b'x="3"') if path=='Picture.xml' else
                              data.replace(b'ru',b'xx') if path=='Help.xml' else data+b'!')
                    with self.subTest(path=path), self.assertRaises(ValueError):
                        self.convert(kind,raw,files,changed={path:forged},**options)

    def test_form_scalar_neighbor_and_module(self):
        old = conditions.form()
        raw = conditions.form('Equal','B')
        original = {'Form.xml':conditions.form_xml(),'Form/Module.bsl':b'Module'}
        xml = original['Form.xml'].replace(b'Contains',b'Equal').replace(b'>A<',b'>B<')
        files = {**original,'Form.xml':xml}
        def verify(**changes):
            return self.convert('CommonForm',raw,files,old=old,original=original,changed=changes)
        self.assertIsNotNone(verify())
        for path, data in [('Form.xml',xml.replace(b'>B<',b'>C<')),
                           ('Form.xml',xml.replace(b'>X<',b'>Y<')),('Form/Module.bsl',b'Other')]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                verify(**{path:data})
        self.assertIsNone(row_contents.form_layout(old,conditions.form('Equal','B',opaque='Z'),original['Form.xml']))

    def test_module_membership_is_checked_before_delegating_the_path_change(self):
        bare = {'Form.xml':titles.xml('First')}
        full = {**bare,'Form/Module.bsl':b'Text'}
        for left,right,a,b in [(bare,full,'','Text'),(full,bare,'Text','')]:
            args = dict(old=titles.form('First',a),original=left)
            self.assertIsNone(self.convert('CommonForm',titles.form('First',b),right,**args))
            with self.assertRaises(ValueError):
                self.convert('CommonForm',titles.form('First',a),right,**args)
        with self.assertRaises(ValueError):
            self.convert('CommonForm',titles.form('First','Text'),full,old=titles.form('First'),
                         original=bare,changed={'Form/Module.bsl':b'Other'})

    def test_incomplete_proof_never_authorizes_a_template(self):
        for kind in ('SpreadsheetDocument','DataCompositionSchema'):
            self.assertIsNone(self.convert('CommonTemplate',b'raw',{'Template.xml':b'<Changed/>'},template=kind))
            self.assertEqual(kind == 'DataCompositionSchema',historical_rows.eligible({'id'},{'key'},{'id':{}},{
                'key':dict(codec='Template',owner_id='id',template_type=kind)}))
