// Offline test transport. Loaded only by `node --import` in test.mjs.
import {generateKeyPair, exportJWK, SignJWT} from 'jose';
import lockfile from 'proper-lockfile';
import {readFile,writeFile} from 'node:fs/promises';
import {join} from 'node:path';
if(process.env.SIWC_FIXTURE==='lock-no-wait') {
  const lock=lockfile.lock;
  lockfile.lock=(path,options)=>lock(path,{...options,retries:0});
}
const {publicKey,privateKey}=await generateKeyPair('RS256');
const key={...await exportJWK(publicKey),kid:'fixture',use:'sig',alg:'RS256'};
const issuer='https://auth.openai.com';
globalThis.fetch=async (url,options={}) => {
  const address=String(url);
  const json=body=>Response.json(body);
  if(address.endsWith('/.well-known/openid-configuration'))return json({issuer,authorization_endpoint:issuer+'/api/accounts/authorize',token_endpoint:issuer+'/api/accounts/oauth/token',jwks_uri:issuer+'/jwks',revocation_endpoint:issuer+'/revoke'});
  if(address.endsWith('/jwks'))return json({keys:[key]});
  if(address.endsWith('/revoke')) {
    return process.env.SIWC_FIXTURE==='revoke-failed' ? new Response('',{status:400}) : new Response('');
  }
  if(address.endsWith('/api/accounts/oauth/token')) {
    if(process.env.SIWC_FIXTURE==='refresh-invalid')return new Response(JSON.stringify({error:'invalid_grant'}),{status:400});
    if(process.env.SIWC_FIXTURE==='refresh-once') {
      const path=join(process.argv[2],'refresh-count');
      const count=Number(await readFile(path,'utf8').catch(()=>0));
      await writeFile(path,String(count+1));
    }
    const fields=new URLSearchParams(options.body);
    if(fields.get('grant_type')==='authorization_code' && fields.get('redirect_uri')!=='http://127.0.0.1:18956/auth/callback')throw new Error('callback URI changed during exchange');
    const claims={nonce:fields.get('grant_type')==='authorization_code' ? fields.get('code') : undefined};
    const id=await new SignJWT(claims).setProtectedHeader({alg:'RS256',kid:'fixture'}).setIssuer(issuer)
      .setAudience(fields.get('client_id')).setSubject('synthetic-subject').setIssuedAt().setExpirationTime('1h').sign(privateKey);
    return json({access_token:'synthetic-new-access',refresh_token:'synthetic-new-refresh',id_token:id,token_type:'Bearer',expires_in:3600,
      scope:'openid profile email offline_access resource.invoke chatgpt.tokens.use.direct'});
  }
  if(address==='https://api.openai.com/v1/models' && process.env.SIWC_FIXTURE==='catalog-unauthorized')return new Response(JSON.stringify({error:{code:'invalid_token'}}),{status:401});
  if(address==='https://api.openai.com/v1/models')return json({models:[
    {slug:'fixture-model',display_name:'Fixture',visibility:'list',supported_in_api:true,input_modalities:['text','image'],supported_reasoning_levels:[{effort:'low'},{effort:'high'}],default_reasoning_level:'low'},
    {slug:'hidden-model',visibility:'hide',supported_in_api:true},
    {slug:'non-api-model',visibility:'list',supported_in_api:false},
    {slug:'future-model',visibility:'hide'},
  ]});
  if(address==='https://api.openai.com/v1/responses') {
    if(process.env.SIWC_FIXTURE==='inference-unauthorized')return new Response(JSON.stringify({error:{code:'invalid_token'}}),{status:401});
    if(process.env.SIWC_FIXTURE==='session-header' && new Headers(options.headers).get('session_id')!=='synthetic-stable-session')throw new Error('session header missing');
    if(process.env.SIWC_FIXTURE==='connection-error')throw new TypeError('synthetic network failure',{cause:Object.assign(new Error(),{code:'UND_ERR_CONNECT_TIMEOUT'})});
    const body=JSON.parse(options.body);
    if(body.store!==false || body.stream!==true || !Array.isArray(body.input))throw new Error('invalid wire body');
    if(body.tools?.some(tool=>tool.type!=='namespace'))throw new Error('non-namespace tool');
    if(process.env.SIWC_FIXTURE==='stream-timeout')return new Response(new ReadableStream({start(controller){
      const timer=setTimeout(()=>controller.close(),1000);
      const abort=()=>{clearTimeout(timer);controller.error(new DOMException('synthetic stream aborted','AbortError'));};
      if(options.signal.aborted)abort();else options.signal.addEventListener('abort',abort,{once:true});
    }}),{headers:{'content-type':'text/event-stream'}});
    const response={id:'synthetic-response',model:body.model,status:'completed',
      output:[{type:'message',id:'synthetic-message',role:'assistant',content:[{type:'output_text',text:'Fixture reply.',annotations:[]}]}],
      usage:{input_tokens:14,output_tokens:8,total_tokens:22,input_tokens_details:{cached_tokens:4,cache_write_tokens:2},output_tokens_details:{reasoning_tokens:0}}};
    const events=[{type:'response.output_text.delta',delta:'Fixture reply.'},
      ...(process.env.SIWC_FIXTURE==='truncated' ? [] : [{type:'response.completed',response}])];
    if(process.env.SIWC_FIXTURE==='delayed-completion')return new Response(new ReadableStream({start(controller){
      controller.enqueue(new TextEncoder().encode('data: '+JSON.stringify(events[0])+'\n\n'));
      const timer=setTimeout(()=>{controller.enqueue(new TextEncoder().encode('data: '+JSON.stringify(events[1])+'\n\n'));controller.close();},15000);
      options.signal.addEventListener('abort',()=>{clearTimeout(timer);controller.error(new DOMException('aborted','AbortError'));},{once:true});
    }}),{headers:{'content-type':'text/event-stream'}});
    return new Response(events.map(e=>'data: '+JSON.stringify(e)+'\n\n').join(''),{headers:{'content-type':'text/event-stream'}});
  }
  throw new Error('Unexpected fixture URL');
};
