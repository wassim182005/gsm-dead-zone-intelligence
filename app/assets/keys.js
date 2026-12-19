// Keyboard shortcuts for a live demonstration (Dash serves every file in assets/ automatically).
//   Space  play / pause          ← / →  previous / next period of the same length
//   Z      zoom the window out   T      guided tour (→ / ← step through it while it is open)
//   Esc    close the tour        R      reset           P   presentation mode (projector)
// Ignored while typing in a field or a dropdown, and with Ctrl / Alt / Meta held.
(function () {
  function click(id) {
    var el = document.getElementById(id);
    if (el && !el.disabled) { el.click(); return true; }
    return false;
  }
  function togglePresent() {      // a body class: independent of Dash re-renders (the colour-vision preview owns #page's class)
    var on = document.body.classList.toggle("present");
    var b = document.getElementById("present");
    if (b) b.textContent = on ? "⛶ Exit" : "⛶ Present";
    window.dispatchEvent(new Event("resize"));     // let the Plotly graphs re-fit their new containers
  }
  document.addEventListener("click", function (e) {
    var b = e.target && e.target.closest && e.target.closest("#present");
    if (b) { togglePresent(); e.preventDefault(); }
  });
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
    else if (k === "p" || k === "P") { togglePresent(); done = true; }
    if (done) e.preventDefault();
  });
})();
