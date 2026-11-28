# -*- coding: utf-8 -*-
"""把轨迹从中间道次挪到跑道最外沿（第 8 道）。

保持轨迹形状不变，只改径向距离：40.0~42.5 m -> 44.8~46.1 m。
跑道第 1 道内沿 36.5 m、第 8 道外沿 46.3 m。
半径变大 => 周长变长，所以按新坐标重算里程，并在 2.5 km 处截断。
"""
import json
import math
import os
import sys

HALF = 42.0
R_OLD_MIN, R_OLD_MAX = 40.0, 42.5
R_NEW_MIN, R_NEW_MAX = 44.8, 46.1
M_LON = 111320.0 * math.cos(math.radians(33.72))
M_LAT = 110574.0
LON_C = 116.973120
LAT_C = 33.720922
CAP_M = 2500.0

CARDS = [tuple(float(v) for v in p.split(",")) for p in (
    "116.973459,33.721349|116.973566,33.720920|116.973562,33.720334|"
    "116.972641,33.721328|116.972658,33.720899|116.972639,33.720489").split("|")]


def hav(a, b):
    p1, p2 = math.radians(a[1]), math.radians(b[1])
    dp = p2 - p1
    dl = math.radians(b[0] - a[0])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371000.0 * math.asin(math.sqrt(h))


def radial(x, y):
    ay = abs(y)
    return abs(x) if ay <= HALF else math.hypot(x, ay - HALF)


def set_radial(x, y, r_new):
    ay = abs(y)
    if ay <= HALF:
        return math.copysign(r_new, x if x else 1.0), y
    dy = ay - HALF
    r_old = math.hypot(x, dy)
    if r_old < 1e-6:
        return x, y
    k = r_new / r_old
    return x * k, math.copysign(HALF + dy * k, y)


def dm(a, b):
    return math.hypot((a[0] - b[0]) * M_LON, (a[1] - b[1]) * M_LAT)


def main():
    base = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tasks_else")
    files = sorted(f for f in os.listdir(base) if f.endswith(".json"))
    print("%-26s %-24s %s" % ("trace", "radial/km", "card-dist result"))
    for f in files:
        path = os.path.join(base, f)
        d = json.load(open(path, encoding="utf-8"))
        pts = d.get("data", {}).get("pointsList") or []
        if len(pts) < 20:
            continue

        xy_new = []
        for p in pts:
            lon, lat = [float(v) for v in p["point"].split(",")]
            x = (lon - LON_C) * M_LON
            y = (lat - LAT_C) * M_LAT
            r_old = radial(x, y)
            t = (r_old - R_OLD_MIN) / (R_OLD_MAX - R_OLD_MIN) if R_OLD_MAX > R_OLD_MIN else 0.5
            t = min(max(t, 0.0), 1.0)
            r_new = R_NEW_MIN + t * (R_NEW_MAX - R_NEW_MIN)
            nx, ny = set_radial(x, y, r_new)
            lon2, lat2 = LON_C + nx / M_LON, LAT_C + ny / M_LAT
            p["point"] = "%.14f,%.14f" % (lon2, lat2)
            xy_new.append((lon2, lat2))

        geo = 0.0
        keep = []
        prev = None
        for p, (lon2, lat2) in zip(pts, xy_new):
            if prev is not None:
                geo += hav(prev, (lon2, lat2))
            prev = (lon2, lat2)
            p["runMileage"] = "%.13f" % geo
            keep.append(p)
            if geo >= CAP_M:
                break

        data = d["data"]
        data["pointsList"] = keep
        data["recordMileage"] = round(geo / 1000.0, 2)
        dur = int(keep[-1]["runTime"])
        data["duration"] = dur
        data["recodePace"] = round((dur / 60.0) / (geo / 1000.0), 2) if geo else 0
        data["recodeCadence"] = int(round(int(keep[-1]["runStep"]) / dur * 60)) if dur else 0

        n = len(keep)
        rs = [radial((a - LON_C) * M_LON, (b - LAT_C) * M_LAT) for a, b in xy_new[:n]]
        cmins = [min(dm(p, c) for p in xy_new[:n]) for c in CARDS]
        hits = sum(1 for x in cmins if x <= 20.0)
        km = geo / 1000.0
        ok = "OK" if (hits == 6 and 2.0 <= km <= 2.55 and 900 <= dur <= 1440) else "!! hits=%d" % hits
        json.dump(d, open(path, "w", encoding="utf-8"), ensure_ascii=False)
        print("%-26s %.1f~%.1fm %.2fkm %ds | %s %s"
              % (f, min(rs), max(rs), km, dur,
                 " ".join("%.1f" % x for x in cmins), ok))


if __name__ == "__main__":
    main()
