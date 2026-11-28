# -*- coding: utf-8 -*-
"""Capture an Android device fingerprint and, only on request, bind an account."""

import argparse
import configparser
import getpass
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)
ACC_FILE = os.path.join(BASE, "accounts.json")
CONF_FILE = os.path.join(BASE, "config.ini")
PKG = "com.yunzhi.tiyu"


def adb_candidates():
    exe = "adb.exe" if os.name == "nt" else "adb"
    return [os.environ.get("ADB", ""), os.path.join(BASE, "platform-tools", exe),
            *[os.path.join(sdk, "platform-tools", exe)
              for sdk in (os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"),
                          os.path.join(os.path.expanduser("~"), "AppData", "Local", "Android", "Sdk"),
                          os.path.join(os.path.expanduser("~"), "Android", "Sdk"),
                          os.path.join(os.path.expanduser("~"), "Library", "Android", "sdk")) if sdk],
            "adb"]


def find_adb(override=None):
    for candidate in ([override] if override else adb_candidates()):
        if not candidate:
            continue
        if os.path.isabs(candidate) or os.path.dirname(candidate):
            if os.path.isfile(candidate):
                return candidate
        else:
            found = shutil.which(candidate)
            if found:
                return found
    return None


def run(adb, args, timeout=20, input_text=None):
    try:
        result = subprocess.run([adb] + args, input=input_text, capture_output=True, text=True,
                                timeout=timeout, encoding="utf-8", errors="replace", shell=False)
        return result.stdout.strip(), result.returncode, result.stderr.strip()
    except Exception as exc:
        return "", 1, str(exc)


def list_devices(adb):
    out, code, err = run(adb, ["devices"])
    if code:
        raise RuntimeError(err or "adb devices failed")
    devices = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            devices.append(parts[0])
    return devices


def grab_fingerprint(adb, serial):
    def prop(key):
        out, code, err = run(adb, ["-s", serial, "shell", "getprop", key])
        if code:
            raise RuntimeError(err or f"adb getprop {key} failed")
        return out.strip()

    brand = prop("ro.product.manufacturer")
    model = prop("ro.product.model")
    release = prop("ro.build.version.release")
    android_id, code, err = run(adb, ["-s", serial, "shell", "settings", "get", "secure", "android_id"])
    if code:
        raise RuntimeError(err or "adb could not read android_id")
    device_id = ""
    for path in (f"/sdcard/Android/data/{PKG}/files/.sys_device_id",
                 f"/sdcard/Android/data/{PKG}/files/device_id"):
        out, code, _ = run(adb, ["-s", serial, "shell", "cat", path])
        if code == 0 and out:
            candidate = out.splitlines()[0].strip()
            if re.fullmatch(r"[0-9a-fA-F]{32,128}", candidate):
                device_id = candidate
                break
    return {"serial": serial, "brand": brand, "model": model,
            "device_name": f"{brand}({model})" if brand and model else model or brand,
            "sys_edition": release, "sys_version": release,
            "android_id": android_id.strip(), "device_id": device_id}


def is_wsl():
    return "microsoft" in (platform.release() + " " + platform.version()).lower() or bool(os.environ.get("WSL_DISTRO_NAME"))


def default_sync_dir():
    if not is_wsl():
        return None
    configured = os.environ.get("CLOUDSPORT_WINDOWS_DIR")
    if configured:
        return configured
    candidate = "/mnt/d/CloudSport"
    return candidate if os.path.isdir(candidate) else None


def _read_store(path):
    if not os.path.exists(path):
        return {"accounts": [], "current": ""}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get("accounts", []), list):
        raise ValueError(f"账户文件格式无效：{path}")
    data.setdefault("accounts", [])
    data.setdefault("current", "")
    return data


def _atomic_json(path, data):
    directory = os.path.dirname(os.path.abspath(path))
    fd, temp_path = tempfile.mkstemp(prefix=".accounts-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.write("\n")
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


def _merge_record(store, record):
    matches = [item for item in store["accounts"] if item.get("username") == record["username"]
               and item.get("device_id") == record["device_id"]]
    if len(matches) > 1:
        raise ValueError("同一学号和 device_id 存在多条记录，请先在账户管理中处理重复项")
    target = matches[0] if matches else None
    if target is None:
        placeholders = [item for item in store["accounts"]
                        if item.get("username") == record["username"]
                        and not item.get("device_id") and not item.get("serial")]
        target = placeholders[0] if len(placeholders) == 1 else None
    if target is None:
        target = {}
        store["accounts"].append(target)
    target.update(record)


def _sync_record(record, sync_dir):
    path = os.path.join(sync_dir, "accounts.json")
    if not os.path.isdir(sync_dir):
        raise OSError(f"同步目录不存在：{sync_dir}")
    store = _read_store(path)
    _merge_record(store, record)
    _atomic_json(path, store)


def _temp_login_config(source_path, dev, username, password):
    conf = configparser.ConfigParser()
    conf.read(source_path, encoding="utf-8")
    for section in ("Login", "User"):
        if section not in conf:
            conf.add_section(section)
    conf.set("Login", "username", username)
    conf.set("Login", "password", password)
    values = {"device_id": dev["device_id"], "device_name": dev["device_name"],
              "sys_edition": dev["sys_edition"], "sys_version": dev["sys_edition"],
              "android_id": dev["android_id"], "serial": dev["serial"],
              "brand": dev["brand"], "model": dev["model"], "token": "", "uuid": ""}
    for key, value in values.items():
        conf.set("User", key, value)
    return conf


def fetch_profile(dev, username, password, source_conf):
    """Login and query the profile through a private, disposable config only."""
    fd, temp_path = tempfile.mkstemp(prefix="cloudsport-bind-", suffix=".ini")
    try:
        # mkstemp creates a private file (0600 on POSIX); avoid os.fchmod so
        # this path also works with the Windows Python launcher.
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            conf = _temp_login_config(source_conf, dev, username, password)
            conf.write(f)
        from tools.Login import Login
        result = Login.main(temp_path)
        if not result:
            return None, ""
        token = result[0]
        conf = configparser.ConfigParser()
        conf.read(temp_path, encoding="utf-8")
        conf.set("User", "token", token)
        import yun_http
        school_host = conf.get("Yun", "school_host", fallback="").strip()
        if not school_host:
            raise RuntimeError("登录配置没有解析出学校地址")
        client = yun_http.YunClient(yun_http.profile_from_conf(conf), base_url=school_host)
        reply = client.post_json("/login/getStudentInfo", "", raise_on_business_code=True)
        return reply.get("data") or {}, token
    finally:
        try:
            os.remove(temp_path)
        except OSError:
            pass


def _record_from_profile(dev, username, password, token, data):
    name = data.get("realName") or data.get("nickName") or ""
    record = {**dev, "username": username, "password": password, "token": token,
              "name": name, "uuid": "", "last_seen": time.strftime("%Y-%m-%d %H:%M")}
    for src, dst in (("className", "class_name"), ("facName", "fac_name"), ("schoolName", "school_name")):
        if data.get(src):
            record[dst] = data[src]
    if data.get("sex") not in (None, ""):
        record["sex"] = data["sex"]
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description="读取 USB 或无线连接的安卓设备指纹")
    parser.add_argument("--adb", help="指定 adb 可执行文件路径（WSL 可使用 adb.exe）")
    parser.add_argument("--connect", metavar="HOST:PORT", help="连接并选择指定的 adb 无线端点")
    parser.add_argument("--pair", metavar="HOST:PAIRPORT", help="配对无线调试端点；需同时指定 --connect")
    parser.add_argument("--serial", help="指定确切的 adb 设备序列号")
    parser.add_argument("--list", action="store_true", help="列出已连接的 adb 设备")
    parser.add_argument("--no-login", action="store_true", help="只显示设备信息")
    parser.add_argument("--bind", action="store_true", help="明确允许命令行自动登录并绑定账户")
    parser.add_argument("--username", help="绑定账户的学号/用户名")
    parser.add_argument("--password", help="账户密码；auto 表示使用用户名末六位")
    parser.add_argument("--sync-dir", help="指定 Windows 项目目录并合并绑定的账户记录")
    parser.add_argument("--no-sync", action="store_true", help="关闭 WSL 到 Windows 项目的自动同步")
    args = parser.parse_args(argv)
    try:
        adb = find_adb(args.adb)
        if not adb:
            raise RuntimeError("找不到 adb；请设置 PATH、ADB 环境变量或使用 --adb 指定路径")
        if args.pair:
            if not args.connect:
                raise RuntimeError("--pair 需要同时指定 --connect 手机IP:连接端口")
            code = getpass.getpass("请输入无线调试配对码：")
            out, status, err = run(adb, ["pair", args.pair], timeout=45, input_text=code + "\n")
            if status or re.search(r"\b(failed|error)\b", out, re.I):
                raise RuntimeError(err or "adb 配对失败")
        if args.connect:
            out, status, err = run(adb, ["connect", args.connect], timeout=30)
            if status or re.search(r"failed to connect|cannot connect|connection refused|no route", out, re.I):
                raise RuntimeError(err or f"adb 连接 {args.connect} 失败")
        devices = list_devices(adb)
        if args.list:
            print("已连接设备：", ", ".join(devices) if devices else "（无）")
            return 0
        if args.connect:
            serial = args.connect
            if serial not in devices:
                raise RuntimeError(f"指定端点 {serial} 未连接或尚未授权")
            if args.serial and args.serial != serial:
                raise RuntimeError("--serial 和 --connect 指定了不同的设备")
        elif args.serial:
            serial = args.serial
            if serial not in devices:
                raise RuntimeError(f"设备 {serial} 未连接")
        elif len(devices) == 1:
            serial = devices[0]
        elif len(devices) > 1:
            raise RuntimeError("检测到多台设备，请使用 --serial 或 --connect 明确选择目标")
        else:
            raise RuntimeError("未检测到已授权的安卓设备")

        dev = grab_fingerprint(adb, serial)
        print(f"Serial      : {dev['serial']}")
        print(f"Brand       : {dev['brand']}")
        print(f"Model       : {dev['model']}")
        print(f"Device name : {dev['device_name']}")
        print(f"Sys edition : {dev['sys_edition']}")
        print(f"Sys version : {dev['sys_version']}")
        print(f"android_id  : {dev['android_id']}")
        print(f"App device_id: {dev['device_id']}")
        if args.no_login:
            return 0
        bind = args.bind
        if not bind and sys.stdin.isatty():
            bind = input("是否登录并将此设备绑定到一个账户？[y/N] ").strip().lower() in ("y", "yes")
        if not bind:
            print("仅显示设备信息；账户文件和配置文件均未更改。")
            return 0
        username = (args.username or "").strip() or input("请输入账户学号/用户名：").strip()
        if not username:
            raise RuntimeError("绑定设备需要明确输入学号或用户名")
        if not dev["device_id"]:
            raise RuntimeError("未读到 App 的 device_id；本次不登录、不绑定，请先在手机上安装并启动云运动")
        password = args.password
        if password == "auto":
            password = username[-6:]
        elif not password:
            password = getpass.getpass("请输入账户密码：")
        if not password:
            raise RuntimeError("绑定设备需要输入对应账户的密码")
        sync_dir = None if args.no_sync else args.sync_dir or default_sync_dir()
        source_conf = os.path.join(sync_dir, "config.ini") if sync_dir else CONF_FILE
        if not os.path.isfile(source_conf):
            raise RuntimeError(f"找不到登录基础配置：{source_conf}")
        try:
            data, token = fetch_profile(dev, username, password, source_conf)
        except ImportError as exc:
            raise RuntimeError("缺少登录依赖。WSL 请先创建独立环境："
                               "python3 -m venv ../.venv-wsl，然后执行 "
                               "../.venv-wsl/bin/python -m pip install -r requirements.txt") from exc
        if not token or not data or data.get("userName") != username:
            raise RuntimeError("登录结果未验证指定学号，账户文件未更改")
        record = _record_from_profile(dev, username, password, token, data)
        source_store = _read_store(ACC_FILE)
        _merge_record(source_store, record)
        _atomic_json(ACC_FILE, source_store)
        if sync_dir:
            try:
                _sync_record(record, sync_dir)
            except (OSError, ValueError) as exc:
                raise RuntimeError(f"本地账户已保存，但同步到 Windows 失败：{exc}") from exc
            print(f"账户已绑定并同步到 {sync_dir}")
        else:
            print("账户已绑定并写入 accounts.json")
        return 0
    except Exception as exc:
        print(f"[!] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
