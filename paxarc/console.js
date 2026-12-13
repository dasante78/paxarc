"use strict";
const $ = selector => document.querySelector(selector);
const pages = ["Overview","Live traffic","Incidents","Investigations","Recommendations","Rules","History","Models","Settings"];
const token = location.hash.slice(1);
history.replaceState(null,"","/");
let state, current=pages[0], paused=false, loading=false, sending=false;

function el(tag, text, cls) {
  const node=document.createElement(tag);
  if(text!=null)node.textContent=String(text);
  if(cls)node.className=cls;
  return node;
}
function button(text,handler,cls){
  const b=el("button",text,cls);
  b.type="button";
  b.onclick=handler;
  return b;
}
function tag(value){
  return el("span",value,"tag "+(["block","pending","active","suspicious","unavailable","high"].includes(value)?"hot":["allow","normal","rolled_back"].includes(value)?"good":""));
}
function time(value){return new Date(value*1000).toLocaleString()}
function cards(fields){
  const node=el("div",null,"cards");
  for(const [key,value] of Object.entries(fields)){
    const item=el("section",key);
    item.append(el("strong",value));
    node.append(item);
  }
  return node;
}
function table(labels,rows,empty="No matching activity in the retained sample."){
  if(!rows.length)return el("section",empty);
  const wrapper=el("div",null,"sheet"), t=el("table");
  const head=t.createTHead().insertRow();
  for(const label of labels)head.append(el("th",label));
  const body=t.createTBody();
  for(const values of rows){
    const row=body.insertRow();
    for(const val of values){
      const td=row.insertCell();
      if(val instanceof Node)td.append(val);else td.textContent=val??"—";
    }
  }
  wrapper.append(t);
  return wrapper;
}
const pairs=items=>table(["Setting","Value"],Object.entries(items).map(([k,v])=>[k.replaceAll("_"," "),v]));
async function api(body){
  if(!token)throw Error("Open the full private link printed by paxarc dashboard.");
  const headers={Authorization:"Bearer "+token};
  const res=await fetch(body?"/control":"/state",body?{method:"POST",headers:{...headers,"Content-Type":"application/json"},body:JSON.stringify(body)}:{headers});
  const result=await res.json();
  if(!res.ok)throw Error(result.error||"Session unavailable. Reopen the private link.");
  return result;
}
const showError=e=>$("#notice").textContent=e.message;
function modal(title,content,actions){
  const panel=$("#panel"),buttons=el("div",null,"actions");
  buttons.append(button("Close",()=>$("dialog").close()),...actions);
  panel.replaceChildren(el("h2",title),...content,buttons);
  if(!$("dialog").open)$("dialog").showModal();
}
async function change(data){
  if(sending)return;
  sending=true;
  try{
    await api(data);
    $("dialog").close();
    $("#notice").textContent="Saved. Check the result in History.";
    await refresh(true);
  }catch(err){$("dialog").close();showError(err)}
  finally{sending=false}
}
async function preview(id,cap=null,pause=false){
  try{
    const p=await api({op:"preview",id,cap,pause});
    const text=p.cap?"Up to "+p.cap+" attempts per window":"Pause this operation";
    const widgets=[el("p",p.operation+" · "+p.state+" · Policy v"+p.current_version),
      el("p",text+" for one account for "+p.ttl+" seconds. Authorization still applies."),
      cards({"Would stop":p.would_block,"Past successes affected":p.successful}),
      el("p","Based on "+p.events+" retained attempts. Check authorized jobs separately. This preview cannot determine intent.")];
    const operation={id,version:p.current_version};
    const actions=[];
    if(p.state==="pending"){
      const label=el("label","Optional temporary cap per window"), input=el("input");
      input.type="number";input.min=1;input.max=100000;input.placeholder="Blank for a full pause";input.value=p.cap??"";
      const approve=button(p.cap?"Approve cap":"Approve pause",()=>change({...operation,op:"approve",cap:p.cap,pause:!p.cap}),"primary");
      input.oninput=()=>approve.disabled=true;
      label.append(input);
      widgets.push(label);
      actions.push(button("Preview",()=>{if(input.reportValidity())preview(id,input.value?Number(input.value):null,!input.value)}),button("Reject",()=>change({...operation,op:"reject"})),approve);
    }else{
      widgets.push(el("h2","Observed during restriction"),pairs(p.outcomes));
      if(p.state==="active")actions.push(button("Roll back",()=>change({...operation,op:"rollback"}),"primary"));
    }
    modal("Incident #"+id,widgets,actions);
  }catch(e){$("dialog").close();showError(e)}
}
function edit(operation="", value=null){
  const version=state.status.version;
  const label=el("label","Operation"), name=el("input"), limit=el("input"), count=el("label","Attempts per account per window");
  name.required=true;name.pattern="[A-Za-z0-9][A-Za-z0-9_.\\-]{0,63}";name.value=operation;name.readOnly=!!operation;
  limit.required=true;limit.type="number";limit.min=1;limit.max=100000;limit.value=value??"";
  label.append(name);count.append(limit);
  const save=cap=>change({op:"set",id:0,operation:name.value,cap,version});
  const actions=[button("Apply limit",()=>{if($("#panel").reportValidity())save(Number(limit.value))},"primary")];
  if(operation)actions.unshift(button("Remove limit",()=>save(null)));
  modal("Persistent operation limit",[el("p","Applies to each account across all tenants until you change it. Version "+version+"."),label,count],actions);
}
function investigations(list){
  const results=el("div");
  for(const a of list){
    const row=el("section"),f=a.evidence;
    row.append(el("h2","Event #"+a.event_id+" · "+a.provider),tag(a.label),
     el("p","Severity "+(a.severity||"pending")+" · "+time(a.created)),
     el("p",a.explanation||"Waiting for a reviewer."),
     el("p",f.successes+" successful out of "+f.attempts+" attempts. "+f.blocks+" blocked. "+f.prior_windows+" prior windows with a mean of "+f.average_successes+" successes."),
     el("p","Suggestion — "+(a.cap?"limit to "+a.cap+" per window":a.recommendation||"pending")));
    if(a.incident_id)row.append(button("Inspect incident #"+a.incident_id,()=>preview(a.incident_id,a.cap)));
    results.append(row);
  }
  if(!list.length)results.append(el("section","No reviews here yet. Run paxarc supervise --once --propose in the same workspace."));
  return results;
}
function render(){
  const {status:s,settings:c,events,incidents,history:changes,analyses,storage,rules}=state;
  const node=$("#view"), append=(...items)=>node.append(...items);
  const scroll=node.querySelector(".sheet")?.scrollLeft;
  node.replaceChildren();
  $("h1").textContent=current;
  $("#mode").textContent=c.mode+" · "+s.mode+" · Policy v"+s.version;
  for(const tab of document.querySelectorAll("nav button")){
    if(tab.textContent===current)tab.setAttribute("aria-current","page");
    else tab.removeAttribute("aria-current");
  }
  const traffic=n=>table(["Time","Operation","Status","Decision","Reason","Version"],events.slice(0,n).map(e=>[time(e.timestamp),e.operation,e.status,tag(e.action),e.reason,e.version]),"Waiting for scoped activity. Connect an app to the same workspace.");
  const cases=rows=>table(["ID","Operation","Reason","State","Successes","Inspect"],rows.map(i=>[i.id,i.operation,i.reason,tag(i.state),i.count,button("Review",()=>preview(i.id))]));
  switch(current){
    case "Overview":
      append(cards({"Retained requests":s.events,"Pending review":s.pending,"Active restrictions":s.active,"Recent blocks":events.filter(e=>e.action==="block").length}),
       el("p","Recent blocks count the latest "+events.length+" events. Settings describe this workspace. Running apps may use different overrides."),
       el("h2","Recent incidents"),cases(incidents.slice(0,4)),el("h2","Recent traffic"),traffic(8));break;
    case "Live traffic":append(el("p","The latest 100 scoped events. Updates every three seconds."),traffic(100));break;
    case "Incidents":append(cases(incidents));break;
    case "Investigations":case "Recommendations":
      append(el("p","Generated explanations can be inaccurate. Compare the evidence with authorized activity before acting."),el("h2",current==="Investigations"?"Recent window reviews":"Suggested restrictions"),investigations(analyses.filter(a=>current==="Investigations"||["hold","limit"].includes(a.recommendation))));break;
    case "Rules":
      append(button("Add operation limit",()=>edit(),"primary"),table(["Operation","Scope","Cap","Version","Change"],rules.map(r=>[r.operation,r.level,r.cap,r.version,r.level==="operation"?button("Edit",()=>edit(r.operation,r.cap)):"SDK"])),
        el("h2","Active temporary restrictions"),cases(incidents.filter(i=>i.state==="active")));break;
    case "History":
      append(table(["Time","Action","Operation","Version","Previous cap","Cap","Inspect"],changes.map(r=>[time(r.timestamp),r.action,r.operation,r.version,r.previous_cap,r.cap,r.incident_id?button("Inspect",()=>preview(r.incident_id)):r.scoped?"CLI":r.action==="limit"?button("Undo",()=>modal("Undo change #"+r.id,[el("p","Restore "+r.operation+" to "+(r.previous_cap??"no cap")+"?")],[button("Restore",()=>change({op:"undo",id:r.id,version:s.version}),"primary")])):null])));break;
    case "Models":
      append(el("p","Configure providers through settings.json and private environment variables. Use paxarc doctor --connect for one synthetic check."),
        cards({"Recent reviews":analyses.length,"Unavailable":analyses.filter(a=>a.label==="unavailable").length}),
        pairs({provider:c.provider,model:c.model,local_only:c.local_only,inline:c.inline,action:c.action,fallback:c.fallback,latency_ms:c.latency_ms,calls:c.calls,max_tokens:c.max_tokens,budget:c.budget,cost_per_call:c.cost_per_call}));break;
    case "Settings":append(el("p","Read from the operator workspace at startup. Restart the app and console after changing settings."),pairs({profile:c.profile,guard:c.mode,incident_mode:s.mode,window_seconds:s.window,threshold:s.threshold,hold_seconds:s.ttl,retention_seconds:s.retention,database_bytes:storage.bytes,ceiling_mb:storage.max_mb,storage_schema:storage.schema}));break;
  }
  if(scroll && node.querySelector(".sheet"))node.querySelector(".sheet").scrollLeft=scroll;
}
async function refresh(force=false){
  if(loading || (!force && (paused||$("dialog").open||document.hidden)))return;
  loading=true;
  try{state=await api();render()}catch(err){showError(err)}
  finally{loading=false}
}
for(const name of pages)$("nav").append(button(name,()=>{current=name;if(state)render()}));
$("#panel").onsubmit=e=>e.preventDefault();
$("#sync").onclick=()=>{paused=!paused;$("#sync").textContent=paused?"Resume updates":"Pause updates";if(!paused)refresh()};
refresh(true);
setInterval(()=>refresh(),3000);
