"""Replay complete CF receipts. Only the selected owners may contribute XML."""
from hashlib import sha256
import re
from xml.etree import ElementTree as ET

from crs_tools.exports import export_snapshot
from crs_tools.formats import cf_records, native_metadata as native
from crs_tools.formats.xml_qnames import DUMP_INFO
from crs_tools.metadata import native_asset_owners
from crs_tools.repository import cf_versions, repository_metadata
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.workspace import complete_delta as delta, environment_snapshot as snapshot
from crs_tools.workspace import git_baseline, historical_xml, partial_delta
from crs_tools.workspace.timing import stage as timed


def preflight(directory, prior, settings):
    from crs_tools.cache.baseline_state import header
    tree = git_baseline.Tree(git_baseline.Git(directory), prior['tree'])
    try:
        raw = tree.blob(delta.DUMP)
    except ValueError:
        return 'missing_historical_inventory'
    try:
        blocks(raw)
    except (ValueError, ET.ParseError):
        return 'unsupported_historical_inventory'
    try:
        pin = header(settings['cache_directory'])
        if (pin.get('kind') != 'complete' or 'git_xml' not in pin or pin.get('version_evidence')
                or any(pin[k] != prior[k] for k in ('platform','repository_id','root_id'))):
            return 'incompatible_historical_baseline'
    except (ValueError, OSError, KeyError):
        return 'incompatible_historical_baseline'
    try:
        delta.exporter(settings)
    except (ValueError, OSError):
        return 'missing_historical_exporter'
    return None


def blocks(raw):
    """Keep Designer's exact encoding, whitespace, nested fields and sort order."""
    fmt, names, versions = delta.designer_inventory(raw)
    root = ET.fromstring(raw)
    group = root.find(DUMP_INFO+'ConfigVersions')
    spans = list(re.finditer(rb'(?m)^([ \t]*)<Metadata\b[^>\r\n]*\bconfigVersion="([0-9a-fA-F]{40})"', raw))
    if (group is None or not fmt or not spans or len(spans) != len(group)
            or len(spans) != len(versions) or len(root) != 1):
        raise ValueError('Unsupported hierarchical version inventory')
    end = raw.rfind(b'</ConfigVersions>')
    end = raw.rfind(b'\n', 0, end) + 1
    sections = {}
    for i, (node, match) in enumerate(zip(group, spans)):
        key = node.get('id')
        if (key not in versions or node.tag != DUMP_INFO+'Metadata'
                or versions[key] != match[2].decode().lower()):
            raise ValueError('Ambiguous platform version block')
        stop = spans[i+1].start() if i+1 < len(spans) else end
        sections[key] = (raw[match.start():match.start(2)], raw[match.end(2):stop])
    return raw[:spans[0].start()], sections, raw[end:], names, versions


def merge_dump(previous, target, versions):
    start, old, end, names, prior = previous
    prefix, current, suffix, labels, _ = target
    if (start != prefix or end != suffix or any(labels.get(k) != name for k,name in names.items())
            or not versions.keys() <= current.keys()):
        raise ValueError('Historical metadata path or platform format changed')
    expected = {**prior, **versions}
    def block(k):
        left, right = current[k] if k in versions else old[k]
        return left + expected[k].encode() + right
    raw = start + b''.join(block(k) for k in current if k in expected) + end
    if export_snapshot.version_map({delta.DUMP:raw}) != expected:
        raise ValueError('Historical XML versions differ from selected records')
    return raw


def _read(repository, row, folder, records, state, rows):
    """Read only streams that are not proved by the pinned end generation."""
    selected, objects, values = {}, {}, {}
    for oid, docs, body, _ in records(repository, rows, row['head_version'], folder):
        ref = state['objects'].get(oid)
        meta = docs[0]
        streams = repository_metadata.cached_stream_versions(meta)
        if (not ref or any(ref[k] != rows[oid][k] for k in ('class_id','parent_id'))
                or streams.keys() != ref['externals'].keys()):
            raise ValueError('Historical registration differs from the verified CF')
        local = repository_metadata.cached_version(repository_metadata.version_bytes(meta,8).hex(),
                                                    packed=repository_metadata.revision(meta)=='6')
        objects[oid] = dict(ref, local=local, externals=streams)
        if native.inflated_fingerprint(body)[1] != state['entries'][oid]:
            values[oid] = body
        for key, token in streams.items():
            if token != ref['externals'][key]:
                selected.setdefault(oid,{})[key] = repository_metadata.wire_version(token)
    for oid, docs, body, streams in records(repository, {k:rows[k] for k in selected},
                                           row['head_version'], folder, selected):
        if (streams.keys() != selected[oid].keys()
                or repository_metadata.cached_stream_versions(docs[0]) != objects[oid]['externals']
                or native.inflated_fingerprint(body)[1] != (
                    native.inflated_fingerprint(values[oid])[1] if oid in values else state['entries'][oid])):
            raise ValueError('Inconsistent complete historical snapshot')
        values.update(streams)
    if objects.keys() != rows.keys():
        raise ValueError('Incomplete selected historical owners')
    return objects, values


def _previous_bodies(repository, history, row, folder, records, objects, values, previous, data):
    """Reuse the last verified body per owner. Bound recovery reads to two receipts."""
    prior = previous[4]
    needed = values.keys() & objects.keys() & prior.keys()
    saved = data.get('bodies', {})
    result = {k:saved[k][1] for k in needed if k in saved and saved[k][0]==prior[k]}
    missing = needed - result.keys()
    if not missing:
        return result
    boundary = row['preceding']['number']
    candidates = sorted({boundary, row['prior']['number']}, reverse=True)
    rows = history.descriptions_at(missing, boundary, candidates, include_deleted=True)
    # A missing descriptor is a reason to use the platform, not to scan all history.
    rows = {k:r for k,r in rows.items() if not r['deleted'] and r['local']==prior[k]}
    if not rows:
        return result
    for k, docs, body, _ in records(repository, rows, row['head_version'], folder):
        if (k not in rows or k in result or rows[k]['id']!=k or rows[k]['version'] not in candidates
                or any(rows[k][f]!=objects[k][f] for f in ('class_id','parent_id'))
                or repository_metadata.version_bytes(docs[0],8).hex()!=prior[k]):
            raise ValueError('Historical predecessor differs from pinned inventory')
        result[k] = body
    return result


def _direct(result, files, declarations, allowed, streams, state, cf, other, routes,
            previous, target, objects, before, bodies):
    retained = other.keys() & objects.keys()
    if retained - bodies.keys() or any(
            k not in routes or routes[k]['codec'] not in ('Module','ManagedForm')
            for k in other.keys()-retained):
        return None
    changes, decoded = delta.verified_outputs(result, files, declarations, allowed, streams, state, cf)
    for key, value in other.items():
        raw = native.inflate(value)
        if key in retained:
            record = declarations[key]
            path = record['path']
            original = frozen_bytes(before, path, files[path])
            old = native.inflate(bodies[key])
            try:
                changes[path] = historical_xml.declaration(old, raw, original, record)
            except (ValueError, ET.ParseError, IndexError, TypeError):
                return None
        else:
            route = routes[key]
            oid, path = route['owner_id'], route['path']
            if path not in changes:
                return None
            if route['codec']=='ManagedForm':
                try:
                    changes[path] = historical_xml.form(decoded[key], raw, changes[path])
                except (ValueError, ET.ParseError, IndexError, TypeError):
                    return None
            else:
                changes[path] = partial_delta.project_module(oid, objects[oid]['class_id'], key, path,
                                                             changes[path], decoded[key], raw)
                if not changes[path].decode('utf-8-sig'):
                    raise ValueError('Empty historical module requires platform verification')
    if retained:
        # The end generation may already have removed inline children.
        sections = dict(target[1])
        sections.update({k:previous[1][k] for k in retained})
        target = (target[0], sections, *target[2:])
    return changes, target


def _project(source, files, state, cf, previous, objects, values, config, folder, data,
             *, before=None, bodies=None):
    versions = cf_versions.expected_versions(dict(objects=objects))
    prior = previous[4]
    target = data['dump']
    names = target[3]
    owners = set(objects)
    added = owners - prior.keys()
    streams = {k for k in versions.keys() - owners if prior.get(k) != versions[k]}
    if any(k not in names and prior.get(k) != token for k, token in versions.items()):
        raise ValueError('Historical change outside the platform inventory')
    versions = {k:v for k,v in versions.items() if k in names}
    def read(name):
        return frozen_bytes(source, name, data['files'][name])
    paths = [delta.declaration(names[oid])[0] for oid in owners]
    result = {path: read(path) for path in paths}
    declarations, allowed = delta._declarations(result, files, names, owners, state, added)
    routes = native_asset_owners.routes(declarations)
    if not streams <= routes.keys():
        raise ValueError('Missing historical stream route')
    for key in streams:
        route = routes[key]
        prefix = route['path'].rsplit('/',1)[0]+'/'
        for name in data['files']:
            if name.startswith(prefix) and native_asset_owners.matches(route, name):
                result[name] = read(name)
    # The pinned tree is a source of individual verified records, never an intermediate tree.
    other = {k:v for k,v in values.items() if k in owners or k in streams}
    direct = _direct(result, files, declarations, allowed, streams, state, cf, other, routes,
                     previous, target, objects, before, bodies or {})
    if direct is not None:
        changes, target = direct
    else:
        # The platform needs a registration context. Only this receipt's records
        # and declarations are exported from it, even if later objects exist.
        context = dict(state, objects={**state['objects'], **objects}, entries=dict(state['entries']))
        context['entries'].update({k:native.inflated_fingerprint(v)[1] for k,v in values.items()})
        temp = folder/'context.cf'
        service = cf_records.read_records(cf, ('root','version'), expected_names=state['entries'])
        table = cf_versions.service_versions(service, context['objects'])
        with timed('history.context'):
            cf_records.replace_records(cf, temp, {'versions':table}, packed_updates=values,
                                       expected_source=state['packed_entries'], file_backed=True)
        proof = data['permitted']
        changes = delta.project(files, None, None, context, temp, config, proof,
                                selection=(owners, streams, added))
        target = blocks(changes.pop(delta.DUMP))
        if any(target[4].get(k) != v for k,v in versions.items()):
            raise ValueError('Platform changed historical version identities')
    changes[delta.DUMP] = merge_dump(previous, target, versions)
    return changes


def project(repository, history, row, config, folder, args, records, source, data, state, cf):
    previous = row['preceding']
    before = git_baseline.Tree(source.git, previous['tree'])
    if 'dump' not in data:
        raw = frozen_bytes(source, delta.DUMP, data['files'][delta.DUMP])
        data['permitted'] = delta.permitted_gaps(source, data['files'], data['pin'])[0]
        delta._inventory(raw, state, data['permitted'])
        data['dump'] = blocks(raw)
    if data.get('tree') != before.tree:
        data['bodies'] = {}
        files = before.inventory()
        if len(files) != previous['files'] or snapshot.index_hash(files) != previous['index_sha256']:
            raise ValueError('Historical CF inventory differs from Git')
        data['previous'] = files
    files = data['previous']
    prior = blocks(frozen_bytes(before, delta.DUMP, files[delta.DUMP]))
    rows = {}
    for item in history.objects(row['number']):
        oid = item['id']
        if (item['version'] != row['number'] or item['deleted'] or oid in rows
                or (item['own_version']==1) != (oid not in prior[4])):
            raise ValueError('Unsupported historical membership change')
        rows[oid] = item
    objects, values = _read(repository, row, folder, records, state, rows)
    bodies = _previous_bodies(repository, history, row, folder, records, objects, values, prior, data)
    changes = _project(source, files, state, cf, prior, objects, values, config, folder, data,
                       before=before, bodies=bodies)
    updates = {p:raw for p,raw in changes.items() if files.get(p,{}).get('sha256') != sha256(raw).hexdigest()}
    tree = source.git.tree(updates, base=before.tree) if updates else before.tree
    files.update({p:dict(bytes=len(b),sha256=sha256(b).hexdigest()) for p,b in updates.items()})
    saved = data.setdefault('bodies', {})
    versions = cf_versions.expected_versions(dict(objects=objects))
    for k in objects:
        if k in values:
            saved[k] = versions[k], values[k]
        else:
            saved.pop(k, None)
    data['tree'] = tree
    return git_baseline.component(**args, binding=dict(previous, repository_version=row['repository_version']),
                                  directory=git_baseline.Tree(source.git, tree), files=dict(files), coverage='complete'), {}
