"""Addressed compiler/packet checks over saved native demo, without a server."""
import base64,copy,hashlib,json,os,re,sys,tempfile,unittest
from unittest import mock
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import commit_artifacts
from crs_tools.repository import metadata_context
from crs_tools.formats import native_metadata as native
from crs_tools.build import addressed_content
from crs_tools.build import object_commit
from crs_tools.changes import bootstrap_context, object_bootstrap
from crs_tools.exports import object_xml_changes
from crs_tools.changes import packet_builder
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import cf_records
from crs_tools.build import ibcmd_backend
from test_repository_cache import snapshot


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class AddressedCfeTemplateTests(unittest.TestCase):
    def test_resolves_new_registered_template_providers(self):
        from contextlib import nullcontext
        from itertools import count
        from crs_tools.agent import objects as agent_object
        from crs_tools.exports import configuration_export
        from crs_tools.changes import extension_image
        from crs_tools.build import extension_preparation
        from crs_tools.repository import external_data
        from crs_tools.changes.configuration_version import _extract_packet_storage
        from crs_tools.formats.native_storage_file import FileStorage
        from crs_tools.repository import repository_metadata
        from crs_tools.build.repository_xml_view import RepositoryXMLView
        from test_extension_repository_base import archive_for_cfe
        from test_repository_cache import NEW, REPO

        executable=os.environ['CRS_IBCMD_TEST_EXE']
        platform='8.5.1.1529'
        fixtures=Path(__file__).with_name('fixtures')
        with tempfile.TemporaryDirectory() as temporary:
            for case in ('type','style-id','style-name','built-in','picture-add','picture-clear'):
                with self.subTest(case=case):
                    work=Path(temporary)/case
                    work.mkdir()
                    picture=case.startswith('picture-')
                    family='picture' if picture else 'schema' if case=='type' else 'visual'
                    source_state={'picture-add':'plain','picture-clear':'named'}.get(case,'active')
                    target_state={'picture-add':'named','picture-clear':'plain','type':'updated'}.get(case,'active')
                    source=fixtures/f'cfe_adopted_{family}_{source_state}_851.cfe'
                    oracle=fixtures/f'cfe_adopted_{family}_{target_state}_851.cfe'
                    profile=dict(platform=platform,executable=executable)
                    for label,image in (('initial',source),('target',oracle)):
                        options=dict(backend='ibcmd',executable=executable,base_cf=str(image))
                        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                            extension_preparation.reverse_export(compiler,image,platform,work/label)
                    inventory=configuration_export.inventory(work/'initial')[2]
                    name='CRSBaseGraphical' if picture else 'CRSBaseSchemaTemplate' if case=='type' else 'CRSBaseAppearance'
                    oid,=(oid for oid,row in inventory.items() if row['name']==name)
                    path=inventory[oid]['path'].removesuffix('.xml')+'/Ext/Template.xml'
                    raw=(work/'target'/path).read_bytes()
                    if picture:
                        provider,=(oid for oid,row in inventory.items() if row['kind']=='CommonPicture')
                        previous={provider:0} if case=='picture-clear' else {}
                    elif case!='type':
                        provider,=(oid for oid,row in inventory.items() if row['kind']=='StyleItem')
                        style=('0:'+provider).encode()
                        self.assertIn(style,raw)
                        (work/'initial'/path).write_bytes(raw.replace(style,b'#123456'))
                        source=work/'literal.cfe'
                        extension_preparation.compile_verified(profile,oracle,work/'initial',source)
                        if case in ('style-name','built-in'):
                            token=('style:'+inventory[provider]['name']).encode() if case=='style-name' else b'style:FormTextColor'
                            raw=raw.replace(style,token)
                            (work/'target'/path).write_bytes(raw)
                            oracle=work/'named-style.cfe'
                            extension_preparation.compile_verified(profile,source,work/'target',oracle)
                        previous={}
                    else:
                        previous={key:0 for key,row in inventory.items() if row['name']=='CRSAPI_TestCatalog'}
                        provider,=(key for key,row in inventory.items() if row['name'].endswith('ProbeSchemaCatalog'))
                    archive=work/'repository-version.bin'
                    archive_for_cfe(source,archive,names={key:row['name'] for key,row in inventory.items()},
                                    incoming={oid:previous})
                    rows={key:(docs,native.inflate(body),streams) for key,docs,body,streams
                          in external_data.iter_native(archive.read_bytes())}
                    descriptors={}
                    for key,(docs,_,_) in rows.items():
                        header=docs[0]
                        desc=packet_builder.description(header,repository_metadata.version_bytes(header,7),
                                                       repository_metadata.version_bytes(header,8))
                        descriptors[key]=dict(desc,version=1,own_version=1,deleted=False)
                    binding=dict(repository='fixture',repository_id=REPO,repository_version=NEW)
                    snapshot_number=count()
                    def describe(ids, *, allow_missing=False):
                        self.assertIsNotNone(ids,'The addressed preparation requested every descriptor')
                        self.assertTrue(allow_missing or set(ids)<=descriptors.keys())
                        return {key:descriptors[key] for key in ids&descriptors.keys()}
                    def read_snapshot(descriptor, version, *, with_streams, stream_names=()):
                        self.assertEqual(version,NEW)
                        key=descriptor['id']
                        docs,body,streams=rows[key]
                        selected={name:blob for name,blob in streams.items() if with_streams or name in stream_names}
                        encoded=snapshot(key,docs,body,{name:native.inflate(blob) for name,blob in selected.items()},
                                         packed_streams=selected)
                        file=work/('snapshot-'+str(next(snapshot_number))+'.bin')
                        file.write_bytes(native.decode_storage(encoded))
                        return external_data.VersionIndex(FileStorage(file))
                    repository=mock.Mock(work=work)
                    repository.session.platform=platform
                    repository.session.alias='fixture'
                    repository.session.version.return_value=NEW
                    repository.repository_id.return_value=REPO
                    repository.descriptions.side_effect=describe
                    repository.pinned_descriptions.return_value=nullcontext(describe)
                    repository.read_snapshot.side_effect=read_snapshot
                    repository.context_graph.side_effect=AssertionError('The preparation requested the whole graph')
                    def reader(selection):
                        if selection.get('snapshot_ids')==[oid]:
                            docs,body,_=rows[oid]
                            return dict(binding,snapshots={oid:snapshot(oid,docs,body)},platform=platform,
                                        repository_version_after=NEW)
                        return RepositoryXMLView(repository,selection,sources_only=True).sources()
                    directory,output=work/'input',work/'prepared'
                    (directory/path).parent.mkdir(parents=True)
                    (directory/path).write_bytes(raw)
                    output.mkdir()
                    prepared=agent_object.prepare(dict(directory=str(directory),output_directory=str(output),
                        object_id=oid,expected_version=1),dict(platform=platform,ibcmd=executable,url='tcp://127.0.0.1:1542/fixture'),
                        reader,lambda _:dict(binding,description=descriptors[oid]))
                    self.assertTrue(prepared['has_changes'])
                    storage=work/'packet-storage.bin'
                    with (output/'packet.bin').open('rb') as handle:
                        _extract_packet_storage(handle,storage)
                    (actual,header,body,streams),=external_data.iter_native(storage.read_bytes())
                    self.assertEqual(actual,oid)
                    self.assertEqual(native.inflate(body),rows[oid][1])
                    parent=inventory[oid]['parent_id']
                    links={parent:1} if case in ('built-in','picture-clear') else {parent:1,provider:0}
                    self.assertEqual(native.metadata_relations(header[0][14]),links)
                    key=oid+'.0'
                    with extension_image.open_records(oracle,extension_image.read(oracle)) as expected:
                        self.assertEqual(native.inflate(streams[key]),expected[key])
                    body_reads={call.args[0]['id'] for call in repository.read_snapshot.call_args_list}
                    allowed={key for key,row in inventory.items() if row['kind'] in ('Language','Configuration')}|{oid}|previous.keys()
                    if case!='built-in':
                        allowed.add(provider)
                    self.assertEqual(body_reads,allowed)
                    if picture:
                        picture_reads=[call for call in repository.read_snapshot.call_args_list if call.args[0]['id']==provider]
                        self.assertTrue(any(call.kwargs['with_streams'] for call in picture_reads))
                        self.assertEqual(commit_artifacts.artifact(output)['packet']['changed_ids'],[oid])
                    if case=='type':
                        from crs_tools.changes import xml_metadata_references

                        missing=raw.decode('utf-8-sig').replace(inventory[provider]['name'],'MissingTemplateCatalog')
                        selection=dict(object_id=oid,scoped=True,
                            template_providers=xml_metadata_references.template_providers(missing))
                        with self.assertRaisesRegex(ValueError,'Missing or ambiguous registered template provider'):
                            RepositoryXMLView(repository,selection,sources_only=True)

    def test_prepares_whole_adopted_resources_from_addressed_sources(self):
        from crs_tools.agent import objects as agent_object
        from crs_tools.exports import configuration_export
        from crs_tools.changes import extension_image
        from crs_tools.build import extension_preparation
        from crs_tools.repository import external_data
        from crs_tools.changes.configuration_version import _extract_packet_storage
        from crs_tools.repository import repository_metadata
        from test_extension_repository_base import archive_for_cfe
        from test_repository_cache import NEW, REPO

        executable=os.environ['CRS_IBCMD_TEST_EXE']
        platform='8.5.1.1529'
        fixtures=Path(__file__).with_name('fixtures')
        cases=(
            ('xdto','inherited','with_schema','resource','AddressedMessages'),
            ('xdto','with_schema','with_schema','whole','AddressedMessages'),
            ('templates','active','edited','resource','CRSBaseNestedTemplate'),
            ('templates','inherited','active','whole','CRSBaseCommonTemplate'),
            ('templates','active','inherited','declaration','CRSBaseCommonTemplate'),
            ('template_properties','active','edited','whole','CRSBaseAppearance'),
            ('template_properties','active','declaration','declaration','CRSBaseAppearance'),
            ('visual','active','edited','resource','CRSBaseGraphical'),
            ('schema','updated','untyped','resource','CRSBaseSchemaTemplate'),
        )
        with tempfile.TemporaryDirectory() as temporary:
            for case,(family,source,target,inputs,name) in enumerate(cases):
                with self.subTest(family=family,source=source,target=target,inputs=inputs):
                    work=Path(temporary)/str(case)
                    work.mkdir()
                    images={state:fixtures/f'cfe_adopted_{family}_{state}_851.cfe' for state in (source,target)}
                    for state,path in images.items():
                        options=dict(backend='ibcmd',executable=executable,base_cf=str(path))
                        with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                            extension_preparation.reverse_export(compiler,path,platform,work/state)
                    inventory=configuration_export.inventory(work/source)[2]
                    oid,=(oid for oid,row in inventory.items() if row['name']==name)
                    providers={oid for oid,row in inventory.items() if row['kind']=='StyleItem'
                               or family=='schema' and row['name'].endswith('ProbeSchemaCatalog')}
                    language,=(oid for oid,row in inventory.items() if row['kind']=='Language')
                    archive=work/'repository-version.bin'
                    archive_for_cfe(images[source],archive,names={key:row['name'] for key,row in inventory.items()},
                                    incoming={oid:dict.fromkeys(providers,0)})
                    rows={key:(docs,native.inflate(body),streams) for key,docs,body,streams
                          in external_data.iter_native(archive.read_bytes())}
                    parents=[]
                    parent=inventory[oid]['parent_id']
                    while parent!=native.ZERO:
                        parents.append(parent)
                        parent=native.val(rows[parent][0][0][3])
                    def encode(key, *, streams=True):
                        docs,body,packed=rows[key]
                        selected=packed if streams else {}
                        return snapshot(key,docs,body,{name:native.inflate(blob) for name,blob in selected.items()},
                                        packed_streams=selected)
                    prior,body,packed=rows[oid]
                    desc=packet_builder.description(prior[0],repository_metadata.version_bytes(prior[0],7),
                                                   repository_metadata.version_bytes(prior[0],8))
                    description=dict(desc,version=1,own_version=1,deleted=False)
                    binding=dict(repository='fixture',repository_id=REPO,repository_version=NEW)
                    def reader(selection):
                        if selection.get('snapshot_ids')==[oid]:
                            return dict(binding,snapshots={oid:encode(oid,streams=False)},platform=platform,
                                        repository_version_after=NEW)
                        self.assertEqual(selection.get('object_id'),oid)
                        self.assertTrue(selection.get('scoped'))
                        return dict(binding,description=description,descriptions={},context_unavailable=False,
                                    snapshots=[encode(key) for key in dict.fromkeys((oid,*parents,*providers,language))])
                    path=work/target/inventory[oid]['path']
                    selected={file for file in path.with_suffix('').rglob('*') if file.is_file()} if inputs!='declaration' else set()
                    if inputs!='resource':
                        selected.add(path)
                    directory,output=work/'input',work/'prepared'
                    output.mkdir()
                    for file in selected:
                        dest=directory/file.relative_to(work/target)
                        dest.parent.mkdir(parents=True,exist_ok=True)
                        dest.write_bytes(file.read_bytes())
                    replacement_schema=None
                    if family=='xdto' and source==target:
                        schema=(directory/inventory[oid]['path']).with_suffix('')/'Ext/Package.bin'
                        original=schema.read_bytes()
                        replacement_schema=original.replace(b'</package>',
                            b'<valueType name="NewValue" base="xs:string"/></package>')
                        self.assertNotEqual(replacement_schema,original)
                        schema.write_bytes(replacement_schema)
                    prepared=agent_object.prepare(dict(directory=str(directory),output_directory=str(output),
                        object_id=oid,expected_version=1),dict(platform=platform,ibcmd=executable,url='tcp://127.0.0.1:1542/fixture'),
                        reader,lambda _:dict(binding,description=description))
                    self.assertTrue(prepared['has_changes'])
                    artifact=commit_artifacts.artifact(output)['packet']
                    self.assertEqual(artifact['changed_ids'],[oid])
                    storage=work/'packet-storage.bin'
                    with (output/'packet.bin').open('rb') as handle:
                        _extract_packet_storage(handle,storage)
                    (actual,header,body_packed,streams),=external_data.iter_native(storage.read_bytes(),partial_externals=True)
                    self.assertEqual(actual,oid)
                    key=oid+'.0'
                    old_blob=packed.get(key)
                    with extension_image.open_records(images[target],extension_image.read(images[target])) as expected:
                        self.assertEqual(native.render(native.Parser(native.inflate(body_packed).decode('utf-8-sig')).documents()),
                                         native.render(native.Parser(expected[oid].decode('utf-8-sig')).documents()))
                        target_bytes=replacement_schema if replacement_schema is not None else expected.get(key)
                        if target_bytes is not None and (old_blob is None or native.inflate(old_blob)!=target_bytes):
                            self.assertEqual({name:native.inflate(blob) for name,blob in streams.items()},{key:target_bytes})
                            versions={key:hashlib.sha1(streams[key]).hexdigest()}
                        else:
                            self.assertEqual(streams,{})
                            versions={key:hashlib.sha1(old_blob).hexdigest()} if target_bytes is not None else {}
                    self.assertEqual(repository_metadata.stream_versions(header[0]),versions)
                    expected_links=native.metadata_relations(prior[0][14])
                    if family=='schema':
                        expected_links={dep:flag for dep,flag in expected_links.items() if dep not in providers}
                    self.assertEqual(native.metadata_relations(header[0][14]),expected_links)
                    if family=='xdto' and source==target:
                        declaration=directory/inventory[oid]['path']
                        raw=declaration.read_bytes()
                        self.assertIn(b'<Comment/>',raw)
                        declaration.write_bytes(raw.replace(b'<Comment/>',b'<Comment>Unscoped edit</Comment>',1))
                        rejected=work/'rejected'
                        rejected.mkdir()
                        with self.assertRaisesRegex(ValueError,'XDTO schema requires an unchanged declaration'):
                            agent_object.prepare(dict(directory=str(directory),output_directory=str(rejected),
                                object_id=oid,expected_version=1),
                                dict(platform=platform,ibcmd=executable,url='tcp://127.0.0.1:1542/fixture'),
                                reader,lambda _:dict(binding,description=description))
                        self.assertFalse(any(rejected.iterdir()))

    def test_reads_whole_adopted_resources_from_addressed_sources(self):
        from contextlib import nullcontext
        from itertools import count
        from crs_tools.exports import configuration_export
        from crs_tools.build import extension_preparation
        from crs_tools.repository import external_data
        from crs_tools.formats.native_storage_file import FileStorage
        from crs_tools.repository import repository_metadata
        from crs_tools.build.repository_xml_view import RepositoryXMLView
        from test_extension_repository_base import archive_for_cfe
        from test_repository_cache import NEW, REPO
        from crs_tools.changes import xml_compare

        executable=os.environ['CRS_IBCMD_TEST_EXE']
        platform='8.5.1.1529'
        fixtures=Path(__file__).with_name('fixtures')
        cases=(('xdto','inherited'),('xdto','with_schema'),('templates','active'),('templates','inherited'),
               ('template_assets','active'),('visual','active'),('schema','active'))
        with tempfile.TemporaryDirectory() as temporary:
            for family,state in cases:
                work=Path(temporary)/(family+'-'+state)
                work.mkdir()
                tree=work/'xml'
                source=fixtures/f'cfe_adopted_{family}_{state}_851.cfe'
                options=dict(backend='ibcmd',executable=executable,base_cf=str(source))
                with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                    extension_preparation.reverse_export(compiler,source,platform,tree)
                inventory=configuration_export.inventory(tree)[2]
                resources={oid:row for oid,row in inventory.items() if row['kind'] in ('CommonTemplate','Template','XDTOPackage')}
                providers={oid for oid,row in inventory.items() if row['kind']=='StyleItem'
                           or family=='schema' and row['name']=='CRSAPI_TestCatalog'}
                language,=(oid for oid,row in inventory.items() if row['kind']=='Language')
                archive=work/'repository-version.bin'
                archive_for_cfe(source,archive,names={oid:row['name'] for oid,row in inventory.items()},
                                incoming={oid:dict.fromkeys(providers,0) for oid in resources})
                rows={oid:(docs,native.inflate(body),streams) for oid,docs,body,streams
                      in external_data.iter_native(external_data.VersionIndex(FileStorage(archive)))}
                descriptions={}
                snapshot_number=count()
                for oid,(docs,_,_) in rows.items():
                    header=docs[0]
                    row=packet_builder.description(header,repository_metadata.version_bytes(header,7),
                                                   repository_metadata.version_bytes(header,8))
                    descriptions[oid]=dict(row,version=1,own_version=1,deleted=False)

                def describe(ids, *, allow_missing=False):
                    self.assertIsNotNone(ids,'The addressed read requested all descriptors')
                    self.assertTrue(allow_missing or set(ids)<=descriptions.keys())
                    return {oid:descriptions[oid] for oid in ids&descriptions.keys()}

                def read_snapshot(descriptor, version, *, with_streams, stream_names=()):
                    self.assertEqual(version,NEW)
                    oid=descriptor['id']
                    docs,body,streams=rows[oid]
                    selected={key:blob for key,blob in streams.items() if with_streams or key in stream_names}
                    encoded=snapshot(oid,docs,body,{key:native.inflate(blob) for key,blob in selected.items()},
                                     packed_streams=selected)
                    path=work/(oid+'-'+str(next(snapshot_number))+'.bin')
                    path.write_bytes(native.decode_storage(encoded))
                    return external_data.VersionIndex(FileStorage(path))

                for oid,row in resources.items():
                    with self.subTest(family=family,state=state,name=row['name']):
                        repository=mock.Mock()
                        repository.work=work/oid
                        repository.work.mkdir()
                        repository.session.platform=platform
                        repository.session.alias='fixture'
                        repository.session.version.return_value=NEW
                        repository.repository_id.return_value=REPO
                        repository.descriptions.side_effect=describe
                        repository.pinned_descriptions.return_value=nullcontext(describe)
                        repository.read_snapshot.side_effect=read_snapshot
                        repository.context_graph.side_effect=AssertionError('The addressed read requested the whole graph')
                        params=dict(object_id=oid,scoped=True)
                        view=RepositoryXMLView(repository,params)
                        result=view.read(executable)
                        self.assertEqual(result['representation']['status'],'available',result['representation'])
                        self.assertIn(language,view.snapshots)
                        self.assertLessEqual(providers,view.snapshots.keys())
                        files={file['path']:base64.b64decode(file['data']) for file in result['representation']['files']}
                        declaration=tree/row['path']
                        expected={declaration,*[path for path in declaration.with_suffix('').rglob('*') if path.is_file()]}
                        self.assertEqual(files.keys(),{path.relative_to(tree).as_posix() for path in expected})
                        for path,raw in files.items():
                            self.assertTrue(xml_compare.file_equal(path,raw,(tree/path).read_bytes()),path)
                        repository.context_graph.assert_not_called()
                        if (family,state) in (('templates','active'),('xdto','with_schema')):
                            from crs_tools.metadata import native_collections

                            body_only=work/(oid+'-declaration')
                            body_only.mkdir()
                            repository.work=body_only
                            repository.read_snapshot.reset_mock()
                            result=RepositoryXMLView(repository,dict(params,declaration_only=True)).read(executable)
                            if family=='xdto':
                                self.assertTrue(all(not call.kwargs['with_streams'] for call in
                                                    repository.read_snapshot.call_args_list))
                            self.assertEqual(result['representation']['status'],'available',result['representation'])
                            self.assertEqual([entry['path'] for entry in result['representation']['files']],[row['path']])
                            parent=row['parent_id']
                            changed=native_collections.project_members(rows[parent][1],parent,inventory[parent]['kind'],
                                platform,rows.keys()-{oid},include_extension=True)
                            with self.assertRaisesRegex(ValueError,'absent from its native parent collection'):
                                object_xml_changes.export(executable,platform,view._compiler_input(),oid,work/('rejected-'+oid),
                                                          overrides={parent:changed},current_read=True)
                        if family=='templates' and state=='inherited':
                            sources=RepositoryXMLView(repository,params,sources_only=True).sources()
                            self.assertIn(language,sources['descriptions'])


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class AddressedCfeFormTests(unittest.TestCase):
    def test_scoped_adopted_forms_keep_inherited_layout_and_registration(self):
        from crs_tools.exports import configuration_export
        from crs_tools.build import extension_preparation
        from crs_tools.repository import external_data
        from crs_tools.metadata import native_collections
        from crs_tools.metadata.forms import native_form_reader
        from crs_tools.repository import repository_metadata
        from crs_tools.changes.configuration_version import _extract_packet_storage
        from test_extension_repository_base import archive_for_cfe
        from test_repository_cache import NEW, REPO

        executable=os.environ['CRS_IBCMD_TEST_EXE']
        platform='8.5.1.1529'
        source=Path(__file__).with_name('fixtures')/'cfe_adopted_forms_plain_851.cfe'
        with tempfile.TemporaryDirectory() as temporary:
            work=Path(temporary)
            tree=work/'xml'
            with ibcmd_backend.Compiler(dict(compiler=dict(backend='ibcmd',executable=executable,base_cf=str(source)))) as compiler:
                extension_preparation.reverse_export(compiler,source,platform,tree)
            inventory=configuration_export.inventory(tree)[2]
            archive=work/'repository-version.bin'
            archive_for_cfe(source,archive,names={key:row['name'] for key,row in inventory.items()})
            rows={key:(docs,native.inflate(body),streams) for key,docs,body,streams
                  in external_data.iter_native(external_data.VersionIndex(archive.read_bytes()))}
            adopted={key:row for key,row in inventory.items()
                     if row['kind'] in ('CommonForm','Form')
                     and native_form_reader.adopted_layout(native.inflate(rows[key][2][key+'.0'])) is not None}
            self.assertCountEqual([row['kind'] for row in adopted.values()],['CommonForm','Form'])
            for oid,row in adopted.items():
                with self.subTest(kind=row['kind']):
                    def encode(key, replacement=None):
                        docs,body,streams=rows[key]
                        return snapshot(key,docs,body if replacement is None else replacement,
                                        {name:native.inflate(blob) for name,blob in streams.items()},packed_streams=streams)

                    parents=[]
                    parent=row['parent_id']
                    while parent!=native.ZERO:
                        parents.append(parent)
                        parent=native.val(rows[parent][0][0][3])
                    prior,body,streams=rows[oid]
                    description=packet_builder.description(prior[0],repository_metadata.version_bytes(prior[0],7),
                                                           repository_metadata.version_bytes(prior[0],8))
                    sources=dict(snapshots=[encode(key) for key in (oid,*parents)],descriptions={},
                                 description=dict(description,version=1,own_version=1,deleted=False),
                                 repository='fixture',repository_id=REPO,repository_version=NEW,context_unavailable=False)
                    name=row['path'].removesuffix('.xml')+'/Ext/Form.xml'
                    raw=(tree/name).read_bytes()
                    edited,count=re.subn(rb'<AutoTitle>true</AutoTitle>|(?=<AutoCommandBar)',b'<AutoTitle>false</AutoTitle>',raw,count=1)
                    self.assertEqual(count,1)
                    target=work/oid/name
                    target.parent.mkdir(parents=True)
                    target.write_bytes(edited)
                    packet=work/(oid+'.bin')
                    params=dict(sources=sources,directory=str(work/oid),object_id=oid,expected_version=1,
                                platform=platform,executable=executable,packet_output=packet)
                    with mock.patch.object(object_bootstrap.Context,'__init__',side_effect=AssertionError('Full graph requested')):
                        result=object_commit.prepare(params)
                    self.assertEqual(result['review']['changed_files'],[name])
                    storage=work/(oid+'-storage.bin')
                    with packet.open('rb') as handle:
                        _extract_packet_storage(handle,storage)
                    (key,header,packed_body,packed),=external_data.iter_native(external_data.VersionIndex(storage.read_bytes()))
                    stream=oid+'.0'
                    self.assertEqual((key,native.inflate(packed_body),set(packed)),(oid,body,{stream}))
                    self.assertEqual(native.metadata_relations(header[0][14]),native.metadata_relations(prior[0][14]))
                    self.assertEqual(native_form_reader.adopted_layout(native.inflate(packed[stream]))[1],
                                     native_form_reader.adopted_layout(native.inflate(streams[stream]))[1])
                    digest=hashlib.sha1(packed[stream]).hexdigest()
                    self.assertEqual(repository_metadata.stream_versions(header[0]),{stream:digest})
                    self.assertEqual(result['externals'],[dict(object_id=oid,name=stream,version=digest,action=1)])

                    rejected=packet.with_suffix('.rejected')
                    self.assertIn(b'BaseText',edited)
                    target.write_bytes(edited.replace(b'BaseText',b'EditedBaseText'))
                    with self.assertRaisesRegex(ValueError,'reverse export differs from whole target files'):
                        object_commit.prepare(dict(params,packet_output=rejected))
                    target.write_bytes(edited)
                    compiled=native.inflate(packed[stream])
                    inherited=native_form_reader.bundle(compiled)[9]
                    text=compiled.decode('utf-8-sig')
                    altered=text[inherited.start:inherited.end].replace('"BaseText"','"EditedBaseText"')
                    self.assertNotEqual(altered,text[inherited.start:inherited.end])
                    modified=(text[:inherited.start]+altered+text[inherited.end:]).encode('utf-8-sig')
                    with mock.patch.object(object_commit,'bootstrap_addressed_form',return_value={oid:body,stream:modified}):
                        with self.assertRaisesRegex(ValueError,'changed the inherited native layout'):
                            object_commit.prepare(dict(params,packet_output=rejected))
                    owner=parents[0]
                    owner_kind=inventory[owner]['kind']
                    no_registration=native_collections.project_members(
                        rows[owner][1],owner,owner_kind,platform,rows.keys()-{oid},include_extension=True)
                    sources['snapshots'][1]=encode(owner,no_registration)
                    with self.assertRaisesRegex(ValueError,'absent from its native parent collection'):
                        object_commit.prepare(dict(params,packet_output=rejected))
                    self.assertFalse(rejected.exists())

    def test_scoped_form_files_preserve_body_and_hash_the_packed_stream(self):
        from crs_tools.repository import external_data
        from crs_tools.repository import repository_metadata
        from crs_tools.changes.configuration_version import _extract_packet_storage

        fixture=json.loads((Path(__file__).parent/'fixtures/native_addressed_cfe_form.json').read_text(encoding='utf-8'))
        files=fixture.pop('files')
        oid=fixture['object_id']
        with tempfile.TemporaryDirectory() as temporary:
            work=Path(temporary)
            directory=work/'xml'
            for name,value in files.items():
                path=directory/name
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(base64.b64decode(value))
            packet=work/'packet.bin'
            request=dict(fixture,directory=str(directory),packet_output=str(packet),executable=os.environ['CRS_IBCMD_TEST_EXE'])
            with mock.patch.object(object_bootstrap.Context,'__init__',side_effect=AssertionError('Full graph requested')):
                result=object_commit.prepare(request)
            self.assertEqual(result['changed_ids'],[oid])
            self.assertEqual(result['source_metadata_revision'],6)
            self.assertTrue(result['version_code_resolved'])
            self.assertEqual(result['version_code'],'1.0.0.0')
            self.assertEqual(set(result['review']['changed_files']),files.keys())
            self.assertEqual(len(result['externals']),1)

            _,source,source_body,_=next(
                row for encoded in fixture['sources']['snapshots']
                for row in external_data.iter_native(native.decode_storage(encoded),partial_externals=True) if row[0]==oid)
            storage=work/'storage.bin'
            with packet.open('rb') as handle:
                _extract_packet_storage(handle,storage)
            (key,header,body,streams),=external_data.iter_native(external_data.VersionIndex(storage.read_bytes()))
            self.assertEqual((key,body),(oid,source_body))
            stream=oid+'.0'
            self.assertEqual(set(streams),{stream})
            digest=hashlib.sha1(streams[stream]).hexdigest()
            self.assertEqual(repository_metadata.stream_versions(header[0]),{stream:digest})
            self.assertEqual(result['externals'],[dict(object_id=oid,name=stream,version=digest,action=1)])
            for slot in (1,2,3,4,9,10,12,13,14,15,16):
                self.assertEqual(native.render(header[0][slot]),native.render(source[0][slot]))

            rejected=work/'rejected.bin'
            def preserve_source(request,work,root,root_body,route,stream,saved,before,original,target):
                return before
            with mock.patch.object(object_commit,'bootstrap_addressed_form',side_effect=preserve_source):
                with self.assertRaisesRegex(ValueError,'reverse export differs from whole target files'):
                    object_commit.prepare(dict(request,packet_output=str(rejected)))
            self.assertFalse(rejected.exists())

    def test_descriptor_revision_six_checks_the_last_four_bytes(self):
        from crs_tools.repository import repository_metadata

        fixture=json.loads((Path(__file__).parent/'fixtures/native_addressed_cfe_form.json').read_text(encoding='utf-8'))
        description=fixture['sources']['description']
        _,saved,_,_=addressed_content.source(fixture,complete=False)
        expected=description['local']
        self.assertEqual(repository_metadata.version_bytes(saved[0],8).hex(),expected)
        description['local']=expected[:32]+('ffffffff' if expected.endswith('00000000') else '00000000')
        with self.assertRaisesRegex(ValueError,'local version differs from snapshot'):
            addressed_content.source(fixture,complete=False)

    def test_scoped_module_only_matches_preparation_with_original_layout(self):
        from crs_tools.agent import objects as agent_object
        from crs_tools.repository import external_data
        from crs_tools.changes.configuration_version import _extract_packet_storage

        fixture=json.loads((Path(__file__).parent/'fixtures/native_addressed_cfe_form.json').read_text(encoding='utf-8'))
        files=fixture['files']
        oid=fixture['object_id']
        executable=os.environ['CRS_IBCMD_TEST_EXE']
        sources=fixture['sources']
        version=sources['repository_version']
        snapshot,source_body=next((encoded,row[2]) for encoded in sources['snapshots']
            for row in external_data.iter_native(native.decode_storage(encoded),partial_externals=True) if row[0]==oid)
        probe=dict(snapshots={oid:snapshot},repository_version_after=version,platform=fixture['platform'],**{
            field:sources[field] for field in ('repository_version','repository_id','repository')})
        scoped=dict(object_id=oid,format='xml',scoped=True,context_names=[])

        def reader(params):
            if params==dict(snapshot_ids=[oid],streams=[],include_context=False):return probe
            self.assertEqual(params,scoped,'Scoped form preparation requested the full graph')
            return sources

        def checker(key):
            self.assertEqual(key,oid)
            return {field:sources[field] for field in ('repository_id','repository_version','description')}

        config=dict(platform=fixture['platform'],ibcmd=executable,url='tcp://127.0.0.1:1/fixture')
        module,=(name for name in files if name.endswith('.bsl'))
        layout,=(name for name in files if name.endswith('.xml'))
        with tempfile.TemporaryDirectory() as temporary:
            work=Path(temporary)
            original=object_xml_changes.export(Path(executable),fixture['platform'],sources,oid,work/'original',verify_form_owner=True)
            packets=[]
            working=work/'xml'
            path=working/module
            path.parent.mkdir(parents=True)
            path.write_bytes(base64.b64decode(files[module]))
            params=dict(object_id=oid,expected_version=fixture['expected_version'],directory=str(working))
            for name,include_layout in (('module-only',False),('module-and-layout',True)):
                if include_layout:(working/layout).write_bytes(original[layout])
                output=work/name
                output.mkdir()
                result=agent_object.prepare(dict(params,output_directory=str(output)),config,reader,checker)
                self.assertEqual(result['plan']['changed_files'],[module])
                packet=commit_artifacts.artifact(output)['packet']
                self.assertEqual(packet['changed_ids'],[oid])
                storage=work/(name+'.bin')
                with (output/'packet.bin').open('rb') as handle:
                    _extract_packet_storage(handle,storage)
                (key,_,body,streams),=external_data.iter_native(external_data.VersionIndex(storage.read_bytes()))
                self.assertEqual((key,body,set(streams)),(oid,source_body,{oid+'.0'}))
                digest=hashlib.sha1(streams[oid+'.0']).hexdigest()
                self.assertEqual(packet['externals'],[dict(object_id=oid,name=oid+'.0',version=digest,action=1)])
                packets.append(streams)
            self.assertEqual(packets[0],packets[1])

            (working/layout).unlink()
            foreign=working/'CommonForms/Other/Ext/Form/Module.bsl'
            foreign.parent.mkdir(parents=True)
            path.rename(foreign)
            output=work/'rejected'
            output.mkdir()
            with self.assertRaisesRegex(ValueError,'do not belong to the selected managed form'):
                agent_object.prepare(dict(params,output_directory=str(output)),config,reader,checker)
            self.assertFalse(any(output.iterdir()))


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'),'Real compiler not selected')
class ObjectCommitTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.work=Path(self.temp.name)
        self.fixture=json.loads((Path(__file__).parent/'fixtures/partial_packet_native.json').read_text())
        self.objects=metadata_context.context_objects(self.fixture['context'])
        self.oid=next(key for key,row in self.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('CommonForm'))
        self.set_source(self.oid)

    def set_source(self,oid):
        self.oid=oid;m=self.objects[oid][0]
        snapshots=dict(self.fixture['snapshots'])
        # The saved catalog capture intentionally contains its body only.
        # Hydrate this addressed test from the saved native source CF, not
        # by reading any repository or assuming absent modules are empty.
        cf=self.work/'source.cf';cf.write_bytes(base64.b64decode(self.fixture['source_cf']))
        image=cf_records.read_cf(cf)
        versions={native.val(value) for value in m[11][1::2]}
        snapshots[oid]=snapshot(oid,copy.deepcopy(self.objects[oid]),image[oid],{key:image[key] for key in versions})
        parent=native.val(m[3])
        while parent!=native.ZERO:
            if parent not in snapshots:snapshots[parent]=snapshot(parent,copy.deepcopy(self.objects[parent]),image[parent],{})
            parent=native.val(self.objects[parent][0][3])
        descriptions={key:dict(class_id=native.val(row[0][2]),parent_id=native.val(row[0][3]),name=native.val(row[0][9])) for key,row in self.objects.items()}
        self.sources=dict(snapshots=list(snapshots.values()),context_unavailable=False,descriptions=descriptions,repository='fixture',
            repository_id=self.fixture['repository_id'],repository_version=self.fixture['repository_version'],
            description=dict(id=oid,class_id=native.val(m[2]),parent_id=native.val(m[3]),name=native.val(m[9]),version=int(native.val(m[5])),deleted=False))
        executable=Path(os.environ['CRS_IBCMD_TEST_EXE'])
        self.original=object_xml_changes.export(executable,self.fixture['platform'],self.sources,oid,self.work/('source-'+oid),verify_form_owner=True)
        self.directory=self.work/('target-'+oid);self.directory.mkdir()
        for name,raw in self.original.items():
            path=self.directory/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        self.request=dict(object_id=oid,expected_version=int(native.val(m[5])),platform=self.fixture['platform'],sources=self.sources,
            executable=str(executable),directory=str(self.directory))

    def test_noop_has_no_packet(self):
        result=object_commit.prepare(self.request);self.assertFalse(result['has_changes']);self.assertNotIn('data',result)

    def test_form_layout_change_uses_only_selected_fragment_records(self):
        name=next(name for name in self.original if name.endswith('/Ext/Form.xml'))
        raw=self.original[name].decode('utf-8-sig');(self.directory/name).write_text(raw.replace('<AutoCommandBar','<AutoTitle>false</AutoTitle><AutoCommandBar'),encoding='utf-8')
        result=object_commit.prepare(self.request)
        self.assertTrue(result['has_changes']);self.assertEqual(result['changed_ids'],[self.oid]);self.assertEqual(result['review']['changed_files'],[name])
        self.assertEqual([row['name'] for row in result['externals'] if row['action']==1],[self.oid+'.0'])

    def test_module_can_be_added_to_existing_form_without_configuration_cf(self):
        name=next(name for name in self.original if name.endswith('/Ext/Form.xml'))
        module=str(Path(name).with_suffix('')/'Module.bsl').replace('\\','/')
        path=self.directory/module;path.parent.mkdir(parents=True);path.write_bytes(b'// addressed form module\r\n')
        result=object_commit.prepare(self.request)
        self.assertTrue(result['has_changes']);self.assertEqual(result['review']['changed_files'],[module])

    def test_catalog_metadata_change_uses_same_object_entry(self):
        oid=next(key for key,row in self.objects.items() if native.val(row[0][2])==metadata_identifiers.class_id('Catalog'))
        self.set_source(oid)
        name=next(name for name in self.original if name.endswith('.xml') and '/Ext/' not in name)
        raw=self.original[name].decode('utf-8-sig')
        raw,count=re.subn(r'<((?:\w+:)?Comment)\s*/>',lambda m:'<'+m[1]+'>Addressed metadata</'+m[1]+'>',raw,count=1)
        self.assertEqual(count,1);(self.directory/name).write_text(raw,encoding='utf-8')
        result=object_commit.prepare(self.request);self.assertEqual(result['changed_ids'],[oid])

    def test_stale_version_is_rejected_before_compiler(self):
        with self.assertRaisesRegex(ValueError,'version changed'):object_commit.prepare(dict(self.request,expected_version=999))

    def test_original_and_local_descriptor_crc_bytes_are_preserved(self):
        m=self.objects[self.oid][0]
        import uuid
        self.sources['description'].update(original=uuid.UUID(native.val(m[7])).bytes_le.hex()+'11223344',local=uuid.UUID(native.val(m[8])).bytes_le.hex()+'aabbccdd')
        name=next(name for name in self.original if name.endswith('/Ext/Form.xml'))
        (self.directory/name).write_bytes(self.original[name].replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar'))
        result=object_commit.prepare(self.request)
        self.assertEqual(result['source_descriptions'][0]['original'],self.sources['description']['original'])
        self.assertEqual(result['source_descriptions'][0]['local'],self.sources['description']['local'])

    def test_form_and_module_can_change_together_and_packet_has_one_payload(self):
        name=next(name for name in self.original if name.endswith('/Ext/Form.xml'))
        raw=self.original[name].decode('utf-8-sig');(self.directory/name).write_text(raw.replace('<AutoCommandBar','<AutoTitle>false</AutoTitle><AutoCommandBar'),encoding='utf-8')
        module=str(Path(name).with_suffix('')/'Module.bsl').replace('\\','/')
        path=self.directory/module;path.parent.mkdir(parents=True);path.write_bytes(b'// new module\r\n')
        with mock.patch.object(packet_builder,'assemble',wraps=packet_builder.assemble) as assemble:
            result=object_commit.prepare(self.request)
        assemble.assert_called_once();record=assemble.call_args[0][1][0]
        self.assertEqual(len(record.externals),1)
        self.assertEqual(set(result['review']['changed_files']),{name,module})

    def test_scoped_form_donor_uses_the_repository_registration_and_stream(self):
        import uuid
        from crs_tools.agent import objects as agent_object
        from crs_tools.repository import external_data
        from crs_tools.metadata.forms import native_form_reader
        from crs_tools.changes.configuration_version import _extract_packet_storage

        layout=next(name for name in self.original if name.endswith('/Ext/Form.xml'))
        module=layout.removesuffix('.xml')+'/Module.bsl'
        (self.directory/layout).write_bytes(self.original[layout].replace(
            b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar',1))
        (self.directory/module).parent.mkdir(exist_ok=True)
        (self.directory/module).write_bytes(b'// scoped form donor\r\n')
        compiled_packet=self.work/'compiled.bin'
        object_commit.prepare(dict(self.request,packet_output=str(compiled_packet)))
        storage=self.work/'storage.bin'
        with compiled_packet.open('rb') as handle:
            _extract_packet_storage(handle,storage)
        (oid,_,source_body,streams),=external_data.iter_native(external_data.VersionIndex(storage.read_bytes()))
        self.assertEqual(oid,self.oid)
        stream=self.oid+'.0'
        foreign_root=native.text_bytes([[native.atom(2),native.atom(str(uuid.uuid4()))]])
        donor=self.work/'donor.cf'
        cf_records.replace_records(self.work/'source.cf',donor,{'root':foreign_root,stream:native.inflate(streams[stream])})
        declaration=layout.removesuffix('/Ext/Form.xml')+'.xml'
        (self.directory/declaration).unlink()
        request=dict(self.request,form_cf=str(donor),_scoped_form_donor=True)
        with mock.patch.object(object_bootstrap.Context,'__init__',side_effect=AssertionError('Full graph requested')):
            result=object_commit.prepare(request)
        self.assertEqual(result['changed_ids'],[self.oid])
        self.assertEqual(result['requested'][0]['id'],self.oid)
        self.assertEqual(result['review']['supplied_form_records'],[stream])
        self.assertEqual(set(result['review']['changed_files']),{layout,module})
        self.assertEqual(result['verification'][0]['body_sha256'],hashlib.sha256(native.inflate(source_body)).hexdigest())
        self.assertEqual([row['name'] for row in result['externals'] if row['action']==1],[stream])

        def reader(params):
            self.assertEqual(params,dict(object_id=self.oid,format='xml',scoped=True,context_names=[],
                                         managed_form_stream_only=True))
            return self.sources

        def checker(key):
            self.assertEqual(key,self.oid)
            return {field:self.sources[field] for field in ('repository_id','repository_version','description')}

        output=self.work/'published'
        output.mkdir()
        params=dict(object_id=self.oid,expected_version=request['expected_version'],directory=str(self.directory),
                    form_cf=str(donor),output_directory=str(output))
        config=dict(platform=request['platform'],ibcmd=request['executable'],url='tcp://127.0.0.1:1/fixture')
        published=agent_object.prepare(params,config,reader,checker)
        artifact=commit_artifacts.artifact(output)
        self.assertEqual(artifact['packet']['changed_ids'],[self.oid])
        self.assertEqual(published['plan']['supplied_form_records'],[stream])
        self.assertFalse(published['captured'] or published['committed'])

        from crs_tools.metadata import native_collections
        parent=self.sources['description']['parent_id']
        body=cf_records.read_records(donor,{parent})[parent]
        registration=native_collections.project_members(body,parent,'Configuration',self.fixture['platform'],set())
        wrong=self.work/'wrong-parent.cf'
        cf_records.replace_records(donor,wrong,{parent:registration})
        with self.assertRaisesRegex(ValueError,'did not register the existing form'):
            object_commit.prepare(dict(request,form_cf=str(wrong)))

        def changed_stream(edit,name,error):
            body=native_form_reader.bundle(native.inflate(streams[stream]))
            edit(body)
            bad=self.work/name
            cf_records.replace_records(donor,bad,{stream:native.text_bytes([body])})
            with self.assertRaisesRegex(ValueError,error):
                object_commit.prepare(dict(request,form_cf=str(bad)))

        changed_stream(lambda body:body.append(native.atom(0)),'service.cf','changed native service fields')
        changed_stream(lambda body:body[1].append(native.atom(uuid.uuid4())),'link.cf','changed native metadata dependencies')

    def test_extra_file_and_standalone_form_without_context_are_rejected(self):
        extra=self.directory/'Configuration.xml';extra.write_bytes(b'<MetaDataObject/>')
        with self.assertRaisesRegex(ValueError,'whole selected object'):object_commit.prepare(self.request)
        extra.unlink();definition=next(name for name in self.original if name.endswith('.xml') and '/Ext/' not in name)
        (self.directory/definition).unlink()
        with self.assertRaises(bootstrap_context.ContextRequired):object_commit.prepare(self.request)

    def test_lost_layout_edit_requires_fallback_context(self):
        name=next(name for name in self.original if name.endswith('/Ext/Form.xml'))
        raw=self.original[name].decode('utf-8-sig');(self.directory/name).write_text(raw.replace('<AutoCommandBar','<AutoTitle>false</AutoTitle><AutoCommandBar'),encoding='utf-8')
        def ignored(request,platform,oid,source_objects,before,*args):
            return before
        with mock.patch.object(addressed_content,'overlay',side_effect=ignored) as overlay:
            with self.assertRaises(bootstrap_context.ContextRequired):object_commit.prepare(self.request)
        overlay.assert_called_once()

    def test_source_owner_child_map_must_prove_form_owner(self):
        parent=native.val(self.objects[self.oid][0][3]);sources=copy.deepcopy(self.sources)
        sources['snapshots']=[encoded for encoded in sources['snapshots']
                              if native.val(native.Parser(native.read_record(native.decode_storage(encoded),12)[0].decode('utf-8-sig')).documents()[0][1])!=parent]
        with self.assertRaises(ValueError):object_commit.prepare(dict(self.request,sources=sources))

    def test_current_packet_can_be_sealed_for_common_plan_and_commit(self):
        name=next(name for name in self.original if name.endswith('/Ext/Form.xml'))
        (self.directory/name).write_bytes(self.original[name].replace(b'<AutoCommandBar',b'<AutoTitle>false</AutoTitle><AutoCommandBar'))
        result=object_commit.prepare(self.request);output=self.work/'prepared';output.mkdir();(output/'packet.bin').write_bytes(base64.b64decode(result['data']))
        fields=('repository_version','repository','platform','version_code','version_code_resolved','changed_ids','new_ids','removed_ids','descriptions','requested','externals','verification')
        saved=commit_artifacts.save(dict(directory=str(output),binding=dict(url='tcp://127.0.0.1:1/fixture',repository='fixture',platform=self.fixture['platform'],repository_id=self.fixture['repository_id']),
            packet={key:result[key] for key in fields},sources=result['source_descriptions']))
        self.assertTrue(saved['prepared_sha256'])

    def test_root_context_does_not_require_root_external_payloads(self):
        from crs_tools.repository import external_data
        parent=native.val(self.objects[self.oid][0][3])
        encoded=self.fixture['snapshots'][parent]
        row=external_data.extract_many(native.decode_storage(encoded),{parent},partial_externals=True)[parent]
        self.assertEqual(row['externals'],[]);self.assertGreater(int(native.val(self.objects[parent][0][11][0])),0)
        name=next(name for name in self.original if name.endswith('/Ext/Form.xml'))
        raw=self.original[name].decode('utf-8-sig');(self.directory/name).write_text(raw.replace('<AutoCommandBar','<AutoTitle>false</AutoTitle><AutoCommandBar'),encoding='utf-8')
        result=object_commit.prepare(self.request);self.assertEqual(result['changed_ids'],[self.oid])


if __name__=='__main__':unittest.main()
