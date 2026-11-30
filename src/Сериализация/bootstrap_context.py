"""Verified XML declaration closure for a disposable ibcmd compilation context.

Whole declarations supply all properties. Stored child lists may be pruned
for context or after proving selected owners retain their original children.
The caller restores those native collections and verifies whole results.
"""
from pathlib import Path
import compiled_graph,configuration_export as export,metadata_identifiers
import metadata_structure,metadata_type_sets,partial_baseline,repository_cache
import resource_limits as limits,xml_metadata_references,xml_namespaces
import metadata_references,native_streams
import common_attribute_context
import common_form_attributes
import xml_compare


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
    def __init__(self,data,frozen,selected,submitted,*,preserve_children=(),preserve_classes=None,project_subsystems=False,carried_collections=None,common_references=None):
        self.data,self.frozen,self.selected,self.submitted=data,Path(frozen),set(selected),submitted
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
        self.include(self.root,'root declaration')
        for oid in selected:self.include(oid,'selected owner')

    def reserve(self,name,size):
        partial_baseline.relative(name)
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
            path=self.data['objects'][oid]['definition']['path']
            if path in self.submitted:raw=self.submitted[path]
            else:
                row=self.data['files'][path];file=self.frozen/partial_baseline.relative(path)
                self.reserve(path,row['bytes'])
                if file.is_symlink() or self.frozen.resolve() not in file.resolve().parents or not file.is_file() or file.stat().st_size!=row['bytes'] or limits.file_digest(file)!=row['sha256']:
                    raise ValueError('Changed or unsafe compilation-context declaration: '+path)
                raw=file.read_bytes()
            text=raw.decode('utf-8-sig');xml_metadata_references.read(text)
            root,scopes=xml_namespaces.parse(text)
            if root.tag!=export.Q+'MetaDataObject' or len(root)!=1 or root[0].get('uuid')!=oid:
                raise ValueError('Compilation-context declaration identity differs')
            if self.project_subsystems and oid not in self.selected and root[0].tag==export.Q+'Subsystem':
                content=root[0].find(export.Q+'Properties/'+export.Q+'Content')
                if content is not None and len(content):
                    content[:]=[]
                    text=xml_namespaces.render(root,text,scopes)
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

    def alias(self,value,reason):
        if value in metadata_type_sets.profile():
            if metadata_type_sets.groups()[value] is not None:self.include(self.root,reason)
            return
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
        self.include(found[0],reason)

    def scan(self,text,reason):
        refs,types=xml_metadata_references.read(text)
        for value,kind in sorted(refs):self.reference(value,reason+': '+kind,kind)
        for value in sorted(types):self.alias(value,reason+': type')

    def scan_file(self,name,raw,reason):
        if not xml_compare.xml_file(name):return
        if not name.endswith('.xml'):xml_compare.file_document(name,raw)
        oid=self.common_paths.get(name)
        if oid is not None and self.contextual_common(oid):
            self.include(oid,reason)
            return
        text=raw.decode('utf-8-sig')
        self.scan(text,reason)
        if not self.common_attributes or not name.endswith('/Ext/Form.xml'):return
        candidates=common_form_attributes.candidate_names(text)
        prior=self.data['files'].get(name)
        if prior and name in self.submitted:
            path=self.frozen/partial_baseline.relative(name)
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
                    self.scan(self.text(oid),'declaration '+oid)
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
            path=self.frozen/partial_baseline.relative(name);row=self.data['files'][name]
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
        return result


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


def verify_preserved(selection):
    """Authorize pruning only from unchanged whole stored-child declarations."""
    for oid in selection.preserve_children|selection.preserve_classes.keys():
        path=selection.data['objects'][oid]['definition']['path'];proof=selection.data['files'][path]
        from partial_compilation import frozen_file
        before=partial_baseline.metadata(frozen_file(selection.frozen,path,proof),oid)
        after=xml_namespaces.parse(selection.text(oid))[0][0]
        left=stored_members(before);right=stored_members(after)
        if oid in selection.preserve_classes:
            tags={row.get('item_class_id'):row['xml_name'] for row in metadata_structure.profile(before.tag.removeprefix(export.Q))['collections'] if row['storage']=='stored_name' and row.get('item_class_id')}
            if not selection.preserve_classes[oid]<=tags.keys():raise ValueError('Unknown preserved metadata collection class')
            left={cls:left.get(tags[cls],[]) for cls in selection.preserve_classes[oid]}
            right={cls:right.get(tags[cls],[]) for cls in selection.preserve_classes[oid]}
        if before.tag!=after.tag or after.get('uuid')!=oid or left!=right:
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
        from partial_compilation import frozen_file
        before=partial_baseline.metadata(frozen_file(Path(frozen),path,data['files'][path]),oid)
        after=xml_namespaces.parse(structure['files'][path].decode('utf-8-sig'))[0][0]
        if before.tag!=after.tag or after.get('uuid')!=oid:raise ValueError('Preserved collection owner identity differs')
        left=stored_members(before);right=stored_members(after)
        classes={row['item_class_id'] for row in metadata_structure.profile(definition['kind'])['collections']
            if row['storage']=='stored_name' and row.get('item_class_id') and left.get(row['xml_name'],[])==right.get(row['xml_name'],[])
            and memberships[0][oid].get(row['item_class_id'],set())==memberships[1][oid].get(row['item_class_id'],set())}
        if classes:result[oid]=sorted(classes)
    return result


def build(data,frozen,selected,submitted,*,owners=None,preserve_children=(),preserve_classes=None,project_subsystems=False,carried_collections=None,source=None,platform=None):
    references=common_attribute_context.Resolver(data,source,platform)
    submitted=references.bind_submitted(selected,submitted)
    selection=Selection(data,frozen,selected,submitted,preserve_children=preserve_children,
                        preserve_classes=preserve_classes,project_subsystems=project_subsystems,
                        carried_collections=carried_collections,common_references=references)
    verify_preserved(selection)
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
    if references.bindings:manifest['common_attribute_references']=dict(sorted(references.bindings.items()))
    return files,manifest


def prepare(data,frozen,selected,submitted,directory,*,owners=None,preserve_children=(),preserve_classes=None):
    directory=Path(directory)
    if directory.exists():raise ValueError('Compilation context output must be new')
    files,manifest=build(data,frozen,selected,submitted,owners=owners,preserve_children=preserve_children,preserve_classes=preserve_classes)
    from export_snapshot import write_files
    write_files(directory,files,exclusive=True)
    return manifest


def root_context_inputs(data,body,platform,files,*,with_dependencies):
    """Supply compiler setup and real identities for an unchanged native root."""
    from xml.etree import ElementTree as E
    from native_configuration_reader import contained_objects,stored_collections
    from native_metadata import Parser
    from platform_profiles import version_parts

    object_id=data['root_id']
    documents=Parser(body.decode('utf-8-sig')).documents()
    groups=contained_objects(documents,object_id,platform)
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
        for class_id,members in stored_collections(documents,object_id,platform).items():
            for oid in members:
                row=data['objects'].get(oid)
                if row is not None and row['definition'] is not None and (row['parent_id'],row['class_id'])==(object_id,class_id):
                    E.SubElement(children,tags[class_id]).text=row['definition']['name']
    path='Configuration.xml'
    if path in files:raise ValueError('Temporary root cannot replace a submitted configuration declaration')
    inputs={**files,path:E.tostring(metadata,encoding='utf-8',xml_declaration=True)}
    owner=dict(data['objects'][object_id],definition=dict(path=path,kind='Configuration',name='CRSResourceContext'))
    return dict(data,objects={**data['objects'],object_id:owner}),inputs


def build_for_cf(data,frozen,selected,submitted,source,platform,*,owners=None,preserve_children=(),preserve_classes=None,carried_collections=None,project_subsystems=False):
    """Use the frozen root declaration when available, otherwise verify native registrations."""
    root=data['root_id']
    if data['objects'][root]['definition'] is None:
        if root in selected:raise ValueError('Changing the root requires a source configuration declaration')
        if source is None:raise ValueError('Temporary root requires the original source CF')
        import ibcmd_backend
        body=ibcmd_backend.read_records(source,{root})[root]
        data,submitted=root_context_inputs(data,body,platform,submitted,with_dependencies=True)
    return build(data,frozen,selected,submitted,owners=owners,preserve_children=preserve_children,
        preserve_classes=preserve_classes,carried_collections=carried_collections,project_subsystems=project_subsystems,
        source=source,platform=platform)


def write_root_resource_context(directory,data,frozen,body,platform,files,*,with_dependencies=False,project_subsystems=False):
    from export_snapshot import write_files
    context,inputs=root_context_inputs(data,body,platform,files,with_dependencies=with_dependencies)
    if with_dependencies:
        inputs,_=build(context,frozen,set(),inputs,owners=[data['root_id']],project_subsystems=project_subsystems)
    write_files(directory,inputs,exclusive=True)
