// Netflix's subtitle tracks and title: the decisions that need neither the page nor the extension APIs,
// so page.js (page world) can use them and `node --test extension/sites/netflix/tracks.test.js` can test them.
(() => {
  // Which of the player's subtitle tracks to read: English as written for hearing viewers if there is
  // one (closed captions carry sound descriptions), and Simplified Chinese before Traditional.
  function pickTracks(list) {
    const text = (list || []).filter(t => t && !t.isNoneTrack && !t.isForcedNarrative && !t.isImageBased && t.bcp47);
    const en = text.filter(t => t.bcp47 === "en" || t.bcp47.startsWith("en-"));
    const zh = text.filter(t => t.bcp47.startsWith("zh"));
    return {
      en: en.find(t => t.rawTrackType === "SUBTITLES") || en[0] || null,
      zh: zh.find(t => t.bcp47 === "zh-Hans") || zh.find(t => t.bcp47 === "zh-Hant") || zh[0] || null,
    };
  }

  // A subtitle file the player loaded says its language but not its episode. The one loaded first once
  // this episode appeared is this episode's; anything older belongs to the one before.
  function chooseCapture(captures, lang, seenAt) {
    return captures.find(c => c.lang === lang && c.at >= seenAt - 10000) || null;
  }

  function latestCapture(captures, lang, after) {
    return captures.filter(c => c.lang === lang && c.at > after).pop() || null;
  }

  // The track to put back after reading another one: what the viewer had chosen, "off" included.
  function restoreTarget(record, list) {
    if (!record) return null;
    if (record.none) return list.find(t => t.isNoneTrack) || null;
    const same = list.filter(t => !t.isNoneTrack && t.bcp47 === record.bcp47);
    return same.find(t => t.rawTrackType === record.rawTrackType) || same[0] || null;
  }

  // What is playing, for the translator: "show - episode", or the film's title. `video` is Netflix's
  // description of a title (not a public format: anything may be missing, and then less is said).
  function titleOf(video, movieId) {
    if (!video || typeof video.title !== "string") return "";
    const seasons = Array.isArray(video.seasons) ? video.seasons : [];
    const ep = seasons.flatMap(s => (s && Array.isArray(s.episodes) ? s.episodes : [])).find(e => e && String(e.id) === String(movieId));
    return ep && typeof ep.title === "string" && ep.title && ep.title !== video.title ? `${video.title} - ${ep.title}` : video.title;
  }

  const HELNetflix = { pickTracks, chooseCapture, latestCapture, restoreTarget, titleOf };
  globalThis.HELNetflix = HELNetflix;
  if (typeof module !== "undefined") module.exports = HELNetflix;
})();
