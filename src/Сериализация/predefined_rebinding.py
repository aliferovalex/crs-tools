"""Read scoped predefined-value identity changes; stock ibcmd writes all values."""
import uuid
import compiled_graph
import metadata_references
import native_metadata as native
import native_predefined_reader
import object_resources
import configuration_export as export
import xml_namespaces
import metadata_identifiers
import native_form_reader
import native_resource_references

Q='{http://v8.1c.ru/8.3/xcf/predef}'


def xml_values(raw):
    text=raw.decode('utf-8-sig')
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():raise ValueError('Unsafe predefined XML')
    root,_=xml_namespaces.parse(text)
    if root.tag!=Q+'PredefinedData':raise ValueError('Invalid predefined XML root')
    result={};identities=set()
    for node in root.iter(Q+'Item'):
        name=node.findtext(Q+'Name');value=compiled_graph.identifier(node.get('id'))
        if not name or name.casefold() in result or value in identities:raise ValueError('Duplicate or missing predefined name/identity')
        identities.add(value);result[name.casefold()]=(name,value)
    return result


def changes(records,targets,entries,files,read_source):
    """Read values from a whole Predefined.xml or a proved complete-export removal."""
    routes=object_resources.routes(targets,codecs={'Predefined'});result={}
    for key,route in routes.items():
        if key not in entries or route['path'] not in files:continue
        owner=route['owner_id'];record=records.get(owner)
        if record is None:continue
        before=native_predefined_reader.read(read_source({key})[key],record['kind'])
        raw=files[route['path']]
        after=xml_values(raw) if raw is not None else {}
        retained={value for _,value in after.values()}
        retired={name:value for name,value in before.items() if (name.casefold() in after and after[name.casefold()][1]!=value) or value not in retained}
        if not retired:continue
        name=record['node'].findtext(export.Q+'Properties/'+export.Q+'Name')
        alias=record['kind']+'Ref.'+name
        types=[node.findtext(compiled_graph.XR+'TypeId') for node in record['node'].iter(compiled_graph.XR+'GeneratedType') if node.get('name')==alias]
        if len(types)!=1:raise ValueError('Missing predefined reference type: '+alias)
        type_id=compiled_graph.identifier(types[0])
        for item,value in retired.items():
            ref=record['kind']+'.'+name+'.'+item
            result[ref]=dict(owner_id=owner,type_id=type_id,before=value,after=after.get(item.casefold(),(None,None))[1],retired=value not in retained)
    return result


def references(tree,values,*,form=False):
    """Match native default-value triples by type AND instance, never raw UUID."""
    pairs={(row['type_id'],row['before']):ref for ref,row in values.items()};result=set()
    def visit(node):
        if not isinstance(node,list):return
        if len(node)==3 and all(isinstance(item,native.Atom) and not item.quoted for item in node) and native.val(node[0])=='0':
            ref=pairs.get((native.val(node[1]),native.val(node[2])))
            if ref is not None:result.add(ref)
        if (form and len(node)==3 and isinstance(node[0],native.Atom) and native.val(node[0])=='#'
                and isinstance(node[1],native.Atom) and not node[1].quoted and native.val(node[1])==metadata_identifiers.value_type_id('FormChoiceValue')):
            value=node[2]
            if (not isinstance(value,list) or (len(value),native.val(value[0]) if value and isinstance(value[0],native.Atom) else None) not in ((6,'0'),(7,'1'))
                    or value[0].quoted or not isinstance(value[1],native.Atom) or value[1].quoted or native.val(value[1]) not in ('0','1')):
                raise ValueError('Unsupported native form choice value')
            if native.val(value[1])=='0':
                if (not isinstance(value[2],list) or len(value[2])!=1 or not isinstance(value[2][0],native.Atom) or native.val(value[2][0])!='U'
                        or any(not isinstance(item,native.Atom) or item.quoted for item in value[3:5])):
                    raise ValueError('Invalid native form choice reference')
                typ,identifier=(str(uuid.UUID(native.val(item))) for item in value[3:5])
                ref=pairs.get((typ,identifier))
                if ref is not None:result.add(ref)
        for child in node:visit(child)
    visit(tree);return sorted(result)


def form_references(raw,values):
    """Read typed choice-list/choice-parameter values, skipping quoted BSL."""
    return references(native_form_reader.bundle(raw),values,form=True)


def metadata(owners,read_source,values):
    if not values or not owners:return {}
    image=read_source(set(owners));result={}
    identities=tuple(row['before'].encode('ascii') for row in values.values())
    for owner in owners:
        raw=image[owner]
        if not any(identity in raw for identity in identities):continue
        found=references(native.Parser(raw.decode('utf-8-sig')).documents(),values)
        if found:result[owner]=found
    return result


def proof(records,targets,entries,files,whole,read_source,*,value_files=None):
    values=changes(records,targets,entries,files if value_files is None else value_files,read_source)
    if not values:return {}
    bodies=metadata(set(whole)&records.keys()&targets.keys(),read_source,values)
    streams={}
    for key,route in object_resources.routes(targets).items():
        path=route['path']
        if (key not in entries or path not in files or not path.endswith('.xml')
                or route['codec'] in ('Help','Picture','Predefined')):continue
        found=metadata_references.required(files[path].decode('utf-8-sig'))&values.keys()
        if found:streams[key]=sorted(found)
    return dict(changes=values,bodies=bodies,streams=streams)


def check_retained(proof,objects,after,source_read=None,*,removed=(),rows=None,state=None):
    """Reject dangling defaults in retained consumers before packet assembly."""
    values={ref:row for ref,row in proof.get('changes',{}).items() if row['retired']}
    if not values:return
    affected={row['owner_id'] for row in values.values()}
    direct={oid for oid,refs in proof.get('bodies',{}).items() if values.keys() & refs}
    direct.update(key.split('.',1)[0] for key,refs in proof.get('streams',{}).items() if values.keys() & refs)
    watchers={oid for oid,docs in objects.items() if oid not in removed
              and (oid in direct or affected & native.metadata_relations(docs[0][14]).keys())}
    if state is not None:
        for oid in watchers:
            if rows.get(oid)!=state['objects'].get(oid):raise ValueError('Retained predefined consumer changed; refresh the source: '+oid)
    forms={oid:oid+'.0' for oid in watchers if metadata_identifiers.class_labels().get(native.val(objects[oid][0][2]),'').endswith('Form')}
    for oid,key in forms.items():
        streams=rows[oid]['externals'] if rows is not None else after
        if key not in streams:raise ValueError('Retained predefined consumer lacks its form interface: '+oid)
    charts={oid:oid+'.7' for oid in watchers
            if metadata_identifiers.class_labels().get(native.val(objects[oid][0][2]))=='BusinessProcess'
            and (oid+'.7' in after or rows is not None and oid+'.7' in rows[oid]['externals'])}
    missing=(watchers|set(forms.values())|set(charts.values()))-after.keys()
    if missing and source_read is None:raise ValueError('Predefined consumer missing from final CF: '+min(missing))
    prior=source_read(missing) if missing else {}
    for oid in watchers:
        found=references(native.Parser(after.get(oid,prior.get(oid)).decode('utf-8-sig')).documents(),values)
        if oid in forms:
            key=forms[oid];found=sorted(set(found)|set(form_references(after.get(key,prior.get(key)),values)))
        if oid in charts:
            key=charts[oid]
            _, pairs=native_resource_references.flowchart_links(after.get(key,prior.get(key)))
            found=sorted(set(found)|{ref for ref,row in values.items() if (row['type_id'],row['before']) in pairs})
        if found:raise ValueError('Final native content references retired predefined values: '+oid+'; '+','.join(found))
