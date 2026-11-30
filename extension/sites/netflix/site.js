// Netflix, for the controller (isolated world): where the player is and whether something plays.
// Netflix's subtitles themselves are read by page.js, in the page world.
globalThis.HELSite = {
  site: "nf",
  watching: () => location.pathname.startsWith("/watch/"),
  container: () => document.querySelector('[data-uia="player"]') || document.querySelector(".watch-video"),
  video: () => document.querySelector("video"),
};
