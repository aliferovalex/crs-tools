"""Native restrictions have a versioned envelope before the state count."""
import json
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.formats import native_metadata as s
from crs_tools.changes import role_rights_native as rights

READ = '1c87578f-9e09-4ec0-a991-5629c87b1588'
VIEW = 'aa6448f2-be0f-42ea-ba26-1af7f52b5b65'


class NativeRoleRightsTests(unittest.TestCase):
    def parse(self, text):
        return s.Parser(text).documents()[0]

    def test_saved_extended_native_table_keeps_complete_conditions(self):
        case = json.loads(Path(__file__).with_name('fixtures').joinpath('role_rights_extended.json').read_text())
        node = self.parse(case['native']); table = rights.read(node)
        self.assertEqual(dict(table.states), case['states'])
        self.assertTrue(table.extended)
        self.assertEqual(len(table.restrictions), 1)
        self.assertEqual(s.render(node), case['native'])

    def test_plain_states_and_extended_empty_tables_are_distinct(self):
        for text in ('{0}', '{1,0,0}', '{0,' + READ + ',1}',
                     '{0,' + READ + ',1,' + VIEW + ',-1}',
                     '{1,1,' + READ + ',1,0}'):
            with self.subTest(text=text):
                node = self.parse(text); table = rights.read(node)
                self.assertEqual(s.render(node), text)
        self.assertFalse(rights.read(self.parse('{0}')).extended)
        self.assertTrue(rights.read(self.parse('{1,0,0}')).extended)

    def test_saved_plain_tables_use_a_version_marker_not_a_count(self):
        case = json.loads(Path(__file__).with_name('fixtures').joinpath('role_rights_plain_851.json').read_text())
        for observation in case['tables']:
            with self.subTest(native=observation['native']):
                table = rights.read(self.parse(observation['native']))
                self.assertFalse(table.extended)
                self.assertEqual(dict(table.states), observation['states'])
                self.assertTrue(table.states)

    def test_invalid_counts_duplicates_and_restrictions_fail(self):
        cases = ('{1}', '{1,0}', '{1,0,1}', '{0,' + READ + ',0}',
                 '{0,' + READ + ',1,' + READ + ',-1}', '{0,' + READ + '}',
                 '{2,' + READ + ',1,' + VIEW + ',-1}',
                 '{1,1,' + READ + ',1,1,{' + READ + ',{2,{1,"TRUE",0}}}}',
                 '{1,0,2,{' + READ + ',{0}},{' + READ + ',{0}}}')
        for text in cases:
            with self.subTest(text=text), self.assertRaises(ValueError):
                rights.read(self.parse(text))

    def test_opaque_matrix_can_contain_multiple_complete_rows(self):
        text = '{1,1,' + READ + ',1,1,{' + READ + ',{2,{1,"a""b",0},{1,"other",2,"Field1","Field2"}}}}'
        self.assertEqual(len(rights.read(self.parse(text)).restrictions),1)

    def test_inheritance_is_read_only_for_adopted_role_streams(self):
        owner = '11111111-1111-4111-8111-111111111111'
        row = '{{1,'+owner+',0,3},{0,'+READ+',2}}'
        inherited = ('{10,{1,'+row+'},{0},4294967295,2,0,4294967295}').encode()
        self.assertEqual(rights.file_references(inherited, expected_adopted=True), {owner})
        with self.assertRaisesRegex(ValueError, 'declared role belonging'):
            rights.file_references(inherited, expected_adopted=False)
        with self.assertRaisesRegex(ValueError, 'unsupported state'):
            rights.file_references(inherited.replace(b'4294967295,2,0', b'4294967295,1,0'))
        with self.assertRaisesRegex(ValueError, 'unsupported state'):
            rights.file_references(inherited.replace(b',2}}', b',0}}'))

        allowed = inherited.replace(b',2}}', b',1}}')
        rights.verify_adopted_change(None, allowed)
        rights.verify_adopted_change(allowed, None)
        rights.verify_adopted_change(allowed, inherited)
        rights.verify_adopted_change(inherited, allowed)
        hidden = inherited.replace(b',2}}', b',-1}}')
        for original in (None, inherited):
            with self.assertRaisesRegex(ValueError, 'hidden by the adopted role XML export'):
                rights.verify_adopted_change(original, hidden)
        with self.assertRaisesRegex(ValueError, 'hidden by the adopted role XML export'):
            rights.verify_adopted_change(hidden, None)

    def test_inverse_equivalence_preserves_same_uuid_order_and_complete_values(self):
        from crs_tools.changes.object_resources import source_values_equal

        def raw(rows,flag=0):
            return ('{10,{'+str(len(rows))+','+','.join(rows)+'},{0},'+str(flag)+',1,0,4294967295}').encode()

        a='{{1,11111111-1111-4111-8111-111111111111,0,1},{0,'+READ+',1}}'
        alias=a.replace(READ,VIEW)
        b=a.replace('11111111-1111-4111-8111-111111111111','22222222-2222-4222-8222-222222222222')
        compare=lambda left,right: source_values_equal({'codec':'Rights'},left,right)
        before=raw([a,b,alias])
        self.assertTrue(compare(before,raw([b,a,alias])))
        self.assertFalse(compare(before,raw([alias,a,b])))
        self.assertFalse(compare(before,raw([b,a,alias],flag=1)))
        self.assertFalse(compare(before,raw([b.replace(',1}}',',-1}}'),a,alias])))


    def test_compiler_visible_edits_preserve_hidden_adopted_rights(self):
        owner='11111111-1111-4111-8111-111111111111'
        other='22222222-2222-4222-8222-222222222222'

        def stream(table, *, marker='4294967295', selector=owner):
            return ('{10,{1,{{1,%s,0,3},%s}},{0},4294967295,%s,0,4294967295}' %
                    (selector,table,marker)).encode()

        adopted=stream('{0,'+READ+',1,'+VIEW+',-1}',marker='2')
        inherited=rights.restore_adopted_states(adopted,stream('{0}'))
        self.assertEqual(inherited,stream('{0,'+READ+',2,'+VIEW+',-1}',marker='2'))
        self.assertEqual(rights.restore_adopted_states(inherited,stream('{0,'+READ+',1}')),adopted)
        with self.assertRaisesRegex(ValueError,'changed the verified adopted role selectors'):
            rights.restore_adopted_states(adopted,stream('{0}',selector=other))
        with self.assertRaisesRegex(ValueError,'introduced a right'):
            rights.restore_adopted_states(adopted,stream('{0,'+other+',1}'))
        with self.assertRaisesRegex(ValueError,'hidden by the adopted role XML'):
            rights.restore_adopted_states(adopted,stream('{0,'+VIEW+',1}'))
        with self.assertRaisesRegex(ValueError,'changed an unverified adopted role restriction'):
            rights.restore_adopted_states(adopted,stream('{1,0,1,{'+READ+', {1,{0,"WHERE TRUE",0}}}}'))


class RetainedRoleStateTests(unittest.TestCase):
    role = '11111111-1111-4111-8111-111111111111'
    root = '22222222-2222-4222-8222-222222222222'
    hidden = '33333333-3333-4333-8333-333333333333'
    path = 'Roles/Example/Ext/Rights.xml'
    key = role + '.0'
    view = '<right><name>View</name><value>true</value></right>'
    read = '<right><name>Read</name><value>true</value></right>'

    def xml(self, rights):
        return ('<Rights xmlns="http://v8.1c.ru/8.2/roles" version="2.20" '
                'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:type="Rights">'
                '<setForNewObjects>false</setForNewObjects>'
                '<setForAttributesByDefault>true</setForAttributesByDefault>'
                '<independentRightsOfChildObjects>false</independentRightsOfChildObjects>'
                '<object><name>Configuration.Sample</name>'+rights+'</object></Rights>').encode()

    def stream(self, marker, extra=True):
        hidden = ',\r\n{{1,'+self.hidden+',1,{-10,'+READ+'},1},{0,'+VIEW+',-1}}'
        return ('{'+str(marker)+',{'+('2' if extra else '1')+',{{1,'+self.root+',0,0},{0,'
                +READ+',1,'+VIEW+',1}}'+(hidden if extra else '')+'},{0},4294967295,1,0,4294967295}').encode('utf-8-sig')

    def edit(self, raw, target):
        from unittest.mock import patch
        from crs_tools.changes import partial_role_rights as roles
        data = dict(root_id=self.root, files={self.path:{}}, entries={self.key:dict(owner_id=self.role)},
                    objects={self.role:dict(parent_id=self.root,definition=dict(kind='Role',name='Example')),
                             self.root:dict(parent_id=s.ZERO,definition=dict(kind='Configuration',name='Sample'))})
        args = {self.key:[('bootstrap-resource', self.path, target)]}
        with patch.object(roles.cf_records, 'read_records', return_value={self.key:raw}), \
             patch.object(roles, 'frozen_bytes', return_value=self.xml(self.view+self.read)):
            return roles.retained_edits(data, None, None, args)

    def test_hidden_selector_and_format_survive(self):
        for marker in (9,10):
            with self.subTest(marker=marker):
                raw = self.stream(marker)
                expected = raw.replace((VIEW+',1}').encode(),(VIEW+',-1}').encode(),1)
                self.assertEqual(self.edit(raw,self.xml(self.read)),{self.key:expected})

    def test_tampering_with_hidden_state_or_another_stream_is_rejected(self):
        from crs_tools.changes import partial_role_rights as roles
        edits = self.edit(self.stream(9), self.xml(self.read))
        changed = edits[self.key].replace(self.hidden.encode(), self.role.encode())
        with self.assertRaisesRegex(ValueError, 'outside the verified state'):
            roles.verify_retained(edits, {self.key}, {self.key:changed})
        with self.assertRaisesRegex(ValueError, 'outside the verified state'):
            roles.verify_retained(edits, {self.key, 'other'}, edits)

    def test_complete_source_stays_on_compiler(self):
        self.assertEqual(self.edit(self.stream(10,False),self.xml(self.read)),{})

    def test_mismatch_and_unreviewed_changes_are_rejected(self):
        raw = self.stream(9)
        for source,target in (
            (raw,self.xml('')),
            (raw,self.xml(self.read.replace('true','false'))),
            (raw,self.xml(self.read).replace(b'Sample',b'Other')),
            (raw.replace((VIEW+',1').encode(),(VIEW+',-1').encode()),self.xml(self.read)),
            (raw.replace(self.root.encode(),self.hidden.encode()),self.xml(self.read)),
            (self.stream(11),self.xml(self.read)),
        ):
            with self.assertRaises(ValueError):
                self.edit(source,target)


if __name__ == '__main__':
    unittest.main()
