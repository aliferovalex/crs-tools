"""Confirm addressed CF exports using native values and the pinned predecessor."""
from xml.etree import ElementTree as ET

from crs_tools.changes import partial_form_files, xml_compare
from crs_tools.exports import export_coverage as coverage, historical_controls
from crs_tools.formats import module_stream, native_metadata as native
from crs_tools.metadata import native_asset_owners, native_streams
from crs_tools.metadata.forms import native_form_reader
from crs_tools.storage.frozen_inputs import frozen_bytes
from crs_tools.workspace import historical_xml


CODECS = frozenset(('Module', 'Help', 'Picture', 'RawBinary', 'Template', 'ManagedForm'))
TEMPLATES = frozenset(('TextDocument', 'BinaryData', 'HTMLDocument'))


def _layout(old, new, original, controls):
    """Explain all bytes except the separately checked BSL slot."""
    if old == new:
        return original, old
    try:
        prior = native_form_reader.bundle(old)[2]
        current = native_form_reader.bundle(new)[2]
        text = new.decode('utf-8-sig')
        restored = native.splice(new, text, [(current.start, current.end,
                                             old.decode('utf-8-sig')[prior.start:prior.end])])
        if restored == old:
            partial_form_files.verify_module_only(old, new, 'Module.bsl', native.val(current).encode())
            return original, old
    except (ValueError, TypeError, IndexError):
        return None
    for project in (historical_xml.group_titles, historical_xml.form, historical_xml.form_properties):
        try:
            expected = project(old, restored, original)
        except (ValueError, TypeError, IndexError, AttributeError, ET.ParseError):
            continue
        if expected is not None:
            return expected, old
    if controls:
        try:
            expected = historical_controls.project(old, restored, original)
            return expected, historical_controls.settings_before(old,new)
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, ET.ParseError):
            return None
    return None


def form_layout(old, new, original, *, controls=False):
    proof = _layout(old,new,original,controls)
    return proof[0] if proof else None


def _equal(path, expected, actual):
    if not xml_compare.file_equal(path, expected, actual, document_form_defaults=False):
        raise ValueError('Addressed content differs from independent proof: '+path)


def _form(record, key, path, old, new, before, files):
    rule = native_streams.routes(record['kind'])[key[key.index('.'):]]
    module = path.removesuffix('.xml')+'/Module.bsl'
    for raw, group in ((old, before), (new, files)):
        coverage.verify_compound_outputs(record, rule, raw, group)
        if bool(coverage._form_module(raw)) != (module in group):
            raise ValueError('Unverified form module membership: '+path)
    controls = record['kind']=='Form' and path.startswith('DataProcessors/')
    proof = _layout(old, new, before[path], controls)
    if not proof:
        return False
    expected, verified = proof
    _equal(path, expected, files[path])
    if expected != before[path]:
        # A title or conditional edit must preserve service fields and dependencies.
        route = dict(path=path, module=module, kind=record['kind'])
        if partial_form_files.verify_layout_change(verified, new, route, before[path], expected,
                                                   files.get(module, b'')):
            raise ValueError('Unverified references in historical form: '+path)
    return True


def check_membership(changes, paths, declarations, previous, image, target, index, before):
    """Only a native module transition explains a new or removed form module here.

    The paired exporter still owns the change of inventory and deletion proof.
    """
    for path in changes:
        if not path.endswith(native_streams.FORM_MODULE_SUFFIX):
            if path in index:
                raise ValueError('Unexpected addressed output: '+path)
            continue
        layout = path.removesuffix('/Module.bsl')+'.xml'
        key = paths.get(layout)
        if not key or layout not in index:
            raise ValueError('Missing layout for form module: '+path)
        group = {p:frozen_bytes(target, p, index[p]) for p in (layout,path) if p in index}
        prior = {p:before[p] for p in (layout,path) if p in before}
        _form(declarations[key.partition('.')[0]], key, layout, previous[key], image[key], prior, group)


def _binary(raw):
    # BinaryData stores one encoded payload, unlike the direct XDTO stream.
    try:
        version, payload = coverage._group(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(version, native.Atom) or version.quoted or native.val(version) != '1':
        return None
    return coverage.help_payload(payload)


def verify(records, bindings, image, previous, before, files, *, check_schema=None):
    """False means unsupported. A contradiction is always an exception."""
    routes = native_asset_owners.routes(records)
    supported = True
    for key in set(bindings.values()):
        route = routes[key]
        path, codec = route['path'], route['codec']
        record = records[route['owner_id']]
        old, new = previous.get(key), image[key]
        if old is None and (previous or codec != 'Module'):
            raise ValueError('Missing predecessor record: '+key)
        prior = {p:v for p,v in before.items() if native_asset_owners.matches(route, p)}
        group = {p:files[p] for p,k in bindings.items() if k == key}
        if codec == 'ManagedForm':
            if not _form(record, key, path, old, new, prior, group):
                supported = False
        elif codec == 'Module':
            text = coverage._module(new)
            if text is None:
                supported = False
                continue
            _equal(path, text.encode(), group[path])
            if old is not None:
                original = coverage._module(old)
                if original is None:
                    supported = False
                    continue
                _equal(path, original.encode(), prior[path])
                module_stream.verify_companions(old, new)
        elif codec == 'Template':
            kind = route['template_type']
            if kind == 'DataCompositionSchema':
                if not check_schema or not check_schema(record, route, key, new, files):
                    supported = False
            elif kind not in TEMPLATES:
                supported = False
            elif kind in ('TextDocument','BinaryData'):
                for raw, outputs in ((old, prior), (new, group)):
                    expected = _binary(raw) if kind == 'BinaryData' else raw
                    if expected is None:
                        supported = False
                    else:
                        _equal(path, expected, outputs[path])
        elif codec not in ('Predefined', 'Help', 'Picture', 'RawBinary'):
            supported = False
        if codec in ('Help','Picture','RawBinary') or route.get('template_type') == 'HTMLDocument':
            # The target already passed exact_streams. Check the original group too.
            actual = coverage.require_complete_export({key:old}, records, prior, exact_streams={key})
            if actual.keys() != prior.keys():
                raise ValueError('Unverified predecessor files: '+path)
            if codec == 'Help' or route.get('template_type') == 'HTMLDocument':
                # With stable membership the page index must remain identical.
                _equal(path, prior[path], group[path])
    return supported
