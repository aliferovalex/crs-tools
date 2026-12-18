"""Bind whole additional indexes to verified fields of an opaque owner."""

from crs_tools.storage.frozen_inputs import frozen_bytes
from xml.etree import ElementTree as ET

from crs_tools.metadata import native_identity
from crs_tools.metadata import metadata_structure
from crs_tools.formats import cf_records
from crs_tools.changes import native_owner_paths
from crs_tools.metadata import native_resource_references
from crs_tools.metadata import native_streams
from crs_tools.metadata import index_selectors
from crs_tools.changes import role_rights_members
from crs_tools.changes import xml_compare


OPTION = 'bootstrap-opaque-indexes'
SUFFIX = '/Ext/AdditionalIndexes.xml'
NS = '{http://v8.1c.ru/8.3/xcf/extrnprops}'
KINDS = frozenset(('Catalog','Document','AccumulationRegister'))


def index_targets(owner, members, path, raw):
    xml_compare.file_document(path,raw)
    root = ET.fromstring(raw)
    if root.tag!=NS+'AdditionalIndexes':
        raise ValueError('Invalid AdditionalIndexes document: '+path)
    name = owner['kind']+'.'+owner['name']
    refs = set()
    indexes = set()
    chains = {}
    selectors = {}
    for index in root.findall(NS+'AdditionalIndex'):
        identifier = native_identity.identifier(index.get('id',''))
        indexes.add(identifier)
        table = index.findtext(NS+'Table')
        if table==name:
            table_id = owner['owner_id']
            prefix = ()
            kinds = role_rights_members.FIELD_WRAPPERS[owner['kind']]
            standard = index_selectors.STANDARD_FIELDS[owner['kind']]
        elif table and table.startswith(name+'.') and owner['kind'] in role_rights_members.TABULAR_OWNERS:
            prefix = ('TabularSection',table[len(name)+1:])
            chain = role_rights_members.member_chain(members,prefix)
            if not chain:
                raise ValueError('AdditionalIndexes table does not belong to the native owner: '+table)
            chains[prefix] = chain
            table_id = chain[-1]['id']
            kinds = ('Attribute',)
            standard = {index_selectors.TABULAR_LINE_NUMBER[owner['kind']]:'LineNumber'}
        else:
            raise ValueError('AdditionalIndexes table does not belong to the native owner: '+str(table))
        refs.add(table_id)
        codes = {field:code for code, field in standard.items()}
        selected = {}
        for group in ('IndexedFields','AdditionalFields'):
            selected[group] = []
            for field in index.findall(NS+group+'/'+NS+'Field'):
                matches = [(*prefix,kind,field.text) for kind in kinds if (*prefix,kind,field.text) in members]
                if len(matches)>1 or matches and field.text in codes:
                    raise ValueError('Ambiguous native AdditionalIndexes field: '+str(field.text))
                if matches:
                    field_path, = matches
                    chain = role_rights_members.member_chain(members,field_path)
                    chains[field_path] = chain
                    refs.add(chain[-1]['id'])
                    selected[group].append(chain[-1]['id'])
                elif field.text in codes:
                    selected[group].append(codes[field.text])
                else:
                    raise ValueError('Unknown AdditionalIndexes field for '+table+': '+str(field.text))
        selectors[identifier] = [table_id, selected['IndexedFields'], selected['AdditionalFields']]
    return dict(references=sorted(refs),indexes=sorted(indexes),selectors=selectors),[chains[key] for key in sorted(chains)]


def verify_stream(raw, proof):
    indexes = set()
    refs = native_resource_references.additional_indexes(raw,index_ids=indexes)
    if refs!=set(proof['references']) or indexes!=set(proof['indexes']):
        raise ValueError('AdditionalIndexes stream differs from the verified native UUIDs')
    if 'selectors' in proof:
        selectors = {row.identity:[row.table, list(row.indexed_fields), list(row.additional_fields)]
                     for row in native_resource_references.additional_index_rows(raw)}
        if selectors != proof['selectors']:
            raise ValueError('AdditionalIndexes selectors differ from the verified table')


def route_for_path(data, path, row):
    if not path.endswith(SUFFIX) or len(row['owner_ids'])!=1:
        return None
    oid, = row['owner_ids']
    owner = data['objects'].get(oid)
    if not owner or owner['definition'] is not None:
        return None
    kind = native_owner_paths.file_kind(data,oid,path)
    if kind not in KINDS:
        return None
    suffix, = (suffix for suffix,rule in native_streams.routes(kind).items() if rule['codec']=='AdditionalIndexes')
    return oid+suffix,dict(owner_id=oid,kind=kind,name=path.split('/')[-3],path=path,
                          definition=path[:-len(SUFFIX)]+'.xml',codec='AdditionalIndexes')


def verify_owners(data, read, platform, routes):
    paths = {route['definition'] for route in routes.values()}
    chains = [native_owner_paths.owner_chain(data,route['owner_id']) for route in routes.values()]
    registered = set(native_owner_paths.declarations(data,read,platform,chains,paths,label='Additional indexes'))
    expected = {tuple(route[field] for field in ('owner_id','kind','name','definition')) for route in routes.values()}
    if registered!=expected:
        raise ValueError('AdditionalIndexes owner differs from its native registration')


def empty_candidates(data, files):
    routes = {}
    for path,row in files.items():
        found = route_for_path(data,path,row)
        if found and found[0] in data['entries']:
            key,route = found
            routes[key] = route
    return routes


def unrepresented_routes(data, read, platform, paths):
    folders = {metadata_structure.folder(kind):kind for kind in KINDS}
    selectors = {}
    for path in paths:
        parts = path.split('/')
        if path.endswith(SUFFIX) and len(parts)==4 and parts[0] in folders:
            selectors[folders[parts[0]]+'.'+parts[1]] = path
    registered = native_owner_paths.registered_names(data,read,platform,selectors,label='Additional indexes')
    for name,row in registered.items():
        path = selectors[name]
        if row['path'][:-4]+SUFFIX!=path:
            raise ValueError('AdditionalIndexes is outside the registered owner path: '+path)
        key,route = route_for_path(data,path,dict(owner_ids=[row['owner_id']]))
        entry = data['entries'].get(key)
        if entry and (entry['outputs'] or entry['owner_id']!=route['owner_id']):
            raise ValueError('AdditionalIndexes source ownership differs: '+path)
        yield key,route


def unrepresented_source(read, entries, key):
    if key not in entries:
        return None
    proof = dict(references=[],indexes=[])
    try:
        verify_stream(read(key)[1],proof)
    except ValueError as error:
        raise ValueError('The unrepresented AdditionalIndexes source is not empty or cannot be verified: '+key) from error
    return proof


def empty_unrepresented_paths(data, source, platform, paths):
    if not paths:
        return set()
    with cf_records.open_cf_records(source,file_backed=True) as read:
        ignored=set()
        for key,route in unrepresented_routes(data,read,platform,paths):
            unrepresented_source(read,data['entries'],key)
            ignored.add(route['path'])
        return ignored


def routes(data, frozen, working, snapshot, source, platform):
    if source is None:
        return {}
    candidates = {}
    for path in snapshot.keys()&data['files'].keys():
        row = data['files'][path]
        if row['sha256']==snapshot[path]['sha256']:
            continue
        found = route_for_path(data,path,row)
        if not found:
            continue
        key,route = found
        entry = data['entries'].get(key)
        if not entry or entry['owner_id']!=route['owner_id'] or entry['status']!='supported' or entry['outputs']!=[path]:
            raise ValueError('AdditionalIndexes source ownership differs: '+path)
        old = frozen_bytes(frozen,path,row)
        new = frozen_bytes(working,path,snapshot[path])
        if not xml_compare.file_equal(path,old,new):
            candidates[key] = (route,old,new)
    missing = {path for path in snapshot.keys()-data['files'].keys() if path.endswith(SUFFIX)}
    if not candidates and not missing:
        return {}
    result = {}
    with cf_records.open_cf_records(source,file_backed=True) as read:
        if candidates:verify_owners(data,read,platform,{key:row[0] for key,row in candidates.items()})
        for key,route in unrepresented_routes(data,read,platform,missing):
            path = route['path']
            candidates[key] = (route,None,frozen_bytes(working,path,snapshot[path]))
        for key,(route,old,new) in candidates.items():
            path = route['path']
            members = role_rights_members.read_members(read(route['owner_id'])[1],route)
            if old is None:
                before = unrepresented_source(read,data['entries'],key)
            else:
                before,_ = index_targets(route,members,path,old)
                verify_stream(read(key)[1],before)
            after,targets = index_targets(route,members,path,new)
            result[key] = dict(route,before=before,after=after,members=targets)
    return result


def compiler_targets(routes):
    for route in routes.values():
        owner = dict(owner_id=route['owner_id'],kind=route['kind'],name=route['name'],path=route['definition'])
        yield owner
        for chain in route['members']:
            yield dict(owner,members=chain)
