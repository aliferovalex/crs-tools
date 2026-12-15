"""Read repository identity facts from whole XML declarations and compiled CF.

No application property is serialized here. Declared ownership must be proven
by the compiled native identity, UUIDs and schema-declared stored collections.
"""
from dataclasses import dataclass
import uuid
import configuration_export as export
import native_metadata as s
import native_object_reader
import native_configuration_reader
import metadata_structure
import native_form_bindings

XR='{http://v8.1c.ru/8.3/xcf/readable}'


def identifier(value):
    value=str(uuid.UUID(value))
    if value==s.ZERO:raise ValueError('Zero declared metadata identity')
    return value


def atoms(node):
    result=set()
    def visit(value):
        if isinstance(value,list):
            for item in value:visit(item)
        elif not value.quoted:
            try:result.add(str(uuid.UUID(s.val(value))))
            except ValueError:pass
    visit(node);return result


def features(record):
    oid=record['id'];values=[]
    for node in record['node'].iter():
        if 'uuid' in node.attrib:
            value=identifier(node.get('uuid'))
            if node is not record['node']:values.append(value)
        if node.tag==XR+'ContainedObject':values.append(identifier(node.findtext(XR+'ObjectId')))
    if oid in values or len(values)!=len(set(values)):raise ValueError('Duplicate declared metadata feature identity')
    return tuple(values)


def generated(record):
    result=[]
    for node in record['node'].iter(XR+'GeneratedType'):
        for field in ('TypeId','ValueId'):
            value=node.findtext(XR+field)
            if value:result.append(identifier(value))
    if len(result)!=len(set(result)):raise ValueError('Duplicate declared generated type identity')
    return frozenset(result)


def generated_type_aliases(record):
    """Canonical XML names of the native TypeIds a declaration owns."""
    aliases = {}
    for node in record['node'].iter(XR+'GeneratedType'):
        name = node.get('name')
        value = node.findtext(XR+'TypeId')
        if not name or not value:
            raise ValueError('Incomplete generated type declaration')
        alias = 'cfg:'+name
        if alias in aliases:
            raise ValueError('Ambiguous generated type name: '+alias)
        aliases[alias] = identifier(value)
    return aliases


def named_features(record):
    """Index inline metadata by its typed name chain inside the stored owner."""
    result={}

    def visit(owner,path):
        children=owner.find(export.Q+'ChildObjects')
        if children is None:return
        for node in children:
            oid=node.get('uuid')
            name=node.findtext(export.Q+'Properties/'+export.Q+'Name')
            if oid is None or not name:continue
            child_path=path+((node.tag,name),)
            if child_path in result:raise ValueError('Duplicate named inline metadata path: '+name)
            result[child_path]=identifier(oid)
            visit(node,child_path)

    visit(record['node'],())
    return result


def named_inline_replacements(old,new,scope):
    """Match changed UUIDs by the full class and name of an inline element."""
    before,after = named_features(old),named_features(new)
    shared = before.keys() & after.keys()
    if not any(before[path] != after[path] for path in shared):
        return {}
    source_ids,target_ids = set(features(old)),set(features(new))
    result = {}
    for path in shared:
        retired,created = before[path],after[path]
        if retired in target_ids or created in source_ids:
            continue
        parts = [scope]
        for tag,name in path:
            parts.extend((tag.removeprefix(export.Q),name))
        result[retired] = (created,'.'.join(parts))
    return result


def common_identity(body,oid,name=None):
    matches=[]
    def visit(node):
        if not isinstance(node,list):return
        if native_object_reader.common_identity_uuid(node)==oid:
            if not isinstance(node[2],s.Atom) or not node[2].quoted or name is not None and s.val(node[2])!=name:raise ValueError('Compiled common metadata name differs from XML')
            matches.append(node)
        for child in node:visit(child)
    visit(body)
    if len(matches)!=1:raise ValueError('Missing or ambiguous compiled common identity: '+oid)
    return matches[0]


def collection_class(body,members):
    """A nonempty declared member set identifies one native collection row."""
    wanted=set(members);matches=[]
    if not wanted:raise ValueError('Cannot infer the class of an empty native collection')
    def visit(node):
        if not isinstance(node,list):return
        if len(node)==len(wanted)+2 and all(isinstance(v,s.Atom) and not v.quoted for v in node):
            try:
                cls=identifier(s.val(node[0]));count=int(s.val(node[1]));values=[identifier(s.val(v)) for v in node[2:]]
                if s.val(node[1])==str(count) and count==len(wanted) and len(set(values))==count and set(values)==wanted:matches.append(cls)
            except (ValueError,TypeError):pass
        for child in node:visit(child)
    visit(body)
    if len(matches)!=1:raise ValueError('Missing or ambiguous native collection for declared members')
    return matches[0]


def bind_class_ids(inventory,image):
    """Fill missing schema UUIDs only from uniquely matched CF collections."""
    owned=set(inventory);children={}
    for oid,record in inventory.items():
        owned.update(features(record));owned.update(generated(record))
        children.setdefault((record['parent_id'],record['kind']),[]).append(oid)
    for parent,record in inventory.items():
        missing=[row for row in metadata_structure.profile(record['kind'])['collections'] if row['storage']=='stored_name' and not row.get('item_class_id')]
        body=None
        for rule in missing:
            members=children.get((parent,rule['item_type']),[])
            if not members:continue
            if body is None:body=s.Parser(image[parent].decode('utf-8-sig')).documents()
            cls=collection_class(body,members)
            if cls in owned:raise ValueError('Native collection class overlaps an owned identity')
            for oid in members:
                previous=inventory[oid].get('_class_id')
                if previous and previous!=cls:raise ValueError('Conflicting native class binding')
                inventory[oid]['_class_id']=cls


@dataclass(frozen=True)
class Facts:
    object_id: str
    class_id: str
    parent_id: str
    name: str
    features: tuple
    generated: frozenset
    children: dict


def read(record,inventory,image,platform='8.5.1.1529',*,context=None,class_inventory=None,include_extension=False):
    oid=record['id'];body=s.Parser(image[oid].decode('utf-8-sig')).documents()
    native_form_bindings.validate_owner_properties(record['node'],body[0],record['kind'])
    declared_features=features(record);declared_generated=generated(record);native=atoms(body)
    owned=[oid,*declared_features,*declared_generated]
    if len(owned)!=len(set(owned)):raise ValueError('Object, feature and generated identities overlap')
    implicit = set()
    if record['kind'] == 'Constant' and len(body) == 1:
        import legacy_constant_export

        legacy = legacy_constant_export.legacy_parts(body[0], oid)
        if legacy is not None:
            name, generated_ids = legacy[-2:]
            legacy_constant_export.verify_generated(record['node'], name, generated_ids)
            implicit.update(generated_ids[-2:])
    if not {oid,*declared_features} <= native or not declared_generated <= native | implicit:
        raise ValueError('Declared metadata identities are absent from compiled CF: '+oid)
    common=oid
    if record['kind']=='Configuration':
        expected={node.findtext(XR+'ClassId'):node.findtext(XR+'ObjectId') for node in record['node'].iter(XR+'ContainedObject')}
        if expected!=native_configuration_reader.contained_objects(body,oid,platform,include_extension=include_extension):raise ValueError('Compiled configuration features differ from XML')
        rows=[node.findtext(XR+'ObjectId') for node in record['node'].iter(XR+'ContainedObject') if node.findtext(XR+'ClassId')==native_configuration_reader.ROOT_FEATURE_CLASS]
        if len(rows)!=1:raise ValueError('Configuration lacks one common feature identity')
        common=rows[0]
    for node in record['node'].iter():
        if node is not record['node'] and 'uuid' in node.attrib:
            common_identity(body,identifier(node.get('uuid')),node.findtext(export.Q+'Properties/'+export.Q+'Name'))
    common_identity(body,common,record['name'])
    if context is None:expected={key:export.class_id(row,inventory) for key,row in inventory.items() if row['parent_id']==oid}
    else:expected={key:s.val(docs[0][2]) for key,docs in context.items() if s.val(docs[0][3])==oid}
    groups=native_object_reader.stored_collections(body,record['kind'],expected.values())
    actual={key:cls for cls,children in groups.items() for key in children}
    if actual!=expected:raise ValueError('Compiled stored children differ from complete XML: '+oid)
    return Facts(oid,export.class_id(record,class_inventory or inventory),record['parent_id'],record['name'],declared_features,declared_generated,groups)


class TypeIndex:
    """Generated type names are declarations, not a list of supported classes."""
    def __init__(self,inventory,image,platform='8.5.1.1529',*,context=None,native_group_root=None,include_extension=False):
        self.context=context;self.class_inventory=None
        if context is None:bind_class_ids(inventory,image)
        else:
            import metadata_identifiers
            if any(oid not in context or record.get('_class_id') not in (None,s.val(context[oid][0][2])) for oid,record in inventory.items()):
                raise ValueError('Partial declaration class binding differs from context')
            inventory={oid:dict(record,_class_id=s.val(context[oid][0][2])) for oid,record in inventory.items()}
            self.class_inventory=dict(inventory)
            # Parent schema summaries are context facts, not fabricated XML
            # declarations. They are never exposed as type/reference owners.
            for record in inventory.values():
                parent=record['parent_id']
                if parent!=s.ZERO and parent not in self.class_inventory:
                    self.class_inventory[parent]=dict(kind=metadata_identifiers.class_labels()[s.val(context[parent][0][2])])
            for oid,record in inventory.items():
                m=context[oid][0]
                if (export.class_id(record,self.class_inventory),record['parent_id'],record['name'])!=(s.val(m[2]),s.val(m[3]),s.val(m[9])):
                    raise ValueError('Partial declaration differs from current context: '+oid)
        self.inventory=inventory;self.image=image;self.platform=platform
        self.include_extension=include_extension
        self.native_group_root=native_group_root;self._native_type_groups=None
        self.aliases={};self.owners={};self.feature_owners={};self._facts={}
        self.native_types={};self.native_type_owners={}
        for oid,record in inventory.items():
            for value in features(record):
                if value in self.feature_owners:raise ValueError('Feature identity belongs to multiple objects')
                self.feature_owners[value]=oid
            for value in generated(record):
                if value in self.owners:raise ValueError('Generated identity belongs to multiple objects')
                self.owners[value]=oid
            for alias,value in generated_type_aliases(record).items():
                if alias in self.aliases:raise ValueError('Ambiguous generated type name: '+alias)
                self.aliases[alias]=(value,oid)

    def facts(self,oid):
        if oid not in self._facts:
            facts=read(self.inventory[oid],self.inventory,self.image,self.platform,context=self.context,
                       class_inventory=self.class_inventory,include_extension=self.include_extension)
            if self.context is not None and set(facts.features)!={s.val(value) for value in self.context[oid][0][13][1:]}:
                raise ValueError('Partial native features differ from current context: '+oid)
            self._facts[oid]=facts
        return self._facts[oid]

    def with_native_types(self,types,*,links=None):
        """A per-input view. A verified TypeId grants no field or declaration access."""
        from copy import copy

        if not types and not links:return self
        view=copy(self)
        view.native_field_links=links or {}
        for (main,value),(oid,_) in view.native_field_links.items():
            if (main not in self.inventory or self.context is None or oid not in self.context
                    or value in self.context or value in self.feature_owners or value in self.owners):
                raise ValueError('Ambiguous native field reference identity: '+value)
        view.native_types={};view.native_type_owners={}
        for alias,(value,owner) in types.items():
            if owner in self.inventory or alias in self.aliases:
                if self.reference(alias)!=(value,owner):
                    raise ValueError('Native type differs from compiled declaration: '+alias)
                continue
            if (self.context is None or owner not in self.context or value in self.context
                    or value in self.owners or value in self.feature_owners or value in view.native_type_owners):
                raise ValueError('Ambiguous native type identity: '+alias)
            view.native_types[alias]=(value,owner)
            view.native_type_owners[value]=owner
        return view

    def reference(self,value):
        import metadata_type_sets,metadata_identifiers
        if value in metadata_type_sets.profile():
            native=metadata_type_sets.profile()[value]
            group=metadata_type_sets.groups()[value]
            if group is None:return native,None
            roots=[oid for oid,row in self.inventory.items() if row['kind']=='Configuration']
            cls=metadata_identifiers.group_id(group)
            if not roots and self.native_group_root is not None:
                return native,self.native_type_group(cls)
            if len(roots)!=1:raise ValueError('Compiled type groups require one configuration root')
            root=roots[0];self.facts(root)
            entries=[node.findtext(XR+'ObjectId') for node in self.inventory[root]['node'].iter(XR+'ContainedObject') if node.findtext(XR+'ClassId')==cls]
            if len(entries)!=1:raise ValueError('Missing compiled type group feature')
            return native,entries[0]
        if value in self.native_types:return self.native_types[value]
        if value not in self.aliases:raise ValueError('Unresolved compiled metadata type: '+value)
        native,owner=self.aliases[value];self.facts(owner)
        return native,owner

    def native_type_group(self, class_id):
        """Bind a group to an opaque partial root through current metadata."""
        if self._native_type_groups is None:
            root = self.native_group_root
            if self.context is None or root not in self.context or root not in self.image:
                raise ValueError('Missing native type-group root proof')
            metadata = self.context[root][0]
            if (s.val(metadata[1]),s.val(metadata[2]),s.val(metadata[3])) != (root,native_configuration_reader.ROOT_CLASS,s.ZERO):
                raise ValueError('Native type-group root identity differs from context')
            body = s.Parser(self.image[root].decode('utf-8-sig')).documents()
            groups = native_configuration_reader.contained_objects(body,root,self.platform)
            features = metadata[13]
            feature_ids = {s.val(value) for value in features[1:]}
            if (not features or s.val(features[0])!=str(len(features)-1)
                    or len(feature_ids)!=len(features)-1 or len(feature_ids)!=len(groups)
                    or s.ZERO in feature_ids or set(groups.values())!=feature_ids):
                raise ValueError('Native type-group root features differ from context')
            common_identity(body,groups[native_configuration_reader.ROOT_FEATURE_CLASS],s.val(metadata[9]))
            if feature_ids & (self.feature_owners.keys() | self.owners.keys() | self.context.keys()):
                raise ValueError('Ambiguous native type-group root features')
            self._native_type_groups=groups
        if class_id not in self._native_type_groups:
            raise ValueError('Missing native type group feature')
        return self._native_type_groups[class_id]

    def resolve_required(self,values):
        return {value:self.reference(value)[0] for value in sorted(values)}

    def object_ids_required(self,values):
        return {self.reference(value)[1] for value in values}-{None}

    def metadata_path(self,oid):
        """A proven stored declaration path, excluding the configuration."""
        if oid not in self.inventory:raise ValueError('Main table is absent from compiled declarations: '+oid)
        parts=[];seen=set()
        while oid!=s.ZERO:
            if oid in seen:raise ValueError('Cyclic compiled metadata path')
            seen.add(oid)
            record=self.inventory.get(oid)
            if record is None:
                if self.context is not None and oid in self.context and s.val(self.context[oid][0][2])==native_configuration_reader.ROOT_CLASS:
                    break
                raise ValueError('Main table parent is absent from compiled declarations: '+oid)
            if record['kind']=='Configuration':break
            facts=self.facts(oid)
            parts.insert(0,metadata_structure.profile(record['kind'])['xml_name']+'.'+facts.name)
            oid=facts.parent_id
        return '.'.join(parts)

    def owner_for_generated(self,value):
        if value in self.native_type_owners:return self.native_type_owners[value]
        owner=self.owners.get(value)
        if owner is not None:self.facts(owner)
        return owner

    def owner_for_feature(self,value):
        """A new stream prefix needs a declaration proved by the compiled body."""
        owner=self.feature_owners.get(value)
        if owner is not None:self.facts(owner)
        return owner
