const $ = (id) => document.getElementById(id);
function setValue(id,value){const el=$(id);if(!el)return;el.value=value;if(el.dataset.nxMounted==='1'&&window.NexusResourceSelect)window.NexusResourceSelect.refresh(el);}
let selectedGuild = null;
let currentConfig = null;
let toastTimer;
let moduleToggleBusy = false;
const boolIds = ["enabled","invite_links","all_links","spam","mention_spam","excessive_caps","emoji_spam","blacklist_enabled","notify_user","log_actions"];
const numberIds = ["max_mentions","caps_percent","emoji_limit","spam_message_limit","spam_window_seconds","warning_threshold","timeout_minutes"];
const channelOptions = (channels, includeCategories=false) => channels.filter(c => c.type === "text" || (includeCategories && c.type === "category"));
function toast(message){const el=$("toast");if(!el){console.warn("[NEXUS dashboard] Toast element is missing:",message);return;}el.textContent=message;el.classList.add("show");clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.classList.remove("show"),3500);}
function setOptions(id, items, placeholder, selected=null){
  const el=$(id); if(!el)return;
  const old=selected ?? el.value;
  el.innerHTML="";
  const empty=document.createElement("option");empty.value="";empty.textContent=placeholder;el.append(empty);
  for(const item of items){const opt=document.createElement("option");opt.value=item.id;opt.textContent=item.name;el.append(opt);}
  if(old && [...el.options].some(o=>o.value===String(old)))el.value=String(old);
}
function setMultiOptions(id, items, selected=[]){
  const el=$(id); if(!el)return;
  el.innerHTML="";
  for(const item of items){const opt=document.createElement("option");opt.value=item.id;opt.textContent=item.name;opt.selected=selected.map(String).includes(String(item.id));el.append(opt);}
}
function renderMultiSelect(id){
  const select=$(id), options=$(id+"-options"), summary=$(id+"-summary");
  if(!select||!options||!summary)return;
  select.hidden=true;
  select.setAttribute("aria-hidden","true");
  select.style.setProperty("display","none","important");
  options.innerHTML="";
  const type=select.dataset.createResource;
  if(type==="role"||type==="channel"){
    const create=document.createElement("button");create.type="button";create.textContent="＋ Create a new "+type;
    create.style.cssText="display:block;width:100%;margin:0 0 8px;padding:10px;border:1px solid var(--line);border-radius:6px;background:var(--panel);color:var(--accent,#91d0c4);font:inherit;font-weight:700;text-align:left;cursor:pointer";
    create.addEventListener("click",()=>createDashboardResource(id,type));
    options.append(create);
  }
  const search=document.createElement("input");search.type="search";search.placeholder="Search roles or channels…";search.setAttribute("aria-label","Search roles or channels");search.style.cssText="width:100%;box-sizing:border-box;margin-bottom:7px;padding:8px 9px;border:1px solid var(--line);border-radius:6px;background:var(--panel);color:var(--text);font:inherit";options.append(search);
  for(const option of select.options){
    const label=document.createElement("label"), checkbox=document.createElement("input");
    checkbox.type="checkbox";checkbox.checked=option.selected;
    checkbox.addEventListener("change",()=>{
      option.selected=checkbox.checked;
      select.dispatchEvent(new Event("change",{bubbles:true}));
      updateMultiSummary(id);
    });
    const text=document.createElement("span");text.textContent=option.textContent;
    label.dataset.search=(option.textContent+" "+option.value).toLowerCase();
    label.append(checkbox,text);options.append(label);
  }
  search.addEventListener("input",()=>{const q=search.value.trim().toLowerCase();for(const label of options.querySelectorAll("label"))label.hidden=!label.dataset.search.includes(q);});
  updateMultiSummary(id);
}
async function createDashboardResource(id,type){
  if(!selectedGuild){toast("Choose a server first.");return;}
  const raw=prompt("Name the new "+type+":");
  if(raw===null)return;
  const name=raw.trim().replace(/\\s+/g,"-").toLowerCase();
  if(!name){toast("Enter a name first.");return;}
  try{
    const selected=[...($(id)?.selectedOptions||[])].map(option=>option.value);
    const created=await api(`/api/dashboard/guilds/${encodeURIComponent(selectedGuild)}/resources`,{
      method:"POST",body:JSON.stringify({type,field:id,name})
    });
    const refreshed=await api(`/api/dashboard/guilds/${encodeURIComponent(selectedGuild)}/config`);
    currentConfig=refreshed;
    refreshResourceDropdowns(refreshed);
    const target=$(id);
    if(target?.multiple){
      const keep=new Set([...selected,String(created.resource.id)]);
      [...target.options].forEach(option=>option.selected=keep.has(option.value));
      renderMultiSelect(id);
    }else if(target){
      target.value=String(created.resource.id);
      window.NexusResourceSelect?.refresh(target);
    }
    toast("Created "+type+": "+created.resource.name);
  }catch(error){toast(error.message);}
}
function updateMultiSummary(id){
  const select=$(id),summary=$(id+"-summary");if(!select||!summary)return;
  const total=[...select.selectedOptions].filter(o=>!o.value.startsWith("__create_new_")).length;
  summary.textContent=total?String(total)+" selected":"Choose...";
}
function registerResourceDropdown(id,type){
  const el=$(id);if(!el)return;
  el.dataset.createResource=type;
  el.dataset.resourceKind=type;
}
function syncResourcePicker(id){
  const el=$(id);
  if(!el||el.multiple)return;
  if(window.NexusResourceSelect){
    if(el.dataset.nxMounted==="1")window.NexusResourceSelect.refresh(el);
    else window.NexusResourceSelect.mount(el);
  }
}
function refreshResourceDropdowns(data){
  const channels=channelOptions(data.channels||[]);
  const categories=(data.channels||[]).filter(channel=>channel.type==="category");
  const roles=data.roles||[];
  const channelIds=["am-log_channel_id","tk-panel_channel_id","tk-log_channel_id","wl-channel_id","lg-channel_id","cm-suggestion_channel_id","sc-alert_channel_id"];
  for(const id of channelIds){
    const el=$(id),old=el?.value;
    setOptions(id,channels,"Select a channel",old);
    registerResourceDropdown(id,"channel");
    syncResourcePicker(id);
  }
  setOptions("vf-channel_id",channelOptions((data.channels||[]).filter(channel=>channel.type==="text")),"Select a verification channel",$("vf-channel_id")?.value||"");
  registerResourceDropdown("vf-channel_id","channel");
  syncResourcePicker("vf-channel_id");
  const voiceChannels=(data.channels||[]).filter(c=>c.type==="voice");
  setOptions("vc-hub_channel_id",voiceChannels,"Select a voice channel",data.voice?.hub_channel_id||"");
  registerResourceDropdown("vc-hub_channel_id","voice");
  syncResourcePicker("vc-hub_channel_id");
  const category=$("tk-category_id"),oldCategory=category?.value;
  setOptions("tk-category_id",categories,"Select a category",oldCategory);
  registerResourceDropdown("tk-category_id","category");
  syncResourcePicker("tk-category_id");
  const staff=$("tk-staff_role_id"),oldStaff=staff?.value;
  setOptions("tk-staff_role_id",roles,"Select a staff role",oldStaff);
  registerResourceDropdown("tk-staff_role_id","role");
  syncResourcePicker("tk-staff_role_id");
  for(const [id,label] of [["vf-verified_role_id","Select verified role"],["vf-unverified_role_id","Select unverified role"]]){
    const el=$(id),old=el?.value;
    setOptions(id,roles,label,old);
    registerResourceDropdown(id,"role");
    syncResourcePicker(id);
  }
  for(const [id,type] of [["am-exempt_role_ids","role"],["am-exempt_channel_ids","channel"],["wl-pinned_channel_ids","channel"],["rl-auto_role_ids","role"],["gn-allowed_bot_roles","role"]]){
    const el=$(id),selected=[...(el?.selectedOptions||[])].map(option=>option.value).filter(value=>!value.startsWith("__create_new_"));
    const source=type==="role"?roles:channels;
    setMultiOptions(id,source,selected);
    registerResourceDropdown(id,type);
    renderMultiSelect(id);
  }
}

async function api(url, options={}){
  let response;
  try{
    response=await fetch(url,{credentials:"same-origin",...options,headers:{"Content-Type":"application/json",...(options.headers||{})}});
  }catch(error){
    throw new Error("NEXUS could not reach the dashboard service. Check your connection and try again.");
  }
  if(response.status===401){showLogin();throw new Error("Your sign-in expired. Sign in with Discord again.");}
  const raw=await response.text();
  let data={};
  if(raw){
    try{data=JSON.parse(raw);}
    catch{data={detail:raw.slice(0,240)};}
  }
  if(!response.ok){
    const detail=data.detail||data.error||`Request failed (${response.status})`;
    throw new Error(typeof detail==="string"?detail:`Request failed (${response.status})`);
  }
  return data;
}
function showLogin(){
  // Authenticate before displaying dashboard content; the encrypted cookie remembers this browser.
  window.location.replace("/auth/discord/login");
}
function showApp(user){
  $("welcome").classList.add("hidden");$("app").classList.remove("hidden");$("logout").classList.remove("hidden");
  if($("username"))$("username").textContent=user.global_name||user.username;
  $("avatar").src=user.avatar_url||"";
}
async function init(){
  try{
    const me=await api("/api/dashboard/me");
    showApp(me.user);
    const data=await api("/api/dashboard/guilds");
    const select=$("guild-select");select.innerHTML="";
    if(!data.guilds.length){
      select.innerHTML='<option value="">No servers found</option>';
      if($("guild-status"))$("guild-status").textContent="NEXUS is not installed in any server you manage yet.";
      return;
    }
    for(const guild of data.guilds){
      const opt=document.createElement("option");opt.value=guild.id;opt.textContent=guild.name;select.append(opt);
    }
    select.addEventListener("change",()=>selectGuild(select.value,data.guilds));
    if($("guild-status"))$("guild-status").textContent= "Found " + data.guilds.length + " server(s) where NEXUS is installed.";
    await selectGuild(select.value,data.guilds);
  }catch(error){
    if(error.message!=="Please sign in with Discord."){
      if($("guild-status"))$("guild-status").textContent= "Could not load servers: " + error.message;
      const select=$("guild-select");
      if(select)select.innerHTML='<option value="">Server list unavailable</option>';
      toast(error.message);
    }
  }
}
async function selectGuild(id, guilds){
  selectedGuild=id;currentConfig=null;
  const guild=(guilds||[]).find(g=>g.id===id);
  $("dashboard-content").classList.add("hidden");
  if(!guild)return;
  if($("guild-status"))$("guild-status").textContent="Loading server settings…";
  try{
    const loaded=await api(`/api/dashboard/guilds/${encodeURIComponent(id)}/config`);
    if(selectedGuild!==id)return;
    currentConfig=loaded;
    if($("guild-status"))$("guild-status").textContent=`Connected to ${currentConfig.guild.name}`;
    populate(currentConfig);
    $("dashboard-content").classList.remove("hidden");
  }catch(error){if($("guild-status"))$("guild-status").textContent=error.message;toast(error.message);}
}
function setModuleUi(enabled){
  document.querySelectorAll(".save").forEach(el=>{el.disabled=!enabled;});
  document.querySelectorAll(".tab").forEach(el=>{el.disabled=false;});
  document.querySelectorAll(".tab-panel").forEach(el=>el.classList.toggle("module-disabled",!enabled));
  if($("module-status"))$("module-status").textContent=enabled
    ? "SERVER MANAGEMENT is active. Its slash commands are available in this server."
    : "SERVER MANAGEMENT is off. Only /help is available in this server.";
}
function populate(data){
  renderFeatures(data.features);
  $("feature-status").textContent="";
  const am=data.automod||{},tk=data.tickets||{},wl=data.welcome||{};
  const serverName=data.guild?.name||"Your server";
  const identity=data.server_management_identity||{};
  if($("sm-display-name"))setValue("sm-display-name",(identity.display_name==="Server Management"&&!identity.avatar_url)?"":(identity.display_name||""));
  if($("sm-avatar-file"))setValue("sm-avatar-file","");
  if($("sm-avatar-url"))setValue("sm-avatar-url","");
  if($("sm-avatar-preview")){const savedAvatar=identity.avatar_url||"";if(savedAvatar){$("sm-avatar-preview").src=savedAvatar;$("sm-avatar-preview").hidden=false;}else{$("sm-avatar-preview").hidden=true;$("sm-avatar-preview").removeAttribute("src");}}
  if($("sm-avatar-placeholder"))if($("sm-avatar-placeholder"))$("sm-avatar-placeholder").textContent=(identity.avatar_url||"")?"A profile picture is saved. Choose a file to replace it.":"No profile picture saved.";
  if($("sidebar-server-name"))$("sidebar-server-name").textContent=serverName;
  if($("server-avatar"))$("server-avatar").textContent=serverName.slice(0,1).toUpperCase();
  if($("overview-server-title"))$("overview-server-title").textContent=serverName;
  if($("overview-automod"))if($("overview-automod"))$("overview-automod").textContent=am.enabled?"Protection enabled":"Not enabled";
  if($("overview-tickets"))if($("overview-tickets"))$("overview-tickets").textContent=tk.enabled?"Ticket system enabled":"Not enabled";
  if($("overview-welcome"))if($("overview-welcome"))$("overview-welcome").textContent=wl.channel_id?"Welcome channel configured":"Not configured";
  if($("overview-logs"))if($("overview-logs"))$("overview-logs").textContent=(data.logs||{}).channel_id?"Log channel configured":"Not configured";
  if($("overview-module-state"))$("overview-module-state").textContent=(data.modules||{}).server_management
    ? "SERVER MANAGEMENT is enabled. Its commands should be available in this server."
    : "SERVER MANAGEMENT is disabled. Only /help is available in this server.";
  const moduleToggle=$("module-server_management");
  moduleToggle.checked=!!(data.modules||{}).server_management;
  setModuleUi(moduleToggle.checked);
  const moduleSync=data.module_sync||{};
  moduleToggle.disabled=moduleSync.state==="pending";
  if(moduleSync.state==="pending"){
    if($("module-status"))$("module-status").textContent=moduleSync.enabled
      ? "Enabled in settings. Discord is still publishing commands…"
      : "Disabled in settings. Discord is still removing commands…";
  }else if(moduleSync.state==="failed"){
    if($("module-status"))$("module-status").textContent="The last Discord command update failed. Check the Render logs.";
  }
  for(const key of boolIds){const el=$(`am-${key}`);if(el)el.checked=!!am[key];}
  for(const key of numberIds){const el=$(`am-${key}`);if(el)el.value=am[key]??"";}
  setValue("am-action",am.action||"delete_warn");
  const channels=channelOptions(data.channels||[]);
  const categories=channelOptions(data.channels||[],true).filter(c=>c.type==="category");
  const roles=data.roles||[];
  setMultiOptions("am-exempt_role_ids",roles,am.exempt_role_ids||[]);
  setMultiOptions("am-exempt_channel_ids",channels,am.exempt_channel_ids||[]);
  setValue("am-blacklist_words",(data.blacklist_words||[]).join("\n"));
  refreshResourceDropdowns(data);
  setValue("am-log_channel_id",am.log_channel_id||"");
  $("tk-enabled").checked=!!tk.enabled;
  setValue("tk-panel_channel_id",tk.panel_channel_id||"");
  setValue("tk-category_id",tk.category_id||"");
  setValue("tk-staff_role_id",tk.staff_role_id||"");
  setValue("tk-log_channel_id",tk.log_channel_id||"");
  setValue("tk-max_open_per_user",tk.max_open_per_user??3);
  setValue("tk-title",tk.title||"Support Tickets");
  setValue("tk-description",tk.description||"");
  setValue("tk-topics",(tk.topics||[]).join("\n"));
  $("wl-enabled").checked=!!wl.enabled;
  setValue("wl-channel_id",wl.channel_id||"");
  const welcomeTextChannels=channelOptions((data.channels||[]).filter(channel=>channel.type==="text"));
  setMultiOptions("wl-pinned_channel_ids",welcomeTextChannels,wl.pinned_channels||[]);
  registerResourceDropdown("wl-pinned_channel_ids","channel");
  renderMultiSelect("wl-pinned_channel_ids");
  setValue("wl-message",wl.message||"Welcome {user} to {server}!");
  $("wl-image_enabled").checked=wl.image_enabled!==false;
  setValue("wl-banner_url",wl.banner_url||"");
  $("lg-enabled").checked=data.logs?.enabled!==false;
  setValue("lg-channel_id",data.logs?.channel_id||"");
  setValue("cm-suggestion_channel_id",data.community?.suggestion_channel_id||"");
  setValue("sc-alert_channel_id",data.security?.alert_channel_id||"");
  setValue("sc-ban_message",data.security?.ban_message||"You have been banned from {server}.\\nReason: {reason}");
  const vf=data.verification||{};
  $("vf-enabled").checked=!!vf.enabled;
  setValue("vf-channel_id",vf.channel_id||"");
  setValue("vf-verified_role_id",vf.verified_role_id||"");
  setValue("vf-unverified_role_id",vf.unverified_role_id||"");
  setValue("vf-max_attempts",String(vf.max_attempts||3));
  $("vf-nickname_enabled").checked=!!vf.nickname_enabled;
  setValue("vf-nickname_prompt",vf.nickname_prompt||"What would you like your server nickname to be?");
  renderVerificationQuestions(vf.questions||[]);

  setMultiOptions("rl-auto_role_ids",roles,data.roles_settings?.auto_role_ids||[]);
  registerResourceDropdown("rl-auto_role_ids","role");
  setMultiOptions("gn-allowed_bot_roles",roles,data.general?.allowed_bot_roles||[]);
  registerResourceDropdown("gn-allowed_bot_roles","role");
  renderMultiSelect("gn-allowed_bot_roles");
  renderMultiSelect("rl-auto_role_ids");
  renderSetupChecklist(data);
  renderBotPermissions(data);
}
function renderSetupChecklist(data){
  const host=$("setup-checklist-items"),progress=$("setup-progress");
  if(!host||!progress)return;
  const am=data.automod||{},tk=data.tickets||{},wl=data.welcome||{},logs=data.logs||{};
  const moduleOn=!!data.modules?.server_management;
  const tasks=[
    {title:"Turn on Server Management",description:"Publish this module's server commands so its tools are available in Discord.",done:moduleOn,tab:"overview",doneText:"Module is enabled."},
    {title:"Choose AutoMod protection",description:am.enabled?"AutoMod is active. Review its filters and exemptions.":"Enable AutoMod when you're ready to filter spam, links, and unwanted messages.",done:!!am.enabled,tab:"automod",doneText:"AutoMod is enabled."},
    {title:"Finish ticket routing",description:!tk.enabled?"Ticket support is currently off; enable it when your team is ready.":tk.panel_channel_id?"Ticket panel destination is selected.":"Choose the channel where members should open support tickets.",done:!tk.enabled||!!tk.panel_channel_id,tab:"tickets",doneText:tk.enabled?"Ticket destination is configured.":"Ticket system is optional and currently off."},
    {title:"Set the welcome destination",description:!wl.enabled?"Welcome messages are off; enable them when you want to greet new members.":wl.channel_id?"New members have a welcome destination.":"Choose where NEXUS should greet new members.",done:!wl.enabled||!!wl.channel_id,tab:"welcome",doneText:wl.enabled?"Welcome channel is configured.":"Welcome messages are optional and currently off."},
    {title:"Choose a log channel",description:!logs.enabled?"Server logging is off; enable it when you want an event record.":logs.channel_id?"Server events have a log destination.":"Choose where moderation and server events should be recorded.",done:!logs.enabled||!!logs.channel_id,tab:"logs",doneText:logs.enabled?"Log channel is configured.":"Logging is optional and currently off."}
  ];
  const completed=tasks.filter(task=>task.done).length;
  progress.textContent=`${completed} / ${tasks.length} ready`;
  host.replaceChildren();
  for(const task of tasks){
    const row=document.createElement("div");row.className="setup-check-item"+(task.done?" complete":"");
    const mark=document.createElement("span");mark.className="setup-check-mark";mark.textContent=task.done?"✓":"•";
    const copy=document.createElement("div");copy.className="setup-check-copy";
    const title=document.createElement("strong");title.textContent=task.title;
    const description=document.createElement("small");description.textContent=task.done?task.doneText:task.description;
    copy.append(title,description);row.append(mark,copy);
    const go=document.createElement("button");go.type="button";go.className="setup-check-go";go.textContent="Open";
    go.addEventListener("click",()=>openTab(task.tab));
    row.append(go);host.append(row);
  }
}
function renderBotPermissions(data){
  const host=$("bot-permissions-list"),progress=$("permission-progress");
  if(!host||!progress)return;
  const permissions=data.bot_permissions||{};
  const definitions=[
    ["view_channel","View channels","Lets NEXUS see the channels where it is configured."],
    ["send_messages","Send messages","Needed for welcome posts, logs, ticket panels, and announcements."],
    ["read_message_history","Read message history","Needed to review context and create ticket transcripts."],
    ["manage_webhooks","Manage webhooks","Lets Server Management use its own display name and profile picture."],
    ["manage_channels","Manage channels","Needed to create and remove private ticket and temporary voice channels."],
    ["manage_roles","Manage roles","Needed for automatic roles and role-based tools. NEXUS must be above roles it assigns."],
    ["manage_messages","Manage messages","Needed for message cleanup and moderation actions."],
    ["moderate_members","Timeout members","Needed for timeout actions and some AutoMod responses."],
    ["kick_members","Kick members","Needed for kick actions."],
    ["ban_members","Ban members","Needed for ban actions."],
    ["manage_events","Manage events","Needed for creating and managing scheduled server events."],
    ["manage_guild","Manage server settings","Needed for some server-level configuration and event features."]
  ];
  const granted=definitions.filter(([key])=>permissions[key]).length;
  progress.textContent=`${granted} / ${definitions.length} available`;
  host.replaceChildren();
  for(const [key,title,description] of definitions){
    const ok=!!permissions[key],row=document.createElement("div");
    row.className="permission-item "+(ok?"granted":"missing");
    const state=document.createElement("span");state.className="permission-state";state.textContent=ok?"✓":"!";
    const copy=document.createElement("div"),name=document.createElement("strong"),detail=document.createElement("small");
    name.textContent=title;detail.textContent=ok?"Available to NEXUS. "+description:description;
    copy.append(name,detail);row.append(state,copy);host.append(row);
  }
}
function value(id){return $(id)?.value ?? "";}
function checked(id){return $(id).checked;}
function validateSection(section, values){
  const fail=(id,message)=>{
    const field=$(id);
    if(field){field.setCustomValidity(message);field.reportValidity();field.addEventListener("input",()=>field.setCustomValidity(""),{once:true});field.addEventListener("change",()=>field.setCustomValidity(""),{once:true});field.focus();}
    throw new Error(message);
  };
  if(section==="automod"){
    const limits={max_mentions:[1,25],caps_percent:[50,100],emoji_limit:[3,50],spam_message_limit:[3,30],spam_window_seconds:[2,60],warning_threshold:[2,20],timeout_minutes:[1,10080]};
    for(const [key,[min,max]] of Object.entries(limits)){
      const field=$(`am-${key}`),raw=field.value.trim(),number=Number(raw);
      if(!raw||!Number.isInteger(number)||number<min||number>max)fail(field.id,`${key.replaceAll("_"," ")} must be a whole number from ${min} to ${max}.`);
      values[key]=number;
    }
    if(values.blacklist_words.length>200)fail("am-blacklist_words","AutoMod can store up to 200 blocked phrases.");
    if(values.blacklist_words.some(word=>word.length>80))fail("am-blacklist_words","Each blocked phrase must be 80 characters or fewer.");
  }
  if(section==="tickets"){
    if(!values.title.trim())fail("tk-title","Give the ticket panel a title.");
    if(values.title.length>100)fail("tk-title","The ticket title must be 100 characters or fewer.");
    if(values.description.length>1000)fail("tk-description","The ticket description must be 1,000 characters or fewer.");
    if(!Number.isInteger(values.max_open_per_user)||values.max_open_per_user<1||values.max_open_per_user>10)fail("tk-max_open_per_user","Choose between 1 and 10 open tickets per member.");
    if(values.topics.length<1||values.topics.length>25)fail("tk-topics","Add between 1 and 25 ticket topics.");
    if(values.topics.some(topic=>topic.length>80))fail("tk-topics","Each ticket topic must be 80 characters or fewer.");
    if(new Set(values.topics.map(topic=>topic.toLocaleLowerCase())).size!==values.topics.length)fail("tk-topics","Remove duplicate ticket topics.");
  }
  if(section==="verification"){
    if(values.enabled&&!values.questions.length)fail("vf-questions-editor","Add at least one verification question.");
    if(values.questions.some(q=>!q.prompt||!q.answers.length))fail("vf-questions-editor","Every question needs a prompt and at least one accepted answer.");
    if(values.questions.some(q=>q.prompt.length>500||q.answers.some(a=>a.length>500)))fail("vf-questions-editor","Questions and answers must be 500 characters or fewer.");
  }
  if(section==="welcome"){
    if(!values.message.trim())fail("wl-message","Add a welcome message, or enter a short greeting.");
    if(values.banner_url){
      try{const url=new URL(values.banner_url);if(!["https:","http:"].includes(url.protocol))throw new Error();}
      catch{fail("wl-banner_url","Enter a complete image link beginning with https:// or http://.");}
    }
  }
  return values;
}

function renderVerificationQuestions(questions){
  const host=$("vf-questions-editor");if(!host)return;
  host.innerHTML="";
  const items=Array.isArray(questions)&&questions.length?questions:[{prompt:"",answers:[]}];
  items.forEach((item,index)=>{
    const card=document.createElement("div");
    card.className="panel";
    card.style.cssText="padding:16px;margin:12px 0;border:1px solid var(--line);";
    const heading=document.createElement("div");
    heading.style.cssText="display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:12px";
    const title=document.createElement("strong");title.textContent="Question "+(index+1);
    const remove=document.createElement("button");remove.type="button";remove.className="quiet";remove.textContent="Remove";
    remove.addEventListener("click",()=>{card.remove();renumberVerificationQuestions();});
    heading.append(title,remove);
    const promptLabel=document.createElement("label");promptLabel.textContent="Question shown to members";
    const prompt=document.createElement("textarea");prompt.dataset.vfPrompt="1";prompt.rows=2;prompt.maxLength=500;prompt.placeholder="Example: What is the name of this server?";prompt.value=item.prompt||"";
    promptLabel.append(prompt);
    const answersLabel=document.createElement("label");answersLabel.textContent="Accepted answers (one per line)";
    const answers=document.createElement("textarea");answers.dataset.vfAnswers="1";answers.rows=4;answers.placeholder="NEXUS\nNexus Community";answers.value=(item.answers||[]).join("\n");
    answersLabel.append(answers);
    card.append(heading,promptLabel,answersLabel);host.append(card);
  });
}
function renumberVerificationQuestions(){
  document.querySelectorAll("#vf-questions-editor .panel").forEach((card,index)=>{
    const title=card.querySelector("strong");if(title)title.textContent="Question "+(index+1);
  });
}
function readVerificationQuestions(){
  return [...document.querySelectorAll("#vf-questions-editor .panel")].map(card=>({
    prompt:card.querySelector("[data-vf-prompt]").value.trim(),
    answers:card.querySelector("[data-vf-answers]").value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean)
  })).filter(item=>item.prompt||item.answers.length);
}
async function save(section){
  if(!selectedGuild){toast("Choose a server before saving.");return;}
  const status=$(`${section}-status`);
  const button=document.querySelector(`[data-save="${section}"]`);
  if(button?.disabled)return;
  if(button){button.disabled=true;button.dataset.originalText=button.textContent;button.textContent="Saving…";}
  if(status)status.textContent="Checking your settings…";
  let values={};
  if(section==="automod"){
    for(const key of boolIds)values[key]=checked(`am-${key}`);
    for(const key of numberIds)values[key]=Number(value(`am-${key}`));
    values.action=value("am-action");
    values.log_channel_id=value("am-log_channel_id")||null;
    values.exempt_role_ids=[...$("am-exempt_role_ids").selectedOptions].map(o=>o.value);
    values.exempt_channel_ids=[...$("am-exempt_channel_ids").selectedOptions].map(o=>o.value);
    values.blacklist_words=$("am-blacklist_words").value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean);
  }else if(section==="tickets"){
    values={
      enabled:checked("tk-enabled"),panel_channel_id:value("tk-panel_channel_id")||null,
      category_id:value("tk-category_id")||null,staff_role_id:value("tk-staff_role_id")||null,
      log_channel_id:value("tk-log_channel_id")||null,max_open_per_user:Number(value("tk-max_open_per_user")),
      title:value("tk-title"),description:value("tk-description"),
      topics:value("tk-topics").split("\n").map(x=>x.trim()).filter(Boolean)
    };
  }else if(section==="welcome"){
    values={enabled:checked("wl-enabled"),channel_id:value("wl-channel_id")||null,pinned_channels:[...$("wl-pinned_channel_ids").selectedOptions].map(option=>option.value),message:value("wl-message"),image_enabled:checked("wl-image_enabled"),banner_url:value("wl-banner_url").trim()||null};
  }else if(section==="logs"){
    values={enabled:checked("lg-enabled"),channel_id:value("lg-channel_id")||null};
  }else if(section==="community"){
    values={suggestion_channel_id:value("cm-suggestion_channel_id")||null};
  }else if(section==="roles_settings"){
    values={auto_role_ids:[...$("rl-auto_role_ids").selectedOptions].map(option=>option.value)};
  }else if(section==="voice"){
    values={hub_channel_id:value("vc-hub_channel_id")||null};
  }else if(section==="security"){
    values={alert_channel_id:value("sc-alert_channel_id")||null,ban_message:value("sc-ban_message")};
  }else if(section==="verification"){
    values={enabled:checked("vf-enabled"),channel_id:value("vf-channel_id")||null,verified_role_id:value("vf-verified_role_id")||null,unverified_role_id:value("vf-unverified_role_id")||null,max_attempts:Number(value("vf-max_attempts")||3),questions:readVerificationQuestions(),nickname_enabled:checked("vf-nickname_enabled"),nickname_prompt:value("vf-nickname_prompt")||"What would you like your server nickname to be?"};
  }else if(section==="general"){
    values={allowed_bot_roles:[...$("gn-allowed_bot_roles").selectedOptions].map(option=>option.value)};
  }
  try{
    validateSection(section,values);
    if(status)status.textContent="Saving…";
    const result=await api(`/api/dashboard/guilds/${encodeURIComponent(selectedGuild)}/config`,{
      method:"PATCH",body:JSON.stringify({section,values})
    });
    if(status)status.textContent=result.warning?"Saved, but one follow-up needs attention":"All changes saved.";
    toast(result.warning||"Your settings were saved successfully.");
    currentConfig={...(currentConfig||{})};
    if(["tickets","automod","welcome","logs","community","roles_settings","voice","security","verification","general"].includes(section)){
      const guildAtSave=selectedGuild;
      try{
        const refreshed=await api(`/api/dashboard/guilds/${encodeURIComponent(guildAtSave)}/config`);
        if(selectedGuild===guildAtSave){
          currentConfig=refreshed;
          refreshResourceDropdowns(refreshed);
          renderSetupChecklist(refreshed);
          renderBotPermissions(refreshed);
          if($("overview-automod"))if($("overview-automod"))$("overview-automod").textContent=refreshed.automod?.enabled?"Protection enabled":"Not enabled";
          if($("overview-tickets"))if($("overview-tickets"))$("overview-tickets").textContent=refreshed.tickets?.enabled?"Ticket system enabled":"Not enabled";
          if($("overview-welcome"))if($("overview-welcome"))$("overview-welcome").textContent=refreshed.welcome?.channel_id?"Welcome channel configured":"Not configured";
          if($("overview-logs"))if($("overview-logs"))$("overview-logs").textContent=refreshed.logs?.channel_id?"Log channel configured":"Not configured";
        }
      }catch(refreshError){
        if(status)status.textContent="Saved successfully. The dashboard could not refresh its latest values; reload this page to verify.";
        toast("Your changes were saved, but the dashboard could not refresh. "+refreshError.message);
      }
    }
  }catch(error){
    if(status)status.textContent="Not saved — "+error.message;
    toast(error.message);
  }finally{
    if(button){button.disabled=false;button.textContent=button.dataset.originalText||"Save settings";}
  }
}
async function saveModuleToggle(section,id){
  const toggle=$(id),status=$(`${section}-status`);
  const requested=toggle.checked;
  toggle.disabled=true;
  if(status)status.textContent="Saving module state…";
  let values={enabled:requested};
  if(section==="welcome"){
    values={enabled:requested,channel_id:value("wl-channel_id")||null,pinned_channels:[...$("wl-pinned_channel_ids").selectedOptions].map(option=>option.value),message:value("wl-message"),image_enabled:checked("wl-image_enabled"),banner_url:value("wl-banner_url").trim()||null};
  }else if(section==="logs"){
    values={enabled:requested,channel_id:value("lg-channel_id")||null};
  }
  try{
    await api(`/api/dashboard/guilds/${encodeURIComponent(selectedGuild)}/config`,{
      method:"PATCH",body:JSON.stringify({section,values})
    });
    if(status)status.textContent=requested?"Enabled":"Disabled";
    toast(`${section==="automod"?"AutoMod":section==="tickets"?"Tickets":section==="welcome"?"Welcome":"Logging"} ${requested?"enabled":"disabled"}.`);
  }catch(error){
    toggle.checked=!requested;
    if(status)status.textContent="Could not save";
    toast(error.message);
  }finally{toggle.disabled=false;}
}
async function refreshActivity(){
  if(!selectedGuild)return;
  const state=$("activity-state"),rows=$("activity-rows");
  if(state)state.textContent="Refreshing activity…";
  try{
    const data=await api("/api/dashboard/system-status?guild_id="+encodeURIComponent(selectedGuild));
    if($("activity-total"))$("activity-total").textContent=data.total;
    if($("activity-success"))$("activity-success").textContent=data.success;
    if($("activity-errors"))$("activity-errors").textContent=data.server_errors;
    if($("activity-limited"))$("activity-limited").textContent=data.rate_limited;
    if($("activity-active"))$("activity-active").textContent=data.active+"/"+data.queue_limit;
    if($("activity-waiting"))$("activity-waiting").textContent=data.waiting;
    if(data.rate_limited>0)state.textContent="Rate limits have been observed";
    else if(data.server_errors>0)state.textContent="Some module API requests failed";
    else state.textContent="No module API errors recorded";
    if($("activity-detail"))$("activity-detail").textContent="Scope: dashboard-to-module API · Last status: "+(data.last_status??"None")+" · "+(data.recent?.length||0)+" recent requests retained · latest latency "+(data.latency_ms??0)+" ms.";
    rows.innerHTML="";
    if(!data.recent?.length){rows.innerHTML='<tr><td colspan="3">No requests recorded yet.</td></tr>';return;}
    for(const item of data.recent){
      const tr=document.createElement("tr"),request=document.createElement("td"),status=document.createElement("td"),timeCell=document.createElement("td");
      request.textContent=item.method+" "+item.route;
      status.textContent=String(item.status);status.className=item.status>=500||item.status===429?"activity-bad":item.status>=400?"activity-warn":"activity-good";
      timeCell.textContent=new Date(item.at*1000).toLocaleTimeString()+" · "+(item.latency_ms??"—")+" ms";
      tr.append(request,status,timeCell);rows.append(tr);
    }
  }catch(error){if(state)state.textContent="Could not load activity: "+error.message;}
}
function openTab(name){
  if(name==="activity")refreshActivity();
  document.querySelectorAll(".tab").forEach(x=>x.classList.toggle("active",x.dataset.tab===name));
  document.querySelectorAll(".tab-panel").forEach(x=>x.classList.toggle("hidden",x.id!==`tab-${name}`));
}
document.querySelectorAll(".tab").forEach(button=>button.addEventListener("click",()=>openTab(button.dataset.tab)));
$("activity-refresh").addEventListener("click",refreshActivity);
$("am-enabled").addEventListener("change",()=>saveModuleToggle("automod","am-enabled"));
let selectedAvatarData=null;
$("sm-avatar-file").addEventListener("change",async()=>{
  const file=$("sm-avatar-file").files?.[0];
  selectedAvatarData=null;
  if(!file){$("sm-avatar-preview").hidden=true;if($("sm-avatar-placeholder"))$("sm-avatar-placeholder").textContent="No new image selected";return;}
  setValue("sm-avatar-url","");
  if(!file.type.startsWith("image/")){toast("Choose an image file.");setValue("sm-avatar-file","");return;}
  if(file.size>10*1024*1024){toast("Choose an image smaller than 10 MB.");setValue("sm-avatar-file","");return;}
  try{
    const source=await createImageBitmap(file);
    const scale=Math.min(1,384/Math.max(source.width,source.height));
    const canvas=document.createElement("canvas");
    canvas.width=Math.max(1,Math.round(source.width*scale));
    canvas.height=Math.max(1,Math.round(source.height*scale));
    const ctx=canvas.getContext("2d");
    ctx.clearRect(0,0,canvas.width,canvas.height);
    ctx.drawImage(source,0,0,canvas.width,canvas.height);
    source.close?.();
    selectedAvatarData=canvas.toDataURL("image/png");
    if(selectedAvatarData.length>950000)throw new Error("That image is too detailed to store. Choose a smaller image.");
    $("sm-avatar-preview").src=selectedAvatarData;
    $("sm-avatar-preview").hidden=false;
    if($("sm-avatar-placeholder"))$("sm-avatar-placeholder").textContent=file.name;
    if($("sm-identity-status"))$("sm-identity-status").textContent="Image ready to save.";
  }catch(error){selectedAvatarData=null;setValue("sm-avatar-file","");toast(error.message||"Could not read that image.");}
});
$("sm-save-identity").addEventListener("click",async()=>{
  const button=$("sm-save-identity"),status=$("sm-identity-status");
  button.disabled=true;status.textContent="Saving identity…";
  try{
    const identityValues={display_name:value("sm-display-name").trim()};
    const avatarUrl=value("sm-avatar-url").trim();
    if(selectedAvatarData)identityValues.avatar_url=selectedAvatarData;
    else if(avatarUrl)identityValues.avatar_url=avatarUrl;
    const result=await api("/api/dashboard/guilds/"+encodeURIComponent(selectedGuild)+"/config",{
      method:"PATCH",body:JSON.stringify({section:"identity",values:identityValues})
    });
    status.textContent=selectedAvatarData?"Profile picture uploaded and saved. New module messages will use it.":avatarUrl?"Image URL imported and saved. New module messages will use it.":"Identity saved.";
    currentConfig.server_management_identity=result.server_management_identity;
    selectedAvatarData=null;
    setValue("sm-avatar-file","");
    setValue("sm-avatar-url","");
    if($("sm-avatar-placeholder"))$("sm-avatar-placeholder").textContent="A profile picture is saved. Choose a file or paste a URL to replace it.";
    toast("SERVER MANAGEMENT identity saved.");
  }catch(error){status.textContent="Could not save";toast(error.message);}
  finally{button.disabled=false;}
});
$("tk-enabled").addEventListener("change",()=>saveModuleToggle("tickets","tk-enabled"));
$("wl-enabled").addEventListener("change",()=>saveModuleToggle("welcome","wl-enabled"));
$("lg-enabled").addEventListener("change",()=>saveModuleToggle("logs","lg-enabled"));
document.querySelectorAll("[data-go]").forEach(button=>button.addEventListener("click",()=>openTab(button.dataset.go)));
document.querySelectorAll(".save").forEach(button=>button.addEventListener("click",()=>save(button.dataset.save)));
const MODULE_NAMES={games:"Games",community:"Community",server_management:"Server Management"};
function renderFeatures(list){
  const box=$("feature-switches");
  box.replaceChildren(...(list||[]).filter(f=>f.module!=="community").map(feature=>{
    const row=document.createElement("label"),input=document.createElement("input"),text=document.createElement("span"),title=document.createElement("strong"),help=document.createElement("small");
    row.className="feature-row";
    input.type="checkbox";
    input.checked=feature.on;
    title.textContent=feature.label;
    help.textContent=feature.help+" Module: "+MODULE_NAMES[feature.module]+(feature.module_on?".":" (module is off).");
    text.append(title,help);
    row.append(input,text);
    input.addEventListener("change",async()=>{
      const status=$("feature-status"),wanted=input.checked;
      input.disabled=true;
      status.textContent="Saving…";
      try{
        const result=await api(`/api/dashboard/guilds/${encodeURIComponent(selectedGuild)}/config`,{method:"PATCH",body:JSON.stringify({section:"modules",values:{features:{[feature.key]:wanted}}})});
        status.textContent=feature.label+(wanted?" is on.":" is off.");
        renderFeatures(result.features);
      }catch(error){
        input.checked=!wanted;
        input.disabled=false;
        status.textContent=error.message;
      }
    });
    return row;
  }));
}
$("module-server_management").addEventListener("change",async()=>{
  if(moduleToggleBusy)return;
  moduleToggleBusy=true;
  const toggle=$("module-server_management");
  const requested=toggle.checked;
  toggle.disabled=true;
  if($("module-status"))$("module-status").textContent="Updating Discord commands…";
  try{
    await api(`/api/dashboard/guilds/${encodeURIComponent(selectedGuild)}/config`,{
      method:"PATCH",body:JSON.stringify({section:"modules",values:{server_management:requested}})
    });
    setModuleUi(requested);
    if($("module-status"))$("module-status").textContent=requested
      ? "Enabled in settings. Publishing commands to Discord in the background…"
      : "Disabled in settings. Removing commands from Discord in the background…";
    toast(requested
      ? "SERVER MANAGEMENT enabled. Discord command publishing is running in the background."
      : "SERVER MANAGEMENT disabled. Discord command removal is running in the background.");
    const guildAtStart=selectedGuild;
    let syncResult=null;
    for(let attempt=0;attempt<75;attempt++){
      await new Promise(resolve=>setTimeout(resolve,800));
      if(selectedGuild!==guildAtStart)break;
      const refreshed=await api(`/api/dashboard/guilds/${encodeURIComponent(guildAtStart)}/config`);
      currentConfig=refreshed;
      renderSetupChecklist(refreshed);
      renderBotPermissions(refreshed);
      if($("overview-module-state"))$("overview-module-state").textContent=refreshed.modules?.server_management
        ? "SERVER MANAGEMENT is enabled. Its commands are being synchronized with Discord."
        : "SERVER MANAGEMENT is disabled. Only /help is available in this server.";
      syncResult=refreshed.module_sync||{};
      if(syncResult.state==="complete"){
        const count=Number(syncResult.commands_synced||0);
        if($("module-status"))$("module-status").textContent=requested
          ? `Enabled. Discord confirmed ${count} server command(s) published.`
          : "Disabled. Discord confirmed the module commands were removed.";
        break;
      }
      if(syncResult.state==="failed"){
        populate(refreshed);
        throw new Error(syncResult.error||"Discord command sync failed. The previous module setting was restored.");
      }
    }
    if(selectedGuild===guildAtStart && syncResult?.state!=="complete" && syncResult?.state!=="failed"){
      if($("module-status"))$("module-status").textContent="Settings saved. Discord is still processing the command update; this page will show the final result when you refresh.";
    }
  }catch(error){
    toggle.checked=!requested;
    setModuleUi(!requested);
    toast(error.message);
  }finally{
    moduleToggleBusy=false;
    const pending=currentConfig?.module_sync?.state==="pending";
    toggle.disabled=!!pending;
  }
});
$("logout").addEventListener("click",async()=>{await fetch("/auth/discord/logout",{method:"POST",credentials:"same-origin"});location.reload();});
$("vf-add-question")?.addEventListener("click",()=>{const questions=readVerificationQuestions();questions.push({prompt:"",answers:[]});renderVerificationQuestions(questions);});
init().then(()=>{const requestedTab=new URLSearchParams(location.search).get("tab");if(requestedTab)openTab(requestedTab);});