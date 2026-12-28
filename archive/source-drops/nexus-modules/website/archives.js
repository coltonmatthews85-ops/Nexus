const $=id=>document.getElementById(id);
let selectedGuild="", currentConfig=null, me=null, selectedAvatarData=null, conversationQuery="", quoteQuery="", quoteAuthorQuery="";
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

async function imageData(file,width,height){
  if(!file||!file.type.startsWith("image/"))throw new Error("Choose an image file.");
  if(file.size>10*1024*1024)throw new Error("Choose an image smaller than 10 MB.");
  const source=await createImageBitmap(file);
  const targetRatio=width/height, sourceRatio=source.width/source.height;
  let sx=0,sy=0,sw=source.width,sh=source.height;
  if(sourceRatio>targetRatio){sw=source.height*targetRatio;sx=(source.width-sw)/2;}
  else{sh=source.width/targetRatio;sy=(source.height-sh)/2;}
  const canvas=document.createElement("canvas");canvas.width=width;canvas.height=height;
  const ctx=canvas.getContext("2d");ctx.drawImage(source,sx,sy,sw,sh,0,0,width,height);source.close?.();
  let data=canvas.toDataURL("image/jpeg",.78);
  if(data.length>850000)data=canvas.toDataURL("image/jpeg",.62);
  if(data.length>900000)throw new Error("That image is too large after processing. Choose a simpler image.");
  return data;
}

async function loadGuilds(){
  const data=await api("/api/dashboard/guilds");
  $("guild-select").innerHTML="";
  for(const guild of data.guilds||[]){const option=document.createElement("option");option.value=guild.id;option.textContent=guild.name;$("guild-select").append(option);}
  if(!data.guilds?.length){$("guild-status").textContent="NEXUS was not found in a server you can manage.";return;}
  selectedGuild=data.guilds[0].id;$("guild-select").value=selectedGuild;await loadConfig();
}
function renderLibrary(data){
  const lib=data.archive_library||{}, conversations=lib.conversations||[], quotes=lib.quotes||[];
  $("conversation-count").textContent=conversations.length+" saved books";
  $("quote-count").textContent=quotes.length+" saved quotes";
  $("conversation-list").replaceChildren();$("quote-list").replaceChildren();
  const visibleConversations=conversations.slice().reverse().filter(item=>{const hay=[item.title,item.channel_name,...(item.messages||[]).map(m=>m.content)].join(" ").toLocaleLowerCase();return hay.includes(conversationQuery);});
  for(const item of visibleConversations){
    const card=document.createElement("article");card.className="book-card";
    if(item.cover_image){
      const cover=document.createElement("img");cover.className="book-cover";cover.src=item.cover_image;cover.alt=(item.title||"Conversation")+" book cover";card.append(cover);
    }else{
      const cover=document.createElement("div");cover.className="book-cover-empty";cover.textContent="BOOK COVER";card.append(cover);
    }
    const info=document.createElement("div");info.className="book-info";
    const title=document.createElement("strong");title.textContent=item.title||"Untitled book";
    const meta=document.createElement("small");meta.textContent="#"+(item.channel_name||"unknown")+" · "+((item.messages||[]).length)+" messages · "+new Date(item.created_at||Date.now()).toLocaleDateString();
    const id=document.createElement("code");id.textContent=item.id||"";
    const upload=document.createElement("input");upload.type="file";upload.accept="image/*";upload.setAttribute("aria-label","Upload cover for "+(item.title||"conversation"));upload.title="Upload book cover";
    const actions=document.createElement("div");actions.className="book-actions";
    const uploadLabel=document.createElement("small");uploadLabel.textContent=item.cover_image?"Replace cover":"Add cover";
    actions.append(uploadLabel,upload);
    if(item.cover_image){
      const remove=document.createElement("button");remove.type="button";remove.className="quiet";remove.textContent="Remove cover";
      remove.addEventListener("click",()=>saveCover(item.id,null,remove));actions.append(remove);
    }
    info.append(title,meta,id,actions);
    if(item.archive_post_url){const link=document.createElement("a");link.href=item.archive_post_url;link.target="_blank";link.rel="noopener";link.textContent="Open Discord copy";info.append(link);}
    upload.addEventListener("change",async()=>{
      const file=upload.files?.[0];if(!file)return;
      upload.disabled=true;
      try{const cover=await imageData(file,360,480);await saveCover(item.id,cover,uploadLabel);}
      catch(error){toast(error.message||"Could not prepare that cover.");upload.disabled=false;}
    });
    card.append(info);$("conversation-list").append(card);
  }
  const visibleQuotes=quotes.slice().reverse().filter(item=>{const q=[item.title,item.text,item.author].join(" ").toLocaleLowerCase();return q.includes(quoteQuery)&&String(item.author||"").toLocaleLowerCase().includes(quoteAuthorQuery);});
  for(const item of visibleQuotes){
    const card=document.createElement("article");card.className="archive-record";
    const title=document.createElement("strong");title.className="quote-title";title.textContent=item.title||("Quote from "+(item.author||"Unknown"));
    const quote=document.createElement("blockquote");quote.textContent=item.text||"";
    const meta=document.createElement("small");meta.textContent="From "+(item.author||"Unknown")+" · "+(item.created_at?new Date(item.created_at).toLocaleDateString():"");
    const id=document.createElement("code");id.textContent=item.id||"";
    card.append(title,quote,meta,id);if(item.source_url?.startsWith("https://")){const link=document.createElement("a");link.href=item.source_url;link.target="_blank";link.rel="noopener";link.textContent="Source";card.append(link);}
    $("quote-list").append(card);
  }
  if(!visibleConversations.length)$("conversation-list").innerHTML=conversationQuery?'<p class="hint">No books match that search.</p>':'<p class="hint">No books saved yet. Use /archive conversation in Discord.</p>';
  if(!visibleQuotes.length)$("quote-list").innerHTML=(quoteQuery||quoteAuthorQuery)?'<p class="hint">No quotes match those filters.</p>':'<p class="hint">No quotes saved yet. Use /quote or the Quote message context menu.</p>';
}
async function saveCover(archiveId,cover,control){
  if(control)control.disabled=true;
  try{
    await api("/api/dashboard/guilds/"+encodeURIComponent(selectedGuild)+"/config",{method:"PATCH",body:JSON.stringify({section:"archives",values:{archive_id:archiveId,cover_image:cover}})});
    await loadConfig();toast(cover?"Book cover saved.":"Book cover removed.");
  }catch(error){toast(error.message||"Could not save that cover.");if(control)control.disabled=false;}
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
  $("module-status").textContent=sync.state==="pending"?"Settings saved. Discord is publishing Archives commands…":sync.state==="failed"?"Command publishing failed. Check the NEXUS logs.":$("archives-enabled").checked?"ARCHIVE is on in this server.":"ARCHIVE is off in this server.";
  $("archive-display-name").value=identity.display_name==="Archives"&&!identity.avatar_url?"":(identity.display_name||"");
  const savedAvatar=identity.avatar_url||"";
  $("archive-avatar-url").value=savedAvatar.startsWith("data:image/")?"":savedAvatar;
  $("archive-avatar-file").value="";selectedAvatarData=null;
  if(savedAvatar){$("archive-avatar-preview").src=savedAvatar;$("archive-avatar-preview").hidden=false;}
  else{$("archive-avatar-preview").removeAttribute("src");$("archive-avatar-preview").hidden=true;}
  $("archive-channel").innerHTML='<option value="">Choose a text channel…</option>';
  for(const channel of channels.filter(x=>x.type==="text")){const option=document.createElement("option");option.value=channel.id;option.textContent="#"+channel.name;$("archive-channel").append(option);}
  $("archive-channel").value=cfg.archive_channel_id||"";
  window.NexusResourceSelect?.mount($("archive-channel"));window.NexusResourceSelect?.refresh($("archive-channel"));
  const chosen=channels.find(x=>x.id===cfg.archive_channel_id);
  $("archive-destination-status").textContent=chosen?"#"+chosen.name:"Not configured";
  const tasks=[["Turn on Archive","Use the Enable button above.",!!currentConfig.modules?.archives,"overview"],["Choose the archive channel","Where saved material is delivered.",!!chosen,"settings"]];
  $("setup-progress").textContent=tasks.filter(t=>t[2]).length+" / "+tasks.length+" ready";
  $("setup-items").replaceChildren(...tasks.map(([title,help,ok,target])=>{const make=(tag,className,textContent="")=>Object.assign(document.createElement(tag),{className,textContent});const row=make("div","setup-check-item"+(ok?" complete":"")),copy=make("div","setup-check-copy"),go=make("button","setup-check-go","Open");copy.append(make("strong","",title),make("small","",help));go.type="button";go.onclick=()=>openTab(target);row.append(make("span","setup-check-mark",ok?"✓":"•"),copy,go);return row;}));
  renderLibrary(currentConfig);
  $("guild-status").textContent="Connected to "+(currentConfig.guild?.name||"your server");
  $("dashboard-content").classList.remove("hidden");
}
$("guild-select").addEventListener("change",async()=>{selectedGuild=$("guild-select").value;if(selectedGuild)try{await loadConfig();}catch(e){toast(e.message);}});
async function save(values,statusId){
  const status=$(statusId);status.textContent="Saving…";
  try{
    await api("/api/dashboard/guilds/"+encodeURIComponent(selectedGuild)+"/config",{method:"PATCH",body:JSON.stringify({section:"archives",values})});
    status.textContent="Saved. Discord command publishing may take a moment.";
    await loadConfig();toast("Archives settings saved.");
  }catch(e){status.textContent="Could not save: "+e.message;toast(e.message);}
}
$("archive-avatar-file").addEventListener("change",async()=>{
  const file=$("archive-avatar-file").files?.[0];selectedAvatarData=null;
  if(!file)return;
  try{selectedAvatarData=await imageData(file,384,384);$("archive-avatar-preview").src=selectedAvatarData;$("archive-avatar-preview").hidden=false;$("identity-status").textContent="Profile picture ready to save.";}
  catch(error){$("archive-avatar-file").value="";toast(error.message||"Could not read that image.");}
});
$("save-identity").addEventListener("click",async()=>{
  const button=$("save-identity");button.disabled=true;$("identity-status").textContent="Saving…";
  try{
    await api("/api/dashboard/guilds/"+encodeURIComponent(selectedGuild)+"/config",{method:"PATCH",body:JSON.stringify({section:"archives",values:{enabled:$("archives-enabled").checked,display_name:$("archive-display-name").value.trim(),avatar_url:selectedAvatarData||$("archive-avatar-url").value.trim()||null}})});
    selectedAvatarData=null;await loadConfig();$("identity-status").textContent="Archives identity saved.";toast("Archives identity saved.");
  }catch(error){$("identity-status").textContent=error.message;toast(error.message);}
  finally{button.disabled=false;}
});
$("save-settings").addEventListener("click",()=>save({enabled:$("archives-enabled").checked,archive_channel_id:$("archive-channel").value||null}, "settings-status"));
$("archives-enabled").addEventListener("change",()=>save({enabled:$("archives-enabled").checked,archive_channel_id:$("archive-channel").value||null},"module-status"));
$("conversation-search").addEventListener("input",e=>{conversationQuery=e.target.value.trim().toLocaleLowerCase();if(currentConfig)renderLibrary(currentConfig);});
$("quote-search").addEventListener("input",e=>{quoteQuery=e.target.value.trim().toLocaleLowerCase();if(currentConfig)renderLibrary(currentConfig);});
$("quote-author-search").addEventListener("input",e=>{quoteAuthorQuery=e.target.value.trim().toLocaleLowerCase();if(currentConfig)renderLibrary(currentConfig);});
$("refresh-library").addEventListener("click",async()=>{try{await loadConfig();toast("Book catalog refreshed.");}catch(e){toast(e.message);}});
$("logout").addEventListener("click",async()=>{await api("/auth/discord/logout",{method:"POST"});location.href="/";});
(async()=>{
  try{
    const meData=await api("/api/dashboard/me");me=meData.user;
    $("username").textContent=me.global_name||me.username;$("avatar").src=me.avatar_url;
    $("logout").classList.remove("hidden");$("welcome").classList.add("hidden");$("app").classList.remove("hidden");
    await loadGuilds();
  }catch(e){if(!location.pathname.includes("login"))$("guild-status").textContent=e.message;}
})();
