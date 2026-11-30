// Prime Video's subtitle files, clock shift and title: the decisions that need neither the page nor the
// extension APIs, so the page-world script can use them and `node --test extension/sites/prime/tracks.test.js` can test them.
(() => {
  const isObj = v => v !== null && typeof v === "object";
  const low = v => (typeof v === "string" ? v.toLowerCase() : "");

  // Which subtitle files to read: plain subtitles before the hearing-impaired ones (those carry sound
  // descriptions) and en-us before other English; Simplified Chinese, then Traditional, then any Chinese.
  function pickSubtitles(list) {
    const usable = (Array.isArray(list) ? list : []).filter(s => isObj(s) && typeof s.url === "string" && typeof s.languageCode === "string");
    const typeRank = s => ({ subtitle: 0, sdh: 1 })[low(s.type)] ?? 2;
    const en = usable.filter(s => /^en(-|$)/.test(low(s.languageCode)));
    const zh = usable.filter(s => low(s.languageCode).startsWith("zh"));
    const rank = s => typeRank(s) * 2 + (low(s.languageCode) === "en-us" ? 0 : 1);
    return {
      en: en.reduce((best, s) => (best && rank(best) <= rank(s) ? best : s), null),
      zh: zh.find(s => low(s.languageCode) === "zh-hans") || zh.find(s => low(s.languageCode) === "zh-hant") || zh[0] || null,
    };
  }

  // Subtitle times count from the start of the main feature; the player's clock also counts the cards
  // and ads before it. This is how far the clock is ahead of the subtitles.
  function shiftSeconds(playlist) {
    if (!Array.isArray(playlist)) return 0;
    const main = playlist.findIndex(i => isObj(i) && i.type === "Main");
    if (main < 0) return 0;
    let ms = 0;
    for (const i of playlist.slice(0, main)) {
      if (isObj(i) && Number.isFinite(i.startMs) && Number.isFinite(i.endMs)) ms += i.endMs - i.startMs;
    }
    return ms / 1000;
  }

  // What one GetVodPlaybackResources reply tells: how long the title is, its subtitle files, the shift.
  // A reply without a duration (an error, something else) is not one we can use.
  function summarize(reply) {
    if (!isObj(reply)) return null;
    const urls = isObj(reply.vodPlaylistedPlaybackUrls) && isObj(reply.vodPlaylistedPlaybackUrls.result) ? reply.vodPlaylistedPlaybackUrls.result.playbackUrls : null;
    if (!isObj(urls) || !Number.isFinite(urls.fullTitleDurationMs)) return null;
    const tt = isObj(reply.timedTextUrls) ? reply.timedTextUrls : {};
    const list = isObj(tt.result) && Array.isArray(tt.result.subtitleUrls) ? tt.result.subtitleUrls : tt.subtitleUrls;
    return { durationMs: urls.fullTitleDurationMs, subtitles: Array.isArray(list) ? list : [], shift: shiftSeconds(urls.intraTitlePlaylist) };
  }

  // A page can ask for several titles (a trailer next to the film). The reply of the video that plays is
  // the one with its length; when several fit, the newest.
  function matchReply(seen, videoSeconds) {
    if (!Array.isArray(seen) || !Number.isFinite(videoSeconds) || videoSeconds <= 0) return null;
    return seen.filter(e => isObj(e) && Number.isFinite(e.durationMs) && Math.abs(e.durationMs / 1000 - videoSeconds) <= 1.5).pop() || null;
  }

  // The title a playback request is for, only if it is safe to use as a key.
  function titleId(requestUrl) {
    if (typeof requestUrl !== "string") return null;
    try {
      const id = new URL(requestUrl, "https://localhost/").searchParams.get("titleId");
      return id !== null && /^[A-Za-z0-9_-][A-Za-z0-9._-]{0,79}$/.test(id) ? id : null;
    } catch { return null; }
  }

  // The page's own title minus Prime's wrapping, for the translator.
  function titleFromDocument(documentTitle) {
    if (typeof documentTitle !== "string") return "";
    return documentTitle.replace(/^Watch /, "").replace(/ \| Prime Video$/, "").trim();
  }

  const HELPrime = { pickSubtitles, shiftSeconds, summarize, matchReply, titleId, titleFromDocument };
  globalThis.HELPrime = HELPrime;
  if (typeof module !== "undefined") module.exports = HELPrime;
})();
