// Shared inner-system UI: no model output is inserted as HTML.
const names={drives:"驱动力",moods:"情绪",actions:"行动",cross:"交叉促进/抑制",thought_links:"念头反哺",fatigue_links:"疲劳联动",satisfaction_levels:"满足等级",label:"名称",enabled:"启用",initial:"初始值",growth:"每小时增长",retreat:"每小时回落",freeze:"夜间冻结",thought_rate:"反哺系数",color:"颜色",hot:"高情绪过滤",links:"推荐联动",fallback:"兜底方向",stimulus:"兜底幅度",satisfy:"满足系数",inhibit:"抑制系数",stimulate:"刺激量",timezone:"时区",night_start:"夜间开始",night_end:"夜间结束",fatigue_growth:"疲劳增长",fatigue_recovery:"疲劳恢复",high:"高位阈值",low:"回落阈值",max_elapsed_hours:"离线补偿小时",max_effect:"单维刺激上限",round_effect:"整轮刺激上限",max_dimensions:"联动维度上限",max_feels:"每轮感受上限",distill_recent_hours:"补充刺激有效小时",decay_per_hour:"闪念消散/小时",reinforcement:"强化增量",promotion:"晋升阈值",obsession_growth:"执念增长/小时",disappear:"消散阈值",drive_per_hour:"反哺全局系数",capacity:"念头容量",start_hour:"做梦开始",end_hour:"做梦结束",idle_hours:"静默小时",interval_hours:"梦境间隔小时",daily_limit:"每日上限",decay_enabled:"梦境衰减",decay_hours:"衰减周期小时",floor:"最低权重",initial_weight:"初始权重",conversation_id:"主会话 ID（空为自动）",model_provider:"模型服务商",profile_id:"连接 ID",model:"模型 ID",themes:"梦境基调",decision_interval:"决策间隔分钟",action_cooldown:"行动冷却分钟",allow_night:"夜间行动",enabled_actions:"启用执行器",hooks:"Hook 触发规则",id:"标识",type:"类型",drive:"驱动力",threshold:"状态阈值",action:"行动",delay_minutes:"等待分钟",silence_minutes:"静默分钟",after_silence:"静默触发",expires_minutes:"过期分钟",cooldown_minutes:"冷却分钟",hour:"小时",minute:"分钟",event:"事件",light:"轻度",medium:"中度",full:"充分",chat:"实际交流",read:"阅读",write:"写随记",browse:"探索",share:"分享",call:"通话",rest:"休息",recall:"检索记忆",breath:"浮现",memory:"记忆关联",thought:"念头变化",fatigue:"疲劳",auto:"模型自主判断",state:"状态",time:"时间",event:"事件",reply:"回复",dream:"梦境",pending:"待触发",running:"执行中",succeeded:"完成",cancelled:"取消",expired:"过期",failed:"失败",empty:"未找到",skipped:"未行动",coalesced:"已合并",flash:"闪念",obsession:"执念",ended:"结束"};
const el=(tag,cls="",text="")=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
function button(text,fn,cls="secondary-button"){const b=el("button",cls,text);b.type="button";b.addEventListener("click",fn);return b;}
function card(title,body,meta){const c=el("article","mind-card");if(title)c.append(el("h4","",title));if(body)c.append(el("div","mind-body",body));if(meta)c.append(el("p","mind-caption",meta));return c;}
function field(label,input,hint=""){const row=el("label","mind-field");row.append(el("span","",label),input);if(hint)row.append(el("small","mind-field-help",hint));return row;}
function meter(label,value){const row=el("div","mind-meter"),p=el("progress");p.max=1;p.value=Number(value)||0;row.append(el("span","",label),el("span","",p.value.toFixed(2)),p);return row;}
const MOOD_PALETTE={warm:"#A3B7C4",sweet:"#C9A7B6",calm:"#A5B8AC",flutter:"#B6A8C6",fire:"#C38C86",hope:"#C1B480",joy:"#D2B380",yearn:"#B99BAA",fresh:"#A0BDB8",rain:"#97A9BD",night:"#9D9AB8",weary:"#A5A8AB",stuffy:"#B5A79B",grit:"#B2AE90",jolt:"#CEA38D",ache:"#BE9AA3",awkward:"#B0A5BB",sour:"#BAB18C",anger:"#B88D88",grieve:"#A3A6B8"};
const DRIVE_PALETTE={explore:"#C6AB78",reflection:"#9CAFA0",social:"#C8B698",intimacy:"#BD8991",duty:"#83A2BB",possess:"#AD95AB",boredom:"#A5AAA9",solitude:"#A6B0C6",attention:"#9BAEB9",share:"#D0A084",grieve:"#929CAD",anger:"#B39891",fatigue:"#A4ADB5"};
const HELP={drives:"每种驱力的初始值、增长与回落。",moods:"情绪标签的显示名称、颜色与可联动方向。",actions:"实际完成行动后，哪些驱力减少或增加。新增名称不等于接通新能力。",cross:"一种驱力变化时，对其他驱力的影响。",thought_links:"念头强度如何反哺相关驱力。",fatigue_links:"模型读取状态时，各驱力关联的疲劳变化量。",initial:"新建驱力时的初始数值（0–1）。",growth:"每小时自然增加的数值；0 表示不随时间增加。",retreat:"进入高位回落时，每小时减少的数值。",freeze:"夜间冻结该驱力的自然变化。",hot:"在不相关的冷话题中，需要更强检索证据才浮现。",links:"可选联动方向，并不代表每次都触发。",fallback:"模型没有指定联动时使用的默认方向。",stimulus:"没有指定联动幅度时使用的默认增量。",satisfy:"行动完成后，原值乘以该系数；0.7 表示减少30%。",inhibit:"连带抑制的倍率；小于1表示降低。",stimulate:"完成行动后增加或减少的数值。",threshold:"达到该数值才符合状态触发条件。",decision_interval:"两次后台模型决策的最短间隔。",daily_limit:"每日允许启动的次数上限，不保证每次都会执行。",decay_hours:"梦境权重的衰减周期（小时），不是删除期限。",floor:"梦境权重下降的最低值。",capacity:"同时保留的活跃念头数量上限。",reinforcement:"一次有效强化增加的强度。",promotion:"闪念晋升为执念的强度阈值。",disappear:"低于该强度的闪念结束。",decay_per_hour:"闪念每小时减少的强度。",obsession_growth:"执念每小时增加的强度。",hooks:"可指定能力，也可交由模型选择已启用能力或不行动。每个驱动力持续达标时只触发一次，回落后重新达标可再次触发。",enabled_actions:"仅列出当前真正接通的内部行动。",expires_minutes:"超过该时间未执行，意图失效。",delay_minutes:"触发后至少等待多久才可判断。",cooldown_minutes:"同一规则再次触发的最短间隔。",silence_minutes:"距离最近一次真实用户消息的静默时长。",model_provider:"跟随会话或独立指定服务商。",profile_id:"使用的模型连接标识，留空按默认规则。",model:"模型标识，留空使用选定连接的默认值。",timezone:"用于夜间规则、每日限额和做梦时段。"};
export function createMindUI({
 api, headers, formatTime, openLibrary, reloadLibrary, openPage,
 refreshModelPickerSettings, renderTextModelSelect, textModelSelection,
}){
 let registry=null, category="",layer="",section="drives",seq=0,overviewSeq=0,thoughtsSeq=0,actionSection="intents";
 const label=k=>registry?.drives?.[k]?.label||registry?.moods?.[k]?.label||registry?.actions?.[k]?.label||names[k]||k||"想";
 async function request(path,method="GET",body){const r=await fetch(api+"/app/"+path,{method,cache:"no-store",headers:{...headers(),"Content-Type":"application/json"},...(body===undefined?{}:{body:JSON.stringify(body)})});const data=await r.json();if(!r.ok)throw Error(typeof data.detail==="string"?data.detail:data.error||"请求失败");return data;}
 const center=(path,method="GET",body)=>request("memory-center/"+path,method,body);
 const settings=(path,method="GET",body)=>request("settings/"+path,method,body);
 async function loadRegistry(){try{registry=(await settings("drives")).settings;}catch{}return registry;}
 function tabs(root,options,current,change){if(!root)return;root.replaceChildren(...options.map(([v,n])=>button(n,()=>change(v),v===current?"active":"")));}
 function libraryTabs(){const notes={feel:"曾经心里动过的那一下。",memory:"留下的经历、事实与认知。",knowledge:"一起发现、学习与理解的事。",dream:"每一晚留下的想象，按发生日期翻阅。"};document.querySelector("#mindLibraryNote").textContent=notes[category]||"翻阅全部普通记忆。";tabs(document.querySelector("#mindLibraryLayers"),[["","全部"],["active","活跃"],["faded","淡了"],["sleeping","沉睡"],["pinned","钉选"],["archived","归档"]],layer,v=>{layer=v;libraryTabs();reloadLibrary();});document.querySelectorAll("#mindLibraryLayers button").forEach(b=>b.setAttribute("aria-pressed",String(b.classList.contains("active"))));}
 function setCategory(v){category=v;layer="";}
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
    root.append(button("翻阅念头池 ›",()=>openPage("thoughts"),"mind-text-link"));
  }else root.append(el("p","mind-page-note","暂时无法读取念头池。"));
  root.append(button("核心记忆 · 基岩 ›",()=>openPage("core"),"mind-text-link"));
 }
 async function thoughts(history=false){const root=document.querySelector("#mindThoughts"),requestId=++thoughtsSeq,nav=el("div","mind-layers mind-thought-tabs"),content=el("div","mind-thought-list");nav.setAttribute("role","group");nav.setAttribute("aria-label","念头状态");tabs(nav,[[false,"活跃念头"],[true,"已结束念头"]],history,v=>thoughts(v));for(const b of nav.querySelectorAll("button"))b.setAttribute("aria-pressed",String(b.className==="active"));root.replaceChildren(nav,el("p","mind-page-note","念头由内心系统自动生成、强化与消散，无需手动结束。"),content);try{await loadRegistry();const data=await center("thoughts?history="+history);if(requestId!==thoughtsSeq)return;for(const t of data.items){const c=card(label(t.drive),t.body,label(t.state)+" · "+formatTime(t.created_at));c.append(meter("强度",t.intensity));const d=el("details","mind-config-section");d.append(el("summary","","演化记录"));d.addEventListener("toggle",async()=>{if(!d.open||d.dataset.loaded)return;try{const r=await center("thoughts/"+t.id+"/history");for(const e of r.items)d.append(el("p","mind-caption",e.event+" · "+Number(e.intensity).toFixed(2)+" · "+formatTime(e.occurred_at)));d.dataset.loaded="1";}catch(e){d.append(el("p","mind-caption",e.message));}});c.append(d);content.append(c);}if(!data.items.length)content.append(el("p","mind-caption mind-thought-empty",history?"暂无已结束念头":"此刻没有活跃念头"));}catch(e){if(requestId===thoughtsSeq)content.append(el("p","mind-caption",e.message));}}
 async function inside(before=null,query=""){const root=document.querySelector("#mindInside");if(!before){root.replaceChildren();const form=el("form","mind-field"),input=el("input"),b=el("button","secondary-button","搜索");input.type="search";input.placeholder="搜索信笺";input.value=query;b.type="submit";form.append(input,b);form.addEventListener("submit",e=>{e.preventDefault();inside(null,input.value);});root.append(form);}try{await loadRegistry();const r=await center("inside?"+new URLSearchParams({query,...(before?{before_id:before}:{})}));for(const x of r.items){const day=dayLabel(x.created_at);if(day&&root.lastElementChild?.dataset.day!==day){const h=el("p","mind-date-heading",day);h.dataset.day=day;root.append(h);}const c=card("Inside · "+label(x.mark),x.body,formatTime(x.created_at));c.dataset.day=day;c.classList.add("mind-letter-paper");root.append(c);}if(r.next_cursor)root.append(button("继续翻阅",e=>{e.currentTarget.remove();inside(r.next_cursor,query);}));if(!before&&!r.items.length)root.append(el("p","mind-caption","还没有信笺。"));}catch(e){root.append(el("p","mind-caption",e.message));}}
 function receiptText(x){const p=x.payload||{};if(p.memory_ids)return (x.action==="breath"?"浮现 ":"关联 ")+p.memory_ids.length+" 条记忆";if(p.events)return p.events.map(e=>e.event+" · #"+e.thought_id+" · "+Number(e.intensity).toFixed(2)).join("\n");if(p.effects){
      const lines=p.effects.map(e=>Object.entries(e).filter(([,v])=>v!==0).map(([k,v])=>
        label(k)+" "+(v>0?"+":"")+(Math.abs(v)<.0005?Number(v).toExponential(2):Number(v).toFixed(3))
      ).join(" · ")).filter(Boolean);
      const title=x.action==="drive_feel"?"感受联动":"行动结算";
      return title+" · "+(lines.join("\n")||"状态无明显变化");
    }
    return typeof p.result==="string"?p.result:JSON.stringify(p);}
 let actionFilter="all", actionSeq=0;
 const actionKinds={pending:"pending",running:"pending",deferred:"pending",succeeded:"success",failed:"failed"};
 const actionStates={pending:"待决策",running:"执行中",deferred:"暂缓",succeeded:"已完成",failed:"失败",execute:"选择执行",skipped:"未行动",cancelled:"已取消",expired:"已过期",empty:"未找到",coalesced:"已合并",unrecorded:"旧记录"};
 const actionKind=status=>actionKinds[status]||"neutral";
 const actionStatus=(x,type)=>type==="notes"||type==="receipts"?"succeeded":type==="decisions"?(x.execution?.status||x.status):x.status;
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
 async function actions(){
  const root=document.querySelector("#mindActions"),requestId=++actionSeq;
  root.replaceChildren(el("p","mind-caption","正在读取行动…"));
  const sections=[["intents","意图","created_at"],["decisions","模型决策","occurred_at"],["notes","随记","created_at"],["receipts","实际执行回执","created_at"]];
  let records,config=null,configError="",busy=false,loadError="",loadingMore=false;
  try{
   const [data,prefs]=await Promise.allSettled([center("actions"),settings("inner-actions")]);
   if(requestId!==actionSeq)return;
   if(data.status==="rejected")throw data.reason;
   records=data.value;
   if(prefs.status==="fulfilled")config=prefs.value.settings;else configError=prefs.reason.message;
  }catch(error){if(requestId===actionSeq)root.replaceChildren(el("p","mind-caption",error.message));return;}
  const controls=el("section","mind-action-control"),status=el("p","mind-action-meta"),toggle=el("input");
  toggle.type="checkbox";toggle.className="pill-switch";toggle.setAttribute("role","switch");toggle.setAttribute("aria-label","自主行动总开关");
  const quota=el("p","mind-action-quota"),notice=el("p","mind-action-meta");notice.setAttribute("role","status");
  controls.append(field("自主行动",toggle),status,el("p","mind-action-meta","关闭后暂停后台模型判断，同时关闭聊天中的自主行动能力。梦境、记忆整理独立设置。"),quota,
    el("p","mind-action-meta","失败、超时和暂缓后的再次判断均计入每日上限。"),notice,
    button("详细设置",()=>{section="inner-actions";openPage("mind-settings");},"mind-text-link"));
  function updateControls(){
   toggle.checked=config?.enabled===true;toggle.disabled=busy||!config;
   status.textContent=config?(config.enabled?"已启用":"已暂停"):"无法读取开关";notice.textContent=configError;
   const q=records.quota;quota.textContent=q?"今日模型判断尝试 "+q.used+" / "+q.limit+" · "+formatTime(q.resets_at)+" 重置":"";
  }
  toggle.addEventListener("change",async()=>{
   if(busy||!config)return;
   const wanted=toggle.checked;busy=true;configError="正在保存…";updateControls();
   try{config=(await settings("inner-actions","PUT",{enabled:wanted})).settings;configError="已保存";}
   catch(error){configError="保存未确认："+error.message;try{config=(await settings("inner-actions")).settings;}catch{config=null;}}
   finally{busy=false;updateControls();}
  });
  updateControls();
  const filters=el("div","mind-action-filters"),list=el("div","mind-action-list"),expanded=new Map();
  filters.setAttribute("role","group");filters.setAttribute("aria-label","行动状态筛选");
  const filterButtons=[["all","全部"],["success","完成"],["pending","待处理"],["failed","失败"],["neutral","未行动等"]].map(([v,title])=>{const b=button(title,()=>{actionFilter=v;render();},"mind-action-filter");b.dataset.kind=v;return b;});
  const categories=el("div","mind-action-categories");categories.setAttribute("role","group");categories.setAttribute("aria-label","行动记录分类");
  const categoryButtons=sections.map(([v,title])=>{const b=button(title,()=>{actionSection=v;render();},"mind-action-category");b.dataset.section=v;return b;});
  categories.append(...categoryButtons);filters.append(...filterButtons);root.replaceChildren(controls,categories,filters,list);
  function makeEntry(x,type){
   if(type==="intents")return actionEntry("#"+x.id+" · "+label(x.action),[x.reason,x.topic,x.result].filter(Boolean).join("\n"),formatTime(x.created_at),x.status,content=>{
    content.append(el("p","mind-caption","到期 "+formatTime(x.expires_at)));
    if(x.status==="pending")content.append(button("取消意图",async e=>{e.currentTarget.disabled=true;try{await center("actions/"+x.id+"/cancel","POST");actions();}catch(error){e.currentTarget.disabled=false;content.append(el("p","mind-caption",error.message));}}));
   });
   if(type==="decisions")return actionEntry("意图 #"+x.intent_id+" · "+(actionStates[x.status]||label(x.status)),[x.reason,x.error].filter(Boolean).join("\n"),[formatTime(x.occurred_at),x.provider_id,x.connection_name||x.provider_host,x.model].filter(Boolean).join(" · "),actionStatus(x,type),content=>{
    if(x.execution)content.append(el("p","mind-caption","执行结果 · "+label(x.execution.status)+" · "+(x.execution.result||"")));
    if(x.deferred_until)content.append(el("p","mind-caption","最早再次判断 "+formatTime(x.deferred_until)));
    if(x.codex_reconnect_notices)content.append(el("p","mind-caption","Codex 重连通知："+x.codex_reconnect_notices));
    if(x.usage)content.append(el("pre","memory-text",JSON.stringify(x.usage,null,2)));else content.append(el("p","mind-caption","Token 用量：未知"));
    if(x.response_excerpt)content.append(el("pre","memory-text",x.response_excerpt));
   });
   const entry=actionEntry(type==="notes"?"随记":label(x.action),type==="notes"?x.body:receiptText(x),formatTime(x.created_at),"succeeded");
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
  function render(){
   categoryButtons.forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.section===actionSection)));
   filterButtons.forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.kind===actionFilter)));list.replaceChildren();
   const today=dayLabel(new Date());
   for(const [type,title,dateField] of sections){
    if(type!==actionSection)continue;
    const rows=(records[type]||[]).filter(x=>actionFilter==="all"||actionKind(actionStatus(x,type))===actionFilter);
    if(!rows.length&&actionFilter!=="all")continue;
    const area=el("section","mind-action-section");area.append(el("h3","mind-action-section-title",title+" · "+rows.length));
    const active=type==="intents"?rows.filter(x=>["pending","running"].includes(x.status)):[];
    if(active.length){const wrap=el("div","mind-action-active");wrap.append(el("p","mind-action-date","待处理 · "+active.length));appendRows(wrap,active,type,dateField);area.append(wrap);}
    const groups=new Map();
    for(const x of rows){if(active.includes(x))continue;const day=dayLabel(x[dateField])||"未知日期";if(!groups.has(day))groups.set(day,[]);groups.get(day).push(x);}
    for(const [day,items] of groups){
     const d=el("details","mind-action-day"),key=type+":"+day;d.open=expanded.has(key)?expanded.get(key):day===today;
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
      records.next_cursors=more.next_cursors;records.quota=more.quota;updateControls();
     }catch(error){loadError="读取失败："+error.message;}finally{loadingMore=false;}
     if(requestId===actionSeq)render();
    });moreButton.disabled=loadingMore;list.append(moreButton);
   }
  }
  render();
 }
 function insideCard(x){const d=el("details","mind-inside");d.append(el("summary","","Inside · "+label(x.mark)),el("p","",x.body));return d;}
 function actionFooter(message){const d=el("details","mind-action-footer");d.append(el("summary","","Action"));d.addEventListener("toggle",async()=>{if(!d.open||d.dataset.loaded)return;try{const r=await center("actions/reply/"+message.id);d.querySelectorAll("p").forEach(x=>x.remove());for(const x of r.items)d.append(el("p","mind-caption",receiptText(x)));if(r.items.length)d.dataset.loaded="1";else d.append(el("p","mind-caption","暂无已记录的操作"));}catch(e){d.append(el("p","mind-caption",e.message));}});return d;}
 function select(values,current,change){const n=el("select");for(const v of values){const o=el("option","",v==null||v===""?"无":label(v));o.value=v??"";n.append(o);}n.value=current??"";n.addEventListener("change",()=>change(n.value));return n;}
 function edit(obj,k,path,render,group){const v=obj[k],parent=path.at(-1),name=label(k);
  if(Array.isArray(v)){const d=group||el("details","mind-config-section");if(!group)d.append(el("summary","",name+" · "+v.length));if(HELP[k])d.append(el("p","mind-field-help",HELP[k]));if(k==="hooks"){for(let i=0;i<v.length;i++){const c=el("div","mind-card");for(const a of Object.keys(v[i]))c.append(edit(v[i],a,[...path,k],render));c.append(button("移除规则",()=>{v.splice(i,1);render();}));d.append(c);}d.append(button("新增 Hook",()=>{v.push({id:"hook_"+Date.now(),enabled:true,type:"state",drive:"*",threshold:.6,action:"auto",hour:12,minute:0,event:"reply",silence_minutes:180,delay_minutes:0,expires_minutes:60,cooldown_minutes:30});render();}));return d;}
   const choices=k==="links"?[...Object.keys(registry?.drives||{}),"fatigue"]:k==="enabled_actions"?["write","recall"]:[];
   const pills=el("div","mind-choice-pills");for(const a of choices){const n=button(label(a),()=>{const i=v.indexOf(a);if(i<0)v.push(a);else v.splice(i,1);n.setAttribute("aria-pressed",String(v.includes(a)));if(k==="links"){if(obj.fallback&&!v.includes(obj.fallback))obj.fallback=null;render();}},"mind-choice-pill");n.setAttribute("aria-pressed",String(v.includes(a)));pills.append(n);}d.append(pills);return d;}
  if(v&&typeof v==="object"){const d=el("details","mind-config-section");d.append(el("summary","",name));if(HELP[k])d.append(el("p","mind-field-help",HELP[k]));const rootMap=path.length===0&&["drives","moods","actions"].includes(k),map=["cross","thought_links","fatigue_links","themes","satisfy","inhibit","stimulate"].includes(k)||["cross","thought_links"].includes(parent);
   for(const a of Object.keys(v)){d.append(edit(v,a,[...path,k],render));if(map&&!rootMap)d.append(button("解除 "+label(a),()=>{delete v[a];render();}));}
   if(rootMap){const id=el("input"),title=el("input"),row=el("div","mind-field");id.placeholder="英文标识";title.placeholder="显示名称";row.append(id,title,button("添加",()=>{const a=id.value.trim();if(!/^[a-z][a-z0-9_]{0,31}$/.test(a)||a in v||!title.value.trim()){id.setCustomValidity("请输入未使用的英文标识及名称");id.reportValidity();return;}const b={label:title.value.trim()};v[a]=k==="drives"?{...b,enabled:true,initial:.2,growth:0,retreat:.05,freeze:false,thought_rate:.03}:k==="moods"?{...b,enabled:true,color:"#a9bdcc",hot:false,links:[],fallback:null,stimulus:.03}:{...b,satisfy:{},inhibit:{},stimulate:{}};render();}));d.append(row);}
   else if(map){const allowed=[...Object.keys(registry?.drives||{}),...(["satisfy","inhibit","stimulate"].includes(k)?["fatigue"]:[])].filter(a=>!(a in v));if(allowed.length){let target=allowed[0];const row=el("div","mind-field");row.append(select(allowed,target,a=>target=a),button("添加联动",()=>{v[target]=["cross","thought_links"].includes(k)?{}:k==="themes"?"":k==="satisfy"||k==="inhibit"?.9:k==="stimulate"?.03:.1;render();}));d.append(row);}}return d;}
  let choices=null;if(k==="fallback")choices=[null,...(obj.links||[])];if(k==="type"&&path.includes("hooks"))choices=["state","time","event","after_silence"];if(k==="drive"&&path.includes("hooks"))choices=["*",...Object.keys(registry?.drives||{})];if(k==="action"&&path.includes("hooks"))choices=["auto","write","recall"];if(k==="event"&&path.includes("hooks"))choices=["reply","dream","thought"];if(k==="model_provider")choices=["follow","codex","claude_code_cli","anthropic_compatible","openai_compatible"];
  if(choices)return field(name,select(choices,v,a=>{obj[k]=a===""?null:a;if(k==="type"){Object.assign(obj,{drive:obj.drive||"*",threshold:obj.threshold??.6,hour:obj.hour??12,minute:obj.minute??0,event:obj.event||"reply",silence_minutes:obj.silence_minutes??180});render();}}),HELP[k]);
  const n=el("input");n.type=typeof v==="boolean"?"checkbox":typeof v==="number"?"number":k==="color"?"color":"text";if(n.type==="number"){n.step="any";n.autocomplete="off";}if(n.type==="checkbox"){n.checked=v;n.className="pill-switch";n.setAttribute("role","switch");}else n.value=v??"";n.addEventListener("input",()=>obj[k]=n.type==="checkbox"?n.checked:n.type==="number"?Number(n.value):n.value);return field(name,n,HELP[k]);
 }
 function hookSettings(area, data, render) {
  const groups = [
   ["model", "模型与开关", ["enabled", "conversation_id"]],
   ["quota", "频率与额度", ["decision_interval", "action_cooldown", "daily_limit"]],
   ["night", "夜间规则", ["allow_night", "timezone", "night_start", "night_end"]],
   ["actions", "行动能力", ["enabled_actions"]],
   ["triggers", "触发规则", ["hooks"]],
  ];
  const known = new Set(["model_provider", "profile_id", "model", ...groups.flatMap(([, , keys]) => keys)]);
  for (const [kind, title, keys] of groups) {
   const modelGroup = kind === "model";
   const group = el(modelGroup ? "section" : "details", "mind-config-section mind-settings-group");
   group.setAttribute("data-group", kind);
   group.append(el(modelGroup ? "h4" : "summary", "", title));
   if (modelGroup) {
    const picker = el("select");
    renderTextModelSelect(picker, data, "跟随聊天模型");
    picker.addEventListener("change", () => Object.assign(data, textModelSelection(picker.value)));
    group.append(field("Hook 模型", picker));
   }
   for (const key of keys) {
    if (!Object.hasOwn(data, key)) continue;
    if (Array.isArray(data[key])) edit(data, key, [], render, group);
    else group.append(edit(data, key, [], render));
   }
   if (kind === "triggers") {
    for (const key of Object.keys(data).filter(key => !known.has(key))) group.append(edit(data, key, [], render));
   }
   area.append(group);
  }
 }
 async function settingsPage(){
 const root = document.querySelector("#mindSettings"), requestId = ++seq, selected = section;
 const nav = el("div", "mind-tabs"), area = el("div", "mind-paper");
 const opts = [["drives","情绪与驱力"],["thoughts","念头"],["dreams","梦境"],["inner-actions","Hook 与行动"]];
 nav.setAttribute("role", "group");
 nav.setAttribute("aria-label", "内心调节器分类");
 for (const [key, title] of opts) {
  const tab = button(title, () => { section = key; settingsPage(); }, key === selected ? "active" : "");
  tab.setAttribute("aria-pressed", String(key === selected));
  nav.append(tab);
 }
 root.replaceChildren(nav, area);
 try{
  await loadRegistry();
  const r=await settings(selected);
  let data=JSON.parse(JSON.stringify(r.settings)),notice="";
  if (selected==="inner-actions") {
   try { await refreshModelPickerSettings(); }
   catch (error) { notice="模型列表读取失败："+error.message; }
  }
  function render(){
   if(requestId!==seq)return;
   const opened=[...area.querySelectorAll("details")].map(d=>d.open);
   if(selected==="drives")registry=data;
   area.replaceChildren(el("h3","",opts.find(x=>x[0]===selected)[1]));
   if(selected==="dreams")area.append(el("p","mind-caption","每天最多自动尝试一次。可手动生成梦境。"));
   if(selected==="inner-actions")hookSettings(area,data,render);
   else for(const k of Object.keys(data))area.append(edit(data,k,[],render));
   const status = el("p", "mind-caption", notice);
   const row = el("div", "mind-settings-actions");
   const save = button("保存配置", async e => {
    e.currentTarget.disabled = true;
    try {
     data = (await settings(selected, "PUT", data)).settings;
     notice = "已保存";
    } catch (e) { notice = e.message; }
    render();
   }, "secondary-button mind-settings-save");
   const reload = button("重新读取", () => settingsPage(), "secondary-button mind-settings-reload");
   const reset = button("恢复默认", async e => {
    e.currentTarget.disabled = true;
    try {
     const restored = selected === "drives"
       ? await settings("drives/reset", "POST")
       : await settings(selected, "PUT", r.defaults);
     data = restored.settings;
     notice = "已恢复默认";
    } catch (e) { notice = e.message; }
    render();
   }, "secondary-button mind-settings-reset");
   const resetNote = el("p", "mind-caption mind-settings-reset-note", "恢复默认会保留历史记录。");
   resetNote.id = "mindSettingsResetNote";
   reset.setAttribute("aria-describedby", resetNote.id);
   row.append(save, reload, reset);
   area.append(row, resetNote);
   if (selected === "dreams") {
    area.append(button("手动生成梦境", async e => {
     e.currentTarget.disabled = true;
     status.textContent = "正在生成…";
     try {
      const result = await center("dreams/generate", "POST");
      notice = result.status === "succeeded" ? "梦境已保存" : "未完成：" + result.status;
     } catch (e) { notice = e.message; }
     render();
    }, "secondary-button mind-settings-dream"));
   }
   area.append(status);
   [...area.querySelectorAll("details")].forEach((d,i)=>{if(opened[i])d.open=true;});
  }
  render();
 }catch(e){area.replaceChildren(el("p","mind-caption",e.message));}}
 function navigationState(){return {category,layer,section,actionSection,actionFilter};}
 function restoreNavigationState(s){if(!s)return;category=s.category??category;layer=s.layer??layer;section=s.section??section;actionSection=s.actionSection??actionSection;actionFilter=s.actionFilter??actionFilter;}
 return {overview,thoughts,inside,actions,settingsPage,insideCard,actionFooter,libraryTabs,setCategory,loadRegistry,label,dayLabel,moodColor,navigationState,restoreNavigationState,get category(){return category;},get layer(){return layer;},get registry(){return registry;}};
}
