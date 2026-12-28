import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
const read=name=>readFileSync(new URL(name,import.meta.url),'utf8');
const nav=read('./src/10-navigation.js');
const collection=read('./src/76-collection.js');
function navigation(from='chat'){
  const entries=[{view:from,depth:0,key:'root'}];
  let index=0;
  const view={scrollTop:0};
  const realm={AbortController,document:{querySelector:selector=>selector==="#collectionContent"?view:({})},views:{collection:view},
    renderedView:from,navigationCounter:0,restoringNavigation:false,fallbackNavigation:false,
    currentView:()=>entries[index].view,settleSurfaceTransition(){},closeTopHomeDialog:()=>false,
    showView(){
      const entry=entries[index];realm.renderedView=entry.view;
      if(entry.view==='collection'){
        vm.runInContext('collectionPage=JSON.parse(incoming)',Object.assign(realm,{incoming:JSON.stringify(entry)}));
        view.scrollTop=entry.scroll||0;
      }
    },
    window:{history:{get state(){return {siennaPage:entries[index]};},
      replaceState(state){entries[index]=state.siennaPage;},
      pushState(state){entries.splice(++index);entries[index]=state.siennaPage;},
      back(){this.go(-1);},go(delta){index+=delta;realm.showView();}}},
  };
  vm.createContext(realm);
  vm.runInContext(nav.slice(nav.indexOf('function currentHomeEntry()'),nav.indexOf('function closeTopHomeDialog()'))+
    nav.slice(nav.indexOf('function navigationBack('),nav.indexOf('function onHomeHistoryChange('))+
    nav.slice(nav.indexOf('function go('),nav.indexOf('function openSettings('))+
    collection.slice(0,collection.indexOf('async function collectionRequest('))+
    collection.slice(collection.indexOf('function collectionGo('),collection.indexOf('async function renderCollection(')),realm);
  return {realm,entries,view,get index(){return index;}};
}
test('repeated sibling tab switches keep a single history level and exit to the entry page',()=>{
  for(const from of ['home','chat','reading']){
    const n=navigation(from);
    n.realm.collectionGo(null,null,'image');
    for(const kind of ['work','image','work','image'])n.realm.collectionGo(null,null,kind,{replace:true});
    assert.equal(n.entries.length,2);
    assert.equal(n.entries[n.index].depth,1);
    n.realm.collectionBack();
    assert.equal(n.realm.currentView(),from);
    assert.equal(n.index,0);
  }
});
test('work and photo details return to the exact list, tab, loaded count and scroll',()=>{
  for(const kind of ['work','image']){
    const n=navigation();
    n.realm.collectionGo(null,null,kind);
    if(kind==='image')n.realm.collectionGo(2,null,kind);
    n.view.scrollTop=765;
    vm.runInContext('collectionPage.loaded=100',n.realm);
    n.realm.collectionGo(kind==='image'?2:null,42,kind);
    n.realm.collectionBack();
    assert.equal(n.entries[n.index].kind,kind);
    assert.equal(n.entries[n.index].imageId,null);
    assert.equal(n.entries[n.index].loaded,100);
    assert.equal(n.view.scrollTop,765);
    if(kind==='image')n.realm.collectionBack();
    n.realm.collectionBack();
    assert.equal(n.realm.currentView(),'chat');
  }
});
test('opening a saved detail from chat creates its matching list return destination',()=>{
  const n=navigation();
  n.realm.collectionGo(3,42,'work');
  assert.equal(n.entries[n.index].imageId,42);
  n.realm.collectionBack();
  assert.equal(n.realm.currentView(),'collection');
  assert.equal(n.entries[n.index].albumId,3);
  assert.equal(n.entries[n.index].imageId,null);
});

test('switching siblings restores each tab scroll and loaded count in the replaced history entry',()=>{
  const n=navigation();
  n.realm.collectionGo(null,null,'image');
  vm.runInContext('collectionPanels.set("work",{page:{scroll:812,loaded:100}})',n.realm);
  n.realm.collectionGo(null,null,'work',{replace:true});
  assert.equal(n.view.scrollTop,812);
  assert.equal(n.entries[n.index].loaded,100);
  assert.equal(n.entries[n.index].tabTransition,true);
  assert.equal(n.entries.length,2);
});

test('tab mount reuses the toolbar and content nodes, restores scroll once, and ignores stale transitions',()=>{
  const transitions=[],listeners={};
  const buttons=['image','work'].map(kind=>({dataset:{kind},classList:{toggle(){}},setAttribute(){}}));
  const tabs={dataset:{},querySelectorAll:()=>buttons};
  const menu={};
  const toolbar={children:[tabs,menu],querySelector:selector=>selector==='.collection-tabs'?tabs:menu};
  const content={scrollTop:0,childNodes:[],replaceChildren(body){this.childNodes=body.nodes;},
    querySelectorAll:()=>[],addEventListener(name,fn){listeners[name]=fn;}};
  const title={};
  const realm={AbortController,activeSurfaceTransition:null,currentView:()=> 'collection',
    document:{querySelector:selector=>({'#collectionContent':content,'#collectionToolbar':toolbar,'#collectionTitle':title})[selector]||{}},
    transitionSurface(update,options){transitions.push({update,...options});},
  };
  vm.createContext(realm);
  vm.runInContext(collection.slice(0,collection.indexOf('async function collectionRequest(')),realm);
  const first={nodes:[{id:'album'}]},second={nodes:[{id:'work'}]};
  realm.first=first;realm.second=second;
  vm.runInContext('collectionRenderId=1;mountCollection(first,{kind:"image",scroll:201,loaded:50},1,[])',realm);
  content.scrollTop=316;
  vm.runInContext('rememberCollectionPanel();collectionRenderId=2;mountCollection(second,{kind:"work",scroll:812,loaded:100},2,[],true)',realm);
  assert.equal(transitions.length,1);
  assert.equal(transitions[0].target,content);
  assert.equal(transitions[0].direction,'tab-forward');
  assert.equal(content.childNodes[0],first.nodes[0]); // Existing content stays until the shared transition applies.
  transitions[0].update();
  assert.equal(content.childNodes[0],second.nodes[0]);
  assert.equal(content.scrollTop,812);
  assert.equal(toolbar.children[0],tabs);
  assert.equal(tabs.dataset.kind,'work');
  assert.equal(title.textContent,'收藏馆');
  content.scrollTop=900;listeners.load();
  assert.equal(content.scrollTop,900); // Late images must not override a user's scroll.
  assert.equal(vm.runInContext('collectionPanels.get("image").page.scroll',realm),316);
  assert.equal(vm.runInContext('collectionPanels.get("image").nodes[0]',realm),first.nodes[0]);
  vm.runInContext('collectionRenderId=3;mountCollection(first,{kind:"image",scroll:316},3,[],true);collectionRenderId=4',realm);
  transitions[1].update();
  assert.equal(tabs.dataset.kind,'work'); // A superseded mount cannot overwrite the selected tab.
});
