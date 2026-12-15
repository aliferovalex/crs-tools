"""Use the exact published component, independent of branch tips and worktrees."""
import json
from pathlib import Path
import re

import environment_snapshot as snapshot
from xml_git import Git


def _oid(value):
    if not isinstance(value, str) or not re.fullmatch('[a-f0-9]{40}', value):
        raise ValueError('Invalid Git XML identity')
    return value


def _stage_ref(identity):
    if not re.fullmatch('[a-f0-9]{32}', identity):
        raise ValueError('Invalid staging identity')
    return 'refs/crs/xml-trees/' + identity


class Tree:
    """A fixed component tree shared by the baseline and source projection."""
    def __init__(self, git, tree):
        self.git = git
        self.tree = _oid(tree)

    def blob(self, name):
        return self.git.execute('cat-file', 'blob', self.tree + ':' + snapshot.checked_path(name)).stdout

    def inventory(self, target=None, *, previous=None):
        from environment_resume import _inventory
        return _inventory(self.git, self.tree, target=target, previous=previous)

    def changed(self, before):
        paths = self.git.execute('diff-tree', '-r', '--no-renames', '--name-only', '-z',
                                 _oid(before), self.tree, '--').stdout.decode()
        return {snapshot.checked_path(p) for p in paths.split('\0') if p}


class Source(Tree):
    def __init__(self, manifest):
        pin = manifest['git_xml']
        directory = Path(pin['directory'])
        if (manifest.get('workspace_layout') != 'git' or manifest.get('kind', 'complete') not in ('partial', 'complete')
                or not directory.is_absolute() or directory.resolve(strict=True) != directory):
            raise ValueError('Invalid Git XML baseline')
        super().__init__(Git(directory), pin['tree'])
        if pin.get('commit') is None:
            if snapshot._oid(self.git, 'rev-parse', '--verify', _stage_ref(manifest['baseline_id'])) != self.tree:
                raise ValueError('Git staging tree changed')
        else:
            commit = _oid(pin['commit'])
            if self.git.execute('cat-file', '-t', commit).stdout.strip() != b'commit':
                raise ValueError('Expected immutable Git commit')
            row = snapshot.read_snapshot(self.git, commit, pin['environment'])['src/cf']
            if (row['tree'] != self.tree or row['index_sha256'] != pin['index_sha256']
                    or row['files'] != manifest['file_count'] or row['coverage'] != manifest.get('kind', 'complete')
                    or any(row[k] != manifest[k] for k in ('platform','repository_id','repository_version','root_id'))):
                raise ValueError('Git component differs from the frozen baseline')


def source(folder, manifest):
    return Source(manifest) if 'git_xml' in manifest else folder / 'xml'


def _stage(git, environment, identity, tree, files):
    pin = dict(directory=str(git.directory), environment=environment, tree=_oid(tree),
               commit=None, index_sha256=snapshot.index_hash(files))
    git.execute('update-ref', '--no-deref', _stage_ref(identity), tree, '0'*40)
    return pin


def discard(identity, staged):
    git = Git(staged['directory'])
    git.execute('update-ref', '--no-deref', '-d', _stage_ref(identity), _oid(staged['tree']), allowed=(0,1,128))


def initial(settings, identity, xml, files):
    git = Git(settings['git_directory'])
    git.initialize()
    tree = snapshot.import_tree(git, xml, files)
    return _stage(git, settings['environment'], identity, tree, files)


def publish_initial(cache, folder, manifest, settings, xml, files):
    import repository_baseline as baseline
    identity = manifest['baseline_id']
    manifest['git_xml'] = initial(settings, identity, xml, files)
    try:
        return baseline.publish(cache, folder, manifest)
    except Exception:
        discard(identity, manifest['git_xml'])
        raise


def stage(source, basis, before, changes, files, identity):
    """Keep the incoming tree reachable even if Git publication is interrupted."""
    pin = basis['git_xml']
    if (snapshot.index_hash(before) != pin['index_sha256']
            or snapshot._paths(source.git, source.tree) != before.keys()
            or len({snapshot.checked_path(p).casefold() for p in files}) != len(files)):
        raise ValueError('Unexpected Git baseline inventory')
    removed = before.keys() - files.keys()
    tree = source.git.tree(changes, base=source.tree, removed=removed) if changes or removed else source.tree
    if snapshot._paths(source.git, tree) != files.keys():
        raise ValueError('Incomplete staged XML tree')
    return _stage(source.git, pin['environment'], identity, tree, files)


def pin(cache, manifest, git, environment, commit, row):
    """Only switch the pointer after a successful managed source refresh."""
    import repository_baseline as baseline
    import repository_cache
    if manifest.get('workspace_layout') != 'git' or (manifest.get('kind') != 'partial' and 'git_xml' not in manifest):
        return
    previous = manifest.get('git_xml')
    link = dict(directory=str(git.directory), environment=environment, commit=commit,
                tree=row['tree'], index_sha256=row['index_sha256'])
    if previous and any(previous[k] != link[k] for k in link if k != 'commit'):
        raise ValueError('Published Git tree differs from staged XML')
    if previous == link:
        return
    local = repository_cache.Cache(cache)
    with local.locked():
        pointer = json.loads((cache / 'baseline.json').read_bytes())
        if baseline.manifest_for(local, pointer) != manifest or git.head() != commit:
            raise ValueError('Git or XML changed before binding')
        Source(dict(manifest, git_xml=link))
        pointer['git_xml'] = link
        baseline.activate(local, pointer)
    if previous and previous.get('commit') is None:
        discard(manifest['baseline_id'], previous)
