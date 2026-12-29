"""Only supported .7 values with a native witness may reach the historical tree."""
from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace
from uuid import uuid4

from crs_tools.exports import historical_predefined as items
from crs_tools.formats import native_metadata as n, xml_namespaces as ns
from crs_tools.metadata import metadata_identifiers as ids, native_predefined_reader as nd
from crs_tools.repository import cf_versions as versions
from crs_tools.workspace import complete_delta as delta, historical_rows, native_revision

OWNER, ROOT, FIRST, SECOND, TYPE = [str(uuid4()) for _ in range(5)]
KEY, PEER = OWNER+'.7', OWNER+'.16'
PATH = 'ChartsOfCharacteristicTypes/Test/Ext/Predefined.xml'
DECL = 'ChartsOfCharacteristicTypes/Test.xml'
IDENTITY = ids.value_type_id('PredefinedIdentity')


def native(label):
    arms = ('"#",'+IDENTITY, '"B"', '"S"', '"S"', '"S",150,1', '"#",'+nd.TYPE_DESCRIPTION, '"N"')
    schema = '{7,'+','.join('{'+str(i)+',"",{"Pattern",{'+arm+'}},"",0}' for i,arm in enumerate(arms,1))+'}'

    def row(i, uid, name, children=None):
        children_flag = '1,{1,1,'+children+'}' if children else '0'
        pattern = '' if children else ',{"#",'+TYPE+'},{"N",8,2,1}'
        return ('{2,'+str(i)+',7,{"#",'+IDENTITY+',{1,'+uid+'}},{"B",'+str(int(bool(children)))+
                '},{"S","'+name+'"},{"S",""},{"S",""},{"#",'+nd.TYPE_DESCRIPTION+
                ',{"Pattern"'+pattern+'}},{"N",0},'+children_flag+'}')

    rows = row(0,n.ZERO,'Root',row(1,FIRST,'Folder',row(2,SECOND,label)))
    return ('{1,{1,'+schema+',{2,7,0,1,1,2,2,3,3,4,4,5,5,6,6,7,{1,1,'+rows+'}}}}').encode()


def xml(label):
    return f"""<PredefinedData xmlns="{items.Q[1:-1]}" xmlns:v8="{ns.CORE}"
 xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:c="urn:cfg"
 xsi:type="PlanOfCharacteristicKindPredefinedItems" version="2.20">
 <Item id="{FIRST}"><Name>Folder</Name><Code/><Description/><Type/><IsFolder>true</IsFolder>
 <ChildItems><Item id="{SECOND}"><Name>{label}</Name><Code/><Description/><Type>
 <v8:Type>c:CatalogRef.Ref</v8:Type><v8:Type xmlns:xs="http://www.w3.org/2001/XMLSchema">xs:decimal</v8:Type>
 <v8:NumberQualifiers><v8:Digits>8</v8:Digits><v8:FractionDigits>2</v8:FractionDigits>
 <v8:AllowedSign>Nonnegative</v8:AllowedSign></v8:NumberQualifiers></Type>
 <IsFolder>false</IsFolder></Item></ChildItems></Item></PredefinedData>""".encode()


class Characteristics(TestCase):
    def setUp(self):
        self.aliases = {TYPE:('urn:cfg','CatalogRef.Ref')}
        self.rows = nd.characteristic_items(native('New'))

    def test_strict_order_tree_and_properties(self):
        raw = xml('New')
        items.verify(raw,self.rows,self.aliases,'2.20')
        for old,new in [(b'New',b'Other'), (FIRST.encode(), SECOND.encode()), (b'urn:cfg',b'urn:other'),
                        (b'<Code/>',b'<Code>1</Code>'), (b'false',b'true'), (b'Nonnegative',b'Any'),
                        (b'>8<',b'>9<'), (b'CatalogRef.',b'DocumentRef.'), (b'2.20',b'2.21'),
                        (b'<Description/>',b'<Description extra="1"/>'), (b'<Type/>',b'<Type>bad</Type>')]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                items.verify(raw.replace(old,new),self.rows,self.aliases,'2.20')
        for rows in (self.rows[:1],self.rows[::-1],self.rows+self.rows,
                     [self.rows[0],(n.ZERO,*self.rows[1][1:])]):
            with self.assertRaises(ValueError):
                items.verify(raw,rows,self.aliases,'2.20')

    def test_invalid_native_identity_schema_and_reserved_data(self):
        raw = native('New')
        for old,new in [(FIRST.encode(), SECOND.encode()),(b'"N",0',b'"N",1'),(b'150,1',b'250,1'),
                        (b'{1,1,{2,1',b'{1,2,{2,1')]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                nd.characteristic_items(raw.replace(old,new))

    def view(self, number, name, peer):
        raw = native('Leaf').replace(b'{"S","Leaf"},{"S",""}',b'{"S","Leaf"},{"S","'+name.encode()+b'"}')
        records = {ROOT:b'root',OWNER:b'owner',KEY:raw,PEER:b'module'}
        objects = {ROOT:dict(parent_id=n.ZERO,class_id='root',local=ROOT,externals={}),
                   OWNER:dict(parent_id=ROOT,class_id='plan',local=str(uuid4()),
                              externals={KEY:str(uuid4()),PEER:peer})}
        base = dict(root_id=ROOT,platform='8.3.27.1936',repository_id=ROOT,generation='one',entries={})
        return native_revision.View(base,None,objects,{k:n.compress(v) for k,v in records.items()},
                                    set(records),number,str(uuid4()))

    def test_both_modes_reject_tampering_despite_successful_conversion(self):
        left,right = self.view(1,'Old',FIRST),self.view(2,'New',FIRST)
        record = dict(id=OWNER,kind=items.KIND,name='Test',path=DECL)
        routes = {KEY:dict(owner_id=OWNER,codec='Predefined',path=PATH)}
        self.assertTrue(historical_rows.eligible({OWNER},{KEY},{OWNER:record},routes))
        self.assertFalse(historical_rows.eligible({OWNER},{KEY},{OWNER:dict(record,kind='Catalog')},routes))
        def leaf(value):
            return xml('Leaf').replace(b'<Name>Leaf</Name><Code/>',
                                       b'<Name>Leaf</Name><Code>'+value+b'</Code>')
        original = {DECL:b'<Root version="2.20"/>',PATH:leaf(b'Old')}
        source = SimpleNamespace(tree='tree',blob=original.__getitem__)
        files = {p:dict(owner_ids=[OWNER],bytes=len(b),sha256=versions.digest(b)) for p,b in original.items()}
        index = dict(files=files,objects={OWNER:dict(entries=[OWNER,KEY],definition=record)},
                     entries={k:dict(owner_id=OWNER,outputs=[p],status='supported') for k,p in ((OWNER,DECL),(KEY,PATH))},
                     type_binding=('tree','one',1,left.version,ROOT,ROOT,left.state['platform']),
                     type_owners={TYPE:[OWNER]})
        def run(options):
            return historical_rows.project(dict(ibcmd='test'),left,right,{OWNER:record},routes,{KEY},
                                           source,files,**options)
        with (patch.object(items.historical_types,'registered',return_value={OWNER:(items.KIND,'Test',DECL)}),
              patch.object(items,'_alias',return_value=self.aliases[TYPE]),
              patch.object(historical_rows.partial_cf,'context',return_value={ROOT,OWNER}),
              patch.object(historical_rows.partial_cf,'dependency_context',return_value={ROOT,OWNER}),
              patch.object(historical_rows.ibcmd,'Driver'),
              patch.object(historical_rows.partial_rows,'project') as convert):
            for options in (dict(index=index),dict(type_index=index)):
                convert.return_value = original,{**original,PATH:leaf(b'New')}
                self.assertEqual(run(options)[PATH],leaf(b'New'))
                convert.return_value = original,{**original,PATH:leaf(b'Forged')}
                with self.assertRaisesRegex(ValueError,'properties'):
                    run(options)
                with patch.dict(index['type_owners'],{TYPE:[OWNER,ROOT]}), self.assertRaisesRegex(ValueError,'Ambiguous'):
                    run(options)
                with patch.object(nd,'characteristic_items',side_effect=[self.rows,[]]):
                    self.assertIsNone(run(options))
                with patch.dict(index['entries'][KEY],owner_id=ROOT), self.assertRaises(ValueError):
                    run(options)
                with patch.dict(index, type_binding=()), self.assertRaisesRegex(ValueError,'Foreign historical'):
                    run(options)
                with patch.dict(right.state['entries'],{PEER:'modified'}), self.assertRaisesRegex(ValueError,'companion'):
                    run(options)
                with patch.dict(right.state['objects'][OWNER]['externals'],{PEER:SECOND}):
                    self.assertIsNone(run(options))
                with patch.dict(index['type_owners'],{TYPE:[]}):
                    self.assertIsNone(run(options))
        self.assertEqual(convert.call_count,4)

    def test_inventory_preserves_nested_registration_and_unchanged_companion(self):
        left,right = self.view(1,'Old',FIRST),self.view(2,'New',FIRST)
        names = {ROOT:'Configuration.X',OWNER:items.KIND+'.Test',KEY:items.KIND+'.Test.Predefined',
                 PEER:items.KIND+'.Test.ManagerModule'}
        def dump(view):
            tokens = versions.expected_versions(view.state)
            rows = ''.join(f'\t\t<Metadata name="{names[k]}" id="{k}" configVersion="{tokens[k]}"'+
                           ('/>\r\n' if k != OWNER else
                            f'>\r\n\t\t\t<Metadata name="{names[k]}.Attribute.A" id="{FIRST}"/>\r\n\t\t</Metadata>\r\n')
                           for k in sorted(names,key=names.get))
            return (f'<ConfigDumpInfo xmlns="{delta.DUMP_INFO[1:-1]}" version="2.20" format="Hierarchical">\r\n'
                    '\t<ConfigVersions>\r\n'+rows+'\t</ConfigVersions>\r\n</ConfigDumpInfo>').encode()
        prior = delta.blocks(dump(left),history=True)
        self.assertEqual(delta.revision_blocks(prior,left,right,predefined={OWNER:'Test'})[0],dump(right))
        with self.assertRaisesRegex(ValueError,'registration'):
            delta.revision_blocks(prior,left,right,predefined={OWNER:'Other'})
        with patch.dict(right.state['entries'],{PEER:'tampered'}), self.assertRaisesRegex(ValueError,'outside'):
            delta.revision_blocks(prior,left,right,predefined={OWNER:'Test'})
