"""Resource omission diagnostics preserve sparse ownership semantics."""
import copy,sys,unittest,uuid
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import partial_form_files


class PartialFormInventoryTests(unittest.TestCase):
    def setUp(self):
        self.data=dict(objects={},entries={},files={});self.forms=[]
        for index,(kind,path) in enumerate((('CommonForm','CommonForms/Main.xml'),('Form','Catalogs/Items/Forms/Item.xml'))):
            oid=str(uuid.UUID(int=index+1));layout=path[:-4]+'/Ext/Form.xml';module=path[:-4]+'/Ext/Form/Module.bsl'
            self.data['objects'][oid]=dict(definition=dict(kind=kind,path=path))
            self.data['entries'][oid]=dict(owner_id=oid,outputs=[path])
            self.data['entries'][oid+'.0']=dict(owner_id=oid,outputs=[layout,module])
            self.data['entries'][oid+'.1']=dict(owner_id=oid,outputs=[path[:-4]+'/Ext/Help.xml'])
            for name in (path,layout,module):self.data['files'][name]=dict(owner_ids=[oid])
            self.forms.append((oid,path,layout,module))

    def test_root_and_owned_forms_keep_their_exact_native_module_bindings(self):
        expected={module:(oid,oid+'.0') for oid,_,_,module in self.forms}
        self.assertEqual(partial_form_files.modules(self.data),expected)

    def test_only_partially_visible_forms_with_a_known_source_module_are_reported(self):
        oid,path,layout,module=self.forms[0]
        self.assertEqual(partial_form_files.unmaterialized_modules(self.data,[]),[])
        self.assertEqual(partial_form_files.unmaterialized_modules(self.data,[path]),[])
        self.assertEqual(partial_form_files.unmaterialized_modules(self.data,[layout]),[])
        self.assertEqual(partial_form_files.unmaterialized_modules(self.data,[path,layout]),[module])
        self.assertEqual(partial_form_files.unmaterialized_modules(self.data,[path,layout,module]),[])
        self.assertEqual(partial_form_files.unmaterialized_modules(self.data,[path,layout],excluded={oid}),[])

    def test_a_module_which_was_never_exported_is_optional(self):
        _,path,layout,module=self.forms[0];self.data['files'].pop(module)
        self.assertEqual(partial_form_files.unmaterialized_modules(self.data,[path,layout]),[])

    def test_an_entry_owner_field_cannot_spoof_native_stream_ownership(self):
        oid,_,layout,module=self.forms[0];foreign=str(uuid.UUID(int=100))+'.0'
        self.data['entries'][foreign]=self.data['entries'].pop(oid+'.0')
        with self.assertRaisesRegex(ValueError,'another object'):partial_form_files.modules(self.data)

    def test_diagnostics_do_not_modify_source_coverage_or_submitted_file_set(self):
        original=copy.deepcopy(self.data);paths={path:dict(sha256='fixture') for _,path,_,_ in self.forms};before=copy.deepcopy(paths)
        partial_form_files.unmaterialized_modules(self.data,paths)
        self.assertEqual(self.data,original);self.assertEqual(paths,before)


if __name__=='__main__':unittest.main()
