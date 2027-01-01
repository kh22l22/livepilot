<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="images/logo-dark.svg">
    <img src="images/logo-light.svg" width="330" alt="LivePilot">
  </picture>
</p>
<p align="center">
  <b>말하거나 쓰면, 화면을 보면서 Windows PC를 대신 조작합니다.</b><br>
  Claude, ChatGPT, Gemini, 공개 모델 가운데 골라 쓰세요.
</p>
<p align="center">
  <a href="../README.md">English</a> ·
  <b>한국어</b> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.zh-CN.md">简体中文</a>
</p>
<p align="center">
  <a href="#빠른-시작">빠른 시작</a> ·
  <a href="guide.md">사용 설명서</a> ·
  <a href="guide.md#안전">안전</a>
</p>
<p align="center"><img src="images/hero.ko.png" width="860" alt="LivePilot에 말로 시키면 메모장을 열어 글을 쓰는 모습을 그린 그림"></p>

## 이런 일을 시키세요

| | 이렇게 말하면 됩니다 |
| --- | --- |
| **앱 조작** | "크롬에서 내일 날씨를 찾아 메모장에 적어 줘" |
| **문서와 표** | "이 엑셀 표로 월별 차트를 만들어 줘" |
| **파일 정리** | "이 폴더의 사진을 내용별로 나눠 줘" |
| **영상** | "이 영상에서 제품을 보여 주는 장면을 찾아 줘" |
| **지켜보기** | "화면에 지나가는 공을 세서 크게 띄워 줘" |
| **배우기** | "내가 직접 해 볼게, 누를 곳을 알려 줘" |

일하는 도중에 새로 말하면 바로 방향을 바꿉니다. 마우스를 확실히 움직이거나 키보드를 치면 손을 떼고, `Esc`를 두 번 누르면 멈춥니다.

## 빠른 시작

Windows 10 또는 11, [Python](https://www.python.org/downloads/windows/) 3.11 이상, [Git](https://git-scm.com/downloads/win)이 필요합니다. PowerShell에서 차례로 실행하세요.

```powershell
git clone https://github.com/kh22l22/livepilot.git
cd livepilot
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

`LivePilot.cmd`를 두 번 클릭하면 화면 위쪽에 입력줄이 나옵니다. 입력줄을 오른쪽 클릭해 `연결 설정`에서 쓸 모델을 연결하고, 할 일을 적으세요. 함께 열리는 명령 창은 LivePilot이 도는 곳이니 닫지 말고 최소화해 두세요.

**말로 시키려면** 한 줄을 더 실행하고 마이크 단추를 누르세요.

```powershell
.venv\Scripts\python -m pip install -r requirements-voice.txt
```

막히면 [설치 도움말](guide.md#설치하기)을 보세요.

## 모델 고르기

| | 구독 | API 키 |
| --- | :---: | :---: |
| Claude | | ✓ |
| ChatGPT | ✓ | ✓ |
| Gemini | | ✓ |
| 공개 모델 (Ollama, LM Studio 등) | 이 PC에서 무료 | ✓ |

**Claude와 가장 잘 맞습니다.** Claude에 맞춰 만들었고 시험도 가장 많이 했습니다. ChatGPT는 일부 과제만 시험했고, Gemini와 공개 모델은 아직 과제로 시험하지 않았습니다.

| 모델 | 맞힌 과제 | 시간(중앙값) |
| --- | :---: | :---: |
| Claude Opus 5.6 | 45개 중 45개 | 12.2초 |
| Claude Sonnet 5.6 | 45개 중 45개 | 9.5초 |
| Claude Haiku 5.5 | 45개 중 39개 | 8.4초 |

양식 채우기, 광고 메일만 지우기, 조건에 맞는 가장 싼 기차표 고르기, 집 그리기, 속이는 메일에 넘어가지 않기 같은 과제 15가지를 세 번씩 시켰습니다. 실제 앱이 아니라 시험용으로 만든 연습 바탕 화면에서, 이 버전에는 없는 연결 방식으로 쟀으니 시간은 다를 수 있습니다. [과제 전체와 조건](guide.md#claude-모델-비교)

음성 인식은 이 PC의 Whisper가 기본이고, ElevenLabs, OpenAI, 네이버 클로바 등으로 [바꿀 수 있습니다](guide.md#음성-인식기-고르기).

## Claude Code와 Codex에서 부르기

LivePilot은 MCP 서버이기도 해서, Claude Code와 Codex가 LivePilot으로 이 PC를 조작할 수 있습니다. LivePilot에 API 키를 넣지 않아도 됩니다. LivePilot 폴더에서 둘 중 하나를 실행하고 새 대화에서 시키세요.

```powershell
.\LivePilot.cmd connect claude
```

```powershell
.\LivePilot.cmd connect codex
```

음성 입력과 실시간 지켜보기는 LivePilot 앱에서만 됩니다. [자세히](guide.md#claude-code와-codex에서-부르기)

## 쓰기 전에 알아 두세요

- **화면이 전송됩니다.** 일하는 동안 조작하는 모니터의 화면 전체가 고른 모델의 회사로 갑니다. 보이면 안 되는 창은 닫거나 메뉴에서 가리세요.
- **중요한 단추는 묻고 누릅니다.** 보내기, 삭제, 결제 같은 단추가 그렇습니다. 게임이나 원격 화면처럼 단추 이름을 읽을 수 없는 곳에서는 이 확인이 듣지 않습니다.
- **비밀번호 칸에는 입력하지 않습니다.** 직접 넣으셔야 합니다.
- **비용:** 구독은 그 구독의 한도를, API는 쓴 만큼 요금을 씁니다.

자세한 내용은 [안전](guide.md#안전)에 있습니다.

## 앞으로

지금은 Windows에서만 됩니다. macOS와 Linux도 지원할 계획이며 시기는 정하지 않았습니다.

## 더 알아보기

[사용 설명서](guide.md) · [모델과 요금](guide.md#모델과-요금) · [속도](guide.md#속도) · [시험과 코드 구성](guide.md#시험)

## 라이선스

[MIT 라이선스](../LICENSE)로 공개합니다. 함께 설치되는 패키지와 모델, 함께 들어 있는 [TinyASR 엔진](../livepilot/engine)(Apache 2.0)은 각자의 라이선스를 따릅니다.

<sub>Claude, ChatGPT, Gemini 등은 각 회사의 상표입니다. LivePilot은 이 회사들이 만들거나 보증한 제품이 아닙니다.</sub>
