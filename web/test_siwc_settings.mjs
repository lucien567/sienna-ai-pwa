import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const source=readFileSync(new URL('./src/30-settings.js',import.meta.url),'utf8');
const part=(start,end)=>source.slice(source.indexOf(start),source.indexOf(end));
function fixture() {
  const profiles=[
    {id:'normal',model:'normal',visibility:'list',supported_in_api:true},
    {id:'future-hidden',model:'future-hidden',visibility:'hide',supported_in_api:false,
     supported_reasoning_efforts:['future-depth'],default_reasoning_effort:'future-depth'},
  ];
  const config={provider_id:'siwc',active_profile_id:'future-hidden',authorization:{sharing:true},profiles};
  const requests=[];
  const context=vm.createContext({
    API:'/relay',providerId:'siwc',settingsData:[config],chatModelSettings:{reasoning_efforts:{}},
    codexModels:[],codexModelCapabilities:[],ROUTES:[['siwc','ChatGPT 订阅']],
    localCliHint:()=>'',modelSwitchPending:false,updateModelPill(){},renderModelSheet(){},
    window:{},showMemoryToast(message){throw new Error(message);},
    Option:function(label,value){this.label=label;this.value=value;},
    document:{createElement(tag){return {tag,children:[],append(...children){this.children.push(...children);}};},
      querySelector:()=>({value:''}),querySelectorAll:()=>[]},
    fetch:async(url,options)=>{
      requests.push({url,body:JSON.parse(options.body)});
      return {ok:true,json:async()=>({claude:[{...config,profiles:profiles.map(p=>p.id==='future-hidden' ? {...p,reasoning_effort:requests.at(-1).body.effort}:p)}]})};
    },
  });
  vm.runInContext(part('function codexCapability(','function updateModelPill(')+
    part('function modelConnectionLabel(','function textModelSelection(')+
    part('async function saveReasoningEffort(','async function refreshModelPickerSettings(')+
    part('async function siwcRequest(','async function pollSIWC('),context);
  return {context,profiles,requests};
}
test('the full SIWC catalog stays selectable and hidden entries are grouped and labelled',()=>{
  const {context,profiles}=fixture();
  const items=context.availableChatModels();
  assert.deepEqual(Array.from(items,item=>item.model),['normal','future-hidden']);
  assert.match(items[1].display_name,/服务端隐藏/);
  assert.match(items[1].display_name,/不支持 API/);
  const groups=context.siwcModelOptions(profiles);
  assert.deepEqual(Array.from(groups,g=>g.children[0].value),['normal','future-hidden']);
  assert.match(groups[1].label,/隐藏/);
});
test('chat reasoning uses the same dynamic profile and saves through the existing SIWC endpoint',async()=>{
  const {context,requests}=fixture();
  assert.equal(context.activeChatModel().reasoning_effort,'future-depth');
  await context.saveReasoningEffort('future-depth',{disabled:false});
  assert.deepEqual(requests,[{url:'/relay/app/settings/siwc/reasoning',body:{model:'future-hidden',effort:'future-depth'}}]);
  assert.equal(context.activeChatModel().reasoning_effort,'future-depth');
  assert.equal(context.chatModelSettings.reasoning_efforts['future-hidden'],undefined);
});
