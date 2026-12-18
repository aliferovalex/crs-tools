"""Recover a chart's missing table collection with the stock exchange-plan encoder."""

from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import NAMESPACE_OID, uuid5
from xml.etree import ElementTree as ET

from crs_tools.changes.bootstrap_ancestors import root_context_inputs
from crs_tools.metadata import compiled_graph, native_identity
from crs_tools.changes.compiler_type_context import TypeProjection, catalog
from crs_tools.formats.xml_qnames import MD as Q
from crs_tools.metadata import metadata_structure
from crs_tools.exports import export_snapshot
from crs_tools.formats.native_metadata import splice
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_profiles
from crs_tools.metadata import native_tabular
from crs_tools.runtime import platform_profiles
from crs_tools.runtime import resource_limits as limits
from crs_tools.changes import role_rights_members
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces


XR = compiled_graph.XR
CHART = 'ChartOfAccounts'
DONOR = 'ExchangePlan'
SECTIONS = Q+'ChildObjects/'+Q+'TabularSection'


def declaration(path):
    if path.is_symlink() or path.stat().st_size > limits.get('export_file_bytes'):
        raise ValueError('Unsafe or oversized chart tabular compiler input')
    raw = path.read_text(encoding='utf-8-sig')
    xml_compare.document(raw)
    return xml_namespaces.parse(raw)


def member(node):
    return native_identity.identifier(node.get('uuid','')), node.findtext(Q+'Properties/'+Q+'Name')


def expected_rows(sections):
    result = []
    for section in sections:
        entries = section.findall(Q+'InternalInfo/'+XR+'GeneratedType')
        generated = {row.get('category'):row for row in entries}
        categories = ('TabularSection','TabularSectionRow')
        if len(entries) != len(categories) or generated.keys() != set(categories):
            raise ValueError('Invalid generated categories for a chart tabular section')
        ids = tuple(native_identity.identifier(generated[category].findtext(XR+field))
                    for category in categories for field in ('TypeId','ValueId'))
        if len(set(ids)) != len(ids):
            raise ValueError('Invalid generated identities for a chart tabular section')
        result.append((member(section),ids,[member(column) for column in section.findall(Q+'ChildObjects/'+Q+'Attribute')]))
    return result


def project(node, oid, name, layout, entries):
    node.tag = Q+DONOR
    node[:] = []
    info = ET.SubElement(node,Q+'InternalInfo')
    for category in native_object_profiles.reference_types(DONOR).values():
        generated = ET.SubElement(info,XR+'GeneratedType',category=category,
                                  name=native_object_profiles.generated_name(DONOR,category,name))
        for field in ('TypeId','ValueId'):
            ET.SubElement(generated,XR+field).text = str(uuid5(NAMESPACE_OID,oid+'/'+category+'/'+field))
    ET.SubElement(info,XR+'ThisNode').text = str(uuid5(NAMESPACE_OID,oid+'/ThisNode'))
    props = ET.SubElement(node,Q+'Properties')
    ET.SubElement(props,Q+'Name').text = name
    for prop,value in layout['resource_context_defaults'].items():
        ET.SubElement(props,Q+prop).text = value
    ET.SubElement(node,Q+'ChildObjects').extend(entries)


def rows(raw, kind, oid, name):
    text = raw.decode('utf-8-sig')
    documents = native.Parser(text).documents()
    native_identity.common_identity(documents,oid,name)
    return text,documents[0],native_tabular.collection(documents[0],kind)


def transfer(raw, donor, oid, donor_name, expected, *, chart_name=None, replace_existing=False):
    text,body,existing = rows(raw,CHART,oid,chart_name)
    if existing and not replace_existing:
        raise ValueError('Stock compiler returned an incomplete chart tabular collection')
    _,_,sections = rows(donor,DONOR,oid,donor_name)
    actual = []
    profile = native_tabular.layout(CHART)
    for section in sections:
        if (native.val(section[0][0]) != '1' or len(section[0]) != 3
                or native.val(section[2][0]) != profile['attribute_collection_id']):
            raise ValueError('Exchange-plan output differs from the native chart tabular layout')
        table = role_rights_members.identity(native_tabular.common(section),'TabularSection')
        generated = tuple(native.val(value) for value in section[0][1][1:5])
        attributes = [role_rights_members.field_identity(row,'Attribute',('8',))
                      for row in native_tabular.attributes(section)]
        actual.append(((table['id'],table['name']),generated,[(row['id'],row['name']) for row in attributes]))
    if actual != expected:
        raise ValueError('Compiler changed the ordered chart tabular section or column identities')
    slot = body[profile['slot']]
    replacement = [slot[0],native.atom(len(sections)),*sections]
    return splice(raw,text,[(slot.start,slot.end,native.render_native_text(replacement))])


def normalize_compiled(compiler, inputs, output, platform, *, inventory):
    """Repair only empty chart collections with a nonempty whole XML declaration."""
    from crs_tools.formats.cf_records import open_cf_records, replace_records

    folder = Path(inputs)/metadata_structure.folder(CHART)
    if not platform_profiles.legacy(platform) or not folder.is_dir():
        return
    declarations = []
    for path in sorted(folder.glob('*.xml')):
        tree,scopes = declaration(path)
        if tree.tag != Q+'MetaDataObject' or len(tree) != 1 or tree[0].tag != Q+CHART:
            raise ValueError('Expected chart declaration for a tabular collection')
        sections = tree[0].findall(SECTIONS)
        if sections:
            declarations.append((tree,scopes,sections))
    if not declarations:
        return

    candidates = {}
    with open_cf_records(output,file_backed=True) as read:
        for tree,scopes,sections in declarations:
            owner = tree[0]
            oid,name = member(owner)
            raw = read(oid)[1]
            if not rows(raw,CHART,oid,name)[2]:
                if oid in candidates:
                    raise ValueError('Duplicate chart declaration during tabular compilation')
                candidates[oid] = tree,scopes,sections,raw
        if not candidates:
            return
        configuration,_ = declaration(Path(inputs)/'Configuration.xml')
        root = member(configuration[0])[0]
        root_body = read(root)[1]

    _,files = root_context_inputs(dict(root_id=root,objects={root:{}}),
        root_body,platform,{},with_dependencies=False)

    updates = compile_collections(compiler,candidates,files['Configuration.xml'],inventory,platform)
    with TemporaryDirectory(prefix='chart-tables-',dir=Path(output).parent) as temporary:
        target = Path(temporary)/'normalized.cf'
        replace_records(output,target,updates,file_backed=True)
        target.replace(output)


def compile_exchange_records(compiler,candidates,configuration_xml,inventory,platform,names):
    """Compile inline declarations in ordinary ExchangePlan bodies."""
    from crs_tools.formats.cf_records import open_cf_records

    files = {}
    config,config_scopes = xml_namespaces.parse(configuration_xml.decode('utf-8'))
    registration = config[0].find(Q+'ChildObjects')
    layout = native_object_profiles.layout(DONOR,platform)
    aliases = {}
    for oid,(_,_,entries) in candidates.items():
        for section in (entry for entry in entries if entry.tag==Q+'TabularSection'):
            _,name = member(section)
            for entry in section.findall(Q+'InternalInfo/'+XR+'GeneratedType'):
                alias = entry.get('name')
                if not alias or alias in aliases:
                    raise ValueError('Invalid or ambiguous chart tabular type name')
                aliases[alias] = native_object_profiles.generated_name(DONOR,entry.get('category'),names[oid]+'.'+name)
                entry.set('name',aliases[alias])

    types = TypeProjection(inventory,label='Inline exchange-plan field type')
    for oid,(tree,scopes,entries) in candidates.items():
        name = names[oid]
        project(tree[0],oid,name,layout,entries)
        for entry in entries:
            for element in entry.iter(Q+'Type'):
                types.bind(element,element,scopes,aliases=aliases,local=True)
        ET.SubElement(registration,Q+DONOR).text = name
        files[metadata_structure.folder(DONOR)+'/'+name+'.xml'] = xml_namespaces.render(tree,'',scopes).encode('utf-8')
    for identity,name in types.references.items():
        _,tree = catalog(config,name,native_object_profiles.layout('Catalog',platform),reference_type=identity)
        ET.SubElement(registration,Q+'Catalog').text = name
        files[metadata_structure.folder('Catalog')+'/'+name+'.xml'] = ET.tostring(tree,encoding='utf-8')
    files['Configuration.xml'] = xml_namespaces.render(config,'',config_scopes).encode('utf-8')
    with TemporaryDirectory(prefix='chart-tables-',dir=compiler.work) as temporary:
        work = Path(temporary)
        source,donor = work/'source',work/'tables.cf'
        export_snapshot.write_files(source,files,exclusive=True)
        compiler.execute('cf','bootstrap',source,donor,'--platform',platform,'--base-free')
        with open_cf_records(donor,file_backed=True) as read:
            return {oid:read(oid)[1] for oid in candidates}


def compile_collections(compiler,candidates,configuration_xml,inventory,platform,*,replace_existing=False):
    """Return chart bodies with table rows produced by the stock encoder."""
    names={oid:'CRSChartTable'+oid.replace('-','') for oid in candidates}
    checks={oid:(raw,member(tree[0])[1],expected_rows(sections))
            for oid,(tree,_,sections,raw) in candidates.items()}
    declarations={oid:(tree,scopes,sections) for oid,(tree,scopes,sections,_) in candidates.items()}
    bodies=compile_exchange_records(compiler,declarations,configuration_xml,inventory,platform,names)
    return {oid:transfer(raw,bodies[oid],oid,names[oid],expected,chart_name=name,replace_existing=replace_existing)
            for oid,(raw,name,expected) in checks.items()}
