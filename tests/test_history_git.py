"""Real fast-import protocol and private CF revision checkpoints."""
import io
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from crs_tools.workspace import environment_resume, history_git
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

    def test_one_process_exact_payloads_and_explicit_predecessor_after_gap(self):
        changes = {self.name:b'new\0\nreset refs/heads/test\n', 'New.xml':b''}
        expected = self.git.tree(changes, base=self.base)
        other = self.git.tree({self.name:b'other'}, base=self.base)
        with patch.object(self.git, 'command', wraps=self.git.command) as start, self.stream as stream:
            self.assertEqual(stream.view(self.base).blob(self.name), b'old')
            view = stream.project(self.base, changes)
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
        config = dict(environment='test')
        first = environment_resume.Exports(self.git, config, None)
        second = environment_resume.Exports(self.git, config, None)
        name = first.prefix + 'c'*64
        with self.stream, history_git.HistoryGit(self.git) as retry:
            for stream, exports in [(self.stream, first), (retry, second)]:
                tree = stream.project(self.base, {self.name:b'edit'}).tree
                ref, oid = stream.checkpoint(name, dict(tree=tree))
                exports.refs[ref] = oid
                self.assertEqual(self.git.execute('rev-parse', '--verify', ref).stdout.strip(), oid.encode())
        self.assertTrue(first.refs.keys().isdisjoint(second.refs))
        first.finish()
        self.assertEqual(environment_resume.Exports(self.git, config, None).refs, second.refs)
        second.finish()
        self.assertFalse(self.git.execute('for-each-ref').stdout)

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
