"""Final reference identities with compiled bodies or verified source records.

Compiled objects are never represented as repository snapshots or source versions.
"""
import uuid
from dataclasses import dataclass

import external_data
import metadata_context
import metadata_targets
import native_metadata as s
import serialization_context as contexts
import native_object_profiles
import repository_metadata


def feature_ids(metadata):
    row=metadata[13]
    if not row or s.val(row[0])!=str(len(row)-1):raise ValueError('Invalid reference features')
    result=frozenset(str(uuid.UUID(s.val(value))) for value in row[1:])
    if len(result)!=len(row)-1:raise ValueError('Duplicate reference features')
    return result


@dataclass(frozen=True)
class Entry:
    identity: metadata_targets.Target
    body: bytes
    features: frozenset


@dataclass(frozen=True)
class FileEntry:
    identity: metadata_targets.Target
    body: bytes
    files: dict


class Catalog:
    def __init__(self,request,targets=None,*,source_objects=None):
        self.request=request
        self.source=metadata_context.context_objects(request['context']) if source_objects is None else source_objects
        self.targets=metadata_targets.index(self.source) if targets is None else metadata_targets.index(targets)
        self.compiled={}

    def type_id(self,kind,name,category=None,section=None,*,storage=None):
        import metadata_structure
        kind=metadata_structure.profile(kind)['runtime_name']
        if section is not None:
            if category not in ('TabularSection','TabularSectionRow'):raise ValueError('Unsupported generated tabular type category')
            identity=self.select(kind,name,label='Referenced tabular owner')
            entry=self.load(identity,storage,label='Tabular reference')
            values=tabular_generated_types(entry,kind)
            if section not in values:raise ValueError('Referenced tabular section is missing: '+kind+'.'+name+'.'+section)
            return values[section][0 if category=='TabularSection' else 2]
        if kind not in native_object_profiles.profiles():
            raise ValueError('Reference type requires a compiled CF index for metadata class: '+kind)
        identity=self.select(kind,name,label='Referenced type')
        entry=self.load(identity,storage,label='Reference type')
        return reference_type_id(entry,kind,self.request['platform'],category)

    def select(self,kind,name,label='Reference'):
        import metadata_identifiers as ids
        chain=native_object_profiles.generated_owner_chain(kind)
        if len(chain)>1:
            return self.targets.registered_path(chain,name.split('.'),label)
        matches=self.targets.find({ids.class_id(kind)},name)
        if not matches:raise ValueError(label+' is missing from current context or final configuration: '+kind+'.'+name)
        if len(matches)!=1:raise ValueError('Ambiguous '+label.lower()+' metadata: '+kind+'.'+name)
        return matches[0]

    def register(self,oid,body,features):
        matches=[row for row in self.targets.targets if row.object_id==oid]
        if len(matches)!=1 or not isinstance(body,bytes) or len(body)>s.MAX_BYTES:raise ValueError('Invalid compiled reference body')
        self.compiled[oid]=Entry(matches[0],body,frozenset(features))

    def source_identity(self,identity):
        """Prove source identity separately from a validated final name."""
        m=self.source[identity.object_id][0]
        if (s.val(m[2]),s.val(m[3]),s.val(m[4]))!=(identity.class_id,identity.parent_id,identity.owner_id):raise ValueError('Final/source reference identity mismatch')
        name=s.val(m[9])
        if name!=identity.name and self.targets.renames.get(identity.object_id)!=(name,identity.name):raise ValueError('Final/source reference identity mismatch')
        return metadata_targets.Target(identity.object_id,identity.class_id,identity.parent_id,identity.owner_id,name,frozenset(metadata_context.children(m)))

    def load(self,identity,storage=None,label='Reference'):
        oid=identity.object_id
        if oid in self.compiled:return self.compiled[oid]
        if oid not in self.source:raise ValueError('Reference definition is not compiled: '+identity.name)
        m=self.source[oid][0]
        source_identity=self.source_identity(identity)
        if storage is not None:
            (_,docs,body,_),=external_data.iter_native(storage,{oid},stream_filter=lambda *_:False)
            saved=docs[0]
            if (any(s.val(saved[field])!=s.val(m[field]) for field in (2,3)) or int(s.val(saved[5]))!=int(s.val(m[5]))
                    or any(repository_metadata.version_bytes(saved,field)!=repository_metadata.version_bytes(m,field)
                           for field in (7,8))):
                raise ValueError(label+' version storage/context mismatch')
            raw=s.inflate(body)
        else:
            snapshots=self.request.get('reference_snapshots',self.request.get('snapshots',{}))
            if oid==self.request.get('object_id') and 'snapshot' in self.request:snapshots=dict(snapshots,**{oid:self.request['snapshot']})
            if not isinstance(snapshots,dict) or oid not in snapshots:raise ValueError('Referenced object snapshot is required: '+oid)
            frame=contexts.read(dict(self.request,snapshot=snapshots[oid]),oid,
                mismatch_error=label+' snapshot/context mismatch',context_objects=self.source)
            if feature_ids(frame.saved[0])!=feature_ids(m):raise ValueError(label+' snapshot features mismatch')
            raw=s.inflate(frame.data)
        return Entry(source_identity,raw,feature_ids(m))

    def source_files(self,identities,storage,label='Reference files',*,names=None):
        """Verify the complete version map and read only requested payloads."""
        identities={row.object_id:row for row in identities};result={}
        for oid,docs,body,streams in external_data.iter_native(storage,identities.keys(),
                stream_filter=None if names is None else lambda _,name:name in names):
            if oid not in self.source:raise ValueError(label+' requires an existing source object')
            m=self.source[oid][0];saved=docs[0]
            source_identity=self.source_identity(identities[oid])
            if (len(docs)!=3 or any(s.val(saved[field])!=s.val(m[field]) for field in (2,3,4,9))
                    or int(s.val(saved[5]))!=int(s.val(m[5]))
                    or any(repository_metadata.version_bytes(saved,field)!=repository_metadata.version_bytes(m,field)
                           for field in (7,8))):
                raise ValueError(label+' version storage/context mismatch')
            if repository_metadata.stream_versions(saved)!=repository_metadata.stream_versions(m):
                raise ValueError(label+' external versions/context mismatch')
            result[oid]=FileEntry(source_identity,s.inflate(body),{name:s.inflate(raw) for name,raw in streams.items()})
        return result


def matches_generated_shape(body,shape):
    if (not isinstance(body,list) or len(body)<2 or not isinstance(body[1],list)
            or len(body[1])!=shape['header_length'] or s.val(body[0])!=shape['body_marker']
            or s.val(body[1][0])!=shape['header_marker']):
        return False
    prefix=shape.get('header_prefix',[])
    if any(not isinstance(value,s.Atom) or s.val(value)!=marker
           for value,marker in zip(body[1],prefix)):
        return False
    length=shape.get('body_length')
    if length is not None and len(body)!=length:return False
    slot=shape.get('body_count_slot')
    if slot is not None:
        return len(body)>slot and s.val(body[slot])==str(len(body)-slot-1)
    return length is not None


def generated_layout(body,layout):
    """Select the proven identity layout before following any UUID slots."""
    for variant in layout.get('generated_layout_variants',()):
        if matches_generated_shape(body,variant['generated_shape']):
            return layout | variant
    shape=layout.get('generated_shape')
    if shape is None:
        template=s.Parser(layout['template']).documents()[0]
        shape=dict(body_length=len(template),header_length=len(template[1]),
                   body_marker=s.val(template[0]),header_marker=s.val(template[1][0]))
    if not any(matches_generated_shape(body,row) for row in (shape,*layout.get('alternate_generated_shapes',()))):
        raise ValueError('Unsupported reference type native layout')
    return layout


def generated_ids(raw,identity,layout):
    import native_object_reader as xml
    docs=s.Parser(raw.decode('utf-8-sig')).documents()
    if len(docs)!=1:raise ValueError('Unsupported reference type documents')
    body=docs[0];layout=generated_layout(body,layout)
    path=xml.common_path(layout)
    try:
        common=xml.at(body,path)
        constraint=layout.get('common_container')
        if constraint:
            container=xml.at(body,path[:-1])
            if len(container)!=constraint['length'] or s.val(container[0])!=constraint['marker']:
                raise ValueError('Unsupported reference type common identity container')
    except (IndexError,TypeError):raise ValueError('Unsupported reference type common identity') from None
    if (xml.common_identity_uuid(common)!=identity.object_id
            or not isinstance(common[2],s.Atom) or not common[2].quoted or s.val(common[2])!=identity.name):
        raise ValueError('Reference type body/metadata identity mismatch')
    slots=[body[1][slot] for slot in layout['generated_slots']]
    if any(not isinstance(item,s.Atom) or item.quoted for item in slots):raise ValueError('Invalid generated reference type UUIDs')
    result=[str(uuid.UUID(s.val(item))) for item in slots]
    if len(set(result+[identity.object_id]))!=len(result)+1 or s.ZERO in result:raise ValueError('Invalid generated reference type UUIDs')
    return result


def reference_type_id(entry,kind,platform,category=None):
    layout=native_object_profiles.layout(kind,platform)
    if category is None:category=layout.get('reference_category','Ref')
    categories=layout.get('generated_categories',('Object','Ref','Selection','List','Manager'))
    if category not in categories or len(layout['generated_slots'])!=len(categories)*2:
        raise ValueError('Unsupported generated reference category')
    generated=generated_ids(entry.body,entry.identity,layout)
    if entry.features.intersection(generated):raise ValueError('Generated reference type UUID overlaps a feature')
    return generated[categories.index(category)*2]


def tabular_generated_types(entry,kind):
    import native_tabular
    docs=s.Parser(entry.body.decode('utf-8-sig')).documents()
    if len(docs)!=1:raise ValueError('Unsupported tabular reference type documents')
    return native_tabular.generated_types(docs[0],kind,entry.identity,entry.features)


def known_generated_ids(entry,kind,platform):
    """Read source identity sets for dependency removal, including tabular types."""
    import native_tabular
    result=set()
    if kind in native_object_profiles.profiles() and native_object_profiles.reference_types(kind):
        result.update(generated_ids(entry.body,entry.identity,native_object_profiles.layout(kind,platform)))
    if kind in native_tabular.kinds():
        tabular={value for values in tabular_generated_types(entry,kind).values() for value in values}
        if result & tabular:raise ValueError('Tabular generated UUID overlaps an owner type')
        result.update(tabular)
    return result


def catalog(request):
    result=request.get('_native_references')
    if result is None:return Catalog(request)
    if not isinstance(result,Catalog):raise ValueError('Invalid internal native reference catalog')
    return result
