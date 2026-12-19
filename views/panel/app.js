"use strict";
const $ = selector => document.querySelector(selector);
const all = selector => [...document.querySelectorAll(selector)];
const bridge = window.AstrBotPluginView || window.AstrBotPluginPage;
const icons = {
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
  $("#save").disabled=busy||!changed;
  $("#reload").disabled=busy;
  $("#ready").inert=busy;
  $("#status").textContent=busy?"同步中…":changed?"未保存":server?"已同步":"未连接";
  $("#status").classList.toggle("dirty",!!changed);
}
function invalidate(){
  previewId++;
  $("#run").disabled=false;
  $("#results").replaceChildren(el("h3","组装结果"),el("p","点击「运行预览」查看生效的条目、请求和清洗结果。"));
}
function changed(){
  notice();
  status();
  invalidate();
}
function updateMode(){
  all('[data-key="mode"]').forEach(select=>select.value=draft.mode);
  all(".card").forEach(b=>b.querySelector(".badge").hidden=!draft.mode.startsWith(b.dataset.guide));
}
function archiveHelp(){
  const sizes={短:[2,4],标准:[4,8],高:[8,12],超高:[12,16]}[draft.archive];
  $("#archiveHelp").textContent=sizes?"至少保留最近 "+sizes[0]+" 轮原文。更早的对话每 "+sizes[1]+" 轮归档一次，原聊天记录不变。":"保留 AstrBot 提供的全部上下文，不额外归档。";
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
function editGuide(name){
  guide=name;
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
function tab(id){
  all("[data-tab]").forEach(b=>{
    if(b.dataset.tab===id)b.setAttribute("aria-current","page");
    else b.removeAttribute("aria-current");
  });
  all("section").forEach(s=>s.hidden=s.id!==id);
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
    const [kind,name,keys,...body]=line.split("|").map(x=>x.trim());
    if(!["规则","提醒","背景"].includes(kind)||!body.length)return null;
    return [kind,name,keys,body.join("|")];
  }
  const m=line.trim().match(/^(群|私)[:：](\d*)\s*=\s*(A|B|A 友人引导|B 猫神引导|友人引导|猫神引导|关闭)$/i);
  if(!m)return null;
  return [m[1],m[2],m[3]==="关闭"?"关闭":/^(a|友)/i.test(m[3])?"A":"B"];
}
function rows(key,focus=false){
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
        lines[i]=topic?v.join("|"):v[0]+":"+v[1]+"="+v[2];
        sync();
      };
    });
    row.append(...fields,removeButton(topic?"删除条目":"删除规则",()=>{
      lines.splice(i,1);
      sync();rows(key);
    }));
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
all("[data-key]").forEach(node=>{
  const k=node.dataset.key;
  node.oninput=()=>{
    draft[k]=node.type==="checkbox"?node.checked:node.type==="number"?Number(node.value):node.value;
    if(k==="mode")updateMode();
    if(k==="archive")archiveHelp();
    if(["entries","routes"].includes(k))rows(k);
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
    pair.append(input);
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
    const r=await bridge.apiPost("preview",{mode,values:draft,messages,output:$("#sample").value});
    if(id!==previewId)return;
    out.replaceChildren(el("h3",mode+" · 组装结果"));
    const chips=el("div","","chips");
    for(const s of ["原文 "+r.stats.recent+" 轮","归档 "+r.stats.archived+" 轮","注入 "+r.stats.active+" 条",r.structured?"结构化回复":"普通回复"])chips.append(el("span",s));
    out.append(chips,el("p",r.active.length?"命中条目 · "+r.active.join("、"):"本轮未命中话题条目。"));
    detail("清洗后的正文",r.text||"（空）",true);
    if(r.summary)detail("提取的小总结",r.summary);
    for(const [i,m] of r.messages.entries()){
      const title=m.role==="system"?"系统指令与开场":m.role==="assistant"?"安安的回复":i===r.messages.length-1?"当前消息与末尾注入":"用户发言";
      const parts=Array.isArray(m.content)?m.content.map(p=>p.text):[m.content];
      detail(title,parts.map(pretty).join("\n\n"),i===r.messages.length-1);
    }
  }catch(e){
    if(id===previewId)out.replaceChildren(el("p",e.message||"预览失败，请稍后重试。"));
  }finally{if(id===previewId)$("#run").disabled=false;}
}
$("#run").onclick=simulate;
function render(snapshot,initial){
  server=snapshot;
  draft={...snapshot.values};
  all("[data-key]").forEach(node=>{
    const value=draft[node.dataset.key];
    if(node.type==="checkbox")node.checked=value;
    else node.value=value;
  });
  updateMode();archiveHelp();rows("entries");rows("routes");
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
