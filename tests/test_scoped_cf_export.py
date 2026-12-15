"""Root resource export over real addressed rows, with strict coverage."""
import copy,os,sys,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
from uuid import uuid4
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src/Сериализация'))
import cf_records, ibcmd_backend,native_streams,object_resources,repository_cache
import test_object_lifecycle as fixture
import scoped_cf_export


class RecoveryScopeTests(unittest.TestCase):
    def test_owner_and_stream_overlay_keep_the_matching_version_table(self):
        root, owner, other = (str(uuid4()) for _ in range(3))
        keep, drop = owner+'.0', other+'.2'
        image = {'root': b'root', 'version': b'v', root: b'configuration', owner: b'old',
                 other: b'provider', keep: b'old stream', drop: b'unrelated'}
        versions = {key: str(uuid4()) for key in image.keys() | {'versions', ''}}
        image['versions'] = repository_cache.version_bytes(versions)
        replacements = {owner: b'new', keep: b'new stream'}
        with TemporaryDirectory() as work:
            source = Path(work)/'original.cf'
            cf_records.write_cf(source, image)
            compiler = mock.Mock(work=work)
            compiler._stock_export.return_value = {'export': {'storage': {'entries': []}}}
            with scoped_cf_export.recovery_export(compiler, source, '8.3.27', image, versions,
                                                   replacements) as (projection, output, rows):
                compiler._stock_export.assert_called_once_with(projection, output, '8.3.27',
                                                               allow_partial=True, indexed=False)
                expected = image | replacements
                del expected[drop]
                expected['versions'] = repository_cache.version_bytes({k:v for k,v in versions.items() if k != drop})
                self.assertEqual(cf_records.read_cf(projection), expected)
                self.assertEqual(rows, [])
            self.assertFalse(projection.exists())
            self.assertEqual(cf_records.read_cf(source), image)
            self.assertNotIn('versions', replacements)

    def test_incomplete_stamps_cannot_be_used_for_an_addressed_projection(self):
        with self.assertRaisesRegex(ValueError, 'lacks source version stamps'):
            scoped_cf_export.scoped_members({'root': b'root'}, '8.3.27', versions={'versions': str(uuid4())})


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
        write=cf_records.write_cf;written=[]
        def verified(path,members):
            self.assertEqual(set(repository_cache.versions(members['versions']))-{''},set(members))
            written.append(set(members));return write(path,members)
        with mock.patch.object(cf_records,'write_cf',side_effect=verified),\
             mock.patch.object(cf_records,'read_cf',side_effect=AssertionError('Complete source CF was read')):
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
