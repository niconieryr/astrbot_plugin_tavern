"use strict";
const $ = selector => document.querySelector(selector);
const all = selector => [...document.querySelectorAll(selector)];
const bridge = window.AstrBotPluginView || window.AstrBotPluginPage;
const icons = {
  users:"M15 20v-2a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v2M9 10a3.5 3.5 0 1 0 0-7 3.5 3.5 0 1 0 0 7Zm7-6a3.5 3.5 0 0 1 0 6.5M17 14a4.5 4.5 0 0 1 4 4v2",
  tag:"M3 3h8l10 10-8 8L3 11ZM8 7a1 1 0 1 0 .01 0",
  orbit:"M12 2a10 10 0 1 0 10 10M12 6a6 6 0 1 0 6 6M12 12l4-4m3-7 1.1 2.9L23 5l-2.9 1.1L19 9l-1.1-2.9L15 5l2.9-1.1z",
  panel:"M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2ZM15 4v16",
  search:"M10 3a7 7 0 1 0 0 14 7 7 0 1 0 0-14M15 15l6 6",
  close:"m6 6 12 12M18 6 6 18",
  back:"m15 5-7 7 7 7",
  next:"m9 5 7 7-7 7",
  note:"M5 3h14v13l-5 5H5zM9 8h6m-6 4h4m1 9v-5h5",
  photo:"M5 3h14q2 0 2 2v14q0 2-2 2H5q-2 0-2-2V5q0-2 2-2Zm-2 14 5-5 4 4 5-6 4 5M8 7a1.2 1.2 0 1 0 .1 0Z",
  pointer:"M6 11V9a6 6 0 0 1 12 0v6a6 6 0 0 1-12 0zM12 7v3",
  sparkle:"M11 3q1 8 9 9-8 1-9 9-1-8-9-9 8-1 9-9Zm8-2v6m-3-3h6",
  timer:"M12 5a8 8 0 1 0 0 16 8 8 0 1 0 0-16Zm0 4v4l3 2M10 2h4",
  tools:"M14 6a5 5 0 0 0-6 6L3 17a2.8 2.8 0 0 0 4 4l5-5a6 6 0 0 0 7-8l-4 4-3-3 4-4z",
  menu:"M3 6h18M3 12h18M3 18h18",
  monitor:"M3 4h18v13H3zM12 17v4M7 21h10",
  sun:"M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.4 1.4M17.6 17.6 19 19M5 19l1.4-1.4M17.6 6.4 19 5M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0",
  moon:"M20 15A9 9 0 0 1 9 4a9 9 0 1 0 11 11Z",
  chart:"M3 3v18h18M8 16v-4m5 4V6m5 10V9",
  save:"M5 4h12l3 3v13H4V4h1Zm3 0v6h8V4M8 20v-6h8v6",
  refresh:"M20 11a8 8 0 1 0-2 6m2-13v7h-7",
  undo:"M4 5v6h6M4 11a8 8 0 1 1 2 7",
  chat:"M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2h-9l-6 3v-3H3V6a2 2 0 0 1 2-2Zm3 6h8m-8 4h4",
  pen:"m4 16 12-12q1-1 2 0l2 2q1 1 0 2L8 20l-5 1zM14 6l4 4M13 20h8",
  book:"M12 6Q8 3 2 5v14q5-2 10 1 5-3 10-1V5q-6-2-10 1v14",
  layers:"M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5",
  tune:"M3 6h4m4 0h10M3 12h10m4 0h4M3 18h4m4 0h10M7 4h4v4H7zm6 6h4v4h-4zm-6 6h4v4H7z",
  play:"M5 4a1 1 0 0 1 2-1l14 8q1 1 0 2L7 21a1 1 0 0 1-2-1Z",
  plus:"M5 12h14M12 5v14",
  trash:"M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15m-8 4v7m4-7v7",
};
function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns,"svg");
  const path = document.createElementNS(ns,"path");
  svg.setAttribute("viewBox","0 0 24 24");
  svg.setAttribute("aria-hidden","true");
  for(const [k,v] of Object.entries({d:icons[name],stroke:"currentColor","stroke-width":1.8,"stroke-linecap":"round","stroke-linejoin":"round",fill:"none"})) path.setAttribute(k,v);
  svg.append(path);
  return svg;
}
all("[data-icon]").forEach(el => el.prepend(icon(el.dataset.icon)));
function el(tag, text="", cls=""){
  const node=document.createElement(tag);
  node.textContent=text;
  node.className=cls;
  return node;
}
let server, draft, guide="A", busy=false, previewId=0, toastTimer;
const guideKey=()=>guide==="A"?"guide_a":"guide_b";
const dirty=()=>server && Object.keys(draft).some(k=>draft[k]!==server.values[k]);
function toast(message){
  $("#toast").textContent=message;
  $("#toast").hidden=false;
  clearTimeout(toastTimer);
  toastTimer=setTimeout(()=>$("#toast").hidden=true,2600);
}
function notice(message=""){
  $("#notice").hidden=!message;
  $("#notice").textContent=message;
  if(message) $("#notice").scrollIntoView({block:"nearest"});
}
$("#cancel").onclick=()=>$("dialog").close("cancel");
$("#accept").onclick=()=>$("dialog").close("ok");
function confirmAction(title,hint){
  const box=$("dialog");
  $("#prompt").textContent=title;
  $("#hint").textContent=hint;
  box.returnValue="";
  return new Promise(resolve=>{
    box.onclose=()=>resolve(box.returnValue==="ok");
    box.showModal();
  });
}
function status(){
  const changed=dirty();
  $(".lens-links").inert=busy||!server;
  $("#inspectBody").disabled=busy||!server;
  $("#save").disabled=busy||!changed;
  $("#reload").disabled=busy;
  $("#ready").inert=busy;
  $("nav").inert=busy||!server;
  $("#live").disabled=busy||!server;
  $("#save").title=changed?"保存所有页面的更改 (Ctrl + S)":"没有未保存的更改";
  $("#status").textContent=busy?"同步中…":changed?"未保存":server?"已同步":"未连接";
  $("#status").classList.toggle("dirty",!!changed);
}
function invalidate(){
  previewId++;
  $("#run").disabled=false;
  const empty=el("div","","preview-empty");
  empty.append(icon("layers"),el("h3","组装结果"),el("p","运行预览后，在这里对比 QQ 正文、历史回放和模型请求。"));
  $("#results").replaceChildren(empty);
}
function changed(){
  notice();
  status();
  invalidate();
  budgetSettings();
}
let budgetId=0;
const quotas=["history_budget","tool_budget","memory_budget"];
function budgetSettings(){
  budgetId++;
  $("#testBudget").disabled=false;
  $("#budgetPreview").hidden=true;
  for(const button of all("[data-level]"))button.setAttribute("aria-pressed",String(button.dataset.level===draft.history_clean));
  $("#memoryBudget").disabled=!draft.split_memory;
  $("#memoryBudgetHint").textContent=draft.split_memory?"按完整条目取舍。主动查询的当轮结果始终保留。":"已关闭分离临时记忆。请先在「上下文与回复」中开启。";
  const limits=quotas.slice(0,draft.split_memory?3:2).map(key=>draft[key]);
  const errors=limits.some(n=>!Number.isInteger(n)||n<0||n>131072);
  $("#budgetSum").textContent=errors?"请输入 0 至 131072 的整数。":limits.includes(0)?"部分分段不限额，实际输入还包含固定内容。":"以上启用的分段合计约 "+limits.reduce((a,b)=>a+b,0).toLocaleString()+" tokens，非整次请求上限。";
}
$("#resetBudget").onclick=()=>{
  for(const k of quotas)$('[data-key="'+k+'"]').value=draft[k]=server.defaults[k];
  changed();
};
$("#testBudget").onclick=async()=>{
  const id=++budgetId,target=$("#budgetPreview");
  $("#testBudget").disabled=true;notice();
  try{
    const data=await bridge.apiPost("preview",{mode:guide,values:draft,demo:true,messages:["那天排练谁带吉他？"]});
    if(id!==budgetId)return;
    target.hidden=false;
    target.replaceChildren(el("h3","虚构群聊试算"),el("p","含一轮人设示例、一次引用、重复工具结果、空查询和两条共享记忆。不会保存配置或发起模型请求。"),budgetReport(data.stats));
    target.scrollIntoView({block:"nearest"});
  }catch(e){if(id===budgetId)notice(e.message||"试算失败");}
  finally{if(id===budgetId)$("#testBudget").disabled=false;}
};
function budgetReport(s){
  const box=el("div","","budget-diff");
  if(!s?.budgets){box.hidden=true;return box;}
  const fmt=n=>Number(n||0).toLocaleString();
  const diff=s.before.tokens-s.after.tokens;
  const head=el("div","","row");
  head.append(el("h3","组装前后"),el("strong",fmt(s.before.tokens)+" → "+fmt(s.after.tokens)+" tokens"));
  box.append(head,el("p","文本 "+fmt(s.before.chars)+" → "+fmt(s.after.chars)+" 字符 · 估算"+(diff<0?"增加 ":"减少 ")+fmt(Math.abs(diff))+" tokens"));
  for(const [key,label] of [["history","近期对话"],["tools","历史工具"],["memory","自动记忆"]]){
    const v=s.budgets[key];
    const row=el("div","","budget-line"),bars=el("div","","bars");
    for(const n of [v.before,v.after]){
      const bar=el("span");
      bar.style.width=(100*n/Math.max(1,v.before,v.after))+"%";
      bars.append(bar);
    }
    const count=el("div",fmt(v.before)+" → "+fmt(v.after));
    count.append(el("small",v.limit?"预算 "+fmt(v.limit):"不限"));
    row.append(el("span",label),bars,count);box.append(row);
  }
  const chips=el("div","","chips");
  for(const [k,name] of Object.entries({examples:"示例隔离",reminders:"分离提醒",quotes:"分离引用",past_tools:"历史工具返回",tool_summaries:"已带入工具摘要",missing_tool_summaries:"缺少工具摘要",empty_tools:"空结果",duplicate_tools:"重复结果",omitted_tools:"超额省略的工具摘要",budget_dropped:"对话超额省略",memory_items:"自动记忆",memory_mentions:"含本人线索",memory_omitted:"记忆超额省略",recalled:"主动召回"})){
    if(s[k])chips.append(el("span",name+" "+s[k]+(["examples","budget_dropped"].includes(k)?" 轮":" 条")));
  }
  box.append(chips,el("p","灰色为处理前，紫色为处理后。总量含引导和当轮工具交互，按文本估算，不含工具定义、媒体和签名。"));
  return box;
}
function updateMode(){
  all('[data-key="mode"]').forEach(select=>select.value=draft.mode);
  all(".card").forEach(b=>b.querySelector(".badge").hidden=!draft.mode.startsWith(b.dataset.guide));
}
function archiveHelp(){
  const sizes={短:[2,4],标准:[4,8],高:[8,12],超高:[12,16]}[draft.archive];
  $("#archiveHelp").textContent=sizes?"归档时留出最近 "+sizes[0]+" 轮，更早的对话每 "+sizes[1]+" 轮归档一次。可发送的原文还受近期对话预算限制。":"不额外归档，仍按近期对话预算取舍。";
}
function chat(){
  const panel=$("#chat"), text=draft[guideKey()];
  const script=text.trim()?text:server.defaults[guideKey()];
  const position=panel.scrollTop;
  panel.replaceChildren();
  $("#count").textContent=script.length+" 字";
  const markers=script.split("{{history}}").length-1;
  $("#marker").textContent=!text.trim()?"留空，使用内置引导":markers===1?"{{history}} 处插入聊天记录":markers?"只能有一个历史分界":"无分界，全文放在开头";
  for(const line of script.replaceAll("{{history}}","\n{{history}}\n").split("\n")){
    if(!line.trim())continue;
    if(line.trim()==="{{history}}"){
      panel.append(el("div","聊天记录","split"));
      continue;
    }
    const match=line.match(/^\s*\|([^|]+)\|(.*)$/);
    const who=match?match[1].trim():"引导";
    const mine=who==="夏目安安";
    const block=el("div","",mine?"bubble mine":"bubble");
    const avatar=el("span",mine?"安":who==="小猫之神"?"喵":who.slice(0,1),"avatar");
    avatar.title=who;
    avatar.setAttribute("aria-label",who);
    block.append(avatar,el("div",match?match[2]:line,"speech"));
    panel.append(block);
  }
  panel.scrollTop=position;
}
let bId="summon", bView="edit", bChanges={}, bBroken=false;
let habitField="text";
const habitId="message_habits";
const mediaId="media_guide";
let mediaSample="image";
const bField=m=>m.before_tool?habitField:"text";
const bSource=(m,field="text")=>bChanges[m.id]?.[field]??m[field];
function bDialogue(m,includeTool=draft.intermediate_reply){
  return bSource(m)+(m.before_tool&&includeTool?"\n\n"+bSource(m,"before_tool"):"");
}
const bOn=m=>bChanges[m.id]?.enabled!==false;
function bConditions(){
  const reasons=new Map();
  for(const m of [...server.modules].reverse()){
    if(!bOn(m))reasons.set(m.id,"已关闭");
    else if(["structured","summary","chapter"].includes(m.need)&&!draft.structured)reasons.set(m.id,"需开启结构化回复");
    else if(m.need==="summary"&&draft.summaries==="关闭")reasons.set(m.id,"小总结已关闭");
    else if(m.need==="chapter"&&(!draft.chapters||draft.archive==="关闭"))reasons.set(m.id,"需开启归档和阶段总结");
    else if(m.children?.every(id=>reasons.has(id)))reasons.set(m.id,"组内没有启用的正文");
  }
  return reasons;
}
function writeB(m,data){
  const patch={...bChanges[m.id],...data};
  for(const field of ["text","before_tool"])if(patch[field]===m[field])delete patch[field];
  if(patch.enabled)delete patch.enabled;
  if(Object.keys(patch).length)bChanges[m.id]=patch;
  else delete bChanges[m.id];
  draft.b_edits=JSON.stringify(bChanges);
  guideStatus();
  changed();
}
function bBubbles(target,text){
  let speech;
  for(const line of text.split("\n")){
    const match=line.match(/^\s*\|([^|]+)\|(.*)$/);
    if(!match&&speech){speech.textContent+="\n"+line;continue;}
    if(!line.trim())continue;
    const who=match?match[1].trim():"引导", mine=who==="夏目安安";
    const block=el("div","",mine?"bubble mine":"bubble");
    const avatar=el("span",mine?"安":who==="小猫之神"?"喵":who.slice(0,1),"avatar");
    avatar.title=who;avatar.setAttribute("aria-label",who);
    speech=el("div",match?match[2]:line,"speech");
    block.append(avatar,speech);target.append(block);
  }
}
function habitGapText(){
  const n=draft.say_interval_ms;
  return Number.isInteger(n)&&n>=500&&n<=60000?"最短间隔 "+n+" ms":"检查发送间隔";
}
function guideStatus(){
  const m=server.modules.find(x=>x.id===habitId);
  $("#openHabit").disabled=bBroken||!m;
  $("#habitStatus").textContent=bBroken||!m?"请重新载入引导模块":!draft.b_modules?"B 正使用整段引导":
    !bOn(m)?"B 模块已关闭，仍可连续发送":"B 分模块 · "+(draft.intermediate_reply?"自然分条，等工具时可先接话":"仅引导最终回复分条");
  const media=server.modules.find(x=>x.id===mediaId);
  $("#openMedia").disabled=bBroken||!media;
  $("#mediaStatus").textContent=bBroken||!media?"请重新载入引导模块":!draft.b_modules?"B 正使用整段引导":
    !bOn(media)?"已关闭感受记录，仍保留附件描述":"B 分模块 · 按图像和音视频片段分别记录所见所闻与感受";
}
function openModule(id){
  bId=id;bView="edit";habitField="text";$("#bSearch").value="";
  editGuide("B");tab("guides");
  const target=draft.b_modules?$("#bList [data-id='"+id+"'] button"):$("#byModule");
  target.scrollIntoView({block:"nearest"});target.focus({preventScroll:true});
  if(!draft.b_modules)toast("选择「分模块」即可编辑。整段引导会保留。");
}
$("#openHabit").onclick=()=>openModule(habitId);
$("#openMedia").onclick=()=>openModule(mediaId);
$("#habitGap").onclick=()=>{
  tab("engine");
  const target=draft.structured?$("#sayGap"):$("#structured");
  target.scrollIntoView({block:"center"});target.focus({preventScroll:true});
};
function habitExample(chat,reason){
  const tool=habitField==="before_tool";
  const bubble=(text,mine=false)=>bBubbles(chat,(mine?"|夏目安安|":"|群友|")+text);
  const tag=(name,text)=>{
    const mark=el("div",text,"habitTag");
    mark.prepend(icon(name));chat.append(mark);
  };
  if(reason)tag("note",reason+" · 仅展示开启后的示例");
  bubble(tool?"安安，今晚维护到几点啊？":"我刚刚十连出了三个金");
  if(tool){
    if(draft.intermediate_reply)bubble("等下，吾辈翻下公告",true);
    tag("search",draft.intermediate_reply?"同时查询公告 · 等待结果":"静默查询公告 · 等待结果");
  }
  const lines=tool?["九点","补偿倒是比上回多了点"]:["？","你再说一遍？","滚出去"];
  lines.forEach((text,i)=>{
    if(i)tag("timer",habitGapText());
    bubble(text,true);
  });
}
function clipNotes(card,summary,reaction){
  if(summary)card.append(el("p",summary));
  if(!reaction)return;
  const note=el("p","","clip-reaction");
  note.append(el("b","安安当时的感受"),el("span",reaction));
  card.append(note);
}
function mediaExample(chat,reason){
  const [name,question,reply,fact,reaction]={
    image:["图像 1","看我新拍的猫！","等下，窗户上那两只耳朵是谁的？","橘猫趴在窗台上，玻璃里还映着一对黑色猫耳。","第一眼只顾着看橘猫，发现那对耳朵时有点惊喜。"],
    video:["媒体 1 · 视频","这段你看完没","它是不是把自己吓到了啊。","猫跳上桌时踩到琴键，响了一声，随后停住不动。","它愣住的那一下比琴声好笑多了。"],
    audio:["媒体 1 · 音频","听听最后那几秒","刚想说雨停了，结果又来一下。","雨声渐弱，静了两秒，最后响起一声闷雷。","最后那声雷吓了吾辈一跳。"],
  }[mediaSample];
  if(reason)chat.append(el("div",reason+" · 以下为开启后的示例","habitTag"));
  bBubbles(chat,"|群友|"+question+"\n|夏目安安|"+reply);
  const card=el("article","","clip-card media-example");
  card.append(el("b",name+" · 工具摘要"));
  clipNotes(card,fact,reaction);
  card.append(el("small","没有特别感受时只记描述。原件回放结束后，感受随当轮工具摘要保留。"));
  chat.append(card);
}
function bCatalogue(){
  const list=$("#bList"),pos=list.scrollTop, q=$("#bSearch").value.trim().toLowerCase();
  const reasons=bConditions();
  let group;
  list.replaceChildren();
  for(const [i,m] of server.modules.entries()){
    if(q&&!(m.group+m.title+bDialogue(m,true)+(m.before_tool?"分条 工具前接话 流式 气泡":m.id===mediaId?"音频 视频 图片 媒体摘要 视听":"")).toLowerCase().includes(q))continue;
    if(group!==m.group){
      group=m.group;
      list.append(el("h4",group));
    }
    const row=el("div","","bItem"), select=el("button"), toggle=el("input");
    row.dataset.id=m.id;
    select.append(el("span",String(i+1).padStart(2,"0")),el("span",m.title));
    select.setAttribute("aria-pressed",String(m.id===bId&&bView!=="full"));
    select.onclick=()=>{
      if(m.id!==bId){habitField="text";if(bView==="demo")bView="edit";}
      bId=m.id;if(bView==="full")bView="edit";drawB();
    };
    toggle.type="checkbox";toggle.checked=bOn(m);toggle.setAttribute("role","switch");
    toggle.setAttribute("aria-label","启用"+m.title);
    toggle.onchange=()=>{
      writeB(m,{enabled:toggle.checked});
      drawB(false);
      $("#bList [data-id='"+m.id+"'] input")?.focus({preventScroll:true});
    };
    row.classList.toggle("bSkip",reasons.has(m.id));
    row.title=reasons.get(m.id)||server.slots[m.slot];
    row.append(select,toggle);list.append(row);
  }
  if(!list.children.length)list.append(el("p","没有找到匹配的模块。","empty"));
  list.scrollTop=pos;
}
function bSummary(){
  const active=server.modules.filter(m=>bOn(m));
  $("#bTotal").textContent=draft.b_modules?
    "启用 "+active.length+" / "+server.modules.length+" · "+active.reduce((n,m)=>n+bDialogue(m).length,0).toLocaleString()+" 字":
    "使用原有整段引导，分模块草稿保留";
  for(const row of all("#bList .bItem")){
    const patch=bChanges[row.dataset.id];
    row.classList.toggle("bCustom",patch?.text!==undefined||patch?.before_tool!==undefined);
  }
  const m=server.modules.find(x=>x.id===bId);
  $("#bReset").disabled=bChanges[m.id]?.[bField(m)]===undefined;
  $("#bCount").textContent=bView==="full"?"模拟群聊":bView==="demo"?"仅示例":bSource(m,bField(m)).length+" / 8000";
}
function drawB(reset=true){
  const m=server.modules.find(x=>x.id===bId),full=bView==="full",editing=bView==="edit";
  bCatalogue();bSummary();
  const demo=bView==="demo",hasScenes=!!m.before_tool&&!full;
  const media=m.id===mediaId&&!full;
  $("#bDemo").hidden=!hasScenes&&!media;
  $("#bDemo").textContent=media?"摘要示例":"分条示例";
  $("#mediaBar").hidden=!media||!demo;
  for(const btn of all("#mediaBar button"))btn.setAttribute("aria-pressed",String(btn.dataset.sample===mediaSample));
  $("#habitBar").hidden=!hasScenes;
  $("#habitChat").setAttribute("aria-pressed",String(habitField==="text"));
  $("#habitTool").setAttribute("aria-pressed",String(habitField==="before_tool"));
  $("#habitGap").replaceChildren(icon("timer"),habitGapText());
  for(const [id,mode] of [["bEdit","edit"],["bRead","read"],["bDemo","demo"],["bFull","full"]]){
    $("#"+id).setAttribute("aria-pressed",String(bView===mode));
  }
  const reasons=bConditions(),chat=$("#bChat"),input=$("#bText");
  $("#bName").textContent=full?"完整引导":m.title;
  const condition=({group:"仅群聊",examples:"有人设示例时",structured:"结构化回复",summary:"启用小总结时",chapter:"启用阶段总结时"})[m.need];
  $("#bHint").textContent=full?"含人设示例的群聊，实际内容以组装预览为准":[server.slots[m.slot],condition,reasons.get(m.id)].filter(Boolean).join(" · ");
  const quiet=hasScenes&&habitField==="before_tool"&&!draft.intermediate_reply;
  if(quiet)$("#bHint").textContent+=" · 工具前接话已关闭";
  $("#bReset").hidden=full||demo;
  $("#bNote").textContent=full?"只显示生效的对白，资料用位置标记代替":editing?"用 |角色名| 开始一段对白。关闭后保留文字。":reasons.get(m.id)?"此段不会注入，仍可预览":"此段将按条件注入";
  if(quiet)$("#bNote").textContent="工具前对白保留，等待结果时不发言。";
  if(media&&!reasons.get(m.id))$("#bNote").textContent="感受随工具摘要保存，不写入原件索引。";
  if(demo)$("#bNote").textContent="固定示例，不调用模型或发送 QQ 消息。";
  input.hidden=!editing;chat.hidden=editing;
  if(editing){
    const text=bSource(m,bField(m));
    input.setAttribute("aria-label",hasScenes?(habitField==="text"?"日常分条对白":"工具前接话对白"):"当前模块对白");
    if(input.value!==text)input.value=text;
    if(reset)input.scrollTop=0;
    return;
  }
  const pos=chat.scrollTop;
  chat.replaceChildren();
  if(full){
    const markers={opening:"当前人设",persona:"人设示例",examples:"常驻背景",world:"历史归档",rules:"真实对话与工具回放",tail:"同步本轮信息"};
    for(const slot of Object.keys(markers)){
      for(const part of server.modules.filter(v=>v.slot===slot&&!reasons.has(v.id))){
        const label=el("button",part.title+"  ↗","link bJump");
        label.onclick=()=>{bId=part.id;bView="edit";$("#bSearch").value="";drawB();$("#bList [data-id='"+bId+"']")?.scrollIntoView({block:"nearest"});};
        chat.append(label);bBubbles(chat,bDialogue(part));
      }
      chat.append(el("div",markers[slot],"split"));
    }
  }else if(demo&&media)mediaExample(chat,reasons.get(m.id));
  else if(demo)habitExample(chat,reasons.get(m.id));
  else bBubbles(chat,bSource(m,bField(m)));
  chat.scrollTop=reset?0:pos;
}
function showB(){
  guideStatus();
  const isB=guide==="B", modular=isB&&draft.b_modules&&!bBroken;
  $("#bMode").hidden=!isB;$("#bPanel").hidden=!modular;
  $(".editors").hidden=modular;
  $("#byModule").setAttribute("aria-pressed",String(draft.b_modules));
  $("#byText").setAttribute("aria-pressed",String(!draft.b_modules));
  if(!isB)return;
  if(bBroken){
    $("#bTotal").textContent="模块记录损坏，需修复插件配置 b_edits。";
    $("#byModule").disabled=true;return;
  }
  $("#byModule").disabled=false;
  if(modular)drawB();else bSummary();
}
$("#byModule").onclick=()=>{draft.b_modules=true;changed();showB();};
$("#byText").onclick=()=>{draft.b_modules=false;changed();showB();};
$("#bText").oninput=e=>{
  const m=server.modules.find(m=>m.id===bId);
  writeB(m,{[bField(m)]:e.target.value});bSummary();
};
$("#bSearch").oninput=bCatalogue;
$("#bReset").onclick=async()=>{
  const m=server.modules.find(v=>v.id===bId);
  const field=bField(m);
  const title=m.before_tool?(field==="text"?"日常分条":"工具前接话"):m.title;
  if(await confirmAction("恢复「"+title+"」的默认对白？","保留本段开关和其他草稿。保存后生效。")){
    writeB(m,{[field]:m[field]});drawB();
  }
};
$("#bDemo").onclick=()=>{bView="demo";drawB();};
for(const btn of all("#mediaBar button"))btn.onclick=()=>{mediaSample=btn.dataset.sample;drawB();};
$("#habitChat").onclick=()=>{habitField="text";drawB();};
$("#habitTool").onclick=()=>{habitField="before_tool";drawB();};
$("#bEdit").onclick=()=>{bView="edit";drawB();};
$("#bRead").onclick=()=>{bView="read";drawB();};
$("#bFull").onclick=()=>{bView="full";drawB();};
$("#bSim").onclick=()=>{$("#testMode").value="B";tab("preview");simulate();};
function editGuide(name){
  guide=name;showB();
  $("#editing").textContent=guide+" · 引导词";
  all(".card").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.guide===guide)));
  $("#script").value=draft[guideKey()];
  $("#script").scrollTop=0;
  $("#chat").scrollTop=0;
  chat();
  $("#testMode").value=guide;
  invalidate();
}
$("#script").oninput=e=>{ draft[guideKey()]=e.target.value;chat();changed(); };
$("#reset").onclick=async()=>{
  if(await confirmAction("恢复方案 "+guide+" 的默认引导？","只替换这一份草稿。保存后才会对聊天生效。")){
    draft[guideKey()]=server.defaults[guideKey()];
    editGuide(guide);
    changed();
  }
};
all(".card").forEach(b=>b.onclick=()=>editGuide(b.dataset.guide));
const compact=matchMedia("(max-width: 980px)");
function menu(open){
  $("aside").classList.toggle("open",open);
  $("#menu").setAttribute("aria-expanded",String(open));
  if(open)$("nav [aria-current]").focus();
}
$("#menu").onclick=()=>menu($("#menu").getAttribute("aria-expanded")!=="true");
compact.addEventListener("change",()=>menu(false));
document.addEventListener("keydown",e=>{
  if(e.key==="Escape"&&$("aside").classList.contains("open")){
    menu(false);
    $("#menu").focus();
  }
});
document.addEventListener("pointerdown",e=>{
  if(!e.target.closest("aside,#menu")&&compact.matches)menu(false);
});
document.addEventListener("focusin",e=>{
  if(!e.target.closest("aside,#menu")&&compact.matches)menu(false);
});
const looks=all("button[data-look]");
looks.forEach(b=>b.onclick=()=>{
  document.body.dataset.look=b.dataset.look;
  looks.forEach(n=>n.setAttribute("aria-pressed",String(n===b)));
});
$("#live").onclick=()=>tab("engine");
let watchId=0,subscription="",retryTimer,retryDelay=1000,online=false,queued=false,initialTimer;
const watching=()=>!$("#inspector").hidden&&!document.hidden;
const unsubscribe=id=>{if(id)bridge.unsubscribeSSE(id).catch(()=>{});};
function liveStatus(text,live=false){
  const badge=$("#liveChat");
  badge.classList.toggle("connected",live);
  if(badge.textContent!==text)badge.textContent=badge.title=text;
}
function stopWatch(){
  watchId++;
  clearTimeout(retryTimer);
  clearTimeout(initialTimer);
  unsubscribe(subscription);
  subscription="";
  online=false;
}
async function watchUpdates(){
  if(!watching())return;
  const id=++watchId;
  if(!bridge?.subscribeSSE){
    loadTraces();
    return;
  }
  const disconnected=()=>{
    if(id!==watchId)return;
    stopWatch();
    liveStatus("连接中断，正在重连");
    if(!$("#chatFeed").children.length&&retryDelay===1000)loadTraces();
    if(watching())retryTimer=setTimeout(watchUpdates,retryDelay);
    retryDelay=Math.min(30000,retryDelay*2);
  };
  try{
    const key=await bridge.subscribeSSE("events",{
      onMessage({raw}){
        if(id!==watchId||!watching()||(raw!=="ready"&&raw!=="changed"))return;
        clearTimeout(initialTimer);
        online=true;
        retryDelay=1000;
        // The stream sends one ready event and then only database changes.
        loadTraces();
      },
      onClose:disconnected,onError:disconnected
    });
    if(id===watchId)subscription=key;
    else unsubscribe(key);
  }catch{disconnected();}
}
function updateWatch(){
  stopWatch();
  if(!watching())return;
  retryDelay=1000;
  liveStatus("正在连接");
  // A buffering proxy must not leave the very first screen blank.
  if(bridge?.subscribeSSE&&!$("#chatFeed").children.length){
    initialTimer=setTimeout(()=>{if(!online)loadTraces();},4000);
  }
  watchUpdates();
}
document.addEventListener("visibilitychange",updateWatch);
window.addEventListener("pagehide",stopWatch);
window.addEventListener("pageshow",e=>{if(e.persisted)updateWatch();});
function tab(id){
  const settings=!["guides","preview","inspector"].includes(id);
  document.body.classList.toggle("settings",settings);
  for(const b of all(".lens-links [data-go]")){
    if(b.dataset.go===(settings?"engine":id))b.setAttribute("aria-current","page");
    else b.removeAttribute("aria-current");
  }
  all("[data-tab]").forEach(b=>{
    if(b.dataset.tab===id)b.setAttribute("aria-current","page");
    else b.removeAttribute("aria-current");
  });
  if(id!=="inspector"&&!$("#inspector").hidden){
    resetChat();
    rooms=[];
    drawRooms();
  }
  all("#ready>section").forEach(s=>s.hidden=s.id!==id);
  document.body.classList.toggle("inspecting",id==="inspector");
  menu(false);
  $("#ready").scrollTop=0;
  ($("#"+id+" h1")||$("#"+id)).focus({preventScroll:true});
  updateWatch();
}
all("[data-tab]").forEach(b=>b.onclick=()=>tab(b.dataset.tab));
$("#goPreview").onclick=()=>{tab("preview");simulate();};

function removeButton(label,action){
  const b=el("button","","remove");
  b.setAttribute("aria-label",label);
  b.title=label;
  b.append(icon("trash"));
  b.onclick=action;
  return b;
}
function field(label,value,options){
  const node=el(options?"select":"input");
  if(options)for(const [val,desc] of Object.entries(options))node.add(new Option(desc,val));
  else node.placeholder=label;
  node.setAttribute("aria-label",label);
  node.value=value;
  return node;
}
function parseLine(line,topic){
  if(topic){
    const [spec,name,keys,...body]=line.split("|").map(x=>x.trim());
    const [kind,parameters,...invalid]=spec.split("@");
    if(invalid.length || (parameters!==undefined && !/^\d{1,3},\d{1,2},\d{1,2}$/.test(parameters)))return null;
    if(!["规则","提醒","背景"].includes(kind)||!body.length)return null;
    return [kind,name,keys,body.join("|"),...(parameters||"0,1,0").split(",")];
  }
  const m=line.trim().match(/^(群|私)[:：](\d*)\s*=\s*(A|B|A 友人引导|B 猫神引导|友人引导|猫神引导|关闭)$/i);
  if(!m)return null;
  return [m[1],m[2],m[3]==="关闭"?"关闭":/^(a|友)/i.test(m[3])?"A":"B"];
}
const groupFields={
  group_backgrounds:["群号","背景"],
  member_profiles:["群号","QQ 号","群内公开资料"],
  group_states:["群号","状态名","关键词","当前状态"]
};
function groupRows(key,focus){
  const labels=groupFields[key], lines=draft[key].split(/\r?\n/), list=$("#"+key+"-list");
  list.replaceChildren();
  lines.forEach((line,i)=>{
    if(!line.trim()||line.trim().startsWith("#"))return;
    const parts=line.split("|"), last=labels.length-1;
    const row=el("div","","group-item");
    const fields=labels.map((label,j)=>{
      const value=j===last?parts.slice(j).join("|"):(parts[j]||"");
      const wrap=el("label",label), input=field(label,value);
      const number=label.endsWith("号");
      if(number){input.inputMode="numeric";input.maxLength=20;}
      input.oninput=()=>{
        if(number)input.value=input.value.replace(/\D/g,"");
        else if(j!==last)input.value=input.value.replaceAll("|","｜");
        lines[i]=fields.map(f=>f.value).join("|");
        $("#"+key).value=draft[key]=lines.join("\n");
        changed();
      };
      wrap.append(input);row.append(wrap);
      return input;
    });
    row.append(removeButton("删除这条资料",()=>{
      lines.splice(i,1);
      $("#"+key).value=draft[key]=lines.join("\n");
      groupRows(key);changed();
    }));
    list.append(row);
  });
  if(focus)list.lastElementChild?.querySelector("input")?.focus();
}
all("[data-add]").forEach(button=>button.onclick=()=>{
  const key=button.dataset.add;
  appendRow(key,key==="group_states"?"||*|":"|".repeat(groupFields[key].length-1));
});
$("#previewGroup").onclick=()=>{
  const first=all(".group-item label:first-child input").find(el=>/^[1-9]\d*$/.test(el.value));
  if(first&&!$("#testGroup").value)$("#testGroup").value=first.value;
  tab("preview");simulate();
};
$("#previewClean").onclick=()=>{tab("preview");simulate();};
function rows(key,focus=false){
  if(groupFields[key])return groupRows(key,focus);
  const topic=key==="entries", container=$("#"+key+"-list");
  const lines=draft[key].split(/\r?\n/);
  container.replaceChildren();
  let invalid=false;
  lines.forEach((line,i)=>{
    if(!line.trim()||(topic&&line.trim().startsWith("#")))return;
    const vals=parseLine(line,topic);
    if(!vals){invalid=true;return;}
    const row=el("div","",topic?"entry":"route");
    const fields=topic?[
      field("类型",vals[0],{背景:"背景",规则:"规则",提醒:"提醒"}),
      field("条目名称",vals[1]),field("关键词",vals[2]),field("注入内容",vals[3])
    ]:[
      field("对象",vals[0],{群:"群聊",私:"私聊"}),field("QQ 号码",vals[1]),
      field("指定方案",vals[2],{A:"A 友人引导",B:"B 猫神引导",关闭:"关闭"})
    ];
    if(!topic)fields[1].inputMode="numeric";
    const advanced=el("details","","advanced");
    const options=el("div","","placement");
    if(topic){
      advanced.append(el("summary","注入位置"),options);
      ["优先级","持续轮数","注入深度"].forEach((label,index)=>{
        const wrapper=el("label",label);
        const input=field(label,vals[index+4]);
        input.type="number";input.min=index===1?1:0;input.max=index===0?999:32;
        fields.push(input);
        wrapper.append(input);options.append(wrapper);
      });
      if(vals.slice(4).join(",")!=="0,1,0")advanced.open=true;
    }
    function sync(){
      draft[key]=lines.join("\n");
      $("#"+key).value=draft[key];
      changed();
    }
    fields.forEach((node,index)=>{
      node.oninput=()=>{
        if(!topic&&index===1)node.value=node.value.replace(/\D/g,"").slice(0,20);
        if(topic&&index<3)node.value=node.value.replaceAll("|","｜");
        const v=fields.map(x=>x.value);
        const params=v.slice(4).join(",");
        if(topic&&params!=="0,1,0")v[0]+="@"+params;
        lines[i]=topic?v.slice(0,4).join("|"):v[0]+":"+v[1]+"="+v[2];
        sync();
      };
    });
    row.append(...fields.slice(0,4),removeButton(topic?"删除条目":"删除规则",()=>{
      lines.splice(i,1);
      sync();rows(key);
    }));
    if(topic)row.append(advanced);
    container.append(row);
  });
  if(focus)container.lastElementChild?.querySelector("input")?.focus();
  if(invalid)container.append(el("p","有无法识别的行，请展开下方原文修正。"));
  if(!container.children.length)container.append(el("div",topic?"尚无话题条目。添加条目后可在组装预览中测试关键词。":"没有单独指定的会话，默认使用全局方案。","empty"));
}
function appendRow(key,text){
  draft[key]=[draft[key].trimEnd(),text].filter(Boolean).join("\n");
  $("#"+key).value=draft[key];
  rows(key,true);changed();
}
$("#addTopic").onclick=()=>appendRow("entries","背景|||");
$("#addRoute").onclick=()=>appendRow("routes","群:=A");
for(const choice of all("[data-level]"))choice.onclick=()=>{
  $("#historyClean").value=choice.dataset.level;
  $("#historyClean").dispatchEvent(new Event("input"));
};
all("[data-key]").forEach(node=>{
  const k=node.dataset.key;
  node.oninput=()=>{
    draft[k]=k==="force_reply"?node.value==="true":node.type==="checkbox"?node.checked:node.type==="number"?Number(node.value):node.value;
    if(k==="structured")$("#toolOptions").hidden=!draft.structured;
    if(k==="mode")updateMode();
    if(["structured","summaries","archive","chapters","intermediate_reply","say_interval_ms"].includes(k))showB();
    if(k==="archive")archiveHelp();
    if(["entries","routes"].includes(k)||groupFields[k])rows(k);
    changed();
  };
});

function addTurn(question="",reply=""){
  if($("#turns").childElementCount>=32){toast("最多添加 32 轮历史");return;}
  const pair=el("div","","turn");
  const bar=el("div","","row");
  bar.append("历史对话",removeButton("删除这轮对话",()=>{pair.remove();invalidate();}));
  pair.append(bar);
  for(const [name,v] of [["小雨的发言",question],["安安的回复",reply]]){
    const input=el("textarea");
    input.value=v;
    input.maxLength=2000;
    input.placeholder=name;
    input.setAttribute("aria-label",name);
    const label=el("label",name);
    label.append(input);
    pair.append(label);
  }
  $("#turns").append(pair);invalidate();
}
$("#addTurn").onclick=()=>addTurn();
$("#preview").addEventListener("input",invalidate);
function detail(title,text,open=false){
  const d=el("details");
  d.open=open;
  d.append(el("summary",title),el("pre",text));
  $("#results").append(d);
}
function pretty(text){
  try{return JSON.stringify(JSON.parse(text),null,2);}catch{return text;}
}
async function simulate(){
  const id=++previewId;
  const mode=$("#testMode").value;
  const messages=[...all("#turns textarea").map(n=>n.value),$("#latest").value];
  notice();
  $("#run").disabled=true;
  const out=$("#results");
  out.replaceChildren(el("p","正在组装…"));
  try{
    const r=await bridge.apiPost("preview",{mode,values:draft,messages,group_id:$("#testGroup").value.trim(),sender_id:$("#testSender").value.trim(),output:$("#sample").value,memory:$("#memory").value,repeat:$("#repeat").checked,demo:$("#demoHistory").checked});
    if(id!==previewId)return;
    const heading=el("h3",mode+" · 组装结果");
    heading.prepend(icon("layers"));
    out.replaceChildren(heading);
    const chips=el("div","","chips");
    for(const s of ["原文 "+r.stats.recent+" 轮","归档 "+r.stats.archived+" 轮","注入 "+r.stats.active+" 条",r.structured?"结构化回复":"普通回复"])chips.append(el("span",s));
    out.append(chips,el("p",r.active.length?"命中条目 · "+r.active.join("、"):"本轮未命中话题条目。"));
    if($("#testGroup").value)out.append(el("p","群背景 "+(r.stats.group_background?"已注入":"未填写")+" · 群友 "+r.stats.member_profiles+" 人 · 生效状态 "+r.stats.group_states+" 条"));
    detail("QQ 显示",r.text||"（空）",true);
    detail("模型历史回放 · "+r.stats.history_clean,JSON.stringify(r.replay,null,2),true);
    if(r.stats.message_habits)chips.append(el("span",r.stats.message_habits==="mixed"?"分条发言 · 可在工具前接话":"分条发言 · 仅最终回复"));
    if(r.stats.media_guide)chips.append(el("span","媒体引导 · 描述与感受分开记录"));
    if(r.stats.b_skipped){
      const omitted=server.modules.filter(m=>r.stats.b_skipped[m.id]);
      out.append(el("p","猫神引导 · 实际组装 "+(server.modules.length-omitted.length)+" / "+server.modules.length+" 段"));
      if(omitted.length)detail("本次跳过的引导模块",omitted.map(m=>m.title+" · "+r.stats.b_skipped[m.id]).join("\n"));
    }
    out.append(budgetReport(r.stats),chart(r.sizes));
    out.append(el("p","临时资料 "+r.stats.temporary+" 条 · 去重 "+r.stats.duplicates+" 条 · 清洗历史 "+r.stats.cleaned+" 轮"));
    if(r.context_schema)detail("上下文工具 · context",JSON.stringify(r.context_schema,null,2));
    if(r.schema)detail("回复工具 · say · "+r.choice,JSON.stringify(r.schema,null,2));
    if(r.summary)detail("提取的小总结",r.summary);
    for(const [i,m] of r.messages.entries()){
      if(m.tool_calls?.length){
        for(const {function:fn} of m.tool_calls)detail(fn.name==="context"?"读取上下文 · "+parsePart(fn.arguments).query:"历史回复 · "+fn.name,pretty(fn.arguments));
        continue;
      }
      if(m.role==="tool"){
        const label=m.name==="context"?(m.tool_call_id==="call_sync_final"?"末尾同步":"初始设定"):m.name==="soliumbra_say"||m.name==="say"&&!m.tool_call_id?.startsWith("call_hist_")?"消息记录":"下一条用户消息";
        detail(label+" · "+m.name,pretty(m.content),i===r.messages.length-1);
        continue;
      }
      const title=typeof m.content==="string"&&m.content.startsWith('{"depth_injections"')?"深度注入":m.role==="system"?"系统指令与开场":m.role==="assistant"?"安安的回复":m.content===CONTEXT_START?"预设开场":i===r.messages.length-1?"当前消息与末尾注入":"用户发言";
      const parts=Array.isArray(m.content)?m.content.map(p=>p.text):[m.content];
      const next=r.messages[i+1]?.tool_calls?.[0]?.id;
      const guideTitle=m.role==="assistant"&&({call_init_context_00:"开场引导",call_sync_final:"末尾引导"})[next];
      detail(guideTitle||title,parts.map(pretty).join("\n\n"),i===r.messages.length-1);
    }
  }catch(e){
    if(id===previewId)out.replaceChildren(el("p",e.message||"预览失败，请稍后重试。"));
  }finally{if(id===previewId)$("#run").disabled=false;}
}
$("#run").onclick=simulate;
function chart(values){
  const node=el("div","","distribution");
  const entries=Object.entries(values).filter(([,n])=>n>0).sort((a,b)=>b[1]-a[1]);
  const total=entries.reduce((n,x)=>n+x[1],0);
  node.append(el("h3","上下文构成"),el("p","各段按文本字符数估算，不含媒体字节与签名。"));
  const band=el("div","","band");
  node.append(band);
  entries.forEach(([label,count],i)=>{
    const part=el("div"),row=el("div","","slice");
    const color=["#da608b","#9381db","#4ea693","#d69c50","#6d9dcc","#dd7769","#88a859","#96776c","#868796"][i%9];
    const percent=(100*count/total).toFixed(1)+"%";
    part.style.background=color;
    part.style.width=percent;
    part.title=label+" "+percent;
    band.append(part);
    const dot=el("i");
    dot.style.background=color;
    row.append(dot,el("span",label),el("strong",count.toLocaleString()+" 字符"),el("span",percent));
    node.append(row);
  });
  return node;
}
const feed=new Map();
let selectedRoom="",rooms=[];
let revision=0,older=false,activeChat=[],selectedId=null,readId=0,traceId=0,detailId=null,detailState=null;
const scroller=$("#chatScroll"),drawer=$("#turnDialog");
function closeDetail(){
  readId++;
  selectedId=detailId=detailState=null;
  if(drawer.open)drawer.close();
  for(const selector of ["#turnStats","#detailView","#report"])$(selector).replaceChildren();
}
$("#closeTurn").onclick=closeDetail;
drawer.oncancel=closeDetail;
drawer.onclick=e=>{if(e.target===drawer)closeDetail();};
function resetChat(){
  resetLens();
  queued=false;
  closeDetail();feed.clear();revision=0;older=false;activeChat=[];traceId++;
  $("#chatFeed").replaceChildren();$("#older").hidden=$("#jump").hidden=true;
  $("#refreshTraces").disabled=$("#older").disabled=false;
  liveStatus("正在同步");
}
function roomInfo(r,bots){
  const [kind,bot,target]=r.id.split(":");
  const legacy=kind==="legacy",type=legacy?"旧会话":kind==="group"?"群聊":"私聊";
  const number=legacy?bot.slice(0,8):target;
  const title=r.name||number;
  const separate=!legacy&&bots.size>1;
  const label=type+" · "+title+(r.name&&title!==number?" ("+number+")":"")+(separate?" · 机器人 "+bot:"");
  return {kind,type,number,title,label,bot:separate?bot:""};
}
function drawRooms(){
  const list=$("#roomList"),query=$("#roomSearch").value.trim().toLowerCase();
  const bots=new Set(rooms.filter(r=>!r.id.startsWith("legacy:")).map(r=>r.id.split(":")[1]));
  const picked=rooms.find(r=>r.id===selectedRoom);
  roomHead(picked,bots);
  $("#roomCount").textContent=rooms.length;
  list.replaceChildren();
  for(const r of rooms){
    const info=roomInfo(r,bots);
    if(!info.label.toLowerCase().includes(query)||roomKind&&info.kind!==roomKind)continue;
    const item=el("button","","room-item");
    item.title=info.label;
    item.setAttribute("aria-label",info.label);
    if(r===picked)item.setAttribute("aria-current","true");
    const copy=el("span","","room-copy"),sub=el("span","","room-sub");
    sub.append(el("span",info.bot?"机器人 "+info.bot:info.number===info.title?info.type:info.number));
    sub.append(r.active?el("strong","回复中"):el("span",r.turns+" 轮"));
    const name=el("span","","room-name");
    name.append(el("b",info.title));
    if(r.at){
      const sameDay=dateText(r.at)===dateText(Date.now()/1000);
      name.append(el("time",sameDay?clockText(r.at).slice(0,5):new Date(r.at*1000).toLocaleDateString("zh-CN",{month:"numeric",day:"numeric"})));
    }
    copy.append(name,sub);
    item.append(avatar(info.number,info.title,info.kind),copy);
    item.onclick=()=>{hideRooms();chooseRoom(r.id);};
    list.append(item);
  }
  if(!list.children.length)list.append(el("div",rooms.length?"没有匹配的会话":"暂无会话","empty"));
}
function chooseRoom(room){
  if(selectedRoom===room)return;
  resetChat();
  selectedRoom=room;
  drawRooms();
  loadTraces();
}
$("#roomSearch").oninput=drawRooms;
function scrollLatest(){
  scroller.scrollTop=scroller.scrollHeight;
  $("#jump").hidden=true;
}
function nearBottom(){return scroller.scrollHeight-scroller.scrollTop-scroller.clientHeight<60;}
$("#jump").onclick=scrollLatest;
scroller.onscroll=()=>{$("#jump").hidden=nearBottom();};
function dateText(at){
  return new Date(at*1000).toLocaleDateString("zh-CN",{month:"long",day:"numeric",year:"numeric"});
}
function eventClock(at,origin){
  if(!origin||dateText(at)===dateText(origin))return clockText(at);
  const next=new Date(origin*1000);
  next.setDate(next.getDate()+1);
  const day=dateText(at)===dateText(next.getTime()/1000)?"次日":dateText(at);
  return day+" "+clockText(at);
}
function elapsed(ms){
  if(ms<1000)return Math.round(ms)+" 毫秒";
  const sec=Math.round(ms/1000);
  return sec<60?sec+" 秒":Math.floor(sec/60)+" 分"+(sec%60?" "+sec%60+" 秒":"");
}
function messageStamp(row){
  if(row.sent_at)return clockText(row.sent_at);
  if(row.received_at)return "收到 "+clockText(row.received_at);
  if(row.processing_at||row.steer||!row.at)return "发言时间未知";
  return "旧记录 · 请求返回 "+clockText(row.at);
}
function processingDelay(row){
  const delay=row.processing_at-row.received_at;
  return delay>=2?"处理前等待 "+elapsed(delay*1000):"";
}
function timingStrip(row){
  const strip=el("div","","timing-strip");
  for(const [key,label] of [["sent_at","QQ 发言"],["received_at","收到"],["processing_at","酒馆开始处理"]]){
    if(!row[key])continue;
    const item=el("span",label+" ");
    item.append(el("b",eventClock(row[key],row.sent_at||row.received_at)));
    item.title=dateText(row[key])+" · 浏览器本地时间";
    strip.append(item);
  }
  if(!row.sent_at&&!row.received_at)strip.prepend(el("span","未记录原消息时间"));
  if(processingDelay(row))strip.append(el("span",processingDelay(row),"wait-time"));
  return strip;
}
function authorLabel(row){
  const name=row.sender|| (row.steer?"发言人未确认":"用户");
  return (row.steer?"补充发言 · ":"")+name+(row.sender_id?" #"+row.sender_id:"");
}
function inputContent(host,row,gallery=null){
  for(const quote of row.quotes||[]){
    const card=el("blockquote","","quoted-message");
    card.append(el("b",quote.name?"引用 · "+quote.name:"引用消息"),el("div",quote.text));
    host.append(card);
  }
  const question=displayQuestion(row);
  if(question){
    const body=el("div","","user-copy");
    const bot="@夏目安安";
    if(question.startsWith(bot)){
      body.append(el("span",bot,"bot-mention"),question.slice(bot.length));
    }else body.textContent=question;
    host.append(body);
  }
  if(row.images?.length)host.append(gallery?photoLinks(row.images,gallery):photoStrip(row.images));
  const hidden=(row.media||0)-(row.images?.length||0);
  if(hidden>0)host.append(el("span",hidden+" 个附件暂无预览","msg-meta"));
  if(!row.question&&!row.media&&!row.quotes?.length&&!row.images?.length)host.append(el("span","未提取到文字","msg-meta"));
}
function drawChat(disabled,prepend){
  const follow=nearBottom(),height=scroller.scrollHeight,top=scroller.scrollTop;
  const live=new Map(activeChat.map(row=>[row.turn_id,row.live_say]));
  const items=[...feed.values()].map(t=>live.get(t.turn_id)?.length?
    {...t,live_say:live.get(t.turn_id).filter(r=>r.step>t.steps)}:t).sort((a,b)=>a.seq-b.seq);
  const running=new Set(activeChat.map(t=>t.turn_id));
  items.push(...activeChat.filter(t=>!feed.has(t.turn_id)));
  // Preserve live DOM, image elements, text selection and focus across updates.
  const host=$("#chatFeed"), previous=new Map([...host.children].map(n=>[n.rowKey,n]));
  let cursor=host.firstElementChild;
  function place(key,version,make){
    const old=previous.get(key);
    const node=old?.rowVersion===version?old:make();
    node.rowKey=key;node.rowVersion=version;
    if(old&&old!==node){
      if(old===cursor)cursor=node;
      old.replaceWith(node);
    }
    if(node!==cursor)host.insertBefore(node,cursor);
    cursor=node.nextElementSibling;
    previous.delete(key);
  }
  let day="";
  for(const t of items){
    const date=t.at?dateText(t.at):"";
    if(date&&date!==day){
      place("day:"+t.turn_id,date,()=>el("div",date,"day"));day=date;
    }
    const active=running.has(t.turn_id);
    const version=t.revision?t.revision+":"+active+JSON.stringify(t.live_say||[]):JSON.stringify(t);
    place("turn:"+t.turn_id,version,()=>chatTurn(t,active));
  }
  if(!items.length)place("empty",!!disabled,()=>el("div",disabled?"记录已暂停，历史仍保留。开启记录详情并保存后可查看。":"等待安安的下一次对话…","empty"));
  previous.forEach(node=>node.remove());
  $("#older").hidden=!older;
  updateLens(items,disabled,follow);
  if(prepend)scroller.scrollTop=top+scroller.scrollHeight-height;
  else if(follow)scrollLatest();
  else scroller.scrollTop=top;
  $("#jump").hidden=nearBottom();
}
async function loadTraces(prepend=false){
  if(!watching())return;
  if($("#refreshTraces").disabled){queued=true;return;}
  const id=++traceId;
  $("#refreshTraces").disabled=$("#older").disabled=true;
  try{
    const before=prepend?Math.min(...[...feed.values()].map(t=>t.seq)):0;
    const data=await bridge.apiPost("chat",{room:selectedRoom,...(prepend?{before}:{since:revision})});
    if(id!==traceId)return;
    if(!data.disabled&&(!data.rooms||selectedRoom&&data.room!==selectedRoom))throw new Error("会话不匹配");
    const choices=data.rooms||[];
    if(data.disabled||!selectedRoom||JSON.stringify(rooms)!==JSON.stringify(choices)){
      rooms=choices;
      selectedRoom=data.room||"";
      if(selectedRoom&&!rooms.some(r=>r.id===selectedRoom)){
        chooseRoom("");
        return;
      }
      drawRooms();
    }
    const previous=feed.get(selectedId)?.revision;
    let changed=!$("#chatFeed").children.length||JSON.stringify(activeChat)!==JSON.stringify(data.active||[]);
    if(data.disabled){feed.clear();revision=0;older=false;closeDetail();changed=true;}
    activeChat=data.active||[];
    for(const t of data.turns){
      if(feed.get(t.turn_id)?.revision===t.revision)continue;
      changed=true;
      feed.set(t.turn_id,t);
    }
    if(!prepend&&revision&&data.more)queued=true;
    if(prepend||!revision)older=!!data.more;
    if(!prepend)revision=data.revision||0;
    const state=data.disabled?"已暂停":online?"实时更新中":"手动刷新";
    liveStatus(state,online&&!data.disabled);
    if(changed)drawChat(data.disabled,prepend);
    if(selectedId&&previous!==feed.get(selectedId)?.revision)readDetail(detailState.stepId||feed.get(selectedId).latest);
  }catch(e){
    if(id===traceId)liveStatus("同步失败，请刷新");
  }finally{
    if(id===traceId){
      $("#refreshTraces").disabled=$("#older").disabled=false;
      if(queued){queued=false;loadTraces();}
    }
  }
}
$("#older").onclick=()=>loadTraces(true);
$("#refreshTraces").onclick=()=>loadTraces();
function openTurn(id,row=null){
  closeDetail();
  selectedId=id;
  detailState={mode:"",step:null,stepId:row?.detail_id||null,focus:row?.step,query:"",questions:new Map()};
  $("#detailView").replaceChildren(el("p","正在读取本轮请求…"));
  drawer.showModal();
  $("#drawerBody").scrollTop=0;
  readDetail(detailState.stepId||feed.get(id).latest);
}
async function readDetail(key){
  const token=++readId,uid=selectedId;
  try{
    const d=await bridge.apiPost("detail",{id:key,room:selectedRoom});
    if(token!==readId||selectedId!==uid)return;
    const turn=groupTurns(d.requests)[0];
    if(!turn||turn.id!==uid)throw new Error("请求与对话不匹配");
    detailId=key;
    // A step also contains old context and outgoing images. Only attach the
    // current speaker's pictures to each input bubble, just like the chat.
    const feedTurn=feed.get(uid);
    const inputs=[feedTurn,...(feedTurn?.followups||[])];
    let slot=0;
    function withUploads(row){
      return {...row,images:inputs[slot++]?.images||[]};
    }
    detailState.questions=new Map(d.timeline.filter(t=>Object.hasOwn(t,"question")).map(t=>[
      t.step,{...withUploads(t),more_inputs:(t.more_inputs||[]).map(withUploads)}
    ]));
    $("#turnTitle").textContent="本轮请求 · "+turn.steps.length+" 次";
    renderDetail(d,turn,detailState);
    showTrace(turn);
    if(detailState.focus){
      const target=$("#detailView .focus-step");
      if(target)target.scrollIntoView({block:"start"});
      detailState.focus=null;
    }
  }catch(e){
    if(token!==readId)return;
    $("#detailView").replaceChildren(el("p",e.message||"请求读取失败，请重新打开。"));
    $("#report").replaceChildren();$("#turnStats").replaceChildren();
  }
}
function parsePart(v){
  if(typeof v==="string"&&/^[\s]*[\[{]/.test(v)){
    try{return JSON.parse(v);}catch{}
  }
  return v;
}
function asText(v){return typeof v==="string"?v:JSON.stringify(v,null,2);}
const CONTEXT_START="请读取 context 中的设定，并继续当前对话。";
function segments(body,images=[]){
  const rows=[];
  const labels={guide_rules:"B · 规则对白",current_time:"本轮时间",bot_mentions:"对机器人的提及",memory_briefing:"LivingMemory 记忆",recall_policy:"召回策略",plugin_context:"插件资料",guide_end:"引导结尾",live_d0_directives:"当轮提醒",director_note:"当轮指令",archived_chapters:"历史归档",activated_info:"新增背景",activated_rules:"新增规则",activated_d0:"新增提醒",deactivated_info:"失效背景",deactivated_rules:"失效规则",deactivated_d0:"失效提醒",depth_injections:"深度注入",memory_clues:"记忆中的发言人线索",live_rules:"当前规则",live_world_state:"当前背景",tool_summary_request:"本轮工具摘要要求",chapter_request:"阶段总结要求"};
  Object.assign(labels,{group_background:"群聊背景",member_profiles:"群友资料",d0_injections:"群状态变化",deactivated_d0:"失效群状态",live_group_state:"当前群状态",mentions:"提及账号",quoted_mentions:"引用中的提及",quoted_sender_ids:"引用作者账号",image_sources:"图片归属"});
  const add=(title,value)=>rows.push({title,fields:[["",asText(value)]]});
  function system(p){
    const text=p?.text??p;
    const match=typeof text==="string"&&text.match(/\n<style_examples>\n(.*?)\n<\/style_examples>$/s);
    add("系统指令",match?text.slice(0,match.index):text);
    if(match)add("人设示例 · 仅供模仿语气",parsePart(match[1]));
  }
  const sys=body.systemInstruction??body.system_instruction;
  if(sys)for(const p of sys.parts||[sys])system(p);
  let latest;
  const messages=body.contents||body.contexts||body.messages||[];
  messages.forEach((msg,i)=>{
    const contextId=msg.parts?.find(p=>p?.functionCall)?.functionCall?.id??messages[i+1]?.tool_calls?.[0]?.id;
    const guide=(msg.role==="assistant"||msg.role==="model")&&
      ({call_init_context_00:"开场引导",call_sync_final:"末尾引导"})[contextId];
    const parts=msg.parts??msg.content??[];
    const num=(i+1)+" · ";
    const extras=[];
    let card;
    function field(label,value,role){
      if(!card){
        card={title:num+role,fields:[]};
        rows.push(card);
      }
      card.fields.push([label,asText(value)]);
    }
    function payload(v){
      if(Array.isArray(v.messages)){
        for(const item of v.messages){
          if(!item||typeof item.user_input!=="string")continue;
          payload({...item,sender:item.sender||{name:"发言人未确认"}});
        }
        card=undefined;
      }
      if(v.user_input!==undefined){
        // Replayed input and a new steer can share one Gemini content.
        if(card)card=undefined;
        const notes=Array.isArray(v.notices)?v.notices:[];
        const steer=notes.some(s=>String(s).startsWith("This is a steer for the current turn"));
        const sender=steer?{name:"补充发言 · 发言人未确认"}:v.sender||{};
        const who=[sender.name,sender.id,sender.chat,v.group,v.time].filter(Boolean);
        let rawInput=asText(v.user_input);
        if(Array.isArray(v.prior_inputs)){
          const chars=Array.from(rawInput);
          let offset=0;
          for(const prior of v.prior_inputs){
            if(!Number.isInteger(prior?.chars)||prior.chars<0)break;
            const end=offset+prior.chars;
            if(chars[end]!=="\n"||chars[end+1]!=="\n")break;
            field([prior.sender?.name||"此前发言",prior.time].filter(Boolean).join(" · "),chars.slice(offset,end).join(""),"用户消息");
            for(const q of prior.quoted_messages||[])field("引用"+(q.name?" · "+q.name:""),q.text??q);
            offset=end+2;
          }
          rawInput=chars.slice(offset).join("");
        }
        let input=rawInput.replace(/\[Image (\d+)( in quoted message)?: original path [^\]\r\n]+\]/g,
          (_,n,quoted)=>"〔"+(quoted?"引用图片":"图片")+" "+n+"〕");
        const quotes=Array.isArray(v.quoted_messages)?[...v.quoted_messages]:[];
        const embedded=steer&&input.match(/\n\n<Quoted Message>\s*\(([^()\n]+)\): (.*?)\n<\/Quoted Message>\s*$/s);
        if(embedded){
          quotes.push({name:embedded[1],text:embedded[2]});
          input=input.slice(0,embedded.index);
        }
        const hasExtras=Array.isArray(parts)&&parts.some(p=>p?.inlineData||p?.inline_data||p?.fileData||p?.file_data||p?.text?.startsWith?.("@"));
        if(quotes.length||hasExtras)input=input.replace(/^<attachment>(?:\n(?=@)|$)/,"");
        field("",input,"用户消息");
        if(!input&&(quotes.length||hasExtras))card.fields.pop();
        card.title=num+"用户消息";
        card.meta=who.join(" · ");
        card.preview=input;
        latest=card;
        for(const q of quotes)field("引用"+(q.name?" · "+q.name:""),q.text??q);
        for(const h of v.tool_history||[])field("历史工具摘录 · "+h.tool,h.excerpt);
        if(notes.length)field("附加提醒",notes.join("\n"));
      }
      for(const [key,value] of Object.entries(v)){
        if(["context","messages","user_input","prior_inputs","quoted_messages","time","sender","group","notices","tool_history"].includes(key))continue;
        const prefix=v.context==="sync"?"末尾同步 · ":v.context==="init_world"?"初始设定 · ":"";
        if(v.context==="init_world"&&["instructions","guide_rules"].includes(key)&&typeof value==="string"&&value.includes("【B · ")){
          for(const chunk of value.split(/\n\n(?=【B · |【当前角色设定】|【常驻背景】|以下示例只供模仿说话风格)/)){
            const start=chunk.match(/^【([^\n]+?)】\n/);
            extras.push([num+prefix+(start?start[1]:chunk.startsWith("以下示例")?"人设示例":"人设与引导"),chunk]);
          }
          continue;
        }
        extras.push([num+prefix+(key==="instructions"?"人设与引导":labels[key]||key),Array.isArray(value)&&value.every(x=>typeof x==="string")?value.join("\n\n"):value]);
      }
    }
    function answer(args){
      field("",args?.text??args?.game_content??args,"安安的回复");
      card.preview=asText(args?.text??args?.game_content??args);
      if(args?.summary)field("小总结",args.summary);
      if(args?.options)field("选项 · 未发送",args.options);
      if(args?.comment)field("额外留言 · 未发送",args.comment);
      if(args?.tool_summary)field("历史工具摘要",args.tool_summary);
      if(args?.chapter)field("阶段总结",args.chapter);
    }
    function invoke(name,args,id){
      if(name==="soliumbra_reply"||name==="say")answer(args);
      else if(name==="soliumbra_say")field("安安",args?.text||"空白或重复，已略过","发言");
      else if(name==="context"&&["call_init_context_00","call_sync_final"].includes(id))field(name,args.query,"上下文回放");
      else field(name,args,"工具调用");
    }
    function returned(name,value,id){
      if((name==="soliumbra_reply"||name==="say")&&(value?.user_input!==undefined||Array.isArray(value?.messages)))payload(value);
      else if(name==="soliumbra_say"||name==="say")field("发送结果",value,"消息记录");
      else if(name==="context"&&["call_init_context_00","call_sync_final"].includes(id))payload(value);
      else field(name,value,"工具返回");
    }
    if(msg.role==="tool")returned(msg.name,parsePart(parts),msg.tool_call_id);
    else for(const [j,p] of (Array.isArray(parts)?parts:[parts]).entries()){
      if(msg.role==="system"){system(p);continue;}
      const call=p?.functionCall||p?.function_call;
      const result=p?.functionResponse||p?.function_response;
      if(call){invoke(call.name,call.args??call,call.id);continue;}
      if(result){returned(result.name,parsePart(result.response?.content??result.response),result.id);continue;}
      if(p?.inlineData||p?.inline_data||p?.fileData||p?.file_data||["image_url","audio_url","video_url"].includes(p?.type)){
        const photo=images.find(a=>a.msg===i&&a.part===j);
        if(photo){
          field(photoTitle(photo),"","媒体附件");
          card.fields.at(-1).push(photo);
        }else field("附件","暂无预览","媒体附件");
        continue;
      }
      const value=parsePart(p?.text??p);
      if(guide)add(num+guide,value);
      else if(value===CONTEXT_START)field("",value,"预设开场");
      else if(value?.say||value?.soliumbra_reply)answer(value.say||value.soliumbra_reply);
      else if(value?.user_input!==undefined||Array.isArray(value?.messages)||value?.context==="sync"||value?.depth_injections)payload(value);
      else if(value!==""&&value!=null)field("",value,msg.role==="user"?"用户消息":"模型消息");
    }
    for(const call of msg.tool_calls||[])invoke(call.function.name,parsePart(call.function.arguments),call.id);
    for(const [title,value] of extras)add(title,value);
  });
  if(latest){latest.title=latest.title.replace("用户消息","本轮用户消息");latest.open=true;}
  for(const [key,val] of Object.entries(body)){
    if(!["contents","contexts","messages","systemInstruction","system_instruction","tools"].includes(key))add("参数 · "+key,val);
  }
  for(const t of body.tools||[]){
    for(const f of t.functionDeclarations??t.function_declarations??[t])add("工具定义 · "+(f.name||f.function?.name||Object.keys(f)[0]),f);
  }
  return rows;
}
function outputRows(step,full){
  const o=step.output, rows=[];
  const add=(title,...fields)=>rows.push({title,fields});
  if(!o){add("详情不可用",["","该步未记录、已过期或被清除。"]);return rows;}
  if(o.blocked_chars!==undefined){
    add(o.blocked_chars?"已拦截非结构化文本":"未收到有效正文",["", (o.blocked_chars?o.blocked_chars+" 字符，未发送、未保存原文。":"")+(step.transport==="格式重试"?"已要求模型按格式重新提交。":step.transport==="已拦截"?"已停止发送。":"")]);
  }
  if(o.error_type&&!full)add("请求失败",["错误类型",o.error_type]);
  const delivered=o.deliveries||[];
  for(const r of delivered){
    const state={sent:"已发送",queued:"排队中",failed:"发送未确认",cancelled:"已取消"}[r.status]||"未确认";
    const wait=Number.isFinite(r.start_ms)?Math.max(0,r.start_ms-r.received_ms):null;
    const stamps=[sayClock(r.received_ms),wait===null?"—":wait+" ms",sayClock(r.sent_ms)];
    rows.push({title:"消息 "+r.number+" · "+state,delivery:r,state,stamps,
      fields:[["正文",r.text],["接收",stamps[0]],["排队",stamps[1]],["完成",stamps[2]]]});
  }
  const spoken=step.transport==="工具调用"&&o.visible;
  if(spoken&&!delivered.length){
    add(!full&&o.calls?.some(c=>c.reply&&c.name==="soliumbra_say")?"发言 · soliumbra_say":"发言",["正文",o.visible]);
    rows.at(-1).open=true;
  }
  if(o.text&&(!full||(!spoken&&o.text!==o.visible)))add("模型返回文本",["",o.text]);
  let index=0;
  for(const call of o.calls||[]){
    if(call.blocked){
      add("已拦截 · "+call.name,["调用参数",asText(call.args)],["原因","本轮已达到 5 次网页搜索上限，没有执行。"]);continue;
    }
    if(call.reply){
      if(!full&&!(call.name==="soliumbra_say"&&call.args?.text===o.visible))add("回复参数 · "+call.name,["",asText(call.args)]);
      continue;
    }
    const source={gemini:"回传 Gemini",openai:"回传模型",projected:"发送前副本",hook:"执行回调"}[call.source];
    const unavailable={limited:"返回过大，未保留详情。",empty:"工具没有返回值，可能已直接发送消息。"};
    const value=Object.hasOwn(call,"result")?asText(parsePart(call.result))||"（空字符串）":unavailable[call.status]||"尚未收到返回，或未能匹配执行记录。";
    let label=call.status==="error"?"工具报错":"工具返回";
    if(call.name==="get_group_message_history"&&/^id,time,role,sender,text\r?\nhas_more=false/.test(value))label+=" · 未匹配到群消息";
    if(call.name==="recall_long_term_memory"){
      const hits=parsePart(call.result)?.results;
      if(Array.isArray(hits))label+=" · "+hits.length+" 条记忆";
    }
    add("工具 "+(++index)+" · "+call.name,["调用参数",asText(call.args)],[label+(source?" · "+source:""),value]);
    const row=rows.at(-1);
    row.preview=[call.args?.query??call.args?.keyword??asText(call.args),label,source||"未确认"].join(" · ");
    row.tool=true;
  }
  if(!spoken&&((!delivered.length&&o.visible)||o.summary||o.comment||o.chapter||o.tool_summary)){
    const fields=[];
    if(!delivered.length&&o.visible)fields.push(["正文",o.visible]);
    if(o.summary)fields.push(["本轮小总结",o.summary]);
    if(o.comment)fields.push(["额外留言 · 未发送",o.comment]);
    if(Object.hasOwn(o,"tool_summary"))fields.push(["本轮工具摘要",o.tool_summary||"未生成，历史不会截取工具原文。"]);
    if(o.chapter)fields.push(["阶段总结",o.chapter]);
    add(delivered.length?"本轮归档 · 不发送到 QQ":step.transport==="工具调用"?"中间文本":"最终回复",...fields);
    rows.at(-1).open=true;
  }
  return rows;
}
const clockText=at=>new Date(at*1000).toLocaleTimeString("zh-CN",{hour12:false});
const amount=n=>Number.isFinite(n)?n.toLocaleString():"—";
function groupTurns(requests){
  const groups=new Map();
  for(const r of requests){
    const id=r.turn_id||r.detail_id||"single-"+groups.size;
    if(!groups.has(id))groups.set(id,{id,steps:[]});
    groups.get(id).steps.push(r);
  }
  return [...groups.values()].map(group=>{
    const steps=group.steps.sort((a,b)=>a.step-b.step);
    const last=steps.at(-1);
    const tools=steps.flatMap(s=>s.tools.filter(name=>name!=="soliumbra_reply"));
    return {...group,last,tools,partial:steps.length!==last.step};
  });
}
function toolTitle(name){
  if(name==="native_media_review")return "重看音视频";
  const titles={artroom_draw:"画图",artroom_selfie:"自拍",artroom_edit:"改图",web_search_deepseek:"网页搜索",recall_long_term_memory:"查询长期记忆",get_group_message_history:"查询群聊历史",bili_search:"搜索 B 站",bili_play:"点播",bili_understand:"理解视频",bili_subtitle:"提取字幕",bili_info:"查看视频信息"};
  return Object.hasOwn(titles,name)?titles[name]:name;
}
function stepTitle(step){
  if(step.error_type)return "请求失败 · "+step.error_type;
  if(step.interrupted)return "流式中断 · 保留已发消息";
  if(step.transport==="格式重试")return "格式不符 · 重新请求";
  if(step.transport==="已拦截")return "格式不符 · 已停止发送";
  if(step.transport!=="工具调用")return step.say_count?"流式回复 · "+step.say_count+" 条":"生成回复";
  const names=(step.tools||[]).filter(n=>n!=="soliumbra_reply");
  if(!names.length&&step.speech)return "发送消息";
  const kinds=[...new Set(names.map(toolTitle))];
  return (step.speech?(step.say_count?step.say_count+" 条消息 → ":"发送消息 → "):"")+(kinds.join("、")||"工具调用")+(names.length>1?(kinds.length===1?" × "+names.length:" · 共 "+names.length+" 次"):"");
}
const sayClock=ms=>Number.isFinite(ms)?clockText(ms/1000)+"."+String(ms%1000).padStart(3,"0"):"—";
function deliveryList(){
  const table=el("div","","say-log"),head=el("div","","say-grid say-head");
  for(const title of ["#","消息","接收","排队","发送完成","状态"])head.append(el("span",title));
  table.append(head);
  return table;
}
function deliveryRow({delivery:r,state,stamps}){
  const box=el("details"),summary=el("summary","","say-grid");
  const body=el("span",r.text,"say-copy"),status=el("span",state,"say-state");
  box.dataset.state=r.status;
  const num=el("span",String(r.number),"say-num");
  const [received,wait,done]=stamps.map(text=>el("span",text,"say-clock"));
  summary.append(num,body,received,wait,done,status);
  summary.setAttribute("aria-label","消息 "+r.number+"，"+r.text+"，接收 "+stamps[0]+"，排队 "+stamps[1]+"，完成 "+stamps[2]+"，"+state);
  summary.title="展开完整消息和发送时间";
  const more=el("div","","say-more");
  const timings=["接收 "+stamps[0],"排队 "+stamps[1]];
  if(Number.isFinite(r.offset_ms))timings.push("请求后 "+r.offset_ms+" ms");
  if(r.start_ms)timings.push("开始发送 "+sayClock(r.start_ms));
  if(r.sent_ms)timings.push("完成 "+stamps[2]);
  if(r.sent_ms&&r.start_ms)timings.push("接口耗时 "+Math.max(0,r.sent_ms-r.start_ms)+" ms");
  more.textContent=timings.join("  ·  ");
  box.append(summary,more);
  return box;
}
function drawRows(list,rows,query,mode="flow"){
  const matches=rows.filter(row=>!query||[row.title,row.meta,row.preview,...row.fields.flat()].join(" ").toLowerCase().includes(query));
  list.replaceChildren();
  let deliveries;
  for(const row of matches){
    if(row.delivery){
      if(!deliveries){deliveries=deliveryList();list.append(deliveries);}
      const item=deliveryRow(row);
      item.open=!!query;
      deliveries.append(item);
      continue;
    }
    const box=el("details"),heading=el("summary",row.title);
    box.open=!!query||!!row.open||mode==="json"||(mode==="output"&&!row.title.startsWith("回复参数"));
    if(row.tool)box.classList.add("tool-card");
    if(row.meta)heading.append(el("span",row.meta,"msg-meta"));
    if(row.preview)heading.append(el("span",row.preview.slice(0,160),"msg-preview"));
    box.append(heading);
    for(const [label,value,photo] of row.fields){
      const group=el("div","",label.startsWith("引用")?"part quote":"part");
      if(label)group.append(el("div",label,"part-label"));
      group.append(photo?photoStrip([photo]):el("pre",value,mode==="json"?"json":""));
      box.append(group);
    }
    list.append(box);
  }
  if(!matches.length)list.append(el("p",query?"没有匹配的内容。":"没有可显示的内容。"));
}
function rowBrowser(host,rows,mode){
  const controls=el("div","","inspect-tabs"),list=el("div"),search=el("input"),expand=el("button","全部展开");
  search.type="search";search.placeholder="搜索这次请求";search.setAttribute("aria-label","搜索这次请求");
  function draw(){
    drawRows(list,rows,search.value.trim().toLowerCase(),mode);
    expand.textContent=list.querySelector("details:not([open])")?"全部展开":"全部折叠";
  }
  expand.onclick=()=>{
    const open=!!list.querySelector("details:not([open])");
    list.querySelectorAll("details").forEach(n=>n.open=open);
    expand.textContent=open?"全部折叠":"全部展开";
  };
  search.oninput=draw;
  controls.append(search,expand);host.append(controls,list);draw();
}
function questionBox(row,label,gallery){
  const box=el("div","","question");
  box.append(el("strong",label));
  const who=row&&authorLabel(row);
  if(who)box.append(el("span",who,"msg-meta"));
  inputContent(box,row||{},gallery);
  if(row?.steer)box.append(el("span",messageStamp(row),"msg-meta"));
  return box;
}
function renderDetail(d,turn,state){
  const host=$("#detailView");
  const timeline=new Map(d.timeline.map(s=>[s.step,s]));
  const source={gemini:"Gemini 实际请求",openai:"兼容接口实际请求",projected:"发送前组装副本",limited:"请求体超限"}[d.source];
  const [start]=state.questions.keys();
  const initial=state.questions.get(start);
  const first=questionBox(initial,start===1?"用户发言":"最早可查看的输入",d.gallery);
  first.append(timingStrip(initial||{}));
  for(const more of initial?.more_inputs||[])first.append(questionBox(more,"补充输入",d.gallery));
  const controls=el("div","","inspect-tabs"),search=el("input"),expand=el("button","展开所有工具");
  search.type="search";search.placeholder="搜索本轮工具、返回和回复";search.setAttribute("aria-label",search.placeholder);
  search.value=state.query;
  controls.append(search,expand);
  const photos=turnGallery(d.gallery,host,d.visuals);
  host.replaceChildren(first,turnMedia(d.media,host,d.visuals,d.timeline),photos,controls);
  const cards=[];
  for(const step of turn.steps){
    const s=timeline.get(step.step);
    const node=el("div","","flow-step"),heading=el("div","","flow-head");
    if(state.stepId===step.detail_id)node.classList.add("focus-step");
    if(step.step!==start&&state.questions.has(step.step)){
      const row=state.questions.get(step.step);
      node.append(questionBox(row,"补充输入",d.gallery));
      for(const more of row.more_inputs||[])node.append(questionBox(more,"补充输入",d.gallery));
    }
    const title=el("strong",stepTitle(step));
    const when=step.request_at?eventClock(step.request_at,initial?.sent_at||initial?.received_at)+" → "+eventClock(step.at,step.request_at):"返回 "+clockText(step.at);
    const time=el("span",when,"step-time");
    time.title=step.request_at?"模型请求开始 → 返回 · 浏览器本地时间":"模型返回 · 浏览器本地时间";
    if(Number.isFinite(step.duration_ms))time.append(el("b",elapsed(step.duration_ms)));
    if(Number.isFinite(step.stream_ms))time.append(el("span","收流 "+elapsed(step.stream_ms)));
    heading.append(el("span",String(step.step),"step-num"),title,time);
    node.append(heading);
    const meta=el("div",(step.fallback?"备用 · ":"")+(step.model||d.model)+" · 输入 "+amount(step.input)+" · 缓存 "+amount(step.cached)+" · 输出 "+amount(step.output)+" tokens","step-meta");
    node.append(meta);
    const actions=el("div","","inspect-tabs step-actions"),extra=el("div","","step-data"),list=el("div","","step-results");
    if(step.sse_comments)meta.textContent+=" · 已过滤 "+step.sse_comments+" 条流注释";
    if(step.searches)meta.textContent+=" · 网页搜索 "+step.searches+" 次"+(step.search_reminder?" · 已提醒停止搜索":"")+(step.searches>5?" · 超出建议次数":"");
    const rows=outputRows(s||step,!step.error_type);
    cards.push({list,rows,node,step});
    node.append(actions,extra,list);
    if(s?.output&&step.available){
      for(const [key,label] of [["input","查看输入"],["output","查看输出"],["json","JSON"]]){
        const button=el("button",label);
        button.setAttribute("aria-label","第 "+step.step+" 次请求 · "+label);
        const selected=state.step===step.step&&state.mode===key;
        button.setAttribute("aria-pressed",String(selected));
        button.onclick=()=>{
          state.mode=selected?"":key;
          state.step=selected?null:step.step;
          state.stepId=state.step?step.detail_id:null;
          if(!state.step||step.detail_id===detailId){
            readId++;
            renderDetail(d,turn,state);
          }else readDetail(step.detail_id);
        };
        actions.append(button);
      }
      if(state.step===step.step){
        const mode=state.mode;
        extra.append(el("div","第 "+step.step+" 次请求 · "+({input:source,output:"模型输出与工具返回",json:"过滤后的输入与输出"})[mode],"info"));
        const rows=mode==="input"?segments(d.request,s.images):mode==="output"?outputRows(s,false):
          [{title:"请求与输出 JSON",fields:[["",asText({source:d.source,model:d.model,request:d.request,output:d.output})]]}];
        rowBrowser(extra,rows,mode);
      }
    }
    host.append(node);
  }
  function drawFlow(){
    const q=state.query.trim().toLowerCase();
    for(const {list,rows,node,step} of cards){
      if(step.error_type&&!q)list.replaceChildren();
      else drawRows(list,rows,q);
      list.hidden=state.stepId===step.detail_id&&state.mode==="output"&&!q;
      node.hidden=!!q&&!list.querySelector("details");
    }
    expand.textContent=q?"收起所有工具":"展开所有工具";
    expand.disabled=!turn.tools.length;
    empty.hidden=cards.some(c=>!c.node.hidden);
  }
  const empty=el("p","本轮没有匹配的工具或回复。");
  host.append(empty,el("p","接收、排队和发送完成按每条消息记录。图片为静态预览，JSON 已过滤媒体原文、签名和常见凭据。","flow-note"));
  search.oninput=()=>{state.query=search.value;drawFlow();};
  expand.onclick=()=>{
    const items=cards.filter(c=>!c.node.hidden).flatMap(c=>[...c.list.querySelectorAll(".tool-card")]);
    const open=items.some(n=>!n.open);
    items.forEach(n=>n.open=open);
    expand.textContent=open?"收起所有工具":"展开所有工具";
  };
  drawFlow();
  discardOldPhotos();
}
function hitRate(rows){
  if(!rows.length||rows.some(r=>!Number.isFinite(r.input)||!Number.isFinite(r.cached)))return null;
  const total=rows.reduce((a,r)=>a+r.input,0);
  return total>0?rows.reduce((a,r)=>a+r.cached,0)/total:null;
}
const percentHit=rate=>rate==null?"—":(rate*100).toFixed(1)+"%";
function cachePanel(turn){
  const box=el("section","","cache-panel"),title=el("div","","cache-title");
  const heading=el("strong","缓存诊断");heading.prepend(icon("chart"));
  title.append(heading,el("span","本轮命中 "+percentHit(hitRate(turn.steps))));
  const rows=el("div","","cache-bars"),detail=el("div","","cache-detail");
  const pick=step=>{
    detailState.cacheStep=step.step;
    for(const row of rows.children)row.setAttribute("aria-pressed",String(+row.dataset.step===step.step));
    const c=step.comparison||{},s=step.stats||{};
    const label=step.step===1?(c.previous_at?"与上轮首个请求对比 · "+dateText(c.previous_at)+" "+clockText(c.previous_at):"跨轮对比"):"与第 "+(step.step-1)+" 次请求对比";
    const pos=c.index?"第 "+c.index+" 条消息 · ":"";
    const reason={missing:step.step===1?"没有同会话的上轮首个请求":"上一请求未记录",unavailable:"请求来源或记录不完整，无法比较",same:"可见请求内容一致",append:"原有消息一致，末尾追加了新内容",roll:"历史前缀一致，从上轮同步区开始追加对话",shorter:"消息减少，从第 "+c.index+" 条开始缺失",changed:"首次变化 · "+pos+(c.first||"请求结构")};
    const result=el("div",reason[c.status]||"没有可用的对比记录","cache-diff");
    if(["changed","shorter"].includes(c.status))result.classList.add("different");
    detail.replaceChildren(el("small",label+(c.source==="projected"?" · 发送前副本":"")),result);
    if(c.checks){
      const chips=el("div","","cache-checks");
      for(const [key,name] of Object.entries({model:"模型",tools:"工具定义",choice:"工具选择",system:"系统指令",base:"初始设定",archive:"归档",generation:"生成参数"})){
        if(typeof c.checks[key]==="boolean")chips.append(el("span",name+(c.checks[key]?" 一致":" 变化"),c.checks[key]?"":"different"));
      }
      for(const [key,name] of [["replies","历史回复"],["briefs","工具摘要"]]){
        const pair=c[key];
        if(pair?.[1])chips.append(el("span",name+" "+pair[0]+"/"+pair[1]+" 一致",pair[0]===pair[1]?"":"different"));
      }
      detail.append(chips,el("small","上次请求开头连续相同的消息 "+c.matched+" / "+c.total+" 条。对比基于脱敏内容，签名和媒体原文未参与。"));
    }
    if(s.baseline){
      const state={new:"首次建立",reused:"沿用初始设定",restored:"已从账本恢复",changed:"设定变化后重建"}[s.baseline];
      detail.append(el("small","账本 · "+state+" · 复用 "+(s.frozen||0)+" 轮历史快照 · 已归档 "+s.archived+" 轮"));
    }
  };
  box.append(title,el("small","选择请求查看差异 · 右侧为命中量 / 输入量（token）"),rows,detail);
  for(const step of turn.steps){
    const rate=hitRate([step]),bar=el("span","","cache-track"),fill=el("i"),btn=el("button","","cache-sample");
    btn.dataset.step=step.step;
    fill.style.width=Math.min(100,100*(rate||0))+"%";
    bar.append(fill);
    btn.append(el("span",step.step===1?"首个请求":"第 "+step.step+" 次"),bar,el("b",percentHit(rate)),el("small",amount(step.cached)+" / "+amount(step.input)));
    btn.setAttribute("aria-label","查看第 "+step.step+" 次缓存诊断，命中 "+percentHit(rate));
    btn.onclick=()=>pick(step);
    rows.append(btn);
  }
  pick(turn.steps.find(r=>r.step===detailState.cacheStep)||turn.steps.find(r=>r.comparison?.status==="changed")||turn.steps[0]);
  return box;
}
function showTrace(turn){
  const out=$("#report"),top=$("#turnStats"),r=turn.last;
  top.replaceChildren();out.replaceChildren();
  const summary=el("div","","totals");
  const {steps,partial}=turn;
  for(const [label,key] of [["累计输入","input"],["其中命中缓存","cached"],["累计输出","output"]]){
    const values=steps.map(s=>s[key]);
    const complete=values.every(Number.isFinite);
    const total=complete?values.reduce((a,b)=>a+b,0):null;
    const cell=el("div");cell.append(el("span",label),el("strong",amount(total)));summary.append(cell);
  }
  top.append(summary,el("p",partial?"仅统计仍保留的请求，较早的步骤已移出列表。":"本轮 "+steps.length+" 次模型请求的 token 合计，缺少用量时显示 —。"));
  top.append(cachePanel(turn));
  if(!r.stats||!r.sizes){
    out.append(el("p","本轮未记录上下文统计。"));
    return;
  }
  const group=el("div","","columns report-grid"),right=el("div","","facts");
  right.append(el("h3","消息与记忆"),el("p","第 "+r.step+" 次请求 · "+r.transport));
  if(r.summary_chars!=null){
    const state=r.summary_mode==="关闭"?"关闭":r.summary_chars?r.summary_chars+" 字":"未生成";
    const fields=[["本轮小总结",state],["会话快照",r.storage]];
    if(r.tool_results)fields.splice(1,0,["工具摘要 · "+r.tool_results+" 次返回",r.tool_summary_chars?r.tool_summary_chars+" 字":"未生成"]);
    for(const [label,value] of fields){
      const row=el("div","","row");
      row.append(el("span",label),el("strong",value));right.append(row);
    }
  }
  if(r.stats.history_clean)right.append(el("p","历史清洗 · "+r.stats.history_clean+"　群友资料 "+r.stats.member_profiles+" 条　动态状态 "+r.stats.group_states+" 条"));
  for(const [k,title] of Object.entries({recent:"保留原文",archived:"归档轮次",chapters:"阶段总结",matched:"历史快照匹配",replayed:"账本回复回放",frozen:"复用历史快照",active:"话题及状态命中",memory_items:"自动记忆条目",recalled:"本轮主动查回",duplicates:"重复注入移除",aligned:"历史插入识别",cleaned:"历史正文清洗"})){
    const row=el("div","","row");
    row.append(el("span",title),el("strong",String(r.stats[k]??0)));right.append(row);
  }
  group.append(chart(r.sizes),right);
  out.append(el("h3","最近一次请求的上下文 · 第 "+r.step+" 次"),budgetReport(r.stats),group);
}
function render(snapshot,initial){
  server=snapshot;
  draft={...snapshot.values};
  try{
    bChanges=JSON.parse(draft.b_edits);
    bBroken=!bChanges||Array.isArray(bChanges)||typeof bChanges!=="object"||
      Object.entries(bChanges).some(([id,v])=>!server.modules.some(m=>m.id===id)||!v||typeof v!=="object"||typeof (v.text??"")!=="string"||typeof (v.before_tool??"")!=="string");
  }catch{bChanges={};bBroken=true;}
  $("#liveMode").textContent="全局 · "+draft.mode;
  $("#liveTool").textContent=draft.structured?(draft.force_reply?"强制调用":"自动选择"):"纯文本";
  $("#liveSummary").textContent=draft.structured?"小总结 · "+draft.summaries:"";
  $("#live").classList.toggle("off",draft.mode==="关闭");
  all("[data-key]").forEach(node=>{
    const value=draft[node.dataset.key];
    if(node.type==="checkbox")node.checked=value;
    else node.value=value;
  });
  $("#toolOptions").hidden=!draft.structured;
  updateMode();archiveHelp();budgetSettings();rows("entries");rows("routes");
  for(const key of Object.keys(groupFields))groupRows(key);
  editGuide(initial&&draft.mode.startsWith("B")?"B":initial?"A":guide);
  $("#ready").hidden=false;
}
async function sync(save=false){
  if(busy)return;
  if(!save&&dirty()&&!await confirmAction("重新载入配置？","未保存的修改将丢失。"))return;
  busy=true;status();notice();
  try{
    if(!bridge)throw new Error("请从 AstrBot 的扩展功能中打开安安酒馆。");
    await bridge.ready();
    const data=save?await bridge.apiPost("save",{values:draft,revision:server.revision}):await bridge.apiGet("settings");
    render(data,!server);
    if(!$("#inspector").hidden){resetChat();loadTraces();}
    if(save)toast("已保存，下次请求生效。");
  }catch(e){notice(e.message||"请求失败，请重试。");}
  finally{busy=false;$("#loader").hidden=true;status();}
}
$("#save").onclick=()=>sync(true);
$("#reload").onclick=()=>sync();
document.addEventListener("keydown",e=>{
  if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="s"){
    e.preventDefault();
    if(dirty()&&!$("dialog").open)sync(true);
  }
});
addTurn("我今天一定十一点就睡，别让我继续刷视频。","行，我给你记着啊。");
sync();
