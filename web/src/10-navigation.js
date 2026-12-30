function showMemoryToast(message, failed = false, duration = 3000) {
  clearTimeout(memoryToastTimer);
  memoryToast.textContent = message;
  memoryToast.classList.toggle("memory-toast-failed", failed);
  memoryToast.classList.remove("cp-out");
  memoryToast.classList.add("memory-toast-visible");
  window.CaramelPudding?.pop(memoryToast);
  memoryToastTimer = setTimeout(async () => {
    const timer = memoryToastTimer;
    await window.CaramelPudding?.out(memoryToast);
    if (timer !== memoryToastTimer) return;
    memoryToast.classList.remove("memory-toast-visible", "cp-pop", "cp-out");
  }, duration);
}

const SURFACE_CLOSE_MS = 180;
let surfaceCloseTimer;

function reducedMotion() {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

// Preserve the existing native View Transition path, with a directional
// fallback for browsers that do not implement it.
let activeSurfaceTransition = null;
function settleSurfaceTransition() {
  const pending = activeSurfaceTransition;
  if (!pending) return;
  pending.apply();
  pending.transition?.skipTransition();
  pending.cleanup();
}
function transitionSurface(update, { direction = "forward", target = null } = {}) {
  settleSurfaceTransition();
  const root = document.documentElement;
  if (reducedMotion()) { update(); return; }
  const incoming = () => {
    update();
    if (target?.animate && target.isConnected) {
      const x = direction === "back" ? -18 : direction === "tab-back" ? -9 : direction === "tab-forward" ? 9 : 24;
      target.animate([{opacity:.82, transform:"translateX("+x+"px)"},{opacity:1,transform:"none"}],
        {duration:220,easing:"cubic-bezier(.2,.75,.25,1)"});
    }
  };
  if (!document.startViewTransition) { incoming(); return; }
  const scoped = target && target.closest("#memoryView, #collectionView") && !target.classList.contains("view");
  const originalName = scoped ? target.style.viewTransitionName : "";
  if (scoped) target.style.viewTransitionName = "home-navigation-content";
  root.dataset.surfaceMotion = direction;
  if(scoped)root.dataset.surfaceScoped="true";
  let applied = false;
  const pending = {
    transition: null,
    apply() { if (!applied) { applied = true; update(); } },
    cleanup() {
      if (activeSurfaceTransition !== pending) return;
      if(scoped)target.style.viewTransitionName=originalName;
      delete root.dataset.surfaceMotion;
      delete root.dataset.surfaceScoped;
      activeSurfaceTransition=null;
    },
  };
  activeSurfaceTransition=pending;
  try {
    pending.transition=document.startViewTransition(()=>pending.apply());
    pending.transition.finished.catch(()=>{}).finally(()=>pending.cleanup());
  } catch(error) {
    pending.cleanup();
    if(!applied)incoming();
    else throw error;
  }
}

function showSurfaceDialog(dialog, source = null) {
  clearTimeout(surfaceCloseTimer);
  dialog.classList.remove("dialog-closing");
  if (source) {
    const bounds = source.getBoundingClientRect();
    const x = (bounds.left + bounds.width / 2) / window.innerWidth * 100;
    const y = (bounds.top + bounds.height / 2) / window.innerHeight * 100;
    dialog.style.setProperty("--dialog-origin", `${x}% ${y}%`);
  } else dialog.style.removeProperty("--dialog-origin");
  if (!dialog.open) dialog.showModal();
}

function closeSurfaceDialog(dialog) {
  if (!dialog.open || dialog.classList.contains("dialog-closing")) return;
  if (dialog.classList.contains("cp-pop") && window.homeCaramelCloseDialog) {
    window.homeCaramelCloseDialog(dialog);
    return;
  }
  if (reducedMotion()) {
    dialog.close();
    return;
  }
  dialog.classList.add("dialog-closing");
  clearTimeout(surfaceCloseTimer);
  surfaceCloseTimer = setTimeout(() => dialog.open && dialog.close(), SURFACE_CLOSE_MS);
}

function resetSurfaceDialog(dialog) {
  dialog.classList.remove("dialog-closing");
  dialog.style.removeProperty("--dialog-origin");
  dialog.style.removeProperty("--sheet-drag");
}

function distanceFromBottom() {
  return Math.max(0, messages.scrollHeight - messages.clientHeight - messages.scrollTop);
}

function updateScrollButton() {
  scrollToLatestButton.classList.toggle("hidden", distanceFromBottom() <= SCROLL_THRESHOLD);
}

let latestScrollFrame = 0;

function pinToLatest() {
  if (!followLatest) return;
  messages.scrollTop = messages.scrollHeight;
  scrollToLatestButton.classList.add("hidden");
}

function schedulePinToLatest() {
  if (!followLatest || latestScrollFrame) return;
  latestScrollFrame = requestAnimationFrame(() => {
    latestScrollFrame = 0;
    pinToLatest();
  });
}

function scrollToLatest(smooth = false) {
  followLatest = true;
  messages.scrollTo({ top: messages.scrollHeight, behavior: smooth ? "smooth" : "auto" });
  scrollToLatestButton.classList.add("hidden");
}

function currentAvatar(owner) {
  const profile = avatarProfiles[owner] || { current_id: "", items: [] };
  return profile.items.find(item => item.id === profile.current_id) || null;
}

function syncAvatarElement(element) {
  const item = currentAvatar(element.dataset.avatarOwner);
  const photo = element.querySelector(".poke-avatar-photo");
  if (photo) photo.style.backgroundImage = item?.url ? `url(${JSON.stringify(item.url)})` : "";
  const image = element.querySelector("img");
  if (image && item?.url && image.getAttribute("src") !== item.url) image.src = item.url;
  if (image && !item?.url) image.removeAttribute("src");
  element.classList.toggle("has-image", Boolean(item?.url));
}

function refreshAvatarImages() {
  document.querySelectorAll("[data-avatar-owner]").forEach(syncAvatarElement);
}

const pokeChoices = [
  ["戳一戳", "戳了戳 Lucien"], ["捏脸", "捏了捏 Lucien 的脸"],
  ["抱抱", "抱了抱 Lucien"], ["亲亲", "亲了亲 Lucien"],
  ["踹一脚", "踹了 Lucien 一脚"], ["揉脑袋", "揉了揉 Lucien 的脑袋"],
];
const pokeDefaultKey = "sienna.defaultPoke";
function defaultPoke() {
  return localStorage.getItem(pokeDefaultKey) || pokeChoices[0][1];
}

function savePoke(avatar, id, action, editing) {
  if (id !== conversationId || currentView() !== "chat" || send.disabled) return;
  const state = chatDraft(id);
  const payload = editing ? { conversation_id: id, poke_action: action, original: editing.text } : { poke: true, poke_action: action, turn_id: crypto.randomUUID(),
    conversation_id: id, agent_id: agentId, provider_id: providerId };
  if (!editing) avatar.animate?.({ transform: ["rotate(0)", "rotate(-9deg)", "rotate(7deg)", "rotate(-4deg)", "rotate(0)"] }, 320);
  // Serialize rapid taps in this window. Sending the draft waits for the last write.
  const write = Promise.resolve(state.pokeSave).then(async () => {
    const response = await fetch(editing ? `${API}/app/messages/${editing.id}/poke` : `${API}/app/send`, {
      method: "POST", headers: { ...auth(), "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "互动保存失败");
    if (id === conversationId) {
      for (const message of result.messages || []) {
        if (editing) render(message, { autoScroll: false, animate: false });
        else if (!messageNodes.has(message.id)) render(message);
      }
    }
    return true;
  }).catch(error => {
    if (id === conversationId) showMemoryToast(error.message, true);
    return false;
  }).finally(() => {
    if (state.pokeSave === write) delete state.pokeSave;
  });
  state.pokeSave = write;
  return write;
}

function openPokeSheet(avatar, id, editing = null) {
  if (document.querySelector("#pokeSheet")) return;
  const dialog = document.createElement("dialog");
  dialog.id = "pokeSheet";
  dialog.className = "model-sheet";
  dialog.setAttribute("aria-labelledby", "pokeTitle");
  dialog.innerHTML = `
    <div class="sheet-handle-zone" data-cp="none"><span class="sheet-handle" aria-hidden="true"></span></div>
    <div class="model-sheet-head"><h2 id="pokeTitle">${editing ? "编辑动作" : "和 Lucien 互动"}</h2><button type="button" aria-label="关闭">×</button></div>
    <form class="model-sheet-scroll">
      <div class="poke-choices"></div>
      <label>自定义动作<input name="phrase" maxlength="40" autocomplete="off" placeholder="写一句动作，接在「你」后面"></label>
      <output class="poke-line" aria-live="polite"></output>
      <label class="pill-switch-row"><input type="checkbox" name="remember" class="pill-switch" role="switch"><span>设为默认动作</span></label>
      <button class="primary-button" type="submit">${editing ? "保存修改" : "确认互动"}</button>
    </form>`;
  const form = dialog.querySelector("form");
  const field = form.elements.phrase;
  const choices = form.querySelector(".poke-choices");
  const confirm = form.querySelector("button[type=submit]");
  function preview() {
    const action = field.value.trim();
    field.setCustomValidity(action && !/^[\p{L}\p{N}_ ，。！？、…～‘’“”]+$/u.test(action) ? "请使用单行文字和常用中文标点，不含表情" : "");
    form.querySelector("output").textContent = action ? "你 " + action : "";
    confirm.disabled = !action;
    pokeChoices.forEach(([, phrase], i) => {
      choices.children[i].setAttribute("aria-pressed", String(phrase === action));
    });
  }
  for (const [name, phrase] of pokeChoices) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = name;
    button.onclick = () => { field.value = phrase; preview(); };
    choices.append(button);
  }
  field.value = editing ? editing.text.slice("Sienna ".length) : defaultPoke();
  field.oninput = preview;
  preview();
  form.onsubmit = async event => {
    event.preventDefault();
    if (confirm.disabled || id !== conversationId) return;
    const action = field.value.trim();
    const remember = form.elements.remember.checked;
    if (form.dataset.saving) return;
    form.dataset.saving = "true";
    confirm.disabled = true;
    if (await savePoke(avatar, id, action, editing)) {
      if (remember) localStorage.setItem(pokeDefaultKey, action);
      closeSurfaceDialog(dialog);
    } else {
      delete form.dataset.saving;
      preview();
    }
  };
  dialog.querySelector(".model-sheet-head button").onclick = () => closeSurfaceDialog(dialog);
  dialog.onclick = event => { if (event.target === dialog) closeSurfaceDialog(dialog); };
  dialog.oncancel = event => { event.preventDefault(); closeSurfaceDialog(dialog); };
  dialog.onclose = () => { resetSurfaceDialog(dialog); dialog.remove(); };
  document.body.append(dialog);
  bindSheetDrag(dialog, dialog.querySelector(".sheet-handle-zone"));
  showSurfaceDialog(dialog, avatar);
}

function bindPoke(avatar) {
  const id = conversationId;
  let firstTap = -Infinity, timer, startX, startY, held = false;
  const ready = () => avatar.isConnected && id === conversationId && currentView() === "chat" && !send.disabled;
  const stop = () => clearTimeout(timer);
  avatar.addEventListener("pointerdown", event => {
    if (!ready() || event.button !== 0 || !event.isPrimary) return;
    stop();
    held = false;
    startX = event.clientX;
    startY = event.clientY;
    timer = setTimeout(() => {
      if (!ready()) return;
      held = true;
      firstTap = -Infinity;
      openPokeSheet(avatar, id);
    }, 500);
  });
  avatar.addEventListener("pointermove", event => {
    if (Math.hypot(event.clientX - startX, event.clientY - startY) > 10) stop();
  });
  for (const type of ["pointerup", "pointerleave", "pointercancel"]) avatar.addEventListener(type, stop);
  avatar.addEventListener("contextmenu", event => event.preventDefault());
  avatar.addEventListener("click", () => {
    if (!ready() || held) return;
    const now = performance.now();
    if (now - firstTap > 350) {
      firstTap = now;
      return;
    }
    firstTap = -Infinity;
    return savePoke(avatar, id, defaultPoke());
  });
}

function messageAvatar(owner) {
  const avatar = document.createElement("span");
  avatar.className = "message-avatar";
  avatar.dataset.avatarOwner = owner;
  avatar.setAttribute("aria-label", `${owner === "sienna" ? "Sienna" : "Lucien"} 的头像`);
  const fallback = document.createElement("span");
  fallback.textContent = owner === "sienna" ? "S" : "L";
  fallback.setAttribute("aria-hidden", "true");
  // Android can offer image downloads on long press even with pointer-events disabled.
  const image = document.createElement(owner === "lucien" ? "span" : "img");
  if (owner === "lucien") image.className = "poke-avatar-photo";
  else image.alt = "";
  avatar.append(fallback, image);
  syncAvatarElement(avatar);
  if (owner === "lucien") bindPoke(avatar);
  return avatar;
}

function showTypingIndicator(phase = "") {
  if (typingIndicator?.isConnected) {
    typingIndicator.classList.toggle("typing-continuation", Boolean(document.querySelector("#liveReplyPreview")));
    return;
  }
  if (typingIndicator?.isConnected) return;
  typingIndicator = document.createElement("div");
  typingIndicator.className = "message-group ai-reply typing-indicator";
  typingIndicator.setAttribute("aria-label", "Lucien 正在输入");
  const content = document.createElement("div");
  content.className = "message-content";
  const bubble = document.createElement("div");
  bubble.className = "message ai typing-bubble";
  bubble.innerHTML = '<span class="typing-dots" aria-hidden="true"><i></i><i></i><i></i></span>';
  content.append(bubble);
  typingIndicator.append(messageAvatar("lucien"), content);
  typingIndicator.classList.toggle("typing-continuation", Boolean(document.querySelector("#liveReplyPreview")));
  messages.append(typingIndicator);
  schedulePinToLatest();
}

function hideTypingIndicator() {
  typingIndicator?.remove();
  typingIndicator = null;
}

function currentView() {
  return location.hash.match(/^#\/(home|chat|settings|memory|reading|stats|collection)$/)?.[1] || "home";
}

let renderedView = null;
const viewTrail = [];
let restoringNavigation=false, fallbackNavigation=false, renderedNavigationKey="", pendingNavigationKey="", lastHomeEntry=null, navigationCounter=0;
function currentHomeEntry(){
  const entry=window.history.state?.siennaPage;return entry?.view===currentView()?entry:null;
}
function captureHomePage(view=currentView()){
  const page={view};
  if(view==="settings"){
    Object.assign(page,{category:activeSettingsCategory,kind:modelManagerKind,mode:modelManagerMode,returnView:settingsReturnView});
    if(activeSettingsCategory==="model"&&modelManagerMode==="manage"&&document.querySelector("#modelEditDrawer").open)
      page.editor={provider:settingsProvider.value,profileId:document.querySelector("#settingsProfile").value};
  }
  if(view==="memory")Object.assign(page,{page:memoryPage,mind:mind.navigationState(),query:librarySearch.elements.query.value,
    organizerConversation:document.querySelector("#conversationOrganizerForm").elements.conversation.value,returnView:memoryReturnView,
    ...(memoryPage === "index-history" ? { indexConversation: historyIndexConversation } : {})});
  if(view==="collection")Object.assign(page,collectionNavigationState());
  return page;
}
function rememberHomeEntry(){
  const prior=currentHomeEntry();
  const entry={...captureHomePage(),depth:prior?.depth??0,key:prior?.key??"root-"+(++navigationCounter)};
  window.history.replaceState({...window.history.state,siennaPage:entry},"");
  lastHomeEntry={...window.history.state};renderedNavigationKey=entry.key;return entry;
}
function pushHomeEntry(page, { replace = false } = {}){
  const prior=rememberHomeEntry();
  const replaceCurrent = replace || fallbackNavigation;
  const entry={...page,depth:replaceCurrent?prior.depth:prior.depth+1,key:prior.key+"-"+(++navigationCounter)};
  if(replaceCurrent)window.history.replaceState({siennaPage:entry},"","#/"+page.view);
  else window.history.pushState({siennaPage:entry},"","#/"+page.view);
  lastHomeEntry={...window.history.state};renderedNavigationKey=entry.key;return entry;
}
function navigateSubpage(page, options){if(!restoringNavigation&&renderedView===page.view)pushHomeEntry(page, options);}
function closeTopHomeDialog(){
  const dialog=[...document.querySelectorAll("dialog[open]")].filter(d=>!d.classList.contains("dialog-closing")).at(-1);
  if(!dialog)return false;
  if(dialog===settingsDrawer||dialog===conversationDialog)closeDrawer(dialog,false);
  else dialog.close();
  return true;
}
function navigationBack(fallback){
  if(closeTopHomeDialog())return;
  settleSurfaceTransition();
  const entry=currentHomeEntry();
  if(entry?.depth>0){rememberHomeEntry();window.history.back();return;}
  fallbackNavigation=true;
  try{fallback?.();}finally{fallbackNavigation=false;}
}
function onHomeHistoryChange(event){
  const entry=currentHomeEntry();
  const key=entry?.key||"hash:"+currentView();
  if(key===pendingNavigationKey||(entry?.key===renderedNavigationKey&&renderedView===currentView()))return;
  if(event.type==="popstate"&&lastHomeEntry&&renderedView&&closeTopHomeDialog()){
    window.history.pushState(lastHomeEntry,"","#/"+renderedView);return;
  }
  pendingNavigationKey=key;
  if (renderedView === "memory") rememberMemoryScroll();
  showView({ animateMemoryTabs: true });
}
function showView({ animateMemoryTabs = false } = {}) {
  const active=currentView();
  settleSurfaceTransition();
  const entry=currentHomeEntry();
  const previous=renderedView;
  const index = viewTrail.lastIndexOf(active);
  const direction = index >= 0 && active !== previous ? "back" : "forward";
  const update = () => {
    if(currentView()!==active){pendingNavigationKey="";return;}
    renderedView=active;
    if(index >= 0)viewTrail.splice(index+1);
    else viewTrail.push(active);
    if(previous!==active)for(const dialog of [conversationDialog,settingsDrawer])if(dialog.open)closeDrawer(dialog,false);
    restoringNavigation=true;
    try{renderActiveView(active,entry,animateMemoryTabs && previous === active);}finally{restoringNavigation=false;}
    if(!entry)rememberHomeEntry();
    else{renderedNavigationKey=entry.key;lastHomeEntry={...window.history.state};}
    pendingNavigationKey="";
  };
  if(previous && previous!==active && !app.classList.contains("hidden")){
    transitionSurface(update,{direction,target:views[active]});
  }else update();
}
function renderActiveView(active,entry=null,animateMemoryTabs=false) {
  if (active === "chat") {summaryUi.refreshProgress(conversationBound);refreshChatCollectionButtons();}
  if(active!=="memory"&&!views.memory.classList.contains("hidden"))rememberMemoryScroll();
  reportNotificationPresence();
  for (const [name, view] of Object.entries(views)) view.classList.toggle("hidden", name !== active);
  if (active !== "settings") apiKey.value = "";
  if (active === "chat") {
    if (!messageNodes.size || followLatest) schedulePinToLatest();
    if (!codexModels.length && !settingsData.length) refreshModelPickerSettings().catch(() => {});
  }
  if (active === "settings") {
    if(versionEntry&&!versionEntryOpened){versionEntryOpened=true;showSettingsCategory("updates");}
    else if(entry){modelManagerKind=entry.kind||"llm";modelManagerMode=entry.mode||"use";settingsReturnView=entry.returnView||"home";showSettingsCategory(entry.category||"");}
    setModelEditorOpen(false);
    loadSettings().then(()=>{
      if(entry?.editor&&currentView()==="settings"&&currentHomeEntry()?.key===entry.key&&!settingsProvider.disabled){
        settingsProvider.value=entry.editor.provider;
        showProviderFields(entry.editor.profileId);
        setModelEditorOpen(true);
      }
    });
  }
  if(active==="memory"){
    const page = entry ? entry.page || "overview" : memoryPage;
    const tab = memoryTabsOrder.includes(memoryPage) && memoryTabsOrder.includes(page);
    showMemoryPage(page, {
      animate: animateMemoryTabs && tab, refresh: true, tab, indexConversation: entry?.indexConversation,
      restore: entry && (() => {
        memoryReturnView = entry.returnView || "home";
        mind.restoreNavigationState(entry.mind);
        if (entry.query !== undefined) librarySearch.elements.query.value = entry.query;
        organizerReturnSelection = entry.organizerConversation || "";
      }),
    });
  }
  else stopMemoryIndexPolling();
  if (active === "collection") renderCollection(entry);
  if (active === "stats") loadUsageStats();
  if (active === "reading") readingRoom.enter();
  else readingRoom.leave();
  restoreFunctionDrawer();
}

const versionEntry = new URLSearchParams(location.search).get("from") === "workroom";
let versionEntryOpened = false;
const entryReturnView = new URLSearchParams(location.search).get("return") === "chat" ? "chat" : "home";
const entryWorkroomSession = new URLSearchParams(location.search).get("workroom_session") || "";
const entryWorkroomReturn = new URLSearchParams(location.search).get("return_state") || "";
const workroomBackUrl = () => "/workroom/?" + new URLSearchParams({
  return: entryReturnView, tools: "1",
  ...(entryWorkroomSession ? { session: entryWorkroomSession } : {}),
  ...(entryWorkroomReturn ? { return_state: entryWorkroomReturn } : {}),
});

const workroomReturnStorageKey = "sienna.workroom.return";

function rememberWorkroomReturn() {
  const view = currentView();
  const key = crypto.randomUUID?.() ?? String(Date.now());
  const saved = { key, view };
  if (view === "chat") {
    const top = messages.getBoundingClientRect().top;
    const atLatest = distanceFromBottom() <= SCROLL_THRESHOLD;
    const anchor = atLatest ? null : [...messages.querySelectorAll(".message-group[data-message-id]")]
      .find(group => group.getBoundingClientRect().bottom > top);
    saved.chat = {
      conversation: conversationId, draft: input.value, selectionStart: input.selectionStart,
      selectionEnd: input.selectionEnd, editingId: editingMessage?.id, followLatest: atLatest,
      scrollTop: messages.scrollTop,
      ...(anchor ? {
        anchorId: Number(anchor.dataset.messageId), anchorOffset: anchor.getBoundingClientRect().top - top,
      } : {}),
    };
  }
  try {
    sessionStorage.setItem(workroomReturnStorageKey, JSON.stringify(saved));
  } catch {
    return "";
  }
  window.history.replaceState({ ...window.history.state, workroomReturnKey: key }, "");
  return key;
}

function readWorkroomReturn() {
  const key = new URL(location.href).searchParams.get("return_state") || window.history.state?.workroomReturnKey;
  if (!key) return null;
  try {
    const saved = JSON.parse(sessionStorage.getItem(workroomReturnStorageKey));
    return saved?.key === key && saved.view === currentView() ? saved : null;
  } catch {
    return null;
  }
}

function finishWorkroomReturn(saved, restoreChat = true) {
  if (restoreChat && saved.chat?.conversation === conversationId && currentView() === "chat") {
    const chat = saved.chat;
    input.value = chat.draft;
    input.setSelectionRange(chat.selectionStart, chat.selectionEnd);
    editingMessage = messageCache.get(chat.editingId)?.message ?? null;
    editNotice.classList.toggle("hidden", !editingMessage);
    resizeComposer();
    followLatest = chat.followLatest;
    if (!followLatest) {
      const anchor = messageNodes.get(chat.anchorId);
      messages.scrollTop = anchor
        ? messages.scrollTop + anchor.getBoundingClientRect().top - messages.getBoundingClientRect().top - chat.anchorOffset
        : chat.scrollTop;
      updateScrollButton();
    }
  }
  const state = { ...window.history.state };
  delete state.workroomReturnKey;
  const url = new URL(location.href);
  url.searchParams.delete("return_state");
  window.history.replaceState(state, "", url);
  try { sessionStorage.removeItem(workroomReturnStorageKey); } catch {}
}

let drawerFunctionOrigin = "";
function enterDrawerFunction({ keepOpen = false } = {}) {
  drawerFunctionOrigin = currentView();
  window.history.replaceState({ ...window.history.state, restoreFunctions: true }, "");
  if (!keepOpen) closeDrawer(settingsDrawer, false);
}
function restoreFunctionDrawer() {
  const url = new URL(location.href);
  const returningFromWorkroom = url.searchParams.get("drawer") === "functions";
  const restore = window.history.state?.restoreFunctions || returningFromWorkroom;
  if (!restore || !["home", "chat"].includes(currentView()) || app.classList.contains("hidden")) return;
  const next = { ...window.history.state };
  delete next.restoreFunctions;
  url.searchParams.delete("drawer");
  window.history.replaceState(next, "", url);
  drawerFunctionOrigin = "";
  showSettingsDrawer();
  if (returningFromWorkroom) settingsDrawer.classList.add("drawer-ready");
}
function returnFromDrawerFunction(target){navigationBack(()=>go(target||"home"));}
function go(view,detail={}){
  settleSurfaceTransition();
  if(view===currentView()&&renderedView===view&&(!Object.keys(detail).length||(view==="settings"&&detail.category===activeSettingsCategory)||(view==="memory"&&detail.page===memoryPage)))return;
  const page={view,...detail};
  if(view==="settings")Object.assign(page,{category:detail.category??"",kind:detail.kind??modelManagerKind,mode:detail.mode??"use",returnView:detail.returnView??currentView()});
  if(view==="collection")Object.assign(page,{exitDepth:currentHomeEntry()?.depth??0,returnView:currentView()});
  if(view==="memory")Object.assign(page,{page:detail.page??"overview",returnView:detail.returnView??currentView()});
  pushHomeEntry(page);showView();
}
function openSettings(returnView,category=""){go("settings",{category,returnView,kind:modelManagerKind,mode:"use"});}

let memoryReturnView = "home";
function openMemoryCenter(page = "overview") {
  const from = currentView();
  if(from==="memory")showMemoryPage(page);
  else go("memory",{page,returnView:from});
}

