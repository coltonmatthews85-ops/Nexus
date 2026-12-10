(() => {
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const body = document.body;
  if (!body) return;

  if (reduceMotion) {
    body.classList.add("nexus-motion-reduced");
    return;
  }

  body.classList.add("nexus-motion-ready");

  const revealTargets = [
    ".page-heading",
    ".module-control",
    ".setup-checklist",
    ".permission-summary",
    ".overview-cards > *",
    ".tab-panel > .section-title",
    ".echo-section.active > .echo-panel",
    ".games-section.active > .games-panel",
    ".work-sidebar",
    ".work-content > .page.active > .panel",
    ".book-card",
    ".archive-record"
  ].join(",");

  const targets = Array.from(document.querySelectorAll(revealTargets));
  targets.forEach((element, index) => {
    if (element.closest(".hidden,[hidden]")) return;
    element.classList.add("nexus-reveal");
    if (element.matches(".overview-cards > *, .book-card, .archive-record")) {
      element.style.setProperty("--motion-order", String(index % 5));
    }
  });

  if ("IntersectionObserver" in window) {
    const observer = new IntersectionObserver((entries, currentObserver) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        entry.target.classList.add("is-in-view");
        currentObserver.unobserve(entry.target);
      });
    }, { threshold: 0.08, rootMargin: "0px 0px -28px 0px" });
    targets.forEach((element) => {
      if (!element.closest(".hidden,[hidden]")) observer.observe(element);
    });
  } else {
    targets.forEach((element) => element.classList.add("is-in-view"));
  }

  const heroArt = document.querySelector(".hero-art");
  const hero = document.querySelector(".hero");
  if (heroArt && hero) {
    let frame = 0;
    let queued = false;
    const updateHeroDepth = () => {
      const bounds = hero.getBoundingClientRect();
      const progress = Math.max(0, Math.min(1, -bounds.top / Math.max(1, bounds.height)));
      heroArt.style.setProperty("--hero-scroll", progress.toFixed(3));
      queued = false;
    };
    const onScroll = () => {
      if (queued) return;
      queued = true;
      frame = window.requestAnimationFrame(updateHeroDepth);
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll, { passive: true });
    updateHeroDepth();
  }

  window.addEventListener("load", () => {
    document.documentElement.classList.add("nexus-motion-loaded");
  }, { once: true });
})();