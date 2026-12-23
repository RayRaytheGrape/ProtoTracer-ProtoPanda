// Sliders that work under a finger. iOS only drags a range input when you hit the small knob exactly, and
// never focuses it, so pages can't tell it is being dragged. This takes over touches on every
// <input type="range">: press anywhere on it and slide sideways; up/down still scrolls the page.
// While a slider is in use el._drag holds the time, so pages leave its value alone (ppDragging(el)).
(() => {
  "use strict";
  let el = null, id = null, x0 = 0, y0 = 0, mode = "", yLast = 0;
  window.ppDragging = e => !!e && (e === el && mode === "slide" || Date.now() - (e._drag || 0) < 1500);
  const slider = t => t && t.closest && t.closest('input[type="range"]');
  const touchOf = e => [...e.changedTouches].find(t => t.identifier === id);

  function set(x, done) {
    const r = el.getBoundingClientRect(), knob = 26;
    const min = +(el.min || 0), max = +(el.max || 100), step = +el.step || 1;
    const k = Math.min(1, Math.max(0, (x - r.left - knob / 2) / Math.max(1, r.width - knob)));
    const v = String(Math.min(max, Math.max(min, +(min + Math.round(k * (max - min) / step) * step).toFixed(6))));
    el._drag = Date.now();
    if (v !== el.value) { el.value = v; el.dispatchEvent(new Event("input", {bubbles: true})); }
    if (done) el.dispatchEvent(new Event("change", {bubbles: true}));
  }

  document.addEventListener("touchstart", e => {
    const s = slider(e.target);
    if (!s || s.disabled || el) return;
    const t = e.changedTouches[0];
    el = s; id = t.identifier; x0 = t.clientX; y0 = yLast = t.clientY; mode = "";
    e.preventDefault();                                  // no half-working native drag underneath
  }, {passive: false});
  document.addEventListener("touchmove", e => {
    const t = el && touchOf(e); if (!t) return;
    if (e.cancelable) e.preventDefault();
    if (!mode) {
      const dx = Math.abs(t.clientX - x0), dy = Math.abs(t.clientY - y0);
      if (Math.max(dx, dy) < 5) return;
      mode = dx >= dy ? "slide" : "scroll";
    }
    if (mode === "slide") set(t.clientX);
    else { window.scrollBy(0, yLast - t.clientY); yLast = t.clientY; }
  }, {passive: false});
  const end = e => {
    const t = el && touchOf(e); if (!t) return;
    if (e.type === "touchend" && mode !== "scroll") set(t.clientX, true);        // a tap jumps there
    el = null; id = null; mode = "";
  };
  document.addEventListener("touchend", end);
  document.addEventListener("touchcancel", end);
  // mouse and keyboard: the browser's own slider is fine, just note that it is in use
  document.addEventListener("input", e => { const s = slider(e.target); if (s) s._drag = Date.now(); }, true);
})();
