"""Project checked native reference paths in whole metadata declarations."""
from crs_tools.storage.frozen_inputs import frozen_bytes
from uuid import UUID

from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_reader
from crs_tools.changes import native_picture
from crs_tools.metadata.native_object_reader import metadata_reference_list_ids, plain_token
from crs_tools.changes import xml_compare
from crs_tools.changes import xml_metadata_references as references
from crs_tools.formats import xml_namespaces
from crs_tools.formats import xml_qnames


Q = '{' + xml_namespaces.MD + '}'
XR = '{' + xml_namespaces.READABLE + '}'
PROPERTIES = Q+'Properties/'
LOCATION = PROPERTIES+Q+'Location'
CONTENT = PROPERTIES+Q+'Content/'+XR+'Object'
USE = PROPERTIES+Q+'Use/'+XR+'Item'
XDTO_PACKAGES = PROPERTIES+Q+'XDTOPackages/'+XR+'Item/'+XR+'Value'
PICTURE = native_picture.PICTURE_PROPERTY+'/'+XR+'Ref'
DOCUMENT_COLLECTIONS = set(native_object_reader.DOCUMENT_COLLECTION_CHILDREN)
ASSIGNMENTS = {'Document': ('Numerator',), 'Report': ('SettingsStorage', 'VariantsStorage')}
ASSIGNMENT_TARGETS = {'Document': 'DocumentNumerator', 'Report': 'SettingsStorage', 'Configuration': 'SettingsStorage',
                      'WebService': 'XDTOPackage'}
KINDS = DOCUMENT_COLLECTIONS | {'FilterCriterion', 'FunctionalOption', 'FunctionalOptionsParameter', 'Subsystem'}
FOLDERS = {'Documents', 'Reports', 'DocumentJournals', 'Sequences', 'FilterCriteria', 'FunctionalOptions',
           'FunctionalOptionsParameters', 'WebServices', 'CommonCommands', 'CommandGroups'}


def accepts(path):
    folder, _, name = path.partition('/')
    if folder == 'Subsystems':
        parts = path.split('/')
        return len(parts) % 2 == 0 and parts[-1].endswith('.xml') and set(parts[::2]) == {'Subsystems'}
    return path == 'Configuration.xml' or folder in FOLDERS and '/' not in name and name.endswith('.xml')


def affected_kinds(names):
    renamed = {name.partition('.')[0] for name in names.renamed}
    kinds = KINDS | {owner for owner, target in ASSIGNMENT_TARGETS.items() if target in renamed}
    if 'CommonPicture' in renamed:
        kinds |= native_picture.DECLARATION_SLOTS.keys()
    return kinds


def source_slots(raw, oid, kind, platform='8.5.1.1529'):
    documents = native.Parser(raw.decode('utf-8-sig')).documents()
    if kind in native_picture.DECLARATION_SLOTS:
        picture = native_picture.uuid_reference(documents,kind)
        return {PICTURE: {picture[0]}} if picture else {}
    if kind == 'Configuration':
        from crs_tools.metadata.native_configuration_reader import dynamic_list_settings_storage_field, settings_storage_assignments

        assignments = settings_storage_assignments(documents, oid, platform)
        slot = dynamic_list_settings_storage_field(documents, oid, platform)
        if slot is not None and native.val(slot) != native.ZERO:
            assignments['DynamicListsUserSettingsStorage'] = native.val(slot).lower()
        return {PROPERTIES+Q+name: {identity} for name, identity in assignments.items()}
    if kind in ASSIGNMENTS:
        return {PROPERTIES+Q+name: {identity} for name, identity in
                native_object_reader.assignment_references(documents, oid, kind, ASSIGNMENTS[kind], platform).items()}
    if kind == 'WebService':
        return {XDTO_PACKAGES: native_object_reader.webservice_package_ids(documents, oid, platform)}
    if kind == 'FilterCriterion':
        content, selectors = native_object_reader.filter_criterion_reference_lists(documents, oid)
        return {PROPERTIES+Q+'Content/'+XR+'Item': content,
                **{PROPERTIES+Q+role: ids for role, ids in selectors.items()}}
    if kind in DOCUMENT_COLLECTIONS:
        properties, children = native_object_reader.document_collection_reference_lists(documents, oid, kind)
        slots = {PROPERTIES+Q+name+'/'+XR+'Item': ids for name, ids in properties.items()}
        for (child, identity), values in children.items():
            path = f"{Q}ChildObjects/{Q}{child}[@uuid='{identity}']/{PROPERTIES}"
            slots.update({path+Q+name+'/'+XR+'Item': ids for name, ids in values.items()})
        return slots
    fields = native_object_reader.functional_option_fields(documents,oid,kind)
    if kind == 'FunctionalOptionsParameter':
        return {USE: metadata_reference_list_ids(fields[2])}
    if not plain_token(fields[2]):
        raise ValueError('Unsupported native functional option location')
    return {LOCATION: {str(UUID(native.val(fields[2])))}, CONTENT: metadata_reference_list_ids(fields[3], wrapped=True)}


def definition(raw, oid, kind):
    text = raw.decode('utf-8-sig')
    xml_compare.document(text)
    root, scopes = xml_namespaces.parse(text)
    obj = root.find(Q+kind)
    if obj is None or obj.get('uuid') != oid:
        raise ValueError('Unexpected metadata reference XML identity')
    return root, obj, scopes


def property_nodes(obj, path, scopes):
    nodes = obj.findall(path)
    if path == XDTO_PACKAGES or path.endswith('/'+XR+'Item'):
        return [node for node in nodes if (value := node.get(xml_qnames.XSI+'type'))
                and xml_qnames.qname(value, scopes[node]) == (xml_namespaces.READABLE, 'MDObjectRef')]
    return nodes


def project_file(names, oid, kind, before, old_raw, new_raw, platform, *, properties=None):
    try:
        slots = source_slots(before, oid, kind, platform)
    except (ValueError, IndexError, UnicodeError):
        return old_raw, new_raw
    if properties is not None:
        slots={path:ids for path,ids in slots.items() if path in properties}
    project_content=kind=='Subsystem' and properties is None
    if not project_content and all(names.renamed_ids.isdisjoint(ids) for ids in slots.values()):
        return old_raw, new_raw
    old = definition(old_raw, oid, kind)
    new = definition(new_raw, oid, kind)
    old_root, old_fields, old_scopes = old
    new_root, new_fields, new_scopes = new
    comparison, projected = {}, {}
    if project_content:
        from crs_tools.changes.partial_subsystem_content import project_names

        try:
            comparison, projected = project_names(names, oid, before, old, new)
        except (ValueError, IndexError, UnicodeError):
            return old_raw, new_raw
    for path, ids in slots.items():
        old_nodes = property_nodes(old_fields, path, old_scopes)
        new_nodes = property_nodes(new_fields, path, new_scopes)
        submitted = {(node.text or '').strip() for node in new_nodes}
        renamed = {}
        for node in old_nodes:
            original = (node.text or '').strip()
            name = names.change(original, ids)
            if name:
                if name in submitted and original in submitted:
                    continue
                comparison[node] = name
                renamed[original] = name
        for node in new_nodes:
            if name := renamed.get((node.text or '').strip()):
                projected[node] = name
    return (references.replace_values(old_raw, old_root, comparison),
            references.replace_values(new_raw, new_root, projected))


def project(names, before, source, target, baseline_files, target_files, platform, *, properties=None):
    comparison, updates = {}, {}
    kinds = affected_kinds(names)
    for oid in source.keys() & target.keys():
        kind = source[oid]['kind']
        if kind not in kinds or target[oid]['kind'] != kind or oid not in before:
            continue
        old_path, path = source[oid]['path'], target[oid]['path']
        if old_path not in baseline_files or path not in target_files:
            continue
        old_raw, new_raw = baseline_files[old_path], target_files[path]
        old_xml, new_xml = project_file(names, oid, kind, before[oid], old_raw, new_raw, platform,
                                        properties=properties)
        if old_xml != old_raw:
            comparison[old_path] = old_xml
        if new_xml != new_raw:
            updates[path] = new_xml
    return comparison, updates


def project_covered(names, data, target, frozen, originals, read, platform):
    projected = {}
    kinds = affected_kinds(names)
    for oid in data['objects'].keys() & target['objects'].keys():
        old = data['objects'][oid]['definition']
        new = target['objects'][oid]['definition']
        if old is None or new is None or old['kind'] not in kinds or old['kind'] != new['kind']:
            continue
        old_path, path = old['path'], new['path']
        if path not in originals or data['entries'].get(oid, {}).get('outputs') != [old_path]:
            continue
        prior = data['files'].get(old_path)
        if prior is None or prior['owner_ids'] != [oid]:
            continue
        original = frozen_bytes(frozen, old_path, prior)
        raw = originals[path]
        _, effective = project_file(names, oid, old['kind'], read(oid), original, raw, platform)
        if effective != raw:
            projected[path] = effective
    return projected
