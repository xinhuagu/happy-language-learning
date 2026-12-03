// YouTube mode, the half that runs inside the page (MAIN world, document_start): only here are the
// player's own interface and the subtitle requests it makes within reach. It answers the content script
// over window messages and never lets an error of its own reach YouTube.
(() => {
  const MAX_BYTES = 3e6;   // a subtitle file bigger than this is ignored
  const seen = [];         // addresses of the subtitle requests the player made
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const post = msg => { try { window.postMessage({ hel: "page", ...msg }, location.origin); } catch {} };

  // A track's address alone gets an empty reply: the player adds a token it makes itself. So the
  // addresses it asks for are noted (nothing else of the request or the reply is looked at), from
  // document_start on, as the player asks for the subtitles of a video that starts with them switched on.
  function note(raw) {
    try {
      raw = typeof raw === "string" ? raw : raw instanceof URL ? raw.href : raw && raw.url;
      if (typeof raw !== "string") return;
      raw = new URL(raw, location.href).href;   // an address without a host is on this one (www or m)
      if (!HELYouTube.videoOf(raw)) return;
      seen.push(raw);
      if (seen.length > 20) seen.shift();
    } catch {}
  }
  const open = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, url, ...rest) {
    note(url);
    return open.call(this, method, url, ...rest);
  };
  const origFetch = window.fetch;
  window.fetch = function (input, ...rest) {
    note(input);
    return origFetch.call(this, input, ...rest);
  };

  // The player while it is the one of a watch page, or null. Not a public interface: any step can stop
  // existing, and then there is simply no player.
  function player() {
    try {
      const p = document.getElementById("movie_player");
      return location.pathname === "/watch" && p && typeof p.getVideoData === "function" && typeof p.getPlayerResponse === "function" ? p : null;
    } catch {
      return null;
    }
  }
  const adShown = p => { try { return p.classList.contains("ad-showing"); } catch { return true; } };

  let movieId = null;
  setInterval(() => {
    let id = null;
    try {
      const p = player(), data = p && p.getVideoData();
      if (data && typeof data.video_id === "string" && data.video_id && !data.isLive) id = data.video_id;
    } catch {}
    if (id === movieId) return;
    movieId = id;
    post({ event: "movie", movieId });
  }, 500);

  async function waitFor(get, ms) {
    const until = Date.now() + ms;
    for (;;) {
      const v = get();
      if (v || Date.now() > until) return v || null;
      await sleep(200);
    }
  }

  // A subtitle file as text, or null. The original fetch, not our wrapper.
  async function file(url) {
    try {
      if (!url) return null;
      const res = await origFetch.call(window, url, { signal: AbortSignal.timeout(8000) });
      if (!res.ok) return null;
      const text = await res.text();
      return text.length < MAX_BYTES && /<tt[\s>]/.test(text.slice(0, 2000)) ? text : null;
    } catch {
      return null;
    }
  }

  // The subtitle files of a video, { en, zh, heard } (zh and heard null when there is none), or null when they cannot be had.
  // They are asked for the way the player asked: when it has made no request (subtitles are off), they are
  // switched on for as long as it takes the player to ask, and off again: YouTube remembers the switch as
  // the viewer's preference. Right after a page loads the player is not ready to be told (it takes the
  // switch seconds later, or not at all), its first request can go out before it has its token and gets
  // nothing, and during an ad it loads no subtitles: so it is told again every few seconds, and a
  // request that got nothing is passed over, until a file comes.
  async function files(p, id, want) {
    const until = Date.now() + 22000, empty = new Set();
    let switched = false, told = 0, rounds = 0;
    try {
      for (;;) {
        const req = HELYouTube.requestFor(seen.filter(raw => !empty.has(raw)), id);
        if (req) {
          const en = await file(HELYouTube.fileUrl(want.en, req));
          if (en) {
            const [zh, heard] = await Promise.all([want.zh, want.heard].map(t => (t ? file(HELYouTube.fileUrl(t, req)) : null)));
            return { en, zh, heard };
          }
          empty.add(req);
          continue;
        }
        if (Date.now() > until) return null;
        if (!adShown(p) && Date.now() - told > 3000) {
          told = Date.now();
          try {
            p.loadModule("captions");
            if (!p.isSubtitlesOn()) {
              p.setOption("captions", "track", { languageCode: want.en.languageCode });
              switched = true;
            } else if (rounds > 0) {
              p.setOption("captions", "reload", true);   // on, yet no usable request was seen
            }
          } catch {}
          rounds++;
        }
        await sleep(250);
      }
    } finally {
      if (switched) await off(p);
    }
  }

  async function off(p) {
    for (let i = 0; i < 6; i++) {
      try {
        p.setOption("captions", "track", {});
        await sleep(300);
        if (!p.isSubtitlesOn()) return;
      } catch {}
    }
  }

  async function tracks() {
    const p = await waitFor(player, 15000);
    if (!p) return { ok: false, error: "no-player" };
    const data = p.getVideoData(), id = data.video_id;
    // the player's description of the video is of the one before for a moment after the video changes
    const reply = await waitFor(() => { const r = p.getPlayerResponse(); return r && r.videoDetails && r.videoDetails.videoId === id ? r : null; }, 8000);
    if (!reply) return { ok: false, error: "no-player" };
    const list = reply.captions && reply.captions.playerCaptionsTracklistRenderer && reply.captions.playerCaptionsTracklistRenderer.captionTracks;
    const want = HELYouTube.pickTracks(list);
    if (!want.en) return { ok: false, error: "no-english" };
    const got = await files(p, id, want);
    if (!got) return { ok: false, error: "timeout" };
    return { ok: true, movieId: id, title: typeof data.title === "string" ? data.title : "", en: got.en, zh: got.zh, heard: got.heard || undefined, auto: want.auto };
  }

  window.addEventListener("message", async e => {
    const d = e.data;
    if (e.source !== window || !d || d.hel !== "content") return;
    let reply;
    try {
      if (d.cmd === "tracks") reply = await tracks();
      else if (d.cmd === "movie") reply = { ok: true, movieId };
      else if (d.cmd === "seek") {
        const p = player(), ms = Number(d.ms);
        if (p && Number.isFinite(ms) && ms >= 0 && !adShown(p)) {
          p.seekTo(ms / 1000, true);
          if (d.play) p.playVideo();
          reply = { ok: true };
        } else {
          reply = { ok: false };
        }
      } else return;
    } catch {
      reply = { ok: false, error: "timeout" };
    }
    post({ id: d.id, ...reply });
  });
})();
