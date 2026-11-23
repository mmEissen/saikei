// Keep the view anchored to the bottom of the tree (where the root and current work are).
// New goals add rows above their parent and push everything below them down; restoring the
// distance from the bottom after each live update keeps what the user was looking at in place.
(function () {
  const scroller = document.getElementById("tree-scroll");
  if (!scroller) return;
  scroller.scrollTop = scroller.scrollHeight;

  let fromBottom = null;
  document.body.addEventListener("htmx:beforeSwap", (event) => {
    if (event.detail.target.id === "tree") {
      fromBottom = scroller.scrollHeight - scroller.scrollTop;
    }
  });
  document.body.addEventListener("htmx:afterSwap", (event) => {
    if (event.detail.target.id === "tree" && fromBottom !== null) {
      scroller.scrollTop = scroller.scrollHeight - fromBottom;
      fromBottom = null;
    }
  });
})();
