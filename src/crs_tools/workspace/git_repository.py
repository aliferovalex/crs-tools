"""Local Git operations for Workspace and single-export XML reconciliation."""
from functools import lru_cache
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid


DEFAULT_SOURCE_BRANCH='codex/crs-repository'


MIN_TASK_GIT = (2, 46)
TASK_GIT_VERSION = '.'.join(map(str, MIN_TASK_GIT))


def git_version():
    git = shutil.which('git')
    if not git:
        return None
    try:
        result = subprocess.run([git, '--version'], capture_output=True, timeout=15)
        match = re.match(rb'git version (\d+\.\d+(?:\.\d+)?)',result.stdout)
        if not result.returncode and match:
            return match[1].decode()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def supports_task_creation(version):
    return bool(version) and tuple(map(int, version.split('.')[:2])) >= MIN_TASK_GIT


def require_task_git():
    if not supports_task_creation(git_version()):
        raise ValueError(f'Git {TASK_GIT_VERSION} or newer is required for task creation')


def source_reference(branch=DEFAULT_SOURCE_BRANCH):
    """Normalize and validate a branch before touching the XML repository."""
    if not isinstance(branch,str):raise ValueError('Invalid source_branch')
    if branch.startswith('refs/') and not branch.startswith('refs/heads/'):
        raise ValueError('source_branch must name a local Git branch')
    branch=branch.removeprefix('refs/heads/')
    if branch.startswith('refs/'):
        raise ValueError('Invalid source_branch: ambiguous nested ref')
    if not branch or branch.startswith('-'):raise ValueError('Invalid source_branch')
    reserved='codex/crs-work'
    if branch==reserved or branch.startswith(reserved+'/') or reserved.startswith(branch+'/'):
        raise ValueError('source_branch conflicts with internal work branches')
    reference='refs/heads/'+branch
    return _checked_reference(reference)


@lru_cache(maxsize=64)
def _checked_reference(reference):
    result=subprocess.run(['git','check-ref-format',reference],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
    if result.returncode:raise ValueError('Invalid source_branch: '+reference)
    return reference


def blob_header(pipe, oid):
    header = pipe.readline(128).split()
    if len(header) != 3 or header[:2] != [oid, b'blob'] or not header[2].isdigit():
        raise ValueError('Invalid Git blob response')
    return int(header[2])


def _read_batch(pipe, entries, consume):
    for name, oid in entries:
        consume(name, pipe, blob_header(pipe, oid))
        if pipe.read(1) != b'\n':
            raise ValueError('Invalid Git blob boundary')
    if pipe.read(1):
        raise ValueError('Trailing Git blob data')


class Git:
    def __init__(self,directory,source_branch=DEFAULT_SOURCE_BRANCH):
        self.source_ref=source_reference(source_branch)
        self.source_branch=self.source_ref.removeprefix('refs/heads/')
        self.directory=Path(directory).resolve()

    def command(self,*args,index=None,worktree=None):
        env=dict(os.environ)
        for name in ('GIT_DIR','GIT_WORK_TREE','GIT_INDEX_FILE'):env.pop(name,None)
        env.update(GIT_NO_REPLACE_OBJECTS='1',GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_SYSTEM=os.devnull,GIT_AUTHOR_NAME='CRS Tools',
                   GIT_AUTHOR_EMAIL='crs-tools@localhost',GIT_COMMITTER_NAME='CRS Tools',GIT_COMMITTER_EMAIL='crs-tools@localhost')
        if index is not None:env['GIT_INDEX_FILE']=str(index)
        location=['--git-dir='+str(self.directory)] if worktree is None else ['-C',str(worktree)]
        command=['git',*location,'-c','core.autocrlf=false','-c','core.quotePath=false',
                 '-c','core.longpaths=true','-c','commit.gpgSign=false',*map(str,args)]
        return command,env

    def execute(self,*args,input=None,allowed=(0,),index=None,worktree=None,author=None):
        command,env=self.command(*args,index=index,worktree=worktree)
        if author is not None:
            env['GIT_AUTHOR_NAME'],env['GIT_AUTHOR_EMAIL'],env['GIT_AUTHOR_DATE']=author
        result=subprocess.run(command,input=input,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env,timeout=240)
        if result.returncode not in allowed:raise ValueError('Git XML operation failed: '+result.stderr.decode('utf-8',errors='replace')[:1600])
        return result

    def initialize(self):
        if not self.directory.exists():
            self.directory.mkdir(parents=True)
            self.execute('init','--bare','--object-format=sha1')
            self.execute('symbolic-ref','HEAD',self.source_ref)
        elif self.execute('rev-parse','--is-bare-repository').stdout.strip()!=b'true':
            raise ValueError('xml_repository must be a dedicated bare Git repository')

    def head(self):
        result=self.execute('rev-parse','--verify',self.source_ref,allowed=(0,128))
        return result.stdout.decode().strip() if result.returncode==0 else None

    def history(self,state):
        head=self.head();versions={}
        if head:
            records=self.execute('log','--first-parent','--format=%H%x00%B%x00',self.source_ref).stdout.split(b'\0')
            for i in range(0,len(records)-1,2):
                commit=records[i].decode().strip();message=records[i+1].decode('utf-8')
                match=re.fullmatch(r'CRS repository version ([0-9a-f-]{36})\n\nCRS-Repository: ([0-9a-f-]{36})\nCRS-Platform: ([^\n]+)\nCRS-Root: ([0-9a-f-]{36})\n*',message)
                if not match or (match[2],match[3],match[4])!=(state['repository_id'],state['platform'],state['root_id']):raise ValueError('Git source branch has foreign or unrecognized commits')
                version=str(uuid.UUID(match[1]))
                if version in versions:raise ValueError('Duplicate repository version in Git source branch')
                versions[version]=commit
        return head,versions

    def tree(self,files,*,base=None,removed=()):
        from crs_tools.exports.export_snapshot import write_files

        # One blob-writing process and a private index, independent of file count.
        with tempfile.TemporaryDirectory(prefix='crs-tree-',dir=self.directory) as folder:
            work=Path(folder);names=sorted(files);write_files(work/'files',files)
            paths=b''.join((work/'files'/name).as_posix().encode('utf-8')+b'\n' for name in names)
            hashes=self.execute('hash-object','-w','--no-filters','--stdin-paths',input=paths).stdout.splitlines()
            if len(hashes)!=len(names):raise ValueError('Git did not store the complete XML tree')
            index=work/'index'
            if base is not None:self.execute('read-tree',base,index=index)
            records=b''.join(b'100644 '+oid+b'\t'+name.encode('utf-8')+b'\0' for name,oid in zip(names,hashes))
            if removed:
                records=b''.join(b'0 '+b'0'*40+b'\t'+k.encode()+b'\0' for k in sorted(removed))+records
            self.execute('update-index','-z','--index-info',input=records,index=index)
            return self.execute('write-tree',index=index).stdout.decode().strip()

    def entries(self, tree, paths=None):
        """List regular blobs, bounding literal path arguments on Windows."""
        result = {}

        def collect(names):
            raw = self.execute('--literal-pathspecs', 'ls-tree', '-r', '-z', tree, '--', *names).stdout
            for record in raw.split(b'\0'):
                if not record:
                    continue
                header, path = record.split(b'\t', 1)
                mode, kind, oid = header.split()
                if mode != b'100644' or kind != b'blob':
                    raise ValueError('Unsupported Git XML tree entry')
                result[path.decode()] = oid

        if paths is None:
            collect([])
        else:
            group, size = [], 0
            for name in sorted(paths):
                cost = len(name.encode()) + 3
                if group and size + cost > 24000:
                    collect(group)
                    group, size = [], 0
                group.append(name)
                size += cost
            if group:
                collect(group)
        return result

    def files(self,commit):
        return self.blobs(self.entries(commit).items())

    def read_blobs(self, entries, consume):
        """Stream selected blobs in order. Only the list of IDs goes to disk."""
        if not entries:
            return
        # The complete request is on disk before Git starts. No interactive flush is needed.
        command, env = self.command('cat-file', '--batch', '--buffer')
        with tempfile.TemporaryFile() as batch:
            for _, oid in entries:
                if not re.fullmatch(rb'[0-9a-f]{40}', oid):
                    raise ValueError('Invalid Git blob ID')
                batch.write(oid + b'\n')
            batch.seek(0)
            with subprocess.Popen(command, env=env, stdin=batch, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL) as proc:
                with proc.stdout as pipe:
                    _read_batch(pipe, entries, consume)
                if proc.wait():
                    raise ValueError('Git could not read all requested blobs')

    def blobs(self, entries):
        result = {}

        def retain(name, pipe, size):
            data = pipe.read(size)
            if len(data) != size:
                raise ValueError('Truncated Git blob')
            result[name] = data

        self.read_blobs(entries, retain)
        return result

    def commit(self,files,message,parents=()):
        args=['commit-tree',self.tree(files)]
        for parent in parents:
            if parent:args+=['-p',parent]
        return self.execute(*args,input=(message+'\n').encode('utf-8')).stdout.decode().strip()

    def merge(self,base,local,remote):
        result=self.execute('merge-tree','--write-tree','--name-only','-z','--merge-base='+base,local,remote,allowed=(0,1))
        parts=result.stdout.split(b'\0');tree=parts[0].decode();conflicts=[]
        if result.returncode:
            for value in parts[1:]:
                if not value:break
                conflicts.append(value.decode('utf-8'))
        return tree,conflicts,result.stdout
