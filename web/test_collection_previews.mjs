import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import vm from "node:vm";
import {captureVisualWorkThumbnail,visualWorkBounds} from "./visual-work-thumbnail.js";

const settle=()=>new Promise(resolve=>setImmediate(resolve));

test("preview capture accepts only its opaque frame and token, and abort releases it",async()=>{
  const saved={document:globalThis.document,window:globalThis.window};
  let receive, removed=0, frame;
  globalThis.window={addEventListener(name,fn){receive=fn;},removeEventListener(){receive=null;}};
  globalThis.document={body:{append(node){frame=node;}}};
  try{
    let token;
    const create=(work,options)=>{
      token=options.thumbnailToken;
      return {src:"blob:test",contentWindow:{},style:{},setAttribute(){},remove(){removed++;}};
    };
    let done=false;
    const result=captureVisualWorkThumbnail({},create).then(png=>{done=true;return png;});
    const png="data:image/png;base64,iVBORw0KGgo=";
    receive({origin:"null",source:{},data:{homeVisualThumbnail:token,png}});
    receive({origin:"http://127.0.0.1:18788",source:frame.contentWindow,data:{homeVisualThumbnail:token,png}});
    receive({origin:"null",source:frame.contentWindow,data:{homeVisualThumbnail:"wrong",png}});
    await settle();
    assert.equal(done,false);
    receive({origin:"null",source:frame.contentWindow,data:{homeVisualThumbnail:token,png}});
    assert.equal(await result,png);
    assert.equal(removed,1);
    assert.equal(receive,null);
    const controller=new AbortController();
    const aborted=captureVisualWorkThumbnail({},create,{signal:controller.signal});
    controller.abort();
    await assert.rejects(aborted,/取消/);
    assert.equal(removed,2);
    const failed=captureVisualWorkThumbnail({},create);
    receive({origin:"null",source:frame.contentWindow,data:{homeVisualThumbnail:token,failed:true,stage:"encode",reason:"SecurityError"}});
    await assert.rejects(failed,error=>error.stage==="encode"&&error.reason==="SecurityError");
    assert.equal(removed,3);
  }finally{Object.assign(globalThis,saved);}
});

function gallery({cached=false,custom=false,fail=false}={}){
  const captures=[],uploads=[],releases=[],failures=[],imageUrls=[];
  let active=0,maxActive=0;
  class Element{
    constructor(tag){this.classList={add(){}};this.tag=tag;this.children=[];this.isConnected=true;}
    append(...nodes){this.children.push(...nodes);}
    replaceChildren(...nodes){this.children=[...nodes];}
    set src(url){this.url=url;imageUrls.push(url);queueMicrotask(()=>{
      if(url.includes("/thumbnail/")&&!cached&&!url.includes("ready=1"))this.onerror?.();
      else this.onload?.();
    });}
    setAttribute(){}
  }
  const document={querySelector:()=>({dispatchEvent(){}}),createElement:tag=>new Element(tag)};
  const context=vm.createContext({document,Event,AbortController,API:"/relay",atob,Uint8Array,
    currentView:()=>"collection",auth:()=>({}),createVisualWorkFrame(){},
    captureVisualWorkThumbnail:async(work)=>{
      captures.push(work.source);active++;maxActive=Math.max(active,maxActive);
      if(fail){active--;throw Error("unsupported renderer");}
      await new Promise(resolve=>releases.push(resolve));active--;
      return "data:image/png;base64,iVBORw0KGgo=";
    },
    fetch:async(url,options)=>{
      if(url.includes("/manage/detail")){
        const id=JSON.parse(options.body).id;
        return {ok:true,json:async()=>({id,sha256:"key"+id,kind:"html-work",work:{kind:"html-work",source:"work"+id,...(custom?{cover:"data:image/png;base64,custom"}:{})}})};
      }
      if(url.includes("/failure?")){failures.push(JSON.parse(options.body));return {ok:true};}
      // Real server returns the same URL that previously missed, with no
      // artificial cache-busting suffix supplied by this test fixture.
      uploads.push(url);return {ok:true,json:async()=>({url})};
    }
  });
  vm.runInContext(readFileSync(new URL("./src/76-collection.js",import.meta.url),"utf8"),context);
  return {context,captures,uploads,releases,failures,imageUrls,get maxActive(){return maxActive;}};
}

test("historical HTML previews are generated and saved one at a time",async()=>{
  const g=gallery();
  const first=g.context.collectionWorkCover({id:1,kind:"html-work"});
  const second=g.context.collectionWorkCover({id:2,kind:"html-work"});
  await settle();
  assert.deepEqual(g.captures,["work1"]);
  assert.equal(first.children[1].textContent,"正在生成预览");
  assert.equal(second.children[1].textContent,"等待生成预览");
  g.releases.shift()();await settle();
  assert.deepEqual(g.captures,["work1","work2"]);
  g.releases.shift()();await settle();
  assert.equal(g.maxActive,1);
  assert.equal(g.uploads.length,2);
  assert.ok(g.imageUrls.some(url=>url.includes("ready=1")));
  assert.equal(first.children[0].tag,"img");
  assert.equal(second.children[0].tag,"img");
});

test("cached and user covers avoid rendering; failed capture keeps placeholder",async()=>{
  for(const options of [{cached:true},{custom:true}]){
    const g=gallery(options);
    const cover=g.context.collectionWorkCover({id:1,kind:"html-work"});
    await settle();
    assert.equal(g.captures.length,0);
    assert.equal(g.uploads.length,0);
    assert.equal(cover.children[0].tag,"img");
  }
  const g=gallery({fail:true});
  const cover=g.context.collectionWorkCover({id:1,kind:"html-work"});
  await settle();
  assert.equal(g.captures.length,1);
  assert.equal(g.uploads.length,0);
  assert.equal(cover.children[0].textContent,"HTML");
  assert.equal(cover.children[1].textContent,"预览暂未生成");
  assert.equal(g.failures.length,1);
  g.context.collectionWorkCover({id:1,kind:"html-work"});
  await settle();
  assert.equal(g.captures.length,1); // No failure loop during this session.
});


test("framing excludes blank viewport wrappers, retains panels, negative offsets and tall content",()=>{
  const rect=(x,y,width,height)=>({left:x,top:y,right:x+width,bottom:y+height,width,height});
  const style={opacity:"1",display:"block",visibility:"visible",backgroundColor:"rgba(0, 0, 0, 0)",backgroundImage:"none",boxShadow:"none"};
  const element=(localName,box,children=[],extra={})=>({nodeType:1,localName,childNodes:children,
    getBoundingClientRect:()=>box,style:{...style,...extra}});
  const text={nodeType:3,textContent:"Artwork"};
  const canvas=element("canvas",rect(-30,700,420,800));
  const panel=element("section",rect(150,200,500,300),[text],{backgroundColor:"#fff"});
  const wrapper=element("main",rect(0,0,800,600),[panel]);
  const doc={documentElement:{clientWidth:800,clientHeight:600},body:element("body",rect(0,0,800,600),[wrapper]),
    createRange:()=>({selectNodeContents(){},getClientRects:()=>[rect(190,240,60,20)]})};
  const styleOf=(node,pseudo)=>pseudo?{content:"none"}:node.style;
  assert.deepEqual(visualWorkBounds(doc,styleOf),{x:142,y:192,width:516,height:316});
  wrapper.childNodes.push(canvas);
  assert.deepEqual(visualWorkBounds(doc,styleOf),{x:-38,y:192,width:696,height:1316});
  wrapper.childNodes=[text];
  assert.deepEqual(visualWorkBounds(doc,styleOf),{x:182,y:232,width:76,height:36});
});
