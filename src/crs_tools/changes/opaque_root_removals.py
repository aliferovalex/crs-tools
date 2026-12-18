"""Verify retired opaque identities from native records, without inventing XML."""
from types import SimpleNamespace

from crs_tools.metadata import native_identity
from crs_tools.repository import metadata_context
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata.forms import native_form_profiles
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_profiles
from crs_tools.metadata import native_object_reader
from crs_tools.changes import native_references
from crs_tools.repository import cf_versions


def managed_form(data,row,body,common,kind,oid,platform):
    """Prove the native managed form header without decoding application UI."""
    from crs_tools.runtime import platform_profiles

    owner='Configuration' if kind=='CommonForm' else native_form_profiles.owner_kind(kind)
    parent=data['objects'].get(row['parent_id'])
    if (not platform_profiles.legacy(platform) or parent is None
            or parent['class_id']!=metadata_identifiers.class_id(owner)
            or len(body)!=3 or native.val(body[0])!='1' or native.val(body[2])!='0'
            or oid+'.0' not in row['entries']):
        raise ValueError('Unsupported opaque managed form owner or envelope: '+oid)
    payload=body[1]
    if not isinstance(payload,list) or not payload:raise ValueError('Unsupported opaque managed form payload: '+oid)
    wrapper=native.val(payload[0])
    record=payload
    if kind=='CommonForm':
        if wrapper!='4' or len(payload)!=5:raise ValueError('Unsupported opaque common form payload: '+oid)
        record=payload[1]
    elif wrapper=='0' and len(payload)==2:
        record=payload[1]
    elif wrapper=='1' and len(payload)==2:
        inner=payload[1]
        if not isinstance(inner,list) or len(inner)!=3 or native.val(inner[0])!='0':
            raise ValueError('Unsupported opaque managed form presentation: '+oid)
        record=inner[1]
    if (not isinstance(record,list) or len(record) not in (5,6)
            or native.val(record[0])!=('13' if len(record)==5 else '14')
            or record[1] is not common or native.val(record[3])!='1'):
        raise ValueError('Opaque deletion requires a verified managed form header: '+oid)


def prove(data,image,ids,platform):
    result={};owned={oid:{} for oid in ids}
    for child,row in data['objects'].items():
        if row['parent_id'] in owned:owned[row['parent_id']][child]=row['class_id']
    for oid in sorted(owned):
        row=data['objects'][oid];kind=metadata_identifiers.class_labels().get(row['class_id'])
        raw=image[oid];docs=native.Parser(raw.decode('utf-8-sig')).documents()
        if len(docs)!=1 or not isinstance(docs[0],list):raise ValueError('Unsupported opaque deletion body: '+oid)
        body=docs[0];common=native_identity.common_identity(docs,oid);name=native.val(common[2])
        form=kind is not None and kind.endswith('Form')
        if form:
            managed_form(data,row,body,common,kind,oid,platform)
            generated=[]
        elif kind=='Language':
            if row['parent_id']!=data['root_id']:
                raise ValueError('Opaque language is not registered at the configuration root: '+oid)
            native_object_reader.language_code(docs,common)
            generated=[]
        elif kind=='FilterCriterion':
            # Native FilterCriterion header has Manager and List TypeId/ValueId
            # pairs before its typed common block. Its Pattern is an outgoing
            # type reference and must not enter the deleted identity set.
            from crs_tools.runtime import platform_profiles
            if (not platform_profiles.legacy(platform) or len(body)<3 or native.val(body[0])!='1'
                    or native.val(body[2])!=str(len(body)-3)
                    or not isinstance(body[1],list) or len(body[1])!=13 or native.val(body[1][0])!='14'
                    or not isinstance(body[1][5],list) or len(body[1][5])!=3 or native.val(body[1][5][0])!='2'
                    or body[1][5][1] is not common):
                raise ValueError('Unsupported opaque FilterCriterion deletion layout: '+oid)
            generated=[native_identity.identifier(native.val(value)) for value in body[1][1:5]]
        else:
            if kind is None:raise ValueError('Opaque removal needs a verified native layout: '+oid)
            try:layout=native_object_profiles.layout(kind,platform)
            except FileNotFoundError:raise ValueError('Opaque removal needs a verified native layout: '+kind) from None
            generated=native_references.generated_ids(raw,SimpleNamespace(object_id=oid,name=name),layout)
        if oid in generated or len(set(generated))!=len(generated):
            raise ValueError('Duplicate native generated deletion identity: '+oid)
        children=owned[oid]
        collections={} if form else native_object_reader.stored_collections(body,kind,children.values())
        if {child:cls for cls,members in collections.items() for child in members}!=children:
            raise ValueError('Opaque deletion native children differ from coverage: '+oid)
        result[oid]=dict(kind=kind,name=name,body_sha256=cf_versions.digest(raw),generated=sorted(generated),children=children)
    return result


def verify_context(data,image,proof,objects,state,platform):
    if prove(data,image,proof,platform)!=proof:raise ValueError('Opaque removal proof changed')
    for oid,row in proof.items():
        metadata=objects[oid][0];descriptor=state['objects'][oid]
        features={native.val(value) for value in metadata[13][1:]}
        raw=native.Parser(image[oid].decode('utf-8-sig')).documents()
        streams=set(descriptor['externals'])
        if (native.val(metadata[9])!=row['name'] or dict(metadata_context.children(metadata))!=row['children']
                or (features and row['kind'].endswith('Form')) or not features<=native_identity.atoms(raw) or features&set(row['generated'])
                or (streams|{oid})!=set(data['objects'][oid]['entries'])):
            raise ValueError('Opaque removal differs from the current native object: '+oid)
