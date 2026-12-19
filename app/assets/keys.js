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
  function toggleExec() {          // executive view <-> the complete analytical dashboard (body class, as the presentation mode)
    var on = document.body.classList.toggle("exec");
    var b = document.getElementById("explore");
    if (b) b.textContent = on ? "⇄ Explore the full data" : "⇄ Back to the executive view";
    if (window.dash_clientside && window.dash_clientside.set_props) window.dash_clientside.set_props("xmode", {data: on});
    window.dispatchEvent(new Event("resize"));
  }
  document.body ? document.body.classList.add("exec") : document.addEventListener("DOMContentLoaded", function () { document.body.classList.add("exec"); });
  document.documentElement.lang = "en";            // WCAG 3.1.1: the page language, for screen readers
  setTimeout(function () { document.body && document.body.classList.add("swept"); }, 4500);   // the trace sweeps in once, never again

  // ---- WebGL 2: the interactive map needs it. Without it (or if the GPU context is lost) the server draws the map as SVG.
  function setGL(v) { if (window.dash_clientside && window.dash_clientside.set_props) { window.dash_clientside.set_props("gl", {data: v}); return true; } return false; }
  function hasGL2() { try { return !!document.createElement("canvas").getContext("webgl2"); } catch (e) { return false; } }
  var glTries = 0, glTimer = setInterval(function () {
    glTries += 1;
    if (!document.getElementById("map") || !(window.dash_clientside && window.dash_clientside.set_props)) { if (glTries > 120) clearInterval(glTimer); return; }
    clearInterval(glTimer);
    if (!hasGL2()) { setGL(false); return; }
    // watchdog: a map container that never got its WebGL canvas is a blank map
    setTimeout(function () {
      var plot = document.querySelector("#map .js-plotly-plot");
      if (plot && plot.querySelector(".maplibregl-map") && !plot.querySelector("canvas.maplibregl-canvas")) setGL(false);
    }, 9000);
  }, 250);
  document.addEventListener("webglcontextlost", function (e) { if (e.target && e.target.closest && e.target.closest("#map")) setGL(false); }, true);

  // ---- the executive brief always fits the screen: its own scroll area ends at the bottom of the window
  function fitSide() {
    var s = document.querySelector(".side");
    if (!s) return;
    if (!document.body.classList.contains("exec") || window.innerWidth <= 1250) { s.style.maxHeight = ""; return; }
    var top = Math.max(s.getBoundingClientRect().top, 0);
    s.style.maxHeight = Math.max(300, window.innerHeight - top - 10) + "px";
  }
  window.addEventListener("scroll", function () { window.requestAnimationFrame(fitSide); }, {passive: true});
  window.addEventListener("resize", fitSide);
  setInterval(fitSide, 800);
  document.addEventListener("click", function (e) {
    var b = e.target && e.target.closest && e.target.closest("#present");
    if (b) { togglePresent(); e.preventDefault(); }
    var x = e.target && e.target.closest && e.target.closest("#explore");
    if (x) { toggleExec(); e.preventDefault(); }
    var bk = e.target && e.target.closest && e.target.closest(".ex-back");
    if (bk) { click("clear"); e.preventDefault(); }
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
    else if (k === "t" || k === "T") done = click(document.body.classList.contains("exec") ? "story-open" : "tour-open");
    else if (k === "e" || k === "E") { toggleExec(); done = true; }
    else if (k === "Escape") done = tourOpen() && click("tour-close");
    else if (k === "r" || k === "R") done = click("reset");
    else if (k === "p" || k === "P") { togglePresent(); done = true; }
    if (done) e.preventDefault();
  });
})();
