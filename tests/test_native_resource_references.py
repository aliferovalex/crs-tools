"""Typed resource links participate in graph and deletion checks, not UUID scans."""
import base64,copy,json,sys,types,unittest
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree as E
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import compiled_dependencies, external_dependencies as dependencies
from crs_tools.metadata import metadata_identifiers as ids
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import native_resource_references as refs
from crs_tools.metadata import native_streams, native_asset_owners
from crs_tools.changes import standalone_exchange
from test_command_interface_dependencies import ROOT,FEATURE,COMMAND,ROLE,GROUP,root_record
from test_repository_cache import docs,snapshot


def page(template=0,right=False):
    item='{0,{0,'+COMMAND+'},10,{0,{0,{"B",1},1,'+ROLE+ ',{"B",0}}}}'
    return ('{1,'+str(template)+',1,'+item+(','+'1,'+item if right else ',0')+',2}').encode()


class ResourceReferencesTests(unittest.TestCase):
    def test_standalone_keeps_exchange_plan_in_settings_without_turning_it_into_a_priority(self):
        compiled=f'{{2,1,{ROLE},0,3,{GROUP},2,{COMMAND},2,{GROUP},2,{s.ZERO},1,300,1000,0,0}}'.encode()
        expected=f'{{2,1,{ROLE},0,2,{COMMAND},2,{GROUP},2,{GROUP},0,600,1500,0,30}}'
        proof=dict(selector=GROUP,extended=True,options=['0','600','1500','0','30'])
        result=standalone_exchange.install(compiled,proof)
        layout=refs.standalone_layout(result)
        self.assertEqual(s.render(layout.fields),expected)
        self.assertEqual(layout.references,{COMMAND,ROLE,GROUP})
        with self.assertRaisesRegex(ValueError,'retain the exported exchange-plan reference'):
            standalone_exchange.install(f'{{2,0,0,0,{s.ZERO},1,300,1000,0,0}}'.encode(),proof)
        with self.assertRaisesRegex(ValueError,'settings differ from the prepared file'):
            standalone_exchange.verify(compiled,proof)
        with self.assertRaisesRegex(ValueError,'Unsupported standalone exchange settings'):
            standalone_exchange.native_settings(refs.standalone_layout(expected.replace('1500,0,30','1500,30,0').encode()))

    def test_standalone_legacy_defaults_preserve_actual_exchange_settings(self):
        defaults=(b'<StandaloneContent xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21">'
                  b'<DataExchangeSettings><ExchangeOnChangeData>true</ExchangeOnChangeData>'
                  b'<ExchangePeriod>300</ExchangePeriod><TransactionCount>1000</TransactionCount>'
                  b'<InactiveNodesCleanupTimeout>0</InactiveNodesCleanupTimeout></DataExchangeSettings></StandaloneContent>')
        source=f'{{2,0,0,0,{s.ZERO},0,600,1500,0,30}}'.encode()
        data=dict(root_id=ROOT,objects={})
        proof=standalone_exchange.plan(data,FEATURE+'.f',defaults,source,defaults)
        self.assertEqual(proof['options'],['0','600','1500','0','30'])
        updated=defaults.replace(b'>300<',b'>900<')
        proof=standalone_exchange.plan(data,FEATURE+'.f',updated,source,defaults)
        self.assertEqual(proof['options'],['0','900','1500','0','30'])
        explicit=defaults.replace(b'<DataExchangeSettings>',b'<DataExchangeSettings><ExchangePlanUUID/>')
        proof=standalone_exchange.plan(data,FEATURE+'.f',explicit,source,defaults)
        self.assertEqual(proof['options'],['1','300','1000','0','0'])

    def test_standard_command_group_ids_are_special_only_in_group_positions(self):
        standard='77ea1b8f-dd79-4717-9dba-5628e7f348cf'
        raw=f'{{7,0,1,1,{{0,{COMMAND}}},{standard},1,1,1,{standard},{{0,{COMMAND}}},0,1,2,{standard},{GROUP},0}}'
        self.assertEqual(refs.command_interface(raw.encode()),{COMMAND,GROUP})
        raw=raw.replace(COMMAND,standard)
        self.assertEqual(refs.command_interface(raw.encode()),{standard,GROUP})

    def test_form_ui_class_header_and_zero_are_not_metadata_dependencies(self):
        marker=ids.group_id('ManagedFormUI')
        raw=('{4,{59,{22,{-1,'+marker+'},0,'+COMMAND+',{0,'+ROLE+'},'+s.ZERO+'}},"",{0}}').encode()
        self.assertEqual(dependencies.stream_ids('CommonForm',b'unused',raw),{COMMAND,ROLE})
        raw=('{4,{59,0,'+marker+'},"",{0}}').encode()
        self.assertEqual(dependencies.stream_ids('CommonForm',b'unused',raw),{marker})

    def test_form_dispatch_table_excludes_only_its_event_uuid_slots(self):
        event='9f2e5ddb-3492-4f5d-8f0d-416b8d1d5c5b'
        table=f'{{1,{event},"",1,0,{event},0,2,"AfterHandler",1}}'
        malformed=table.replace('AfterHandler",1','AfterHandler",7')
        for dispatch,ordinary,expected in ((table,ROLE,{ROLE}),(table,event,{event}),(malformed,ROLE,{event,ROLE})):
            layout=f'{{4,{{59,{dispatch},{ordinary}}},"",{{0}}}}'.encode()
            self.assertEqual(dependencies.form_ids(layout),expected)

    def test_standalone_decoder_context_uses_one_real_sibling_module_and_prefers_loaded_data(self):
        owner=ROOT;keys={owner+'.f'};available={owner+'.f',owner+'.0',owner+'.6'}
        self.assertEqual(native_streams.decoder_context('Configuration',keys,available,{owner+'.6'}),{owner+'.6'})
        self.assertEqual(native_streams.decoder_context('Configuration',{owner+'.8'},available),set())
        self.assertEqual(native_streams.decoder_context('Catalog',{owner+'.1c'},available),set())
        with self.assertRaisesRegex(ValueError,'requires a real configuration module stream'):
            native_streams.decoder_context('Configuration',keys,{owner+'.f',owner+'.unknown'})

    def index_resource(self,table=COMMAND,field=ROLE):
        return ('{1,{1,{"#",'+refs.INDEX_TYPE+',{1,'+GROUP+',{2,{"#",'+refs.INDEX_FIELD_TYPE+',{1,{0,'+field+'}}},'
            '{"#",'+refs.INDEX_FIELD_TYPE+',{1,{-5}}}},{0},"IndexName",{0,'+table+'},1,'+s.ZERO+'}}}}').encode()

    def test_index_local_and_type_ids_are_not_metadata_references(self):
        self.assertEqual(refs.additional_indexes(self.index_resource()),{COMMAND,ROLE})
        self.assertEqual(refs.additional_indexes(b'{1,{0}}'),set())
        for local in (refs.INDEX_TYPE,refs.INDEX_FIELD_TYPE,GROUP):
            self.assertNotIn(local,refs.additional_indexes(self.index_resource()))

    def test_standard_index_codes_can_be_observed_without_becoming_metadata_links(self):
        codes=set();raw=self.index_resource().replace(b'{-5}',b'{-4}')
        self.assertEqual(refs.additional_indexes(raw,standard_fields=codes),{COMMAND,ROLE})
        self.assertEqual(codes,{-4})

    def test_nonportable_index_field_is_rejected_only_for_new_affected_streams(self):
        raw=self.index_resource().replace(b'{-5}',b'{-4}')
        main=self.index_resource(table=ROOT).replace(b'{-5}',b'{-4}')
        for kind,suffix in (('Document','.3'),('Catalog','.1d')):
            metadata=docs(ROOT,s.ZERO)[0];metadata[2]=s.atom(ids.class_id(kind));stream=ROOT+suffix
            with self.subTest(kind=kind):
                with self.assertRaisesRegex(ValueError,'AdditionalIndexes LineNumber'):
                    native_streams.validate_writes(metadata,{stream:raw})
                native_streams.validate_writes(metadata,{stream:None})
                native_streams.validate_writes(metadata,{})
                native_streams.validate_writes(metadata,{stream:self.index_resource()})
                native_streams.validate_writes(metadata,{ROOT+'.unknown':raw})
                native_streams.validate_writes(metadata,{stream:main})
        metadata=docs(ROOT,s.ZERO)[0];metadata[2]=s.atom(ids.class_id('AccumulationRegister'))
        native_streams.validate_writes(metadata,{ROOT+'.4':main})

    def test_additional_indexes_require_complete_typed_layout(self):
        good=self.index_resource()
        invalid=[b'{2,{0}}',b'{1,{0},0}',b'{1,{1}}',good.replace(refs.INDEX_TYPE.encode(),refs.INDEX_FIELD_TYPE.encode()),
            good.replace(b'{2,{"#"',b'{3,{"#"'),good.replace(b'{0,'+ROLE.encode()+b'}',b'{1,'+ROLE.encode()+b'}'),
            good.replace(b'{-5}',b'{5}'),good.replace(b'{-5}',b'{-0}'),good.replace(b'{-5}',b'{-2147483649}'),
            good.replace(COMMAND.encode(),b'"'+COMMAND.encode()+b'"'),good.replace(ROLE.encode(),s.ZERO.encode()),
            good.replace(b'"IndexName"',b'IndexName'),good.replace(b',1,'+s.ZERO.encode(),b',1,'+ROLE.encode())]
        for raw in invalid:
            with self.subTest(raw=raw),self.assertRaises(ValueError):refs.additional_indexes(raw)

    def test_style_keys_colors_fonts_borders_and_brand_trailer_are_typed_references(self):
        for revision in (1,2):
            color=('{3,3,{0,'+ROLE+'}}') if revision==1 else ('{4,3,{0,'+ROLE+'},3}')
            font=('{'+('7' if revision==1 else '8')+',2,62,{0,'+ROLE+'},120,700,0,1,0,1,100}')
            raw=('{'+str(revision)+',3,{{0,'+COMMAND+'},0,'+color+'},{{-20},1,'+font+'},{{-18},2,{3,1,{0,'+ROLE+'},0,0,0}}'+
                (', {1,{0,'+color+'}}' if revision==2 else '')+'}').encode()
            self.assertEqual(refs.style(raw),{COMMAND,ROLE})
        for raw in (b'{1,0}',b'{2,0,{0}}',b'{1,1,{{-1},0,{3,2,{20}}}}'):
            self.assertEqual(refs.style(raw),set())

    def test_invalid_style_counts_revisions_and_reference_shapes_fail(self):
        good=('{1,1,{{0,'+COMMAND+'},0,{3,0,{255}}}}').encode()
        bad=[b'{0,0}',b'{3,0}',b'{1,0,0}',b'{2,0}',b'{1,1}',b'{1,-1}',
            good.replace(COMMAND.encode(),s.ZERO.encode()),good.replace(COMMAND.encode(),b'"'+COMMAND.encode()+b'"'),
            good.replace(b'{0,'+COMMAND.encode()+b'}',b'{1,'+COMMAND.encode()+b'}'),
            good.replace(b'{3,0,{255}}',b'{4,0,{255},0}'),
            good.replace(b'{255}',b'{"'+ROLE.encode()+b'"}'),
            b'{2,1,{{-1},0,{4,0,{255},1}},{0}}',b'{1,1,{{-20},1,{7,2,1,{-20},1,100}}}']
        for raw in bad:
            with self.subTest(raw=raw),self.assertRaises(ValueError):refs.style(raw)

    def test_independent_designer_streams_have_expected_typed_links(self):
        fixture=json.loads(Path(__file__).parent.joinpath('fixtures/native_resource_references.json').read_text())
        for role,entry in fixture['streams'].items():
            with self.subTest(role=role):
                self.assertEqual(refs.references(role,base64.b64decode(entry['native'])),set(entry['references']))

    def test_home_page_reads_both_columns_and_role_visibility(self):
        for template in (0,1,2):
            self.assertEqual(refs.home_page(page(template,template!=0)),{COMMAND,ROLE})
        self.assertEqual(refs.home_page(b'{1,0,0,0,2}'),set())
        self.assertEqual(refs.home_page(b'{1,0,0,0}'),set())  # Earlier platform shape.
        self.assertEqual(refs.home_page(page()[:-3]+b'}'),{COMMAND,ROLE})

    def test_home_page_legacy_slot_is_equal_only_to_the_default_display(self):
        from crs_tools.changes.object_resources import source_values_equal

        route=dict(codec='HomePageWorkArea',path='Ext/HomePageWorkArea.xml')
        default=page();legacy=default[:-3]+b'}'
        self.assertTrue(source_values_equal(route,legacy,default))
        for altered in (default[:-2]+b'0}',default[:-2]+b'1}',default.replace(b'},10,',b'},11,')):
            self.assertFalse(source_values_equal(route,legacy,altered))

    def test_invalid_home_page_layout_and_typed_values_fail(self):
        good=page()
        invalid=[b'{2,0,0,0,2}',b'{1,3,0,0,2}',b'{1,0,-1,0,2}',b'{1,0,100001}',
                 b'{1,0,0,0,3}',b'{1,0,0,0,2,0}',b'{1,0,1}',page(0,True),
                 good.replace(COMMAND.encode(),b'"'+COMMAND.encode()+b'"'),
                 good.replace(COMMAND.encode(),s.ZERO.encode()),good.replace(b'},10,',b'},-1,'),
                 good.replace(b'{"B",1}',b'{"B",4}'),good.replace(ROLE.encode(),b'no-role')]
        for raw in invalid:
            with self.subTest(raw=raw[:50]),self.assertRaises(ValueError):refs.home_page(raw)

    def test_exchange_plan_versions_and_all_registration_modes(self):
        for version in ('1','2'):
            for mode in range(2):
                raw=('{'+version+',1,'+COMMAND+','+str(mode)+(',0' if version=='2' else '')+'}').encode()
                self.assertEqual(refs.exchange_plan(raw),{COMMAND})
        self.assertEqual(refs.exchange_plan(b'{1,0}'),set())
        self.assertEqual(refs.exchange_plan(b'{2,0,0}'),set())
        duplicate=('{2,2,'+COMMAND+',0,'+COMMAND+',1,0}').encode()
        self.assertEqual(refs.exchange_plan(duplicate),{COMMAND})
        with self.assertRaisesRegex(ValueError,'Duplicate native exchange plan participant'):
            refs.exchange_plan_modes(duplicate)

    def test_exchange_plan_requires_complete_layout_and_known_modes(self):
        good=('{2,1,'+COMMAND+',1,0}').encode()
        invalid=[b'{3,0,0}',b'{2,0}',b'{2,0,1}',b'{2,0,0,0}',b'{1,0,0}',b'{2,-1,0}',
                 b'{2,100001}',good.replace(b',1,0}',b',2,0}'),good.replace(b',1,0}',b',3,0}'),good.replace(COMMAND.encode(),b'bad'),
                 good.replace(COMMAND.encode(),b'"'+COMMAND.encode()+b'"'),good.replace(COMMAND.encode(),s.ZERO.encode())]
        for raw in invalid:
            with self.subTest(raw=raw[:50]),self.assertRaises(ValueError):refs.exchange_plan(raw)
        with self.assertRaises(ValueError):refs.references('opaque',b'{2,0,0}')

    def test_standalone_native_designer_fixtures_include_used_and_unused_links(self):
        for name in ('native_standalone_content.json','native_standalone_unused_content.json'):
            fixture=json.loads(Path(__file__).parent.joinpath('fixtures',name).read_text())
            entry=fixture['stream']
            self.assertEqual(refs.standalone_content(base64.b64decode(entry['native'])),set(entry['references']))

    def test_standalone_compact_extended_and_all_three_lists(self):
        self.assertEqual(refs.standalone_content(b'{2,0}'),set())
        self.assertEqual(refs.standalone_content(('{2,1,'+COMMAND+'}').encode()),{COMMAND})
        extended=('{2,1,'+COMMAND+',1,'+ROLE+',1,'+GROUP+',2,'+s.ZERO+',1,300,1000,0,0}').encode()
        self.assertEqual(refs.standalone_content(extended),{COMMAND,ROLE,GROUP})
        self.assertEqual(refs.standalone_content(('{2,0,0,0,'+s.ZERO+',0,123,42,9,0}').encode()),set())
        self.assertEqual(refs.standalone_content(('{2,0,0,0,'+ROLE+',1,300,1000,0,0}').encode()),{ROLE})

    def test_standalone_does_not_scan_unknown_tails_or_skip_malformed_sections(self):
        good=('{2,1,'+COMMAND+',1,'+ROLE+',1,'+GROUP+',2,'+s.ZERO+',1,300,1000,0,0}').encode()
        invalid=[b'{1,0}',b'{2,0,0}',b'{2,100001}',b'{2,-1}',
                 good.replace(COMMAND.encode(),b'"'+COMMAND.encode()+b'"'),
                 good.replace(COMMAND.encode(),s.ZERO.encode()),
                 good.replace((GROUP+',2,').encode(),(GROUP+',1,').encode()),
                 good.replace(s.ZERO.encode(),b'1'),good.replace(b',1,300,',b',2,300,'),
                 good.replace(b',300,',b',-1,'),good[:-1],good[:-1]+b',0}',good[:-2]+b'-1}']
        for raw in invalid:
            with self.subTest(raw=raw[:50]),self.assertRaises(ValueError):refs.standalone_content(raw)

    def test_reader_registry_drives_structured_roles_and_codecs(self):
        self.assertLessEqual(set(refs.READERS),set(native_streams.CODEC_ROLES.values()))
        for codec,role in native_streams.CODEC_ROLES.items():
            if role in refs.READERS:
                self.assertIn(role,native_streams.STRUCTURED_ROLES)
                self.assertIn(codec,native_streams.STRUCTURED_CODECS)
                self.assertTrue(any(row['codec']==codec for row in native_streams._ROUTES))
        self.assertNotIn('opaque',native_streams.STRUCTURED_ROLES)
        self.assertNotIn('Module',native_streams.STRUCTURED_CODECS)

    def cases(self):
        yield 'Configuration','home-page',FEATURE+'.8',page(),b'{1,0,0,0,2}'
        yield 'ExchangePlan','exchange-plan-content',ROOT+'.1',('{2,2,'+COMMAND+',1,'+ROLE+',0,0}').encode(),b'{2,0,0}'
        yield 'Configuration','standalone-content',FEATURE+'.f',('{2,1,'+COMMAND+',1,'+ROLE+',0,'+s.ZERO+',1,300,1000,0,0}').encode(),b'{2,0}'
        yield 'Style','style',ROOT+'.0',('{1,1,{{0,'+COMMAND+'},0,{3,3,{0,'+ROLE+'}}}}').encode(),b'{1,0}'
        yield 'Catalog','additional-indexes',ROOT+'.1d',self.index_resource(),b'{1,{0}}'

    def record(self,kind):
        return root_record() if kind=='Configuration' else dict(id=ROOT,kind=kind,path='ExchangePlans/Test.xml',node=E.Element('ExchangePlan'))

    def test_resource_roles_feed_the_general_dependency_reader(self):
        for kind,role,name,raw,empty in self.cases():
            with self.subTest(kind=kind):
                owners=native_asset_owners.asset_owners({ROOT:self.record(kind)})
                self.assertEqual(native_streams.roles(kind,ROOT,[name],owners),{name:role})
                self.assertEqual(dependencies.stream_references(kind,ROOT,b'{0}',{name:raw},owners),{COMMAND,ROLE})
                self.assertEqual(dependencies.stream_references(kind,ROOT,b'{0}',{name:empty},owners),set())

    def test_retained_resource_blocks_deletion_but_cleared_or_removed_stream_allows_it(self):
        for kind,role,name,raw,empty in self.cases():
            with self.subTest(kind=kind):
                metadata=docs(ROOT,s.ZERO,streams={name:GROUP});metadata[0][2]=s.atom(ids.class_id(kind))
                if kind=='Configuration':metadata[0][13]=[s.atom(1),s.atom(FEATURE)]
                index=types.SimpleNamespace(inventory={ROOT:self.record(kind)},facts=mock.Mock())
                request=dict(platform='8.5.1.1529',_source_types=index,storage=snapshot(ROOT,metadata,b'{0}',{name:raw}))
                self.assertTrue(dependencies.watched(metadata[0]))
                with self.assertRaisesRegex(ValueError,'external stream references deleted metadata'):
                    dependencies.validate_streams(request,{ROOT:metadata},{ROOT},{COMMAND},{})
                changed={ROOT:(copy.deepcopy(metadata),b'{0}',[(name,s.compress(empty))])}
                dependencies.validate_streams(request,{ROOT:metadata},{ROOT},{COMMAND},changed)
                changed[ROOT][0][0][11]=[s.atom(0)];changed[ROOT][2].clear()
                dependencies.validate_streams(request,{ROOT:metadata},{ROOT},{COMMAND},changed)

    def test_compiled_graph_includes_and_reconciles_resource_links(self):
        for kind,role,name,raw,empty in self.cases():
            with self.subTest(kind=kind):
                row=self.record(kind);row.update(parent_id=s.ZERO)
                inventory={ROOT:row,COMMAND:dict(kind='CommonForm'),ROLE:dict(kind='Role')}
                facts=types.SimpleNamespace(features=(FEATURE,) if kind=='Configuration' else (),generated=(),children={},parent_id=s.ZERO)
                index=types.SimpleNamespace(inventory=inventory,facts=lambda _:facts,owner_for_generated=lambda _:None,
                    feature_owners={FEATURE:ROOT},resolve_required=lambda _: {},object_ids_required=lambda _:set())
                body=s.native_body_bytes([[s.atom(ROOT)]]);xml='<'+kind+'/>'
                self.assertEqual(compiled_dependencies.references(index,row,body,{ROOT:body,name:raw},xml),{COMMAND:0,ROLE:0})
                self.assertEqual(compiled_dependencies.references(index,row,body,{ROOT:body,name:empty},xml),{})
                result=compiled_dependencies.reconcile(dict(_compiled_types=index,_source_types=index),
                    dict(object_id=ROOT,object_xml=xml),body,{ROOT:body,name:empty},
                    previous={COMMAND:0,ROLE:0,GROUP:0},source_body=body,source_image={ROOT:body,name:raw})
                self.assertEqual(s.render(result),'{1,'+GROUP+',0}')

    def test_ibcmd_auto_mode_is_rejected_by_graph_before_packet_preparation(self):
        row=self.record('ExchangePlan');row['parent_id']=s.ZERO
        facts=types.SimpleNamespace(features=(),generated=(),children={},parent_id=s.ZERO)
        index=types.SimpleNamespace(inventory={ROOT:row},facts=lambda _:facts)
        body=s.native_body_bytes([[s.atom(ROOT)]])
        unsupported=('{2,1,'+COMMAND+',2,0}').encode()
        with self.assertRaisesRegex(ValueError,'native resource count/value'):
            compiled_dependencies.references(index,row,body,{ROOT:body,ROOT+'.1':unsupported},'<ExchangePlan/>')


if __name__=='__main__':unittest.main()
