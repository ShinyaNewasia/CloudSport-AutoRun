"""Read-only history service checks with isolated files and simulated responses."""
import configparser
import copy
import hashlib
import json
import threading
from types import SimpleNamespace

import pytest

import accounts
import web_history as H
from yun_http import BusinessException, DecodeException, HttpStatusException


class PanelError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def account_id(item):
    return hashlib.sha256((item["username"] + "\0" + item["device_id"]).encode()).hexdigest()[:24]


@pytest.fixture
def service(tmp_path, monkeypatch):
    people = [dict(username=name, name=name.title(), token=name + "-private-token",
                   password=name + "-private-password", device_id=name + "-device",
                   device_name=name + "Phone", sys_edition="14", sys_version="14")
              for name in ["alice", "bob"]]
    store_path, conf_path = tmp_path / "accounts.json", tmp_path / "config.ini"
    store_path.write_text(json.dumps({"accounts": people, "current": "alice"}))
    conf = configparser.ConfigParser(interpolation=None)
    conf["Yun"] = {"school_host": "https://school.invalid", "publickey": "", "privatekey": "",
                   "md5key": "secret-md5-key", "cipherkey": "secret-cipher-key"}
    conf["Run"] = {"unchanged": "yes"}
    accounts.write_account_conf(conf, people[0])
    with conf_path.open("w") as f:
        conf.write(f)

    def read_conf():
        c = configparser.ConfigParser(interpolation=None)
        c.read(conf_path)
        return c

    def find(store, wanted):
        for item in store["accounts"]:
            if account_id(item) == wanted:
                return item
        raise PanelError("账户不存在", 404)

    panel = SimpleNamespace(STATE_LOCK=threading.RLock(), PanelError=PanelError,
                            account_store=accounts, _read_config=read_conf,
                            _load_store=lambda: json.loads(store_path.read_text()),
                            _find_account=find)
    calls, clients = [], []

    def response(profile, router, payload):
        who = profile.token.split("-", 1)[0]
        if router.endswith("/login/getStudentInfo"):
            return {"code": 200, "data": {"userName": who}}
        if router.endswith("listXnYearXqByStudentId"):
            return {"code": 200, "data": [{"value": "term-" + who, "key": "2026 第一学期", "sjd": "2026-09~2027-01"}]}
        if router.endswith("crsReocordInfoList"):
            assert payload["tableName"] == "term-" + who
            return {"code": 200, "data": {"rank": [
                {"month": "10", "rankList": [{"id": "record-" + who, "recordMileage": 2.1,
                                                  "duration": 630, "recordStartTime": "2026-10-01"}]},
                {"month": "11", "rankList": [{"id": "record2-" + who, "recordMileage": 2.2}]},
            ]}}
        assert router.endswith("crsReocordInfo")
        assert payload == {"tableName": "term-" + who, "id": "record-" + who}
        return {"code": 200, "data": {"id": "record-" + who, "recordMileage": 2.1,
                                         "pointsList": [{"point": "116.1,33.1"}, {"point": "116.2,33.2"}],
                                         "token": profile.token,
                                         "nested": {"password": who + "-private-password", "safe": "kept"}}}

    holder = SimpleNamespace(responder=response)

    class Client:
        def __init__(self, profile, base_url):
            self.profile = profile
            clients.append((profile, base_url))

        def post_json(self, router, body="", **kwargs):
            payload = json.loads(body) if body else None
            calls.append((self.profile.token, self.profile.device_id, router, payload))
            assert kwargs == {"raise_on_business_code": True}
            return holder.responder(self.profile, router, payload)

    monkeypatch.setattr(H, "YunClient", Client)
    before = store_path.read_bytes(), conf_path.read_bytes()
    yield SimpleNamespace(service=H.HistoryService(panel), panel=panel, people=people,
                          ids=[account_id(x) for x in people], calls=calls, clients=clients,
                          store_path=store_path, conf_path=conf_path, holder=holder)
    # Every query, including failures, must leave active identity and account store intact.
    assert (store_path.read_bytes(), conf_path.read_bytes()) == before


def test_each_selected_account_uses_own_session_and_device_without_switching(service):
    for who, person in enumerate(service.people):
        view = service.service.terms(service.ids[who])
        assert view["account_id"] == service.ids[who]
        assert view["terms"][0]["value"] == "term-" + person["username"]
        assert service.calls[-1][:2] == (person["token"], person["device_id"])
    assert service.panel._read_config()["Login"]["username"] == "alice"
    assert service.panel._load_store()["current"] == "alice"


def test_records_flatten_months_and_use_selected_table(service):
    view = service.service.records(service.ids[1], "term-bob")
    assert view["account_id"] == service.ids[1] and view["term"] == "term-bob"
    assert [row["id"] for row in view["records"]] == ["record-bob", "record2-bob"]
    assert all(call[0] == service.people[1]["token"] for call in service.calls)


def test_documented_list_fields_and_end_time_only_are_preserved(service):
    original = service.holder.responder

    def respond(profile, router, payload):
        if router.endswith("crsReocordInfoList"):
            return {"code": 200, "data": {"rank": [{"rankList": [
                {"id": "1894234322682114049", "endTime": "25日 12:04 ",
                 "recordEndTime": "2025-02-25 12:04:56", "recordMileage": 2.24,
                 "recodePace": 0.0, "recodeCadence": 0, "recodeDislikes": 0,
                 "isQualified": "1", "duration": 0}
            ]}]}}
        return original(profile, router, payload)

    service.holder.responder = respond
    row = service.service.records(service.ids[0], "term-alice")["records"][0]
    assert row["id"] == "1894234322682114049"
    assert row["endTime"] == "25日 12:04 "
    assert row["recordEndTime"] == "2025-02-25 12:04:56"
    assert row["isQualified"] == "1"
    assert row["metrics_pending"] is True


@pytest.mark.parametrize("metrics,pending", [
    ({"recodePace": 0, "recodeCadence": 0, "duration": 0}, True),
    ({"recodePace": "0", "recodeCadence": "0.0", "duration": "0"}, True),
    ({}, True),
    ({"recodePace": 4.73, "recodeCadence": 275, "duration": 636}, False),
    ({"recodePace": "0", "recodeCadence": 275, "duration": 0}, False),
])
def test_metrics_pending_only_marks_all_zero_or_missing_summary_metrics(service, metrics, pending):
    original = service.holder.responder

    def respond(profile, router, payload):
        if router.endswith("crsReocordInfoList"):
            return {"code": 200, "data": {"rank": [{"rankList": [
                {"id": "summary", "recordMileage": 2.24, **metrics}
            ]}]}}
        return original(profile, router, payload)

    service.holder.responder = respond
    row = service.service.records(service.ids[0], "term-alice")["records"][0]
    assert row["metrics_pending"] is pending


def test_detail_metrics_and_legitimate_zero_dislikes_remain_unchanged(service):
    original = service.holder.responder

    def respond(profile, router, payload):
        obj = original(profile, router, payload)
        if router.endswith("/crsReocordInfo"):
            obj["data"].update(recodePace=4.73, recodeCadence=275, duration=636, recodeDislikes=0)
        return obj

    service.holder.responder = respond
    detail = service.service.detail(service.ids[0], "term-alice", "record-alice")["detail"]
    assert (detail["recodePace"], detail["recodeCadence"], detail["duration"]) == (4.73, 275, 636)
    assert detail["recodeDislikes"] == 0


def test_detail_has_route_and_safe_downloadable_response(service):
    result = service.service.detail(service.ids[1], "term-bob", "record-bob")
    assert result["route"] == [[116.1, 33.1], [116.2, 33.2]]
    assert result["detail"]["nested"] == {"safe": "kept"}
    assert result["export"] == {"code": 200, "msg": "历史记录导出", "data": result["detail"]}
    text = json.dumps(result)
    assert "private-token" not in text and "private-password" not in text
    assert "token" not in result["detail"]
    assert len(service.clients) == 1  # One frozen account profile for the entire request chain.


@pytest.mark.parametrize("kind,data", [("terms", []), ("terms", None), ("records", {"rank": []}),
                                       ("records", {"rank": [{"rankList": []}]}), ("records", None)])
def test_empty_history_is_success(service, kind, data):
    original = service.holder.responder

    def respond(profile, router, payload):
        target = "listXnYearXqByStudentId" if kind == "terms" else "crsReocordInfoList"
        return {"code": 200, "data": data} if router.endswith(target) else original(profile, router, payload)

    service.holder.responder = respond
    if kind == "terms":
        assert service.service.terms(service.ids[0])["terms"] == []
    else:
        assert service.service.records(service.ids[0], "term-alice")["records"] == []


def test_wrong_account_term_and_record_are_rejected_before_detail_query(service):
    with pytest.raises(PanelError) as error:
        service.service.records(service.ids[0], "term-bob")
    assert error.value.status == 404
    assert len(service.calls) == 2
    with pytest.raises(PanelError) as error:
        service.service.detail(service.ids[0], "term-alice", "record-bob")
    assert error.value.status == 404
    assert not any(call[2].endswith("/crsReocordInfo") for call in service.calls)


def test_missing_account_does_not_make_service_request(service):
    with pytest.raises(PanelError) as error:
        service.service.terms("unknown")
    assert error.value.status == 404
    assert not service.calls


def test_absent_token_requires_explicit_login_without_any_service_call(service, monkeypatch):
    store = service.panel._load_store()
    store["accounts"][0]["token"] = ""
    monkeypatch.setattr(service.panel, "_load_store", lambda: copy.deepcopy(store))
    with pytest.raises(PanelError, match="先在账户管理中登录") as error:
        service.service.terms(service.ids[0])
    assert error.value.status == 401 and not service.calls


@pytest.mark.parametrize("failure", [
    BusinessException(401, "alice-private-token password=alice-private-password"),
    HttpStatusException(401, "https://school.invalid", "alice-private-token"),
    {"code": 401, "msg": "alice-private-password"},
])
def test_expired_session_returns_actionable_error_without_secret(service, failure):
    def respond(*args):
        if isinstance(failure, Exception):
            raise failure
        return failure
    service.holder.responder = respond
    with pytest.raises(PanelError, match="手动登录") as error:
        service.service.terms(service.ids[0])
    assert error.value.status == 401
    assert "private" not in str(error.value)


@pytest.mark.parametrize("failure", [
    BusinessException(500, "bob-private-password"),
    HttpStatusException(500, "https://school.invalid", "bob-private-token"),
    DecodeException("bob-private-token"),
    RuntimeError("bob-private-password"),
    ["malformed"],
])
def test_service_errors_never_echo_raw_responses_or_credentials(service, failure):
    def respond(*args):
        if isinstance(failure, Exception):
            raise failure
        return failure
    service.holder.responder = respond
    with pytest.raises(PanelError) as error:
        service.service.terms(service.ids[1])
    assert error.value.status == 502
    assert "private" not in str(error.value) and "school.invalid" not in str(error.value)


@pytest.mark.parametrize("route,data", [
    ("listXnYearXqByStudentId", {}), ("listXnYearXqByStudentId", [{"key": "missing value"}]),
    ("crsReocordInfoList", []), ("crsReocordInfoList", {"rank": "bad"}),
    ("crsReocordInfoList", {"rank": [{"rankList": [{"recordMileage": 2}]}]}),
    ("crsReocordInfo", []),
])
def test_malformed_history_shapes_are_reported_cleanly(service, route, data):
    original = service.holder.responder
    service.holder.responder = lambda p, r, v: {"code": 200, "data": data} if r.endswith(route) else original(p, r, v)
    with pytest.raises(PanelError) as error:
        service.service.detail(service.ids[0], "term-alice", "record-alice")
    assert error.value.status == 502


def test_session_is_snapshotted_even_if_active_account_changes_during_query(service, monkeypatch):
    original = service.holder.responder

    def respond(profile, router, payload):
        if router.endswith("/login/getStudentInfo"):
            return original(profile, router, payload)
        if router.endswith("listXnYearXqByStudentId"):
            monkeypatch.setattr(service.panel, "_find_account", lambda *a: service.people[1])
        return original(profile, router, payload)
    service.holder.responder = respond
    result = service.service.detail(service.ids[0], "term-alice", "record-alice")
    assert result["account_id"] == service.ids[0]
    assert all(call[0] == service.people[0]["token"] for call in service.calls)


def test_nested_secret_keys_omitted_and_bad_route_points_skipped(service):
    original = service.holder.responder

    def respond(profile, router, payload):
        obj = original(profile, router, payload)
        if router.endswith("/crsReocordInfo"):
            obj["data"]["nested"] = {"Authorization": "Bearer x", "private_key": "x", "list": [{"access_token": "x", "safe": 1}]}
            obj["data"]["pointsList"].extend([{"point": "nan,33"}, {"point": "181,33"},
                                                {"point": "malformed"}, {"point": None}, "bad"])
        return obj
    service.holder.responder = respond
    result = service.service.detail(service.ids[0], "term-alice", "record-alice")
    assert result["detail"]["nested"] == {"list": [{"safe": 1}]}
    assert len(result["route"]) == 2


def test_numeric_ids_are_preserved_as_strings(service):
    original = service.holder.responder

    def respond(profile, router, payload):
        if router.endswith("listXnYearXqByStudentId"):
            return {"code": 200, "data": [{"value": 20261, "key": "2026学期"}]}
        if router.endswith("crsReocordInfoList"):
            assert payload == {"tableName": "20261"}
            return {"code": 200, "data": {"rank": [{"rankList": [{"id": 1234567890123456789}]}]}}
        if router.endswith("crsReocordInfo"):
            return {"code": 200, "data": {"id": 1234567890123456789,
                                           "studentId": 1234567890123456788,
                                           "recordMileage": 2.1, "pointsList": []}}
        return original(profile, router, payload)
    service.holder.responder = respond
    assert service.service.terms(service.ids[0])["terms"][0]["value"] == "20261"
    assert service.service.records(service.ids[0], "20261")["records"][0]["id"] == "1234567890123456789"
    detail = service.service.detail(service.ids[0], "20261", "1234567890123456789")
    assert detail["export"]["data"]["id"] == "1234567890123456789"
    assert detail["export"]["data"]["studentId"] == "1234567890123456788"
    assert detail["export"]["data"]["recordMileage"] == 2.1


def test_copied_token_for_another_user_cannot_expose_their_history(service):
    service.holder.responder = lambda *args: {"code": 200, "data": {"userName": "bob"}}
    with pytest.raises(PanelError, match="会话与学号不一致") as error:
        service.service.terms(service.ids[0])
    assert error.value.status == 401
    assert [row[2] for row in service.calls] == ["/login/getStudentInfo"]


def test_missing_identity_is_not_treated_as_authorized_history_access(service):
    service.holder.responder = lambda *args: {"code": 200, "data": {}}
    with pytest.raises(PanelError, match="核对的账户身份") as error:
        service.service.terms(service.ids[0])
    assert error.value.status == 502
    assert [row[2] for row in service.calls] == ["/login/getStudentInfo"]


@pytest.mark.parametrize("patch", [{"pointsList": 42}, {"id": "other-record"}])
def test_detail_identity_and_route_shape_errors_are_actionable(service, patch):
    original = service.holder.responder

    def respond(profile, router, payload):
        obj = original(profile, router, payload)
        if router.endswith("/crsReocordInfo"):
            obj["data"].update(patch)
        return obj
    service.holder.responder = respond
    with pytest.raises(PanelError) as error:
        service.service.detail(service.ids[0], "term-alice", "record-alice")
    assert error.value.status == 502


def test_numeric_business_strings_are_not_changed_by_password_redaction(service, monkeypatch):
    store = service.panel._load_store()
    store["accounts"][0]["password"] = "116.1"
    monkeypatch.setattr(service.panel, "_load_store", lambda: copy.deepcopy(store))
    result = service.service.detail(service.ids[0], "term-alice", "record-alice")
    assert result["export"]["data"]["pointsList"][0]["point"] == "116.1,33.1"
