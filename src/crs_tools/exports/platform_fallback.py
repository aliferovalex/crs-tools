"""Repeat only refused, non-indexed exports in a new local file database."""
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from crs_tools.compiler import platform_export
from crs_tools.compiler.compiler_report import CompilationRejected, storage_inventory
from crs_tools.exports import configuration_inventory, export_coverage
from crs_tools.exports.export_snapshot import verify_complete_versions
from crs_tools.formats import cf_records
from crs_tools.repository import cf_versions
from crs_tools.runtime import resource_limits as limits


def _reason(error, source, output, keys):
    report = error.report
    if (not isinstance(report, dict) or report.get('ok') is not False
            or error.codes not in ({'entry_export_failed'}, {'opaque_export_refused'})):
        raise error
    reason, = error.codes
    rows, _ = storage_inventory(report, source, output, keys, refused_opaque=reason=='opaque_export_refused')
    statuses = {'failed'} if reason=='entry_export_failed' else {'opaque'}
    diagnostics = report['errors'] + [r for k,r in rows.items()
                                      if r['disposition'] in statuses and k not in cf_versions.SERVICE]
    for row in diagnostics:
        message = row.get('message')
        if not isinstance(message, str) or not message.strip() or re.search(
                r'os error|permission denied|access denied|timed? out|I/O error|checksum|hash mismatch|corrupt|'
                r'disk full|no space|invalid (?:uuid|identity)|version mismatch|out of memory|failed to write',
                message, re.I):
            raise error
    if reason == 'entry_export_failed':
        for row in rows.values():
            if row['disposition']=='failed' and not re.search(
                    r'unsupported|not supported|unrecognized|no (?:legacy )?.*decoder|cannot (?:decode|export)|'
                    r'failed to (?:extract|render)|unknown (?:property|format|metadata)', row['message'], re.I):
                raise error
    elif not any(r['disposition']=='opaque' and key not in cf_versions.SERVICE for key,r in rows.items()):
        raise error
    return reason


def _ownership(keys, files, records, root, expected_root, image, *, reference=None):
    if (root['id'] != expected_root or set(records) != {k for k in keys if '.' not in k}
            or 'ConfigDumpInfo.xml' not in files):
        raise ValueError('Platform export has incomplete or foreign declarations')
    bindings = export_coverage.require_complete_export(image, records, files)
    owners = {r['path']:k for k,r in records.items()}
    if (owners.keys() & bindings.keys() or not set(bindings.values()) <= keys
            or owners.keys() | bindings.keys() != set(files)-{'ConfigDumpInfo.xml'}):
        raise ValueError('Cannot prove exact platform export ownership')
    outputs = {k:[] for k in keys}
    literals = {}
    for path, key in {**owners, **bindings}.items():
        if path.endswith('.xml') and re.search(rb'\b0:[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b', files[path]):
            if reference is None:
                raise ValueError('Unresolved reference in platform export: '+path)
            literals[path] = key
        outputs[key].append(path)
    if literals:
        reference(literals)
    return outputs, bindings


def _publish(stage, output):
    # Both locations are private scratch directories of this conversion.
    if output.is_symlink() or output.resolve() != output.absolute():
        raise ValueError('Unsafe platform output directory')
    if output.exists():
        output.rename(stage.parent/'rejected')
    stage.rename(output)


def configuration(driver, source, output, state, *, partial=False, fragment=False):
    """Retain the original report on success. Never infer ownership from failed outputs."""
    tool = platform_export.fallback_tool()
    kwargs = {'allow_partial':True} if partial else {}
    if not tool:
        return driver.export_configuration(source, output, state['platform'], **kwargs)
    if output.exists() or output.is_symlink():
        raise ValueError('Expected a new CF export directory')
    try:
        report = driver.export_configuration(source, output, state['platform'], **kwargs)
        if report.get('ok') is not False:
            return report
        raise CompilationRejected.from_report(report)
    except CompilationRejected as error:
        return _retry_cf(driver, source, output, state, error, partial, fragment)


def _retry_cf(driver, source, output, state, error, partial, fragment):
    keys = set(state['objects'])
    for obj in state['objects'].values():
        keys.update(obj['externals'])
    reason = _reason(error, source, output, keys | cf_versions.SERVICE)
    tool = platform_export.executable_path(platform_export.fallback_tool())
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp)/'xml'
        if limits.file_digest(source) != state['cf_sha256']:
            raise ValueError('CF changed before platform export')
        candidate = source
        if fragment:
            from crs_tools.exports.cf_projection import scoped_members
            image = cf_records.read_cf(source)
            candidate = Path(temp)/'selection.cf'
            members = scoped_members(image, state['platform'], root=state['root_id'])
            cf_records.write_cf(candidate, members)
        platform_export.export(candidate, stage, tool, driver.timeout_seconds or 240)
        if partial:
            _, files, records, root = configuration_inventory.inventory(stage, file_backed=True)
            with cf_records.open_compiler_image(source) as original:
                outputs, bindings = _ownership(keys, files, records, root, state['root_id'], original)
            verify_complete_versions(files, state, bindings, error='Platform export versions differ')
        if limits.file_digest(source) != state['cf_sha256']:
            raise ValueError('CF changed during platform export')
        _publish(stage, output)
    platform_export.converted('cf.export', reason)
    if not partial:
        return None
    return PlatformCoverage(outputs, len(files), reason, platform_export.tool_name(tool))


def scoped_configuration(driver, source, output, platform, members, error):
    """Only use a self-contained fragment with its original record stamps."""
    versions = cf_versions.versions(members['versions'])
    root = str(cf_records.root_identity(members['root']))
    records = {k:dict(local=versions[k], externals={}) for k in members.keys()-cf_versions.SERVICE if '.' not in k}
    for key in members:
        owner, sep, _ = key.partition('.')
        if sep:
            if owner not in records:
                raise ValueError('Scoped record has no owner')
            records[owner]['externals'][key] = versions[key]
    with cf_records.open_compiler_image(source) as image:
        if set(image)!=set(members) or any(image[k]!=v for k,v in members.items()):
            raise ValueError('Scoped CF changed during primary export')
    state = dict(platform=platform, root_id=root, objects=records, cf_sha256=limits.file_digest(source))
    result = _retry_cf(driver, source, output, state, error, True, True)
    return _bindings(result.outputs, result.count, result.reason, tool=result.tool)


class PlatformCoverage:
    """Independent file ownership, deliberately not an ibcmd-rs JSON report."""
    def __init__(self, outputs, count, reason, tool):
        self.tool = tool
        self.outputs = outputs
        self.count = count
        self.reason = reason

    def inventory(self, expected):
        if self.outputs.keys() != expected - cf_versions.SERVICE:
            raise ValueError('Platform coverage differs from the native CF')
        entries = {k:dict(disposition='supported' if k in self.outputs else 'opaque',
                          outputs=self.outputs.get(k, [])) for k in expected}
        return entries, dict(supported=len(self.outputs), opaque=len(cf_versions.SERVICE), failed=0)


def extension(driver, source, output, platform, error):
    """Prove file bindings from the CFE itself, including streams outside the edit."""
    from crs_tools.exports import platform_extension
    image, name = platform_extension.extension_identity(source, platform)
    keys = set(image.records)
    reason = _reason(error, source, output, keys | {'configinfo'})
    digest = limits.file_digest(source)
    with TemporaryDirectory(dir=output.parent) as temp:
        stage, saved = Path(temp)/'xml', Path(temp)/'saved.cfe'
        tool = platform_export.executable_path(platform_export.fallback_tool())
        platform_export.export(source, stage, tool, driver.timeout_seconds or 240,
                               extension=name, saved=saved)
        if limits.file_digest(source) != digest:
            raise ValueError('CFE changed during platform export')
        platform_extension.verify_extension(source, image, saved)
        _, files, records, root = configuration_inventory.inventory(stage, file_backed=True)
        platform_extension.verify_properties(root['node'].find('{*}Properties'), name, image)
        from crs_tools.changes import extension_image
        def verify(literals):
            platform_extension.verify_references(image, driver.extension_reference, literals, records,
                                                 files, platform, Path(temp), tool, driver.timeout_seconds or 240,
                                                 cache=getattr(driver, 'extension_cache', None))
        with extension_image.open_records(source, image) as native:
            visible = platform_extension.visible_records(image, native, records, files, platform)
            outputs, _ = _ownership(keys, files, records, root, image.manifest.root_id, visible, reference=verify)
        _publish(stage, output)
    platform_export.converted('cfe.export', reason)
    return _bindings(outputs, len(files), reason, tool=platform_export.tool_name(tool), inactive=visible.removed)


def _bindings(outputs, count, reason, *, tool, inactive=()):
    entries = [dict(logical_key=k, outputs=v, disposition='inactive' if k in inactive else 'supported')
               for k,v in outputs.items()]
    return dict(tool=tool, reason=reason, export=dict(files_written=count, storage=dict(entries=entries)))
