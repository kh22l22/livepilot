<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="images/logo-dark.svg">
    <img src="images/logo-light.svg" width="330" alt="LivePilot">
  </picture>
</p>
<p align="center">
  <b>说一句或打一行字,它就看着屏幕替你操作 Windows 电脑。</b><br>
  可选用 Claude、ChatGPT、Gemini 或开源模型。
</p>
<p align="center">
  <a href="../README.md">English</a> ·
  <a href="README.ko.md">한국어</a> ·
  <a href="README.ja.md">日本語</a> ·
  <b>简体中文</b>
</p>
<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="guide.en.md">完整说明书(英语)</a>
</p>
<p align="center"><img src="images/hero.zh-CN.png" width="860" alt="示意图:对 LivePilot 说话后,它打开记事本并写下内容"></p>

> [!NOTE]
> 目前应用菜单和完整说明书只有英语版和韩语版。你可以用其他语言下达指令。

## 可以让它做什么

| | 这样说就行 |
| --- | --- |
| **操作应用** | “在 Chrome 里查明天的天气,写到记事本里” |
| **文档和表格** | “用这张 Excel 表做一个按月的图表” |
| **整理文件** | “把这个文件夹里的照片按内容分类” |
| **视频** | “在这个视频里找到介绍产品的画面” |
| **持续观察** | “数一数画面里经过的球,把数字显示在屏幕上” |
| **学习** | “我自己来操作,告诉我该点哪里” |

工作途中再说一句,它会马上改变方向。明显移动鼠标或按下键盘,它就会松手;连按两次 `Esc` 即可停止。

## 快速开始

需要 Windows 10 或 11、[Python](https://www.python.org/downloads/windows/) 3.11 以上版本和 [Git](https://git-scm.com/downloads/win)。在 PowerShell 中依次运行:

```powershell
git clone https://github.com/kh22l22/livepilot.git
cd livepilot
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

双击 `LivePilot.cmd`,屏幕上方会出现输入栏。右键点击输入栏,在 `Connections`(连接设置)里连接要用的模型,然后输入想做的事。同时打开的命令窗口是 LivePilot 运行的地方,请最小化,不要关闭。

**想用语音**,请安装语音组件,重新启动 LivePilot,再点麦克风按钮。它按 Windows 的显示语言识别语音。

```powershell
.venv\Scripts\python -m pip install -r requirements-voice.txt
```

## 选择模型

| | 订阅 | API 密钥 |
| --- | :---: | :---: |
| Claude | | ✓ |
| ChatGPT | ✓ | ✓ |
| Gemini | | ✓ |
| 开源模型(Ollama、LM Studio 等) | 在本机免费运行 | ✓ |

**与 Claude 配合效果最好。** LivePilot 针对 Claude 调整,测试也最多。ChatGPT 只测试了部分任务,Gemini 和开源模型尚未用任务测试。

| 模型 | 正确完成的任务 | 用时(中位数) |
| --- | :---: | :---: |
| Claude Opus 5.6 | 45 个中 45 个 | 12.2 秒 |
| Claude Sonnet 5.6 | 45 个中 45 个 | 9.5 秒 |
| Claude Haiku 5.5 | 45 个中 39 个 | 8.4 秒 |

共 15 项任务,每项 3 次,例如填写表单、只删除广告邮件、挑选符合条件的最便宜车票、画房子、不受欺骗邮件影响。测试在专门制作的练习桌面上进行,不是真实应用;所用的连接方式不包含在此版本中,用时可能不同。[全部任务和条件(英语)](guide.en.md#how-the-claude-models-compare)

语音识别默认使用本机的 Whisper,也可以换成 ElevenLabs、OpenAI 等服务。

## 在 Claude Code 和 Codex 中使用

LivePilot 也是一个 MCP 服务器,Claude Code 和 Codex 可以通过它操作这台电脑,LivePilot 里不需要填 API 密钥。在 LivePilot 文件夹中运行其中一条,然后在新对话里提出要求。

```powershell
.\LivePilot.cmd connect claude
```

```powershell
.\LivePilot.cmd connect codex
```

语音输入和实时观察只能在 LivePilot 应用中使用。[详细说明(英文)](guide.en.md#calling-it-from-claude-code-and-codex)

## 使用前请注意

- **屏幕内容会被发送出去。** 工作期间,它所操作的显示器的整个画面会发送给所选模型的公司。不想被看到的窗口请先关闭或隐藏。
- **按重要按钮前的确认只认识韩语和英语的按钮名称。** 像“发送”“删除”这样的中文按钮,这项检查识别不出来。涉及无法撤销的操作时,请在旁边看着。
- **语音停止只认识韩语口令和英语的 “stop”。** 着急时请连按两次 `Esc`。
- **不会在密码框里输入内容。** 请自己输入。
- **费用:** 订阅会占用该订阅的额度,API 按实际用量计费。

## 今后计划

目前只能在 Windows 上运行。计划支持 macOS 和 Linux,时间未定。

## 许可证

以 [MIT 许可证](../LICENSE)发布。一同安装的软件包和模型，以及附带的 [TinyASR 引擎](../livepilot/engine)(Apache 2.0)，遵循各自的许可证。

<sub>Claude、ChatGPT、Gemini 等名称是各公司的商标。LivePilot 不是这些公司制作或认可的产品。</sub>
