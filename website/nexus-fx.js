/* Subtle shared NEXUS interface effects. Decorative only. */
(()=>{if(matchMedia("(prefers-reduced-motion: reduce)").matches)return;
const add=(tag,id)=>{const e=document.createElement(tag);e.id=id;document.body.prepend(e);return e};
const bar=add("div","nx-bar"),glow=add("div","nx-glow"),cv=add("canvas","nx-stars"),ctx=cv.getContext("2d");
Object.assign(bar.style,{position:"fixed",top:"0",left:"0",height:"2px",width:"100%",zIndex:"90",transformOrigin:"left",background:"linear-gradient(90deg,#4538a8,#4d71b8)"});
Object.assign(glow.style,{position:"fixed",left:"0",top:"0",width:"440px",height:"440px",margin:"-220px 0 0 -220px",borderRadius:"50%",background:"radial-gradient(circle,rgba(69,56,168,.16),transparent 68%)",pointerEvents:"none",zIndex:"-1"});
Object.assign(cv.style,{position:"fixed",inset:"0",width:"100%",height:"100%",pointerEvents:"none",zIndex:"-2",opacity:".65"});
let w,h,pts=[],mx=innerWidth/2,my=innerHeight/3,gx=mx,gy=my;
function resize(){w=cv.width=innerWidth;h=cv.height=innerHeight;pts=Array.from({length:Math.min(65,w/19|0)},()=>({x:Math.random()*w,y:Math.random()*h,vx:(Math.random()-.5)*.2,vy:(Math.random()-.5)*.2,r:.5+Math.random()}))}
resize();addEventListener("resize",resize);addEventListener("pointermove",e=>{mx=e.clientX;my=e.clientY},{passive:true});
document.addEventListener("pointermove",e=>{const c=e.target.closest?.(".panel,.module-control,.overview-card,.games-card,.echo-panel,.book-card,.archive-record");if(!c)return;const r=c.getBoundingClientRect();c.style.setProperty("--mx",e.clientX-r.left+"px");c.style.setProperty("--my",e.clientY-r.top+"px")},{passive:true});
function frame(){gx+=(mx-gx)*.08;gy+=(my-gy)*.08;glow.style.transform="translate("+gx+"px,"+gy+"px)";ctx.clearRect(0,0,w,h);const p=pts.map(a=>{a.x=(a.x+a.vx+w)%w;a.y=(a.y+a.vy+h)%h;return a});for(let i=0;i<p.length;i++){const a=p[i];ctx.fillStyle="#a7b9e8";ctx.globalAlpha=.42;ctx.beginPath();ctx.arc(a.x,a.y,a.r,0,7);ctx.fill();for(let j=i+1;j<p.length;j++){const b=p[j],d=Math.hypot(a.x-b.x,a.y-b.y);if(d<105){ctx.globalAlpha=(1-d/105)*.12;ctx.strokeStyle="#4d71b8";ctx.beginPath();ctx.moveTo(a.x,a.y);ctx.lineTo(b.x,b.y);ctx.stroke()}}}ctx.globalAlpha=1;requestAnimationFrame(frame)}
frame();addEventListener("scroll",()=>{const max=Math.max(1,document.documentElement.scrollHeight-innerHeight);bar.style.transform="scaleX("+Math.min(1,scrollY/max)+")"},{passive:true});
})();