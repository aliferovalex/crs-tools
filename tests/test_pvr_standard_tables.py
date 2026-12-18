"""Measured standard PVR tables, structured links and compiler fidelity limits."""
import base64,copy,hashlib,json,os,re,sys,unittest,uuid,zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock
from xml.etree import ElementTree as E
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.exports import calculation_form_export
from crs_tools.changes import compiled_dependencies as deps
from crs_tools.metadata import compiled_graph as graph
from crs_tools.changes import compiled_metadata as compiled
from crs_tools.exports import export_coverage
from crs_tools.changes import external_dependencies
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata.forms import native_form_reader as forms
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import native_predefined_reader as predefined
from crs_tools.changes import object_resources
from crs_tools.changes import predefined_rebinding
from crs_tools.changes import partial_dependencies
from crs_tools.changes import partial_resource_files
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
from crs_tools.workspace import partial_workspace


Q='{http://v8.1c.ru/8.3/MDClasses}'
F='{http://v8.1c.ru/8.3/xcf/logform}'
P='{http://v8.1c.ru/8.3/xcf/predef}'
KIND='ChartOfCalculationTypes'
TABLES=('BaseCalculationTypes','DisplacingCalculationTypes','LeadingCalculationTypes')


def lists(value):
    if isinstance(value,list):
        yield value
        for child in value:yield from lists(child)


def native_base_and_leading_cells(raw,owner):
    text=raw.decode('utf-8-sig')
    return {(item,section):text[cell.start:cell.end]
            for item,_,tables in predefined.calculation_items(raw,owner)
            for section,(cell,links) in tables.items() if section in ('Base','Leading') and links}


class PVRStandardTablesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        saved=json.loads(Path(__file__).with_name('fixtures').joinpath('native_pvr_standard_tables.json').read_text(encoding='utf-8'))
        cls.data=json.loads(zlib.decompress(base64.b64decode(saved['zlib'])))
        cls.cases={case['phase']:case for case in cls.data['cases']}

    def body(self,case):return s.Parser(case['body']).documents()[0]

    def inputs(self,case):
        records={row['id']:dict(row,node=E.fromstring(row['xml'])[0]) for row in case['records']}
        return records,{name:raw.encode() for name,raw in case['image'].items()}

    def test_whole_native_forms_validate_in_every_mode(self):
        for phase,case in self.cases.items():
            with self.subTest(phase=phase):
                compiled.validate_form_interface(case['form_xml'],self.body(case),KIND,case['interface'].encode(),{})

    def test_table_and_column_paths_equal_independent_native_bindings(self):
        case=self.cases['line-numbers'];paths=forms.object_paths(self.body(case),KIND)
        native=list(lists(s.Parser(case['interface']).documents()))
        for control in E.fromstring(case['form_xml']).iter():
            path=control.findtext(F+'DataPath');name=control.get('name')
            if not path or not any(path.startswith('Object.'+table) for table in TABLES):continue
            rows=[row for row in native if any(isinstance(v,s.Atom) and v.quoted and s.val(v)==name for v in row)]
            self.assertEqual(len(rows),1,name)
            own=[row for row in lists(rows[0]) if s.render(row)==s.render(paths[path])]
            self.assertEqual(len(own),1,path)
        for table in TABLES:
            self.assertIn('Object.'+table,paths.tables)
            self.assertEqual(paths.types['Object.'+table+'.LineNumber'],'N')
            self.assertEqual(paths.types['Object.'+table+'.CalculationType'],'#')

    def test_availability_depends_on_native_owner_modes(self):
        for phase,case in self.cases.items():
            with self.subTest(phase=phase):
                props=E.fromstring(case['xml'])[0].find(Q+'Properties');paths=forms.object_paths(self.body(case),KIND)
                expected={'LeadingCalculationTypes'}
                if props.findtext(Q+'DependenceOnCalculationTypes')!='DontUse':expected.add('BaseCalculationTypes')
                if props.findtext(Q+'ActionPeriodUse')=='true':expected.add('DisplacingCalculationTypes')
                self.assertEqual({table for table in TABLES if 'Object.'+table in paths.tables},expected)
                for table in TABLES:
                    for column in ('LineNumber','CalculationType'):
                        self.assertEqual('Object.'+table+'.'+column in paths,table in expected)

    def test_export_recovers_only_proven_native_standard_table_columns(self):
        case=self.cases['leading-cross-linked']
        original=case['form_xml']
        owner=self.body(case)
        stream=case['interface'].encode()
        root,scopes=xml_namespaces.parse(original)
        columns=[]
        for table in root.iter(F+'Table'):
            path=table.findtext(F+'DataPath')
            if path not in {'Object.'+name for name in TABLES}:
                continue
            for control in table.iter(F+'InputField'):
                data_path=control.find(F+'DataPath')
                if data_path is not None and data_path.text.startswith(path+'.'):
                    data_path.text='Object.'+table.get('name')+data_path.text.removeprefix(path)
                    columns.append(control)
        self.assertEqual(len(columns),6)

        def as_bytes():
            return xml_namespaces.render(root,original,scopes).encode()

        def native_layout():
            return owner,stream

        recovered=calculation_form_export.recover(as_bytes(),native_layout)
        self.assertTrue(xml_compare.file_equal('Form/Ext/Form.xml',original.encode(),recovered))
        with mock.patch.object(calculation_form_export,'native_control') as match:
            self.assertEqual(calculation_form_export.recover(recovered,native_layout),recovered)
            match.assert_not_called()
        for attribute,value in (('id','999999'),('name','RenamedOnlyInExport')):
            with self.subTest(attribute=attribute):
                before=columns[0].get(attribute)
                columns[0].set(attribute,value)
                with self.assertRaisesRegex(ValueError,'Cannot prove native standard table binding'):
                    calculation_form_export.recover(as_bytes(),native_layout)
                columns[0].set(attribute,before)
        data_path=columns[0].find(F+'DataPath')
        data_path.text=data_path.text.removesuffix('LineNumber')+'CalculationType'
        with self.assertRaisesRegex(ValueError,'Cannot prove native standard table binding'):
            calculation_form_export.recover(as_bytes(),native_layout)

    def test_only_exact_nil_standard_calculation_table_filter_is_equivalent(self):
        source=self.cases['leading-cross-linked']['form_xml']
        path='ChartsOfCalculationTypes/Plan/Forms/Item/Ext/Form.xml'
        root,scopes=xml_namespaces.parse(source)
        table=next(table for table in root.iter(F+'Table')
                   if table.findtext(F+'DataPath')=='Object.BaseCalculationTypes')
        row_filter=table.find(F+'RowFilter')
        self.assertIsNotNone(row_filter)
        table.remove(row_filter)
        without=xml_namespaces.render(root,source,scopes).encode()
        self.assertTrue(xml_compare.file_equal(path,source.encode(),without))
        self.assertFalse(xml_compare.file_equal(path.replace('ChartsOfCalculationTypes','Catalogs'),source.encode(),without))
        table.append(row_filter)
        row_filter.attrib.clear()
        row_filter.text='explicit filter'
        explicit=xml_namespaces.render(root,source,scopes).encode()
        self.assertFalse(xml_compare.file_equal(path,without,explicit))

    def test_unavailable_tables_and_their_columns_cannot_stay_on_form(self):
        name=E.fromstring(self.cases['enabled']['xml'])[0].findtext(Q+'Properties/'+Q+'Name')
        for phase,table in [('independent','BaseCalculationTypes'),('leading-only','BaseCalculationTypes'),('leading-only','DisplacingCalculationTypes')]:
            for suffix in ('','.CalculationType','.LineNumber'):
                xml='<Form xmlns="'+F[1:-1]+'" xmlns:v8="http://v8.1c.ru/8.1/data/core" xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config"><Attributes><Attribute name="Object" id="1"><MainAttribute>true</MainAttribute><Type><v8:Type>cfg:ChartOfCalculationTypesObject.'+name+'</v8:Type></Type></Attribute></Attributes><ChildItems><Table name="Table" id="1"><DataPath>Object.'+table+suffix+'</DataPath></Table></ChildItems></Form>'
                with self.subTest(phase=phase,table=table,suffix=suffix),self.assertRaisesRegex(ValueError,'unavailable final DataPath'):
                    compiled.validate_form_paths(xml,self.body(self.cases[phase]),KIND)

    def test_native_links_resolve_plan_owners_and_add_cross_plan_dependency(self):
        for phase in ('linked','cross-linked','leading-cross-linked'):
            case=self.cases[phase];records,image=self.inputs(case);node=E.fromstring(case['xml'])[0];oid=node.get('uuid');index=graph.TypeIndex(records,image)
            with self.subTest(phase=phase):
                refs=predefined.calculation_references(case['predefined'].encode())
                self.assertTrue(refs<=records.keys());self.assertIn(oid,refs)
                other={key for key,row in records.items() if row['kind']==KIND and key!=oid}
                if phase!='linked':self.assertEqual(refs-{oid},other)
                dependencies=deps.references(index,records[oid],image[oid],image,case['xml'])
                self.assertNotIn(oid,dependencies)
                for key in other:self.assertEqual(dependencies[key],0)
                self.assertEqual(set(predefined.read(case['predefined'].encode(),KIND)),{'Main','BaseA','DisplacedA','LeadingA'})

    def test_native_calculation_value_pairs_match_saved_platform_links(self):
        for phase in ('linked','cross-linked','leading-cross-linked'):
            case=self.cases[phase];records,image=self.inputs(case)
            oid=E.fromstring(case['xml'])[0].get('uuid')
            by_name={record['node'].findtext(Q+'Properties/'+Q+'Name'):plan
                     for plan,record in records.items() if record['kind']==KIND}
            values={plan:predefined.read(image[plan+'.2'],KIND) for plan in by_name.values()}
            expected=set()
            for name in E.fromstring(case['predefined_xml']).itertext():
                if name.startswith(KIND+'.'):
                    _,plan,value=name.split('.')
                    expected.add((by_name[plan],values[by_name[plan]][value]))
            with self.subTest(phase=phase):
                self.assertEqual(len(expected),3)
                self.assertEqual(predefined.calculation_links(image[oid+'.2'],owner_id=oid),expected)

    def test_final_calculation_consumers_block_retired_base_leading_and_displaced_values(self):
        cases=(('cross-linked','CRSAPI_SecondaryCalcPlan','SecondaryBase'),
               ('leading-cross-linked','CRSAPI_SecondaryCalcPlan','SecondaryBase'),
               ('linked','CRSFormOwnerChartOfCalculationTypes','DisplacedA'))
        for phase,name,value_name in cases:
            case=self.cases[phase];records,image=self.inputs(case)
            oid=E.fromstring(case['xml'])[0].get('uuid');key=oid+'.2'
            owner=next(plan for plan,record in records.items()
                       if record['node'].findtext(Q+'Properties/'+Q+'Name')==name)
            previous=predefined.read(image[owner+'.2'],KIND)[value_name]
            cls=metadata_identifiers.class_id(KIND)
            docs={oid:s.Parser('{0,'+oid+','+cls+',0,0,0,0,0,0,0,0,0,0,0,{0}}').documents()}
            ref=KIND+'.'+name+'.'+value_name
            proof=dict(changes={ref:dict(owner_id=owner,type_id=s.ZERO,before=previous,retired=True)})
            calls=[]
            def read_source(names):
                calls.append(names)
                return {name:image[name] for name in names}
            rows={oid:dict(externals={key:'unchanged'})};state=dict(objects=rows)
            with self.subTest(phase=phase):
                with self.assertRaisesRegex(ValueError,'retired predefined values: '+oid+'; '+re.escape(ref)):
                    predefined_rebinding.check_retained(proof,docs,image)
                with self.assertRaisesRegex(ValueError,'retired predefined values'):
                    predefined_rebinding.check_retained(proof,docs,{oid:image[oid]},read_source,rows=rows,state=state)
                self.assertEqual(calls,[{key}])
                predefined_rebinding.check_retained(proof,docs,{oid:image[oid]},read_source,rows=rows,state=state,
                    final_streams={oid:set()})
                self.assertEqual(calls,[{key}])
                predefined_rebinding.check_retained(proof,docs,{},read_source,rows=rows,state=state,removed={oid})
                self.assertEqual(calls,[{key}])
                if owner!=oid:
                    replacement=self.cases['linked']['predefined'].encode()
                    predefined_rebinding.check_retained(proof,docs,{oid:image[oid],key:replacement},read_source,
                        rows=rows,state=state,final_streams={oid:{key}})
                    self.assertEqual(calls,[{key}])

    def test_removing_plan_checks_final_stream_even_without_a_graph_link(self):
        from test_repository_cache import OLD, ROOT, context, docs, snapshot
        from crs_tools.cache import repository_cache

        for phase in ('cross-linked','leading-cross-linked'):
            case=self.cases[phase];records,image=self.inputs(case)
            oid=E.fromstring(case['xml'])[0].get('uuid');key=oid+'.2'
            removed=next(plan for plan,record in records.items() if plan!=oid and record['kind']==KIND)
            descriptor=docs(oid,ROOT,streams={key:OLD})
            descriptor[0][2]=s.atom(metadata_identifiers.class_id(KIND))
            objects={oid:descriptor}
            _,rows,_=repository_cache.inventory(context({ROOT:docs(ROOT,s.ZERO),**objects}))
            state=dict(root_id=ROOT,platform='8.5.1.1529',objects=rows)
            coverage=dict(objects={},files={})
            source=graph.TypeIndex(records,image)
            request=dict(platform=state['platform'],_source_types=source,
                         snapshots={oid:snapshot(oid,descriptor,image[oid],{key:image[key]})})
            _,replacement=self.inputs(self.cases['linked'])
            final={name:replacement[name] for name in (oid,key)}

            def partial(edited):
                supplied=final if edited else {}
                partial_dependencies.check_inline_deletions(
                    Path('source.cf'),coverage,state,rows,objects,supplied,{},({oid} if edited else set()),
                    {removed},Path('baseline'),read_source=lambda names:{name:image[name] for name in names},
                    final_streams={oid:{key}} if edited else None)

            with self.subTest(phase=phase):
                self.assertEqual(s.metadata_relations(descriptor[0][14]),{})
                with self.assertRaisesRegex(ValueError,'Final external stream references deleted metadata: '+oid+'; '+removed):
                    external_dependencies.validate(request,objects,{removed},{removed},{})
                with self.assertRaisesRegex(ValueError,'Final partial native content references deleted metadata: '+oid+'; '+removed):
                    partial(False)
                partial(True)
                edited={oid:(descriptor,final[oid],{key:s.compress(final[key])})}
                external_dependencies.validate(request,objects,{removed},{removed},edited)

    def test_created_plan_deletion_consumer_uses_only_final_records(self):
        from test_repository_cache import ROOT, docs

        case=self.cases['leading-cross-linked'];records,image=self.inputs(case)
        oid=E.fromstring(case['xml'])[0].get('uuid');key=oid+'.2'
        removed=next(plan for plan,record in records.items() if plan!=oid and record['kind']==KIND)
        descriptor=docs(oid,ROOT);descriptor[0][2]=s.atom(metadata_identifiers.class_id(KIND))
        read=mock.Mock(side_effect=AssertionError('Created records must not read the source'))
        state=dict(root_id=ROOT,objects={})
        coverage=dict(objects={},files={})

        def verify(records):
            partial_dependencies.check_inline_deletions(None,coverage,state,{}, {oid:descriptor},records,
                {},set(),{removed},Path('.'),read_source=read,final_streams={oid:{key}},created={oid})

        with self.assertRaisesRegex(ValueError,'Final partial native content references deleted metadata: '+oid+'; '+removed):
            verify({oid:image[oid],key:image[key]})
        with self.assertRaisesRegex(ValueError,'Missing compiled record for new deletion consumer'):
            verify({oid:image[oid]})
        _,replacement=self.inputs(self.cases['linked'])
        verify({oid:replacement[oid],key:replacement[key]})
        read.assert_not_called()

    def test_created_plan_cannot_reference_a_retired_value(self):
        case=self.cases['leading-cross-linked'];records,image=self.inputs(case)
        oid=E.fromstring(case['xml'])[0].get('uuid');key=oid+'.2'
        owner=next(plan for plan,record in records.items() if plan!=oid and record['kind']==KIND)
        ref=KIND+'.CRSAPI_SecondaryCalcPlan.SecondaryBase'
        value=predefined.read(image[owner+'.2'],KIND)['SecondaryBase']
        proof=dict(changes={ref:dict(owner_id=owner,type_id=s.ZERO,before=value,retired=True)})
        read=mock.Mock(side_effect=AssertionError('Created records must not read the source'))

        for inventory in ({},{'final_streams':{oid:{key}}}):
            with self.subTest(inventory=inventory):
                with self.assertRaisesRegex(ValueError,'retired predefined values: '+oid+'; '+re.escape(ref)):
                    predefined_rebinding.check_retained(proof,{},image,read,created={oid:KIND},**inventory)
        with self.assertRaisesRegex(ValueError,'New predefined consumer missing from final CF'):
            predefined_rebinding.check_retained(proof,{}, {oid:image[oid]},read,created={oid:KIND},final_streams={oid:{key}})
        _,replacement=self.inputs(self.cases['linked'])
        predefined_rebinding.check_retained(proof,{},replacement,read,created={oid:KIND})
        read.assert_not_called()

    def test_malformed_compiler_rows_are_rejected_even_with_present_xml(self):
        case=self.cases['linked'];records,image=self.inputs(case);oid=E.fromstring(case['xml'])[0].get('uuid')
        bad=self.data['invalid_compiled_predefined'].encode();image[oid+'.2']=bad
        with self.assertRaisesRegex(ValueError,'requires plan and value columns'):predefined.read(bad,KIND)
        path='ChartsOfCalculationTypes/CRSFormOwnerChartOfCalculationTypes/Ext/Predefined.xml'
        owned={oid:records[oid]};streams={oid+'.2':bad}
        with self.assertRaisesRegex(ValueError,'requires plan and value columns'):
            export_coverage.require_complete_export(streams,owned,{path:self.data['compiled_predefined_xml'].encode()})

    def test_empty_calculation_tail_requires_exact_empty_row_list(self):
        document, = s.Parser(self.cases['linked']['predefined']).documents()
        schema, rows = document[1:3]
        count = predefined.number(schema[0])
        rows[-2:] = [s.atom(count - 1), s.atom(-1)]
        with self.assertRaisesRegex(ValueError, 'Invalid predefined rowset tail'):
            predefined.read(s.native_body_bytes([document]), KIND)
        rows[2 + 2 * count] = [s.atom(1), s.atom(0)]
        self.assertEqual(predefined.read(s.native_body_bytes([document]), KIND), {})
        rows[-2] = s.atom(count - 2)
        with self.assertRaisesRegex(ValueError, 'Invalid predefined rowset tail'):
            predefined.read(s.native_body_bytes([document]), KIND)

    def test_projected_xml_resolves_equal_value_uuids_by_plan_and_preserves_order(self):
        from crs_tools.exports.calculation_predefined_export import restore_xml

        raw=self.cases['linked']['predefined_xml'].encode('utf-8')
        tree=E.fromstring(raw)
        row=next(item for item in tree if item.findtext(P+'Name')=='Main')
        for item in tree:
            for section in ('Base','Leading','Displaced'):
                if (field:=item.find(P+section)) is not None:item.remove(field)
        tree.set('xmlns',P[1:-1])
        first=('first-plan','same-value');second=('second-plan','same-value')
        rows=[(item.get('id'),item.findtext(P+'Name'),{'Leading':(None,(second,first))} if item is row else {}) for item in tree]
        names={first:KIND+'.First.Value',second:KIND+'.Second.Value'}
        output=E.fromstring(restore_xml(E.tostring(tree),rows,names))
        leading=output.findall(f'{P}Item/{P}Leading/{P}CalculationType')
        self.assertEqual([link.text for link in leading],[names[second],names[first]])

    def linked_source(self, *, managed_form=False, stored_branches=False):
        from crs_tools.repository import metadata_context
        from crs_tools.metadata import native_collections
        from crs_tools.cache import repository_cache
        from test_repository_cache import context,docs

        case = self.cases['leading-cross-linked']
        records, image = self.inputs(case)
        owner = E.fromstring(case['xml'])[0].get('uuid')
        form = next(oid for oid,row in records.items() if row['kind']=='Form' and row['parent_id']==owner)
        kinds={KIND,'Configuration','Language'}
        if stored_branches:kinds.update(('BusinessProcess','Task'))
        records = {oid:row for oid,row in records.items()
                   if row['kind'] in kinds or managed_form and oid==form}
        image = {name:raw for name,raw in image.items() if name.partition('.')[0] in records}
        if managed_form:image[form+'.0']=b'\xef\xbb\xbf'+case['interface'].encode('utf-8')
        root = next(oid for oid,row in records.items() if row['kind']=='Configuration')
        key = owner + predefined.FAMILIES[KIND][1]
        self.assertEqual(len(predefined.calculation_links(image[key], owner_id=owner)), 3)
        platform = '8.5.1.1529'
        objects = {}
        for oid,row in records.items():
            kind,parent = row['kind'],row['parent_id']
            if kind=='Form':kind=records[parent]['kind']+'Form'
            else:image[oid] = native_collections.project_members(image[oid],oid,kind,platform,records)
            streams = {name:str(uuid.uuid4()) for name in image if name.startswith(oid+'.')}
            contents = docs(oid,parent,str(uuid.uuid4()),streams)
            contents[0][2] = s.atom(metadata_identifiers.class_id(kind))
            contents[0][9] = s.atom(row['name'],True)
            features = sorted(graph.features(row))
            contents[0][13] = [s.atom(len(features)),*(s.atom(feature) for feature in features)]
            if parent!=s.ZERO:
                contents[0][14] = [s.atom(1),s.atom(parent),s.atom(1)]
            objects[oid] = contents
        groups = {}
        for oid,row in records.items():
            if row['parent_id'] in objects:
                groups.setdefault(row['parent_id'],{}).setdefault(s.val(objects[oid][0][2]),[]).append(oid)
        for parent,children in groups.items():
            _,native_groups,_=native_collections.groups(image[parent],parent,records[parent]['kind'],platform,children)
            objects[parent][0][12]=metadata_context.children_row({cls:members for cls,members in native_groups.items() if members})
            for members in native_groups.values():
                for position,oid in enumerate(members):
                    objects[oid][0][10]=s.atom(position)
        source = context(objects)
        _,rows,_ = repository_cache.inventory(source)
        image['root'] = ('\ufeff{2,'+root+',}').encode('utf-8')
        image['version'] = b'{216,0}'
        image['versions'] = repository_cache.service_versions(image,rows)
        return SimpleNamespace(owner=owner,key=key,root=root,records=records,image=image,objects=objects,
            context=source,rows=rows,platform=platform,expected=case['predefined_xml'].encode('utf-8'),
            relative=records[owner]['path'][:-4]+'/Ext/Predefined.xml')

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_read_linked_calculation_xml_through_full_and_addressed_export(self):
        from crs_tools.exports import calculation_predefined_export
        from crs_tools.formats import cf_records
        from crs_tools.build import ibcmd_backend
        from crs_tools.changes import object_bootstrap
        from crs_tools.exports import object_xml_changes
        from crs_tools.cache import repository_cache
        from test_repository_cache import snapshot

        origin=self.linked_source()
        executable=os.environ['CRS_IBCMD_TEST_EXE']
        provider,=set(predefined.calculation_references(origin.image[origin.key]))-{origin.owner}
        provider_stream=provider+predefined.FAMILIES[KIND][1]
        options=dict(compiler=dict(backend='ibcmd',executable=executable))
        with ibcmd_backend.Compiler(options,base_free=True) as backend:
            source=backend.work/'linked.cf';output=backend.work/'export'
            stock=backend.work/'stock'
            cf_records.write_cf(source,origin.image)
            digest=repository_cache.digest(source.read_bytes())
            with mock.patch.object(calculation_predefined_export,'supplement',
                    side_effect=lambda compiler,source,folder,platform,report,**options:report):
                backend.export_configuration(source,stock,origin.platform,indexed=True)
            report=backend.export_configuration(source,output,origin.platform,indexed=True)
            row=next(row for row in report['export']['storage']['entries'] if row['logical_key']==origin.key)
            self.assertEqual(row['outputs'],[origin.relative])
            result=(output/origin.relative).read_bytes()
            self.assertTrue(xml_compare.file_equal(origin.relative,origin.expected,result))
            self.assertIn(f'{repository_cache.digest(result)}\t{origin.key}\t0.0\t{origin.relative}',
                          (output/'.ibcmd/index.tsv').read_text(encoding='utf-8'))
            for path in stock.rglob('*'):
                if path.is_file() and path.name!='index.tsv':
                    self.assertEqual(path.read_bytes(),(output/path.relative_to(stock)).read_bytes(),path.name)
            self.assertEqual(repository_cache.digest(source.read_bytes()),digest)

            inputs=dict(repository='fixture',repository_id=str(uuid.uuid4()),repository_version=str(uuid.uuid4()),
                        context=origin.context,snapshots=[])
            requested=set()
            def read(ids,streams):
                requested.update(row['name'] for row in streams)
                found={oid:snapshot(oid,origin.objects[oid],origin.image[oid],
                        {row['name']:origin.image[row['name']] for row in streams if row['owner_id']==oid}) for oid in ids}
                return dict(inputs,platform=origin.platform,snapshots=found)

            context=object_bootstrap.Context(dict(executable=executable,platform=origin.platform,sources=inputs),
                origin.owner,None,None,backend.work/'addressed',read)
            context.resources(origin.owner,codec='Predefined')
            rendered=(context.frozen/origin.relative).read_bytes()
            self.assertTrue(xml_compare.file_equal(origin.relative,origin.expected,rendered))
            self.assertEqual(requested,{origin.key,provider_stream})
            self.assertEqual(object_xml_changes.snapshot_context(origin.owner,origin.platform,origin.image[origin.owner],
                origin.objects[origin.owner][0],{origin.key:s.compress(origin.image[origin.key])})['predefined_resource_dependencies'],[provider])

            incomplete={key:raw for key,raw in origin.image.items() if key!=provider_stream}
            versions=repository_cache.versions(incomplete['versions'])
            del versions[provider_stream]
            incomplete['versions']=repository_cache.version_bytes(versions)
            missing=backend.work/'without-provider.cf';nomatch=backend.work/'without-provider'
            cf_records.write_cf(missing,incomplete)
            report=backend.export_configuration(missing,nomatch,origin.platform,allow_partial=True)
            row=next(row for row in report['export']['storage']['entries'] if row['logical_key']==origin.key)
            self.assertEqual(row['disposition'],'opaque')
            self.assertFalse((nomatch/origin.relative).exists())

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_explicit_empty_file_clears_opaque_linked_calculation_types(self):
        with mock.patch('crs_tools.exports.calculation_predefined_export.supplement',
                side_effect=lambda compiler,source,folder,platform,report,**options:report):
            self.prepare_linked_calculation_types(clear=True)

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_description_edit_keeps_base_and_leading_cells(self):
        self.prepare_linked_calculation_types(clear=False)

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_addressed_predefined_links_use_a_verified_compiled_resource(self):
        from crs_tools.formats import cf_records
        from test_partial_structure_preparation import PartialStoredPreparationTests,packet_objects

        model=self.linked_source()
        harness=PartialStoredPreparationTests()
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        work=harness.case.work
        harness.case.working=work/'addressed-calculation-link'
        harness.case.image=model.image
        harness.case.data.update(context=model.context,repository_version=str(uuid.uuid4()))
        path=harness.case.working/model.relative
        path.parent.mkdir(parents=True)
        target=self.cases['linked']
        path.write_text(target['predefined_xml'],encoding='utf-8')
        _,native_target=self.inputs(target)
        self.assertNotEqual(native_target[model.key],model.image[model.key])
        original=work/'old-calculation-links.cf'
        donor=work/'compiled-calculation-links.cf'
        cf_records.write_cf(original,model.image)
        cf_records.replace_records(original,donor,{model.key:native_target[model.key]})
        with mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('No complete source CF')):
            with self.assertRaisesRegex(ValueError,'reverse export differs from whole target files'):
                harness.prepare_addressed(model.owner,[path],set(),resource_cf=str(original))
            packet=harness.prepare_addressed(model.owner,[path],set(),resource_cf=str(donor))
        self.assertEqual(packet['review']['supplied_resource_records'],[model.key])
        sent=packet_objects(packet)
        self.assertEqual(set(sent),{model.owner})
        self.assertEqual(sent[model.owner][1:],(model.image[model.owner],{model.key:native_target[model.key]}))
        for phase in ('linked','cross-linked'):
            with self.subTest(xml_only=phase):
                requested=self.cases[phase]
                path.write_text(requested['predefined_xml'],encoding='utf-8')
                _,expected=self.inputs(requested)
                packet=harness.prepare_addressed(model.owner,[path],set())
                sent=packet_objects(packet)
                self.assertEqual(set(sent),{model.owner})
                self.assert_compiled_predefined(sent,model.owner,model.key,model.image[model.owner],expected[model.key])
        xml,count=re.subn(r'(<Base>\s*)(<CalculationType>)',
            r'\1<CalculationType>ChartOfCalculationTypes.CRSAPI_SecondaryCalcPlan.SecondaryBase</CalculationType>\2',
            target['predefined_xml'],count=1)
        self.assertEqual(count,1)
        path.write_text(xml,encoding='utf-8')
        sent=packet_objects(harness.prepare_addressed(model.owner,[path],set()))
        resource=sent[model.owner][2][model.key]
        native_items={name:tables for _,name,tables in predefined.calculation_items(resource,model.owner)}
        provider,=predefined.calculation_references(model.image[model.key])-{model.owner}
        external=predefined.read(model.image[provider+'.2'],KIND)['SecondaryBase']
        local=predefined.read(resource,KIND)['BaseA']
        self.assertEqual(native_items['Main']['Base'][1],((provider,external),(model.owner,local)))

    def assert_compiled_predefined(self,sent,owner,key,body,expected):
        self.assertEqual(sent[owner][1],body)
        self.assertEqual(set(sent[owner][2]),{key})
        actual=sent[owner][2][key]
        # ibcmd uses its own top-level row indexes. Compare item order and links
        # as well as the exact bytes of the two-column cells supplied by CRS.
        observed_items=predefined.calculation_items(actual,owner)
        expected_items=predefined.calculation_items(expected,owner)
        self.assertEqual(len(observed_items),len(expected_items))
        for observed,saved in zip(observed_items,expected_items):
            self.assertEqual(observed[:2],saved[:2])
            self.assertEqual({name:links for name,(_,links) in observed[2].items()},
                             {name:links for name,(_,links) in saved[2].items()})
        self.assertEqual(native_base_and_leading_cells(actual,owner),native_base_and_leading_cells(expected,owner))

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_partial_predefined_links_use_a_verified_compiled_resource(self):

        from crs_tools.formats import cf_records
        from crs_tools.build import partial_preparation
        from crs_tools.workspace import repository_baseline
        from crs_tools.cache import repository_cache
        from test_partial_structure_preparation import packet_objects
        from test_repository_cache import snapshot

        model=self.linked_source()
        temporary=TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        work=Path(temporary.name)
        cache=repository_cache.Cache(work/'cache')
        state=dict(platform=model.platform,root_id=model.root,objects=model.rows,
                   repository_id=str(uuid.uuid4()),repository_version=str(uuid.uuid4()))
        generation=cache.publish(model.image,state)['generation']
        compiler=dict(cache_directory=str(cache.directory),executable=os.environ['CRS_IBCMD_TEST_EXE'])
        working=work/'xml'
        basis=repository_baseline.initialize(dict(compiler,generation=generation,allow_partial=True,
                                                   working_directory=str(working)))
        partial_workspace.materialize(dict(compiler,baseline_id=basis['baseline_id'],object_ids=[model.owner]))
        target=self.cases['linked']
        (working/model.relative).write_text(target['predefined_xml'],encoding='utf-8')
        _,native_target=self.inputs(target)
        self.assertNotEqual(native_target[model.key],model.image[model.key])
        original=Path(basis['base_cf'])
        donor=work/'compiled-calculation-links.cf'
        original_versions=repository_cache.versions(model.image['versions'])
        donor_version=str(uuid.uuid4())
        donor_versions=original_versions|{model.key:donor_version}
        cf_records.replace_records(original,donor,{model.key:native_target[model.key],
            'versions':repository_cache.version_bytes(donor_versions)})
        snapshots={oid:snapshot(oid,row,model.image[oid],
                                {s.val(name):model.image[s.val(name)] for name in row[0][11][1::2]})
                   for oid,row in model.objects.items()}

        def compile_workspace(name, source=None):
            resources=dict(resource_cf=str(source)) if source is not None else {}
            return repository_baseline.run(dict(compiler,mode='compile_partial',baseline_id=basis['baseline_id'],
                                                output_directory=str(work/name),**resources))

        with self.assertRaisesRegex(ValueError,'Compiled partial owner differs from whole target file'):
            compile_workspace('rejected',original)
        self.assertFalse((work/'rejected').exists())

        current=dict(repository_id=state['repository_id'],repository='fixture',platform=model.platform,
                     repository_version=state['repository_version'],repository_version_after=state['repository_version'],
                     context=model.context)
        for structural in (False,True):
            with self.subTest(structural=structural):
                if structural:
                    _,constant=self.stage_constant(SimpleNamespace(working=working))
                directory='structural' if structural else 'overlay'
                compiled=compile_workspace(directory,donor)
                self.assertEqual(compiled['kind'],'partial-structure-compilation' if structural else 'partial-compilation')
                versions=repository_cache.versions(cf_records.read_records(work/directory/'compiled.cf',{'versions'})['versions'])
                self.assertEqual(versions[model.key],donor_version)
                self.assertTrue(all(versions[key]==value for key,value in original_versions.items()
                                    if key!=model.key and (not structural or key!=model.root)))
                packet=partial_preparation.prepare(dict(cache_directory=str(cache.directory),
                    compilation_directory=str(work/directory),review_sha256=compiled['review_sha256'],
                    **current,snapshots=snapshots))
                self.assertEqual(packet['review']['supplied_resource_records'],[model.key])
                sent=packet_objects(packet)
                self.assertEqual(set(sent),{model.owner,model.root,constant} if structural else {model.owner})
                self.assertEqual(sent[model.owner][1:],(model.image[model.owner],{model.key:native_target[model.key]}))
                directory+='-xml'
                compiled=compile_workspace(directory)
                packet=partial_preparation.prepare(dict(cache_directory=str(cache.directory),
                    compilation_directory=str(work/directory),review_sha256=compiled['review_sha256'],
                    **current,snapshots=snapshots))
                sent=packet_objects(packet)
                self.assertEqual(set(sent),{model.owner,model.root,constant} if structural else {model.owner})
                self.assert_compiled_predefined(sent,model.owner,model.key,model.image[model.owner],native_target[model.key])

        packet=self.prepare_partial_resource(cache,basis,working,work/'agent',current,snapshots,
            {model.root,model.owner},resource_cf=str(donor))
        self.assertEqual(packet['plan']['supplied_resource_records'],[model.key])
        self.assertTrue(packet['baseline_update_planned'])
        self.assertEqual(repository_baseline.header(cache.directory)['baseline_id'],basis['baseline_id'])

    def prepare_partial_resource(self,cache,basis,working,output,current,snapshots,required,**resources):
        from crs_tools.agent import partial as agent_partial
        from crs_tools.workspace import repository_baseline

        def read(request):
            ids=set(request['snapshot_ids'])
            self.assertTrue(required<=ids<=snapshots.keys())
            return dict(current,snapshots={oid:snapshots[oid] for oid in ids})

        output.mkdir()
        config=dict(url='tcp://localhost:1542/fixture',repository='fixture',platform=current['platform'],
                    cache_directory=str(cache.directory),ibcmd=os.environ['CRS_IBCMD_TEST_EXE'],python=sys.executable)
        active=repository_baseline.read(cache.directory)
        self.assertEqual(active['baseline_id'],basis['baseline_id'])
        reader=mock.Mock(side_effect=read)
        result=agent_partial.prepare(dict(directory=str(working),output_directory=str(output),**resources),
                                     config,active,reader)
        reader.assert_called_once()
        self.assertEqual(result['baseline_id'],basis['baseline_id'])
        self.assertFalse(result['captured'] or result['committed'])
        return result

    def complete_model(self,origin):
        from crs_tools.workspace import repository_baseline
        from crs_tools.cache import repository_cache
        from test_configuration_commit import CompleteStandaloneTests

        fixture=TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        work=Path(fixture.name)
        model=CompleteStandaloneTests()
        model.cache=repository_cache.Cache(work/'cache')
        model.executable=os.environ['CRS_IBCMD_TEST_EXE']
        model.objects=dict(origin.objects)
        state=dict(root_id=origin.root,platform=origin.platform,objects=origin.rows,
                   repository_id=str(uuid.uuid4()),repository_version=str(uuid.uuid4()))
        generation=model.cache.publish(origin.image,state)['generation']
        model.basis=repository_baseline.run(dict(mode='initialize',cache_directory=str(model.cache.directory),
            generation=generation,executable=model.executable,working_directory=str(work/'working')))
        model.working=Path(model.basis['working_directory'])
        return model,generation

    def stage_constant(self,model):
        from crs_tools.formats import xml_namespaces

        relative='Constants/CRSAPI_XML851Constant.xml'
        declaration=Path(__file__).with_name('fixtures')/'ibcmd_document/target'/relative
        target=model.working/relative
        target.parent.mkdir()
        target.write_bytes(declaration.read_bytes())
        root=model.working/'Configuration.xml'
        text=root.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(text)
        E.SubElement(tree[0].find(Q+'ChildObjects'),Q+'Constant').text=target.stem
        root.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        return target,E.fromstring(declaration.read_bytes())[0].get('uuid')

    def replace_declaration_identities(self,path):
        from crs_tools.formats import xml_namespaces

        text=path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(text)
        for node in tree[0].iter():
            if node.get('uuid'):node.set('uuid',str(uuid.uuid4()))
            if node.tag in (graph.XR+'TypeId',graph.XR+'ValueId'):node.text=str(uuid.uuid4())
        path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        return tree[0].get('uuid')

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_complete_predefined_links_use_a_verified_compiled_resource(self):
        from crs_tools.formats import cf_records
        from crs_tools.build import ibcmd_backend
        from crs_tools.cache import repository_cache
        from test_agent_mcp import MCPTests,agent_cli,request,start
        from test_partial_structure_preparation import packet_objects

        origin=self.linked_source(managed_form=True)
        model,generation=self.complete_model(origin)
        source=Path(model.basis['base_cf'])
        donor=model.working.parent/'donor.cf'
        target=self.cases['linked']
        path=model.working/origin.relative
        path.write_text(target['predefined_xml'],encoding='utf-8')
        _,native_target=self.inputs(target)
        raw=native_target[origin.key]
        self.assertNotEqual(raw,origin.image[origin.key])
        extra,=(oid for oid,row in origin.records.items() if row['kind']=='Language')
        versions=repository_cache.versions(origin.image['versions'])
        resource_version=str(uuid.uuid4())
        cf_records.replace_records(source,donor,{origin.key:raw,extra:origin.image[extra]+b'\n',
            'versions':repository_cache.version_bytes(versions|{origin.key:resource_version,extra:str(uuid.uuid4())})})
        with self.assertRaisesRegex(ValueError,'differs'):
            model.prepare_and_advance(direct_cache=True,resource_cf=source)
        self.assertEqual(model.cache.load_state()[0]['generation'],generation)

        state,_=model.cache.load_state()
        repository=mock.Mock(work=model.working.parent)
        repository.session.version.return_value=state['repository_version']
        repository.session.platform=origin.platform
        repository.session.alias='fixture'
        repository.repository_id.return_value=state['repository_id']
        repository.context_graph.return_value=origin.context
        archive=repository.work/'source.bin'
        model.cache.source(dict(state,context=origin.context,snapshot_ids=[],storage_output=str(archive)))
        repository.version_storage.return_value=archive
        options=dict(url='tcp://localhost:1542/fixture',repository='fixture',platform=origin.platform,
                     username='reader',password_env='CRS_RESOURCE_FIXTURE_PASSWORD',cache_directory=str(model.cache.directory),
                     ibcmd=model.executable,python=sys.executable)

        def run(call):
            checked=agent_cli.validate(call)
            Path(checked['params']['output_directory']).mkdir()
            return dict(schema=1,ok=True,action=checked['action'],result=agent_cli.backend(checked,options))

        harness=MCPTests()
        self.addCleanup(harness.doCleanups)
        server,output=harness.server(run)
        with mock.patch.dict(os.environ,{options['password_env']:''}),mock.patch(
                'crs_tools.repository.repository_connection.RepositorySession',return_value=repository.session),mock.patch(
                'crs_tools.repository.repository_objects.RepositoryObjects',return_value=repository):
            start(server)
            server.receive(request('tools/call',2,name='crs_changes_prepare',
                arguments=dict(profile='fixture',directory=str(model.working),
                               baseline_directory=model.basis['baseline_directory'],
                               output_directory=str(model.working.parent/'mcp'),resource_cf=str(donor))))
            server.pool.shutdown(wait=True)
        reply=harness.messages(output)[-1]['result']['structuredContent']
        self.assertTrue(reply['ok'],reply)
        result=reply['result']
        repository.version_storage.assert_called_once_with(state['repository_version'])
        self.assertFalse(result['captured'])
        self.assertEqual(result['plan']['supplied_resource_records'],[origin.key])
        prepared=dict(data=base64.b64encode(Path(result['packet_file']).read_bytes()))
        self.assertEqual(packet_objects(prepared)[origin.owner][2],{origin.key:raw})
        self.assertFalse(result['committed'])
        self.assertEqual(model.cache.load_state()[0]['generation'],generation)

        prepare=ibcmd_backend.Compiler.prepare
        def verify_versions(compiler,*args):
            prepare(compiler,*args)
            self.assertEqual(repository_cache.versions(compiler.after['versions']),
                             versions|{origin.key:resource_version})
        with mock.patch.object(ibcmd_backend.Compiler,'prepare',verify_versions):
            dto,packet=model.prepare_and_advance(direct_cache=True,resource_cf=donor,expected_route='compiled-resource-cf')
        self.assertEqual(dto['supplied_resource_records'],[origin.key])
        self.assertEqual(set(packet),{origin.owner})
        self.assertEqual(packet[origin.owner][1:],(origin.image[origin.owner],{origin.key:raw}))
        self.assertEqual({key for key,blob in model.image.items() if blob!=origin.image[key]},
                         {origin.key,'versions'})
        frozen=Path(model.basis['baseline_directory'])/origin.relative
        self.assertTrue(xml_compare.file_equal(origin.relative,path.read_bytes(),frozen.read_bytes()))

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_created_calculation_plan_uses_a_verified_compiled_resource(self):
        from crs_tools.changes import commit_artifacts
        from crs_tools.formats import cf_records
        from crs_tools.repository import metadata_context
        from crs_tools.metadata import native_collections
        from crs_tools.workspace import repository_baseline
        from crs_tools.cache import repository_cache
        from test_partial_structure_preparation import PartialStoredPreparationTests,packet_objects
        from test_repository_cache import context,snapshot

        target=self.linked_source()
        owner,key,root=target.owner,target.key,target.root
        provider,=set(predefined.calculation_references(target.image[key]))-{owner}
        source=SimpleNamespace(**vars(target))
        source.records={oid:row for oid,row in target.records.items() if oid!=owner}
        source.objects=copy.deepcopy({oid:row for oid,row in target.objects.items() if oid!=owner})
        source.image={name:raw for name,raw in target.image.items() if name.split('.',1)[0]!=owner}
        source.image[root]=native_collections.project_members(source.image[root],root,'Configuration',target.platform,source.records)
        _,groups,_=native_collections.groups(source.image[root],root,'Configuration',target.platform)
        source.objects[root][0][12]=metadata_context.children_row({cls:members for cls,members in groups.items() if members})
        for members in groups.values():
            for position,oid in enumerate(members):
                source.objects[oid][0][10]=s.atom(position)
        source.context=context(source.objects)
        source.rows=repository_cache.inventory(source.context)[1]
        source.image['versions']=repository_cache.service_versions(source.image,source.rows)

        reference,_=self.complete_model(target)
        payload=Path(reference.basis['baseline_directory'])
        donor=Path(reference.basis['base_cf'])
        paths=('Configuration.xml',target.records[owner]['path'],target.relative)

        def stage(working):
            for name in paths:
                path=working/name
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes((payload/name).read_bytes())

        def verify(dto,review,*,supplied=True):
            self.assertEqual(dto['new_ids'],[owner])
            self.assertEqual(dto['removed_ids'],[])
            self.assertEqual(review.get('supplied_resource_records',[]),[key] if supplied else [])
            sent=packet_objects(dto)
            self.assertEqual(set(sent),{root,owner,provider})
            self.assertEqual(sent[owner][1].decode('utf-8-sig'),target.image[owner].decode('utf-8-sig'))
            if supplied:
                self.assertEqual(sent[owner][2],{key:target.image[key]})
            else:
                self.assert_compiled_predefined(sent,owner,key,sent[owner][1],target.image[key])
            self.assertEqual(sent[provider][1:],(target.image[provider],{}))
            self.assertEqual(s.val(sent[provider][0][0][10]),s.val(target.objects[provider][0][10]))
            self.assertEqual(s.metadata_relations(sent[owner][0][0][14])[provider],0)

        harness=PartialStoredPreparationTests()
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        work=harness.case.work
        harness.case.working=work/'addressed-calculation-creation'
        harness.case.image=source.image
        harness.case.data.update(context=source.context,repository_version=str(uuid.uuid4()))
        stage(harness.case.working)
        addressed_files=[harness.case.working/name for name in paths]
        with self.subTest(route='addressed'):
            compiled=harness.prepare_addressed(root,addressed_files,set())
            verify(compiled,compiled['review'],supplied=False)
            wrong=work/'unregistered-resource.cf'
            cf_records.replace_records(donor,wrong,{root:source.image[root]})
            with self.assertRaisesRegex(ValueError,'did not register'):
                harness.prepare_addressed(root,addressed_files,set(),resource_cf=str(wrong))
            unresolved=work/'unresolved-calculation-value.cf'
            value,=(item for plan,item in predefined.calculation_links(target.image[key],owner_id=owner) if plan==provider)
            missing=target.image[key].replace(value.encode('ascii'),str(uuid.uuid4()).encode('ascii'))
            self.assertNotEqual(missing,target.image[key])
            cf_records.replace_records(donor,unresolved,{key:missing})
            with self.assertRaisesRegex(ValueError,'reverse export|predefined'):
                harness.prepare_addressed(root,addressed_files,set(),resource_cf=str(unresolved))
            packet=harness.prepare_addressed(root,addressed_files,set(),resource_cf=str(donor))
            verify(packet,packet['review'])

        with self.subTest(route='addressed-native-root'):
            from crs_tools.changes.root_registration_edits import PLAN_FILE

            registration=harness.case.working/PLAN_FILE
            cls=metadata_identifiers.class_id(KIND)
            before=groups[cls]
            _,target_groups,_=native_collections.groups(target.image[root],root,'Configuration',target.platform)
            registration.write_text(json.dumps(dict(schema=1,collections={KIND:dict(before=before,after=target_groups[cls])})),
                                    encoding='utf-8')
            packet=harness.prepare_addressed(root,[registration,*addressed_files[1:]],{root},resource_cf=str(donor))
            verify(packet,packet['review'])
            compiled=harness.prepare_addressed(root,[registration,*addressed_files[1:]],{root})
            verify(compiled,compiled['review'],supplied=False)

        with self.subTest(route='partial'):
            cache=repository_cache.Cache(work/'partial-cache')
            state=dict(platform=source.platform,root_id=root,objects=source.rows,
                repository_id=harness.case.data['repository_id'],repository_version=harness.case.data['repository_version'])
            generation=cache.publish(source.image,state)['generation']
            compiler=dict(cache_directory=str(cache.directory),executable=harness.case.compiler)
            working=work/'partial-work'
            basis=repository_baseline.initialize(dict(compiler,generation=generation,allow_partial=True,
                                                       working_directory=str(working)))
            stage(working)
            snapshots={oid:snapshot(oid,row,source.image[oid],
                {s.val(name):source.image[s.val(name)] for name in row[0][11][1::2]}) for oid,row in source.objects.items()}

            current=dict(repository_id=state['repository_id'],repository='fixture',platform=source.platform,
                         repository_version=state['repository_version'],repository_version_after=state['repository_version'],
                         context=source.context)
            for supplied in (True,False):
                resources=dict(resource_cf=str(donor)) if supplied else {}
                packet=self.prepare_partial_resource(cache,basis,working,work/f'agent-{supplied}',current,
                                                     snapshots,{root,provider},**resources)
                packet_file=Path(packet['packet_file'])
                manifest=commit_artifacts.artifact(packet_file.parent)['packet']
                verify(dict(manifest,data=base64.b64encode(packet_file.read_bytes())),packet['plan'],supplied=supplied)

        with self.subTest(route='complete'):
            complete,_=self.complete_model(source)
            stage(complete.working)
            packet,_=complete.prepare_and_advance(direct_cache=True,resource_cf=donor)
            verify(packet,packet)
            complete,_=self.complete_model(source)
            stage(complete.working)
            packet,_=complete.prepare_and_advance(direct_cache=True)
            verify(packet,packet,supplied=False)
            changed=self.cases['cross-linked']
            body=complete.image[owner]
            (complete.working/target.relative).write_text(changed['predefined_xml'],encoding='utf-8')
            _,sent=complete.prepare_and_advance(direct_cache=True)
            _,expected=self.inputs(changed)
            self.assertEqual(set(sent),{owner})
            self.assert_compiled_predefined(sent,owner,key,body,expected[key])

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_addressed_calculation_provider_rebinds_unsubmitted_consumer(self):
        from crs_tools.formats import xml_namespaces
        from test_partial_structure_preparation import PartialStoredPreparationTests,packet_objects

        origin=self.linked_source(managed_form=True)
        model,_=self.complete_model(origin)
        harness=PartialStoredPreparationTests()
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        harness.case.working=model.working
        harness.case.image=origin.image
        harness.case.data.update(context=origin.context,platform=origin.platform)
        links=predefined.calculation_links(origin.image[origin.key],owner_id=origin.owner)
        (provider,old),=(pair for pair in links if pair[0]!=origin.owner)
        provider_stream=provider+predefined.FAMILIES[KIND][1]
        provider_xml=model.working/(origin.records[provider]['path'].removesuffix('.xml')+'/Ext/Predefined.xml')
        consumer_xml=model.working/origin.relative
        original_provider=provider_xml.read_bytes()
        original_consumer=consumer_xml.read_bytes()
        replacement='cc2d4542-7f0d-4c96-98ac-fdf7fb127fb7'
        provider_xml.write_bytes(original_provider.replace(old.encode(),replacement.encode()))

        result=harness.prepare_addressed(provider,[provider_xml],set())
        packet=packet_objects(result)
        self.assertCountEqual(result['changed_ids'],(provider,origin.owner))
        self.assertEqual(set(packet[origin.owner][2]),{origin.key})
        self.assertEqual(set(packet[provider][2]),{provider_stream})
        self.assertEqual(packet[origin.owner][1],origin.image[origin.owner])
        self.assertEqual(packet[provider][1],origin.image[provider])
        self.assertEqual(consumer_xml.read_bytes(),original_consumer)
        actual=predefined.calculation_links(packet[origin.owner][2][origin.key],owner_id=origin.owner)
        self.assertEqual(actual,(links-{(provider,old)})|{(provider,replacement)})
        context_streams=result['review']['compilation_context']['stream_names']
        self.assertFalse(any(name.endswith('.0') for name in context_streams))

        raw=original_provider.decode('utf-8-sig')
        document,scopes=xml_namespaces.parse(raw)
        item,=(node for node in document if node.get('id')==old)
        reference=KIND+'.'+origin.records[provider]['name']+'.'+item.findtext('{*}Name')
        document.remove(item)
        provider_xml.write_bytes(xml_namespaces.render(document,raw,scopes).encode('utf-8'))
        with self.assertRaisesRegex(ValueError,'Predefined calculation resource retains a deleted item'):
            harness.prepare_addressed(provider,[provider_xml],set())

        raw=original_consumer.decode('utf-8-sig')
        document,scopes=xml_namespaces.parse(raw)
        for item in document:
            for table in list(item):
                matches=[node for node in table if node.text==reference]
                for node in matches:
                    table.remove(node)
                if matches and not len(table):
                    item.remove(table)
        consumer_xml.write_bytes(xml_namespaces.render(document,raw,scopes).encode('utf-8'))
        cleared=harness.prepare_addressed(provider,[provider_xml,consumer_xml],set())
        self.assertCountEqual(cleared['changed_ids'],(provider,origin.owner))
        packet=packet_objects(cleared)
        actual=predefined.calculation_links(packet[origin.owner][2][origin.key],owner_id=origin.owner)
        self.assertEqual(actual,links-{(provider,old)})

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_partial_cf_infers_unmaterialized_calculation_consumer(self):
        from crs_tools.formats import cf_records
        from crs_tools.build import partial_preparation
        from crs_tools.workspace import repository_baseline
        from crs_tools.cache import repository_cache
        from crs_tools.formats import xml_namespaces
        from test_partial_structure_preparation import packet_objects
        from test_repository_cache import snapshot

        origin=self.linked_source(managed_form=True)
        model,generation=self.complete_model(origin)
        state,source=model.cache.load_state()
        pairs=predefined.calculation_links(origin.image[origin.key],owner_id=origin.owner)
        (provider,old),=(pair for pair in pairs if pair[0]!=origin.owner)
        provider_stream=provider+predefined.FAMILIES[KIND][1]
        provider_path=origin.records[provider]['path'].removesuffix('.xml')+'/Ext/Predefined.xml'
        sparse=model.working.with_name('sparse')
        settings=dict(cache_directory=str(model.cache.directory),executable=model.executable)
        basis=repository_baseline.run(dict(settings,mode='initialize',generation=generation,allow_partial=True,
                                            working_directory=str(sparse)))
        options=dict(settings,baseline_id=basis['baseline_id'],object_ids=[provider])
        repository_baseline.run(dict(settings,mode='materialize',baseline_id=basis['baseline_id'],object_ids=[provider]))
        target=sparse/provider_path
        replacement='cc2d4542-7f0d-4c96-98ac-fdf7fb127fb7'
        self.assertIn(old.encode(),target.read_bytes())
        target.write_bytes(target.read_bytes().replace(old.encode(),replacement.encode()))

        plan=repository_baseline.run(dict(options,mode='plan_partial'))
        self.assertCountEqual(plan['object_ids'],(provider,origin.owner))
        self.assertCountEqual(plan['external_snapshot_ids'],(provider,origin.owner))
        compiled=repository_baseline.run(dict(options,mode='compile_partial',output_directory=str(sparse.with_name('compiled'))))
        self.assertCountEqual(compiled['changed_records'],(origin.key,provider_stream))
        review=Path(compiled['review_file'])
        frozen=Path(basis['manifest_file']).parent/'xml'/origin.relative
        self.assertEqual((review.parent/'submitted'/origin.relative).read_bytes(),frozen.read_bytes())
        self.assertFalse((sparse/origin.relative).exists())
        before,_=cf_records.record_fingerprints(source)
        after,_=cf_records.record_fingerprints(compiled['compiled_cf'])
        self.assertEqual(set(before),set(after))
        self.assertEqual({key for key,raw in before.items() if after[key]!=raw},{origin.key,provider_stream,'versions'})

        snapshots={oid:snapshot(oid,row,origin.image[oid],
            {s.val(name):origin.image[s.val(name)] for name in row[0][11][1::2]}) for oid,row in origin.objects.items()}
        request=dict(cache_directory=settings['cache_directory'],compilation_directory=str(review.parent),
                     review_sha256=compiled['review_sha256'],repository_id=state['repository_id'],repository='fixture',
                     platform=state['platform'],repository_version=state['repository_version'],
                     repository_version_after=state['repository_version'],context=origin.context,snapshots=snapshots)
        packet=packet_objects(partial_preparation.prepare(request))
        self.assertCountEqual(packet,(origin.owner,provider))
        self.assertEqual(set(packet[origin.owner][2]),{origin.key})
        self.assertEqual(set(packet[provider][2]),{provider_stream})
        linked=predefined.calculation_links(packet[origin.owner][2][origin.key],owner_id=origin.owner)
        self.assertEqual(linked,(pairs-{(provider,old)})|{(provider,replacement)})

        original_review=review.read_bytes()
        tampered=json.loads(original_review)
        tampered.pop('calculation_value_retargets')
        review.write_text(json.dumps(tampered),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'review differs'):
            partial_preparation.prepare(dict(request,review_sha256=repository_cache.digest(review.read_bytes())))
        review.write_bytes(original_review)

        raw=target.read_text(encoding='utf-8-sig')
        document,scopes=xml_namespaces.parse(raw)
        document[:]=[]
        target.write_bytes(xml_namespaces.render(document,raw,scopes).encode('utf-8'))
        with self.assertRaisesRegex(ValueError,'Predefined calculation resource retains a deleted item'):
            repository_baseline.run(dict(options,mode='plan_partial'))

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_complete_cf_rebinds_unchanged_calculation_resource_from_provider(self):
        from test_settings_storage import set_property

        origin=self.linked_source(managed_form=True)
        model,_=self.complete_model(origin)
        old_links=predefined.calculation_links(origin.image[origin.key],owner_id=origin.owner)
        provider,={oid for oid,_ in old_links if oid!=origin.owner}
        old,={value for oid,value in old_links if oid==provider}
        provider_key=provider+predefined.FAMILIES[KIND][1]
        provider_path=model.working/(origin.records[provider]['path'].removesuffix('.xml')+'/Ext/Predefined.xml')
        consumer_path=model.working/origin.relative
        consumer_xml=consumer_path.read_bytes()
        old_id=old
        for root_edit,replacement in ((False,'cc2d4542-7f0d-4c96-98ac-fdf7fb127fb7'),
                                      (True,'e2515da5-8e95-4505-9a05-73efb4903049')):
            with self.subTest(root_edit=root_edit):
                initial=model.image.copy() if root_edit else origin.image.copy()
                source=provider_path.read_bytes()
                self.assertIn(old_id.encode(),source)
                provider_path.write_bytes(source.replace(old_id.encode(),replacement.encode()))
                if root_edit:
                    set_property(model.working/'Configuration.xml','Comment','CRS calculation rebind')
                route='scoped-calculation-resource-compile' if root_edit else 'scoped-calculation-resource'
                _,packet=model.prepare_and_advance(direct_cache=True,expected_route=route)
                changed={origin.owner,provider}
                if root_edit:
                    changed.add(origin.root)
                self.assertEqual(set(packet),changed)
                self.assertEqual(packet[origin.owner][1],initial[origin.owner])
                self.assertEqual(packet[provider][1],initial[provider])
                self.assertEqual(set(packet[origin.owner][2]),{origin.key})
                self.assertEqual(set(packet[provider][2]),{provider_key})
                pairs=predefined.calculation_links(packet[origin.owner][2][origin.key],owner_id=origin.owner)
                self.assertEqual(pairs,(old_links-{(provider,old)})|{(provider,replacement)})
                self.assertEqual(set(model.image),set(initial))
                native_changes={origin.key,provider_key,'versions'}
                if root_edit:
                    native_changes.add(origin.root)
                self.assertEqual({key for key,raw in model.image.items() if raw!=initial[key]},native_changes)
                self.assertEqual(consumer_path.read_bytes(),consumer_xml)
                old_id=replacement

        provider_path.unlink()
        current_generation=model.cache.load_state()[0]['generation']
        with self.assertRaisesRegex(ValueError,'Predefined calculation resource retains a deleted item'):
            model.prepare_and_advance(direct_cache=True)
        self.assertEqual(model.cache.load_state()[0]['generation'],current_generation)

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_complete_cf_projects_retained_calculation_item_names(self):
        origin=self.linked_source(managed_form=True)
        old_links=predefined.calculation_links(origin.image[origin.key],owner_id=origin.owner)
        provider,={oid for oid,_ in old_links if oid!=origin.owner}
        provider_key=provider+predefined.FAMILIES[KIND][1]
        provider_path=origin.records[provider]['path'].removesuffix('.xml')+'/Ext/Predefined.xml'
        for edit in (False,True):
            with self.subTest(edit=edit):
                model,_=self.complete_model(origin)
                source=model.working/provider_path
                raw=source.read_bytes()
                self.assertIn(b'<Name>SecondaryBase</Name>',raw)
                source.write_bytes(raw.replace(b'<Name>SecondaryBase</Name>',b'<Name>RenamedBase</Name>'))
                consumer=model.working/origin.relative
                submitted=consumer.read_bytes()
                if edit:
                    edited=re.sub(rb'>Main</((?:\w+:)?Description)>',rb'>Edited Main</\1>',submitted,count=1)
                    self.assertNotEqual(edited,submitted)
                    submitted=edited
                    consumer.write_bytes(submitted)
                _,packet=model.prepare_and_advance(direct_cache=True)
                self.assertEqual(set(packet),{provider,origin.owner} if edit else {provider})
                self.assertEqual(set(packet[provider][2]),{provider_key})
                self.assertEqual(predefined.calculation_links(model.image[origin.key],owner_id=origin.owner),old_links)
                self.assertEqual(consumer.read_bytes(),submitted.replace(b'.SecondaryBase<',b'.RenamedBase<'))
                if not edit:
                    self.assertEqual(model.image[origin.key],origin.image[origin.key])

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_partial_cf_projects_retained_calculation_item_names(self):
        from crs_tools.formats import cf_records
        from crs_tools.build import partial_preparation
        from crs_tools.workspace import repository_baseline
        from test_partial_structure_preparation import PartialStoredPreparationTests,packet_objects
        from test_repository_cache import snapshot

        origin=self.linked_source(managed_form=True)
        model,generation=self.complete_model(origin)
        links=predefined.calculation_links(origin.image[origin.key],owner_id=origin.owner)
        provider,={oid for oid,_ in links if oid!=origin.owner}
        provider_key=provider+predefined.FAMILIES[KIND][1]
        provider_path=origin.records[provider]['path'].removesuffix('.xml')+'/Ext/Predefined.xml'
        sparse=model.working.with_name('sparse')
        settings=dict(cache_directory=str(model.cache.directory),executable=model.executable)
        basis=repository_baseline.run(dict(settings,mode='initialize',generation=generation,allow_partial=True,
                                            working_directory=str(sparse)))
        options=dict(settings,baseline_id=basis['baseline_id'],object_ids=[provider,origin.owner])
        repository_baseline.run(dict(options,mode='materialize'))
        path=sparse/provider_path
        raw=path.read_bytes()
        self.assertIn(b'<Name>SecondaryBase</Name>',raw)
        path.write_bytes(raw.replace(b'<Name>SecondaryBase</Name>',b'<Name>RenamedBase</Name>'))
        consumer=sparse/origin.relative
        raw=consumer.read_bytes()
        submitted=re.sub(rb'>Main</((?:\w+:)?Description)>',rb'>Edited Main</\1>',raw,count=1)
        self.assertNotEqual(submitted,raw)
        consumer.write_bytes(submitted)
        compiled=repository_baseline.run(dict(options,mode='compile_partial',output_directory=str(sparse.with_name('compiled'))))
        self.assertCountEqual(compiled['changed_records'],(origin.key,provider_key))
        self.assertIn(origin.relative,compiled['projected_reference_files'])
        self.assertEqual(consumer.read_bytes(),submitted)
        with cf_records.open_cf_records(compiled['compiled_cf'],file_backed=True) as read:
            self.assertEqual(predefined.calculation_links(read(origin.key)[1],owner_id=origin.owner),links)
        state,_=model.cache.load_state()
        snapshots={oid:snapshot(oid,row,origin.image[oid],
            {s.val(name):origin.image[s.val(name)] for name in row[0][11][1::2]}) for oid,row in origin.objects.items()}
        request=dict(cache_directory=settings['cache_directory'],compilation_directory=str(Path(compiled['review_file']).parent),
                     review_sha256=compiled['review_sha256'],repository_id=state['repository_id'],repository='fixture',
                     platform=state['platform'],repository_version=state['repository_version'],
                     repository_version_after=state['repository_version'],context=origin.context,snapshots=snapshots)
        packet=packet_objects(partial_preparation.prepare(request))
        expected_streams={provider:{provider_key},origin.owner:{origin.key}}
        self.assertEqual({oid:set(row[2]) for oid,row in packet.items()},expected_streams)
        self.assertEqual(predefined.calculation_links(packet[origin.owner][2][origin.key],owner_id=origin.owner),links)

        harness=PartialStoredPreparationTests()
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        harness.case.working=sparse
        harness.case.image=origin.image
        harness.case.data.update(context=origin.context,platform=origin.platform)
        addressed=packet_objects(harness.prepare_addressed(provider,[path,consumer],set()))
        self.assertEqual({oid:set(row[2]) for oid,row in addressed.items()},expected_streams)
        self.assertEqual(predefined.calculation_links(addressed[origin.owner][2][origin.key],owner_id=origin.owner),links)

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_complete_xml_edit_reuses_native_calculation_links(self):
        from crs_tools.build import ibcmd_backend
        from test_settings_storage import set_property

        origin=self.linked_source(managed_form=True)
        model,generation=self.complete_model(origin)
        path=model.working/origin.relative
        edited=origin.expected.replace(b'<Description>Main</Description>',b'<Description>Updated Main</Description>')
        self.assertNotEqual(edited,origin.expected)
        invalid=edited.replace(b'.CRSAPI_SecondaryCalcPlan.SecondaryBase<',b'.CRSAPI_SecondaryCalcPlan.UnknownValue<')
        self.assertNotEqual(invalid,edited)
        path.write_bytes(invalid)
        with self.assertRaisesRegex(ValueError,'UnknownValue'):
            model.prepare_and_advance(direct_cache=True)
        self.assertEqual(model.cache.load_state()[0]['generation'],generation)

        path.write_bytes(edited)
        _,packet=model.prepare_and_advance(direct_cache=True,expected_route='scoped-calculation-resource')
        self.assertEqual(set(packet),{origin.owner})
        _,body,streams=packet[origin.owner]
        self.assertEqual(body,origin.image[origin.owner])
        self.assertEqual(set(streams),{origin.key})
        self.assertEqual(set(model.image),set(origin.image))
        self.assertEqual({key for key,raw in model.image.items() if raw!=origin.image[key]},{origin.key,'versions'})

        preserved=native_base_and_leading_cells(streams[origin.key],origin.owner)
        self.assertEqual({section for _,section in preserved},{'Base','Leading'})
        self.assertEqual(preserved,native_base_and_leading_cells(origin.image[origin.key],origin.owner))
        stored=(Path(model.basis['baseline_directory'])/origin.relative).read_bytes()
        self.assertTrue(xml_compare.file_equal(origin.relative,edited,stored))

        before=dict(model.image)
        configuration=model.working/'Configuration.xml'
        set_property(configuration,'Comment','CRS root text only')
        _,packet=model.prepare_and_advance(direct_cache=True,expected_route='scoped-configuration-properties')
        self.assertEqual(set(packet),{origin.root})
        self.assertEqual({key for key,raw in model.image.items() if raw!=before[key]},
                         {origin.root,'versions'})

        before=dict(model.image)
        edited=edited.replace(b'Updated Main',b'Mixed edit')
        path.write_bytes(edited)
        set_property(configuration,'Comment','CRS mixed native links')
        language=next(row for row in origin.records.values() if row['kind']=='Language')
        set_property(model.working/language['path'],'Comment','CRS third change')
        _,packet=model.prepare_and_advance(direct_cache=True,expected_route='scoped-calculation-resource-compile')
        self.assertTrue({origin.root,origin.owner,language['id']}<=packet.keys())
        raw=packet[origin.owner][2][origin.key]
        self.assertEqual(native_base_and_leading_cells(raw,origin.owner),preserved)
        self.assertIn(b'Mixed edit',raw)
        self.assertEqual(set(model.image),set(before))
        self.assertEqual({key for key,raw in model.image.items() if raw!=before[key]},
                         {origin.root,origin.key,language['id'],'versions'})

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_complete_xml_combines_linked_edit_and_stored_removals(self):
        from crs_tools.formats import xml_namespaces
        from test_settings_storage import set_property

        origin=self.linked_source(managed_form=True,stored_branches=True)
        model,generation=self.complete_model(origin)
        root=model.working/'Configuration.xml'
        set_property(root,'Comment','CRS scoped removal')
        edited=origin.expected.replace(b'<Description>Main</Description>',b'<Description>Updated Main</Description>')
        (model.working/origin.relative).write_bytes(edited)
        task=next(row for row in origin.records.values() if row['kind']=='Task')
        process=next(row for row in origin.records.values() if row['kind']=='BusinessProcess')

        def remove(row):
            text=root.read_text(encoding='utf-8-sig')
            tree,scopes=xml_namespaces.parse(text)
            children=tree[0].find(Q+'ChildObjects')
            node,=(child for child in children.findall(Q+row['kind']) if child.text==row['name'])
            children.remove(node)
            root.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
            (model.working/row['path']).unlink()

        remove(task)
        reference=re.escape('Task.'+task['name'])
        with self.assertRaisesRegex(ValueError,reference+'|references.*delet|Missing.*[Dd]ependenc'):
            model.prepare_and_advance(direct_cache=True)
        self.assertEqual(model.cache.load_state()[0]['generation'],generation)

        remove(process)
        dto,packet=model.prepare_and_advance(direct_cache=True,expected_route='stored-collection-removal-compile')
        removed={task['id'],process['id']}
        self.assertEqual(set(dto['removed_ids']),removed)
        self.assertTrue({origin.root,origin.owner}<=packet.keys())
        _,body,streams=packet[origin.owner]
        self.assertEqual(body,origin.image[origin.owner])
        self.assertEqual(set(streams),{origin.key})
        self.assertEqual(native_base_and_leading_cells(streams[origin.key],origin.owner),
                         native_base_and_leading_cells(origin.image[origin.key],origin.owner))
        self.assertEqual(set(model.image),set(origin.image)-removed)
        self.assertEqual({key for key,raw in model.image.items() if raw!=origin.image[key]},
                         {origin.root,origin.key,'versions'})
        stored=(Path(model.basis['baseline_directory'])/origin.relative).read_bytes()
        self.assertTrue(xml_compare.file_equal(origin.relative,edited,stored))

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_complete_xml_combines_linked_edit_and_creation(self):
        from crs_tools.formats import cf_records
        from crs_tools.build import ibcmd_backend
        from crs_tools.cache import repository_cache
        from test_settings_storage import set_property

        origin=self.linked_source(managed_form=True)
        model,generation=self.complete_model(origin)
        root=model.working/'Configuration.xml'
        set_property(root,'Comment','CRS scoped creation')
        edited=origin.expected.replace(b'<Description>Main</Description>',b'<Description>Updated Main</Description>')
        (model.working/origin.relative).write_bytes(edited)
        target,oid=self.stage_constant(model)
        relative=target.relative_to(model.working).as_posix()
        declaration=target.read_bytes()

        execute=ibcmd_backend.Compiler.execute

        def omit_created_body(compiler,*args):
            result=execute(compiler,*args)
            if args[:2]==('cf','bootstrap') and Path(args[3]).name=='new-branches.cf':
                candidate=Path(args[3])
                incomplete=candidate.with_suffix('.incomplete.cf')
                versions=repository_cache.versions(cf_records.read_records(candidate,{'versions'})['versions'])
                del versions[oid]
                cf_records.replace_records(candidate,incomplete,{'versions':repository_cache.version_bytes(versions)},
                                              removed={oid})
                incomplete.replace(candidate)
            return result

        with mock.patch.object(ibcmd_backend.Compiler,'execute',omit_created_body):
            with self.assertRaisesRegex(ibcmd_backend.CompilationRejected,'Scoped compiler omitted a new declaration'):
                model.prepare_and_advance(direct_cache=True)
        self.assertEqual(model.cache.load_state()[0]['generation'],generation)

        prepare=ibcmd_backend.Compiler.prepare

        def verify_candidate_versions(compiler,*args):
            prepare(compiler,*args)
            prior=repository_cache.versions(compiler.before['versions'])
            current=repository_cache.versions(compiler.after['versions'])
            self.assertIn(oid,current)
            for name in compiler.before.keys()-{origin.root,origin.key,'versions'}:
                self.assertEqual(current[name],prior[name],name)

        with mock.patch.object(ibcmd_backend.Compiler,'prepare',verify_candidate_versions):
            dto,packet=model.prepare_and_advance(direct_cache=True,expected_route='scoped-creation-compile')
        self.assertEqual(dto['new_ids'],[oid])
        self.assertTrue({origin.root,origin.owner,oid}<=packet.keys())
        self.assertEqual(set(model.image)-set(origin.image),{oid})
        self.assertEqual({key for key,raw in origin.image.items() if raw!=model.image[key]},
                         {origin.root,origin.key,'versions'})
        self.assertEqual(native_base_and_leading_cells(model.image[origin.key],origin.owner),
                         native_base_and_leading_cells(origin.image[origin.key],origin.owner))
        stored=Path(model.basis['baseline_directory'])
        self.assertTrue(xml_compare.file_equal(relative,declaration,(stored/relative).read_bytes()))
        self.assertTrue(xml_compare.file_equal(origin.relative,edited,(stored/origin.relative).read_bytes()))

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_complete_xml_combines_creation_removal_and_linked_edit(self):
        from crs_tools.formats import xml_namespaces
        from test_settings_storage import set_property

        origin=self.linked_source(managed_form=True,stored_branches=True)
        model,generation=self.complete_model(origin)
        root=model.working/'Configuration.xml'
        set_property(root,'Comment','CRS mixed lifecycle')
        file=model.working/origin.relative
        edited=origin.expected.replace(b'<Description>Main</Description>',b'<Description>Updated Main</Description>')
        file.write_bytes(edited)
        declaration,created=self.stage_constant(model)
        task=next(row for row in origin.records.values() if row['kind']=='Task')
        process=next(row for row in origin.records.values() if row['kind']=='BusinessProcess')

        def remove(row):
            text=root.read_text(encoding='utf-8-sig')
            tree,scopes=xml_namespaces.parse(text)
            children=tree[0].find(Q+'ChildObjects')
            node,=(child for child in children.findall(Q+row['kind']) if child.text==row['name'])
            children.remove(node)
            root.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
            (model.working/row['path']).unlink()

        remove(task)
        with self.assertRaisesRegex(ValueError,re.escape('Task.'+task['name'])+'|references.*delet|Missing.*[Dd]ependenc'):
            model.prepare_and_advance(direct_cache=True)
        self.assertEqual(model.cache.load_state()[0]['generation'],generation)

        remove(process)
        dto,packet=model.prepare_and_advance(direct_cache=True,expected_route='stored-collection-removal-and-creation')
        removed={task['id'],process['id']}
        self.assertEqual(set(dto['removed_ids']),removed)
        self.assertEqual(dto['new_ids'],[created])
        self.assertTrue({origin.root,origin.owner,created}<=packet.keys())
        self.assertEqual(set(model.image),(set(origin.image)-removed)|{created})
        self.assertEqual({key for key,raw in model.image.items() if key in origin.image and raw!=origin.image[key]},
                         {origin.root,origin.key,'versions'})
        links=native_base_and_leading_cells(origin.image[origin.key],origin.owner)
        self.assertEqual(native_base_and_leading_cells(model.image[origin.key],origin.owner),links)

        prior=dict(model.image)
        replacement=str(uuid.uuid4())
        text=declaration.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(text)
        tree[0].set('uuid',replacement)
        for node in tree[0].iter(graph.XR+'GeneratedType'):
            for tag in ('TypeId','ValueId'):
                node.find(graph.XR+tag).text=str(uuid.uuid4())
        declaration.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        file.write_bytes(edited.replace(b'Updated Main',b'Updated again'))
        dto,packet=model.prepare_and_advance(direct_cache=True,expected_route='stored-collection-removal-and-creation')
        self.assertEqual(dto['removed_ids'],[created])
        self.assertEqual(dto['new_ids'],[replacement])
        self.assertIn(replacement,packet)
        self.assertEqual(set(model.image),(set(prior)-{created})|{replacement})
        self.assertEqual({name for name,raw in model.image.items() if name in prior and prior[name]!=raw},
                         {origin.root,origin.key,'versions'})
        self.assertEqual(native_base_and_leading_cells(model.image[origin.key],origin.owner),links)

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_complete_xml_rebinds_unchanged_business_process_to_recreated_task(self):
        from test_settings_storage import set_property

        origin=self.linked_source(managed_form=True,stored_branches=True)
        model,_=self.complete_model(origin)
        task=next(row for row in origin.records.values() if row['kind']=='Task')
        process=next(row for row in origin.records.values() if row['kind']=='BusinessProcess')
        before_process=(model.working/process['path']).read_bytes()
        new=self.replace_declaration_identities(model.working/task['path'])
        set_property(model.working/'Configuration.xml','Comment','CRS task replacement with retained process')
        target=origin.expected.replace(b'<Description>Main</Description>',b'<Description>Updated Main</Description>')
        (model.working/origin.relative).write_bytes(target)

        dto,packet=model.prepare_and_advance(direct_cache=True,expected_route='stored-collection-removal-and-creation')
        self.assertEqual(dto['removed_ids'],[task['id']])
        self.assertEqual(dto['new_ids'],[new])
        self.assertIn(process['id'],dto['changed_ids'])
        self.assertIn(task['id'].encode(),origin.image[process['id']])
        self.assertIn(new.encode(),packet[process['id']][1])
        self.assertNotIn(task['id'].encode(),packet[process['id']][1])
        self.assertFalse(packet[process['id']][2])
        stored=Path(model.basis['baseline_directory'])/process['path']
        self.assertTrue(xml_compare.file_equal(process['path'],before_process,stored.read_bytes()))
        self.assertEqual(set(model.image),(set(origin.image)-{task['id']})|{new})
        self.assertEqual({name for name,raw in model.image.items() if name in origin.image and raw!=origin.image[name]},
                         {origin.root,origin.key,process['id'],'versions'})

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_complete_xml_rebinds_retained_rights_and_rejects_stale_stream(self):
        from crs_tools.formats import cf_records
        from crs_tools.build import ibcmd_backend
        from crs_tools.changes import role_rights_native
        from test_partial_structure_preparation import set_default_roles
        from test_settings_storage import set_property

        origin=self.linked_source(managed_form=True,stored_branches=True)
        model,_=self.complete_model(origin)
        configuration=model.working/'Configuration.xml'
        task=next(row for row in origin.records.values() if row['kind']=='Task')
        process=next(row for row in origin.records.values() if row['kind']=='BusinessProcess')
        name='CRSRetainedTaskRights'
        role,declaration=set_default_roles(configuration,(),create=(name,))[name]
        path=declaration.with_suffix('')/'Ext/Rights.xml'
        path.parent.mkdir(parents=True)
        source=('<Rights xmlns="http://v8.1c.ru/8.2/roles" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                'xsi:type="Rights" version="2.21"><setForNewObjects>false</setForNewObjects>'
                '<setForAttributesByDefault>true</setForAttributesByDefault>'
                '<independentRightsOfChildObjects>false</independentRightsOfChildObjects>'
                f'<object><name>Task.{task["name"]}</name><right><name>Read</name><value>true</value></right></object>'
                '</Rights>').encode()
        path.write_bytes(source)
        model.prepare_and_advance(direct_cache=True)
        before=dict(model.image)
        generation=model.cache.load_state()[0]['generation']
        key=role+'.0'
        self.assertIn(task['id'],role_rights_native.file_references(before[key]))
        created=self.replace_declaration_identities(model.working/task['path'])
        set_property(configuration,'Comment','CRS task replacement with retained rights')
        changed=origin.expected.replace(b'<Description>Main</Description>',b'<Description>Updated Main</Description>')
        (model.working/origin.relative).write_bytes(changed)
        execute=ibcmd_backend.Compiler.execute

        def retain_stale_rights(compiler,*args):
            result=execute(compiler,*args)
            if args[:2]==('cf','bootstrap') and Path(args[3]).name=='new-branches.cf':
                candidate=Path(args[3])
                stale=candidate.with_suffix('.stale.cf')
                cf_records.replace_records(candidate,stale,{key:before[key]})
                stale.replace(candidate)
            return result

        with mock.patch.object(ibcmd_backend.Compiler,'execute',retain_stale_rights):
            with self.assertRaisesRegex(ibcmd_backend.CompilationRejected,'Compiled stream still references a retired identity'):
                model.prepare_and_advance(direct_cache=True)
        self.assertEqual(model.cache.load_state()[0]['generation'],generation)

        dto,packet=model.prepare_and_advance(direct_cache=True,expected_route='stored-collection-removal-and-creation')
        self.assertEqual(dto['new_ids'],[created])
        self.assertEqual(dto['removed_ids'],[task['id']])
        self.assertEqual(packet[role][1],before[role])
        self.assertEqual(set(packet[role][2]),{key})
        self.assertEqual(role_rights_native.file_references(packet[role][2][key]),{created})
        relative=path.relative_to(model.working).as_posix()
        stored=Path(model.basis['baseline_directory'])/relative
        self.assertTrue(xml_compare.file_equal(relative,source,stored.read_bytes()))
        self.assertEqual({name for name,raw in model.image.items() if name in before and raw!=before[name]},
                         {origin.root,origin.key,process['id'],key,'versions'})

    def stage_task_reference_form(self,model,task):
        from crs_tools.formats import xml_namespaces

        form_id=str(uuid.uuid4())
        name='CRSHeldTaskReferenceForm'
        declaration=model.working/'CommonForms'/(name+'.xml')
        definition=(f'<MetaDataObject xmlns="{Q[1:-1]}" xmlns:v8="{xml_namespaces.CORE}" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xmlns:app="http://v8.1c.ru/8.2/managed-application/core" version="2.21">'
            f'<CommonForm uuid="{form_id}"><Properties><Name>{name}</Name><Synonym/><Comment/>'
            '<FormType>Managed</FormType><IncludeHelpInContents>false</IncludeHelpInContents><UsePurposes>'
            '<v8:Value xsi:type="app:ApplicationUsePurpose">PlatformApplication</v8:Value>'
            '<v8:Value xsi:type="app:ApplicationUsePurpose">MobilePlatformApplication</v8:Value></UsePurposes>'
            '<UseInInterfaceCompatibilityMode>Any</UseInInterfaceCompatibilityMode>'
            '<UseStandardCommands>true</UseStandardCommands><ExtendedPresentation/><Explanation/>'
            '</Properties></CommonForm></MetaDataObject>')
        declaration.parent.mkdir()
        declaration.write_text(definition,encoding='utf-8')
        config=model.working/'Configuration.xml'
        text=config.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(text)
        E.SubElement(tree[0].find(Q+'ChildObjects'),Q+'CommonForm').text=name
        config.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')

        alias='cfg:TaskRef.'+task['name']
        form=(f'<lf:Form xmlns:lf="{F[1:-1]}" xmlns:v8="{xml_namespaces.CORE}" '
            'xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config" version="2.21">'
            '<lf:AutoCommandBar name="CommandBar" id="-1"/><lf:Attributes><lf:Attribute name="HeldTask" id="1">'
            f'<lf:Type><v8:Type>{alias}</v8:Type></lf:Type></lf:Attribute></lf:Attributes></lf:Form>').encode()
        path=declaration.with_suffix('')/'Ext/Form.xml'
        path.parent.mkdir(parents=True)
        path.write_bytes(form)
        return form_id,path,alias

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_complete_xml_rebinds_retained_form_attribute_to_recreated_task(self):
        origin=self.linked_source(managed_form=True,stored_branches=True)
        model,_=self.complete_model(origin)
        task=next(row for row in origin.records.values() if row['kind']=='Task')
        form_id,path,alias=self.stage_task_reference_form(model,task)
        form=path.read_bytes()
        created,_=model.prepare_and_advance(direct_cache=True,expected_route='scoped-creation-compile')
        self.assertIn(form_id,created['new_ids'])
        self.assertEqual(path.read_bytes(),form)
        before=dict(model.image)
        key=form_id+'.0'
        old_type=graph.generated_type_aliases(task)[alias]
        self.assertIn(old_type,external_dependencies.stream_references('CommonForm',form_id,before[form_id],{key:before[key]}))

        task_path=model.working/task['path']
        replacement=self.replace_declaration_identities(task_path)
        replaced=dict(node=E.fromstring(task_path.read_bytes())[0])
        new_type=graph.generated_type_aliases(replaced)[alias]
        dto,packet=model.prepare_and_advance(direct_cache=True,expected_route='stored-collection-removal-and-creation')
        self.assertEqual(dto['new_ids'],[replacement])
        self.assertEqual(dto['removed_ids'],[task['id']])
        _,body,streams=packet[form_id]
        self.assertEqual(body,before[form_id])
        self.assertEqual(model.image[form_id],before[form_id])
        self.assertEqual(set(streams),{key})
        links=external_dependencies.stream_references('CommonForm',form_id,body,streams)
        self.assertIn(new_type,links)
        self.assertNotIn(old_type,links)
        relative=path.relative_to(model.working)
        stored=Path(model.basis['baseline_directory'])/relative
        self.assertTrue(xml_compare.file_equal(relative.as_posix(),form,stored.read_bytes()))
        process=next(row['id'] for row in origin.records.values() if row['kind']=='BusinessProcess')
        self.assertEqual({name for name,raw in model.image.items() if name in before and raw!=before[name]},
                         {origin.root,process,key,'versions'})

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_complete_xml_rebuilds_form_without_rewriting_neighboring_calculation_layout(self):
        from crs_tools.exports import export_coverage
        from test_partial_form_modules import PartialFormModuleTests,prefixed_form_with_boolean_attribute
        from test_settings_storage import set_property

        origin=self.linked_source(managed_form=True,stored_branches=True)
        model,_=self.complete_model(origin)
        task=next(row for row in origin.records.values() if row['kind']=='Task')
        form_id,layout,_=self.stage_task_reference_form(model,task)
        fixture=PartialFormModuleTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        module=layout.with_suffix('')/'Module.bsl'
        module.parent.mkdir()
        module.write_bytes(fixture.original)
        model.prepare_and_advance(direct_cache=True,expected_route='scoped-creation-compile')

        before=dict(model.image)
        key=form_id+'.0'
        authored=prefixed_form_with_boolean_attribute(layout.read_bytes())
        layout.write_bytes(authored)
        dto,packet=model.prepare_and_advance(direct_cache=True,expected_route='scoped-form-bootstrap')
        self.assertEqual(dto['changed_ids'],[form_id])
        self.assertEqual(packet[form_id][1],before[form_id])
        self.assertEqual(set(packet[form_id][2]),{key})
        self.assertIn(b'SparseFlag',model.image[key])
        self.assertEqual(export_coverage._form_module(model.image[key]),export_coverage._form_module(before[key]))
        self.assertEqual({name for name,raw in model.image.items() if raw!=before[name]},{key,'versions'})
        self.assertEqual(layout.read_bytes(),authored)

        before=dict(model.image)
        authored=prefixed_form_with_boolean_attribute(authored,name='CompleteFlag',attribute_id=778)
        layout.write_bytes(authored)
        module.write_bytes(b'')
        set_property(model.working/'Configuration.xml','Comment','CRS form and existing native calculation resources')
        (model.working/origin.relative).write_bytes(origin.expected.replace(b'<Description>Main</Description>',
                                                                          b'<Description>Updated Main</Description>'))
        _,packet=model.prepare_and_advance(direct_cache=True,expected_route='scoped-calculation-resource-compile')
        self.assertEqual(packet[form_id][1],before[form_id])
        self.assertEqual(set(packet[form_id][2]),{key})
        self.assertIn(b'CompleteFlag',model.image[key])
        self.assertEqual(export_coverage._form_module(model.image[key]),'')
        self.assertEqual(native_base_and_leading_cells(model.image[origin.key],origin.owner),
                         native_base_and_leading_cells(before[origin.key],origin.owner))
        self.assertEqual({name for name,raw in model.image.items() if raw!=before[name]},
                         {origin.root,origin.key,key,'versions'})

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_complete_xml_edits_module_of_native_calculation_form_without_rebuilding_layout(self):
        from crs_tools.changes import partial_form_files
        from test_partial_form_modules import PartialFormModuleTests,prefixed_form_with_boolean_attribute
        from test_settings_storage import set_property

        origin=self.linked_source(managed_form=True,stored_branches=True)
        model,_=self.complete_model(origin)
        form_id,record=next((key,row) for key,row in origin.records.items()
                            if row['kind']=='Form' and row['parent_id']==origin.owner)
        key=form_id+'.0'
        form=(model.working/record['path']).with_suffix('')/'Ext/Form.xml'
        module=form.with_suffix('')/'Module.bsl'
        relative=module.relative_to(model.working).as_posix()
        original_layout=form.read_bytes()
        fixture=PartialFormModuleTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        module.write_bytes(fixture.original)

        dto,packet=model.prepare_and_advance(direct_cache=True,expected_route='scoped-form-module-load')
        self.assertIn(form_id,dto['changed_ids'])
        for oid in packet.keys()-{form_id}:
            self.assertEqual(packet[oid][1:],(origin.image[oid],{}))
        header,body,streams=packet[form_id]
        self.assertEqual(s.metadata_relations(header[0][14]),s.metadata_relations(origin.objects[form_id][0][14]))
        self.assertEqual(body,origin.image[form_id])
        self.assertEqual(set(streams),{key})
        partial_form_files.verify_module_only(origin.image[key],streams[key],relative,fixture.original)
        self.assertEqual({name for name,raw in model.image.items() if raw!=origin.image[name]},{key,'versions'})
        self.assertEqual(form.read_bytes(),original_layout)

        before=dict(model.image)
        module.write_bytes(b'')
        set_property(model.working/'Configuration.xml','Comment','CRS retained native form and calculation resources')
        (model.working/origin.relative).write_bytes(origin.expected.replace(b'<Description>Main</Description>',
                                                                          b'<Description>Updated Main</Description>'))
        _,packet=model.prepare_and_advance(direct_cache=True,expected_route='scoped-calculation-resource-compile')
        self.assertEqual(packet[form_id][1],before[form_id])
        self.assertEqual(set(packet[form_id][2]),{key})
        partial_form_files.verify_module_only(before[key],model.image[key],relative,b'')
        self.assertEqual(native_base_and_leading_cells(model.image[origin.key],origin.owner),
                         native_base_and_leading_cells(before[origin.key],origin.owner))
        self.assertEqual({name for name,raw in model.image.items() if raw!=before[name]},
                         {origin.root,origin.key,key,'versions'})

        task=next(row for row in origin.records.values() if row['kind']=='Task')
        other_id,other_form,_=self.stage_task_reference_form(model,task)
        model.prepare_and_advance(direct_cache=True,expected_route='scoped-creation-compile')
        before=dict(model.image)
        module.write_bytes(fixture.original)
        other_form.write_bytes(prefixed_form_with_boolean_attribute(other_form.read_bytes()))
        _,packet=model.prepare_and_advance(direct_cache=True,expected_route='scoped-form-bootstrap')
        self.assertEqual(set(packet[form_id][2]),{key})
        other_key=other_id+'.0'
        self.assertIn(b'SparseFlag',packet[other_id][2][other_key])
        partial_form_files.verify_module_only(before[key],model.image[key],relative,fixture.original)
        self.assertEqual({name for name,raw in model.image.items() if raw!=before[name]},{key,other_key,'versions'})

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_complete_xml_edits_layout_with_native_standard_calculation_columns(self):
        origin=self.linked_source(managed_form=True,stored_branches=True)
        model,_=self.complete_model(origin)
        form_id,record=next((key,row) for key,row in origin.records.items()
                            if row['kind']=='Form' and row['parent_id']==origin.owner)
        key=form_id+'.0'
        path=(model.working/record['path']).with_suffix('')/'Ext/Form.xml'
        source=self.cases['leading-cross-linked']['form_xml']
        root,scopes=xml_namespaces.parse(source)
        self.assertIsNone(root.find(F+'AutoTitle'))
        E.SubElement(root,F+'AutoTitle').text='false'
        path.write_bytes(xml_namespaces.render(root,source,scopes).encode())

        before=origin.image
        _,packet=model.prepare_and_advance(direct_cache=True)
        self.assertEqual(packet[form_id][1],before[form_id])
        self.assertEqual(set(packet[form_id][2]),{key})
        self.assertEqual({name for name,raw in model.image.items() if raw!=before[name]},{key,'versions'})
        owner_body=s.Parser(before[origin.owner].decode('utf-8-sig')).documents()[0]
        compiled.validate_form_interface(path.read_text(encoding='utf-8-sig'),owner_body,KIND,model.image[key],{})

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_addressed_form_attribute_keeps_the_native_standard_table_layout(self):
        from crs_tools.build import object_commit
        from crs_tools.changes import retained_form_attributes
        from test_repository_cache import snapshot
        from test_partial_structure_preparation import packet_objects

        origin=self.linked_source(managed_form=True,stored_branches=True)
        oid,form=next((key,row) for key,row in origin.records.items() if row['kind']=='Form' and row['parent_id']==origin.owner)
        name=form['path'].removesuffix('.xml')+'/Ext/Form.xml'
        key=oid+'.0'
        header=origin.objects[oid][0]
        selected=dict(id=oid,class_id=s.val(header[2]),parent_id=origin.owner,name=s.val(header[9]),
                      version=int(s.val(header[5])),deleted=False)
        sources=dict(context=origin.context,snapshots=[],repository='fixture',repository_id=str(uuid.uuid4()),
                     repository_version=str(uuid.uuid4()),description=selected)
        reads=set()

        def fetch(ids,streams):
            reads.update(row['name'] for row in streams)
            return dict(sources,platform=origin.platform,repository_version_after=sources['repository_version'],
                        snapshots={oid:snapshot(oid,origin.objects[oid],origin.image[oid],
                           {row['name']:origin.image[row['name']] for row in streams if row['owner_id']==oid}) for oid in ids})

        original=self.cases['leading-cross-linked']['form_xml']
        root,scopes=xml_namespaces.parse(original)
        attribute=E.SubElement(root.find(F+'Attributes'),F+'Attribute',name='CRSLayoutLocalFlag',id='9999')
        E.SubElement(E.SubElement(attribute,F+'Type'),'{'+xml_namespaces.CORE+'}Type').text='xs:boolean'
        root.set('xmlns:xs','http://www.w3.org/2001/XMLSchema')
        authored=xml_namespaces.render(root,original,scopes).encode()
        E.SubElement(root,F+'AutoTitle').text='false'
        self.assertIsNone(retained_form_attributes.projection(name,original.encode(),
            xml_namespaces.render(root,original,scopes).encode()))

        with TemporaryDirectory() as work:
            target=Path(work)/name
            target.parent.mkdir(parents=True)
            target.write_bytes(authored)
            module=target.with_suffix('')/'Module.bsl'
            module.parent.mkdir()
            bsl=b'\n'+export_coverage._form_module(origin.image[key]).encode()
            module.write_bytes(bsl)
            request=dict(object_id=oid,expected_version=selected['version'],platform=origin.platform,sources=sources,
                         executable=os.environ['CRS_IBCMD_TEST_EXE'],directory=work)
            with mock.patch.object(retained_form_attributes,'bootstrap',wraps=retained_form_attributes.bootstrap) as fallback:
                packet=object_commit.prepare(request,fetcher=fetch)
            fallback.assert_called_once()
            self.assertEqual(fallback.call_args.kwargs['paths'],{name})

        self.assertEqual(reads,{key})
        self.assertEqual(packet['changed_ids'],[oid])
        self.assertEqual(packet['target_files'][name],authored)
        _,body,payloads=packet_objects(packet)[oid]
        self.assertEqual(body,origin.image[oid])
        self.assertEqual(set(payloads),{key})
        self.assertTrue(xml_compare.file_equal(module.name,bsl,export_coverage._form_module(payloads[key]).encode()))
        before,after=(forms.bundle(raw) for raw in (origin.image[key],payloads[key]))
        self.assertEqual(s.render(after[1]),s.render(before[1]))
        self.assertIn('CRSLayoutLocalFlag',[s.val(row[3]) for row in forms.attribute_entries(after)])

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
    def test_partial_form_attribute_keeps_layout_and_prepares_one_stream(self):
        from crs_tools.build import partial_preparation
        from crs_tools.workspace import repository_baseline
        from crs_tools.cache import repository_cache
        from crs_tools.changes import retained_form_attributes
        from test_partial_form_modules import prefixed_form_with_boolean_attribute
        from test_partial_structure_preparation import packet_objects
        from test_repository_cache import snapshot

        origin=self.linked_source(managed_form=True,stored_branches=True)
        oid,form=next((key,row) for key,row in origin.records.items() if row['kind']=='Form' and row['parent_id']==origin.owner)
        name=form['path'].removesuffix('.xml')+'/Ext/Form.xml'
        module_name=name.removesuffix('.xml')+'/Module.bsl'
        key=oid+'.0'
        before=forms.bundle(origin.image[key])
        original_bsl=export_coverage._form_module(origin.image[key]).encode()
        snapshots={identity:snapshot(identity,docs,origin.image[identity],
            {s.val(stream):origin.image[s.val(stream)] for stream in docs[0][11][1::2]})
            for identity,docs in origin.objects.items()}
        executable=os.environ['CRS_IBCMD_TEST_EXE']
        state=dict(root_id=origin.root,platform=origin.platform,objects=origin.rows,
                   repository_id=str(uuid.uuid4()),repository_version=str(uuid.uuid4()))
        with TemporaryDirectory() as work:
            work=Path(work)
            cache=repository_cache.Cache(work/'cache')
            generation=cache.publish(origin.image,state)['generation']
            basis=repository_baseline.initialize(dict(allow_partial=True,cache_directory=str(cache.directory),
                generation=generation,executable=executable,working_directory=str(work/'working')))
            partial_workspace.materialize(dict(cache_directory=str(cache.directory),baseline_id=basis['baseline_id'],object_ids=[oid]))
            working=Path(basis['working_directory'])
            layout=working/name
            source=layout.read_bytes()
            changed=prefixed_form_with_boolean_attribute(source,name='CRSLayoutLocalFlag',attribute_id=9999)
            layout.write_bytes(changed)
            options=dict(mode='compile_partial',cache_directory=str(cache.directory),
                         baseline_id=basis['baseline_id'],executable=executable)
            for edit_module in (False,True):
                with self.subTest(edit_module=edit_module):
                    target_bsl=original_bsl
                    if edit_module:
                        target_bsl=b'\r\n'+original_bsl
                        module=working/module_name
                        module.parent.mkdir(parents=True,exist_ok=True)
                        module.write_bytes(target_bsl)
                    compiled=repository_baseline.run(dict(options,output_directory=str(work/f'compiled-{edit_module}')))
                    self.assertEqual(compiled['compiler'],'ibcmd-bootstrap-form')
                    self.assertEqual(compiled['changed_records'],[key])
                    self.assertEqual(set(compiled['changed_files']),{name,module_name} if edit_module else {name})
                    packet=partial_preparation.prepare(dict(cache_directory=str(cache.directory),
                        compilation_directory=str(Path(compiled['review_file']).parent),review_sha256=compiled['review_sha256'],
                        repository='fixture',repository_id=state['repository_id'],platform=origin.platform,
                        repository_version=state['repository_version'],repository_version_after=state['repository_version'],
                        context=origin.context,snapshots=snapshots))
                    sent=packet_objects(packet)
                    self.assertEqual(set(sent),{oid})
                    _,body,streams=sent[oid]
                    self.assertEqual(body,origin.image[oid])
                    self.assertEqual(set(streams),{key})
                    self.assertTrue(xml_compare.file_equal(module_name,target_bsl,export_coverage._form_module(streams[key]).encode()))
                    after=forms.bundle(streams[key])
                    replaced={2,3} if edit_module else {3}
                    self.assertEqual([s.render(value) for index,value in enumerate(before) if index not in replaced],
                                     [s.render(value) for index,value in enumerate(after) if index not in replaced])
                    self.assertIn('CRSLayoutLocalFlag',[s.val(row[3]) for row in forms.attribute_entries(after)])
                    if edit_module:
                        _,original_attributes,target_attributes=retained_form_attributes.projection(name,source,changed)
                        without_module=retained_form_attributes.retain_layout(origin.image[key],streams[key],name,
                            original_attributes,target_attributes,None)
                        self.assertEqual(export_coverage._form_module(without_module).encode(),original_bsl)

            text=changed.decode('utf-8')
            root,scopes=xml_namespaces.parse(text)
            field=next(node for node in root.iter(F+'InputField')
                       if node.findtext(F+'DataPath')=='Object.BaseCalculationTypes.LineNumber')
            E.SubElement(field,F+'Visible').text='false'
            visual=xml_namespaces.render(root,text,scopes).encode()
            self.assertIsNone(retained_form_attributes.projection(name,source,visual))
            layout.write_bytes(visual)
            with self.assertRaisesRegex(ValueError,'form bootstrap also failed'):
                repository_baseline.run(dict(options,output_directory=str(work/'visual')))
            self.assertFalse((work/'visual').exists())

    def test_module_only_reference_proof_requires_the_original_native_owner(self):
        origin=self.linked_source(managed_form=True,stored_branches=True)
        form_id,form=next((key,row) for key,row in origin.records.items()
                            if row['kind']=='Form' and row['parent_id']==origin.owner)
        index=graph.TypeIndex(origin.records,origin.image,origin.platform)
        request=dict(_source_types=index,_compiled_types=index)
        relations=s.metadata_relations(origin.objects[form_id][0][14])
        args=(request,'ChartOfCalculationTypesForm',form_id+'.0',relations,form['parent_id'],origin.image)
        self.assertTrue(compiled.retained_form_context(*args,origin.image))
        changed=dict(origin.image)
        changed[origin.owner]+=b'\n'
        self.assertFalse(compiled.retained_form_context(*args,changed))

    def prepare_linked_calculation_types(self, *, clear):
        from crs_tools.exports import partial_baseline
        from crs_tools.build import partial_preparation
        from crs_tools.workspace import repository_baseline
        from crs_tools.cache import repository_cache
        from test_partial_structure_preparation import PartialStoredPreparationTests,packet_objects
        from test_repository_cache import snapshot

        origin=self.linked_source()
        owner,key,root=origin.owner,origin.key,origin.root
        platform,image,objects,source,rows=origin.platform,origin.image,origin.objects,origin.context,origin.rows
        harness=PartialStoredPreparationTests()
        harness.setUp()
        self.addCleanup(harness.doCleanups)

        def verify(dto):
            sent = packet_objects(dto)
            self.assertEqual(set(sent), {owner})
            _,body,streams = sent[owner]
            self.assertEqual(body, image[owner])
            self.assertEqual(set(streams), {key})
            if clear:
                self.assertFalse(predefined.read(streams[key],KIND))
                self.assertFalse(predefined.calculation_links(streams[key],owner_id=owner))
            else:
                self.assertEqual(native_base_and_leading_cells(streams[key],owner),native_base_and_leading_cells(image[key],owner))
                self.assertIn(b'Updated Main',streams[key])

        relative = origin.relative
        if clear:
            target=(b'<PredefinedData xmlns="http://v8.1c.ru/8.3/xcf/predef" '
                    b'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                    b'xsi:type="CalculationTypePredefinedItems" version="2.21"/>')
        else:
            target=origin.expected.replace(b'<Description>Main</Description>',b'<Description>Updated Main</Description>')
            self.assertNotEqual(target,origin.expected)
        work = harness.case.work
        harness.case.working = work/'addressed-source'
        harness.case.image = image
        harness.case.data.update(context=source,repository_version=str(uuid.uuid4()))
        edited = harness.case.working/relative
        edited.parent.mkdir(parents=True)
        edited.write_bytes(target)
        addressed = harness.prepare_addressed(owner,[edited],set())
        verify(addressed)
        if clear:
            self.assertIn(relative,addressed['review']['unavailable_source_xml'])
        else:
            changed=target.replace(b'.CRSAPI_SecondaryCalcPlan.SecondaryBase<',
                                   b'.CRSAPI_SecondaryCalcPlan.UnknownValue<')
            self.assertNotEqual(changed,target)
            edited.write_bytes(changed)
            with self.assertRaisesRegex(ValueError,'UnknownValue'):
                harness.prepare_addressed(owner,[edited],set())

        state = dict(platform=platform,root_id=root,objects=rows,
            repository_id=harness.case.data['repository_id'],repository_version=harness.case.data['repository_version'])
        cache = repository_cache.Cache(work/'linked-calculation-cache')
        generation = cache.publish(image,state)['generation']
        basis = repository_baseline.run(dict(mode='initialize',allow_partial=True,cache_directory=str(cache.directory),
            generation=generation,working_directory=str(work/'partial-linked-calculations'),executable=harness.case.compiler))
        coverage = partial_baseline.verify(Path(basis['manifest_file']).parent,basis)
        self.assertEqual(coverage['entries'][key]['status'],'opaque' if clear else 'supported')
        self.assertEqual(coverage['entries'][key]['outputs'],[] if clear else [relative])
        partial_workspace.materialize(dict(cache_directory=str(cache.directory),baseline_id=basis['baseline_id'],object_ids=[owner]))
        edited = Path(basis['working_directory'])/relative
        edited.parent.mkdir(parents=True,exist_ok=True)
        edited.write_bytes(target)
        compiled = repository_baseline.run(dict(mode='compile_partial',cache_directory=str(cache.directory),
            baseline_id=basis['baseline_id'],executable=harness.case.compiler,output_directory=str(work/'compiled-calculation')))
        saved = {oid:snapshot(oid,row,image[oid],{s.val(name):image[s.val(name)] for name in row[0][11][1::2]})
                 for oid,row in objects.items()}
        partial = partial_preparation.prepare(dict(cache_directory=str(cache.directory),
            compilation_directory=str(Path(compiled['review_file']).parent),review_sha256=compiled['review_sha256'],
            repository_id=state['repository_id'],repository='fixture',platform=platform,
            repository_version=state['repository_version'],repository_version_after=state['repository_version'],
            context=source,snapshots=saved))
        verify(partial)

    def test_only_a_whole_replacement_can_use_a_proved_omitted_source(self):
        case=self.cases['leading-cross-linked'];records,image=self.inputs(case)
        oid=E.fromstring(case['xml'])[0].get('uuid');key=oid+'.2'
        path=records[oid]['path'][:-4]+'/Ext/Predefined.xml'
        with self.assertRaises(export_coverage.OmittedPredefinedExport) as omitted:
            export_coverage.require_complete_export({key:image[key]},records,{})
        error=omitted.exception
        self.assertEqual((error.stream,error.path),(key,path))
        companion=oid+'.1'
        resources=object_resources.plan_records(records,records,{path:{}})
        ctx=SimpleNamespace(rows={oid:dict(externals={key:'old-stream-version'})},image=image)
        with mock.patch.object(object_resources,'read_source',side_effect=[error,None]) as read:
            proof=object_resources.read_replacement_sources(ctx,oid,{key,companion},resources)
            self.assertEqual(read.call_args_list,[mock.call(ctx,oid,{key,companion}),mock.call(ctx,oid,{companion})])
            self.assertEqual(proof,{path:dict(object_id=oid,stream=key,version='old-stream-version',
                                                sha256=hashlib.sha256(image[key]).hexdigest())})
        with mock.patch.object(object_resources,'read_source',side_effect=error):
            with self.assertRaises(export_coverage.OmittedPredefinedExport):
                object_resources.read_replacement_sources(ctx,oid,{key},dict(resources,whole=set()))
            target=path.replace(records[oid]['path'][:-4],'ChartsOfCalculationTypes/RenamedPlan')
            moved=dict(resources,routes={key:dict(resources['routes'][key],path=target)})
            reviewed=object_resources.read_replacement_sources(ctx,oid,{key},moved)
            self.assertEqual(reviewed,{target:dict(proof[path],source_path=path)})
        with mock.patch.object(object_resources,'read_source',side_effect=ValueError('bad native stream')):
            with self.assertRaisesRegex(ValueError,'bad native stream'):
                object_resources.read_replacement_sources(ctx,oid,{key},resources)

    def test_partial_source_proof_is_recomputed_from_the_opaque_native_stream(self):
        case=self.cases['leading-cross-linked'];records,image=self.inputs(case)
        oid=E.fromstring(case['xml'])[0].get('uuid');key=oid+'.2'
        path=records[oid]['path'];raw=case['xml'].encode()
        data=dict(objects={oid:dict(definition=dict(path=path))},
                  files={path:dict(bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest())},
                  entries={key:dict(owner_id=oid,status='opaque',outputs=[],version='old-stream-version')})
        with TemporaryDirectory() as temp:
            frozen=Path(temp);declaration=frozen/path
            declaration.parent.mkdir(parents=True);declaration.write_bytes(raw)
            cf=frozen/'original.cf'
            with mock.patch('crs_tools.formats.cf_records.read_records',return_value={key:image[key]}):
                proof,attachment,represented,unavailable=partial_resource_files.prove_sources({},data,frozen,cf,{key},frozen)
                self.assertIsNone(attachment);self.assertEqual(represented,{})
                target=next(iter(unavailable))
                review=dict(resource_lifecycle=dict(source_streams={key:dict(path=target)}),source_proof=proof,unavailable_source_xml=unavailable)
                partial_resource_files.validate_source_proof(review,data,frozen,cf,frozen)
                unavailable[next(iter(unavailable))]['sha256']='0'*64
                with self.assertRaisesRegex(ValueError,'proof differs from current native source'):
                    partial_resource_files.validate_source_proof(review,data,frozen,cf,frozen)

    def test_known_named_block_order_is_equivalent_without_ignoring_contents(self):
        native=self.cases['linked']['predefined_xml'];exported=self.data['compiled_predefined_xml']
        self.assertTrue(xml_compare.file_equal('Ext/Predefined.xml',native.encode(),exported.encode()))
        changed=exported.replace('.BaseA</CalculationType>','.LeadingA</CalculationType>')
        self.assertFalse(xml_compare.file_equal('Ext/Predefined.xml',native.encode(),changed.encode()))

    def test_row_order_and_unrelated_xml_remain_significant(self):
        prefix='<PredefinedData xmlns="'+P[1:-1]+'" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:type="CalculationTypePredefinedItems"><Item>'
        left=prefix+'<Base><CalculationType>A</CalculationType><CalculationType>B</CalculationType></Base></Item></PredefinedData>'
        right=left.replace('<CalculationType>A</CalculationType><CalculationType>B</CalculationType>','<CalculationType>B</CalculationType><CalculationType>A</CalculationType>')
        self.assertNotEqual(xml_compare.document(left),xml_compare.document(right))
        first='<Root><Item><Base/><Leading/></Item></Root>';last='<Root><Item><Leading/><Base/></Item></Root>'
        self.assertNotEqual(xml_compare.document(first),xml_compare.document(last))

    def test_duplicate_named_sections_are_not_normalized(self):
        xml='<PredefinedData xmlns="'+P[1:-1]+'" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:type="CalculationTypePredefinedItems"><Item><Base/><Base/></Item></PredefinedData>'
        with self.assertRaisesRegex(ValueError,'Duplicate predefined calculation section'):xml_compare.document(xml)

    def test_xml_space_preserve_keeps_named_section_order(self):
        xml='<PredefinedData xmlns="'+P[1:-1]+'" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:type="CalculationTypePredefinedItems" xml:space="preserve"><Item><Base/><Leading/></Item></PredefinedData>'
        self.assertNotEqual(xml_compare.document(xml),xml_compare.document(xml.replace('<Base/><Leading/>','<Leading/><Base/>')))


if __name__=='__main__':unittest.main()
