'use strict';

(() => {
  const dashboard = {snapshot:null, polling:false, updated:null, selected:'', pinned:false,
    route:null, routeId:'', routeSequence:0, routeLoading:false};
  const stateNames = {idle:'尚未运行',queued:'等待执行',pending:'等待执行',running:'运行中',
    succeeded:'已完成',failed:'失败',timed_out:'已超时',cancelled:'已取消',stopped:'已停止'};
  const accountName = account => account ? (account.name || account.username || '未命名账户') : '未记录运行账户';
  const modeName = dry => dry ? '离线演练' : '真实执行';
  const number = value => typeof value==='number' && Number.isFinite(value) ? value : null;
  const metric = (value,unit='') => number(value)===null ? '—' : new Intl.NumberFormat('zh-CN',{maximumFractionDigits:3}).format(value)+unit;
  function timeText(value) {
    const stamp=number(value); return stamp===null ? '' : new Date(stamp*1000).toLocaleTimeString('zh-CN',{hour12:false});
  }
  function elapsed(item) {
    const start=number(item.started_at); if(start===null) return '尚未启动';
    const end=number(item.finished_at), seconds=Math.max(0,Math.floor((end===null?Date.now()/1000:end)-start));
    const hours=Math.floor(seconds/3600),minutes=Math.floor(seconds%3600/60),rest=seconds%60;
    return '用时 '+(hours?hours+'时 ':'')+(minutes?minutes+'分 ':'')+rest+'秒';
  }
  function navButton(label,target,primary=false) {
    const button=el('button','btn '+(primary?'':'gray ')+'compact',label);button.type='button';
    button.addEventListener('click',()=>chooseTab(target,true));return button;
  }
  function badge(state) {
    const pill=el('span','state-pill',stateNames[state] || '状态未知');pill.dataset.state=state || 'idle';return pill;
  }
  function renderAccounts(data) {
    const accounts=data.accounts || {},host=$('dashboardCurrentAccount');host.replaceChildren();
    $('dashboardAccountCount').textContent=String(accounts.total ?? (accounts.items || []).length);
    $('dashboardSessionCount').textContent=String(accounts.saved_sessions ?? 0);
    const active=(data.routes || []).filter(route=>route.state==='running');
    const seen=new Set(),running=active.filter(route=>{
      const key=route.account?.id || route.account?.username || route.id;
      if(seen.has(key))return false;seen.add(key);return true;
    });
    const pill=$('dashboardAccountState');pill.hidden=!running.length;
    pill.textContent=running.length>1?running.length+' 个运行中':'运行中';
    if(!running.length){host.append(el('p','dashboard-muted',' - '));return;}
    running.forEach(route=>{
      const account=route.account || {},block=el('div','dashboard-running-account');
      block.append(el('h3','',accountName(account)));
      if(account.username)block.append(el('p','dashboard-account-number',account.username));
      const device=el('div','dashboard-account-device');
      if(account.device_name)device.append(el('span','',account.device_name));
      if(account.sys_edition)device.append(el('span','','Android '+account.sys_edition));
      if(device.childElementCount)block.append(device);host.append(block);
    });
  }
  function renderProgress(route) {
    const data=dashboard.snapshot || {},run=route?.kind==='single'?data.single:(data.batch?.jobs || []).find(job=>job.id===route?.job_id);
    const progress=run?.progress,bar=$('dashboardProgress');
    const percent=number(progress?.percent);
    let label='跑步进程',text='-';
    if(route){
      label=stateNames[route.state] || '跑步进程';
      if(route.state==='running' && percent===null){bar.removeAttribute('value');text='等待进度';}
      else {bar.value=percent ?? 0;text=percent===null?label:Math.round(percent)+'%';}
      if(progress?.phase==='finishing')label='正在完成结束处理';
      if(number(progress?.completed)!==null && number(progress?.total)!==null && progress.total>0)
        text+=' · '+progress.completed+'/'+progress.total+' 点';
    }else bar.value=0;
    $('dashboardProgressLabel').textContent=label;$('dashboardProgressText').textContent=text;
    bar.setAttribute('aria-valuetext',label+' '+text);
  }
  function renderOperations(data) {
    const host=$('dashboardOperations');host.replaceChildren();
    const login=data.login || {},refresh=data.refresh || {};
    if(login.running || login.message || login.error){
      const block=el('div','dashboard-operation'+(login.error?' error':''));
      block.append(el('strong','',login.running?'正在登录账户':login.error?'最近一次登录失败':'最近登录'),el('p','',login.error || login.message || '正在处理…'));host.append(block);
    }
    if(refresh.running || refresh.job_id){
      const block=el('div','dashboard-operation'+(refresh.error?' error':''));
      block.append(el('strong','',refresh.running?'正在刷新账户资料':'最近资料刷新'),el('p','',refresh.error || refresh.message || '资料查询已完成。'));host.append(block);
    }
    if(!host.childElementCount)host.append(el('p','dashboard-muted','暂无正在进行的账户操作。'));
  }
  function renderTasks(data) {
    const single=data.single || {},batch=data.batch || {},jobs=batch.jobs || [],routes=data.routes || [];
    const running=Number(Boolean(single.running))+jobs.filter(job=>job.state==='running').length;
    $('dashboardRunningCount').textContent=String(running);
    $('dashboardQueuedCount').textContent=String(jobs.filter(job=>['queued','pending'].includes(job.state)).length);
    const items=[];
    if(single.run_id)items.push({kind:'single',...single,route:routes.find(route=>route.id===single.route_id || (route.kind==='single' && route.run_id===single.run_id))});
    jobs.forEach(job=>items.push({kind:'batch',...job,dry_run:batch.dry_run,
      account:job.account || {username:job.username,name:job.name},
      route:routes.find(route=>route.id===job.route_id || (route.kind==='batch' && route.job_id===job.id))}));
    items.sort((a,b)=>Number(b.state==='running')-Number(a.state==='running') || Number(['queued','pending'].includes(b.state))-Number(['queued','pending'].includes(a.state)) || (b.started_at || b.finished_at || 0)-(a.started_at || a.finished_at || 0));
    const host=$('dashboardTasks');
    const focusedTask=host.contains(document.activeElement)?document.activeElement.closest('[data-task-key]')?.dataset.taskKey:null;
    host.replaceChildren();
    if(!items.length){host.append(el('p','dashboard-empty','暂无任务。先选择账户与路线，再启动单账户或批量任务。'));return;}
    items.forEach(item=>{
      const row=el('article','dashboard-task'),head=el('div','dashboard-task-head');
      row.dataset.taskKey=item.kind+':'+(item.run_id || item.id);
      const title=el('div','dashboard-task-identity');title.append(el('h3','',accountName(item.account)));
      if(item.account?.username && item.account.name)title.append(el('span','',item.account.username));
      head.append(title,badge(item.state));
      const meta=el('p','dashboard-task-meta',(item.kind==='batch'?'批量任务':'单账户任务')+' · '+modeName(item.dry_run)+' · '+elapsed(item));
      const source=item.route?.source || item.task || '未记录路线来源';
      row.append(head,meta,el('p','dashboard-task-source',source));
      const foot=el('div','dashboard-task-foot');
      if(item.route)foot.append(el('span','',metric(item.route.distance_km,' km')+' · '+String(item.route.points_count ?? 0)+' 点'));
      else if(item.message)foot.append(el('span','',item.message));
      if(item.returncode!==null && item.returncode!==undefined)foot.append(el('span','','code '+item.returncode));
      foot.append(navButton('查看日志 ↗',item.kind==='batch'?'p5':'p3'));
      row.append(foot);host.append(row);
    });
    if(focusedTask)[...host.children].find(row=>row.dataset.taskKey===focusedTask)?.querySelector('button')?.focus({preventScroll:true});
  }
  function renderActivity(data) {
    const host=$('dashboardActivity');host.replaceChildren();
    const items=Array.isArray(data.activity)?data.activity.slice(0,8):[];
    if(!items.length){host.append(el('p','dashboard-muted','运行后显示任务动态。'));return;}
    items.forEach(item=>{
      const row=el('article','dashboard-activity-item');
      const head=el('div','dashboard-activity-head');head.append(el('strong','',item.account_label || (item.kind==='batch'?'批量任务':'单账户任务')),el('span','',stateNames[item.state] || '状态未知'));
      row.append(head,el('p','',item.message || '请在执行日志中查看详情。'));
      const stamp=timeText(item.finished_at ?? item.started_at);if(stamp)row.append(el('time','',stamp));
      host.append(row);
    });
  }
  function routeState(route) {
    if(!route)return '运行路线';
    if(route.state==='running')return '运行中的路线';
    if(['queued','pending'].includes(route.state))return '待执行路线';
    return '最近任务路线';
  }
  function routeEntry() {return (dashboard.snapshot?.routes || []).find(route=>route.id===dashboard.selected) || null;}
  function renderRouteFacts() {
    const route=routeEntry(),host=$('dashboardRouteFacts');host.replaceChildren();
    $('dashboardRouteEmpty').hidden=Boolean(route);
    document.querySelector('.dashboard-route-toolbar').hidden=!(dashboard.snapshot?.routes || []).length;
    $('dashboardRouteTitle').textContent=routeState(route);
    const pill=$('dashboardRouteState');pill.dataset.state=route?.state || 'idle';pill.textContent=stateNames[route?.state] || '尚未运行';
    $('dashboardFollowRoute').disabled=!(dashboard.snapshot?.routes || []).length;
    $('dashboardFollowRoute').textContent=dashboard.pinned?'跟随当前任务':'已跟随当前任务';
    renderProgress(route);
    if(!route)return;
    const identity=el('div','dashboard-route-identity');identity.append(el('strong','',accountName(route.account)),el('span','',modeName(route.dry_run)));
    host.append(identity,el('p','dashboard-route-source',route.source || '未记录路线来源'));
    const metrics=el('div','dashboard-route-metrics');
    [['计划里程',metric(route.distance_km,' km')],['轨迹点',String(route.points_count ?? 0)+' 点'],['计划时长',number(route.duration_s)===null?'—':Math.round(route.duration_s/60)+' 分钟']].forEach(([label,v])=>{
      const item=el('div');item.append(el('span','',label),el('strong','',v));metrics.append(item);
    });host.append(metrics);

  }
  function svgNode(tag,attributes={}) {
    const node=document.createElementNS('http://www.w3.org/2000/svg',tag);Object.entries(attributes).forEach(([key,val])=>node.setAttribute(key,val));return node;
  }
  function drawRoute(note) {
    const svg=$('dashboardRouteSvg');svg.replaceChildren();
    const points=(dashboard.route?.points || []).filter(point=>Array.isArray(point) && point.length>=2 && Number.isFinite(point[0]) && Number.isFinite(point[1]));
    if(note || !points.length){const text=svgNode('text',{x:500,y:280,'text-anchor':'middle'});text.textContent=note || '该任务没有可显示的轨迹点';svg.append(text);return;}
    const latitude=points.reduce((sum,point)=>sum+point[1],0)/points.length,factor=Math.cos(latitude*Math.PI/180);
    let minX=Infinity,maxX=-Infinity,minY=Infinity,maxY=-Infinity;
    points.forEach(point=>{const x=point[0]*factor,y=point[1];minX=Math.min(minX,x);maxX=Math.max(maxX,x);minY=Math.min(minY,y);maxY=Math.max(maxY,y);});
    const scale=Math.min(860/Math.max(maxX-minX,.000001),420/Math.max(maxY-minY,.000001)),cx=(minX+maxX)/2,cy=(minY+maxY)/2;
    const project=point=>[500+(point[0]*factor-cx)*scale,280-(point[1]-cy)*scale];
    svg.append(svgNode('polyline',{points:points.map(point=>project(point).join(',')).join(' ')}));
    const first=project(points[0]),last=project(points[points.length-1]);
    svg.append(svgNode('circle',{cx:last[0],cy:last[1],r:5,class:'dashboard-route-end'}),svgNode('circle',{cx:first[0],cy:first[1],r:5,class:'dashboard-route-start'}));
  }
  async function loadRoute(id) {
    const sequence=++dashboard.routeSequence;
    dashboard.route=null;dashboard.routeId='';dashboard.routeLoading=false;
    if(!id){drawRoute('暂无运行中的路线');$('dashboardRouteLoading').hidden=true;return;}
    const route=routeEntry();
    if(!route?.route_available){drawRoute('该任务的路线暂不可用');$('dashboardRouteLoading').hidden=true;return;}
    dashboard.routeLoading=true;$('dashboardRouteLoading').hidden=false;drawRoute('正在读取任务路线…');
    try{
      const data=await api('/api/dashboard/route?'+new URLSearchParams({id}));
      if(sequence!==dashboard.routeSequence || id!==dashboard.selected)return;
      if(data.id!==id)throw new Error('任务路线已更新，请刷新总览。');
      dashboard.route=data;dashboard.routeId=id;drawRoute();
    }catch(error){
      if(sequence!==dashboard.routeSequence || id!==dashboard.selected)return;
      drawRoute(error.status===404?'任务已更新，正在等待最新路线…':'路线读取失败，请刷新总览重试。');
    }finally{if(sequence===dashboard.routeSequence){dashboard.routeLoading=false;$('dashboardRouteLoading').hidden=true;}}
  }
  function renderRouteSelector() {
    const routes=dashboard.snapshot?.routes || [],select=$('dashboardRouteSelect');
    const wanted=dashboard.pinned && routes.some(route=>route.id===dashboard.selected)?dashboard.selected:(routes.find(route=>route.state==='running') || routes.find(route=>['queued','pending'].includes(route.state)) || routes[0])?.id || '';
    const options=routes.map(route=>[route.id,accountName(route.account)+' · '+(stateNames[route.state] || '状态未知')+' · '+(route.kind==='batch'?'批量':'单账户')]);
    if(!options.length)options.push(['','暂无任务路线']);
    const signature=JSON.stringify(options);
    if(select.dataset.options!==signature){
      select.replaceChildren();
      options.forEach(([id,label])=>{const option=el('option','',label);option.value=id;select.append(option);});
      select.dataset.options=signature;
    }
    select.disabled=!routes.length;select.value=wanted;
    const changed=dashboard.selected!==wanted;
    dashboard.selected=wanted;renderRouteFacts();
    if(changed || (wanted && dashboard.routeId!==wanted && !dashboard.routeLoading))loadRoute(wanted);
    else if(!wanted)drawRoute('暂无运行中的路线');
  }
  function renderSnapshot(data) {
    dashboard.snapshot=data;dashboard.updated=data.updated_at || Date.now()/1000;
    renderAccounts(data);renderTasks(data);renderOperations(data);renderActivity(data);renderRouteSelector();
    $('dashboardError').hidden=true;
  }
  async function refreshDashboard() {
    if(dashboard.polling)return;
    dashboard.polling=true;
    try{renderSnapshot(await api('/api/dashboard'));return true;}
    catch(error){
      const node=$('dashboardError');node.hidden=false;node.textContent='总览更新失败：'+error.message+(dashboard.updated?' 当前保留 '+timeText(dashboard.updated)+' 的数据。':'');
      return false;
    }finally{dashboard.polling=false;}
  }
  $('dashboardRouteSelect').addEventListener('change',()=>{dashboard.pinned=true;dashboard.selected=$('dashboardRouteSelect').value;renderRouteFacts();loadRoute(dashboard.selected);});
  $('dashboardFollowRoute').addEventListener('click',()=>{dashboard.pinned=false;renderRouteSelector();});
  document.querySelectorAll('[data-dashboard-nav]').forEach(button=>button.addEventListener('click',()=>chooseTab(button.dataset.dashboardNav,true)));
  window.dashboardOpened=refreshDashboard;
  window.cloudsportRefresh.register('dashboard',refreshDashboard);
})();
