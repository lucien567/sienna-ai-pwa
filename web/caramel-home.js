/* Bridge Caramel Pudding's visual exit to native dialog lifecycle. */
(() => {
  const closing = new WeakSet();
  window.homeCaramelCloseDialog = async (dialog) => {
    if (!dialog?.open || closing.has(dialog)) return;
    const cp = window.CaramelPudding;
    if (!cp || !dialog.classList.contains("cp-pop") || window.matchMedia("(prefers-reduced-motion: reduce)").matches) { dialog.close(); return; }
    closing.add(dialog);
    dialog.classList.add("dialog-closing");
    try {
      // Do not use 'hide': the native dialog must leave the top layer and emit close.
      await cp.out(dialog);
    } finally {
      if (dialog.open) dialog.close();
      dialog.classList.remove("cp-out", "dialog-closing");
      closing.delete(dialog);
    }
  };
  window.addEventListener("DOMContentLoaded", () => document.querySelectorAll("dialog.cp-pop").forEach(dialog => {
    // Existing specialized cancel handlers still own their cleanup.
    dialog.addEventListener("cancel", event => {
      if (event.defaultPrevented) return;
      event.preventDefault();
      window.homeCaramelCloseDialog(dialog);
    });
  }));
})();
