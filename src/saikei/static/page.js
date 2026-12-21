// Page behaviour around the htmx swaps:
// - keep the tree view anchored to the bottom (where the root and current work are);
// - the tree: HTML branch links over an SVG layer with the edges;
// - the details panel: open from the URL hash (#branch-<id>), outline the open branch in the
//   tree, close with Escape or the × button, and close when its branch disappears;
// - "+ Add child" opens the new sub-branch field;
// - the compost panel (#compost): drag a pruned branch onto the tree to restore it.
(function () {
  const scroller = document.getElementById("tree-scroll");
  const panel = document.getElementById("panel");
  if (!scroller || !panel) return;
  scroller.scrollTop = scroller.scrollHeight;

  function openBranchId() {
    const content = panel.firstElementChild;
    return content ? content.getAttribute("data-branch-id") : null;
  }

  function compostOpen() {
    return Boolean(panel.querySelector(':scope > [data-panel="compost"]'));
  }

  function markSelected() {
    const id = openBranchId();
    document.querySelectorAll(".branch-tree .branch.selected").forEach((g) => g.classList.remove("selected"));
    if (id) {
      const g = document.querySelector(`.branch-tree .branch[data-branch-id="${id}"]`);
      if (g) g.classList.add("selected");
    }
  }

  function closePanel() {
    panel.innerHTML = "";
    history.replaceState(null, "", location.pathname + location.search);
    markSelected();
  }

  const resizer = document.querySelector(".panel-resizer");
  const PANEL_DEFAULT = 360;
  const PANEL_MIN = 280;
  const PANEL_STEP = 16;

  function setPanelWidth(width, store = true) {
    const max = Math.max(PANEL_MIN, window.innerWidth - 48);
    const clamped = Math.round(Math.min(max, Math.max(PANEL_MIN, width)));
    panel.style.setProperty("--panel-width", `${clamped}px`);
    resizer.setAttribute("aria-valuenow", String(clamped));
    if (store) localStorage.setItem("panelWidth", String(clamped));
  }

  function currentPanelWidth() {
    return Number(resizer.getAttribute("aria-valuenow")) || PANEL_DEFAULT;
  }

  setPanelWidth(Number(localStorage.getItem("panelWidth")) || PANEL_DEFAULT, false);
  window.addEventListener("resize", () => setPanelWidth(currentPanelWidth(), false));
  resizer.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    resizer.setPointerCapture(event.pointerId);
    resizer.classList.add("dragging");
    const startX = event.clientX;
    const startWidth = panel.getBoundingClientRect().width;
    const move = (e) => setPanelWidth(startWidth + startX - e.clientX);
    const stop = () => {
      resizer.classList.remove("dragging");
      resizer.removeEventListener("pointermove", move);
      resizer.removeEventListener("pointerup", stop);
      resizer.removeEventListener("pointercancel", stop);
    };
    resizer.addEventListener("pointermove", move);
    resizer.addEventListener("pointerup", stop);
    resizer.addEventListener("pointercancel", stop);
  });
  resizer.addEventListener("keydown", (event) => {
    const step = { ArrowLeft: PANEL_STEP, ArrowRight: -PANEL_STEP }[event.key];
    if (step === undefined) return;
    event.preventDefault();
    setPanelWidth(currentPanelWidth() + step);
  });
  resizer.addEventListener("dblclick", () => {
    localStorage.removeItem("panelWidth");
    setPanelWidth(PANEL_DEFAULT, false);
  });

  let fromBottom = null;
  let doneChildrenOpen = false;
  document.addEventListener("toggle", (event) => {
    if (event.target.matches && event.target.matches(".branch-panel .done-children")) doneChildrenOpen = event.target.open;
  }, true);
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
      // An empty panel (after a prune) is a closed one.
      const id = openBranchId();
      if (compostOpen()) history.replaceState(null, "", "#compost");
      else if (!id) closePanel();
      else history.replaceState(null, "", `#branch-${id}`);
      markSelected();
      const doneChildren = panel.querySelector(".done-children");
      if (doneChildren) doneChildren.open = doneChildrenOpen;
      // The server marks where to continue: a field after creating a sub-branch (cursor at
      // the end), or the Confirm button of a status change.
      const next = panel.querySelector("[data-autofocus]");
      if (next) {
        next.focus();
        if (next.matches("input, textarea")) next.setSelectionRange(next.value.length, next.value.length);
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

  function showMoveError(message) {
    const status = document.getElementById("move-status");
    if (!status) return;
    const error = document.createElement("span");
    error.className = "error";
    error.textContent = message;
    status.replaceChildren(error);
  }

  // Cancel on a reparent confirm in the status line: nothing changes, the line clears.
  document.addEventListener("click", (event) => {
    if (!event.target.closest("[data-clear-move-status]")) return;
    const status = document.getElementById("move-status");
    if (status) status.replaceChildren();
  });

  // A panel reload that fails (its branch was pruned or removed) closes the panel; a field's
  // save that fails says so, instead of leaving "Saving…" on screen.
  document.body.addEventListener("htmx:responseError", (event) => {
    if (event.detail.target && event.detail.target.id === "move-status") {
      const code = event.detail.xhr.status;
      showMoveError(code === 404 ? "Not moved: this branch no longer exists" : `Not moved (error ${code})`);
    } else if (isPanelField(event.detail.elt)) {
      const code = event.detail.xhr.status;
      showSaveError(code === 404 ? "Not saved: this branch no longer exists" : `Not saved (error ${code})`);
    } else if (event.detail.target && event.detail.target.id === "panel") {
      closePanel();
    }
  });
  document.body.addEventListener("htmx:sendError", (event) => {
    if (event.detail.target && event.detail.target.id === "move-status") {
      showMoveError("Not moved: the server is not reachable");
    }
    if (isPanelField(event.detail.elt)) showSaveError("Not saved: the server is not reachable");
  });

  document.addEventListener("submit", (event) => {
    const form = event.target.closest("#proposals form");
    if (!form || event.defaultPrevented) return;
    event.preventDefault();
    htmx.process(form);
    htmx.trigger(form, "submit");
  });
  let openProposals = [];
  document.body.addEventListener("htmx:beforeSwap", (event) => {
    if (event.detail.target.id !== "proposals" || event.detail.requestConfig.verb !== "get") return;
    if (event.detail.target.querySelector(".proposal-reason:focus, .proposal-reason:not(:placeholder-shown)")) {
      event.detail.shouldSwap = false;
      return;
    }
    openProposals = [...event.detail.target.querySelectorAll(".proposal:has(.proposal-changes[open])")]
      .map((form) => form.getAttribute("aria-label"));
  });
  document.body.addEventListener("htmx:afterSwap", (event) => {
    if (event.detail.target.id !== "proposals") return;
    for (const form of event.detail.target.querySelectorAll(".proposal")) {
      if (openProposals.includes(form.getAttribute("aria-label"))) {
        form.querySelector(".proposal-changes").open = true;
      }
    }
    openProposals = [];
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
  // Comment boxes are never auto-saved: carry unsent text over any re-render of the panel
  // (live reload, sending in another thread). The box that was just sent starts empty.
  let drafts = new Map();
  document.body.addEventListener("htmx:beforeSwap", (event) => {
    if (event.detail.target.id !== "panel") return;
    const sent = event.detail.requestConfig && event.detail.requestConfig.elt;
    drafts = new Map();
    panel.querySelectorAll(".comment-field").forEach((field) => {
      if (field !== sent && field.value.trim()) drafts.set(field.getAttribute("hx-post"), field.value);
    });
  });
  document.body.addEventListener("htmx:afterSwap", (event) => {
    if (event.detail.target.id !== "panel") return;
    panel.querySelectorAll(".comment-field").forEach((field) => {
      const draft = drafts.get(field.getAttribute("hx-post"));
      if (draft !== undefined) field.value = draft;
    });
    drafts = new Map();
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
      // An open status or estimate menu closes itself on Escape; the panel stays.
      if (panel.querySelector(".panel-menu:popover-open")) return;
      if (openBranchId() || compostOpen()) {
        closePanel();
        return;
      }
    }
    // Branches in the tree are focusable; Enter or Space opens them like a click.
    const branch = event.target.closest && event.target.closest(".branch-tree .branch");
    if (branch && (event.key === "Enter" || event.key === " ")) {
      event.preventDefault();
      branch.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    }
  });

  // Undo/redo: cmd-z / ctrl-z undoes the newest change to the tree, cmd-shift-z, ctrl-shift-z
  // and ctrl-y redo. In a text field the browser's own text undo applies instead.
  let historyStatusTimer = null;
  document.addEventListener("keydown", (event) => {
    if (!(event.metaKey || event.ctrlKey) || event.altKey) return;
    const key = event.key.toLowerCase();
    const redo = (key === "z" && event.shiftKey) || (key === "y" && event.ctrlKey && !event.shiftKey);
    if (key !== "z" && !redo) return;
    if (document.querySelector("#proposals .proposal")) return;
    if (event.target.closest && event.target.closest("input, textarea, [contenteditable]")) return;
    event.preventDefault();
    htmx.ajax("POST", redo ? "/redo" : "/undo", { target: "#history-status", swap: "innerHTML" });
  });
  document.body.addEventListener("htmx:afterSwap", (event) => {
    if (event.detail.target.id !== "history-status") return;
    clearTimeout(historyStatusTimer);
    historyStatusTimer = setTimeout(() => event.detail.target.replaceChildren(), 4000);
  });
  // Move and restore results clear the same way; a reparent confirm waits for an answer.
  let moveStatusTimer = null;
  document.body.addEventListener("htmx:afterSwap", (event) => {
    const status = event.detail.target;
    if (status.id !== "move-status") return;
    clearTimeout(moveStatusTimer);
    if (status.querySelector(".confirm")) return;
    moveStatusTimer = setTimeout(() => status.replaceChildren(), 4000);
  });

  // Panel menus (status, estimate): each opens under its trigger with the current item
  // focused; arrow keys move between the items. Esc and outside clicks close it natively.
  // Placed before it shows (beforetoggle), focused once shown (toggle).
  function openingPanelMenu(event) {
    const menu = event.target;
    return menu.matches && menu.matches(".panel-menu") && event.newState === "open" ? menu : null;
  }
  document.addEventListener("beforetoggle", (event) => {
    const menu = openingPanelMenu(event);
    if (!menu) return;
    const rect = panel.querySelector(`[popovertarget="${menu.id}"]`).getBoundingClientRect();
    menu.style.top = `${rect.bottom + 4}px`;
    menu.style.left = `${rect.left}px`;
  }, true);
  document.addEventListener("toggle", (event) => {
    const menu = openingPanelMenu(event);
    if (menu) menu.querySelector('[aria-checked="true"]').focus();
  }, true);
  document.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    const item = event.target.closest && event.target.closest(".panel-menu button");
    if (!item) return;
    event.preventDefault();
    const items = [...item.parentElement.querySelectorAll("button")];
    const step = event.key === "ArrowDown" ? 1 : -1;
    items[(items.indexOf(item) + step + items.length) % items.length].focus();
  });

  // "+ Add child" opens the new sub-branch field; leaving it empty (Escape blurs) closes it
  // again. A typed title keeps it open, so the text is not lost.
  // Pressing the button must not move focus: Safari and Firefox would move it to the body,
  // and the catch-up reload on leaving the panel would replace the just-opened field.
  // The same holds for the menu triggers and items: the reload would eat the click.
  document.addEventListener("mousedown", (event) => {
    const pressed = ".branch-panel .add-child, .branch-panel .edit-details, .branch-panel [popovertarget], .panel-menu button";
    if (event.target.closest && event.target.closest(pressed)) event.preventDefault();
  });
  document.addEventListener("click", (event) => {
    const button = event.target.closest && event.target.closest(".branch-panel .add-child");
    if (!button) return;
    const adder = button.nextElementSibling;
    button.hidden = true;
    adder.hidden = false;
    adder.querySelector(".new-child-field").focus();
  });
  document.addEventListener("focusout", (event) => {
    const field = event.target;
    if (!field.matches || !field.matches(".new-child-field") || field.value.trim()) return;
    if (!panel.contains(field)) return;
    const adder = field.closest(".new-child");
    adder.hidden = true;
    adder.previousElementSibling.hidden = false;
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

  // Closing or reloading the page fires no blur: send the focused field's text on the way
  // out (keepalive outlives the page; HX-Request passes the server's request guard).
  window.addEventListener("pagehide", () => {
    const field = document.activeElement;
    if (!field || !field.matches || !field.matches(".branch-panel .title-field, .branch-panel .goal-field, .branch-panel .details-field")) return;
    fetch(field.getAttribute("hx-post"), {
      method: "POST",
      keepalive: true,
      headers: { "HX-Request": "true" },
      body: new URLSearchParams({ [field.name]: field.value }),
    });
  });

  // Autosave feedback: "Saving…" while a field's request runs; the response fills in the rest.
  document.body.addEventListener("htmx:beforeRequest", (event) => {
    if (event.detail.elt.closest(".branch-panel input, .branch-panel textarea")) {
      const status = document.getElementById("save-status");
      if (status) status.textContent = event.detail.elt.matches(".new-child-field") ? "Creating…" : "Saving…";
    }
  });

  // Details show rendered; ✎ swaps in the text area (so rendered text can be selected
  // without editing). Leaving the text area saves it and shows the rendered result, in
  // place: replacing the panel would drop the click that moved focus away.
  document.addEventListener("click", (event) => {
    const button = event.target.closest && event.target.closest(".branch-panel .edit-details");
    if (!button) return;
    const section = button.closest(".details");
    const field = section.querySelector(".details-field");
    button.hidden = true;
    section.querySelector(".details-view").hidden = true;
    field.hidden = false;
    field.focus();
    field.setSelectionRange(field.value.length, field.value.length);
    if (!CSS.supports("field-sizing", "content")) grow(field);
  });
  document.addEventListener("focusout", (event) => {
    const field = event.target;
    if (!field.matches || !field.matches(".branch-panel .details-field") || field.hidden) return;
    // The window went to the background: focus returns to the field, keep editing.
    if (!document.hasFocus()) return;
    const section = field.closest(".details");
    const view = section.querySelector(".details-view");
    field.hidden = true;
    view.hidden = false;
    section.querySelector(".edit-details").hidden = false;
    const url = field.getAttribute("hx-post");
    // Unchanged text records nothing (no history entry), so always saving is harmless.
    htmx.ajax("POST", url, {
      source: field, target: "#save-status", swap: "innerHTML", values: { details: field.value },
    }).then(() => htmx.ajax("GET", url, { target: view, swap: "innerHTML" }));
  });

  // Comment boxes send as in Claude for VS Code: Enter sends, Shift+Enter starts a new line.
  document.addEventListener("keydown", (event) => {
    const field = event.target;
    if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
    if (!field.matches || !field.matches(".branch-panel .comment-field")) return;
    event.preventDefault();
    if (field.value.trim()) htmx.trigger(field, "send");
  });

  // The goal text area grows with its content (CSS field-sizing where supported).
  function grow(area) {
    area.style.height = "auto";
    area.style.height = `${area.scrollHeight}px`;
  }
  if (!CSS.supports("field-sizing", "content")) {
    document.addEventListener("input", (event) => {
      if (event.target.matches && event.target.matches(".goal-field, .details-field, .comment-field")) grow(event.target);
    });
    document.body.addEventListener("htmx:afterSwap", () => {
      document.querySelectorAll(".goal-field").forEach(grow);
    });
  }

  // Drag a branch up or down to reprioritise it. Drop spots are the gaps between rows
  // (new row); spots below the parent's row or in the done rows are not offered,
  // so the nearest allowed spot is used. Dropping onto another branch (its square or label)
  // reparents under it instead; the branch itself, its descendants, done branches and its
  // current parent are not offered. Holding shift drags the open sub-branches along: they
  // slide with it, and the drop moves them into rows directly above it (shift at release
  // decides). Live tree refreshes wait until the drag ends.
  const DRAG_THRESHOLD = 4;
  let drag = null;
  let treeRefreshHeld = false;
  let suppressClick = false;

  function treeBranches() {
    return Array.from(document.querySelectorAll(".branch-tree .branch"));
  }

  function treeY(tree, clientY) {
    return clientY - tree.getBoundingClientRect().top;
  }

  function dropSpots(group) {
    const ids = new Set(group.map((g) => g.getAttribute("data-branch-id")));
    const ownRow = Number(group[0].getAttribute("data-row"));
    const byId = new Map(treeBranches().map((branch) => [branch.getAttribute("data-branch-id"), branch]));
    const ancestors = (g) => {
      const found = [];
      for (let id = g.getAttribute("data-parent-id"); id; id = byId.get(id).getAttribute("data-parent-id")) found.push(id);
      return found;
    };
    const parentRow = Math.min(...group
      .filter((g) => !ancestors(g).some((id) => ids.has(id)))
      .map((g) => Number(byId.get(g.getAttribute("data-parent-id")).getAttribute("data-row"))));
    const rows = [];
    let lowestDone = -1;
    for (const branch of treeBranches()) {
      const row = Number(branch.getAttribute("data-row"));
      // Branches are placed with their square's centre at (left, top).
      const centre = parseFloat(branch.style.top);
      if (!rows[row]) rows[row] = { centre, others: [] };
      // Other branches a drop can name as its target: done branches never are.
      if (!ids.has(branch.getAttribute("data-branch-id")) && branch.getAttribute("data-status") !== "done") {
        rows[row].others.push(branch.getAttribute("data-branch-id"));
      }
      if (branch.getAttribute("data-status") === "done") lowestDone = Math.max(lowestDone, row);
    }
    const spots = [];
    // Gap i is a new row between rows i-1 and i.
    for (let i = lowestDone + 1; i <= parentRow; i++) {
      const above = rows[i - 1];
      const below = rows[i];
      const y = above ? (above.centre + below.centre) / 2 : below.centre - 7.5;
      const move = above && above.others.length
        ? { placement: "below", target: above.others[0] }
        : { placement: "above", target: below.others[0] };
      if (!move.target) continue;
      spots.push({ y, ...move, unchanged: group.length === 1 && (i === ownRow || i === ownRow + 1) });
    }
    return spots;
  }

  // The branch and its descendants: add children of the set until nothing is added.
  function subtreeIds(group) {
    const subtree = new Set(group.map((g) => g.getAttribute("data-branch-id")));
    for (let size = 0; size !== subtree.size;) {
      size = subtree.size;
      for (const branch of treeBranches()) {
        if (subtree.has(branch.getAttribute("data-parent-id"))) subtree.add(branch.getAttribute("data-branch-id"));
      }
    }
    return subtree;
  }

  function reparentTargets(group) {
    const subtree = subtreeIds(group);
    return treeBranches().filter(
      (branch) => !subtree.has(branch.getAttribute("data-branch-id"))
        && !group.every((g) => g.getAttribute("data-parent-id") === branch.getAttribute("data-branch-id"))
        && branch.getAttribute("data-status") !== "done"
    );
  }

  function targetAt(targets, clientX, clientY) {
    return targets.find((branch) => {
      const box = branch.getBoundingClientRect();
      return clientX >= box.left && clientX <= box.right && clientY >= box.top && clientY <= box.bottom;
    }) || null;
  }

  function setReparentTarget(target) {
    if (drag.target === target) return;
    if (drag.target) drag.target.classList.remove("reparent-target");
    drag.target = target;
    if (target) target.classList.add("reparent-target");
  }

  function showIndicator(tree, spot) {
    let indicator = tree.querySelector(".drop-indicator");
    if (!indicator) {
      indicator = document.createElement("div");
      indicator.className = "drop-indicator";
      // Behind the branches, so the dragged branch stays on top.
      tree.querySelector(".edges").after(indicator);
    }
    const height = 4;
    indicator.style.top = `${spot.y - height / 2}px`;
    indicator.style.height = `${height}px`;
  }

  // Move the dragged branch by the pointer's offset, its open sub-branches too while shift is held.
  function slide() {
    const transform = `translate(${drag.dx}px, ${drag.dy}px)`;
    for (const member of drag.group) member.style.transform = transform;
    for (const child of drag.children) child.style.transform = drag.shift ? transform : "";
  }

  function endDrag() {
    if (!drag) return;
    const { g, tree } = drag;
    if (drag.target) drag.target.classList.remove("reparent-target");
    for (const member of drag.group || [g]) {
      member.style.transform = "";
      member.classList.remove("dragging");
    }
    if (drag.children) drag.children.forEach((child) => { child.style.transform = ""; });
    const indicator = tree.querySelector(".drop-indicator");
    if (indicator) indicator.remove();
    drag = null;
    releaseTreeRefresh();
  }

  function releaseTreeRefresh() {
    if (treeRefreshHeld) {
      treeRefreshHeld = false;
      htmx.ajax("GET", "/tree", { target: "#tree", swap: "innerHTML" });
    }
  }

  document.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || drag) return;
    const g = event.target.closest && event.target.closest(".branch-tree .branch");
    if (!g || g.getAttribute("data-status") === "done" || !g.getAttribute("data-parent-id")) return;
    if (g.closest(".preview")) return;
    const tree = g.closest(".branch-tree");
    drag = {
      g, tree, pointerId: event.pointerId, startX: event.clientX, startY: event.clientY,
      started: false, spot: null, target: null,
    };
  });
  document.addEventListener("pointermove", (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    if (!drag.started) {
      if (Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < DRAG_THRESHOLD) return;
      drag.started = true;
      const pressed = drag.g.getAttribute("data-branch-id");
      drag.group = selection.has(pressed) && selection.size > 1
        ? [drag.g, ...mainBranches().filter(
          (branch) => branch !== drag.g && selection.has(branch.getAttribute("data-branch-id"))
        )]
        : [drag.g];
      drag.spots = dropSpots(drag.group);
      drag.targets = reparentTargets(drag.group);
      const subtree = subtreeIds(drag.group);
      drag.children = treeBranches().filter(
        (branch) => !drag.group.includes(branch) && subtree.has(branch.getAttribute("data-branch-id"))
          && branch.getAttribute("data-status") !== "done"
      );
      drag.originY = treeY(drag.tree, drag.startY);
      drag.g.setPointerCapture(event.pointerId);
      for (const member of drag.group) member.classList.add("dragging");
    }
    const y = treeY(drag.tree, event.clientY);
    drag.dx = event.clientX - drag.startX;
    drag.dy = y - drag.originY;
    drag.shift = event.shiftKey;
    slide();
    setReparentTarget(targetAt(drag.targets, event.clientX, event.clientY));
    const indicator = drag.tree.querySelector(".drop-indicator");
    if (drag.target) {
      if (indicator) indicator.remove();
      return;
    }
    drag.spot = drag.spots.reduce(
      (best, spot) => (!best || Math.abs(spot.y - y) < Math.abs(best.y - y) ? spot : best),
      null
    );
    if (drag.spot) showIndicator(drag.tree, drag.spot);
  });
  document.addEventListener("pointerup", (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    if (drag.started) {
      suppressClick = true;
      // A touch drag ends without a click; the flag must not eat the next tap.
      setTimeout(() => { suppressClick = false; }, 0);
      const { g, spot, target } = drag;
      const withChildren = event.shiftKey ? { with_children: "1" } : {};
      const others = drag.group.slice(1).map((member) => member.getAttribute("data-branch-id"));
      if (others.length) withChildren.selected = others;
      // Releasing outside the tree cancels.
      const box = scroller.getBoundingClientRect();
      const inside = event.clientX >= box.left && event.clientX <= box.right
        && event.clientY >= box.top && event.clientY <= box.bottom;
      if (inside && target) {
        htmx.ajax("POST", `/branches/${g.getAttribute("data-branch-id")}/parent`, {
          values: { parent: target.getAttribute("data-branch-id"), ...withChildren },
          target: "#move-status",
          swap: "innerHTML",
        });
      } else if (inside && spot && (event.shiftKey || !spot.unchanged)) {
        // With shift an unchanged spot can still gather the sub-branches into a block.
        htmx.ajax("POST", `/branches/${g.getAttribute("data-branch-id")}/move`, {
          values: { placement: spot.placement, target: spot.target, ...withChildren },
          target: "#move-status",
          swap: "innerHTML",
        });
      }
    }
    endDrag();
  });
  document.addEventListener("pointercancel", endDrag);
  // A drag ends with a click on the branch; it must not open the panel.
  document.addEventListener("click", (event) => {
    if (!suppressClick) return;
    suppressClick = false;
    event.stopImmediatePropagation();
    event.preventDefault();
  }, true);
  // Pressing or releasing shift mid-drag shows the change without moving the pointer.
  for (const type of ["keydown", "keyup"]) {
    document.addEventListener(type, (event) => {
      if (event.key !== "Shift" || !drag || !drag.started) return;
      drag.shift = event.shiftKey;
      slide();
    });
  }
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && drag && drag.started) {
      event.stopImmediatePropagation();
      suppressClick = true;
      endDrag();
    }
  }, true);
  document.body.addEventListener("htmx:beforeRequest", (event) => {
    const dragging = (drag && drag.started) || (compostDrag && compostDrag.started);
    if (dragging && event.detail.elt.id === "tree") {
      event.preventDefault();
      treeRefreshHeld = true;
    }
  });

  const selection = new Set();
  let anchor = null;

  function mainBranches() {
    return Array.from(document.querySelectorAll(".branch-tree:not(.preview) .branch"));
  }

  function selectable(g) {
    return Boolean(g && g.getAttribute("data-status") !== "done" && g.getAttribute("data-parent-id")
      && !g.closest(".preview"));
  }

  function markMultiSelected() {
    const shown = new Map(mainBranches().map((g) => [g.getAttribute("data-branch-id"), g]));
    for (const id of Array.from(selection)) {
      if (!selectable(shown.get(id))) selection.delete(id);
    }
    for (const [id, g] of shown) g.classList.toggle("multi-selected", selection.has(id));
  }

  function siblingRange(from, to) {
    const rows = [Number(from.getAttribute("data-row")), Number(to.getAttribute("data-row"))];
    const [low, high] = [Math.min(...rows), Math.max(...rows)];
    return mainBranches().filter((g) => {
      const row = Number(g.getAttribute("data-row"));
      return selectable(g) && g.getAttribute("data-parent-id") === from.getAttribute("data-parent-id")
        && row >= low && row <= high;
    });
  }

  document.addEventListener("click", (event) => {
    const g = event.target.closest && event.target.closest(".branch-tree:not(.preview) .branch");
    if (!g) return;
    const id = g.getAttribute("data-branch-id");
    if (!(event.metaKey || event.ctrlKey || event.shiftKey)) {
      selection.clear();
      anchor = id;
      markMultiSelected();
      return;
    }
    event.preventDefault();
    event.stopImmediatePropagation();
    if (!selectable(g)) return;
    if (event.shiftKey) {
      const from = mainBranches().find((branch) => branch.getAttribute("data-branch-id") === anchor);
      if (selectable(from) && from.getAttribute("data-parent-id") === g.getAttribute("data-parent-id")) {
        for (const branch of siblingRange(from, g)) selection.add(branch.getAttribute("data-branch-id"));
      } else {
        if (selectable(from)) selection.add(anchor);
        selection.add(id);
        if (!from) anchor = id;
      }
    } else {
      if (selection.has(id)) selection.delete(id);
      else selection.add(id);
      anchor = id;
    }
    markMultiSelected();
  }, true);
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !selection.size) return;
    if (event.target.closest && event.target.closest("input, textarea")) return;
    selection.clear();
    markMultiSelected();
  });
  document.body.addEventListener("htmx:afterSwap", (event) => {
    if (event.detail.target.id === "tree") markMultiSelected();
  });

  // Drag a branch out of the compost onto a tree branch to restore it under that branch
  // (with its sub-branches). Done branches are not offered. Releasing elsewhere or Escape
  // cancels. A copy of the label follows the pointer; live tree refreshes wait.
  let compostDrag = null;

  function endCompostDrag() {
    if (!compostDrag) return;
    if (compostDrag.ghost) compostDrag.ghost.remove();
    if (compostDrag.target) compostDrag.target.classList.remove("reparent-target");
    compostDrag = null;
    releaseTreeRefresh();
  }

  document.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || drag || compostDrag) return;
    const label = event.target.closest && event.target.closest(".compost-panel .compost-branch");
    if (!label || document.querySelector(".branch-tree.preview")) return;
    event.preventDefault();
    compostDrag = {
      label, pointerId: event.pointerId, startX: event.clientX, startY: event.clientY,
      started: false, target: null,
    };
  });
  document.addEventListener("pointermove", (event) => {
    if (!compostDrag || event.pointerId !== compostDrag.pointerId) return;
    if (!compostDrag.started) {
      if (Math.hypot(event.clientX - compostDrag.startX, event.clientY - compostDrag.startY) < DRAG_THRESHOLD) return;
      compostDrag.started = true;
      compostDrag.ghost = compostDrag.label.cloneNode(true);
      compostDrag.ghost.classList.add("compost-ghost");
      compostDrag.ghost.removeAttribute("href");
      document.body.append(compostDrag.ghost);
    }
    compostDrag.ghost.style.left = `${event.clientX + 8}px`;
    compostDrag.ghost.style.top = `${event.clientY + 8}px`;
    const targets = treeBranches().filter((branch) => branch.getAttribute("data-status") !== "done");
    // Only a branch the pointer really is over: at narrow widths the panel covers the tree.
    const hit = document.elementFromPoint(event.clientX, event.clientY);
    const over = hit && hit.closest(".branch-tree .branch");
    const target = over && targets.includes(over) ? over : null;
    if (target !== compostDrag.target) {
      if (compostDrag.target) compostDrag.target.classList.remove("reparent-target");
      compostDrag.target = target;
      if (target) target.classList.add("reparent-target");
    }
  });
  document.addEventListener("pointerup", (event) => {
    if (!compostDrag || event.pointerId !== compostDrag.pointerId) return;
    const { label, started, target } = compostDrag;
    if (started && target) {
      htmx.ajax("POST", `/compost/${label.getAttribute("data-branch-id")}/restore`, {
        values: { parent: target.getAttribute("data-branch-id") },
        target: "#move-status",
        swap: "innerHTML",
      });
    }
    endCompostDrag();
  });
  document.addEventListener("pointercancel", endCompostDrag);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && compostDrag) {
      event.stopImmediatePropagation();
      endCompostDrag();
    }
  }, true);
  // Compost labels are drag handles, not links.
  document.addEventListener("click", (event) => {
    if (event.target.closest && event.target.closest(".compost-panel .compost-branch")) event.preventDefault();
  });

  let mermaidLoad = null;
  function loadMermaid() {
    mermaidLoad ??= new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "/static/mermaid.min.js";
      script.onload = () => {
        const dark = matchMedia("(prefers-color-scheme: dark)").matches;
        mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme: dark ? "dark" : "default" });
        resolve(mermaid);
      };
      script.onerror = () => reject(new Error("mermaid.min.js failed to load"));
      document.head.append(script);
    });
    return mermaidLoad;
  }
  function drawDiagrams(root) {
    const nodes = root.querySelectorAll("pre.mermaid:not([data-processed])");
    if (nodes.length) loadMermaid().then((m) => m.run({ nodes }));
  }
  document.body.addEventListener("htmx:afterSwap", (event) => drawDiagrams(event.target));
  drawDiagrams(document);

  const markdownFields = ".branch-panel .details-field, .branch-panel .comment-field";
  function imageFiles(transfer) {
    return transfer ? [...transfer.files].filter((file) => file.type.startsWith("image/")) : [];
  }
  async function insertImages(field, files) {
    field.focus();
    for (const file of files) {
      const body = new FormData();
      body.append("file", file);
      const response = await fetch("/media", { method: "POST", headers: { "HX-Request": "true" }, body });
      const answer = await response.json().catch(() => ({}));
      if (!response.ok) {
        showSaveError(answer.error || `Upload failed (${response.status})`);
        return;
      }
      const alt = file.name.replace(/\.[^.]*$/, "").replace(/[\[\]]/g, "");
      field.setRangeText(`![${alt}](${answer.path})\n`, field.selectionStart, field.selectionEnd, "end");
      field.dispatchEvent(new Event("input", { bubbles: true }));
    }
  }
  document.addEventListener("dragover", (event) => {
    if (event.target.closest && event.target.closest(markdownFields) && event.dataTransfer.types.includes("Files")) {
      event.preventDefault();
    }
  });
  document.addEventListener("drop", (event) => {
    const field = event.target.closest && event.target.closest(markdownFields);
    const files = imageFiles(event.dataTransfer);
    if (!field || !files.length) return;
    event.preventDefault();
    insertImages(field, files);
  });
  document.addEventListener("paste", (event) => {
    const field = event.target.closest && event.target.closest(markdownFields);
    const files = imageFiles(event.clipboardData);
    if (!field || !files.length) return;
    event.preventDefault();
    insertImages(field, files);
  });

  const lightbox = document.querySelector("dialog.lightbox");
  document.addEventListener("click", (event) => {
    const item = event.target.closest && event.target.closest(".markdown img, .markdown pre.mermaid svg");
    if (!item || item.closest("a")) return;
    const copy = item.cloneNode(true);
    copy.removeAttribute("style");
    lightbox.querySelector(".lightbox-content").replaceChildren(copy);
    lightbox.showModal();
  });
  lightbox.addEventListener("click", () => lightbox.close());

  const match = /^#branch-(\d+)$/.exec(location.hash);
  if (match) htmx.ajax("GET", `/branches/${match[1]}`, { target: "#panel", swap: "innerHTML" });
  else if (location.hash === "#compost") htmx.ajax("GET", "/compost", { target: "#panel", swap: "innerHTML" });
})();
