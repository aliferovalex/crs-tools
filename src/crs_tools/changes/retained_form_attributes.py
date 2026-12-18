"""Compile a full managed attribute table and retain the original native UI."""
from crs_tools.formats.native_metadata import splice
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.formats import cf_records
from crs_tools.exports.export_snapshot import write_bootstrap_source
from crs_tools.metadata.forms import native_form_reader as forms
from crs_tools.formats import native_metadata as native
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces
from crs_tools.metadata.native_streams import FORM_MODULE_SUFFIX

Q = forms.Q
ATTRIBUTES = Q + 'Attributes'


def split_layout(document):
    sections = [node for node, _ in document[3] if node[0] == ATTRIBUTES]
    children = [entry for entry in document[3] if entry[0][0] != ATTRIBUTES]
    if document[0] != Q + 'Form' or len(sections) != 1:
        return None, None
    return (document[:3], children), sections[0]


def xml_attributes(section):
    result = {}
    names = set()
    for node, _ in section[3]:
        identity, name = node[1].get('id', ''), node[1].get('name')
        if (node[0] != Q + 'Attribute' or not identity.isascii() or not identity.isdecimal()
                or not name or identity in result or name in names):
            raise ValueError('Invalid or ambiguous managed form attribute identity')
        result[identity] = node
        names.add(name)
    return result


def projection(path, source, target):
    """Allow a projection only when comparison retains the whole visual layout."""
    original, old = split_layout(xml_compare.file_document(path, source))
    desired, new = split_layout(xml_compare.file_document(path, target))
    if original is None or original != desired or old == new:
        return None
    text = target.decode('utf-8-sig')
    root, scopes = xml_namespaces.parse(text)
    visual = root.findall(Q + 'ChildItems')
    if len(visual) != 1 or not len(visual[0]) or (visual[0].tail or '').strip():
        return None
    root.remove(visual[0])
    return xml_namespaces.render(root, text, scopes).encode('utf-8'), xml_attributes(old), xml_attributes(new)


def native_attributes(form, expected):
    result = {}
    for entry in forms.attribute_entries(form):
        identity = entry[1]
        if not isinstance(identity, list) or len(identity) != 1 or not isinstance(identity[0], native.Atom):
            raise ValueError('Unrecognized native managed form attribute ID')
        key = native.val(identity[0])
        if key in result:
            raise ValueError('Duplicate native managed form attribute ID')
        result[key] = entry
    if (result.keys() != expected.keys()
            or any(native.val(entry[3]) != expected[key][1]['name'] for key, entry in result.items())):
        raise ValueError('Native managed form attributes differ from whole XML identities')
    return result


def retain_layout(source, compiled, path, original, target, module):
    """Copy the measured compiler slots and recheck all other native fields."""
    before, after = forms.bundle(source), forms.bundle(compiled)
    original_rows = native_attributes(before, original)
    target_rows = native_attributes(after, target)
    if len(before) != len(after) or native.val(before[0]) != native.val(after[0]):
        raise ValueError('Attribute projection changed the managed form format: ' + path)
    for identity in original.keys() & target.keys():
        if original[identity] == target[identity] and native.render(original_rows[identity]) != native.render(target_rows[identity]):
            raise ValueError('Attribute projection changed an unchanged native attribute: ' + path)
    module_path = path.removesuffix('/Ext/Form.xml') + FORM_MODULE_SUFFIX
    if module is not None and not xml_compare.file_equal(module_path, module, native.val(after[2]).encode('utf-8')):
        raise ValueError('Attribute projection changed the requested BSL: ' + module_path)
    slots = {3}
    if module is not None and not xml_compare.file_equal(module_path, module, native.val(before[2]).encode('utf-8')):
        slots.add(2)
    compiler_text = compiled.decode('utf-8-sig')
    edits = [(before[i].start, before[i].end, compiler_text[after[i].start:after[i].end]) for i in slots]
    result = splice(source, source.decode('utf-8-sig'), edits)
    verified = forms.bundle(result)
    if [native.render(value) for value in verified] != [
            native.render(after[i] if i in slots else value) for i, value in enumerate(before)]:
        raise ValueError('Attribute projection changed retained form fields: ' + path)
    return result


def bootstrap(compiler, work, output, *, platform, data, frozen, files, paths, bindings, read_original):
    """Attempt the same bootstrap with projected existing forms after rejection."""
    candidates = {}
    for path in sorted(paths & data['files'].keys() & files.keys() & bindings.keys()):
        key = bindings[path]
        entry = data['entries'].get(key, {})
        owner = entry.get('owner_id')
        definition = data['objects'].get(owner, {}).get('definition')
        source_file = data['files'][path]
        if (definition is None or definition['kind'] not in ('Form', 'CommonForm')
                or definition['path'].removesuffix('.xml') + '/Ext/Form.xml' != path
                or source_file['owner_ids'] != [owner] or key != owner + '.0'
                or entry.get('status') != 'supported' or path not in entry['outputs']):
            continue
        old = frozen_bytes(frozen, path, source_file)
        candidate = projection(path, old, files[path])
        if candidate is not None:
            candidates[key] = (path, *candidate)
    if not candidates:
        return False

    inputs = dict(files)
    inputs.update({path: raw for path, raw, _, _ in candidates.values()})
    directory = work / 'attribute-projection-source'
    compiled = work / 'attribute-projection.cf'
    write_bootstrap_source(directory, inputs, form_paths=paths)
    compiler.execute('cf', 'bootstrap', directory, compiled, '--platform', platform, '--base-free')
    records = cf_records.read_records(compiled, candidates)
    originals = read_original(candidates)
    updates = {}
    for key, (path, _, before, after) in candidates.items():
        module = files.get(path.removesuffix('/Ext/Form.xml') + FORM_MODULE_SUFFIX)
        updates[key] = retain_layout(originals[key], records[key], path, before, after, module)
    cf_records.replace_records(compiled, output, updates, file_backed=True)
    return True
