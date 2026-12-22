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

  let order = 0;
  const observer = "IntersectionObserver" in window
    ? new IntersectionObserver((entries, currentObserver) => {
        entries.forEach((entry) => {
          if (!entry.isIntersecting) return;
          entry.target.classList.add("is-in-view");
          currentObserver.unobserve(entry.target);
        });
      }, { threshold: 0.08, rootMargin: "0px 0px -28px 0px" })
    : null;

  const prepareTarget = (element) => {
    if (!(element instanceof HTMLElement) || element.closest(".hidden,[hidden]")) return;
    if (!element.classList.contains("nexus-reveal")) {
      element.classList.add("nexus-reveal");
      if (element.matches(".overview-cards > *, .book-card, .archive-record")) {
        element.style.setProperty("--motion-order", String(order++ % 5));
      }
    }
    if (observer) observer.observe(element);
    else element.classList.add("is-in-view");
  };

  const scanTargets = (root = document) => {
    if (root instanceof Element && root.matches(revealTargets)) prepareTarget(root);
    root.querySelectorAll?.(revealTargets).forEach(prepareTarget);
  };
  scanTargets();

  // Dashboard content appears after sign-in and tabs reveal hidden panels later.
  // Watch those state changes so newly visible sections receive the same treatment.
  const visibilityObserver = new MutationObserver((mutations) => {
    mutations.forEach((mutation) => {
      if (mutation.type === "childList") {
        mutation.addedNodes.forEach((node) => {
          if (node instanceof Element) scanTargets(node);
        });
      } else if (mutation.type === "attributes") {
        const element = mutation.target;
        if (element instanceof Element && !element.closest(".hidden,[hidden]")) {
          scanTargets(element);
          element.querySelectorAll?.(revealTargets).forEach(prepareTarget);
        }
      }
    });
  });
  visibilityObserver.observe(document.body, {
    subtree: true, childList: true, attributes: true, attributeFilter: ["class", "hidden"]
  });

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