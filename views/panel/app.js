"use strict";
const $ = selector => document.querySelector(selector);
const all = selector => [...document.querySelectorAll(selector)];
const bridge = window.AstrBotPluginView || window.AstrBotPluginPage;
const icons = {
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
  $("#results").replaceChildren(el("h3","组装结果"),el("p","点击「运行预览」查看生效的条目、请求和清洗结果。"));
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
  for(const [k,name] of Object.entries({examples:"示例隔离",reminders:"分离提醒",quotes:"分离引用",past_tools:"历史工具",empty_tools:"空结果",duplicate_tools:"重复结果",omitted_tools:"工具超额省略",budget_dropped:"对话超额省略",memory_items:"自动记忆",memory_mentions:"含本人线索",memory_omitted:"记忆超额省略",recalled:"主动召回"})){
    if(s[k])chips.append(el("span",name+" "+s[k]+(["examples","budget_dropped"].includes(k)?" 轮":" 条")));
  }
  box.append(chips,el("p","灰色为处理前，粉色为处理后。总量含引导和当轮工具交互，按文本估算，不含工具定义、媒体和签名。"));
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
function editGuide(name){
  guide=name;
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
const compact=matchMedia("(max-width: 768px)");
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
  if(!e.target.closest("aside")&&compact.matches)menu(false);
});
document.addEventListener("focusin",e=>{
  if(!e.target.closest("aside")&&compact.matches)menu(false);
});
const looks=all("button[data-look]");
looks.forEach(b=>b.onclick=()=>{
  document.body.dataset.look=b.dataset.look;
  looks.forEach(n=>n.setAttribute("aria-pressed",String(n===b)));
});
$("#live").onclick=()=>tab("engine");
let watching;
function updateWatch(){
  clearInterval(watching);
  if(!$("#inspector").hidden&&$("#watch").checked&&!document.hidden){
    watching=setInterval(()=>{if(!$("#refreshTraces").disabled)loadTraces();},10000);
  }
}
$("#watch").onchange=updateWatch;
document.addEventListener("visibilitychange",updateWatch);
function tab(id){
  all("[data-tab]").forEach(b=>{
    if(b.dataset.tab===id)b.setAttribute("aria-current","page");
    else b.removeAttribute("aria-current");
  });
  if(id==="inspector")loadTraces();
  else closeDetail();
  all("section").forEach(s=>s.hidden=s.id!==id);
  $("#title").textContent=$("nav [aria-current]").textContent;
  menu(false);
  $("#ready").scrollTop=0;
  $("#title").focus({preventScroll:true});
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
all("[data-key]").forEach(node=>{
  const k=node.dataset.key;
  node.oninput=()=>{
    draft[k]=k==="force_reply"?node.value==="true":node.type==="checkbox"?node.checked:node.type==="number"?Number(node.value):node.value;
    if(k==="structured")$("#toolOptions").hidden=!draft.structured;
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
    const r=await bridge.apiPost("preview",{mode,values:draft,messages,output:$("#sample").value,memory:$("#memory").value,repeat:$("#repeat").checked,demo:$("#demoHistory").checked});
    if(id!==previewId)return;
    out.replaceChildren(el("h3",mode+" · 组装结果"));
    const chips=el("div","","chips");
    for(const s of ["原文 "+r.stats.recent+" 轮","归档 "+r.stats.archived+" 轮","注入 "+r.stats.active+" 条",r.structured?"结构化回复":"普通回复"])chips.append(el("span",s));
    out.append(chips,el("p",r.active.length?"命中条目 · "+r.active.join("、"):"本轮未命中话题条目。"));
    out.append(budgetReport(r.stats),chart(r.sizes));
    out.append(el("p","临时资料 "+r.stats.temporary+" 条 · 去重 "+r.stats.duplicates+" 条 · 清洗历史 "+r.stats.cleaned+" 轮"));
    detail("清洗后的正文",r.text||"（空）",true);
    if(r.schema)detail("回复工具 · "+r.choice,JSON.stringify(r.schema,null,2));
    if(r.summary)detail("提取的小总结",r.summary);
    for(const [i,m] of r.messages.entries()){
      const title=typeof m.content==="string"&&m.content.startsWith('{"depth_injections"')?"深度注入":m.role==="system"?"系统指令与开场":m.role==="assistant"?"安安的回复":i===r.messages.length-1?"当前消息与末尾注入":"用户发言";
      const parts=Array.isArray(m.content)?m.content.map(p=>p.text):[m.content];
      detail(title,parts.map(pretty).join("\n\n"),i===r.messages.length-1);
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
let traces=[],traceId=0,detailId=null,detailTimer;
function closeDetail(){
  clearTimeout(detailTimer);
  detailId=null;
  $("#detailView").hidden=true;
  $("#detailView").replaceChildren();
  $("#openDetail").textContent="查看请求与本轮过程";
  detailVersion=null;
}
function parsePart(v){
  if(typeof v==="string"&&/^[\s]*[\[{]/.test(v)){
    try{return JSON.parse(v);}catch{}
  }
  return v;
}
function asText(v){return typeof v==="string"?v:JSON.stringify(v,null,2);}
function segments(body){
  const rows=[];
  const labels={memory_briefing:"LivingMemory 记忆",recall_policy:"召回策略",plugin_context:"插件资料",guide_end:"引导结尾",live_d0_directives:"当轮提醒",director_note:"当轮指令",archived_chapters:"历史归档",activated_info:"新增背景",activated_rules:"新增规则",activated_d0:"新增提醒",deactivated_info:"失效背景",deactivated_rules:"失效规则",deactivated_d0:"失效提醒",depth_injections:"深度注入",memory_clues:"记忆中的发言人线索",live_rules:"当前规则",live_world_state:"当前背景",chapter_request:"阶段总结要求"};
  const add=(title,value)=>rows.push({title,fields:[["",asText(value)]]});
  function system(p){
    const text=p?.text??p;
    const match=typeof text==="string"&&text.match(/\n<style_examples>\n(.*?)\n<\/style_examples>$/s);
    add("系统指令 · 人设与引导",match?text.slice(0,match.index):text);
    if(match)add("人设示例 · 仅供模仿语气",parsePart(match[1]));
  }
  const sys=body.systemInstruction??body.system_instruction;
  if(sys)for(const p of sys.parts||[sys])system(p);
  let latest;
  (body.contents||body.contexts||[]).forEach((msg,i)=>{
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
      if(v.user_input!==undefined){
        const sender=v.sender||{};
        const who=[sender.name,sender.id,sender.chat,v.group,v.time].filter(Boolean);
        const input=asText(v.user_input).replace(/\[Image (\d+)( in quoted message)?: original path [^\]\r\n]+\]/g,
          (_,n,quoted)=>"〔"+(quoted?"引用图片":"图片")+" "+n+"〕");
        field("",input,"用户消息");
        card.title=num+"用户消息";
        card.meta=who.join(" · ");
        card.preview=input;
        latest=card;
        for(const q of v.quoted_messages||[])field("引用"+(q.name?" · "+q.name:""),q.text??q);
        for(const h of v.tool_history||[])field("历史工具摘录 · "+h.tool,h.excerpt);
        if(v.notices?.length)field("附加提醒",v.notices.join("\n"));
      }
      for(const [key,value] of Object.entries(v)){
        if(["context","user_input","quoted_messages","time","sender","group","notices","tool_history"].includes(key))continue;
        const prefix=v.context==="sync"?"末尾同步 · ":"";
        extras.push([num+prefix+(labels[key]||key),Array.isArray(value)&&value.every(x=>typeof x==="string")?value.join("\n\n"):value]);
      }
    }
    function answer(args){
      field("",args?.game_content??args,"安安的回复");
      card.preview=asText(args?.game_content??args);
      if(args?.summary)field("小总结",args.summary);
      if(args?.chapter)field("阶段总结",args.chapter);
    }
    function invoke(name,args){
      if(name==="soliumbra_reply")answer(args);
      else field(name,args,"工具调用");
    }
    function returned(name,value){
      if(name==="soliumbra_reply"&&value?.user_input!==undefined)payload(value);
      else field(name,value,"工具返回");
    }
    if(msg.role==="tool")returned(msg.name,parsePart(parts));
    else for(const p of Array.isArray(parts)?parts:[parts]){
      if(msg.role==="system"){system(p);continue;}
      const call=p?.functionCall||p?.function_call;
      const result=p?.functionResponse||p?.function_response;
      if(call){invoke(call.name,call.args??call);continue;}
      if(result){returned(result.name,parsePart(result.response?.content??result.response));continue;}
      if(p?.inlineData||p?.inline_data||p?.fileData||p?.file_data||["image_url","audio_url","video_url"].includes(p?.type)){
        field("附件","媒体数据已隐藏","媒体附件");continue;
      }
      const value=parsePart(p?.text??p);
      if(value?.soliumbra_reply)answer(value.soliumbra_reply);
      else if(value?.user_input!==undefined||value?.context==="sync"||value?.depth_injections)payload(value);
      else if(value!==""&&value!=null)field("",value,msg.role==="user"?"用户消息":"模型消息");
    }
    for(const call of msg.tool_calls||[])invoke(call.function.name,parsePart(call.function.arguments));
    for(const [title,value] of extras)add(title,value);
  });
  if(latest){latest.title=latest.title.replace("用户消息","本轮用户消息");latest.open=true;}
  for(const [key,val] of Object.entries(body)){
    if(!["contents","contexts","systemInstruction","system_instruction","tools"].includes(key))add("参数 · "+key,val);
  }
  for(const t of body.tools||[]){
    for(const f of t.functionDeclarations??t.function_declarations??[t])add("工具定义 · "+(f.name||Object.keys(f)[0]),f);
  }
  return rows;
}
function outputRows(step,full){
  const o=step.output, rows=[];
  const prefix=full?"第 "+step.step+" 步 · ":"";
  const add=(title,...fields)=>rows.push({title:prefix+title,fields});
  if(!o){add("详情不可用",["","该步未记录、已过期或被清除。"]);return rows;}
  if(o.text&&(!full||o.text!==o.visible))add("模型返回文本",["",o.text]);
  let index=0;
  for(const call of o.calls||[]){
    if(call.reply){
      if(!full)add("回复参数 · "+call.name,["",asText(call.args)]);
      continue;
    }
    const source={gemini:"回传 Gemini",projected:"发送前副本",hook:"执行回调"}[call.source];
    const unavailable={limited:"返回过大，未保留详情。",empty:"工具没有返回值，可能已直接发送消息。"};
    const value=Object.hasOwn(call,"result")?asText(parsePart(call.result))||"（空字符串）":unavailable[call.status]||"尚未收到返回，或未能匹配执行记录。";
    let label=call.status==="error"?"工具报错":"工具返回";
    if(call.name==="get_group_message_history"&&/^id,time,role,sender,text\r?\nhas_more=false/.test(value))label+=" · 未匹配到群消息";
    if(call.name==="recall_long_term_memory"){
      const hits=parsePart(call.result)?.results;
      if(Array.isArray(hits))label+=" · "+hits.length+" 条记忆";
    }
    add("调用 "+(++index)+" · "+call.name,["调用参数",asText(call.args)],[label+(source?" · "+source:""),value]);
  }
  if(o.visible||o.summary||o.chapter){
    const fields=[];
    if(o.visible)fields.push(["正文",o.visible]);
    if(o.summary)fields.push(["本轮小总结",o.summary]);
    if(o.chapter)fields.push(["阶段总结",o.chapter]);
    add(step.transport==="工具调用"?"中间文本":"最终回复",...fields);
  }
  return rows;
}
function renderDetail(d,r,state){
  const host=$("#detailView");
  const tabs=el("div","","inspect-tabs"),list=el("div"),search=el("input");
  const source={gemini:"Gemini 请求体",projected:"发送前组装副本（未捕获网络请求）",limited:"请求体超限"}[d.source];
  const timeline=d.timeline||[{...r,output:d.output}];
  const count=timeline.reduce((n,s)=>n+(s.output?.calls||[]).filter(c=>!c.reply).length,0);
  const path=el("div","","step-path");
  for(const s of timeline){
    const button=el("button","第 "+s.step+" 步 · "+s.transport);
    button.disabled=!s.output||s.step===r.step;
    button.setAttribute("aria-current",s.step===r.step?"step":"false");
    button.onclick=()=>{
      const i=traces.findIndex(t=>t.turn_id===r.turn_id&&t.step===s.step);
      if(i<0)return;
      $("#request").selectedIndex=i;showTrace();$("#openDetail").click();
    };
    path.append(button);
  }
  host.replaceChildren(el("div",d.model+" · 第 "+r.step+" 步 · "+source,"info"),path,
    el("p","点击步骤切换请求。已隐藏媒体数据、签名和常见凭据。"),tabs,list);
  const views=[["请求消息",()=>segments(d.request)],["本轮过程 · "+count+" 次工具",()=>timeline.flatMap(s=>outputRows(s,true))],
    ["模型输出",()=>outputRows({...r,output:d.output},false)],["JSON",()=>[{title:"所选请求与本轮输出",fields:[["",asText(d)]]}]]];
  const buttons=views.map(([name],i)=>{
    const button=el("button",name);
    button.onclick=()=>{state.mode=i;state.query=search.value="";draw();};
    tabs.append(button);return button;
  });
  search.type="search";search.placeholder="搜索标题或内容";search.setAttribute("aria-label","搜索详情");
  search.value=state.query;
  const expand=el("button","全部展开","link");
  expand.onclick=()=>{
    const items=[...list.querySelectorAll("details")],open=items.some(n=>!n.open);
    items.forEach(n=>n.open=open);expand.textContent=open?"全部折叠":"全部展开";
  };
  tabs.append(search,expand);
  function draw(){
    const mode=state.mode;
    buttons.forEach((b,i)=>b.setAttribute("aria-pressed",String(i===mode)));
    const query=state.query.trim().toLowerCase();
    const view=views[mode];
    view.rows??=view[1]();
    const rows=view.rows.filter(row=>!query||[row.title,row.meta,...row.fields.flat()].join(" ").toLowerCase().includes(query));
    list.replaceChildren();
    const open=mode!==0||!!query;
    expand.textContent=open?"全部折叠":"全部展开";
    if(mode===1&&timeline[0]?.step>1)list.append(el("p","更早的步骤已超出保留范围。"));
    for(const row of rows){
      const box=el("details"),heading=el("summary",row.title);
      box.open=open||!!row.open;
      if(row.meta)heading.append(el("span",row.meta,"msg-meta"));
      if(row.preview)heading.append(el("span",row.preview.slice(0,110),"msg-preview"));
      box.append(heading);
      for(const [label,value] of row.fields){
        const group=el("div","",label.startsWith("引用")?"part quote":"part");
        if(label)group.append(el("div",label,"part-label"));
        group.append(el("pre",value,mode===3?"json":""));
        box.append(group);
      }
      list.append(box);
    }
    if(!rows.length)list.append(el("p",query?"没有匹配的内容。":"没有可显示的内容。"));
  }
  search.oninput=()=>{state.query=search.value;draw();};draw();
}
let detailState,detailVersion,readId=0;
function versionOf(r){
  return traces.filter(s=>s.turn_id===r.turn_id).map(s=>[s.step,s.available,s.responses,s.result_error].join("/")).join(",");
}
async function readDetail(r){
  const requestId=++readId;
  const host=$("#detailView");
  const version=versionOf(r);
  try{
    const data=await bridge.apiPost("detail",{id:r.detail_id});
    if(detailId!==r.detail_id||requestId!==readId)return;
    detailVersion=version;
    renderDetail(data,r,detailState);
    clearTimeout(detailTimer);
    detailTimer=setTimeout(()=>{closeDetail();loadTraces();},Math.max(1,data.remaining??1800)*1000);
  }catch(e){
    if(detailId===r.detail_id&&requestId===readId){
      detailVersion=null;
      host.replaceChildren(el("p",e.message||"读取失败，请刷新。"));
    }
  }
}
$("#openDetail").onclick=async()=>{
  if(detailId){closeDetail();return;}
  const r=traces[Number($("#request").value)];
  if(!r?.available)return;
  detailId=r.detail_id;
  detailState={mode:0,query:""};
  $("#openDetail").textContent="收起详情";
  const host=$("#detailView");host.hidden=false;host.replaceChildren(el("p","正在读取…"));
  await readDetail(r);
};
$("#clearDetails").onclick=async()=>{
  if(!await confirmAction("清空所有会话的请求和输出详情？","保留统计、小总结和原始聊天记录。"))return;
  try{await bridge.apiPost("clear_details",{});closeDetail();await loadTraces();toast("详情已清空。");}
  catch(e){toast(e.message||"清空失败");}
};
function showTrace(){
  const out=$("#report"),r=traces[Number($("#request").value)];
  if(!r?.available||r.detail_id!==detailId)closeDetail();
  else if(detailId&&versionOf(r)!==detailVersion)readDetail(r);
  $("#detailBar").hidden=!r;
  $("#openDetail").disabled=!r?.available;
  $("#detailHint").textContent=r?.available?"":r?.detail_error?"记录失败":"未记录、已过期或已清除";
  out.replaceChildren();
  if(!r){
    out.append(el("div","暂无记录。启用 A 或 B 后，下一次 Gemini 对话会出现在这里。","empty"));
    const demo=el("button","用模拟数据预览 →","link");
    demo.onclick=()=>{tab("preview");simulate();};out.append(demo);return;
  }
  const summary=el("div","","totals");
  for(const [label,v] of [["输入 tokens",r.input],["其中命中缓存",r.cached],["输出 tokens",r.output]]){
    const cell=el("div");cell.append(el("span",label),el("strong",v==null?"—":v.toLocaleString()));summary.append(cell);
  }
  const group=el("div","","columns report-grid"),right=el("div","","facts");
  right.append(el("h3","本次处理"),el("p","第 "+r.step+" 步 · "+r.transport+(r.tools.length?" · "+r.tools.join("、"):"")));
  if(r.summary_chars!=null){
    const state=r.summary_mode==="关闭"?"关闭":r.summary_chars?r.summary_chars+" 字":"未生成";
    for(const [label,value] of [["本轮小总结",state],["会话快照",r.storage]]){
      const row=el("div","","row");
      row.append(el("span",label),el("strong",value));right.append(row);
    }
  }
  for(const [k,title] of Object.entries({recent:"保留原文",archived:"归档轮次",chapters:"阶段总结",matched:"历史快照匹配",replayed:"原生回复回放",active:"话题命中",memory_items:"自动记忆条目",recalled:"本轮主动查回",duplicates:"重复注入移除",aligned:"历史插入识别",cleaned:"历史正文清洗"})){
    const row=el("div","","row");
    row.append(el("span",title),el("strong",String(r.stats[k]??0)));right.append(row);
  }
  group.append(chart(r.sizes),right);
  out.append(summary,budgetReport(r.stats),group,el("p","顶部输入、缓存和输出来自供应商回报。缺少统计时显示 —，每个工具步骤单独计数。"));
}
async function loadTraces(){
  const id=++traceId, select=$("#request");
  $("#refreshTraces").disabled=true;
  try{
    const data=await bridge.apiGet("traces");
    if(id!==traceId)return;
    const prior=detailId||select.selectedIndex>0?traces[select.selectedIndex]:null;
    traces=data.requests;select.replaceChildren();
    traces.forEach((r,i)=>select.add(new Option(new Date(r.at*1000).toLocaleTimeString("zh-CN",{hour12:false})+" · "+r.mode+" · 第 "+r.step+" 步 · "+r.transport+" · "+r.scope,i)));
    if(prior){
      const index=traces.findIndex(r=>prior.detail_id?r.detail_id===prior.detail_id:r.at===prior.at&&r.scope===prior.scope&&r.step===prior.step&&r.transport===prior.transport);
      if(index>=0)select.selectedIndex=index;
    }
    select.disabled=!traces.length;
    if(!traces.length)select.add(new Option("暂无请求",""));
    showTrace();
  }catch(e){
    closeDetail();$("#detailBar").hidden=true;select.replaceChildren();$("#report").replaceChildren(el("p",e.message||"读取失败，请重新载入。"));
  }finally{if(id===traceId)$("#refreshTraces").disabled=false;}
}
$("#request").onchange=showTrace;
$("#refreshTraces").onclick=loadTraces;
function render(snapshot,initial){
  server=snapshot;
  draft={...snapshot.values};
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
    if(!$("#inspector").hidden){closeDetail();loadTraces();}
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
