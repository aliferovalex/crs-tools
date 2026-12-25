"""Compiled object contents before the final repository graph is assembled."""
import base64
import copy
import hashlib
from typing import NamedTuple

from crs_tools.changes import xml_compare
from crs_tools.metadata.forms import native_form_reader
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import native_commands
from crs_tools.metadata import native_configuration_reader
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import native_object_profiles
from crs_tools.metadata import native_streams
from crs_tools.runtime import platform_profiles
from crs_tools.repository import repository_metadata


class ObjectContent(NamedTuple):
    docs: list
    body: bytes
    streams: list
    externals: list
    stream_hashes: tuple[tuple[str,str], ...] = ()

    def packet_record(self, *, packed_body=None):
        from crs_tools.changes import packet_builder

        body=s.compress(self.body) if packed_body is None else packed_body
        return packet_builder.ObjectRecord(s.val(self.docs[0][1]),s.text_bytes(self.docs),body,self.streams)

    def verification(self):
        """Report content hashes for writes and native versions for retained streams."""
        hashes=dict(self.stream_hashes)
        streams=[]
        for row in self.externals:
            name=row['name']
            if row['action']==1:
                streams.append(dict(name=name,sha256=hashes[name]))
            else:
                streams.append(dict(name=name,version=row['version']))
        return dict(id=s.val(self.docs[0][1]),body_sha256=hashlib.sha256(self.body).hexdigest(),streams=streams)


class BoundChanges(NamedTuple):
    contents: dict
    after: dict
    source_files: dict
    target_files: dict
    review: dict


def body_change(docs,saved,raw,oid):
    """Replace a verified definition while retaining every external stream."""
    from crs_tools.changes import packet_builder
    refs={s.val(value) for value in docs[0][11][1::2]}
    externals=packet_builder.preserve_external_versions(docs,oid,native_streams.select(docs[0],refs))
    docs[0][15:17]=copy.deepcopy(saved[0][15:17]);docs[1]=copy.deepcopy(saved[1])
    return ObjectContent(docs,raw,[],externals)


def compiled_stream_changes(docs,saved,body,oid,before,after,names,*,platform=None,packed_versions=None):
    """Reconcile already compiled streams; retain versions of untouched data."""
    previous=repository_metadata.stream_versions(docs[0])
    all_names=set(names)|set(previous)
    if all_names!=native_streams.select(docs[0],all_names)|native_streams.select(saved[0],all_names):
        raise ValueError('Invalid compiled stream ownership')
    for name in sorted(set(previous)|names):
        old=before.get(name);new=after.get(name)
        if old is not None and name not in previous:raise ValueError('Source CF stream is absent from repository metadata')
        if name in previous and old is None:raise ValueError('Missing source compiled stream')
        if old!=new and name not in names:raise ValueError('Unrequested compiled stream change')
    updates={name:after.get(name) for name in names if before.get(name)!=after.get(name)}
    return compiled_stream_updates(docs,saved,body,oid,updates,packed_versions=packed_versions,platform=platform)


def _module_slots(metadata, body, oid, updates, platform):
    kind = metadata_identifiers.class_labels().get(s.val(metadata[2]))
    if kind is None:
        return set()
    suffixes = {suffix for suffix, route in native_streams.routes(kind).items() if route['codec'] == 'Module'}
    written = {name for name, raw in updates.items() if raw is not None}
    slots = {oid+suffix for suffix in suffixes}
    if kind == 'Configuration':
        if not any('.'+name.partition('.')[2] in suffixes for name in written):
            return set()
        documents = s.Parser(body.decode('utf-8-sig')).documents()
        features = native_configuration_reader.contained_objects(documents, oid, platform, include_extension=True)
        owner = features[native_configuration_reader.ROOT_FEATURE_CLASS]
        if owner == oid or owner not in native_streams.identities(metadata):
            raise ValueError('Invalid native configuration module owner')
        return {owner+suffix for suffix in suffixes}

    command_owner = native_commands.owner_profiles().get(kind)
    if command_owner is not None and written-slots:
        command_paths = native_streams.routes('Command')
        candidates = {name for name in written-slots if name.partition('.')[0] != oid
                      and command_paths.get('.'+name.partition('.')[2], {}).get('codec') == 'Module'}
        if candidates:
            owner_body, = s.Parser(body.decode('utf-8-sig')).documents()
            layout = native_object_profiles.layout(command_owner, platform)
            commands = native_commands.named_module_streams(owner_body, layout, metadata)
            slots.update(candidates.intersection(commands.values()))
    return slots


def compiled_stream_updates(docs,saved,body,oid,updates,*,packed_versions=None,packed_updates=None,platform=None):
    """Apply verified stream deltas; absent keys preserve server versions.

    Callers prove the source payload and ownership of each actual delta. None
    explicitly deletes a stream; an omitted payload never implies deletion.
    """
    from crs_tools.changes import packet_builder
    if packed_versions is None:packed_versions=repository_metadata.revision(saved[0])=='6'
    previous=repository_metadata.stream_versions(docs[0])
    all_names=set(updates)|set(previous)
    owned=native_streams.select(docs[0],all_names)|native_streams.select(saved[0],all_names)
    if all_names!=owned:raise ValueError('Invalid compiled stream ownership')
    native_streams.validate_writes(docs[0],updates,body=body)
    if packed_updates is not None:
        write_names={name for name,raw in updates.items() if raw is not None}
        if not packed_versions or packed_updates.keys()!=write_names:
            raise ValueError('Invalid packed stream updates')
    module_slots=set()
    if updates and packed_versions and platform and platform_profiles.version_parts(platform)[:3]==(8,3,27):
        module_slots=_module_slots(docs[0],body,oid,updates,platform)
    refs=[];cache=[];streams=[];externals=[];stream_hashes=[]
    for name in sorted(all_names):
        if name in updates and updates[name] is None:
            if name not in previous:raise ValueError('Cannot delete an absent compiled stream')
            continue
        if name not in updates:version=bytes.fromhex(previous[name]);action=0
        else:
            raw=updates[name]
            if not isinstance(raw,bytes):raise ValueError('Expected compiled stream bytes')
            packed=packed_updates[name] if packed_updates is not None else None
            if packed_updates is not None and s.inflate(packed)!=raw:
                raise ValueError('Packed stream differs from the verified content')
            if name in module_slots:
                # Designer versions a standalone module by hashing its raw DEFLATE representation.
                packed=s.compress(raw,mem_level=9)
            elif packed is None:
                packed=s.compress(raw)
            version=hashlib.sha1(packed).digest() if packed_versions else packet_builder.external_version()
            action=1;streams.append((name,packed))
            stream_hashes.append((name,hashlib.sha256(raw).hexdigest()))
            cache.append([s.atom(name,True),s.atom(base64.b64encode(version).decode()),s.atom(1)])
        refs.extend([s.atom(name,True),s.atom(base64.b64encode(version).decode())])
        externals.append(dict(name=name,version=version.hex(),action=action))
    docs[0][11]=[s.atom(len(externals))]+refs;docs[2]=[s.atom(len(cache))]+cache
    docs[0][15:17]=copy.deepcopy(saved[0][15:17]);docs[1]=copy.deepcopy(saved[1])
    return ObjectContent(docs,body,streams,externals,tuple(stream_hashes))


class FormLayoutChanged(ValueError):
    """The form stream needs verification beyond the module text."""


def verify_module_only(before,after,path,target):
    """The compiler may replace only the native quoted slot containing BSL."""
    def split(raw):
        atom=native_form_reader.bundle(raw)[2]
        text=raw.decode('utf-8-sig')
        return (raw.startswith(b'\xef\xbb\xbf'),text[:atom.start],text[atom.end:]),s.val(atom).encode('utf-8')

    original,_=split(before);compiled,module=split(after)
    if original!=compiled:raise FormLayoutChanged('Form module compiler changed native layout or service fields: '+path)
    if not xml_compare.file_equal(path,target,module):
        raise ValueError('Compiled partial owner differs from whole target file: '+path)
