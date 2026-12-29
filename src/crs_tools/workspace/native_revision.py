"""Version-bound native deltas. A CF view never publishes a cache generation."""
from dataclasses import dataclass
from hashlib import sha1, sha256

from crs_tools.cache import repository_cache
from crs_tools.workspace import native_checkpoint
from crs_tools.changes import native_owner_paths, partial_delta_inventory as inventory
from crs_tools.changes.native_history import version_identities
from crs_tools.formats import cf_records, native_metadata as native
from crs_tools.repository import cf_versions, metadata_context, repository_metadata


def changes(history, first, last, *, initial=None):
    """Last description per touched owner, retaining first touch for reverse replay."""
    rows = {}
    for number in range(first, last + 1):
        seen = set()
        for item in history.objects(number):
            oid = item['id']
            if item['version'] != number or oid in seen:
                raise ValueError('Ambiguous historical object version: ' + oid)
            seen.add(oid)
            if initial is not None:
                initial.setdefault(oid, item)
            rows[oid] = item
    return rows


def between(history, start, end, *, known=(), component, tip=None):
    """Resolve the selected boundary, including objects added and then edited later."""
    if start < end:
        rows = changes(history, start + 1, end)
        return {k:v for k,v in rows.items() if not v['deleted']}, {k for k,v in rows.items() if v['deleted']}
    first = {}
    later = changes(history, end + 1, start, initial=first)
    if tip is not None:
        for oid, item in later.items():
            ref = tip.get(oid)
            if item['deleted'] != (ref is None) or ref and (
                    any(ref[k] != item[k] for k in ('class_id','parent_id'))
                    or repository_metadata.cached_version(item['local'],
                        packed=bool(repository_metadata.PACKED_VERSION.fullmatch(ref['local']))) != ref['local']):
                raise ValueError('History does not reach the pinned head: '+oid)
    existing = {k for k,v in first.items() if v['deleted'] or v['own_version'] != 1}
    existing.difference_update(known)
    rows = history.descriptions_at(existing, end, range(end, 0, -1), include_deleted=True) if existing else {}
    if (rows.keys() != existing or any(r['id'] != k or r['version'] > end for k,r in rows.items())):
        raise ValueError('Missing prior '+component+' descriptors')
    live = {k:v for k,v in rows.items() if not v['deleted']}
    removed = {k for k,v in later.items() if not v['deleted'] and k not in known and k not in live}
    return live, removed


@dataclass
class Delta:
    objects: dict
    packed: dict
    children: dict


def _receipt_descriptor(docs, selected):
    """The third revision-5 document can list the streams returned by this read."""
    if len(docs) != 3 or not isinstance(docs[2],list) or not docs[2]:
        return None
    if repository_metadata.revision(docs[0]) != '5':
        return None
    refs = dict(repository_metadata.stream_values(docs[0][11]))
    cache = docs[2]
    if len(cache) != len(selected)+1 or native.render(cache[0]) != str(len(selected)):
        return None
    seen = set()
    for entry in cache[1:]:
        if not isinstance(entry,list) or len(entry)!=3 or native.render(entry[2])!='1':
            return None
        if not isinstance(entry[0],native.Atom) or not isinstance(entry[1],native.Atom):
            return None
        name = native.val(entry[0])
        if (not entry[0].quoted or name in seen or name not in selected or name not in refs
                or native.render(entry[1]) != native.render(refs[name])
                or repository_metadata.version_token('5',entry[1]).hex() != selected[name]):
            return None
        seen.add(name)
    return sha256(native.text_bytes([*docs[:2],[native.atom(0)]])).digest()


def read(repository, row, folder, records, state, rows, *, stable=True):
    """Compare addressed CF records with the end generation. Never infer a stream from its path."""
    selected, objects, values, children, descriptors = {}, {}, {}, {}, {}
    for oid, docs, body, external in records(repository, rows, row['head_version'], folder):
        ref = state['objects'].get(oid)
        meta = docs[0]
        if (oid in objects or oid not in rows or external or native.val(meta[1]) != oid
                or rows[oid]['id'] != oid or rows[oid]['deleted'] or rows[oid]['version'] > row['number']):
            raise ValueError('Invalid historical descriptor: '+oid)
        obj = repository_cache.record_descriptor(meta)
        streams = obj['externals']
        if (any(obj[k] != rows[oid][k] or ref and ref[k] != obj[k] for k in ('class_id','parent_id'))
                or stable and (not ref or streams.keys() != ref['externals'].keys())):
            raise ValueError('Historical registration differs from the verified CF')
        children[oid] = metadata_context.children(meta)
        objects[oid] = obj
        if native.inflated_fingerprint(body)[1] != state['entries'].get(oid):
            if ref and ref.get('local') == obj['local']:
                raise ValueError('Changed historical CF body under the same version: '+oid)
            values[oid] = body
        for key, token in streams.items():
            if not ref or token != ref['externals'].get(key):
                selected.setdefault(oid,{})[key] = repository_metadata.wire_version(token)
        if oid in selected:
            descriptors[oid] = (sha256(native.text_bytes(docs)).digest(), sha256(body).digest())
    pending = set(selected)
    for oid, docs, body, streams in records(repository, {k:rows[k] for k in selected},
                                           row['head_version'], folder, selected):
        if (oid not in pending or streams.keys() != selected[oid].keys()
                or descriptors[oid][1] != sha256(body).digest()
                or (descriptors[oid][0] != sha256(native.text_bytes(docs)).digest()
                    and descriptors[oid][0] != _receipt_descriptor(docs, selected[oid]))):
            raise ValueError('Inconsistent historical CF snapshot: '+oid)
        pending.remove(oid)
        for key, raw in streams.items():
            token = objects[oid]['externals'][key]
            if repository_metadata.PACKED_VERSION.fullmatch(token):
                repository_cache.check_packed_stream(key, token, sha1(raw).hexdigest())
            if key in values or key in objects:
                raise ValueError('Ambiguous historical stream: '+key)
            native.inflated_fingerprint(raw)
            values[key] = raw
    if pending or objects.keys() != rows.keys():
        raise ValueError('Incomplete selected historical owners')
    return Delta(objects, values, children)


def _confirm_children(oid, actual, objects, base, reader, values):
    """A short receipt is evidence only for the edges it actually contains."""
    root = base['root_id']
    kind = 'Configuration'
    if oid != root:
        chain = native_owner_paths.owner_chain(dict(objects=objects, root_id=root), oid)
        if not chain:
            raise ValueError('Unknown historical registration owner: '+oid)
        kind = chain[-1][1]
    routes = native_owner_paths.stored_kinds()
    if any((kind, cls) not in routes for _, cls in actual):
        raise ValueError('Unknown historical child class: '+oid)
    if oid in values:
        raw = native.inflate(values[oid])
    else:
        if reader is None or oid not in base['entries']:
            raise ValueError('Missing historical registration body: '+oid)
        _, raw = reader(oid)
        if sha256(raw).hexdigest() != base['entries'][oid]:
            raise ValueError('Changed historical registration body: '+oid)
    inventory.verify_registered(oid, kind, raw, dict(actual), base['platform'])


def _validate(objects, children, root, *, base=None, reader=None, values=None):
    registered = {}
    names = set(objects)
    if root not in objects or objects[root]['parent_id'] != native.ZERO:
        raise ValueError('Missing historical root')
    for oid, obj in objects.items():
        parent = obj['parent_id']
        if oid != root and parent not in objects:
            raise ValueError('Missing historical parent: '+oid)
        if parent in children:
            registered.setdefault(parent,set()).add((oid,obj['class_id']))
        if not names.isdisjoint(obj['externals']):
            raise ValueError('Ambiguous historical record ownership: '+oid)
        names.update(obj['externals'])
    for oid, expected in children.items():
        reported, actual = set(expected), registered.get(oid,set())
        if oid not in objects or len(reported) != len(expected) or not reported <= actual:
            raise ValueError('Historical child registrations differ: '+oid)
        if reported != actual:
            if base is None or values is None:
                raise ValueError('Historical child registrations differ: '+oid)
            try:
                _confirm_children(oid, actual, objects, base, reader, values)
            except ValueError as exc:
                raise ValueError('Unverified historical child registrations: '+oid+' ('+str(exc)+')') from exc
        seen = set()
        while oid != root:
            if oid in seen:
                raise ValueError('Cyclic historical parent')
            seen.add(oid)
            oid = objects[oid]['parent_id']
    if names & cf_versions.SERVICE:
        raise ValueError('Historical stream overlaps service data')
    return names


class View:
    """A private overlay of differences from an immutable, verified head."""
    def __init__(self, base, reader, objects, values, names, number, version):
        self.reader = reader
        self.source_generation = reader.source_generation if isinstance(reader, View) else base.get('generation')
        self.header = (reader.header if isinstance(reader, View) else
                       {k:base['entries'].get(k) for k in ('root','version')})
        self.packed = values
        self.private = frozenset(values)
        self.number, self.version = number, version
        entries = {k:base['entries'][k] for k in names - values.keys()}
        packed = {k:base['packed_entries'][k] for k in entries}
        for key, raw in values.items():
            entries[key] = native.inflated_fingerprint(raw)[1]
            packed[key] = dict(bytes=len(raw),sha256=sha256(raw).hexdigest())
        self.state = dict(objects=objects, entries=entries, packed_entries=packed,
                          repository_version=version, repository_number=number,
                          **{k:base[k] for k in ('platform','repository_id','root_id')})

    def fragment_record(self, key):
        """Only the fixed CF header comes from the head. Fragments rebuild versions locally."""
        if key not in self.header:
            return self(key)
        if not self.header[key] or self.reader is None:
            raise ValueError('Missing historical CF header: '+key)
        if isinstance(self.reader, View):
            return self.reader.fragment_record(key)
        packed, raw = self.reader(key)
        if sha256(raw).hexdigest() != self.header[key]:
            raise ValueError('Foreign historical CF header: '+key)
        if key == 'root':
            cf_records.require_root(raw, self.state['root_id'])
        return packed, raw

    def __call__(self, key):
        if key not in self.state['entries']:
            raise ValueError('Record absent from historical version: '+key)
        if key not in self.private:
            return self.reader(key)
        if key not in self.packed:
            raise ValueError('Missing private historical record: '+key)
        raw = self.packed[key]
        if sha256(raw).hexdigest() != self.state['packed_entries'][key]['sha256']:
            raise ValueError('Damaged private historical record: '+key)
        return raw, native.inflate(raw)


def adjacent(repository, history, row, folder, records, selected, cached):
    previous = row['preceding']
    if cached and cached.number == previous['number'] and cached.version == previous['repository_version']:
        return cached
    return predecessor(repository, history, row, folder, records, selected)


def predecessor(repository, history, row, folder, records, selected):
    """Reverse only the selected receipt when the prior native view was not retained."""
    previous = row['preceding']
    number, version = previous['number'], previous['repository_version']
    if selected.number != number+1 or selected.version != row['repository_version']:
        raise ValueError('Non-adjacent historical predecessor')
    history.check_version_identities({number:version}, first=number, last=number)
    state = selected.state
    base = state['objects']
    rows, absent = between(history, selected.number, number, tip=base, component='configuration')
    step = read(repository, dict(row,number=number), folder, records, state, rows, stable=False)
    objects = {oid:obj for oid,obj in base.items() if oid not in absent}
    objects.update(step.objects)
    names = _validate(objects, step.children, state['root_id'], base=state, reader=selected, values=step.packed)
    return View(state,selected,objects,step.packed,names,number,version)


def resume(row, state, reader):
    """Materialize an overlay only for a native consumer, never during Git verification."""
    result = native_checkpoint.load(row, state, reader)
    if not result:
        return {}
    overlay, values, bodies = result
    if overlay:
        prior = row['preceding']
        try:
            objects = dict(state['objects'])
            for oid in overlay['removed']:
                del objects[oid]
            objects.update(overlay['objects'])
            names = _validate(objects, {}, state['root_id'])
            private = {k:values[k] for k in overlay['private']}
            if not private.keys() <= names:
                return {}
            row['series']['native_view'] = View(state, reader, objects, private, names,
                                                prior['number'], prior['repository_version'])
        except (KeyError, TypeError, ValueError):
            return {}
    return bodies


def context(repository, history, row, folder, records, state, reader, step, *, removed=(), verify=None):
    """Build on demand, never for a self-contained module. Resume from head on a gap."""
    number, version = row['number'], row['repository_version']
    previous, series = row['preceding'], row['series']
    if (number != previous['number']+1 or number >= row['head_number']
            or state['repository_version'] != row['head_version']
            or state.get('repository_number', row['head_number']) != row['head_number']
            or any(state[k] != row['prior'][k] for k in ('repository_id','platform','root_id'))):
        raise ValueError('Historical context differs from pinned CF')
    binding = (state['generation'],state['repository_id'],state['root_id'],state['platform'],
               row['head_number'], row['head_version'], row['prior']['endpoint'],
               row['prior']['profile'], row['prior']['path'])
    if series.setdefault('native_binding', binding) != binding:
        raise ValueError('Historical context changed generation or environment')
    resume(row, state, reader)
    prior = series.get('native_view')
    erased = set(removed)
    if prior and prior.number == previous['number'] and prior.version == previous['repository_version']:
        if prior.packed.keys() != prior.private:
            raise ValueError('Incomplete private historical records')
        base = prior.state['objects']
        objects = base.copy()
        values = prior.packed.copy()
        for key in values:
            if sha256(values[key]).hexdigest() != prior.state['packed_entries'][key]['sha256']:
                raise ValueError('Damaged private historical record: '+key)
        children = {}
    else:
        if 'identities' in series:
            end = row['head_number']
            ids = version_identities(history.versions(include_file=False,since=number), first=number,last=end)
            if (len(ids) != end-number+1 or len(set(ids.values())) != len(ids)
                    or any(series['identities'].get(k) != v for k,v in ids.items())):
                raise ValueError('Historical context version sequence changed')
        else:
            history.check_version_identities({row['head_number']:row['head_version']},
                                             first=row['head_number'], last=row['head_number'])
        base = state['objects']
        rows, absent = between(history, row['head_number'], number, tip=base,
                               known=step.objects.keys() | erased, component='configuration')
        diff = read(repository, row, folder, records, state, rows, stable=False)
        objects = {**state['objects'], **diff.objects}
        values, children = diff.packed.copy(), diff.children.copy()
        erased.update(absent)
    if erased & step.objects.keys():
        raise ValueError('Conflicting historical removal')
    for oid in erased | step.objects.keys():
        old = objects.pop(oid, None)
        if old:
            for name in (oid,*old['externals']):
                values.pop(name,None)
    objects.update(step.objects)
    values.update(step.packed)
    children.update(step.children)
    # A changed membership must have a matching parent receipt, including reverse replay.
    for oid in base.keys() ^ objects.keys():
        parent = (base.get(oid) or objects[oid])['parent_id']
        if parent in objects and parent not in children:
            raise ValueError('Missing historical parent registration: '+oid)
    names = _validate(objects, children, state['root_id'], base=state, reader=reader, values=values)
    if not values.keys() <= names:
        raise ValueError('Historical record outside selected version')
    view = View(state,reader,objects,values,names,number,version)
    if verify is not None:
        verify(view.state)
    series['native_view'] = view
    return view
