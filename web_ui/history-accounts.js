'use strict';

(() => {
  const ui = {
    selected: new Set(), plan: null, batchMode:'parallel', parallelConcurrency:3, batch: {running:false,state:'idle',jobs:[]},
    refresh: {running:false,job_id:'',results:[]}, refreshPending:false, refreshSeen:'',
    polling:false, revision:0, editing:null, batchLogJob:'', batchLogBatch:'', batchOffset:0,
    logSequence:0, accountsFingerprint:'', campusFingerprint:'',
    history:{sequence:0,loading:false,terms:[],records:[],detail:null,selectedRecord:'',details:new Map()}
  };
  const states = {idle:'尚未运行',queued:'等待执行',pending:'等待执行',running:'执行中',
    succeeded:'已完成',failed:'失败',timed_out:'已超时',cancelled:'已取消',stopped:'已停止'};
  window.cloudsportWorkflowsBusy = false;

  const accountLabel = account => (account.name ? account.name+' · ' : '')+account.username;
  const safeName = value => String(value || 'record').replace(/[^\p{L}\p{N}_.-]+/gu,'_').slice(0,100);
  const value = (item, fallback='—') => item===null || item===undefined || item==='' ? fallback : String(item);
  function download(data, name, type) {
    const blob = new Blob([data],{type}); const url = URL.createObjectURL(blob);
    const link = el('a'); link.href=url; link.download=name; link.click();
    setTimeout(()=>URL.revokeObjectURL(url),500);
  }
  function text(id, content, error=false) { message(id,content,error); }
  function setWorkflowsBusy() {
    window.cloudsportWorkflowsBusy=Boolean(ui.batch.running || ui.refresh.running || ui.refreshPending);
    updateControls();
  }
  async function status(url) {
    const response=await fetch(url,{cache:'no-store'});
    const data=await response.json();
    if (!response.ok) throw new Error(data.error || '查询任务状态失败');
    return data;
  }
  function invalidateBatch(note='选择或设置已更改，请重新生成分配计划。') {
    ui.plan=null; text('batchMsg',note); renderBatch(); workflowControls();
  }
  function historyControls() {
    const h=ui.history;
    $('historyTermsButton').disabled=!$('historyAccount').value || h.loading;
    $('historyTermsButton').textContent=h.loading==='terms'?'正在查询…':'查询学期';
    $('historyTerm').disabled=h.loading || !h.terms.length;
    $('historyRecordsButton').disabled=h.loading || !$('historyTerm').value;
    $('historyRecordsButton').textContent=h.loading==='records'?'正在查询…':'查询记录';
    $('historyExport').disabled=!h.detail || Boolean(h.loading);
  }
  function clearHistory({terms=true,note='账户已更改，请查询学期。'}={}) {
    const h=ui.history; h.sequence++; h.loading=false;h.records=[];h.detail=null;h.selectedRecord='';h.details.clear();
    if (terms) {h.terms=[];$('historyTerm').replaceChildren(el('option','','请先查询学期'));$('historyTerm').firstChild.value='';}
    $('historyRecords').replaceChildren(el('p','empty-state','查询后将在这里显示记录。'));
    $('historyCount').textContent='尚未查询';$('historyDetailPanel').hidden=true;
    text('historyMsg',note);historyControls();
  }
  async function queryTerms() {
    const accountId=$('historyAccount').value;if(!accountId)return;
    clearHistory({note:'正在查询学期…'});
    const h=ui.history, seq=++h.sequence;h.loading='terms';historyControls();
    try {
      const data=await api('/api/history/terms?'+new URLSearchParams({account_id:accountId}));
      if(seq!==h.sequence || accountId!==$('historyAccount').value)return;
      h.terms=data.terms || [];$('historyTerm').replaceChildren();
      h.terms.forEach(term=>{const option=el('option','',value(term.key,term.value)+(term.sjd?' · '+term.sjd:''));option.value=String(term.value);$('historyTerm').append(option);});
      if(!h.terms.length){const option=el('option','','没有学期记录');option.value='';$('historyTerm').append(option);}
      text('historyMsg',h.terms.length?'已读取 '+h.terms.length+' 个学期，选择学期后查询记录。':'该账户暂无学期记录。');
    } catch(error) {if(seq===h.sequence)text('historyMsg',error.message,true);}
    finally {if(seq===h.sequence){h.loading=false;historyControls();}}
  }
  async function queryRecords() {
    const accountId=$('historyAccount').value, term=$('historyTerm').value;if(!accountId || !term)return;
    clearHistory({terms:false,note:'正在查询跑步记录…'});
    const h=ui.history,seq=++h.sequence;h.loading='records';historyControls();
    try {
      const data=await api('/api/history/records?'+new URLSearchParams({account_id:accountId,term}));
      if(seq!==h.sequence || accountId!==$('historyAccount').value || term!==$('historyTerm').value)return;
      h.records=data.records || [];renderHistoryRecords();
      text('historyMsg',h.records.length?'已找到 '+h.records.length+' 条记录。':'本学期暂无跑步记录。');
    } catch(error) {if(seq===h.sequence)text('historyMsg',error.message,true);}
    finally {if(seq===h.sequence){h.loading=false;historyControls();}}
  }
  function renderHistoryRecords() {
    const host=$('historyRecords');host.replaceChildren();$('historyCount').textContent=ui.history.records.length+' 条记录';
    if(!ui.history.records.length){host.append(el('p','empty-state','本学期暂无跑步记录。'));return;}
    ui.history.records.forEach(record=>{
      const card=el('article','history-record'+(String(record.id)===ui.history.selectedRecord?' selected':''));
      const head=el('div','history-record-head');head.append(el('h3','',value(record.recordStartTime || record.recordEndTime || record.endTime,'日期未知')));
      const button=el('button','btn gray compact','查看详情');button.type='button';button.addEventListener('click',()=>queryDetail(record));head.append(button);
      const pending=record.metrics_pending===true;
      const status=record.isStandard ?? record.isQualified;
      card.append(head,el('p','',value(record.recordMileage)+' km · '+(pending?'配速、步频、用时与打卡点待加载，查看详情后显示':'配速 '+value(record.recodePace)+' min/km · 步频 '+value(record.recodeCadence)+' spm')),
        ...(!pending?[el('p','', '用时 '+value(record.duration)+' 秒 · 打卡点 '+value(record.recodeDislikes)+(status?' · 判定 '+status:''))]:[]));
      host.append(card);
    });
  }
  function mergeHistoryDetail(record, detail) {
    const metricFields=['recodePace','recodeCadence','duration','recodeDislikes'];
    if(record.metrics_pending===true)metricFields.forEach(key=>{record[key]=null;});
    ['recordStartTime','recordEndTime','endTime','recordMileage',...metricFields,'isStandard','isQualified'].forEach(key=>{
      if(detail[key]!==undefined && detail[key]!==null)record[key]=detail[key];
    });
    record.metrics_pending=false;
  }
  async function queryDetail(record) {
    const h=ui.history,accountId=$('historyAccount').value,term=$('historyTerm').value,seq=++h.sequence;
    h.loading='detail';h.detail=null;h.selectedRecord=String(record.id);$('historyDetailPanel').hidden=true;
    renderHistoryRecords();historyControls();text('historyMsg','正在查询记录详情…');
    const cacheKey=JSON.stringify([accountId,term,String(record.id)]),cached=h.details.get(cacheKey);
    if(cached){h.detail=cached;renderHistoryDetail(cached);text('historyMsg','记录详情已读取。');h.loading=false;historyControls();return;}
    try {
      const data=await api('/api/history/detail?'+new URLSearchParams({account_id:accountId,term,record_id:String(record.id)}));
      if(seq!==h.sequence || accountId!==$('historyAccount').value || term!==$('historyTerm').value)return;
      h.details.set(cacheKey,data);h.detail=data;
      const detail=data.detail || {},matched=h.records.find(item=>String(item.id)===String(record.id));
      if(matched){mergeHistoryDetail(matched,detail);renderHistoryRecords();}
      renderHistoryDetail(data);text('historyMsg','记录详情已读取。');
    } catch(error) {if(seq===h.sequence)text('historyMsg',error.message,true);}
    finally {if(seq===h.sequence){h.loading=false;historyControls();}}
  }
  function renderHistoryDetail(data) {
    const d=data.detail || {},host=$('historySummary');host.replaceChildren();
    [['开始时间',d.recordStartTime],['结束时间',d.recordEndTime],['里程 / km',d.recordMileage],['配速 / min/km',d.recodePace],['步频 / spm',d.recodeCadence],['用时 / 秒',d.duration],['打卡点',d.recodeDislikes],['判定',d.isStandard ?? d.isQualified]].forEach(([label,v])=>{
      const dl=el('dl','history-metric');dl.append(el('dt','',label),el('dd','',value(v)));host.append(dl);
    });
    drawHistoryRoute(data.route || []);$('historyDetailPanel').hidden=false;
    $('historyRouteInfo').textContent=(data.route || []).length+' 个轨迹点 · 本地绘制，无需加载在线地图。';
  }
  function drawHistoryRoute(points) {
    const svg=$('historyRoute');svg.replaceChildren();
    const valid=points.filter(p=>Array.isArray(p)&&p.length>=2&&Number.isFinite(Number(p[0]))&&Number.isFinite(Number(p[1])));
    const node=(tag,attrs)=>{const n=document.createElementNS('http://www.w3.org/2000/svg',tag);Object.entries(attrs).forEach(([k,v])=>n.setAttribute(k,v));return n;};
    if(!valid.length){const t=node('text',{x:500,y:250,'text-anchor':'middle'});t.textContent='该记录没有可显示的轨迹';svg.append(t);return;}
    const latitude=valid.reduce((sum,p)=>sum+Number(p[1]),0)/valid.length,factor=Math.cos(latitude*Math.PI/180);
    let minX=Infinity,maxX=-Infinity,minY=Infinity,maxY=-Infinity;
    valid.forEach(p=>{const x=Number(p[0])*factor,y=Number(p[1]);minX=Math.min(minX,x);maxX=Math.max(maxX,x);minY=Math.min(minY,y);maxY=Math.max(maxY,y);});
    const scale=Math.min(880/Math.max(maxX-minX,.000001),380/Math.max(maxY-minY,.000001)),cx=(minX+maxX)/2,cy=(minY+maxY)/2;
    svg.append(node('polyline',{points:valid.map(p=>[500+(Number(p[0])*factor-cx)*scale,250-(Number(p[1])-cy)*scale].join(',')).join(' ')}));
  }
  function exportHistory() {
    const data=ui.history.detail;if(!data)return;
    download(JSON.stringify(data.export,null,2)+'\n','history-'+safeName(data.record_id)+'.json','application/json;charset=utf-8');
  }

  function closeEdit() {
    const id=ui.editing;ui.editing=null;$('editAccountPassword').value='';hideAccountForm('editAccountDialog','editAccountForm');
    const card=[...document.querySelectorAll('.account-card')].find(node=>node.dataset.accountId===id);
    const menu=card?.querySelector('details.account-menu');if(menu)menu.open=false;
    card?.querySelector('.account-menu summary')?.focus({preventScroll:true});
  }
  function openEdit(account) {
    if(busy())return;closeLogin();ui.editing=account.id;
    $('editAccountTitle').textContent='编辑 '+accountLabel(account);
    $('editAccountUsername').value=account.username;$('editAccountDeviceId').value=account.device_id || '';
    $('editAccountName').value=account.name || '';$('editAccountPassword').value='';
    $('editAccountDevice').value=account.device_name || '';$('editAccountSystem').value=account.sys_edition || '';
    const card=[...document.querySelectorAll('.account-card')].find(node=>node.dataset.accountId===account.id);
    const menu=card?.querySelector('details.account-menu');if(menu)menu.open=false;
    showAccountForm('editAccountDialog','editAccountForm');$('editAccountName').focus();
  }
  $('editAccountForm').addEventListener('keydown',event=>{
    if(event.key==='Escape' && !busy()){event.preventDefault();closeEdit();}
  });
  $('editAccountDialog').addEventListener('cancel',event=>{
    if(busy()){event.preventDefault();return;}
    event.preventDefault();closeEdit();
  });
  async function saveAccount(event) {
    event.preventDefault();if(busy() || !ui.editing)return;
    const current=ui.editing===state.currentId;if(current && !mayDiscardConfig())return;
    const payload={id:ui.editing,name:$('editAccountName').value,device_name:$('editAccountDevice').value,sys_edition:$('editAccountSystem').value};
    if($('editAccountPassword').value)payload.password=$('editAccountPassword').value;
    $('editAccountPassword').value='';
    await action('accountMsg',async()=>{
      await post('/api/accounts/edit',payload);closeEdit();
      invalidatePreview('账户已编辑，请重新预览。');invalidateBatch('账户已编辑，请重新生成分配计划。');
      await loadAccounts();if(current)await loadConfig();
      text('accountMsg','账户已保存。修改设备信息的账户需要手动重新登录。');
    });
  }
  async function refreshAccounts(ids) {
    if(busy() || !ids.length)return;
    await action('accountMsg',async()=>{
      const result=await post('/api/accounts/refresh',{ids});
      ui.revision++;ui.refreshPending=true;ui.refresh={running:true,job_id:result.job_id,results:[]};
      setWorkflowsBusy();text('accountMsg','正在查询账户资料，不会重新登录…');
    });
  }
  function renderRefreshResults(result) {
    const host=$('accountRefreshResults');host.replaceChildren();
    (result.results || []).forEach(row=>{
      const account=state.accounts.find(a=>a.id===row.id);
      host.append(el('div','workflow-result'+(row.ok?'':' error'),(account?accountLabel(account):'账户')+'：'+value(row.message,row.ok?'已刷新':'刷新失败')));
    });
  }
  window.extendedAccountsRendered=()=>{
    $('accountList').querySelectorAll('.account-card').forEach(card=>{
      const account=state.accounts.find(a=>a.id===card.dataset.accountId);if(!account)return;
      const host=card.querySelector('.account-menu-actions');if(!host || host.querySelector('[data-account-extra]'))return;
      [['编辑',()=>openEdit(account)],['刷新资料',()=>refreshAccounts([account.id])]].forEach(([label,handler])=>{
        const button=el('button','btn gray',label);button.type='button';button.dataset.mutation='';button.dataset.accountExtra='';button.addEventListener('click',handler);button.addEventListener('click',()=>{const menu=card.querySelector('details.account-menu');if(menu)menu.open=false;});host.prepend(button);
      });
    });
  };
  function syncAccounts() {
    const fingerprint=state.accounts.map(a=>[a.id,a.username,a.name,a.device_name,a.sys_edition,a.has_token].join('|')).join('\n');
    if(fingerprint!==ui.accountsFingerprint){
      ui.accountsFingerprint=fingerprint;const previous=$('historyAccount').value;
      $('historyAccount').replaceChildren();
      state.accounts.forEach(a=>{const option=el('option','',accountLabel(a));option.value=a.id;$('historyAccount').append(option);});
      if(state.accounts.some(a=>a.id===previous))$('historyAccount').value=previous;
      else if(state.currentId)$('historyAccount').value=state.currentId;
      if(previous!==$('historyAccount').value)clearHistory({note:'选择账户后，点击查询学期。'});
      const known=new Set(state.accounts.map(a=>a.id));ui.selected=new Set([...ui.selected].filter(id=>known.has(id)));
      if(ui.editing && !known.has(ui.editing))closeEdit();
      renderBatchAccounts();invalidateBatch('账户资料已更新，请重新生成分配计划。');
    }
    fillBatchCampuses();historyControls();workflowControls();window.accountSelectionChanged?.();
  }
  window.extendedAccountsChanged=syncAccounts;
  function fillBatchCampuses() {
    if(!state.meta)return;
    const options={batchCampus:Object.keys(state.meta.campuses || {}),batchRouteConfig:state.meta.route_configs || [],batchSource:state.meta.sources || []};
    const fingerprint=JSON.stringify(options);if(fingerprint===ui.campusFingerprint)return;
    ui.campusFingerprint=fingerprint;
    Object.entries(options).forEach(([id,values])=>{
      const previous=$(id).value;fillSelect(id,values);if(values.includes(previous))$(id).value=previous;
    });
  }
  function batchSchemeUI() {
    const scheme=$('batchScheme').value;
    $('batchPickBase').hidden=scheme!=='base';$('batchPickConfig').hidden=scheme!=='config';$('batchPickDeform').hidden=scheme!=='deform';
    $('batchRouteHint').hidden=scheme==='base';
    const mode=$('batchMode').value;
    if(mode!==ui.batchMode){
      if(mode==='sequential'){ui.parallelConcurrency=$('batchConcurrency').value;$('batchConcurrency').value='1';}
      else $('batchConcurrency').value=ui.parallelConcurrency;
      ui.batchMode=mode;
    }
    workflowControls();
  }
  function reorderQueue(from,to) {
    if(busy())return;
    const ids=[...ui.selected];const [id]=ids.splice(from,1);ids.splice(to,0,id);ui.selected=new Set(ids);
    renderBatchAccounts();invalidateBatch('队列顺序已更改，请重新生成运行计划。');
    const row=$('batchQueue').children[to];row?.querySelector('button:not(:disabled)')?.focus({preventScroll:true});
  }
  function shuffleQueue() {
    if(busy())return;
    const ids=[...ui.selected];
    for(let i=ids.length-1;i>0;i--){const j=Math.floor(Math.random()*(i+1));[ids[i],ids[j]]=[ids[j],ids[i]];}
    ui.selected=new Set(ids);renderBatchAccounts();invalidateBatch('已打乱队列，将按显示的顺序启动。请重新生成计划。');
  }
  function renderQueue() {
    const host=$('batchQueue');host.replaceChildren();
    const ids=[...ui.selected];
    if(!ids.length){host.append(el('li','empty-state','从上方选择账户，建立运行队列。'));return;}
    ids.forEach((id,index)=>{
      const account=state.accounts.find(a=>a.id===id);if(!account)return;
      const row=el('li','queue-row');row.dataset.accountId=id;
      row.append(el('span','queue-position',String(index+1)));
      const copy=el('div','queue-account');copy.append(el('strong','',account.name || account.username),el('span','',account.username));row.append(copy);
      const controls=el('div','queue-actions');
      [['↑','上移',index===0,()=>reorderQueue(index,index-1)],['↓','下移',index===ids.length-1,()=>reorderQueue(index,index+1)],['移除','移除',false,()=>{ui.selected.delete(id);renderBatchAccounts();invalidateBatch();}]].forEach(([label,action,edge,handler])=>{
        const button=el('button','btn gray compact',label);button.type='button';button.dataset.batchSetting='';button.dataset.queueDisabled=String(edge);button.disabled=busy() || edge;button.setAttribute('aria-label',action+' '+account.username);button.addEventListener('click',handler);controls.append(button);
      });
      row.append(controls);host.append(row);
    });
  }
  function renderBatchAccounts() {
    const host=$('batchAccounts');host.replaceChildren();
    if(!state.accounts.length)host.append(el('p','empty-state','请先在「账户与配置」中添加账户。'));
    state.accounts.forEach(account=>{
      const label=el('label','batch-account-option'),input=el('input');input.type='checkbox';input.checked=ui.selected.has(account.id);input.dataset.batchSetting='';input.value=account.id;
      input.addEventListener('change',()=>{input.checked?ui.selected.add(account.id):ui.selected.delete(account.id);invalidateBatch();updateSelectedCount();});
      const copy=el('span');copy.append(el('strong','',accountLabel(account)),el('small','',(account.device_name || '未设置设备')+' · '+(account.has_token?'已保存会话':'待登录')));label.append(input,copy);host.append(label);
    });
    updateSelectedCount();
  }
  function updateSelectedCount() {$('batchSelectedCount').textContent='已选 '+ui.selected.size+' 个';renderQueue();}
  function batchPayload() {
    const positiveInt=(id,label,allowZero=false)=>{const n=Number($(id).value);if(!Number.isInteger(n) || n<(allowZero?0:1))throw new Error(label+'必须是'+(allowZero?'非负':'正')+'整数');return n;};
    if(!ui.selected.size)throw new Error('请至少选择一个账户。');
    const scheme=$('batchScheme').value;
    const concurrency=$('batchMode').value==='sequential'?1:positiveInt('batchConcurrency','并发数');
    if(concurrency>16)throw new Error('并发数最多为 16。');
    const payload={ids:[...ui.selected],scheme,concurrency,stagger:positiveInt('batchStagger','启动间隔',true),timeout:positiveInt('batchTimeout','超时'),dry_run:$('batchDryRun').checked,allow_shared_device:$('batchSharedDevice').checked};
    if(scheme==='base'){
      if(!$('batchCampus').value)throw new Error('请选择轨迹目录。');payload.campus=$('batchCampus').value;
    }else if(scheme==='config'){
      if(!$('batchRouteConfig').value)throw new Error('请选择本地合成配置。');payload.config=$('batchRouteConfig').value;
      if($('batchConfigSeed').value.trim())payload.seed=positiveInt('batchConfigSeed','基础种子',true);
    }else {
      if(!$('batchSource').value)throw new Error('请选择参考轨迹。');payload.src=$('batchSource').value;
      payload.seed=positiveInt('batchSeed','基础种子',true);payload.interval=positiveInt('batchInterval','采样间隔');
      for(const [id,key] of [['batchMin','min'],['batchMax','max']]){
        if($(id).value.trim()){const n=Number($(id).value);if(!Number.isFinite(n)||n<0)throw new Error('里程必须是非负数字');payload[key]=n;}
      }
      if(payload.min!==undefined && payload.max!==undefined && payload.min>payload.max)throw new Error('最短里程不能大于最长里程。');
    }
    return payload;
  }
  async function previewBatch() {
    if(busy())return;
    if(state.configDirty){text('batchMsg','请先保存当前配置，再生成分配计划。',true);return;}
    await action('batchMsg',async()=>{
      ui.plan=null;renderBatch();const payload=batchPayload();text('batchMsg','正在生成各账户的独立路线与运行计划…');const result=await post('/api/batch/preview',payload);
      ui.plan={...result,payload};renderBatch();text('batchMsg','已生成 '+(result.jobs || []).length+' 个账户的运行计划，将按队列顺序'+(payload.concurrency===1?'逐个执行。':'启动，最多同时运行 '+payload.concurrency+' 个。'));
    });
  }
  async function startBatch() {
    if(busy() || !ui.plan)return;
    const dry=$('batchDryRun').checked;
    if(!dry && !window.confirm('确认真实执行所选 '+ui.selected.size+' 个账户的任务？这将向服务端发送数据，过期会话可能触发重新登录。'))return;
    await action('batchMsg',async()=>{
      try{
        const result=await post('/api/batch/start',{plan_id:ui.plan.plan_id,dry_run:dry});
        ui.revision++;ui.batch={running:true,batch_id:result.batch_id,state:'running',dry_run:dry,jobs:ui.plan.jobs || []};ui.plan=null;
        ui.batchLogJob='';ui.batchLogBatch='';ui.batchOffset=0;$('batchLog').value='';
        setWorkflowsBusy();renderBatch();text('batchMsg',dry?'多账户离线演练已启动。':'多账户任务已启动。');
      }catch(error){if(error.status===409)invalidateBatch(error.message);throw error;}
    });
  }
  async function stopBatch() {
    if(!ui.batch.running || state.actionBusy)return;
    await action('batchMsg',async()=>{await post('/api/batch/stop');text('batchMsg','已请求停止所有正在运行的账户，并取消等待任务。');});
  }
  function renderBatch() {
    const batch=ui.batch,jobs=ui.plan && !batch.running?ui.plan.jobs || []:batch.jobs || [];
    $('batchState').dataset.state=ui.plan && !batch.running?'queued':batch.state || 'idle';$('batchState').textContent=(ui.plan && !batch.running?'计划待执行':states[batch.state] || '尚未运行');
    const summary=batch.summary;
    $('batchSummary').textContent=ui.plan?'每个账户将使用表中对应的独立轨迹；'+(ui.plan.payload.dry_run?'本次为离线演练。':'本次为真实执行。'):
      (summary?Object.entries(summary).map(([key,n])=>(states[key] || key)+' '+n).join(' · '):'');
    const host=$('batchJobs');host.replaceChildren();
    if(!jobs.length){host.append(el('p','empty-state','尚未生成任务计划。'));workflowControls();return;}
    jobs.forEach((job,index)=>{
      const row=el('article','batch-job'),head=el('div','batch-job-head');head.append(el('h3','',(index+1)+'. '+(job.name?job.name+' · ':'')+job.username));
      const badge=el('span','state-pill',states[job.state] || '等待执行');badge.dataset.state=job.state || 'queued';head.append(badge);
      row.append(head,el('p','', '轨迹：'+value(job.task)),el('p','',job.message || (job.returncode!==null && job.returncode!==undefined?'退出码 '+job.returncode:'')));
      if(typeof job.distance_km==='number')row.append(el('p','','计划里程 '+job.distance_km.toFixed(3)+' km'));
      const log=el('button','btn gray compact','查看日志');log.type='button';log.disabled=!batch.batch_id || !(batch.jobs || []).some(j=>j.id===job.id);log.addEventListener('click',()=>selectBatchLog(job));row.append(log);host.append(row);
    });workflowControls();
  }
  function selectBatchLog(job) {
    ui.logSequence++;ui.batchLogJob=job.id;ui.batchLogBatch=ui.batch.batch_id || '';ui.batchOffset=0;
    $('batchLog').value='';$('batchLogTitle').textContent='账户日志 · '+job.username;
    readBatchLog().catch(error=>text('batchMsg',error.message,true));
  }
  async function readBatchLog() {
    if(!ui.batchLogJob || !ui.batchLogBatch)return;
    const seq=ui.logSequence,job=ui.batchLogJob,batch=ui.batchLogBatch,offset=ui.batchOffset;
    const data=await api('/api/batch/log?'+new URLSearchParams({job_id:job,offset:String(offset),batch_id:batch}));
    if(seq!==ui.logSequence || job!==ui.batchLogJob || batch!==ui.batchLogBatch || offset!==ui.batchOffset)return;
    if(data.reset)$('batchLog').value='';
    ui.batchOffset=data.offset ?? ui.batchOffset;
    if(data.text){$('batchLog').value+=data.text;$('batchLog').scrollTop=$('batchLog').scrollHeight;}
  }
  function workflowControls() {
    const locked=busy();
    if(state.configDirty && ui.plan){ui.plan=null;text('batchMsg','配置有未保存修改，请保存后重新生成分配计划。');}
    document.querySelectorAll('[data-batch-setting]').forEach(node=>node.disabled=locked || node.dataset.queueDisabled==='true');
    $('batchConcurrency').disabled=locked || $('batchMode').value==='sequential';
    $('batchShuffle').disabled=locked || ui.selected.size<2;
    const previewGate = locked ? '正在处理其它操作，请稍候。'
      : !ui.selected.size ? '请先勾选至少一个账户，再生成运行计划。'
      : state.configDirty ? '配置有未保存修改，请先在「账户与配置」保存配置。' : '';
    $('batchPreview').disabled=!!previewGate;
    $('batchPreview').title=previewGate || '按当前选择生成运行计划';
    const startGate = locked ? '正在处理其它操作，请稍候。'
      : !ui.plan ? '请先生成运行计划。'
      : state.configDirty ? '配置有未保存修改，请先保存配置。' : '';
    $('batchStart').disabled=!!startGate;
    $('batchStart').title=startGate || '按队列顺序启动';
    // 按钮为什么点不了必须写出来：以前只是变灰，提示还停在「请重新生成分配计划」，
    // 用户只会觉得按钮坏了。原因写在按钮下方的独立行里，不与操作消息抢 batchMsg。
    const gateHost=$('batchGate');
    if(gateHost) gateHost.textContent=previewGate || startGate || '';
    $('batchStop').disabled=!ui.batch.running || state.actionBusy;
    $('refreshAllAccounts').disabled=locked || !state.accounts.length;
    $('batchRefreshSelected').disabled=locked || !ui.selected.size;
    $('batchDownloadLog').disabled=!ui.batchLogJob;
    const selectedAccounts=state.accountSelection?.size || 0;
    $('refreshSelectedAccounts').disabled=locked || !selectedAccounts;
    $('queueSelectedAccounts').disabled=locked || !selectedAccounts;
  }
  window.updateWorkflowControls=workflowControls;
  window.accountSelectionChanged=workflowControls;
  async function pollWorkflows() {
    if(ui.polling)return false;ui.polling=true;const revision=ui.revision;
    try{
      const [batch,refresh]=await Promise.all([status('/api/batch/status'),status('/api/accounts/refresh/status')]);
      if(revision!==ui.revision)return true;
      const finished=Boolean(ui.batch.running && !batch.running);
      const changedBatch=ui.batch.batch_id && batch.batch_id!==ui.batch.batch_id;
      ui.batch=batch;ui.refresh=refresh;
      if(batch.running && !ui.selected.size){ui.selected=new Set((batch.jobs || []).map(job=>job.account_id));renderBatchAccounts();}
      if(changedBatch){ui.logSequence++;ui.batchLogJob='';ui.batchLogBatch='';ui.batchOffset=0;$('batchLog').value='';}
      if(refresh.running)ui.refreshPending=true;
      if(ui.refreshPending && !refresh.running){
        ui.refreshPending=false;renderRefreshResults(refresh);text('accountMsg',refresh.error || refresh.message || '账户资料刷新完成。',Boolean(refresh.error));
        await loadAccounts();
      }else if(refresh.job_id && refresh.job_id!==ui.refreshSeen){renderRefreshResults(refresh);}
      ui.refreshSeen=refresh.job_id || '';
      if(finished){await loadAccounts();text('batchMsg',batch.state==='stopped'?'多账户任务已停止。':batch.state==='failed'?'部分账户执行失败，请查看各账户日志。':'多账户任务已完成。',batch.state==='failed');}
      renderBatch();fillBatchCampuses();setWorkflowsBusy();
      if(!ui.batchLogJob && batch.batch_id && (batch.jobs || []).length)selectBatchLog(batch.jobs[0]);
      await readBatchLog();
      return true;
    }catch(error){text('batchMsg','状态更新失败：'+error.message,true);return false;}
    finally{ui.polling=false;}
  }

  $('historyAccount').addEventListener('change',()=>clearHistory());
  $('historyTerm').addEventListener('change',()=>clearHistory({terms:false,note:'学期已更改，点击查询记录。'}));
  $('historyTermsButton').addEventListener('click',queryTerms);$('historyRecordsButton').addEventListener('click',queryRecords);$('historyExport').addEventListener('click',exportHistory);
  $('editAccountForm').addEventListener('submit',saveAccount);$('cancelEditAccount').addEventListener('click',closeEdit);
  $('refreshAllAccounts').addEventListener('click',()=>refreshAccounts(state.accounts.map(a=>a.id)));
  $('refreshSelectedAccounts').addEventListener('click',()=>refreshAccounts([...(state.accountSelection || [])]));
  $('queueSelectedAccounts').addEventListener('click',()=>{
    if(busy())return;
    const ids=[...ui.selected];for(const id of state.accountSelection || [])if(!ui.selected.has(id))ids.push(id);
    ui.selected=new Set(ids);renderBatchAccounts();invalidateBatch('已加入所选账户，请检查运行队列并生成计划。');chooseTab('p5',true);
  });
  $('batchSelectAll').addEventListener('click',()=>{if(busy())return;ui.selected=new Set([...ui.selected,...state.accounts.map(a=>a.id)]);renderBatchAccounts();invalidateBatch();});
  $('batchSelectNone').addEventListener('click',()=>{if(busy())return;ui.selected.clear();renderBatchAccounts();invalidateBatch();});
  ['batchCampus','batchConcurrency','batchStagger','batchTimeout','batchDryRun','batchSharedDevice','batchRouteConfig','batchConfigSeed','batchSource','batchSeed','batchInterval','batchMin','batchMax'].forEach(id=>$(id).addEventListener('input',()=>invalidateBatch()));
  ['batchScheme','batchMode'].forEach(id=>$(id).addEventListener('change',()=>{batchSchemeUI();invalidateBatch();}));
  $('batchShuffle').addEventListener('click',shuffleQueue);
  batchSchemeUI();
  $('batchRefreshSelected').addEventListener('click',()=>refreshAccounts([...ui.selected]));
  $('batchPreview').addEventListener('click',previewBatch);$('batchStart').addEventListener('click',startBatch);$('batchStop').addEventListener('click',stopBatch);
  $('batchClearLog').addEventListener('click',()=>{$('batchLog').value='';});
  $('batchDownloadLog').addEventListener('click',()=>download($('batchLog').value,'cloudsport-batch-'+safeName(ui.batchLogJob)+'.log','text/plain;charset=utf-8'));
  window.extendedAccountsRendered();syncAccounts();renderBatch();historyControls();
  window.cloudsportRefresh.register('workflows',pollWorkflows);
})();
