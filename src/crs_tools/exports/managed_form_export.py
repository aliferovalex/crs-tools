"""Locate managed layouts in export reports and build temporary form declarations."""
from xml.etree import ElementTree as ET

from crs_tools.exports import module_asset_export
from crs_tools.formats.xml_qnames import MD


LAYOUT_PATH = '/Ext/Form.xml'
FAILED_LAYOUT = 'source.form.layout-8-5-1 unsupported'
CONDITIONAL_REJECTION = 'OpaqueDcsFormAttributesConditionalAppearance'


def managed_layout_paths(rows, directory):
    layouts = {}
    for key,row in rows.items():
        if not key.endswith('.0') or row.get('part_count')!=1:
            continue
        if row.get('disposition')=='supported':
            paths = [path for path in row.get('outputs',()) if path.endswith(LAYOUT_PATH)]
            if len(paths)>1:
                raise ValueError('Multiple managed form layouts belong to one native record: '+key)
            if paths:
                layouts[key], = paths
        elif (row.get('disposition')=='failed' and not row.get('outputs')
              and any(marker in row.get('message','') for marker in (FAILED_LAYOUT,CONDITIONAL_REJECTION))):
            oid = key.removesuffix('.0')
            declaration = rows.get(oid,{})
            outputs = declaration.get('outputs',())
            if declaration.get('disposition')!='supported' or len(outputs)!=1:
                continue
            name, = outputs
            if not name.endswith('.xml'):
                continue
            owner = module_asset_export.owner_declaration(directory,name,oid)
            if owner is not None and owner[0] in ('Form','CommonForm'):
                layouts[key] = name.removesuffix('.xml')+LAYOUT_PATH
    return layouts


def form_declaration(oid,name,version,*,kind='CommonForm'):
    declaration=ET.Element(MD+'MetaDataObject',version=version)
    metadata=ET.SubElement(declaration,MD+kind,uuid=oid)
    properties=ET.SubElement(metadata,MD+'Properties')
    ET.SubElement(properties,MD+'Name').text=name
    ET.SubElement(properties,MD+'FormType').text='Managed'
    return ET.tostring(declaration,encoding='utf-8',xml_declaration=True)
