"""Root resource export over real addressed rows, with strict coverage."""
import copy,os,sys,unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src/Сериализация'))
import ibcmd_backend,native_streams,object_resources,repository_cache
import test_object_lifecycle as fixture


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class ScopedCFTests(unittest.TestCase):
    def setUp(self):
        self.life=fixture.ObjectLifecycleTests();self.life.setUp();self.addCleanup(self.life.doCleanups)
        self.life.root_source();self.view=self.life.root_view;self.oid=self.life.oid
        paths,_=object_resources.source_map(self.view,self.oid);self.key=paths['Ext/HomePageWorkArea.xml']

    def read(self):return object_resources.read_source(self.view,self.oid,{self.key})

    def test_root_without_modules_uses_only_real_records_and_exact_fragment_versions(self):
        routes=native_streams.routes('Configuration')
        self.assertFalse(any(routes.get('.'+name.partition('.')[2],{}).get('codec')=='Module' for name in self.view.rows[self.oid]['externals']))
        write=ibcmd_backend.write_cf;written=[]
        def verified(path,members):
            self.assertEqual(set(repository_cache.versions(members['versions']))-{''},set(members))
            written.append(set(members));return write(path,members)
        with mock.patch.object(ibcmd_backend,'write_cf',side_effect=verified),\
             mock.patch.object(ibcmd_backend,'read_cf',side_effect=AssertionError('Complete source CF was read')):
            self.read()
        self.assertEqual(len(written),1)
        self.assertEqual({name for name in written[0] if '.' in name},{self.key})
        self.assertTrue((self.view.frozen/'Ext/HomePageWorkArea.xml').is_file())

    def test_unsupported_selected_record_cannot_be_hidden_by_existing_output(self):
        execute=ibcmd_backend.Compiler.execute
        def altered(driver,*args):
            report=execute(driver,*args)
            if args[:2]==('cf','export'):
                report=copy.deepcopy(report)
                next(row for row in report['export']['storage']['entries'] if row['logical_key']==self.key)['disposition']='opaque'
            return report
        with mock.patch.object(ibcmd_backend.Compiler,'execute',altered):
            with self.assertRaisesRegex(ValueError,'support every selected record'):self.read()

    def test_missing_physical_file_is_rejected_before_source_is_stored(self):
        execute=ibcmd_backend.Compiler.execute
        def remove(driver,*args):
            report=execute(driver,*args)
            if args[:2]==('cf','export'):(Path(args[3])/'Ext/HomePageWorkArea.xml').unlink()
            return report
        with mock.patch.object(ibcmd_backend.Compiler,'execute',remove):
            with self.assertRaisesRegex(ValueError,'physical file inventory differs'):self.read()
        self.assertNotIn('Ext/HomePageWorkArea.xml',self.view.data['files'])


if __name__=='__main__':unittest.main()
