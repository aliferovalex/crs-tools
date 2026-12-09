"""Verify exact native bindings from a revision-6 repository archive."""
import base64
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_extension_preparation import ROOT, MODULE, build
from test_repository_cache import NEW, context, docs, joined_snapshots, snapshot
import cf_container
import extension_image
import extension_commit
import extension_properties
import extension_repository_base
import external_data
import ibcmd_backend
import metadata_context
import metadata_identifiers
import metadata_structure
import native_commands
import native_metadata as native
import native_object_reader
import native_streams
import repository_metadata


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
        offset=ibcmd_backend.primary_container_offset(handle)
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
                import native_features
                documents=native.Parser(native.inflate(packed_body).decode('utf-8-sig')).documents()
                if kind in extension_properties.DOCUMENT_DATA_OWNERS:
                    _,_,values=native_object_reader.document_collection_rows(documents,key,metadata_structure.xml_name(kind))
                else:
                    values=native_features.features(documents[0],extension_properties.data_layout(kind,'8.5.1.1529'))
                docs[0][13]=[native.atom(len(values)),*(native.atom(value) for value in values)]
            if names and key in names:
                docs[0][9]=native.atom(names[key],True)
            metadata=native.text_bytes(docs)
            payloads.extend((metadata,packed_body))
            manifest.extend((native.atom(key),native.atom(hashlib.sha1(metadata).hexdigest(),True),
                             native.atom(hashlib.sha1(packed_body).hexdigest(),True),native.atom(len(owned))))
            for name,blob in owned.items():
                manifest.extend((native.atom(name,True),native.atom(hashlib.sha1(blob).hexdigest(),True)))
                payloads.append(blob)
            manifest[1]=native.atom(int(native.val(manifest[1]))+1)
    destination.write_bytes(native.storage(payloads,native.text_bytes([manifest])))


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
            extension_repository_base.bind(extension_image.read(self.source),self.archive)

    def test_input_archive_replacement_invalidates_the_binding(self):
        bound=extension_repository_base.bind(extension_image.read(self.source),self.archive)
        self.archive.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'archive changed during preparation'):
            bound.report(dict(changed=[MODULE],removed=[]))

    def test_packet_retains_unedited_streams_by_their_full_versions(self):
        body=b'Common module body'
        original=b'\xef\xbb\xbf// Before'
        edited=b'\xef\xbb\xbf// After'
        companion=MODULE_OWNER+'.1'
        streams={MODULE:original,companion:b'Unchanged companion'}
        root=versioned(ROOT,native.ZERO)
        module=versioned(MODULE_OWNER,ROOT,streams)
        module[0][2]=native.atom(metadata_identifiers.class_id('CommonModule'))
        retained_token='a1'*20
        module[0][11][4]=native.atom(base64.b64encode(bytes.fromhex(retained_token)).decode('ascii'))
        archive=joined_snapshots([snapshot(ROOT,root,ROOT_BODY),snapshot(MODULE_OWNER,module,body,streams)])
        self.archive.write_bytes(base64.b64decode(archive))
        build(self.source,**{MODULE_OWNER:body,**streams})
        candidate=self.folder/'result.cfe'
        build(candidate,**{MODULE_OWNER:body,**streams,MODULE:edited})
        bound=extension_repository_base.bind(extension_image.read(self.source),self.archive)
        dto,_=extension_commit.prepare(bound,candidate,extension_image.read(candidate),[MODULE],
            repository='Lab',version=NEW,platform='8.5.1.1529',configuration_version='1',output=self.folder/'packet.bin')
        sent={row['name']:row for row in dto['externals']}
        self.assertEqual(sent[companion]['action'],0)
        self.assertEqual(sent[companion]['version'],retained_token)
        self.assertIn(dict(name=companion,version=retained_token),dto['verification'][0]['streams'])
