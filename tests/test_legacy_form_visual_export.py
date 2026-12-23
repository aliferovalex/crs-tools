"""Verify whole legacy form export and subsequent package preparation."""

import base64
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
import unittest
import uuid
from xml.etree import ElementTree as ET
import zlib

from crs_tools.metadata import compiled_graph
from crs_tools.exports.calculation_form_export import rows as native_rows
from crs_tools.exports import export_coverage
from crs_tools.compiler import form_visual_settings as charts
from crs_tools.changes import form_conditional_appearance as conditional
from crs_tools.changes import form_layout_properties
from crs_tools.compiler import form_standard_pictures as pictures
from crs_tools.formats.native_metadata import splice
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.exports import legacy_form_visual_export as legacy
from crs_tools.exports import module_asset_export
from crs_tools.metadata.forms import native_form_reader as forms
from crs_tools.formats import native_metadata as native
from crs_tools.build import object_commit
from crs_tools.workspace import partial_workspace
from crs_tools.exports import partial_baseline
from crs_tools.build import partial_compilation
from crs_tools.build import partial_preparation
from crs_tools.workspace import repository_baseline
from crs_tools.cache import repository_cache
from crs_tools.exports import object_xml_changes
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
from crs_tools.formats import xml_qnames

import test_configuration_commit as complete_tests
from test_partial_structure_preparation import packet_objects
from test_repository_cache import context, snapshot


FIXTURE = Path(__file__).with_name('fixtures')/'native_legacy_form_fields.json'
TABLE_FIXTURE = FIXTURE.with_name('native_legacy_form_table.json')
TABLE59_FIXTURE = FIXTURE.with_name('native_legacy_form_table59.json')
GROUP_FIXTURE = FIXTURE.with_name('native_legacy_form_groups.json')
TABLE70_VISIBILITY_FIXTURE = FIXTURE.with_name('native_legacy_form_table70.json')
TABLE_SEARCH6_FIXTURE = FIXTURE.with_name('native_legacy_form_table_search6.json')
EXE = os.environ.get('CRS_IBCMD_TEST_EXE')


def fixture(path=FIXTURE):
    witness = json.loads(path.read_text(encoding='utf-8'))
    data = json.loads(zlib.decompress(base64.b64decode(witness['zlib'])))
    records = {key:base64.b64decode(raw) for key,raw in data['records'].items()}
    return data,records


def add_form_parameter_and_command(raw):
    sections = (b'\t<Commands>\n\t\t<Command name="ExtraCommand" id="1"/>\n\t</Commands>\n'
                b'\t<Parameters>\n\t\t<Parameter name="ExtraParameter">\n\t\t\t<Type>\n'
                b'\t\t\t\t<v8:Type>xs:boolean</v8:Type>\n\t\t\t</Type>\n\t\t</Parameter>\n\t</Parameters>\n')
    return re.sub(rb'</(?:\w+:)?Form>',lambda match:sections+match[0],raw,count=1)


def conditional_form(raw, selection, *, boolean=None):
    """Provide one witnessed typed rule and its two-segment binding."""
    operand = ('<comparisonType>Filled</comparisonType>' if boolean is None else
               '<comparisonType>Equal</comparisonType><right xsi:type="xs:boolean">'+boolean+'</right>')
    data = (f'<Settings xmlns="{conditional.SETTINGS[1:-1]}" xmlns:core="{conditional.CORE}" '
            f'xmlns:xsi="{xml_qnames.XSI[1:-1]}" xmlns:xs="{xml_qnames.XSD}">'
            f'<conditionalAppearance><item><selection><item><field>{selection}</field></item></selection>'
            '<filter><item xsi:type="FilterItemComparison"><left xsi:type="core:Field">Options.Count</left>'
            f'{operand}</item></filter>'
            '<appearance><core:item xsi:type="SettingsParameterValue"><core:parameter>Visible</core:parameter>'
            '<core:value xsi:type="xs:boolean">true</core:value></core:item></appearance></item>'
            '</conditionalAppearance></Settings>').encode()
    body = forms.bundle(raw)
    attrs = body[3]
    count = len(forms.attribute_entries(body))
    owner = [native.atom(1),[native.atom(1)]]
    field = [native.atom(2),[native.atom(1)],[native.atom(2)]]
    payload = native.Parser('{#base64:'+base64.b64encode(data).decode()+'}').documents()[0]
    attrs[2+count:] = [native.atom(0),native.atom(1),native.atom('Options.Count',True),
                       native.atom('Options.Count',True),field,owner,payload]
    return native.text_bytes([body])


def form_with_legacy_column_group(raw):
    """Wrap the fixture's single column in a measured revision 4 group."""
    header = ('{22,{900,02023637-7868-4a5f-8576-835a76e0c9ba},0,0,1,{0,{0,{"B",1},0}},2,'
              '"CRSColumnGroup",{1,1,{"ru","Original column group"}},{1,0},0,1,0,0,0,2,2,'
              '{4,4,{0},4},{8,3,0,1,100},{0,0,0},1,'
              '{4,2,1,1,3,{4,0,{0},"",-1,-1,1,0,""},{4,4,{0},4},{0},{"Pattern"},"",{1,0},0,1,2,2},1}')
    trailer = ('{1,0,1,{12,{901,02023637-7868-4a5f-8576-835a76e0c9ba},0,0,0,0,'
               '"CRSColumnGroupExtendedTooltip",{1,0},{1,0},1,0,0,2,2,{4,4,{0},4},{8,3,0,1,100},{0,0,0},'
               '1,{5,0,0,3,0,{0,1,0},{4,4,{0},4},{4,4,{0},4},{3,0,{0},0,1,0,'
               '48312c09-257f-4b29-b280-284dd89efc1e}},0,1,2,{1,{1,0},0},0,0,1,0,0,1,0,3,3,0,0},0,3,3,0}')
    body = forms.bundle(raw)
    table, = (row for cls,row in form_layout_properties.control_rows(body[1]) if cls==legacy.TABLE_CLASS)
    _,_,_,end,tail = form_layout_properties.table_bounds(table)
    children = table[end+7:tail]
    assert len(children)==2
    group = [*native.Parser(header).documents()[0],*children,*native.Parser(trailer).documents()[0]]
    table[end+7:tail] = [native.atom(legacy.GROUP_CLASS),group]
    return native.text_bytes([body])


def form_with_legacy_label(raw):
    """Insert a revision 12 label with its native menu and tooltip records."""
    menu = ('{22,{901,02023637-7868-4a5f-8576-835a76e0c9ba},0,0,0,8,"CRSLabelContextMenu",{1,0},'
            '{1,0},0,1,0,0,0,2,2,{4,4,{0},4},{8,3,0,1,100},{0,0,0},1,{1,1},0,1,0,0,0,3,3,0}')
    tooltip = ('{12,{902,02023637-7868-4a5f-8576-835a76e0c9ba},0,0,0,0,"CRSLabelExtendedTooltip",'
               '{1,0},{1,0},1,0,0,2,2,{4,4,{0},4},{8,3,0,1,100},{0,0,0},1,'
               '{5,0,0,3,0,{0,1,0},{4,4,{0},4},{4,4,{0},4},{3,0,{0},0,1,0,'
               '48312c09-257f-4b29-b280-284dd89efc1e}},0,1,2,{1,{1,0},0},0,0,1,0,0,1,0,3,3,0,0}')
    title = '{1,1,{"ru","Original decoration"}}'
    label = ('{12,{900,02023637-7868-4a5f-8576-835a76e0c9ba},0,0,1,{0,{0,{"B",1},0}},0,'
             '"CRSLabel",'+title+',{1,0},1,32,0,2,2,{4,4,{0},4},{8,3,0,1,100},{0,0,0},1,'
             '{5,0,1,3,0,{0,1,0},{4,4,{0},4},{4,4,{0},4},{3,0,{0},0,1,0,'
             '48312c09-257f-4b29-b280-284dd89efc1e}},1,'+menu+',1,2,{1,'+title+',0},0,1,'
             +tooltip+',1,0,0,1,0,3,3,0,0}')
    body = forms.bundle(raw)
    visual = body[1]
    revision = '{'+native.render(visual[0])+',0}'
    marker, = (index for index in range(len(visual)-20,len(visual)) if native.render(visual[index])==revision)
    end = marker-23
    controls = legacy.layout_items(visual,end)
    assert controls
    visual[end-len(controls)-1:end] = [native.atom(len(controls)//2+1),*controls,
        native.atom(legacy.DECORATION_CLASS),native.Parser(label).documents()[0]]
    return native.text_bytes([body])


def form_with_input_option(raw, slot, code):
    body = forms.bundle(raw)
    field, = (row for _,row in form_layout_properties.control_rows(body[1],classes=(legacy.FIELD_CLASS,))
              if native.val(row[6+int(native.val(row[4]))])=='КоличествоДней')
    options = field[39+int(native.val(field[4]))]
    assert native.val(options[0])=='38'
    options[slot] = native.atom(code)
    return native.text_bytes([body])


def form_with_group_and_progress(raw):
    body = forms.bundle(raw)
    group = next(row for _,row in form_layout_properties.control_rows(body[1],classes=(legacy.GROUP_CLASS,))
                 if native.val(row[6+int(native.val(row[4]))])=='ГруппаКоличествоДней')
    options = group[20+int(native.val(group[4]))]
    assert len(options)==42 and native.val(options[0])=='38'
    options[0] = native.atom(35)
    options[4] = native.atom(1)
    del options[39:]
    field, = (row for _,row in form_layout_properties.control_rows(body[1],classes=(legacy.FIELD_CLASS,))
              if native.val(row[6+int(native.val(row[4]))])=='КоличествоДней')
    extra = int(native.val(field[4]))
    field[5+extra] = native.atom(9)
    field[39+extra] = native.Parser('{4,32,1,1,0,0,100,0,1,1,{4,4,{0},4},1,0,0,1,0}').documents()[0]
    field[40+extra] = native.Parser('{0,1,0}').documents()[0]
    field[43+extra] = native.atom(0)
    return native.text_bytes([body])


def form_with_card_and_scale(raw, *, scale, color):
    body = forms.bundle(raw)
    visual = body[1]
    buttons = {legacy.control_identity(row,5+int(native.val(row[3])))[1]:row
               for _,row in form_layout_properties.control_rows(visual,classes=(legacy.BUTTON_CLASS,))}
    button = buttons.get('CRSCard')
    if button is None:
        button = deepcopy(buttons['ФормаЗаписатьИЗакрыть'])
        extra = int(native.val(button[3]))
        button[1][0] = native.atom(900)
        button[5+extra] = native.atom('CRSCard',True)
        tooltip = button[32+extra]
        tooltip[1][0] = native.atom(901)
        tooltip[6] = native.atom('CRSCardExtendedTooltip',True)
        marker, = (index for index in range(len(visual)-20,len(visual)) if native.render(visual[index])=='{59,0}')
        end = marker-23
        controls = legacy.layout_items(visual,end)
        assert controls
        visual[end-len(controls)-1:end] = [native.atom(len(controls)//2+1),*controls,
            native.atom(legacy.BUTTON_CLASS),button]
    extra = int(native.val(button[3]))
    button[19+extra] = native.Parser('{4,4,{'+str(color)+'},5}').documents()[0]
    button[52+extra] = native.atom(1)
    button[55+extra] = native.atom(3)
    body[1][-1] = native.atom(scale)
    return native.text_bytes([body])


def form_with_table_options(raw, *, cell, mobile):
    body = forms.bundle(raw)
    table, = (row for _,row in form_layout_properties.control_rows(body[1],classes=(legacy.TABLE_CLASS,)))
    revision,_,_,end,tail = form_layout_properties.table_bounds(table)
    assert revision=='73'
    commands = table[end+1]
    if not any(native.val(node)==legacy.EDIT_LIST_COMMAND for node in commands[1:]):
        commands.append(native.atom(legacy.EDIT_LIST_COMMAND))
        commands[0] = native.atom(len(commands)-1)
    table[tail+53] = native.atom(mobile)
    table[tail+60] = native.atom(cell)
    return native.text_bytes([body])


def form_with_planner_field(raw, *, hyperlink):
    body = forms.bundle(raw)
    field, = (row for _,row in form_layout_properties.control_rows(body[1],classes=(legacy.FIELD_CLASS,))
              if native.val(row[6+int(native.val(row[4]))])=='КоличествоДней')
    extra = int(native.val(field[4]))
    field[5+extra] = native.atom(19)
    field[7+extra] = native.atom(0)
    field[39+extra] = native.Parser('{1,80,14,1,1,0,0,{0,1,0},0,'+str(hyperlink)+',0}').documents()[0]
    field[40+extra] = native.Parser('{0,1,0}').documents()[0]
    return native.text_bytes([body])


@unittest.skipUnless(EXE,'Real compiler not selected')
class LegacyFormVisualExportTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix='legacy-form-test-')
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.data,self.records = fixture()
        self.source = self.work/'native.cf'
        cf_records.write_cf(self.source,self.records)
        self.platform = self.data['platform']
        self.form,self.sample = next((oid,row) for oid,row in self.data['expected'].items() if 'ОбщиеНастройки' in row['path'])
        self.call,self.call_sample = next((oid,row) for oid,row in self.data['expected'].items() if oid!=self.form)

    def export(self, *, partial, indexed=False, forms_only=False):
        output = self.work/('partial-export' if partial else 'selected-export' if forms_only else 'whole-export')
        options = dict(compiler=dict(backend='ibcmd',executable=EXE))
        with ibcmd_backend.Compiler(options,base_free=True) as backend:
            if forms_only:
                from crs_tools.exports.cf_projection import selected_export
                selected = {oid+'.0' for oid in self.data['expected']}
                report, missing = selected_export(backend, self.source, output, self.platform,
                    self.records['root'], self.records.keys(), selected, allow_partial=partial, indexed=indexed)
                if missing:
                    self.assertFalse(report['ok'])
                    self.assertFalse((output/'Configuration.xml').exists())
            else:
                report = backend.export_configuration(self.source,output,self.platform,allow_partial=partial,indexed=indexed)
        return output,report

    def test_partial_export_recovers_whole_xml_and_keeps_native_versions_and_modules(self):
        checksum = repository_cache.digest(self.source.read_bytes())
        output,report = self.export(partial=True,indexed=True,forms_only=True)
        self.assertEqual(repository_cache.digest(self.source.read_bytes()),checksum)
        path = self.sample['path']
        actual = (output/path).read_bytes()
        self.assertTrue(xml_compare.file_equal(path,self.sample['xml'].encode(),actual))
        rows = {row['logical_key']:row for row in report['export']['storage']['entries']}
        self.assertEqual(rows[self.form+'.0']['disposition'],'supported')
        self.assertEqual(rows[self.call+'.0']['disposition'],'supported')
        call_path = self.call_sample['path']
        call_xml = (output/call_path).read_bytes()
        self.assertTrue(xml_compare.file_equal(call_path,self.call_sample['xml'].encode(),call_xml))
        module = call_path.removesuffix('.xml')+'/Module.bsl'
        original_bsl = export_coverage._form_module(self.records[self.call+'.0']).encode('utf-8')
        self.assertTrue(xml_compare.file_equal(module,original_bsl,(output/module).read_bytes()))
        index = (output/module_asset_export.INDEX).read_text(encoding='utf-8')
        self.assertIn('base\t'+checksum+'\n',index)
        self.assertIn(repository_cache.digest(actual)+'\t'+self.form+'.0\t',index)
        self.assertIn(repository_cache.digest(call_xml)+'\t'+self.call+'.0\t',index)
        versions = repository_cache.versions(self.records['versions'])
        for key in (self.call, self.call+'.0', self.form, self.form+'.0'):
            self.assertIn('version\t'+key+'\t'+uuid.UUID(versions[key]).bytes_le.hex()+'00000000\n',index)
        self.assertIn(repository_cache.digest((output/module).read_bytes())+'\t'+self.call+'.0\t',index)
        count = report['export']['files_written']
        selected = {self.call+'.0',self.form+'.0'}
        isolated = self.work/'isolated'
        shutil.copytree(output,isolated,ignore=shutil.ignore_patterns('.ibcmd'))
        for issue in ('owner', 'duplicate', 'extra'):
            altered = deepcopy(rows)
            if issue == 'owner':
                altered[self.call]['outputs'],altered[self.form]['outputs'] = (
                    altered[self.form]['outputs'],altered[self.call]['outputs'])
            elif issue == 'duplicate':
                altered[self.form+'.0']['outputs'].append(module)
            else:
                (isolated/'Unreported.xml').write_bytes(b'<extra/>')
            with self.subTest(issue=issue), self.assertRaisesRegex(ValueError, 'identity|ownership|inventory'):
                module_asset_export.index_selected_forms(isolated,self.source,self.platform,altered,selected,count)
            self.assertFalse((isolated/module_asset_export.INDEX).exists())

    def test_full_export_rejects_the_unresolved_legacy_form_layout(self):
        stream = self.call+'.0'
        self.records[stream] = self.records[stream].replace(
            b'e7f605f9-53d4-4e07-b56a-4715dc3a3e50',b'e7f605f9-53d4-4e07-b56a-4715dc3a3e51')
        cf_records.write_cf(self.source,self.records)
        # Entire CF and selected forms must both fail, possibly at different stages.
        with self.assertRaises((ibcmd_backend.ExportMismatch,ibcmd_backend.CompilationRejected)) as rejected:
            self.export(partial=False)
        if isinstance(rejected.exception,ibcmd_backend.CompilationRejected):
            self.assertEqual(rejected.exception.codes, {'missing_root_descriptor'})
        else:
            self.assertIn('Cannot verify whole legacy managed form XML', str(rejected.exception))
        with self.assertRaisesRegex(ibcmd_backend.ExportMismatch,'Cannot verify whole legacy managed form XML'):
            self.export(partial=False,forms_only=True)
        output,report = self.export(partial=True,forms_only=True)
        row = next(row for row in report['export']['storage']['entries'] if row['logical_key']==stream)
        self.assertEqual(row['disposition'],'opaque')
        self.assertFalse((output/self.call_sample['path']).exists())

    def test_addressed_read_and_packet_from_legacy_layout(self):
        self.prepare_whole_form(self.form,self.sample,'ChildItems/CheckBoxField/ToolTip')

    def test_addressed_read_and_packet_preserve_standard_picture(self):
        self.prepare_whole_form(self.call,self.call_sample,'Commands/Command/ToolTip')

    def test_table_export_checks_full_layout_and_index(self):
        self.verify_table_export(TABLE_FIXTURE)

    def test_revision_59_recovers_failed_layout_and_bsl_and_adds_index_entries(self):
        self.verify_table_export(TABLE59_FIXTURE,stock_fails=True)

    def test_revision_70_with_explicit_visibility_recovers_whole_xml(self):
        self.verify_table_export(TABLE70_VISIBILITY_FIXTURE)

    def test_revision_70_preserves_excluded_standard_commands(self):
        data,records = fixture(TABLE70_VISIBILITY_FIXTURE)
        path,stream = data['path'],data['form_id']+'.0'
        body = forms.bundle(records[stream])
        table, = (row for cls,row in form_layout_properties.control_rows(body[1]) if cls==legacy.TABLE_CLASS)
        revision,_,_,end,_ = form_layout_properties.table_bounds(table)
        self.assertEqual(revision,'70')
        table[end+1] = [native.atom(2),native.atom('0ae4bea5-23be-42a7-b69e-97b11b29c453'),
                        native.atom('0f8d6d98-2f8b-405a-b8b3-0538e9d95da5')]
        records[stream] = native.text_bytes([body])
        cf_records.write_cf(self.source,records)
        output,_ = self.export(partial=False,indexed=True)
        actual = (output/path).read_bytes()
        xml = ET.fromstring(actual)
        node, = xml.iter(forms.Q+'Table')
        commands = node.find(forms.Q+'CommandSet')
        items = commands.findall(forms.Q+'ExcludedCommand')
        self.assertEqual({item.text for item in items},{'Copy','Create'})
        proof = legacy.project(records[stream],strict=True)[1]
        self.assertTrue(legacy.matches_controls(xml,proof))
        items[0].text = 'Change'
        self.assertFalse(legacy.matches_controls(xml,proof))
        expected = base64.b64decode(data['files'][path])
        without_commands,count = re.subn(rb'<CommandSet>\s*(?:<ExcludedCommand>\w+</ExcludedCommand>\s*)+</CommandSet>',b'',actual)
        self.assertEqual(count,1)
        self.assertTrue(xml_compare.file_equal(path,expected,without_commands))
        table[end+1][-1] = native.atom('00000000-0000-0000-0000-000000000001')
        with self.assertRaisesRegex(legacy.UnverifiedLegacyLayout,'excluded commands'):
            legacy.project(native.text_bytes([body]),strict=True)

    def test_revision_6_search_decorations_recover_whole_xml(self):
        self.verify_table_export(TABLE_SEARCH6_FIXTURE,stock_fails=True)

    def verify_table_export(self,witness,*,stock_fails=False):
        data,records = fixture(witness)
        path,stream = data['path'],data['form_id']+'.0'
        cf_records.write_cf(self.source,records)
        checksum = repository_cache.digest(self.source.read_bytes())
        if stock_fails:
            options = dict(compiler=dict(backend='ibcmd',executable=EXE))
            with ibcmd_backend.Compiler(options,base_free=True) as backend:
                report = backend._stock_export(self.source,self.work/'stock',self.platform,allow_partial=True,indexed=False)
            row = next(item for item in report['export']['storage']['entries'] if item['logical_key']==stream)
            self.assertEqual(row['disposition'],'failed')
            self.assertEqual(row['outputs'],[])
        output,report = self.export(partial=False,indexed=True)
        self.assertTrue(report['ok'])
        actual = (output/path).read_bytes()
        self.assertTrue(xml_compare.file_equal(path,base64.b64decode(data['files'][path]),actual))
        proof = legacy.project(records[stream],strict=True)[1]
        root = ET.fromstring(actual)
        self.assertTrue(legacy.matches_controls(root,proof))
        columns = next(root.iter(forms.Q+'Table')).find(forms.Q+'ChildItems')
        columns.remove(columns[0])
        self.assertFalse(legacy.matches_controls(root,proof))
        row = next(item for item in report['export']['storage']['entries'] if item['logical_key']==stream)
        self.assertEqual(row['disposition'],'supported')
        module = path.removesuffix('.xml')+'/Module.bsl'
        original_bsl = export_coverage._form_module(records[stream]).encode()
        if original_bsl:
            self.assertTrue(xml_compare.file_equal(module,original_bsl,(output/module).read_bytes()))
        index = (output/module_asset_export.INDEX).read_text(encoding='utf-8')
        self.assertIn('base\t'+checksum+'\n',index)
        self.assertIn(repository_cache.digest(actual)+'\t'+stream+'\t',index)
        if original_bsl:
            self.assertIn(repository_cache.digest((output/module).read_bytes())+'\t'+stream+'\t',index)
        self.assertEqual(repository_cache.digest(self.source.read_bytes()),checksum)

    def test_unknown_legacy_table_property_is_not_published_as_a_whole_form(self):
        data,records = fixture(TABLE_FIXTURE)
        path,stream = data['path'],data['form_id']+'.0'
        body = forms.bundle(records[stream])
        table = next(value for tag,value in zip(body[1],body[1][1:])
                     if isinstance(tag,native.Atom) and native.val(tag)==legacy.TABLE_CLASS)
        table[55] = native.atom(4)
        records[stream] = native.text_bytes([body])
        cf_records.write_cf(self.source,records)
        with self.assertRaisesRegex(ibcmd_backend.ExportMismatch,'Cannot verify whole legacy managed form XML'):
            self.export(partial=False)
        output,report = self.export(partial=True)
        row = next(item for item in report['export']['storage']['entries'] if item['logical_key']==stream)
        self.assertEqual(row['disposition'],'opaque')
        self.assertFalse((output/path).exists())
        self.assertTrue((output/(path.removesuffix('.xml')+'/Module.bsl')).is_file())

    def test_prepares_legacy_table_column_edit(self):
        self.prepare_legacy_table()

    def test_prepares_revision_59_table_column_edit(self):
        self.prepare_legacy_table(TABLE59_FIXTURE,'НазваниеВарианта',14,'Title')

    def test_prepares_revision_70_table_with_explicit_visibility(self):
        self.prepare_legacy_table(TABLE70_VISIBILITY_FIXTURE,'Наименование',4,'Title')

    def test_prepares_table_with_revision_6_search_decorations(self):
        self.prepare_table_search6()

    def prepare_table_search6(self):
        def edit(original):
            anchor = '<LabelField name="Наименование" id="10">'.encode()
            start = original.index(anchor)
            end = original.index(b'</LabelField>',start)
            old = b'<FooterHorizontalAlign>Left</FooterHorizontalAlign>'
            self.assertEqual(original[start:end].count(old),1)
            return (original[:start]+original[start:end].replace(old,b'<FooterHorizontalAlign>Center</FooterHorizontalAlign>')
                    +original[end:])

        return self.prepare_layout(TABLE_SEARCH6_FIXTURE,edit)

    def test_wrong_existing_table_search_link_is_rejected(self):
        data,records = fixture(TABLE_SEARCH6_FIXTURE)
        stream = data['form_id']+'.0'
        body = forms.bundle(records[stream])
        decoration = next(row for row in native_rows(body[1])
                          if len(row)==25 and native.render(row[0])=='6'
                          and isinstance(row[-1],native.Atom) and row[-1].quoted and row[-1].value)
        decoration[-1] = native.atom('WrongOrigin',True)
        with self.assertRaisesRegex(legacy.UnverifiedLegacyLayout,'Unverified legacy table search link'):
            legacy.project(native.text_bytes([body]),strict=True)

    def test_form_proof_requires_native_title_location_and_required_mark(self):
        data,records = fixture(TABLE59_FIXTURE)
        body = forms.bundle(records[data['form_id']+'.0'])
        visual = body[1]
        fab = next(i for i,row in enumerate(visual) if native.render(row)==legacy.implicit_records()['fab_bar'])
        table = next(row for marker,row in zip(visual,visual[1:])
                     if isinstance(marker,native.Atom) and native.val(marker)==legacy.TABLE_CLASS)
        for location,mark,title,required in ((2,1,'LeftIfPossible','true'),(3,0,'Top','false')):
            with self.subTest(title=title,required=required):
                visual[fab-2] = native.atom(location)
                table[-13] = native.atom(mark)
                _,expected,properties = legacy.project(native.text_bytes([body]),strict=True)
                root = ET.fromstring(base64.b64decode(data['files'][data['path']]))
                self.assertFalse(legacy.valid_output(root,expected,properties))
                ET.SubElement(root,forms.Q+'ChildItemsTitleLocation').text = title
                self.assertFalse(legacy.valid_output(root,expected,properties))
                ET.SubElement(next(root.iter(forms.Q+'Table')),forms.Q+'MarkRequiredComplete').text = required
                self.assertTrue(legacy.valid_output(root,expected,properties))

    def test_native_form_properties_round_trip_through_all_preparation_routes(self):
        def edit(original):
            root = ET.fromstring(original)
            table, = root.iter(forms.Q+'Table')
            identity = table.get('id'),table.get('name')
            return form_layout_properties.edit_properties(original,{
                (None,'ChildItemsTitleLocation'):'Top',
                (identity,'MarkRequiredComplete'):'false',
            })

        def clear(original):
            updated,count = re.subn(rb'<(ChildItemsTitleLocation|MarkRequiredComplete)>[^<]+</\1>',b'',original)
            self.assertEqual(count,2)
            return updated

        self.prepare_layout(TABLE59_FIXTURE,edit,clear)

    def test_cf_routes_project_rules_with_the_layout_attributes_and_module(self):
        from crs_tools.exports import configuration_export

        model = complete_tests.CompleteStandaloneTests()
        self.addCleanup(model.doCleanups)
        model.setUp()
        _, _, records, _ = configuration_export.inventory(model.working)
        oid, row = next((oid,row) for oid,row in records.items() if row['kind']=='CommonForm')
        fixture_path = Path(__file__).with_name('fixtures')/'native_form_grouped_appearance.json'
        captured = json.loads(fixture_path.read_text(encoding='utf-8'))
        original_stream = zlib.decompress(base64.b64decode(captured['record_zlib_base64']))
        target_stream = zlib.decompress(base64.b64decode(captured['structure_variants']['regrouped']))
        state = self.adopt_legacy_form(model,oid,original_stream)
        key = oid+'.0'
        layout = model.working/(row['path'].removesuffix('.xml')+'/Ext/Form.xml')
        original = layout.read_bytes()
        desired = conditional.restore(conditional.project_xml(original),conditional.project(target_stream))
        desired, headers = re.subn(rb'<((?:\w+:)?)AutoCommandBar',
            lambda match:b'<'+match[1]+b'AutoTitle>false</'+match[1]+b'AutoTitle>\n\t'+match[0],desired,count=1)
        independent = (b'\t<Attribute name="ExtraFlag" id="2">\n\t\t\t<Type>\n'
                       b'\t\t\t\t<v8:Type>xs:boolean</v8:Type>\n\t\t\t</Type>\n\t\t</Attribute>\n\t')
        desired, rules = re.subn(rb'<(?:\w+:)?ConditionalAppearance\b',
                                lambda match:independent+match[0],desired,count=1)
        self.assertEqual((headers,rules),(1,1))
        desired = add_form_parameter_and_command(desired)
        relative = layout.relative_to(model.working)
        source = dict(snapshots=[],_native_input=dict(image=model.image,objects=model.objects,versions=state['objects']))
        rendered = object_xml_changes.export(EXE,state['platform'],source,oid,self.work/'addressed-source',
            selected_assets={key},verify_form_owner=True)
        module_text = b'// Local integration fixture\n'
        addressed, partial = self.prepare_other_routes(model,state,oid,relative.as_posix(),rendered,desired,
                                                        module_text=module_text,with_new_constant=True)
        layout.write_bytes(desired)
        module = layout.with_suffix('')/'Module.bsl'
        module.parent.mkdir(exist_ok=True)
        module.write_bytes(module_text)
        session_module = model.working/'Ext/SessionModule.bsl'
        session_module.write_bytes(session_module.read_bytes()+b'\n// Independent session module edit\n')

        result, sent = model.prepare_and_advance(direct_cache=True)
        self.assertEqual(set(result['changed_ids']),{oid,model.root})
        self.assertEqual(set(sent[oid][2]),{key})
        compiled = sent[oid][2][key]
        self.assertEqual(addressed,compiled)
        self.assertEqual(partial,compiled)
        bindings, _, _, settings = conditional.inspect(compiled)
        self.assertEqual(list(map(native.render,bindings[:-1])),
                         list(map(native.render,conditional.inspect(target_stream)[0][:-1])))
        self.assertEqual([node.text for node in settings.iter(conditional.SETTINGS+'right')],['true','Passive'])
        self.assertIn('Local integration fixture',export_coverage._form_module(compiled))
        form = forms.bundle(compiled)
        self.assertIn('"ExtraParameter"',native.render(form[4]))
        self.assertIn('"ExtraCommand"',native.render(form[5]))
        actual = (Path(model.basis['baseline_directory'])/relative).read_bytes()
        self.assertTrue(xml_compare.file_equal(relative.as_posix(),desired,actual))

    def test_cf_routes_prepare_first_conditional_appearance(self):
        self.verify_appearance_routes()

    def test_cf_routes_prepare_rule_for_compiled_form_attribute(self):
        self.verify_appearance_routes(compiled_field='EnabledRule')

    def test_cf_routes_prepare_rule_for_compiled_value_table_column(self):
        self.verify_appearance_routes(compiled_field='Options.Flag')

    def verify_appearance_routes(self, *, compiled_field=None):
        from crs_tools.exports import configuration_export

        model = complete_tests.CompleteStandaloneTests()
        self.addCleanup(model.doCleanups)
        model.setUp()
        _, _, records, _ = configuration_export.inventory(model.working)
        oid, row = next((oid,row) for oid,row in records.items() if row['kind']=='CommonForm')
        metadata = json.loads((Path(__file__).with_name('fixtures')/'native_first_form_appearance.json').read_text(encoding='utf-8'))
        source_key = {'EnabledRule':'compiled_source_zlib_base64','Options.Flag':'column_source_zlib_base64'}.get(
            compiled_field,'record_zlib_base64')
        original_stream = zlib.decompress(base64.b64decode(metadata[source_key]))
        target_encoded = metadata['column_target_zlib_base64'] if compiled_field=='Options.Flag' else metadata['structure_variants']['typed']
        target_stream = zlib.decompress(base64.b64decode(target_encoded))
        scalar_stream = zlib.decompress(base64.b64decode(metadata['scalar_rule_zlib_base64']))
        state = self.adopt_legacy_form(model,oid,original_stream)
        key = oid+'.0'
        relative = row['path'].removesuffix('.xml')+'/Ext/Form.xml'
        layout = model.working/relative
        original = layout.read_bytes()
        projected = zlib.decompress(base64.b64decode(metadata['compiled_projected_xml_zlib_base64'])) if compiled_field else original
        desired = conditional.restore(projected,conditional.project(target_stream))
        if compiled_field!='Options.Flag':
            self.assertIsNone(conditional.inspect(original_stream))

        def proof(stream):
            block,settings,scopes,_ = conditional.inspect(stream)
            return list(map(native.render,block[:-1])),xml_compare.canonical(settings,scopes)

        expected = proof(target_stream)
        if compiled_field:
            edit = conditional.prepare_layout_change(relative,original_stream,original,desired)
            self.assertEqual(edit.deferred[2],{compiled_field})
            candidate = conditional.compiler_base(target_stream)
            self.assertEqual(proof(edit.restore(candidate)),expected)
            entries = forms.attribute_entries(forms.bundle(candidate))
            field_id = entries[1][1][0] if compiled_field=='EnabledRule' else forms.counted_rows(entries[0],13,'columns')[1][1]
            incorrect = splice(candidate,candidate.decode('utf-8-sig'),
                [(field_id.start,field_id.end,'9')])
            with self.assertRaisesRegex(ValueError,'field ID differs'):
                edit.restore(incorrect)
            if compiled_field=='Options.Flag':
                retained_id = forms.counted_rows(entries[0],13,'columns')[0][1]
                changed = splice(candidate,candidate.decode('utf-8-sig'),
                    [(retained_id.start,retained_id.end,'9')])
                with self.assertRaisesRegex(ValueError,'changed native attribute bindings'):
                    edit.restore(changed)
        else:
            scalar = conditional.restore(original,conditional.project(scalar_stream))
            for raw,xml in ((original_stream,original),(scalar_stream,scalar)):
                self.assertEqual(proof(conditional.edit_rules(raw,xml,desired)),expected)
        name = b'Flag' if compiled_field=='Options.Flag' else b'EnabledRule'
        mismatch = desired.replace(b'name="'+name+b'" id="2"',b'name="'+name+b'" id="9"')
        self.assertNotEqual(mismatch,desired)
        with self.assertRaisesRegex(ValueError,'field ID differs'):
            if compiled_field:
                conditional.prepare_layout_change(relative,original_stream,original,mismatch).restore(candidate)
            else:
                conditional.edit_rules(original_stream,original,mismatch,allow_layout_change=True)
        mismatch,count = re.subn(rb'(<(?:\w+:)?right\b[^>]*?type=")xs:boolean"([^>]*>)(?:true|false)',
            lambda match:match[1]+b'operandTest:AccountType" xmlns:operandTest="'
                +conditional.ENTERPRISE.encode('ascii')+b'"'+match[2]+b'Passive',desired,count=1)
        self.assertEqual(count,1)
        with self.assertRaisesRegex(ValueError,'operand type differs'):
            if compiled_field:
                conditional.prepare_layout_change(relative,original_stream,original,mismatch).restore(candidate)
            else:
                conditional.edit_rules(original_stream,original,mismatch)

        desired = add_form_parameter_and_command(desired)
        source = dict(snapshots=[],_native_input=dict(image=model.image,objects=model.objects,versions=state['objects']))
        rendered = object_xml_changes.export(EXE,state['platform'],source,oid,self.work/'addressed-source',
            selected_assets={key},verify_form_owner=True)
        module_text = b'// Local integration fixture\n'
        addressed,partial = self.prepare_other_routes(model,state,oid,relative,rendered,desired,module_text=module_text)
        layout.write_bytes(desired)
        module = layout.with_suffix('')/'Module.bsl'
        module.parent.mkdir(exist_ok=True)
        module.write_bytes(module_text)
        result,sent = model.prepare_and_advance(direct_cache=True)
        self.assertEqual(set(result['changed_ids']),{oid})
        compiled = sent[oid][2][key]
        self.assertEqual((addressed,partial),(compiled,compiled))
        self.assertEqual(proof(compiled),expected)
        self.assertEqual(export_coverage._form_module(compiled).strip(),'// Local integration fixture')
        actual = (Path(model.basis['baseline_directory'])/relative).read_bytes()
        self.assertTrue(xml_compare.file_equal(relative,desired,actual))

    def test_cf_routes_prepare_typed_conditional_appearance(self):
        original_stream,original,_ = self.verify_cf_appearance_variants('native_form_scalar_appearance.json','additional')
        text_only = original.replace('Проба &amp; тест'.encode(),'  style:Текст &amp; &lt; &#xD;  '.encode())
        self.assertNotEqual(text_only,original)
        edited = conditional.edit_rules(original_stream,original,text_only)
        rule = conditional.inspect(edited)[3]
        self.assertEqual(next(rule.iter(conditional.SETTINGS+'right')).text,'  style:Текст & < \r  ')
        for old,new in ((b'2026-03-15T12:34:56',b'2026-02-31T12:34:56'),(b'>-12.5<',b'>NaN<')):
            with self.assertRaisesRegex(ValueError,'Invalid conditional appearance operand'):
                conditional.edit_rules(original_stream,original,original.replace(old,new,1))

    def test_cf_routes_prepare_portable_appearance_parameters(self):
        original_stream,original,variants = self.verify_cf_appearance_variants('native_form_portable_appearance.json','styles')
        _,desired = variants['direct']
        for old,new in ((b'pal:Blue',b'pal:NotAColor'),(b'sys:DefaultGUIFont',b'sys:UnknownFont'),
                        ('Отображать'.encode(),'Видимость'.encode())):
            incorrect = desired.replace(old,new,1)
            self.assertNotEqual(incorrect,desired)
            with self.assertRaisesRegex(ValueError,'changed a predicate or appearance parameter'):
                conditional.edit_rules(original_stream,original,incorrect)

    def verify_cf_appearance_variants(self, fixture_name, final_variant):
        from crs_tools.exports import configuration_export

        model = complete_tests.CompleteStandaloneTests()
        self.addCleanup(model.doCleanups)
        model.setUp()
        _, _, records, _ = configuration_export.inventory(model.working)
        oid,row = next((oid,row) for oid,row in records.items() if row['kind']=='CommonForm')
        metadata = json.loads((Path(__file__).with_name('fixtures')/fixture_name).read_text(encoding='utf-8'))
        original_stream = zlib.decompress(base64.b64decode(metadata['record_zlib_base64']))
        state = self.adopt_legacy_form(model,oid,original_stream)
        key = oid+'.0'
        path = row['path'].removesuffix('.xml')+'/Ext/Form.xml'
        layout = model.working/path
        original = layout.read_bytes()

        def proof(stream):
            block,settings,scopes,_ = conditional.inspect(stream)
            return list(map(native.render,block[:-1])),xml_compare.canonical(settings,scopes)

        without = zlib.decompress(base64.b64decode(metadata['without_rules_zlib_base64']))
        projected = conditional.project_xml(original)
        self.assertEqual(proof(conditional.edit_rules(without,projected,original)),proof(original_stream))
        variants = {}
        for name,encoded in metadata['structure_variants'].items():
            target_stream = zlib.decompress(base64.b64decode(encoded))
            desired = conditional.restore(projected,conditional.project(target_stream))
            self.assertEqual(proof(conditional.edit_rules(original_stream,original,desired)),proof(target_stream))
            self.assertEqual(proof(conditional.edit_rules(without,projected,desired)),proof(target_stream))
            variants[name] = target_stream,desired
        target_stream,desired = variants[final_variant]
        desired = add_form_parameter_and_command(desired)
        source = dict(snapshots=[],_native_input=dict(image=model.image,objects=model.objects,versions=state['objects']))
        rendered = object_xml_changes.export(EXE,state['platform'],source,oid,self.work/'addressed-source',
            selected_assets={key},verify_form_owner=True)
        module_text = b'// Local integration fixture\n'
        addressed,partial = self.prepare_other_routes(model,state,oid,path,rendered,desired,module_text=module_text)
        layout.write_bytes(desired)
        module = layout.with_suffix('')/'Module.bsl'
        module.parent.mkdir(exist_ok=True)
        module.write_bytes(module_text)
        result,sent = model.prepare_and_advance(direct_cache=True)
        self.assertEqual(result['changed_ids'],[oid])
        compiled = sent[oid][2][key]
        self.assertEqual((addressed,partial),(compiled,compiled))
        self.assertEqual(proof(compiled),proof(target_stream))
        actual = (Path(model.basis['baseline_directory'])/path).read_bytes()
        self.assertTrue(xml_compare.file_equal(path,desired,actual))
        return original_stream,original,variants

    def test_cf_routes_retarget_conditional_style_color(self):
        from crs_tools.exports import configuration_export
        from crs_tools.changes import external_dependencies

        model = complete_tests.CompleteStandaloneTests()
        self.addCleanup(model.doCleanups)
        model.setUp()
        metadata = json.loads((Path(__file__).with_name('fixtures')/'native_form_style_appearance.json').read_text(encoding='utf-8'))
        style_files = {'StyleItems/'+name+'.xml':zlib.decompress(base64.b64decode(raw))
                       for name,raw in metadata['styles'].items()}
        styles = conditional.style_colors(style_files)
        by_name = {name:oid for oid,name in styles.items()}
        old,new = (by_name[name] for name in ('CRSRuleColorOne','CRSRuleColorTwo'))
        for path,raw in style_files.items():
            target = model.working/path
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(raw)
        config = model.working/'Configuration.xml'
        registrations = ''.join(f'<StyleItem>{name}</StyleItem>' for name in by_name).encode()
        config.write_bytes(config.read_bytes().replace(b'</ChildObjects>',registrations+b'</ChildObjects>',1))
        model.prepare_and_advance(direct_cache=True)
        _, _, records, _ = configuration_export.inventory(model.working)
        oid,row = next((oid,row) for oid,row in records.items() if row['kind']=='CommonForm')
        relations = native.metadata_relations(model.objects[oid][0][14]) | {old:0}
        model.objects[oid][0][14] = [native.atom(len(relations)),*(native.atom(key) for key in relations),
                                    *(native.atom(value) for value in relations.values())]
        original_stream = zlib.decompress(base64.b64decode(metadata['streams']['style-one']))
        target_stream = zlib.decompress(base64.b64decode(metadata['streams']['style-two']))
        state = self.adopt_legacy_form(model,oid,original_stream)
        key = oid+'.0'
        path = row['path'].removesuffix('.xml')+'/Ext/Form.xml'
        layout = model.working/path
        original = layout.read_bytes()
        self.assertIn(b'style:CRSRuleColorOne',original)
        desired = conditional.restore(conditional.project_xml(original),conditional.project(target_stream),styles=styles)
        desired = desired.replace(b'<Form ',b'<Form xmlns:rulePaint="http://v8.1c.ru/8.1/data/ui/style" ',1)
        desired = desired.replace(b'style:CRSRuleColorTwo',b'rulePaint:CRSRuleColorTwo')
        with self.assertRaisesRegex(ValueError,'verified StyleItem'):
            conditional.restore(conditional.project_xml(original),conditional.project(target_stream))
        with self.assertRaisesRegex(ValueError,'appearance parameter'):
            conditional.edit_rules(original_stream,original,desired,source_styles=styles,target_styles={old:styles[old]})
        source = dict(snapshots=[],_native_input=dict(image=model.image,objects=model.objects,versions=state['objects']))
        rendered = object_xml_changes.export(EXE,state['platform'],source,oid,self.work/'addressed-source',
            selected_assets={key},verify_form_owner=True)
        addressed,partial = self.prepare_other_routes(model,state,oid,path,rendered,desired)
        layout.write_bytes(desired)
        dto,sent = model.prepare_and_advance(direct_cache=True)
        self.assertEqual(dto['changed_ids'],[oid])
        docs,_,streams = sent[oid]
        compiled = streams[key]
        self.assertEqual((addressed,partial),(compiled,compiled))
        self.assertEqual(external_dependencies.form_ids(compiled)&styles.keys(),{new})
        self.assertEqual(native.metadata_relations(docs[0][14]),{row['parent_id']:1,new:0})
        binding,settings,scopes,_ = conditional.inspect(compiled)
        witness,expected,witness_scopes,_ = conditional.inspect(target_stream)
        self.assertEqual(list(map(native.render,binding[:-1])),list(map(native.render,witness[:-1])))
        self.assertEqual(xml_compare.canonical(settings,scopes),xml_compare.canonical(expected,witness_scopes))
        actual = (Path(model.basis['baseline_directory'])/path).read_bytes()
        self.assertTrue(xml_compare.file_equal(path,desired,actual))

    def test_indexed_form_export_binds_restored_properties_to_the_source(self):
        data,records = fixture(TABLE59_FIXTURE)
        path,stream = data['path'],data['form_id']+'.0'
        original = base64.b64decode(data['files'][path])
        table, = form_layout_properties.parse(original).iter(forms.Q+'Table')
        targets = {(None,'ChildItemsTitleLocation'):'LeftIfPossible',
                   ((table.get('id'),table.get('name')),'MarkRequiredComplete'):'true'}
        records[stream] = form_layout_properties.apply_xml(records[stream],targets)
        cf_records.write_cf(self.source,records)
        checksum = repository_cache.digest(self.source.read_bytes())

        output,_ = self.export(partial=False,indexed=True)
        actual = (output/path).read_bytes()
        self.assertTrue(xml_compare.file_equal(path,form_layout_properties.edit_properties(original,targets),actual))
        index = (output/module_asset_export.INDEX).read_text(encoding='utf-8')
        self.assertIn('base\t'+checksum+'\n',index)
        self.assertIn(repository_cache.digest(actual)+'\t'+stream+'\t',index)
        self.assertEqual(repository_cache.digest(self.source.read_bytes()),checksum)

    def test_group_properties_round_trip_through_all_preparation_routes(self):
        def edit(original):
            root = ET.fromstring(original)
            first,second = root.iter(forms.Q+'UsualGroup')
            identity = first.get('id'),first.get('name')
            target = original.replace(b'<Behavior>Usual</Behavior>',b'<Behavior>Collapsible</Behavior>',1)
            self.assertNotEqual(target,original)
            return form_layout_properties.edit_properties(target,{
                (identity,'CollapsedRepresentationItem'):second.get('name'),
                (identity,'ChildItemsTitleLocation'):'Top',
            })

        def clear(original):
            updated,count = re.subn(rb'<(ChildItemsTitleLocation|CollapsedRepresentationItem)(?:\s[^>]*)?>[^<]+</\1>',
                                    b'',original)
            self.assertEqual(count,2)
            return updated

        self.prepare_layout(GROUP_FIXTURE,edit,clear)

    def test_filled_rules_read_and_prepare_addressed_packages(self):
        from crs_tools.build import object_lifecycle

        previous = 'КоличествоДней'
        selected = 'ИнтервалПроверкиИнтервалПроверкиЗаказов'
        model,state,oid,path,_ = self.layout_model(GROUP_FIXTURE,lambda raw:conditional_form(raw,previous))
        key = oid+'.0'
        original_stream = model.image[key]
        sources = dict(snapshots=[],_native_input=dict(image=model.image,objects=model.objects,versions=state['objects']))
        rendered = object_xml_changes.export(EXE,self.platform,sources,oid,self.work/'addressed',
            selected_assets={key},verify_form_owner=True)
        original = rendered[path]
        self.assertIn(b'>Filled</',original)
        self.assertIn(f'>{previous}</'.encode(),original)
        field = rb'(<(?:\w+:)?field>)'+re.escape(previous.encode())+rb'(</(?:\w+:)?field>)'
        target,count = re.subn(field,lambda match:match[1]+selected.encode()+match[2],original)
        self.assertEqual(count,1)
        request = self.addressed_request(model,state,oid,path,rendered,target,self.work/'rules-target')
        expected = conditional.edit_rules(original_stream,original,target)
        for prepare in (object_commit.prepare,object_lifecycle.prepare):
            with self.subTest(route=prepare.__module__):
                result = prepare(request)
                self.assertEqual(result['changed_ids'],[oid])
                self.assertEqual(packet_objects(result)[oid][2],{key:expected})

        _,source_cf = model.cache.load_state()
        donor = self.work/'appearance-donor.cf'
        versions = repository_cache.versions(cf_records.read_records(source_cf,{'versions'})['versions'])
        versions[key] = str(uuid.uuid4())
        stream = conditional_form(original_stream,selected)
        cf_records.replace_records(source_cf,donor,{key:stream,'versions':repository_cache.version_bytes(versions)})
        self.prepare_other_routes(model,state,oid,path,rendered,target,self.work/'provided-rules',form_cf=donor)
        (model.working/path).write_bytes(target)
        dto,sent = model.prepare_and_advance(direct_cache=True,form_cf=donor)
        self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual(sent[oid][2],{key:stream})
        with self.assertRaisesRegex(ValueError,'differs'):
            object_commit.prepare(dict(request,form_cf=str(source_cf)))
        with self.assertRaisesRegex(ValueError,'requires a native binding'):
            conditional.edit_rules(original_stream,original,target.replace(b'>Options.Count</',b'>Options.Unknown</'))
        with self.assertRaisesRegex(ValueError,'must name an existing form control'):
            conditional.edit_rules(original_stream,original,target.replace(f'>{selected}</'.encode(),b'>MissingControl</'))
        tree,scopes = xml_namespaces.parse(target.decode('utf-8-sig'))
        attributes = tree.find(forms.Q+'Attributes')
        attributes.remove(attributes.find(conditional.APPEARANCE))
        removed = xml_namespaces.render(tree,'',scopes).encode()
        removal = self.addressed_request(model,model.state,oid,path,rendered,removed,self.work/'removed-rules')
        prepared = object_commit.prepare(removal)
        cleared = packet_objects(prepared)[oid][2][key]
        self.assertFalse(conditional.has_verified_rules(cleared))
        self.assertEqual(prepared['changed_ids'],[oid])

    def test_equal_boolean_rule_preserves_original_binding_in_addressed_package(self):
        from crs_tools.build import object_lifecycle

        previous = 'КоличествоДней'
        selected = 'ИнтервалПроверкиИнтервалПроверкиЗаказов'
        model,state,oid,path,_ = self.layout_model(GROUP_FIXTURE,
            lambda raw:conditional_form(raw,previous,boolean='true'))
        key = oid+'.0'
        original_stream = model.image[key]
        sources = dict(snapshots=[],_native_input=dict(image=model.image,objects=model.objects,versions=state['objects']))
        rendered = object_xml_changes.export(EXE,self.platform,sources,oid,self.work/'addressed',
            selected_assets={key},verify_form_owner=True)
        original = rendered[path]
        self.assertIn(b'>Equal</',original)
        old,right = conditional.inspect(original_stream)[0],conditional.SETTINGS+'right'
        self.assertEqual(next(ET.fromstring(original).iter(right)).text,'true')
        field = rb'(<(?:\w+:)?field>)'+re.escape(previous.encode())+rb'(</(?:\w+:)?field>)'
        target,count = re.subn(field,lambda match:match[1]+selected.encode()+match[2],original)
        self.assertEqual(count,1)
        target,count = re.subn(rb'(<(?:\w+:)?right[^>]*>)true(</(?:\w+:)?right>)',rb'\1false\2',target)
        self.assertEqual(count,1)
        request = self.addressed_request(model,state,oid,path,rendered,target,self.work/'boolean-rule')
        for prepare in (object_commit.prepare,object_lifecycle.prepare):
            with self.subTest(route=prepare.__module__):
                packet = prepare(request)
                self.assertEqual(packet['changed_ids'],[oid])
                body = packet_objects(packet)[oid][2][key]
                new,_,_,settings = conditional.inspect(body)
                self.assertEqual(list(map(native.render,old[:-1])),list(map(native.render,new[:-1])))
                self.assertEqual(next(settings.iter(right)).text,'false')
                self.assertIn(selected,list(node.text for node in settings.iter(conditional.SETTINGS+'field')))
        wrong_operation = re.sub(rb'<(?:\w+:)?right[^>]*>false</(?:\w+:)?right>',b'',target)
        wrong_operation = wrong_operation.replace(b'>Equal<',b'>Filled<')
        wrong_appearance = target.replace(b'>Visible<',b'>Enabled<')
        for wrong in (wrong_operation,wrong_appearance):
            self.assertNotEqual(wrong,target)
            with self.assertRaisesRegex(ValueError,'changed a predicate'):
                conditional.edit_rules(original_stream,original,wrong)

    def test_card_color_and_root_scale_round_trip_from_native_donor(self):
        model,state,oid,path,_ = self.layout_model(GROUP_FIXTURE,lambda raw:form_with_card_and_scale(raw,scale=3,color=9))
        key = oid+'.0'
        source = model.image[key]
        sources = dict(snapshots=[],_native_input=dict(image=model.image,objects=model.objects,versions=state['objects']))
        rendered = object_xml_changes.export(EXE,self.platform,sources,oid,self.work/'addressed',
            selected_assets={key},verify_form_owner=True)
        original = rendered[path]
        root = ET.fromstring(original)
        card, = (node for node in root.iter(forms.Q+'Button') if node.get('name')=='CRSCard')
        self.assertEqual(card.findtext(forms.Q+'BackColor'),'pal:Purple')
        self.assertEqual(card.findtext(forms.Q+'ShowAsCard'),'true')
        self.assertEqual(card.findtext(forms.Q+'CardPictureAndTitleAlign'),'CenterHorizontallyCenterVertically')
        self.assertEqual(root.findtext(forms.Q+'ScaleVariant'),'NormalIfPossible')
        target = original.replace(b'>pal:Purple</BackColor>',b'>pal:Blue</BackColor>').replace(
            b'<ScaleVariant>NormalIfPossible</ScaleVariant>',b'')
        changed = form_with_card_and_scale(source,scale=0,color=7)
        _,source_cf = model.cache.load_state()
        donor = self.work/'compiled-card.cf'
        versions = repository_cache.versions(cf_records.read_records(source_cf,{'versions'})['versions'])
        versions[key] = str(uuid.uuid4())
        cf_records.replace_records(source_cf,donor,{key:changed,'versions':repository_cache.version_bytes(versions)})
        self.prepare_other_routes(model,state,oid,path,rendered,target,self.work/'card-change',form_cf=donor)
        (model.working/path).write_bytes(target)
        dto,sent = model.prepare_and_advance(direct_cache=True,form_cf=donor)
        self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual(sent[oid][2],{key:changed})
        actual = (Path(model.basis['baseline_directory'])/path).read_bytes()
        self.assertTrue(xml_compare.file_equal(path,target,actual))

    def test_table_link_and_mobile_options_round_trip_from_native_donor(self):
        model,state,oid,path,_ = self.layout_model(TABLE59_FIXTURE,
            lambda raw:form_with_table_options(raw,cell=1,mobile=1))
        key = oid+'.0'
        sources = dict(snapshots=[],_native_input=dict(image=model.image,objects=model.objects,versions=state['objects']))
        rendered = object_xml_changes.export(EXE,self.platform,sources,oid,self.work/'addressed',
            selected_assets={key},verify_form_owner=True)
        original = rendered[path]
        root,scopes = xml_namespaces.parse(original.decode('utf-8-sig'))
        table, = root.iter(forms.Q+'Table')
        self.assertEqual(table.findtext(forms.Q+'CellHyperlinksRepresentation'),'AutoForSingle')
        self.assertEqual(table.findtext(forms.Q+'MobileDeviceTableType'),'List')
        commands = table.findall(forms.Q+'CommandSet/'+forms.Q+'ExcludedCommand')
        self.assertEqual({node.text for node in commands},{'Copy','EditList'})
        for name in ('CellHyperlinksRepresentation','MobileDeviceTableType'):
            table.remove(table.find(forms.Q+name))
        target = xml_namespaces.render(root,'',scopes).encode()
        self.assertFalse(xml_compare.file_equal(path,original,target))
        changed = form_with_table_options(model.image[key],cell=0,mobile=0)
        _,source_cf = model.cache.load_state()
        donor = self.work/'compiled-table.cf'
        versions = repository_cache.versions(cf_records.read_records(source_cf,{'versions'})['versions'])
        versions[key] = str(uuid.uuid4())
        cf_records.replace_records(source_cf,donor,{key:changed,'versions':repository_cache.version_bytes(versions)})
        self.prepare_other_routes(model,state,oid,path,rendered,target,self.work/'link-change',form_cf=donor)
        (model.working/path).write_bytes(target)
        dto,sent = model.prepare_and_advance(direct_cache=True,form_cf=donor)
        self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual(sent[oid][2],{key:changed})
        actual = (Path(model.basis['baseline_directory'])/path).read_bytes()
        self.assertTrue(xml_compare.file_equal(path,target,actual))

    def test_planner_hyperlink_round_trip_from_native_donor(self):
        model,state,oid,path,_ = self.layout_model(GROUP_FIXTURE,lambda raw:form_with_planner_field(raw,hyperlink=1))
        key = oid+'.0'
        sources = dict(snapshots=[],_native_input=dict(image=model.image,objects=model.objects,versions=state['objects']))
        rendered = object_xml_changes.export(EXE,self.platform,sources,oid,self.work/'addressed',
            selected_assets={key},verify_form_owner=True)
        original = rendered[path]
        root,scopes = xml_namespaces.parse(original.decode('utf-8-sig'))
        planner, = root.iter(forms.Q+'PlannerField')
        self.assertEqual(planner.findtext(forms.Q+'TitleLocation'),'None')
        link = planner.find(forms.Q+'DimensionItemHyperlink')
        self.assertEqual(link.text,'true')
        planner.remove(link)
        target = xml_namespaces.render(root,'',scopes).encode()
        changed = form_with_planner_field(model.image[key],hyperlink=0)
        _,source_cf = model.cache.load_state()
        donor = self.work/'compiled-planner.cf'
        versions = repository_cache.versions(cf_records.read_records(source_cf,{'versions'})['versions'])
        versions[key] = str(uuid.uuid4())
        cf_records.replace_records(source_cf,donor,{key:changed,'versions':repository_cache.version_bytes(versions)})
        self.prepare_other_routes(model,state,oid,path,rendered,target,self.work/'planner-change',form_cf=donor)
        (model.working/path).write_bytes(target)
        dto,sent = model.prepare_and_advance(direct_cache=True,form_cf=donor)
        self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual(sent[oid][2],{key:changed})
        actual = (Path(model.basis['baseline_directory'])/path).read_bytes()
        self.assertTrue(xml_compare.file_equal(path,target,actual))

    def test_revision_4_column_group_round_trip_from_native_donor(self):
        model,state,oid,path,_ = self.layout_model(TABLE59_FIXTURE,form_with_legacy_column_group)
        key = oid+'.0'
        original_stream = model.image[key]
        sources = dict(snapshots=[],_native_input=dict(image=model.image,objects=model.objects,versions=state['objects']))
        rendered = object_xml_changes.export(EXE,self.platform,sources,oid,self.work/'addressed',
            selected_assets={key},verify_form_owner=True)
        original = rendered[path]
        root = ET.fromstring(original)
        group, = root.iter(forms.Q+'ColumnGroup')
        self.assertEqual((group.get('id'),group.get('name')),('900','CRSColumnGroup'))
        self.assertEqual(legacy.controls(group),[('14','НазваниеВарианта')])
        proof = legacy.project_column_groups(original_stream)[1]
        self.assertTrue(legacy.matches_column_tables(root,proof))
        group.find(forms.Q+'ChildItems')[0].set('id','90')
        self.assertFalse(legacy.matches_column_tables(root,proof))
        self.assertEqual(original.count(b'Original column group'),1)
        target = original.replace(b'Original column group',b'Revised column group')
        changed = original_stream.replace(b'Original column group',b'Revised column group')
        self.assertNotEqual(original_stream,changed)
        _,source_cf = model.cache.load_state()
        donor = self.work/'compiled-group.cf'
        versions = repository_cache.versions(cf_records.read_records(source_cf,{'versions'})['versions'])
        versions[key] = str(uuid.uuid4())
        storage = forms.bundle(changed)[3][-1]
        empty = f'<Settings xmlns="{conditional.SETTINGS[1:-1]}"/>'.encode()
        regenerated = '{#base64:'+base64.b64encode(empty).decode()+'}'
        supplied = splice(changed,changed.decode('utf-8-sig'),[(storage.start,storage.end,regenerated)])
        self.assertNotEqual(supplied,changed)
        cf_records.replace_records(source_cf,donor,{key:supplied,'versions':repository_cache.version_bytes(versions)})
        self.prepare_other_routes(model,state,oid,path,rendered,target,self.work/'group-change',form_cf=donor)
        (model.working/path).write_bytes(target)
        dto,sent = model.prepare_and_advance(direct_cache=True,form_cf=donor)
        self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual(sent[oid][2],{key:changed})
        actual = (Path(model.basis['baseline_directory'])/path).read_bytes()
        self.assertTrue(xml_compare.file_equal(path,target,actual))

    def test_label_decoration_round_trip_from_native_donor(self):
        model,state,oid,path,_ = self.layout_model(GROUP_FIXTURE,form_with_legacy_label)
        key = oid+'.0'
        original_stream = model.image[key]
        sources = dict(snapshots=[],_native_input=dict(image=model.image,objects=model.objects,versions=state['objects']))
        rendered = object_xml_changes.export(EXE,self.platform,sources,oid,self.work/'addressed',
            selected_assets={key},verify_form_owner=True)
        original = rendered[path]
        root = ET.fromstring(original)
        label, = (node for node in root.iter(forms.Q+'LabelDecoration') if node.get('name')=='CRSLabel')
        self.assertEqual(label.get('id'),'900')
        self.assertEqual(label.find(forms.Q+'ContextMenu').get('id'),'901')
        self.assertEqual(label.find(forms.Q+'ExtendedTooltip').get('id'),'902')
        proof = legacy.project(original_stream,strict=True)[1]
        self.assertTrue(legacy.matches_controls(root,proof))
        label.find(forms.Q+'ExtendedTooltip').set('id','903')
        self.assertFalse(legacy.matches_controls(root,proof))
        target = original.replace(b'Original decoration',b'Revised decoration')
        changed = original_stream.replace(b'Original decoration',b'Revised decoration')
        self.assertNotEqual(target,original)
        self.assertNotEqual(changed,original_stream)
        body = forms.bundle(changed)
        label_record, = (row for _,row in form_layout_properties.control_rows(
            body[1],classes=(legacy.DECORATION_CLASS,)))
        label_record[19][-1][-1] = native.atom('00000000-0000-0000-0000-000000000001')
        supplied = native.text_bytes([body])
        self.assertEqual(legacy.retain_label_titles(original_stream,supplied,original,target),changed)
        unrelated_xml = target.replace(b'name="CRSLabel"',b'name="AnotherLabel"')
        self.assertEqual(legacy.retain_label_titles(original_stream,supplied,original,unrelated_xml),supplied)
        _,source_cf = model.cache.load_state()
        donor = self.work/'compiled-decoration.cf'
        versions = repository_cache.versions(cf_records.read_records(source_cf,{'versions'})['versions'])
        versions[key] = str(uuid.uuid4())
        cf_records.replace_records(source_cf,donor,{key:supplied,'versions':repository_cache.version_bytes(versions)})
        self.prepare_other_routes(model,state,oid,path,rendered,target,self.work/'decoration-change',form_cf=donor)
        (model.working/path).write_bytes(target)
        dto,sent = model.prepare_and_advance(direct_cache=True,form_cf=donor)
        self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual(sent[oid][2],{key:changed})
        actual = (Path(model.basis['baseline_directory'])/path).read_bytes()
        self.assertTrue(xml_compare.file_equal(path,target,actual))

    def test_input_mode_round_trip_from_native_donor(self):
        model,state,oid,path,_ = self.layout_model(GROUP_FIXTURE,lambda raw: form_with_input_option(raw,60,2))
        key = oid+'.0'
        original_stream = model.image[key]
        sources = dict(snapshots=[],_native_input=dict(image=model.image,objects=model.objects,versions=state['objects']))
        rendered = object_xml_changes.export(EXE,self.platform,sources,oid,self.work/'addressed',
            selected_assets={key},verify_form_owner=True)
        original = rendered[path]
        self.assertIn(b'<SpecialTextInputMode>DigitsAndPunctuation</SpecialTextInputMode>',original)
        target = original.replace(b'>DigitsAndPunctuation</SpecialTextInputMode>',b'>URL</SpecialTextInputMode>')
        changed = form_with_input_option(original_stream,60,3)
        _,source_cf = model.cache.load_state()
        donor = self.work/'compiled-input-mode.cf'
        versions = repository_cache.versions(cf_records.read_records(source_cf,{'versions'})['versions'])
        versions[key] = str(uuid.uuid4())
        cf_records.replace_records(source_cf,donor,{key:changed,'versions':repository_cache.version_bytes(versions)})
        self.prepare_other_routes(model,state,oid,path,rendered,target,self.work/'mode-change',form_cf=donor)
        (model.working/path).write_bytes(target)
        dto,sent = model.prepare_and_advance(direct_cache=True,form_cf=donor)
        self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual(sent[oid][2],{key:changed})
        actual = (Path(model.basis['baseline_directory'])/path).read_bytes()
        self.assertTrue(xml_compare.file_equal(path,target,actual))

    def test_progress_bar_visibility_from_native_donor(self):
        model,state,oid,path,_ = self.layout_model(GROUP_FIXTURE,form_with_group_and_progress)
        key = oid+'.0'
        original_stream = model.image[key]
        sources = dict(snapshots=[],_native_input=dict(image=model.image,objects=model.objects,versions=state['objects']))
        rendered = object_xml_changes.export(EXE,self.platform,sources,oid,self.work/'addressed',
            selected_assets={key},verify_form_owner=True)
        original = rendered[path]
        root = ET.fromstring(original)
        progress, = root.iter(forms.Q+'ProgressBarField')
        self.assertEqual(progress.findtext(forms.Q+'Visible'),'false')
        titles = {group.get('name'):group.findtext(forms.Q+'ShowTitle') for group in root.iter(forms.Q+'UsualGroup')}
        self.assertIsNone(titles['ГруппаКоличествоДней'])
        self.assertEqual(titles['ГруппаИнтервалПроверки'],'false')
        self.assertEqual(original.count(b'<Visible>false</Visible>'),1)
        target = original.replace(b'<Visible>false</Visible>',b'')
        body = forms.bundle(original_stream)
        field, = (row for _,row in form_layout_properties.control_rows(body[1],classes=(legacy.FIELD_CLASS,))
                  if native.val(row[5+int(native.val(row[4]))])=='9')
        field[43+int(native.val(field[4]))] = native.atom(1)
        changed = native.text_bytes([body])
        _,source_cf = model.cache.load_state()
        donor = self.work/'compiled-progress-bar.cf'
        versions = repository_cache.versions(cf_records.read_records(source_cf,{'versions'})['versions'])
        versions[key] = str(uuid.uuid4())
        cf_records.replace_records(source_cf,donor,{key:changed,'versions':repository_cache.version_bytes(versions)})
        self.prepare_other_routes(model,state,oid,path,rendered,target,self.work/'visibility-change',form_cf=donor)
        (model.working/path).write_bytes(target)
        dto,sent = model.prepare_and_advance(direct_cache=True,form_cf=donor)
        self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual(sent[oid][2],{key:changed})
        actual = (Path(model.basis['baseline_directory'])/path).read_bytes()
        self.assertTrue(xml_compare.file_equal(path,target,actual))

    def test_group_export_verifies_child_hierarchy(self):
        data,records = fixture(GROUP_FIXTURE)
        path,stream = data['path'],data['form_id']+'.0'
        cf_records.write_cf(self.source,records)
        output,_ = self.export(partial=False,indexed=True)
        actual = (output/path).read_bytes()
        self.assertTrue(xml_compare.file_equal(path,base64.b64decode(data['files'][path]),actual))
        proof = legacy.project(records[stream],strict=True)[1]
        root = ET.fromstring(actual)
        self.assertTrue(legacy.matches_controls(root,proof))
        left,right = [node.find(forms.Q+'ChildItems') for node in root.find(forms.Q+'ChildItems')]
        child = left[0]
        left.remove(child)
        right.append(child)
        self.assertFalse(legacy.matches_controls(root,proof))

    def test_group_export_keeps_bsl_when_the_native_input_option_is_unverified(self):
        data,records = fixture(GROUP_FIXTURE)
        path,stream = data['path'],data['form_id']+'.0'
        body = forms.bundle(records[stream])
        group = next(row for marker,row in zip(body[1],body[1][1:])
                     if isinstance(marker,native.Atom) and native.val(marker)==legacy.GROUP_CLASS)
        field = next(row for marker,row in zip(group,group[1:])
                     if isinstance(marker,native.Atom) and native.val(marker)==legacy.FIELD_CLASS)
        bag = field[39+int(native.val(field[4]))]
        self.assertEqual(len(bag),71)
        bag[70] = native.atom(97)
        records[stream] = native.text_bytes([body])
        cf_records.write_cf(self.source,records)
        output,report = self.export(partial=True,indexed=True)
        row = next(item for item in report['export']['storage']['entries'] if item['logical_key']==stream)
        module = path.removesuffix('.xml')+'/Module.bsl'
        self.assertIn(row['disposition'],('failed','opaque'))
        self.assertEqual(row['outputs'],[module])
        self.assertFalse((output/path).exists())
        self.assertTrue((output/module).is_file())

    def test_prepares_legacy_group_title_edit(self):
        self.prepare_legacy_group()

    def prepare_legacy_group(self):
        def edit(original):
            group = '<UsualGroup name="ГруппаКоличествоДней" id="18">'.encode()
            start = original.index(group)
            end = original.index(b'</Title>',start)
            anchor = '<v8:content>Группа количество дней</v8:content>'.encode()
            self.assertEqual(original[start:end].count(anchor),1)
            changed = original[start:end].replace(anchor,'<v8:content>Количество дней хранения</v8:content>'.encode())
            return original[:start]+changed+original[end:]

        return self.prepare_layout(GROUP_FIXTURE,edit)

    def test_unverified_revision_59_decoration_leaves_only_the_module(self):
        data,records = fixture(TABLE59_FIXTURE)
        path,stream = data['path'],data['form_id']+'.0'
        body = forms.bundle(records[stream])
        fab, = [item for item in body[1] if native.render(item)==legacy.implicit_records()['fab_bar']]
        fab[6] = native.atom('ChangedFAB',True)
        records[stream] = native.text_bytes([body])
        cf_records.write_cf(self.source,records)
        with self.assertRaises(ibcmd_backend.CompilationRejected):
            self.export(partial=False)
        output,report = self.export(partial=True,indexed=True)
        row = next(item for item in report['export']['storage']['entries'] if item['logical_key']==stream)
        module = path.removesuffix('.xml')+'/Module.bsl'
        self.assertEqual(row['disposition'],'failed')
        self.assertEqual(row['outputs'],[module])
        self.assertFalse((output/path).exists())
        self.assertTrue((output/module).is_file())

    def prepare_legacy_table(self,witness=TABLE_FIXTURE,column='Наименование',identity=16,after_tag='DefaultItem'):
        def edit(original):
            anchor = f'<LabelField name="{column}" id="{identity}">'.encode()
            self.assertEqual(original.count(anchor),1)
            after = f'</{after_tag}>'.encode()
            offset = original.index(after,original.index(anchor))+len(after)
            return original[:offset]+b'\n\t\t\t\t\t<Width>25</Width>'+original[offset:]

        return self.prepare_layout(witness,edit)

    def layout_model(self,witness,transform=None):
        data,records = fixture(witness)
        path,oid = data['path'],data['form_id']
        stream = oid+'.0'
        model = complete_tests.CompleteStandaloneTests()
        self.addCleanup(model.doCleanups)
        model.setUp()
        model_files = {name:base64.b64decode(raw) for name,raw in data['files'].items()}
        folder_kind = {'Catalogs':'Catalog','CommonForms':'CommonForm','Constants':'Constant','Enums':'Enum',
                       'ChartsOfCharacteristicTypes':'ChartOfCharacteristicTypes',
                       'InformationRegisters':'InformationRegister','CommonPictures':'CommonPicture'}
        for name,raw in model_files.items():
            path_on_disk = model.working/name
            path_on_disk.parent.mkdir(parents=True,exist_ok=True)
            path_on_disk.write_bytes(raw)
            folder = Path(name).parent.as_posix()
            if folder in folder_kind:
                model.register_root_child(folder_kind[folder],path_on_disk.stem)
        created,_ = model.prepare_and_advance(direct_cache=True)
        self.assertIn(oid,created['new_ids'])
        raw = records[stream]
        state = self.adopt_legacy_form(model,oid,raw if transform is None else transform(raw))
        return model,state,oid,path,model_files

    def prepare_layout(self,witness,*edits):
        model,state,oid,path,model_files = self.layout_model(witness)
        stream = oid+'.0'
        sources = dict(snapshots=[],_native_input=dict(image=model.image,objects=model.objects,versions=state['objects']))
        rendered = object_xml_changes.export(EXE,self.platform,sources,oid,self.work/'addressed',
            selected_assets={stream},verify_form_owner=True)
        self.assertTrue(xml_compare.file_equal(path,model_files[path],rendered[path]))

        for index,edit in enumerate(edits):
            file = model.working/path
            changed = edit(file.read_bytes())
            self.prepare_other_routes(model,state,oid,path,rendered,changed,self.work/str(index))
            file.write_bytes(changed)
            dto,sent = model.prepare_and_advance(direct_cache=True)
            self.assertEqual(dto['changed_ids'],[oid])
            self.assertEqual(set(sent[oid][2]),{stream})
            state = model.state
            folder = Path(model.basis['baseline_directory'])
            self.assertTrue(xml_compare.file_equal(path,changed,(folder/path).read_bytes()))
            rendered = {name:(folder/name).read_bytes() for name in rendered}
        return model.basis['base_cf'],path,changed

    def prepare_whole_form(self, oid, sample, tooltip_path):
        output,_ = self.export(partial=True,forms_only=True)
        model = complete_tests.CompleteStandaloneTests()
        self.addCleanup(model.doCleanups)
        model.setUp()
        catalog = self.data['currency_catalog']
        _,source_decl = model.fixture.fixture.clone('Catalog','Валюты',register=False)
        old = source_decl.read_text(encoding='utf-8-sig')
        tree,scopes = xml_namespaces.parse(old)
        tree[0].set('uuid',catalog['id'])
        reference = next(node for node in tree[0].iter(compiled_graph.XR+'GeneratedType') if node.get('category')=='Ref')
        reference.find(compiled_graph.XR+'TypeId').text = catalog['type_id']
        currency = output/'Catalogs/Валюты.xml'
        currency.parent.mkdir(exist_ok=True)
        currency.write_text(xml_namespaces.render(tree,old,scopes),encoding='utf-8')

        path = sample['path']
        layout = output/path
        declaration = layout.parents[1].with_suffix('.xml')
        for file in [currency,*sorted((output/'Constants').glob('*.xml')),declaration,layout,layout.with_suffix('')/'Module.bsl']:
            if file.is_file():
                target = model.working/file.relative_to(output)
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(file.read_bytes())
        model.register_root_child('Catalog',currency.stem)
        for file in sorted((output/'Constants').glob('*.xml')):
            model.register_root_child('Constant',file.stem)
        model.register_root_child('CommonForm',declaration.stem)
        created,_ = model.prepare_and_advance(direct_cache=True)
        self.assertIn(oid,created['new_ids'])

        stream = oid+'.0'
        state = self.adopt_legacy_form(model,oid,self.records[stream])
        sources = dict(snapshots=[],_native_input=dict(image=model.image,objects=model.objects,versions=state['objects']))
        rendered = object_xml_changes.export(EXE,self.platform,sources,oid,self.work/'addressed',
            selected_assets={stream},verify_form_owner=True)
        self.assertTrue(xml_compare.file_equal(path,rendered[path],sample['xml'].encode()))

        file = model.working/path
        text = file.read_text(encoding='utf-8-sig')
        tree,scopes = xml_namespaces.parse(text)
        tooltip = tree.find('/'.join(forms.Q+name for name in tooltip_path.split('/')))
        tooltip.find('.//{'+xml_namespaces.CORE+'}content').text = 'Legacy field tooltip updated'
        changed = xml_namespaces.render(tree,text,scopes).encode()
        if oid==self.call:
            self.prepare_other_routes(model,state,oid,path,rendered,changed)
        file.write_bytes(changed)
        dto,sent = model.prepare_and_advance(direct_cache=True)
        self.assertEqual(dto['changed_ids'],[oid])
        self.assertEqual(set(sent[oid][2]),{stream})
        actual = (Path(model.basis['baseline_directory'])/path).read_bytes()
        self.assertTrue(xml_compare.file_equal(path,changed,actual))

    def adopt_legacy_form(self, model, oid, raw):
        stream = oid+'.0'
        model.image[stream] = raw
        model.objects[oid][0][11][2] = native.atom(str(uuid.uuid4()))
        state,_ = model.cache.load_state()
        state['objects'] = repository_cache.inventory(context(model.objects))[1]
        state['repository_version'] = str(uuid.uuid4())
        model.image['versions'] = repository_cache.service_versions(model.image,state['objects'])
        generation = model.cache.publish(model.image,state)['generation']
        model.basis = repository_baseline.initialize(dict(cache_directory=str(model.cache.directory),
            generation=generation,executable=EXE,working_directory=str(self.work/'working')))
        model.working = Path(model.basis['working_directory'])
        return state

    def addressed_request(self, model, state, oid, path, rendered, changed, addressed):
        snapshots = {}
        descriptions = {}
        for key, docs in model.objects.items():
            row = docs[0]
            externals = {native.val(name):model.image[native.val(name)] for name in row[11][1::2]}
            snapshots[key] = snapshot(key,docs,model.image[key],externals)
            descriptions[key] = dict(class_id=native.val(row[2]),parent_id=native.val(row[3]),name=native.val(row[9]))
        repository = dict(repository='fixture',repository_id=state['repository_id'],
                          repository_version=state['repository_version'])
        for name,raw in object_xml_changes.owned_files(rendered,oid).items():
            target = addressed/name
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(changed if name==path else raw)
        version = int(native.val(model.objects[oid][0][5]))
        description = dict(descriptions[oid],id=oid,version=version,deleted=False)
        graph = context(model.objects)
        sources = dict(repository,snapshots=list(snapshots.values()),description=description,
                       descriptions=descriptions,context=graph)
        return dict(platform=self.platform,object_id=oid,expected_version=version,directory=str(addressed),
                    sources=sources,executable=EXE)

    def prepare_other_routes(self, model, state, oid, path, rendered, changed, work=None, *, form_cf=None,
                             module_text=None, with_new_constant=False):
        work = self.work if work is None else work
        request = self.addressed_request(model,state,oid,path,rendered,changed,work/'addressed-target')
        inputs = dict(form_cf=str(form_cf)) if form_cf is not None else {}
        request.update(inputs)
        if module_text is not None:
            module = (work/'addressed-target'/path).with_suffix('')/'Module.bsl'
            module.parent.mkdir(exist_ok=True)
            module.write_bytes(module_text)
        result = object_commit.prepare(request)
        self.assertEqual(result['changed_ids'],[oid])
        addressed = packet_objects(result)[oid][2]
        self.assertEqual(set(addressed),{oid+'.0'})

        cache = repository_cache.Cache(work/'partial-cache')
        generation = cache.publish(model.image,state)['generation']
        partial = partial_workspace.initialize(dict(cache_directory=str(cache.directory),
            generation=generation,executable=EXE,working_directory=str(work/'partial-work')))
        common = dict(cache_directory=str(cache.directory),baseline_id=partial['baseline_id'],object_ids=[oid])
        materialized = [oid,model.root] if with_new_constant else [oid]
        partial_workspace.materialize(dict(common,object_ids=materialized))
        layout = Path(partial['working_directory'])/path
        layout.write_bytes(changed)
        if module_text is not None:
            module = layout.with_suffix('')/'Module.bsl'
            module.parent.mkdir(exist_ok=True)
            module.write_bytes(module_text)
        output = work/'partial-compiled'
        compiled = partial_compilation.compile_xml(dict(common,executable=EXE,output_directory=str(output),**inputs))
        sources = request['sources']
        repository = {key:sources[key] for key in ('repository','repository_id','repository_version')}
        snapshots = {oid:row for oid,row in zip(model.objects,sources['snapshots'])}
        packet_request = dict(repository,platform=self.platform,
            repository_version_after=state['repository_version'],compilation_directory=str(output),
            cache_directory=str(cache.directory),review_sha256=compiled['review_sha256'],
            context=sources['context'],snapshots=snapshots)
        result = partial_preparation.prepare(packet_request)
        self.assertEqual(result['changed_ids'],[oid])
        prepared = packet_objects(result)[oid][2]
        self.assertEqual(set(prepared),{oid+'.0'})
        if with_new_constant:
            from types import SimpleNamespace

            from crs_tools.repository import metadata_context
            from test_partial_structure_compilation import PartialStoredCompilationTests

            working = Path(partial['working_directory'])
            manifest = Path(partial['manifest_file']).parent
            cloner = PartialStoredCompilationTests()
            cloner.root = working/'Configuration.xml'
            cloner.case = SimpleNamespace(working=working,basis=partial,coverage=partial_baseline.verify(manifest,partial))
            new, _ = cloner.clone('Constant','CompoundFormConstant')
            mixed_output = work/'mixed-compiled'
            mixed = partial_compilation.compile_xml(dict(common,object_ids=[oid,model.root,new],
                executable=EXE,output_directory=str(mixed_output)))
            mixed_packet = partial_preparation.prepare(dict(packet_request,compilation_directory=str(mixed_output),
                review_sha256=mixed['review_sha256']))
            contents = packet_objects(mixed_packet)
            self.assertEqual(mixed_packet['new_ids'],[new])
            self.assertEqual(set(contents),{oid,model.root,new})
            self.assertIn(new,dict(metadata_context.children(contents[model.root][0][0])))
            self.assertEqual(contents[new][1],cf_records.read_records(mixed['compiled_cf'],{new})[new])
            self.assertEqual(contents[oid][2],prepared)
        return addressed[oid+'.0'], prepared[oid+'.0']


class LegacyFormVisualProfileTests(unittest.TestCase):
    def test_planner_behavior_restores_only_the_verified_attribute(self):
        data,records = fixture(GROUP_FIXTURE)
        body = forms.bundle(records[data['form_id']+'.0'])
        attribute = next(row for row in forms.attribute_entries(body) if len(row)==16)
        identity = native.val(attribute[1][0]),native.val(attribute[3])
        attribute[5] = native.Parser(charts.PLANNER_PATTERN).documents()[0]
        record = [native.atom(0) for _ in range(33)]
        record[0],record[19],record[24] = map(native.atom,(8,1,1))
        attribute[14] = [native.atom(0),native.atom(1),native.atom('Planner',True),
            [native.atom('#',True),native.atom(charts.PLANNER_TYPE),record]]
        raw = native.text_bytes([body])
        projected,settings = charts.project(raw)
        self.assertNotEqual(projected,raw)
        tag = 'itemsBehaviorWhenSpaceInsufficient'
        self.assertEqual(settings,{identity:charts.Setting(charts.PLANNER+tag,'CollapseItems','ShowAllItems')})
        form = (f'<Form xmlns="{forms.NS}" xmlns:pl="{charts.PLANNER[1:-1]}"><Attributes>'
                f'<Attribute id="{identity[0]}" name="{identity[1]}"><Settings><pl:{tag}>CollapseItems</pl:{tag}>'
                '</Settings></Attribute></Attributes></Form>').encode()
        actual = ET.fromstring(charts.restore(form,settings))
        self.assertEqual(next(actual.iter(charts.PLANNER+tag)).text,'ShowAllItems')
        with self.assertRaisesRegex(ValueError,'differ from the native owner'):
            charts.restore(form.replace(b'CollapseItems',b'Unexpected'),settings)

    def test_role_visibility_requires_each_original_role_and_flag(self):
        key = '6ed0c16c-de39-4390-ad44-11798441bf76'
        visibility = legacy.role_visibility(native.Parser('{0,{0,{"B",1},1,'+key+',{"B",0}}}').documents()[0])
        self.assertEqual(visibility,('true',((key,'false'),)))
        raw = (f'<CheckBoxField xmlns="{forms.NS}" xmlns:r="{xml_namespaces.READABLE}">'
               '<UserVisible><r:Common>true</r:Common><r:Value name="Role.Cashier">false</r:Value>'
               '</UserVisible></CheckBoxField>').encode()
        self.assertTrue(legacy.matches_visibility(ET.fromstring(raw),visibility,{key:'Role.Cashier'}))
        self.assertFalse(legacy.matches_visibility(ET.fromstring(raw),visibility,{}))
        self.assertFalse(legacy.matches_visibility(ET.fromstring(raw),visibility,{key:'Role.Other'}))
        self.assertFalse(legacy.matches_visibility(ET.fromstring(raw.replace(b'>false<',b'>true<')),
                                                   visibility,{key:'Role.Cashier'}))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root/'Roles'/'Cashier.xml'
            path.parent.mkdir()
            declaration = (f'<MetaDataObject xmlns="{xml_namespaces.MD}"><Role uuid="{key}">'
                           '<Properties><Name>Cashier</Name></Properties></Role></MetaDataObject>')
            path.write_text(declaration,encoding='utf-8')
            controls = (legacy.Control(('64','Restricted'),kind='CheckBoxField',user_visibility=visibility),)
            rows = {key:{'outputs':['Roles/Cashier.xml']}}
            known = {}
            legacy.visible_role_names(controls,rows,root,known)
            self.assertEqual(known,{key:'Role.Cashier'})
            path.write_text(declaration.replace(key,'00000000-0000-0000-0000-000000000001'),encoding='utf-8')
            known = {}
            legacy.visible_role_names(controls,rows,root,known)
            self.assertEqual(known,{})
        duplicates = '{0,{0,{"B",1},2,'+key+',{"B",0},'+key+',{"B",1}}}'
        self.assertIsNone(legacy.role_visibility(native.Parser(duplicates).documents()[0]))

    def test_account_type_conditional_rule_requires_the_enterprise_type_and_value(self):
        body = (f'<conditionalAppearance xmlns="{conditional.SETTINGS[1:-1]}" '
                f'xmlns:core="{conditional.CORE}" xmlns:xsi="{xml_qnames.XSI[1:-1]}" '
                f'xmlns:ent="{conditional.ENTERPRISE}"><item><selection/><filter>'
                '<item xsi:type="FilterItemComparison"><left xsi:type="core:Field">Account.Kind</left>'
                '<comparisonType>Equal</comparisonType><right xsi:type="ent:AccountType">ActivePassive</right>'
                '</item></filter><appearance/></item></conditionalAppearance>')
        for value in ('ActivePassive','Active','Passive'):
            root,scopes = xml_namespaces.parse(body.replace('>ActivePassive<','>'+value+'<'))
            self.assertEqual(conditional.predicate_paths(root,scopes),{'Account.Kind'})
        for wrong in (body.replace('>ActivePassive<','>Other<'),body.replace(conditional.ENTERPRISE,'urn:other')):
            root,scopes = xml_namespaces.parse(wrong)
            self.assertIsNone(conditional.predicate_paths(root,scopes))

    def test_chart_settings_restore_requires_matching_owner_and_rebuild_time(self):
        data,records = fixture(GROUP_FIXTURE)
        body = forms.bundle(records[data['form_id']+'.0'])
        attribute = next(row for row in forms.attribute_entries(body) if len(row)==16)
        identity = native.val(attribute[1][0]),native.val(attribute[3])
        attribute[5] = native.Parser(charts.CHART_PATTERN).documents()[0]
        record = [native.atom(0) for _ in range(223)]
        record[0],record[20],record[139] = map(native.atom,(75,8,1429876))
        attribute[14] = [native.atom(0),native.atom(1),native.atom('Chart',True),
            [native.atom('#',True),native.atom(charts.CHART_TYPE),[native.atom(11)],record]]
        raw = native.text_bytes([body])
        projected,settings = charts.project(raw)
        self.assertNotEqual(projected,raw)
        self.assertEqual(settings,{identity:charts.Setting(charts.CHART+'chartType','Line','Bar','1429876')})
        form = (f'<Form xmlns="{forms.NS}" xmlns:ch="{charts.CHART[1:-1]}"><Attributes>'
                f'<Attribute id="{identity[0]}" name="{identity[1]}"><Settings><ch:chartType>Line</ch:chartType>'
                '<ch:rebuildTime>1429876</ch:rebuildTime></Settings></Attribute></Attributes></Form>').encode()
        result = ET.fromstring(charts.restore(form,settings))
        self.assertEqual(next(result.iter(charts.CHART+'chartType')).text,'Bar')
        with self.assertRaisesRegex(ValueError,'differ from the native owner'):
            charts.restore(form.replace(b'1429876',b'1429877'),settings)
        with self.assertRaisesRegex(ValueError,'omitted an owner'):
            charts.restore(form.replace(identity[1].encode(),b'AnotherChart'),settings)

    def test_nested_control_restore_requires_the_command_and_event_owners(self):
        raw = (f'<Form xmlns="{forms.NS}"><ChildItems><ChartField id="1" name="Chart"/>'
               '<Table id="2" name="Goods"><AutoRefresh>true</AutoRefresh></Table>'
               '</ChildItems></Form>').encode()
        controls = (legacy.Control(('1','Chart'),kind='ChartField',events=(('OnValueEdit','EditValue'),)),
                    legacy.Control(('2','Goods'),kind='Table',missing_commands=('EditList',)))
        root = ET.fromstring(legacy.restore_nested_controls(raw,controls))
        self.assertTrue(legacy.matches_controls(root,controls))
        self.assertEqual(next(root.iter(forms.Q+'Event')).text,'EditValue')
        table, = root.iter(forms.Q+'Table')
        self.assertEqual(table[0].tag,forms.Q+'CommandSet')
        with self.assertRaisesRegex(ValueError,'omitted an owner'):
            legacy.restore_nested_controls(raw.replace(b'name="Goods"',b'name="AnotherTable"'),controls)

    def test_root_event_alias_requires_the_verified_native_handler(self):
        data,records = fixture(GROUP_FIXTURE)
        body = forms.bundle(records[data['form_id']+'.0'])
        event, = legacy.ROOT_EVENT_ALIASES
        handler = 'HandleReopen'
        body[1].append(native.Parser('{1,'+event+',"'+handler+'",1,0,'+event+',0,1}').documents()[0])
        source = native.text_bytes([body])
        raw = (f'<Form xmlns="{forms.NS}" version="2.21"><Events><Event name="{event}">{handler}</Event>'
               '</Events></Form>').encode()
        restored = legacy.restore_root_events(raw,ET.fromstring(raw),source)
        event_node, = ET.fromstring(restored).iter(forms.Q+'Event')
        self.assertEqual((event_node.get('name'),event_node.text),('OnReopenFromOtherServer',handler))
        wrong = raw.replace(handler.encode(),b'AnotherHandler')
        with self.assertRaisesRegex(ValueError,'differs from the native handler'):
            legacy.restore_root_events(wrong,ET.fromstring(wrong),source)
        missing = re.sub(rb'<Events>.*</Events>',b'',raw)
        with self.assertRaisesRegex(ValueError,'differs from the native handler'):
            legacy.restore_root_events(missing,ET.fromstring(missing),source)
        body[1][-1][-1] = native.atom(0)
        with self.assertRaisesRegex(ValueError,'differs from the native handler'):
            legacy.restore_root_events(raw,ET.fromstring(raw),native.text_bytes([body]))

    def test_palette_substitution_checks_value_and_namespace(self):
        raw = (f'<Form xmlns="{forms.NS}" xmlns:pal="{legacy.PALETTE}"><ChildItems>'
               '<Button id="2" name="Card"><HorizontalStretch>true</HorizontalStretch>'
               '<BackColor>pal:Blue</BackColor></Button>'
               '</ChildItems></Form>').encode()
        proof = (legacy.Control(('2','Card'),kind='Button',properties=(('BackColor','pal:Purple'),),
                                substituted_properties=(('BackColor','pal:Blue'),)),)
        self.assertEqual(legacy.restore_control_properties(raw,ET.fromstring(raw),proof),
                         raw.replace(b'pal:Blue',b'pal:Purple'))
        for wrong in (raw.replace(b'pal:Blue',b'pal:Gray'),raw.replace(legacy.PALETTE.encode(),b'urn:wrong')):
            with self.assertRaisesRegex(ValueError,'differs from the native button palette'):
                legacy.restore_control_properties(wrong,ET.fromstring(wrong),proof)

    def test_show_title_and_visibility_corrections_require_verified_owners(self):
        data,records = fixture(GROUP_FIXTURE)
        raw = form_with_group_and_progress(records[data['form_id']+'.0'])
        proof = legacy.project(raw,strict=True)[1]
        original = base64.b64decode(data['files'][data['path']])
        source = original.replace('InputField name="КоличествоДней"'.encode(),
                                  'ProgressBarField name="КоличествоДней"'.encode(),1)
        start = source.index(b'<ProgressBarField')
        close = source.index(b'</InputField>',start)
        source = source[:close]+source[close:].replace(b'</InputField>',b'</ProgressBarField>',1)
        candidate = ET.fromstring(source)
        actual = legacy.restore_control_properties(source,candidate,proof)
        root = ET.fromstring(actual)
        titles = {node.get('name'):node.findtext(forms.Q+'ShowTitle') for node in root.iter(forms.Q+'UsualGroup')}
        self.assertEqual(titles,{'ГруппаКоличествоДней':None,'ГруппаИнтервалПроверки':'false'})
        progress, = root.iter(forms.Q+'ProgressBarField')
        self.assertEqual(progress.findtext(forms.Q+'Visible'),'false')
        conflicting = actual.replace(b'<Visible>false</Visible>',b'<Visible>true</Visible>')
        with self.assertRaisesRegex(ValueError,'differs from the native form property: Visible'):
            legacy.restore_control_properties(conflicting,ET.fromstring(conflicting),proof)

    def test_input_mode_restore_uses_exact_field_and_rejects_conflicting_xml(self):
        data,records = fixture(GROUP_FIXTURE)
        path = data['path']
        original = base64.b64decode(data['files'][path])
        source = records[data['form_id']+'.0']
        for slot,code in ((60,2),(63,16),(70,6)):
            source = form_with_input_option(source,slot,code)
        proof = legacy.project(source,strict=True)[1]
        restored = legacy.restore_control_properties(original,ET.fromstring(original),proof)
        field, = (node for node in ET.fromstring(restored).iter(forms.Q+'InputField')
                  if node.get('name')=='КоличествоДней')
        self.assertEqual(field.findtext(forms.Q+'SpecialTextInputMode'),'DigitsAndPunctuation')
        self.assertEqual(field.findtext(forms.Q+'AutofillHint'),'Email')
        self.assertEqual(field.findtext(forms.Q+'TimeChoiceMode'),'Interval15Minutes')
        names = [node.tag.removeprefix(forms.Q) for node in field]
        self.assertLess(names.index('SpecialTextInputMode'),names.index('AutofillHint'))
        self.assertLess(names.index('TimeChoiceMode'),names.index('ContextMenu'))
        conflicting = restored.replace(b'>DigitsAndPunctuation</SpecialTextInputMode>',
                                       b'>PhoneNumber</SpecialTextInputMode>')
        with self.assertRaisesRegex(ValueError,'differs from the native form property'):
            legacy.restore_control_properties(conflicting,ET.fromstring(conflicting),proof)
        missing = original.replace('name="КоличествоДней"'.encode(),b'name="AnotherField"')
        with self.assertRaisesRegex(ValueError,'omitted an owner'):
            legacy.restore_control_properties(missing,ET.fromstring(missing),proof)

    def test_numeric_picture_requires_the_original_typed_native_reference(self):
        data,records = fixture()
        oid, = (oid for oid,row in data['expected'].items() if 'Звонок' in row['path'])
        witnessed, = pictures.NATIVE_LITERAL_REFERENCES
        named, = pictures.NATIVE_TO_NAME
        source = records[oid+'.0'].replace(named[2:],witnessed[2:])
        root = ET.fromstring(f'<Form xmlns="{forms.NS}" xmlns:r="{xml_namespaces.READABLE}">'
                             f'<Picture><r:Ref>{witnessed.decode()}</r:Ref></Picture></Form>')
        self.assertTrue(legacy.valid_output(root,None,source=source))
        self.assertFalse(legacy.valid_output(root,None,source=records[oid+'.0']))
        mismatched = source.replace(b'{0,'+witnessed[2:],b'{1,'+witnessed[2:])
        self.assertFalse(legacy.valid_output(root,None,source=mismatched))
        root.append(root[0])
        self.assertFalse(legacy.valid_output(root,None,source=source))

    def test_revision_4_column_group_requires_the_witnessed_property_record(self):
        data,records = fixture(TABLE59_FIXTURE)
        raw = form_with_legacy_column_group(records[data['form_id']+'.0'])
        updated,proof = legacy.project_column_groups(raw)
        self.assertNotEqual(raw,updated)
        self.assertEqual([item.identity for item in proof], [('1','Список')])
        changed = raw.replace(b'{4,2,1,1,3,',b'{4,2,1,1,5,',1)
        self.assertNotEqual(raw,changed)
        self.assertEqual(legacy.project_column_groups(changed),(changed,()))

    def test_conditional_appearance_is_verified_separately_from_declared_attributes(self):
        data,records = fixture(GROUP_FIXTURE)
        root = ET.fromstring(base64.b64decode(data['files'][data['path']]))
        body = forms.bundle(records[data['form_id']+'.0'])
        table = body[3]
        count = len(forms.attribute_entries(body))
        dcs = legacy.DCS_SETTINGS
        storage = (f'<Settings xmlns="{dcs[1:-1]}"><conditionalAppearance>'
                   '<item><filter/></item></conditionalAppearance></Settings>').encode()
        slot = native.Parser('{#base64:'+base64.b64encode(storage).decode()+'}').documents()[0]
        chain = [native.atom(1),[native.atom(1)]]
        table[2+count:] = [native.atom(0),native.atom(1),native.atom('Flag',True),native.atom('Flag',True),chain,chain,slot]
        raw = native.text_bytes([body])
        attrs = root.find(forms.Q+'Attributes')
        self.assertFalse(legacy.verified_attributes(root,raw))
        section = ET.SubElement(attrs,forms.Q+'ConditionalAppearance')
        rule = ET.SubElement(section,dcs+'item')
        ET.SubElement(rule,dcs+'filter')
        self.assertTrue(legacy.verified_attributes(root,raw))
        ET.SubElement(section,dcs+'item')
        self.assertFalse(legacy.verified_attributes(root,raw))
        section.remove(section[-1])
        attrs[0].set('id','999')
        self.assertFalse(legacy.verified_attributes(root,raw))

    def test_collapsed_group_representation_requires_an_existing_control(self):
        data,records = fixture(GROUP_FIXTURE)
        root = ET.fromstring(base64.b64decode(data['files'][data['path']]))
        first = next(root.iter(forms.Q+'UsualGroup'))
        identity = first.get('id'),first.get('name')
        with self.assertRaisesRegex(ValueError,'Unsupported managed form property value'):
            form_layout_properties.apply_xml(records[data['form_id']+'.0'],
                {(identity,'CollapsedRepresentationItem'):'UnregisteredControl'})

    def test_picture_spelling_requires_typed_xml_and_native_reference(self):
        raw = (f'<Form xmlns="{forms.NS}" xmlns:r="{xml_namespaces.READABLE}">'
               '<Picture><r:Ref> StdPicture.StartVideoconference </r:Ref></Picture>'
               '<Other><r:Ref>StdPicture.StartVideoconference</r:Ref></Other>'
               '</Form>').encode()
        projected = pictures.compiler_source(raw)
        numeric = b'0:e7f605f9-53d4-4e07-b56a-4715dc3a3e50'
        self.assertEqual(projected.count(numeric),1)
        self.assertEqual(pictures.restore(projected,lambda: b'{4,{1,'+numeric[2:]+b'},""}'),projected)
        self.assertEqual(pictures.restore(projected,lambda: b'{4,{},"{0,'+numeric[2:]+b'}"}'),projected)
        self.assertEqual(pictures.restore(projected,lambda: b'{4,{0,'+numeric[2:]+b'},""}'),raw)

    def test_projection_refuses_a_modified_implicit_selection_bar(self):
        _,records = fixture()
        raw = next(raw for key,raw in records.items() if key.endswith('.0') and legacy.project(raw))
        body = forms.bundle(raw)
        count = int(native.val(body[1][23]))
        field = body[1][23+2*count]
        field[63][2] = native.atom(1)
        self.assertIsNone(legacy.project(native.text_bytes([body])))
