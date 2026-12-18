"""Whole-directory planning includes streams and binds the source to the server."""
import json,shutil,sys,tempfile,unittest,uuid
from pathlib import Path
from xml.etree import ElementTree as E
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.exports import configuration_export as export
from crs_tools.metadata import metadata_structure
from crs_tools.repository import metadata_context
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import metadata_identifiers as ids


class ConfigurationExportTests(unittest.TestCase):
    def test_replacements_require_both_a_retired_and_a_created_owner(self):
        source=[('old','same'),('old','incoming'),('moved','outgoing'),('old','gone')]
        target=[('new','same'),('moved','incoming'),('new','outgoing'),('new','added')]
        self.assertEqual(export.replaced_object_paths(['old'],['new'],source,target),{'same'})
        with self.assertRaisesRegex(ValueError,'retained object'):
            export.replaced_object_paths(['moved'],['moved'],source,target)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.dir=Path(self.temp.name)
        self.old=self.dir/'old';self.new=self.dir/'new';self.old.mkdir()
        fixture=json.loads(Path(__file__).with_name('fixtures').joinpath('native_register_collections_851.json').read_text(encoding='utf-8'))
        self.context=fixture['request']['context'];self.objects=metadata_context.context_objects(self.context);self.fixture=fixture;self.paths={}
        root_id=next(oid for oid,d in self.objects.items() if s.val(d[0][3])==s.ZERO)
        def write(oid,path):
            m=self.objects[oid][0];kind=ids.class_labels()[s.val(m[2])];tag='Form' if kind.endswith('Form') else kind
            doc=E.Element(export.Q+'MetaDataObject',version='2.21');obj=E.SubElement(doc,export.Q+tag,uuid=oid);props=E.SubElement(obj,export.Q+'Properties')
            E.SubElement(props,export.Q+'Name').text=s.val(m[9]);E.SubElement(props,export.Q+'Comment').text='Original'
            if oid==fixture['request']['parent_id']:
                from crs_tools.metadata.forms import native_form_profiles
                from crs_tools.changes import xml_compare
                props.clear()
                body=s.Parser(fixture['owner_before']).documents()[0]
                common=native_form_profiles.owner_common(body,kind)
                E.SubElement(props,export.Q+'Name').text=s.val(common[2])
                E.SubElement(props,export.Q+'Comment').text=s.val(common[4])
            children=E.SubElement(obj,export.Q+'ChildObjects')
            for child,cls in metadata_context.children(m):
                label=ids.class_labels()[cls];ct='Form' if label.endswith('Form') else label
                name=s.val(self.objects[child][0][9]);E.SubElement(children,export.Q+ct).text=name
                prefix=Path('') if oid==root_id else path.with_suffix('')
                write(child,prefix/metadata_structure.folder(ct)/(name+'.xml'))
            file=self.old/path;file.parent.mkdir(parents=True,exist_ok=True);file.write_bytes(E.tostring(doc,encoding='utf-8'));self.paths[oid]=path
            if tag=='Form':
                companion=file.with_suffix('')/'Ext';companion.mkdir(parents=True);(companion/'Form.xml').write_text('<Form/>',encoding='utf-8')
                (companion/'Form').mkdir();(companion/'Form/Module.bsl').write_text('// original',encoding='utf-8')
            if tag=='Template':
                companion=file.with_suffix('')/'Ext';companion.mkdir(parents=True);(companion/'Template.bin').write_bytes(b'original')
        write(root_id,Path('Configuration.xml'))
        info=E.Element(export.D+'ConfigDumpInfo',format='Hierarchical',version='2.21');versions=E.SubElement(info,export.D+'ConfigVersions')
        for oid,d in self.objects.items():
            m=d[0];E.SubElement(versions,export.D+'Metadata',id=oid,configVersion=uuid.UUID(s.val(m[8])).bytes_le.hex()+'00000000')
            for i in range(1,len(m[11]),2):E.SubElement(versions,export.D+'Metadata',id=s.val(m[11][i]),configVersion=uuid.UUID(s.val(m[11][i+1])).bytes_le.hex()+'00000000')
        (self.old/'ConfigDumpInfo.xml').write_bytes(E.tostring(info,encoding='utf-8'));shutil.copytree(self.old,self.new)

    def plan(self):return export.plan(dict(directory=str(self.new),baseline_directory=str(self.old),context=self.context))

    def test_unchanged_export_skips_unsupported_but_version_verified_classes(self):
        result=self.plan();self.assertEqual(result['operations'],[]);self.assertEqual(result['unchanged_count'],len(self.objects))

    def test_root_resource_plan_reports_only_its_real_path(self):
        name='Ext/ParentConfigurations.bin'
        for path in (self.old/name,self.new/name):
            path.parent.mkdir()
            path.write_bytes(b'original vendor list')
        self.assertEqual(self.plan()['operations'],[])
        (self.new/name).write_bytes(b'changed vendor list')
        for change in ('modified','added','removed'):
            with self.subTest(change=change):
                if change=='added':(self.old/name).unlink()
                if change=='removed':(self.new/name).replace(self.old/name)
                operation,=self.plan()['operations']
                self.assertEqual(operation['kind'],'Configuration')
                self.assertEqual(operation['changed_files'],[name])

    def test_formatting_only_changes_do_not_capture_objects_but_fingerprints_stay_raw(self):
        for path in self.new.rglob('*'):
            if not path.is_file():continue
            if path.suffix=='.xml':
                tree=E.parse(path);E.indent(tree,space='   ');tree.write(path,encoding='utf-8')
            elif path.suffix=='.bsl':
                path.write_bytes(b'\xef\xbb\xbf'+path.read_bytes()+b'\r\n')
                original=(self.old/path.relative_to(self.new));original.write_bytes(original.read_bytes()+b'\n')
        result=self.plan()
        self.assertEqual(result['operations'],[])
        self.assertEqual(result['capture_ids'],[])
        self.assertNotEqual(result['target_fingerprint'],result['baseline_fingerprint'])

    def test_inventory_keeps_original_xml_for_namespace_qualified_type_values(self):
        from crs_tools.changes import metadata_type_references as references
        path=self.new/'Configuration.xml';tree=E.parse(path);root=tree.getroot()
        root.set('xmlns:project',references.CONFIG_NAMESPACE)
        props=root[0].find(export.Q+'Properties');node=E.SubElement(props,export.Q+'Type')
        E.SubElement(node,'{http://v8.1c.ru/8.1/data/core}Type').text='project:CatalogRef.Test'
        tree.write(path,encoding='utf-8')
        _,_,_,record=export.inventory(self.new)
        self.assertEqual(record['xml'],path.read_text(encoding='utf-8'))
        self.assertEqual(references.required(record['xml']),{'cfg:CatalogRef.Test'})
        with self.assertRaisesRegex(ValueError,'Unbound XML type QName'):
            references.required(E.tostring(record['node'],encoding='unicode'))

    def test_xml_and_module_changes_select_their_owners_despite_stale_dumpinfo(self):
        owner=self.fixture['request']['parent_id'];form=self.fixture['remaining_form_id']
        path=self.new/self.paths[owner];top=E.parse(path)
        top.getroot()[0].find(export.Q+'Properties/'+export.Q+'Comment').text='Changed'
        top.write(path,encoding='utf-8')
        module=(self.new/self.paths[form]).with_suffix('')/'Ext/Form/Module.bsl';module.write_text('// changed',encoding='utf-8')
        result=self.plan();self.assertEqual({v['object_id'] for v in result['operations']},{owner,form})
        self.assertEqual(len(result['xml_paths']),2);self.assertNotEqual(result['target_fingerprint'],result['baseline_fingerprint'])

    def test_binary_template_content_is_attributed_to_the_template(self):
        oid=self.fixture['template_id'];path=(self.new/self.paths[oid]).with_suffix('')/'Ext/Template.bin';path.write_bytes(bytes(range(256)))
        result=self.plan();self.assertEqual(len(result['operations']),1)
        self.assertEqual(result['operations'][0]['object_id'],oid)
        self.assertEqual(result['operations'][0]['changed_files'],[path.relative_to(self.new).as_posix()])

    def test_creation_is_reported_alongside_the_changed_root(self):
        oid='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee';path=self.new/'Constants/NewConstant.xml';path.parent.mkdir()
        top=E.Element(export.Q+'MetaDataObject',version='2.21');obj=E.SubElement(top,export.Q+'Constant',uuid=oid);props=E.SubElement(obj,export.Q+'Properties')
        E.SubElement(props,export.Q+'Name').text='NewConstant';path.write_bytes(E.tostring(top,encoding='utf-8'))
        root=self.new/'Configuration.xml';doc=E.parse(root);E.SubElement(doc.getroot()[0].find(export.Q+'ChildObjects'),export.Q+'Constant').text='NewConstant';doc.write(root,encoding='utf-8')
        result=self.plan();self.assertEqual(result['new_ids'],[oid]);self.assertEqual(len(result['operations']),2)
        self.assertEqual(next(op for op in result['operations'] if op['object_id']==oid)['operation'],'Создание')

    def test_deleted_form_requires_consistent_owner_and_has_an_explicit_plan_entry(self):
        oid=self.fixture['remaining_form_id'];path=self.new/self.paths[oid]
        assert self.new.resolve() in path.with_suffix('').resolve().parents
        path.unlink();shutil.rmtree(path.with_suffix(''))
        with self.assertRaisesRegex(ValueError,'Missing or inconsistent'):self.plan()
        owner=self.new/self.paths[self.fixture['request']['parent_id']];top=E.parse(owner);children=top.getroot()[0].find(export.Q+'ChildObjects')
        children.remove(next(node for node in children if node.tag==export.Q+'Form' and node.text==s.val(self.objects[oid][0][9])))
        top.write(owner,encoding='utf-8');result=self.plan();self.assertEqual(result['removed_ids'],[oid])
        self.assertIn('Удаление',[op['operation'] for op in result['operations']])

    def test_stale_baseline_is_rejected_and_companions_are_delegated_to_compiler(self):
        info=self.old/'ConfigDumpInfo.xml';saved=info.read_bytes();top=E.parse(info);node=top.getroot().find('.//'+export.D+'Metadata');node.set('configVersion','f'*40);top.write(info)
        with self.assertRaisesRegex(ValueError,'versions differ'):self.plan()
        info.write_bytes(saved);owner=self.new/self.paths[self.fixture['request']['parent_id']];ext=owner.with_suffix('')/'Ext';ext.mkdir(exist_ok=True)
        (ext/'Unsupported.xml').write_text('<Unsupported/>',encoding='utf-8')
        self.assertTrue(any(name.endswith('Unsupported.xml') for op in self.plan()['operations'] for name in op.get('changed_files',[])))

    def test_incomplete_source_or_duplicate_uuid_is_rejected(self):
        form=self.old/self.paths[self.fixture['remaining_form_id']];form.unlink()
        with self.assertRaisesRegex(ValueError,'Missing or inconsistent'):self.plan()
        form.write_bytes((self.new/self.paths[self.fixture['remaining_form_id']]).read_bytes());duplicate=self.new/'Duplicate.xml';duplicate.write_bytes(form.read_bytes())
        with self.assertRaisesRegex(ValueError,'Duplicate export'):self.plan()

    def test_missing_form_contents_in_both_folders_cannot_look_unchanged(self):
        oid=self.fixture['remaining_form_id']
        for directory in (self.old,self.new):((directory/self.paths[oid]).with_suffix('')/'Ext/Form.xml').unlink()
        with self.assertRaisesRegex(ValueError,'missing Form.xml'):self.plan()

    def rename(self,oid,name):
        path=self.new/self.paths[oid];top=E.parse(path);old=top.getroot()[0].findtext(export.Q+'Properties/'+export.Q+'Name')
        top.getroot()[0].find(export.Q+'Properties/'+export.Q+'Name').text=name
        parent=s.val(self.objects[oid][0][3]);owner=E.parse(self.new/self.paths[parent]);tag=top.getroot()[0].tag
        next(node for node in owner.getroot()[0].find(export.Q+'ChildObjects') if node.tag==tag and node.text==old).text=name
        owner.write(self.new/self.paths[parent],encoding='utf-8')
        target=path.with_name(name+'.xml');top.write(target,encoding='utf-8');path.unlink()
        directory=path.with_suffix('')
        if directory.exists():
            assert self.new.resolve() in directory.resolve().parents
            directory.rename(target.with_suffix(''))
        return target

    def test_owner_rename_plans_relocation_of_unchanged_children(self):
        oid=self.fixture['request']['parent_id'];target=self.rename(oid,'RenamedRegister')
        result=self.plan();self.assertEqual(result['removed_ids'],[]);self.assertEqual(result['new_ids'],[])
        root=next(key for key,docs in self.objects.items() if s.val(docs[0][3])==s.ZERO)
        children={key for key,docs in self.objects.items() if s.val(docs[0][3])==oid}
        operations={op['object_id']:op for op in result['operations']}
        self.assertEqual(set(operations),{root,oid}|children)
        self.assertEqual(next(op for op in result['operations'] if op['object_id']==oid)['changed_files'],[target.relative_to(self.new).as_posix()])
        for child in children:
            self.assertTrue(operations[child]['relocated'])
            self.assertEqual(operations[child]['changed_files'],[])
        self.assertEqual(result['unchanged_count'],len(self.objects)-len(operations))

    def test_form_rename_keeps_its_module_and_interface_as_unchanged_companions(self):
        oid=self.fixture['remaining_form_id'];target=self.rename(oid,'RenamedForm');result=self.plan()
        old=self.paths[oid].with_suffix('')/'Ext/Form/Module.bsl'
        new=target.relative_to(self.new).with_suffix('')/'Ext/Form/Module.bsl'
        self.assertEqual(result['renamed_paths'][old.as_posix()],new.as_posix())
        operation=next(op for op in result['operations'] if op['object_id']==oid)
        self.assertEqual(operation['changed_files'],[target.relative_to(self.new).as_posix()])
        self.assertNotIn('clear_module_text',operation)
        self.assertNotIn('removed_modules',operation)
        module=target.with_suffix('')/'Ext/Form/Module.bsl';module.write_text('// changed after rename',encoding='utf-8')
        operation=next(op for op in self.plan()['operations'] if op['object_id']==oid)
        self.assertIn(module.relative_to(self.new).as_posix(),operation['changed_files'])



if __name__=='__main__':unittest.main()
