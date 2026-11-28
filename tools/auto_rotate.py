# -*- coding: utf-8 -*-
"""自动轮换跑：每次按顺序挑 1 个（或 --all 全部）账户交给 multi_run 跑。

为什么轮换而不是每次全跑：几个账户同 IP 同时段一起出轨迹，是最容易被判批量代跑
的模式；轮换把动作摊开到不同天，风险小得多。

状态文件：_run/rotation.json（记着下一个该轮到谁、以及每次的结果）

用法：
  python tools/auto_rotate.py --status      # 看下一个轮到谁
  python tools/auto_rotate.py --dry-run     # 看这次会挑谁（不跑）
  python tools/auto_rotate.py               # 真跑：挑下一个账户
  python tools/auto_rotate.py --per-run 2   # 每次挑两个
  python tools/auto_rotate.py --all         # 三个一次全跑
  python tools/auto_rotate.py --reset       # 轮换指针归零
  python tools/auto_rotate.py --order STUDENT_ID_1,STUDENT_ID_2,STUDENT_ID_3
"""
import argparse
import json
import os
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import accounts as A          # noqa: E402
import tools.multi_run as MR  # noqa: E402

STATE_FILE = os.path.join(BASE, "_run", "rotation.json")
# 合成模式（可选）：给定这条配置就现场生成随机轨迹；默认不启用，
# 默认是「从 tasks_else 里随机抽取一条」，每个账户各抽一条、互不相同。
DEFAULT_ROUTE = os.path.join("examples", "routes", "deform_auto.json")
# 默认轮换名单：请在首次使用前替换为自己的学号
DEFAULT_ORDER = ["STUDENT_ID_1", "STUDENT_ID_2", "STUDENT_ID_3"]


def load_state(order):
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    st.setdefault("order", list(order))
    st.setdefault("next", 0)
    st.setdefault("history", [])
    return st


def save_state(st):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)


def main(argv=None):
    ap = argparse.ArgumentParser(description="自动轮换跑账户")
    ap.add_argument("--order", default=None, help=f"轮换名单（默认 {','.join(DEFAULT_ORDER)}）")
    ap.add_argument("--per-run", type=int, default=1, help="每次跑几个（默认 1）")
    ap.add_argument("--all", action="store_true", help="这次把名单里的全跑一遍")
    ap.add_argument("--force", action="store_true", help="今天跑过也照跑")
    ap.add_argument("--reset", action="store_true", help="轮换指针归零")
    ap.add_argument("--status", action="store_true", help="只看状态")
    ap.add_argument("--dry-run", action="store_true", help="只看这次挑谁，不真跑")
    ap.add_argument("--task-dir", default=None, help="轨迹目录（默认 tasks_else）")
    ap.add_argument("--route-config", default=None,
                    help="改用随机合成轨迹（给配置文件路径）；默认从 tasks_else 随机抽取")
    ap.add_argument("--synthesize", action="store_true",
                    help=f"等价于 --route-config {DEFAULT_ROUTE}")
    args = ap.parse_args(argv)

    order = [x.strip() for x in (args.order.split(",") if args.order else DEFAULT_ORDER) if x.strip()]
    st = load_state(order)
    if args.order:
        st["order"] = order
    order = st["order"]

    if args.reset:
        st["next"] = 0
        save_state(st)
        print(f"[轮换] 指针已归零，下一个：{order[0]}")

    n = len(order) if args.all else max(1, args.per_run)
    picks = [order[(st["next"] + i) % len(order)] for i in range(n)]

    # 今天已经跑过的账户不再重复跑（除非 --force）——避免手动跑过一次后，定时任务又补一条
    today = time.strftime("%Y-%m-%d")
    ran_today = set()
    for h in st.get("history", []):
        if str(h.get("ts", "")).startswith(today) and h.get("rc") in (0, None):
            ran_today.update(str(h.get("users", "")).split(","))
    if ran_today and not args.force:
        skipped_today = [p for p in picks if p in ran_today]
        picks = [p for p in picks if p not in ran_today]
        if skipped_today:
            print(f"[跳过] 今天已经跑过：{skipped_today}（要强跑加 --force）")
        if not picks:
            print("[轮换] 名单里的账户今天都跑过了，本次不动")
            return 0

    # 名单里有账户在 accounts.json 里找不到就报警（不再默默跑别的）
    store = A.load_store()
    have = {a.get("username") for a in store.get("accounts", [])}
    missing = [p for p in picks if p not in have]
    if missing:
        print(f"[!] accounts.json 里没有这些学号：{missing}")
        return 2

    if args.status:
        print(f"[轮换] 名单 {order}")
        print(f"[轮换] 下一个 {picks[0]}（指针 {st['next']}/{len(order)}）")
        for h in st["history"][-5:]:
            print(f"   {h.get('ts')}  {h.get('users')}  rc={h.get('rc')}")
        return 0

    print(f"[轮换] 本次挑：{picks}（指针 {st['next']} → {(st['next'] + n) % len(order)}）")
    if args.dry_run:
        print("[dry-run] 不启动子进程")
        return 0

    cmd = ["--accounts", ",".join(picks), "--concurrency", str(min(3, len(picks)))]
    # 同一台设备的多学号同跑需要显式放行（风险自负，multi_run 会照排队跑）
    devs = {}
    for a in store["accounts"]:
        if a.get("username") in picks:
            devs.setdefault((a.get("device_id") or "").strip(), []).append(a["username"])
    if any(len(v) > 1 for v in devs.values() if v and len(v) > 1):
        cmd.append("--allow-shared-device")
    route_cfg = args.route_config or (DEFAULT_ROUTE if args.synthesize else None)
    if route_cfg:
        print(f"[轮换] 轨迹来源：随机合成（{route_cfg}，每次 seed 不同）")
        cmd += ["--route-config", route_cfg]
    else:
        print("[轮换] 轨迹来源：tasks_else 随机抽取（每个账户一条，互不相同）")
        if args.task_dir:
            cmd += ["--task-dir", args.task_dir]

    rc = MR.main(cmd)
    st["next"] = (st["next"] + n) % len(order)
    st["history"].append({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                          "users": ",".join(picks), "rc": rc})
    st["history"] = st["history"][-50:]
    save_state(st)
    print(f"[轮换] 完成，下一次从 {order[st['next']]} 开始")
    return rc


if __name__ == "__main__":
    # 计划任务直接调 python 跑本脚本（不经 .bat，那层在本机被拦），所以自己落盘一份输出
    os.makedirs(os.path.join(BASE, "_run"), exist_ok=True)
    _log_path = os.path.join(BASE, "_run", "auto_rotate.log")

    class _Tee:
        def __init__(self, *streams):
            self.streams = streams

        def write(self, s):
            for st in self.streams:
                try:
                    st.write(s)
                    st.flush()
                except Exception:            # noqa: BLE001
                    pass
            return len(s)

        def flush(self):
            for st in self.streams:
                try:
                    st.flush()
                except Exception:            # noqa: BLE001
                    pass

    _fh = open(_log_path, "a", encoding="utf-8")
    _fh.write("\n==== %s ====\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
    _fh.flush()
    sys.stdout = _Tee(sys.__stdout__, _fh)
    sys.stderr = _Tee(sys.__stderr__, _fh)
    sys.exit(main())
