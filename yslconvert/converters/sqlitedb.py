"""SQLite 数据库读写。

``sqlite`` / ``db`` 文件里的每张表都会变成 :class:`Dataset` 的一个工作表，
于是可以直接导出成 Excel / CSV / JSON / Markdown / PDF，反过来也能把表格
写成数据库文件。
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from pathlib import Path
from typing import Any

from ..model import Dataset, TableData
from ..registry import Options


def _connect(path: Path, readonly: bool = True) -> sqlite3.Connection:
    if readonly:
        return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    return sqlite3.connect(str(path))


def read_sqlite(path: Path, opts: Options | None = None) -> Dataset:
    wanted = (opts.sheet if opts else "") or ""
    connection = _connect(path, readonly=True)
    try:
        cursor = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        names = [row[0] for row in cursor.fetchall()]
        if wanted:
            names = [name for name in names if name == wanted]
        dataset = Dataset([], meta={"文件": str(path)})
        for name in names:
            cursor = connection.execute(f'SELECT * FROM "{name}"')
            columns = [desc[0] for desc in cursor.description] or []
            rows = [[_cell(value) for value in row] for row in cursor.fetchall()]
            dataset.tables.append(TableData(columns=columns, rows=rows, name=name))
    finally:
        connection.close()
    if not dataset.tables:
        raise ValueError("这个数据库里没有可读取的数据表")
    return dataset


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return f"<二进制 {len(value)} 字节>"
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return str(value)
    return str(value)


def write_sqlite(dataset: Dataset, path: Path, opts: Options) -> None:
    if path.exists() and not opts.overwrite:
        pass  # 由上层负责改名，这里直接写
    if path.exists():
        path.unlink()
    connection = _connect(path, readonly=False)
    try:
        for index, table in enumerate(dataset.tables or [TableData()]):
            name = _safe_name(table.name or f"table{index + 1}")
            columns = table.columns or ["列1"]
            column_types = _infer_types(table)
            definition = ", ".join(
                f'"{_safe_name(col)}" {column_types[i]}' for i, col in enumerate(columns)
            )
            connection.execute(f'CREATE TABLE "{name}" ({definition})')
            placeholders = ", ".join("?" for _ in columns)
            insert = f'INSERT INTO "{name}" VALUES ({placeholders})'
            payload = []
            for row in table.rows:
                values = []
                for col_index in range(len(columns)):
                    value = row[col_index] if col_index < len(row) else ""
                    if column_types[col_index] in ("INTEGER", "REAL"):
                        values.append(_to_number(value))
                    else:
                        values.append("" if value is None else str(value))
                payload.append(values)
            if payload:
                connection.executemany(insert, payload)
        connection.commit()
    finally:
        connection.close()


def _safe_name(name: str) -> str:
    return name.replace('"', "").strip() or "table"


def _to_number(value: Any) -> Any:
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def _infer_types(table: TableData) -> list[str]:
    types: list[str] = []
    for index in range(len(table.columns)):
        values = [row[index] for row in table.rows[:200] if index < len(row)]
        filled = [str(v).strip() for v in values if str(v).strip()]
        if filled and all(_is_int(v) for v in filled):
            types.append("INTEGER")
        elif filled and all(_is_float(v) for v in filled):
            types.append("REAL")
        else:
            types.append("TEXT")
    return types


def _is_int(text: str) -> bool:
    try:
        int(text)
        return True
    except ValueError:
        return False


def _is_float(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:
        return False


def database_summary(path: Path) -> dict[str, str]:
    connection = _connect(path, readonly=True)
    try:
        tables = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        total = 0
        for (name,) in tables:
            total += connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
        version = connection.execute("SELECT sqlite_version()").fetchone()[0]
    finally:
        connection.close()
    return {"表数量": str(len(tables)), "总行数": str(total), "SQLite 版本": version}


def register() -> None:
    from .base import table_reader, table_writer

    table_reader("sqlite", read_sqlite, label="读取 SQLite 数据库")
    table_writer("sqlite", write_sqlite, label="写入 SQLite 数据库")
