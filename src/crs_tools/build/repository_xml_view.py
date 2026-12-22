"""Контекст читаемого объекта и передача нативных снимков в ibcmd-rs."""
from collections import deque
from contextlib import nullcontext
from pathlib import Path
import subprocess

from crs_tools.repository import external_data
from crs_tools.metadata import metadata_identifiers
from crs_tools.changes import metadata_references
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_predefined_reader
from crs_tools.metadata import native_streams
from crs_tools.changes import object_changes
from crs_tools.exports import object_xml_changes
from crs_tools.repository.repository_objects import encoded_snapshot, public_description
from crs_tools.runtime import resource_limits as limits


def _name(description):
    return {key: description[key] for key in ('class_id', 'parent_id', 'name')}


def _children(plan):
    return {oid for collection in plan['collections'] for oid in collection['ids']}


def _named_values(plan):
    return bool(plan.get('named_value_context') or plan.get('predefined_resource_dependencies'))


class RepositoryXMLView:
    def __init__(self, repository, params, *, sources_only=False):
        self.repository = repository
        self.platform = repository.session.platform
        self.oid = params['object_id']
        self.declaration_only = params.get('declaration_only', False)
        self.scoped = self.declaration_only or params.get('scoped', False)
        self.context_names = set(params.get('context_names', ()))
        self.body_limit = limits.ContextBudget(repository.work).body_limit
        self.context_limit = None
        self.context_unavailable = False
        self.named_values = False
        self.names = {}
        self.snapshots = {}
        self.version = repository.session.version()
        reading = (repository.pinned_descriptions(self.version) if sources_only and self.scoped
                   else nullcontext(repository.descriptions))
        with reading as describe:
            self._collect(describe, params, sources_only=sources_only)
        repository.check_version(self.version)

    def _collect(self, describe, params, *, sources_only):
        ids = {self.oid} if self.scoped else None
        descriptions = describe(ids)
        if self.oid not in descriptions:
            raise ValueError('Selected object is absent from repository descriptors')
        self.description = descriptions[self.oid]
        class_id = self.description['class_id']
        kind = metadata_identifiers.class_labels().get(class_id, '')
        if sources_only and params.get('managed_form_stream_only'):
            stream_names = [self.oid + suffix for suffix, route in native_streams.routes(kind).items()
                            if route['codec'] == 'ManagedForm']
            if not self.scoped or self.declaration_only:
                raise ValueError('Scoped form preparation requires a managed form stream')
            if not stream_names:
                # The selected object can be a parent in the general lifecycle route.
                return
            if len(stream_names) != 1:
                raise ValueError('Selected form has no unique managed stream')
            self._add(self.description, with_streams=False, stream_names=stream_names)
        else:
            self._add(self.description, with_streams=not self.declaration_only)
        adopted=(object_xml_changes.adopted_resource_codec(kind,self.oid,self._parts(self.oid)[1])
                 if kind.endswith('Template') or kind=='XDTOPackage' else None)
        self.verified_read = not sources_only and (
            class_id in (metadata_identifiers.class_id('FunctionalOption'),
                         metadata_identifiers.class_id('FunctionalOptionsParameter'))
            or (not self.declaration_only and class_id == metadata_identifiers.class_id('Role')
                and bool(self.snapshots[self.oid].entries[self.oid][1][3])))
        if not self.verified_read and self.scoped:
            metadata, plan = self._plan(self.oid)
            self.named_values = _named_values(plan)
            scoped_owners=bool(plan.get('feature_references')) or any(
                group['ids'] and group['tag'] in ('Form','Template') for group in plan['collections'])
            self.verified_read=not sources_only and (self.named_values or scoped_owners)
            if not self.verified_read:
                self._collect_scoped(metadata,plan,describe,picture_context=adopted=='Template' and not self.declaration_only)
        elif not self.verified_read:
            self._collect_full(descriptions,verify_values=not sources_only)
        if adopted and not (self.verified_read or self.context_unavailable):
            root,=(oid for oid in self.snapshots if self.names[oid]['parent_id']==native.ZERO)
            self._collect_extension_language(describe,root)
            providers=params.get('template_providers')
            if adopted=='Template' and providers and not self.context_unavailable:
                self._collect_template_providers(describe,root,providers)

    def _collect_extension_language(self, describe, root):
        from crs_tools.metadata import native_configuration_reader

        _,body,_=self._parts(root)
        documents=native.Parser(body.decode('utf-8-sig')).documents()
        language,_=native_configuration_reader.default_language_field(documents,root,self.platform,include_extension=True)
        if language is None or language in self.snapshots or self._limit_reached():
            return
        descriptor=describe({language})[language]
        if (descriptor['parent_id'],descriptor['class_id'])!=(root,metadata_identifiers.class_id('Language')):
            raise ValueError('Addressed extension default language has an invalid registration')
        self._add(descriptor,with_streams=False)

    def _collect_template_providers(self, describe, root, providers):
        from crs_tools.metadata import native_configuration_reader
        from crs_tools.metadata import native_object_reader
        from crs_tools.repository import repository_metadata

        collections={}
        scopes={}
        picture_class=metadata_identifiers.class_id('CommonPicture')

        def members_of(owner, cls):
            if owner not in collections:
                _,body,_=self._parts(owner)
                documents=native.Parser(body.decode('utf-8-sig')).documents()
                if owner==root:
                    collections[owner]=native_configuration_reader.stored_collections(
                        documents,root,self.platform,include_extension=True)
                else:
                    owner_kind=metadata_identifiers.class_labels()[self.names[owner]['class_id']]
                    collections[owner]=native_object_reader.stored_collections(documents,owner_kind)
            return set(collections[owner].get(cls,()))

        def registry(owner, cls):
            key=owner,cls
            if key not in scopes:
                members=members_of(owner,cls)
                rows=describe(members) if members else {}
                if rows.keys()!=members or any((row['id'],row['class_id'],row['parent_id'])!=(oid,cls,owner)
                                               for oid,row in rows.items()):
                    raise ValueError('Addressed template provider descriptors differ from their native collection')
                for oid,row in rows.items():
                    descriptor=_name(row)
                    if self.names.setdefault(oid,descriptor)!=descriptor:
                        raise ValueError('Addressed template provider descriptor changed')
                scopes[key]=rows
            return scopes[key]

        def load(descriptor):
            oid=descriptor['id']
            picture=descriptor['class_id']==picture_class
            if oid not in self.snapshots:
                if self._limit_reached():
                    return False
                self._add(descriptor,with_streams=picture)
            elif picture:
                docs,_,streams=self._parts(oid)
                if repository_metadata.stream_versions(docs[0]).keys()!=streams.keys():
                    self._add(descriptor,with_streams=True)
            return True

        for path,optional in providers['paths']:
            owner=root
            for kind,name in path:
                cls=metadata_identifiers.class_id(kind)
                known=[oid for oid in members_of(owner,cls)&self.snapshots.keys()
                       if self.names[oid]==dict(class_id=cls,parent_id=owner,name=name)]
                if len(known)==1 and cls!=picture_class:
                    owner,=known
                    continue
                matches=[row for row in registry(owner,cls).values() if row['name']==name]
                if not matches and optional:
                    break
                if len(matches)!=1:
                    raise ValueError('Missing or ambiguous registered template provider: '+kind+'.'+name)
                selected,=matches
                if not load(selected):
                    return
                owner=selected['id']
        if providers['style_ids']:
            styles=registry(root,metadata_identifiers.class_id('StyleItem'))
            for oid in providers['style_ids']:
                if oid not in styles:
                    raise ValueError('Missing registered template StyleItem: '+oid)
                if not load(styles[oid]):
                    return

    def _add(self, description, *, with_streams, stream_names=()):
        oid = description['id']
        name = _name(description)
        if oid in self.names and self.names[oid] != name:
            raise ValueError('Addressed context description changed')
        self.names[oid] = name
        self.snapshots[oid] = self.repository.read_snapshot(description, self.version,
            with_streams=with_streams, stream_names=stream_names)

    def _parts(self, oid):
        (_, docs, body, streams), = external_data.iter_native(self.snapshots[oid], {oid}, partial_externals=True)
        return docs, native.inflate(body), streams

    def _plan(self, oid):
        docs, body, streams = self._parts(oid)
        return docs[0], object_xml_changes.snapshot_context(oid, self.platform, body, docs[0], streams)

    def _limit_reached(self):
        if self.body_limit is None or len(self.snapshots) < self.body_limit:
            return False
        self.context_limit = 'read_context_bodies'
        self.context_unavailable = True
        return True

    def _collect_scoped(self, metadata, plan, describe, *, picture_context=False):
        parent = self.description['parent_id']
        parents = {parent} - {native.ZERO}
        references = set(plan['references'])
        candidates = set(plan['dependencies']) | references | _children(plan) | parents
        graph_backed = len(candidates) > 255 or bool(plan.get('feature_references'))
        if graph_backed:
            graph = self.repository.context_graph(self.version)
            resolved = object_xml_changes.addressed_context(graph, self.oid, metadata, plan, self.context_names)
            pending = deque(resolved['body_ids'])
            if self.body_limit is not None and len(pending) + 1 > self.body_limit:
                self.context_limit = 'read_context_bodies'
                self.context_unavailable = True
                return
            self.names.update((row['id'], _name(row)) for row in resolved['descriptions'] if row['id'] != self.oid)
            descriptions = describe(set(pending))
        else:
            descriptions = describe(candidates, allow_missing=True)
            self.names.update((key, _name(row)) for key, row in descriptions.items())
            pending = deque(sorted(parents))
            pending.extend(oid for oid, row in descriptions.items()
                           if oid in references or row['name'] in self.context_names)
        while pending:
            oid = pending.popleft()
            if oid in self.snapshots:
                continue
            if self._limit_reached():
                return
            if oid not in descriptions:
                descriptions.update(describe({oid}))
            descriptor=descriptions[oid]
            picture=picture_context and oid in references and descriptor['class_id']==metadata_identifiers.class_id('CommonPicture')
            self._add(descriptor,with_streams=picture)
            parent = descriptions[oid]['parent_id']
            if not graph_backed and parent != native.ZERO:
                pending.append(parent)

    def _collect_full(self, descriptions, *, verify_values=False):
        self.names.update((oid, _name(row)) for oid, row in descriptions.items())
        pending = deque([self.oid])
        processed = set()
        descendants = {self.oid}
        graph = None
        while pending:
            oid = pending.popleft()
            if oid in processed:
                continue
            if oid not in self.snapshots:
                if self._limit_reached():
                    return
                if oid not in descriptions:
                    raise ValueError('Missing ancestor in the repository index')
                self._add(descriptions[oid], with_streams=True)
            processed.add(oid)
            parent = descriptions[oid]['parent_id']
            if parent != native.ZERO:
                pending.append(parent)
            try:
                metadata, plan = self._plan(oid)
                self.named_values |= _named_values(plan)
                if oid==self.oid and self.named_values and verify_values:
                    self.verified_read=True
                    return
                if plan.get('feature_references'):
                    if graph is None:
                        graph = self.repository.context_graph(self.version)
                    pending.extend(object_xml_changes.addressed_context(graph, oid, metadata, plan, ())['body_ids'])
            except (ValueError, KeyError, IndexError):
                self.context_unavailable = True
                return
            pending.extend(ref for ref in plan['references'] if ref in descriptions)
            if _named_values(plan):
                providers=set(plan.get('predefined_resource_dependencies',()))
                if plan.get('named_value_context'):providers.update(plan['dependencies'])
                classes={metadata_identifiers.class_id(kind) for kind in native_predefined_reader.FAMILIES}
                pending.extend(key for key in (providers & descriptions.keys()) - processed
                               if descriptions[key]['class_id'] in classes)
            if parent != native.ZERO and oid in descendants:
                for collection in plan['collections']:
                    descendants.update(collection['ids'])
                    pending.extend(collection['ids'])

    def _compiler_input(self):
        image, objects, versions = {}, {}, {}
        budget = limits.ContextBudget(self.repository.work)
        used = 0
        for oid in self.snapshots:
            docs, body, streams = self._parts(oid)
            objects[oid] = docs
            versions[oid] = object_xml_changes.compiler_record_versions(docs[0])
            used += len(body)
            budget.require(used)
            image[oid] = body
            for name, compressed in streams.items():
                if name in image:
                    raise ValueError('Duplicate context stream')
                raw = native.inflate(compressed)
                used += len(raw)
                budget.require(used)
                image[name] = raw
        return dict(descriptions=self.names, snapshots=[], _native_input=dict(
            image=image, objects=objects, versions=versions))

    def _result(self):
        return dict(description=public_description(self.description), repository_version=self.version)

    def _read_verified(self, executable, work):
        """Use the verified whole files also read as preparation sources."""
        from crs_tools.changes import object_bootstrap
        from crs_tools.changes import object_resources
        from crs_tools.exports import object_view_context

        if self._limit_reached():
            raise ValueError('Verified XML context needs a root snapshot')
        repository = self.repository
        source = dict(repository=repository.session.alias, repository_id=repository.repository_id(),
                      repository_version=self.version, platform=self.platform)
        graph = repository.context_graph(self.version)

        def fetch(ids, streams):
            if self.body_limit is not None and len(self.snapshots.keys() | set(ids)) > self.body_limit:
                self.context_limit = 'read_context_bodies'
                raise ValueError('Verified XML context exceeds read_context_bodies')
            descriptions = repository.descriptions(set(ids))
            names = {oid: [] for oid in ids}
            for row in streams:
                names[row['owner_id']].append(row['name'])
            for oid in ids:
                self._add(descriptions[oid], with_streams=False, stream_names=names[oid])
            repository.check_version(self.version)
            return dict(source, snapshots={oid: self.snapshots[oid] for oid in ids})

        request = dict(executable=executable, platform=self.platform,
            sources=dict(source, context=graph, snapshots=[self.snapshots[self.oid]]))
        context = object_bootstrap.Context(request, self.oid, None, None, work, fetch)
        include_children=self.named_values and not self.scoped
        files={};seen=set();pending=deque([self.oid]);total=0
        while pending:
            oid=pending.popleft()
            if oid in seen:raise ValueError('Duplicate stored child in verified XML context')
            seen.add(oid)
            row=context.rows[oid]
            streams=row['externals']
            if streams and not self.declaration_only:
                owned=object_resources.read_source(context,oid,set(streams))
            else:
                context.declaration(oid)
                path=context.data['objects'][oid]['definition']['path']
                owned={path:(context.frozen/path).read_bytes()}
            if files.keys() & owned.keys():raise ValueError('Competing XML read paths')
            files.update(owned)
            total+=sum(map(len,owned.values()))
            if len(files)>limits.get('export_files') or total>limits.get('export_total_bytes'):
                raise ValueError('Verified XML read exceeds export limits')
            if include_children and row['parent_id']!=native.ZERO:
                kind=metadata_identifiers.class_labels()[row['class_id']]
                plan=object_view_context.plan(context.image[oid],oid,kind,self.platform)
                pending.extend(sorted(_children(plan)))
        return files

    def sources(self):
        repository_id = self.repository.repository_id()
        self.repository.check_version(self.version)
        result = dict(self._result(), repository_id=repository_id, repository=self.repository.session.alias,
                      descriptions=self.names, context_unavailable=self.context_unavailable,
                      snapshots=[encoded_snapshot(index) for index in self.snapshots.values()])
        if self.context_limit:
            result['context_limit'] = self.context_limit
        return result

    def read(self, executable):
        result = self._result()
        if not self.declaration_only:
            result['native'] = object_changes.compare(dict(object_id=self.oid, after=self.snapshots[self.oid]))
        note = '' if self.declaration_only else '. Native contents are present'
        if self.context_limit:
            result['representation'] = dict(status='unavailable', reason='XML read exceeds ' + self.context_limit + note)
            return result
        try:
            if self.context_unavailable:
                raise ValueError('Context unavailable')
            work = self.repository.work / 'compiler'
            work.mkdir()
            if self.verified_read:
                files = self._read_verified(executable, work)
            else:
                files = object_xml_changes.export(Path(executable), self.platform, self._compiler_input(), self.oid, work,
                    current_read=True, declaration_only=self.declaration_only, verify_form_owner=self.scoped or self.named_values)
            if self.named_values:
                for path,raw in files.items():
                    if path.endswith('.xml') and b'DesignTimeRef' in raw:
                        metadata_references.required(raw.decode('utf-8-sig'))
            result['representation'] = dict(status='available', files=[
                dict(path=name, **object_changes.value(raw)) for name, raw in sorted(files.items())])
        except limits.ContextCapacityExceeded as error:
            result['representation'] = dict(status='unavailable', reason=str(error) + note)
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError):
            reason = ('XML read exceeds ' + self.context_limit if self.context_limit else
                      'Compiler cannot export the selected object with its available context')
            result['representation'] = dict(status='unavailable', reason=reason + note)
        if self.verified_read:
            self.repository.check_version(self.version)
        return result
