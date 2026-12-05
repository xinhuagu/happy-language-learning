# Happy Language Learning

Learn a language while watching YouTube: bilingual subtitles and a word list on top of the player.

边看 YouTube 边学外语：在播放器上显示双语字幕和词表。

## Languages / 语言

| You are learning / 学习语言 | Subtitles shown / 显示字幕 | Status / 状态 |
| --- | --- | --- |
| English / 英语 | English + Simplified Chinese / 英中 | Available / 可用 |
| German / 德语 | German + Simplified Chinese / 德中 | In development / 开发中 |

The project is built around language pairs: the language of the video, and Simplified Chinese for the learner. For each pair it shows both lines together and picks out the words and phrases of the video's language that are worth learning.

项目按"语言对"设计：视频的语言，加上给学习者看的简体中文。每个语言对都同时显示两行字幕，并挑出视频语言里值得学的词和短语。

## How it works

- A browser extension (`extension/`) reads the subtitles of the video you are watching, in the language you are learning, and shows an overlay on top of the player.
- A small local server (`hel.py`, on `127.0.0.1:8765`) has each line translated into Chinese and picks the words worth learning, by calling the Claude Code CLI. It also keeps your marks on words; the page at `/` lists them.
- The video never leaves the site. Subtitles and translations are kept on your own machine only, in `data/`.

## Requirements

- A video you can already watch in your own browser, with subtitles in the language you are learning.
- The [Claude Code](https://claude.com/claude-code) CLI (`claude`) on your `PATH`, signed in with your own account.
- Python 3.10+ and [uv](https://docs.astral.sh/uv/).
- Chrome or Edge.

## Running

1. Load `extension/` as an unpacked extension.
2. On Windows, run `native-host/install.ps1` once, so the extension can start the server when it is not running.
3. Or start the server yourself: `uv run hel.py serve`

## Legal

### Disclaimer

This is a personal, non-commercial project for language learning. It is not affiliated with, endorsed by, or sponsored by Google, YouTube, Anthropic or any other company. Product names and trademarks belong to their owners and are used here only to describe what the software works with.

- **No content is provided.** The project contains no videos, subtitles or translations, and gives access to none. It works only with what you can already watch yourself.
- **No protection is circumvented.** It does not decrypt, download or record video, and does not bypass DRM, paywalls or any other access control. It reads only the subtitle text that the site serves to your own browser for the video you are watching.
- **Personal use only.** Subtitles and their translations are kept on your machine for your own study. They belong to their rights holders: do not share, publish or redistribute them.
- **No data goes to the author.** The extension talks only to the server on your own computer. Nothing is collected, tracked or sent to the author.
- **Third-party processing.** Subtitle lines are sent to Claude for translation through your own Claude Code installation, under your own account and the terms you accepted there.
- **Your responsibility.** A browser extension that changes a video site's player may be against that site's terms of use, and could affect your account. Check the terms that apply to you and the law where you live before using it.

The software is provided "as is", without warranty of any kind, express or implied. To the extent the law allows, the author accepts no liability for any damage or consequence arising from its use.

### License

No license has been chosen yet. Until one is added, the code is published for reading only and all rights are reserved.

### Rights holders

If you hold rights in something you believe this project affects, please open an issue in this repository. It will be looked at promptly.

## 法律说明

### 免责声明

本项目是个人的、非商业的语言学习工具，与 Google、YouTube、Anthropic 及任何其他公司均无关联，也未获其认可或赞助。文中出现的产品名称和商标归各自所有者所有，仅用于说明本软件配合什么使用。

- **不提供任何内容。** 项目不包含、也不提供任何视频、字幕或译文，只能用于你本人本来就能观看的内容。
- **不规避任何保护措施。** 不解密、不下载、不录制视频，不绕过 DRM、付费墙或其他访问控制，只读取网站为你正在观看的视频发给你浏览器的字幕文本。
- **仅供个人使用。** 字幕及译文保存在你自己的电脑上，供个人学习。其权利属于原权利人，请勿分享、公开或再分发。
- **作者不收集任何数据。** 扩展只和你本机上的服务通信，不收集、不跟踪、不向作者发送任何信息。
- **第三方处理。** 字幕文本会通过你自己安装的 Claude Code 发给 Claude 翻译，适用你自己账号及你已接受的条款。
- **责任自负。** 会改动视频网站播放器的浏览器扩展，可能违反该网站的使用条款并影响你的账号。使用前请自行确认适用于你的条款和你所在地的法律。

本软件按"现状"提供，不作任何明示或默示的担保。在法律允许的范围内，作者不对使用本软件造成的任何损害或后果承担责任。

### 许可

尚未选定许可证。在添加许可证之前，代码仅供阅读，保留所有权利。

### 权利人

如果你认为本项目影响了你享有的权利，请在本仓库提交 issue，会尽快处理。
