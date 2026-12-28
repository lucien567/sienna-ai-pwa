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
  const realm={AbortController,document:{querySelector:()=>({})},views:{collection:view},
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
