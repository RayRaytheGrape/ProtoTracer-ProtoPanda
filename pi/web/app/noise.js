// "Noise from the head" on the radio, shared by the full page (/) and the phone page (/app/, also in the iPhone app).
// Renders into <div id="noiseBox"></div>. The page hands over how it talks to /api/sdr:
//   PPNoise.init(post)   post({...}) sends to /api/sdr and shows the answer
//   PPNoise.show(sdr)    after every answer
//   PPNoise.test(info)   for every "sdrquiet" event (the noise test's progress and result)
(() => {
  const box = document.getElementById("noiseBox");
  const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
  const db = v => `${v < 0 ? "−" : v > 0 ? "+" : ""}${Math.abs(v).toFixed(Math.abs(v) < 9.95 ? 1 : 0)} dB`;
  let post = null, sdr = null;
  window.PPNoise = {init: f => { post = f; }, show: s => { sdr = s; render(); },
                    test: t => { if (!sdr) return; (sdr.quiet = sdr.quiet || {}).test = t; render(); if (t && t.state !== "run" && post) post(); }};
  if (!box) { window.PPNoise.show = window.PPNoise.test = () => {}; return; }

  box.innerHTML = `
    <div class="small" style="margin-top:0">The panels and ear lights sit right beside the antenna. These keep them quieter while the radio runs.</div>
    <div class="switch"><span>Rest the ear lights<small>they stay lit but hold still while you listen</small></span><button class="tog" data-n="rest" aria-label="Rest the ear lights"></button></div>
    <div class="row"><label>Signals</label><div class="seg">${["Normal", "Soft", "Softer", "Softest"].map((t, i) => `<button data-n="soft" data-v="${i}" style="font-size:13px">${t}</button>`).join("")}</div></div>
    <div class="small">Softer panel signals make less noise. If pixels flicker or show a wrong colour, go one step back.</div>
    <div class="g2" style="margin-top:10px"><button data-n="test" class="pri"></button><button data-n="reset">Back to normal</button></div>
    <div data-n="out" style="margin-top:10px"></div>`;
  const part = (n, v) => box.querySelector(`[data-n="${n}"]${v == null ? "" : `[data-v="${v}"]`}`);

  box.addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b || !sdr || !post) return;
    const what = b.dataset.n, c = sdr.conf, t = (sdr.quiet || {}).test;
    try { window.webkit.messageHandlers.native.postMessage({haptic: "light"}); } catch (x) {}
    if (what === "rest") { c.rest_leds = !c.rest_leds; render(); post({rest_leds: c.rest_leds}); }
    else if (what === "soft") { c.soft = +b.dataset.v; render(); post({soft: c.soft}); }
    else if (what === "reset") { Object.assign(c, {soft: 0, dark: false}); render(); post({action: "noise_reset"}); }
    else if (what === "test") post({action: t && t.state === "run" ? "noise_stop" : "noise_test"});
  });

  function render() {
    if (!sdr) return;
    const c = sdr.conf, q = sdr.quiet || {}, t = q.test, run = !!t && t.state === "run";
    part("rest").classList.toggle("sel", c.rest_leds !== false);
    for (let i = 0; i < 4; i++) part("soft", i).classList.toggle("sel", (c.soft || 0) === i);
    part("test").textContent = run ? "Stop the test" : t && t.state === "done" ? "Test again" : "Noise test";
    let h;
    if (q.ok === false) h = `<div class="note">The head's own software is too old for this. Update the head first.</div>`;
    else if (run) h = `<div class="sub">Listening… the panels go dark now and then. Keep still.</div><div class="bar"><i style="width:${t.pct}%"></i></div>`;
    else if (t && t.state === "failed") h = `<div class="note">${esc(t.why)}</div>`;
    else if (t && t.state === "done") {
      const low = Math.max(6, ...t.rows.map(r => -r.db)) * 1.08;
      h = `<div class="note">${esc(t.say)}</div><div class="small" style="margin:10px 0 2px">Noise on ${(t.freq / 1e6).toFixed(3)} MHz compared with everything as normal:</div>` +
        t.rows.map(r => `<div class="nz"><span>${esc(r.name)}</span><b>${db(r.db)}</b><div class="bar"><i style="width:${Math.max(2, Math.min(100, 100 * (1 + r.db / low))).toFixed(0)}%"></i></div></div>`).join("") +
        `<div class="small" style="margin-top:8px">Shorter is quieter. 3 dB less is half the noise.</div>`;
    } else h = `<div class="small">Tune to a station and press Noise test. In about 25 seconds it finds out which part of the head disturbs that station, and picks the quietest panel clock for it.</div>`;
    if (!run && q.clock && q.clock !== 16) h += `<div class="small" style="margin-top:8px">Panel clock for this station: ${(160 / q.clock).toFixed(1)} MHz instead of 10.</div>`;
    const out = part("out"); if (out.dataset.h !== h) { out.dataset.h = h; out.innerHTML = h; }
  }
})();
