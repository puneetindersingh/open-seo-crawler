#!/usr/bin/env python3
"""The optional password for other devices, offline.

    python3 tests/test_password.py

Uses a temporary password file, so a real one is left alone.
"""
import base64
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import agent_tools as at  # noqa: E402
import app as crawler  # noqa: E402
import osc  # noqa: E402

PW = 'pässword: 1'


def basic(password):
    return {'Authorization': 'Basic ' + base64.b64encode(f'me:{password}'.encode()).decode()}


class PasswordTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.object(at, 'PASSWORD_FILE', os.path.join(tmp.name, 'pw')),
                  mock.patch.object(crawler.time, 'sleep')):
            p.start()
            self.addCleanup(p.stop)
        self.client = crawler.app.test_client()

    def get(self, addr='192.0.2.20', host='192.0.2.5:5002', path='/mcp-setup', method='GET', **headers):
        return self.client.open(path, method=method, base_url=f'http://{host}', headers=headers,
                                environ_overrides={'REMOTE_ADDR': addr}).status_code

    def test_off_by_default(self):
        self.assertEqual(self.get(), 200)

    def test_other_devices_need_it(self):
        at.write_password(PW)
        self.assertEqual(self.get(), 401)
        self.assertEqual(self.get(**basic('wrong')), 401)
        self.assertEqual(self.get(Authorization='Bearer x'), 401)
        self.assertEqual(self.get(Authorization='Basic !!'), 401)
        self.assertEqual(self.get(**basic(PW)), 200)

    def test_every_route_is_covered(self):
        at.write_password(PW)
        for path, method in (('/', 'GET'), ('/static/script.js', 'GET'), ('/crawl/list', 'GET'),
                             ('/update', 'POST'), ('/restart', 'POST'), ('/crawl', 'POST'),
                             ('/crawl/delete', 'POST')):
            self.assertEqual(self.get(path=path, method=method), 401, path)

    def test_this_machine_is_not_asked(self):
        at.write_password(PW)
        for host in ('localhost:5002', '127.0.0.1:5002'):
            self.assertEqual(self.get(addr='127.0.0.1', host=host), 200)

    def test_loopback_that_is_not_local(self):
        at.write_password(PW)
        self.assertEqual(self.get(addr='127.0.0.1', host='crawler.example.com'), 401)
        for h in ('X-Forwarded-For', 'X-Real-IP', 'Forwarded', 'Via'):
            self.assertEqual(self.get(addr='127.0.0.1', host='localhost:5002', **{h: '203.0.113.9'}), 401, h)

    def test_forged_header_from_another_device(self):
        at.write_password(PW)
        self.assertEqual(self.get(host='localhost:5002', **{'X-Forwarded-For': '127.0.0.1'}), 401)

    def test_unreadable_file_stays_shut(self):
        with mock.patch.object(at, 'read_password', side_effect=PermissionError('no')):
            self.assertEqual(self.get(), 503)
            self.assertEqual(self.get(addr='127.0.0.1', host='localhost:5002'), 200)

    def test_cli(self):
        with mock.patch('getpass.getpass', side_effect=[PW, 'other']):
            self.assertEqual(osc.main(['password']), 2)
        self.assertEqual(at.read_password(), '')
        with mock.patch('getpass.getpass', return_value=PW):
            self.assertEqual(osc.main(['password']), 0)
        self.assertEqual(at.read_password(), PW)
        if os.name == 'posix':
            self.assertEqual(os.stat(at.PASSWORD_FILE).st_mode & 0o777, 0o600)
        self.assertEqual(osc.main(['password', '--off']), 0)
        self.assertEqual(self.get(), 200)

    def test_client_sends_it(self):
        from werkzeug.serving import make_server
        at.write_password(PW)
        srv = make_server('127.0.0.1', 0, crawler.app, threaded=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        with mock.patch.object(crawler, '_from_this_machine', return_value=False):
            env = {'OSC_URL': f'http://127.0.0.1:{srv.port}'}
            with mock.patch.dict(os.environ, {**env, 'OSC_PASSWORD': PW}):
                self.assertIn('server_exists', at._get_json('/mcp-setup'))
            with mock.patch.dict(os.environ, {**env, 'OSC_PASSWORD': ''}):
                with self.assertRaisesRegex(at.ToolError, 'OSC_PASSWORD'):
                    at._get_json('/mcp-setup')


if __name__ == '__main__':
    unittest.main()
