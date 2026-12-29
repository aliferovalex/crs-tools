"""An addressed DCS resource must survive an independent inverse conversion."""
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from crs_tools.changes import object_resources
from crs_tools.build import row_audit
from crs_tools.compiler.compiler_report import CompilationRejected
from crs_tools.formats import native_metadata, schema_content as dcs
from crs_tools.repository.cf_versions import digest
from crs_tools.workspace import complete_history as history, historical_schema as audit


def wrap(body):
    return (f'<SchemaFile><dataCompositionSchema xmlns="{dcs.SCHEMA}">{body}'
            '</dataCompositionSchema></SchemaFile>').encode('utf-8-sig')


def bundle(main, settings, layout):
    data = [main, *settings]
    return pack('<II'+'Q'*len(data),0,len(settings),*map(len,data))+b''.join(data)+layout


class SchemaTests(TestCase):
    def setUp(self):
        variants = ''.join(f'<settingsVariant><name xmlns="{dcs.SETTINGS}">{name}</name></settingsVariant>'
                           for name in ('Main','Other'))
        self.type_id = str(uuid4())
        self.main = wrap('<query>First\r\n Second </query>'
                         f'<TypeId xmlns="{dcs.CORE}">{self.type_id}</TypeId>'+variants)
        self.settings = [f'<Settings xmlns="{dcs.SETTINGS}"><item>{n}</item></Settings>'.encode()
                         for n in ('alpha','bravo')]
        self.layout = wrap('<template>title</template>')
        self.raw = bundle(self.main,self.settings,self.layout)
        self.owner = str(uuid4())
        self.route = dict(codec='Template',template_type='DataCompositionSchema',
                          path='CommonTemplates/Test/Ext/Template.xml',owner_id=self.owner)

    def test_complete_report_schema_loads_predecessor_index_before_projection(self):
        oid = self.owner
        key = oid+'.0'
        names = {oid:'Report.Sales.Template.Main',key:'Report.Sales.Template.Main.Template'}
        path = history.delta.declaration(names[oid])[0]
        route = dict(self.route,path=path[:-4]+'/Ext/Template.xml')
        versions = {oid:'same',key:'new'}
        target = (None,None,None,names,versions)
        prior = (*target[:4],{oid:'same',key:'old'})
        data = dict(files={path:{}},dump=target,permitted=set())
        state = dict(entries=versions)
        left = Mock(return_value=(None,self.raw))
        right = Mock(state=state,number=7)
        inventory = Mock()
        records = {oid:dict(kind='Template',path=path)}
        with (patch.object(history.cf_versions,'expected_versions',return_value=versions),
              patch.object(history,'frozen_bytes',return_value=b'owner'),
              patch.object(history.delta,'_declarations',return_value=(records,{path})),
              patch.object(history.native_asset_owners,'routes',return_value={key:route}),
              patch.object(history,'_direct',return_value=({},{})),
              patch.object(history.historical_rows,'project',return_value={}) as project,
              patch.object(history.delta,'revision_blocks',return_value=(b'dump',target))):
            outputs, merged = history._project(None,data['files'],state,None,prior,
                {oid:dict(externals={key:'new'})},{},dict(ibcmd=True),None,data,
                context_at=lambda:right, previous_at=lambda view:left, inventory_at=inventory)
        inventory.assert_called_once_with(left)
        self.assertIs(project.call_args.kwargs['type_index'],inventory.return_value)
        self.assertEqual(project.call_args.kwargs['touched'],{oid})
        self.assertEqual(outputs,{history.delta.DUMP:b'dump'})
        self.assertIs(merged,target)

    def test_validate_both_containers_even_if_bytes_match(self):
        for bad in (b'invalid', self.raw.replace(self.type_id.encode(), b'x'*36),
                    bundle(wrap(f'<field xmlns:xsi="{dcs.XSI}" xsi:type="bad:Value"/>'),[],self.layout),bundle(self.main,self.settings[:-1],self.layout),
                    bundle(self.layout,self.settings,self.layout),
                    bundle(self.main,[self.layout,self.settings[1]],self.layout),
                    bundle(self.main,self.settings,self.settings[0]),
                    bundle(self.main.replace(b'Main',b'Other'),self.settings,self.layout),
                    bundle(self.main.replace(b'SchemaFile',b'Wrong'),self.settings,self.layout)):
            with self.subTest(length=len(bad)), self.assertRaises(ValueError):
                object_resources.source_values_equal(self.route,bad,bad)

    def test_preserve_text_types_variant_order_and_layout(self):
        clean = bundle(self.main.replace(b'\r\n',b'\n'),self.settings,self.layout)
        self.assertTrue(object_resources.source_values_equal(self.route,self.raw,clean))
        for name, bad in [
                ('schema',self.raw.replace(b'First',b'Third')),
                ('schema',self.raw.replace(b' Second ',b' Second!')),
                ('schema',self.raw.replace(b'Main',b'Side')),
                ('schema',bundle(wrap('<query>First</query>'),[],self.layout)),
                ('schema',bundle(self.main.replace(self.type_id.encode(),str(uuid4()).encode()),self.settings,self.layout)),
                ('Settings[1]',bundle(self.main,self.settings[::-1],self.layout)),
                ('Settings[2]',self.raw.replace(b'bravo',b'other')),
                ('layout',self.raw.replace(b'title',b'other'))]:
            difference = object_resources.schema_difference(self.raw,bad)
            self.assertIn(difference,('Settings count',name))
            self.assertFalse(object_resources.source_values_equal(self.route,self.raw,bad))
            with self.assertRaisesRegex(ValueError,'Native DCS differs'):
                object_resources.source_values_equal(self.route,self.raw,bad,require_schema=True)

    def test_only_historical_inverse_may_omit_legacy_empty_slots(self):
        field = (f'<dataSet xmlns:xsi="{dcs.XSI}"><field xsi:type="DataSetFieldField">'
                 '<dataPath>A</dataPath><field>A</field><title/><valueType/><appearance/>'
                 '</field><query>select 1</query></dataSet>')
        calculated = ('<calculatedField><dataPath>B</dataPath><expression>A</expression>'
                      '<title/><appearance/><valueType/></calculatedField>')
        variants = ''.join(f'<settingsVariant><name xmlns="{dcs.SETTINGS}">{n}</name></settingsVariant>'
                           for n in ('First','Second'))
        first = f'<Settings xmlns="{dcs.SETTINGS}">\n\t<outputParameters/>\n</Settings>'
        nested = (f'<Settings xmlns="{dcs.SETTINGS}" xmlns:xsi="{dcs.XSI}">'
                  '<selection/><filter>keep</filter><outputParameters/>'
                  '<item xsi:type="StructureItemGroup"><groupItems/><order/><selection/><outputParameters/>'
                  '<item xsi:type="StructureItemGroup"><order/><selection/><outputParameters/>'
                  '</item></item></Settings>')
        def build(body=field+calculated, settings=nested, layout=self.layout):
            return bundle(wrap(body+variants), [first.encode(),settings.encode()], layout)

        empty = f'<Settings xmlns="{dcs.SETTINGS}"/>'.encode()
        clean = bundle(wrap((field+calculated).replace('<appearance/>','')+variants),
                       [empty,nested.replace('<outputParameters/>','').encode()],self.layout)
        raw = build()
        self.assertTrue(object_resources.source_values_equal(self.route,raw,clean,
                                                             require_schema=True,historical=True))
        self.assertFalse(object_resources.source_values_equal(self.route,raw,clean))
        self.assertEqual(object_resources.schema_difference(clean,raw,historical=True),'schema')
        self.assertIsNone(object_resources.schema_difference(raw,clean,historical=True))
        for marker in ('<appearance value="1"/>','<appearance> </appearance>',
                       '<appearance>text</appearance>', '<appearance><value/></appearance>',
                       '<appearance><!--kept--></appearance>', '<appearance xmlns="urn:other"/>',
                       '<appearance/>important','<appearance/><appearance/>','<inputParameters/>'):
            with self.subTest(marker=marker):
                changed = build(field.replace('<appearance/>',marker)+calculated)
                self.assertEqual(object_resources.schema_difference(changed,clean,historical=True),'schema')
        for marker in ('<outputParameters x="1"/>','<outputParameters>text</outputParameters>',
                       '<outputParameters><item/></outputParameters>', '<outputParameters xmlns="urn:bad"/>',
                       '<inputParameters/>','<outputParameters/>important'):
            with self.subTest(marker=marker):
                changed = build(settings=nested.replace('<outputParameters/>',marker,1))
                self.assertEqual(object_resources.schema_difference(changed,clean,historical=True),'Settings[2]')
        for old,new in (('StructureItemGroup','OtherGroup'),('item','otherNode')):
            unsupported = nested.replace(old,new)
            main,one,_,tail = dcs.unpack(clean)
            altered = bundle(main,[one,unsupported.replace('<outputParameters/>','').encode()],tail)
            self.assertEqual(object_resources.schema_difference(build(settings=unsupported),altered,
                                                               historical=True),'Settings[2]')
        for old,new in (('DataSetFieldField','OtherField'),('dataSet','unrelated'),
                        ('<dataSet ', '<dataSet xml:space="preserve" ')):
            unsupported = field.replace(old,new)
            main = wrap((unsupported+calculated).replace('<appearance/>','')+variants)
            altered = bundle(main,dcs.unpack(clean)[1:-1],self.layout)
            self.assertEqual(object_resources.schema_difference(build(unsupported+calculated),altered,
                                                               historical=True),'schema')
        for altered in (field.replace('select 1','select 2'),
                        field.replace('<valueType/><appearance/>','<appearance/><valueType/>')):
            self.assertEqual(object_resources.schema_difference(build(altered+calculated),clean,
                                                               historical=True),'schema')
        for src, dst in ((b'keep',b'wrong'), (b'<filter>keep</filter>',b'<filter/>'),
                         (b'<order/><selection/>',b'<selection/><order/>')):
            main,one,two,tail = dcs.unpack(clean)
            altered = bundle(main,[one,two.replace(src,dst)],tail)
            self.assertEqual(object_resources.schema_difference(raw,altered,historical=True),'Settings[2]')
        layout = wrap(calculated)
        self.assertEqual(object_resources.schema_difference(build(layout=layout),
                         clean.replace(self.layout,wrap(calculated.replace('<appearance/>',''))),
                         historical=True),'layout')

    def test_no_default_omission_in_other_paths_or_for_types(self):
        def difference(old, new):
            return object_resources.schema_difference(bundle(wrap(old),[],self.layout),
                bundle(wrap(new),[],self.layout),historical=True)
        for owner in ('unrelated','calculatedField','dataSet'):
            value = f'<{owner}><appearance/></{owner}>'
            self.assertEqual(difference(value,value.replace('<appearance/>','')),'schema')
        extra = ('<calculatedField><dataPath>B</dataPath><expression>A</expression>'
                 '<title/><appearance/><valueType/></calculatedField>')
        for old,new in (('<inputParameters/>',''),('<Type>sample</Type>',f'<TypeId>{self.type_id}</TypeId>')):
            self.assertEqual(difference(extra+old,extra.replace('<appearance/>','')+new),'schema')

    def test_foreign_owner_stream_or_missing_provider_never_reaches_audit(self):
        record = dict(path='CommonTemplates/Test.xml',kind='CommonTemplate')
        state = dict(root_id='root',entries={'root':'pinned'},objects={self.owner:dict(parent_id='root')})
        right = Mock(state=state,return_value=(None,self.raw))
        left = Mock(state=state,return_value=(None,self.raw))
        key = self.owner+'.0'
        inputs = {self.route['path']:{},'Configuration.xml':{}}
        def context(route,stream):
            return audit.context(left,right,record,route,stream,None,inputs)
        with self.assertRaisesRegex(ValueError,'binding'):
            context(self.route,str(uuid4())+'.0')
        with self.assertRaisesRegex(ValueError,'binding'):
            context(dict(self.route,path='CommonTemplates/Other/Ext/Template.xml'),key)
        with patch.object(audit,'frozen_bytes',return_value=b'<Document/>'), \
                patch.object(audit.partial_cf,'provider_paths',return_value=set()):
            self.assertIsNone(context(self.route,key))
        left.assert_called_once_with(key)
        right.assert_called_once_with(key)

    def test_manifest_binds_key_family_size_hashes_and_all_files(self):
        with TemporaryDirectory() as work:
            folder = Path(work)
            key = self.owner+'.0'
            binary = native_metadata.compress(self.raw)
            rows = folder/'native'
            rows.mkdir()
            target = rows/(key+'__part0.bin')
            target.write_bytes(binary)
            header = 'file_name\tfamily\tbytes\tblob_sha256\tplain_sha256\n'
            entry = [key,'kind body',str(len(binary)),digest(binary),digest(self.raw)]
            report = dict(root=str(folder/'input'),rows=str(folder/'stored'),
                          failures=0,failure_reasons={},produced_rows=1)
            def read(values):
                (folder/'rows.tsv').write_text(header+'\t'.join(values)+'\n',encoding='utf-8')
                return row_audit.read_row(folder,report,key,family='kind body')
            self.assertEqual(read(entry),self.raw)
            for i, forged in enumerate((str(uuid4())+'.0','descriptor','1','0'*64,'1'*64)):
                with self.assertRaises(ValueError):
                    read(entry[:i]+[forged]+entry[i+1:])
            (rows/'foreign').write_bytes(binary)
            with self.assertRaises(ValueError):
                read(entry)

    def test_actual_xml_is_compiled_without_stored_stream(self):
        with TemporaryDirectory() as work:
            driver = Mock(work=work)
            path = self.route['path']
            record = dict(path='CommonTemplates/Test.xml')
            variants = ''.join(f'<settingsVariant><s:name>{name}</s:name><s:settings/></settingsVariant>'
                               for name in ('Main','Other'))
            actual = (f'<DataCompositionSchema xmlns="{dcs.SCHEMA}" xmlns:s="{dcs.SETTINGS}">'
                      f'{variants}</DataCompositionSchema>').encode()
            files = {path:actual,
                     record['path']:b'owner'}
            def run():
                return audit.verify(driver,'8.3.27',{},record,self.route,self.owner+'.0',self.raw,files)
            with patch.object(row_audit,'compile_row',return_value=self.raw) as compile_row:
                self.assertTrue(run())
                self.assertEqual(compile_row.call_args.args[2],files)
                self.assertNotIn('prior',compile_row.call_args.kwargs)
                compile_row.return_value = self.raw.replace(b'bravo',b'other')
                with self.assertRaisesRegex(ValueError,'Settings'):
                    run()
                for bad in (actual.replace(b'Main',b'Other'),actual.replace(b'<s:settings/>',b'')):
                    files[path] = bad
                    with self.assertRaisesRegex(ValueError,'Exported DCS'):
                        run()
                files[path] = actual
                compile_row.side_effect = CompilationRejected('missing', report={
                    'failure_reasons':{'Catalog | descriptor | unknown type cfg:CatalogRef.A':1}})
                self.assertFalse(run())
                compile_row.side_effect = CompilationRejected('damaged', report={
                    'failure_reasons':{'invalid data':1}})
                with self.assertRaisesRegex(ValueError, 'inverse compilation rejected'):
                    run()
