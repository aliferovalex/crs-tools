"""Select declarations and preserve native context for addressed compilation."""

from crs_tools.changes import (
    bootstrap_context,
    common_attribute_context,
    root_registration_edits,
)
from crs_tools.exports import object_xml_changes
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_configuration_reader, native_streams
from crs_tools.storage.frozen_inputs import frozen_bytes


class Selection(bootstrap_context.Selection):
    def __init__(self,context,structure,*,preserve_children=(),preserve_classes=None,
                 context_root=False,project_subsystems=False,exchange_participants=None,compiler_declarations=None,
                 supplied_functions=None):
        self.context=context;self.new=set(structure['plan']['new_ids'])
        self.context_root=context_root
        self.retained=structure['plan'].get('opaque_relocations',{})
        self.selector_owners={}
        self.form_targets={}
        self.input_types={}
        self.unavailable_types=set()
        self.exchange_participants=exchange_participants
        selected=set(structure['plan']['object_ids'])
        if context_root:selected.discard(context.root)
        self.external_functions = unchanged_external_functions(context, structure, selected - self.new)
        self.supplied_functions = supplied_functions or {}
        references=common_attribute_context.AddressedResolver(structure['data'],context,selected)
        files=references.bind_submitted(selected,structure['files'])
        super().__init__(structure['data'],context.frozen,selected,files,
            preserve_children=preserve_children,preserve_classes=preserve_classes,
            carried_collections=structure['plan'].get('carried_collections'),
            project_subsystems=project_subsystems or 'standalone_exchange' in structure['plan'],common_references=references,
            read_body=lambda oid:context.read({oid})[oid],platform=context.request['platform'],
            available_files=compiler_declarations)
        from crs_tools.changes import native_input_context
        self.submitted=dict(self.submitted)
        for key in selected:
            path=self.data['objects'][key]['definition']['path']
            if path in self.submitted:
                self.submitted[path]=native_input_context.addressed(self,path,self.submitted[path])
        bootstrap_context.verify_preserved(self)

    def include(self,key,reason):
        if key in self.retained:
            definition=self.data['objects'][key]['definition']
            path=definition['path'] if definition else key
            raise ValueError('Materialize the whole relocated compiler dependency: '+path)
        super().include(key,reason)

    def declaration(self, key):
        raw = super().declaration(key)
        if key in self.external_functions or key in self.supplied_functions:
            return bootstrap_context.without_external_functions(raw)
        return raw

    def text(self,key):
        """Read real declarations without pulling unselected form resources."""
        if key not in self.new and not (self.context_root and key==self.root):
            name=self.context.data['objects'][key]['definition']['path']
            if name in self.available_files:return super().text(key)
            participants=self.exchange_participants
            temporary=participants.declarations.get(key) if participants else None
            if temporary is None:
                try:self.context.declaration(key)
                except object_xml_changes.ExportUnavailable:
                    temporary=participants.declaration(key) if participants else None
                    if temporary is None:raise
            if temporary is None:self.data['files'].setdefault(name,self.context.data['files'][name])
            else:self.available_files[name]=temporary
        return super().text(key)

    def scan_file(self,name,raw,reason):
        if not name.endswith('/Ext/Form.xml'):
            return super().scan_file(name,raw,reason)
        from crs_tools.changes import native_input_context

        projected=native_input_context.addressed(self,name,raw)
        super().scan_file(name,projected,reason)
        if projected!=raw:self.projected_forms.setdefault(name,projected)

    def closure(self):
        used=super().closure()
        if self.exchange_participants:self.exchange_participants.verify_usage(used,self.reasons)
        return used

    def resource(self,key,codec):
        if key in self.new:raise ValueError('New lifecycle resource must be supplied as a whole file')
        self.context.resources(key,codec=codec)
        self.data['files'].update(self.context.data['files'])
        for name,row in self.context.data['entries'].items():
            if row['owner_id']==key:self.data['entries'][name]=row
        return super().resource(key,codec)


def unchanged_external_functions(context, structure, selected):
    """Only a whole, independently read source declaration can authorize pruning."""
    retained = {}
    moved = structure['plan'].get('relocated_objects', {})
    for key in selected - moved.keys():
        definition = context.data['objects'][key]['definition']
        if definition is None or definition['kind'] != 'ExternalDataSource':
            continue
        path = definition['path']
        if path not in structure['files']:
            continue
        original = frozen_bytes(context.frozen, path, context.data['files'][path])
        functions = bootstrap_context.unchanged_external_functions(original, structure['files'][path], key)
        if not functions:
            continue
        if not {identity for identity, _ in functions} <= native_streams.identities(context.objects[key][0]):
            raise ValueError('External data source functions are absent from its native descriptor')
        retained[key] = functions
    return retained


def changed_external_functions(context, structure):
    selected={}
    for oid in structure['plan']['object_ids']:
        definition=structure['data']['objects'][oid]['definition']
        if definition is None or definition['kind']!='ExternalDataSource':continue
        path=definition['path']
        if path not in structure['files']:continue
        before=None
        if oid in context.rows:
            original=context.data['objects'][oid]['definition']['path']
            before=frozen_bytes(context.frozen,original,context.data['files'][original])
        if members:=bootstrap_context.changed_external_function_members(before,structure['files'][path],oid):
            selected[oid]=members
    return selected


def compilation_selection(context,structure,*,native_root=False,**options):
    if native_root:
        args=(structure['data'],context.image[context.root],context.request['platform'],structure['files'])
        plan=structure['plan']
        if root_registration_edits.has_edits(plan):
            roles=plan.get('root_default_roles')
            inherited=roles if roles and not roles.get('explicit') else None
            data,files=root_registration_edits.compiler_inputs(*args,plan['root_registrations'],default_roles=inherited)
        else:data,files=bootstrap_context.root_context_inputs(*args,with_dependencies=True)
        structure=dict(structure,data=data,files=files)
    return Selection(context,structure,context_root=native_root,**options)


def native_root_feature(context):
    root=context.root
    frame=context.frames[root]
    tree=native.Parser(context.image[root].decode('utf-8-sig')).documents()
    identities=native_configuration_reader.contained_objects(tree,root,context.request['platform'])
    common=identities[native_configuration_reader.ROOT_FEATURE_CLASS]
    if native.val(frame.metadata[2])!=native_configuration_reader.ROOT_CLASS or common not in native_streams.identities(frame.metadata):
        raise ValueError('Invalid resource owner for opaque configuration root')
    return common
