"""Verify whole predefined accounts with the platform's zero-subkonto representation."""

from pathlib import Path
import tempfile
from uuid import uuid4
from xml.etree import ElementTree as ET

from crs_tools.changes.bootstrap_ancestors import root_context_inputs

from crs_tools.metadata import compiled_graph, native_identity
from crs_tools.formats.xml_qnames import MD as Q
from crs_tools.metadata import metadata_structure
from crs_tools.formats.native_metadata import splice
from crs_tools.metadata import metadata_identifiers as identifiers
from crs_tools.exports import module_asset_export
from crs_tools.exports import export_files
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_profiles
from crs_tools.metadata import native_predefined_reader as predefined
from crs_tools.runtime import platform_profiles
from crs_tools.repository import cf_versions
from crs_tools.runtime import resource_limits as limits
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces


KIND = 'ChartOfAccounts'
DONOR_KIND = 'ChartOfCharacteristicType'
SUFFIX = predefined.FAMILIES[KIND][1]
P = '{http://v8.1c.ru/8.3/xcf/predef}'
FOLDER = metadata_structure.folder(KIND)
LIMIT_FIELD = Q+'Properties/'+Q+'MaxExtDimensionCount'
UNDEFINED = '{"U"}'
TABLE_ID = identifiers.value_type_id('PredefinedCalculationTable')
IDENTITY = identifiers.value_type_id('PredefinedIdentity')
EMPTY_TABLE = ('{"#",'+TABLE_ID+',{9,{2,{0,"",{"Pattern",{"#",'+IDENTITY+'}},"",0},'
               '{1,"",{"Pattern",{"B"}},"",0}},{2,2,0,0,1,1,{1,0},-1,-1},{0,0}}}')


def zero_owner(body, oid, platform):
    if not platform_profiles.legacy(platform):
        return None
    name, limit, owner = predefined.account_dimension_configuration(body, oid, platform)
    return (name, owner) if limit == 0 else None


def empty_table(cell):
    if (len(cell) != 3 or native.val(cell[0]) != '#' or native.val(cell[1]) != TABLE_ID
            or not isinstance(cell[2], list)):
        return False
    payload = cell[2]
    if (len(payload) not in (3, 4) or native.val(payload[0]) != '9'
            or len(payload) == 4 and native.render(payload[3]) != '{0,0}'):
        return False
    schema, rows = payload[1:3]
    count = predefined.number(schema[0])
    return (len(schema) == count + 1 and len(rows) in (3 + 2 * count, 5 + 2 * count)
            and native.val(rows[0]) == '2' and predefined.number(rows[1]) == count
            and native.render(rows[2 + 2 * count]) == '{1,0}')


def needs_projection(body, resource, oid, platform):
    try:
        return zero_owner(body, oid, platform) is not None and len(predefined.account_dimension_cells(resource)) > 1
    except (ValueError, IndexError, TypeError):
        return False


def declared_zero_limit(owner):
    return owner.findtext(LIMIT_FIELD,'0').strip()=='0'


def verify_limit_stream(raw_before, raw_after, source, candidate, owner, platform):
    """Prove a stream update caused solely by the owner's change of limit."""
    previous=predefined.account_dimension_configuration(source,owner,platform)
    requested=predefined.account_dimension_configuration(candidate,owner,platform)
    if previous[0]!=requested[0] or (previous[1]==0)==(requested[1]==0):
        return False
    old,new=(predefined.account_dimension_cells(raw) for raw in (raw_before,raw_after))
    if [row[:3] for row in old]!=[row[:3] for row in new]:
        raise ValueError('Subkonto limit changed predefined account identities or hierarchy: '+owner)
    zero,positive=(old,new) if previous[1]==0 else (new,old)
    if (any(native.render(cell)!=UNDEFINED for *_,cell in zero)
            or any(not empty_table(cell) for *_,cell in positive)):
        raise ValueError('Unexpected subkonto data for unchanged predefined XML: '+owner)
    return True


def cells_replaced(raw, cells, value):
    edits = [(cell.start, cell.end, value) for _, _, _, cell in cells if native.render(cell) != value]
    return splice(raw, raw.decode('utf-8-sig'), edits) if edits else raw


def verify_xml(raw, cells):
    text = raw.decode('utf-8-sig')
    xml_compare.document(text)
    tree, scopes = xml_namespaces.parse(text)
    if (tree.tag != P+'PredefinedData'
            or tree.get('{http://www.w3.org/2001/XMLSchema-instance}type') != 'ChartOfAccountsPredefinedItems'):
        raise ValueError('Projected XML is not predefined accounts')
    observed = []

    def restore(group, parent):
        for item in group:
            uuid = native_identity.identifier(item.get('id', ''))
            if item.tag != P+'Item':
                raise ValueError('Projected predefined row has an unexpected element')
            observed.append((parent, uuid, item.findtext(P+'Name')))
            dimensions = item.findall(P+'ExtDimensionTypes')
            if len(dimensions) != 1 or len(dimensions[0]) or (dimensions[0].text or '').strip():
                raise ValueError('Projected predefined account has subkonto data')
            position = list(item).index(dimensions[0])
            if item.find(P+'AccountingFlags') is None:
                item.insert(position, ET.Element(P+'AccountingFlags'))
            item.remove(dimensions[0])
            children = item.find(P+'ChildItems')
            if children is not None:
                restore(children, uuid)

    restore(tree, native.ZERO)
    if observed != [(parent, uuid, name) for parent, uuid, name, _ in cells if uuid != native.ZERO]:
        raise ValueError('Projected predefined account identities or hierarchy differ from the native stream')
    return xml_namespaces.render(tree, text, scopes).encode('utf-8')


def donor_name(oid):
    return 'CRSZeroSubkonto'+oid.replace('-', '')


def compiler_donor(compiler, work, platform, root=None, root_body=None, *, configuration_xml=None):
    """Compile a disposable chart of characteristic types for stock account export."""
    from crs_tools.exports.export_snapshot import write_files
    from crs_tools.formats.cf_records import read_records

    oid = str(uuid4())
    kind = native_object_profiles.xml_kind(DONOR_KIND)
    name = donor_name(oid)
    if configuration_xml is None:

        _, files = root_context_inputs(dict(root_id=root, objects={root:{}}),
                                                          root_body, platform, {}, with_dependencies=False)
    else:
        from crs_tools.changes import compiler_type_context

        files={'Configuration.xml':compiler_type_context.extension_context(configuration_xml,platform,'zero-subkonto')}
    text = files['Configuration.xml'].decode('utf-8')
    config, scopes = xml_namespaces.parse(text)
    ET.SubElement(config[0].find(Q+'ChildObjects'), Q+kind).text = name
    files['Configuration.xml'] = xml_namespaces.render(config, text, scopes).encode('utf-8')
    declaration = ET.Element(config.tag, {**config.attrib, 'xmlns:xs':'http://www.w3.org/2001/XMLSchema'})
    owner = ET.SubElement(declaration, Q+kind, uuid=oid)
    header = ET.SubElement(owner, Q+'InternalInfo')
    layout = native_object_profiles.layout(DONOR_KIND, platform)
    for category in layout['generated_categories']:
        type_name = native_object_profiles.generated_name(DONOR_KIND, category, name)
        entry = ET.SubElement(header, compiled_graph.XR+'GeneratedType', category=category, name=type_name)
        ET.SubElement(entry, compiled_graph.XR+'TypeId').text = str(uuid4())
        ET.SubElement(entry, compiled_graph.XR+'ValueId').text = str(uuid4())
    properties = ET.SubElement(owner, Q+'Properties')
    ET.SubElement(properties, Q+'Name').text = name
    for key, value in layout['defaults'].items():
        ET.SubElement(properties, Q+key).text = value
    ET.SubElement(ET.SubElement(properties, Q+'Type'), '{http://v8.1c.ru/8.1/data/core}Type').text = 'xs:boolean'
    files[metadata_structure.folder(kind)+'/'+name+'.xml'] = ET.tostring(
        declaration, encoding='utf-8', xml_declaration=True)
    source = work/'donor-xml'
    output = work/'donor.cf'
    write_files(source, files, exclusive=True)
    compiler.execute('cf','bootstrap',source,output,'--platform',platform,'--base-free')
    return oid, read_records(output, {oid, 'versions'})


def normalize_compiled(inputs, output, platform, *, base=None):
    """Keep the platform's Undefined cell in a stock-compiled zero-subkonto stream."""
    from crs_tools.formats.cf_records import open_cf_records, replace_records

    folder = Path(inputs)/metadata_structure.folder(KIND)
    if not platform_profiles.legacy(platform) or not folder.is_dir():
        return
    owners = {}
    for path in folder.glob('*.xml'):
        resource = path.with_suffix('')/'Ext/Predefined.xml'
        if not resource.is_file():
            continue
        if path.is_symlink() or path.stat().st_size > limits.get('export_file_bytes'):
            raise ValueError('Unsafe or oversized chart declaration during predefined account compilation')
        text = path.read_text(encoding='utf-8-sig')
        xml_compare.document(text)
        document = ET.fromstring(text)
        if document.tag != Q+'MetaDataObject' or len(document) != 1 or document[0].tag != Q+KIND:
            raise ValueError('Expected chart declaration for a compiled predefined resource')
        owner = document[0]
        if declared_zero_limit(owner):
            oid = native_identity.identifier(owner.get('uuid',''))
            if oid in owners:
                raise ValueError('Duplicate chart declaration during predefined account compilation')
            owners[oid] = oid+SUFFIX
    if not owners:
        return

    updates = {}
    with open_cf_records(output, file_backed=True) as read:
        versions = cf_versions.versions(read('versions')[1])
        for owner, key in owners.items():
            if key not in versions:
                continue
            owner_body = read(owner)[1]
            if zero_owner(owner_body, owner, platform) is None:
                raise ValueError('Compiled chart subkonto limit differs from the submitted declaration')
            resource = read(key)[1]
            cells = predefined.account_dimension_cells(resource)
            if all(native.render(cell) == UNDEFINED for _, _, _, cell in cells):
                continue
            if base is not None:
                try:
                    with open_cf_records(base, file_backed=True) as previous:
                        if previous(key)[1] == resource and zero_owner(previous(owner)[1], owner, platform) is not None:
                            continue
                except ValueError:
                    pass
            if any(native.render(cell) != UNDEFINED and not empty_table(cell) for _, _, _, cell in cells):
                raise ValueError('Zero-subkonto chart contains nonempty or unverified predefined subkonto data')
            updates[key] = cells_replaced(resource, cells, UNDEFINED)
    if updates:
        with tempfile.TemporaryDirectory(prefix='account-values-', dir=Path(output).parent) as temporary:
            normalized = Path(temporary)/'normalized.cf'
            replace_records(output, normalized, updates, file_backed=True)
            normalized.replace(output)


def opaque_accounts(entries):
    folder = metadata_structure.folder(KIND) + '/'
    candidates = {}
    for key, row in entries.items():
        owner, _, suffix = key.rpartition('.')
        declaration = entries.get(owner, {}).get('outputs', ())
        if ('.'+suffix == SUFFIX and row['disposition'] == 'opaque' and not row['outputs']
                and row['logical_name'] == key and row['part_count'] == 1
                and len(declaration) == 1 and declaration[0].startswith(folder)
                and declaration[0].endswith('.xml') and '/' not in declaration[0][len(folder):]):
            candidates[key] = (owner, declaration[0][:-4] + '/Ext/Predefined.xml')
    return candidates


def projection_inputs(candidates, read, platform):
    prepared={}
    folder=metadata_structure.folder(KIND)+'/'
    for key,(owner,path) in candidates.items():
        try:
            owner_body=read(owner)
            slot=zero_owner(owner_body,owner,platform)
            if slot is None:
                continue
            resource=read(key)
            cells=predefined.account_dimension_cells(resource)
            if len(cells)<2 or any(native.render(cell)!=UNDEFINED and not empty_table(cell)
                                   for _,_,_,cell in cells):
                continue
        except (ValueError,IndexError,TypeError):
            continue
        if path!=folder+slot[0]+'/Ext/Predefined.xml':
            raise ValueError('Predefined account owner differs from its export path')
        prepared[key]=(owner,path,owner_body,slot[1],resource,cells)
    return prepared


def projection_updates(prepared, donor=None, *, unbound_only=False):
    updates={}
    for key,(owner,_,owner_body,slot,resource,cells) in prepared.items():
        if donor is not None and native.val(slot)!=donor and (not unbound_only or native.val(slot)==native.ZERO):
            updates[owner]=splice(owner_body,owner_body.decode('utf-8-sig'),
                                                    [(slot.start,slot.start+len(native.val(slot)),donor)])
        updates[key]=cells_replaced(resource,cells,EMPTY_TABLE)
    return updates


def projected_outputs(prepared, rows, read):
    recovered={}
    for key,(_,path,_,_,_,cells) in prepared.items():
        matching=[row for row in rows if row['logical_key']==key]
        if len(matching)!=1 or matching[0]['disposition']!='supported':
            continue
        row=matching[0]
        if (row['logical_name']!=key or row['part_count']!=1 or row['outputs']!=[path]
                or sum(path in row['outputs'] for row in rows)!=1):
            raise ValueError('Projected predefined accounts changed path or ownership')
        recovered[key]=(path,verify_xml(read(path),cells))
    return recovered


def restore_projected_owner(projected, original, donor):
    """Undo the auxiliary reference and compare all declaration fields with the original."""
    q=Q+'Properties/'+Q+'ExtDimensionTypes'
    text=projected.decode('utf-8-sig')
    doc,scopes=xml_namespaces.parse(text)
    field=doc[0].find(q)
    if (field is None or field.attrib or len(field)
            or field.text!='ChartOfCharacteristicTypes.'+donor_name(donor)):
        raise ValueError('Projected account declaration lacks its auxiliary provider')
    field.text=None
    restored=xml_namespaces.render(doc,text,scopes).encode('utf-8')
    if not xml_compare.file_equal('ChartsOfAccounts/Account.xml',original,restored):
        raise ValueError('Auxiliary declaration changed other account properties')
    return original


def supplement(compiler, source, directory, platform, report, *, indexed):
    from crs_tools.exports.export_snapshot import write_files
    from crs_tools.formats.cf_records import open_cf_records, replace_records, root_identity

    if not platform_profiles.legacy(platform):
        return report
    exported = report.get('export', {})
    storage = exported.get('storage', {})
    entries = {row['logical_key']:row for row in storage.get('entries', ())}
    candidates=opaque_accounts(entries)
    if not candidates:
        return report
    directory = Path(directory).resolve()
    if (report.get('command') != 'export' or Path(report.get('input', '')).resolve() != Path(source).resolve()
            or Path(report.get('output_dir', '')).resolve() != directory):
        raise ValueError('Predefined account report belongs to another CF or directory')

    with open_cf_records(source, file_backed=True) as read:
        prepared=projection_inputs(candidates,lambda key:read(key)[1],platform)
        if not prepared:
            return report
        root = str(root_identity(read('root')[1]))
        root_body = read(root)[1]
        source_versions = read('versions')[1]

    with tempfile.TemporaryDirectory(prefix='zero-subkonto-', dir=compiler.work) as temporary:
        work = Path(temporary)
        donor, donor_records = compiler_donor(compiler, work, platform, root, root_body)
        updates = {**projection_updates(prepared,donor),donor:donor_records[donor],
                   'versions':cf_versions.updated_record_versions(source_versions, donor_records['versions'], {donor})}
        projection = work/'projection.cf'
        output = work/'xml'
        replace_records(source, projection, updates, file_backed=True)
        projected = compiler._stock_export(projection, output, platform, allow_partial=True, indexed=False)
        def read_output(path):
            actual=export_files.export_path(output.resolve(),path)
            if not actual.is_file() or actual.stat().st_size > limits.get('export_file_bytes'):
                raise ValueError('Missing or oversized projected predefined file')
            return actual.read_bytes()

        recovered=projected_outputs(prepared,projected['export']['storage']['entries'],read_output)

    if recovered:
        claimed = {name.casefold() for row in entries.values() for name in row['outputs']}
        files = {path:raw for path,raw in recovered.values()}
        if len({path.casefold() for path in files}) != len(recovered) or any(path.casefold() in claimed for path in files):
            raise ValueError('Recovered predefined accounts conflict with the original export')
        for path in files:
            export_files.export_path(directory, path)
        index = (module_asset_export.index_additions(directory, source, recovered, cf_versions.versions(source_versions))
                 if indexed else None)
        write_files(directory, files, exclusive=True)
        if index is not None:
            path, text = index
            path.write_text(text, encoding='utf-8')
        for key, (path, _) in recovered.items():
            entries[key].update(disposition='supported', outputs=[path], message='Recovered predefined accounts without subkonto')
        storage['opaque'] -= len(recovered)
        storage['supported'] += len(recovered)
        exported['files_written'] += len(recovered)
    return report
