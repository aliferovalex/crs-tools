"""Optional managed-form BSL files belong to an existing native body record.

No application bytes are written here. A missing exported Module.bsl can be
represented as an explicit empty source file only after reading the actual
compiled native module slot and comparing its complete text.
"""
import copy
from pathlib import PurePosixPath

import export_coverage
import ibcmd_backend
import native_streams
import partial_baseline as partial
import repository_cache
import xml_compare


def modules(data):
    definitions={oid:row['definition'] for oid,row in data['objects'].items()
        if row.get('definition') and row['definition']['kind'].endswith('Form')}
    by_owner={oid:[] for oid in definitions}
    for name,entry in data['entries'].items():
        if entry['owner_id'] in by_owner:by_owner[entry['owner_id']].append((name,entry))
    result={}
    for oid,definition in definitions.items():
        directory=PurePosixPath(definition['path']).with_suffix('')/'Ext'
        layout=str(directory/'Form.xml');module=str(directory/'Form/Module.bsl')
        keys=[name for name,entry in by_owner[oid] if layout in entry['outputs']
              and native_streams.roles(definition['kind'],oid,[name])[name]=='managed-form']
        if len(keys)>1:raise ValueError('Ambiguous partial form body record')
        if keys:result[module]=(oid,keys[0])
    return result


def file_rows(data,paths):
    """Extend ownership only for BSL inside an already represented form."""
    rows=dict(data['files']);added=set(paths)-rows.keys()
    if added:
        allowed=modules(data)
        for name in added:
            partial.relative(name)
            if name not in allowed:raise ValueError('New partial files require explicit creation support: '+name)
            rows[name]=dict(owner_ids=[allowed[name][0]])
    return rows


def unmaterialized_modules(data,paths,*,excluded=()):
    """A visible form with an absent known BSL is incomplete, not a deletion."""
    result=[];excluded=set(excluded)
    for name,(oid,_) in modules(data).items():
        if oid in excluded:continue
        definition=data['objects'][oid]['definition']['path']
        layout=str(PurePosixPath(name).parents[1]/'Form.xml')
        if name in data['files'] and name not in paths and definition in paths and layout in paths:result.append(name)
    return sorted(result)


def apply_submission(data,submitted):
    """Extend the frozen file map; native object/stream inventories stay fixed."""
    rows=file_rows(data,submitted);allowed=None
    for name,row in submitted.items():
        if row['owner_ids']!=rows[name]['owner_ids']:raise ValueError('Submitted partial file ownership changed: '+name)
        if name not in data['files']:
            if allowed is None:allowed=modules(data)
            _,key=allowed[name]
            data['files'][name]=copy.deepcopy(row)
            data['entries'][key]['outputs'].append(name)


def omitted_modules(cf,data,expected,found):
    """Prove absent module files against stock-compiled form bodies."""
    missing=set(expected)-set(found)
    if not missing:return set()
    allowed=modules(data);candidates=missing & allowed.keys()
    if candidates:
        image=ibcmd_backend.read_records(cf,{allowed[name][1] for name in candidates})
        for name in candidates:
            module=export_coverage._form_module(image[allowed[name][1]]).encode('utf-8')
            if not xml_compare.file_equal(name,expected[name],module):
                raise ValueError('Compiled partial owner differs from whole target file: '+name)
    return candidates


def restore_empty_files(cf,current,reference,received,submitted,pending,source):
    """Keep explicit empty files across an exporter that omits empty modules."""
    allowed=modules(current);previous=modules(reference);expected={};rows={}
    destinations={value:name for name,value in allowed.items()}
    for old,owner in previous.items():
        name=destinations.get(owner)
        if name is None or name in current['files'] or old not in reference['files']:continue
        root=pending/'submitted' if old in submitted else source/'xml'
        row=submitted.get(old,reference['files'][old]);path=root/old
        if (not path.is_file() or path.is_symlink() or path.stat().st_size!=row['bytes']
                or repository_cache.digest(path.read_bytes())!=row['sha256']):
            raise ValueError('Missing or changed empty module representation: '+name)
        raw=path.read_bytes()
        if old not in submitted and not xml_compare.file_equal(name,raw,b''):
            # An unselected server change may clear a previously nonempty
            # module. Prove the omission against its native slot; do not
            # resurrect the old source text in the new baseline.
            omitted_modules(cf,current,{name:b''},set())
            continue
        expected[name]=raw;rows[name]=row
    verified=omitted_modules(cf,current,expected,set())
    for name in verified:
        oid,key=allowed[name]
        entry=current['entries'][key]
        if entry['status']!='supported' or entry['owner_id']!=oid:
            raise ValueError('Compiler failed to represent form body for omitted module')
        path=received/name
        if path.exists():raise ValueError('Unreported compiler module file: '+name)
        path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(expected[name])
        row=rows[name]
        current['files'][name]=copy.deepcopy(row);entry['outputs'].append(name)
