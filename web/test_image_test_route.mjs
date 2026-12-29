import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const source = readFileSync(new URL('./src/30-settings.js', import.meta.url), 'utf8');
const helpers = source.slice(source.indexOf('function selectedImageTestRoute()'), source.indexOf('function updateImageTestControls()'));
const submit = source.slice(source.indexOf('imageTestForm.addEventListener("submit"'), source.indexOf('imageTestResume.onclick'));
function fixture(mode='native', channel='codex') {
  let handler, valid=false, checked=0;
  const requests=[];
  const context = vm.createContext({
    imageChannel:{value:channel}, imageRouteSelect:{value:mode},
    imageTestForm:{elements:{prompt:{value:'black shirt'}}, addEventListener(_type, callback) { handler=callback; }},
    imageTestButton:{disabled:false}, imageTestStatus:{textContent:''},
    imageForm:{elements:{base_url:{reportValidity() { checked++; return valid; }}, model:{reportValidity() { checked++; return valid; }}, edit_enabled:{checked:true}}},
    currentImageProfile:()=>({label:'external', base_url:'https://mock.test/v1', model:'external'}),
    currentImageModelInfo:()=>({reference_limit:1}),
    imageTestUploading:0, imageTestReferences:[],
    submitImageTest:(path, body)=>requests.push(JSON.parse(JSON.stringify({path,body}))),
    crypto:{randomUUID:()=> 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'},
  });
  vm.runInContext(helpers+submit, context);
  return {context,requests,run:()=>handler({preventDefault(){}}),validate:()=>{valid=true;},checked:()=>checked};
}

test('native draft selection bypasses external form and sends the chosen channel', ()=>{
  const ui=fixture(); ui.run();
  assert.equal(ui.checked(),0);
  assert.equal(ui.requests.length,1);
  assert.equal(ui.requests[0].body.mode,'native');
  assert.equal(ui.requests[0].body.channel,'codex');
  assert.equal(ui.requests[0].body.prompt,'black shirt');
  assert.equal('profile' in ui.requests[0].body,false);
});
test('external and unchanged selection keep external profile validation', ()=>{
  for (const mode of ['external','']) {
    const ui=fixture(mode); ui.run(); assert.equal(ui.requests.length,0);
    ui.validate(); ui.run();
    assert.equal(ui.requests[0].body.mode,mode);
    assert.equal(ui.requests[0].body.profile.model,'external');
  }
});
test('unsupported native channel reports unavailability without an external request', ()=>{
  const ui=fixture('native','openai_compatible'); ui.validate(); ui.run();
  assert.equal(ui.requests.length,0);
  assert.match(ui.context.imageTestStatus.textContent,/尚未接入原生生图测试/);
});

function lifecycleFixture(fetch) {
  const ui=fixture();
  const hint={textContent:'',classList:{toggle(){}}};
  Object.assign(ui.context, {
    fetch, API:'/relay', auth:()=>({}),
    imageTestJob:null, imageTestSubmitting:false, imageTestChecking:false,
    imageTestVersion:0, imageTestTimer:0,
    activeImageJobs:new Set(['queued','submitting','processing','delivering']),
    imageTestResume:{}, imageTestReferencePick:{}, imageTestReferenceHint:hint,
    imageTestReferenceList:{querySelectorAll:()=>[]},
    document:{querySelector:()=>hint}, clearTimeout(){},
    scheduleImageTest(){},
    renderImageTest(job) {
      ui.context.imageTestJob=job;
      ui.context.updateImageTestControls();
    },
  });
  vm.runInContext(source.slice(source.indexOf('function updateImageTestControls()'), source.indexOf('function renderImageTestReferences()')), ui.context);
  vm.runInContext(source.slice(source.indexOf('async function loadImageTest()'), source.indexOf('imageTestForm.addEventListener("submit"')), ui.context);
  return ui;
}

test('submission and active task block repeated clicks even after changing the route', async()=>{
  let resolve, calls=0;
  const ui=lifecycleFixture(()=>{calls++; return new Promise(done=>{resolve=done;});});
  ui.run(); ui.run();
  assert.equal(calls,1);
  ui.context.imageRouteSelect.value='external';
  ui.context.updateImageTestControls();
  assert.equal(ui.context.imageTestButton.disabled,true);
  resolve({ok:true,json:async()=>({id:'one',status:'queued'})});
  await new Promise(setImmediate);
  assert.equal(ui.context.imageTestButton.disabled,true);
  ui.run();
  assert.equal(calls,1);
});

test('unknown submission and failed status lookup stay locked until the original task is known', async()=>{
  const requests=[];
  const ui=lifecycleFixture(async(_url,options)=>{
    requests.push(options?.method || 'GET');
    throw new Error('disconnected');
  });
  await ui.context.submitImageTest('',{});
  ui.context.imageRouteSelect.value='external';
  ui.context.updateImageTestControls();
  assert.equal(ui.context.imageTestButton.disabled,true);
  await ui.context.loadImageTest();
  assert.equal(ui.context.imageTestButton.disabled,true);
  ui.run();
  assert.deepEqual(requests,['POST','GET']);
  ui.context.fetch=async()=>({ok:true,json:async()=>({id:'one',status:'failed'})});
  await ui.context.loadImageTest();
  assert.equal(ui.context.imageTestButton.disabled,false);
});

test('a rejected submission shows the error and permits a deliberate retry', async()=>{
  const ui=lifecycleFixture(async()=>({ok:false,json:async()=>({error:'无法使用原生生图'})}));
  await ui.context.submitImageTest('',{});
  assert.equal(ui.context.imageTestStatus.textContent,'无法使用原生生图');
  assert.equal(ui.context.imageTestButton.disabled,false);
});
