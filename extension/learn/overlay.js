// Draws the subtitle lines and the word list over the player. It only draws what it is
// given; which line and which word are current is decided by the controller (controller.js).
(() => {
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };

  // one thumb for both marks: the "too easy" button shows it turned upside down (Material "thumb up", Apache 2.0)
  const THUMB = "M1 21h4V9H1v12zm22-11c0-1.1-.9-2-2-2h-6.31l.95-4.57.03-.32c0-.41-.17-.79-.44-1.06L14.17 1 7.59 7.59C7.22 7.95 7 8.45 7 9v10c0 1.1.9 2 2 2h9c.83 0 1.54-.5 1.84-1.22l3.02-7.05c.09-.23.14-.47.14-.73v-2z";
  const VOTES = [["up", "生词，挑得对（按 , ）"], ["down", "太简单（按 . ）"]];
  const MAX_DOTS = 8;  // a word that comes up more often gets a "+" after the eighth dot

  function voteButton(kind, title, ei) {
    const b = el("button", "hel-vote hel-vote-" + kind);
    b.type = "button";
    b.title = title;
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    svg.setAttribute("viewBox", "0 0 24 24");
    path.setAttribute("d", THUMB);
    svg.append(path);
    b.append(svg);
    b.addEventListener("click", e => {
      e.stopPropagation();  // not a click on the entry: that would jump to its example
      if (marks.onVote) marks.onVote(ei, kind);
    });
    return b;
  }

  let marks = { votes: {}, onVote: null };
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
      // The site may treat a click anywhere on the picture as play/pause, a double click as fullscreen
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
    const rough = data && data.cues === cues ? data.rough : HELCore.plainCase(cues);   // once per title
    data = { cues, lines, index, onEntryClick, rough };
    if (!root) return;
    parts.list.textContent = "";
    rows = index.entries.map((en, ei) => {
      const row = el("div", "hel-entry"), top = el("div", "hel-row"), dots = el("div", "hel-dots");
      const votes = el("span", "hel-votes"), buttons = {};
      for (const [kind, title] of VOTES) votes.append(buttons[kind] = voteButton(kind, title, ei));
      // Top right: one dot per time the word comes up in the episode (filled as they go by), instead of
      // a "×3" as on the player page. Bottom right: the viewer's marks.
      for (let k = 0; k < Math.min(en.count, MAX_DOTS); k++) dots.append(el("i"));
      if (en.count > MAX_DOTS) dots.append(el("b", "", "+"));
      top.append(el("span", "hel-head", en.head), dots);
      const mean = el("div", "hel-mean", en.zh), foot = el("div", "hel-foot");
      foot.append(mean, votes);
      row.append(top, el("div", "hel-ipa", [en.pos, en.ipa].filter(Boolean).join(" ")), foot);
      row.addEventListener("click", () => data.onEntryClick && data.onEntryClick(ei));
      parts.list.append(row);
      return { row, dots: [...dots.querySelectorAll("i")], mean, buttons, key: HELCore.wordKey(en.head) };
    });
    showVotes();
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
        HELCore.wordsFor(cue, lines[cueIndex], data.rough && data.rough[cueIndex]).forEach((w, i) => {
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

  // The viewer's marks, by lower-case word. An unmarked thumb is an outline; a set one is filled in.
  function setVotes(votes, onVote) {
    marks = { votes: votes || {}, onVote };
    showVotes();
  }

  function showVotes() {
    for (const r of rows)
      for (const [kind] of VOTES) r.buttons[kind].classList.toggle("hel-set", marks.votes[r.key] === kind);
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

  globalThis.HELOverlay = { mount, setIndex, setVotes, update, setNote, setFlags, toast, destroy, root: () => root };
})();
