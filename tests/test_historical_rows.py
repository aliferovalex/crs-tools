"""An addressed historical conversion needs a content witness in addition to the report."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from crs_tools.changes import form_layout_properties as layout
from crs_tools.exports import partial_rows
from crs_tools.formats import native_metadata as native, xml_namespaces
from crs_tools.repository.cf_versions import digest
from crs_tools.workspace import historical_rows as rows, historical_xml, native_revision, timing


def form(title, module=''):
    group = '{22,{1,'+layout.ITEM_ID_CLASS+'},0,0,0,5,"Box",{1,1,{"en","'+title+'"}}}'
    return ('{4,{0,'+layout.GROUP_CLASS+','+group+'},"'+module+'",0}').encode('utf-8-sig')


def xml(title):
    return (f'<Form xmlns="{layout.forms.NS}" xmlns:v8="{xml_namespaces.CORE}">'
            '<ChildItems><UsualGroup name="Box" id="1"><Title><v8:item>'
            f'<v8:lang>en</v8:lang><v8:content>{title}</v8:content></v8:item></Title>'
            '</UsualGroup></ChildItems></Form>').encode('utf-8-sig')


class HistoricalRowsTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.root, self.oid = str(uuid4()), str(uuid4())
        self.key = self.oid+'.0'
        self.path = 'CommonForms/Form/Ext/Form.xml'
        self.decl = 'CommonForms/Form.xml'
        self.original = {self.decl:b'declaration',self.path:xml('First')}
        for path,raw in self.original.items():
            dest = self.directory/path
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_bytes(raw)
        self.files = {p:dict(bytes=len(b),sha256=digest(b)) for p,b in self.original.items()}
        self.records = {self.oid:dict(kind='CommonForm',name='Form',path=self.decl)}
        self.routes = {self.key:dict(owner_id=self.oid,codec='ManagedForm',path=self.path)}
        self.header = {'version':b'version','root':('{2,'+self.root+'}').encode('utf-8-sig')}
        self.left, self.right = self.view(1,'First'), self.view(2,'Second')

    def view(self, number, title):
        base = dict(root_id=self.root,platform='8.3.27.1936',repository_id='example',generation='one',
                    entries={k:digest(v) for k,v in self.header.items()})
        records = {self.oid:dict(parent_id=self.root,class_id='form',local='one',externals={self.key:str(number)}),
                   self.root:dict(parent_id=native.ZERO,class_id='configuration',local='two',externals={})}
        packed = {self.key:native.compress(form(title)),self.oid:native.compress(b'owner'),
                  self.root:native.compress(b'root-body')}
        return native_revision.View(base,lambda k:(None,self.header[k]), records,packed,set(packed),number,str(number))

    def selection(self):
        return rows._forms(self.left,self.right,self.records,self.routes,{self.key},self.directory,self.files,None)

    def test_only_confirmed_edits_and_all_companions(self):
        _, paths, expected = self.selection()
        self.assertEqual(paths, {self.decl:self.oid,self.path:self.key})
        self.assertEqual(expected,{self.path:xml('Second')})
        self.assertIsNone(historical_xml.group_titles(form('First'),form('Second','changed'),xml('First')))
        self.assertIsNone(historical_xml.group_titles(form('First'),form('Second'),xml('Other')))
        self.assertEqual(historical_xml.group_titles(form('Second'),form('First'),xml('Second')),xml('First'))

    def test_wrong_version_generation_owner_and_payload(self):
        self.right.number = 3
        with self.assertRaisesRegex(ValueError, 'Foreign historical'):
            self.selection()
        self.right.number = 2
        self.right.source_generation = 'foreign'
        with self.assertRaisesRegex(ValueError, 'Foreign historical'):
            self.selection()
        self.right.source_generation = 'one'
        self.right.packed[self.key] = native.compress(form('Forged'))
        with self.assertRaisesRegex(ValueError, 'Damaged private'):
            self.selection()
        self.right = self.view(2,'Second')
        self.right.state['objects'][self.oid]['parent_id'] = 'another'
        with self.assertRaisesRegex(ValueError,'native registration'):
            self.selection()

    def test_unrelated_scalar_or_body_cannot_be_authorized_by_report(self):
        _,paths,expected = self.selection()
        for path,changed in [(self.path,xml('Second').replace(b'id="1"',b'id="2"')),
                             (self.decl,b'other owner')]:
            with self.subTest(path=path):
                for name,raw in {**self.original,**expected,path:changed}.items():
                    (self.directory/name).write_bytes(raw)
                with self.assertRaisesRegex(ValueError, 'Historical rows differ'):
                    partial_rows._verify({},self.directory,self.records,paths,{},self.original,{},set(),
                                         expected=expected)

    def test_reject_foreign_service_before_conversion(self):
        data,paths,expected = self.selection()
        self.header['version'] = b'changed'
        with patch.object(partial_rows,'verified_conversion') as convert, self.assertRaisesRegex(
                ValueError,'Foreign historical CF header'):
            partial_rows.project(type('Driver',(),dict(work=self.directory))(),data,self.directory,
                self.left.state,self.right.state,self.left.fragment_record,self.right.fragment_record,
                {self.root,self.oid},{self.key},paths,header=self.right.header,expected=expected)
        convert.assert_not_called()
        self.assertNotIn('root',self.right.state['entries'])

    def test_diagnostics_only_count_actual_calls(self):
        with timing.history_routes() as info:
            for n in range(20):
                with timing.reserve(n, {self.oid}, {self.key}, 'unproven_form_projection'):
                    if n % 2:
                        timing.history_call('rows_dir')
            with self.assertRaises(ValueError), timing.reserve(20,{self.oid},{self.key},'unsupported_stream'):
                timing.history_call('restore_context')
                raise ValueError('private')
        self.assertEqual(info['calls'],dict(rows_dir=10,restore_context=1))
        self.assertEqual(len(info['recent']),16)
        self.assertTrue(info['recent'][-1]['failed'])
        self.assertNotIn('private',str(info))

    def test_incomplete_report_is_not_a_proof_for_a_partial_form(self):
        with patch.object(rows.ibcmd,'Driver'), patch.object(partial_rows,'project',return_value=None) as convert:
            result = rows.project(dict(ibcmd='test'),self.left,self.right,self.records,self.routes,
                                  {self.key},self.directory,self.files)
        self.assertIsNone(result)
        convert.assert_called_once()
        self.assertEqual(convert.call_args.kwargs['expected'], {self.path:xml('Second')})
        self.assertEqual(convert.call_args.kwargs['header'], self.right.header)
        self.assertIs(convert.call_args.args[6].__self__,self.right)

    def test_wrong_coverage_and_mutated_source_fail_before_conversion(self):
        with patch.object(partial_rows,'project') as convert:
            with self.assertRaises(ValueError):
                rows.project(dict(ibcmd='test'),self.left,self.right,self.records,self.routes,
                             {self.key},self.directory,self.files,index=dict(entries={
                                 self.key:dict(owner_id='foreign'),self.oid:dict(owner_id='foreign')},objects={}))
            (self.directory/self.path).write_bytes(xml('untracked'))
            with self.assertRaises(ValueError):
                self.selection()
        convert.assert_not_called()
