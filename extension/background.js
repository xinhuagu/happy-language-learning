// The content script on a supported site reaches the local Happy English server through here, because a
// page on another site may not call 127.0.0.1 itself. When the server is not running, the native host
// starts it. The toolbar button switches the overlay on and off.
const HOST = "com.happyenglish.host";
const SERVER = "http://127.0.0.1:8765";

// The sites that have one: where they live, and which of their pages is a page where something plays.
// On amazon.de the player opens over the detail page without changing the address, so every video page
// (/gp/video/..., also with a language prefix like /-/en/) counts; the rest of amazon.de does not.
const AMAZON_VIDEO = /^https:\/\/www\.amazon\.de\/(-\/[a-z]{2}\/)?gp\/video\//;
const SITES = [
  { watch: url => url.startsWith("https://www.netflix.com/watch/"), on: url => url.startsWith("https://www.netflix.com/") },
  // the content scripts run only on these video paths, so only tabs there may call the server
  { watch: url => AMAZON_VIDEO.test(url), on: url => AMAZON_VIDEO.test(url) },
  // m.youtube.com is what a phone gets; the player and its subtitle requests are the same there
  { watch: url => /^https:\/\/(www|m)\.youtube\.com\/watch/.test(url), on: url => /^https:\/\/(www|m)\.youtube\.com\//.test(url) },
];
const onSite = url => SITES.some(s => s.on(url ?? ""));
const STREAM_API = ["/api/stream/open", "/api/stream/sync", "/api/words/vote"];

async function callServer(path, body) {
  const res = await fetch(SERVER + path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  let data = null;
  try {
    data = await res.json();
  } catch {
    // not JSON: the status alone tells the caller what happened
  }
  return { ok: true, status: res.status, data };
}

// One call to the server; when nothing answers, have the native host start it and try once more.
async function serverApi(path, body) {
  try {
    return await callServer(path, body);
  } catch {
    // server not running
  }
  let server;
  try {
    server = await chrome.runtime.sendNativeMessage(HOST, { ensure: true });
  } catch {
    return { ok: false, error: "offline" };
  }
  if (!server.ok) return { ok: false, error: server.error };
  try {
    return await callServer(path, body);
  } catch {
    return { ok: false, error: "offline" };
  }
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  const fromSite = sender.id === chrome.runtime.id && onSite(sender.tab?.url);
  if (!fromSite || !msg) return;
  if (msg.hel === "api") {
    if (!STREAM_API.includes(msg.path)) return sendResponse({ ok: false, error: "bad path" });
    serverApi(msg.path, msg.body).then(sendResponse);
    return true; // the answer comes later
  }
  if (msg.hel === "reload") chrome.runtime.reload(); // DEV ONLY (removed before release)
});

// On a watch page of a supported site the button switches the overlay on and off; anywhere else it opens
// the page of marked words (starting the server for it when need be).
chrome.action.onClicked.addListener(async (tab) => {
  if (SITES.some(s => s.watch(tab.url ?? ""))) {
    chrome.tabs.sendMessage(tab.id, { hel: "toggle" }).catch(() => {});
    return;
  }
  try {
    await fetch(SERVER + "/api/health");
  } catch {
    await chrome.runtime.sendNativeMessage(HOST, { ensure: true }).catch(() => {});
  }
  chrome.tabs.create({ url: SERVER + "/" });
});
