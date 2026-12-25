"""Build a checked extension delta from one SQLite generation and a frozen Git tree."""
from contextlib import nullcontext
from hashlib import sha1
from xml.etree import ElementTree as ET

from crs_tools.cache.shared_extension import ExtensionCache
from crs_tools.changes import extension_property_states as states, xml_compare, xml_metadata_references
from crs_tools.changes.native_content import FormLayoutChanged
from crs_tools.exports import export_coverage
from crs_tools.formats import native_metadata as native
from crs_tools.formats.xml_qnames import DUMP_INFO, MD
from crs_tools.metadata import native_collections, native_configuration_reader, native_identity, metadata_identifiers
from crs_tools.metadata import metadata_structure, native_streams
from crs_tools.workspace import extension_declarations as declarations, extension_module_delta, partial_delta
from crs_tools.workspace import extension_xml_delta as delta
from crs_tools.workspace.complete_delta import DUMP, declaration, designer_inventory


CONFIG = 'Configuration.xml'
ADOPTED = ('CommonModule', 'DataProcessor', 'Enum')
UNSUPPORTED = (ValueError, KeyError, TypeError, IndexError, ET.ParseError)


class InvalidSnapshot(ValueError):
    """The snapshot itself is inconsistent. Do not retry with another converter."""


def _root(raw, oid, platform, classes):
    text, groups, nodes = native_collections.groups(raw, oid, 'Configuration', platform, include_extension=True)
    common = native_configuration_reader.structural_common_properties(
        native.Parser(text).documents(), oid, platform, include_extension=True)
    if native_identity.extension_registration_target(common) != native.ZERO:
        raise ValueError('Unknown extension root registrations')
    flags = states.registration_flags(common)
    pairs = ','.join(native.render(x) for x in declarations.ordered(common, flags)) + ','
    edits = [(common[7].start, common[-2].start, pairs)]
    classes = classes & nodes.keys()
    for cls in classes:
        node = nodes[cls]
        edits.append((node.start,node.end,'{'+cls+'}'))
    return {cls:groups[cls] for cls in classes}, native.splice(raw, text, edits)


def _registration(raw, kind, ids, names, added, order):
    tree = ET.fromstring(raw)
    nodes = tree.findall(MD+'Configuration/'+MD+'ChildObjects/'+MD+kind)
    if (len(nodes) != len(ids) or len(set(ids)) != len(ids)
            or len(order) != len(ids) or set(order) != set(ids)
            or any(names[oid] != kind+'.'+node.text for oid,node in zip(ids,nodes))):
        raise ValueError('Unverified registration order')
    if not added:
        labels = {oid:node.text for oid,node in zip(ids,nodes)}
        return xml_metadata_references.replace_values(raw, tree, {
            node:labels[oid] for node,oid in zip(nodes,order) if node.text != labels[oid]})
    if len(nodes) < 2:
        raise ValueError('Unknown collection layout')
    spans = xml_compare.element_spans(raw, tree, set(nodes))
    sep = raw[spans[nodes[-2]][1]:spans[nodes[-1]][0]]
    if not sep or sep.strip():
        raise ValueError('Unknown collection layout')
    end = spans[nodes[-1]][1]
    extra = b''.join(sep+f'<{kind}>{name}</{kind}>'.encode() for name in added)
    return raw[:end]+extra+raw[end:]


def _dump(raw, names, versions, tokens, attributes):
    """Preserve old metadata blocks and order new rows by name, inline children by UUID."""
    tree = ET.fromstring(raw)
    nodes = [x for x in tree.iter(DUMP_INFO+'Metadata') if x.get('configVersion')]
    keys = [x.get('id') for x in nodes]
    if len(keys) < 2 or keys != sorted(versions, key=names.get):
        raise ValueError('Unverified extension inventory order')
    spans = xml_compare.element_spans(raw, tree, set(nodes))
    sep = raw[spans[nodes[0]][1]:spans[nodes[1]][0]]
    start, end = spans[nodes[0]][0], spans[nodes[-1]][1]
    blocks = {k:raw[slice(*spans[x])] for k,x in zip(keys,nodes)}
    if not sep or sep.strip() or raw[start:end] != sep.join(blocks.values()):
        raise ValueError('Unverified extension inventory layout')
    for key, token in tokens.items():
        if key not in versions:
            blocks[key] = f'<Metadata name="{names[key]}" id="{key}" configVersion="{token}"/>'.encode()
        elif versions[key] != token:
            old = f'configVersion="{versions[key]}"'.encode()
            if blocks[key].count(old) != 1:
                raise ValueError('Missing prior version')
            blocks[key] = blocks[key].replace(old, f'configVersion="{token}"'.encode())
    for key,(oid,name) in attributes.items():
        first,*children,last = blocks[key].split(b'\r\n')
        items = {x.get('id'):x.get('name') for x in nodes[keys.index(key)]}
        def lines():
            return [f'\t\t\t<Metadata name="{items[k]}" id="{k}"/>'.encode() for k in sorted(items)]
        if not children or children != lines() or oid in items:
            raise ValueError('Unknown child inventory layout')
        items[oid] = names[key]+'.Attribute.'+name
        blocks[key] = b'\r\n'.join([first,*lines(),last])
    return raw[:start]+sep.join(blocks[k] for k in sorted(blocks,key=names.get))+raw[end:]


def _selection(root, platform, before, after, added, rows):
    classes = {rows[k][4] for k in added}
    # A pure permutation needs no new declaration template. Only named root
    # collections whose native class and XML type agree can use this proof.
    kinds = {r['item_class_id']:r['item_type'] for r in metadata_structure.profile('Configuration')['collections']
             if r['storage'] == 'stored_name' and r.get('item_class_id') and r['item_type'] == r['xml_name']}
    if any(kinds.get(cls) not in ADOPTED for cls in classes):
        raise ValueError('Unknown extension additions')
    old, original = _root(before, root, platform, kinds.keys())
    current, updated = _root(after, root, platform, kinds.keys())
    if original != updated or current.keys() != old.keys():
        raise ValueError('Additional root changes')
    expected = set()
    changes = {}
    for cls, ids in old.items():
        group = current[cls]
        if ids == group:
            continue
        if (len(group) < len(ids) or len(set(group)) != len(group)
                or any(rows[oid][2:5] != [oid,root,cls] for oid in group)):
            raise ValueError('Invalid extension registration')
        appended = group[len(ids):]
        if ((appended and (group[:len(ids)] != ids or kinds[cls] not in ADOPTED))
                or (not appended and set(group) != set(ids))):
            raise ValueError('Expected a permutation or a pure collection append')
        changes[kinds[cls]] = ids, appended, group[:len(ids)]
        for oid in appended:
            expected.add(oid)
            if kinds[cls] == 'CommonModule':
                if rows[oid+'.0'][2:5] != [oid,root,cls]:
                    raise ValueError('Unexpected new module owner')
                expected.add(oid+'.0')
    if added != expected:
        raise ValueError('Additional extension records')
    return changes


def _examples(kind, ids, added, changed, names, read):
    objects = {oid:declarations.example(read(oid),oid,kind) for oid in added}
    if not all(objects.values()):
        raise ValueError('Unknown adopted layout')
    needed = {obj.shape for obj in objects.values()}
    samples = {}
    for oid in ids:
        if oid in changed or (kind == 'CommonModule' and oid+'.0' not in names):
            continue
        raw = read(oid)
        try:
            example = declarations.example(raw,oid,kind)
        except UNSUPPORTED:
            continue
        if example and example.shape in needed and names[oid] == kind+'.'+example.name:
            samples[example.shape] = oid, example
            needed.remove(example.shape)
            if not needed:
                break
    if needed:
        raise ValueError('No matching borrowed declaration')
    return objects, samples


def _additions(groups, names, modified, read, frozen, output):
    occupied = {name.casefold() for name in names.values()}
    config = frozen[CONFIG]
    for kind,(ids,added,order) in groups.items():
        objects, samples = _examples(kind, ids, added, modified, names, read) if added else ({}, {})
        for oid, obj in objects.items():
            name = kind+'.'+obj.name
            if name.casefold() in occupied:
                raise ValueError('Duplicate metadata name')
            occupied.add(name.casefold())
            names[oid] = name
            source, example = samples[obj.shape]
            path = declaration(name)[0]
            raw = frozen[declaration(names[source])[0]]
            output[path] = declarations.transfer(raw,kind,source,example,oid,obj)
            if kind == 'CommonModule':
                names[oid+'.0'] = name+'.Module'
                text = export_coverage._module(read(oid+'.0'))
                if not text:
                    raise ValueError('Missing or protected module')
                output[path[:-4]+'/Ext/Module.bsl'] = text.encode('utf-8-sig')
        config = _registration(config,kind,ids,names,[obj.name for obj in objects.values()],order)
    if groups:
        output[CONFIG] = config


def _existing(keys, added, rows, names, prior, read, frozen, output):
    normalized = set()
    attributes = {}

    def resolve(type_id):
        return declarations.enum_reference(type_id, rows, names, read,
                                            lambda path:output[path] if path in output else frozen[path])

    for oid in keys:
        path, kind, _ = declaration(names[oid])
        if (kind not in ('CommonModule','Document','InformationRegister','Subsystem') or rows[oid][2] != oid
                or rows[oid][4] != metadata_identifiers.class_id(kind)):
            raise ValueError('Unsupported extension body change')
        raw = frozen[path]
        declarations.definition(names[oid],oid,raw)
        before = declarations.canonical(prior[oid],oid)
        after = declarations.canonical(read(oid),oid)
        if native.render(before) == native.render(after):
            normalized.add(oid)
        elif kind == 'Subsystem':
            output[path] = declarations.subsystem(raw,before,after,names,added)
        elif kind == 'Document':
            output[path],attributes[oid] = declarations.document(raw,before,after,resolve)
        else:
            raise ValueError('Additional extension properties changed')
    return normalized, attributes


def _streams(keys, rows, prior, records, frozen, output):
    if not keys:
        return set()
    owners = {key:(rows[key][2],rows[key][0]) for key in keys}
    descriptions = {rows[key][2]:dict(class_id=rows[key][4]) for key in keys}
    if any(rows[key][2:5] != rows[rows[key][2]][2:5] for key in keys):
        raise ValueError('Stream registration differs from its owner')
    nodes = {x.get('id'):x for x in ET.fromstring(frozen[DUMP]).iter(DUMP_INFO+'Metadata')}
    paths = extension_module_delta.module_paths(nodes, descriptions, owners, keys, frozen.__getitem__)
    layouts = {p:p[:-len('/Module.bsl')]+'.xml' for p in paths if p.endswith(native_streams.FORM_MODULE_SUFFIX)}
    frozen.fetch(set(paths) | set(layouts.values()))
    pending = set()
    for path, key in paths.items():
        owner = rows[key][2]
        try:
            text = partial_delta.project_module(owner, rows[key][4], key, path, frozen[path], prior[key], records[key])
        except FormLayoutChanged:
            pending.add(key)
            continue
        if path in layouts:
            if not text.decode('utf-8-sig'):
                pending.add(key)
                continue
            output[layouts[path]] = frozen[layouts[path]]
        output[path] = text
    return pending


class Frozen(dict):
    def __init__(self, basis):
        super().__init__()
        self.tree, self.files = basis

    def fetch(self, paths):
        selected = {p:self.files[p] for p in paths if p not in self}
        try:
            self.tree.read_files(selected, self.__setitem__)
        except ValueError as exc:
            raise InvalidSnapshot(str(exc)) from exc

    def __missing__(self, path):
        self.fetch([path])
        return self[path]


def _project(root, platform, frozen, names, versions, tokens, rows, prior, records, read):
    added = tokens.keys()-versions.keys()
    modified = prior.keys()
    groups = {}
    if root in modified:
        groups = _selection(root, platform, prior[root], records[root], added, rows)
    elif added:
        raise ValueError('Missing registration change')
    bodies = {key for key in modified if '.' not in key and key != root}
    streams = {key for key in modified if '.' in key}
    frozen.fetch({declaration(names[k.partition('.')[0]])[0] for k in modified})
    output = {}
    _additions(groups, names, modified, read, frozen, output)
    normalized, attributes = _existing(bodies, added, rows, names, prior, read, frozen, output)
    pending = _streams(streams, rows, prior, records, frozen, output)
    expected = _dump(frozen[DUMP], names, versions, tokens, attributes)
    intermediate = dict(tokens)
    if pending:
        for key in pending:
            intermediate[key] = versions[key]
        tree = ET.fromstring(expected)
        replace = {x:versions[x.get('id')] for x in tree.iter(DUMP_INFO+'Metadata') if x.get('id') in pending}
        output[DUMP] = xml_metadata_references.replace_values(expected,tree,replace,attribute='configVersion')
    else:
        output[DUMP] = expected
    changes, removed = delta.verify(frozen[DUMP], output, root, intermediate, records, frozen.files,
                                    frozen.__getitem__, lambda key,_:prior[key], normalized=normalized,
                                    registrations=added)
    if removed:
        raise ValueError('Unexpected removal in direct projection')
    return changes, expected, pending


def project(row, config, binding, previous, *, indexed=None):
    """Decline unknown representations. Cache, Git and binding failures remain fatal."""
    base, index = previous
    root = binding['root_id']
    if base != row['prior']['repository_version'] or binding['removed_ids'] or not config.get('git_directory'):
        return None
    if (base != binding['base_version'] or row['prior']['number'] != binding['base_number']
            or row['number'] != binding['target_number']):
        raise ValueError('Extension delta versions differ from preview')
    basis = delta.baseline(row, config, binding)
    if not basis:
        return None
    frozen = Frozen(basis)
    frozen.fetch((CONFIG,DUMP))
    _, names, versions = designer_inventory(frozen[DUMP])
    old = {}
    for oid, _, body, streams in index.select(None):
        old[oid] = body
        old.update(streams)
    if old != versions:
        return None
    context = (nullcontext(indexed) if indexed is not None else
               ExtensionCache(config, binding).indexed_records(root, binding['archive_sha256'], number=row['number']))
    with context as indexed:
        if not indexed:
            return None
        rows, checked = indexed
        tokens = {k:v[0] for k,v in rows.items()}
        if not versions.keys() <= tokens.keys():
            return None
        prior = {}
        records = {}
        for key,token in tokens.items():
            if versions.get(key) == token:
                continue
            if key in versions:
                packed = index.payloads[versions[key]]
                if sha1(packed).hexdigest() != versions[key]:
                    raise InvalidSnapshot('Previous extension record differs from its stored version: '+key)
                prior[key] = native.inflate(packed)
            records[key] = checked(key)

        def read(key):
            if key in records:
                return records[key]
            try:
                return checked(key)
            except ValueError as exc:
                raise InvalidSnapshot(str(exc)) from exc

        try:
            changes, expected, pending = _project(root, binding['platform'], frozen, names, versions,
                                                  tokens, rows, prior, records, read)
        except InvalidSnapshot:
            raise
        except UNSUPPORTED:
            return None
    if pending:
        intermediate = changes.pop(DUMP)
        return delta.PendingForms(basis, changes, intermediate, expected, frozenset(pending))
    return delta.stage(basis, changes, set(), len(changes), 'sqlite_xml_delta')
