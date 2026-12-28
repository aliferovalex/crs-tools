"""First-run orchestration. Only checked CLI operations may contact a repository."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from xml.etree import ElementTree

from crs_tools.agent import cli
from crs_tools.agent import config as agent_config
from crs_tools.workspace import environment as agent_environment
from crs_tools.workspace.git_repository import Git, require_task_git, source_reference


def invoke(env, action, **params):
    profile = (env['components']['src/cf'] if action in ('workspace.init', 'objects.read')
               else env['environment'])
    request = cli.validate(dict(schema=1, profile=profile, action=action, params=params))
    settings = cli.configuration(env['config_path'], profile, action, request['params'], document=env['document'])
    return cli.run_configured(request, settings)


def check_object(env, git, head, row):
    """Find a small declaration locally instead of downloading every descriptor."""
    from crs_tools.compiler import export_xml
    from crs_tools.workspace import git_baseline
    paths = git.execute('ls-tree', '-z', '--name-only', head, '--', 'src/cf/Languages/').stdout
    path = next((p for p in paths.decode().split('\0') if p.endswith('.xml')), 'src/cf/Configuration.xml')
    raw = git_baseline.Tree(git, row['tree']).blob(path.removeprefix('src/cf/'))
    kind, oid, _ = export_xml.metadata(raw.decode('utf-8-sig'))
    if path == 'src/cf/Configuration.xml':
        if kind != 'Configuration' or oid != row['root_id']:
            raise ValueError('Root identity mismatch')
    elif kind != 'Language':
        raise ValueError('Language declaration expected')
    content = invoke(env, 'objects.read', object_id=oid, format='native')
    if (content['repository_version'] != row['repository_version'] or not content['native']
            or content['description']['id'] != oid or content['description']['deleted']):
        raise ValueError('Object changed during bootstrap')
    return dict(search='git', kind=kind, read='native')


def check_task(env, git, head, report):
    """Keep the original start ref, as for any other closed workspace task."""
    from crs_tools.workspace.tasks import worktree as agent_worktree
    key = [env['environment'], str(env['tasks_directory']), env['task_branch_prefix']]
    suffix = sha256(json.dumps(key).encode()).hexdigest()[:20]
    name = 'crs-check-' + suffix
    report['task'] = name
    start = agent_worktree._start_ref(name)
    branch = source_reference(env['task_branch_prefix'] + name)
    receipt = 'refs/crs/bootstrap/' + suffix  # Old workspaces may still carry this proof.
    refs = git.execute('for-each-ref', '--format=%(refname)%00%(objectname)%00%(symref)',
                       start, branch, receipt).stdout.decode().splitlines()
    if refs:
        values = {}
        for line in refs:
            ref, commit, symbolic = line.split('\0')
            if symbolic or ref not in (start, branch, receipt):
                raise ValueError('Unexpected probe reference')
            values[ref] = commit
        origin = values.get(start)
        if (not origin or values.get(branch) != origin or values.get(receipt, origin) != origin
                or git.execute('merge-base', '--is-ancestor', origin, head, allowed=(0, 1)).returncode):
            raise ValueError('Probe origin changed')
        # Never resume by removing an existing checkout, even a clean one.
        agent_worktree._entry(env, name)
        if any(task == name for task, *_ in agent_worktree.registered_tasks(git, env)):
            raise ValueError('Probe checkout is still registered')
        return 'reuse'
    params = dict(task=name, expected_commit=head)
    created = invoke(env, 'workspace.create', **params, paths=['src/cf/Configuration.xml'])
    params['expected_task_commit'] = head
    preview = invoke(env, 'workspace.close', **params)
    if (created['base_commit'] != head or not preview['ready']
            or not invoke(env, 'workspace.close', **params, dry_run=False)['closed']):
        raise ValueError('Check the probe checkout')
    return 'closed'


def prepare(env, allow_partial):
    name = env['environment']
    report = dict(environment=name, ready=False, stage='settings')
    try:
        primary = env['components']['src/cf']
        cli.configuration(env['config_path'], primary, 'workspace.init', {}, document=env['document'])
        report['stage'] = 'mirror'
        git = Git(env['git_directory'], 'storage/' + name)
        require_task_git()
        git.initialize()
        report['stage'] = 'preview'
        current = invoke(env, 'workspace.status', check_remote=True)
        report['components'] = current['server']['components']
        if current['next_action'] in ('check_lock', 'wait_for_sync'):
            return dict(report, error='workspace_busy', next_action=current['next_action'])
        if not current['server']['checked']:
            raise ValueError('Blocked components or busy workspace')
        if current['next_action'] == 'workspace.init':
            return dict(report, stage='migration', error='workspace_conflict', next_action='workspace.init')
        if current['local_ready'] and current['server']['status'] == 'current':
            report['operation'] = 'reuse'
        else:
            from crs_tools.workspace import sync as agent_sync
            for component in report['components']:
                root = component['path']
                if root.startswith('src/cfe/') and component['action'] != 'reuse':
                    report['stage'] = 'platform_tool'
                    settings = agent_config.platform_settings(env['document'], env['config_path'], env['components'][root])
                    if not agent_sync.extension_tool_available(settings):
                        raise ValueError('Missing CFE platform tool')
            if not current['commit']:
                report['stage'] = 'workspace.init'
                sync = invoke(env, 'workspace.init', allow_partial=allow_partial)['sync']
            else:
                report['stage'] = 'workspace.sync'
                sync = invoke(env, 'workspace.sync', dry_run=False, expected_commit=current['commit'])
            if not sync['ready']:
                report['stage'] = sync.get('failed_stage', report['stage'])
                report['diagnostic'] = sync.get('diagnostic', {})
                raise ValueError('Incomplete publication')
            report['operation'] = report['stage']
            current = invoke(env, 'workspace.status')
            if current['commit'] != sync['commit']:
                raise ValueError('Concurrent publication')
        report.update(stage='sources', commit=current['commit'], rlm=current['rlm']['status'],
                      components=current['components'])
        if not current['local_ready']:
            raise ValueError('Incomplete local state')
        _, head, rows = agent_environment.local_snapshot(env)
        if head != current['commit']:
            raise ValueError('Concurrent publication')
        for component in report['components']:
            component['coverage'] = rows[component['path']]['coverage']
        report['stage'] = 'read'
        report['object'] = check_object(env, git, head, rows['src/cf'])
        report['stage'] = 'task'
        report['probe'] = check_task(env, git, head, report)
        if git.head() != head:
            raise ValueError('Concurrent publication')
        report.update(ready=True, stage='ready')
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError, ElementTree.ParseError) as error:
        diagnostic = getattr(error, 'diagnostic', None) or report.get('diagnostic', {})
        if diagnostic:
            report['diagnostic'] = diagnostic
        action = {'task':'inspect_task', 'preview':'check_history', 'workspace.init':'inspect_initial_export',
                  'workspace.sync':'inspect_sync'}.get(report['stage'], 'doctor_and_retry')
        report.update(error=getattr(error, 'code', 'bootstrap_failed'),
                      next_action=diagnostic.get('next_action', action))
    return report


def bootstrap(path, components, *, allow_partial=False):
    path = Path(path).resolve()
    document = agent_config.document(path)
    selected = agent_environment.bootstrap_selection(path, document, components)
    results = [prepare(env, allow_partial) for env in selected]
    return dict(schema=1, action='workspace.bootstrap', ok=all(row['ready'] for row in results),
                environments=results)


def main(args):
    parser = argparse.ArgumentParser(prog='crs workspace bootstrap')
    parser.add_argument('--config', default='crs.config.json')
    parser.add_argument('--components', required=True, help='JSON с именами сред и списками расширений.')
    parser.add_argument('--allow-partial', action='store_true')
    options = parser.parse_args(args)
    try:
        result = bootstrap(options.config, agent_config.load_json(Path(options.components).read_bytes()),
                           allow_partial=options.allow_partial)
    except (OSError, KeyError, TypeError, ValueError):
        result = dict(schema=1, action='workspace.bootstrap', ok=False, error='invalid_configuration_or_selection')
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result['ok'] else 1
