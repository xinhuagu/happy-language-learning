# Netflix 模式 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 Chrome 的 Netflix 播放页上叠加 Happy English 的双语字幕、生词高亮和右侧词表，点开即看，标注在后台跟着播放进度补上。

**Architecture:** 现有扩展增加两个 Netflix 内容脚本：MAIN world 的 `page.js` 拦截播放器加载的 TTML 字幕并调用播放器接口；隔离环境的 `content.js` 画浮层、处理按键、每 2 秒经 `background.js` 向本机 `hel.py` 同步"我需要哪些行 / 哪些行好了"。服务端新模块 `netflix.py` 解析字幕、按行缓存、排批次调用 Claude；翻译和挑词的提示词与调用从 `hel.py` 抽到 `annotate.py`，两边共用。

**Tech Stack:** Python 3.12 标准库（`xml.etree`、`http.server`、`threading`）+ 现有 `claude` 命令行；Chrome MV3 扩展（纯 JS，无构建）；测试用 `uv run --with pytest pytest -q` 和 `node --test extension/netflix/`（Node 24）。

**Spec:** `docs/superpowers/specs/2026-11-29-netflix-mode-design.md`（执行者必须连同本计划一起读）

## Global Constraints

- 只支持 Chrome，只在路径以 `/watch/` 开头的 Netflix 页面工作。
- 出任何问题都退回原版 Netflix：移除浮层、恢复自带字幕，最多提示一次。扩展里任何一处异常都不能让 Netflix 的播放受影响。
- 跳转只用播放器的 `seek(ms)`，绝不写 `<video>.currentTime`。读时间可以读 `<video>.currentTime`。
- `setTimedTextTrack()` 会改掉 Netflix 记住的字幕偏好。临时切换后必须切回，并先写恢复记录（Task 7）。
- 不下载视频，不碰版权保护。Netflix 的字幕文本不进仓库：测试样本一律自己编。
- Claude 拒绝的段落不换法子重问；那些行记为已处理、无标注。
- 扩展 ID 固定为 `ejplffnkhjbhhckfgadbaknkpdapknmp`；本机服务固定 `http://127.0.0.1:8765`。
- 样式、配色、字体与 `web/index.html` 播放页一致（高亮色 `#e0a070`，字体变量 `--en` / `--zh` 原样照搬）。
- 界面文字用中文；代码注释用英文，风格同现有文件（解释"为什么"，不解释"做了什么"）。
- 现有功能（片库页、`hel.py add`、"加入 Happy English"按钮）行为不变。
- 重启本机服务前先看 `GET /api/jobs`：有 `queued` / `running` 的任务就先问使用者。
- 在使用者的 Netflix 上试验：先记下播放进度和字幕语言，结束后恢复并暂停；用"继续观看"里已有的片子。
- 每个任务结束提交一次，提交信息风格同 `git log`（英文、一句话说清做了什么），结尾加 `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`。

## Review Focus

1. **不刷新页面换集**：上一集或预取的下一集的字幕，绝不能显示在新一集上，也不能存进新一集的缓存。→ Task 6 `chooseCapture` / `latestCapture` 的测试，Task 10 第 6 步实测。
2. **临时切换字幕途中页面被关掉**：使用者的字幕偏好（包括"关闭"）下次进入时要恢复。→ Task 6 `restoreTarget` 的测试，Task 7 第 5 步实测。
3. **看到一半本机服务重启**：序号归零后扩展不能丢行或卡住。→ Task 3 `test_since_ahead_of_seq_returns_everything`、`test_loads_from_disk_after_restart`。
4. **来回快速拖进度**：离开的区间不再排队，同时进行的 Claude 调用不超过 3 个。→ Task 3 `test_new_range_replaces_queue`、`test_in_flight_never_exceeds_workers`。
5. **在 Netflix 搜索框里打字或按 Ctrl+R**：按键不能被吞掉。→ Task 6 `handlesKey` 的测试。

---

### Task 1: 把翻译和挑词的核心抽到 `annotate.py`

**Files:**
- Create: `annotate.py`, `tests/test_annotate.py`
- Modify: `hel.py:225-353`（移走的部分）, `pyproject.toml`

**Interfaces:**
- Produces（`annotate.py`）:
  - `SYSTEM: str`、`REFERENCE: str`（YouTube 那段，原样）、`EMPTY_DIR: str`
  - `ASR_NOTE = "语音识别所得，个别词可能识别有误，请按上下文理解"`，`OFFICIAL_NOTE = "官方字幕"`
  - `class Declined(Exception)`
  - `call_claude(prompt: str, model: str) -> dict`（原样移动，包括找不到 `claude` 时 `sys.exit`）
  - `norm(tok: str) -> str`，`locate(words: list[str], text: str) -> tuple[int, int] | None`（原样移动）
  - `build_prompt(title: str, cues: list[dict], start: int, count: int, reference: str = "", note: str = ASR_NOTE) -> str`
  - `annotate_lines(cues: list[dict], start: int, count: int, title: str, model: str, reference: str = "", note: str = ASR_NOTE) -> dict[int, dict]`
- `hel.py` 保留 `annotate_chunk(k, cues, start, title, model, cache_dir, ref=None)` 的签名和行为；`heard` 的计算挪进它里面，再把 `REFERENCE.format(ref=heard)`（没有则 `""`）传给 `annotate_lines`。`retime`、`assemble` 留在 `hel.py`。

- [ ] **Step 1: 配置 pytest 路径。** 在 `pyproject.toml` 末尾加：

```toml
[tool.pytest.ini_options]
pythonpath = [".", "native-host"]
testpaths = ["tests"]
```

- [ ] **Step 2: 写失败的测试** `tests/test_annotate.py`

```python
import pytest
import annotate

CUES = [{"s": i, "e": i + 1, "words": f"line number {i}".split()} for i in range(10)]

def test_locate_ignores_case_and_punctuation():
    assert annotate.locate(["Call", "it", "off,", "now"], "call it off") == (0, 2)
    assert annotate.locate(["hello"], "bye") is None

def test_build_prompt():
    p = annotate.build_prompt("T", CUES, 5, 2, reference="REF", note=annotate.OFFICIAL_NOTE)
    assert "视频：《T》" in p and "（官方字幕）" in p
    assert "[5] line number 5\n[6] line number 6" in p and "[7]" not in p
    assert "line number 2\nline number 3\nline number 4" in p      # three lines of context
    assert p.rstrip().endswith("REF")
    assert "语音识别所得" in annotate.build_prompt("T", CUES, 0, 1)   # default note; no context at line 0
    assert "前文" not in annotate.build_prompt("T", CUES, 0, 1)

def test_annotate_lines_keeps_the_most_complete_reply(monkeypatch):
    replies = iter([{"cues": [{"i": 5, "zh": "a", "items": []}]},
                    {"cues": [{"i": 5, "zh": "a", "items": []}, {"i": 6, "zh": "b", "items": []}, {"i": 99, "zh": "x"}]}])
    monkeypatch.setattr(annotate, "call_claude", lambda prompt, model: next(replies))
    assert sorted(annotate.annotate_lines(CUES, 5, 2, "T", "sonnet")) == [5, 6]

def test_annotate_lines_declined_twice_raises(monkeypatch):
    calls = []
    def decline(prompt, model):
        calls.append(1)
        raise annotate.Declined("no")
    monkeypatch.setattr(annotate, "call_claude", decline)
    with pytest.raises(annotate.Declined):
        annotate.annotate_lines(CUES, 0, 2, "T", "sonnet")
    assert len(calls) == 2

def test_hel_still_exposes_its_pipeline():
    import hel
    assert callable(hel.annotate_chunk) and callable(hel.assemble) and hel.locate is annotate.locate
```

- [ ] **Step 3: 运行，确认失败。** `uv run --with pytest pytest -q` → `ModuleNotFoundError: No module named 'annotate'`

- [ ] **Step 4: 实现。** 把 `SYSTEM`、`PROMPT`、`REFERENCE`、`EMPTY_DIR`、`Declined`、`call_claude`、`annotate_lines`、`norm`、`locate` 从 `hel.py` 移到 `annotate.py`，`hel.py` 用 `from annotate import …` 引回。`PROMPT` 第一行里括号中的说明换成 `{note}`，其余文字一个字不改；`build_prompt` 就是原来 `annotate_lines` 里拼 `lines`、`context`（前 3 行）和 `PROMPT.format(...)` 的那部分。

- [ ] **Step 5: 运行，确认通过，并确认命令行没坏。** `uv run --with pytest pytest -q` → 5 passed；`uv run hel.py list` → 照常列出片库，没有报错。

- [ ] **Step 6: 提交。** `git add annotate.py hel.py pyproject.toml tests/test_annotate.py`

---

### Task 2: `netflix.py` —— 解析 TTML、整理字幕行

**Files:**
- Create: `netflix.py`, `tests/test_netflix_cues.py`

**Interfaces:**
- Produces:
  - `parse_ttml(xml: str) -> list[dict]`：`[{"s": float, "e": float, "text": str}]`，秒、保留 2 位小数，按 `s` 排序。`<br/>` 变空格，嵌套标签只取文字，空白合并。时间支持 `"…t"`（除以根元素的 `ttp:tickRate`，缺省 10000000）和 `hh:mm:ss.fff`。不是 TTML、XML 无效、或文本里出现 `<!DOCTYPE` / `<!ENTITY` 时抛 `ValueError`。
  - `english_cues(raw: list[dict]) -> list[dict]`：`[{"s", "e", "words": list[str], "wt": list[float]}]`。清理规则与 `hel.srt_cues` 相同：去掉 `[…]`，`♪` 换成空格，清理后不含英文字母的行丢弃；`wt` 按词长在 `[s, e)` 内均分（同 `srt_cues` 的算法）。
  - `fallback_zh(en: list[dict], zh: list[dict]) -> list[str]`：每条英文行对应时间重叠最长的那条中文的 `text`；没有重叠的给 `""`。

- [ ] **Step 1: 写失败的测试** `tests/test_netflix_cues.py`

```python
import pytest
import netflix

TTML = '''<?xml version="1.0" encoding="utf-8"?>
<tt xmlns="http://www.w3.org/ns/ttml" xmlns:ttp="http://www.w3.org/ns/ttml#parameter" ttp:tickRate="10000000" xml:lang="en">
<body><div>
<p begin="90000000t" end="100000000t">- Really?  - Yes.</p>
<p begin="10000000t" end="25000000t">[door creaks]</p>
<p begin="30000000t" end="50000000t">Tom &amp; I can't<br/>call it <span>off</span> now.</p>
<p begin="00:00:06.500" end="00:00:08.000">♪ la la ♪</p>
</div></body></tt>'''

def test_parse_ttml():
    raw = netflix.parse_ttml(TTML)
    assert [c["s"] for c in raw] == [1.0, 3.0, 6.5, 9.0]
    assert raw[1] == {"s": 3.0, "e": 5.0, "text": "Tom & I can't call it off now."}

@pytest.mark.parametrize("bad", ["not xml", "<html></html>", '<!DOCTYPE tt [<!ENTITY a "b">]><tt/>'])
def test_parse_ttml_rejects(bad):
    with pytest.raises(ValueError):
        netflix.parse_ttml(bad)

def test_english_cues_drop_descriptions_and_time_words():
    cues = netflix.english_cues(netflix.parse_ttml(TTML))
    assert [c["s"] for c in cues] == [3.0, 6.5, 9.0]
    assert cues[0]["words"] == ["Tom", "&", "I", "can't", "call", "it", "off", "now."]
    assert cues[1]["words"] == ["la", "la"] and cues[2]["words"] == ["-", "Really?", "-", "Yes."]
    wt = cues[0]["wt"]
    assert wt[0] == 3.0 and wt == sorted(wt) and wt[-1] < 5.0 and len(wt) == 8

def test_fallback_zh_takes_the_longest_overlap():
    en = [{"s": 3.0, "e": 5.0}, {"s": 6.5, "e": 8.0}, {"s": 20.0, "e": 21.0}]
    zh = [{"s": 2.0, "e": 3.2, "text": "前"}, {"s": 3.1, "e": 5.0, "text": "中"}, {"s": 6.0, "e": 9.0, "text": "后"}]
    assert netflix.fallback_zh(en, zh) == ["中", "后", ""]
```

- [ ] **Step 2: 运行，确认失败。** `uv run --with pytest pytest -q tests/test_netflix_cues.py` → `No module named 'netflix'`
- [ ] **Step 3: 实现这三个函数**，用 `xml.etree.ElementTree`，按本地名（忽略命名空间）找 `p` 和 `br`。
- [ ] **Step 4: 运行，确认通过。** 同上命令 → 全部通过。
- [ ] **Step 5: 提交。** `git add netflix.py tests/test_netflix_cues.py`

---

### Task 3: `netflix.py` —— `Store`：登记一集、排批次、按行缓存

**Files:**
- Modify: `netflix.py`
- Create: `tests/test_netflix_store.py`

**Interfaces:**
- Consumes: `annotate.annotate_lines`、`annotate.locate`、`annotate.Declined`、`annotate.OFFICIAL_NOTE`；Task 2 的三个函数。
- Produces:
  - 常量 `FIRST_BATCH = 12`、`BATCH = 30`、`WORKERS = 3`、`MAX_RANGE = 400`、`BACKOFF = (30, 60, 120, 300, 600)`（秒）
  - `ZH_REFERENCE: str`（文字见 Step 3）
  - `class Store(data_dir: Path, annotate=annotate.annotate_lines, model: str = "sonnet", workers: int = WORKERS, run=None, clock=time.monotonic)`
    - `run(fn)`：提交一个无参任务；缺省用 `ThreadPoolExecutor(workers).submit`。测试传 `jobs.append`，自己逐个执行。
  - `Store.open(vid: str, title: str, en_ttml: str, zh_ttml: str | None) -> dict`：返回 `{"cues": [{"s","e","words","wt","nz"}], "lines": [行记录…], "seq": int}`。没有英文对白行时抛 `ValueError("no english")`。
  - `Store.sync(vid: str, start: int, end: int, since: int) -> dict | None`：返回 `{"seq": int, "lines": [行记录…], "error": None | "claude"}`；`vid` 不在内存也不在磁盘时返回 `None`。
  - 行记录：`{"i": int, "zh": str, "items": [{"a": int, "b": int, "head": str, "pos": str, "ipa": str, "zh": str}]}`

**行为（测试以此为准）：**
- 磁盘：`data_dir/nf-<vid>/cues.json` = `{"title", "sha", "cues", "zh"}`（`sha` 是英文 TTML 的 sha1；`zh` 是解析后的中文行），`lines.json` = `{"<i>": 行记录}`。两个文件都先写临时文件再替换。再次 `open` 时 `sha` 相同就沿用 `lines.json`，不同就清空重来。
- 序号：每条完成的行拿到下一个序号（从磁盘载入的行也各拿一个）。`sync` 返回序号大于 `since` 的行；`since` 大于当前 `seq` 时返回全部。
- `sync` 把这一集的需求区间设为 `[start, min(end, 行数, start + MAX_RANGE))`，**丢掉之前排队但还没开始的批次**，再排新的：区间内未完成且不在处理中的行，按连续段从前往后切批；如果 `start` 这一行本身未完成且不在处理中，第一批是 `FIRST_BATCH` 行，其余每批 `BATCH` 行。所有视频合计同时处理的批次不超过 `workers`；一批结束后接着排下一批。挑批次在锁内做，调用 `run` 在锁外。
- 一批的处理：`annotate(cues, start, count, title, model, reference=…, note=OFFICIAL_NOTE)`。`reference` 是开始时间落在 `[这批第一行的 s − 2, 最后一行的 e + 2]` 内的中文行用 `\n` 连起来后套进 `ZH_REFERENCE`；没有中文时是 `""`。返回的每个 item 用 `locate(行的 words, item["text"])` 换成 `a`、`b`，找不到或没有 `head` 的丢弃。回复里缺的行记为 `zh: ""`、`items: []` 并算完成。
- `Declined`：这批所有行记为空并算完成。
- 其他异常和 `SystemExit`：这批的行回到未完成；连续失败次数加一；在 `clock() + BACKOFF[min(次数 − 1, 4)]` 之前不再开始任何批次；连续失败 ≥ 2 次时 `sync` 的 `error` 是 `"claude"`。任何一批成功就清零。

- [ ] **Step 1: 写失败的测试** `tests/test_netflix_store.py`。辅助函数：

```python
import annotate, netflix

def ttml(n, word="alpha"):
    ps = "".join(f'<p begin="{i * 2}0000000t" end="{i * 2 + 1}0000000t">w{i} {word} beta</p>' for i in range(n))
    return f'<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="en"><body><div>{ps}</div></body></tt>'

def make(tmp_path, fn=None, workers=3, now=None):
    calls, jobs = [], []
    def fake(cues, start, count, title, model, reference="", note=""):
        calls.append((start, count))
        if fn:
            return fn(cues, start, count, reference)
        return {i: {"i": i, "zh": f"译{i}", "items": [{"text": cues[i]["words"][0], "head": f"h{i}", "pos": "n.", "ipa": "/x/", "zh": "义"},
                                                      {"text": "not in line", "head": "x"}]} for i in range(start, start + count)}
    st = netflix.Store(tmp_path, annotate=fake, workers=workers, run=jobs.append, clock=now or (lambda: 0.0))
    return st, calls, jobs

def drain(jobs):
    while jobs:
        jobs.pop(0)()
```

测试与断言：

```python
def test_open_returns_cues_and_persists(tmp_path):
    st, _, _ = make(tmp_path)
    r = st.open("123", "T", ttml(40), None)
    assert len(r["cues"]) == 40 and r["lines"] == [] and r["seq"] == 0
    assert set(r["cues"][0]) == {"s", "e", "words", "wt", "nz"} and (tmp_path / "nf-123" / "cues.json").is_file()

def test_first_batch_is_small_then_thirty(tmp_path):
    st, calls, jobs = make(tmp_path); st.open("123", "T", ttml(100), None)
    st.sync("123", 0, 100, 0); assert len(jobs) == 3
    drain(jobs); assert calls == [(0, 12), (12, 30), (42, 30), (72, 28)]

def test_items_are_located_and_unlocatable_dropped(tmp_path):
    st, _, jobs = make(tmp_path); st.open("123", "T", ttml(5), None); st.sync("123", 0, 5, 0); drain(jobs)
    line = st.sync("123", 0, 5, 0)["lines"][0]
    assert line == {"i": 0, "zh": "译0", "items": [{"a": 0, "b": 0, "head": "h0", "pos": "n.", "ipa": "/x/", "zh": "义"}]}

def test_done_lines_are_never_asked_again(tmp_path):                      # spec acceptance 5
    st, calls, jobs = make(tmp_path); st.open("123", "T", ttml(100), None); st.sync("123", 0, 100, 0); drain(jobs)
    st.sync("123", 0, 100, 0); assert jobs == []
    st2, calls2, jobs2 = make(tmp_path)
    assert len(st2.open("123", "T", ttml(100), None)["lines"]) == 100
    st2.sync("123", 0, 100, 0); assert jobs2 == [] and calls2 == []

def test_new_range_replaces_queue(tmp_path):                             # Review Focus 4
    st, calls, jobs = make(tmp_path, workers=1); st.open("123", "T", ttml(300), None)
    st.sync("123", 0, 100, 0); st.sync("123", 200, 260, 0); drain(jobs)
    assert calls == [(0, 12), (200, 12), (212, 30), (242, 18)]

def test_in_flight_never_exceeds_workers(tmp_path):                      # Review Focus 4
    st, _, jobs = make(tmp_path); st.open("123", "T", ttml(300), None)
    for start in (0, 100, 200, 50):
        st.sync("123", start, start + 90, 0)
    assert len(jobs) == 3

def test_sync_returns_only_newer_lines(tmp_path):
    st, _, jobs = make(tmp_path); st.open("123", "T", ttml(100), None); st.sync("123", 0, 100, 0)
    jobs.pop(0)(); r = st.sync("123", 0, 100, 0)
    assert r["seq"] == 12 and len(r["lines"]) == 12 and st.sync("123", 0, 100, 12)["lines"] == []

def test_since_ahead_of_seq_returns_everything(tmp_path):                # Review Focus 3
    st, _, jobs = make(tmp_path); st.open("123", "T", ttml(20), None); st.sync("123", 0, 20, 0); drain(jobs)
    assert len(st.sync("123", 0, 20, 9999)["lines"]) == 20

def test_loads_from_disk_after_restart(tmp_path):                        # Review Focus 3
    st, _, jobs = make(tmp_path); st.open("123", "T", ttml(20), None); st.sync("123", 0, 20, 0); drain(jobs)
    st2, _, _ = make(tmp_path)
    assert len(st2.sync("123", 0, 20, 0)["lines"]) == 20 and st2.sync("999", 0, 1, 0) is None

def test_different_english_resets(tmp_path):
    st, _, jobs = make(tmp_path); st.open("123", "T", ttml(20), None); st.sync("123", 0, 20, 0); drain(jobs)
    assert st.open("123", "T", ttml(20, word="gamma"), None)["lines"] == []

def test_declined_lines_are_done_and_empty(tmp_path):
    def decline(*a): raise annotate.Declined("no")
    st, calls, jobs = make(tmp_path, fn=decline); st.open("123", "T", ttml(12), None); st.sync("123", 0, 12, 0); drain(jobs)
    r = st.sync("123", 0, 12, 0)
    assert [l["zh"] for l in r["lines"]] == [""] * 12 and r["error"] is None and jobs == [] and len(calls) == 1

def test_failures_back_off_then_recover(tmp_path):
    t = [0.0]; fail = [True]
    def flaky(cues, start, count, ref):
        if fail[0]: raise RuntimeError("usage limit")
        return {i: {"i": i, "zh": "好", "items": []} for i in range(start, start + count)}
    st, calls, jobs = make(tmp_path, fn=flaky, workers=1, now=lambda: t[0]); st.open("123", "T", ttml(12), None)
    st.sync("123", 0, 12, 0); drain(jobs)
    assert st.sync("123", 0, 12, 0)["error"] is None and jobs == []       # one failure: quiet, waiting 30 s
    t[0] = 31; st.sync("123", 0, 12, 0); drain(jobs)
    assert st.sync("123", 0, 12, 0)["error"] == "claude" and jobs == []   # two in a row: say so, wait 60 s
    t[0] = 92; fail[0] = False; st.sync("123", 0, 12, 0); drain(jobs)
    r = st.sync("123", 0, 12, 0)
    assert r["error"] is None and len(r["lines"]) == 12 and len(calls) == 3

def test_system_exit_counts_as_failure(tmp_path):
    def gone(*a): raise SystemExit("claude CLI not found")
    st, _, jobs = make(tmp_path, fn=gone); st.open("123", "T", ttml(12), None); st.sync("123", 0, 12, 0); drain(jobs)
    assert st.sync("123", 0, 12, 0)["lines"] == []

def test_reference_carries_the_chinese_for_the_same_stretch(tmp_path):
    seen = []
    def spy(cues, start, count, ref):
        seen.append(ref); return {}
    zh = ('<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="zh-Hans"><body><div><p begin="0t" end="10000000t">你好</p>'
          '<p begin="9000000000t" end="9010000000t">很后面</p></div></body></tt>')
    st, _, jobs = make(tmp_path, fn=spy); st.open("123", "T", ttml(5), zh); st.sync("123", 0, 5, 0); drain(jobs)
    assert "你好" in seen[0] and "很后面" not in seen[0] and seen[0].startswith("\n参考译文")

def test_open_without_english_raises(tmp_path):
    st, _, _ = make(tmp_path)
    with __import__("pytest").raises(ValueError):
        st.open("123", "T", '<tt xmlns="http://www.w3.org/ns/ttml"><body><div><p begin="0t" end="1t">[music]</p></div></body></tt>', None)
```

- [ ] **Step 2: 运行，确认失败。** `uv run --with pytest pytest -q tests/test_netflix_store.py` → `AttributeError: module 'netflix' has no attribute 'Store'`

- [ ] **Step 3: 实现 `Store`。** 一把 `threading.Lock` 保护全部状态。`ZH_REFERENCE` 的文字固定为：

```python
ZH_REFERENCE = """
参考译文（Netflix 官方中文字幕在同一时间段的内容；它的断句和上面的英文行不是一一对应的）：
{ref}

请用它确定人名和专有名词的译法、称谓、语气和语境。译文仍然要逐行对应上面的英文行，不要照搬参考译文的断句。
"""
```

- [ ] **Step 4: 运行，确认通过。** `uv run --with pytest pytest -q` → 全部通过。
- [ ] **Step 5: 提交。** `git add netflix.py tests/test_netflix_store.py`

---

### Task 4: `hel.py` 的两个 Netflix 接口

**Files:**
- Modify: `hel.py`（`Handler.local_only`、`Handler.do_POST`、`cmd_serve`）
- Create: `tests/test_netflix_http.py`

**Interfaces:**
- Consumes: `netflix.Store`（Task 3）。
- Produces:
  - `hel.EXTENSION_ORIGIN = "chrome-extension://ejplffnkhjbhhckfgadbaknkpdapknmp"`，`hel.NETFLIX: netflix.Store | None`（`cmd_serve` 里设为 `netflix.Store(DATA)`）
  - `POST /api/netflix/open`，请求体 `{"id": "数字串", "title": str, "en": str, "zh": str | null}` → 200 + `Store.open` 的结果
  - `POST /api/netflix/sync`，请求体 `{"id", "start": int, "end": int, "since": int}` → 200 + `Store.sync` 的结果；视频未知 → 404 `{"error": "unknown"}`
  - 错误：`id` 不匹配 `\d{1,20}`、缺字段或类型不对、JSON 无效、`ValueError` → 400 `{"error": "bad request"}`；`Content-Length` 超过 8 MB → 413 `{"error": "too large"}`
  - `local_only(self, extension=False)`：`extension=True` 时来源还接受 `EXTENSION_ORIGIN`。只有这两个路径传 `True`；其他接口对扩展来源仍然 403。

- [ ] **Step 1: 写失败的测试** `tests/test_netflix_http.py`。夹具：`hel.NETFLIX = netflix.Store(tmp_path, annotate=…假函数…, run=lambda fn: fn())`，在线程里起 `ThreadingHTTPServer(("127.0.0.1", 0), hel.Handler)`，用 `urllib.request` 发请求（`ProxyHandler({})`）。辅助函数：`post(path, body, origin=None, host=None) -> (status, json)` 发 JSON；`post_raw(path, data: bytes, origin=None, content_length=None) -> (status, json)` 发原始字节，`content_length` 给了就只改这个请求头、不真的发那么多数据；`ttml(n)` 从 Task 3 的测试里复制一份。断言：

```python
EXT = "chrome-extension://ejplffnkhjbhhckfgadbaknkpdapknmp"
def test_roundtrip(server):
    s, r = post("/api/netflix/open", {"id": "123", "title": "T", "en": ttml(20), "zh": None}, origin=EXT)
    assert s == 200 and len(r["cues"]) == 20
    s, r = post("/api/netflix/sync", {"id": "123", "start": 0, "end": 20, "since": 0}, origin=EXT)
    assert s == 200 and r["error"] is None
    s, r = post("/api/netflix/sync", {"id": "123", "start": 0, "end": 20, "since": 0}, origin=EXT)
    assert len(r["lines"]) == 20
def test_origin_rules(server):
    body = {"id": "123", "start": 0, "end": 1, "since": 0}
    assert post("/api/netflix/sync", body, origin="https://www.netflix.com")[0] == 403
    assert post("/api/netflix/sync", body, origin=EXT, host="evil.example")[0] == 403
    assert post("/api/add", {"url": "https://example.com/v"}, origin=EXT)[0] == 403      # extension origin only on Netflix paths
    assert post("/api/netflix/sync", {"id": "999", "start": 0, "end": 1, "since": 0})[0] == 404   # no Origin header: local tool
def test_bad_requests(server):
    for body in ({"id": "../x", "title": "T", "en": ttml(2)}, {"id": "1", "title": "T"}, {"id": "1", "title": "T", "en": "not xml"}):
        assert post("/api/netflix/open", body, origin=EXT) == (400, {"error": "bad request"})
    assert post("/api/netflix/sync", {"id": "1", "start": "a", "end": 1, "since": 0}, origin=EXT)[0] == 400
    assert post_raw("/api/netflix/open", b"{", origin=EXT)[0] == 400
    assert post_raw("/api/netflix/open", b"x", origin=EXT, content_length=9 * 2**20)[0] == 413
```

- [ ] **Step 2: 运行，确认失败。** `uv run --with pytest pytest -q tests/test_netflix_http.py` → 404 / AttributeError。
- [ ] **Step 3: 实现。** Netflix 路径在 `do_POST` 里先于现有逻辑分流，现有接口的代码路径不动。
- [ ] **Step 4: 运行，确认通过。** `uv run --with pytest pytest -q` → 全部通过。
- [ ] **Step 5: 提交。** `git add hel.py tests/test_netflix_http.py`

---

### Task 5: native host 增加"确保本机程序在运行"

**Files:**
- Modify: `native-host/host.py`（`handle`）
- Create: `tests/test_host.py`

**Interfaces:**
- Produces: `ensure_server() -> dict`：`{"ok": True, "started": bool}`、`{"ok": False, "error": "port busy"}` 或 `{"ok": False, "error": "start failed"}`（等待上限仍是 40 秒）。`handle({"ensure": True})` 直接返回它。`handle({"url": …})` 改为调用它，对外行为不变。

- [ ] **Step 1: 写失败的测试** `tests/test_host.py`

```python
import host

def test_ensure_when_up(monkeypatch):
    monkeypatch.setattr(host, "server_state", lambda: "up")
    assert host.handle({"ensure": True}) == {"ok": True, "started": False}

def test_ensure_starts_when_down(monkeypatch):
    states = iter(["down", "down", "up"]); started = []
    monkeypatch.setattr(host, "server_state", lambda: next(states))
    monkeypatch.setattr(host, "start_server", lambda: started.append(1))
    monkeypatch.setattr(host.time, "sleep", lambda s: None)
    assert host.handle({"ensure": True}) == {"ok": True, "started": True} and started == [1]

def test_ensure_port_busy(monkeypatch):
    monkeypatch.setattr(host, "server_state", lambda: "other")
    assert host.handle({"ensure": True}) == {"ok": False, "error": "port busy"}
    assert host.handle({"url": "https://example.com/v"}) == {"ok": False, "error": "port busy"}
```

- [ ] **Step 2: 运行，确认失败。** `uv run --with pytest pytest -q tests/test_host.py` → `KeyError`/断言失败。
- [ ] **Step 3: 实现 `ensure_server()`**，把 `handle` 里现有的启动逻辑挪进去。
- [ ] **Step 4: 运行，确认通过。** `uv run --with pytest pytest -q` → 全部通过。
- [ ] **Step 5: 提交。** `git add native-host/host.py tests/test_host.py`

---

### Task 6: 扩展里的纯逻辑 `extension/netflix/core.js`

**Files:**
- Create: `extension/netflix/core.js`, `extension/netflix/core.test.js`

**Interfaces:**
- Produces: 全部挂在 `globalThis.HELCore` 上；文件末尾 `if (typeof module !== "undefined") module.exports = HELCore;`。不碰 DOM、不碰 `chrome.*`，MAIN world 和隔离环境都能加载。
  - `pickTracks(list) -> {en, zh}`：从播放器的轨道列表里选轨道对象（没有则 `null`）。排除 `isNoneTrack`、`isForcedNarrative`、`isImageBased`。英文：`bcp47` 是 `en` 或以 `en-` 开头，`rawTrackType === "SUBTITLES"` 优先于 `"CLOSEDCAPTIONS"`。中文：`zh-Hans` > `zh-Hant` > 其他 `zh` 开头。
  - `chooseCapture(captures, lang, seenAt) -> capture | null`：`captures` 是 `[{at, lang, text}]`；返回 `lang` 相同且 `at >= seenAt - 10000` 的**最早**一条。
  - `latestCapture(captures, lang, after) -> capture | null`：`lang` 相同且 `at > after` 的**最晚**一条。
  - `restoreTarget(record, list) -> track | null`：`record` 是 `{none: true}` 或 `{bcp47, rawTrackType}`。前者返回 `isNoneTrack` 的轨道；后者先找两项都相同的，再找 `bcp47` 相同的。
  - `cueAt(cues, t) -> number`：最后一条 `s <= t` 的行；`t > e + 0.8` 时返回 `-1`（同 `web/index.html` 的 `update()`）。
  - `wantRange(cues, t, ahead = 600) -> [start, end]`：`start` 是第一条 `e >= t` 的行，`end` 是最后一条 `s <= t + ahead` 的行的下标加一；没有可要的行时 `[0, 0]`。
  - `jumpTarget(cues, t, dir) -> number`：秒；规则同 `web/index.html` 的 `jump()`（往回时，已进入本句超过 1.5 秒就回到本句开头）。
  - `zhFor(cue, line) -> string`：`line && line.zh ? line.zh : cue.nz`。
  - `mergeLines(lines, incoming) -> boolean`：把行记录数组并进以行号为键的对象，有变化返回 `true`。
  - `buildIndex(cues, lines) -> {entries, hits, occ}`：`entries` 是 `[{head, pos, ipa, zh, count}]`，按首次出现时间排序，键是 `head.toLowerCase()`；`hits` 按 `t` 排序，每条 `{t, e, n, c, zh, seen}`（含义同 `web/index.html` 的 `player()`，`t = cues[c].wt[item.a]`）；`occ[e]` 是该词条的全部 `hits`。
  - `nextOccurrence(hitsOfEntry, cues, t) -> hit | undefined`：`cues[h.c].s > t + 0.05` 的第一条，否则第一条。
  - `handlesKey(e) -> "replay" | "prev" | "next" | "zh" | "panel" | "toggle" | null`：`e` 是 `{key, ctrlKey, altKey, metaKey, target}`。`r/a/d/c/l/h`（不分大小写）依次对应；带 Ctrl/Alt/Meta，或 `target` 是 `INPUT`、`TEXTAREA`、`SELECT`、`isContentEditable` 时返回 `null`。

- [ ] **Step 1: 写失败的测试** `extension/netflix/core.test.js`（`node:test` + `node:assert/strict`）。每个函数至少一条，下面这些必须有：

```js
const C = require("./core.js");
const cues = [0, 10, 20, 30].map((s, i) => ({ s, e: s + 4, words: ["w" + i, "x", "y"], wt: [s, s + 1, s + 2], nz: "原" + i }));

test("pickTracks prefers plain subtitles and Simplified Chinese", () => {
  const t = (bcp47, raw, extra = {}) => ({ bcp47, rawTrackType: raw, isNoneTrack: false, isForcedNarrative: false, isImageBased: false, ...extra });
  const list = [t(null, "SUBTITLES", { isNoneTrack: true }), t("en", "CLOSEDCAPTIONS"), t("en", "SUBTITLES"), t("zh-Hant", "SUBTITLES"), t("zh-Hans", "SUBTITLES"), t("en", "SUBTITLES", { isForcedNarrative: true })];
  const p = C.pickTracks(list);
  assert.equal(p.en, list[2]); assert.equal(p.zh, list[4]);
  assert.deepEqual(C.pickTracks([list[0]]), { en: null, zh: null });
});
test("captures from the previous episode are never chosen", () => {          // Review Focus 1
  const caps = [{ at: 1000, lang: "en", text: "old" }, { at: 60000, lang: "en", text: "new" }, { at: 61000, lang: "en", text: "later" }];
  assert.equal(C.chooseCapture(caps, "en", 65000).text, "new");
  assert.equal(C.chooseCapture(caps, "en", 500000), null);
  assert.equal(C.chooseCapture(caps, "zh-Hans", 65000), null);
  assert.equal(C.latestCapture(caps, "en", 1000).text, "later");
  assert.equal(C.latestCapture(caps, "en", 61000), null);
});
test("restoreTarget finds the user's own choice, including off", () => {      // Review Focus 2
  const none = { isNoneTrack: true, bcp47: null }, cc = { bcp47: "en", rawTrackType: "CLOSEDCAPTIONS" }, zh = { bcp47: "zh-Hans", rawTrackType: "SUBTITLES" };
  assert.equal(C.restoreTarget({ none: true }, [none, cc, zh]), none);
  assert.equal(C.restoreTarget({ bcp47: "zh-Hans", rawTrackType: "SUBTITLES" }, [none, cc, zh]), zh);
  assert.equal(C.restoreTarget({ bcp47: "en", rawTrackType: "SUBTITLES" }, [none, cc, zh]), cc);
  assert.equal(C.restoreTarget({ bcp47: "ko", rawTrackType: "SUBTITLES" }, [none, cc, zh]), null);
});
test("cueAt, wantRange, jumpTarget", () => {
  assert.equal(C.cueAt(cues, 12), 1); assert.equal(C.cueAt(cues, 14.5), 1); assert.equal(C.cueAt(cues, 15), -1); assert.equal(C.cueAt(cues, -1), -1);
  assert.deepEqual(C.wantRange(cues, 12, 10), [1, 3]); assert.deepEqual(C.wantRange(cues, 99, 10), [0, 0]);
  assert.equal(C.jumpTarget(cues, 12, 1), 20); assert.equal(C.jumpTarget(cues, 12, -1), 10); assert.equal(C.jumpTarget(cues, 10.5, -1), 0);
});
test("buildIndex orders entries by first appearance and counts occurrences", () => {
  const lines = {}; 
  assert.equal(C.mergeLines(lines, [{ i: 2, zh: "二", items: [{ a: 0, b: 0, head: "Late", pos: "n.", ipa: "", zh: "晚" }] },
                                    { i: 0, zh: "", items: [{ a: 1, b: 2, head: "early", pos: "v.", ipa: "", zh: "早" }, { a: 0, b: 0, head: "late", pos: "n.", ipa: "", zh: "晚" }] }]), true);
  assert.equal(C.mergeLines(lines, []), false);
  const { entries, hits, occ } = C.buildIndex(cues, lines);
  assert.deepEqual(entries.map(e => [e.head, e.count]), [["late", 2], ["early", 1]]);
  assert.deepEqual(hits.map(h => [h.t, h.e, h.n, h.c]), [[0, 0, 0, 0], [1, 1, 0, 0], [20, 0, 1, 2]]);
  assert.equal(occ[0].length, 2); assert.equal(hits[2].seen, 1);
  assert.equal(C.nextOccurrence(occ[0], cues, 5).c, 2); assert.equal(C.nextOccurrence(occ[0], cues, 25).c, 0);
  assert.equal(C.zhFor(cues[0], lines[0]), "原0"); assert.equal(C.zhFor(cues[2], lines[2]), "二"); assert.equal(C.zhFor(cues[1], undefined), "原1");
});
test("keys are left alone while typing or with modifiers", () => {             // Review Focus 5
  const k = (key, extra = {}) => C.handlesKey({ key, ctrlKey: false, altKey: false, metaKey: false, target: { tagName: "DIV" }, ...extra });
  assert.deepEqual(["r", "A", "d", "c", "L", "h"].map(x => k(x)), ["replay", "prev", "next", "zh", "panel", "toggle"]);
  assert.equal(k("r", { ctrlKey: true }), null); assert.equal(k("a", { target: { tagName: "INPUT" } }), null);
  assert.equal(k("a", { target: { tagName: "DIV", isContentEditable: true } }), null); assert.equal(k(" "), null); assert.equal(k("ArrowLeft"), null);
});
```

- [ ] **Step 2: 运行，确认失败。** `node --test extension/netflix/` → `Cannot find module './core.js'`
- [ ] **Step 3: 实现 `core.js`。** 词条首字母大小写取首次出现时的 `head`。
- [ ] **Step 4: 运行，确认通过。** `node --test extension/netflix/` → 全部通过。
- [ ] **Step 5: 提交。** `git add extension/netflix/core.js extension/netflix/core.test.js`

---

### Task 7: 页面桥 `page.js`、`background.js` 转发、清单 —— 检查点 A

**Files:**
- Create: `extension/netflix/page.js`, `extension/netflix/content.js`（本任务只放桥接和调试入口）
- Modify: `extension/manifest.json`, `extension/background.js`

**Interfaces:**
- Consumes: `HELCore.pickTracks / chooseCapture / latestCapture / restoreTarget`；Task 4 的两个接口；Task 5 的 `{"ensure": true}`。
- Produces:
  - 清单：`"version": "0.3.0"`；`permissions` 加 `"storage"`；`"host_permissions": ["http://127.0.0.1:8765/*"]`；`content_scripts` 两项，`matches` 都是 `["https://www.netflix.com/*"]`：
    - `{"js": ["netflix/core.js", "netflix/page.js"], "run_at": "document_start", "world": "MAIN"}`
    - `{"js": ["netflix/core.js", "netflix/content.js"], "run_at": "document_idle"}`（Task 8、9 再往里加文件）
  - 页面消息（`window.postMessage`，只认 `event.source === window`）：
    - 隔离环境 → 页面：`{hel: "content", id, cmd: "tracks"}`、`{hel: "content", id, cmd: "seek", ms}`
    - 页面 → 隔离环境：`{hel: "page", id, ok: true, movieId: "数字串", title, en, zh}`（`zh` 可为 `null`）或 `{hel: "page", id, ok: false, error: "no-player" | "no-english" | "timeout"}`；`seek` 回 `{hel: "page", id, ok: true}`
    - 页面主动推送：`{hel: "page", event: "movie", movieId}`——当前播放的视频号变了就推（每 500 毫秒查一次；没有播放器时是 `null`）
  - 扩展消息（`chrome.runtime.sendMessage`）：
    - `{hel: "api", path: "/api/netflix/open" | "/api/netflix/sync", body}` → `{ok: true, status, data}`（收到了 HTTP 响应，不论状态码；`data` 是响应的 JSON）或 `{ok: false, error: "offline" | "port busy" | "start failed" | "bad path"}`
    - `{hel: "reload"}` → 调 `chrome.runtime.reload()`。**仅开发用，Task 10 删除。**
    - 后台 → 内容脚本：`chrome.tabs.sendMessage(tabId, {hel: "toggle"})`
  - `content.js` 暴露给页面调试用的入口（**仅开发用，Task 10 删除**）：收到 `window` 消息 `{hel: "dev", cmd: "api", path, body}` 时转给后台，把结果以 `{hel: "dev-result", result}` 发回；`{hel: "dev", cmd: "reload"}` 转成 `{hel: "reload"}`。

**`page.js` 的规则：**
- 最先做的事是包住 `XMLHttpRequest.prototype.open/send`：响应是文本且前 600 个字符里有 `<tt` 时，记一条 `{at: Date.now(), lang: <xml:lang>, text}`（最多保留 12 条）。钩子里的任何异常都吞掉，绝不影响原请求。
- 播放器的取法见 spec 第 3 节；取不到一律当作"没有播放器"，不抛异常。
- `tracks` 的流程：
  1. 最多等 15 秒，等到有 `isReady()` 的播放器；否则 `no-player`。`seenAt` 是 `page.js` 第一次看到这个视频号的时刻。
  2. 如果 `localStorage["hel-restore-track"]` 存在：按 `restoreTarget` 找到轨道并 `setTimedTextTrack`，然后删除这条记录。
  3. `pickTracks`；没有英文 → `no-english`。
  4. 对英文、中文各做一次：先 `chooseCapture(captures, bcp47, seenAt)`；没有的话，记下当前轨道（第一次切换前把 `{none: true}` 或 `{bcp47, rawTrackType}` 写进 `localStorage["hel-restore-track"]`），`setTimedTextTrack(目标)`，最多等 8 秒等一条调用之后到达的同语言记录；还没有就用 `latestCapture(captures, bcp47, 上一个视频的 tracks 完成时刻)`。英文拿不到 → `timeout`；中文拿不到 → `zh: null`。
  5. 如果切换过：切回原轨道，再删除 `hel-restore-track`。无论前面哪一步失败，这一步都要执行。
  6. 片名：`videoPlayer.getVideoMetadata(movieId)` 里能取到就用（剧集带上集名），取不到给 `""`。
- `seek`：`player.seek(Math.round(ms))`。

**`background.js` 的规则：**
- `onMessage` 只处理 `sender.id === chrome.runtime.id` 且 `sender.tab.url` 以 `https://www.netflix.com/` 开头的消息；`path` 不在两个允许的路径里就回 `{ok: false, error: "bad path"}`。
- `api`：`fetch("http://127.0.0.1:8765" + path, POST JSON)`。网络错误时发一次原生消息 `{ensure: true}`，成功就重试一次；仍失败回 `offline`，原生消息的错误原样回传。返回 `true` 以便异步 `sendResponse`。
- 点工具栏图标：`tab.url` 以 `https://www.netflix.com/watch/` 开头时发 `{hel: "toggle"}`，不再调用 `add()`。其他页面行为不变。

- [ ] **Step 1: 实现上述四个文件的改动。** `node --test extension/netflix/` 仍然全部通过。

- [ ] **Step 2: 重启本机服务以载入 Task 1–4。** 先按 Global Constraints 检查 `/api/jobs`，然后结束占用 8765 端口的进程（不必手动再起，扩展会经 native host 启动）。

- [ ] **Step 3: 请使用者重新加载扩展（唯一一次需要他动手）。** 原话：「请打开 `chrome://extensions`，找到 Happy English Learning，点它卡片上的刷新按钮；如果它提示需要新权限，请允许。」等他确认。

- [ ] **Step 4: 在 Chrome 里验证桥和转发。** 用 Claude in Chrome 打开使用者"继续观看"里的一部英语片的 `/watch/` 页面，记下进度和字幕语言后暂停，然后在页面里执行：

```js
const ask = (cmd, extra = {}) => new Promise(res => { const id = Math.random(); const on = e => { if (e.source === window && e.data?.hel === "page" && e.data.id === id) { removeEventListener("message", on); res(e.data); } }; addEventListener("message", on); postMessage({ hel: "content", id, cmd, ...extra }); });
const r = await ask("tracks");
({ ok: r.ok, error: r.error, movieId: r.movieId, title: r.title, en: r.en?.length, zh: r.zh?.length, restoreLeft: localStorage["hel-restore-track"] ?? null })
```

期望：`ok: true`，`en` 和 `zh` 都是六位数左右的长度，`restoreLeft: null`，播放器当前字幕仍是原来那条。再用 `{hel: "dev", cmd: "api", path: "/api/netflix/open", body: {id, title, en, zh}}` 走一遍，期望 `result.ok === true` 且 `result.data.cues.length > 100`（服务没开时这一步会把它启动）。

- [ ] **Step 5: 验证恢复记录（Review Focus 2）。** 在页面里执行 `localStorage["hel-restore-track"] = JSON.stringify({none: true})`，刷新页面，再发一次 `tracks`。期望：播放器字幕变成"关闭"，记录被删除。然后把字幕切回使用者原来的语言，刷新确认，恢复进度并暂停。

- [ ] **Step 6: 验证自助重载。** 发 `{hel: "dev", cmd: "reload"}`，刷新页面，再发一次 `tracks`，期望仍然 `ok: true`。之后改了扩展文件就用这个办法，不再麻烦使用者。

- [ ] **Step 7: 提交。** `git add extension/manifest.json extension/background.js extension/netflix/page.js extension/netflix/content.js`

---

### Task 8: 浮层 `overlay.js` + `overlay.css` + 演示页

**Files:**
- Create: `extension/netflix/overlay.js`, `extension/netflix/overlay.css`, `extension/netflix/demo.html`
- Modify: `extension/manifest.json`（第二项 `content_scripts`：`js` 加 `netflix/overlay.js`，加 `"css": ["netflix/overlay.css"]`）

**Interfaces:**
- Consumes: `HELCore.zhFor`。
- Produces（`globalThis.HELOverlay`）:
  - `mount(container: Element) -> void`：在 `container` 里建 `#hel-root`（已存在就复用）。
  - `setIndex(cues, lines, index, onEntryClick: (entryIndex) => void) -> void`：重建词表。**保持当前亮着的词条和滚动位置，不闪不跳。**
  - `update(cueIndex: number, hitIndex: number) -> void`：与上次相同就什么都不做；否则重画字幕行（高亮规则同 `web/index.html` 的 `update()`）和词表的当前词、圆点、`k / N`、滚动（当前词停在面板高度的 42% 处）。
  - `setNote(text: string | null) -> void`：词表顶部的说明行。
  - `setFlags({zh: boolean, panel: boolean}) -> void`：中文、词表的显示开关。
  - `toast(text: string) -> void`：右上角提示，5 秒后消失。
  - `destroy() -> void`
- CSS：把 `web/index.html` 里 `#subs`、`#en`、`#en .hl`、`#zh`、`#panel`、`#phead`、`#count`、`#scroll`、`#list`、`.entry`、`.row`、`.head`、`.times`、`.ipa`、`.mean`、`.dots` 的规则原样搬来，选择器全部改成 `#hel-root` 之下并加 `hel-` 前缀；`:root` 的三个变量放到 `#hel-root` 上。与原版不同之处只有：
  - `#hel-root { position: absolute; inset: 0; z-index: 10; pointer-events: none; }`，只有 `.hel-entry` 是 `pointer-events: auto`。
  - 字幕 `bottom: 16%`，词表 `bottom: 16%`（让开 Netflix 的控制条）。
  - `html.hel-on .player-timedtext { display: none !important; }`
  - 词表里的 `click`、`mousedown`、`mouseup`、`pointerdown`、`pointerup`、`dblclick` 都 `stopPropagation()`，免得 Netflix 把它当成点画面。
- 文字：词表标题 `本集已标注 ${N} 个词`；还没有词条时说明行是 `准备中…`。
- `demo.html`：一个黑底 16:9 的 `div` 当播放器，载入 `core.js`、`overlay.js`、`overlay.css`，用编造的 20 行字幕和 8 个词条，每 2 秒前进一行；第 6 秒调用一次 `setIndex` 加入新词条（用来看"不闪不跳"）。不放进清单。

- [ ] **Step 1: 实现三个文件并改清单。**
- [ ] **Step 2: 看演示页。** 用 Claude in Chrome 打开 `file:///C:/Users/xinhu/Documents/projects/happy-english-learning/extension/netflix/demo.html` 并截图；再打开 `http://127.0.0.1:8765/?v=<片库里任意一个 id>` 截图对比。期望：字体、字号比例、高亮色、词表的渐变底、当前词条的亮起样式一致；第 6 秒加入新词条时当前词条位置不变。
- [ ] **Step 3: 提交。** `git add extension/manifest.json extension/netflix/overlay.js extension/netflix/overlay.css extension/netflix/demo.html`

---

### Task 9: 控制器 `content.js` —— 把一切接起来

**Files:**
- Modify: `extension/netflix/content.js`

**Interfaces:**
- Consumes: Task 6 的 `HELCore`、Task 7 的两套消息、Task 8 的 `HELOverlay`。
- Produces: 无（最末端）。

**行为：**
- 偏好存在 `chrome.storage.local`：`nf-off`、`nf-nozh`、`nf-nopanel`（布尔）。
- 每一集一轮，用递增的令牌作废上一轮的异步结果。触发条件：收到 `movie` 推送且视频号非空、`location.pathname` 以 `/watch/` 开头、`nf-off` 不为真。
  1. 发 `tracks`；失败 → `fail()`（`no-english` 时不提示，安静地保持原版）。
  2. 发 `open`；失败 → `fail()`。
  3. 给 `<html>` 加 `hel-on`，`HELOverlay.mount(容器)`，容器是 `[data-uia="player"]`，没有就用 `.watch-video`。此时已是双语（中文用 `nz`），说明行 `准备中…`。
  4. 每帧：`t = video.currentTime` → `cueAt` → 命中的词（同 `web/index.html`：`lastAtOrBefore(hits, "t", t + 0.05)`）→ `HELOverlay.update`。
  5. 每 2000 毫秒：`sync`，`[start, end] = wantRange(cues, t)`，`since` 是上次的 `seq`。有新行 → `mergeLines` → `buildIndex` → `setIndex`。`data.error === "claude"` → 说明行 `Claude 暂时用不了，稍后自动重试`，否则在已有词条后清掉说明行。`status === 404` → 用留着的 TTML 重新 `open` 一次。连续 2 次 `ok: false` → `fail()`。
- `fail()`：停掉循环，`destroy()`，去掉 `hel-on`，每一集最多提示一次：`Happy English 在这一集用不了，已切回 Netflix 原版字幕`。
- 视频号变了或变成 `null`：收拾干净，符合条件就开新一轮。
- 全屏：监听 `fullscreenchange`；`document.fullscreenElement` 存在且不包含 `#hel-root` 时把它挪进去，退出全屏时挪回容器。
- 按键：`window` 上捕获阶段的 `keydown`，只在一轮进行中或按的是 `h` 时处理；`handlesKey(e)` 非空才 `preventDefault()` + `stopPropagation()`。
  - `replay`：跳到当前行的 `s`；`prev` / `next`：`jumpTarget`；都通过页面的 `seek`（秒 × 1000）。
  - `zh` / `panel`：切换并保存，`setFlags`。
  - `toggle`：切换 `nf-off`；关 → 收拾干净（不再 `sync`）；开 → 开新一轮。后台发来的 `{hel: "toggle"}` 同此。
- 点词条：`nextOccurrence` → `seek` 到那一行的 `s`。

- [ ] **Step 1: 实现。** `node --test extension/netflix/` 仍然通过。
- [ ] **Step 2: 重载扩展**（Task 7 Step 6 的办法），打开 Task 7 用过的那部片，截图。期望：英文和中文字幕出现，Netflix 自带字幕不重叠；约一分钟内出现高亮和词表。`native-host/server.log` 里没有新的异常栈。试完恢复进度和字幕语言。
- [ ] **Step 3: 提交。** `git add extension/netflix/content.js`

---

### Task 10: 逐条验收、量延迟、收尾

**Files:**
- Modify: `extension/netflix/content.js`、`extension/background.js`（删除开发用入口）；验收中发现问题时改对应文件
- Modify: `docs/superpowers/specs/2026-11-29-netflix-mode-design.md`（把实测结果补进第 3 节）

- [ ] **Step 1: 按 spec 第 9 节的 9 条逐条在 Chrome 里验收**，每条记下实际看到的结果。其中：
  - 第 2 条：从页面打开到第一个高亮出现，用秒表量 3 次。超过 60 秒就把 `netflix.FIRST_BATCH` 调小（下限 6）再量；把最终数值和 3 次读数写进 spec。
  - 第 3 条：全屏用按键 `f` 触发，截图确认字幕和词表在全屏里可见；`document.fullscreenElement` 是哪个元素写进 spec。
  - 第 5 条：关掉页面重开同一集，`native-host/server.log` 里不应出现新的 Claude 调用；词表立刻完整。
  - 第 6 条（Review Focus 1）：选一部使用者"继续观看"里的**剧集**，拖到片尾前 40 秒，等它自动进入下一集。期望：新一集的第一句英文与 Netflix 自带英文字幕在同一时刻显示的内容一致（临时按 `H` 关掉对比），`data/nf-<新视频号>/cues.json` 的第一行也是它。不一致就是字幕张冠李戴：把 `tracks` 第 4 步改成"换集后一律先切到另一条轨道再切回"，重测。
  - 第 7 条：结束本机服务进程后打开一集（应自动启动）；播放中再结束它，期望约 4 秒内退回原版并提示一次，Netflix 照常播放。
  - 第 8 条：按 `H` 关闭后刷新页面，Netflix 的默认字幕仍是使用者原来的语言。
  - 第 9 条：片库页能打开并播放一个已有视频；在一个 YouTube 页面点工具栏图标，提示照常出现（出现"已经在 Happy English 里了"或"已加入"都算通过；如果因此新加了任务，取消它）。
- [ ] **Step 2: 每次试验后恢复使用者的进度和字幕语言**，列出动过的片名和原进度，最后报告给使用者。
- [ ] **Step 3: 删除开发用入口**：`content.js` 里的 `{hel: "dev", …}` 处理和 `background.js` 里的 `{hel: "reload"}`。删之前先用它重载最后一次，删完后的版本需要使用者手动重载一次才生效——在最终报告里说明。
- [ ] **Step 4: 全部测试。** `uv run --with pytest pytest -q` 和 `node --test extension/netflix/` → 全部通过。
- [ ] **Step 5: 提交。** `git add -A extension docs netflix.py`（确认 `git status` 里没有 `data/` 和日志）。
