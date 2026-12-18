"""Read verified native layouts, generated types and companion file declarations."""
import json
import copy
from functools import lru_cache
from pathlib import Path

from crs_tools.formats import native_metadata as s
from crs_tools.metadata.metadata_structure import object_profiles as profiles


def xml_kind(kind):
    """XML export names can differ from native repository class labels."""
    if kind in profiles():return profiles()[kind].get('xml_kind',kind)
    # Referenced classes do not need an active full-object converter.
    from crs_tools.metadata import metadata_structure
    try:return metadata_structure.profile(kind)['xml_name']
    except ValueError:return kind


def module_files(kind):
    return profiles().get(kind,{}).get('modules',{})


def content_files(kind):
    return profiles().get(kind,{}).get('files',{})


def generated_name(kind,category,name):
    rule=layout(kind) if kind in profiles() else {}
    return rule.get('generated_prefixes',{}).get(category,xml_kind(kind)+category)+'.'+name


@lru_cache(maxsize=None)
def generated_owner_chain(kind):
    """Return the configured classes from the scope root to the type owner."""
    parent=profiles().get(kind,{}).get('owner_kind')
    return (*generated_owner_chain(parent),kind) if parent else (kind,)


def reference_type(kind):
    rule=layout(kind);category=rule.get('reference_category','Ref')
    if rule['generated_slots'] and category in rule.get('generated_categories',('Object','Ref','Selection','List','Manager')):
        return rule.get('reference_prefix',kind+'Ref'),category
    return None


@lru_cache(maxsize=None)
def reference_types(kind):
    default=reference_type(kind);result={} if default is None else {default[0]:default[1]}
    rule=layout(kind)
    if not rule['generated_slots']:return result
    for category in rule.get('generated_categories',('Object','Ref','Selection','List','Manager')):
        result[generated_name(kind,category,'')[:-1]]=category
    return result


@lru_cache(maxsize=1)
def generated_layouts():
    return json.loads(Path(__file__).with_name('generated_reference_layouts_851.json').read_text(encoding='utf-8'))


@lru_cache(maxsize=None)
def _layout(kind, platform_profile):
    path=Path(__file__).with_name(kind.lower()+'_layout_851.json')
    supplement=generated_layouts().get(kind)
    value=json.loads(path.read_text(encoding='utf-8')) if path.is_file() or supplement is None else {}
    if supplement:value.update(supplement)
    value.update(value.pop('platform_overrides',{}).get(platform_profile,{}))
    from crs_tools.metadata.forms import native_form_profiles
    roles=native_form_profiles.role_profiles().get(kind,{}).get('properties',{})
    if roles:
        references=value.setdefault('reference_values',{})
        for name,path in roles.items():
            rule=dict(path=path,target=native_form_profiles.form_kind(kind),owner_kind=kind)
            if name in references and references[name]!=rule:raise ValueError('Conflicting owner form reference profile: '+kind+'.'+name)
            references[name]=rule
    return value


def layout(kind, platform='8.5.1.1529'):
    """Full converters and opaque patches share the same native form-role map."""
    from crs_tools.runtime import platform_profiles
    return copy.deepcopy(_layout(kind,platform_profiles.profile(platform)))


def common_path(layout):
    return layout.get('common_path',[1,layout.get('common_slot',9)]+([] if layout.get('common_direct') else [1]))


def matches_generated_shape(body,shape):
    if (not isinstance(body,list) or len(body)<2 or not isinstance(body[1],list)
            or len(body[1])!=shape['header_length'] or s.val(body[0])!=shape['body_marker']
            or s.val(body[1][0])!=shape['header_marker']):
        return False
    prefix=shape.get('header_prefix',[])
    if any(not isinstance(value,s.Atom) or s.val(value)!=marker
           for value,marker in zip(body[1],prefix)):
        return False
    length=shape.get('body_length')
    if length is not None and len(body)!=length:return False
    slot=shape.get('body_count_slot')
    if slot is not None:
        return len(body)>slot and s.val(body[slot])==str(len(body)-slot-1)
    return length is not None


def generated_layout(body,layout):
    """Select the proven identity layout before following any UUID slots."""
    for variant in layout.get('generated_layout_variants',()):
        if matches_generated_shape(body,variant['generated_shape']):
            return layout | variant
    shape=layout.get('generated_shape')
    if shape is None:
        template=s.Parser(layout['template']).documents()[0]
        shape=dict(body_length=len(template),header_length=len(template[1]),
                   body_marker=s.val(template[0]),header_marker=s.val(template[1][0]))
    if not any(matches_generated_shape(body,row) for row in (shape,*layout.get('alternate_generated_shapes',()))):
        raise ValueError('Unsupported reference type native layout')
    return layout


def omitted_form_properties(kind, body):
    """Return absent form roles only for an exact, verified alternate shape."""
    for shape in generated_layouts().get(kind,{}).get('alternate_generated_shapes',()):
        roles=shape.get('omitted_form_roles')
        if roles and matches_generated_shape(body,shape):
            return roles
    return ()
