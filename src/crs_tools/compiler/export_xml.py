"""Read complete export files and metadata XML identities."""
from crs_tools.formats.native_metadata import guid
from crs_tools.formats import xml_namespaces
from pathlib import Path
from xml.etree import ElementTree as E
from crs_tools.runtime import resource_limits as limits

Q='{'+xml_namespaces.MD+'}'
def read(path):
    path=Path(path)
    if not path.is_file() or path.stat().st_size>limits.get('export_file_bytes'):raise ValueError('Missing or oversized export file: '+str(path))
    return path.read_text(encoding='utf-8-sig')


def metadata(text):
    return declaration(text)[0]


def declaration(text):
    if '<!DOCTYPE' in text.upper():raise ValueError('DOCTYPE is unsupported')
    root=E.fromstring(text)
    if root.tag!=Q+'MetaDataObject' or len(root)!=1:raise ValueError('Expected one metadata object XML, not Ext/Form.xml')
    obj=root[0];kind=obj.tag.removeprefix(Q)
    if obj.tag!=Q+kind or set(obj.attrib)!={'uuid'}:raise ValueError('Invalid metadata XML object')
    oid=guid(obj.get('uuid'));props=obj.findall(Q+'Properties')
    if len(props)!=1:raise ValueError('Missing or duplicate Properties')
    names=props[0].findall(Q+'Name')
    if len(names)!=1 or len(names[0]) or not names[0].text:raise ValueError('Missing or duplicate object Name')
    return (kind,oid,names[0].text),obj


def metadata_xml(raw,oid):
    if b'<!DOCTYPE' in raw.upper():raise ValueError('Partial export DOCTYPE is unsupported')
    top=E.fromstring(raw)
    if top.tag!=Q+'MetaDataObject' or len(top)!=1 or top[0].get('uuid')!=oid:
        raise ValueError('Partial metadata identity differs from native owner: '+oid)
    return top[0]


def object_xml(record):
    if '_xml_files' in record:return record['_xml_files'][record['path']].decode('utf-8-sig')
    if 'xml' in record:return record['xml']
    return E.tostring(record['node'],encoding='unicode')


def form_xml(record, files):
    name=record['path'][:-4]+'/Ext/Form.xml'
    if name not in files:raise ValueError('Missing form export file: '+name)
    return files[name].decode('utf-8-sig')


ASSIGNMENT_FIELDS={'Configuration':('DefaultLanguage','Language'), 'Document':('Numerator','DocumentNumerator'),
        'ChartOfAccounts':('ExtDimensionTypes','ChartOfCharacteristicTypes'), 'BusinessProcess':('Task','Task')}


def declared_assignment(record,*,field=None):
    if field is None:
        field,_=ASSIGNMENT_FIELDS[record['kind']]
    q=Q
    fields=record['node'].findall(q+'Properties/'+q+field)
    if len(fields)>1 or any(node.attrib or len(node) for node in fields):
        raise ValueError(f'Invalid extension {record["kind"]}.{field} declaration: {record["id"]}')
    return (fields[0].text or '') if fields else ''


def template_declaration(oid, kind, name, template_type, version):
    wrapper = E.Element(Q+'MetaDataObject', version=version)
    metadata = E.SubElement(wrapper, Q+kind, uuid=oid)
    properties = E.SubElement(metadata, Q+'Properties')
    E.SubElement(properties, Q+'Name').text = name
    E.SubElement(properties, Q+'Synonym')
    E.SubElement(properties, Q+'Comment')
    E.SubElement(properties, Q+'TemplateType').text = template_type
    return E.tostring(wrapper, encoding='utf-8', xml_declaration=True)
