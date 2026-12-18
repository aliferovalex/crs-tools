"""Refresh verified stored participant names in ExchangePlan Content.xml."""
from xml.etree import ElementTree as ET

from crs_tools.metadata import native_resource_references
from crs_tools.changes.partial_exchange_content import MODES
from crs_tools.changes import xml_compare
from crs_tools.changes import xml_metadata_references


Q = '{'+xml_metadata_references.EXTERNAL+'}'


def definition(raw, path):
    xml_compare.file_document(path, raw)
    root = ET.fromstring(raw)
    modes = xml_compare.exchange_members(root)
    values = {row.text: row for row in root.findall(Q+'Item/'+Q+'Metadata')} if modes is not None else {}
    return root, modes or {}, values


def project_file(names, old_raw, new_raw, old_path, path, read):
    old_root, old_modes, old_values = definition(old_raw, old_path)
    candidates = {name: names.old[name][0] for name in old_modes.keys() & names.renamed.keys()
                  if not names.old[name][2] and old_modes[name] in MODES}
    if not candidates:
        return old_raw, new_raw
    native_modes = native_resource_references.exchange_plan_modes(read())
    new_root, new_modes, new_values = definition(new_raw, path)
    old_edits, new_edits = {}, {}
    for name, oid in candidates.items():
        if native_modes.get(oid) != MODES[old_modes[name]] or not (final := names.change(name, {oid})):
            continue
        if name in new_modes and final in new_modes:
            continue
        old_edits[old_values[name]] = final
        if name in new_values:
            new_edits[new_values[name]] = final
    return (xml_metadata_references.replace_values(old_raw, old_root, old_edits),
            xml_metadata_references.replace_values(new_raw, new_root, new_edits))
