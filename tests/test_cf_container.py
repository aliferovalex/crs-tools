"""Read upstream-produced CF fixtures and preserve native protocol text."""
import base64
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zlib
import hashlib
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.formats import cf_container as cf
from crs_tools.formats import cf_records
from crs_tools.formats import native_metadata as s
from crs_tools.runtime import resource_limits


class ContainerTests(unittest.TestCase):
    def test_packed_replacement_preserves_opaque_members_in_both_formats(self):
        for wide in (False,True):
            with self.subTest(wide=wide),tempfile.TemporaryDirectory() as directory:
                source=Path(directory)/'source.cf';target=Path(directory)/'target.cf'
                image=dict(root=b'{2,0}',version=b'{1,0}',versions=b'{1,0}',body=b'old',removed=b'deleted',opaque=b'large unknown payload '*10000)
                cf_records.write_cf(source,image);original=source.read_bytes();fingerprints,_=cf_records.record_fingerprints(source)
                updates=dict(body=b'new',added=b'created');decode=s.inflate;packed=s.compress(image['opaque'])
                def inflate(raw):
                    if raw==packed:raise AssertionError('Unchanged opaque record decoded')
                    return decode(raw)
                with mock.patch.object(cf_records,'FORMAT15_OFFSET_LIMIT',1 if wide else 2**31-1),\
                     mock.patch.object(s,'inflate',side_effect=inflate),resource_limits.scope(dict(record_bytes=1024)),\
                     mock.patch.object(tempfile,'TemporaryFile',wraps=tempfile.TemporaryFile) as temporary:
                    result=cf_records.replace_records(source,target,updates,{'removed'},expected_source=fingerprints,file_backed=True)
                self.assertEqual(temporary.call_count,len(updates)+1)
                self.assertEqual(result['opaque'],fingerprints['opaque']);self.assertEqual(source.read_bytes(),original)
                expected=dict(image,**updates);expected.pop('removed');self.assertEqual(cf_records.read_cf(target),expected)
                with target.open('rb') as stream:self.assertEqual(cf_records.primary_container_offset(stream),cf_records.FORMAT16_BASE_OFFSET if wide else 0)

    def test_packed_replacement_refuses_existing_outputs_and_changed_source_proofs(self):
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'source.cf';target=Path(directory)/'mine.cf'
            cf_records.write_cf(source,dict(root=b'root',version=b'version',versions=b'versions',opaque=b'content'))
            target.write_bytes(b'user data')
            for path in (source,target):
                with self.assertRaisesRegex(ValueError,'new and separate'):cf_records.replace_records(source,path,{})
            self.assertEqual(target.read_bytes(),b'user data')
            fingerprints,_=cf_records.record_fingerprints(source);fingerprints['opaque']['sha256']='0'*64
            with self.assertRaisesRegex(ValueError,'packed CF record changed'):
                cf_records.replace_records(source,Path(directory)/'rejected.cf',{},expected_source=fingerprints)

    def test_packed_replacement_rejects_missing_or_overlapping_removals_and_service_loss(self):
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'source.cf';cf_records.write_cf(source,dict(root=b'root',version=b'version',versions=b'versions'))
            for updates,removed in [({},['missing']),({},['versions']),({'version':b'new'},['version'])]:
                with self.subTest(removed=removed),self.assertRaises(ValueError):
                    cf_records.replace_records(source,Path(directory)/'target.cf',updates,removed)
            self.assertFalse((Path(directory)/'target.cf').exists())

    def test_single_large_block_is_consumed_in_bounded_chunks(self):
        class Bounded(io.BytesIO):
            def read(self,count=-1):
                if count<0 or count>cf.READ_CHUNK_SIZE:raise AssertionError('Unbounded CF read')
                return super().read(count)
        for cls in (cf.Container,cf.Container64):
            with self.subTest(format=cls.__name__):
                container=cls();raw=b'opaque'*(cf.READ_CHUNK_SIZE//2)
                stream=io.BytesIO(bytes(container.header_size));container.file=stream
                cf.Document(container).write_block(io.BytesIO(raw),doc_size=len(raw),offset=container.header_size)
                data=Bounded(stream.getvalue())
                chunks=list(cf.Document(container).read_chunk(data,container.header_size))
                self.assertEqual(b''.join(chunks),raw)
                self.assertGreater(len(chunks),1)
                self.assertLessEqual(max(map(len,chunks)),cf.READ_CHUNK_SIZE)

    def test_packed_fingerprints_do_not_decode_opaque_members(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'source.cf'
            image=dict(root=b'{2,0}',version=b'{1,0}',versions=b'{1,0}',opaque=b'unknown content '*100000)
            cf_records.write_cf(path,image);decode=s.inflate
            opaque=s.compress(image['opaque'])
            def inflate(raw):
                if raw==opaque:raise AssertionError('Unselected payload decoded')
                return decode(raw)
            with mock.patch.object(s,'inflate',side_effect=inflate):fingerprints,service=cf_records.record_fingerprints(path)
            self.assertEqual(service,{key:image[key] for key in ('root','version','versions')})
            self.assertEqual(fingerprints['opaque']['sha256'],hashlib.sha256(opaque).hexdigest())

    def test_selected_records_do_not_decode_other_members_or_accept_missing_names(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'selected.cf'
            image=dict(root=b'{2,0}',version=b'{1,0}',versions=b'{1,0}',chosen=b'{1,"chosen"}',opaque=b'untouched')
            cf_records.write_cf(path,image);decode=s.inflate
            def inflate(raw):
                if raw==s.compress(image['opaque']):raise AssertionError('Unselected record decoded')
                return decode(raw)
            with mock.patch.object(s,'inflate',side_effect=inflate):
                self.assertEqual(cf_records.read_records(path,{'chosen'}),{'chosen':image['chosen']})
            with self.assertRaisesRegex(ValueError,'records are absent'):cf_records.read_records(path,{'missing'})

    def test_large_index_chain_ends_at_the_last_data_block(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'many.cf'
            image={str(index):('value '+str(index)).encode() for index in range(500)}
            image.update(root=b'root',version=b'version',versions=b'versions')
            cf_records.write_cf(path,image)
            self.assertEqual(cf_records.read_cf(path),image)
            with path.open('rb') as source:
                container=cf.detect_format(source);container.read_header(source)
                doc=cf.Document(container);block=doc.read_block(source,container.header_size)
                left=block.doc_size-len(block.data);count=1
                while left:
                    block=doc.read_block(source,block.next_block_offset,left)
                    left-=len(block.data);count+=1
                self.assertGreater(count,1)
                self.assertEqual(block.next_block_offset,container.end_marker)

    def test_upstream_format15_and_format16_images_and_local_repacking(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures' / 'cf_containers.json').read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'input.cf'
            normalized = Path(directory) / 'normalized.cf'
            for case in fixture['cases']:
                with self.subTest(format=case['format']):
                    path.write_bytes(zlib.decompress(base64.b64decode(case['container_zlib'])))
                    expected = json.loads(zlib.decompress(base64.b64decode(case['members_zlib'])))
                    expected = {name: base64.b64decode(raw) for name, raw in expected.items()}
                    self.assertEqual(cf_records.read_cf(path), expected)
                    cf_records.write_cf(normalized, expected)
                    self.assertEqual(cf_records.read_cf(normalized), expected)

    def test_document_chain_reads_continuations_and_rejects_cycles_and_truncation(self):
        for container_class in (cf.Container, cf.Container64):
            for next_offset, payload, succeeds in ((200, b'def', True), (16, b'def', False), (200, b'd', False)):
                with self.subTest(format=container_class.__name__, next_offset=next_offset, payload=payload):
                    container = container_class()
                    container.file = io.BytesIO(b'\0' * 300)
                    doc = cf.Document(container)
                    doc.write_block(io.BytesIO(b'abc'), doc_size=6, offset=container.header_size,
                                    next_block_offset=next_offset)
                    doc.write_block(io.BytesIO(payload), doc_size=0, offset=200,
                                    next_block_offset=container.header_size)
                    if succeeds:
                        self.assertEqual(doc.read(container.file, container.header_size), b'abcdef')
                    else:
                        with self.assertRaises(ValueError):
                            doc.read(container.file, container.header_size)

    def test_truncated_and_invalid_block_headers_are_rejected(self):
        for data in (b'\0' * 16, b'\0' * 80):
            with self.subTest(data=len(data)), self.assertRaises(ValueError):
                cf.Document(cf.Container()).read(io.BytesIO(data), 16)

    def test_native_text_keeps_quotes_base64_linebreaks_and_nested_groups(self):
        long_text = ('Текст "модуля", {данные}\r\n' * 100)
        binary = '#base64:' + 'A' * 72 + '\r\n' + 'B' * 64
        docs = [[s.atom(1), [s.atom(long_text, True), s.atom(binary)], []], [s.atom(0)]]
        expected = '\ufeff{1,\r\n{' + s.render(s.atom(long_text, True)) + ',' + binary + '},\r\n{}\r\n},{0}'
        self.assertEqual(s.native_body_bytes(docs), expected.encode('utf-8'))
        self.assertEqual(s.render(s.Parser(expected.lstrip('\ufeff')).documents()[0]), s.render(docs[0]))


if __name__ == '__main__':
    unittest.main()
