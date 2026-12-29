import tempfile
import unittest
from contextlib import nullcontext
from hashlib import sha1
from pathlib import Path
from unittest.mock import Mock, patch

from crs_tools.formats.xml_qnames import DUMP_INFO, MD, XR
from crs_tools.workspace import extension_sqlite_delta as direct
from crs_tools.workspace import environment_export, environment_resume
from crs_tools.workspace import extension_xml_delta as delta


ROOT = '11111111-1111-4111-8111-111111111111'
OID = '22222222-2222-4222-8222-222222222222'
CONFIG = 'Configuration.xml'


def dump(rows):
    items = ''.join(f'<Metadata name="{name}" id="{key}" configVersion="{digest*40}"/>'
                    for key,(name,digest) in rows.items())
    return (f'<ConfigDumpInfo xmlns="{DUMP_INFO[1:-1]}" format="Hierarchical" version="2.20">'
            f'{items}</ConfigDumpInfo>').encode()


def declaration(kind, name, oid, children=''):
    return (f'<MetaDataObject xmlns="{MD[1:-1]}"><{kind} uuid="{oid}"><Properties><Name>{name}</Name>'
            f'</Properties><ChildObjects>{children}</ChildObjects></{kind}></MetaDataObject>').encode()


class ExtensionXMLTests(unittest.TestCase):
    def setUp(self):
        self.rows = {ROOT: ('Configuration.Sample', 'a')}
        self.files = {CONFIG: declaration('Configuration','Sample',ROOT), **{str(i):b'' for i in range(10)}}
        self.target = {}
        self.output = {}
        self.prior = {}
        self.native = {}

    def project(self):
        tokens = {key:v*40 for key,(_,v) in self.target.items()}
        return delta.verify(dump(self.rows), {delta.DUMP:dump(self.target), **self.output},
                            ROOT, tokens, self.native, self.files, self.files.__getitem__,
                            lambda key,token:self.prior[key])

    def test_registration_text_and_extra_outputs(self):
        key = OID+'.0'
        self.target = {ROOT:('Configuration.Sample','b'), OID:('CommonModule.New','c'),
                       key:('CommonModule.New.Module','d')}
        xml = 'CommonModules/New.xml'
        bsl = 'CommonModules/New/Ext/Module.bsl'
        self.native[key] = 'Example();'.encode('utf-8-sig')
        self.output = {CONFIG:declaration('Configuration','Sample',ROOT,'<CommonModule>New</CommonModule>'),
                       xml:declaration('CommonModule','New',OID), bsl:self.native[key], '0':b''}
        changes, removed = self.project()
        self.assertEqual(changes.keys(), {CONFIG, delta.DUMP, xml, bsl})
        self.assertFalse(removed)
        for path, data in [(bsl,b'other'),(xml,declaration('CommonModule','New',ROOT)),
                           (CONFIG,declaration('Configuration','Sample',ROOT,'<CommonModule>Other</CommonModule>')),
                           ('unexpected',b'other'),('0',b'other'),(delta.DUMP,dump(self.rows))]:
            with self.subTest(path=path), patch.dict(self.output,{path:data}), self.assertRaises(ValueError):
                self.project()
        del self.output[bsl]
        with self.assertRaises(ValueError):
            self.project()

    def test_new_document_form_requires_both_registrations_and_exact_modules(self):
        doc, form = OID, '33333333-3333-4333-8333-333333333333'
        doc_target, form_target = '44444444-4444-4444-8444-444444444444', '55555555-5555-4555-8555-555555555555'
        self.target = {ROOT:('Configuration.Sample','b'),doc:('Document.Test','c'),
                       doc+'.0':('Document.Test.ObjectModule','d'),form:('Document.Test.Form.Card','e'),
                       form+'.0':('Document.Test.Form.Card.Form','f')}
        records = {ROOT:dict(kind='Configuration'),doc:dict(kind='Document')}
        def link(parent,kind,oid):
            cls = direct.declarations.metadata_structure.bound_class_id(dict(kind=kind,parent_id=parent),records)
            return ('{'+cls+',1,'+oid+'}').encode()
        def adopted(kind,name,oid,target,children=''):
            return declaration(kind,name,oid,children).replace(b'</Properties>',
                (f'<ObjectBelonging>Adopted</ObjectBelonging><ExtendedConfigurationObject>{target}'
                 '</ExtendedConfigurationObject></Properties>').encode())
        body = SQLiteProjectionTests.body
        self.native = {ROOT:link(ROOT,'Document',doc),
                       doc:b'{'+body(doc,'Test',doc_target)+b','+link(doc,'Form',form)+b'}',
                       form:body(form,'Card',form_target),doc+'.0':''.encode('utf-8-sig'),
                       form+'.0':b'{3,0,"Run();"}'}
        xml = 'Documents/Test.xml'
        obj = 'Documents/Test/Ext/ObjectModule.bsl'
        base = 'Documents/Test/Forms/Card'
        layout, code = base+'/Ext/Form.xml',base+'/Ext/Form/Module.bsl'
        self.output = {CONFIG:declaration('Configuration','Sample',ROOT,'<Document>Test</Document>'),
                       xml:adopted('Document','Test',doc,doc_target,'<Form>Card</Form>'),
                       obj:self.native[doc+'.0'],base+'.xml':adopted('Form','Card',form,form_target),
                       layout:b'<Form xmlns="http://v8.1c.ru/8.3/xcf/logform"/>',code:b'Run();'}
        changes,removed = self.project()
        self.assertEqual(changes.keys(),self.output.keys()|{delta.DUMP})
        self.assertFalse(removed)
        for path,wrong in [(xml,self.output[xml].replace(b'>Card<',b'>Other<')),
                           (base+'.xml',self.output[base+'.xml'].replace(form_target.encode(),doc_target.encode())),
                           (code,b'Other();'), (layout,b'<Wrong/>'),(obj,b'Extra();')]:
            with self.subTest(path=path),patch.dict(self.output,{path:wrong}),self.assertRaises(ValueError):
                self.project()
        with patch.dict(self.native,{doc:self.native[doc].replace(form.encode(),ROOT.encode())}), self.assertRaises(ValueError):
            self.project()
        del self.output[code]
        with self.assertRaises(ValueError):
            self.project()

    def test_existing_form_drops_and_restores_only_verified_module(self):
        key = OID+'.0'
        self.rows.update({OID:('CommonForm.Menu','b'),key:('CommonForm.Menu.Form','c')})
        self.target = {**self.rows,key:('CommonForm.Menu.Form','d')}
        xml = 'CommonForms/Menu/Ext/Form.xml'
        bsl = 'CommonForms/Menu/Ext/Form/Module.bsl'
        self.files.update({'CommonForms/Menu.xml':declaration('CommonForm','Menu',OID), xml:b'<Form/>', bsl:b'Run();'})
        self.output = {xml:self.files[xml]}
        self.prior[key],self.native[key] = b'{3,0,"Run();"}',b'{3,0,""}'
        changes,removed = self.project()
        self.assertEqual((set(changes),removed),({delta.DUMP},{bsl}))
        with patch.dict(self.prior,{key:b'{3,0,"Other();"}'}), self.assertRaises(ValueError):
            self.project()
        self.prior,self.native = self.native,self.prior
        module = self.files.pop(bsl)
        with self.assertRaises(ValueError):
            self.project()
        self.output[bsl] = module
        changes,removed = self.project()
        self.assertEqual((set(changes),removed),({delta.DUMP,bsl},set()))

    def test_only_complete_disjoint_form_outputs_can_join_the_projection(self):
        key = OID+'.0'
        xml = 'CommonForms/Menu/Ext/Form.xml'
        bsl = 'CommonForms/Menu/Ext/Form/Module.bsl'
        self.files.update({'CommonForms/Menu.xml':declaration('CommonForm','Menu',OID),
                           xml:b'<Form/>', bsl:b'Run();'})
        self.rows.update({OID:('CommonForm.Menu','b'), key:('CommonForm.Menu.Form','c')})
        target = {**self.rows, key:('CommonForm.Menu.Form','d')}
        image = Mock()
        image.manifest.root_id = ROOT
        image.manifest.entries = {k:bytes.fromhex(v*40) for k,(_,v) in target.items()}
        tree = Mock()
        tree.read_files.side_effect = lambda paths,store:[store(p,self.files[p]) for p in paths]
        tree.blob.side_effect = self.files.__getitem__
        pending = delta.PendingForms((tree,self.files), {'0':b'new'},dump(self.rows),dump(target),frozenset({key}))
        output = {delta.DUMP:dump(target), xml:b'<Form/>', bsl:b'Stop();'}

        def run(items, previous=None):
            def export(folder):
                self.assertEqual((folder/delta.DUMP).read_bytes(), pending.intermediate)
                for path,raw in items.items():
                    (folder/path).parent.mkdir(parents=True,exist_ok=True)
                    (folder/path).write_bytes(raw)
            with tempfile.TemporaryDirectory() as tmp, patch.object(delta.extension_image,'open_records',
                    return_value=nullcontext({key:b'{3,0,"Stop();"}'})), patch.object(delta,'VersionIndex'), \
                    patch.object(delta,'FileStorage') as storage, \
                    patch.object(delta,'_prior_stream',return_value=b'{3,0,"Run();"}') as prior:
                basis = pending
                if previous is None:
                    (Path(tmp)/'prior-version.bin').touch()
                else:
                    basis = delta.HistoricalBasis(pending, previous)
                result = delta.project(basis,Path(tmp)/'image.cfe',image,Path(tmp)/'out',export)
                if previous is not None:
                    storage.assert_not_called()
                    self.assertIs(prior.call_args.args[0], previous)
                return result

        with patch.object(delta,'stage',side_effect=lambda _,c,r,n,m:(c,r,dict(mode=m,exported_files=n))) as stage:
            for bad in ({k:v for k,v in output.items() if k != xml}, {**output,bsl:b'Other();'},
                        {**output,delta.DUMP:dump(self.rows)}, {**output,'0':b''}):
                with self.subTest(paths=list(bad)), self.assertRaises(ValueError):
                    run(bad)
            stage.assert_not_called()
            changes, removed, proof = run(output)
            self.assertEqual(run(output, Mock()), (changes, removed, proof))
            self.assertEqual(changes, {delta.DUMP:dump(target),bsl:b'Stop();','0':b'new'})
            self.assertFalse(removed)
            self.assertEqual(proof,dict(mode='sqlite_xml_forms',direct_files=1,designer_forms=1,exported_files=4))
            self.assertEqual(environment_resume._verification(dict(proof,settings='private')),proof)

    def test_help_requires_previous_attachment_and_current_files(self):
        key = OID+'.1'
        self.rows.update({OID:('CommonForm.Menu','b'),key:('CommonForm.Menu.Help','c')})
        self.target = {**self.rows,key:('CommonForm.Menu.Help','d')}
        xml = 'CommonForms/Menu/Ext/Help.xml'
        png = 'CommonForms/Menu/Ext/Help/_files/icon.png'
        self.files.update({'CommonForms/Menu.xml':declaration('CommonForm','Menu',OID), xml:b'<Help/>', png:b'abc'})
        self.output = {xml:self.files[xml]}
        self.prior[key],self.native[key] = b'{5,0,1,"icon.png",{#base64:YWJj}}',b'{5,0}'
        self.assertEqual(self.project()[1],{png})
        self.files[png] = b'wrong'
        with self.assertRaises(ValueError):
            self.project()

    def test_fallback_is_clean_and_reverse_verification_is_mandatory(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            xml = folder/'xml'
            calls = []
            def run(step,*args):
                calls.append(step)
                if step=='export':
                    self.assertFalse(list(xml.iterdir()))
                    (xml/CONFIG).write_bytes(self.files[CONFIG])
            def fail(basis, source, image, target, export, *, tool):
                self.assertEqual(tool, 'designer')
                target.mkdir()
                (target/'partial').write_bytes(b'bad')
                export(target)
                raise ValueError('bad output')
            tool = folder/'1cv8.exe'
            tool.touch()
            (folder/'source.cfe').touch()
            with patch.object(environment_export,'_extension_identity',return_value=(object(),'Sample')), \
                    patch.object(environment_export.platform_export,'designer',return_value=(run,[])), \
                    patch.object(delta,'project',side_effect=fail), patch.object(environment_export,'verify_properties'), \
                    patch.object(environment_export,'verify_extension',side_effect=ValueError('bad image')):
                with self.assertRaisesRegex(ValueError,'bad image'):
                    environment_export.export_extension(folder/'source.cfe',xml,'platform',tool,30,object())
            self.assertEqual(calls,['load','delta','export','verify'])

    def test_resume_keeps_only_public_counters(self):
        proof = dict(mode='xml_delta',exported_files=9,changed_files=6,removed_files=0)
        self.assertEqual(environment_resume._verification(dict(proof,settings='private')),proof)
        proof['mode'] = 'sqlite_xml_delta'
        self.assertEqual(environment_resume._verification(dict(proof,settings='private')),proof)
        retry = dict(mode='full_fallback', fallback_stage='verification')
        self.assertEqual(environment_resume._verification(retry),retry)
        self.assertEqual(environment_resume._verification(dict(retry, fallback_stage='private')),dict(mode='full_fallback'))

    def test_other_repository_or_version_is_rejected_before_export(self):
        config = dict(platform='8.3.27.1936', url='tcp://localhost/sample', git_directory='unused')
        old = dict(kind='cfe', profile='demo', path='src/cfe/Sample', coverage='complete', platform=config['platform'],
                   endpoint=config['url'], number=3, repository_version='first', root_id=ROOT, repository_id=OID)
        row = dict(old, prior=old, number=4, repository_version='next')
        for key in ('repository_version','repository_id','platform','root_id'):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError,'differs from preview'):
                delta.baseline(row, config, dict(row, **{key:'other'}))
        self.assertIsNone(delta.baseline(dict(row,prior=None),config,row))
        self.assertIsNone(delta.baseline(dict(row,prior=dict(old,coverage='partial')),config,row))


class SQLiteProjectionTests(unittest.TestCase):
    def setUp(self):
        self.second, self.new, self.target, self.base = [str(i)*8+'-1111-4111-8111-111111111111'
                                                        for i in range(3,7)]
        self.ids = [OID, self.second]
        self.prior = direct.native.compress(b'old')
        digest = sha1(self.prior).hexdigest()
        self.versions = {ROOT:digest, OID:'b'*40, OID+'.0':'c'*40, self.second:'d'*40}
        names = ['Configuration.Sample','CommonModule.Alpha','CommonModule.Alpha.Module','CommonModule.Zed']
        entries = {k:(name,'a' if k == ROOT else v[0]) for name,(k,v) in zip(names,self.versions.items())}
        inventory = dump(dict(sorted(entries.items(), key=lambda entry:entry[1])))
        inventory = inventory.replace(b'a'*40,digest.encode())
        children = '<CommonModule>Alpha</CommonModule>\r\n<CommonModule>Zed</CommonModule>'
        self.files = {CONFIG:declaration('Configuration','Sample',ROOT,children),
                      delta.DUMP:inventory.replace(b'/><Metadata',b'/>\r\n<Metadata'),
                      'CommonModules/Alpha.xml':self.xml(OID,'Alpha',self.base)}
        tokens = {**self.versions,ROOT:'e'*40,self.new:'f'*40,self.new+'.0':'1'*40}
        cls = direct.metadata_identifiers.class_id('CommonModule')
        self.rows = {k:[v,None,k.split('.')[0],ROOT,cls] for k,v in tokens.items()}
        self.records = {ROOT:b'new', OID:self.body(OID,'Alpha',self.base),
                        self.new:self.body(self.new,'Beta',self.target),
                        self.new+'.0':'Run();'.encode('utf-8-sig')}
        self.row = dict(number=4,prior=dict(repository_version='before',number=3))
        self.binding = dict(base_version='before',root_id=ROOT,base_number=3,target_number=4,
                            platform='8.3.27.1936',removed_ids=[],archive_sha256='archive')

    @staticmethod
    def body(oid, name, target):
        flag = direct.states.STATE_IDS['Module']
        return ('{1,{12,{3,{1,0,'+oid+'},"'+name+'",{0},"",1,1,'+flag+',3,'+target+',0},0,1},0}').encode()

    @staticmethod
    def xml(oid, name, target):
        return (f'<MetaDataObject xmlns="{MD[1:-1]}" xmlns:xr="{XR[1:-1]}"><CommonModule uuid="{oid}">'
                '<InternalInfo><xr:PropertyState><xr:Property>Module</xr:Property><xr:State>Extended</xr:State>'
                '</xr:PropertyState></InternalInfo><Properties><ObjectBelonging>Adopted</ObjectBelonging>'
                f'<Name>{name}</Name><Comment/><ExtendedConfigurationObject>{target}</ExtendedConfigurationObject>'
                '<Global>false</Global><ClientManagedApplication>false</ClientManagedApplication><Server>true</Server>'
                '<ExternalConnection>true</ExternalConnection><ClientOrdinaryApplication>true</ClientOrdinaryApplication>'
                '<ServerCall>false</ServerCall></Properties></CommonModule></MetaDataObject>').encode()

    def project(self, remainder=b'same', ids=None, read=None):
        tree = Mock()
        tree.read_files.side_effect = lambda paths,store: [store(p,self.files[p]) for p in paths]
        cls = direct.metadata_identifiers.class_id('CommonModule')
        roots = [({cls:self.ids},b'same'),({cls:(ids or self.ids)+[self.new]},remainder)]
        index = Mock()
        index.select.return_value = [(k,None,v,{}) for k,v in self.versions.items()]
        index.payloads = {self.versions[ROOT]:self.prior}
        with patch.object(delta,'baseline',return_value=(tree,self.files)), \
                patch.object(direct,'ExtensionCache') as cache, patch.object(direct,'_root',side_effect=roots), \
                patch.object(delta,'stage',side_effect=lambda _,*args:args):
            cache.return_value.indexed_records.return_value = nullcontext((self.rows,read or self.records.__getitem__))
            return direct.project(self.row,dict(git_directory='fixture'),self.binding,('before',index))

    def test_registration_order_is_distinct_from_inventory_sort_order(self):
        changes, removed, count, mode = self.project()
        self.assertEqual((removed,count,mode),(set(),4,'sqlite_xml_delta'))
        self.assertEqual(changes['CommonModules/Beta.xml'],self.xml(self.new,'Beta',self.target))
        self.assertEqual(changes['CommonModules/Beta/Ext/Module.bsl'],self.records[self.new+'.0'])
        self.assertLess(changes[CONFIG].index(b'Zed'),changes[CONFIG].index(b'Beta'))
        self.assertLess(changes[delta.DUMP].index(b'Beta'),changes[delta.DUMP].index(b'Zed'))

    def test_only_order_of_property_states_can_change(self):
        flags = f'{ROOT},2,{self.second},3'
        before = ('{3,{1,0,'+OID+'},"Alpha",{0},"",1,2,'+flags+','+self.base+',0}').encode()
        after = before.replace(flags.encode(),f'{self.second},3,{ROOT},2'.encode())
        self.assertTrue(direct.declarations.equivalent(before,after,OID))
        for bad in [after.replace(b',2,'+self.base.encode(),b',3,'+self.base.encode()),
                    after.replace(self.base.encode(),self.target.encode()), after.replace(b'Alpha',b'Other')]:
            self.assertFalse(direct.declarations.equivalent(before,bad,OID))
        with self.assertRaises(ValueError):
            direct.declarations.equivalent(before,after.replace(ROOT.encode(),self.second.encode()),OID)

    def test_existing_catalog_order_does_not_authorize_catalog_creation(self):
        cls = direct.metadata_identifiers.class_id('Catalog')
        rows = {k:['a',None,k,ROOT,cls] for k in (*self.ids,self.new)}
        for ids in (self.ids[::-1],self.ids+[self.new]):
            roots = [({cls:self.ids},b'same'),({cls:ids},b'same')]
            with patch.object(direct,'_root',side_effect=roots):
                if self.new in ids:
                    with self.assertRaises(ValueError):
                        direct._selection(ROOT,'',b'',b'',{self.new},rows)
                else:
                    proof = direct._selection(ROOT,'',b'',b'',set(),rows)
                    self.assertEqual(proof['Catalog'],(self.ids,[],ids))

    def test_permutation_binds_old_xml_and_native_owners(self):
        cls = direct.metadata_identifiers.class_id('CommonModule')
        names = {OID:'CommonModule.Alpha',self.second:'CommonModule.Zed'}
        def select(ids):
            roots = [({cls:self.ids}, b'same'), ({cls:ids}, b'same')]
            with patch.object(direct,'_root',side_effect=roots):
                return direct._selection(ROOT,'',b'',b'',set(),self.rows)
        groups = select(self.ids[::-1])
        output = {}
        direct._additions(groups,names,set(),None,self.files,output)
        self.assertLess(output[CONFIG].index(b'Zed'),output[CONFIG].index(b'Alpha'))
        with patch.dict(self.files,{CONFIG:output[CONFIG]}), self.assertRaises(ValueError):
            direct._additions(groups,names,set(),None,self.files,{})
        for ids in ([OID,OID],[self.second,self.new],[self.second]):
            with self.assertRaises(ValueError):
                select(ids)
        with patch.dict(self.rows,{OID:['a',None,OID,self.new,cls]}), self.assertRaises(ValueError):
            select(self.ids[::-1])

    def test_declines_mixed_delta_missing_donor_and_unsupported_shape(self):
        self.assertIsNone(self.project(remainder=b'changed'))
        self.assertIsNone(self.project(ids=self.ids[::-1]))
        with patch.dict(self.rows,{self.new+'.0':['0'*40,None,OID,ROOT,'foreign']}):
            self.assertIsNone(self.project())
        with patch.dict(self.records,{OID:b'{}'}):
            self.assertIsNone(self.project())
        body = self.records[self.new].replace(b',3,'+self.target.encode(),b',2,'+self.target.encode())
        with patch.dict(self.records,{self.new:body}):
            self.assertIsNone(self.project())
        with patch.dict(self.files,{'CommonModules/Alpha.xml':b'<Other/>'}):
            self.assertIsNone(self.project())

    def test_borrowed_document_attribute_requires_matching_states_and_enum(self):
        declarations = direct.declarations
        profile = declarations.profiles.layout('Document')['inline_collections']['Attribute']
        slot = profile['slot']
        def attribute(oid,name,parent):
            entry = declarations.body(profile['template'].encode())
            fields = '{3,{1,0,'+oid+'},"'+name+'",{0},"",1,2,'+ROOT+',2,'+self.second+',2,'+parent+',0}'
            entry[0][1][1][1:3] = [declarations.body(fields.encode()),
                                    declarations.body(('{"Pattern",{"#",'+self.base+'}}').encode())]
            return entry
        def obj(count):
            group = [direct.native.atom(0), direct.native.atom(count), attribute(OID,'First',self.target)]
            if count == 2:
                group.append(attribute(self.new,'Second',ROOT))
            return [[] for _ in range(slot)]+[group]
        xml = (f'<Root xmlns="{MD[1:-1]}" xmlns:v8="http://v8.1c.ru/8.1/data/core" '
               'xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config">'
               f'<Document><ChildObjects><Attribute uuid="{OID}"><Properties>'
               '<ObjectBelonging>Adopted</ObjectBelonging><Name>First</Name><Comment/>'
               f'<ExtendedConfigurationObject>{self.target}</ExtendedConfigurationObject><Type/>'
               '</Properties></Attribute></ChildObjects></Document></Root>').encode()
        resolve = Mock(return_value='EnumRef.Status')
        result, item = declarations.document(xml,obj(1),obj(2),resolve)
        resolve.assert_called_once_with(self.base)
        self.assertIn(b'<v8:Type>cfg:EnumRef.Status</v8:Type>', result)
        self.assertEqual(item, (self.new,'Second'))
        for bad in [xml.replace(b'Adopted',b'Own'),xml.replace(b'First',b'Second')]:
            with self.assertRaises(ValueError):
                declarations.document(bad,obj(1),obj(2),resolve)
        after = obj(2)
        after[slot][-1][0][1][1][1][8] = direct.native.atom(3)
        with self.assertRaises(ValueError):
            declarations.document(xml,obj(1),after,resolve)

    def test_enum_identity_needs_unique_native_and_xml_confirmation(self):
        declarations = direct.declarations
        row = ['','',OID,'','',f'[[],[],["{self.base}"]]']
        rows = {OID:row}
        names = {OID:'Enum.Status'}
        raw = ('{0,{0,'+self.base+'}}').encode()
        xml = (f'<MetaDataObject xmlns="{MD[1:-1]}" xmlns:xr="{XR[1:-1]}"><Enum uuid="{OID}">'
               f'<InternalInfo><xr:GeneratedType name="EnumRef.Status" category="Ref"><xr:TypeId>{self.base}'
               '</xr:TypeId></xr:GeneratedType></InternalInfo><Properties><Name>Status</Name></Properties></Enum></MetaDataObject>').encode()
        def resolve(source=xml):
            return declarations.enum_reference(self.base,rows,names,lambda _:raw,lambda _:source)
        self.assertEqual(resolve(),'EnumRef.Status')
        from crs_tools.build import extension_refresh
        index = Mock()
        index.select.return_value = [(OID, 'meta', 'body', {})]
        index.payloads = Mock()
        index.payloads.headers = {'meta': (ROOT, direct.metadata_identifiers.class_id('Enum'))}
        index.payloads.__getitem__ = Mock(return_value=direct.native.compress(
            ('{0,{0,' + self.base + ',0}}').encode()))
        with patch.object(extension_refresh, '_check_manifest'):
            historical, read = extension_refresh.projection_records(index, ROOT, '8.3.27.1936')
        # A form of the enumeration has the same name prefix but no generated Ref type.
        historical[self.new] = ['form', None, self.new, OID, 'form-class', None]
        names[self.new] = 'Enum.Status.Form.Item'
        self.assertEqual(declarations.enum_reference(self.base, historical, names, read, lambda _: xml),
                         'EnumRef.Status')
        with self.assertRaises(ValueError):
            resolve(xml.replace(b'"Ref"',b'"Manager"'))
        rows[self.new] = [*row[:2],self.new,*row[3:]]
        names[self.new] = 'Enum.More'
        with self.assertRaises(ValueError):
            resolve()

    def test_subsystem_only_appends_a_proven_processor(self):
        names = {OID:'Document.Sample', self.new:'DataProcessor.Added'}
        xml = (f'<Root xmlns="{MD[1:-1]}" xmlns:xr="{XR[1:-1]}" '
               'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
               '<Subsystem><Properties><Content><xr:Item xsi:type="xr:MDObjectRef">Document.Sample</xr:Item>'
               '</Content></Properties></Subsystem></Root>').encode()
        def body(ids):
            items = ''.join(',{1,0,{1,'+oid+'}}' for oid in ids)
            return direct.declarations.body(('{0,{0,0,0,0,0,0,0,{0,'+str(len(ids))+items+'}}}').encode())
        before = body([OID])
        project = direct.declarations.subsystem
        self.assertIn(b'>DataProcessor.Added</xr:Item>',project(xml,before,body([OID,self.new]),names,{self.new}))
        for ids,added in [([OID,self.new],set()),([self.new,OID],{OID}),([self.new,self.new],{self.new})]:
            with self.assertRaises(ValueError):
                project(xml,before,body(ids),names,added)
        with self.assertRaises(ValueError):
            project(xml.replace(b'Sample',b'Other'),before,body([OID,self.new]),names,{self.new})

    def test_inconsistent_snapshot_is_fatal(self):
        with patch.dict(self.binding,target_number=5), self.assertRaisesRegex(ValueError,'versions'):
            self.project()
        with patch.object(self,'prior',b'corrupt'), self.assertRaisesRegex(ValueError,'stored version'):
            self.project()
        with self.assertRaisesRegex(ValueError,'corrupt'):
            self.project(read=Mock(side_effect=ValueError('corrupt')))

    def test_platform_fallback_requires_extension_tool_before_conversion(self):
        from crs_tools.workspace.repository_baseline import WorkspaceCompilerError
        with patch.object(environment_export, 'export_extension', side_effect=AssertionError):
            for config in ({}, {'designer':'absent/1cv8.exe'}):
                with self.assertRaisesRegex(WorkspaceCompilerError, 'platform_tool'):
                    environment_export._extension_xml(self.row, config, Path('work'), {}, None, self.binding)

    def test_workspace_rechecks_head_and_retries_without_previous_root(self):
        repository = Mock()
        row = dict(self.row, kind='cfe', profile='demo', path='src/cfe/Sample')
        config = dict(url='tcp://localhost/sample', shared_native_directory='store')
        binding = dict(self.binding,repository_version='after')
        refresh = environment_export.extension_refresh
        previous = ('before', Mock())

        def advance(*args,retain_previous,**kwargs):
            retain_previous(*previous)
            return binding

        with patch.object(refresh,'refresh',side_effect=advance) as update, \
                patch('crs_tools.workspace.extension_module_delta.refresh',return_value=None), \
                patch.object(direct,'project',return_value=('git',{},{})) as project, \
                patch.object(environment_export,'_extension_component',return_value='direct'), \
                patch.object(refresh,'materialize_cached') as container, \
                patch.object(environment_export,'_extension_xml',return_value='verified') as fallback:
            def export():
                return environment_export.export_component(repository,row,config,Path('work'))

            self.assertEqual(export(),'direct')
            project.assert_called_once_with(row,config,binding,previous,indexed=None)
            repository.check_version.assert_called_once_with('after')
            repository.check_version.side_effect = ValueError('head changed')
            with self.assertRaisesRegex(ValueError,'head changed'):
                export()
            container.assert_not_called()
            repository.check_version.side_effect = None
            project.return_value = None
            self.assertEqual(export(),'verified')
            update.side_effect, update.return_value = None, binding
            project.reset_mock()
            self.assertEqual(export(),'verified')
            project.assert_not_called()
            self.assertEqual((container.call_count, fallback.call_count),(2,2))
