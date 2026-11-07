"""Deterministic connectivity regression tests without a running HA instance."""
from __future__ import annotations

import ast
import asyncio
from datetime import UTC, datetime, timedelta
import hashlib
import logging
from pathlib import Path
import unittest

import aiohttp

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / 'custom_components' / 'zalo_bot' / 'binary_sensor.py'


class DummyCoordinator:
    def __class_getitem__(cls, item):
        return cls

    def __init__(self, hass, logger, *, name, update_interval, always_update):
        self.hass = hass
        self.name = name
        self.update_interval = update_interval
        self.always_update = always_update


class Response:
    def __init__(self, status, payload=None, error=None):
        self.status = status
        self.payload = payload
        self.error = error

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def json(self, **_kwargs):
        if self.error:
            raise self.error
        return self.payload


class Session:
    def __init__(self, gets, posts):
        self.gets = list(gets)
        self.posts = list(posts)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(('GET', url))
        return self.gets.pop(0)

    def post(self, url, **kwargs):
        self.calls.append(('POST', url))
        return self.posts.pop(0)


def load_coordinator(session):
    """AST isolation keeps these tests runnable even outside Home Assistant."""
    tree = ast.parse(MODULE.read_text(encoding='utf-8'))
    classes = [n for n in tree.body if isinstance(n, ast.ClassDef)
               and n.name == 'ZaloLoginCoordinator']
    assert len(classes) == 1
    namespace = {
        'DataUpdateCoordinator': DummyCoordinator,
        'Any': object,
        'HomeAssistant': object,
        'aiohttp': aiohttp,
        'async_create_clientsession': lambda hass, **kw: session,
        'datetime': datetime,
        'UTC': UTC,
        'logging': logging,
        '_LOGGER': logging.getLogger('test_zalo'),
        'fingerprint': lambda x: hashlib.sha256(str(x).encode()).hexdigest()[:12],
        'log_event': lambda *args, **kwargs: None,
        '_EMPTY': {'logged_in': False, 'total': 0, 'accounts': []},
    }
    exec(compile(ast.Module(body=classes, type_ignores=[]), str(MODULE), 'exec'), namespace)
    return namespace['ZaloLoginCoordinator'](None, 'http://localhost:3000', 'admin', 'secret')


class TestCoordinator(unittest.IsolatedAsyncioTestCase):
    async def test_valid_accounts_with_large_id_does_not_expose_identity(self):
        source = Session(
            [Response(200), Response(200, {
                'success': True, 'total': '1',
                'data': [{'ownId': '8606394172334558469', 'accessToken': 'SENSITIVE'}],
            })],
            [Response(200, {'success': True})],
        )
        co = load_coordinator(source)
        self.assertFalse(co.has_checked)
        result = await co._async_update_data()
        self.assertTrue(co.server_reachable)
        self.assertTrue(co.accounts_available)
        self.assertTrue(result['logged_in'])
        self.assertEqual(result['total'], 1)
        self.assertEqual(len(result['accounts']), 1)
        self.assertNotIn('SENSITIVE', str(result))
        self.assertNotIn('8606394172334558469', str(result))
        self.assertTrue(co.always_update)
        self.assertEqual([x[0] for x in source.calls], ['GET', 'POST', 'GET'])

    async def test_http_error_keeps_server_online_but_accounts_unavailable(self):
        co = load_coordinator(Session(
            [Response(200), Response(503)], [Response(200, {'success': True})]
        ))
        result = await co._async_update_data()
        self.assertEqual(result['total'], 0)
        self.assertTrue(co.server_reachable)
        self.assertFalse(co.accounts_available)
        self.assertEqual(co.last_error, 'accounts_http_503')

    async def test_invalid_api_count_unavailable_instead_of_fake_zero(self):
        co = load_coordinator(Session(
            [Response(200), Response(200, {
                'success': True, 'data': [{'ownId': '1'}], 'total': 0,
            })], [Response(200, {'success': True})]
        ))
        await co._async_update_data()
        self.assertFalse(co.accounts_available)
        self.assertEqual(co.last_error, 'accounts_count_mismatch')

    async def test_expired_cookie_reauthenticates_exactly_once(self):
        co = load_coordinator(Session(
            [Response(200), Response(401), Response(200, {
                'success': True, 'data': [], 'total': 0,
            })], [Response(200, {'success': True}), Response(200, {'success': True})]
        ))
        data = await co._async_update_data()
        self.assertTrue(co.accounts_available)
        self.assertEqual(data['total'], 0)
        self.assertEqual(len([x for x in co.session.calls if x[0] == 'POST']), 2)

    async def test_offline_does_not_attempt_login(self):
        source = Session([Response(503)], [])
        co = load_coordinator(source)
        await co._async_update_data()
        self.assertFalse(co.server_reachable)
        self.assertFalse(co.accounts_available)
        self.assertEqual(co.last_error, 'health_http_503')
        self.assertEqual(len(source.calls), 1)

    async def test_json_failure_makes_account_state_unavailable(self):
        co = load_coordinator(Session(
            [Response(200), Response(200, error=ValueError('bad json'))],
            [Response(200, {'success': True})],
        ))
        await co._async_update_data()
        self.assertFalse(co.accounts_available)
        self.assertEqual(co.last_error, 'accounts_ValueError')


if __name__ == '__main__':
    unittest.main()
