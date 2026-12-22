"""Select BSL modules by the support policy of an immutable Git component."""
from collections import Counter, defaultdict
from hashlib import sha256
from uuid import UUID
from xml.etree import ElementTree
import zlib

from crs_tools.cache import shared_native
from crs_tools.changes import module_commit
from crs_tools.exports import partial_vendor_support as vendor
from crs_tools.formats import native_metadata
from crs_tools.metadata import native_commands, native_streams
from crs_tools.storage import workspace_index


def declaration(path, component):
    relative = path[len(component)+1:]
    route = native_streams.module_source_path(relative)
    if route:
        xml, slot, command = route
        return component + '/' + xml, slot if xml == 'Configuration.xml' else slot[4:], command
    owner, ext, slot = relative.rpartition('/Ext/')
    if not ext:
        return component + '/Configuration.xml', relative, None
    return component + '/' + owner + '.xml', slot, None


def object_node(raw):
    node = ElementTree.fromstring(raw)
    if node.get('uuid') is None:
        if len(node) != 1:
            raise ValueError('Ambiguous module declaration')
        node = node[0]
    return node


def resolve(raw, modules):
    """Inline commands have their own policy, even inside a locked object."""
    try:
        node = object_node(raw)
        owner = str(UUID(node.attrib['uuid']))
        commands = {}
        if any(modules.values()):
            commands = {name:oid for oid,name in native_commands.declared_inline_commands({'node':node}).items()}
    except (ElementTree.ParseError, ValueError, KeyError):
        return {}
    return {path:commands.get(command) if command else owner for path,command in modules.items()}


_CACHE_ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, zlib.error)


def _verified_owner(coverage, state, store, relative, raw):
    file = coverage['files'][relative]
    if file['bytes'] != len(raw) or file['sha256'] != sha256(raw).hexdigest():
        return None
    if not isinstance(file['owner_ids'], list):
        return None
    owner, = file['owner_ids']
    if str(UUID(owner)) != owner:
        return None
    obj = state['objects'][owner]
    _, slot, _ = native_streams.module_source_path(relative)
    _, stream = module_commit.module_stream(owner, obj['class_id'], slot)
    proof = coverage['entries'][stream]
    if (proof['status'] != 'supported' or proof['owner_id'] != owner
            or not isinstance(proof['outputs'], list) or relative not in proof['outputs']
            or proof['version'] != obj['externals'][stream]):
        return None
    packed = store.selected(state, [stream])[stream]
    body = native_metadata.inflate(packed)
    if (sha256(body).hexdigest() != state['entries'][stream]
            or module_commit.snapshot_module_text(body, slot) != module_commit.addressed_text(raw)):
        return None
    return owner


class Selection:
    def __init__(self, git, enabled, config=None):
        self.git = git
        self.enabled = enabled
        self.config = config
        self.recovered = {}
        self._blob = None
        self._states = None

    def recover_saved(self, commit, row, paths):
        names = paths | {declaration(p,row['path'])[0] for p in paths}
        entries = self.git.entries(commit, names)
        self.recover(row, paths & entries.keys(), entries)

    def recover(self, row, paths, entries, *, contents=None):
        """Only absent ordinary declarations may use a retained local snapshot."""
        if not self.config or row['path'] != 'src/cf':
            return {}
        missing = {}
        for path in paths:
            relative = path[len('src/cf/'):]
            route = native_streams.module_source_path(relative)
            if route and not route[2] and route[0] != 'Configuration.xml' and 'src/cf/'+route[0] not in entries:
                missing[path] = relative
        if not missing:
            return {}
        try:
            profile = self.config['document']['repositories'][row['profile']]
            if profile.get('sync_environment', self.config['environment']) != self.config['environment']:
                return {}
            base = self.config['config_path'].parent
            store = shared_native.SharedCache(base/profile['cache_directory'], base/profile['shared_native_directory'])
            coverage, state = workspace_index.retained_indexes(store.directory, row)
        except _CACHE_ERRORS:
            return {}
        result = {}

        def verify(path, raw):
            try:
                owner = _verified_owner(coverage, state, store, missing[path], raw)
            except _CACHE_ERRORS:
                return
            if owner:
                result[path] = owner

        if contents is not None:
            for path in missing:
                verify(path, contents[path])
        else:
            def read(path, pipe, size):
                raw = pipe.read(size)
                if len(raw) != size:
                    raise ValueError('Incomplete Git module')
                verify(path, raw)
            self.git.read_blobs([(p, entries[p]) for p in missing], read)
        self.recovered.update(result)
        return result

    def _policy(self, component, row, entries):
        root = component + '/Configuration.xml'
        name = component + '/' + vendor.LIST_PATH
        if name not in entries or root not in entries:
            return None
        raw = self.git.blobs([(root,entries[root])])[root]
        try:
            if vendor.root_identity(object_node(raw))[0] != row['root_id']:
                return None
            if entries[name] != self._blob:
                self._states = vendor.support_states(self.git.blobs([(name,entries[name])])[name])
                self._blob = entries[name]
            return self._states
        except (ElementTree.ParseError, ValueError, KeyError):
            return None

    def inspect(self, commit, row, paths=None):
        component = row['path']
        applicable = component == 'src/cf'
        if paths is None or len(paths) > 1000:
            entries = self.git.entries(commit, [component])
            if paths is None:
                paths = {p for p in entries if p.lower().endswith('.bsl')}
        else:
            names = set(paths)
            if applicable:
                names.update(declaration(p,component)[0] for p in paths)
                names.update((component+'/Configuration.xml', component+'/'+vendor.LIST_PATH))
            entries = self.git.entries(commit, names)
        present = paths & entries.keys()
        if not applicable:
            return {p:(None,'extension') for p in present}
        if not present:
            return {}
        states = self._policy(component, row, entries)
        by_xml = defaultdict(dict)
        for path in present:
            if native_streams.module_source_path(path[len(component)+1:]):
                xml, _, command = declaration(path, component)
                by_xml[xml][path] = command
        ids = self.recover(row, present, entries)

        def read(xml, stream, size):
            raw = stream.read(size)
            if len(raw) != size:
                raise ValueError('Incomplete Git declaration')
            ids.update(resolve(raw, by_xml[xml]))

        self.git.read_blobs([(xml,entries[xml]) for xml in by_xml if xml in entries], read)

        def status(owner):
            if states is None:
                return 'support_unavailable'
            if not owner:
                return 'unknown_owner'
            return {'0':'locked', '1':'editable', '2':'other'}.get(states.get(owner),'unlisted')

        return {p:(ids.get(p), status(ids.get(p))) for p in present}

    def changes(self, target, row, base, previous, paths):
        found = self.inspect(target, row, paths)
        removed = paths - found.keys()
        if removed:
            # Git reports a rename as deletion + addition. Keep both sides of
            # the same UUID and module slot under the target support policy.
            def identity(path, owner):
                return owner, declaration(path, row['path'])[1]

            current = {identity(p,oid):state for p,(oid,state) in found.items() if oid}
            old = self.inspect(base, previous, removed)
            for path,(oid,state) in old.items():
                found[path] = (oid, current.get(identity(path,oid),state))
        if found.keys() != paths:
            raise ValueError('Missing changed module')
        return found

    def summarize(self, modules):
        counts = Counter(state for _,state in modules.values())
        excluded = counts['locked'] if self.enabled else 0
        return dict(enabled=self.enabled, modules=len(modules), excluded=excluded,
                    sqlite_owners=len(self.recovered.keys() & modules.keys()),
                    included=len(modules)-excluded, states=dict(sorted(counts.items())),
                    limitations=sorted(counts.keys() & {'support_unavailable','unknown_owner','other'}))

    def preview(self, commit, row, params):
        modules = self.inspect(commit, row)
        offset, limit = params.get('offset',0), params.get('limit',100)
        items = [dict(path=p, object_uuid=modules[p][0], support=modules[p][1],
                      owner_source='sqlite' if p in self.recovered else 'git' if modules[p][0] else None,
                      excluded=self.enabled and modules[p][1]=='locked')
                 for p in sorted(modules)[offset:offset+limit]]
        summary = self.summarize(modules)
        complete = not summary['limitations']
        return dict(view='scope', commit=commit, component=row['path'], number=row['number'],
                    vendor_filter=summary, status='ok' if complete else 'partial', complete=complete,
                    total=len(modules), offset=offset, limit=limit, items=items)
