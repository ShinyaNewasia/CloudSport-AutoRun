"""Local, read-only overview of admitted executions and their frozen routes."""
import copy
import json
import math
import re
import time
from pathlib import Path


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def route_snapshot(task, source, scheme="base"):
    """Project only route coordinates and task metrics; never retain account data."""
    data = task.get("data", task) if isinstance(task, dict) else {}
    if not isinstance(data, dict):
        data = {}
    rows = data.get("pointsList") or []
    if not isinstance(rows, list):
        rows = []
    points = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            lon, lat = [float(part) for part in row.get("point", "").split(",")]
        except (ValueError, AttributeError):
            continue
        if math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90:
            points.append([lon, lat])
    distance = _number(data.get("recordMileage"))
    if distance is None and rows and isinstance(rows[-1], dict):
        distance = _number(rows[-1].get("runMileage"))
    if distance is not None and distance > 100:
        distance /= 1000
    duration = _number(data.get("duration"))
    if duration is None and rows and isinstance(rows[-1], dict):
        duration = _number(rows[-1].get("runTime"))
    return {"source": str(source or ""), "scheme": scheme, "points": points,
            "points_count": len(points), "distance_km": distance, "duration_s": duration}


def route_file_snapshot(path, source, scheme="base"):
    try:
        task = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return route_snapshot({}, source, scheme)
    return route_snapshot(task, source, scheme)


def safe_account(item, account_id=""):
    return {"id": account_id, **{key: str(item.get(key) or "") for key in
            ("username", "name", "device_name", "sys_edition", "last_used")},
            "has_token": bool(item.get("token"))}


_PROGRESS_MARKER = re.compile(r"\[progress\] current=(\d+) total=(\d+)")


def process_progress(log, state):
    """Project bounded, explicit traversal markers into a public progress value."""
    marker = None
    for line in str(log or "")[-8192:].splitlines()[-100:]:
        match = _PROGRESS_MARKER.fullmatch(line.strip())
        if match:
            current, total = map(int, match.groups())
            if total > 0 and 0 <= current <= total:
                marker = (current, total)
    if state == "succeeded":
        return {"completed": marker[0] if marker else None,
                "total": marker[1] if marker else None, "percent": 100, "phase": "complete"}
    if marker is None:
        return {"completed": None, "total": None, "percent": None,
                "phase": "unknown" if state == "running" else state}
    current, total = marker
    percent = min(99, int(current * 100 / total))
    return {"completed": current, "total": total, "percent": percent,
            "phase": ("finishing" if current == total else "traversal") if state == "running" else state}


class DashboardService:
    def __init__(self, panel):
        self.panel = panel

    def account_snapshot(self, cp):
        p = self.panel
        account_id = p._current_id(cp)
        effective = {"username": cp.get("Login", "username", fallback=""),
                     "device_name": cp.get("User", "device_name", fallback=""),
                     "sys_edition": cp.get("User", "sys_edition", fallback=""),
                     "token": cp.get("User", "token", fallback="")}
        for item in p._load_store()["accounts"]:
            if p._account_id(item) == account_id:
                return safe_account({**item, **effective}, account_id)
        if not effective["username"]:
            return None
        return safe_account(effective, account_id)

    def _secrets(self, cp, store):
        hidden = {value for sec in cp.sections() for key, value in cp[sec].items()
                  if key.lower() in self.panel.SENSITIVE_KEYS and value}
        for item in store["accounts"]:
            hidden.update(str(value) for key, value in item.items()
                          if key.lower() in self.panel.SENSITIVE_KEYS and value)
        hidden.update(self.panel.RUN.get("secrets") or [])
        return sorted(hidden, key=len, reverse=True)

    @staticmethod
    def _text(value, hidden):
        text = str(value or "")
        for secret in hidden:
            if len(secret) >= 4:
                text = text.replace(secret, "***")
            elif text == secret:
                text = "***"
        return text

    def _entries(self):
        p = self.panel
        entries = []
        run = p.RUN
        if run.get("run_id"):
            account = copy.deepcopy(run.get("_dashboard_account"))
            if account is None and run.get("username"):
                account = safe_account({"username": run["username"]}, run.get("account_id", ""))
            geometry = run.get("_dashboard_route") or route_snapshot({}, "", "base")
            entries.append({"id": "single:" + run["run_id"], "kind": "single",
                            "run_id": run["run_id"], "account": account,
                            "state": run["state"], "dry_run": run["dry_run"],
                            "started_at": run["started_at"], "finished_at": run["finished_at"],
                            "_geometry": geometry})
        batch = p.WORKFLOWS._batch
        for job in batch["jobs"]:
            geometry = job.get("_dashboard_route") or route_snapshot({}, job["task"], "base")
            entries.append({"id": "batch:" + batch["batch_id"] + ":" + job["id"], "kind": "batch",
                            "batch_id": batch["batch_id"], "job_id": job["id"],
                            "account": safe_account(job["_account"], job["account_id"]),
                            "state": job["state"], "dry_run": batch["dry_run"],
                            "started_at": job["started_at"], "finished_at": job["finished_at"],
                            "_geometry": geometry})
        def order(entry):
            priority = 0 if entry["state"] == "running" else 1 if entry["state"] == "queued" else 2
            return priority, -(_number(entry["finished_at"] or entry["started_at"]) or 0)
        return sorted(entries, key=order)

    def snapshot(self):
        p = self.panel
        with p.STATE_LOCK:
            cp, store = p._read_config(), p._load_store()
            hidden = self._secrets(cp, store)
            accounts = [safe_account(item, p._account_id(item)) for item in store["accounts"]]
            current = self.account_snapshot(cp)
            single, batch = p.run_status(), p.WORKFLOWS.batch_status()
            single["progress"] = process_progress("".join(p.RUN.get("buf", [])[-100:]), single["state"])
            single["account"] = copy.deepcopy(p.RUN.get("_dashboard_account"))
            single["route_id"] = "single:" + single["run_id"] if single["run_id"] else None
            batch_logs = {job["id"]: job.get("_log", "") for job in p.WORKFLOWS._batch["jobs"]}
            lines = "".join(p.RUN.get("buf", [])[-100:]).splitlines()
            single["log_tail"] = self._text("\n".join(line for line in lines
                                                       if not line.lstrip().startswith("$ "))[-4000:], hidden)
            for job in batch["jobs"]:
                job["route_id"] = "batch:" + batch["batch_id"] + ":" + job["id"]
                job["progress"] = process_progress(batch_logs.get(job["id"], ""), job["state"])
            login = {key: p.LOGIN.get(key) for key in ("running", "account_id", "message", "error")}
            for key in ("message", "error"):
                login[key] = self._text(login[key], hidden)
            refresh = p.WORKFLOWS.refresh_status()
            refresh["message"] = self._text(refresh["message"], hidden)
            refresh["error"] = self._text(refresh["error"], hidden)
            for result in refresh["results"]:
                result["message"] = self._text(result["message"], hidden)
            routes, activity = [], []
            labels = {"running": "正在运行", "queued": "等待启动", "succeeded": "已完成",
                      "failed": "执行失败", "timed_out": "已超时", "stopped": "已停止", "cancelled": "已取消"}
            for entry in self._entries():
                geometry = entry["_geometry"]
                public = {key: value for key, value in entry.items() if key != "_geometry"}
                public.update({key: geometry[key] for key in
                               ("source", "scheme", "points_count", "distance_km", "duration_s")})
                public["route_available"] = bool(geometry["points"])
                routes.append(public)
                account = entry["account"] or {}
                activity.append({"kind": entry["kind"], "account_label": account.get("name") or account.get("username") or "未记录账户",
                                 "state": entry["state"], "message": labels.get(entry["state"], entry["state"]),
                                 "started_at": entry["started_at"], "finished_at": entry["finished_at"],
                                 "target": "p3" if entry["kind"] == "single" else "p5"})
            return {"updated_at": time.time(), "accounts": {"total": len(accounts),
                    "saved_sessions": sum(account["has_token"] for account in accounts),
                    "current": current, "items": accounts}, "single": single, "batch": batch,
                    "login": login, "refresh": refresh, "routes": routes, "activity": activity}

    def route(self, route_id):
        with self.panel.STATE_LOCK:
            entry = next((row for row in self._entries() if row["id"] == route_id), None)
            if entry is None:
                raise self.panel.PanelError("运行路线已更新，请刷新总览", 404)
            geometry = entry["_geometry"]
            if not geometry["points"]:
                raise self.panel.PanelError("这次任务没有可显示的路线快照", 404)
            return {"id": route_id, **copy.deepcopy(geometry)}
