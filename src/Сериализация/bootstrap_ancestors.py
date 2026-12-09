"""Compiler-only declarations for native subsystem ancestors."""
from xml.etree import ElementTree as E

import compiled_graph
import configuration_export as export
import ibcmd_backend
import metadata_context
import metadata_structure
import native_configuration_reader
import native_metadata as native
import native_object_reader
import repository_cache
from platform_profiles import version_parts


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
    with ibcmd_backend.open_cf_records(source,file_backed=True) as read:
        for oid in sorted(needed):
            raw=read(oid)[1]
            docs=native.Parser(raw.decode('utf-8-sig')).documents()
            if oid==root:
                groups=native_configuration_reader.stored_collections(docs,root,platform)
            else:
                if objects[oid]['class_id']!=cls:
                    raise ValueError('Native subsystem ancestor has an unexpected parent class: '+oid)
                identity=compiled_graph.common_identity(docs,oid)
                name=names[oid]=native.val(identity[2])
                groups=native_object_reader.stored_collections(docs,'Subsystem',(cls,))
                if oid in missing:
                    proofs[oid]=dict(name=name,parent_id=objects[oid]['parent_id'],class_id=cls,
                        body_sha256=repository_cache.digest(raw))
                elif objects[oid]['definition']['name']!=name:
                    raise ValueError('Native subsystem ancestor name differs from coverage: '+oid)
            members[oid]=tuple(groups.get(cls,()))
            if set(members[oid])!=registered[oid]:
                raise ValueError('Native subsystem registration differs from coverage: '+oid)

    from partial_structure import stored_path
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
        document=E.Element('MetaDataObject',xmlns=export.Q[1:-1],version=xml_version)
        owner=E.SubElement(document,'Subsystem',uuid=oid)
        E.SubElement(E.SubElement(owner,'Properties'),'Name').text=names[oid]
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
