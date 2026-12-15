(() => {
  const root = document.documentElement;
  const prefersReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

  function route(value) {
    if (!value) return null;
    const url = new URL(value);
    if (url.origin !== location.origin) return null;
    if (["/workroom", "/workroom/", "/workroom/index.html"].includes(url.pathname)) return "workroom";
    if (url.pathname === "/" || url.pathname === "/index.html") {
      return url.searchParams.get("from") === "workroom" ? "versions" : "home";
    }
    return null;
  }

  function reveal(transition) {
    delete root.dataset.workroomMotion;
    delete root.dataset.workroomFallback;
    const activation = window.navigation?.activation;
    const navigationType = activation?.navigationType
      ?? window.performance?.getEntriesByType?.("navigation")?.[0]?.type;
    const from = route(activation?.from?.url ?? document.referrer);
    const to = route(location.href);
    const entering = to === "workroom" && (from === "home" || from === "versions");
    const leaving = from === "workroom" && (to === "home" || to === "versions");
    if (prefersReducedMotion.matches || navigationType === "reload" || (!entering && !leaving)) {
      transition?.skipTransition();
      return;
    }
    const direction = from === "home" || to === "versions" ? "forward" : "back";
    if (!transition) {
      root.dataset.workroomFallback = direction;
      return;
    }
    root.dataset.workroomMotion = direction;
    const clear = () => { delete root.dataset.workroomMotion; };
    transition.finished.then(clear, clear);
  }

  if ("onpagereveal" in window) {
    window.addEventListener("pagereveal", event => reveal(event.viewTransition));
  } else reveal(null);
})();
