"""Whole-response validation for the opt-in addressed XML reader."""
import base64
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.repository import file_exchange as exchange

TARGET='bfafe7af-773f-43fb-9200-bf73396fd15c'
NS=exchange.NS
def reply(body):return '<call_return xmlns="'+NS+'">'+body+'</call_return>'
def row(oid=TARGET,version='343'):
    return '<value><first value="'+oid+'"/><second><verNum value="'+version+'"/><revised value="true"/><revisorID value="00000000-0000-0000-0000-000000000000"/><reviseDate value="2026-09-30T14:00:15"/></second></value>'

class StatisticsXmlTests(unittest.TestCase):
    def read(self,text,target=TARGET):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'reply.xml';path.write_text(text,encoding='utf-8')
            return exchange.inspect_xml(path,target)

    def test_selects_last_entry_in_full_map_and_preserves_lock_fields(self):
        result=self.read(reply('<statMap>'+row('11111111-1111-4111-8111-111111111111')*53866+row()+'</statMap>'))
        self.assertTrue(result['found']);self.assertEqual(result['state']['version'],343)
        self.assertTrue(result['state']['captured']);self.assertEqual(result['state']['capture_date'],'2026-09-30T14:00:15')

    def test_text_numbers_across_chunks_and_malformed_versions(self):
        from unittest.mock import patch
        template = reply('<statMap>'+row()+'</statMap>')
        def read_field(field):
            return self.read(template.replace('<verNum value="343"/>', field))
        with patch.object(exchange, 'CHUNK', 1):
            self.assertEqual(read_field('<verNum>343</verNum>')['state']['version'], 343)
        for field in ('<verNum value="1">2</verNum>', '<verNum>1</verNum><verNum>2</verNum>',
                      '<verNum><value>1</value></verNum>', '<verNum>1.5</verNum>', '<verNum/>',
                      '<verNum>'+'9'*65+'</verNum>'):
            with self.subTest(field=field), self.assertRaises(ValueError):
                read_field(field)

    def test_rejects_duplicate_target_in_same_or_separate_entries(self):
        for body in [row()+row(),row().replace('<first value="'+TARGET+'"/>',('<first value="'+TARGET+'"/>')*2)]:
            with self.subTest(body=body),self.assertRaisesRegex(ValueError,'Duplicate'):
                self.read(reply('<statMap>'+body+'</statMap>'))

    def test_rejects_tail_exception_foreign_namespace_and_malformed_xml(self):
        good=reply('<statMap>'+row()+'</statMap>')
        for text in [good.replace('</call_return>','<exc>ZXJyb3I=</exc></call_return>'),good+'<broken',good.replace('<statMap>','<statMap xmlns="urn:other">'),good[:-5],'<call_exception xmlns="'+NS+'">ZXJyb3I=</call_exception>', '<!DOCTYPE x [<!ENTITY e "x">]>'+good]:
            with self.subTest(text=text),self.assertRaises(ValueError):self.read(text)

    def test_missing_target_and_missing_version_stay_distinct(self):
        self.assertFalse(self.read(reply('<statMap/>'))['found'])
        result=self.read(reply('<statMap>'+row().replace('<verNum value="343"/>','')+'</statMap>'))
        self.assertTrue(result['found']);self.assertIsNone(result['state']['version'])

    def test_validation_only_accepts_utf8_and_checks_the_tail(self):
        self.assertFalse(self.read(reply('<name value="РусскоеИмя"/>'),None)['found'])
        with self.assertRaisesRegex(ValueError,'error'):
            self.read(reply('<name value="РусскоеИмя"/><exception>ZXJyb3I=</exception>'),None)

    def test_empty_exception_before_statistics_does_not_change_selection(self):
        self.assertEqual(self.read(reply('<exc/><statMap>'+row()+'</statMap>'))['state']['version'],343)

    def test_namespace_uri_prefix_is_not_the_protocol_namespace(self):
        with self.assertRaises(ValueError):
            self.read(reply('<statMap xmlns="'+NS+'|foreign">'+row()+'</statMap>'))

    def many(self,text,ids=None):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'reply.xml';path.write_text(text,encoding='utf-8')
            return exchange.run(dict(mode='xml-statistics-many',xml_file=str(path),object_ids=ids))

    def test_many_selects_only_requested_rows_and_preserves_capture_token(self):
        other='11111111-1111-4111-8111-111111111111'
        text=reply('<statMap>'+row(other)+row()+'</statMap>')
        states=self.many(text,[TARGET.upper()])['states']
        self.assertEqual([s['id'] for s in states],[TARGET])
        self.assertEqual(states[0]['date_token'],'@2026-09-30T14:00:15')
        self.assertTrue(states[0]['captured'])
        self.assertEqual(len(self.many(text)['states']),2)
        self.assertEqual(self.many(text,[])['states'],[])
        self.assertEqual(self.many(text,['22222222-2222-4222-8222-222222222222'])['states'],[])

    def test_many_rejects_invalid_selected_rows_and_ambiguous_maps(self):
        for body in [row()+row(),row().replace('<first value="'+TARGET+'"/>','<first value="'+TARGET+'"/><first value="11111111-1111-4111-8111-111111111111"/>'),
                     row(version='1.5'),row(version='NaN'),row(version=str(2**63)),row().replace('<verNum value="343"/>','')]:
            with self.subTest(body=body),self.assertRaises(ValueError):self.many(reply('<statMap>'+body+'</statMap>'),[TARGET])
        for body in ['', '<statMap/><statMap/>']:
            with self.subTest(body=body),self.assertRaises(ValueError):self.many(reply(body))
        with self.assertRaises(ValueError):self.many(reply('<statMap/>'),[TARGET,TARGET.upper()])

    def test_many_checks_whole_reply_after_selected_entry(self):
        good=reply('<statMap>'+row()+'</statMap>')
        for text in [good+'<broken',good.replace('</call_return>','<exception>ZXJyb3I=</exception></call_return>'),
                     good.replace('</call_return>','<other xmlns="urn:foreign"/></call_return>'),
                     '<!DOCTYPE x [<!ENTITY e "x">]>'+good]:
            with self.subTest(text=text),self.assertRaises(ValueError):self.many(text,[TARGET])

    @unittest.skipUnless(shutil.which('oscript'),'OneScript not installed')
    def test_file_response_consumption_cleans_success_and_error_without_text_copy(self):
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(dir=root/'tests') as folder:
            folder=Path(folder)
            for name,text,code,expected in [('good',reply('<statMap>'+row()+'</statMap>'),200,'ok'),
                                            ('tail',reply('<statMap>'+row()+'</statMap><exception>ZXJyb3I=</exception>'),200,'error'),
                                            ('http',reply('<statMap/>'),503,'error')]:
                with self.subTest(name=name):
                    path=folder/(name+'.xml');path.write_text(text,encoding='utf-8')
                    result=subprocess.run([shutil.which('oscript'),str(root/'tests/check-statistics-file.os'),str(path),str(code),expected],
                                          env=dict(os.environ,CRS_IO_PYTHON=sys.executable),capture_output=True,timeout=45)
                    self.assertEqual(result.returncode,0,(result.stdout+result.stderr).decode('utf-8',errors='replace'))
                    self.assertFalse(path.exists())

if __name__=='__main__':unittest.main()
