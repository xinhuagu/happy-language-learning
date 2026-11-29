// Netflix mode: draws the subtitle lines and the word list over the player. It only draws what it is
// given; which line and which word are current is decided by the controller (content.js).
(() => {
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };

  let root = null, parts = null, rows = [];
  let data = { cues: [], lines: {}, index: { entries: [], hits: [], occ: [] }, onEntryClick: null };
  let shown = { cue: -2, hit: -2 };
  const flags = { zh: true, panel: true };

  function mount(container) {
    root = document.getElementById("hel-root");
    if (!root) {
      root = el("div");
      root.id = "hel-root";
      const mk = (tag, id, parent) => { const e = el(tag); e.id = id; parent.append(e); return e; };
      const subs = mk("div", "hel-subs", root), panel = mk("div", "hel-panel", root);
      const head = mk("div", "hel-phead", panel);
      parts = { en: mk("div", "hel-en", subs), zh: mk("div", "hel-zh", subs), total: mk("span", "hel-total", head),
                count: mk("span", "hel-count", head), note: mk("div", "hel-note", panel) };
      parts.scroll = mk("div", "hel-scroll", panel);
      parts.list = mk("div", "hel-list", parts.scroll);
      // Netflix treats a click anywhere on the picture as play/pause, a double click as fullscreen
      for (const type of ["click", "dblclick", "mousedown", "mouseup", "pointerdown", "pointerup"])
        panel.addEventListener(type, e => e.stopPropagation());
    }
    if (root.parentElement !== container) container.append(root);
    setFlags(flags);
    setIndex(data.cues, data.lines, data.index, data.onEntryClick);
  }

  // New word list. Lines keep arriving while the episode plays, so this runs with the list on screen:
  // the current entry is lit and in place again before the next frame, without the scroll animation.
  function setIndex(cues, lines, index, onEntryClick) {
    data = { cues, lines, index, onEntryClick };
    if (!root) return;
    parts.list.textContent = "";
    rows = index.entries.map((en, ei) => {
      const row = el("div", "hel-entry"), top = el("div", "hel-row"), dots = el("div", "hel-dots");
      top.append(el("span", "hel-head", en.head), el("span", "hel-times", "×" + en.count));
      if (en.count <= 8) for (let k = 0; k < en.count; k++) dots.append(el("i"));
      const mean = el("div", "hel-mean", en.zh);
      row.append(top, el("div", "hel-ipa", [en.pos, en.ipa].filter(Boolean).join(" ")), dots, mean);
      row.addEventListener("click", () => data.onEntryClick && data.onEntryClick(ei));
      parts.list.append(row);
      return { row, dots: [...dots.children], mean };
    });
    parts.total.textContent = `本集已标注 ${index.entries.length} 个词`;
    const { cue, hit } = shown;
    shown = { cue: -2, hit: -2 };
    parts.list.style.transition = "none";
    update(cue, hit);
    void parts.list.offsetHeight;  // settle the position before the animation is switched back on
    parts.list.style.transition = "";
  }

  // cueIndex: the line on screen (-1: none). hitIndex: the latest highlighted word reached (-1: none yet).
  function update(cueIndex, hitIndex) {
    if (!root) return;
    const { cues, lines, index } = data;
    if (cueIndex !== shown.cue) {
      shown.cue = cueIndex;
      const cue = cues[cueIndex];
      parts.en.textContent = "";
      parts.zh.textContent = cue ? HELCore.zhFor(cue, lines[cueIndex]) : "";
      if (cue) {
        const items = (lines[cueIndex] && lines[cueIndex].items) || [];
        cue.words.forEach((w, i) => {
          if (i) parts.en.append(" ");
          parts.en.append(items.some(it => i >= it.a && i <= it.b) ? el("span", "hel-hl", w) : w);
        });
      }
    }
    if (hitIndex !== shown.hit) {
      shown.hit = hitIndex;
      const h = index.hits[hitIndex];
      rows.forEach((r, ei) => {
        const on = !!h && h.e === ei;
        r.row.classList.toggle("hel-cur", on);
        const done = h ? index.occ[ei].filter(o => o.t <= h.t).length : 0;
        r.dots.forEach((dot, k) => dot.classList.toggle("hel-f", k < done));
        r.mean.textContent = on ? h.zh || index.entries[ei].zh : index.entries[ei].zh;  // the meaning in this line
      });
      parts.count.textContent = `${h ? h.seen + 1 : 0} / ${index.entries.length}`;
      let y = 0;
      if (h && rows[h.e]) {
        const r = rows[h.e].row;
        y = Math.max(0, r.offsetTop + r.offsetHeight / 2 - parts.scroll.clientHeight * 0.42);
      }
      parts.list.style.transform = `translateY(${-y}px)`;
    }
  }

  function setNote(text) {
    if (root) parts.note.textContent = text || "";
  }

  function setFlags({ zh, panel }) {
    flags.zh = zh;
    flags.panel = panel;
    if (!root) return;
    root.classList.toggle("hel-nozh", !zh);
    root.classList.toggle("hel-panel-on", panel);
    shown.hit = -2;  // the list has a size again once it is shown: place the current entry afresh
  }

  // a short message in the corner; lives outside the overlay so it can say that the overlay is gone
  function toast(text) {
    document.getElementById("hel-toast")?.remove();
    const box = el("div", "", text);
    box.id = "hel-toast";
    (document.fullscreenElement || document.body).append(box);
    setTimeout(() => box.remove(), 5000);
  }

  function destroy() {
    root?.remove();
    root = parts = null;
    rows = [];
    data = { cues: [], lines: {}, index: { entries: [], hits: [], occ: [] }, onEntryClick: null };
    shown = { cue: -2, hit: -2 };
  }

  globalThis.HELOverlay = { mount, setIndex, update, setNote, setFlags, toast, destroy, root: () => root };
})();
