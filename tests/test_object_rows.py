"""Offline contracts for existing Designer owners rendered from SQLite rows."""
from hashlib import sha256
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from crs_tools.exports import object_rows as rows
from crs_tools.formats import native_metadata as n, xml_namespaces
from crs_tools.metadata import metadata_structure, native_inline, native_object_profiles
from crs_tools.repository import repository_metadata
from crs_tools.workspace import complete_delta as delta


def uid():
    return str(uuid4())


def entry(raw):
    return dict(bytes=len(raw), sha256=sha256(raw).hexdigest())


class RowDeclarations(TestCase):
    def setUp(self):
        self.oid, self.root, self.field = uid(), uid(), uid()
        self.platform = '8.3.25.1445'
        self.setup_owner('Document')

    def setup_owner(self, kind):
        self.kind = kind
        self.path = metadata_structure.folder(kind)+'/Example.xml'
        self.record = dict(kind=kind, id=self.oid, name='Example', path=self.path)
        self.obj = dict(parent_id=self.root, local=uid(), externals={},
                        class_id=metadata_structure.profile(kind)['class_id'])
        self.state = dict(platform=self.platform, root_id=self.root,
                          objects={self.oid: self.obj, self.root:dict(class_id='root', parent_id=n.ZERO, local=uid(), externals={})})
        self.layout = native_object_profiles.layout(kind, self.platform)
        self.body, = n.Parser(self.layout['template']).documents()
        common = native_inline.at(self.body, native_object_profiles.common_path(self.layout))
        common[1][2], common[2] = n.atom(self.oid), n.atom('Example', True)
        self.prefix = kind+'.Example'
        self.original = self.xml()
        self.files = {self.path:entry(self.original)}
        self.source = Mock()
        self.source.blob.return_value = self.original
        self.previous = (None, {self.oid:(b'prefix', b'"/>\r\n')}, None,
                         {self.oid:self.prefix}, {self.oid:'1'*40})
        self.read = Mock(return_value=(b'packed', b'service'))

    def xml(self, field=None):
        value = (f'<Attribute uuid="{field}"><Properties><Name>Flag</Name></Properties></Attribute>'
                 if field else '')
        return (f'<MetaDataObject xmlns="{xml_namespaces.MD}"><{self.kind} uuid="{self.oid}">'
                '<Properties><Name>Example</Name></Properties>'
                f'<ChildObjects>{value}</ChildObjects></{self.kind}></MetaDataObject>').encode()

    def add_field(self):
        layout = self.layout['inline_collections']['Attribute']
        item, = n.Parser(layout['template']).documents()
        common = item[0][1][1][1]
        common[1][2], common[2] = n.atom(self.field), n.atom('Flag', True)
        self.body[layout['slot']][1:] = [n.atom(1), item]

    def render(self, xml, **kw):
        raw = n.text_bytes([self.body])
        def convert(driver, folder, image, selected, platform):
            self.assertEqual(selected, {self.oid})
            self.assertEqual(image[self.oid], raw)
            self.assertEqual(image.keys(), {self.root, self.oid, 'root', 'version', 'versions'})
            self.assertFalse(list(Path(folder).rglob('*.cf')))
            return {}, folder

        with patch.object(rows.ibcmd, 'Driver') as driver, \
                patch.object(rows.partial_rows, '_convert', side_effect=convert), \
                patch.object(rows.partial_rows, '_verify', return_value={self.path:xml} if xml else None):
            driver.return_value.__enter__.return_value.work = Path('absent')
            return rows.render(dict(ibcmd='local'), self.record, self.obj, raw, self.previous,
                               self.source, self.files, self.state, self.read, {self.oid}, **kw)

    def test_existing_document_and_catalog_can_add_then_remove_attribute(self):
        for kind in ('Document', 'Catalog'):
            with self.subTest(kind=kind):
                self.setup_owner(kind)
                self.add_field()
                added = self.xml(self.field)
                xml, block = self.render(added)
                self.assertEqual(xml, added)
                self.assertIn((self.prefix+'.Attribute.Flag').encode(), block[1])
                self.previous[1][self.oid] = block
                self.files[self.path] = entry(added)
                self.source.blob.return_value = added
                del self.body[self.layout['inline_collections']['Attribute']['slot']][2:]
                self.body[self.layout['inline_collections']['Attribute']['slot']][1] = n.atom(0)
                self.assertEqual(self.render(self.original), (self.original, (b'prefix', b'"/>\r\n')))

    def test_existing_common_module_declaration_from_rows(self):
        self.setup_owner('CommonModule')
        self.assertEqual(self.render(self.original), (self.original, (b'prefix', b'"/>\r\n')))

    def test_append_order_and_inventory_are_independent(self):
        self.field, second = sorted((uid(), uid()), reverse=True)
        self.add_field()
        layout = self.layout['inline_collections']['Attribute']
        row = self.body[layout['slot']]
        item, = n.Parser(layout['template']).documents()
        common = item[0][1][1][1]
        common[1][2], common[2] = n.atom(second), n.atom('Other', True)
        row[1:] = [n.atom(2), row[2], item]
        extra = (f'<Attribute uuid="{second}"><Properties><Name>Other</Name>'
                 '</Properties></Attribute>').encode()
        raw = self.xml(self.field).replace(b'</ChildObjects>', extra+b'</ChildObjects>')
        xml, (_, block) = self.render(raw)
        self.assertEqual(xml, raw)
        self.assertLess(xml.index(self.field.encode()), xml.index(second.encode()))
        self.assertGreater(block.index(self.field.encode()), block.index(second.encode()))
        self.assertIsNone(self.render(raw.replace(b'Other', b'flag')))
        self.previous[1][self.oid] = (b'prefix', block)
        self.assertIsNone(self.render(raw))

    def test_incomplete_or_substituted_result_cannot_replace_inventory(self):
        self.add_field()
        for xml in (None, self.original, self.xml(uid()), self.xml(self.field).replace(b'Flag', b'Other')):
            self.assertIsNone(self.render(xml))
        self.previous[1][self.oid] = (b'prefix', b'unverified')
        self.assertIsNone(self.render(self.xml(self.field)))

    def test_checksum_failures_are_not_codec_refusals(self):
        self.source.blob.return_value = b'changed'
        with self.assertRaisesRegex(ValueError, 'modified'):
            self.render(None)
        self.source.blob.return_value = self.original
        self.read.side_effect = ValueError('bad checksum')
        with self.assertRaisesRegex(ValueError, 'bad checksum'):
            self.render(None)

    def test_changed_or_absent_dependency_version_declines_whole_owner(self):
        other = uid()
        self.body.append(n.atom(other))
        self.state['objects'][other] = dict(parent_id=self.root, local=uid(), externals={})
        self.assertIsNone(self.render(self.original))
        self.read.assert_not_called()
        self.previous[4][other] = repository_metadata.wire_version(self.state['objects'][other]['local'])
        self.assertIn(other, rows._providers(self.body, {}, self.state, self.previous[3], self.previous[4], self.oid, set()))
        with self.assertRaisesRegex(ValueError, 'Dependency'):
            rows._providers(self.body, {}, self.state, self.previous[3], self.previous[4], self.oid, {other})

    def test_unresolved_type_or_changed_root_is_not_borrowed_from_end(self):
        with patch.object(rows.metadata_type_references, 'type_ids', return_value={uid()}):
            self.assertIsNone(self.render(self.original))
        self.previous[4][self.root] = '1'*40
        root = (f'<MetaDataObject xmlns="{xml_namespaces.MD}"><Configuration>'
                '<Properties/><ChildObjects/></Configuration></MetaDataObject>').encode()
        self.files['Configuration.xml'] = entry(root)
        self.source.blob.side_effect = {self.path:self.original, 'Configuration.xml':root}.__getitem__
        end = (*self.previous[:4], {self.root:'2'*40})
        self.assertIsNone(self.render(self.original, end=(end, lambda _:root.replace(b'Properties',b'Other'))))
        self.read.assert_not_called()

    def test_module_failure_discards_rendered_declaration(self):
        key = self.oid+'.0'
        route = dict(owner_id=self.oid, codec='Module', path='module')
        def inputs(k, path):
            return None if k == self.oid else (b'xml', b'old', b'new')
        self.assertIsNone(delta.project_owner(self.record, self.obj, {self.oid,key}, {key:route},
                                              inputs, Mock(return_value=None), render=lambda raw:b'xml'))

    def test_type_owner_must_be_unique_and_bound_to_previous_version(self):
        token = uid()
        self.body.append([n.atom('Pattern', True), [n.atom('#', True), n.atom(token)]])
        declarations = {}
        for label in ('One', 'Two'):
            key = uid()
            item = dict(parent_id=self.root, local=uid(), externals={})
            self.state['objects'][key] = item
            self.previous[3][key] = 'Catalog.'+label
            self.previous[4][key] = repository_metadata.wire_version(item['local'])
            declarations['Catalog', label] = (
                f'<MetaDataObject xmlns="{xml_namespaces.MD}" xmlns:xr="{xml_namespaces.READABLE}">'
                f'<Catalog uuid="{key}"><Properties><Name>{label}</Name></Properties>'
                f'<InternalInfo><xr:GeneratedType name="CatalogRef.{label}"><xr:TypeId>{token}</xr:TypeId>'
                '</xr:GeneratedType></InternalInfo></Catalog></MetaDataObject>').encode()
            if label == 'One':
                self.assertEqual(rows._providers(self.body, declarations, self.state, self.previous[3], self.previous[4],
                                                 self.oid, set()), {self.oid, self.root, key})
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            rows._providers(self.body, declarations, self.state, self.previous[3], self.previous[4], self.oid, set())

    def test_index_adds_provider_absent_from_original_xml_and_checks_version(self):
        token, key = uid(), uid()
        self.body.append([n.atom('Pattern', True), [n.atom('#', True), n.atom(token)]])
        from test_catalog_owners import catalog
        item = dict(parent_id=self.root, local=uid(), externals={},
                    class_id=metadata_structure.profile('Catalog')['class_id'])
        self.read.side_effect = lambda k: (None, catalog(key, []) if k == key else b'service')
        self.state['objects'][key] = item
        self.previous[3][key] = 'Catalog.NewType'
        self.previous[4][key] = repository_metadata.wire_version(item['local'])
        path = 'Catalogs/NewType.xml'
        provider = (
            f'<MetaDataObject xmlns="{xml_namespaces.MD}" xmlns:xr="{xml_namespaces.READABLE}">'
            f'<Catalog uuid="{key}"><Properties><Name>NewType</Name></Properties>'
            f'<InternalInfo><xr:GeneratedType name="CatalogRef.NewType"><xr:TypeId>{token}</xr:TypeId>'
            '</xr:GeneratedType></InternalInfo></Catalog></MetaDataObject>').encode()
        self.files[path] = entry(provider)
        self.source.blob.side_effect = {self.path:self.original, path:provider}.__getitem__
        with patch.object(rows, 'convert_rows', return_value=None) as convert:
            self.render(None)
            convert.assert_not_called()
            self.render(None, type_owners={token:[key]})
            self.assertIn(key, convert.call_args.args[2])
            self.render(None, type_owners={token:[key,uid()]})
            self.previous[4][key] = '0'*40
            self.render(None, type_owners={token:[key]})
            convert.assert_called_once()

    def test_both_snapshots_close_indirect_owners_without_exporting_context(self):
        from crs_tools.changes import partial_delta_inventory as inventory
        from crs_tools.exports import partial_delta_export as scoped
        from test_catalog_owners import catalog

        a, b, c, form, unrelated = (uid() for _ in range(5))
        self.body.append(n.atom(a))
        records = self.state['objects']
        for key in (a, b, c, form, unrelated):
            records[key] = dict(parent_id=b if key == form else self.root, local=uid(), externals={},
                                class_id=scoped.metadata_identifiers.class_id(
                                    'CatalogForm' if key == form else 'Catalog'))
            self.previous[4][key] = repository_metadata.wire_version(records[key]['local'])
        image = {self.oid:n.text_bytes([self.body]), a:catalog(a,[b]), b:catalog(b,[c],form),
                 c:catalog(c,[a]), form:b'child', self.root:b'root', 'root':b'service', 'version':b'1'}
        entries = {k:dict(owner_id=k) for k in records}
        links = inventory.dependencies(records, records, self.root, entries)
        data = dict(root_id=self.root, entries=entries, objects={k:dict(r, definition=None)
                                                             for k,r in records.items()})
        self.read.side_effect = lambda k: (None,image[k])
        keys = {self.oid}
        expected = set(records) - {unrelated}
        groups = scoped._projection_groups(data, self.state, records, self.read, self.read, keys,
                                            {}, self.source, set(), set(), set(), links=links)
        self.assertEqual(groups, [(keys, expected, expected)])
        self.read.reset_mock()
        with patch.object(rows, 'convert_rows', return_value=None) as convert:
            self.render(None)
            _, _, fragment, selected, paths = convert.call_args.args
            self.assertEqual(fragment.keys(), expected | {'root', 'version', 'versions'})
            self.assertEqual(selected.keys(), keys)
            self.assertEqual(paths, {self.path:self.oid})
            self.assertEqual(sum(call.args == (b,) for call in self.read.call_args_list), 1)
            for key in (c, form):
                with patch.dict(self.previous[4], {key:'0'*40}):
                    self.assertIsNone(self.render(None))
            convert.assert_called_once()
            self.read.side_effect = ValueError('bad checksum')
            with self.assertRaisesRegex(ValueError, 'bad checksum'):
                self.render(None)

    def test_prior_text_projection_stays_available_without_converter(self):
        pair = (b'old xml', b'unchanged', b'unchanged')
        with patch.object(delta.historical_xml, 'declaration', return_value=b'old xml'):
            render = Mock(side_effect=AssertionError('redundant conversion'))
            output = delta.project_owner(self.record, self.obj, {self.oid}, {},
                                         lambda *_:pair, Mock(), render=render)
        self.assertEqual(output, {self.path:b'old xml'})

    def test_incomplete_dependency_set_and_moved_child_decline_rendering(self):
        with patch.object(rows.resource_limits.ContextBudget, 'check_index',
                          side_effect=rows.resource_limits.ContextCapacityExceeded('limit')):
            self.assertIsNone(self.render(self.original))
        self.read.assert_not_called()
        moved = self.original.replace(b'</ChildObjects>', b'<Form>Another</Form></ChildObjects>')
        self.assertIsNone(self.render(moved))

    def test_unsupported_body_uses_selected_record_only(self):
        pair = (b'old xml', b'prior', b'current')
        with patch.object(delta.historical_xml, 'declaration', side_effect=ValueError('layout')):
            render = Mock(return_value=b'current xml')
            output = delta.project_owner(self.record, self.obj, {self.oid}, {},
                                         lambda *_:pair, Mock(), render=render)
        self.assertEqual(output, {self.path:b'current xml'})
        render.assert_called_once_with(b'current')

    def test_profile_features_and_counts_are_checked_on_both_sides(self):
        for kind, field in (('Enum','EnumValue'),('InformationRegister','Resource'),
                            ('InformationRegister','Dimension')):
            self.setup_owner(kind)
            if kind=='Enum':
                slot = self.layout['structured_collections'][field]['slot']
                item, = n.Parser('{{0,{3,{1,0,'+self.field+'},"Flag"}}}').documents()
            else:
                layout = self.layout['inline_collections'][field]
                slot = layout['slot']
                item, = n.Parser(layout['template']).documents()
                common = item[0][1][1][1]
                common[1][2], common[2] = n.atom(self.field), n.atom('Flag', True)
            self.body[slot][1:] = [n.atom(1),item]
            xml = self.xml(self.field).replace(b'Attribute',field.encode())
            node = rows.export_xml.declaration(xml.decode())[1]
            expected = {self.field:self.prefix+'.'+field+'.Flag'}
            self.assertEqual(rows._children(node,self.prefix),expected)
            self.assertEqual(rows.native_children(self.body,kind,self.prefix,self.platform),expected)
            self.body[slot][1] = n.atom(2)
            with self.assertRaises(ValueError):
                rows.native_children(self.body,kind,self.prefix,self.platform)

    def test_historical_pair_reuses_unchanged_xml_and_rejects_foreign_binding(self):
        raw = n.text_bytes([self.body])
        obj = self.obj
        left,right = Mock(),Mock()
        self.source.tree = uid()
        self.state.update(repository_id=uid(),entries={self.root:uid(),self.oid:rows.digest(raw)})
        for number,view in enumerate((left,right),11):
            view.header = {}
            view.source_generation = 'generation'
            view.number, view.version = number,uid()
            view.state = dict(self.state,repository_number=number,repository_version=view.version)
            view.return_value = None,raw
        self.files[self.path]['owner_ids'] = [self.oid]
        binding = (self.source.tree,'generation',11,left.version,self.state['repository_id'],self.root,self.platform)
        index = dict(type_binding=binding,files=self.files,type_owners={},
                     entries={self.oid:dict(owner_id=self.oid,outputs=[self.path],version=obj['local'])})
        self.previous[4][self.oid] = repository_metadata.wire_version(obj['local'])
        def invoke(partial):
            args = (dict(ibcmd='unused'),self.record,obj,raw)
            common = (self.source,self.files,right.state,self.read,{self.oid})
            history = left,right,index
            if partial:
                return rows.render_partial(*args,*self.previous[3:],*common,prior_body=raw,
                                           type_owners={},history=history)
            return rows.render(*args,self.previous,*common,history=history)[0]
        def registered(view,ids):
            return {key:(self.kind,'Example',self.path) for key in ids}
        with patch.object(rows.historical_types,'registered',side_effect=registered), \
                patch.object(rows.partial_delta_inventory,'registered'), patch.object(rows,'convert_rows') as convert:
            for partial in (True,False):
                self.assertEqual(invoke(partial),self.original)
                right.source_generation = 'foreign'
                with self.assertRaisesRegex(ValueError,'context'):
                    invoke(partial)
                right.source_generation = left.source_generation
                index['entries'][self.oid]['owner_id'] = uid()
                with self.assertRaisesRegex(ValueError,'coverage'):
                    invoke(partial)
                index['entries'][self.oid]['owner_id'] = self.oid
            convert.assert_not_called()

    def test_pure_reference_pattern_does_not_hide_other_edits(self):
        a,b = uid(),uid()
        def body(key,other=1):
            return n.Parser('{'+str(other)+',{"Pattern",{"#",'+key+'}}}').documents()[0]
        before = {a:Mock(alias='cfg:DocumentRef.Old')}
        after = {b:Mock(alias='cfg:DocumentRef.New')}
        raw = b'\t\t\t<Type>\r\n\t\t\t\t<v8:Type>cfg:DocumentRef.Old</v8:Type>\r\n\t\t\t</Type>'
        self.assertEqual(rows._defined(raw,body(a),body(b),before,after),raw.replace(b'Old',b'New'))
        self.assertIsNone(rows._defined(raw,body(a),body(b,2),before,after))
        self.assertIsNone(rows._defined(raw,body(a),body(b),before,{}))
        self.assertIsNone(rows._defined(raw+raw,body(a),body(b),before,after))

    def test_design_time_ref_checks_value_uuid_and_category_separately(self):
        token = uid()
        marker = rows.metadata_identifiers.value_type_id('DesignTimeRef')
        native, = n.Parser('{"#",'+marker+',{0,'+token+','+n.ZERO+'}}').documents()
        self.assertEqual(rows._wanted(native),{token})
        owner = rows.historical_types.Binding(uid(),'Catalog','Items','Catalogs/Items.xml','cfg:CatalogRef.Items')
        xml = (f'<Root xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xr="{xml_namespaces.READABLE}">'
               '<Value xsi:type="xr:DesignTimeRef">Catalog.Items.EmptyRef</Value></Root>').encode()
        rows._check_types(xml,{token:owner},native,None)
        for modified in (xml.replace(b'Items',b'Other'),xml.replace(b'DesignTimeRef',b'String')):
            with self.assertRaises(ValueError):
                rows._check_types(modified,{token:owner},native,None)

    def test_changed_type_provider_uses_only_target_alias_and_rejects_ambiguity(self):
        from types import SimpleNamespace
        left,right = [SimpleNamespace(version=uid(),number=num,header={},source_generation='g') for num in (1,2)]
        key,provider,repository = uid(),uid(),uid()
        for v in (left,right):
            v.state = dict(repository_id=repository,root_id=self.root,platform=self.platform,
                           repository_number=v.number,repository_version=v.version,
                           objects={provider:dict(self.obj, local=uid())},entries={provider:v.version})
        src = SimpleNamespace(tree='tree')
        idx = dict(type_binding=('tree','g',1,left.version,repository,self.root,self.platform),
                   type_owners={key:[provider]})
        ht = rows.historical_types
        def aliases(view,oid,decl,wanted):
            return {key:ht.Binding(oid,'Catalog',decl,'path','cfg:CatalogRef.'+decl)}
        def registered(view,ids):
            return {oid:'Old' if view is left else 'New' for oid in ids}
        with patch.object(ht,'registered',side_effect=registered), patch.object(ht,'_aliases',side_effect=aliases), \
                patch.object(ht,'body_bytes',return_value=key.encode()), patch.object(ht,'_verify_xml'):
            old,new = ht.resolve(idx,src,left,right,{provider},set(),{key})
            self.assertEqual(old,{})
            self.assertEqual(new[key].name,'New')
            for invalid in ([provider,uid()],[]):
                idx['type_owners'][key]=invalid
                with self.assertRaises(ValueError):
                    ht.resolve(idx,src,left,right,set(),{key},{key})
