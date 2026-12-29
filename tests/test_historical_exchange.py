"""Checked adjacent ExchangePlan content without a CF or an exporter."""
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase

from crs_tools.changes import partial_delta_inventory as inventory, partial_exchange_content as content
from crs_tools.changes.xml_metadata_references import EXTERNAL
from crs_tools.exports import historical_exchange as exchange
from crs_tools.formats import native_metadata as n
from crs_tools.metadata import metadata_identifiers
from crs_tools.repository.cf_versions import digest
from crs_tools.workspace import structural_history as history
from test_complete_registrations import item, module_body, xml
from test_configuration_root import body, OID, CHILD, OTHER
from test_direct_xml_groups import identity


PLAN = '55555555-5555-4555-8555-555555555555'
STREAM = PLAN+content.SUFFIX
DECLARATION = 'ExchangePlans/Sync.xml'
PATH = DECLARATION[:-4]+content.CONTENT_PATH


def document(*rows):
    data = f'<ExchangePlanContent xmlns="{EXTERNAL}" version="2.20">'+'\r\n'
    for name, flag in rows:
        data += f'\t<Item>\r\n\t\t<Metadata>Catalog.{name}</Metadata>\r\n'
        data += f'\t\t<AutoRecord>{flag}</AutoRecord>\r\n\t</Item>\r\n'
    return (data+'</ExchangePlanContent>').encode('utf-8-sig')


def packed(*rows):
    return ('{2,'+str(len(rows))+''.join(','+k+','+str(mode) for k,mode in rows)+',0}').encode()


class Side:
    def __init__(self):
        header = body([CHILD,OTHER])
        header[0][4].append([n.atom(metadata_identifiers.class_id('ExchangePlan')),n.atom(1),n.atom(PLAN)])
        self.raw = {OID:n.text_bytes(header), CHILD:module_body(CHILD,'Я'),
                    OTHER:module_body(OTHER,'А'), PLAN:module_body(PLAN,'Sync'),
                    STREAM:packed((OTHER,0))}
        objects = {OID:item('Configuration',n.ZERO), CHILD:item('Catalog',OID),
                   OTHER:item('Catalog',OID), PLAN:item('ExchangePlan',OID,**{STREAM:'old'})}
        self.state = dict(root_id=OID,objects=objects,platform='8.5.1.1529',
                          entries={k:digest(v) for k,v in self.raw.items()})

    def put(self,key,value):
        self.raw[key] = value
        self.state['entries'][key] = digest(value)

    def __call__(self,key):
        return None,self.raw[key]


class ExchangeHistoryTests(TestCase):
    def setUp(self):
        self.left = Side()
        self.right = deepcopy(self.left)
        self.right.state['objects'][PLAN]['externals'][STREAM] = 'new'
        self.right.put(STREAM,packed((OTHER,1),(CHILD,0)))
        self.source = {PATH:document(('А','Deny')),DECLARATION:xml('ExchangePlan',PLAN,'Sync')}
        definition = dict(kind='ExchangePlan',name='Sync',path=DECLARATION)
        files = {p:dict(identity(b),owner_ids=[PLAN]) for p,b in self.source.items()}
        tokens = {STREAM:'old',PLAN:self.left.state['objects'][PLAN]['local']}
        entries = {k:dict(status='supported',owner_id=PLAN,outputs=[p],version=tokens[k])
                   for k,p in ((PLAN,DECLARATION),(STREAM,PATH))}
        self.data = dict(root_id=OID,objects={PLAN:dict(definition=definition,entries=[PLAN,STREAM])},
                         files=files,entries=entries)

    def apply(self):
        links = inventory.dependencies(self.left.state['objects'],self.right.state['objects'],OID)
        keys = {STREAM}
        result = history._stable_streams(SimpleNamespace(blob=self.source.__getitem__),self.data,
                                         self.left,self.right,None,links,keys)
        self.assertFalse(keys)
        self.assertEqual(result.keys(),{PATH})
        return result[PATH]

    def test_add_and_change_flag_in_uuid_order_then_remove(self):
        target = self.apply()
        self.assertEqual(target,document(('Я','Deny'),('А','Allow')))
        self.assertEqual(exchange.project(self.right,self.left,STREAM,PATH,target),self.source[PATH])
        self.right.put(STREAM,packed())
        self.assertEqual(self.apply(),document())

    def test_read_the_selected_name_and_reject_collision(self):
        self.right.state['objects'][CHILD]['local'] = 'edited'
        self.right.put(CHILD,module_body(CHILD,'Later'))
        self.assertEqual(self.apply(),document(('Later','Deny'),('А','Allow')))
        self.right.put(CHILD,module_body(CHILD,'А'))
        with self.assertRaises(ValueError):
            self.apply()

    def test_reject_unknown_duplicate_or_malformed_native_members(self):
        for raw in (packed((OID,0)),packed((n.ZERO,0)),packed((OTHER,2)),
                    packed((OTHER,0),(OTHER,0)),packed(('66666666-6666-4666-8666-666666666666',1)),b'{2,0,1}',b'{2,1,0}'):
            with self.subTest(raw=raw):
                self.right.put(STREAM,raw)
                with self.assertRaises(ValueError):
                    self.apply()

    def test_damaged_source_with_recalculated_hash(self):
        for raw in (document(('А','Allow')),document(('Я','Deny')),document(('А','Auto')),
                    document(('А','Deny'),('А','Deny')),document().replace(b'2.20',b'2.99')):
            self.source[PATH] = raw
            self.data['files'][PATH].update(identity(raw))
            with self.assertRaises(ValueError):
                self.apply()

    def test_wrong_version_owner_or_bad_native_data(self):
        for field in ('version','owner_id','outputs'):
            entry = self.data['entries'][STREAM]
            before = entry[field]
            entry[field] = [DECLARATION] if field == 'outputs' else 'foreign'
            with self.assertRaises(ValueError):
                self.apply()
            entry[field] = before
        self.right.raw[STREAM] += b' '
        with self.assertRaisesRegex(ValueError,'checksum'):
            self.apply()

    def test_missing_target_registration(self):
        self.right.put(OID,n.text_bytes(body([OTHER])))
        with self.assertRaises(ValueError):
            self.apply()

    def test_unchanged_token_and_foreign_declaration_rejected(self):
        self.right.state['objects'][PLAN]['externals'][STREAM] = 'old'
        with self.assertRaisesRegex(ValueError,'unchanged token'):
            self.apply()
        self.right.state['objects'][PLAN]['externals'][STREAM] = 'new'
        self.source[DECLARATION] = xml('ExchangePlan',OTHER,'Sync')
        self.data['files'][DECLARATION].update(identity(self.source[DECLARATION]))
        with self.assertRaises(ValueError):
            self.apply()

    def test_both_sides_check_retained_names(self):
        self.right.put(OTHER,module_body(OTHER,'NewName'))
        with self.assertRaisesRegex(ValueError,'unchanged token'):
            self.apply()
        self.right.state['objects'][OTHER]['local'] = 'edited'
        self.assertEqual(self.apply(),document(('Я','Deny'),('NewName','Allow')))
        self.left.raw[OTHER] += b' '
        with self.assertRaisesRegex(ValueError,'checksum'):
            self.apply()

    def test_only_exchange_stream_is_selected(self):
        step = SimpleNamespace(objects={PLAN:self.right.state['objects'][PLAN]},packed={STREAM:b'delta'})
        self.assertTrue(exchange.standalone(step))
        step.packed.clear()
        self.assertTrue(exchange.standalone(step,self.left))
        self.assertFalse(exchange.standalone(step,self.right))
        step.packed[PLAN] = b'changed'
        self.assertFalse(exchange.standalone(step))
