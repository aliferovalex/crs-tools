"""Shared projection of final and intermediate complete Git snapshots."""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from crs_tools.workspace import complete_delta as delta, complete_history as history
from crs_tools.formats import native_metadata as native
from test_complete_history import dump
from test_historical_xml import OWNER, RECORD, declaration, document, form, form_xml


def identity(raw):
    return dict(bytes=len(raw), sha256=sha256(raw).hexdigest())


class DirectGroups(TestCase):
    def test_complete_declaration_from_two_snapshots_without_platform(self):
        old_body, new_body = document(), document('After')
        def snapshot(body):
            record = dict(local=str(uuid4()), externals={}, class_id='doc', parent_id='root')
            return dict(root_id='root', objects={OWNER:record, 'root':dict(
                local=root_id, externals={}, class_id='configuration', parent_id='')},
                entries={OWNER:sha256(body).hexdigest(),'root':'unchanged'})

        root_id = str(uuid4())
        old, new = snapshot(old_body), snapshot(new_body)
        def inventory(state):
            versions = delta.cf_versions.expected_versions(state)
            return (dump(('Example','1'),('root','2')).replace(b'1'*40, versions[OWNER].encode())
                    .replace(b'2'*40, versions['root'].encode()).replace(b'id="Example"', ('id="'+OWNER+'"').encode()))
        raw = inventory(old)
        source, cache = Mock(), Mock()
        source.blob.return_value = declaration()
        files = {RECORD['path']:identity(declaration())}

        @contextmanager
        def reader(index, previous=False):
            self.assertIs(index, old if previous else new)
            yield lambda key:(None, old_body if previous else new_body)

        cache.reader = reader
        def run():
            return delta._direct(source, files, raw, delta.designer_inventory(raw), old,
                                 Path('absent.cf'), new, cache, Mock(), set())
        groups, changes = run()
        self.assertEqual(set(groups), {OWNER})
        self.assertEqual(changes, {RECORD['path']:declaration().replace(b'Before',b'After'),
                                   delta.DUMP:inventory(new)})
        old['entries'][OWNER] = 'wrong'
        with self.assertRaisesRegex(ValueError, 'checksum'):
            run()

    def test_form_projection_and_whole_owner_fallback(self):
        key = OWNER+'.0'
        route = dict(owner_id=OWNER, codec='ManagedForm', path='Ext/Form.xml')
        routes = {key:route}
        def inputs(k, path):
            return form_xml(), form(), form('Equal')
        def project(keys):
            return delta.project_owner(RECORD, {}, keys, routes, inputs, Mock())
        self.assertEqual(project({key}), {route['path']:form_xml().replace(b'Contains',b'Equal')})
        self.assertIsNone(project({key,OWNER+'.1'}))
        with self.assertRaisesRegex(ValueError,'checksum'):
            delta.project_owner(RECORD, {}, {key}, routes, Mock(side_effect=ValueError('bad checksum')), Mock())

    def test_historical_mixed_selection_and_late_fields(self):
        second = str(uuid4())
        def inventory(label):
            raw = dump(('Example',label),('Other',label))
            for name, oid in [('Example',OWNER), ('Other',second)]:
                raw = raw.replace(('id="'+name+'"').encode(), ('id="'+oid+'"').encode())
            return raw
        prev, end = map(history.blocks,(inventory('1'),inventory('3')))
        objects = {oid:dict(local=str(uuid4()),externals={}) for oid in (OWNER,second)}
        versions = delta.cf_versions.expected_versions(dict(objects=objects))
        current = history.delta.merge_dump(prev,end,versions)
        records = {OWNER:RECORD,second:dict(RECORD,id=second,path='Documents/Other.xml',name='Other')}
        content = {r['path']:declaration() for r in records.values()}
        files = {p:identity(v) for p,v in content.items()}
        state = dict(objects=objects,entries={},packed_entries={})
        source = Mock()
        source.blob.side_effect = content.__getitem__
        values = {OWNER:native.compress(document('After')),second:native.compress(b'unknown')}
        fallback = {delta.DUMP:current,records[second]['path']:b'platform'}
        with patch.object(delta,'_declarations',return_value=(records,set(files))), \
                patch.object(delta,'verified_outputs',return_value=(dict(content),{})), \
                patch.object(history.cf_records,'read_records',return_value={'root':b'r','version':b'v'}), \
                patch.object(history.cf_records,'replace_records'), \
                patch.object(delta,'project',return_value=fallback) as platform:
            out, merged = history._project(source,files,state,Path('base.cf'),prev,objects,values,{},Path('.'),
                 dict(dump=end,files=files,permitted=set()),before=source,bodies={OWNER:native.compress(document())})
        self.assertEqual(merged, history.blocks(out[history.delta.DUMP]))
        self.assertEqual(platform.call_args.kwargs['selection'],({second},set(),set()))
        self.assertEqual(out[RECORD['path']],declaration().replace(b'Before',b'After'))
        self.assertEqual(out[records[second]['path']],b'platform')
        self.assertIn(b'Example.Attribute.F1',out[delta.DUMP])
        self.assertNotIn(b'Example.Attribute.F3',out[delta.DUMP])
        self.assertEqual(history.blocks(out[delta.DUMP])[4], versions)

    def test_reject_overlap_and_unowned_stream(self):
        with self.assertRaisesRegex(ValueError, 'Overlapping'):
            delta.combine({'path':b'before'},{'path':b'after'})
        with self.assertRaisesRegex(ValueError, 'ownership'):
            delta.remaining({OWNER},{'unknown'},{OWNER:dict(externals={})},{OWNER:{}})

    def test_new_registration_and_parent_stay_together(self):
        child, sibling = str(uuid4()), str(uuid4())
        objects = {oid:dict(externals={}) for oid in (OWNER,child,sibling)}
        objects[child]['parent_id'] = OWNER
        records = {oid:dict(id=oid,path=oid+'.xml') for oid in objects}
        content = {r['path']:b'xml' for r in records.values()}
        with patch.object(delta,'verified_outputs',return_value=(dict(content),{})):
            direct, files = history._direct({}, {}, records, set(), set(), {}, None,
                {child:native.compress(b'unknown')}, {}, objects, None, {}, {child})
        self.assertEqual(set(direct),{sibling})
        self.assertEqual(files,{sibling+'.xml':b'xml'})
