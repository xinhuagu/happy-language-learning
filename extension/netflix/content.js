// Netflix mode, the half that runs as the extension (isolated world): talks to the page script over
// window messages and to the local Happy English server through the background page.
(() => {
  const pending = new Map();
  let nextId = 1;

  // ask the page script (page.js); resolves with its reply, or { ok: false } when none comes
  function page(cmd, extra = {}, timeout = 45000) {
    return new Promise(resolve => {
      const id = nextId++;
      pending.set(id, resolve);
      window.postMessage({ hel: "content", id, cmd, ...extra }, location.origin);
      setTimeout(() => { if (pending.delete(id)) resolve({ ok: false, error: "timeout" }); }, timeout);
    });
  }

  // call the local server; { ok: false } when it cannot be reached or the extension was reloaded under us
  async function api(path, body) {
    try {
      return (await chrome.runtime.sendMessage({ hel: "api", path, body })) || { ok: false, error: "offline" };
    } catch {
      return { ok: false, error: "offline" };
    }
  }

  window.addEventListener("message", async e => {
    const d = e.data;
    if (e.source !== window || !d) return;
    if (d.hel === "page" && pending.has(d.id)) {
      pending.get(d.id)(d);
      pending.delete(d.id);
    } else if (d.hel === "dev") {
      // DEV ONLY (removed before release): lets a script in the page drive the extension while it is built
      if (d.cmd === "api") window.postMessage({ hel: "dev-result", result: await api(d.path, d.body) }, location.origin);
      else if (d.cmd === "reload") chrome.runtime.sendMessage({ hel: "reload" }).catch(() => {});
    }
  });
})();
