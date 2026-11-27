"""Markdown 的解析（Markdown -> Doc）与渲染（Doc -> Markdown）。

支持：ATX 标题、Setext 标题、段落、有序/无序列表（可嵌套）、围栏代码块、
引用、分割线、GFM 表格、行内的粗体/斜体/删除线/行内代码/链接/图片。
"""

from __future__ import annotations

import re
from typing import Sequence

from ..model import Block, Doc, Run, merge_runs

_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*([\w+#.-]*)")
_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*$")
_HR = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_UL = re.compile(r"^( *)([-*+])[ \t]+(.*)$")
_OL = re.compile(r"^( *)(\d{1,9})[.)][ \t]+(.*)$")
_QUOTE = re.compile(r"^ {0,3}>[ \t]?(.*)$")
_SETEXT = re.compile(r"^ {0,3}(=+|-{2,})[ \t]*$")
_TABLE_SEP = re.compile(r"^[ \t]*\|?[ \t]*:?-{2,}:?[ \t]*(\|[ \t]*:?-{2,}:?[ \t]*)*\|?[ \t]*$")


# --------------------------------------------------------------------------
# 行内解析
# --------------------------------------------------------------------------
_INLINE = re.compile(
    r"""
      (?P<esc>\\[\\`*_{}\[\]()#+\-.!>~|])
    | (?P<code>`+)(?P<code_text>.+?)(?P=code)
    | (?P<img>!\[(?P<img_alt>[^\]]*)\]\([ \t]*(?P<img_url>[^)\s]+)(?:[ \t]+\"[^\"]*\")?[ \t]*\))
    | (?P<link>\[(?P<link_text>[^\]]*)\]\([ \t]*(?P<link_url>[^)\s]+)(?:[ \t]+\"[^\"]*\")?[ \t]*\))
    | (?P<auto><(?P<auto_url>[a-zA-Z][a-zA-Z0-9+.\-]*:[^>\s]+)>)
    | (?P<strong>\*\*(?P<strong_text>.+?)\*\*)
    | (?P<strong2>__(?P<strong2_text>.+?)__)
    | (?P<em>\*(?P<em_text>[^*\n]+?)\*)
    | (?P<em2>(?<![\w])_(?P<em2_text>[^_\n]+?)_(?![\w]))
    | (?P<strike>~~(?P<strike_text>.+?)~~)
    """,
    re.VERBOSE | re.DOTALL,
)


def parse_inline(text: str, base: Run | None = None) -> list[Run]:
    """把一段 Markdown 行内文本拆成带样式的 Run 列表。"""
    template = base or Run()
    runs: list[Run] = []
    pos = 0
    for m in _INLINE.finditer(text):
        if m.start() > pos:
            runs.append(template.copy_with(text=text[pos:m.start()]))
        pos = m.end()
        if m.group("esc"):
            runs.append(template.copy_with(text=m.group("esc")[1:]))
        elif m.group("code"):
            runs.append(template.copy_with(text=m.group("code_text"), code=True))
        elif m.group("img"):
            alt = m.group("img_alt") or m.group("img_url")
            runs.append(template.copy_with(text=alt, italic=True))
        elif m.group("link"):
            inner = parse_inline(m.group("link_text"), template.copy_with(link=m.group("link_url")))
            for r in inner:
                r.link = m.group("link_url")
            runs.extend(inner)
        elif m.group("auto"):
            url = m.group("auto_url")
            runs.append(template.copy_with(text=url, link=url))
        elif m.group("strong"):
            runs.extend(parse_inline(m.group("strong_text"), template.copy_with(bold=True)))
        elif m.group("strong2"):
            runs.extend(parse_inline(m.group("strong2_text"), template.copy_with(bold=True)))
        elif m.group("em"):
            runs.extend(parse_inline(m.group("em_text"), template.copy_with(italic=True)))
        elif m.group("em2"):
            runs.extend(parse_inline(m.group("em2_text"), template.copy_with(italic=True)))
        elif m.group("strike"):
            runs.extend(parse_inline(m.group("strike_text"), template.copy_with(strike=True)))
    if pos < len(text):
        runs.append(template.copy_with(text=text[pos:]))
    return _normalize_runs(runs)


def _normalize_runs(runs: Sequence[Run]) -> list[Run]:
    cleaned = [r for r in runs if r.text]
    for r in cleaned:
        r.text = r.text.replace("<br>", "\n")
    return merge_runs(cleaned)


# --------------------------------------------------------------------------
# 块级解析
# --------------------------------------------------------------------------
def parse_markdown(text: str) -> Doc:
    """解析 Markdown 文本。"""
    doc = Doc()
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    total = len(lines)
    while i < total:
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue

        # 围栏代码块
        fence = _FENCE.match(line)
        if fence:
            marker = fence.group(1)
            lang = fence.group(2) or ""
            body: list[str] = []
            i += 1
            while i < total:
                if lines[i].strip().startswith(marker[0] * len(marker)):
                    i += 1
                    break
                body.append(lines[i])
                i += 1
            doc.add(Block.code("\n".join(body), lang=lang))
            continue

        # 标题
        heading = _HEADING.match(line)
        if heading:
            doc.add(Block.heading(_strip_inline(heading.group(2)), len(heading.group(1))))
            i += 1
            continue

        # Setext 标题（下一行是 === 或 ---）
        if i + 1 < total and stripped and _SETEXT.match(lines[i + 1]) and not _HR.match(line):
            underline = lines[i + 1].strip()
            level = 1 if underline.startswith("=") else 2
            doc.add(Block.heading(_strip_inline(stripped), level))
            i += 2
            continue

        # 分割线
        if _HR.match(line):
            doc.add(Block.rule())
            i += 1
            continue

        # 引用
        if _QUOTE.match(line):
            quoted: list[str] = []
            while i < total and (_QUOTE.match(lines[i]) or (quoted and lines[i].strip())):
                m = _QUOTE.match(lines[i])
                quoted.append(m.group(1) if m else lines[i])
                i += 1
                if i < total and not lines[i].strip():
                    break
            body = "\n".join(quoted).strip("\n")
            block = Block("quote")
            block.runs = parse_inline(body) if "\n" not in body else [Run(body)]
            doc.add(block)
            continue

        # 表格（当前行有 | 且下一行是分隔行）
        if "|" in line and i + 1 < total and _TABLE_SEP.match(lines[i + 1]) and "-" in lines[i + 1]:
            header = _split_row(line)
            i += 2
            rows: list[list[str]] = [header]
            while i < total and "|" in lines[i] and lines[i].strip():
                rows.append(_split_row(lines[i]))
                i += 1
            width = len(header)
            normalized = [r + [""] * (width - len(r)) for r in rows]
            doc.add(Block.table([[_inline_runs(c) for c in row] for row in normalized], header=True))
            continue

        # 列表
        if _UL.match(line) or _OL.match(line):
            i = _parse_list(lines, i, doc)
            continue

        # 普通段落
        para: list[str] = [stripped]
        i += 1
        while i < total:
            nxt = lines[i]
            if not nxt.strip():
                break
            if _looks_like_block_start(lines, i):
                break
            para.append(nxt.strip())
            i += 1
        text_block = " ".join(para)
        text_block = re.sub(r" {2,}$", "  \n", text_block)
        doc.add(_paragraph_block(text_block))
    return doc


def _paragraph_block(text: str) -> Block:
    block = Block("paragraph")
    pieces = text.split("  \n")
    runs: list[Run] = []
    for idx, piece in enumerate(pieces):
        if idx:
            runs.append(Run("\n"))
        runs.extend(parse_inline(piece))
    block.runs = merge_runs(runs)
    return block


def _looks_like_block_start(lines: list[str], i: int) -> bool:
    line = lines[i]
    if _HEADING.match(line) or _FENCE.match(line) or _HR.match(line) or _QUOTE.match(line):
        return True
    if _UL.match(line) or _OL.match(line):
        return True
    if "|" in line and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1]):
        return True
    return False


def _parse_list(lines: list[str], i: int, doc: Doc) -> int:
    """解析连续列表（含缩进嵌套），返回下一行下标。"""
    total = len(lines)
    base_indent = len(_UL.match(lines[i]).group(1)) if _UL.match(lines[i]) else len(_OL.match(lines[i]).group(1))
    counters: dict[int, int] = {}
    while i < total:
        line = lines[i]
        if not line.strip():
            # 空行后如果还是列表项，说明列表继续
            j = i + 1
            while j < total and not lines[j].strip():
                j += 1
            if j < total and (_UL.match(lines[j]) or _OL.match(lines[j])):
                i = j
                continue
            break
        ul = _UL.match(line)
        ol = _OL.match(line)
        if not ul and not ol:
            # 列表项的续行
            if doc.blocks and doc.blocks[-1].kind == "list_item" and line.startswith(" " * (base_indent + 2)):
                doc.blocks[-1].runs = merge_runs(
                    list(doc.blocks[-1].runs) + [Run(" ")] + parse_inline(line.strip())
                )
                i += 1
                continue
            break
        indent = len((ul or ol).group(1))
        level = max(0, round((indent - base_indent) / 2))
        if ul:
            block = Block.list_item(_inline_runs(ul.group(3)), ordered=False, level=level)
        else:
            number = int(ol.group(2))
            counters[level] = counters.get(level, 0) + 1
            for deeper in [k for k in counters if k > level]:
                counters.pop(deeper, None)
            block = Block.list_item(
                _inline_runs(ol.group(3)), ordered=True, level=level, number=number
            )
        doc.add(block)
        i += 1
        # 列表项内的松散内容（缩进段落）
        while i < total and lines[i].strip() and lines[i].startswith(" " * (indent + 2)):
            extra = lines[i].strip()
            if _UL.match(lines[i]) or _OL.match(lines[i]):
                break
            block.runs = merge_runs(list(block.runs) + [Run(" ")] + parse_inline(extra))
            i += 1
    return i


def _split_row(line: str) -> list[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    cells: list[str] = []
    current: list[str] = []
    escaped = False
    for ch in text:
        if escaped:
            current.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == "|":
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
    cells.append("".join(current).strip())
    return cells


def _inline_runs(text: str) -> list[Run]:
    return parse_inline(text.strip())


def _strip_inline(text: str) -> str:
    """标题等位置只保留纯文本。"""
    return "".join(r.text for r in parse_inline(text)).strip()


# --------------------------------------------------------------------------
# 渲染
# --------------------------------------------------------------------------
_ESCAPE_CHARS = "\\`*_{}[]<>#+-.!|~"


def escape_inline(text: str) -> str:
    out = []
    for ch in text:
        if ch in _ESCAPE_CHARS:
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def render_inline(runs: Sequence[Run]) -> str:
    parts: list[str] = []
    for run in runs:
        text = run.text.replace("\n", "  \n")
        if run.code:
            segment = f"`{text}`"
        else:
            segment = escape_inline(text.replace("\n", " "))
            if run.bold:
                segment = f"**{segment}**"
            if run.italic:
                segment = f"*{segment}*"
            if run.strike:
                segment = f"~~{segment}~~"
        if run.link:
            segment = f"[{segment}]({run.link})"
        parts.append(segment)
    return "".join(parts)


def render_markdown(doc: Doc) -> str:
    """把 Doc 渲染成 Markdown 文本。"""
    out: list[str] = []
    if doc.title:
        out.append(f"# {escape_inline(doc.title)}")
        out.append("")
    prev_kind = ""
    for block in doc.blocks:
        kind = block.kind
        if kind in ("heading", "paragraph") and prev_kind in ("paragraph", "list_item", "code", "quote", "table"):
            out.append("")
        if kind == "heading":
            out.append(f"{'#' * max(1, min(6, block.level))} {render_inline(block.runs)}")
            out.append("")
        elif kind == "paragraph":
            out.append(render_inline(block.runs))
            out.append("")
        elif kind == "list_item":
            indent = "  " * block.level
            marker = f"{block.number}. " if block.ordered else "- "
            lines = render_inline(block.runs).split("\n")
            out.append(f"{indent}{marker}{lines[0]}")
            for extra in lines[1:]:
                out.append(f"{indent}{' ' * len(marker)}{extra}")
        elif kind == "code":
            fence = "```"
            if fence in block.text:
                fence = "````"
            out.append(f"{fence}{block.lang}")
            out.append(block.text)
            out.append(fence)
            out.append("")
        elif kind == "quote":
            for line in render_inline(block.runs).split("\n"):
                out.append(f"> {line}")
            out.append("")
        elif kind == "rule":
            out.append("---")
            out.append("")
        elif kind == "table":
            out.extend(_render_table(block))
            out.append("")
        elif kind == "image":
            alt = escape_inline(block.alt or "图片")
            out.append(f"![{alt}]({block.src})")
            out.append("")
        elif kind == "page_break":
            out.append("<!-- pagebreak -->")
            out.append("")
        prev_kind = kind
    text = "\n".join(out)
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    return text.strip() + "\n" if text.strip() else ""


def _render_table(block: Block) -> list[str]:
    matrix = block.table_matrix()
    if not matrix:
        return []
    width = max(len(r) for r in matrix)
    matrix = [r + [""] * (width - len(r)) for r in matrix]
    # 单元格内换行会破坏表格，换成 <br>
    matrix = [[c.replace("|", "\\|").replace("\n", "<br>") for c in row] for row in matrix]
    lines = ["| " + " | ".join(matrix[0]) + " |"]
    lines.append("| " + " | ".join(["---"] * width) + " |")
    for row in matrix[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return lines


# --------------------------------------------------------------------------
# 注册
# --------------------------------------------------------------------------
def _read(path, opts) -> Doc:
    from ..util import read_text

    text, _ = read_text(path, (opts.encoding if opts else "") or "")
    return parse_markdown(text)


def _write(doc: Doc, path, opts) -> None:
    from ..util import write_text

    write_text(path, render_markdown(doc), (opts.encoding if opts else "") or "utf-8")


def register() -> None:
    from .base import reader, writer

    reader("md", _read, label="读取 Markdown")
    writer("md", _write, label="写入 Markdown")
