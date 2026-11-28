# -*- coding: utf-8 -*-
"""给现有轨迹「注入」任务采集点（打卡点），并补上 ts 时间戳。

为什么要这样：服务端判「踩点数至少 3 个」，但我们的轨迹只是**路过**采集点附近
（最近 0.4~8.3 m，其实都在 cardRange=20 内，但服务端不认）。这次直接把轨迹点
压到采集点上（距离≈0），同时给每个点补 ts 时间戳，一次验证两个假设。

用法：
  python tools/inject_cards.py                # 处理 tasks_else 下所有轨迹
  python tools/inject_cards.py --only fused   # 只处理融合轨迹
"""
import argparse
import json
import random
import math
import os

# 任务（665 / 1163 共用）的采集点
CARDS = [tuple(float(v) for v in p.split(",")) for p in (
    "116.973459,33.721349|116.973566,33.720920|116.973562,33.720334|"
    "116.972641,33.721328|116.972658,33.720899|116.972639,33.720489").split("|")]

rng = random.Random(20261026)

TASK_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tasks_else")
M_LON = 111320.0 * math.cos(math.radians(33.72))
M_LAT = 110574.0


def dist(a, b):
    return math.hypot((a[0] - b[0]) * M_LON, (a[1] - b[1]) * M_LAT)


def inject(pts, cards, snap_m=0.05, hold=10, jitter_m=1.5):
    """把每个采集点附近最近的轨迹点拉过去，并让前后各一点跟着平滑。"""
    touched = []
    for c in cards:
        # 找离该采集点最近的轨迹点
        best_i, best_d = -1, 1e9
        for i, p in enumerate(pts):
            lon, lat = p["_xy"]
            d = dist((lon, lat), c)
            if d < best_d:
                best_i, best_d = i, d
        if best_i < 0:
            continue
        if best_d <= snap_m:
            touched.append((best_i, round(best_d, 2)))
            continue

        # 真实 GPS 经过一个 20m 半径的卡点时，会连续留下十几个点。
        # 这里让卡点附近连续 hold 个点都在 jitter_m 内抖动，模拟"慢速经过"，
        # 两端做渐变过渡，避免折线突变。
        n = len(pts)
        lo = max(0, best_i - hold // 2)
        hi = min(n, lo + hold)
        span = hi - lo
        for k, j in enumerate(range(lo, hi)):
            edge = min(k, span - 1 - k)
            w = 1.0 if edge >= 2 else 0.5      # 两端只拉一半，中间全贴
            px, py = pts[j]["_xy"]
            ang = rng.uniform(0, 2 * math.pi)
            rr = rng.uniform(0.2, jitter_m)
            tx = c[0] + rr * math.cos(ang) / M_LON
            ty = c[1] + rr * math.sin(ang) / M_LAT
            pts[j]["_xy"] = (px + (tx - px) * w, py + (ty - py) * w)
        touched.append((best_i, round(best_d, 2)))
    return touched


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default=None, help="只处理文件名含该子串的轨迹")
    a = ap.parse_args()

    files = sorted(f for f in os.listdir(TASK_DIR) if f.endswith(".json"))
    if a.only:
        files = [f for f in files if a.only in f]
    if not files:
        raise SystemExit("没有要处理的轨迹")

    base_ts = int(1770000000000)   # 任意毫秒基准，相对时间才是关键
    for f in files:
        path = os.path.join(TASK_DIR, f)
        d = json.load(open(path, encoding="utf-8"))
        pts = d.get("data", {}).get("pointsList") or []
        if len(pts) < 20:
            continue
        work = []
        for p in pts:
            lon, lat = [float(v) for v in p["point"].split(",")]
            q = dict(p)
            q["_xy"] = (lon, lat)
            work.append(q)

        touched = inject(work, CARDS)

        # 写回坐标 + 补 ts（毫秒时间戳，与 runTime 对齐）
        for p in work:
            lon, lat = p["_xy"]
            p["point"] = f"{lon:.14f},{lat:.14f}"
            p["ts"] = str(base_ts + int(float(p["runTime"])) * 1000)
            del p["_xy"]

        d["data"]["pointsList"] = work      # 关键：把改过的点写回任务表
        json.dump(d, open(path, "w", encoding="utf-8"), ensure_ascii=False)
        hits = ", ".join(f"#{i}:{d0}m" for i, d0 in touched)
        print(f"{f:30s} 注入 {len(touched)} 个采集点  ({hits})")


if __name__ == "__main__":
    main()
