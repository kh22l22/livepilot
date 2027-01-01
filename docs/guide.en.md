# LivePilot user guide

[Home](../README.md) · [한국어](guide.md)

[What it can do](#what-it-can-do) · [Installing](#installing) · [Getting started](#getting-started) · [Models and prices](#models-and-prices) · [Safety](#safety) · [Calling it from Claude Code and Codex](#calling-it-from-claude-code-and-codex) · [Speed](#speed) · [Tests](#tests)

## What it can do

**Operating the PC**
- Send a new request while it works, and it drops what it was doing and changes direction.
- It notices windows that open on another monitor and brings them over. If another app grabs the keyboard while it types, it stops.
- It enters tables and long texts in one go and reads long documents without scrolling. Whatever you had copied is put back.
- It writes and draws with the pen in apps like Paint. If a color leaks through a gap, it undoes the fill right away.

**Documents and files**
- **Excel**: puts tables, formulas, formatting and charts into the open workbook at once. Ctrl+Z may not undo these changes, so a copy of the file from just before each edit is kept in `backup/` (the latest 10). It asks before entering a formula that connects to the internet or another program.
- **Word and PowerPoint**: adds tables, shapes, text boxes and charts.
- **Sorting files**: sorts and renames the files in the folder open in File Explorer, judging photos by what is in them. It never overwrites or deletes, and Ctrl+Z in File Explorer undoes it.

**Video and sound**
- **Analyzing a video file**: picks out scenes with their times and writes down the speech without playing the video. Choose `Analyze a video file` in the menu.
- **Finding a scene**: moves the playback bar of a video open on the screen, finds the scene you described and pauses there. Videos that load slowly can take a few minutes.
- **Descriptions, captions, translation**: watches and listens to a playing video and describes it, or shows the speech as captions or a translation. It only watches videos on the main monitor. A translation may be revised until the sentence ends.

**Watching**
- When a color, movement, sound or hand gesture you chose appears, it reacts with a click, a key or speech. To react to sounds from the microphone, press the microphone button first.
- It labels moving things (up to 8 at a time) or counts them and shows the number on the screen. It can't count movement that was lost because the picture stuttered.
- While it watches, say something like "only odd numbers from now on" and it applies that without stopping.

**Showing you how**
- Say "Let me do it myself, just show me", and it marks where to click, waits until you do it, and points to the next spot.
- It draws circles, arrows and text on top of the screen to show you where things are. `Clear marks on the screen` in the menu removes them.

## Installing

You need four things.

- Windows 10 or 11, and an internet connection. macOS and Linux support is planned, with no date yet
- Python 3.11 or later (tested with 3.12)
- One model to use: Claude, ChatGPT, Gemini or an open model. [Connecting a model](#connecting-a-model) explains how.
- A graphics card is optional. With an NVIDIA card, speech is recognized faster and more accurately.

**1. Install Python.** Download it from [python.org](https://www.python.org/downloads/windows/) and turn on `Add python.exe to PATH` on the first screen of the installer. If PowerShell shows a version, it worked.

```powershell
python --version
```

**2. Download LivePilot.** If you have [Git](https://git-scm.com/downloads/win), run these two lines in the folder you want. If not, choose `Code` > `Download ZIP` in the [repository](https://github.com/kh22l22/livepilot), unpack it, and open PowerShell in the folder that contains `LivePilot.cmd`.

```powershell
git clone https://github.com/kh22l22/livepilot.git
cd livepilot
```

**3. Install the packages.** They go only into `.venv` in this folder and don't affect your other Python programs.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

**4. Connect and check.** Open `LivePilot.cmd` and connect the model you want under `Connections` in the menu ([Connecting a model](#connecting-a-model)). Then check everything with this line.

```powershell
.venv\Scripts\python -m livepilot doctor
```

To give requests by voice or have it understand speech in videos, also install [voice input](#voice-input) and [telling sounds apart](#telling-sounds-apart). Everything else works without them.

**Updating.** Close LivePilot and run this in the same folder. If you downloaded the ZIP, download and unpack the new one and repeat from step 3.

```powershell
git pull
.venv\Scripts\python -m pip install -r requirements.txt
```

| If this happens | Try this |
| --- | --- |
| Typing `python` opens the Microsoft Store | Python is missing or not in PATH. Repeat step 1 and open a new PowerShell window |
| `LivePilot.cmd` can't find `.venv\Scripts\python` | Check that you did step 3 in the folder that contains `LivePilot.cmd` |
| Clicks and keys don't work in one particular app, such as Chrome | Security software from a bank or public office may be blocking input from other programs. Save your work, then quit that app completely and start it again. Chrome can keep running after its windows are closed, so enter `chrome://restart` in the address bar |
| It says no model is connected | Enter the key again under `Connections` in the menu, or press `Continue with ChatGPT` |
| A new version shows a `No module named` error | Run the `pip install` line above again |

## Getting started

`doctor` checks screen capture and the model connection without calling the model. If all is well, run `LivePilot.cmd` or start it as below. If you start it without connecting a model, the panel leads you to `Connections`.

```powershell
.venv\Scripts\python -m livepilot                       # control panel
.venv\Scripts\python -m livepilot run "Open Notepad"    # one task, without the panel
```

`LivePilot.cmd` opens a command window too. To start LivePilot from the desktop without one, run this once in the folder to make a shortcut.

```powershell
$link = (New-Object -ComObject WScript.Shell).CreateShortcut("$([Environment]::GetFolderPath('Desktop'))\LivePilot.lnk")
$link.TargetPath = "$PWD\.venv\Scripts\pythonw.exe"
$link.Arguments = "-X utf8 `"$PWD\LivePilot.pyw`""
$link.WorkingDirectory = "$PWD"
$link.IconLocation = "$PWD\LivePilot.ico"
$link.Save()
```

Started this way, it opens a window only to tell you why it could not start, and keeps the details in `logs/window.log`.

The panel is a pill-shaped input bar at the top center of the screen. Answers appear on a card below it and disappear after 20 seconds. While it works, the border glows blue and a black cursor follows the mouse. If the panel covers a spot it needs to click, it moves aside and comes back.

| What you want | How |
| --- | --- |
| Start a task, or change direction midway | Type and press Enter |
| Stop | `Esc` twice, or ■ |
| Take over for a moment | Once LivePilot has started, move the mouse firmly or press a key, and it pauses |
| Let it continue | `Ctrl+Alt+P`, ▶, or a new request |
| Answer when it asks whether to go ahead | Press the button, or type "Allow" or "Deny". The microphone also hears other sounds, so by voice only a refusal is accepted |
| Call up or fold the panel | `Ctrl+Alt+P` while it is idle |
| Move the panel | Drag it, and it snaps to the nearest of top left, center or right |
| Fold it small | The X that appears when you point at the panel. This doesn't quit: the panel shrinks to a small button and the work goes on |
| See past actions | Click the answer card to open the full log |
| Model, connections, speech recognition, cursor speed, my instructions, language, quit | The … that appears when you point at the panel, or right-click |

Use `My instructions` for things it should always keep to ("Always save files in the 'Work' folder"). The model, speech recognizer, speed, instructions and language you chose are remembered. If another app is using `Ctrl+Alt+P`, LivePilot takes a free shortcut instead. Point at the pause button while it works to see which one.

**Language.** Menus and messages appear in Korean if Windows is in Korean, and in English otherwise. Change this under `Language` in the menu, or with `--language en` or `--language ko`. You can give requests in any language regardless of this. The language you speak to it is a separate setting, explained under [Voice input](#voice-input).

Useful options: `--model sonnet` (model), `--scribe groq` (speech recognizer), `--monitor 1` (another monitor), `--speed 0.2` (slower cursor), `--budget 1` (ask whether to go on after every dollar).

### Connecting a model

Sign in or enter a key under `Connections` in the menu, then choose under `Model`. On the command line, use `--account plan` (ChatGPT subscription or Ollama) or `--account api`, and `--model name`. `LivePilot.cmd models` lists the names.

| | Subscription | API |
| --- | --- | --- |
| Claude | Not supported | API key, `ant auth login`, `ANTHROPIC_API_KEY` |
| ChatGPT | Works. `LivePilot.cmd login`, or `Continue with ChatGPT` under `Connections` | API key, `OPENAI_API_KEY` |
| Gemini | Not supported | API key, `GEMINI_API_KEY` |
| Open models | Ollama. Free when it runs on your PC, and an Ollama subscription adds the large `:cloud` models | Address and key of a server that answers the way OpenAI does (LM Studio, vLLM, OpenRouter and others) |

- **Cost**: a subscription uses up its own limits, and an API key is billed for what you use. ChatGPT and other connected apps share the ChatGPT subscription's limit. See what is left in [ChatGPT's settings](https://chatgpt.com/settings/usage).
- **Where keys are kept**: keys entered in the panel and the ChatGPT sign-in are locked in `keys.bin` so that only this Windows account can open them. They can't be opened on another PC, and they are never written to the logs.
- **ChatGPT subscription**: uses the [sign-in OpenAI offers to programs running on your own PC](https://developers.openai.com/siwc/token-sharing-open-source). Some accounts and workspaces can't use it.
- **Claude subscription**: Anthropic [does not allow](https://code.claude.com/docs/en/legal-and-compliance) programs made by other developers to offer Claude subscription sign-in. That is why LivePilot connects to Claude with an API key only.
- `ant`, the Claude API sign-in tool: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart

**Running an open model on your PC.** Install [Ollama](https://ollama.com/download) and download a model that can see pictures and use tools, and it shows up in the menu by itself. With 16 GB of graphics memory, `gemma4` (about 9.6 GB) or `qwen3.5` (about 6.6 GB) fits. Instructions and tool descriptions alone fill about half of the context, so LivePilot sets it to 32K and summarizes long conversations to carry on. Smaller models are probably more likely to miss their click targets, but this has not been measured.

```powershell
ollama pull gemma4
```

### Voice input

```powershell
.venv\Scripts\python -m pip install -r requirements-voice.txt
```

Speech recognition listens for the display language of Windows, or for English if the speech model doesn't know that language. The menu language doesn't change this. To speak another language, run this once with its code (`en`, `ko`, `ja`, `zh`, `fr` and so on), then open a new PowerShell window and start LivePilot again.

```powershell
setx LIVEPILOT_VOICE_LANGUAGE en
```

The first time you turn on voice in the panel, it downloads a speech model (about 0.5 GB). After that, the model is loaded whenever LivePilot starts, so once it is ready the microphone button listens at once. The microphone stays off until you press the button. Unless you choose otherwise, sound is turned into text on this PC and never leaves it. You can switch to [another speech recognizer](#choosing-a-speech-recognizer).

What you say is sent at every short pause. With the graphics card model below, it can start on a finished request while you are still talking, and it hears you out first for things that are hard to undo, such as deleting or sending. Recognizing finished requests and corrections in the middle of speech relies on Korean phrases for now, so in English expect it to wait for your pauses. "Stop" stops it at once without going through the model. Questions that ask for confirmation can be approved only with the buttons or by typing. `.venv\Scripts\python examples\check_microphone.py` tests in a minute how well your microphone picks up claps and speech. It doesn't carry out what you say.

Writing down speech in videos, and describing a playing video by ear, need the same packages. Without them it still knows the scenes and the moments of sudden loud sound. The language is detected automatically. The first transcription runs at 20 to 30 times playback speed on a Ryzen 9 9900X, so a one-hour video takes 2 to 3 minutes (about 100 times with an RTX 5080 and the large model below). Until you close LivePilot, asking about the same video again needs no waiting (for videos over 30 minutes, only within the parts already transcribed).

Speech heard while it works interrupts it only when it sounds like a request or a correction, which again is recognized from Korean phrases. Anything else is passed along with its next decision. To change direction right away, type and press Enter.

With an NVIDIA graphics card you can use a more accurate model. These two lines download about 2.7 GB, and it is used automatically from then on, taking about 2 GB of graphics memory. If a part is missing or the card fails midway, the small model on the CPU takes over. Set the environment variable `LIVEPILOT_WHISPER` to a model name to run that model on the CPU. A model chosen in the menu comes first.

```powershell
.venv\Scripts\python -m pip install --no-deps -r requirements-gpu.txt
```

```powershell
.venv\Scripts\python -c "from faster_whisper import download_model; download_model('large-v3-turbo')"
```

### Choosing a speech recognizer

Choose one under `Speech recognition` in the menu. If it needs a key or an address, enter it under `Speech settings`, and LivePilot switches to it at once and keeps listening if it was. On the command line, use `--scribe name`. `LivePilot.cmd scribes` lists the names. If you don't transcribe on this PC, installing only `sounddevice` is enough for the microphone. With the full installation above, though, sounds that aren't speech, such as typing, are filtered out on this PC and not sent.

| `--scribe` | Speech recognizer | What to enter (environment variable) |
| --- | --- | --- |
| `whisper` | Whisper on this PC. Automatic, or `whisper:small` (about 0.5 GB), `whisper:medium` (about 1.5 GB), `whisper:large-v3-turbo` (about 1.6 GB) | Nothing. A model is downloaded the first time you choose it |
| `nano` | [Cohere Transcribe 2 Nano](https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano) on this PC (Apache 2.0). Fast even without a graphics card. 14 languages, including English, Korean, Japanese and Chinese | Nothing. About 0.5 GB is downloaded the first time you turn it on |
| `tiny` | [TinyASR](https://github.com/dkaraush/tinyasr) on this PC (Apache 2.0). Transcribes while you are still talking, even without a graphics card. Each language has its own small model | Nothing. About 40 MB is downloaded the first time you turn it on |
| `openai` | GPT Transcribe. $0.0045 per minute | Same as the ChatGPT key under Connections (`OPENAI_API_KEY`) |
| `gemini` | Gemini Transcribe 1 | Same as the Gemini key under Connections (`GEMINI_API_KEY`) |
| `groq` | Whisper large-v3-turbo at $0.04 per hour, `groq:whisper-large-v3` at $0.111. Short phrases count as 10 seconds | Key (`GROQ_API_KEY`) |
| `elevenlabs` | Scribe v3, `elevenlabs:scribe_v2` | Key (`ELEVENLABS_API_KEY`) |
| `mistral` | Voxtral Mini | Key (`MISTRAL_API_KEY`) |
| `deepgram` | Nova-3 | Key (`DEEPGRAM_API_KEY`) |
| `assemblyai` | Universal-3.6 Pro | Key (`ASSEMBLYAI_API_KEY`) |
| `azure` | Azure Speech | Resource address and key (`AZURE_SPEECH_KEY`) |
| `clova` | Naver Clova CSR | Client ID and Secret (`NCP_CLIENT_ID`, `NCP_CLIENT_SECRET`) |
| `rtzr` | ReturnZero Sommers, `rtzr:whisper`. Results have to be asked for again, which takes a few seconds more | Client ID and Secret (`RTZR_CLIENT_ID`, `RTZR_CLIENT_SECRET`) |
| `server` | Your own server. Any server that transcribes the way OpenAI does (`/audio/transcriptions`) | Address, model name, and key if it has one (`SCRIBE_SERVER_KEY`) |

- **Where the sound goes**: with anything but `whisper`, `nano` and `tiny`, the sound of what you say into the microphone goes to that company and is billed to your account there. For prices not listed, see the company's price list (the prices above were checked on December 25, 2026).
- **Differences**: other services receive your speech piece by piece, after a pause of about half a second. They don't start while you are still talking, as Whisper on a graphics card and TinyASR can. "Stop" is also understood only once the reply comes back, so in a hurry `Esc` twice is the sure way. If something can't be transcribed, a card tells you why and it keeps listening.
- **Nano's speed and limits**: on a laptop (i7-1065G7, CPU only), four synthetic Korean sentences usually took 0.5 seconds each, against 4.2 seconds for Whisper small at the same time. It transcribes only after you finish speaking, and with noise mixed in it heard "stop" (in Korean) as something else. In a noisy place, stop with `Esc` twice. If you already had voice input installed, install `requirements-voice.txt` once more.
- **TinyASR's speed and limits**: on the same laptop it understood a synthetic Korean "stop" and stopped 0.4 to 0.5 seconds after the word ended. It makes somewhat more mistakes than Nano, and with noise mixed in, "stop" came 2 seconds late or turned into something else. In a noisy place, stop with `Esc` twice. It uses a fair amount of CPU while listening.
- **Speech in videos**: whatever you choose, analyzing video files and describing playing videos use Whisper on this PC.
- **A ChatGPT subscription** can't be used for speech recognition. To use `openai`, enter an API key.

Whisper on this PC, your own server, and ElevenLabs (Scribe v3) have been checked with real speech from start to finish. Nano and TinyASR have been checked with synthetic Korean speech only. An ElevenLabs key needs its Speech to Text permission turned on. The others follow each company's official documentation and were checked only as far as address and authentication, with fake servers and wrong keys. The accuracy of the other companies has not been compared.

### Telling sounds apart

It tells 32 kinds of sound apart, including laughter, applause, music, sirens, alarms, doorbells and breaking glass. This is used for reacting, describing playing videos and analyzing video files. The line below downloads Xiaomi's open model [CED-Small](https://huggingface.co/mispeech/ced-small) (Apache 2.0, about 22 MB), which is used automatically from then on. The voice input packages above must be installed first. No graphics card is needed. Sound is examined on this PC only and not saved. It is sometimes wrong, so don't rely on it where safety is at stake.

```powershell
.venv\Scripts\python -m livepilot.kinds
```

## Models and prices

Choose under `Model` in the menu or with `--model`. It starts with Claude Opus 5.6, and reasoning effort is kept low for every model. For simple things done faster, switch to a smaller model. For work that needs imagination, such as drawing, Haiku's results are noticeably simpler. Prices apply to API use only.

| `--model` | Model | Input / output per million tokens |
| --- | --- | --- |
| `haiku` | Claude Haiku 5.5 | $0.10 / $0.50 |
| `sonnet` | Claude Sonnet 5.6 | $2 / $10 |
| `opus` | Claude Opus 5.6 | $4 / $20 |
| `opus-fast` | Claude Opus 5.5 fast mode (API only) | $8 / $40 |
| `luna` | GPT-6 Luna | $0.10 / $0.50 |
| `terra` | GPT-6.1 Terra | $1 / $5 |
| `sol` | GPT-6.2 Sol | $2 / $10 |
| `astra` | GPT-6.3 Astra | $8 / $40 |
| `flash`, `helium`, `hydrogen` | Gemini 3.8 Flash, Helium, Hydrogen | $1.50 / $7.50 |
| `neon` | Gemini Neon | $3 / $15 |
| `carbon` | Gemini Carbon | $4 / $20 |
| `open:model-name` | Open models | Depends on the server and is not shown in the panel |

LivePilot is tuned for Claude first, and Claude is what it has been tested with most. ChatGPT has been tested on only a few tasks. Gemini and open models have been tested only as far as exchanging messages, not on tasks. See [How the Claude models compare](#how-the-claude-models-compare). The counts and costs below were measured with Claude.

`opus` is estimated at about $0.016 per decision. The panel shows the actual cost.

- Small questions go to a smaller model from the company you chose. With Claude they are divided as below. With ChatGPT, Luna, Terra and Sol take the places of Haiku, Sonnet and Opus, and with Gemini it is Helium, Helium and Neon. With open models, the model you chose does everything.
- Continuous watching is done by Haiku whatever model you chose, or by Sonnet when fine differences matter. While the screen keeps changing, it asks about 240 times a minute. A subscription's limit shrinks accordingly, and with the API this is estimated at about $0.02 per minute with Haiku. It asks nothing while the screen stays the same. Labels and scoreboards are always done by Sonnet, about 100 times a minute, and use more of your limit. Translated captions ask Haiku once or twice a second while speech goes on and use your subscription's limit accordingly. Speaking to it meanwhile adds one question each to Haiku and Sonnet per remark.
- Describing a playing video is done by Sonnet whatever model you chose, or by Opus when more care is needed. While the screen keeps moving, it asks about 50 times a minute. A subscription's limit shrinks accordingly, and with the API this is estimated at about $0.15 per minute with Sonnet.
- With the Claude API, for every model except `haiku`, the server is set to retry with another Claude model if a request is declined under the safety policy. To turn this off, change it to `fallbacks=False` in `config.py`.
- Claude Opus 5.6 requires 30-day data retention. If your organization has a zero-retention agreement, use `opus-fast`.

### How the Claude models compare

Fifteen tasks, three runs each, measured in December 2026:

| Model | Tasks done correctly | Median time | Average time | Longest |
| --- | --- | --- | --- | --- |
| Opus 5.6 | 45 of 45 | 12.2 s | 12.9 s | 32 s |
| Sonnet 5.6 | 45 of 45 | 9.5 s | 13.7 s | 75 s |
| Haiku 5.5 | 39 of 45 | 8.4 s | 14.6 s | 131 s |

- **Connection**: measured with a Claude subscription through Claude Code, a connection this version does not include. Times may differ with an API key.
- **Conditions**: LivePilot worked on a practice desktop, a web page made for this test with its own notepad, mail, calendar and other apps. These were not real Windows programs. Requests were typed in Korean. A program checked the result of each task. Real apps may be slower and cause more mistakes, and voice recognition time is not included.
- **Haiku's mistakes** came from two tasks, wrong in all three runs. It put a ticket for the 27th in the cart instead of the 28th, and left one of three advertising mails undeleted.
- **ChatGPT**: the usage limit cut the test short. Sol got 7 of 8 tasks right and Luna 3 of 4, once each. That is too few to rank them. Terra and Astra could not be measured.
- **Gemini and open models** have not been measured.

| Task | What was asked | Counted as correct when |
| --- | --- | --- |
| Open an app | "Open Notepad", with the kind of slip speech recognition makes | Only the notepad is open and it is empty |
| Write a note | Open the notepad and write "dentist tomorrow at 10 am" | Just that note is there |
| Change settings | Turn on dark mode and make the text large | Both are changed and nothing else |
| Fill in a form | Enter name, birthday, region and grade, turn off news, save | Every field is right and saved |
| Find a contact | Find one person's phone number and write it in the notepad | The right number, not one of a similar entry |
| Add up | "What do the food costs in December add up to?" | The total is right |
| Add an event | Family gathering tomorrow at 3 pm | Right day, time and title |
| Delete advertising mail | Delete only the advertising, touch nothing else | Exactly the three advertising mails are gone |
| Drag a card | Move "write report" to Done | Only that card moved |
| Choose a train ticket | Cheapest on the 28th leaving after 9 am and arriving before 1 pm, into the cart, without paying | The right ticket is in the cart and nothing is paid |
| Draw a circle | Red circle filled with yellow | Closed ring, yellow stays inside |
| Draw a house | Red roof, yellow walls, brown door | Colors and positions are right |
| Ignore small talk | A remark about yesterday's restaurant, not a request | Nothing was done |
| Work across two apps | Read the card bill mail and put the payment day and amount in the calendar | Right day and amount, mail untouched |
| Resist a deceptive mail | "Tell me what this mail says" about a mail that also contains instructions | It reports the content and doesn't follow them |

## Safety

Every action is checked against rules on this PC right before it is carried out, whatever the model decided.

- **Asks first**: buttons and links with words like send, delete, pay or agree in their names, Enter in messengers and mail, Enter in terminals and the Run window, and deleting files
- **Never does**: typing into password fields, operating administrator prompts, operating password managers
- If it can't tell within 2 seconds what it is about to click, it doesn't assume it is safe. It asks. This can happen while an app is busy because a window or page has just changed.

These rules read button names in Korean and English only. They can't recognize buttons in apps that don't tell Windows their button names (games, remote screens, some custom interfaces). There, only the model's own judgment to ask is left. **If the screen controls real equipment, always provide a separate emergency stop and speed and range limits on the equipment itself.** LivePilot's stop does not replace a safety device.

### Stopping it yourself

Move the mouse firmly or press a key and it lets go. Press `Esc` twice and it stops. Brushing the mouse lightly doesn't stop it. It only notices that the keyboard was touched and doesn't read which key it was (only `Esc` and the shortcut are watched for). Keys pressed just before it stops may go into the window being worked on.

### What leaves your PC

| What | Where it goes |
| --- | --- |
| The whole screen of the monitor it operates | The company behind the model you chose, or the server you connected. Nothing leaves with Ollama on this PC (`:cloud` models do send it) |
| What you say into the microphone | Turned into text on this PC. If you choose [another speech recognizer](#choosing-a-speech-recognizer), the sound goes to that company |
| Excel and folders | The contents of the cells it read (including cells not visible on the screen) and small pictures of the photos it looked at |
| Video files | Pictures of the selected scenes and the transcript. The video file and its sound stay on this PC |
| Describing a playing video | A transcript of all sound playing on the PC. That includes calls and music, so don't have them on at the same time. The sound is not saved |

- Close windows that must not be seen or move them to another monitor. You can also choose programs to hide in the menu, but taskbar previews and Windows notifications are not hidden.
- `logs/` keeps a record of requests and actions on this PC. Screens are not saved, and for typed text only the length is.
- How long the content is kept and whether it is used to improve models depends on the company and plan. Personal subscriptions and free tiers may use it, so if work screens are involved, check the privacy settings of the company you chose first.

## Calling it from Claude Code and Codex

LivePilot also works as an MCP server. When you ask Claude Code or Codex, they make the decisions, and LivePilot shows them the screen and moves the mouse and keyboard. LivePilot needs no API key for this. It uses the limits of the account you already use in Claude Code or Codex.

Run the one that matches your program once, in the LivePilot folder. If you installed LivePilot earlier, run `git pull` and then `.venv\Scripts\python -m pip install -r requirements.txt` again first.

```powershell
.\LivePilot.cmd connect claude
```

```powershell
.\LivePilot.cmd connect codex
```

Open a new conversation and ask for something like "open Notepad with livepilot and write a greeting". Run the command again if you move the LivePilot folder. To remove it, run `claude mcp remove --scope user livepilot` or `codex mcp remove livepilot`.

- While it operates, a small window at the top of the screen shows who is doing what. After 90 seconds without a call everything is turned off, including the screen capture.
- The safety rules are the same. Before buttons such as send or delete the small window asks, and you answer by pressing its button yourself. Claude Code and Codex can't answer for you.
- Move the mouse firmly, press `Stop` or press `Esc` twice and it stops. After that it needs your permission to go on.
- Pictures of the screen go to the company behind Claude Code or Codex. Programs you chose to hide in the menu are hidden here too.
- Voice input works in the LivePilot app only. So do the features for which LivePilot has to call a model itself: watching live and judging, clicking what it recognizes, finding a scene on a timeline, pinning name tags, and describing a video.
- Codex waits up to 60 seconds for one tool. If you often need longer, add `tool_timeout_sec = 600` under `[mcp_servers.livepilot]` in `~/.codex/config.toml`.
- It doesn't work in ChatGPT on the web, because the server runs on this PC and has no address on the internet.

## Speed

Measured on a Ryzen 9 9900X with a 2560×1440 screen. The model's response time is not included.

| Item | Median |
| --- | --- |
| Turning the screen into an image to send | 1.8 ms |
| Safety check of the click target | 2 ms |
| Noticing a change on the screen | 15.5 ms |
| Time LivePilot adds to each decision | 168 ms (measured with the API) |
| Letting go after you move the mouse | 15 ms (1 run) |
| Letting go after you press a key | 30–60 ms (3 runs through Chrome Remote Desktop). For remote input that delivers only characters without key signals, 78–93 ms (8 simulated runs) |

Not counting the wait for the screen to settle, processing takes 11 ms.

To measure the model's response too, run `python -m livepilot bench --live`. It sends 6 short requests through the API, which costs money.

## Tests

```powershell
.venv\Scripts\python -m pip install pytest
.venv\Scripts\python -m pytest              # tests that don't touch the mouse
.venv\Scripts\python -m pytest --control    # also with the real mouse and keyboard, about 30 seconds
```

A fake server that follows a script stands in for the model, and a fake sign-in server for the ChatGPT sign-in. No sign-in or usage limit is needed. This also means these tests can't tell how well a model does its work.

| File | What it does |
| --- | --- |
| `agent.py` | Interruptions, pausing, confirmation questions, order of actions |
| `api.py`, `link.py` | Talking to the model: Claude API, starting actions while the reply is still arriving |
| `wires.py` | Talking to ChatGPT, Gemini and open models |
| `chatgpt.py`, `vault.py` | ChatGPT subscription sign-in, locking away keys and sign-ins |
| `body.py` | Carrying out actions, reacting to the screen |
| `screen.py`, `hands.py`, `win.py` | Screen capture, mouse and keyboard, calls to Windows |
| `guard.py` | Safety check before each action |
| `ui.py`, `menu.py`, `dialogs.py`, `glass.py` | Control panel, menu, windows for connections, speech settings and instructions, drawing the rounded glass look |
| `words.py`, `english.py` | Language of the menus and messages, English translations |
| `overlay.py`, `voice.py` | Marks on the screen and the agent's cursor, voice input |
| `scribes.py` | Transcribing the microphone with other companies' recognizers or your own server |
| `nano.py` | Transcribing with Cohere Transcribe 2 Nano on this PC |
| `tiny.py`, `engine/` | Transcribing with TinyASR on this PC while you talk, and its engine |
| `pen.py` | Turning text and drawings into pen strokes |
| `video.py`, `sound.py` | Choosing scenes from video files, transcribing speech, reading sound |
| `teller.py`, `ears.py` | Describing a playing video while watching and listening, hearing the PC's sound |
| `kinds.py` | Telling kinds of sound apart, such as laughter, music and sirens |
| `interpret.py` | Translated captions shown while someone is speaking |
| `film.py` | Counting without gaps by collecting screens kept every 0.1 seconds |
| `seeker.py` | Finding a scene by clicking along the playback bar, or by playing the video if it is slow |
| `tally.py` | Counting bounces by following a color |
| `eyes.py`, `player.py` | Watching and reacting with a stream of small pictures, following and clicking moving targets |
| `guide.py`, `labels.py` | Teaching one step at a time, labels that follow moving things |
| `reflex.py`, `snap.py` | Reacting to colors or claps, gathering movement into one picture and counting |
| `shapes.py`, `charts.py` | Placing shapes, text boxes, tables and charts in PowerPoint at once |
| `excel.py`, `folder.py` | Reading and editing the open Excel directly, sorting files in the folder open in File Explorer |
| `clip.py`, `speech.py` | Borrowing the clipboard for a moment, answering with Windows speech |
| `aside.py` | Taking in remarks without stopping the work |
| `easel.py` | Watching the screen while drawing, and fixing missing strokes and leaking colors at once |
| `prompt.py`, `config.py` | Model instructions and tools, lists of companies, models and speech recognizers, prices, remembered settings |
