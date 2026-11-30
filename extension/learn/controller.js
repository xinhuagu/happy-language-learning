// The controller, the half that runs as the extension (isolated world): for the episode being watched it
// gets the subtitles from the site's page script, registers them with the local Happy English server, draws
// the overlay, and keeps asking the server for the lines just ahead of the playhead.
// Whatever goes wrong, the overlay goes away and the site is left as it is without the extension.
// What is specific to a site (where the player is, what counts as a watch page) comes from HELSite.
//
// What a site has to provide to be used here (two scripts, listed in the manifest next to this one):
//
// 1. The site script (isolated world, loaded before this file) defines globalThis.HELSite:
//      site:        the site's code, a key of SITES in stream.py ("nf"); it is the folder prefix on the server
//      watching():  true while the address is a watch page
//      container(): the element the overlay is put in (the player's box), or null when it is not there
//      video():     the <video> element, only read for currentTime; null when there is none
//
// 2. The page script (page world) answers over window.postMessage on the page's own origin. A request is
//    { hel: "content", id, cmd, ...args }; the reply is { hel: "page", id, ...fields } with the same id, and
//    must come within the time this file waits (45 s for tracks, 3 s for the others), or it counts as lost.
//      cmd "tracks"            -> { ok: true, movieId, title, en, zh, shift }   en and zh are the subtitle files as
//                                 text (TTML), zh may be null; title may be "". shift is optional, in seconds
//                                 (a finite number >= 0, anything else counts as 0): the video clock runs that
//                                 far ahead of the subtitles, video time = subtitle time + shift;
//                                 or { ok: false, error } with "no-player" (nothing is playing),
//                                 "no-english" (no English track: this episode is left alone, silently) or
//                                 "timeout" (the files could not be had)
//      cmd "movie"             -> { ok: true, movieId }   what is playing now, null when nothing is
//      cmd "seek" { ms, play } -> { ok }   move the playhead to ms milliseconds of video time, shift included
//                                 (play: also start playing), through whatever the site's player follows
//                                 (its own API, or <video>.currentTime where the player accepts that)
//    Unprompted, whenever what is playing changes (and null when it stops):
//      { hel: "page", event: "movie", movieId }
//    movieId is a string that is the same for the same episode and fits stream.valid_id (it becomes a
//    folder name on the server).
(() => {
  const SYNC_MS = 2000;
  const pending = new Map();
  let nextId = 1;

  // ask the site's page script (page.js); resolves with its reply, or { ok: false } when none comes
  function page(cmd, extra = {}, timeout = 45000) {
    return new Promise(resolve => {
      const id = nextId++;
      pending.set(id, resolve);
      window.postMessage({ hel: "content", id, cmd, ...extra }, location.origin);
      setTimeout(() => { if (pending.delete(id)) resolve({ ok: false, error: "timeout" }); }, timeout);
    });
  }

  // call the local server; { ok: false } when it cannot be reached or the extension was reloaded under us
  async function api(path, body) {
    try {
      return (await chrome.runtime.sendMessage({ hel: "api", path, body })) || { ok: false, error: "offline" };
    } catch {
      return { ok: false, error: "offline" };
    }
  }

  const prefs = { off: false, nozh: false, nopanel: false };   // shared by all sites, kept in chrome.storage.local as nf-off, nf-nozh, nf-nopanel
  const save = () => chrome.storage.local.set({ "nf-off": prefs.off, "nf-nozh": prefs.nozh, "nf-nopanel": prefs.nopanel }).catch(() => {});

  let movieId = null;        // what the page script says is playing
  let target = null;         // the episode the overlay is up for, or was tried for
  let run = null;            // state of the round for that episode
  let token = 0;             // bumped to disown whatever an earlier round is still waiting for
  const told = new Set();    // episodes whose failure has been announced
  const voting = new Set();  // words with a mark on its way to the server
  let votes = {};            // the viewer's marks on words, by lower-case word; the same for every episode

  const watching = () => HELSite.watching();
  // the playhead in subtitle time: the video clock less the shift of the round (0 while none is running)
  const now = () => HELCore.contentTime(HELSite.video()?.currentTime ?? 0, run ? run.shift : 0);
  const container = () => HELSite.container();
  // seconds is subtitle time; the page script gets video time in milliseconds
  const seek = (seconds, play) => page("seek", { ms: HELCore.videoTime(seconds, run ? run.shift : 0) * 1000, play: !!play }, 3000);

  function stop() {
    token++;
    if (run) {
      clearInterval(run.timer);
      cancelAnimationFrame(run.raf);
      run = null;
    }
    HELOverlay.destroy();
    document.documentElement.classList.remove("hel-on");  // the site's own subtitles show again
  }

  function fail(id, quiet) {
    stop();
    if (quiet || told.has(id)) return;
    told.add(id);
    HELOverlay.toast("Happy English 在这一集用不了，已切回原版字幕");
  }

  // Start or stop according to what is playing, where, and whether the mode is on. Called whenever any
  // of those may have changed; does nothing when they have not.
  function check() {
    const want = !prefs.off && watching() && movieId ? movieId : null;
    if (want === target) return;
    target = want;
    if (want) start(want);
    else stop();
  }

  async function start(id) {
    stop();
    const my = token;
    const tr = await page("tracks");
    if (my !== token) return;
    if (!tr.ok) return fail(id, tr.error === "no-english");  // nothing to learn from: stay out of the way, silently
    if (tr.movieId !== id) return;                           // it moved on meanwhile; that episode gets its own round
    const body = { site: HELSite.site, id, title: tr.title, en: tr.en, zh: tr.zh };
    const opened = await api("/api/stream/open", body);
    if (my !== token) return;
    const box = container();
    if (!opened.ok || opened.status !== 200 || !box) return fail(id);

    const shift = Number.isFinite(tr.shift) && tr.shift >= 0 ? tr.shift : 0;
    const r = run = { id, body, shift, cues: opened.data.cues, lines: {}, seq: opened.data.seq, misses: 0, busy: false };
    HELCore.mergeLines(r.lines, opened.data.lines);
    r.index = HELCore.buildIndex(r.cues, r.lines);
    document.documentElement.classList.add("hel-on");
    HELOverlay.mount(box);
    HELOverlay.setFlags({ zh: !prefs.nozh, panel: !prefs.nopanel });
    votes = opened.data.votes || {};
    HELOverlay.setVotes(votes, onVote);
    HELOverlay.setIndex(r.cues, r.lines, r.index, onEntry);
    const frame = () => {
      if (run !== r) return;
      draw(r);
      r.raf = requestAnimationFrame(frame);
    };
    frame();
    r.timer = setInterval(() => sync(r), SYNC_MS);
    sync(r);
  }

  function draw(r) {
    const t = now();
    HELOverlay.update(HELCore.cueAt(r.cues, t), HELCore.lastAtOrBefore(r.index.hits, "t", t + 0.05));
  }

  // Tell the server which lines are coming up (it annotates only those) and take the ones it has finished.
  async function sync(r) {
    if (r.busy) return;
    r.busy = true;
    try {
      const [start, end] = HELCore.wantRange(r.cues, now());
      let res = await api("/api/stream/sync", { site: HELSite.site, id: r.id, start, end, since: r.seq });
      if (run !== r) return;
      if (res.ok && res.status === 404) {   // the server no longer knows this episode: hand it the subtitles again
        const again = await api("/api/stream/open", r.body);
        if (run !== r) return;
        res = again.ok && again.status === 200 ? { ok: true, status: 200, data: { ...again.data, error: null } } : { ok: false };
      }
      if (!res.ok || res.status !== 200) {
        if (++r.misses >= 2) fail(r.id);
        return;
      }
      r.misses = 0;
      r.seq = res.data.seq;
      if (HELCore.mergeLines(r.lines, res.data.lines)) {
        r.index = HELCore.buildIndex(r.cues, r.lines);
        HELOverlay.setIndex(r.cues, r.lines, r.index, onEntry);
        draw(r);
      }
      const waiting = start < end && !r.lines[start];   // the line on screen has not been annotated yet
      HELOverlay.setNote(res.data.error === "claude" ? "Claude 暂时用不了，稍后自动重试" : waiting ? "准备中…" : null);
      const box = container();   // the site rebuilds parts of its player now and then
      if (box && !HELOverlay.root()?.isConnected) HELOverlay.mount(box);
    } finally {
      r.busy = false;
    }
  }

  function onEntry(ei) {
    if (!run) return;
    const hit = HELCore.nextOccurrence(run.index.occ[ei], run.cues, now());
    if (hit) seek(run.cues[hit.c].s, true);
  }

  // The viewer marked a word: worth learning ("up") or too easy ("down"); the same mark again takes it
  // back. Shown at once, then stored by the server, which keeps one mark per word for all episodes.
  async function onVote(ei, kind) {
    if (!run) return;
    const en = run.index.entries[ei], key = HELCore.wordKey(en.head);
    if (voting.has(key)) return;   // one request at a time per word, so the rollback below is always right
    voting.add(key);
    try {
      const before = votes[key];
      const vote = HELCore.toggleVote(before, kind);
      const show = v => {
        votes = { ...votes };
        if (v) votes[key] = v;
        else delete votes[key];
        HELOverlay.setVotes(votes, onVote);
      };
      show(vote);
      const res = await api("/api/words/vote", { head: en.head, vote, pos: en.pos, zh: en.zh, source: HELSite.site + "-" + run.id });
      if (res.ok && res.status === 200) return;
      show(before);
      HELOverlay.toast("这次没记上，请稍后再点一次");
    } finally {
      voting.delete(key);
    }
  }

  function toggle() {
    prefs.off = !prefs.off;
    save();
    if (!prefs.off) told.delete(movieId);
    check();
    HELOverlay.toast(prefs.off ? "Happy English 已关闭（按 H 重新开启）" : "Happy English 已开启");
  }

  function act(what) {
    if (what === "toggle") return toggle();
    const t = now(), cues = run.cues;
    if (what === "replay") {
      const ci = HELCore.lastAtOrBefore(cues, "s", t);
      if (ci >= 0) seek(cues[ci].s, true);
    } else if (what === "prev") seek(HELCore.jumpTarget(cues, t, -1));
    else if (what === "next") seek(HELCore.jumpTarget(cues, t, 1));
    else if (what === "up" || what === "down") {
      // the same as clicking that thumb on the entry that is lit: the latest highlighted word reached
      const hit = run.index.hits[HELCore.lastAtOrBefore(run.index.hits, "t", t + 0.05)];
      if (hit) onVote(hit.e, what);
    } else {
      if (what === "zh") prefs.nozh = !prefs.nozh;
      else prefs.nopanel = !prefs.nopanel;
      save();
      HELOverlay.setFlags({ zh: !prefs.nozh, panel: !prefs.nopanel });
    }
  }

  // Capture phase, ahead of the site: only the keys of this mode are taken, and only on a watch page.
  window.addEventListener("keydown", e => {
    if (!watching()) return;
    const what = HELCore.handlesKey(e);
    if (!what || (!run && what !== "toggle")) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    act(what);
  }, true);

  // The overlay has to sit inside whatever element is shown full screen, or it is not drawn at all.
  document.addEventListener("fullscreenchange", () => {
    const root = HELOverlay.root(), full = document.fullscreenElement, box = container();
    if (!root) return;
    if (full && !full.contains(root)) full.append(root);
    else if (!full && box && !box.contains(root)) box.append(root);
  });

  window.addEventListener("message", async e => {
    const d = e.data;
    if (e.source !== window || !d) return;
    if (d.hel === "page" && d.event === "movie") {
      movieId = d.movieId;
      check();
    } else if (d.hel === "page" && pending.has(d.id)) {
      pending.get(d.id)(d);
      pending.delete(d.id);
    } else if (d.hel === "dev") {
      // DEV ONLY (removed before release): lets a script in the page drive the extension while it is built
      if (d.cmd === "api") window.postMessage({ hel: "dev-result", result: await api(d.path, d.body) }, location.origin);
      else if (d.cmd === "reload") chrome.runtime.sendMessage({ hel: "reload" }).catch(() => {});
      else if (d.cmd === "state") window.postMessage({ hel: "dev-result", result: { movieId, target, prefs, running: !!run, seq: run?.seq, lines: run && Object.keys(run.lines).length, cues: run?.cues.length } }, location.origin);
    }
  });

  chrome.runtime.onMessage.addListener(msg => {
    if (msg && msg.hel === "toggle") toggle();   // the toolbar button
  });

  (async () => {
    try {
      const got = await chrome.storage.local.get(["nf-off", "nf-nozh", "nf-nopanel"]);
      prefs.off = !!got["nf-off"];
      prefs.nozh = !!got["nf-nozh"];
      prefs.nopanel = !!got["nf-nopanel"];
    } catch {}
    const cur = await page("movie", {}, 3000);   // the page script may have announced the episode before this script loaded
    if (cur.ok && movieId === null) movieId = cur.movieId;
    check();
    // Sites change pages without loading them: going from a preview to the watch page of the same
    // title changes the address but not what is playing, so the address is looked at too.
    setInterval(check, 1000);
  })();
})();
