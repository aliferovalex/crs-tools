"""Verify the calculation register search mode omitted by the stock exporter."""
from xml.etree import ElementTree

from crs_tools.metadata import native_identity
from crs_tools.formats.xml_qnames import MD as Q
from crs_tools.metadata.native_object_profiles import generated_layout
from crs_tools.metadata.native_inline import at as native_at
from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_object_profiles
from crs_tools.changes import xml_compare
from crs_tools.formats import xml_namespaces


PROPERTY=Q+'FullTextSearch'
DEFAULT='Use'


def from_native(raw,platform,oid,name):
    documents=native.Parser(raw.decode('utf-8-sig')).documents()
    if len(documents)!=1:raise ValueError('Invalid native CalculationRegister context: '+oid)
    native_identity.common_identity(documents,oid,name)
    body=documents[0]
    layout=generated_layout(body,native_object_profiles.layout('CalculationRegister',platform))
    rule=layout['scalar_properties']['FullTextSearch']
    value=native_at(body,rule['path'])
    if isinstance(value,native.Atom) and not value.quoted:
        for mode,code in rule['values'].items():
            if native.val(value)==str(code):return mode
    raise ValueError('Unsupported native CalculationRegister FullTextSearch: '+oid)


def compiler_property(node,name,*,selected,read_body=None,platform=None):
    """Fill the omitted property in the temporary declaration only."""
    props=node.find(Q+'Properties')
    if props is None or props.find(PROPERTY) is not None:return False
    oid=node.get('uuid')
    if props.findtext(Q+'Name')!=name:raise ValueError('CalculationRegister context declaration name differs: '+oid)
    mode=DEFAULT
    if not selected:
        if read_body is None:return False
        mode=from_native(read_body(oid),platform,oid,name)
    node=ElementTree.SubElement(props,PROPERTY)
    node.text=mode
    return True


def declaration(raw,oid,name):
    text=raw.decode('utf-8-sig')
    tree,scopes=xml_namespaces.parse(text)
    if tree.tag!=Q+'MetaDataObject' or len(tree)!=1 or tree[0].tag!=Q+'CalculationRegister' or tree[0].get('uuid')!=oid:
        raise ValueError('CalculationRegister declaration identity differs: '+oid)
    props=tree[0].find(Q+'Properties')
    if props is None or props.findtext(Q+'Name')!=name:
        raise ValueError('CalculationRegister declaration name differs: '+oid)
    return text,tree,scopes,props


def compiler_xml(raw,oid,name):
    text,tree,scopes,_=declaration(raw,oid,name)
    if not compiler_property(tree[0],name,selected=True):return raw
    return xml_namespaces.render(tree,text,scopes).encode('utf-8')


def search_property(raw,oid,name):
    text,tree,scopes,props=declaration(raw,oid,name)
    fields=props.findall(PROPERTY)
    if not fields:return DEFAULT,None
    field=fields[0]
    if len(fields)!=1 or len(field) or field.attrib or field.text not in (DEFAULT,'DontUse'):
        raise ValueError('Invalid CalculationRegister FullTextSearch property: '+oid)
    if field.text!=DEFAULT:return field.text,None
    props.remove(field)
    return DEFAULT,xml_namespaces.render(tree,text,scopes).encode('utf-8')


def matches_export(path,target,exported,body,platform,oid,name):
    wanted,target_without_default=search_property(target,oid,name)
    actual,exported_without_default=search_property(exported,oid,name)
    if wanted!=actual or from_native(body,platform,oid,name)!=wanted:return False
    if xml_compare.file_equal(path,target,exported):return True
    if (target_without_default is None)==(exported_without_default is None):return False
    return xml_compare.file_equal(path,target_without_default or target,exported_without_default or exported)


def equivalent_default(path,before,after,oid,name):
    """Compare only the explicit and omitted spellings of the default mode."""
    try:
        old,plain_before=search_property(before,oid,name)
        new,plain_after=search_property(after,oid,name)
    except ValueError:
        # Renames and replacements still go through normal whole-file planning.
        return False
    return (old==new==DEFAULT and (plain_before is None)!=(plain_after is None)
            and xml_compare.file_equal(path,plain_before or before,plain_after or after))


def verified_alias(path,before,after,body,platform,oid,name):
    return equivalent_default(path,before,after,oid,name) and from_native(body,platform,oid,name)==DEFAULT
