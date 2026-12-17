"""Lazy real snapshot declarations and resources for shared compilation."""
from frozen_inputs import relative as relative_path
import hashlib
from pathlib import Path,PurePosixPath

import bootstrap_context,compiled_metadata,configuration_export as export
import common_attribute_context
import external_data,metadata_identifiers,metadata_structure
import metadata_references
import native_metadata as native,native_streams,object_view_context,object_xml_changes
import partial_baseline as partial,repository_cache
import serialization_context as contexts
import resource_limits as limits
import export_coverage


class ContextRequired(ValueError):
    pass


class SnapshotBatchLimit(ValueError):
    """The read itself can be retried with fewer owners."""


class Context:
    def __init__(self,request,oid,original,bindings,folder,fetcher):
        supplied=request['sources']
        if not (supplied.get('context') or supplied.get('inventory')):
            raise ContextRequired('Addressed bootstrap requires coherent metadata context')
        self.request,self.supplied,self.oid,self.fetcher=request,supplied,oid,fetcher
        if 'inventory' in supplied:
            import root_append

            self.root,self.rows,self.objects=root_append.compact_inventory(supplied,oid)
        else:
            self.root,self.rows,self.objects=repository_cache.inventory(supplied['context'])
        self.image={};self.frames={};self.encoded={};self.exported=set();self.full=set();self.resource_codecs=set();self.source_dependencies={};self.active=set();self.native_bytes=0
        self.snapshot_descriptors={}
        self.packed_digests={}
        self.body_batch_limit=None
        self.folder=folder;self.frozen=folder/'xml';self.frozen.mkdir(parents=True)
        self.data=dict(objects={},files={},entries={})
        labels=metadata_identifiers.class_labels();done=set()
        def summary(key):
            if key in self.data['objects']:return self.data['objects'][key]
            if key in done:raise ValueError('Cyclic addressed metadata ownership')
            done.add(key);m=self.objects[key][0];parent=native.val(m[3]);kind=labels.get(native.val(m[2]))
            if kind:kind=metadata_structure.xml_name(kind)
            if kind and kind!='CommonForm' and kind.endswith('Form'):kind='Form'
            if kind and kind!='CommonTemplate' and kind.endswith('Template'):kind='Template'
            name=native.val(m[9]);native_streams.asset_component(name)
            definition=None
            if kind:
                if parent==native.ZERO:path='Configuration.xml'
                else:
                    owner=summary(parent)['definition']
                    if owner:
                        prefix='' if owner['kind']=='Configuration' else str(PurePosixPath(owner['path']).with_suffix(''))+'/'
                        path=prefix+export.folder(kind)+'/'+name+'.xml'
                    else:path=None
                if path:definition=dict(path=path,kind=kind,name=name)
            row=dict(class_id=native.val(m[2]),parent_id=parent,definition=definition)
            self.data['objects'][key]=row;return row
        for key in self.objects:summary(key)
        self.data['root_id']=self.root
        self.owners={}
        for key,row in self.rows.items():
            self.data['objects'][key]['entries']=[key,*row['externals']]
            for name in (key,*row['externals']):self.data['entries'][name]=dict(owner_id=key,outputs=[],status='opaque')
        self.owners={name:row['owner_id'] for name,row in self.data['entries'].items()}
        for encoded in supplied['snapshots']:self.accept(encoded)
        if original is not None:
            self.store(oid,original,bindings);self.exported.add(oid);self.full.add(oid)

    def decode_snapshot(self,encoded,expected):
        snapshot=encoded if isinstance(encoded,external_data.VersionIndex) else native.decode_storage(encoded)
        (key,saved,compressed,streams),=external_data.iter_native(snapshot,partial_externals=True)
        if expected is not None and key!=expected:raise ValueError('Addressed snapshot body belongs to another object: '+expected)
        if key not in self.objects:raise ValueError('Addressed snapshot is outside coherent metadata graph')
        if len(saved)!=3:raise ValueError('Snapshot/context mismatch: invalid document count')
        current=self.objects[key]
        contexts.validate_metadata(saved[0],current[0],key)
        frame=contexts.SnapshotContext(saved,current,compressed)
        compiled_metadata.validate_graph(frame,key,self.objects,allow_bound_dependency=True)
        return key,frame,native.inflate(compressed),streams

    def accept(self,encoded,*,expected=None):
        key,frame,body,streams=self.decode_snapshot(encoded,expected)
        if key in self.image and self.image[key]!=body:raise ValueError('Addressed context body changed')
        self.remember(key,body);self.frames[key]=frame;self.encoded[key]=encoded
        for name,raw in streams.items():
            if native.val(frame.saved[0][0])=='6':
                self.packed_digests[name]=hashlib.sha1(raw).hexdigest()
            value=native.inflate(raw)
            if name in self.image and self.image[name]!=value:raise ValueError('Addressed context stream changed')
            self.remember(name,value)

    def remember(self,name,raw):
        if name not in self.image:
            self.native_bytes+=len(raw)
            if self.native_bytes>limits.get('image_bytes'):raise ValueError('Addressed context exceeds image_bytes')
        self.image[name]=raw

    def load(self,key,streams=()):
        self.load_selected({key:set(streams)})

    def fetch_snapshots(self,keys,streams):
        if self.fetcher is None:raise ValueError('Missing addressed bootstrap source snapshots: '+keys[0])
        result=self.fetcher(keys,streams)
        if (any(result.get(field)!=self.supplied[field] for field in ('repository_id','repository_version','repository'))
                or result.get('platform')!=self.request['platform']):
            raise ValueError('Repository changed during addressed bootstrap source read')
        if result.get('repository_version_after',result['repository_version'])!=result['repository_version']:
            raise ValueError('Repository changed during addressed bootstrap source read')
        if set(result['snapshots'])!=set(keys):raise ValueError('Addressed bootstrap snapshot selection differs')
        descriptions=result.get('descriptions')
        if descriptions is not None:
            if descriptions.keys()!=result['snapshots'].keys():
                raise ValueError('Addressed bootstrap descriptor selection differs')
            for oid,row in descriptions.items():
                if self.snapshot_descriptors.setdefault(oid,row)!=row:
                    raise ValueError('Addressed bootstrap source descriptor changed: '+oid)
        return result['snapshots']

    def snapshot_batch(self,keys,selection):
        streams=[dict(owner_id=oid,name=name) for oid in keys for name in sorted(selection[oid])]
        try:
            snapshots=self.fetch_snapshots(keys,streams)
        except SnapshotBatchLimit:
            if len(keys)==1:raise
            midpoint=len(keys)//2
            self.body_batch_limit=min(self.body_batch_limit or midpoint,midpoint)
            yield from self.snapshot_batch(keys[:midpoint],selection)
            yield from self.snapshot_batch(keys[midpoint:],selection)
        else:
            for key in keys:yield key,snapshots[key]

    def missing_snapshots(self,selection):
        # Keep each owner's complete requested set in one snapshot, including
        # retained streams that must be proven together with newly loaded ones.
        missing=sorted(oid for oid,names in selection.items()
                       if oid not in self.image or not names<=self.image.keys())
        limit=limits.get('read_context_bodies')
        start=0
        while start<len(missing):
            size=min(limit,self.body_batch_limit or limit)
            yield from self.snapshot_batch(missing[start:start+size],selection)
            start+=size

    def load_selected(self,selection):
        for key,encoded in self.missing_snapshots(selection):
            self.accept(encoded,expected=key)
            if not selection[key]<=self.image.keys():
                raise ValueError('Addressed bootstrap source streams are incomplete')

    def load_bodies(self,keys):
        self.load_selected(dict.fromkeys(keys,frozenset()))

    def iter_bodies(self,keys):
        """Read pinned source bodies for validation without retaining snapshots."""
        keys=set(keys)
        for key in sorted(keys&self.image.keys()):yield key,self.image[key]
        for key,encoded in self.missing_snapshots(dict.fromkeys(keys,frozenset())):
            _,_,body,_=self.decode_snapshot(encoded,key)
            yield key,body

    def read(self,names):
        names=set(names)
        grouped={}
        for name in names:
            if name not in self.owners:raise ValueError('Unowned addressed source record: '+name)
            key=self.owners[name];grouped.setdefault(key,set())
            if name!=key:grouped[key].add(name)
        self.load_selected(grouped)
        return {name:self.image[name] for name in names}

    def sources(self):
        versions={key:object_xml_changes.compiler_record_versions(self.objects[key][0])
                  for key in self.frames}
        return dict(self.supplied,snapshots=list(self.encoded.values()),_native_input=dict(
            image=self.image,objects=self.objects,versions=versions),descriptions={key:dict(
            class_id=native.val(docs[0][2]),parent_id=native.val(docs[0][3]),name=native.val(docs[0][9])) for key,docs in self.objects.items()})

    def prerequisites(self,key):
        self.load_prerequisites({key})

    def load_prerequisites(self,keys,*,include_extension=False):
        """Load declarations referenced by the selection, without their external payloads."""
        pending=set(keys)-self.active
        labels=metadata_identifiers.class_labels()
        while pending:
            self.load_bodies(pending)
            self.active.update(pending)
            next_bodies=set()
            for oid in sorted(pending):
                kind=labels.get(self.rows[oid]['class_id'])
                if kind is None:raise ValueError('Unknown addressed bootstrap context class')
                dependencies=native.metadata_relations(self.objects[oid][0][14])
                plan=object_view_context.plan(self.image[oid],oid,kind,self.request['platform'],relations=dependencies,
                                              include_extension=include_extension)
                values=set(plan['references'])
                references=values & self.objects.keys()
                if plan.get('feature_references'):
                    references.update(object_view_context.reference_owners(
                        ((key,docs[0]) for key,docs in self.objects.items()),plan['feature_references']))
                embedded=values-self.objects.keys()
                if embedded:
                    for owner in dependencies.keys() & self.objects.keys():
                        if embedded & native_streams.identities(self.objects[owner][0]):
                            references.add(owner)
                references.discard(oid)
                if references:self.source_dependencies.setdefault(oid,set()).update(references)
                parent=self.rows[oid]['parent_id']
                next_bodies.update(references)
                if parent!=native.ZERO:next_bodies.add(parent)
            pending=next_bodies-self.active

    def store(self,key,files,bindings=None):
        definition=self.data['objects'][key]['definition']
        bindings=dict(bindings or {definition['path']:key})
        for name,raw in files.items():
            relative_path(name);path=self.frozen/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
            self.data['files'][name]=dict(bytes=len(raw),sha256=repository_cache.digest(raw),owner_ids=[key])
            record=bindings.get(name)
            if record:
                entry=self.data['entries'][record]
                if name not in entry['outputs']:entry['outputs'].append(name)
                entry['status']='supported'

    def store_assets(self,key,files,keys):
        """Store only the declaration and independently proven owned files."""
        definition=self.data['objects'][key]['definition'];path=definition['path']
        node=partial.metadata(self.frozen/path,key)
        bindings=export_coverage.require_complete_export({name:self.image[name] for name in keys},
            {key:dict(id=key,**definition,node=node)},files)
        bindings[path]=key
        self.store(key,{name:files[name] for name in bindings},bindings)

    def declaration(self,key):
        if key in self.exported:return
        self.prerequisites(key)
        metadata_references.source_predefined_context(key,self.objects,self.image,self.request['platform'],self.read)
        parent=self.rows[key]['parent_id'];converter_frames={key:self.objects[key][0]}
        if parent in self.objects:converter_frames[parent]=self.objects[parent][0]
        converter_owner=object_xml_changes.owned_template_parent(self.image,
            converter_frames,key,self.request['platform']) or key
        if converter_owner!=self.root:
            # Some owner decoders resolve stored Form/Template names before
            # returning metadata XML. Bodies suffice; their layouts/modules
            # remain unrequested unless the compilation actually needs them.
            self.load_bodies(child for child,row in self.rows.items() if row['parent_id']==converter_owner)
        if parent in self.rows:
            labels=metadata_identifiers.class_labels()
            parent_kind=labels.get(self.rows[parent]['class_id'],'')
            kind=labels.get(self.rows[key]['class_id'],'')
            if kind.endswith('Form') and parent_kind in ('Table','Cube','DimensionTable') and key+'.0' in self.rows[key]['externals']:
                self.load(key,{key+'.0'})
        files=object_xml_changes.export(Path(self.request['executable']),self.request['platform'],self.sources(),key,
            self.folder/('declaration-'+key),declaration_only=True)
        expected=self.data['objects'][key]['definition']
        if expected is None or set(files)!={expected['path']}:raise ValueError('Addressed declaration differs from verified metadata path')
        self.store(key,files);self.exported.add(key)

    def resources(self,key,*,codec=None):
        if key in self.full:return
        if codec is not None:
            if (key,codec) in self.resource_codecs:return
            self.declaration(key);definition=self.data['objects'][key]['definition']
            node=partial.metadata(self.frozen/definition['path'],key)
            owners=native_streams.asset_owners({key:dict(id=key,**definition,node=node)})
            keys={name for name in self.rows[key]['externals'] if name.partition('.')[0] in owners and
                native_streams.routes(owners[name.partition('.')[0]]['kind']).get('.'+name.partition('.')[2],{}).get('codec')==codec}
            if keys:
                import object_resources
                object_resources.read_source(self,key,keys)
            self.resource_codecs.add((key,codec));return
        self.prerequisites(key);self.load(key,self.rows[key]['externals'])
        import native_predefined_reader

        kind=metadata_identifiers.class_labels().get(self.rows[key]['class_id'])
        if kind in native_predefined_reader.FAMILIES:
            stream=key+native_predefined_reader.FAMILIES[kind][1]
            if stream in self.image:
                metadata_references.resource_predefined_context(key,kind,'Predefined',stream,self.objects,self.image,
                                                               self.request['platform'],self.read)
        files=object_xml_changes.export(Path(self.request['executable']),self.request['platform'],self.sources(),key,
            self.folder/('resources-'+key),verify_form_owner=True)
        self.declaration(key);self.store_assets(key,files,self.rows[key]['externals'])
        self.exported.add(key);self.full.add(key)


class Selection(bootstrap_context.Selection):
    def __init__(self,context,selected,submitted,*,preserve_children=()):
        self.context=context
        data=context.data
        root=context.root
        self.native_root_context=data['objects'][root]['definition'] is None
        if self.native_root_context:
            data,submitted=bootstrap_context.root_context_inputs(
                data,context.read({root})[root],context.request['platform'],submitted,with_dependencies=True)
        references=common_attribute_context.AddressedResolver(data,context,set(selected))
        files=references.bind_submitted(selected,submitted)
        super().__init__(data,context.frozen,selected,files,preserve_children=preserve_children,
            common_references=references,read_body=lambda oid:context.read({oid})[oid],platform=context.request['platform'])
        bootstrap_context.verify_preserved(self)

    def text(self,key):
        """Contextual form metadata does not require compiling its layout."""
        if not (self.native_root_context and key==self.context.root):self.context.declaration(key)
        return super().text(key)

    def resource(self,key,codec):
        self.context.resources(key,codec=codec)
        return super().resource(key,codec)
