"""Derive read-only metadata reference paths from MDClasses/readable XSDs."""
import argparse,hashlib,json,sys
from pathlib import Path
from xml.etree import ElementTree as E
sys.path.insert(0,str(next((Path(__file__).resolve().parents[1]/'src').glob('*/xml_namespaces.py')).parent))
import xml_namespaces,xml_qnames

X='{http://www.w3.org/2001/XMLSchema}'
MD=xml_namespaces.MD;XR=xml_namespaces.READABLE


def build(schemas):
    types={};declarations={};evidence=[]
    for raw in schemas:
        text=raw.decode('utf-8-sig')
        if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():raise ValueError('Schema entities are unsupported')
        root,scopes=xml_namespaces.parse(text);namespace=root.get('targetNamespace')
        if root.tag!=X+'schema' or namespace not in (MD,XR):raise ValueError('Expected metadata/readable XSD')
        evidence.append(dict(namespace=namespace,sha256=hashlib.sha256(raw).hexdigest()))
        for node in root:
            if node.tag not in (X+'complexType',X+'simpleType',X+'element') or not node.get('name'):continue
            key=(namespace,node.get('name'));store=declarations if node.tag==X+'element' else types
            if key in store:raise ValueError('Duplicate schema declaration')
            store[key]=(node,scopes,namespace,root.get('elementFormDefault','unqualified'))
    if {row['namespace'] for row in evidence}!={MD,XR}:raise ValueError('Both metadata and readable schemas are required')
    def qname(value,node,scopes):return xml_qnames.qname(value,scopes[node])
    def reference(key,seen=()):
        if key==(XR,'ReferenceType'):return True
        if key not in types or key in seen:return False
        node,scopes,_,_=types[key]
        if node.tag!=X+'simpleType':return False
        bases=[item for item in node.iter() if item.tag==X+'restriction' and item.get('base')]
        return any(reference(qname(item.get('base'),item,scopes),seen+(key,)) for item in bases)
    def walk_type(key,path,seen):
        # MDListType intentionally leaves Item as anyType. The container is
        # the schema's metadata-reference list, unlike a generic value list.
        if key==(XR,'MDListType'):return [dict(path=list(path+('{'+XR+'}Item',)),kind='MDListItem')]
        if reference(key):return [dict(path=list(path),kind=key[1])]
        if key not in types or key in seen:return []
        node,scopes,namespace,form=types[key]
        return walk(node,path,seen+(key,),scopes,namespace,form)
    def walk(node,path,seen,scopes,namespace,form):
        result=[]
        if node.tag in (X+'extension',X+'restriction') and node.get('base'):
            result.extend(walk_type(qname(node.get('base'),node,scopes),path,seen))
        for child in node:
            if child.tag==X+'element':
                if child.get('ref'):
                    key=qname(child.get('ref'),child,scopes)
                    if key not in declarations:continue
                    declaration,bindings,ns,child_form=declarations[key]
                    prefix=path+('{'+key[0]+'}'+key[1],)
                    if declaration.get('type'):result.extend(walk_type(qname(declaration.get('type'),declaration,bindings),prefix,seen))
                    else:result.extend(walk(declaration,prefix,seen,bindings,ns,child_form))
                elif child.get('name'):
                    name=('{'+namespace+'}' if child.get('form',form)=='qualified' else '')+child.get('name')
                    prefix=path+(name,)
                    if child.get('type'):result.extend(walk_type(qname(child.get('type'),child,scopes),prefix,seen))
                    else:result.extend(walk(child,prefix,seen,scopes,namespace,form))
            elif child.tag==X+'attribute' and child.get('name') and child.get('type'):
                key=qname(child.get('type'),child,scopes)
                if reference(key):
                    name=('{'+namespace+'}' if child.get('form','unqualified')=='qualified' else '')+child.get('name')
                    result.append(dict(path=list(path),attribute=name,kind=key[1]))
            elif child.tag not in (X+'annotation',X+'simpleType'):
                result.extend(walk(child,path,seen,scopes,namespace,form))
        return result
    classes={}
    for key in sorted(types):
        if key[0]!=MD:continue
        node=types[key][0]
        if not any(item.get('name')=='Properties' for item in node.iter(X+'element')):continue
        paths=walk_type(key,(),())
        unique={json.dumps(row,sort_keys=True):row for row in paths}
        classes[key[1]]=[unique[key] for key in sorted(unique)]
    fields={}
    for node,scopes,namespace,form in types.values():
        for child in node.iter(X+'element'):
            if not child.get('name'):continue
            name=('{'+namespace+'}' if child.get('form',form)=='qualified' else '')+child.get('name')
            key=qname(child.get('type'),child,scopes) if child.get('type') else None
            fields.setdefault(name,set()).add(key[1] if key is not None and reference(key) else None)
    leaves={name:sorted(kinds) for name,kinds in fields.items() if None not in kinds}
    reference_types=sorted(key[1] for key in types if key[0]==XR and reference(key))
    return dict(schema=1,xml_format='2.21',schemas=sorted(evidence,key=lambda row:row['namespace']),reference_types=reference_types,leaf_references=leaves,classes=classes)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('metadata',type=Path);parser.add_argument('readable',type=Path)
    parser.add_argument('output',type=Path);parser.add_argument('--check',action='store_true');args=parser.parse_args()
    raw=(json.dumps(build([args.metadata.read_bytes(),args.readable.read_bytes()]),ensure_ascii=False,sort_keys=True,indent=2)+'\n').encode('utf-8')
    if args.check:
        if args.output.read_bytes()!=raw:raise SystemExit('Reference schema differs from its XSD sources')
    else:args.output.write_bytes(raw)
    print('Reference schema:',len(raw),'bytes')


if __name__=='__main__':main()
