"""Support filtering is conservative, local to one snapshot and reversible."""
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

from crs_tools.agent import cli, mcp
from crs_tools.exports import partial_vendor_support as vendor
from crs_tools.metadata.native_configuration_reader import ROOT_FEATURE_CLASS
from crs_tools.workspace import diagnostic_analysis as analysis
from crs_tools.workspace import diagnostic_history as history
from crs_tools.workspace import diagnostic_support as support
from crs_tools.workspace import environment, environment_snapshot as snapshot


def support_list(*rows):
    objects = ''.join(f',{state},0,{local},{uuid4()}' for local,state in rows)
    return (f'{{6,0,1,{uuid4()},0,{uuid4()},"1","Test","Vendor, Ltd",{len(rows)}'
            + objects + ',0,0,0,1,0,0,0,0,0,0,0,0,1,0,1}').encode('utf-8-sig')


def supported(source, *rows):
    meta, folder, files = source
    root = (f'<MetaDataObject xmlns="{vendor.MD[1:-1]}" xmlns:x="{vendor.XR[1:-1]}">'
            f'<Configuration uuid="{meta["root_id"]}"><InternalInfo><x:ContainedObject>'
            f'<x:ClassId>{ROOT_FEATURE_CLASS}</x:ClassId><x:ObjectId>{uuid4()}</x:ObjectId>'
            '</x:ContainedObject></InternalInfo></Configuration></MetaDataObject>')
    for path,raw in [('Configuration.xml', root.encode()), (vendor.LIST_PATH,support_list(*rows))]:
        (folder/path).parent.mkdir(exist_ok=True)
        (folder/path).write_bytes(raw)
        files[path] = dict(bytes=len(raw), sha256=analysis.digest(raw))
    meta.update(files=len(files), index_sha256=snapshot.index_hash(files))
    return source


class SupportTests(unittest.TestCase):
    def test_strict_states_and_inline_owner(self):
        owner, cmd = str(uuid4()), str(uuid4())
        raw = support_list((owner,0),(cmd,1))
        self.assertEqual(vendor.support_states(raw), {owner:'0',cmd:'1'})
        self.assertEqual(vendor.support_states(vendor.EMPTY_LIST), {})
        for bad in (raw[:-1], raw.replace(b',2,0,0,',b',1,0,0,'), raw.replace(b'{6,0,1',b'{6,0,2'),
                    support_list((owner,0),(owner,1)), support_list((owner,3))):
            with self.assertRaises(ValueError):
                vendor.support_states(bad)
        xml = (f'<Document xmlns="{vendor.MD[1:-1]}" uuid="{owner}"><ChildObjects>'
               f'<Command uuid="{cmd}"><Properties><Name>A</Name></Properties></Command>'
               '</ChildObjects></Document>').encode()
        self.assertEqual(support.resolve(xml, {'a':'A','b':'B','c':None}), {'a':cmd,'b':None,'c':owner})
        self.assertEqual(support.resolve(b'<broken', {'c':None}), {})
        self.assertEqual(support.declaration('src/cf/Documents/D/Commands/A/Ext/CommandModule.bsl','src/cf'),
                         ('src/cf/Documents/D.xml','CommandModule.bsl','A'))

    def test_renamed_module_and_deleted_other_slot(self):
        oid = str(uuid4())
        old = 'src/cf/Documents/A/Ext/ObjectModule.bsl'
        new = 'src/cf/Documents/B/Ext/ObjectModule.bsl'
        other = 'src/cf/Documents/A/Ext/ManagerModule.bsl'
        selection = support.Selection(None, True)
        row = dict(path='src/cf')
        with patch.object(selection, 'inspect', side_effect=[
                {new:(oid,'locked')}, {old:(oid,'editable'), other:(oid,'editable')}]):
            found = selection.changes('new',row,'old',row,{old,new,other})
        self.assertEqual(found, {old:(oid,'locked'),new:(oid,'locked'),other:(oid,'editable')})

    def test_contract(self):
        def validate(**params):
            return cli.validate(dict(schema=1,action='workspace.diagnostics',profile='test',params=params))
        validate(view='scope',component='src/cf',exclude_vendor_locked=True)
        for params in (dict(view='scope'), dict(exclude_vendor_locked=1), dict(view='scope',component='src/cf',from_version=3)):
            with self.assertRaises(cli.CLIError):
                validate(**params)
        with self.assertRaises(ValueError):
            analysis.settings(dict(exclude_vendor_locked='true'),Path('.'))
        props = mcp.tool_definitions()['crs_workspace_diagnostics']['inputSchema']['properties']
        self.assertIn('scope',props['view']['enum'])
        self.assertEqual(props['exclude_vendor_locked']['type'],'boolean')

    def test_change_filter_sync_override_and_deletion(self):
        from test_workspace_diagnostics import ReviewTests
        case = ReviewTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        env = case.case
        before = supported(case.make(8,'issue'),(case.owner,1))
        after = supported(case.make(9,'issue\nsevere'),(case.owner,0))
        start = env.publish(before,expected=None)
        head = env.publish(after,expected=start)
        config = env.registry(after)
        config['diagnostics'] = dict(bslls=True,timeout_seconds=100,exclude_vendor_locked=True)
        with patch.object(analysis,'profile',return_value={'version':'example'}), \
                patch.object(analysis,'analyze',side_effect=case.analyze) as analyze:
            result = history.run(config,{},sync=dict(commit=head,previous_commit=start))
            review, = result['commits']
            self.assertEqual(review['vendor_filter']['excluded'],1)
            self.assertEqual(review['diagnostics'],{})
            self.assertEqual(history.run(config,{})['total'],0)
            analyze.assert_not_called()
            full = history.run(config,dict(exclude_vendor_locked=False))
            self.assertEqual(full['diagnostics'],{'worsened':1})
            self.assertEqual(history.run(config,{})['total'],0)
            self.assertTrue(history.run(config,dict(exclude_vendor_locked=False))['cached'])
            preview = dict(view='scope', component='src/cf')
            self.assertEqual(history.run(config,dict(preview,commit=start))['items'][0]['support'],'editable')
            self.assertTrue(history.run(config,preview)['items'][0]['excluded'])
            env.publish(env.make('primary',10,keep=False),expected=head)
            self.assertEqual(history.run(config,{})['vendor_filter']['excluded'],1)
            self.assertEqual(history.run(config,dict(exclude_vendor_locked=False))['diagnostics'],{'fixed':1})

    def test_reports_remain_intact_and_extensions_are_not_filtered(self):
        from test_diagnostic_groups import GroupTests
        group = GroupTests()
        group.setUp()
        self.addCleanup(group.doCleanups)
        env = group.case.case
        source = supported(group.case.make(9,';;'),(group.case.owner,0))
        group.head = env.publish(source,group.extension,expected=group.head)
        config = group.config
        config['document']['environments']['test']['diagnostics'] = dict(exclude_vendor_locked=True)
        config = environment.settings(config['document'],config['config_path'],'test')
        self.assertIsNone(config['diagnostics'])
        docs = [group.document(),group.document(True)]
        keys = [history.import_report(config,d) for d in docs]
        params = dict(component='src/cf',view='groups',reports=keys)
        all_rows = history.run(config,dict(params,exclude_vendor_locked=False))
        self.assertEqual(all_rows['original'],4)
        self.assertEqual(history.run(config,params)['total'],0)
        reports = history.run(config,dict(component='src/cf',view='reports'))
        self.assertEqual([r['modules'] for r in reports['items']], [0,0])
        self.assertEqual(history.run(config,dict(params,exclude_vendor_locked=False)),all_rows)
        extension = history.run(config,dict(component='src/cfe/Расширение',view='scope'))
        self.assertEqual(extension['vendor_filter']['states'],{'extension':1})
        previous = history.run(config,dict(component='src/cf',view='scope',commit=env.git.execute(
            'rev-parse',group.head+'^').stdout.decode().strip()))
        self.assertEqual(previous['vendor_filter']['limitations'],['support_unavailable'])
        self.assertFalse(previous['items'][0]['excluded'])
