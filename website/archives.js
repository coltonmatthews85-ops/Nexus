
const $=id=>document.getElementById(id);
let selectedGuild="", currentConfig=null, me=null;
async function api(url, options={}) {
  const response=await fetch(url,{credentials:"same-origin",...options,headers:{"Content-Type":"application/json",...(options.headers||{})}});
  const data=await response.json().catch(()=>({}));
  if(response.status===401){location.href="/auth/discord/login?next="+encodeURIComponent(location.pathname);throw new Error("Sign in required.");}
  if(!response.ok)throw new Error(data.detail||"Request failed.");
  return data;
}
function toast(message){$("toast").textContent=message;$("toast").classList.add("show");setTimeout(()=>$("toast").classList.remove("show"),3500);}
function openTab(name){document.querySelectorAll(".tab").forEach(x=>x.classList.toggle("active",x.dataset.tab===name));document.querySelectorAll(".tab-panel").forEach(x=>x.classList.toggle("hidden",x.id!=="tab-"+name));}
document.querySelectorAll(".tab").forEach(x=>x.addEventListener("click",()=>openTab(x.dataset.tab)));
document.querySelectorAll("[data-go]").forEach(x=>x.addEventListener("click",()=>openTab(x.dataset.go)));
async function loadGuilds(){
  const data=await api("/api/dashboard/guilds");
  $("guild-select").innerHTML="";
  for(const guild of data.guilds||[]){const option=document.createElement("option");option.value=guild.id;option.textContent=guild.name;$("guild-select").append(option);}
  if(!data.guilds?.length){$("guild-status").textContent="NEXUS was not found in a server you can manage.";return;}
  selectedGuild=data.guilds[0].id;$("guild-select").value=selectedGuild;await loadConfig();
}
function renderLibrary(data){
  const lib=data.archive_library||{}, conversations=lib.conversations||[], quotes=lib.quotes||[];
  $("conversation-count").textContent=conversations.length+" saved conversations";
  $("quote-count").textContent=quotes.length+" saved quotes";
  $("conversation-list").replaceChildren();$("quote-list").replaceChildren();
  for(const item of conversations.slice().reverse()){
    const card=document.createElement("article");card.className="archive-record";
    const title=document.createElement("strong");title.textContent=item.title||"Untitled conversation";
    const meta=document.createElement("small");meta.textContent="#"+(item.channel_name||"unknown")+" · "+(item.message_count||0)+" messages · "+(item.created_at||"");
    const id=document.createElement("code");id.textContent=item.id||"";
    card.append(title,meta,id);if(item.archive_post_url){const link=document.createElement("a");link.href=item.archive_post_url;link.target="_blank";link.rel="noopener";link.textContent="Open Discord copy";card.append(link);}
    $("conversation-list").append(card);
  }
  for(const item of quotes.slice().reverse()){
    const card=document.createElement("article");card.className="archive-record";
    const quote=document.createElement("blockquote");quote.textContent=item.text||"";
    const meta=document.createElement("small");meta.textContent="— "+(item.author||"Unknown")+" · "+(item.created_at||"");
    const id=document.createElement("code");id.textContent=item.id||"";
    card.append(quote,meta,id);if(item.source_url?.startsWith("https://")){const link=document.createElement("a");link.href=item.source_url;link.target="_blank";link.rel="noopener";link.textContent="Source";card.append(link);}
    $("quote-list").append(card);
  }
  if(!conversations.length)$("conversation-list").innerHTML='<p class="hint">No conversations saved yet. Use /archive conversation in Discord.</p>';
  if(!quotes.length)$("quote-list").innerHTML='<p class="hint">No quotes saved yet. Use /quote or the Quote message context menu.</p>';
}
async function loadConfig(){
  $("guild-status").textContent="Loading server settings…";
  currentConfig=await api("/api/dashboard/guilds/"+encodeURIComponent(selectedGuild)+"/config");
  const cfg=currentConfig.archives||{}, identity=cfg.identity||{}, channels=currentConfig.channels||[];
  $("sidebar-server-name").textContent=currentConfig.guild?.name||"Your server";
  $("server-avatar").textContent=(currentConfig.guild?.name||"A").slice(0,1).toUpperCase();
  $("overview-server-title").textContent=currentConfig.guild?.name||"Your server";
  $("archives-enabled").checked=!!currentConfig.modules?.archives;
  const sync=currentConfig.module_sync||{};
  $("module-status").textContent=sync.state==="pending"?"Settings saved. Discord is publishing Archives commands…":sync.state==="failed"?"Command publishing failed. Check the NEXUS logs.":$("archives-enabled").checked?"ARCHIVES is enabled. Its commands are available in this server.":"ARCHIVES is off. Enable it to publish its commands.";
  $("archive-display-name").value=identity.display_name||"Archives";
  $("archive-avatar-url").value=identity.avatar_url||"";
  $("archive-channel").innerHTML='<option value="">Choose a text channel…</option>';
  for(const channel of channels.filter(x=>x.type==="text")){const option=document.createElement("option");option.value=channel.id;option.textContent="#"+channel.name;$("archive-channel").append(option);}
  $("archive-channel").value=cfg.archive_channel_id||"";
  const chosen=channels.find(x=>x.id===cfg.archive_channel_id);
  $("archive-destination-status").textContent=chosen?"#"+chosen.name:"Not configured";
  renderLibrary(currentConfig);
  $("guild-status").textContent="Settings loaded.";
  $("dashboard-content").classList.remove("hidden");
}
$("guild-select").addEventListener("change",async()=>{selectedGuild=$("guild-select").value;if(selectedGuild)try{await loadConfig();}catch(e){toast(e.message);}});
async function save(values,statusId){
  const status=$(statusId);status.textContent="Saving…";
  try{
    const result=await api("/api/dashboard/guilds/"+encodeURIComponent(selectedGuild)+"/config",{method:"PATCH",body:JSON.stringify({section:"archives",values})});
    status.textContent="Saved. Discord command publishing may take a moment.";
    await loadConfig();toast("Archives settings saved.");
  }catch(e){status.textContent="Could not save";toast(e.message);}
}
$("save-identity").addEventListener("click",()=>save({enabled:$("archives-enabled").checked,display_name:$("archive-display-name").value.trim(),avatar_url:$("archive-avatar-url").value.trim()}, "identity-status"));
$("save-settings").addEventListener("click",()=>save({enabled:$("archives-enabled").checked,archive_channel_id:$("archive-channel").value||null}, "settings-status"));
$("archives-enabled").addEventListener("change",()=>save({enabled:$("archives-enabled").checked,archive_channel_id:$("archive-channel").value||null,display_name:$("archive-display-name").value.trim(),avatar_url:$("archive-avatar-url").value.trim()},"module-status"));
$("refresh-library").addEventListener("click",async()=>{try{await loadConfig();toast("Archive library refreshed.");}catch(e){toast(e.message);}});
$("logout").addEventListener("click",async()=>{await api("/auth/discord/logout",{method:"POST"});location.href="/";});
(async()=>{
  try{
    const meData=await api("/api/dashboard/me");me=meData.user;
    $("username").textContent=me.global_name||me.username;$("avatar").src=me.avatar_url;
    $("logout").classList.remove("hidden");$("welcome").classList.add("hidden");$("app").classList.remove("hidden");
    await loadGuilds();
  }catch(e){if(!location.pathname.includes("login"))$("guild-status").textContent=e.message;}
})();
