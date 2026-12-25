"""Bind generated types and form selectors to stationary registered owners."""
from collections import defaultdict
from dataclasses import dataclass,field
from types import SimpleNamespace

from crs_tools.formats import cf_records
from crs_tools.changes import command_name_projection as projection
from crs_tools.changes import external_form_types
from crs_tools.changes import form_reference_paths
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import metadata_type_references as references
from crs_tools.metadata import metadata_type_sets
from crs_tools.metadata.forms import native_form_reader
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_profiles as profiles
from crs_tools.changes import native_owner_paths
from crs_tools.compiler.compiler_report import ExportUnavailable
from crs_tools.changes import native_references
from crs_tools.formats import xml_namespaces


def input_xml(raw,path):
    if path.endswith('/Ext/Form.xml'):
        return projection.interface_xml(raw,path,True)
    if not path.endswith('.xml') or '/Ext/' in path or b'MetaDataObject' not in raw:
        return None
    text=raw.decode('utf-8-sig')
    root,scopes=xml_namespaces.parse(text)
    if root.tag=='{'+xml_namespaces.MD+'}MetaDataObject':
        return text,root,scopes,[]


def type_slots(xml):
    """Only direct generated types. Field paths still require their own evidence."""
    _,root,scopes,_=xml
    def declared(node):
        return {references.declared_type(item,scopes) for item in node.iter()
                if item.tag in (external_form_types.CORE+'Type',external_form_types.CORE+'TypeSet')}
    aliases=declared(root)
    if not aliases:return
    q=native_form_reader.Q
    crossed={(node.text or '').partition('.')[0].partition('[')[0] for node in root.iter(q+'DataPath')
             if '.' in (node.text or '') or '[' in (node.text or '')}
    for attribute in root.findall(q+'Attributes/'+q+'Attribute'):
        if attribute.get('name') in crossed:
            aliases.difference_update(declared(attribute))
    for alias in aliases-{None}-metadata_type_sets.profile().keys():
        try:definition=references.reference_definition(alias)
        except ValueError:continue  # Leave other compiler-supported types on the declaration path.
        kind,name,category,*section=definition
        if len(profiles.generated_owner_chain(kind))!=1 or external_form_types.external(alias):continue
        yield alias,kind,name,category,*section


def owner_names(xml):
    names={(kind,name) for _,kind,name,_ in projection.stored_slots(xml)} | {
        (profiles.xml_kind(kind),name) for _,kind,name,*_ in type_slots(xml)}
    if main:=form_reference_paths.main_fields(xml):
        names.add((profiles.xml_kind(main[1]),main[2]))
    return names


def linked_slots(main,oid,raw,path):
    """Only direct reference types of declared attributes and table columns."""
    from crs_tools.changes import form_attribute_types

    xml=input_xml(raw,path)
    if not xml or len(xml[1])!=1 or xml[1][0].get('uuid')!=oid:
        raise ValueError('Main form owner declaration identity differs: '+path)
    q='{'+xml_namespaces.MD+'}'
    child=q+'ChildObjects/'
    props=q+'Attribute/'+q+'Properties/'+q+'Type'
    declarations=xml[1][0].findall(child+props)+xml[1][0].findall(child+q+'TabularSection/'+child+props)
    aliases={form_attribute_types.single_reference_type(node,xml[2]) for node in declarations}
    return {(profiles.xml_kind(kind),name):(oid,alias,kind,name)
            for alias,kind,name,category,*section in type_slots(xml)
            if alias in aliases and category=='Ref' and not section and (kind,name)!=(main[1],main[2])}


def frozen_links(data,frozen,xml):
    from crs_tools.storage.frozen_inputs import frozen_bytes

    if frozen is None or not (main:=form_reference_paths.main_fields(xml)):return {}
    candidates=[(oid,d['path']) for oid,row in data['objects'].items()
                if row['parent_id']==data['root_id'] and (d:=row['definition'])
                and (d['kind'],d['name'])==(profiles.xml_kind(main[1]),main[2])]
    if len(candidates)!=1:return {}
    oid,path=candidates[0]
    if path not in data['files']:return {}
    return linked_slots(main,oid,frozen_bytes(frozen,path,data['files'][path]),path)


@dataclass
class Bindings:
    selectors: dict=field(default_factory=dict)
    types: dict=field(default_factory=dict)
    fields: form_reference_paths.MainFields=None
    linked: tuple=()

    def compiler_fields(self,path,inputs):
        if self.fields:inputs[path]=self.fields
        for item in self.linked:
            inputs[path,item.alias]=item

    @property
    def crossed(self):
        return {item.owner for item in self.linked if item.chains}

    def bind_index(self,index):
        links={(item.main,item.reference_type):(item.owner,item.fields) for item in self.linked if item.chains}
        return index.with_native_types(self.types,links=links)

    @property
    def feature_owners(self):
        result={target.reference:target.owner for target in self.selectors.values()}
        declarations=list(self.linked)
        if self.fields:declarations.append(self.fields)
        for declaration in declarations:
            for _,oid,_ in declaration.members():
                if oid in result:raise ValueError('Conflicting form feature identity: '+oid)
                result[oid]=declaration.owner
        return result

    @property
    def owners(self):
        return ({target.owner for target in self.selectors.values()} | {owner for _,owner in self.types.values()}
                | {oid for item in self.linked for oid in (item.main,item.owner)})

    def stage(self,raw,xml):
        staged=projection.stage_stored_slots(raw,xml,self.selectors)
        aliases=self.types.keys()-({self.fields.alias} if self.fields else set())
        if not aliases:return staged
        text=external_form_types.project(staged.decode('utf-8-sig'),lambda alias:self.types[alias][0],
                                         accepts=aliases.__contains__)
        return text.encode('utf-8')

    def check_types(self,raw,*,layout=True):
        for item in self.linked:
            item.verify(raw,item.main_type,subset=True)
        if not self.types:return
        nodes=native_form_reader.bundle(raw) if layout else native.Parser(raw.decode('utf-8-sig')).documents()
        actual=references.type_ids(nodes)
        if not {value for value,_ in self.types.values()}<=actual:
            raise ValueError('Compiled type differs from its registered native identity')
        if self.fields:self.fields.verify(raw,self.types[self.fields.alias][0])


def resolve(xml,owners,read,platform,objects=None,*,linked=None):
    def retained(oid,title):
        identity=SimpleNamespace(object_id=oid,name=title)
        features=native_references.feature_ids(objects[oid][0]) if objects is not None else frozenset()
        return native_references.Entry(identity,read(oid),features)

    selectors=projection.form_targets(xml,owners,read,platform,objects)
    types={}
    for alias,kind,name,category,*section in type_slots(xml):
        owner=owners.get(profiles.xml_kind(kind)+'.'+name)
        if not owner:continue
        identity=SimpleNamespace(object_id=owner,name=name)
        raw=read(owner)
        if objects is not None:
            features=native_references.feature_ids(objects[owner][0])
        elif section:
            # Compiler-only input. Packaging rechecks against the current descriptor.
            from crs_tools.metadata import native_tabular
            body=native_references.generated_body(raw)
            features=frozenset(value for row in native_tabular.collection(body,kind)
                               for value in native_tabular.feature_ids(row))
        else:features=frozenset()
        entry=native_references.Entry(identity,raw,features)
        types[alias]=(native_references.reference_type_id(entry,kind,platform,category,*section),owner)
    fields=None
    links=[]
    if main:=form_reference_paths.main_fields(xml):
        alias,kind,name,*_=main
        owner=owners.get(profiles.xml_kind(kind)+'.'+name)
        if owner:
            entry=retained(owner,name)
            fields,type_id=form_reference_paths.bind_main_fields(main,entry,platform,compiler_only=objects is None)
            types[alias]=(type_id,owner)
        elif linked:
            for prefix,(parent,ref,target_kind,title) in linked.items():
                target=owners.get('.'.join(prefix))
                if not target:continue
                if objects is not None and target not in native.metadata_relations(objects[parent][0][14]):
                    raise ValueError('Missing native field owner relation: '+ref)
                proof=form_reference_paths.bind_linked_fields(main,retained(parent,name),retained(target,title),
                                                             target_kind,ref,platform,compiler_only=objects is None)
                if any(item.reference_type==proof.reference_type for item in links):
                    raise ValueError('Ambiguous native field reference: '+ref)
                links.append(proof)
    return Bindings(selectors,types,fields,tuple(links))


def compiler_inputs(data,files,source,platform,*,native_owners=None,field_inputs=None,frozen=None):
    """Resolve hidden top-level owners once for all submitted files."""
    if source is None or not any(row['definition'] is None for row in data['objects'].values()):return files
    inputs={path:xml for path,raw in files.items() if (xml:=input_xml(raw,path)) is not None}
    selectors={kind+'.'+name for xml in inputs.values() for kind,name in owner_names(xml)}
    links={path:frozen_links(data,frozen,xml) for path,xml in inputs.items()}
    selectors.update('.'.join(key) for candidates in links.values() for key in candidates)
    if not selectors:return files
    with cf_records.open_cf_records(source,file_backed=True) as read:
        bindings=native_owner_paths.registered_names(data,read,platform,selectors,label='Form selector')
        if not bindings:return files
        owners={prefix:row['owner_id'] for prefix,row in bindings.items()}
        result=files.copy()
        for path,xml in inputs.items():
            targets=resolve(xml,owners,lambda key:read(key)[1],platform,linked=links[path])
            if native_owners is not None:native_owners.update(targets.owners)
            if field_inputs is not None:targets.compiler_fields(path,field_inputs)
            result[path]=targets.stage(files[path],xml)
        return result


def owner_verifier(data,state,rows,objects,read,platform,*,frozen=None):
    """Share current identities across inputs, but prove each side independently."""
    from functools import lru_cache

    root=data['root_id']
    @lru_cache(maxsize=1)
    def identities():
        result=defaultdict(list)
        for oid,row in data['objects'].items():
            if row['parent_id']!=root or oid not in objects:continue
            header=objects[oid][0]
            result[native.val(header[2]),native.val(header[9])].append(oid)
        return result

    def verify(path,text,raw):
        xml=input_xml(text.encode('utf-8'),path)
        if xml is None:return Bindings()
        hidden={}
        linked=frozen_links(data,frozen,xml)
        for kind,name in owner_names(xml)|linked.keys():
            matches=identities().get((metadata_identifiers.class_id(kind),name),())
            if len(matches)>1:raise ValueError('Ambiguous native reference owner: '+kind+'.'+name)
            if matches and data['objects'][matches[0]]['definition'] is None:
                hidden[kind+'.'+name]=matches[0]
        if not hidden:return Bindings()
        expected=hidden.copy()
        for key,(parent,*_) in linked.items():
            if '.'.join(key) not in hidden:continue
            definition=data['objects'][parent]['definition']
            expected[definition['kind']+'.'+definition['name']]=parent
        ids=set(expected.values())
        if any(key not in rows or rows[key]!=state['objects'].get(key) for key in ids|{root}):
            raise ValueError('Native reference owner version differs from partial source: '+path)
        records=read(ids|{root})
        subset=dict(root_id=root,objects={key:data['objects'][key] for key in records})
        bindings=native_owner_paths.registered_names(subset,lambda key:(None,records[key]),platform,
                                                     expected,label='Form selector',include_represented=True)
        if ({name:row['owner_id'] for name,row in bindings.items()}!=expected
                or any(native.val(objects[key][0][3])!=root for key in ids)):
            raise ValueError('Reference owner differs from its native registration: '+path)
        targets=resolve(xml,hidden,records.__getitem__,platform,objects,linked=linked)
        if targets.selectors:
            names={name:target.reference for name,target in targets.selectors.items()}
            bound={oid for _,oid,_ in projection.bound_form_slots(path,xml[3],raw,names)}
            if bound!=set(names.values()):raise ValueError('Missing native form selector: '+path)
        targets.check_types(raw,layout=path.endswith('/Ext/Form.xml'))
        return targets
    return verify


def scoped_options(options,verify,changed,target,source):
    """Keep original and final type evidence scoped to their own inputs."""
    def bindings(side,prior):
        if side is None:return Bindings()
        if verify is not None:return verify(*side)
        path,_,raw=side
        proof=options.get('_native_input_types',{}).get((path,prior),Bindings())
        proof.check_types(raw,layout=path.endswith('/Ext/Form.xml'))
        return proof

    old=bindings(source,True)
    new=bindings(target,False)
    owners=old.owners|new.owners
    if not owners:return options
    if owners & changed:
        raise ValueError('Reference requires a stationary native owner: '+target[0])
    return dict(options,_source_types=old.bind_index(options['_source_types']),
                _compiled_types=new.bind_index(options['_compiled_types']),
                _native_form_targets={**options.get('_native_form_targets',{}),**old.selectors,**new.selectors})


def source_type_owners(context,form,wanted):
    """Find concrete TypeIds in linked root members before exporting the source layout."""
    links=native.metadata_relations(context.objects[form][0][14])
    kinds=metadata_identifiers.class_labels()
    candidates={owner:kinds.get(row['class_id']) for owner in links
                if (row:=context.rows.get(owner)) and row['parent_id']==context.root and owner!=form}
    candidates={owner:kind for owner,kind in candidates.items()
                if kind in profiles.profiles() and profiles.reference_types(kind)}
    context.load_bodies(candidates)
    found={}
    for owner,kind in candidates.items():
        name=native.val(context.objects[owner][0][9])
        identity=SimpleNamespace(object_id=owner,name=name)
        try:
            features=native_references.feature_ids(context.objects[owner][0])
            entry=native_references.Entry(identity,context.image[owner],features)
            values=native_references.known_generated_ids(entry,kind,context.request['platform'],types_only=True)
        except ValueError:
            continue  # Keep the ordinary XML check for an unrecognized owner layout.
        for value in wanted.intersection(values):
            if found.setdefault(value,owner)!=owner:raise ValueError('Ambiguous native form type identity: '+value)
    native_owner_paths.registered_owners(context,set(found.values()),label='Form type')
    return found


def addressed(selection,path,raw,*,source_owners=None):
    """Bind direct types of new declarations without exporting their owners."""
    xml=input_xml(raw,path)
    if xml is None:return raw
    pending={}
    context=selection.context
    main=form_reference_paths.main_fields(xml)
    candidates=owner_names(xml)
    direct=set()
    if source_owners is None and not path.endswith('/Ext/Form.xml') and xml[1][0].get('uuid') in selection.new:
        direct={(profiles.xml_kind(kind),name) for _,kind,name,category,*section in type_slots(xml)
                if category=='Ref' and not section}
    linked={}
    while candidates:
        kind,name=candidates.pop()
        owners=[oid for oid in selection.by_name.get(name,()) if kind in selection.kinds[oid]
                and selection.data['objects'][oid]['parent_id']==context.root]
        if len(owners)!=1:
            continue
        owner,=owners
        if owner in selection.selected or owner in selection.retained or owner not in context.rows:
            continue
        definition=context.data['objects'][owner]['definition']
        if not definition or definition!=selection.data['objects'][owner]['definition']:
            continue
        is_main=main and (kind,name)==(profiles.xml_kind(main[1]),main[2])
        if (not path.endswith('/Ext/Form.xml') and (kind,name) not in direct) or is_main or (kind,name) in linked:
            if owner not in selection.unavailable_types:
                try:context.declaration(owner)
                except ExportUnavailable:selection.unavailable_types.add(owner)
                else:
                    if is_main:
                        linked=linked_slots(main,owner,selection.text(owner).encode('utf-8'),definition['path'])
                        candidates.update(linked)
                    pending.pop(owner,None)
                    continue
        pending[owner]=kind+'.'+name
    missing=pending.keys()-selection.selector_owners.keys()
    missing.update(value[0] for key,value in linked.items() if '.'.join(key) in pending.values()
                   and value[0] not in selection.selector_owners)
    selection.selector_owners.update(native_owner_paths.registered_owners(context,missing,label='Form command'))
    for owner,prefix in pending.items():
        if selection.selector_owners[owner]!=prefix:
            raise ValueError('Form command differs from its native registration: '+prefix)
    targets=resolve(xml,{prefix:owner for owner,prefix in pending.items()},lambda key:context.read({key})[key],
                         context.request['platform'],context.objects,linked=linked)
    selection.form_targets.update(targets.selectors)
    if targets.types or targets.linked:selection.input_types[path,source_owners is not None]=targets
    if source_owners is not None:
        source_owners.update(pending)
        return raw
    targets.compiler_fields(path,selection.field_inputs)
    return targets.stage(raw,xml)
