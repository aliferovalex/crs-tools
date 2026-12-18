"""Native accounting flags use separate object and subkonto column scopes."""
import base64,copy,json,os,sys,unittest,uuid,zlib
from pathlib import Path
from xml.etree import ElementTree as E
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.metadata import compiled_graph as graph
from crs_tools.changes import compiled_metadata as compiled
from crs_tools.metadata.forms import native_form_reader as forms
from crs_tools.formats import native_metadata as s


Q='{http://v8.1c.ru/8.3/MDClasses}'


def lists(value):
    if isinstance(value,list):
        yield value
        for child in value:yield from lists(child)


def linked_register(chart_name,name,*,flags=True):
    from crs_tools.metadata import native_object_profiles
    from crs_tools.formats import xml_namespaces

    q=Q
    path=Path(__file__).with_name('fixtures')/'ibcmd_indexes/AccumulationRegisterAggregatesOwner.xml'
    raw=path.read_text(encoding='utf-8-sig')
    root,scopes=xml_namespaces.parse(raw)
    owner=root[0];oid=str(uuid.uuid4())
    owner.tag=q+'AccountingRegister';owner.set('uuid',oid)
    layout=native_object_profiles.layout('AccountingRegister')
    header=owner.find(q+'InternalInfo');header.clear()
    for category in layout['generated_categories']:
        node=E.SubElement(header,graph.XR+'GeneratedType',name='AccountingRegister'+category+'.'+name,category=category)
        for field in ('TypeId','ValueId'):E.SubElement(node,graph.XR+field).text=str(uuid.uuid4())
    props=owner.find(q+'Properties');props.clear()
    E.SubElement(props,q+'Name').text=name
    E.SubElement(props,q+'Synonym');E.SubElement(props,q+'Comment')
    for field,value in layout['defaults'].items():
        if field=='Correspondence':E.SubElement(props,q+'ChartOfAccounts').text=chart_name
        E.SubElement(props,q+field).text=value
    children=owner.find(q+'ChildObjects')
    resource=children.find(q+'Resource')
    dimension=children.find(q+'Dimension')
    children[:]=[resource,dimension]
    for member in children:
        member.set('uuid',str(uuid.uuid4()))
        fields=member.find(q+'Properties')
        addition=[('Balance','true'),('AccountingFlag',chart_name+'.AccountingFlag.FlagBool' if flags else None)]
        if member is resource:
            where=list(fields).index(fields.find(q+'FullTextSearch'))
            addition.append(('ExtDimensionAccountingFlag',chart_name+'.ExtDimensionAccountingFlag.FlagBool' if flags else None))
        else:
            fields.remove(fields.find(q+'UseInTotals'))
            where=list(fields).index(fields.find(q+'DenyIncompleteValues'))
        for offset,(field,value) in enumerate(addition):
            node=E.Element(q+field);node.text=value;fields.insert(where+offset,node)
    return oid,xml_namespaces.render(root,raw,scopes)


class AccountFlagFormsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        saved=json.loads(Path(__file__).with_name('fixtures').joinpath('native_account_flag_forms.json').read_text())
        cls.cases={r['phase']:r for r in json.loads(zlib.decompress(base64.b64decode(saved['zlib'])))['cases']}

    def body(self,phase):return s.Parser(self.cases[phase]['body']).documents()[0]

    def test_complete_native_forms_validate_for_every_operation(self):
        for phase,case in self.cases.items():
            with self.subTest(phase=phase):
                compiled.validate_form_interface(case['form_xml'],self.body(phase),'ChartOfAccounts',case['interface'].encode(),{})

    def test_both_scopes_bind_native_flag_uuids_and_all_five_types(self):
        body=self.body('enabled');paths=forms.object_paths(body,'ChartOfAccounts');native=list(lists(s.Parser(self.cases['enabled']['interface']).documents()))
        for slot,prefix,controlprefix in [(8,'Object.','Account'),(9,'Object.ExtDimensionTypes.','Dimension')]:
            for flag in body[slot][2:]:
                common=flag[0][1][1][1];name=s.val(common[2]);oid=s.val(common[1][2]);key=prefix+name
                expected=('{2,{1},{0,'+oid+'}}' if slot==8 else '{3,{1},{-12},{0,'+oid+'}}')
                self.assertEqual(s.render(paths[key]),expected)
                control=next(row for row in native if any(isinstance(v,s.Atom) and v.quoted and s.val(v)==controlprefix+name for v in row))
                self.assertEqual(sum(s.render(row)==expected for row in lists(control)),1)
                self.assertEqual(paths.types[key],dict(FlagBool='B',FlagNumber='N',FlagString='S',FlagDate='D',FlagRef='#')[name])

    def test_identical_names_in_distinct_scopes_are_not_ambiguous(self):
        paths=forms.object_paths(self.body('enabled'),'ChartOfAccounts')
        for suffix in ('Bool','Number','String','Date','Ref'):
            self.assertNotEqual(s.render(paths['Object.Flag'+suffix]),s.render(paths['Object.ExtDimensionTypes.Flag'+suffix]))

    def test_rename_preserves_uuid_bindings_in_both_scopes(self):
        before=forms.object_paths(self.body('enabled'),'ChartOfAccounts');after=forms.object_paths(self.body('rename'),'ChartOfAccounts')
        for prefix in ('Object.','Object.ExtDimensionTypes.'):
            self.assertNotIn(prefix+'FlagBool',after)
            self.assertEqual(s.render(before[prefix+'FlagBool']),s.render(after[prefix+'RenamedFlagBool']))
        with self.assertRaisesRegex(ValueError,'unavailable final DataPath'):
            compiled.validate_form_paths(self.cases['enabled']['form_xml'],self.body('rename'),'ChartOfAccounts')

    def test_removal_drops_both_flag_paths_and_rejects_stale_form(self):
        paths=forms.object_paths(self.body('remove'),'ChartOfAccounts')
        self.assertNotIn('Object.FlagRef',paths);self.assertNotIn('Object.ExtDimensionTypes.FlagRef',paths)
        with self.assertRaisesRegex(ValueError,'unavailable final DataPath'):
            compiled.validate_form_paths(self.cases['enabled']['form_xml'],self.body('remove'),'ChartOfAccounts')

    def test_disabling_subkonto_hides_nested_flags_but_keeps_object_flags(self):
        body=self.body('disabled');paths=forms.object_paths(body,'ChartOfAccounts')
        self.assertEqual(len(body[9])-2,5)
        self.assertFalse(any(key.startswith('Object.ExtDimensionTypes') for key in paths))
        for suffix in ('Bool','Number','String','Date','Ref'):self.assertIn('Object.Flag'+suffix,paths)

    def test_flag_uuid_cannot_be_reused_across_scopes_even_when_disabled(self):
        for phase in ('enabled','disabled'):
            body=copy.deepcopy(self.body(phase));body[9][2][0][1][1][1][1][2]=body[8][2][0][1][1][1][1][2]
            with self.assertRaisesRegex(ValueError,'Duplicate or invalid register field identity'):
                forms.object_paths(body,'ChartOfAccounts')

    def test_flags_cannot_shadow_standard_fields_or_columns(self):
        for slot,name,error in [(8,'Code','shadows a standard field'),(9,'LineNumber','shadows a standard column'),(9,'turnoversonly','shadows a standard column')]:
            body=copy.deepcopy(self.body('enabled'));body[slot][2][0][1][1][1][2]=s.atom(name,True)
            with self.assertRaisesRegex(ValueError,error):forms.object_paths(body,'ChartOfAccounts')

    def test_wrong_flag_collection_class_or_count_is_rejected(self):
        for phase in ('enabled','disabled'):
            for slot in (8,9):
                for index,value in [(0,s.atom(s.ZERO)),(1,s.atom(0))]:
                    body=copy.deepcopy(self.body(phase));body[slot][index]=value
                    with self.assertRaisesRegex(ValueError,'Invalid register field collection'):
                        forms.object_paths(body,'ChartOfAccounts')

    def test_common_identity_index_proves_all_declared_flag_features(self):
        q='{http://v8.1c.ru/8.3/MDClasses}'
        for phase,case in self.cases.items():
            records={r['id']:dict(r,node=E.fromstring(r['xml'])[0]) for r in case['records']};image={k:v.encode('utf-8-sig') for k,v in case['image'].items()};index=graph.TypeIndex(records,image);node=E.fromstring(case['xml'])[0];oid=node.get('uuid')
            expected={n.get('uuid') for n in node.iter() if n.tag in (q+'AccountingFlag',q+'ExtDimensionAccountingFlag')}
            self.assertEqual(set(index.facts(oid).features),expected)

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_recovery_preserves_chart_flags_and_other_exported_files(self):
        from crs_tools.formats import cf_records
        from crs_tools.build import ibcmd_backend
        from crs_tools.runtime import resource_limits
        from crs_tools.changes import xml_compare

        executable=os.environ['CRS_IBCMD_TEST_EXE']
        config=dict(compiler=dict(backend='ibcmd',executable=executable))
        platform='8.5.1.1529'
        with ibcmd_backend.Compiler(config,base_free=True) as compiler:
            for name,case in self.cases.items():
                with self.subTest(name=name):
                    work=compiler.work/name
                    work.mkdir()
                    source=work/'native.cf'
                    cf_records.write_cf(source,{key:value.encode('utf-8-sig') for key,value in case['image'].items()})
                    digest=resource_limits.file_digest(source)
                    baseline=work/'stock'
                    original=compiler._stock_export(source,baseline,platform,allow_partial=True,indexed=False)
                    output=work/'recovered'
                    repaired=compiler.export_configuration(source,output,platform,indexed=True)
                    chart=next(row for row in case['records'] if row['kind']=='ChartOfAccounts')
                    path=chart['path']
                    self.assertTrue(xml_compare.file_equal(path,chart['xml'].encode('utf-8'),(output/path).read_bytes()))
                    chart_row=next(row for row in repaired['export']['storage']['entries'] if row['logical_key']==chart['id'])
                    self.assertEqual(chart_row['outputs'],[path])
                    for row in original['export']['storage']['entries']:
                        for existing in row['outputs']:
                            self.assertEqual((output/existing).read_bytes(),(baseline/existing).read_bytes())
                    self.assertEqual(resource_limits.file_digest(source),digest)
                    index=(output/'.ibcmd/index.tsv').read_text(encoding='utf-8').splitlines()
                    self.assertEqual(index[1],'base\t'+digest)
                    self.assertTrue(any(line.endswith('\t'+path) for line in index))


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class AddressedFlagReplacementTests(unittest.TestCase):
    def test_retired_accounting_flags_rebind_an_unchanged_addressed_register(self):
        from crs_tools.metadata import metadata_structure
        from crs_tools.metadata import native_object_reader
        from crs_tools.changes import partial_structure
        from crs_tools.formats import xml_namespaces
        from test_partial_structure_preparation import PartialStoredPreparationTests,packet_objects

        model=PartialStoredPreparationTests()
        self.addCleanup(model.doCleanups)
        model.setUp()
        working=model.case.working
        q=Q
        config=working/'Configuration.xml'
        root_raw=config.read_text(encoding='utf-8-sig')
        root,root_scopes=xml_namespaces.parse(root_raw)
        declarations=root[0].find(q+'ChildObjects')
        AccountFlagFormsTests.setUpClass()
        records={row['kind']:row for row in AccountFlagFormsTests.cases['enabled']['records']
                 if row['kind'] in ('ChartOfAccounts','ChartOfCharacteristicTypes')}
        for kind,row in records.items():
            raw=row['xml']
            tree,scopes=xml_namespaces.parse(raw)
            children=tree[0].find(q+'ChildObjects')
            children[:]=[node for node in children if node.tag in (q+'AccountingFlag',q+'ExtDimensionAccountingFlag')]
            for prop in tree[0].find(q+'Properties'):
                if '.Form.' in (prop.text or ''):prop.text=None
            path=working/row['path'];path.parent.mkdir(exist_ok=True)
            path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
            E.SubElement(declarations,q+kind).text=row['name']
        chart=records['ChartOfAccounts']
        register_name,unrelated_name='FlagRegister','UnrelatedFlagRegister'
        registers={}
        for name,flags in ((register_name,True),(unrelated_name,False)):
            oid,raw=linked_register('ChartOfAccounts.'+chart['name'],name,flags=flags)
            path=working/'AccountingRegisters'/(name+'.xml');path.parent.mkdir(exist_ok=True)
            path.write_text(raw,encoding='utf-8')
            E.SubElement(declarations,q+'AccountingRegister').text=name
            registers[name]=(oid,path)
        order=[row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        declarations[:]=sorted(declarations,key=lambda item:order.index(item.tag.removeprefix(q)))
        config.write_text(xml_namespaces.render(root,root_raw,root_scopes),encoding='utf-8')
        model.advance(*model.prepare())

        register,register_path=registers[register_name]
        unrelated,unrelated_path=registers[unrelated_name]
        register_xml=register_path.read_bytes()
        unrelated_xml=unrelated_path.read_bytes()
        chart_path=working/chart['path']
        raw=chart_path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(raw)
        replacements={}
        for kind in ('AccountingFlag','ExtDimensionAccountingFlag'):
            node=next(item for item in tree[0].findall(q+'ChildObjects/'+q+kind)
                      if item.findtext(q+'Properties/'+q+'Name')=='FlagBool')
            old=node.get('uuid')
            replacements[old]=str(uuid.uuid4())
            node.set('uuid',replacements[old])
        chart_path.write_text(xml_namespaces.render(tree,raw,scopes),encoding='utf-8')
        dto=model.prepare_addressed(chart['id'],[chart_path],set())
        self.assertEqual(set(dto['changed_ids']),{chart['id'],register})
        self.assertFalse(dto['removed_ids'])
        self.assertFalse(dto['review']['committed'])
        self.assertEqual(dto['review']['retargeted_bodies'][register],sorted(replacements))
        path=register_path.relative_to(working).as_posix()
        self.assertIn('Native record changed: '+path,dto['review']['diff'])
        self.assertNotIn(unrelated_path.name,dto['review']['diff'])
        self.assertEqual(register_path.read_bytes(),register_xml)
        self.assertEqual(unrelated_path.read_bytes(),unrelated_xml)
        packet=packet_objects(dto)
        chart_body=s.Parser(packet[chart['id']][1].decode('utf-8-sig')).documents()[0]
        chart_paths=forms.object_paths(chart_body,'ChartOfAccounts')
        self.assertEqual(chart_paths.types['Object.FlagNumber'],'N')
        self.assertEqual(chart_paths.types['Object.ExtDimensionTypes.FlagRef'],'#')
        body=s.Parser(packet[register][1].decode('utf-8-sig')).documents()
        counts=native_object_reader.metadata_reference_counts(body)
        self.assertEqual(sorted(counts[value] for value in replacements.values()),[1,2])
        self.assertFalse(set(counts)&replacements.keys())
        self.assertNotIn(unrelated,packet)
        old,new=next(iter(replacements.items()))
        damaged=packet[register][1].replace(new.encode('ascii'),old.encode('ascii'),1)
        with self.assertRaisesRegex(ValueError,'did not bind its replacement'):
            partial_structure.verify_stationary_content({register:replacements},model.case.image,{register:damaged})
        partial,compiled=model.prepare()
        self.assertEqual(model.verify_packet(partial,compiled)[register][1],packet[register][1])


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class TypedAccountingFlagPlacementTests(unittest.TestCase):
    def test_complete_packet_creates_typed_flags_and_renames_one_form_field(self):
        from crs_tools.formats import cf_records
        from crs_tools.build import ibcmd_backend
        import shutil
        from crs_tools.formats import xml_namespaces
        from test_configuration_commit import CompleteStandaloneTests

        model=CompleteStandaloneTests()
        model.setUp()
        self.addCleanup(model.doCleanups)
        AccountFlagFormsTests.setUpClass()
        sample=AccountFlagFormsTests.cases['enabled']
        chart=next(row for row in sample['records'] if row['kind']=='ChartOfAccounts')
        chart_id=chart['id']
        target=model.working/chart['path']
        form=next(row for row in sample['records'] if row.get('parent_id')==chart_id and row['kind']=='Form')
        form_path=(model.working/form['path']).with_suffix('')/'Ext/Form.xml'
        config=dict(compiler=dict(backend='ibcmd',executable=model.executable))
        with ibcmd_backend.Compiler(config,base_free=True) as compiler:
            cf=compiler.work/'fixture.cf'
            cf_records.write_cf(cf,{key:value.encode('utf-8-sig') for key,value in sample['image'].items()})
            folder=compiler.work/'xml'
            compiler.export_configuration(cf,folder,model.state['platform'])
            for row in sample['records']:
                if row['kind'] not in ('ChartOfAccounts','ChartOfCharacteristicTypes'):
                    continue
                relative=Path(row['path'])
                (model.working/relative).parent.mkdir(exist_ok=True)
                shutil.copyfile(folder/relative,model.working/relative)
                shutil.copytree((folder/relative).with_suffix(''),(model.working/relative).with_suffix(''))
                model.register_root_child(row['kind'],row['name'])

        dto,packet=model.prepare_and_advance(direct_cache=True)
        self.assertIn(chart_id,dto['new_ids'])
        self.assertIn(form['id'],dto['new_ids'])
        self.assertIn(form['id']+'.0',packet[form['id']][2])
        body=s.Parser(packet[chart_id][1].decode('utf-8-sig')).documents()[0]
        paths=forms.object_paths(body,'ChartOfAccounts')
        for prefix in ('Object.','Object.ExtDimensionTypes.'):
            for suffix,expected in (('Bool','B'),('Number','N'),('String','S'),('Date','D'),('Ref','#')):
                self.assertEqual(paths.types[prefix+'Flag'+suffix],expected)
        previous=s.render(paths['Object.FlagNumber'])
        other=s.render(paths['Object.ExtDimensionTypes.FlagNumber'])

        source=target.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(source)
        name=next(node for node in tree[0].findall(Q+'ChildObjects/'+Q+'AccountingFlag/'+Q+'Properties/'+Q+'Name')
                  if node.text=='FlagNumber')
        name.text='RenamedNumber'
        target.write_text(xml_namespaces.render(tree,source,scopes),encoding='utf-8')
        source=form_path.read_bytes()
        edited=source.replace(b'>Object.FlagNumber<',b'>Object.RenamedNumber<')
        self.assertNotEqual(source,edited)
        form_path.write_bytes(edited)
        dto,packet=model.prepare_and_advance(direct_cache=True)
        self.assertIn(chart_id,dto['changed_ids'])
        self.assertFalse(dto['new_ids'] or dto['removed_ids'])
        body=s.Parser(packet[chart_id][1].decode('utf-8-sig')).documents()[0]
        paths=forms.object_paths(body,'ChartOfAccounts')
        self.assertEqual(s.render(paths['Object.RenamedNumber']),previous)
        self.assertEqual(s.render(paths['Object.ExtDimensionTypes.FlagNumber']),other)


if __name__=='__main__':unittest.main()
