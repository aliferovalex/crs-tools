"""Opt-in interactive repository sign-in shared by CLI commands and MCP workers."""
import argparse
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import os
import re
from pathlib import Path
import secrets
import sys
import threading

from crs_tools.agent import config as agent_config
from crs_tools.repository.repository_connection import AuthenticationError, password_digest
from crs_tools.runtime import session_ipc

_command = ContextVar('interactive_command', default=None)


@contextmanager
def command():
    sessions = {}
    token = _command.set(sessions)
    try:
        yield
    finally:
        sessions.clear()
        _command.reset(token)


def identity(settings):
    key = [settings['url'], settings['repository'], settings['username']]
    return hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()


def password_target(document, path, profile):
    settings = agent_config.repository(document, path, profile, require_password=False)
    if settings.get('authentication') == 'interactive':
        agent_config.fail('Interactive profiles do not persist passwords', 'configuration_error')
    name = settings.get('password_env')
    if name and (not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', name)
                 or 'PASSWORD' not in name.upper().split('_')):
        agent_config.fail('Local setup requires a dedicated PASSWORD variable', 'configuration_error')
    profiles = []
    for key, row in document['repositories'].items():
        if not isinstance(row, dict):
            continue
        if name:
            if str(row.get('password_env')).casefold() == name.casefold():
                profiles.append(key)
        elif row.get('authentication') == 'credential_manager':
            other = agent_config.repository(document, path, key, require_password=False)
            if identity(other) == identity(settings):
                profiles.append(key)
    return dict(url=settings['url'], repository=settings['repository'], username=settings['username'],
                operation='save', profiles=profiles, password_env=name)


def set_password(target):
    from crs_tools.runtime import windows_passwords

    if sys.platform != 'win32':
        agent_config.fail('Local password storage requires Windows', 'configuration_error')
    try:
        value = dialog(target, False)
    except Exception:
        agent_config.fail('Local password dialog unavailable', 'password_unavailable')
    if value is None:
        agent_config.fail('Password entry cancelled', 'password_cancelled')
    name = target['password_env']
    result = dict(saved=True, profiles=target['profiles'], restart_required=bool(name))
    try:
        if name:
            notified = windows_passwords.set_environment(name, value)
            return dict(result, storage='user_environment', password_env=name, notified=notified)
        windows_passwords.save(identity(target), target['username'], value)
        return dict(result, storage='credential_manager')
    except (OSError, ValueError):
        agent_config.fail('Cannot confirm local password storage', 'password_unavailable')


def dialog(settings, rejected):
    from tkinter import Tk, simpledialog

    root = Tk()
    try:
        root.withdraw()
        if 'operation' in settings:
            from crs_tools.agent.password_dialog import PasswordDialog
            return PasswordDialog(root, settings).result
        label = 'Вход отклонён. Повторите ввод.\n' if rejected else ''
        label += (f"Адрес: {settings['url']}\nХранилище: {settings['repository']}\n"
                  f"Пользователь: {settings['username']}\nПароль")
        return simpledialog.askstring('CRS Tools', label, parent=root, show='*')
    finally:
        root.destroy()


def _dialog_worker(channel, profile, rejected):
    """Tk must be created and destroyed on the same main thread."""
    with channel:
        try:
            value = dialog(profile, rejected)
            channel.send_bytes(b'' if value is None else password_digest(value).encode('ascii'))
        except (Exception, KeyboardInterrupt):
            return  # EOF, without printing any dialog data.


def prompt(settings, rejected, *, operation=None):
    from multiprocessing import get_context

    ctx = get_context('spawn')
    profile = {k: settings[k] for k in ('url', 'repository', 'username')}
    if operation is not None:
        profile['operation'] = operation
    receive, send = ctx.Pipe(duplex=False)
    with receive, send:
        process = ctx.Process(target=_dialog_worker, args=(send, profile, rejected), daemon=True)
        process.start()
        send.close()
        try:
            if not receive.poll(270):
                raise TimeoutError
            result = receive.recv_bytes(32)
        finally:
            process.join(timeout=1)
            if process.is_alive():
                process.terminate()
                process.join()
            process.close()
    return result.decode('ascii') if result else None


def ask(settings, rejected):
    try:
        digest = prompt(settings, rejected)
        if digest is None:
            return dict(error='authentication_cancelled')
        return dict(ticket=secrets.token_hex(16), digest=digest)
    except Exception:
        return dict(error='authentication_unavailable')


class Session:
    def __init__(self, profiles):
        self.profiles = {identity(profile): profile for profile in profiles}
        self.saved = {}
        self.closed = threading.Event()

    def respond(self, msg):
        key = msg.get('key')
        if not isinstance(key, str) or key not in self.profiles:
            return dict(error='authentication_unavailable')
        if 'discard' in msg:
            if key in self.saved and self.saved[key]['ticket'] == msg['discard']:
                del self.saved[key]
            return {}
        if key not in self.saved:
            result = ask(self.profiles[key], msg.get('rejected') is True)
            if 'error' in result:
                return result
            if self.closed.is_set():
                return dict(error='authentication_cancelled')
            self.saved[key] = result
        return self.saved[key]

    def serve(self, server):
        try:
            while not self.closed.is_set():
                with server.accept() as client:
                    try:
                        if not client.poll(5):
                            continue
                        request = json.loads(client.recv_bytes(512))
                        if request == 'stop':
                            return
                        if isinstance(request, dict):
                            client.send_bytes(json.dumps(self.respond(request)).encode())
                    except (EOFError, OSError, ValueError):
                        continue
        finally:
            self.saved.clear()


@contextmanager
def shared(path, *, mcp=False):
    """Bound the session by the lifetime of the CLI host or the MCP server."""
    path = Path(path).resolve()
    doc = agent_config.document(path)
    profiles = [agent_config.repository(doc, path, name, require_password=False)
                for name, row in doc['repositories'].items()
                if isinstance(row, dict) and row.get('authentication') == 'interactive']
    if not profiles:
        if not mcp:
            agent_config.fail('No interactive profiles', 'configuration_error')
        yield None
        return
    instance = secrets.token_hex(16) if mcp else ''
    name = session_ipc.scope(path, instance)
    session = Session(profiles)
    with session_ipc.listen(name) as server:
        worker = threading.Thread(target=session.serve, args=(server,), daemon=True)
        worker.start()
        try:
            yield instance
        finally:
            session.closed.set()
            if worker.is_alive():
                try:
                    with session_ipc.connect(name) as client:
                        client.send_bytes(b'"stop"')
                except OSError:
                    pass
                worker.join(timeout=2)
            session.saved.clear()


def exchange(settings, **params):
    try:
        try:
            client = session_ipc.connect(settings['auth_scope'])
        except FileNotFoundError:
            if os.environ.get(session_ipc.MCP_SCOPE):
                raise
            # No shared host: cache only until this command returns.
            sessions = _command.get()
            key = identity(settings)
            if sessions is None:
                sessions = {}
            if key not in sessions:
                sessions[key] = Session([settings])
            return sessions[key].respond(dict(key=key, **params))
        with client:
            client.send_bytes(json.dumps(dict(key=identity(settings), **params)).encode())
            if not client.poll(300):
                raise TimeoutError
            return json.loads(client.recv_bytes(512))
    except (OSError, EOFError, ValueError):
        agent_config.fail('Local sign-in session unavailable', 'authentication_unavailable')


def open_session(settings, session_type):
    args = (settings['url'], settings.get('repository'), settings['platform'], settings['username'])
    timeout = settings.get('operation_timeout_seconds', 600)
    if settings.get('authentication') != 'interactive':
        if settings.get('authentication') == 'credential_manager':
            from crs_tools.runtime import windows_passwords
            try:
                password = windows_passwords.read(identity(settings), settings['username'])
            except (OSError, ValueError):
                agent_config.fail('Windows credential unavailable. Use auth.set_password.', 'missing_secret')
        else:
            password = os.environ[settings['password_env']]
        session = session_type(*args, password, timeout)
        session.authenticate()
        return session
    for attempt in range(2):
        result = exchange(settings, rejected=bool(attempt))
        if result.get('error') == 'authentication_cancelled':
            agent_config.fail('Sign-in cancelled', 'authentication_cancelled')
        if 'digest' not in result or 'ticket' not in result:
            agent_config.fail('Local sign-in unavailable', 'authentication_unavailable')
        session = session_type.from_password_digest(*args, result['digest'], timeout)
        try:
            session.authenticate()
            return session
        except AuthenticationError:
            exchange(settings, discard=result['ticket'])
            if attempt:
                raise


def main(args):
    parser = argparse.ArgumentParser(description='Keep interactive sign-in in memory until Enter or Ctrl+C.')
    parser.add_argument('--config', required=True)
    path = parser.parse_args(args).config
    try:
        with shared(path):
            print('CRS session ready. Press Enter to close.', flush=True)
            sys.stdin.readline()
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError):
        print('Cannot start local sign-in session. Check configuration and running sessions.', file=sys.stderr)
        return 1
    return 0
