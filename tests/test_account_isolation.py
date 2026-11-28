"""Offline regressions for account/device configuration and upload job isolation."""
import ast
import configparser
import copy
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import accounts as A
from tools import grab_device as G
from tools import multi_run as B


class AccountIsolationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.conf_path = self.root / 'config.ini'
        self.store_path = self.root / 'accounts.json'
        for name, value in [(A, 'CONF_FILE'), (B, 'BASE_CONF'), (G, 'CONF_FILE')]:
            p = patch.object(name, value, str(self.conf_path))
            p.start(); self.addCleanup(p.stop)
        for module in (A, G):
            p = patch.object(module, 'ACC_FILE', str(self.store_path))
            p.start(); self.addCleanup(p.stop)
        self.first = dict(username='alice', password='alice-pass', token='alice-token',
                          device_id='alice-device', device_name='AlicePhone',
                          sys_edition='16', sys_version='16', uuid='alice-uuid',
                          serial='alice-serial', android_id='alice-android')
        self.second = dict(username='bob', password='bob-pass', token='bob-token',
                           device_id='bob-device', device_name='BobPhone', sys_edition='13')
        self.c = configparser.ConfigParser()
        self.c['Yun'] = {'school_host': 'https://school.invalid'}
        self.c['Run'] = {'setting': 'preserved'}
        A.write_account_conf(self.c, self.first)
        self.write_conf(self.c)
        self.store = {'accounts': [self.first.copy(), self.second.copy()], 'current': 'alice'}
        A.save_store(self.store)

    def write_conf(self, c):
        with self.conf_path.open('w') as f:
            c.write(f)

    def test_switch_replaces_all_identity_fields_and_clears_missing_values(self):
        with redirect_stdout(io.StringIO()):
            self.assertTrue(A.apply_account(self.store, 'bob'))
        c = A.read_conf()
        self.assertEqual(c['Login']['username'], 'bob')
        self.assertEqual(c['Login']['password'], 'bob-pass')
        self.assertEqual(c['User']['token'], 'bob-token')
        self.assertEqual(c['User']['device_id'], 'bob-device')
        self.assertEqual(c['User']['sys_version'], '13')
        for key in ['uuid', 'serial', 'android_id']:
            self.assertEqual(c['User'][key], '')
        self.assertEqual(c['Run']['setting'], 'preserved')

    def test_account_config_and_batch_config_do_not_inherit_first_device(self):
        for item in (self.first, self.second):
            c = configparser.ConfigParser()
            c.read_string(A._conf_text_for(item))
            path = self.root / (item['username'] + '.ini')
            B.build_conf(item, path)
            batch = configparser.ConfigParser(); batch.read(path)
            self.assertEqual(dict(c['User']), dict(batch['User']))
            self.assertEqual(c['User']['device_id'], item['device_id'])
            self.assertEqual(c['User']['token'], item['token'])
            self.assertEqual(c['User']['sys_version'], item['sys_edition'])

    def test_sync_updates_only_matching_user_and_device(self):
        sibling = dict(self.first, device_id='other-device', serial='other-serial', token='other-token')
        self.store['accounts'].insert(0, sibling)
        unchanged = copy.deepcopy(sibling)
        self.c['User']['token'] = 'refreshed-alice'
        self.write_conf(self.c)
        A.sync_from_conf(self.store)
        self.assertEqual(self.store['accounts'][0], unchanged)
        self.assertEqual(self.store['accounts'][1]['token'], 'refreshed-alice')
        self.assertEqual(self.store['accounts'][2], self.second)

    def test_sync_does_not_fall_back_to_same_username_other_device(self):
        before = copy.deepcopy(self.store)
        self.c['User']['device_id'] = 'unknown-device'
        self.c['User']['token'] = 'wrong-device-token'
        self.write_conf(self.c)
        A.sync_from_conf(self.store)
        self.assertEqual(self.store, before)

    def test_batch_sync_back_does_not_overwrite_sibling_device(self):
        sibling = dict(self.first, device_id='other-device', token='other-token')
        self.store['accounts'].append(sibling)
        A.save_store(self.store)
        self.c['User']['token'] = 'batch-new-token'
        self.write_conf(self.c)
        B.sync_back(self.first, self.conf_path)
        saved = A.load_store()['accounts']
        self.assertEqual(saved[0]['token'], 'batch-new-token')
        self.assertEqual(saved[1], self.second)
        self.assertEqual(saved[2], sibling)

    def test_batch_sync_back_rejects_wrong_config_identity(self):
        self.c['Login']['username'] = 'bob'
        self.write_conf(self.c)
        B.sync_back(self.first, self.conf_path)
        self.assertEqual(A.load_store(), self.store)

    def test_duplicate_user_cannot_share_job_paths(self):
        sibling = dict(self.first, device_id='other-device')
        ok, skipped = B.check_accounts([self.first, sibling, self.second])
        self.assertEqual([a['username'] for a in ok], ['alice', 'bob'])
        self.assertEqual(len(skipped), 1)
        with redirect_stdout(io.StringIO()):
            self.assertFalse(A.apply_account({'accounts': [self.first, sibling]}, 'alice'))

    def test_import_preserves_second_device_under_same_username(self):
        self.c['User']['device_id'] = 'new-alice-device'
        self.c['User']['sys_version'] = '15'
        self.write_conf(self.c)
        self.assertTrue(A.import_from_conf(self.store))
        self.assertEqual(len(self.store['accounts']), 3)
        self.assertEqual(self.store['accounts'][-1]['sys_version'], '15')
        self.assertFalse(A.import_from_conf(self.store))

    def test_default_noninteractive_capture_is_device_info_only(self):
        dev = dict(serial='alice-serial', device_id='alice-device', device_name='Phone',
                   brand='Xiaomi', model='Phone', sys_edition='16', sys_version='16', android_id='android')
        with patch.object(sys, 'argv', ['grab_device.py']), \
             patch.object(G, 'find_adb', return_value='adb'), \
             patch.object(G, 'list_devices', return_value=['alice-serial']), \
             patch.object(G, 'grab_fingerprint', return_value=dev), \
             patch.object(sys, 'stdin', types.SimpleNamespace(isatty=lambda: False)), redirect_stdout(io.StringIO()):
            self.assertEqual(G.main(), 0)
        saved = A.load_store()['accounts']
        self.assertEqual(saved[0], self.first)
        self.assertEqual(saved[1], self.second)
        self.assertEqual(saved, [self.first, self.second])

    def test_no_login_capture_does_not_change_device_accounts_or_config(self):
        dev = dict(serial='alice-serial', device_id='new-device', device_name='Phone',
                   brand='Xiaomi', model='Phone', sys_edition='16', sys_version='16', android_id='android')
        before_store = copy.deepcopy(self.store)
        before_conf = self.conf_path.read_bytes()
        with patch.object(sys, 'argv', ['grab_device.py', '--no-login']), \
             patch.object(G, 'find_adb', return_value='adb'), \
             patch.object(G, 'list_devices', return_value=['alice-serial']), \
             patch.object(G, 'grab_fingerprint', return_value=dev), \
             redirect_stdout(io.StringIO()):
            self.assertEqual(G.main(), 0)
        alice = A.load_store()['accounts'][0]
        self.assertEqual(alice, before_store['accounts'][0])
        self.assertEqual(self.conf_path.read_bytes(), before_conf)

    def test_refresh_metadata_uses_current_device_and_rejects_wrong_user(self):
        sibling = dict(self.first, device_id='other-device', name='Sibling')
        self.store['accounts'].insert(0, sibling)
        before = copy.deepcopy(self.store)
        fake = types.SimpleNamespace(set_args=lambda path: None,
            default_client=lambda: types.SimpleNamespace(post_json=lambda *a, **k:
                {'data': {'userName': 'bob', 'realName': 'WrongName'}}))
        with patch.dict(sys.modules, {'main': fake}):
            self.assertFalse(A.refresh_current_meta(self.store, quiet=True))
        self.assertEqual(self.store, before)

    def test_login_result_updates_body_and_header_version_together(self):
        # Exercise the production function without importing unavailable crypto packages.
        from dataclasses import dataclass
        @dataclass
        class Profile:
            token: str = ''
            device_id: str = ''
            device_name: str = ''
            uuid: str = ''
            sys_version: str = '16'
        tree = ast.parse((ROOT / 'main.py').read_text())
        functions = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                     and n.name in ('apply_login_result', '_sys_edition_field')]
        client = types.SimpleNamespace(profile=Profile())
        namespace = dict(configparser=configparser, my_sys_version='16', my_sys_edition='16',
                         my_host='old-school', _CLIENT=client)
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(ROOT / 'main.py'), 'exec'), namespace)
        self.c['User']['sys_version'] = '13'; self.c['User']['sys_edition'] = '13'
        self.write_conf(self.c)
        namespace['apply_login_result']('bob-token', 'bob-device', 'BobPhone', '', '13', str(self.conf_path))
        self.assertEqual(client.profile.sys_version, '13')
        self.assertEqual(namespace['_sys_edition_field'](), 'Android_13')


if __name__ == '__main__':
    unittest.main()
