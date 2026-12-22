/* NEXUS effects for every page: starfield, cursor glow, scroll progress bar, card spotlight.
   Pure decoration — no page logic is touched. Respects prefers-reduced-motion. */
(() => {
  /* FX:SETTINGS  change the background here (true/false switches, then amounts) */
  const FX = {
    stars: true, glow: true, cursorLinks: true, clickRipple: true, progressBar: true,
    colors: ['#8eb1d2', '#8eb1d2', '#b4a5ff', '#8f78ff', '#7fd1ae'],
    maxStars: 90,       // how busy the sky is
    drift: .14,         // star speed
    linkDistance: 120,  // how close two stars must be to connect
    cursorReach: 180,   // how far the mouse can connect
    cursorLinks_max: 6  // most lines to the mouse
  };
  const R = matchMedia('(prefers-reduced-motion:reduce)').matches;
  document.body.classList.add('nx-enter');
  const add = (tag, id) => { const e = document.createElement(tag); e.id = id; document.body.prepend(e); return e; };
  const bar = add('div', 'nx-bar');
  const glow = add('div', 'nx-glow');
  const cv = add('canvas', 'nx-stars');
  const ctx = cv.getContext('2d');
  /* FX:STARS */
  const COLORS = FX.colors, LINK = FX.linkDistance, REACH = FX.cursorReach, M = LINK; /* stars wrap M px off screen, so lines never pop */
  /* panels hide the canvas, so mouse lines fade out over them instead of stopping at an edge */
  const COVER = 'header,.topbar,a,button,input,select,textarea,.panel,.overview-card,.games-card,.games-panel,.echo-panel,.book-card,.archive-record,.rw-panel,.rw-card,.exp-mock,.explorer-panel,.band';
  let W = 0, H = 0, P = [], mx = -999, my = -999, gx = innerWidth / 2, gy = innerHeight / 3;
  let over = false, pull = 0, scroll = scrollY, last = 0;
  const rand = (a, b) => a + Math.random() * (b - a);
  const particle = () => ({
    x: rand(0, W), y: rand(0, H), vx: rand(-FX.drift, FX.drift), vy: rand(-FX.drift, FX.drift),
    r: rand(.5, 1.7), c: COLORS[Math.random() * COLORS.length | 0], tw: rand(0, 6.28), ts: rand(.5, 1.3)
  });
  const size = () => {
    /* measure the canvas itself: innerWidth includes the scrollbar and skews the lines */
    const w = cv.clientWidth, h = cv.clientHeight, pixelRatio = Math.min(2, devicePixelRatio || 1);
    P.forEach(p => { p.x *= w / W; p.y *= h / H; });
    W = w; H = h; cv.width = w * pixelRatio; cv.height = h * pixelRatio;
    ctx.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
    const n = Math.min(FX.maxStars, Math.max(24, W * H / 15000 | 0));
    while (P.length < n) P.push(particle());
    P.length = n;
  };
  size();
  addEventListener('resize', () => { size(); if (R) draw(0, 0); });
  const track = e => {
    if (e.pointerType === 'touch') return;
    mx = e.clientX; my = e.clientY;
    over = !(e.target.closest && e.target.closest(COVER));
  };
  addEventListener('pointermove', track, { passive: true });
  const leave = () => { over = false; };
  document.documentElement.addEventListener('pointerleave', leave);
  addEventListener('blur', leave);
  addEventListener('scroll', leave, { passive: true });

  /* FX:CARD-SPOTLIGHT */
  const SPOT = '.panel,.module-control,.overview-note,.overview-card,.echo-overview-card,.games-card,.games-panel,.echo-panel,.setup-checklist,.permission-summary,.book-card,.archive-record,.server-picker,.rw-panel,.rw-card,.rw-stat,.rw-editor,.echo-starter,.identity-echo-panel,.activity-stat,.activity-note,.setup-check-item,.permission-item,.games-callout,.echo-help,.setup-check-item,.rw-check-item';
  document.addEventListener('pointermove', e => {
    const c = e.target.closest && e.target.closest(SPOT); if (!c) return;
    const r = c.getBoundingClientRect();
    c.style.setProperty('--mx', e.clientX - r.left + 'px');
    c.style.setProperty('--my', e.clientY - r.top + 'px');
  }, { passive: true });


  /* FX:CLICK-RIPPLE */
  /* playful click ripple on action buttons */
  if (!R && FX.clickRipple) {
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
  /* FX:PROGRESS-BAR */
  const top = document.querySelector('.topbar');
  const onScroll = () => {
    const h = Math.max(1, document.documentElement.scrollHeight - innerHeight);
    bar.style.transform = 'scaleX(' + (scrollY / h).toFixed(4) + ')';
    if (top) top.classList.toggle('nx-scrolled', scrollY > 12);
  };
  addEventListener('scroll', onScroll, { passive: true }); onScroll();

  cv.hidden = !FX.stars; glow.hidden = !FX.glow; bar.hidden = !FX.progressBar;
  /* FX:DRAW */
  const line = (x1, y1, x2, y2, color, alpha) => {
    ctx.globalAlpha = alpha; ctx.strokeStyle = color;
    ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
  };
  const wrap = (v, max) => ((v + M) % (max + M * 2) + max + M * 2) % (max + M * 2) - M;
  function draw(t, step) {
    const ease = k => 1 - Math.pow(1 - k, step);
    scroll += (scrollY - scroll) * ease(.12);
    pull += ((over ? 1 : 0) - pull) * ease(.1);
    if (mx > -999) { gx += (mx - gx) * ease(.09); gy += (my - gy) * ease(.09); }
    glow.style.transform = 'translate(' + gx + 'px,' + gy + 'px)';
    ctx.clearRect(0, 0, W, H);
    const pts = P.map(p => {
      p.x = wrap(p.x + p.vx * step, W); p.y = wrap(p.y + p.vy * step, H);
      return { x: p.x, y: wrap(p.y - (R ? 0 : scroll * p.r * .08), H), p };
    });
    pts.forEach((a, i) => {
      ctx.globalAlpha = R ? .55 : .5 + Math.sin(a.p.tw + t * .001 * a.p.ts) * .2;
      ctx.fillStyle = a.p.c;
      ctx.beginPath(); ctx.arc(a.x, a.y, a.p.r, 0, 6.29); ctx.fill();
      for (let j = i + 1; j < pts.length; j++) {
        const b = pts[j], d = Math.hypot(a.x - b.x, a.y - b.y);
        if (d < LINK) line(a.x, a.y, b.x, b.y, '#8eb1d2', (1 - d / LINK) * .18);
      }
    });
    if (!FX.cursorLinks || pull < .01) return;
    pts.map(a => [Math.hypot(a.x - mx, a.y - my), a])
      .filter(n => n[0] < REACH).sort((a, b) => a[0] - b[0]).slice(0, FX.cursorLinks_max)
      .forEach(([d, a]) => line(mx, my, a.x, a.y, '#b4a5ff', (1 - d / REACH) * .6 * pull));
  }
  function frame(t) {
    /* motion is timed against 60 Hz so fast screens match */
    const step = last ? Math.min(3, (t - last) / (1000 / 60)) : 1;
    last = t;
    draw(t, step);
    requestAnimationFrame(frame);
  }
  if (R) draw(0, 0); else requestAnimationFrame(frame);
})();
