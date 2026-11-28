"""Offline motion model; observer calibration describes one recording, not a population.

The latent movement and the batched step-counter observation are separate. No
coordinates, account data, headers or request bodies are retained by calibration.
"""
import collections
import bisect
import hashlib
import json
import math
import random
import statistics
from pathlib import Path


def calibrate_observer(path):
    raw = Path(path).read_bytes()
    records = [json.loads(line) for line in raw.decode('utf-8-sig').splitlines() if line.strip()]
    locations = [r for r in records if r['type'] == 'location']
    counters = [r['payload']['value'] for r in records if r['type'] == 'step_sensor']
    points = [r['payload']['fields'] for r in records if r['type'] == 'db_row'
              and r['payload'].get('table') == 'RUN_POINT_MODEL']
    if len(locations) < 2 or len(counters) < 2 or len(points) < 2:
        raise ValueError('样本缺少定位、原始计步或数据库运动点')
    tasks = {str(p.get('taskId')) for p in points}
    if len(tasks) != 1:
        raise ValueError('校准要求单次运动记录，请先按任务分开')
    duration = float(points[-1]['runTime']) - float(points[0]['runTime'])
    distance = float(points[-1]['runMileage']) - float(points[0]['runMileage'])
    steps = float(points[-1]['runStep']) - float(points[0]['runStep'])
    if min(duration, distance, steps) <= 0:
        raise ValueError('运动时间、里程和步数跨度必须为正')
    times = [float(p['runTime']) for p in points]
    if any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError('数据库运动点时间必须严格递增')
    def value_at(t, key):
        j = min(len(points)-1, max(1, bisect.bisect_left(times, t)))
        fraction = (t-times[j-1])/(times[j]-times[j-1])
        return float(points[j-1][key]) + fraction*(float(points[j][key])-float(points[j-1][key]))
    windows = []
    start = times[0]
    while start < times[-1]:
        end = min(start+30, times[-1])
        dm = value_at(end, 'runMileage')-value_at(start, 'runMileage')
        ds = value_at(end, 'runStep')-value_at(start, 'runStep')
        if dm <= 0 or ds <= 0:
            raise ValueError('样本窗口包含静止或回退，不能用于当前连续运动模型')
        windows.append([end-start, dm/(end-start)/(distance/duration),
                        ds/(end-start)/(steps/duration)])
        start = end
    increments = [b-a for a, b in zip(counters, counters[1:]) if b > a]
    batch = collections.Counter(increments).most_common(1)[0][0]
    intervals = [(b['elapsed_realtime_ns']-a['elapsed_realtime_ns'])/1e9
                 for a, b in zip(locations, locations[1:])]
    return {
        'schema_version': 1,
        'reference': {
            'sha256': hashlib.sha256(raw).hexdigest(), 'session_count': 1,
            'duration_s': duration, 'distance_m': distance,
            'pace_min_km': duration/60/(distance/1000),
            'cadence_spm': steps*60/duration,
            'location_interval_s': statistics.median(intervals),
            'step_counter_batch': int(batch),
            'step_batch_fraction': increments.count(batch)/len(increments),
            'motion_windows': windows,
            'window_seconds': 30,
        },
        # These are explicit simulation assumptions, not fitted demographic facts.
        'assumptions': {
            'speed_cv': 0.08, 'correlation_s': 25.0,
            'warmup_s': 0.0, 'cooldown_s': 0.0,
            'event_count': 0, 'event_duration_s': 35.0, 'event_amplitude': 0.12,
            'rest_probability': 0.0, 'rest_min_s': 10.0, 'rest_max_s': 25.0,
            'cadence_speed_exponent': 0.35,
        },
        'limitations': ['single_session', 'no_demographic_standard',
                        '30s_aggregation', 'no_cross_day_model'],
    }


def load_profile(value, base_dir):
    profile = (json.loads((Path(base_dir)/value).read_text(encoding='utf-8-sig'))
               if isinstance(value, str) else value)
    if not isinstance(profile, dict) or profile.get('schema_version') != 1:
        raise ValueError('motion_profile 必须是 schema_version=1 的配置或配置文件路径')
    reference, assumptions = profile.get('reference', {}), profile.get('assumptions', {})
    limits = {
        'speed_cv': (0, .4), 'correlation_s': (1, 300),
        'warmup_s': (0, 300), 'cooldown_s': (0, 300),
        'event_count': (0, 10), 'event_duration_s': (1, 300),
        'event_amplitude': (0, .4), 'rest_probability': (0, 1),
        'rest_min_s': (0, 300), 'rest_max_s': (0, 300),
        'cadence_speed_exponent': (0, 1),
    }
    if set(assumptions) != set(limits):
        raise ValueError('motion_profile.assumptions 字段不完整或含未知字段')
    for k, (lo, hi) in limits.items():
        v = assumptions[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
            raise ValueError('非法运动参数: '+k)
    if int(assumptions['event_count']) != assumptions['event_count']:
        raise ValueError('event_count 必须为整数')
    if assumptions['rest_min_s'] > assumptions['rest_max_s']:
        raise ValueError('rest_min_s 不能大于 rest_max_s')
    for k in ('pace_min_km', 'cadence_spm', 'location_interval_s', 'step_counter_batch'):
        v = reference.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
            raise ValueError('非法观测参数: '+k)
    if int(reference['step_counter_batch']) != reference['step_counter_batch']:
        raise ValueError('step_counter_batch 必须为整数')
    windows = reference.get('motion_windows')
    if windows is not None:
        if not isinstance(windows, list) or not windows:
            raise ValueError('motion_windows 必须包含运动窗口')
        for window in windows:
            if (not isinstance(window, list) or len(window) != 3 or
                    any(isinstance(v, bool) or not isinstance(v, (int, float)) or
                        not math.isfinite(v) for v in window) or
                    window[0] <= 0 or window[1] <= 0 or window[2] <= 0):
                raise ValueError('非法 motion_windows；时间、速度和步频必须为正')
    return profile


def empirical_factors(count, interval, rng, windows):
    """Resample paired speed/cadence in contiguous windows, retaining local order."""
    controls = []
    elapsed = 0.0
    block = min(4, len(windows))
    while elapsed < count*interval+max(w[0] for w in windows):
        start = rng.randrange(len(windows)-block+1)
        for duration, speed, cadence in windows[start:start+block]:
            controls.append((elapsed+duration/2, speed, cadence))
            elapsed += duration
    centers = [r[0] for r in controls]
    speeds, cadences = [], []
    for i in range(count):
        t = (i+.5)*interval
        j = bisect.bisect_right(centers, t)
        if j == 0:
            pair = controls[0][1:]
        elif j == len(controls):
            pair = controls[-1][1:]
        else:
            a, b = controls[j-1], controls[j]
            fraction = (t-a[0])/(b[0]-a[0])
            pair = tuple(a[k]+fraction*(b[k]-a[k]) for k in (1, 2))
        speeds.append(pair[0]); cadences.append(pair[1])
    return speeds, cadences


def samples(target_m, pace, cadence, interval, seed, profile):
    """Return cumulative distance/steps and states at fixed observation intervals.

    pace means average movement pace. Recovery means walking, never a stop. Seeded
    output is reproducible; no personal state is inferred from a single session.
    """
    a = profile['assumptions']
    rng = random.Random(seed ^ 0x4D4F54494F4E)
    count = max(2, round(target_m*pace*60/1000/interval))
    moving_duration = count*interval
    windows = profile['reference'].get('motion_windows')
    cadence_factors = None
    if windows:
        weights, cadence_factors = empirical_factors(count, interval, rng, windows)
        mean_cadence_factor = sum(cadence_factors)/len(cadence_factors)
        cadence_factors = [v/mean_cadence_factor for v in cadence_factors]
    else:
        events = [(rng.uniform(.2, .8)*moving_duration,
                   rng.choice((-1, 1))*a['event_amplitude'])
                  for _ in range(int(a['event_count']))]
        phi = math.exp(-interval/a['correlation_s'])
        x = 0.0
        weights = []
        for i in range(count):
            t = (i+.5)*interval
            x = phi*x + rng.gauss(0, a['speed_cv']*math.sqrt(1-phi*phi))
            ramp = 1.0
            for remaining, length in ((t, a['warmup_s']), (moving_duration-t, a['cooldown_s'])):
                if length and remaining < length:
                    ramp *= .65+.35*(.5-.5*math.cos(math.pi*remaining/length))
            event = 0.0
            for center, amplitude in events:
                u = abs(t-center)/(a['event_duration_s']/2)
                if u < 1:
                    event += amplitude*(.5+.5*math.cos(math.pi*u))
            weights.append(max(.25, 1+x+event)*ramp)
    walking_factor = min(w[1] for w in windows) if windows else .5
    walking_cadence = min(w[2] for w in windows) if windows else .75
    rest_at, rest_count = None, 0
    if moving_duration >= 120 and rng.random() < a['rest_probability']:
        rest_at = round(rng.uniform(.35, .7)*count)
        rest_count = round(rng.uniform(a['rest_min_s'], a['rest_max_s'])/interval)
        if rest_count:
            ramp_count = min(max(1, round(10/interval)), rest_at, count-rest_at)
            for j in range(ramp_count):
                factor = walking_factor+(1-walking_factor)*(.5-.5*math.cos(math.pi*(j+.5)/ramp_count))
                weights[rest_at-1-j] *= factor
                weights[rest_at+j] *= factor
    total_weight = sum(weights)
    increments = [target_m*w/total_weight for w in weights]
    states = ['moving']*count
    if rest_count:
        # The historical rest_* options now insert walking recovery, not zeros.
        increments[rest_at:rest_at] = [target_m/moving_duration*walking_factor*interval]*rest_count
        states[rest_at:rest_at] = ['recovery']*rest_count
        if cadence_factors is not None:
            cadence_factors[rest_at:rest_at] = [walking_cadence]*rest_count
        correction = target_m/sum(increments)
        increments = [v*correction for v in increments]
    batch = int(profile['reference']['step_counter_batch'])
    base_velocity = target_m/moving_duration
    mileage = latent_steps = 0.0
    out = [{'time_s': 0, 'distance_m': 0.0, 'steps': 0, 'state': 'start'}]
    for i, (dm, state) in enumerate(zip(increments, states), 1):
        mileage += dm
        if dm > 0:
            velocity = dm/interval
            local_cadence = (cadence*cadence_factors[i-1] if cadence_factors is not None else
                             cadence*(velocity/base_velocity)**a['cadence_speed_exponent'])
            latent_steps += local_cadence*interval/60
        out.append({'time_s': i*interval, 'distance_m': mileage,
                    'steps': math.floor(latent_steps/batch)*batch, 'state': state})
    out[-1]['distance_m'] = target_m
    return out
