/* NEXUS effects for settings pages: starfield, cursor glow, scroll bar, card spotlight. Pure decoration; no page logic is touched. */
(()=>{
  const R=matchMedia("(prefers-reduced-motion:reduce)").matches;
  const add=(tag,id)=>{const e=document.createElement(tag);e.id=id;document.body.prepend(e);return e};
  const bar=add("div","nx-bar"),glow=add("div","nx-glow"),cv=add("canvas","nx-stars"),ctx=cv.getContext("2d");
  let W,H,P=[],mx=innerWidth/2,my=innerHeight/3,gx=mx,gy=my;
  const size=()=>{W=cv.width=innerWidth;H=cv.height=innerHeight;P=Array.from({length:Math.min(70,W/18|0)},()=>({x:Math.random()*W,y:Math.random()*H,vx:(Math.random()-.5)*.22,vy:(Math.random()-.5)*.22,r:Math.random()*1.2+.4}))};
  size();addEventListener("resize",size);
  addEventListener("pointermove",e=>{mx=e.clientX;my=e.clientY},{passive:true});

  const SPOT=".panel,.module-control,.overview-card,.echo-overview-card,.games-card,.games-panel,.echo-panel,.setup-checklist,.permission-summary,.overview-note,.book-card,.archive-record,.server-picker";
  document.addEventListener("pointermove",e=>{const c=e.target.closest&&e.target.closest(SPOT);if(!c)return;const r=c.getBoundingClientRect();c.style.setProperty("--mx",e.clientX-r.left+"px");c.style.setProperty("--my",e.clientY-r.top+"px")},{passive:true});

  const top=document.querySelector(".topbar");
  const onScroll=()=>{const h=Math.max(1,document.documentElement.scrollHeight-innerHeight);bar.style.transform="scaleX("+(scrollY/h).toFixed(4)+")";if(top)top.classList.toggle("nx-scrolled",scrollY>12)};
  addEventListener("scroll",onScroll,{passive:true});onScroll();

  function frame(){
    gx+=(mx-gx)*.08;gy+=(my-gy)*.08;glow.style.transform="translate("+gx+"px,"+gy+"px)";
    ctx.clearRect(0,0,W,H);
    const pts=P.map(p=>{if(!R){p.x=(p.x+p.vx+W)%W;p.y=(p.y+p.vy+H)%H}return[p.x,((p.y-scrollY*p.r*.1)%H+H)%H,p.r]});
    pts.forEach((a,i)=>{
      ctx.globalAlpha=.5;ctx.fillStyle="#8eb1d2";ctx.beginPath();ctx.arc(a[0],a[1],a[2],0,7);ctx.fill();
      for(let j=i+1;j<pts.length;j++){const b=pts[j],d=Math.hypot(a[0]-b[0],a[1]-b[1]);if(d<110){ctx.globalAlpha=(1-d/110)*.15;ctx.strokeStyle="#8eb1d2";ctx.beginPath();ctx.moveTo(a[0],a[1]);ctx.lineTo(b[0],b[1]);ctx.stroke()}}
      const dm=Math.hypot(a[0]-mx,a[1]-my);if(dm<160){ctx.globalAlpha=(1-dm/160)*.45;ctx.strokeStyle="#b4a5ff";ctx.beginPath();ctx.moveTo(a[0],a[1]);ctx.lineTo(mx,my);ctx.stroke()}
    });
    if(!R)requestAnimationFrame(frame);
  }
  frame();
})();
