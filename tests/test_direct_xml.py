"""Scope and evidence checks for direct XML preparation, without a repository."""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from uuid import UUID

from crs_tools.build import direct_xml as direct
from crs_tools.compiler import ibcmd_runtime
from crs_tools.build import row_audit
from crs_tools.formats import native_metadata as native
from crs_tools.formats.xml_qnames import MD


def declaration(kind, properties, name='Sample'):
    return (f'<MetaDataObject xmlns="{MD[1:-1]}"><{kind}>'
            f'<Properties><Name>{name}</Name>{properties}</Properties>'
            f'</{kind}></MetaDataObject>').encode()


def form(field='', bar='', attribute='', extra=''):
    return (f'<Form xmlns="http://v8.1c.ru/8.3/xcf/logform">{extra}'
            f'<AutoCommandBar name="Bar" id="-1">\n{bar}</AutoCommandBar>'
            '<ChildItems><SpreadSheetDocumentField name="Table" id="1">'
            f'{field}</SpreadSheetDocumentField></ChildItems>'
            f'<Attributes><Attribute name="Value" id="1">{attribute}</Attribute></Attributes>'
            '</Form>').encode()


class DirectPropertyTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_constant_fill_checking_with_real_row_compiler(self):
        if ibcmd_runtime.require(os.environ['CRS_IBCMD_TEST_EXE']) != '0.0.14-alpha':
            self.skipTest('Direct Config row compilation requires the tested preview')
        oid = '58ca0989-ef10-44c1-a6d1-6f441d04c0f1'
        root = 'b7be9a00-5420-4b3b-b08c-44d178c5bbb2'
        wrapper = (f'<MetaDataObject xmlns="{MD[1:-1]}" version="2.20" '
                   'xmlns:v8="http://v8.1c.ru/8.1/data/core" xmlns:xs="http://www.w3.org/2001/XMLSchema">')
        config = (wrapper+f'<Configuration uuid="{root}"><Properties><Name>Config</Name>'
                  '<CompatibilityMode>Version8_3_27</CompatibilityMode></Properties>'
                  '<ChildObjects><Constant>Example</Constant></ChildObjects></Configuration></MetaDataObject>')
        info = ''.join(f'<xr:GeneratedType name="Constant{kind}.Example" category="{kind}">'
                       f'<xr:TypeId>{UUID(int=i)}</xr:TypeId><xr:ValueId>{UUID(int=i+3)}</xr:ValueId>'
                       '</xr:GeneratedType>' for i, kind in enumerate(('Manager','ValueManager','ValueKey'), 1))
        source = (wrapper+f'<Constant uuid="{oid}">'
                  f'<InternalInfo xmlns:xr="http://v8.1c.ru/8.3/xcf/readable">{info}</InternalInfo>'
                  '<Properties><Name>Example</Name>'
                  '<Type><v8:Type>xs:boolean</v8:Type></Type><FillChecking>ShowError</FillChecking>'
                  '</Properties></Constant></MetaDataObject>')
        request = dict(compiler=dict(backend='ibcmd', executable=os.environ['CRS_IBCMD_TEST_EXE']))
        definition = dict(kind='Constant', name='Example', path='Constants/Example.xml')

        def compile_xml(raw, prior):
            with direct.Driver(request, base_free=True) as driver:
                return direct._compile(driver, dict(root_id=root), definition,
                                       {'Configuration.xml':config.encode(), definition['path']:raw},
                                       {oid:prior}, oid, '8.3.27.1936')

        before = compile_xml(source.replace('ShowError', 'DontCheck').encode(), b'{}')
        after = compile_xml(source.encode(), before)
        self.assertNotEqual(before, after)
        self.assertIn(oid.encode(), after)
        self.assertEqual(after, compile_xml(source.encode(), after))

    def test_only_supported_declaration_edits(self):
        for kind, prop in [('Constant', 'FillChecking'), ('Constant', 'Explanation'),
                           ('CommonForm', 'IncludeHelpInContents'), ('CommonForm', 'UseStandardCommands')]:
            with self.subTest(kind=kind, prop=prop):
                original = declaration(kind, '')
                value = f'<{prop}>value</{prop}>'
                self.assertTrue(direct.supports(kind, original, declaration(kind, value)))
                for edited in (declaration(kind, value, 'Other'), declaration(kind, value+'<Type/>'),
                               declaration(kind, '<Comment>other</Comment>'), original):
                    self.assertFalse(direct.supports(kind, original, edited))
                with self.assertRaisesRegex(ValueError, 'Duplicate'):
                    direct.supports(kind, original, declaration(kind, value+value))

    def test_layout_properties_are_scoped_to_their_elements(self):
        original = form()
        for prop in ['Width', 'VerticalScrollBar', 'HorizontalScrollBar', 'TitleLocation', 'Visible']:
            with self.subTest(prop=prop):
                field = f'<{prop}>value</{prop}>'
                self.assertTrue(direct.supports('Form', original, form(field)))
                self.assertFalse(direct.supports('Form', original, form(field, attribute=field)))
                self.assertFalse(direct.supports('Form', original, form(field).replace(b'id="1"', b'id="2"')))
        self.assertTrue(direct.supports('Form', form(bar='<Autofill>false</Autofill>'), original))
        self.assertTrue(direct.supports('Form', original, form(attribute='<Title><item/></Title>')))
        self.assertFalse(direct.supports('Form', original, form(extra='<AutoTitle>false</AutoTitle>')))
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            direct.supports('Form', original, b'<!DOCTYPE Form>'+original)

    def test_root_cannot_register_a_different_owner(self):
        oid = '58ca0989-ef10-44c1-a6d1-6f441d04c0f1'
        def xml(names):
            entries = ''.join(f'<Constant>{name}</Constant>' for name in names)
            return (f'<MetaDataObject xmlns="{MD[1:-1]}" version="2.20">'
                    f'<Configuration uuid="{oid}"><Properties><Name>Config</Name></Properties>'
                    f'<ChildObjects>{entries}</ChildObjects></Configuration></MetaDataObject>').encode()
        owner = dict(kind='Constant', name='Example')
        for names in (['Other'], ['Example', 'Example']):
            with self.assertRaisesRegex(ValueError, 'registration'):
                row_audit.restricted_root(xml(names), oid, [owner])
        self.assertNotIn(b'Other', row_audit.restricted_root(xml(['Other', 'Example']), oid, [owner]))


class DirectRowTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name).resolve()
        self.rows = self.work/'native'
        self.rows.mkdir()
        self.report = dict(root=str(self.work/'input'), rows=str(self.work/'stored'),
                           failures=0, failure_reasons={}, produced_rows=2)
        self.manifest = self.work/'rows.tsv'
        self.header = 'file_name\tfamily\tbytes\tblob_sha256\tplain_sha256\n'
        self.lines = []
        for name in ('example', 'example.0'):
            raw = name.encode()
            packed = native.compress(raw)
            (self.rows/(name+'__part0.bin')).write_bytes(packed)
            self.lines.append(f'{name}\ttest\t{len(packed)}\t{hashlib.sha256(packed).hexdigest()}'
                              f'\t{hashlib.sha256(raw).hexdigest()}\n')
        self.manifest.write_bytes((self.header+''.join(self.lines)).encode())

    def read(self, **overrides):
        return row_audit.read_row(self.work, {**self.report, **overrides}, 'example.0')

    def test_selects_only_requested_row_and_verifies_entire_inventory(self):
        self.assertEqual(self.read(), b'example.0')
        for changes in (dict(failures=1), dict(failure_reasons={'invalid':1}),
                        dict(produced_rows=3), dict(root='other'), dict(rows='other')):
            with self.assertRaises(ValueError):
                self.read(**changes)
        with self.assertRaises(ValueError):
            row_audit.read_row(self.work, self.report, 'missing')
        (self.rows/'extra').write_bytes(b'')
        with self.assertRaises(ValueError):
            self.read()

    def test_bad_manifest_or_damaged_unselected_record(self):
        first, second = self.lines
        for line in (second, first.replace('example', '../example'), first.split('\t')[0],
                     first.rsplit('\t', 1)[0]+'\tinvalid\n'):
            self.manifest.write_bytes((self.header+line+second).encode())
            with self.assertRaises(ValueError):
                self.read()
        self.manifest.write_bytes((self.header+first+second).encode())
        path = self.rows/'example__part0.bin'
        path.write_bytes(b'\xff'*path.stat().st_size)
        with self.assertRaises(ValueError):
            self.read()
