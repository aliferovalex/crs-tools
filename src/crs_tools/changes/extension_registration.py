"""Registration state identifiers, ordered flag edits and inherited property slots."""
import re
from xml.parsers import expat
from xml.sax.saxutils import escape

from crs_tools.formats.xml_qnames import MD as Q

from crs_tools.formats import native_metadata as native
from crs_tools.metadata import native_identity


ADDRESSING_STATE='5448b2cc-2952-4876-878f-5c418068bc31'
STATE_IDS={
    'ObjectModule':'a637f77f-3840-441d-a1c3-699c8c5cb7e0',
    'ManagerModule':'d1b64a2c-8078-4982-8190-8f81aefda192',
    'RecordSetModule':'9f36fd70-4bf4-47f6-b235-935f73aab43f',
    'ValueManagerModule':'3e58c91f-9aaa-4f42-8999-4baf33907b75',
    'CommandModule':'078a6af8-d22c-4248-9c33-7e90075a3d2c',
    'Module':'d5963243-262e-4398-b4d7-fb16d06484f6',
    'Flowchart':'db3ee9cf-18c2-46b9-baed-8774629bae57',
    'Template':'8eb4fad1-1fa6-403e-970f-2c12dbb43e23',
    'Form':'32e087ab-1491-49b6-aba7-43571b41ac2b',
    'FormType':'e3331ed0-3854-478d-b6b5-4f14acdd6edb',
    'Task':'e0084c38-04d3-4089-a4f0-40735edd1528',
    'Addressing':'ecd25ed0-49f3-4efc-accc-aef0ad1da2fe',
    'MainAddressingAttribute':'6ac2b7da-1ae1-4c98-9cc9-45415e84ac92',
    'CurrentPerformer':'d7bee74f-4650-4970-a96a-e11b9adfaa7d',
    'DefaultObjectForm':'b69601f3-4cf6-11d4-9415-008048da11f9',
    'DefaultFolderForm':'b69601f4-4cf6-11d4-9415-008048da11f9',
    'DefaultListForm':'b69601f5-4cf6-11d4-9415-008048da11f9',
    'DefaultChoiceForm':'b69601f6-4cf6-11d4-9415-008048da11f9',
    'DefaultFolderChoiceForm':'2b191b80-4ada-11d6-a3c9-0050bae0a776',
    'AuxiliaryObjectForm':'98388ad1-7b6f-4049-bfdb-02b3e3789cdc',
    'AuxiliaryFolderForm':'53c0f725-cc2e-4a43-a19b-3740401a996b',
    'AuxiliaryListForm':'367b60f5-2ad5-4399-a6b0-3dd8e4ac3650',
    'AuxiliaryChoiceForm':'4f0c02fe-c9da-4f51-ae93-e69119d4eb2c',
    'AuxiliaryFolderChoiceForm':'8c626437-9d8e-44dc-b70d-fc827b097643',
    'DefaultForm':'3e8c558e-64b4-405d-8ad3-7faf63b866ba',
    'AuxiliaryForm':'2b017861-cb7f-449d-812a-3bd6a81b0177',
    'DefaultSettingsForm':'60b51f1c-0ba8-4004-bfe3-430bd20b68a8',
    'AuxiliarySettingsForm':'4f4cf10a-99fa-4139-9a31-731e409d3a9e',
    'DefaultVariantForm':'1021f579-255c-47c6-a880-01bfd163449e',
    'AuxiliaryVariantForm':'1831ac47-f9ec-4720-919a-480f5a5c874d',
    'MainDataCompositionSchema':'43678597-7217-4072-81e0-568f44ff6f3d',
}
BASE_OBJECT_STATE='9595ddd6-e72c-47ad-a156-672db811628c'
SUBSYSTEM_COLLECTION_STATE='c6690627-40cf-4741-8719-4e7feb832b84'
SUBSYSTEM_INTERFACE_STATE='7f676314-716a-4d54-8335-a71a3857b21c'
FORM_OWNER_ADOPTION_KINDS={'Catalog','Document','Report','DataProcessor'}
FORM_OWNER_ADOPTION_STATE='cf4abea3-37b2-11d4-940f-008048da11f9'
BEFORE_BASE_STATES={STATE_IDS['CurrentPerformer'],ADDRESSING_STATE,
                    SUBSYSTEM_COLLECTION_STATE,FORM_OWNER_ADOPTION_STATE,STATE_IDS['MainDataCompositionSchema']}
FAILED_PROPERTY=re.compile(
    r'failed to project ((?:[^/]+/){1,3}[^/]+\.xml): adopted ([A-Za-z]+) ([0-9a-f-]{36}) '
    r'lists property ([0-9a-f-]{36}), which the extension export does not know(?: in state ([23]))?'
)
def register_adoption(common,binding,flags):
    """Replace a verified own registration with a counted adopted one."""
    key=native_identity.common_identity_uuid(common)
    if binding in (key,native.ZERO) or native.render(common[5:])!='{0,0,'+native.ZERO+',0}':
        raise ValueError('Unexpected own registration for first adoption: '+key)
    common[5:]=[native.atom(value) for value in (
        1,len(flags),*(value for pair in flags.items() for value in pair),binding,0)]


def registration_flags(common):
    pairs=list(zip(common[7:-2:2],common[8:-2:2]))
    flags={native.val(identity):native.val(flag) for identity,flag in pairs}
    return flags if len(flags)==len(pairs) else None


def update_states(common,overrides):
    pairs=list(zip(common[7:-2:2],common[8:-2:2]))
    updated=[pair for pair in pairs if native.val(pair[0]) not in overrides]
    for identity,value in overrides.items():
        if value is None:
            continue
        pair=(native.atom(identity),native.atom(value))
        if identity in BEFORE_BASE_STATES:
            position,=(index for index,(key,_) in enumerate(updated) if native.val(key)==BASE_OBJECT_STATE)
            updated.insert(position,pair)
        else:
            updated.append(pair)
    common[6:-2]=[native.atom(len(updated)),*(item for pair in updated for item in pair)]


def xdto_namespace_field(documents,common):
    if len(documents)!=1 or len(documents[0])!=3:
        return None
    tag,wrapper,children=documents[0]
    if (native.render(tag)!='1' or native.render(children)!='0' or not isinstance(wrapper,list)
            or len(wrapper)!=3 or native.render(wrapper[0])!='1' or wrapper[1] is not common):
        return None
    namespace=wrapper[2]
    return namespace if isinstance(namespace,native.Atom) and namespace.quoted else None


def insert_xml(raw,start,end,elements,path):
    if raw[end-2:end]==b'/>':
        name=raw[start+1:end-2].split(None,1)[0]
        return raw[:end-2]+b'>\n\t\t\t'+elements+b'</'+name+b'>'+raw[end:]
    closing=raw.rfind(b'</',start,end)
    if closing<0:
        raise ValueError('Expected a complete adopted object declaration: '+path)
    return raw[:closing]+elements+raw[closing:]


def replace_root_registrations(raw, ordered):
    """Change only the registrations section, preserving the compiler's root XML spelling."""
    ordered=tuple(ordered)
    parser=expat.ParserCreate(namespace_separator='}')
    section=[Q[1:]+name for name in ('MetaDataObject','Configuration','ChildObjects')]
    path=[]
    start=end=None
    prefix=''

    def open_element(name,_):
        nonlocal start,prefix
        path.append(name)
        if path==section:
            if start is not None:
                raise ValueError('Duplicate CFE root registrations')
            at=parser.CurrentByteIndex
            start=raw.index(b'>',at)+1
            tag=raw[at+1:start-1].split(None,1)[0].rstrip(b'/')
            prefix=tag[:-len(b'ChildObjects')].decode('utf-8')

    def close_element(_):
        nonlocal end
        if path==section:
            end=parser.CurrentByteIndex
        path.pop()

    parser.StartElementHandler=open_element
    parser.EndElementHandler=close_element
    parser.Parse(raw,True)
    if start is None or end is None or start>end:
        raise ValueError('Cannot locate CFE root registrations')
    if any(not kind.startswith(Q) or not kind.removeprefix(Q).isidentifier() or not name for kind,name in ordered):
        raise ValueError('Invalid CFE root registration')
    tags=[(prefix+kind.removeprefix(Q),escape(name)) for kind,name in ordered]
    lines=[f'\t\t\t<{kind}>{name}</{kind}>' for kind,name in tags]
    replacement=('\r\n'+'\r\n'.join(lines)+'\r\n\t\t').encode('utf-8')
    if raw[start-2:start]==b'/>':
        return raw if not tags else raw[:start-2]+b'>'+replacement+f'</{prefix}ChildObjects>'.encode('utf-8')+raw[end:]
    return raw[:start]+replacement+raw[end:]
