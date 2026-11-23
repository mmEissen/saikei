// Page behaviour around the htmx swaps:
// - keep the tree view anchored to the bottom (where the root and current work are);
// - the details panel: open from the URL hash (#branch-<id>), outline the open branch in the
//   tree, close with Escape or the × button, and close when its branch disappears.
(function () {
  const scroller = document.getElementById("tree-scroll");
  const panel = document.getElementById("panel");
  if (!scroller || !panel) return;
  scroller.scrollTop = scroller.scrollHeight;

  function openBranchId() {
    const content = panel.firstElementChild;
    return content ? content.getAttribute("data-branch-id") : null;
  }

  function markSelected() {
    const id = openBranchId();
    document.querySelectorAll(".branch-tree g.branch.selected").forEach((g) => g.classList.remove("selected"));
    if (id) {
      const g = document.querySelector(`.branch-tree g.branch[data-branch-id="${id}"]`);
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
    } else if (event.detail.target.id === "panel") {
      // Fresh panel content is the catch-up. Clearing the mark before the swap also keeps
      // the removal of the focused field (reported as focus leaving the panel) from
      // triggering another reload.
      reloadSkipped = false;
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
      const id = openBranchId();
      if (id) history.replaceState(null, "", `#branch-${id}`);
      markSelected();
      // After creating a sub-branch the server marks where to continue typing.
      const next = panel.querySelector("[data-autofocus]");
      if (next) {
        next.focus();
        next.setSelectionRange(next.value.length, next.value.length);
      }
    }
  });
  function isPanelField(element) {
    return Boolean(element && element.closest && element.closest(".branch-panel input, .branch-panel textarea"));
  }

  function showSaveError(message) {
    const status = document.getElementById("save-status");
    if (!status) return;
    const error = document.createElement("span");
    error.className = "error";
    error.textContent = message;
    status.replaceChildren(error);
  }

  // A panel reload that fails (its branch was pruned or removed) closes the panel; a field's
  // save that fails says so, instead of leaving "Saving…" on screen.
  document.body.addEventListener("htmx:responseError", (event) => {
    if (isPanelField(event.detail.elt)) {
      const code = event.detail.xhr.status;
      showSaveError(code === 404 ? "Not saved: this branch no longer exists" : `Not saved (error ${code})`);
    } else if (event.detail.target && event.detail.target.id === "panel") {
      closePanel();
    }
  });
  document.body.addEventListener("htmx:sendError", (event) => {
    if (isPanelField(event.detail.elt)) showSaveError("Not saved: the server is not reachable");
  });

  // Live reloads of the panel are skipped while focus is inside it (so typing is never
  // overwritten). Remember a skipped one and catch up as soon as focus leaves the panel.
  let reloadSkipped = false;
  document.body.addEventListener("htmx:sseMessage", () => {
    if (document.activeElement && document.activeElement.closest(".branch-panel")) reloadSkipped = true;
  });
  document.addEventListener("focusout", (event) => {
    if (!reloadSkipped || !panel.contains(event.target)) return;
    if (event.relatedTarget && panel.contains(event.relatedTarget)) return;
    // Not yet: the window went to the background (focus returns to the same field), or a
    // new sub-branch title is still being typed (it is never auto-saved; a reload would drop it).
    if (!document.hasFocus()) return;
    const pendingTitle = panel.querySelector(".new-child-field");
    if (pendingTitle && pendingTitle.value.trim()) return;
    reloadSkipped = false;
    const id = openBranchId();
    if (id) {
      htmx.ajax("GET", `/branches/${id}`, { target: "#panel", swap: "innerHTML", headers: { "X-Catch-Up": "1" } });
    }
  });
  // A catch-up that arrives after the panel was closed must not reopen it.
  document.body.addEventListener("htmx:beforeSwap", (event) => {
    const headers = event.detail.requestConfig && event.detail.requestConfig.headers;
    if (event.detail.target.id === "panel" && headers && headers["X-Catch-Up"] && !openBranchId()) {
      event.detail.shouldSwap = false;
    }
  });

  document.addEventListener("click", (event) => {
    if (event.target.closest("[data-close-panel]")) closePanel();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      // In a field, Escape first leaves it (which saves); a second Escape closes the panel.
      const field = event.target.closest && event.target.closest(".branch-panel input, .branch-panel textarea");
      if (field) {
        field.blur();
        return;
      }
      if (openBranchId()) {
        closePanel();
        return;
      }
    }
    // Branches in the tree are focusable; Enter or Space opens them like a click.
    const branch = event.target.closest && event.target.closest(".branch-tree g.branch");
    if (branch && (event.key === "Enter" || event.key === " ")) {
      event.preventDefault();
      branch.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    }
  });

  // New sub-branch field: Enter opens the new branch, Shift+Enter stays to add another.
  let stayAfterCreate = false;
  document.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && event.target.matches && event.target.matches(".new-child-field")) {
      event.preventDefault();
      stayAfterCreate = event.shiftKey;
    }
  }, true);
  document.body.addEventListener("htmx:configRequest", (event) => {
    if (event.detail.elt.matches && event.detail.elt.matches(".new-child-field")) {
      event.detail.parameters.stay = stayAfterCreate ? "1" : "0";
    }
  });

  // Autosave feedback: "Saving…" while a field's request runs; the response fills in the rest.
  document.body.addEventListener("htmx:beforeRequest", (event) => {
    if (event.detail.elt.closest(".branch-panel input, .branch-panel textarea")) {
      const status = document.getElementById("save-status");
      if (status) status.textContent = event.detail.elt.matches(".new-child-field") ? "Creating…" : "Saving…";
    }
  });

  // The goal text area grows with its content (CSS field-sizing where supported).
  if (!CSS.supports("field-sizing", "content")) {
    const grow = (area) => {
      area.style.height = "auto";
      area.style.height = `${area.scrollHeight}px`;
    };
    document.addEventListener("input", (event) => {
      if (event.target.matches && event.target.matches(".goal-field")) grow(event.target);
    });
    document.body.addEventListener("htmx:afterSwap", () => {
      document.querySelectorAll(".goal-field").forEach(grow);
    });
  }

  const match = /^#branch-(\d+)$/.exec(location.hash);
  if (match) htmx.ajax("GET", `/branches/${match[1]}`, { target: "#panel", swap: "innerHTML" });
})();
