"""HTML 解析（HTML -> Doc）与生成（Doc -> HTML）。"""

from __future__ import annotations

import base64
import html as html_lib
import os
import re
from pathlib import Path
from typing import Iterable, Sequence

from lxml import etree
from lxml import html as lxml_html

from ..model import Block, Doc, Run, merge_runs

_SKIP_TAGS = {"script", "style", "noscript", "template", "nav", "iframe", "svg", "head"}
_BLOCK_CONTAINERS = {
    "div", "section", "article", "main", "body", "figure", "figcaption",
    "header", "footer", "aside", "dd", "dt", "dl", "form", "fieldset", "center",
}
_HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}


def _local(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower()


# --------------------------------------------------------------------------
# 解析
# --------------------------------------------------------------------------
def parse_html(source: str, base_dir: str = "", is_fragment: bool = False) -> Doc:
    """解析 HTML 文本。"""
    parser = lxml_html.HTMLParser(remove_comments=True, encoding="utf-8")
    data = source.encode("utf-8", errors="replace")
    try:
        root = lxml_html.document_fromstring(data, parser=parser)
    except (etree.ParserError, ValueError):
        root = lxml_html.fragment_fromstring(data, create_parent="div") if data.strip() else None
    doc = Doc()
    if root is None:
        return doc
    title_node = root.find(".//title")
    if title_node is not None and title_node.text:
        doc.title = title_node.text.strip()
    body = root.find(".//body")
    node = body if body is not None else root
    _walk_block(node, doc, base=Path(base_dir) if base_dir else None, level=0)
    return doc


def _walk_block(node, doc: Doc, base: Path | None, level: int = 0) -> None:
    # 元素自身的文本若直接挂在容器上，也当成段落
    if node.text and node.text.strip() and _local(node.tag) in _BLOCK_CONTAINERS:
        doc.add(Block.paragraph(node.text.strip()))
    for child in node:
        tag = _local(child.tag)
        if not tag or tag in _SKIP_TAGS:
            continue
        if tag in _HEADINGS:
            runs = _inline(child)
            if runs:
                doc.add(Block.heading(runs, _HEADINGS[tag]))
        elif tag == "p":
            _emit_paragraph(child, doc, base)
        elif tag in ("ul", "ol"):
            _walk_list(child, doc, base, level, ordered=(tag == "ol"))
        elif tag in ("pre",):
            text = "".join(child.itertext())
            lang = ""
            code_child = child.find(".//code")
            if code_child is not None:
                for cls in (code_child.get("class") or "").split():
                    if cls.startswith(("language-", "lang-")):
                        lang = cls.split("-", 1)[1]
            doc.add(Block.code(text.strip("\n"), lang=lang))
        elif tag == "blockquote":
            runs = _inline(child)
            text = "".join(r.text for r in runs).strip()
            if text:
                doc.add(Block.quote(text))
        elif tag == "table":
            block = _parse_table(child)
            if block is not None:
                doc.add(block)
        elif tag == "hr":
            doc.add(Block.rule())
        elif tag == "img":
            doc.add(_image_block(child, base))
        elif tag == "br":
            continue
        elif tag in _BLOCK_CONTAINERS:
            _walk_block(child, doc, base, level)
        elif tag == "li":
            _emit_li(child, doc, base, level, ordered=False)
        else:
            # 其它行内元素直接被容器包着，合并成一段
            runs = _inline(child)
            if runs and "".join(r.text for r in runs).strip():
                doc.add(Block.paragraph(runs))
        if child.tail and child.tail.strip():
            doc.add(Block.paragraph(child.tail.strip()))


def _emit_paragraph(node, doc: Doc, base: Path | None) -> None:
    images = [c for c in node if _local(c.tag) == "img"]
    text_runs = _inline(node)
    has_text = bool("".join(r.text for r in text_runs).strip())
    if images and not has_text:
        for img in images:
            doc.add(_image_block(img, base))
        return
    if has_text:
        doc.add(Block.paragraph(text_runs))


def _walk_list(node, doc: Doc, base: Path | None, level: int, ordered: bool) -> None:
    for child in node:
        if _local(child.tag) != "li":
            continue
        _emit_li(child, doc, base, level, ordered)


def _emit_li(node, doc: Doc, base: Path | None, level: int, ordered: bool) -> None:
    inline_source = etree.Element("div")
    nested: list = []
    for child in node:
        tag = _local(child.tag)
        if tag in ("ul", "ol"):
            nested.append(child)
        else:
            inline_source.append(child)
            if child.tail:
                inline_source[-1].tail = child.tail
    inline_source.text = node.text
    runs = _inline(inline_source)
    text = "".join(r.text for r in runs).strip()
    if text:
        doc.add(Block.list_item(runs, ordered=ordered, level=level))
    for sub in nested:
        _walk_list(sub, doc, base, level + 1, ordered=(_local(sub.tag) == "ol"))


def _image_block(node, base: Path | None) -> Block:
    src = node.get("src") or ""
    alt = (node.get("alt") or "").strip()
    if src.startswith("data:"):
        return Block("image", [Run(alt)], src=src, alt=alt)
    if base is not None and src and not re.match(r"^[a-zA-Z]+://", src):
        candidate = (base / src).resolve()
        if candidate.exists():
            src = str(candidate)
    return Block("image", [Run(alt)], src=src, alt=alt)


def _parse_table(node) -> Block | None:
    rows: list[list[list[Run]]] = []
    header_rows = 0
    for tr in node.iter():
        if _local(tr.tag) != "tr":
            continue
        cells: list[list[Run]] = []
        is_header = True
        for cell in tr:
            tag = _local(cell.tag)
            if tag not in ("td", "th"):
                continue
            if tag == "td":
                is_header = False
            cells.append(_inline(cell))
        if cells:
            rows.append(cells)
            if is_header and header_rows == len(rows) - 1:
                header_rows += 1
    if not rows:
        return None
    width = max(len(r) for r in rows)
    for row in rows:
        while len(row) < width:
            row.append([])
    return Block("table", rows=rows, header_rows=header_rows or 1)


def _inline(node, base: Run | None = None) -> list[Run]:
    """收集节点下的行内样式片段。"""
    style = base.copy_with() if base else Run()
    runs: list[Run] = []

    def walk(element, current: Run) -> None:
        if element.text:
            runs.append(current.copy_with(text=element.text))
        for child in element:
            tag = _local(child.tag)
            if tag in _SKIP_TAGS:
                if child.tail:
                    runs.append(current.copy_with(text=child.tail))
                continue
            nxt = current.copy_with()
            if tag in ("strong", "b"):
                nxt.bold = True
            elif tag in ("em", "i", "cite"):
                nxt.italic = True
            elif tag in ("u", "ins"):
                nxt.underline = True
            elif tag in ("del", "s", "strike"):
                nxt.strike = True
            elif tag in ("code", "kbd", "samp", "tt"):
                nxt.code = True
            elif tag == "a":
                href = (child.get("href") or "").strip()
                if href and not href.lower().startswith("javascript:"):
                    nxt.link = href
            elif tag == "br":
                runs.append(Run("\n"))
                if child.tail:
                    runs.append(current.copy_with(text=child.tail))
                continue
            elif tag == "img":
                alt = (child.get("alt") or "").strip()
                runs.append(nxt.copy_with(text=f"[图片:{alt}]" if alt else "[图片]"))
                if child.tail:
                    runs.append(current.copy_with(text=child.tail))
                continue
            walk(child, nxt)
            if child.tail:
                runs.append(current.copy_with(text=child.tail))

    walk(node, style)
    return _collapse_ws(merge_runs(runs))


def _collapse_ws(runs: list[Run]) -> list[Run]:
    out: list[Run] = []
    prev_space = True
    for run in runs:
        if run.code:
            out.append(run)
            prev_space = False
            continue
        text = re.sub(r"[ \t\r\f\v]+", " ", run.text)
        text = text.replace("\n ", "\n")
        if prev_space:
            text = text.lstrip(" ")
        if text:
            out.append(run.copy_with(text=text))
            prev_space = text.endswith((" ", "\n"))
    while out and not out[-1].text.strip():
        out.pop()
    return merge_runs(out)


# --------------------------------------------------------------------------
# 生成
# --------------------------------------------------------------------------
_CSS = """
:root { color-scheme: light dark; }
* { box-sizing: border-box; }
body {
  margin: 0; padding: 48px 24px 96px;
  font-family: -apple-system, "Segoe UI", "Microsoft YaHei", "PingFang SC", Roboto, Arial, sans-serif;
  font-size: 16px; line-height: 1.75; color: #1f2328; background: #ffffff;
}
article.doc { max-width: 820px; margin: 0 auto; }
h1, h2, h3, h4, h5, h6 { line-height: 1.3; margin: 1.6em 0 .6em; font-weight: 600; }
h1 { font-size: 2em; margin-top: 0; padding-bottom: .3em; border-bottom: 1px solid #d8dee4; }
h2 { font-size: 1.55em; padding-bottom: .25em; border-bottom: 1px solid #eaecf0; }
h3 { font-size: 1.3em; } h4 { font-size: 1.12em; } h5 { font-size: 1em; } h6 { font-size: .92em; color: #57606a; }
p { margin: .8em 0; }
a { color: #0969da; text-decoration: none; }
a:hover { text-decoration: underline; }
code { font-family: "Cascadia Code", Consolas, "Courier New", monospace; font-size: .9em;
       background: #f2f4f6; padding: .15em .4em; border-radius: 4px; }
pre { background: #f6f8fa; border: 1px solid #eaecf0; border-radius: 8px; padding: 14px 16px; overflow-x: auto; }
pre code { background: none; padding: 0; font-size: .88em; }
blockquote { margin: 1em 0; padding: .2em 1em; color: #57606a; border-left: 4px solid #d0d7de; background: #fafbfc; }
ul, ol { padding-left: 1.8em; margin: .8em 0; }
li { margin: .3em 0; }
hr { border: 0; border-top: 1px solid #d8dee4; margin: 2em 0; }
table { border-collapse: collapse; width: 100%; margin: 1em 0; font-size: .95em; }
th, td { border: 1px solid #d0d7de; padding: 8px 12px; text-align: left; vertical-align: top; }
th { background: #f6f8fa; font-weight: 600; }
tr:nth-child(even) td { background: #fcfcfd; }
figure { margin: 1em 0; }
img { max-width: 100%; height: auto; }
figcaption { color: #57606a; font-size: .9em; text-align: center; margin-top: .4em; }
.pagebreak { page-break-after: always; }
@media print { body { padding: 0; } a { color: inherit; } }
"""


def esc(text: str) -> str:
    return html_lib.escape(text, quote=False)


def esc_attr(text: str) -> str:
    return html_lib.escape(text, quote=True)


def render_inline(runs: Sequence[Run]) -> str:
    parts: list[str] = []
    for run in runs:
        text = esc(run.text).replace("\n", "<br>")
        if not text:
            continue
        if run.code:
            text = f"<code>{text}</code>"
        if run.bold:
            text = f"<strong>{text}</strong>"
        if run.italic:
            text = f"<em>{text}</em>"
        if run.underline:
            text = f"<u>{text}</u>"
        if run.strike:
            text = f"<del>{text}</del>"
        if run.link:
            text = f'<a href="{esc_attr(run.link)}">{text}</a>'
        parts.append(text)
    return "".join(parts)


def render_html(doc: Doc, *, standalone: bool = True, title: str = "") -> str:
    """把 Doc 渲染成 HTML。"""
    body: list[str] = []
    blocks = doc.blocks
    i = 0
    while i < len(blocks):
        block = blocks[i]
        kind = block.kind
        if kind == "list_item":
            # 把连续的同类列表项合并成一个 <ul> / <ol>
            ordered = block.ordered
            tag = "ol" if ordered else "ul"
            body.append(f"<{tag}>")
            while i < len(blocks) and blocks[i].kind == "list_item" and blocks[i].ordered == ordered:
                item = blocks[i]
                indent = f' style="margin-left:{item.level * 1.6:.1f}em"' if item.level else ""
                body.append(f"<li{indent}>{render_inline(item.runs)}</li>")
                i += 1
            body.append(f"</{tag}>")
            continue
        if kind == "heading":
            level = max(1, min(6, block.level))
            body.append(f"<h{level}>{render_inline(block.runs)}</h{level}>")
        elif kind == "paragraph":
            body.append(f"<p>{render_inline(block.runs)}</p>")
        elif kind == "code":
            cls = f' class="language-{esc_attr(block.lang)}"' if block.lang else ""
            body.append(f"<pre><code{cls}>{_code_html(block)}</code></pre>")
        elif kind == "quote":
            inner = "".join(f"<p>{esc(line)}</p>" for line in block.text.split("\n") if line)
            body.append(f"<blockquote>{inner}</blockquote>")
        elif kind == "rule":
            body.append("<hr>")
        elif kind == "table":
            body.append(_render_table(block))
        elif kind == "image":
            src = block.src
            if src and not src.startswith("data:") and not re.match(r"^[a-zA-Z]+://", src):
                try:
                    p = Path(src)
                    if p.exists() and p.stat().st_size < 8 * 1024 * 1024:
                        mime = _mime_of(p.suffix.lower())
                        src = f"data:{mime};base64,{base64.b64encode(p.read_bytes()).decode()}"
                except OSError:
                    pass
            caption = f"<figcaption>{esc(block.alt)}</figcaption>" if block.alt else ""
            body.append(f'<figure><img src="{esc_attr(src)}" alt="{esc_attr(block.alt)}">{caption}</figure>')
        elif kind == "page_break":
            body.append('<div class="pagebreak"></div>')
        i += 1
    article = "\n".join(body)
    if not standalone:
        return article
    page_title = title or doc.title or "文档"
    head = (
        "<!DOCTYPE html>\n<html lang=\"zh-CN\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<title>{esc(page_title)}</title>\n"
        f"<style>{_CSS}</style>\n</head>\n<body>\n"
    )
    return head + f'<article class="doc">\n{article}\n</article>\n</body>\n</html>\n'


def _code_html(block: Block) -> str:
    """代码块渲染：带颜色的片段输出成 <span>，实现语法高亮。"""
    if not any(run.color for run in block.runs):
        return esc(block.text)
    parts: list[str] = []
    for run in block.runs:
        text = esc(run.text)
        if not text:
            continue
        if run.color:
            parts.append(f'<span style="color:{run.color}">{text}</span>')
        else:
            parts.append(text)
    return "".join(parts)


def _render_table(block: Block) -> str:
    matrix = block.table_matrix()
    if not matrix:
        return ""
    header_rows = max(0, min(block.header_rows, len(matrix)))
    parts = ["<table>"]
    if header_rows:
        parts.append("<thead>")
        for row in block.rows[:header_rows]:
            cells = "".join(f"<th>{render_inline(c)}</th>" for c in row)
            parts.append(f"<tr>{cells}</tr>")
        parts.append("</thead>")
    body_rows = block.rows[header_rows:]
    if body_rows:
        parts.append("<tbody>")
        for row in body_rows:
            cells = "".join(f"<td>{render_inline(c)}</td>" for c in row)
            parts.append(f"<tr>{cells}</tr>")
        parts.append("</tbody>")
    parts.append("</table>")
    return "\n".join(parts)


def _mime_of(suffix: str) -> str:
    return {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
        ".svg": "image/svg+xml",
    }.get(suffix, "application/octet-stream")


# --------------------------------------------------------------------------
# 注册
# --------------------------------------------------------------------------
def _read(path, opts) -> Doc:
    from ..util import read_text

    text, _ = read_text(path, (opts.encoding if opts else "") or "")
    return parse_html(text, base_dir=str(Path(path).parent))


def _write(doc: Doc, path, opts) -> None:
    from ..util import write_text

    write_text(path, render_html(doc), (opts.encoding if opts else "") or "utf-8")


def register() -> None:
    from .base import reader, writer

    reader("html", _read, label="读取 HTML")
    writer("html", _write, label="写入 HTML")
