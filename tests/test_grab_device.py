"""Offline tests for safe wireless capture and account binding."""
import configparser
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import grab_device as G


class GrabDeviceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store_path = self.root / "accounts.json"
        self.conf_path = self.root / "config.ini"
        conf = configparser.ConfigParser()
        conf["Yun"] = {"school_name": "School", "school_host": "https://school.invalid",
                       "school_id": "123", "school_login_url": "appLogin"}
        conf["Login"] = {"username": "old-user", "password": "old-password"}
        conf["User"] = {"device_id": "old-device", "token": "old-token", "uuid": "old-uuid"}
        with self.conf_path.open("w", encoding="utf-8") as f:
            conf.write(f)
        self.dev = {"serial": "10.0.0.3:5555", "brand": "Brand", "model": "Phone",
                    "device_name": "Brand(Phone)", "sys_edition": "16", "sys_version": "16",
                    "android_id": "android-id", "device_id": "a" * 64}
        self.old = {"username": "alice", "password": "alice-pass", "token": "alice-token",
                    "device_id": "a" * 64, "serial": "usb-old", "name": "Alice", "custom": "keep", "uuid": "old-session"}
        self.other = {"username": "alice", "password": "other-pass", "token": "other-token",
                      "device_id": "b" * 64, "serial": "other-device"}
        self.write_store({"accounts": [copy.deepcopy(self.old), copy.deepcopy(self.other)], "current": "alice"})
        self.conf_before = self.conf_path.read_bytes()
        self.patches = [patch.object(G, "ACC_FILE", str(self.store_path)),
                        patch.object(G, "CONF_FILE", str(self.conf_path))]
        for item in self.patches:
            item.start(); self.addCleanup(item.stop)

    def write_store(self, data):
        self.store_path.write_text(json.dumps(data), encoding="utf-8")

    def store(self):
        return json.loads(self.store_path.read_text(encoding="utf-8"))

    def stub_login_modules(self, login_main, observations):
        login_module = types.ModuleType("tools.Login")
        login_module.Login = types.SimpleNamespace(main=login_main)
        yun_module = types.ModuleType("yun_http")
        yun_module.profile_from_conf = lambda conf: conf
        class Client:
            def __init__(self, profile, base_url=""):
                observations.append(("client", base_url, profile.get("User", "token"), profile.get("User", "uuid")))
            def post_json(self, route, body, **kwargs):
                observations.append(("query", route, body, kwargs))
                return {"data": {"userName": "alice"}}
        yun_module.YunClient = Client
        return patch.dict(sys.modules, {"tools.Login": login_module, "yun_http": yun_module})

    def test_fetch_profile_uses_private_fingerprint_config_and_fresh_login_host(self):
        observations = []
        paths = []
        real_mkstemp = tempfile.mkstemp
        def capture_mkstemp(*args, **kwargs):
            result = real_mkstemp(*args, **kwargs)
            paths.append(result[1])
            return result
        def login(path):
            conf = configparser.ConfigParser(); conf.read(path, encoding="utf-8")
            observations.append(("login", conf["Login"]["username"], conf["Login"]["password"],
                                conf["User"]["device_id"], conf["User"]["device_name"],
                                conf["User"]["sys_edition"], conf["User"]["token"], conf["User"]["uuid"]))
            conf.set("Yun", "school_host", "https://fresh.school.invalid")
            with open(path, "w", encoding="utf-8") as f: conf.write(f)
            return ("fresh-token", self.dev["device_id"], self.dev["device_name"], "ignored-uuid", "16")
        with self.stub_login_modules(login, observations), patch.object(G.tempfile, "mkstemp", side_effect=capture_mkstemp), \
             patch.object(G.os, "fchmod", side_effect=AssertionError("must not use fchmod"), create=True):
            data, token = G.fetch_profile(self.dev, "alice", "own-password", str(self.conf_path))
        self.assertEqual((data["userName"], token), ("alice", "fresh-token"))
        self.assertEqual(observations[0], ("login", "alice", "own-password", self.dev["device_id"],
                                           self.dev["device_name"], "16", "", ""))
        self.assertEqual(observations[1], ("client", "https://fresh.school.invalid", "fresh-token", ""))
        self.assertEqual(observations[2][1], "/login/getStudentInfo")
        self.assertEqual(len(paths), 1)
        self.assertFalse(os.path.exists(paths[0]))

    def test_fetch_profile_cleans_temporary_config_when_login_fails(self):
        observations = []
        paths = []
        real_mkstemp = tempfile.mkstemp
        def capture_mkstemp(*args, **kwargs):
            result = real_mkstemp(*args, **kwargs)
            paths.append(result[1])
            return result
        def login(path):
            raise RuntimeError("offline fixture failure")
        with self.stub_login_modules(login, observations), patch.object(G.tempfile, "mkstemp", side_effect=capture_mkstemp):
            with self.assertRaisesRegex(RuntimeError, "offline fixture"):
                G.fetch_profile(self.dev, "alice", "own-password", str(self.conf_path))
        self.assertEqual(len(paths), 1)
        self.assertFalse(os.path.exists(paths[0]))

    def test_connect_selects_exact_endpoint_with_other_devices_attached(self):
        def fake_run(adb, args, **kwargs):
            if args[0] == "connect":
                return "connected", 0, ""
            if args == ["devices"]:
                return "List of devices attached\nusb-1 device\n10.0.0.3:5555 device\n", 0, ""
            return "", 0, ""
        with patch.object(sys, "argv", ["grab_device.py", "--connect", self.dev["serial"], "--no-login"]), \
             patch.object(G, "find_adb", return_value="adb"), patch.object(G, "run", side_effect=fake_run), \
             patch.object(G, "grab_fingerprint", return_value=self.dev.copy()) as grab, redirect_stdout(StringIO()):
            self.assertEqual(G.main(), 0)
        grab.assert_called_once_with("adb", self.dev["serial"])

    def test_pairing_code_goes_to_stdin_and_pair_endpoint_is_not_device_serial(self):
        calls = []
        def fake_run(adb, args, **kwargs):
            calls.append((args, kwargs))
            if args[0] == "devices":
                return f"List of devices attached\n{self.dev['serial']} device\n", 0, ""
            return "paired", 0, ""
        with patch.object(sys, "argv", ["grab_device.py", "--pair", "10.0.0.3:37123", "--connect", self.dev["serial"], "--no-login"]), \
             patch.object(G, "find_adb", return_value="adb"), patch.object(G, "run", side_effect=fake_run), \
             patch.object(G.getpass, "getpass", return_value="123456"), \
             patch.object(G, "grab_fingerprint", return_value=self.dev.copy()), redirect_stdout(StringIO()):
            self.assertEqual(G.main(), 0)
        self.assertEqual(calls[0][0], ["pair", "10.0.0.3:37123"])
        self.assertEqual(calls[0][1]["input_text"], "123456\n")
        self.assertNotIn("123456", calls[0][0])

    def test_connection_failure_never_falls_back_to_another_phone(self):
        before = self.store_path.read_bytes()
        for result in [("failed to connect", 0, ""), ("", 1, "connection denied")]:
            with self.subTest(result=result), patch.object(G, "find_adb", return_value="adb"), \
                 patch.object(G, "run", return_value=result), \
                 patch.object(G, "grab_fingerprint") as grab, \
                 redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                self.assertEqual(G.main(["--connect", self.dev["serial"], "--no-login"]), 1)
            grab.assert_not_called()
            self.assertEqual(self.store_path.read_bytes(), before)

    def test_multiple_devices_without_selection_fails(self):
        with patch.object(sys, "argv", ["grab_device.py"]), patch.object(G, "find_adb", return_value="adb"), \
             patch.object(G, "list_devices", return_value=["one", "two"]), redirect_stdout(StringIO()), \
             redirect_stderr(StringIO()):
            self.assertEqual(G.main(), 1)

    def test_device_only_modes_and_credentials_alone_leave_files_unchanged(self):
        before_store, before_conf = self.store_path.read_bytes(), self.conf_path.read_bytes()
        for args in (["--no-login"], ["--username", "bob", "--password", "pw"]):
            with patch.object(sys, "argv", ["grab_device.py", *args]), patch.object(G, "find_adb", return_value="adb"), \
                 patch.object(G, "list_devices", return_value=[self.dev["serial"]]), \
                 patch.object(G, "grab_fingerprint", return_value=self.dev.copy()), \
                 patch.object(sys.stdin, "isatty", return_value=False), redirect_stdout(StringIO()):
                self.assertEqual(G.main(), 0)
            self.assertEqual(self.store_path.read_bytes(), before_store)
            self.assertEqual(self.conf_path.read_bytes(), before_conf)

    def test_successful_binding_updates_only_matching_account_and_preserves_sibling_device(self):
        profile = {"userName": "alice", "realName": "Alice Updated"}
        with patch.object(sys, "argv", ["grab_device.py", "--bind", "--username", "alice", "--password", "new-pass", "--no-sync"]), \
             patch.object(G, "find_adb", return_value="adb"), patch.object(G, "list_devices", return_value=[self.dev["serial"]]), \
             patch.object(G, "grab_fingerprint", return_value=self.dev.copy()), \
             patch.object(G, "fetch_profile", return_value=(profile, "new-token")), redirect_stdout(StringIO()):
            self.assertEqual(G.main(), 0)
        saved = self.store()
        self.assertEqual(saved["current"], "alice")
        self.assertEqual(saved["accounts"][0]["token"], "new-token")
        self.assertEqual(saved["accounts"][0]["custom"], "keep")
        self.assertEqual(saved["accounts"][0]["uuid"], "")
        self.assertEqual(saved["accounts"][1], self.other)
        self.assertEqual(self.conf_path.read_bytes(), self.conf_before)

    def test_new_username_on_same_phone_adds_account_without_changing_existing_user(self):
        original = copy.deepcopy(self.old)
        with patch.object(sys, "argv", ["grab_device.py", "--bind", "--username", "bob", "--password", "bob-pass", "--no-sync"]), \
             patch.object(G, "find_adb", return_value="adb"), patch.object(G, "list_devices", return_value=[self.dev["serial"]]), \
             patch.object(G, "grab_fingerprint", return_value=self.dev.copy()), \
             patch.object(G, "fetch_profile", return_value=({"userName": "bob", "realName": "Bob"}, "bob-token")), redirect_stdout(StringIO()):
            self.assertEqual(G.main(), 0)
        saved = self.store()
        self.assertEqual(saved["accounts"][0], original)
        bob = next(item for item in saved["accounts"] if item["username"] == "bob")
        self.assertEqual((bob["password"], bob["token"], bob["device_id"]),
                         ("bob-pass", "bob-token", self.dev["device_id"]))

    def test_wsl_default_sync_uses_detected_project_and_no_sync_disables_it(self):
        target = self.root / "windows-auto"; target.mkdir()
        (target / "config.ini").write_text("[Yun]\nschool_name = Windows School\n", encoding="utf-8")
        target_store = target / "accounts.json"
        target_store.write_text(json.dumps({"current": "keep-current", "accounts": []}), encoding="utf-8")
        with patch.object(sys, "argv", ["grab_device.py", "--bind", "--username", "alice", "--password", "pw"]), \
             patch.object(G, "find_adb", return_value="adb"), patch.object(G, "list_devices", return_value=[self.dev["serial"]]), \
             patch.object(G, "grab_fingerprint", return_value=self.dev.copy()), \
             patch.object(G, "fetch_profile", return_value=({"userName": "alice"}, "bound-token")) as fetch, \
             patch.object(G, "default_sync_dir", return_value=str(target)), \
             patch.dict(os.environ, {"CLOUDSPORT_WINDOWS_DIR": ""}), redirect_stdout(StringIO()):
            self.assertEqual(G.main(), 0)
        self.assertEqual(fetch.call_args.args[3], str(target / "config.ini"))
        with patch.object(G, "is_wsl", return_value=True), patch.object(G.os.path, "isdir", return_value=True), \
             patch.dict(os.environ, {"CLOUDSPORT_WINDOWS_DIR": ""}):
            self.assertEqual(G.default_sync_dir(), "/mnt/d/CloudSport")
        saved = json.loads(target_store.read_text(encoding="utf-8"))
        self.assertEqual(saved["current"], "keep-current")
        self.assertEqual(saved["accounts"][0]["token"], "bound-token")

        before_target, before_local = target_store.read_bytes(), self.store_path.read_bytes()
        with patch.object(sys, "argv", ["grab_device.py", "--bind", "--username", "alice", "--password", "pw", "--no-sync"]), \
             patch.object(G, "find_adb", return_value="adb"), patch.object(G, "list_devices", return_value=[self.dev["serial"]]), \
             patch.object(G, "grab_fingerprint", return_value=self.dev.copy()), \
             patch.object(G, "fetch_profile", return_value=({"userName": "alice"}, "second-token")), \
             patch.object(G, "default_sync_dir", side_effect=AssertionError("no-sync must bypass default selection")), redirect_stdout(StringIO()):
            self.assertEqual(G.main(), 0)
        self.assertEqual(target_store.read_bytes(), before_target)
        self.assertNotEqual(self.store_path.read_bytes(), before_local)

    def test_wrong_or_missing_profile_user_and_missing_device_id_do_not_write(self):
        original_store, original_conf = self.store_path.read_bytes(), self.conf_path.read_bytes()
        for profile in ({"userName": "bob"}, {"realName": "Alice"}):
            with patch.object(sys, "argv", ["grab_device.py", "--bind", "--username", "alice", "--password", "pw", "--no-sync"]), \
                 patch.object(G, "find_adb", return_value="adb"), patch.object(G, "list_devices", return_value=[self.dev["serial"]]), \
                 patch.object(G, "grab_fingerprint", return_value=self.dev.copy()), patch.object(G, "fetch_profile", return_value=(profile, "token")), \
                 redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                self.assertEqual(G.main(), 1)
            self.assertEqual(self.store_path.read_bytes(), original_store)
            self.assertEqual(self.conf_path.read_bytes(), original_conf)
        dev = self.dev.copy(); dev["device_id"] = ""
        with patch.object(sys, "argv", ["grab_device.py", "--bind", "--username", "alice", "--password", "pw", "--no-sync"]), \
             patch.object(G, "find_adb", return_value="adb"), patch.object(G, "list_devices", return_value=[dev["serial"]]), \
             patch.object(G, "grab_fingerprint", return_value=dev), patch.object(G, "fetch_profile") as fetch, \
             redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(G.main(), 1)
        fetch.assert_not_called()
        self.assertEqual(self.store_path.read_bytes(), original_store)

    def test_login_failure_does_not_write_any_account_store(self):
        original_store = self.store_path.read_bytes()
        with patch.object(sys, "argv", ["grab_device.py", "--bind", "--username", "alice", "--password", "pw", "--no-sync"]), \
             patch.object(G, "find_adb", return_value="adb"), patch.object(G, "list_devices", return_value=[self.dev["serial"]]), \
             patch.object(G, "grab_fingerprint", return_value=self.dev.copy()), patch.object(G, "fetch_profile", return_value=(None, "")), \
             redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(G.main(), 1)
        self.assertEqual(self.store_path.read_bytes(), original_store)

    def test_interactive_decline_is_read_only(self):
        original_store, original_conf = self.store_path.read_bytes(), self.conf_path.read_bytes()
        with patch.object(sys, "argv", ["grab_device.py"]), patch.object(G, "find_adb", return_value="adb"), \
             patch.object(G, "list_devices", return_value=[self.dev["serial"]]), \
             patch.object(G, "grab_fingerprint", return_value=self.dev.copy()), patch.object(sys.stdin, "isatty", return_value=True), \
             patch("builtins.input", return_value="n"), redirect_stdout(StringIO()):
            self.assertEqual(G.main(), 0)
        self.assertEqual(self.store_path.read_bytes(), original_store)
        self.assertEqual(self.conf_path.read_bytes(), original_conf)

    def test_windows_sync_merges_latest_store_and_preserves_current_and_config(self):
        target = self.root / "windows"
        target.mkdir()
        target_conf = target / "config.ini"
        target_conf.write_bytes(b"[Yun]\nschool_name = Windows School\n")
        target_accounts = target / "accounts.json"
        target_accounts.write_text(json.dumps({"current": "target-user", "accounts": [{"username": "other", "token": "keep"}]}), encoding="utf-8")
        config_before = target_conf.read_bytes()
        with patch.object(sys, "argv", ["grab_device.py", "--bind", "--username", "alice", "--password", "pw", "--sync-dir", str(target)]), \
             patch.object(G, "find_adb", return_value="adb"), patch.object(G, "list_devices", return_value=[self.dev["serial"]]), \
             patch.object(G, "grab_fingerprint", return_value=self.dev.copy()), \
             patch.object(G, "fetch_profile", return_value=({"userName": "alice"}, "bound-token")), redirect_stdout(StringIO()):
            self.assertEqual(G.main(), 0)
        target_saved = json.loads(target_accounts.read_text(encoding="utf-8"))
        self.assertEqual(target_saved["current"], "target-user")
        self.assertEqual(target_saved["accounts"][0], {"username": "other", "token": "keep"})
        self.assertEqual(target_saved["accounts"][1]["token"], "bound-token")
        self.assertEqual(target_conf.read_bytes(), config_before)

    def test_bad_sync_store_fails_without_replacing_target_data(self):
        target = self.root / "bad-target"; target.mkdir()
        (target / "config.ini").write_text("[Yun]\nschool_name = Windows School\n", encoding="utf-8")
        path = target / "accounts.json"; path.write_text("not json", encoding="utf-8")
        with patch.object(sys, "argv", ["grab_device.py", "--bind", "--username", "alice", "--password", "pw", "--sync-dir", str(target)]), \
             patch.object(G, "find_adb", return_value="adb"), patch.object(G, "list_devices", return_value=[self.dev["serial"]]), \
             patch.object(G, "grab_fingerprint", return_value=self.dev.copy()), \
             patch.object(G, "fetch_profile", return_value=({"userName": "alice"}, "bound-token")), \
             redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(G.main(), 1)
        self.assertEqual(path.read_text(encoding="utf-8"), "not json")
        self.assertEqual(self.store()["accounts"][0]["token"], "bound-token")

    def test_duplicate_bound_identity_is_rejected_without_changing_store(self):
        duplicate = copy.deepcopy(self.old)
        self.write_store({"accounts": [self.old, duplicate], "current": "alice"})
        before = self.store_path.read_bytes()
        with patch.object(G, "find_adb", return_value="adb"), \
             patch.object(G, "list_devices", return_value=[self.dev["serial"]]), \
             patch.object(G, "grab_fingerprint", return_value=self.dev.copy()), \
             patch.object(G, "fetch_profile", return_value=({"userName": "alice"}, "token")), \
             redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(G.main(["--bind", "--username", "alice", "--password", "pw", "--no-sync"]), 1)
        self.assertEqual(self.store_path.read_bytes(), before)

    def test_source_only_device_information_does_not_import_login_dependencies(self):
        with patch.object(sys, "argv", ["grab_device.py", "--no-login"]), patch.object(G, "find_adb", return_value="adb"), \
             patch.object(G, "list_devices", return_value=[self.dev["serial"]]), \
             patch.object(G, "grab_fingerprint", return_value=self.dev.copy()), \
             patch.dict(sys.modules, {"tools.Login": None, "yun_http": None}), redirect_stdout(StringIO()):
            self.assertEqual(G.main(), 0)


if __name__ == "__main__":
    unittest.main()
