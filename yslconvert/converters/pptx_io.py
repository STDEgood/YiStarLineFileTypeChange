"""PowerPoint（.pptx）读取与生成。

读取：每张幻灯片变成一个二级标题 + 若干段落/列表项。
生成：按标题切分幻灯片，标题进标题占位框，正文进内容框。
"""

from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Any, Iterable, Sequence

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls
from pptx.util import Emu, Inches, Pt

from ..model import Block, Doc, Run, merge_runs
from ..registry import Options

EA_FONT = "微软雅黑"
LATIN_FONT = "Segoe UI"
ACCENT = RGBColor(0x0B, 0x66, 0xD9)
TEXT = RGBColor(0x1F, 0x23, 0x28)
MUTED = RGBColor(0x57, 0x60, 0x6A)

SLIDE_W = Inches(13.333)
SLIDE_H = Inches(7.5)


# --------------------------------------------------------------------------
# 读取
# --------------------------------------------------------------------------
def read_pptx(path: Path, opts: Options | None = None) -> Doc:
    presentation = Presentation(str(path))
    doc = Doc()
    doc.title = path.stem
    for index, slide in enumerate(presentation.slides, start=1):
        title = _slide_title(slide)
        heading = title or f"第 {index} 页"
        doc.add(Block.heading(heading, 2))
        for shape in slide.shapes:
            if shape == slide.shapes.title:
                continue
            if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                _read_text_frame(shape.text_frame, doc)
            elif getattr(shape, "has_table", False) and shape.has_table:
                block = _read_table(shape.table)
                if block is not None:
                    doc.add(block)
        notes = _slide_notes(slide)
        if notes:
            doc.add(Block.quote(notes))
    return doc


def _slide_title(slide) -> str:
    try:
        if slide.shapes.title is not None:
            return (slide.shapes.title.text or "").strip()
    except (AttributeError, KeyError):
        pass
    for shape in slide.shapes:
        if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
            return shape.text_frame.text.strip().split("\n")[0]
    return ""


def _slide_notes(slide) -> str:
    try:
        frame = slide.notes_slide.notes_text_frame
        return (frame.text or "").strip()
    except Exception:
        return ""


def _read_text_frame(frame, doc: Doc) -> None:
    for para in frame.paragraphs:
        runs = [Run(r.text, bold=bool(r.font.bold), italic=bool(r.font.italic)) for r in para.runs if r.text]
        text = "".join(r.text for r in runs).strip()
        if not text:
            continue
        level = int(getattr(para, "level", 0) or 0)
        if level == 0:
            doc.add(Block.paragraph(merge_runs(runs)))
        else:
            doc.add(Block.list_item(merge_runs(runs), level=level - 1))


def _read_table(table) -> Block | None:
    rows: list[list[list[Run]]] = []
    for row in table.rows:
        cells: list[list[Run]] = []
        for cell in row.cells:
            cells.append([Run(" ".join(cell.text.split()))] if cell.text else [])
        rows.append(cells)
    if not rows:
        return None
    return Block("table", rows=rows, header_rows=1)


# --------------------------------------------------------------------------
# 生成
# --------------------------------------------------------------------------
def _plan_slides(doc: Doc) -> list[tuple[str, list[Block]]]:
    """按二级及以上的标题切分幻灯片。"""
    slides: list[tuple[str, list[Block]]] = []
    title = doc.title or "演示文稿"
    current_title = title
    current: list[Block] = []
    started = False
    for block in doc.blocks:
        if block.kind == "heading" and block.level <= 2:
            if started or current:
                slides.append((current_title, current))
            current_title = block.text or "未命名"
            current = []
            started = True
        else:
            current.append(block)
    if current or not slides:
        slides.append((current_title, current))
    return slides


def write_pptx(doc: Doc, path: Path, opts: Options) -> None:
    presentation = Presentation()
    presentation.slide_width = SLIDE_W
    presentation.slide_height = SLIDE_H
    blank = presentation.slide_layouts[6]
    plans = _plan_slides(doc)
    has_body = any(blocks for _, blocks in plans)
    if has_body and (doc.title or len(plans) > 2):
        _add_cover(presentation, blank, doc.title or plans[0][0] or "演示文稿", doc.author)
    made = 0
    for title, blocks in plans:
        if not blocks:
            continue
        _add_content_slide(presentation, blank, title, blocks, opts)
        made += 1
    if made == 0:
        title, blocks = plans[0]
        _add_content_slide(
            presentation, blank, title, blocks or [Block.paragraph(title)], opts
        )
    presentation.save(str(path))


def _set_run_font(run, size: float, bold: bool = False, color: RGBColor = TEXT) -> None:
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    run.font.name = LATIN_FONT
    try:
        rPr = run._r.get_or_add_rPr()
        rPr.append(parse_xml(f'<a:ea {nsdecls("a")} typeface="{EA_FONT}"/>'))
    except Exception:
        pass


def _bullet(paragraph, char: str = "•") -> None:
    try:
        pPr = paragraph._p.get_or_add_pPr()
        pPr.append(parse_xml(f'<a:buFont {nsdecls("a")} typeface="Arial"/>'))
        pPr.append(parse_xml(f'<a:buChar {nsdecls("a")} char="{char}"/>'))
    except Exception:
        pass


def _add_cover(presentation, layout, title: str, subtitle: str) -> None:
    slide = presentation.slides.add_slide(layout)
    _accent_bar(slide, Inches(0.9), Inches(2.55), Inches(1.4), Inches(0.12))
    box = slide.shapes.add_textbox(Inches(0.9), Inches(2.8), Inches(11.5), Inches(1.6))
    frame = box.text_frame
    frame.word_wrap = True
    para = frame.paragraphs[0]
    run = para.add_run()
    run.text = title
    _set_run_font(run, 40, bold=True)
    if subtitle:
        sub = slide.shapes.add_textbox(Inches(0.95), Inches(4.4), Inches(11.0), Inches(0.9))
        sub_frame = sub.text_frame
        sub_frame.word_wrap = True
        sub_para = sub_frame.paragraphs[0]
        sub_run = sub_para.add_run()
        sub_run.text = subtitle
        _set_run_font(sub_run, 18, color=MUTED)


def _add_content_slide(presentation, layout, title: str, blocks: Sequence[Block], opts: Options) -> None:
    slide = presentation.slides.add_slide(layout)
    _accent_bar(slide, Inches(0.8), Inches(0.62), Inches(0.9), Inches(0.1))
    title_box = slide.shapes.add_textbox(Inches(0.8), Inches(0.78), Inches(11.7), Inches(0.95))
    frame = title_box.text_frame
    frame.word_wrap = True
    para = frame.paragraphs[0]
    run = para.add_run()
    run.text = title
    _set_run_font(run, 30, bold=True)

    body_blocks = [b for b in blocks if b.kind in ("paragraph", "list_item", "heading", "code", "quote", "rule")]
    table_blocks = [b for b in blocks if b.kind == "table"]
    image_blocks = [b for b in blocks if b.kind == "image"]

    top = 1.95
    if body_blocks:
        height = 4.9 if not (table_blocks or image_blocks) else 2.9
        box = slide.shapes.add_textbox(Inches(0.85), Inches(top), Inches(11.6), Inches(height))
        text_frame = box.text_frame
        text_frame.word_wrap = True
        text_frame.vertical_anchor = MSO_ANCHOR.TOP
        first = True
        for block in body_blocks:
            paragraph = text_frame.paragraphs[0] if first else text_frame.add_paragraph()
            first = False
            level = 0
            if block.kind == "list_item":
                level = min(4, block.level + 1)
                _bullet(paragraph)
            elif block.kind == "heading":
                level = min(4, block.level)
            paragraph.level = level
            paragraph.space_after = Pt(8 if block.kind != "list_item" else 5)
            if block.kind == "code":
                for index, line in enumerate(block.text.split("\n")):
                    if index:
                        paragraph = text_frame.add_paragraph()
                        paragraph.level = 1
                    r = paragraph.add_run()
                    r.text = line or " "
                    _set_run_font(r, 13, color=RGBColor(0x24, 0x29, 0x2F))
                    r.font.name = "Consolas"
                continue
            if block.kind == "quote":
                paragraph.level = 1
                r = paragraph.add_run()
                r.text = block.text
                _set_run_font(r, 15, color=MUTED)
                continue
            if block.kind == "rule":
                continue
            for run_src in block.runs or [Run(block.text)]:
                r = paragraph.add_run()
                r.text = run_src.text
                bold = run_src.bold or block.kind == "heading"
                _set_run_font(r, 17 if level == 0 else 15.5, bold=bold)
                r.font.italic = bool(run_src.italic)
                if run_src.code:
                    r.font.name = "Consolas"
        top += height + 0.15

    if table_blocks:
        block = table_blocks[0]
        matrix = block.table_matrix()
        if matrix:
            cols = max(len(row) for row in matrix)
            rows = len(matrix)
            height = Inches(min(3.3, 0.4 * rows + 0.2))
            shape = slide.shapes.add_table(rows, cols, Inches(0.85), Inches(top), Inches(11.6), height)
            table = shape.table
            for r, row in enumerate(matrix):
                for c in range(cols):
                    cell = table.cell(r, c)
                    cell.text = row[c] if c < len(row) else ""
                    for paragraph in cell.text_frame.paragraphs:
                        for run in paragraph.runs:
                            _set_run_font(run, 12, bold=(r == 0))
            top += 0.4 * rows + 0.4

    if image_blocks:
        for block in image_blocks[:2]:
            source = _image_source(block.src)
            if source is None:
                continue
            try:
                slide.shapes.add_picture(
                    source, Inches(1.2), Inches(top), width=Inches(9.5)
                )
            except Exception:
                continue
            break


def _accent_bar(slide, left, top, width, height) -> None:
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, left, top, width, height)
    shape.fill.solid()
    shape.fill.fore_color.rgb = ACCENT
    shape.line.fill.background()
    shape.shadow.inherit = False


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


def register() -> None:
    from .base import reader, writer

    reader("pptx", read_pptx, label="读取 PowerPoint")
    writer("pptx", write_pptx, label="生成 PowerPoint")
