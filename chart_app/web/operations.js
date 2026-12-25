import { App } from "@modelcontextprotocol/ext-apps";
const app = new App({name:"Groundhog Operations", version:"1"}, {});
const refresh = document.querySelector("#refresh"), stamp = document.querySelector("#time");
const names = ["Stocks and Bitcoin","Weekend Bitcoin","Garmin","Weekly fitness","Monthly fitness","Journal review","Calendar reminders","Media processing","Search indexing","Telegram delivery"];
function put(parent,tag,text,cls=""){
  const e=document.createElement(tag); e.textContent=text??""; e.className=cls; parent.append(e); return e;
}
const date = s => s ? s.slice(5,16).replace("T"," ") : "—";
function render(response){
  const data=response.structuredContent;
  if (!data || response.isError) { stamp.textContent="Could not read status. Try refreshing."; return; }
  stamp.textContent="Phoenix time · Updated "+date(data.asOf)+" · Read only";
  const main=document.querySelector("main");
  const expanded=new Set([...main.querySelectorAll("details[open]")].map(d=>d.id));
  main.replaceChildren();
  if(data.busy)put(main,"p","Database busy. Prices and queues unavailable.","warn");
  else {
    put(main,"h2","Latest data and queues");
    const grid=put(main,"div","","tiles");
    for(const a of [...data.datasets,...data.queues]){
      const box=put(grid,"article");
      put(box,"div",a.name);
      put(box,"b",a.count==null ? (a.date??"Missing")+(a.stale?" · stale":"") :
        a.count+(a.minutes!=null?" · oldest "+Math.max(0,a.minutes)+"m":""),
        a.stale||a.count>0?"warn":"");
    }
  }
  put(main,"h2","Workloads · select for run history");
  data.jobs.forEach((job,i)=>{
    const d=put(main,"details"); d.id=job.name; d.open=expanded.has(d.id);
    const summary=put(d,"summary"), line=put(summary,"span","","line");
    const name=put(line,"strong",names[i]??job.name);
    name.title=job.trigger;
    const state=job.state;
    put(line,"b",state==="untracked"?"No recorded run":state,state==="succeeded"?"": ["running","untracked"].includes(state)?"neutral":"warn");
    put(summary,"small","Last success "+date(job.success)+"   ·   "+(job.next?"Next planned "+date(job.next):["On upload","After progress or manual","Every 30 seconds"][i-7]));
    put(d,"p",job.trigger);
    if(!job.history.length){put(d,"p","No attempt recorded since tracking began.");return;}
    const table=put(put(d,"div","","scroll"),"table"), head=put(table,"tr");
    for(const label of ["Started","Result","Attempt","Records","Duration","Lock wait","Error"])put(head,"th",label);
    const ms=n=>n==null?"—":n+" ms";
    for(const h of job.history){
      const row=put(table,"tr");
      for(const v of [date(h.started),h.status,h.attempt,h.records,ms(h.elapsed_ms),ms(h.lock_wait_ms),h.error_type])put(row,"td",v??"—");
    }
  });
}
app.ontoolresult=r=>r.structuredContent?.launch ? refresh.onclick() : render(r);
refresh.onclick=async()=>{
  refresh.disabled=true;
  try {render(await app.callServerTool({name:"show_operations",arguments:{}}));}
  catch { stamp.textContent="Refresh failed. Reopen Operations."; }
  finally {refresh.disabled=false;}
};
app.connect().then(()=>{refresh.disabled=false;});
