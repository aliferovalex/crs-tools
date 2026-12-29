"""Real fast-import protocol and private CF revision checkpoints."""
import io
from pathlib import Path
import shutil
import tempfile
import unittest
from hashlib import sha256
from unittest.mock import patch

from crs_tools.workspace import environment_resume, git_baseline, history_git
from crs_tools.workspace.git_repository import Git


@unittest.skipUnless(shutil.which('git'), 'Git is required')
class HistoryGitTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.git = Git(Path(folder.name)/'xml.git')
        self.git.initialize()
        self.stream = history_git.HistoryGit(self.git)
        self.name = 'CommonModules/Пример модуля/Ext/Module.bsl'
        self.base = self.git.tree({self.name:b'old', 'Configuration.xml':b'root'})
        self.ref = 'refs/crs-sync/'+'a'*64+'/'+'b'*64

    def test_cf_history_shares_checked_blocks_and_rejects_unproven_membership(self):
        snapshot = history_git.snapshot
        root = '12345678-0000-4000-8000-000000000001'
        xml = f'<Metadata><Configuration uuid="{root}"/></Metadata>'.encode()
        first = self.git.tree({'Configuration.xml':xml}, base=self.base)
        source = git_baseline.Tree(self.git, self.git.tree({self.name:b'new'}, base=first))
        target = source.inventory()
        older = git_baseline.Tree(self.git, first).inventory()
        prior = dict(tree=first, files=len(older), index_sha256=snapshot.index_hash(older),
                     platform='8.3.27.1936', root_id=root, repository_id=root)
        args = dict(profile='test', endpoint='tcp://localhost/sample', number=2)
        with self.stream as stream:
            for mode in ('partial', 'complete'):
                stable = mode == 'partial'
                series = dict(git_history=stream)
                data = dict(files=target)
                row = dict(series=series, preceding=prior, repository_version=root)
                with patch.object(self.git, 'read_blobs', wraps=self.git.read_blobs) as read:
                    _, files = git_baseline.history_inventory(row, source, data, stable=stable)
                    read.assert_called_once()
                self.assertEqual(files, older)
                blocks = series['index_blocks']
                with self.assertRaises(TypeError):
                    files[self.name] = target[self.name]
                with self.assertRaises(TypeError):
                    files[self.name]['bytes'] = 1
                files = blocks.advance(files,{self.name:target[self.name]},set())
                meta, _, _ = git_baseline.history_component(row, args, source, files, mode)
                self.assertEqual(meta['index_sha256'], snapshot.index_hash(target))
                row['preceding'] = dict(meta, tree=source.tree)
                with patch.object(git_baseline.Tree, 'inventory_after', side_effect=AssertionError):
                    self.assertIs(git_baseline.history_inventory(row, source, data, stable=stable)[1], files)
                self.assertIs(series['index_blocks'], blocks)
                for field, value in (('coverage','other'),('repository_version','wrong'),
                                     ('number',3),('profile','other'),('repository_id','another')):
                    self.assertFalse(blocks.confirmed(files,source.tree,dict(meta,**{field:value})))
                self.assertFalse(blocks.confirmed(files,first,meta))
                series['cf_inventory'] = files
                row['preceding']['number'] = 3
                with patch.object(git_baseline.Tree,'inventory_after',return_value=older) as rebuild:
                    with self.assertRaisesRegex(ValueError,'inventory differs'):
                        git_baseline.history_inventory(row,source,data,stable=stable)
                    rebuild.assert_called_once()
                series['restored_inventory'] = source.tree, older
                with self.assertRaisesRegex(ValueError, 'inventory differs'):
                    git_baseline.history_inventory(row, source, data, stable=stable)
                self.assertNotIn('index_blocks', series)
            renamed = self.git.tree({'Configuration.xml':xml, 'Other.bsl':b'old'})
            renamed_files = git_baseline.Tree(self.git, renamed).inventory()
            row['preceding'] = dict(prior, tree=renamed, index_sha256=snapshot.index_hash(renamed_files))
            for restore in (False, True):
                if restore:
                    series['restored_inventory'] = renamed, renamed_files
                with self.assertRaisesRegex(ValueError, 'membership changed'):
                    git_baseline.history_inventory(row, source, data, stable=True)

    def test_inventory_after_matches_full_tree_and_reads_only_changed_paths(self):
        tree = environment_resume.Tree(self.git, self.base)
        original = tree.inventory()
        renamed = 'CommonModules/Новое имя/Ext/Module.bsl'
        oid = self.git.tree({renamed:b'old', 'Added.xml':b'new'}, base=self.base, removed=[self.name])
        after = environment_resume.Tree(self.git, oid)
        with patch.object(self.git, 'read_blobs', wraps=self.git.read_blobs) as read:
            self.assertEqual(tree.inventory_after(self.base, original), original)
            read.assert_not_called()
            updated = after.inventory_after(self.base, original)
            self.assertEqual({name for name, _ in read.call_args.args[0]}, {renamed, 'Added.xml'})
        self.assertIn(self.name, original)
        self.assertEqual(updated, after.inventory())
        final = environment_resume.Tree(self.git, self.git.tree({renamed:b'edit'}, base=oid))
        self.assertEqual(final.inventory_after(oid, updated), final.inventory())

    def test_inventory_after_rejects_case_collision_and_nonregular_file(self):
        snapshot = history_git.snapshot
        before = environment_resume.Tree(self.git, self.base).inventory()
        blob = self.git.execute('rev-parse', self.base+':Configuration.xml').stdout.decode().strip()
        for name, mode in [('configuration.xml', '100644'), ('link', '120000'), ('exec', '100755')]:
            oid = snapshot._tree(self.git, {'Configuration.xml': ('100644', 'blob', blob),
                                            name: (mode, 'blob', blob)})
            with self.subTest(name=name), self.assertRaises(ValueError):
                environment_resume.Tree(self.git, oid).inventory_after(self.base, before)

    def test_resume_rejects_changed_blob_and_uses_only_exact_verified_predecessor(self):
        snapshot = history_git.snapshot
        uid = '12345678-0000-4000-8000-000000000001'
        root = f'<Metadata><Configuration uuid="{uid}"/></Metadata>'.encode()
        first = self.git.tree({'Configuration.xml':root}, base=self.base)
        second = self.git.tree({self.name:b'new'}, base=first)
        damaged = self.git.tree({self.name:b'bad'}, base=first)
        exports = environment_resume.Exports(self.git, dict(environment='test'), None)
        series = dict(git_history=self.stream)
        row = dict(historical=True, kind='cf', path='src/cf', repository_version=uid,
                   preceding=dict(tree=self.base), series=series)

        def checkpoint(tree, expected):
            files = environment_resume.Tree(self.git, expected).inventory()
            meta = dict(coverage='complete', root_id=uid, files=len(files), index_sha256=snapshot.index_hash(files))
            saved = dict(exports._context(row), component=meta, tree=tree, verification={})
            oid = snapshot._oid(self.git, 'hash-object', '-w', '--stdin', input=snapshot._encoded(saved))
            return snapshot._tree(self.git, {'metadata': ('100644', 'blob', oid), 'xml': ('040000', 'tree', tree)})

        one, two, bad = checkpoint(first, first), checkpoint(second, second), checkpoint(damaged, second)
        with patch.object(exports, '_matches', return_value=True):
            self.assertIsNotNone(exports._restore(row, one))
            row['preceding']['tree'] = first
            with patch.object(environment_resume.Tree, 'inventory', side_effect=AssertionError):
                self.assertIsNone(exports._restore(row, bad))
                self.assertEqual(series['restored_inventory'][0], first)
                self.assertIsNotNone(exports._restore(row, two))
            self.assertEqual(series['restored_inventory'][0], second)
            with patch.object(environment_resume.Tree, 'inventory_after', side_effect=AssertionError):
                self.assertIsNotNone(exports._restore(row, one))

    def test_one_process_exact_payloads_and_explicit_predecessor_after_gap(self):
        changes = {self.name:b'new\0\nreset refs/heads/test\n', 'New.xml':b''}
        expected = self.git.tree(changes, base=self.base)
        other = self.git.tree({self.name:b'other'}, base=self.base)
        files = environment_resume.Tree(self.git, self.base).inventory()
        with patch.object(self.git, 'command', wraps=self.git.command) as start, self.stream as stream:
            self.assertEqual(stream.view(self.base).blob(self.name), b'old')
            view = stream.project(self.base, changes, files=files)
            self.assertEqual(view.tree, expected)
            for path,raw in changes.items():
                self.assertEqual(view.blob(path), raw)
            self.assertEqual(view.blob('Configuration.xml'), b'root')
            ref, oid = stream.checkpoint(self.ref, dict(tree=expected))
            self.assertEqual(stream.project(other, {}).tree, other)
            with self.assertRaisesRegex(ValueError, 'pending'):
                stream.project(other, {})
            self.assertEqual(stream.view(other).blob(self.name), b'other')
            stream.checkpoint(self.ref[:-1]+'c', dict(tree=other))
            self.assertEqual(stream.view(expected).blob(self.name), changes[self.name])
        start.assert_called_once_with('-c', 'fastimport.unpackLimit=0', '-c', 'pack.compression=1',
                                      'fast-import', '--quiet', '--done')
        self.assertEqual(self.git.execute('rev-parse',ref).stdout.strip(), oid.encode())
        self.assertEqual(self.git.execute('rev-parse',oid+':xml').stdout.strip(), expected.encode())
        self.assertEqual(self.git.execute('for-each-ref','refs/heads/','refs/crs-import/').stdout,b'')

    def test_verify_blob_requires_confirmed_tree_and_never_fetches_contents(self):
        name = 'ConfigDumpInfo.xml'
        raw = b'\xef\xbb\xbf<ConfigDumpInfo/>\r\n'
        with self.stream as stream, patch.object(stream, 'blob') as fetch:
            view = stream.project(self.base, {name:raw})
            with self.assertRaisesRegex(ValueError, 'Unconfirmed'):
                view.verify_blob(name, raw)
            stream.checkpoint(self.ref, dict(tree=view.tree))
            view.verify_blob(name, raw)
            fetch.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'differ from Git blob'), history_git.HistoryGit(self.git) as retry:
            retry.view(view.tree).verify_blob(name, raw.replace(b'Info', b'Data'))

    def test_small_checkpoint_stays_packed_only_for_history_import(self):
        self.git.execute('config', '--local', 'fastimport.unpackLimit', '100')
        self.git.execute('config', '--local', 'pack.compression', '9')
        objects = self.git.directory / 'objects'
        packs = set((objects / 'pack').glob('*.pack'))
        with self.stream as stream:
            tree = stream.project(self.base, {self.name:b'packed checkpoint'}).tree
            ref, oid = stream.checkpoint(self.ref, dict(tree=tree))
            self.assertTrue(set((objects / 'pack').glob('*.pack')) - packs)
            blob = self.git.execute('rev-parse', ref + ':xml/' + self.name).stdout.decode().strip()
            for key in (oid, tree, blob):
                self.assertFalse((objects / key[:2] / key[2:]).exists())
            self.assertEqual(self.git.execute('cat-file', 'blob', blob).stdout, b'packed checkpoint')
        self.assertEqual(self.git.execute('config', '--local', 'fastimport.unpackLimit').stdout.strip(), b'100')
        self.assertEqual(self.git.execute('config', 'pack.compression').stdout.strip(), b'9')

    def test_concurrent_attempts_keep_independent_durable_checkpoints(self):
        from crs_tools.workspace.maintenance import checkpoint_retention
        config = dict(environment='test')
        first = environment_resume.Exports(self.git, config, None)
        name = first.prefix + 'c'*64
        with self.stream, history_git.HistoryGit(self.git) as retry:
            for stream in (self.stream, retry):
                if stream is retry:
                    second = environment_resume.Exports(self.git, config, None)
                    self.assertEqual(second.refs, first.refs)
                exports = first if stream is self.stream else second
                tree = stream.project(self.base, {self.name:b'edit'}).tree
                ref, oid = stream.checkpoint(name, dict(tree=tree))
                exports._remember(ref,oid)
                exports._claim(ref,oid,{})
                self.assertEqual(self.git.execute('rev-parse', '--verify', ref).stdout.strip(), oid.encode())
        self.assertTrue(first.claims.keys().isdisjoint(second.claims))
        head = self.git.execute('commit-tree', tree, '-m', 'published').stdout.decode().strip()
        self.git.execute('update-ref', self.git.source_ref, head)
        checkpoint_retention.git_only(self.git, head, 'test', second.claims)
        self.assertEqual(environment_resume.Exports(self.git, config, None).refs, first.refs)
        checkpoint_retention.git_only(self.git, head, 'test', first.claims)
        self.assertFalse(environment_resume.Exports(self.git, config, None).refs)
        self.assertEqual(self.git.head(), head)

    def test_move_then_edit_reuses_blobs_and_recovers_exact_predecessor(self):
        new = self.name.replace('Пример модуля','Новый модуль')
        extra = 'Other.xml'
        expected = self.git.tree({new:b'old', extra:b'root', 'Configuration.xml':b'after'})
        files = environment_resume.Tree(self.git, self.base).inventory()
        with self.stream as stream:
            self.assertEqual(stream.view(self.base).blob(self.name), b'old')
            pipe = stream.proc.stdin
            with patch.object(pipe, 'write', wraps=pipe.write) as write:
                view = stream.project(self.base,{new:b'old',extra:b'root','Configuration.xml':b'after'},
                                      moves=[(self.name,new)], files=files)
            self.assertEqual(view.tree, expected)
            sent = [call.args[0] for call in write.call_args_list]
            self.assertEqual([x for x in sent if x in (b'old',b'root',b'after')],[b'after'])
            self.assertEqual(sum(x.startswith(b'M 100644 inline ') for x in sent),1)
            self.assertIn(f'M 100644 {history_git._blob_id(b"root")} xml/Other.xml\n'.encode(),sent)
            stream.checkpoint(self.ref,dict(tree=view.tree))
        with history_git.HistoryGit(self.git) as retry:
            edited = retry.project(expected, {self.name:b'edit'}, moves=[(new,self.name)], removed=[extra])
            self.assertEqual(edited.tree,self.git.tree({self.name:b'edit','Configuration.xml':b'after'}))
            retry.checkpoint(self.ref[:-1]+'1',dict(tree=edited.tree))
        self.assertIsNone(self.git.head())

    def test_missing_inventory_entry_cannot_hide_occupied_destination(self):
        files = environment_resume.Tree(self.git, self.base).inventory()
        del files['Configuration.xml']
        with self.assertRaisesRegex(ValueError, 'Occupied'), self.stream as stream:
            stream.project(self.base, {}, moves=[(self.name,'Configuration.xml')], files=files)
        self.assertIsNone(self.git.head())

    def test_projection_rejects_external_digests_and_forged_move_source(self):
        files = git_baseline.Tree(self.git, self.base).inventory()
        with self.stream as stream:
            for value in (bytearray(b'bad'), (b'bad', files[self.name]), files[self.name]):
                with self.assertRaisesRegex(ValueError, 'immutable bytes'):
                    stream.project(self.base, {self.name:value}, files=files)
            self.assertIsNone(stream.proc)
        files[self.name]['sha256'] = sha256(b'bad').hexdigest()
        with self.assertRaisesRegex(ValueError, 'differs from Git'), history_git.HistoryGit(self.git) as stream:
            stream.project(self.base, {'Other.bsl':b'bad'}, moves=[(self.name,'Other.bsl')], files=files)
        self.assertIsNone(self.git.head())

    def test_finish_uses_one_digest_and_preserves_checkpoint_checks(self):
        from crs_tools.exports.structural_delta import Transition
        from crs_tools.workspace import structural_history as history
        snap = history_git.snapshot
        uid = '12345678-0000-4000-8000-000000000001'
        root = f'<Metadata><Configuration uuid="{uid}"/></Metadata>'.encode()
        args = dict(number=2,profile='test',endpoint='tcp://localhost/sample')
        dest = 'CommonModules/Новый модуль/Ext/Module.bsl'
        for mode in ('partial','complete'):
            initial = {'Configuration.xml':root,self.name:b'old'}
            if mode == 'complete':
                initial['ConfigDumpInfo.xml'] = b'checked by converter'
            base = self.git.tree(initial)
            prior = git_baseline.Tree(self.git,base).inventory()
            previous = dict(tree=base,coverage=mode,files=len(prior),index_sha256=snap.index_hash(prior),
                            repository_id=uid,root_id=uid,platform='8.3.27.1936',repository_version=uid,number=1)
            for move, value in ((False,b'edit'),(True,b'old'),(True,b'edit')):
                name = dest if move else self.name
                expected = dict(initial)
                del expected[self.name]
                expected[name] = value
                target = git_baseline.Tree(self.git,self.git.tree(expected))
                oracle = target.inventory()
                plan = Transition(
                    target=dict(files=oracle,objects={}), removed=set(), moving=set(),
                    paths={self.name:dest}, parents={}, labels={}, plans={}, links=None,
                    added={}, renamed={}, changed=set(), discarded=frozenset(),
                ) if move else None
                with self.subTest(mode=mode,move=move,value=value), history_git.HistoryGit(self.git) as stream:
                    blocks = snap.IndexBlocks()
                    row = dict(series=dict(index_blocks=blocks,git_history=stream),
                               preceding=previous,repository_version=uid)
                    with patch.object(history_git,'sha256',wraps=sha256) as digest, \
                            patch.object(history,'sha256',side_effect=AssertionError,create=True), \
                            patch.object(snap,'index_hash',wraps=snap.index_hash) as checks:
                        result, proof = history.finish(row,args,dict(prior),{name:value},structure=plan)
                        meta, tree, files = result
                        self.assertTrue(snap.matches_inventory(files,meta,blocks=blocks))
                        self.assertEqual(checks.call_count,3 if move else 2)
                        digest.assert_called_once_with(value)
                    self.assertEqual(tree.oid,target.tree)
                    self.assertEqual(files,oracle)
                    self.assertEqual(meta['index_sha256'],snap.index_hash(oracle))
                    stream.checkpoint(self.ref,dict(tree=tree.oid,component=meta,verification=proof))
                    if not move:
                        self.assertEqual(proof,{})
                        with self.assertRaisesRegex(ValueError,'addition'):
                            history.finish(row,args,dict(prior),{dest:value})
                        continue
                    after = dict(meta,tree=tree.oid)
                    self.assertEqual(proof['membership_sha256'],snap.membership_digest(
                        previous,after,{dest},{self.name}))
                    row['verify_final'] = True
                    with patch.object(stream,'project',side_effect=AssertionError('reimport')):
                        final, receipt = history.finish(row,args,dict(prior),{name:value},structure=plan,
                                                        final=target,final_files=oracle)
                        self.assertEqual((final[0],final[1].oid,final[2],receipt),(meta,target.tree,oracle,proof))
                        with self.assertRaisesRegex(ValueError,'differs from final XML'):
                            history.finish(row,args,dict(prior),{name:b'bad'},structure=plan,
                                           final=target,final_files=oracle)

    def test_structural_conflicts_are_rejected_before_import(self):
        for moves, deleted, edits in (
                ([('missing','other')],[],{}), ([(self.name,'Configuration.xml')],[],{}),
                ([(self.name,'configuration.XML')],[],{}), ([(self.name,self.name.lower())],[],{}),
                ([(self.name,'other')],[self.name],{}), ([],['CommonModules'],{}),
                ([(self.name,'Other'),('Configuration.xml','Other')],[],{}),
                ([(self.name,'Other')],[],{'Other/child':b'x'}),
                ([(self.name,'Other')],[],{self.name:b'x'}), ([],['missing'],{}),
                ([(self.name,'CommonModules')],[],{}), ([(self.name,'Other')],[],{'other':b'x'})):
            with self.subTest(moves=moves), self.assertRaises(ValueError):
                self.stream.project(self.base, edits, moves=moves, removed=deleted)
        self.assertIsNone(self.stream.proc)

    def test_bad_paths_and_bad_oid_do_not_start_git(self):
        with self.stream as stream:
            for path in ('../file', 'a\nreset refs/heads/main', '.git/config', 'b"c', 'a\\b'):
                with self.assertRaises(ValueError):
                    stream.project(self.base,{path:b'bad'})
                with self.assertRaises(ValueError):
                    stream.view(self.base).blob(path)
            with self.assertRaises(ValueError):
                stream.project(self.base, {'ABC':b'', 'abc':b''})
            with self.assertRaises(ValueError):
                stream.project('0'*40,{})
        self.assertIsNone(self.stream.proc)

    def test_checkpoint_cannot_substitute_tree_or_ref(self):
        with self.assertRaisesRegex(ValueError,'Unconfirmed'), self.stream as stream:
            stream.project(self.base,{self.name:b'edit'})
            for ref, tree in [(self.ref,self.base), ('refs/heads/main',stream.pending)]:
                with self.assertRaisesRegex(ValueError,'checkpoint'):
                    stream.checkpoint(ref,dict(tree=tree))
        self.assertEqual(self.stream.proc.returncode, 0)
        self.assertFalse(list(self.git.directory.glob('fast_import_crash_*')))
        self.assertFalse(self.git.execute('for-each-ref').stdout)

    def test_terminated_process_prevents_success_but_keeps_confirmed_checkpoint(self):
        with self.assertRaises(ValueError), self.stream as stream:
            tree = stream.project(self.base,{self.name:b'first'}).tree
            ref, oid = stream.checkpoint(self.ref, dict(tree=tree))
            stream.project(tree, {self.name:b'unconfirmed'})
            stream.proc.stdin.close()
            self.assertNotEqual(stream.proc.wait(timeout=10), 0)
        self.assertEqual(self.git.execute('rev-parse',ref).stdout.strip(),oid.encode())
        self.assertEqual(self.git.execute('cat-file','blob',oid+':xml/'+self.name).stdout,b'first')

        self.assertEqual(self.git.execute('for-each-ref', '--format=%(refname)', 'refs/crs-sync/').stdout,
                         ref.encode()+b'\n')
        self.assertFalse(self.git.execute('for-each-ref', 'refs/heads/').stdout)
        with history_git.HistoryGit(self.git) as retry:
            self.assertEqual(retry.view(tree).blob(self.name), b'first')
            next_tree = retry.project(tree, {self.name:b'second'}).tree
            _, next_oid = retry.checkpoint(self.ref[:-1]+'c', dict(tree=next_tree))
        self.assertEqual(self.git.execute('cat-file','blob',next_oid+':xml/'+self.name).stdout,b'second')

    def test_partial_or_wrong_blob_response_is_rejected(self):
        key = b'1'*40
        entry = b'100644 blob '+key+b'\tConfiguration.xml\n'
        for data in (b'',entry.replace(b'100644',b'120000'),entry.replace(b'Configuration',b'Other'),
                     entry+b'2'*40+b' blob 0\n\n',entry+key+b' blob 3\nab',entry+key+b' blob 1\naX'):
            with self.subTest(data=data), patch.object(history_git.subprocess,'Popen') as launch:
                proc = launch.return_value
                proc.stdout,proc.stdin = io.BytesIO(data),io.BytesIO()
                proc.poll.return_value = None
                with self.assertRaises(ValueError), history_git.HistoryGit(self.git) as stream:
                    stream.view(self.base).blob('Configuration.xml')
                proc.kill.assert_called_once()
