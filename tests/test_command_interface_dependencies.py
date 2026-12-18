"""Typed native command-interface identities, including root feature streams."""
import copy
import base64
import hashlib
import json
import sys
import types
import unittest
import tempfile
from pathlib import Path
from xml.etree import ElementTree as E
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import compiled_dependencies
from crs_tools.changes import external_dependencies as dependencies
from crs_tools.metadata import native_resource_references as interface
from crs_tools.metadata import native_configuration_reader
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import native_streams, native_asset_owners
from crs_tools.repository import external_data
from crs_tools.formats.native_storage_file import FileStorage
from test_repository_cache import docs as metadata,snapshot

ROOT='11111111-1111-4111-8111-111111111111'
FEATURE='22222222-2222-4222-8222-222222222222'
COMMAND='33333333-3333-4333-8333-333333333333'
ROLE='44444444-4444-4444-8444-444444444444'
GROUP='55555555-5555-4555-8555-555555555555'
SUBSYSTEM='66666666-6666-4666-8666-666666666666'
Q='{http://v8.1c.ru/8.3/MDClasses}';XR='{http://v8.1c.ru/8.3/xcf/readable}'


def populated():
    visibility='{0,{0,{"B",1},1,'+ROLE+ ',{"B",0}}}'
    return ('{7,1,1,{42,'+COMMAND+'},'+visibility+',1,1,{42,'+COMMAND+'},'+GROUP+',1,1,1,'+GROUP+',{42,'+COMMAND+'},1,2,'+SUBSYSTEM+','+s.ZERO+',1,1,'+GROUP+',1,1,'+SUBSYSTEM+','+visibility+'}').encode()


def root_record():
    node=E.fromstring('<Configuration xmlns="'+Q[1:-1]+'" xmlns:xr="'+XR[1:-1]+'"><InternalInfo><xr:ContainedObject><xr:ClassId>'+native_configuration_reader.ROOT_FEATURE_CLASS+'</xr:ClassId><xr:ObjectId>'+FEATURE+'</xr:ObjectId></xr:ContainedObject></InternalInfo></Configuration>')
    return dict(id=ROOT,kind='Configuration',path='Configuration.xml',node=node)


class CommandInterfaceTests(unittest.TestCase):
    def test_real_ibcmd_root_interface_fixture_has_expected_command_identity(self):
        for name in ('native_command_interface.json','native_main_section_interface.json'):
            with self.subTest(fixture=name):
                fixture=json.loads(Path(__file__).parent.joinpath('fixtures',name).read_text())
                self.assertEqual(interface.command_interface(base64.b64decode(fixture['native'])),{fixture['command_id']})

    def test_all_six_sections_collect_commands_roles_groups_and_subsystems(self):
        self.assertEqual(interface.command_interface(populated()),{COMMAND,ROLE,GROUP,SUBSYSTEM})
        self.assertEqual(interface.command_interface(b'{7,0,0,0,0,0,0}'),set())

    def test_repeated_entries_and_empty_command_sentinels_remain_legal(self):
        raw=('{7,0,0,1,3,'+s.ZERO+',{0},'+GROUP+',{1,'+COMMAND+'},'+GROUP+',{1,'+COMMAND+'},0,0,0}').encode()
        self.assertEqual(interface.command_interface(raw),{COMMAND,GROUP})

    def test_malformed_sections_counts_roles_and_trailing_data_fail(self):
        good=populated()
        for raw in [b'{6,0,0,0,0,0,0}',b'{7,1,100001}',b'{7,0,0,0,0,0,0,1}',good[:-1],
                    good.replace(b'{"B",1}',b'{"B",2}'),good.replace(ROLE.encode(),b'bad-role'),
                    good.replace(COMMAND.encode(),('"'+COMMAND+'"').encode())]:
            with self.subTest(raw=raw[:60]),self.assertRaises((ValueError,IndexError)):
                interface.command_interface(raw)

    def test_shared_asset_ownership_maps_root_feature_and_inline_command(self):
        record=root_record();catalog=E.fromstring('<Catalog xmlns="'+Q[1:-1]+'"><ChildObjects><Command uuid="'+COMMAND+'"><Properties><Name>Run</Name></Properties></Command></ChildObjects></Catalog>')
        records={ROOT:record,SUBSYSTEM:dict(kind='Catalog',path='Catalogs/Test.xml',node=catalog)}
        owners=native_asset_owners.asset_owners(records)
        self.assertEqual(owners[FEATURE]['object_id'],ROOT)
        self.assertEqual(owners[COMMAND]['object_id'],SUBSYSTEM)
        self.assertEqual(owners[COMMAND]['path'],'Catalogs/Test/Commands/Run.xml')
        self.assertEqual(native_streams.roles('Configuration',ROOT,[FEATURE+'.a',FEATURE+'.3'],owners),
                         {FEATURE+'.3':'help',FEATURE+'.a':'command-interface'})
        self.assertEqual(native_streams.roles('Catalog',SUBSYSTEM,[COMMAND+'.2'],owners),{COMMAND+'.2':'module'})
        with self.assertRaisesRegex(ValueError,'another object'):
            native_streams.roles('Configuration',ROOT,[COMMAND+'.2'],owners)

    def test_command_interfaces_are_checked_but_other_streams_stay_opaque(self):
        owners=native_asset_owners.asset_owners({ROOT:root_record()})
        streams={FEATURE+'.a':populated(),FEATURE+'.3':b'BSL '+COMMAND.encode(),FEATURE+'.extra':b'\xff'}
        self.assertEqual(dependencies.stream_references('Configuration',ROOT,b'body',streams,owners),{COMMAND,ROLE,GROUP,SUBSYSTEM})

    def test_main_section_uses_same_typed_reader_as_other_command_interfaces(self):
        owners=native_asset_owners.asset_owners({ROOT:root_record()})
        self.assertEqual(native_streams.roles('Configuration',ROOT,[FEATURE+'.9'],owners),{FEATURE+'.9':'command-interface'})
        self.assertEqual(dependencies.stream_references('Configuration',ROOT,b'body',{FEATURE+'.9':populated()},owners),
                         {COMMAND,ROLE,GROUP,SUBSYSTEM})
        for kind,suffix in (('Subsystem','.1'),('CommonCommand','.0')):
            with self.subTest(kind=kind):
                self.assertEqual(dependencies.stream_references(kind,ROOT,b'body',{ROOT+suffix:populated()}),
                                 {COMMAND,ROLE,GROUP,SUBSYSTEM})

    def test_graph_dependencies_include_command_interface_references(self):
        row=root_record();rows={ROOT:row,COMMAND:dict(kind='CommonCommand'),ROLE:dict(kind='Role'),GROUP:dict(kind='CommandGroup'),SUBSYSTEM:dict(kind='Subsystem')}
        facts=types.SimpleNamespace(features=(FEATURE,),generated=(),children={},parent_id=s.ZERO)
        index=types.SimpleNamespace(inventory=rows,facts=lambda _:facts,owner_for_generated=lambda _:None,
            feature_owners={FEATURE:ROOT},resolve_required=lambda _: {},object_ids_required=lambda _:set())
        body=s.native_body_bytes([[s.atom(ROOT)]])
        for suffix in ('.a','.9'):
            with self.subTest(suffix=suffix):
                refs=compiled_dependencies.references(index,row,body,{ROOT:body,FEATURE+suffix:populated()},'<Configuration/>')
                self.assertEqual(refs,{COMMAND:0,ROLE:0,GROUP:0,SUBSYSTEM:0})

    def storage_case(self):
        docs=metadata(ROOT,s.ZERO,streams={FEATURE+'.a':ROLE,FEATURE+'.extra':ROLE})
        docs[0][13]=[s.atom(1),s.atom(FEATURE)]
        raw=snapshot(ROOT,docs,b'{0}',{FEATURE+'.a':populated(),FEATURE+'.extra':b'opaque '+COMMAND.encode()})
        index=types.SimpleNamespace(inventory={ROOT:root_record()},facts=mock.Mock(return_value=types.SimpleNamespace()))
        return docs,base64.b64decode(raw),index

    def test_root_interface_blocks_deleted_command_and_clearing_it_allows_deletion(self):
        docs,storage,index=self.storage_case()
        request=dict(platform='8.5.1.1529',_source_types=index,storage=base64.b64encode(storage).decode())
        objects={ROOT:docs}
        self.assertTrue(dependencies.watched(docs[0]))
        with self.assertRaisesRegex(ValueError,'external stream references deleted metadata'):
            dependencies.validate_streams(request,objects,{ROOT},{COMMAND},{})
        cleared={ROOT:(copy.deepcopy(docs),b'{0}',[(FEATURE+'.a',s.compress(b'{7,0,0,0,0,0,0}'))])}
        dependencies.validate_streams(request,objects,{ROOT},{COMMAND},cleared)
        self.assertTrue(index.facts.called)

    def test_clearing_one_root_interface_does_not_hide_reference_in_the_other(self):
        docs,_,index=self.storage_case()
        docs[0][11]=[s.atom(2),s.atom(FEATURE+'.a'),s.atom(ROLE),s.atom(FEATURE+'.9'),s.atom(ROLE)]
        storage=snapshot(ROOT,docs,b'{0}',{FEATURE+'.a':populated(),FEATURE+'.9':populated()})
        request=dict(platform='8.5.1.1529',_source_types=index,storage=storage)
        empty=s.compress(b'{7,0,0,0,0,0,0}')
        changed={ROOT:(copy.deepcopy(docs),b'{0}',[(FEATURE+'.a',empty)])}
        with self.assertRaisesRegex(ValueError,'external stream references deleted metadata'):
            dependencies.validate_streams(request,{ROOT:docs},{ROOT},{COMMAND},changed)
        changed[ROOT][2].append((FEATURE+'.9',empty))
        dependencies.validate_streams(request,{ROOT:docs},{ROOT},{COMMAND},changed)

    def test_malformed_main_section_is_not_silently_treated_as_opaque(self):
        owners=native_asset_owners.asset_owners({ROOT:root_record()})
        with self.assertRaises(ValueError):
            dependencies.stream_references('Configuration',ROOT,b'body',{FEATURE+'.9':b'{7,0}'},owners)

    def test_source_stream_versions_are_checked_even_for_filtered_opaque_payloads(self):
        docs,storage,index=self.storage_case()
        changed=copy.deepcopy(docs);changed[0][11][-1]=s.atom(GROUP)
        request=dict(platform='8.5.1.1529',_source_types=index,storage=base64.b64encode(storage).decode())
        with self.assertRaisesRegex(ValueError,'source stream version mismatch'):
            dependencies.validate_streams(request,{ROOT:changed},{ROOT},set(),{})

    def test_source_feature_ownership_cannot_differ_from_context(self):
        docs,storage,index=self.storage_case();changed=copy.deepcopy(docs)
        changed[0][13]=[s.atom(0)]
        request=dict(platform='8.5.1.1529',_source_types=index,storage=base64.b64encode(storage).decode())
        with self.assertRaisesRegex(ValueError,'feature ownership mismatch'):
            dependencies.validate_streams(request,{ROOT:changed},{ROOT},set(),{})

    def test_filtered_file_storage_does_not_materialize_irrelevant_payload(self):
        docs,raw,index=self.storage_case()
        opaque_hash=hashlib.sha1(s.compress(b'opaque '+COMMAND.encode())).hexdigest()
        original=FileStorage.__getitem__;read=[]
        def get(storage,key):
            if key==opaque_hash:raise AssertionError('Opaque payload was materialized')
            read.append(key);return original(storage,key)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'storage.bin';path.write_bytes(raw)
            with mock.patch.object(FileStorage,'__getitem__',get):
                request=dict(platform='8.5.1.1529',_source_types=index,storage_file=str(path))
                dependencies.validate_streams(request,{ROOT:docs},{ROOT},set(),{})
        self.assertTrue(read)

    def test_selection_keeps_complete_manifest_validation(self):
        docs,_,_=self.storage_case()
        # A selector cannot turn a missing source companion into a complete reply.
        raw=base64.b64decode(snapshot(ROOT,docs,b'{0}',{FEATURE+'.a':populated()}))
        with self.assertRaisesRegex(ValueError,'versions/manifest mismatch'):
            list(external_data.iter_native(raw,{ROOT},stream_filter=lambda *_:False))

    def test_selection_and_partial_snapshots_cannot_hide_duplicate_version_names(self):
        docs,_,_=self.storage_case()
        docs[0][11]=[s.atom(2),s.atom(FEATURE+'.a'),s.atom(ROLE),s.atom(FEATURE+'.a'),s.atom(GROUP)]
        raw=base64.b64decode(snapshot(ROOT,docs,b'{0}',{FEATURE+'.a':populated()}))
        for partial in (False,True):
            with self.subTest(partial=partial),self.assertRaisesRegex(ValueError,'Invalid or duplicate external stream'):
                list(external_data.iter_native(raw,{ROOT},partial_externals=partial,stream_filter=lambda *_:False))
