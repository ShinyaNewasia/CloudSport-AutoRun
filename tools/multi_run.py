# -*- coding: utf-8 -*-
"""多账户并行跑：每个账户一份独立配置 + 独立轨迹 + 独立日志。

为什么必须分开（不是洁癖）：
  1. **设备指纹**：accounts.json 里每个学号带着自己真机的 device_id/device_name。
     混用一份 config 会让服务端把多个学号关联到同一台设备。
  2. **轨迹**：同一张轨迹表在两个账户上同时跑，是「批量代跑」最容易识别的特征
     （服务端有近似重复检测，学校也明确人工查重）。所以这里给每个账户分配
     *不同* 的轨迹文件；轨迹条数不够时会拒绝启动，而不是偷偷复用。
  3. **日志/故障隔离**：一个账户失败不影响其它账户，事后按学号翻日志。

用法：
  python tools/multi_run.py                    # 跑 accounts.json 里全部账户
  python tools/multi_run.py --dry-run          # 只打印计划，不联网、不建记录
  python tools/multi_run.py --accounts STUDENT_ID_1,STUDENT_ID_2
  python tools/multi_run.py --concurrency 2 --stagger 120
  python tools/multi_run.py --selftest         # 用假子进程验证调度，不碰网络

产出：_run/<时间戳>/<学号>.ini / tasks_<学号>/ / <学号>.log
"""
import argparse
import configparser
import glob
import json
import os
import random
import re
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import accounts as A          # noqa: E402  复用账户存储（同一份 accounts.json）

BASE_CONF = os.path.join(BASE, "config.ini")
USER_FIELDS = ("token", "device_id", "device_name", "sys_edition", "uuid")


def mask(s, keep=4):
    s = str(s or "")
    return (s[:keep] + "***" + s[-2:]) if len(s) > keep + 2 else ("<空>" if not s else "***")


def pick_accounts(store, wanted=None):
    accs = store.get("accounts") or []
    if wanted:
        want = [w.strip() for w in wanted.split(",") if w.strip()]
        by_u = {}
        for a in accs:
            by_u.setdefault(a.get("username"), a)
        missing = [w for w in want if w not in by_u]
        if missing:
            raise SystemExit(f"[!] accounts.json 里找不到这些学号：{missing}")
        accs = [by_u[w] for w in want]
    return accs


def check_accounts(accs, allow_shared_device=False):
    """返回可跑账户 + 跳过原因。没密码也不排除：token 有效就能跑，过期时靠自动重登。"""
    ok, skipped = [], []
    seen_dev = {}
    for a in accs:
        u = (a.get("username") or "").strip()
        if not u:
            skipped.append((a, "没有学号"))
            continue
        dev = (a.get("device_id") or "").strip()
        if not dev:
            skipped.append((a, "没有 device_id（先跑一次 抓取设备.bat）"))
            continue
        pwd = (a.get("password") or "").strip()
        tok = (a.get("token") or "").strip()
        if not pwd and not tok:
            skipped.append((a, "既没 token 也没密码"))
            continue
        if dev in seen_dev and not allow_shared_device:
            skipped.append((a, f"device_id 与 {seen_dev[dev]} 相同（同设备多学号，最容易被判代跑）"))
            continue
        seen_dev.setdefault(dev, u)
        ok.append(a)
    return ok, skipped


def build_conf(acc, out_path):
    """以 config.ini 为底，覆盖该账户自己的凭证与设备指纹。"""
    c = configparser.ConfigParser()
    if not c.read(BASE_CONF, encoding="utf-8"):
        raise SystemExit(f"[!] 读不到基础配置 {BASE_CONF}")
    if "User" not in c:
        c.add_section("User")
    if "Login" not in c:
        c.add_section("Login")
    c.set("User", "token", (acc.get("token") or "").strip())
    for f in USER_FIELDS[1:]:
        c.set("User", f, (acc.get(f) or "").strip())
    c.set("Login", "username", (acc.get("username") or "").strip())
    c.set("Login", "password", (acc.get("password") or "").strip())
    with open(out_path, "w", encoding="utf-8") as f:
        c.write(f)


def sync_back(acc, ini_path):
    """把跑完后的 token/设备字段同步回 accounts.json（脚本登录刷新过 token 时用）。"""
    try:
        c = configparser.ConfigParser()
        if not c.read(ini_path, encoding="utf-8"):
            return
        store = A.load_store()
        hit = False
        for a in store.get("accounts", []):
            if a.get("username") == acc.get("username"):
                for f in USER_FIELDS:
                    v = (c.get("User", f, fallback="") or "").strip()
                    if v:
                        a[f] = v
                a["last_used"] = A.now()
                hit = True
        if hit:
            A.save_store(store)
    except Exception as exc:                       # noqa: BLE001
        print(f"[同步] {acc.get('username')} 回写 accounts.json 失败（不影响本次结果）：{exc}")


def _track_meta(path):
    """读一条轨迹的 (里程km, 时长s)，读不出来就当 0（不影响分配，只是少一个偏好）。"""
    try:
        d = json.load(open(path, encoding="utf-8"))["data"]
        return float(d.get("recordMileage") or 0), int(d.get("duration") or 0)
    except Exception:                              # noqa: BLE001
        return 0.0, 0


def assign_tracks(accs, task_dir, tries=400):
    """一账户一条轨迹：互不相同，且尽量让各账户的里程与时长都拉开。

    不能复用同一张轨迹（横向比对一下就露馅）；同样不希望四条轨迹的
    「里程/时长」撞在一起（四条一模一样时长一起交卷也很假）。
    做法：随机抽若干组，取「最小成对差异」最大的一组。
    """
    files = sorted(glob.glob(os.path.join(task_dir, "*.json")))
    if len(files) < len(accs):
        raise SystemExit(
            f"[!] 轨迹不够分：{len(accs)} 个账户，{task_dir} 里只有 {len(files)} 条轨迹。\n"
            "    同一张轨迹在多账户同时跑是批量代跑最明显的特征，拒绝复用。\n"
            "    先用「融合轨迹.bat」或生成器再做几条。")
    if len(accs) == 1:
        return {accs[0]["username"]: random.choice(files)}

    meta = {f: _track_meta(f) for f in files}
    best, best_score = None, -1.0
    for _ in range(tries):
        pick = random.sample(files, len(accs))
        score = min(
            abs(meta[pick[i]][0] - meta[pick[j]][0]) * 1000.0   # 里程差（米）
            + abs(meta[pick[i]][1] - meta[pick[j]][1]) * 0.6    # 时长差（秒，折半算）
            for i in range(len(pick)) for j in range(i + 1, len(pick)))
        if score > best_score:
            best, best_score = pick, score
    random.shuffle(best)
    return {a["username"]: f for a, f in zip(accs, best)}


def record_rotation_history(done):
    """把本次手动跑的结果追加到 _run/rotation.json 的 history（供自动任务去重）。

    这样「白天手动跑过、晚上开机兜底又补一条」就不会发生。
    """
    path = os.path.join(BASE, "_run", "rotation.json")
    try:
        st = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
        st.setdefault("order", [])
        st.setdefault("next", 0)
        st.setdefault("history", [])
        for j in done:
            if j.get("rc") == 0:
                st["history"].append({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                                      "users": j["acc"]["username"], "rc": 0})
        st["history"] = st["history"][-80:]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception as exc:                    # noqa: BLE001
        print(f"[轮换] 历史记录写入失败（不影响本次结果）：{exc}")


_TQDM_RE = re.compile(r"(\d+)/(\d+)\s*\[(\d+):(\d+)<(\d+):(\d+)")


def _log_progress(log_path):
    """从子进程日志里读最后一条 tqdm 进度 → (已完成, 总数, 已用秒, 剩余秒)。

    读不出来（还没出第一批）返回 None，调用方按"启动中"显示。
    """
    try:
        with open(log_path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 8192))
            raw = f.read()
    except OSError:
        return None
    text = None
    for enc in ("utf-8", "gbk"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("utf-8", "replace")
    hits = _TQDM_RE.findall(text)
    if not hits:
        return None
    d, tot, em, es, rm, rs = hits[-1]
    return int(d), int(tot), int(em) * 60 + int(es), int(rm) * 60 + int(rs)


def _mmss(seconds):
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def print_status(running, pending, done, t0):
    """在控制台打一屏实时状态：账户 / 进度 / 百分比 / 已用 / 剩余。"""
    import time as _t
    print("-" * 64)
    print(f"[{_t.strftime('%H:%M:%S')}] 总已用 {_mmss(_t.time() - t0)} · "
          f"运行中 {len(running)} · 排队 {len(pending)} · 已完成 {len(done)}")
    for j in running:
        u = j["acc"]["username"]
        name = j["acc"].get("name") or ""
        prog = _log_progress(j["log"])
        if prog:
            d, tot, el, rem = prog
            pct = int(d / tot * 100) if tot else 0
            bar_n = int(pct / 5)
            bar = "[" + "#" * bar_n + "-" * (20 - bar_n) + "]"
            print(f"  {u} {name:<4} {bar} {pct:3d}%  {d}/{tot}  "
                  f"已用 {_mmss(el)}  剩余 {_mmss(rem)}")
        else:
            print(f"  {u} {name:<4} [启动中]  已用 {_mmss(_t.time() - j['started'])}")
    for j in pending:
        print(f"  {j['acc']['username']} {j['acc'].get('name') or '':<4} [排队中，等并发位]")
    print("-" * 64)


def main(argv=None):
    ap = argparse.ArgumentParser(description="多账户并行跑")
    ap.add_argument("--accounts", default=None, help="逗号分隔的学号；默认全部")
    ap.add_argument("--task-dir", default=os.path.join(BASE, "tasks_else"), help="轨迹目录")
    ap.add_argument("--concurrency", type=int, default=3, help="同时最多跑几个（默认 3）")
    ap.add_argument("--stagger", type=int, default=60, help="逐个错开启动的秒数（默认 60）")
    ap.add_argument("--timeout", type=int, default=45 * 60, help="单个账户超时秒数")
    ap.add_argument("--allow-shared-device", action="store_true",
                    help="允许 device_id 相同的多个账户同跑（风险：可能互相顶掉会话）")
    ap.add_argument("--route-config", default=None,
                    help="用随机合成轨迹跑（每次 seed 不同），给了就不再打表；"
                         "例 examples/routes/deform_suzhou.json")
    ap.add_argument("--countdown", type=int, default=5,
                    help="开跑前的 3-2-1 式倒计时秒数（默认 5，0=不要）")
    ap.add_argument("--status-every", type=int, default=30,
                    help="每隔多少秒打一次实时状态（账户/进度/剩余时间，默认 30）")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划，不启动任何子进程")
    ap.add_argument("--selftest", action="store_true", help="用假子进程验证调度，不碰网络")
    args = ap.parse_args(argv)

    route_cfg = None
    if args.route_config:
        route_cfg = args.route_config if os.path.isabs(args.route_config) \
            else os.path.join(BASE, args.route_config)
        if not os.path.exists(route_cfg):
            raise SystemExit(f"[!] 轨迹配置不存在：{route_cfg}")

    store = A.load_store()
    accs = pick_accounts(store, args.accounts)
    ok, skipped = check_accounts(accs, args.allow_shared_device)
    if skipped:
        print("[跳过]")
        for a, why in skipped:
            print(f"  {a.get('username') or '(无学号)'} {a.get('name') or ''}：{why}")
    if not ok:
        raise SystemExit("[!] 没有可跑的账户")

    if args.selftest or route_cfg:
        tracks = {a["username"]: "__fake__" if args.selftest else "__generated__" for a in ok}
    else:
        tracks = assign_tracks(ok, args.task_dir)

    stamp = time.strftime("%Y%m%d-%H%M%S")
    run_dir = os.path.join(BASE, "_run", stamp)
    os.makedirs(run_dir, exist_ok=True)
    print(f"\n并发 {args.concurrency} · 错开 {args.stagger}s · 共 {len(ok)} 个账户 · 产出 {run_dir}")
    if route_cfg:
        print(f"轨迹来源：随机合成（{os.path.basename(route_cfg)}，每次 seed 不同）")
    print()
    print(f"{'学号':<12} {'姓名':<8} {'设备':<18} {'轨迹':<28} {'token'}")
    for a in ok:
        label = ("随机生成" if route_cfg else os.path.basename(tracks[a['username']]))
        print(f"{a['username']:<12} {(a.get('name') or '-'):<8} "
              f"{(a.get('device_name') or '-'):<18} {label:<28} {mask(a.get('token'))}")

    jobs = []
    for a in ok:
        u = a["username"]
        ini = os.path.join(run_dir, f"{u}.ini")
        if not args.selftest:
            build_conf(a, ini)
        if args.selftest:
            cmd = [sys.executable, "-c",
                   f"import time,sys; time.sleep(2); print('[fake] {u} 跑完')"]
        elif route_cfg:
            cmd = [sys.executable, "-u", "main.py", "-f", ini, "--route-config", route_cfg]
        else:
            tdir = os.path.join(run_dir, f"tasks_{u}")
            os.makedirs(tdir, exist_ok=True)
            # 只放这一条轨迹：main.py -t 目录是随机挑，单文件才是确定的
            src = tracks[u]
            dst = os.path.join(tdir, os.path.basename(src))
            with open(src, "rb") as fi, open(dst, "wb") as fo:
                fo.write(fi.read())
            cmd = [sys.executable, "-u", "main.py", "-f", ini, "-a", "-t", tdir]
        jobs.append({"acc": a, "cmd": cmd, "log": os.path.join(run_dir, f"{u}.log"),
                     "proc": None, "rc": None, "started": None})

    if args.dry_run:
        print("\n[dry-run] 只建了配置与轨迹目录，不启动子进程。")
        for j in jobs:
            print(f"  {j['acc']['username']}: {' '.join(j['cmd'])}")
        return 0

    # ---- 调度：最多 concurrency 个并发，逐个错开 stagger 秒 ----
    if args.countdown > 0:
        for i in range(args.countdown, 0, -1):
            sys.stdout.write(f"\r  准备开跑… {i}  ")
            sys.stdout.flush()
            time.sleep(1)
        sys.stdout.write("\r" + " " * 30 + "\r")
        sys.stdout.flush()

    pending, running, done = list(jobs), [], []
    next_start = 0.0
    t0 = time.time()
    last_status = t0 - args.status_every + 1      # 启动后 1 秒内先给一版状态
    while pending or running:
        now = time.time()
        while pending and len(running) < args.concurrency and now >= next_start:
            j = pending.pop(0)
            log = open(j["log"], "w", encoding="utf-8", errors="replace")
            j["_fh"] = log
            j["proc"] = subprocess.Popen(j["cmd"], cwd=BASE, stdout=log, stderr=subprocess.STDOUT)
            j["started"] = now
            running.append(j)
            next_start = now + args.stagger
            print(f"[启动] {j['acc']['username']} {j['acc'].get('name') or ''} "
                  f"(pid {j['proc'].pid}) → {os.path.basename(j['log'])}")
        for j in list(running):
            rc = j["proc"].poll()
            if rc is None and now - j["started"] > args.timeout:
                j["proc"].kill()
                rc = j["proc"].wait()
                print(f"[超时] {j['acc']['username']} 超过 {args.timeout}s，已终止")
            if rc is not None:
                j["rc"] = rc
                j["_fh"].close()
                running.remove(j)
                done.append(j)
                if not args.selftest:
                    sync_back(j["acc"], os.path.join(run_dir, f"{j['acc']['username']}.ini"))
                prog = _log_progress(j["log"])
                tail = f"  {prog[0]}/{prog[1]}" if prog else ""
                print(f"[结束] {j['acc']['username']} {j['acc'].get('name') or ''} "
                      f"退出码 {rc}{tail}")
        if args.status_every and now - last_status >= args.status_every:
            print_status(running, pending, done, t0)
            last_status = now
        time.sleep(1)

    # ---- 汇总 ----
    print("\n" + "=" * 72)
    print(f"{'学号':<12} {'姓名':<8} {'退出码':<6} {'isStandard':<12} 结论")
    for j in sorted(done, key=lambda x: x["acc"]["username"]):
        std, verdict = "-", "见日志"
        try:
            text = open(j["log"], encoding="utf-8", errors="replace").read()
            for line in text.splitlines():
                if "[isStandard 预检]" in line:
                    std = "Y" if "isStandard='Y'" in line else ("N" if "isStandard='N'" in line else "-")
            if "成绩合格" in text:
                verdict = "✅ 服务端回「成绩合格」"
            elif std == "N":
                verdict = "❌ isStandard=N（未达标）"
            elif j["rc"] not in (0, None):
                verdict = "⚠ 中途失败，看日志"
        except OSError:
            pass
        print(f"{j['acc']['username']:<12} {(j['acc'].get('name') or '-'):<8} "
              f"{str(j['rc']):<6} {std:<12} {verdict}")
    print(f"\n总耗时 {time.time()-t0:.0f}s · 日志在 {run_dir}")
    record_rotation_history(done)
    return 0 if all(j["rc"] == 0 for j in done) else 2


if __name__ == "__main__":
    sys.exit(main())
