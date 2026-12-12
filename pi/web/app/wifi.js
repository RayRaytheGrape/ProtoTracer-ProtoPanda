// ProtoPanda Wi-Fi panel, shared by the full page (/) and the iPhone app (/app/).
// Renders into <div id="wifiBox"></div>. Talks to /api/wifi (the bridge passes it to the root Wi-Fi manager).
(function () {
  const box = document.getElementById("wifiBox");
  if (!box) return;
  const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
  let st = null, msg = "", busy = "", timer = null;

  const bars = sig => {
    if (sig == null) return '<span style="color:var(--dim)">–</span>';
    const n = sig >= 70 ? 4 : sig >= 50 ? 3 : sig >= 30 ? 2 : 1;
    const col = n >= 3 ? "var(--acc)" : n == 2 ? "#e8c547" : "var(--warn)";
    let h = '<span style="display:inline-flex;gap:2px;align-items:flex-end;height:14px;vertical-align:-2px">';
    for (let i = 1; i <= 4; i++) h += `<i style="display:block;width:4px;height:${3 + i * 3}px;border-radius:1px;background:${i <= n ? col : "var(--line)"}"></i>`;
    return h + `</span> <span style="color:var(--dim);font-size:12px">${sig}%</span>`;
  };

  async function call(body) {
    const rid = Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
    const ctrl = new AbortController(), t = setTimeout(() => ctrl.abort(), body ? 60000 : 15000);
    try {
      const r = await fetch("/api/wifi", {method: body ? "POST" : "GET", cache: "no-store", signal: ctrl.signal,
        headers: Object.assign({"X-Req-Id": rid}, body ? {"Content-Type": "application/json"} : {}),
        body: body ? JSON.stringify(body) : undefined});
      return await r.json();
    } catch (e) {
      return {ok: false, error: body ? "connection dropped (normal when switching networks; reopen the page)" : "can't reach the Pi"};
    } finally { clearTimeout(t); }
  }

  async function load() {
    const j = await call();
    if (j && j.mode) st = j; else if (j && j.error) msg = j.error;
    render();
  }

  async function act(op, extra, label) {
    if (busy) return;
    busy = op; msg = label || "…"; render();
    const j = await call(Object.assign({op}, extra || {}));
    busy = "";
    msg = j.note || (j.ok ? "Done" : (j.error || "Failed"));
    if (j.mode) st = j;
    render();
    setTimeout(load, 1500);
  }

  function render() {
    if (!st) { box.innerHTML = `<div class="sub">${esc(msg || "Loading Wi-Fi…")}</div>`; return; }
    const m = st.mode, hs = st.hotspot || {};
    const head = m === "home"
      ? `On <b>${esc(st.connection)}</b> ${bars(st.signal)}${st.dbm != null ? ` <span class="small">${st.dbm} dBm</span>` : ""}`
      : m === "hotspot" ? `Hotspot <b>${esc(hs.ssid)}</b> on · ${hs.clients || 0} connected`
      : m === "connecting" ? "Connecting…" : "No Wi-Fi";
    let h = `<div style="font-size:17px;font-weight:600">${head}</div>`;
    h += `<div class="small" style="margin-top:2px">${esc(st.ip || "")}${st.dual ? " · 2 adapters: hotspot on " + esc(st.ifaces.hotspot) + ", home on " + esc(st.ifaces.home) : ""}`
       + `${st.busy ? " · " + esc(st.busy) : ""}${m === "hotspot" && !st.dual && st.next_look != null && (hs.clients || 0) === 0 ? ` · looks for home Wi-Fi in ${st.next_look}s` : ""}</div>`;
    if (m === "hotspot" && (hs.clients || 0) > 0 && !st.dual)
      h += `<div class="small" style="margin-top:4px">While a phone is on the hotspot it won't switch by itself.</div>`;

    const B = (op, txt, extra, cls) => `<button data-wop="${op}" ${extra ? `data-wx='${esc(JSON.stringify(extra))}'` : ""} class="${cls || ""}" style="flex:1" ${busy ? "disabled" : ""}>${txt}</button>`;
    h += `<div style="display:flex;gap:6px;margin-top:10px">`
       + (m === "hotspot" ? B("home", "Look for home Wi-Fi") + B("hotspot", "Hotspot off", {on: false})
                          : B("scan", "Scan") + B("hotspot", "Start hotspot", {on: true}))
       + `</div>`;
    if (msg) h += `<div class="small" style="margin-top:6px">${esc(msg)}</div>`;

    h += `<div class="small" style="margin:12px 0 4px;text-transform:uppercase;letter-spacing:.06em">Saved networks</div>`;
    if (!st.saved.length) h += `<div class="small">None yet. Add one below.</div>`;
    for (const s of st.saved.slice().sort((a, b) => (b.signal ?? -1) - (a.signal ?? -1))) {
      h += `<div style="display:flex;align-items:center;gap:8px;padding:6px 0;border-top:1px solid var(--line)">
        <div style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${s.active ? "✓ " : ""}${s.priority > 0 ? '<span style="color:var(--acc)">★</span> ' : ""}${esc(s.ssid)}</div>
        <div>${s.signal != null ? bars(s.signal) : '<span class="small">not seen</span>'}</div>
        ${s.active ? "" : `<button data-wop="connect" data-wx='${esc(JSON.stringify({uuid: s.uuid}))}' style="padding:6px 8px;min-height:0" ${busy ? "disabled" : ""}>Join</button>`}
        <button data-wop="prio" data-wx='${esc(JSON.stringify({uuid: s.uuid, priority: s.priority}))}' style="padding:6px 8px;min-height:0" title="Priority" ${busy ? "disabled" : ""}>★</button>
        <button data-wop="delete" data-wx='${esc(JSON.stringify({uuid: s.uuid, ssid: s.ssid}))}' style="padding:6px 8px;min-height:0;color:var(--warn)" ${busy ? "disabled" : ""}>✕</button>
      </div>`;
    }

    const unknown = (st.scan || []).filter(e => !e.known);
    h += `<div class="small" style="margin:12px 0 4px;text-transform:uppercase;letter-spacing:.06em">In range${st.scan_age != null ? ` <span style="text-transform:none">(${st.scan_age}s ago)</span>` : ""}</div>`;
    if (!unknown.length) h += `<div class="small">${m === "hotspot" && !st.dual ? "Can't scan while the hotspot is on." : "Nothing new. Tap Scan."}</div>`;
    for (const e of unknown.slice(0, 12)) {
      h += `<div style="display:flex;align-items:center;gap:8px;padding:6px 0;border-top:1px solid var(--line)">
        <div style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(e.ssid)} <span class="small">${e.security ? "🔒" : "open"} ch ${esc(e.chan)}</span></div>
        <div>${bars(e.signal)}</div>
        <button data-wop="pick" data-wx='${esc(JSON.stringify({ssid: e.ssid}))}' style="padding:6px 8px;min-height:0">Add</button></div>`;
    }

    h += `<div class="small" style="margin:12px 0 4px;text-transform:uppercase;letter-spacing:.06em">Add a network</div>
      <input id="wSsid" placeholder="Network name (SSID)" autocomplete="off" autocapitalize="off" spellcheck="false"
        style="width:100%;font:inherit;padding:10px;border-radius:10px;border:1px solid var(--line);background:#0e131d;color:var(--text)">
      <input id="wPsk" type="password" placeholder="Password (empty if open)" autocomplete="new-password"
        style="width:100%;font:inherit;padding:10px;border-radius:10px;border:1px solid var(--line);background:#0e131d;color:var(--text);margin-top:6px">
      <label class="small" style="display:block;margin-top:6px"><input type="checkbox" id="wHidden"> Hidden network</label>
      <button data-wop="add" style="width:100%;margin-top:6px" ${busy ? "disabled" : ""}>Save network</button>
      <div class="small" style="margin-top:6px">iPhone hotspot: turn on <b>Maximize Compatibility</b> (Settings → Personal Hotspot). The Pi only does 2.4 GHz.</div>`;
    if (st.events && st.events.length)
      h += `<details style="margin-top:8px"><summary>Wi-Fi log</summary><pre style="height:140px">${esc(st.events.map(e => new Date(e.t * 1000).toLocaleTimeString() + "  " + e.msg).join("\n"))}</pre></details>`;
    const keep = {s: (document.getElementById("wSsid") || {}).value, p: (document.getElementById("wPsk") || {}).value};
    box.innerHTML = h;
    if (keep.s) document.getElementById("wSsid").value = keep.s;
    if (keep.p) document.getElementById("wPsk").value = keep.p;
  }

  box.addEventListener("click", e => {
    const b = e.target.closest("[data-wop]");
    if (!b) return;
    e.stopPropagation();
    const op = b.dataset.wop, x = b.dataset.wx ? JSON.parse(b.dataset.wx) : {};
    if (op === "pick") { document.getElementById("wSsid").value = x.ssid; document.getElementById("wPsk").focus(); return; }
    if (op === "add") {
      const ssid = document.getElementById("wSsid").value.trim(), psk = document.getElementById("wPsk").value;
      if (!ssid) { msg = "Type the network name first"; return render(); }
      if (psk && psk.length < 8) { msg = "Wi-Fi passwords are at least 8 characters"; return render(); }
      return act("add", {ssid, psk, hidden: document.getElementById("wHidden").checked}, "Saving…").then(() => {
        if (msg && !/fail|must|error/i.test(msg)) { document.getElementById("wSsid").value = ""; document.getElementById("wPsk").value = ""; }
      });
    }
    if (op === "delete" && !confirmTap(b, "Forget?")) return;
    if (op === "prio") return act("priority", {uuid: x.uuid, priority: x.priority > 0 ? 0 : 10}, x.priority > 0 ? "Normal priority" : "Preferred network");
    if ((op === "connect" || op === "home" || (op === "hotspot" && x.on === false)) && !confirmTap(b, "Tap again: page drops")) return;
    if (op === "hotspot" && x.on && st && st.mode === "home" && !confirmTap(b, "Tap again: leaves home Wi-Fi")) return;
    act(op, x, op === "scan" ? "Scanning…" : "Working…");
  });

  // second tap within 3 s confirms (no blocking dialogs)
  const armed = new WeakMap();
  function confirmTap(b, txt) {
    if (armed.get(b) && Date.now() - armed.get(b) < 3000) return true;
    armed.set(b, Date.now());
    const old = b.textContent; b.textContent = txt;
    setTimeout(() => { if (b.isConnected) b.textContent = old; armed.delete(b); }, 3000);
    return false;
  }

  function visible() { const r = box.getBoundingClientRect(); return !document.hidden && r.height > 0; }
  load();
  timer = setInterval(() => {
    const a = document.activeElement;
    if (a && box.contains(a) && a.tagName === "INPUT") return;      // don't redraw while typing
    if (visible() && !busy) load();
  }, 6000);
})();
