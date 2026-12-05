// Install as ~/.pi/agent/extensions/pi-api-menu.ts. Run /api in native Pi.
// No Home backend dependency. Real credentials stay in local models.json.
import {readFileSync,writeFileSync,renameSync,mkdirSync,unlinkSync,chmodSync} from "node:fs";
import {homedir} from "node:os";
import {join} from "node:path";
import {randomUUID} from "node:crypto";

function modelIds(data) {
  if (!Array.isArray(data?.data)) throw new Error("invalid");
  return [...new Set(data.data.map(m=>m?.id).filter(id=>typeof id==="string"&&id.length>0&&id.length<=300&&!/[\x00-\x1f\x7f]/.test(id)))].sort();
}

function modelsAddress(base,api) {
  return base+(api==="anthropic-messages"&&!base.endsWith("/v1")?"/v1":"")+"/models";
}

function withModel(previous,connection,id) {
  const same=previous&&previous.baseUrl===connection.baseUrl&&previous.api===connection.api;
  const models=same&&Array.isArray(previous.models)?[...previous.models]:[];
  if(!models.some(m=>m.id===id))models.push({id,input:["text"]});
  return {...connection,models};
}

const dir=process.env.PI_CODING_AGENT_DIR||join(homedir(),".pi","agent");
const path=join(dir,"models.json"), prefix="pi-local-";
const own=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);
function readConfig(){
  let raw;
  try{raw=readFileSync(path,"utf8")}catch(e){if(e.code!=="ENOENT")throw e;raw=null}
  const config=raw===null?{providers:{}}:JSON.parse(raw);
  if(!config||typeof config!=="object"||Array.isArray(config))throw Error("invalid");
  if(!own(config,"providers"))config.providers={};
  if(!config.providers||typeof config.providers!=="object"||Array.isArray(config.providers))throw Error("invalid");
  return {raw,config};
}
function save(snapshot){
  if(readConfig().raw!==snapshot.raw)throw Error("conflict");
  mkdirSync(dir,{recursive:true,mode:0o700});
  const tmp=path+"."+randomUUID()+".tmp";
  try{
    writeFileSync(tmp,JSON.stringify(snapshot.config,null,2)+"\n",{mode:0o600,flag:"wx"});
    renameSync(tmp,path);chmodSync(path,0o600);
  }finally{try{unlinkSync(tmp)}catch{}}
}
function baseAddress(value){
  const u=new URL(value.trim());
  if(u.username||u.password||u.search||u.hash)throw Error("invalid");
  if(u.protocol!=="https:"&&!(u.protocol==="http:"&&["localhost","127.0.0.1","[::1]"].includes(u.hostname)))throw Error("invalid");
  return u.href.replace(/\/+$/,"");
}
async function secret(ui,keep){
  return ui.custom((tui,_theme,_keys,done)=>{
    let value="";
    return {
      render(width){return [(keep?"API key (Enter to keep old key)":"API key (hidden)").slice(0,width),
        "*".repeat(Math.min(value.length,Math.max(0,width-1))),
        "Enter: save | Esc: cancel".slice(0,width)]},
      invalidate(){},
      handleInput(data){
        if(data==="\x1b"||data==="\x03"){done(undefined);return}
        if(data==="\r"||data==="\n"){done(value);return}
        if(data==="\x7f"||data==="\b")value=value.slice(0,-1);
        else{
          const pasted=data.replace(/^\x1b\[200~/,"").replace(/\x1b\[201~$/,"");
          if(/^[\x21-\x7e]+$/.test(pasted))value=(value+pasted).slice(0,8192);
        }
        tui.requestRender();
      }
    };
  });
}
async function discover(connection){
  const endpoint=modelsAddress(baseAddress(connection.baseUrl),connection.api);
  const headers=connection.api==="anthropic-messages"?
    {"x-api-key":connection.apiKey,"anthropic-version":"2023-06-01"}:
    {"Authorization":"Bearer "+connection.apiKey};
  const signal=AbortSignal.timeout(20000);
  const ids=new Set();let cursor;
  for(let i=0;i<10;i++){
    const url=new URL(endpoint);
    if(cursor)url.searchParams.set("after_id",cursor);
    const response=await fetch(url,{headers,signal,redirect:"error"});
    if(!response.ok)throw Error("HTTP "+response.status);
    const data=await response.json();
    for(const id of modelIds(data))ids.add(id);
    if(connection.api!=="anthropic-messages"||!data.has_more||typeof data.last_id!=="string"||data.last_id===cursor)break;
    cursor=data.last_id;
  }
  return [...ids].sort();
}
async function getList(ui,connection){
  ui.setStatus("pi-api","正在获取模型…");
  try{return await discover(connection)}
  catch(e){
    const message=/^HTTP [0-9]{3}$/.test(e?.message||"")?e.message:"连接失败或响应格式不支持";
    ui.notify("获取模型失败："+message+"。可以手动添加。","warning");
  }finally{ui.setStatus("pi-api",undefined)}
}
async function pickModel(ui,connection){
  const mode=await ui.select("模型来源",["自动获取模型","手动输入模型 ID"]);
  if(mode==="自动获取模型"){
    const ids=await getList(ui,connection);
    if(ids?.length){
      while(true){
        const filter=await ui.input("搜索模型（留空显示前 100 项）","");
        if(filter===undefined)return;
        const found=ids.filter(id=>id.toLowerCase().includes(filter.toLowerCase()));
        if(found.length)return ui.select("选择模型（共匹配 "+found.length+" 项）",found.slice(0,100));
        ui.notify("没有匹配的模型，请重新搜索。","warning");
      }
    }
    if(!await ui.confirm("手动添加","获取失败或列表为空，改为手动输入？"))return;
  }else if(mode!=="手动输入模型 ID")return;
  const id=(await ui.input("模型 ID",""))?.trim();
  if(id&&modelIds({data:[{id}]}).length)return id;
}
async function editConnection(ui,previous){
  const address=await ui.input("API Base URL（按服务商要求填写 /v1）",previous?.baseUrl||"");
  if(address===undefined)return;
  let baseUrl;
  try{baseUrl=baseAddress(address)}catch{ui.notify("请输入有效 HTTPS 地址；HTTP 仅允许本机。","error");return}
  const apis=["openai-completions","openai-responses","anthropic-messages"];
  if(previous?.api&&apis.includes(previous.api)){apis.splice(apis.indexOf(previous.api),1);apis.unshift(previous.api)}
  const api=await ui.select("接口协议",apis);
  if(!api)return;
  const keep=Boolean(previous?.apiKey&&previous.baseUrl===baseUrl&&previous.api===api);
  const key=await secret(ui,keep);
  if(key===undefined)return;
  const apiKey=key||(keep?previous.apiKey:"");
  if(typeof apiKey!=="string"||!apiKey||/^[!$]/.test(apiKey)){ui.notify("请输入有效 API Key；无密钥本地服务可填 local。","error");return}
  return {baseUrl,api,apiKey};
}
export default function(pi){
  pi.registerCommand("api",{
    description:"独立 API 配置、获取模型与连接检查",
    handler:async(_args,ctx)=>{
      if(!ctx.hasUI)return;
      const ui=ctx.ui;
      try{
        const snapshot=readConfig(),providers=snapshot.config.providers;
        const names=Object.keys(providers).filter(n=>n.startsWith(prefix));
        const action=await ui.select("Pi 独立 API 设置",[
          "新增 API 连接","编辑 API 连接","获取或添加模型","测试 API 连接","删除 API 连接","设置默认模型（使用 /model）","退出"]);
        if(!action||action==="退出")return;
        if(action==="设置默认模型（使用 /model）"){ui.notify("输入 /model，选中模型后按 Ctrl+S 保存默认模型。","info");return}
        let name,connection,previous;
        if(action==="新增 API 连接"){
          const label=(await ui.input("连接名称（英文、数字、短横线）",""))?.trim();
          if(!label)return;
          if(!/^[a-zA-Z0-9_-]{1,40}$/.test(label)){ui.notify("连接名称无效。","error");return}
          name=prefix+label;
          if(own(providers,name)){ui.notify("连接已存在，请使用编辑。","warning");return}
          connection=await editConnection(ui,undefined);
        }else{
          if(!names.length){ui.notify("尚未新增独立 API 连接。原有配置未改动。","info");return}
          name=await ui.select("选择独立 API 连接",names);
          if(!name)return;
          previous=providers[name];
          if(action==="删除 API 连接"){
            let settings;
            try{settings=JSON.parse(readFileSync(join(dir,"settings.json"),"utf8"))}catch(e){if(e.code!=="ENOENT")throw e}
            if(ctx.model?.provider===name||settings?.defaultProvider===name){ui.notify("请先使用 /model 切换当前和默认模型，再删除。","warning");return}
            if(!await ui.confirm("删除连接","确认删除 "+name+"？历史会话文件不会删除。"))return;
            delete providers[name];save(snapshot);ui.notify("已删除连接。请使用 /model 刷新列表。","info");return;
          }
          if(action==="测试 API 连接"){
            const ids=await getList(ui,previous);
            if(ids)ui.notify("模型列表接口可访问，共 "+ids.length+" 个模型。未测试实际对话。","info");
            return;
          }
          connection=action==="编辑 API 连接"?await editConnection(ui,previous):
            {baseUrl:previous.baseUrl,api:previous.api,apiKey:previous.apiKey};
        }
        if(!connection)return;
        if(previous&&(previous.baseUrl!==connection.baseUrl||previous.api!==connection.api)&&
          !await ui.confirm("连接已改变","更换地址或协议会清除该连接旧模型列表。是否继续？"))return;
        const id=await pickModel(ui,connection);
        if(!id)return;
        providers[name]=withModel(previous,connection,id);save(snapshot);
        ui.notify("配置已保存。输入 /model 选择新模型，Ctrl+S 设为默认；若未显示，重启 Pi。","info");
      }catch{
        ui.notify("配置未能完成，请检查 models.json 格式或是否有其他进程同时修改。","error");
      }
    }
  });
}
