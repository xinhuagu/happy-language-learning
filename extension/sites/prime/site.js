// Prime Video, for the controller (isolated world): where the player is and whether something plays.
// Only the page is looked at here; the playback replies and subtitle files are read by page.js, in the page world.
(() => {
  // The player element while something plays (it has the class only then), else null.
  const player = () => {
    const el = document.getElementById("dv-web-player");
    return el && el.classList.contains("dv-player-fullscreen") ? el : null;
  };
  // The content video inside it: the longest one (the trailer's <video> is elsewhere on the page).
  const video = () => {
    const el = player();
    let best = null;
    if (el) {
      for (const v of el.querySelectorAll("video")) {
        if (Number.isFinite(v.duration) && v.duration > 0 && (!best || v.duration > best.duration)) best = v;
      }
    }
    return best;
  };
  // While an ad plays (spliced into the same <video>) the player shows its countdown; gone when the programme resumes.
  const interrupted = () => !!document.querySelector("#dv-web-player .atvwebplayersdk-ad-timer-remaining-time");
  globalThis.HELSite = { site: "pv", watching: () => !!player(), container: player, video, interrupted };
})();
