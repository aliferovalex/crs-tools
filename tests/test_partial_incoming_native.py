"""Real ibcmd overlay/refresh with saved native readback; no repository calls."""
import base64,copy,json,os,re,sys,tempfile,unittest,uuid
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import commit_artifacts
from crs_tools.repository import external_data
from crs_tools.formats import cf_records
from crs_tools.ibcmd import Driver
from crs_tools.formats import native_metadata as native
from crs_tools.changes import packet_builder
from crs_tools.workspace import partial_workspace
from crs_tools.exports import partial_baseline as partial
from crs_tools.build import partial_preparation
from crs_tools.workspace import partial_receipts
from crs_tools.workspace import repository_baseline as baseline
from crs_tools.cache import repository_cache
from crs_tools.changes import serialization_context as contexts


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class NativeIncomingTests(unittest.TestCase):
    def test_native_unselected_root_and_form_refresh_preserves_later_catalog_edit(self):
        self.run_native_case()

    def test_native_conflict_resolution_through_common_cli_keeps_merge_local(self):
        self.run_native_case(resolve_conflict=True)

    def run_native_case(self,resolve_conflict=False):
        data=json.loads((Path(__file__).parent/'fixtures/partial_packet_native.json').read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as temporary:
            work=Path(temporary);cache=repository_cache.Cache(work/'cache');compiler=os.environ['CRS_IBCMD_TEST_EXE']
            source=work/'source.cf';target=work/'target.cf'
            source.write_bytes(base64.b64decode(data['source_cf']));target.write_bytes(base64.b64decode(data['target_cf']))
            root,objects,_=repository_cache.inventory(data['context'])
            source_image=cf_records.read_cf(source)
            state=dict(repository_id=data['repository_id'],root_id=root,repository_version=data['repository_version'],platform=data['platform'],objects=objects)
            generation=cache.publish(source_image,state)['generation']
            basis=baseline.run(dict(mode='initialize',allow_partial=True,cache_directory=str(cache.directory),generation=generation,
                                    working_directory=str(work/'working'),executable=compiler))
            coverage=partial.verify(Path(basis['manifest_file']).parent,basis);working=Path(basis['working_directory'])
            owners={kind:next(oid for oid,row in coverage['objects'].items() if row['definition'] and row['definition']['kind']==kind)
                    for kind in ('Catalog','Configuration','CommonForm')}
            partial_workspace.materialize(dict(cache_directory=str(cache.directory),baseline_id=basis['baseline_id'],object_ids=list(owners.values())))
            with Driver(dict(compiler=dict(backend='ibcmd',executable=compiler,base_cf=str(target)))) as driver:
                driver.execute('cf','export',target,work/'target-xml','--platform',state['platform'])
            catalog=coverage['objects'][owners['Catalog']]['definition']['path']
            (working/catalog).write_bytes((work/'target-xml'/catalog).read_bytes())
            compiled=baseline.run(dict(mode='compile_partial',cache_directory=str(cache.directory),baseline_id=basis['baseline_id'],
                executable=compiler,output_directory=str(work/'compiled')))
            self.assertEqual(compiled['object_ids'],[owners['Catalog']])
            image=dict(source_image);received=copy.deepcopy(state);received['objects']=copy.deepcopy(objects)
            received['repository_version']=str(uuid.uuid4());confirmed={}
            for oid,encoded in data['native_readback'].items():
                raw=native.decode_storage(encoded);metadata,pos=native.read_record(raw,12);body,_=native.read_record(raw,pos)
                row=native.Parser(metadata.decode('utf-8-sig')).documents()[0];confirmed[oid]=native.val(row[8])
                image[oid]=native.inflate(body)
                received['objects'][oid].update(local=native.val(row[8]),externals=contexts.external_versions(row[11]))
                snapshot=external_data.extract_many(raw,{oid})[oid]
                for stream in snapshot['externals']:image[stream['name']]=native.inflate(base64.b64decode(stream['data']))
            image['versions']=repository_cache.service_versions(image,received['objects'])
            original_version=packet_builder.content_version
            with mock.patch.object(packet_builder,'content_version',side_effect=lambda raw,identifier=None:original_version(raw,identifier or uuid.UUID(confirmed[owners['Catalog']]))):
                dto=partial_preparation.prepare(dict(cache_directory=str(cache.directory),compilation_directory=str(work/'compiled'),
                    review_sha256=compiled['review_sha256'],platform=state['platform'],repository='native-fixture',repository_id=state['repository_id'],
                    repository_version=state['repository_version'],repository_version_after=state['repository_version'],context=data['context'],snapshots=data['snapshots']))
            commit_artifacts.verify_contents(native.decode_storage(data['native_readback'][owners['Catalog']]),owners['Catalog'],dto['verification'][0])
            payload=base64.b64decode(dto['data'])
            update=partial_receipts.register(dict(cache_directory=str(cache.directory),compilation_directory=str(work/'compiled'),
                review_sha256=compiled['review_sha256'],executable=compiler,python=sys.executable),dto,payload)
            with cache.locked():generation=cache.publish(image,received)['generation']
            raw=(working/catalog).read_bytes();changed=raw.replace(b'CRS partial native Catalog',b'late catalog edit')
            self.assertTrue(changed!=raw);(working/catalog).write_bytes(changed)
            request=dict(update,mode='advance',generation=generation,packet=dto['data'])
            if resolve_conflict:
                from crs_tools.changes import partial_refresh
                local=working/'Configuration.xml'
                local.write_bytes(re.sub(b'<Comment(?:\\s*/>|>.*?</Comment>)',b'<Comment>local root edit</Comment>',local.read_bytes(),count=1,flags=re.S))
                with self.assertRaises(partial_refresh.WorkspaceConflict):baseline.run(request)
                prepared=work/'prepared';prepared.mkdir();(prepared/'packet.bin').write_bytes(payload)
                fields=('repository_version','repository','platform','version_code','version_code_resolved','changed_ids','new_ids','removed_ids','descriptions','requested','externals','verification')
                config=dict(url='tcp://127.0.0.1:1/native-fixture',platform=state['platform'],repository='native-fixture',cache_directory=str(cache.directory))
                commit_artifacts.save(dict(directory=str(prepared),binding=dict(url=config['url'],repository='native-fixture',platform=state['platform'],repository_id=state['repository_id']),
                    packet={key:dto[key] for key in fields},sources=dto['source_descriptions'],baseline_update=update))
                sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
                from crs_tools.agent import cli
                params=dict(prepared_directory=str(prepared))
                with mock.patch.object(cli,'python_repository_backend',side_effect=AssertionError('Recovery must not contact the repository')), \
                        mock.patch.object(Driver,'execute',side_effect=AssertionError('Recovery must not run the compiler')):
                    report=cli.backend(dict(action='workspace.conflicts',params=params),config)
                    row=report['files'][0];merged=Path(row['incoming_file']).read_bytes()
                    merged=re.sub(b'<Comment(?:\\s*/>|>.*?</Comment>)',b'<Comment>merged root edit</Comment>',merged,count=1,flags=re.S)
                    merge_file=work/'merged.xml';merge_file.write_bytes(merged)
                    resolution=dict(path=row['path'],choice='file',expected_local_sha256=row['current_local_sha256'],source_file=str(merge_file),source_sha256=repository_cache.digest(merged))
                    result=cli.backend(dict(action='workspace.resolve',params=dict(params,conflict_sha256=report['conflict_sha256'],resolutions=[resolution])),config)
                self.assertTrue(result['updated']);self.assertEqual(local.read_bytes(),merged)
                frozen=baseline.read(cache.directory,verify_all_files=True)
                self.assertNotIn(b'merged root edit',(Path(frozen['baseline_directory'])/'Configuration.xml').read_bytes())
                followup=baseline.run(dict(mode='plan_partial',cache_directory=str(cache.directory),baseline_id=result['baseline_id']))
                self.assertEqual(set(followup['object_ids']),{owners['Catalog'],owners['Configuration']})
                return
            with mock.patch.object(repository_cache.Cache,'load',side_effect=AssertionError('Full image decoded')):
                result=baseline.run(request);again=baseline.run(request)
            self.assertEqual(result['baseline_id'],again['baseline_id']);self.assertTrue(result['updated'])
            self.assertEqual((working/catalog).read_bytes(),changed)
            self.assertIn(b'1.2.42',(working/'Configuration.xml').read_bytes())
            frozen=partial.verify(Path(result['manifest_file']).parent,result,all_files=True)
            self.assertIn('Configuration.xml',frozen['refresh']['incoming_files'])
            self.assertTrue(any(name.endswith('/Ext/Form.xml') for name in frozen['refresh']['incoming_files']))
            plan=baseline.run(dict(mode='plan_partial',cache_directory=str(cache.directory),baseline_id=result['baseline_id']))
            self.assertEqual(plan['object_ids'],[owners['Catalog']])


if __name__=='__main__':unittest.main()
