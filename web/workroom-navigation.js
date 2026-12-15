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
    delete root.dataset.workroomArrival;
    const activation = window.navigation?.activation;
    const navigationType = activation?.navigationType
      ?? window.performance?.getEntriesByType?.("navigation")?.[0]?.type;
    const from = route(activation?.from?.url ?? document.referrer);
    const to = route(location.href);
    const entering = to === "workroom" && (from === "home" || from === "versions");
    const leaving = from === "workroom" && (to === "home" || to === "versions");
    if (navigationType === "reload" || (!entering && !leaving)) {
      transition?.skipTransition();
      return;
    }
    root.dataset.workroomArrival = "";
    if (prefersReducedMotion.matches) {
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

  function backTo(target) {
    const navigation = window.navigation;
    const previous = navigation?.entries?.()[navigation.currentEntry?.index - 1]?.url;
    if (!previous) return false;
    const expected = new URL(target, location.href);
    const actual = new URL(previous);
    const page = route(expected.href);
    if (!page || route(actual.href) !== page) return false;
    if (page === "workroom") {
      // The tools drawer can be restored from the workroom's own history state.
      if (actual.searchParams.get("session") !== expected.searchParams.get("session")
          || actual.searchParams.get("return_state") !== expected.searchParams.get("return_state")
          || (actual.searchParams.get("return") === "chat") !== (expected.searchParams.get("return") === "chat")) return false;
    } else if ((actual.hash || "#/home") !== (expected.hash || "#/home")) return false;
    history.back();
    return true;
  }

  window.workroomNavigation = { backTo };
  if ("onpagereveal" in window) {
    window.addEventListener("pagereveal", event => reveal(event.viewTransition));
  } else reveal(null);
})();
