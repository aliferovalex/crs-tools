"""Verify native-only participants of a whole ExchangePlan Content.xml."""
from crs_tools.storage.frozen_inputs import frozen_bytes
from xml.etree import ElementTree as ET

from crs_tools.formats import cf_records
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import native_owner_paths
from crs_tools.metadata import native_resource_references
from crs_tools.metadata import native_streams
from crs_tools.changes import partial_role_rights
from crs_tools.changes import xml_compare


SUFFIX, = (suffix for suffix,route in native_streams.routes('ExchangePlan').items()
           if route['codec']=='ExchangePlanContent')
MODES={'Deny':0,'Allow':1}
CONTENT_PATH='/Ext/Content.xml'


def members(path,raw):
    if raw is None:return {}
    xml_compare.file_document(path,raw)
    return xml_compare.exchange_members(ET.fromstring(raw))


def edited_owners(data,frozen,working,snapshot,source,platform):
    """Select represented plans whose edited resource needs native context."""
    cls=metadata_identifiers.class_id('ExchangePlan')
    expected={}
    for path in snapshot.keys()&data['files'].keys():
        if not path.endswith(CONTENT_PATH):continue
        previous=data['files'][path]
        if snapshot[path]['sha256']==previous['sha256'] or len(previous['owner_ids'])!=1:continue
        oid,=previous['owner_ids']
        owner=data['objects'][oid]
        if owner['class_id']!=cls or owner['definition'] is None:continue
        raw=frozen_bytes(working,path,snapshot[path])
        if not xml_compare.file_equal(path,frozen_bytes(frozen,path,previous),raw):
            expected[path]=raw
    return {data['entries'][key]['owner_id'] for key in prove(data,data,frozen,expected,source,platform)}


def prove(data,target,frozen,expected,source,platform,*,file_owners=None):
    if source is None or not expected or not any(row['definition'] is None for row in data['objects'].values()):
        return {}
    cls=metadata_identifiers.class_id('ExchangePlan')
    candidates={}
    for path,raw in expected.items():
        if not path.endswith(CONTENT_PATH):continue
        file=data['files'].get(path)
        owners=file_owners.get(path,()) if file_owners is not None else (file or {}).get('owner_ids',())
        if len(owners)!=1:continue
        oid,=owners
        owner=target['objects'].get(oid)
        if not owner or owner['class_id']!=cls:continue
        key=oid+SUFFIX
        definition=owner['definition']
        canonical=definition['path'][:-4]+CONTENT_PATH if definition else None
        source_present=oid in data['objects']
        if source_present:
            entry=data['entries'].get(key)
            if not entry or entry['status']!='supported' or len(entry['outputs'])!=1 or entry['owner_id']!=oid:
                continue
            old_path,=entry['outputs']
            if path not in (old_path,canonical):continue
            old_file=data['files'].get(old_path)
            if not old_file or old_file['owner_ids']!=[oid]:continue
            previous=frozen_bytes(frozen,old_path,old_file)
        else:
            if path!=canonical:continue
            previous=None
        before,after=members(path,previous),members(path,raw)
        if before is not None and after is not None:
            candidate=source_present,before,after
            if candidates.setdefault(key,candidate)!=candidate:
                raise ValueError('Multiple ExchangePlan content files for native stream: '+key)
    if not candidates:return {}
    names={name for _,old,new in candidates.values() for name in old.keys()|new.keys()}
    with cf_records.open_cf_records(source,file_backed=True) as read:
        bindings=native_owner_paths.registered_names(data,read,platform,names,label='Exchange plan content')
        bindings={name:row for name,row in bindings.items() if row['kind'] in partial_role_rights.CONTEXT_KINDS}
    result={}
    for key,(source_present,old,new) in candidates.items():
        before={name:dict(bindings[name],mode=old[name]) for name in old.keys()&bindings.keys()}
        after={}
        for name in new.keys()&bindings.keys():
            binding=bindings[name]
            row=target['objects'].get(binding['owner_id'])
            if row is None:continue
            definition=row['definition']
            if definition is None or definition['path']==binding['path']:
                after[name]=dict(binding,mode=new[name],temporary=definition is None)
        if before or after:result[key]=dict(source_present=source_present,before=before,after=after)
    return result


def owner_ids(proofs):
    return {row['owner_id'] for plan in proofs.values() for side in ('before','after') for row in plan[side].values()}


def compiler_targets(proofs):
    return [row for plan in proofs.values() for row in plan['after'].values() if row['temporary']]


def verify_modes(key,raw,bindings,owners):
    modes=native_resource_references.exchange_plan_modes(raw) if raw is not None else {}
    expected={row['owner_id']:MODES.get(row['mode'],-1) for row in bindings.values()}
    if any(modes.get(oid)!=expected.get(oid) for oid in owners):
        raise ValueError('Exchange plan participant or AutoRecord differs from verified content: '+key)


def verify(proofs,source,target):
    if not proofs:return
    for side,path in (('before',source),('after',target)):
        keys={key for key,plan in proofs.items() if side=='after' or plan['source_present']}
        if not keys:continue
        for key,raw in cf_records.read_records(path,keys).items():
            plan=proofs[key]
            verify_modes(key,raw,plan[side],owner_ids({key:plan}))
