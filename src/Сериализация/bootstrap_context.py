"""Verified XML declaration closure for a disposable ibcmd compilation context.

Whole declarations supply all properties. Stored child lists may be pruned
for context or after proving selected owners retain their original children.
The caller restores those native collections and verifies whole results.
"""
from frozen_inputs import frozen_bytes, relative as relative_path
from pathlib import Path
import compiled_graph,configuration_export as export,metadata_identifiers
import metadata_structure,metadata_type_sets,partial_baseline,repository_cache
import resource_limits as limits,xml_metadata_references,xml_namespaces
import metadata_references,native_streams
import common_attribute_context
import common_form_attributes
import bootstrap_ancestors
import calculation_register_search
import external_form_types
import xml_compare
import xml_qnames


def complete_context(records, descriptors):
    """Use complete declarations and known repository classes as scoped inputs."""
    from native_metadata import ZERO, val
    import object_resources

    root,=(oid for oid,row in records.items() if row['parent_id']==ZERO)
    objects={oid:dict(parent_id=row['parent_id'],
                      class_id=export.class_id(row,records,val(descriptors[oid][0][2]) if oid in descriptors else None),
                      definition={field:row[field] for field in ('kind','name','path')})
             for oid,row in records.items()}
    routes=object_resources.routes(records,codecs={'Predefined','Picture','Module'})
    entries={key:dict(outputs=[path for path in records[route['owner_id']]['files']
                               if object_resources.matches(route,path)]) for key,route in routes.items()}
    return dict(root_id=root,objects=objects,entries=entries,files={})


def common_content_members(content):
    """Pair each original composition rule with its top-level owner name."""
    for member in content:
        target=member.findtext(compiled_graph.XR+'Metadata','').strip()
        kind,separator,qualified=target.partition('.')
        name=qualified.partition('.')[0]
        if member.tag!=compiled_graph.XR+'Item' or not separator or not kind or not name:
            raise ValueError('Invalid common attribute member in compilation context')
        yield kind+'.'+name,member


class Selection:
    def __init__(self,data,frozen,selected,submitted,*,preserve_children=(),preserve_classes=None,project_subsystems=False,carried_collections=None,common_references=None,available_files=None,read_body=None,platform=None,include_root=True):
        self.data,self.frozen,self.selected,self.submitted=data,Path(frozen),set(selected),submitted
        self.read_body,self.platform=read_body,platform
        self.available_files=available_files or {}
        roots=[oid for oid,row in data['objects'].items() if row['parent_id']=='00000000-0000-0000-0000-000000000000']
        if len(roots)!=1:raise ValueError('Compilation context requires one root')
        self.root=roots[0];self.texts={};self.used=set();self.pending=[];self.reasons={};self.children={}
        self.by_name={};self.kinds={};self.common_attributes={}
        self.common_paths={}
        self.common_references=common_references
        self.context_names=set();self.scanned_common={}
        self.resources={}
        self.project_subsystems=project_subsystems
        self.preserve_children=set(preserve_children)
        self.preserve_classes={oid:set(values) for oid,values in (preserve_classes or {}).items() if values}
        self.carried={oid:{(row['kind'],name) for row in groups.values() for name in row['omitted'].values()}
                      for oid,groups in (carried_collections or {}).items()}
        self.carried_ids={oid:{child for row in groups.values() for child in row['omitted']}
                          for oid,groups in (carried_collections or {}).items()}
        if not self.carried.keys()<=self.selected:raise ValueError('Carried collections require selected owner declarations')
        if not (self.preserve_children|self.preserve_classes.keys())<=self.selected:raise ValueError('Preserved collections require selected owner declarations')
        if self.preserve_children&self.preserve_classes.keys():raise ValueError('Overlapping whole-owner and class collection preservation')
        self.resource_files={};self.scanned_resources=set()
        self.projected_forms={};self.external_type_owners=set()
        self.field_inputs={}
        self.reserved={};self.total_bytes=0
        for name,raw in submitted.items():self.reserve(name,len(raw))
        labels=metadata_identifiers.class_labels()
        for oid,row in data['objects'].items():
            self.children.setdefault(row['parent_id'],set()).add(oid)
            definition=row['definition']
            kind=labels.get(row['class_id']) or (definition['kind'] if definition else None)
            if kind is None:continue
            schema_kind=definition['kind'] if definition else kind
            try:profile=metadata_structure.profile(schema_kind)
            except ValueError:profile=dict(xml_name=kind,runtime_name=kind)
            self.kinds[oid]={kind,schema_kind,profile['xml_name'],profile['runtime_name']}
            if definition:
                self.by_name.setdefault(definition['name'],set()).add(oid)
                if row['class_id']==common_form_attributes.CLASS and row['parent_id']==self.root:
                    self.common_attributes.setdefault(definition['name'],set()).add(oid)
                    self.common_paths[definition['path']]=oid
        if include_root:self.include(self.root,'root declaration')
        for oid in selected:self.include(oid,'selected owner')

    def reserve(self,name,size):
        relative_path(name)
        if name in self.reserved:
            if self.reserved[name]!=size:raise ValueError('Compilation-context file size changed: '+name)
            return
        if size>limits.get('export_file_bytes') or self.total_bytes+size>limits.get('export_total_bytes') or len(self.reserved)>=limits.get('export_files'):
            raise ValueError('Bootstrap compilation context exceeds export limits')
        self.reserved[name]=size;self.total_bytes+=size

    def include(self,oid,reason):
        if oid not in self.data['objects']:raise ValueError('Missing compilation-context object: '+oid)
        self.reasons.setdefault(oid,set()).add(reason)
        if oid in self.used:return
        definition=self.data['objects'][oid]['definition']
        if definition is None:raise ValueError('Required compilation-context declaration is unavailable: '+oid)
        self.used.add(oid);self.pending.append(oid)
        parent=self.data['objects'][oid]['parent_id']
        if parent==self.root:
            self.context_names.update(kind+'.'+definition['name'] for kind in self.kinds.get(oid,()))
        if parent!='00000000-0000-0000-0000-000000000000':self.include(parent,'ancestor of '+oid)

    def text(self,oid):
        if oid not in self.texts:
            definition=self.data['objects'][oid]['definition']
            path=definition['path']
            if path in self.submitted:raw=self.submitted[path]
            elif path in self.available_files:
                raw=self.available_files[path];self.reserve(path,len(raw))
            else:
                row=self.data['files'][path];file=self.frozen/relative_path(path)
                self.reserve(path,row['bytes'])
                if file.is_symlink() or self.frozen.resolve() not in file.resolve().parents or not file.is_file() or file.stat().st_size!=row['bytes'] or limits.file_digest(file)!=row['sha256']:
                    raise ValueError('Changed or unsafe compilation-context declaration: '+path)
                raw=file.read_bytes()
            text=raw.decode('utf-8-sig');xml_metadata_references.read(text)
            root,scopes=xml_namespaces.parse(text)
            if root.tag!=export.Q+'MetaDataObject' or len(root)!=1 or root[0].get('uuid')!=oid:
                raise ValueError('Compilation-context declaration identity differs')
            if (root[0].tag==export.Q+'CalculationRegister'
                    and calculation_register_search.compiler_property(root[0],definition['name'],
                        selected=oid in self.selected,read_body=self.read_body,platform=self.platform)):
                text=xml_namespaces.render(root,text,scopes)
            if self.project_subsystems and oid not in self.selected and root[0].tag==export.Q+'Subsystem':
                content=root[0].find(export.Q+'Properties/'+export.Q+'Content')
                if content is not None and len(content):
                    content[:]=[]
                    text=xml_namespaces.render(root,text,scopes)
            if root[0].tag==export.Q+'WebService':
                text=xml_qnames.webservice_source(text,root,scopes)
            self.texts[oid]=text
        return self.texts[oid]

    def reference(self,value,reason,kind=None):
        if kind=='NativeStyleItemReference':
            definition=self.data['objects'].get(value,{}).get('definition')
            if definition is None or definition['kind']!='StyleItem':raise ValueError('Unresolved native StyleItem reference: '+value)
            self.include(value,reason);return
        parts=value.split('.')
        if len(parts)<2:return
        matches=[oid for oid in self.by_name.get(parts[1],()) if parts[0] in self.kinds.get(oid,())]
        if not matches:
            if kind=='OptionalStyleItemReference':return
            # Known metadata class + missing name is not a built-in picture,
            # local data path or another non-metadata reference family.
            if any(parts[0] in kinds for kinds in self.kinds.values()):raise ValueError('Unresolved compilation-context reference: '+value)
            return
        root_matches=[oid for oid in matches if self.data['objects'][oid]['parent_id']==self.root]
        if root_matches:matches=root_matches
        if len(matches)!=1:raise ValueError('Ambiguous compilation-context reference: '+value)
        oid=matches[0];position=2
        self.include(oid,reason)
        if kind=='DesignTimeRef':
            try:category=metadata_references.reference_name(value)[2]
            except ValueError:category=None
            if category=='predefined':self.resources.setdefault(oid,set()).add('Predefined')
        if kind=='PictureReference':self.resources.setdefault(oid,set()).add('Picture')
        if kind=='MDMethodRef':self.resources.setdefault(oid,set()).add('Module')
        while position<len(parts):
            children=self.children.get(oid,set());found=[];consumed=0
            if position+1<len(parts):
                found=[key for key in children if parts[position] in self.kinds.get(key,()) and self.data['objects'][key]['definition'] and self.data['objects'][key]['definition']['name']==parts[position+1]]
                consumed=2
            if not found:
                found=[key for key in children if self.data['objects'][key]['definition'] and self.data['objects'][key]['definition']['name']==parts[position]]
                consumed=1
            if not found:break  # Remaining components may be inline fields or a method.
            if len(found)!=1:raise ValueError('Ambiguous stored reference path: '+value)
            oid=found[0];self.include(oid,reason);position+=consumed

    def type_owner(self,value):
        names=value.partition(':')[2].split('.')[1:]
        chain=()
        if len(names)>1:
            import metadata_type_references,native_object_profiles
            try:kind,*_=metadata_type_references.reference_definition(value)
            except ValueError:pass
            else:chain=native_object_profiles.generated_owner_chain(kind)
        if len(chain)>1:
            parent=self.root
            for kind,name in zip(chain,names):
                matches={oid for oid in self.children.get(parent,set()) & self.by_name.get(name,set())
                         if kind in self.kinds.get(oid,())}
                if len(matches)!=1:raise ValueError('Missing or ambiguous compilation-context type path: '+value)
                parent=matches.pop()
            candidates={parent}
        else:
            candidates=set().union(*(self.by_name.get(name,set()) for name in names))
        found=[]
        for oid in sorted(candidates):
            root,_=xml_namespaces.parse(self.text(oid))
            if any(node.get('name')==value[4:] for node in root.iter(compiled_graph.XR+'GeneratedType')):found.append(oid)
        if len(found)!=1:raise ValueError('Missing or ambiguous compilation-context type: '+value)
        return found[0]

    def alias(self,value,reason):
        if value in metadata_type_sets.profile():
            if metadata_type_sets.groups()[value] is not None:self.include(self.root,reason)
            return
        self.include(self.type_owner(value),reason)

    def external_type(self,value):
        from metadata_type_references import reference_definition

        oid=self.type_owner(value)
        self.external_type_owners.add(oid)
        kind,name,category=reference_definition(value)
        definition=self.data['objects'][oid]['definition']
        root,_=xml_namespaces.parse(self.text(oid))
        declared=compiled_graph.generated_type_aliases(dict(node=root[0]))[value]
        if self.read_body is not None and definition['path'] not in self.submitted:
            confirmed=external_form_types.generated(self.read_body(oid),oid,definition['name'],kind,self.platform)
            if confirmed.get(category)!=declared:
                raise ValueError('External form type differs from current native metadata: '+name)
        return declared

    def scan(self,text,reason,fields=None,*,owner=None):
        refs,types=xml_metadata_references.read(text)
        for value,kind in sorted(refs):self.reference(value,reason+': '+kind,kind)
        staged={fields.alias} if fields else set()
        if owner and owner not in self.selected:
            staged.update(item.alias for item in self.field_inputs.values() if getattr(item,'main',None)==owner)
        for value in sorted(types):
            if value not in staged:self.alias(value,reason+': type')

    def scan_file(self,name,raw,reason):
        if not xml_compare.xml_file(name):return
        if not name.endswith('.xml'):xml_compare.file_document(name,raw)
        oid=self.common_paths.get(name)
        if oid is not None and self.contextual_common(oid):
            self.include(oid,reason)
            return
        text=raw.decode('utf-8-sig')
        if name.endswith('/Ext/Form.xml'):
            projected=external_form_types.project(text,self.external_type)
            if text!=projected:
                self.projected_forms[name]=projected.encode('utf-8')
                text=projected
        self.scan(text,reason,self.field_inputs.get(name))
        if not self.common_attributes or not name.endswith('/Ext/Form.xml'):return
        candidates=common_form_attributes.candidate_names(text)
        prior=self.data['files'].get(name)
        if prior and name in self.submitted:
            path=self.frozen/relative_path(name)
            if path.is_symlink() or self.frozen.resolve() not in path.resolve().parents:
                raise ValueError('Unsafe source form in compilation context: '+name)
            if path.is_file():
                if path.stat().st_size!=prior['bytes'] or prior['bytes']>limits.get('export_file_bytes'):
                    raise ValueError('Changed source form in compilation context: '+name)
                old=path.read_bytes()
                if repository_cache.digest(old)!=prior['sha256']:
                    raise ValueError('Changed source form in compilation context: '+name)
                candidates.update(common_form_attributes.candidate_names(old.decode('utf-8-sig')))
        for candidate in sorted(candidates):
            for oid in sorted(self.common_attributes.get(candidate,())):
                self.include(oid,'common attribute binding in '+name)

    def contextual_common(self, oid):
        row=self.data['objects'][oid]
        if row['class_id']!=common_form_attributes.CLASS or oid in self.selected:
            return False
        path=row['definition']['path']
        if path not in self.submitted:
            return True
        frozen=self.data['files'].get(path)
        return frozen is not None and repository_cache.digest(self.submitted[path])==frozen['sha256']

    def project_common_content(self, owner):
        content=owner.find(export.Q+'Properties/'+export.Q+'Content')
        if content is None:
            return
        content[:]=[member for name,member in common_content_members(content) if name in self.context_names]

    def scan_contextual_common(self, oid):
        projected=self.declaration(oid)
        if projected==self.scanned_common.get(oid):
            return False
        self.scanned_common[oid]=projected
        self.scan(projected.decode('utf-8'),'projected common attribute '+oid)
        return True

    def closure(self):
        for name,raw in self.submitted.items():
            self.scan_file(name,raw,'submitted '+name)
        while True:
            if self.pending:
                oid=self.pending.pop()
                if self.contextual_common(oid):
                    self.scan_contextual_common(oid)
                else:
                    self.scan(self.text(oid),'declaration '+oid,owner=oid)
                if oid in self.selected-self.preserve_children:
                    for child in sorted(self.children.get(oid,set())-self.carried_ids.get(oid,set())):
                        if self.data['objects'][child]['class_id'] not in self.preserve_classes.get(oid,set()):self.include(child,'stored child of selected '+oid)
            pending={(oid,codec) for oid,codecs in self.resources.items() for codec in codecs
                if not self.resource_supplied(oid,codec)}-self.scanned_resources
            if pending:
                oid,codec=sorted(pending)[0];self.scanned_resources.add((oid,codec));self.resource(oid,codec)
            elif not self.pending:
                # A later reference can bring another owner into scope.
                refreshed=[self.scan_contextual_common(oid) for oid in sorted(self.scanned_common)]
                if not any(refreshed):break
        return self.used

    def resource_supplied(self,oid,codec):
        """A submitted whole resource replaces source context, including removals."""
        definition=self.data['objects'][oid]['definition']
        return any(native_streams.export_path(definition,rule) in self.submitted
            for rule in native_streams.routes(definition['kind']).values() if rule['codec']==codec)

    def resource(self,oid,codec):
        kind=self.data['objects'][oid]['definition']['kind'];routes=native_streams.routes(kind)
        keys=[oid+suffix for suffix,rule in routes.items() if rule['codec']==codec]
        names={name for key in keys for name in self.data.get('entries',{}).get(key,{}).get('outputs',())}
        if not names:raise ValueError('Required compilation-context resource is unavailable: '+oid+'; '+codec)
        for name in sorted(names):
            if name in self.resource_files:continue
            if name in self.available_files:
                raw=self.available_files[name];self.reserve(name,len(raw));self.resource_files[name]=raw
                self.scan_file(name,raw,'resource '+name)
                continue
            path=self.frozen/relative_path(name);row=self.data['files'][name]
            self.reserve(name,row['bytes'])
            if path.is_symlink() or self.frozen.resolve() not in path.resolve().parents or not path.is_file() or path.stat().st_size!=row['bytes'] or limits.file_digest(path)!=row['sha256']:
                raise ValueError('Changed or unsafe compilation-context resource: '+name)
            raw=path.read_bytes();self.resource_files[name]=raw
            self.scan_file(name,raw,'resource '+name)

    def declaration(self,oid):
        text=self.text(oid)
        if oid in self.selected-self.preserve_children and oid not in self.preserve_classes and oid not in self.carried:return text.encode('utf-8')
        root,scopes=xml_namespaces.parse(text);owner=root[0]
        if self.contextual_common(oid):
            self.project_common_content(owner)
            if self.common_references is not None:
                self.common_references.rewrite(owner)
        children=owner.find(export.Q+'ChildObjects')
        if children is not None:
            profile=metadata_structure.profile(owner.tag.removeprefix(export.Q))
            stored={row['xml_name'] for row in profile['collections'] if row['storage']=='stored_name'
                and (oid not in self.selected-self.preserve_children or row.get('item_class_id') in self.preserve_classes.get(oid,()))}
            allowed={(kind,self.data['objects'][key]['definition']['name']) for key in self.children.get(oid,set())&self.used for kind in self.kinds.get(key,())}
            present={(child.tag.removeprefix(export.Q),child.text or '') for child in children}
            carried=self.carried.get(oid,set())
            if not carried<=present:raise ValueError('Carried child is missing from whole target declaration: '+oid)
            if {(kind,name) for kind,name in allowed if kind in stored}-present:
                raise ValueError('Required context child is not registered in its frozen owner: '+oid)
            retained=[]
            for child in children:
                tag=child.tag.removeprefix(export.Q)
                identity=(tag,child.text or '')
                if identity not in carried and (tag not in stored or identity in allowed):retained.append(child)
            children[:]=retained
        raw=xml_namespaces.render(root,text,scopes).encode('utf-8')
        xml_metadata_references.read(raw.decode('utf-8'))
        return raw

    def files(self):
        """Whole target properties plus verified declaration pruning, once."""
        result={self.data['objects'][oid]['definition']['path']:self.declaration(oid) for oid in sorted(self.used)}
        declarations=set(result)
        result.update({name:raw for name,raw in self.submitted.items() if name not in declarations})
        result.update(self.resource_files)
        result.update(self.projected_forms)
        if self.field_inputs:
            import compiler_type_context
            compiler_type_context.add_field_owners(result,self.field_inputs,self.platform,
                                                   root_selected=self.root in self.selected)
        return result


class SnapshotSelection(Selection):
    """Build an inverse compiler context from one pinned snapshot closure."""

    def __init__(self, executable, platform, snapshots, native_input, owner, files, work):
        import native_metadata as native
        import object_xml_changes

        frames = {key: docs[0] for key, docs in native_input['objects'].items()}
        objects = {}
        roots = []
        for key, frame in frames.items():
            parent = native.val(frame[3])
            if parent == native.ZERO:
                roots.append(key)
            selector = object_xml_changes.metadata_name(frames, key)
            kind = selector.split('.')[-2] if '.' in selector else selector
            definition = dict(path=object_xml_changes.metadata_path(frames,key), kind=kind, name=native.val(frame[9]))
            objects[key] = dict(class_id=native.val(frame[2]), parent_id=parent, definition=definition)
        if len(roots) != 1:
            raise ValueError('Historical resource proof requires exactly one native configuration root')
        root, = roots
        self.executable, self.proof_directory = executable, work
        self.native_input = native_input
        self.snapshots = dict(snapshots, _native_input=native_input)
        data = dict(root_id=root, objects=objects, entries={}, files={})
        data, inputs = root_context_inputs(data, native_input['image'][root], platform, files, with_dependencies=True)
        super().__init__(data, work, (), inputs, read_body=native_input['image'].__getitem__, platform=platform)
        self.include(owner, 'resource owner from pinned snapshot')

    def text(self, key):
        import object_xml_changes

        path = self.data['objects'][key]['definition']['path']
        if path not in self.submitted and path not in self.available_files:
            self.available_files.update(object_xml_changes.export(
                self.executable, self.platform, self.snapshots, key, self.proof_directory/('declaration-'+key),
                declaration_only=True))
        return super().text(key)

    def resource(self, key, codec):
        import export_coverage
        import object_resources
        import object_xml_changes

        definition = self.data['objects'][key]['definition']
        routes = native_streams.routes(definition['kind'])
        streams = {key+suffix for suffix,route in routes.items() if route['codec']==codec}
        versions = self.native_input['versions'][key]['externals']
        requested = streams & versions.keys()
        if not requested:
            raise ValueError('Historical compiler context has no required resource: '+key+' '+codec)
        files = object_xml_changes.export(self.executable, self.platform, self.snapshots, key,
            self.proof_directory/('resource-'+key+'-'+codec), selected_assets=requested, verify_form_owner=True)
        image = self.native_input['image']
        bindings = export_coverage.require_complete_export(
            {name:image[name] for name in requested}, object_resources.xml_records(files), files)
        self.available_files.update(files)
        for name, stream in bindings.items():
            self.data['entries'].setdefault(stream, dict(outputs=[]))['outputs'].append(name)
        return super().resource(key,codec)


def source_type_owners(data, frozen, owners, *, source=None, platform=None):
    """Resolve old generated types even if the target drops their last use."""
    if not owners:
        return []
    selection = Selection(data, frozen, (), {}, include_root=False)
    import native_input_context
    declarations={data['objects'][oid]['definition']['path']:selection.text(oid).encode('utf-8')
                  for oid in sorted(owners)}
    hidden=set()
    staged=native_input_context.compiler_inputs(data,declarations,source,platform,native_owners=hidden)
    declared = set()
    for raw in staged.values():
        _, types = xml_metadata_references.read(raw.decode('utf-8-sig'))
        declared.update(types)
    return sorted(hidden|{selection.type_owner(value) for value in declared - metadata_type_sets.profile().keys()})


def stored_members(node):
    """Only names/positions of separately stored children, never properties."""
    rules={row['xml_name']:row for row in metadata_structure.profile(node.tag.removeprefix(export.Q))['collections']}
    result={};children=node.find(export.Q+'ChildObjects')
    for child in (() if children is None else children):
        name=child.tag.removeprefix(export.Q);rule=rules.get(name)
        if rule is None or child.tag!=export.Q+name:raise ValueError('Unknown metadata collection in preserved owner')
        if rule['storage']!='stored_name':continue
        text=xml_compare.name_value(child)
        if text in result.setdefault(name,[]):raise ValueError('Duplicate preserved metadata child name')
        result[name].append(text)
    return result


def verify_preserved(selection,source_paths=None,source_declarations=None):
    """Authorize pruning only from unchanged whole stored-child declarations."""
    for oid in selection.preserve_children|selection.preserve_classes.keys():
        if source_declarations is not None:
            before=source_declarations[oid]
        else:
            path=(source_paths or {}).get(oid,selection.data['objects'][oid]['definition']['path'])
            proof=selection.data['files'][path]
            before=partial_baseline.metadata_xml(frozen_bytes(selection.frozen,path,proof),oid)
        after=xml_namespaces.parse(selection.text(oid))[0][0]
        left=stored_members(before);right=stored_members(after)
        if oid in selection.preserve_classes:
            tags={row.get('item_class_id'):row['xml_name'] for row in metadata_structure.profile(before.tag.removeprefix(export.Q))['collections'] if row['storage']=='stored_name' and row.get('item_class_id')}
            if not selection.preserve_classes[oid]<=tags.keys():raise ValueError('Unknown preserved metadata collection class')
            left={cls:left.get(tags[cls],[]) for cls in selection.preserve_classes[oid]}
            right={cls:right.get(tags[cls],[]) for cls in selection.preserve_classes[oid]}
        if before.tag!=after.tag or before.get('uuid')!=oid or after.get('uuid')!=oid or left!=right:
            raise ValueError('Preserved child collections differ from whole source declaration')


def unchanged_classes(data,frozen,structure,owners):
    """Prove stable whole XML lists and coherent child UUID/class membership."""
    owners=set(owners)-set(structure['plan'].get('new_ids',()))-set(structure['plan'].get('relocated_objects',{}))
    memberships=[]
    for source in (data,structure['data']):
        groups={oid:{} for oid in owners}
        for key,row in source['objects'].items():
            if row['parent_id'] in groups:groups[row['parent_id']].setdefault(row['class_id'],set()).add(key)
        memberships.append(groups)
    result={}
    for oid in sorted(owners):
        definition=data['objects'][oid]['definition'];path=definition['path']
        if structure['data']['objects'][oid]['definition']['path']!=path:continue
        if data['files'][path]['bytes']>limits.get('export_file_bytes'):raise ValueError('Preserved collection source exceeds export limits')
        before=partial_baseline.metadata_xml(frozen_bytes(Path(frozen),path,data['files'][path]),oid)
        after=xml_namespaces.parse(structure['files'][path].decode('utf-8-sig'))[0][0]
        if before.tag!=after.tag or after.get('uuid')!=oid:raise ValueError('Preserved collection owner identity differs')
        left=stored_members(before);right=stored_members(after)
        classes={row['item_class_id'] for row in metadata_structure.profile(definition['kind'])['collections']
            if row['storage']=='stored_name' and row.get('item_class_id') and left.get(row['xml_name'],[])==right.get(row['xml_name'],[])
            and memberships[0][oid].get(row['item_class_id'],set())==memberships[1][oid].get(row['item_class_id'],set())}
        if classes:result[oid]=sorted(classes)
    return result


def external_function_declarations(raw, oid):
    root, scopes = xml_namespaces.parse(raw.decode('utf-8-sig'))
    if len(root) != 1 or root[0].tag != export.Q+'ExternalDataSource' or root[0].get('uuid') != oid:
        raise ValueError('External data source declaration has a different identity')
    nodes = root[0].findall(export.Q+'ChildObjects/'+export.Q+'Function')
    members = [[compiled_graph.identifier(node.get('uuid')),
                xml_compare.name_value(node.find(export.Q+'Properties/'+export.Q+'Name'))] for node in nodes]
    return members, [xml_compare.canonical(node, scopes) for node in nodes]


def unchanged_external_functions(before, after, oid):
    """Return ordered members only when the whole function declarations agree."""
    members, left = external_function_declarations(before, oid)
    _, right = external_function_declarations(after, oid)
    return members if left==right else []


def changed_external_function_members(before, after, oid):
    """Select a complete nonempty collection that needs newly compiled bytes."""
    members, target = external_function_declarations(after, oid)
    if members and (before is None or external_function_declarations(before, oid)[1] != target):
        return members
    return []


def without_external_functions(raw):
    text = raw.decode('utf-8-sig')
    root, _ = xml_namespaces.parse(text)
    children = root[0].find(export.Q + 'ChildObjects')
    functions = children.findall(export.Q + 'Function') if children is not None else []
    if not functions:
        return raw
    spans = xml_compare.element_spans(raw, root, {children, *functions})
    start, end = spans[children]
    opening = xml_compare.XML_START_TAG.match(raw, start).end()
    closing = raw.rindex(b'</', opening, end)
    parts = []
    cursor = opening
    for node in functions:
        left, right = spans[node]
        parts.append(raw[cursor:left])
        cursor = right
    parts.append(raw[cursor:closing])
    content = b''.join(parts)
    if not content.strip():
        return raw[:opening-1]+b'/>'+raw[end:]
    return raw[:opening]+content+raw[closing:]


def plan_external_functions(data, frozen, selected, submitted, source, *, reference_owners=None, removed=()):
    """Prove functions that can be copied into an existing source's new body."""
    import cf_records
    import native_collections
    import object_resources
    candidates = {}
    for oid in sorted(selected):
        definition = data['objects'][oid]['definition']
        if definition is None or definition['kind'] != 'ExternalDataSource':
            continue
        path = definition['path']
        if path not in submitted or path not in data['files']:
            continue
        before = frozen_bytes(Path(frozen), path, data['files'][path])
        functions = unchanged_external_functions(before, submitted[path], oid)
        if functions:
            candidates[oid]=functions
    if not candidates:return {}
    source_files={}
    for oid in selected if reference_owners is None else reference_owners:
        definition=data['objects'][oid]['definition']
        if definition is not None:
            path=definition['path']
            source_files[path]=frozen_bytes(Path(frozen),path,data['files'][path])
    rebind=object_resources.rebinding_identities(object_resources.xml_records(source_files),
        object_resources.xml_records(submitted),removed)
    bodies=cf_records.read_records(source,candidates)
    result={}
    for oid,functions in candidates.items():
        body=bodies[oid]
        row = native_collections.describe_external_functions(body, oid, functions, rebind=rebind)
        if row is not None:
            result[oid] = row
    return result


def build(data,frozen,selected,submitted,*,owners=None,preserve_children=(),preserve_classes=None,
          project_subsystems=False,carried_collections=None,source=None,platform=None,
          preserve_source_paths=None,available_files=None,external_functions=None,source_declarations=None,field_inputs=None):
    def read_body(oid):
        import cf_records

        return cf_records.read_records(source,{oid})[oid]

    if external_functions:
        submitted=dict(submitted)
        for oid in external_functions:
            path=data['objects'][oid]['definition']['path']
            submitted[path]=without_external_functions(submitted[path])
    references=common_attribute_context.Resolver(data,source,platform)
    submitted=references.bind_submitted(selected,submitted)
    selection=Selection(data,frozen,selected,submitted,preserve_children=preserve_children,
                        preserve_classes=preserve_classes,project_subsystems=project_subsystems,
                        carried_collections=carried_collections,common_references=references,available_files=available_files,
                        read_body=read_body if source is not None else None,platform=platform)
    selection.field_inputs.update(field_inputs or {})
    verify_preserved(selection,preserve_source_paths,source_declarations)
    for oid in sorted(set(owners or ())):selection.include(oid,'resource owner')
    selection.closure()
    files=selection.files()
    total=sum(len(raw) for raw in files.values())
    if len(files)>limits.get('export_files') or total>limits.get('export_total_bytes') or any(len(raw)>limits.get('export_file_bytes') for raw in files.values()):
        raise ValueError('Bootstrap compilation context exceeds export limits')
    rows={name:dict(bytes=len(raw),sha256=repository_cache.digest(raw)) for name,raw in sorted(files.items())}
    manifest=dict(schema=1,kind='bootstrap-declaration-closure',object_ids=sorted(selection.used),selected_ids=sorted(selected),
                  context_ids=sorted(selection.used-set(selected)),files=rows,
                  reasons={oid:sorted(values) for oid,values in sorted(selection.reasons.items())},source_object_count=len(data['objects']))
    if owners is not None and set(owners)!=set(selected):manifest['owner_ids']=sorted(owners)
    if selection.preserve_children:manifest['preserved_children']=sorted(selection.preserve_children)
    if selection.preserve_classes:manifest['preserved_classes']={oid:sorted(values) for oid,values in sorted(selection.preserve_classes.items())}
    if external_functions:manifest['external_source_functions']=external_functions
    if references.bindings:manifest['common_attribute_references']=dict(sorted(references.bindings.items()))
    if selection.external_type_owners:manifest['external_type_owners']=sorted(selection.external_type_owners)
    return files,manifest


def prepare(data,frozen,selected,submitted,directory,*,owners=None,preserve_children=(),preserve_classes=None):
    directory=Path(directory)
    if directory.exists():raise ValueError('Compilation context output must be new')
    files,manifest=build(data,frozen,selected,submitted,owners=owners,preserve_children=preserve_children,preserve_classes=preserve_classes)
    from export_snapshot import write_files
    write_files(directory,files,exclusive=True)
    return manifest


def root_context_inputs(data,body,platform,files,*,with_dependencies,registration_fallback=None,include_extension=False):
    """Supply native root identities and select verified registrations in the target graph."""
    from xml.etree import ElementTree as E
    from native_configuration_reader import contained_objects,stored_collections
    from native_metadata import Parser
    from platform_profiles import version_parts

    object_id=data['root_id']
    documents=Parser(body.decode('utf-8-sig')).documents()
    groups=contained_objects(documents,object_id,platform,include_extension=include_extension)
    old_xml=version_parts(platform)[:2]<=(8,3)
    compatibility='Version8_3_27' if old_xml else 'Version8_5_1'
    metadata=E.Element('MetaDataObject',{'xmlns':export.Q[1:-1],'xmlns:xr':compiled_graph.XR[1:-1],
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
            sources.append(Parser(registration_fallback.decode('utf-8-sig')).documents())
        registered=set()
        for records in sources:
            for class_id,members in stored_collections(records,object_id,platform,include_extension=include_extension).items():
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


def build_for_cf(data,frozen,selected,submitted,source,platform,*,owners=None,preserve_children=(),preserve_classes=None,carried_collections=None,project_subsystems=False,preserve_source_paths=None,external_functions=None):
    """Use the frozen root declaration when available, otherwise verify native registrations."""
    import partial_home_page,native_input_context

    field_inputs={}
    submitted=native_input_context.compiler_inputs(data,submitted,source,platform,field_inputs=field_inputs,frozen=frozen)
    data,submitted,home_forms=partial_home_page.compiler_inputs(data,submitted,source,platform)
    root=data['root_id']
    data,submitted,ancestors=bootstrap_ancestors.subsystem_context(data,source,platform,set(selected)|set(owners or ()),submitted)
    if data['objects'][root]['definition'] is None:
        if root in selected:raise ValueError('Changing the root requires a source configuration declaration')
        if source is None:raise ValueError('Temporary root requires the original source CF')
        import cf_records
        body=cf_records.read_records(source,{root})[root]
        data,submitted=root_context_inputs(data,body,platform,submitted,with_dependencies=True)
    files,manifest=build(data,frozen,selected,submitted,owners=owners,preserve_children=preserve_children,
        preserve_classes=preserve_classes,carried_collections=carried_collections,project_subsystems=project_subsystems,
        source=source,platform=platform,preserve_source_paths=preserve_source_paths,external_functions=external_functions,
        field_inputs=field_inputs)
    if ancestors:manifest['native_subsystem_ancestors']=ancestors
    if home_forms:manifest['native_home_page_forms']=home_forms
    return files,manifest


def write_root_resource_context(directory,data,frozen,body,platform,files,*,with_dependencies=False,project_subsystems=False,source=None):
    from export_snapshot import write_files
    import partial_home_page

    data,files,_=partial_home_page.compiler_inputs(data,files,source,platform)
    context,inputs=root_context_inputs(data,body,platform,files,with_dependencies=with_dependencies)
    if with_dependencies:
        inputs,_=build(context,frozen,set(),inputs,owners=[data['root_id']],project_subsystems=project_subsystems)
    write_files(directory,inputs,exclusive=True)
