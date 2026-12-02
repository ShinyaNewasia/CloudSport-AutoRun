"""Account edits, read-only profile refreshes and isolated batch jobs for the WebUI."""
from __future__ import annotations

import configparser
import copy
import math
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import threading
import time
import os

from yun_http import YunClient, profile_from_conf
from web_dashboard import route_file_snapshot


class AccountWorkflows:
    def __init__(self, panel):
        self.panel = panel
        self._refresh = {"running": False, "job_id": "", "message": "", "error": "", "results": []}
        self._refresh_thread = None
        self._plan = None
        self._batch = {"running": False, "batch_id": "", "state": "idle", "dry_run": True,
                       "started_at": None, "finished_at": None, "jobs": []}
        self._stop = threading.Event()
        self._scheduler = None

    def is_busy(self):
        return self._refresh["running"] or self._batch["running"]

    def _selected(self, ids):
        p = self.panel
        if not isinstance(ids, list) or not ids or any(not isinstance(i, str) for i in ids):
            raise p.PanelError("请至少选择一个账户")
        if len(ids) != len(set(ids)):
            raise p.PanelError("请勿重复选择同一个账户")
        store = p._load_store()
        return [copy.deepcopy(p._find_account(store, i)) for i in ids]

    @staticmethod
    def _session(item):
        fields = ("username", "password", "token", "device_id", "device_name", "sys_edition",
                  "sys_version", "uuid", "android_id", "serial", "brand", "model")
        return tuple(str(item.get(k) or "") for k in fields)

    def edit(self, payload):
        p = self.panel
        with p.STATE_LOCK:
            p._require_idle()
            store, cp = p._load_store(), p._read_config()
            item = p._find_account(store, payload.get("id"))
            if any(k in payload and payload[k] != item.get(k, "") for k in ("username", "device_id")):
                raise p.PanelError("学号和 Device ID 不能通过账户编辑修改")
            updated = dict(item)
            for field in ("name", "password", "device_name", "sys_edition"):
                if field not in payload or payload[field] in (p.KEEP, p.MASK):
                    continue
                if not isinstance(payload[field], str):
                    raise p.PanelError("账户字段必须是文本")
                updated[field] = payload[field] if field == "password" else payload[field].strip()
            if any(field in payload and not updated.get(field) for field in ("device_name", "sys_edition")):
                raise p.PanelError("设备名称和 Android 版本不能为空")
            # 设备名/系统版本一旦变化就重新归一化：裸品牌名补成真机型号，brand 与 model
            # 跟着一起改，避免出现 device_name 说 Xiaomi(24129PN74C) 而 brand/model 还停在旧值。
            if any(updated.get(k) != item.get(k) for k in ("device_name", "sys_edition")):
                name, brand, model, version = p.normalize_device(
                    updated.get("device_name"), updated.get("sys_edition"))
                updated.update(device_name=name, brand=brand, model=model,
                               sys_edition=version, sys_version=version)
            device_changed = any(updated.get(k) != item.get(k) for k in ("device_name", "sys_edition"))
            if device_changed:
                updated.update(token="", uuid="")
            current = p._current_id(cp) == p._account_id(item)
            identity_fields_changed = any(updated.get(k) != item.get(k) for k in ("password", "device_name", "sys_edition"))
            item.update(updated)
            if current and identity_fields_changed:
                p.account_store.write_account_conf(cp, item)
                p._write_config(cp)
            p._save_store(store)
            p._set_plan({})
            self._plan = None
            return {"ok": True, "id": p._account_id(item)}

    def refresh(self, payload):
        p = self.panel
        with p.STATE_LOCK:
            p._require_idle()
            items = self._selected(payload.get("ids"))
            cp = p._read_config()
            job_id = secrets.token_hex(12)
            self._refresh = {"running": True, "job_id": job_id, "message": "正在刷新账户资料…",
                             "error": "", "results": []}
            self._refresh_thread = threading.Thread(target=self._refresh_worker, args=(items, cp), daemon=True)
            self._refresh_thread.start()
            return {"ok": True, "job_id": job_id}

    def refresh_status(self):
        with self.panel.STATE_LOCK:
            return copy.deepcopy(self._refresh)

    def _refresh_worker(self, items, base):
        p = self.panel
        for item in items:
            account_id = p._account_id(item)
            try:
                if not item.get("token"):
                    raise p.PanelError("尚未登录，请先手动登录", 401)
                cp = copy.deepcopy(base)
                p.account_store.write_account_conf(cp, item)
                obj = YunClient(profile_from_conf(cp), base_url=cp.get("Yun", "school_host")).post_json(
                    "/login/getStudentInfo", "", raise_on_business_code=True)
                if not isinstance(obj, dict) or obj.get("code") != 200 or not isinstance(obj.get("data"), dict):
                    raise p.PanelError("账户资料响应格式无效")
                data = obj["data"]
                if str(data.get("userName") or "") != item["username"]:
                    raise p.PanelError("返回的学号不匹配，未更新资料")
                with p.STATE_LOCK:
                    store = p._load_store()
                    target = p._find_account(store, account_id)
                    if self._session(target) != self._session(item):
                        raise p.PanelError("账户会话已变化，请重新刷新")
                    for source, destination in (("realName", "name"), ("nickName", "name"),
                                                ("className", "class_name"), ("facName", "fac_name"),
                                                ("schoolName", "school_name")):
                        if data.get(source) and not (source == "nickName" and data.get("realName")):
                            target[destination] = str(data[source]).strip()
                    if data.get("sex") is not None:
                        target["sex"] = data["sex"]
                    p._save_store(store)
                result = {"id": account_id, "ok": True, "message": "资料已刷新"}
            except Exception as exc:
                code = getattr(exc, "code", getattr(exc, "status", None))
                if code == 401:
                    message = "登录已失效或尚未登录，请先手动登录"
                elif isinstance(exc, p.PanelError):
                    message = str(exc)
                else:
                    # 带上异常类型和首句原因：只回一句「请检查网络和账户配置」会把
                    # 「密钥被写坏导致 base64 解码失败」这类确定性错误伪装成网络问题。
                    detail = str(exc).strip().splitlines()[0][:120] if str(exc).strip() else ""
                    message = f"资料刷新失败（{type(exc).__name__}"
                    message += f"：{detail}）" if detail else "）"
                result = {"id": account_id, "ok": False, "message": message}
            with p.STATE_LOCK:
                self._refresh["results"].append(result)
                self._refresh["message"] = f"已处理 {len(self._refresh['results'])}/{len(items)} 个账户"
        with p.STATE_LOCK:
            failed = sum(not row["ok"] for row in self._refresh["results"])
            self._refresh.update(running=False, message=f"资料刷新完成：成功 {len(items)-failed}，失败 {failed}")

    def _number(self, payload, key, default, minimum, maximum=None, integer=False):
        value = payload.get(key, default)
        if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
                or value < minimum or (maximum is not None and value > maximum)
                or (integer and int(value) != value)):
            raise self.panel.PanelError(f"{key} 参数无效")
        return int(value) if integer else value

    def _route_seed(self, value, *, default=None, optional=False):
        if optional and (value is None or value == ""):
            return None
        if value is None:
            value = default
        if isinstance(value, bool):
            raise self.panel.PanelError("seed 参数无效")
        if isinstance(value, str):
            if not value.isascii() or not value.isdecimal():
                raise self.panel.PanelError("seed 参数无效")
            value = int(value)
        if not isinstance(value, int) or not 0 <= value <= 2**63 - 1:
            raise self.panel.PanelError("seed 参数无效")
        return value

    def _generated_preview(self, settings, seed):
        p = self.panel
        query = {"scheme": [settings["scheme"]]}
        if settings["scheme"] == "config":
            query["config"] = [settings["config"]]
            if seed is not None:
                query["seed"] = [str(seed)]
        else:
            query.update(src=[settings["src"]], seed=[str(seed)], interval=[str(settings["interval"])])
            if settings["min"] is not None:
                query["min"] = [str(settings["min"])]
            if settings["max"] is not None:
                query["max"] = [str(settings["max"])]
        result = p.build_preview(query)
        if result.get("error"):
            hint = result.get("window_hint")
            raise p.PanelError(result["error"] + (" " + hint if hint else ""))
        if not result.get("command", {}).get("argv") or not result.get("command", {}).get("route_file"):
            raise p.PanelError("路线预览未返回可执行计划")
        return result

    def batch_preview(self, payload):
        p = self.panel
        with p.STATE_LOCK:
            p._require_idle()
            # A failed replacement preview must never leave an older plan startable.
            self._plan = None
            items = self._selected(payload.get("ids"))
            scheme = payload.get("scheme", "base")
            if not isinstance(scheme, str) or scheme not in ("base", "config", "deform"):
                raise p.PanelError("路线方案无效")
            campus = payload.get("campus")
            campuses = p.list_campuses() if scheme == "base" else {}
            if scheme == "base" and (not isinstance(campus, str) or campus not in campuses):
                raise p.PanelError("请选择有效的轨迹目录")
            dry = payload.get("dry_run", True)
            shared = payload.get("allow_shared_device", False)
            if not isinstance(dry, bool) or not isinstance(shared, bool):
                raise p.PanelError("演练和共享设备选项必须是布尔值")
            settings = {"scheme": scheme,
                        "concurrency": self._number(payload, "concurrency", 3, 1, 16, True),
                        "stagger": self._number(payload, "stagger", 60, 0),
                        "timeout": self._number(payload, "timeout", 2700, 0.01),
                        "dry_run": dry, "allow_shared_device": shared}
            if scheme == "base":
                settings["campus"] = campus
            elif scheme == "config":
                config_name = payload.get("config")
                if not isinstance(config_name, str) or not config_name:
                    raise p.PanelError("请选择本地合成配置")
                settings["config"] = config_name
                settings["seed"] = self._route_seed(payload.get("seed", ""), optional=True)
            else:
                src = payload.get("src")
                if not isinstance(src, str) or not src:
                    raise p.PanelError("请选择参考底图")
                settings["src"] = src
                settings["seed"] = self._route_seed(payload.get("seed"), default=31337)
                settings["interval"] = self._number(payload, "interval", 2, 1, integer=True)
                for key in ("min", "max"):
                    value = payload.get(key)
                    if value in (None, ""):
                        settings[key] = None
                    elif isinstance(value, bool):
                        raise p.PanelError(f"{key} 参数无效")
                    else:
                        try:
                            value = float(value)
                        except (TypeError, ValueError):
                            raise p.PanelError(f"{key} 参数无效") from None
                        if not math.isfinite(value):
                            raise p.PanelError(f"{key} 参数无效")
                        settings[key] = value
                if (settings["min"] is not None and settings["min"] < 0
                        or settings["max"] is not None and settings["max"] < 0
                        or settings["min"] is not None and settings["max"] is not None
                        and settings["min"] > settings["max"]):
                    raise p.PanelError("里程范围无效")
            users, devices = set(), set()
            for item in items:
                user, device = item.get("username"), item.get("device_id")
                if not user or not device:
                    raise p.PanelError("所选账户缺少学号或设备信息，请先补全")
                if user in users:
                    raise p.PanelError("每批只能为同一学号选择一台设备")
                if device in devices and not shared:
                    raise p.PanelError("所选账户使用相同 Device ID，请取消重复设备或明确允许共享设备")
                if not dry and not item.get("token"):
                    raise p.PanelError("所选账户尚未登录，请先逐个登录再真实执行", 409)
                users.add(user); devices.add(device)
            chosen = []
            if scheme == "base":
                files = campuses[campus]
                if len(files) < len(items):
                    raise p.PanelError("轨迹数量不足，无法为每个账户分配独立轨迹")
                chosen = secrets.SystemRandom().sample(files, len(items))
            plan_id = secrets.token_hex(12)
            directory = Path(p.SEND_DIR) / "batches" / plan_id
            directory.mkdir(parents=True, mode=0o700)
            base = p._read_config()
            jobs = []
            first_seed = None
            for index, item in enumerate(items):
                job_id = secrets.token_hex(12)
                job_dir = directory / job_id
                job_dir.mkdir(mode=0o700)
                if scheme == "base":
                    filename = chosen[index]
                    task_dir = job_dir / "tasks"
                    task_dir.mkdir()
                    shutil.copyfile(Path(p.BASE_DIR) / campus / filename, task_dir / filename)
                    task = f"{campus}/{filename}"
                    args = ["-a", "-t", str(task_dir)]
                    if dry:
                        args += ["--dry-run", "--dry-home", p._drill_fixture(str(job_dir / "dry_home.json"))]
                    route_path = task_dir / filename
                    route_source = task
                    route_scheme = "base"
                    seed = None
                    distance_km = None
                else:
                    seed = settings["seed"] if index == 0 else first_seed + index
                    if seed is not None and seed > 2**63 - 1:
                        raise p.PanelError("账户数量导致 seed 超出允许范围")
                    preview = self._generated_preview(settings, seed)
                    selection = preview.get("selection") or {}
                    resolved_seed = selection.get("seed", seed)
                    if resolved_seed is None:
                        raise p.PanelError("路线预览未返回有效 seed")
                    first_seed = int(resolved_seed) if index == 0 else first_seed
                    seed = int(resolved_seed)
                    command = preview["command"]
                    args = list(command["argv"])
                    if dry:
                        args += list(command.get("dry") or [])
                    route_path = Path(command["route_file"])
                    route_source = selection.get("source") or command.get("route_source", "")
                    route_scheme = command.get("route_scheme", scheme)
                    distance_km = (preview.get("metrics") or {}).get("send_len_km", preview.get("send_km"))
                    task = (f"{settings['config']} · seed={seed}" if scheme == "config"
                            else f"{settings['src']} · seed={seed}")
                cp = copy.deepcopy(base)
                p.account_store.write_account_conf(cp, item)
                config_path = job_dir / "config.ini"
                self._write_private_config(config_path, cp)
                hidden = {str(value) for sec in cp.sections() for key, value in cp[sec].items()
                          if key.lower() in p.SENSITIVE_KEYS and value}
                jobs.append({"id": job_id, "account_id": p._account_id(item), "username": item["username"],
                             "name": item.get("name", ""), "task": task, "scheme": route_scheme,
                             "seed": seed, "distance_km": distance_km, "state": "queued",
                             "returncode": None, "started_at": None, "finished_at": None, "message": "等待启动",
                             "_account": item, "_config": str(config_path), "_args": args,
                             "_dashboard_route": route_file_snapshot(route_path, route_source, route_scheme),
                             "_log": "", "_base": 0, "_hidden": sorted(hidden, key=len, reverse=True),
                             "_proc": None, "_reader": None, "_failure": False, "_deadline": None,
                             "_stop_at": None, "_timeout": False})
            self._plan = {"id": plan_id, "jobs": jobs, "settings": settings,
                          "config_hash": p._config_hash()}
            return {"plan_id": plan_id, "jobs": [self._public_job(j) for j in jobs], "settings": dict(settings)}

    @staticmethod
    def _write_private_config(path, cp):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            cp.write(f)

    def batch_start(self, payload):
        p = self.panel
        with p.STATE_LOCK:
            p._require_idle()
            plan = self._plan
            if not plan or not payload.get("plan_id") or payload["plan_id"] != plan["id"]:
                raise p.PanelError("批量计划已失效，请重新生成计划", 409)
            dry = payload.get("dry_run", True)
            if not isinstance(dry, bool) or dry != plan["settings"]["dry_run"]:
                raise p.PanelError("执行模式已改变，请重新生成计划", 409)
            if p._config_hash() != plan["config_hash"]:
                self._plan = None
                raise p.PanelError("配置已变化，请重新生成批量计划", 409)
            store = p._load_store()
            for job in plan["jobs"]:
                try:
                    target = p._find_account(store, job["account_id"])
                except p.PanelError:
                    raise p.PanelError("账户已变化，请重新生成批量计划", 409)
                if self._session(target) != self._session(job["_account"]):
                    raise p.PanelError("账户会话已变化，请重新生成批量计划", 409)
                if not dry and not target.get("token"):
                    raise p.PanelError("账户尚未登录，请先手动登录", 409)
            self._stop = threading.Event()
            self._batch = {"running": True, "batch_id": plan["id"], "state": "running", "dry_run": dry,
                           "started_at": time.time(), "finished_at": None, "jobs": plan["jobs"],
                           "_settings": plan["settings"], "_config_hash": plan["config_hash"]}
            self._plan = None
            self._scheduler = threading.Thread(target=self._schedule, daemon=True)
            self._scheduler.start()
            return {"ok": True, "batch_id": self._batch["batch_id"]}

    @staticmethod
    def _public_job(job):
        keys = ("id", "account_id", "username", "name", "task", "state", "returncode",
                "started_at", "finished_at", "message")
        public = {key: job[key] for key in keys}
        for key in ("scheme", "seed", "distance_km"):
            if key in job:
                public[key] = job[key]
        return public

    def batch_status(self):
        with self.panel.STATE_LOCK:
            batch = self._batch
            out = {key: batch[key] for key in ("running", "batch_id", "state", "dry_run", "started_at", "finished_at")}
            out["jobs"] = [self._public_job(job) for job in batch["jobs"]]
            states = ("queued", "running", "succeeded", "failed", "timed_out", "cancelled", "stopped")
            out["summary"] = {key: sum(job["state"] == key for job in batch["jobs"]) for key in states}
            out["summary"]["total"] = len(batch["jobs"])
            return out

    def _append(self, job, line):
        for secret in job["_hidden"]:
            line = line.replace(secret, "***")
        job["_log"] += line
        excess = len(job["_log"]) - self.panel.LOG_LIMIT
        if excess > 0:
            job["_base"] += excess
            job["_log"] = job["_log"][excess:]
        # 同步落盘到任务目录：日志只留在内存时，主进程一旦崩溃或被关掉，
        # 失败原因就彻底不可追溯（2026-12-01 批量任务失败后无法定位，正是这个原因）。
        path = job.get("_log_path")
        if path:
            try:
                with open(path, "a", encoding="utf-8") as handle:
                    handle.write(line)
            except OSError:
                job["_log_path"] = ""

    def batch_log(self, job_id, offset=0, batch_id=""):
        p = self.panel
        with p.STATE_LOCK:
            if batch_id and batch_id != self._batch["batch_id"]:
                raise p.PanelError("该批次日志已不可用，请刷新任务列表", 404)
            job = next((job for job in self._batch["jobs"] if job["id"] == job_id), None)
            if job is None:
                raise p.PanelError("任务日志不存在", 404)
            if isinstance(offset, bool) or not isinstance(offset, int):
                raise p.PanelError("日志 offset 必须为整数")
            end = job["_base"] + len(job["_log"])
            reset = offset < job["_base"] or offset > end
            return {"text": job["_log"] if reset else job["_log"][offset-job["_base"]:],
                    "offset": end, "reset": reset, "run_id": job_id, "batch_id": self._batch["batch_id"]}

    def _pump_job(self, job):
        try:
            for line in job["_proc"].stdout:
                with self.panel.STATE_LOCK:
                    if line.lstrip().startswith(self.panel.FAILURE_MARKERS):
                        job["_failure"] = True
                    self._append(job, line)
        finally:
            job["_proc"].stdout.close()

    def _launch(self, job):
        p = self.panel
        cmd = [sys.executable, "-u", str(Path(p.BASE_DIR) / "main.py"), "-f", job["_config"]] + job["_args"]
        try:
            proc = subprocess.Popen(cmd, cwd=p.BASE_DIR,
                                    env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1"),
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, encoding="utf-8", errors="replace")
        except OSError:
            job.update(state="failed", finished_at=time.time(), message="无法启动任务进程")
            self._append(job, "[失败] 无法启动任务进程。\n")
            return
        job.update(_proc=proc, state="running", started_at=time.time(), message="正在运行",
                   _deadline=time.monotonic()+self._batch["_settings"]["timeout"])
        job["_log_path"] = str(Path(job["_config"]).parent / "run.log")
        self._append(job, "[启动] " + job["username"] + (" · 离线演练" if self._batch["dry_run"] else " · 真实执行") + "\n")
        job["_reader"] = threading.Thread(target=self._pump_job, args=(job,), daemon=True)
        job["_reader"].start()

    @staticmethod
    def _signal(proc, kill=False):
        # A child may exit between poll() and the requested signal.
        try:
            proc.kill() if kill else proc.terminate()
        except ProcessLookupError:
            pass
        except OSError:
            if proc.poll() is None:
                raise

    def _schedule(self):
        p = self.panel
        next_start = 0.0
        try:
            while True:
                with p.STATE_LOCK:
                    jobs = self._batch["jobs"]
                    if self._stop.is_set():
                        for job in jobs:
                            if job["state"] == "queued":
                                job.update(state="cancelled", finished_at=time.time(), message="已取消，未启动")
                    active = [j for j in jobs if j["state"] == "running"]
                    pending = [j for j in jobs if j["state"] == "queued"]
                    while (pending and not self._stop.is_set()
                           and len(active) < self._batch["_settings"]["concurrency"]
                           and time.monotonic() >= next_start):
                        job = pending.pop(0)
                        self._launch(job)
                        if job["state"] == "running":
                            active.append(job)
                        next_start = time.monotonic() + self._batch["_settings"]["stagger"]
                    for job in active:
                        proc = job["_proc"]
                        if proc.poll() is None:
                            if time.monotonic() >= job["_deadline"]:
                                job["_timeout"] = True
                                self._signal(proc, kill=True)
                            elif self._stop.is_set():
                                if job["_stop_at"] is None:
                                    self._signal(proc); job["_stop_at"] = time.monotonic()
                                elif time.monotonic()-job["_stop_at"] > 1:
                                    self._signal(proc, kill=True)
                    completed = [j for j in active if j["_proc"].poll() is not None]
                # Reader must drain stdout before interpreting the process outcome.
                for job in completed:
                    job["_reader"].join(timeout=0.2)
                    if job["_reader"].is_alive():
                        continue
                    with p.STATE_LOCK:
                        job["returncode"] = job["_proc"].wait()
                        if job["_timeout"]:
                            state, message = "timed_out", "超过设定时限，已终止"
                        elif self._stop.is_set():
                            state, message = "stopped", "已停止"
                        elif job["returncode"] == 0 and not job["_failure"]:
                            state, message = "succeeded", "进程已完成"
                        else:
                            state, message = "failed", "执行失败，请查看日志"
                        self._sync_job(job)
                        job.update(state=state, message=message, finished_at=time.time())
                        self._append(job, f"[结束] {message} · code {job['returncode']}\n")
                with p.STATE_LOCK:
                    if not any(j["state"] in ("queued", "running") for j in jobs):
                        break
                time.sleep(0.05)
        except Exception:
            with p.STATE_LOCK:
                for job in self._batch["jobs"]:
                    if job["_proc"] is not None and job["_proc"].poll() is None:
                        self._signal(job["_proc"], kill=True)
                    if job["state"] in ("queued", "running"):
                        job.update(state="failed", message="调度失败，任务已终止", finished_at=time.time())
        finally:
            # Reap our own children even if file I/O or scheduling failed.
            for job in self._batch["jobs"]:
                if job["_proc"] is not None:
                    job["_proc"].wait()
                    if job["_reader"] is not None:
                        job["_reader"].join(timeout=2)
            with p.STATE_LOCK:
                states = [j["state"] for j in self._batch["jobs"]]
                state = "stopped" if self._stop.is_set() else ("succeeded" if all(s == "succeeded" for s in states) else "failed")
                self._batch.update(running=False, state=state, finished_at=time.time())

    def _sync_job(self, job):
        if self._batch["dry_run"]:
            return
        p = self.panel
        try:
            cp = configparser.ConfigParser(interpolation=None)
            cp.read(job["_config"], encoding="utf-8")
            original = job["_account"]
            if (cp.get("Login", "username", fallback="") != original["username"]
                    or cp.get("User", "device_id", fallback="") != original.get("device_id")):
                self._append(job, "[会话] 运行账户身份已变化，未回写。\n")
                return
            token = cp.get("User", "token", fallback="")
            if not token or token == original.get("token", ""):
                return
            store = p._load_store()
            target = next((a for a in store["accounts"] if p._account_id(a) == job["account_id"]), None)
            if target is None or self._session(target) != self._session(original):
                self._append(job, "[会话] 本地账户已变化，未回写。\n")
                return
            for field in p.account_store.USER_FIELDS:
                target[field] = cp.get("User", field, fallback="")
            current = p._read_config()
            if p._current_id(current) == job["account_id"] and p._config_hash() == self._batch["_config_hash"]:
                p.account_store.write_account_conf(current, target)
                for field in ("school_host", "school_id", "school_name"):
                    if cp.has_option("Yun", field):
                        current.set("Yun", field, cp.get("Yun", field))
                p._write_config(current)
                p._set_plan({})
            p._save_store(store)
            self._append(job, "[会话] 已同步刷新后的登录信息。\n")
        except Exception:
            self._append(job, "[会话] 回写失败，请在账户管理中重新登录。\n")

    def batch_stop(self):
        with self.panel.STATE_LOCK:
            if not self._batch["running"]:
                raise self.panel.PanelError("没有正在运行的多账户任务", 409)
            self._stop.set()
            return {"ok": True}

    def shutdown(self):
        with self.panel.STATE_LOCK:
            self._stop.set()
            for job in self._batch["jobs"]:
                if job["_proc"] is not None and job["_proc"].poll() is None:
                    self._signal(job["_proc"], kill=True)
        if self._scheduler is not None:
            self._scheduler.join(timeout=4)
