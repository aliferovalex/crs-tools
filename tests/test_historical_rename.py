"""Restore historical names and files with stock ibcmd and fixture snapshots."""
import base64
import copy
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest import mock
import uuid

import test_object_lifecycle as fixtures
from test_partial_structure_preparation import packet_objects
from test_repository_cache import context, snapshot

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from crs_tools.agent import preparation as agent_preparation
from crs_tools.agent import history_entries
from crs_tools.formats import native_metadata as native
from crs_tools.changes import packet_builder
from crs_tools.build.repository_history import History


class FixtureRepository:
    def __init__(self,life,saved,*,unchanged=()):
        self.work=life.case.work/('historical-rename-'+uuid.uuid4().hex)
        self.work.mkdir()
        self.ident=str(uuid.uuid4())
        self.version_ids={1:str(uuid.uuid4()),2:str(uuid.uuid4())}
        self.session=SimpleNamespace(alias='fixture',platform=life.request['platform'],version=lambda:self.version_ids[2])
        self.states={}
        for number,(source,image) in enumerate((saved,(life.case.objects,life.model.image)),1):
            objects=copy.deepcopy(source)
            descriptions={}
            for oid,docs in objects.items():
                row=docs[0]
                version=1 if oid in unchanged else number
                row[5]=row[6]=native.atom(version)
                digests=[packet_builder.descriptor_version(row,slot,None) for slot in (7,8)]
                desc=packet_builder.description(row,*digests)
                descriptions[oid]=dict(desc,version=version,own_version=version,deleted=False)
            self.states[number]=(objects,dict(image),descriptions)
        for oid in unchanged:
            assert self.states[1][2][oid]==self.states[2][2][oid]
            assert self.states[1][1][oid]==self.states[2][1][oid]

    def repository_id(self):
        return self.ident

    def descriptions(self,ids,*,allow_missing=False):
        rows=self.states[2][2]
        return {oid:rows[oid] for oid in ids if not allow_missing or oid in rows}

    def sources(self,query):
        head=self.version_ids[2]
        assert query['expected_repository_version']==head
        objects,image,_=self.states[2]
        result=dict(repository_id=self.ident,repository='fixture',platform=self.session.platform,
                    repository_version=head,repository_version_after=head,snapshots={})
        if query.get('include_context',True):result['context']=context(objects)
        for oid in query['snapshot_ids']:
            streams={row['name']:image[row['name']] for row in query['streams'] if row['owner_id']==oid}
            result['snapshots'][oid]=snapshot(oid,objects[oid],image[oid],streams)
        return result


class FixtureHistory(History):
    def __init__(self,repository):
        super().__init__(repository.session,repository.work)
        self.fixture=repository

    def versions(self,number=None,*,include_file=False):
        return [dict(number=key,id=version) for key,version in self.fixture.version_ids.items()
                if number is None or key==number]

    def objects(self,number,*,cache=True):
        rows=self.fixture.states[number][2]
        if number==1:
            return rows.values()
        deleted=self.fixture.states[1][2].keys()-rows.keys()
        return [*rows.values(),*(dict(id=oid,deleted=True,version=number) for oid in sorted(deleted))]

    def snapshot(self,row,version=None,*,with_streams,selected=None):
        oid=row['id']
        objects,image,_=self.fixture.states[row['version']]
        docs=objects[oid]
        streams={native.val(name):image[native.val(name)] for name in docs[0][11][1::2]
                 if with_streams and (selected is None or native.val(name) in selected)}
        return {'snapshot':snapshot(oid,docs,image[oid],streams)}


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class HistoricalRenameTests(unittest.TestCase):
    def setUp(self):
        self.life=fixtures.ObjectLifecycleTests()
        self.life.setUp()
        self.addCleanup(self.life.doCleanups)

    def save_current(self):
        return copy.deepcopy(self.life.case.objects),dict(self.life.model.image)

    def prepare(self,saved,selection,*,restore_names=True,restore_children=False,unchanged=()):
        repository=FixtureRepository(self.life,saved,unchanged=unchanged)
        config=dict(ibcmd=self.life.request['executable'],platform=repository.session.platform,
                    url='tcp://127.0.0.1:1/fixture',repository='fixture')
        output=repository.work/('out-'+uuid.uuid4().hex)
        output.mkdir()
        objects=dict(object_id=selection) if isinstance(selection,str) else dict(object_ids=selection)
        with (
            mock.patch('crs_tools.build.repository_history.History',return_value=FixtureHistory(repository)),
            mock.patch('crs_tools.formats.cf_records.read_cf',side_effect=AssertionError('No complete source CF')),
        ):
            result=agent_preparation.restore_object(repository,
                dict(objects,version=1,restore_names=restore_names,restore_children=restore_children,
                     output_directory=str(output)),config)
        if result['packet_file'] is None:
            return result,{}
        binary=Path(result['packet_file']).read_bytes()
        return result,packet_objects({'data':base64.b64encode(binary).decode()})

    def test_restore_subtree_recreates_and_removes_forms_and_restores_surviving_content(self):
        from crs_tools.changes import commit_artifacts
        from crs_tools.formats import xml_namespaces
        from crs_tools.exports.export_coverage import _form_module

        life=self.life
        owner=life.model.oid
        recreated,old=life.add_form('HistoricalForm')
        retained,surviving=life.add_form('SurvivingForm')
        module=surviving.with_suffix('')/'Ext/Form/Module.bsl'
        module.parent.mkdir()
        original='Procedure Example()\n    Message("historical version");\nEndProcedure\n'
        module.write_bytes(original.encode())
        life.promote_locally(life.prepare())
        historical=self.save_current()

        unchanged,records=self.prepare(historical,owner,restore_names=False,restore_children=True)
        self.assertFalse(unchanged['has_changes'])
        self.assertEqual(records,{})

        declaration=life.working/life.model.name
        text=declaration.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(text)
        children=tree[0].find(life.model.inline.q+'ChildObjects')
        children[:]=[row for row in children if row.text!='HistoricalForm']
        declaration.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        for path in (old,*old.with_suffix('').rglob('*')):
            if path.is_file():path.unlink()
        later,later_path=life.add_form('LaterForm')
        module.write_bytes(original.replace('historical version','current version').encode())
        life.promote_locally(life.prepare())
        with self.assertRaisesRegex(history_entries.HistoricalRestoreError,'stored child collections differ'):
            self.prepare(historical,owner,restore_names=False)

        result,records=self.prepare(historical,owner,restore_names=False,restore_children=True)
        scope=result['restored_from']['subtree']
        self.assertEqual(scope['recreated_ids'],[recreated])
        self.assertEqual(scope['removed_objects'][later]['path'],later_path.relative_to(life.working).as_posix())
        self.assertEqual(list(scope['removed_objects']),[later])
        self.assertEqual(list(scope['child_collections'][owner]['before'].values()),[[retained,later]])
        self.assertEqual(list(scope['child_collections'][owner]['after'].values()),[[recreated,retained]])
        self.assertEqual(set(records),{owner,recreated,retained})
        self.assertEqual(_form_module(records[retained][2][retained+'.0']).splitlines(),original.splitlines())
        proof=commit_artifacts.artifact(Path(result['packet_file']).parent)['packet']
        self.assertEqual(proof['removed_ids'],[later])
        self.assertEqual(proof['new_ids'],[recreated])
        owner_proof=next(row for row in proof['verification'] if row['id']==owner)
        self.assertEqual(list(owner_proof.get('native_children',owner_proof['children']).values()),
                         [[recreated,retained]])
        self.assertFalse(result['captured'] or result['committed'])

        def rename_form(path, before, after):
            for previous in (path,*path.with_suffix('').rglob('*')):
                if not previous.is_file():continue
                relative=previous.relative_to(life.working).as_posix()
                destination=life.working/relative.replace(before,after)
                destination.parent.mkdir(parents=True,exist_ok=True)
                data=previous.read_bytes()
                if previous.suffix=='.xml':data=data.replace(before.encode(),after.encode())
                destination.write_bytes(data)
                previous.unlink()
            declaration.write_bytes(declaration.read_bytes().replace(
                ('>'+before+'<').encode(),('>'+after+'<').encode()))
            life.promote_locally(life.prepare())

        rename_form(later_path,'LaterForm','HistoricalForm')
        result,records=self.prepare(historical,owner,restore_names=False,restore_children=True)
        proof=commit_artifacts.artifact(Path(result['packet_file']).parent)['packet']
        self.assertEqual(proof['removed_ids'],[later])
        self.assertEqual(proof['new_ids'],[recreated])
        self.assertEqual(set(records),{owner,recreated,retained})

        rename_form(surviving,'SurvivingForm','CurrentSurvivingForm')
        with self.assertRaisesRegex(history_entries.HistoricalRestoreError,'Use restore_names'):
            self.prepare(historical,owner,restore_names=False,restore_children=True)
        result,records=self.prepare(historical,owner,restore_names=True,restore_children=True)
        proof=commit_artifacts.artifact(Path(result['packet_file']).parent)['packet']
        self.assertEqual(proof['removed_ids'],[later])
        self.assertEqual(proof['new_ids'],[recreated])
        self.assertEqual(native.val(records[retained][0][0][9]),'SurvivingForm')

        read=FixtureHistory.objects
        def without_tombstone(history, number, *, cache=True):
            return [row for row in read(history,number,cache=cache)
                    if row['id']!=recreated or not row['deleted']]
        with mock.patch.object(FixtureHistory,'objects',without_tombstone):
            with self.assertRaisesRegex(history_entries.HistoricalRestoreError,'not currently deleted'):
                self.prepare(historical,owner,restore_children=True)

    def test_restore_configuration_root_and_top_level_members(self):
        from crs_tools.changes import commit_artifacts
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.formats import xml_namespaces
        from crs_tools.exports.export_coverage import _module

        life=self.life
        recreated,old_path=life.add_catalog()
        root=life.oid
        old_declaration=old_path.read_text(encoding='utf-8-sig')
        session=life.working/'Ext/SessionModule.bsl'
        session.parent.mkdir(exist_ok=True)
        old_module='Procedure RootExample()\n    Message("historical root");\nEndProcedure\n'
        session.write_bytes(old_module.encode())
        life.promote_locally(life.prepare())
        historical=self.save_current()

        root_path=life.root_source()
        session.write_bytes(old_module.replace('historical root','current root').encode())
        text=root_path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(text)
        q=life.model.inline.q
        props=tree[0].find(q+'Properties')
        props.find(q+'Version').text='9.8.7'
        props.find(q+'Comment').text='Later configuration'
        children=tree[0].find(q+'ChildObjects')
        next(node for node in children.findall(q+'Catalog') if node.text=='AddressedCatalog').text='LaterCatalog'
        root_path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')

        catalog,_=xml_namespaces.parse(old_declaration)
        identities={node.get('uuid') for node in catalog[0].iter() if node.get('uuid')}
        xr='{http://v8.1c.ru/8.3/xcf/readable}'
        for node in catalog[0].iter(xr+'GeneratedType'):
            identities.update(child.text for child in node)
        replacements={identity:str(uuid.uuid4()) for identity in identities}
        later=replacements[recreated]
        source=old_declaration.replace('AddressedCatalog','LaterCatalog')
        for identity,replacement in replacements.items():
            source=source.replace(identity,replacement)
        later_path=life.working/'Catalogs/LaterCatalog.xml'
        later_path.parent.mkdir(parents=True,exist_ok=True)
        later_path.write_text(source,encoding='utf-8')
        life.promote_locally(life.prepare())

        stable=life.model.oid
        files_at=agent_preparation.HistoricalPreparation.files_at
        def verify_export(boundary,row,*args,**kwargs):
            self.assertNotEqual(row['id'],stable)
            return files_at(boundary,row,*args,**kwargs)
        with mock.patch.object(agent_preparation.HistoricalPreparation,'files_at',verify_export):
            restored,records=self.prepare(historical,root,restore_names=False,restore_children=True,unchanged={stable})
        proof=commit_artifacts.artifact(Path(restored['packet_file']).parent)['packet']
        self.assertEqual(proof['removed_ids'],[later])
        self.assertEqual(proof['new_ids'],[recreated])
        self.assertIn(root,records)
        self.assertIn('Configuration.xml',restored['plan']['changed_files'])
        self.assertIn('Ext/SessionModule.bsl',restored['plan']['changed_files'])
        session_key,=(key for key,raw in records[root][2].items() if _module(raw) is not None)
        self.assertEqual(_module(records[root][2][session_key]).splitlines(),old_module.splitlines())
        self.assertEqual(list(restored['restored_from']['subtree']['removed_objects']),[later])
        self.assertIn(stable,restored['restored_from']['subtree']['unchanged_branch_ids'])
        self.assertNotIn(stable,records)
        platform=life.request['platform']
        def version(raw):
            body=native.Parser(raw.decode('utf-8-sig')).documents()
            return native_configuration_reader.configuration_version(body,root,platform)
        self.assertEqual(version(records[root][1]),version(historical[1][root]))
        self.assertNotEqual(proof['version_code'],'9.8.7')
        self.assertFalse(restored['captured'] or restored['committed'])

        text=root_path.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(text)
        tree[0].find(q+'Properties/'+q+'Name').text='RenamedConfiguration'
        root_path.write_text(xml_namespaces.render(tree,text,scopes),encoding='utf-8')
        life.promote_locally(life.prepare())
        with self.assertRaisesRegex(history_entries.HistoricalRestoreError,'Use restore_names'):
            self.prepare(historical,root,restore_names=False,restore_children=True)
        restored,records=self.prepare(historical,[root,life.model.oid],restore_names=True,restore_children=True)
        renamed=restored['restored_from']['name_changes']
        self.assertEqual([row['object_id'] for row in renamed],[root])
        self.assertEqual(native.val(records[root][0][0][9]),native.val(historical[0][root][0][9]))
        self.assertEqual(restored['restored_from']['selected_ids'],sorted([root,life.model.oid]))

    def test_return_top_level_name_carries_the_unselected_form(self):
        life=self.life
        form,current_name=life.rename_owner_with_form()
        owner=life.model.oid
        saved=self.save_current()
        life.promote_locally(life.prepare())
        with self.assertRaisesRegex(history_entries.HistoricalRestoreError, 'has changed'):
            self.prepare(saved,owner,restore_names=False)
        result,sent=self.prepare(saved,owner)
        old_name=native.val(saved[0][owner][0][9])
        self.assertEqual(set(sent),{owner,form})
        self.assertEqual(native.val(sent[owner][0][0][9]),old_name)
        self.assertIn(old_name,native.val(sent[form][0][0][15]))
        self.assertEqual(sent[form][1:],(life.model.image[form],{}))
        self.assertEqual(result['restored_from']['name_changes'][0]['before'],current_name)
        self.assertEqual(result['plan']['retained_descendants'],[form])
        self.assertFalse(result['captured'] or result['committed'])

    def test_form_restore_can_select_the_renamed_ancestor_in_same_package(self):
        life=self.life
        form,_=life.rename_owner_with_form()
        owner=life.model.oid
        saved=self.save_current()
        life.promote_locally(life.prepare())
        with self.assertRaisesRegex(history_entries.HistoricalRestoreError,'Select the renamed ancestor'):
            self.prepare(saved,form)
        result,sent=self.prepare(saved,[owner,form])
        old_name=native.val(saved[0][owner][0][9])
        self.assertEqual(set(sent),{owner,form})
        self.assertIn(old_name,native.val(sent[form][0][0][15]))
        self.assertEqual({row['object_id'] for row in result['restored_from']['objects']},{owner,form})
        self.assertFalse(result['captured'] or result['committed'])

    def test_restore_inventory_removes_and_recreates_an_owned_form_module(self):
        from crs_tools.exports.export_coverage import _form_module

        life=self.life
        form,path=life.add_form()
        module=path.with_suffix('')/'Ext/Form/Module.bsl'
        module_name=module.relative_to(life.working).as_posix()
        life.promote_locally(life.prepare())
        without_module=self.save_current()
        text='Procedure HistoricalExample()\n    Message("historical version");\nEndProcedure\n'
        module.parent.mkdir()
        module.write_bytes(text.encode('utf-8'))
        life.promote_locally(life.prepare())
        with_module=self.save_current()

        removed,packet=self.prepare(without_module,form,restore_names=False)
        self.assertEqual(set(packet),{form})
        self.assertEqual(_form_module(packet[form][2][form+'.0']),'')
        self.assertEqual(removed['restored_from']['file_inventory'],dict(added=[],removed=[module_name]))
        self.assertEqual(removed['plan']['deleted_files'],[module_name])

        module.unlink()
        life.promote_locally(life.prepare())
        added,packet=self.prepare(with_module,[form,life.model.oid],restore_names=True)
        self.assertEqual(set(packet),{form})
        self.assertEqual(_form_module(packet[form][2][form+'.0']).splitlines(),text.splitlines())
        entries={obj['object_id']:obj for obj in added['restored_from']['objects']}
        self.assertEqual(entries[form]['file_inventory'],dict(added=[module_name],removed=[]))
        self.assertEqual(added['plan']['changed_files'],[module_name])
        self.assertEqual(added['files'],[dict(path=module_name,action='create')])

    def test_restore_inventory_removes_a_help_attachment_with_its_bundle(self):
        from crs_tools.exports import export_coverage

        life=self.life
        oid=life.model.oid
        folder=(life.working/life.model.name).with_suffix('')/'Ext'
        folder.mkdir(parents=True,exist_ok=True)
        manager=folder/'ManagerModule.bsl'
        manager.write_bytes(b'Procedure RetainedManager()\nEndProcedure\n')
        life.promote_locally(life.prepare())
        without_help=self.save_current()
        page=folder/'Help/ru.html'
        page.parent.mkdir(parents=True)
        (folder/'Help.xml').write_bytes(
            b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
        page.write_bytes(b'<!DOCTYPE html PUBLIC "-//W3C//DTD HTML 4.0 Transitional//EN"><html><body>Historic help</body></html>')
        life.promote_locally(life.prepare())
        without_attachment=self.save_current()
        attachment=folder/'Help/_files/attachment.bin'
        attachment.parent.mkdir()
        attachment.write_bytes(bytes((0,255))+b'attachment')
        life.promote_locally(life.prepare())

        restored,packet=self.prepare(without_attachment,oid,restore_names=False)
        path=attachment.relative_to(life.working).as_posix()
        self.assertEqual(restored['restored_from']['file_inventory'],dict(added=[],removed=[path]))
        self.assertEqual(restored['plan']['deleted_files'],[path])
        self.assertEqual(set(packet),{oid})
        self.assertEqual(set(packet[oid][2]),{oid+'.1'})
        source_files={name:(Path(restored['packet_file']).parent/'submitted'/name).read_bytes()
                      for name in restored['restored_from']['files'] if '/Ext/Help' in name}
        export_coverage.require_complete_export(
            {oid+'.1':packet[oid][2][oid+'.1']},{oid:dict(kind='Catalog',path=life.model.name)},
            source_files,exact_streams={oid+'.1'})

        restored,packet=self.prepare(without_help,oid,restore_names=False)
        paths=sorted(item.relative_to(life.working).as_posix() for item in (folder/'Help.xml',page,attachment))
        proof=restored['restored_from']['resource_removals'][oid+'.1']
        self.assertEqual(proof['owner_id'],oid)
        self.assertEqual(proof['files'],paths)
        self.assertEqual(restored['plan']['historical_resource_removals'],{oid+'.1':proof})
        self.assertEqual(restored['plan']['deleted_files'],paths)
        self.assertEqual(set(packet),{oid})
        self.assertEqual(packet[oid][1],life.model.image[oid])
        docs,_,streams=packet[oid]
        current=life.case.objects[oid][0][11]
        previous={native.val(name):native.val(value) for name,value in zip(current[1::2],current[2::2])}
        final=docs[0][11]
        retained={native.val(name):str(uuid.UUID(bytes_le=base64.b64decode(native.val(value))[:16]))
                  for name,value in zip(final[1::2],final[2::2])}
        self.assertIn(oid+'.3',previous)
        self.assertEqual(proof['version'],previous.pop(oid+'.1'))
        self.assertEqual(retained,previous)
        self.assertEqual(streams,{})

        absent_resources=history_entries.absent_resources
        def stale(*args):
            removals=absent_resources(*args)
            removals[oid+'.1']['version']=str(uuid.uuid4())
            return removals

        with mock.patch('crs_tools.agent.history_entries.absent_resources',side_effect=stale):
            with self.assertRaisesRegex(history_entries.HistoricalRestoreError,'pinned source and target'):
                self.prepare(without_help,oid,restore_names=False)

    def test_restore_changed_predefined_data_after_proving_the_historical_inverse(self):
        from crs_tools.changes import object_resources

        life=self.life
        oid=life.model.oid
        key=oid+'.1c'
        folder=(life.working/life.model.name).with_suffix('')/'Ext'
        folder.mkdir(parents=True,exist_ok=True)
        predefined=folder/'Predefined.xml'
        content=(
            '<PredefinedData xmlns="http://v8.1c.ru/8.3/xcf/predef" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
            f' xsi:type="CatalogPredefinedItems" version="2.21"><Item id="{uuid.uuid4()}"><Name>HistoricalValue</Name>'
            '<Code>000000901</Code><Description>Historic description</Description><IsFolder>false</IsFolder></Item></PredefinedData>')
        predefined.write_text(content,encoding='utf-8')
        life.promote_locally(life.prepare())
        historical=self.save_current()

        predefined.write_text(content.replace('HistoricalValue','CurrentValue')
                              .replace('Historic description','Current description'),encoding='utf-8')
        help_xml=folder/'Help.xml'
        help_xml.write_bytes(
            b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
        page=folder/'Help/ru.html'
        page.parent.mkdir()
        page.write_bytes(b'<html><body>Added after the selected version</body></html>')
        life.promote_locally(life.prepare())

        restored,packet=self.prepare(historical,oid,restore_names=False)
        self.assertNotIn('retained_streams',restored['restored_from'])
        self.assertIn(predefined.relative_to(life.working).as_posix(),restored['plan']['changed_files'])
        self.assertEqual(restored['plan']['deleted_files'],
                         sorted(path.relative_to(life.working).as_posix() for path in (help_xml,page)))
        self.assertEqual(set(packet),{oid})
        docs,body,payloads=packet[oid]
        self.assertEqual(body,life.model.image[oid])
        self.assertEqual(set(payloads),{key})
        self.assertNotIn(oid+'.1',{native.val(value) for value in docs[0][11][1::2]})
        self.assertTrue(object_resources.source_values_equal(
            dict(codec='Predefined'),historical[1][key],payloads[key]))

        verify=object_resources.verify_snapshot_source
        lost=[]
        def lose_description(executable,platform,snapshots,owner,work,files,names,**options):
            path=predefined.relative_to(life.working).as_posix()
            if b'Historic description' in files[path]:
                files[path]=files[path].replace(b'Historic description',b'Lost value')
                lost.append(path)
            return verify(executable,platform,snapshots,owner,work,files,names,**options)

        with mock.patch('crs_tools.changes.object_resources.verify_snapshot_source',side_effect=lose_description):
            with self.assertRaisesRegex(history_entries.HistoricalRestoreError,'different native version'):
                self.prepare(historical,oid,restore_names=False)
        self.assertEqual(lost,[predefined.relative_to(life.working).as_posix()])

    def test_restore_predefined_default_pins_historical_item_identity(self):
        from crs_tools.changes import metadata_references
        from crs_tools.metadata import native_predefined_reader
        import test_object_graph_lifecycle as graph_tests
        from crs_tools.formats import xml_namespaces

        fixture=graph_tests.ObjectGraphLifecycleTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.life=life=fixture.life
        fixture.predefined_cycle()
        consumer,owner=(fixture.created[name] for name in ('CycleA','CycleB'))
        key=owner+'.1c'
        life.promote_locally(life.prepare())
        historical=self.save_current()
        unchanged,packet=self.prepare(historical,consumer,restore_names=False)
        self.assertFalse(unchanged['has_changes'] or packet)

        new_id=str(uuid.uuid4())
        resource=fixture.paths['CycleB'].with_suffix('')/'Ext/Predefined.xml'
        resource.write_bytes(resource.read_bytes().replace(fixture.predefined_id.encode(),new_id.encode()))
        declaration=fixture.paths['CycleA']
        text=declaration.read_text(encoding='utf-8-sig')
        tree,scope=xml_namespaces.parse(text)
        q=life.model.inline.q
        tree[0].find(q+'Properties/'+q+'Comment').text='Later default'
        declaration.write_text(xml_namespaces.render(tree,text,scope),encoding='utf-8')
        life.promote_locally(life.prepare())
        self.assertEqual(native_predefined_reader.read(life.model.image[key],'Catalog')[fixture.predefined_name],new_id)

        with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('No packet with changed historical identity')):
            with self.assertRaisesRegex(history_entries.HistoricalRestoreError,'Historical predefined reference'):
                self.prepare(historical,consumer,restore_names=False)
        result,packet=self.prepare(historical,[consumer,owner],restore_names=False)
        self.assertEqual(set(packet),{consumer,owner})
        _,body,_=packet[consumer]
        values={value for _,value in metadata_references.native_value_pairs(native.Parser(body.decode('utf-8-sig')).documents())}
        self.assertIn(fixture.predefined_id,values)
        self.assertNotIn(new_id,values)
        self.assertEqual(native_predefined_reader.read(packet[owner][2][key],'Catalog')[fixture.predefined_name],fixture.predefined_id)
        reference='Catalog.CycleB.'+fixture.predefined_name
        proof=result['restored_from']['predefined_references'][reference]
        self.assertEqual((proof['owner_id'],proof['item_id']),(owner,fixture.predefined_id))
        self.assertFalse(result['captured'] or result['committed'])

    def test_restore_managed_form_pins_predefined_choice_identity(self):
        from crs_tools.metadata import native_predefined_reader
        from crs_tools.changes import predefined_rebinding
        from crs_tools.formats import xml_namespaces
        from test_predefined_resources import PredefinedResourceTests

        fixture=PredefinedResourceTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.life=life=fixture.life
        fixture.form_source(parameter_array=True)
        declaration=fixture.graph.paths['CycleA']
        text=declaration.read_text(encoding='utf-8-sig')
        tree,scope=xml_namespaces.parse(text)
        q=life.model.inline.q
        children=tree[0].find(q+'ChildObjects')
        peer,=(node for node in children.findall(q+'Attribute') if node.findtext(q+'Properties/'+q+'Name')=='Peer')
        children.remove(peer)
        declaration.write_text(xml_namespaces.render(tree,text,scope),encoding='utf-8')
        life.promote_locally(life.prepare())
        historical=self.save_current()

        owner,_,old,new=fixture.base.replace_current_value()
        life.promote_locally(life.prepare())
        form=fixture.form_id
        key=form+'.0'
        with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('No packet with changed historical identity')):
            with self.assertRaisesRegex(history_entries.HistoricalRestoreError,'Historical predefined reference'):
                self.prepare(historical,form,restore_names=False)
        result,packet=self.prepare(historical,[form,owner],restore_names=False)
        self.assertEqual(set(packet),{form,owner})
        reference='Catalog.CycleB.'+fixture.graph.predefined_name
        proof=result['restored_from']['predefined_references'][reference]
        test_values={'old':dict(type_id=proof['type_id'],before=old),
                     'new':dict(type_id=proof['type_id'],before=new)}
        self.assertEqual(predefined_rebinding.form_references(life.model.image[key],test_values),['new'])
        self.assertEqual(predefined_rebinding.form_references(packet[form][2][key],test_values),['old'])
        self.assertIn(('"'+old+'"').encode(),packet[form][2][key])
        self.assertEqual(native_predefined_reader.read(packet[owner][2][owner+'.1c'],'Catalog')[fixture.graph.predefined_name],old)
        self.assertFalse(result['captured'] or result['committed'])

    def test_restore_business_process_route_pins_predefined_address_identity(self):
        from crs_tools.metadata import native_predefined_reader
        from crs_tools.metadata import native_resource_references
        from test_business_process_flowchart import BusinessProcessFlowchartTests
        from test_predefined_rebinding import PredefinedRebindingTests

        fixture=BusinessProcessFlowchartTests()
        predefined=PredefinedRebindingTests()
        predefined.setUp()
        self.addCleanup(predefined.doCleanups)
        self.life=fixture.life=life=predefined.life
        predefined.graph.predefined_cycle()
        predefined.graph.default_value('Catalog.CycleB.EmptyRef')
        fixture.create_files(predefined)
        life.promote_locally(life.prepare())
        historical=self.save_current()

        owner,_,old,new=predefined.replace_current_value()
        fixture.change_grid(fixture.path)
        life.promote_locally(life.prepare())
        oid=fixture.process_id
        key=oid+'.7'
        links,current=native_resource_references.flowchart_links(life.model.image[key])
        self.assertIn(fixture.address_id,links)
        self.assertEqual({value for _,value in current},{new})

        with mock.patch.object(packet_builder,'assemble',side_effect=AssertionError('No packet with changed historical identity')):
            with self.assertRaisesRegex(history_entries.HistoricalRestoreError,'Historical predefined reference'):
                self.prepare(historical,oid,restore_names=False)
        result,packet=self.prepare(historical,[oid,owner],restore_names=False)
        self.assertEqual(set(packet),{oid,owner})
        self.assertEqual(packet[oid][1],life.model.image[oid])
        self.assertEqual(set(packet[oid][2]),{key})
        restored_links,values=native_resource_references.flowchart_links(packet[oid][2][key])
        self.assertEqual(restored_links,links)
        proof=result['restored_from']['predefined_references'][fixture.ref]
        self.assertEqual(values,{(proof['type_id'],old)})
        self.assertEqual(native_predefined_reader.read(packet[owner][2][owner+'.1c'],'Catalog')[predefined.graph.predefined_name],old)
        self.assertFalse(result['captured'] or result['committed'])

    def test_restore_role_rights_uses_the_historical_reference_declaration(self):
        from crs_tools.changes import object_resources
        from test_object_resources import ObjectResourceTests

        life=self.life
        fixture=ObjectResourceTests()
        fixture.life=life
        oid,catalog,rights=fixture.role_source()
        historical=self.save_current()
        raw=rights.read_text(encoding='utf-8-sig')
        rights.write_text(raw.replace('Catalog.'+Path(life.model.name).stem,'CommonForm.CRSAPI_StartPage')
                          .replace('<name>Read</name>','<name>View</name>'),encoding='utf-8')
        life.promote_locally(life.prepare())

        from crs_tools.ibcmd import Driver
        execute=Driver.execute
        contexts={}
        def observe(compiler,*args):
            if args[:2]==('cf','bootstrap') and 'inverse-proof' in str(args[2]):
                source=Path(args[2])
                side=next(part for part in source.parts if part in ('historical-inverse','current-inverse'))
                contexts[side]={path.relative_to(source).as_posix() for path in source.rglob('*.xml')}
            return execute(compiler,*args)

        with mock.patch.object(Driver,'execute',observe):
            restored,packet=self.prepare(historical,oid,restore_names=False)
        self.assertIn(life.model.name,contexts['historical-inverse'])
        self.assertIn('CommonForms/CRSAPI_StartPage.xml',contexts['current-inverse'])
        self.assertNotIn('retained_streams',restored['restored_from'])
        self.assertEqual(restored['plan']['changed_files'],[rights.relative_to(life.working).as_posix()])
        self.assertEqual(set(packet),{oid})
        self.assertEqual(set(packet[oid][2]),{oid+'.0'})
        self.assertTrue(object_resources.source_values_equal(
            dict(codec='Rights'),historical[1][oid+'.0'],packet[oid][2][oid+'.0']))
        self.assertEqual(life.model.image[catalog],historical[1][catalog])

    def test_restore_help_retains_unexportable_unchanged_predefined_data(self):
        from hashlib import sha256

        inverse=mock.patch('crs_tools.changes.object_resources.verify_snapshot_source',side_effect=ValueError('No verified resource inverse'))
        inverse.start()
        self.addCleanup(inverse.stop)

        life=self.life
        oid=life.model.oid
        key=oid+'.1c'
        folder=(life.working/life.model.name).with_suffix('')/'Ext'
        folder.mkdir(parents=True,exist_ok=True)
        predefined=folder/'Predefined.xml'
        predefined.write_text(
            '<PredefinedData xmlns="http://v8.1c.ru/8.3/xcf/predef" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
            f' xsi:type="CatalogPredefinedItems" version="2.21"><Item id="{uuid.uuid4()}"><Name>RetainedValue</Name>'
            '<Code>000000901</Code><Description>Retained value</Description><IsFolder>false</IsFolder></Item></PredefinedData>',
            encoding='utf-8')
        life.promote_locally(life.prepare())
        without_help=self.save_current()
        help_xml=folder/'Help.xml'
        help_xml.write_bytes(
            b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
        page=folder/'Help/ru.html'
        page.parent.mkdir()
        page.write_bytes(b'<html><body>Added after the selected version</body></html>')
        life.promote_locally(life.prepare())

        restored,packet=self.prepare(without_help,oid,restore_names=False)
        current,unchanged=self.prepare(self.save_current(),oid,restore_names=False)
        self.assertFalse(current['has_changes'])
        self.assertEqual(unchanged,{})
        proof=restored['restored_from']['retained_streams'][key]
        removals=restored['restored_from']['resource_removals']
        self.assertEqual(set(removals),{oid+'.1'})
        self.assertEqual(restored['plan']['deleted_files'],
                         sorted(path.relative_to(life.working).as_posix() for path in (help_xml,page)))
        self.assertNotIn(predefined.relative_to(life.working).as_posix(),restored['restored_from']['files'])
        self.assertEqual(proof['owner_id'],oid)
        self.assertEqual(proof['sha256'],sha256(life.model.image[key]).hexdigest())
        self.assertEqual(set(packet),{oid})
        docs,body,payloads=packet[oid]
        self.assertEqual(body,life.model.image[oid])
        self.assertEqual(payloads,{})
        final=docs[0][11]
        refs={native.val(name):str(uuid.UUID(bytes_le=base64.b64decode(native.val(value))[:16]))
              for name,value in zip(final[1::2],final[2::2])}
        self.assertNotIn(oid+'.1',refs)
        self.assertEqual(refs[key],proof['version'])

        predefined.write_text(predefined.read_text(encoding='utf-8').replace('RetainedValue','LaterValue'),encoding='utf-8')
        life.promote_locally(life.prepare())
        with self.assertRaisesRegex(history_entries.HistoricalRestoreError,'different native version'):
            self.prepare(without_help,oid,restore_names=False)

        # An abnormal reply with an old payload under the current version
        # must fail even though it has a matching descriptor.
        broken=copy.deepcopy(without_help)
        previous=broken[0][oid][0][11]
        current=life.case.objects[oid][0][11]
        old_slot=next(i for i in range(1,len(previous),2) if native.val(previous[i])==key)
        new_slot=next(i for i in range(1,len(current),2) if native.val(current[i])==key)
        previous[old_slot+1]=copy.deepcopy(current[new_slot+1])
        with self.assertRaisesRegex(history_entries.HistoricalRestoreError,'different native contents'):
            self.prepare(broken,oid,restore_names=False)

        from crs_tools.formats import xml_namespaces
        broken[1][key]=life.model.image[key]
        declaration=life.working/life.model.name
        source=declaration.read_text(encoding='utf-8-sig')
        tree,scopes=xml_namespaces.parse(source)
        q=life.model.inline.q
        tree[0].find(q+'Properties/'+q+'Comment').text='Changed owner body'
        declaration.write_text(xml_namespaces.render(tree,source,scopes),encoding='utf-8')
        life.promote_locally(life.prepare())
        with self.assertRaisesRegex(history_entries.HistoricalRestoreError,'unchanged owner body'):
            self.prepare(broken,oid,restore_names=False)

    def test_restore_inventory_removes_a_whole_binary_template_data_stream(self):
        from test_object_resources import ObjectResourceTests

        life=self.life
        fixture=ObjectResourceTests()
        fixture.life=life
        oid,binary=fixture.binary_template_source()
        old_bytes=binary.read_bytes()
        binary.write_bytes(b'')
        life.promote_locally(life.prepare())
        without_binary=self.save_current()
        binary.write_bytes(old_bytes)
        life.promote_locally(life.prepare())

        restored,packet=self.prepare(without_binary,oid,restore_names=False)
        path=binary.relative_to(life.working).as_posix()
        self.assertEqual(restored['plan']['deleted_files'],[path])
        self.assertEqual(restored['restored_from']['resource_removals'][oid+'.0']['files'],[path])
        self.assertEqual(set(packet),{oid})
        self.assertEqual(packet[oid][1:],(life.model.image[oid],{}))
        self.assertNotIn(oid+'.0',{native.val(value) for value in packet[oid][0][0][11][1::2]})

    def test_restore_removes_a_resource_added_under_the_current_name(self):
        life=self.life
        form,current_name=life.rename_owner_with_form()
        owner=life.model.oid
        saved=self.save_current()
        prefix=life.working/'Catalogs'/current_name/'Ext'
        page=prefix/'Help/ru.html'
        page.parent.mkdir(parents=True)
        help_xml=prefix/'Help.xml'
        help_xml.write_bytes(
            b'<Help xmlns="http://v8.1c.ru/8.3/xcf/extrnprops" version="2.21"><Page>ru</Page></Help>')
        page.write_bytes(b'<html><body>Added after the historical version</body></html>')
        life.promote_locally(life.prepare())

        restored,packet=self.prepare(saved,owner)
        removed=sorted(path.relative_to(life.working).as_posix() for path in (help_xml,page))
        self.assertEqual(restored['plan']['historical_resource_removals'][owner+'.1']['files'],removed)
        self.assertTrue(set(removed)<=set(restored['plan']['deleted_files']))
        self.assertEqual(set(packet),{owner,form})
        self.assertNotIn(owner+'.1',{native.val(value) for value in packet[owner][0][0][11][1::2]})
        self.assertEqual(native.val(packet[owner][0][0][9]),native.val(saved[0][owner][0][9]))
        self.assertEqual(packet[form][1:],(life.model.image[form],{}))

    def test_return_nested_name_updates_only_its_current_owner_registration(self):
        life=self.life
        from crs_tools.exports.export_coverage import _form_module

        form,path=life.add_form()
        life.promote_locally(life.prepare())
        without_module=self.save_current()
        module=path.with_suffix('')/'Ext/Form/Module.bsl'
        module.parent.mkdir()
        old_text='Procedure RestoreExample()\n    Message("historical version");\nEndProcedure\n'
        module.write_bytes(old_text.encode('utf-8'))
        life.promote_locally(life.prepare())
        saved=self.save_current()
        prior=path.relative_to(life.working).with_suffix('').as_posix()
        before,after='AddressedForm','CurrentForm'
        for item in tuple(path.with_suffix('').rglob('*'))+(path,):
            if not item.is_file():continue
            target=life.working/item.relative_to(life.working).as_posix().replace('/'+before,'/'+after)
            target.parent.mkdir(parents=True,exist_ok=True)
            data=item.read_bytes()
            if item==module:data=data.replace(b'historical version',b'current version')
            elif item.suffix=='.xml':data=data.replace(before.encode(),after.encode())
            target.write_bytes(data)
            item.unlink()
        for folder in (module.parent,module.parent.parent,path.with_suffix('')):
            folder.rmdir()
        owner=life.model.oid
        parent=life.working/life.model.name
        parent.write_bytes(parent.read_bytes().replace(('>'+before+'<').encode(),('>'+after+'<').encode()))
        life.promote_locally(life.prepare())
        result,sent=self.prepare(saved,form)
        self.assertEqual(set(sent),{form})
        self.assertEqual(native.val(sent[form][0][0][9]),before)
        self.assertEqual(_form_module(sent[form][2][form+'.0']).splitlines(),old_text.splitlines())
        self.assertEqual(result['restored_from']['rename_registrations'][0]['object_id'],owner)
        self.assertIn(life.model.name,result['plan']['changed_files'])
        self.assertIn(prior.replace(before,after)+'.xml',result['plan']['deleted_files'])
        self.assertFalse(result['captured'] or result['committed'])

        removed,sent=self.prepare(without_module,form)
        former_module=(prior+'/Ext/Form/Module.bsl').replace(before,after)
        inventory=removed['restored_from']['objects'][0]['file_inventory']
        self.assertEqual(inventory,dict(added=[],removed=[former_module]))
        self.assertEqual(native.val(sent[form][0][0][9]),before)
        self.assertEqual(_form_module(sent[form][2][form+'.0']),'')

        life.add_form(before)
        life.promote_locally(life.prepare())
        with self.assertRaisesRegex(history_entries.HistoricalRestoreError,'collides with a current registration'):
            self.prepare(saved,form)
