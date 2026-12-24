"""Exercise real Tk widgets with synthetic clipboard reads and no visible window."""

import ctypes
import json
import os
import sys
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from crs_tools.agent import auth, cli, mcp
from crs_tools.runtime import windows_passwords as win
from crs_tools.repository.repository_connection import password_digest


TARGET = dict(operation='create', url='tcp://localhost/example', repository='example', username='target')


class PasswordWorkerTests(unittest.TestCase):
    def test_only_digest_crosses_worker_channel_and_cancel_is_distinct(self):
        for answer in ('Тест ! $ [  ', '', None):
            channel = MagicMock()
            with patch.object(auth, 'dialog', return_value=answer):
                auth._dialog_worker(channel, TARGET, False)
            channel.send_bytes.assert_called_once_with(
                b'' if answer is None else password_digest(answer).encode('ascii'))


class PasswordDialogTests(unittest.TestCase):
    def setUp(self):
        try:
            import tkinter as tk
            from crs_tools.agent.password_dialog import PasswordDialog
        except ImportError as error:
            self.skipTest(str(error))
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(root.destroy)
        root.withdraw()
        # Build the same controls without opening a modal window or taking focus.
        self.dialog = PasswordDialog.__new__(PasswordDialog)
        self.root = root
        self.dialog.target = TARGET
        self.dialog.body(root)
        self.first, self.second = self.dialog.fields
        self.text = '  Пароль ! $ [ é  '

    def test_persistent_save_needs_separate_confirmation(self):
        from crs_tools.agent.password_dialog import PasswordDialog
        dialog = PasswordDialog.__new__(PasswordDialog)
        dialog.target = dict(TARGET, operation='save', profiles=['test'], password_env='CRS_TEST_PASSWORD')
        dialog.body(self.root)
        for field in dialog.fields:
            field.insert(0, self.text)
        self.assertFalse(dialog.validate())
        dialog.confirm_save.set(True)
        self.assertTrue(dialog.validate())

    def test_button_menu_and_shortcuts_use_the_selected_field(self):
        import tkinter as tk
        dialog = self.dialog
        self.assertEqual(self.first.cget('show'), '*')
        with patch.object(tk.Misc, 'clipboard_get', return_value=self.text) as clipboard:
            dialog.buttons[0].invoke()
            self.assertEqual(self.first.get(), self.text)
            self.assertFalse(dialog.validate())
            menu, = self.second.winfo_children()
            menu.invoke(0)
            self.assertTrue(dialog.validate())
            self.first.selection_range(0, 'end')
            self.first.event_generate('<<Paste>>')
            self.second.selection_range(0, 'end')
            self.assertEqual(dialog._shortcut(SimpleNamespace(widget=self.second, keycode=0x56)), 'break')
            self.assertEqual(clipboard.call_count, 4)
            self.assertTrue(dialog.validate())
            dialog.apply()
            self.assertEqual(dialog.result, self.text)
        dialog.visible.set(True)
        dialog._visibility()
        self.assertTrue(all(not f.cget('show') for f in dialog.fields))

    def test_invalid_clipboard_does_not_replace_text_and_empty_is_explicit(self):
        import tkinter as tk
        dialog = self.dialog
        self.assertFalse(dialog.validate())
        self.first.insert(0, self.text)
        self.first.selection_range(0, 'end')
        with patch.object(self.first, 'clipboard_get', side_effect=[tk.TclError(), '', 'line\nnext']):
            for _ in range(3):
                dialog.buttons[0].invoke()
                self.assertEqual(self.first.get(), self.text)
                self.assertTrue(dialog.message.get())
        dialog.empty.set(True)
        dialog._toggle_empty()
        self.assertTrue(dialog.validate())
        self.assertTrue(all(f.instate(['disabled']) and not f.get() for f in dialog.fields))
        dialog.apply()
        self.assertEqual(dialog.result, '')
        dialog.empty.set(False)
        dialog._toggle_empty()
        self.assertFalse(dialog.validate())


class LocalPasswordTests(unittest.TestCase):
    def setUp(self):
        self.path = Path('mock-config.json').resolve()
        self.profile = dict(url='tcp://localhost:1542/Test', platform='8.5.1.1529',
                            username='reader', authentication='credential_manager')
        self.document = dict(schema=1, repositories=dict(
            local=self.profile, shared=self.profile, other=dict(self.profile, username='other')))
        self.secret = ' Синтетический пароль ! $ '
        for owner, attr in ((win, 'save'), (win, 'read'), (win, 'set_environment'), (auth, 'dialog')):
            replacement = patch.object(owner, attr)
            setattr(self, attr, replacement.start())
            self.addCleanup(replacement.stop)
        self.dialog.return_value = self.secret
        self.read.return_value = self.secret
        self.set_environment.return_value = True

    def call(self, **params):
        request = cli.validate(dict(schema=1, action='auth.set_password', profile='local', params=params))
        target = cli.configuration(str(self.path), 'local', request['action'], params, document=self.document)
        with patch.object(auth.sys, 'platform', 'win32'), patch.object(
                auth, 'open_session', side_effect=AssertionError('No connection')):
            return cli.run_configured(request, target)

    def test_manager_uses_scoped_target_without_environment_or_json_secret(self):
        result = self.call(execute=True)
        self.assertEqual(result['profiles'], ['local', 'shared'])
        self.assertFalse(result['restart_required'])
        self.assertNotIn(self.secret, json.dumps(result, ensure_ascii=False))
        self.assertNotIn(password_digest(self.secret), json.dumps(result))
        self.set_environment.assert_not_called()
        settings = cli.configuration(str(self.path), 'local', 'connect', {}, document=self.document)
        self.save.assert_called_once_with(auth.identity(settings), 'reader', self.secret)
        factory = Mock()
        auth.open_session(settings, factory)
        self.read.assert_called_once_with(auth.identity(settings), 'reader')
        self.assertEqual(factory.call_args.args[4], self.secret)
        factory.return_value.authenticate.assert_called_once()
        self.read.side_effect = OSError(self.secret)
        with self.assertRaises(cli.CLIError) as failed:
            auth.open_session(settings, factory)
        self.assertEqual(failed.exception.code, 'missing_secret')
        self.assertNotIn(self.secret, str(failed.exception))
        self.assertEqual(factory.call_count, 1)

    def test_environment_target_is_fixed_by_profile_and_may_be_missing(self):
        del self.profile['authentication']
        self.profile['password_env'] = 'SYNTHETIC_CRS_PASSWORD'
        with patch.dict(os.environ):
            os.environ.pop('SYNTHETIC_CRS_PASSWORD', None)
            result = self.call(execute=True)
            self.assertNotIn('SYNTHETIC_CRS_PASSWORD', os.environ)
        self.assertEqual(result['profiles'], ['local', 'shared'])
        self.assertEqual(result['storage'], 'user_environment')
        self.assertTrue(result['restart_required'])
        self.set_environment.assert_called_once_with('SYNTHETIC_CRS_PASSWORD', self.secret)
        self.save.assert_not_called()

    def test_rejects_ambiguous_or_unsafe_storage_before_dialog(self):
        tool = mcp.tool_definitions()['crs_auth_set_password']
        self.assertTrue(tool['annotations']['destructiveHint'])
        self.assertFalse(tool['annotations']['readOnlyHint'])
        for params in ({}, dict(execute=1), dict(execute=True, password_env='PATH'),
                       dict(execute=True, password=self.secret)):
            with self.assertRaises(cli.CLIError):
                self.call(**params)
        self.profile['password_env'] = 'PATH'
        with self.assertRaises(cli.CLIError):
            self.call(execute=True)
        del self.profile['authentication']
        with self.assertRaises(cli.CLIError):
            self.call(execute=True)
        self.dialog.assert_not_called()
        self.set_environment.assert_not_called()
        self.save.assert_not_called()

    def test_cancel_does_not_save_or_fall_back(self):
        self.dialog.return_value = None
        with self.assertRaises(cli.CLIError) as failed:
            self.call(execute=True)
        self.assertEqual(failed.exception.code, 'password_cancelled')
        self.set_environment.assert_not_called()
        self.save.assert_not_called()


class WindowsBindingsTests(unittest.TestCase):
    def test_environment_uses_current_user_and_notifies_without_secret(self):
        registry = MagicMock()
        key = registry.OpenKey.return_value.__enter__.return_value
        notify = Mock(return_value=1)
        with patch.dict(sys.modules, winreg=registry), patch.object(
                win.ct, 'WinDLL', create=True, return_value=SimpleNamespace(SendMessageTimeoutW=notify)):
            self.assertTrue(win.set_environment('CRS_TEST_PASSWORD', 'synthetic secret'))
        registry.OpenKey.assert_called_once_with(registry.HKEY_CURRENT_USER, 'Environment', 0,
                                                 registry.KEY_SET_VALUE)
        registry.SetValueEx.assert_called_once_with(key, 'CRS_TEST_PASSWORD', 0, registry.REG_SZ,
                                                   'synthetic secret')
        self.assertNotIn('synthetic secret', str(notify.call_args))

    def test_credential_roundtrip_in_fake_api(self):
        key = 'synthetic'
        with patch.object(win, '_api') as api:
            stub = api.return_value
            for value in (' пароль ! $ 🍃 ', ''):
                def write(pointer, flags):
                    record = pointer._obj
                    self.assertEqual(record.TargetName, 'CRS Tools/' + key)
                    self.assertEqual(record.UserName, 'reader')
                    self.assertEqual(record.Persist, 2)
                    self.assertEqual(ctypes.string_at(record.CredentialBlob, record.CredentialBlobSize),
                                     value.encode('utf-16-le'))
                    return True

                data = ctypes.create_string_buffer(value.encode('utf-16-le'))
                saved = win._Credential(Type=1, UserName='reader', CredentialBlob=ctypes.addressof(data),
                                        CredentialBlobSize=ctypes.sizeof(data) - 1)

                def read(target, kind, flags, destination):
                    self.assertEqual(target, 'CRS Tools/' + key)
                    ctypes.cast(destination, ctypes.POINTER(ctypes.POINTER(win._Credential)))[0] = ctypes.pointer(saved)
                    return True

                stub.CredWriteW.side_effect = write
                stub.CredReadW.side_effect = read
                win.save(key, 'reader', value)
                self.assertEqual(win.read(key, 'reader'), value)
                with self.assertRaises(OSError):
                    win.read(key, 'wrong')
            self.assertEqual(stub.CredFree.call_count, 4)
