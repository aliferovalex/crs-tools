"""Exercise the same owner closure in CF files and incremental, addressed reads."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from crs_tools.build import indexed_cf
from crs_tools.cache import repository_cache as cache
from crs_tools.changes import native_references, partial_cf
from crs_tools.formats import cf_records, native_metadata as native
from crs_tools.metadata import native_object_profiles, native_object_reader
from crs_tools.metadata.metadata_identifiers import class_id
from crs_tools.repository import metadata_context
from crs_tools.runtime import resource_limits
from test_repository_cache import docs


PLATFORM = '8.3.27.1936'


def catalog(oid, owners, form=None):
    layout = native_object_profiles.layout('Catalog', PLATFORM)
    rule = layout['reference_lists']['Owners']
    body = native.Parser(layout['template']).documents()[0]
    body[1][9][1][1][2] = native.atom(oid)
    refs = [native.Parser(rule['item_template'].replace(native.ZERO, key)).documents()[0] for key in owners]
    body[1][12] = [native.atom(0), native.atom(len(refs)), *refs]
    if form:
        body[-1] = [native.atom(class_id('CatalogForm')), native.atom(1), native.atom(form)]
    return native.text_bytes([body])


def header_variant(raw, marker, length):
    body, = native.Parser(raw.decode('utf-8-sig')).documents()
    body[1][0] = native.atom(marker)
    del body[1][length:]
    return body


class CatalogOwnerTests(unittest.TestCase):
    def setUp(self):
        root, role, a, b, c, chart, form, other = (str(uuid4()) for _ in range(8))
        self.root, self.role, self.a, self.b, self.c, self.chart, self.form, self.other = (
            root, role, a, b, c, chart, form, other)
        self.records, self.image = {}, {'root': ('{2,' + root + '}').encode(), 'version': b'1'}
        for oid, kind in [(root,'Configuration'),(role,'Role'),(a,'Catalog'),(b,'Catalog'),
                          (c,'Catalog'),(chart,'ChartOfCharacteristicTypes'),(form,'CatalogForm'),(other,'Catalog')]:
            self.records[oid] = dict(class_id=class_id(kind), parent_id=(b if oid==form else native.ZERO if oid==root else root),
                                     local=str(uuid4()), externals={})
        self.image.update({root:b'root', role:b'role', a:catalog(a,[b,chart,b]), b:catalog(b,[c],form),
                           c:catalog(c,[a,chart]), chart:('{3,{1,0,'+chart+'},"Chart"}').encode(),
                           form:b'child', other:b'unrelated'})
        for oid, content in [(role,a.encode()),(form,b'not selected')]:
            self.records[oid]['externals'][oid+'.0'] = str(uuid4())
            self.image[oid+'.0'] = content
        self.image['versions'] = cache.service_versions(self.image,self.records)
        self.expected = set(self.records) - {other}

    def resolve(self):
        return partial_cf.catalog_context(self.records, self.root, {self.a,self.role,self.root},
                                          lambda k:(None,self.image[k]), PLATFORM)

    def test_mixed_catalog_headers_keep_owner_cycles_and_registered_forms(self):
        for oid, marker, length in ((self.a, 54, 59), (self.b, 56, 61)):
            body = header_variant(self.image[oid], marker, length)
            self.image[oid] = native.text_bytes([body])
        self.assertEqual(self.resolve(), self.expected)

    def test_old_header_keeps_types_and_form_assignments(self):
        layout = native_object_profiles.layout('Catalog', PLATFORM)
        body = header_variant(self.image[self.b], 54, 59)
        body[1][9][1][2] = native.atom('Items', True)
        body[1][21] = native.atom(self.form)
        # A separate, nonempty BasedOn must not contribute owners.
        body[1][32] = header_variant(self.image[self.a], 54, 59)[1][12]
        generated = [str(uuid4()) for _ in range(10)]
        for slot, oid in zip((1, 2, 3, 4, 5, 6, 7, 8, 34, 35), generated):
            body[1][slot] = native.atom(oid)
        before = native.text_bytes([body])
        identity = SimpleNamespace(object_id=self.b, name='Items')
        self.assertEqual(native_references.owner_ids(body, identity, layout), generated)
        self.assertEqual(native_object_reader.assignment_references(
            [body], self.b, 'Catalog', ['DefaultObjectForm'], PLATFORM), {'DefaultObjectForm': self.form})
        self.assertEqual(native_object_reader.catalog_owners(body, self.b, PLATFORM), {self.c})
        self.assertEqual(native.text_bytes([body]), before)

    def test_unknown_header_or_damaged_old_catalog_fails_closed(self):
        for marker, length in ((54, 58), (54, 61), (55, 59), (56, 59), (57, 59)):
            with self.subTest(marker=marker, length=length):
                body = header_variant(self.image[self.a], marker, length)
                with self.assertRaisesRegex(ValueError, 'Unsupported reference type native layout'):
                    native_object_reader.catalog_owners(body, self.a, PLATFORM)
        body = header_variant(self.image[self.a], 54, 59)
        for invalid in (body[:-1], [native.atom(2), *body[1:]]):
            with self.assertRaisesRegex(ValueError, 'Unsupported reference type native layout'):
                native_object_reader.catalog_owners(invalid, self.a, PLATFORM)
        with self.assertRaisesRegex(ValueError, 'identity'):
            native_object_reader.catalog_owners(body, self.b, PLATFORM)
        body[1][12][1] = native.atom(0)
        with self.assertRaisesRegex(ValueError, 'reference list'):
            native_object_reader.catalog_owners(body, self.a, PLATFORM)

    def test_only_addressed_batches_and_no_duplicate_reads(self):
        loaded = {self.root,self.role}
        reads = []
        def ensure(ids):
            self.assertLessEqual(ids, self.expected)
            loaded.update(ids)
        def read(key):
            self.assertIn(key, loaded)
            reads.append(key)
            return None,self.image[key]
        actual = partial_cf.catalog_context(self.records,self.root,loaded,read,PLATFORM,ensure=ensure)
        # No catalogue can be inferred without a direct seed.
        self.assertEqual(actual,{self.root,self.role})
        actual = partial_cf.catalog_context(self.records,self.root,loaded | {self.a},read,PLATFORM,ensure=ensure)
        self.assertEqual(actual,self.expected)
        self.assertEqual(loaded,actual)
        self.assertCountEqual(reads,[self.a,self.b,self.c,self.chart])

    def test_indirect_catalogs_enter_fragment_and_rebind_without_unselected_streams(self):
        data = dict(root_id=self.root,objects={},entries={})
        for oid, rec in self.records.items():
            members = [oid,*rec['externals']]
            data['objects'][oid] = dict(rec, entries=members, definition={'path':oid+'.xml'})
            for k in members:
                data['entries'][k] = dict(owner_id=oid,status='supported')
        for k in cache.SERVICE:
            data['entries'][k] = dict(owner_id=None)
        state = dict(platform=PLATFORM,objects=self.records,entries={k:cache.digest(v) for k,v in self.image.items()})
        args = {self.role:[('--metadata-xml','Role.xml',b'<Role/>')]}
        with TemporaryDirectory() as tmp:
            src, dst = Path(tmp)/'source.cf', Path(tmp)/'fragment.cf'
            cf_records.write_cf(src,self.image)
            names = partial_cf.build(src,dst,data,state,{self.role},args)
            self.assertEqual(set(names),self.expected | set(cache.SERVICE) | {self.role+'.0'})
            review = dict(object_ids=[self.role],fragment_records=names)
            before, after = partial_cf.bind(src,dst,data,state,review,args)
            self.assertEqual(before,after)
            self.assertEqual(review['object_ids'],[self.role])
            self.assertEqual(cf_records.read_records(dst,self.expected),{k:self.image[k] for k in self.expected})

    def test_indexed_role_reads_only_missing_bodies_and_retains_headers(self):
        repository = Mock(spec=['repository_id','check_version','session'])
        repository.repository_id.return_value = 'fixture'
        root, role = self.root, self.role
        edited = {role, role+'.0'}
        headers = {}
        for oid, row in self.records.items():
            description = docs(oid,row['parent_id'],row['local'],row['externals'])
            description[0][2] = native.atom(row['class_id'])
            headers[oid] = description
        _, records, _ = cache._inventory(headers.items())
        data = dict(root_id=root,objects={i:dict(o,entries=[i,*o['externals']]) for i,o in records.items()},
                    entries={key:dict(owner_id=role) for key in edited})
        service = cache.initial_service(root, {}, PLATFORM)
        image = self.image | service
        state = dict(root_id=root, repository_id='fixture', repository_version='rev', platform=PLATFORM,
                     generation='fixture', objects=records, entries={key:cache.digest(raw) for key,raw in image.items()})
        loaded = set()

        def local(directory, source, names, metadata, shared):
            self.assertFalse(names & loaded)
            self.assertLessEqual(names, self.expected | edited)
            loaded.update(names)
            values = {k:native.compress(image[k]) for k in names}
            values.update({k:native.text_bytes(headers[k.split('/')[1]]) for k in metadata})
            return values

        fields = dict(cache.descriptor_fields(headers))
        with (patch.object(indexed_cf,'_local_records',side_effect=local),
              patch.object(indexed_cf.workspace_index,'descriptions',
                           side_effect=lambda folder,gen,ids:{i:fields[i] for i in ids}),
              patch.object(indexed_cf,'_registration',wraps=indexed_cf._registration) as register):
            image, _, current = indexed_cf.fetch(repository,None,state,data,{role},set())
        self.assertEqual(set(current['snapshots']),self.expected)
        self.assertEqual(set(image),self.expected|set(cache.SERVICE)|{role+'.0'})
        registered = register.call_args.args[0]
        self.assertEqual(metadata_context.children(registered[self.b][0]),[(self.form,class_id('CatalogForm'))])
        self.assertEqual(image[role+'.0'],self.image[role+'.0'])
        self.assertEqual(set(data['entries']),edited)

    def test_missing_and_wrong_class_report_both_identities(self):
        for row in (None,self.records[self.role]):
            if row:
                self.records[self.b]=row
            else:
                del self.records[self.b]
            with self.assertRaisesRegex(partial_cf.ProjectionError, self.a+'.*Owners.*'+self.b):
                self.resolve()

    def test_wrong_parent_or_mismatched_identity_fails_closed(self):
        self.records[self.form]['parent_id']=self.a
        with self.assertRaisesRegex(partial_cf.ProjectionError, self.b+'.*'+self.form):
            self.resolve()
        self.image[self.b]=catalog(self.c,[])
        with self.assertRaisesRegex(partial_cf.ProjectionError, self.a+'.*'+self.b):
            self.resolve()

    def test_owner_closure_respects_limit_including_forms(self):
        with resource_limits.scope({'read_context_bodies':len(self.expected)-1}):
            with self.assertRaisesRegex(partial_cf.ProjectionError, 'read_context_bodies'):
                self.resolve()
