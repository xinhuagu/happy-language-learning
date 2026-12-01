// YouTube, for the controller (isolated world): where the player is and whether something plays.
// YouTube's subtitles themselves are read by page.js, in the page world.
(() => {
  const player = () => document.getElementById("movie_player");
  globalThis.HELSite = {
    site: "yts",   // not "yt": data/yt-<id> is where a video added to the library lives
    watching: () => location.pathname === "/watch",
    container: player,
    video: () => document.querySelector("#movie_player video.html5-main-video"),
    // an ad plays in the same <video>, on its own clock; the player says so
    interrupted: () => !!player()?.classList.contains("ad-showing"),
  };
})();
