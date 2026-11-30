// Prime Video mode, the half that runs inside the page (MAIN world, document_start): only here can the
// player's own requests be seen. It answers the content script over window messages and never lets an
// error of its own reach Prime Video. It never touches the player's subtitle switch, subtitle language
// or audio: it only reads replies Prime asked for anyway, fetches subtitle files, and sets the playhead.
(() => {
  const MAX_BYTES = 3e6;                // a reply or subtitle file bigger than this is ignored
  const seen = [];                      // what GetVodPlaybackResources replies said: { titleId, at, durationMs, subtitles, timeline }
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const post = msg => { try { window.postMessage({ hel: "page", ...msg }, location.origin); } catch {} };

  // The detail page asks for the playback data of the episode and of its trailer as soon as it loads, long
  // before play is pressed, so this has to be in place at document_start or those replies are never seen.
  // Only the request path and the reply's content are looked at; the reply is read from a clone.
  const origFetch = window.fetch;

  function wanted(raw) {
    try {
      const u = new URL(String(raw), location.href);
      return u.protocol === "https:" && u.hostname.endsWith(".amazon.de") && u.pathname.endsWith("/GetVodPlaybackResources");
    } catch {
      return false;
    }
  }

  function keep(url, text) {
    try {
      if (typeof text !== "string" || text.length > MAX_BYTES) return;
      const info = HELPrime.summarize(JSON.parse(text));
      const titleId = HELPrime.titleId(url);
      if (!info || !titleId) return;
      seen.push({ titleId, at: Date.now(), ...info });
      if (seen.length > 8) seen.shift();
    } catch {}
  }

  function urlOf(input) {
    if (typeof input === "string") return input;
    if (input && typeof input.url === "string") return input.url;   // a Request
    return input && typeof input.href === "string" ? input.href : String(input);   // a URL
  }

  try {
    window.fetch = function (...args) {
      const result = origFetch.apply(this, args);   // exactly what Prime gets back, whatever happens below
      try {
        const url = urlOf(args[0]);
        if (wanted(url)) {
          // a derived promise, so a rejection Prime itself leaves unhandled is still reported as such
          result.then(res => {
            if (!res || !res.ok) return;
            const len = Number(res.headers.get("content-length"));
            if (len > MAX_BYTES) return;
            return res.clone().text().then(text => keep(url, text));
          }).catch(() => {});
        }
      } catch {}
      return result;
    };
  } catch {}

  // The same for XMLHttpRequest, in case the player asks that way somewhere. The address is kept on the
  // side (not as a property of Prime's object) and open() is passed on exactly as it came. An object can be
  // opened again for another address, so the one a finished request was for is read when it finishes.
  try {
    const open = XMLHttpRequest.prototype.open;
    const send = XMLHttpRequest.prototype.send;
    const urls = new WeakMap(), hooked = new WeakSet();
    XMLHttpRequest.prototype.open = function (method, url) {
      try { urls.set(this, String(urlOf(url))); } catch {}
      return open.apply(this, arguments);
    };
    XMLHttpRequest.prototype.send = function () {
      try {
        const sent = urls.get(this);
        if (sent && wanted(sent) && !hooked.has(this)) {
          hooked.add(this);
          this.addEventListener("load", function () {
            try {
              const url = urls.get(this);
              if (!url || !wanted(url)) return;
              const type = this.responseType;
              if (type === "json") keep(url, this.response === null ? null : JSON.stringify(this.response));
              else if (type === "" || type === "text") keep(url, this.responseText);
            } catch {}
          });
        }
      } catch {}
      return send.apply(this, arguments);
    };
  } catch {}

  // The <video> of the title that plays: the player element has the class only while something plays, and
  // the page has a second <video> for the trailer elsewhere, so only the ones inside it count.
  function player() {
    try {
      const el = document.getElementById("dv-web-player");
      if (!el || !el.classList.contains("dv-player-fullscreen")) return null;
      let video = null;
      for (const v of el.querySelectorAll("video")) {
        const d = v.duration;
        if (Number.isFinite(d) && d > 0 && (!video || d > video.duration)) video = v;
      }
      return video ? { el, video } : null;
    } catch {
      return null;
    }
  }

  // Loads started in each content <video>: a next episode can be loaded into the same element, and the
  // element says so with "emptied" / "loadstart". Listened to once per element; only a counter is kept.
  const loads = new WeakMap();
  function source(video) {
    if (!loads.has(video)) {
      loads.set(video, 0);
      const bump = () => { try { loads.set(video, loads.get(video) + 1); } catch {} };
      try {
        video.addEventListener("emptied", bump);
        video.addEventListener("loadstart", bump);
      } catch {}
    }
    let src = "";
    try { src = String(video.currentSrc || ""); } catch {}
    return { video, src, loads: loads.get(video) };
  }

  // The reply that belongs to the playing video. Replies are told apart by length (the video's duration
  // equals the title's full duration until an ad is spliced in), because the video itself carries no title
  // id. Once a title is picked it is kept for as long as the same source plays in the same <video> (see
  // HELPrime.currentTitle): a reply for another title of nearly the same length (a prefetched next episode)
  // must not switch it mid-episode, and the video growing by an ad is still the same title. When that
  // source ends (a new one is loaded, or a poll finds nothing playing) the title is let go, and only a
  // reply newer than its own can name what plays next.
  let followed = null;   // { video, src, loads, id, reply }: the title picked and the source it was picked in
  let ended = null;      // the reply of the title followed before, once its source ended
  function playing() {
    const pl = player();
    const now = pl ? source(pl.video) : null;
    const same = HELPrime.sameSource(followed, now);
    if (followed && !same) { ended = followed.reply; followed = null; }
    if (!pl) return null;
    const d = pl.video.duration;
    const id = HELPrime.currentTitle(same ? followed.id : null, seen, d, same, ended);
    const reply = id === null ? null : HELPrime.titleReply(seen, id, d);
    if (!reply) {
      if (followed) { ended = followed.reply; followed = null; }
      return null;
    }
    followed = { ...now, id, reply };
    return { ...pl, id, reply };
  }

  // What plays is announced when it changes; nothing playing is announced at once, so the overlay of a
  // title never stays up over the next one while that one's reply is still awaited.
  let movieId = null;
  setInterval(() => {
    try {
      const p = playing();
      const id = p ? p.id : null;
      if (id === movieId) return;
      movieId = id;
      post({ event: "movie", movieId });
    } catch {}
  }, 500);

  // A subtitle file as text, or null. Plain fetch without credentials; the original fetch, not our wrapper.
  async function file(entry) {
    try {
      if (!entry || typeof entry.url !== "string" || !/^https:\/\//.test(entry.url)) return null;
      const res = await origFetch.call(window, entry.url, { credentials: "omit", signal: AbortSignal.timeout(8000) });
      if (!res.ok || Number(res.headers.get("content-length")) > MAX_BYTES) return null;
      const text = await res.text();
      return text.length < MAX_BYTES && /<tt[\s>]/.test(text.slice(0, 2000)) ? text : null;
    } catch {
      return null;
    }
  }

  // While an ad plays the player shows its countdown (the same sign site.js looks for); true if in doubt.
  function adShown() {
    try {
      return !!document.querySelector("#dv-web-player .atvwebplayersdk-ad-timer-remaining-time");
    } catch {
      return true;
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

  async function tracks() {
    const p = await waitFor(playing, 15000);
    if (!p) return { ok: false, error: "no-player" };
    const want = HELPrime.pickSubtitles(p.reply.subtitles);
    if (!want.en) return { ok: false, error: "no-english" };
    const [en, zh] = await Promise.all([file(want.en), want.zh ? file(want.zh) : null]);
    if (!en) return { ok: false, error: "timeout" };
    return { ok: true, movieId: p.reply.titleId, title: HELPrime.titleFromDocument(document.title), en, zh, timeline: p.reply.timeline };
  }

  window.addEventListener("message", async e => {
    const d = e.data;
    if (e.source !== window || !d || d.hel !== "content") return;
    let reply;
    try {
      if (d.cmd === "tracks") reply = await tracks();
      else if (d.cmd === "movie") reply = { ok: true, movieId };
      else if (d.cmd === "seek") {
        // never while an ad plays (its countdown is shown): the controller does not ask then either
        const pl = player();
        const ms = Number(d.ms);
        if (pl && Number.isFinite(ms) && ms >= 0 && !adShown()) {
          pl.video.currentTime = ms / 1000;
          if (d.play) {
            const r = pl.video.play();
            if (r && r.catch) r.catch(() => {});
          }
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
