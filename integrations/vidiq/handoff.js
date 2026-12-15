// Only act on the specific edit page explicitly opened from Shorts Studio.
(() => {
  if (location.hash !== "#shorts-studio-vidiq") return;
  const initialPath = location.pathname;
  const deadline = Date.now() + 30000;
  const timer = setInterval(() => {
    if (location.pathname !== initialPath || location.hash !== "#shorts-studio-vidiq" || Date.now() > deadline) {
      clearInterval(timer);
      return;
    }
    const roots = [document];
    for (const root of roots) {
      for (const node of root.querySelectorAll("*")) {
        if (node.shadowRoot) roots.push(node.shadowRoot);
      }
      for (const button of root.querySelectorAll("button, [role='button']")) {
        const label = (button.getAttribute("aria-label") || button.innerText || "").trim();
        if (/^magic fill$/i.test(label) && button.getClientRects().length && !button.disabled) {
          clearInterval(timer);
          button.click();
          return;
        }
      }
    }
  }, 1500);
})();
