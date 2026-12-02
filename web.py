# -*- coding: utf-8 -*-
import argparse
import base64
import configparser
import contextlib
import copy
import hashlib
import io
import secrets
import tempfile
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)
import yun_route  # 轨迹合成引擎（deform）；只 import，不修改
import accounts as account_store
from web_history import HistoryService
from web_accounts import AccountWorkflows
from web_dashboard import DashboardService, route_file_snapshot
from tools.Login import Login
from yun_http import YunClient, profile_from_conf

CONFIG_PATH = os.path.join(BASE_DIR, "config.ini")
ROUTES_DIR = os.path.join(BASE_DIR, "examples", "routes")
MASK = "__MASKED__"          # 返回前端的敏感值占位
KEEP = "__KEEP__"            # 前端未改动敏感值的回传哨兵
SENSITIVE_KEYS = {"password", "token", "cipherkey", "cipherkeyencrypted",
                  "privatekey", "md5key", "map_key", "sign"}

# [Yun] 段里这几项是服务端下发的密钥材料，必须是合法 base64。2026-12-01 就出现过
# 把密码「260440」填进 privatekey 的情况：长度 6、无法 base64 解码，于是每个账户
# 请求都在本地 0.0 秒抛 "Incorrect padding"，批量任务全灭却看不出原因。写入前拦掉。
KEY_MATERIAL_FIELDS = {"publickey", "privatekey", "cipherkey", "cipherkeyencrypted"}


def _looks_like_key_material(value):
    """能 base64 解码且解出来至少 8 字节，才当作密钥材料。"""
    try:
        return len(base64.b64decode(str(value), validate=True)) >= 8
    except Exception:  # noqa: BLE001 - 任何解码异常都等价于「不是密钥」
        return False
ACC_FILE = os.path.join(BASE_DIR, "accounts.json")

# 面板自产的"发送素材"：work_dir 已被 .gitignore 忽略，不污染仓库。
SEND_DIR = os.path.join(BASE_DIR, "work_dir", "web_send")
DRILL_FIXTURE = os.path.join(SEND_DIR, "dry_home_drill.json")

STATE_LOCK = threading.RLock()
RUN = {"proc": None, "buf": [], "lock": STATE_LOCK, "base": 0, "run_id": "",
       "state": "idle", "returncode": None, "started_at": None, "finished_at": None,
       "dry_run": True, "secrets": [], "stop_requested": False}
PLAN = {"argv": None, "dry": [], "detail": "", "cwd": BASE_DIR, "id": "", "config_hash": ""}
LOGIN = {"running": False, "account_id": "", "message": "", "error": ""}
LOG_LIMIT = 1_000_000
FAILURE_MARKERS = ("[业务拒绝]", "[人脸停止]", "[停止]", "[失败]", "跑步失败了")


class PanelError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# ------------------------------------------------------------------ helpers
def list_campuses():
    out = {}
    for d in sorted(os.listdir(BASE_DIR)):
        # 备份目录（tasks_*_backup）只是本地留档，不该出现在「校区目录」下拉里
        if not d.startswith("tasks_") or d.endswith("_backup"):
            continue
        if not os.path.isdir(os.path.join(BASE_DIR, d)):
            continue
        files = sorted(f for f in os.listdir(os.path.join(BASE_DIR, d))
                       if f.endswith(".json"))
        if files:
            out[d] = files
    return out


def _package_version():
    package_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "package.json")
    with open(package_path, encoding="utf-8") as package_file:
        return json.load(package_file)["version"]


def list_geojsons():
    """examples/routes/ 下可作形变来源的 GeoJSON（排除 fence* 围栏等非轨迹文件）。"""
    if not os.path.isdir(ROUTES_DIR):
        return []
    return sorted(f for f in os.listdir(ROUTES_DIR)
                  if f.endswith(".geojson") and not f.lower().startswith("fence"))


def list_sources():
    """形变方案的"任选底图 json"清单：任务表 + 任意 GeoJSON（仓库相对路径）。

    与 yun_route.extract_points 的能力对应：tasklist（data.pointsList）、
    GeoJSON LineString/FeatureCollection、裸坐标列表都能直接当形变来源。
    """
    out = []
    for campus, files in list_campuses().items():
        out.extend(f"{campus}/{f}" for f in files)
    out.extend(f"examples/routes/{f}" for f in list_geojsons())
    return out


def list_route_configs():
    return yun_route.list_route_configs(ROUTES_DIR)


def _source_path(rel):
    """把清单里的仓库相对路径解析为绝对路径；不在清单内一律拒绝（防目录穿越）。"""
    rel = (rel or "").replace("\\", "/")
    if rel not in list_sources():
        return None
    return os.path.join(BASE_DIR, *rel.split("/"))


def _task_file_points(path):
    """tasklist 原始点列 -> ([[lon,lat],...], km)。'point' 字段格式 'lon,lat'。"""
    j = json.load(open(path, encoding="utf-8-sig"))
    d = j.get("data") or j
    rows = d.get("pointsList") or []
    pts = [[float(x) for x in r["point"].split(",")] for r in rows]
    # 注意：里程字段实测可能是字符串（'2214' 米 / '3' 公里，格式跨表不统一），
    # 防御性处理：>100 视为米，否则视为公里（审计点：单位启发式有歧义风险）
    raw_km = float(rows[-1].get("runMileage") or 0) if rows else 0.0
    km = raw_km / 1000.0 if raw_km > 100 else raw_km
    return pts, km


# ------------------------------------------- 发送计划（②预览 ↔ ③命令，同一份事实）
def _rel(path):
    """绝对路径 → 仓库相对路径（正斜杠）：命令可读，main.py 按调用者 cwd(仓库根)解析。"""
    return os.path.relpath(path, BASE_DIR).replace("\\", "/")


def _dump_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def _drill_fixture(path=None):
    """离线演练夹具（面板自产，放宽步频/里程区间）。

    判据来自假服务端回包：仓库自带 dry_run_home.json 是打表夹具（raDislikes=3、
    6~7 km），拿它演练合成轨迹必被 validate_generated_route 拒；这份只压链路，
    不冒充真实任务区间（真跑的区间由 getHomeRunInfo 下发，离线无从得知）。
    """
    return _dump_json(path or DRILL_FIXTURE, {
        "code": 200, "msg": "web.py offline drill fixture（放宽区间，仅演练链路）",
        "data": {"cralist": [{"id": 900001, "schoolId": "100", "raType": "T1",
                              "raRunArea": "A", "raDislikes": 0,
                              "raSingleMileageMin": 1.0, "raSingleMileageMax": 20.0,
                              "raCadenceMin": 1, "raCadenceMax": 1000,
                              "runFaceStatus": "N", "points": ""}]}})


def _new_plan_dir():
    plan_id = secrets.token_hex(12)
    path = os.path.join(SEND_DIR, plan_id)
    os.makedirs(path, exist_ok=False)
    return plan_id, path


def _plan_base(campus, task):
    """Each preview owns an immutable task directory, also while a run is active."""
    plan_id, directory = _new_plan_dir()
    pick_dir = os.path.join(directory, "task_pick")
    os.makedirs(pick_dir)
    src = os.path.join(BASE_DIR, campus, task)
    dst = os.path.join(pick_dir, task)
    shutil.copyfile(src, dst)
    return {"id": plan_id, "directory": directory,
            "argv": ["-a", "-t", _rel(pick_dir)],
            "dry": ["--dry-run", "--dry-home", _rel(_drill_fixture(os.path.join(directory, "dry_home.json")))],
            "cwd": BASE_DIR,
            "route_file": dst, "route_source": f"{campus}/{task}", "route_scheme": "base",
            "detail": f"{campus}/{task}（独立单表目录）"}


def _plan_deform(cfg, preview_task, config_name=""):
    cfg = yun_route.materialize_config(cfg, BASE_DIR)
    plan_id, directory = _new_plan_dir()
    frozen = copy.deepcopy(cfg)
    for key in ("source_json", "motion_profile", "allowed_polygon_geojson"):
        value = frozen.get(key)
        if isinstance(value, str):
            source = value if os.path.isabs(value) else os.path.join(BASE_DIR, value)
            target = os.path.join(directory, key + os.path.splitext(source)[1])
            shutil.copyfile(source, target)
            frozen[key] = target
    cfg_path = _dump_json(os.path.join(directory, "route_cfg.json"), frozen)
    again = yun_route.generate(cfg_path)
    if preview_task["data"] != again["data"]:
        raise ValueError("预览与命令不一致：已拒绝生成命令")
    # Retain the latest diagnostic configuration for existing CLI/tests. Runs reference
    # only their own directory, never this replaceable convenience copy.
    _dump_json(os.path.join(SEND_DIR, "route_cfg.json"), frozen)
    route_file = _dump_json(os.path.join(directory, "route_task.json"), again)
    md = again["metadata"]
    return {"id": plan_id, "directory": directory,
            "argv": ["-a", "--route-config", _rel(cfg_path)],
            "dry": ["--dry-run", "--dry-home", _rel(_drill_fixture(os.path.join(directory, "dry_home.json")))],
            "cwd": BASE_DIR,
            "route_file": route_file, "route_source": _rel(cfg["source_json"]),
            "route_scheme": "config" if config_name else "deform",
            "detail": f"{config_name or '自定义合成'} · {_rel(cfg['source_json'])} · "
                      f"seed={cfg['seed']} · effective_seed={md['seed']} · {len(again['data']['pointsList'])} 点 · "
                      f"{again['data']['recordMileage']:.4f} km"}


def _cadence_gate_warn(cadence):
    """按本地 config.ini 的步频偏移，提前算出"真跑会不会被区间拒"。

    validate_generated_route 判据：raCadenceMin+偏移 ≤ 合成步频 ≤ raCadenceMax+偏移，
    偏移取自 config.ini（本仓库 +30/−150）。区间被压窄到需要 ≥180 spm 宽度时，
    典型任务区间（如 120~190）必然判负——真跑会在 start 之前中止，dry-run 不受影响。
    """
    if cadence is None:
        return ""
    cp = configparser.ConfigParser()
    cp.read(CONFIG_PATH, encoding="utf-8")
    try:
        lo = int(cp.get("Run", "cadence_min_offset"))
        hi = int(cp.get("Run", "cadence_max_offset"))
    except Exception:
        return ""
    need_min, need_max = cadence - lo, cadence - hi
    if need_max - need_min <= 70:          # 70 ≈ 常见任务区间宽度（120~190），不算异常
        return ""
    return (f"步频闸门提示：本次合成步频 {cadence:.1f} spm；按本地 config.ini 偏移 "
            f"({lo:+d}/{hi:+d})，服务端必须 raCadenceMin ≤ {need_min:.0f} 且 "
            f"raCadenceMax ≥ {need_max:.0f}（区间宽 ≥ {need_max - need_min:.0f} spm）才放行。"
            f"若学校下发 120~190，真跑会被 validate_generated_route 拒（步频不在允许范围），"
            f"需调小 cadence_max_offset 的收缩量")


def _config_hash():
    if not os.path.exists(CONFIG_PATH):
        return ""
    with open(CONFIG_PATH, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _set_plan(plan):
    with STATE_LOCK:
        PLAN.clear()
        PLAN.update(plan)
        PLAN["argv"] = list(plan.get("argv") or []) or None
        PLAN["dry"] = list(plan.get("dry") or [])
        PLAN["id"] = plan.get("id", "")
        PLAN["cwd"] = plan.get("cwd", BASE_DIR)
        PLAN["config_hash"] = _config_hash()


def build_preview(qs):
    scheme = (qs.get("scheme") or ["base"])[0]
    if scheme == "base":
        campus = (qs.get("campus") or ["tasks_else"])[0]
        task = (qs.get("task") or [""])[0]
        meta = list_campuses()
        if campus not in meta:
            return {"error": "未知校区目录: " + campus}
        if not task:
            task = meta[campus][0]
        elif task not in meta[campus]:
            return {"error": "未知任务表: " + task}
        ref, km = _task_file_points(os.path.join(BASE_DIR, campus, task))
        if not ref:
            return {"error": "任务表没有轨迹点"}
        return {"ref": ref, "send": ref,
                "ref_name": f"参考=即将发送：{campus}/{task}（打表原样上传）",
                "send_name": "打表原轨迹", "send_km": round(km, 3), "note": "",
                "command": _plan_base(campus, task), "warn": ""}

    if scheme in ("config", "deform"):
        config_name = ""
        config_base = BASE_DIR
        if scheme == "config":
            config_name = (qs.get("config") or [""])[0]
            if config_name not in list_route_configs():
                return {"error": "未知合成配置：" + (config_name or "(空)")}
            config_path = os.path.join(ROUTES_DIR, config_name)
            config_base = os.path.dirname(config_path)
            try:
                with open(config_path, encoding="utf-8-sig") as f:
                    cfg = json.load(f)
                if not isinstance(cfg, dict):
                    raise ValueError("路线配置必须为 JSON 对象")
                raw_seed = (qs.get("seed") or [""])[0].strip()
                if raw_seed:
                    if not raw_seed.isascii() or not raw_seed.isdecimal() or not 0 <= int(raw_seed) <= 2**63-1:
                        raise ValueError("seed 必须是 0 至 9223372036854775807 的整数（留空使用配置值）")
                    cfg["seed"] = int(raw_seed)
            except (OSError, ValueError) as exc:
                return {"error": f"配置 {config_name}：{exc}"}
        else:
            # Advanced custom generation retains the original WebUI parameters.
            src = (qs.get("src") or [""])[0]
            src_path = _source_path(src)
            if src_path is None:
                return {"error": "未知底图：" + (src or "(空)")}
            try:
                seed = int((qs.get("seed") or ["31337"])[0])
                interval = int((qs.get("interval") or ["2"])[0])
            except ValueError:
                return {"error": "seed / 采样间隔必须是整数"}
            cfg = {"source_json": src_path, "coordinate_system": "GCJ-02",
                   "seed": seed, "sample_seconds": interval, "geometry_mode": "source",
                   "motion_profile": os.path.join(BASE_DIR, "examples", "profiles", "observer_20261102.json")}
            for key, qk, label in (("min_distance_m", "min", "最短里程"), ("max_distance_m", "max", "最长里程")):
                raw = (qs.get(qk) or [""])[0].strip()
                if raw:
                    try:
                        cfg[key] = float(raw)
                    except ValueError:
                        return {"error": f"{label}必须是数字（留空=不限制）"}
        try:
            cfg = yun_route.materialize_config(cfg, config_base)
            task = yun_route.generate_cfg(cfg, config_base)
        except (OSError, ValueError) as exc:
            prefix = f"配置 {config_name}：" if config_name else ""
            return {"error": prefix + str(exc), "window_hint": "检查配置的来源路径与里程范围，或改 seed 重抽"}
        md, data = task["metadata"], task["data"]
        points, ref_metrics = yun_route.load_source(cfg["source_json"])
        rows = data["pointsList"]
        try:
            command = _plan_deform(cfg, task, config_name)
        except ValueError as exc:
            return {"error": str(exc)}
        return {"ref": [[p[0], p[1]] for p in points],
                "send": [[float(x) for x in r["point"].split(",")] for r in rows],
                "ref_name": f"参考原轨迹：{_rel(cfg['source_json'])}",
                "send_name": f"{config_name or '自定义合成'} · {_rel(cfg['source_json'])} · "
                             f"seed={cfg['seed']}（第 {md['attempt']} 次抽中）",
                "selection": {"config_name": config_name, "source": _rel(cfg["source_json"]),
                              "seed": str(cfg["seed"]), "effective_seed": str(md["seed"]),
                              "geometry_mode": md["geometry_mode"], "sample_seconds": md["interval_s"]},
                "send_km": data["recordMileage"],
                "metrics": {
                    "ref_len_km": round(ref_metrics["length_m"]/1000.0, 3),
                    "ref_pace": None if ref_metrics["pace_min_km"] is None else round(ref_metrics["pace_min_km"], 2),
                    "ref_cadence": None if ref_metrics["cadence_spm"] is None else round(ref_metrics["cadence_spm"], 1),
                    "send_len_km": round(data["recordMileage"], 3),
                    "send_pace": round(data["recodePace"], 2),
                    "send_cadence": round(data["recodeCadence"], 1),
                    "chord_km": round(md["geometry_chord_m"]/1000.0, 3),
                    "interval_s": md["interval_s"], "step_m": md["step_m"],
                    "points": len(rows), "attempt": md["attempt"],
                    "window": md["distance_window_m"],
                },
                "note": f"输入 {len(points)} 点 → 输出 {len(rows)} 点",
                "command": command, "warn": _cadence_gate_warn(data["recodeCadence"])}

    return {"error": "未知 scheme: " + scheme}


def _read_config():
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(CONFIG_PATH, encoding="utf-8")
    return cp


def _write_config(cp):
    _atomic_text(CONFIG_PATH, lambda f: cp.write(f))


def _atomic_text(path, writer):
    parent = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".web-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            writer(f)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _load_store():
    if not os.path.exists(ACC_FILE):
        return {"accounts": [], "current": ""}
    with open(ACC_FILE, encoding="utf-8") as f:
        store = json.load(f)
    return store


def _save_store(store):
    _atomic_text(ACC_FILE, lambda f: json.dump(store, f, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------- 设备档案归一化
#
# 真机上报的 deviceName 一定是「品牌(型号)」，例如 Xiaomi(25098PN5AC)。
# 以前这里只把前端传来的字符串原样落盘，于是「Xiaomi」这种裸品牌名也能存进去，
# 本地设备栏看起来一眼是脚本造的，brand/model 也永远为空。下面统一在这一个地方
# 归一化：合法型号原样保留，裸品牌名补成池内的真实机型，非法写法直接报错。

DEVICE_MODELS = {
    "Xiaomi": [("24129PN74C", "15"), ("25098PN5AC", "16"), ("23127PN0CC", "14"),
               ("23113RKC6C", "14"), ("2304FPN6DC", "13")],
    "Redmi": [("2312DRA50C", "14"), ("24117RK2CC", "15"), ("23049RAD8C", "13")],
    "OPPO": [("PKJ110", "16"), ("PKB110", "15"), ("PJH110", "14"), ("PCGM00", "11")],
    "OnePlus": [("PLZ110", "16"), ("PJD110", "14")],
    "vivo": [("V2405A", "15"), ("V2309A", "14"), ("V2234A", "13")],
    "iQOO": [("V2329A", "14"), ("V2337A", "14")],
    "HONOR": [("BVL-AN00", "14"), ("PGT-AN00", "14")],
    "Samsung": [("SM-S9210", "14"), ("SM-S9280", "14")],
}
DEVICE_NAME_RE = re.compile(r"^([A-Za-z][A-Za-z0-9 ._-]{0,19})\((.{1,40})\)$")
BARE_BRAND_RE = re.compile(r"^[A-Za-z][A-Za-z0-9 ._-]{0,19}$")
ANDROID_VERSION_RE = re.compile(r"^(?:[89]|1[0-9]|2[0-5])$")
DEFAULT_ANDROID = "14"


def normalize_device(device_name, sys_edition=None):
    """把设备名归一化成真机形态，返回 (device_name, brand, model, sys_edition)。

    - 空 -> 随机取一台池内机型
    - "Xiaomi(25098PN5AC)" -> 原样保留，抽出 brand/model
    - "Xiaomi" -> 补成池内该品牌的真实型号
    - 其它纯英文写法（手工录的少见机型，如 "NewPhone"）-> 原样保留，brand 取它本身
    - 明显不合格式（含中文等）-> PanelError
    """
    raw = "" if device_name is None else str(device_name).strip()
    version = "" if sys_edition is None else str(sys_edition).strip()

    if not raw:
        brand = secrets.choice(sorted(DEVICE_MODELS))
        model, factory = secrets.choice(DEVICE_MODELS[brand])
    else:
        matched = DEVICE_NAME_RE.match(raw)
        if matched:
            brand, model = matched.group(1).strip(), matched.group(2).strip()
            factory = ""
        elif BARE_BRAND_RE.match(raw):
            pool = DEVICE_MODELS.get(raw) or DEVICE_MODELS.get(raw.capitalize())
            if pool:
                brand = raw
                model, factory = secrets.choice(pool)
            else:
                # 不在内置机型表里的写法原样保留：手工录的真机型号不该被拒。
                brand, model, factory = raw, "", ""
        else:
            raise PanelError(
                "设备名称请填「品牌(型号)」，例如 Xiaomi(25098PN5AC)；"
                f"只填品牌时支持：{'、'.join(sorted(DEVICE_MODELS))}")

    if version:
        if not ANDROID_VERSION_RE.match(version):
            raise PanelError("Android 版本请填 8~25 的整数，例如 14")
    else:
        version = factory or DEFAULT_ANDROID

    return f"{brand}({model})" if model else brand, brand, model, version


def new_device_id(store):
    """64 位十六进制设备号，与真机抓取格式一致，并保证不与已有账户重复。"""
    used = {str(a.get("device_id") or "") for a in store.get("accounts", [])}
    for _ in range(64):
        candidate = secrets.token_hex(32)
        if candidate not in used:
            return candidate
    raise PanelError("设备 ID 生成失败，请重试")


def _account_id(item):
    identity = item.get("username", "") + "\0" + (item.get("device_id") or "")
    return hashlib.sha256(identity.encode()).hexdigest()[:24]


def _current_id(cp):
    user = cp.get("Login", "username", fallback="")
    device = cp.get("User", "device_id", fallback="")
    return _account_id({"username": user, "device_id": device}) if user else ""


def _find_account(store, account_id):
    for item in store["accounts"]:
        if _account_id(item) == account_id:
            return item
    raise PanelError("账户不存在，请刷新账户列表", 404)


def _require_idle():
    if LOGIN["running"]:
        raise PanelError("正在登录，请等待登录完成", 409)
    if RUN["state"] == "running":
        raise PanelError("任务正在运行，请先停止任务", 409)
    if WORKFLOWS.is_busy():
        raise PanelError("多账户任务或资料刷新正在进行，请等待完成或停止任务", 409)


def accounts_view():
    with STATE_LOCK:
        cp, store = _read_config(), _load_store()
        rows = []
        for item in store["accounts"]:
            row = {key: item.get(key, "") for key in
                   ("username", "name", "device_id", "device_name", "sys_edition", "sys_version",
                    "last_used", "class_name", "school_name", "fac_name")}
            row.update(id=_account_id(item), has_token=bool(item.get("token")),
                       has_password=bool(item.get("password")))
            rows.append(row)
        return {"accounts": rows, "current_id": _current_id(cp)}


def add_account(payload):
    with STATE_LOCK:
        _require_idle()
        username = str(payload.get("username") or "").strip()
        if not username:
            raise PanelError("请输入学号")
        store = _load_store()
        if any(a.get("username") == username for a in store["accounts"]):
            raise PanelError("该学号已在账户列表中", 409)
        device_name, brand, model, sys_edition = normalize_device(
            payload.get("device_name"), payload.get("sys_edition"))
        item = {"username": username, "name": str(payload.get("name") or "").strip(),
                "password": str(payload.get("password") or ""), "token": "", "uuid": "",
                "device_id": new_device_id(store),
                "device_name": device_name, "brand": brand, "model": model,
                "sys_edition": sys_edition, "sys_version": sys_edition,
                "android_id": secrets.token_hex(8), "serial": "", "last_used": ""}
        store["accounts"].append(item)
        _save_store(store)
        return {"ok": True, "id": _account_id(item)}


def _sync_matching_account(store, cp):
    """Sync only an exact account/device pair; switching cannot mix identities."""
    current = _current_id(cp)
    for item in store["accounts"]:
        if _account_id(item) == current:
            for key in account_store.USER_FIELDS:
                if cp.has_option("User", key):
                    item[key] = cp.get("User", key)
            # 密码只在配置里确有值时才回写：config.ini 里 [Login] 为空（模板复制、
            # 手改过的旧配置）不该把账户里已存的密码抹掉。
            password_from_conf = cp.get("Login", "password", fallback="")
            if password_from_conf:
                item["password"] = password_from_conf
            break


def use_account(account_id):
    with STATE_LOCK:
        _require_idle()
        store, cp = _load_store(), _read_config()
        item = _find_account(store, account_id)
        account_store.write_account_conf(cp, item)
        item["last_used"] = account_store.now()
        store["current"] = item["username"]
        _write_config(cp)
        _save_store(store)
        _set_plan({})
        return {"ok": True}


def delete_account(account_id):
    with STATE_LOCK:
        _require_idle()
        store, cp = _load_store(), _read_config()
        item = _find_account(store, account_id)
        store["accounts"].remove(item)
        if _current_id(cp) == account_id:
            account_store.write_account_conf(cp, {})
            _write_config(cp)
            store["current"] = ""
            _set_plan({})
        _save_store(store)
        return {"ok": True}


def read_config_masked():
    with STATE_LOCK:
        cp = _read_config()
        return {sec: {k: MASK if k.lower() in SENSITIVE_KEYS and value else value
                      for k, value in cp[sec].items()} for sec in cp.sections()}


def save_config(payload):
    with STATE_LOCK:
        _require_idle()
        cp = _read_config()
        old_user = cp.get("Login", "username", fallback="")
        old_device = cp.get("User", "device_id", fallback="")
        old_token = cp.get("User", "token", fallback="")
        old_uuid = cp.get("User", "uuid", fallback="")
        old_device_name = cp.get("User", "device_name", fallback="")
        old_sys_edition = cp.get("User", "sys_edition", fallback="")
        if not isinstance(payload, dict) or any(not isinstance(kv, dict) for kv in payload.values()):
            raise PanelError("配置必须按分组提交")
        for sec, kv in payload.items():
            if not sec or sec.lower() == "default":
                raise PanelError("配置分组无效")
            if not cp.has_section(sec):
                cp.add_section(sec)
            for key, value in kv.items():
                if value in (KEEP, MASK):
                    continue
                if not isinstance(value, (str, int, float, bool, type(None))):
                    raise PanelError("配置字段必须是文本或数字")
                if (sec == "Yun" and key.lower() in KEY_MATERIAL_FIELDS
                        and str(value).strip() and not _looks_like_key_material(value)):
                    raise PanelError(
                        f"{key} 不是有效的密钥材料（需要 base64），已拒绝写入；"
                        "换学校时请粘贴服务端下发的完整密钥")
                cp.set(sec, key, "" if value is None else str(value))
        user_payload = payload.get("User") or {}
        if "device_name" in user_payload or "sys_edition" in user_payload:
            # 在「本地运行设置」里手改设备名同样要落成真机形态：裸品牌名补型号，
            # brand/model 跟着改。否则 config 与 accounts.json 会各说各话，随后
            # _sync_matching_account 还会把「只有 device_name、没有 brand/model」
            # 的半套身份抄回账户。
            name, brand, model, version = normalize_device(
                cp.get("User", "device_name", fallback=""),
                cp.get("User", "sys_edition", fallback=""))
            cp.set("User", "device_name", name)
            cp.set("User", "brand", brand)
            cp.set("User", "model", model)
            cp.set("User", "sys_edition", version)
            cp.set("User", "sys_version", version)
        device_profile_changed = (cp.get("User", "device_name", fallback="") != old_device_name
                                  or cp.get("User", "sys_edition", fallback="") != old_sys_edition)
        username_changed = cp.get("Login", "username", fallback="") != old_user
        identity_changed = username_changed or cp.get("User", "device_id", fallback="") != old_device
        if identity_changed or device_profile_changed:
            # Editing an identity is not a login. Never carry the previous user's
            # credentials across a manual username/device/OS change.
            if cp.get("User", "token", fallback="") == old_token:
                cp.set("User", "token", "")
            if cp.get("User", "uuid", fallback="") == old_uuid:
                cp.set("User", "uuid", "")
            password_input = payload.get("Login", {})
            explicit_password = "password" in password_input and password_input["password"] not in (KEEP, MASK)
            if username_changed and not explicit_password:
                cp.set("Login", "password", "")
        _write_config(cp)
        if not identity_changed:
            store = _load_store()
            _sync_matching_account(store, cp)
            _save_store(store)
        _set_plan({})


def start_login(payload):
    with STATE_LOCK:
        _require_idle()
        cp, store = _read_config(), _load_store()
        item = copy.deepcopy(_find_account(store, payload.get("id")))
        password = payload.get("password") or item.get("password")
        if not password:
            raise PanelError("请输入密码后再登录")
        if not cp.get("Yun", "school_name", fallback="").strip():
            raise PanelError("请先在配置中填写学校名称并保存")
        item["password"] = str(password)
        # Fill the existing Login.main interactive defaults before entering its worker.
        item["device_name"] = item.get("device_name") or "Xiaomi"
        item["sys_edition"] = item.get("sys_edition") or "14"
        item["sys_version"] = item.get("sys_version") or item["sys_edition"]
        LOGIN.update(running=True, account_id=payload["id"], message="正在登录并核对账户信息…", error="")
        _set_plan({})
        threading.Thread(target=_login_worker, args=(item, cp), daemon=True).start()
        return {"ok": True}


def _login_exchange(item, cp):
    """The only service sign-in boundary; invoked only by an explicit login action."""
    account_store.write_account_conf(cp, item)
    cp.set("User", "token", "")
    fd, path = tempfile.mkstemp(prefix="cloudsport-login-", suffix=".ini")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            cp.write(f)
        # Login.main prints only masked information, but the WebUI has its own status.
        with contextlib.redirect_stdout(io.StringIO()):
            result = Login.main(path)
        if not result:
            raise PanelError("登录失败，请核对学号、密码和学校配置")
        token, device_id, device_name, uuid_value, edition = result
        cp.read(path, encoding="utf-8")
        for field, value in {"token": token, "device_id": device_id, "device_name": device_name,
                             "uuid": uuid_value, "sys_edition": edition}.items():
            cp.set("User", field, value)
        client = YunClient(profile_from_conf(cp), base_url=cp.get("Yun", "school_host"))
        obj = client.post_json("/login/getStudentInfo", "", raise_on_business_code=True)
        data = obj.get("data") or {}
        if str(data.get("userName") or "") != item["username"]:
            raise PanelError("服务端返回的学号与登录账户不一致，未保存会话")
        return cp, data
    finally:
        os.remove(path)


def _login_worker(item, cp):
    try:
        cp, data = _login_exchange(item, cp)
        with STATE_LOCK:
            store = _load_store()
            target = _find_account(store, LOGIN["account_id"])
            for field in account_store.USER_FIELDS:
                target[field] = cp.get("User", field, fallback="")
            target["password"] = item["password"]
            target["last_used"] = account_store.now()
            for source, destination in [("realName", "name"), ("className", "class_name"),
                                        ("facName", "fac_name"), ("schoolName", "school_name")]:
                if data.get(source):
                    target[destination] = data[source]
            if data.get("sex") is not None:
                target["sex"] = data["sex"]
            store["current"] = target["username"]
            current = _read_config()
            for field in ("school_host", "school_id", "school_name"):
                if cp.has_option("Yun", field):
                    current.set("Yun", field, cp.get("Yun", field))
            account_store.write_account_conf(current, target)
            _write_config(current)
            _save_store(store)
            _set_plan({})
            LOGIN.update(message="登录成功，已核对学号并切换到该账户", error="")
    except Exception as exc:
        with STATE_LOCK:
            message = str(exc) if isinstance(exc, PanelError) else f"登录失败（{type(exc).__name__}），请检查网络和账户配置"
            LOGIN.update(message=message, error=message)
    finally:
        with STATE_LOCK:
            LOGIN["running"] = False


def _append_log(line):
    # Redact values from the run's configuration before storing browser-visible text.
    for secret in RUN.get("secrets", []):
        line = line.replace(secret, "***")
    RUN["buf"].append(line)
    while sum(len(part) for part in RUN["buf"]) > LOG_LIMIT and len(RUN["buf"]) > 1:
        RUN["base"] += len(RUN["buf"].pop(0))


def run_status():
    with STATE_LOCK:
        return {key: RUN[key] for key in ("state", "returncode", "run_id", "started_at", "finished_at", "dry_run")} | {
            "running": RUN["state"] == "running"}


def read_log(offset, run_id=""):
    with STATE_LOCK:
        full = "".join(RUN["buf"])
        end = RUN["base"] + len(full)
        reset = run_id != RUN["run_id"] or offset < RUN["base"] or offset > end
        return {"text": full if reset else full[offset - RUN["base"]:], "offset": end,
                "reset": reset, "run_id": RUN["run_id"]}


def run_main(args_list, dry_run=True, plan_id=None):
    """Launch only the plan already admitted by the API, using a config snapshot."""
    with STATE_LOCK:
        _require_idle()
        if plan_id is not None and (not PLAN.get("argv") or PLAN.get("id") != plan_id):
            raise PanelError("预览已失效，请重新预览后执行", 409)
        if PLAN.get("config_hash") != _config_hash():
            _set_plan({})
            raise PanelError("配置已变更，请重新预览后执行", 409)
        source_config_hash = _config_hash()
        cp = _read_config()
        if not dry_run and not cp.get("User", "token", fallback="").strip():
            raise PanelError("当前账户尚未登录，请先在账户管理中登录", 409)
        run_id = secrets.token_hex(12)
        directory = os.path.join(SEND_DIR, "runs", run_id)
        os.makedirs(directory)
        config_snapshot = os.path.join(directory, "config.ini")
        with open(config_snapshot, "w", encoding="utf-8") as f:
            cp.write(f)
        route = route_file_snapshot(PLAN.get("route_file"), PLAN.get("route_source", ""),
                                    PLAN.get("route_scheme", "base"))
        execution_account = DASHBOARD.account_snapshot(cp)
        cmd = [sys.executable, "-u", os.path.join(BASE_DIR, "main.py"), "-f", config_snapshot] + list(args_list)
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        proc = subprocess.Popen(cmd, cwd=BASE_DIR, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace")
        hidden = {value for sec in cp.sections() for key, value in cp[sec].items()
                  if key.lower() in SENSITIVE_KEYS and len(value) >= 4}
        RUN.update(proc=proc, buf=[], base=0, run_id=run_id, state="running", returncode=None,
                   started_at=time.time(), finished_at=None, dry_run=dry_run,
                   secrets=sorted(hidden, key=len, reverse=True), stop_requested=False,
                   config_path=config_snapshot, config_hash=source_config_hash, account_id=_current_id(cp),
                   username=cp.get("Login", "username", fallback=""),
                   _dashboard_route=route, _dashboard_account=execution_account)
        _append_log("$ " + " ".join(cmd) + "\n")
        threading.Thread(target=_pump, args=(proc, run_id), daemon=True).start()
        return {"ok": True, "run_id": run_id}


def _sync_run_session():
    """Keep a 401 refresh from being stranded in a run's private config snapshot."""
    if RUN["dry_run"]:
        return
    snapshot = configparser.ConfigParser(interpolation=None)
    snapshot.read(RUN["config_path"], encoding="utf-8")
    token = snapshot.get("User", "token", fallback="")
    current = _read_config()
    if not token or token == current.get("User", "token", fallback=""):
        return
    if (_config_hash() != RUN["config_hash"] or _current_id(current) != RUN["account_id"]
            or snapshot.get("Login", "username", fallback="") != RUN["username"]):
        _append_log("[会话] 本地配置已变更，跳过运行会话回写。\n")
        return
    store = _load_store()
    target = next((item for item in store["accounts"] if _account_id(item) == RUN["account_id"]), None)
    if target is None:
        _append_log("[会话] 原账户记录已变化，跳过运行会话回写。\n")
        return
    for field in account_store.USER_FIELDS:
        if snapshot.has_option("User", field):
            target[field] = snapshot.get("User", field)
    target["password"] = snapshot.get("Login", "password", fallback=target.get("password", ""))
    account_store.write_account_conf(current, target)
    for field in ("school_host", "school_id", "school_name"):
        if snapshot.has_option("Yun", field):
            current.set("Yun", field, snapshot.get("Yun", field))
    _write_config(current)
    _save_store(store)
    _set_plan({})
    _append_log("[会话] 已将刷新后的登录信息同步到当前账户。\n")


def _pump(proc, run_id):
    terminal_failure = False
    try:
        for line in proc.stdout:
            if line.lstrip().startswith(FAILURE_MARKERS):
                terminal_failure = True
            with STATE_LOCK:
                if RUN["run_id"] == run_id:
                    _append_log(line)
        proc.wait()
    finally:
        with STATE_LOCK:
            if RUN["run_id"] == run_id:
                code = proc.poll()
                try:
                    _sync_run_session()
                except Exception:
                    _append_log("[会话] 登录信息回写失败，请在账户管理中重新登录。\n")
                state = "stopped" if RUN["stop_requested"] else ("succeeded" if code == 0 and not terminal_failure else "failed")
                RUN.update(state=state, returncode=code, finished_at=time.time())
                _append_log(f"\n[进程退出 code={code} · {time.strftime('%H:%M:%S')}]\n")
        proc.stdout.close()


def stop_run():
    with STATE_LOCK:
        if RUN["state"] != "running" or RUN["proc"] is None:
            raise PanelError("没有正在运行的任务", 409)
        proc = RUN["proc"]
        if proc.poll() is None:
            RUN["stop_requested"] = True
            proc.terminate()
        return {"ok": True}


# ------------------------------------------------------------------ frontend
WORKFLOWS = AccountWorkflows(sys.modules[__name__])
HISTORY = HistoryService(sys.modules[__name__])
DASHBOARD = DashboardService(sys.modules[__name__])
UI_DIR = os.path.join(BASE_DIR, "web_ui")
with open(os.path.join(UI_DIR, "index.html"), encoding="utf-8") as _page_file:
    PAGE = _page_file.read()



# ------------------------------------------------------------------ http glue
class H(BaseHTTPRequestHandler):
    server_version = "YunPanel/1.0"

    def _send(self, code, ctype, body):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + ";charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200):
        self._send(code, "application/json", json.dumps(obj, ensure_ascii=False))

    def _check_local_request(self, mutation=False):
        host = self.headers.get("Host", "")
        allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        if host not in allowed:
            raise PanelError("仅支持本地地址访问", 403)
        origin = self.headers.get("Origin")
        if mutation and origin and origin not in {"http://" + value for value in allowed}:
            raise PanelError("不允许来自其他网页的操作", 403)

    def do_GET(self):
        try:
            self._check_local_request()
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/":
                with open(os.path.join(UI_DIR, "index.html"), encoding="utf-8") as f:
                    page = f.read()
                return self._send(200, "text/html", page.replace("__URL__", f"http://127.0.0.1:{self.server.server_port}/"))
            static = {"/static/app.js": ("app.js", "text/javascript"),
                      "/static/refresh.js": ("refresh.js", "text/javascript"),
                      "/static/theme.js": ("theme.js", "text/javascript"),
                      "/static/history-accounts.js": ("history-accounts.js", "text/javascript"),
                      "/static/dashboard.js": ("dashboard.js", "text/javascript"),
                      "/static/app.css": ("app.css", "text/css")}
            if u.path in static:
                name, ctype = static[u.path]
                with open(os.path.join(UI_DIR, name), encoding="utf-8") as f:
                    return self._send(200, ctype, f.read())
            if u.path == "/api/meta":
                return self._json({"campuses": list_campuses(), "sources": list_sources(),
                                   "route_configs": list_route_configs(),
                                   "version": _package_version()})
            if u.path == "/api/dashboard":
                return self._json(DASHBOARD.snapshot())
            if u.path == "/api/dashboard/route":
                return self._json(DASHBOARD.route((q.get("id") or [""])[0]))
            if u.path == "/api/config":
                return self._json(read_config_masked())
            if u.path == "/api/accounts":
                return self._json(accounts_view())
            if u.path == "/api/accounts/refresh/status":
                return self._json(WORKFLOWS.refresh_status())
            if u.path == "/api/history/terms":
                return self._json(HISTORY.terms((q.get("account_id") or [""])[0]))
            if u.path == "/api/history/records":
                return self._json(HISTORY.records((q.get("account_id") or [""])[0],
                                                  (q.get("term") or [""])[0]))
            if u.path == "/api/history/detail":
                return self._json(HISTORY.detail((q.get("account_id") or [""])[0],
                                                 (q.get("term") or [""])[0],
                                                 (q.get("record_id") or [""])[0]))
            if u.path == "/api/batch/status":
                return self._json(WORKFLOWS.batch_status())
            if u.path == "/api/batch/log":
                try:
                    offset = int((q.get("offset") or ["0"])[0])
                except ValueError:
                    raise PanelError("日志 offset 必须为整数")
                return self._json(WORKFLOWS.batch_log((q.get("job_id") or [""])[0], offset,
                                                      (q.get("batch_id") or [""])[0]))
            if u.path == "/api/login/status":
                with STATE_LOCK:
                    return self._json(dict(LOGIN))
            if u.path == "/api/routes":
                with STATE_LOCK:
                    try:
                        out = build_preview(q)
                    except Exception as exc:
                        out = {"error": str(exc) if isinstance(exc, ValueError) else f"预览失败（{type(exc).__name__}）"}
                    _set_plan({} if out.get("error") else out.get("command") or {})
                    if not out.get("error"):
                        out["plan_id"] = PLAN["id"]
                    return self._json(out, 400 if out.get("error") else 200)
            if u.path == "/api/log":
                try:
                    offset = int((q.get("offset") or ["0"])[0])
                except ValueError:
                    raise PanelError("日志 offset 必须为整数")
                return self._json(read_log(offset, (q.get("run_id") or [""])[0]))
            if u.path == "/api/run/status":
                return self._json(run_status())
            raise PanelError("接口不存在", 404)
        except PanelError as exc:
            self._json({"error": str(exc)}, exc.status)
        except Exception as exc:
            self._json({"error": f"请求失败（{type(exc).__name__}）"}, 500)

    def do_POST(self):
        try:
            self._check_local_request(mutation=True)
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n < 0 or n > 1_000_000:
                    raise ValueError()
                body = json.loads(self.rfile.read(n).decode("utf-8") if n else "{}")
            except (ValueError, UnicodeError):
                raise PanelError("请求必须是有效 JSON 对象")
            if not isinstance(body, dict):
                raise PanelError("请求必须是 JSON 对象")
            path = urlparse(self.path).path
            if path == "/api/config":
                save_config(body)
                return self._json({"ok": True})
            if path == "/api/accounts":
                return self._json(add_account(body), 201)
            if path == "/api/accounts/use":
                return self._json(use_account(body.get("id")))
            if path == "/api/accounts/delete":
                return self._json(delete_account(body.get("id")))
            if path == "/api/accounts/login":
                return self._json(start_login(body), 202)
            if path == "/api/accounts/edit":
                return self._json(WORKFLOWS.edit(body))
            if path == "/api/accounts/refresh":
                return self._json(WORKFLOWS.refresh(body), 202)
            if path == "/api/batch/preview":
                return self._json(WORKFLOWS.batch_preview(body))
            if path == "/api/batch/start":
                return self._json(WORKFLOWS.batch_start(body), 202)
            if path == "/api/batch/stop":
                return self._json(WORKFLOWS.batch_stop())
            if path == "/api/run":
                dry_run = body.get("dry_run", True)
                if not isinstance(dry_run, bool):
                    raise PanelError("dry_run 必须是布尔值")
                with STATE_LOCK:
                    if not body.get("plan_id") or body["plan_id"] != PLAN.get("id") or not PLAN.get("argv"):
                        raise PanelError("预览已失效，请重新预览后执行", 409)
                    argv = list(PLAN["argv"])
                    if dry_run:
                        argv += list(PLAN["dry"])
                    return self._json(run_main(argv, dry_run=dry_run, plan_id=body["plan_id"]))
            if path == "/api/run/kill":
                return self._json(stop_run())
            raise PanelError("接口不存在", 404)
        except PanelError as exc:
            self._json({"error": str(exc)}, exc.status)
        except Exception as exc:
            self._json({"error": f"请求失败（{type(exc).__name__}）"}, 500)

    def log_message(self, fmt, *args):
        pass


PORT = 8080


def main():
    global PORT
    # 说明文字写死：__doc__ 会随文件头整理而消失（本文件已无模块 docstring），
    # 用 __doc__.splitlines()[0] 会直接 AttributeError 导致面板起不来。
    ap = argparse.ArgumentParser(description="云运动本地工作台（账户配置 / 历史查询 / 路线预览 / 单账户及批量执行）")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    port = args.port
    for _ in range(12):                     # 端口占用则顺延，最多试 12 个
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", port), H)
            break
        except OSError:
            port += 1
    else:
        sys.exit("没有可用端口")
    PORT = srv.server_port
    url = f"http://127.0.0.1:{PORT}/"
    print(f"[web.py] 云运动本地面板已启动：{url}   （Ctrl+C 退出）")
    print(f"[web.py] 再次打开浏览器可 Win+R 重跑本命令，或直接点上面的地址")
    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        WORKFLOWS.shutdown()
        with STATE_LOCK:
            if RUN["state"] == "running":
                stop_run()
        srv.server_close()


if __name__ == "__main__":
    main()
