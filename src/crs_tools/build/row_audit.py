"""Compile an isolated XML selection and verify its complete Config row manifest."""
import re
import zlib
from pathlib import Path
from xml.etree import ElementTree as ET

from crs_tools.compiler import export_xml
from crs_tools.exports.export_snapshot import write_bootstrap_source
from crs_tools.formats import native_metadata as native, xml_namespaces
from crs_tools.repository import cf_versions
from crs_tools.runtime import resource_limits as limits

_Q = export_xml.Q


def parse(text):
    if '<!DOCTYPE' in text.upper():
        raise ValueError('Unsafe XML declaration')
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError('Malformed direct XML input') from exc


def restricted_root(raw, root_id, definitions):
    """Limit the compiler context only. Never take the generated root as an edit."""
    text = raw.decode('utf-8-sig')
    doc = parse(text)
    if doc.tag != _Q+'MetaDataObject' or len(doc) != 1 or doc[0].get('uuid') != root_id:
        raise ValueError('Configuration differs from direct XML root')
    config = doc[0]
    children = config.find(_Q+'ChildObjects')
    if (config.tag != _Q+'Configuration' or children is None
            or config.find(_Q+'Properties/'+_Q+'ConfigurationExtensionPurpose') is not None):
        raise ValueError('Expected configuration registration')
    wanted = {(_Q+d['kind'],d['name']) for d in definitions}
    registered = [n for n in children if (n.tag,n.text) in wanted]
    if (len(wanted) != len(definitions) or len(registered) != len(wanted)
            or {(n.tag,n.text) for n in registered} != wanted):
        raise ValueError('Missing or ambiguous XML registration')
    children[:] = registered
    for name in ('DefaultLanguage', 'DefaultRoles', 'ReportsVariantsStorage', 'DefaultReportForm',
                 'DefaultReportVariantForm', 'DefaultReportSettingsForm'):
        prop = config.find(_Q+'Properties/'+_Q+name)
        if prop is not None:
            prop.clear()
    return xml_namespaces.render(doc, text).encode('utf-8-sig')


def read_row(folder, report, key, *, family=None):
    manifest = export_xml.read(folder/'rows.tsv').splitlines()
    if (report.get('failures') != 0 or report.get('failure_reasons') != {} or not manifest
            or Path(report.get('root') or '') != folder/'input'
            or Path(report.get('rows') or '') != folder/'stored'
            or manifest[0] != 'file_name\tfamily\tbytes\tblob_sha256\tplain_sha256'
            or report.get('produced_rows') != len(manifest)-1):
        raise ValueError('Incomplete direct XML compilation')
    rows = folder/'native'
    expected = set()
    selected = None
    budget = limits.ContextBudget(folder)
    total = 0
    for line in manifest[1:]:
        name, actual_family, size, packed_hash, plain_hash = line.split('\t')
        path = rows/(name+'__part0.bin')
        if (not re.fullmatch('[a-z0-9._-]+', name) or path in expected
                or path.is_symlink() or not path.is_file() or path.stat().st_size != int(size)):
            raise ValueError('Invalid direct XML row: '+name)
        expected.add(path)
        budget.require(total+int(size), len(expected))
        packed = path.read_bytes()
        try:
            plain = native.inflate(packed)
        except zlib.error as exc:
            raise ValueError('Invalid compressed XML row: '+name) from exc
        total += len(plain)
        budget.require(total)
        if cf_versions.digest(packed) != packed_hash.lower() or cf_versions.digest(plain) != plain_hash.lower():
            raise ValueError('Direct XML row checksum mismatch: '+name)
        if name == key:
            if family is not None and actual_family != family:
                raise ValueError('Unexpected compiled row family: '+name)
            selected = plain
    if not selected or expected != set(rows.iterdir()):
        raise ValueError('Unverified direct XML row inventory')
    return selected


def compile_row(driver, work, inputs, key, platform, *, prior=None, family=None):
    write_bootstrap_source(work/'input', inputs)
    stored = work/'stored'
    stored.mkdir()
    if prior is not None:
        (stored/(key+'__part0.bin')).write_bytes(native.compress(prior))
    report = driver.execute('audit-empty-stage', work/'input', stored, '--platform', platform,
                            '--rows-out', work/'native', '--manifest', work/'rows.tsv',
                            '--output', work/'result.json', '--no-prompt')
    return read_row(work, report, key, family=family)
