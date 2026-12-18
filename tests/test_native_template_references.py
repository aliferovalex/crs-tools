"""Typed references in complete native template XML; user text stays opaque."""
import sys,struct,unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.formats import schema_content as schema
from crs_tools.runtime import resource_limits as limits
from crs_tools.metadata import native_asset_owners

COLOR='11111111-1111-4111-8111-111111111111'
TYPE='22222222-2222-4222-8222-222222222222'
OTHER='33333333-3333-4333-8333-333333333333'
UI='http://v8.1c.ru/8.1/data/ui'


def appearance(body):
    return ('<AppearanceTemplate xmlns="'+schema.APPEARANCE+'" xmlns:xsi="'+schema.XSI+'" xmlns:ui="'+UI+'" '
        'xmlns:xs="http://www.w3.org/2001/XMLSchema">'+body+'</AppearanceTemplate>').encode()


class NativeTemplateReferenceTests(unittest.TestCase):
    def test_appearance_reads_only_typed_native_colors(self):
        body=('<value xsi:type="ui:Color">0:'+COLOR+'</value><value xsi:type="xs:string">0:'+OTHER+'</value>'
            '<Title>0:'+OTHER+'</Title><color>0:'+OTHER+'</color>')
        self.assertEqual(schema.references(appearance(body),appearance=True),{COLOR})
        self.assertEqual(schema.references(appearance(body).replace(UI.encode(),b'urn:other'),appearance=True),set())

    def test_appearance_symbolic_style_names_bind_only_through_real_owners(self):
        raw=appearance('<value xsi:type="ui:Color">style:Accent</value><value xsi:type="ui:Font" ref="style:Font"/>'
            '<value xsi:type="ui:Border" ref="0:'+OTHER+'"/><value xsi:type="xs:string">style:Other</value>')
        raw=raw.replace(b'xmlns:xs=',b'xmlns:style="http://v8.1c.ru/8.1/data/ui/style" xmlns:xs=')
        self.assertEqual(schema.references(raw,appearance=True,styles={'Accent':COLOR,'Font':TYPE}),{COLOR,TYPE,OTHER})
        self.assertEqual(schema.references(raw,appearance=True),{OTHER})

    def test_deleted_style_name_is_detectable_and_a_current_replacement_wins(self):
        old={COLOR:dict(kind='StyleItem',name='Accent',object_id=COLOR)}
        self.assertEqual(native_asset_owners.style_reference_owners(old,{}, {COLOR}),old)
        replacement={OTHER:dict(kind='StyleItem',name='Accent',object_id=OTHER)}
        self.assertEqual(native_asset_owners.style_reference_owners(old,replacement,{COLOR}),replacement)

    def test_schema_reader_covers_main_settings_and_layout_documents(self):
        main=('<Schema xmlns:v="'+schema.CORE+'"><v:TypeId>'+TYPE+'</v:TypeId><Text>'+OTHER+'</Text></Schema>').encode()
        settings=('<settings xmlns:xsi="'+schema.XSI+'" xmlns:ui="'+UI+'"><value xsi:type="ui:Color">0:'+COLOR+'</value></settings>').encode()
        layout=b'<layout/>';raw=struct.pack('<IIQQ',0,1,len(main),len(settings))+main+settings+layout
        self.assertEqual(schema.references(raw),{TYPE,COLOR})
        with self.assertRaises(ValueError):schema.references(raw+b'unparsed tail')

    def test_wrong_root_dtd_and_unbound_qnames_are_refused(self):
        with self.assertRaisesRegex(ValueError,'appearance root'):schema.references(b'<Other/>',appearance=True)
        with self.assertRaisesRegex(ValueError,'DTD'):schema.references(b'<!DOCTYPE AppearanceTemplate>'+appearance(''),appearance=True)
        with self.assertRaisesRegex(ValueError,'Unbound schema QName'):
            schema.references(appearance('<value xsi:type="missing:Color">0:'+COLOR+'</value>'),appearance=True)

    def test_profile_limits_apply_to_the_xml_record_and_document_count(self):
        raw=appearance('<value xsi:type="ui:Color">0:'+COLOR+'</value>')
        with limits.scope(dict(export_file_bytes=len(raw)-1)):
            with self.assertRaisesRegex(ValueError,'size limit'):schema.references(raw,appearance=True)
        with limits.scope(dict(export_file_bytes=len(raw))):self.assertEqual(schema.references(raw,appearance=True),{COLOR})
        parts=[b'<schema/>',b'<settings/>',b'<settings/>',b'<layout/>']
        framed=struct.pack('<IIQQQ',0,2,*map(len,parts[:-1]))+b''.join(parts)
        with limits.scope(dict(record_bytes=len(framed)-1)):
            with self.assertRaisesRegex(ValueError,'stream size'):schema.unpack(framed)
        with limits.scope(dict(export_files=1)):
            with self.assertRaisesRegex(ValueError,'stream header'):schema.unpack(framed)
        with limits.scope(dict(record_bytes=len(framed),export_files=2)):self.assertEqual(schema.unpack(framed),parts)


if __name__=='__main__':unittest.main()
