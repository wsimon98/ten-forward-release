// TEN FORWARD — the public dial. Every url is relative, so this page works at /listen/ or behind any proxy prefix.
(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const audio = $("#audio");
  const strip = $("#strip");
  const state = { stations: [], station: null, song: null, playedMarked: false, timer: null, poll: null, settle: null, centred: null };
  try { state.station = localStorage.getItem("tf_listen_station"); } catch {}

  async function api(path, opts = {}) {
    const o = { headers: {}, cache: "no-store", ...opts };
    if (o.body) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(o.body); }
    const r = await fetch(path, o);
    if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch {} throw new Error(m); }
    return r.json();
  }
  const coverLine = (s) => { const c = s && s.cover_of; if (!c || !(c.track || c.artist)) return ""; const who = c.artist ? `${c.track || "a song"} — ${c.artist}` : (c.track || "another song"); return `${c.kind === "interpolation" ? "Interpolates" : "Cover of"} ${who}`; };
  const byId = (id) => state.stations.find((x) => x.id === id);
  const chipNote = (s) => (s.live ? "LIVE · " : "") + (s.cooking ? "cooking" : s.ready + " songs");

  // ------------------------------------------------------------------ the dial
  // A strip of channel names that scrolls sideways (finger, wheel, or the arrows) and snaps one under the
  // needle. The channel under the needle after the strip settles is the one tuned in; scrolling past three
  // channels on the way to a fourth tunes only the fourth.
  function renderStrip() {
    const items = state.stations.map((s) => `<button class="ch ${s.id === state.station ? "on" : ""}" data-id="${esc(s.id)}" style="--c:var(--${esc(s.color || "dim")})"><i></i>${esc(s.name)}${s.second_name ? `<em>${esc(s.second_name)}</em>` : ""}<small>${chipNote(s)}</small></button>`).join("");
    strip.innerHTML = `<div class="pad"></div>${items || '<div class="hint">No channels are open right now.</div>'}<div class="pad"></div>`;
    strip.querySelectorAll(".ch").forEach((b) => b.addEventListener("click", () => { scrollToId(b.dataset.id, true); tuneIn(b.dataset.id); }));
    markCentred();
  }
  function chips() { return [...strip.querySelectorAll(".ch")]; }
  function centred() {
    const mid = strip.scrollLeft + strip.clientWidth / 2;
    let best = null, d = Infinity;
    for (const b of chips()) { const c = b.offsetLeft + b.offsetWidth / 2; const dd = Math.abs(c - mid); if (dd < d) { d = dd; best = b; } }
    return best;
  }
  function markCentred() {
    const b = centred();
    state.centred = b ? b.dataset.id : null;
    chips().forEach((x) => x.classList.toggle("on", x === b));
    const at = b ? byId(b.dataset.id) || {} : {};
    $("#dial-name").textContent = at.name || "";
    if (at.second_name) { const em = document.createElement("em"); em.textContent = at.second_name; $("#dial-name").append(" ", em); }
  }
  function scrollToId(id, smooth) {
    const b = chips().find((x) => x.dataset.id === id);
    if (!b) return;
    strip.scrollTo({ left: b.offsetLeft + b.offsetWidth / 2 - strip.clientWidth / 2, behavior: smooth ? "smooth" : "instant" });
  }
  function settled() {
    markCentred();
    if (state.centred && state.centred !== state.station) tuneIn(state.centred);
  }
  strip.addEventListener("scroll", () => { markCentred(); clearTimeout(state.settle); state.settle = setTimeout(settled, 450); }, { passive: true });
  function step(dir) {
    const list = chips(); if (!list.length) return;
    const i = Math.max(0, list.findIndex((x) => x.dataset.id === (state.centred || state.station)));
    const j = Math.min(list.length - 1, Math.max(0, i + dir));
    scrollToId(list[j].dataset.id, true);
  }
  $("#dial-left").addEventListener("click", () => step(-1));
  $("#dial-right").addEventListener("click", () => step(1));
  document.addEventListener("keydown", (e) => { if (e.key === "ArrowLeft") step(-1); if (e.key === "ArrowRight") step(1); if (e.key === " " && e.target === document.body) { e.preventDefault(); $("#btn-play").click(); } });
  strip.addEventListener("wheel", (e) => { if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) { e.preventDefault(); strip.scrollLeft += e.deltaY; } }, { passive: false });

  async function loadStations() {
    try { state.stations = await api("api/stations"); renderStrip(); } catch (e) { strip.innerHTML = `<div class="hint">${esc(e.message)}</div>`; }
  }

  // ------------------------------------------------------------------ now playing
  function renderNow(s) {
    const st = byId(s.station_id);
    $("#now").innerHTML = `<div class="nt">${esc(s.title)}</div>${coverLine(s) ? `<div class="nc">${esc(coverLine(s))}</div>` : ""}`;
    document.title = `${s.title} · 10FWD Radio`;
    $("#btn-dl").href = s.download; $("#btn-dl").hidden = false;
    $("#btn-next").disabled = false; $("#btn-play").disabled = false;
    if ("mediaSession" in navigator) {
      navigator.mediaSession.metadata = new MediaMetadata({ title: s.title, artist: "10FWD Radio", album: st ? st.name : "", artwork: [{ src: "icon.png", sizes: "192x192", type: "image/png" }] });
      navigator.mediaSession.setActionHandler("play", () => { if (live) livePause(false); else audio.play(); });
      navigator.mediaSession.setActionHandler("pause", () => { if (live) livePause(true); else audio.pause(); });
      navigator.mediaSession.setActionHandler("nexttrack", live ? null : () => next(false));
    }
  }
  function renderCooking(r) {
    const el = $("#cooking");
    const c = r.station && r.station.cooking;
    if (!c && !r.pending_jobs) { el.hidden = true; return; }
    const pct = Math.round(((c && c.progress) || 0) * 100);
    el.hidden = false;
    el.innerHTML = c ? `<div>${c.status === "running" ? "BEING MADE RIGHT NOW" : "NEXT IN LINE"}: ${esc(c.title || "untitled")}</div>${c.status === "running" ? `<div class="bar"><i style="width:${pct}%"></i></div><div class="hint">${pct}%</div>` : ""}`
                     : `<div>${r.pending_jobs} song${r.pending_jobs === 1 ? "" : "s"} in the line. One takes a few minutes.</div>`;
  }

  async function tuneIn(id) {
    if (!byId(id)) return;
    state.station = id; try { localStorage.setItem("tf_listen_station", id); } catch {}
    markCentred();
    await next(true);
  }
  // ------------------------------------------------------------------ live channels
  // A live channel is one station for everyone: the radio says which song is on and the moment it started (api/now),
  // and this page plays it at that place, read off the radio's clock. No Next here: nobody pulls a song of their own.
  const ME = Math.random().toString(36).slice(2, 10);
  let live = null;
  // This browser's own switch (the LIVE button): off = a live channel plays here as an ordinary one, with its own Next.
  let liveOff = false;
  try { liveOff = localStorage.getItem("tf-listen:liveOff") === "1"; } catch {}
  const wantsLive = (st) => !!st && !!st.live && !liveOff;
  const liveClock = () => Date.now() / 1000 + live.off;            // the radio's time, in seconds
  function liveLook() {
    $("#btn-next").hidden = !!live;
    const b = $("#btn-live"), st = byId(state.station);
    b.hidden = !(st && st.live);
    b.classList.toggle("off", liveOff);
    b.textContent = liveOff ? "LIVE OFF" : "● LIVE";
    b.title = liveOff ? "You are listening on your own here. Click to rejoin the live channel where it is now."
      : "Live: the same song as everyone. Click to listen on your own here: pause carries on and NEXT is yours.";
    const note = $("#live-note");
    note.hidden = !live;
    if (live && live.stream) note.innerHTML = `LIVE: everyone tuned in hears the same song at the same moment. <a href="${esc(live.stream)}" target="_blank" rel="noopener">Address for a radio app</a>`;
  }
  function liveStop() {
    if (!live) return;
    clearTimeout(live.timer); clearTimeout(live.startTimer); clearInterval(live.tick);
    live = null;
    try { audio.playbackRate = 1; } catch {}
    liveLook();
  }
  function livePause(pause) {
    if (!live) return;
    live.paused = pause;
    if (pause) { clearTimeout(live.timer); clearTimeout(live.startTimer); audio.pause(); }    // a paused page stops asking
    else liveSync();                                                                         // play again joins where the channel is now
  }
  async function liveSync() {
    const id = state.station, st = byId(id);
    if (!wantsLive(st)) { liveStop(); liveLook(); return; }
    if (!live || live.station !== id) {
      liveStop();
      live = { station: id, off: 0, rtt: 1e9, started: null, duration: 0, paused: false, busy: false, again: false, warm: null, stream: null };
      live.tick = setInterval(liveAlign, 1000);
    }
    const L = live;
    if (L.busy) { L.again = true; return; }       // one question at a time
    L.busy = true;
    clearTimeout(L.timer); clearTimeout(state.timer);
    let r = null, err = null; const t0 = Date.now();
    try { r = await api(`api/now?station=${encodeURIComponent(id)}&c=${ME}`); } catch (e) { err = e; }
    const t1 = Date.now();
    L.busy = false;
    if (live !== L || state.station !== id || L.paused) return;
    if (L.again) { L.again = false; return liveSync(); }
    if (err) {
      $("#cooking").hidden = false; $("#cooking").innerHTML = `<div>Reconnecting to the radio… (${esc(err.message)})</div>`;
      L.timer = setTimeout(liveSync, 5000); return;
    }
    if (!r.live) { st.live = false; liveStop(); return next(true); }      // the channel is ordinary again
    const rtt = (t1 - t0) / 1000, off = r.server_time - (t0 + t1) / 2000;
    if (rtt <= L.rtt || Math.abs(off - L.off) > 0.5) { L.off = off; L.rtt = rtt; } else L.rtt += 0.004;
    L.stream = r.stream;
    renderCooking(r);
    if (!r.song) {
      state.song = null; L.started = null; audio.removeAttribute("src");
      $("#now").innerHTML = `<div class="nt">Warming up…</div><div class="hint">${r.power === false ? "The radio is powered down right now; nothing new is being made." : r.asked ? "Nothing on this channel yet. A song was just asked for; it takes a few minutes." : "The first song is on its way."}</div>`;
      $("#btn-play").disabled = true; $("#btn-dl").hidden = true;
      L.timer = setTimeout(liveSync, 15000); liveLook(); return;
    }
    if (L.started !== r.started || !state.song || state.song.id !== r.song.id) {
      L.started = r.started; L.duration = r.duration;
      state.song = r.song; state.playedMarked = true;       // the radio counts the play itself, once for everyone
      liveLook(); renderNow(r.song);
      audio.src = r.song.url;                               // loaded, not started: liveAlign starts it at the right place
    } else L.duration = r.duration;
    liveLook(); liveAlign();
    const left = r.started + r.duration - liveClock();
    L.timer = setTimeout(liveSync, Math.max(300, Math.min(8000, left * 1000 + 40)));
    if (r.next && left < 25 && L.warm !== r.next.id) { L.warm = r.next.id; try { L.warmEl = new Audio(); L.warmEl.preload = "auto"; L.warmEl.src = r.next.url; } catch {} }
  }
  // Far out (a late join, a stall): jump to the right place. A little out: a few percent faster or slower until it is.
  function liveAlign() {
    const L = live;
    if (!L || L.started === null || L.paused || !state.song) return;
    clearTimeout(L.startTimer);
    const pos = liveClock() - L.started;
    if (pos < 0) {                                          // the second of quiet before a song
      try { if (!audio.paused) audio.pause(); if (audio.currentTime > 0.05) audio.currentTime = 0; } catch {}
      L.startTimer = setTimeout(liveAlign, Math.max(5, -pos * 1000));
      return;
    }
    if (audio.ended || pos >= L.duration - 0.25) return;
    if (audio.readyState < 1) {
      if (!L.metaWait) { L.metaWait = true; audio.addEventListener("loadedmetadata", () => { L.metaWait = false; if (live === L) liveAlign(); }, { once: true }); }
      return;
    }
    if (audio.seeking) return;
    const d = audio.currentTime - pos;
    try {
      if (audio.paused || Math.abs(d) > 1.2) {
        if (Math.abs(d) > 0.08) audio.currentTime = Math.max(0, Math.min(pos + 0.12, (audio.duration || L.duration) - 0.3));
        audio.playbackRate = 1;
        if (audio.paused) audio.play().catch(() => { $("#btn-play").textContent = "PLAY"; L.paused = true; clearTimeout(L.timer); });
      } else audio.playbackRate = Math.abs(d) > 0.05 ? 1 - Math.max(-0.06, Math.min(0.06, d * 0.3)) : 1;
    } catch {}
  }
  window.tfLive = () => (live && live.started !== null ? { song: state.song && state.song.id, at: audio.currentTime, want: liveClock() - live.started, off: live.off, rtt: live.rtt, rate: audio.playbackRate, paused: audio.paused } : null);

  async function next(fresh) {
    if (!state.station) return;
    if (wantsLive(byId(state.station))) return liveSync();
    liveStop(); liveLook();
    clearTimeout(state.timer);
    const asked = state.station;
    try {
      const exclude = !fresh && state.song ? state.song.id : "";
      const r = await api(`api/next?station=${encodeURIComponent(asked)}&exclude=${encodeURIComponent(exclude)}`);
      if (asked !== state.station) return;        // the dial moved on while this was in flight
      renderCooking(r);
      if (r.song) {
        state.song = r.song; state.playedMarked = false;
        renderNow(r.song);
        audio.src = r.song.url; audio.play().catch(() => { $("#btn-play").textContent = "PLAY"; });
      } else {
        state.song = null; audio.removeAttribute("src");
        $("#now").innerHTML = `<div class="nt">Warming up…</div><div class="hint">${r.power === false ? "The radio is powered down right now; nothing new is being made." : r.asked ? "Nothing on this channel yet. A song was just asked for; it takes a few minutes." : "The first song is on its way."}</div>`;
        $("#btn-play").disabled = true; $("#btn-next").disabled = true; $("#btn-dl").hidden = true;
        state.timer = setTimeout(() => next(true), 15000);
      }
    } catch (e) {
      // the radio did not answer (restarting, or the line dropped): keep what is on screen and try again shortly
      $("#cooking").hidden = false; $("#cooking").innerHTML = `<div>Reconnecting to the radio… (${esc(e.message)})</div>`;
      state.timer = setTimeout(() => next(fresh), 5000);
    }
    pollCooking();
  }
  function pollCooking() {
    clearTimeout(state.poll);
    state.poll = setTimeout(async () => {
      try {
        const fresh = await api("api/stations");
        const same = fresh.length === state.stations.length && fresh.every((s, i) => s.id === state.stations[i].id);
        state.stations = fresh;
        if (same) chips().forEach((b) => { const s = byId(b.dataset.id); if (s) b.querySelector("small").textContent = chipNote(s); });
        else { renderStrip(); scrollToId(state.station, false); }
        const st = byId(state.station); if (st) renderCooking({ station: st, pending_jobs: st.cooking ? 1 : 0 });
        if (wantsLive(st) && !live && state.song && !audio.paused) liveSync();     // the channel went live while it was on
        else if (!live) liveLook();
      } catch {}
      pollCooking();
    }, 15000);
  }

  $("#btn-play").addEventListener("click", () => { if (live && live.started !== null) return livePause(!(live.paused || audio.paused)); if (!audio.src) { if (!state.station && state.centred) state.station = state.centred; next(true); return; } if (audio.paused) audio.play(); else audio.pause(); });
  $("#btn-next").addEventListener("click", () => next(false));
  // Out of the live channel, or back into it, for this browser only. Going out keeps the song that is on.
  $("#btn-live").addEventListener("click", () => {
    const st = byId(state.station); if (!st || !st.live) return;
    liveOff = !liveOff;
    try { localStorage.setItem("tf-listen:liveOff", liveOff ? "1" : "0"); } catch {}
    if (liveOff) {
      const L = live;
      if (L) {
        const paused = L.paused, had = L.started !== null && !!state.song;
        liveStop();
        if (had) { $("#btn-next").disabled = false; if (!paused && audio.paused) audio.play().catch(() => {}); }
        else next(true);
      }
    } else liveSync();
    liveLook();
  });
  audio.addEventListener("play", () => { $("#btn-play").textContent = "PAUSE"; });
  audio.addEventListener("pause", () => { $("#btn-play").textContent = "PLAY"; });
  audio.addEventListener("ended", () => (live ? liveSync() : next(false)));
  audio.addEventListener("error", () => { if (audio.src && !live) state.timer = setTimeout(() => next(false), 3000); });
  audio.addEventListener("timeupdate", () => {
    if (state.song && !state.playedMarked && audio.currentTime > 10) {
      state.playedMarked = true;
      api("api/played", { method: "POST", body: { id: state.song.id } }).catch(() => {});
    }
  });

  (async () => {
    try { const h = await api("api/hello"); if (h.tagline) $("#tagline").textContent = h.tagline; } catch {}
    await loadStations();
    if (state.station && !byId(state.station)) state.station = null;
    // park the needle on the remembered channel (or the first one) without starting sound: browsers want a tap first
    const start = state.station || (state.stations[0] || {}).id;
    if (start) { state.station = start; scrollToId(start, false); markCentred(); $("#btn-play").disabled = false; $("#now").innerHTML = `<div class="hint">Press PLAY to tune in to ${esc((byId(start) || {}).name || "")}, or turn the dial.</div>`; }
  })();
})();
