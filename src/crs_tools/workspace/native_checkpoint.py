"""Bind a verified Git checkpoint to an optional sparse, cumulative CF overlay."""
from hashlib import sha256
import re
import sqlite3

from crs_tools.workspace import environment_snapshot as snapshot


def _binding(row, saved, ref):
    ids = row['series']['identities']
    before, after = row['preceding'], saved['component']
    number, end = row['number'], row['head_number']
    if (not ids or len(ids) != end-min(ids)+1 or max(ids) != end or len(set(ids.values())) != len(ids)
            or ids.get(end) != row['head_version'] or ids.get(number) != after['repository_version']
            or (number > min(ids) and ids.get(number-1) != before['repository_version'])
            or not before['number']+1 == number == after['number'] < end
            or any(before[k] != after[k] for k in (*snapshot.BINDING,'coverage'))):
        raise ValueError('Unverified CF checkpoint sequence')
    return dict(schema=1, ref=ref, environment=saved['environment'], commit=saved['commit'],
                baseline=saved['baseline_id'], before=before, after=dict(after,tree=saved['tree']),
                head=end, version=row['head_version'],
                sequence=sha256(snapshot._encoded(sorted(ids.items()))).hexdigest())


def _overlay(view, state):
    if (view.source_generation != state['generation'] or view.private != view.packed.keys()
            or any(view.state[k] != state[k] for k in ('root_id','platform','repository_id'))):
        raise ValueError('Foreign or incomplete historical view')
    original, objects = state['objects'], view.state['objects']
    changed = {k:v for k,v in objects.items() if original.get(k) != v}
    for key in view.private:
        view(key)  # Check the immutable fingerprints before persisting private bytes.
    return dict(objects=changed, removed=sorted(original.keys()-objects.keys()),
                private=sorted(view.private))


def save(row, saved, ref):
    series = row['series']
    if 'basis' not in series:
        return
    _, data, state, _ = series['basis']
    reader = data.get('native')
    if not getattr(reader, 'checkpoint_path', None):
        return
    view = series.get('native_view')
    if view and (view.number != row['number'] or view.version != row['repository_version']):
        view = None
    bodies = data.get('bodies', {})
    if not view and not bodies:
        return
    binding = _binding(row, saved, ref)
    payload = dict(generation=state['generation'], overlay=_overlay(view,state) if view else None,
                   bodies={k:v[0] for k,v in bodies.items()})
    records = {k:v[1] for k,v in bodies.items()}
    if view:
        for key, raw in view.packed.items():
            if records.setdefault(key,raw) != raw:
                raise ValueError('Conflicting historical CF bodies')
    saved['native'] = reader.save_point(binding, payload, records)


def remember(row, saved, ref):
    """Only keep the candidate for the last XML tree actually restored."""
    series = row['series']
    for key in ('native_view','native_point'):
        series.pop(key, None)
    link = saved.get('native')
    if not ref or not isinstance(link, dict):
        return
    try:
        if (re.fullmatch('[a-f0-9]{32}', link['id']) and re.fullmatch('[a-f0-9]{64}', link['sha256'])):
            series['native_point'] = link, _binding(row, saved, ref)
    except (KeyError, TypeError, ValueError):
        return


def load(row, state, reader):
    """Load bytes only when a consumer needs native context or predecessor bodies."""
    series = row['series']
    candidate = series.pop('native_point', None)
    if not candidate or not hasattr(reader, 'load_point'):
        return
    link, binding = candidate
    prior = row['preceding']
    if (binding['after'] != prior or prior['number']+1 != row['number']
            or binding['sequence'] != sha256(snapshot._encoded(sorted(series['identities'].items()))).hexdigest()
            or binding['version'] != row['head_version'] or binding['head'] != row['head_number']
            or state['repository_version'] != binding['version']
            or state.get('repository_number',binding['head']) != binding['head']
            or any(state[k] != prior[k] for k in ('root_id','repository_id','platform'))):
        return
    try:
        result = reader.load_point(link, binding)
        if not result:
            return
        payload, values = result
        overlay = payload['overlay']
        bodies = {k:(v,values[k]) for k,v in payload['bodies'].items()}
        if (payload['generation'] != state['generation']
                or values.keys() != bodies.keys() | set(overlay['private'] if overlay else ())):
            return
        return overlay, values, bodies
    except (KeyError, TypeError, ValueError, sqlite3.Error):
        # The XML tree has its own proof. Never use an unverifiable native overlay.
        return
