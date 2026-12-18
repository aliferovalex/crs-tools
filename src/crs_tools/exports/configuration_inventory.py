"""Read the same verified file inventory for complete CF and CFE exports."""
from collections import ChainMap
from collections.abc import MutableMapping
import hashlib
from itertools import chain
import json
from pathlib import Path
from xml.etree import ElementTree as E

from crs_tools.changes import xml_compare
from crs_tools.compiler import export_xml as preparation
from crs_tools.exports.export_files import export_paths
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import metadata_structure as structure
from crs_tools.runtime import resource_limits as limits
from crs_tools.repository.cf_versions import digest as content_digest


Q = preparation.Q
ROOT_RESOURCE_PLAN = 'Configuration.Resources.json'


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
        if len(raw)>limits.get('export_file_bytes'):raise ValueError('Oversized export replacement: '+name)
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
    per_file=limits.get('export_file_bytes')
    total_budget=limits.get('export_total_bytes',file_backed=file_backed)
    count_budget=limits.get('export_files',file_backed=file_backed)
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
            path=prefix+structure.folder(tag)+'/'+name+'.xml';child=by_path.get(path)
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


def runtime_kind(record,objects):
    if record['kind']=='Form':return structure.profile(objects[record['parent_id']]['kind'])['runtime_name']+'Form'
    return structure.profile(record['kind'])['runtime_name']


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


def projection_proofs(files):
    return {name:dict(bytes=len(raw),sha256=content_digest(raw)) for name,raw in sorted(files.items())}
