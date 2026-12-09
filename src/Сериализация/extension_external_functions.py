"""Use the common external function compiler with a CFE container."""

import bootstrap_context
import extension_image
from extension_lifecycle import is_own
import external_function_compile
import native_collections


def project(files, inventory):
    declarations = {}
    projected = files
    for oid, row in inventory.items():
        if row['kind'] != external_function_compile.KIND or not is_own(row):
            continue
        path = row['path']
        raw = files[path]
        members, _ = bootstrap_context.external_function_declarations(raw, oid)
        if not members:
            continue
        if projected is files:
            projected = files.select(files.keys())
        projected[path] = bootstrap_context.without_external_functions(raw)
        declarations[oid] = dict(raw=raw, members=members)
    return projected, declarations


def install(compiler, platform, source, before, compiled, image, inventory, declarations):
    root = before.manifest.root_id
    with extension_image.open_records(source, before) as original:
        blocks = external_function_compile.compile_declarations(
            compiler, platform, root, lambda oid: original[oid], declarations, lambda: inventory,
            include_extension=True)
    replacements = {}
    with extension_image.open_records(compiled, image) as records:
        for oid, block in blocks.items():
            replacements[oid], _ = native_collections.install_external_functions(
                records[oid], oid, declarations[oid]['members'], block)
    output = compiled.with_name(compiled.stem+'-functions.cfe')
    return output, extension_image.restore_packed(
        compiled, image, compiled, image, set(), output, replacements=replacements)
