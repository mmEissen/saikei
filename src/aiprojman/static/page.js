// Page behaviour around the htmx swaps:
// - keep the tree view anchored to the bottom (where the root and current work are);
// - the details panel: open from the URL hash (#goal-<id>), outline the open goal in the
//   tree, close with Escape or the × button, and close when its goal disappears.
(function () {
  const scroller = document.getElementById("tree-scroll");
  const panel = document.getElementById("panel");
  if (!scroller || !panel) return;
  scroller.scrollTop = scroller.scrollHeight;

  function openGoalId() {
    const content = panel.firstElementChild;
    return content ? content.getAttribute("data-goal-id") : null;
  }

  function markSelected() {
    const id = openGoalId();
    document.querySelectorAll(".goal-tree g.goal.selected").forEach((g) => g.classList.remove("selected"));
    if (id) {
      const g = document.querySelector(`.goal-tree g.goal[data-goal-id="${id}"]`);
      if (g) g.classList.add("selected");
    }
  }

  function closePanel() {
    panel.innerHTML = "";
    history.replaceState(null, "", location.pathname + location.search);
    markSelected();
  }

  let fromBottom = null;
  document.body.addEventListener("htmx:beforeSwap", (event) => {
    if (event.detail.target.id === "tree") {
      fromBottom = scroller.scrollHeight - scroller.scrollTop;
    }
  });
  document.body.addEventListener("htmx:afterSwap", (event) => {
    const target = event.detail.target;
    if (target.id === "tree") {
      if (fromBottom !== null) {
        scroller.scrollTop = scroller.scrollHeight - fromBottom;
        fromBottom = null;
      }
      markSelected();
    } else if (target.id === "panel") {
      const id = openGoalId();
      if (id) history.replaceState(null, "", `#goal-${id}`);
      markSelected();
    }
  });
  // A panel reload that fails (its goal was pruned or removed) closes the panel.
  document.body.addEventListener("htmx:responseError", (event) => {
    if (event.detail.target && event.detail.target.id === "panel") closePanel();
  });

  document.addEventListener("click", (event) => {
    if (event.target.closest("[data-close-panel]")) closePanel();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && openGoalId()) {
      closePanel();
      return;
    }
    // Goals in the tree are focusable; Enter or Space opens them like a click.
    const goal = event.target.closest && event.target.closest(".goal-tree g.goal");
    if (goal && (event.key === "Enter" || event.key === " ")) {
      event.preventDefault();
      goal.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    }
  });

  const match = /^#goal-(\d+)$/.exec(location.hash);
  if (match) htmx.ajax("GET", `/goals/${match[1]}`, { target: "#panel", swap: "innerHTML" });
})();
