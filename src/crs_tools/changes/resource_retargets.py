"""Prove resource rebinding against both XML names and native stream identities."""

def resource_retarget_proof(role,path,raw,replacements,read_native):
    from crs_tools.changes.external_dependencies import direct_resource_references, form_ids
    from crs_tools.changes.xml_metadata_references import read as xml_references, replacement_names

    if role=='rights':
        from crs_tools.changes import partial_role_rights
        names = partial_role_rights.target_names(path,raw)
    else:
        references,_ = xml_references(raw.decode('utf-8-sig'))
        names = replacement_names(references,style_items=role in (
            'style','appearance-template','dcs-schema','managed-form','flowchart','graphical-template'))
    candidates = {old:(new,qualified) for old,(new,qualified) in replacements.items() if qualified in names}
    if not candidates:
        return {}
    native = read_native()
    if role=='appearance-template':
        from crs_tools.formats import schema_content

        direct,by_name = schema_content.reference_values(native,appearance=True)
        styles = {qualified.removeprefix('StyleItem.'):old
                  for old,(_,qualified) in candidates.items() if qualified.startswith('StyleItem.')
                  and qualified.removeprefix('StyleItem.') in by_name and old not in direct}
        if not styles:return {}
        return dict(path=path,role=role,style_names=styles,
                    references={old:candidates[old][0] for old in styles.values()})
    if role=='dcs-schema':
        from crs_tools.formats import schema_content

        links = schema_content.references(native)
    elif role=='managed-form':
        links = form_ids(native)
    else:
        links = direct_resource_references(role,native)
    pairs = {old:new for old,(new,_) in candidates.items() if old in links}
    return dict(path=path,role=role,references=pairs) if pairs else {}


def verify_reference_retargets(proofs,before,after):
    from crs_tools.changes.external_dependencies import direct_resource_references

    for key,proof in proofs.items():
        pairs = proof['references']
        role = proof['role']
        if role=='appearance-template':
            from crs_tools.formats import schema_content

            old_styles = proof['style_names']
            direct,names = schema_content.reference_values(before[key],appearance=True)
            final_direct,final_names = (direct,names) if before[key]==after[key] else schema_content.reference_values(after[key],appearance=True)
            original = direct | {old_styles[name] for name in names & old_styles.keys()}
            compiled = final_direct | {pairs[old_styles[name]] for name in final_names & old_styles.keys()}
        elif role=='dcs-schema':
            from crs_tools.formats import schema_content

            original = schema_content.references(before[key]) & pairs.keys()
            compiled = schema_content.references(after[key]) & (pairs.keys() | set(pairs.values()))
        elif role in ('flowchart','graphical-template'):
            original = direct_resource_references(role,before[key]) & pairs.keys()
            compiled = direct_resource_references(role,after[key]) & (pairs.keys() | set(pairs.values()))
        else:
            original = direct_resource_references(role,before[key])
            compiled = direct_resource_references(role,after[key])
        if not pairs.keys() <= original or compiled != ((original-pairs.keys())|set(pairs.values())):
            raise ValueError('Compiled resource did not bind its replacement references: '+key)
