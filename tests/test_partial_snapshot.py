"""Only frozen, indexed siblings may supply shared XML branches."""
from pathlib import Path
import copy
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.exports import partial_baseline as partial
from crs_tools.storage import partial_snapshot as snapshot
from crs_tools.cache import repository_cache as native
from crs_tools.storage.frozen_inputs import frozen_bytes, frozen_file


class SharedTreeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.src = self.folder('a')
        self.src.mkdir()
        for name,value in [('Configuration.xml',b'config'),('Roles/A.xml',b'A'),
                           ('Roles/A/Ext/Rights.xml',b'rights'),('Roles/B.xml',b'B'),
                           ('Roles/B/Ext/Rights.xml',b'other'),('Documents/D.xml',b'D')]:
            path = self.src / name
            path.parent.mkdir(exist_ok=True,parents=True)
            path.write_bytes(value)
        self.rows = partial.scan(self.src)
        self.name = 'Roles/A/Ext/Rights.xml'

    def folder(self,letter):
        path = self.root/'baselines'/(letter*32)/'xml'
        path.parent.mkdir(parents=True)
        return path

    def snapshot(self):
        dest = self.folder('b')
        with mock.patch.object(partial,'scan',side_effect=AssertionError('full scan')):
            links,count = snapshot.freeze(self.src,dest,self.rows,{},self.rows,{})
        self.assertEqual(links,{'Documents':'a'*32,'Roles':'a'*32})
        self.assertEqual(count,5)
        rows = copy.deepcopy(self.rows)
        snapshot.bind(rows,links)
        return dest,rows,links

    def test_split_reuse_delete_and_no_chains(self):
        middle, rows, links = self.snapshot()
        self.assertEqual(frozen_bytes(middle,self.name,rows[self.name]),b'rights')
        new = self.folder('c')
        target = {n:dict(row) for n,row in rows.items() if n!='Roles/B.xml'}
        changes = {self.name:b'changed','Roles/C.xml':b'created'}
        for name,raw in changes.items():
            target[name] = dict(bytes=len(raw),sha256=native.digest(raw))
        linked,count = snapshot.freeze(middle,new,rows,changes,target,links)
        self.assertEqual(linked,{'Documents':'a'*32,'Roles/B':'a'*32})
        self.assertEqual(count,2)
        self.assertEqual(partial.scan(new,shared=linked),target)
        self.assertEqual((middle/self.name).read_bytes(),b'rights')
        self.assertEqual((new/self.name).read_bytes(),b'changed')
        self.assertFalse((new/'Roles/B.xml').exists())
        self.assertTrue((middle/'Roles/B.xml').is_file())
        snapshot.bind(target,linked)
        last = self.folder('d')
        final, _ = snapshot.freeze(new,last,target,{},target,linked)
        self.assertEqual(final['Roles/B'],'a'*32)
        self.assertEqual(final['Roles/A'],'c'*32)
        self.assertEqual(partial.scan(last,shared=final),target)
        shutil.rmtree(middle.parent)
        self.assertEqual((last/self.name).read_bytes(),b'changed')
        self.assertTrue((self.src/'Roles/B.xml').exists())

    def test_unrelated_file_not_read_until_selected(self):
        (self.src/self.name).write_bytes(b'broken')
        dest,rows,links = self.snapshot()
        with self.assertRaises(ValueError):
            frozen_file(dest,self.name,rows[self.name])
        with self.assertRaises(ValueError):
            frozen_bytes(dest,self.name,rows[self.name])
        self.assertNotEqual(partial.scan(dest,shared=links),rows)
        with self.assertRaises(ValueError):
            snapshot.freeze(dest,self.folder('c'),rows,{self.name:b'edited'},rows,links)

    def test_redirect_even_to_identical_copy_is_blocked(self):
        dest,rows,links = self.snapshot()
        replacement = self.root/'unexpected'
        shutil.copytree(self.src/'Roles',replacement)
        branch = dest/'Roles'
        if os.name=='nt':
            branch.rmdir()
        else:
            branch.unlink()
        snapshot._join(replacement,branch)
        with self.assertRaises(ValueError):
            frozen_file(dest,self.name,rows[self.name])
        with self.assertRaises(ValueError):
            partial.scan(dest,shared=links)
        with self.assertRaises(ValueError):
            partial.scan(dest)
        self.assertEqual((replacement/'A.xml').read_bytes(),b'A')

    def test_reject_overlaps_and_bad_origin(self):
        for links in ({'Roles':'../outside'}, {'Roles':'a'*32,'Roles/B':'a'*32},
                      {'../Roles':'a'*32}, {'Missing':'a'*32}):
            with self.assertRaises(ValueError):
                snapshot.bind(dict(self.rows),links)

    @unittest.skipUnless(shutil.which('git'),'Git is required')
    def test_git_import_checks_provenance(self):
        from crs_tools.workspace.git_repository import Git
        from crs_tools.workspace import environment_snapshot
        git=Git(self.root/'repo.git','storage/test')
        git.initialize()
        dest,rows,links=self.snapshot()
        actual=environment_snapshot.import_tree(git,dest,rows)
        self.assertEqual(actual,environment_snapshot.import_tree(git,self.src,self.rows))
        with self.assertRaises(ValueError):
            environment_snapshot.import_tree(git,dest,self.rows)
