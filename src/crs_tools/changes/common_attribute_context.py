"""Bind opaque CommonAttribute members for stock bootstrap compilation."""
from crs_tools.compiler import common_attribute_references
from crs_tools.metadata import native_identity
from crs_tools.formats.xml_qnames import MD
from crs_tools.formats import cf_records
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import metadata_structure
from crs_tools.metadata import native_configuration_reader
from crs_tools.formats import native_metadata as native
from crs_tools.runtime import resource_limits as limits
from crs_tools.formats import xml_namespaces


def class_aliases():
    profiles=metadata_structure.classes()
    groups=metadata_structure.profile('Configuration')['collections']
    aliases={}
    labels=metadata_identifiers.class_labels()
    for group in groups:
        cls=group.get('item_class_id')
        if group['storage']!='stored_name' or not cls:
            continue
        profile=profiles.get(group['xml_name'],{})
        for kind in {group['xml_name'],profile.get('runtime_name'),labels.get(cls)}-{None}:
            aliases.setdefault(kind,set()).add(cls)
    return {kind:next(iter(classes)) for kind,classes in aliases.items() if len(classes)==1}


class Resolver:
    """One lazy native name index for all common declarations in the closure."""

    def __init__(self,data,source,platform):
        self.source,self.platform=source,platform
        self.root=data.get('root_id')
        self.objects=data['objects']
        self.opaque={}
        self.represented=set()
        self.bindings={}
        self.registered=None
        self.index={}
        if source is not None:
            for oid,row in self.objects.items():
                if row['parent_id']!=self.root:
                    continue
                cls=row['class_id']
                if row['definition'] is None:
                    self.opaque.setdefault(cls,set()).add(oid)
                else:
                    self.represented.add((cls,row['definition']['name']))
        self.aliases=class_aliases() if self.opaque else {}

    def load(self,classes):
        if not classes:
            return
        with cf_records.open_cf_records(self.source) as read:
            if self.registered is None:
                tree=native.Parser(read(self.root)[1].decode('utf-8-sig')).documents()
                groups=native_configuration_reader.stored_collections(tree,self.root,self.platform)
                self.registered={cls:set(members) for cls,members in groups.items()}
            for cls in sorted(classes):
                opaque=self.opaque[cls]
                unknown=opaque-self.registered.get(cls,set())
                if unknown:
                    raise ValueError('Opaque common attribute reference differs from native root registration: '
                                     +min(unknown))
                names={}
                for oid in sorted(opaque):
                    body=native.Parser(read(oid)[1].decode('utf-8-sig')).documents()
                    name=native.val(native_identity.common_identity(body,oid)[2])
                    names.setdefault(name,[]).append(oid)
                self.index[cls]=names

    def rewrite(self,owner):
        """Replace only opaque names that occur in this effective declaration."""
        if not self.aliases:
            return False
        candidates=[]
        for node in common_attribute_references.xml_nodes(owner):
            path=(node.text or '').strip()
            kind,dot,name=path.partition('.')
            cls=self.aliases.get(kind)
            if dot and name and '.' not in name and cls is not None:
                candidates.append((node,path,cls,name))
        resolved=self.resolve({(cls,name) for _,_,cls,name in candidates})
        changed=False
        for node,path,cls,name in candidates:
            oid=resolved.get((cls,name))
            if oid:
                node.text=oid
                self.bindings[path]=dict(id=oid,class_id=cls)
                changed=True
        return changed

    def resolve(self,names):
        wanted={(cls,name) for cls,name in names-self.represented if cls in self.opaque}
        self.load({cls for cls,_ in wanted}-self.index.keys())
        result={}
        for cls,name in sorted(wanted):
            matches=self.index[cls].get(name,[])
            if len(matches)>1:
                raise ValueError('Ambiguous native common attribute reference: '+name)
            if matches:
                result[cls,name]=matches[0]
        return result

    def bind_submitted(self,selected,submitted):
        """Rewrite selected whole XMLs before they enter the dependency scan."""
        if not self.aliases:
            return submitted
        attribute_class=metadata_identifiers.class_id('CommonAttribute')
        files=dict(submitted)
        for oid in sorted(selected):
            obj=self.objects[oid]
            if obj['class_id']!=attribute_class or obj['parent_id']!=self.root or obj['definition'] is None:
                continue
            path=obj['definition']['path']
            if path not in submitted:
                continue
            raw=submitted[path]
            if len(raw)>limits.get('export_file_bytes'):
                raise ValueError('Common attribute compilation declaration exceeds export limits: '+path)
            text=raw.decode('utf-8-sig')
            tree,scopes=xml_namespaces.parse(text)
            if (tree.tag!=MD+'MetaDataObject' or len(tree)!=1
                    or tree[0].tag!=MD+'CommonAttribute' or tree[0].get('uuid')!=oid):
                raise ValueError('Common attribute compilation declaration identity differs')
            if self.rewrite(tree[0]):
                files[path]=xml_namespaces.render(tree,text,scopes).encode('utf-8')
        return files


class AddressedResolver(Resolver):
    """Resolve direct references by addressed snapshots from the coherent graph."""

    def __init__(self,data,context,selected):
        super().__init__(data,None,context.request['platform'])
        self.context=context
        self.aliases=class_aliases()
        self.confirmed=set()
        for oid,row in self.objects.items():
            if row['parent_id']!=self.root or oid not in context.objects or oid in selected:
                continue
            header=context.objects[oid][0]
            name=native.val(header[9])
            self.index.setdefault((row['class_id'],name),[]).append(oid)
        self.represented={(self.objects[oid]['class_id'],definition['name']) for oid in selected
                          if (definition:=self.objects[oid]['definition']) is not None}

    def resolve(self,names):
        result={}
        for cls,name in sorted(names-self.represented):
            matches=self.index.get((cls,name),[])
            if len(matches)>1:
                raise ValueError('Ambiguous addressed common attribute reference: '+name)
            if matches:
                result[cls,name]=matches[0]
        pending={(cls,name):oid for (cls,name),oid in result.items() if oid not in self.confirmed}
        if not pending:
            return result
        if self.registered is None:
            root=self.context.read({self.root})[self.root]
            tree=native.Parser(root.decode('utf-8-sig')).documents()
            groups=native_configuration_reader.stored_collections(tree,self.root,self.platform)
            self.registered={cls:set(members) for cls,members in groups.items()}
        for (cls,name),oid in pending.items():
            header=self.context.objects[oid][0]
            if (oid not in self.registered.get(cls,set())
                    or tuple(native.val(header[i]) for i in (2,3,9))!=(cls,self.root,name)):
                raise ValueError('Addressed common attribute reference differs from native root registration: '+oid)
        bodies=self.context.read(set(pending.values()))
        for (_,name),oid in pending.items():
            tree=native.Parser(bodies[oid].decode('utf-8-sig')).documents()
            native_identity.common_identity(tree,oid,name)
            self.confirmed.add(oid)
        return result


def verify_current(context,objects,root):
    """Check the identity used for compilation against the current repository graph."""
    for path,proof in context.get('common_attribute_references',{}).items():
        rows=objects.get(proof['id'])
        if rows is None:
            raise ValueError('Common attribute member is absent from the current repository: '+path)
        header=rows[0]
        actual=tuple(native.val(header[i]) for i in (2,3,9))
        if actual!=(proof['class_id'],root,path.partition('.')[2]):
            raise ValueError('Common attribute member identity changed in the repository: '+path)
