// Keyboard shortcuts for a live demonstration (Dash serves every file in assets/ automatically).
//   Space  play / pause          ← / →  previous / next period of the same length
//   Z      zoom the window out   T      guided tour (→ / ← step through it while it is open)
//   Esc    close the tour        R      reset
// Ignored while typing in a field or a dropdown, and with Ctrl / Alt / Meta held.
(function () {
  function click(id) {
    var el = document.getElementById(id);
    if (el && !el.disabled) { el.click(); return true; }
    return false;
  }
  function tourOpen() {
    var box = document.getElementById("tour-box");
    return box && box.style.display !== "none" && box.offsetParent !== null;
  }
  document.addEventListener("keydown", function (e) {
    if (e.ctrlKey || e.altKey || e.metaKey) return;
    var t = e.target, tag = (t && t.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (t && t.isContentEditable)) return;
    var k = e.key, done = false;
    if (k === " ") done = click("play");
    else if (k === "ArrowRight") done = tourOpen() ? click("tour-next") : click("step-next");
    else if (k === "ArrowLeft") done = tourOpen() ? click("tour-prev") : click("step-prev");
    else if (k === "z" || k === "Z") done = click("zoom-out");
    else if (k === "t" || k === "T") done = click("tour-open");
    else if (k === "Escape") done = tourOpen() && click("tour-close");
    else if (k === "r" || k === "R") done = click("reset");
    if (done) e.preventDefault();
  });
})();
