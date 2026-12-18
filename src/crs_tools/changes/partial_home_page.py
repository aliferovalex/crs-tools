"""Use native registered CommonForms to resolve whole HomePage XML."""

from crs_tools.storage.frozen_inputs import frozen_bytes
from xml.etree import ElementTree as ET

from crs_tools.metadata import metadata_structure
from crs_tools.formats import cf_records
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata.forms import native_form_reader
from crs_tools.formats import native_metadata as native
from crs_tools.changes import native_owner_paths
from crs_tools.metadata.native_resource_references import home_page_rows
from crs_tools.exports.managed_form_export import form_declaration
from crs_tools.changes import xml_compare
from crs_tools.changes import xml_metadata_references
from crs_tools.formats import xml_namespaces
from crs_tools.runtime.platform_profiles import version_parts


PATH='Ext/HomePageWorkArea.xml'
Q='{'+xml_metadata_references.EXTERNAL+'}'
XR='{'+xml_namespaces.READABLE+'}'


def xml_rows(raw):
    xml_compare.file_document(PATH, raw)
    tree, scopes = xml_namespaces.parse(raw.decode('utf-8-sig'))
    groups = {name: tree.findall(Q+name) for name in ('Column', 'LeftColumn', 'RightColumn')}
    if (tree.tag != Q+'HomePageWorkArea' or any(len(rows) > 1 for rows in groups.values())
            or groups['Column'] and (groups['LeftColumn'] or groups['RightColumn'])):
        raise ValueError('Unsupported home page columns')
    columns = ('Column', None) if groups['Column'] else ('LeftColumn', 'RightColumn')
    return tree, scopes, [[(item.find(Q+'Form'), item.findall(Q+'Visibility/'+XR+'Value'))
                          for group in groups.get(column, ()) for item in group.findall(Q+'Item')]
                          for column in columns]


def replace_paths(raw, tree, scopes, fields):
    if not fields:
        return raw
    for (node, attribute), value in fields.items():
        if attribute:
            node.set(attribute, value)
        else:
            node.text = value
    return xml_namespaces.render(tree, raw.decode('utf-8-sig'), scopes).encode('utf-8')


def project_names(names, old_raw, new_raw, read):
    """Use each original form row to verify the related role selectors."""
    if not any(label.startswith(('CommonForm.', 'Role.')) for label in names.renamed):
        return old_raw, new_raw
    old_tree, old_scopes, old = xml_rows(old_raw)
    if not any((form is not None and (form.text or '').strip() in names.renamed)
               or any((role.get('name') or '').strip() in names.renamed for role in roles)
               for column in old for form, roles in column):
        return old_raw, new_raw
    native_columns = home_page_rows(read())
    if [len(column) for column in old] != [len(column) for column in native_columns]:
        return old_raw, new_raw
    original, form_names, role_names, forms = {}, {}, {}, {}
    for xml_column, native_column in zip(old, native_columns):
        for (form, roles), (oid, role_ids) in zip(xml_column, native_column):
            label = (form.text or '').strip() if form is not None else ''
            if not label.startswith('CommonForm.') or names.old.get(label, (None,))[0] != oid:
                continue
            current = names.change(label, {oid})
            if names.occupied.get(label.casefold(), oid) == oid:
                forms[label] = oid
            if current:
                forms[current] = oid
                original[form, None] = current
                form_names[label] = current
            for role in roles:
                path = (role.get('name') or '').strip()
                if path.startswith('Role.') and (final := names.change(path, role_ids)):
                    original[role, 'name'] = final
                    role_names[oid, path] = final
    if not original:
        return old_raw, new_raw
    tree, scopes, columns = xml_rows(new_raw)
    effective = {}
    for column in columns:
        for form, role_nodes in column:
            label = (form.text or '').strip() if form is not None else ''
            if label in form_names:
                effective[form, None] = form_names[label]
            paths = {node: (node.get('name') or '').strip() for node in role_nodes}
            values = set(paths.values())
            for node, name in paths.items():
                final = role_names.get((forms.get(label), name))
                if final and final not in values:
                    effective[node, 'name'] = final
    return (replace_paths(old_raw, old_tree, old_scopes, original),
            replace_paths(new_raw, tree, scopes, effective))


def project_complete_names(names, before, bindings, baseline_files, target_files):
    key = bindings.get(PATH)
    if key is None or key not in before or PATH not in target_files:
        return {}, {}
    old, new = baseline_files[PATH], target_files[PATH]
    original, effective = project_names(names, old, new, lambda: before[key])
    return ({PATH: original} if original != old else {}, {PATH: effective} if effective != new else {})


def project_covered_names(names, data, target, frozen, originals, read):

    if PATH not in originals:
        return {}
    file = data['files'].get(PATH)
    if file is None or file['owner_ids'] != [data['root_id']]:
        return {}
    for key, route in native_owner_paths.root_resource_routes(data).items():
        current = target['entries'].get(key, {})
        if route['path'] != PATH or current.get('owner_id') != data['root_id'] or current.get('outputs') != [PATH]:
            continue
        old = frozen_bytes(frozen, PATH, file)
        raw = originals[PATH]
        _, effective = project_names(names, old, raw, lambda: read(key))
        return {PATH: effective} if effective != raw else {}
    return {}


def native_forms(data,source,platform,raw):
    if source is None or raw is None:return {}
    refs,_=xml_metadata_references.read(raw.decode('utf-8-sig'))
    names={path.split('.',1)[1] for path,_ in refs if path.startswith('CommonForm.') and path.count('.')==1}
    form_class=metadata_identifiers.class_id('CommonForm')
    forms={oid:row for oid,row in data['objects'].items()
           if row['parent_id']==data['root_id'] and row['class_id']==form_class}
    names.difference_update(row['definition']['name'] for row in forms.values() if row['definition'])
    if not names:return {}
    paths={metadata_structure.folder('CommonForm')+'/'+name+'.xml' for name in names}
    chains=[native_owner_paths.owner_chain(data,oid) for oid,row in forms.items() if row['definition'] is None]
    dialect='2.20' if version_parts(platform)[:2]<=(8,3) else '2.21'
    result={};matched=set()
    with cf_records.open_cf_records(source,file_backed=True) as read:
        for oid,kind,name,path in native_owner_paths.declarations(data,read,platform,chains,paths,label='Home page'):
            if name in matched:raise ValueError('Ambiguous native HomePage CommonForm: '+name)
            if data['entries'].get(oid+'.0',{}).get('owner_id')!=oid:
                raise ValueError('HomePage CommonForm has no registered managed layout: '+name)
            native_form_reader.bundle(read(oid+'.0')[1])
            xml=form_declaration(oid,name,dialect).decode('utf-8')
            result[oid]=dict(id=oid,kind=kind,name=name,path=path,parent_id=data['root_id'],node=ET.fromstring(xml)[0],xml=xml)
            matched.add(name)
    if matched!=names:
        missing=', '.join('CommonForm.'+name for name in sorted(names-matched))
        raise ValueError('Unresolved compilation-context reference: '+missing+' (HomePageWorkArea)')
    return result


def compiler_inputs(data,files,source,platform):
    forms=native_forms(data,source,platform,files.get(PATH))
    if not forms:return data,files,{}
    objects=dict(data['objects']);inputs=dict(files);proofs={}
    for oid,row in forms.items():
        definition={key:row[key] for key in ('kind','name','path')}
        if row['path'] in inputs:raise ValueError('Native HomePage input overlaps a submitted form declaration')
        objects[oid]=dict(objects[oid],definition=definition)
        inputs[row['path']]=row['xml'].encode('utf-8')
        proofs[oid]=definition
    return dict(data,objects=objects),inputs,proofs


def transition(data,target,frozen,files,source,platform):
    """Resolve former and final registered names against their respective coverage."""
    if PATH not in files:return {},{}
    prior=frozen_bytes(frozen,PATH,data['files'][PATH]) if PATH in data['files'] else None
    return (native_forms(data,source,platform,prior),native_forms(target,source,platform,files[PATH]))


def verify_current(forms,state,rows,objects):
    form_class=metadata_identifiers.class_id('CommonForm')
    for oid,row in forms.items():
        metadata=objects.get(oid,[])
        if (not metadata or rows.get(oid)!=state['objects'].get(oid)
                or tuple(native.val(metadata[0][index]) for index in (2,3,9))!=(form_class,row['parent_id'],row['name'])):
            raise ValueError('Native HomePage CommonForm differs from current repository context: '+oid)


def verify_links(forms,raw):
    from crs_tools.metadata.native_resource_references import home_page_forms

    if forms and not forms.keys()<=home_page_forms(raw):
        raise ValueError('Compiled HomePage omitted a verified CommonForm identity')
