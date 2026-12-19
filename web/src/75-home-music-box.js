// Adapted from design/home/music-box-preview.html.
function mountHomeMusicBox(home){
  const host=home.querySelector(".window-home"),windowEl=host?.querySelector(".home-window");
  const topbar=home.querySelector(".home-topbar");
  if(!host||!windowEl||!topbar||host.querySelector(".sl-musicbox"))return;
  const box=document.createElement("div");box.className="sl-musicbox";
  box.innerHTML=`<button type="button" aria-label="播放八音盒" aria-pressed="false"><svg viewBox="0 0 320 270" aria-hidden="true">
  <defs><linearGradient id="sl-box-wood" x2="0" y2="1"><stop stop-color="#fff4df" stop-opacity=".5"/><stop offset="1" stop-color="#745947" stop-opacity=".12"/></linearGradient><radialGradient id="sl-box-light"><stop stop-color="#fff2c9" stop-opacity=".6"/><stop offset="1" stop-color="#fff2c9" stop-opacity="0"/></radialGradient></defs>
  <ellipse cx="160" cy="248" rx="119" ry="12" fill="#a88c71" opacity=".13"/>
  <rect class="sl-wood" x="69" y="24" width="182" height="157" rx="43" stroke="#f5e9d9" stroke-width="5"/>
  <rect class="sl-sky" x="79" y="34" width="162" height="138" rx="34"/>
  <g data-scene="dawn"><circle cx="195" cy="67" r="30" fill="#f9edc9" opacity=".65"/><g class="sl-figure"><path d="M160 151Q149 112 160 82M156 127Q126 98 131 120Q137 134 156 127M159 140Q194 112 188 131Q178 148 159 140" stroke="#839982" fill="#a5b49b" stroke-width="2"/><g fill="#fffcf0"><ellipse cx="160" cy="58" rx="11" ry="18"/><ellipse cx="160" cy="106" rx="11" ry="18"/><ellipse cx="136" cy="82" rx="18" ry="11"/><ellipse cx="184" cy="82" rx="18" ry="11"/><ellipse cx="143" cy="65" rx="10" ry="17" transform="rotate(-45 143 65)"/><ellipse cx="177" cy="99" rx="10" ry="17" transform="rotate(-45 177 99)"/><ellipse cx="177" cy="65" rx="10" ry="17" transform="rotate(45 177 65)"/><ellipse cx="143" cy="99" rx="10" ry="17" transform="rotate(45 143 99)"/></g><circle cx="160" cy="82" r="13" fill="#d8b675"/><circle cx="157" cy="79" r="4" fill="#e8ce91"/></g></g>
  <g data-scene="day"><g fill="#f9f8ef" opacity=".8"><ellipse cx="112" cy="64" rx="24" ry="9"/><ellipse cx="211" cy="127" rx="23" ry="8"/></g><g class="sl-figure"><path d="M160 105C91 36 99 118 160 112C107 165 154 164 160 114C166 164 213 165 160 112C221 118 229 36 160 105" fill="#cda9ad" stroke="#b48d98" stroke-width="1.2"/><path d="M160 103V128M160 103Q147 88 141 91M160 103Q173 88 179 91" stroke="#927f78" stroke-width="2" fill="none" stroke-linecap="round"/><path d="M152 105Q126 73 116 82M168 105Q194 73 204 82" fill="none" stroke="#f2dcce" stroke-width="2"/></g></g>
  <g data-scene="dusk"><g class="sl-figure"><circle cx="160" cy="100" r="65" fill="url(#sl-box-light)"/><circle cx="160" cy="95" r="34" fill="#f9e0ad"/></g><path d="M79 132Q115 103 157 132T241 122V138Q241 172 207 172H113Q79 172 79 138Z" fill="#b79790"/><path d="M79 148Q116 127 163 151T241 141V138Q241 172 207 172H113Q79 172 79 148Z" fill="#9e8990"/></g>
  <g data-scene="night"><g fill="#f5e9c6"><circle cx="105" cy="73" r="1.8"/><circle cx="203" cy="60" r="1.4"/><circle cx="115" cy="132" r="1.3"/><circle cx="218" cy="118" r="2"/><path d="M126 49l2 7 7 2-7 2-2 7-2-7-7-2 7-2z"/><circle cx="189" cy="144" r="1"/></g><g class="sl-figure"><circle cx="160" cy="108" r="64" fill="url(#sl-box-light)"/><path d="M169 63A44 44 0 1 0 201 126A40 40 0 0 1 169 63" fill="#fff0c4"/><path d="M164 119C150 109 156 101 164 108C172 101 178 109 164 119" fill="#e8c9a0"/></g></g>
  <ellipse cx="160" cy="176" rx="106" ry="22" fill="#eddbc4" stroke="#c6aa8d"/>
  <path class="sl-wood" d="M54 176V221Q54 248 160 248Q266 248 266 221V176Q160 217 54 176" stroke="#bca18a"/><path d="M54 176V221Q54 248 160 248Q266 248 266 221V176Q160 217 54 176" fill="url(#sl-box-wood)"/>
  <ellipse cx="160" cy="177" rx="77" ry="14" fill="#c3ae94"/><ellipse cx="160" cy="174" rx="67" ry="10" fill="#ded0b5"/>
  <path d="M67 219Q160 248 253 219" fill="none" stroke="#ead8c0" stroke-width="1.5"/>
  <rect x="124" y="207" width="72" height="24" rx="4" fill="#ecd8b6" stroke="#bfa58a"/>
  <text x="160" y="223" text-anchor="middle" font-family="Georgia,serif" font-size="12" fill="#92765d">S &amp; L</text>
  <g class="sl-crank"><path d="M266 204H278V194" fill="none" stroke="#ad9379" stroke-width="4" stroke-linecap="round"/><circle cx="278" cy="191" r="5" fill="#dcc4a0" stroke="#b69b7d"/></g></svg><span class="sl-hint" aria-live="polite">♪ 轻轻拧动发条</span></button>`;
  windowEl.after(box);
  const toggle=document.createElement("button");toggle.type="button";toggle.className="sl-home-style";toggle.dataset.cp="none";topbar.append(toggle);
  const playButton=box.querySelector("button"),hint=box.querySelector(".sl-hint");playButton.dataset.cp="none";
  const tracks={
    dawn:{title:"晨光来信",beat:.40,notes:[[72,1],[76,1],[79,2],[81,1],[79,1],[76,2],[74,1],[77,1],[81,2],[79,1],[76,1],[74,1],[72,3]]},
    day:{title:"蝴蝶散步",beat:.33,notes:[[76,1],[79,1],[83,1],[81,1],[79,2],[74,1],[78,1],[81,1],[79,1],[76,2],[72,1],[76,1],[79,1],[76,1],[74,1],[72,3]]},
    dusk:{title:"晚霞归途",beat:.46,notes:[[69,2],[72,1],[76,2],[74,1],[72,2],[67,1],[71,1],[74,2],[76,1],[74,1],[71,2],[69,1],[72,1],[71,1],[69,3]]},
    night:{title:"月光留声",beat:.53,notes:[[76,1],[79,1],[74,2],[72,1],[71,1],[69,2],[72,1],[76,1],[77,2],[76,1],[74,1],[72,2],[71,1],[74,1],[72,3]]}
  };
  const key="sienna_home_visual_style";let mode="musicbox";try{if(localStorage.getItem(key)==="window")mode="window"}catch{}
  let ctx=null,timer=null,epoch=0;
  function phase(){return tracks[home.dataset.windowPhase]?home.dataset.windowPhase:"night"}
  function updatePhase(){if(box.dataset.phase!==phase()){if(ctx)stop();box.dataset.phase=phase()}}
  function setPlaying(on,label){box.dataset.playing=String(on);playButton.setAttribute("aria-pressed",String(on));playButton.setAttribute("aria-label",on?"停止八音盒":"播放八音盒");hint.textContent=label||(on?"Ⅱ "+tracks[phase()].title:"♪ 轻轻拧动发条")}
  function stop(label){epoch++;clearTimeout(timer);timer=null;const old=ctx;ctx=null;if(old&&old.state!=="closed")old.close().catch(()=>{});setPlaying(false,typeof label==="string"?label:undefined)}
  function applyMode(){if(mode==="window")stop();windowEl.hidden=mode!=="window";box.hidden=mode!=="musicbox";toggle.textContent=mode==="musicbox"?"切换圆窗":"切换八音盒";toggle.setAttribute("aria-label",toggle.textContent);try{localStorage.setItem(key,mode)}catch{}}
  toggle.addEventListener("click",()=>{mode=mode==="musicbox"?"window":"musicbox";applyMode()});
  playButton.addEventListener("click",async()=>{
    if(ctx){stop();return}
    const id=++epoch;
    try{
      const Audio=window.AudioContext||window.webkitAudioContext;if(!Audio)throw Error("unsupported");
      const audio=new Audio();ctx=audio;await audio.resume();if(id!==epoch)return;
      if(audio.state!=="running")throw Error("blocked");
      const track=tracks[phase()],master=audio.createGain();master.gain.value=.30;master.connect(audio.destination);
      let offset=.04;const start=audio.currentTime;track.notes.forEach(([note,beats],index)=>{
        const t=start+offset;const f=440*Math.pow(2,(note-69)/12);
        [1,2.01,3.015].forEach((harmonic,j)=>{const o=audio.createOscillator(),a=audio.createGain();const tail=1.45-j*.29;o.type="sine";o.frequency.value=f*harmonic;a.gain.setValueAtTime(.0001,t);a.gain.exponentialRampToValueAtTime(.19/(j+1)**2,t+.009);a.gain.exponentialRampToValueAtTime(.0001,t+tail);o.connect(a);a.connect(master);o.start(t);o.stop(t+tail+.02)});
        offset+=beats*track.beat;
      });
      setPlaying(true);timer=setTimeout(()=>{if(id===epoch)stop("♪ 再听一次")},(offset+1.5)*1000);
    }catch{if(id===epoch)stop("暂时无法播放 · 点击重试")}
  });
  const observer=new MutationObserver(()=>{updatePhase();if(home.classList.contains("hidden")||home.hidden||home.getAttribute("aria-hidden")==="true")stop()});
  observer.observe(home,{attributes:true,attributeFilter:["class","hidden","aria-hidden","data-window-phase"]});
  const visibility=()=>{if(document.hidden)stop()};
  document.addEventListener("visibilitychange",visibility);window.addEventListener("pagehide",stop);
  updatePhase();applyMode();
  return {stop,destroy(){stop();observer.disconnect();document.removeEventListener("visibilitychange",visibility);window.removeEventListener("pagehide",stop);box.remove();toggle.remove();windowEl.hidden=false}};
}
