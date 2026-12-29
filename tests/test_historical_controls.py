"""Synthetic predecessor, copied group, local command and independent XML."""
from base64 import b64encode
from unittest import TestCase
from uuid import uuid4

from crs_tools.changes import form_layout_properties as layout, form_conditional_appearance as rules
from crs_tools.exports import row_contents
from crs_tools.metadata.forms import native_form_reader as forms


def native(added, *, setting=None):
    def item(code):
        return '{'+str(code)+','+layout.ITEM_ID_CLASS+'}'

    def text(value):
        return '{1,1,{"en","'+value+'"}}'

    def control(number,name,revision,size):
        fields = ['0']*size
        fields[0],fields[1],fields[6] = revision, item(number), '"'+name+'"'
        return fields

    def render(fields):
        return '{'+','.join(fields)+'}'

    def group(number,name,children):
        fields = control(number,name,'22',31)
        fields[4:10] = ['1','{0,{0,{"B",1},0}}','5','"'+name+'"',text(name),text('Tip')]
        fields[22] = str(len(children))
        fields[26] = render(control(number+1,name+'Help','12',7))
        fields[23:23] = [value for child in children for value in child]
        return layout.GROUP_CLASS, render(fields)

    command_id = '409b9a53-7f7e-4178-86c1-33176c7c7a7a'
    def pointer(code):
        return '{'+str(code)+','+command_id+'}'

    def block(number,name,code):
        button = control(number+2,name+'Go','31',53)
        button[3:6] = ['1','{0,{0,{"B",1},0}}','2']
        button[9] = pointer(code)
        button[33] = render(control(number+3,name+'GoHelp','12',7))
        return group(number,name,[(layout.BUTTON_CLASS,render(button))])

    def command(code,name):
        return render(['9',pointer(code),'"'+name+'"',text(name),text('Tip'),'0','0','0','"'+name+'"']+['0']*10)

    children = [block(10,'First',1)]
    if added:
        children.append(block(20,'Second',2))
    if setting is None:
        setting = '/>' if added else '>\r\n\t<outputParameters/>\r\n</Settings>'
    raw = '<Settings xmlns="'+rules.SETTINGS[1:-1]+'"'+setting
    settings = '{4,0,0,0,{#base64:'+b64encode(raw.encode()).decode()+'}}'
    commands = render(['0','2',command(1,'One'),command(2,'Two' if added else 'Prior')])
    return render(['4',render(['50',*group(1,'Panel',children)]),'"New"' if added else '"Old"',
                   settings,'{0,0}',commands,'{0,0}']).encode()


def xml(added):
    lines = []
    def line(level, content):
        lines.append('\t'*level+content)

    def titles(n, name):
        for label,value in [('Title',name), ('ToolTip','Tip')]:
            line(n,'<'+label+'>')
            line(n+1,'<v8:item>')
            line(n+2,'<v8:lang>en</v8:lang>')
            line(n+2,'<v8:content>'+value+'</v8:content>')
            line(n+1,'</v8:item>')
            line(n,'</'+label+'>')

    line(0,f'<Form xmlns="{forms.NS}" xmlns:v8="{forms.CORE}" version="2.20">')
    line(1,'<ChildItems><UsualGroup name="Panel" id="1"><ChildItems>')
    for i,name,cmd in [(10,'First','One'),(20,'Second','Two')][:1+added]:
        line(2,f'<UsualGroup name="{name}" id="{i}">')
        titles(3,name)
        for tag,value in [('Group','Vertical'),('Behavior','Collapsible'),
                          ('ControlRepresentation','Picture'),('Representation','None')]:
            line(3,f'<{tag}>{value}</{tag}>')
        line(3,f'<ExtendedTooltip name="{name}Help" id="{i+1}"/>')
        line(3,'<ChildItems>')
        line(4,f'<Button name="{name}Go" id="{i+2}">')
        line(5,'<Type>Hyperlink</Type>')
        line(5,f'<CommandName>Form.Command.{cmd}</CommandName>')
        line(5,f'<ExtendedTooltip name="{name}GoHelp" id="{i+3}"/>')
        line(4,'</Button>')
        line(3,'</ChildItems>')
        line(2,'</UsualGroup>')
    line(1,'</ChildItems></UsualGroup></ChildItems>')
    line(1,'<Commands>')
    for i,name in enumerate(('One','Two' if added else 'Prior'),1):
        line(2,f'<Command name="{name}" id="{i}">')
        titles(3,name)
        line(3,f'<Action>{name}</Action>')
        line(2,'</Command>')
    line(1,'</Commands>')
    line(0,'</Form>')
    return '\r\n'.join(lines).encode()


class ControlTests(TestCase):
    def project(self, target, original=None):
        return row_contents.form_layout(native(False),target,original or xml(False),controls=True)

    def test_only_confirmed_layout(self):
        self.assertEqual(self.project(native(True)),xml(True))
        self.assertIsNone(row_contents.form_layout(native(False),native(True),xml(False)))
        self.assertEqual(self.project(native(True,setting='>\r\n\t<outputParameters/>\r\n</Settings>')),xml(True))
        for setting in ['><outputParameters a="1"/></Settings>', '><outputParameters>text</outputParameters></Settings>',
                        '><outputParameters xmlns="urn:other"/></Settings>', '><inputParameters/></Settings>']:
            with self.subTest(setting=setting):
                self.assertIsNone(self.project(native(True,setting=setting)))

    def test_unexplained_change(self):
        for old,new in [(b'"SecondGo"',b'"FirstGo"'),(b'{20,',b'{10,'),(b'"SecondGoHelp"',b'"Extra",1'),
                        (b'{50,',b'{51,'),(b'"One"',b'"Bad"'),(b'{2,409b',b'{1,409b')]:
            with self.subTest(old=old):
                target = native(True).replace(old,new,1)
                self.assertNotEqual(target,native(True))
                self.assertIsNone(self.project(target))
        for old in (b'Panel',b'Form.Command.One',b'Prior',b'Hyperlink'):
            self.assertIsNone(self.project(native(True),xml(False).replace(old,b'Other')))

    def test_compound_output_mismatch(self):
        oid = str(uuid4())
        path = 'DataProcessors/Example/Forms/Main/Ext/Form.xml'
        module = path.removesuffix('.xml')+'/Module.bsl'
        def verify(output, text):
            return row_contents._form(dict(kind='Form',path='DataProcessors/Example/Forms/Main.xml'),oid+'.0',path,native(False),native(True),
                                      {path:xml(False),module:b'Old'},{path:output,module:text})
        self.assertTrue(verify(xml(True),b'New'))
        for output,text in [(xml(True),b'Old'),(xml(True).replace(b'Form.Command.Two',b'Form.Command.One'),b'New'),
                            (xml(True).replace(b'Hyperlink',b'Button'),b'New')]:
            with self.assertRaises(ValueError):
                verify(output,text)

    def test_owner_token_with_identical_body(self):
        from types import SimpleNamespace
        from crs_tools.repository.cf_versions import digest
        from crs_tools.workspace import historical_rows

        oid, root = str(uuid4()), str(uuid4())
        key = oid+'.0'
        declaration = 'DataProcessors/Example/Forms/Main.xml'
        path = declaration[:-4]+'/Ext/Form.xml'
        def view(number):
            obj = dict(class_id='form',parent_id='processor',local=str(number),externals={key:str(number)})
            raw = native(number==2)
            state = dict(entries={oid:digest(b'owner'),key:digest(raw)},objects={oid:obj},
                         root_id=root,platform='8.3.27.1936',repository_id='offline')
            class Side:
                def __call__(self,k):
                    self.key = k
                    return None,raw
            v = Side()
            v.state,v.number,v.version,v.header,v.source_generation = state,number,str(number),{},'one'
            return v
        left,right = view(1),view(2)
        source = SimpleNamespace(blob=lambda p:xml(False))
        files = {path:dict(bytes=len(xml(False)),sha256=digest(xml(False))),declaration:{}}
        records = {oid:dict(kind='Form',name='Main',path=declaration)}
        routes = {key:dict(owner_id=oid,codec='ManagedForm',path=path)}
        def select():
            return historical_rows._forms(left,right,records,routes,{key},source,files,None)
        self.assertEqual(select()[2],{path:xml(True)})
        right.state['entries'][oid] = digest(b'another')
        self.assertIsNone(select())
        right.state['entries'][oid] = digest(b'owner')
        right.state['objects'][oid]['parent_id'] = 'another'
        with self.assertRaisesRegex(ValueError,'registration'):
            select()

    def test_later_addition_cannot_authorize_platform_fallback(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from crs_tools.workspace import complete_history as history
        from crs_tools.repository.cf_versions import expected_versions, digest

        oid = str(uuid4())
        key = oid+'.0'
        label = 'DataProcessor.Example.Form.Main'
        names = {oid:label,key:label+'.Form'}
        version = lambda: str(uuid4())
        objects = {oid:dict(local=version(),externals={key:version()})}
        versions = expected_versions(dict(objects=objects))
        previous = (None,None,None,names,{k:'old' for k in names})
        data = dict(permitted=set(),dump=(None,None,None,names,versions))
        path = 'DataProcessors/Example/Forms/Main.xml'
        raw = b'owner'
        data['files'] = {path:dict(bytes=len(raw),sha256=digest(raw))}
        head = SimpleNamespace(blob=lambda p:raw)
        view = SimpleNamespace(number=2,state=dict(entries={oid:'body',key:'stream'}))
        state = dict(entries={**view.state['entries'],'later':'added'})
        record = {oid:dict(kind='Form',path=path,name='Main',id=oid)}
        with patch.object(history.delta,'_declarations',return_value=(record,set())), \
                patch.object(history,'_direct',return_value=({},{})), \
                patch.object(history.historical_rows,'project',return_value=None) as convert, \
                patch.object(history.cf_records,'replace_records') as restore:
            with self.assertRaisesRegex(ValueError,'stable membership'):
                history._project(head,{},state,None,previous,objects,{},dict(ibcmd='test'),None,data,
                                 context_at=lambda:view,previous_at=lambda v:None)
            convert.assert_called_once()
            restore.assert_not_called()
