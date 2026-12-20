// The screen page: a background video that loops without a jump, slides that come and go over it, effects drawn on
// top, and music. Everything it needs is in window.SCREEN (config.js, written by the app or baked into an exported
// folder), so the same file runs inside the app, from a folder opened off a disk, or on a web host.
// Keys: 1-9 show a slide, 0 hide it, F next video, N next song, M sound off / on.
(() => {
  let cfg = window.SCREEN || { scenes: [] };
  const $ = (id) => document.getElementById(id);
  const slideEl = $("slide"), fx = $("fx"), fb = $("fallback"), audio = $("audio"), songEl = $("song"), statusEl = $("status"), tap = $("soundtap");
  const fxc = fx.getContext("2d"), fbc = fb.getContext("2d");
  const FX = window.SCREEN_FX || {};
  const live = !!cfg.live;                      // true inside the app: settings and songs can change under us
  const ask = new URLSearchParams(location.search);
  const preview = !!ask.get("preview");         // the Screens tab's little preview: no sound, and it never counts as a TV
  const shuffle = (a) => { for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };

  // ---- keep the screen awake, start fresh twice a day, hide the mouse when nobody is moving it ----
  async function wake() { try { await navigator.wakeLock.request("screen"); } catch {} }
  wake(); document.addEventListener("visibilitychange", () => { if (!document.hidden) wake(); });
  setTimeout(() => location.reload(), 12 * 3600e3);
  let note, idle;
  function say(msg, ms = 3000) { statusEl.textContent = msg; statusEl.className = "on"; clearTimeout(note); note = setTimeout(() => { statusEl.className = ""; }, ms); }
  function stir() { document.body.classList.remove("idle"); clearTimeout(idle); idle = setTimeout(() => document.body.classList.add("idle"), 3000); }
  document.addEventListener("mousemove", stir); stir();

  // ---- which scene is on right now: the first one whose dates, days and hours fit; else the one with none ----
  const DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];
  const md = (s) => { const m = /^(?:(\d{4})-)?(\d{2})-(\d{2})$/.exec(s || ""); return m ? { y: m[1] ? +m[1] : 0, n: +m[2] * 100 + +m[3] } : null; };
  function inDates(sc, d) {
    const a = md(sc.from), b = md(sc.to);
    if (!a && !b) return true;
    const n = (d.getMonth() + 1) * 100 + d.getDate();
    if ((a && a.y) || (b && b.y)) {             // a year was given: a one-off stretch
      const day = d.getFullYear() * 10000 + n;
      return day >= (a ? (a.y || d.getFullYear()) * 10000 + a.n : 0) && day <= (b ? (b.y || d.getFullYear()) * 10000 + b.n : 99999999);
    }
    const lo = a ? a.n : 101, hi = b ? b.n : 1231;  // month and day only: every year, and it may run over New Year
    return lo <= hi ? n >= lo && n <= hi : n >= lo || n <= hi;
  }
  function inHours(sc, d) {
    const m = /^(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})$/.exec(sc.hours || "");
    if (!m) return true;
    const n = d.getHours() * 60 + d.getMinutes(), lo = +m[1] * 60 + +m[2], hi = +m[3] * 60 + +m[4];
    return lo <= hi ? n >= lo && n < hi : n >= lo || n < hi;
  }
  const inDays = (sc, d) => !(sc.days && sc.days.length) || sc.days.includes(DAYS[d.getDay()]);
  const dated = (sc) => !!(sc.from || sc.to || sc.hours || (sc.days && sc.days.length));
  function pickScene(d = new Date()) {
    const all = cfg.scenes || [];
    const forced = ask.get("scene");
    return (forced && all.find((sc) => sc.name === forced)) || all.find((sc) => dated(sc) && inDates(sc, d) && inDays(sc, d) && inHours(sc, d)) || all.find((sc) => !dated(sc)) || all[0] || null;
  }

  // ---- slides ----
  let scene = null, slides = [], order = [], pos = 0, showing = -1, slideTimer;
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  function drawQr(rows) {
    const quiet = 4, px = 8, n = rows.length, c = el("canvas");
    c.width = c.height = (n + quiet * 2) * px;
    const g = c.getContext("2d");
    g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height); g.fillStyle = "#000";
    rows.forEach((row, y) => { for (let x = 0; x < n; x++) if (row[x] === "1") g.fillRect((x + quiet) * px, (y + quiet) * px, px, px); });
    return c;
  }
  // builds the slide; resolves true when it is ready to be faded in (a picture waits until it has loaded)
  function renderSlide(s) {
    slideEl.textContent = "";
    slideEl.className = "kind-" + (s.type === "qr" ? "qr" : s.type === "image" ? "image" : "text") + (s.fit === "cover" ? " fit-cover" : "");
    if (s.type === "image") {
      const img = new Image();
      img.alt = s.caption || ""; img.src = s.src;
      slideEl.append(img);
      if (s.caption) slideEl.append(el("figcaption", "", s.caption));
      return new Promise((done) => { img.onload = () => done(true); img.onerror = () => done(false); setTimeout(() => done(img.complete && img.naturalWidth > 0), 8000); });
    }
    const words = s.type === "qr" ? el("div", "words") : slideEl;
    if (s.title) words.append(el("h1", "", s.title));
    for (const line of s.lines || []) {
      const hi = /^\*.+\*$/.test(line);          // a line wrapped in *stars* is the highlight line
      words.append(el("p", hi ? "hi" : "", hi ? line.slice(1, -1) : line));
    }
    if (s.type === "qr") {
      // the code is a real link too: on a TV you scan it, on a web page you can click or tap it
      const a = el("a", "qr");
      a.href = s.url; a.target = "_blank"; a.rel = "noopener";
      if (s.qr) a.append(drawQr(s.qr));
      if (s.caption) a.append(el("span", "", s.caption));
      slideEl.append(words, a);
    }
    return Promise.resolve(true);
  }
  function show(i) {
    clearTimeout(slideTimer);
    const s = slides[i];
    if (!s) return;
    showing = i; slideEl.classList.remove("on");
    renderSlide(s).then((ok) => {
      if (showing !== i) return;
      if (!ok) { showing = -1; slideTimer = setTimeout(next, 500); return; }    // a picture that would not load is skipped
      slideEl.classList.add("on");
      slideTimer = setTimeout(hide, Math.max(2, +s.seconds || 12) * 1000);
    });
  }
  function hide() {
    clearTimeout(slideTimer); showing = -1; slideEl.classList.remove("on");
    if (slides.length) slideTimer = setTimeout(next, Math.max(800, (+cfg.gap_seconds || 0) * 1000));
  }
  function next() {
    if (!slides.length) return;
    if (pos >= order.length) { order = [...slides.keys()]; if (cfg.slide_order === "random") shuffle(order); pos = 0; }
    show(order[pos++]);
  }

  // ---- background video: two layers, crossfaded, so the loop point and a change of video never jump ----
  const vids = [$("va"), $("vb")], bad = new Set();
  let cur = 0, vi = 0, fading = false, videos = [], since = 0;
  function fadeTo(src) {
    const old = vids[cur], nxt = vids[1 - cur];
    fading = true;
    if (nxt.getAttribute("src") !== src) nxt.src = src;
    try { nxt.currentTime = 0; } catch {}
    nxt.style.zIndex = 2; old.style.zIndex = 1;
    nxt.play().then(() => {
      nxt.classList.add("on"); cur = 1 - cur;
      setTimeout(() => { old.classList.remove("on"); old.pause(); fading = false; }, 1300);
    }).catch(() => { fading = false; });
  }
  function nextVideo() {
    const n = videos.length;
    let ks = [...Array(n).keys()].map((i) => (vi + 1 + i) % n).filter((k) => !bad.has(k));   // the others in order, this one last
    if (scene && scene.video_order === "random" && ks.length > 2) ks = [...shuffle(ks.filter((k) => k !== vi)), vi];
    if (!ks.length) return false;
    const changed = ks[0] !== vi;
    vi = ks[0]; since = performance.now(); fadeTo(videos[vi]);
    return changed;
  }
  vids.forEach((v) => v.addEventListener("error", () => {
    const n = videos.indexOf(v.getAttribute("src"));
    if (n < 0) return;
    bad.add(n); fading = false;
    if (n === vi) nextVideo();
  }));
  setInterval(() => {
    const v = vids[cur];
    if (!videos.length || bad.size >= videos.length || fading) return;
    if (v.duration && v.currentTime > v.duration - 1.4) {       // start the crossfade just before the clip ends
      const minutes = scene ? +scene.video_minutes || 0 : 0;
      if (videos.length - bad.size > 1 && minutes > 0 && performance.now() - since >= minutes * 60e3) nextVideo();
      else fadeTo(videos[vi]);
    } else if (v.paused && !v.error && v.getAttribute("src")) v.play().catch(() => {});
  }, 200);

  function startScene(sc) {
    scene = sc;
    clearTimeout(slideTimer); showing = -1; slideEl.classList.remove("on");
    slides = (sc && sc.slides) || []; order = []; pos = 0;
    videos = (sc && sc.videos) || []; bad.clear();
    vi = sc && sc.video_order === "random" && videos.length ? Math.floor(Math.random() * videos.length) : 0;
    since = performance.now();
    if (videos.length) fadeTo(videos[vi]); else vids.forEach((v) => { v.classList.remove("on"); v.pause(); });
    if (slides.length) slideTimer = setTimeout(next, 5000);
  }
  setInterval(() => { const sc = pickScene(); if (sc !== scene) startScene(sc); }, 30000);

  // ---- music: every song once, in a shuffled order, then shuffled again. With two channels they take turns, song
  // by song, each with its own shuffled order; nothing on screen says which channel a song is from. ----
  let list = [], bags = {}, turn = -1, track = null, marked = false, errs = 0, songTimer, songNote;
  const chOf = (s) => s.ch || 0;
  function play() {
    const p = audio.play();
    if (p) p.then(() => { tap.hidden = true; }).catch((e) => { if (e && e.name === "NotAllowedError") tap.hidden = false; });
  }
  // ---- in step (cfg.in_step): the song and the place in it are read off the clock, so every TV and every visitor to
  // a website copy hears the same moment, like a radio, with no server telling them. The order is a shuffle anyone
  // can redo: its seed is the list itself and how many times the list has gone round since a fixed day. ----
  const EPOCH = Date.UTC(2026, 0, 1) / 1000;
  const rnd = (seed) => () => { seed = seed + 0x6D2B79F5 | 0; let t = Math.imul(seed ^ seed >>> 15, 1 | seed); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; };
  const hash = (str) => { let h = 2166136261; for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); } return h >>> 0; };
  let stepList = null;                 // the list the clock is read against; a changed list is taken up only between songs
  function inStep() {
    const songs = (stepList || []).filter((s) => s.duration_s > 5).sort((a, b) => (a.id < b.id ? -1 : 1));
    if (!songs.length) return null;
    const total = songs.reduce((a, s) => a + s.duration_s, 0), now = Date.now() / 1000 - EPOCH;
    const round = Math.floor(now / total);
    let at = now - round * total;
    const seed = hash(songs.map((s) => s.id).join(","));
    const shuffled = (n) => {          // one round's order
      const r = rnd(seed + n);
      const mix = (a) => { for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(r() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };
      const each = [...new Set(songs.map(chOf))].sort((a, b) => a - b).map((c) => mix(songs.filter((s) => chOf(s) === c)));
      const out = [];                  // two channels still take turns
      for (let i = 0; each.some((b) => i < b.length); i++) for (const b of each) if (i < b.length) out.push(b[i]);
      return out;
    };
    const order = songs.length === 2 ? songs.slice() : shuffled(round), n = order.length;
    // a song never plays twice running where one round meets the next: a round that would open with the song the last
    // one closed on trades its first song for a later one of the same channel (never the last one); two songs take turns
    if (n > 2 && round > 0 && shuffled(round - 1)[n - 1].id === order[0].id) {
      let k = 1;
      for (let i = 1; i < n - 1; i++) if (chOf(order[i]) === chOf(order[0])) { k = i; break; }
      [order[0], order[k]] = [order[k], order[0]];
    }
    for (const s of order) { if (at < s.duration_s) return { song: s, at, left: s.duration_s - at }; at -= s.duration_s; }
    return { song: order[0], at: 0, left: order[0].duration_s };
  }
  function stepSong(between) {
    clearTimeout(songTimer);
    if (between || !stepList) stepList = list;
    const now = inStep();
    if (!now) { track = null; audio.removeAttribute("src"); return; }
    songTimer = setTimeout(() => stepSong(true), now.left * 1000 + 60);          // the clock, not the file, says when the next one starts
    if (now.left < 3) return;                                                    // too near the end to join: the next one is moments away
    if (track && track.id === now.song.id && audio.getAttribute("src") === track.url) {
      // already on the right song: only pull it back if it has slipped (a stall, a sleeping tab)
      if (audio.readyState >= 1 && Math.abs(audio.currentTime - now.at) > 2.5) { try { audio.currentTime = now.at; } catch {} }
      if (audio.paused && !audio.ended) play();
      return;
    }
    track = now.song; marked = false;
    audio.src = track.url; audio.volume = preview ? 0 : Math.min(1, Math.max(0, cfg.volume ?? .6));
    audio.addEventListener("loadedmetadata", () => {
      const n = inStep();
      if (n && track && n.song.id === track.id && n.at > 1.5) { try { audio.currentTime = n.at; } catch {} }
    }, { once: true });
    play();
    if (cfg.show_song && track.title) { songEl.textContent = "\u266a " + track.title; songEl.className = "on"; clearTimeout(songNote); songNote = setTimeout(() => { songEl.className = ""; }, 12000); }
  }
  setInterval(() => { if (cfg.in_step && list.length) stepSong(false); }, 20000);
  function nextSong() {
    if (cfg.in_step) return stepSong(true);
    clearTimeout(songTimer);
    if (!list.length) { track = null; audio.removeAttribute("src"); return; }
    const chans = [...new Set(list.map(chOf))].sort((a, b) => a - b);
    turn = chans[(chans.indexOf(turn) + 1) % chans.length];       // the next channel's turn
    let bag = bags[turn] || [];
    if (!bag.length) {
      bag = shuffle(list.filter((s) => chOf(s) === turn).map((s) => s.id));
      if (track && bag.length > 1 && bag[0] === track.id) bag.push(bag.shift());    // never the same song twice in a row
    }
    const id = bag.shift();
    bags[turn] = bag;
    track = list.find((s) => s.id === id) || list[0];
    marked = false;
    audio.src = track.url; audio.volume = preview ? 0 : Math.min(1, Math.max(0, cfg.volume ?? .6));
    play();
    if (cfg.show_song && track.title) { songEl.textContent = "\u266a " + track.title; songEl.className = "on"; clearTimeout(songNote); songNote = setTimeout(() => { songEl.className = ""; }, 12000); }
  }
  function setPlaylist(pl) {
    list = pl || [];
    const ids = new Set(list.map((s) => s.id));
    for (const k of Object.keys(bags)) bags[k] = bags[k].filter((id) => ids.has(id) && chOf(list.find((s) => s.id === id)) === +k);
    if (!track && list.length) nextSong();
  }
  audio.addEventListener("ended", () => { errs = 0; nextSong(); });
  audio.addEventListener("error", () => { if (!audio.getAttribute("src") || cfg.in_step) return; errs++; songTimer = setTimeout(nextSong, errs > list.length ? 60000 : 2000); });
  audio.addEventListener("timeupdate", () => {
    // only a screen that is told to keep its channel cooking counts as a listener
    if (live && !preview && cfg.keep_generating && track && !marked && audio.currentTime > 10) {
      marked = true;
      fetch("api/played", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: track.id }) }).catch(() => {});
    }
  });
  // a browser that was not started as a kiosk wants one tap before it lets sound play
  const unlock = () => { if (tap.hidden || !track) return; if (cfg.in_step) { tap.hidden = true; stepSong(false); } else play(); };
  tap.addEventListener("click", unlock);
  document.addEventListener("pointerdown", unlock); document.addEventListener("keydown", unlock);

  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.altKey || e.metaKey || e.repeat) return;
    const k = e.key.toLowerCase();
    if (/^[1-9]$/.test(k) && slides[k - 1]) show(k - 1);
    else if (k === "0") hide();
    else if (k === "f" && !fading && videos.length) { const before = vi; nextVideo(); say(vi === before ? "Only one video in this scene" : "Video " + (vi + 1) + " of " + videos.length); }
    else if (k === "n" && cfg.in_step) say("Everyone hears the same song here, so there is no skipping");
    else if (k === "n" && list.length) { nextSong(); if (track) say("\u266a " + (track.title || "next song")); }
    else if (k === "m") { audio.muted = !audio.muted; say(audio.muted ? "Sound off" : "Sound on"); }
  }, true);

  // ---- drawn every frame: the effects, and a slow glow behind everything when no video will play ----
  const GLOW = ["rgba(40,70,160,.55)", "rgba(120,40,120,.45)", "rgba(20,110,120,.45)", "rgba(150,70,30,.35)"];
  function glow(t) {
    fbc.globalCompositeOperation = "source-over"; fbc.fillStyle = "#070a12"; fbc.fillRect(0, 0, 400, 225);
    fbc.globalCompositeOperation = "lighter";
    GLOW.forEach((k, i) => {
      const x = 200 + 160 * Math.sin(t * .05 * (i + 1) + i * 2), y = 112 + 80 * Math.cos(t * .04 * (i + 2) + i);
      const g = fbc.createRadialGradient(x, y, 0, x, y, 170);
      g.addColorStop(0, k); g.addColorStop(1, "rgba(0,0,0,0)");
      fbc.fillStyle = g; fbc.fillRect(0, 0, 400, 225);
    });
  }
  let fxWant = null, fxOff = 0;
  setInterval(() => {
    const t = performance.now() / 1000;
    fxc.clearRect(0, 0, 480, 270);
    if (!videos.length || bad.size >= videos.length) glow(t);
    const names = (scene && scene.effects) || [];
    if (!names.length) return;
    const card = showing >= 0 && slideEl.classList.contains("on") && slides[showing] && slides[showing].type !== "image";
    // effects come in with a slide and leave with it, so the video plays clean in between (unless the scene says "always")
    const want = card || scene.effects_when === "always";
    if (want !== fxWant) { fxWant = want; fx.style.opacity = want ? "1" : "0"; fxOff = want ? 0 : t; }
    if (!want && t - fxOff > 2) return;
    const r = slideEl.getBoundingClientRect(), sx = 480 / innerWidth, sy = 270 / innerHeight;
    const env = { card, box: [r.left * sx - 4, r.top * sy - 4, r.right * sx + 4, r.bottom * sy + 4] };
    for (const n of names) if (FX[n]) FX[n](fxc, t, env);
  }, 40);

  // ---- put the settings on screen; inside the app, look for changes once a minute ----
  function apply() {
    // videos and pictures carry the settings' version in their address, so a web cache in front of a site cannot keep
    // serving an old one (or an old "not found") after the screen is published again
    if (!cfg.stamped && cfg.rev) {
      const v = (u) => u + (u.includes("?") ? "" : "?v=" + cfg.rev);
      for (const sc of cfg.scenes || []) {
        sc.videos = (sc.videos || []).map(v);
        for (const sl of sc.slides || []) if (sl.src) sl.src = v(sl.src);
      }
      cfg.stamped = true;
    }
    document.title = cfg.title || "Screen";
    $("theme-css").href = "app/themes/" + (cfg.theme || "clean") + ".css" + (window.SCREEN_V || "");
    startScene(pickScene());
    track = track && (cfg.playlist || []).some((s) => s.id === track.id) ? track : null;
    setPlaylist(cfg.playlist);
    if (cfg.in_step && list.length) stepSong(true);
    if (!(cfg.playlist || []).length && cfg.status && cfg.status.note) say(cfg.status.note, 9000);
  }
  async function poll() {
    try {
      const r = await fetch("api/config", { cache: "no-store" });
      if (!r.ok) return;
      const c = await r.json();
      if (c.rev !== cfg.rev) { cfg = c; apply(); }
      else { cfg.playlist = c.playlist; cfg.status = c.status; cfg.keep_generating = c.keep_generating; cfg.in_step = c.in_step; setPlaylist(c.playlist); }
    } catch {}
  }
  apply();
  if (live && !preview) setInterval(poll, 60000);
})();
