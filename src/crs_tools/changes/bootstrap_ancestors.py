"""Temporary compiler declarations for the root and native subsystem ancestors."""
from xml.etree import ElementTree as E

from crs_tools.metadata import native_identity
from crs_tools.formats import xml_namespaces
from crs_tools.formats.xml_qnames import MD, XR
from crs_tools.formats import cf_records
from crs_tools.repository import metadata_context
from crs_tools.metadata import metadata_structure
from crs_tools.metadata import native_configuration_reader
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_reader
from crs_tools.repository import cf_versions
from crs_tools.runtime.platform_profiles import version_parts


def subsystem_context(data,source,platform,targets,submitted):
    """Supply only verified registration context, never replacement bodies."""
    if source is None:return data,submitted,{}
    objects=data['objects'];root=data['root_id'];scope=set()
    for oid in sorted(targets):
        chain=set()
        parent=oid
        while parent!=root and parent not in scope:
            if parent in chain or parent not in objects:
                raise ValueError('Invalid native subsystem ancestry: '+oid)
            chain.add(parent)
            parent=objects[parent]['parent_id']
        scope.update(chain)
    missing={oid for oid in scope if objects[oid]['definition'] is None}
    if not missing:return data,submitted,{}

    cls=metadata_structure.profile('Subsystem')['class_id']
    unsupported={oid for oid in missing if objects[oid]['class_id']!=cls}
    if unsupported:
        raise ValueError('Required compilation-context declaration is unavailable: '+min(unsupported))
    if missing & set(targets):
        raise ValueError('Cannot edit a subsystem without a source declaration')
    parents={objects[oid]['parent_id'] for oid in missing}
    needed=parents|missing
    registered={oid:set() for oid in needed}
    for oid,row in objects.items():
        parent=row['parent_id']
        if parent in registered and row['class_id']==cls:registered[parent].add(oid)

    proofs={};members={};names={}
    with cf_records.open_cf_records(source,file_backed=True) as read:
        for oid in sorted(needed):
            raw=read(oid)[1]
            docs=native.Parser(raw.decode('utf-8-sig')).documents()
            if oid==root:
                groups=native_configuration_reader.stored_collections(docs,root,platform)
            else:
                if objects[oid]['class_id']!=cls:
                    raise ValueError('Native subsystem ancestor has an unexpected parent class: '+oid)
                identity=native_identity.common_identity(docs,oid)
                name=names[oid]=native.val(identity[2])
                groups=native_object_reader.stored_collections(docs,'Subsystem',(cls,))
                if oid in missing:
                    proofs[oid]=dict(name=name,parent_id=objects[oid]['parent_id'],class_id=cls,
                        body_sha256=cf_versions.digest(raw))
                elif objects[oid]['definition']['name']!=name:
                    raise ValueError('Native subsystem ancestor name differs from coverage: '+oid)
            members[oid]=tuple(groups.get(cls,()))
            if set(members[oid])!=registered[oid]:
                raise ValueError('Native subsystem registration differs from coverage: '+oid)

    from crs_tools.changes.native_owner_paths import compiler_properties, stored_path
    paths={root:'Configuration.xml'}

    def path_for(oid):
        if oid in paths:return paths[oid]
        definition=objects[oid]['definition']
        parent=objects[oid]['parent_id']
        if oid not in missing and parent not in missing:
            return definition['path']
        if objects[oid]['class_id']!=cls:
            raise ValueError('Native subsystem descendant has an unexpected class: '+oid)
        name=names[oid] if oid in missing else definition['name']
        path=stored_path('Configuration' if parent==root else 'Subsystem',path_for(parent),'Subsystem',name)
        if definition is not None and (definition['path'],definition['kind'])!=(path,'Subsystem'):
            raise ValueError('Native subsystem descendant path differs from coverage: '+oid)
        paths[oid]=path
        return path

    for oid in sorted(scope):
        if oid in missing or objects[oid]['parent_id'] in missing:path_for(oid)

    context=dict(objects);files=dict(submitted)
    xml_version='2.20' if version_parts(platform)[:2]<=(8,3) else '2.21'
    for oid,proof in proofs.items():
        path=proof['path']=paths[oid]
        proof['children']={child:cls for child in members[oid]}
        if path in files or path in data.get('files',{}):
            raise ValueError('Native subsystem context collides with an existing declaration: '+path)
        document=E.Element('MetaDataObject',xmlns=xml_namespaces.MD,version=xml_version)
        owner=E.SubElement(document,'Subsystem',uuid=oid)
        compiler_properties(owner,'Subsystem',names[oid],{},namespace='')
        children=E.SubElement(owner,'ChildObjects')
        for child in members[oid]:
            if child not in scope:continue
            definition=objects[child]['definition']
            name=names[child] if child in missing else definition['name']
            E.SubElement(children,'Subsystem').text=name
        files[path]=E.tostring(document,encoding='utf-8',xml_declaration=True)
        context[oid]=dict(objects[oid],definition=dict(path=path,kind='Subsystem',name=names[oid]))
    return dict(data,objects=context),files,proofs


def verify_current(manifest,objects):
    """Require the current graph to identify the native ancestors and their registrations."""
    for oid,proof in manifest.get('native_subsystem_ancestors',{}).items():
        docs=objects.get(oid)
        parent=objects.get(proof['parent_id'])
        if (not docs or not parent
                or tuple(native.val(docs[0][field]) for field in (2,3,9))!=(proof['class_id'],proof['parent_id'],proof['name'])
                or dict(metadata_context.children(docs[0]))!=proof['children']
                or (oid,proof['class_id']) not in metadata_context.children(parent[0])):
            raise ValueError('Current native subsystem ancestor differs from compilation context: '+oid)


def root_context_inputs(data,body,platform,files,*,with_dependencies,registration_fallback=None,include_extension=False):
    """Supply native root identities and select verified registrations in the target graph."""
    object_id=data['root_id']
    documents=native.Parser(body.decode('utf-8-sig')).documents()
    groups=native_configuration_reader.contained_objects(documents,object_id,platform,include_extension=include_extension)
    old_xml=version_parts(platform)[:2]<=(8,3)
    compatibility='Version8_3_27' if old_xml else 'Version8_5_1'
    metadata=E.Element('MetaDataObject',{'xmlns':MD[1:-1],'xmlns:xr':XR[1:-1],
                                        'version':'2.20' if old_xml else '2.21'})
    root=E.SubElement(metadata,'Configuration',uuid=object_id)
    internal=E.SubElement(root,'InternalInfo')
    for class_id,feature_id in sorted(groups.items()):
        node=E.SubElement(internal,'xr:ContainedObject')
        E.SubElement(node,'xr:ClassId').text=class_id
        E.SubElement(node,'xr:ObjectId').text=feature_id
    props=E.SubElement(root,'Properties')
    E.SubElement(props,'Name').text='CRSResourceContext'
    E.SubElement(props,'CompatibilityMode').text=compatibility
    children=E.SubElement(root,'ChildObjects')
    if with_dependencies:
        tags={row['item_class_id']:row['xml_name'] for row in metadata_structure.profile('Configuration')['collections']
              if row['storage']=='stored_name' and row.get('item_class_id')}
        sources=[documents]
        if registration_fallback is not None and registration_fallback!=body:
            sources.append(native.Parser(registration_fallback.decode('utf-8-sig')).documents())
        registered=set()
        for records in sources:
            for class_id,members in native_configuration_reader.stored_collections(records,object_id,platform,include_extension=include_extension).items():
                for oid in members:
                    row=data['objects'].get(oid)
                    if (oid not in registered and row is not None and row['definition'] is not None
                            and (row['parent_id'],row['class_id'])==(object_id,class_id)):
                        E.SubElement(children,tags[class_id]).text=row['definition']['name']
                        registered.add(oid)
    path='Configuration.xml'
    if path in files:raise ValueError('Temporary root cannot replace a submitted configuration declaration')
    inputs={**files,path:E.tostring(metadata,encoding='utf-8',xml_declaration=True)}
    owner=dict(data['objects'][object_id],definition=dict(path=path,kind='Configuration',name='CRSResourceContext'))
    return dict(data,objects={**data['objects'],object_id:owner}),inputs
