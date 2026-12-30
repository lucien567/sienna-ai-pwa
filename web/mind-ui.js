// Shared inner-system UI: no model output is inserted as HTML.
const names={"collection.share":"收藏分享","collection.manage":"收藏整理",appointment_enabled:"自主预约",appointment_daily_limit:"每日预约执行次数",appointment_request_limit:"单次唤醒模型请求预算",appointment_daily_request_limit:"每日预约模型请求预算",drives:"驱动力",moods:"情绪",actions:"行动",cross:"交叉促进/抑制",thought_links:"念头反哺",fatigue_links:"疲劳联动",satisfaction_levels:"满足等级",label:"名称",enabled:"启用",initial:"初始值",growth:"每小时增长",retreat:"每小时回落",freeze:"夜间冻结",thought_rate:"反哺系数",color:"颜色",hot:"高情绪过滤",links:"推荐联动",fallback:"兜底方向",stimulus:"兜底幅度",satisfy:"满足系数",inhibit:"抑制系数",stimulate:"刺激量",timezone:"时区",night_start:"夜间开始",night_end:"夜间结束",fatigue_growth:"疲劳增长",fatigue_recovery:"疲劳恢复",high:"高位阈值",low:"回落阈值",max_elapsed_hours:"离线补偿小时",max_effect:"单维刺激上限",round_effect:"整轮刺激上限",max_dimensions:"联动维度上限",max_feels:"每轮感受上限",distill_recent_hours:"补充刺激有效小时",decay_per_hour:"闪念消散/小时",reinforcement:"强化增量",promotion:"晋升阈值",obsession_growth:"执念增长/小时",disappear:"消散阈值",drive_per_hour:"反哺全局系数",capacity:"念头容量",start_hour:"优先窗口开始",end_hour:"优先窗口结束",idle_hours:"静默小时",interval_hours:"梦境间隔小时",daily_limit:"每日上限",decay_enabled:"梦境衰减",decay_hours:"衰减周期小时",floor:"最低权重",initial_weight:"初始权重",conversation_id:"主会话 ID（空为自动）",model_provider:"模型服务商",profile_id:"连接 ID",model:"模型 ID",themes:"梦境基调",decision_interval:"决策间隔分钟",action_cooldown:"行动冷却分钟",request_limit:"单次模型请求预算",daily_request_limit:"每日模型请求预算",allow_night:"夜间行动",proactive_enabled:"主动消息",other_actions_enabled:"其他自主行动",silence_enabled:"静默兜底",enabled_actions:"启用执行器",hooks:"Hook 触发规则",id:"标识",type:"类型",drive:"驱动力",threshold:"状态阈值",action:"行动",delay_minutes:"等待分钟",silence_minutes:"静默分钟",after_silence:"静默触发",expires_minutes:"过期分钟",cooldown_minutes:"冷却分钟",hour:"小时",minute:"分钟",event:"事件",light:"轻度",medium:"中度",full:"充分",chat:"实际交流",read:"阅读",write:"写随记",send_message:"主动消息",schedule:"安排唤醒",reschedule:"修改安排",cancel:"取消安排",silence:"静默兜底",browse:"探索",share:"分享",call:"通话",rest:"休息",breath:"浮现",memory:"记忆关联",thought:"念头变化",fatigue:"疲劳",auto:"模型自主判断",state:"状态",time:"时间",event:"事件",reply:"回复",dream:"梦境",pending:"待触发",running:"执行中",succeeded:"完成",cancelled:"取消",expired:"过期",failed:"失败",empty:"未找到",skipped:"未行动",coalesced:"已合并",flash:"闪念",obsession:"执念",ended:"结束"};
const el=(tag,cls="",text="")=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
function button(text,fn,cls="secondary-button"){const b=el("button",cls,text);b.type="button";b.addEventListener("click",fn);return b;}
function card(title,body,meta){const c=el("article","mind-card");if(title)c.append(el("h4","",title));if(body)c.append(el("div","mind-body",body));if(meta)c.append(el("p","mind-caption",meta));return c;}
function field(label,input,hint=""){const row=el("label","mind-field");row.append(el("span","",label),input);if(hint)row.append(el("small","mind-field-help",hint));return row;}
function meter(label,value){const row=el("div","mind-meter"),p=el("progress");p.max=1;p.value=Number(value)||0;row.append(el("span","",label),el("span","",p.value.toFixed(2)),p);return row;}
const MOOD_PALETTE={warm:"#A3B7C4",sweet:"#C9A7B6",calm:"#A5B8AC",flutter:"#B6A8C6",fire:"#C38C86",hope:"#C1B480",joy:"#D2B380",yearn:"#B99BAA",fresh:"#A0BDB8",rain:"#97A9BD",night:"#9D9AB8",weary:"#A5A8AB",stuffy:"#B5A79B",grit:"#B2AE90",jolt:"#CEA38D",ache:"#BE9AA3",awkward:"#B0A5BB",sour:"#BAB18C",anger:"#B88D88",grieve:"#A3A6B8"};
const DRIVE_PALETTE={explore:"#C6AB78",reflection:"#9CAFA0",social:"#C8B698",intimacy:"#BD8991",duty:"#83A2BB",possess:"#AD95AB",boredom:"#A5AAA9",solitude:"#A6B0C6",attention:"#9BAEB9",share:"#D0A084",grieve:"#929CAD",anger:"#B39891",fatigue:"#A4ADB5"};
const HELP={appointment_enabled:"开启后允许创建和执行预约。关闭时保留待执行预约。",appointment_daily_limit:"每日最多执行的预约次数，0 表示不额外限制。",appointment_request_limit:"单次预约唤醒的模型请求预算，0 表示沿用渠道限制。",appointment_daily_request_limit:"每日预约唤醒累计模型请求预算，0 表示不额外限制。",drives:"每种驱力的初始值、增长与回落。",moods:"情绪标签的显示名称、颜色与可联动方向。",actions:"实际完成行动后，哪些驱力减少或增加。新增名称不等于接通新能力。",cross:"一种驱力变化时，对其他驱力的影响。",thought_links:"念头强度如何反哺相关驱力。",fatigue_links:"模型读取状态时，各驱力关联的疲劳变化量。",initial:"新建驱力时的初始数值（0–1）。",growth:"每小时自然增加的数值；0 表示不随时间增加。",retreat:"进入高位回落时，每小时减少的数值。",freeze:"夜间冻结该驱力的自然变化。",hot:"在不相关的冷话题中，需要更强检索证据才浮现。",links:"可选联动方向，并不代表每次都触发。",fallback:"模型没有指定联动时使用的默认方向。",stimulus:"没有指定联动幅度时使用的默认增量。",satisfy:"行动完成后，原值乘以该系数；0.7 表示减少30%。",inhibit:"连带抑制的倍率；小于1表示降低。",stimulate:"完成行动后增加或减少的数值。",threshold:"达到该数值才符合状态触发条件。",decision_interval:"两次后台模型决策的最短间隔，也用于近期聊天期间暂缓普通驱动力判断。",action_cooldown:"同一行动成功执行后，再次执行该行动的最短间隔。",request_limit:"0 为沿用渠道现有工具循环及超时限制。API 按实际请求计数，Codex 按调用轮次及工具续调预留计数。",daily_request_limit:"统计每日自然自主行动累计模型请求次数，包含初始判断及工具续调（CLI 内部请求未知，按调用轮次及续调预留计数）。不影响普通聊天及独立预约额度。0 为不额外限制每日请求总数。",daily_limit:"每日允许启动的次数上限，不保证每次都会执行。",decay_hours:"梦境权重的衰减周期（小时），不是删除期限。",floor:"梦境权重下降的最低值。",capacity:"同时保留的活跃念头数量上限。",reinforcement:"一次有效强化增加的强度。",promotion:"闪念晋升为执念的强度阈值。",disappear:"低于该强度的闪念结束。",decay_per_hour:"闪念每小时减少的强度。",obsession_growth:"执念每小时增加的强度。",hooks:"可指定能力，也可交由模型选择已启用能力或不行动。每个驱动力持续达标时只触发一次，回落后重新达标可再次触发。",proactive_enabled:"允许自主行动模型发送主动消息。",other_actions_enabled:"允许执行下列已启用的其他行动。",silence_enabled:"长时间没有实际互动时，提供一次自主判断机会。",enabled_actions:"其他自主行动已开启时可用的执行器。",expires_minutes:"超过该时间未执行，意图失效。",delay_minutes:"触发后至少等待多久才可判断。",cooldown_minutes:"同一规则再次触发的最短间隔。",silence_minutes:"距离最近一次真实用户消息的静默时长。",model_provider:"跟随会话或独立指定服务商。",profile_id:"使用的模型连接标识，留空按默认规则。",model:"模型标识，留空使用选定连接的默认值。",timezone:"用于夜间规则、每日限额和做梦时段。"};
export function createMindUI({
 api, headers, formatTime, openLibrary, reloadLibrary,
 refreshModelPickerSettings, renderTextModelSelect, textModelSelection,
 showDialog = dialog => dialog.showModal(), closeDialog = dialog => dialog.close(),
}){
 let registry=null, category="",layer="",section="drives",seq=0,overviewSeq=0,thoughtsSeq=0,actionSection="intents", actionTab="records", feedbackAction="";
 const label=k=>registry?.drives?.[k]?.label||registry?.moods?.[k]?.label||registry?.actions?.[k]?.label||names[k]||k||"想";
 async function request(path,method="GET",body){const r=await fetch(api+"/app/"+path,{method,cache:"no-store",headers:{...headers(),"Content-Type":"application/json"},...(body===undefined?{}:{body:JSON.stringify(body)})});const data=await r.json();if(!r.ok)throw Error(typeof data.detail==="string"?data.detail:data.error||"请求失败");return data;}
 const center=(path,method="GET",body)=>request("memory-center/"+path,method,body);
 const settings=(path,method="GET",body)=>request("settings/"+path,method,body);
 async function loadRegistry(){try{registry=(await settings("drives")).settings;}catch{}return registry;}
 function tabs(root,options,current,change){if(!root)return;root.replaceChildren(...options.map(([v,n])=>button(n,()=>change(v),v===current?"active":"")));}
 function libraryFilters(type, status) {
  function setup(group, selected, change) {
   const buttons = group.querySelectorAll("button");
   function select(value) {
    for (const button of buttons) button.setAttribute("aria-pressed", String(value === button.dataset.filter));
   }
   select(selected);
   for (const button of buttons) button.onclick = () => {
    const value = button.dataset.filter;
    if (value === selected) return;
    selected = value;
    change(value);
    select(value);
    return reloadLibrary();
   };
  }
  setup(type, category, value => category = value);
  setup(status, layer, value => layer = value);
 }
 function settingsTabs(title, options, selected, change) {
  const nav = el("div", "mind-settings-tabs");
  nav.setAttribute("role", "group");
  nav.setAttribute("aria-label", title);
  const buttons = options.map(([key, label]) => {
   const tab = button(label, () => {
    if (key === selected) return;
    selected = key;
    update();
    return change(key);
   }, "");
   return [key, tab];
  });
  function update() {
   for (const [key, tab] of buttons) tab.setAttribute("aria-pressed", String(key === selected));
  }
  update();
  nav.append(...buttons.map(([, tab]) => tab));
  return nav;
 }
 function dayLabel(value){const d=new Date(value);return value&&Number.isFinite(d.getTime())?new Intl.DateTimeFormat("zh-CN",{year:"numeric",month:"long",day:"numeric"}).format(d):"";}
 function moodColor(k){const configured=registry?.moods?.[k]?.color;return configured&&/^#[0-9a-f]{6}$/i.test(configured)&&configured.toUpperCase()!=="#A9BDCC"?configured:MOOD_PALETTE[k]||configured||"#A9BDCC";}
 function direction(k,v){const row=el("div","mind-direction"),p=el("progress");p.max=1;p.value=Number(v)||0;p.style.setProperty("--mind-accent",DRIVE_PALETTE[k]||"#91A9BD");p.setAttribute("aria-label",label(k));row.append(el("span","",label(k)),p,el("span","mind-direction-value",p.value.toFixed(2)));return row;}
 async function overview(){
  const root=document.querySelector("#mindOverview");if(!root)return;
  const requestId=++overviewSeq;
  if(!root.childElementCount)root.replaceChildren(el("p","mind-caption","正在翻开内心…"));
  const results=await Promise.allSettled([loadRegistry(),center("drives"),center("thoughts"),center("library?category=feel&limit=50"),center("library?category=dream&limit=1")]);
  if(requestId!==overviewSeq)return;
  const [,driveResult,thoughtResult,feelResult,dreamResult]=results;
  root.replaceChildren();
  const heading=(title,extra)=>{const row=el("div","mind-section-heading");row.append(el("h3","",title));if(extra)row.append(el("span","",extra));return row;};
  const today=dayLabel(new Date()),feels=feelResult.status==="fulfilled"?(feelResult.value.items||[]).filter(f=>dayLabel(f.occurred_at||f.created_at)===today&&!f.archived):[];
  root.append(heading("此刻地表 · 今天",feelResult.status==="fulfilled"?(feelResult.value.next_cursor?"最近记录 · ":"")+feels.length+" 次感受":"读取失败"));
  if(feels.length){const trail=el("div","mind-trail");for(const f of [...feels].reverse()){const chip=button("",e=>openLibrary(f.id,e.currentTarget),"mind-trail-chip");chip.style.background=moodColor(f.mood);chip.title=label(f.mood)+" · "+formatTime(f.occurred_at||f.created_at);chip.setAttribute("aria-label",chip.title);trail.append(chip);}root.append(trail);}
  else root.append(el("p","mind-page-note",feelResult.status==="fulfilled"?"今天还没有留下感受。":"暂时无法读取情绪记录。"));
  const latest=dreamResult.status==="fulfilled"?dreamResult.value.items?.[0]:null;
  if(latest&&!latest.archived){const preview=button("",e=>openLibrary(latest.id,e.currentTarget),"mind-dream-preview");preview.append(el("span","mind-caption","最近的梦 · "+dayLabel(latest.occurred_at||latest.created_at)),el("span","mind-memory-prose",latest.excerpt||latest.title||"翻开梦境"));root.append(preview);}
  root.append(heading("此刻想要 · Lucien"));
  if(driveResult.status==="fulfilled"){const state=driveResult.value.state||{};
    root.append(heading("想要的方向"));const rows=el("div","mind-directions");for(const [k,v] of Object.entries(state.values||{})){if(registry?.drives?.[k]?.enabled!==false)rows.append(direction(k,v));}rows.append(direction("fatigue",state.fatigue));root.append(rows);
  }else root.append(el("p","mind-page-note","暂时无法读取当前驱力。"));
  root.append(heading("念头池","闪念会散，执念会回来。"));
  if(thoughtResult.status==="fulfilled"){const items=thoughtResult.value.items||[];const ordered=[...items].sort((a,b)=>Number(b.state==="obsession")-Number(a.state==="obsession"));
    for(const t of ordered.slice(0,5)){const c=card(label(t.state)+" · "+label(t.drive),t.body,"强度 "+Number(t.intensity).toFixed(2));c.classList.add("mind-thought-preview");c.dataset.state=t.state;root.append(c);}
    if(!items.length)root.append(el("p","mind-page-note","此刻没有活跃念头。"));
  }else root.append(el("p","mind-page-note","暂时无法读取念头池。"));
 }
 async function thoughts(history=false){const root=document.querySelector("#mindThoughts"),requestId=++thoughtsSeq,nav=el("div","mind-layers mind-thought-tabs"),content=el("div","mind-thought-list");nav.setAttribute("role","group");nav.setAttribute("aria-label","念头状态");tabs(nav,[[false,"活跃念头"],[true,"已结束念头"]],history,v=>thoughts(v));for(const b of nav.querySelectorAll("button"))b.setAttribute("aria-pressed",String(b.className==="active"));root.replaceChildren(nav,el("p","mind-page-note","念头由内心系统自动生成、强化与消散，无需手动结束。"),content);try{await loadRegistry();const data=await center("thoughts?history="+history);if(requestId!==thoughtsSeq)return;for(const t of data.items){const c=card(label(t.drive),t.body,label(t.state)+" · "+formatTime(t.created_at));c.append(meter("强度",t.intensity));const d=el("details","mind-config-section");d.append(el("summary","","演化记录"));d.addEventListener("toggle",async()=>{if(!d.open||d.dataset.loaded)return;try{const r=await center("thoughts/"+t.id+"/history");for(const e of r.items)d.append(el("p","mind-caption",e.event+" · "+Number(e.intensity).toFixed(2)+" · "+formatTime(e.occurred_at)));d.dataset.loaded="1";}catch(e){d.append(el("p","mind-caption",e.message));}});c.append(d);content.append(c);}if(!data.items.length)content.append(el("p","mind-caption mind-thought-empty",history?"暂无已结束念头":"此刻没有活跃念头"));}catch(e){if(requestId===thoughtsSeq)content.append(el("p","mind-caption",e.message));}}
 async function inside(before=null,query=""){const root=document.querySelector("#mindInside");if(!before){root.replaceChildren();const form=el("form","mind-field"),input=el("input"),b=el("button","secondary-button","搜索");input.type="search";input.placeholder="搜索信笺";input.value=query;b.type="submit";form.append(input,b);form.addEventListener("submit",e=>{e.preventDefault();inside(null,input.value);});root.append(form);}try{await loadRegistry();const r=await center("inside?"+new URLSearchParams({query,...(before?{before_id:before}:{})}));for(const x of r.items){const day=dayLabel(x.created_at);if(day&&root.lastElementChild?.dataset.day!==day){const h=el("p","mind-date-heading",day);h.dataset.day=day;root.append(h);}const c=card("Inside · "+label(x.mark),x.body,formatTime(x.created_at));c.dataset.day=day;c.classList.add("mind-letter-paper");root.append(c);}if(r.next_cursor)root.append(button("继续翻阅",e=>{e.currentTarget.remove();inside(r.next_cursor,query);}));if(!before&&!r.items.length)root.append(el("p","mind-caption","还没有信笺。"));}catch(e){root.append(el("p","mind-caption",e.message));}}
 function receiptText(x){const p=x.payload||{};
    const entries=x.action?.startsWith("collection.")?p.items:p.collection_shares;
    if(entries?.length)return entries.map(item=>(item.operation||"收藏 #"+item.id)+" · "+(actionStates[item.status]||item.status)+(item.reason?" · "+item.reason:"")).join("\n");
    if(p.memory_ids)return (x.action==="breath"?"浮现 ":"关联 ")+p.memory_ids.length+" 条记忆";if(p.events)return p.events.map(e=>e.event+" · #"+e.thought_id+" · "+Number(e.intensity).toFixed(2)).join("\n");if(p.effects){
      const lines=p.effects.map(e=>Object.entries(e).filter(([,v])=>v!==0).map(([k,v])=>
        label(k)+" "+(v>0?"+":"")+(Math.abs(v)<.0005?Number(v).toExponential(2):Number(v).toFixed(3))
      ).join(" · ")).filter(Boolean);
      const title=x.action==="drive_feel"?"感受联动":"行动结算";
      return title+" · "+(lines.join("\n")||"状态无明显变化");
    }
    return typeof p.result==="string"?p.result:JSON.stringify(p);}
 let actionFilter="all", actionSeq=0;
 const actionKinds={pending:"pending",running:"pending",deferred:"pending",succeeded:"success",failed:"failed"};
 const actionStates={pending:"待决策",running:"执行中",deferred:"暂缓",scheduled:"已安排唤醒",cancelled_intent:"已取消安排",succeeded:"已完成",failed:"失败",temporary_failure:"暂缓重试",execute:"选择执行",skipped:"未行动",cancelled:"已取消",expired:"已过期",empty:"未找到",coalesced:"已合并",unrecorded:"旧记录"};
 const actionKind=status=>actionKinds[status]||"neutral";
 const actionStatus=(x,type)=>type==="receipts"&&x.action?.startsWith("collection.")&&x.payload?.items?.some(item=>item.status!=="succeeded")?"failed":type==="notes"||type==="receipts"?"succeeded":type==="decisions"?(x.execution?.status||x.status):x.status;
 function actionEntry(title,body,meta,status,fill){
  const d=el("details","mind-action-entry");d.dataset.kind=actionKind(status);
  const s=el("summary","mind-action-summary"),h=el("div","mind-action-heading");
  h.append(el("strong","",title),el("span","mind-action-state",actionStates[status]||label(status)));
  s.append(h,el("span","mind-action-meta mind-action-summary-meta",meta));d.append(s);
  const content=el("div","mind-action-detail");
  if(meta)content.append(el("p","mind-caption",meta));
  if(body)content.append(el("div","mind-body",body));
  if(fill)fill(content);
  d.append(content);return d;
 }
 function actionErrorKey(x,type){
  if(x.status!=="failed")return "";
  const error=type==="intents"?x.result:x.error;if(!error)return "";
  return JSON.stringify([error,...(type==="intents"?[x.action,x.reason,x.trigger?.hook_id,x.conversation_id]:[x.provider_id,x.connection_name||x.provider_host,x.model])]);
 }
 function failureCategory(reason){
  const value=String(reason||"").toLowerCase();
  if(/billing|quota|balance|credit|http 402/.test(value))return "额度或计费异常";
  if(/authentication|invalid_api_key|http 401/.test(value))return "身份验证异常";
  if(/permission|http 403/.test(value))return "权限异常";
  if(/timeout|timed out/.test(value))return "调用超时";
  if(/connection|http 429|http 5|network/.test(value))return "连接或服务异常";
  if(/json|invalid_response|empty_response|incomplete_response/.test(value))return "模型返回异常";
  return "行动判断或执行失败";
 }
 function appendDiagnostics(content,attempts){
  const seconds=ms=>(ms/1000).toFixed(2)+" 秒";
  for(const d of attempts||[]){
   const timing=["实际经过 "+seconds(d.wall_ms),"单调计时 "+seconds(d.elapsed_ms),"差值 "+seconds(d.gap_ms)];
   content.append(el("p","mind-action-meta",timing.join(" · ")));
   if(d.gap_ms>5000)content.append(el("p","mind-caption","疑似系统挂起，也可能是系统时间调整"));
   const stage=({dns:"DNS 解析",connect:"连接被拒绝",disconnect:"连接中断",stream:"响应流中断",websocket:"WebSocket 连接",reconnect:"Codex 重连（具体阶段未知）"})[d.stage];
   const probe=({reachable:"TCP 可达",unreachable:"探测期间 TCP 不可达",pending:"探测未完成"})[d.probe];
   const result=d.retries?("重试 "+d.retries+" 次，"+(d.status==="succeeded"?"模型调用成功":"模型调用未完成")):null;
   if(stage)content.append(el("p","mind-action-meta",[stage,probe,result].filter(Boolean).join(" · ")));
  }
 }
 function appendFailure(content,f){
  if(!f)return;
  content.append(el("p","mind-action-error",failureCategory(f.reason)));
  appendDiagnostics(content,f.diagnostics);
  const rows=[
   ["模型及渠道",[f.model,f.provider,f.connection].filter(Boolean).join(" · ")||"未记录"],
   ["失败阶段",({model_call:"模型调用",decision:"解析或校验决策",execution:"行动执行"})[f.stage]||"未记录"],
   ["自动重试",f.retries==null?"未记录":f.retries+" 次"],
   ["Token 用量",f.usage?JSON.stringify(f.usage):"服务端未返回"],
   ["错误详情",[f.error,f.reason!==f.error?f.reason:null].filter(Boolean).join(" · ")||"未记录"],
   ["兜底结果",f.outcome?.status==="failed"&&!f.outcome?.result?"本次失败，未执行行动":
    [actionStates[f.outcome?.status]||label(f.outcome?.status),f.outcome?.result].filter(Boolean).join(" · ")]
  ];
  for(const [title,value] of rows)content.append(el("p","mind-action-meta",title+" · "+value));
 }
 function runtimeCard(runtime,root){
  root.replaceChildren();
  const state=runtime?.status, header=el("div","mind-runtime-heading");
  const icon=el("span",state==="running"?"mind-runtime-spinner":"mind-runtime-clock");
  icon.setAttribute("aria-hidden","true");
  header.append(icon,el("strong","","下一次计划判断"),el("span","mind-action-meta",({waiting:"等待中",running:"判断中",cooldown:"冷却中",paused:"暂停中",disabled:"已关闭"})[state]||"状态未知"));
  root.append(header);
  const now=Date.now(), seconds=until=>Math.max(0,Math.ceil((Date.parse(until)-now)/1000));
  const duration=n=>Math.floor(n/60)+" 分 "+String(n%60).padStart(2,"0")+" 秒";
  const cooling=(runtime?.cooldowns||[]).filter(c=>seconds(c.available_at)>0);
  const next=runtime?.next_at;
  root.append(el("div","mind-runtime-count",state==="running"?"正在判断…":
   next&&seconds(next)>0?duration(seconds(next)):
   state==="cooldown"&&cooling.length?duration(Math.min(...cooling.map(c=>seconds(c.available_at)))):runtime?.due?"等待后台调度":"等待触发条件"));
  if(runtime?.due)root.append(el("p","mind-action-meta","已达到最早判断时间，等待后台调度"));
  if(next)root.append(el("p","mind-action-meta","最早计划判断 · "+formatTime(next)));
  if(runtime?.reason)root.append(el("p","mind-action-meta",(next||runtime.due?"预计触发原因 · ":"")+runtime.reason));
  if(runtime?.scheduled)root.append(el("p","mind-action-meta","意图 #"+runtime.scheduled.id+" · 计划唤醒 "+formatTime(runtime.scheduled.earliest_at)));
  for(const item of cooling){
   const left=seconds(item.available_at);
   root.append(el("p","mind-action-meta",label(item.action)+"冷却 · "+(state==="cooldown"&&!next&&cooling.length===1?"":duration(left)+" · ")+"预计 "+formatTime(item.available_at)+" 解除"));
   if(runtime.cooldown_total_seconds>0){
    const bar=el("progress","mind-runtime-progress");bar.max=runtime.cooldown_total_seconds;bar.value=Math.max(0,bar.max-left);bar.setAttribute("aria-label",label(item.action)+"冷却进度");root.append(bar);
   }
  }
  root.append(el("p","mind-action-meta","计划时间仅为模型判断机会，是否行动由届时判断决定。"));
 }
 async function actions(){
  const root=document.querySelector("#mindActions"),requestId=++actionSeq;
  root.replaceChildren(el("p","mind-caption","正在读取行动…"));
  const sections=[["intents","意图","created_at"],["decisions","模型决策","occurred_at"],["notes","随记","created_at"],["receipts","实际执行回执","created_at"]];
  let config = null, configError = "", busy = false, loadError = "", loadingMore = false;
  const [data, prefs] = await Promise.allSettled([center("actions"), settings("inner-actions")]);
  if (requestId !== actionSeq) return;
  const records = data.status === "fulfilled" ? data.value : {};
  if (data.status === "rejected") loadError = "读取失败：" + data.reason.message;
  if (prefs.status === "fulfilled") config = prefs.value.settings;
  else configError = prefs.reason.message;
  const runtime=el("section","mind-runtime");
  let lastRefresh=Date.now(), refreshing=false;
  async function refreshRuntime(){
   if(refreshing)return;refreshing=true;lastRefresh=Date.now();
   try{records.runtime=await center("actions/status");}catch{records.runtime=null;}
   finally{refreshing=false;if(requestId===actionSeq)runtimeCard(records.runtime,runtime);}
  }
  runtimeCard(records.runtime,runtime);
  const controls=el("section","mind-action-control"),status=el("p","mind-action-meta"),toggle=el("input");
  toggle.type="checkbox";toggle.className="pill-switch";toggle.setAttribute("role","switch");toggle.setAttribute("aria-label","自主行动总开关");
  const quota=el("p","mind-action-quota"),usage=el("p","mind-action-meta"),notice=el("p","mind-action-meta");notice.setAttribute("role","status");
  const switchRow = el("div", "mind-action-switch");
  switchRow.append(field("自主行动", toggle), status);
  controls.append(switchRow, quota, usage, el("p","mind-action-meta","关闭后暂停后台判断和聊天中的自主行动。主动消息、其他行动及静默兜底可在详细设置中独立配置。失败、超时和暂缓后的再次判断均计入今日额度。"), notice);
  function updateControls(){
   toggle.checked=config?.enabled===true;toggle.disabled=busy||!config;
   status.textContent=config?(config.enabled?"已启用":"已暂停"):"无法读取开关";notice.textContent=configError;
   const u=records.background_usage;
   usage.textContent=u?"今日后台模型请求 "+u.requests+(u.cli_turns?"（含 CLI 调用 "+u.cli_turns+" 次，内部请求数未知）":"")+
    " · 已报告费用 "+(u.reported_cost_usd==null?"未知":"$"+u.reported_cost_usd.toFixed(6))+
    (u.cost_reported<u.requests?"（部分调用未报告金额）":""):"";
   if(u?.hook)usage.textContent+=" · 今日自主行动预算用量 "+(u.hook.requests+u.hook.continuation_reservations)+(config?.daily_request_limit?" / "+config.daily_request_limit:"");
   const q=records.quota;quota.textContent=q?"今日判断 "+q.used+" / "+q.limit+" · "+formatTime(q.resets_at)+" 重置":"暂时无法读取今日额度";
  }
  toggle.addEventListener("change",async()=>{
   if(busy||!config)return;
   const wanted=toggle.checked;busy=true;configError="正在保存…";updateControls();
   try{config=(await settings("inner-actions","PUT",{enabled:wanted})).settings;configError="已保存";}
   catch(error){configError="保存未确认："+error.message;try{config=(await settings("inner-actions")).settings;}catch{config=null;}}
   finally{busy=false;updateControls();await refreshRuntime();}
  });
  updateControls();
  const filters=el("div","mind-action-filters"),list=el("div","mind-action-list"),expanded=new Map();
  filters.setAttribute("role","group");filters.setAttribute("aria-label","行动状态筛选");
  const filterButtons=[["all","全部"],["success","完成"],["pending","待处理"],["failed","失败"],["neutral","未行动等"]].map(([v,title])=>{const b=button(title,()=>{actionFilter=v;render();},"mind-action-filter");b.dataset.kind=v;return b;});
  const categories=el("div","mind-action-categories");categories.setAttribute("role","group");categories.setAttribute("aria-label","行动记录分类");
  const categoryButtons=sections.map(([v,title])=>{const b=button(title,()=>{actionSection=v;render();},"mind-action-category");b.dataset.section=v;return b;});
  categories.append(...categoryButtons);
  filters.append(...filterButtons);
  const journal = el("section", "mind-action-journal");
  journal.append(runtime, categories, filters, list);
  const editor = el("section", "mind-settings-editor");
  const appointments = el("section","mind-action-list");
  async function loadAppointments(){
   appointments.replaceChildren(el("p","mind-caption","正在读取预约…"));
   try{
    const data=await center("appointments");
    appointments.replaceChildren(el("p","mind-action-meta","今日执行 "+data.used+" · 预约模型请求 "+(data.model_requests.requests+data.model_requests.continuation_reservations)));
    for(const item of data.items){
     appointments.append(actionEntry("#"+item.id+" · "+(item.kind==="wake"?"到期唤醒":"定时交付"),
      [item.context,item.body,JSON.parse(item.attachments).map(a=>a.name).join("、"),item.result].filter(Boolean).join("\n"),formatTime(item.due_at),item.status,content=>{
       for(const image of JSON.parse(item.attachments)){
        const picture=el("img");picture.loading="lazy";picture.src=image.url;picture.alt=image.name||"预约图片";picture.style.maxWidth="100%";content.append(picture);
       }
       if(item.status==="pending"){
        const input=el("input");input.type="datetime-local";
        input.value=new Date(Date.parse(item.due_at)-new Date(item.due_at).getTimezoneOffset()*60000).toISOString().slice(0,16);
        const change=async(operation,body)=>{try{await center("appointments/"+item.id+"/"+operation,"POST",body);await loadAppointments();}catch(error){content.append(el("p","mind-caption",error.message));}};
        content.append(input,button("改期",()=>change("update",{due_at:new Date(input.value).toISOString()})),button("取消预约",()=>change("cancel",{})));
       }
      }));
    }
    if(!data.items.length)appointments.append(el("p","mind-caption","暂无预约"));
   }catch(error){appointments.replaceChildren(el("p","mind-caption",error.message));}
  }
  let editing = false;
  function showTab(tab) {
   actionTab = tab;
   journal.hidden = tab !== "records";
   editor.hidden = tab !== "settings";
   appointments.hidden = tab !== "appointments";
   if(!appointments.hidden)loadAppointments();
   if (editor.hidden || editing) return;
   editing = true;
   return settingsEditor(editor, "inner-actions", () => requestId === actionSeq, {
    initial: prefs.status === "fulfilled" ? prefs.value : undefined,
    onSaved: async () => {
     try {
      const params = new URLSearchParams(sections.map(([key]) => ["before_" + key, "0"]));
      const latest=await center("actions?" + params);records.quota=latest.quota;records.background_usage=latest.background_usage;
      if (requestId === actionSeq) {updateControls();await refreshRuntime();}
     } catch { /* Keep the last reported quota when the refresh fails. */ }
    },
   });
  }
  const nav = settingsTabs("行动与意图", [["records", "运行记录"], ["appointments", "自主预约"], ["settings", "详细设置"]], actionTab, showTab);
  root.replaceChildren(controls, nav, journal, appointments, editor);
  if(runtime.isConnected){
   const timer=setInterval(()=>{
    if(requestId!==actionSeq||!runtime.isConnected){clearInterval(timer);return;}
    if(!journal.hidden && runtime.getClientRects().length){
     runtimeCard(records.runtime,runtime);
     const deadlines=[records.runtime?.next_at,...(records.runtime?.cooldowns||[]).map(c=>c.available_at)];
     if(Date.now()-lastRefresh>=15000||deadlines.some(t=>Date.parse(t)>lastRefresh&&Date.parse(t)<=Date.now()))refreshRuntime();
    }
   },1000);
  }
  function makeEntry(x,type){
   if(type==="intents")return actionEntry("#"+x.id+" · "+label(x.action),[x.reason,x.topic,x.failure?null:x.result].filter(Boolean).join("\n"),[x.failure?failureCategory(x.failure.reason):null,formatTime(x.created_at)].filter(Boolean).join(" · "),x.status,content=>{
    appendFailure(content,x.failure);
    if(x.earliest_at)content.append(el("p","mind-caption","计划唤醒 "+formatTime(x.earliest_at)));
    if(x.expires_at)content.append(el("p","mind-caption","到期 "+formatTime(x.expires_at)));
    if(x.status==="pending")content.append(button("取消意图",async e=>{e.currentTarget.disabled=true;try{await center("actions/"+x.id+"/cancel","POST");actions();}catch(error){e.currentTarget.disabled=false;content.append(el("p","mind-caption",error.message));}}));
   });
   if(type==="decisions")return actionEntry("意图 #"+x.intent_id+" · "+(actionStates[x.status]||label(x.status)),[x.reason,x.failure?null:x.error].filter(Boolean).join("\n"),[x.failure?failureCategory(x.failure.reason):null,formatTime(x.occurred_at),x.provider_id,x.connection_name||x.provider_host,x.model].filter(Boolean).join(" · "),actionStatus(x,type),content=>{
    appendFailure(content,x.failure);
    if(!x.failure)appendDiagnostics(content,x.diagnostics);
    if(x.model_requests){
     const r=x.model_requests;
     content.append(el("p","mind-caption","模型请求 "+r.requests+(r.cli_turns?"（CLI 调用 "+r.cli_turns+" 次，内部请求数未知）":"")+
      (r.continuation_reservations?" · 工具续调预留 "+r.continuation_reservations:"")));
    }
    for(const call of x.capability_calls||[]){
     const detail=el("details","mind-config-section");
     detail.append(el("summary","",call.operation+" · "+label(call.status)),el("pre","memory-text",JSON.stringify(call.result,null,2)));
     content.append(detail);
    }
    for(const job of x.visual_jobs||[])content.append(el("p","mind-caption","生图 "+job.id+" · "+label(job.status)+(job.error?" · "+job.error:"")));
    if(x.execution)content.append(el("p","mind-caption","执行结果 · "+label(x.execution.status)+" · "+(x.execution.result||"")));
    if(x.target_intent_id && x.target_intent_id!==x.intent_id)content.append(el("p","mind-caption","操作意图 #"+x.target_intent_id));
    if(x.deferred_until)content.append(el("p","mind-caption","最早再次判断 "+formatTime(x.deferred_until)));
    if(x.codex_reconnect_notices)content.append(el("p","mind-caption","Codex 重连通知："+x.codex_reconnect_notices));
    if(!x.failure && x.usage)content.append(el("pre","memory-text",JSON.stringify(x.usage,null,2)));else if(!x.failure)content.append(el("p","mind-caption","Token 用量：服务端未返回"));
    if(x.response_excerpt && !x.failure)content.append(el("pre","memory-text",x.response_excerpt));
   });
   const entry=actionEntry(type==="notes"?"随记":label(x.action),type==="notes"?x.body:receiptText(x),formatTime(x.created_at),actionStatus(x,type));
   return entry;
  }
  function appendRows(parent,rows,type,dateField){
   for(let i=0;i<rows.length;){
    const key=actionErrorKey(rows[i],type);let j=i+1;
    if(key)while(j<rows.length&&rows[j-1].id-rows[j].id===1&&actionErrorKey(rows[j],type)===key)j++;
    if(j-i>1){
     const group=el("details","mind-action-entry mind-action-repeat");group.dataset.kind="failed";
     const s=el("summary","mind-action-summary"),h=el("div","mind-action-heading");
     h.append(el("strong","","重复调用失败"),el("span","mind-action-state","×"+(j-i)));
     s.append(h,el("span","mind-action-meta",formatTime(rows[j-1][dateField])+" — "+formatTime(rows[i][dateField])),el("span","mind-action-meta",type==="intents"?rows[i].result:rows[i].error));group.append(s);
     const inner=el("div","mind-action-detail");for(const x of rows.slice(i,j))inner.append(makeEntry(x,type));group.append(inner);parent.append(group);
    }else parent.append(makeEntry(rows[i],type));
    i=j;
   }
  }
  let notesReader=null, loadingNotes=false, notesError="";
  async function loadOlderNotes(){
   if(loadingNotes||!records.next_cursors?.notes)return;
   loadingNotes=true;notesError="";
   notesReader.update(records.notes||[],{loading:true});
   try{
    while(requestId===actionSeq&&actionSection==="notes"&&records.next_cursors.notes){
     const more=await center("actions?"+new URLSearchParams({before_intents:0,before_decisions:0,before_receipts:0,before_notes:records.next_cursors.notes}));
     if(requestId!==actionSeq)return;
     const seen=new Set(records.notes.map(note=>note.id));
     records.notes.push(...more.notes.filter(note=>!seen.has(note.id)));
     records.next_cursors.notes=more.next_cursors.notes;
    }
   }catch(error){notesError="读取失败："+error.message;}
   finally{
    loadingNotes=false;
    if(requestId===actionSeq&&actionSection==="notes")render();
   }
  }
  function render(){
   categoryButtons.forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.section===actionSection)));
   filterButtons.forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.kind===actionFilter)));
   filters.hidden=runtime.hidden=actionSection==="notes";
   if(actionSection==="notes"){
    notesReader ||= createNotesReader({showDialog,closeDialog});
    if(notesReader.root.parentNode!==list)list.replaceChildren(notesReader.root);
    list.querySelector(".notes-load-retry")?.remove();
    notesReader.update(records.notes||[],{loading:loadingNotes,error:notesError||loadError});
    if(!notesError)loadOlderNotes();
    else list.append(button("继续读取更早随记",loadOlderNotes,"secondary-button notes-load-retry"));
    return;
   }
   list.replaceChildren();
   const today=dayLabel(new Date());
   for(const [type,title,dateField] of sections){
    if(type!==actionSection)continue;
    const rows=(records[type]||[]).filter(x=>actionFilter==="all"||actionKind(actionStatus(x,type))===actionFilter);
    if(!rows.length&&actionFilter!=="all")continue;
    const area=el("section","mind-action-section");area.append(el("h3","mind-action-section-title",title+" · "+rows.length));
    const groups=new Map();
    for(const x of rows){const day=dayLabel(x[dateField])||"未知日期";if(!groups.has(day))groups.set(day,[]);groups.get(day).push(x);}
    for(const [day,items] of groups){
     const d=el("details","mind-action-day"),key=type+":"+day;
     const pending = type === "intents" && items.some(item => ["pending", "running"].includes(item.status));
     d.open=expanded.get(key) ?? (day===today || pending);
     const s=el("summary","mind-action-date");s.append(el("strong","",day===today?"今天 · "+day:day),el("span","",items.length+" 条"));d.append(s);
     const inner=el("div","mind-action-day-body");appendRows(inner,items,type,dateField);d.append(inner);
     d.addEventListener("toggle",()=>{if(d.isConnected)expanded.set(key,d.open);});area.append(d);
    }
    if(!rows.length)area.append(el("p","mind-caption","暂无记录"));list.append(area);
   }
   if(!list.childElementCount)list.append(el("p","mind-caption","已加载记录中暂无此状态。"));
   if(loadError)list.append(el("p","mind-caption",loadError));
   if(Object.values(records.next_cursors||{}).some(v=>v!=null)){
    const moreButton=button(loadingMore?"正在读取…":"继续翻阅更早记录",async e=>{
     if(loadingMore)return;loadingMore=true;loadError="";e.currentTarget.disabled=true;
     const params=new URLSearchParams();for(const [type] of sections)params.set("before_"+type,String(records.next_cursors[type]??0));
     try{const more=await center("actions?"+params);if(requestId!==actionSeq)return;
      for(const [type] of sections){const seen=new Set((records[type]||[]).map(x=>x.id));records[type].push(...(more[type]||[]).filter(x=>!seen.has(x.id)));}
      records.next_cursors=more.next_cursors;records.quota=more.quota;records.background_usage=more.background_usage;updateControls();
     }catch(error){loadError="读取失败："+error.message;}finally{loadingMore=false;}
     if(requestId===actionSeq)render();
    });moreButton.disabled=loadingMore;list.append(moreButton);
   }
  }
  render();
  await showTab(actionTab);
 }
 function insideCard(x, { chat = false } = {}) {
  const details = el("details", chat ? "mind-inside mind-inside-chat" : "mind-inside");
  const summary = el("summary", "", chat ? "" : "Inside · " + label(x.mark));
  if (chat) {
   summary.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.2 3.8a6 6 0 0 0-8.5 0L3 12.5V21h8.5l8.7-8.7a6 6 0 0 0 0-8.5ZM3 21 16 8m.5 7H9"/></svg>';
   summary.append(el("span", "", "未说出口的话"));
  }
  details.append(summary);
  if (chat) details.append(el("small", "mind-inside-mood", label(x.mark)));
  details.append(el("p", "", x.body));
  return details;
 }
 function actionFooter(message) {
  const footer = el("details", "mind-action-footer");
  footer.append(el("summary", "", "Action"));
  let refresh, loading = false;

  function show(lines) {
   footer.querySelectorAll("p").forEach(node => node.remove());
   for (const line of lines) footer.append(el("p", "mind-caption", line));
  }

  async function load() {
   if (!footer.open || footer.dataset.loaded || loading) return;
   loading = true;
   try {
    const result = await center("actions/reply/" + message.id);
    if (!footer.open) return;
    if (result.settling) {
     show(["操作回执结算中…"]);
     refresh = setTimeout(() => {
      if (footer.isConnected) return load();
     }, 500);
     return;
    }
    show(result.items.length ? result.items.map(receiptText) : ["暂无已记录的操作"]);
    if (result.items.length) footer.dataset.loaded = "1";
   } catch (error) {
    if (footer.open) show([error.message]);
   } finally {
    loading = false;
   }
  }

  footer.addEventListener("toggle", () => {
   if (refresh !== undefined) clearTimeout(refresh);
   return load();
  });
  return footer;
 }
 function select(values,current,change,optionLabel=v=>v===""?"无":label(v)){const n=el("select");for(const v of values){const o=el("option","",optionLabel(v??""));o.value=v??"";n.append(o);}n.value=current??"";n.addEventListener("change",()=>change(n.value));return n;}
 function edit(obj, key, path, render, numericDrafts, group, labelOverride) {
  const value = obj[key], parent = path.at(-1), name = labelOverride || label(key);
  if (Array.isArray(value)) {
   const area = group || el("details", "mind-config-section");
   if (!group) area.append(el("summary", "", name + " · " + value.length));
   if (HELP[key]) area.append(el("p", "mind-field-help", HELP[key]));
   const choices = key === "links" ? [...Object.keys(registry?.drives || {}), "fatigue"] : key === "enabled_actions" ? ["write"] : [];
   const pills = el("div", "mind-choice-pills");
   for (const choice of choices) {
    const pill = button(label(choice), () => {
     const index = value.indexOf(choice);
     if (index < 0) value.push(choice);
     else value.splice(index, 1);
     pill.setAttribute("aria-pressed", String(value.includes(choice)));
     if (key === "links") {
      if (obj.fallback && !value.includes(obj.fallback)) obj.fallback = null;
      render();
     }
    }, "mind-choice-pill");
    pill.setAttribute("aria-pressed", String(value.includes(choice)));
    pills.append(pill);
   }
   area.append(pills);
   return area;
  }
  if (value && typeof value === "object") {
   const rootMap = path.length === 0 && ["drives", "moods", "actions"].includes(key);
   const actionPicker = rootMap && key === "actions";
   const area = group || (actionPicker ? el("div", "") : el("details", "mind-config-section"));
   if (!group && !actionPicker) area.append(el("summary", "", name));
   if (HELP[key]) area.append(el("p", "mind-field-help", HELP[key]));
   const links = ["cross", "thought_links", "fatigue_links", "themes", "satisfy", "inhibit", "stimulate"].includes(key)
    || ["cross", "thought_links"].includes(parent);
   const keys = Object.keys(value);
   if (actionPicker && keys.length) {
    if (!keys.includes(feedbackAction)) feedbackAction = keys[0];
    area.append(field("行动", select(keys, feedbackAction, action => { feedbackAction = action; render(); })));
   }
   for (const id of actionPicker && keys.length ? [feedbackAction] : keys) {
    if (actionPicker) {
     edit(value, id, [...path, key], render, numericDrafts, area);
     continue;
    }
    const child = edit(value, id, [...path, key], render, numericDrafts);
    if (links && !rootMap) {
     const row = el("div", "mind-setting-link");
     const remove = button("解除", () => { delete value[id]; render(); }, "secondary-button mind-setting-remove");
     remove.setAttribute("aria-label", "解除 " + label(id));
     row.append(child, remove);
     area.append(row);
    } else area.append(child);
   }
   if (rootMap) {
    const id = el("input"), title = el("input"), row = el("div", "mind-setting-add");
    id.placeholder = "英文标识";
    title.placeholder = "显示名称";
    id.setAttribute("aria-label", "英文标识");
    title.setAttribute("aria-label", "显示名称");
    row.append(id, title, button("添加", () => {
     const fieldId = id.value.trim();
     if (!/^[a-z][a-z0-9_]{0,31}$/.test(fieldId) || fieldId in value || !title.value.trim()) {
      id.setCustomValidity("请输入未使用的英文标识及名称");
      id.reportValidity();
      return;
     }
     const base = { label: title.value.trim() };
     value[fieldId] = key === "drives" ? {...base,enabled:true,initial:.2,growth:0,retreat:.05,freeze:false,thought_rate:.03}
      : key === "moods" ? {...base,enabled:true,color:"#a9bdcc",hot:false,links:[],fallback:null,stimulus:.03}
      : {...base,satisfy:{},inhibit:{},stimulate:{}};
     if (actionPicker) feedbackAction = fieldId;
     render();
    }));
    area.append(row);
   } else if (links) {
    const effects = ["satisfy", "inhibit", "stimulate"];
    const allowed = [...Object.keys(registry?.drives || {}), ...(effects.includes(key) ? ["fatigue"] : [])]
     .filter(id => !(id in value));
    if (allowed.length) {
     let target = allowed[0];
     const row = el("div", "mind-setting-link");
     const picker = select(allowed, target, id => target = id);
     picker.setAttribute("aria-label", "联动目标");
     row.append(picker, button("添加联动", () => {
      value[target] = ["cross", "thought_links"].includes(key) ? {} : key === "themes" ? ""
       : key === "satisfy" || key === "inhibit" ? .9 : key === "stimulate" ? .03 : .1;
      render();
     }));
     area.append(row);
    }
   }
   return area;
  }
  const choices = key === "fallback" ? [null, ...(obj.links || [])]
   : key === "model_provider" ? ["follow", "codex", "claude_code_cli", "anthropic_compatible", "openai_compatible"] : null;
  if (choices) return field(name, select(choices, value, selection => {
   obj[key] = selection === "" ? null : selection;
  }), HELP[key]);
  const input = el("input");
  input.type = typeof value === "boolean" ? "checkbox" : key === "color" ? "color" : "text";
  if (typeof value === "number") {
   // Keep the native text editor and decimal keyboard usable through an empty
   // value or an unfinished negative/decimal number. The config stays numeric.
   input.inputMode = "decimal";
   input.autocomplete = "off";
   input.dataset.numeric = "";
   if (!numericDrafts.has(obj)) numericDrafts.set(obj, new Map());
   const drafts = numericDrafts.get(obj);
   input.value = drafts.get(key) ?? String(value);
   input.addEventListener("input", () => drafts.set(key, input.value));
  } else if (input.type === "checkbox") {
   input.checked = value;
   input.className = "pill-switch";
   input.setAttribute("role", "switch");
   input.addEventListener("input", () => obj[key] = input.checked);
  } else {
   input.value = value ?? "";
   input.addEventListener("input", () => obj[key] = input.value);
  }
  return field(name, input, HELP[key]);
 }

 const modelKeys = ["model_provider", "profile_id", "model"];
 const settingsGroups = {
  drives: [
   ["drives", "驱动力", ["drives"]],
   ["moods", "情绪", ["moods"]],
   ["actions", "行动反馈", ["actions", "satisfaction_levels"]],
   ["links", "联动规则", ["cross", "thought_links", "fatigue_links"]],
   ["night", "时区与夜间", ["timezone", "night_start", "night_end"]],
   ["limits", "疲劳与计算边界", ["fatigue_growth", "fatigue_recovery", "high", "low", "max_elapsed_hours", "max_effect", "round_effect", "max_dimensions", "max_feels", "distill_recent_hours"]],
  ],
  thoughts: [
   ["growth", "生成与演化", ["initial", "reinforcement", "promotion", "decay_per_hour", "obsession_growth", "disappear"]],
   ["limits", "容量与反哺", ["capacity", "drive_per_hour"]],
  ],
  dreams: [
   ["schedule", "自动梦境", ["enabled", "timezone", "start_hour", "end_hour", "idle_hours"]],
   ["model", "会话与模型", ["conversation_id", ...modelKeys]],
   ["growth", "梦境权重", ["decay_enabled", "decay_hours", "floor", "initial_weight"]],
   ["moods", "主题联动", ["themes"]],
  ],
  "inner-actions": [
   ["actions", "行动权限", ["proactive_enabled", "other_actions_enabled", "enabled_actions"]],
   ["limits", "频率与额度", ["decision_interval", "action_cooldown", "daily_limit", "request_limit", "daily_request_limit"]],
   ["appointments", "自主预约", ["appointment_enabled", "appointment_daily_limit", "appointment_request_limit", "appointment_daily_request_limit"]],
   ["schedule", "静默兜底", ["silence_enabled", "silence_minutes"]],
   ["night", "夜间规则", ["allow_night", "timezone", "night_start", "night_end"]],
   ["advanced", "模型与会话", ["conversation_id", ...modelKeys]],
  ],
 };

 function renderSettingsGroups(area, selected, data, render, numericDrafts, conversations) {
  const groups = settingsGroups[selected];
  const known = new Set(groups.flatMap(([, , keys]) => keys));
  const extra = Object.keys(data).filter(key => !known.has(key));
  for (const [kind, title, keys] of [...groups, ["other", "其他参数", extra]]) {
   const fields = keys.filter(key => Object.hasOwn(data, key));
   if (!fields.length) continue;
   const group = el("details", "mind-settings-group");
   group.dataset.group = kind;
   group.open = selected === "inner-actions" ? kind !== "advanced" && kind !== "other" && kind !== "appointments" : kind === groups[0][0];
   group.append(el("summary", "", title));
   const hookModel = selected === "inner-actions" && kind === "advanced";
   if (hookModel) {
    const picker = el("select");
    renderTextModelSelect(picker, data, "跟随聊天模型");
    picker.addEventListener("change", () => Object.assign(data, textModelSelection(picker.value)));
    group.append(field("Hook 模型", picker));
   }
   for (const key of fields) {
    if (hookModel && modelKeys.includes(key)) continue;
    if (hookModel && key === "conversation_id") {
     const current = data.conversation_id || "";
     const items = conversations || [];
     const missing = current && !items.some(item => item.id === current);
     const hint = el("small", "mind-field-help");
     const updateHint = () => {
      const invalid = data.conversation_id && conversations && !items.some(item => item.id === data.conversation_id);
      hint.textContent = !conversations ? "会话列表读取失败，请重新读取；已保留原选择。"
       : invalid ? "已指定的主会话已删除或不可用，请重新选择。"
       : "自动选择沿用现有规则；指定会话后不会自动切换到其他会话。";
      picker.setAttribute("aria-invalid", String(Boolean(invalid)));
     };
     const picker = select(["", ...items.map(item => item.id), ...(missing ? [current] : [])], current,
      value => { data.conversation_id = value; updateHint(); },
      id => {
       if (!id) return "自动选择";
       const item = items.find(item => item.id === id);
       return item ? item.title || item.id : conversations ? "原主会话不可用 · 请重新选择" : "原主会话（尚未核验）";
      });
     picker.disabled = !conversations;
     picker.setAttribute("aria-label", "主会话");
     hint.id = "mindActionConversationHelp";
     picker.setAttribute("aria-describedby", hint.id);
     updateHint();
     const row = field("主会话", picker);
     row.append(hint);
     group.append(row);
     continue;
    }
    if (Array.isArray(data[key]) || key === "drives" || key === "moods" || key === "actions") {
     edit(data, key, [], render, numericDrafts, group);
    } else group.append(edit(data, key, [], render, numericDrafts, undefined, selected==="inner-actions"&&key==="daily_limit"?"每日自主判断次数":undefined));
   }
   area.append(group);
  }
 }

 // The endpoint merges omitted fields with current settings within its transaction.
 function editableSettings(selected, source) {
  const data = JSON.parse(JSON.stringify(source));
  if (selected === "inner-actions") {
   delete data.enabled;
   delete data.hooks;
  }
  return data;
 }

 async function settingsEditor(area, selected, isCurrent, { initial, onSaved } = {}) {
  area.replaceChildren(el("p", "mind-caption", "正在读取配置…"));
  try {
   await loadRegistry();
   const result = initial ?? await settings(selected);
   let data = editableSettings(selected, result.settings), notice = "";
   let numericDrafts = new WeakMap();
   let dreamHistory = null, conversations = null;
   if (selected === "dreams") {
    try { dreamHistory = await center("dreams/runs"); }
    catch (error) { notice = "梦境运行记录读取失败：" + error.message; }
   }
   if (selected === "inner-actions") {
    try { conversations = (await request("conversations")).conversations; }
    catch (error) { notice = "会话列表读取失败：" + error.message; }
    try { await refreshModelPickerSettings(); }
    catch (error) { notice = "模型列表读取失败：" + error.message; }
   }
   function render() {
    if (!isCurrent()) return;
    const opened = [...area.querySelectorAll("details")].map(node => node.open);
    if (selected === "drives") registry = data;
    area.replaceChildren();
    if (selected === "dreams") area.append(el("p", "mind-caption", "每天成功生成一次，最多自动尝试三次。优先窗口结束后当天仍可补梦。"));
    renderSettingsGroups(area, selected, data, render, numericDrafts, conversations);
    const status = el("p", "mind-caption", notice);
    status.setAttribute("role", "status");
    const row = el("div", "mind-settings-actions");
    async function persist(reset) {
     for (const control of row.children) control.disabled = true;
     try {
      const payload = reset ? (selected === "drives" ? undefined : editableSettings(selected, result.defaults)) : JSON.parse(JSON.stringify(data, function(key, value) {
       const raw = numericDrafts.get(this)?.get(key);
       if (raw === undefined) return value;
       const text = raw.trim(), number = Number(text);
       if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(text) || !Number.isFinite(number)) {
        throw Error(label(key) + "：请输入有效数字");
       }
       return number;
      }));
      if (selected === "inner-actions" && payload.conversation_id && conversations &&
          !conversations.some(item => item.id === payload.conversation_id)) {
       throw Error("已指定的主会话已删除或不可用，请重新选择。");
      }
      const response = reset && selected === "drives" ? await settings("drives/reset", "POST")
       : await settings(selected, "PUT", payload);
      data = editableSettings(selected, response.settings);
      numericDrafts = new WeakMap();
      notice = reset ? "已恢复默认" : "已保存";
      if (isCurrent()) void onSaved?.();
      render();
     } catch (error) {
      notice = error.message;
      status.textContent = notice;
      for (const control of row.children) control.disabled = false;
     }
    }
    const save = button("保存配置", () => persist(false), "secondary-button mind-settings-save");
    const reload = button("重新读取", () => settingsEditor(area, selected, isCurrent, { onSaved }), "secondary-button mind-settings-reload");
    const reset = button("恢复默认", () => persist(true), "secondary-button mind-settings-reset");
    const resetNote = el("p", "mind-caption mind-settings-reset-note", selected === "inner-actions" ? "恢复默认会保留历史记录和 Hook 触发规则。" : "恢复默认会保留历史记录。");
    resetNote.id = "mindSettingsResetNote";
    reset.setAttribute("aria-describedby", resetNote.id);
    row.append(save, reload, reset);
    area.append(row, resetNote);
    if (selected === "dreams") {
     if (dreamHistory) {
      const history = el("details", "mind-settings-group");
      history.append(el("summary", "", "每日梦境运行记录"));
      const states = { waiting:"等待", running:"生成中", succeeded:"已完成", failed:"失败", blocked:"已暂停" };
      for (const day of dreamHistory.days || []) {
       const runs = (dreamHistory.items || []).filter(run => run.local_day === day.local_day && !run.manual);
       const next = day.next_attempt_at ? " · 下次最早 " + new Date(day.next_attempt_at).toLocaleString("zh-CN") : "";
       history.append(el("p", "mind-caption", day.local_day + " · " + (states[day.status] || (day.successes ? "已完成" : "未完成")) +
        " · " + day.attempts + "/3 次" + (day.reason ? " · " + day.reason : "") + next));
       for (const run of runs.filter(run => run.error)) {
        history.append(el("p", "mind-caption", new Date(run.started_at).toLocaleTimeString("zh-CN") + " · " + run.error + (run.model_error ? " · " + run.model_error : "")));
       }
      }
      area.append(history);
     }
     area.append(button("手动生成梦境", async event => {
      event.currentTarget.disabled = true;
      status.textContent = "正在生成…";
      try {
       const result = await center("dreams/generate", "POST");
       notice = result.status === "succeeded" ? "梦境已保存" : "未完成：" + result.status;
       dreamHistory = await center("dreams/runs");
      } catch (error) { notice = error.message; }
      render();
     }, "secondary-button mind-settings-dream"));
    }
    area.append(status);
    [...area.querySelectorAll("details")].forEach((node, index) => {
     if (index < opened.length) node.open = opened[index];
    });
   }
   render();
  } catch (error) {
   if (isCurrent()) {
    area.replaceChildren(el("p", "mind-caption", error.message),
     button("重新读取", () => settingsEditor(area, selected, isCurrent, { onSaved })));
   }
  }
 }

 function settingsPage() {
  const root = document.querySelector("#mindSettings"), area = el("div", "mind-settings-editor");
  const options = [["drives", "情绪与驱力"], ["thoughts", "念头"], ["dreams", "梦境"]];
  function show(selected) {
   section = selected;
   const requestId = ++seq;
   return settingsEditor(area, selected, () => requestId === seq);
  }
  root.replaceChildren(settingsTabs("内心调节器分类", options, section, show), area);
  return show(section);
 }
 function navigationState(){return {category,layer,section,actionSection,actionFilter,actionTab};}
 function restoreNavigationState(s){if(!s)return;category=s.category??category;layer=s.layer??layer;section=s.section==="inner-actions"?"drives":s.section??section;actionSection=s.actionSection??actionSection;actionFilter=s.actionFilter??actionFilter;actionTab=s.actionTab??actionTab;}
 return {overview,thoughts,inside,actions,settingsPage,insideCard,actionFooter,libraryFilters,loadRegistry,label,dayLabel,moodColor,navigationState,restoreNavigationState,get category(){return category;},get layer(){return layer;},get registry(){return registry;}};
}

// The action journal supplies the real note bodies; only bookmark IDs are saved locally.
function createNotesReader({showDialog, closeDialog}) {
 const bookmarkKey = "sienna_notes_bookmarks_v2";
 let marks = new Set();
 try {
  const value = JSON.parse(localStorage.getItem(bookmarkKey) || "[]");
  if (Array.isArray(value)) marks = new Set(value.map(String));
 } catch { /* Reading remains available if browser storage is inaccessible. */ }
 const dateKey = value => {
  const date = new Date(value);
  return [date.getFullYear(), String(date.getMonth()+1).padStart(2,"0"), String(date.getDate()).padStart(2,"0")].join("-");
 };
 const dateLabel = key => {
  const [year,month,day] = key.split("-").map(Number);
  return `${year}年${month}月${day}日`;
 };
 const timeLabel = value => new Intl.DateTimeFormat("zh-CN", {hour:"2-digit", minute:"2-digit", hour12:false}).format(new Date(value));
 const idOf = note => String(note.id), dateOf = note => dateKey(note.created_at);
 let notes=[], selectedDay="", onlySaved=false, activeId=null, progress=null, loading=false, error="";
 let scrollFrame=0;
 const root = el("section", "notes-v2");
 const heading = el("div", "notes-heading"), title = el("div");
 title.append(el("small","notes-kicker","FIELD NOTES"),el("h2","notes-title","随记"),el("small","notes-muted","把日子轻轻收好"));
 const artwork = el("span","notes-artwork");
 artwork.setAttribute("aria-hidden","true");
 artwork.innerHTML='<svg viewBox="0 0 86 82"><rect x="22" y="13" width="47" height="57" rx="3" class="notes-svg-back" transform="rotate(12 45 42)"/><rect x="13" y="9" width="47" height="57" rx="3" class="notes-svg-front" transform="rotate(-8 36 37)"/><path d="M25 25l25 -3M26 34l25 -3M27 43l20 -2" class="notes-svg-lines"/><path d="M63 8v27l-6 -5 -6 5V8" class="notes-svg-marker"/></svg>';
 const monthButton = button("",openCalendar,"notes-pill notes-month");
 const headingAside=el("div","notes-heading-aside");headingAside.append(monthButton,artwork);heading.append(title,headingAside);
 const days=el("div","notes-days");days.setAttribute("aria-label","随记日期");
 const row=el("div","notes-row"),label=el("span","notes-muted"),count=el("span","notes-muted");row.append(label,count);
 const deck=el("div","notes-deck"),dots=el("div","notes-dots");deck.setAttribute("aria-label","随记纸页");
 const tools=el("div","notes-tools");
 const randomButton=button("◇ 随机拾页",()=>{
  if(notes.length)openNote(notes[Math.floor(Math.random()*notes.length)],notes,randomButton);
 },"notes-pill");
 const savedButton=button("♧ 书签",()=>{onlySaved=!onlySaved;activeId=null;render();},"notes-pill");tools.append(randomButton,savedButton);
 const status=el("p","notes-status");status.setAttribute("role","status");
 const dialog=el("dialog","notes-sheet");dialog.setAttribute("aria-label","随记阅读");
 dialog.addEventListener("cancel",event=>{event.preventDefault();closeDialog(dialog);});
 dialog.addEventListener("click",event=>{
  if(event.target!==dialog)return;
  const r=dialog.getBoundingClientRect();
  if(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom)closeDialog(dialog);
 });
 root.append(heading,days,row,deck,dots,tools,status,dialog);
 const dayKeys=()=>[...new Set(notes.map(dateOf))];
 const visibleNotes=()=>notes.filter(note=>onlySaved?marks.has(idOf(note)):dateOf(note)===selectedDay);
 function toggleBookmark(note) {
  const next=new Set(marks),id=idOf(note);
  if(next.has(id))next.delete(id);else next.add(id);
  try {localStorage.setItem(bookmarkKey,JSON.stringify([...next]));marks=next;error="";}
  catch {error="书签保存失败，请检查浏览器存储。";}
  render();
 }
 function updateBookmark(control,note) {
  const saved=marks.has(idOf(note));
  control.classList.toggle("saved",saved);
  control.setAttribute("aria-pressed",String(saved));
  control.setAttribute("aria-label",saved?"移除书签":"夹上书签");
  control.title=saved?"移除书签":"夹上书签";
 }
 function paintDots(index) {
  Array.from(dots.children).forEach((dot,i)=>dot.setAttribute("aria-current",String(i===index)));
 }
 function goToCard(index,behavior="smooth") {
  const card=deck.children[index];
  if(!card?.dataset.noteId)return;
  activeId=card.dataset.noteId;
  deck.scrollTo({left:card.offsetLeft-(deck.clientWidth-card.offsetWidth)/2,behavior});
  paintDots(index);
 }
 deck.addEventListener("scroll",()=>{
  if(scrollFrame)return;
  scrollFrame=requestAnimationFrame(()=>{
   scrollFrame=0;
   const cards=Array.from(deck.children).filter(card=>card.dataset.noteId);
   if(!cards.length)return;
   const center=deck.scrollLeft+deck.clientWidth/2;
   const index=cards.reduce((nearest,card,i)=>Math.abs(card.offsetLeft+card.offsetWidth/2-center)<Math.abs(cards[nearest].offsetLeft+cards[nearest].offsetWidth/2-center)?i:nearest,0);
   activeId=cards[index].dataset.noteId;paintDots(index);
  });
 },{passive:true});
 function chooseDay(key) {selectedDay=key;onlySaved=false;activeId=null;render();}
 function paper(note,list) {
  const card=el("article","notes-paper");card.dataset.noteId=idOf(note);
  const flag=button("",()=>toggleBookmark(note),"notes-flag");updateBookmark(flag,note);
  const open=button("",()=>openNote(note,onlySaved?list:notes,open),"notes-paper-open");
  const stamp=new Intl.DateTimeFormat("en-US",{month:"short",day:"numeric"}).format(new Date(note.created_at)).toUpperCase();
  open.append(el("small","notes-muted",`${stamp} / ${timeLabel(note.created_at)}`),el("span","notes-preview",note.body),el("span","notes-read-link","展开阅读 ↗"));
  card.append(open,flag);return card;
 }
 function render() {
  const keys=dayKeys();
  if(!keys.includes(selectedDay))selectedDay=keys[0]||dateKey(new Date());
  const [year,month]=selectedDay.split("-");monthButton.textContent=`${year} · ${Number(month)} ▾`;monthButton.disabled=!notes.length;
  days.replaceChildren(...keys.map(key=>{
   const [,m,d]=key.split("-").map(Number);const b=button("",()=>chooseDay(key),"notes-day");
   b.setAttribute("aria-label",dateLabel(key));b.setAttribute("aria-pressed",String(!onlySaved&&key===selectedDay));
   b.append(el("small","",`${m}月`),el("strong","",String(d)),el("span","","·"));return b;
  }));
  const list=visibleNotes();label.textContent=onlySaved?"书签收藏":dateLabel(selectedDay);count.textContent=`${list.length} 篇`;
  savedButton.setAttribute("aria-pressed",String(onlySaved));randomButton.disabled=!notes.length;
  deck.replaceChildren(...list.map(note=>paper(note,list)));
  if(!list.length)deck.append(el("p","notes-empty",onlySaved?"还没有收藏的随记。":"暂无随记。"));
  dots.replaceChildren(...list.map((_,i)=>{const dot=button("",()=>goToCard(i),"notes-dot");dot.setAttribute("aria-label",`第 ${i+1} 篇`);return dot;}));
  const index=Math.max(0,list.findIndex(note=>idOf(note)===activeId));paintDots(index);
  status.textContent=error||(loading?"正在读取更早的随记…":"");
  requestAnimationFrame(()=>{
   if(!root.isConnected)return;
   if(list.length)goToCard(index,"instant");
   const selected=days.querySelector('[aria-pressed="true"]');
   if(selected)days.scrollLeft=selected.offsetLeft-(days.clientWidth-selected.offsetWidth)/2;
  });
 }
 function openSheet(content,source,name) {
  progress=null;dialog.setAttribute("aria-label",name);dialog.replaceChildren(...content);
  if(!dialog.open)showDialog(dialog,source);
  dialog.scrollTop=0;
 }
 function updateProgress() {
  if(!progress)return;
  const distance=dialog.scrollHeight-dialog.clientHeight;
  progress.value=distance>0?Math.max(0,Math.min(100,100*dialog.scrollTop/distance)):100;
 }
 dialog.addEventListener("scroll",updateProgress,{passive:true});
 dialog.addEventListener("close",()=>{progress=null;render();});
 function openNote(note,sequence,source) {
  const index=sequence.findIndex(item=>idOf(item)===idOf(note));
  if(index<0)return;
  if(!onlySaved){selectedDay=dateOf(note);activeId=idOf(note);}
  else if(marks.has(idOf(note)))activeId=idOf(note);
  const bar=el("progress","notes-reading-progress");bar.max=100;bar.value=0;bar.setAttribute("aria-label","阅读进度");
  const head=el("div","notes-row notes-sheet-head");head.append(el("small","notes-muted",`${dateLabel(dateOf(note))} · ${timeLabel(note.created_at)}`),button("关闭 ×",()=>closeDialog(dialog),"notes-close"));
  const footer=el("div","notes-reader-tools");
  const prev=button("上一篇",()=>openNote(sequence[index-1],sequence),"notes-pill");prev.disabled=index===0;
  const next=button("下一篇",()=>openNote(sequence[index+1],sequence),"notes-pill");next.disabled=index===sequence.length-1;
  const saveStatus=el("p","notes-status");saveStatus.setAttribute("role","status");
  const mark=button("",()=>{toggleBookmark(note);syncMark();saveStatus.textContent=error;},"notes-pill");
  function syncMark(){updateBookmark(mark,note);mark.textContent=marks.has(idOf(note))?"移除书签":"夹上书签";}
  syncMark();footer.append(prev,mark,next);
  openSheet([bar,head,el("h2","notes-reading-title","随记"),el("p","notes-full-text",note.body),el("p","notes-page-count",`${index+1} / ${sequence.length}`),footer,saveStatus],source,"阅读随记");
  progress=bar;requestAnimationFrame(updateProgress);
 }
 function openCalendar() {
  if(!notes.length)return;
  const keys=dayKeys(),available=new Set(keys),earliest=keys.at(-1).slice(0,7),latest=keys[0].slice(0,7);
  function draw(monthKey) {
   const [year,month]=monthKey.split("-").map(Number);
   const header=el("div","notes-row notes-sheet-head");header.append(el("strong","",`${year}年${month}月`),button("关闭 ×",()=>closeDialog(dialog),"notes-close"));
   const nav=el("div","notes-calendar-nav"),change=delta=>draw(dateKey(new Date(year,month-1+delta,1)).slice(0,7));
   const prev=button("‹ 上个月",()=>change(-1),"notes-pill"),next=button("下个月 ›",()=>change(1),"notes-pill");prev.disabled=monthKey<=earliest;next.disabled=monthKey>=latest;nav.append(prev,next);
   const calendar=el("div","notes-calendar");
   for(const day of ["日","一","二","三","四","五","六"])calendar.append(el("small","notes-muted",day));
   for(let i=0;i<new Date(year,month-1,1).getDay();i++)calendar.append(el("span"));
   for(let day=1;day<=new Date(year,month,0).getDate();day++){
    const key=`${monthKey}-${String(day).padStart(2,"0")}`,b=button(String(day),()=>{chooseDay(key);closeDialog(dialog);},"notes-calendar-day");
    b.disabled=!available.has(key);b.classList.toggle("has-notes",!b.disabled);b.setAttribute("aria-label",dateLabel(key));b.setAttribute("aria-pressed",String(key===selectedDay&&!onlySaved));calendar.append(b);
   }
   openSheet([header,nav,calendar,el("p","notes-status","浅色标记为有随记的日期")],monthButton,"选择随记日期");
  }
  draw(selectedDay.slice(0,7));
 }
 return {root,update(items,options={}){
  notes=[...items].sort((a,b)=>Date.parse(b.created_at)-Date.parse(a.created_at)||b.id-a.id);
  loading=Boolean(options.loading);error=options.error||"";render();
 }};
}
