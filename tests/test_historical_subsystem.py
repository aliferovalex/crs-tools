"""Historical subsystem links are positional and are not type provider hints."""
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from crs_tools.exports import historical_subsystem as sub, object_rows as rows
from crs_tools.formats import native_metadata as n, xml_namespaces as ns
from crs_tools.metadata import metadata_structure, metadata_identifiers as ids
from crs_tools.repository import cf_versions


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
