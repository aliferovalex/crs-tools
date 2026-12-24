"""Native identity checks shared by isolated Designer and ibcmd conversions."""
import re
from crs_tools.changes import compiled_image, extension_image, extension_property_states
from crs_tools.changes import native_owner_paths
from crs_tools.compiler import platform_export
from crs_tools.exports import configuration_inventory, export_coverage, export_snapshot
from crs_tools.changes import extension_properties
from crs_tools.metadata import native_collections, native_configuration_reader
from crs_tools.formats import native_metadata


def verify_properties(props, name, image):
    if props is None or props.findtext('{*}Name') != name:
        raise ValueError('Platform returned another extension')
    mode = props.findtext('{*}ConfigurationExtensionCompatibilityMode', '')
    if extension_properties.compatibility_number(mode) != image.manifest.storage_format:
        raise ValueError('Platform XML disagrees with the extension compatibility mode')


def reference_scope(cache, binding, keys, platform, path):
    """Project only root registrations. All other decoded members must survive exactly."""
    root = binding.root_id
    raw = cache.reference_records(root, binding.sha256, keys)
    if raw is None:
        return None
    raw[root] = native_collections.project_members(
        raw[root], root, 'Configuration', platform, raw, include_extension=True)
    extension_image.write_compiler_scope(path, raw, root, platform)
    image = extension_image.read(path)
    if image.manifest.root_id != root or image.records.keys() != raw.keys():
        raise ValueError('Invalid indexed CFE scope')
    with extension_image.open_records(path, image) as records:
        if any(records[key] != value for key, value in raw.items()):
            raise ValueError('Indexed CFE scope changed native content')
    return image


def verify_references(image, proof, literals, records, files, platform, folder, tool, timeout, *, cache=None):
    """Re-export just the affected owners from the independent pinned native source."""
    if proof is None:
        raise ValueError('Unresolved reference without a bound CFE archive')
    binding, source = proof
    original = binding.image.records
    if binding.root_id != image.manifest.root_id or original.keys() != image.records.keys():
        raise ValueError('Unresolved reference outside the original CFE inventory')
    objects = {oid:dict(parent_id=row['parent_id'], definition=row) for oid,row in records.items()}
    names = set()
    for path, key in literals.items():
        owner = key.partition('.')[0]
        if original[key] != image.records[key] or original[owner] != image.records[owner]:
            raise ValueError('Unresolved reference in changed CFE record: '+path)
        name = native_owner_paths.stored_qualified_name(objects, binding.root_id, owner)
        if not name or not all(part.isidentifier() for part in name.split('.')):
            raise ValueError('Cannot select CFE reference owner: '+path)
        names.add(name)
    pinned, extension = extension_identity(source, platform)
    if pinned != binding.image:
        raise ValueError('CFE source changed before reference verification')
    def compare(candidate, target):
        target.mkdir()
        with platform_export.database(candidate, folder, tool, timeout, extension=extension) as config:
            config('reference', ('export','objects'), '--out='+str(target), *sorted(names))
        expected = configuration_inventory.index_files(target)
        return next((p for p in literals if p not in expected or files[p] != expected[p]), None)

    confirmed = False
    if cache is not None and image.records == original and image.manifest == pinned.manifest:
        candidate = folder/'reference.cfe'
        try:
            scope = reference_scope(cache, binding, literals.values(), platform, candidate)
            if scope is not None:
                mismatch = compare(candidate, folder/'scoped-reference')
                confirmed = mismatch is None and extension_image.stamp(candidate.stat()) == scope.stamp
        except ValueError:
            # A cache or projection failure cannot authorize a reference.
            # Use the independent, verified full source in a fresh database.
            pass
    if not confirmed:
        mismatch = compare(source, folder/'reference')
        if mismatch is not None:
            raise ValueError('Unresolved reference in platform export: '+mismatch)
    if extension_image.stamp(source.stat()) != pinned.stamp:
        raise ValueError('CFE source changed during reference verification')


def visible_records(image, native, records, files, platform):
    """Filter only the coverage view. Keep the entire saved archive under verification."""
    view = compiled_image.ImageEdits(native)
    for key in native:
        oid, dot, suffix = key.partition('.')
        if not dot or oid not in records:
            continue
        record = records[oid]
        if extension_property_states.inactive_stream(record, dot+suffix, files, native, platform):
            if record['kind'] != 'Template' and not export_coverage._module(native[key]):
                continue
            view.discard(key)
    if view.removed:
        export_snapshot.check_versions(export_snapshot.version_map(files),
            {key:value.hex() for key,value in image.manifest.entries.items()},
            error='Inactive CFE stream inventory differs from the native archive')
    return view


def verify_extension(source, image, saved):
    """Platform may recompress members. It must preserve every decoded record."""
    after = extension_image.read(saved)
    if (after.manifest.root_id != image.manifest.root_id
            or after.manifest.storage_format != image.manifest.storage_format
            or after.records.keys() != image.records.keys()):
        raise ValueError('Platform changed extension identity or record set')
    changed = [key for key, digest in image.records.items() if after.records[key] != digest]
    if changed:
        with extension_image.open_records(source, image) as left, extension_image.open_records(saved, after) as right:
            if any(left[key] != right[key] for key in changed):
                raise ValueError('Platform changed native record contents')
    return dict(records=len(image.records), recompressed=len(changed))


def extension_identity(source, platform):
    image = extension_image.read(source)
    root = image.manifest.root_id
    with extension_image.open_records(source, image) as records:
        docs = extension_image.validate_root(records[root], root)
        common = native_configuration_reader.structural_common_properties(
            docs, root, platform, include_extension=True)
        name = native_metadata.val(common[2])
    if not re.fullmatch(r'[^\W\d]\w*', name):
        raise ValueError('Invalid native extension name')
    return image, name
