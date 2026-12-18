"""Use a verified main CF to supply inherited fields omitted from CFE XML."""
from contextlib import ExitStack
from copy import deepcopy

from crs_tools.metadata import native_identity
from crs_tools.changes import extension_image
from crs_tools.changes import extension_data
from crs_tools.changes import extension_registration
from crs_tools.changes import extension_task_addressing
from crs_tools.formats.native_metadata import splice
from crs_tools.metadata.native_object_profiles import common_path
from crs_tools.metadata.native_inline import at as native_at
from crs_tools.formats import cf_records
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import metadata_targets
from crs_tools.metadata import native_configuration_reader
from crs_tools.metadata import native_features
from crs_tools.metadata.forms import native_form_roles
from crs_tools.metadata.forms.native_form_profiles import role_profiles
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_collections
from crs_tools.metadata import native_object_reader
from crs_tools.changes import native_references
from crs_tools.metadata import native_tabular
from crs_tools.changes import native_type_set_export
from crs_tools.repository import cf_versions
from crs_tools.changes import xml_compare


SEARCH_COMPANION_PATHS={'Catalog':(1,43),'Document':(1,30)}
INLINE_DATA_GROUPS=('Attribute','TabularSection')
INLINE_ADOPTION_DEFAULTS={
    'IntegrationServiceChannel':{'MessageDirection':'Send','ReceiveMessageProcessing':'','Transactioned':'false'},
}
ATTRIBUTE_ADOPTION_MARKERS={('0',2):None,('3',7):None,('4',7):4,('6',7):4,('6',8):5,('8',5):4}
TABLE_ADOPTION_STATES={('0',2):True,('1',3):False,('2',3):True,('2',4):True}


class MainCF:
    """Keep the main CF index and membership for one preparation."""

    def __init__(self,path,platform):
        self.path=path
        self.platform=platform
        self._stamp=extension_image.stamp(path.stat())
        self._resources=ExitStack()
        self._read=None
        self._members=None
        self._root=None
        self._versions=None

    def __enter__(self):
        return self

    def __exit__(self,exc_type,error,traceback):
        result=self._resources.__exit__(exc_type,error,traceback)
        if exc_type is None:
            self._require_unchanged()
        return result

    def _require_unchanged(self):
        try:
            stamp=extension_image.stamp(self.path.stat())
        except FileNotFoundError:
            stamp=None
        if stamp!=self._stamp:
            raise ValueError('Main CF changed during preparation')

    def _open(self):
        self._require_unchanged()
        self._read=self._resources.enter_context(cf_records.open_cf_records(self.path,file_backed=True))
        root=str(cf_records.root_identity(self._read('root')[1]))
        root_body=self._read(root)[1]
        self._root=root,root_body
        documents=native.Parser(root_body.decode('utf-8-sig')).documents()
        members=native_configuration_reader.stored_collections(documents,root,self.platform)
        self._members={cls:frozenset(ids) for cls,ids in members.items()}

    def body(self,base,kind):
        if self._read is None:
            self._open()
        if base not in self._members.get(metadata_identifiers.class_id(kind),()):
            raise ValueError('Main CF does not register the adopted '+kind+': '+base)
        return self._read(base)[1]

    def verify_xdto(self,key,name,namespace,schema):
        body=self.body(key,'XDTOPackage')
        docs=native.Parser(body.decode('utf-8-sig')).documents()
        common=native_identity.common_identity(docs,key,name)
        field=extension_registration.xdto_namespace_field(docs,common)
        if field is None or field.value!=namespace:
            raise ValueError('Main CF namespace differs from the adopted XDTO: '+key)
        if schema is not None:
            registered=self._read(key+'.0')[1]
            if registered!=schema and xml_compare.document(registered.decode('utf-8-sig'))!=xml_compare.document(
                    schema.decode('utf-8-sig')):
                raise ValueError('Local XDTO schema differs from the adopted package in main CF: '+key)

    def inherited_reference_lists(self,body,layout):
        """Validate references stored in the main configuration for an adopted object."""
        for field,rule in layout.get('reference_lists',{}).items():
            if not rule.get('inherited_in_cfe'):
                continue
            path=rule['path']
            row=native_at(body,path)
            references=native_object_reader.metadata_reference_list_values(row)
            classes=tuple(metadata_identifiers.class_id(kind) for kind in rule['target'])
            if len(set(references))!=len(references):
                raise ValueError('Main CF '+field+' contains duplicate references')
            for oid in references:
                if not any(oid in self._members.get(cls,()) for cls in classes):
                    raise ValueError('Main CF '+field+' references an unregistered object: '+oid)
            yield field,path,row

    def inherited_assignments(self,documents,oid,kind,layout):
        targets=layout.get('inherited_assignments',{})
        if not targets:
            return
        assignments=native_object_reader.declaration_assignment_fields(documents,oid,kind)
        for field,target in targets.items():
            atom=assignments[field]
            value=native.val(atom).lower()
            if target=='AddressingAttribute':
                registered=extension_task_addressing.native_rows(documents,oid)
            else:
                registered=self._members.get(metadata_identifiers.class_id(target),())
            if value!=native.ZERO and value not in registered:
                raise ValueError(f'Main CF {kind}.{field} references an unregistered {target}: {value}')
            yield field,atom

    def inherited_addressing(self,documents,oid,assignments):
        """Check that the assigned main register owns every linked dimension."""
        rows=extension_task_addressing.native_rows(documents,oid)
        if any(not is_own_identity(row.common) for row in rows.values()):
            raise ValueError('Main CF Task addressing attribute is not owned by the task: '+oid)
        used={native.val(row.slot) for row in rows.values()}-{native.ZERO}
        if used:
            register=native.val(assignments['Addressing'])
            if register==native.ZERO:
                raise ValueError('Main CF Task has dimensions without an addressing register: '+oid)
            kind='InformationRegister'
            docs=native.Parser(self.body(register,kind).decode('utf-8-sig')).documents()
            groups=extension_data.verified_data_collections(
                docs,('Dimension',),None,extension_data.data_layout(kind,self.platform),register,kind)
            registered={native_features.attribute_id(row) for row in groups['Dimension'][2:]}
            if not used<=registered:
                raise ValueError('Main CF Task addressing dimension is outside its register: '+min(used-registered))
        return rows

    def reference_type_ids(self,wanted):
        """Find the requested TypeIds among registered main configuration providers."""
        if not wanted:
            return set()
        if self._read is None:
            self._open()
        root,root_body=self._root
        available={oid for collection in self._members.values() for oid in collection}

        def read(oid):
            return root_body if oid==root else self._read(oid)[1]

        direct=native_type_set_export.registered_direct_references(read,root,available,self.platform,wanted)
        remaining=wanted-direct.keys()
        if not remaining:
            return set(direct)
        defined=native_type_set_export.registered_type_sets(read,root,available,self.platform,remaining)
        return direct.keys()|defined.keys()

    def scoped_members(self,base,kind):
        body=self.body(base,kind)
        root,root_body=self._root
        documents=native.Parser(root_body.decode('utf-8-sig')).documents()
        language,_=native_configuration_reader.default_language_field(documents,root,self.platform)
        scoped=native_collections.project_members(body,base,kind,self.platform,{})
        layout=extension_data.data_layout(kind,self.platform)
        text=scoped.decode('utf-8-sig')
        documents=native.Parser(text).documents()
        if kind=='Task':
            assignments=dict(self.inherited_assignments(documents,base,kind,layout))
            extension_task_addressing.project_inherited(documents,base,self.inherited_addressing(documents,base,assignments))
            for atom in assignments.values():
                atom.value=native.ZERO
            scoped=native.native_body_bytes(documents)
            text=scoped.decode('utf-8-sig')
            documents=native.Parser(text).documents()
        edits=[(row.start,row.end,'{0,0}') for _,_,row in self.inherited_reference_lists(documents[0],layout)
               if len(row)>2]
        if kind!='Task':
            edits.extend((atom.start,atom.start+len(atom.value),native.ZERO)
                         for _,atom in self.inherited_assignments(documents,base,kind,layout)
                         if atom.value!=native.ZERO)
        declared=set(extension_data.data_collections(kind))
        groups=extension_data.verified_data_collections(
            documents,tuple(group for group in INLINE_DATA_GROUPS if group in declared),None,layout,base,kind)
        for field in inline_attributes(groups):
            pattern=native_features.attribute_pattern(field)
            projected=compiler_pattern(pattern)
            if len(projected)!=len(pattern):
                edits.append((pattern.start,pattern.end,native.render(projected)))
        scoped=splice(scoped,text,edits)
        members={base:scoped}
        if language is not None:
            members[language]=self.body(language,'Language')
        members[root]=native_collections.project_root_members(root_body,root,self.platform,members)
        members['root']=native.text_bytes([[native.atom(2),native.atom(root)]])
        members['version']=self._read('version')[1]
        if self._versions is None:
            self._versions=cf_versions.versions(self._read('versions')[1])
        members['versions']=cf_versions.version_bytes(
            {key:value for key,value in self._versions.items() if key in members or key in ('','versions')})
        return members


def standard_search_fields(value,layout):
    """Recognize the counted list of built-in search fields without custom attributes."""
    refs=layout['field_references']
    if (not isinstance(value,list) or len(value)<2
            or not native_object_reader.plain_token(value[0],'0')
            or not native_object_reader.plain_token(value[1],str(len(value)-2))):
        return False
    fields=layout['field_lists']['InputByString'].get('standard_fields',refs['standards'])
    valid={native.render([native.atom('#',quoted=True),native.atom(refs['type_id']),
                         [native.atom(refs['standards'][name]['code'])]]) for name in fields}
    observed={native.render(item) for item in value[2:]}
    return len(observed)==len(value)-2 and observed<=valid


def scalar_in_domain(value,rule):
    if not native_object_reader.plain_token(value):
        return False
    if 'integer' not in rule:
        return value.value in {str(code) for code in rule['values'].values()}
    return (value.value.isascii() and value.value.isdecimal() and len(value.value)<=10
            and rule['integer']['min']<=int(value.value)<=rule['integer']['max'])


def project_form_assignments(main,target,base,key,kind,main_forms,local_forms):
    roles=role_profiles()[kind]['properties']
    inherited=native_form_roles.assignment_atoms(main,kind,base,roles)
    local=native_form_roles.assignment_atoms(target,kind,key,roles)
    if inherited.keys()!=local.keys():
        raise ValueError(kind+' form assignment layouts differ: '+key)
    for role,field in inherited.items():
        if field.value!=native.ZERO and field.value not in main_forms:
            raise ValueError('Main CF '+kind+' form role is outside its registered forms: '+role+' '+base)
        if local[role].value!=native.ZERO and local[role].value not in local_forms:
            raise ValueError('Extension '+kind+' form role is outside its registered forms: '+role+' '+key)
        field.value=local[role].value


def project_main_collections(main,target,base,key,kind,layout):
    """Compare using independent main and extension stored collections."""
    profiles={name:(metadata_identifiers.class_id(rule['kind']),rule['slot'])
              for name,rule in layout['child_collections'].items()}
    classes={cls for cls,_ in profiles.values()}
    inherited,local=(native_object_reader.stored_collections(documents,kind,classes)
                     for documents in (main,target))
    for collection,(cls,slot) in profiles.items():
        if cls not in inherited or cls not in local:
            raise ValueError('Missing native '+kind+' '+collection+' collection: '+key)
        main_members=set(inherited[cls])
        local_members=set(local[cls])
        shared=main_members&local_members
        if shared:
            raise ValueError('Local '+kind+' '+collection+' UUID already belongs to the main '+kind+': '+min(shared))
        for documents,ids in ((main,inherited[cls]),(target,local[cls])):
            registered=[native.atom(cls),native.atom(len(ids)),*(native.atom(oid) for oid in ids)]
            if native.render(documents[0][slot])!=native.render(registered):
                raise ValueError(kind+' '+collection+' differs from the expected native collection: '+key)
        if collection=='Form' and (main_members or local_members) and kind in role_profiles():
            project_form_assignments(main,target,base,key,kind,main_members,local_members)
        main[0][slot]=target[0][slot]


def is_own_identity(common):
    return native.render(common[5:])=='{0,0,'+native.ZERO+',0}'


def inline_attributes(collections):
    yield from collections.get('Attribute',())[2:]
    for section in collections.get('TabularSection',())[2:]:
        yield from native_tabular.attributes(section)


def compiler_pattern(pattern):
    """Keep primitive alternatives in a scoped declaration that cannot name main types."""
    return [pattern[0],*(arm for arm in pattern[1:] if native_type_set_export.reference(arm) is None)]


def inherited_data_groups(kind):
    structured=tuple(group for group in extension_data.data_collections(kind) if group in INLINE_ADOPTION_DEFAULTS)
    if structured:
        return structured
    return (*INLINE_DATA_GROUPS,'AddressingAttribute') if kind=='Task' else INLINE_DATA_GROUPS


def project_main_data(main,target,base,key,kind,layout):
    """Compare using the extension collections after checking both namespaces."""
    groups=inherited_data_groups(kind)
    inherited=extension_data.verified_data_collections(main,groups,None,layout,base,kind)
    local=extension_data.verified_data_collections(target,groups,None,layout,key,kind)
    duplicates=set(native_features.features(main[0],layout)).intersection(native_features.features(target[0],layout))
    if duplicates:
        raise ValueError('Local '+kind+' feature UUID already belongs to the main '+kind+': '+min(duplicates))
    sections=local['TabularSection'][2:]
    identities=[native_tabular.common(section) for section in sections]
    identities.extend(native_identity.common_identity(attr,native_features.attribute_id(attr))
                      for attr in inline_attributes(local))
    if kind=='Task':
        identities.extend(row.common for row in extension_task_addressing.native_rows(target,key).values())
    if any(not is_own_identity(common) for common in identities):
        raise ValueError('Inherited '+kind+' data requires own local rows: '+key)
    for group,row in inherited.items():
        row[1:]=local[group][1:]


def adopt_inline_rows(main,local,group,bindings,matched,*,form_owner_state=True,table_owner_state=False,rule=None):
    """Verify inherited row data before applying the extension registration."""
    previous={native_features.data_entry_uuid(row,group,rule):row for row in main[2:]}
    for row in local[2:]:
        oid=native_features.data_entry_uuid(row,group,rule)
        if oid not in bindings:
            continue
        base=bindings[oid]
        error='Compiled '+group+' does not preserve the inherited native row: '+oid
        if base not in previous or oid in matched:
            raise ValueError(error)
        if rule is not None and group in INLINE_ADOPTION_DEFAULTS:
            old=native_identity.common_identity(previous[base],base)
            common=native_identity.common_identity(row,oid,native.val(old[2]))
            if not (is_own_identity(old) and is_own_identity(common)):
                raise ValueError(error)
            extension_registration.register_adoption(common,base,{
                extension_registration.FORM_OWNER_ADOPTION_STATE:3,
                extension_registration.BASE_OBJECT_STATE:2})
            matched.add(oid)
            continue
        expected=deepcopy(previous[base])
        shape=native.val(row[0][0]),len(row[0])
        marker=None
        activate=form_owner_state
        inherited_pattern=None
        if group in ('Attribute','AddressingAttribute'):
            if group=='Attribute' and shape not in ATTRIBUTE_ADOPTION_MARKERS:
                raise ValueError(error)
            marker=ATTRIBUTE_ADOPTION_MARKERS[shape] if group=='Attribute' else None
            old=native_identity.common_identity(expected,base)
            common=native_identity.common_identity(row,oid)
            if marker is not None and not native_object_reader.plain_token(row[0][marker],'1'):
                raise ValueError(error)
            expected[0][1][1][1]=common
            pattern=native_features.attribute_pattern(expected)
            projected=compiler_pattern(pattern)
            if len(projected)!=len(pattern):
                inherited_pattern=pattern[:]
                pattern[:]=projected
        else:
            if shape not in TABLE_ADOPTION_STATES:
                raise ValueError(error)
            activate=TABLE_ADOPTION_STATES[shape] or table_owner_state
            old=native_tabular.common(expected)
            common=native_tabular.common(row)
            adopt_inline_rows(native_tabular.attribute_row(expected),native_tabular.attribute_row(row),
                              'Attribute',bindings,matched,form_owner_state=activate)
            expected[0][1][1:5]=row[0][1][1:5]
            expected[0][1][5][1]=common
            expected[2]=row[2]
        if (old[2].value!=common[2].value or not is_own_identity(old)
                or native.render(expected)!=native.render(row)):
            raise ValueError(error)
        flags={}
        if activate:
            flags[extension_registration.FORM_OWNER_ADOPTION_STATE]=3
        flags[extension_registration.BASE_OBJECT_STATE]=2
        extension_registration.register_adoption(common,base,flags)
        if marker is not None:
            row[0][marker]=native.atom(0)
        if inherited_pattern is not None:
            native_features.attribute_pattern(row)[:]=inherited_pattern
        matched.add(oid)


def adopt_inline_data(source,body,key,base,kind,bindings):
    """Register verified fields and tables on a freshly adopted owner."""
    layout=extension_data.data_layout(kind,source.platform)
    documents=native.Parser(body.decode('utf-8-sig')).documents()
    inherited=native.Parser(source.body(base,kind).decode('utf-8-sig')).documents()
    if kind=='Task':
        assignments=dict(source.inherited_assignments(inherited,base,kind,layout))
        extension_task_addressing.project_inherited(inherited,base,source.inherited_addressing(inherited,base,assignments))
    groups=inherited_data_groups(kind)
    main,local=(extension_data.verified_data_collections(
        rows,groups,None,layout,oid,kind) for rows,oid in ((inherited,base),(documents,key)))
    matched={key}
    for group in groups:
        adopt_inline_rows(main[group],local[group],group,bindings,matched,
                          table_owner_state=layout.get('table_adoption_with_owner_state',False),
                          rule=layout.get('structured_collections',{}).get(group))
    if matched!=bindings.keys():
        raise ValueError('Compiled inline data omitted an adoption: '+min(bindings.keys()-matched))
    return native.native_body_bytes(documents)


def restore(source,body,key,base,documents,common,platform,kind):
    """Preserve inherited data only where the two native bodies account for every difference."""
    name=native.val(common[2])
    layout=extension_data.data_layout(kind,platform)
    inherited=source.body(base,kind)
    inherited_docs=native.Parser(inherited.decode('utf-8-sig')).documents()
    main_common=native_identity.common_identity(inherited_docs,base,name)
    error='Main CF has an unsupported inherited '+kind+' layout or values: '+base
    if not is_own_identity(main_common):
        raise ValueError(error)
    cls=metadata_identifiers.class_id(kind)
    types=[]
    for raw,oid in ((inherited,base),(body,key)):
        identity=metadata_targets.Target(oid,cls,None,None,name)
        types.append(native_references.generated_ids(raw,identity,layout))
    if types[0]!=types[1] and set(types[0])&set(types[1]):
        raise ValueError(error)

    if kind=='Report':
        variant=native_form_roles.report_variant_layout(inherited_docs,documents)
        if variant is not None:
            previous,compiled,_=variant
            compiled[0]=previous[0]
            compiled.append(native.atom(native.ZERO))
    assignments=dict(source.inherited_assignments(inherited_docs,base,kind,layout))
    if kind=='Task':
        rows=source.inherited_addressing(inherited_docs,base,assignments)
        extension_task_addressing.project_inherited(inherited_docs,base,rows)
        companions=extension_task_addressing.inherited_companion_atoms(documents,key)
        if any(native.val(atom)!=native.ZERO for atom in companions):
            raise ValueError('Compiled adopted Task has local addressing companions: '+key)
    project_main_collections(inherited_docs,documents,base,key,kind,layout)
    project_main_data(inherited_docs,documents,base,key,kind,layout)
    original,target=inherited_docs[0],documents[0]
    for field,path,row in source.inherited_reference_lists(original,layout):
        local=native_at(target,path)
        if native_object_reader.metadata_reference_list_values(local):
            raise ValueError('Compiled adopted '+kind+' has a local '+field+' list: '+key)
        row[:]=local
    for field,atom in assignments.items():
        local=native_object_reader.declaration_assignment_fields(documents,key,kind)[field]
        if not native_object_reader.plain_token(local,native.ZERO):
            raise ValueError(f'Compiled adopted {kind} has a local {field} assignment: {key}')
        atom.value=native.ZERO
    slots=layout['generated_slots']
    if 'this_node_slot' in layout:
        slot=layout['this_node_slot']
        main_this,local_this=(native_identity.identifier(native.val(body[1][slot])) for body in (original,target))
        if any(value in (native.ZERO,base,key,*types[0],*types[1]) for value in (main_this,local_this)):
            raise ValueError(error)
        slots=[*slots,slot]
    for slot in slots:
        original[1][slot]=target[1][slot]
    path=common_path(layout)
    native_at(original,path[:-1])[path[-1]]=common

    edits={}
    scalar_paths={tuple(rule['path']):rule for rule in layout.get('scalar_properties',{}).values()}
    search_path=None
    paths=tuple(scalar_paths)
    if kind in SEARCH_COMPANION_PATHS:
        search_path=tuple(layout['field_lists']['InputByString']['path'])
        paths+=search_path,SEARCH_COMPANION_PATHS[kind]
    for path in paths:
        value=native_at(original,path)
        current=native_at(target,path)
        if native.render(value)==native.render(current):
            continue
        if path==search_path:
            valid=standard_search_fields(value,layout)
        elif path in scalar_paths:
            valid=scalar_in_domain(value,scalar_paths[path])
        else:
            # The verified layout keeps this companion after the built-in search list.
            valid=native_object_reader.plain_token(value,'1') and native_object_reader.plain_token(current,'0')
        if not valid:
            raise ValueError(error)
        edits[path]=value
        native_at(original,path[:-1])[path[-1]]=current
    if native.render(original)!=native.render(target):
        raise ValueError(error)
    for path,value in edits.items():
        native_at(target,path[:-1])[path[-1]]=value
    return native.native_body_bytes(documents)
