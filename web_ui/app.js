'use strict';

const $ = id => document.getElementById(id);
const state = {
  meta: null, accounts: [], currentId: null, accountSelection: new Set(), accountQuery: '', accountFilter: 'all', plan: null, preview: null,
  previewSeq: 0, previewBusy: false, configDirty: false, actionBusy: false,
  run: {running: false, state: 'idle'}, login: {running: false},
  offset: 0, runId: '', loginTarget: null, loginPending: false,
  map: null, refLayer: null, sendLayer: null, mapLoading: false,
  zoom: 1, connected: false, polling: false
};
const sensitive = new Set(['password','token','cipherkey','cipherkeyencrypted','privatekey','md5key','map_key','sign']);
const labels = {
  username:'学号', password:'登录密码', school_name:'学校全称', school_host:'学校服务地址',
  school_id:'学校 ID', school_login_url:'登录接口', yun_host:'云运动服务地址',
  token:'登录 token', device_name:'设备名称', device_id:'Device ID',
  sys_edition:'Android 版本', sys_version:'请求系统版本', uuid:'UUID',
  min_distance:'最低里程', allow_overflow_distance:'允许超出里程',
  cadence_min_offset:'最低步频偏移', cadence_max_offset:'最高步频偏移',
  single_mileage_min_offset:'最低单次里程偏移', single_mileage_max_offset:'最高单次里程偏移',
  min_consume:'最短耗时', max_consume:'最长耗时', strides:'步幅',
  split_count:'每批轨迹点数', exclude_points:'排除轨迹点', app_edition:'App 版本'
};
const primaryKeys = new Set(['school_name','min_distance',
  'allow_overflow_distance','cadence_min_offset','cadence_max_offset','single_mileage_min_offset',
  'single_mileage_max_offset','min_consume','max_consume','strides','split_count','exclude_points']);
const sectionLabels = {Login:'登录账户',User:'设备信息',Yun:'学校与服务',Run:'运行参数'};

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}
function message(id, text, error=false) {
  const node = $(id); node.textContent = text || ''; node.classList.toggle('error',error);
}
function setConnection(ok) {
  state.connected=ok;
  const node=$('connectionStatus');
  const text=ok?'后端已连接':'后端未连接';
  if(node.textContent!==text)node.textContent=text;
  node.classList.toggle('error',!ok);
}
async function api(url, options={}) {
  let response;
  try { response=await fetch(url, {cache:'no-store',...options}); }
  catch (_) { setConnection(false);throw new Error('无法连接本地服务，请确认 WebUI 仍在运行。'); }
  setConnection(true);
  let result;
  try { result=await response.json(); }
  catch (_) { throw new Error('本地服务返回了无法识别的响应。'); }
  if (!response.ok || (result.error && url!=='/api/login/status')) {
    const error=new Error(result.error || '请求失败（HTTP '+response.status+'）');
    error.status=response.status; error.hint=result.window_hint || ''; throw error;
  }
  return result;
}
function post(url, body={}) {
  return api(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
}
function busy() { return state.run.running || state.login.running || state.actionBusy || Boolean(window.cloudsportWorkflowsBusy); }
function updateControls() {
  const locked=busy();
  document.querySelectorAll('[data-mutation],#cfg2 input,#advancedFields input').forEach(node=>node.disabled=locked);
  $('runButton').disabled=locked || state.previewBusy || !state.plan;
  $('stopButton').disabled=!state.run.running || state.actionBusy;
  $('dryRun').disabled=state.run.running || state.actionBusy;
  $('previewButton').disabled=state.previewBusy || state.login.running;
  $('previewButton').textContent=state.previewBusy?'正在生成…':'刷新预览';
  updateAccountSelectionControls();
  window.updateWorkflowControls?.();
}
const panelRoutes = {p0:'overview',p1:'accounts',p2:'routes',p3:'execution',p4:'history',p5:'batch'};
const panelScroll = new Map();
function chooseTab(panel, focus=false, updateHistory=true) {
  if (!Object.hasOwn(panelRoutes,panel)) return;
  const previous=document.querySelector('.pane.on');
  if (previous && previous.id!==panel) panelScroll.set(previous.id,window.scrollY);
  document.querySelectorAll('.tab').forEach(node=>{
    const selected=node.dataset.p===panel;
    node.classList.toggle('on',selected); node.setAttribute('aria-selected',String(selected)); node.tabIndex=selected?0:-1;
    if (selected && focus) node.focus();
  });
  document.querySelectorAll('.pane').forEach(node=>{
    node.classList.toggle('on',node.id===panel);
    node.hidden=node.id!==panel;
  });
  const selected=$('tab'+panel.slice(1));
  $('workspaceTitle').textContent=selected.querySelector('.nav-label').textContent;
  document.title=$('workspaceTitle').textContent+' · 云运动工作台';
  if (updateHistory && location.hash!=='#'+panelRoutes[panel]) history.pushState(null,'','#'+panelRoutes[panel]);
  if (previous?.id!==panel) window.scrollTo({top:panelScroll.get(panel)||0,behavior:'instant'});
  if (panel==='p0') window.dashboardOpened?.();
  if (panel==='p2') requestAnimationFrame(()=>{
    if (state.map) { state.map.invalidateSize(); drawMap(); }
    else drawSvg();
  });
}
function setupTabs() {
  const tabs=[...document.querySelectorAll('.tab')];
  tabs.forEach((node,index)=>{
    node.addEventListener('click',()=>chooseTab(node.dataset.p));
    node.addEventListener('keydown',event=>{
      let next;
      if (['ArrowRight','ArrowDown'].includes(event.key)) next=(index+1)%tabs.length;
      if (['ArrowLeft','ArrowUp'].includes(event.key)) next=(index+tabs.length-1)%tabs.length;
      if (event.key==='Home') next=0;
      if (event.key==='End') next=tabs.length-1;
      if (next!==undefined) { event.preventDefault(); chooseTab(tabs[next].dataset.p,true); }
    });
  });
  document.querySelectorAll('[data-go-panel]').forEach(node=>node.addEventListener('click',()=>{
    chooseTab(node.dataset.goPanel);
    $(node.dataset.goPanel).focus({preventScroll:true});
  }));
  const restoreTab=()=>{
    const panel=Object.entries(panelRoutes).find(([,route])=>'#'+route===location.hash)?.[0];
    if (panel || !location.hash) chooseTab(panel || 'p0',false,false);
  };
  window.addEventListener('hashchange',restoreTab);
  const orientation=()=> $('tabs').setAttribute('aria-orientation',window.matchMedia('(max-width: 767px)').matches?'horizontal':'vertical');
  window.addEventListener('resize',orientation);
  orientation(); restoreTab();
}
function invalidatePreview(text='参数已更改，请刷新预览。') {
  state.previewSeq++; state.plan=null; state.preview=null; state.previewBusy=false;
  $('pvinfo').replaceChildren(el('div','preview-description',text));
  drawMap(); renderCommand(); updateControls();
}
function renderCommand() {
  const plan=state.plan; const dry=$('dryRun').checked;
  $('runCmd').value=plan?'python main.py '+[...(plan.argv||[]),...(dry?(plan.dry||[]):[])].map(shellArg).join(' '):'';
  const note=$('cmdnote'); note.replaceChildren();
  if (!plan) { note.textContent='先在「路线预览」生成路线。改变参数或切换账户后，需要重新预览。'; return; }
  note.append(el('span','',plan.detail || '当前预览对应的执行计划'));
  note.append(el('span','',dry?' ｜ 离线演练：不登录、不发真实请求。':' ｜ 将向服务端发送当前轨迹。'));
  if (state.preview?.warn) note.append(el('span','gate-warn',state.preview.warn));
}
function shellArg(value) {
  const s=String(value);
  return /^[a-zA-Z0-9_./:\\=-]+$/.test(s)?s:'"'+s.replace(/"/g,'\\"')+'"';
}

async function loadAccounts() {
  const data=await api('/api/accounts');
  state.accounts=data.accounts || []; state.currentId=data.current_id || null;
  renderAccounts(); window.extendedAccountsChanged?.(); updateControls();
}
function filteredAccounts() {
  const query=state.accountQuery.trim().toLocaleLowerCase();
  return state.accounts.filter(account=>{
    const session=state.accountFilter==='all' || (state.accountFilter==='saved'?account.has_token:!account.has_token);
    return session && (!query || [account.username,account.name,account.school_name,account.fac_name,account.class_name,account.device_name].some(value=>String(value || '').toLocaleLowerCase().includes(query)));
  });
}
function updateAccountSelectionControls() {
  const visible=filteredAccounts(),selected=visible.filter(a=>state.accountSelection.has(a.id)).length;
  $('accountVisibleCount').textContent='显示 '+visible.length+' / 共 '+state.accounts.length+' 个';
  const hidden=state.accountSelection.size-selected;
  $('accountSelectedCount').textContent='已选 '+state.accountSelection.size+' 个'+(hidden?' · 隐藏 '+hidden+' 个':'');
  $('accountSelectVisible').checked=visible.length>0 && selected===visible.length;
  $('accountSelectVisible').indeterminate=selected>0 && selected<visible.length;
  $('accountSelectVisible').disabled=busy() || !visible.length;
  $('clearAccountSelection').disabled=busy() || !state.accountSelection.size;
  window.accountSelectionChanged?.();
}
function closeAccountMenus() {
  document.querySelectorAll('details.account-menu[open]').forEach(node=>node.open=false);
}
function showAccountForm(dialogId,formId) {
  closeAccountMenus();$(formId).hidden=false;
  if(!$(dialogId).open)$(dialogId).showModal();
}
function hideAccountForm(dialogId,formId) {
  $(formId).hidden=true;if($(dialogId).open)$(dialogId).close();
}
function renderAccounts() {
  const known=new Set(state.accounts.map(a=>a.id));state.accountSelection=new Set([...state.accountSelection].filter(id=>known.has(id)));
  const current=state.accounts.find(a=>a.id===state.currentId),currentBox=$('currentAccount');currentBox.replaceChildren();
  if(current)currentBox.append(el('span','','当前选用'),el('strong','',(current.name?current.name+' · ':'')+current.username),el('span','',current.device_name || '未设置设备'));
  else currentBox.textContent='尚未选用账户。添加或切换账户后可进行单账户运行。';
  const host=$('accountList');host.replaceChildren();
  const visible=filteredAccounts();
  if(!visible.length)host.append(el('div','empty-state',state.accounts.length?'没有匹配的账户，请调整搜索或筛选。':'还没有本地账户。点击「添加账户」开始。'));
  visible.forEach(account=>{
    const active=account.id===state.currentId,card=el('article','account-card'+(active?' current':''));
    card.dataset.accountId=account.id;card.setAttribute('role','listitem');
    const check=el('input','account-select');check.type='checkbox';check.checked=state.accountSelection.has(account.id);check.dataset.mutation='';check.setAttribute('aria-label','选择 '+account.username);
    check.addEventListener('change',()=>{check.checked?state.accountSelection.add(account.id):state.accountSelection.delete(account.id);updateAccountSelectionControls();});
    const identity=el('div','account-identity'),title=el('h3','',account.name || account.username);
    if(active)title.append(el('span','account-badge current','当前选用'));
    identity.append(title,el('p','account-username',account.username),el('span','account-badge'+(account.has_token?'':' pending'),account.has_token?'已保存会话':'待登录'));
    const cloud=el('div','account-cloud');
    if(account.school_name || account.fac_name || account.class_name)cloud.append(el('p','',account.school_name || '—'),el('p','',[account.fac_name,account.class_name].filter(Boolean).join(' · ') || '—'));
    else cloud.append(el('p','','尚未读取云端资料'));
    const device=el('div','account-device');device.append(el('p','',account.device_name || '未记录设备'),el('p','','Android '+(account.sys_edition || '—')),el('p','account-last-used',account.last_used?'上次选用 '+account.last_used:'尚未选用'));
    const actions=el('div','account-actions'),menu=el('details','account-menu'),summary=el('summary','','更多'),menuActions=el('div','account-menu-actions');
    menu.append(summary,menuActions);
    const addAction=(label,cls,fn,parent=actions)=>{const button=el('button','btn '+cls,label);button.type='button';button.dataset.mutation='';button.addEventListener('click',fn);parent.append(button);return button;};
    if(!active)addAction('切换','gray',()=>useAccount(account));
    const signIn=addAction(account.has_token?'重新登录':'登录','gray',()=>openLogin(account));signIn.dataset.accountLogin='';
    const remove=addAction('删除','btn-danger',()=>{menu.open=false;deleteAccount(account);},menuActions);remove.dataset.accountDelete='';
    summary.addEventListener('click',event=>{if(busy()){event.preventDefault();return;}document.querySelectorAll('details.account-menu[open]').forEach(other=>{if(other!==menu)other.open=false;});});
    actions.append(menu);card.append(check,identity,cloud,device,actions);host.append(card);
  });
  window.extendedAccountsRendered?.();updateAccountSelectionControls();
}
function setupAccountManagement() {
  $('accountSearch').addEventListener('input',()=>{state.accountQuery=$('accountSearch').value;renderAccounts();updateControls();});
  $('accountSessionFilter').addEventListener('change',()=>{state.accountFilter=$('accountSessionFilter').value;renderAccounts();updateControls();});
  $('accountSelectVisible').addEventListener('change',()=>{filteredAccounts().forEach(account=>$('accountSelectVisible').checked?state.accountSelection.add(account.id):state.accountSelection.delete(account.id));renderAccounts();updateControls();});
  $('clearAccountSelection').addEventListener('click',()=>{state.accountSelection.clear();renderAccounts();updateControls();});
  const tabs=[$('accountManageTab'),$('accountSettingsTab')];
  function showSection(index,focus=false) {
    tabs.forEach((tab,i)=>{tab.setAttribute('aria-selected',String(i===index));tab.tabIndex=i===index?0:-1;$(tab.getAttribute('aria-controls')).hidden=i!==index;});
    if(focus)tabs[index].focus();
  }
  tabs.forEach((tab,index)=>{
    tab.addEventListener('click',()=>showSection(index));
    tab.addEventListener('keydown',event=>{if(['ArrowLeft','ArrowRight','Home','End'].includes(event.key)){event.preventDefault();showSection(event.key==='Home'?0:event.key==='End'?1:1-index,true);}});
  });
  $('openAddAccount').addEventListener('click',()=>{showAccountForm('addAccountDialog','addAccountForm');$('accountUsername').focus();});
  const closeAdd=()=>{hideAccountForm('addAccountDialog','addAccountForm');$('accountPassword').value='';};
  $('cancelAddAccount').addEventListener('click',closeAdd);
  $('addAccountDialog').addEventListener('cancel',event=>{event.preventDefault();if(!busy())closeAdd();});
  $('loginDialog').addEventListener('cancel',event=>{event.preventDefault();if(!busy())closeLogin();});
  document.addEventListener('click',event=>{if(!event.target.closest('details.account-menu'))closeAccountMenus();});
  document.addEventListener('keydown',event=>{if(event.key==='Escape'){const menu=document.activeElement?.closest('details.account-menu');if(menu?.open){menu.open=false;menu.querySelector('summary').focus();}}});
}
function mayDiscardConfig() {
  return !state.configDirty || window.confirm('配置尚未保存。继续切换会放弃网页中的修改，是否继续？');
}
async function useAccount(account) {
  if (busy() || !mayDiscardConfig()) return;
  await action('accountMsg',async()=>{
    await post('/api/accounts/use',{id:account.id});
    invalidatePreview('已切换账户，请重新预览路线。');
    state.configDirty=false; await Promise.all([loadAccounts(),loadConfig()]);
    message('accountMsg','已切换到 '+account.username+'。');
  });
}
async function deleteAccount(account) {
  if (busy() || !mayDiscardConfig() || !window.confirm('删除本机保存的账户 '+account.username+'？此操作只移除本地记录。')) return;
  await action('accountMsg',async()=>{
    await post('/api/accounts/delete',{id:account.id});
    invalidatePreview('账户列表已更新，请重新预览。');
    if (state.loginTarget===account.id) closeLogin();
    await Promise.all([loadAccounts(),loadConfig()]);
    message('accountMsg','本地账户已删除。');
  });
}
function openLogin(account) {
  if (busy() || !mayDiscardConfig()) return;
  state.loginTarget=account.id;
  $('loginTitle').textContent='登录 '+account.username+(account.name?' · '+account.name:'');
  $('loginPassword').value='';
  $('loginPassword').placeholder=account.has_password?'已保存密码，留空即可使用':'请输入该账户密码';
  $('loginPassword').required=!account.has_password;
  showAccountForm('loginDialog','loginForm'); $('loginForm').dataset.returnFocus=account.id; $('loginPassword').focus();
}
function closeLogin() {
  state.loginTarget=null; $('loginPassword').value=''; hideAccountForm('loginDialog','loginForm');
  const card=[...document.querySelectorAll('.account-card')].find(node=>node.dataset.accountId===$('loginForm').dataset.returnFocus);
  card?.querySelector('[data-account-login]')?.focus({preventScroll:true});
}
async function submitLogin(event) {
  event.preventDefault(); if (busy() || !state.loginTarget) return;
  if (!window.confirm('确认登录该账户？登录会使手机 App 的原会话失效。')) return;
  const body={id:state.loginTarget};
  if ($('loginPassword').value) body.password=$('loginPassword').value;
  $('loginPassword').value='';
  await action('accountMsg',async()=>{
    await post('/api/accounts/login',body);
    state.loginPending=true; state.login.running=true;
    invalidatePreview('正在登录，完成后请重新预览路线。');
    hideAccountForm('loginDialog','loginForm');
    message('accountMsg','正在验证账户与设备，请稍候…');
  });
}
async function addAccount(event) {
  event.preventDefault(); if (busy()) return;
  const form=$('addAccountForm');
  const body=Object.fromEntries(new FormData(form));
  body.username=body.username.trim(); body.name=body.name.trim();
  if (!body.username) { message('accountMsg','请输入学号。',true); return; }
  await action('accountMsg',async()=>{
    try { await post('/api/accounts',body); }
    finally { $('accountPassword').value=''; }
    form.reset(); hideAccountForm('addAccountDialog','addAccountForm');
    await loadAccounts(); message('accountMsg','已添加 '+body.username+'。点击「登录」获取独立会话。');
  });
}
async function action(target,fn) {
  state.actionBusy=true; updateControls();
  try { await fn(); }
  catch (error) { message(target,error.message,true); }
  finally { state.actionBusy=false; updateControls(); }
}

function refreshConfigDirty() {
  // 以前任何一次 input 事件都直接置脏：点进输入框敲一下再删掉、光标移动后回车，
  // 都会让预览/执行被"配置有未保存修改"永久挡住，用户根本不知道自己改了什么。
  // 现在逐个字段和读取时的值比对，改回原值就自动解除。
  const inputs=[...document.querySelectorAll('input[data-sec][data-key]')];
  const dirty=inputs.some(node=>node.value!==(node.dataset.initial ?? ''));
  if (dirty===state.configDirty) return;
  state.configDirty=dirty;
  if (dirty) {
    invalidatePreview('配置有未保存修改。保存后请重新预览。');
    message('cfgmsg','配置有未保存修改。');
  } else {
    message('cfgmsg','已恢复为读取时的配置值，可以继续预览。');
  }
  updateControls();
}
async function loadConfig() {
  const data=await api('/api/config');
  $('cfg2').replaceChildren(); $('advancedFields').replaceChildren();
  let fieldIndex=0;
  for (const [section,values] of Object.entries(data)) {
    for (const advanced of [false,true]) {
      const entries=Object.entries(values).filter(([key])=>primaryKeys.has(key)!==advanced);
      if (!entries.length) continue;
      const fieldset=el('fieldset');
      fieldset.append(el('legend','',(section==='Run'&&!advanced?'本地运行默认值':section==='Yun'&&!advanced?'学校登录设置（共用）':sectionLabels[section] || section)+(advanced?' ['+section+']':'')));
      if(!advanced){const note=el('p','config-group-note',section==='Run'?'本机执行偏好，切换账户不会自动从云端覆盖。':'学校名称用于选择登录服务；地址和 ID 在登录时识别。');fieldset.append(note);}
      entries.forEach(([key,value])=>{
        const id='cfgField'+(++fieldIndex);
        const label=el('label','',labels[key] || key); label.htmlFor=id;
        if (advanced && labels[key]) label.append(el('small','',key));
        const input=el('input','f'); input.id=id; input.dataset.sec=section; input.dataset.key=key;
        input.autocomplete='off'; input.spellcheck=false;
        if (sensitive.has(key.toLowerCase())) input.type='password';
        if (value==='__MASKED__') {
          input.dataset.keep='1'; input.placeholder='已隐藏 · 留空保留原值';
          // Chrome 会忽略 autocomplete=off，把已保存的密码填进 password 框。
          // 密钥字段被填成密码后会一路提交到后端（privatekey 收到「260440」就是这样来的），
          // 所以这里清空并声明 new-password，让浏览器别碰它。
          input.value=''; input.autocomplete='new-password';
        } else input.value=value ?? '';
        input.dataset.initial=input.value;
        input.addEventListener('input',()=>{input.dataset.touched='1';refreshConfigDirty();});
        fieldset.append(label,input);
      });
      $(advanced?'advancedFields':'cfg2').append(fieldset);
    }
  }
  state.configDirty=false; message('cfgmsg','已读取配置 · '+new Date().toLocaleTimeString()); updateControls();
}
async function reloadConfig() {
  if (state.configDirty && !window.confirm('重新读取将放弃尚未保存的修改，是否继续？')) return;
  await action('cfgmsg',async()=>{await loadConfig();invalidatePreview('已重新读取配置，请刷新预览。');});
}
async function saveConfig() {
  if (busy()) return;
  const body={};
  document.querySelectorAll('input[data-sec][data-key]').forEach(input=>{
    body[input.dataset.sec] ||= {};
    // 遮蔽字段只在「用户真的动过」时才提交框里的值。否则浏览器自动填充进来的
    // 内容会被当成新值写盘（privatekey 被填成登录密码就是这么发生的）。
    const isKeep=input.dataset.keep==='1';
    const touched=input.dataset.touched==='1';
    body[input.dataset.sec][input.dataset.key]=(isKeep && (!touched || input.value===''))?'__KEEP__':input.value;
  });
  await action('cfgmsg',async()=>{
    await post('/api/config',body);
    invalidatePreview('配置已保存，请重新预览路线。');
    state.configDirty=false; await Promise.all([loadConfig(),loadAccounts()]);
    message('cfgmsg','配置已保存。');
  });
}
function fillSelect(id,options) {
  const select=$(id); select.replaceChildren();
  options.forEach(value=>{const option=el('option','',value);option.value=value;select.append(option);});
}
function fillTasks() {
  fillSelect('task',state.meta?.campuses[$('campus').value] || []);
}
function fillRouteConfigs() {
  const select=$('routeConfig'), previous=select.value;
  const configs=state.meta?.route_configs || [];
  fillSelect('routeConfig',configs);
  if (configs.includes(previous)) select.value=previous;
  select.disabled=!configs.length;
  if (!configs.length) {
    const option=el('option','','没有可用的本地合成配置');option.value='';select.append(option);
  }
  $('routeConfigHelp').textContent=configs.length
    ?'选择与脚本方法 2 相同的完整配置，沿用参考路线池、几何模式、里程、配速、步频与运动参数。种子留空沿用配置；auto 配置每次刷新可能生成不同路线。填写预览中显示的基础种子可复现该路线。'
    :'未找到本地合成配置。请将配置 JSON 放入 examples/routes 目录（文件名不含 dry），然后刷新页面。';
}
function schemeUI() {
  const scheme=$('scheme').value;
  $('pickBase').hidden=scheme!=='base';
  $('pickConfig').hidden=scheme!=='config';
  $('pickDeform').hidden=scheme!=='deform';
}
function previewQuery() {
  const scheme=$('scheme').value; const query=new URLSearchParams({scheme});
  if (scheme==='base') {
    if (!$('campus').value || !$('task').value) throw new Error('没有可预览的任务表。');
    query.set('campus',$('campus').value); query.set('task',$('task').value);
  } else if (scheme==='config') {
    if (!$('routeConfig').value) throw new Error('没有可用的本地合成配置，请在 examples/routes 中添加配置后刷新页面。');
    const seed=$('configSeed').value.trim();
    if (seed && !/^\d+$/.test(seed)) throw new Error('随机种子必须是非负整数，或留空沿用配置。');
    query.set('config',$('routeConfig').value);
    if (seed) query.set('seed',seed);
  } else {
    const seed=$('deformSeed').value; const interval=$('deformInterval').value;
    if (!seed || !Number.isInteger(Number(seed))) throw new Error('随机种子必须是整数。');
    if (!interval || !Number.isInteger(Number(interval)) || Number(interval)<1) throw new Error('采样间隔必须是大于 0 的整数。');
    const min=$('deformMin').value, max=$('deformMax').value;
    if ((min && Number(min)<0) || (max && Number(max)<0)) throw new Error('里程不能小于 0。');
    if (min && max && Number(min)>Number(max)) throw new Error('最短里程不能大于最长里程。');
    if (!$('srcSel').value) throw new Error('请选择参考底图。');
    query.set('src',$('srcSel').value); query.set('seed',seed); query.set('interval',interval);
    if (min) query.set('min',min); if (max) query.set('max',max);
  }
  return query;
}
let previewInFlight=false, previewPending=false;
async function preview() {
  if(previewInFlight){previewPending=true;return;}
  previewInFlight=true;
  try {await generatePreview();}
  finally {
    previewInFlight=false;
    if(previewPending){previewPending=false;await preview();}
  }
}
async function generatePreview() {
  if (state.login.running) return;
  const sequence=++state.previewSeq;
  state.plan=null; state.preview=null; state.previewBusy=true; renderCommand(); updateControls(); drawMap();
  message('pvinfo','正在生成路线预览…');
  try {
    if (state.configDirty) throw new Error('配置有未保存修改，请先保存配置。');
    const data=await api('/api/routes?'+previewQuery());
    if (sequence!==state.previewSeq) return;
    state.preview=data; state.plan=data.command || null;
    if (state.plan) state.plan.id=state.plan.id || data.plan_id;
    if (!state.plan?.id) throw new Error('服务端未返回执行计划，请重试预览。');
    state.zoom=1; renderMetrics(data); renderCommand(); drawMap();
  } catch(error) {
    if (sequence!==state.previewSeq) return;
    state.plan=null; state.preview=null; message('pvinfo','预览失败：'+error.message+(error.hint?' '+error.hint:''),true); renderCommand(); drawMap();
  } finally {
    if (sequence===state.previewSeq) {state.previewBusy=false; updateControls();}
  }
}
function updateDeformSummary() {
  // 合成参数收进折叠区后，收起状态下也要看得出当前取值，否则用户不敢折叠。
  const host=$('deformTuneSummary'); if (!host) return;
  const seed=$('deformSeed')?.value || '—';
  const interval=$('deformInterval')?.value || '—';
  const min=$('deformMin')?.value, max=$('deformMax')?.value;
  const range=(min||max)?`${min||'不限'}–${max||'不限'} m`:'里程不限';
  host.textContent=`${seed} · ${interval}s · ${range}`;
}

function renderMetrics(data) {
  const host=$('pvinfo'); host.classList.remove('error'); host.replaceChildren();
  if (data.selection) {
    const selection=data.selection, details=el('dl','preview-selection');
    const rows=[['合成配置',selection.config_name],['实际参考路线',selection.source]];
    // 基础种子与本次种子相同是常态，列两行只是重复；不一致时才分开显示。
    if (String(selection.seed ?? '') === String(selection.effective_seed ?? '')) {
      rows.push(['种子',selection.seed]);
    } else {
      rows.push(['基础种子',selection.seed],['本次路线种子',selection.effective_seed]);
    }
    if (selection.geometry_mode && !['deform','source','auto'].includes(selection.geometry_mode)) rows.push(['几何模式',selection.geometry_mode]);
    rows.push(['采样间隔',selection.sample_seconds+' 秒']);
    rows.forEach(([label,value])=>{
      const field=el('div');field.append(el('dt','',label),el('dd','',String(value ?? '—')));details.append(field);
    });
    host.append(details);
  }
  const m=data.metrics;
  if (m) {
    const table=el('table'); const header=el('tr');
    ['参数','参考路线','当前路线'].forEach(value=>header.append(el('th','',value))); table.append(header);
    const val=(v,unit)=>v===null || v===undefined?'—':v+unit;
    [['总里程',val(m.ref_len_km,' km'),val(m.send_len_km,' km')],
     ['配速',val(m.ref_pace,' min/km'),val(m.send_pace,' min/km')],
     ['步频',val(m.ref_cadence,' spm'),val(m.send_cadence,' spm')]].forEach(row=>{
      const tr=el('tr');row.forEach(v=>tr.append(el('td','',v)));table.append(tr);
    });
    host.append(table,el('div','preview-description',m.points+' 点 · 每 '+m.interval_s+' 秒采样 · '+data.send_name));
    if (m.window) host.append(el('div','preview-description','里程区间 '+m.window[0]+'–'+m.window[1]+' m'));
  } else {
    const summary=el('div','preview-summary'); const metric=el('div','metric-primary',String(data.send_km ?? '—'));
    metric.append(el('small','',' km'));summary.append(metric,el('div','preview-description',(data.send || []).length+' 个轨迹点 · 打表回放'));host.append(summary);
    host.append(el('div','preview-description',data.ref_name || ''));
  }
  if (data.note) host.append(el('div','preview-description',data.note));
  if (data.warn) host.append(el('div','gate-warn',data.warn));
}

function svgNode(tag,attrs={}) {
  const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
  Object.entries(attrs).forEach(([key,value])=>node.setAttribute(key,value)); return node;
}
function drawSvg() {
  const svg=$('routeSvg'); svg.replaceChildren();
  if (!state.preview) {
    const text=svgNode('text',{x:500,y:310,'text-anchor':'middle',fill:'currentColor','font-size':17});
    text.textContent='生成预览后将在这里显示路线'; svg.append(text); return;
  }
  const all=[...(state.preview.ref||[]),...(state.preview.send||[])];
  if (!all.length) return;
  const latitude=all.reduce((sum,p)=>sum+p[1],0)/all.length;
  const factor=Math.cos(latitude*Math.PI/180);
  const coords=all.map(p=>[p[0]*factor,p[1]]);
  const xs=coords.map(p=>p[0]),ys=coords.map(p=>p[1]);
  const minX=Math.min(...xs),maxX=Math.max(...xs),minY=Math.min(...ys),maxY=Math.max(...ys);
  const scale=Math.min(850/Math.max(maxX-minX,0.000001),490/Math.max(maxY-minY,0.000001));
  const cx=(minX+maxX)/2,cy=(minY+maxY)/2;
  const project=p=>[(p[0]*factor-cx)*scale+500,310-(p[1]-cy)*scale];
  const group=svgNode('g',{transform:'translate(500 310) scale('+state.zoom+') translate(-500 -310)'});
  const addLine=(points,cls)=>group.append(svgNode('polyline',{points:points.map(p=>project(p).join(',')).join(' '),class:cls}));
  addLine(state.preview.ref||[],'route-reference'); addLine(state.preview.send||[],'route-current');
  const send=state.preview.send||[];
  if (send.length) {
    const first=project(send[0]),last=project(send[send.length-1]);
    group.append(svgNode('circle',{cx:last[0],cy:last[1],r:5,class:'route-end'}),svgNode('circle',{cx:first[0],cy:first[1],r:5,class:'route-start'}));
  }
  svg.append(group);
}
function drawMap() {
  drawSvg();
  if (!state.map) return;
  const data=state.preview;
  state.refLayer.setLatLngs((data?.ref||[]).map(p=>[p[1],p[0]]));
  state.sendLayer.setLatLngs((data?.send||[]).map(p=>[p[1],p[0]]));
  const points=[...(data?.ref||[]),...(data?.send||[])];
  if (points.length) state.map.fitBounds(window.L.latLngBounds(points.map(p=>[p[1],p[0]])).pad(.12));
}
function adjustZoom(delta) {
  if (state.map && !$('onlineMap').hidden) {delta>0?state.map.zoomIn():state.map.zoomOut();return;}
  state.zoom=Math.min(8,Math.max(.5,state.zoom*(delta>0?1.3:1/1.3))); drawSvg();
}
async function toggleOnlineMap() {
  if (state.map) {
    $('onlineMap').hidden=!$('onlineMap').hidden;
    $('onlineMapButton').textContent=$('onlineMap').hidden?'显示在线地图':'显示本地轨迹';
    $('mapMode').textContent=$('onlineMap').hidden?'本地轨迹图 · 无需网络':'在线地图 · 高德底图';
    if (!$('onlineMap').hidden) requestAnimationFrame(()=>{state.map.invalidateSize(); drawMap();});
    return;
  }
  if (state.mapLoading) return;
  state.mapLoading=true; $('onlineMapButton').disabled=true; $('onlineMapButton').textContent='正在加载…';
  try {
    if (!window.L) await new Promise((resolve,reject)=>{
      const css=el('link'); css.rel='stylesheet'; css.href='https://unpkg.com/leaflet@1.9.4/dist/leaflet.css';document.head.append(css);
      const script=el('script');script.src='https://unpkg.com/leaflet@1.9.4/dist/leaflet.js';script.async=true;
      const timeout=setTimeout(()=>{script.remove();reject(new Error('在线地图加载超时，继续使用本地轨迹图。'));},8000);
      script.onload=()=>{clearTimeout(timeout);resolve();};
      script.onerror=()=>{clearTimeout(timeout);script.remove();reject(new Error('在线地图暂不可用，继续使用本地轨迹图。'));};
      document.head.append(script);
    });
    $('onlineMap').hidden=false;
    state.map=window.L.map('onlineMap').setView([31.8,117.2],15);
    window.L.tileLayer('https://webrd0{s}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}',
      {subdomains:['1','2','3','4'],maxNativeZoom:18,maxZoom:20,attribution:'© 高德'}).addTo(state.map).on('tileerror',()=>{$('mapMode').textContent='底图暂不可用 · 可切回本地轨迹';});
    state.refLayer=window.L.polyline([],{color:'var(--route-reference)',dashArray:'6,4',weight:3}).addTo(state.map);
    state.sendLayer=window.L.polyline([],{color:'var(--route-current)',weight:4}).addTo(state.map);
    $('onlineMapButton').textContent='显示本地轨迹';$('mapMode').textContent='在线地图 · 高德底图';drawMap();
  } catch(error) {
    $('onlineMap').hidden=true; $('mapMode').textContent=error.message; $('onlineMapButton').textContent='重试在线地图';
  } finally {state.mapLoading=false;$('onlineMapButton').disabled=false;}
}

async function runMain() {
  if (busy() || !state.plan) return;
  if (state.configDirty) {message('runMsg','请先保存配置并重新预览。',true);return;}
  const dry=$('dryRun').checked;
  if (!dry && !window.confirm('确认以当前账户真实执行预览的这条路线？此操作会向服务端发送数据。')) return;
  await action('runMsg',async()=>{
    try {
      await post('/api/run',{plan_id:state.plan.id,dry_run:dry});
    } catch (error) {
      if (error.status===409) invalidatePreview(error.message);
      throw error;
    }
    message('runMsg',dry?'离线演练已启动。':'执行已启动。');
    state.run.running=true; state.run.state='running'; chooseTab('p3');
    await pollOnce();
  });
}
async function stopMain() {
  if (!state.run.running) return;
  await action('runMsg',async()=>{
    await post('/api/run/kill'); message('runMsg','已请求停止进程。'); await pollOnce();
  });
}
function renderRun() {
  const status=state.run;
  const names={idle:'尚未运行',running:status.dry_run?'离线演练中':'执行中',succeeded:'执行成功',failed:'执行失败',stopped:'已停止'};
  $('runState').dataset.state=status.state || (status.running?'running':'idle');
  $('runState').textContent=names[$('runState').dataset.state] || '尚未运行';
  if (status.returncode!==null && status.returncode!==undefined && !status.running) $('runState').textContent+=' · code '+status.returncode;
  const start=typeof status.started_at==='number'?status.started_at*1000:Date.parse(status.started_at);
  const finish=typeof status.finished_at==='number'?status.finished_at*1000:Date.parse(status.finished_at);
  const elapsed=Number.isFinite(start)?Math.max(0,Math.floor(((Number.isFinite(finish)?finish:Date.now())-start)/1000)):null;
  $('runTime').textContent=elapsed===null?'':'用时 '+Math.floor(elapsed/60)+'分 '+elapsed%60+'秒';
  updateControls();
}
async function pollOnce() {
  if (state.polling) return;
  state.polling=true;
  try {
    const [run,login]=await Promise.all([api('/api/run/status'),api('/api/login/status')]);
    state.run=run; state.login=login;
    if (!state.meta) {
      state.meta=await api('/api/meta');$('projectVersion').textContent='v'+state.meta.version;
      fillSelect('campus',Object.keys(state.meta.campuses));
      fillSelect('srcSel',state.meta.sources || []); fillRouteConfigs(); fillTasks();
    }
    const logs=await api('/api/log?'+new URLSearchParams({offset:String(state.offset),run_id:state.runId}));
    if (logs.reset || (state.runId && logs.run_id!==state.runId)) $('log').value='';
    state.runId=logs.run_id || ''; state.offset=logs.offset ?? state.offset;
    if (logs.text) {
      $('log').value+=logs.text;
      if ($('followLog').checked) $('log').scrollTop=$('log').scrollHeight;
    }
    if (login.running) {state.loginPending=true;message('accountMsg',login.message || '正在登录…');}
    else if (state.loginPending) {
      state.loginPending=false; closeLogin();
      invalidatePreview('登录流程已结束，请重新预览路线。');
      await Promise.all([loadAccounts(),loadConfig()]);
      message('accountMsg',login.error || login.message || '登录流程已结束。',Boolean(login.error));
    }
    renderRun(); setConnection(true);return true;
  } catch(error) { setConnection(false);return false; }
  finally {state.polling=false;}
}
function clearLog() { $('log').value=''; }
function downloadLog() {
  const blob=new Blob([$('log').value],{type:'text/plain;charset=utf-8'});
  const url=URL.createObjectURL(blob); const link=el('a');link.href=url;
  link.download='cloudsport-'+(state.runId || 'log')+'.log';link.click();setTimeout(()=>URL.revokeObjectURL(url),500);
}
async function boot() {
  setupTabs(); setupAccountManagement(); schemeUI(); renderCommand(); updateControls();
  const result=await Promise.allSettled([api('/api/meta').then(meta=>{
    state.meta=meta;$('projectVersion').textContent='v'+meta.version;fillSelect('campus',Object.keys(meta.campuses)); fillSelect('srcSel',meta.sources || []); fillRouteConfigs(); fillTasks();return preview();
  }),loadConfig(),loadAccounts()]);
  result.forEach((item,index)=>{if(item.status==='rejected') message(['pvinfo','cfgmsg','accountMsg'][index],item.reason.message,true);});
  $('saveConfig').addEventListener('click',saveConfig);
  $('reloadConfig').addEventListener('click',reloadConfig);
  $('reloadAccounts').addEventListener('click',()=>action('accountMsg',async()=>{await loadAccounts();message('accountMsg','账户列表已刷新。');}));
  $('addAccountForm').addEventListener('submit',addAccount);
  $('loginForm').addEventListener('submit',submitLogin);
  $('cancelLogin').addEventListener('click',closeLogin);
  $('loginForm').addEventListener('keydown',event=>{
    if(event.key==='Escape' && !busy()){event.preventDefault();closeLogin();}
  });
  $('scheme').addEventListener('change',()=>{schemeUI();invalidatePreview();preview();});
  $('campus').addEventListener('change',()=>{fillTasks();invalidatePreview();preview();});
  ['task','routeConfig','configSeed','srcSel','deformSeed','deformInterval','deformMin','deformMax'].forEach(id=>$(id).addEventListener('input',()=>{updateDeformSummary();invalidatePreview();}));
  ['task','routeConfig','srcSel'].forEach(id=>$(id).addEventListener('change',()=>{invalidatePreview();preview();}));
  $('randomSeed').addEventListener('click',()=>{const values=new Uint32Array(1);crypto.getRandomValues(values);$('deformSeed').value=values[0];updateDeformSummary();invalidatePreview();});
  $('previewButton').addEventListener('click',preview);
  $('dryRun').addEventListener('change',renderCommand);
  $('runButton').addEventListener('click',runMain);
  $('stopButton').addEventListener('click',stopMain);
  $('clearLog').addEventListener('click',clearLog);
  $('downloadLog').addEventListener('click',downloadLog);
  $('onlineMapButton').addEventListener('click',toggleOnlineMap);
  $('zoomIn').addEventListener('click',()=>adjustZoom(1));
  $('zoomOut').addEventListener('click',()=>adjustZoom(-1));
  $('fitMap').addEventListener('click',()=>{state.zoom=1;drawMap();});
  updateDeformSummary();
  window.addEventListener('beforeunload',event=>{if(state.configDirty){event.preventDefault();event.returnValue='';}});
  window.cloudsportRefresh.register('runtime',pollOnce);window.cloudsportRefresh.start();
}
boot().catch(error=>{message('accountMsg',error.message,true);setConnection(false);});
