import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
const read = name => readFileSync(new URL(name, import.meta.url), 'utf8');
const nav = read('./src/10-navigation.js');
const settings = read('./src/30-settings.js');
test('structure is a settings history child; back preserves list and scroll using shared transitions', () => {
  const classes = new Set();
  const section = {dataset:{settingsCategory:'capabilities'},classList:{toggle(name,on){on?classes.add(name):classes.delete(name);}}};
  const view = {scrollTop:345,classList:{contains:()=>false}};
  const nodes = {'#settingsView':view,'#settingsCategories':{classList:{toggle(){}}},'#settingsTitle':{},'#settingsHome':{setAttribute(){}}};
  const entries = [{view:'settings',category:'',depth:0,key:'root'}, {view:'settings',category:'capabilities',depth:1,key:'center'}];
  let index=1;
  const transitions=[];
  const realm = {
    activeSettingsCategory:'capabilities',modelManagerKind:'llm',modelManagerMode:'use',settingsReturnView:'home',capabilityData:{},
    restoringNavigation:false,renderedView:'settings',fallbackNavigation:false,navigationCounter:0,
    currentView:()=> 'settings',settleSurfaceTransition(){},closeTopHomeDialog:()=>false,
    settingsScrollPositions:new Map(), SETTINGS_TITLES:{capabilities:'能力中心','capability-input':'模型输入结构'},
    document:{querySelector:key=>nodes[key], querySelectorAll:()=>[section]},
    transitionSurface(update, options){transitions.push(options.direction);update();},
    renderCapabilityInput(){},
    window:{history:{get state(){return {siennaPage:entries[index]};},replaceState(state){entries[index]=state.siennaPage;},pushState(state){entries.splice(++index);entries[index]=state.siennaPage;},back(){index--;realm.restoringNavigation=true;realm.showSettingsCategory(entries[index].category);realm.restoringNavigation=false;}}},
  };
  vm.createContext(realm);
  vm.runInContext(nav.slice(nav.indexOf('function currentHomeEntry()'),nav.indexOf('function closeTopHomeDialog()'))+
    nav.slice(nav.indexOf('function navigationBack('),nav.indexOf('function onHomeHistoryChange('))+
    settings.slice(settings.indexOf('function showSettingsCategory('),settings.indexOf('const memoryRecallForm')),realm);
  realm.showSettingsCategory('capability-input');
  assert.equal(entries[index].category,'capability-input');
  assert.equal(entries[index].depth,2);
  assert.equal(view.scrollTop,0);
  view.scrollTop=91;
  realm.navigationBack();
  assert.equal(realm.activeSettingsCategory,'capabilities');
  assert.equal(view.scrollTop,345);
  assert.deepEqual(transitions,['forward','back']);
  realm.navigationBack();
  assert.equal(realm.activeSettingsCategory,'');
  assert.equal(index,0);
});
test('structure entry is outside center and details use the shared top back control', () => {
  const html=read('./index.html');
  assert.match(html, /<\/section>\s*<footer[^>]*capability-input-footer/);
  assert.match(html, /data-settings-category="capability-input"/);
  assert.doesNotMatch(read('./src/34-capabilities.js'),/capabilityAction\("返回能力中心"/);
  assert.match(read('./src/80-events-and-startup.js'),/activeSettingsCategory==="capability-input"\)showSettingsCategory\("capabilities"\)/);
});
