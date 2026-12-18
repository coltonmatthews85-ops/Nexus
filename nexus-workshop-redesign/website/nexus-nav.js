/* NEXUS global module menu: the same grouped list of modules on every dashboard page. */
(()=>{
  if(window.self!==window.top)return;           // never inside the raid builder iframe
  const bar=document.querySelector(".topbar");if(!bar||bar.querySelector(".nx-menu"))return;
  const GROUPS=[
    {label:"Manage",items:[["Server Management","/server-management","Moderation, tickets, welcome, logging"],["Echo","/echo","Your server’s assistant"]]},
    {label:"Play & Explore",items:[["Games","/games","Boss raids and workshop builders"],["Archive","/archives","Conversations, quotes and notes"]]}
  ];
  const here=location.pathname.replace(/\/+$/,"")||"/";
  const wrap=document.createElement("div");wrap.className="nx-menu";
  const esc=t=>t.replace(/&/g,"&amp;");
  wrap.innerHTML='<button class="nx-menu-btn" type="button" aria-haspopup="true" aria-expanded="false" aria-controls="nx-menu-panel">Modules<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 8l5 5 5-5"/></svg></button>'+
    '<div class="nx-menu-panel" id="nx-menu-panel">'+GROUPS.map(g=>'<div class="nx-group"><span>'+esc(g.label)+'</span>'+g.items.map(i=>'<a class="nx-item" href="'+i[1]+'"'+(here===i[1]?' aria-current="page"':'')+'><strong>'+esc(i[0])+'</strong><small>'+esc(i[2])+'</small></a>').join("")+'</div>').join("")+'</div>';
  bar.insertBefore(wrap,bar.querySelector(".top-actions"));
  const btn=wrap.querySelector(".nx-menu-btn");
  const set=o=>{wrap.classList.toggle("open",o);btn.setAttribute("aria-expanded",o)};
  btn.addEventListener("click",e=>{e.stopPropagation();set(!wrap.classList.contains("open"))});
  document.addEventListener("click",e=>{if(!wrap.contains(e.target))set(false)});
  document.addEventListener("keydown",e=>{if(e.key==="Escape"){set(false);btn.focus()}});
})();
