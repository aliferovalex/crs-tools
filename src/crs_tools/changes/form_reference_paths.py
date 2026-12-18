"""Confirm form field dereferences against an exact compiled metadata graph."""
import re
from dataclasses import dataclass

from crs_tools.metadata import metadata_structure
from crs_tools.metadata.forms import native_form_bindings
from crs_tools.metadata.forms import native_form_reader
from crs_tools.formats import native_metadata as s, xml_namespaces
from crs_tools.metadata import native_object_profiles


ROW_INDEX_UUID='e67e2953-cebe-4d97-bb93-12b17e6384f8'
_PATH_MEMBER=re.compile(r'([^\[\].]+)(?:\[([0-9]+)\])?')
_NATIVE_INDEX=re.compile(r'\{[0-9]+,'+ROW_INDEX_UUID+r'\}')


def _named_components(fields, names, indices, components):
    """Insert subscripts only after the components of proven collections."""
    if not any(index is not None for index in indices):
        return components
    pieces=[];start=0
    for offset,index in enumerate(indices,1):
        if index is None:
            continue
        path='Object.'+'.'.join(names[:offset])
        if path not in fields.tables and path not in fields.value_lists:
            return None
        table=native_form_reader.binding_components(fields[path],2)
        end=len(table)
        if start>=end or components[:end]!=table:
            return None
        pieces.extend(components[start:end])
        pieces.append('{'+index+','+ROW_INDEX_UUID+'}')
        start=end
    return (*pieces,*components[start:])


def reference_alias(kind, name):
    runtime=metadata_structure.profile(kind)['runtime_name']
    return 'cfg:'+native_object_profiles.generated_name(runtime,'Ref',name)


def main_fields(xml):
    """Find direct fields and columns of tables on one main object."""
    from crs_tools.changes import form_attribute_types
    from crs_tools.changes import metadata_type_references

    _,root,scopes,_=xml
    q=native_form_reader.Q
    if root.tag!=q+'Form':return None
    attributes=root.findall(q+'Attributes/'+q+'Attribute')
    mains=[node for node in attributes if node.findtext(q+'MainAttribute')=='true']
    if len(mains)!=1:return None
    main=mains[0]
    name=main.get('name')
    if not name or not main.get('id'):return None
    prefix=name+'.'
    crossings={node.text for node in root.iter(q+'DataPath') if node.text and ('.' in node.text or '[' in node.text)}
    if any(path.startswith(name+'[') for path in crossings):return None
    paths={value[len(prefix):] for value in crossings if value.startswith(prefix)}
    tables={value[len(prefix):] for node in root.iter(q+'Table')
            if (value:=node.findtext(q+'DataPath','')).startswith(prefix)}
    if not paths:return None
    for path in paths:
        for part in path.split('.'):
            member=_PATH_MEMBER.fullmatch(part)
            if not member or not member.group(1).isidentifier():return None
    alias=form_attribute_types.single_reference_type(main.find(q+'Type'),scopes)
    if not alias:return None
    try:definition=metadata_type_references.reference_definition(alias)
    except ValueError:return None
    if len(definition)!=3:return None
    kind,owner,category=definition
    if category!='Object' or kind not in native_form_bindings.owners() or len(native_object_profiles.generated_owner_chain(kind))!=1:
        return None
    crossed={path.partition('.')[0].partition('[')[0] for path in crossings}
    for other in attributes:
        if other is main or other.get('name') not in crossed:continue
        for node in other.iter():
            if node.tag in (form_attribute_types.CORE+'Type',form_attribute_types.CORE+'TypeSet'):
                if metadata_type_references.declared_type(node,scopes)==alias:return None
    return alias,kind,owner,(main.get('id'),name),paths,tables


@dataclass(frozen=True)
class MainFields:
    alias: str
    kind: str
    name: str
    owner: str
    identities: tuple
    attribute: tuple
    chains: frozenset
    attributes: tuple
    sections: tuple

    def members(self):
        yield from self.sections
        for path,oid in self.attributes:yield path,oid,()

    def verify(self,stream,type_id,*,subset=False):
        form=native_form_reader.interface(stream)
        entries=native_form_reader.attribute_entries(form)
        identities=native_form_reader.attribute_identities(entries)
        mains=[(identity,native_form_reader.single_reference_id(entry[5]))
               for identity,entry in zip(identities,entries) if s.val(entry[10])=='1']
        actual=native_form_reader.bound_chains(form,{type_id})
        if mains!=[(self.attribute,type_id)] or not (self.chains<=actual if subset else self.chains==actual):
            raise ValueError('Compiled field path differs from the native owner: '+self.alias)


def _section_identities(body,kind,entry,owner_ids,fields,compiler_only):
    """Identify native tabular sections independently of platform tables."""
    from crs_tools.metadata import native_tabular

    if kind not in native_tabular.kinds():return {}
    rows=native_tabular.collection(body,kind)
    members=[key for row in rows for key in native_tabular.feature_ids(row)]
    if len(set(members))!=len(members) or set(members).intersection(
            {s.ZERO,entry.identity.object_id,*owner_ids,*fields.inline_slots}):
        raise ValueError('Ambiguous native tabular feature')
    features=frozenset(members) if compiler_only else entry.features
    return native_tabular.section_identities(body,kind,entry.identity,features,owner_ids=owner_ids)


def _attribute_identity(fields,key,tabular,slot,entry,ids,compiler_only):
    """Return one required member, resolving totals to their source column."""
    if tabular and key not in fields:
        # A count needs only the section. The actual chain still includes its marker.
        if key not in fields.aggregates:raise ValueError('Unverified tabular aggregate: '+key)
        key=fields.aggregate_columns.get(key)
        if key is None:return None
    component=fields[key][-1]
    if len(component)==1 and re.fullmatch(r'-[1-9][0-9]*',s.val(component[0])):return None
    if len(component)!=2 or s.val(component[0])!='0':
        raise ValueError('Unverified field path: '+key)
    oid=s.val(component[1])
    if ((not tabular and (slot is None or fields.inline_slots.get(oid)!=slot))
            or oid in ids or oid==entry.identity.object_id):
        raise ValueError('Unverified native attribute: '+key)
    if not compiler_only and oid not in entry.features:
        raise ValueError('Missing owner attribute feature: '+key)
    return key.removeprefix('Object.'),oid


def bind_main_fields(spec,entry,platform,*,compiler_only=False):
    """Bind fields and table columns using the actual owner and its features."""
    from crs_tools.changes import native_references

    alias,kind,name,attribute,paths,tables=spec
    body=native_references.generated_body(entry.body)
    layout=native_object_profiles.layout(kind,platform)
    ids=native_references.owner_ids(body,entry.identity,layout)
    fields=native_form_reader.object_paths(body,kind)
    type_id=native_references.owner_type_id(layout,ids,entry.features,'Object')
    if fields.main_types.get(alias)!=type_id or not layout.get('defaults'):
        raise ValueError('Unavailable main field type context: '+alias)
    chains=set()
    attributes=set()
    sections={}
    resolver=Resolver(None)
    available=None
    slot=layout.get('inline_collections',{}).get('Attribute',{}).get('slot')
    for path in sorted(paths):
        resolved=resolver.named_binding(fields,'Object.'+path)
        if not resolved or resolved.links:
            raise ValueError('Unverified field path: '+alias+'.'+path)
        key=resolved.terminal
        prefix,_,column=key.removeprefix('Object.').partition('.')
        parent='Object.'+prefix
        binding=fields.binding(key)
        tabular=parent in fields.tables
        if not binding or (not tabular and (column or '[' in path or path in tables)):
            raise ValueError('Unverified field path: '+alias+'.'+path)
        chains.add(resolved.components)
        if tabular:
            if available is None:
                available=_section_identities(body,kind,entry,ids,fields,compiler_only)
            if prefix not in available:
                raise ValueError('Unverified tabular section: '+alias+'.'+prefix)
            section,pairs=available[prefix]
            if len(binding[2])!=2 or s.val(binding[2][0])!='0' or s.val(binding[2][1])!=section:
                raise ValueError('Field differs from native tabular section: '+path)
            sections[prefix]=(prefix,section,pairs)
            if not column:continue
        member=_attribute_identity(fields,key,tabular,slot,entry,ids,compiler_only)
        if member:attributes.add(member)
    if len(chains)!=len(paths):raise ValueError('Ambiguous native field paths: '+alias)
    return MainFields(alias,kind,name,entry.identity.object_id,tuple(ids),attribute,
                      frozenset(chains),tuple(sorted(attributes)),tuple(sections.values())),type_id


@dataclass(frozen=True)
class LinkedFields(MainFields):
    """The compiler declaration belongs to the target, the binding starts at main."""
    main: str
    main_type: str
    reference_type: str
    fields: object


def bind_linked_fields(spec,main,entry,kind,alias,platform,*,compiler_only=False):
    """Prove a single hop from a represented main object to a retained declaration."""
    from crs_tools.changes import native_references

    main_alias,main_kind,_,attribute,paths,_=spec
    source=native_form_reader.object_paths(native_references.generated_body(main.body),main_kind)
    main_type=source.main_types.get(main_alias)
    layout=native_object_profiles.layout(kind,platform)
    body=native_references.generated_body(entry.body)
    ids=native_references.owner_ids(body,entry.identity,layout)
    type_id=native_references.owner_type_id(layout,ids,entry.features,'Ref')
    if not main_type or not layout.get('defaults') or type_id not in source.references.values():
        raise ValueError('Unverified linked field type: '+alias)
    target=native_form_reader.object_paths(body,kind)
    oid=entry.identity.object_id
    parent=main.identity.object_id
    def lookup(owner,value):
        if (owner,value)==(parent,type_id):return oid,target
    resolver=Resolver(None,lookup=lookup)
    chains=set();attributes=set()
    slot=layout.get('inline_collections',{}).get('Attribute',{}).get('slot')
    for path in sorted(paths):
        resolved=resolver.named_binding(source,'Object.'+path,parent)
        if not resolved or not resolved.links:continue  # Other paths still require ordinary verification.
        key=resolved.terminal
        if resolved.links!={oid} or key not in target or key.count('.')!=1:
            raise ValueError('Unverified linked field: '+path)
        member=_attribute_identity(target,key,False,slot,entry,ids,compiler_only)
        if member:attributes.add(member)
        chains.add(resolved.components)
    return LinkedFields(alias,kind,entry.identity.name,oid,tuple(ids),attribute,frozenset(chains),
                        tuple(sorted(attributes)),(),parent,main_type,type_id,target)


@dataclass(frozen=True)
class NamedBinding:
    components: tuple
    links: frozenset
    terminal: str


class Resolver:
    def __init__(self, index, *, lookup=None):
        self.index=index
        self.lookup=lookup
        self._fields={}
        self._targets={}
        self._bindings={}

    def fields(self, oid):
        if oid not in self._fields:
            record=self.index.inventory[oid]
            kind=metadata_structure.profile(record['kind'])['runtime_name']
            if kind not in native_form_bindings.owners():
                return None
            self.index.facts(oid)
            body=s.Parser(self.index.image[oid].decode('utf-8-sig')).documents()[0]
            self._fields[oid]=native_form_reader.object_paths(body,kind)
        return self._fields[oid]

    def _reference_target(self, type_id, owner):
        if self.index is None:
            return self.lookup(owner,type_id) if self.lookup else None
        key=(owner,type_id)
        if key not in self._targets:
            result=None
            oid=self.index.owners.get(type_id)
            if oid is not None:
                record=self.index.inventory[oid]
                alias=reference_alias(record['kind'],record['name'])
                if self.index.aliases.get(alias)==(type_id,oid):
                    fields=self.fields(oid)
                    if fields is not None:
                        result=oid,fields
            elif key in getattr(self.index,'native_field_links',{}):
                result=self.index.native_field_links[key]
            elif self.lookup is not None:
                result=self.lookup(owner,type_id)
            self._targets[key]=result
        return self._targets[key]

    def named_binding(self, fields, path, owner=None, *, columns=None):
        """Return exact native components and owners for a dot-delimited path."""
        root,separator,relative=path.partition('.')
        if root!='Object' or not separator:
            return None
        members=[_PATH_MEMBER.fullmatch(member) for member in relative.split('.')]
        if not all(members):
            return None
        names=[member.group(1) for member in members]
        indices=[member.group(2) for member in members]
        links=set();chain=[]
        while names:
            path='Object.'+'.'.join(names)
            terminal=fields.binding(path)
            components=(native_form_reader.binding_components(terminal,2) if terminal is not None
                        else (columns or {}).get(path))
            if components is not None:
                if len(indices)>1 and indices[-2] is not None and fields.collection_property(path):
                    return None
                components=_named_components(fields,names,indices,components)
                return NamedBinding(tuple(chain)+components,frozenset(links),path) if components is not None else None
            target=None
            for width in range(len(names)-1,0,-1):
                key='Object.'+'.'.join(names[:width])
                if key in fields.self_references:
                    break
                if key in fields.references:
                    target=self._reference_target(fields.references[key],owner)
                    if target is not None:
                        break
            else:
                return None
            components=_named_components(fields,names[:width],indices[:width],
                                         native_form_reader.binding_components(fields[key],2))
            if components is None:
                return None
            chain.extend(components)
            if target is not None:
                owner,fields=target
                links.add(owner)
            names=names[width:];indices=indices[width:];columns=None
        return None

    def _native_bindings(self, fields):
        identity=id(fields)
        if identity not in self._bindings:
            bindings={};tables=set()
            for path,record in (fields.list_properties | fields.list_members | fields.aggregates | fields).items():
                key=native_form_reader.binding_components(record,2)
                if key in bindings:
                    raise ValueError('Ambiguous native metadata field binding')
                bindings[key]=path
                if path in fields.tables or path in fields.value_lists:
                    tables.add(key)
            self._bindings[identity]=bindings,tables
        return self._bindings[identity]

    def _native_path(self, fields, chain):
        bindings,tables=self._native_bindings(fields)
        if not any(ROW_INDEX_UUID in component for component in chain):
            return bindings.get(chain)
        plain=[];indexed=set();previous_index=False
        for component in chain:
            if _NATIVE_INDEX.fullmatch(component):
                if previous_index or tuple(plain) not in tables:
                    return None
                indexed.add(tuple(plain));previous_index=True
            else:
                plain.append(component);previous_index=False
        path=bindings.get(tuple(plain))
        if path is not None and fields.collection_property(path):
            collection=fields.binding(path.rpartition('.')[0])
            if native_form_reader.binding_components(collection,2) in indexed:
                return None
        return path

    def _native_links(self, fields, chain, owner):
        links=set()
        while self._native_path(fields,chain) is None:
            for width in range(len(chain)-1,0,-1):
                path=self._native_path(fields,chain[:width])
                if path in fields.self_references:
                    break
                if path in fields.references:
                    target=self._reference_target(fields.references[path],owner)
                    if target is not None:
                        owner,fields=target
                        links.add(owner)
                        break
            else:
                return set()
            chain=chain[width:]
        return links

    def bound_links(self, form):
        """Find crossed targets in a known main attribute's native paths."""
        if not self.index.inventory:
            return set()
        links=set()
        for entry in native_form_reader.attribute_entries(form):
            if s.val(entry[10])!='1':
                continue
            type_id=native_form_reader.single_reference_id(entry[5])
            actual=self.index.owners.get(type_id)
            if actual is None:
                continue
            chains=native_form_reader.bound_chains(form,{type_id})
            if not chains:
                continue
            fields=self.fields(actual)
            if fields is None or not fields.references or type_id not in fields.main_types.values():
                continue
            for chain in chains:
                links.update(self._native_links(fields,chain,actual))
        return links


def require_native_paths(required, form, type_id):
    if required and form is not None and not required<=native_form_reader.bound_chains(form,{type_id}):
        raise ValueError('Compiled form is missing a native reference path, aggregate or indexed binding')


def foreign_field_paths(root, main, index, owner, type_name):
    """Prove crossings and indexed paths on a separately stored main object."""
    prefix=main.get('name','')+'.'
    paths=['Object.'+node.text[len(prefix):] for node in root.iter(native_form_reader.Q+'DataPath')
           if node.text and node.text.startswith(prefix)
           and ('[' in node.text or '.' in node.text[len(prefix):])]
    if not paths:
        return set()
    from crs_tools.changes import form_attribute_types
    resolver=Resolver(index)
    fields=resolver.fields(owner)
    if fields is None or type_name not in fields.main_types:
        return set()
    columns=form_attribute_types.additional_column_bindings(main,fields)
    result=set()
    for path in paths:
        binding=resolver.named_binding(fields,path,owner,columns=columns)
        if binding:
            result.add(binding.components)
            continue
        collection=path.split('[',1)[0]
        if (collection in fields or fields.resolves(collection,table=True) or
                any(path.startswith(key+'.') for key in fields.references.keys()|fields.self_references)):
            raise ValueError('Compiled form references an unavailable final DataPath: '+prefix+path.removeprefix('Object.'))
    return result


def verify_foreign_paths(xml, form, index):
    """Check a common form against its registered main object."""
    if 'DataPath' not in xml:
        return
    from crs_tools.changes import form_attribute_types
    root,scopes=xml_namespaces.parse(xml)
    for main in root.findall(native_form_reader.Q+'Attributes/'+native_form_reader.Q+'Attribute'):
        if main.findtext(native_form_reader.Q+'MainAttribute')!='true':
            continue
        alias=form_attribute_types.single_reference_type(main.find(native_form_reader.Q+'Type'),scopes)
        if alias in index.aliases:
            type_id,owner=index.aliases[alias]
            needed=foreign_field_paths(root,main,index,owner,alias)
            require_native_paths(needed,form,type_id)
