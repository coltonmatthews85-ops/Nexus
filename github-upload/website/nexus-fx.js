/* NEXUS effects for every page: starfield, cursor glow, scroll progress bar, card spotlight.
   Pure decoration — no page logic is touched. Respects prefers-reduced-motion. */
(() => {
  const R = matchMedia('(prefers-reduced-motion:reduce)').matches;
  document.body.classList.add('nx-enter');
  const add = (tag, id) => { const e = document.createElement(tag); e.id = id; document.body.prepend(e); return e; };
  const bar = add('div', 'nx-bar');
  const glow = add('div', 'nx-glow');
  const cv = add('canvas', 'nx-stars');
  const ctx = cv.getContext('2d');
  let W, H, P = [], mx = innerWidth / 2, my = innerHeight / 3, gx = mx, gy = my;
  const COLORS = ['#8eb1d2', '#8eb1d2', '#b4a5ff', '#8f78ff', '#7fd1ae'];
  const particle = () => ({
    x: Math.random() * W, y: Math.random() * H,
    vx: (Math.random() - .5) * .22, vy: (Math.random() - .5) * .22,
    r: Math.random() * 1.25 + .35, c: COLORS[Math.random() * COLORS.length | 0],
    tw: Math.random() * Math.PI * 2, ts: Math.random() * 1.4 + .4
  });
  const size = () => {
    const oldW = W, oldH = H, dpr = Math.min(2, devicePixelRatio || 1);
    W = innerWidth; H = innerHeight;
    cv.width = W * dpr; cv.height = H * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    /* keep existing stars: mobile browsers fire resize when the address bar slides */
    P.forEach(p => { p.x *= W / oldW; p.y *= H / oldH; });
    const count = Math.min(80, W / 16 | 0);
    while (P.length < count) P.push(particle());
    P.length = count;
  };
  size();
  addEventListener('resize', () => { size(); if (R) frame(0); });
  addEventListener('pointermove', e => { mx = e.clientX; my = e.clientY; }, { passive: true });

  const SPOT = '.panel,.module-control,.overview-note,.overview-card,.echo-overview-card,.games-card,.games-panel,.echo-panel,.setup-checklist,.permission-summary,.book-card,.archive-record,.server-picker,.rw-panel,.rw-card,.rw-stat,.rw-editor,.echo-starter,.identity-echo-panel,.activity-stat,.activity-note,.setup-check-item,.permission-item,.games-callout,.echo-help,.setup-check-item,.rw-check-item';
  document.addEventListener('pointermove', e => {
    const c = e.target.closest && e.target.closest(SPOT); if (!c) return;
    const r = c.getBoundingClientRect();
    c.style.setProperty('--mx', e.clientX - r.left + 'px');
    c.style.setProperty('--my', e.clientY - r.top + 'px');
  }, { passive: true });


  /* playful click ripple on action buttons */
  if (!R) {
    const RIPPLE = '.btn,.primary-button,.games-button,.echo-button,.rw-btn,button.save,.term-cmds button,.term-cmds button';
    document.addEventListener('pointerdown', e => {
      const el = e.target.closest && e.target.closest(RIPPLE);
      if (!el || el.disabled) return;
      if (getComputedStyle(el).position === 'static') el.style.position = 'relative';
      const r = el.getBoundingClientRect();
      const size = Math.max(r.width, r.height) * 1.9;
      const s = document.createElement('span');
      s.className = 'nx-ripple';
      s.style.width = s.style.height = size + 'px';
      s.style.left = (e.clientX - r.left - size / 2) + 'px';
      s.style.top = (e.clientY - r.top - size / 2) + 'px';
      el.appendChild(s);
      setTimeout(() => s.remove(), 620);
    }, { passive: true });
  }
  const top = document.querySelector('.topbar');
  const onScroll = () => {
    const h = Math.max(1, document.documentElement.scrollHeight - innerHeight);
    bar.style.transform = 'scaleX(' + (scrollY / h).toFixed(4) + ')';
    if (top) top.classList.toggle('nx-scrolled', scrollY > 12);
  };
  addEventListener('scroll', onScroll, { passive: true }); onScroll();

  let last = 0;
  function frame(t) {
    /* speed is per 60 Hz frame, so 120 Hz screens do not run twice as fast */
    const step = last ? Math.min(3, (t - last) / (1000 / 60)) : 1;
    last = t;
    const ease = 1 - Math.pow(.92, step);
    gx += (mx - gx) * ease; gy += (my - gy) * ease;
    glow.style.transform = 'translate(' + gx + 'px,' + gy + 'px)';
    ctx.clearRect(0, 0, W, H);
    const pts = P.map(p => {
      if (!R) { p.x = (p.x + p.vx * step + W) % W; p.y = (p.y + p.vy * step + H) % H; }
      return [p.x, ((p.y - scrollY * p.r * .1) % H + H) % H, p.r, p.c, p.tw + (t || 0) * .001 * p.ts];
    });
    pts.forEach((a, i) => {
      const alpha = R ? .5 : .38 + Math.sin(a[4]) * .22;
      ctx.globalAlpha = alpha; ctx.fillStyle = a[3];
      ctx.beginPath(); ctx.arc(a[0], a[1], a[2], 0, 7); ctx.fill();
      for (let j = i + 1; j < pts.length; j++) {
        const b = pts[j], d = Math.hypot(a[0] - b[0], a[1] - b[1]);
        if (d < 115) {
          ctx.globalAlpha = (1 - d / 115) * .16; ctx.strokeStyle = '#8eb1d2';
          ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
        }
      }
      const dm = Math.hypot(a[0] - mx, a[1] - my);
      if (!R && dm < 165) {
        ctx.globalAlpha = (1 - dm / 165) * .45; ctx.strokeStyle = '#b4a5ff';
        ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(mx, my); ctx.stroke();
      }
    });
    if (!R) requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
})();
