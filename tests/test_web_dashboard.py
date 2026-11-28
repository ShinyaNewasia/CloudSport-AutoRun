"""Read-only dashboard state and execution-route snapshot regressions."""
import configparser
import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.parse import quote
from urllib.request import urlopen
from urllib.error import HTTPError
import threading

import pytest
import web as W
from web_accounts import AccountWorkflows
from web_dashboard import DashboardService, process_progress, route_snapshot

ROOT = Path(W.BASE_DIR)


@pytest.fixture
def dashboard(tmp_path, monkeypatch):
    saved_run, saved_login, saved_plan = dict(W.RUN), dict(W.LOGIN), dict(W.PLAN)
    monkeypatch.setattr(W, 'BASE_DIR', str(tmp_path))
    monkeypatch.setattr(W, 'CONFIG_PATH', str(tmp_path/'config.ini'))
    monkeypatch.setattr(W, 'ACC_FILE', str(tmp_path/'accounts.json'))
    monkeypatch.setattr(W, 'SEND_DIR', str(tmp_path/'send'))
    people = [dict(username=user, name=user.title(), password=user+'-secret-password',
                   token=user+'-secret-token', device_id=user+'-device', device_name=user+'Phone',
                   sys_edition='14',sys_version='14') for user in ['alice','bob']]
    cp=configparser.ConfigParser(interpolation=None)
    cp['Yun']={'school_name':'QA','school_host':'https://school.invalid','privatekey':'private-secret',
               'cipherkey':'cipher-secret','md5key':'md5-secret'}
    cp['Run']={'keep':'yes'}
    W.account_store.write_account_conf(cp,people[0])
    with open(W.CONFIG_PATH,'w') as f:cp.write(f)
    W._save_store({'accounts':people,'current':'alice'})
    tasks=tmp_path/'tasks_test';tasks.mkdir()
    for i in range(3):
        data={'recordMileage':2+i*.1,'duration':600+i,'pointsList':[
            {'point':f'116.{i},33.1','runMileage':0,'runTime':0},
            {'point':f'116.{i+1},33.2','runMileage':2000+i*100,'runTime':600+i}]}
        (tasks/f'task_{i}.json').write_text(json.dumps({'data':data}))
    W.RUN.clear();W.RUN.update(proc=None,buf=[],base=0,lock=W.STATE_LOCK,run_id='',state='idle',
                               returncode=None,started_at=None,finished_at=None,dry_run=True,secrets=[],stop_requested=False)
    W.LOGIN.update(running=False,account_id='',message='',error='')
    W._set_plan({})
    workflows=AccountWorkflows(W);monkeypatch.setattr(W,'WORKFLOWS',workflows)
    service=DashboardService(W);monkeypatch.setattr(W,'DASHBOARD',service)
    launches=[];real_popen=subprocess.Popen
    def fake_launch(cmd,**kwargs):
        launches.append(cmd)
        return real_popen([sys.executable,'-u','-c',"import time;print('QA execution',flush=True);time.sleep(.12)"],**kwargs)
    monkeypatch.setattr(W.subprocess,'Popen',fake_launch)
    before=Path(W.ACC_FILE).read_bytes(),Path(W.CONFIG_PATH).read_bytes()
    yield dict(service=service,workflows=workflows,root=tmp_path,people=people,launches=launches,before=before)
    if W.RUN.get('proc') is not None:
        W.RUN['proc'].wait(timeout=3)
        until=time.monotonic()+2
        while W.RUN['state']=='running' and time.monotonic()<until:time.sleep(.01)
    workflows.shutdown()
    W.RUN.clear();W.RUN.update(saved_run);W.LOGIN.clear();W.LOGIN.update(saved_login);W.PLAN.clear();W.PLAN.update(saved_plan)


def launch_single(f, task='task_0.json'):
    plan=W._plan_base('tasks_test',task);W._set_plan(plan)
    W.run_main(plan['argv']+plan['dry'],plan_id=plan['id'])
    return plan


def test_idle_dashboard_has_saved_sessions_but_no_running_preview(dashboard, monkeypatch):
    f=dashboard
    W._set_plan(W._plan_base('tasks_test','task_0.json'))
    monkeypatch.setattr(W.Login,'main',lambda *a,**kw:pytest.fail('dashboard must not log in'))
    monkeypatch.setattr(W.YunClient,'post_json',lambda *a,**kw:pytest.fail('dashboard must not query service'))
    data=f['service'].snapshot()
    assert data['accounts']['total']==data['accounts']['saved_sessions']==2
    assert data['accounts']['current']['username']=='alice'
    assert data['routes']==[] and data['activity']==[]
    assert not data['single']['running'] and not data['batch']['running']
    assert data['single']['progress']['percent'] is None
    assert (Path(W.ACC_FILE).read_bytes(),Path(W.CONFIG_PATH).read_bytes())==f['before']


def test_single_execution_uses_task_and_identity_snapshot_not_new_preview(dashboard):
    f=dashboard;launch_single(f)
    before=f['service'].snapshot();route_id=before['single']['route_id']
    points=f['service'].route(route_id)['points']
    W._set_plan(W._plan_base('tasks_test','task_1.json'))
    (f['root']/'tasks_test/task_0.json').write_text('{}')
    cp=W._read_config();W.account_store.write_account_conf(cp,f['people'][1]);W._write_config(cp)
    after=f['service'].snapshot()
    assert after['accounts']['current']['username']=='bob'
    assert after['single']['account']['username']=='alice'
    assert after['routes'][0]['account']['username']=='alice'
    assert f['service'].route(route_id)['points']==points
    assert after['routes'][0]['distance_km']==2 and after['routes'][0]['duration_s']==600
    assert after['routes'][0]['source']=='tasks_test/task_0.json'
    assert 'points' not in after['routes'][0]
    # API callers cannot mutate an execution's stored geometry.
    data=f['service'].route(route_id);data['points'][0][0]=0
    assert f['service'].route(route_id)['points']==points


def test_finished_run_stays_available_as_recent_route(dashboard):
    f=dashboard;launch_single(f)
    W.RUN['proc'].wait(timeout=3)
    deadline=time.monotonic()+2
    while W.RUN['state']=='running' and time.monotonic()<deadline:time.sleep(.01)
    data=f['service'].snapshot()
    assert data['single']['state']=='succeeded' and not data['single']['running']
    assert data['single']['progress']=={'completed':None,'total':None,'percent':100,'phase':'complete'}
    assert data['routes'][0]['state']=='succeeded' and data['activity'][0]['target']=='p3'
    assert len(f['service'].route(data['single']['route_id'])['points'])==2


def test_process_progress_uses_explicit_markers_and_never_fabricates_completion():
    assert process_progress('', 'running')['percent'] is None
    assert process_progress('[progress] current=5 total=10\n', 'running') == {
        'completed':5,'total':10,'percent':50,'phase':'traversal'}
    assert process_progress('[progress] current=10 total=10\n', 'running')['percent']==99
    assert process_progress('[progress] current=10 total=10\n', 'running')['phase']=='finishing'
    assert process_progress('[progress] current=10 total=10\n', 'succeeded')=={
        'completed':10,'total':10,'percent':100,'phase':'complete'}
    for state in ('failed','stopped','timed_out','cancelled'):
        progress=process_progress('[progress] current=5 total=10\n',state)
        assert progress['percent']==50 and progress['phase']==state


def test_superseded_run_ids_cannot_read_arbitrary_files(dashboard):
    f=dashboard;launch_single(f)
    old=f['service'].snapshot()['single']['route_id']
    W.RUN['run_id']='new-run'
    for key in [old,'../../config.ini','single:unknown','']:
        with pytest.raises(W.PanelError) as exc:f['service'].route(key)
        assert exc.value.status==404


def test_unknown_fake_plan_routes_do_not_break_existing_run_api(dashboard):
    f=dashboard;W._set_plan({'id':'fake','argv':['-a']})
    W.run_main(['-a'],plan_id='fake')
    data=f['service'].snapshot()
    assert data['single']['run_id'] and not data['routes'][0]['route_available']
    with pytest.raises(W.PanelError):f['service'].route(data['single']['route_id'])


def test_batch_admission_routes_have_independent_accounts_and_sort_active_first(dashboard):
    f=dashboard;service=f['workflows'];ids=[W._account_id(a) for a in f['people']]
    plan=service.batch_preview(dict(ids=ids,campus='tasks_test',concurrency=1,stagger=60,timeout=3,dry_run=True))
    assert not f['service'].snapshot()['routes']
    service.batch_start({'plan_id':plan['plan_id'],'dry_run':True})
    deadline=time.monotonic()+2
    while service.batch_status()['jobs'][0]['state']=='queued' and time.monotonic()<deadline:time.sleep(.01)
    data=f['service'].snapshot()
    assert len(data['routes'])==2 and data['routes'][0]['state']=='running'
    assert data['routes'][1]['state']=='queued'
    assert {r['account']['username'] for r in data['routes']}=={'alice','bob'}
    geometry={r['id']:f['service'].route(r['id']) for r in data['routes']}
    assert len({r['source'] for r in data['routes']})==2
    with W.STATE_LOCK:
        service._batch['jobs'][0]['_log']='[progress] current=5 total=10\n'
        progress_data=f['service'].snapshot()['batch']['jobs']
        assert progress_data[0]['progress']['percent']==50
        assert progress_data[1]['progress']['percent'] is None
    for path in (f['root']/'tasks_test').glob('*.json'):path.write_text('{}')
    assert all(f['service'].route(key)==value for key,value in geometry.items())
    service.batch_stop();service.shutdown()
    assert all(row['target']=='p5' for row in f['service'].snapshot()['activity'])
    assert (Path(W.ACC_FILE).read_bytes(),Path(W.CONFIG_PATH).read_bytes())==f['before']


def test_single_and_batch_route_lookup_never_mix(dashboard):
    f=dashboard;launch_single(f);W.RUN['proc'].wait(timeout=3)
    deadline=time.monotonic()+2
    while W.RUN['state']=='running' and time.monotonic()<deadline:time.sleep(.01)
    single_id=f['service'].snapshot()['single']['route_id']
    workflows=f['workflows'];plan=workflows.batch_preview(dict(ids=[W._account_id(f['people'][1])],campus='tasks_test',concurrency=1,stagger=0,timeout=3,dry_run=True))
    workflows.batch_start({'plan_id':plan['plan_id'],'dry_run':True})
    entries=f['service'].snapshot()['routes']
    assert len(entries)==2
    assert any(e['id']==single_id and e['account']['username']=='alice' for e in entries)
    assert any(e['kind']=='batch' and e['account']['username']=='bob' for e in entries)


def test_deform_inputs_and_execution_geometry_are_frozen(dashboard):
    f=dashboard;source=f['root']/'source.json';profile=f['root']/'profile.json'
    shutil.copyfile(ROOT/'tasks_else/tasklist_suzhou_0.json',source)
    shutil.copyfile(ROOT/'examples/profiles/observer_20261102.json',profile)
    cfg={'source_json':str(source),'coordinate_system':'GCJ-02','seed':123,'motion_profile':str(profile),'geometry_mode':'source'}
    task=W.yun_route.generate_cfg(cfg,f['root'])
    plan=W._plan_deform(cfg,task);W._set_plan(plan)
    source.write_text('{}');profile.write_text('{}')
    generated=W.yun_route.generate(Path(f['root']/plan['argv'][2]))
    assert generated['data']==task['data']
    W.run_main(plan['argv']+plan['dry'],plan_id=plan['id'])
    route=f['service'].route(f['service'].snapshot()['single']['route_id'])
    assert route['scheme']=='deform'
    assert route['points']==[[float(v) for v in r['point'].split(',')] for r in task['data']['pointsList']]
    assert route['distance_km']==task['data']['recordMileage']


def test_snapshot_masks_logs_and_freeform_operation_messages(dashboard):
    f=dashboard;launch_single(f)
    W.RUN['buf']=['alice-secret-token bob-secret-password private-secret cipher-secret']
    W.LOGIN.update(message='alice-secret-token',error='bob-secret-password')
    f['workflows']._refresh['message']='private-secret'
    data=json.dumps(f['service'].snapshot())
    for secret in ['alice-secret-token','bob-secret-password','private-secret','cipher-secret']:
        assert secret not in data
    for key in ['"password"','"token"','"_account"','"_config"','"argv"','"config_path"']:
        assert key not in data


def test_overview_log_excerpt_omits_internal_command_and_config_path(dashboard):
    f=dashboard;launch_single(f)
    with W.STATE_LOCK:
        W.RUN['buf']=['$ /python main.py -f /private/snapshot/config.ini\n','QA task running\n']
        data=f['service'].snapshot()
    assert data['single']['log_tail']=='QA task running'
    assert '/private/snapshot' not in json.dumps(data)


def test_manually_configured_account_is_visible_without_saved_row(dashboard):
    f=dashboard;W._save_store({'accounts':[],'current':''})
    data=f['service'].snapshot()
    assert data['accounts']['total']==0 and data['accounts']['current']['username']=='alice'
    assert data['accounts']['current']['has_token']


def test_current_and_execution_profiles_use_effective_config_not_stale_store(dashboard):
    f=dashboard
    cp=W._read_config();cp['User'].update(device_name='Configured Phone',sys_edition='16',token='')
    W._write_config(cp)
    current=f['service'].snapshot()['accounts']['current']
    assert current['name']=='Alice' and current['device_name']=='Configured Phone'
    assert current['sys_edition']=='16' and not current['has_token']
    launch_single(f)
    execution=f['service'].snapshot()['single']['account']
    assert execution==current
    assert W._load_store()['accounts'][0]['device_name']=='alicePhone'


def test_route_projection_skips_invalid_coordinates_and_handles_corrupt_files(dashboard):
    f=dashboard
    projected=route_snapshot({'data':{'pointsList':[{'point':'nan,33'},{'point':'181,0'},{'point':None},{'point':'116,33'}], 'duration':'bad'}},'table')
    assert projected['points']==[[116,33]] and projected['duration_s'] is None
    plan=W._plan_base('tasks_test','task_0.json');Path(plan['route_file']).write_text('broken json');W._set_plan(plan)
    W.run_main(plan['argv']+plan['dry'],plan_id=plan['id'])
    assert not f['service'].snapshot()['routes'][0]['route_available']


def test_dashboard_http_get_routes_are_read_only_and_validate_ids(dashboard):
    f=dashboard;launch_single(f)
    server=W.ThreadingHTTPServer(('127.0.0.1',0),W.H)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    base='http://127.0.0.1:'+str(server.server_port)
    try:
        with urlopen(base+'/api/dashboard') as response:data=json.load(response)
        with urlopen(base+'/api/dashboard/route?id='+quote(data['single']['route_id'])) as response:route=json.load(response)
        assert route['points_count']==2
        with pytest.raises(HTTPError) as error:urlopen(base+'/api/dashboard/route?id=../../config.ini')
        assert error.value.code==404
        assert (Path(W.ACC_FILE).read_bytes(),Path(W.CONFIG_PATH).read_bytes())==f['before']
    finally:server.shutdown();server.server_close();thread.join(timeout=2)
