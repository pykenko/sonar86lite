// The pages (Songs, Playlists, History, Save from YouTube) and everything you can click.
import { get, post, upload } from "./api.js";
import { Player, shuffled } from "./player.js";
import {
  $, artwork, closeMenu, confirmDialog, count, formatTime, html, icon, iconButton, message, openDialog, openMenu, toast,
} from "./ui.js";

const EXTENSIONS = ["m4a", "mp3", "aac", "wav", "aif", "aiff", "flac", "caf"];
const isMac = /Mac|iPhone|iPad/.test(navigator.platform);

const player = new Player();
let library = { tracks: [], playlists: [], settings: {}, folder: "", fileManager: "Folder", missing: {} };
let byFile = new Map();
let listens = [];
let jobs = [];

// What the page shows right now
let shown = [];                 // its songs, in order: what plays when you play one
let selection = new Set();      // file names
let anchor = null;              // where a Shift-selection starts
let search = "";
let historyTab = "recent";
let period = "0";
let skipped = "";

const find = (file) => byFile.get(file);
const route = () => {
  const [page, id] = location.hash.slice(1).split("/");
  return { page: page || "songs", id };
};
const playlist = (id = route().id) => library.playlists.find((p) => p.id === id);
const songsOf = (p) => p.songs.map(find).filter(Boolean);
const selected = () => shown.filter((t) => selection.has(t.file));

/** Runs something that may fail, and shows the reason if it does. */
async function attempt(action) {
  try { return await action(); } catch (error) { toast(error.message); return undefined; }
}

// MARK: - Loading

function applyState(state, renamed) {
  library = state;
  library.tracks.sort((a, b) => a.title.localeCompare(b.title, undefined, { sensitivity: "base" }));
  byFile = new Map(library.tracks.map((t) => [t.file, t]));
  selection = new Set([...selection].filter((file) => byFile.has(file)));
  player.refresh(find, renamed);
}

async function refresh(renamed) {
  const [state, plays] = await Promise.all([get("state"), get("history")]);
  listens = plays;
  applyState(state, renamed);
  render();
}

async function changePlaylists(body) {
  const result = await post("playlists", body);
  library.playlists = result.playlists;
  render();
  return result.id;
}

// MARK: - Sidebar

function renderSidebar() {
  const { page, id } = route();
  const left = jobs.filter((j) => !isFinished(j)).length;
  const item = (name, iconName, label, badge) => html`
    <button class="item ${page === name ? "selected" : ""}" data-do="go" data-to="${name}">
      ${icon(iconName)}<span class="grow">${label}</span>${badge > 0 && html`<span class="badge">${badge}</span>`}</button>`;
  const scroll = $("#sidebar .items")?.scrollTop ?? 0;
  $("#sidebar").innerHTML = html`
    <div class="brand"><img class="logo" src="/logo.png" alt=""><span>Sonar86 Lite</span></div>
    <div class="items">
      <h2>Library</h2>
      ${item("songs", "note", "Songs")}${item("playlists", "grid", "Playlists")}
      ${item("history", "clock", "History")}${item("save", "download", "Save from YouTube", left)}
      <h2>Playlists</h2>
      ${library.playlists.map((p) => html`
        <button class="item ${page === "playlist" && p.id === id ? "selected" : ""}" data-do="go"
          data-to="playlist/${p.id}" data-playlist="${p.id}">${cover(p, 20)}<span class="clip">${p.name}</span></button>`)}
    </div>
    <div class="bottom"><button class="item" data-do="new-playlist">${icon("plus")}<span>New Playlist</span></button>
      ${iconButton("settings", "gear", "Settings")}</div>`;
  $("#sidebar .items").scrollTop = scroll;
}

/** The playlist's own picture, or a 2×2 grid of its songs' art. */
function cover(p, size) {
  const style = `--size:${size}px`;
  if (p.cover) return html`<span class="cover" style="${style}"><img src="/cover/${p.id}?v=${p.cover}" alt="" draggable="false"></span>`;
  const art = songsOf(p).filter((t) => t.art).slice(0, 4);
  if (!art.length) return html`<span class="cover" style="${style}">${icon("list")}</span>`;
  const tiles = art.length === 4 ? art : art.slice(0, 1);
  return html`<span class="cover ${tiles.length === 4 ? "mosaic" : ""}" style="${style}">${tiles.map((t) => html`
    <img src="/art/${encodeURIComponent(t.file)}?size=${size > 48 ? 400 : 96}&v=${t.version}" alt="" draggable="false">`)}</span>`;
}

// MARK: - Pages

let lastRoute = null;

function render() {
  const { page, id } = route();
  if (page === "playlist" && !playlist()) { location.replace("#playlists"); return; }
  const here = location.hash;
  const isNew = here !== lastRoute;
  if (isNew) { selection.clear(); anchor = null; search = ""; }
  lastRoute = here;

  const element = $("#page");
  const scroll = $(".scroll", element)?.scrollTop ?? 0;
  const hadFocus = document.activeElement?.matches?.("#page .list");
  shown = [];
  element.innerHTML = (pages[page] ?? pages.songs)(id);
  const area = $(".scroll", element);
  if (area && !isNew) area.scrollTop = scroll;
  if (area && isNew) area.classList.add("fade");
  if (hadFocus) $(".list", element)?.focus({ preventScroll: true });
  if (page === "save") renderJobs();
  renderSidebar();
  markSelection();
  markCurrent();
}

const toolbar = (title, subtitle, controls, start = "") => html`
  <div class="toolbar">${iconButton("sidebar", "sidebar", "Show or hide the sidebar")}${start}
    <div class="titles"><h1 class="clip">${title}</h1>${subtitle && html`<div class="dim small" id="subtitle">${subtitle}</div>`}</div>
    ${controls}</div>`;

const empty = (iconName, title, text, button) => html`
  <div class="empty">${icon(iconName)}<h2>${title}</h2><p>${text}</p>${button}</div>`;

const list = (rows, label, name = "") => html`
  <div class="scroll list ${name}" tabindex="0" role="listbox" aria-multiselectable="true" aria-label="${label}">${rows}</div>`;

const speaker = icon("volume", "speaker");
const more = iconButton("row-menu", "more", "More", "more");

const pages = {
  songs() {
    const missing = library.missing.ffmpeg;
    return html`${toolbar("Songs", count(library.tracks.length, "song"), html`
        ${iconButton("add-files", "plus", `Add songs (they are copied into ${library.folder})`)}
        ${iconButton("reload", "reload", "Reload")}
        ${iconButton("open-folder", "folder", "Open folder")}
        <label class="search">${icon("search")}<input class="field" id="search" type="search" placeholder="Search songs" value="${search}"></label>`)}
      ${missing && html`<div class="notice">${icon("warning")}<span>${missing}. Until then, artists and covers can't be shown.</span></div>`}
      ${library.tracks.length ? html`
        <div class="head"><span class="grow" style="flex:1.6">Title</span><span class="grow artist">Artist</span><span class="time">Time</span></div>
        ${list(songRows(), "Songs", "table")}` : empty("list", "No music yet",
          "Add songs from your computer, drag audio files here, or save them from YouTube.",
          html`<button class="button main" data-do="add-files">Add Songs…</button>`)}`;
  },

  playlists() {
    const add = iconButton("new-playlist", "plus", "New playlist");
    if (!library.playlists.length) {
      return html`${toolbar("Playlists", "", add)}${empty("grid", "No playlists yet",
        "Make a playlist, give it a name and a picture, and add songs from your library.",
        html`<button class="button main" data-do="new-playlist">Create Playlist</button>`)}`;
    }
    return html`${toolbar("Playlists", "", add)}<div class="scroll"><div class="cards">
      ${library.playlists.map((p) => html`
        <div class="card" data-playlist="${p.id}">
          <button class="open" data-do="go" data-to="playlist/${p.id}">${cover(p, 170)}
            <h3 class="clip">${p.name}</h3><div class="dim small">${count(songsOf(p).length, "song")}</div></button>
          ${songsOf(p).length > 0 && html`<button class="play" data-do="play-playlist" data-id="${p.id}" title="Play" aria-label="Play ${p.name}">${icon("play")}</button>`}
        </div>`)}
      <div class="card new"><button class="open" data-do="new-playlist"><span class="cover" style="--size:170px">${icon("plus")}</span>
        <h3 class="dim">New Playlist</h3></button></div></div></div>`;
  },

  playlist(id) {
    const p = playlist(id);
    shown = songsOf(p);
    const minutes = Math.floor(shown.reduce((sum, t) => sum + t.duration, 0) / 60);
    const length = minutes >= 60 ? `, ${Math.floor(minutes / 60)} hr ${minutes % 60} min` : minutes ? `, ${minutes} min` : "";
    const disabled = shown.length ? "" : "disabled";
    return html`${toolbar(p.name, "", "", html`<button class="icon" data-do="go" data-to="playlists" title="All playlists" aria-label="All playlists">${icon("back")}</button>`)}
      <div class="playlist-head">${cover(p, 150)}<div class="grow">
        <div class="label">PLAYLIST</div><h2>${p.name}</h2><div class="dim">${count(shown.length, "song")}${length}</div>
        <div class="buttons">
          <button class="button main" data-do="play-playlist" data-id="${id}" ${disabled}>${icon("play")}Play</button>
          <button class="button" data-do="shuffle-playlist" data-id="${id}" ${disabled}>${icon("shuffle")}Shuffle</button>
          <button class="button" data-do="pick-songs">${icon("plus")}Add Songs</button>
          ${iconButton("playlist-menu", "more", "More")}</div></div></div>
      ${shown.length ? list(shown.map((t, i) => html`
        <div class="row" data-file="${t.file}" role="option" draggable="true"><span class="index dim number">${i + 1}</span>${twoLines(t, 32)}${speaker}
          <span class="time dim small number">${formatTime(t.duration)}</span>${more}</div>`), p.name) : empty("list", "This playlist is empty",
          "Pick songs from your library to add them here.", html`<button class="button main" data-do="pick-songs">Add Songs…</button>`)}`;
  },

  history() {
    const tab = (name, label) => html`<button class="${historyTab === name ? "on" : ""}" aria-pressed="${historyTab === name}" data-do="history-tab" data-tab="${name}">${label}</button>`;
    const bar = toolbar("History", "", html`
      <div class="tabs">${tab("recent", "Recently Played")}${tab("most", "Most Played")}</div>
      <button class="icon" data-do="clear-history" title="Clear history" aria-label="Clear history" ${listens.length ? "" : "disabled"}>${icon("trash")}</button>`);
    if (!listens.length) {
      return html`${bar}${empty("clock", "No listening history yet", "Songs you listen to for at least 30 seconds show up here.")}`;
    }
    return html`${bar}${historyTab === "recent" ? recentlyPlayed() : mostPlayed()}`;
  },

  save() {
    if (!library.settings.acceptedCopyrightNotice) {
      return html`${toolbar("Save from YouTube")}<div class="scroll"><div class="copyright card-box">${copyrightNotice}
        <div style="text-align:right"><button class="button main" data-do="accept-notice">I understand</button></div></div></div>`;
    }
    const missing = Object.values(library.missing);
    return html`${toolbar("Save from YouTube")}
      ${missing.map((m) => html`<div class="notice">${icon("warning")}<span class="selectable">${m}</span></div>`)}
      <div class="scroll"><div class="save">
        <div class="intro">${icon("download")}<h2>Save from YouTube</h2>
          <p class="dim">Paste one or more links. They download one after another.</p>
          <div class="badge-line dim">${icon("copyright")}Only save music you have the right to download.
            <button class="link" data-do="show-notice">Learn more</button></div></div>
        <div><form id="links-form"><textarea class="field" id="links" rows="1" aria-label="Links" placeholder="https://www.youtube.com/watch?v=…"></textarea>
          <button class="button main">Add to Queue</button></form>
          <div class="badge-line orange" id="skipped"></div></div>
        <div id="jobs"></div></div></div>`;
  },
};

function songRows() {
  const words = search.trim().toLocaleLowerCase();
  shown = !words ? library.tracks : library.tracks.filter((t) =>
    t.title.toLocaleLowerCase().includes(words) || t.artist.toLocaleLowerCase().includes(words));
  if (!shown.length) return html`<div class="empty"><p>No songs match “${search}”.</p></div>`;
  return shown.map((t) => html`
    <div class="row" data-file="${t.file}" role="option"><span class="name">${artwork(t, 26)}<span class="title clip">${t.title}</span>${speaker}</span>
      <span class="artist clip dim">${t.artist}</span><span class="time dim number">${formatTime(t.duration)}</span>${more}</div>`);
}

const twoLines = (track, size, title = track.title, artist = track.artist) => html`
  ${artwork(track, size)}<span class="grow"><div class="title clip">${title}</div><div class="dim small clip">${artist}</div></span>`;

// MARK: - History

function historyRow(play, detail, rank) {
  const track = find(play.song);
  return html`<div class="row ${track ? "" : "gone"}" role="option" ${track ? html`data-file="${track.file}"` : ""}>
    ${rank && html`<span class="rank number ${rank <= 3 ? "top" : ""}">${rank}</span>`}
    ${track ? twoLines(track, 32) : twoLines(null, 32, play.title, `${play.artist} · removed from library`)}
    ${track && speaker}<span class="when dim small number">${detail}</span>${track && more}</div>`;
}

/** The songs that still exist, once each, in order: used as the play queue. */
const uniqueSongs = (plays) => [...new Set(plays.map((p) => p.song))].map(find).filter(Boolean);

function recentlyPlayed() {
  const recent = listens.slice(0, 500);   // more would only slow the page down
  shown = uniqueSongs(recent);
  const today = new Date();
  const yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
  let day = "";
  return list(recent.map((play) => {
    const date = new Date(play.date);
    const title = date.toDateString() === today.toDateString() ? "Today"
      : date.toDateString() === yesterday.toDateString() ? "Yesterday"
        : date.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
    const heading = title !== day && html`<h3 class="day">${title}</h3>`;
    day = title;
    return html`${heading}${historyRow(play, date.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" }))}`;
  }), "Recently played");
}

function mostPlayed() {
  const start = Number(period) ? new Date().setDate(new Date().getDate() - Number(period)) : 0;
  const ranking = new Map();
  for (const play of listens) {   // newest first, so the newest title is the one kept
    if (Date.parse(play.date) < start) continue;
    const item = ranking.get(play.song);
    if (item) item.count++; else ranking.set(play.song, { ...play, count: 1 });
  }
  const top = [...ranking.values()].sort((a, b) => b.count - a.count || a.title.localeCompare(b.title)).slice(0, 100);
  shown = uniqueSongs(top);
  const option = (value, label) => html`<option value="${value}" ${period === value ? "selected" : ""}>${label}</option>`;
  return html`<div class="filters"><select id="period" aria-label="Period">${option("0", "All time")}${option("30", "Last 30 days")}${option("7", "Last 7 days")}</select>
      <button class="button main" data-do="play-shown" ${shown.length ? "" : "disabled"}>${icon("play")}Play All</button></div>
    ${top.length ? list(top.map((item, i) => historyRow(item, count(item.count, "play"), i + 1)), "Most played")
      : empty("clock", "Nothing played in this period", "")}`;
}

// MARK: - Save from YouTube

const point = (ok, text) => html`<li><span class="${ok ? "green" : "red"}">${icon(ok ? "check" : "no")}</span>${text}</li>`;
const copyrightNotice = html`
  <h2>${icon("copyright")}Respect copyright</h2>
  <p>Most music on YouTube is copyrighted. Downloading it without permission can break copyright law and YouTube's Terms of Service. You are responsible for what you save.</p>
  <div><strong>Generally OK to save:</strong><ul>${point(true, "Your own uploads and recordings")}${point(true, "Videos marked Creative Commons on YouTube")}
    ${point(true, "Public domain music")}${point(true, "Music whose creator clearly allows downloading")}</ul></div>
  <div><strong>Not OK:</strong><ul>${point(false, "Official songs and music videos from artists or labels")}${point(false, "Re-uploads of copyrighted music")}
    ${point(false, "Sharing or selling anything you saved")}</ul></div>
  <p class="dim">Sonar86 Lite shows the license YouTube lists for each video it saves, but it can't verify who owns the rights.</p>`;

const isFinished = (job) => job.status === "saved" || job.status === "failed";

function renderJobs() {
  const element = $("#jobs");
  if (!element) return;
  $("#skipped").textContent = skipped;
  const left = jobs.filter((j) => !isFinished(j)).length;
  element.innerHTML = !jobs.length ? "" : html`
    <div style="display:flex;gap:8px"><strong>Queue</strong><span class="dim grow">${left > 0 && `${left} left`}</span>
      ${jobs.some(isFinished) && html`<button class="link" data-do="clear-jobs">Clear Finished</button>`}</div>
    ${jobs.map(jobRow)}`;
}

function jobRow(job) {
  const track = job.file && find(job.file);
  const free = /creative commons/i.test(job.license ?? "");
  const looks = {
    waiting: [html`<span class="dim">${icon("clock")}</span>`, html`<span class="dim small">Waiting</span>`,
      html`<button class="icon" data-do="remove-job" data-id="${job.id}" title="Remove from queue" aria-label="Remove from queue">${icon("x")}</button>`],
    downloading: [html`<span class="spinner"></span>`, html`<div style="display:flex;align-items:center;gap:8px"><progress max="1" value="${job.progress}"></progress>
      <span class="dim small number">${Math.floor(job.progress * 100)}%</span></div>`],
    processing: [html`<span class="spinner"></span>`, html`<span class="dim small">Converting &amp; tagging…</span>`],
    saved: [html`<span class="green">${icon("check")}</span>`, free
      ? html`<div class="badge-line green" title="${job.license}">${icon("check")}Creative Commons</div>`
      : html`<div class="badge-line"><span class="orange badge-line">${icon("warning")}Standard license</span><span class="dim">Only keep it if you have permission.</span></div>`,
      track && html`<button class="icon" data-do="play-job" data-file="${job.file}" title="Play" aria-label="Play">${icon("play")}</button>`],
    failed: [html`<span class="red">${icon("warning")}</span>`, html`<div class="red small selectable">${job.message}</div>`,
      html`<button class="link" data-do="retry-job" data-id="${job.id}">Retry</button>`],
  };
  const [status, detail, action] = looks[job.status];
  return html`<div class="job">${status}<div class="grow"><div class="clip">${job.file?.replace(/\.[^.]+$/, "") ?? job.title ?? job.link}</div>${detail}</div>${action}</div>`;
}

let polling = false;

/** Follows the downloads until all of them are done. */
async function followJobs() {
  if (polling) return;
  polling = true;
  try {
    for (;;) {
      const { queue } = await get("downloads");
      const saved = queue.some((j) => j.status === "saved" && !find(j.file) && !jobs.some((old) => old.id === j.id && old.status === "saved"));
      jobs = queue;
      if (saved) applyState(await get("state"));
      if (saved && route().page !== "save") render(); else { renderSidebar(); renderJobs(); }
      if (jobs.every(isFinished)) break;
      await new Promise((done) => setTimeout(done, 700));
    }
  } catch (error) {
    toast(error.message);
  } finally {
    polling = false;
  }
}

async function changeJobs(body) {
  const result = await attempt(() => post("downloads", body));
  if (!result) return null;
  jobs = result.queue;
  renderJobs();
  renderSidebar();
  followJobs();
  return result;
}

async function addLinks() {
  const text = $("#links").value.trim();
  if (!text) return;
  const result = await changeJobs({ action: "add", links: text });
  if (!result) return;
  $("#links").value = "";
  const words = result.notLinks;
  skipped = words.length ? `Skipped ${words.length === 1 ? "1 entry that isn't a link" : `${words.length} entries that aren't links`}: ${words.join(" ")}` : "";
  renderJobs();
}

// MARK: - Player bar, Now Playing, Up Next

const controls = html`<div class="controls">
  ${iconButton("shuffle", "shuffle", "Shuffle", "mode shuffle")}${iconButton("previous", "previous", "Previous", "needs-song")}
  ${iconButton("toggle", "play", "Play", "toggle needs-song")}${iconButton("next", "next", "Next", "needs-song")}
  ${iconButton("repeat", "repeat", "Repeat", "mode repeat")}</div>`;
const seekBar = html`<div class="seek"><span class="elapsed">0:00</span><input type="range" class="position needs-song" min="0" max="1" step="any" value="0" aria-label="Position"><span class="total">0:00</span></div>`;
const volumeControl = html`<div class="volume">${iconButton("mute", "volume", "Mute", "mute")}<input type="range" class="level" min="0" max="1" step="0.01" aria-label="Volume"></div>`;

function buildPlayer() {
  $("#bar").innerHTML = html`<button class="song needs-song" data-do="open-now-playing" title="Show Now Playing"></button>
    ${controls}${seekBar}${volumeControl}${iconButton("up-next", "list", "Up Next", "queue-button")}`;
  $("#now-playing").innerHTML = html`<div class="backdrop"></div>
    <header>${iconButton("close-now-playing", "down", "Close (Esc)")}<span class="label">NOW PLAYING</span></header>
    <div class="stage"><div class="big"></div><div class="details"><h2></h2><div class="artist clip"></div>${seekBar}${controls}${volumeControl}</div></div>`;
}

const all = (selector, change) => document.querySelectorAll(selector).forEach(change);
const setIcon = (button, name, label) => {
  const use = $("use", button);
  if (use.getAttribute("href") !== `#i-${name}`) use.setAttribute("href", `#i-${name}`);
  button.title = label;
  button.setAttribute("aria-label", label);
};
const fill = (slider) => slider.style.setProperty("--at", `${(slider.value / slider.max) * 100}%`);

let shownSong = null;

function updatePlayer() {
  const track = player.current;
  if (track !== shownSong) {
    shownSong = track;
    $("#bar .song").innerHTML = twoLines(track, 44, track?.title ?? "Not playing", track?.artist ?? " ");
    document.title = track ? `${track.title} · ${track.artist}` : "Sonar86 Lite";
    const view = $("#now-playing");
    $("h2", view).textContent = track?.title ?? "";
    $(".artist", view).textContent = track?.artist ?? "";
    const picture = track?.art && `/art/${encodeURIComponent(track.file)}?size=800&v=${track.version}`;
    $(".big", view).innerHTML = html`${icon("note")}${picture && html`<img class="fade" src="${picture}" alt="">`}`;
    $(".backdrop", view).classList.toggle("plain", !picture);
    $(".backdrop", view).style.backgroundImage = picture ? `url("${picture.replace("size=800", "size=96")}")` : "";
    if (!track) showNowPlaying(false);
  }
  $("#now-playing").classList.toggle("playing", player.isPlaying);
  all(".needs-song", (e) => { e.disabled = !track; });
  all(".toggle", (b) => setIcon(b, player.isPlaying ? "pause" : "play", player.isPlaying ? "Pause" : "Play"));
  all(".shuffle", (b) => { b.classList.toggle("on", player.shuffle); setIcon(b, "shuffle", `Shuffle is ${player.shuffle ? "on" : "off"}`); });
  all(".repeat", (b) => {
    b.classList.toggle("on", player.repeatMode !== "off");
    setIcon(b, player.repeatMode === "one" ? "repeat-one" : "repeat", { off: "Repeat is off", all: "Repeating all", one: "Repeating this song" }[player.repeatMode]);
  });
  all(".mute", (b) => setIcon(b, player.volume === 0 ? "muted" : player.volume < 0.5 ? "volume-low" : "volume", player.volume === 0 ? "Unmute" : "Mute"));
  all(".level", (s) => { s.value = player.volume; s.title = `Volume ${Math.round(player.volume * 100)}%`; fill(s); });
  updateTime();
  markCurrent();
  renderUpNext();
}

let scrubbing = false;   // while the seek slider is dragged

function updateTime() {
  if (scrubbing) return;
  const time = player.currentTime;
  all(".position", (s) => { s.max = Math.max(player.duration, 1); s.value = time; s.setAttribute("aria-valuetext", formatTime(time)); fill(s); });
  all(".elapsed", (e) => { e.textContent = formatTime(time); });
  all(".total", (e) => { e.textContent = formatTime(player.duration); });
}

function markCurrent() {
  all("#page .row", (row) => {
    const isCurrent = Boolean(player.current) && row.dataset.file === player.current.file;
    if (row.classList.contains("current") !== isCurrent) row.classList.toggle("current", isCurrent);
    if (isCurrent) $(".speaker use", row).setAttribute("href", player.isPlaying ? "#i-volume" : "#i-volume-low");
  });
}

function showNowPlaying(show) {
  $("#now-playing").hidden = !show;
  if (show) showUpNext(false);
}

function showUpNext(show) {
  $("#up-next").hidden = !show;
  $(".queue-button").classList.toggle("on", show);
  if (show) renderUpNext();
}

function renderUpNext() {
  const panel = $("#up-next");
  if (panel.hidden) return;
  const scroll = $(".scroll", panel)?.scrollTop ?? 0;
  const row = (track, end = "") => html`<div class="row">${twoLines(track, 30)}<span class="dim small number">${formatTime(track.duration)}</span>${end}</div>`;
  const { current, upNext, rest } = player;
  panel.innerHTML = html`<h2>Up Next</h2>${!current
    ? empty("note", "Nothing playing", "Play a song, or right-click songs and choose Add to Queue.")
    : html`<div class="scroll"><h3>Now Playing</h3><div class="now">${row(current)}</div>
      ${upNext.length > 0 && html`<h3>Queue <button class="link" data-do="clear-queue">Clear</button></h3>
        ${upNext.map((t, i) => row(t, html`<button class="icon" data-do="unqueue" data-at="${i}" title="Remove from queue" aria-label="Remove from queue">${icon("x")}</button>`))}`}
      ${rest.length > 0 && html`<h3>${player.shuffle ? "Next (shuffled)" : "Next"}</h3>${rest.slice(0, 200).map((t) => row(t))}
        ${rest.length > 200 && html`<h3>and ${rest.length - 200} more</h3>`}`}
      ${!upNext.length && !rest.length && html`<h3>${player.repeatMode === "off" ? "Nothing after this song." : "Starts over after this song."}</h3>`}</div>`}`;
  const area = $(".scroll", panel);
  if (area) area.scrollTop = scroll;
}

// MARK: - Selecting songs

function markSelection() {
  all("#page .row[data-file]", (row) => {
    const isSelected = selection.has(row.dataset.file);
    row.classList.toggle("selected", isSelected);
    row.setAttribute("aria-selected", isSelected);
  });
}

function select(file, { extend = false, toggle = false } = {}) {
  if (extend && anchor) {
    const [a, b] = [shown.findIndex((t) => t.file === anchor), shown.findIndex((t) => t.file === file)].sort((x, y) => x - y);
    if (a >= 0) selection = new Set(shown.slice(a, b + 1).map((t) => t.file));
  } else if (toggle) {
    selection.has(file) ? selection.delete(file) : selection.add(file);
    anchor = file;
  } else {
    selection = new Set([file]);
    anchor = file;
  }
  cursor = file;
  markSelection();
}

let cursor = null;   // the row the arrow keys move from

function moveSelection(step, extend) {
  const at = shown.findIndex((t) => t.file === cursor);
  const next = shown[at < 0 ? 0 : Math.min(shown.length - 1, Math.max(0, at + step))];
  if (!next) return;
  select(next.file, { extend });
  $(`#page .row[data-file="${CSS.escape(next.file)}"]`)?.scrollIntoView({ block: "nearest" });
}

const playFrom = (file) => { const track = find(file); if (track) player.play(track, shown); };

// MARK: - Song and playlist actions

function songMenu(x, y) {
  const tracks = selected();
  if (!tracks.length) return;
  const one = tracks.length === 1 ? tracks[0] : null;
  const files = tracks.map((t) => t.file);
  const { page, id } = route();
  const items = [];
  if (one) items.push({ label: "Play", run: () => playFrom(one.file) });
  items.push({ label: "Play Next", run: () => player.playNext(tracks) }, { label: "Add to Queue", run: () => player.addToQueue(tracks) }, null);
  if (page === "songs") {
    items.push({
      label: one ? "Add to Playlist" : `Add ${files.length} Songs to Playlist`,
      items: library.playlists.length ? library.playlists.map((p) => ({
        label: p.name,
        run: () => attempt(async () => { await changePlaylists({ action: "add", id: p.id, songs: files }); toast(`Added to “${p.name}”`); }),
      })) : [{ label: "No playlists yet", disabled: true }],
    });
  }
  if (one && page !== "history") items.push({ label: "Rename…", run: () => renameSong(one) });
  if (one) items.push({ label: `Show in ${library.fileManager}`, run: () => attempt(() => post("reveal", { file: one.file })) });
  if (one && page === "songs") items.push(null, { label: "Move to Trash", danger: true, run: () => trashSong(one) });
  if (page === "playlist") {
    items.push(null, { label: one ? "Remove from Playlist" : `Remove ${files.length} Songs from Playlist`, run: () => removeSongs(id, files) });
  }
  openMenu(x, y, items);
}

const removeSongs = (id, files) => attempt(() => changePlaylists({ action: "remove", id, songs: files }));

async function trashSong(track) {
  const wasCurrent = player.current === track;
  const resume = wasCurrent ? player.release() : null;
  const done = await attempt(async () => { await post("trash", { file: track.file }); return true; });
  if (done) await attempt(refresh);   // stops the song too, now that it's gone
  resume?.();
}

function renameSong(track) {
  const dialog = openDialog(html`<h2>Rename Song</h2><form>
    <div style="display:flex;gap:12px;align-items:center;margin-bottom:16px">${twoLines(track, 44)}</div>
    <input class="field" value="${track.title}" aria-label="Song name" placeholder="Song name">
    <p class="dim small" style="margin-top:6px">The file in your music folder is renamed too.</p><p class="error selectable"></p>
    <div class="actions"><button type="button" class="button" data-close>Cancel</button><button class="button main">Rename</button></div></form>`, { width: 440 });
  const input = $("input", dialog), button = $(".main", dialog);
  input.select();
  input.oninput = () => { button.disabled = !input.value.trim(); };
  $("form", dialog).onsubmit = async (event) => {
    event.preventDefault();
    const title = input.value.trim();
    if (!title || button.disabled) return;
    if (title === track.title) return dialog.close();
    button.disabled = true;
    button.textContent = "Renaming…";
    const resume = player.current?.file === track.file ? player.release() : null;
    try {
      const { file } = await post("rename", { file: track.file, title });
      await refresh({ from: track.file, to: file });
      dialog.close();
    } catch (error) {
      $(".error", dialog).textContent = error.message;
      button.disabled = false;
      button.textContent = "Rename";
    } finally {
      resume?.();
    }
  };
}

function editPlaylist(p) {
  let picture = null, remove = false;   // picture: a new cover as a data: address
  const dialog = openDialog(html`<h2>${p ? "Edit Details" : "New Playlist"}</h2><form><div class="editor">
    <div><button type="button" class="pick" title="Choose a cover picture"></button>
      <div style="display:flex;justify-content:center;gap:12px;margin-top:8px" class="small"><button type="button" class="link choose">Choose…</button><button type="button" class="link remove">Remove</button></div>
      <input type="file" accept="image/*" hidden></div>
    <div class="grow"><label><strong>Name</strong><input class="field name" style="margin-top:6px" placeholder="My Playlist" value="${p?.name ?? ""}"></label><p class="error"></p></div></div>
    <div class="actions"><button type="button" class="button" data-close>Cancel</button><button class="button main">${p ? "Save" : "Create"}</button></div></form>`);
  const name = $(".name", dialog), file = $("input[type=file]", dialog), button = $(".main", dialog), error = $(".error", dialog);
  const show = () => {
    const source = picture ?? (p?.cover && !remove ? `/cover/${p.id}?v=${p.cover}` : null);
    $(".pick", dialog).innerHTML = html`<span class="cover">${source ? html`<img src="${source}" alt="">` : html`<span class="add">${icon("picture")}Add picture</span>`}</span>`;
    $(".remove", dialog).hidden = !source;
    button.disabled = !name.value.trim();
  };
  show();
  name.focus();
  name.oninput = show;
  $(".pick", dialog).onclick = $(".choose", dialog).onclick = () => file.click();
  $(".remove", dialog).onclick = () => { picture = null; remove = true; show(); };
  file.onchange = async () => {
    try {
      picture = await squarePicture(file.files[0]);
      remove = false;
      error.textContent = "";
    } catch {
      error.textContent = "That image couldn't be opened.";
    }
    file.value = "";
    show();
  };
  $("form", dialog).onsubmit = async (event) => {
    event.preventDefault();
    if (button.disabled) return;
    button.disabled = true;
    try {
      const details = { name: name.value.trim(), cover: picture?.split(",")[1], removeCover: remove };
      const created = await changePlaylists(p ? { action: "update", id: p.id, ...details } : { action: "create", ...details });
      dialog.close();
      if (created) location.hash = `playlist/${created}`;
    } catch (problem) {
      error.textContent = problem.message;
      button.disabled = false;
    }
  };
}

/** Crops an image file to a square and shrinks it to at most 600×600 JPEG. */
async function squarePicture(file) {
  const image = await createImageBitmap(file);
  const side = Math.min(image.width, image.height), size = Math.min(600, side);
  const canvas = Object.assign(document.createElement("canvas"), { width: size, height: size });
  const context = canvas.getContext("2d");
  context.fillStyle = "#fff";   // JPEG has no transparency
  context.fillRect(0, 0, size, size);
  context.imageSmoothingQuality = "high";
  context.drawImage(image, (image.width - side) / 2, (image.height - side) / 2, side, side, 0, 0, size, size);
  return canvas.toDataURL("image/jpeg", 0.85);
}

function deletePlaylist(p) {
  confirmDialog(`Delete “${p.name}”?`, "The songs stay in your library.", "Delete Playlist",
    () => attempt(() => changePlaylists({ action: "delete", id: p.id })));
}

function playPlaylist(p, shuffle) {
  const tracks = shuffle ? shuffled(songsOf(p)) : songsOf(p);
  if (tracks.length) player.play(tracks[0], tracks);
}

function playlistMenu(p, x, y, isOpen) {
  const none = !songsOf(p).length;
  openMenu(x, y, [
    ...(isOpen ? [] : [
      { label: "Open", run: () => { location.hash = `playlist/${p.id}`; } },
      { label: "Play", disabled: none, run: () => playPlaylist(p) },
      { label: "Shuffle", disabled: none, run: () => playPlaylist(p, true) }, null]),
    { label: "Edit Details…", run: () => editPlaylist(p) },
    { label: "Delete Playlist…", danger: true, run: () => deletePlaylist(p) },
  ]);
}

function pickSongs(p) {
  const chosen = new Set();
  const dialog = openDialog(html`<h2>Add Songs to “${p.name}”</h2><input class="field" type="search" placeholder="Search songs" aria-label="Search songs">
    <div class="add-songs"><div class="scroll">${library.tracks.length ? library.tracks.map((t) => {
      const added = p.songs.includes(t.file);
      return html`<div class="row ${added ? "added" : ""}" data-pick="${t.file}" role="checkbox" aria-checked="${added}" ${added ? html`aria-disabled="true"` : html`tabindex="0"`}>
        <span class="mark dim">${icon(added ? "check" : "circle")}</span>${twoLines(t, 30)}${added && html`<span class="dim small">Added</span>`}
        <span class="dim small number">${formatTime(t.duration)}</span></div>`;
    }) : empty("note", "No songs in your library", "Add or save some songs first.")}</div></div>
    <div class="actions"><span class="dim grow status">Click songs to select them</span><button class="button" data-close>Cancel</button><button class="button main" disabled>Add</button></div>`, { width: 520 });
  const button = $(".main", dialog);
  const toggle = (row) => {
    if (!row || row.classList.contains("added")) return;
    const file = row.dataset.pick;
    chosen.has(file) ? chosen.delete(file) : chosen.add(file);
    row.classList.toggle("picked", chosen.has(file));
    row.setAttribute("aria-checked", chosen.has(file));
    $(".mark use", row).setAttribute("href", chosen.has(file) ? "#i-check" : "#i-circle");
    $(".status", dialog).textContent = chosen.size ? `${chosen.size} selected` : "Click songs to select them";
    button.textContent = chosen.size ? `Add ${chosen.size}` : "Add";
    button.disabled = !chosen.size;
  };
  $(".add-songs", dialog).onclick = (event) => toggle(event.target.closest(".row"));
  $(".add-songs", dialog).onkeydown = (event) => {
    if (event.key === " " || event.key === "Enter") { event.preventDefault(); toggle(event.target.closest(".row")); }
  };
  $("input", dialog).oninput = ({ target }) => {
    const words = target.value.trim().toLocaleLowerCase();
    dialog.querySelectorAll("[data-pick]").forEach((row) => {
      const { title, artist } = find(row.dataset.pick) ?? { title: "", artist: "" };
      row.hidden = !`${title}\n${artist}`.toLocaleLowerCase().includes(words);
    });
  };
  button.onclick = () => {
    button.disabled = true;
    // Keep the library's order
    const songs = library.tracks.map((t) => t.file).filter((file) => chosen.has(file));
    attempt(() => changePlaylists({ action: "add", id: p.id, songs }));
    dialog.close();
  };
}

async function addFiles(files) {
  const notAdded = [];
  let added = 0;
  for (const [i, file] of [...files].entries()) {
    const ext = file.name.split(".").pop().toLowerCase();
    if (!EXTENSIONS.includes(ext)) { notAdded.push(`${file.name} (not a supported audio file)`); continue; }
    toast(`Adding ${i + 1} of ${files.length}…`);
    try { await upload(file); added++; } catch (error) { notAdded.push(`${file.name} (${error.message})`); }
  }
  if (added) await attempt(async () => { applyState(await post("reload")); render(); });
  const summary = `Added ${count(added, "song")}.`;
  if (notAdded.length) message("Some files weren't added", `${summary}\n\nSkipped:\n${notAdded.join("\n")}`);
  else if (added) toast(summary);
}

// MARK: - Settings

async function openSettings() {
  const discord = await attempt(() => get("discord"));
  if (!discord) return;
  const key = isMac ? "⌘" : "Ctrl";
  const dialog = openDialog(html`<h2>Settings</h2>
    <div class="label" style="margin-bottom:6px">DISCORD</div>
    <div class="setting"><label><span class="grow">Discord Rich Presence<br><span class="dim small">Shows the song you're playing on your Discord profile, as “Listening to Sonar86”.</span></span>
        <input type="checkbox" class="switch" ${discord.enabled ? "checked" : ""}></label>
      <form style="flex-wrap:wrap"><label for="discord-id">Application ID</label><input class="field grow" style="flex:1 1 180px" id="discord-id" inputmode="numeric" value="${discord.applicationID}"><button class="button">Apply</button>
        <span class="dim small">Already set to Sonar86's Discord app. Only change it to use your own app from the <a href="https://discord.com/developers/applications" target="_blank" rel="noreferrer">Discord Developer Portal</a>.</span></form>
      <div><span>Status</span><span class="grow status selectable" style="text-align:right"></span></div></div>
    <div class="label" style="margin-bottom:6px">MUSIC FOLDER</div>
    <div class="setting"><div><span class="grow selectable">${library.folder}</span><button class="button" data-do="open-folder">Open</button></div></div>
    <div class="label" style="margin-bottom:6px">KEYBOARD</div>
    <div class="setting">${[["Play / pause", "Space"], ["Next / previous song", `${key} →  ${key} ←`], ["Volume up / down", `${key} ↑  ${key} ↓`],
      ["Play the selected song", "Enter"], ["Remove the selected songs from a playlist", "Delete"], ["Settings", `${key} ,`]].map(([what, keys]) => html`
      <div style="padding:7px 0"><span class="grow">${what}</span><kbd>${keys}</kbd></div>`)}</div>
    <div class="actions"><button class="button main" data-close>Done</button></div>`, { width: 540, onClose: () => clearInterval(timer) });
  dialog.id = "settings";
  const toggle = $(".switch", dialog), id = $("#discord-id", dialog);
  const show = ({ status, message: problem }) => {
    const [style, text] = {
      off: ["dim", "Off"], starting: ["dim", "Starting…"], connected: ["green", "Connected to Discord"],
      waiting: ["orange", "Waiting for Discord to open"], failed: ["red", problem],
    }[status];
    $(".status", dialog).className = `grow status selectable ${style}`;
    $(".status", dialog).textContent = text;
    $("form .button", dialog).disabled = !toggle.checked;
  };
  const apply = () => attempt(async () => {
    const result = await post("discord", { enabled: toggle.checked, applicationID: id.value });
    id.value = result.applicationID;
    show(result);
  });
  show(discord);
  toggle.onchange = apply;
  $("form", dialog).onsubmit = (event) => { event.preventDefault(); if (toggle.checked) apply(); };
  const timer = setInterval(() => get("discord").then(show, () => {}), 1500);
}

// MARK: - Clicks

const actions = {
  go: ({ dataset }) => { location.hash = dataset.to; if (innerWidth <= 640) document.body.classList.add("no-sidebar"); },
  sidebar: () => document.body.classList.toggle("no-sidebar"),
  settings: openSettings,

  "add-files": () => $("#song-picker").click(),
  reload: () => attempt(async () => { applyState(await post("reload")); render(); toast("Library reloaded"); }),
  "open-folder": () => attempt(() => post("open-folder")),
  "row-menu": (button) => {
    const { file } = button.closest(".row").dataset;
    if (!selection.has(file)) select(file);
    const box = button.getBoundingClientRect();
    songMenu(box.right - 210, box.bottom + 2);
  },

  "new-playlist": () => editPlaylist(null),
  "play-playlist": ({ dataset }) => playPlaylist(playlist(dataset.id)),
  "shuffle-playlist": ({ dataset }) => playPlaylist(playlist(dataset.id), true),
  "pick-songs": () => pickSongs(playlist()),
  "playlist-menu": (button) => {
    const box = button.getBoundingClientRect();
    playlistMenu(playlist(), box.left, box.bottom + 4, true);
  },

  "history-tab": ({ dataset }) => { historyTab = dataset.tab; selection.clear(); render(); $(".scroll")?.scrollTo(0, 0); },
  "play-shown": () => player.play(shown[0], shown),
  "clear-history": () => confirmDialog("Clear your listening history?",
    "This removes every play from Recently Played and Most Played. Your songs aren't affected.", "Clear History",
    () => attempt(async () => { await post("history/clear"); listens = []; render(); })),

  "accept-notice": () => attempt(async () => {
    await post("settings", { acceptedCopyrightNotice: true });
    library.settings.acceptedCopyrightNotice = true;
    render();
    $("#links").focus();
  }),
  "show-notice": () => openDialog(html`<div class="copyright">${copyrightNotice}</div><div class="actions"><button class="button main" data-close>Done</button></div>`, { width: 540 }),
  "remove-job": ({ dataset }) => changeJobs({ action: "remove", id: dataset.id }),
  "retry-job": ({ dataset }) => changeJobs({ action: "retry", id: dataset.id }),
  "clear-jobs": () => changeJobs({ action: "clear" }),
  "play-job": ({ dataset }) => player.play(find(dataset.file), library.tracks),

  toggle: () => player.toggle(),
  next: () => player.next(),
  previous: () => player.previous(),
  shuffle: () => player.toggleShuffle(),
  repeat: () => player.cycleRepeat(),
  mute: () => player.toggleMute(),
  "open-now-playing": () => showNowPlaying(true),
  "close-now-playing": () => showNowPlaying(false),
  "up-next": () => showUpNext($("#up-next").hidden),
  "clear-queue": () => player.clearUpNext(),
  unqueue: ({ dataset }) => player.removeFromUpNext(Number(dataset.at)),
};

const keyboardOrButton = (event) => event.target.closest("button, a, input, select, textarea");

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-do]");
  if (button) return void actions[button.dataset.do](button);
  if (!$("#up-next").hidden && !event.target.closest("#up-next, #bar, #menu") && event.target.isConnected) showUpNext(false);
  const row = event.target.closest("#page .row[data-file]");
  if (row) {
    if (matchMedia("(pointer: coarse)").matches) { select(row.dataset.file); playFrom(row.dataset.file); }   // touch: one tap plays
    else select(row.dataset.file, { extend: event.shiftKey, toggle: event.metaKey || event.ctrlKey });
  } else if (event.target.matches("#page .list")) {
    selection.clear();
    markSelection();
  }
});

document.addEventListener("dblclick", (event) => {
  const row = event.target.closest("#page .row[data-file]");
  if (row && !keyboardOrButton(event) && !event.shiftKey && !event.metaKey && !event.ctrlKey) playFrom(row.dataset.file);
});

document.addEventListener("contextmenu", (event) => {
  if (event.target.closest("input, textarea, .selectable, dialog")) return;   // the browser's own menu, for copy and paste
  event.preventDefault();
  closeMenu();
  const row = event.target.closest("#page .row[data-file]");
  const card = event.target.closest("[data-playlist]");
  if (row) {
    if (!selection.has(row.dataset.file)) select(row.dataset.file);
    songMenu(event.clientX, event.clientY);
  } else if (card) {
    playlistMenu(playlist(card.dataset.playlist), event.clientX, event.clientY);
  }
});

document.addEventListener("submit", (event) => {
  event.preventDefault();
  if (event.target.id === "links-form") addLinks();
});

document.addEventListener("input", ({ target }) => {
  if (target.id === "search") {
    search = target.value;
    const rows = $("#page .list");
    if (rows) rows.innerHTML = html`${songRows()}`;
    markSelection();
    markCurrent();
  } else if (target.matches(".position")) {
    scrubbing = true;
    all(".elapsed", (e) => { e.textContent = formatTime(Number(target.value)); });
    fill(target);
  } else if (target.matches(".level")) {
    player.setVolume(Number(target.value));
  }
});

document.addEventListener("change", ({ target }) => {
  if (target.matches(".position")) {
    scrubbing = false;
    player.seek(Number(target.value));
  } else if (target.id === "period") {
    period = target.value;
    render();
  } else if (target.id === "song-picker") {
    addFiles([...target.files]);
    target.value = "";
  }
});

// A cover that can't be loaded leaves the note icon behind it
document.addEventListener("error", ({ target }) => { if (target.matches?.(".art img, .big img")) target.remove(); }, true);

// MARK: - Keyboard

document.addEventListener("keydown", (event) => {
  const { key, target } = event;
  const command = isMac ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey;
  if (target.id === "links" && key === "Enter" && !event.shiftKey) { event.preventDefault(); addLinks(); return; }
  if ($("dialog[open]")) return;

  if (command && key === ",") { event.preventDefault(); openSettings(); return; }
  if (target.matches("input:not([type=range]):not([type=checkbox]), textarea, select")) return;   // typing

  const bare = !event.metaKey && !event.ctrlKey && !event.altKey;
  if (command && !event.altKey && !event.shiftKey && key.startsWith("Arrow")) {
    event.preventDefault();
    ({ ArrowRight: () => player.next(), ArrowLeft: () => player.previous(),
      ArrowUp: () => player.setVolume(player.volume + 0.1), ArrowDown: () => player.setVolume(player.volume - 0.1) })[key]();
  } else if (key === " " && bare) {
    if (target.matches("button, a") && target.matches(":focus-visible")) return;   // reached with Tab: press it
    event.preventDefault();
    if (!event.repeat) player.toggle();
  } else if (key === "Escape") {
    if (!$("#now-playing").hidden) showNowPlaying(false); else showUpNext(false);
  } else if (target.matches(".list")) {
    if (command && key.toLowerCase() === "a") {
      selection = new Set(shown.map((t) => t.file));
      markSelection();
    } else if (!bare) {
      return;
    } else if (key === "ArrowDown") moveSelection(1, event.shiftKey);
    else if (key === "ArrowUp") moveSelection(-1, event.shiftKey);
    else if (key === "Enter" && selected().length) playFrom(selected()[0].file);
    else if ((key === "Delete" || key === "Backspace") && route().page === "playlist" && selection.size) removeSongs(route().id, [...selection]);
    else return;
    event.preventDefault();
  }
});

// A button that was clicked with the mouse shouldn't react to the Space bar afterwards
document.addEventListener("keyup", (event) => {
  if (event.key === " " && event.target.matches?.("button") && !event.target.matches(":focus-visible")) event.preventDefault();
});

// MARK: - Dragging: songs within a playlist, and files into the window

let dragged = null;
const isFiles = (event) => event.dataTransfer?.types.includes("Files");
const clearMarks = () => all(".row.above, .row.below", (r) => r.classList.remove("above", "below"));

document.addEventListener("dragstart", (event) => {
  const row = event.target.closest?.(".row[draggable]");
  if (!row) return;
  if (!selection.has(row.dataset.file)) select(row.dataset.file);
  dragged = selected().map((t) => t.file);
  event.dataTransfer.effectAllowed = "move";
  event.dataTransfer.setData("text/plain", selected().map((t) => t.title).join("\n"));
  all(".row.selected", (r) => r.classList.add("dragging"));
});

document.addEventListener("dragover", (event) => {
  if (isFiles(event) && !dragged) {
    event.preventDefault();
    event.dataTransfer.dropEffect = $("dialog[open]") ? "none" : "copy";
    $("#drop").hidden = Boolean($("dialog[open]"));
    return;
  }
  const row = dragged && event.target.closest?.(".row[draggable]");
  if (!row) return;
  event.preventDefault();
  const box = row.getBoundingClientRect();
  clearMarks();
  row.classList.add(event.clientY < box.top + box.height / 2 ? "above" : "below");
});

document.addEventListener("dragleave", (event) => { if (!event.relatedTarget) { $("#drop").hidden = true; clearMarks(); } });

document.addEventListener("drop", (event) => {
  $("#drop").hidden = true;
  if (isFiles(event) && !dragged) {
    event.preventDefault();
    if (!$("dialog[open]")) addFiles([...event.dataTransfer.files]);
    return;
  }
  const row = dragged && event.target.closest?.(".row[draggable]");
  if (!row) return;
  event.preventDefault();
  const files = shown.map((t) => t.file);
  let at = files.indexOf(row.dataset.file) + (row.classList.contains("below") ? 1 : 0);
  at -= files.slice(0, at).filter((f) => dragged.includes(f)).length;
  const order = files.filter((f) => !dragged.includes(f));
  order.splice(at, 0, ...dragged);
  attempt(() => changePlaylists({ action: "reorder", id: route().id, songs: order }));
});

document.addEventListener("dragend", () => {
  dragged = null;
  clearMarks();
  all(".row.dragging", (r) => r.classList.remove("dragging"));
});

// MARK: - Start

player.addEventListener("change", updatePlayer);
player.addEventListener("time", updateTime);
player.addEventListener("problem", ({ detail }) => toast(detail));
player.addEventListener("played", ({ detail }) => attempt(async () => {
  listens.unshift(await post("history", { file: detail.file }));
  if (route().page === "history") render();
}));
addEventListener("hashchange", render);

async function start() {
  buildPlayer();
  if (innerWidth <= 640) document.body.classList.add("no-sidebar");
  const minimum = new Promise((done) => setTimeout(done, matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 1200));
  try {
    const [state, plays, { queue }] = await Promise.all([post("reload"), get("history"), get("downloads")]);
    listens = plays;
    jobs = queue;
    applyState(state);
    player.applySettings(state.settings);
    player.restore(state.session, find);
    render();
    updatePlayer();
    if (!jobs.every(isFinished)) followJobs();
    await minimum;
    $("#splash").classList.add("done");
  } catch (error) {
    $("#splash strong").textContent = error.message;
  }
}
start();
