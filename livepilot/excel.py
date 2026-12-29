"""앞에 열려 있는 엑셀을 메뉴를 거치지 않고 직접 읽고 고친다. 표, 서식, 차트를 한 번에 넣으므로 화면을 볼 일이 줄어든다."""

from __future__ import annotations

import ctypes
import logging
import re
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from ctypes import wintypes as w
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pythoncom
import pywintypes
from win32com.client import dynamic as com

from . import config
from .win import user32

log = logging.getLogger(__name__)

TYPES = {"bar": 51, "hbar": 57, "stacked": 52, "line": 65, "area": 1, "pie": 5, "scatter": -4169}
BARS = {51, 52, 57, 58}
LEGENDS = {"bottom": -4107, "top": -4160, "left": -4131, "right": -4152}
ALIGN = {"left": -4131, "center": -4108, "right": -4152}
ERRORS = {-2146826288: "#NULL!", -2146826281: "#DIV/0!", -2146826273: "#VALUE!", -2146826265: "#REF!", -2146826259: "#NAME?",
          -2146826252: "#NUM!", -2146826246: "#N/A", -2146826245: "#GETTING_DATA", -2146826243: "#SPILL!", -2146826238: "#CALC!"}
BUSY = {-2147418111, -2147417846, -2146777998}  # 칸에 글을 쓰는 중이거나 대화상자가 떠 있어 받지 않는다
# 칸의 내용을 밖으로 보내거나 다른 프로그램을 부를 수 있는 함수. 따옴표 안의 글은 빼고 본다
OUTWARD = re.compile(r"\b(WEBSERVICE|IMAGE|HYPERLINK|RTD|CALL|REGISTER(\.ID)?|SQL\.REQUEST|EXEC|COPILOT|PY)\s*\(|\|", re.IGNORECASE)
SHOWN = 200  # 이만큼까지는 칸을 모두 보여 준다
DEEP = 20_000  # 줄이 더 많으면 여기까지만 살펴본다
LONGEST = 20_000
KEPT = 10  # 고치기 전의 사본을 이만큼만 남긴다
BIG = 640, 380  # 새 차트의 크기(포인트)
SMALL = 420, 240

user32.FindWindowExW.argtypes = [w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR]
user32.FindWindowExW.restype = w.HWND
_reach = ctypes.WinDLL("oleacc").AccessibleObjectFromWindow
_reach.argtypes = [w.HWND, w.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]


def outward(cells: list[dict]) -> str:
    """밖과 이어지는 수식이 있으면 그 수식."""
    for each in cells:
        for cell in [each.get("formula"), *(cell for row in each.get("rows") or [] for cell in row)]:
            if isinstance(cell, str) and cell[:1] in "=+-@" and OUTWARD.search(re.sub(r'"[^"]*"|\'[^\']*\'', "", cell)):
                return cell
    return ""


@contextmanager
def reach(hwnd: int) -> Iterator[object]:
    """`hwnd` 창에 떠 있는 엑셀. 여러 개가 켜져 있어도 바로 그 창의 것을 잡는다."""
    pythoncom.CoInitialize()
    app = None
    try:
        app = _window(hwnd).Application
        for _ in range(8):
            try:
                if app.ActiveWorkbook is None:
                    raise ValueError("This workbook cannot be edited yet. If a yellow bar says Protected View, it is for the user to leave it.")
                app.ActiveWorkbook.Name
                break
            except (pywintypes.com_error, AttributeError) as error:  # 바쁠 때 AttributeError로 바뀌어 나오기도 한다
                if isinstance(error, pywintypes.com_error) and error.hresult not in BUSY:
                    raise
                time.sleep(0.1)
        else:
            raise ValueError("Excel is busy: a cell is being edited or a dialog is open. Press Escape, or Return to keep the entry, "
                             "then try again.")
        yield app
    except (pywintypes.com_error, AttributeError) as error:
        if isinstance(error, AttributeError) or error.hresult in BUSY:
            log.info("엑셀이 받지 않았습니다: %s", error)
            raise ValueError("Excel became busy meanwhile, so only a part may be done. Look at the sheet before you go on.") from None
        said = (error.excepinfo or (None,) * 3)[2] or error.strerror
        raise ValueError(f"Excel refused: {said}") from None
    finally:
        app = None  # 남겨 두면 사용자가 엑셀을 닫아도 프로그램이 끝나지 않는다
        pythoncom.CoUninitialize()


def _window(hwnd: int):
    desk = user32.FindWindowExW(hwnd, None, "XLDESK", None)
    book = user32.FindWindowExW(desk, None, "EXCEL7", None) if desk else None
    kind, found = (ctypes.c_byte * 16).from_buffer_copy(bytes(pythoncom.IID_IDispatch)), ctypes.c_void_p()
    if not book or _reach(book, 0xFFFFFFF0, kind, ctypes.byref(found)) or not found.value:  # OBJID_NATIVEOM
        raise ValueError("No workbook is open in the Excel window in front.")
    window = com.Dispatch(pythoncom.ObjectFromAddress(found.value, pythoncom.IID_IDispatch))
    table = ctypes.cast(found, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    ctypes.WINFUNCTYPE(w.ULONG, ctypes.c_void_p)(table[2])(found)  # Release: 위에서 하나 더 잡았다
    return window


# ------------------------------------------------------------ 읽기

def look(app, sheet: str = "", area: str = "") -> str:
    """통합 문서의 짜임새와, 고른 시트의 열마다 무엇이 들어 있는지. `area`를 주면 그 칸들의 내용."""
    book, page = app.ActiveWorkbook, _sheet(app, sheet)
    if area:
        return _cells(_range(page, area))[:LONGEST]
    names = "; ".join(f"{each.Name} ({_at(each.UsedRange)})" for each in book.Worksheets)
    said = [f"Workbook '{book.Name}'. Sheets: {names}. This is sheet '{page.Name}'."]
    used = page.UsedRange
    if used.Count <= SHOWN:
        said.append(_cells(used))
    else:
        said += _columns(page, used)
    return "\n".join([*said, *_charts(page)])[:LONGEST]


def _cells(area) -> str:
    rows, top, left = _grid(area), area.Row, area.Column
    lines = ["\t".join(["", *(_letter(left + n) for n in range(len(rows[0])))])]
    return "\n".join(lines + ["\t".join([str(top + n), *map(_plain, row)]) for n, row in enumerate(rows)])


def _columns(page, used) -> list[str]:
    height, wide = used.Rows.Count, used.Columns.Count
    rows = _grid(_block(used, min(height, DEEP + 1), wide))
    said = [f"Row {used.Row} and what stands below it, {height - 1} rows down to row {used.Row + height - 1}"
            + (f" (looked at the first {DEEP})" if height > DEEP + 1 else "") + ":"]
    for n in range(wide):
        said.append(f"{_letter(used.Column + n)} {_plain(rows[0][n]) or '(empty)'}: {_sum_up([row[n] for row in rows[1:]], used.Row + 1)}")
    return [*said, "First rows:", _cells(_block(used, 4, wide))]


def _sum_up(cells: list, first: int) -> str:
    """한 열에 담긴 것을 한 줄로."""
    empty = [first + n for n, cell in enumerate(cells) if cell is None or isinstance(cell, str) and not cell.strip()]
    words = [cell for cell in cells if isinstance(cell, str) and cell.strip()]
    days = [cell for cell in cells if isinstance(cell, datetime)]
    wrong = [first + n for n, cell in enumerate(cells) if type(cell) is int and cell in ERRORS]
    numbers = [cell for cell in cells if not isinstance(cell, (str, datetime, bool, type(None))) and cell not in ERRORS]
    said = []
    if days:
        said.append(f"{len(days)} dates from {_plain(min(days))} to {_plain(max(days))}")
    if numbers:
        said.append(f"{len(numbers)} numbers from {_plain(min(numbers))} to {_plain(max(numbers))}, sum {_plain(sum(numbers))}")
    if words:
        kinds = Counter(words)
        said.append(f"{len(words)} texts, {len(kinds)} different" + (
            ": " + ", ".join(f"{word!r} {count}×" for word, count in kinds.most_common()) if len(kinds) <= 30 else ""))
        if like := sum(bool(re.fullmatch(r"\s*-?[\d,]+(\.\d+)?\s*", word)) for word in words):
            said.append(f"{like} of the texts look like numbers but are text")
    if wrong:
        said.append(f"{len(wrong)} errors in rows {_some(wrong)}")
    if empty:
        said.append(f"{len(empty)} empty in rows {_some(empty)}")
    return "; ".join(said)


def _charts(page) -> list[str]:
    said, names = [], {number: name for name, number in TYPES.items()} | {4: "line", -4120: "doughnut", 58: "stacked hbar"}
    for n in range(1, page.ChartObjects().Count + 1):
        frame = page.ChartObjects(n)
        chart = frame.Chart
        kind = chart.ChartType
        said.append(f"Chart {n}: {names.get(kind, kind)}, title {chart.ChartTitle.Text if chart.HasTitle else 'none'!r}, series "
                    + ", ".join(repr(line.Name) for line in chart.SeriesCollection()) + f", covers {_covers(frame)}")
    return said


# ------------------------------------------------------------ 고치기

def edit(app, check: Callable[[], None], sheet: str = "", add_sheet: str = "", cells: list[dict] | None = None,
         formats: list[dict] | None = None, charts: list[dict] | None = None, save: bool = False) -> str:
    """`check`는 사용자가 멈추라고 했는지 보고 멈춘다."""
    book, said, written, table = app.ActiveWorkbook, ["Done."], [], []
    kept = _keep(book)
    if add_sheet:
        if any(each.Name.lower() == add_sheet.lower() for each in book.Worksheets):
            raise ValueError(f"There is already a sheet '{add_sheet}'. Give `sheet` to work on it.")
        page = book.Worksheets.Add(pythoncom.ArgNotFound, book.Worksheets(book.Worksheets.Count))  # 이름으로 준 After는 무시된다
        page.Name = add_sheet
    else:
        page = _sheet(app, sheet)
        page.Activate()
    replaced = 0
    for each in cells or []:
        check()
        area, body, held = _write(page, each)
        written.append(area)
        table.append(body)
        replaced += held
    if replaced:
        said.append(f"{replaced} cells that held something else were replaced.")
    for body in table:
        _fit(body, new=bool(add_sheet))
    for each in formats or []:
        check()
        _dress(page, each)
    for body in table:  # 숫자 모양을 바꾸면 더 넓은 자리가 필요할 수 있다
        for column in body.Columns:
            if any(set(str(cell.Text)) == {"#"} for cell in _first(column, 60)):
                column.AutoFit()
    for each in charts or []:
        check()
        said.append(_draw(app, page, each))
    if add_sheet:
        page.Range("A1").Select()
    if any(area.HasFormula is not False for area in written):
        whole = page.Range(written[0], written[0])
        for area in written:
            whole = page.Range(whole, area)  # 모두를 품는 네모
        said += [f"{_at(area)} now shows:\n{_shown(area)}" for area in ([whole] if whole.Count <= SHOWN else written) if area.Count <= SHOWN]
    for area in written:
        if bad := [_at(cell) for cell in _first(area, 2000) if str(cell.Text).startswith("#") and str(cell.Text).strip("#")]:
            said.append(f"Errors in {_some(bad)}.")
    said.append((_save(book) if save else "Not saved yet.") + " Ctrl+Z may not undo this" + (f"; a copy from before is in {kept}." if kept else "."))
    return "\n".join(said)


def _save(book) -> str:
    if not book.Path:
        return "NOT saved: this workbook has no file yet. Press ctrl+s and give it a name."
    if book.ReadOnly or Path(book.Name).suffix.lower() not in (".xlsx", ".xlsm", ".xlsb"):  # 엑셀이 대화상자로 물어보는 경우들
        return "NOT saved: Excel will ask something about this file. Press ctrl+s and look."
    book.Save()
    return "Saved." if book.Saved else "NOT saved. Press ctrl+s and look."


def _write(page, each: dict) -> tuple[object, object, int]:
    """칸에 넣는다. 넓은 자리에 수식 하나를 주면 채우기처럼 칸마다 자리가 맞게 바뀐다. 넣은 자리, 너비를 맞출 자리, 바뀐 칸 수를 준다."""
    area, heads = _range(page, each["at"]), 0
    if (rows := each.get("rows")) is not None:
        if not rows or not rows[0]:
            raise ValueError("rows is empty")
        wide = max(len(row) for row in rows)
        area = _block(area, len(rows), wide)
        new = tuple(tuple("" if cell is None else cell for cell in [*row, *[None] * (wide - len(row))]) for row in rows)
        while wide > 1 and heads < len(rows) - 1 and sum(cell != "" for cell in new[heads]) < 2:
            heads += 1  # 한 칸에 적은 긴 제목에 열 너비를 맞추지 않는다
    elif each.get("formula"):
        new = each["formula"]
    else:
        raise ValueError(f"cells at {each['at']}: give `rows` or `formula`.")
    held = int(page.Application.WorksheetFunction.CountA(area))
    if each.get("text"):
        area.NumberFormat = "@"
    try:
        area.Formula2 = new
    except AttributeError:  # 배열이 저절로 펼쳐지지 않는 옛 엑셀
        area.Formula = new
    body = _block(area.Cells(1 + heads, 1), area.Rows.Count - heads, area.Columns.Count) if heads else area
    return area, body, held


def _fit(area, new: bool) -> None:
    """글이 다 보이게 넓힌다. 사용자가 쓰던 시트의 열은 좁히지 않는다."""
    for column in area.Columns:
        before = column.ColumnWidth
        column.AutoFit()
        after = column.ColumnWidth
        if after > 45 or after < before and not new:
            column.ColumnWidth = max(before, 45) if after > 45 else before
        elif new:
            column.ColumnWidth = min(after + 2, 45)


def _dress(page, each: dict) -> None:
    area = _range(page, each["range"])
    font = area.Font
    for key, target, name in (("number", area, "NumberFormat"), ("bold", font, "Bold"), ("size", font, "Size"), ("wrap", area, "WrapText")):
        if key in each:
            setattr(target, name, each[key])
    if "color" in each:
        font.Color = _paint(each["color"])
    if "fill" in each:
        area.Interior.Color = _paint(each["fill"])
    if "align" in each:
        area.HorizontalAlignment = ALIGN[each["align"]]
    if "border" in each:
        for part in area.Areas:
            for edge in {"all": (7, 8, 9, 10, 11, 12), "top": (8,), "bottom": (9,)}[each["border"]]:
                if edge == 11 and part.Columns.Count == 1 or edge == 12 and part.Rows.Count == 1:
                    continue
                line = part.Borders(edge)
                line.LineStyle, line.Color = 1, _paint("#BFBFBF" if each["border"] == "all" else "#404040")
    if "width" in each:
        area.ColumnWidth = each["width"]


def _draw(app, page, each: dict) -> str:
    """새 차트를 그리거나 있는 차트를 고친다."""
    new = each.get("chart") is None
    frame = _new_chart(page) if new else _find_chart(page, each["chart"])
    if each.get("delete"):
        if new:
            raise ValueError("Give the number of the `chart` to delete.")
        frame.Delete()
        return "Chart deleted."
    chart = frame.Chart
    kind = TYPES[each["type"]] if each.get("type") else TYPES["bar"] if new else None
    if new and not any(line.get("values") for line in each.get("series") or []):
        frame.Delete()
        raise ValueError("A new chart needs `series` with `values`, such as B8:G8, and mostly `categories`.")
    lines = [_line(page, chart, line) for line in each.get("series") or []]
    if kind is not None:
        chart.ChartType = kind
    if each.get("categories"):
        for n in range(1, chart.SeriesCollection().Count + 1):
            chart.SeriesCollection(n).XValues = _range(page, each["categories"])
    count, kind = chart.SeriesCollection().Count, chart.ChartType
    if new:
        chart.ChartArea.Format.TextFrame2.TextRange.Font.Size = 12
    if "title" in each or new:
        chart.HasTitle = bool(each.get("title"))
        if each.get("title"):
            chart.ChartTitle.Text = each["title"]
            if new:
                chart.ChartTitle.Format.TextFrame2.TextRange.Font.Size, chart.ChartTitle.Format.TextFrame2.TextRange.Font.Bold = 18, True
    legend = each.get("legend") or (("bottom" if count > 1 or kind == 5 else "none") if new else "")
    if legend:
        chart.HasLegend = legend != "none"
        if legend != "none":
            chart.Legend.Position = LEGENDS[legend]
    if kind != 5:
        for key, number in (("x_title", 1), ("y_title", 2)):
            if key in each:
                axis = chart.Axes(number)
                axis.HasTitle = bool(each[key])
                if each[key]:
                    axis.AxisTitle.Text = each[key]
        if each.get("format"):
            chart.Axes(2).TickLabels.NumberFormat = each["format"]
        if new:
            _settle_axes(chart, kind)
    points = len(chart.SeriesCollection(1).Values)
    if each.get("labels", new and (count == 1 and points <= 12 or kind == 5)):
        for n in range(1, count + 1):
            chart.SeriesCollection(n).HasDataLabels = True
            if each.get("format"):
                chart.SeriesCollection(n).DataLabels().NumberFormat = each["format"]
    elif each.get("labels") is False:
        for n in range(1, count + 1):
            chart.SeriesCollection(n).HasDataLabels = False
    for line, wish in lines:  # 종류를 바꾸면 모양이 처음으로 돌아가므로 맨 나중에 칠한다
        _paint_line(line, wish)
    if each.get("at"):
        area = _range(page, each["at"])
        frame.Left, frame.Top, frame.Width, frame.Height = area.Left, area.Top, max(area.Width, SMALL[0]), max(area.Height, SMALL[1])
    return f"Chart {frame.Index}{' made' if new else ' changed'}, covers {_covers(frame)}."


def _new_chart(page):
    used = page.UsedRange
    left = used.Left + used.Width + 20 if page.Application.WorksheetFunction.CountA(used) else 20
    for n in range(1, page.ChartObjects().Count + 1):  # 있는 차트를 덮지 않는다
        left = max(left, page.ChartObjects(n).Left + page.ChartObjects(n).Width + 20)
    shape = page.Shapes.AddChart2(-1, TYPES["bar"], left, max(used.Top, 10), *BIG)
    chart = shape.Chart
    while chart.SeriesCollection().Count:  # 고른 칸 둘레의 것을 저 혼자 그려 넣는다
        chart.SeriesCollection(1).Delete()
    return page.ChartObjects(shape.Name)


def _find_chart(page, wanted):
    count = page.ChartObjects().Count
    try:
        return page.ChartObjects(int(wanted) if str(wanted).isdigit() else wanted)
    except pywintypes.com_error:
        raise ValueError(f"There is no chart {wanted!r} on sheet '{page.Name}'. It has {count}.") from None


def _line(page, chart, wish: dict) -> tuple[object, dict]:
    """차트에서 `name`인 계열. 값을 주었는데 없으면 새로 만든다."""
    name, all_lines = wish.get("name", ""), chart.SeriesCollection()
    link = _range(page, name[1:]) if name.startswith("=") else None
    said = str(link.Cells(1, 1).Text) if link is not None else name
    found = next((all_lines.Item(n) for n in range(1, all_lines.Count + 1) if all_lines.Item(n).Name == said), None) if said else None
    if found is None:
        if not wish.get("values"):
            raise ValueError(f"The chart has no series {said!r}, only "
                             + ", ".join(repr(all_lines.Item(n).Name) for n in range(1, all_lines.Count + 1)))
        found = all_lines.NewSeries()
        if said:
            found.Name = f"='{link.Worksheet.Name.replace(chr(39), chr(39) * 2)}'!{link.Cells(1, 1).Address}" if link is not None else name
    if wish.get("values"):
        found.Values = _range(page, wish["values"])
    return found, wish


def _paint_line(line, wish: dict) -> None:
    if wish.get("type"):
        line.ChartType = TYPES[wish["type"]]
    lying = line.ChartType in (4, 65, -4169)
    if wish.get("color"):
        color = _paint(wish["color"])
        if lying:
            line.Format.Line.Visible = True
            line.Format.Line.ForeColor.RGB = line.MarkerBackgroundColor = line.MarkerForegroundColor = color
        else:
            line.Format.Fill.ForeColor.RGB = color
    if wish.get("width_pt"):
        line.Format.Line.Weight = wish["width_pt"]
    if "labels" in wish:
        line.HasDataLabels = bool(wish["labels"])


def _settle_axes(chart, kind: int) -> None:
    values = [value for n in range(1, chart.SeriesCollection().Count + 1) for value in chart.SeriesCollection(n).Values if value is not None]
    if kind in BARS and values and min(values) >= 0:
        chart.Axes(2).MinimumScale = 0  # 막대는 길이로 읽으므로 0에서 시작해야 한다
    if kind != -4169:
        chart.Axes(1).CategoryType = 2  # 날짜를 이름표로 다룬다. 아니면 달마다 하나인 막대가 실처럼 가늘어진다
    if kind in (57, 58):
        chart.Axes(1).ReversePlotOrder = True  # 가로 막대는 그대로 두면 첫 항목이 맨 아래로 간다
    if kind in BARS:
        chart.ChartGroups(1).GapWidth = 60


# ------------------------------------------------------------ 도우미

def _keep(book) -> str:
    """밖에서 고친 것은 Ctrl+Z로 되돌아오지 않을 수 있어, 고치기 전의 사본을 남긴다."""
    folder = config.HOME / "backup"
    folder.mkdir(exist_ok=True)
    name = Path(book.Name)
    path = folder / f"{datetime.now():%Y%m%d-%H%M%S} {name.stem}{name.suffix or '.xlsx'}"
    try:
        book.SaveCopyAs(str(path))
    except pywintypes.com_error:
        return ""
    for old in sorted(folder.iterdir())[:-KEPT]:
        try:
            old.unlink(missing_ok=True)
        except OSError:  # 사용자가 그 사본을 열어 보고 있다
            pass
    return str(path)


def _sheet(app, name: str):
    book = app.ActiveWorkbook
    if name:
        try:
            return book.Worksheets(name)
        except pywintypes.com_error:
            raise ValueError(f"There is no sheet '{name}', only " + ", ".join(each.Name for each in book.Worksheets)) from None
    page = book.ActiveSheet
    if page.Name not in [each.Name for each in book.Worksheets]:
        raise ValueError("The sheet in front holds only a chart. Give the `sheet` with the cells.")
    return page


def _range(page, address: str):
    sheet, _, cells = address.strip().lstrip("=").rpartition("!")
    try:
        return (page.Parent.Worksheets(sheet.strip("'")) if sheet else page).Range(cells)
    except pywintypes.com_error:
        raise ValueError(f"'{address}' is not a range such as B2:H8.") from None


def _block(area, height: int, wide: int):
    """`area`의 왼쪽 위 칸부터 그만큼."""
    page, top, left = area.Worksheet, area.Row, area.Column
    return page.Range(page.Cells(top, left), page.Cells(top + height - 1, left + wide - 1))


def _grid(area) -> list[tuple]:
    value = area.Value
    return [tuple(map(_number, row)) for row in value] if isinstance(value, tuple) else [(_number(value),)]


def _number(cell):
    """통화 서식인 칸은 Decimal로 온다. 다른 수와 섞어 셈할 수 없으므로 보통 수로 바꾼다."""
    return float(cell) if isinstance(cell, Decimal) else cell


def _first(area, most: int):
    for n, cell in enumerate(area.Cells):
        if n >= most:
            return
        yield cell


def _shown(area) -> str:
    wide = area.Columns.Count
    texts = [str(cell.Text) for cell in area.Cells]
    return "\n".join("\t".join(texts[n:n + wide]) for n in range(0, len(texts), wide))


def _at(area) -> str:
    return area.Address.replace("$", "")


def _covers(frame) -> str:
    return f"{_at(frame.TopLeftCell)}:{_at(frame.BottomRightCell)}"


def _letter(number: int) -> str:
    said = ""
    while number:
        number, rest = divmod(number - 1, 26)
        said = chr(65 + rest) + said
    return said


def _plain(cell) -> str:
    if cell is None:
        return ""
    if isinstance(cell, datetime):
        return f"{cell:%Y-%m-%d}" if not (cell.hour or cell.minute or cell.second) else f"{cell:%Y-%m-%d %H:%M}"
    if type(cell) is int and cell in ERRORS:
        return ERRORS[cell]
    if isinstance(cell, float):
        return f"{cell:.10g}" if abs(cell) < 1e10 and cell != int(cell) else f"{cell:.0f}"
    return str(cell).replace("\t", " ").replace("\n", " ")


def _paint(color: str) -> int:
    value = int(color.lstrip("#"), 16)
    return (value & 255) << 16 | value & 0xFF00 | value >> 16  # 엑셀은 빨강을 끝에 적는다


def _some(items: list) -> str:
    return ", ".join(map(str, items[:8])) + (f" and {len(items) - 8} more" if len(items) > 8 else "")
