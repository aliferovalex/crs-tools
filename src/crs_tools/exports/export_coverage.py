"""Read-only proof that owned CF assets were represented in a full XML export.

This checks representation and compound-file completeness, not XML property
equivalence. ibcmd's complete reverse-export comparison remains a separate step.
"""
import base64
import hashlib
from bisect import bisect_left
import io
from pathlib import PurePosixPath as Path
import re
import struct
import xml.etree.ElementTree as ET

from crs_tools.formats import cf_container
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import native_predefined_reader
from crs_tools.metadata import native_resource_references
from crs_tools.metadata import native_streams, native_asset_owners
from crs_tools.changes import xml_compare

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
            if not xml_compare.xml_source_file(primary):continue
            definition=xml_compare.is_ws_definition(primary)
            directory=Path(primary).parent if definition else Path(primary).with_suffix('')
            prefix=str(directory)+'/'
            start=bisect_left(names,prefix);children=[]
            for index in range(start,len(names)):
                if not names[index].startswith(prefix):break
                if definition and (names[index]==primary or Path(names[index]).parent!=directory):continue
                children.append(names[index])
            if Path(primary).name!='Flowchart.xml' and (not children or all(claims.get(name)=={key} for name in children)):continue
            if not definition:
                raw=read_file(primary)
                if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('Unsafe compound resource XML')
                root=ET.fromstring(raw)
                if root.get('version') not in ('2.20','2.21'):continue
                if root.tag==native_asset_owners.SCHEME+'GraphicalSchema':
                    declared={prefix+'Items/'+item+'/'+file for item,file in native_asset_owners.graphical_pictures(root)}
                    if set(children)!=declared:raise ValueError('Graphical scheme picture inventory differs from XML: '+primary)
                elif root.tag not in roots:continue
            for name in children:
                if claims.get(name,set())-{key}:raise ValueError('Compound resource file has competing native owners: '+name)
                if name not in paths:paths.append(name)
                claims[name]={key}
    return result


def ws_definition(raw):
    """Read the WSDL and import members without interpreting their schemas."""
    stream=io.BytesIO(raw)
    container=cf_container.detect_format(stream)
    container.read(stream)
    names=set();definitions=[];imports={}
    for name,file in container.files.items():
        native_asset_owners.asset_component(name)
        folded=name.casefold()
        if folded in names or folded=='wsdefinition.xml':raise ValueError('Conflicting WSReference member name: '+name)
        names.add(folded)
        data=b''.join(file.data)
        if Path(name).suffix.lower()=='.wsdl':definitions.append(data)
        else:imports[name]=data
    if len(definitions)!=1:raise ValueError('WSReference container must have one WSDL member')
    return definitions[0],imports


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


def _empty_table_module(raw):
    if not raw.startswith(b'\xff\xff\xff\x7f'):
        return False
    stream=io.BytesIO(raw)
    container=cf_container.detect_format(stream)
    container.read(stream)
    expected={'info':b'\xef\xbb\xbf{3,1,0,"",0}', 'text':b'\xef\xbb\xbf'}
    return container.files.keys()==expected.keys() and all(
        container.files[k].size==len(v) and b''.join(container.files[k].data)==v
        for k,v in expected.items())


def _ordinary_form(raw, path, files, require):
    """The platform keeps both the layout and its module inside one Form.bin."""
    stream=io.BytesIO(raw)
    container=cf_container.detect_format(stream)
    container.read(stream)
    if set(container.files)!={'form','module'} or not container.files['form'].size:
        raise ValueError('Unsupported native ordinary form container: '+path)
    binary=str(Path(path).with_suffix('.bin'))
    require(binary)
    if files[binary]!=raw:
        raise ValueError('Export changed native ordinary form: '+binary)
    if path in files or any(str(Path(path).with_suffix('')/name) in files for name in ('Module.bsl','Module.bin')):
        raise ValueError('Conflicting ordinary and managed form files: '+path)


def _form_slot(raw):
    """Read the third outer slot without interpreting the interface tree.

    Interfaces may contain empty native fields which the metadata parser does
    not support. Their element/property layout is irrelevant to this check.
    """
    text=raw.decode('utf-8-sig').strip()
    header=re.match(r'^\{\s*([234])\s*,',text)
    if not header or not text.endswith('}'):
        raise ValueError('Unsupported native managed form bundle')
    depth=0;separators=0
    for token in re.finditer(r'"[^"]*(?:""[^"]*)*"|[{},]',text):
        value=token.group()
        if value=='{':depth+=1
        elif value=='}':depth-=1
        elif value==',' and depth==1:
            separators+=1
            if separators==2:
                parser=s.Parser(text);parser.pos=token.end();module=parser.value()
                parser.whitespace()
                if (not isinstance(module,s.Atom) or not module.quoted
                        or text[parser.pos:parser.pos+1] not in (',','}')):break
                return header[1],s.val(module)
        if depth<=0:break
    raise ValueError('Unsupported native managed form module slot')


def _form_module(raw):
    return _form_slot(raw)[1]


def help_slots(fields):
    """Find the native page and attachment slots without discarding other fields."""
    if len(fields)<2 or s.val(fields[0])!='5':raise ValueError('Unsupported native help record')
    count=int(s.val(fields[1]));pos=2;pages={};attachments={}
    if count<0 or count>(len(fields)-2)//2:raise ValueError('Invalid native help page count')
    def add(slots,name,index):
        name=native_asset_owners.asset_component(name)
        if name in slots:raise ValueError('Duplicate native help filenames')
        slots[name]=index
    for _ in range(count):
        language=fields[pos]
        if not isinstance(language,s.Atom) or not language.quoted:raise ValueError('Invalid help language')
        add(pages,s.val(language),pos+1);pos+=2
    if pos<len(fields):
        size=int(s.val(fields[pos]));pos+=1
        if size<0 or size>(len(fields)-pos)//2:raise ValueError('Invalid help attachment count')
        for _ in range(size):
            if pos+1>=len(fields):raise ValueError('Invalid native help attachment count')
            name=fields[pos]
            if not isinstance(name,s.Atom) or not name.quoted:raise ValueError('Invalid help attachment name')
            pos+=1
            if isinstance(fields[pos],s.Atom) and s.val(fields[pos]).isdigit():pos+=1
            if pos>=len(fields):raise ValueError('Invalid native help payload')
            add(attachments,s.val(name),pos);pos+=1
    if pos!=len(fields):raise ValueError('Unmapped native help fields')
    return pages,attachments


def help_payload(node):
    if not isinstance(node,list) or len(node)!=1:raise ValueError('Invalid native help payload')
    field=node[0]
    if not isinstance(field,s.Atom) or field.quoted:raise ValueError('Invalid native help payload')
    token=s.val(field)
    if not token.startswith('#base64:'):raise ValueError('Invalid native help payload')
    return base64.b64decode(''.join(token[8:].split()),validate=True)


def _help(raw,path,files,require,*,exact=False):
    fields=_group(raw)
    pages,attachments=help_slots(fields)
    contents={name+'.html':help_payload(fields[slot]) for name,slot in pages.items()}
    contents.update({'_files/'+name:help_payload(fields[slot]) for name,slot in attachments.items()})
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
        if exact:
            actual=files[target]
            same=actual==expected if name.startswith('_files/') else xml_compare.file_equal(target,expected,actual)
            if not same:raise ValueError('Compiler changed native help content: '+target)


def _managed_form(raw, path, files, require, *, exact=False):
    require(path)
    module = str(Path(path).with_suffix('') / 'Module.bsl')
    if str(Path(path).with_suffix('.bin')) in files or str(Path(module).with_suffix('.bin')) in files:
        raise ValueError('Conflicting ordinary and managed form files: '+path)
    version, text = _form_slot(raw)
    if text or module in files:
        require(module)
        if (exact or version=='2') and not xml_compare.file_equal(module, text.encode('utf-8'), files.get(module)):
            raise ValueError('Form module differs from native text')


def verify_compound_outputs(definition, route, raw, files):
    """Prove the exact set of companion files when an existing stream changes shape."""
    path = native_streams.export_path(definition, route)
    if path not in files:
        raise ValueError('Missing primary output')
    expected = set()
    if route['codec'] == 'ManagedForm':
        _managed_form(raw, path, files, expected.add, exact=True)
    elif route['codec'] == 'Help':
        _help(raw, path, files, expected.add, exact=True)
    else:
        raise ValueError('Unsupported compound stream')
    if expected != files.keys():
        raise ValueError('Unverified companion output')


class OmittedPredefinedExport(ValueError):
    """Verified native predefined data had no corresponding exported file."""
    def __init__(self,stream,path):
        super().__init__('Compiler omitted nonempty predefined data from complete XML export: '+path)
        self.stream=stream
        self.path=path


def require_complete_export(image,records,files,*,exact_streams=(),root_feature=None,vendor_chunks=None):
    """Prove whole assets and return exact file -> native stream ownership."""
    from crs_tools.exports import partial_vendor_support as vendor
    bindings=vendor.embedded_bindings(files,records)
    vendor.verify_image(image,bindings,files,chunks=vendor_chunks)
    vendor_keys=set(bindings.values())
    records=native_asset_owners.asset_owners(records)
    for name in sorted(image):
        if name in vendor_keys:continue
        owner,separator,suffix=name.partition('.')
        if not separator or not re.fullmatch(r'[0-9a-fA-F-]{36}',owner):continue
        raw=image[name]
        record=records.get(owner)
        if not raw and 'ConfigDumpInfo.xml' not in files and suffix!='d' and not (
                suffix=='1' and record and native_streams.family(record['kind'])=='Table'):
            continue
        if record is None:raise ValueError('Native stream owner is absent from XML export: '+name)
        kind=native_streams.family(record['kind']);route=native_streams.routes(kind).get('.'+suffix)
        def require(relative):
            if relative not in files:raise ValueError('Compiler omitted native asset from complete XML export: '+relative+' ('+name+')')
            if relative in bindings and bindings[relative]!=name:raise ValueError('Compiler file has multiple native stream owners: '+relative)
            bindings[relative]=name
        if route is None:
            if not raw:raise ValueError('Unmapped empty native stream: '+name)
            if (kind=='Configuration' and suffix=='d' and root_feature
                    and record['object_id']==root_feature['root_id'] and name==root_feature['key']
                    and hashlib.sha256(raw).hexdigest()==root_feature['sha256']):
                continue
            if kind=='Table' and suffix=='1' and _empty_table_module(raw):
                # Designer may omit this empty slot. An existing Git output must match it exactly.
                path=str(Path(record['path']).with_suffix('')/'Ext/ManagerModule.bsl')
                if path in files:
                    require(path)
                    if files[path]!=b'\xef\xbb\xbf':
                        raise ValueError('Unexpected content of empty table module: '+path)
                continue
            raise ValueError('Unmapped nonempty native stream: '+kind+' '+name)
        if not raw:continue
        path=native_streams.export_path(record,route);codec=route['codec']
        if codec=='Predefined':
            values=native_predefined_reader.read(raw,kind) if kind=='ChartOfCalculationTypes' or path not in files else None
            if path not in files and values:
                raise OmittedPredefinedExport(name,path)
            if path in files:require(path)
        elif codec=='Module':
            text=_module(raw)
            if text is None:require(str(Path(path).with_suffix('.bin')))
            elif text or path in files:require(path)
        elif codec=='ManagedForm':
            if raw.startswith(b'\xff\xff\xff\x7f'):
                _ordinary_form(raw,path,files,require)
                continue
            _managed_form(raw, path, files, require)
        elif codec=='Help':_help(raw,path,files,require,exact=name in exact_streams)
        elif codec=='WSDefinition':
            definition,imports=ws_definition(raw)
            require(path)
            if not xml_compare.file_equal(path,definition,files[path]):
                raise ValueError('Compiler changed native WSDL: '+path)
            for filename,expected in imports.items():
                relative=str(Path(path).parent/filename)
                require(relative)
                if files[relative]!=expected:raise ValueError('Compiler changed native WSReference import: '+relative)
        elif codec=='Picture':
            require(path)
            if name in exact_streams:
                from crs_tools.changes import native_picture
                filename,transparent,point=native_picture.declaration(files[path])
                binary=str(Path(path).with_suffix('')/filename)
                require(binary)
                if native_picture.payload(raw)!=(files[binary],transparent,point):
                    raise ValueError('Compiler changed native picture content or options: '+path)
            else:
                for node in ET.fromstring(files[path]).iter(XR+'Abs'):
                    require(str(Path(path).with_suffix('')/native_asset_owners.asset_component(node.text)))
        elif codec=='Flowchart' or codec=='Template':
            # The declaration selects the whole-file representation.
            node=record.get('node');template_type=None
            if node is not None:
                template_type=next((n.text for n in node.iter() if n.tag.rsplit('}',1)[-1]=='TemplateType'),None)
            if template_type=='HTMLDocument':_help(raw,path,files,require,exact=name in exact_streams)
            elif template_type=='GeographicalSchema':
                require(path)
                raw_xml=files[path]
                if (b'<!DOCTYPE' in raw_xml.upper() or
                        ET.fromstring(raw_xml).tag!='{http://v8.1c.ru/8.3/xcf/extrnprops}GeographicalScheme'):
                    raise ValueError('Unexpected geographical schema XML: '+path)
            elif codec=='Flowchart' or template_type=='GraphicalSchema':
                require(path)
                for item,file in native_asset_owners.graphical_pictures(ET.fromstring(files[path])):
                    require(str(Path(path).with_suffix('')/'Items'/item/file))
            else:require(path)
        elif codec=='CommandInterface' and empty_command_interface(raw):
            if path in files:require(path)  # Confirmed empty interface may be omitted.
        elif codec=='Aggregates' and path not in files and native_resource_references.empty_aggregates(raw):
            continue
        elif codec=='RawBinary' and name in exact_streams:
            require(path)
            if files[path]!=raw:
                raise ValueError('Compiler changed native binary resource: '+path)
        else:require(path)
    return bindings


def covered_object(oid, record, entries, definition):
    names = [oid] + sorted(record['externals'])
    complete = definition and all(entries[n]['status']=='supported' and entries[n]['outputs'] for n in names)
    return dict(class_id=record['class_id'], parent_id=record['parent_id'], local_version=record['local'],
                entries=names, definition=definition,
                representation='exported' if complete else 'partial' if definition else 'unavailable')
