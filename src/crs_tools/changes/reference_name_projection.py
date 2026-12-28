"""Use the same XML projection for CF caches and addressed snapshots."""
from collections import ChainMap

from crs_tools.changes import command_name_projection
from crs_tools.changes import declaration_name_projection
from crs_tools.changes import named_resource_projection
from crs_tools.changes import partial_home_page
from crs_tools.changes import role_name_projection
from crs_tools.changes import standalone_exchange
from crs_tools.changes import subprocess_name_projection
from crs_tools.changes import type_name_projection
from crs_tools.changes import value_name_projection
from crs_tools.changes import xml_compare


def resource(name):
    return (xml_compare.is_role_rights_file(name) or command_name_projection.accepts(name)
            or named_resource_projection.accepts(name)
            or name == partial_home_page.PATH
            or name == standalone_exchange.PATH
            or subprocess_name_projection.resource_codec(name) is not None)


def accepts(name):
    return name == standalone_exchange.PATH or (name != 'ConfigDumpInfo.xml' and xml_compare.xml_source_file(name))


def project_complete(before, bindings, source, target, baseline_files, target_files, operations, platform):
    comparison, files = subprocess_name_projection.project(before, bindings, source, target, baseline_files, target_files)
    names = role_name_projection.complete_names(source, target, operations, before.__getitem__, platform)
    if names and names.renamed:
        rights_comparison, rights = role_name_projection.project(
            names, before, bindings, source, target, baseline_files, target_files)
        declaration_comparison, declarations = declaration_name_projection.project(
            names, before, source, target, baseline_files, target_files, platform)
        command_comparison, commands = command_name_projection.project_complete(
            names, before, bindings, source, target, baseline_files, target_files)
        resource_comparison, resources = named_resource_projection.project_complete(
            names, before, bindings, source, target, baseline_files, target_files)
        standalone_comparison, standalone = standalone_exchange.project_complete_names(
            names, before, bindings, baseline_files, target_files)
        homepage_comparison, homepage = partial_home_page.project_complete_names(
            names, before, bindings, baseline_files, target_files)
        comparison.update(rights_comparison | declaration_comparison | command_comparison
                          | resource_comparison | standalone_comparison | homepage_comparison)
        files.update(rights | declarations | commands | resources | standalone | homepage)
    type_comparison, types = type_name_projection.project(before, bindings, source, target,
        ChainMap(comparison, baseline_files), ChainMap(files, target_files), operations, platform)
    comparison.update(type_comparison)
    files.update(types)
    value_comparison, values = value_name_projection.project_complete(before, bindings, source, target,
        ChainMap(comparison, baseline_files), ChainMap(files, target_files), platform)
    return comparison | value_comparison, files | values


def project_covered(data, target, frozen, expected, originals, read, platform, *, incoming=False):
    result = subprocess_name_projection.project_covered(data, target, frozen, originals, read)
    if any(resource(path) or declaration_name_projection.accepts(path) for path in originals):
        names = role_name_projection.covered_names(data, target, frozen, expected, read, platform)
        if names and names.renamed:
            result.update(role_name_projection.project_covered(names, data, target, frozen, originals, read))
            result.update(declaration_name_projection.project_covered(names, data, target, frozen, originals, read, platform))
            result.update(command_name_projection.project_covered(names, data, target, frozen, originals, read))
            result.update(named_resource_projection.project_covered(names, data, target, frozen, originals, read))
            result.update(standalone_exchange.project_covered_names(names, data, target, frozen, originals, read))
            result.update(partial_home_page.project_covered_names(names, data, target, frozen, originals, read))
    result.update(type_name_projection.project_covered(data, target, frozen,
        ChainMap(result, expected), ChainMap(result, originals), read, platform, incoming=incoming))
    result.update(value_name_projection.project_covered(data, target, frozen,
        ChainMap(result, expected), ChainMap(result, originals), read, platform))
    return result


def project_partial(data, target, frozen, source, expected, originals, platform):
    if not originals:
        return {}
    from crs_tools.formats import cf_records

    with cf_records.open_cf_records(source, file_backed=True) as read:
        return project_covered(data, target, frozen, expected, originals, lambda key: read(key)[1], platform)
