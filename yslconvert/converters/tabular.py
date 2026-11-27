"""表格类格式：CSV / TSV / XLSX。

统一读成 :class:`yslconvert.model.Dataset`（可含多个工作表），再写出。
HTML 表格、Markdown 表格等则通过 ``@dataset <-> @doc`` 桥自动获得。
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import re
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..model import Dataset, TableData
from ..registry import Options
from ..util import display_width, read_text, write_text

_SNIFF_CANDIDATES = (",", ";", "\t", "|")


# --------------------------------------------------------------------------
# 公共工具
# --------------------------------------------------------------------------
def _clean_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, dt.datetime):
        if value.hour or value.minute or value.second:
            return value.strftime("%Y-%m-%d %H:%M:%S")
        return value.strftime("%Y-%m-%d")
    if isinstance(value, dt.date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, dt.time):
        return value.strftime("%H:%M:%S")
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:
            return str(int(value))
        return f"{value:g}"
    return str(value).replace("\r\n", "\n").strip()


def _rows_to_table(rows: list[list[str]], name: str = "Sheet1") -> TableData:
    rows = [row for row in rows if any(cell.strip() for cell in row)]
    if not rows:
        return TableData([], [], name)
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    columns = [cell or f"列{i + 1}" for i, cell in enumerate(rows[0])]
    return TableData(columns=columns, rows=rows[1:], name=name)


def _detect_delimiter(text: str) -> str:
    sample = text[:8192]
    counts = {sep: sample.count(sep) for sep in _SNIFF_CANDIDATES}
    best = max(counts, key=lambda key: counts[key])
    if counts[best] == 0:
        return ","
    # 用第一行的字段数验证
    first = sample.splitlines()[0] if sample.splitlines() else ""
    if first.count(best) < 1:
        return ","
    return best


def _read_delimited(path: Path, opts: Options | None, default: str) -> Dataset:
    encoding = (opts.encoding if opts else "") or ""
    text, _ = read_text(path, encoding)
    delimiter = (opts.delimiter if opts else "") or ""
    if not delimiter:
        delimiter = default if default != "," else _detect_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows: list[list[str]] = []
    for row in reader:
        rows.append([cell.strip() for cell in row])
    name = Path(path).stem or "Sheet1"
    return Dataset([_rows_to_table(rows, name)])


def _write_delimited(dataset: Dataset, path: Path, opts: Options, delimiter: str) -> None:
    table = _pick_table(dataset, opts)
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=delimiter, lineterminator="\r\n")
    writer.writerow(table.columns)
    for row in table.rows:
        writer.writerow([_cell_text(value) for value in row])
    encoding = opts.encoding or "utf-8-sig"
    write_text(path, buffer.getvalue(), encoding)


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "; ".join(_cell_text(v) for v in value)
    return str(value)


def _pick_table(dataset: Dataset, opts: Options) -> TableData:
    if not dataset.tables:
        return TableData()
    wanted = (opts.sheet or "").strip()
    if wanted:
        for table in dataset.tables:
            if table.name == wanted:
                return table
    return dataset.tables[0]


# --------------------------------------------------------------------------
# CSV / TSV
# --------------------------------------------------------------------------
def read_csv(path: Path, opts: Options | None = None) -> Dataset:
    return _read_delimited(path, opts, ",")


def write_csv(dataset: Dataset, path: Path, opts: Options) -> None:
    _write_delimited(dataset, path, opts, opts.delimiter or ",")


def read_tsv(path: Path, opts: Options | None = None) -> Dataset:
    return _read_delimited(path, opts, "\t")


def write_tsv(dataset: Dataset, path: Path, opts: Options) -> None:
    _write_delimited(dataset, path, opts, "\t")


# --------------------------------------------------------------------------
# XLSX
# --------------------------------------------------------------------------
def read_xlsx(path: Path, opts: Options | None = None) -> Dataset:
    import openpyxl

    workbook = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    wanted = (opts.sheet if opts else "") or ""
    dataset = Dataset([])
    try:
        for sheet in workbook.worksheets:
            if wanted and sheet.title != wanted:
                continue
            rows: list[list[str]] = []
            for row in sheet.iter_rows(values_only=True):
                rows.append([_clean_cell(value) for value in row])
            if not rows:
                continue
            table = _rows_to_table(rows, sheet.title)
            if table.columns:
                dataset.tables.append(table)
    finally:
        workbook.close()
    if not dataset.tables:
        raise ValueError("这个 Excel 文件里没有可读取的工作表内容")
    return dataset


def write_xlsx(dataset: Dataset, path: Path, opts: Options) -> None:
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    header_fill = PatternFill("solid", fgColor="F2F4F6")
    header_font = Font(bold=True, color="1F2328")
    thin = Side(style="thin", color="D0D7DE")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    tables = dataset.tables or [TableData()]
    if opts.sheet:
        tables = [t for t in tables if t.name == opts.sheet] or tables[:1]
    for index, table in enumerate(tables):
        title = (table.name or f"Sheet{index + 1}")[:31] or f"Sheet{index + 1}"
        sheet = workbook.create_sheet(title=title)
        header = list(table.columns) or ["列1"]
        sheet.append([str(c) for c in header])
        for row in table.rows:
            sheet.append([_xlsx_value(value) for value in row])

        for col, name in enumerate(header, start=1):
            cell = sheet.cell(row=1, column=col)
            cell.fill = header_fill
            cell.font = header_font
            cell.border = border
            cell.alignment = Alignment(vertical="center")
        width_list: list[int] = []
        for col in range(1, len(header) + 1):
            widest = display_width(str(header[col - 1]))
            for row_index in range(2, sheet.max_row + 1):
                value = sheet.cell(row=row_index, column=col).value
                if isinstance(value, float):
                    text = f"{value:g}"
                else:
                    text = "" if value is None else str(value)
                widest = max(widest, min(display_width(text), 60))
            width_list.append(widest)
            sheet.column_dimensions[get_column_letter(col)].width = max(9, widest + 3)
        sheet.freeze_panes = "A2"
        if sheet.max_row > 1 and sheet.max_column >= 1:
            sheet.auto_filter.ref = (
                f"A1:{get_column_letter(sheet.max_column)}{sheet.max_row}"
            )
        for row in sheet.iter_rows(min_row=2, max_row=sheet.max_row, max_col=len(header)):
            for cell in row:
                cell.border = border
                if isinstance(cell.value, (int, float)):
                    cell.alignment = Alignment(horizontal="right")
    if not workbook.worksheets:
        workbook.create_sheet(title="Sheet1")
    workbook.save(str(path))


_NUMBER_RE = re.compile(r"^-?(0|[1-9]\d{0,14})(\.\d+)?$")


def _xlsx_value(value: Any) -> Any:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    text = "" if value is None else str(value)
    if _NUMBER_RE.match(text):
        if "." in text:
            return float(text)
        return int(text)
    return text


# --------------------------------------------------------------------------
# 注册
# --------------------------------------------------------------------------
def register() -> None:
    from .base import table_reader, table_writer

    table_reader("csv", read_csv, label="读取 CSV")
    table_writer("csv", write_csv, label="写入 CSV")
    table_reader("tsv", read_tsv, label="读取 TSV")
    table_writer("tsv", write_tsv, label="写入 TSV")
    table_reader("xlsx", read_xlsx, label="读取 Excel")
    table_writer("xlsx", write_xlsx, label="写入 Excel")
