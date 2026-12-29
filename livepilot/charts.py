"""슬라이드에 한 번에 놓을 차트. 숫자가 담긴 엑셀 표를 함께 넣어 두어, 붙여넣은 뒤에도 '데이터 편집'으로 고칠 수 있다."""

from __future__ import annotations

import io
import zipfile
from xml.sax.saxutils import escape, quoteattr

HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
MAIN = "http://schemas.openxmlformats.org/drawingml/2006/main"
CHART = "http://schemas.openxmlformats.org/drawingml/2006/chart"
LINK = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PARTS = "http://schemas.openxmlformats.org/package/2006"
SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
TYPES = ("bar", "hbar", "line", "pie")
_NOTHING = "<a:noFill/><a:ln><a:noFill/></a:ln>"
_AXES = '<c:axId val="111"/><c:axId val="222"/>'


def chart(kind: str, rows: list[list], paint: list[str], letters: str, form: str, gap: int) -> str:
    """`rows`의 첫 줄은 계열 이름, 첫 칸은 항목 이름. `paint`는 계열마다(계열이 하나면 막대마다) 칠할 색, `letters`는 글자 모양."""
    alone, form = len(rows[0]) == 2, quoteattr(form)
    text = f'<c:txPr><a:bodyPr/><a:lstStyle/><a:p><a:pPr>{letters}</a:pPr><a:endParaRPr lang="ko-KR"/></a:p></c:txPr>'
    body = "".join(_series(kind, rows, n, paint, form, text, alone) for n in range(1, len(rows[0])))
    if kind == "pie":
        plot = f'<c:pieChart><c:varyColors val="1"/>{body}<c:firstSliceAng val="0"/></c:pieChart>'
    elif kind == "line":
        plot = (f'<c:lineChart><c:grouping val="standard"/><c:varyColors val="0"/>{body}<c:marker val="1"/>{_AXES}</c:lineChart>'
                + _axes(False, alone, form, text, ""))
    else:
        # 막대는 길이로 읽으므로 0에서 시작해야 한다. 정해 두지 않으면 비슷한 값들의 차이가 부풀려진다
        floor = "" if any(cell < 0 for row in rows[1:] for cell in row[1:]) else '<c:min val="0"/>'
        plot = (f'<c:barChart><c:barDir val="{"bar" if kind == "hbar" else "col"}"/><c:grouping val="clustered"/>'
                f'<c:varyColors val="0"/>{body}<c:gapWidth val="{gap}"/>{_AXES}</c:barChart>'
                + _axes(kind == "hbar", alone, form, text, floor))
    legend = "" if alone and kind != "pie" else (
        f'<c:legend><c:legendPos val="{"r" if kind == "pie" else "t"}"/><c:overlay val="0"/>{text}</c:legend>')
    return (f'{HEAD}<c:chartSpace xmlns:c="{CHART}" xmlns:a="{MAIN}" xmlns:r="{LINK}"><c:roundedCorners val="0"/><c:chart>'
            f'<c:autoTitleDeleted val="1"/><c:plotArea><c:layout/>{plot}</c:plotArea>{legend}<c:plotVisOnly val="1"/>'
            f'<c:dispBlanksAs val="gap"/></c:chart><c:spPr>{_NOTHING}</c:spPr>{text}'
            '<c:externalData r:id="rId1"><c:autoUpdate val="0"/></c:externalData></c:chartSpace>')


def _series(kind: str, rows: list[list], n: int, paint: list[str], form: str, text: str, alone: bool) -> str:
    column, last, items = chr(ord("A") + n), len(rows), rows[1:]
    upright = "" if kind in ("line", "pie") else '<c:invertIfNegative val="0"/>'
    points = "" if kind == "line" or not (alone or kind == "pie") else "".join(
        f'<c:dPt><c:idx val="{at}"/>{upright}<c:bubble3D val="0"/>{_look(kind, paint[at % len(paint)])}</c:dPt>'
        for at in range(len(items)))
    place = {"bar": "outEnd", "hbar": "outEnd", "line": "t", "pie": "outEnd"}[kind]
    labels = (f'<c:dLbls><c:numFmt formatCode={form} sourceLinked="0"/><c:spPr>{_NOTHING}</c:spPr>{text}<c:dLblPos val="{place}"/>'
              '<c:showLegendKey val="0"/><c:showVal val="1"/><c:showCatName val="0"/><c:showSerName val="0"/>'
              '<c:showPercent val="0"/><c:showBubbleSize val="0"/></c:dLbls>') if alone else ""
    heads = "".join(f'<c:pt idx="{at}"><c:v>{escape(str(row[0]))}</c:v></c:pt>' for at, row in enumerate(items))
    values = "".join(f'<c:pt idx="{at}"><c:v>{row[n]}</c:v></c:pt>' for at, row in enumerate(items))
    marker = '<c:marker><c:symbol val="circle"/><c:size val="8"/></c:marker>' if kind == "line" else ""
    return (f'<c:ser><c:idx val="{n - 1}"/><c:order val="{n - 1}"/><c:tx><c:strRef><c:f>Sheet1!${column}$1</c:f><c:strCache>'
            f'<c:ptCount val="1"/><c:pt idx="0"><c:v>{escape(str(rows[0][n]))}</c:v></c:pt></c:strCache></c:strRef></c:tx>'
            f"{_look(kind, paint[(n - 1) % len(paint)])}{upright}{marker}{points}{labels}"
            f'<c:cat><c:strRef><c:f>Sheet1!$A$2:$A${last}</c:f><c:strCache><c:ptCount val="{len(items)}"/>{heads}'
            f"</c:strCache></c:strRef></c:cat><c:val><c:numRef><c:f>Sheet1!${column}$2:${column}${last}</c:f><c:numCache>"
            f'<c:formatCode>General</c:formatCode><c:ptCount val="{len(items)}"/>{values}</c:numCache></c:numRef></c:val>'
            + ('<c:smooth val="0"/>' if kind == "line" else "") + "</c:ser>")


def _look(kind: str, paint: str) -> str:
    if kind == "line":
        return f'<c:spPr><a:ln w="38100" cap="rnd">{paint}<a:round/></a:ln></c:spPr>'
    edge = '<a:ln w="19050"><a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill></a:ln>' if kind == "pie" else ""
    return f"<c:spPr>{paint}{edge}</c:spPr>"


def _axes(lying: bool, alone: bool, form: str, text: str, floor: str) -> str:
    """값을 막대에 적었으면 값 축은 없앤다. 가로 막대는 그대로 두면 첫 항목이 맨 아래로 가므로 뒤집는다."""
    grid = "" if alone else ('<c:majorGridlines><c:spPr><a:ln w="6350"><a:solidFill><a:srgbClr val="D9DEE4"/></a:solidFill></a:ln>'
                             "</c:spPr></c:majorGridlines>")
    quiet = '<c:majorTickMark val="none"/><c:minorTickMark val="none"/>'
    return (f'<c:catAx><c:axId val="111"/><c:scaling><c:orientation val="{"maxMin" if lying else "minMax"}"/></c:scaling>'
            f'<c:delete val="0"/><c:axPos val="{"l" if lying else "b"}"/><c:numFmt formatCode="General" sourceLinked="0"/>{quiet}'
            '<c:tickLblPos val="low"/><c:spPr><a:ln w="9525"><a:solidFill><a:srgbClr val="BFC5CC"/></a:solidFill></a:ln></c:spPr>'
            f'{text}<c:crossAx val="222"/><c:crosses val="autoZero"/></c:catAx>'
            f'<c:valAx><c:axId val="222"/><c:scaling><c:orientation val="minMax"/>{floor}</c:scaling><c:delete val="{int(alone)}"/>'
            f'<c:axPos val="{"b" if lying else "l"}"/>{grid}<c:numFmt formatCode={form} sourceLinked="0"/>{quiet}'
            f'<c:tickLblPos val="nextTo"/><c:spPr><a:ln><a:noFill/></a:ln></c:spPr>{text}<c:crossAx val="111"/>'
            f'<c:crosses val="{"max" if lying else "autoZero"}"/></c:valAx>')


def workbook(rows: list[list]) -> bytes:
    """'데이터 편집'을 누르면 열리는 엑셀 파일."""
    lines = ""
    for y, row in enumerate(rows, 1):
        cells = "".join(
            f'<c r="{chr(ord("A") + x)}{y}"><v>{cell}</v></c>' if x and y > 1 else
            f'<c r="{chr(ord("A") + x)}{y}" t="inlineStr"><is><t>{escape(str(cell))}</t></is></c>' for x, cell in enumerate(row))
        lines += f'<row r="{y}">{cells}</row>'
    kind = "application/vnd.openxmlformats-officedocument.spreadsheetml"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as file:
        file.writestr("[Content_Types].xml", (
            f'{HEAD}<Types xmlns="{PARTS}/content-types"><Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{kind}.sheet.main+xml"/>'
            f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{kind}.worksheet+xml"/></Types>'))
        file.writestr("_rels/.rels", links(("officeDocument", "xl/workbook.xml")))
        file.writestr("xl/workbook.xml", (f'{HEAD}<workbook xmlns="{SHEET}" xmlns:r="{LINK}"><sheets>'
                                          '<sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>'))
        file.writestr("xl/_rels/workbook.xml.rels", links(("worksheet", "worksheets/sheet1.xml")))
        file.writestr("xl/worksheets/sheet1.xml", f'{HEAD}<worksheet xmlns="{SHEET}"><sheetData>{lines}</sheetData></worksheet>')
    return out.getvalue()


def links(*targets: tuple[str, str]) -> str:
    """rId1부터 차례로 번호가 붙는다."""
    each = "".join(f'<Relationship Id="rId{n}" Type="{LINK}/{kind}" Target="{target}"/>' for n, (kind, target) in enumerate(targets, 1))
    return f'{HEAD}<Relationships xmlns="{PARTS}/relationships">{each}</Relationships>'
