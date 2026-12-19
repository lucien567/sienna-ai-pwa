/* 认知生长庭院：十二种 SVG 植物源稿
 * 0:雏菊 / 1:铃兰 / 2:薰衣草 / 3:山茶 / 4:银杏 / 5:绣球 / 6:三叶草 / 7:郁金香 / 8:尤加利 / 9:勿忘我 / 10:蕨类 / 11:小苍兰
 * 在 web/src/20-memory-center.js 的 gardenArt() 中，将原 plant(record, seasonIndex) 替换为本函数（改名 plant），landscape/portrait 可原样调用。
 * 不引入依赖，不读写数据库，不使用模型或图片。图鉴编号不是植物身份，身份仅由 record.id 决定。
 * 四季只改变视觉，年月/搜索独立筛选；庭院景观使用生效认知而非月份筛选结果。
 * 部分植物天然为观叶种，季节色彩不代表真实生长记录；新增叶片/连枝仅根据已知 operation 绘制。
 * 正式接入后按 AGENTS.md 执行构建和必要检查。此文件为设计源稿，不直接进入 PWA 构建。
 */
function gardenPlantSvg(record, seasonIndex = 3) {
  // Stable identity: numeric IDs cycle through the collection; other IDs use a stable hash.
  const key = String(record?.id ?? "");
  const hash = Array.from(key).reduce((h,c)=>(Math.imul(h,31)+c.codePointAt(0))>>>0,0);
  const variant = /^\d+$/.test(key) ? Number(BigInt(key)%12n) : hash%12;
  const palettes=[
    {leaf:"#A1B994",dark:"#809D7B",tint:"#E6C3CD"},
    {leaf:"#85A98C",dark:"#6E937A",tint:"#F1DBA8"},
    {leaf:"#B9A071",dark:"#A68E69",tint:"#D2A181"},
    {leaf:"#93ADA2",dark:"#78958A",tint:"#E6E2D8"}
  ];
  const s=palettes[seasonIndex]||palettes[3];
  const mix=(a,b,t)=>"#"+[1,3,5].map(i=>Math.round(parseInt(a.slice(i,i+2),16)*(1-t)+parseInt(b.slice(i,i+2),16)*t).toString(16).padStart(2,"0")).join("");
  const bloom=c=>mix(c,s.tint,.17);
  const path=(d,fill="none",stroke=s.dark,w=1.4)=>`<path d="${d}" fill="${fill}" stroke="${stroke}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round"/>`;
  const line=(d,w=1.6)=>path(d,"none",s.dark,w);
  const ellipse=(x,y,rx,ry,angle,fill=s.leaf,stroke=s.dark,w=.5)=>`<ellipse cx="${x}" cy="${y}" rx="${rx}" ry="${ry}" transform="rotate(${angle} ${x} ${y})" fill="${fill}" stroke="${stroke}" stroke-width="${w}"/>`;
  const dot=(x,y,r,fill,stroke="none")=>`<circle cx="${x}" cy="${y}" r="${r}" fill="${fill}" stroke="${stroke}" stroke-width=".35"/>`;
  const leaves=(ps)=>ps.map(([x,y,a,rx=6,ry=13])=>ellipse(x,y,rx,ry,a)).join("");
  const radial=(x,y,color,n=5,spread=5,rx=3.9,ry=4.8,center="#C6AC78")=>Array.from({length:n},(_,j)=>{const a=j*2*Math.PI/n;return ellipse(x+spread*Math.cos(a),y+spread*Math.sin(a),rx,ry,j*360/n+90,color,mix(color,"#9D907A",.25),.35)}).join("")+dot(x,y,Math.max(1.5,spread*.53),center);
  let art="";
  switch(variant){
    case 0: // 雏菊
      art=line("M55 113 Q49 75 55 35 M53 85 Q34 73 27 56 M54 73 Q77 65 83 46")+leaves([[43,83,-40],[66,72,45],[34,65,-40]]);
      art+=[[55,30],[27,52],[83,42]].map(([x,y])=>radial(x,y,bloom("#F5EEDD"),8,7,3.5,5.9)).join("");break;
    case 1: // 铃兰
      art=line("M51 113 Q43 62 66 23 Q80 18 84 30")+path("M51 113 Q18 67 30 35 Q53 57 51 113Z",s.leaf)+path("M51 113 Q85 69 85 43 Q59 59 51 113Z",s.leaf);
      for(const [x,y] of [[66,29],[59,44],[53,59],[50,75]]) art+=line(`M${x} ${y} q12 -7 14 3`,.9)+path(`M${x+10} ${y-1} q7 -4 10 2 q-1 5 3 9 q-5 -2 -6 1 q-4 -3 -7 0 q-4 -5 0 -12Z`,bloom("#FAF7EC"),"#BCC5B3",.7);break;
    case 2: // 薰衣草
      for(const [x,j] of [[-17,0],[0,1],[17,2]]){art+=line(`M55 113 Q${55+x} 70 ${55+x} ${18+j%2*8}`,1.3);for(let k=0;k<7;k++)art+=ellipse(55+x+(k%2?3:-3),23+j%2*8+k*5,3.7,5,k%2?35:-35,bloom(k%2?"#B4AAC9":"#A39AB7"),"#A29AB0",.35);}
      art+=path("M55 104 Q20 75 25 63 Q47 74 55 104Z",s.leaf)+path("M55 93 Q78 66 87 65 Q75 86 55 93Z",s.leaf);break;
    case 3: // 山茶
      art=line("M55 113 Q45 72 60 33 M53 83 L28 66 M55 67 L80 50",2)+leaves([[31,68,-55,9,16],[77,54,45,9,16],[44,89,-32,9,16],[66,78,45,9,16]]);
      art+=radial(59,32,bloom("#D5A6A4"),7,9,7,9)+radial(59,32,bloom("#E4B8B2"),5,5,4.8,5)+dot(59,32,3,"#D4B37B");break;
    case 4: // 银杏
      art=line("M55 113 Q50 75 60 30 M53 91 L27 65 M53 74 L84 54");
      for(const [x,y,a] of [[60,30,0],[27,65,-45],[84,54,40],[48,60,-25]])art+=`<g transform="translate(${x} ${y}) rotate(${a})">${path("M0 0 Q-25 -15 -15 -28 Q-7 -35 0 -28 Q9 -35 18 -25 Q25 -14 0 0Z",seasonIndex===2?"#C7B474":mix(s.leaf,"#C5B77C",.35),"#AFA46D",.6)}${path("M0 0 L-12 -23 M0 0 V-27 M0 0 L14 -22","none","#AFA46D",.65)}</g>`;break;
    case 5: // 绣球
      art=line("M55 113 Q48 71 55 45",2)+leaves([[37,79,-43,11,21],[73,70,45,11,21]]);
      for(let j=0;j<19;j++){const x=55+Math.sqrt(j)*6*Math.cos(j*2.4),y=38+Math.sqrt(j)*5*Math.sin(j*2.4);art+=radial(x,y,bloom(j%3?"#A9BCCB":"#C3CAD8"),4,3.2,2.9,3.4,"#EBE5CD");}break;
    case 6: // 三叶草
      for(const [x,y] of [[30,63],[55,33],[81,70]]){art+=line(`M55 113 Q55 85 ${x} ${y}`,1.5);for(let k=0;k<3;k++){const a=k*2*Math.PI/3-Math.PI/2;art+=ellipse(x+8*Math.cos(a),y+8*Math.sin(a),8,10,k*120,s.leaf);}}
      break;
    case 7: // 郁金香
      art=line("M55 113 Q47 72 55 35")+path("M55 111 Q20 83 23 53 Q47 65 55 111Z",s.leaf)+path("M55 102 Q85 79 85 48 Q61 66 55 102Z",s.leaf);
      art+=path("M55 47 Q32 43 33 17 L46 25 L55 13 L65 25 L78 17 Q77 43 55 47Z",bloom("#DAB7BE"),"#C49FA9",.7)+path("M55 47 Q47 31 46 25 M55 47 Q63 32 65 25","none","#C49FA9",.7);break;
    case 8: // 尤加利
      art=line("M55 113 Q67 76 50 16");
      for(const [x,y] of [[55,24],[58,40],[61,57],[60,74],[57,91]])art+=ellipse(x-9,y,7,12,-55,mix(s.leaf,"#9AB6AC",.42))+ellipse(x+10,y-5,7,12,48,mix(s.leaf,"#8FAEA4",.42));break;
    case 9: // 勿忘我
      art=line("M55 113 Q45 76 54 37 M52 79 Q24 60 28 40 M54 66 Q78 48 83 27")+leaves([[30,58,-40,5,12],[66,73,40,5,12],[45,94,-25,5,12]]);
      for(const [x,y] of [[24,36],[36,29],[53,30],[63,19],[79,27],[87,38],[43,47]])art+=radial(x,y,bloom("#9FB7D0"),5,4,3.2,3.5,"#D9C181");break;
    case 10: // 蕨类
      for(const k of [-1,0,1]){art+=line(`M55 113 Q${55+k*22} 61 ${55+k*29} ${22+Math.abs(k)*17}`,1.5);for(let j=0;j<7;j++){const x=55+k*(7+j*3),y=94-j*10+Math.abs(k)*3;art+=`<g transform="translate(${x} ${y}) rotate(${k*22})">${ellipse(-7,-2,9-j*.65,3.2,25,s.leaf)}${ellipse(7,-5,9-j*.65,3.2,-25,mix(s.leaf,s.dark,.28))}</g>`;}}break;
    case 11: // 小苍兰
      art=line("M55 113 Q47 61 66 30 M66 30 Q80 25 94 17")+path("M55 111 Q25 80 31 45 Q48 70 55 111Z",s.leaf)+path("M55 105 Q72 69 81 57 Q78 84 55 105Z",s.leaf);
      for(const [x,y] of [[63,32],[75,27],[86,23],[94,17]])art+=path(`M${x-6} ${y+5} Q${x-10} ${y-9} ${x} ${y-7} Q${x+13} ${y-9} ${x+8} ${y+3}Z`,bloom("#DFCEA0"),"#C9B788",.6);break;
  }
  // Growth marks are additive and driven only by explicit stored history operations.
  // The season and the plant ID do not affect the count.
  const history=Array.isArray(record?.history)?record.history:[];
  const live=v=>v.active!==false&&v.active!==0;
  const revisions=history.filter(v=>Number(v.version)>1&&v.operation==="write"&&live(v)).length;
  const merges=history.filter(v=>v.operation==="merge"&&live(v)).length;
  for(let n=0;n<Math.min(revisions,5);n++){const side=n%2?-1:1,y=101-n*8,x=55+side*(9+n*2);art+=line(`M55 ${y+5} Q${x} ${y+3} ${x} ${y}`, .85)+ellipse(x,y-3,4,7,side*42,"#C0D2A4",s.dark,.45);}
  if(merges)art+=line("M55 113 Q83 101 92 72",1.5)+ellipse(83,89,5,10,45,s.leaf)+ellipse(92,72,5,10,28,s.leaf);
  // Same coordinate system as the original gardenArt().plant(): base (0,0), approx. 140 units tall.
  return `<g transform="scale(1.23) translate(-55 -113)">${art}</g>`;
}
