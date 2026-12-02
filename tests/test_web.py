"""Offline WebUI API regressions. All writable paths and service calls are isolated."""
import copy
import configparser
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

import accounts
import web as W


def read_config(path):
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(path, encoding="utf-8")
    return cp


@pytest.fixture
def panel(tmp_path, monkeypatch):
    conf = tmp_path / "config.ini"
    store = tmp_path / "accounts.json"
    monkeypatch.setattr(W, "CONFIG_PATH", str(conf))
    monkeypatch.setattr(W, "ACC_FILE", str(store))
    monkeypatch.setattr(W, "SEND_DIR", str(tmp_path / "send"))
    original_run, original_login, original_plan = dict(W.RUN), dict(W.LOGIN), dict(W.PLAN)
    W.RUN.update(proc=None, buf=[], base=0, run_id="", state="idle", returncode=None,
                 started_at=None, finished_at=None, secrets=[], stop_requested=False)
    W.LOGIN.update(running=False, account_id="", message="", error="")
    W._set_plan({})
    first = dict(username="alice", password="alice-password", token="alice-secret-token",
                 device_id="alice-device", device_name="AlicePhone", sys_edition="16",
                 sys_version="16", uuid="alice-uuid", serial="alice-serial", android_id="alice-android")
    second = dict(username="bob", password="bob-password", token="bob-secret-token",
                  device_id="bob-device", device_name="BobPhone", sys_edition="13", sys_version="13")
    cp = configparser.ConfigParser(interpolation=None)
    cp["Yun"] = {"school_host": "https://school.invalid", "school_id": "100", "school_name": "Test School",
                 "school_login_url": "appLogin", "privatekey": "private-secret-key", "publickey": "",
                 "md5key": "md5-secret-key", "cipherkey": "cipher-secret", "cipherkeyencrypted": "envelope-secret"}
    cp["Run"] = {"preserved": "yes"}
    accounts.write_account_conf(cp, first)
    cp["User"]["map_key"] = "map-secret-key"
    cp["User"]["sign"] = "sign-secret"
    with conf.open("w", encoding="utf-8") as f:
        cp.write(f)
    store.write_text(json.dumps({"accounts": [first, second], "current": "alice"}), encoding="utf-8")
    yield dict(root=tmp_path, config=conf, store=store, first=first, second=second)
    with W.STATE_LOCK:
        W.RUN.clear(); W.RUN.update(original_run)
        W.LOGIN.clear(); W.LOGIN.update(original_login)
        W.PLAN.clear(); W.PLAN.update(original_plan)


@pytest.fixture
def server(panel):
    server = W.ThreadingHTTPServer(("127.0.0.1", 0), W.H)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def request(server, path, body=None, method=None, headers=None, raw=None):
    content = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = Request(f"http://127.0.0.1:{server.server_port}" + path, data=content,
                  method=method, headers=headers or {})
    try:
        response = urlopen(req, timeout=3)
    except HTTPError as exc:
        response = exc
    with response:
        data = response.read().decode()
        return response.status, json.loads(data) if "json" in response.headers["Content-Type"] else data


def test_config_masks_all_secrets_and_preserves_untouched_values(panel):
    view = W.read_config_masked()
    assert view["User"]["token"] == W.MASK
    assert view["User"]["map_key"] == W.MASK
    assert view["Yun"]["privatekey"] == W.MASK
    assert view["Yun"]["md5key"] == W.MASK
    assert view["Login"]["password"] == W.MASK
    assert "alice-secret-token" not in json.dumps(view)
    W._set_plan({"id": "old-preview", "argv": ["-a"]})
    W.save_config({"User": {"token": W.KEEP}, "Login": {"password": W.MASK}, "Run": {"preserved": "updated"}})
    cp = read_config(panel["config"])
    assert cp["User"]["token"] == panel["first"]["token"]
    assert cp["Login"]["password"] == panel["first"]["password"]
    assert cp["Run"]["preserved"] == "updated"
    assert not W.PLAN["argv"]
    with pytest.raises(W.PanelError):
        W.save_config({"Run": [1, 2]})


def test_add_account_has_own_identity_and_never_inherits_session(panel):
    result = W.add_account({"username": "charlie", "password": "new-password", "device_name": "NewPhone"})
    saved = W._load_store()
    item = saved["accounts"][-1]
    device_id = item["device_id"]
    # 设备号按真机形态生成：64 位小写十六进制，且不与同表其它账户重复。
    assert len(device_id) == 64 and all(c in "0123456789abcdef" for c in device_id), device_id
    assert device_id not in (panel["first"]["device_id"], panel["second"]["device_id"])
    assert item["android_id"] != panel["first"]["android_id"]
    assert item["token"] == item["uuid"] == ""
    assert item["device_name"] == "NewPhone" and item["sys_version"] == "14"
    assert result["id"] == W._account_id(item)
    assert saved["accounts"][:2] == [panel["first"], panel["second"]]
    assert W.accounts_view()["current_id"] == W._account_id(panel["first"])
    assert "new-password" not in json.dumps(W.accounts_view())
    with pytest.raises(W.PanelError, match="已在"):
        W.add_account({"username": "charlie"})


def test_switch_uses_exact_device_and_clears_missing_fields(panel):
    store = W._load_store()
    sibling = dict(panel["second"], device_id="bob-second-device", token="sibling-token")
    store["accounts"].append(sibling)
    W._save_store(store)
    W.use_account(W._account_id(sibling))
    cp = read_config(panel["config"])
    assert cp["Login"]["username"] == "bob"
    assert cp["User"]["token"] == "sibling-token"
    assert cp["User"]["device_id"] == "bob-second-device"
    assert cp["User"]["uuid"] == cp["User"]["serial"] == cp["User"]["android_id"] == ""
    assert W._load_store()["accounts"][1] == panel["second"]
    assert cp["Run"]["preserved"] == "yes"


def test_delete_current_account_clears_only_current_identity(panel):
    W.delete_account(W._account_id(panel["first"]))
    cp = read_config(panel["config"])
    assert cp["Login"]["username"] == cp["Login"]["password"] == ""
    assert all(cp.get("User", key) == "" for key in accounts.USER_FIELDS)
    assert cp["Run"]["preserved"] == "yes"
    assert W._load_store() == {"accounts": [panel["second"]], "current": ""}


@pytest.mark.parametrize("operation", [lambda p: W.save_config({"Run": {"x": "y"}}),
    lambda p: W.use_account(W._account_id(p["second"])),
    lambda p: W.delete_account(W._account_id(p["first"])),
    lambda p: W.add_account({"username": "charlie"}),
    lambda p: W.start_login({"id": W._account_id(p["first"])})])
def test_running_task_blocks_account_config_and_login_mutations(panel, operation):
    before = panel["store"].read_bytes(), panel["config"].read_bytes()
    W.RUN["state"] = "running"
    with pytest.raises(W.PanelError) as error:
        operation(panel)
    assert error.value.status == 409
    assert (panel["store"].read_bytes(), panel["config"].read_bytes()) == before


def test_async_login_success_saves_only_target_account_and_activates(panel, monkeypatch):
    begin, release = threading.Event(), threading.Event()
    original_thread = threading.Thread
    threads = []
    def factory(*args, **kwargs):
        thread = original_thread(*args, **kwargs); threads.append(thread); return thread
    def exchange(item, cp):
        assert item["username"] == "bob" and item["password"] == "override-password"
        accounts.write_account_conf(cp, item)
        cp["User"]["token"] = "new-bob-session"
        begin.set(); assert release.wait(timeout=2)
        return cp, {"userName": "bob", "realName": "Bob", "className": "Class 2"}
    monkeypatch.setattr(W, "_login_exchange", exchange)
    monkeypatch.setattr(W.threading, "Thread", factory)
    assert W.start_login({"id": W._account_id(panel["second"]), "password": "override-password"}) == {"ok": True}
    assert begin.wait(timeout=2) and W.LOGIN["running"]
    with pytest.raises(W.PanelError):
        W.save_config({})
    release.set(); threads[0].join(timeout=3)
    assert not threads[0].is_alive() and not W.LOGIN["running"] and not W.LOGIN["error"]
    saved = W._load_store()
    assert saved["accounts"][0] == panel["first"]
    assert saved["accounts"][1]["token"] == "new-bob-session"
    assert saved["accounts"][1]["name"] == "Bob"
    assert saved["accounts"][1]["password"] == "override-password"
    assert saved["current"] == "bob"
    assert read_config(panel["config"])["User"]["token"] == "new-bob-session"


def test_failed_login_preserves_files_and_hides_exception_secrets(panel, monkeypatch):
    before = panel["store"].read_bytes(), panel["config"].read_bytes()
    def fail(*args):
        raise RuntimeError("password=should-never-appear token=private-value")
    monkeypatch.setattr(W, "_login_exchange", fail)
    W.LOGIN.update(running=True, account_id=W._account_id(panel["second"]))
    W._login_worker(panel["second"], W._read_config())
    assert not W.LOGIN["running"] and W.LOGIN["error"]
    assert "private-value" not in json.dumps(W.LOGIN)
    assert (panel["store"].read_bytes(), panel["config"].read_bytes()) == before


def test_login_exchange_uses_target_profile_and_rejects_wrong_user(panel, monkeypatch):
    temp_paths = []
    def login(path):
        cp = read_config(path); temp_paths.append(Path(path))
        assert cp["Login"]["username"] == "bob"
        assert cp["User"]["device_id"] == "bob-device"
        assert cp["User"]["token"] == ""
        return "new-token", "bob-device", "BobPhone", "bob-uuid", "13"
    class Client:
        def __init__(self, profile, **kwargs):
            assert profile.token == "new-token" and profile.device_id == "bob-device"
        def post_json(self, route, body, **kwargs):
            assert route == "/login/getStudentInfo"
            return {"data": {"userName": "alice"}}
    monkeypatch.setattr(W.Login, "main", login)
    monkeypatch.setattr(W, "YunClient", Client)
    with pytest.raises(W.PanelError, match="学号"):
        W._login_exchange(panel["second"], W._read_config())
    assert temp_paths and not temp_paths[0].exists()


def prepare_tasks(panel, monkeypatch):
    monkeypatch.setattr(W, "BASE_DIR", str(panel["root"]))
    campus = panel["root"] / "tasks_test"; campus.mkdir()
    for i in (1, 2):
        (campus / f"task{i}.json").write_text(json.dumps({"data": {"pointsList": [
            {"point": f"117.{i},31.1", "runMileage": 0},
            {"point": f"117.{i},31.2", "runMileage": 2}]}}))


def test_base_previews_get_immutable_distinct_task_directories(panel, monkeypatch):
    prepare_tasks(panel, monkeypatch)
    one = W.build_preview({"campus": ["tasks_test"], "task": ["task1.json"]})
    two = W.build_preview({"campus": ["tasks_test"], "task": ["task2.json"]})
    assert one["command"]["id"] != two["command"]["id"]
    first = Path(one["command"]["directory"]) / "task_pick" / "task1.json"
    second = Path(two["command"]["directory"]) / "task_pick" / "task2.json"
    assert first.is_file() and second.is_file()
    assert json.loads(first.read_text())["data"]["pointsList"][0]["point"] == "117.1,31.1"


def test_config_change_rejects_old_plan_before_subprocess(panel, monkeypatch):
    W._set_plan({"id": "preview-id", "argv": ["-a"]})
    with panel["config"].open("a") as f:
        f.write("\n# external edit\n")
    monkeypatch.setattr(W.subprocess, "Popen", lambda *a, **k: pytest.fail("must not launch stale plan"))
    with pytest.raises(W.PanelError, match="配置已变更"):
        W.run_main(["-a"], plan_id="preview-id")
    assert not W.PLAN["argv"]


def run_fake_main(panel, monkeypatch, code):
    original_popen, original_thread = subprocess.Popen, threading.Thread
    launches, threads = [], []
    def spawn(cmd, **kwargs):
        launches.append((cmd, kwargs))
        return original_popen([sys.executable, "-u", "-c", code], **kwargs)
    def thread_factory(*args, **kwargs):
        thread = original_thread(*args, **kwargs); threads.append(thread); return thread
    monkeypatch.setattr(W.subprocess, "Popen", spawn)
    monkeypatch.setattr(W.threading, "Thread", thread_factory)
    W._set_plan({"id": "good-plan", "argv": ["-a"], "dry": ["--dry-run"]})
    result = W.run_main(["-a", "--dry-run"], plan_id="good-plan")
    return result, launches, threads


def test_run_uses_snapshot_devnull_unbuffered_and_redacts_logs(panel, monkeypatch):
    result, launches, threads = run_fake_main(panel, monkeypatch, "print('alice-secret-token alice-password hello')")
    threads[0].join(timeout=3)
    assert not threads[0].is_alive()
    cmd, options = launches[0]
    assert cmd[1] == "-u" and "-f" in cmd
    snapshot = Path(cmd[cmd.index("-f") + 1])
    assert snapshot != panel["config"] and snapshot.is_file()
    assert read_config(snapshot)["User"]["token"] == "alice-secret-token"
    assert options["stdin"] == subprocess.DEVNULL
    assert options["env"]["PYTHONIOENCODING"] == "utf-8"
    assert W.run_status()["state"] == "succeeded" and W.run_status()["returncode"] == 0
    log = W.read_log(0, result["run_id"])
    assert "hello" in log["text"] and "alice-secret-token" not in log["text"]
    assert "alice-password" not in log["text"]


def test_explicit_stop_records_stopped_state(panel, monkeypatch):
    result, launches, threads = run_fake_main(panel, monkeypatch, "import time; print('started'); time.sleep(20)")
    W.stop_run()
    threads[0].join(timeout=3)
    assert not threads[0].is_alive()
    assert W.run_status()["state"] == "stopped"
    assert W.run_status()["run_id"] == result["run_id"]


def test_log_cursor_resets_after_trim_and_new_run(panel, monkeypatch):
    monkeypatch.setattr(W, "LOG_LIMIT", 10)
    W.RUN["run_id"] = "new"
    W._append_log("first\n"); W._append_log("second\n")
    result = W.read_log(0, "new")
    assert result == {"text": "second\n", "offset": 13, "reset": True, "run_id": "new"}
    assert W.read_log(13, "new")["text"] == ""
    assert W.read_log(13, "old")["reset"]


@pytest.mark.parametrize("path,body,status", [
    ("/api/run", {"plan_id": "stale"}, 409),
    ("/api/run", {"plan_id": "stale", "dry_run": "false"}, 400),
    ("/api/config", [], 400),
    ("/api/config", {"User": []}, 400),
    ("/api/accounts/use", {"id": "missing"}, 404),
    ("/missing", {}, 404),
])
def test_http_errors_are_json(server, path, body, status):
    actual, response = request(server, path, body)
    assert actual == status and response["error"]


def test_http_invalid_json_origin_static_allowlist_and_masking(server):
    assert request(server, "/api/config", raw=b"{broken", method="POST")[0] == 400
    assert request(server, "/api/config", {}, headers={"Origin": "https://other.invalid"})[0] == 403
    assert request(server, "/api/log?offset=bad")[0] == 400
    assert request(server, "/static/../config.ini")[0] == 404
    status, data = request(server, "/api/config")
    assert status == 200 and data["Login"]["password"] == W.MASK
    status, accounts_data = request(server, "/api/accounts")
    assert status == 200 and "password" not in accounts_data["accounts"][0]


def test_http_failed_preview_clears_previous_plan(server, panel, monkeypatch):
    prepare_tasks(panel, monkeypatch)
    status, one = request(server, "/api/routes?campus=tasks_test&task=task1.json")
    assert status == 200 and one["plan_id"] == one["command"]["id"]
    assert request(server, "/api/routes?campus=missing")[0] == 400
    assert request(server, "/api/run", {"plan_id": one["plan_id"]})[0] == 409


@pytest.mark.parametrize('change', [{'Login': {'username': 'bob', 'password': W.KEEP},
                                     'User': {'token': W.KEEP}},
                                    {'User': {'device_id': 'replacement-device', 'token': W.KEEP}}])
def test_manual_identity_change_does_not_reuse_old_session_or_clobber_target(panel, change):
    before = panel['store'].read_bytes()
    W.save_config(change)
    cp = read_config(panel['config'])
    assert cp['User']['token'] == cp['User']['uuid'] == ''
    if 'Login' in change:
        assert cp['Login']['password'] == ''
    assert panel['store'].read_bytes() == before


def test_manual_identity_change_can_explicitly_supply_new_credentials(panel):
    W.save_config({'Login': {'username': 'bob', 'password': 'explicit-new-password'},
                   'User': {'device_id': 'bob-device', 'token': 'explicit-bob-token'}})
    cp = read_config(panel['config'])
    assert cp['Login']['password'] == 'explicit-new-password'
    assert cp['User']['token'] == 'explicit-bob-token'
    assert W._load_store()['accounts'][1] == panel['second']


def test_live_run_without_token_requires_explicit_login(panel, monkeypatch):
    cp = read_config(panel['config']); cp['User']['token'] = ''
    with panel['config'].open('w') as f: cp.write(f)
    W._set_plan({'id': 'preview', 'argv': ['-a']})
    monkeypatch.setattr(W.subprocess, 'Popen', lambda *a, **k: pytest.fail('must not launch interactive login'))
    with pytest.raises(W.PanelError, match='尚未登录'):
        W.run_main(['-a'], dry_run=False, plan_id='preview')


def prepare_refreshed_snapshot(panel):
    snapshot = panel['root'] / 'run-config.ini'
    cp = read_config(panel['config'])
    cp['User']['token'] = 'refreshed-alice-token'
    cp['Yun']['school_host'] = 'https://refreshed-school.invalid'
    with snapshot.open('w') as f: cp.write(f)
    W.RUN.update(dry_run=False, config_path=str(snapshot), config_hash=W._config_hash(),
                 account_id=W._account_id(panel['first']), username='alice')
    return snapshot


def test_real_run_refresh_syncs_exact_account_and_preserves_other_settings(panel):
    prepare_refreshed_snapshot(panel)
    W._sync_run_session()
    cp = read_config(panel['config'])
    store = W._load_store()
    assert cp['User']['token'] == store['accounts'][0]['token'] == 'refreshed-alice-token'
    assert cp['Yun']['school_host'] == 'https://refreshed-school.invalid'
    assert cp['Run']['preserved'] == 'yes'
    assert store['accounts'][1] == panel['second']


@pytest.mark.parametrize('external_edit', ['setting', 'identity'])
def test_run_refresh_does_not_overwrite_external_config_changes(panel, external_edit):
    prepare_refreshed_snapshot(panel)
    cp = read_config(panel['config'])
    if external_edit == 'setting': cp['Run']['preserved'] = 'changed-outside'
    else: accounts.write_account_conf(cp, panel['second'])
    with panel['config'].open('w') as f: cp.write(f)
    before = panel['store'].read_bytes(), panel['config'].read_bytes()
    W._sync_run_session()
    assert (panel['store'].read_bytes(), panel['config'].read_bytes()) == before


def test_dry_run_never_syncs_snapshot_credentials(panel):
    prepare_refreshed_snapshot(panel)
    W.RUN['dry_run'] = True
    before = panel['store'].read_bytes(), panel['config'].read_bytes()
    W._sync_run_session()
    assert (panel['store'].read_bytes(), panel['config'].read_bytes()) == before


def test_unchanged_run_token_does_not_rewrite_files(panel):
    snapshot = prepare_refreshed_snapshot(panel)
    snapshot.write_bytes(panel['config'].read_bytes())
    before = panel['store'].read_bytes(), panel['config'].read_bytes()
    W._sync_run_session()
    assert (panel['store'].read_bytes(), panel['config'].read_bytes()) == before


@pytest.mark.parametrize('marker', ['[业务拒绝]', '[人脸停止]', '[停止]', '[失败]', '跑步失败了'])
def test_cli_terminal_failure_is_not_reported_as_success_despite_exit_zero(panel, monkeypatch, marker):
    result, launches, threads = run_fake_main(panel, monkeypatch, f'print({marker!r} + " handled error")')
    threads[0].join(timeout=3)
    assert not threads[0].is_alive()
    assert W.run_status()['state'] == 'failed'
    assert W.run_status()['returncode'] == 0


def test_username_edit_keeps_same_password_only_if_explicitly_entered(panel):
    W.save_config({'Login': {'username': 'bob', 'password': panel['first']['password']}})
    assert read_config(panel['config'])['Login']['password'] == panel['first']['password']
    assert read_config(panel['config'])['User']['token'] == ''
