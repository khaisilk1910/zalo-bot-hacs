"""Standalone protocol tests (no running Home Assistant or Zalo required)."""
from __future__ import annotations

import ast
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import requests

INIT = Path(__file__).resolve().parents[1] / 'custom_components' / 'zalo_bot' / '__init__.py'


def load_transport():
    """Load only the client class, avoiding unavailable Home Assistant imports."""
    module = ast.parse(INIT.read_text())
    selected = [node for node in module.body if isinstance(node, (ast.ClassDef, ast.FunctionDef))
                and node.name in {'TimeoutSession', 'target_path_is_text_send'}]
    assert len(selected) == 2
    namespace = {
        'requests': requests, 'threading': threading, 'time': time, 'urlsplit': urlsplit,
        'normalize_zalo_json_payload': lambda value: value,
        'HTTPAdapter': requests.adapters.HTTPAdapter,
        'uuid': uuid, 'logging': logging,
        'log_event': lambda *args, **kwargs: None,
        'safe_text': lambda value: str(value),
        'payload_summary': lambda data: {},
    }
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(INIT), 'exec'), namespace)
    return namespace['TimeoutSession'], namespace['target_path_is_text_send']


class Response:
    def __init__(self, status, body, text=''):
        self.status_code = status
        self.body = body
        self.text = text
        self.reason = 'failure'
        self.headers = {}
        self.closed = False

    def json(self):
        return self.body

    def close(self):
        self.closed = True


class TestTransport(unittest.TestCase):
    def test_timeout_and_error_contract(self):
        Transport, is_text = load_transport()
        self.assertTrue(is_text('http://localhost:3000/api/sendMessageByAccount'))
        self.assertFalse(is_text('http://localhost:3000/api/accounts'))
        calls = []

        def fake_request(_session, method, url, **kwargs):
            calls.append((method, url, kwargs))
            if url.endswith('/api/login'):
                return Response(200, {'success': True})
            return Response(422, {'code': 'ZALO_RECIPIENT_REJECTED', 'error': 'Không thể nhận tin nhắn từ bạn.'})

        with patch.object(requests.Session, 'request', fake_request):
            with Transport('http://localhost:3000', 'admin', 'secret') as session:
                with self.assertRaises(requests.HTTPError) as caught:
                    session.post('http://localhost:3000/api/sendMessageByAccount', json={
                        'message': {'msg': 'test'}, 'threadId': '8606394172334558469'})
                self.assertEqual(caught.exception.response.status_code, 422)
                self.assertIn('ZALO_RECIPIENT_REJECTED', str(caught.exception))
        self.assertEqual(len([x for x in calls if x[1].endswith('/api/login')]), 1)
        self.assertEqual(calls[-1][2]['timeout'], (3.0, 25.0))

    def test_concurrent_requests_use_one_login_and_serialize_cookies(self):
        Transport, _ = load_transport()
        counts = {'active': 0, 'peak': 0, 'login': 0}
        lock = threading.Lock()

        def fake_request(_session, method, url, **kwargs):
            with lock:
                counts['active'] += 1
                counts['peak'] = max(counts['peak'], counts['active'])
                if url.endswith('/api/login'):
                    counts['login'] += 1
            time.sleep(0.005)
            with lock:
                counts['active'] -= 1
            return Response(200, {'success': True})

        with patch.object(requests.Session, 'request', fake_request):
            with Transport('http://localhost:3000', 'admin', 'secret') as session:
                with ThreadPoolExecutor(max_workers=8) as pool:
                    results = list(pool.map(lambda _: session.get('http://localhost:3000/api/accounts'), range(8)))
        self.assertEqual(counts['login'], 1)
        self.assertEqual(counts['peak'], 1)
        self.assertEqual(len(results), 8)

    def test_no_network_await_in_config_entry_setup(self):
        tree = ast.parse(INIT.read_text())
        setup = next(node for node in tree.body
                     if isinstance(node, ast.AsyncFunctionDef) and node.name == 'async_setup_entry')
        source = ast.get_source_segment(INIT.read_text(), setup)
        self.assertNotIn('session.authenticate(', source)
        self.assertNotIn('requests.get(', source)
        self.assertNotIn('requests.post(', source)
        self.assertIn('await hass.config_entries.async_forward_entry_setups', source)


if __name__ == '__main__':
    unittest.main()
