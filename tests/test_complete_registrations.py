"""Registration-only CF changes use the pinned Git inventory and checked native rows."""
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from crs_tools.formats import native_metadata as n, xml_namespaces
from crs_tools.formats.xml_qnames import DUMP_INFO
from crs_tools.metadata import metadata_structure
from crs_tools.repository import cf_versions
from crs_tools.workspace import complete_delta as delta, partial_delta
from test_configuration_root import OID, CHILD, OTHER, body
from test_direct_xml_groups import identity


def item(kind, parent, **streams):
    return dict(local=str(uuid4()), class_id=metadata_structure.profile(kind)['class_id'],
                parent_id=parent, externals=streams)


def inventory(names, state):
    versions = cf_versions.expected_versions(state)
    rows = ''.join(f'\t\t<Metadata name="{label}" id="{key}" configVersion="{versions[key]}"/>\r\n'
                   for key, label in sorted(names.items(), key=lambda p:p[1]))
    return (f'<ConfigDumpInfo xmlns="{DUMP_INFO[1:-1]}" format="Hierarchical" version="2.20">\r\n'
            '\t<ConfigVersions>\r\n'+rows+'\t</ConfigVersions>\r\n</ConfigDumpInfo>').encode('utf-8-sig')


def xml(kind, key, label, children=''):
    return (f'<MetaDataObject xmlns="{xml_namespaces.MD}"><{kind} uuid="{key}">'
            f'<Properties><Name>{label}</Name></Properties><ChildObjects>\r\n'
            f'{children}</ChildObjects></{kind}></MetaDataObject>').encode('utf-8-sig')


def root(*names):
    return xml('Configuration', OID, 'Cfg',
               ''.join(f'\t\t\t<CommonModule>{name}</CommonModule>\r\n' for name in names))


def root_body(*members, version='1.0'):
    data = body(members, version=version)
    data[0][4][0][0] = n.atom(metadata_structure.profile('CommonModule')['class_id'])
    return n.text_bytes(data)


def module_body(key, name):
    return ('{3,{1,0,'+key+'},"'+name+'",{0},"",0,0,0,0}').encode()


class Registrations(TestCase):
    def setUp(self):
        self.blobs = {'Configuration.xml':root('Zed'),
                      'CommonModules/Zed.xml':xml('CommonModule', CHILD, 'Zed')}
        self.source = Mock()
        self.source.blob.side_effect = self.blobs.__getitem__
        self.files = {p:identity(b) for p,b in self.blobs.items()}
        self.names = {OID:'Configuration.Cfg', CHILD:'CommonModule.Zed'}
        self.old = dict(platform='8.5.1.1529', root_id=OID,
                        objects={OID:item('Configuration', n.ZERO), CHILD:item('CommonModule', OID)},
                        entries={OID:cf_versions.digest(root_body(CHILD)), CHILD:'same'})
        self.state = deepcopy(self.old)
        self.raw = inventory(self.names, self.old)
        self.rows = {}
        self.cache = Mock()
        self.cache.reader.side_effect = lambda state:nullcontext(lambda key:(None,self.rows[key]))
        self.direct = {}

    def add_stream(self, owner=CHILD, suffix='.0'):
        key = owner+suffix
        self.rows[key] = b'\xef\xbb\xbf// code\r\n'
        self.state['entries'][key] = cf_versions.digest(self.rows[key])
        self.state['objects'][owner].update(local=str(uuid4()), externals={key:str(uuid4())})
        self.names[key] = self.names[owner]+'.Module'

    def add_owner(self, name='Alpha', version='1.0'):
        self.names[OTHER] = 'CommonModule.'+name
        self.state['objects'][OTHER] = item('CommonModule', OID)
        self.state['objects'][OID]['local'] = str(uuid4())
        self.rows[OID] = root_body(CHILD, OTHER, version=version)
        self.rows[OTHER] = module_body(OTHER, name)
        self.state['entries'].update({k:cf_versions.digest(v) for k,v in self.rows.items()})
        self.add_stream(OTHER)

    def project(self):
        self.cache.has_previous.return_value = False
        self.direct, result = delta._direct(
            self.source, self.files, self.raw, delta.designer_inventory(self.raw),
            self.old, Path('absent.cf'), self.state, self.cache, partial_delta.project_module,
            set(), config=dict(ibcmd='local'))
        return result

    def mixed(self, version='1.0'):
        self.add_stream()
        untouched = OID+'.10'
        self.names[untouched] = self.names[OID]+'.MobileClientSignature'
        self.state['objects'][OID]['externals'][untouched] = str(uuid4())
        self.state['entries'][untouched] = 'same'
        self.old = deepcopy(self.state)
        self.raw = inventory(self.names, self.old)
        self.add_owner(version=version)
        self.rows[CHILD] = module_body(CHILD, 'Zed')
        self.state['entries'][CHILD] = cf_versions.digest(self.rows[CHILD])
        self.add_stream()
        path = 'CommonModules/Zed/Ext/Module.bsl'
        self.blobs[path] = b'\xef\xbb\xbf// before\r\n'
        self.files[path] = identity(self.blobs[path])
        self.old['entries'][CHILD+'.0'] = cf_versions.digest(self.blobs[path])
        return self.blobs['CommonModules/Zed.xml'], delta.blocks(self.raw)[1][CHILD]

    def test_mixed_excludes_whole_verified_group_from_selection(self):
        pair = self.mixed()
        with patch.object(delta.object_rows, 'render', return_value=pair) as render, \
                patch.object(delta.complete_registrations, 'common_module', return_value=None):
            dump, current, _, _ = self.project()
        self.assertNotIn(OID, render.call_args.args[-1])
        self.assertIn(CHILD, render.call_args.args[-1])
        self.assertEqual(self.direct, {CHILD:{'CommonModules/Zed.xml':pair[0],
                                              'CommonModules/Zed/Ext/Module.bsl':self.rows[CHILD+'.0']}})
        self.assertEqual(dump, inventory(self.names, self.state))
        owners, streams, _ = delta._selection(delta.designer_inventory(self.raw), current,
                                              self.old, self.state)
        self.assertEqual(delta.remaining(owners, streams, self.state['objects'], self.direct),
                         ({OID, OTHER}, {OTHER+'.0'}))
        self.cache.reader.assert_called_once_with(self.state)

    def test_mixed_verified_owners_need_no_platform_selection(self):
        pair = self.mixed()
        added = {'CommonModules/Alpha.xml':xml('CommonModule', OTHER, 'Alpha'),
                 'CommonModules/Alpha/Ext/Module.bsl':self.rows[OTHER+'.0']}
        with patch.object(delta.object_rows, 'render', return_value=pair), \
                patch.object(delta.complete_registrations, 'common_module', return_value=added):
            result = self.project()
        self.assertEqual(result, {**added, delta.DUMP:inventory(self.names, self.state),
                                  'Configuration.xml':root('Zed','Alpha'),
                                  'CommonModules/Zed.xml':pair[0],
                                  'CommonModules/Zed/Ext/Module.bsl':self.rows[CHILD+'.0']})

    def test_mixed_unproved_root_disables_row_conversion(self):
        self.mixed(version='2.0')
        with patch.object(delta.object_rows, 'render') as render:
            self.assertIsNone(self.project())
        render.assert_not_called()
        self.assertFalse(self.direct)

    def test_mixed_stream_refusal_discards_declaration(self):
        pair = self.mixed()
        with patch.object(delta.object_rows, 'render', return_value=pair), \
                patch.object(delta.complete_registrations, 'common_module', return_value=None), \
                patch.object(partial_delta, 'project_module', return_value=None):
            self.assertIsNotNone(self.project())
        self.assertFalse(self.direct)

    def test_mixed_registration_mismatch_stops_publication(self):
        raw, _ = self.mixed()
        with patch.object(delta.object_rows, 'render', return_value=(raw, (b'wrong', b'block'))):
            with self.assertRaisesRegex(ValueError, 'planned registrations'):
                self.project()

    def test_existing_owner_gains_plain_module_without_cf(self):
        self.add_stream()
        result = self.project()
        self.assertEqual(result, {delta.DUMP:inventory(self.names,self.state),
                                  'CommonModules/Zed/Ext/Module.bsl':self.rows[CHILD+'.0']})
        self.cache.restore_context.assert_not_called()

    def test_new_owner_preserves_native_order_but_sorts_inventory_by_name(self):
        self.add_owner()
        converted = {'CommonModules/Alpha.xml':xml('CommonModule', OTHER, 'Alpha'),
                     'CommonModules/Alpha/Ext/Module.bsl':self.rows[OTHER+'.0']}
        with patch.object(delta.complete_registrations, 'common_module', return_value=converted):
            result = self.project()
        self.assertEqual(result, dict(converted, **{'Configuration.xml':root('Zed','Alpha'),
                                                   delta.DUMP:inventory(self.names,self.state)}))
        self.cache.restore_context.assert_not_called()

    def test_converter_refusal_keeps_verified_registrations_only(self):
        self.add_owner()
        with patch.object(delta.complete_registrations, 'common_module', return_value=None):
            dump, _, config, _ = self.project()
        self.assertEqual(self.direct, {})
        self.assertEqual(dump, inventory(self.names,self.state))
        self.assertEqual(config, root('Zed','Alpha'))

    def test_changed_root_properties_require_platform(self):
        self.add_owner(version='2.0')
        self.assertIsNone(self.project())

    def test_case_collision_declines(self):
        self.add_owner(name='zed')
        self.assertIsNone(self.project())

    def test_unknown_stream_does_not_invent_inventory(self):
        self.add_stream(suffix='.999')
        self.assertIsNone(self.project())

    def test_corrupt_new_stream_is_fatal(self):
        self.add_stream()
        self.rows[CHILD+'.0'] += b' '
        with self.assertRaisesRegex(ValueError, 'checksum'):
            self.project()

    def test_mixed_payload_does_not_request_platform_inventory(self):
        pair = self.mixed()
        with patch.object(delta.object_rows, 'render', return_value=pair), \
                patch.object(delta.complete_registrations, 'common_module', return_value=None):
            additions = self.project()
        session = Mock()
        result = {'CommonModules/Alpha.xml':xml('CommonModule', OTHER, 'Alpha'),
                  'CommonModules/Alpha/Ext/Module.bsl':self.rows[OTHER+'.0']}
        with TemporaryDirectory() as work, patch.object(delta, 'exporter'), \
                patch.object(delta.platform_export, 'loaded', return_value=nullcontext(session)), \
                patch.object(delta, 'index_files', return_value=result), \
                patch.object(delta.cf_records, 'read_records', return_value={OTHER+'.0':self.rows[OTHER+'.0']}):
            self.files.update({str(i):{} for i in range(10)})
            actual = delta.project(self.files, delta.designer_inventory(self.raw), self.old, self.state,
                                   Path(work)/'selection.cf', {}, set(), additions=additions,
                                   direct=self.direct)
        self.assertEqual(actual['CommonModules/Zed/Ext/Module.bsl'], self.rows[CHILD+'.0'])
        session.inventory.assert_not_called()
        self.assertEqual(session.objects.call_args.args[1], ['CommonModule.Alpha', 'CommonModule.Alpha.Module'])
        self.assertEqual(actual[delta.DUMP], inventory(self.names, self.state))
        self.assertEqual(actual['Configuration.xml'], root('Zed','Alpha'))

    def test_old_inventory_format_keeps_platform(self):
        self.add_stream()
        self.raw = self.raw.replace(b'2.20', b'2.18')
        self.assertIsNone(self.project())

    def test_corrupt_native_record_is_fatal(self):
        self.add_owner()
        self.rows[OTHER] += b' '
        with self.assertRaisesRegex(ValueError, 'checksum'):
            self.project()

    def test_corrupt_frozen_xml_is_fatal(self):
        self.add_owner()
        self.blobs['Configuration.xml'] += b' '
        with self.assertRaisesRegex(ValueError, 'modified'):
            self.project()
