"""슬라이드에 놓을 도형, 글 상자, 표, 차트를 한 덩어리로 만든다. 오피스가 복사할 때 쓰는 것과 같은 모양이라 붙여넣으면 진짜가 된다."""

from __future__ import annotations

import io
import re
import zipfile
from xml.sax.saxutils import escape, quoteattr

from . import charts
from .charts import HEAD, LINK, MAIN, PARTS

CM = 360_000  # 1cm는 360,000 EMU
FORMAT = "Art::GVML ClipFormat"
KINDS = {"text": "rect", "rect": "rect", "round": "roundRect", "ellipse": "ellipse", "triangle": "triangle",
         "arrow": "rightArrow", "chevron": "chevron", "star": "star5", "line": "line",
         "bubble": "wedgeRoundRectCallout"}  # 꼬리는 상자 아래로 높이의 8분의 1만큼 나온다
FRAMES = ("table", "chart")
ALIGN = {"left": "l", "center": "ctr", "right": "r"}
ANCHOR = {"top": "t", "middle": "ctr", "bottom": "b"}
NUMBER = re.compile(r"[-–+]?|[-+−₩$€¥]?\d[\d,.]*\s?\S{0,3}")  # 표에서 오른쪽에 맞출 값: 1,240 2.4% 12kW, 빈칸과 줄표
COLOR = re.compile(r"#?([0-9a-fA-F]{6})")
UNPRINTABLE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")  # XML에 넣을 수 없는 글자

_CANVAS = "http://schemas.openxmlformats.org/drawingml/2006/lockedCanvas"
_OFFICE = "application/vnd.openxmlformats-officedocument"
Box = tuple[int, int, int, int]


def package(items: list[dict], page: list[float]) -> bytes:
    """앞에 적은 것이 아래에 깔린다. `page`는 슬라이드의 너비와 높이(cm)."""
    if not items:
        raise ValueError("items is empty")
    boxes = [_box(each, n) for n, each in enumerate(items, 1)]
    if len(page) != 2 or not all(1 <= side <= 150 for side in page):
        raise ValueError("page is [width, height] of the slide in centimetres")
    # 파워포인트는 붙여넣은 묶음을 슬라이드 한가운데에 놓는다. 묶음이 슬라이드만 하다고 적으면 모두 제자리에 놓인다
    wide, high = (round(side * CM) for side in page)
    group = (f'<a:nvGrpSpPr><a:cNvPr id="0" name=""/><a:cNvGrpSpPr/></a:nvGrpSpPr><a:grpSpPr><a:xfrm><a:off x="0" y="0"/>'
             f'<a:ext cx="{wide}" cy="{high}"/><a:chOff x="0" y="0"/><a:chExt cx="{wide}" cy="{high}"/></a:xfrm></a:grpSpPr>')
    body, drawn = "", []  # 차트의 그림과 숫자 표는 따로 담고 여기서는 가리키기만 한다
    for n, (each, box) in enumerate(zip(items, boxes), 1):
        kind = each.get("shape", "text")
        if kind == "chart":
            drawn.append(_chart(each, n))
            body += _frame(n, box, f'<a:graphicData uri="{charts.CHART}"><c:chart xmlns:c="{charts.CHART}" xmlns:r="{LINK}" '
                                   f'r:id="rId{len(drawn)}"/></a:graphicData>')
        else:
            body += _table(each, box, n) if kind == "table" else _shape(each, kind, box, n)
    return _zip(f'{HEAD}<a:graphic xmlns:a="{MAIN}"><a:graphicData uri="{_CANVAS}"><lc:lockedCanvas xmlns:lc="{_CANVAS}">'
                f"{group}{body}</lc:lockedCanvas></a:graphicData></a:graphic>", drawn)


def _zip(drawing: str, drawn: list[tuple[str, bytes]]) -> bytes:
    numbers = range(1, len(drawn) + 1)
    types = "".join(f'<Override PartName="/clipboard/charts/chart{n}.xml" ContentType="{_OFFICE}.drawingml.chart+xml"/>' for n in numbers)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as file:
        file.writestr("[Content_Types].xml", (
            f'{HEAD}<Types xmlns="{PARTS}/content-types"><Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" '
            f'ContentType="application/xml"/><Default Extension="xlsx" ContentType="{_OFFICE}.spreadsheetml.sheet"/>'
            f'<Override PartName="/clipboard/drawings/drawing1.xml" ContentType="{_OFFICE}.drawing+xml"/>{types}</Types>'))
        file.writestr("_rels/.rels", charts.links(("drawing", "clipboard/drawings/drawing1.xml")))
        file.writestr("clipboard/drawings/drawing1.xml", drawing)
        if drawn:
            file.writestr("clipboard/drawings/_rels/drawing1.xml.rels",
                          charts.links(*(("chart", f"../charts/chart{n}.xml") for n in numbers)))
        for n, (picture, book) in zip(numbers, drawn):
            file.writestr(f"clipboard/charts/chart{n}.xml", picture)
            file.writestr(f"clipboard/charts/_rels/chart{n}.xml.rels", charts.links(("package", f"../embeddings/book{n}.xlsx")))
            file.writestr(f"clipboard/embeddings/book{n}.xlsx", book)
    return out.getvalue()


def _box(item: dict, n: int) -> Box:
    if missing := [key for key in "xywh" if not isinstance(item.get(key), (int, float))]:
        raise ValueError(f"item {n}: {', '.join(missing)} must be a number of centimetres")
    x, y, w, h = (float(item[key]) for key in "xywh")
    if item.get("shape", "text") == "line":
        w, h = max(w, 0.0), max(h, 0.0)
    elif w <= 0 or h <= 0:
        raise ValueError(f"item {n}: w and h must be more than 0")
    if not all(abs(each) <= 200 for each in (x, y, w, h)):
        raise ValueError(f"item {n}: x, y, w and h are in centimetres")
    return round(x * CM), round(y * CM), round(w * CM), round(h * CM)


def _color(value: str, n: int) -> str:
    if not (found := COLOR.fullmatch(value.strip())):
        raise ValueError(f"item {n}: give colors as #RRGGBB, not '{value[:20]}'")
    return f'<a:solidFill><a:srgbClr val="{found[1].upper()}"/></a:solidFill>'


def _letters(item: dict, n: int) -> tuple[str, str]:
    """글자 크기와 굵기, 색과 글꼴."""
    size = round(float(item.get("size", 18)) * 100)
    if not 100 <= size <= 400_000:
        raise ValueError(f"item {n}: size is in points")
    latin, asian = [quoteattr(item["font"])] * 2 if item.get("font") else ('"+mn-lt"', '"+mn-ea"')
    return (f'sz="{size}" b="{int(bool(item.get("bold")))}"',
            f"{_color(item.get('color') or '#000000', n)}<a:latin typeface={latin}/><a:ea typeface={asian}/>")


def _paragraph(line: str, align: str, letters: tuple[str, str], inside: str = "") -> str:
    size, look = f'lang="ko-KR" altLang="en-US" {letters[0]}', letters[1]
    run = f"<a:r><a:rPr {size}>{look}</a:rPr><a:t>{escape(line)}</a:t></a:r>" if line else ""
    return f'<a:p><a:pPr algn="{align}">{inside}</a:pPr>{run}<a:endParaRPr {size}>{look}</a:endParaRPr></a:p>'


# ---------------------------------------------------------------- 도형과 글


def _shape(item: dict, kind: str, box: Box, n: int) -> str:
    if kind not in KINDS:
        raise ValueError(f"item {n}: shape must be one of {', '.join((*KINDS, *FRAMES))}")
    x, y, w, h = box
    fill = _color(item["fill"], n) if item.get("fill") and kind != "line" else "<a:noFill/>"
    edge = item.get("line") or (item.get("fill") or "#000000" if kind == "line" else None)
    width = round(float(item.get("line_pt", 1.5)) * 12700)
    outline = f'<a:ln w="{width}">{_color(edge, n)}</a:ln>' if edge else "<a:ln><a:noFill/></a:ln>"
    text = UNPRINTABLE.sub("", str(item.get("text") or "")).replace("\r\n", "\n")
    name = quoteattr(text.split("\n")[0][:30].strip() or f"{kind} {n}")
    return (f'<a:sp><a:nvSpPr><a:cNvPr id="{n + 1}" name={name}/><a:cNvSpPr/></a:nvSpPr><a:spPr><a:xfrm><a:off x="{x}" y="{y}"/>'
            f'<a:ext cx="{w}" cy="{h}"/></a:xfrm><a:prstGeom prst="{KINDS[kind]}"><a:avLst/></a:prstGeom>{fill}{outline}</a:spPr>'
            f"{_text(item, text, kind, n) if text else ''}</a:sp>")


def _text(item: dict, text: str, kind: str, n: int) -> str:
    """글만 있는 상자는 안쪽 여백을 없애, 적은 자리와 글자가 서는 자리를 같게 한다."""
    gap = 0 if kind == "text" and not item.get("fill") else 91_440
    align = ALIGN[item.get("align") or ("left" if kind == "text" else "center")]
    anchor = ANCHOR[item.get("valign") or ("top" if kind == "text" else "middle")]
    space = f'<a:lnSpc><a:spcPct val="{round(float(item.get("line_spacing", 1.0)) * 100_000)}"/></a:lnSpc>'
    letters = _letters(item, n)
    lines = "".join(_paragraph(line, align, letters, space) for line in text.split("\n"))
    return (f'<a:txSp><a:txBody><a:bodyPr vert="horz" wrap="square" lIns="{gap}" tIns="{gap // 2}" rIns="{gap}" bIns="{gap // 2}" '
            f'anchor="{anchor}"><a:noAutofit/></a:bodyPr><a:lstStyle/>{lines}</a:txBody><a:useSpRect/></a:txSp>')


# ---------------------------------------------------------------- 표와 차트


def _frame(n: int, box: Box, data: str) -> str:
    x, y, w, h = box
    return (f'<a:graphicFrame><a:nvGraphicFramePr><a:cNvPr id="{n + 1}" name="item {n}"/><a:cNvGraphicFramePr/></a:nvGraphicFramePr>'
            f'<a:graphic>{data}</a:graphic><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm></a:graphicFrame>')


def _rows(item: dict, n: int) -> list[list]:
    rows = item.get("rows") or []
    if len(rows) < 2 or not 2 <= len(rows[0]) <= 26 or len({len(row) for row in rows}) > 1:
        raise ValueError(f"item {n}: rows needs a first row of headings and more rows, all with the same number of cells (2 to 26)")
    return [[UNPRINTABLE.sub("", cell).strip() if isinstance(cell, str) else cell for cell in row] for row in rows]


def _table(item: dict, box: Box, n: int) -> str:
    """첫 줄은 머리글. 숫자만 있는 칸은 오른쪽에 맞추고, 세로줄 없이 가로줄만 긋는다."""
    rows, (_, _, w, h) = [[str(cell) for cell in row] for row in _rows(item, n)], box
    shares, last = item.get("widths") or [1] * len(rows[0]), len(rows) - 1
    if len(shares) != len(rows[0]) or min(shares) <= 0:
        raise ValueError(f"item {n}: widths needs one number for each of the {len(rows[0])} columns")
    align = ["r" if at > 0 and all(NUMBER.fullmatch(row[at]) for row in rows[1:]) else "l" for at in range(len(shares))]
    head, total = item.get("fill") or "#1F2A44", item.get("total_fill")
    none = "".join(f'<a:{side} w="0"><a:noFill/></a:{side}>' for side in ("lnL", "lnR", "lnT"))
    rule = f'{none}<a:lnB w="9525">{_color(item.get("line") or "#BFC5CC", n)}</a:lnB>'
    lines = ""
    for y, row in enumerate(rows):
        back = head if y == 0 else total if y == last else None
        letters = _letters(item | {"bold": back is not None} | ({"color": _readable(back, n)} if y == 0 else {}), n)
        look = f'<a:tcPr marL="144000" marR="144000" marT="36000" marB="36000" anchor="ctr">{rule}{_color(back, n) if back else "<a:noFill/>"}</a:tcPr>'
        cells = "".join(f"<a:tc><a:txBody><a:bodyPr/><a:lstStyle/>{_paragraph(cell, align[x], letters)}</a:txBody>{look}</a:tc>"
                        for x, cell in enumerate(row))
        lines += f'<a:tr h="{h // len(rows)}">{cells}</a:tr>'
    grid = "".join(f'<a:gridCol w="{round(w * share / sum(shares))}"/>' for share in shares)
    return _frame(n, box, '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table"><a:tbl><a:tblPr firstRow="1"/>'
                          f"<a:tblGrid>{grid}</a:tblGrid>{lines}</a:tbl></a:graphicData>")


def _readable(back: str, n: int) -> str:
    """바탕색 위에서 잘 보이는 글자색."""
    _color(back, n)
    red, green, blue = bytes.fromhex(back.strip().lstrip("#"))
    return "#1A1A1A" if red * 0.299 + green * 0.587 + blue * 0.114 > 150 else "#FFFFFF"


def _chart(item: dict, n: int) -> tuple[str, bytes]:
    rows, kind = _rows(item, n), item.get("type", "bar")
    if kind not in charts.TYPES:
        raise ValueError(f"item {n}: type must be one of {', '.join(charts.TYPES)}")
    if any(isinstance(cell, bool) or not isinstance(cell, (int, float)) for row in rows[1:] for cell in row[1:]):
        raise ValueError(f"item {n}: in a chart every cell but the first of each row must be a plain number, such as 1240")
    many = kind == "pie" or len(rows[0]) > 2
    paint = [_color(each, n) for each in item.get("colors") or []] or [
        f'<a:solidFill><a:schemeClr val="accent{at}"/></a:solidFill>' for at in (range(1, 7) if many else (1,))]
    size, look = _letters(item, n)
    places = max(len(f"{cell}".partition(".")[2].rstrip("0")) for row in rows[1:] for cell in row[1:])
    form = item.get("format") or "#,##0" + ("." + "0" * min(places, 3) if places else "")
    drawing = charts.chart(kind, rows, paint, f"<a:defRPr {size}>{look}</a:defRPr>", form,
                           min(500, max(0, round(float(item.get("gap", 70))))))
    return drawing, charts.workbook(rows)
