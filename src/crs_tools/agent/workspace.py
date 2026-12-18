"""Profile-bound local workspace recovery; no transport or compiler calls."""
from pathlib import Path

from crs_tools.changes import commit_artifacts
from crs_tools.workspace import workspace_recovery


def run(action,params,config):
    data=commit_artifacts.artifact(params['prepared_directory'])
    commit_artifacts.compatible(data['binding'],config)
    context=data.get('baseline_update')
    if not isinstance(context,dict) or context.get('kind')!='partial-baseline-update':
        raise ValueError('Prepared packet has no partial recovery context')
    if Path(context['cache_directory']).resolve()!=Path(config['cache_directory']).resolve():
        raise ValueError('Prepared workspace recovery belongs to another cache')
    request=dict(context,packet_sha256=data['packet_sha256'],binding=data['binding'])
    if action=='workspace.conflicts':return workspace_recovery.inspect(dict(request,refresh=params.get('refresh',False)))
    if action=='workspace.resolve':return workspace_recovery.resolve(dict(request,conflict_sha256=params['conflict_sha256'],resolutions=params['resolutions']))
    raise ValueError('Unknown local workspace recovery action')
