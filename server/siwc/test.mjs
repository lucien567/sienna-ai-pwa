import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,writeFile,readFile,stat} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {spawn} from 'node:child_process';
import {get,createServer} from 'node:http';
import {once} from 'node:events';
import {responseBody,chatResponse} from './adapter.mjs';
import OpenAI from 'openai';

test('SDK serialization preserves the entire stable request and continuation prefix',async()=>{
  const captured=[];
  const body={model:'fixture-model',reasoning_effort:'low',messages:[
    {role:'system',content:'Stable instructions and capability catalog'},
    {role:'developer',content:[{type:'text',text:'Stable core memory and summary'}]},
    {role:'user',content:'First question'},
  ],tools:[{type:'function',function:{name:'home_read_skill',description:'Read a skill',parameters:{type:'object',properties:{}}}}]};
  async function capture(value) {
    const client=new OpenAI({apiKey:'synthetic-only',organization:null,project:null,maxRetries:0,logLevel:'off',
      fetch:async(url,options)=>{
        captured.push({url:String(url),body:options.body,headers:new Headers(options.headers)});
        return new Response('data: '+JSON.stringify({type:'response.completed',response:{id:'synthetic-response',output:[]}})+'\n\n',
          {headers:{'content-type':'text/event-stream'}});
      }});
    for await(const event of await client.responses.create(responseBody(value)))assert.equal(event.type,'response.completed');
  }
  await capture({...body,_timeout_ms:1000});
  await capture({...body,_timeout_ms:2000});
  assert.equal(captured[0].body,captured[1].body);
  assert.deepEqual([...captured[0].headers],[...captured[1].headers]);
  assert.equal(captured[0].url,'https://api.openai.com/v1/responses');
  assert.equal(captured[0].body,JSON.stringify(responseBody(body)));
  const output=[{type:'reasoning',id:'r',encrypted_content:'synthetic-encrypted'},
    {type:'function_call',call_id:'c',name:'home.home_read_skill',arguments:'{}'}];
  await capture({...body,messages:[...body.messages,
    {role:'assistant',...chatResponse({output}).choices[0].message},
    {role:'tool',tool_call_id:'c',content:'Actual tool receipt'}]});
  const initial=JSON.parse(captured[0].body),continued=JSON.parse(captured[2].body);
  assert.deepEqual(continued.input.slice(0,initial.input.length),initial.input);
  assert.deepEqual(continued.tools,initial.tools);
  assert.deepEqual(continued.input.slice(initial.input.length,initial.input.length+2),output);
  for(const request of captured) {
    const wire=JSON.parse(request.body);
    assert.equal(wire.previous_response_id,undefined);
    assert.equal(wire.prompt_cache_options,undefined);
    assert.equal(wire._timeout_ms,undefined);
  }
});

test('bridge sends cache affinity as a header and keeps it outside model input',async()=>{
  const dir=await fixture();await run(dir,'models');
  const body={model:'fixture-model',messages:[{role:'user',content:'Hello'}],_session_id:'synthetic-stable-session'};
  const result=await run(dir,'infer',body,'session-header');
  assert.equal(result.code,0);
  assert.equal(responseBody(body)._session_id,undefined);
  assert.ok(!JSON.stringify(responseBody(body)).includes('synthetic-stable-session'));
});

async function fixture({expired=false}={}) {
  const dir=await mkdtemp(join(tmpdir(),'siwc-test-'));
  await writeFile(join(dir,'connection.json'),JSON.stringify({version:1,clientId:'synthetic-client',subject:'synthetic-subject',status:'connected',scopes:['chatgpt.tokens.use.direct'],savedAt:new Date().toISOString(),credentials:{accessToken:'synthetic-old-access',refreshToken:'synthetic-old-refresh',expiresAt:Date.now()+(expired?-1000:3600000)}}),{mode:0o600});
  return dir;
}
async function run(dir,op,body={},mode) {
  const child=spawn(process.execPath,['--import',new URL('./test-fixture.mjs',import.meta.url).pathname,new URL('./bridge.mjs',import.meta.url).pathname,dir,op],{env:{...process.env,SIWC_FIXTURE:mode || ''}});
  child.stdin.end(JSON.stringify(body));
  let out='',err='';child.stdout.on('data',data=>out+=data);child.stderr.on('data',data=>err+=data);
  const code=await new Promise(resolve=>child.on('close',resolve));
  assert.equal(err,'');
  assert.ok(!out.includes('synthetic-old-access') && !out.includes('synthetic-new-access') && !out.includes('synthetic-new-refresh'));
  return {code,events:out.trim().split('\n').filter(Boolean).map(line=>JSON.parse(line))};
}
test('wire shape keeps stable prefix, namespaced tool order and raw reasoning continuation',()=>{
  const output=[{type:'reasoning',id:'r',encrypted_content:'synthetic-encrypted'}, {type:'function_call',call_id:'call-1',name:'home_read_skill',arguments:'{}'}];
  const message=chatResponse({output,model:'fixture-model'}).choices[0].message;
  const body=responseBody({model:'fixture-model',messages:[{role:'system',content:'stable'}, {role:'assistant',...message}, {role:'tool',tool_call_id:'call-1',content:'actual receipt'}],tools:[{type:'function',function:{name:'home_read_skill',parameters:{type:'object'}}}]});
  assert.deepEqual(body.input[0],{role:'developer',content:'stable'});
  assert.deepEqual(body.input.slice(1,3),output);
  assert.deepEqual(body.input[3],{type:'function_call_output',call_id:'call-1',output:'actual receipt'});
  assert.equal(body.tools[0].tools[0].name,'home_read_skill');
  assert.equal(body.store,false);assert.equal(body.stream,true);
  assert.equal(body.previous_response_id,undefined);
});
test('model discovery preserves hidden, non-API and future entries with server metadata',async()=>{
  const dir=await fixture();const result=await run(dir,'models');assert.equal(result.code,0);
  assert.deepEqual(result.events[0].result.map(m=>m.model),['fixture-model','hidden-model','non-api-model','future-model']);
  assert.equal(result.events[0].result[1].visibility,'hide');
  assert.equal(result.events[0].result[2].supported_in_api,false);
  assert.equal(result.events[0].result[3].supported_in_api,null);
  assert.deepEqual(result.events[0].result[0].supported_reasoning_efforts,['low','high']);
  assert.equal((await stat(join(dir,'models.json'))).mode&0o777,0o600);
  assert.equal((await stat(dir)).mode&0o777,0o700);
});
test('SDK streams completion and original usage, while rejecting truncated SSE',async()=>{
  const dir=await fixture();await run(dir,'models');
  const body={model:'fixture-model',messages:[{role:'user',content:'Hello'}]};
  const result=await run(dir,'infer',body);assert.equal(result.code,0);
  const final=result.events.find(e=>e.result).result;
  assert.equal(final.choices[0].message.content,'Fixture reply.');assert.equal(final.usage.input_tokens_details.cached_tokens,4);
  assert.equal(final.usage.input_tokens_details.cache_write_tokens,2);
  assert.equal((await run(dir,'infer',body,'truncated')).events.at(-1).error.code,'stream_interrupted');
});
test('SDK connection errors preserve the underlying transport code without retry',async()=>{
  const dir=await fixture();await run(dir,'models');
  const result=await run(dir,'infer',{model:'fixture-model',messages:[{role:'user',content:'Hello'}]},'connection-error');
  assert.equal(result.code,1);
  assert.equal(result.events.at(-1).error.code,'UND_ERR_CONNECT_TIMEOUT');
  assert.equal(result.events.at(-1).error.type,'Error');
});
test('a local stream deadline remains a timeout when the SDK swallows abort',async()=>{
  const dir=await fixture();await run(dir,'models');
  const result=await run(dir,'infer',{model:'fixture-model',messages:[{role:'user',content:'Hello'}],_timeout_ms:50},'stream-timeout');
  assert.equal(result.code,1);
  assert.equal(result.events.at(-1).error.code,'inference_timeout');
  assert.ok(!result.events.some(e=>e.result));
});
test('refresh rotates and verifies credentials, invalid refresh requires reauthorization',async()=>{
  const dir=await fixture({expired:true});
  assert.equal((await run(dir,'models')).code,0);
  const saved=JSON.parse(await readFile(join(dir,'connection.json'),'utf8'));
  assert.equal(saved.credentials.refreshToken,'synthetic-new-refresh');assert.equal(saved.pendingRefresh,undefined);
  assert.equal((await stat(join(dir,'connection.json'))).mode&0o777,0o600);
  const invalid=await fixture({expired:true});
  assert.equal((await run(invalid,'models',{},'refresh-invalid')).code,1);
  assert.equal(JSON.parse(await readFile(join(invalid,'connection.json'),'utf8')).status,'reauth_required');
});
for(const [operation,mode] of [['infer','inference-unauthorized'],['models','catalog-unauthorized']])test(`${operation} 401 preserves renewable authorization without retry`,async()=>{
  const dir=await fixture();await run(dir,'models');
  const before=await readFile(join(dir,'connection.json'),'utf8');
  const result=await run(dir,operation,{model:'fixture-model',messages:[{role:'user',content:'Hello'}]},mode);
  assert.equal(result.code,1);
  assert.equal(result.events.at(-1).error.status,401);
  assert.equal(await readFile(join(dir,'connection.json'),'utf8'),before);
});
test('concurrent expired requests rotate refresh credentials only once',async()=>{
  const dir=await fixture({expired:true});
  const results=await Promise.all([run(dir,'models',{},'refresh-once'),run(dir,'models',{},'refresh-once')]);
  assert.deepEqual(results.map(r=>r.code),[0,0]);
  assert.equal(await readFile(join(dir,'refresh-count'),'utf8'),'1');
});
test('an open inference stream releases the credential lock for another request',async()=>{
  const dir=await fixture();await run(dir,'models');
  const child=spawn(process.execPath,['--import',new URL('./test-fixture.mjs',import.meta.url).pathname,new URL('./bridge.mjs',import.meta.url).pathname,dir,'infer'],{env:{...process.env,SIWC_FIXTURE:'delayed-completion'}});
  const closed=once(child,'close');
  let buffer='';
  const ready=new Promise(resolve=>child.stdout.on('data',data=>{
    buffer+=data;if(buffer.includes('"delta":"Fixture reply."'))resolve();
  }));
  child.stdin.end(JSON.stringify({model:'fixture-model',messages:[{role:'user',content:'Hello'}]}));
  try {
    await ready;
    const second=await run(dir,'infer',{model:'fixture-model',messages:[{role:'user',content:'Hello again'}]},'lock-no-wait');
    assert.equal(second.code,0,JSON.stringify(second.events));
    assert.equal(child.exitCode,null,'second request must finish before the first stream');
  } finally {child.kill();await closed;}
});
test('transport phases distinguish response headers, first event, text and completion',async()=>{
  const dir=await fixture();await run(dir,'models');
  const result=await run(dir,'infer',{model:'fixture-model',messages:[{role:'user',content:'PRIVATE_INPUT'}]});
  const phases=result.events.filter(e=>e.phase);
  assert.deepEqual(phases.map(e=>e.phase),['lock_started','lock_acquired','credentials_ready','request_submitted','response_headers','first_event','raw_first_text','response_completed']);
  assert.ok(phases.every(e=>Number.isFinite(e.elapsed_ms) && e.elapsed_ms>=0));
  assert.ok(phases.every((e,i)=>!i || e.elapsed_ms>=phases[i-1].elapsed_ms));
  assert.ok(!JSON.stringify(phases).includes('PRIVATE_INPUT'));
});
test('caller deadline reaches the bridge without entering the Responses input',async()=>{
  const dir=await fixture();await run(dir,'models');
  const body={model:'fixture-model',messages:[{role:'user',content:'Hello'}],_timeout_ms:600000,_deadline_ms:Date.now()+500};
  const result=await run(dir,'infer',body,'stream-timeout');
  assert.equal(result.events.at(-1).error.code,'inference_timeout');
  assert.equal(responseBody(body)._deadline_ms,undefined);
});
test('logout clears local secrets even if remote revocation cannot be confirmed',async()=>{
  const dir=await fixture();const result=await run(dir,'logout',{},'revoke-failed');
  assert.equal(result.code,1);
  const saved=JSON.parse(await readFile(join(dir,'connection.json'),'utf8'));
  assert.equal(saved.status,'disconnected');assert.equal(saved.credentials,undefined);
});
async function callbackRequest(url,headers={}) {
  return await new Promise((resolve,reject)=>get(url,{headers},res=>{
    let body='';res.on('data',data=>body+=data);
    res.on('end',()=>resolve({status:res.statusCode,headers:res.headers,body}));
  }).on('error',reject));
}
test('occupied callback port fails explicitly without choosing another redirect',async()=>{
  const server=createServer();
  await new Promise(resolve=>server.listen(18956,'127.0.0.1',resolve));
  try {
    const dir=await mkdtemp(join(tmpdir(),'siwc-login-test-'));
    const result=await run(dir,'login');
    assert.equal(result.code,1);
    assert.equal(result.events.at(-1).error.code,'callback_port_unavailable');
    assert.ok(!result.events.some(e=>e.authorization_url));
  } finally {await new Promise(resolve=>server.close(resolve));}
});
test('pending browser authorization does not block an already connected inference',async()=>{
  const dir=await fixture();await run(dir,'models');
  const child=spawn(process.execPath,['--import',new URL('./test-fixture.mjs',import.meta.url).pathname,new URL('./bridge.mjs',import.meta.url).pathname,dir,'login'],{env:process.env});
  const closed=once(child,'close');
  try {
    const [line]=await once(child.stdout,'data');
    assert.ok(JSON.parse(String(line)).authorization_url);
    const result=await run(dir,'infer',{model:'fixture-model',messages:[{role:'user',content:'Hello'}]},'lock-no-wait');
    assert.equal(result.code,0,JSON.stringify(result.events));
    assert.equal(result.events.at(-1).result.choices[0].message.content,'Fixture reply.');
  } finally {child.kill();await closed;}
});
for (const mismatch of [false,true]) test(`fresh OAuth validates identity and nonce (mismatch=${mismatch})`,async()=>{
  const dir=await mkdtemp(join(tmpdir(),'siwc-login-test-'));
  // The fixture signs the exact nonce captured from the official OAuth implementation.
  // A returning nonce mismatch must fail closed rather than expose an unverified session.
  const child=spawn(process.execPath,['--import',new URL('./test-fixture.mjs',import.meta.url).pathname,new URL('./bridge.mjs',import.meta.url).pathname,dir,'login'],{env:process.env});
  let buffer='',sent=false,callbackFailure;const events=[];
  child.stdout.on('data',data=>{buffer+=data;let newline;while((newline=buffer.indexOf('\n'))>=0){
    const line=buffer.slice(0,newline);buffer=buffer.slice(newline+1);const event=JSON.parse(line);events.push(event);
    if(event.authorization_url && !sent){sent=true;const url=new URL(event.authorization_url);
      assert.equal(url.searchParams.get('client_id'),'dynamic_agent_client');
      assert.ok(url.searchParams.get('scope').includes('chatgpt.tokens.use.direct'));
      assert.equal(url.searchParams.get('code_challenge_method'),'S256');
      const callback=new URL(url.searchParams.get('redirect_uri'));
      assert.equal(callback.origin,'http://127.0.0.1:18956');
      assert.equal(callback.pathname,'/auth/callback');
      callback.searchParams.set('state',url.searchParams.get('state'));callback.searchParams.set('code',mismatch ? 'wrong-nonce' : url.searchParams.get('nonce'));callback.searchParams.set('client_id','synthetic-client');
      void (async()=>{
        const invalid=new URL(callback);invalid.searchParams.set('state','unrelated-session');
        assert.equal((await callbackRequest(invalid)).status,400);
        assert.equal((await callbackRequest(callback,{host:'localhost:18956'})).status,404);
        const returned=await callbackRequest(callback);
        assert.equal(returned.status,200);
        assert.equal(returned.headers['cache-control'],'no-store');
        assert.ok(!returned.body.includes(callback.searchParams.get('code')));
        assert.ok(!returned.headers.location);
      })().catch(error=>{callbackFailure=error;child.kill();});
    }
  }});
  const code=await new Promise(resolve=>child.on('close',resolve));
  if(callbackFailure)throw callbackFailure;
  assert.equal(code,mismatch ? 1 : 0);
  if(mismatch)assert.equal(events.at(-1).error.code,'invalid_id_token');
  else assert.deepEqual(events.at(-1).result,{status:'connected',sharing:true});
  assert.equal(JSON.parse(await readFile(join(dir,'registration.json'),'utf8')).clientId,'synthetic-client');
  if(mismatch)await assert.rejects(readFile(join(dir,'connection.json')),{code:'ENOENT'});
  else assert.equal((await stat(join(dir,'connection.json'))).mode&0o777,0o600);
});
