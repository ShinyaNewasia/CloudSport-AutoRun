# -*- coding: utf-8 -*-
"""田径场周边轨迹生成器（两种风格）。

standard：沿 400m 跑道第 4 道规整绕圈（老版本，几何完美，容易被看出规律）。
wander  ：在「跑道 + 周边空地」范围内随机游走，形状每次都不一样，配速/步频有
          自然波动、偶有减速，点上带 GPS 抖动——看起来像真人在场上乱跑。
          区域西边界收在跑道西沿附近，避开西侧看台。

输出与云运动 tasklist 同构的 JSON，可直接 `-t tasks_else` 打表（脚本会随机挑一张）。

用法：
  python tools/make_suzhou_track.py                       # 默认 wander，生成 5 条
  python tools/make_suzhou_track.py --count 8             # 生成 8 条，每天随机一条
  python tools/make_suzhou_track.py --style standard --laps 4.7
  python tools/make_suzhou_track.py --seed 12345 --out tasks_else/my.json   # 单条固定种子
"""
import argparse
import json
import math
import os
import random

# 33.72°N 处每度对应的米数
M_PER_DEG_LAT = 110574.0
M_PER_DEG_LON = 111320.0 * math.cos(math.radians(33.72))


def _m2deg(lon_c, lat_c, dx, dy):
    """以中心为原点的米偏移 -> (lon, lat)。"""
    return lon_c + dx / M_PER_DEG_LON, lat_c + dy / M_PER_DEG_LAT


def build_stadium(lon_c, lat_c, radius, straight, laps, pace, cadence, sample_s=5):
    """规整 stadium 形环线（老版本）。"""
    r_lat = radius / M_PER_DEG_LAT
    r_lon = radius / M_PER_DEG_LON
    half = (straight / 2.0) / M_PER_DEG_LAT
    per_lap = 2 * straight + 2 * math.pi * radius
    total_m = per_lap * laps

    speed = 1000.0 / (pace * 60.0)
    stride = speed / (cadence / 60.0)
    step_len = total_m / int(round(total_m / (speed * sample_s)))

    def at(s):
        s = s % per_lap
        if s <= straight:
            return lon_c - r_lon, lat_c - half + s / M_PER_DEG_LAT
        s -= straight
        if s <= math.pi * radius:
            ang = math.pi - s / radius
            return lon_c + r_lon * math.cos(ang), lat_c + half + r_lat * math.sin(ang)
        s -= math.pi * radius
        if s <= straight:
            return lon_c + r_lon, lat_c + half - s / M_PER_DEG_LAT
        s -= straight
        ang = -s / radius
        return lon_c + r_lon * math.cos(ang), lat_c - half + r_lat * math.sin(ang)

    pts = []
    t = 0
    mile = 0.0
    n = int(round(total_m / step_len))
    for i in range(1, n + 1):
        t += sample_s
        mile += step_len
        lon, lat = at((i - 1) * step_len)
        pts.append(_mk_point(lon, lat, mile, t, speed, round(mile / stride), i))
    return pts, total_m, t


def build_wander(lon_c, lat_c, west, east, north, south, total_m, pace, cadence, rng,
                 gps_sigma_m=2.5):
    """随机游走：形状不规则、每次不同；速度有起伏、偶有减速；点带 GPS 抖动。"""
    # ---- 1. 骨架路径：带惯性的随机游走，边界反射 ----
    step = 4.0
    x = rng.uniform(-0.6 * east, 0.6 * east)
    y = rng.uniform(-0.6 * north, 0.6 * north)
    theta = rng.uniform(0, 2 * math.pi)
    path = [(x, y)]
    dist = 0.0
    while dist < total_m * 1.15:
        theta += rng.gauss(0, 0.18)                    # 惯性转向
        if rng.random() < 0.008:                       # 偶发急转（掉头/横穿）
            theta += rng.choice((-1, 1)) * rng.uniform(0.9, 2.1)
        nx = x + step * math.cos(theta)
        ny = y + step * math.sin(theta)
        # 非对称边界：西侧收窄避开看台
        lo_x, hi_x = -west, east
        if nx < lo_x:
            nx = lo_x
            theta = math.pi - theta
        elif nx > hi_x:
            nx = hi_x
            theta = math.pi - theta
        if ny < -south:
            ny = -south
            theta = -theta
        elif ny > north:
            ny = north
            theta = -theta
        x, y = nx, ny
        path.append((x, y))
        dist += step

    cum = [0.0]
    for i in range(1, len(path)):
        cum.append(cum[-1] + math.hypot(path[i][0] - path[i - 1][0], path[i][1] - path[i - 1][1]))

    def at(s):
        s = min(max(s, 0.0), cum[-1])
        lo, hi = 0, len(cum) - 1
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if cum[mid] <= s:
                lo = mid
            else:
                hi = mid
        seg = cum[hi] - cum[lo]
        f = 0.0 if seg <= 0 else (s - cum[lo]) / seg
        return (path[lo][0] + (path[hi][0] - path[lo][0]) * f,
                path[lo][1] + (path[hi][1] - path[lo][1]) * f)

    # ---- 2. 速度曲线：基准 + 慢波动 + 噪声 + 两段减速 ----
    v_base = 1000.0 / (pace * 60.0)
    stride = v_base / (cadence / 60.0)
    total_guess = total_m / v_base
    windows = []
    for _ in range(2):
        a = rng.uniform(0.15, 0.85) * total_guess
        windows.append((a, a + rng.uniform(12, 25)))
    phase = rng.uniform(0, 2 * math.pi)

    # ---- 3. 沿路径按时间采样（里程按「带噪声点的实际点距」累计，与点列严格自洽）----
    pts = []
    t = 0.0
    s = 0.0
    geo = 0.0
    prev = None
    nx_, ny_ = 0.0, 0.0        # 慢变 GPS 漂移（OU 过程），相邻点不会乱跳
    while geo < total_m:
        dt = rng.uniform(1.3, 2.6)
        v = v_base * (1 + 0.07 * math.sin(2 * math.pi * t / 170 + phase)
                      + rng.gauss(0, 0.035))
        for a, b in windows:
            if a <= t <= b:
                v *= rng.uniform(0.55, 0.7)
        v = min(max(v, 1.1), 4.4)
        s += v * dt
        t += dt
        px, py = at(s)
        # GPS 抖动：慢变，模拟真实定位漂移
        nx_ = 0.85 * nx_ + rng.gauss(0, 1.5)
        ny_ = 0.85 * ny_ + rng.gauss(0, 1.5)
        px += nx_
        py += ny_
        lon, lat = _m2deg(lon_c, lat_c, px, py)
        if prev is not None:
            geo += _hav(prev, (lon, lat))
        pts.append(_mk_point(lon, lat, geo, t, v, round(geo / stride), len(pts) + 1))
        prev = (lon, lat)
    return pts, geo, t


def build_lap(lon_c, lat_c, r_min=38.0, r_max=44.0, straight=84.0,
              total_m=2000.0, pace=5.0, cadence=172, rng=None,
              gps_sigma_m=1.2, speed_base=None,
              drift_sigma=0.9, wave_m=2.2, wobble_m=0.30):
    """沿 400m 跑道绕圈，但半径在整个跑道带内缓慢换道 + 横向游走。

    轨迹始终在跑道面内（默认半径 38~44 m，第 1 道内沿 36.5 / 第 8 道外沿 46.3），
    不会贴外沿、不会窜进草坪；圈与圈之间线条不重合，起跑/终点相位也随机。

    不规则度由三层叠加：
      · drift_sigma  —— OU 漂移（几秒到几十秒一个来回的换道）
      · wave_m/周期   —— 慢变量长周期起伏（几十米到几百米换一次道，最像真人）
      · wobble_m     —— 每个点的横向小抖动（跑动时的自然摆幅）

    speed_base: 直接指定「正常跑段」的速度(m/s)。给了就用它，忽略 pace。
                外面靠迭代调这个值，把总时长压到目标区间。
    """
    v_base = float(speed_base) if speed_base else 1000.0 / (pace * 60.0)
    stride = v_base / (cadence / 60.0)
    half = straight / 2.0

    def lap_len(r):
        return 2 * straight + 2 * math.pi * r

    def pos(u, r):
        """u∈[0,1) 沿一圈的位置 → (x, y) 米（以跑道中心为原点）。"""
        s = (u % 1.0) * lap_len(r)
        if s <= straight:                      # 左直道 南 → 北
            return -r, -half + s
        s -= straight
        if s <= math.pi * r:                   # 北弯道 西 → 东
            ang = math.pi - s / r
            return r * math.cos(ang), half + r * math.sin(ang)
        s -= math.pi * r
        if s <= straight:                      # 右直道 北 → 南
            return r, half - s
        s -= straight
        ang = -s / r                           # 南弯道 东 → 西
        return r * math.cos(ang), -half + r * math.sin(ang)

    r = rng.uniform(r_min + 1.0, r_max - 1.0)
    u = rng.uniform(0.0, 1.0)                  # 随机起跑相位
    drift = 0.0
    r_mid = 0.5 * (r_min + r_max)
    # 慢变量：几十~几百米换一次道，这条决定了「看起来是不是一条同一半径的椭圆」
    wave_period = rng.uniform(220.0, 620.0)
    wave_phase = rng.uniform(0, 2 * math.pi)
    pts, t, geo = [], 0.0, 0.0
    steps = 0.0
    prev = None
    nx_, ny_ = 0.0, 0.0
    # GPS 误差：每条轨迹一个系统性常值偏移（模拟设备/天气差异）
    bias_x = rng.gauss(0, 0.8)
    bias_y = rng.gauss(0, 0.8)
    jump_x = jump_y = 0.0
    jump_left = 0
    total_guess = total_m / v_base
    cad = cadence / 60.0
    phase = rng.uniform(0, 2 * math.pi)

    # 体力曲线：归一化时间 → 速度倍数。跑热 → 掉速 → 快走回血 → 再跑 → 又累 → 冲一段
    # 每条的“累点/回血点”随机微调，不是固定模板
    j1 = rng.uniform(-0.03, 0.03)
    knots = [
        (0.00, 0.42), (0.02, 0.95), (0.08, 1.03),          # 起步加速
        (0.22, 1.00), (0.35, 0.92 + j1),                    # 慢慢掉速
        (0.42, 0.62), (0.50, 0.56), (0.57, 0.60),           # 累了，快走
        (0.64, 0.82), (0.70, 1.00),                         # 缓过来，重新跑
        (0.80, 0.96 + j1 * 0.5),
        (0.86, 0.66), (0.91, 0.62), (0.95, 0.70),           # 又累，再快走
        (0.98, 0.98), (1.00, 0.72),                         # 最后跑起来，终点减速
    ]

    def target_v(mile_now):
        """按已跑里程的比例取体力曲线（体力是按距离消耗的）。"""
        f = min(max(mile_now / max(total_m, 1.0), 0.0), 1.0)
        for k in range(len(knots) - 1):
            t0, m0 = knots[k]
            t1, m1 = knots[k + 1]
            if t0 <= f <= t1:
                a = (f - t0) / (t1 - t0) if t1 > t0 else 0.0
                a = (1 - math.cos(a * math.pi)) / 2     # 余弦插值，过渡更顺
                return v_base * (m0 + (m1 - m0) * a)
        return v_base * knots[-1][1]

    while geo < total_m:
        dt = rng.uniform(1.2, 2.6)
        # 体力曲线 + 呼吸节奏 + 步频抖动
        v = target_v(geo) * (1 + 0.05 * math.sin(2 * math.pi * t / 90 + phase)
                             + rng.gauss(0, 0.045))
        v = min(max(v, 1.45), 5.40)   # 保证瞬时配速落在 3~12 min/km（1.39~5.56 m/s）
        ds = v * dt
        u += ds / lap_len(r)
        # 换道：OU 漂移 + 长周期慢变量 + 每点横向小抖动，三层叠加
        drift = 0.92 * drift + rng.gauss(0, drift_sigma)
        wave = wave_m * math.sin(2 * math.pi * geo / wave_period + wave_phase)
        r = min(max(r_mid + drift + wave + rng.gauss(0, wobble_m), r_min), r_max)
        t += dt
        px, py = pos(u, r)
        # GPS 误差模型（四层，贴合真实定位）：
        #   1) 常值偏移 —— 同一台设备/同一片天的系统性偏差
        #   2) 慢变漂移(OU) —— 卫星几何变化，几秒到几十秒一个来回
        #   3) 偶发跳点    —— 信号被挡（树/看台）时突跳，1~2 个点后回来
        #   4) 白噪声      —— 每解算一次的随机误差
        if jump_left > 0:
            jump_left -= 1
            if jump_left == 0:
                jump_x = jump_y = 0.0
        elif rng.random() < 0.006:
            mag = rng.uniform(1.5, 2.8)
            ang = rng.uniform(0, 2 * math.pi)
            jump_x, jump_y = mag * math.cos(ang), mag * math.sin(ang)
            jump_left = rng.randint(1, 2)

        nx_ = 0.85 * nx_ + rng.gauss(0, 0.7)
        ny_ = 0.85 * ny_ + rng.gauss(0, 0.7)
        px += bias_x + nx_ + jump_x + rng.gauss(0, 0.28)
        py += bias_y + ny_ + jump_y + rng.gauss(0, 0.28)
        lon, lat = _m2deg(lon_c, lat_c, px, py)
        if prev is not None:
            geo += _hav(prev, (lon, lat))
        # 步频随速度变化：跑起来 170 spm，慢下来（快走）降到 125 spm
        cad_i = 170.0 if v >= 2.2 else (125.0 + (v - 1.45) / (2.2 - 1.45) * 45.0)
        cad_i = min(max(cad_i, 118.0), 178.0)
        stride_i = max(0.50, v / (cad_i / 60.0))
        steps += ds / stride_i
        pts.append(_mk_point(lon, lat, geo, t, v, round(steps), len(pts) + 1))
        prev = (lon, lat)
    _clamp_to_track(pts, lon_c, lat_c, half)
    return pts, geo, t


def _clamp_to_track(pts, lon_c, lat_c, half, r_lo=37.2, r_hi=45.6, jitter=0.30):
    """把越出跑道范围的点沿法向拉回（保证 100% 落在跑道内）。

    夹紧时加 ±jitter 的微扰，避免一堆点精确排在同一条边界线上（那是伪影）。
    直道段径向=|x|；弯道段径向=到弯道圆心的距离。
    """
    rng = random.Random(0xC1A2B3)      # 固定种子，同一份数据可复现
    for p in pts:
        lon, lat = [float(v) for v in p["point"].split(",")]
        x = (lon - lon_c) * M_PER_DEG_LON
        y = (lat - lat_c) * M_PER_DEG_LAT
        ay = abs(y)
        if ay <= half:
            r = abs(x)
            if r < r_lo or r > r_hi:
                target = min(max(r, r_lo), r_hi) + rng.uniform(-jitter, jitter)
                x = math.copysign(target, x if x else 1.0)
        else:
            dy = ay - half
            r = math.hypot(x, dy)
            if r < r_lo or r > r_hi:
                target = min(max(r, r_lo), r_hi) + rng.uniform(-jitter, jitter)
                k = target / r
                x *= k
                dy *= k
                y = math.copysign(half + dy, y)
        p["point"] = f"{lon_c + x / M_PER_DEG_LON:.14f},{lat_c + y / M_PER_DEG_LAT:.14f}"
    return pts


def _hav(lonlat1, lonlat2):
    """球面距离（米）。"""
    lon1, lat1 = lonlat1
    lon2, lat2 = lonlat2
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371000.0 * math.asin(math.sqrt(h))


def _mk_point(lon, lat, mile, t, v, step_count, idx):
    return {
        "id": 0,
        "point": f"{lon:.14f},{lat:.14f}",
        "speed": round(v, 2),                       # m/s
        "runStatus": 1,
        "runRecordId": 0,
        "runTime": str(int(round(t))),
        "isFence": "Y",
        "runStep": str(int(step_count)),
        "runMileage": f"{mile:.13f}",
    }


def _wrap(pts, lon_c, lat_c):
    """补齐 runTime 严格递增（浮点四舍五入可能撞秒）。"""
    last = 0
    for p in pts:
        v = int(p["runTime"])
        if v <= last:
            v = last + 1
        p["runTime"] = str(v)
        last = v
    return pts


def main():
    ap = argparse.ArgumentParser(description="生成田径场轨迹 tasklist")
    ap.add_argument("--style", choices=["lap", "wander", "standard"], default="lap",
                    help="lap=贴着跑道绕圈并换道（默认）；wander=场地内散乱游走；standard=固定道次完美绕圈")
    ap.add_argument("--center", default="116.973120,33.720922", help="场地中心 GCJ-02：lon,lat")
    ap.add_argument("--distance-min", type=float, default=2000.0,
                    help="里程下限 m（默认 2000）")
    ap.add_argument("--distance-max", type=float, default=2550.0,
                    help="里程上限 m（默认 2550）")
    ap.add_argument("--distance", type=float, default=None,
                    help="固定里程 m；给了就不随机")
    ap.add_argument("--pace", type=float, default=5.0, help="基准配速 min/km")
    ap.add_argument("--cadence", type=int, default=172)
    ap.add_argument("--count", type=int, default=5, help="生成几条（文件名 _0.._N-1）")
    ap.add_argument("--seed", type=int, default=None, help="固定随机种子（默认随机）")
    ap.add_argument("--west", type=float, default=45.0, help="活动区域西边界 m（避开看台）")
    ap.add_argument("--east", type=float, default=58.0)
    ap.add_argument("--north", type=float, default=96.0)
    ap.add_argument("--south", type=float, default=96.0)
    # lap 模式：换道半径区间（跑道带 36.5~46.3 m，默认取内侧的 38~44）
    ap.add_argument("--radius-min", type=float, default=39.0)
    ap.add_argument("--radius-max", type=float, default=43.0)
    # standard 模式参数
    ap.add_argument("--radius", type=float, default=41.0)
    ap.add_argument("--straight", type=float, default=84.0)
    ap.add_argument("--laps", type=float, default=4.7)
    ap.add_argument("--duration-min", type=float, default=900.0,
                    help="总时长下限（秒），默认 900s=15 分钟")
    ap.add_argument("--duration-max", type=float, default=1440.0,
                    help="总时长上限（秒），默认 1440s=24 分钟")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    lon_c, lat_c = [float(v) for v in a.center.split(",")]
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out_dir = os.path.join(base_dir, "tasks_else")
    os.makedirs(out_dir, exist_ok=True)

    if a.out:                      # 指定单文件时只生成一条
        targets = [a.out]
    else:
        targets = [os.path.join(out_dir, f"tasklist_suzhou_{i}.json") for i in range(a.count)]

    for i, out in enumerate(targets):
        seed = (a.seed + i * 7919) if a.seed is not None else random.randrange(1 << 30)
        rng = random.Random(seed)
        # 每条随机里程（默认 2000~2550 m）+ 随机总时长（15~24 分钟），
        # 但两者的组合必须落在配速 3~12 min/km 内，否则重抽
        pick = random.Random(seed ^ 0x5F5F5F)
        target_L, target_T = None, None
        for _ in range(200):
            L = a.distance if a.distance else pick.uniform(a.distance_min, a.distance_max)
            T = pick.uniform(a.duration_min, a.duration_max)
            pace_min_km = (T / 60.0) / (L / 1000.0)
            if 3.0 <= pace_min_km <= 11.6:      # 11.6 留一点余量，别贴 12 的红线
                target_L, target_T = L, T
                break
        if target_L is None:                    # 极端参数凑不出来就退回中值
            target_L = (a.distance_min + a.distance_max) / 2.0
            target_T = (a.duration_min + a.duration_max) / 2.0
        if a.style == "lap":
            speed_base = 1000.0 / (a.pace * 60.0)
            pts, total_m, total_s = None, 0.0, 0.0
            for _ in range(10):
                rng = random.Random(seed)
                pts, total_m, total_s = build_lap(
                    lon_c, lat_c, r_min=a.radius_min, r_max=a.radius_max,
                    straight=a.straight,
                    total_m=target_L, pace=a.pace, cadence=a.cadence,
                    rng=rng, speed_base=speed_base)
                if abs(total_s - target_T) <= 12:
                    break
                speed_base *= total_s / max(target_T, 1.0)
                speed_base = min(max(speed_base, 0.85), 5.5)
        elif a.style == "wander":
            pts, total_m, total_s = build_wander(
                lon_c, lat_c, a.west, a.east, a.north, a.south,
                target_L, a.pace, a.cadence, rng)
        else:
            pts, total_m, total_s = build_stadium(
                lon_c, lat_c, a.radius, a.straight, a.laps, a.pace, a.cadence)
        pts = _wrap(pts, lon_c, lat_c)
        data = {
            "msg": "获取成功",
            "code": 200,
            "data": {
                "recordMileage": round(total_m / 1000.0, 2),
                "recodePace": round(total_s / 60.0 / (total_m / 1000.0), 2),
                "recodeCadence": a.cadence,
                "recodeDislikes": 2,
                "duration": int(total_s),
                "pointsList": pts,
                "schoolId": 201,
                "manageList": [],
            },
        }
        # 步频直接按「实际累计步数 / 时长」反推，和 runStep 严格一致
        total_steps = int(pts[-1]["runStep"]) if pts else 0
        data["data"]["recodeCadence"] = (
            int(round(total_steps / total_s * 60)) if total_s else a.cadence)

        with open(out, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        lons = [float(p["point"].split(",")[0]) for p in pts]
        lats = [float(p["point"].split(",")[1]) for p in pts]
        print(f"{os.path.basename(out):26s} {len(pts):4d} 点  {total_m/1000:5.2f} km  "
              f"{int(total_s):4d} s  pace {data['data']['recodePace']:.2f}  "
              f"bbox {min(lons):.5f}..{max(lons):.5f} / {min(lats):.5f}..{max(lats):.5f}")


if __name__ == "__main__":
    main()
