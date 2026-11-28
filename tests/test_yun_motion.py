"""Offline checks; standard library only, no account config or network imports."""
import ast
import copy
import json
import math
from pathlib import Path
import tempfile
import types
import unittest

import yun_motion as motion
import yun_route as route


ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT/'examples/profiles/observer_20261102.json'


class MotionTests(unittest.TestCase):
    def setUp(self):
        self.profile = motion.load_profile(str(PROFILE), ROOT)

    def generate(self, seed=123, rest=0):
        profile = copy.deepcopy(self.profile)
        profile['assumptions'].update(rest_probability=rest, rest_min_s=12, rest_max_s=12)
        return route.generate_cfg({
            'coordinate_system': 'GCJ-02',
            'source_json': str(ROOT/'tasks_else/tasklist_suzhou_0.json'),
            'distance_m': 1000, 'seed': seed, 'motion_profile': profile, 'geometry_mode': 'source',
            'pace_offset_pct': 0, 'cadence_offset_pct': 0,
        }, ROOT)

    def test_reproducible_variable_motion_and_totals(self):
        task = self.generate()
        self.assertEqual(task, self.generate())
        self.assertNotEqual(task['data']['pointsList'], self.generate(124)['data']['pointsList'])
        d = task['data']; rows = d['pointsList']
        self.assertAlmostEqual(rows[-1]['runMileage'], 1000, delta=.02)
        self.assertEqual(d['duration'], rows[-1]['runTime'])
        self.assertAlmostEqual(d['recodeCadence'], rows[-1]['runStep']*60/d['duration'])
        self.assertAlmostEqual(d['recodePace'], d['duration']/60, delta=.001)
        self.assertIsNone(task['metadata']['step_m'])
        self.assertGreater(len({p['speed'] for p in rows[1:]}), 10)
        self.assertTrue(all(p['runStep'] % 10 == 0 for p in rows))
        for a, b in zip(rows, rows[1:]):
            self.assertEqual(b['runTime']-a['runTime'], 2)
            self.assertGreaterEqual(b['runMileage'], a['runMileage'])
            self.assertGreaterEqual(b['runStep'], a['runStep'])
            self.assertEqual(b['speed'], route.client_speed(b['runMileage']-a['runMileage'], 2))

    def test_walking_recovery_keeps_moving(self):
        moving, resting = self.generate(), self.generate(rest=1)
        self.assertEqual(resting['metadata']['rest_seconds'], 0)
        self.assertEqual(resting['metadata']['recovery_seconds'], 12)
        self.assertEqual(resting['data']['duration']-moving['data']['duration'], 12)
        rows = resting['data']['pointsList']
        self.assertTrue(all(b['runMileage'] > a['runMileage'] for a, b in zip(rows, rows[1:])))
        self.assertTrue(all(float(p['speed']) > 0 for p in rows[1:]))
        self.assertGreater(rows[-1]['runStep'], 0)

    def test_legacy_config_still_has_constant_rhythm(self):
        cfg = {'source_json': str(ROOT/'tasks_else/tasklist_suzhou_0.json'),
               'coordinate_system': 'GCJ-02', 'distance_m': 1000, 'seed': 123}
        task = route.generate_cfg(cfg, ROOT)
        self.assertNotIn('motion_model', task['metadata'])
        self.assertEqual(len({p['speed'] for p in task['data']['pointsList'][1:]}), 1)

    def test_calibration_only_retains_aggregates(self):
        records = []
        for i in range(3):
            records.extend([
                {'type': 'location', 'elapsed_realtime_ns': i*2_000_000_000,
                 'payload': {'latitude': 33, 'longitude': 116}},
                {'type': 'step_sensor', 'payload': {'value': 100+i*10}},
                {'type': 'db_row', 'payload': {'table': 'RUN_POINT_MODEL', 'fields': {
                    'taskId': 'private-id', 'runTime': i*4, 'runMileage': i*10, 'runStep': i*10}}},
                {'type': 'http_raw', 'payload': {'token': 'private-token'}},
            ])
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/'observer.jsonl'
            p.write_text('\n'.join(json.dumps(r) for r in records))
            profile = motion.calibrate_observer(p)
        text = json.dumps(profile)
        self.assertNotIn('private', text)
        self.assertNotIn('latitude', text)
        self.assertEqual(profile['reference']['location_interval_s'], 2)
        self.assertEqual(profile['reference']['step_counter_batch'], 10)
        self.assertEqual(profile['reference']['cadence_spm'], 150)
        self.assertEqual(profile['reference']['motion_windows'], [[8.0, 1.0, 1.0]])
        self.assertEqual(profile['assumptions']['rest_probability'], 0)

    def test_source_geometry_and_mileage_agree(self):
        task = self.generate()
        rows = task['data']['pointsList']
        points = [tuple(map(float, p['point'].split(','))) for p in rows]
        chord = route.cumulative(points)
        for point, meters in zip(rows, chord):
            self.assertAlmostEqual(point['runMileage'], meters, places=6)
        self.assertAlmostEqual(task['data']['recordMileage']*1000, chord[-1], places=6)
        self.assertAlmostEqual(chord[-1], task['metadata']['target_m'], delta=.02)
        self.assertEqual(task['metadata']['geometry_mode'], 'source')
        source = route.load_points(ROOT/'tasks_else/tasklist_suzhou_0.json')
        forward, _ = route.local_projection(source)
        segments = list(zip(map(forward, source), map(forward, source[1:])))
        def deviation(point):
            x, y = forward(point)
            result = float('inf')
            for (ax, ay), (bx, by) in segments:
                dx, dy = bx-ax, by-ay
                denom = dx*dx+dy*dy
                fraction = min(1, max(0, ((x-ax)*dx+(y-ay)*dy)/denom)) if denom else 0
                result = min(result, math.hypot(x-ax-fraction*dx, y-ay-fraction*dy))
            return result
        self.assertLess(max(map(deviation, points)), .002)

    def test_empirical_windows_keep_speed_and_cadence_paired(self):
        import random
        speed, cadence = motion.empirical_factors(200, 2, random.Random(1),
            [[30, .6, .8], [30, 1, 1], [30, 1.4, 1.2], [30, 1, 1]])
        self.assertTrue(all(abs(c-(.5*v+.5)) < 1e-12 for v, c in zip(speed, cadence)))

    def test_invalid_profile_rejected(self):
        self.profile['assumptions']['rest_probability'] = 2
        with self.assertRaises(ValueError):
            motion.load_profile(self.profile, ROOT)

    def test_direct_distance_range(self):
        path = ROOT/'examples/routes/deform_suzhou.json'
        cfg = json.loads(path.read_text())
        distances = []
        for seed in range(8):
            task = route.generate_cfg(dict(cfg, seed=seed), path.parent)
            distance = task['data']['recordMileage']*1000
            self.assertGreaterEqual(distance, 2020)
            self.assertLessEqual(distance, 2150)
            self.assertAlmostEqual(task['data']['pointsList'][-1]['runMileage'], distance)
            distances.append(distance)
        self.assertEqual(len(set(distances)), 8)
        with self.assertRaisesRegex(ValueError, '不能与 distance_m'):
            route.generate_cfg(dict(cfg, distance_m=2000), path.parent)

    def test_web_plan_uses_same_motion_profile(self):
        # Use temporary send/config paths; no user files or server are touched.
        import web
        with tempfile.TemporaryDirectory() as tmp:
            original = web.SEND_DIR, web.DRILL_FIXTURE, web.CONFIG_PATH
            try:
                web.SEND_DIR = tmp
                web.DRILL_FIXTURE = str(Path(tmp)/'dry.json')
                web.CONFIG_PATH = str(Path(tmp)/'absent.ini')
                preview = web.build_preview({'scheme': ['deform'],
                    'src': ['tasks_else/tasklist_suzhou_0.json'], 'seed': ['123']})
                self.assertNotIn('error', preview)
                cfg = json.loads((Path(tmp)/'route_cfg.json').read_text())
                task = route.generate_cfg(cfg, ROOT)
                self.assertEqual(task['metadata']['motion_model'], 'observer-empirical-v2')
                self.assertEqual(len(preview['send']), len(task['data']['pointsList']))
                self.assertEqual(preview['send_km'], task['data']['recordMileage'])
            finally:
                web.SEND_DIR, web.DRILL_FIXTURE, web.CONFIG_PATH = original

    def test_upload_method_preserves_observed_steps_with_latency(self):
        # Execute the actual method without importing main's external dependencies.
        tree = ast.parse((ROOT/'main.py').read_text(encoding='utf-8'))
        method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                      and n.name == 'do_generated_route')
        namespace = {'copy': copy, 'math': math, 'tqdm': lambda x, **kw: x, 'yun_route': route}
        exec(compile(ast.Module(body=[method], type_ignores=[]), 'main.py', 'exec'), namespace)
        task = self.generate(rest=1); baseline = copy.deepcopy(task)
        clock = [0.0]
        client = types.SimpleNamespace(now=lambda: 1_700_000_000,
            mono=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0]+s))
        run = types.SimpleNamespace(client=client, upload_batch_size=20,
            _face_guard=lambda *a: None, _face_on_mileage=lambda *a: None,
            _cap_point=lambda *a: False,
            split_by_points_map=lambda points: clock.__setitem__(0, clock[0]+3))
        captured = []
        run._update_task_summary = lambda points, elapsed: captured.extend(points)
        namespace['do_generated_route'](run, task)
        self.assertEqual([p['runStep'] for p in captured],
                         [p['runStep'] for p in task['data']['pointsList']])
        self.assertGreater(captured[-1]['runTime'], task['data']['duration'])
        self.assertEqual(task, baseline)


if __name__ == '__main__':
    unittest.main()
