"use strict";
const token = document.querySelector('meta[name="demo-token"]').content;
const byId = id => document.getElementById(id);
let selected = "alpha", scenario = "purchase", busy = false;
const text = (id, value) => { byId(id).textContent = value; };
const labels = {ready: "Ready to queue", queued: "Queued, not sent", suppressed: "Suppressed", simulated_sent: "Simulated send"};
function money(amount, currency="USD") { return new Intl.NumberFormat("en-US", {style:"currency", currency}).format(amount/100); }
function render(data) {
  selected = data.selected; scenario = data.scenario;
  const app = data.apps[selected];
  text("description", data.description); text("scope", selected);
  text("event-count", app.events.length); text("receipt-count", app.receipts + " distinct source IDs recorded");
  text("user", app.user || "Unresolved"); text("consent", app.consent ? "Consent on" : "Consent revoked");
  text("sent", app.sent);
  const usd = app.revenue.USD || {total_minor:0, attributed_minor:0};
  text("revenue", money(usd.attributed_minor)); text("revenue-total", "of " + money(usd.total_minor) + " synthetic purchases");
  text("intent-state", labels[app.state]); byId("intent-state").dataset.state = app.state;
  for(const name of ["alpha","beta"]) text(name+"-state", labels[data.apps[name].state]);
  document.querySelectorAll("[data-app]").forEach(button=>button.setAttribute("aria-pressed", String(button.dataset.app===selected)));
  document.querySelectorAll("[data-scenario]").forEach(button=>button.setAttribute("aria-pressed", String(button.dataset.scenario===scenario)));
  document.querySelectorAll("[data-action]").forEach(button=>button.hidden=!app.controls[button.dataset.action]);
  const timeline = byId("timeline"); timeline.replaceChildren();
  for(const event of app.history){ const item=document.createElement("article"); item.className="event"; const h=document.createElement("h3"), p=document.createElement("p"); h.textContent=event.title; p.textContent=event.detail; item.append(h,p); timeline.append(item); }
  text("receipt", JSON.stringify(app.intents[0]?.receipt || {state:"no delivery receipt"},null,2));
  const events=byId("events"); events.replaceChildren();
  for(const event of app.events){const row=document.createElement("tr"); for(const value of [event.id,event.kind,event.channel || event.order || "—",data.now-event.at]){const cell=document.createElement("td");cell.textContent=value;row.append(cell);}events.append(row);}
  const result=app.attribution[0];byId("attribution-empty").hidden=Boolean(result);byId("attribution-result").hidden=!result;
  if(result){
    const click=app.events.find(e=>e.id===result.considered_click), purchase=app.events.find(e=>e.kind==="purchase" && e.order===result.order);
    text("attribution-label",result.attributed?"Attributed to CRM":"Not attributed");
    document.querySelector(".outcome").dataset.attributed=String(result.attributed);
    text("order-amount",money(result.amount_minor,result.currency)); text("order",result.order);
    text("click",click?click.id+" · "+click.channel:"No prior click");
    text("click-age",click?((purchase.at-click.at)/3600).toFixed(2)+" hours":"—");
    text("click-window",click?(click.channel==="push"?"24 hours":"72 hours"):"—");
    text("credited-campaign",result.campaign || "None");
    text("reason",result.attributed?"The last prior click is inside its channel window. Credit is assigned by this policy, not proof of incremental sales.":"The last push click is outside its 24-hour window. The older email click is not used as a fallback, even though its 72-hour window is still open.");
  }
  const inspection=app.inspection;
  text("inspection",!inspection?"Inspect the selected app. Alpha has a fresh synthetic snapshot; Beta's snapshot is stale.":inspection.state==="healthy"?"Alpha: fresh snapshot, relay running, lag 4 seconds. Read-only evidence; no repair permission.":"Beta: snapshot outside the 300-second freshness limit. No healthy verdict, no repair permission.");
}
async function request(action, extra={}) {
  if(busy)return; busy=true;byId("error").hidden=true;
  document.querySelectorAll("button").forEach(button=>button.disabled=true);
  try{
    const options={headers:{"X-Demo-Token":token}};
    if(action){options.method="POST";options.headers["Content-Type"]="application/json";options.body=JSON.stringify({action,...(action!=="reset"?{app:selected}:{}),...extra});}
    const response=await fetch(action?"/api/action":"/api/state",options);const data=await response.json();if(!response.ok)throw new Error(data.error||"Request failed");render(data);
  }catch(error){text("error",error.message);byId("error").hidden=false;}finally{busy=false;document.querySelectorAll("button").forEach(button=>button.disabled=false);}
}
document.querySelectorAll("[data-action]").forEach(button=>button.addEventListener("click",()=>request(button.dataset.action)));
document.querySelectorAll("[data-app]").forEach(button=>button.addEventListener("click",()=>request("select",{app:button.dataset.app})));
document.querySelectorAll("[data-scenario]").forEach(button=>button.addEventListener("click",()=>request("reset",{scenario:button.dataset.scenario})));
byId("reset").addEventListener("click",()=>request("reset",{scenario}));
request();
