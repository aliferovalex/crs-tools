"""Offline replay of independent depot placements onto one reviewed Git task."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from crs_tools.agent import cli as agent_cli
from crs_tools.workspace import environment as agent_environment
from crs_tools.workspace.tasks import transfer
from crs_tools.exports import configuration_export
from crs_tools.workspace import environment_snapshot as snapshot
from crs_tools.workspace import git_baseline
from crs_tools.metadata import metadata_identifiers
from crs_tools.formats import native_metadata
from crs_tools.exports import partial_baseline
import test_repository_cache as fx
from test_module_commit import native_module
from crs_tools.workspace.git_repository import Git


def change(oid, path, before, after):
    return dict(number=1, exclusions=[], edits=[dict(oid=oid, declaration=path.split('/Ext/')[0]+'.xml',
                                                    files={path:(before,after)})])


class TransferTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name).resolve()
        self.name = 'CommonModules/Example/Ext/Module.bsl'
        self.path = 'src/cf/' + self.name
        folder = self.directory/'input'
        self.start = b'\xef\xbb\xbfOld\r\nShared\r\nTarget\r\nLast'
        for name, raw in {
            'Configuration.xml': f'<MetaDataObject><Configuration uuid="{fx.ROOT}"/></MetaDataObject>'.encode(),
            'CommonModules/Example.xml': (f'<MetaDataObject xmlns="{configuration_export.Q[1:-1]}">'
                                          f'<CommonModule uuid="{fx.CHILD}"/></MetaDataObject>').encode(),
            self.name:self.start,
        }.items():
            (folder/name).parent.mkdir(exist_ok=True, parents=True)
            (folder/name).write_bytes(raw)
        self.git = Git(self.directory/'xml.git', 'storage/test')
        self.git.initialize()
        binding = dict(root_id=fx.ROOT, platform='8.5.1.1529', repository_id=fx.REPO, repository_version=fx.OLD)
        url = 'tcp://localhost:1542/Test'
        tree = git_baseline.component(profile='target', endpoint=url, binding=binding, number=10,
                                  directory=folder, files=partial_baseline.scan(folder), coverage='complete')
        self.head = snapshot.publish(self.git, 'test', [tree], expected=None)
        document = dict(schema=1, repositories=dict(target=dict(url=url,platform=binding['platform'])),
                        environments={name:dict(git_directory='xml.git', configuration=profile, extensions={})
                                      for name,profile in [('test','target'), ('dev','source')]})
        self.config = agent_environment.settings(document, self.directory/'config.json', 'test')
        self.sync = Mock(return_value=dict(ready=True, commit=self.head, components=[dict(action='reuse')]))
        self.params = dict(source_environment='dev', user='author', task='change', dry_run=True,
                           since='2026-12-10T02:19:16', until='2026-12-17T02:19:16')

    def test_select_individual_versions_and_repeat_without_foreign_edits(self):
        old = 'Old\r\nShared\r\nBase\r\nLast'
        versions = [old,old.replace('Old','First')]
        versions.append(versions[-1].replace('Shared','Foreign'))
        versions.append(versions[-1].replace('Last','Final'))
        keys = [str(uuid4()) for _ in versions]
        owner = str(uuid4())
        session = Mock()
        session.version.return_value = keys[-1]
        history = Mock()
        history.repository.repository_id.return_value = str(uuid4())
        history.versions.return_value = [dict(id=key, number=n, date='2026-12-11T00:00:00',
                                            user=owner if n in (2,4) else 'someone', labels=[])
                                         for n,key in enumerate(keys, 1)]
        def desc(number):
            return dict(id=fx.CHILD, parent_id=fx.ROOT, class_id=metadata_identifiers.class_id('CommonModule'),
                        name='Example', deleted=False, owner_id=native_metadata.ZERO, pos=0, version=number)
        history.objects.side_effect = lambda n:[desc(n)]
        history.descriptions_at.side_effect = lambda ids,n,nums:{fx.CHILD:desc(n)}
        def payload(row, head):
            self.assertEqual(head, keys[-1])
            key = fx.CHILD+'.0'
            module = native_module(versions[row['version']-1])
            docs = fx.docs(fx.CHILD, fx.ROOT, streams={key:fx.OLD})
            docs[0][2] = native_metadata.atom(desc(1)['class_id'])
            return fx.snapshot(fx.CHILD, docs, b'body', {key:module})
        history.cached.side_effect = payload

        def apply(**options):
            params = dict(self.params, **options)
            def fetch(profile, target):
                self.assertEqual(profile, 'source')
                with patch.object(transfer, 'History', return_value=history), patch.object(
                        transfer.agent_queries, 'authors', return_value={owner}):
                    return transfer.collect(session, self.directory, params, target, {})
            return transfer.run(self.config, params, self.sync, fetch)

        preview = apply()
        self.assertTrue(preview['ready'],preview)
        self.assertEqual([x['number'] for x in preview['components'][0]['versions']], [2,4])
        self.assertNotIn('Foreign',preview['diff'])
        self.assertIn('+First',preview['diff'])
        self.assertIn('+Final',preview['diff'])
        self.assertFalse((self.directory/'tasks'/'change').exists())
        options = dict(dry_run=False, expected_transfer_sha256=preview['transfer_sha256'])
        applied = apply(**options)
        path = Path(applied['entry'])/self.path
        expected = self.start.replace(b'Old', b'First').replace(b'Last', b'Final')
        self.assertEqual(path.read_bytes(), expected)
        self.assertTrue(apply(**options)['reused'])
        self.assertEqual(self.git.head(), self.head)
        path.write_bytes(b'local edit')
        with self.assertRaisesRegex(ValueError, 'preserved'):
            apply(**options)
        self.assertEqual(path.read_bytes(), b'local edit')

    def test_conflict_undo_replacement_and_stale_review(self):
        def preview(items, **options):
            return transfer.run(self.config, dict(self.params, **options), self.sync,
                                lambda *args:dict(versions=copy.deepcopy(items)))
        first = change(fx.CHILD,self.name,b'Old\r\nShared\r\nBase\r\nLast',b'New\r\nShared\r\nBase\r\nLast')
        inverse = copy.deepcopy(first)
        inverse['edits'][0]['files'][self.name] = first['edits'][0]['files'][self.name][::-1]
        self.assertEqual(preview([first,inverse])['files'], [])
        self.assertEqual(preview([first, dict(first, number=3)])['diff'], preview([first])['diff'])
        replaced = copy.deepcopy(first)
        replaced['edits'][0]['oid'] = str(uuid4())
        self.assertFalse(preview([replaced])['ready'])
        conflict = change(fx.CHILD,self.name,b'Old\r\nShared\r\nBase\r\nLast',b'Old\r\nShared\r\nConflict\r\nLast')
        self.assertEqual(preview([conflict])['conflicts'], [dict(number=1,path=self.path)])
        with self.assertRaisesRegex(ValueError, 'inputs changed'):
            preview([first], dry_run=False, expected_transfer_sha256=preview([])['transfer_sha256'])
        self.sync.return_value['components'][0]['action']='refresh'
        with self.assertRaisesRegex(ValueError, 'Synchronize'):
            preview([first])

    def test_contract_no_changes_and_no_writes(self):
        def request(**options):
            return agent_cli.validate(dict(schema=1,profile='test',action='workspace.transfer',
                                           params=dict(self.params, **options)))
        for bad in [dict(since=self.params['until']),dict(dry_run=False),dict(task='../other')]:
            with self.assertRaises(agent_cli.CLIError):
                request(**bad)
        with patch.object(agent_cli, 'update_environment',self.sync), patch.object(
                agent_cli,'configuration',return_value=dict(limits={})), patch.object(
                agent_cli,'python_repository_backend',return_value=dict(versions=[])) as fetch:
            result = agent_cli.backend(request(),self.config)
        self.assertEqual(fetch.call_args.args[0]['action'],'transfer.read')
        self.assertEqual(result['diff'],'')
        self.assertFalse(result['applied'])
