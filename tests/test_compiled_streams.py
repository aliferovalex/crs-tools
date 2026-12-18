"""Compiled module payloads and repository stream-version reconciliation."""
import copy,sys,unittest,uuid
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.changes import native_content as n
from crs_tools.formats import native_metadata as s
from test_repository_cache import CHILD as OID, OLD as VERSION, ROOT, docs


class CompiledStreamsTests(unittest.TestCase):
 def run_change(self,before,after,previous,names):
  saved=docs(OID,ROOT,streams=dict.fromkeys(previous,VERSION))
  return n.compiled_stream_changes(copy.deepcopy(saved),saved,b'body',OID,before,after,set(names))
 def test_add_module_preserves_other_streams_without_resending_them(self):
  old=OID+'.3';new=OID+'.0';before={old:b'manager'};after=dict(before,**{new:b'object'})
  result=self.run_change(before,after,[old],[old,new]);rows={r['name']:r for r in result.externals}
  self.assertEqual(rows[old]['action'],0);self.assertEqual(rows[new]['action'],1)
  self.assertEqual(bytes.fromhex(rows[old]['version']),uuid.UUID(VERSION).bytes_le+bytes(4))
  self.assertEqual([(k,s.inflate(v)) for k,v in result.streams],[(new,b'object')])
  self.assertEqual(len(result.docs[0][11]),5)
 def test_edit_clear_and_remove_modules(self):
  name=OID+'.0'
  for final in (b'edited',b''):
   with self.subTest(final=final):
    result=self.run_change({name:b'old'},{name:final},[name],[name])
    self.assertEqual(s.inflate(result.streams[0][1]),final)
    self.assertEqual(result.externals[0]['action'],1)
  result=self.run_change({name:b'old'},{},[name],[name])
  self.assertEqual(result.streams,[]);self.assertEqual(result.externals,[]);self.assertEqual(s.val(result.docs[0][11][0]),'0')
 def test_missing_or_unrequested_source_changes_are_rejected(self):
  name=OID+'.0'
  for reason,before,after,previous,names in [
      ('Missing source compiled stream',{}, {name:b'new'},[name],[name]),
      ('Unrequested compiled stream change',{name:b'old'},{name:b'new'},[name],[]),
      ('Source CF stream is absent',{name:b'old'},{name:b'old'},[],[name])]:
   with self.subTest(reason=reason),self.assertRaisesRegex(ValueError,reason):
    self.run_change(before,after,previous,names)

 def test_invalid_revision_is_rejected_before_stream_comparison(self):
  saved=docs(OID,ROOT)
  saved[0][0]=s.atom(0)
  with self.assertRaisesRegex(ValueError,'Unsupported repository metadata revision'):
   n.compiled_stream_changes(copy.deepcopy(saved),saved,b'body',OID,{},{},set())
if __name__=='__main__':unittest.main()
