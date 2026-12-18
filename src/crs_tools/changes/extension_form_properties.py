"""Bind measured managed-form properties to CFE records during preparation."""

from crs_tools.changes import extension_image
from crs_tools.changes import form_layout_properties as properties
from crs_tools.exports.managed_form_export import LAYOUT_PATH, managed_layout_paths


def project(files, paths):
    projected = files.select(files.keys())
    for path in paths & files.keys():
        raw = files[path]
        explicit = properties.explicit_properties(raw)
        if explicit:
            projected[path] = properties.edit_properties(raw,dict.fromkeys(explicit))
    return projected


def plan(source, image, target):
    edits = {}
    paths = set()
    with extension_image.open_records(source,image) as records:
        for path in target:
            if not path.endswith(LAYOUT_PATH):
                continue
            declaration = path.removesuffix(LAYOUT_PATH)+'.xml'
            key = properties.declaration_stream(target[declaration])
            raw = target[path]
            try:
                previous = properties.native_properties(records[key]) if key in records else {}
            except properties.UnknownNativeValue:
                previous = {}
            if not previous and not any(name.encode() in raw for name in (
                    properties.TITLE,properties.REQUIRED,properties.COLLAPSED_ITEM)):
                continue
            values = properties.explicit_properties(raw)
            if previous.keys()-values.keys():
                owners = properties.xml_owners(properties.parse(raw))
                values.update({slot:None for slot in previous.keys()-values.keys() if slot[0] in owners})
            if values:
                if key in edits:
                    raise ValueError('Multiple CFE layouts target the same native form record: '+key)
                edits[key] = values
                paths.add(path)
    return edits,paths


def restore_export(source, files, report):
    rows = {row['logical_key']:row for row in report['export']['storage']['entries']}
    layouts = managed_layout_paths(rows,files.base)
    if not layouts:
        return {}
    image = extension_image.read(source)
    restored = {}
    with extension_image.open_records(source,image) as records:
        for key,path in layouts.items():
            if path not in files:
                continue
            raw = records[key]
            try:
                if not properties.has_explicit_native(raw):
                    continue
            except properties.UnknownNativeValue:
                continue
            xml = files[path]
            updated = properties.restore_xml(xml,properties.parse(xml),raw)
            if updated != xml:
                restored[path] = updated
    return restored


def patch_candidate(candidate, image, edits, output):
    updates = {}
    with extension_image.open_records(candidate,image) as records:
        for key,values in edits.items():
            raw = records[key]
            patched = properties.apply_xml(raw,values)
            if patched != raw:
                updates[key] = patched
    if not updates:
        return image
    patched = extension_image.restore_packed(candidate,image,candidate,image,set(),output,replacements=updates)
    output.replace(candidate)
    return patched
