"""统一的文档中间模型。

任何文档类格式（txt / md / html / docx / pdf / pptx / epub ...）都先读成
:class:`Doc`，再由 :class:`Doc` 写成目标格式。这样 N 种输入 × M 种输出只需要
N 个读取器和 M 个写入器，而不是 N×M 个转换器。

表格类格式则共用 :class:`Dataset`（可包含多个工作表）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence


# --------------------------------------------------------------------------
# 行内样式
# --------------------------------------------------------------------------
@dataclass
class Run:
    """一段带样式的行内文本。"""

    text: str = ""
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    code: bool = False
    link: str = ""
    color: str = ""
    size: float = 0.0

    def styled(self) -> bool:
        return bool(
            self.bold
            or self.italic
            or self.underline
            or self.strike
            or self.code
            or self.link
            or self.color
            or self.size
        )

    def copy_with(self, **changes: Any) -> "Run":
        data = dict(
            text=self.text,
            bold=self.bold,
            italic=self.italic,
            underline=self.underline,
            strike=self.strike,
            code=self.code,
            link=self.link,
            color=self.color,
            size=self.size,
        )
        data.update(changes)
        return Run(**data)


def runs_from_text(text: str) -> list[Run]:
    """把纯文本包成行内片段；``\\n`` 会被保留，由渲染器决定如何处理。"""
    return [Run(text)] if text else []


def runs_text(runs: Iterable[Run]) -> str:
    return "".join(r.text for r in runs)


def merge_runs(runs: Iterable[Run]) -> list[Run]:
    """合并样式完全相同的相邻片段，让输出更干净。"""
    merged: list[Run] = []
    for run in runs:
        if not run.text:
            continue
        if merged and _same_style(merged[-1], run):
            merged[-1].text += run.text
        else:
            merged.append(run.copy_with())
    return merged


def _same_style(a: Run, b: Run) -> bool:
    return (
        a.bold == b.bold
        and a.italic == b.italic
        and a.underline == b.underline
        and a.strike == b.strike
        and a.code == b.code
        and a.link == b.link
        and a.color == b.color
        and a.size == b.size
    )


# --------------------------------------------------------------------------
# 块
# --------------------------------------------------------------------------
#: 支持的块类型
BLOCK_KINDS = (
    "heading",     # 标题，level=1..6
    "paragraph",   # 普通段落
    "list_item",   # 列表项，level 为缩进层级
    "code",        # 代码 / 预格式文本
    "quote",       # 引用
    "rule",        # 分隔线
    "table",       # 表格
    "image",       # 图片
    "page_break",  # 分页
)


@dataclass
class Block:
    """文档中的一个块级元素。"""

    kind: str = "paragraph"
    runs: list[Run] = field(default_factory=list)
    level: int = 0
    ordered: bool = False
    number: int = 0
    lang: str = ""
    # 表格专用：rows[行][列] = list[Run]
    rows: list[list[list[Run]]] = field(default_factory=list)
    header_rows: int = 1
    # 图片专用
    src: str = ""
    alt: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    # -- 便捷访问 ---------------------------------------------------------
    @property
    def text(self) -> str:
        return runs_text(self.runs)

    @text.setter
    def text(self, value: str) -> None:
        self.runs = runs_from_text(value)

    def set_text(self, value: str) -> "Block":
        self.text = value
        return self

    def cell(self, row: int, col: int) -> str:
        try:
            return runs_text(self.rows[row][col])
        except IndexError:
            return ""

    @property
    def n_rows(self) -> int:
        return len(self.rows)

    @property
    def n_cols(self) -> int:
        return max((len(r) for r in self.rows), default=0)

    def table_matrix(self) -> list[list[str]]:
        """把表格块拍平成字符串二维表。"""
        matrix: list[list[str]] = []
        for row in self.rows:
            matrix.append([runs_text(cell) for cell in row])
        return matrix

    # -- 构造函数 ---------------------------------------------------------
    @staticmethod
    def heading(text: str | Sequence[Run], level: int = 1) -> "Block":
        return Block("heading", _to_runs(text), level=max(1, min(6, level)))

    @staticmethod
    def paragraph(text: str | Sequence[Run]) -> "Block":
        return Block("paragraph", _to_runs(text))

    @staticmethod
    def list_item(
        text: str | Sequence[Run],
        ordered: bool = False,
        level: int = 0,
        number: int = 0,
    ) -> "Block":
        return Block(
            "list_item",
            _to_runs(text),
            level=max(0, level),
            ordered=ordered,
            number=number,
        )

    @staticmethod
    def code(text: str, lang: str = "") -> "Block":
        return Block("code", [Run(text)], lang=lang)

    @staticmethod
    def quote(text: str | Sequence[Run]) -> "Block":
        return Block("quote", _to_runs(text))

    @staticmethod
    def rule() -> "Block":
        return Block("rule")

    @staticmethod
    def page_break() -> "Block":
        return Block("page_break")

    @staticmethod
    def image(src: str, alt: str = "") -> "Block":
        return Block("image", [Run(alt)], src=src, alt=alt)

    @staticmethod
    def table(
        rows: Sequence[Sequence[Any]],
        header: bool = True,
        header_rows: int = 1,
    ) -> "Block":
        """``rows`` 里每个格子可以是字符串，也可以是 ``list[Run]``。"""
        block = Block("table", header_rows=header_rows if header else 0)
        for row in rows:
            cells: list[list[Run]] = []
            for cell in row:
                if isinstance(cell, str):
                    cells.append(runs_from_text(cell))
                elif isinstance(cell, Run):
                    cells.append([cell])
                else:
                    cells.append(_to_runs(cell))
            block.rows.append(cells)
        return block


def _to_runs(value: str | Sequence[Run] | None) -> list[Run]:
    if value is None:
        return []
    if isinstance(value, str):
        return runs_from_text(value)
    if isinstance(value, Run):
        return [value]
    return list(value)


# --------------------------------------------------------------------------
# 文档
# --------------------------------------------------------------------------
@dataclass
class Doc:
    """一篇文档：块列表 + 元信息。"""

    blocks: list[Block] = field(default_factory=list)
    title: str = ""
    author: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    # -- 构建 -------------------------------------------------------------
    def add(self, block: Block) -> Block:
        self.blocks.append(block)
        return block

    def add_paragraph(self, text: str = "") -> Block:
        return self.add(Block.paragraph(text))

    def add_heading(self, text: str, level: int = 1) -> Block:
        return self.add(Block.heading(text, level))

    # -- 查询 -------------------------------------------------------------
    def __len__(self) -> int:
        return len(self.blocks)

    def __iter__(self):
        return iter(self.blocks)

    @property
    def is_empty(self) -> bool:
        return not any(b.kind != "rule" and (b.text or b.rows or b.src) for b in self.blocks)

    def tables(self) -> list[Block]:
        return [b for b in self.blocks if b.kind == "table"]

    def images(self) -> list[Block]:
        return [b for b in self.blocks if b.kind == "image"]

    def plain_text(self, bullets: bool = True) -> str:
        """渲染成纯文本，用于 txt 输出或日志展示。"""
        out: list[str] = []
        if self.title:
            out.append(self.title)
            out.append("")
        for block in self.blocks:
            if block.kind == "heading":
                out.append(block.text)
                out.append("")
            elif block.kind == "paragraph":
                out.append(block.text)
                out.append("")
            elif block.kind == "list_item":
                indent = "  " * block.level
                if bullets:
                    marker = f"{block.number}. " if block.ordered else "- "
                    out.append(f"{indent}{marker}{block.text}")
                else:
                    out.append(f"{indent}{block.text}")
            elif block.kind == "code":
                out.extend(block.text.splitlines() or [""])
                out.append("")
            elif block.kind == "quote":
                out.extend(f"> {line}" for line in block.text.splitlines() or [""])
                out.append("")
            elif block.kind == "rule":
                out.append("-" * 40)
                out.append("")
            elif block.kind == "table":
                out.extend(_table_to_text(block))
                out.append("")
            elif block.kind == "image":
                out.append(f"[图片] {block.alt or block.src}".strip())
                out.append("")
            elif block.kind == "page_break":
                out.append("\f")
        text = "\n".join(out)
        while "\n\n\n" in text:
            text = text.replace("\n\n\n", "\n\n")
        return text.strip() + "\n" if text.strip() else ""


def _table_to_text(block: Block) -> list[str]:
    matrix = block.table_matrix()
    if not matrix:
        return []
    widths = [0] * max(len(r) for r in matrix)
    for row in matrix:
        for i, cell in enumerate(row):
            for line in cell.splitlines() or [""]:
                widths[i] = max(widths[i], _display_width(line))
    lines = []
    for row in matrix:
        cells = []
        for i, cell in enumerate(row):
            pad = widths[i] - _display_width(cell)
            cells.append(cell + " " * pad)
        lines.append(" | ".join(cells).rstrip())
    return lines


def _display_width(text: str) -> int:
    """中文按两个字符宽度计算，方便对齐表格。"""
    width = 0
    for ch in text:
        width += 2 if ord(ch) > 0x2E80 else 1
    return width


# --------------------------------------------------------------------------
# 表格数据
# --------------------------------------------------------------------------
@dataclass
class TableData:
    """一张二维表，首行视为表头。"""

    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    name: str = "Sheet1"

    def __len__(self) -> int:
        return len(self.rows)

    def to_block(self, header: bool = True) -> Block:
        data = [list(self.columns)] + [[_cell_str(v) for v in row] for row in self.rows]
        return Block.table(data, header=header, header_rows=1 if header else 0)

    @staticmethod
    def from_block(block: Block, name: str = "Sheet1") -> "TableData":
        matrix = block.table_matrix()
        if not matrix:
            return TableData([], [], name)
        columns = matrix[0]
        return TableData(columns=columns, rows=matrix[1:], name=name)


@dataclass
class Dataset:
    """一组表格（Excel 的多个工作表）。"""

    tables: list[TableData] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.tables)

    def __iter__(self):
        return iter(self.tables)

    def __bool__(self) -> bool:
        return bool(self.tables)

    def to_doc(self, title: str = "") -> Doc:
        doc = Doc(title=title)
        for i, table in enumerate(self.tables):
            if len(self.tables) > 1:
                doc.add(Block.heading(f"工作表：{table.name}", 2))
            doc.add(table.to_block())
        return doc

    @staticmethod
    def from_doc(doc: Doc) -> "Dataset":
        tables = doc.tables()
        if not tables:
            return Dataset([])
        out = []
        for i, block in enumerate(tables):
            out.append(TableData.from_block(block, name=f"Sheet{i + 1}"))
        return Dataset(out)


def _cell_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return str(value)
