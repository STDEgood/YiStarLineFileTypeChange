"""Word 文档（.docx）读取与写入。"""

from __future__ import annotations

import base64
import io
import re
from pathlib import Path
from typing import Any, Sequence

from docx import Document as open_docx
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from docx.shared import Cm, Pt, RGBColor
from docx.table import Table as DocxTable
from docx.text.paragraph import Paragraph as DocxParagraph

from ..model import Block, Doc, Run, merge_runs
from ..registry import Options

_HEADING_RE = re.compile(r"^(?:heading|标题)\s*([1-9])$", re.I)
_PAGE_SIZES = {
    "a4": (21.0, 29.7),
    "a3": (29.7, 42.0),
    "a5": (14.8, 21.0),
    "b5": (17.6, 25.0),
    "letter": (21.59, 27.94),
    "legal": (21.59, 35.56),
}

DEFAULT_EA_FONT = "微软雅黑"
DEFAULT_LATIN_FONT = "Calibri"


# --------------------------------------------------------------------------
# 读取
# --------------------------------------------------------------------------
def read_docx(path: Path, opts: Options | None = None) -> Doc:
    document = open_docx(str(path))
    doc = Doc()
    try:
        props = document.core_properties
        doc.title = (props.title or "").strip()
        doc.author = (props.author or "").strip()
    except Exception:  # pragma: no cover - 属性缺失时忽略
        pass
    body = document.element.body
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            _read_paragraph(DocxParagraph(child, document), doc)
        elif child.tag == qn("w:tbl"):
            block = _read_table(DocxTable(child, document))
            if block is not None:
                doc.add(block)
    if doc.title and (not doc.blocks or doc.blocks[0].kind != "heading"):
        doc.blocks.insert(0, Block.heading(doc.title, 1))
    return doc


def _read_paragraph(para: DocxParagraph, doc: Doc) -> None:
    text = para.text.strip()
    level = _heading_level(para)
    has_image = bool(para._p.findall(".//" + qn("w:drawing")))
    if not text and not has_image:
        return
    if level is not None:
        if text:
            doc.add(Block.heading(text, level))
        return
    list_level = _list_level(para)
    if list_level is not None:
        ordered = _is_ordered(para)
        block = Block("list_item")
        block.ordered = ordered
        block.level = list_level
        block.runs = merge_runs(_paragraph_runs(para))
        if not block.runs:
            block.text = text
        doc.add(block)
        return
    block = Block("paragraph")
    block.runs = merge_runs(_paragraph_runs(para))
    if not block.runs:
        block.text = text
    style_name = (para.style.name if para.style is not None else "").lower()
    if "quote" in style_name or "引用" in style_name:
        block.kind = "quote"
    doc.add(block)


def _heading_level(para: DocxParagraph) -> int | None:
    pPr = para._p.pPr
    if pPr is not None:
        outline = pPr.find(qn("w:outlineLvl"))
        if outline is not None:
            value = outline.get(qn("w:val"))
            if value is not None and value.isdigit():
                lvl = int(value)
                if lvl < 6:
                    return lvl + 1
    try:
        name = para.style.name if para.style is not None else ""
    except Exception:
        name = ""
    if not name:
        return None
    match = _HEADING_RE.match(name.strip())
    if match:
        return int(match.group(1))
    if name.strip().lower() in ("title", "标题"):
        return 1
    return None


def _list_level(para: DocxParagraph) -> int | None:
    pPr = para._p.pPr
    if pPr is not None:
        numPr = pPr.find(qn("w:numPr"))
        if numPr is not None:
            ilvl = numPr.find(qn("w:ilvl"))
            level = 0
            if ilvl is not None:
                value = ilvl.get(qn("w:val"))
                level = int(value) if value and value.isdigit() else 0
            return min(level, 8)
    try:
        name = (para.style.name or "").lower()
    except Exception:
        return None
    if "list" in name or "列表" in name:
        m = re.search(r"(\d)", name)
        return max(0, int(m.group(1)) - 1) if m else 0
    return None


def _is_ordered(para: DocxParagraph) -> bool:
    try:
        name = (para.style.name or "").lower()
    except Exception:
        name = ""
    if "number" in name or "编号" in name:
        return True
    pPr = para._p.pPr
    if pPr is not None:
        numPr = pPr.find(qn("w:numPr"))
        if numPr is not None:
            num_id = numPr.find(qn("w:numId"))
            if num_id is not None:
                value = num_id.get(qn("w:val"))
                try:
                    if value and int(value) > 0:
                        # 解析 numbering.xml 里的编号格式
                        return _numbering_is_ordered(para, value)
                except (TypeError, ValueError):
                    pass
    return False


def _numbering_is_ordered(para: DocxParagraph, num_id: str) -> bool:
    try:
        part = para.part
        numbering = part.numbering_part.element
    except Exception:
        return True
    for num in numbering.findall(qn("w:num")):
        if num.get(qn("w:numId")) != num_id:
            continue
        abstract = num.find(qn("w:abstractNumId"))
        if abstract is None:
            return True
        abs_id = abstract.get(qn("w:val"))
        for abs_num in numbering.findall(qn("w:abstractNum")):
            if abs_num.get(qn("w:abstractNumId")) != abs_id:
                continue
            fmt = abs_num.find(".//" + qn("w:numFmt"))
            if fmt is not None:
                return (fmt.get(qn("w:val")) or "bullet") != "bullet"
    return True


def _paragraph_runs(para: DocxParagraph) -> list[Run]:
    runs: list[Run] = []
    for child in para._p.iterchildren():
        if child.tag == qn("w:r"):
            runs.extend(_runs_from_element(child, ""))
        elif child.tag == qn("w:hyperlink"):
            link = ""
            rid = child.get(qn("r:id"))
            if rid:
                try:
                    link = para.part.rels[rid].target_ref
                except Exception:
                    link = ""
            for r_el in child.iter(qn("w:r")):
                runs.extend(_runs_from_element(r_el, link))
    return _drop_empty(runs)


def _runs_from_element(r_el, link: str) -> list[Run]:
    text_parts: list[str] = []
    for node in r_el.iter():
        tag = node.tag
        if tag == qn("w:t"):
            text_parts.append(node.text or "")
        elif tag == qn("w:tab"):
            text_parts.append("\t")
        elif tag in (qn("w:br"), qn("w:cr")):
            text_parts.append("\n")
        elif tag == qn("w:noBreakHyphen"):
            text_parts.append("-")
    text = "".join(text_parts)
    if not text:
        return []
    run = Run(text=text, link=link)
    rPr = r_el.find(qn("w:rPr"))
    if rPr is not None:
        run.bold = _toggle(rPr.find(qn("w:b")))
        run.italic = _toggle(rPr.find(qn("w:i")))
        u = rPr.find(qn("w:u"))
        if u is not None:
            run.underline = (u.get(qn("w:val")) or "single") != "none"
        run.strike = _toggle(rPr.find(qn("w:strike")))
        color = rPr.find(qn("w:color"))
        if color is not None:
            val = (color.get(qn("w:val")) or "").strip()
            if re.fullmatch(r"[0-9A-Fa-f]{6}", val):
                run.color = "#" + val.lower()
        sz = rPr.find(qn("w:sz"))
        if sz is not None:
            try:
                run.size = float(sz.get(qn("w:val")) or 0) / 2.0
            except (TypeError, ValueError):
                pass
        fonts = rPr.find(qn("w:rFonts"))
        if fonts is not None:
            name = fonts.get(qn("w:ascii")) or fonts.get(qn("w:eastAsia")) or ""
            if name.lower() in ("consolas", "courier new", "courier", "monaco", "menlo"):
                run.code = True
    return [run]


def _toggle(element) -> bool:
    if element is None:
        return False
    value = element.get(qn("w:val"))
    if value is None:
        return True
    return value.lower() not in ("0", "false", "off", "none")


def _drop_empty(runs: Sequence[Run]) -> list[Run]:
    return [r for r in runs if r.text]


def _read_table(table: DocxTable) -> Block | None:
    rows: list[list[list[Run]]] = []
    for row in table.rows:
        cells: list[list[Run]] = []
        for cell in row.cells:
            runs: list[Run] = []
            for i, para in enumerate(cell.paragraphs):
                if i:
                    runs.append(Run("\n"))
                runs.extend(_paragraph_runs(para))
            cells.append(runs)
        if cells:
            rows.append(cells)
    if not rows:
        return None
    width = max(len(r) for r in rows)
    for row in rows:
        while len(row) < width:
            row.append([])
    return Block("table", rows=rows, header_rows=1 if len(rows) > 1 else 0)


# --------------------------------------------------------------------------
# 写入
# --------------------------------------------------------------------------
def write_docx(doc: Doc, path: Path, opts: Options) -> None:
    document = open_docx()
    _setup_page(document, opts)
    _setup_styles(document, opts)
    if doc.title:
        document.core_properties.title = doc.title
    if doc.author:
        document.core_properties.author = doc.author
    title_emitted = any(b.kind == "heading" for b in doc.blocks[:1])
    if doc.title and not title_emitted:
        para = document.add_paragraph()
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = para.add_run(doc.title)
        run.bold = True
        run.font.size = Pt(max(opts.font_size + 8, 20))
        _set_font(run, DEFAULT_LATIN_FONT, DEFAULT_EA_FONT)

    number_counters: dict[int, int] = {}
    for block in doc.blocks:
        if block.kind == "heading":
            _write_heading(document, block, opts)
            number_counters.clear()
        elif block.kind == "paragraph":
            para = document.add_paragraph()
            para.paragraph_format.space_after = Pt(opts.font_size * 0.35)
            para.paragraph_format.line_spacing = 1.35
            _write_runs(para, block.runs, opts)
        elif block.kind == "list_item":
            _write_list_item(document, block, opts, number_counters)
        elif block.kind == "code":
            _write_code(document, block, opts)
        elif block.kind == "quote":
            _write_quote(document, block, opts)
        elif block.kind == "rule":
            para = document.add_paragraph()
            _bottom_border(para, "BFBFBF", size=6)
        elif block.kind == "table":
            _write_table(document, block, opts)
        elif block.kind == "image":
            _write_image(document, block, opts)
        elif block.kind == "page_break":
            document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    document.save(str(path))


def _setup_page(document, opts: Options) -> None:
    width_cm, height_cm = _PAGE_SIZES.get((opts.page_size or "a4").lower(), _PAGE_SIZES["a4"])
    for section in document.sections:
        section.page_width = Cm(width_cm)
        section.page_height = Cm(height_cm)
        section.top_margin = Cm(opts.margin)
        section.bottom_margin = Cm(opts.margin)
        section.left_margin = Cm(opts.margin)
        section.right_margin = Cm(opts.margin)


def _setup_styles(document, opts: Options) -> None:
    normal = document.styles["Normal"]
    normal.font.size = Pt(opts.font_size)
    _set_font_element(normal.element, DEFAULT_LATIN_FONT, DEFAULT_EA_FONT)
    normal.paragraph_format.line_spacing = 1.35
    normal.paragraph_format.space_after = Pt(opts.font_size * 0.35)
    for level in range(1, 7):
        try:
            style = document.styles[f"Heading {level}"]
        except KeyError:
            continue
        size = {1: 20, 2: 16.5, 3: 14, 4: 12.5, 5: 11.5, 6: 11}[level]
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = RGBColor(0x1A, 0x1A, 0x1A)
        _set_font_element(style.element, DEFAULT_LATIN_FONT, DEFAULT_EA_FONT)
        style.paragraph_format.space_before = Pt(size * 0.7)
        style.paragraph_format.space_after = Pt(size * 0.35)


def _set_font_element(style_element, latin: str, east_asia: str) -> None:
    rPr = style_element.find(qn("w:rPr"))
    if rPr is None:
        rPr = OxmlElement("w:rPr")
        style_element.append(rPr)
    fonts = rPr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rPr.insert(0, fonts)
    fonts.set(qn("w:ascii"), latin)
    fonts.set(qn("w:hAnsi"), latin)
    fonts.set(qn("w:eastAsia"), east_asia)
    fonts.set(qn("w:cs"), latin)


def _set_font(run, latin: str, east_asia: str) -> None:
    rPr = run._element.get_or_add_rPr()
    fonts = rPr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rPr.insert(0, fonts)
    fonts.set(qn("w:ascii"), latin)
    fonts.set(qn("w:hAnsi"), latin)
    fonts.set(qn("w:eastAsia"), east_asia)


def _write_heading(document, block: Block, opts: Options) -> None:
    level = max(1, min(6, block.level))
    try:
        para = document.add_heading("", level=level)
    except (KeyError, ValueError):
        para = document.add_paragraph()
    _write_runs(para, block.runs or [Run(block.text)], opts)


def _write_runs(para, runs: Sequence[Run], opts: Options) -> None:
    for run in runs or []:
        if run.text == "":
            continue
        pieces = run.text.split("\n")
        for index, piece in enumerate(pieces):
            if index:
                para.add_run().add_break()
            if not piece:
                continue
            if run.link:
                _add_hyperlink(para, piece, run.link, run)
            else:
                target = para.add_run(piece)
                _apply_run(target, run, opts)


def _apply_run(target, run: Run, opts: Options) -> None:
    target.bold = run.bold
    target.italic = run.italic
    target.underline = run.underline
    if run.strike:
        target.font.strike = True
    if run.code:
        _set_font(target, "Consolas", "Consolas")
    else:
        _set_font(target, DEFAULT_LATIN_FONT, DEFAULT_EA_FONT)
    if run.size:
        target.font.size = Pt(run.size)
    if run.color:
        try:
            target.font.color.rgb = RGBColor.from_string(run.color.lstrip("#").upper())
        except (ValueError, TypeError):
            pass


def _add_hyperlink(para, text: str, url: str, style: Run | None = None) -> None:
    try:
        part = para.part
        r_id = part.relate_to(
            url,
            "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
            is_external=True,
        )
    except Exception:
        para.add_run(text)
        return
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), r_id)
    new_run = OxmlElement("w:r")
    rPr = OxmlElement("w:rPr")
    if style is not None and style.bold:
        rPr.append(OxmlElement("w:b"))
    if style is not None and style.italic:
        rPr.append(OxmlElement("w:i"))
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "0969DA")
    rPr.append(color)
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    rPr.append(underline)
    new_run.append(rPr)
    t = OxmlElement("w:t")
    t.text = text
    t.set(qn("xml:space"), "preserve")
    new_run.append(t)
    hyperlink.append(new_run)
    para._p.append(hyperlink)


def _write_list_item(document, block: Block, opts: Options, counters: dict[int, int]) -> None:
    level = min(block.level, 2)
    if block.ordered:
        counters[block.level] = counters.get(block.level, 0) + 1
        for deeper in [k for k in counters if k > block.level]:
            counters.pop(deeper, None)
        para = document.add_paragraph()
        para.paragraph_format.left_indent = Cm(0.74 + 0.6 * block.level)
        para.paragraph_format.first_line_indent = Cm(-0.5)
        marker = f"{counters[block.level]}. "
        _write_runs(para, [Run(marker)] + list(block.runs), opts)
    else:
        style_name = "List Bullet" if level == 0 else f"List Bullet {level + 1}"
        try:
            para = document.add_paragraph(style=style_name)
        except (KeyError, ValueError):
            para = document.add_paragraph(style="List Bullet")
        _write_runs(para, block.runs, opts)
    para.paragraph_format.space_after = Pt(opts.font_size * 0.2)


def _write_code(document, block: Block, opts: Options) -> None:
    para = document.add_paragraph()
    para.paragraph_format.space_before = Pt(4)
    para.paragraph_format.space_after = Pt(6)
    para.paragraph_format.line_spacing = 1.15
    para.paragraph_format.left_indent = Cm(0.3)
    _shading(para, "F6F8FA")
    _box_border(para, "E1E4E8")
    lines = block.text.split("\n")
    for index, line in enumerate(lines):
        if index:
            para.add_run().add_break()
        target = para.add_run(line)
        target.font.size = Pt(max(8.5, opts.font_size - 1.5))
        _set_font(target, "Consolas", "Consolas")


def _write_quote(document, block: Block, opts: Options) -> None:
    para = document.add_paragraph()
    para.paragraph_format.left_indent = Cm(0.6)
    para.paragraph_format.space_before = Pt(4)
    para.paragraph_format.space_after = Pt(6)
    _left_border(para, "D0D7DE", size=18)
    for index, line in enumerate(block.text.split("\n")):
        if index:
            para.add_run().add_break()
        target = para.add_run(line)
        target.italic = True
        target.font.color.rgb = RGBColor(0x57, 0x60, 0x6A)
        _set_font(target, DEFAULT_LATIN_FONT, DEFAULT_EA_FONT)


def _write_table(document, block: Block, opts: Options) -> None:
    matrix = block.table_matrix()
    if not matrix:
        return
    cols = max(len(row) for row in matrix)
    table = document.add_table(rows=len(matrix), cols=cols)
    try:
        table.style = "Table Grid"
    except (KeyError, ValueError):
        pass
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for r, row in enumerate(block.rows):
        for c in range(cols):
            cell = table.cell(r, c)
            cell.paragraphs[0].text = ""
            runs = row[c] if c < len(row) else []
            para = cell.paragraphs[0]
            _write_runs(para, runs, opts)
            para.paragraph_format.space_after = Pt(0)
            if block.header_rows and r < block.header_rows:
                _cell_shading(cell, "F2F4F6")
                for run in para.runs:
                    run.bold = True
    document.add_paragraph()


def _write_image(document, block: Block, opts: Options) -> None:
    source = _image_source(block.src)
    if source is None:
        if block.alt:
            document.add_paragraph(f"[图片] {block.alt}")
        return
    try:
        document.add_picture(source, width=Cm(15.0))
    except Exception:
        if block.alt:
            document.add_paragraph(f"[图片] {block.alt}")


def _image_source(src: str):
    if not src:
        return None
    if src.startswith("data:"):
        try:
            _, data = src.split(",", 1)
            stream = io.BytesIO(base64.b64decode(data))
            stream.name = "image.png"
            return stream
        except Exception:
            return None
    path = Path(src)
    return str(path) if path.exists() else None


# -- XML 小工具 ------------------------------------------------------------
def _shading(paragraph, fill: str) -> None:
    pPr = paragraph._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    pPr.append(shd)


def _cell_shading(cell, fill: str) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tcPr.append(shd)


def _border(paragraph, edge: str, color: str, size: int) -> None:
    pPr = paragraph._p.get_or_add_pPr()
    borders = pPr.find(qn("w:pBdr"))
    if borders is None:
        borders = OxmlElement("w:pBdr")
        pPr.append(borders)
    element = OxmlElement(f"w:{edge}")
    element.set(qn("w:val"), "single")
    element.set(qn("w:sz"), str(size))
    element.set(qn("w:space"), "4")
    element.set(qn("w:color"), color)
    borders.append(element)


def _bottom_border(paragraph, color: str, size: int = 6) -> None:
    _border(paragraph, "bottom", color, size)


def _left_border(paragraph, color: str, size: int = 18) -> None:
    _border(paragraph, "left", color, size)


def _box_border(paragraph, color: str, size: int = 4) -> None:
    for edge in ("top", "left", "bottom", "right"):
        _border(paragraph, edge, color, size)


def register() -> None:
    from .base import reader, writer

    reader("docx", read_docx, label="读取 Word 文档")
    writer("docx", write_docx, label="写入 Word 文档")
