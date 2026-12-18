"""Compact preparation for root text and closed groups of new members."""

from pathlib import PurePosixPath
from uuid import UUID

from crs_tools.metadata import native_identity
from crs_tools.repository import external_data
from crs_tools.repository import metadata_context
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import metadata_type_references
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_resource_references
from crs_tools.changes.native_owner_paths import child_paths, stored_path
from crs_tools.repository import repository_metadata
from crs_tools.changes import root_registration_edits
from crs_tools.changes import xml_metadata_references

from crs_tools.exports.configuration_export import Q


def _local_references(text, branches):
    refs, types = xml_metadata_references.read(text)
    for value, role in refs:
        if role == "IncludeInCommandCategoriesType" and value in native_resource_references.STANDARD_COMMAND_GROUP_IDS:
            continue
        if tuple(value.split(".", 2)[:2]) not in branches:
            return False
    return all(metadata_type_references.reference_name(value) in branches for value in types)


def _additions(plan):
    """Only UUID suffixes are new. Allow the untouched rest of the root template."""
    for row in (plan[key] for key in ("default_language", "default_roles") if key in plan):
        if not isinstance(row, dict) or row.keys() != {"before", "after"} or row["before"] != row["after"]:
            return None
    added = {}
    seen = set()
    for kind, row in plan["collections"].items():
        before, after = row["before"], row["after"]
        if after[:len(before)] != before or not seen.isdisjoint(after):
            return None
        seen.update(after)
        added.update((oid, kind) for oid in after[len(before):])
    edits = root_registration_edits.text_edits(plan.get("properties", {}))
    return added if added or edits else None


def _branches(added, documents):
    """Match every declaration to a root UUID or an explicit child registration."""
    pending = {}
    roots = set()
    identities = set()
    branches = set()
    for path, (_, root, _) in documents.items():
        if root.tag != Q + "MetaDataObject":
            continue
        if len(root) != 1:
            return None
        node = root[0]
        oid = native_identity.identifier(node.get("uuid", ""))
        kind = node.tag.removeprefix(Q)
        name = node.findtext(Q + "Properties/" + Q + "Name")
        if oid != node.get("uuid") or oid in identities or node.tag != Q + kind or not name or not name.isidentifier():
            return None
        identities.add(oid)
        if oid in added:
            if kind != added[oid] or path != stored_path("Configuration", "", kind, name):
                return None
            branches.add((kind, name))
            roots.add(path[:-4])
        else:
            pending[path] = (kind, name)
    if len(roots) != len(added):
        return None
    queue = [path + ".xml" for path in roots]
    while queue:
        path = queue.pop()
        for identity, (child, _) in child_paths(documents[path][1][0], path).items():
            if pending.pop(child, None) != identity:
                return None
            queue.append(child)
    if pending:
        return None
    return roots, branches, identities


def candidate(file, documents, files):
    """Return new UUIDs (empty for text alone), or None for full context."""
    try:
        added = _additions(root_registration_edits.decode_plan(file.read_bytes()))
        if added is None:
            return None
        matched = _branches(added, documents)
        if not matched:
            return None
        roots, branches, identities = matched
        for path in files:
            if path == file.name:
                continue
            parts = PurePosixPath(path).parts
            if len(parts) == 2 and path.endswith(".xml") and path[:-4] in roots:
                continue
            if len(parts) < 3 or "/".join(parts[:2]) not in roots:
                return None
        if not all(_local_references(text, branches) for text, _, _ in documents.values()):
            return None
        return identities
    except ValueError:
        # This is a read optimization. The normal route diagnoses invalid input.
        return None


def compact_inventory(sources, root):
    """Build wire descriptor fields from current, version-pinned descriptions."""
    snapshot = native.decode_storage(sources["snapshots"][0])
    index = external_data.VersionIndex(snapshot)
    _, docs, _, _ = next(external_data.iter_native(index, {root}, partial_externals=True))
    metadata = docs[0]
    if native.val(metadata[3]) != native.ZERO or native.val(metadata[2]) != metadata_identifiers.class_id("Configuration"):
        raise ValueError("Compact append requires a configuration root")
    if repository_metadata.revision(metadata) != "5":
        from crs_tools.changes.bootstrap_context import ContextRequired

        raise ContextRequired("A packed-version root requires the complete metadata context")
    a = native.atom
    objects = {}
    rows = {}
    children = {}
    descriptions = sources["inventory"]
    for oid in sorted(descriptions, key=lambda value: UUID(value).bytes_le):
        info = descriptions[oid]
        original, local = (repository_metadata.cached_version(info[field], packed=False) for field in ("original", "local"))
        row = dict(local=local, original=original, class_id=info["class_id"],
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
