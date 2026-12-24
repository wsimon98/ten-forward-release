/* Screens tab: make and change the full-screen TV pages served at /screen/<name>/. Vanilla JS; talks to screens.py's
   /api/screens. Builds its own page inside #mode-screens, so nothing here depends on app.js. */
(() => {
  // The tab adds itself to the page: a rail button above Settings and its own section, so the only line the main
  // page needs is the script tag that loads this file. A copy of the app without this file simply has no Screens tab.
  let root = document.getElementById("mode-screens");
  if (!root) {
    const settings = document.querySelector('.rail .nav[data-mode="settings"]'), other = document.querySelector("section.mode");
    if (!settings || !other) return;
    const css = document.createElement("link"); css.rel = "stylesheet"; css.href = "/static/screens.css"; document.head.append(css);
    const btn = document.createElement("button");
    btn.className = "nav"; btn.dataset.mode = "screens"; btn.style.background = "var(--blue)"; btn.textContent = "Screens";
    btn.title = "Full-screen pages for a TV: looping video, slides and a channel playing";
    settings.before(btn);
    root = document.createElement("section"); root.className = "mode"; root.id = "mode-screens";
    other.parentNode.append(root);
    // the page's own buttons were wired before this one existed, so this one switches the tab itself
    btn.addEventListener("click", () => {
      document.querySelectorAll(".mode").forEach((m) => m.classList.toggle("on", m === root));
      document.querySelectorAll(".nav").forEach((b) => b.classList.toggle("on", b === btn));
    });
  }
  const $ = (s, r = root) => r.querySelector(s);
  const $$ = (s, r = root) => [...r.querySelectorAll(s)];
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  async function api(path, opts = {}) {
    const o = { headers: {}, ...opts };
    if (o.body && !(o.body instanceof FormData)) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(o.body); }
    const r = await fetch("/api/screens" + path, o);
    if (!r.ok) {
      let msg = r.statusText;
      try { const j = await r.json(); msg = j.detail || j.error || JSON.stringify(j); } catch {}
      throw new Error(r.status === 401 ? "Sign in first" : r.status === 403 ? "Only an admin can change screens" : (typeof msg === "string" ? msg : JSON.stringify(msg)));
    }
    return r.json();
  }
  function toast(msg, err = false) {
    const box = document.getElementById("toasts"); if (!box) return;
    const t = document.createElement("div");
    t.className = "toast" + (err ? " err" : ""); t.textContent = msg; box.appendChild(t);
    setTimeout(() => t.remove(), err ? 7000 : 3500);
  }
  const mb = (n) => n > 1e9 ? (n / 1e9).toFixed(1) + " GB" : Math.max(1, Math.round(n / 1e6)) + " MB";
  const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
  const FX_NAMES = { snow: "Snow", "snowball-kids": "Snowball kids", fireflies: "Fireflies", leaves: "Falling leaves" };
  const KIND = { text: "Words", qr: "Link (QR code)", image: "Picture", folder: "Folder of pictures" };

  const S = { info: null, cur: null, cfg: null, media: [], status: null, missing: [], dirty: false, scene: 0, pub: null, pubTimer: 0 };

  root.innerHTML = `
    <div class="col main-col" id="sc-main"><div class="block"><div class="hint">Loading…</div></div></div>
    <div class="col side-col">
      <div class="block"><div class="block-head"><span class="lbl">Your screens</span></div>
        <div id="sc-list" class="list"></div>
        <div class="sc-row" style="margin-top:10px"><input id="sc-new" maxlength="40" placeholder="new screen name, e.g. lobby"><button class="mini" id="sc-add">Make it</button></div>
      </div>
      <div class="block"><div class="block-head"><span class="lbl">Preview</span><div class="tools"><button class="mini ghost" id="sc-reload" title="Show the saved screen again from the start">Again</button></div></div>
        <div class="sc-preview"><iframe id="sc-frame" title="Screen preview" allow="autoplay"></iframe></div>
        <div class="hint" style="margin-top:6px">The saved screen, without sound. Save to see a change.</div>
      </div>
      <div class="block"><div class="block-head"><span class="lbl">How it works</span></div>
        <div class="hint" style="line-height:1.5">A screen is a page for a TV: a video looping behind, slides that come and go over it, and one channel playing. Open its address full-screen on the TV's browser, or download it as a folder that needs no internet.</div>
        <div class="hint" style="line-height:1.5;margin-top:8px"><b>Scenes</b> change by themselves: give a scene dates and it takes over on those days. The first scene that fits today wins; a scene with no dates is what shows the rest of the year.</div>
        <div class="hint" style="line-height:1.5;margin-top:8px"><b>PowerPoint:</b> File, Export, Change File Type, PNG or JPEG, All Slides. Upload those pictures into a folder here and add a "Folder of pictures" slide.</div>
        <div class="hint" style="line-height:1.5;margin-top:8px"><b>Music:</b> a screen plays the songs its channel already has. It only asks for new ones to reach its minimum, unless you tell it to keep the channel cooking.</div>
      </div>
    </div>`;

  // ------------------------------------------------------------------ the list
  async function loadList(keep) {
    try { S.info = await api(""); } catch (e) { $("#sc-main").innerHTML = `<div class="block"><div class="hint">${esc(e.message)}</div></div>`; return; }
    $("#sc-list").innerHTML = S.info.screens.map((s) => `<div class="sc-item ${s.name === S.cur ? "on" : ""}" data-open="${esc(s.name)}"><div class="grow"><b>${esc(s.title)}</b><small>${esc(s.error || [s.status.station || "no channel", s.scenes + (s.scenes === 1 ? " scene" : " scenes"), s.slides + " slides", mb(s.media_bytes)].join(" · "))}</small></div><a class="mini ghost" href="${esc(s.url || "#")}" target="_blank" rel="noopener" title="Open the screen itself in a new tab">Open</a></div>`).join("") || `<div class="hint">No screens yet. Name one below.</div>`;
    $$("#sc-list [data-open]").forEach((d) => d.addEventListener("click", (e) => { if (e.target.closest("a")) return; open(d.dataset.open); }));
    if (!keep) { const first = S.cur && S.info.screens.some((s) => s.name === S.cur) ? S.cur : (S.info.screens[0] || {}).name; if (first) open(first); else $("#sc-main").innerHTML = `<div class="block"><div class="hint">Make your first screen with the box on the right.</div></div>`; }
  }
  async function open(name) {
    if (S.dirty && S.cur && name !== S.cur && !confirm("Leave without saving the changes to this screen?")) return;
    try {
      const r = await api("/" + name);
      Object.assign(S, { cur: name, cfg: r.config, media: r.media, status: r.status, missing: r.missing, dirty: false, scene: 0 });
      S.pub = null; clearInterval(S.pubTimer);
      render(); preview(); loadPub();
      $$("#sc-list .sc-item").forEach((d) => d.classList.toggle("on", d.dataset.open === name));
    } catch (e) { toast(e.message, true); }
  }
  function preview() {
    const sc = S.cfg && S.cfg.scenes[S.scene];
    $("#sc-frame").src = S.cur ? `/screen/${S.cur}/?preview=1${sc ? "&scene=" + encodeURIComponent(sc.name) : ""}&t=${Date.now()}` : "about:blank";
  }
  $("#sc-reload").addEventListener("click", preview);
  $("#sc-add").addEventListener("click", async () => {
    const name = $("#sc-new").value.trim().toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
    if (!name) { toast("Give it a short name first", true); return; }
    if (S.info && S.info.screens.some((s) => s.name === name)) { open(name); return; }
    try {
      await api("/" + name, { method: "POST", body: { config: { title: $("#sc-new").value.trim(), theme: "clean", scenes: [{ name: "all year", videos: S.info && S.info.pack[0] ? ["pack:" + S.info.pack[0]] : [], slides: [{ type: "text", seconds: 12, title: "Welcome", lines: ["Change these words in the Screens tab."] }] }] } } });
      $("#sc-new").value = ""; S.cur = name; S.dirty = false; await loadList(); toast("Screen made");
    } catch (e) { toast(e.message, true); }
  });

  // ------------------------------------------------------------------ the editor
  const videoChoices = () => [...S.media.filter((m) => m.kind === "video").map((m) => [m.file, m.file]), ...((S.info && S.info.pack) || []).map((v) => ["pack:" + v, v.replace(/\.[a-z0-9]+$/i, "").replace(/[-_]/g, " ") + " (built in)"])];
  const pictures = () => S.media.filter((m) => m.kind === "image");
  const folders = () => [...new Set(pictures().map((m) => m.folder).filter(Boolean))];
  const opt = (v, label, cur) => `<option value="${esc(v)}"${v === cur ? " selected" : ""}>${esc(label)}</option>`;

  function slideHtml(s, si, i, n) {
    const k = `scenes.${si}.slides.${i}`;
    let body = "";
    if (s.type === "text" || s.type === "qr") {
      body = `<label>Title<input data-k="${k}.title" maxlength="200" value="${esc(s.title)}"></label>
        <label>Lines <small>one a row; wrap a row in *stars* to make it the highlight</small><textarea data-k="${k}.lines" data-t="lines" rows="3">${esc((s.lines || []).join("\n"))}</textarea></label>`;
      if (s.type === "qr") body += `<label>Link <small>shown as a QR code to scan; on a web page it can be clicked too</small><input data-k="${k}.url" maxlength="400" placeholder="https://…" value="${esc(s.url)}"></label>
        <label>Under the code<input data-k="${k}.caption" maxlength="120" placeholder="Scan or tap to donate" value="${esc(s.caption)}"></label>`;
    } else if (s.type === "image") {
      const pics = pictures();
      body = `<label>Picture<select data-k="${k}.file">${pics.length ? "" : `<option value="">Upload a picture first</option>`}${pics.map((m) => opt(m.file, m.file, s.file)).join("")}${s.file && !pics.some((m) => m.file === s.file) ? opt(s.file, s.file + " (missing)", s.file) : ""}</select></label>
        <label>Caption<input data-k="${k}.caption" maxlength="200" value="${esc(s.caption)}"></label>`;
    } else {
      const fs = folders();
      body = `<label>Folder <small>every picture in it, in name order, one after another</small><select data-k="${k}.folder">${fs.length ? "" : `<option value="">Upload pictures into a folder first</option>`}${fs.map((f) => opt(f, `${f} (${pictures().filter((m) => m.folder === f).length} pictures)`, s.folder)).join("")}${s.folder && !fs.includes(s.folder) ? opt(s.folder, s.folder + " (missing)", s.folder) : ""}</select></label>`;
    }
    if (s.type === "image" || s.type === "folder") body += `<label>Fit<select data-k="${k}.fit">${opt("contain", "Whole picture", s.fit)}${opt("cover", "Fill the screen (crops)", s.fit)}</select></label>`;
    return `<div class="sc-slide"><div class="sc-slide-head"><span class="tag">${i + 1}</span><b>${esc(KIND[s.type])}</b>
        <label class="sc-inline">${s.type === "folder" ? "Seconds each" : "Seconds"}<input type="number" min="2" max="3600" data-k="${k}.seconds" data-t="num" value="${esc(s.seconds)}"></label>
        <span class="grow"></span>
        <button class="mini ghost" data-act="slide-up" data-si="${si}" data-i="${i}" ${i ? "" : "disabled"} title="Earlier">▲</button><button class="mini ghost" data-act="slide-down" data-si="${si}" data-i="${i}" ${i < n - 1 ? "" : "disabled"} title="Later">▼</button><button class="mini ghost danger" data-act="slide-del" data-si="${si}" data-i="${i}">Remove</button></div>
      <div class="sc-fields">${body}</div></div>`;
  }

  function sceneHtml(sc, si, n) {
    const k = `scenes.${si}`;
    const vids = videoChoices();
    return `<div class="block sc-scene ${si === S.scene ? "" : "shut"}" data-scene="${si}">
      <div class="block-head"><span class="lbl sc-scene-name" data-act="scene-open" data-si="${si}">${esc(sc.name)}</span><span class="hint">${esc(whenText(sc))} · ${sc.slides.length} slides · ${sc.videos.length} video${sc.videos.length === 1 ? "" : "s"}</span>
        <div class="tools"><button class="mini ghost" data-act="scene-up" data-si="${si}" ${si ? "" : "disabled"} title="Checked earlier (the first scene that fits today wins)">▲</button><button class="mini ghost" data-act="scene-down" data-si="${si}" ${si < n - 1 ? "" : "disabled"}>▼</button><button class="mini ghost" data-act="scene-copy" data-si="${si}">Copy</button><button class="mini ghost danger" data-act="scene-del" data-si="${si}" ${n > 1 ? "" : "disabled"}>Remove</button></div></div>
      <div class="sc-scene-body">
        <div class="grid2">
          <label>Scene name<input data-k="${k}.name" maxlength="60" value="${esc(sc.name)}"></label>
          <label>Hours <small>optional, like 11:00-14:00</small><input data-k="${k}.hours" maxlength="11" placeholder="all day" value="${esc(sc.hours)}"></label>
          <label>From <small>month-day like 12-01 (every year), or 2027-03-14</small><input data-k="${k}.from" maxlength="10" placeholder="no start" value="${esc(sc.from)}"></label>
          <label>To<input data-k="${k}.to" maxlength="10" placeholder="no end" value="${esc(sc.to)}"></label>
        </div>
        <div class="sc-chips"><span class="sc-chip-lbl">Days</span>${DAYS.map((d) => `<button class="chip-btn ${sc.days.includes(d) ? "on" : ""}" data-act="day" data-si="${si}" data-v="${d}">${d}</button>`).join("")}<span class="hint">${sc.days.length ? "" : "every day"}</span></div>
        <div class="sc-sub">Background videos</div>
        <div class="sc-vids">${vids.map(([v, label]) => `<label class="check"><input type="checkbox" data-act-change="video" data-si="${si}" data-v="${esc(v)}" ${sc.videos.includes(v) ? "checked" : ""}> ${esc(label)}</label>`).join("") || `<div class="hint">No videos yet: upload one under Videos and pictures.</div>`}</div>
        <div class="grid2" style="margin-top:8px">
          <label>With more than one video<select data-k="${k}.video_order">${opt("in_order", "Take turns in order", sc.video_order)}${opt("random", "Pick at random", sc.video_order)}</select></label>
          <label>Minutes on each video <small>0 = stay on the first</small><input type="number" min="0" max="1440" data-k="${k}.video_minutes" data-t="num" value="${esc(sc.video_minutes)}"></label>
        </div>
        <div class="sc-chips"><span class="sc-chip-lbl">Effects</span>${((S.info && S.info.effects) || []).map((f) => `<button class="chip-btn ${sc.effects.includes(f) ? "on" : ""}" data-act="fx" data-si="${si}" data-v="${f}">${esc(FX_NAMES[f] || f)}</button>`).join("")}<select class="sc-fxwhen" data-k="${k}.effects_when" title="When the effects show">${opt("slides", "only while a slide is up", sc.effects_when)}${opt("always", "all the time", sc.effects_when)}</select></div>
        <div class="sc-sub">Slides</div>
        <div class="sc-slides">${sc.slides.map((s, i) => slideHtml(s, si, i, sc.slides.length)).join("") || `<div class="hint">No slides: the video plays by itself.</div>`}</div>
        <div class="sc-row" style="margin-top:8px"><span class="hint">Add a slide:</span>${Object.entries(KIND).map(([t, label]) => `<button class="mini" data-act="slide-add" data-si="${si}" data-v="${t}">${esc(label)}</button>`).join("")}</div>
      </div></div>`;
  }
  function whenText(sc) {
    const bits = [];
    if (sc.from || sc.to) bits.push(`${sc.from || "start"} to ${sc.to || "end"}`);
    if (sc.days.length) bits.push(sc.days.join(" "));
    if (sc.hours) bits.push(sc.hours);
    return bits.join(", ") || "whenever no other scene fits";
  }

  function render() {
    const c = S.cfg, info = S.info || { themes: [], stations: [], effects: [], pack: [] };
    if (!c) return;
    const st = S.status || {};
    const km = c.keep_mode || (c.keep_generating ? "always" : "off"), keepLeft = km === "until" && c.keep_until * 1000 > Date.now();
    const chan = info.stations.find((x) => x.id === c.station), chan2 = c.station2 && c.station2 !== c.station ? info.stations.find((x) => x.id === c.station2) : null;
    const chanOpts = (cur, none) => opt("", none, cur) + info.stations.map((x) => opt(x.id, `${x.name}${x.real_name ? ` (${x.real_name})` : ""} · ${x.ready} songs${x.explicit ? " · explicit" : ""}${x.instrumental ? " · no words" : ""}`, cur)).join("");
    $("#sc-main").innerHTML = `
      <div class="block"><div class="block-head"><span class="lbl">${esc(c.title || S.cur)}</span><span class="hint">/screen/${esc(S.cur)}/</span>
          <div class="tools"><a class="mini ghost" href="/screen/${esc(S.cur)}/" target="_blank" rel="noopener">Open on this device</a><button class="mini ghost danger" data-act="delete">Delete</button><button class="go sc-save" data-act="save">Save</button></div></div>
        <div class="grid2">
          <label>Title<input data-k="title" maxlength="120" value="${esc(c.title)}"></label>
          <label>Look<select data-k="theme">${info.themes.map((t) => opt(t, t === "clean" ? "Clean" : t[0].toUpperCase() + t.slice(1), c.theme)).join("")}</select></label>
          <label>Slides come<select data-k="slide_order">${opt("in_order", "In order", c.slide_order)}${opt("random", "At random", c.slide_order)}</select></label>
          <label>Seconds of video alone between slides<input type="number" min="0" max="3600" data-k="gap_seconds" data-t="num" value="${esc(c.gap_seconds)}"></label>
        </div>
        ${S.missing.length ? `<div class="sc-warn">Not found, so left out: ${esc(S.missing.join(", "))}</div>` : ""}
      </div>
      <div class="block"><div class="block-head"><span class="lbl">Music</span><span class="hint">${chan ? `${chan.ready} songs ready on ${esc(chan.name)}` : ""}${chan2 ? `, ${chan2.ready} on ${esc(chan2.name)}` : ""}</span></div>
        <div class="grid2">
          <label>Channel<select data-k="station">${chanOpts(c.station, "No music")}</select></label>
          <label>Second channel <small>optional: the two take turns, song by song; nothing on screen says which is playing</small><select data-k="station2">${chanOpts(c.station2, "None")}</select></label>
          <label>Volume<input type="range" min="0" max="1" step="0.05" data-k="volume" data-t="num" value="${esc(c.volume)}"></label>
          <label>Songs this screen wants at least <small>per channel: a thin channel is filled up to this, then left alone</small><input type="number" min="0" max="200" data-k="min_songs" data-t="num" value="${esc(c.min_songs)}"></label>
          <label>New songs for this screen<select data-k="keep_mode">${opt("off", "No: only fill up to the number above", km)}${opt("always", "Yes, while this screen is open on a TV", km)}${opt("hours", "Every day between two times", km)}${opt("until", "For the next few hours, then stop", km)}</select></label>
          ${km === "hours" ? `<label>Between <small>like 22:00-06:00; a TV does not have to be on</small><input data-k="keep_hours" maxlength="11" placeholder="22:00-06:00" value="${esc(c.keep_hours || "")}"></label>`
            : km === "until" ? `<label>Hours from now <small>${keepLeft ? "running until " + new Date(c.keep_until * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) + "; type a number to start again" : "counted from when you press Save; a TV does not have to be on"}</small><input type="number" min="0.5" max="24" step="0.5" data-k="keep_for_hours" data-t="num" placeholder="${keepLeft ? "" : "2"}" value="${esc(c.keep_for_hours ?? "")}"></label>`
            : `<div></div>`}
          <div class="sc-checks">
            <label class="check"><input type="checkbox" data-k="show_song" data-t="bool" ${c.show_song ? "checked" : ""}> Show each song's title in the corner</label>
            <label class="check"><input type="checkbox" data-k="in_step" data-t="bool" ${c.in_step !== false ? "checked" : ""}> Like a radio: everyone hears the same song at the same moment, and a new visitor joins part-way through. Untick for each TV to shuffle on its own.</label>
          </div>
        </div>
        <div class="hint" style="margin-top:6px">${{
          off: "The screen plays the songs its channels already have and makes nothing new once each has its minimum.",
          always: "While this screen is open on a TV it counts as a listener, so the radio keeps its channels stocked with fresh songs.",
          hours: "Between those times a new song is made for each channel, one after another (about 12 an hour in all), whether or not a TV is on." + (st.keeping ? " Running now." : ""),
          until: (keepLeft ? "Running now: a" : "A") + " new song is made for each channel, one after another (about 12 an hour in all), whether or not a TV is on. It stops by itself.",
        }[km]}</div>
        ${st.note ? `<div class="sc-warn">${esc(st.note)}</div>` : ""}
        ${c.station ? `<div class="hint" style="margin-top:6px">Radio address, for a radio app on your network: <b style="user-select:all">${esc(location.origin)}/screen/${esc(S.cur)}/radio.mp3</b> (the same song at the same moment as the screen).</div>` : ""}
      </div>
      <div class="block"><div class="block-head"><span class="lbl">Videos and pictures</span><span class="hint">${S.media.length} files · ${mb(S.media.reduce((a, m) => a + m.size, 0))}</span>
          <div class="tools"><input id="sc-folder" maxlength="60" placeholder="into folder (optional)" title="Pictures of one menu or one PowerPoint go in one folder"><label class="filebtn mini">Upload<input type="file" id="sc-files" multiple accept="video/mp4,video/webm,.mp4,.webm,.m4v,.mov,image/*"></label></div></div>
        <div id="sc-up"></div>
        <div class="sc-media">${S.media.map((m) => `<div class="sc-file"><span class="tag ${m.kind === "video" ? "st" : ""}">${m.kind}</span><span class="t" title="${esc(m.file)}">${esc(m.file)}</span><span class="d">${mb(m.size)}</span><button class="x" data-act="media-del" data-v="${esc(m.file)}" title="Delete this file">×</button></div>`).join("") || `<div class="hint">Nothing uploaded. Videos: mp4 or webm. Pictures: png, jpg, webp, gif.</div>`}</div>
      </div>
      ${c.scenes.map((sc, si) => sceneHtml(sc, si, c.scenes.length)).join("")}
      <div class="sc-row"><button class="mini" data-act="scene-add">Add a scene</button><span class="hint">Scenes are checked top to bottom.</span></div>
      <div class="block"><div class="block-head"><span class="lbl">Take it with you</span></div>
        <div class="sc-row"><label class="sc-inline">Songs to pack<input type="number" id="sc-songs" min="0" max="500" value="30"></label><a class="mini" id="sc-zip" href="#">Download as a folder</a></div>
        <div class="hint" style="margin-top:6px;line-height:1.5">A zip of the saved screen: the page, its videos and pictures, and that many finished songs (hearted first, then newest). Unzip it on the TV's computer and run "Start screen": no internet needed. The same folder can be copied to a web host; visitors there never reach this computer.</div>
      </div>
      <div class="block" id="sc-pub">${pubHtml()}</div>`;
    markDirty(S.dirty);
  }

  // ------------------------------------------------------------------ put it on a website
  const ago = (t) => { const m = Math.round((Date.now() / 1000 - t) / 60); return m < 1 ? "just now" : m < 90 ? m + " min ago" : m < 2880 ? Math.round(m / 60) + " hours ago" : Math.round(m / 1440) + " days ago"; };
  function pubStateHtml() {
    const p = S.pub; if (!p) return "";
    if (p.running) return `<span class="sc-pub-run">Publishing: ${esc(p.running.step)}…</span>`;
    const st = p.state || {};
    if (!st.at) return "Not published yet.";
    const link = p.settings.url ? ` <a href="${esc(p.settings.url)}" target="_blank" rel="noopener">${esc(p.settings.url)}</a>` : "";
    return st.ok ? `<span class="sc-pub-ok">${esc(st.message)}</span> ${ago(st.at)}, in ${esc(st.seconds)} s.${link}`
      : `<span class="sc-pub-bad">${esc(st.message)}</span> (${ago(st.at)}${st.last_ok ? ", last good copy " + ago(st.last_ok) : ""})`;
  }
  function pubHtml() {
    const p = S.pub;
    if (!p) return `<div class="block-head"><span class="lbl">Put it on a website</span></div><div class="hint">Loading…</div>`;
    const s = p.settings, ssh = s.method === "ssh";
    return `<div class="block-head"><span class="lbl">Put it on a website</span><span class="hint">${s.host ? esc(s.host) + ":" + esc(s.path) : "not set up"}</span>
        <div class="tools"><button class="mini ghost" data-act="pub-save">Save</button><button class="mini ghost" data-act="pub-test">Test</button><button class="mini" data-act="pub-go" ${p.running ? "disabled" : ""}>Publish now</button></div></div>
      <div class="hint" style="line-height:1.5;margin-bottom:8px">Copies this screen (the same plain files as the download) into its own folder on your web server, so people can open it at your site's address. It works with any site, WordPress or not: the folder just sits beside the rest. It must be a new or empty folder; one that holds other files is refused, so your site is never touched.</div>
      <div class="grid2">
        <label>How to get in<select data-p="method">${opt("ssh", "SSH with this computer's key (no password kept)", s.method)}${opt("ftp", "FTP with a password", s.method)}</select></label>
        <label>Server<input data-p="host" maxlength="253" placeholder="example.org or 192.168.1.20" value="${esc(s.host)}"></label>
        <label>Account on the server<input data-p="user" maxlength="64" placeholder="${ssh ? "www-data, deploy, root…" : "your FTP user name"}" value="${esc(s.user)}" autocomplete="off"></label>
        <label>Port<input type="number" min="1" max="65535" data-p="port" data-t="num" value="${esc(s.port)}"></label>
        <label style="grid-column:1/-1">Folder on the server <small>${ssh ? "the full path, like /var/www/html/screen" : "as the FTP account sees it, like /public_html/screen"}</small><input data-p="path" maxlength="300" placeholder="${ssh ? "/var/www/html/screen" : "/public_html/screen"}" value="${esc(s.path)}"></label>
        ${ssh ? "" : `<label>Password <small>${s.has_password ? "saved; leave empty to keep it" : "kept on this computer only, never in the copy"}</small><input type="password" data-p="password" maxlength="200" autocomplete="new-password" placeholder="${s.has_password ? "••••••••" : ""}"></label>
        <div class="sc-checks"><label class="check"><input type="checkbox" data-p="tls" data-t="bool" ${s.tls ? "checked" : ""}> Encrypted (FTPS). Untick only if the host offers nothing else: plain FTP sends the password in the open.</label></div>`}
        <label>Songs to send<input type="number" min="0" max="500" data-p="songs" data-t="num" value="${esc(s.songs)}"></label>
        <label>Refresh by itself<select data-p="every">${opt("off", "No, only when I press Publish", s.every)}${opt("hour", "Every hour", s.every)}${opt("day", "Every day", s.every)}${opt("week", "Every week", s.every)}</select></label>
        <label style="grid-column:1/-1">Its address on your site <small>for the link here, and needed for a preview picture</small><input data-p="url" maxlength="300" placeholder="https://example.org/screen/" value="${esc(s.url)}"></label>
      </div>
      <div class="sc-sub">Link preview <small style="text-transform:none;letter-spacing:0">what Facebook, a text message and the like show when someone shares the address</small></div>
      <div class="grid2">
        <label>Title <small>empty = the screen's title</small><input data-p="share_title" maxlength="120" value="${esc(s.share_title || "")}"></label>
        <label>Picture <small>one of this screen's pictures; about 1200 by 630 looks best</small><select data-p="share_image">${opt("", "None", s.share_image || "")}${S.media.filter((m) => m.kind === "image").map((m) => opt(m.file, m.file, s.share_image)).join("")}${s.share_image && !S.media.some((m) => m.file === s.share_image) ? opt(s.share_image, s.share_image + " (missing)", s.share_image) : ""}</select></label>
        <label style="grid-column:1/-1">Words under the title<input data-p="share_text" maxlength="300" value="${esc(s.share_text || "")}"></label>
      </div>
      <div class="hint" style="line-height:1.5;margin-top:6px">A radio address on your site, for radio apps anywhere: a web server of your own can make the stream itself from the published files, with the small program <b>tools/screen_radio.py</b>, so it plays even when this computer is off. SCREENS.md has the steps. Hosting that only takes files (FTP) cannot do it.</div>
      ${ssh ? (p.key.ssh ? `<div class="sc-sub">This computer's key</div>
        <div class="sc-row"><textarea id="sc-pubkey" readonly rows="2" spellcheck="false">${esc(p.key.public)}</textarea><button class="mini ghost" data-act="pub-copy">Copy</button></div>
        <div class="hint" style="line-height:1.5;margin-top:4px">Do this once: on the web server, add that one line to the file <b>~/.ssh/authorized_keys</b> of the account above. After that this computer can copy files there without a password. The account only needs to be able to write to the folder.</div>`
        : `<div class="sc-warn">This computer has no ssh program. Use FTP, or install OpenSSH and reload.</div>`) : ""}
      <div class="hint" id="sc-pubstate" style="margin-top:10px">${pubStateHtml()}</div>`;
  }
  function pubPaint(whole) {
    const box = $("#sc-pub"); if (!box) return;
    if (whole) box.innerHTML = pubHtml(); else { const el = $("#sc-pubstate"); if (el) el.innerHTML = pubStateHtml(); const b = $('[data-act="pub-go"]'); if (b) b.disabled = !!(S.pub && S.pub.running); }
  }
  async function loadPub(whole = true) {
    if (!S.cur) return;
    const name = S.cur;
    try { const r = await api(`/${name}/publish`); if (name !== S.cur) return; const mine = S.pub && !whole ? S.pub.settings : null; S.pub = r; if (mine) S.pub.settings = mine; pubPaint(whole); }
    catch (e) { const box = $("#sc-pub"); if (box && whole) box.innerHTML = `<div class="hint">${esc(e.message)}</div>`; }
    clearInterval(S.pubTimer);
    if (S.pub && S.pub.running) S.pubTimer = setInterval(() => loadPub(false), 2000);
  }
  async function pubSave(quiet) {
    const r = await api(`/${S.cur}/publish/settings`, { method: "POST", body: { settings: S.pub.settings } });
    S.pub = r; pubPaint(true); if (!quiet) toast("Saved");
  }
  function markDirty(d) { S.dirty = d; const b = $(".sc-save"); if (b) { b.classList.toggle("dirty", d); b.textContent = d ? "Save changes" : "Save"; } }
  function setPath(path, value) {
    const keys = path.split("."); let o = S.cfg;
    for (const k of keys.slice(0, -1)) o = o[k];
    o[keys[keys.length - 1]] = value;
  }

  // typing into a field changes the settings in memory; nothing is saved until Save
  root.addEventListener("input", (e) => {
    const t = e.target, pk = t.dataset && t.dataset.p;
    if (pk && S.pub) { S.pub.settings[pk] = t.dataset.t === "num" ? Number(t.value) : t.dataset.t === "bool" ? t.checked : t.value; return; }
    const k = t.dataset && t.dataset.k;
    if (!k || !S.cfg) return;
    setPath(k, t.dataset.t === "num" ? Number(t.value) : t.dataset.t === "bool" ? t.checked : t.dataset.t === "lines" ? t.value.split("\n").map((x) => x.trim()).filter(Boolean) : t.value);
    markDirty(true);
  });
  root.addEventListener("change", async (e) => {
    const t = e.target;
    if (t.dataset && t.dataset.actChange === "video") {
      const sc = S.cfg.scenes[+t.dataset.si], v = t.dataset.v;
      sc.videos = t.checked ? [...sc.videos.filter((x) => x !== v), v] : sc.videos.filter((x) => x !== v);
      markDirty(true);
    } else if (t.dataset && t.dataset.p === "method" && S.pub) { S.pub.settings.port = t.value === "ftp" ? 21 : 22; pubPaint(true); }
    else if (t.id === "sc-files" && t.files.length) upload([...t.files]);
    else if (t.dataset && t.dataset.k && (t.tagName === "SELECT" || t.type === "checkbox")) { if (t.dataset.k === "keep_mode" && t.value === "until" && !(S.cfg.keep_until * 1000 > Date.now()) && !S.cfg.keep_for_hours) S.cfg.keep_for_hours = 2;
      if (["theme", "station", "station2", "keep_mode"].includes(t.dataset.k)) render(); }
  });
  const move = (a, i, d) => { const j = i + d; if (j < 0 || j >= a.length) return; [a[i], a[j]] = [a[j], a[i]]; };
  root.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-act]");
    if (!b || !S.cfg) return;
    const act = b.dataset.act, si = +b.dataset.si, i = +b.dataset.i, v = b.dataset.v, c = S.cfg;
    if (act === "save") return saveNow();
    if (act.startsWith("pub-")) {
      if (!S.pub) return;
      try {
        if (act === "pub-copy") { const ta = $("#sc-pubkey"); ta.select(); try { await navigator.clipboard.writeText(ta.value); } catch { document.execCommand("copy"); } toast("Key copied"); }
        else if (act === "pub-save") await pubSave();
        else if (act === "pub-test") { await pubSave(true); const tb = $('[data-act="pub-test"]'); tb.disabled = true; tb.textContent = "Testing…"; const r = await api(`/${S.cur}/publish/test`, { method: "POST" }); pubPaint(true); toast(r.message, !r.ok); }
        else if (act === "pub-go") {
          const ps = S.pub.settings;
          if (!ps.host || !ps.user || !ps.path) {      // said in the box, where it stays, not only in a passing message
            const msg = "This screen has no website set up yet: fill in Server, Account and Folder above first. Nothing was published.";
            $("#sc-pubstate").innerHTML = `<span class="sc-pub-bad">${esc(msg)}</span>`; toast(msg, true); return;
          }
          if (S.dirty) { await saveNow(); if (S.dirty) return; }      // Publish means "what I see": unsaved changes are saved first
          await pubSave(true);
          const r = await api(`/${S.cur}/publish/go`, { method: "POST" });
          if (r.started === false) toast(r.message, true);
          await loadPub(false);
        }
      } catch (err) { pubPaint(true); toast(err.message, true); }
      return;
    }
    if (act === "delete") {
      if (!confirm(`Delete the screen "${c.title || S.cur}"? Its folder is moved to screens/_trash, not destroyed.`)) return;
      try { await api("/" + S.cur, { method: "DELETE" }); toast("Screen removed"); S.cur = null; S.cfg = null; S.dirty = false; $("#sc-frame").src = "about:blank"; loadList(); } catch (err) { toast(err.message, true); }
      return;
    }
    if (act === "media-del") {
      if (!confirm(`Delete ${v}?`)) return;
      try { S.media = (await api(`/${S.cur}/media/${v.split("/").map(encodeURIComponent).join("/")}`, { method: "DELETE" })).media; render(); } catch (err) { toast(err.message, true); }
      return;
    }
    if (act === "scene-open") { S.scene = S.scene === si ? -1 : si; render(); if (S.scene >= 0) preview(); return; }
    if (act === "scene-add") { c.scenes.push({ name: "scene " + (c.scenes.length + 1), from: "", to: "", days: [], hours: "", videos: [], video_order: "in_order", video_minutes: 10, effects: [], effects_when: "slides", slides: [] }); S.scene = c.scenes.length - 1; }
    else if (act === "scene-copy") { const d = JSON.parse(JSON.stringify(c.scenes[si])); d.name += " copy"; c.scenes.splice(si + 1, 0, d); S.scene = si + 1; }
    else if (act === "scene-del") { if (!confirm(`Remove the scene "${c.scenes[si].name}"?`)) return; c.scenes.splice(si, 1); S.scene = Math.min(S.scene, c.scenes.length - 1); }
    else if (act === "scene-up") { move(c.scenes, si, -1); S.scene = si - 1; }
    else if (act === "scene-down") { move(c.scenes, si, 1); S.scene = si + 1; }
    else if (act === "day") { const d = c.scenes[si].days; c.scenes[si].days = d.includes(v) ? d.filter((x) => x !== v) : DAYS.filter((x) => d.includes(x) || x === v); }
    else if (act === "fx") { const f = c.scenes[si].effects; c.scenes[si].effects = f.includes(v) ? f.filter((x) => x !== v) : [...f, v]; }
    else if (act === "slide-add") c.scenes[si].slides.push(v === "text" ? { type: "text", seconds: 12, title: "", lines: [] } : v === "qr" ? { type: "qr", seconds: 18, title: "", lines: [], url: "", caption: "Scan or tap" } : v === "image" ? { type: "image", seconds: 12, file: (pictures()[0] || {}).file || "", fit: "contain", caption: "" } : { type: "folder", seconds: 10, folder: folders()[0] || "", fit: "contain" });
    else if (act === "slide-del") c.scenes[si].slides.splice(i, 1);
    else if (act === "slide-up") move(c.scenes[si].slides, i, -1);
    else if (act === "slide-down") move(c.scenes[si].slides, i, 1);
    else return;
    markDirty(true); render();
  });
  root.addEventListener("click", (e) => {
    const a = e.target.closest("#sc-zip");
    if (!a) return;
    if (S.dirty) { e.preventDefault(); toast("Save first: the download is the saved screen", true); return; }
    a.href = `/api/screens/${S.cur}/bundle.zip?songs=${Math.max(0, Math.min(500, +$("#sc-songs").value || 0))}`;
    toast("Packing the folder… the download starts when it is ready");
  });

  async function saveNow() {
    try {
      try { S.cfg.keep_tz = Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch { /* the server's own clock is used */ }
      const r = await api("/" + S.cur, { method: "POST", body: { config: S.cfg } });
      Object.assign(S, { cfg: r.config, status: r.status, missing: r.missing });
      markDirty(false); render(); preview(); loadList(true); toast("Saved");
    } catch (e) { toast(e.message, true); }
  }
  function upload(files) {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f, f.name));
    fd.append("folder", ($("#sc-folder").value || "").trim());
    const box = $("#sc-up"), x = new XMLHttpRequest();
    box.innerHTML = `<div class="sc-bar"><i></i></div><div class="hint">Uploading ${files.length} file${files.length === 1 ? "" : "s"}…</div>`;
    x.open("POST", `/api/screens/${S.cur}/media`);
    x.upload.onprogress = (e) => { if (e.lengthComputable) $("i", box).style.width = Math.round(e.loaded / e.total * 100) + "%"; };
    x.onload = () => {
      box.innerHTML = "";
      let j = {}; try { j = JSON.parse(x.responseText); } catch {}
      if (x.status >= 300) { toast(j.detail || "Upload failed", true); return; }
      S.media = j.media || S.media; render();
      toast(`${(j.added || []).length} added` + ((j.skipped || []).length ? `, ${j.skipped.length} skipped (not a video or picture): ${j.skipped.join(", ")}` : ""), !!(j.skipped || []).length);
    };
    x.onerror = () => { box.innerHTML = ""; toast("Upload failed: the connection dropped", true); };
    x.send(fd);
  }

  window.addEventListener("beforeunload", (e) => { if (S.dirty) { e.preventDefault(); e.returnValue = ""; } });
  const nav = document.querySelector('.nav[data-mode="screens"]');
  if (nav) nav.addEventListener("click", () => { if (!S.info) loadList(); });
  if (root.classList.contains("on")) loadList();
  else setTimeout(() => { if (root.classList.contains("on") && !S.info) loadList(); }, 600);   // app.js restores the last tab a moment after load
})();
