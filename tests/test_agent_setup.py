"""Isolated client registrations. The only server calls are read-only local probes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_agent_mcp import AUTH, LATEST, ROOT, VERSION, crs_reply, repository_socket
from crs_tools.onboarding import setup as agent_setup
from crs_tools.agent import mcp as agent_mcp


class SetupTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.source=self.root/'profiles.json'
        self.config=self.root/'project'/'crs.config.json'
        self.client=self.root/'agent'/'settings.json'
        self.profile=dict(url='tcp://localhost:1542/sample',platform='8.5.1.1529',
                          username='private-user',password_env='CRS_SETUP_TEST_SECRET')
        self.save()

    def save(self):
        self.source.write_text(json.dumps(dict(schema=1,repositories=dict(lab=self.profile))),encoding='utf-8')

    def launch(self,*args,client='json',expected=0):
        proc=subprocess.run([sys.executable,'-B',str(ROOT/'tools/crs.py'),'setup','--source',str(self.source),
            '--config',str(self.config),'--client',client,'--client-config',str(self.client),
            '--profile','lab',*args],capture_output=True,timeout=40,cwd=self.root,
            env=dict(os.environ,CRS_SETUP_TEST_SECRET='private-value',PYTHONDONTWRITEBYTECODE='1'))
        self.assertNotIn(b'private-',proc.stdout+proc.stderr)
        self.assertEqual(proc.stderr,b'')
        self.assertEqual(proc.returncode,expected,proc.stdout)
        return json.loads(proc.stdout)

    def test_interactive_setup_needs_no_environment_secret(self):
        self.profile.pop('password_env')
        self.profile['authentication'] = 'interactive'
        self.save()
        client = 'codex'
        if sys.version_info < (3, 11):
            report = self.launch('--offline', client='codex', expected=1)
            self.assertEqual(report['error'], 'toml_requires_python_311')
            self.assertFalse(self.client.exists())
            self.assertFalse(self.config.exists())
            client = 'json'
        self.assertTrue(self.launch('--offline', client=client)['ok'])
        data = self.client.read_text(encoding='utf-8')
        self.assertNotIn('CRS_SETUP_TEST_SECRET', data)
        self.assertNotIn('private-value', data)

    def clean_install(self):
        import shutil
        project=self.root/'crs'
        for part in ('src','tools','skills/1c-repository'):
            shutil.copytree(ROOT/part, project/part, ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        env=dict(os.environ,CRS_SETUP_TEST_SECRET='private-value',PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1')
        env.pop('PYTHONPATH',None)
        def call(*args,expected=0):
            result=subprocess.run([sys.executable,'-I','-B',str(project/'tools/crs.py'),*args,
                                   '--config',str(self.config)],capture_output=True,timeout=180,cwd=self.root,env=env)
            self.assertEqual(result.returncode,expected,(result.stdout,result.stderr))
            self.assertNotIn(b'private-',result.stdout+result.stderr)
            return json.loads(result.stdout)
        return call,env

    def test_clean_install_without_user_packages_or_pythonpath(self):
        call,_=self.clean_install()
        self.assertFalse(call('doctor','--json','--offline',expected=1)['ok'])
        self.profile.update(cache_directory='dev/cache',sync_environment='dev')
        self.source.write_text(json.dumps(dict(schema=1,repositories=dict(lab=self.profile),
            environments=dict(dev=dict(git_directory='xml.git',source_directory='dev/src',
                                        configuration='lab',extensions={})))))
        args=['setup','--source',str(self.source),'--client','json','--client-config',str(self.client),
              '--profile','lab','--offline']
        self.assertTrue(call(*args)['ok'])
        self.assertFalse(call(*args)['client_changed'])
        self.assertTrue(call('doctor','--json','--offline')['ok'])
        request=self.root/'request.json'
        request.write_text(json.dumps(dict(schema=1,action='workspace.instructions',profile='dev')))
        self.assertTrue(call('--request',str(request))['ok'])
        selection=self.root/'selection.json'
        selection.write_text(json.dumps({'dev':['unapproved']}))
        failure=call('workspace','bootstrap','--components',str(selection),expected=1)
        self.assertEqual(failure['error'],'invalid_configuration_or_selection')
        self.assertFalse((self.config.parent/'xml.git').exists())

    @unittest.skipUnless(os.environ.get('CRS_IBCMD_TEST_EXE'), 'Set CRS_IBCMD_TEST_EXE')
    def test_installed_server_takes_a_clean_environment_to_a_reviewed_plan(self):
        from xml.etree import ElementTree as ET
        import test_configuration_commit
        import threading
        from crs_tools.cache.shared_native import SharedCache
        from test_repository_xml_view import ReadRepository, Q
        from test_repository_cache import context

        case=test_configuration_commit.CompleteStandaloneTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        state,_=case.cache.load_state()
        repository=ReadRepository(case.objects,case.image,repository_id=state['repository_id'])
        repository.version=state['repository_version']
        version=case.cache.source(dict(state,context=context(case.objects),snapshot_ids=[]))['storage']
        history=ET.parse(ROOT/'tests/fixtures/version_history.xml')
        for field in ('first','verNum'):
            history.find('.//'+Q+field).set('value','1')
        history.find('.//'+Q+'versionID').set('value',repository.version)
        download='DevDepot_devObjectsVersionEx'
        methods=(AUTH,LATEST,'DevDepot_updateInfo','DevDepot_devObjectsStatistic','DevDepot_versionObjects',
                 'DevDepot_updateObjects','UserManager_depotUserByName')
        replies=dict.fromkeys(methods,repository.reply)
        replies['DevDepot_devDepotVersions']=(200,ET.tostring(history.getroot()))
        replies[download]=(200,crs_reply(f'<crs:info><crs:file>{version}</crs:file></crs:info>'))

        call,env=self.clean_install()
        selection=self.root/'selection.json'
        selection.write_text(json.dumps({'dev':[]}))
        setup=('setup','--source',str(self.source),'--client','json','--client-config',str(self.client),'--profile','lab')
        bootstrap=('workspace','bootstrap','--components',str(selection))
        with repository_socket('tcp',replies) as (url,seen):
            self.profile.update(url=url,cache_directory='dev/cache',shared_native_directory='shared',
                                platform=state['platform'],sync_environment='dev')
            self.source.write_text(json.dumps(dict(schema=1,repositories=dict(lab=self.profile),
                runtime=dict(ibcmd=os.environ['CRS_IBCMD_TEST_EXE']),
                environments=dict(dev=dict(git_directory='xml.git',source_directory='dev/src',
                                            configuration='lab',extensions={})))))
            self.assertEqual(call(*setup)['connection'],'ok')
            self.assertTrue(call('doctor','--mode','workspace','--components',str(selection),'--json')['connections_verified'])
            first=call(*bootstrap)['environments'][0]
            self.assertTrue(first['ready'])
            self.assertEqual(first['operation'],'workspace.init')
            self.assertEqual(first['probe'],'closed')
            registered=json.loads(self.client.read_bytes())['mcpServers']['crs-tools']
            with subprocess.Popen([registered['command'],*registered['args']],cwd=self.root,env=env,
                                  stdin=subprocess.PIPE,stdout=subprocess.PIPE) as process:
                watchdog=threading.Timer(360,process.kill)
                watchdog.start()
                try:
                    self.run_task(process,case,call,setup,bootstrap,first['commit'])
                finally:
                    process.stdin.close()
                    process.wait()
                    watchdog.cancel()
                self.assertEqual(process.returncode,0)
            cache=self.config.parent/'dev/cache'
            self.assertTrue(SharedCache(cache,self.config.parent/'shared').exists())
            self.assertFalse((cache/'baselines').exists())
            self.assertFalse(list(cache.rglob('*.cf')))
            calls=[c.get('name') for _,c,_ in seen]
            self.assertEqual(calls.count(download),1)
            self.assertFalse(set(calls)-replies.keys())

    def run_task(self,process,case,call,setup,bootstrap,commit):
        import base64
        import hashlib
        from test_partial_structure_preparation import packet_objects

        def send(method,number,**params):
            message=dict(jsonrpc='2.0',method=method,params=params)
            if number is not None:
                message['id']=number
            process.stdin.write(json.dumps(message).encode()+b'\n')
            process.stdin.flush()
            if number is not None:
                response=json.loads(process.stdout.readline())
                self.assertEqual(response.get('id'),number)
                self.assertIn('result',response)
                return response['result']

        send('initialize',1,protocolVersion=agent_mcp.PROTOCOL,capabilities={},clientInfo=dict(name='test',version='1'))
        send('notifications/initialized',None)
        ids=iter(range(2,30))
        def tool(name,*,profile='dev',**params):
            response=send('tools/call',next(ids),name='crs_'+name,arguments=dict(profile=profile,**params))
            payload=response['structuredContent']
            self.assertTrue(payload['ok'],(name,payload))
            return payload['result']

        path='src/cf/'+case.catalog_path.relative_to(case.working).as_posix()
        task='Demo-1'
        created=tool('workspace_create',task=task,paths=[path],expected_commit=commit)
        entry=Path(created['entry'])
        target=entry/path
        original=target.read_bytes()
        changed=original.replace(b'<Comment/>',b'<Comment>Local task</Comment>',1)
        self.assertNotEqual(original,changed)
        target.write_bytes(changed)
        self.assertFalse(call(*setup)['client_changed'])
        second=call(*bootstrap)['environments'][0]
        self.assertEqual((second['commit'],second['operation'],second['probe']),(commit,'reuse','reuse'))
        self.assertEqual(target.read_bytes(),changed)
        self.assertEqual((self.config.parent/'dev'/path).read_bytes(),original)
        self.assertFalse(tool('workspace_close',task=task)['ready'])
        update=tool('workspace_update',task=task,sync=False)
        self.assertTrue(update['ready'] and update['dry_run'])
        self.assertEqual(update['start_commit'],commit)
        diff=tool('workspace_diff',task=task)
        self.assertTrue(diff['ready'])
        output=self.config.parent/'output'
        result=tool('workspace_prepare',task=task,expected_diff_sha256=diff['diff_sha256'],output_directory=str(output))
        self.assertEqual(result['task_files'],[path.removeprefix('src/cf/')])
        self.assertFalse(result['committed'] or result['captured'])
        plan=tool('changes_plan',profile=result['target_profile'],prepared_directory=result['prepared_directory'],
                  comment='Local onboarding check')
        self.assertFalse(plan['executed'] or plan['committed'] or plan['captured'])
        self.assertTrue(plan['plan']['ready'],plan)
        packet=(output/'packet.bin').read_bytes()
        self.assertEqual(plan['plan']['packet_sha256'],hashlib.sha256(packet).hexdigest())
        self.assertEqual(plan['plan']['target']['repository_id'],case.state['repository_id'])
        sent=packet_objects(dict(data=base64.b64encode(packet)))
        self.assertEqual(set(sent),{case.catalog})
        self.assertIn(b'Local task',sent[case.catalog][1])
        target.write_bytes(original)
        module='Ext/SessionModule.bsl'
        tool('workspace_edit',task=task,paths=['src/cf/'+module])
        session=entry/'src/cf'/module
        source=session.read_bytes()
        session.unlink()
        removal=tool('workspace_prepare',task=task,output_directory=str(self.config.parent/'removed'),
                     expected_diff_sha256=tool('workspace_diff',task=task)['diff_sha256'])
        self.assertEqual(list(removal['plan']['root_resource_removals']),[module])
        self.assertFalse(removal['captured'] or removal['committed'])
        session.write_bytes(source)
        preview=tool('workspace_close',task=task)
        self.assertTrue(preview['ready'])
        self.assertTrue(tool('workspace_close',task=task,expected_task_commit=preview['task_commit'],dry_run=False)['closed'])
        self.assertFalse(entry.exists())

    def test_registers_and_probes_real_read_only_stdio_twice(self):
        self.client.parent.mkdir()
        original=dict(mcpServers=dict(other=dict(command='keep')),extra=[42])
        self.client.write_text(json.dumps(original),encoding='utf-8')
        replies={AUTH:(200,crs_reply('<crs:ok value="true"/>')),
                 LATEST:(200,crs_reply(f'<crs:verID value="{VERSION}"/>'))}
        with repository_socket('tcp',replies) as (url,seen):
            self.profile.update(url=url)
            self.save()
            first=self.launch()
            self.assertTrue(first['config_changed'] and first['client_changed'])
            self.assertEqual(first['tool_count'],len(agent_mcp.tool_definitions()))
            self.assertEqual(first['connection'],'ok')
            before={p:(p.stat().st_mtime_ns,p.read_bytes()) for p in (self.config,self.client)}
            second=self.launch()
            self.assertFalse(second['config_changed'] or second['client_changed'])
            self.assertEqual(before,{p:(p.stat().st_mtime_ns,p.read_bytes()) for p in before})
            self.assertEqual([msg.get('name') for _,msg,_ in seen],[AUTH,LATEST]*2)
        data=json.loads(self.client.read_bytes())
        server=data['mcpServers'].pop('crs-tools')
        self.assertEqual(data,original)
        self.assertFalse(any(arg.startswith('--allow') for arg in server['args']))
        self.assertNotIn(b'private-',self.client.read_bytes())
        self.assertNotIn(b'private-value',self.config.read_bytes())

    @unittest.skipIf(sys.version_info<(3,11),'Standard TOML parser requires Python 3.11')
    def test_codex_preserves_comments_and_adds_optional_rlm_once(self):
        import tomllib
        self.client.parent.mkdir()
        before=b'# unrelated\n[mcp_servers.other]\ncommand="keep"\n'
        self.client.write_bytes(before)
        tool=self.root/'rlm-tools-bsl'
        tool.write_bytes(b'not executed')
        for changed in (True,False):
            report=self.launch('--offline','--rlm-command',str(tool),client='codex')
            self.assertEqual(report['client_changed'],changed)
            self.assertEqual(report['connection'],'skipped')
            self.assertTrue(self.client.read_bytes().startswith(before))
            cfg=tomllib.loads(self.client.read_text(encoding='utf-8'))['mcp_servers']
            self.assertEqual(cfg['crs-tools']['env_vars'],['CRS_SETUP_TEST_SECRET'])
            self.assertEqual(cfg['rlm-tools-bsl']['command'],str(tool))
            self.assertEqual(cfg['other'],dict(command='keep'))

    def test_registered_rlm_uses_bound_index_and_preserves_existing_client(self):
        tool=self.root/'rlm-tools-bsl'
        tool.touch()
        self.profile.update(cache_directory='dev/cache',sync_environment='dev',
                            rlm=dict(directory='dev/src/cf',executable='indexer'))
        doc=dict(schema=1,repositories=dict(lab=self.profile),
                 environments=dict(dev=dict(git_directory='проект с пробелами/xml.git',
                                             source_directory='dev/src',configuration='lab',extensions={})))
        for client in ('json','codex'):
            if client=='codex' and sys.version_info<(3,11):
                continue
            with self.subTest(client=client):
                self.config=self.root/client/'crs.config.json'
                self.client=self.root/client/'settings'
                self.profile['rlm'].pop('index_directory',None)
                if client=='json':
                    self.profile['rlm']['index_directory']='custom/index'
                self.source.write_bytes(agent_setup.encode(doc))
                def register(expected=0):
                    return self.launch('--offline','--rlm-command',str(tool),client=client,expected=expected)
                self.assertTrue(register()['client_changed'])
                before=self.client.read_bytes()
                if client=='codex':
                    import tomllib
                    servers=tomllib.loads(before.decode())['mcp_servers']
                    index=self.config.parent/'проект с пробелами/shared/rlm/index'
                else:
                    servers=json.loads(before)['mcpServers']
                    index=self.config.parent/'custom/index'
                self.assertEqual(servers['rlm-tools-bsl']['env'],{'RLM_INDEX_DIR':str(index)})
                self.assertNotIn('env',servers['crs-tools'])
                self.assertFalse(register()['client_changed'])
                self.client.write_bytes(before.replace(b'RLM_INDEX_DIR',b'OTHER_SETTING'))
                conflict=self.client.read_bytes()
                self.assertEqual(register(1)['error'],'settings_conflict')
                self.assertEqual(self.client.read_bytes(),conflict)
                self.assertFalse(index.exists())

    @unittest.skipIf(sys.version_info<(3,11),'Standard TOML parser requires Python 3.11')
    def test_codex_timeout_covers_the_longest_index_and_preserves_user_settings(self):
        import tomllib
        rlm=dict(directory='src/cf',executable='indexer',index_directory='index')
        other=dict(self.profile, rlm=dict(rlm, timeout_seconds=8300))
        self.profile['rlm']=rlm
        self.source.write_text(json.dumps(dict(schema=1,repositories=dict(lab=self.profile,other=other))))
        report=self.launch('--offline',client='codex')
        self.assertEqual(report['recommended_tool_timeout_sec'],9260)
        text=self.client.read_text(encoding='utf-8')
        self.assertEqual(tomllib.loads(text)['mcp_servers']['crs-tools']['tool_timeout_sec'],9260)
        for seconds,expected in [(9260,0),(10000,0),(960,1)]:
            with self.subTest(seconds=seconds):
                self.client.write_text(text.replace('tool_timeout_sec = 9260','tool_timeout_sec = '+str(seconds)))
                before=self.client.read_bytes()
                if expected:
                    self.config.unlink()
                result=self.launch('--offline',client='codex',expected=expected)
                self.assertEqual(before,self.client.read_bytes())
                if expected:
                    self.assertFalse(self.config.exists())
                    self.assertEqual(result['error'],'client_timeout_too_short')
                    self.assertEqual(result['recommended_tool_timeout_sec'],9260)
                else:
                    self.assertFalse(result['client_changed'])

    def test_json_recommends_index_timeout_without_adding_client_specific_keys(self):
        self.profile['rlm']=dict(directory='src/cf',executable='indexer',index_directory='index')
        self.save()
        report=self.launch('--offline')
        self.assertEqual(report['recommended_tool_timeout_sec'],8160)
        server=json.loads(self.client.read_bytes())['mcpServers']['crs-tools']
        self.assertEqual(set(server),{'command','args'})

    def test_settings_conflict_or_literal_password_does_not_publish(self):
        self.client.parent.mkdir()
        before=b'{"mcpServers":{"crs-tools":{"command":"keep"}}}'
        self.client.write_bytes(before)
        result=self.launch('--offline',expected=1)
        self.assertEqual(result['error'],'settings_conflict')
        self.assertFalse(self.config.exists())
        self.profile['password']='private-value'
        self.save()
        self.assertEqual(self.launch('--offline',expected=1)['error'],'invalid_settings')
        self.assertFalse(self.config.exists())
        self.assertEqual(self.client.read_bytes(),before)

    def test_existing_settings_and_task_survive_interruption_and_retry(self):
        self.config.parent.mkdir()
        task=self.config.parent/'tasks'/'keep'
        task.mkdir(parents=True)
        (task/'work').write_bytes(b'kept')
        base=dict(schema=1,repositories=dict(other=dict(self.profile,url='tcp://localhost/other')))
        self.config.write_text(json.dumps(base),encoding='utf-8')
        with patch.object(agent_setup,'stdio_probe',side_effect=OSError('private-value')):
            result=agent_setup.setup(self.config,self.client,'json','lab',source=self.source)
        self.assertFalse(result['ok'])
        self.assertEqual(result['error'],'mcp_check_failed')
        self.assertFalse(self.launch('--offline')['config_changed'])
        self.assertEqual(json.loads(self.config.read_bytes())['repositories']['other'],base['repositories']['other'])
        before=self.config.read_bytes()
        self.profile['url']='tcp://localhost/different'
        self.save()
        self.assertEqual(self.launch('--offline',expected=1)['error'],'settings_conflict')
        self.assertEqual(self.config.read_bytes(),before)
        self.assertEqual((task/'work').read_bytes(),b'kept')
