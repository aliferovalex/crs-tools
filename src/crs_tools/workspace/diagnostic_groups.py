"""Group only explicitly equivalent diagnostics on one verified component snapshot."""
from collections import defaultdict
import json

from crs_tools.workspace import environment_snapshot as snapshot


def component_row(git, config, commit, component):
    row = snapshot.read_snapshot(git, commit, config['environment']).get(component)
    if not row or config['components'].get(component) != row['profile']:
        raise ValueError('Component outside the selected environment')
    return row


def position(finding):
    coords = tuple(finding[k] for k in ('start', 'column', 'end', 'end_column'))
    if any(type(n) is not int or n < 1 for n in coords) or coords[:2] > coords[2:]:
        raise ValueError('Invalid diagnostic range')
    return coords


def group_file(path, results, mapping):
    """An ambiguous duplicate cannot be matched reliably, even at the same range."""
    buckets = defaultdict(list)
    for report, analyzer, version, findings in results:
        for index, item in enumerate(findings):
            code = item['rule']
            family = mapping.get((analyzer, version, code))
            member = dict(report=report, index=index, rule_id=analyzer + ':' + code,
                          analyzer=analyzer, version=version, finding=item)
            buckets[position(item), family or ''].append(member)
    for (_, family), members in sorted(buckets.items()):
        matched = (family and len(members) > 1 and
                   len({m['analyzer'] for m in members}) == len(members))
        if matched:
            yield dict(path=path, family=family, members=members)
        else:
            for member in members:
                yield dict(path=path, family=None, members=[member])


def _sources(db, commit, component, row):
    records = db.execute('''SELECT o.report,a.analyzer,a.version,o.path,o.sha256,o.object_uuid,
                                   o.repository,o.number,o.version
                            FROM observations o JOIN report_analyzers a ON a.report=o.report
                            WHERE o.revision=? AND o.component=? ORDER BY o.report,o.path''',
                         (commit, component))
    sources = {}
    for key, analyzer, version, path, digest, owner, repository, number, revision in records:
        if ((repository,number,revision) != (row['repository_id'],row['number'],row['repository_version'])
                or not path.startswith(component + '/')):
            raise ValueError('Unbound observation')
        sources.setdefault(key, (analyzer, version, {}))[2][path] = (digest, owner)
    return sources


def review(db, git, config, commit, params, selection):
    component = params['component']
    row = component_row(git, config, commit, component)
    sources = _sources(db, commit, component, row)
    offset, limit = params.get('offset', 0), params.get('limit', 100)
    header = dict(environment=config['environment'], commit=commit, component=component,
                  number=row['number'], view=params['view'], offset=offset, limit=limit,
                  status='partial', complete=False, coverage='saved_reports_only')
    inventory = params['view'] == 'reports'
    keys = sorted(sources if inventory else params['reports'])
    if not inventory and (any(k not in sources for k in keys) or len({sources[k][0] for k in keys}) != len(keys)):
        raise ValueError('Select one bound report per analyzer')
    excluded = set()
    if selection.enabled:
        paths = {path for k in keys for path in sources[k][2]}
        found = selection.inspect(commit, row, paths)
        if found.keys() != paths:
            raise ValueError('Missing report source')
        header['vendor_filter'] = selection.summarize(found)
        excluded = {p for p,(_,state) in found.items() if state == 'locked'}
    elif not inventory and component == 'src/cf':
        # Older imports can lack an owner even if the same report is now resolvable.
        missing = {p for k in keys for p,(_,owner) in sources[k][2].items() if not owner}
        if missing:
            selection.recover_saved(commit, row, missing)
    if inventory:
        items = [dict(report=k, analyzer=a, version=v, modules=len(paths.keys() - excluded))
                 for k,(a,v,paths) in sources.items()]
        return dict(header, total=len(items), items=items[offset:offset+limit])

    mapping = {(a,v,c):family for a,v,c,family in db.execute(
        'SELECT analyzer,version,code,family FROM rule_equivalences')}
    modules = defaultdict(list)
    identity = {}
    for key in keys:
        analyzer, version, paths = sources[key]
        results = json.loads(db.execute('SELECT results FROM reports WHERE fingerprint=?', (key,)).fetchone()[0])
        if results.keys() != paths.keys():
            raise ValueError('Incomplete report binding')
        for path, findings in results.items():
            digest, owner = paths[path]
            verified = selection.recovered.get(path)
            if owner and verified and owner != verified:
                raise ValueError('Report owner differs from native record')
            binding = digest, owner or verified
            if identity.setdefault(path, binding) != binding:
                raise ValueError('Reports refer to different source files')
            if path not in excluded:
                modules[path].append((key, analyzer, version, findings))
    total = merged = original = shared = 0
    only_grouped = params.get('only_grouped', False)
    page = []
    for path in sorted(modules):
        shared += len(modules[path]) == len(keys)
        for group in group_file(path, modules[path], mapping):
            n = len(group['members'])
            original += n
            merged += n > 1
            if only_grouped and n == 1:
                continue
            if offset <= total < offset + limit:
                page.append(dict(group, object_uuid=identity[path][1]))
            total += 1
    return dict(header, reports=keys, only_grouped=only_grouped, modules=len(modules), common_modules=shared, total=total,
                grouped=merged, original=original, items=page)
