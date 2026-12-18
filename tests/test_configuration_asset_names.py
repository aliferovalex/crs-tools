"""Compiler key adaptation preserves payloads and rejects ambiguous ownership."""
import sys,tempfile,unittest,uuid
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.formats import cf_records
from crs_tools import ibcmd
from crs_tools.metadata import native_configuration_reader as reader
from crs_tools.cache import repository_cache
from crs_tools.formats import native_metadata as native

ROOT='11111111-1111-4111-8111-111111111111';FEATURE='22222222-2222-4222-8222-222222222222'


class ConfigurationAssetNamesTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.work=Path(self.temp.name)
        self.source=self.work/'source';(self.source/'Ext').mkdir(parents=True);self.cf=self.work/'compiled.cf'
        text=('<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses" xmlns:r="http://v8.1c.ru/8.3/xcf/readable" version="2.21">'
            '<Configuration uuid="'+ROOT+'"><InternalInfo><r:ContainedObject><r:ClassId>'+reader.ROOT_FEATURE_CLASS+'</r:ClassId>'
            '<r:ObjectId>'+FEATURE+'</r:ObjectId></r:ContainedObject></InternalInfo></Configuration></MetaDataObject>')
        (self.source/'Configuration.xml').write_text(text,encoding='utf-8');(self.source/'Ext/HomePageWorkArea.xml').write_bytes(b'<HomePageWorkArea/>')
        self.payload=b'\xef\xbb\xbf{1,0,0,0,2}';self.image={'root':b'{2,'+ROOT.encode()+b'}','version':b'{216,0}',ROOT:b'{0}',ROOT+'.8':self.payload,ROOT+'.future':b'opaque'}
        self.write()

    def write(self):
        streams={name:str(uuid.uuid4()) for name in self.image if name.startswith(ROOT+'.') or name.startswith(FEATURE+'.')}
        self.image['versions']=repository_cache.service_versions(self.image,{ROOT:dict(local=str(uuid.uuid4()),externals=streams)})
        cf_records.write_cf(self.cf,self.image)

    def normalize(self):return ibcmd.normalize_configuration_assets(self.source,self.cf,'8.5.1.1529')

    def test_move_only_known_asset_keys_and_service_versions_without_reading_a_whole_image(self):
        before,_=cf_records.record_fingerprints(self.cf);versions=repository_cache.versions(self.image['versions'])
        with mock.patch.object(reader,'contained_objects',return_value={reader.ROOT_FEATURE_CLASS:FEATURE}),\
                mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('No complete image read')):
            self.assertEqual(self.normalize(),{ROOT+'.8':FEATURE+'.8'})
        image=cf_records.read_cf(self.cf);after,_=cf_records.record_fingerprints(self.cf)
        self.assertNotIn(ROOT+'.8',image);self.assertEqual(image[FEATURE+'.8'],self.payload)
        for name in ('root','version',ROOT,ROOT+'.future'):self.assertEqual(before[name],after[name])
        updated=repository_cache.versions(image['versions']);self.assertNotIn(ROOT+'.8',updated)
        self.assertEqual(updated[FEATURE+'.8'],versions.pop(ROOT+'.8'))
        updated.pop(FEATURE+'.8');self.assertEqual(updated,versions)

    def test_already_canonical_output_is_not_repacked(self):
        self.image[FEATURE+'.8']=self.image.pop(ROOT+'.8');self.write();before=self.cf.read_bytes()
        with mock.patch.object(cf_records,'replace_records',side_effect=AssertionError('No unnecessary rewrite')):
            self.assertEqual(self.normalize(),{})
        self.assertEqual(self.cf.read_bytes(),before)

    def test_duplicate_owners_or_inconsistent_native_feature_cannot_rewrite_output(self):
        before=self.cf.read_bytes()
        with mock.patch.object(reader,'contained_objects',return_value={reader.ROOT_FEATURE_CLASS:ROOT}):
            with self.assertRaisesRegex(ValueError,'differs from native body'):self.normalize()
        self.assertEqual(self.cf.read_bytes(),before)
        self.image[FEATURE+'.8']=self.payload;self.write();before=self.cf.read_bytes()
        with self.assertRaisesRegex(ValueError,'ambiguous configuration asset owners'):self.normalize()
        self.assertEqual(self.cf.read_bytes(),before)


if __name__=='__main__':unittest.main()
