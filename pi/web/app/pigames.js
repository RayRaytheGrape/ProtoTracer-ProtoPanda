// Pi games: console games (NES, Game Boy, …) run by an emulator on the Pi and shown on the visor.
// Shared by the games page (/app/games.html) and the full page (/).
//
//   const pg = PiGames(rootElement, {toast, subscribe, onStart});
//     toast(text)          optional: show a short message
//     subscribe(name, fn)  optional: listen to the page's /events stream (fn gets the parsed data);
//                          without it the module opens its own stream while Pi games exist
//     onStart()            optional: called when a game starts (the games page stops phone games then)
//
// API: GET /api/pigames, POST /api/pigames {action…}, POST /api/pigames/upload?name=…,
//      POST /api/pigames/input {keys:[…]}, SSE "pigame" (the running game or null).
// A Pi without Pi games answers 404: then a friendly note is shown and it checks again now and then.
(function () {
  "use strict";
  const EXTS = [".nes", ".gb", ".gbc", ".gba", ".sms", ".gg", ".md", ".gen", ".sfc", ".smc", ".zip"];
  const MAX = 64 * 1024 * 1024;
  const VIEWS = [["fit", "Whole screen"], ["fill", "Fill"], ["zoom", "Zoom"]];
  // keyboard (e.code) -> button
  const KEYS = {ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right", KeyX: "a", KeyZ: "b", KeyS: "x", KeyA: "y",
                KeyQ: "l", KeyW: "r", Enter: "start", NumpadEnter: "start", ShiftLeft: "select", ShiftRight: "select"};
  // standard gamepad mapping, by position: bottom = B, right = A, left = Y, top = X (like a SNES pad)
  const PADMAP = {0: "b", 1: "a", 2: "y", 3: "x", 4: "l", 5: "r", 6: "l", 7: "r", 8: "select", 9: "start", 12: "up", 13: "down", 14: "left", 15: "right"};
  const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
  const size = b => b == null ? "" : b >= 1048576 ? (b / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(b / 1024)) + " KB";

  window.PiGames = function (root, opt) {
    opt = opt || {};
    const isNative = !!window.PROTOPANDA_NATIVE;
    const native = m => { try { window.webkit.messageHandlers.native.postMessage(m); return true; } catch (e) { return false; } };
    let st = null, missing = false, offline = false, msg = "", busyId = "", ownES = null, subscribed = false;

    root.innerHTML = `
      <div class="empty note hidden" data-pg="missing" style="color:var(--text)">
        <img src="/app/cat-glup.png" alt="">
        <div><b>This Pi doesn't have Pi games yet.</b>
          <span class="small">Update the Pi and they show up here. This page checks again by itself.</span></div></div>
      <div class="note hidden" data-pg="offline">Can't reach the Pi right now. Trying again…</div>
      <div data-pg="main" class="hidden">
        <div class="pg-now hidden" data-pg="now">
          <div class="row" style="margin:0"><div style="flex:1;min-width:0"><b data-pg="nowName"></b><div class="small" data-pg="nowSub"></div></div>
            <span class="pill on" data-pg="nowTag">Playing</span></div>
          <div class="small hidden" data-pg="nowErr" style="color:var(--warn);margin-top:6px"></div>
          <div class="pg-pad" data-pg="pad">
            <div class="pg-row"><div class="pg-key pg-sh" data-pk="l">L</div><div class="pg-key pg-sh" data-pk="r">R</div></div>
            <div class="pg-row pg-mid">
              <div class="pg-dpad" data-pk="dpad">
                <div class="pg-key u" data-dir="up" aria-label="Up">&#9650;</div><div class="pg-key l" data-dir="left" aria-label="Left">&#9664;</div>
                <div class="c"></div>
                <div class="pg-key r" data-dir="right" aria-label="Right">&#9654;</div><div class="pg-key d" data-dir="down" aria-label="Down">&#9660;</div>
              </div>
              <div class="pg-face">
                <div class="pg-key x" data-pk="x">X</div><div class="pg-key y" data-pk="y">Y</div>
                <div class="pg-key a" data-pk="a">A</div><div class="pg-key b" data-pk="b">B</div>
              </div>
            </div>
            <div class="pg-ss"><div class="pg-key" data-pk="select">Select</div><div class="pg-key" data-pk="start">Start</div></div>
          </div>
          <div class="g3"><button data-pga="pause" data-nobusy>Pause</button><button data-pga="reset" data-nobusy>Reset</button><button data-pga="stop" class="dang" data-nobusy>Stop</button></div>
          <div class="small pg-keyshelp" style="margin-top:8px" data-pg="keysHelp">Keyboard: arrows, X = A, Z = B, S = X, A = Y, Q / W = L / R, Enter = Start, Shift = Select.
            A game controller works too.</div>
        </div>
        <h3 style="margin-top:4px">Your games</h3>
        <div data-pg="list"></div>
        <h3>Add a game</h3>
        <label class="btn filebtn" data-pg="addBtn">Choose a file…<input type="file" data-pg="file" multiple></label>
        <div class="bar hidden" data-pg="upBar"><i></i></div>
        <div class="small" data-pg="upInfo" style="margin-top:6px">Your own ROM files (.nes .gb .gbc .gba .sms .gg .md .sfc …) or a game pack .zip. Up to 64 MB.</div>
        <h3>Picture on the visor</h3>
        <div class="seg" data-pg="views">${VIEWS.map(([v, t]) => `<button data-pgview="${v}" data-nobusy>${t}</button>`).join("")}</div>
        <h3>Systems</h3>
        <div class="pg-sys" data-pg="systems"></div>
        <div class="small hidden" data-pg="hint" style="margin-top:6px"></div>
      </div>`;
    const q = n => root.querySelector(`[data-pg="${n}"]`);
    const say = t => { if (opt.toast) opt.toast(t); else { msg = t; render(); } };

    // ───── talking to the Pi ─────
    async function req(path, body) {
      try {
        const r = await fetch(path, body === undefined ? {cache: "no-store"} :
          {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
        if (r.status === 404 && path === "/api/pigames") return {_missing: true};
        const j = await r.json().catch(() => ({}));
        return Object.assign(j, {_ok: r.ok});
      } catch (e) { return {_ok: false, _offline: true, error: "Can't reach the Pi"}; }
    }
    async function load() {
      const j = await req("/api/pigames");
      offline = !!j._offline;
      if (j._missing) { missing = true; st = null; }
      else if (j._ok && j.games) { missing = false; st = j; listen(); }
      render();
    }
    function got(j) { if (j && Array.isArray(j.games)) st = Object.assign(st || {}, j); else load(); render(); }
    async function act(body, label) {
      const j = await req("/api/pigames", body);
      if (!j._ok || j.ok === false) say(j.error || "That didn't work");
      else if (label) say(label);
      got(j._ok ? j : null);
      return j;
    }
    function listen() {
      if (subscribed) return;
      subscribed = true;
      const handle = d => { if (!st) return; const was = st.running; st.running = d || null; render();
        if (d && !was && opt.onStart) opt.onStart(); };
      if (opt.subscribe) { opt.subscribe("pigame", handle); return; }
      const open = () => {
        ownES = new EventSource("/events");
        ownES.addEventListener("pigame", e => { try { handle(JSON.parse(e.data)); } catch (x) {} });
        ownES.onerror = () => { ownES.close(); ownES = null; setTimeout(open, 4000); };
      };
      open();
    }

    // ───── drawing ─────
    function render() {
      q("missing").classList.toggle("hidden", !missing);
      q("offline").classList.toggle("hidden", !offline || missing || !!st);
      q("main").classList.toggle("hidden", !st);
      if (!st) { setRunning(false); return; }
      const run = st.running, sys = {};
      (st.systems || []).forEach(s => sys[s.id] = s);
      q("now").classList.toggle("hidden", !run);
      if (run) {
        q("nowName").textContent = run.name || run.id;
        q("nowSub").textContent = [(sys[run.system] || {}).name || run.system, run.fps ? run.fps.toFixed(0) + " fps" : ""].filter(Boolean).join(" · ");
        q("nowTag").textContent = run.paused ? "Paused" : "Playing";
        q("nowTag").className = "pill " + (run.paused ? "pur" : "on");
        q("nowErr").textContent = run.error || ""; q("nowErr").classList.toggle("hidden", !run.error);
        root.querySelector('[data-pga="pause"]').textContent = run.paused ? "Resume" : "Pause";
      }
      setRunning(!!run);
      root.querySelectorAll("[data-pgview]").forEach(b => b.classList.toggle("sel", b.dataset.pgview === (st.view || "fit")));
      const games = (st.games || []).slice().sort((a, b) => String(a.name).localeCompare(String(b.name)));
      q("list").innerHTML = games.length ? games.map(g => {
        const s = g.kind === "pack" ? "Game pack" : (sys[g.system] || {}).name || g.system || "";
        const on = run && run.id === g.id, notReady = g.kind !== "pack" && sys[g.system] && sys[g.system].ready === false;
        return `<div class="pg-game"><div class="nm"><b>${esc(g.name)}</b><span class="small">${esc([s, size(g.size), g.builtin ? "built in" : ""].filter(Boolean).join(" · "))}${notReady ? " · system not ready" : ""}</span></div>
          <button class="${on ? "sel" : "pri"}" data-pgplay="${esc(g.id)}" ${on || busyId === g.id ? "disabled" : ""}>${on ? "Playing" : busyId === g.id ? "…" : "Play"}</button>
          ${g.builtin ? "" : `<button class="dang" data-pgdel="${esc(g.id)}" data-pgname="${esc(g.name)}" aria-label="Delete ${esc(g.name)}">Delete</button>`}</div>`;
      }).join("") : `<div class="empty"><img src="/app/cat.png" alt="" style="width:48px"><div class="small">No games yet. Add a ROM file you own, or a game pack .zip, below.</div></div>`;
      const systems = st.systems || [];
      q("systems").innerHTML = systems.length ? systems.map(s => `<span class="pill ${s.ready ? "on" : ""}" title="${esc(s.note || (s.exts || []).join(" "))}">${esc(s.name)}: ${s.ready ? "ready" : "not installed"}</span>`).join("")
        : `<span class="small">No systems reported.</span>`;
      const hint = [];
      if (!systems.some(s => s.ready) && st.cores_hint) hint.push(st.cores_hint);
      systems.filter(s => s.note).forEach(s => hint.push(`${s.name}: ${s.note}`));
      q("hint").textContent = hint.join(" · ");
      q("hint").classList.toggle("hidden", !q("hint").textContent);
      if (msg) { q("upInfo").textContent = msg; msg = ""; }
    }

    // ───── buttons ─────
    root.addEventListener("click", e => {
      const b = e.target.closest("button"); if (!b || !root.contains(b)) return;
      if (b.dataset.pgplay) {
        busyId = b.dataset.pgplay; render();
        if (opt.onStart) opt.onStart();
        return act({action: "start", id: b.dataset.pgplay}).finally(() => { busyId = ""; render(); });
      }
      if (b.dataset.pgdel) {
        if (!confirm(`Delete ${b.dataset.pgname} from the Pi?`)) return;
        return act({action: "delete", id: b.dataset.pgdel}, "Deleted");
      }
      if (b.dataset.pgview) { st.view = b.dataset.pgview; render(); return act({action: "view", view: b.dataset.pgview}); }
      const a = b.dataset.pga;
      if (a === "pause") { if (st.running) st.running.paused = !st.running.paused; render(); return act({action: "pause"}); }
      if (a === "reset") { if (!confirm("Restart this game from the beginning?")) return; return act({action: "reset"}); }
      if (a === "stop") { release(); return act({action: "stop"}); }
    });

    // ───── adding games ─────
    function upload(f, onPct) {
      return new Promise(res => {
        const x = new XMLHttpRequest();
        x.open("POST", "/api/pigames/upload?name=" + encodeURIComponent(f.name));
        x.setRequestHeader("Content-Type", "application/octet-stream");
        x.timeout = 20 * 60 * 1000;
        x.upload.onprogress = e => e.lengthComputable && onPct(e.loaded / e.total);
        x.onload = () => { let j = {}; try { j = JSON.parse(x.responseText); } catch (e) {}
          if (x.status === 404) j.error = "This Pi can't take games yet: update it first";
          res(Object.assign({_ok: x.status < 300 && j.ok !== false}, j)); };
        x.onerror = x.ontimeout = () => res({_ok: false, error: "Upload failed (connection dropped)"});
        x.send(f);
      });
    }
    q("file").addEventListener("change", async () => {
      const inp = q("file"), files = [...inp.files]; if (!files.length) return;
      inp.disabled = true; q("addBtn").style.opacity = .5; q("upBar").classList.remove("hidden");
      const info = q("upInfo"), was = info.textContent;
      let ok = 0, last = "";
      for (const [i, f] of files.entries()) {
        const ext = (f.name.match(/\.[^.]+$/) || [""])[0].toLowerCase();
        if (!EXTS.includes(ext)) { say(`${f.name}: not a game file I know (${EXTS.join(" ")})`); continue; }
        if (f.size > MAX) { say(`${f.name} is too big (${size(f.size)}, up to 64 MB)`); continue; }
        info.textContent = `Uploading ${f.name} (${size(f.size)})…`;
        const j = await upload(f, p => { q("upBar").querySelector("i").style.width = (100 * (i + p) / files.length) + "%";
          info.textContent = `Uploading ${f.name}: ${Math.round(p * 100)}%`; });
        if (j._ok) { ok++; last = j.name || f.name; } else say(`${f.name}: ${j.error || "upload failed"}`);
      }
      inp.value = ""; inp.disabled = false; q("addBtn").style.opacity = ""; q("upBar").classList.add("hidden");
      q("upBar").querySelector("i").style.width = "0";
      info.textContent = was;
      if (ok) say(ok === 1 ? `Added ${last}` : `Added ${ok} games`);
      load();
    });

    // ───── controls: touch pad, keyboard, game controllers ─────
    const touch = new Map();          // pointerId -> {dpad: bool, keys: Set}
    const kb = new Set();             // keyboard
    let gp = new Set(), held = "", running = false, rafOn = false, seq = 0;
    const pad = q("pad"), dpad = pad.querySelector(".pg-dpad");
    function dirKeys(x, y) {          // finger position -> d-pad buttons (diagonals allowed)
      const r = dpad.getBoundingClientRect(), dx = (x - r.left) / r.width - 0.5, dy = (y - r.top) / r.height - 0.5;
      const ax = Math.abs(dx), ay = Math.abs(dy), k = new Set();
      if (Math.max(ax, ay) < 0.1 || Math.max(ax, ay) > 0.9) return k;     // dead centre / slid far away
      if (ax > ay * 0.5) k.add(dx > 0 ? "right" : "left");
      if (ay > ax * 0.5) k.add(dy > 0 ? "down" : "up");
      return k;
    }
    function track(e, first) {
      let t = touch.get(e.pointerId);
      if (!t) {
        if (!first) return;
        const el = e.target.closest && e.target.closest("[data-pk]");
        t = {dpad: !!el && el.dataset.pk === "dpad", keys: new Set()}; touch.set(e.pointerId, t);
      }
      let keys;
      if (t.dpad) keys = dirKeys(e.clientX, e.clientY);
      else {
        const el = document.elementFromPoint(e.clientX, e.clientY), k = el && el.closest("[data-pk]");
        keys = new Set(k && pad.contains(k) && k.dataset.pk !== "dpad" ? [k.dataset.pk] : []);
      }
      const fresh = [...keys].some(k => !t.keys.has(k));
      t.keys = keys;
      if (fresh) buzz();
      update();
    }
    function buzz() { if (isNative) native({haptic: "light"}); else if (navigator.vibrate) try { navigator.vibrate(12); } catch (e) {} }
    pad.addEventListener("pointerdown", e => { e.preventDefault(); try { pad.setPointerCapture(e.pointerId); } catch (x) {} track(e, true); });
    pad.addEventListener("pointermove", e => { if (touch.has(e.pointerId)) { e.preventDefault(); track(e); } });
    const lift = e => { if (touch.delete(e.pointerId)) update(); };
    pad.addEventListener("pointerup", lift); pad.addEventListener("pointercancel", lift); pad.addEventListener("lostpointercapture", lift);
    pad.addEventListener("contextmenu", e => e.preventDefault());
    pad.addEventListener("touchstart", e => e.preventDefault(), {passive: false});    // no double-tap zoom / long-press menus

    const typing = () => { const a = document.activeElement; return a && (/^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) || a.isContentEditable); };
    addEventListener("keydown", e => {
      const k = KEYS[e.code]; if (!k || !running || typing() || e.ctrlKey || e.metaKey || e.altKey) return;
      e.preventDefault(); if (!kb.has(k)) { kb.add(k); update(); }
    });
    addEventListener("keyup", e => { const k = KEYS[e.code]; if (k && kb.delete(k)) update(); });
    addEventListener("blur", () => { if (kb.size) { kb.clear(); update(); } });
    document.addEventListener("visibilitychange", () => { if (document.hidden) release(); });

    function pollPads() {
      if (!running) { rafOn = false; return; }
      const now = new Set();
      let any = false;
      for (const p of (navigator.getGamepads ? navigator.getGamepads() : [])) {
        if (!p || !p.connected) continue;
        any = true;
        p.buttons.forEach((b, i) => { if (PADMAP[i] && (b.pressed || b.value > 0.5)) now.add(PADMAP[i]); });
        const ax = p.axes[0] || 0, ay = p.axes[1] || 0;
        if (ax < -0.5) now.add("left"); if (ax > 0.5) now.add("right");
        if (ay < -0.5) now.add("up"); if (ay > 0.5) now.add("down");
      }
      if ([...now].sort().join() !== [...gp].sort().join()) { gp = now; update(); }
      if (!any) { rafOn = false; return; }     // starts again when a controller is plugged in
      requestAnimationFrame(pollPads);
    }
    function startPads() { if (running && !rafOn) { rafOn = true; requestAnimationFrame(pollPads); } }
    addEventListener("gamepadconnected", e => { say(`Controller connected: ${String(e.gamepad.id).split("(")[0].trim() || "gamepad"}`); startPads(); });

    // the full set of held buttons goes to the Pi on every change, and again every second while held
    // (the Pi lets go of everything after 3 s without news). Sent in order, so a quick tap is never lost.
    let sending = false; const queue = [];
    function heldNow() { const s = new Set([...kb, ...gp]); touch.forEach(t => t.keys.forEach(k => s.add(k))); return [...s].sort(); }
    function update() {
      const keys = running ? heldNow() : [];
      pad.querySelectorAll("[data-pk], [data-dir]").forEach(el => el.classList.toggle("on", keys.includes(el.dataset.pk || el.dataset.dir)));
      const k = keys.join();
      if (k === held) return;
      held = k; send(keys);
    }
    function send(keys) {
      if (queue.length >= 2) queue[queue.length - 1] = keys; else queue.push(keys);
      if (sending) return;
      sending = true;
      (async () => {
        while (queue.length) {
          const ks = queue.shift();
          try { await fetch("/api/pigames/input", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({keys: ks, seq: ++seq})}); }
          catch (e) {}
        }
        sending = false;
      })();
    }
    setInterval(() => { if (running && held) send(held.split(",")); }, 1000);
    function release() { touch.clear(); kb.clear(); gp = new Set(); if (held) { held = ""; send([]); } update(); }
    function setRunning(on) {
      if (on === running) return;
      running = on;
      if (on) startPads(); else release();
    }

    // ───── start ─────
    load();
    let tick = 0;
    setInterval(() => {
      tick++;
      if (document.hidden) return;
      const shown = root.offsetParent !== null;
      if (missing) { if (shown && tick % 3 === 0) load(); return; }      // every 18 s: maybe the Pi got updated
      if (shown || (st && st.running)) load();
    }, 6000);
    return {reload: load, isRunning: () => running, stopInput: release};
  };
})();
