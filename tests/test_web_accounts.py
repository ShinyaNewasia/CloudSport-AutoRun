"""Offline account-management and batch regressions; all writes are temporary."""
import configparser
import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import types

import pytest

import accounts
import web as W
from web_accounts import AccountWorkflows

APP_ROOT = Path(__file__).resolve().parents[1]


def conf(path):
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(path, encoding='utf-8')
    return cp


def wait_until(fn, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if fn():
            return
        time.sleep(.01)
    pytest.fail('background operation did not complete')


@pytest.fixture
def workflow(tmp_path, monkeypatch):
    monkeypatch.setattr(W, 'CONFIG_PATH', str(tmp_path/'config.ini'))
    monkeypatch.setattr(W, 'ACC_FILE', str(tmp_path/'accounts.json'))
    monkeypatch.setattr(W, 'SEND_DIR', str(tmp_path/'send'))
    monkeypatch.setattr(W, 'BASE_DIR', str(tmp_path))
    monkeypatch.setattr(W, 'FAILURE_MARKERS', ('[业务拒绝]', '[人脸停止]', '[停止]', '[失败]', '跑步失败了'), raising=False)
    first = dict(username='alice', password='alice-secret-password', token='alice-secret-token',
                 device_id='alice-device', device_name='AlicePhone', sys_edition='16',
                 sys_version='16', uuid='alice-uuid')
    second = dict(username='bob', password='bob-secret-password', token='bob-secret-token',
                  device_id='bob-device', device_name='BobPhone', sys_edition='13', sys_version='13')
    cp=configparser.ConfigParser(interpolation=None)
    cp['Yun']={'school_host':'https://school.invalid','school_name':'Test School','school_id':'100',
               'privatekey':'','publickey':'','md5key':'fake-md5-secret','cipherkey':'fake-cipher-secret'}
    cp['Run']={'preserve':'yes'}
    accounts.write_account_conf(cp,first)
    with open(W.CONFIG_PATH,'w') as f:cp.write(f)
    W._save_store({'accounts':[first,second],'current':'alice'})
    task_dir=tmp_path/'tasks_test';task_dir.mkdir()
    for i in range(3):(task_dir/f'tasklist_{i}.json').write_text(json.dumps({'data':{'pointsList':[{'point':f'{i},0'}]}}))
    (tmp_path/'main.py').write_text("print('offline job completed', flush=True)\n")
    service=AccountWorkflows(W)
    monkeypatch.setattr(W,'WORKFLOWS',service,raising=False)
    def require_idle():
        if W.RUN['state']=='running' or W.LOGIN['running'] or service.is_busy():
            raise W.PanelError('busy',409)
    monkeypatch.setattr(W,'_require_idle',require_idle)
    original_run,original_login=copy.copy(W.RUN),copy.copy(W.LOGIN)
    W.RUN['state']='idle';W.LOGIN['running']=False
    yield types.SimpleNamespace(service=service,root=tmp_path,first=first,second=second,
                                ids=[W._account_id(first),W._account_id(second)])
    service.shutdown()
    if service._refresh_thread is not None:service._refresh_thread.join(timeout=2)
    W.RUN.clear();W.RUN.update(original_run);W.LOGIN.clear();W.LOGIN.update(original_login)


def plan(f, **overrides):
    payload=dict(ids=f.ids,campus='tasks_test',concurrency=2,stagger=0,timeout=3,dry_run=True)
    payload.update(overrides)
    return f.service.batch_preview(payload)


def finish(f):
    wait_until(lambda:not f.service.batch_status()['running'])
    return f.service.batch_status()


def test_edit_name_preserves_session_and_other_account(workflow):
    f=workflow;before=Path(W.CONFIG_PATH).read_bytes()
    f.service.edit({'id':f.ids[0],'name':'Alice revised','password':W.KEEP})
    saved=W._load_store()['accounts']
    assert saved[0]['name']=='Alice revised'
    assert saved[0]['token']==f.first['token'] and saved[0]['password']==f.first['password']
    assert saved[1]==f.second and Path(W.CONFIG_PATH).read_bytes()==before
    assert not W.PLAN['argv']


def test_edit_current_device_clears_session_and_updates_config(workflow):
    f=workflow
    f.service.edit({'id':f.ids[0],'device_name':'New Phone','sys_edition':'14','password':'new-local-password'})
    saved=W._load_store()['accounts'];cp=conf(W.CONFIG_PATH)
    assert saved[0]['token']==cp['User']['token']==''
    assert saved[0]['uuid']=='' and saved[0]['sys_version']=='14'
    assert cp['Login']['password']=='new-local-password'
    assert saved[1]==f.second and cp['Run']['preserve']=='yes'
    with pytest.raises(W.PanelError):f.service.edit({'id':f.ids[0],'username':'someone-else'})


def test_edit_noncurrent_account_does_not_activate_it(workflow):
    f=workflow;before=Path(W.CONFIG_PATH).read_bytes()
    f.service.edit({'id':f.ids[1],'password':'updated-bob-password'})
    assert Path(W.CONFIG_PATH).read_bytes()==before
    assert W._load_store()['current']=='alice'


def test_refresh_uses_each_own_identity_without_login_or_config_write(workflow,monkeypatch):
    f=workflow;before=Path(W.CONFIG_PATH).read_bytes();seen=[]
    class Client:
        def __init__(self,profile,**kw):self.profile=profile
        def post_json(self,path,*a,**kw):
            seen.append((self.profile.token,self.profile.device_id,path))
            user='alice' if self.profile.token==f.first['token'] else 'bob'
            return {'code':200,'data':{'userName':user,'realName':user.title(),'className':'Class A'}}
    monkeypatch.setattr('web_accounts.YunClient',Client)
    monkeypatch.setattr(W.Login,'main',lambda *a,**k:pytest.fail('refresh must never log in'))
    f.service.refresh({'ids':f.ids});wait_until(lambda:not f.service.refresh_status()['running'])
    results=f.service.refresh_status()['results']
    assert all(r['ok'] for r in results)
    assert {(r[0],r[1]) for r in seen}=={(f.first['token'],f.first['device_id']),(f.second['token'],f.second['device_id'])}
    assert Path(W.CONFIG_PATH).read_bytes()==before
    assert W._load_store()['accounts'][1]['name']=='Bob'
    assert 'secret-token' not in json.dumps(f.service.refresh_status())


def test_refresh_partial_failure_and_wrong_user_do_not_replace_credentials(workflow,monkeypatch):
    f=workflow;before=Path(W.ACC_FILE).read_bytes()
    class Client:
        def __init__(self,profile,**kw):self.profile=profile
        def post_json(self,*a,**kw):
            if self.profile.token==f.first['token']:
                from yun_http import BusinessException
                raise BusinessException(401,'secret echoed alice-secret-token')
            return {'code':200,'data':{'userName':'wrong-user','realName':'Wrong'}}
    monkeypatch.setattr('web_accounts.YunClient',Client)
    f.service.refresh({'ids':f.ids});wait_until(lambda:not f.service.refresh_status()['running'])
    results=f.service.refresh_status()['results']
    assert not any(r['ok'] for r in results)
    assert '登录' in results[0]['message'] and '不匹配' in results[1]['message']
    assert Path(W.ACC_FILE).read_bytes()==before
    assert f.first['token'] not in json.dumps(results)


def test_refresh_does_not_overwrite_session_changed_during_query(workflow,monkeypatch):
    f=workflow
    class Client:
        def __init__(self,*a,**k):pass
        def post_json(self,*a,**k):
            with W.STATE_LOCK:
                store=W._load_store();store['accounts'][0]['token']='new-outside-token';W._save_store(store)
            return {'code':200,'data':{'userName':'alice','realName':'Stale Name'}}
    monkeypatch.setattr('web_accounts.YunClient',Client)
    f.service.refresh({'ids':[f.ids[0]]});wait_until(lambda:not f.service.refresh_status()['running'])
    a=W._load_store()['accounts'][0]
    assert a['token']=='new-outside-token' and a.get('name')!='Stale Name'
    assert not f.service.refresh_status()['results'][0]['ok']


def test_preview_has_unique_task_and_credential_snapshots_without_live_writes(workflow):
    f=workflow;before=Path(W.CONFIG_PATH).read_bytes(),Path(W.ACC_FILE).read_bytes()
    result=plan(f);jobs=f.service._plan['jobs']
    assert len({j['task'] for j in result['jobs']})==2
    for j,account in zip(jobs,[f.first,f.second]):
        cp=conf(j['_config'])
        assert cp['User']['token']==account['token'] and cp['User']['device_id']==account['device_id']
        assert cp['Login']['username']==account['username']
        assert '--dry-run' in j['_args'] and '--dry-home' in j['_args']
        assert 'alice' not in Path(j['_config']).parent.name
    assert (Path(W.CONFIG_PATH).read_bytes(),Path(W.ACC_FILE).read_bytes())==before
    assert 'secret' not in json.dumps(result)
    old=[Path(j['_config']).read_bytes() for j in jobs]
    plan(f)
    assert [Path(j['_config']).read_bytes() for j in jobs]==old


@pytest.mark.parametrize('updates',[{'concurrency':0},{'concurrency':True},{'timeout':0},{'stagger':-1},{'dry_run':'false'},{'campus':'../outside'}])
def test_preview_rejects_invalid_settings(workflow,updates):
    with pytest.raises(W.PanelError):plan(workflow,**updates)


def test_preview_rejects_duplicate_users_shared_device_and_insufficient_tracks(workflow):
    f=workflow;store=W._load_store();store['accounts'][1]['device_id']=f.first['device_id'];W._save_store(store)
    ids=[W._account_id(a) for a in store['accounts']]
    with pytest.raises(W.PanelError,match='相同'):plan(f,ids=ids)
    assert plan(f,ids=ids,allow_shared_device=True)['plan_id']
    store['accounts'][1].update(username='alice',device_id='second-device');W._save_store(store)
    with pytest.raises(W.PanelError,match='同一学号'):plan(f,ids=[W._account_id(a) for a in store['accounts']])
    W._save_store({'accounts':[f.first,f.second],'current':'alice'})
    for p in list((f.root/'tasks_test').glob('*.json'))[1:]:p.unlink()
    with pytest.raises(W.PanelError,match='轨迹数量不足'):plan(f)


@pytest.mark.parametrize('change',['config','session','mode','planid'])
def test_start_rejects_stale_plan_before_launch(workflow,monkeypatch,change):
    f=workflow;result=plan(f);request={'plan_id':result['plan_id'],'dry_run':True}
    if change=='config':Path(W.CONFIG_PATH).write_text(Path(W.CONFIG_PATH).read_text()+'\n# outside edit\n')
    elif change=='session':
        store=W._load_store();store['accounts'][0]['token']='changed-token';W._save_store(store)
    elif change=='mode':request['dry_run']=False
    else:request['plan_id']='wrong'
    monkeypatch.setattr('web_accounts.subprocess.Popen',lambda *a,**k:pytest.fail('stale plan must not launch'))
    with pytest.raises(W.PanelError) as exc:f.service.batch_start(request)
    assert exc.value.status==409


def test_real_batch_requires_explicit_login_when_token_missing(workflow):
    f=workflow;store=W._load_store();store['accounts'][1]['token']='';W._save_store(store)
    with pytest.raises(W.PanelError,match='登录'):plan(f,dry_run=False)
    assert plan(f,dry_run=True)['plan_id']


def test_offline_batch_runs_in_parallel_and_redacts_logs_without_live_writes(workflow):
    f=workflow;before=Path(W.CONFIG_PATH).read_bytes(),Path(W.ACC_FILE).read_bytes()
    (f.root/'main.py').write_text("import configparser,sys,time\nc=configparser.ConfigParser();c.read(sys.argv[sys.argv.index('-f')+1]);print(c['User']['token'],flush=True);time.sleep(.3)\n")
    result=plan(f);f.service.batch_start({'plan_id':result['plan_id'],'dry_run':True})
    status=finish(f)
    assert status['state']=='succeeded' and status['summary']['succeeded']==2
    assert abs(status['jobs'][0]['started_at']-status['jobs'][1]['started_at'])<.2
    for job in status['jobs']:
        out=f.service.batch_log(job['id'],batch_id=status['batch_id'])
        assert 'secret-token' not in out['text'] and '***' in out['text']
        assert f.service.batch_log(job['id'],out['offset'],status['batch_id'])['text']==''
    assert (Path(W.CONFIG_PATH).read_bytes(),Path(W.ACC_FILE).read_bytes())==before


def test_stagger_and_concurrency_are_honored(workflow):
    f=workflow;(f.root/'main.py').write_text('import time;time.sleep(.2)\n')
    result=plan(f,concurrency=1,stagger=.3);f.service.batch_start({'plan_id':result['plan_id']})
    jobs=finish(f)['jobs']
    assert jobs[1]['started_at']-jobs[0]['started_at']>=.29
    assert jobs[1]['started_at']>=jobs[0]['finished_at']


def test_stop_terminates_running_child_and_cancels_queued_jobs(workflow):
    f=workflow;(f.root/'main.py').write_text("import time;print('running',flush=True);time.sleep(30)\n")
    result=plan(f,concurrency=1);f.service.batch_start({'plan_id':result['plan_id']})
    wait_until(lambda:f.service.batch_status()['jobs'][0]['state']=='running')
    f.service.batch_stop();status=finish(f)
    assert status['state']=='stopped'
    assert [j['state'] for j in status['jobs']]==['stopped','cancelled']
    assert all(j['_proc'] is None or j['_proc'].poll() is not None for j in f.service._batch['jobs'])


def test_timeout_and_handled_failure_are_distinct_from_success(workflow):
    f=workflow;(f.root/'main.py').write_text('import time;time.sleep(30)\n')
    result=plan(f,timeout=.1);f.service.batch_start({'plan_id':result['plan_id']})
    assert all(j['state']=='timed_out' for j in finish(f)['jobs'])
    (f.root/'main.py').write_text("print('[业务拒绝] handled failure')\n")
    result=plan(f);f.service.batch_start({'plan_id':result['plan_id']})
    status=finish(f)
    assert status['state']=='failed'
    assert all(j['state']=='failed' and j['returncode']==0 for j in status['jobs'])


def test_log_offsets_reset_after_trim(workflow,monkeypatch):
    f=workflow;result=plan(f);f.service._batch['jobs']=f.service._plan['jobs'];f.service._batch['batch_id']=result['plan_id']
    monkeypatch.setattr(W,'LOG_LIMIT',10)
    job=f.service._batch['jobs'][0];f.service._append(job,'0123456789ABC')
    out=f.service.batch_log(job['id'],0,result['plan_id'])
    assert out['reset'] and out['text']=='3456789ABC' and out['offset']==13
    with pytest.raises(W.PanelError):f.service.batch_log(job['id'],0,'oldbatch')


@pytest.mark.parametrize('dry,external,expect_token',[(False,False,'refreshed-token'),(True,False,'alice-secret-token'),(False,True,'outside-token')])
def test_token_sync_is_exact_and_never_changes_other_accounts(workflow,dry,external,expect_token):
    f=workflow;plan(f,dry_run=dry)
    batch=f.service._plan;f.service._batch.update(jobs=batch['jobs'],dry_run=dry,_config_hash=batch['config_hash'])
    job=batch['jobs'][0];cp=conf(job['_config']);cp['User']['token']='refreshed-token'
    with open(job['_config'],'w') as output:cp.write(output)
    if external:
        store=W._load_store();store['accounts'][0]['token']='outside-token';W._save_store(store)
    before=Path(W.CONFIG_PATH).read_bytes()
    with W.STATE_LOCK:f.service._sync_job(job)
    saved=W._load_store()['accounts']
    assert saved[0]['token']==expect_token and saved[1]==f.second
    if not dry and not external:assert conf(W.CONFIG_PATH)['User']['token']=='refreshed-token'
    else:assert Path(W.CONFIG_PATH).read_bytes()==before


def test_one_launch_failure_does_not_abort_other_accounts(workflow,monkeypatch):
    f=workflow;real_popen=subprocess.Popen;calls=[]
    def launch(*args,**kwargs):
        calls.append(args)
        if len(calls)==1:raise OSError('sensitive alice-secret-token')
        return real_popen(*args,**kwargs)
    monkeypatch.setattr('web_accounts.subprocess.Popen',launch)
    result=plan(f);f.service.batch_start({'plan_id':result['plan_id']})
    status=finish(f)
    assert [j['state'] for j in status['jobs']]==['failed','succeeded']
    assert 'sensitive' not in f.service.batch_log(status['jobs'][0]['id'])['text']


def test_exit_race_during_termination_is_not_a_scheduler_failure(workflow,monkeypatch):
    f=workflow;(f.root/'main.py').write_text('import time;time.sleep(30)\n')
    real_terminate=subprocess.Popen.terminate
    def terminate_then_race(proc):
        real_terminate(proc)
        raise ProcessLookupError('child exited just before signal completed')
    monkeypatch.setattr(subprocess.Popen,'terminate',terminate_then_race)
    result=plan(f,concurrency=1);f.service.batch_start({'plan_id':result['plan_id']})
    wait_until(lambda:f.service.batch_status()['jobs'][0]['state']=='running')
    f.service.batch_stop();status=finish(f)
    assert [j['state'] for j in status['jobs']]==['stopped','cancelled']


def test_batch_session_refresh_preserves_external_active_configuration(workflow):
    f=workflow;plan(f,dry_run=False);batch=f.service._plan
    f.service._batch.update(jobs=batch['jobs'],dry_run=False,_config_hash=batch['config_hash'])
    job=batch['jobs'][0];cp=conf(job['_config']);cp['User']['token']='refreshed-token'
    with open(job['_config'],'w') as output:cp.write(output)
    live=conf(W.CONFIG_PATH);live['Run']['preserve']='changed-externally'
    with open(W.CONFIG_PATH,'w') as output:live.write(output)
    before=Path(W.CONFIG_PATH).read_bytes()
    with W.STATE_LOCK:f.service._sync_job(job)
    assert Path(W.CONFIG_PATH).read_bytes()==before
    assert W._load_store()['accounts'][0]['token']=='refreshed-token'
    assert W._load_store()['accounts'][1]==f.second


def test_requested_account_order_is_the_sequential_scheduler_order(workflow):
    f=workflow
    (f.root/'main.py').write_text('import time;time.sleep(.08)\n')
    ordered=[f.ids[1],f.ids[0]]
    result=plan(f,ids=ordered,concurrency=1,stagger=0)
    assert [job['username'] for job in result['jobs']]==['bob','alice']
    f.service.batch_start({'plan_id':result['plan_id'],'dry_run':True})
    jobs=finish(f)['jobs']
    assert [job['username'] for job in jobs]==['bob','alice']
    assert jobs[0]['started_at'] < jobs[1]['started_at']
    assert jobs[0]['finished_at'] <= jobs[1]['started_at']


def prepare_batch_route_inputs(f, monkeypatch):
    import yun_route
    routes=f.root/'examples/routes';profiles=f.root/'examples/profiles'
    routes.mkdir(parents=True);profiles.mkdir(parents=True)
    monkeypatch.setattr(W,'ROUTES_DIR',str(routes))
    for i in (0,1):
        shutil.copyfile(APP_ROOT/f'tasks_else/tasklist_suzhou_{i}.json',f.root/f'tasks_test/source_{i}.json')
    shutil.copyfile(APP_ROOT/'examples/profiles/observer_20261102.json',profiles/'motion.json')
    shutil.copyfile(APP_ROOT/'examples/profiles/observer_20261102.json',profiles/'observer_20261102.json')
    cfg=json.loads((APP_ROOT/'examples/routes/deform_suzhou_a_2km.json').read_text())
    cfg.update(source_json='../../tasks_test/source_0.json',motion_profile='../profiles/motion.json',
               geometry_mode='deform',seed='auto')
    cfg.pop('source_pool',None)
    (routes/'preset.json').write_text(json.dumps(cfg))
    return yun_route


@pytest.mark.parametrize('scheme', ['config','deform'])
def test_generated_batch_routes_are_per_account_seeded_frozen_and_do_not_change_single_plan(
        workflow,monkeypatch,scheme):
    f=workflow;yun_route=prepare_batch_route_inputs(f,monkeypatch)
    monkeypatch.setattr(yun_route.secrets,'randbits',lambda bits:123)
    W._set_plan({'id':'single-preview','argv':['-a']})
    single_before=copy.deepcopy(W.PLAN)
    options={'ids':[f.ids[1],f.ids[0]],'campus':None,'scheme':scheme,'concurrency':1}
    if scheme=='config':options.update(config='preset.json')
    else:options.update(src='tasks_test/source_0.json',seed=31337,interval=2)
    before=Path(W.CONFIG_PATH).read_bytes(),Path(W.ACC_FILE).read_bytes()
    result=plan(f,**options)
    jobs=f.service._plan['jobs']
    assert [job['username'] for job in result['jobs']]==['bob','alice']
    expected_seeds=[123,124] if scheme=='config' else [31337,31338]
    assert [job['seed'] for job in result['jobs']]==expected_seeds
    assert result['settings']['scheme']==scheme
    assert result['settings']['concurrency']==1
    assert W.PLAN==single_before
    route_data=[]
    for job,public in zip(jobs,result['jobs']):
        assert public['scheme']==scheme
        assert public['distance_km'] > 0
        args=job['_args']
        config_index=args.index('--route-config')
        route_config=f.root/args[config_index+1]
        frozen=json.loads(route_config.read_text())
        assert frozen['seed']==public['seed']
        assert Path(job['_config']).is_file()
        cp=conf(job['_config'])
        expected=f.second if job['username']=='bob' else f.first
        assert cp['Login']['username']==expected['username']
        assert cp['User']['token']==expected['token']
        assert cp['User']['device_id']==expected['device_id']
        assert '--dry-run' in args and '--dry-home' in args
        route_data.append(json.loads(Path(route_config.parent/'route_task.json').read_text())['data'])
    assert route_data[0]!=route_data[1]
    assert (Path(W.CONFIG_PATH).read_bytes(),Path(W.ACC_FILE).read_bytes())==before
    assert W.PLAN==single_before


@pytest.mark.parametrize('payload', [
    {'scheme':'unknown'},
    {'scheme':'config','config':'missing.json'},
    {'scheme':'config','config':'preset.json','seed':-1},
    {'scheme':'deform','src':'bad/source.json'},
    {'scheme':'deform','src':'tasks_test/source_0.json','interval':0},
    {'scheme':'deform','src':'tasks_test/source_0.json','min':5,'max':1},
])
def test_invalid_generated_batch_preview_does_not_leave_startable_plan(workflow,monkeypatch,payload):
    f=workflow;prepare_batch_route_inputs(f,monkeypatch)
    good={'scheme':'deform','src':'tasks_test/source_0.json','seed':10,'interval':2}
    plan(f,**good)
    with pytest.raises(W.PanelError):plan(f,campus=None,**payload)
    assert f.service._plan is None


def test_generated_batch_dry_run_uses_real_main_and_per_account_configs(workflow,monkeypatch):
    f=workflow
    monkeypatch.setattr(W,'BASE_DIR',str(APP_ROOT))
    monkeypatch.setattr(W,'ROUTES_DIR',str(APP_ROOT/'examples/routes'))
    monkeypatch.setattr(W,'DRILL_FIXTURE',str(f.root/'dry_fixture.json'))
    cp=configparser.ConfigParser(interpolation=None)
    cp.read(APP_ROOT/'tests/fixtures/test_config.ini')
    cp.set('Run','cadence_min_offset','0');cp.set('Run','cadence_max_offset','0')
    W.account_store.write_account_conf(cp,f.first)
    with open(W.CONFIG_PATH,'w') as stream:cp.write(stream)
    W._save_store({'accounts':[f.first,f.second],'current':'alice'})
    before=Path(W.CONFIG_PATH).read_bytes(),Path(W.ACC_FILE).read_bytes()
    result=plan(f,scheme='config',config='deform_suzhou_a_2km.json',seed=123,campus=None,
                concurrency=2,stagger=0,timeout=120)
    f.service.batch_start({'plan_id':result['plan_id'],'dry_run':True})
    status=finish(f)
    assert status['state']=='succeeded',status
    assert [job['state'] for job in status['jobs']]==['succeeded','succeeded']
    assert (Path(W.CONFIG_PATH).read_bytes(),Path(W.ACC_FILE).read_bytes())==before
