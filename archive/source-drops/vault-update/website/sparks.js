/* Click sparks and celebrations. Off for reduced motion. window.nxBurst(x, y, count) fires one. */
(() => {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const colors = ["#9d8cff", "#57dcc4", "#ff8fbc", "#ffd166"];
  window.nxBurst = (x, y, count = 10) => {
    for (let i = 0; i < count; i++) {
      const dot = document.createElement("i"), angle = Math.PI * 2 * i / count, far = 24 + Math.random() * (count > 20 ? 160 : 30);
      dot.setAttribute("aria-hidden", "true");
      dot.style.cssText = `position:fixed;left:${x}px;top:${y}px;width:7px;height:7px;border-radius:50%;pointer-events:none;z-index:9999;background:${colors[i % 4]}`;
      document.body.append(dot);
      dot.animate([{ transform: "translate(0,0) scale(1)", opacity: 1 }, { transform: `translate(${Math.cos(angle) * far}px,${Math.sin(angle) * far}px) scale(0)`, opacity: 0 }],
        { duration: count > 20 ? 900 : 450, easing: "cubic-bezier(.2,.8,.3,1)" }).onfinish = () => dot.remove();
    }
  };
  document.addEventListener("click", e => {
    const hit = e.target.closest("button, .btn, summary, input[type=checkbox]");
    if (!hit || hit.disabled || !e.clientX) return;
    const party = hit.type === "checkbox" && hit.checked; /* bigger burst when something is switched on */
    nxBurst(e.clientX, e.clientY, party ? 26 : 8);
  });
})();
