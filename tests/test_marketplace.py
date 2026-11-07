"""Marketplace, HA config-flow, translations and safe diagnostics tests."""
from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import requests
import yaml

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION = ROOT / 'custom_components' / 'zalo_bot'


def load_flow_helpers():
    source = ast.parse((INTEGRATION / 'config_flow.py').read_text())
    nodes = [n for n in source.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))
             and n.name in {'_normalize_server_url', '_validate_connection',
                            'CannotConnect', 'InvalidAuth'}]
    namespace = {'urlsplit': urlsplit, 'requests': requests, 'REQUEST_TIMEOUT': 10}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), '<config helpers>', 'exec'), namespace)
    return namespace


class TestMarketplace(unittest.TestCase):
    def test_current_marketplace_manifest(self):
        manifest = json.loads((INTEGRATION / 'manifest.json').read_text())
        hacs = json.loads((ROOT / 'hacs.json').read_text())
        self.assertEqual(manifest['domain'], 'zalo_bot')
        self.assertEqual(manifest['categories'], ['messaging_notifications.chat_apps'])
        self.assertTrue(manifest['config_flow'])
        self.assertEqual(hacs['homeassistant'], '2026.11.0')
        self.assertTrue(hacs['zip_release'])
        self.assertEqual(hacs['filename'], 'zalo_bot.zip')
        self.assertTrue(hacs['hide_default_branch'])
        const = (INTEGRATION / 'const.py').read_text()
        self.assertIn(f'INTEGRATION_VERSION = "{manifest["version"]}"', const)

    def test_all_actions_have_ui_schema_and_translation(self):
        services = yaml.safe_load((INTEGRATION / 'services.yaml').read_text())
        source = ast.parse((INTEGRATION / '__init__.py').read_text())
        declarations = next(n.value for n in source.body if isinstance(n,ast.Assign)
                            and any(isinstance(t,ast.Name) and t.id=='SERVICE_DEFINITIONS'
                                    for t in n.targets))
        declared = {item.elts[0].value for item in declarations.elts}
        self.assertEqual(len(services), 107)
        self.assertEqual(declared, set(services))
        for locale in ('en','vi'):
            data = json.loads((INTEGRATION / 'translations' / f'{locale}.json').read_text())
            self.assertEqual(set(services), set(data['services']))
            for name, spec in services.items():
                self.assertTrue(spec['name'], name)
                self.assertTrue(spec['description'], name)
                self.assertIn('fields', spec, name)
            self.assertIn('binary_sensor', data['entity'])
        self.assertEqual(
            json.loads((INTEGRATION / 'strings.json').read_text()),
            json.loads((INTEGRATION / 'translations/en.json').read_text()),
        )

    def test_setup_does_not_make_network_request_or_authenticate(self):
        source = (INTEGRATION / '__init__.py').read_text()
        tree = ast.parse(source)
        func = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef)
                    and n.name == 'async_setup_entry')
        names = [n.func.attr for n in ast.walk(func) if isinstance(n,ast.Call)
                 and isinstance(n.func,ast.Attribute)]
        self.assertNotIn('authenticate', names)
        self.assertNotIn('post', names)
        self.assertIn('async_forward_entry_setups', names)
        self.assertIn('async_get_or_create_from_info', names)
        self.assertFalse(any(isinstance(n, ast.Return) for n in ast.walk(func)))

    def test_diagnostics_redaction_helpers(self):
        import importlib.util
        file = INTEGRATION / 'diagnostics.py'
        spec = importlib.util.spec_from_file_location('standalone_zalo_diagnostics', file)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        original = 'password=VERYSECRET user@example.org https://example.com/secret ID=8606394172334558469'
        redacted = module.safe_text(original)
        self.assertNotIn('VERYSECRET', redacted)
        self.assertNotIn('user@example.org', redacted)
        self.assertNotIn('example.com', redacted)
        self.assertNotIn('8606394172334558469', redacted)
        summary = module.payload_summary({
            'thread_id': '8606394172334558469',
            'message': 'private message body',
            'account_selection': 'account-secret',
            'password': 'VERYSECRET',
        })
        self.assertEqual(summary['message_chars'], len('private message body'))
        self.assertIn('thread_id_hash', summary)
        self.assertNotIn('VERYSECRET', str(summary))
        self.assertNotIn('private message body', str(summary))

    def test_options_flow_does_not_prefill_secret(self):
        source = (INTEGRATION / 'config_flow.py').read_text()
        options = source.split('class OptionsFlowHandler',1)[1]
        self.assertIn('vol.Optional(vol.Secret(CONF_PASSWORD))', options)
        self.assertNotIn('default=values.get(CONF_PASSWORD', options)
        self.assertIn('password = user_input.get(CONF_PASSWORD) or current.get(CONF_PASSWORD', options)

    def test_release_tag_is_not_rewritten(self):
        workflow = (ROOT / '.github/workflows/validate-marketplace.yml').read_text()
        self.assertNotIn('git push -f', workflow)
        self.assertIn('hacs/action@main', workflow)
        self.assertIn('home-assistant/actions/hassfest@master', workflow)

    def test_config_url_and_login_errors(self):
        ns = load_flow_helpers()
        normalize = ns['_normalize_server_url']
        self.assertEqual(normalize('192.168.1.10:3000'), 'http://192.168.1.10:3000')
        self.assertEqual(normalize('https://example.com/'), 'https://example.com')
        for invalid in ('https://name:secret@example.com',
                        'https://host:99999', 'http://host/path', 'http://host?secret=123'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                normalize(invalid)

        resp = SimpleNamespace(status_code=200, json=lambda: {'success': True})
        with patch.object(requests, 'post', return_value=resp) as post:
            ns['_validate_connection']('http://localhost:3000', 'admin', 'pw')
            self.assertFalse(post.call_args.kwargs['allow_redirects'])
        bad = SimpleNamespace(status_code=403, json=lambda: {'success': False})
        with patch.object(requests, 'post', return_value=bad):
            with self.assertRaises(ns['InvalidAuth']):
                ns['_validate_connection']('http://localhost:3000', 'admin', 'pw')


class TestDiagnostics(unittest.IsolatedAsyncioTestCase):
    async def test_diagnostics_does_not_leak_credentials_or_accounts(self):
        tree = ast.parse((INTEGRATION / 'diagnostics.py').read_text())
        func = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef)
                    and n.name == 'async_get_config_entry_diagnostics')
        # Inject constants without importing Home Assistant during isolated testing.
        func.body = [n for n in func.body if not isinstance(n, ast.ImportFrom)
                     or n.level == 0]
        ns = {
            'Any': object,
            'fingerprint': lambda x: hashlib.sha256(str(x).encode()).hexdigest()[:12] if x else None,
            'CONF_ENABLE_NOTIFICATIONS': 'enable_notifications',
            'CONF_ZALO_SERVER': 'zalo_server',
            'CONF_USERNAME': 'username',
            'DOMAIN': 'zalo_bot',
        }
        exec(compile(ast.fix_missing_locations(ast.Module(body=[func], type_ignores=[])),
                     '<diagnostics>', 'exec'), ns)
        secret = 'SUPER_PRIVATE_PASSWORD'
        coordinator = SimpleNamespace(
            has_checked=True, server_reachable=True, login_success=True,
            accounts_available=True, data={'total': 1, 'accounts': [{'name': 'Alice', 'token': secret}]},
            last_check='2026-11-07T01:00:00+00:00', last_error=None,
        )
        entry = SimpleNamespace(
            entry_id='entry123', state='loaded',
            data={'zalo_server': 'https://example.com:3000', 'username': 'owner',
                  'password': secret, 'enable_notifications': True},
            options={},
        )
        hass = SimpleNamespace(data={'zalo_bot': {'_coordinators': {'entry123': coordinator}}})
        result = await ns['async_get_config_entry_diagnostics'](hass, entry)
        encoded = json.dumps(result)
        self.assertNotIn(secret, encoded)
        self.assertNotIn('Alice', encoded)
        self.assertNotIn('owner', encoded)
        self.assertNotIn('example.com', encoded)
        self.assertEqual(result['connectivity']['account_count'], 1)


if __name__ == '__main__':
    unittest.main()
