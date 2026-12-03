// YouTube's subtitle tracks and files: the decisions that need neither the page nor the extension APIs,
// so page.js (page world) can use them and `node --test extension/sites/youtube/tracks.test.js` can test them.
(() => {
  // www.youtube.com on a computer, m.youtube.com on a phone
  const HOSTS = new Set(["https://www.youtube.com", "https://m.youtube.com"]), FILES = "/api/timedtext";

  // Which of the tracks the player lists to read ({ languageCode, kind, baseUrl }; kind "asr" is speech
  // recognition): English and Chinese as somebody wrote them, and the English as heard (timed by the sound). When
  // English exists only as recognised speech, that is the English (`auto` says so: it comes without
  // punctuation or capitals, which the server has put in), and there is nothing to time it against.
  function pickTracks(list) {
    const all = (Array.isArray(list) ? list : []).filter(t => t && typeof t.languageCode === "string" && typeof t.baseUrl === "string");
    const written = all.filter(t => t.kind !== "asr");
    const first = (tracks, codes, family) => {
      for (const code of codes) {
        const hit = tracks.find(t => t.languageCode === code);
        if (hit) return hit;
      }
      return tracks.find(t => t.languageCode.split("-")[0] === family) || null;
    };
    const en = first(written, ["en", "en-US", "en-GB"], "en");
    const zh = first(written, ["zh-Hans", "zh-CN", "zh", "zh-SG", "zh-Hant", "zh-TW", "zh-HK"], "zh");
    const heard = all.find(t => t.kind === "asr" && t.languageCode.split("-")[0] === "en") || null;
    return en ? { en, zh, heard, auto: false } : { en: heard, zh, heard: null, auto: !!heard };
  }

  function parse(raw) {
    try {
      const u = new URL(String(raw), "https://www.youtube.com/");
      return HOSTS.has(u.origin) && u.pathname === FILES ? u : null;
    } catch {
      return null;
    }
  }

  // the video a subtitle address is for, or null when it is not a subtitle address
  function videoOf(raw) {
    const u = parse(raw);
    return u ? u.searchParams.get("v") : null;
  }

  // The latest subtitle request the player itself made for a video. A track's address alone gets an empty
  // reply: the player adds a token of its own making to each request, and that is what is wanted from here.
  // Right after a page loads the player can ask before it has the token (`pot`), and gets nothing: a request
  // with one comes before any without.
  function requestFor(seen, videoId) {
    const mine = [...(seen || [])].reverse().filter(raw => videoOf(raw) === videoId);
    return mine.find(raw => parse(raw).searchParams.has("pot")) || mine[0] || null;
  }

  // What in a subtitle address says which track it is. Taken from the player's request for another track,
  // it asks for a track that is not there ("name=CC1" on recognised speech, which has no name) and the
  // reply is empty, or for the wrong one ("kind=asr" on a written track).
  const TRACK = new Set(["lang", "kind", "name", "tlang"]);

  // The address of a track's file as TTML: the track's own address, with whatever the player's request
  // (for any track of the same video) had more than it, but what names a track. null when either is not
  // a subtitle address, or they are for different videos.
  function fileUrl(track, request) {
    const u = parse(track && track.baseUrl), r = parse(request);
    if (!u || !r || !u.searchParams.get("v") || u.searchParams.get("v") !== r.searchParams.get("v")) return null;
    for (const [k, v] of r.searchParams) if (!u.searchParams.has(k) && !TRACK.has(k)) u.searchParams.set(k, v);
    u.host = r.host;                  // where the player asked: the track's own address can name the other host, which the page may not read
    u.searchParams.set("fmt", "ttml");
    u.searchParams.delete("tlang");   // the track as written, not the player's translation of it
    return u.href;
  }

  const HELYouTube = { pickTracks, videoOf, requestFor, fileUrl };
  globalThis.HELYouTube = HELYouTube;
  if (typeof module !== "undefined") module.exports = HELYouTube;
})();
