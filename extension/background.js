// Click the toolbar button (or right-click a page / video link) to queue that video in Happy English
// Learning. The request goes through the native host, which starts the server first if it isn't running.
const HOST = "com.happyenglish.host";
const PLAYER = "http://127.0.0.1:8765/";

// The address to hand to the server, or null when there is no video to add. YouTube addresses are
// reduced to the bare video (no playlist, timestamp or tracking parameters).
function videoUrl(raw) {
  let u;
  try {
    u = new URL(raw);
  } catch {
    return null;
  }
  if (u.protocol !== "http:" && u.protocol !== "https:") return null;
  const host = u.hostname.replace(/^(www|m|music)\./, "");
  if (host === "youtu.be") {
    const id = u.pathname.slice(1, 12);
    return id.length === 11 ? `https://www.youtube.com/watch?v=${id}` : null;
  }
  if (host === "youtube.com" || host === "youtube-nocookie.com") {
    const m = u.pathname.match(/^\/(?:shorts|embed|live)\/([\w-]{11})/);
    const id = u.pathname === "/watch" ? u.searchParams.get("v") : m && m[1];
    return id ? `https://www.youtube.com/watch?v=${id}` : null;
  }
  return u.href;
}

// Runs inside the page: a small message in the top-right corner.
function showToast(text, kind, link) {
  const ID = "happy-english-toast";
  document.getElementById(ID)?.remove();
  const box = document.createElement("div");
  box.id = ID;
  const color = { ok: "#1f9d5b", err: "#c8452f", busy: "#3a4250" }[kind];
  box.style.cssText =
    `position:fixed;top:16px;right:16px;z-index:2147483647;max-width:340px;padding:11px 15px;` +
    `border-radius:10px;background:${color};color:#fff;font:14px/1.45 system-ui,"Microsoft YaHei",sans-serif;` +
    `box-shadow:0 6px 22px rgba(0,0,0,.3);cursor:default`;
  box.textContent = text;
  if (link) {
    const a = document.createElement("a");
    a.href = link;
    a.target = "_blank";
    a.textContent = "打开";
    a.style.cssText = "color:#fff;font-weight:600;text-decoration:underline;margin-left:10px";
    box.append(a);
  }
  box.addEventListener("click", (e) => e.target === box && box.remove());
  document.documentElement.append(box);
  if (kind !== "busy") setTimeout(() => box.remove(), 5000);
}

// The mark on the toolbar button for one tab: ✓ = this video is in Happy English (or being processed).
function badge(tabId, kind, title) {
  const [text, color] = { ok: ["✓", "#1f9d5b"], err: ["!", "#c8452f"], busy: ["…", "#3a4250"], none: ["", "#3a4250"] }[kind];
  const gone = () => {};  // the tab was closed meanwhile
  chrome.action.setBadgeBackgroundColor({ color, tabId }).catch(gone);
  chrome.action.setBadgeText({ text, tabId }).catch(gone);
  chrome.action.setTitle({ title: title || "加入 Happy English", tabId }).catch(gone);
}

// Set a tab's mark from what Happy English already has. Only YouTube videos can be looked up by address.
async function refresh(tabId) {
  let tab;
  try {
    tab = await chrome.tabs.get(tabId);
  } catch {
    return;
  }
  const url = videoUrl(tab.url ?? "");
  if (!url || !url.startsWith("https://www.youtube.com/watch?v=")) return badge(tabId, "none");
  let res;
  try {
    res = await chrome.runtime.sendNativeMessage(HOST, { check: url });
  } catch {
    return;
  }
  const now = await chrome.tabs.get(tabId).catch(() => null);
  if (!now || videoUrl(now.url ?? "") !== url) return;  // the tab moved on while we were asking
  if (res.state === "done") badge(tabId, "ok", "已经在 Happy English 里了");
  else if (res.state === "busy") badge(tabId, "ok", "Happy English 正在处理这个视频");
  else badge(tabId, "none");
}

async function toast(tab, text, kind, link) {
  badge(tab.id, kind, text);
  try {
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: showToast, args: [text, kind, link ?? null] });
  } catch {
    // pages an extension can't touch (chrome://, the web store): the badge and tooltip carry the message
  }
}

const ERRORS = {
  exists: "这个视频已经在 Happy English 里了",
  "already queued": "这个视频已经在处理队列里了",
  "not a url": "这个地址加不了",
  "start failed": "Happy English 启动失败，看 native-host/server.log",
  "port busy": "8765 端口被别的程序占用了",
};

async function add(tab, raw) {
  const url = videoUrl(raw);
  if (!url) return toast(tab, "这个页面没有可以添加的视频", "err");
  await toast(tab, "正在加入 Happy English…", "busy");
  let res;
  try {
    res = await chrome.runtime.sendNativeMessage(HOST, { url });
  } catch (e) {
    return toast(tab, `连不上本机程序（先运行 native-host/install.ps1）：${e.message}`, "err");
  }
  // the ✓ stays for as long as the tab shows the video that was added (a right-clicked link is another video)
  const here = videoUrl(tab.url ?? "") === url;
  const settle = (mark) => (here ? badge(tab.id, mark, mark === "ok" ? "已经在 Happy English 里了" : "") : refresh(tab.id));
  if (res.ok) {
    await toast(tab, res.started ? "已启动 Happy English 并加入队列" : "已加入 Happy English", "ok", PLAYER);
    return settle("ok");
  }
  const dup = res.error === "exists" || res.error === "already queued";
  await toast(tab, ERRORS[res.error] ?? `添加失败：${res.error}`, dup ? "ok" : "err", dup ? PLAYER : null);
  if (dup) settle("ok");
  else setTimeout(() => refresh(tab.id), 5000);
}

// ---- Learning layer: the content script on a supported site reaches the local server through here,
// because a page on another site may not call 127.0.0.1 itself.
// The sites that have one: where they live, and which of their pages is a page where something plays.
// On amazon.de the player opens over the detail page without changing the address, so every video page
// (/gp/video/..., also with a language prefix like /-/en/) counts; the rest of amazon.de does not.
const AMAZON_VIDEO = /^https:\/\/www\.amazon\.de\/(-\/[a-z]{2}\/)?gp\/video\//;
const SITES = [
  { watch: url => url.startsWith("https://www.netflix.com/watch/"), on: url => url.startsWith("https://www.netflix.com/") },
  // the content scripts run only on these video paths, so only tabs there may call the server
  { watch: url => AMAZON_VIDEO.test(url), on: url => AMAZON_VIDEO.test(url) },
  // on YouTube the button keeps adding the video to the library (the H key switches the overlay), so no
  // page of it counts as a watch page here
  { watch: () => false, on: url => url.startsWith("https://www.youtube.com/") },
];
const onSite = url => SITES.some(s => s.on(url ?? ""));
const STREAM_API = ["/api/stream/open", "/api/stream/sync", "/api/words/vote"];

async function callServer(path, body) {
  const res = await fetch(PLAYER.slice(0, -1) + path, {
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

// On a watch page of a supported site the button switches the overlay on and off; there is no video to add there.
chrome.action.onClicked.addListener((tab) => {
  if (SITES.some(s => s.watch(tab.url ?? ""))) {
    chrome.tabs.sendMessage(tab.id, { hel: "toggle" }).catch(() => {});
    return;
  }
  add(tab, tab.url ?? "");
});

// keep each tab's mark in step with the video it shows (YouTube changes videos without reloading the page)
chrome.tabs.onUpdated.addListener((tabId, change) => {
  if (change.url) refresh(tabId);
});
const refreshAll = async () => (await chrome.tabs.query({ url: "*://*.youtube.com/*" })).forEach((t) => refresh(t.id));
chrome.runtime.onStartup.addListener(refreshAll);

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() =>
    chrome.contextMenus.create({ id: "add", title: "加入 Happy English", contexts: ["page", "link", "video"] }));
  refreshAll();
});
chrome.contextMenus.onClicked.addListener((info, tab) => add(tab, info.linkUrl || info.pageUrl || ""));
