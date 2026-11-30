// Prime Video's subtitle files, timeline and title: the decisions that need neither the page nor the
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

  // The lead of the timeline: subtitle times count from the start of the programme, the video's clock also
  // counts what plays before its first Main item (a logo Card; a Remote item has no times and takes no
  // video time until it is spliced in, which timeline() places as a break). An item that ends before it
  // starts is ignored, so the lead is never negative.
  function shiftSeconds(playlist) {
    if (!Array.isArray(playlist)) return 0;
    const main = playlist.findIndex(i => isObj(i) && i.type === "Main");
    if (main < 0) return 0;
    let ms = 0;
    for (const i of playlist.slice(0, main)) {
      if (isObj(i) && Number.isFinite(i.startMs) && Number.isFinite(i.endMs) && i.endMs >= i.startMs) ms += i.endMs - i.startMs;
    }
    return ms / 1000;
  }

  // The video's timeline for HELCore (lead, breaks, length, in seconds): the programme is played as several
  // Main items with ad breaks between them, and the ads are spliced into the video only as the playhead
  // gets near (the video's duration grows then). A break is where a Main item after the first starts, or
  // where the Main item before it ends. null when a break cannot be placed: the controller would then move
  // the playhead without knowing where the ads are, so such a title is not used at all (see summarize).
  function timeline(playlist, fullTitleDurationMs) {
    if (!Number.isFinite(fullTitleDurationMs) || fullTitleDurationMs <= 0) return null;
    const mains = (Array.isArray(playlist) ? playlist : []).filter(i => isObj(i) && i.type === "Main");
    const usable = ms => Number.isFinite(ms) && ms > 0;
    const breaks = [];
    for (let k = 1; k < mains.length; k++) {
      const ms = usable(mains[k].startMs) ? mains[k].startMs : usable(mains[k - 1].endMs) ? mains[k - 1].endMs : null;
      if (ms === null) return null;
      breaks.push(ms / 1000);
    }
    return { lead: shiftSeconds(playlist), breaks, length: fullTitleDurationMs / 1000 };
  }

  // What one GetVodPlaybackResources reply tells: how long the title is, its subtitle files, its timeline.
  // A reply without a duration (an error, something else) or without a timeline that places every break
  // is not one we can use (the page script then answers "no-player" for that title).
  function summarize(reply) {
    if (!isObj(reply)) return null;
    const urls = isObj(reply.vodPlaylistedPlaybackUrls) && isObj(reply.vodPlaylistedPlaybackUrls.result) ? reply.vodPlaylistedPlaybackUrls.result.playbackUrls : null;
    if (!isObj(urls) || !Number.isFinite(urls.fullTitleDurationMs)) return null;
    const tt = isObj(reply.timedTextUrls) ? reply.timedTextUrls : {};
    const list = isObj(tt.result) && Array.isArray(tt.result.subtitleUrls) ? tt.result.subtitleUrls : tt.subtitleUrls;
    const line = timeline(urls.intraTitlePlaylist, urls.fullTitleDurationMs);
    if (!line) return null;
    return { durationMs: urls.fullTitleDurationMs, subtitles: Array.isArray(list) ? list : [], timeline: line };
  }

  // Which title is playing. A page can ask for several titles (a trailer next to the film, a prefetched
  // next episode), and the video carries no title id, so replies are told apart by length. Once a title
  // was picked it is kept while the same source plays in the same <video> element (sameSource):
  //  - at that title's length (±1.5 s), even when a newer reply fits it too (a prefetched next episode);
  //  - longer than that (an ad spliced in), unless a reply newer than the title's own fits the new length:
  //    then that title has started in the same <video> (an ad brings no reply of its own).
  // Otherwise (shorter by more than 1.5 s, a new source, another <video>, nothing kept) the newest reply
  // that fits the length; when `ended` is given (the reply of the title followed until its source ended or
  // nothing played) only a reply newer than it counts: the old title's own reply fits a next episode of
  // the same length too, so without a newer one nothing is playing yet.
  function currentTitle(previous, seen, videoSeconds, sameSource, ended = null) {
    if (!Array.isArray(seen) || !Number.isFinite(videoSeconds) || videoSeconds <= 0) return null;
    const fitsLength = e => isObj(e) && typeof e.titleId === "string" && Number.isFinite(e.durationMs) && Math.abs(e.durationMs / 1000 - videoSeconds) <= 1.5;
    const own = sameSource && previous !== null ? titleReply(seen, previous, videoSeconds) : null;
    if (own) {
      if (fitsLength(own)) return previous;
      const newer = seen.slice(seen.lastIndexOf(own) + 1).filter(fitsLength);
      return newer.length ? newer[newer.length - 1].titleId : previous;
    }
    const fits = seen.slice(ended === null ? 0 : seen.lastIndexOf(ended) + 1).filter(fitsLength);
    return fits.length ? fits[fits.length - 1].titleId : null;
  }

  // Whether the video now playing ({ video, src, loads }) is the one a title was picked for: the same
  // element, the same source address, and no new load started in it since (loads counts its "emptied"
  // and "loadstart" events). A next episode can load into the same element.
  function sameSource(kept, current) {
    return isObj(kept) && isObj(current) && kept.video === current.video && kept.src === current.src && kept.loads === current.loads;
  }

  // One poll of what plays: the next state and the title to announce (with its reply), or id null.
  // state: { followed, ended, idle } — followed: { video, src, loads, id, reply }, the title picked and the
  //   source it was picked in; ended: see currentTitle; idle: polls in a row without a usable player.
  // look: { player, video, kept } — player: "open", "closed" (the element lost its class) or "gone";
  //   video: { video, src, loads, duration } of the usable content video, or null; kept: { src, loads,
  //   attached } of the followed element as it is now, or null.
  // The followed title is let go only when its source ends: the element is detached or the player gone (a
  // close), or another source is loaded or another element plays. A moment without a usable player on the
  // same source (the class missing, no finite duration) keeps it: its id is announced for `limit` polls,
  // then null, and it comes back at once when the same source is usable again. A player closed for that
  // long is a close. After a close only a reply fetched after it can name a title (one prefetched before
  // would be another title); after a new source, only one newer than the old title's own.
  function follow(state, look, seen, limit = 6) {
    let { followed = null, ended = null, idle = 0 } = isObj(state) ? state : {};
    const list = Array.isArray(seen) ? seen : [];
    const close = () => { if (list.length) ended = list[list.length - 1]; followed = null; idle = 0; };
    const out = (id, reply) => ({ state: { followed, ended, idle }, id, reply });
    const lk = isObj(look) ? look : {};
    const video = isObj(lk.video) ? lk.video : null;
    if (followed) {
      const kept = isObj(lk.kept) ? lk.kept : null;
      if (lk.player === "gone" || !kept || !kept.attached) close();
      else if (!sameSource(followed, { video: followed.video, src: kept.src, loads: kept.loads })
               || (video && video.video !== followed.video)) {
        ended = followed.reply; followed = null; idle = 0;
      }
    }
    if (!video) {
      if (!followed) return out(null, null);
      idle++;
      if (idle < limit) return out(followed.id, followed.reply);
      if (lk.player !== "open") close();
      return out(null, null);
    }
    idle = 0;
    const same = followed !== null;   // by now: the same element and source
    const id = currentTitle(same ? followed.id : null, list, video.duration, same, ended);
    const reply = id === null ? null : titleReply(list, id, video.duration);
    if (!reply) {
      if (followed) { ended = followed.reply; followed = null; }
      return out(null, null);
    }
    followed = { video: video.video, src: video.src, loads: video.loads, id, reply };
    return out(id, reply);
  }

  // The newest reply of title `id` that a video of this length can belong to: not longer than the video by
  // more than 1.5 s (the video can be longer: ads spliced in).
  function titleReply(seen, id, videoSeconds) {
    if (!Array.isArray(seen) || !Number.isFinite(videoSeconds)) return null;
    return seen.filter(e => isObj(e) && e.titleId === id && Number.isFinite(e.durationMs) && e.durationMs / 1000 <= videoSeconds + 1.5).pop() || null;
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

  const HELPrime = { pickSubtitles, shiftSeconds, timeline, summarize, currentTitle, sameSource, follow, titleReply, titleId, titleFromDocument };
  globalThis.HELPrime = HELPrime;
  if (typeof module !== "undefined") module.exports = HELPrime;
})();
