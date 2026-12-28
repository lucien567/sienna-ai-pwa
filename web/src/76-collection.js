
let collectionPage = { albumId: null, imageId: null, kind:"image", scroll:0,loaded:0 };
let collectionVisiblePhotos=[];
let collectionChanged=false;
let collectionRenderId = 0;
let collectionThumbnailQueue = Promise.resolve();
let collectionThumbnailAbort = new AbortController();
let collectionThumbnailObserver;
const collectionThumbnailTargets = new WeakMap();
const collectionThumbnailTried = new Set();
const collectionContent = document.querySelector("#collectionContent");
const collectionTitle = document.querySelector("#collectionTitle");

function collectionNavigationState(){
  return {...collectionPage,scroll:views.collection.scrollTop};
}

async function collectionRequest(operation, values={}){
  const response=await fetch(API+"/app/collections/manage/"+operation,{
    method:"POST",headers:{...auth(),"Content-Type":"application/json"},body:JSON.stringify(values)
  });
  const data=await response.json();
  if(!response.ok)throw Error(typeof data.detail==="string"?data.detail:"收藏操作失败");
  if(["add","update","remove"].includes(operation))collectionChanged=true;
  return data;
}

function collectionNode(tag,text="",className=""){
  const node=document.createElement(tag);
  if(text)node.textContent=text;
  if(className)node.className=className;
  return node;
}
function collectionButton(text,action,className="secondary-button"){
  const button=collectionNode("button",text,className);
  button.type="button";
  button.onclick=async()=>{
    if(button.disabled)return;
    button.disabled=true;
    try{await action();}catch(error){showMemoryToast(error.message,true);}
    finally{button.disabled=false;}
  };
  return button;
}
function collectionImage(id,name,thumbnail=true){
  const image=collectionNode("img");
  image.src=API+"/app/collections/image/"+id+(thumbnail?"?thumbnail=true":"");
  image.alt=name||"收藏图片";
  image.loading="lazy";
  image.decoding="async";
  return image;
}
function collectionDisplayTitle(item){
  const title=(item.name||"").trim();
  if(!title||/^(?:互动作品|HTML(?:\s*作品)?|SVG(?:\s*作品)?|图片|收藏图片|未命名(?:作品|图片)?|无标题|image|photo|picture|untitled|attachment)$/i.test(title))return "";
  if(item.kind!=="image")return title;
  if(/\.(?:png|jpe?g|gif|webp|avif|heic|bmp|svg)$/i.test(title))return "";
  if(/^(?:[a-f\d]{16,}|[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12}|\d{8,}|(?:image|img|photo|picture|attachment|generated|图片|图像|生成图片)[\s_-]*\d[\w-]*)$/i.test(title))return "";
  return title;
}
function collectionGo(albumId,imageId=null,kind=collectionPage.kind,{replace=false}={}){
  if(currentView()!=="collection"){
    go("collection",{albumId,imageId,kind,scroll:0,listReturn:!!imageId});
    return;
  }
  settleSurfaceTransition();
  pushHomeEntry({view:"collection",albumId,imageId,kind,scroll:0,
    exitDepth:collectionPage.exitDepth,returnView:collectionPage.returnView},{replace});
  showView();
}
function collectionBack(){
  if(collectionPage.imageId&&collectionPage.listReturn){
    collectionGo(collectionPage.albumId,null,collectionPage.kind,{replace:true});
    return;
  }
  if(collectionPage.imageId||collectionPage.albumId){
    navigationBack(()=>collectionGo(collectionPage.imageId?collectionPage.albumId:null));
    return;
  }
  if(closeTopHomeDialog())return;
  settleSurfaceTransition();
  const entry=currentHomeEntry();
  const steps=(entry?.depth??0)-collectionPage.exitDepth;
  if(steps>0){rememberHomeEntry();window.history.go(-steps);return;}
  fallbackNavigation=true;
  try{go(collectionPage.returnView||"home");}finally{fallbackNavigation=false;}
}
document.querySelector("#collectionBack").onclick=collectionBack;

async function renderCollection(entry){
  collectionThumbnailAbort.abort();
  collectionThumbnailAbort=new AbortController();
  collectionThumbnailObserver?.disconnect();
  collectionThumbnailTried.clear();
  const serial=++collectionRenderId;
  collectionPage={albumId:entry?.albumId??null,imageId:entry?.imageId??null,kind:entry?.kind??"image",listReturn:entry?.listReturn??false,exitDepth:entry?.exitDepth??Math.max(0,(entry?.depth??0)-1),returnView:entry?.returnView??"home",scroll:entry?.scroll??0,loaded:entry?.loaded??0};
  const page={...collectionPage};
  if(!collectionContent.children.length)collectionContent.append(collectionNode("p","正在读取收藏…","muted"));
  try{
    const albums=await collectionRequest("albums");
    if(serial!==collectionRenderId||currentView()!=="collection")return;
    const album=albums.find(a=>a.id===page.albumId);
    const body=document.createDocumentFragment();
    if(page.imageId){
      const item=await collectionRequest("detail",{id:page.imageId});
      if(serial!==collectionRenderId||currentView()!=="collection")return;
      collectionTitle.textContent="收藏详情";
      if(item.work){
        const open=collectionButton("",()=>openVisualWorkSheet(item.work,item.name,open),"collection-card");
        open.append(collectionWorkCover(item,item.work),collectionNode("strong","打开作品"));
        body.append(open);
      }else{
        const picture=collectionImage(item.id,item.name,false);
        picture.className="collection-full-image";
        const photos=collectionVisiblePhotos.some(photo=>photo.id===item.id)?collectionVisiblePhotos:[item];
        const open=collectionButton("",()=>openImageViewer(item.url,item.name,photos.map(photo=>photo.url),photos.findIndex(photo=>photo.id===item.id),photos),"collection-photo-open");
        open.append(picture);
        body.append(open);
      }
      const title=collectionDisplayTitle(item);
      if(title)body.append(collectionNode("h2",title,"collection-detail-title"));
      body.append(collectionNode("p",formatMemoryTime(item.created_at),"muted"));
      const note=collectionNode("details","","collection-letter");
      note.append(collectionNode("summary","收藏感想"),collectionNode("p",item.thought||"还没有写下感想。"));
      body.append(note);
      const form=collectionNode("form","","collection-editor");
      const albumInput=collectionNode("select");
      for(const a of albums){const option=new Option(a.name,a.id);albumInput.append(option);}
      albumInput.value=item.album_id;
      const name=collectionNode("input");name.value=item.name;name.maxLength=120;
      const tags=collectionNode("input");tags.value=item.tags.join("、");tags.placeholder="以顿号分隔标签";
      const thought=collectionNode("textarea");thought.value=item.thought;thought.rows=5;thought.maxLength=10000;
      for(const [label,input] of [["标题",name],[item.work?"分类":"相册",albumInput],["标签",tags],["收藏感想",thought]]){
        const field=collectionNode("label",label);field.append(input);form.append(field);
      }
      let cover;
      if(item.work){
        const input=collectionNode("input");input.type="file";input.accept="image/png,image/jpeg,image/gif,image/webp";
        input.onchange=async()=>{if(input.files[0]){
          const file=input.files[0];
          if(file.size>10*1024*1024){showMemoryToast("封面最大 10 MB",true);input.value="";return;}
          cover=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=reject;reader.readAsDataURL(file);});
        }};
        const label=collectionNode("label","作品封面");label.append(input);form.append(label);
        form.append(collectionButton("恢复默认封面",()=>{cover="";input.value="";showMemoryToast("保存后恢复默认封面");}));
      }
      form.append(collectionButton("保存",async()=>{
        await collectionRequest("update",{id:item.id,name:name.value,album_id:Number(albumInput.value),tags:tags.value.split(/[、,，]/).map(t=>t.trim()).filter(Boolean),thought:thought.value,...(cover!==undefined?{cover}:{})});
        showMemoryToast("收藏信息已保存");
        await renderCollection({...page,albumId:Number(albumInput.value),scroll:views.collection.scrollTop});
      }));
      form.addEventListener("submit",event=>event.preventDefault());
      const editor=collectionNode("details","","collection-edit-details");
      editor.append(collectionNode("summary","编辑收藏"),form);
      body.append(editor);
      const source=collectionNode("section","","collection-source");
      source.append(collectionNode("strong","原始来源"));
      if(item.source_available){
        source.append(collectionNode("p","消息 #"+item.source.message_id+" · "+(item.work?"作品 ":"图片 ")+item.source.index,"muted"),
          collectionButton("定位原始聊天",()=>openChatSource({source_id:item.source.message_id,conversation_id:item.source.conversation_id})));
      }else source.append(collectionNode("p",item.source.job_id&&!item.source.message_id?"生图任务 "+item.source.job_id+"（暂无聊天来源）":"原始聊天已不可用","muted"));
      body.append(source,collectionButton("取消收藏",async()=>{
        if(!window.confirm("取消收藏这件珍藏？"))return;
        await collectionRequest("remove",{id:item.id});
        collectionBack();
      }));
    }else if(album || page.kind==="work"){
      collectionTitle.textContent=album?.name||"收藏馆";
      if(!album)body.append(collectionTabs(page),collectionMenu(page));
      if(album)body.append(collectionButton("重命名"+(page.kind==="work"?"分类":"相册"),async()=>{
        const name=window.prompt("相册名称",album.name)?.trim();
        if(name){await collectionRequest("rename_album",{id:album.id,name});await renderCollection(page);}
      }));
      const listing=collectionNode("div","","collection-dates");
      let date="", grid=null;
      if(page.kind==="image")collectionVisiblePhotos=[];
      if(page.kind==="work"){
        const filters=collectionNode("div","","collection-controls");
        if(album)filters.append(collectionButton("全部作品",()=>collectionGo(null,null,"work")));
        else for(const a of albums.filter(a=>a.work_count))filters.append(collectionButton(a.name,()=>collectionGo(a.id,null,"work")));
        body.append(filters);
      }
      const more=collectionButton("加载更多",()=>load());
      let before=null, loading=false, loaded=0;
      async function load(){
        if(loading)return;
        loading=true;
        try{
          const result=await collectionRequest("list",{album_id:album?.id??null,kind:page.kind,before_id:before,limit:50});
          if(serial!==collectionRenderId)return;
          for(const item of result.items){
            if(page.kind==="image")collectionVisiblePhotos.push(item);
            const day=page.kind==="work"?"作品":new Date(item.created_at).toLocaleDateString("zh-CN");
            if(day!==date){date=day;grid=collectionNode("div","",page.kind==="work"?"collection-photo-grid collection-work-grid":"collection-photo-grid");listing.append(collectionNode("h2",day),grid);}
            const card=collectionButton("",()=>page.kind==="work"?collectionGo(album?.id??null,item.id,page.kind):openImageViewer(item.url,item.name,collectionVisiblePhotos.map(photo=>photo.url),collectionVisiblePhotos.findIndex(photo=>photo.id===item.id),collectionVisiblePhotos.slice()),"collection-card");
            card.append(page.kind==="work"?collectionWorkCover(item):collectionImage(item.id,item.name));
            const title=collectionDisplayTitle(item);
            if(title)card.append(collectionNode("p",title));
            card.setAttribute("aria-label",title||(page.kind==="work"?"查看作品":"查看原图"));
            grid.append(card);
          }
          loaded+=result.items.length;collectionPage.loaded=loaded;
          before=result.next_before_id;more.hidden=!before;
          if(!listing.children.length)listing.append(collectionNode("p","这里还没有珍藏。","muted"));
        }finally{loading=false;}
      }
      await load();
      while(before && loaded<page.loaded && serial===collectionRenderId)await load();
      body.append(listing,more);
    }else{
      collectionTitle.textContent="收藏馆";
      body.append(collectionTabs(page),collectionMenu(page));
      const grid=collectionNode("div","","collection-albums");
      for(const a of albums){
        const card=collectionButton("",()=>collectionGo(a.id),"collection-card");
        card.append(a.cover_id?collectionImage(a.cover_id,a.name):collectionNode("div","等待新的日子","collection-empty-cover"),
          collectionNode("strong",a.name),collectionNode("small",a.count+" 张"));
        grid.append(card);
      }
      body.append(grid);
    }
    if(serial!==collectionRenderId||currentView()!=="collection")return;
    collectionContent.replaceChildren(body);
    // Images can acquire their height after the list is restored. Continue
    // restoring only while the user has not moved away from our last position.
    let restoredScroll=0;
    const restoreScroll=()=>{
      if(serial!==collectionRenderId||views.collection.scrollTop!==restoredScroll)return;
      views.collection.scrollTop=page.scroll;
      restoredScroll=views.collection.scrollTop;
    };
    views.collection.scrollTop=0;
    restoreScroll();
    for(const event of ["load","collection-preview-ready"])
      collectionContent.addEventListener(event,restoreScroll,{capture:true,signal:collectionThumbnailAbort.signal});
  }catch(error){
    if(serial===collectionRenderId)collectionContent.replaceChildren(collectionNode("p",error.message,"muted"));
  }
}

document.querySelector("#collectionImport").onchange=async event=>{
  const file=event.target.files[0];event.target.value="";
  if(!file)return;
  try{
    const response=await fetch(API+"/app/collections/import",{method:"POST",headers:{...auth(),"Content-Type":"application/zip"},body:file});
    const result=await response.json();
    if(!response.ok)throw Error(result.detail||"导入失败");
    collectionChanged=true;
    showMemoryToast("已导入 "+result.added+" 件收藏");
    await renderCollection(collectionPage);
  }catch(error){showMemoryToast(error.message,true);}
};

// Called from a saved chat image. The actual attachment index is resolved by the server.
async function collectChatImage(messageId,index){
  await collectionRequest("add",{reference:messageId+":"+index});
  showMemoryToast("已收藏到未归类");
}

function collectionWorkCover(item,work){
  const cover=collectionNode("div","","collection-work-cover");
  const caption=collectionNode("small",item.kind==="svg"?"视觉作品":"互动作品");
  cover.append(collectionNode("span",item.kind==="svg"?"SVG":"HTML"),caption);
  function showImage(url){
    const image=collectionNode("img");image.src=url;image.alt=collectionDisplayTitle(item)||"作品预览";
    image.onload=()=>{
      cover.classList.add("has-preview");cover.replaceChildren(image);
      collectionContent.dispatchEvent(new Event("collection-preview-ready"));
    };
    return image;
  }
  function populate(work){
    if(work?.cover){showImage(work.cover);return;}
    if(work?.kind==="svg"){
      try{const preview=collectionNode("div");renderVisualWork(preview,work);cover.replaceChildren(...preview.childNodes);return;}catch{}
    }
    if(work?.kind!=="html-work")return;
    const image=showImage(API+"/app/collections/thumbnail/"+item.id+"?key="+item.sha256+"&preview=3");
    image.onerror=()=>{
      if(currentView()!=="collection")return;
      const signal=collectionThumbnailAbort.signal;
      caption.textContent="等待生成预览";
      const generate=()=>{
        collectionThumbnailQueue=collectionThumbnailQueue.then(async()=>{
          const key=item.id+":"+item.sha256;
          if(signal.aborted||!cover.isConnected||currentView()!=="collection"||collectionThumbnailTried.has(key))return;
          collectionThumbnailTried.add(key);
          caption.textContent="正在生成预览";
          try{
            const png=await captureVisualWorkThumbnail(work,createVisualWorkFrame,{signal});
            if(signal.aborted)return;
            const response=await fetch(API+"/app/collections/thumbnail/"+item.id+"?key="+item.sha256,{
              method:"POST",headers:{...auth(),"Content-Type":"image/png"},
              body:Uint8Array.from(atob(png.split(",")[1]),c=>c.charCodeAt(0)),signal
            });
            if(!response.ok)throw Object.assign(Error("作品预览保存失败"),{stage:"save",reason:"HTTP"+response.status});
            const saved=await response.json();
            if(!signal.aborted&&cover.isConnected)showImage(saved.url+"&ready=1");
          }catch(error){
            if(!signal.aborted){
              caption.textContent="预览暂未生成";
              cover.title="预览未生成；仍可打开完整作品";
              fetch(API+"/app/collections/thumbnail/"+item.id+"/failure?key="+item.sha256,{
                method:"POST",headers:{...auth(),"Content-Type":"application/json"},
                body:JSON.stringify({stage:error.stage||"unknown",reason:error.reason||"Error"})
              }).catch(()=>{});
            }
          }finally{
            if(signal.aborted)collectionThumbnailTried.delete(key);
          }
        }).catch(()=>{});
      };
      if(typeof IntersectionObserver==="undefined"){generate();return;}
      collectionThumbnailObserver??=new IntersectionObserver(entries=>{
        for(const entry of entries)if(entry.isIntersecting){
          collectionThumbnailObserver.unobserve(entry.target);
          collectionThumbnailTargets.get(entry.target)?.();
        }
      },{rootMargin:"150px"});
      collectionThumbnailTargets.set(cover,generate);
      collectionThumbnailObserver.observe(cover);
    };
  }
  if(work)populate(work);
  else collectionRequest("detail",{id:item.id}).then(detail=>{item=detail;populate(detail.work);}).catch(()=>{});
  return cover;
}

function collectionTabs(page){
  const tabs=collectionNode("nav","","collection-tabs");
  for(const [kind,label] of [["image","相册"],["work","作品"]]){
    const button=collectionButton(label,()=>{if(page.kind!==kind)collectionGo(null,null,kind,{replace:true});},"plain-button");
    button.classList.toggle("active",page.kind===kind);
    button.setAttribute("aria-pressed",String(page.kind===kind));
    tabs.append(button);
  }
  return tabs;
}

function collectionMenu(page){
  const menu=collectionNode("details","","collection-menu");
  menu.append(collectionNode("summary","···"));
  const controls=collectionNode("div","","collection-menu-options");
  controls.append(collectionButton(page.kind==="work"?"新建分类":"新建相册",async()=>{
    const name=window.prompt(page.kind==="work"?"分类名称":"相册名称")?.trim();
    if(name){await collectionRequest("create_album",{name});await renderCollection(page);}
  }),collectionButton("导入 ZIP",()=>{menu.open=false;document.querySelector("#collectionImport").click();}),collectionButton("导出 ZIP",async()=>{
    menu.open=false;
    const response=await fetch(API+"/app/collections/export",{headers:auth()});
    if(!response.ok)throw Error("导出失败");
    const url=URL.createObjectURL(await response.blob());
    const link=collectionNode("a");link.href=url;link.download="collection.zip";link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }));
  menu.append(controls);
  return menu;
}

function refreshChatCollectionButtons(messageId){
  if(messageId===undefined&&!collectionChanged)return;
  if(messageId===undefined)collectionChanged=false;
  const groups=new Map();
  for(const button of messages.querySelectorAll("[data-collection-message]")){
    const id=button.dataset.collectionMessage;
    if(messageId!=null&&id!==String(messageId))continue;
    if(!groups.has(id))groups.set(id,[]);
    groups.get(id).push(button);
  }
  for(const [id,buttons] of groups){
    fetch(API+"/app/collections/status/"+id,{headers:auth()})
      .then(response=>response.ok?response.json():Promise.reject())
      .then(items=>buttons.forEach(button=>button.refreshCollectionState?.(items))).catch(()=>{});
  }
}
