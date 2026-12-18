"""Stock bootstrap for creation/deletion preserves unselected packed CF rows."""
import os,re,sys,unittest,uuid
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.metadata import metadata_structure
from crs_tools.exports import configuration_export
from crs_tools.workspace import repository_baseline as baseline
from crs_tools.formats import xml_namespaces
import test_partial_form_modules as fixtures


class SelectionTests(unittest.TestCase):
    def test_only_implicit_consumers_can_be_omitted(self):
        from crs_tools.build.partial_structure_compilation import _verify_selection
        data = {'files': {'removed': {'owner_ids': ['b']}}}
        plan = dict(object_ids=['a','b','c','d'], submitted_files={'edited': {'owner_ids': ['a']}},
                    predefined_body_retargets={'b': {}, 'd': {}})
        references = {'s1': {'owner_id': 'a'}, 's2': {'owner_id': 'c'}}
        for wanted in (['a','b'], ['d','b','a','c']):
            _verify_selection(wanted, data, plan, ['edited'], ['removed'], references)
        for wanted in ([], ['a'], ['b'], ['a','b','b'], ['a','b','unexpected']):
            with self.subTest(wanted=wanted), self.assertRaisesRegex(ValueError, 'complete parent'):
                _verify_selection(wanted, data, plan, ['edited'], ['removed'], references)


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class PartialStoredCompilationTests(unittest.TestCase):
    def setUp(self):
        self.model=fixtures.OptionalPartialFormModuleTests();self.model.setUp();self.addCleanup(self.model.doCleanups)
        self.case=self.model.case;self.root=self.case.materialize('Configuration')

    def compile(self,plan=False,**options):
        return baseline.run(dict(mode='plan_partial' if plan else 'compile_partial',cache_directory=str(self.case.cache.directory),
            baseline_id=self.case.basis['baseline_id'],executable=self.case.compiler,
            output_directory=str(self.case.work/('stored-'+uuid.uuid4().hex)),**options))

    def clone(self,kind,name,*,register=True):
        source_id,source=next((oid,row['definition']['path']) for oid,row in self.case.coverage['objects'].items() if row['definition'] and row['definition']['kind']==kind)
        text=(Path(self.case.basis['baseline_directory'])/source).read_text(encoding='utf-8-sig');root,scopes=xml_namespaces.parse(text);owner=root[0]
        q=configuration_export.Q;old=owner.findtext(q+'Properties/'+q+'Name');identities={owner.get('uuid')}
        for node in owner.iter():
            if node.get('uuid'):identities.add(node.get('uuid'))
            if node.tag=='{http://v8.1c.ru/8.3/xcf/readable}GeneratedType':
                identities.update(child.text for child in node)
        for value in sorted(identities):text=text.replace(value,str(uuid.uuid4()))
        text=text.replace(old,name);root,scopes=xml_namespaces.parse(text);owner=root[0]
        stored={row['xml_name'] for row in metadata_structure.profile(kind)['collections'] if row['storage']=='stored_name'}
        children=owner.find(q+'ChildObjects')
        if children is not None:children[:]=[child for child in children if child.tag.removeprefix(q) not in stored]
        text=xml_namespaces.render(root,text,scopes);path=self.case.working/(metadata_structure.folder(kind)+'/'+name+'.xml')
        path.parent.mkdir(parents=True,exist_ok=True);path.write_text(text,encoding='utf-8')
        old_prefix=source[:-4]+'/';new_prefix=path.relative_to(self.case.working).as_posix()[:-4]+'/'
        for item,row in self.case.coverage['files'].items():
            if not item.startswith(old_prefix) or row['owner_ids']!=[source_id]:continue
            raw=(Path(self.case.basis['baseline_directory'])/item).read_bytes()
            if item.endswith(('.xml','.bsl')):raw=raw.decode('utf-8-sig').replace(old,name).encode('utf-8')
            target=self.case.working/(new_prefix+item[len(old_prefix):]);target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(raw)
        if register:
            text=self.root.read_text(encoding='utf-8-sig');position=text.rfind('</'+kind+'>')+len('</'+kind+'>')
            text=text[:position]+'<'+kind+'>'+name+'</'+kind+'>'+text[position:]
            self.root.write_text(text,encoding='utf-8')
        return owner.get('uuid'),path

    def assert_preserved(self,result):
        _,source=self.case.cache.load_state();before,_=cf_records.record_fingerprints(source);after,_=cf_records.record_fingerprints(result['compiled_cf'])
        changed=set(result['changed_records'])|set(result['removed_records'])|{'versions'}
        self.assertTrue(all(before[key]==after[key] for key in before.keys()-changed))
        self.assertFalse(result['packet_ready']);self.assertFalse(result['committed'])

    def test_new_catalog_compiles_from_complete_parent_and_new_declaration(self):
        oid,_=self.clone('Catalog','NewStoredCatalog');plan=self.compile(True)
        self.assertEqual(plan['new_ids'],[oid]);result=self.compile();self.assertIn(oid,result['added_records'])
        self.assertEqual(result['kind'],'partial-structure-compilation');self.assert_preserved(result)

    def test_root_deletion_removes_the_catalog_record(self):
        from crs_tools.changes import standalone_exchange as exchange

        oid=self.case.ids['Catalog'];name=self.case.coverage['objects'][oid]['definition']['name']
        text=self.root.read_text(encoding='utf-8-sig');self.root.write_text(text.replace('<Catalog>'+name+'</Catalog>',''),encoding='utf-8')
        resource=self.case.working/exchange.PATH
        raw=resource.read_text(encoding='utf-8-sig');tree,scopes=xml_namespaces.parse(raw)
        references=[item for item in tree if item.findtext(exchange.Q+'Metadata')=='Catalog.'+name]
        self.assertTrue(references)
        for item in references:tree.remove(item)
        resource.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        result=self.compile();self.assertIn(oid,result['removed_ids']);self.assertIn(oid,result['removed_records'])
        self.assert_preserved(result)

    def test_common_form_replacement_removes_old_body_and_stream_and_adds_the_whole_new_form(self):
        new,_=self.clone('CommonForm','NewHomeForm')
        oid=self.case.ids['CommonForm'];name=self.case.coverage['objects'][oid]['definition']['name']
        text=self.root.read_text(encoding='utf-8-sig');self.root.write_text(text.replace('<CommonForm>'+name+'</CommonForm>',''),encoding='utf-8')
        homepage=self.case.working/'Ext/HomePageWorkArea.xml'
        homepage.write_text(homepage.read_text(encoding='utf-8-sig').replace(name,'NewHomeForm'),encoding='utf-8')
        result=self.compile();self.assertEqual(result['removed_ids'],[oid]);self.assertIn(oid+'.0',result['removed_records'])
        self.assertEqual(result['new_ids'],[new]);self.assertIn(new+'.0',result['added_records']);self.assert_preserved(result)

    def test_deletion_with_a_retained_homepage_reference_is_refused_by_the_compiler(self):
        oid=self.case.ids['CommonForm'];name=self.case.coverage['objects'][oid]['definition']['name']
        text=self.root.read_text(encoding='utf-8-sig');self.root.write_text(text.replace('<CommonForm>'+name+'</CommonForm>',''),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'names no file|Unresolved compilation-context reference'):self.compile()

    def test_independent_export_rejects_a_lost_parent_registration(self):
        oid,_=self.clone('Catalog','NewStoredCatalog');execute=ibcmd_backend.Compiler.execute
        def lost(driver,*args):
            result=execute(driver,*args)
            if args[:2]==('cf','bootstrap'):
                output=Path(args[3]);before=cf_records.read_records(self.case.cache.load_state()[1],{self.case.ids['Configuration']})
                altered=output.with_suffix('.lost.cf');cf_records.replace_records(output,altered,before);output.unlink();altered.rename(output)
            return result
        with mock.patch.object(ibcmd_backend.Compiler,'execute',lost):
            with self.assertRaisesRegex(ValueError,'differs from whole target|failed to represent|file inventory'):self.compile()


if __name__=='__main__':unittest.main()
