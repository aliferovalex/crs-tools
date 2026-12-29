"""Verify references outside a renamed CF branch before publishing the new tree."""
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

from crs_tools.changes import reference_name_projection, xml_metadata_references
from crs_tools.changes.partial_cf import ProjectionError
from crs_tools.exports import partial_delta_export as scoped
from crs_tools.repository.cf_versions import digest, record_versions


def _stale(raw, prefixes):
    references, types = xml_metadata_references.read(raw.decode('utf-8-sig'))
    for name, _ in references:
        if any(name == prefix or name.startswith(prefix+'.') for prefix in prefixes):
            return name
    # Generated aliases need not share the owner's kind (DocumentRef, DocumentObject).
    for alias in types:
        if alias in prefixes:
            return alias
    return None


def verify_references(outputs, paths, prefixes):
    for path in paths:
        if path.endswith('.xml') and (path not in outputs or _stale(outputs[path], prefixes)):
            raise ProjectionError('Missing or stale target XML reference: '+path)


def _unresolved(raw, prefixes):
    # Unknown XML slots can coexist with a proven slot in the same file.
    # A qualified name in a literal also goes to the exporter for confirmation.
    text = raw.decode('utf-8-sig').casefold()
    return any(name.casefold() in text for name in prefixes) or _stale(raw, prefixes)


@dataclass
class Dependents:
    data: dict
    source: object
    old: object
    keys: dict
    originals: dict
    edited: set
    prefixes: set
    seconds: float
    projected: int = 0
    fallback: int = 0
    updated: int = 0
    expected: dict = field(default_factory=dict)

    def apply(self, target, changes, platform, export):
        """Use a proven native projection or an independent export, never a text substitution."""
        stable = {p:raw for p,raw in self.originals.items() if self.keys[p] not in self.edited}
        for path in self.originals.keys() - stable.keys():
            if path not in changes:
                raise ProjectionError('Missing edited dependent XML: '+path)
        class Frozen:
            def blob(_, path):
                return self.originals[path] if path in self.originals else self.source.blob(path)

        def read(key):
            return self.old(key)[1]

        try:
            direct = reference_name_projection.project_covered(
                self.data, target, Frozen(), changes, stable, read, platform, incoming=True) if stable else {}
        except (ValueError, KeyError, IndexError, ET.ParseError):
            # Some codecs only support verification of a submitted pair of files.
            direct = {}

        result = {}
        pending = set()
        for path, raw in stable.items():
            value = direct.get(path)
            if value is not None and value != raw:
                try:
                    if not _unresolved(value, self.prefixes):
                        result[path] = value
                        continue
                except (ValueError, ET.ParseError):
                    pass
            pending.add(self.keys[path])
        self.projected = len(result)
        self.fallback = len(pending)
        if pending:
            exported = export(pending)
            for path in scoped.selected_outputs(self.data, pending).keys() - stable.keys():
                if path not in exported or digest(exported[path]) != self.data['files'][path]['sha256']:
                    raise ProjectionError('Unexpected dependent companion change: '+path)
            for path in stable:
                if self.keys[path] not in pending:
                    continue
                if path not in exported or path in result and result[path] != exported[path]:
                    raise ProjectionError('Missing or inconsistent dependent XML: '+path)
                result[path] = exported[path]
        for path, raw in self.originals.items():
            value = result.get(path, changes.get(path))
            if value is None or path in changes and changes[path] != value:
                raise ProjectionError('Conflicting dependent XML output: '+path)
            try:
                stale = _stale(value, self.prefixes)
            except (ValueError, ET.ParseError) as error:
                raise ProjectionError('Cannot verify dependent XML: '+path) from error
            if stale:
                raise ProjectionError('Unresolved XML reference in '+path+': '+stale)
            if path in self.expected and self.expected[path] != value:
                raise ProjectionError('Dependent XML contradicts subsystem membership: '+path)
            if raw != value:
                self.updated += 1
        return {p:v for p,v in result.items() if self.originals[p] != v}


def bind(data, source, paths, state, old, new, prefixes, seconds):
    """Prove a single producer and distinguish incoming edits from context-only changes."""
    keys = {}
    for path in paths:
        owners = data['files'].get(path, {}).get('owner_ids', [])
        if len(owners) != 1:
            raise ProjectionError('Ambiguous dependent XML owner: '+path)
        owner, = owners
        claims = [key for key in data['objects'][owner]['entries']
                  if path in data['entries'][key]['outputs']]
        if len(claims) != 1:
            raise ProjectionError('Ambiguous dependent native stream: '+path)
        keys[path], = claims
    selected = set(keys.values())
    scoped.selected_outputs(data, selected)
    versions = record_versions(state['objects'])
    edited = set()
    for key in selected:
        current = new(key)[1]
        if digest(current) != state['entries'][key]:
            raise ProjectionError('Invalid dependent stream checksum: '+key)
        if current != old(key)[1]:
            if data['entries'][key]['version'] == versions[key]:
                raise ProjectionError('Dependent body changed without a new version: '+key)
            edited.add(key)
    originals = {}
    source.read_files({p:data['files'][p] for p in paths}, originals.__setitem__)
    if originals.keys() != paths:
        raise ProjectionError('Incomplete frozen XML dependencies')
    return Dependents(data, source, old, keys, originals, edited, prefixes, seconds)
