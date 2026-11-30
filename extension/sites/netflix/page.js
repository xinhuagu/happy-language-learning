// Netflix mode, the half that runs inside the page (MAIN world, document_start): only here are the
// player's own interface and the subtitle files it loads within reach. It answers the content script
// over window messages and never lets an error of its own reach Netflix.
(() => {
  const RESTORE = "hel-restore-track";  // the viewer's subtitle choice while another track is being read
  const captures = [];                  // subtitle files the player loaded: { at, lang, text }
  const sleep = ms => new Promise(r => setTimeout(r, ms));

  // Installed before the player exists, so the track it loads at start is seen too.
  const send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function (...args) {
    try {
      this.addEventListener("load", () => {
        try {
          if (this.responseType !== "" && this.responseType !== "text") return;
          keep(this.responseText);
        } catch {}
      });
    } catch {}
    return send.apply(this, args);
  };

  function keep(text) {
    if (typeof text !== "string" || !/<tt[\s>]/.test(text.slice(0, 600))) return null;
    const lang = (text.slice(0, 3000).match(/xml:lang="([^"]+)"/) || [])[1];
    if (!lang) return null;
    const cap = { at: Date.now(), lang, text };
    captures.push(cap);
    if (captures.length > 12) captures.shift();
    return cap;
  }

  // The player that is showing a title, or null. None of this is a public interface: any step can
  // stop existing, and then there is simply no player.
  function player() {
    try {
      const vp = window.netflix.appContext.state.playerApp.getAPI().videoPlayer;
      const ids = vp.getAllPlayerSessionIds();
      const watch = ids.filter(id => String(id).startsWith("watch"));
      for (const id of watch.length ? watch : ids) {
        const p = vp.getVideoPlayerBySessionId(id);
        if (p && p.isReady()) return { vp, p };
      }
    } catch {}
    return null;
  }

  let movieId = null, seenAt = 0, lastDoneAt = 0;
  const post = msg => window.postMessage({ hel: "page", ...msg }, location.origin);
  setInterval(() => {
    const pl = player();
    let id = null;
    try { id = pl ? String(pl.p.getMovieId()) : null; } catch {}
    if (id === movieId) return;
    movieId = id;
    seenAt = Date.now();
    post({ event: "movie", movieId });
  }, 500);

  // The name of what is playing ("" when it cannot be found out): from the player when it says, else
  // from the description of the title that Netflix's own pages load. The player has stopped saying.
  async function title(vp, id) {
    try {
      const md = vp.getVideoMetadata(Number(id));
      const named = HELNetflix.titleOf(md && (md._video || md.video), id);
      if (named) return named;
    } catch {}
    try {
      const res = await fetch(`/nq/website/memberapi/release/metadata?movieid=${encodeURIComponent(id)}`,
                              { credentials: "same-origin", signal: AbortSignal.timeout(4000) });
      return res.ok ? HELNetflix.titleOf((await res.json()).video, id) : "";
    } catch {
      return "";
    }
  }

  async function waitFor(get, ms) {
    const until = Date.now() + ms;
    for (;;) {
      const v = get();
      if (v || Date.now() > until) return v || null;
      await sleep(200);
    }
  }

  // Last resort for a track the player loaded before this script could see it (the extension was
  // reloaded under an open page): ask again for the subtitle addresses the page has on record.
  async function refetch(lang) {
    const urls = performance.getEntriesByType("resource")
      .filter(e => e.initiatorType === "xmlhttprequest" && /nflxvideo\.net/.test(e.name) && !/range/.test(e.name))
      .map(e => e.name).reverse().slice(0, 8);
    for (const url of urls) {
      try {
        const text = await new Promise((res, rej) => {
          const x = new XMLHttpRequest();
          x.open("GET", url);
          x.timeout = 8000;
          x.onload = () => res(x.responseText);
          x.onerror = x.ontimeout = () => rej(new Error("failed"));
          send.call(x);
        });
        if (text.length < 3e6 && /<tt[\s>]/.test(text.slice(0, 600)) && (text.slice(0, 3000).match(/xml:lang="([^"]+)"/) || [])[1] === lang) return keep(text);
      } catch {}
    }
    return null;
  }

  function putBack(p) {
    try {
      const record = JSON.parse(localStorage.getItem(RESTORE));
      const back = HELNetflix.restoreTarget(record, p.getTimedTextTrackList() || []);
      const now = p.getTimedTextTrack();
      const done = back && now && (back.isNoneTrack ? now.isNoneTrack : now.trackId === back.trackId);
      localStorage.removeItem(RESTORE);
      return back && !done ? p.setTimedTextTrack(back) : null;
    } catch {
      return null;
    }
  }

  async function tracks() {
    const pl = await waitFor(player, 15000);
    if (!pl) return { ok: false, error: "no-player" };
    const { vp, p } = pl;
    const id = String(p.getMovieId());
    // a record left over means the page went away between "switch" and "switch back" last time
    if (localStorage.getItem(RESTORE)) await putBack(p);
    const want = HELNetflix.pickTracks(p.getTimedTextTrackList() || []);
    if (!want.en) return { ok: false, error: "no-english" };
    const out = { en: null, zh: null };
    let switched = false;
    try {
      for (const key of ["en", "zh"]) {
        const track = want[key];
        if (!track) continue;
        let cap = HELNetflix.chooseCapture(captures, track.bcp47, seenAt);
        if (!cap) {
          // Selecting a track makes the player load it. Netflix remembers the selection as the viewer's
          // preference, so what they had is written down first and put back in `finally`.
          if (!switched) {
            const cur = p.getTimedTextTrack();
            localStorage.setItem(RESTORE, JSON.stringify(!cur || cur.isNoneTrack ? { none: true } : { bcp47: cur.bcp47, rawTrackType: cur.rawTrackType }));
            switched = true;
          }
          const asked = Date.now();
          await p.setTimedTextTrack(track);
          cap = await waitFor(() => HELNetflix.latestCapture(captures, track.bcp47, asked - 1), 8000)
            || HELNetflix.latestCapture(captures, track.bcp47, lastDoneAt)   // loaded ahead of time, while the previous episode played
            || await refetch(track.bcp47);
        }
        out[key] = cap ? cap.text : null;
      }
    } finally {
      if (switched) await putBack(p);
    }
    lastDoneAt = Date.now();
    if (!out.en) return { ok: false, error: "timeout" };
    return { ok: true, movieId: id, title: await title(vp, id), en: out.en, zh: out.zh };
  }

  window.addEventListener("message", async e => {
    const d = e.data;
    if (e.source !== window || !d || d.hel !== "content") return;
    let reply;
    try {
      if (d.cmd === "tracks") reply = await tracks();
      else if (d.cmd === "movie") reply = { ok: true, movieId };
      else if (d.cmd === "seek") {
        const pl = player();
        if (pl) {
          pl.p.seek(Math.round(d.ms));  // never through <video>.currentTime: the player would not follow
          if (d.play) pl.p.play();
        }
        reply = { ok: !!pl };
      } else return;
    } catch (err) {
      reply = { ok: false, error: "timeout" };
    }
    post({ id: d.id, ...reply });
  });
})();
