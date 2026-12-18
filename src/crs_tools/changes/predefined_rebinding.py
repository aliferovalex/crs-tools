"""Read scoped predefined-value identity changes; stock ibcmd writes all values."""
from functools import lru_cache

from crs_tools.metadata import compiled_graph, native_identity
from crs_tools.changes import metadata_references
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_predefined_reader
from crs_tools.metadata import native_asset_owners
from crs_tools.runtime import platform_profiles
from crs_tools.formats.xml_qnames import MD
from crs_tools.formats import xml_namespaces
from crs_tools.metadata import metadata_identifiers
from crs_tools.metadata import native_streams
from crs_tools.changes import xml_metadata_references

Q='{http://v8.1c.ru/8.3/xcf/predef}'
XML_RESOURCE_FIELDS={'ManagedForm':'predefined_form_retargets','Flowchart':'predefined_flowchart_retargets'}


def xml_values(raw):
    text=raw.decode('utf-8-sig')
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():raise ValueError('Unsafe predefined XML')
    root,_=xml_namespaces.parse(text)
    if root.tag!=Q+'PredefinedData':raise ValueError('Invalid predefined XML root')
    result={};identities=set()
    for node in root.iter(Q+'Item'):
        name=node.findtext(Q+'Name');value=native_identity.identifier(node.get('id'))
        if not name or name.casefold() in result or value in identities:raise ValueError('Duplicate or missing predefined name/identity')
        identities.add(value);result[name.casefold()]=(name,value)
    return result


def value_changes(before,after):
    retained={value for _,value in after.values()}
    changes={}
    for name,value in before.items():
        target=after.get(name.casefold(),(None,None))[1]
        if (target is not None and target!=value) or value not in retained:
            changes[name]=value,target,value not in retained
    return changes


def changes(records,targets,entries,files,read_source,*,native_type=None):
    """Read values from a whole Predefined.xml or a proved complete-export removal."""
    routes=native_asset_owners.routes(targets,codecs={'Predefined'});result={}
    for key,route in routes.items():
        if key not in entries or route['path'] not in files:continue
        owner=route['owner_id'];record=records.get(owner)
        if record is None:continue
        before=native_predefined_reader.read(read_source({key})[key],record['kind'])
        raw=files[route['path']]
        after=xml_values(raw) if raw is not None else {}
        retired=value_changes(before,after)
        if not retired:continue
        if native_type is not None:
            name=record['name']
            type_id=native_type(owner,record['kind'])
        else:
            name=record['node'].findtext(MD+'Properties/'+MD+'Name')
            alias=record['kind']+'Ref.'+name
            types=[node.findtext(compiled_graph.XR+'TypeId') for node in record['node'].iter(compiled_graph.XR+'GeneratedType') if node.get('name')==alias]
            if len(types)!=1:raise ValueError('Missing predefined reference type: '+alias)
            type_id=native_identity.identifier(types[0])
        for item,(value,replacement,removed) in retired.items():
            ref=record['kind']+'.'+name+'.'+item
            result[ref]=dict(owner_id=owner,type_id=type_id,before=value,after=replacement,retired=removed)
    return result


def references(tree,values,*,form=False):
    """Match native default-value triples by type AND instance, never raw UUID."""
    pairs={(row['type_id'],row['before']):ref for ref,row in values.items()}
    return sorted({pairs[pair] for pair in metadata_references.native_value_pairs(tree,form=form) if pair in pairs})


def form_references(raw,values):
    """Read typed choice-list/choice-parameter values, skipping quoted BSL."""
    return xml_resource_references('ManagedForm',raw,values)


@lru_cache(maxsize=None)
def xml_resource_routes(kind):
    try:
        routes=native_streams.routes(kind)
    except ValueError:
        return ()
    return tuple((suffix,rule) for suffix,rule in routes.items() if rule['codec'] in XML_RESOURCE_FIELDS)


def xml_resource_references(codec,raw,values):
    pairs={(row['type_id'],row['before']):ref for ref,row in values.items()}
    return sorted({pairs[pair] for pair in metadata_references.resource_value_pairs(codec,raw) if pair in pairs})


def body_references(bodies,values):
    """Match typed values in source bodies without interpreting quoted UUIDs."""
    result={}
    identities=tuple(row['before'].encode('ascii') for row in values.values())
    for owner,raw in bodies:
        if not any(identity in raw for identity in identities):continue
        found=references(native.Parser(raw.decode('utf-8-sig')).documents(),values)
        if found:result[owner]=found
    return result


def metadata(owners,read_source,values):
    if not values or not owners:return {}
    image=read_source(set(owners))
    return body_references(((owner,image[owner]) for owner in owners),values)


def dependent_source_bodies(values,objects,iter_source_bodies,*,excluded=(),include_providers=False):
    """Select unsubmitted metadata body consumers from coherent source relations."""
    if not values:
        return {}
    providers={row['owner_id'] for row in values.values()}
    candidates={oid for oid,docs in objects.items() if oid not in excluded
                and ((include_providers and oid in providers)
                     or providers & native.metadata_relations(docs[0][14]).keys())}
    return body_references(iter_source_bodies(candidates),values) if candidates else {}


def verify_unchanged_declaration(path,raw,refs,values):
    """Prove that a whole declaration still names its affected native values."""
    if not set(refs)<=metadata_references.required(raw.decode('utf-8-sig')):
        raise ValueError('Predefined default lacks its verified source declaration: '+path)
    if any(values[ref]['after'] is None for ref in refs):
        raise ValueError('Predefined default references retired predefined values: '+path)


def account_references(records,targets,entries,files,read_source,values,platform):
    relevant={ref:row for ref,row in values.items() if ref.startswith('ChartOfCharacteristicTypes.')}
    if not relevant:
        return {}
    candidates={}
    for key,route in native_asset_owners.routes(targets,codecs={'Predefined'}).items():
        oid,path=route['owner_id'],route['path']
        if (key not in entries or path not in files or oid not in records
                or targets[oid]['kind']!='ChartOfAccounts' or records[oid]['kind']!='ChartOfAccounts'):
            continue
        text=files[path].decode('utf-8-sig')
        if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
            raise ValueError('Unsafe predefined account XML')
        document,_=xml_namespaces.parse(text)
        requested={node.get('name') for node in document.iter(Q+'ExtDimensionType')}&relevant.keys()
        if requested:
            candidates[key]=oid,requested
    result={}
    for key,(oid,requested) in candidates.items():
        source=read_source({oid,key})
        provider=native_predefined_reader.account_dimension_owner(source[oid],oid,platform)
        provider_record=targets.get(provider)
        if provider_record is None or provider_record['kind']!='ChartOfCharacteristicTypes':
            continue
        reference=targets[oid]['node'].findtext(MD+'Properties/'+MD+'ExtDimensionTypes')
        if reference!='ChartOfCharacteristicTypes.'+provider_record['name']:
            continue
        cells=native_predefined_reader.account_dimension_values(source[key])
        present={identity for values in cells.values() for identity,_ in values}
        found={ref for ref in requested if relevant[ref]['owner_id']==provider and relevant[ref]['before'] in present}
        if any(relevant[ref]['after'] is None for ref in found):
            raise ValueError('Predefined account retains a deleted subkonto name: '+oid)
        if found:
            result[key]=sorted(found)
    return result


def calculation_replacements(values):
    """Translate a calculation item by both its plan and its previous UUID."""
    return {(row['owner_id'],row['before']):(row['owner_id'],row['after']) for ref,row in values.items()
            if metadata_references.reference_name(ref)[0]=='ChartOfCalculationTypes'}


def calculation_source_references(owners,entries,read_source,values):
    """Find source links by native plan and item identities."""
    refs={(row['owner_id'],row['before']):ref for ref,row in values.items()
          if metadata_references.reference_name(ref)[0]=='ChartOfCalculationTypes'}
    if not refs:
        return {}
    suffix=native_predefined_reader.FAMILIES['ChartOfCalculationTypes'][1]
    streams={oid+suffix:oid for oid in owners if oid+suffix in entries}
    if not streams:
        return {}
    original=read_source(streams.keys())
    result={}
    for key,oid in streams.items():
        pairs=native_predefined_reader.calculation_links(original[key],owner_id=oid)
        if found:={refs[pair] for pair in pairs & refs.keys()}:
            result[key]=found
    return result


def calculation_references(records,targets,entries,files,read_source,values):
    """Bind retained calculation links by native pair and submitted item name."""
    names={ref for ref in values if ref.startswith('ChartOfCalculationTypes.')}
    if not names:
        return {}
    plans={oid:row for oid,row in targets.items() if row['kind']=='ChartOfCalculationTypes' and oid in records}
    requested={}
    for key,route in native_asset_owners.routes(plans,codecs={'Predefined'}).items():
        path,oid=route['path'],route['owner_id']
        if key not in entries or path not in files:
            continue
        references,_=xml_metadata_references.read(files[path].decode('utf-8-sig'))
        if matched:={name for name,role in references if role=='DesignTimeRef'} & names:
            requested[key]=oid,path,matched
    source=calculation_source_references({oid for oid,_,_ in requested.values()},entries,read_source,values)
    result={}
    for key,refs in source.items():
        _,path,matched=requested[key]
        found=refs & matched
        if any(values[ref]['after'] is None for ref in found):
            raise ValueError('Predefined calculation resource retains a deleted item: '+path)
        if found:
            result[key]=sorted(found)
    return result


def verify_calculation_stream_retarget(original, compiled, oid, replacements):
    """Prove that the retained resource changed only its linked item UUIDs."""
    def rows(raw):
        return [(identity,name,{section:links for section,(_,links) in tables.items()})
                for identity,name,tables in native_predefined_reader.calculation_items(raw,oid)]

    before=rows(original)
    expected=[(identity,name,{section:tuple(replacements.get(pair,pair) for pair in links)
                              for section,links in tables.items()}) for identity,name,tables in before]
    if expected==before:
        return False
    if rows(compiled)!=expected:
        raise ValueError('Calculation links differ from their verified predefined replacement: '+oid)
    return True


def affected_accounts(values,objects,entries,iter_bodies,read_streams,platform,*,removed=()):
    """Find stored account resources using changed values of their native provider."""
    if not values or platform is None or not platform_profiles.legacy(platform):
        return {}
    providers={}
    for ref,row in values.items():
        if metadata_references.reference_name(ref)[0]=='ChartOfCharacteristicTypes':
            providers.setdefault(row['owner_id'],{})[row['before']]=ref
    if not providers:
        return {}
    kind='ChartOfAccounts'
    account_class=metadata_identifiers.class_id(kind)
    suffix=native_predefined_reader.FAMILIES[kind][1]
    candidates={oid for oid,row in objects.items() if row['class_id']==account_class and oid+suffix in entries}
    affected={}
    for oid,body in iter_bodies(candidates-set(removed)):
        provider=native_predefined_reader.account_dimension_owner(body,oid,platform)
        if provider not in providers:
            continue
        key=oid+suffix
        if entries[key]['owner_id']!=oid:
            raise ValueError('Predefined account resource has another native owner: '+key)
        affected[key]=providers[provider]
    streams=read_streams(affected.keys()) if affected else {}
    result={}
    for key,refs in affected.items():
        rows=native_predefined_reader.account_dimension_values(streams[key])
        present={value for cells in rows.values() for value,_ in cells}
        if used:=present & refs.keys():
            result[key]={refs[value] for value in used}
    return result


def affected_source_resources(values,objects,entries,iter_bodies,read_streams,platform,*,removed=()):
    """Find frozen or addressed predefined streams that use a changed native value."""
    if not values:
        return {}
    accounts=affected_accounts(values,objects,entries,iter_bodies,read_streams,platform,removed=removed)
    calculation_class=metadata_identifiers.class_id('ChartOfCalculationTypes')
    plans={oid for oid,row in objects.items() if row['class_id']==calculation_class and oid not in removed}
    calculations=calculation_source_references(plans,entries,read_streams,values)
    return accounts|calculations


def resource_retarget_plan(routes):
    """Put inferred predefined routes in their reviewed fields."""
    result={}
    for kind,field in (('ChartOfAccounts','subkonto_value_retargets'),
                       ('ChartOfCalculationTypes','calculation_value_retargets')):
        suffix=native_predefined_reader.FAMILIES[kind][1]
        if selected:={key:row for key,row in routes.items() if key.endswith(suffix)}:
            result[field]=selected
    for codec,field in XML_RESOURCE_FIELDS.items():
        if selected:={key:dict(owner_id=row['owner_id'],path=row['path'])
                      for key,row in routes.items() if row.get('codec')==codec}:
            result[field]=selected
    return result


def verify_xml_resource_retargets(codecs,proof,source_read,after,*,other_retargets=(),form_types=None):
    """Prove typed substitutions alongside any other verified resource changes."""
    form_types=form_types or {}
    originals=source_read(codecs.keys()) if codecs else {}
    for key,codec in codecs.items():
        values=(proof['changes'][ref] for ref in proof.get('streams',{}).get(key,()))
        redirects={(row['type_id'],row['before']):row['after'] for row in values if row['after'] is not None}
        if not redirects or key not in after:
            raise ValueError('Missing recompiled predefined resource values: '+key)
        if key not in other_retargets:
            metadata_references.verify_native_substitutions(originals[key],after[key],redirects,form=codec=='ManagedForm')
            continue
        # Other reference proofs and whole-file export cover the rest of the stream.
        original=set(metadata_references.resource_value_pairs(codec,originals[key]))
        compiled=set(metadata_references.resource_value_pairs(codec,after[key]))
        types=form_types.get(key,{}).get('types',{})
        expected={(types.get(typ,typ),redirects.get((typ,value),value)) for typ,value in original}
        if not redirects.keys()<=original or compiled!=expected:
            raise ValueError('Compiled resource did not bind its replacement predefined values: '+key)


def verify_retargets(proof,streams,bodies):
    """Check the requested subset. The compiler may prove additional references."""
    if not streams.keys()<=proof.get('streams',{}).keys():
        raise ValueError('Missing verified predefined resource retargeting')
    verified=proof.get('bodies',{})
    if any(verified.get(oid)!=refs for oid,refs in bodies.items()):
        raise ValueError('Missing verified predefined body retargeting')


def proof(records,targets,entries,files,whole,read_source,*,value_files=None,platform=None):
    values=changes(records,targets,entries,files if value_files is None else value_files,read_source)
    if not values:return {}
    bodies=metadata(set(whole)&records.keys()&targets.keys(),read_source,values)
    streams={}
    for key,route in native_asset_owners.routes(targets).items():
        path=route['path']
        if (key not in entries or path not in files or not path.endswith('.xml')
                or route['codec'] in ('Help','Picture','Predefined')):continue
        found=metadata_references.required(files[path].decode('utf-8-sig'))&values.keys()
        if found:streams[key]=sorted(found)
    if platform is not None and platform_profiles.legacy(platform):
        streams.update(account_references(records,targets,entries,files,read_source,values,platform))
        streams.update(calculation_references(records,targets,entries,files,read_source,values))
    return dict(changes=values,bodies=bodies,streams=streams)


def check_retained(proof,objects,after,source_read=None,*,removed=(),rows=None,state=None,final_streams=None,created=None,
                   platform=None,addressed_streams=None,verified_bodies=()):
    """Reject retired predefined references in the final configuration."""
    # A stream-only scope cannot silently change the meaning of an omitted
    # consumer when two names exchange UUIDs, even if both UUIDs survive.
    values={ref:row for ref,row in proof.get('changes',{}).items() if row['retired'] or addressed_streams is not None}
    if not values:return
    affected={row['owner_id'] for row in values.values()}
    direct={oid for oid,refs in proof.get('bodies',{}).items() if values.keys() & refs}
    direct.update(key.split('.',1)[0] for key,refs in proof.get('streams',{}).items() if values.keys() & refs)
    calculation_values={(row['owner_id'],row['before']):ref for ref,row in values.items()
                        if metadata_references.reference_name(ref)[0]=='ChartOfCalculationTypes'}
    characteristic_values={(row['owner_id'],row['before']):ref for ref,row in values.items()
                            if metadata_references.reference_name(ref)[0]=='ChartOfCharacteristicTypes'
                            } if platform is not None and platform_profiles.legacy(platform) else {}
    characteristic_owners={provider for provider,_ in characteristic_values}
    classes=metadata_identifiers.class_labels()
    created=created or {}
    consumers=dict(created)
    for oid,docs in objects.items():
        if oid in removed:continue
        kind=classes.get(native.val(docs[0][2]),'')
        if (oid in direct or calculation_values and kind=='ChartOfCalculationTypes'
                or characteristic_values and kind=='ChartOfAccounts' and rows is None
                or affected & native.metadata_relations(docs[0][14]).keys()):
            if state is not None and rows.get(oid)!=state['objects'].get(oid):
                raise ValueError('Retained predefined consumer changed; refresh the source: '+oid)
            consumers[oid]=kind
    final_streams=final_streams or {}
    resources={}
    for oid,kind in consumers.items():
        if kind.endswith('Form'):
            key=oid+'.0'
        elif kind=='BusinessProcess':
            key=oid+'.7'
        elif kind=='ChartOfCalculationTypes' and calculation_values:
            key=oid+'.2'
        elif kind=='ChartOfAccounts' and characteristic_values:
            key=oid+'.9'
        else:
            continue
        streams=final_streams.get(oid)
        if streams is None:streams=rows[oid]['externals'] if rows is not None and oid not in created else after
        if key in streams or (addressed_streams is not None and key in addressed_streams):resources[oid]=(kind,key)
        elif kind.endswith('Form'):raise ValueError('Retained predefined consumer lacks its form interface: '+oid)
    missing=(consumers.keys()|{key for _,key in resources.values()})-after.keys()
    missing_created={key for key in missing if key.partition('.')[0] in created}
    if missing_created:
        raise ValueError('New predefined consumer missing from final CF: '+min(missing_created))
    if missing and source_read is None:raise ValueError('Predefined consumer missing from final CF: '+min(missing))
    prior=source_read(missing) if missing else {}
    for oid in consumers:
        found=set(references(native.Parser(after.get(oid,prior.get(oid)).decode('utf-8-sig')).documents(),values))
        if oid in verified_bodies:
            # A proved swap can retain both UUIDs, with each at its new typed slot.
            found={ref for ref in found if values[ref]['retired']}
        if oid in resources:
            body_refs=found.copy()
            kind,key=resources[oid];raw=after.get(key,prior.get(key))
            if kind.endswith('Form') or kind=='BusinessProcess':
                codec='Flowchart' if kind=='BusinessProcess' else 'ManagedForm'
                found.update(xml_resource_references(codec,raw,values))
            elif kind=='ChartOfAccounts':
                provider=native_predefined_reader.account_dimension_owner(after.get(oid,prior.get(oid)),oid,platform)
                if provider in characteristic_owners:
                    pairs={(provider,value) for cells in native_predefined_reader.account_dimension_values(raw).values()
                           for value,_ in cells}
                    found.update(characteristic_values[pair] for pair in pairs & characteristic_values.keys())
            else:
                pairs=native_predefined_reader.calculation_links(raw,owner_id=oid)
                found.update(calculation_values[pair] for pair in pairs & calculation_values.keys())
            if addressed_streams is not None and key in addressed_streams:
                # The submitted whole stream was already checked against its target XML.
                found=body_refs|{ref for ref in found if values[ref]['retired']}
        displaced={ref for ref in found if not values[ref]['retired']}
        if displaced:
            raise ValueError('Retained native content requires predefined rebinding in a full CFE: '+oid+'; '+','.join(sorted(displaced)))
        if found:raise ValueError('Final native content references retired predefined values: '+oid+'; '+','.join(sorted(found)))
