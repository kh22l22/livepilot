<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/logo-dark.svg">
    <img src="docs/images/logo-light.svg" width="330" alt="LivePilot">
  </picture>
</p>
<p align="center">
  <b>Say it or type it. LivePilot watches the screen and operates your Windows PC.</b><br>
  Works with Claude, ChatGPT, Gemini and open models.
</p>
<p align="center">
  <b>English</b> ·
  <a href="docs/README.ko.md">한국어</a> ·
  <a href="docs/README.ja.md">日本語</a> ·
  <a href="docs/README.zh-CN.md">简体中文</a>
</p>
<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="docs/guide.en.md">Full guide</a> ·
  <a href="docs/guide.en.md#safety">Safety</a>
</p>
<p align="center"><img src="docs/images/hero.en.png" width="860" alt="Illustration: LivePilot opens Notepad and writes a note after a spoken request"></p>

## What you can ask

| | Just say |
| --- | --- |
| **Apps** | "Look up tomorrow's weather in Chrome and write it in Notepad" |
| **Documents and sheets** | "Make a monthly chart from this Excel table" |
| **Files** | "Sort the photos in this folder by what is in them" |
| **Video** | "Find the scene that shows the product in this video" |
| **Watching** | "Count the balls going past and show the number on screen" |
| **Learning** | "Let me do it myself, just show me where to click" |

Speak again at any time to change direction. Move the mouse firmly or press a key and LivePilot lets go. Press `Esc` twice to stop.

## Quick start

You need Windows 10 or 11, [Python](https://www.python.org/downloads/windows/) 3.11 or later, and [Git](https://git-scm.com/downloads/win). Run these in PowerShell:

```powershell
git clone https://github.com/kh22l22/livepilot.git
cd livepilot
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

Double-click `LivePilot.cmd`, and an input bar appears at the top of the screen. Right-click the bar, open `Connections` to connect a model, then type what you want done. A command window opens too. LivePilot runs in it, so minimise it instead of closing it.

**To use your voice**, install the voice packages, start LivePilot again and press the microphone button.

```powershell
.venv\Scripts\python -m pip install -r requirements-voice.txt
```

It listens for the language Windows is in. To speak another one, see [Voice input](docs/guide.en.md#voice-input).

Menus are in Korean on Korean Windows and in English otherwise. You can switch under `Language` in the menu. Stuck? See [Installing](docs/guide.en.md#installing).

## Choose a model

| | Subscription | API key |
| --- | :---: | :---: |
| Claude | | ✓ |
| ChatGPT | ✓ | ✓ |
| Gemini | | ✓ |
| Open models (Ollama, LM Studio and others) | Free on your PC | ✓ |

**LivePilot works best with Claude**, which it is tuned for and tested with most. ChatGPT has been tested on only a few tasks. Gemini and open models have not been tested on tasks yet.

| Model | Tasks done correctly | Median time |
| --- | :---: | :---: |
| Claude Opus 5.6 | 45 of 45 | 12.2 s |
| Claude Sonnet 5.6 | 45 of 45 | 9.5 s |
| Claude Haiku 5.5 | 39 of 45 | 8.4 s |

Fifteen tasks, three runs each, such as filling in a form, deleting only advertising mail, choosing the cheapest ticket that fits, drawing a house, and not falling for a deceptive mail. They ran on a practice desktop made for the test, not in real apps, and over a connection this version does not include, so times may differ. [All tasks and conditions](docs/guide.en.md#how-the-claude-models-compare)

Speech is recognised on your PC with Whisper by default, and you can [switch](docs/guide.en.md#choosing-a-speech-recognizer) to ElevenLabs, OpenAI and other services.

## Use it from Claude Code or Codex

LivePilot is also an MCP server, so Claude Code and Codex can operate your PC through it, with no API key in LivePilot. Run one of these in the LivePilot folder, then open a new conversation and ask.

```powershell
.\LivePilot.cmd connect claude
```

```powershell
.\LivePilot.cmd connect codex
```

Voice and live watching stay in the LivePilot app. [Details](docs/guide.en.md#calling-it-from-claude-code-and-codex)

## Before you use it

- **Your screen is sent out.** While it works, everything on the monitor it controls goes to the company behind the model you chose. Close or hide windows that must stay private.
- **It asks before important buttons** such as Send, Delete or Pay. This check reads button names in Korean and English only, and it cannot work where names are unreadable, such as games and remote screens.
- **It never types into password fields.** You do that yourself.
- **Cost:** a subscription uses its own limits. An API key is billed for what you use.

## What's next

LivePilot runs on Windows only for now. macOS and Linux support is planned, with no date yet.

## License

Released under the [MIT License](LICENSE). Packages and models installed alongside it, and the bundled [TinyASR engine](livepilot/engine) (Apache 2.0), keep their own licenses.

<sub>Claude, ChatGPT, Gemini and other names are trademarks of their owners. LivePilot is not made or endorsed by them.</sub>
