"""Verify that replacement of a common module preserves its handlers."""
import os
import unittest
from uuid import UUID, uuid4
from xml.etree import ElementTree as E

from crs_tools.formats import cf_records
from crs_tools.metadata import metadata_structure
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_reader
from crs_tools.changes import partial_structure
from crs_tools.cache import repository_cache
import test_partial_structure_preparation as fixtures
from crs_tools.formats import xml_namespaces


MODULE = 'ProofHandlers'
SUBSCRIPTION = 'ProofBeforeWrite'
JOB = 'ProofScheduledJob'
METHOD = 'BeforeWrite'
JOB_METHOD = 'Run'
Q = '{' + xml_namespaces.MD + '}'


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Real compiler not selected')
class MethodHandlerPreparationTests(unittest.TestCase):
    def setUp(self):
        self.model = fixtures.PartialStoredPreparationTests()
        self.model.setUp()
        self.addCleanup(self.model.doCleanups)
        self.case = self.model.case

    def register_handlers(self):
        working = self.case.working
        configuration = working / 'Configuration.xml'
        original = configuration.read_text(encoding='utf-8-sig')
        tree, scopes = xml_namespaces.parse(original)
        registrations = tree[0].find(Q + 'ChildObjects')
        E.SubElement(registrations,Q+'CommonModule').text = MODULE
        E.SubElement(registrations,Q+'EventSubscription').text = SUBSCRIPTION
        E.SubElement(registrations,Q+'ScheduledJob').text = JOB
        order = [row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']]
        registrations[:] = sorted(registrations,key=lambda item:order.index(item.tag.removeprefix(Q)))
        configuration.write_text(xml_namespaces.render(tree,original,scopes),encoding='utf-8')

        module, subscription, job = (str(uuid4()) for _ in range(3))
        definition = working / 'CommonModules' / (MODULE+'.xml')
        source = definition.with_suffix('') / 'Ext/Module.bsl'
        source.parent.mkdir(parents=True,exist_ok=True)
        definition.write_text(f'<MetaDataObject xmlns="{xml_namespaces.MD}" version="2.21">'
            f'<CommonModule uuid="{module}"><Properties><Name>{MODULE}</Name><Synonym/><Comment/>'
            '<Global>false</Global><ClientManagedApplication>false</ClientManagedApplication>'
            '<Server>true</Server><ExternalConnection>false</ExternalConnection>'
            '<ClientOrdinaryApplication>false</ClientOrdinaryApplication><ServerCall>false</ServerCall>'
            '<Privileged>false</Privileged><ReturnValuesReuse>DontUse</ReturnValuesReuse>'
            '</Properties></CommonModule></MetaDataObject>',encoding='utf-8')
        source.write_text(f'Procedure {METHOD}(Source, Cancel) Export\nEndProcedure\n'
                          f'Procedure {JOB_METHOD}() Export\nEndProcedure\n',encoding='utf-8')
        declaration = working / 'EventSubscriptions' / (SUBSCRIPTION+'.xml')
        declaration.parent.mkdir(exist_ok=True)
        declaration.write_text(f'<MetaDataObject xmlns="{xml_namespaces.MD}" xmlns:v8="{xml_namespaces.CORE}"'
            ' xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config" version="2.21">'
            f'<EventSubscription uuid="{subscription}"><Properties><Name>{SUBSCRIPTION}</Name><Synonym/><Comment/>'
            f'<Source><v8:TypeSet>cfg:CatalogObject</v8:TypeSet></Source><Event>{METHOD}</Event>'
            f'<Handler>CommonModule.{MODULE}.{METHOD}</Handler></Properties></EventSubscription></MetaDataObject>',
            encoding='utf-8')
        job_declaration = working / 'ScheduledJobs' / (JOB+'.xml')
        schedule = job_declaration.with_suffix('') / 'Ext/Schedule.xml'
        schedule.parent.mkdir(parents=True,exist_ok=True)
        job_declaration.write_text(f'<MetaDataObject xmlns="{xml_namespaces.MD}" version="2.21">'
            f'<ScheduledJob uuid="{job}"><Properties><Name>{JOB}</Name><Synonym/><Comment/>'
            f'<MethodName>CommonModule.{MODULE}.{JOB_METHOD}</MethodName><Description/><Key/><Use>false</Use>'
            '<Predefined>false</Predefined><RestartCountOnFailure>0</RestartCountOnFailure>'
            '<RestartIntervalOnFailure>0</RestartIntervalOnFailure>'
            '</Properties></ScheduledJob></MetaDataObject>',encoding='utf-8')
        schedule.write_bytes(b'<JobSchedule xmlns="http://v8.1c.ru/8.3/xcf/extrnprops"'
            b' xmlns:ent="http://v8.1c.ru/8.1/data/enterprise" version="2.21">'
            b'<Schedule BeginDate="0001-01-01" EndDate="0001-01-01" BeginTime="08:00:00" EndTime="00:00:00"'
            b' CompletionTime="00:00:00" CompletionInterval="0" RepeatPeriodInDay="60" RepeatPause="0"'
            b' WeekDayInMonth="0" DayInMonth="0" WeeksPeriod="1" DaysRepeatPeriod="1">'
            b'<ent:WeekDays>1 2 3 4 5 6 7</ent:WeekDays><ent:Months>1 2 3 4 5 6 7 8 9 10 11 12</ent:Months>'
            b'</Schedule></JobSchedule>')
        return module, subscription, job, configuration, definition, source, schedule

    def test_partial_and_addressed_packets_retarget_both_unchanged_handlers(self):
        module, subscription, job, configuration, definition, source, schedule = self.register_handlers()
        original, compiled = self.model.prepare()
        self.assertEqual(set(original['new_ids']),{module,subscription,job})
        self.model.advance(original,compiled)
        schedule.unlink()
        root = self.case.ids['Configuration']
        schedule_key = job+'.0'
        schedule_bytes = self.case.image[schedule_key]
        schedule_version = self.case.coverage['entries'][schedule_key]['version']
        handlers = ((subscription,'EventSubscription',METHOD,5),(job,'ScheduledJob',JOB_METHOD,7))
        replacement = str(uuid4())
        definition.write_bytes(definition.read_bytes().replace(module.encode(),replacement.encode(),1))

        addressed = self.model.prepare_addressed(root,[configuration,definition,source],set())
        partial, compiled = self.model.prepare()
        self.assertFalse(schedule.exists())
        for route,packet in (('addressed',addressed),('partial',partial)):
            with self.subTest(path=route):
                self.assertEqual(packet['new_ids'],[replacement])
                self.assertEqual(packet['removed_ids'],[module])
                sent = fixtures.packet_objects(packet)
                self.assertEqual(set(sent),{root,replacement,subscription,job})
                for oid,_,_,_ in handlers:
                    docs, after, streams = sent[oid]
                    self.assertEqual(after,self.case.image[oid].replace(module.encode(),replacement.encode(),1))
                    self.assertFalse(streams)
                    relations = native.metadata_relations(docs[0][14])
                    self.assertIn(replacement,relations)
                    self.assertNotIn(module,relations)
                self.assertEqual([row for row in packet['externals'] if row['object_id']==job],[
                    dict(object_id=job,name=schedule_key,action=0,version=UUID(schedule_version).bytes_le.hex()+'00000000'),
                ])
        self.model.verify_packet(partial,compiled)
        records = cf_records.read_records(compiled['compiled_cf'],{schedule_key,'versions'})
        self.assertEqual(records[schedule_key],schedule_bytes)
        self.assertEqual(repository_cache.versions(records['versions'])[schedule_key],schedule_version)

        sent = fixtures.packet_objects(partial)
        for oid,kind,method,slot in handlers:
            before = self.case.image[oid]
            body = native.Parser(sent[oid][1].decode('utf-8-sig')).documents()
            self.assertEqual(native_object_reader.method_handler(body,kind),(replacement,method))
            body[0][1][slot] = native.atom('ChangedMethod',True)
            for invalid in (before,native.text_bytes(body)):
                with self.assertRaisesRegex(ValueError,'replacement handler'):
                    partial_structure.verify_stationary_content(
                        {oid:{module:replacement}},{oid:before},{oid:invalid},self.case.coverage['objects'])
            declaration = self.case.coverage['objects'][oid]['definition']['path']
            xml = (self.case.working / declaration).read_bytes()
            tag = 'Handler' if kind=='EventSubscription' else 'MethodName'
            wrong_method = xml.replace(
                f'{MODULE}.{method}</{tag}>'.encode(), f'{MODULE}.ChangedMethod</{tag}>'.encode())
            self.assertNotEqual(xml,wrong_method)
            refs,_ = partial_structure.stationary_xml_references(
                wrong_method,{module},set(),{module:(replacement,'CommonModule.'+MODULE)}, {},handler=(module,method))
            self.assertFalse(refs)

    def test_addressed_rename_of_the_handler_keeps_both_dependents(self):
        module, subscription, job, configuration, definition, _, _ = self.register_handlers()
        original, compiled = self.model.prepare()
        self.model.advance(original,compiled)
        name = 'RenamedProofHandlers'
        configuration.write_bytes(configuration.read_bytes().replace(f'>{MODULE}<'.encode(),f'>{name}<'.encode(),1))
        new_definition = definition.with_name(name+'.xml')
        new_definition.write_bytes(definition.read_bytes().replace(f'>{MODULE}<'.encode(),f'>{name}<'.encode(),1))
        root = self.case.ids['Configuration']
        packet = self.model.prepare_addressed(root,[configuration,new_definition],set())
        sent = fixtures.packet_objects(packet)
        self.assertEqual(set(sent),{module})
        self.assertFalse(packet['new_ids'] or packet['removed_ids'])
        self.assertFalse(sent[module][2])
        for oid,kind,method in ((subscription,'EventSubscription',METHOD),(job,'ScheduledJob',JOB_METHOD)):
            docs = native.Parser(self.case.image[oid].decode('utf-8-sig')).documents()
            self.assertEqual(native_object_reader.method_handler(docs,kind),(module,method))
