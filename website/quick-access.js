(()=>{
  const ready=()=>{
    const sourceNavs=[...document.querySelectorAll(
      '#dashboard-content .dashboard-sidebar nav.tabs, .echo-sidebar nav.tabs, .games-sidebar nav.tabs, .work-sidebar nav.tabs'
    )];
    const main=document.querySelector('#dashboard-content .dashboard-main, .echo-main, .games-main, .work-content');
    if(!main||!sourceNavs.length||main.querySelector('.nexus-quick-access'))return;
    const sourceButtons=sourceNavs.flatMap(nav=>[...nav.querySelectorAll('button[data-tab],button[data-echo-tab],button[data-games-tab]')]);
    if(!sourceButtons.length)return;
    const nav=document.createElement('nav');
    nav.className='nexus-quick-access';
    nav.setAttribute('aria-label','Quick access to every dashboard tab');
    const clones=[];
    sourceButtons.forEach(original=>{
      const button=original.cloneNode(true);
      button.removeAttribute('id');
      button.classList.toggle('active',original.classList.contains('active'));
      button.hidden=original.hidden;
      button.addEventListener('click',()=>original.click());
      original.addEventListener('click',()=>sync());
      nav.append(button);
      clones.push({original,button});
    });
    function sync(){for(const pair of clones){pair.button.classList.toggle('active',pair.original.classList.contains('active'));pair.button.hidden=pair.original.hidden;pair.button.disabled=pair.original.disabled;}}
    const style=document.createElement('style');
    style.textContent=`
      .nexus-quick-access{display:flex;align-items:center;gap:6px;flex-wrap:nowrap;overflow-x:auto;overscroll-behavior-x:contain;padding:8px 2px 12px;margin:0 0 20px;border-bottom:1px solid var(--line,#303950);scrollbar-width:thin;position:relative;z-index:2}
      .nexus-quick-access button{display:inline-flex;align-items:center;justify-content:center;gap:7px;flex:0 0 auto;min-height:42px;padding:10px 14px;border:1px solid transparent;border-radius:7px;background:transparent;color:var(--muted,#9aa6bd);font:700 12px Manrope,Arial,sans-serif;white-space:nowrap;cursor:pointer;transition:background .16s ease,color .16s ease,border-color .16s ease}
      .nexus-quick-access button:hover{background:rgba(55,103,148,.12);border-color:rgba(55,103,148,.3);color:var(--text,#e8edf5)}
      .nexus-quick-access button.active{background:rgba(55,103,148,.18);border-color:#376794;color:var(--text,#e8edf5)}
      .nexus-quick-access button:focus-visible{outline:2px solid #376794;outline-offset:2px}
      .nexus-quick-access button[hidden]{display:none!important}
      @media(max-width:700px){.nexus-quick-access{gap:4px;margin-bottom:14px}.nexus-quick-access button{min-height:40px;padding:9px 11px;font-size:11px}}
    `;
    document.head.append(style);
    main.insertBefore(nav,main.firstChild);
    const observer=new MutationObserver(sync);
    for(const pair of clones){observer.observe(pair.original,{attributes:true,attributeFilter:['class','hidden','disabled']});}
    sync();
  };
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',ready,{once:true});else ready();
})();