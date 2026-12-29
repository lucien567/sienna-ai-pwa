// Credentials stay in this trusted local process and never cross the stdout protocol.
import {mkdir, readFile, writeFile, rename, chmod, lstat} from 'node:fs/promises';
import {join, resolve} from 'node:path';
import {randomUUID} from 'node:crypto';
import {setTimeout as delay} from 'node:timers/promises';
import lockfile from 'proper-lockfile';
import OpenAI from 'openai';
import {authorize, refreshConnection, revokeConnection} from './vendor/oauth.js';
import {responseBody, chatResponse} from './adapter.mjs';
import {requiresReauthentication} from './vendor/errors.js';

process.umask(0o077);
const dir = resolve(process.argv[2]);
const operation = process.argv[3];
const send = value => process.stdout.write(JSON.stringify(value)+'\n');
const read = async name => {try {return JSON.parse(await readFile(join(dir,name),'utf8'));} catch(e) {if(e.code==='ENOENT')return null;throw e;}};
async function save(name, value) {
  const path=join(dir,name), temp=path+'.'+randomUUID()+'.tmp';
  await writeFile(temp,JSON.stringify(value),{mode:0o600,flag:'wx'}); await rename(temp,path);
}
const session = c => ({status:c?.status || 'disconnected', sharing:c?.status==='connected' && !!c.credentials && c.scopes.includes('chatgpt.tokens.use.direct')});
const started=performance.now();
const phase=name=>{if(operation==='infer')send({phase:name,elapsed_ms:Math.round(performance.now()-started)});};
const cancelled=new AbortController();
process.once('SIGTERM',()=>cancelled.abort(Object.assign(new Error(),{code:'inference_cancelled'})));
let lifetime=cancelled.signal;
let callerDeadline;
async function acquireLock() {
  // Same 90-second contention budget, with cancellation between attempts.
  for(let attempt=0;;attempt++) {
    lifetime.throwIfAborted();
    try {
      const release=await lockfile.lock(dir,{realpath:false,stale:30000,retries:0});
      if(lifetime.aborted){await release();lifetime.throwIfAborted();}
      return release;
    } catch(e) {
      if(e.code!=='ELOCKED' || attempt===90)throw e;
      await delay(1000,undefined,{signal:lifetime});
    }
  }
}
async function saveLocked(name,value) {
  const release=await acquireLock();
  try {await save(name,value);} finally {await release();}
}
async function credentials() {
  let c=await read('connection.json');
  if (!session(c).sharing) throw Object.assign(new Error(), {code:'sign_in_required'});
  if (c.pendingRefresh || c.credentials.expiresAt <= Date.now()+60000) {
    const earliest=c.credentials.earliestRefreshAt;
    const earliestMs=typeof earliest==='number' ? earliest*1000 : Date.parse(earliest || '') || 0;
    if (!c.pendingRefresh && earliestMs>Date.now()) {
      if(c.credentials.expiresAt<=Date.now())throw Object.assign(new Error(),{code:'refresh_not_ready'});
      return c;
    }
    try {
      c=await refreshConnection(c,AbortSignal.any([lifetime,AbortSignal.timeout(60000)]),async rotation => {
        c={...c,pendingRefresh:rotation}; await save('connection.json',c);
      });
      await save('connection.json',c);
    } catch(e) {
      // Only a confirmed, unrecoverable refresh/identity failure invalidates the
      // connection. API admission errors cannot invalidate a renewable grant.
      if(requiresReauthentication(e) || ['account_mismatch','invalid_id_token'].includes(e.code)) {
        await save('connection.json',{version:1,clientId:c.clientId,status:'reauth_required',scopes:[],savedAt:new Date().toISOString()});
      }
      throw e;
    }
  }
  return c;
}
async function run() {
  let body;
  if(operation==='infer') {
    let source='';for await(const chunk of process.stdin)source+=chunk;
    body=JSON.parse(source);
    if(Number.isSafeInteger(body._deadline_ms)) {
      callerDeadline=AbortSignal.timeout(Math.max(0,body._deadline_ms-Date.now()));
      lifetime=AbortSignal.any([cancelled.signal,callerDeadline]);
    }
  }
  await mkdir(dir,{recursive:true,mode:0o700});
  if ((await lstat(dir)).isSymbolicLink()) throw Object.assign(new Error(),{code:'unsafe_storage'});
  await chmod(dir,0o700);
  phase('lock_started');
  let release=await acquireLock();
  phase('lock_acquired');
  try {
    if(operation==='status') {send({result:session(await read('connection.json'))});return;}
    if(operation==='login') {
      let host=await read('host.json');
      if(!host){host='urn:uuid:'+randomUUID();await save('host.json',host);}
      const previous=await read('connection.json') || await read('registration.json');
      // Browser consent can take minutes. Keep existing credentials usable while
      // waiting; only local registration/connection writes need this shared lock.
      await release();release=async()=>{};
      const c=await authorize({appName:'Sienna Home',appId:'sienna-home-siwc',redirectPort:18956,sendHostId:true,
        openBrowser:url=>send({authorization_url:url})},previous,host,AbortSignal.any([lifetime,AbortSignal.timeout(15*60000)]),{
        reconsent:Boolean(previous?.clientId),
        onRegistration:async clientId=>saveLocked('registration.json',{version:1,clientId,status:'disconnected',scopes:[],savedAt:new Date().toISOString()}),
      });
      release=await acquireLock();
      await save('connection.json',c);send({result:session(c)});return;
    }
    if(operation==='logout') {
      const c=await read('connection.json');
      let failure;
      try {if(c?.credentials || c?.pendingRefresh)await revokeConnection(c);} catch(e) {failure=e;}
      if(c)await save('connection.json',{version:1,clientId:c.clientId,status:'disconnected',scopes:[],savedAt:new Date().toISOString()});
      if(failure)throw failure;
      send({result:{status:'disconnected',sharing:false}});return;
    }
    const c=await credentials();
    phase('credentials_ready');
    await release();release=async()=>{};
    lifetime.throwIfAborted();
    if(operation==='models') {
      const r=await fetch('https://api.openai.com/v1/models',{headers:{authorization:`Bearer ${c.credentials.accessToken}`},redirect:'error',signal:AbortSignal.any([lifetime,AbortSignal.timeout(60000)])});
      if(!r.ok)throw Object.assign(new Error(),{status:r.status,code:r.status===401?'invalid_token':'model_catalog_failed'});
      const data=await r.json();
      if(!Array.isArray(data.models))throw Object.assign(new Error(),{code:'invalid_model_catalog'});
      // Preserve the service catalog; visibility and API support are information,
      // not a local permission decision. Actual requests remain service-authorized.
      const models=data.models.filter(m=>typeof m.slug==='string' && m.slug).map(m=>({
        id:m.slug,model:m.slug,display_name:m.display_name || m.slug,input_modalities:m.input_modalities || [],
        visibility:typeof m.visibility==='string' ? m.visibility : null,
        supported_in_api:typeof m.supported_in_api==='boolean' ? m.supported_in_api : null,
        supported_reasoning_efforts:(m.supported_reasoning_levels || []).map(r=>r.effort),default_reasoning_effort:m.default_reasoning_level || '',
      }));
      await saveLocked('models.json',models);send({result:models});return;
    }
    if(operation!=='infer')throw Object.assign(new Error(),{code:'unsupported_operation'});
    const model=(await read('models.json') || []).find(m=>m.model===body.model);
    if(!model)throw Object.assign(new Error(),{code:'model_not_available'});
    if(body.reasoning_effort && !model.supported_reasoning_efforts.includes(body.reasoning_effort))throw Object.assign(new Error(),{code:'unsupported_reasoning_effort'});
    const client=new OpenAI({apiKey:c.credentials.accessToken,baseURL:'https://api.openai.com/v1',organization:null,project:null,
      maxRetries:0,logLevel:'off',fetchOptions:{redirect:'error'},
      fetch:async(...args)=>{phase('request_submitted');const response=await fetch(...args);phase('response_headers');return response;},
      defaultHeaders:{authorization:`Bearer ${c.credentials.accessToken}`,'openai-organization':null,'openai-project':null}});
    const signal=AbortSignal.any([lifetime,AbortSignal.timeout(Number.isSafeInteger(body._timeout_ms) && body._timeout_ms > 0 ? body._timeout_ms : OpenAI.DEFAULT_TIMEOUT)]);
    let completed;
    try {
      signal.throwIfAborted();
      const stream=await client.responses.create(responseBody(body),{signal,
        ...(body._session_id ? {headers:{session_id:body._session_id}} : {})});
      let firstEvent=true,firstText=true;
      for await(const event of stream) {
        if(firstEvent){phase('first_event');firstEvent=false;}
        if(event.type==='response.output_text.delta') {
          if(firstText && event.delta){phase('raw_first_text');firstText=false;}
          send({delta:event.delta});
        }
        if(event.response?.usage)send({usage:event.response.usage,model:event.response.model});
        if(event.type==='response.completed'){completed=event.response;phase('response_completed');}
        if(['response.failed','response.incomplete','error'].includes(event.type))throw Object.assign(new Error(),{code:event.response?.error?.code || event.code || event.type});
      }
    } catch(e) {
      if(signal.aborted && !completed)throw Object.assign(new Error(),{code:cancelled.signal.aborted ? 'inference_cancelled' : 'inference_timeout'});
      throw e;
    }
    if(!completed)throw Object.assign(new Error(),{code:signal.aborted ? (cancelled.signal.aborted ? 'inference_cancelled' : 'inference_timeout') : 'stream_interrupted'});
    send({result:chatResponse(completed)});
  } finally {await release();}
}
try {await run();} catch(e) {
  const safe=value=>typeof value==='string' && /^[a-zA-Z0-9_.-]{1,100}$/.test(value) ? value : undefined;
  const cause=safe(e.cause?.cause?.code) || safe(e.cause?.code);
  const status=Number.isInteger(e.status) ? e.status : undefined;
  const code=(callerDeadline?.aborted ? 'inference_timeout' : cancelled.signal.aborted ? 'inference_cancelled' : undefined) || safe(e.code) || cause || (status ? `http_${status}` : 'siwc_unavailable');
  send({error:{code,status,type:safe(e.name),cause_code:cause}});process.exitCode=1;
}
