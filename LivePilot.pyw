"""명령 창 없이 LivePilot을 켠다. 켜지 못했을 때만 까닭을 창으로 알린다.

명령을 쓰거나 기록을 보며 문제를 살필 때는 LivePilot.cmd를 쓴다.
"""

import ctypes
import os
import runpy
import subprocess
import sys
import traceback
from pathlib import Path

HOME = Path(__file__).resolve().parent
PYTHON = HOME / ".venv" / "Scripts" / "pythonw.exe"
RECORD = HOME / "logs" / "window.log"  # 명령 창에 나왔을 글. 켤 때마다 새로 쓴다


def alarm(text: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, text, "LivePilot", 0x10 | 0x10000)  # 오류 그림, 맨 앞으로


def said(text: str, *values) -> str:
    """고른 언어로 바꾼 글. 설치가 덜 끝나 불러오지 못하면 한국어 그대로 보인다."""
    try:
        from livepilot import config, words

        words.use(config.load().get("language", ""))
        return words.t(text, *values)
    except Exception:
        return text.format(*values) if values else text


def hide_children() -> None:
    """명령 창이 없는 프로그램이 claude.exe 같은 것을 켜면 Windows가 새 명령 창을 띄운다. 그러지 않게 한다."""
    start = subprocess.Popen.__init__

    def quiet(self, *args, **more):
        if len(args) < 14:  # creationflags를 자리로 넘긴 것이 아니면
            flags = more.get("creationflags", 0)
            if not flags & (subprocess.CREATE_NEW_CONSOLE | subprocess.DETACHED_PROCESS):  # 로그인 창처럼 일부러 띄우는 것은 둔다
                more["creationflags"] = flags | subprocess.CREATE_NO_WINDOW
        start(self, *args, **more)

    subprocess.Popen.__init__ = quiet


def main() -> None:
    os.chdir(HOME)
    sys.path.insert(0, str(HOME))
    if not PYTHON.exists():
        return alarm(said("설치가 끝나지 않았습니다. 설명서(docs/guide.md)의 설치 3번을 이 폴더에서 다시 해 주세요."))
    if Path(sys.prefix).resolve() != (HOME / ".venv").resolve():  # 이 파일을 바로 두 번 클릭했다
        subprocess.Popen([str(PYTHON), "-X", "utf8", __file__, *sys.argv[1:]])
        return
    RECORD.parent.mkdir(exist_ok=True)
    sys.stdout = sys.stderr = open(RECORD, "w", encoding="utf-8", buffering=1)
    hide_children()
    try:
        runpy.run_module("livepilot", run_name="__main__", alter_sys=True)
    except SystemExit as end:
        if end.code:
            lines = RECORD.read_text(encoding="utf-8").strip().splitlines()[-4:]
            alarm("\n".join([said("LivePilot을 켜지 못했습니다."), "", *lines]))
    except BaseException as error:
        traceback.print_exc()
        alarm(said("LivePilot이 오류로 멈췄습니다.\n\n{}: {}\n\n자세한 기록: {}", type(error).__name__, str(error)[:300], RECORD))


if __name__ == "__main__":
    main()
