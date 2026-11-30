// Shared bottom-sheet picker. The native select remains the single source of truth.
export function chooseSelectOption(select, option) {
  const index = Array.from(select.options).indexOf(option);
  if (index < 0 || select.matches(":disabled") || option.disabled || option.hidden
      || option.parentElement?.disabled || option.parentElement?.hidden) return false;
  if (select.selectedIndex !== index) {
    select.selectedIndex = index;
    select.dispatchEvent(new Event("input", { bubbles: true }));
    select.dispatchEvent(new Event("change", { bubbles: true }));
  }
  return true;
}

// Limit only opt-in version selectors, retaining native values and history.
export function pickerOptions(select, query = "", expanded = false) {
  const options = Array.from(select.options).filter(option => !option.hidden && !option.parentElement?.hidden);
  const limit = Number(select.dataset?.pickerLimit) || 0;
  const matches = options.filter(option => !query || (option.label + " " + option.value).toLowerCase().includes(query));
  if (!limit || expanded || query) return { matches, remaining: 0 };
  const recent = options.filter(option => option.value && option.parentElement?.tagName !== "OPTGROUP");
  if (select.id === "updatePull") {
    const number = option => { try { return Number(JSON.parse(option.value).number) || 0; } catch { return 0; } };
    recent.sort((a, b) => number(b) - number(a));
  }
  const displayed = [...options.filter(option => !option.value), ...recent.slice(0, limit)];
  for (const option of options) {
    if (option.selected && !displayed.includes(option)) displayed.push(option);
  }
  return { matches: displayed, remaining: options.length - displayed.length };
}

function selectTitle(select) {
  const explicit = select.getAttribute("aria-label");
  const label = select.labels?.[0];
  const text = label && Array.from(label.childNodes)
    .filter(node => node.nodeType === 3).map(node => node.textContent).join(" ").trim();
  return explicit || text || "选择选项";
}

export function installSelectSheet({ show, close, reset, bindDrag }) {
  const dialog = document.createElement("dialog");
  dialog.id = "homeSelectSheet";
  dialog.className = "model-sheet home-select-sheet";
  dialog.setAttribute("aria-labelledby", "homeSelectSheetTitle");
  dialog.innerHTML = `
    <div class="sheet-handle-zone" data-cp="none"><span class="sheet-handle"></span></div>
    <div class="model-sheet-head"><h2 id="homeSelectSheetTitle">选择选项</h2><button type="button" aria-label="关闭" autofocus>×</button></div>
    <div class="model-sheet-scroll">
      <label class="model-search hidden"><span class="visually-hidden">搜索选项</span><input type="search" placeholder="搜索选项" autocomplete="off"></label>
      <div class="model-choice-list" data-cp-group="off" role="listbox" aria-labelledby="homeSelectSheetTitle"></div>
      <button class="picker-more hidden" type="button">查看更多</button>
    </div>`;
  document.body.append(dialog);
  const title = dialog.querySelector("h2");
  const closeButton = dialog.querySelector(".model-sheet-head button");
  const searchWrap = dialog.querySelector(".model-search");
  const search = searchWrap.querySelector("input");
  const list = dialog.querySelector(".model-choice-list");
  const more = dialog.querySelector(".picker-more");
  let expanded = false;
  let active = null;
  let optionObserver = null;
  const installed = new WeakSet();

  function render() {
    if (!active) return;
    const query = search.value.trim().toLowerCase();
    const options = Array.from(active.options).filter(option => !option.hidden && !option.parentElement?.hidden);
    searchWrap.classList.toggle("hidden", options.length < 9 && !query);
    const { matches, remaining } = pickerOptions(active, query, expanded);
    more.classList.toggle("hidden", !remaining);
    more.textContent = remaining ? `查看更多（${remaining} 项）` : "查看更多";
    list.replaceChildren(...matches.map(option => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "model-choice";
      button.dataset.cp = "tiny";
      button.setAttribute("role", "option");
      button.setAttribute("aria-selected", String(option.selected));
      button.disabled = option.disabled || Boolean(option.parentElement?.disabled) || active.matches(":disabled");
      const content = document.createElement("span");
      const label = document.createElement("strong");
      label.textContent = option.label;
      content.append(label);
      if (option.parentElement?.tagName === "OPTGROUP") {
        const group = document.createElement("small");
        group.textContent = option.parentElement.label;
        content.append(group);
      }
      const check = document.createElement("span");
      check.className = "model-check";
      check.setAttribute("aria-hidden", "true");
      check.textContent = option.selected ? "✓" : "";
      button.append(content, check);
      button.addEventListener("click", () => {
        if (!active || dialog.classList.contains("dialog-closing")) return;
        if (chooseSelectOption(active, option)) close(dialog);
        else render();
      });
      return button;
    }));
    if (!matches.length) {
      const empty = document.createElement("p");
      empty.className = "muted";
      empty.textContent = query ? "没有匹配的选项" : "暂无可选内容";
      list.append(empty);
    }
  }

  function open(select) {
    if (dialog.open || select.matches(":disabled") || !select.isConnected || !select.getClientRects().length) return;
    active = select;
    select.focus({ preventScroll: true });
    select.setAttribute("aria-expanded", "true");
    title.textContent = selectTitle(select);
    search.value = "";
    expanded = false;
    render();
    show(dialog, select);
    dialog.querySelector(".model-sheet-scroll").scrollTop = 0;
    optionObserver = new MutationObserver(() => {
      if (active === select && dialog.open && !dialog.classList.contains("dialog-closing")) {
        if (select.matches(":disabled") || !select.getClientRects().length) close(dialog);
        else render();
      }
    });
    optionObserver.observe(select, { childList: true, subtree: true, attributes: true, characterData: true });
  }

  closeButton.addEventListener("click", () => close(dialog));
  dialog.addEventListener("click", event => { if (event.target === dialog) close(dialog); });
  dialog.addEventListener("cancel", event => { event.preventDefault(); close(dialog); });
  dialog.addEventListener("close", () => {
    optionObserver?.disconnect();
    optionObserver = null;
    const previous = active;
    active = null;
    previous?.setAttribute("aria-expanded", "false");
    reset(dialog);
    if (previous?.isConnected && !previous.matches(":disabled") && previous.getClientRects().length) {
      previous.focus({ preventScroll: true });
    }
  });
  more.addEventListener("click", () => { expanded = true; render(); });
  search.addEventListener("input", render);
  list.addEventListener("keydown", event => {
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    const choices = Array.from(list.querySelectorAll("button:not(:disabled)"));
    if (!choices.length) return;
    event.preventDefault();
    const index = choices.indexOf(document.activeElement);
    const next = event.key === "Home" ? 0 : event.key === "End" ? choices.length - 1
      : event.key === "ArrowDown" ? Math.min(index + 1, choices.length - 1) : Math.max(index - 1, 0);
    choices[next].focus();
  });
  search.addEventListener("keydown", event => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      list.querySelector("button:not(:disabled)")?.focus();
    }
  });
  bindDrag(dialog, dialog.querySelector(".sheet-handle-zone"));

  function enhance(select) {
    if (installed.has(select) || select.hidden || select.multiple || select.size > 1) return;
    installed.add(select);
    const wrap = document.createElement("span");
    wrap.className = "home-select-control";
    wrap.dataset.cp = "tiny";
    const surface = document.createElement("span");
    surface.className = "home-select-surface";
    surface.setAttribute("aria-hidden", "true");
    // The native field still renders the current value and owns form/keyboard semantics.
    // The overlay intercepts pointer activation so the browser picker never opens.
    select.before(wrap);
    wrap.append(select, surface);
    select.setAttribute("aria-haspopup", "dialog");
    select.setAttribute("aria-controls", dialog.id);
    select.setAttribute("aria-expanded", "false");
    const syncHidden = () => { wrap.hidden = select.hidden || select.classList.contains("hidden"); };
    syncHidden();
    new MutationObserver(syncHidden).observe(select, { attributes: true, attributeFilter: ["hidden", "class"] });
    surface.addEventListener("click", event => { event.preventDefault(); event.stopPropagation(); open(select); });
    select.addEventListener("click", event => { event.preventDefault(); open(select); });
    select.addEventListener("keydown", event => {
      if (event.ctrlKey || event.metaKey || (event.altKey && event.key !== "ArrowDown" && event.key !== "ArrowUp")) return;
      if (["Enter", " ", "ArrowDown", "ArrowUp", "ArrowLeft", "ArrowRight", "Home", "End", "PageUp", "PageDown", "F4"].includes(event.key)
          || event.key.length === 1) {
        event.preventDefault();
        open(select);
      }
    });
  }
  document.querySelectorAll("#app select").forEach(enhance);
  // Only watch settings/statistics for later-added fields, not streaming chat content.
  const observer = new MutationObserver(records => {
    for (const record of records) for (const node of record.addedNodes) {
      if (node.nodeType !== 1 || node.closest(".home-select-control")) continue;
      if (node.matches("select")) enhance(node);
      node.querySelectorAll("select").forEach(enhance);
    }
  });
  for (const root of document.querySelectorAll("#settingsView, #statsView")) {
    observer.observe(root, { childList: true, subtree: true });
  }
}
