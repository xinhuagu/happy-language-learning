# Happy English Learning

Bilingual subtitles and a word list over the YouTube player, for learning a language while watching: English + Simplified Chinese today, German + Simplified Chinese next.

在 YouTube 的播放器上显示双语字幕和词表，边看边学外语：现在支持英中，接下来是德中。

## Languages

| Watching in | Subtitles shown | Status |
| --- | --- | --- |
| English | English + Simplified Chinese | Works today |
| German | German + Simplified Chinese | Planned, not built yet |

German → Chinese is the next language pair: the same overlay and word list over German-language video, with lines translated into Chinese and the German words and phrases worth learning picked out.

计划中的功能：在现有的"英语 → 中文"之外，增加"德语 → 中文"，即看德语视频时显示德中双语字幕，并挑出值得学的德语词和短语。目前尚未实现。

## How it works

- A browser extension (`extension/`) reads the English subtitles the site's own player has loaded and shows an overlay on top of the player.
- A small local server (`hel.py`, on `127.0.0.1:8765`) has each line translated and picks the words worth learning, by calling the Claude Code CLI. It also keeps your marks on words; the page at `/` lists them.
- The video never leaves the site. Subtitles and translations are cached on your own machine only, in `data/`.

## Requirements

- Your own valid subscription or access to the site you are watching.
- The [Claude Code](https://claude.com/claude-code) CLI (`claude`) on your `PATH`.
- Python 3.10+ and [uv](https://docs.astral.sh/uv/).
- Chrome or Edge.

## Running

1. Load `extension/` as an unpacked extension.
2. On Windows, run `native-host/install.ps1` once, so the extension can start the server when it is not running.
3. Or start the server yourself: `uv run hel.py serve`

## Disclaimer

This is a personal, non-commercial project for language learning. It is not affiliated with, endorsed by, or sponsored by Google/YouTube, Anthropic or any other video service. All product names and trademarks belong to their owners and are used here only to say which sites the extension works on.

- **No content is provided.** The project contains no videos, subtitles or translations, and does not give access to any. It only works with content you can already watch on your own account.
- **No protection is circumvented.** It does not decrypt, download or record video, and does not bypass DRM or any other access control. It reads only the subtitle text that the site's player loads in your browser.
- **Local and private.** Subtitles and their translations are stored on your machine for your own study. Do not share or publish them: they remain the property of their rights holders.
- **Third-party processing.** Subtitle lines are sent to Claude through your own Claude Code installation for translation, under your own account and its terms.
- **Your responsibility.** Using browser extensions that change a video site's player may be against that site's terms of use and could affect your account. Check the terms that apply to you and the law where you live. You use this software at your own risk.

The software is provided "as is", without warranty of any kind. The author accepts no liability for any consequence of its use.

## 免责声明

本项目是个人的、非商业的语言学习工具，与 Google/YouTube、Anthropic 及任何其他视频网站均无关联，也未获其认可或赞助。文中出现的产品名称和商标归各自所有者所有，仅用于说明扩展适用于哪些网站。

- **不提供任何内容。** 项目不包含、也不提供任何视频、字幕或译文，只能用于你本人账号下本来就能观看的内容。
- **不规避任何保护措施。** 不解密、不下载、不录制视频，不绕过 DRM 或其他访问控制，只读取网站播放器在你浏览器里已加载的字幕文本。
- **仅限本机、仅供自用。** 字幕及译文保存在你自己的电脑上，供个人学习。请勿分享或公开，其权利仍属于原权利人。
- **第三方处理。** 字幕文本会通过你自己安装的 Claude Code 发给 Claude 翻译，适用你自己账号的条款。
- **风险自负。** 使用会改动视频网站播放器的浏览器扩展，可能违反该网站的使用条款并影响你的账号。请自行确认适用于你的条款和你所在地的法律。

本软件按"现状"提供，不作任何担保；作者不对使用本软件产生的任何后果负责。
