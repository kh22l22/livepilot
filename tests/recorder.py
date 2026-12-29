"""받은 마우스·키보드 입력을 그대로 적는 시험용 창."""

import ctypes
import json
import sys
import tkinter as tk
from pathlib import Path

ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
state, seen = Path(sys.argv[1]), []
root = tk.Tk()
root.title("LivePilot 입력 기록 창")
root.geometry("700x500+600+300")
root.attributes("-topmost", True)
canvas = tk.Canvas(root, bg="white")
canvas.pack(fill="both", expand=True)


def save() -> None:
    origin = canvas.winfo_rootx(), canvas.winfo_rooty()
    temporary = state.with_suffix(".tmp")
    temporary.write_text(json.dumps({"origin": origin, "seen": seen}), encoding="utf-8")
    try:
        temporary.replace(state)
    except PermissionError:
        root.after(20, save)


def note(name):
    def handler(event):
        if name in ("key", "key up"):
            seen.append([name, event.keysym, event.state & 0x5])
        elif name == "wheel":
            seen.append([name, event.delta, event.state & 0x5])
        else:
            seen.append([name, [event.x, event.y], event.state & 0x5])
        save()
    return handler


for sequence, name in (("<ButtonPress-1>", "down"), ("<ButtonRelease-1>", "up"), ("<Double-Button-1>", "double"),
                       ("<ButtonPress-3>", "right"), ("<MouseWheel>", "wheel")):
    canvas.bind(sequence, note(name))
root.bind("<KeyPress>", note("key"))
root.bind("<KeyRelease>", note("key up"))
root.after(300, save)
root.mainloop()
