"""Read-only proof that owned CF assets were represented in a full XML export.

This checks representation and compound-file completeness, not XML property
equivalence. ibcmd's complete reverse-export comparison remains a separate step.
"""
import base64
from bisect import bisect_left
import io
from pathlib import PurePosixPath as Path
import re
import struct
import xml.etree.ElementTree as ET

import cf_container
import native_metadata as s
import native_predefined_reader
import native_resource_references
import native_streams

Q='{http://v8.1c.ru/8.3/MDClasses}'
XR='{http://v8.1c.ru/8.3/xcf/readable}'


def declaration_node(root,oid,kind,expected_name=None):
    if root.tag!=Q+'MetaDataObject' or len(root)!=1:
        raise ValueError('Compiler declaration differs from native identity')
    node=root[0]
    if (node.tag!=Q+kind or node.get('uuid')!=oid
            or expected_name is not None and node.findtext(Q+'Properties/'+Q+'Name')!=expected_name):
        raise ValueError('Compiler declaration differs from native identity')
    return node


def _group(raw):
    docs=s.Parser(raw.decode('utf-8-sig')).documents()
    if len(docs)!=1 or not isinstance(docs[0],list):
        raise ValueError('Expected one native asset record')
    return docs[0]


def empty_command_interface(raw):
    return s.render(_group(raw))=='{7,0,0,0,0,0,0}'


def companion_outputs(outputs,names,read_file):
    """Bind emitted companion files omitted from ibcmd's per-record index.

    Only known compound XML roots establish a directory. A different native
    record claiming any file there is an ambiguity, never shared ownership.
    """
    result={key:list(paths) for key,paths in outputs.items()};claims={}
    for key,paths in result.items():
        for name in paths:claims.setdefault(name,set()).add(key)
    names=sorted(names)
    roots={'{http://v8.1c.ru/8.3/xcf/extrnprops}'+tag for tag in ('Help','ExtPicture')}
    roots.add('{http://v8.1c.ru/8.3/xcf/logform}Form')
    for key,paths in list(result.items()):
        if '.' not in key:continue
        for primary in list(paths):
            if Path(primary).suffix.lower()!='.xml':continue
            prefix=str(Path(primary).with_suffix(''))+'/'
            start=bisect_left(names,prefix);children=[]
            for index in range(start,len(names)):
                if not names[index].startswith(prefix):break
                children.append(names[index])
            if Path(primary).name!='Flowchart.xml' and (not children or all(claims.get(name)=={key} for name in children)):continue
            raw=read_file(primary)
            if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('Unsafe compound resource XML')
            root=ET.fromstring(raw)
            if root.get('version') not in ('2.20','2.21'):continue
            if root.tag==native_streams.SCHEME+'GraphicalSchema':
                declared={prefix+'Items/'+item+'/'+file for item,file in native_streams.graphical_pictures(root)}
                if set(children)!=declared:raise ValueError('Graphical scheme picture inventory differs from XML: '+primary)
            elif root.tag not in roots:continue
            for name in children:
                if claims.get(name,set())-{key}:raise ValueError('Compound resource file has competing native owners: '+name)
                if name not in paths:paths.append(name)
                claims[name]={key}
    return result


def _module(raw):
    """Return text or None for a protected/binary representation."""
    container_header=raw.startswith(b'\xff\xff\xff\x7f')
    if not container_header and len(raw)>=20:
        _,block,count,reserved=struct.unpack('<Qiii',raw[:20])
        container_header=0<block<=65536 and block&(block-1)==0 and count>=0 and reserved==0
    if container_header:
        stream=io.BytesIO(raw);container=cf_container.detect_format(stream);container.read(stream)
        if 'text' not in container.files:return None
        raw=b''.join(container.files['text'].data)
    elif not raw.startswith(b'\xef\xbb\xbf'):
        return None
    try:
        text=raw.decode('utf-8-sig')
        if not container_header and text.lstrip().startswith(('<','{','[')):return None
        return text
    except UnicodeDecodeError:return None


def _form_module(raw):
    """Read the third outer slot without interpreting the interface tree.

    Interfaces may contain empty native fields which the metadata parser does
    not support. Their element/property layout is irrelevant to this check.
    """
    text=raw.decode('utf-8-sig').strip()
    if not re.match(r'^\{\s*[34]\s*,',text):raise ValueError('Unsupported native managed form bundle')
    depth=0;separators=0
    for token in re.finditer(r'"(?:""|[^"])*"|[{},]',text):
        value=token.group()
        if value=='{':depth+=1
        elif value=='}':depth-=1
        elif value==',' and depth==1:
            separators+=1
            if separators==2:
                parser=s.Parser(text);parser.pos=token.end();module=parser.value()
                if not isinstance(module,s.Atom) or not module.quoted:break
                return s.val(module)
        if depth<=0:break
    raise ValueError('Unsupported native managed form module slot')


def _help(raw,path,files,require,*,exact=False):
    fields=_group(raw)
    if len(fields)<2 or s.val(fields[0])!='5':raise ValueError('Unsupported native help record')
    count=int(s.val(fields[1]));pos=2;pages=[];attachments=[];contents={}
    if count<0 or count>(len(fields)-2)//2:raise ValueError('Invalid native help page count')
    def payload(node):
        if not isinstance(node,list) or len(node)!=1:raise ValueError('Invalid native help payload')
        token=s.val(node[0])
        if not token.startswith('#base64:'):raise ValueError('Invalid native help payload')
        return base64.b64decode(''.join(token[8:].split()),validate=True)
    for _ in range(count):
        language=fields[pos]
        if not isinstance(language,s.Atom) or not language.quoted:raise ValueError('Invalid help language')
        page=native_streams.asset_component(s.val(language));pages.append(page);contents[page+'.html']=payload(fields[pos+1]);pos+=2
    if pos<len(fields):
        size=int(s.val(fields[pos]));pos+=1
        if size<0 or size>(len(fields)-pos)//2:raise ValueError('Invalid help attachment count')
        for _ in range(size):
            name=fields[pos]
            if not isinstance(name,s.Atom) or not name.quoted:raise ValueError('Invalid help attachment name')
            attachments.append(native_streams.asset_component(s.val(name)));pos+=1
            if pos<len(fields) and isinstance(fields[pos],s.Atom) and s.val(fields[pos]).isdigit():pos+=1
            contents['_files/'+attachments[-1]]=payload(fields[pos]);pos+=1
    if pos!=len(fields):raise ValueError('Unmapped native help fields')
    if len(set(pages))!=len(pages) or len(set(attachments))!=len(attachments):
        raise ValueError('Duplicate native help filenames')
    if not pages and not attachments:
        if path in files:require(path)
        return
    require(path)
    exported=ET.fromstring(files[path])
    present={node.text for node in exported.iter() if node.tag.rsplit('}',1)[-1]=='Page'}
    if set(pages)!=present:raise ValueError('Help index differs from native pages: '+path)
    directory=Path(path).with_suffix('')
    for name,expected in contents.items():
        target=str(directory/name)
        if name.startswith('_files/') and target not in files and str(directory/name[7:]) in files:target=str(directory/name[7:])
        require(target)
        same=(files[target].replace(b'\r\n',b'\n')==expected.replace(b'\r\n',b'\n')) if not name.startswith('_files/') else files[target]==expected
        if exact and not same:raise ValueError('Compiler changed native help content: '+target)


def require_complete_export(image,records,files,*,exact_streams=()):
    """Prove whole assets and return exact file -> native stream ownership."""
    import partial_vendor_support as vendor
    bindings=vendor.embedded_bindings(files,records)
    vendor.verify_image(image,bindings,files)
    vendor_keys=set(bindings.values())
    records=native_streams.asset_owners(records)
    for name,raw in sorted(image.items()):
        if name in vendor_keys:continue
        owner,separator,suffix=name.partition('.')
        if not separator or not re.fullmatch(r'[0-9a-fA-F-]{36}',owner):continue
        if not raw:continue
        record=records.get(owner)
        if record is None:raise ValueError('Native stream owner is absent from XML export: '+name)
        kind=native_streams.family(record['kind']);route=native_streams.routes(kind).get('.'+suffix)
        if route is None:raise ValueError('Unmapped nonempty native stream: '+kind+' '+name)
        path=native_streams.export_path(record,route);codec=route['codec']
        def require(relative):
            if relative not in files:raise ValueError('Compiler omitted native asset from complete XML export: '+relative+' ('+name+')')
            if relative in bindings and bindings[relative]!=name:raise ValueError('Compiler file has multiple native stream owners: '+relative)
            bindings[relative]=name
        if codec=='Predefined':
            values=native_predefined_reader.read(raw,kind) if kind=='ChartOfCalculationTypes' or path not in files else None
            if path not in files and values:
                raise ValueError('Compiler omitted nonempty predefined data from complete XML export: '+path)
            if path in files:require(path)
        elif codec=='Module':
            text=_module(raw)
            if text is None:require(str(Path(path).with_suffix('.bin')))
            elif text or path in files:require(path)
        elif codec=='ManagedForm':
            require(path)
            module=str(Path(path).with_suffix('')/'Module.bsl')
            if _form_module(raw) or module in files:require(module)
        elif codec=='Help':_help(raw,path,files,require,exact=name in exact_streams)
        elif codec=='Picture':
            require(path)
            for node in ET.fromstring(files[path]).iter(XR+'Abs'):
                    require(str(Path(path).with_suffix('')/native_streams.asset_component(node.text)))
        elif codec=='Flowchart' or codec=='Template':
            # The declaration selects the whole-file representation.
            node=record.get('node');template_type=None
            if node is not None:
                template_type=next((n.text for n in node.iter() if n.tag.rsplit('}',1)[-1]=='TemplateType'),None)
            if template_type=='HTMLDocument':_help(raw,path,files,require)
            elif codec=='Flowchart' or template_type=='GraphicalSchema':
                require(path)
                for item,file in native_streams.graphical_pictures(ET.fromstring(files[path])):
                    require(str(Path(path).with_suffix('')/'Items'/item/file))
            else:require(path)
        elif codec=='CommandInterface' and empty_command_interface(raw):
            if path in files:require(path)  # Confirmed empty interface may be omitted.
        elif codec=='Aggregates' and path not in files and native_resource_references.empty_aggregates(raw):
            continue
        else:require(path)
    return bindings
