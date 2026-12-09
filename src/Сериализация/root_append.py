"""Compact preparation context for appending a self-contained processor."""

import base64
from pathlib import PurePosixPath
from uuid import UUID

import external_data
import commit_artifacts
import metadata_context
import metadata_identifiers
import native_metadata as native
import repository_metadata
import xml_metadata_references

from configuration_export import Q


def candidate(file, documents, files):
    """Keep edits, reorders and external references on the complete context path."""
    plan = commit_artifacts.decode(file.read_bytes())
    if not isinstance(plan, dict) or set(plan) != {"schema", "collections"} or type(plan["schema"]) is not int or plan["schema"] != 1:
        return None
    collection = plan["collections"]
    if not isinstance(collection, dict) or set(collection) != {"DataProcessor"}:
        return None
    row = collection["DataProcessor"]
    if not isinstance(row, dict) or set(row) != {"before", "after"}:
        return None
    before, after = row["before"], row["after"]
    if not isinstance(before, list) or not isinstance(after, list) or after[:-1] != before or not after:
        return None
    if not all(isinstance(value, str) for value in after) or len(set(after)) != len(after):
        return None
    declarations = [root[0] for _, root, _ in documents if root.tag == Q + "MetaDataObject" and len(root) == 1]
    processors = [node for node in declarations if node.tag == Q + "DataProcessor"]
    if len(processors) != 1 or processors[0].get("uuid") != after[-1]:
        return None
    name = processors[0].findtext(Q + "Properties/" + Q + "Name")
    if not name or not name.isidentifier():
        return None
    path = PurePosixPath("DataProcessors") / name
    if not all(item == path.with_suffix(".xml").as_posix() or item == file.name
               or path in PurePosixPath(item).parents for item in files):
        return None
    if any(node.tag not in (Q + "DataProcessor", Q + "Form", Q + "Template") for node in declarations):
        return None
    branch = "DataProcessor." + name
    for text, _, _ in documents:
        refs, types = xml_metadata_references.read(text)
        if any(value != branch and not value.startswith(branch + ".") for value, _ in refs):
            return None
        if types - {"cfg:DataProcessorObject." + name}:
            return None
    return after[-1]


def compact_inventory(sources, root):
    """Build wire descriptor fields from current, version-pinned descriptions."""
    snapshot = native.decode_storage(sources["snapshots"][0])
    index = external_data.VersionIndex(snapshot)
    _, docs, _, _ = next(external_data.iter_native(index, {root}, partial_externals=True))
    metadata = docs[0]
    if (repository_metadata.revision(metadata) != "5" or native.val(metadata[3]) != native.ZERO
            or native.val(metadata[2]) != metadata_identifiers.class_id("Configuration")):
        raise ValueError("Compact append requires a revision-5 configuration root")
    a = native.atom
    objects = {}
    rows = {}
    children = {}
    descriptions = sources["inventory"]
    for oid in sorted(descriptions, key=lambda value: UUID(value).bytes_le):
        info = descriptions[oid]
        original, local = (UUID(bytes_le=bytes.fromhex(info[field])[:16]) for field in ("original", "local"))
        row = dict(local=str(local), original=str(original), class_id=info["class_id"],
                   parent_id=info["parent_id"], externals={})
        rows[oid] = row
        if oid == root:
            objects[oid] = docs
            row["externals"] = {name: native.val(value) for name, value in repository_metadata.stream_values(metadata[11])}
            continue
        header = [a(5), a(oid), a(info["class_id"]), a(info["parent_id"]), a(info["owner_id"]),
                  a(info["version"]), a(info["own_version"]), a(original), a(local), a(info["name"], True),
                  a(info["pos"]), [a(0)], [a(0)], [a(0)], [a(0)], a("", True), [a(0)]]
        objects[oid] = [header, [a(0)], [a(0)]]
        children.setdefault(info["parent_id"], {}).setdefault(info["class_id"], []).append(oid)
    if root not in objects or native.ZERO in children:
        raise ValueError("Invalid compact root descriptor inventory")
    for parent, groups in children.items():
        if parent == root:
            continue
        if parent not in objects:
            raise ValueError("Missing parent in compact descriptor inventory")
        for group in groups.values():
            group.sort(key=lambda oid: (descriptions[oid]["pos"], UUID(oid).bytes_le))
        # Native collections are grouped by their wire UUID, then by position.
        ordered = {class_id: groups[class_id] for class_id in sorted(groups, key=lambda value: UUID(value).bytes_le)}
        objects[parent][0][12] = metadata_context.children_row(ordered)
    return root, rows, objects
