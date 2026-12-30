// Playback, queue, shuffle/repeat, media keys, play counting and remembering where you left off.
// Tells the page about changes with two events: "change" (song, play state, queue, modes, volume) and "time".
import { artURL, audioURL, post } from "./api.js";

const clamp = (value) => Math.min(1, Math.max(0, value));
const quietly = (promise) => promise.catch(() => {});   // saved again soon, so a failure doesn't matter

export function shuffled(list) {
  const result = [...list];
  for (let i = result.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [result[i], result[j]] = [result[j], result[i]];
  }
  return result;
}

export class Player extends EventTarget {
  current = null;
  isPlaying = false;
  duration = 0;
  queue = [];           // what's playing, in play order (shuffled when shuffle is on)
  index = -1;           // position in `queue` of the last song played from it
  upNext = [];          // added with Play Next / Add to Queue; plays before the rest of `queue`
  shuffle = false;
  repeatMode = "off";   // off, all, one
  volume = 1;

  #original = [];       // the queue in its unshuffled order
  #audio = new Audio();
  #pendingSeek = null;  // where to start, until the file is loaded
  #volumeBeforeMute = 1;
  #listened = 0;
  #counted = false;
  #lastTick = null;
  #lastSave = 0;
  #lastAnnounce = 0;
  #volumeTimer = 0;
  #released = null;     // set while the file is let go for a rename
  #tabs = new BroadcastChannel("sonar86lite");

  constructor() {
    super();
    const audio = this.#audio;
    audio.preload = "auto";
    audio.addEventListener("loadedmetadata", () => {
      if (Number.isFinite(audio.duration)) this.duration = audio.duration;
      if (this.#pendingSeek !== null) audio.currentTime = Math.min(this.#pendingSeek, this.duration || Infinity);
      this.#pendingSeek = null;
      this.#updateSystem();
      this.#emit("change");
    });
    audio.addEventListener("ended", () => this.#ended());
    audio.addEventListener("seeked", () => this.#updateSystem());
    // Paused or resumed by the browser itself, e.g. when headphones are unplugged
    audio.addEventListener("pause", () => { if (this.isPlaying && !audio.ended && audio.src) this.#setPlaying(false); });
    audio.addEventListener("play", () => { if (!this.isPlaying && this.current) this.#setPlaying(true); });
    audio.addEventListener("error", () => { if (this.current && audio.getAttribute("src")) this.#failed(); });
    // Both, because hidden tabs slow timers down
    audio.addEventListener("timeupdate", () => this.#tick());
    setInterval(() => this.#tick(), 500);

    // One tab plays at a time
    this.#tabs.onmessage = () => { if (this.isPlaying) this.pause(); };
    addEventListener("pagehide", () => {
      this.#savePosition();
      if (this.isPlaying) quietly(post("now-playing", {}, { keepalive: true }));
    });
    this.#setUpMediaKeys();
  }

  get currentTime() { return this.#pendingSeek ?? this.#audio.currentTime; }
  get rest() { return this.index >= 0 ? this.queue.slice(this.index + 1) : []; }

  applySettings({ volume, shuffle, repeatMode }) {
    Object.assign(this, { volume, shuffle, repeatMode });
    this.#audio.volume = volume;
    this.#emit("change");
  }

  // MARK: - Playing

  /** Plays `track`, using `list` as the queue (so next/previous walk through it). */
  play(track, list) {
    this.#original = [...list];
    if (this.shuffle) {
      this.queue = [track, ...shuffled(list.filter((t) => t !== track))];
      this.index = 0;
    } else {
      this.queue = [...list];
      this.index = Math.max(0, list.indexOf(track));
    }
    this.#start(track);
  }

  playNext(tracks) { this.#enqueue(tracks, () => this.upNext.unshift(...tracks)); }
  addToQueue(tracks) { this.#enqueue(tracks, () => this.upNext.push(...tracks)); }

  #enqueue(tracks, add) {
    if (!tracks.length) return;
    if (!this.current) return this.play(tracks[0], tracks);
    add();
    this.#queueChanged();
  }

  removeFromUpNext(position) {
    this.upNext.splice(position, 1);
    this.#queueChanged();
  }

  clearUpNext() {
    this.upNext = [];
    this.#queueChanged();
  }

  toggle() { this.isPlaying ? this.pause() : this.resume(); }

  resume() {
    if (!this.current) return;
    this.#setPlaying(true);
    this.#playAudio();
  }

  pause() {
    if (!this.current) return;
    this.#setPlaying(false);
    this.#audio.pause();
    this.#saveSession();
  }

  next() {
    if (!this.current) return;
    if (this.upNext.length) {
      this.#start(this.upNext.shift());
    } else if (this.index + 1 < this.queue.length) {
      this.#start(this.queue[++this.index]);
    } else if (this.repeatMode !== "off" && this.queue.length) {
      if (this.shuffle) this.queue = shuffled(this.queue);
      this.index = 0;
      this.#start(this.queue[0]);
    } else {
      this.stop();
    }
  }

  previous() {
    // Like most players: restart the song if we're more than 3 s in
    if (this.currentTime > 3 || this.index <= 0) this.seek(0);
    else this.#start(this.queue[--this.index]);
  }

  seek(seconds) {
    if (!this.current) return;
    if (this.#audio.readyState === 0) this.#pendingSeek = seconds;
    else this.#audio.currentTime = seconds;
    this.#emit("time");
  }

  stop() {
    this.current = null;
    this.isPlaying = false;
    this.index = -1;
    this.duration = 0;
    this.#unload();
    this.#updateSystem();
    this.#queueChanged();
  }

  #start(track) {
    this.#resetCount();
    this.current = track;
    this.duration = track.duration;
    this.isPlaying = true;
    this.#pendingSeek = null;
    this.#audio.src = audioURL(track);
    this.#playAudio();
    this.#updateSystem();
    this.#queueChanged();
  }

  #playAudio() {
    this.#tabs.postMessage("playing");
    this.#audio.play().catch((error) => {
      // AbortError: another song was started meanwhile. NotSupportedError: the "error" event handles it.
      if (error.name === "NotAllowedError") this.#setPlaying(false);
    });
  }

  #unload() {
    this.#pendingSeek = null;
    this.#audio.removeAttribute("src");
    this.#audio.load();
  }

  #ended() {
    if (this.repeatMode === "one") {
      this.#resetCount();   // each repeat counts as a new play
      this.#audio.currentTime = 0;
      this.#playAudio();
    } else {
      this.next();
    }
  }

  #failed() {
    const { title } = this.current;
    this.#setPlaying(false);
    this.dispatchEvent(new CustomEvent("problem", { detail: `“${title}” couldn't be played in this browser.` }));
  }

  #setPlaying(value) {
    this.isPlaying = value;
    this.#lastTick = null;
    this.#updateSystem();
    this.#emit("change");
  }

  // MARK: - Modes and volume

  toggleShuffle() {
    this.shuffle = !this.shuffle;
    quietly(post("settings", { shuffle: this.shuffle }));
    if (this.current && this.#original.length) {
      if (this.shuffle) {
        this.queue = [this.current, ...shuffled(this.#original.filter((t) => t !== this.current))];
        this.index = 0;
      } else {
        this.queue = [...this.#original];
        const position = this.queue.indexOf(this.current);
        if (position >= 0) this.index = position;
      }
    }
    this.#queueChanged();
  }

  cycleRepeat() {
    this.repeatMode = { off: "all", all: "one", one: "off" }[this.repeatMode];
    quietly(post("settings", { repeatMode: this.repeatMode }));
    this.#emit("change");
  }

  setVolume(value) {
    this.volume = clamp(value);
    this.#audio.volume = this.volume;
    clearTimeout(this.#volumeTimer);   // save once the slider rests
    this.#volumeTimer = setTimeout(() => quietly(post("settings", { volume: this.volume })), 300);
    this.#emit("change");
  }

  toggleMute() {
    if (this.volume > 0) {
      this.#volumeBeforeMute = this.volume;
      this.setVolume(0);
    } else {
      this.setVolume(this.#volumeBeforeMute || 1);
    }
  }

  // MARK: - When the library changes

  /** Swaps in fresh details after a reload. `find` returns a song by file name.
   *  Songs that are gone leave the queue. `renamed` is {from, to} after a rename. */
  refresh(find, renamed) {
    const swap = (track) => find(renamed && track.file === renamed.from ? renamed.to : track.file);
    const swapAll = (list) => list.map(swap).filter(Boolean);
    const before = this.queue.slice(0, this.index + 1);
    this.queue = swapAll(this.queue);
    this.index = swapAll(before).length - 1;
    this.#original = swapAll(this.#original);
    this.upNext = swapAll(this.upNext);
    if (!this.current) return;

    const track = swap(this.current);
    if (!track) return this.stop();
    const changed = track.file !== this.current.file || track.version !== this.current.version;
    this.current = track;
    if (changed && !this.#released) {
      this.#load(track, this.currentTime);
      if (this.isPlaying) this.#playAudio();
    }
    this.#updateSystem();
    this.#queueChanged();
  }

  /** Lets go of the current file while it's being changed (Windows locks files in use).
   *  Returns a function that loads it again and carries on. */
  release() {
    if (!this.current) return () => {};
    this.#released = { position: this.currentTime };
    this.#audio.pause();
    this.#unload();
    this.#pendingSeek = this.#released.position;
    return () => {
      const { position } = this.#released;
      this.#released = null;
      if (!this.current) return;
      this.#load(this.current, position);
      if (this.isPlaying) this.#playAudio();
      this.#emit("change");
    };
  }

  #load(track, position) {
    this.#audio.src = audioURL(track);
    this.#pendingSeek = position;
  }

  // MARK: - Listening history

  #tick() {
    const now = performance.now();
    if (this.isPlaying && !this.#audio.paused && this.#audio.readyState > 2) {
      // Time actually spent playing (seeking doesn't count)
      if (this.#lastTick !== null) this.#listened += Math.min((now - this.#lastTick) / 1000, 2);
      this.#lastTick = now;
      const needed = Math.min(30, Math.max(this.duration, 2) / 2);   // 30 s, or half of a short song
      if (!this.#counted && this.#listened >= needed) {
        this.#counted = true;
        this.dispatchEvent(new CustomEvent("played", { detail: this.current }));
      }
      if (now - this.#lastSave > 5000) this.#savePosition();
      if (now - this.#lastAnnounce > 15000) this.#announce();
    } else {
      this.#lastTick = null;
    }
    this.#emit("time");
  }

  #resetCount() {
    this.#listened = 0;
    this.#counted = false;
    this.#lastTick = null;
  }

  // MARK: - Remember where you left off

  #queueChanged() {
    this.#saveSession();
    this.#emit("change");
  }

  #saveSession() {
    this.#lastSave = performance.now();
    const files = (list) => list.map((t) => t.file);
    quietly(post("session", this.current ? {
      queue: files(this.queue), originalQueue: files(this.#original), upNext: files(this.upNext),
      index: this.index, current: this.current.file, position: this.currentTime,
    } : {}));
  }

  #savePosition() {
    if (!this.current) return;
    this.#lastSave = performance.now();
    quietly(post("session", { current: this.current.file, position: this.currentTime }, { keepalive: true }));
  }

  /** Loads the last song, paused at the same position. */
  restore(session, find) {
    const track = find(session.current);
    if (!track) return;
    const tracks = (names) => (Array.isArray(names) ? names.map(find).filter(Boolean) : []);
    this.queue = tracks(session.queue);
    this.#original = tracks(session.originalQueue);
    this.upNext = tracks(session.upNext);
    this.index = this.queue[session.index] === track ? session.index : this.queue.indexOf(track);
    this.current = track;
    this.duration = track.duration;
    this.#load(track, Number(session.position) || 0);
    this.#updateSystem(false);
    this.#emit("change");
  }

  // MARK: - Media keys, the system's Now Playing, and Discord

  #setUpMediaKeys() {
    if (!("mediaSession" in navigator)) return;
    const on = (action, handler) => {
      try { navigator.mediaSession.setActionHandler(action, handler); } catch { /* not in this browser */ }
    };
    on("play", () => this.resume());
    on("pause", () => this.pause());
    on("nexttrack", () => this.next());
    on("previoustrack", () => this.previous());
    on("seekto", ({ seekTime }) => this.seek(seekTime));
  }

  #updateSystem(announce = true) {
    if (announce) this.#announce();
    if (!("mediaSession" in navigator)) return;
    const session = navigator.mediaSession;
    const track = this.current;
    session.playbackState = !track ? "none" : this.isPlaying ? "playing" : "paused";
    if (!track) {
      session.metadata = null;
      return;
    }
    if (session.metadata?.title !== track.title || session.metadata?.artist !== track.artist) {
      session.metadata = new MediaMetadata({
        title: track.title, artist: track.artist,
        artwork: track.art ? [{ src: artURL(track, 400), sizes: "400x400", type: "image/jpeg" }] : [],
      });
    }
    if (this.duration > 0) {
      session.setPositionState?.({ duration: this.duration, position: Math.min(this.currentTime, this.duration) });
    }
  }

  #announce() {
    this.#lastAnnounce = performance.now();
    quietly(post("now-playing", this.current && this.isPlaying
      ? { file: this.current.file, duration: this.duration, position: this.currentTime } : {}));
  }

  #emit(name) { this.dispatchEvent(new Event(name)); }
}
