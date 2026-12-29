"""Offline contracts for checked complete CF history and bounded replanning."""
from unittest import TestCase
from unittest.mock import Mock, patch

from crs_tools.agent.config import CLIError
from crs_tools.formats.xml_qnames import DUMP_INFO
from crs_tools.repository.repository_objects import RepositoryAdvanced
from crs_tools.workspace import complete_history as history, sync


def dump(*items):
    first = f'<ConfigDumpInfo xmlns="{DUMP_INFO[1:-1]}" format="Hierarchical" version="2.20">\r\n\t<ConfigVersions>\r\n'
    rows = []
    for key, v in items:
        rows.append(f'\t\t<Metadata name="Document.{key}" id="{key}" configVersion="{v*40}">\r\n'
                    f'\t\t\t<Metadata name="Document.{key}.Attribute.F{v}" id="field{key}"/>\r\n'
                    '\t\t</Metadata>\r\n')
    return (first + ''.join(rows) + '\t</ConfigVersions>\r\n</ConfigDumpInfo>').encode('utf-8-sig')


class IndexBlocksTests(TestCase):
    def test_immutable_delta_boundaries_and_short_tail(self):
        snapshot = history.snapshot
        blocks = snapshot.IndexBlocks()
        path = lambda i: f'Объект/Поле{i:05d}.xml'
        raw = {path(i):dict(bytes=i,sha256=f'{i:064x}') for i in range(1025)}
        before = blocks.freeze(raw)
        saved = snapshot.index_hash(raw)
        raw[path(1)]['bytes'] += 3
        self.assertEqual(before[path(1)]['bytes'],1)
        self.assertEqual(snapshot.index_hash(before),saved)
        with patch.object(snapshot,'_encoded',wraps=snapshot._encoded) as encode:
            current = blocks.advance(before,{path(1):raw[path(1)]},{path(3)})
            self.assertEqual(encode.call_count,1)
        raw.pop(path(3))
        self.assertIs(current.parts[1],before.parts[1])
        self.assertIs(current.parts[-1],before.parts[-1])
        self.assertEqual(blocks.digest(current),snapshot.index_hash(raw))
        self.assertEqual(blocks.digest(before),saved)
        with self.assertRaisesRegex(ValueError,'Foreign'):
            blocks.advance(before,{},set())
        with self.assertRaisesRegex(ValueError,'Missing'):
            blocks.advance(current,{}, {'none'})
        with self.assertRaisesRegex(ValueError,'Conflicting'):
            blocks.advance(current,{path(4):raw[path(4)]},{path(4)})
        change = {path(4):dict(bytes=44,sha256='a'*64)}
        current = blocks.advance(current,change,set())
        change[path(4)]['bytes'] = 55
        self.assertEqual(current[path(4)]['bytes'],44)
        with self.assertRaisesRegex(ValueError,'inventory entry'):
            blocks.advance(current,{path(6):dict(bytes=True,sha256='x')},set())

    def test_split_merge_far_moves_empty_and_mass_changes(self):
        import random
        rng = random.Random(5855)
        snapshot = history.snapshot
        blocks = snapshot.IndexBlocks()
        files = {}
        current = blocks.freeze(files)
        self.assertEqual(blocks.digest(current),snapshot.index_hash(files))
        def apply(update, removed):
            nonlocal current
            for name in removed:
                del files[name]
            files.update(update)
            current = blocks.advance(current,update,removed)
            self.assertEqual(blocks.digest(current),snapshot.index_hash(files))
            self.assertEqual(list(current),sorted(files))
            self.assertTrue(all(0 < len(b.names) <= 768 for b in current.parts))
        def entries(ids):
            return {f'Юникод/Ё {i:04d}😀.xml':dict(bytes=i,sha256=f'{i:064x}') for i in ids}
        apply(entries(range(768)),set())
        self.assertEqual(len(current.parts),1)
        apply(entries([768]),set())
        self.assertEqual(len(current.parts),2)
        apply({},set(sorted(files)[:129]))
        self.assertEqual(len(current.parts),1)
        apply(entries(range(5000)),set())
        for i in range(100):
            if i in (38,81):
                apply({},set(files))
                continue
            update = entries(rng.sample(range(8000),rng.randrange(1,111)))
            removed = set(rng.sample(sorted(files),min(len(files),rng.randrange(1,120))))-update.keys()
            apply(update,removed)
        apply({},set(files))
        self.assertEqual(current.parts,())

    def test_save_immutable_requires_same_tree_and_binding(self):
        from crs_tools.workspace.environment_resume import Exports
        snapshot = history.snapshot
        blocks = snapshot.IndexBlocks()
        files = blocks.freeze({'A.xml':dict(bytes=1,sha256='a'*64)})
        meta = dict(files=1,index_sha256=blocks.digest(files),repository_version='v',coverage='partial')
        blocks.bind(files,'old',meta)
        git = Mock()
        git.execute.return_value.stdout = b''
        exports = Exports(git,dict(environment='test'),None)
        stream = Mock()
        row = dict(kind='cf',path='src/cf',historical=True,series=dict(git_history=stream,index_blocks=blocks))
        with patch.object(exports,'_matches',return_value=True):
            for tree, item in (('new',meta),('old',dict(meta,coverage='complete'))):
                with self.assertRaisesRegex(ValueError,'file inventory'):
                    exports.save(row,(item,snapshot.StagedTree(tree),files),{},None,None)
        stream.checkpoint.assert_not_called()

    def test_hash_matches_full_json_at_boundaries_and_after_membership_changes(self):
        blocks = history.snapshot.IndexBlocks()
        files = {}

        def check():
            self.assertEqual(history.snapshot.index_hash(files, blocks=blocks),
                             history.snapshot.index_hash(files))

        check()
        for i in range(513):
            files[f'Имя "{i}"\n.xml'] = dict(bytes=i, sha256=f'{i:064x}')
            if i in (0, 510, 511, 512):
                check()
        files['A.xml'] = files.pop(next(iter(files)))
        check()
        del files['A.xml']
        check()
        files.clear()
        check()

    def test_only_changed_blocks_are_encoded_even_with_mutable_rows(self):
        snapshot = history.snapshot
        blocks = snapshot.IndexBlocks()
        files = {str(i): dict(bytes=i, sha256='a'*64) for i in range(1025)}
        for count, change in [(3, {}), (0, {}), (1, dict(bytes=7)), (1, dict(sha256='b'*64))]:
            files = dict(reversed(list(files.items())))
            files['1'].update(change)
            expected = snapshot.index_hash(files)
            with patch.object(snapshot, '_encoded', wraps=snapshot._encoded) as encode:
                self.assertEqual(snapshot.index_hash(files, blocks=blocks), expected)
                self.assertEqual(encode.call_count, count)
        for size in (True, 1.0):
            files['1']['bytes'] = size
            with self.assertRaisesRegex(ValueError, 'inventory entry'):
                snapshot.index_hash(files, blocks=blocks)

    def test_predecessor_gap_discards_blocks_and_verifies_inventory_from_git(self):
        stream = Mock()
        source = Mock(git=stream.git)
        stream.view.return_value.inventory.return_value = {}
        series = dict(git_history=stream, index_blocks=Mock())
        previous = dict(tree='new', files=0, index_sha256='wrong')
        row = dict(series=series, preceding=previous)
        with self.assertRaisesRegex(ValueError, 'inventory differs from Git'):
            history.project(None, None, row, {}, None, {}, None, source, dict(tree='old', dump=()), {}, None)
        self.assertNotIn('index_blocks', series)

    def test_continuation_consumes_only_matching_restored_inventory_and_checks_digest(self):
        for tree in ('same', 'other'):
            stream = Mock()
            source = Mock(git=stream.git)
            before = stream.view.return_value
            before.tree = 'same'
            before.inventory.return_value = {}
            series = dict(git_history=stream, restored_inventory=(tree, {}))
            row = dict(series=series, preceding=dict(tree='same', files=0, index_sha256='wrong'))
            with self.assertRaisesRegex(ValueError, 'inventory differs from Git'):
                history.project(None, None, row, {}, None, {}, None, source, dict(tree='old', dump=()), {}, None)
            self.assertEqual(before.inventory.call_count, int(tree != 'same'))
            self.assertNotIn('restored_inventory', series)

    def test_save_rechecks_values_and_restore_discards_cached_blocks(self):
        from crs_tools.workspace.environment_resume import Exports
        git = Mock()
        git.execute.return_value.stdout = b''
        exports = Exports(git, dict(environment='test'), None)
        files = {'A.xml': dict(bytes=1, sha256='a'*64)}
        blocks = history.snapshot.IndexBlocks()
        meta = dict(files=1, index_sha256=history.snapshot.index_hash(files, blocks=blocks))
        stream = Mock()
        row = dict(kind='cf', path='src/cf', historical=True, repository_version='v',
                   series=dict(git_history=stream, index_blocks=blocks, prior_dump=object()))
        files['A.xml']['sha256'] = 'b'*64
        with patch.object(exports, '_matches', return_value=True):
            with self.assertRaisesRegex(ValueError, 'differs from its file inventory'):
                exports.save(row, (meta, None, files), {}, None, None)
        stream.checkpoint.assert_not_called()
        ref = exports._ref(row)
        exports._remember(ref, 'oid')
        with patch.object(exports, '_restore', return_value=(meta, {})):
            self.assertIsNotNone(exports.restore(row))
        self.assertNotIn('index_blocks', row['series'])
        self.assertNotIn('prior_dump', row['series'])


class Receipts(TestCase):
    def test_receipt_keeps_original_fields_and_omits_later_addition(self):
        old = history.blocks(dump(('A','1'),('B','2')))
        new = history.blocks(dump(('A','3'),('B','4'),('C','5')))
        self.assertEqual(history.delta.merge_dump(old,new,{'B':'4'*40}),dump(('A','1'),('B','4')))
        self.assertEqual(history.delta.merge_dump(old,new,{'C':'5'*40}),dump(('A','1'),('B','2'),('C','5')))
        self.assertEqual(history.delta.merge_dump(old,new,{'A':'6'*40}),
                         dump(('A','3'),('B','2')).replace(b'3'*40,b'6'*40))

    def test_sections_and_versions_use_one_parse_per_document(self):
        old = dump(('A','1'),('B','2'))
        end = dump(('C','4'),('B','3'),('A','5'),('D','6'))
        with patch.object(history.ET, 'fromstring', wraps=history.ET.fromstring) as parse:
            prior, target = history.blocks(old), history.blocks(end)
            first, step = history.merge_blocks(prior, target, {'B':'3'*40})
            second, result = history.merge_blocks(step, target, {'C':'4'*40})
            self.assertEqual([call.args[0] for call in parse.call_args_list], [old, end, first, second])
        self.assertEqual(first, dump(('B','3'),('A','1')))
        self.assertEqual(second, dump(('C','4'),('B','3'),('A','1')))
        self.assertEqual(step, history.blocks(first))
        self.assertEqual(result, history.blocks(second))
        self.assertIs(result[1]['A'], prior[1]['A'])
        self.assertIs(result[1]['B'], target[1]['B'])

    def test_receipt_parses_only_selected_sections_in_target_order(self):
        old = dump(('A','1'),('B','2'))
        end = dump(('C','4'),('B','3'),('A','5'),('D','6'))
        with patch.object(history.ET, 'fromstring', wraps=history.ET.fromstring) as parse:
            prior, target = history.blocks(old, history=True), history.blocks(end)
            first, step = history.merge_blocks(prior, target, {'B':'3'*40})
            second, result = history.merge_blocks(step, target, {'A':'5'*40, 'C':'4'*40})
            self.assertEqual([call.args[0] for call in parse.call_args_list],
                             [old, end, dump(('B','3')), dump(('C','4'),('A','5'))])
        self.assertEqual(first, dump(('B','3'),('A','1')))
        self.assertEqual(second, dump(('C','4'),('B','3'),('A','5')))
        self.assertEqual(step, history.blocks(first))
        self.assertEqual(result, history.blocks(second))
        for checked in (prior, step, result):
            for index in (1, 3, 4):
                with self.assertRaises(TypeError):
                    checked[index]['A'] = 'other'

    def test_nested_edit_with_same_version_and_future_fields(self):
        old = dump(('A','1'),('B','2'))
        target = dump(('A','1'),('B','3')).replace(b'Attribute.F1', b'Attribute.Renamed')
        previous, current = history.blocks(old, history=True), history.blocks(target)
        with patch.object(history.ET, 'fromstring', wraps=history.ET.fromstring) as parse:
            raw, merged = history.merge_blocks(previous, current, {'A':'1'*40})
            parse.assert_called_once_with(dump(('A','1')).replace(b'Attribute.F1', b'Attribute.Renamed'))
        self.assertEqual(raw, old.replace(b'Attribute.F1', b'Attribute.Renamed'))
        self.assertEqual(merged, history.blocks(raw))
        self.assertEqual(history.merge_blocks(merged, current, {})[0], raw)

    def test_uncertain_boundaries_use_full_validation(self):
        old = dump(('A','1'),('B','2'))
        new = dump(('A','3'),('B','4'))
        def unusual(raw):
            return raw.replace(b'</Metadata>', b'</Metadata><!--extra-->', 1)
        for before, after in ((unusual(old), new), (old, unusual(new))):
            previous, current = history.blocks(before, history=True), history.blocks(after)
            with patch.object(history.ET, 'fromstring', wraps=history.ET.fromstring) as parse:
                raw, merged = history.merge_blocks(previous, current, {'A':'3'*40})
                parse.assert_called_once_with(raw)
            self.assertEqual(merged, history.blocks(raw))
            self.assertEqual(raw, history.delta.merge_dump(history.blocks(before),current,{'A':'3'*40}))

    def test_history_refuses_missing_section_and_invalid_selected_version(self):
        previous = history.blocks(dump(('A','1'),('B','2')), history=True)
        target = history.blocks(dump(('A','3'),('B','4')))
        with self.assertRaisesRegex(ValueError, 'versions'):
            history.merge_blocks(previous, target, {'A':'g'*40})
        del target[1]['B']
        with self.assertRaisesRegex(ValueError, 'versions'):
            history.merge_blocks(previous, target, {'A':'3'*40})

    def test_history_self_closing_stream_and_ambiguous_nested_registration(self):
        old = dump(('A','1'),('B','2'))
        previous = history.blocks(old, history=True)
        target = history.blocks(dump(('A','3'),('B','4')))
        left, right = target[1]['A']
        target[1]['A'] = left, b'"/>\r\n'
        with patch.object(history.ET, 'fromstring', wraps=history.ET.fromstring) as parse:
            raw, merged = history.merge_blocks(previous, target, {'A':'3'*40})
            self.assertNotIn(b'Document.B', parse.call_args.args[0])
        self.assertEqual(merged, history.blocks(raw))
        self.assertIn(b'Document.B.Attribute.F2', raw)
        target[1]['A'] = left, right.replace(b'id="fieldA"', b'id="B" configVersion="'+b'1'*40+b'"')
        with self.assertRaises(ValueError):
            history.merge_blocks(merged, target, {'A':'3'*40})

    def test_prior_sections_bound_to_tree_digest_and_verified_git_bytes(self):
        from hashlib import sha256
        original, changed = dump(('A','1')), dump(('A','2'))
        before = Mock(tree='old')
        before.blob.return_value = original
        file = dict(bytes=len(original), sha256=sha256(original).hexdigest())
        sections = history.blocks(original, history=True)
        cached = ('old', original, sections)
        series = dict(prior_dump=cached)
        with patch.object(history, 'blocks', wraps=history.blocks) as split:
            self.assertIs(history._prior_dump(before, file, series), sections)
            before.verify_blob.assert_called_once_with(history.delta.DUMP, original)
            before.blob.assert_not_called()
            split.assert_not_called()
            self.assertNotIn('prior_dump', series)
            before.tree = 'restored'
            series['prior_dump'] = cached
            self.assertEqual(history._prior_dump(before, file, series), sections)
            split.assert_called_once_with(original, history=True)
            before.blob.assert_called_once_with(history.delta.DUMP)
            before.tree = 'old'
            before.blob.return_value = changed
            with self.assertRaisesRegex(ValueError, 'modified'):
                history._prior_dump(before, file, series)
            file['sha256'] = sha256(changed).hexdigest()
            self.assertEqual(history._prior_dump(before, file, series), history.delta.blocks(changed))
            self.assertEqual(split.call_count, 2)

    def test_bad_cached_dump_fails_without_reading_another_copy(self):
        from hashlib import sha256
        raw = dump(('A','1'))
        before = Mock(tree='same')
        file = dict(bytes=len(raw), sha256=sha256(raw).hexdigest())
        for wrong in (raw[:-1], dump(('A','2'))):
            series = dict(prior_dump=('same', wrong, history.blocks(raw, history=True)))
            with self.assertRaisesRegex(ValueError, 'modified'):
                history._prior_dump(before, file, series)
            self.assertNotIn('prior_dump', series)
        before.verify_blob.assert_not_called()
        before.blob.assert_not_called()

    def test_merged_inventory_checks_real_xml_even_if_versions_match(self):
        base = history.blocks(dump(('A','1')), history=True)
        target = history.blocks(dump(('A','2')))
        left, right = target[1]['A']
        target[1]['A'] = left.replace(b'Document.A', b'Document.Z'), right
        with self.assertRaisesRegex(ValueError, 'registrations'):
            history.merge_blocks(base, target, {'A':'2'*40})
        target[1]['A'] = left.replace(b'id="A"', b'id="B"'), right
        with self.assertRaisesRegex(ValueError, 'versions'):
            history.merge_blocks(base, target, {'A':'2'*40})

    def test_shared_parser_still_rejects_unsafe_format_and_duplicates(self):
        raw = dump(('A','1'))
        snapshot = history.delta.export_snapshot
        self.assertEqual(snapshot.version_map({history.delta.DUMP:raw}), {'A':'1'*40})
        for bad in (raw.replace(b'Hierarchical', b'Flat'), raw.replace(b'1'*40,b'Z'*40),
                    dump(('A','1'),('A','2')), raw.replace(b'<ConfigDumpInfo',b'<!DOCTYPE X><ConfigDumpInfo')):
            with self.assertRaises(ValueError):
                history.blocks(bad)
            with self.assertRaises(ValueError):
                snapshot.version_map({history.delta.DUMP:bad})
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            history.blocks(raw.replace(b'Document.A', b'Document...A'))

    def test_template_requires_exact_owner_payload_and_inventory(self):
        delta = history.delta
        full = dump(('A','1'),('T','2'),('B','3')).replace(b'Document.T',b'Document.A.Template')
        reduced = dump(('A','1'),('B','3'),('C','4'))
        expected = dump(('A','1'),('T','2'),('B','3'),('C','4')).replace(b'Document.T',b'Document.A.Template')
        state = dict(objects={'A':dict(externals={'T':'version'})},
                     entries={'A':'body','T':'payload'},packed_entries={'A':'a','T':'t'})
        inv = delta.designer_inventory(full)
        plan = delta._templates(full, inv, state, state)
        self.assertEqual(plan[1], {'A':'T'})
        self.assertEqual(delta._restore_templates(reduced,plan),expected)
        for bad in (full, dump(('A','2'),('B','3')), reduced.replace(b'fieldA',b'fieldX'),
                    reduced.replace(b'2.20',b'2.21'), dump(('B','3'))):
            with self.assertRaises(ValueError):
                delta._restore_templates(bad,plan)
        for change in (dict(entries={'A':'body','T':'other'}),dict(packed_entries={'A':'a','T':'different'}),
                       dict(objects={'A':dict(externals={'T':'another'})})):
            self.assertIsNone(delta._templates(full,inv,state,dict(state,**change)))

    def test_ambiguous_or_moved_inventory_stops(self):
        old = history.blocks(dump(('A','1')))
        with self.assertRaises(ValueError):
            history.blocks(dump(('A','1'),('A','2')))
        with self.assertRaises(ValueError):
            history.delta.merge_dump(old,history.blocks(dump(('A','2')).replace(b'Document.A',b'Document.Z')), {})
        with self.assertRaises(ValueError):
            history.delta.merge_dump(old,old,{'B':'5'*40})
        with self.assertRaises(ValueError):
            history.blocks(dump(('A','1')).replace(b'\r\n',b''))

    def test_historical_platform_projection_checks_packed_not_decoded_hashes(self):
        from pathlib import Path
        from uuid import uuid4
        oid = 'A'
        prev = history.blocks(dump(('A','1')))
        end = history.blocks(dump(('A','3')))
        packed = {'A':dict(bytes=3,sha256='d'*64)}
        state = dict(objects={},entries={'A':'b'*64},packed_entries=packed)
        values = {'A':b'raw'}
        records = {'A':dict(local=str(uuid4()),externals={})}
        versions = history.cf_versions.expected_versions(dict(objects=records))
        target = dump(('A','3')).replace(b'3'*40,versions['A'].encode())
        with patch.object(history,'frozen_bytes',return_value=b'xml'), \
                patch.object(history.delta,'_declarations',return_value=({},set())), \
                patch.object(history.native,'inflated_fingerprint',return_value=(5,'a'*64)), \
                patch.object(history.cf_records,'read_records',return_value={'root':b'r','version':b'v'}), \
                patch.object(history.cf_records,'replace_records') as replace, \
                patch.object(history.delta,'project',return_value={history.delta.DUMP:target}):
            view = Mock(state=dict(objects=records,entries={oid:'a'*64}),packed=values)
            output, merged = history._project(None,{},state,Path('base.cf'),prev,records,values,{},Path('work'),
                    dict(dump=end,files={'Documents/A.xml':{}},permitted=set()),context_at=lambda:view)
        self.assertEqual(merged, history.blocks(output[history.delta.DUMP]))
        self.assertEqual(replace.call_args.kwargs['expected_source'],packed)
        self.assertEqual(output[history.delta.DUMP],target)
        self.assertEqual(state['entries'][oid],'b'*64)

    def test_hash_reuse_is_limited_to_verified_blobs_in_one_sync(self):
        from crs_tools.workspace.git_baseline import Tree, inventory_scope
        from io import BytesIO
        git = Mock()
        listing = b'100644 blob ' + b'a'*40 + b'\tfile.xml\x00'
        git.execute.return_value.stdout = listing
        def read(entries, consume):
            for name, oid in entries:
                consume(name, BytesIO(b'ok'), 2)
        git.read_blobs.side_effect = read
        before, after = Tree(git,'1'*40), Tree(git,'2'*40)
        with inventory_scope():
            expected = before.inventory()
            self.assertEqual(after.inventory(), expected)
            self.assertEqual(git.read_blobs.call_args.args[0], [])
            git.execute.return_value.stdout = listing.replace(b'a'*40,b'b'*40)
            after.inventory()
            self.assertTrue(git.read_blobs.call_args.args[0])
        with inventory_scope():
            after.inventory()
            self.assertTrue(git.read_blobs.call_args.args[0])

    def test_preflight_checks_pin_without_requiring_platform(self):
        prior = dict(tree='1'*40, platform='8.3.27.1936', root_id='root', repository_id='repo')
        pin = dict(prior, kind='complete', git_xml={})
        with patch.object(history.git_baseline.Tree, 'blob', return_value=dump(('A','1'))), \
                patch('crs_tools.cache.baseline_state.header', return_value=pin), \
                patch.object(history.delta, 'exporter', side_effect=AssertionError):
            self.assertIsNone(history.preflight('git', prior, dict(cache_directory='cache')))
            pin['repository_id'] = 'another'
            self.assertEqual(history.preflight('git', prior, dict(cache_directory='cache')),
                             'incompatible_historical_baseline')

    def test_preflight_missing_dump_blocks_before_baseline(self):
        git = Mock()
        git.head.return_value='parent'
        prev = dict(number=1,coverage='complete',tree='old')
        cfg = dict(environment='dev',components={'src/cf':'main'},document={'repositories':{'main':{}}})
        with patch.object(history.git_baseline.Tree,'blob',side_effect=ValueError()):
            reason = history.preflight('git',dict(tree='1'*40),{})
        self.assertEqual(reason,'missing_historical_inventory')
        with patch.object(history.git_baseline.Tree,'blob',return_value=b'<not-a-dump/>'):
            self.assertEqual(history.preflight('git',dict(tree='1'*40),{}),'unsupported_historical_inventory')
        probe = Mock(return_value=dict(number=3,revisions=[{},{}],repository_id='id',history_block=reason))
        prepare = Mock()
        with patch.object(sync.agent_environment,'local_snapshot',return_value=(git,'parent',{'src/cf':prev})), \
                patch.object(sync.agent_environment,'component_action',return_value='refresh'):
            plan = sync.synchronize(cfg, {}, probe, None, CLIError)
            self.assertFalse(plan['ready'])
            self.assertEqual(plan['components'][0]['reason'],'missing_historical_inventory')
            with self.assertRaisesRegex(CLIError,'missing_historical_inventory'):
                sync.synchronize(cfg,dict(dry_run=False),probe,None,CLIError,prepare_main=prepare)
        prepare.assert_not_called()


def plan(n, commit='base', prefix='2'):
    versions = [dict(number=i,repository_version=prefix if i==2 else str(i),date='2026-01-01')
                for i in range(2,n+1)]
    return dict(commit=commit,ready=True,components=[dict(path='src/cf',profile='main',action='refresh',
                repository_id='r',repository_version=str(n),number=n,previous_number=1,revisions=versions)])


class Retry(TestCase):
    def run_sync(self, plans, effects):
        self.prepare = Mock(side_effect=effects)
        with patch.object(sync,'preview',side_effect=plans), patch.object(sync,'publish_plan',return_value={}) as publish:
            self.publish = publish
            return sync.synchronize({},dict(dry_run=False,expected_commit='base'),None,None,CLIError,prepare_main=self.prepare)

    def test_translated_advance_rechecks_and_publishes_once(self):
        error = CLIError('backend_error','failed')
        error.__cause__ = RepositoryAdvanced()
        result = self.run_sync([plan(2),plan(3)], [error,{}])
        self.assertTrue(result['replanned'])
        self.assertEqual(self.prepare.call_count,2)
        self.publish.assert_called_once()
        self.assertEqual([r['number'] for _,r in self.publish.call_args.kwargs['revisions']],[2,3])

    def test_never_retry_generic_failure_or_loop(self):
        with self.assertRaises(ValueError):
            self.run_sync([plan(2)], [ValueError('Repository changed during object read')])
        self.assertEqual(self.prepare.call_count,1)
        with self.assertRaises(RepositoryAdvanced):
            self.run_sync([plan(2),plan(3)], [RepositoryAdvanced(),RepositoryAdvanced()])
        self.assertEqual(self.prepare.call_count,2)
        self.publish.assert_not_called()

    def test_no_retry_for_changed_branch_history_or_unchanged_tip(self):
        for second in (plan(3,'other'),plan(3,prefix='replaced'),plan(2)):
            with self.assertRaises(ValueError):
                self.run_sync([plan(2),second],[RepositoryAdvanced()])
            self.prepare.assert_called_once()
            self.publish.assert_not_called()
