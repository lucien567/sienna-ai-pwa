
let collectionPage = { albumId: null, imageId: null, scroll:0,loaded:0 };
let collectionRenderId = 0;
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
function collectionGo(albumId,imageId=null){
  go("collection",{albumId,imageId,scroll:0});
}
function collectionBack(){
  navigationBack(()=>collectionPage.imageId?collectionGo(collectionPage.albumId):
    collectionPage.albumId?collectionGo(null):go("home"));
}
document.querySelector("#collectionBack").onclick=collectionBack;

async function renderCollection(entry){
  const serial=++collectionRenderId;
  collectionPage={albumId:entry?.albumId??null,imageId:entry?.imageId??null,scroll:entry?.scroll??0,loaded:entry?.loaded??0};
  const page={...collectionPage};
  collectionContent.replaceChildren(collectionNode("p","正在读取收藏…","muted"));
  try{
    const albums=await collectionRequest("albums");
    if(serial!==collectionRenderId||currentView()!=="collection")return;
    const album=albums.find(a=>a.id===page.albumId);
    const body=document.createDocumentFragment();
    if(page.imageId){
      const item=await collectionRequest("detail",{id:page.imageId});
      if(serial!==collectionRenderId||currentView()!=="collection")return;
      collectionTitle.textContent="收藏详情";
      const picture=collectionImage(item.id,item.name,false);
      picture.className="collection-full-image";
      picture.onclick=()=>openImageViewer(item.url,item.name);
      body.append(picture,collectionNode("p",formatMemoryTime(item.created_at),"muted"));
      const form=collectionNode("form","","collection-editor");
      const albumInput=collectionNode("select");
      for(const a of albums){const option=new Option(a.name,a.id);albumInput.append(option);}
      albumInput.value=item.album_id;
      const tags=collectionNode("input");tags.value=item.tags.join("、");tags.placeholder="以顿号分隔标签";
      const thought=collectionNode("textarea");thought.value=item.thought;thought.rows=5;thought.maxLength=10000;
      for(const [label,input] of [["相册",albumInput],["标签",tags],["收藏感想",thought]]){
        const field=collectionNode("label",label);field.append(input);form.append(field);
      }
      form.append(collectionButton("保存",async()=>{
        await collectionRequest("update",{id:item.id,album_id:Number(albumInput.value),tags:tags.value.split(/[、,，]/).map(t=>t.trim()).filter(Boolean),thought:thought.value});
        showMemoryToast("收藏信息已保存");
        await renderCollection({...page,albumId:Number(albumInput.value),scroll:views.collection.scrollTop});
      }));
      form.addEventListener("submit",event=>event.preventDefault());
      body.append(form);
      const source=collectionNode("section","","collection-source");
      source.append(collectionNode("strong","原始来源"));
      if(item.source_available){
        source.append(collectionNode("p","消息 #"+item.source.message_id+" · 图片 "+item.source.index,"muted"),
          collectionButton("定位原始聊天",()=>openChatSource({source_id:item.source.message_id,conversation_id:item.source.conversation_id})));
      }else source.append(collectionNode("p",item.source.job_id&&!item.source.message_id?"生图任务 "+item.source.job_id+"（暂无聊天来源）":"原始聊天已不可用","muted"));
      body.append(source,collectionButton("取消收藏",async()=>{
        if(!window.confirm("取消收藏这张图片？"))return;
        await collectionRequest("remove",{id:item.id});
        collectionBack();
      }));
    }else if(album){
      collectionTitle.textContent=album.name;
      body.append(collectionButton("重命名相册",async()=>{
        const name=window.prompt("相册名称",album.name)?.trim();
        if(name){await collectionRequest("rename_album",{id:album.id,name});await renderCollection(page);}
      }));
      const listing=collectionNode("div","","collection-dates");
      let date="", grid=null;
      const more=collectionButton("加载更多",()=>load());
      let before=null, loading=false, loaded=0;
      async function load(){
        if(loading)return;
        loading=true;
        try{
          const result=await collectionRequest("list",{album_id:album.id,before_id:before,limit:50});
          if(serial!==collectionRenderId)return;
          for(const item of result.items){
            const day=new Date(item.created_at).toLocaleDateString("zh-CN");
            if(day!==date){date=day;grid=collectionNode("div","","collection-grid");listing.append(collectionNode("h2",day),grid);}
            const card=collectionButton("",()=>collectionGo(album.id,item.id),"collection-card");
            card.append(collectionImage(item.id,item.name),collectionNode("p",item.thought||item.name));
            grid.append(card);
          }
          loaded+=result.items.length;collectionPage.loaded=loaded;
          before=result.next_before_id;more.hidden=!before;
          if(!listing.children.length)listing.append(collectionNode("p","这个相册还没有收藏图片。","muted"));
        }finally{loading=false;}
      }
      await load();
      while(before && loaded<page.loaded && serial===collectionRenderId)await load();
      body.append(listing,more);
    }else{
      collectionTitle.textContent="收藏盒";
      const controls=collectionNode("div","","collection-controls");
      controls.append(collectionButton("新建相册",async()=>{
        const name=window.prompt("相册名称")?.trim();
        if(name){await collectionRequest("create_album",{name});await renderCollection(page);}
      }),collectionButton("导入 ZIP",()=>document.querySelector("#collectionImport").click()),collectionButton("导出 ZIP",async()=>{
        const response=await fetch(API+"/app/collections/export",{headers:auth()});
        if(!response.ok)throw Error("导出失败");
        const url=URL.createObjectURL(await response.blob());
        const link=collectionNode("a");link.href=url;link.download="collection.zip";link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
      }));
      body.append(controls);
      const grid=collectionNode("div","","collection-grid");
      for(const a of albums){
        const card=collectionButton("",()=>collectionGo(a.id),"collection-card");
        card.append(a.cover_id?collectionImage(a.cover_id,a.name):collectionNode("div","暂无图片","collection-empty-cover"),
          collectionNode("strong",a.name),collectionNode("small",a.count+" 张"));
        grid.append(card);
      }
      body.append(grid);
    }
    if(serial!==collectionRenderId||currentView()!=="collection")return;
    collectionContent.replaceChildren(body);
    views.collection.scrollTop=page.scroll;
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
    showMemoryToast("已导入 "+result.added+" 张图片");
    await renderCollection(collectionPage);
  }catch(error){showMemoryToast(error.message,true);}
};

// Called from a saved chat image. The actual attachment index is resolved by the server.
async function collectChatImage(messageId,index){
  await collectionRequest("add",{reference:messageId+":"+index});
  showMemoryToast("已收藏到未归类");
}
