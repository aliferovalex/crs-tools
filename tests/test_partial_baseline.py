"""Incomplete XML cannot delete/replace the complete native configuration."""
import copy
from contextlib import nullcontext
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest
import uuid
from xml.etree import ElementTree as ET
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.exports import configuration_export as export
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from crs_tools.workspace import partial_workspace
from crs_tools.exports import partial_baseline as partial
from crs_tools.workspace import baseline_publication
from crs_tools.workspace import repository_baseline as baseline
from crs_tools.cache import repository_cache
from crs_tools.runtime import resource_limits


class PartialBaselineTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.work=Path(self.temp.name);self.cache=self.work/'cache';self.identity='a'*32
        fixture=Path(__file__).with_name('fixtures')/'ibcmd_document'
        request=json.loads((fixture/'request.json').read_text(encoding='utf-8'))['request']
        root,objects,_=repository_cache.inventory(request['context'])
        self.state=dict(schema=1,generation='b'*32,root_id=root,objects=objects,platform=request['platform'],
                        repository_id='77777777-7777-4777-8777-777777777777',
                        repository_version='55555555-5555-4555-8555-555555555555',cf_sha256=repository_cache.digest(b'complete CF'))
        self.cf=self.cache/'generations'/self.state['generation']/'base.cf'
        self.cf.parent.mkdir(parents=True);self.cf.write_bytes(b'complete CF')
        self.folder=self.cache/'baselines'/self.identity;self.xml=self.folder/'xml'
        shutil.copytree(fixture/'baseline',self.xml)
        _,files,records,_=export.inventory(self.xml)
        self.missing=next(oid for oid,row in records.items() if row['kind']=='Constant')
        (self.xml/records[self.missing]['path']).unlink()
        self.selected=next(oid for oid,row in records.items() if row['kind']=='Document')
        stream=self.selected+'.0';version=objects[self.selected]['local']
        objects[self.selected]['externals'][stream]=version
        module=records[self.selected]['path'][:-4]+'/Ext/ObjectModule.bsl'
        (self.xml/module).parent.mkdir(parents=True);(self.xml/module).write_bytes(b'// original\r\n')
        records[self.selected]['files'].append(module);files[module]=b'// original\r\n'
        dump=self.xml/'ConfigDumpInfo.xml';tree=ET.parse(dump)
        ET.SubElement(tree.getroot(),export.D+'Metadata',dict(id=stream,configVersion=uuid.UUID(version).bytes_le.hex()+'00000000'))
        tree.write(dump,encoding='utf-8',xml_declaration=True)
        image={oid:b'unchanged native body' for oid in objects}
        image[stream]=b'unchanged native module'
        image['root']=('{2,'+root+'}').encode();image['version']=b'{1,0}'
        image['versions']=repository_cache.service_versions(image,objects)
        cf_records.write_cf(self.cf,image)
        self.state['cf_sha256']=repository_cache.digest(self.cf.read_bytes())
        rows=[dict(logical_name=name,logical_key=name,part_count=1,disposition='opaque',outputs=[])
              for name in sorted(repository_cache.SERVICE)]
        for oid,row in objects.items():
            definition=records[oid]['path']
            rows.append(dict(logical_name=oid,logical_key=oid,part_count=1,
                             disposition='opaque' if oid==self.missing else 'supported',
                             outputs=[] if oid==self.missing else [definition]))
            companions=[n for n in records[oid]['files'] if n!=definition]
            for index,name in enumerate(row['externals']):
                rows.append(dict(logical_name=name,logical_key=name,part_count=1,disposition='supported',
                                 outputs=companions if index==0 else []))
        self.rows=rows
        self.report=dict(schema_version=1,command='export',ok=True,input=str(self.cf),output_dir=str(self.xml),errors=[],
                         export=dict(files_written=len(files)-1,storage=dict(schema_version=1,physical_entries=len(rows),
                                     logical_entries=len(rows),entries=rows)))
        self.recount()
        self.report_path=self.work/'report.json';self.save_report()
        self.request=dict(mode='adopt_partial',cache_directory=str(self.cache),generation=self.state['generation'],
                          snapshot_id=self.identity,report_file=str(self.report_path),working_directory=str(self.work/'working'))

    def recount(self):
        storage=self.report['export']['storage']
        for status in ('supported','opaque','failed'):storage[status]=sum(r['disposition']==status for r in self.rows)
        self.report['ok']=not storage['failed']
        self.report['errors']=[] if self.report['ok'] else [dict(code='entry_export_failed',message='One failed entry')]

    def save_report(self):self.report_path.write_text(json.dumps(self.report),encoding='utf-8')

    def initialize(self,**extra):
        self.save_report()
        with mock.patch.object(repository_cache.Cache,'load_state',return_value=(copy.deepcopy(self.state),self.cf)),\
             mock.patch.object(repository_cache.Cache,'load',side_effect=AssertionError('Complete native image must not be decoded')):
            return baseline.run(dict(self.request,**extra))

    def publish_current_cache(self):
        stored = self.cf.parent/'repository-state.json'
        partial.json_file(stored, self.state)
        partial.json_file(self.cache/'current.json',
                          dict(generation=self.state['generation'], state_sha256=repository_cache.digest(stored.read_bytes())))

    def reuse(self, working, *, allow_partial=True, **binding):
        expected = {key: self.state[key] for key in ('repository_version', 'repository_id', 'platform')}
        return baseline.reuse_current(repository_cache.Cache(self.cache), working,
                                      allow_partial=allow_partial, **(expected | binding))

    def test_streamed_json_preserves_original_receipt_bytes(self):
        receipt={'expected_entries':{'объект':'ab'*32},'source_objects':[{'value':'строка\n"тест"'}]}
        output=self.work/'receipt.json'
        expected=json.dumps(receipt,ensure_ascii=False,separators=(',',':'))+os.linesep
        with mock.patch.object(json,'dumps',side_effect=AssertionError('Built the entire JSON text')):
            partial.json_file(output,receipt)
        self.assertEqual(output.read_bytes(),expected.encode())

    def test_preparation_shares_only_verified_coverage_and_rechecks_inputs(self):
        from crs_tools.storage import workspace_index
        workspace_index.store(self.cf.parent/workspace_index.NATIVE,self.state)
        basis=self.initialize()
        folder=Path(basis['manifest_file']).parent
        with mock.patch.object(workspace_index,'decode',wraps=workspace_index.decode) as decode:
            with partial.preparation_coverage():
                data=partial.verify(folder,basis)
                self.assertIs(data,partial.lookup(folder,basis))
                self.assertIs(data,partial.verify(folder,basis,keyed=('entries',)))
                self.assertEqual(decode.call_count,1)
                xml=folder/'xml'/'Configuration.xml'
                original=xml.read_bytes()
                xml.write_bytes(original+b' ')
                with self.assertRaisesRegex(ValueError,'modified'):
                    partial.verify(folder,basis)
                xml.write_bytes(original)
                workspace_index.release_xml(self.cache,self.identity)
                with self.assertRaisesRegex(ValueError,'index changed'):
                    partial.verify(folder,basis)
            with self.assertRaisesRegex(ValueError,'Missing'):
                partial.verify(folder,basis)
            self.assertEqual(decode.call_count,2)

    def test_preparation_rejects_changed_coverage_pointer_and_marker(self):
        basis=self.initialize()
        folder=Path(basis['manifest_file']).parent
        with partial.preparation_coverage():
            partial.verify(folder,basis)
            (folder/'xml'/partial.MARKER).write_text('{}')
            with self.assertRaisesRegex(ValueError,'marker'):
                partial.lookup(folder,basis)
            (folder/'coverage.json').write_text('{}')
            with self.assertRaisesRegex(ValueError,'map'):
                partial.verify(folder,basis)

    def test_revision6_coverage_uses_projected_dump_versions_and_preserves_native_tokens(self):
        from crs_tools.exports.export_snapshot import expected_versions
        from crs_tools.formats import native_metadata

        row=self.state['objects'][self.selected]
        stream=self.selected+'.0'
        row['local']='ab'*20
        image=cf_records.read_cf(self.cf)
        row['externals'][stream]=hashlib.sha1(native_metadata.compress(image[stream])).hexdigest()
        image['versions']=repository_cache.service_versions(image,self.state['objects'])
        cf_records.write_cf(self.cf,image)
        self.state['cf_sha256']=repository_cache.digest(self.cf.read_bytes())
        dump=self.xml/'ConfigDumpInfo.xml';tree=ET.parse(dump)
        projected=expected_versions(self.state)
        for node in tree.iter(export.D+'Metadata'):
            if node.get('configVersion') is not None:node.set('configVersion',projected[node.get('id')])
        tree.write(dump,encoding='utf-8',xml_declaration=True)
        result=self.initialize()
        coverage=partial.verify(Path(result['manifest_file']).parent,result)
        self.assertEqual(coverage['objects'][self.selected]['local_version'],row['local'])
        self.assertEqual(coverage['entries'][stream]['version'],row['externals'][stream])

    def test_partial_workspace_reuse_preserves_edit_and_requires_matching_binding(self):
        result = self.initialize()
        self.publish_current_cache()
        working = Path(result['working_directory'])
        edited = working/'Configuration.xml'
        raw = edited.read_bytes() + b'\n'
        edited.write_bytes(raw)
        pointer = (self.cache/'baseline.json').read_bytes()

        with mock.patch.object(ibcmd_backend.Compiler, 'export_configuration',
                               side_effect=AssertionError('A current workspace must not export again')):
            reused = self.reuse(working)
        self.assertEqual(reused, dict(result, reused=True, working_directory_created=False))
        self.assertEqual(edited.read_bytes(), raw)
        self.assertEqual((self.cache/'baseline.json').read_bytes(), pointer)
        self.assertIsNone(self.reuse(working, allow_partial=False))
        self.assertIsNone(self.reuse(working, repository_version=str(uuid.uuid4())))
        self.assertIsNone(self.reuse(working, repository_id=str(uuid.uuid4())))
        self.assertIsNone(self.reuse(working.parent))
        (working/partial.MARKER).unlink()
        with self.assertRaisesRegex(ValueError, 'belongs to another partial baseline'):
            self.reuse(working)

    def test_complete_workspace_reuse_checks_frozen_source_and_working_identity(self):
        shutil.copytree(Path(__file__).with_name('fixtures')/'ibcmd_document'/'baseline', self.xml, dirs_exist_ok=True)
        working = self.work/'complete-workspace'
        shutil.copytree(self.xml, working)
        cache = repository_cache.Cache(self.cache)
        manifest = {key: self.state[key] for key in ('repository_version', 'repository_id', 'platform', 'root_id', 'cf_sha256')}
        result = baseline_publication.publish(cache, self.folder, dict(manifest, schema=1, baseline_id=self.identity,
            cache_generation=self.state['generation'], xml_fingerprint=export.fingerprint(export.index_files(self.xml)),
            working_directory=str(working), working_directory_created=True))
        self.publish_current_cache()
        target = working/'Configuration.xml'
        edit = target.read_bytes() + b'\n'
        target.write_bytes(edit)
        self.assertEqual(self.reuse(working, allow_partial=False), dict(result, reused=True, working_directory_created=False))
        self.assertEqual(target.read_bytes(), edit)
        target.write_bytes(edit.replace(self.state['root_id'].encode(), str(uuid.uuid4()).encode()))
        with self.assertRaisesRegex(ValueError, 'declaration differs from native identity'):
            self.reuse(working, allow_partial=False)
        (self.xml/'Configuration.xml').write_bytes(edit)
        with self.assertRaisesRegex(ValueError, 'Frozen baseline XML was modified'):
            self.reuse(working, allow_partial=False)

    def test_sparse_basis_keeps_missing_owner_and_complete_cf(self):
        cf=self.cf.read_bytes();result=self.initialize()
        self.assertEqual(result['kind'],'partial');self.assertFalse(result['automatic_deletion'])
        self.assertEqual(self.cf.read_bytes(),cf)
        data=json.loads(Path(result['coverage_file']).read_text(encoding='utf-8'))
        self.assertEqual(data['objects'][self.missing]['representation'],'unavailable')
        self.assertEqual(set(data['objects']),set(self.state['objects']))
        working=Path(result['working_directory'])
        self.assertEqual(set(p.name for p in working.iterdir()),{'Configuration.xml','ConfigDumpInfo.xml',partial.MARKER})
        self.assertEqual(baseline.read(self.cache),result)
        with self.assertRaisesRegex(ValueError,'Partial XML'):export.inventory(working)
        with self.assertRaisesRegex(ValueError,'Partial XML'):export.inventory(self.xml)

    def test_opaque_root_allows_sparse_basis_and_prevents_submitting_a_root_xml(self):
        root_id=self.state['root_id']
        root_file=self.xml/'Configuration.xml'
        raw=root_file.read_bytes()
        root_file.unlink()
        row=next(row for row in self.rows if row['logical_key']==root_id)
        self.report['export']['files_written']-=1
        row.update(outputs=[])
        with self.assertRaisesRegex(ValueError,'needs Configuration.xml'):
            self.initialize()
        row.update(disposition='opaque')
        self.recount()
        result=self.initialize()
        partial.json_file(self.cf.parent/'repository-state.json',self.state)
        data=partial.verify(self.folder,result,all_files=True)
        self.assertEqual(data['objects'][root_id]['representation'],'unavailable')
        self.assertIsNone(data['objects'][root_id]['definition'])
        working=Path(result['working_directory'])
        self.assertFalse((working/'Configuration.xml').exists())
        request=dict(cache_directory=str(self.cache),baseline_id=result['baseline_id'],object_ids=[self.selected])
        with mock.patch.object(repository_cache.Cache,'load_state',return_value=(self.state,self.cf)):
            self.assertTrue(partial_workspace.materialize(request)['copied_files'])
            plan=dict(mode='plan_partial',cache_directory=str(self.cache),baseline_id=result['baseline_id'])
            self.assertFalse(baseline.run(plan)['has_changes'])
            (working/'Configuration.xml').write_bytes(raw)
            with self.assertRaisesRegex(ValueError,'source declaration is unavailable'):
                baseline.run(plan)

    def test_plan_uses_only_matched_routes_without_the_root_declaration(self):
        root_id=self.state['root_id']
        root_row=next(row for row in self.rows if row['logical_key']==root_id)
        root_row.update(disposition='opaque',outputs=[])
        (self.xml/'Configuration.xml').unlink()
        export_report=self.report['export']
        export_report['files_written']-=1
        image=cf_records.read_cf(self.cf)
        dump=self.xml/'ConfigDumpInfo.xml'
        tree=ET.parse(dump)
        module='Ext/ManagedApplicationModule.bsl'
        interfaces=('Ext/MainSectionCommandInterface.xml','Ext/CommandInterface.xml')
        help_index='Ext/Help.xml'
        help_page='Ext/Help/ru.html'
        help_source=b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>'
        wrong_route='Ext/SessionModule.bsl'
        source=b'<CommandInterface><CommandsVisibility><Command name="Old"/></CommandsVisibility></CommandInterface>'
        (self.xml/'Ext').mkdir(exist_ok=True)
        (self.xml/'Ext/Help').mkdir()
        (self.xml/help_page).write_bytes(b'<html><body>Source</body></html>')
        export_report['files_written']+=1
        version=self.state['objects'][root_id]['local']
        for suffix,name in (('.3',help_index),('.6',module),('.9',interfaces[0]),('.a',interfaces[1]),('.b',wrong_route)):
            key=root_id+suffix
            self.state['objects'][root_id]['externals'][key]=version
            image[key]=b'{7,0,0,0,0,0,0}' if name in interfaces else b'unchanged native module'
            raw=source if name in interfaces else help_source if name==help_index else b'// source\n'
            (self.xml/name).write_bytes(raw)
            ET.SubElement(tree.getroot(),export.D+'Metadata',dict(id=key,configVersion=uuid.UUID(version).bytes_le.hex()+'00000000'))
            self.rows.append(dict(logical_name=key,logical_key=key,part_count=1,disposition='supported',outputs=[name]))
            export_report['files_written']+=1
        for field in ('logical_entries','physical_entries'):
            export_report['storage'][field]=len(self.rows)
        self.recount()
        tree.write(dump,encoding='utf-8',xml_declaration=True)
        image['versions']=repository_cache.service_versions(image,self.state['objects'])
        new_cf=self.cf.parent/'new.cf'
        cf_records.write_cf(new_cf,image)
        new_cf.replace(self.cf)
        self.state['cf_sha256']=resource_limits.file_digest(self.cf)
        partial.json_file(self.cf.parent/'repository-state.json',self.state)
        basis=self.initialize()
        request=dict(cache_directory=str(self.cache),baseline_id=basis['baseline_id'])
        working=Path(basis['working_directory'])
        with mock.patch.object(repository_cache.Cache,'load_state',return_value=(self.state,self.cf)):
            partial_workspace.materialize(dict(request,object_ids=[root_id]))
            (working/module).write_bytes(b'// revised\n')
            (working/help_page).write_bytes(b'<html><body>Updated</body></html>')
            (working/help_index).write_bytes(help_source.replace(b'</Page>',b'</Page><Page>en</Page>'))
            (working/'Ext/Help/en.html').write_bytes(b'<html><body>New translation</body></html>')
            for name in interfaces:
                (working/name).write_bytes(source.replace(b'Old',b'New'))
            plan=baseline.run(dict(request,mode='plan_partial'))
            self.assertEqual(plan['snapshot_ids'],[root_id])
            self.assertCountEqual(plan['routed_records'],[
                dict(name=root_id+'.3',owner_id=root_id,option='bootstrap-root-resource',path=help_index),
                dict(name=root_id+'.3',owner_id=root_id,option='bootstrap-root-resource',path='Ext/Help/en.html'),
                dict(name=root_id+'.3',owner_id=root_id,option='bootstrap-root-resource',path=help_page),
                dict(name=root_id+'.6',owner_id=root_id,option='--module',path=module),
                dict(name=root_id+'.9',owner_id=root_id,option='--command-interface',path=interfaces[0]),
                dict(name=root_id+'.a',owner_id=root_id,option='--command-interface',path=interfaces[1]),
            ])
            (working/wrong_route).write_bytes(b'// wrong native key\n')
            with self.assertRaisesRegex(ValueError,'requires the source configuration declaration'):
                baseline.run(dict(request,mode='plan_partial'))

    def test_materialize_copies_owner_and_companions_without_overwrite(self):
        result=self.initialize();req=dict(cache_directory=str(self.cache),baseline_id=result['baseline_id'],object_ids=[self.selected])
        copied=partial_workspace.materialize(req);self.assertTrue(copied['copied_files'])
        self.assertFalse(copied['captured']);self.assertFalse(copied['committed'])
        self.assertEqual(partial_workspace.materialize(req)['copied_files'],[])
        path=Path(result['working_directory'])/copied['copied_files'][0]
        frozen=(self.xml/copied['copied_files'][0]).read_bytes();path.write_bytes(b'local edit')
        with self.assertRaisesRegex(ValueError,'local changes'):partial_workspace.materialize(req)
        self.assertEqual((self.xml/copied['copied_files'][0]).read_bytes(),frozen)
        self.assertEqual(path.read_bytes(),b'local edit')
        # Unavailable owners remain explicitly unavailable; no guessed XML.
        copied=partial_workspace.materialize(dict(req,object_ids=[self.missing]))
        self.assertEqual(copied['objects'][self.missing]['representation'],'unavailable')

    def test_failed_asset_does_not_turn_its_owner_into_fully_exported(self):
        asset=next(r for r in self.rows if r['logical_key'] in self.state['objects'][self.selected]['externals'])
        asset['disposition']='failed';asset['outputs']=[];self.recount()
        result=self.initialize();data=json.loads(Path(result['coverage_file']).read_text(encoding='utf-8'))
        self.assertEqual(data['objects'][self.selected]['representation'],'partial')
        self.assertEqual(data['counts']['failed'],1)

    def test_missing_dump_info_uses_native_versions_without_fabricating_xml(self):
        (self.xml/'ConfigDumpInfo.xml').unlink();self.report['export']['files_written']-=1
        result=self.initialize();data=json.loads(Path(result['coverage_file']).read_text(encoding='utf-8'))
        self.assertEqual(data['entries'][self.selected]['version'],self.state['objects'][self.selected]['local'])
        self.assertFalse((Path(result['working_directory'])/'ConfigDumpInfo.xml').exists())
        self.assertEqual(baseline.read(self.cache),result)

    def test_native_versions_are_checked_independently_of_export_report(self):
        image=cf_records.read_cf(self.cf)
        image['versions']=image['versions'].replace(self.state['objects'][self.selected]['local'].encode(),b'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee')
        cf_records.write_cf(self.cf,image)
        with self.assertRaisesRegex(ValueError,'CF versions differ from repository context'):self.initialize()
        self.assertFalse((self.cache/'baseline.json').exists())

    def test_wrong_source_versions_report_or_generation_cannot_publish(self):
        for mutation in ('source','versions','entry','error','generation','count','missing-output'):
            with self.subTest(mutation=mutation):
                old_report=copy.deepcopy(self.report);old_xml=(self.xml/'ConfigDumpInfo.xml').read_bytes()
                extra={}
                if mutation=='source':self.report['input']=str(self.work/'other.cf')
                if mutation=='versions':(self.xml/'ConfigDumpInfo.xml').write_bytes(old_xml.replace(b'configVersion="',b'configVersion="f',1))
                if mutation=='entry':self.rows.pop()
                if mutation=='error':self.report['errors']=[dict(code='fatal',message='Broken compiler')]
                if mutation=='generation':extra['generation']='e'*32
                if mutation=='count':self.report['export']['storage']['opaque']+=1
                if mutation=='missing-output':self.rows[-1]['outputs']=['missing.xml']
                try:
                    expected='Reported partial output is missing: missing[.]xml' if mutation=='missing-output' else ''
                    with self.assertRaisesRegex(ValueError,expected):self.initialize(**extra)
                    self.assertFalse((self.cache/'baseline.json').exists())
                    self.assertFalse((self.work/'working').exists())
                finally:
                    self.report=old_report;self.rows=self.report['export']['storage']['entries']
                    (self.xml/'ConfigDumpInfo.xml').write_bytes(old_xml)

    def test_frozen_files_and_coverage_are_checked_before_materializing(self):
        result=self.initialize();path=self.xml/'Configuration.xml';raw=path.read_bytes();path.write_bytes(raw+b'\n')
        with self.assertRaisesRegex(ValueError,'modified'):baseline.read(self.cache)
        path.write_bytes(raw);coverage=Path(result['coverage_file']);coverage.write_bytes(coverage.read_bytes()+b'\n')
        with self.assertRaisesRegex(ValueError,'coverage map'):baseline.read(self.cache)

    def test_selected_files_are_verified_lazily_and_full_audit_is_available(self):
        result=self.initialize();data=json.loads(Path(result['coverage_file']).read_text(encoding='utf-8'))
        path=self.xml/data['objects'][self.selected]['definition']['path'];path.write_bytes(path.read_bytes()+b'\n')
        self.assertEqual(baseline.read(self.cache)['baseline_id'],result['baseline_id'])
        with self.assertRaisesRegex(ValueError,'Frozen source'):
            partial_workspace.materialize(dict(cache_directory=str(self.cache),baseline_id=result['baseline_id'],object_ids=[self.selected]))
        with self.assertRaisesRegex(ValueError,'modified'):baseline.read(self.cache,verify_all_files=True)

    def test_path_escape_in_report_or_existing_working_directory_is_rejected(self):
        for unsafe in ('../outside.xml','/absolute.xml','C:/escape.xml','dir\\file.xml','x/../bad.xml'):
            with self.subTest(unsafe=unsafe):
                self.rows[-1]['outputs']=[unsafe]
                with self.assertRaisesRegex(ValueError,'path'):self.initialize()
        self.rows[-1]['outputs']=[]
        (self.work/'working').mkdir();sentinel=self.work/'working'/'user.bsl';sentinel.write_bytes(b'user changes')
        with self.assertRaisesRegex(ValueError,'must be new'):self.initialize()
        self.assertEqual(sentinel.read_bytes(),b'user changes')

    def test_entry_failure_is_accepted_only_in_explicit_partial_mode(self):
        # Use the real initialize dispatch and compiler failure contract.
        self.rows[-1]['disposition']='failed';self.rows[-1]['outputs']=[];self.recount()
        exe=self.work/'compiler.exe';exe.touch()
        def execute(compiler,*args):
            shutil.copytree(self.xml,args[3]);report=copy.deepcopy(self.report);report['output_dir']=str(args[3])
            raise ibcmd_backend.CompilationRejected('entry failure',['entry_export_failed'],report)
        request=dict(self.request,mode='initialize',executable=str(exe),allow_partial=True)
        with mock.patch.object(repository_cache.Cache,'load_state',return_value=(self.state,self.cf)),\
             mock.patch.object(ibcmd_backend.Compiler,'execute',autospec=True,side_effect=execute):
            result=baseline.initialize(request)
        self.assertEqual(result['export_counts']['failed'],1)

    def test_disk_full_report_preserves_the_active_partial_baseline(self):
        previous=self.initialize()
        disk_error=112 if os.name=='nt' else errno.ENOSPC
        self.rows[-1].update(disposition='failed',outputs=[],message=f'failed to write XML (os error {disk_error})')
        self.recount()
        exe=self.work/'compiler.exe';exe.touch()
        request=dict(self.request,mode='initialize',executable=str(exe),allow_partial=True,
                     working_directory=str(self.work/'replacement'))

        def execute(compiler,*args):
            shutil.copytree(self.xml,args[3])
            report=copy.deepcopy(self.report);report['output_dir']=str(args[3])
            raise ibcmd_backend.CompilationRejected('entry failure',['entry_export_failed'],report)

        with mock.patch.object(repository_cache.Cache,'load_state',return_value=(self.state,self.cf)),\
             mock.patch.object(ibcmd_backend.Compiler,'execute',autospec=True,side_effect=execute),\
             mock.patch('crs_tools.exports.external_form_export.recover') as recover:
            with self.assertRaisesRegex(ValueError,'Insufficient disk space for XML export'):
                baseline.initialize(request)
            recover.assert_not_called()
        folder,=set((self.cache/'baselines').iterdir())-{self.folder}
        saved=json.loads((folder/'export-report.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['export']['storage']['failed'],1)
        self.assertFalse((folder/'manifest.json').exists())
        self.assertFalse(Path(request['working_directory']).exists())
        self.assertEqual(baseline.read(self.cache),previous)

        self.report['output_dir']=str(folder/'xml')
        with mock.patch.object(partial,'scan') as scan:
            with self.assertRaisesRegex(ValueError,'Insufficient disk space for XML export'):
                self.initialize(snapshot_id=folder.name,working_directory=request['working_directory'])
            scan.assert_not_called()
        self.assertEqual(baseline.read(self.cache),previous)

    def test_returned_report_survives_invalid_coverage(self):
        exe=self.work/'compiler.exe';exe.touch()
        request=dict(self.request,mode='initialize',executable=str(exe),allow_partial=True)

        def execute(compiler,*args):
            shutil.copytree(self.xml,args[3])
            report=copy.deepcopy(self.report)
            report['output_dir']=str(args[3])
            report['export']['files_written']+=1
            return report

        with mock.patch.object(repository_cache.Cache,'load_state',return_value=(self.state,self.cf)),\
             mock.patch.object(ibcmd_backend.Compiler,'execute',autospec=True,side_effect=execute):
            with self.assertRaisesRegex(ValueError,'file count differs'):
                baseline.initialize(request)
        folder,=set((self.cache/'baselines').iterdir())-{self.folder}
        saved=json.loads((folder/'export-report.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['export']['files_written'],self.report['export']['files_written']+1)
        self.assertFalse((folder/'manifest.json').exists())
        self.assertFalse((self.cache/'baseline.json').exists())

    def test_limits_apply_to_partial_files_and_fatal_failure_keeps_pointer_absent(self):
        with resource_limits.scope(dict(export_files=1)):
            with self.assertRaisesRegex(ValueError,'limits'):self.initialize()
        exe=self.work/'compiler.exe';exe.touch()
        request=dict(self.request,mode='initialize',executable=str(exe),allow_partial=True)
        with mock.patch.object(repository_cache.Cache,'load_state',return_value=(self.state,self.cf)),\
             mock.patch.object(ibcmd_backend.Compiler,'execute',side_effect=ibcmd_backend.CompilationRejected('fatal',['fatal'],self.report)):
            with self.assertRaisesRegex(ibcmd_backend.CompilationRejected,'fatal'):baseline.initialize(request)
        self.assertFalse((self.cache/'baseline.json').exists())

    def test_file_changed_during_hashing_is_rejected(self):
        digest=resource_limits.file_digest
        def changed(path,*args,**kwargs):
            result=digest(path,*args,**kwargs)
            if Path(path).name=='Configuration.xml':
                with Path(path).open('ab') as output:output.write(b'\n')
            return result
        with mock.patch.object(resource_limits,'file_digest',side_effect=changed):
            with self.assertRaisesRegex(ValueError,'changed while reading'):partial.scan(self.xml)

    def test_metadata_changed_between_scan_and_publication_cannot_publish(self):
        scan=partial.scan
        def changed(directory):
            files=scan(directory)
            with (Path(directory)/'Configuration.xml').open('ab') as output:output.write(b'\n')
            return files
        with mock.patch.object(partial,'scan',side_effect=changed):
            with self.assertRaisesRegex(ValueError,'changed after hashing'):self.initialize()
        self.assertFalse((self.cache/'baseline.json').exists())

    def test_windows_junction_attributes_are_rejected_before_descent(self):
        entry=types.SimpleNamespace(name='junction',path=str(self.xml/'junction'),
                                    stat=lambda **kw:types.SimpleNamespace(st_file_attributes=0x400),
                                    is_symlink=lambda:False)
        with mock.patch.object(partial.os,'scandir',return_value=nullcontext([entry])):
            with self.assertRaisesRegex(ValueError,'reparse point'):partial.scan(self.xml)

    def test_windows_missing_first_entry_requires_verified_empty_directory(self):
        expected = partial.scan(self.xml)
        directory = self.xml.resolve() / 'Empty'
        directory.mkdir()
        scandir = os.scandir
        error = FileNotFoundError(errno.ENOENT, 'FindFirstFile', str(directory))
        error.winerror = 2

        def find_first(path):
            if Path(path) == directory:
                raise error
            return scandir(path)

        with mock.patch.object(partial.os, 'scandir', side_effect=find_first):
            self.assertEqual(partial.scan(self.xml), expected)
            child = directory / 'existing.xml'
            child.touch()
            with self.assertRaises(FileNotFoundError):
                partial.scan(self.xml)
            child.unlink()
            with mock.patch.object(partial.os, 'listdir', side_effect=FileNotFoundError('disappeared')):
                with self.assertRaisesRegex(FileNotFoundError, 'disappeared'):
                    partial.scan(self.xml)


if __name__=='__main__':unittest.main()
