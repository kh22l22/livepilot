"""화면에 나오는 한국어 글과 영어 번역. {} 자리에는 값이 들어가고, 순서가 다르면 {1}처럼 번호를 적는다."""

ENGLISH = {
    "plan: ChatGPT 구독이나 Ollama로 쓴다, api: 쓴 만큼 낸다 (기본: 지난번에 고른 것, 처음에는 api)":
        "plan: use a ChatGPT subscription or Ollama, api: pay for what you use (default: your last choice, at first api)",
    "ChatGPT 구독에 로그인":
        "sign in to a ChatGPT subscription",
    "Anthropic은 Claude 구독을 다른 회사 프로그램에서 쓰지 못하게 합니다. API 키로 연결하세요.":
        "Anthropic does not let other companies' programs use Claude subscriptions. Connect with an API key.",
    "실시간으로 PC를 조작하는 에이전트": "Real-time agent that operates your PC",
    "이름": "NAME",
    "사용할 모델. models 명령으로 이름을 볼 수 있다 (기본: 지난번에 고른 것, 처음에는 opus)":
        "model to use; the models command lists the names (default: your last choice, at first opus)",
    "말을 글로 바꿀 음성 인식기. scribes 명령으로 이름을 볼 수 있다 (기본: 지난번에 고른 것, 처음에는 이 PC의 whisper)":
        "speech recognizer that turns your voice into text; the scribes command lists the names (default: your "
        "last choice, at first Whisper on this PC)",
    "조작할 모니터 번호 (기본: 주 모니터)": "number of the monitor to operate (default: the main one)",
    "초": "SECONDS",
    "커서 이동 시간, 0이면 순간 이동": "time the cursor takes to move; 0 jumps at once",
    "달러": "DOLLARS",
    "이 비용마다 계속할지 묻는다 (API)": "ask whether to go on each time this much is spent (API)",
    "패널 없이 작업 하나 처리": "do one task without the panel",
    "지연 시간 측정": "measure delays",
    "모델 응답 시간도 측정 (API로만, 요금 발생)": "also measure the model's response time (API only, costs money)",
    "고를 수 있는 모델 보기": "list the models you can choose",
    "고를 수 있는 음성 인식기 보기": "list the speech recognizers you can choose",
    "실행 환경 점검": "check that everything needed is ready",
    "{}는 구독으로 쓸 수 없습니다. --account api로 쓰세요.": "{} can't be used with a subscription. Use --account api.",
    "Claude Code나 Codex에서 LivePilot을 부를 수 있게 등록 (MCP)": "let Claude Code or Codex call LivePilot (MCP)",
    "{}를 찾지 못했습니다. 설치한 뒤 다시 하거나, 이 명령을 직접 실행하세요:":
        "{} was not found. Install it and try again, or run this command yourself:",
    "{}에 등록했습니다. 새 대화를 열고 \"livepilot으로 메모장 열어 줘\"처럼 시켜 보세요.":
        "Added to {}. Start a new conversation and try something like \"open Notepad with livepilot\".",
    "{}에서 다시 조작하려고 합니다. 계속할까요?": "{} wants to operate this PC again. Continue?",
    "{} · 이 PC를 조작 중": "{} · operating this PC",
    "{} · 멈춤": "{} · stopped",
    "정지": "Stop",
    "정지: Esc 두 번": "Stop: Esc twice",
    "다음 동작을 기다리는 중": "Waiting for the next action",
    "다시 조작하려고 하면 먼저 묻습니다.": "You will be asked before it goes on.",
    "로그인이 끝나지 않았습니다.": "Sign-in was not completed.",
    "브라우저에서 로그인을 마쳐 주세요.": "Please finish signing in in your browser.",
    "{} 구독({})에 로그인했습니다.": "Signed in to your {} subscription ({}).",
    "(이 PC에서 Ollama를 찾지 못했습니다)": "(Ollama was not found on this PC)",
    "(연결 설정에서 주소와 모델을 넣으세요)": "(enter an address and a model in Connections)",
    "  ({} 필요)": "  (needs {})",
    "  실패: {}": "  Failed: {}",
    "\n  (첫 동작까지 {:.2f}초)": "\n  ({:.2f} s to the first action)",
    "\n! 마우스와 키보드를 넘겨드렸습니다. 이어서 하려면 {}, 끝내려면 Esc 두 번을 누르세요.":
        "\n! The mouse and keyboard are yours. Press {} to let LivePilot continue, or Esc twice to end.",
    "정지: Esc 두 번 · 일시정지/이어서: {}": "Stop: Esc twice · Pause/continue: {}",
    "{:<34}중앙값 {:7.1f} ms   95% {:7.1f} ms": "{:<34}median {:7.1f} ms   95% {:7.1f} ms",
    "화면 {}x{} → 모델 {}x{}, 캡처 {}": "Screen {}x{} → model {}x{}, capture {}",
    "화면 → 전송용 JPEG": "Screen → JPEG to send",
    "누를 대상 안전 확인": "Safety check of the click target",
    "변화 감지 → 반응 준비": "Change noticed → ready to react",
    "모델 응답 시간은 Claude로만 잽니다. 다른 모델은 작업할 때 패널의 기록에 나옵니다.":
        "Model response time is measured with Claude only. For other models, see the log in the panel while they "
        "work.",
    "{} 첫 글자": "{} first character",
    "{} 답변 끝": "{} end of reply",
    "비용 약 ${:.4f}": "Cost about ${:.4f}",
    "[확인] 소리 종류 구별: 사용 가능": "[OK] Telling sounds apart: ready",
    "[선택] 소리 종류 구별: python -m livepilot.kinds 를 실행하면 모델(약 22MB)을 내려받습니다.":
        "[Optional] Telling sounds apart: run python -m livepilot.kinds to download the model (about 22 MB).",
    "mss(느림)": "mss (slow)",
    "[확인] 화면 캡처: {}x{}, {}": "[OK] Screen capture: {}x{}, {}",
    "[문제] 화면 캡처: {}": "[Problem] Screen capture: {}",
    "[확인] {}": "[OK] {}",
    "[문제] {}": "[Problem] {}",
    "[선택] {}": "[Optional] {}",
    "[확인] 음성 입력: {}": "[OK] Voice input: {}",
    "Claude 로그인: {} 사용 가능": "Claude signed in: {} is available",
    "Claude 로그인: {}": "Claude sign-in: {}",
    "ChatGPT 구독 로그인: {}": "ChatGPT subscription signed in: {}",
    "이 PC에서 Ollama를 찾지 못했습니다.": "Ollama was not found on this PC.",
    "없음": "none",
    "Ollama에서 쓸 수 있는 모델: {}": "Models available in Ollama: {}",
    "공개 모델 서버에 연결하지 못했습니다: {}": "Could not connect to the open-model server: {}",
    "공개 모델 서버의 모델: {}": "Models on the open-model server: {}",
    "있음": "found",
    "{} API 키: {}": "{} API key: {}",
    "{}로": "to {}",
    "연결해 두신 서버로": "to the server you connected",
    "Ollama 클라우드로": "to Ollama's cloud",
    "이 PC의 모델로만": "only to the model on this PC",
    "멈췄습니다.": "Stopped.",
    "지금까지 {}번 판단했고 약 ${:.2f}를 썼습니다. 계속할까요?": "{} decisions so far, about ${:.2f} spent. Continue?",
    "지금까지 {}번 판단했고 구독 한도를 썼습니다. 계속할까요?": "{} decisions so far, using your subscription's allowance. Continue?",
    "지금까지 {}번 판단했습니다. 계속할까요?": "{} decisions so far. Continue?",
    "작업을 멈췄습니다: {}": "The task was stopped: {}",
    "표시한 곳을 직접 해 보세요. 하시면 바로 다음으로 넘어갑니다. 막히면 말씀하세요.":
        "Try the marked spot yourself. The next step follows as soon as you do. If you get stuck, just say so.",
    "보이는 대로 설명하겠습니다. 그만 들으려면 정지를 누르거나 말씀하세요.": "I'll describe what I see. To end it, press Stop or say so.",
    "다른 언어": "another language",
    " {}로 옮겨": ", translated into {},",
    "받아쓴 글만 {} 갑니다.": "Only the transcript goes {}.",
    "끝나면 받아쓴 글이 {} 갑니다.": "When it ends, the transcript goes {}.",
    "PC에서 나는 말을{} 화면 아래에 자막으로 띄웁니다. 그만 보려면 정지를 누르거나 말씀하세요. 마이크는 듣지 않습니다. {}":
        "Speech playing on the PC{} appears as captions at the bottom of the screen. To end it, press Stop or "
        "say so. The microphone is not used. {}",
    " PC에서 나는 소리도 듣습니다. 마이크는 듣지 않고, 받아쓴 글만 {} 갑니다.":
        " I also hear the sound playing on the PC. The microphone is not used, and only the transcript goes {}.",
    "영상을 살펴보고 있습니다. 그동안 PC를 쓰셔도 됩니다.": "Looking through the video. You can use the PC meanwhile.",
    "영상 '{}'을 분석할까요? 고른 장면의 그림과 말소리를 받아쓴 글이 {} 갑니다.":
        "Analyze the video '{}'? Pictures of selected scenes and a transcript of the speech go {}.",
    "한국어": "Korean",
    "영어": "English",
    "일본어": "Japanese",
    "중국어": "Chinese",
    "스페인어": "Spanish",
    "프랑스어": "French",
    "독일어": "German",
    "허용": "Allow",
    "이번 작업 동안 계속 허용": "Allow for the rest of this task",
    "거부": "Deny",
    "모델이 안전 정책에 따라 이 요청을 거절했습니다.": "The model declined this request under its safety policy.",
    "빠른 모드 한도에 걸려 1분 동안 보통 속도로 처리합니다.": "Fast mode hit its limit, so replies run at normal speed for one minute.",
    "대화가 길어져 요점을 정리하고 이어갑니다.": "The conversation got long, so I'm summarizing it and carrying on.",
    "로그인 정보가 올바르지 않습니다. 메뉴의 '연결 설정'에서 API 키를 다시 넣거나 `ant auth login`으로 로그인하세요.":
        "The sign-in details are not valid. Enter the API key again under 'Connections' in the menu, or sign in "
        "with `ant auth login`.",
    "이 계정으로는 이 모델을 쓸 수 없습니다. Claude Console에서 권한과 데이터 보존 설정을 확인하세요.":
        "This account can't use this model. Check its permissions and data retention settings in Claude Console.",
    "요청 한도에 걸렸습니다. 잠시 뒤에 다시 시도하세요.": "Rate limit reached. Try again in a moment.",
    "API 크레딧이 부족합니다. Claude Console의 Billing에서 확인하세요.": "You are out of API credit. Check Billing in Claude Console.",
    "Claude API에 연결하지 못했습니다. 네트워크를 확인하세요.": "Could not connect to the Claude API. Check your network.",
    "Claude API 오류({}): {}": "Claude API error ({}): {}",
    "Claude API에 로그인되어 있지 않습니다. 메뉴의 '연결 설정'에서 API 키를 넣거나 `ant auth login`으로 로그인하세요.":
        "You are not signed in to the Claude API. Enter an API key under 'Connections' in the menu, or sign in "
        "with `ant auth login`.",
    "요청에 실패했습니다: {}": "The request failed: {}",
    "멈추지 않고 바로 반영했습니다.": "Applied right away, without stopping.",
    "엑셀에 인터넷이나 다른 프로그램과 이어지는 수식을 넣으려고 합니다: {}":
        "About to put a formula into Excel that connects to the internet or another program: {}",
    "Windows나 프로그램이 쓰는 폴더의 파일을 옮기려고 합니다. ({})": "About to move files in a folder used by Windows or a program. ({})",
    "새 시트": "new sheet",
    "칸": "cells",
    "서식": "formatting",
    "차트": "charts",
    "클릭 {}": "Click {}",
    "오른쪽 클릭 {}": "Right-click {}",
    "가운데 클릭 {}": "Middle-click {}",
    "더블클릭 {}": "Double-click {}",
    "세 번 클릭 {}": "Triple-click {}",
    "이동 {}": "Move {}",
    "끌기 → {}": "Drag → {}",
    "마우스 누르기": "Press the mouse button",
    "마우스 놓기": "Release the mouse button",
    "스크롤 {} {}": "Scroll {} {}",
    "입력 “{}”": "Type “{}”",
    "키 {}": "Key {}",
    "키 누르고 있기 {}": "Hold key {}",
    "{}초 기다리기": "Wait {} s",
    "펜으로 쓰기 “{}”": "Write with the pen “{}”",
    "펜으로 그리기 {}획": "Draw with the pen, strokes: {}",
    "색칠하기 {}곳": "Fill with color, areas: {}",
    "{}초 동안 계속 지켜보며 반응하기": "Keep watching and reacting for {} s",
    "{}초 동안 보고 판단해서 누르기": "Watch, judge and click for {} s",
    "소리를 듣고": "sound",
    "색을 보고": "color",
    "{} 계속 반응하기 {}초": "Keep reacting to {} for {} s",
    "영상에서 장면 찾기 “{}”": "Find a scene in the video “{}”",
    "최대 {}초 동안 횟수 세기": "Count for up to {} s",
    "직접 해 보도록 알려 주기 ({}단계)": "Show you how to do it yourself (steps: {})",
    "{}초 동안 이름표 붙이기": "Label things for {} s",
    "창 가져오기 “{}”": "Bring window “{}”",
    "방금 {}초 동안의 움직임 보기": "Look at the last {} s of movement",
    "{}초 동안의 움직임 보기": "Watch movement for {} s",
    "보이는 대로 설명 (최대 {:.0f}초)": "Describe what is on screen (up to {:.0f} s)",
    "영상 분석 “{}”": "Analyze video “{}”",
    "한 번에 넣기 {}자": "Paste at once, characters: {}",
    "글 읽어 오기": "Read text",
    "도형과 글 {}개 한 번에 놓기": "Place at once, shapes and texts: {}",
    "엑셀 내용 읽기": "Read Excel contents",
    "엑셀 고치기 ({})": "Edit Excel ({})",
    "폴더에 든 사진 보기": "Look at the pictures in the folder",
    "폴더에 든 파일 보기": "Look at the files in the folder",
    "파일 {}개 나누고 이름 바꾸기": "Sort and rename files: {}",
    "폴더 만들기": "Create folders",
    "화면이 준비되기를 기다리기": "Wait until the screen is ready",
    "확대해서 보기": "Zoom in",
    "화면 감시": "Watch the screen",
    "화면에 표시": "Mark on the screen",
    "ChatGPT 계정": "ChatGPT account",
    "로그인했습니다. 이 창은 닫으셔도 됩니다.": "Signed in. You can close this window.",
    "로그인하지 않았습니다. 이 창은 닫으셔도 됩니다.": "Not signed in. You can close this window.",
    "로그인을 마치지 않아 그만두었습니다.": "Sign-in was not finished, so it was cancelled.",
    "로그인 답이 이번 요청의 것이 아니어서 받지 않았습니다. 다시 로그인하세요.":
        "The sign-in reply did not belong to this request, so it was rejected. Please sign in again.",
    "ChatGPT에서 허락하지 않으셔서 로그인하지 않았습니다.": "Access was not allowed in ChatGPT, so you are not signed in.",
    "알 수 없는 오류": "unknown error",
    "로그인하지 못했습니다: {}": "Could not sign in: {}",
    "이 PC의 등록 번호를 받지 못했습니다. 다시 로그인하세요.": "Could not get a registration number for this PC. Please sign in again.",
    "고르신 것과 다른 계정으로 로그인하셨습니다.": "You signed in with a different account from the one you chose.",
    "로그인은 했지만 구독을 쓰는 것은 허락하지 않으셨습니다. 다시 로그인해 허락하거나 API 키로 연결하세요.":
        "You signed in but did not allow use of your subscription. Sign in again and allow it, or connect with "
        "an API key.",
    "로그인 답을 확인하지 못했습니다: {}": "Could not verify the sign-in reply: {}",
    "ChatGPT 로그인 서버가 답하지 않습니다({}). 잠시 뒤에 다시 시도하세요.":
        "The ChatGPT sign-in server is not responding ({}). Try again in a moment.",
    "ChatGPT 구독에 로그인되어 있지 않습니다. '연결 설정'에서 로그인하세요.":
        "You are not signed in to a ChatGPT subscription. Sign in under 'Connections'.",
    "'{}' 모델을 모릅니다. {} 가운데 고르거나, 공개 모델은 open:모델이름으로 쓰세요.":
        "Unknown model '{}'. Choose one of {}, or write an open model as open:model-name.",
    "'{}' 음성 인식기를 모릅니다. scribes 명령으로 고를 수 있는 이름을 볼 수 있습니다.":
        "Unknown speech recognizer '{}'. The scribes command lists the names you can choose.",
    "공개 모델": "Open models",
    "구독": "Subscription",
    "주소와 키": "Address and key",
    "Opus 5.5 빠름": "Opus 5.5 Fast",
    "이 PC": "This PC's",
    "네이버 클로바": "Naver Clova",
    "리턴제로": "ReturnZero",
    "내 서버": "My server",
    "Whisper (알아서 고르기)": "Whisper (automatic)",
    "소머즈": "Sommers",
    "느긋하게": "Slow",
    "보통": "Normal",
    "빠르게": "Fast",
    "저장": "Save",
    "저장됨 ✓": "Saved ✓",
    "환경 변수 ✓": "Environment ✓",
    "Google은 AI Pro·Ultra 구독을 다른 회사 프로그램에서 쓰지 못하게 합니다. API 키로 연결하세요.":
        "Google does not let other companies' programs use AI Pro or Ultra subscriptions. Connect with an API key.",
    "확인하는 중…": "Checking…",
    "다시 찾기": "Search again",
    "찾는 중…": "Searching…",
    "서버 주소": "Address",
    "모델 이름": "Model name",
    "불러오기": "Load",
    "LM Studio, vLLM, OpenRouter처럼 OpenAI와 같은 방식으로 답하는 서버면 됩니다.":
        "Any server that answers the way OpenAI does will work, such as LM Studio, vLLM or OpenRouter.",
    "서버 저장": "Save server",
    "API 키": "API key",
    "로그인됨: {}": "Signed in: {}",
    "로그인 안 됨": "Not signed in",
    "로그아웃": "Sign out",
    "ChatGPT에서 로그아웃했습니다.": "Signed out of ChatGPT.",
    " OpenAI에는 알리지 못했으니 ChatGPT 설정의 보안에서 LivePilot 연결을 끊어 주세요.":
        " OpenAI could not be told, so please disconnect LivePilot under Security in ChatGPT's settings.",
    "이 PC에서 Ollama를 찾지 못했습니다. ollama.com에서 설치해 켜면 여기에 나옵니다.":
        "Ollama was not found on this PC. Install it from ollama.com and start it, and it will show up here.",
    "쓸 수 있는 모델 {}개: {}": "Available models ({}): {}",
    "Ollama는 켜져 있지만, 화면을 보고 도구를 쓰는 모델이 없습니다. gemma4나 qwen3.5를 내려받으세요.":
        "Ollama is running, but it has no model that can see the screen and use tools. Download gemma4 or qwen3.5.",
    "모델 목록을 받지 못했습니다: {}": "Could not get the list of models: {}",
    "모델 {}개를 찾았습니다. 쓸 것만 남기고 저장하세요.": "Found {} models. Keep only the ones you want, then save.",
    "저장했습니다. 모델은 메뉴에서 고를 수 있습니다.": "Saved. You can choose the model in the menu.",
    "말을 글로 바꿔 줄 곳": "What turns your voice into text",
    "고르면 마이크에 대고 한 말의 소리가 그 회사로 나가고, 요금은 그 회사의 계정에 붙습니다. 이 PC에서 받아쓰는 것은 키도 요금도 없고 소리가 나가지 않습니다. 빈칸으로 저장하면 지웁니다.":
        "If you choose one of these, the sound of what you say into the microphone goes to that company, which "
        "bills your account there. Transcribing on this PC needs no key, costs nothing, and sends no sound out. Save "
        "an empty field to delete it.",
    "{} 주소": "{} address",
    "{} 키": "{} key",
    "OpenAI와 같은 방식(/audio/transcriptions)으로 받아쓰는 서버면 됩니다. 주소는 /v1까지 적으세요.":
        "Any server that transcribes the way OpenAI does (/audio/transcriptions) will work. Include /v1 in the "
        "address.",
    "키(있으면)": "Key (if any)",
    "늘 지켜 줬으면 하는 것": "What LivePilot should always keep to",
    "예: 파일은 항상 바탕 화면의 '작업' 폴더에 저장해 줘. 답은 한두 문장으로 해 줘.":
        "Example: Always save files in the 'Work' folder on my desktop. Answer in one or two sentences.",
    "지침을 저장했습니다. 다음 지시부터 따릅니다.": "Instructions saved. They apply from your next request.",
    "LivePilot 연결 설정": "LivePilot – Connections",
    "LivePilot 음성 인식 설정": "LivePilot – Speech settings",
    "LivePilot 내 지침": "LivePilot – My instructions",
    "안전 확인 기능(UI Automation)을 시작하지 못했습니다: {}": "Could not start the safety check (UI Automation): {}",
    "보안 창({})은 사용자가 직접 조작해야 합니다.": "You have to operate the security window ({}) yourself.",
    "'{}' {}을(를) 누르려고 합니다. ({})": "About to press the {1} '{0}'. ({2})",
    "조작할 대상이 무엇인지 확인하지 못했습니다. 진행할까요? ({})": "Could not tell what this would act on. Go ahead? ({})",
    "휴지통으로 끌어다 놓으려고 합니다.": "About to drop something into the Recycle Bin.",
    "비밀번호 칸에는 입력하지 않습니다. 사용자가 직접 입력해야 합니다.": "LivePilot does not type into password fields. Please enter it yourself.",
    "명령을 실행하려고 합니다. ({})": "About to run a command. ({})",
    "메시지가 전송될 수 있습니다. ({})": "This may send a message. ({})",
    "선택한 항목을 삭제하려고 합니다. ({})": "About to delete the selected items. ({})",
    "버튼": "button",
    "링크": "link",
    "메뉴": "menu",
    "화면 이미지를 JPEG로 만들지 못했습니다.": "Could not turn the screen image into a JPEG.",
    "화면을 캡처하지 못했습니다. 화면이 잠겨 있는지 확인하세요.": "Could not capture the screen. Check whether it is locked.",
    "화면을 읽지 못하고 있습니다. 화면이 잠겨 있지 않은지 확인하고 다시 시켜 주세요.":
        "The screen can't be read. Check that it is not locked, then ask again.",
    "start()를 먼저 부르세요.": "Call start() first.",
    "영역 {}이 비어 있습니다. [x0, y0, x1, y1] 순서로 주세요.": "Region {} is empty. Give it in the order [x0, y0, x1, y1].",
    "주소": "address",
    "아이디": "ID",
    "키": "key",
    "{}: {}가 없습니다. 메뉴의 '음성 인식'에서 '음성 인식 설정'을 열어 넣어 주세요.":
        "{}: {} missing. Open 'Speech recognition' > 'Speech settings' in the menu and enter it.",
    "답이 너무 늦어 그만 기다렸습니다. 다시 말해 주세요.": "The reply took too long, so I stopped waiting. Please say it again.",
    "연결하지 못했습니다. 인터넷이나 서버 주소를 확인해 주세요.": "Could not connect. Check your internet connection or the server address.",
    "키에 쓸 수 없는 글자가 있습니다. 메뉴의 '음성 인식 설정'에서 키를 다시 넣어 주세요.":
        "The key contains characters that can't be used. Enter it again under 'Speech settings' in the menu.",
    "알아볼 수 없는 답이 왔습니다.": "The reply could not be understood.",
    "방금 한 말을 받아쓰지 못했습니다. {}: {}": "Could not transcribe what you just said. {}: {}",
    "한국어, 영어, 일본어, 중국어만 알아듣습니다.": "It only understands Korean, English, Japanese and Chinese.",
    "받아쓰기에 실패했다는 답이 왔습니다.": "The reply said the transcription failed.",
    "키는 맞지만 음성 인식 권한이 꺼져 있습니다. 그 회사의 API 키 설정에서 음성 인식(Speech to Text) 권한을 켜 주세요.":
        "The key is right, but speech recognition is turned off for it. Turn on the Speech to Text permission in "
        "that company's API key settings.",
    "키가 맞지 않거나 이 기능을 쓸 권한이 없습니다. 메뉴의 '음성 인식 설정'에서 키를 확인해 주세요.":
        "The key is wrong or has no permission for this. Check it under 'Speech settings' in the menu.",
    "사용 한도나 잔액이 다 됐습니다. 그 회사의 계정 화면에서 확인해 주세요.":
        "Your limit or balance is used up. Check your account page at that company.",
    "요청이 거절됐습니다({}). {}": "The request was rejected ({}). {}",
    "Windows 음성을 쓸 수 없습니다: {}": "Windows speech can't be used: {}",
    "PC에서 나는 소리를 듣지 못해 화면만 보고 설명합니다.": "The PC's sound can't be heard, so I'm describing from the picture alone.",
    "PC에서 아무 소리도 나지 않아 화면만 보고 설명합니다. 소리가 있는 영상이라면 음소거를 풀어 주세요. 소리가 나면 바로 함께 듣습니다.":
        "The PC is silent, so I'm describing from the picture alone. If the video has sound, unmute it. I'll "
        "listen as soon as there is sound.",
    "이 Windows에서는 패널을 캡처에서 숨길 수 없어 모델에게도 보입니다.":
        "This version of Windows can't hide the panel from screen capture, so the model sees it too.",
    "그만 듣기": "Stop listening",
    "말로 시키기": "Speak a request",
    "정지 (Esc 두 번)": "Stop (Esc twice)",
    "이어서 하기": "Continue",
    "잠깐 멈추기": "Pause",
    "접기 (하던 일은 계속합니다)": "Fold (work goes on)",
    "사용량 관리": "Manage usage",
    "작업 중…": "Working…",
    "멈춤 · 직접 조작하세요": "Paused · it's all yours",
    "답을 기다리는 중": "Waiting for your answer",
    "진행하려면 단추를 누르거나 입력해 주세요. 말로는 거부와 멈추기만 받습니다.":
        "To go ahead, press the button or type your answer. By voice, only deny and stop are accepted.",
    "모델": "Model",
    "음성 인식": "Speech recognition",
    "움직이는 속도": "Cursor speed",
    "모델에게 가릴 프로그램": "Programs hidden from the model",
    "{}개": "{}",
    "Windows와 같게": "Same as Windows",
    "언어 (Language)": "Language (언어)",
    "연결 설정…": "Connections…",
    "내 지침…": "My instructions…",
    "영상 파일 분석하기…": "Analyze a video file…",
    "재생 중인 영상 설명 듣기…": "Describe the video that's playing…",
    "소리로 답하기 끄기": "Turn off spoken answers",
    "소리로 답하기 켜기": "Turn on spoken answers",
    "화면에 남은 표시 지우기": "Clear marks on the screen",
    "기록 접기": "Fold the log",
    "기록 펼치기": "Open the log",
    "LivePilot 끄기": "Quit LivePilot",
    "ChatGPT 구독 사용 중": "Using ChatGPT subscription",
    "모델 찾기…": "Find models…",
    "서버 주소 넣기…": "Enter a server address…",
    "이 PC에서 (소리가 나가지 않음)": "On this PC (sound stays here)",
    "다른 곳에서 (소리가 그곳으로 나감)": "Elsewhere (sound is sent there)",
    "{} 넣기…": "Enter {}…",
    "음성 인식 설정…": "Speech settings…",
    "고르면 모델의 화면에서 가려집니다": "Choose a program to hide it from the model",
    "지금 닫혀 있음": "Not open now",
    " 쓴 만큼 요금이 나갑니다.": " You pay for what you use.",
    "다음 지시부터 {}({})로 처리합니다.{}": "Your next request will use {} ({}).{}",
    "소리는 이 PC에서만 글로 바뀝니다.": "Sound is turned into text on this PC only.",
    "적어 둔 서버": "the server you entered",
    "마이크를 켜면 말한 소리가 {}로 나갑니다.": "When the microphone is on, the sound of your voice goes to {}.",
    "음성 인식: {}. {}": "Speech recognition: {}. {}",
    "ChatGPT 구독으로 쓰려면 로그인하세요.": "Sign in to use your ChatGPT subscription.",
    "{}에 연결할 키나 주소를 넣어 주세요.": "Enter a key or an address to connect {}.",
    "연결 설정": "Connections",
    "나중에": "Later",
    "{} 구독({})에 로그인했습니다. 할 일을 입력하세요.": "Signed in to your {} subscription ({}). Type what you want done.",
    "ChatGPT 구독으로 사용합니다\nLivePilot의 요청은 ChatGPT 구독 한도에서 나갑니다. 쓴 양과 한도는 ChatGPT 설정에서 볼 수 있습니다.":
        "Using your ChatGPT subscription\nLivePilot's requests count toward your ChatGPT subscription's limit. "
        "ChatGPT's settings show your usage and limits.",
    "확인": "OK",
    "ChatGPT에서 사용량과 한도를 확인할 수 있습니다.": "You can check your usage and limits in ChatGPT.",
    "닫기": "Close",
    "음성 입력을 켜지 못했습니다: {}": "Could not turn on voice input: {}",
    "듣고 있습니다({}). '멈춰'라고 말하면 바로 멈춥니다.": "Listening ({}). Say 'stop' to stop at once.",
    "분석할 영상 고르기": "Choose a video to analyze",
    "영상": "Videos",
    "모든 파일": "All files",
    "이 영상 내용을 시간 순서대로 정리해 줘": "Summarize this video in order, with times",
    "지금 화면에 재생되는 영상을 소리까지 들으면서 바로바로 설명해 줘":
        "Describe the video playing on my screen as it goes, listening to its sound too",
    "모델에게 보이지 않게 가렸습니다. 다음에 열어도 유지됩니다.": "Hidden from the model. It stays hidden next time too.",
    "이제 모델에게 보입니다.": "The model can see it now.",
    "소리로 답하지 않습니다.": "Answers are no longer spoken.",
    "이제 결과와 질문을 소리로도 알려 드립니다.": "Results and questions will now be spoken too.",
    "이제 소리로도 답하겠습니다.": "I'll answer out loud from now on.",
    "마우스를 움직이셔서 멈췄습니다. 이어서 하려면 ▶를 누르세요.": "Paused because you moved the mouse. Press ▶ to continue.",
    "키보드를 치셔서 멈췄습니다. 방금 누르신 글자가 작업 중인 창에 들어갔을 수 있습니다. 이어서 하려면 ▶를 누르세요.":
        "Paused because you typed. The keys you just pressed may have gone into the window being worked on. "
        "Press ▶ to continue.",
    "완료": "Done",
    "약 ${:.3f} · ": "About ${:.3f} · ",
    "판단 {}번": "Decisions: {}",
    "지시 후 첫 동작까지 {:.2f}초": "{:.2f} s from request to first action",
    "반응 {:.2f}초": "Response {:.2f} s",
    "컴퓨터 제어": "Control the computer",
    "음성을 준비하는 중…": "Getting voice ready…",
    "계속": "Continue",
    "그만": "Stop",
    "마이크를 쓰려면 추가 설치가 필요합니다. livepilot 폴더에서 실행하세요:\n.venv\\Scripts\\python -m pip install sounddevice":
        "The microphone needs one more package. Run this in the livepilot folder:\n.venv\\Scripts\\python -m pip "
        "install sounddevice",
    "말소리를 알아들으려면 추가 설치가 필요합니다. livepilot 폴더에서 실행하세요:\n.venv\\Scripts\\python -m pip install -r "
    "requirements-voice.txt\n처음 켤 때 음성 인식 모델({}, small 기준 약 0.5GB)을 Hugging Face에서 내려받습니다.":
        "Understanding speech needs a few more packages. Run this in the livepilot "
        "folder:\n.venv\\Scripts\\python -m pip install -r requirements-voice.txt\nThe first time you turn it "
        "on, the speech model ({}, about 0.5 GB for small) is downloaded from Hugging Face.",
    "Cohere Transcribe 2 Nano를 쓰려면 추가 설치가 필요합니다. livepilot 폴더에서 실행하세요:\n.venv\\Scripts\\python -m pip "
    "install -r requirements-voice.txt\n처음 켤 때 모델(약 0.5GB)을 Hugging Face에서 내려받습니다.":
        "Cohere Transcribe 2 Nano needs one more package. Run this in the livepilot "
        "folder:\n.venv\\Scripts\\python -m pip install -r requirements-voice.txt\nThe first time you turn it "
        "on, the model (about 0.5 GB) is downloaded from Hugging Face.",
    "TinyASR을 쓰려면 추가 설치가 필요합니다. livepilot 폴더에서 실행하세요:\n.venv\\Scripts\\python -m pip install -r "
    "requirements-voice.txt\n처음 켤 때 모델(약 40MB)을 Hugging Face에서 내려받습니다.":
        "TinyASR needs one more package. Run this in the livepilot folder:\n.venv\\Scripts\\python -m pip install -r "
        "requirements-voice.txt\nThe first time you turn it on, the model (about 40 MB) is downloaded from Hugging Face.",
    "TinyASR은 이 언어({})를 알아듣지 못합니다. 메뉴의 '음성 인식'에서 Whisper를 골라 주세요.":
        "TinyASR does not understand this language ({}). Choose Whisper under 'Speech recognition' in the menu.",
    "이 PC에서는 TinyASR을 쓸 수 없습니다. 메뉴의 '음성 인식'에서 Whisper를 골라 주세요.":
        "TinyASR cannot run on this PC. Choose Whisper under 'Speech recognition' in the menu.",
    "Cohere Transcribe 2 Nano는 이 언어({})를 알아듣지 못합니다. 메뉴의 '음성 인식'에서 Whisper를 골라 주세요.":
        "Cohere Transcribe 2 Nano does not understand this language ({}). Choose Whisper under 'Speech recognition' in "
        "the menu.",
    "쓸 수 있는 마이크가 없습니다. 마이크를 꽂고 패널의 마이크 단추를 다시 눌러 주세요. 이미 꽂혀 있다면 Windows 설정의 시스템 > 소리 > 입력에서 그 마이크를 골라 주세요.":
        "There is no microphone to use. Plug one in and press the microphone button in the panel again. If one "
        "is already plugged in, choose it in Windows Settings under System > Sound > Input.",
    "마이크에서 소리가 더 들어오지 않아 음성 입력을 껐습니다. 마이크를 확인하고 마이크 단추를 다시 눌러 주세요.":
        "No more sound was coming from the microphone, so voice input was turned off. Check the microphone and "
        "press the microphone button again.",
    "말을 글로 바꾸지 못했습니다. 다시 말해 주세요. ({})": "Could not turn your speech into text. Please say it again. ({})",
    "Windows가 입력을 막았습니다. 관리자 권한 창이나 잠금 화면이 앞에 있을 수 있습니다.":
        "Windows blocked the input. A window with administrator rights or the lock screen may be in front.",
    "답변이 끝나기 전에 연결이 끊겼습니다.": "The connection was lost before the reply was finished.",
    "이 PC의 Ollama에 연결하지 못했습니다. Ollama가 설치되어 켜져 있는지 확인하세요.":
        "Could not connect to Ollama on this PC. Check that it is installed and running.",
    "{}에 연결하지 못했습니다. 네트워크와 주소를 확인하세요.": "Could not connect to {}. Check your network and the address.",
    "{} API 키가 없습니다. 메뉴의 '연결 설정'에서 넣어 주세요.": "There is no API key for {}. Enter it under 'Connections' in the menu.",
    "공개 모델 서버의 주소가 없습니다. 메뉴의 '연결 설정'에서 넣어 주세요.":
        "There is no address for the open-model server. Enter it under 'Connections' in the menu.",
    "이 ChatGPT 계정이나 작업 공간에서는 구독을 다른 프로그램에 쓸 수 없습니다. API 키로 연결해 주세요.":
        "This ChatGPT account or workspace can't share its subscription with other programs. Connect with an API key.",
    "ChatGPT 구독 한도나, 이 프로그램에 정해 둔 한도에 도달했습니다. ChatGPT의 사용량 설정에서 확인하세요.":
        "You reached your ChatGPT subscription's limit or the limit set for this program. Check it in ChatGPT's "
        "usage settings.",
    "{} API 크레딧이 부족합니다. 결제 설정을 확인하세요.": "You are out of {} API credit. Check your billing settings.",
    "{} 로그인 정보나 API 키가 올바르지 않습니다. 메뉴의 '연결 설정'에서 다시 연결하세요.":
        "The sign-in details or API key for {} are not valid. Connect again under 'Connections' in the menu.",
    "이 계정으로는 {} 모델을 쓸 수 없습니다.{}": "This account can't use the model {}.{}",
    " Ollama에 내려받은 모델인지 확인하세요.": " Check that you have downloaded it in Ollama.",
    "{}에 {} 모델이 없습니다.{}{}": "{} has no model called {}.{}{}",
    "{} 요청 한도에 걸렸습니다. 잠시 뒤에 다시 시도하세요.{}": "{} rate limit reached. Try again in a moment.{}",
    "{} 서버에 문제가 있습니다({}). 잠시 뒤에 다시 시도하세요.": "{} is having server trouble ({}). Try again in a moment.",
    "{} 요청에 실패했습니다: {}": "The request to {} failed: {}",
    "메뉴와 안내의 언어 (기본: 지난번에 고른 것, 처음에는 Windows의 언어)":
        "language of the menus and messages (default: your last choice, at first the language of Windows)",
    "설치가 끝나지 않았습니다. 설명서(docs/guide.md)의 설치 3번을 이 폴더에서 다시 해 주세요.":
        "The installation is not finished. Please repeat step 3 of Installing in the guide (docs/guide.en.md) in "
        "this folder.",
    "LivePilot을 켜지 못했습니다.": "LivePilot could not start.",
    "LivePilot이 오류로 멈췄습니다.\n\n{}: {}\n\n자세한 기록: {}":
        "LivePilot stopped because of an error.\n\n{}: {}\n\nFull record: {}",
}
