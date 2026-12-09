"""Exercise the existing OneScript manager against isolated HTTP replies."""

import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from xml.etree import ElementTree as ET

from test_version_labels import OSCRIPT, Q, ROOT


def rejection(message):
    node = ET.Element(Q + 'call_exception')
    node.text = base64.b64encode(message.encode('utf-8')).decode('ascii')
    return node


@unittest.skipUnless(OSCRIPT and Path(OSCRIPT).is_file(), 'OneScript is not installed')
class RepositoryAdminTests(unittest.TestCase):
    def test_manager_uses_native_requests_without_a_live_repository(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                call = ET.fromstring(self.rfile.read(int(self.headers['Content-Length'])))
                requests.append(call)
                reply = ET.Element(Q + 'call_return')
                if call.get('alias') == 'getVersion':
                    reply = rejection('Версия сервера 8.5.1.1529')
                elif call.get('alias') == 'NoRepository':
                    reply = rejection('Хранилище отсутствует')
                payload = ET.tostring(reply, encoding='utf-8')
                self.send_response(200)
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            try:
                result = subprocess.run(
                    [OSCRIPT, str(ROOT / 'tests' / 'check-repository-admin.os'),
                     f'http://127.0.0.1:{server.server_port}/repo.1ccr'],
                    env=dict(os.environ, CRS_IO_PYTHON=sys.executable), cwd=ROOT,
                    capture_output=True, timeout=30)
            finally:
                server.shutdown()
                worker.join()

        stdout = (result.stdout + result.stderr).decode('utf-8', errors='replace')
        self.assertEqual(result.returncode, 0, stdout)
        self.assertIn('Хранилище отсутствует', stdout)
        self.assertEqual([(node.get('name'), node.get('alias'), node.get('version')) for node in requests], [
            ('DevDepotAdmin_openDevDepot', 'getVersion', '0.0.0.0'),
            ('DevDepotAdmin_openDevDepot', 'NoRepository', '8.5.1.1529'),
            ('DevDepotAdmin_createDevDepot', 'Probe', '8.5.1.1529'),
            ('DevDepotAdmin_openDevDepot', 'Probe', '8.5.1.1529'),
        ])
        for call in requests:
            self.assertIsNone(call.find(Q + 'auth'))
            self.assertIsNone(call.find(Q + 'bind'))
            params = call.find(Q + 'params')
            self.assertEqual(params.find(Q + 'alias').get('value'), call.get('alias'))
        create = requests[2].find(Q + 'params')
        self.assertEqual(create.find(Q + 'adminName').get('value'), 'Тест')
        self.assertEqual(create.find(Q + 'adminPassword').get('value'),
                         hashlib.md5('Te!st$&'.encode('utf-16-le'), usedforsecurity=False).hexdigest())
        self.assertEqual(create.find(f'{Q}snapshots/{Q}data').text,
                         (ROOT / 'src/Макеты/createDepot.txt').read_text(encoding='ascii'))
