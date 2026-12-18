"""Verify native content bindings from a revision-6 repository archive."""
import base64
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree
import zlib

from test_extension_preparation import ROOT, MODULE, build
from test_repository_cache import NEW, REPO, context, docs, joined_snapshots, snapshot
from crs_tools.formats import cf_container
from crs_tools.changes import extension_image
from crs_tools.changes import extension_commit
from crs_tools.changes import extension_properties
from crs_tools.changes import extension_repository_base
from crs_tools.build import extension_refresh
from crs_tools.repository import external_data
from crs_tools.formats import cf_records
from crs_tools.repository import metadata_context
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import metadata_structure
from crs_tools.metadata import native_commands
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_reader
from crs_tools.formats.native_storage_file import FileStorage
from crs_tools.metadata import native_streams
from crs_tools.repository import repository_metadata


MODULE_OWNER=MODULE.split('.')[0]
ROOT_BODY=f'{{2,{{{ROOT}}},7}}'.encode()
LOCAL='11'*16+'ff'*4
ORIGINAL='22'*16+'aa'*4


def versioned(oid,parent,streams=None):
    row=docs(oid,parent)
    m=row[0]
    m[0]=native.atom(6)
    m[7]=native.atom(base64.b64encode(bytes.fromhex(ORIGINAL)).decode())
    m[8]=native.atom(base64.b64encode(bytes.fromhex(LOCAL)).decode())
    values=[]
    for key,payload in (streams or {}).items():
        stamp=hashlib.sha1(native.compress(payload)).digest()
        values.extend((native.atom(key,True),native.atom(base64.b64encode(stamp).decode())))
    m[11]=[native.atom(len(values)//2),*values]
    return row


def archive_for_cfe(source, destination, *, kinds=None, names=None, incoming=None, positions=None):
    """Make revision-6 descriptors over the actual CFE records for the CLI fixture."""
    manifest=[native.atom(0),native.atom(0)]
    payloads=[]
    image=extension_image.read(source)
    with Path(source).open('rb') as handle:
        offset=cf_records.primary_container_offset(handle)
        container=cf_container.detect_format(handle,offset)
        container.read(handle,offset)

        def packed(name):
            return b''.join(container.files[name].data)

        root=image.manifest.root_id
        classes={root:(metadata_identifiers.class_id('Configuration'),native.ZERO,0)}
        groups={}
        pending=[root]
        labels=metadata_identifiers.class_labels()
        while pending:
            owner=pending.pop()
            body=native.Parser(native.inflate(packed(owner)).decode('utf-8-sig')).documents()
            kind=native_streams.family(labels[classes[owner][0]])
            groups[owner]=native_object_reader.stored_collections(body,kind)
            for cls,children in groups[owner].items():
                for position,oid in enumerate(children):
                    if oid in classes:raise ValueError('Duplicate fixture child identity')
                    classes[oid]=cls,owner,position
                    pending.append(oid)
        def service_path(key):
            if not names or key == root or key not in classes:
                return ''
            cls, parent, _ = classes[key]
            return service_path(parent) + cls + '.' + names.get(key, 'Object')

        for key in image.records:
            if '.' in key:
                continue
            packed_body=packed(key)
            cls=metadata_identifiers.class_id(kinds[key]) if kinds and key in kinds else classes.get(key,(None,))[0]
            kind=labels.get(cls)
            command_streams=set()
            if kind in extension_properties.COMMAND_DATA_OWNERS:
                document=native.Parser(native.inflate(packed_body).decode('utf-8-sig')).documents()[0]
                layout=extension_properties.data_layout(kind,'8.5.1.1529')
                command_streams=set(native_commands.streams(document,layout).values())
            owned={name:packed(name) for name in image.records if name.startswith(key+'.') or name in command_streams}
            parent=classes[key][1] if key in classes else root
            docs=versioned(key,parent,{name:native.inflate(blob) for name,blob in owned.items()})
            if key in classes:
                cls,_,index=classes[key]
                docs[0][2],docs[0][10]=native.atom(cls),native.atom((positions or {}).get(key,index))
            children=groups.get(key,{})
            docs[0][12]=metadata_context.children_row(children)
            parents={parent:1,**{child:1 for group in children.values() for child in group}} if key!=root else {}
            relations={**parents,**(incoming or {}).get(key,{})}
            if relations:
                docs[0][14]=[native.atom(len(relations)),*(native.atom(oid) for oid in relations),
                             *(native.atom(flag) for flag in relations.values())]
            if kinds and key in kinds:
                docs[0][2]=native.atom(metadata_identifiers.class_id(kinds[key]))
            kind=labels[native.val(docs[0][2])]
            if kind=='Language':
                for slot in (7,8):
                    stamp=hashlib.sha1(f'{key}:{slot}'.encode('ascii')).digest()
                    docs[0][slot]=native.atom(base64.b64encode(stamp).decode('ascii'))
            if kind in extension_properties.DATA_OWNERS|{'Enum'}:
                from crs_tools.metadata import native_features
                documents=native.Parser(native.inflate(packed_body).decode('utf-8-sig')).documents()
                if kind in extension_properties.DOCUMENT_DATA_OWNERS:
                    _,_,values=native_object_reader.document_collection_rows(documents,key,metadata_structure.xml_name(kind))
                else:
                    values=native_features.features(documents[0],extension_properties.data_layout(kind,'8.5.1.1529'))
                docs[0][13]=[native.atom(len(values)),*(native.atom(value) for value in values)]
            if names and key in names:
                docs[0][9]=native.atom(names[key],True)
            docs[0][15]=native.atom(service_path(key), True)
            metadata=native.text_bytes(docs)
            payloads.extend((metadata,packed_body))
            manifest.extend((native.atom(key),native.atom(hashlib.sha1(metadata).hexdigest(),True),
                             native.atom(hashlib.sha1(packed_body).hexdigest(),True),native.atom(len(owned))))
            for name,blob in owned.items():
                manifest.extend((native.atom(name,True),native.atom(hashlib.sha1(blob).hexdigest(),True)))
                payloads.append(blob)
            manifest[1]=native.atom(int(native.val(manifest[1]))+1)
    destination.write_bytes(native.storage(payloads,native.text_bytes([manifest])))


@unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Set CRS_IBCMD_TEST_EXE to ibcmd-rs')
class ResourcePreparationTests(unittest.TestCase):
    def test_equivalent_archive_cannot_replace_the_original_during_template_adoption(self):
        from crs_tools.build import extension_preparation as preparation
        from crs_tools.build import ibcmd_backend

        fixtures = Path(__file__).with_name('fixtures')
        source = fixtures / 'cfe_adopted_templates_base_851.cfe'
        target = fixtures / 'cfe_adopted_picture_named_851.cfe'
        platform = '8.5.1.1529'
        exe = os.environ['CRS_IBCMD_TEST_EXE']
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            archive, working, output = folder / 'version.bin', folder / 'xml', folder / 'result.cfe'
            options = dict(backend='ibcmd', executable=exe, base_cf=str(target))
            with ibcmd_backend.Compiler(dict(compiler=options)) as compiler:
                preparation.reverse_export(compiler, target, platform, working)
            archive_for_cfe(source, archive)
            initial = archive.read_bytes()
            scoped = preparation.extension_scoped_records
            compile_templates = scoped.compile_new_adopted_templates

            def replace_archive(*args, **kwargs):
                donor = compile_templates(*args, **kwargs)
                image = extension_image.read(source)
                archive_for_cfe(source, archive, names={image.manifest.root_id: 'OtherSource'})
                self.assertNotEqual(initial, archive.read_bytes())
                # This archive passes a fresh content binding despite the new descriptor.
                extension_repository_base.bind(image, archive, source=source)
                return donor

            request = dict(base_cfe=str(source), base_version_storage=str(archive), directory=str(working),
                           output_cfe=str(output), executable=exe, platform=platform)
            with patch.object(scoped, 'compile_new_adopted_templates', side_effect=replace_archive):
                with self.assertRaisesRegex(ValueError, 'archive changed during preparation'):
                    preparation.prepare(request)
            self.assertFalse(output.exists())


class ExtensionRefreshTests(unittest.TestCase):
    def test_retained_split_modes_only_allowed_for_designer_verified_export(self):
        source=Path(__file__).with_name('fixtures')/'cfe_adopted_report_processor_modules_8327.cfe'
        image=extension_image.read(source)
        root=image.manifest.root_id
        platform='8.3.27.1936'
        with extension_image.open_records(source,image) as records:
            docs=extension_image.validate_root(records[root],root)
        from crs_tools.metadata import native_configuration_reader
        props=native_configuration_reader.reference_properties(docs,root,platform,include_extension=True)
        props[26],props[43]=native.atom(80312),native.atom(80324)
        with self.assertRaisesRegex(ValueError,'compatibility fields disagree'):
            extension_image.root_storage_format(docs,root,platform)
        self.assertEqual(extension_image.root_storage_format(docs,root,platform,designer_export=True),80324)

    def test_large_packed_members_are_verified_in_blocks_with_explicit_limits(self):
        from crs_tools.runtime import resource_limits
        raw = b'x' * (17 * 1024 * 1024)
        member = native.compress(raw)
        owners = {'large': (ROOT, hashlib.sha1(member).hexdigest())}
        packed, decoded, checks = extension_refresh.prepare_members({'large': lambda: member}, owners)
        self.assertEqual(packed['large'].load('large'), member)
        self.assertEqual(decoded['large'].size, len(raw))
        self.assertEqual(decoded['large'].sha256, hashlib.sha256(raw).hexdigest())
        self.assertEqual(checks['large'].hex(), owners['large'][1])
        with resource_limits.scope(dict(record_bytes=1024 * 1024)):
            with self.assertRaisesRegex(ValueError, 'oversized'):
                extension_refresh.prepare_members({'large': lambda: member}, owners)
        with self.assertRaisesRegex(ValueError, 'SHA-1'):
            extension_refresh.prepare_members({'large': lambda: member}, {'large': (ROOT, '00'*20)})

    def test_reads_all_target_bodies_and_only_the_changed_stream(self):
        source=Path(__file__).with_name('fixtures')/'cfe_adopted_forms_typed_851.cfe'
        original=extension_image.read(source)
        platform='8.5.1.1529'
        with TemporaryDirectory() as folder:
            cache=Path(folder)/'archive.bin'
            archive_for_cfe(source,cache)
            index=external_data.VersionIndex(FileStorage(cache))
            headers, bodies, streams, owners={},{},{},{}
            for oid,(_,(_,metadata,body,external)) in index.entries.items():
                headers[oid]=repository_metadata.documents(index.payloads[metadata],oid)
                bodies[oid]=native.inflate(index.payloads[body])
                for name,key in external.items():
                    streams[name]=index.payloads[key]
                    owners[name]=oid
            changed,kept,*_=streams
            streams[changed]=native.compress(native.inflate(streams[changed])+b'\r\n')
            bodies[owners[kept]]+=b'\r\n'
            for oid,header in headers.items():
                values=[value for name,packed in streams.items() if owners[name]==oid for value in (
                    native.atom(name,True),native.atom(base64.b64encode(hashlib.sha1(packed).digest()).decode()))]
                header[0][11]=[native.atom(len(values)//2),*values]
            headers[owners[kept]][0][8]=native.atom(base64.b64encode(bytes.fromhex('44'*20)).decode())
            requests=[]

            def receive(descriptions,version,fetch,work):
                self.assertEqual(set(descriptions),set(headers))
                self.assertEqual(version,NEW)
                self.assertEqual({row['object_id'] for row in fetch},set(headers))
                requests.extend(item['name'] for row in fetch for item in row['streams'])
                return {row['object_id']:reply(row) for row in fetch}

            def reply(row):
                oid=row['object_id']
                selected={item['name']:streams[item['name']] for item in row['streams']}
                raw=snapshot(oid,headers[oid],bodies[oid],{key:native.inflate(blob) for key,blob in selected.items()},
                             packed_streams=selected)
                return external_data.VersionIndex(base64.b64decode(raw))

            repo=SimpleNamespace(session=SimpleNamespace(platform=platform,version=lambda:NEW),
                                 context_graph=lambda version:context(headers),repository_id=lambda:REPO,
                                 cache_snapshots=receive,check_version=Mock())
            output=Path(folder)/'refreshed.cfe'
            result=extension_refresh.refresh(repo,source,output,source_archive=cache)
            self.assertEqual(result['fetched_streams'],[changed])
            self.assertEqual(requests,[changed])
            self.assertEqual(set(result['reused_streams']),streams.keys()-{changed})
            self.assertEqual(result['fetched_bodies'],len(bodies))
            repo.check_version.assert_called_once_with(NEW)
            actual=extension_image.read(output)
            self.assertEqual(actual.manifest.identity,original.manifest.identity)
            with extension_image.open_records(output,actual) as records:
                self.assertEqual({name:records[name] for name in bodies},bodies)
                self.assertEqual({name:records.packed(name) for name in streams},streams)

            fresh=Path(folder)/'fresh.cfe'
            requests.clear()
            repo.version_storage=Mock(return_value=cache)
            extension_refresh.refresh(repo,None,fresh,expected=dict(repository_id=REPO,repository_version=NEW))
            fresh_image=extension_image.read(fresh)
            repo.version_storage.assert_called_once_with(NEW)
            self.assertFalse(requests)
            self.assertIsNone(fresh_image.manifest.descriptor)
            binding=dict(repository_id=REPO,repository_version=NEW,platform=platform)
            compiler=Path(folder)/'compile.cfe'
            with self.assertRaisesRegex(ValueError,'another configuration root'):
                extension_refresh.from_archive(repo,compiler,binding,cache,expected_root=NEW,compiler_scope=True)
            self.assertFalse(compiler.exists())
            extension_refresh.from_archive(repo,compiler,binding,cache,
                expected_root=original.manifest.root_id,compiler_scope=True)
            compiler_image=extension_image.read(compiler)
            with compiler.open('rb') as handle:
                raw=extension_image.decoded(extension_image.container_at(handle).files[extension_image.MANIFEST])
            self.assertIn(('{2,'+original.manifest.root_id+',}').encode(),raw)
            self.assertEqual(compiler_image.records,original.records)
            repo.version_storage.assert_called_once_with(NEW)
            self.assertEqual(fresh_image.records,original.records)
            from crs_tools.workspace import environment_export
            proof=environment_export.verify_extension(fresh,fresh_image,source)
            self.assertEqual(proof['records'],len(original.records))
            with self.assertRaisesRegex(ValueError,'changed native'):
                environment_export.verify_extension(fresh,fresh_image,output)
            with self.assertRaisesRegex(ValueError,'changed after'):
                extension_refresh.refresh(repo,None,Path(folder)/'conflict.cfe',
                    expected=dict(repository_id=REPO,repository_version='different'))

            stale=Path(folder)/'stale.cfe'
            repo.check_version.side_effect=ValueError('Repository changed')
            with self.assertRaisesRegex(ValueError,'Repository changed'):
                extension_refresh.refresh(repo,source,stale)
            self.assertFalse(stale.exists())

            wrong=Path(folder)/'wrong-format.cfe'
            with source.open('rb') as raw:
                template=extension_image.decoded(extension_image.container_at(raw).files[extension_image.MANIFEST])
            template=extension_image.manifest_with_features(template, original.manifest.storage_format+1, ())
            cf_records.replace_records(source,wrong,{extension_image.MANIFEST:template},
                                          required={extension_image.MANIFEST})
            with self.assertRaisesRegex(ValueError,'storage format differs'):
                extension_refresh.refresh(repo,wrong,stale)
            self.assertFalse(stale.exists())


class ExtensionRepositoryBaseTests(unittest.TestCase):
    def setUp(self):
        scratch=TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder=Path(scratch.name)
        self.source=self.folder/'source.cfe'
        self.archive=self.folder/'version.bin'
        root=versioned(ROOT,native.ZERO)
        module=versioned(MODULE_OWNER,ROOT,{MODULE:b'Module'})
        encoded=joined_snapshots([snapshot(ROOT,root,ROOT_BODY),
                                  snapshot(MODULE_OWNER,module,b'owner',{MODULE:b'Module'})])
        self.archive.write_bytes(base64.b64decode(encoded))
        self.rows={ROOT:root,MODULE_OWNER:module}
        build(self.source,**{MODULE_OWNER:b'owner',MODULE:b'Module'})

    def test_generated_donor_keeps_the_original_cfe_and_target(self):
        from crs_tools.build import extension_preparation as preparation
        from crs_tools.formats import xml_namespaces

        working = self.folder / 'xml'
        working.mkdir()
        target = working / 'Configuration.xml'
        xml = (f'<MetaDataObject xmlns="{xml_namespaces.MD}"><Configuration uuid="{ROOT}">'
               '<Properties><Name>Lab</Name></Properties><ChildObjects/></Configuration></MetaDataObject>')
        donor = self.folder / 'resource.cfe'
        donor.write_bytes(self.source.read_bytes())
        output = self.folder / 'result.cfe'
        request = dict(base_cfe=self.source, base_version_storage=self.archive, directory=working,
                       executable='unused', platform='8.5.1.1529', output_cfe=output)
        scoped = preparation.extension_scoped_records
        template = ElementTree.fromstring('<Template uuid="00000000-0000-4000-8000-000000000004"/>')

        def produce(*args):
            if change == 'xml':
                target.write_text(xml.replace('Lab', 'New'), encoding='utf8')
            elif change == 'source':
                stamp = self.source.stat()
                content = self.source.read_bytes()
                self.source.write_bytes(bytes([content[0] ^ 1]) + content[1:])
                os.utime(self.source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                self.assertEqual(extension_image.stamp(stamp), extension_image.stamp(self.source.stat()))
            return donor

        for change, message in (('unchanged', 'entered donor export'), ('xml', 'Extension XML changed'),
                                ('source', 'Source CFE changed')):
            with self.subTest(change=change):
                target.write_text(xml, encoding='utf8')
                with patch.object(scoped, 'adopted_template_declarations', return_value=[('path', [template])]), \
                     patch.object(scoped, 'compile_new_adopted_templates', side_effect=produce), \
                     patch.object(preparation.ibcmd_backend, 'Compiler'), \
                     patch.object(preparation.extension_identity_projection, 'candidates', return_value=(set(), set())), \
                     patch.object(extension_image, 'read', wraps=extension_image.read) as read, \
                     patch.object(extension_repository_base, 'bind', wraps=extension_repository_base.bind) as bind, \
                     patch.object(preparation, 'reverse_export', side_effect=ValueError('entered donor export')) as export:
                    with self.assertRaisesRegex(ValueError, message):
                        preparation.prepare(request)
                self.assertEqual(export.call_count, int(change == 'unchanged'))
                read.assert_called_once_with(self.source)
                bind.assert_called_once()
                self.assertFalse(output.exists())

    def test_full_archive_binds_stream_owner_and_source_tokens(self):
        bound=extension_repository_base.bind(extension_image.read(self.source),self.archive)
        report=bound.report(dict(changed=[MODULE],removed=[]))
        self.assertEqual(report['root_id'],ROOT)
        self.assertEqual(report['affected_records'][MODULE],dict(
            object_id=MODULE_OWNER,class_id=native.val(self.rows[MODULE_OWNER][0][2]),parent_id=ROOT,
            owner_id=native.ZERO,original=ORIGINAL,local=LOCAL,version_number=1,self_version_number=1,
            stream_version=hashlib.sha1(native.compress(b'Module')).hexdigest()))
        observed=metadata_context.context_objects(context(self.rows))
        self.assertEqual(repository_metadata.version_bytes(observed[MODULE_OWNER][0],8).hex(),LOCAL)
        self.assertEqual(external_data.extract(self.archive.read_bytes(),MODULE_OWNER)['local'],LOCAL)

    def test_different_valid_source_stream_is_rejected(self):
        build(self.source,**{MODULE_OWNER:b'owner',MODULE:b'Another valid stream'})
        with self.assertRaisesRegex(ValueError,'source record differs.*'+MODULE):
            extension_repository_base.bind(extension_image.read(self.source),self.archive,source=self.source)

    def test_input_archive_replacement_invalidates_the_binding(self):
        bound=extension_repository_base.bind(extension_image.read(self.source),self.archive)
        self.archive.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'archive changed during preparation'):
            bound.report(dict(changed=[MODULE],removed=[]))

    def test_packet_retains_archive_version_of_an_equivalently_repacked_stream(self):
        body=b'Common module body'
        original=b'\xef\xbb\xbf// Before'
        edited=b'\xef\xbb\xbf// After'
        companion=MODULE_OWNER+'.1'
        streams={MODULE:original,companion:b'Unchanged companion'}
        root=versioned(ROOT,native.ZERO)
        module=versioned(MODULE_OWNER,ROOT,streams)
        module[0][2]=native.atom(metadata_identifiers.class_id('CommonModule'))
        store_only=zlib.compressobj(0,zlib.DEFLATED,-15)
        archived=store_only.compress(streams[companion])+store_only.flush()
        retained_token=hashlib.sha1(archived).hexdigest()
        self.assertNotEqual(retained_token,hashlib.sha1(native.compress(streams[companion])).hexdigest())
        module[0][11][4]=native.atom(base64.b64encode(bytes.fromhex(retained_token)).decode('ascii'))
        archive=joined_snapshots([snapshot(ROOT,root,ROOT_BODY),
                                  snapshot(MODULE_OWNER,module,body,streams,packed_streams={companion:archived})])
        self.archive.write_bytes(base64.b64decode(archive))
        build(self.source,**{MODULE_OWNER:body,**streams})
        candidate=self.folder/'result.cfe'
        build(candidate,**{MODULE_OWNER:body,**streams,MODULE:edited})
        bound=extension_repository_base.bind(extension_image.read(self.source),self.archive,source=self.source)
        dto,_=extension_commit.prepare(bound,candidate,extension_image.read(candidate),[MODULE],
            repository='Lab',version=NEW,platform='8.5.1.1529',configuration_version='1',output=self.folder/'packet.bin')
        sent={row['name']:row for row in dto['externals']}
        self.assertEqual(sent[companion]['action'],0)
        self.assertEqual(sent[companion]['version'],retained_token)
        self.assertIn(dict(name=companion,version=retained_token),dto['verification'][0]['streams'])
