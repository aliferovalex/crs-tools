"""Historical subsystem links are positional and are not type provider hints."""
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from crs_tools.exports import historical_subsystem as sub, object_rows as rows, structural_delta as structural
from crs_tools.formats import native_metadata as n, xml_namespaces as ns
from crs_tools.metadata import metadata_structure, metadata_identifiers as ids
from crs_tools.repository import cf_versions
from crs_tools.workspace import structural_history


def uid():
    return str(uuid4())


class Content(TestCase):
    def setUp(self):
        self.root, self.parent, self.owner, self.a, self.b = (uid() for _ in range(5))
        self.label = 'Subsystem.Group.Subsystem.Example'
        self.defs = {
            self.parent:('Subsystem','Group','Subsystems/Group.xml'),
            self.owner:('Subsystem','Example','Subsystems/Group/Subsystems/Example.xml'),
            self.a:('Catalog','Same','Catalogs/Same.xml'),
            self.b:('Document','Same','Documents/Same.xml')}
        self.objects = {i:dict(parent_id=self.parent if i==self.owner else self.root,
                               class_id=metadata_structure.profile(k)['class_id'],local=uid(),externals={})
                        for i,(k,name,path) in self.defs.items()}
        self.objects[self.root] = dict(parent_id=n.ZERO,class_id='root',local=uid(),externals={})
        self.rec = dict(kind='Subsystem',id=self.owner,name='Example',path=self.defs[self.owner][2])
        self.repo = uid()

    def body(self,keys):
        common = '{3,{1,0,'+self.owner+'},"Example"}'
        refs = ','.join('{"#",'+ids.value_type_id('MDObjectRef')+',{1,'+v+'}}' for v in keys)
        field = '{0,'+str(len(keys))+(','+refs if refs else '')+'}'
        return ('{1,{22,'+common+',0,0,0,0,0,'+field+',0},0}').encode()

    def xml(self,keys):
        start = (f'<MetaDataObject xmlns="{ns.MD}" xmlns:xr="{ns.READABLE}" '
                 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                 f'<Subsystem uuid="{self.owner}"><Properties><Name>Example</Name>\r\n')
        items = ''.join('\t\t\t\t<xr:Item xsi:type="xr:MDObjectRef">'+
                        ('.'.join(self.defs[k][:2]) if k in self.defs else k)+'</xr:Item>\r\n' for k in keys)
        return (start+'\t\t\t<Content>\r\n'+items+'\t\t\t</Content>\r\n'
                '</Properties><ChildObjects/></Subsystem></MetaDataObject>').encode()

    def run_pair(self,mode,old,new,*,mutate=lambda l,r,x:None,xml=None,other=False):
        root,owner = self.root,self.owner
        prev,raw = self.body(old),self.body(new)
        if other:
            raw = raw[:-2]+b'1}'
        def view(number,data):
            v = SimpleNamespace(number=number,version=uid(),source_generation='g',header={})
            v.state = dict(platform='8.3.27.1936',root_id=root,repository_id=self.repo,
                           repository_number=number,repository_version=v.version,objects=deepcopy(self.objects),
                           entries={i:rows.digest(data) if i==owner else i for i in self.objects})
            v.data = data
            return v
        l,r = view(1,prev),view(2,raw)
        r.state['objects'][owner]['local'] = uid()
        r.state['objects'][self.b]['local'] = uid()
        r.state['entries'][self.b] = uid()
        original = xml or self.xml(old)
        src = SimpleNamespace(tree='tree',blob=lambda path:original)
        path = self.rec['path']
        files = {path:dict(bytes=len(original),sha256=rows.digest(original),owner_ids=[owner])}
        index = dict(objects={i:dict(self.objects[i],definition=dict(kind=k,name=name,path=p))
                              for i,(k,name,p) in self.defs.items()},
                     entries={i:dict(owner_id=i,version=v['local'],outputs=[path]) for i,v in self.objects.items()},
                     files=files,type_binding=('tree','g',1,l.version,self.repo,root,l.state['platform']))
        mutate(l,r,index)
        args = ({},self.rec,r.state['objects'][owner],raw)
        extra = (src,files,r.state,None,{owner,self.b})
        names,versions = {owner:self.label},cf_versions.expected_versions(l.state)
        previous = (None,{owner:(b'prefix',b'"/>\r\n')},None,names,versions)
        def registered(v,keys):
            return {k:self.defs[k] for k in keys}
        with patch.object(sub.historical_types,'registered',side_effect=registered), \
                patch.object(sub.historical_types,'body_bytes',side_effect=lambda v,k:v.data), \
                patch.object(rows.partial_cf,'provider_paths',side_effect=AssertionError), \
                patch.object(rows,'convert_rows',side_effect=AssertionError):
            if mode=='partial':
                return rows.render_partial(*args,names,versions,*extra,prior_body=prev,type_owners={},
                                           history=(l,r,index))
            out = rows.render(*args,previous,*extra,history=(l,r,index))
            if out is not None:
                self.assertEqual(out[1],previous[1][owner])
                return out[0]

    def test_append_touched_member_and_preserve_multiplicity(self):
        for mode in ('partial','complete'):
            old,new = [self.a,self.a],[self.a,self.a,self.b]
            self.assertEqual(self.run_pair(mode,old,new),self.xml(new))
            self.assertIsNone(self.run_pair(mode,old,new,other=True))

    def test_reject_swapped_positions_wrong_names_type_cycle_and_parent(self):
        old,new = [self.a,self.b],[self.a,self.b,self.a]
        for mode in ('partial','complete'):
            for xml in (self.xml(old[::-1]),self.xml(old).replace(b'MDObjectRef',b'String'),
                        self.xml(old).replace(b'Example',b'Other')):
                with self.assertRaises(ValueError):
                    self.run_pair(mode,old,new,xml=xml)
            for change in (lambda l,r,x:r.state['objects'][self.parent].update(parent_id=self.owner),
                           lambda l,r,x:x['objects'][self.owner].update(parent_id=self.root),
                           lambda l,r,x:x['objects'][self.b]['definition'].update(path='Documents/Other.xml'),
                           lambda l,r,x:x['entries'][self.b].update(version=uid())):
                with self.assertRaises(ValueError):
                    self.run_pair(mode,old,new,mutate=change)

    def test_only_the_original_unresolved_positions_can_supply_literal_uuids(self):
        missing = uid()
        for mode in ('partial','complete'):
            old = [self.a,missing,self.b,missing]
            for new in (old,[self.a,self.b],[missing,self.b],[self.b,missing,self.a,missing]):
                self.assertEqual(self.run_pair(mode,old,new),self.xml(new))
            for bad in (old+[missing],old+[uid()],old+[n.ZERO]):
                with self.assertRaises(ValueError):
                    self.run_pair(mode,old,bad)
            for raw in (self.xml(old).replace(missing.encode(),uid().encode()),
                        self.xml(old).replace(b'MDObjectRef',b'String'),
                        self.xml([missing,self.a,self.b,missing])):
                with self.assertRaises(ValueError):
                    self.run_pair(mode,old,old,xml=raw)

            def extra(l,r,index):
                r.state['objects'][missing] = self.objects[self.a]
            with self.assertRaises(ValueError):
                self.run_pair(mode,old,old,mutate=extra)
            def sparse(l,r,index):
                index['objects'][self.b]['definition'] = None
            self.assertIsNone(self.run_pair(mode,old,old,mutate=sparse))

    def transition(self, mode, action, *, corrupt=None, drop=False):
        root, key, owner = self.root, self.a, self.owner
        path = self.rec['path']
        left_defs = {**self.defs,root:('Configuration','Config','Configuration.xml')}
        right_defs = dict(left_defs)
        if action == 'add':
            del left_defs[key]
        elif action == 'rename':
            right_defs[key] = ('Catalog','New','Catalogs/New.xml')
        else:
            del right_defs[key]
            if action == 'replace':
                right_defs[uid()] = left_defs[key]
        old = [key,self.b,key]
        new = [self.b] if drop else old
        original = self.xml(old)
        if action == 'add':
            original = original.replace(b'Catalog.Same',key.encode())
        original = original.replace(b'<Name>',b'<Comment>Catalog.Same</Comment><Name>')
        if corrupt == 'type':
            original = original.replace(b'MDObjectRef',b'String')
        if corrupt == 'position':
            original = original.replace(b'Document.Same',b'Catalog.Same')
        if corrupt == 'owner':
            original = original.replace(owner.encode(),uid().encode())
        def view(number, definitions, order):
            objects = {k:dict(self.objects.get(k,self.objects[key])) for k in definitions}
            if number==2:
                for k in (root,owner,key):
                    if k in objects:
                        objects[k]['local'] = uid()
            raw = {k:d[1].encode() for k,d in definitions.items()}
            raw[owner] = self.body(order)
            version = uid()
            state = dict(objects=objects,root_id=root,platform='8.3.27.1936',repository_id=self.repo,
                         repository_number=number,repository_version=version,
                         entries={k:rows.digest(v) for k,v in raw.items()})
            class View:
                def __call__(self,k):
                    return None,raw[k]
            result = View()
            result.state, result.header, result.number = state,{},number
            result.source_generation, result.version = 'g',version
            return result
        left,right = view(1,left_defs,old),view(2,right_defs,new)
        objects, entries, files, blobs = {}, {}, {}, {}
        for oid,(kind,name,p) in left_defs.items():
            row = left.state['objects'][oid]
            objects[oid] = dict(row,definition=dict(kind=kind,name=name,path=p),entries=[oid])
            entries[oid] = dict(owner_id=oid,outputs=[p],status='supported',version=row['local'])
            children = '<Catalog>Same</Catalog>' if oid==root and key in left_defs else ''
            raw = (f'<MetaDataObject xmlns="{ns.MD}"><{kind} uuid="{oid}"><Properties><Name>{name}</Name>'
                   f'</Properties><ChildObjects>{children}</ChildObjects></{kind}></MetaDataObject>').encode()
            blobs[p] = original if oid==owner else raw
            files[p] = dict(sha256=rows.digest(blobs[p]),bytes=len(blobs[p]),owner_ids=[oid])
        index = dict(objects=objects,entries=entries,files=files,root_id=root,
                     type_binding=('tree','g',1,left.version,self.repo,root,left.state['platform']))
        if mode=='complete':
            index['prior_dump'] = (None,None,None,{owner:self.label},cf_versions.expected_versions(left.state))
        def grep(*args,**kw):
            self.assertIn('tree',args)
            self.assertIn(key.encode() if action=='add' else b'Catalog.Same',kw['input'].splitlines())
            return SimpleNamespace(stdout=('tree:'+path+'\0').encode(),stderr=b'',returncode=0)
        source = SimpleNamespace(tree='tree',git=SimpleNamespace(execute=grep),blob=blobs.__getitem__,
                                 read_files=lambda files,put:[put(p,blobs[p]) for p in files])
        if corrupt=='tree':
            index['type_binding'] = ('foreign',*index['type_binding'][1:])
        if corrupt=='token':
            entries[owner]['version'] = uid()
        if corrupt=='hash':
            left.state['entries'][owner] = uid()
        if corrupt=='root':
            right.state['entries'][root] = uid()
        if corrupt=='class':
            right.state['objects'][owner]['class_id'] = uid()
        if corrupt=='uuid':
            original_key = key.encode() if action=='add' else b'Catalog.Same'
            blobs[path] = original.replace(original_key,uid().encode())
            files[path].update(sha256=rows.digest(blobs[path]),bytes=len(blobs[path]))
        if corrupt=='missing':
            index.pop('type_binding')
        def registered(v,keys):
            definitions = left_defs if v is left else right_defs
            return {k:definitions[k] for k in keys if k!=key or corrupt!='native'}
        def members(defs):
            return [k for k,d in defs.items() if d[0]=='Catalog']
        plans = {'Catalog':(members(left_defs),members(right_defs))}
        if corrupt=='edge':
            plans.clear()
        previous = left.state['objects']
        links = structural.inventory.dependencies(previous,right.state['objects'],root,entries)
        with (patch.object(structural.inventory,'_native_name',side_effect=lambda v,k:(left_defs if v is left else right_defs)[k][1]),
              patch.object(structural.inventory,'registrations',return_value=plans),
              patch.object(structural.inventory,'registered',return_value={}),
              patch.object(sub.historical_types,'registered',side_effect=registered)):
            changed = {root} | ({key} if action=='rename' else set()) | ({owner} if drop else set())
            if action=='replace':
                # The renderer follows UUID even when the path planner rejects the collision.
                with self.assertRaisesRegex(ValueError,'Conflicting subtree addition'):
                    structural.plan(index,previous,right.state,left,right,links,changed,source)
                target = dict(objects={k:dict(right.state['objects'][k],definition=dict(kind=t,name=n,path=p))
                                       for k,(t,n,p) in right_defs.items()})
                proof = SimpleNamespace(removed={key},added=set(right_defs)-set(left_defs),target=target,
                                        plans={root:plans},moving=set())
                return sub.project((left,right,index),self.rec,original,left(owner)[1],right(owner)[1],
                                   {owner:self.label},transition=proof)
            result = structural.plan(index,previous,right.state,left,right,links,changed,source)
        if action!='rename':
            with self.assertRaises(ValueError):
                result.require_projectable()
            result.require_projectable(historical=True)
            outputs, excluded, support = structural_history._direct(
                source,index,left,right,result,changed,())
            self.assertEqual(excluded,{owner})
            self.assertIsNone(support)
            result.verify_dependencies(outputs)
            for unsafe in ({},{path:original}):
                with self.assertRaisesRegex(ValueError,'dependent subsystem'):
                    result.verify_dependencies(unsafe)
        else:
            self.assertEqual(result.subsystem_outputs,result.dependents.expected)
        return result.subsystem_outputs[path]

    def test_registered_name_literal_and_return_on_the_same_uuid(self):
        for mode in ('partial','complete'):
            for action,value in (('delete',self.a),('replace',self.a),('add','Catalog.Same'),('rename','Catalog.New')):
                with self.subTest(mode=mode,action=action):
                    raw = self.transition(mode,action)
                    self.assertIn(b'<Comment>Catalog.Same</Comment>',raw)
                    self.assertEqual(sub.content.positions(raw),{value:[0,2],'Document.Same':[1]})
            self.assertEqual(sub.content.positions(self.transition(mode,'delete',drop=True)),{'Document.Same':[0]})

    def test_next_revision_consumes_literal_from_preceding_deletion(self):
        # A deleted target can remain in Content until a later receipt replaces the links.
        for mode in ('partial','complete'):
            with self.subTest(mode=mode), patch.dict(self.objects), patch.dict(self.defs):
                previous = self.transition(mode,'delete')
                retired = self.a
                old = [retired,self.b,retired]
                replacement = uid()
                self.objects[replacement] = self.objects.pop(retired)
                self.defs[replacement] = self.defs.pop(retired)
                new = [self.b,replacement]
                expected = self.xml(new).replace(b'<Name>',b'<Comment>Catalog.Same</Comment><Name>')
                self.assertEqual(self.run_pair(mode,old,new,xml=previous),expected)
                # The replacement has the old name but a different UUID.
                stale = previous.replace(retired.encode(),b'Catalog.Same')
                with self.assertRaises(ValueError):
                    self.run_pair(mode,old,new,xml=stale)

    def test_structural_support_requires_stable_attachment_and_verified_stream(self):
        root, key, member = self.root,uid()+'.4',self.root+'.'+uid()
        data = dict(root_id=root,files={})
        original = dict(root_id=root,objects={root:dict(externals={key:uid(),member:uid()})},
                        entries={member:'old'},packed_entries={member:dict(bytes=3,sha256='packed')})
        previous = SimpleNamespace(state=original)
        path = structural_history.vendor.LIST_PATH
        bindings = {path:key,'vendor.cf':member}
        with patch.object(structural_history.vendor,'frozen_bindings',return_value=bindings):
            for fault in ('checksum','packed','version','keys','wrong_key','missing_version'):
                state = deepcopy(original)
                externals = state['objects'][root]['externals']
                externals[key] = uid()
                if fault=='checksum':
                    state['entries'][member] = 'other'
                elif fault=='packed':
                    state['packed_entries'][member]['sha256'] = 'other'
                elif fault=='version':
                    externals[member] = uid()
                elif fault=='keys':
                    externals.pop(member)
                elif fault=='missing_version':
                    externals.pop(key)
                changed = {member} if fault=='wrong_key' else {key}
                with self.subTest(fault=fault),self.assertRaises(ValueError):
                    structural_history._direct(None,data,previous,SimpleNamespace(state=state),None,changed,())

    def test_unproven_transitions_cannot_publish(self):
        for mode in ('partial','complete'):
            for action in ('add','delete'):
                for case in ('type','position','owner','tree','token','hash','native','edge',
                             'root','class','uuid','missing'):
                    with self.subTest(mode=mode,action=action,case=case),self.assertRaises(ValueError):
                        self.transition(mode,action,corrupt=case)

    def test_legacy_content_can_only_be_read_explicitly(self):
        for marker in ('20','21'):
            docs = n.Parser(self.body([self.a]).decode()).documents()
            fields = docs[0][1]
            fields[0] = n.atom(marker)
            fields.pop()
            self.assertEqual(sub.reader.subsystem_content(n.text_bytes(docs),legacy=True),(self.a,))
            with self.assertRaises(ValueError):
                sub.reader.subsystem_content_field(docs)
            for atom in (n.atom('22'),n.atom('19'),n.atom(marker,True)):
                fields[0] = atom
                with self.assertRaises(ValueError):
                    sub.reader.subsystem_content_atoms(docs,legacy=True)
            fields[0] = n.atom(marker)
            fields[7][1] = n.atom(2)
            with self.assertRaises(ValueError):
                sub.reader.subsystem_content_atoms(docs,legacy=True)
            fields[7][1] = n.atom(1)
            fields[7][2][1] = n.atom(uid())
            with self.assertRaises(ValueError):
                sub.reader.subsystem_content_atoms(docs,legacy=True)

    def test_legacy_identity_requires_exact_counted_tail_and_nonzero_uuids(self):
        from crs_tools.metadata import native_identity as identities
        for revision,marker,last in (('1','0',''),('2','1',','+n.ZERO)):
            row, = n.Parser('{'+revision+',{'+marker+',0,'+self.a+'},"Name",{},0,0,1,'+self.b+',3'+last+'}').documents()
            self.assertEqual(identities.common_identity([row],self.a,'Name'),row)
            with self.assertRaises(ValueError):
                identities.common_identity([row,row],self.a)
            with self.assertRaises(ValueError):
                identities.common_identity([row],self.a,'Other')
            for pos,bad in ((5,n.atom(1)),(6,n.atom(2)),(7,n.atom(n.ZERO)),(7,n.atom(uid(),True)),
                            (8,n.atom(4)),(2,n.atom('Name')),(-1,n.atom(uid()))):
                changed = deepcopy(row)
                changed[pos] = bad
                self.assertIsNone(identities.common_identity_uuid(changed))
            self.assertIsNone(identities.common_identity_uuid(row+[n.atom(0)]))
            row[1][2] = n.atom(self.a,True)
            self.assertIsNone(identities.common_identity_uuid(row))
