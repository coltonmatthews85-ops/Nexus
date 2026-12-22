/* NEXUS ambient motion — floating constellation, soft cursor glow, scroll progress.
   Decorative only. No page logic is touched. Respects prefers-reduced-motion. */
(() => {
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const body = document.body;
  if (!body) return;

  body.classList.add("nx-enter");

  const add = (tag, id) => {
    const element = document.createElement(tag);
    element.id = id;
    body.prepend(element);
    return element;
  };

  const bar = add("div", "nx-bar");
  const glow = add("div", "nx-glow");
  const canvas = add("canvas", "nx-stars");
  const ctx = canvas.getContext("2d", { alpha: true });
  if (!ctx) {
    bar.remove();
    glow.remove();
    canvas.remove();
    return;
  }

  let width = 0;
  let height = 0;
  let pixelRatio = 1;
  let particles = [];
  let pointerX = window.innerWidth / 2;
  let pointerY = window.innerHeight / 3;
  let glowX = pointerX;
  let glowY = pointerY;
  let lastFrame = 0;
  let frameRequest = 0;

  const COLORS = ["#dcecff", "#a9c8e8", "#b4a5ff", "#8f78ff", "#a9d9ca"];

  const createParticle = (x, y) => ({
    x,
    y,
    vx: (Math.random() - 0.5) * 0.18,
    vy: (Math.random() - 0.5) * 0.18,
    radius: Math.random() * 0.85 + 0.45,
    color: COLORS[Math.random() * COLORS.length | 0],
    phase: Math.random() * Math.PI * 2,
    twinkle: Math.random() * 0.9 + 0.35
  });

  const resize = () => {
    const oldWidth = width || window.innerWidth;
    const oldHeight = height || window.innerHeight;
    width = Math.max(1, window.innerWidth);
    height = Math.max(1, window.innerHeight);
    pixelRatio = Math.min(window.devicePixelRatio || 1, 2.5);

    canvas.width = Math.round(width * pixelRatio);
    canvas.height = Math.round(height * pixelRatio);
    canvas.style.width = width + "px";
    canvas.style.height = height + "px";
    ctx.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);

    if (particles.length) {
      const scaleX = width / oldWidth;
      const scaleY = height / oldHeight;
      particles.forEach((particle) => {
        particle.x *= scaleX;
        particle.y *= scaleY;
      });
    } else {
      const count = Math.min(80, Math.max(28, Math.floor(width / 16)));
      particles = Array.from({ length: count }, () =>
        createParticle(Math.random() * width, Math.random() * height)
      );
    }
  };

  resize();
  window.addEventListener("resize", resize, { passive: true });

  window.addEventListener("pointermove", (event) => {
    pointerX = event.clientX;
    pointerY = event.clientY;
  }, { passive: true });

  const SPOTLIGHT_TARGETS = [
    ".panel", ".module-control", ".overview-note", ".overview-card",
    ".echo-overview-card", ".games-card", ".games-panel", ".echo-panel",
    ".setup-checklist", ".permission-summary", ".book-card", ".archive-record",
    ".server-picker", ".rw-panel", ".rw-card", ".rw-stat", ".rw-editor",
    ".echo-starter", ".identity-echo-panel", ".activity-stat", ".activity-note",
    ".setup-check-item", ".permission-item", ".games-callout", ".echo-help",
    ".rw-check-item"
  ].join(",");

  document.addEventListener("pointermove", (event) => {
    const card = event.target.closest && event.target.closest(SPOTLIGHT_TARGETS);
    if (!card) return;
    const bounds = card.getBoundingClientRect();
    card.style.setProperty("--mx", (event.clientX - bounds.left) + "px");
    card.style.setProperty("--my", (event.clientY - bounds.top) + "px");
  }, { passive: true });

  /* Button ripple stays separate from the ambient background animation. */
  if (!reducedMotion) {
    const RIPPLE_TARGETS = ".btn,.primary-button,.games-button,.echo-button,.rw-btn,button.save,.term-cmds button";
    document.addEventListener("pointerdown", (event) => {
      const button = event.target.closest && event.target.closest(RIPPLE_TARGETS);
      if (!button || button.disabled) return;
      if (getComputedStyle(button).position === "static") button.style.position = "relative";
      const bounds = button.getBoundingClientRect();
      const diameter = Math.max(bounds.width, bounds.height) * 1.9;
      const ripple = document.createElement("span");
      ripple.className = "nx-ripple";
      ripple.style.width = ripple.style.height = diameter + "px";
      ripple.style.left = (event.clientX - bounds.left - diameter / 2) + "px";
      ripple.style.top = (event.clientY - bounds.top - diameter / 2) + "px";
      button.appendChild(ripple);
      window.setTimeout(() => ripple.remove(), 620);
    }, { passive: true });
  }

  const topbar = document.querySelector(".topbar");
  const updateScroll = () => {
    const scrollableHeight = Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
    const progress = Math.max(0, Math.min(1, window.scrollY / scrollableHeight));
    bar.style.transform = "scaleX(" + progress.toFixed(4) + ")";
    if (topbar) topbar.classList.toggle("nx-scrolled", window.scrollY > 12);
  };
  window.addEventListener("scroll", updateScroll, { passive: true });
  updateScroll();

  const draw = (timestamp = 0) => {
    const elapsed = lastFrame ? Math.min(48, timestamp - lastFrame) : 16.67;
    lastFrame = timestamp;

    /* Frame-rate-independent easing: the glow glides toward the pointer instead of snapping. */
    if (!reducedMotion) {
      const ease = 1 - Math.exp(-elapsed / 145);
      glowX += (pointerX - glowX) * ease;
      glowY += (pointerY - glowY) * ease;
      glow.style.transform = "translate3d(" + glowX.toFixed(2) + "px," + glowY.toFixed(2) + "px,0)";
    }

    ctx.clearRect(0, 0, width, height);

    particles.forEach((particle) => {
      if (!reducedMotion) {
        particle.x += particle.vx * elapsed / 16.67;
        particle.y += particle.vy * elapsed / 16.67;
        if (particle.x < -8) particle.x = width + 8;
        else if (particle.x > width + 8) particle.x = -8;
        if (particle.y < -8) particle.y = height + 8;
        else if (particle.y > height + 8) particle.y = -8;
      }
    });

    const points = particles.map((particle) => ({
      x: particle.x,
      y: ((particle.y - window.scrollY * particle.radius * 0.1) % height + height) % height,
      radius: particle.radius,
      color: particle.color,
      phase: particle.phase + timestamp * 0.001 * particle.twinkle
    }));

    /* Fine, soft constellation threads between nearby drifting points.
       Deliberately no lines are tethered to the mouse pointer. */
    for (let i = 0; i < points.length; i++) {
      const point = points[i];
      const alpha = reducedMotion ? 0.42 : 0.3 + (Math.sin(point.phase) + 1) * 0.09;

      ctx.globalAlpha = alpha;
      ctx.fillStyle = point.color;
      ctx.beginPath();
      ctx.arc(point.x, point.y, point.radius, 0, Math.PI * 2);
      ctx.fill();

      for (let j = i + 1; j < points.length; j++) {
        const other = points[j];
        const distance = Math.hypot(point.x - other.x, point.y - other.y);
        if (distance >= 112) continue;

        ctx.globalAlpha = (1 - distance / 112) * 0.14;
        ctx.strokeStyle = "#dcecff";
        ctx.lineWidth = 0.7;
        ctx.beginPath();
        ctx.moveTo(point.x, point.y);
        ctx.lineTo(other.x, other.y);
        ctx.stroke();
      }
    }

    ctx.globalAlpha = 1;
    if (!reducedMotion) frameRequest = window.requestAnimationFrame(draw);
  };

  draw();
  window.addEventListener("pagehide", () => {
    if (frameRequest) window.cancelAnimationFrame(frameRequest);
  }, { once: true });
})();
