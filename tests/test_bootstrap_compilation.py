"""Real stock compiler runs on the verified declaration closure, not the whole tree."""
import json,os,sys,unittest,uuid
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import test_partial_inline as inline_fixture,test_partial_dependencies as native_fixture
from crs_tools.changes import bootstrap_context
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.repository import metadata_context
from crs_tools.formats import native_metadata as native
from crs_tools.build import partial_preparation
from crs_tools.workspace import repository_baseline as baseline
from crs_tools.cache import repository_cache
from test_repository_cache import context,snapshot


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class BootstrapCompilationTests(unittest.TestCase):
    def setUp(self):
        self.fixture=inline_fixture.PartialInlineTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.case=self.fixture.case;self.fixture.add_attribute()

    def compile(self):
        output=self.case.work/('context-compiled-'+uuid.uuid4().hex)
        return baseline.run(dict(mode='compile_partial',cache_directory=str(self.case.cache.directory),baseline_id=self.case.basis['baseline_id'],
            executable=self.case.compiler,output_directory=str(output)))

    def request(self,compiled):
        return dict(cache_directory=str(self.case.cache.directory),compilation_directory=str(Path(compiled['review_file']).parent),
            review_sha256=compiled['review_sha256'],repository_id=self.case.data['repository_id'],repository='fixture',platform=self.case.data['platform'],
            repository_version=self.case.data['repository_version'],repository_version_after=self.case.data['repository_version'],
            context=self.case.data['context'],snapshots=self.case.data['snapshots'])

    def test_stock_bootstrap_uses_three_owners_and_does_not_export_source_cf(self):
        _,source=self.case.cache.load_state();execute=ibcmd_backend.Compiler.execute;scopes=[]
        def monitor(driver,*args):
            if args[:2]==('cf','export') and Path(args[2])==source:raise AssertionError('Do not export the complete source')
            if args[:2]==('cf','bootstrap'):
                files=sorted(path.relative_to(args[2]).as_posix() for path in Path(args[2]).rglob('*.xml'))
                from crs_tools.exports.root_asset_export import DECODER_MODULE

                if (Path(args[2])/DECODER_MODULE).is_file():
                    # The inverse root-asset exporter has a separate temporary declaration.
                    self.assertEqual(files,['Configuration.xml'])
                else:
                    scopes.append(files)
            return execute(driver,*args)
        with mock.patch.object(ibcmd_backend.Compiler,'execute',monitor):dto,compiled=self.case.prepare()
        proof=compiled['compilation_context'];self.assertEqual(len(proof['object_ids']),3)
        self.assertEqual(proof['source_object_count'],7)
        expected={self.case.coverage['objects'][self.case.ids[kind]]['definition']['path'] for kind in ('Catalog','Configuration','Language')}
        self.assertEqual(scopes,[sorted(expected)])
        self.assertNotIn(self.case.ids['CommonForm'],proof['object_ids'])
        before,_=cf_records.record_fingerprints(source);after,_=cf_records.record_fingerprints(compiled['compiled_cf'])
        self.assertTrue(all(before[key]==after[key] for key in before if key not in {self.fixture.oid,'versions'}))
        self.assertEqual(dto['review']['compilation_context'],proof)

    def test_unavailable_unrelated_constant_does_not_enter_the_bootstrap_context(self):
        case=native_fixture.NativePartialDependencyTests();case.setUp();self.addCleanup(case.doCleanups)
        self.case=case;self.fixture.case=case;self.fixture.path=case.materialize('Catalog');self.fixture.add_attribute()
        for oid,docs in metadata_context.context_objects(case.data['context']).items():
            if oid not in case.data['snapshots']:case.data['snapshots'][oid]=snapshot(oid,docs,case.image[oid],{})
        dto,compiled=case.prepare();self.assertNotIn(case.hidden,compiled['compilation_context']['object_ids'])
        self.assertEqual(dto['changed_ids'],[case.ids['Catalog']])

    def test_stale_language_context_is_rejected_before_publication(self):
        compiled=self.compile();request=self.request(compiled);objects=metadata_context.context_objects(request['context'])
        objects[self.case.ids['Language']][0][8]=native.atom(str(uuid.uuid4()));request['context']=context(objects)
        with self.assertRaisesRegex(ValueError,'Bootstrap context changed'):partial_preparation.prepare(request)

    def test_dropping_a_context_member_from_the_review_does_not_remove_the_freshness_gate(self):
        compiled=self.compile();path=Path(compiled['review_file']);review=json.loads(path.read_text(encoding='utf-8'))
        review['compilation_context']['object_ids'].remove(self.case.ids['Language'])
        path.write_text(json.dumps(review),encoding='utf-8');request=self.request(compiled);request['review_sha256']=repository_cache.digest(path.read_bytes())
        with self.assertRaisesRegex(ValueError,'differs from verified declarations'):partial_preparation.prepare(request)


if __name__=='__main__':unittest.main()
