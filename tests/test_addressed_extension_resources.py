"""Differential checks over a retained extension and a modeled revision-six repository."""
import base64
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from test_extension_repository_base import archive_for_cfe
from test_repository_cache import context, snapshot, NEW, REPO
from crs_tools.agent import objects as agent_object
from crs_tools.changes import commit_artifacts
from crs_tools.changes.configuration_version import _extract_packet_storage
from crs_tools.exports import configuration_export
from crs_tools.changes import extension_image
from crs_tools.build import extension_preparation
from crs_tools.repository import external_data
from crs_tools.build import ibcmd_backend
from crs_tools.formats import native_metadata as native
from crs_tools.changes import packet_builder
from crs_tools.repository import repository_metadata


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class AddressedExtensionCase(unittest.TestCase):
    def open_fixture(self,fixture,platform='8.5.1.1529'):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work=Path(temp.name)
        self.target=self.work/'whole'
        self.directory=self.work/'inputs'
        self.platform=platform
        self.exe=os.environ['CRS_IBCMD_TEST_EXE']
        source=Path(__file__).with_name('fixtures')/fixture
        options=dict(backend='ibcmd',executable=self.exe,base_cf=str(source))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,source,self.platform,self.target)
        self.inventory=configuration_export.inventory(self.target)[2]
        self.root,=(k for k,v in self.inventory.items() if v['kind']=='Configuration')
        self.source=source
        self.bind(source)

    def bind(self,source,incoming=None):
        archive=self.work/'archive.bin'
        archive_for_cfe(source,archive,names={key:row['name'] for key,row in self.inventory.items()},incoming=incoming)
        self.rows={}
        for key,docs,body,streams in external_data.iter_native(archive.read_bytes()):
            # Preserve the compiler's exact compressed bytes in the mock repository.
            slots=docs[0][11]
            for i in range(1,len(slots),2):
                digest=hashlib.sha1(streams[native.val(slots[i])]).digest()
                slots[i+1]=native.atom(base64.b64encode(digest).decode())
            self.rows[key]=(docs,native.inflate(body),streams)
        self.binding=dict(repository='fixture',repository_id=REPO,repository_version=NEW)
        self.reads=set()
        self.bodies=set()

    def describe(self,key):
        m=self.rows[key][0][0]
        return dict(packet_builder.description(m,repository_metadata.version_bytes(m,7),repository_metadata.version_bytes(m,8)),
                    version=int(native.val(m[5])),own_version=int(native.val(m[6])),deleted=False)

    def reader(self,params):
        ids=params['snapshot_ids']
        self.bodies.update(ids)
        sources={}
        for oid in ids:
            docs,body,packed=self.rows[oid]
            streams={r['name']:native.inflate(packed[r['name']]) for r in params['streams'] if r['owner_id']==oid}
            self.reads.update(streams)
            sources[oid]=snapshot(oid,docs,body,streams,packed_streams=packed)
        result=dict(self.binding,repository_version_after=NEW,platform=self.platform,
                    descriptions={k:self.describe(k) for k in ids},snapshots=sources)
        if params.get('include_context',True):
            result['context']=context({k:r[0] for k,r in self.rows.items()})
        return result

    def prepare(self,label,owner=None):
        oid=owner or self.form
        self.output=self.work/label
        self.output.mkdir()
        return agent_object.prepare(dict(directory=str(self.directory),output_directory=str(self.output),
            object_id=oid,expected_version=self.describe(oid)['version']),
            dict(platform=self.platform,ibcmd=self.exe,url='tcp://127.0.0.1:1542/fixture'),
            self.reader,lambda key:dict(self.binding,description=self.describe(key)))

    def checked_plan(self,owners):
        from test_repository_cache import OLD

        def inspection(action,params):
            self.assertEqual(action,'commit.inspect')
            return dict(repository_id=REPO,user_id=OLD,captures=[],configuration_version='1',ready=True,conflicts=[])

        config=dict(url='tcp://127.0.0.1:1542/fixture',platform=self.platform,username='tester',
                    state_directory=str(self.work/'state'))
        planned=commit_artifacts.make_plan(dict(prepared_directory=str(self.output),comment='Resource change'),
                                           config,inspection)
        self.assertFalse(planned['captured'] or planned['committed'])
        self.assertCountEqual(planned['plan']['capture_ids'],owners)
        self.assertCountEqual([row['id'] for row in planned['plan']['changes']],owners)
        return planned

    def compare(self,source,label,changed,owner=None,relations=None,*,body_updates=None):
        body_updates=body_updates or {}
        candidate=self.work/(label+'.cfe')
        profile=dict(platform=self.platform,executable=self.exe)
        result,image,_=extension_preparation.compile_verified(profile,source,self.target,candidate)
        self.assertEqual(set(result['native_records']['added']+result['native_records']['changed']),changed|body_updates.keys())
        self.assertFalse(result['native_records']['removed'])
        review=self.prepare(label,owner)
        packet=commit_artifacts.artifact(self.output)['packet']
        self.assertEqual(set(packet['changed_ids']),{name.split('.')[0] for name in changed}|body_updates.keys())
        self.assertFalse(packet['new_ids'] or packet['removed_ids'])
        active={row['name']:row['version'] for row in packet['externals'] if row['action']}
        self.assertEqual(set(active),changed)
        storage=self.output/'storage.bin'
        with (self.output/'packet.bin').open('rb') as handle:
            _extract_packet_storage(handle,storage)
        seen=set()
        with extension_image.open_records(candidate,image) as expected:
            for oid,docs,body,streams in external_data.iter_native(storage.read_bytes(),partial_externals=True):
                prior,raw,_=self.rows[oid]
                self.assertEqual(native.inflate(body),body_updates.get(oid,raw))
                self.assertEqual(native.inflate(body),expected[oid])
                self.assertEqual(native.render(docs[0][12:14]),native.render(prior[0][12:14]))
                if relations and oid in relations:
                    self.assertEqual(native.metadata_relations(docs[0][14]),relations[oid])
                else:
                    self.assertEqual(native.render(docs[0][14]),native.render(prior[0][14]))
                header=repository_metadata.stream_versions(docs[0])
                for key,version in repository_metadata.stream_versions(prior[0]).items():
                    if key not in changed:self.assertEqual(header[key],version)
                for key,packed in streams.items():
                    seen.add(key)
                    self.assertEqual(native.inflate(packed),expected[key])
                    self.assertEqual(header[key],hashlib.sha1(packed).hexdigest())
                    self.assertEqual(active[key],header[key])
        self.assertEqual(seen,changed)
        return candidate,review


class ExtensionResourceGroupTests(AddressedExtensionCase):
    def setUp(self):
        from test_extension_preparation import ExtensionPreparationTests

        self.open_fixture('cfe_adopted_forms_typed_851.cfe')
        self.form,=(k for k,v in self.inventory.items() if v['kind']=='CommonForm' and v['name']!='CRSBaseCommonForm')
        self.module,=(k for k,v in self.inventory.items() if v['kind']=='CommonModule')
        layout=(self.target/self.inventory[self.form]['path']).with_suffix('')/'Ext/Form.xml'
        self.help_files=ExtensionPreparationTests().write_form_help(layout)
        self.bsl,=(self.target/'CommonModules').rglob('*.bsl')
        self.bsl.write_bytes(self.bsl.read_bytes()+b'\r\n')
        for path in (*self.help_files,self.bsl):
            dest=self.directory/path.relative_to(self.target)
            dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(path,dest)

    def test_group_matches_whole_extension_and_preserves_layout(self):
        first,review=self.compare(self.source,'first',{self.form+'.1',self.module+'.0'})
        self.assertEqual(self.reads,{self.module+'.0'})
        self.assertEqual({row['path'] for row in review['files']},
                         {p.relative_to(self.target).as_posix() for p in (*self.help_files,self.bsl)})
        self.bind(first)
        self.assertFalse(self.prepare('noop')['has_changes'])
        self.assertFalse((self.output/'packet.bin').exists())
        attachment=self.help_files[-1]
        relative=attachment.relative_to(self.target)
        new=relative.with_name('renamed.bin')
        for tree in (self.directory,self.target):
            (tree/relative).rename(tree/new)
        _,review=self.compare(first,'attachment',{self.form+'.1'})
        self.assertCountEqual(review['files'],[dict(action='delete',path=relative.as_posix()),
                                               dict(action='create',path=new.as_posix())])
        self.assertEqual(self.reads,{self.form+'.1',self.module+'.0'})

    def test_form_stream_and_help_share_a_capture_alongside_a_module(self):
        from test_stable_reference_type_rename import set_form_title

        layout=(self.target/self.inventory[self.form]['path']).with_suffix('')/'Ext/Form.xml'
        set_form_title(layout)
        dest=self.directory/layout.relative_to(self.target)
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(layout,dest)
        _,review=self.compare(self.source,'layout',{self.form+'.0',self.form+'.1',self.module+'.0'})
        self.checked_plan([self.form,self.module])
        self.assertCountEqual(review['plan']['changed_ids'],[self.form,self.module])
        self.assertEqual(self.reads,{self.form+'.0',self.module+'.0'})

    def test_submission_change_after_assembly_blocks_publication(self):
        from crs_tools.build import addressed_extension_resources as addressed

        build=addressed.build_contents
        def mutate(*args):
            contents=build(*args)
            (self.directory/self.bsl.relative_to(self.target)).write_bytes(b'// changed during preparation')
            return contents

        with mock.patch.object(addressed,'build_contents',side_effect=mutate):
            with self.assertRaisesRegex(ValueError,'Addressed extension inputs changed'):
                self.prepare('changed-input')
        self.assertFalse((self.output/'packet.bin').exists())

    def test_rejects_foreign_selection_and_collateral_records(self):
        report,=(key for key,row in self.inventory.items() if row['kind']=='Report')
        with self.assertRaisesRegex(ValueError,'not an extension resource owner'):
            self.prepare('wrong',report)
        self.assertFalse((self.output/'packet.bin').exists())
        real=extension_preparation.compile_verified
        def collateral(*args,**kwargs):
            result,image,extra=real(*args,**kwargs)
            result['native_records']['changed'].append(self.root)
            return result,image,extra
        with mock.patch.object(extension_preparation,'compile_verified',side_effect=collateral):
            with self.assertRaisesRegex(ValueError,'selected whole streams'):
                self.prepare('extra')
        self.assertFalse((self.output/'packet.bin').exists())

    def test_packed_source_and_standalone_module(self):
        key=self.module+'.0'
        for path in self.help_files:
            (self.directory/path.relative_to(self.target)).unlink()
        self.assertTrue(self.prepare('module',self.module)['has_changes'])
        packet=commit_artifacts.artifact(self.output)['packet']
        self.assertEqual(packet['changed_ids'],[self.module])
        self.assertEqual(self.reads,{key})
        self.rows[self.module][2][key]=native.compress(b'inconsistent source')
        with self.assertRaisesRegex(ValueError,'SHA-1'):
            self.prepare('invalid',self.module)
        self.assertFalse((self.output/'packet.bin').exists())


class ResourceFixtures(AddressedExtensionCase):
    def object_id(self,kind):
        oid,=(k for k,v in self.inventory.items() if v['kind']==kind)
        return oid

    def submit(self,path,data):
        path.write_bytes(data)
        dest=self.directory/path.relative_to(self.target)
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(path,dest)

    def round_trip(self,oid,path,data,before,after,*,suffix='.0',support=()):
        original=path.read_bytes()
        source=self.source
        key=oid+suffix
        for label,target,old,new in [('forward',data,before,after),('reverse',original,after,before)]:
            with self.subTest(direction=label):
                self.bind(source,{oid:old})
                self.submit(path,target)
                source,review=self.compare(source,label,{key},oid,{oid:{self.root:1,**new}})
                self.assertEqual(self.reads,{key,*support})
                self.assertEqual([row['path'] for row in review['files']],[path.relative_to(self.target).as_posix()])

    def extension_helper(self):
        from test_extension_preparation import ExtensionPreparationTests

        self.open_fixture('cfe_adopted_document_base_851.cfe')
        form=self.object_id('CommonForm')
        helper=ExtensionPreparationTests()
        self.addCleanup(helper.doCleanups)
        helper.base=self.source
        helper.folder=self.work
        helper.output=self.work/'out.cfe'
        helper.platform=self.platform
        helper.form={form+'.0':self.inventory[form]['path'][:-4]+'/Ext/Form.xml'}
        helper.working=self.target
        return helper

    def seeded(self,source,helper):
        self.source=source
        self.target=helper.working
        files=extension_preparation.extension_files(self.target)
        self.inventory=configuration_export.inventory(self.target,files=files,file_backed=True)[2]


class LinkedStreamTests(ResourceFixtures):
    def test_rights_preserve_an_unrelated_module_link(self):
        helper=self.extension_helper()
        form=self.object_id('CommonForm')
        module=self.object_id('CommonModule')
        oid,_,path,empty=helper.add_extension_role()
        source=self.work/'with-role.cfe'
        extension_preparation.compile_verified(dict(platform=self.platform,executable=self.exe),self.source,self.target,source)
        self.seeded(source,helper)
        self.round_trip(oid,path,empty,{form:0,module:0},{module:0})
        self.bind(source,{oid:{form:0,module:0}})
        self.assertFalse(self.prepare('noop',oid)['has_changes'])
        self.bind(source,{oid:{module:0}})
        self.submit(path,empty)
        with self.assertRaisesRegex(ValueError,'Unresolved extension role reference'):
            self.prepare('missing-link',oid)
        self.assertFalse((self.output/'packet.bin').exists())

    def test_subsystem_interface_preserves_children_and_other_dependencies(self):
        helper=self.extension_helper()
        root,oid,child,grandchild,form,definition,commands=helper.subsystem_interface_fixture(with_interface=True)
        self.seeded(helper.base,helper)
        before={child:1,form:0,**dict.fromkeys(commands,0)}
        path=helper.write_extension_command_interface(definition,commands.values(),visible=False)
        self.bind(self.source,{oid:before})
        self.submit(path,path.read_bytes())
        self.compare(self.source,'visibility',{oid+'.1'},oid,{oid:{root:1,**before}})
        self.assertEqual(self.reads,{oid+'.1'})
        self.assertIn(child,self.bodies)
        self.assertNotIn(grandchild,self.bodies)

    def test_template_appearance_uses_same_style_proof(self):
        helper=self.extension_helper()
        _,_,style,templates,_=helper.add_extension_graphical_templates()
        source=self.work/'with-templates.cfe'
        extension_preparation.prepare(dict(helper.request(),output_cfe=str(source)))
        self.seeded(source,helper)
        oid,path=next((k,p) for k,(kind,d,p) in templates.items()
                      if kind=='CommonTemplate' and d.stem.endswith('DataCompositionAppearanceTemplate'))
        self.round_trip(oid,path,path.read_bytes().replace(b'style:TemplateColor',b'#123456'),{style:0},{})

    def style(self):
        self.open_fixture('cfe_style_851.cfe')
        oid=self.object_id('Style')
        item=self.object_id('StyleItem')
        path=(self.target/self.inventory[oid]['path']).with_suffix('')/'Ext/Style.xml'
        return oid,item,path,b'style:'+self.inventory[item]['name'].encode()

    def test_style_adds_and_retires_the_color_owner(self):
        oid,item,path,color=self.style()
        self.round_trip(oid,path,path.read_bytes().replace(color,b'#123456',1),{item:0},{})

    def test_unresolved_target_and_incomplete_source_are_rejected(self):
        oid,item,path,color=self.style()
        original=path.read_bytes()
        self.bind(self.source,{oid:{item:0}})
        self.submit(path,original.replace(color,b'style:MissingStyle',1))
        with self.assertRaises(ValueError):
            self.prepare('unresolved',oid)
        self.assertFalse((self.output/'packet.bin').exists())
        self.bind(self.source)
        self.submit(path,original.replace(color,b'#123456',1))
        with self.assertRaises(ValueError):
            self.prepare('unverified',oid)
        self.assertFalse((self.output/'packet.bin').exists())

    def test_flowchart_uses_predefined_data_as_read_only_context(self):
        self.open_fixture('cfe_flowchart_picture_plain_851.cfe')
        oid=self.object_id('BusinessProcess')
        path=(self.target/self.inventory[oid]['path']).with_suffix('')/'Ext/Flowchart.xml'
        donor=self.source.with_name('cfe_flowchart_picture_named_851.cfe')
        opts=dict(backend='ibcmd',executable=self.exe,base_cf=str(donor))
        with ibcmd_backend.Compiler(dict(compiler=opts)) as compiler:
            extension_preparation.reverse_export(compiler,donor,self.platform,self.work/'named')
        target=(self.work/'named'/path.relative_to(self.target)).read_bytes()
        catalog=self.object_id('Catalog')
        prior={catalog:0,self.object_id('Task'):0}
        self.round_trip(oid,path,target,prior,{**prior,self.object_id('CommonPicture'):0},
                        suffix='.7',support={catalog+'.1c'})
        self.bind(self.source,{oid:prior})
        self.submit(path,target)
        self.rows[catalog][2][catalog+'.1c']=native.compress(b'inconsistent support')
        with self.assertRaisesRegex(ValueError,'SHA-1'):
            self.prepare('bad-support',oid)
        self.assertFalse((self.output/'packet.bin').exists())


class PredefinedStreamTests(ResourceFixtures):
    def donor_files(self,name):
        donor=self.source.with_name(name+'.cfe')
        opts=dict(backend='ibcmd',executable=self.exe,base_cf=str(donor))
        with ibcmd_backend.Compiler(dict(compiler=opts)) as compiler:
            files,_=extension_preparation.reverse_export(compiler,donor,self.platform,self.work/'donor')
        return {path:files[path] for path in files if path.endswith('/Ext/Predefined.xml')}

    def test_create_and_edit_across_families(self):
        from crs_tools.metadata import native_predefined_reader

        for family in ('catalog','characteristic','account','calculation'):
            for source,donor in [('base','with-items'),('with-items','edited-items')]:
                with self.subTest(family=family,source=source):
                    self.open_fixture(f'cfe_{family}_predefined_851/{source}.cfe')
                    files=self.donor_files(donor)
                    changed=set()
                    for oid,row in self.inventory.items():
                        name=row['path'][:-4]+'/Ext/Predefined.xml'
                        path=self.target/name
                        if name not in files or path.exists() and path.read_bytes()==files[name]:continue
                        path.parent.mkdir(parents=True,exist_ok=True)
                        self.submit(path,files[name])
                        changed.add(oid+native_predefined_reader.FAMILIES[row['kind']][1])
                    self.assertEqual(len(changed),2 if family=='calculation' and source=='base' else 1)
                    owner=min(changed).partition('.')[0]
                    candidate,_=self.compare(self.source,'addressed',changed,owner)
                    if family=='catalog':
                        self.assertEqual(self.reads,set() if source=='base' else changed)
                        self.bind(candidate)
                        self.assertFalse(self.prepare('noop',owner)['has_changes'])
                        self.assertFalse((self.output/'packet.bin').exists())
                    if family=='account':
                        self.assertIn(self.object_id('ChartOfCharacteristicTypes')+'.7',self.reads)
                    if family=='characteristic' and source!='base':
                        self.assertIn(self.object_id('Catalog'),self.bodies)

    def test_calculation_cross_plan_link_in_both_directions(self):
        self.open_fixture('cfe_calculation_cross_links_851/self-only.cfe')
        files=self.donor_files('cross-leading')
        owner='483dbd62-8df7-4901-bf21-1e375f70a2eb'
        provider='3ef3fe75-f459-51ef-8c71-973ec11c17f3'
        name=self.inventory[owner]['path'][:-4]+'/Ext/Predefined.xml'
        self.round_trip(owner,self.target/name,files[name],{},{provider:0},suffix='.2',support={provider+'.2'})

    def consumer(self,kind):
        if kind=='CommonForm':
            helper=self.extension_helper()
            self.seeded(helper.cfe_with_predefined_form_choice(),helper)
        else:
            self.open_fixture('cfe_predefined_flowchart_851.cfe')
        owner=self.object_id('Catalog')
        consumer=self.object_id(kind)
        self.bind(self.source,{consumer:{owner:1 if kind=='CommonForm' else 0}})
        path=(self.target/self.inventory[owner]['path']).with_suffix('')/'Ext/Predefined.xml'
        return owner,consumer,path

    def assert_rebound_plan(self,owner,consumer,stream,review,path,field):
        planned=self.checked_plan([owner,consumer])
        self.assertEqual(planned['review']['plan'][field],sorted([owner,consumer]) if stream is None else [stream])
        self.assertCountEqual(review['plan']['changed_ids'],[owner,consumer])
        self.assertEqual([row['path'] for row in review['files']],[path.relative_to(self.target).as_posix()])

    def defaults_fixture(self):
        from test_extension_preparation import ExtensionPreparationTests

        self.open_fixture('cfe_catalog_predefined_851/with-items.cfe')
        catalog,document=(self.object_id(kind) for kind in ('Catalog','Document'))
        helper=ExtensionPreparationTests()
        self.addCleanup(helper.doCleanups)
        helper.folder=self.work
        helper.platform=self.platform
        helper.form={self.object_id('CommonForm')+'.0':''}
        branches={row['kind']:(oid,None,self.target/row['path']) for oid,row in self.inventory.items()
                  if oid in (catalog,document)}
        _,features=helper.add_inline_data(branches,type_name='cfg:CatalogRef.CRSExtensionCatalog',
                                         default='Catalog.CRSExtensionCatalog.First')
        helper.base=self.work/'with-defaults.cfe'
        extension_preparation.compile_verified(dict(platform=self.platform,executable=self.exe),self.source,
                                                self.target,helper.base,original_xml=self.work/'original')
        helper.working=self.work/'with-defaults'
        options=dict(backend='ibcmd',executable=self.exe,base_cf=str(helper.base))
        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
            extension_preparation.reverse_export(compiler,helper.base,self.platform,helper.working)
        self.seeded(helper.base,helper)
        self.bind(self.source,{document:{catalog:0}})
        path=self.target/'Catalogs/CRSExtensionCatalog/Ext/Predefined.xml'
        return catalog,document,path,helper,features

    def test_self_and_document_defaults_match_full_preparation(self):
        from crs_tools.changes import predefined_rebinding

        owner,doc,path,helper,features=self.defaults_fixture()
        raw=path.read_bytes()
        values=predefined_rebinding.xml_values(raw)
        first,second=(values[name][1].encode() for name in ('first','second'))
        other=b'ba3cd636-a564-4946-9773-e4735d684cf4'
        self.submit(path,raw.replace(first,other))
        result,planned=helper.prepare_and_plan({owner:'Catalog',doc:'Document'},helper.extension_names(),
            features=features,incoming={doc:{owner:0}},relations={doc:{self.root:1,owner:0},owner:{self.root:1}})
        self.assertCountEqual(result['plan']['rebound_data_records'],[owner,doc])
        self.assertCountEqual(planned['plan']['capture_ids'],[owner,doc])
        for label,target,value in [('replace',raw.replace(first,other),other),
                                   ('swap',raw.replace(first,other).replace(second,first).replace(other,second),second)]:
            with self.subTest(operation=label):
                self.submit(path,target)
                expected={oid:self.rows[oid][1].replace(first,value) for oid in features}
                for oid in expected:self.assertNotEqual(expected[oid],self.rows[oid][1])
                _,review=self.compare(self.source,label,{owner+'.1c'},owner,body_updates=expected)
                self.assert_rebound_plan(owner,doc,None,review,path,'rebound_data_records')
                self.assertEqual(self.reads,{owner+'.1c'})

    def test_unchanged_defaults_are_preserved_or_block_retirement(self):
        from crs_tools.changes import predefined_rebinding

        owner,doc,path,_,_=self.defaults_fixture()
        raw=path.read_bytes()
        unused=predefined_rebinding.xml_values(raw)['second'][1].encode()
        self.submit(path,raw.replace(unused,b'ba3cd636-a564-4946-9773-e4735d684cf4'))
        _,review=self.compare(self.source,'unused',{owner+'.1c'},owner)
        self.assertNotIn('rebound_data_records',review['plan'])
        self.assertIn(doc,self.bodies)
        self.submit(path,self.without_first(raw))
        with self.assertRaisesRegex(ValueError,'retired predefined values'):
            self.prepare('retired',owner)
        self.assertFalse((self.output/'packet.bin').exists())

    def test_unrelated_body_bytes_are_rejected_after_default_recovery(self):
        from crs_tools.build import addressed_extension_resources as addressed
        from crs_tools.changes import predefined_rebinding

        owner,doc,path,_,_=self.defaults_fixture()
        raw=path.read_bytes()
        first=predefined_rebinding.xml_values(raw)['first'][1].encode()
        self.submit(path,raw.replace(first,b'ba3cd636-a564-4946-9773-e4735d684cf4'))
        compile_scope=addressed.compile_scope

        def altered(*args):
            working,candidate,result,image=compile_scope(*args)
            other=candidate.with_name('altered.cfe')
            with extension_image.open_records(candidate,image) as records:
                body=records[doc]+b'\r\n'
            extension_image.install_records(candidate,image,other,{doc:body})
            return working,other,result,extension_image.read(other)

        with mock.patch.object(addressed,'compile_scope',side_effect=altered):
            with self.assertRaisesRegex(ValueError,'outside verified value'):
                self.prepare('altered',owner)
        self.assertFalse((self.output/'packet.bin').exists())

    def chart_consumer(self,kind,fixture=None,*,replace=True):
        from crs_tools.metadata import native_predefined_reader

        if kind=='ChartOfAccounts':
            self.open_fixture('cfe_account_predefined_851/with-items.cfe')
            provider=self.object_id('ChartOfCharacteristicTypes')
            consumer=self.object_id(kind)
        else:
            self.open_fixture('cfe_calculation_cross_links_851/'+(fixture or 'target')+'.cfe')
            provider,consumer=(next(oid for oid,row in self.inventory.items() if row['name']==name)
                               for name in ('CRSPredefinedProvider','CRSAPI_PredefinedChartOfCalculationTypes'))
        self.bind(self.source,{consumer:{provider:0}})
        record=self.inventory[provider]
        path=self.target/(record['path'][:-4]+'/Ext/Predefined.xml')
        source=provider+native_predefined_reader.FAMILIES[record['kind']][1]
        stream=consumer+native_predefined_reader.FAMILIES[kind][1]
        if replace:
            before=native_predefined_reader.read(native.inflate(self.rows[provider][2][source]),record['kind'])
            self.submit(path,path.read_bytes().replace(before['First'].encode(),b'cc2d4542-7f0d-4c96-98ac-fdf7fb127fb7'))
        return provider,consumer,path,source,stream

    def rename_value(self,kind,*,edit=False,old_name=False):
        if kind in ('BusinessProcess','CommonForm'):
            provider,consumer,path=self.consumer(kind)
            if kind=='BusinessProcess':
                self.bind(self.source,{consumer:{provider:0,self.object_id('Task'):0}})
                stream,resource=consumer+'.7','Flowchart.xml'
            else:
                stream,resource=consumer+'.0','Form.xml'
            source=provider+'.1c'
        else:
            provider,consumer,path,source,stream=self.chart_consumer(kind,replace=False)
            resource='Predefined.xml'
        self.submit(path,path.read_bytes().replace(b'<Name>First</Name>',b'<Name>RenamedFirst</Name>'))
        name=self.inventory[consumer]['path'][:-4]+'/Ext/'+resource
        raw=(self.target/name).read_bytes()
        prefix=self.inventory[provider]['name'].encode()+b'.'
        self.assertIn(prefix+b'First',raw)
        if not old_name:
            raw=raw.replace(prefix+b'First',prefix+b'RenamedFirst')
        if edit:
            raw=raw.replace(b'<GridHorizontalStep>20<',b'<GridHorizontalStep>30<')
        self.submit(self.target/name,raw)
        return provider,consumer,path,source,stream,name,raw

    def test_submitted_renamed_reference_is_visible_without_an_extra_capture(self):
        for kind in ('BusinessProcess','ChartOfAccounts','ChartOfCalculationTypes','CommonForm'):
            with self.subTest(kind=kind):
                provider,_,path,source,_,name,raw=self.rename_value(kind)
                _,review=self.compare(self.source,'renamed',{source},provider)
                planned=self.checked_plan([provider])
                self.assertEqual(planned['review']['plan']['implicit_value_files'],[name])
                self.assertEqual(review['plan']['changed_ids'],[provider])
                self.assertCountEqual([row['path'] for row in review['files']],
                                      [path.relative_to(self.target).as_posix(),name])
                self.assertEqual((self.output/'submitted'/name).read_bytes(),raw)

    def test_form_layout_and_module_are_one_resource_in_a_group(self):
        for case in ('layout','module','both'):
            with self.subTest(case=case):
                provider,form,path,source,stream,name,raw=self.rename_value('CommonForm')
                module=name[:-4]+'/Module.bsl'
                original_module=(self.target/module).read_bytes()
                if case=='layout':
                    self.submit(self.target/name,raw.replace(b'<AutoCommandBar ',b'<AutoTitle>false</AutoTitle>\n\t<AutoCommandBar ',1))
                else:
                    self.submit(self.target/module,original_module+b'\r\n// Grouped form edit\r\n')
                    if case=='module':
                        (self.directory/name).unlink()
                _,review=self.compare(self.source,'mixed',{source,stream},provider)
                self.checked_plan([provider,form])
                self.assertCountEqual(review['plan']['changed_ids'],[provider,form])
                self.assertEqual(review['plan'].get('implicit_value_files',[]),[name] if case=='both' else [])
                self.assertFalse(review['plan']['deleted_files'])
                files={path.relative_to(self.target).as_posix(),name,module}
                if case!='both':
                    omitted=module if case=='layout' else name
                    files.remove(omitted)
                    self.assertEqual((self.output/'submitted'/omitted).read_bytes(),
                                     (self.output/'original'/omitted).read_bytes())
                self.assertEqual({row['path'] for row in review['files']},files)
                self.assertEqual(self.reads,{source,stream})

    def test_replaced_value_and_explicit_bsl_share_a_verified_form_stream(self):
        from crs_tools.changes import predefined_rebinding

        provider,form,path=self.consumer('CommonForm')
        raw=path.read_bytes()
        old=predefined_rebinding.xml_values(raw)['first'][1].encode()
        self.submit(path,raw.replace(old,b'ba3cd636-a564-4946-9773-e4735d684cf4'))
        module=self.target/(self.inventory[form]['path'][:-4]+'/Ext/Form/Module.bsl')
        self.submit(module,module.read_bytes()+b'\r\n// Explicit module change\r\n')
        _,review=self.compare(self.source,'combined',{provider+'.1c',form+'.0'},provider)
        self.checked_plan([provider,form])
        self.assertCountEqual([row['path'] for row in review['files']],
                              [file.relative_to(self.target).as_posix() for file in (path,module)])

    def test_explicit_form_requires_original_link_even_for_a_name_only_edit(self):
        provider,form,*_=self.rename_value('CommonForm')
        self.bind(self.source,{form:{provider:0}})
        with self.assertRaisesRegex(ValueError,'source relations differ'):
            self.prepare('unproved',provider)
        self.assertFalse((self.output/'packet.bin').exists())

    def test_edited_consumer_is_required_with_either_reference_spelling(self):
        for old in (False,True):
            with self.subTest(old=old):
                provider,consumer,_,source,stream,name,raw=self.rename_value('BusinessProcess',edit=True,old_name=old)
                _,review=self.compare(self.source,'edited',{source,stream},provider)
                self.checked_plan([provider,consumer])
                self.assertNotIn('implicit_value_files',review['plan'])
                self.assertEqual((self.output/'submitted'/name).read_bytes(),raw)

    def test_rename_cannot_hide_a_bad_projection_or_missing_consumer_write(self):
        from crs_tools.build import addressed_extension_resources as addressed

        compile_scope=addressed.compile_scope
        for edit in (False,True):
            with self.subTest(edit=edit):
                provider,_,_,_,stream,name,_=self.rename_value('BusinessProcess',edit=edit)

                def tampered(*args):
                    working,candidate,result,image=compile_scope(*args)
                    if edit:
                        result['native_records']['changed'].remove(stream)
                    else:
                        result['projected_value_comparison_files'][name]['sha256']='0'*64
                    return working,candidate,result,image

                error='selected whole streams' if edit else 'value comparison changed'
                with mock.patch.object(addressed,'compile_scope',side_effect=tampered):
                    with self.assertRaisesRegex(ValueError,error):
                        self.prepare('tampered',provider)
                self.assertFalse((self.output/'packet.bin').exists())

    def test_retained_charts_follow_their_provider_and_are_in_the_plan(self):
        for kind in ('ChartOfAccounts','ChartOfCalculationTypes'):
            with self.subTest(kind=kind):
                provider,consumer,path,source,stream=self.chart_consumer(kind)
                _,review=self.compare(self.source,'rebound',{source,stream},provider)
                self.assert_rebound_plan(provider,consumer,stream,review,path,'rebound_predefined_records')
                self.assertEqual(self.reads,{source,stream})

    def test_unrelated_calculation_item_does_not_add_its_consumer(self):
        provider,_,_,source,stream=self.chart_consumer('ChartOfCalculationTypes','self-only')
        self.bind(self.source)
        _,review=self.compare(self.source,'unused',{source},provider)
        self.assertNotIn('rebound_predefined_records',review['plan'])
        self.assertIn(stream,self.reads)

    def test_chart_rebinding_requires_the_original_relation_and_proof(self):
        from crs_tools.build import addressed_extension_resources as addressed

        provider,consumer,_,_,stream=self.chart_consumer('ChartOfAccounts')
        compile_scope=addressed.compile_scope

        def missing(*args):
            working,candidate,result,image=compile_scope(*args)
            result['verified_predefined_streams'].remove(stream)
            return working,candidate,result,image

        with mock.patch.object(addressed,'compile_scope',side_effect=missing):
            with self.assertRaisesRegex(ValueError,'Missing verified dependent predefined stream'):
                self.prepare('missing-proof',provider)
        self.assertFalse((self.output/'packet.bin').exists())

        def altered(*args):
            working,candidate,result,image=compile_scope(*args)
            other=candidate.with_name('wrong-turnover.cfe')
            with extension_image.open_records(candidate,image) as records:
                raw=records[stream]
                changed=raw.replace(b'{"B",1},0}',b'{"B",0},0}',1)
                self.assertNotEqual(raw,changed)
            extension_image.install_records(candidate,image,other,{stream:changed})
            return working,other,result,extension_image.read(other)

        with mock.patch.object(addressed,'compile_scope',side_effect=altered):
            with self.assertRaisesRegex(ValueError,'Subkonto values differ'):
                self.prepare('wrong-turnover',provider)
        self.assertFalse((self.output/'packet.bin').exists())
        self.bind(self.source,{consumer:{provider:1}})
        with self.assertRaisesRegex(ValueError,'Missing source relation'):
            self.prepare('wrong-link',provider)
        self.assertFalse((self.output/'packet.bin').exists())

    def test_unsubmitted_consumers_follow_replaced_and_swapped_uuids(self):
        from crs_tools.changes import predefined_rebinding

        for kind,suffix in [('BusinessProcess','.7'),('CommonForm','.0')]:
            with self.subTest(kind=kind):
                owner,consumer,path=self.consumer(kind)
                raw=path.read_bytes()
                items=predefined_rebinding.xml_values(raw)
                first,second=(items[name][1].encode() for name in ('first','second'))
                other=b'ba3cd636-a564-4946-9773-e4735d684cf4'
                for label,data in [('replace',raw.replace(first,other)),
                                   ('swap',raw.replace(first,other).replace(second,first).replace(other,second))]:
                    with self.subTest(operation=label):
                        self.submit(path,data)
                        _,review=self.compare(self.source,label,{owner+'.1c',consumer+suffix},owner)
                        field='rebound_form_records' if kind=='CommonForm' else 'rebound_flowchart_records'
                        self.assert_rebound_plan(owner,consumer,consumer+suffix,review,path,field)
                        self.assertEqual(self.reads,{owner+'.1c',consumer+suffix})

    def test_explicit_help_and_inferred_layout_share_one_owner(self):
        from test_extension_preparation import ExtensionPreparationTests
        from crs_tools.changes import predefined_rebinding

        owner,form,path=self.consumer('CommonForm')
        raw=path.read_bytes()
        first=predefined_rebinding.xml_values(raw)['first'][1].encode()
        self.submit(path,raw.replace(first,b'ba3cd636-a564-4946-9773-e4735d684cf4'))
        layout=(self.target/self.inventory[form]['path']).with_suffix('')/'Ext/Form.xml'
        files=ExtensionPreparationTests().write_form_help(layout)
        for file in files:self.submit(file,file.read_bytes())
        _,review=self.compare(self.source,'mixed',{owner+'.1c',form+'.0',form+'.1'},owner)
        self.assertCountEqual(review['plan']['changed_ids'],[owner,form])
        self.assertEqual(review['plan']['rebound_form_records'],[form+'.0'])
        self.assertEqual({row['path'] for row in review['files']},
                         {file.relative_to(self.target).as_posix() for file in (*files,path)})

    @staticmethod
    def without_first(raw):
        from xml.etree import ElementTree
        from crs_tools.changes import xml_compare

        root=ElementTree.fromstring(raw)
        item=next(item for item in root if item.findtext('{*}Name')=='First')
        start,end=xml_compare.element_spans(raw,root,{item})[item]
        return raw[:start]+raw[end:]

    def test_missing_replacement_blocks_dangling_form(self):
        owner,consumer,path=self.consumer('CommonForm')
        self.submit(path,self.without_first(path.read_bytes()))
        with self.assertRaisesRegex(ValueError,'retired predefined values: '+consumer):
            self.prepare('removed',owner)
        self.assertFalse((self.output/'packet.bin').exists())

    def test_incomplete_or_corrupt_rebinding_is_rejected(self):
        from crs_tools.build import addressed_extension_resources as addressed
        from crs_tools.changes import predefined_rebinding

        owner,consumer,path=self.consumer('BusinessProcess')
        key=consumer+'.7'
        raw=path.read_bytes()
        first=predefined_rebinding.xml_values(raw)['first'][1].encode()
        self.submit(path,raw.replace(first,b'ba3cd636-a564-4946-9773-e4735d684cf4'))
        compile_scope=addressed.compile_scope

        def incomplete(*args):
            working,candidate,result,image=compile_scope(*args)
            result.pop('rebound_flowchart_records',None)
            result['native_records']['changed'].remove(key)
            return working,candidate,result,image

        def corrupt(*args):
            working,candidate,result,image=compile_scope(*args)
            other=candidate.with_name('corrupt.cfe')
            with extension_image.open_records(candidate,image) as records:
                altered=records[key]+b'\r\n'
            extension_image.install_records(candidate,image,other,{key:altered})
            return working,other,result,extension_image.read(other)

        for edit,message in [(incomplete,'selected whole streams'),(corrupt,'outside verified value')]:
            with self.subTest(case=edit.__name__),mock.patch.object(addressed,'compile_scope',side_effect=edit):
                with self.assertRaisesRegex(ValueError,message):
                    self.prepare(edit.__name__,owner)
                self.assertFalse((self.output/'packet.bin').exists())

    def test_rebound_form_must_retain_source_relations(self):
        from crs_tools.changes import predefined_rebinding

        owner,consumer,path=self.consumer('CommonForm')
        self.bind(self.source,{consumer:{owner:0}})
        raw=path.read_bytes()
        first=predefined_rebinding.xml_values(raw)['first'][1].encode()
        self.submit(path,raw.replace(first,b'ba3cd636-a564-4946-9773-e4735d684cf4'))
        with self.assertRaisesRegex(ValueError,'form source relations differ'):
            self.prepare('wrong-link',owner)
        self.assertFalse((self.output/'packet.bin').exists())

    def test_unused_replacement_reads_consumer_and_rejects_bad_hash(self):
        from crs_tools.changes import predefined_rebinding

        owner,consumer,path=self.consumer('BusinessProcess')
        raw=path.read_bytes()
        second=predefined_rebinding.xml_values(raw)['second'][1].encode()
        self.submit(path,raw.replace(second,b'ba3cd636-a564-4946-9773-e4735d684cf4'))
        self.compare(self.source,'unused',{owner+'.1c'},owner)
        self.assertEqual(self.reads,{owner+'.1c',consumer+'.7'})
        self.rows[consumer][2][consumer+'.7']=native.compress(b'inconsistent consumer')
        with self.assertRaisesRegex(ValueError,'SHA-1'):
            self.prepare('bad-consumer',owner)
        self.assertFalse((self.output/'packet.bin').exists())


class IndependentStreamTests(AddressedExtensionCase):
    def select(self,fixture,kind,*,name=None):
        self.open_fixture(fixture)
        self.owner,=(k for k,v in self.inventory.items() if v['kind']==kind and (name is None or v['name']==name))
        self.folder=(self.target/self.inventory[self.owner]['path']).with_suffix('')/'Ext'
        self.inputs=self.directory/self.folder.relative_to(self.target)
        return self.folder

    def check_stream(self):
        shutil.copytree(self.folder,self.inputs)
        stream=self.owner+'.0'
        _,review=self.compare(self.source,'addressed',{stream},self.owner)
        self.assertEqual(self.reads,{stream})
        return {row['path']:row['action'] for row in review['files']}

    def test_picture_preserves_consumers_and_requires_binary(self):
        from test_object_resources import ObjectResourceTests

        folder=self.select('cfe_command_pictures_target_851.cfe','CommonPicture')
        png,=folder.rglob('*.png')
        png.write_bytes(ObjectResourceTests.png((0,255,0)))
        self.assertEqual(self.check_stream(),{png.relative_to(self.target).as_posix():'modify'})
        (self.directory/png.relative_to(self.target)).unlink()
        with self.assertRaises(ValueError):
            self.prepare('missing',self.owner)
        self.assertFalse((self.output/'packet.bin').exists())

    def test_replaces_ws_import_in_one_stream(self):
        from test_ws_reference import WSDL,OLD_IMPORT,NEW_IMPORT

        self.select('cfe_ws_reference_851.cfe','WSReference')
        wsdl=self.target/WSDL
        wsdl.write_bytes(wsdl.read_bytes().replace(b'1.xsd',b'2.xsd',1))
        (self.target/OLD_IMPORT).rename(self.target/NEW_IMPORT)
        self.assertEqual(self.check_stream(),{WSDL:'modify',OLD_IMPORT:'delete',NEW_IMPORT:'create'})
        real=extension_preparation.compile_verified
        def missing_previous(*args,**kwargs):
            result,image,extra=real(*args,**kwargs)
            result['record_outputs'][self.owner+'.0'].remove(OLD_IMPORT)
            return result,image,extra
        with mock.patch.object(extension_preparation,'compile_verified',side_effect=missing_previous):
            with self.assertRaisesRegex(ValueError,'Incomplete compiled extension resource group'):
                self.prepare('incomplete',self.owner)
        self.assertFalse((self.output/'packet.bin').exists())

    def test_xdto_preserves_service(self):
        package=self.select('cfe_web_service_851.cfe','XDTOPackage')/'Package.bin'
        package.write_bytes(package.read_bytes().replace(b'</package>',
            b'<valueType name="NewValue" base="xs:string"/></package>'))
        self.assertEqual(self.check_stream(),{package.relative_to(self.target).as_posix():'modify'})

    def test_nested_template_keeps_report_assignments(self):
        folder=self.select('cfe_adopted_report_inline_data_and_schema_851.cfe','Template',name='CRSExtensionTextDocument')
        text=folder/'Template.txt'
        text.write_bytes(text.read_bytes()+b' changed')
        self.assertEqual(self.check_stream(),{text.relative_to(self.target).as_posix():'modify'})
        self.assertTrue({'Report','Form'}<={self.inventory[k]['kind'] for k in self.bodies})
        self.assertTrue(any(self.inventory[k]['kind']=='Template' and k!=self.owner for k in self.bodies))

    def test_two_own_templates_of_one_adopted_catalog_8327(self):
        self.open_fixture('cfe_adopted_catalog_form_roles_source_8327.cfe','8.3.27.2342')
        owners=set()
        for kind,name in [('BinaryData','Template.bin'),('TextDocument','Template.txt')]:
            oid,=(k for k,v in self.inventory.items() if v['kind']=='Template' and v['name']=='CRSExtension'+kind)
            owners.add(oid)
            path=(self.target/self.inventory[oid]['path']).with_suffix('')/'Ext'/name
            path.write_bytes(path.read_bytes()+b' updated')
            dest=self.directory/path.relative_to(self.target)
            dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(path,dest)
        streams={oid+'.0' for oid in owners}
        self.compare(self.source,'pair',streams,min(owners))
        self.assertEqual(self.reads,streams)

    def test_graph_sensitive_streams_require_separate_proof(self):
        from crs_tools.build import addressed_extension_resources as addressed
        from crs_tools.metadata import native_streams

        for kind,codec in [('Role','Rights'),('Catalog','Predefined'),('CommonForm','ManagedForm'),
                           ('Subsystem','CommandInterface'),('BusinessProcess','Flowchart')]:
            with self.subTest(kind=kind):
                rules=[r for r in native_streams.routes(kind).values() if r['codec']==codec]
                self.assertTrue(rules)
                self.assertFalse(any(addressed.independent_stream(kind,r) for r in rules))
