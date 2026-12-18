"""Select a few descriptors without constructing a complete version in OneScript."""
import sys,tempfile,unittest,uuid
from pathlib import Path
from xml.etree import ElementTree as ET
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from crs_tools.repository import file_exchange as exchange
from crs_tools.runtime import resource_limits as limits


class DescriptorFileTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.work=Path(self.temp.name)
        self.input=self.work/'reply.xml';self.output=self.work/'selected.xml';self.oid=str(uuid.uuid4());self.q='{'+exchange.NS+'}'

    def reply(self,ids,tail=''):
        root=ET.Element(self.q+'call_return');group=ET.SubElement(root,self.q+'objects')
        for oid in ids:
            row=ET.SubElement(group,self.q+'value');ET.SubElement(row,self.q+'first',value=oid)
            info=ET.SubElement(ET.SubElement(row,self.q+'second'),self.q+'info')
            for key,value in dict(id=oid,classID=str(uuid.uuid4()),name='Name & "quoted"',original='a'*40,local='b'*40,verNum='3').items():ET.SubElement(info,self.q+key,value=value)
        raw=ET.tostring(root,encoding='utf-8')
        if tail:raw=raw.replace(b'</ns0:call_return>',tail.encode()+b'</ns0:call_return>')
        self.input.write_bytes(raw)

    def test_only_requested_row_is_emitted_and_every_descriptor_attribute_is_preserved(self):
        self.reply([str(uuid.uuid4()) for _ in range(2000)]+[self.oid])
        result=exchange.select_objects(self.input,self.output,[self.oid]);self.assertEqual(result['objects'],1)
        row=ET.parse(self.output).find(self.q+'objects/'+self.q+'value')
        info=row.find(self.q+'second/'+self.q+'info');self.assertEqual(info.find(self.q+'name').get('value'),'Name & "quoted"')
        self.assertEqual(info.find(self.q+'original').get('value'),'a'*40)
        self.assertLess(self.output.stat().st_size,self.input.stat().st_size//100)

    def test_tail_exception_duplicate_and_truncation_never_publish(self):
        for fault in ('tail','duplicate','truncated'):
            self.reply([self.oid,self.oid] if fault=='duplicate' else [self.oid],'<ns0:exception>server error</ns0:exception>' if fault=='tail' else '')
            if fault=='truncated':self.input.write_bytes(self.input.read_bytes()[:-10])
            with self.subTest(fault=fault),self.assertRaises(ValueError):exchange.select_objects(self.input,self.output,[self.oid])
            self.assertFalse(self.output.exists())

    def test_existing_output_and_invalid_selector_are_rejected(self):
        self.reply([self.oid]);self.output.write_bytes(b'keep')
        with self.assertRaises(ValueError):exchange.select_objects(self.input,self.output,[self.oid])
        self.assertEqual(self.output.read_bytes(),b'keep');self.output.unlink()
        with self.assertRaises(ValueError):exchange.select_objects(self.input,self.output,[self.oid,self.oid])

    def test_native_super_descriptor_identity_is_used_instead_of_pair_key(self):
        self.reply([self.oid]);tree=ET.parse(self.input);row=tree.find(self.q+'objects/'+self.q+'value')
        row.find(self.q+'first').set('value','1')
        info=row.find(self.q+'second/'+self.q+'info');identifier=info.find(self.q+'id');info.remove(identifier)
        ET.SubElement(info,self.q+'_super').append(identifier);tree.write(self.input,encoding='utf-8')
        result=exchange.select_objects(self.input,self.output,[self.oid]);self.assertEqual(result['objects'],1)
        selected=ET.parse(self.output).find('.//'+self.q+'_super/'+self.q+'id');self.assertEqual(selected.get('value'),self.oid)

    def test_false_ok_is_not_hidden_by_selection(self):
        self.reply([self.oid],'<ns0:ok value="false"/>')
        with self.assertRaisesRegex(ValueError,'rejected'):exchange.select_objects(self.input,self.output,[self.oid])
        self.assertFalse(self.output.exists())

    def test_size_and_entity_limits_are_enforced_before_publication(self):
        self.reply([self.oid])
        with limits.scope(dict(record_bytes=10)),self.assertRaisesRegex(ValueError,'descriptor row'):exchange.select_objects(self.input,self.output,[self.oid])
        self.input.write_bytes(b'<!DOCTYPE call_return [<!ENTITY x "hidden">]><call_return xmlns="'+exchange.NS.encode()+b'"><objects/>&x;</call_return>')
        with self.assertRaises(ValueError):exchange.select_objects(self.input,self.output,[self.oid])
        self.assertFalse(self.output.exists())

    def test_unicode_attributes_count_as_utf8_bytes_in_row_budget(self):
        self.reply([self.oid]);tree=ET.parse(self.input)
        tree.find('.//'+self.q+'name').set('value','я'*2000);tree.write(self.input,encoding='utf-8')
        with limits.scope(dict(record_bytes=3500)),self.assertRaisesRegex(ValueError,'descriptor row'):
            exchange.select_objects(self.input,self.output,[self.oid])
        self.assertFalse(self.output.exists())


if __name__=='__main__':unittest.main()
