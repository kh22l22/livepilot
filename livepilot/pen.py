"""글씨와 그림을 펜이 지나갈 길로 바꾼다.

모델이 점을 하나씩 찍게 하면 획마다 1초 가까이 걸린다. 그래서 글은 이 PC에 깔린 글꼴의 획 가운데 선을 따서 한꺼번에
쓰고, 그림은 모델이 준 점들을 매끄럽게 잇는다. 좌표는 모두 실수 픽셀이다.
"""

from __future__ import annotations

import ctypes
import math
from ctypes import wintypes as w
from functools import lru_cache

import numpy as np

FONTS = ("HYPost-Light", "Malgun Gothic Semilight", "Malgun Gothic")  # 앞에서부터, 깔려 있는 첫 번째
SIZE = 160  # 획을 딸 때 글자를 그리는 크기
LINE = 1.25  # 줄 간격 (글자 크기의 배수)

Stroke = np.ndarray  # (n, 2)


# ---------------------------------------------------------------- 글꼴 그리기


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG), ("biPlanes", w.WORD),
                ("biBitCount", w.WORD), ("biCompression", w.DWORD), ("biSizeImage", w.DWORD),
                ("biXPelsPerMeter", w.LONG), ("biYPelsPerMeter", w.LONG), ("biClrUsed", w.DWORD),
                ("biClrImportant", w.DWORD)]


_gdi = ctypes.WinDLL("gdi32")
for _name, _result, _args in (
        ("CreateCompatibleDC", w.HDC, [w.HDC]), ("DeleteDC", w.BOOL, [w.HDC]), ("DeleteObject", w.BOOL, [w.HGDIOBJ]),
        ("SelectObject", w.HGDIOBJ, [w.HDC, w.HGDIOBJ]),
        ("CreateFontW", w.HFONT, [ctypes.c_int] * 5 + [w.DWORD] * 8 + [w.LPCWSTR]),
        ("CreateDIBSection", w.HBITMAP, [w.HDC, ctypes.c_void_p, w.UINT, ctypes.POINTER(ctypes.c_void_p), w.HANDLE,
                                         w.DWORD]),
        ("GetTextFaceW", ctypes.c_int, [w.HDC, ctypes.c_int, w.LPWSTR]),
        ("GetTextExtentPoint32W", w.BOOL, [w.HDC, w.LPCWSTR, ctypes.c_int, ctypes.POINTER(w.SIZE)]),
        ("TextOutW", w.BOOL, [w.HDC, ctypes.c_int, ctypes.c_int, w.LPCWSTR, ctypes.c_int]),
        ("SetTextColor", w.DWORD, [w.HDC, w.DWORD]), ("SetBkMode", ctypes.c_int, [w.HDC, ctypes.c_int]),
        ("GetGlyphIndicesW", w.DWORD, [w.HDC, w.LPCWSTR, ctypes.c_int, ctypes.POINTER(w.WORD), w.DWORD])):
    _function = getattr(_gdi, _name)
    _function.restype, _function.argtypes = _result, _args


def _render(char: str) -> tuple[np.ndarray, int]:
    """글자 하나를 흑백으로 그린다. (잉크가 있는 곳이 참인 그림, 글자 폭)"""
    margin = SIZE // 4
    side = SIZE * 2
    dc = _gdi.CreateCompatibleDC(None)
    header = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), side, -side, 1, 32, 0)
    bits = ctypes.c_void_p()
    bitmap = _gdi.CreateDIBSection(dc, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
    old_bitmap = _gdi.SelectObject(dc, bitmap)
    font = old_font = None
    try:
        for name in FONTS:
            # 계단 현상 없이 흑백으로 그려야 획 가운데를 깨끗하게 딸 수 있다 (NONANTIALIASED_QUALITY = 3).
            made = _gdi.CreateFontW(-SIZE, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 3, 0, name)
            previous = _gdi.SelectObject(dc, made)
            old_font = old_font or previous
            if font:
                _gdi.DeleteObject(font)
            font = made
            face = ctypes.create_unicode_buffer(64)
            _gdi.GetTextFaceW(dc, 64, face)
            index = (w.WORD * len(char.encode("utf-16-le")))()
            _gdi.GetGlyphIndicesW(dc, char, len(char.encode("utf-16-le")) // 2, index, 1)
            if (face.value == name or name.startswith("Malgun")) and index[0] != 0xFFFF:
                break
        units = len(char.encode("utf-16-le")) // 2
        size = w.SIZE()
        _gdi.GetTextExtentPoint32W(dc, char, units, ctypes.byref(size))
        _gdi.SetTextColor(dc, 0xFFFFFF)
        _gdi.SetBkMode(dc, 1)
        _gdi.TextOutW(dc, margin, margin, char, units)
        _gdi.GdiFlush()
        pixels = np.ctypeslib.as_array(ctypes.cast(bits, ctypes.POINTER(ctypes.c_uint32)), (side, side))
        return (pixels & 0xFF) > 127, size.cx
    finally:
        _gdi.SelectObject(dc, old_font)
        _gdi.SelectObject(dc, old_bitmap)
        _gdi.DeleteObject(font)
        _gdi.DeleteObject(bitmap)
        _gdi.DeleteDC(dc)


# ---------------------------------------------------------------- 획 가운데 선


def _thin(ink: np.ndarray) -> np.ndarray:
    """Zhang-Suen 방법으로 획을 한 픽셀 두께로 깎는다."""
    image = ink.astype(np.uint8)
    while True:
        changed = False
        for step in (0, 1):
            around = [np.roll(image, shift, (0, 1)) for shift in
                      ((1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0), (-1, 1), (0, 1), (1, 1))]  # 위부터 시계 방향
            count = sum(around)
            turns = sum((a == 0) & (b == 1) for a, b in zip(around, around[1:] + around[:1]))
            up, right, down, left = around[0], around[2], around[4], around[6]
            guard = (up * right * down, right * down * left) if step == 0 else (up * right * left, up * down * left)
            gone = (image == 1) & (count >= 2) & (count <= 6) & (turns == 1) & (guard[0] == 0) & (guard[1] == 0)
            if gone.any():
                image[gone] = 0
                changed = True
        if not changed:
            return image.astype(bool)


def _links(points: set[tuple[int, int]]) -> dict[tuple[int, int], list[tuple[int, int]]]:
    links = {}
    for x, y in points:
        near = [(x + dx, y + dy) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)) if (x + dx, y + dy) in points]
        for dx, dy in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
            # 모서리를 돌아서도 갈 수 있는 대각선은 빼야 가짜 갈림길이 생기지 않는다.
            if (x + dx, y + dy) in points and (x + dx, y) not in points and (x, y + dy) not in points:
                near.append((x + dx, y + dy))
        links[x, y] = near
    return links


def _paths(skeleton: np.ndarray) -> list[list[tuple[int, int]]]:
    """가운데 선을 끝점과 갈림길에서 끊은 조각들."""
    ys, xs = np.nonzero(skeleton)
    links = _links(set(zip(xs.tolist(), ys.tolist())))
    used: set[frozenset] = set()
    paths = []

    def follow(start, second) -> list:
        path = [start, second]
        used.add(frozenset(path))
        while len(links[path[-1]]) == 2 and path[-1] != start:
            following = next((n for n in links[path[-1]] if n != path[-2]), None)
            if following is None or frozenset((path[-1], following)) in used:
                break
            used.add(frozenset((path[-1], following)))
            path.append(following)
        return path

    for node in sorted(links, key=lambda p: (p[1], p[0])):
        if len(links[node]) != 2:
            paths += [follow(node, near) for near in links[node] if frozenset((node, near)) not in used]
            if not links[node]:
                paths.append([node])
    for node in sorted(links, key=lambda p: (p[1], p[0])):  # 갈림길이 없는 동그라미
        if len(links[node]) == 2 and frozenset((node, links[node][0])) not in used:
            # 위에서 시작해 시계 반대 방향으로 돈다.
            paths.append(follow(node, min(links[node], key=lambda p: (p[0], -p[1]))))
    return paths


def _join(paths: list[list], width: float) -> list[Stroke]:
    """갈림길에서 끊긴 조각을, 곧게 이어지는 것끼리 붙여 사람이 긋는 획으로 만든다."""
    lines = [np.array(path, float) for path in paths]

    # 굵은 획이 만나는 곳에서는 갈림길이 여러 개로 쪼개진다. 가까운 것끼리 한 점으로 모은다.
    ends = [end for line in lines for end in (tuple(line[0]), tuple(line[-1]))]
    crossing = [np.array(p) for p in {e for e in ends if ends.count(e) >= 3}]
    spots: list[np.ndarray] = []
    for point in crossing:
        near = next((i for i, spot in enumerate(spots) if np.hypot(*(spot - point)) < width), None)
        if near is None:
            spots.append(point)
        else:
            spots[near] = (spots[near] + point) / 2

    def spot_of(point) -> int | None:
        near = [i for i, spot in enumerate(spots) if np.hypot(*(spot - point)) < width]
        return min(near, key=lambda i: np.hypot(*(spots[i] - point))) if near else None

    kept = []
    for line in lines:
        a, b = spot_of(line[0]), spot_of(line[-1])
        length = np.hypot(*np.diff(line, axis=0).T).sum() if len(line) > 1 else 0
        if (a is not None or b is not None) and length < width * (1.0 if a is None or b is None or a == b else 0.5):
            continue  # 깎다가 생긴 잔가지
        if a is not None:
            line = np.vstack([spots[a], line[1:]])
        if b is not None:
            line = np.vstack([line[:-1], spots[b]])
        kept.append([line, a, b])

    def heading(line: Stroke) -> np.ndarray:
        """앞쪽 끝에서 안으로 들어가는 방향."""
        inner = line[min(len(line) - 1, max(2, int(width * 1.5)))]
        delta = inner - line[0]
        return delta / (np.hypot(*delta) or 1)

    for spot in range(len(spots)):
        while True:
            arms = [(i, side) for i, (_, a, b) in enumerate(kept) for side, at in ((0, a), (1, b)) if at == spot]
            best = None
            for n, (i, side) in enumerate(arms):
                for j, other in arms[n + 1:]:
                    if i == j:
                        continue
                    one = heading(kept[i][0] if side == 0 else kept[i][0][::-1])
                    two = heading(kept[j][0] if other == 0 else kept[j][0][::-1])
                    bend = float(one @ two)  # -1이면 곧게 이어진다
                    if bend < -0.8 and (best is None or bend < best[0]):
                        best = bend, i, side, j, other
            if best is None:
                break
            _, i, side, j, other = best
            first = kept[i] if side == 1 else [kept[i][0][::-1], kept[i][2], kept[i][1]]
            second = kept[j] if other == 0 else [kept[j][0][::-1], kept[j][2], kept[j][1]]
            merged = [np.vstack([first[0], second[0][1:]]), first[1], second[2]]
            kept = [item for n, item in enumerate(kept) if n not in (i, j)] + [merged]
    return [line for line, _, _ in kept]


def _smooth(line: Stroke, window: int) -> Stroke:
    """픽셀 계단을 없앤다. 끝점은 그대로 두고, 닫힌 획은 이음매까지 매끄럽게 한다."""
    if len(line) < window * 2:
        return line
    closed = np.hypot(*(line[0] - line[-1])) < 2
    pad = window // 2
    body = np.vstack([line[-pad - 1:-1], line, line[1:pad + 1]]) if closed else np.pad(line, ((pad, pad), (0, 0)), "edge")
    kernel = np.hanning(window + 2)[1:-1]
    kernel /= kernel.sum()
    soft = np.stack([np.convolve(body[:, axis], kernel, "valid") for axis in (0, 1)], 1)
    if not closed:
        soft[0], soft[-1] = line[0], line[-1]
    return soft


@lru_cache(maxsize=2048)
def glyph(char: str) -> tuple[tuple[Stroke, ...], float]:
    """글자 하나의 획들과 폭. 글자 크기를 1로 본 좌표다."""
    ink, advance = _render(char)
    if not ink.any():
        return (), advance / SIZE
    skeleton = _thin(ink)
    width = ink.sum() / max(1, skeleton.sum())  # 획 두께
    strokes = []
    for line in _join(_paths(skeleton), max(width, 3)):
        line = _smooth(line, 9)
        # 위쪽이나 왼쪽 끝에서 시작한다.
        if np.hypot(*(line[0] - line[-1])) > 2 and line[-1] @ (1, 1.5) < line[0] @ (1, 1.5):
            line = line[::-1]
        strokes.append((line - SIZE // 4) / SIZE)
    strokes.sort(key=lambda line: line[0][1] + 0.6 * line[0][0])
    return tuple(strokes), advance / SIZE


# ---------------------------------------------------------------- 펜이 지나갈 길


def write(text: str, region: tuple[float, float, float, float], neat: bool = False, seed: int = 0) -> list[Stroke]:
    """`region`(x0, y0, x1, y1)에 들어가는 가장 큰 글씨로 쓴다. 길면 띄어쓰기에서 줄을 바꾼다."""
    x0, y0, x1, y1 = region
    width, height = x1 - x0, y1 - y0
    lines = [line.split() for line in text.split("\n")]
    if not any(lines):
        raise ValueError("There is no text to write.")
    space = glyph(" ")[1] * 0.9
    length = {word: sum(glyph(c)[1] for c in word) for line in lines for word in line}

    size, rows = _fit(lines, length, space, width, height)
    random = np.random.default_rng(seed)
    strokes = []
    for number, row in enumerate(rows):
        x, y = x0, y0 + number * LINE * size
        for word in row:
            for char in word:
                lines_of, advance = glyph(char)
                strokes += [_by_hand(line, size, random, neat, lines_of) * size + (x, y) for line in lines_of]
                x += advance * size * (1 if neat else random.uniform(0.95, 1.0))
            x += space * size
    return [np.clip(stroke, (x0, y0), (x1, y1)) for stroke in strokes]


def _fit(lines: list[list[str]], length: dict[str, float], space: float, width: float,
         height: float) -> tuple[float, list[list[str]]]:
    """글자 크기와 줄들. 가장 크게 쓰되, 조금만 줄여서 줄 수가 줄면 그쪽을 고른다."""
    size, largest, best = height, 0.0, None
    while size > 6 and size > largest * 0.7:
        rows = _wrap(lines, length, space, width / size)
        if rows and (1 + (len(rows) - 1) * LINE) * size <= height and (best is None or len(rows) < len(best[1])):
            largest, best = largest or size, (size, rows)
        size *= 0.95
    if best is None:
        raise ValueError("The region is too small for this text.")
    return best


def _wrap(lines: list[list[str]], length: dict[str, float], space: float, limit: float) -> list[list[str]] | None:
    rows = []
    for line in lines:
        row, used = [], 0.0
        for word in line:
            if length[word] > limit:
                return None
            if row and used + space + length[word] > limit:
                rows.append(row)
                row, used = [], 0.0
            used += length[word] + (space if row else 0)
            row.append(word)
        rows.append(row)
    return rows


def _by_hand(line: Stroke, size: float, random, neat: bool, whole: tuple) -> Stroke:
    """사람이 쓴 것처럼 획마다 조금씩 다르게 한다."""
    if neat:
        return line
    middle = np.vstack(whole).mean(axis=0)
    angle, grow = random.normal(0, 0.025), random.normal(1, 0.025)
    turn = np.array([[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]]) * grow
    line = (line - middle) @ turn.T + middle + random.normal(0, 0.008, 2)
    line = line + np.outer(0.5 - line[:, 1], (0.05, 0))  # 살짝 기울임
    steps = np.linspace(0, 1, len(line))
    sway = sum(np.outer(np.sin(np.pi * n * steps + random.uniform(0, 6.3)), random.normal(0, 0.006 / n, 2))
               for n in (1, 2, 3))
    if np.hypot(*(line[0] - line[-1])) < 0.02:
        sway = sway * np.sin(np.pi * steps)[:, None]  # 닫힌 획은 벌어지지 않게
    return line + sway


def curve(points: list[tuple[float, float]], smooth: bool = True) -> Stroke:
    """점들을 지나는 길. `smooth`면 곡선으로, 아니면 곧은 선으로 잇는다."""
    line = np.array(points, float)
    if not smooth or len(line) < 3:
        return line
    closed = np.hypot(*(line[0] - line[-1])) < 1
    before = line[-2] if closed else 2 * line[0] - line[1]
    after = line[1] if closed else 2 * line[-1] - line[-2]
    p = np.vstack([before, line, after])
    out = [line[:1]]
    for a, b, c, d in zip(p, p[1:], p[2:], p[3:]):  # Catmull-Rom
        t = np.linspace(0, 1, max(2, int(np.hypot(*(c - b)) / 4)))[1:, None]
        out.append(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t ** 2 + (3 * b - a - 3 * c + d) * t ** 3))
    return np.vstack(out)


def spaced(line: Stroke, step: float) -> Stroke:
    """길을 따라 `step`픽셀마다 점을 둔다."""
    if len(line) == 1:
        return np.vstack([line, line + (1, 0)])  # 점 하나는 살짝 움직여야 찍힌다
    along = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(line, axis=0).T))])
    count = max(2, math.ceil(along[-1] / step) + 1)
    at = np.linspace(0, along[-1], count)
    return np.stack([np.interp(at, along, line[:, axis]) for axis in (0, 1)], 1)
