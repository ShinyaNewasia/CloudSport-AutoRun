"""CLI preset parity and immutable WebUI preview/execution, entirely offline."""
import copy
import json
from pathlib import Path
import shutil
import threading
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

import pytest

import main as M
import web as W
import yun_route as R

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def panel(tmp_path, monkeypatch):
    routes = tmp_path/'examples/routes'
    profiles = tmp_path/'examples/profiles'
    sources = tmp_path/'tasks_test'
    for directory in (routes, profiles, sources):
        directory.mkdir(parents=True)
    for i in (0, 1, 3):
        shutil.copyfile(ROOT/f'tasks_else/tasklist_suzhou_{i}.json', sources/f'source_{i}.json')
    shutil.copyfile(ROOT/'examples/profiles/observer_20261102.json', profiles/'motion.json')
    monkeypatch.setattr(W, 'BASE_DIR', str(tmp_path))
    monkeypatch.setattr(W, 'ROUTES_DIR', str(routes))
    monkeypatch.setattr(W, 'SEND_DIR', str(tmp_path/'send'))
    monkeypatch.setattr(W, 'CONFIG_PATH', str(tmp_path/'config.ini'))
    saved_plan = copy.deepcopy(W.PLAN)
    yield tmp_path
    W.PLAN.clear()
    W.PLAN.update(saved_plan)


def write_config(panel, name='preset.json', **updates):
    cfg = dict(source_json='../../tasks_test/source_3.json', coordinate_system='GCJ-02',
               distance_m=2000, seed=123, sample_seconds=3, pace_offset_pct=.02,
               cadence_offset_pct=.04, length_offset_pct=.02)
    cfg.update(updates)
    path = panel/'examples/routes'/name
    path.write_text(json.dumps(cfg), encoding='utf-8')
    return path, cfg


def preview(name='preset.json', **params):
    return W.build_preview({k: [str(v)] for k, v in dict(scheme='config', config=name, **params).items()})


def frozen_config(panel, result):
    path = panel/result['command']['argv'][2]
    return path, json.loads(path.read_text())


def test_cli_menu_and_web_share_exact_catalog(panel, monkeypatch):
    for name in ('z.json', 'a.json', 'dry_home.json', 'notDRY.json', 'route.geojson', 'upper.JSON'):
        (panel/'examples/routes'/name).write_text('{}')
    unused = panel/'examples/routes/_unused'
    unused.mkdir()
    (unused/'hidden.json').write_text('{}')
    (panel/'examples/routes/directory.json').mkdir()
    assert W.list_route_configs() == ['a.json', 'z.json']
    seen = []
    monkeypatch.setattr(M, 'project_resource', lambda path: str(panel/path))
    monkeypatch.setattr(R, 'generate', lambda path: seen.append(Path(path).name) or {'data': {'pointsList': []}})
    printed = []
    M.choose_synthesized_task(input_fn=lambda _: '2', print_fn=printed.append)
    assert seen == ['z.json']
    assert any('[1] a.json' in text for text in printed)
    assert not any('hidden.json' in text or 'dry_home.json' in text for text in printed)


@pytest.mark.parametrize('kind', ['deform_2km', 'source_pool_motion', 'range_polygon', 'clamp'])
def test_full_preset_matches_cli_and_frozen_execution(panel, kind):
    updates = {}
    if kind == 'source_pool_motion':
        updates.update(geometry_mode='source', source_json='../../tasks_test/ignored_missing.json',
                       source_pool=['../../tasks_test/source_0.json', '../../tasks_test/source_1.json'],
                       motion_profile='../profiles/motion.json')
    if kind == 'range_polygon':
        polygon = {'type': 'Polygon', 'coordinates': [[[100, 20], [130, 20], [130, 50], [100, 50], [100, 20]]]}
        (panel/'examples/routes/boundary.geojson').write_text(json.dumps(polygon))
        updates.update(distance_m=None, distance_range_m=[1900, 2000], allowed_polygon_geojson='boundary.geojson',
                       deform_profile={'lane_sigma_m': 2.3, 'jump_sigma_m': 1.2})
    if kind == 'clamp':
        points, _ = R.load_source(panel/'tasks_test/source_3.json')
        center = ','.join(str(sum(p[i] for p in points)/len(points)) for i in range(2))
        updates.update(distance_m=500, clamp_center=center, clamp_straight=84,
                       clamp_radius_min=37.5, clamp_radius_max=45.5)
    path, original = write_config(panel, **updates)
    cli = R.generate(path)
    result = preview(interval=5, min=9000, max=9999, src='unrelated')
    assert 'error' not in result, result
    cfg_path, frozen = frozen_config(panel, result)
    assert R.generate(cfg_path)['data'] == cli['data']
    assert json.loads(Path(result['command']['route_file']).read_text())['data'] == cli['data']
    assert result['send'] == [list(map(float, p['point'].split(','))) for p in cli['data']['pointsList']]
    selected = result['selection']
    assert selected['config_name'] == 'preset.json'
    assert selected['seed'] == str(original['seed'])
    assert selected['effective_seed'] == str(cli['metadata']['seed'])
    assert selected['sample_seconds'] == 3
    assert selected['geometry_mode'] == original.get('geometry_mode', 'deform')
    assert 'source_pool' not in frozen
    assert frozen['pace_offset_pct'] == .02 and frozen['cadence_offset_pct'] == .04
    selected_source = panel/selected['source']
    points, _ = R.load_source(selected_source)
    assert result['ref'] == [list(p) for p in points]
    assert selected['source'] in result['command']['detail']
    assert 'preset.json' in result['send_name']
    assert str(panel) not in result['command']['detail']
    before = R.generate(cfg_path)['data']
    # Execution reads its own selected source/profile/polygon/config snapshot.
    selected_source.write_text('{}')
    path.write_text('{}')
    for key in ('motion_profile', 'allowed_polygon_geojson'):
        value = original.get(key)
        if value:
            (path.parent/value).write_text('{}')
    assert R.generate(cfg_path)['data'] == before


def test_pool_reference_uses_chosen_path_despite_matching_basenames(panel):
    other = panel/'other'
    other.mkdir()
    shutil.copyfile(panel/'tasks_test/source_0.json', other/'source_3.json')
    write_config(panel, distance_m=1000, geometry_mode='source',
                 source_pool=['../../other/source_3.json'])
    result = preview()
    assert result['selection']['source'] == 'other/source_3.json'
    points, _ = R.load_source(other/'source_3.json')
    ignored_points, _ = R.load_source(panel/'tasks_test/source_3.json')
    assert result['ref'] == [list(p) for p in points]
    assert result['ref'] != [list(p) for p in ignored_points]


def test_auto_seed_materialized_once_and_refresh_randomizes(panel, monkeypatch):
    _, original = write_config(panel, seed='auto', geometry_mode='source',
                               source_pool=['../../tasks_test/source_0.json', '../../tasks_test/source_1.json'])
    seeds = iter([2**63-1, 42])
    calls = []
    def random_seed(bits):
        calls.append(bits)
        return next(seeds)
    monkeypatch.setattr(R.secrets, 'randbits', random_seed)
    first, second = preview(), preview()
    assert calls == [63, 63]
    assert first['selection']['seed'] == '9223372036854775807'
    assert second['selection']['seed'] == '42'
    path, frozen = frozen_config(panel, first)
    assert isinstance(frozen['seed'], int) and frozen['seed'] == 2**63-1
    assert R.materialize_config(frozen, panel) == frozen
    expected = R.generate_cfg(dict(original, seed=2**63-1), panel/'examples/routes')
    assert R.generate(path)['data'] == expected['data']
    assert calls == [63, 63]


def test_retry_seed_is_not_reused_as_base_or_pool_selector(panel):
    # These source lengths/window require a later attempt for this fixed base seed.
    path, cfg = write_config(panel, distance_m=None, geometry_mode='deform', length_offset_pct=.1,
                             source_pool=['../../tasks_test/source_0.json', '../../tasks_test/source_1.json'])
    prepared = R.materialize_config(cfg, path.parent)
    _, metrics = R.load_source(prepared['source_json'])
    cfg['min_distance_m'] = metrics['length_m']*.9772
    cfg['max_distance_m'] = metrics['length_m']*.9774
    path.write_text(json.dumps(cfg))
    expected = R.generate(path)
    assert expected['metadata']['attempt'] == 2
    result = preview()
    assert 'error' not in result, result
    assert result['selection']['seed'] == '123'
    assert result['selection']['effective_seed'] == '1000126'
    cfg_path, frozen = frozen_config(panel, result)
    assert frozen['seed'] == 123
    assert Path(prepared['source_json']).name == Path(result['selection']['source']).name
    assert R.generate(cfg_path)['data'] == expected['data']


def test_optional_seed_override_and_preset_default(panel):
    path, cfg = write_config(panel, seed=999)
    assert preview()['selection']['seed'] == '999'
    assert preview(seed='')['selection']['seed'] == '999'
    result = preview(seed=str(2**63-1))
    cfg_path, frozen = frozen_config(panel, result)
    assert frozen['seed'] == 2**63-1
    assert R.generate(cfg_path)['data'] == R.generate_cfg(dict(cfg, seed=2**63-1), path.parent)['data']
    del cfg['seed']
    path.write_text(json.dumps(cfg))
    assert preview()['selection']['seed'] == '31337'


@pytest.mark.parametrize('params', [dict(config='../preset.json'), dict(config='_unused/preset.json'),
                                   dict(config='missing.json'), dict(seed='auto'), dict(seed='-1'),
                                   dict(seed='1.5'), dict(seed='9223372036854775808'), dict(seed='１２')])
def test_invalid_selection_or_seed_is_actionable(panel, params):
    write_config(panel)
    result = W.build_preview({k: [v] for k, v in dict({'scheme': 'config', 'config': 'preset.json'}, **params).items()})
    assert result.get('error')


@pytest.mark.parametrize('bad', ['{broken', '[]', '{"coordinate_system":"GCJ-02","source_json":"missing.json"}',
                                '{"coordinate_system":"GCJ-02","source_json":"missing.json","unknown":1}'])
def test_invalid_config_does_not_fallback(panel, bad):
    write_config(panel)
    (panel/'examples/routes/bad.json').write_text(bad)
    result = preview('bad.json')
    assert result.get('error') and 'bad.json' in result['error']


def test_http_meta_and_failed_config_preview_invalidate_plan(panel):
    write_config(panel)
    server = W.ThreadingHTTPServer(('127.0.0.1', 0), W.H)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    def get(path, **query):
        try:
            with urlopen(f'http://127.0.0.1:{server.server_port}{path}?{urlencode(query)}') as response:
                return response.status, json.load(response)
        except HTTPError as response:
            return response.code, json.load(response)
    try:
        assert get('/api/meta')[1]['route_configs'] == ['preset.json']
        status, result = get('/api/routes', scheme='config', config='preset.json')
        assert status == 200 and W.PLAN['id'] == result['plan_id']
        status, error = get('/api/routes', scheme='config', config='../preset.json')
        assert status == 400 and error['error']
        assert W.PLAN['argv'] is None and not W.PLAN['id']
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
