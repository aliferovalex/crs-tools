"""Offline checks for shared, immutable cache generations."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import uuid
import zlib

from crs_tools.storage import workspace_index as index


class WorkspaceIndexTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix='crs индекс #')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db = self.root/index.DATABASE
        self.records = {'objects': {'a': {'parent': None}, 'b': {'parent': 'a'}},
                        'entries': {'a.0': '1'}, 'vendor_support': {},
                        'files': {'Объект.xml': {'bytes': 5}}, 'shared_directories': {}}

    def path(self, kind=index.XML):
        folder = self.root/('baselines' if kind == index.XML else 'generations')/uuid.uuid4().hex
        folder.mkdir(parents=True)
        return folder/kind

    def query(self, sql, args=()):
        with closing(sqlite3.connect(self.db)) as db, db:
            return db.execute(sql, args).fetchall()

    def count(self):
        return [self.query('SELECT count(*) FROM '+table)[0][0]
                for table in ('snapshots','blocks','parts')]

    def test_descriptor_index_is_optional_and_bound_to_one_generation(self):
        first, second = self.path(index.NATIVE), self.path(index.NATIVE)
        old, new = first.parent.name, second.parent.name
        index.store(first, dict(generation=old))
        ids = {'kept','edited','deleted'}
        self.assertEqual(index.descriptions(self.root,old,ids),{})
        index.remember_descriptions(self.root,old,[(key,dict(pos=1)) for key in ids])
        self.assertEqual(index.descriptions(self.root,new,ids),{})
        index.store(second,dict(generation=new),descriptors=[('edited',dict(pos=2))],
                    previous=old,removed=['deleted'])
        self.assertEqual(index.descriptions(self.root,new,ids),{'kept':dict(pos=1),'edited':dict(pos=2)})
        self.assertEqual(index.descriptions(self.root,old,ids),{})

    def test_one_database_shared_blocks_and_independent_snapshots(self):
        first, second, state = self.path(), self.path(), self.path(index.NATIVE)
        index.store(state, {'entries': {'a.0':'1'}, 'generation': state.parent.name})
        index.write_coverage(first.parent, self.records)
        changed = dict(self.records, files={'Форма.xml':{'bytes':7}})
        index.write_coverage(second.parent, changed)
        self.assertEqual(self.count(), [3,5,9])
        self.assertEqual(index.decode(first, first.read_bytes()), self.records)
        self.assertEqual(index.decode(second, second.read_bytes()), changed)
        self.assertEqual(index.decode(state, state.read_bytes())['generation'], state.parent.name)
        index.release_xml(self.root, first.parent.name)
        self.assertEqual(self.count(), [2,4,5])
        self.assertEqual(index.decode(second, second.read_bytes()), changed)
        with self.assertRaisesRegex(ValueError, 'Missing'):
            index.decode(first, first.read_bytes())
        self.assertEqual(self.query('PRAGMA integrity_check'), [('ok',)])

    def test_keyed_reads_verify_directory_and_load_only_matching_blocks(self):
        path=self.path()
        from itertools import islice
        collision,missing=islice((str(i) for i in range(50000) if index._bucket(str(i))==index._bucket('a')),2)
        data=dict(self.records,objects={'a':1,collision:2,'b':3})
        raw=index.store(path,data)
        with patch.object(index,'_unpack',wraps=index._unpack) as unpack:
            selected=index.decode(path,raw,keyed=index._SECTIONS)
            self.assertEqual(unpack.call_count,0)
            objects=selected['objects']
            self.assertEqual((objects[collision],objects['a']),(2,1))
            self.assertIsNone(objects.get(missing))
            self.assertEqual(unpack.call_count,1)
            self.assertEqual(selected['files']['Объект.xml'],{'bytes':5})
            self.assertEqual(selected['entries']['a.0'],'1')
            self.assertEqual(unpack.call_count,3)
            self.assertEqual(dict(objects),data['objects'])
            self.assertEqual(unpack.call_count,4)
        self.assertEqual(index.resolve_reference(path,data,keyed=index._SECTIONS),data)
        self.query("DELETE FROM parts WHERE section='entries'")
        with self.assertRaisesRegex(ValueError,'snapshot checksum'):
            index.decode(path,raw,keyed=index._SECTIONS)

    def test_keyed_reads_reject_corrupt_selected_blocks_full_reads_check_others(self):
        path=self.path(index.NATIVE)
        raw=index.store(path,self.records)
        selected=index.decode(path,raw,keyed=index._SECTIONS)
        self.query("UPDATE blocks SET payload=? WHERE id IN (SELECT block FROM parts WHERE section='entries')",
                   (zlib.compress(b'{}'),))
        self.assertEqual(selected['objects']['a'],{'parent':None})
        with self.assertRaisesRegex(ValueError,'block checksum'):
            selected['entries'].get('a.0')
        with self.assertRaisesRegex(ValueError,'block checksum'):
            index.decode(path,raw)

    def test_xml_lookup_checks_manifest_marker_critical_files_and_requested_rows(self):
        import hashlib
        from crs_tools.exports import partial_baseline
        path=self.path()
        folder=path.parent
        xml=folder/'xml'
        xml.mkdir()
        binding=dict(repository_id='repo',repository_version='version',root_id='root',
                     cache_generation='generation',cf_sha256='cf')
        files=dict(self.records['files'])
        files['Configuration.xml']={'sha256':hashlib.sha256(b'root').hexdigest()}
        (xml/'Configuration.xml').write_bytes(b'root')
        raw=index.store(path,dict(self.records,files=files,**binding))
        marker=dict(schema=1,baseline_id=folder.name,coverage_sha256=hashlib.sha256(raw).hexdigest())
        manifest=dict(binding,**marker)
        (xml/partial_baseline.MARKER).write_text(json.dumps(marker))
        with patch.object(index,'_unpack',wraps=index._unpack) as unpack:
            data=partial_baseline.lookup(folder,manifest)
            self.assertEqual(data['files']['Объект.xml'],files['Объект.xml'])
            self.assertEqual(unpack.call_count,2)
        with self.assertRaisesRegex(ValueError,'another baseline'):
            partial_baseline.lookup(folder,dict(manifest,repository_id='other'))
        (xml/'Configuration.xml').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'XML was modified'):
            partial_baseline.lookup(folder,manifest)
        (xml/partial_baseline.MARKER).write_text('{}')
        with self.assertRaisesRegex(ValueError,'marker'):
            partial_baseline.lookup(folder,manifest)

    def test_unpublished_write_rolls_back(self):
        first, second = self.path(), self.path()
        ref = index.store(first, self.records)
        before = self.count()
        with patch.object(Path, 'write_bytes', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                index.store(second, dict(self.records, files={'new': {}}))
        self.assertEqual(self.count(), before)
        self.assertEqual(index.decode(first, ref), self.records)
        self.assertFalse(second.exists())
        with self.assertRaisesRegex(ValueError, 'database error'):
            index.store(first, {'files': {}})
        self.assertEqual(first.read_bytes(), ref)

    def test_ref_swap_missing_db_and_missing_parts_fail_closed(self):
        first, second = self.path(), self.path()
        ref = index.store(first, self.records)
        with self.assertRaisesRegex(ValueError, 'reference'):
            index.decode(second, ref)
        self.query('DELETE FROM parts WHERE section=?', ('objects',))
        with self.assertRaisesRegex(ValueError, 'snapshot checksum'):
            index.decode(first, ref)
        self.db.rename(self.db.with_suffix('.offline'))
        with self.assertRaisesRegex(ValueError, 'database error'):
            index.decode(first, ref)
        self.assertFalse(self.db.exists())

    def test_damaged_block_neither_read_nor_reused(self):
        first, second = self.path(), self.path()
        ref = index.store(first, self.records)
        for payload in (b'broken', zlib.compress(b'{}')):
            self.query('UPDATE blocks SET payload=? WHERE id=1', (payload,))
            with self.assertRaises(ValueError):
                index.decode(first, ref)
            with self.assertRaises(ValueError):
                index.store(second, self.records)
            self.assertFalse(second.exists())
        self.assertEqual(self.count()[0], 1)

    def test_legacy_generation_still_readable_after_first_sqlite_write(self):
        old = self.path()
        index.write_coverage(old.parent, self.records)
        raw = old.read_bytes()
        self.assertEqual(json.loads(raw), self.records)
        self.assertFalse(self.db.exists())
        index.store(self.path(index.NATIVE), {'objects': {}})
        self.assertEqual(index.decode(old, raw), self.records)
        self.assertEqual(old.read_bytes(), raw)
