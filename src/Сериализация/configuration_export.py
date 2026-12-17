"""Plan complete hierarchical export changes against a version-bound baseline.

ConfigDumpInfo binds the source export to repository objects and streams. File
contents, not its potentially stale target versions, determine the change set.
"""
import metadata_context
import hashlib,json,re,uuid
from collections import ChainMap
from collections.abc import MutableMapping
from dataclasses import dataclass,field
from itertools import chain
from pathlib import Path
from xml.etree import ElementTree as E
from xml.parsers import expat
from xml.sax.saxutils import escape
import native_metadata as s
import metadata_structure as structure
import export_xml as preparation
import native_object_profiles as profiles
import repository_metadata
import xml_compare
import resource_limits as limits

Q=preparation.Q
D='{http://v8.1c.ru/8.3/xcf/dumpinfo}'


def replace_root_registrations(raw, ordered):
    """Change only the registrations section, preserving the compiler's root XML spelling."""
    ordered=tuple(ordered)
    parser=expat.ParserCreate(namespace_separator='}')
    section=[Q[1:]+name for name in ('MetaDataObject','Configuration','ChildObjects')]
    path=[]
    start=end=None
    prefix=''

    def open_element(name,_):
        nonlocal start,prefix
        path.append(name)
        if path==section:
            if start is not None:
                raise ValueError('Duplicate CFE root registrations')
            at=parser.CurrentByteIndex
            start=raw.index(b'>',at)+1
            tag=raw[at+1:start-1].split(None,1)[0].rstrip(b'/')
            prefix=tag[:-len(b'ChildObjects')].decode('utf-8')

    def close_element(_):
        nonlocal end
        if path==section:
            end=parser.CurrentByteIndex
        path.pop()

    parser.StartElementHandler=open_element
    parser.EndElementHandler=close_element
    parser.Parse(raw,True)
    if start is None or end is None or start>end:
        raise ValueError('Cannot locate CFE root registrations')
    if any(not kind.startswith(Q) or not kind.removeprefix(Q).isidentifier() or not name for kind,name in ordered):
        raise ValueError('Invalid CFE root registration')
    tags=[(prefix+kind.removeprefix(Q),escape(name)) for kind,name in ordered]
    lines=[f'\t\t\t<{kind}>{name}</{kind}>' for kind,name in tags]
    replacement=('\r\n'+'\r\n'.join(lines)+'\r\n\t\t').encode('utf-8')
    if raw[start-2:start]==b'/>':
        return raw if not tags else raw[:start-2]+b'>'+replacement+f'</{prefix}ChildObjects>'.encode('utf-8')+raw[end:]
    return raw[:start]+replacement+raw[end:]


def folder(tag):
    return {'BusinessProcess':'BusinessProcesses','FilterCriterion':'FilterCriteria','ChartOfAccounts':'ChartsOfAccounts','ChartOfCharacteristicTypes':'ChartsOfCharacteristicTypes','ChartOfCalculationTypes':'ChartsOfCalculationTypes'}.get(tag,tag if tag.endswith('s') else tag+'s')


def export_paths(base, *, exclude=()):
    """Git worktrees and the local CRS cache are not configuration files."""
    def walk(directory):
        for path in sorted(directory.iterdir()):
            if path.name in excluded or directory==base and path.name in root_excluded:continue
            if path.is_symlink() or base not in path.resolve().parents:raise ValueError('Export path escapes its directory')
            if path.is_dir():yield from walk(path)
            elif path.is_file():yield path
    excluded=set(exclude)
    root_excluded={'.git','.gitignore','.crs-cache'}
    return walk(base)


def require_complete_directory(directory):
    base=Path(directory).resolve()
    if (base/'.crs-partial.json').exists():
        raise ValueError('Partial XML workspace cannot use complete-configuration preparation; use its coverage map and addressed module preparation')


def complete_directory(directory):
    base=Path(directory).resolve()
    if not base.is_dir():raise ValueError('Missing export directory')
    require_complete_directory(base)
    return base


class ExportFiles(MutableMapping):
    """Indexed, verified reads with a small overlay for synthesized resources."""
    def __init__(self, base, entries):
        self.base=base
        self.entries=entries
        self.overrides={}

    def __iter__(self):
        return chain(self.entries,(name for name in self.overrides if name not in self.entries))

    def __len__(self):
        return len(self.entries)+len(self.overrides.keys()-self.entries.keys())

    def __contains__(self, name):
        return name in self.overrides or name in self.entries

    def identity(self, name):
        if name in self.overrides:
            raw=self.overrides[name]
            return len(raw),hashlib.sha256(raw).hexdigest()
        return self.entries.get(name)

    def __getitem__(self, name):
        if name in self.overrides:return self.overrides[name]
        size,digest=self.entries[name]
        path=self.base/name
        try:
            if path.resolve()!=path:
                raise ValueError('Export path changed after indexing: '+name)
            with path.open('rb') as source:
                raw=source.read(size+1)
        except OSError as error:
            raise ValueError('Export file changed after indexing: '+name) from error
        if len(raw)!=size or hashlib.sha256(raw).hexdigest()!=digest:
            raise ValueError('Export file changed after indexing: '+name)
        return raw

    def __setitem__(self, name, raw):
        if len(raw)>limits.get('export_file_bytes',s.MAX_BYTES):raise ValueError('Oversized export replacement: '+name)
        self.overrides[name]=raw

    def __delitem__(self, name):
        if name not in self:raise KeyError(name)
        self.entries.pop(name,None)
        self.overrides.pop(name,None)

    def select(self, names):
        names=set(names)
        selected=ExportFiles(self.base,{name:self.entries[name] for name in names if name in self.entries})
        selected.overrides={name:self.overrides[name] for name in names if name in self.overrides}
        return selected


def index_files(directory, *, exclude=(), file_backed=True):
    base=complete_directory(directory)
    per_file=limits.get('export_file_bytes',s.MAX_BYTES)
    total_budget=limits.get('export_total_bytes',s.MAX_BYTES*8,file_backed=file_backed)
    count_budget=limits.get('export_files',65536,file_backed=file_backed)
    entries={};files={};total=0
    for path in export_paths(base,exclude=exclude):
        if count_budget is not None and len(entries)>=count_budget:raise ValueError('Configuration export exceeds export_files')
        size=path.stat().st_size;total+=size
        if size>per_file or total_budget is not None and total>total_budget:raise ValueError('Oversized configuration export')
        name=path.relative_to(base).as_posix()
        digest=hashlib.sha256()
        with path.open('rb') as source:
            if file_backed:
                remaining=size
                while remaining:
                    chunk=source.read(min(remaining,1024*1024))
                    if not chunk:raise ValueError('Export file changed during indexing: '+name)
                    digest.update(chunk);remaining-=len(chunk)
                if source.read(1):raise ValueError('Export file changed during indexing: '+name)
            else:
                raw=source.read(size+1)
                if len(raw)!=size:raise ValueError('Export file changed during indexing: '+name)
                digest.update(raw);files[name]=raw
        entries[name]=(size,digest.hexdigest())
    return ExportFiles(base,entries) if file_backed else files


def inventory(directory, *, file_backed=False, files=None):
    from partial_resource_files import ROOT_RESOURCE_PLAN

    base=complete_directory(directory)
    if files is None:
        files=index_files(base,file_backed=file_backed)
    objects={};by_path={}
    for name in files:
        if not xml_compare.xml_source_file(name) or name=='ConfigDumpInfo.xml':continue
        raw=files[name]
        if b'<!DOCTYPE' in raw.upper():raise ValueError('Export DOCTYPE is unsupported')
        node=E.fromstring(raw)
        if node.tag!=Q+'MetaDataObject':continue
        xml=raw.decode('utf-8-sig')
        kind,oid,label=preparation.metadata(xml);structure.profile(kind)
        if oid in objects:raise ValueError('Duplicate export object UUID')
        record=dict(id=oid,kind=kind,name=label,path=name,node=node[0],files=[name],parent_id=None)
        if file_backed:record['_xml_files']=files
        else:record['xml']=xml
        objects[oid]=record;by_path[name]=record
    if 'Configuration.xml' not in by_path or by_path['Configuration.xml']['kind']!='Configuration':raise ValueError('Complete export requires Configuration.xml')
    root=by_path['Configuration.xml'];root['parent_id']=s.ZERO;visiting=set();visited=set()
    def walk(owner):
        if owner['id'] in visiting:raise ValueError('Cyclic export object tree')
        if owner['id'] in visited:raise ValueError('Export object has multiple owners')
        visiting.add(owner['id']);visited.add(owner['id'])
        children=owner['node'].find(Q+'ChildObjects');rules={r['xml_name']:r for r in structure.profile(owner['kind'])['collections']}
        seen=set()
        for node in ([] if children is None else children):
            tag=node.tag.removeprefix(Q);rule=rules.get(tag)
            if node.tag!=Q+tag or rule is None:raise ValueError('Unknown export child collection')
            if rule['storage']!='stored_name':continue
            name=node.text or ''
            if node.attrib or len(node) or not name or '/' in name or '\\' in name or name in ('.','..') or (tag,name) in seen:raise ValueError('Invalid or duplicate stored export child')
            seen.add((tag,name))
            prefix='' if owner is root else str(Path(owner['path']).with_suffix('')).replace('\\','/')+'/'
            path=prefix+folder(tag)+'/'+name+'.xml';child=by_path.get(path)
            if child is None or child['kind']!=rule['item_type'] or child['name']!=name:raise ValueError('Missing or inconsistent stored export child: '+path)
            child['parent_id']=owner['id'];walk(child)
        visiting.remove(owner['id'])
    walk(root)
    if visited!=set(objects):raise ValueError('Orphan metadata file outside the exported child tree')
    companions = (name for name in files if name not in by_path and name not in ('ConfigDumpInfo.xml',ROOT_RESOURCE_PLAN))
    bind_companions(objects, companions, root=root)
    return base,files,objects,root


def bind_companions(objects, companions, *, root=None):
    # The closest metadata definition owns each companion directory. Root streams
    # are exported under Ext/, rather than under a Configuration/ directory.
    owners={record['path'][:-4]:record for record in objects.values()}
    for name in companions:
        directory=name.rpartition('/')[0]
        while directory and directory not in owners:
            directory=directory.rpartition('/')[0]
        owner=owners.get(directory,root if name.startswith('Ext/') else None)
        if owner is None:raise ValueError('Unowned export file: '+name)
        owner['files'].append(name)


def source_versions(objects):
    expected={}
    for oid,docs in objects.items():
        m=docs[0]
        versions={oid:repository_metadata.version_bytes(m,8).hex(),**repository_metadata.stream_versions(m)}
        if repository_metadata.revision(m)=='6':
            versions={name:repository_metadata.wire_version(repository_metadata.compiler_uuid(version))
                      for name,version in versions.items()}
        expected.update(versions)
    return expected


def baseline_versions(raw,objects,bindings=()):
    if raw is None or b'<!DOCTYPE' in raw.upper():raise ValueError('Source export needs ConfigDumpInfo.xml')
    top=E.fromstring(raw)
    if top.tag!=D+'ConfigDumpInfo' or top.get('format')!='Hierarchical':raise ValueError('Only hierarchical source exports are supported')
    found={}
    for node in top.iter(D+'Metadata'):
        value=node.get('configVersion')
        if value is None:continue # Inline fields do not have separate repository bodies.
        oid=node.get('id')
        if not oid or oid in found or not re.fullmatch('[0-9a-fA-F]{40}',value):raise ValueError('Invalid source export version map')
        found[oid]=value.lower()
    from export_snapshot import check_versions
    from partial_vendor_support import permitted_version_gap
    check_versions(found,source_versions(objects),permitted_version_gap(bindings) if bindings else (),
                   error='Source export object/stream versions differ from the current repository')


def runtime_kind(record,objects):
    if record['kind']=='Form':return structure.profile(objects[record['parent_id']]['kind'])['runtime_name']+'Form'
    return structure.profile(record['kind'])['runtime_name']


def class_id(record,objects,source_hint=None):
    if record['parent_id']==s.ZERO:return structure.profile(record['kind'])['class_id']
    parent=objects[record['parent_id']]
    rules=[row for row in structure.profile(parent['kind'])['collections'] if row['storage']=='stored_name' and row['item_type']==record['kind']]
    values={row['item_class_id'] for row in rules if row.get('item_class_id')}
    if len(values)>1:raise ValueError('Ambiguous stored metadata class: '+record['kind'])
    bindings={value for value in (next(iter(values),None),record.get('_class_id'),objects.get(record.get('id'),{}).get('_class_id'),source_hint) if value}
    if len(bindings)>1:raise ValueError('Bound metadata class differs from schema/source: '+record['kind'])
    if bindings:return next(iter(bindings))
    raise ValueError('Missing stored metadata class: '+record['kind'])


def file_identity(files,name):
    if isinstance(files,ExportFiles):return files.identity(name)
    raw=files.get(name)
    return None if raw is None else (len(raw),hashlib.sha256(raw).hexdigest())


def fingerprint(files):
    result=hashlib.sha256(b'[')
    for index,name in enumerate(sorted(files)):
        if index:result.update(b',')
        digest=file_identity(files,name)[1]
        result.update(json.dumps((name,digest),separators=(',',':'),ensure_ascii=False).encode('utf-8'))
    result.update(b']')
    return result.hexdigest()


def file_equal(name, before, after, *, before_name=None, **options):
    old=name if before_name is None else before_name
    if isinstance(before,ChainMap):before=next((files for files in before.maps if old in files),{})
    if isinstance(after,ChainMap):after=next((files for files in after.maps if name in files),{})
    if isinstance(before,ExportFiles) and isinstance(after,ExportFiles) and before.identity(old)==after.identity(name):
        return True
    return xml_compare.file_equal(name,before.get(old),after.get(name),**options)


def object_xml(record):
    if '_xml_files' in record:return record['_xml_files'][record['path']].decode('utf-8-sig')
    if 'xml' in record:return record['xml']
    return E.tostring(record['node'],encoding='unicode')


def form_xml(record, files):
    name=record['path'][:-4]+'/Ext/Form.xml'
    if name not in files:raise ValueError('Missing form export file: '+name)
    return files[name].decode('utf-8-sig')


def complete_inputs(request):
    return tuple(inventory(request[name],file_backed=True) for name in ('baseline_directory','directory'))


def without_obsolete_files(files,records,obsolete):
    if not obsolete:return files,records
    kept=files.keys()-obsolete.keys()
    files=files.select(kept) if isinstance(files,ExportFiles) else {name:files[name] for name in kept}
    return files,{oid:(row if obsolete.keys().isdisjoint(row['files']) else
                        dict(row,files=[name for name in row['files'] if name in kept]))
                  for oid,row in records.items()}


def confirmed_search_aliases(old_files,new_files,old,new,objects,source,platform,root_id):
    """Keep the original spelling of a verified calculation-register default."""
    if source is None or not Path(source).is_file():return set()
    import calculation_register_search
    import cf_records
    import repository_cache

    candidates={}
    for oid in old.keys()&new.keys():
        prior=old[oid];target=new[oid]
        path=prior['path']
        if (prior['kind']!='CalculationRegister' or target['kind']!=prior['kind']
                or path!=target['path'] or prior['name']!=target['name']
                or file_equal(path,old_files,new_files)):
            continue
        if calculation_register_search.equivalent_default(path,old_files[path],new_files[path],oid,prior['name']):
            candidates[oid]=path,prior['name']
    if not candidates:return set()
    records=cf_records.read_records(source,{'root','versions'}|candidates.keys())
    if cf_records.root_identity(records['root'])!=uuid.UUID(root_id):return set()
    versions=repository_cache.versions(records['versions'])
    return {path for oid,(path,name) in candidates.items() if versions.get(oid)==s.val(objects[oid][0][8])
            and calculation_register_search.from_native(records[oid],platform,oid,name)==calculation_register_search.DEFAULT}


def relocated_files(prior,record):
    """Match a definition and its companions across owner/name path changes."""
    if prior is None:return {}
    old_prefix=prior['path'][:-4]+'/'
    new_prefix=record['path'][:-4]+'/'
    def target_path(name):
        if name==prior['path']:return record['path']
        if name.startswith(old_prefix):return new_prefix+name[len(old_prefix):]
        return name
    return {target_path(name):name for name in prior['files']}


@dataclass
class CommandModulePaths:
    """Track moves by key and path reuse by slot, both in source-to-target order."""
    moves: dict = field(default_factory=dict)
    reused: dict = field(default_factory=dict)

    def bindings(self,*,target):
        side=1 if target else 0
        by_key={key:paths[side] for key,paths in self.moves.items()}
        by_key.update((keys[side],path) for path,keys in self.reused.items())
        return by_key

    def replacements(self):
        return sorted(path for path,(old,new) in self.reused.items()
                      if old not in self.moves and new not in self.moves)


def replaced_object_paths(removed,created,before,after):
    """Intersect verified (owner, path) bindings only across retired and new identities."""
    if not removed or not created:return set()
    retired=set(removed);added=set(created)
    if not retired.isdisjoint(added):
        raise ValueError('A retained object cannot replace itself')
    paths={name for oid,name in before if oid in retired}
    return {name for oid,name in after if oid in added and name in paths}


def command_module_paths(before,after):
    """Pair BSL files by stream identity and detect a new occupant on either side."""
    import native_streams

    (suffix,route),=native_streams.routes('Command').items()
    def commands(records):
        owners=native_streams.asset_owners({oid:row for oid,row in records.items()
            if any(path.endswith('/Ext/CommandModule.bsl') and '/Commands/' in path for path in row['files'])})
        by_key,by_path={},{}
        for oid,row in owners.items():
            owner=row['object_id']
            if row['kind']!='Command' or owner not in before or owner not in after:continue
            path=native_streams.export_path(row,route)
            if path not in records[owner]['files']:continue
            if (owner,path) in by_path:
                raise ValueError('Competing command modules at the same path: '+path)
            by_key[owner,oid+suffix]=path
            by_path[owner,path]=oid+suffix
        return by_key,by_path

    source,previous=commands(before)
    target,current=commands(after)
    result=CommandModulePaths()
    for pair in source.keys() & target.keys():
        if source[pair]!=target[pair]:
            result.moves[pair[1]]=source[pair],target[pair]
    for slot in previous.keys() & current.keys():
        if previous[slot]!=current[slot]:
            result.reused[slot[1]]=previous[slot],current[slot]
    return result


def positions(objects):
    """Positions are per class within the owner's declared child collection."""
    lookup={(row['parent_id'],row['kind'],row['name']):oid for oid,row in objects.items()}
    result={}
    for parent,row in objects.items():
        children=row['node'].find(Q+'ChildObjects');counts={}
        for child in ([] if children is None else children):
            kind=child.tag.removeprefix(Q);oid=lookup.get((parent,kind,child.text))
            if oid is None:continue
            result[oid]=counts.get(kind,0);counts[kind]=result[oid]+1
    return result


def changed_child_memberships(source,target):
    """Find existing owners whose registered child UUIDs changed."""
    def memberships(records):
        groups={}
        for oid,row in records.items():
            parent=row.get('parent_id')
            if parent in records:groups.setdefault(parent,set()).add(oid)
        return groups

    before=memberships(source);after=memberships(target)
    return {oid for oid in (before.keys()|after.keys())&source.keys()&target.keys() if before.get(oid)!=after.get(oid)}


def collection_removal_projection(plan, source, target, source_files, target_files):
    """Find source registrations that can be removed before compiling other edits."""
    import xml_namespaces

    removed=set(plan['removed_ids'])
    if not removed or plan.get('vendor_support_delta'):
        return None
    owners={}
    old_files=set()
    for oid in removed:
        record=source[oid]
        old_files.update(record['files'])
        parent=record['parent_id']
        if parent in target:
            owners.setdefault(parent,set()).add((record['kind'],record['name']))
    changed={name for op in plan['operations'] for name in op.get('changed_files', ())}
    created_files={name for oid in plan['new_ids'] for name in target[oid]['files']}
    reused=old_files & target_files.keys()
    if not owners or reused-created_files or any(op.get('relocated') for op in plan['operations']):
        return None
    remaining=changed-(old_files-reused)
    for oid,members in owners.items():
        path=target[oid]['path']
        if source[oid]['path']!=path:
            return None
        text=source_files[path].decode('utf-8-sig')
        root,scopes=xml_namespaces.parse(text)
        children=root[0].find(Q+'ChildObjects')
        if children is None:
            return None
        omitted=[child for child in children if (child.tag.removeprefix(Q),child.text) in members]
        if len(omitted)!=len(members):
            return None
        for child in omitted:
            children.remove(child)
        projected=xml_namespaces.render(root,text,scopes).encode('utf-8')
        if xml_compare.file_equal(path,projected,target_files[path]):
            remaining.discard(path)
    return owners, remaining


def plan(request, *, objects=None, inputs=None):
    (source,old_files,old,old_root),(target,new_files,new,new_root)=complete_inputs(request) if inputs is None else inputs
    import complete_resource_removals
    from object_resources import complete_obsolete_template_files
    baseline_fingerprint=fingerprint(old_files)
    target_fingerprint=fingerprint(new_files)
    if objects is None:objects=metadata_context.context_objects(request['context'])
    explicit_removals,resource_control=complete_resource_removals.plan(old_files,new_files,old,new,objects)
    new_files,new=without_obsolete_files(new_files,new,resource_control)
    obsolete=complete_obsolete_template_files(old_files,old,new_files,new)
    new_files,new=without_obsolete_files(new_files,new,obsolete)
    from partial_vendor_support import LIST_PATH,embedded_bindings,native_delta
    source_support=embedded_bindings(old_files,old)
    if source_support:
        oid=old_root['id']
        for key in source_support.values():
            owners=[owner for owner,docs in objects.items() for item in docs[0][11][1::2] if s.val(item)==key]
            if owners!=[oid]:raise ValueError('Invalid vendor support ownership or version: '+key)
    target_support=embedded_bindings(new_files,new)
    if target_support and not source_support and LIST_PATH in old_files:
        raise ValueError('Cannot establish source vendor support list: '+LIST_PATH)
    support_delta=native_delta(source_support,target_support,lambda old,new:old_files[old]==new_files[new])
    if support_delta['added']:
        existing={s.val(item) for docs in objects.values() for item in docs[0][11][1::2]}
        collision=support_delta['added'].keys() & existing
        if collision:raise ValueError('New vendor support record already exists: '+min(collision))
    support_paths={name for operation in ('added','changed','removed') for name in support_delta[operation].values()}
    for rename in support_delta.get('renamed',{}).values():
        support_paths.update(rename.values())
    source_cf=request.get('compiler',{}).get('base_cf')
    if 'ConfigDumpInfo.xml' in old_files:
        baseline_versions(old_files['ConfigDumpInfo.xml'],objects,source_support)
    else:
        from repository_baseline import verify_frozen_versions
        source_cf=verify_frozen_versions(request,source,baseline_fingerprint,old_root['id'],objects)
    if set(old)!=set(objects):raise ValueError('Source export must contain every stored repository object')
    for oid,record in old.items():
        m=objects[oid][0];kind=runtime_kind(record,old)
        cls=class_id(record,old,s.val(m[2]))
        if cls!=s.val(m[2]) or record['parent_id']!=s.val(m[3]) or record['name']!=s.val(m[9]):raise ValueError('Source export identity differs from repository')
        prefix=str(Path(record['path']).with_suffix('')).replace('\\','/')+'/'
        companions={name[len(prefix):] if name.startswith(prefix) else name for name in record['files'] if name!=record['path']}
        if record['kind'] in ('Form','CommonForm') and 'Ext/Form.xml' not in companions:raise ValueError('Source export is missing Form.xml')
        if kind=='CommonModule' and s.val(m[11][0])!='0' and 'Ext/Module.bsl' not in companions:raise ValueError('Source export is missing Module.bsl')
        if {'Ext/'+rule['file'] for rule in profiles.content_files(kind).values() if rule.get('required')}-companions:raise ValueError('Source export is missing required companion files')
        if record['kind'] in ('Template','CommonTemplate') and s.val(m[11][0])!='0' and not companions.intersection(('Ext/Template.xml','Ext/Template.bin','Ext/Template.txt')):
            raise ValueError('Source export is missing template contents')
    if old_root['id']!=new_root['id']:raise ValueError('Target export belongs to another configuration')
    search_aliases=confirmed_search_aliases(old_files,new_files,old,new,objects,source_cf,
        request.get('platform'),old_root['id'])
    operations=[];renamed_paths={};ordinals=positions(new);prior_ordinals=positions(old);changed_parents=changed_child_memberships(old,new)
    order_changes={oid for oid in prior_ordinals.keys()&ordinals.keys() if prior_ordinals[oid]!=ordinals[oid]}
    reordered_parents={new[oid]['parent_id'] for oid in order_changes}
    collection_changes=changed_parents|reordered_parents
    def position_groups(records,ordered):
        groups={}
        for member in ordered:
            record=records[member]
            groups.setdefault((record['parent_id'],record['kind']),[]).append(member)
        return groups
    original_groups=position_groups(old,prior_ordinals)
    target_groups=position_groups(new,ordinals)
    changed_groups={group for group in original_groups.keys()|target_groups.keys()
                    if original_groups.get(group,[])!=target_groups.get(group,[])}
    source_groups={}
    for group in changed_groups & original_groups.keys():
        members=original_groups[group]
        parent=group[0]
        if parent not in source_groups:source_groups[parent]=metadata_context.child_groups(objects[parent][0])
        descriptor=source_groups[parent].get(s.val(objects[members[0]][0][2]))
        metadata_context.verify_collection_positions(members,target_groups.get(group,()),objects,
            descriptor=descriptor,root=old_root['id'])
    explicit_owners={row['owner_id'] for row in explicit_removals.values()}
    for oid,record in new.items():
        prior=old.get(oid);changed=[]
        if prior and (prior['kind']!=record['kind'] or prior['parent_id']!=record['parent_id']):raise ValueError('Export class or owner cannot change for an existing UUID')
        previous=relocated_files(prior,record)
        current=set(record['files'])
        for name in sorted(current|previous.keys()):
            # A different UUID may occupy the same path on either side.
            if name not in previous or name not in current or (
                    name not in search_aliases and not file_equal(name,old_files,new_files,before_name=previous[name])):
                changed.append(name)
        if record is new_root:
            changed=sorted(set(changed)|support_paths)
        position=ordinals.get(oid)
        position_changed=False
        if prior is not None and position is not None:
            header=objects[oid][0]
            source_position=int(s.val(header[10]))
            group=(prior['parent_id'],prior['kind'])
            bound=s.val(header[4])==old_root['id']
            if prior_ordinals.get(oid)==position and (bound or group in changed_groups):
                position=source_position
            position_changed=source_position!=position
        relocated=prior is not None and prior['path']!=record['path']
        if prior and not changed and not position_changed and not relocated and oid not in collection_changes|explicit_owners:continue
        operation=dict(operation='Изменение' if prior else 'Создание',object_id=oid,kind=runtime_kind(record,new),
                       xml_path=str(target/record['path']),changed_files=changed,position=position,position_changed=position_changed)
        if relocated:
            operation['relocated']=True
            renamed_paths.update((old_path,path) for path,old_path in previous.items() if old_path!=path)
        if oid in changed_parents:operation['child_membership_changed']=True
        operations.append(operation)
    removed=[oid for oid in old if oid not in new]
    for oid in removed:
        record=old[oid]
        operations.append(dict(operation='Удаление',object_id=oid,kind=runtime_kind(record,old),parent_id=record['parent_id']))
    operation_ids={op['object_id'] for op in operations}
    result=dict(operations=operations,removed_ids=removed,new_ids=[oid for oid in new if oid not in old],
                capture_ids=sorted(op['object_id'] for op in operations if op['operation']!='Создание'),
                xml_paths=[op['xml_path'] for op in operations if op['operation']=='Изменение'],target_fingerprint=target_fingerprint,
                baseline_fingerprint=baseline_fingerprint,object_count=len(new),unchanged_count=sum(oid in old and oid not in operation_ids for oid in new))
    if order_changes:result['collection_position_ids']=sorted(order_changes)
    existing=operation_ids & old.keys() & new.keys()
    modules=command_module_paths({oid:old[oid] for oid in existing},{oid:new[oid] for oid in existing})
    renamed_paths.update(modules.moves.values())
    created=result['new_ids']
    replacements=replaced_object_paths(removed,created,
        ((oid,name) for oid in removed for name in old[oid]['files']),
        ((oid,name) for oid in created for name in new[oid]['files']))
    replacements.update(modules.replacements())
    if replacements:result['replaced_paths']=sorted(replacements)
    if renamed_paths:result['renamed_paths']=renamed_paths
    if support_paths:result['vendor_support_delta']=support_delta
    if obsolete:result['obsolete_template_files']=obsolete
    if resource_control:result['obsolete_resource_files']=resource_control
    if explicit_removals:
        result['explicit_resource_removals']=explicit_removals
        for field, root_only in (('root_resource_removals',True),('module_removals',False)):
            paths={row['path']:row['version'] for row in explicit_removals.values()
                   if (row['owner_id']==old_root['id'])==root_only}
            if paths:result[field]=paths
    if search_aliases:result['equivalent_calculation_search']=sorted(search_aliases)
    return result


if __name__=='__main__':
    from serializer_cli import run
    run(plan)
