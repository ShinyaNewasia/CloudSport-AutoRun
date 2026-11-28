"""Read-only history queries using the selected account's own session."""
import copy
import json
import math

from yun_http import BusinessException, DecodeException, HttpStatusException, YunClient, profile_from_conf


SECRET_KEYS = {
    "password", "token", "accesstoken", "refreshtoken", "authorization", "cookie",
    "setcookie", "privatekey", "cipherkey", "cipherkeyencrypted", "md5key", "mapkey",
    "sign", "secret", "appsecret", "credentials",
}
RECORD_FIELDS = (
    "id", "recordStartTime", "recordEndTime", "endTime", "recordMileage", "recodePace",
    "recodeCadence", "duration", "recodeDislikes", "isStandard", "isCheat",
    "raType", "raRunArea", "recordStatus", "status", "isQualified",
)
PUBLIC_STRING_FIELDS = set(RECORD_FIELDS) | {
    "point", "runMileage", "runTime", "runStep", "speed", "speedType", "ts",
    "tableName", "value",
}


def _key(value):
    return str(value).lower().replace("_", "").replace("-", "")


def _sanitize(value, secrets, field=None):
    if isinstance(value, dict):
        return {key: _sanitize(item, secrets, key) for key, item in value.items()
                if _key(key) not in SECRET_KEYS}
    if isinstance(value, list):
        return [_sanitize(item, secrets) for item in value]
    if isinstance(value, int) and abs(value) > 2**53 - 1:
        # Keep long record identifiers exact when the browser parses JSON.
        return str(value)
    if isinstance(value, str):
        # Keep identifiers, coordinates and metrics usable even if their numeric
        # text coincidentally contains part of a locally stored password.
        if field in PUBLIC_STRING_FIELDS:
            return value
        for secret in secrets:
            if len(secret) >= 4:
                value = value.replace(secret, "[hidden]")
            elif value == secret:
                value = "[hidden]"
        return value
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _metrics_pending(record):
    """List endpoints can return zero placeholders before details are loaded."""
    for field in ("recodePace", "recodeCadence", "duration"):
        value = record.get(field)
        if value is None:
            continue
        try:
            if float(value) != 0:
                return False
        except (TypeError, ValueError):
            return False
    return True


class HistoryService:
    def __init__(self, panel):
        self.panel = panel

    def _snapshot(self, account_id):
        panel = self.panel
        with panel.STATE_LOCK:
            item = copy.deepcopy(panel._find_account(panel._load_store(), account_id))
            conf = panel._read_config()
            panel.account_store.write_account_conf(conf, item)
        if not (item.get("token") or "").strip():
            raise panel.PanelError("该账户尚未登录，请先在账户管理中登录后再查询历史", 401)
        hidden = {value for section in conf.sections() for key, value in conf[section].items()
                  if _key(key) in SECRET_KEYS and value}
        try:
            client = YunClient(profile_from_conf(conf), base_url=conf.get("Yun", "school_host"))
        except Exception:
            raise panel.PanelError("账户或学校配置不完整，请检查配置后再查询历史", 400) from None
        identity = self._post(client, "/login/getStudentInfo").get("data")
        if not isinstance(identity, dict) or identity.get("userName") in (None, ""):
            raise panel.PanelError("服务端未返回可核对的账户身份，请稍后重试", 502)
        if str(identity["userName"]) != str(item["username"]):
            raise panel.PanelError("该账户会话与学号不一致，请在账户管理中手动登录后重新查询", 401)
        return client, tuple(sorted(hidden, key=len, reverse=True))

    def _post(self, client, router, body=""):
        panel = self.panel
        try:
            obj = client.post_json(router, body, raise_on_business_code=True)
        except BusinessException as exc:
            if str(exc.code) == "401":
                raise panel.PanelError("该账户登录已失效，请在账户管理中手动登录后重新查询", 401) from None
            raise panel.PanelError("服务端拒绝历史查询，请稍后重试或检查账户状态", 502) from None
        except HttpStatusException as exc:
            if exc.status == 401:
                raise panel.PanelError("该账户登录已失效，请在账户管理中手动登录后重新查询", 401) from None
            raise panel.PanelError("历史服务暂时无法连接，请稍后重试", 502) from None
        except DecodeException:
            raise panel.PanelError("历史服务响应无法解码，请稍后重试", 502) from None
        except Exception:
            raise panel.PanelError("历史查询失败，请检查网络和学校配置后重试", 502) from None
        if not isinstance(obj, dict) or obj.get("code") != 200:
            if isinstance(obj, dict) and str(obj.get("code")) == "401":
                raise panel.PanelError("该账户登录已失效，请在账户管理中手动登录后重新查询", 401)
            raise panel.PanelError("历史服务返回了无效响应，请稍后重试", 502)
        return obj

    def _terms(self, client, secrets):
        rows = self._post(client, "/run/listXnYearXqByStudentId").get("data")
        if rows is None:
            return []
        if not isinstance(rows, list):
            raise self.panel.PanelError("历史学期数据格式不正确，请稍后重试", 502)
        terms = []
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("value"), (str, int)):
                raise self.panel.PanelError("历史学期数据缺少学期标识，请稍后重试", 502)
            value = str(row["value"])
            if not value:
                raise self.panel.PanelError("历史学期数据缺少学期标识，请稍后重试", 502)
            term = _sanitize({"key": str(row.get("key") or value),
                              "sjd": str(row.get("sjd") or "")}, secrets)
            term["value"] = value
            terms.append(term)
        return terms

    def _records(self, client, secrets, term):
        if term not in {row["value"] for row in self._terms(client, secrets)}:
            raise self.panel.PanelError("所选账户没有这个学期，请重新选择学期", 404)
        data = self._post(client, "/run/crsReocordInfoList", json.dumps({"tableName": term})).get("data")
        if data is None:
            return []
        if not isinstance(data, dict) or not isinstance(data.get("rank", []), list):
            raise self.panel.PanelError("历史记录列表格式不正确，请稍后重试", 502)
        records = []
        for month in data.get("rank", []):
            if not isinstance(month, dict) or not isinstance(month.get("rankList", []), list):
                raise self.panel.PanelError("历史月份记录格式不正确，请稍后重试", 502)
            for row in month.get("rankList", []):
                if not isinstance(row, dict) or not isinstance(row.get("id"), (str, int)):
                    raise self.panel.PanelError("历史记录缺少记录标识，请稍后重试", 502)
                result = {key: row[key] for key in RECORD_FIELDS if key in row}
                result = _sanitize(result, secrets)
                result["id"] = str(row["id"])
                result["metrics_pending"] = _metrics_pending(row)
                records.append(result)
        return records

    def terms(self, account_id):
        client, secrets = self._snapshot(account_id)
        return {"account_id": account_id, "terms": self._terms(client, secrets)}

    def records(self, account_id, term):
        client, secrets = self._snapshot(account_id)
        term = str(term or "")
        return {"account_id": account_id, "term": term,
                "records": self._records(client, secrets, term)}

    def detail(self, account_id, term, record_id):
        client, secrets = self._snapshot(account_id)
        term, record_id = str(term or ""), str(record_id or "")
        if record_id not in {row["id"] for row in self._records(client, secrets, term)}:
            raise self.panel.PanelError("所选学期没有这条记录，请刷新记录列表", 404)
        obj = self._post(client, "/run/crsReocordInfo",
                         json.dumps({"tableName": term, "id": record_id}))
        data = obj.get("data")
        if data is None:
            raise self.panel.PanelError("这条历史记录已不可用，请刷新记录列表", 404)
        if not isinstance(data, dict):
            raise self.panel.PanelError("历史记录详情格式不正确，请稍后重试", 502)
        if data.get("id") is not None and str(data["id"]) != record_id:
            raise self.panel.PanelError("历史详情与所选记录不一致，请刷新记录列表", 502)
        points = data.get("pointsList") or []
        if not isinstance(points, list):
            raise self.panel.PanelError("历史轨迹数据格式不正确，请稍后重试", 502)
        safe = _sanitize(data, secrets)
        route = []
        for point in points:
            if not isinstance(point, dict):
                continue
            try:
                lon, lat = [float(value) for value in point.get("point", "").split(",")]
            except (ValueError, AttributeError):
                continue
            if math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90:
                route.append([lon, lat])
        return {"account_id": account_id, "term": term, "record_id": record_id,
                "detail": safe, "route": route,
                "export": {"code": 200, "msg": "历史记录导出", "data": safe}}
