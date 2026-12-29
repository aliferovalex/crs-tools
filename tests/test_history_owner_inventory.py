"""Historical CF comparisons must not grant write or full converter capability."""
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from crs_tools.exports import object_rows
from crs_tools.formats import native_metadata as n
from crs_tools.metadata import native_collections, native_tabular, native_object_profiles
from crs_tools.workspace import structural_history as history
from test_configuration_root import body, OID, CHILD, OTHER
from test_complete_registrations import module_body, xml
from test_direct_xml_groups import identity


PLATFORM = '8.3.27.1936'


def stripped(with_marker):
    docs = body(())
    props = docs[0][3][1][1]
    del props[61:]
    props[0] = n.atom(68)
    keys = [28,25,30,24,22,21,19,18,17,13,12,27,10,31,26,9,8,20,7,29,16,6,5,3,2,11,23,1]
    items = ['{{"#",e4c53f94-e5f7-4a34-8c10-218bd811cae1,'+str(k)+'},{"B",1}}' for k in keys]
    if with_marker:
        items.insert(1,'\r\n{\r\n{"U"},\r\n{"B",0}\r\n}')
    props[40] = n.atom('{'+str(len(items))+','+','.join(items)+'}')
    return n.text_bytes(docs)


class HistoryRoot(TestCase):
    def test_exact_xml_comparison_both_directions(self):
        old, new = stripped(False), stripped(True)
        for left,right in ((old,new),(new,old),(old,old)):
            self.assertTrue(native_collections.same_root_xml(left,right,OID,PLATFORM))
        self.assertFalse(native_collections.same_root_xml(old,new,OID,'8.5.1.1529'))
        with self.assertRaisesRegex(ValueError,'root UUID mismatch'):
            native_collections.same_root_xml(old,new,OTHER,PLATFORM)

    def test_unknown_root_differences_stay_unsupported(self):
        old, new = stripped(False), stripped(True)
        for a,b in ((b'"U"',b'"X"'),(b'"B",0',b'"B",1'),(b'29,',b'28,'),
                    (b'Cfg',b'Bad'),(b'"B",1',b'"B",0'),(b',28}',b',25}')):
            self.assertIn(a,new)
            self.assertFalse(native_collections.same_root_xml(old,new.replace(a,b,1),OID,PLATFORM))
        for a,b in ((b',28}',b',25}'),(b'e4c53f94',b'e4c53f95'),(b'"B",1',b'"B",2')):
            self.assertFalse(native_collections.same_root_xml(old.replace(a,b),new.replace(a,b),OID,PLATFORM))


def owner(kind):
    marker, size, command_slot, cls = {
        'BusinessProcess':(30,49,5,'7a3e533c-f232-40d5-a932-6a311d2480bf'),
        'ExchangePlan':(37,51,7,'d5207c64-11d5-4d46-bba2-55b7b07ff4eb'),
    }[kind]
    layout = native_object_profiles.layout(kind,PLATFORM)
    a = n.atom
    zeros = lambda count: [a(0) for _ in range(count)]
    obj = [a(1),[a(marker)]+zeros(size-1),a(5)] + zeros(5)
    rule = layout['inline_collections']['Attribute']
    obj[rule['slot']] = [a(rule['class_id']),a(0)]
    tab = native_tabular.layout(kind)
    def common(key,name):
        return n.Parser(module_body(key,name).decode()).documents()[0]
    header = [a(11),*zeros(4),[a(0),common(CHILD,'Lines')],*zeros(3)]
    section = [[a(2),header,a(0)],a(1),[a(tab['attribute_collection_id']),a(0)]]
    obj[tab['slot']] = [a(tab['collection_id']),a(1),section]
    command = [a(1),[a(2),a(OTHER),a(OID)],zeros(9)+[common(OTHER,'Execute')]]
    obj[command_slot] = [a(cls),a(1),[[a(0),zeros(3)+[command]]]]
    return obj,command_slot,tab['slot']


class HistoryOwners(TestCase):
    def test_registration_profile_is_read_only(self):
        for kind in ('BusinessProcess','ExchangePlan'):
            obj,cmd,tab = owner(kind)
            prefix = kind+'.Example'
            self.assertFalse(object_rows.supports(kind))
            self.assertEqual(object_rows.native_children(obj,kind,prefix,PLATFORM),
                             {CHILD:prefix+'.TabularSection.Lines',OTHER:prefix+'.Command.Execute'})
            for slot,position,value in ((cmd,0,OID),(cmd,1,2),(tab,0,OID),(tab,1,0),(1,0,81)):
                bad = deepcopy(obj)
                bad[slot][position] = n.atom(value)
                with self.assertRaises(ValueError):
                    object_rows.native_children(bad,kind,prefix,PLATFORM)
            obj[cmd][2][0][1][3][1][1] = n.atom(CHILD)
            with self.assertRaisesRegex(ValueError,'command identity'):
                object_rows.native_children(obj,kind,prefix,PLATFORM)

    def test_module_requires_matching_declaration_and_stream(self):
        path = 'BusinessProcesses/Example.xml'
        target = path[:-4]+'/Ext/ObjectModule.bsl'
        key = CHILD+'.6'
        tag = 'BusinessProcess'
        blobs = {path:xml(tag,CHILD,'Example'),target:b'old'}
        source = SimpleNamespace(blob=blobs.__getitem__)
        desc = dict(parent_id=OID,class_id='kind',externals={key:'old'})
        definition = dict(name='Example',kind=tag,path=path)
        index = dict(root_id=OID,files={p:dict(identity(b),owner_ids=[CHILD]) for p,b in blobs.items()},
                     objects={CHILD:dict(desc,definition=definition,entries=[CHILD,key])},
                     entries={k:dict(status='supported',outputs=[p],owner_id=CHILD)
                              for k,p in ((CHILD,path),(key,target))})
        left = SimpleNamespace(state=dict(objects={CHILD:desc},entries={CHILD:'body'}))
        right = deepcopy(left)
        right.state['objects'][CHILD]['externals'][key]='new'
        links = SimpleNamespace(groups=lambda keys:{CHILD:keys})
        structure = SimpleNamespace(moving=set(),parents={})
        args = source,index,left,right,structure,links
        names = {CHILD:(tag,'Example',path)}
        with patch.object(history.historical_types,'registered',return_value=names), \
                patch.object(history.historical_types,'body_bytes',return_value=b'body'), \
                patch.object(history.partial_delta,'module_file',return_value=(target,b'new')) as project:
            keys = {key}
            self.assertEqual(history._stable_modules(*args,keys),{target:b'new'})
            self.assertFalse(keys)
            right.state['entries'][CHILD]='different'
            self.assertEqual(history._stable_modules(*args,{key}),{})
            right.state['entries'][CHILD]='body'
            right.state['objects'][CHILD]['externals'][key]='old'
            with self.assertRaisesRegex(ValueError,'unchanged token'):
                history._stable_modules(*args,{key})
            blobs[path] += b' '
            with self.assertRaises(ValueError):
                history._stable_modules(*args,{key})
            project.assert_called_once()

    def test_equal_bodies_share_sections_but_not_stream_checks(self):
        from crs_tools.workspace import complete_registrations as registrations
        from test_complete_registrations import item, root_body
        from crs_tools.repository.cf_versions import digest

        stream = CHILD+'.0'
        names = {CHILD:'CommonModule.Work'}
        docs = n.Parser(root_body(CHILD).decode('utf-8-sig')).documents()
        docs[0][3][1][1][1][1][2] = n.atom('Cfg',True)
        raw = {OID:n.text_bytes(docs),CHILD:module_body(CHILD,'Work')}
        objects = {OID:dict(externals={},parent_id=n.ZERO),CHILD:item('CommonModule',OID)}
        state = dict(objects=objects,root_id=OID,platform='8.5.1.1529',
                     entries={k:digest(v) for k,v in raw.items()})

        class View:
            def __call__(self,key):
                return None,raw[key]

        view = View()
        view.state = state
        shared = {}
        def render():
            return registrations._branch(view,{OID,CHILD},names,declarations=shared)

        with patch.object(registrations,'_features',wraps=registrations._features) as count:
            original = render()
            self.assertEqual(render(),original)
            count.assert_called_once()
            objects[CHILD]['externals'][stream] = OTHER
            with self.assertRaises(ValueError):
                objects[CHILD]['externals'][CHILD+'.unknown'] = OTHER
                render()
            objects[CHILD]['externals'].clear()
            raw[CHILD] += b' '
            with self.assertRaisesRegex(ValueError,'checksum'):
                render()
            state['entries'][CHILD] = digest(raw[CHILD])
            render()
            self.assertEqual(count.call_count,2)
