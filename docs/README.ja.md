<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="images/logo-dark.svg">
    <img src="images/logo-light.svg" width="330" alt="LivePilot">
  </picture>
</p>
<p align="center">
  <b>話すか入力するだけで、画面を見ながら Windows PC を代わりに操作します。</b><br>
  Claude、ChatGPT、Gemini、オープンモデルから選べます。
</p>
<p align="center">
  <a href="../README.md">English</a> ·
  <a href="README.ko.md">한국어</a> ·
  <b>日本語</b> ·
  <a href="README.zh-CN.md">简体中文</a>
</p>
<p align="center">
  <a href="#クイックスタート">クイックスタート</a> ·
  <a href="guide.en.md">詳しい説明書(英語)</a>
</p>
<p align="center"><img src="images/hero.ja.png" width="860" alt="LivePilot に話しかけると、メモ帳を開いて文章を書く様子のイラスト"></p>

> [!NOTE]
> アプリのメニューと詳しい説明書は、今のところ英語と韓国語だけです。指示はほかの言語でも出せます。

## できること

| | こう話しかけます |
| --- | --- |
| **アプリの操作** | 「Chrome で明日の天気を調べて、メモ帳に書いて」 |
| **文書と表** | 「この Excel の表から月別のグラフを作って」 |
| **ファイル整理** | 「このフォルダーの写真を内容ごとに分けて」 |
| **動画** | 「この動画から製品を紹介している場面を探して」 |
| **見守り** | 「画面を通るボールを数えて、大きく出して」 |
| **学習** | 「自分でやってみるから、押す場所を教えて」 |

作業中に話しかけると、すぐに方向を変えます。マウスをはっきり動かすかキーを押すと手を離し、`Esc` を 2 回押すと止まります。

## クイックスタート

Windows 10 または 11、[Python](https://www.python.org/downloads/windows/) 3.11 以上、[Git](https://git-scm.com/downloads/win) が必要です。PowerShell で順に実行します。

```powershell
git clone https://github.com/kh22l22/livepilot.git
cd livepilot
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

`LivePilot.cmd` をダブルクリックすると、画面の上に入力バーが出ます。入力バーを右クリックし、`Connections`(接続設定)で使うモデルをつないでから、してほしいことを入力します。一緒に開くコマンド画面では LivePilot が動いています。閉じずに最小化してください。

**声で使うには**、音声用のパッケージを入れて言語を設定します(初期設定は韓国語です)。そのあと PowerShell を開き直し、LivePilot を起動してマイクのボタンを押します。

```powershell
.venv\Scripts\python -m pip install -r requirements-voice.txt
setx LIVEPILOT_VOICE_LANGUAGE ja
```

## モデルを選ぶ

| | サブスクリプション | API キー |
| --- | :---: | :---: |
| Claude | | ✓ |
| ChatGPT | ✓ | ✓ |
| Gemini | | ✓ |
| オープンモデル(Ollama、LM Studio など) | この PC で無料 | ✓ |

**Claude でいちばんよく動きます。** Claude に合わせて作り、試験も最も多く行いました。ChatGPT は一部の課題だけを試し、Gemini とオープンモデルはまだ課題で試していません。

| モデル | 正しくできた課題 | 時間(中央値) |
| --- | :---: | :---: |
| Claude Opus 5.6 | 45 件中 45 件 | 12.2 秒 |
| Claude Sonnet 5.6 | 45 件中 45 件 | 9.5 秒 |
| Claude Haiku 5.5 | 45 件中 39 件 | 8.4 秒 |

フォームの入力、広告メールだけの削除、条件に合う最安の切符選び、家の絵、だますメールに従わないことなど、15 の課題を 3 回ずつ行いました。実際のアプリではなく、試験用に作った練習用デスクトップで、この版にはない接続方法で測った結果なので、時間は変わることがあります。[全課題と条件(英語)](guide.en.md#how-the-claude-models-compare)

音声認識は、この PC の Whisper が初期設定です。ElevenLabs や OpenAI などにも切り替えられます。

## Claude Code と Codex から使う

LivePilot は MCP サーバーでもあり、Claude Code と Codex から LivePilot を通してこの PC を操作できます。LivePilot に API キーは要りません。LivePilot のフォルダーでどちらかを実行し、新しい会話で頼んでください。

```powershell
.\LivePilot.cmd connect claude
```

```powershell
.\LivePilot.cmd connect codex
```

音声入力とリアルタイムの見守りは LivePilot アプリだけで使えます。[詳しく(英語)](guide.en.md#calling-it-from-claude-code-and-codex)

## 使う前に

- **画面が送信されます。** 作業中は、操作しているモニターの画面全体が、選んだモデルの会社に送られます。見られて困るウィンドウは閉じるか隠してください。
- **大事なボタンの前の確認は、韓国語と英語のボタン名だけが対象です。**「送信」「削除」のような日本語のボタンは、この仕組みでは見分けられません。取り消せない作業は、そばで見ていてください。
- **声で止める言葉は韓国語と英語の「stop」だけです。** 急ぐときは `Esc` を 2 回押してください。
- **パスワード欄には入力しません。** ご自身で入力してください。
- **費用:** サブスクリプションはその利用枠を使い、API は使った分だけ料金がかかります。

## 今後の予定

今は Windows だけで動きます。macOS と Linux にも対応する予定ですが、時期は決まっていません。

## ライセンス

[MIT ライセンス](../LICENSE)で公開しています。一緒にインストールされるパッケージとモデルは、それぞれのライセンスに従います。

<sub>Claude、ChatGPT、Gemini などは各社の商標です。LivePilot は各社が作った製品でも、認めた製品でもありません。</sub>
