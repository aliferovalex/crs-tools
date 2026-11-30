"""Confirm form field dereferences against an exact compiled metadata graph."""
import re

import metadata_structure
import native_form_bindings
import native_form_reader
import native_metadata as s
import native_object_profiles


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
            return None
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
                return (tuple(chain)+components,links) if components is not None else None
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

    def bound_links(self, form, owner):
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
            if actual!=owner:
                chains={chain for chain in chains if any(_NATIVE_INDEX.fullmatch(value) for value in chain)}
            if not chains:
                continue
            fields=self.fields(actual)
            if fields is None or not fields.references or type_id not in fields.main_types.values():
                continue
            for chain in chains:
                links.update(self._native_links(fields,chain,actual))
        return links
