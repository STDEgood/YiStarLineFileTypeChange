"""结构化数据格式：JSON / YAML / TOML / XML / INI。

所有格式先解析成 Python 对象（``@data`` 节点），再按目标格式序列化；
同时也提供了「数据 <-> 表格」的互转规则，于是 ``csv <-> json`` 之类也能自动实现。
"""

from __future__ import annotations

import datetime as dt
import json
import re
import tomllib
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

from ..model import Dataset, TableData
from ..registry import DATA, DATASET, Options, registry
from ..util import read_text, write_text

try:  # 有 PyYAML 就优先用
    import yaml as _pyyaml  # type: ignore
except Exception:  # pragma: no cover
    _pyyaml = None

from . import yamlmini


# --------------------------------------------------------------------------
# JSON
# --------------------------------------------------------------------------
def read_json(path: Path, opts: Options | None = None) -> Any:
    text, _ = read_text(path, (opts.encoding if opts else "") or "")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 语法错误：第 {exc.lineno} 行第 {exc.colno} 列 {exc.msg}") from exc


def write_json(data: Any, path: Path, opts: Options) -> None:
    indent = opts.extra.get("indent", 2)
    text = json.dumps(
        _jsonable(data),
        ensure_ascii=False,
        indent=int(indent) if indent else None,
        separators=(",", ": ") if indent else (",", ":"),
    )
    write_text(path, text + "\n", opts.encoding or "utf-8")


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


# --------------------------------------------------------------------------
# YAML
# --------------------------------------------------------------------------
def read_yaml(path: Path, opts: Options | None = None) -> Any:
    text, _ = read_text(path, (opts.encoding if opts else "") or "")
    if _pyyaml is not None:
        return _pyyaml.safe_load(text)
    return yamlmini.loads(text)


def write_yaml(data: Any, path: Path, opts: Options) -> None:
    if _pyyaml is not None:
        text = _pyyaml.safe_dump(
            _jsonable(data), allow_unicode=True, sort_keys=False, default_flow_style=False
        )
    else:
        text = yamlmini.dumps(_jsonable(data))
    write_text(path, text, opts.encoding or "utf-8")


# --------------------------------------------------------------------------
# TOML
# --------------------------------------------------------------------------
def read_toml(path: Path, opts: Options | None = None) -> Any:
    raw = Path(path).read_bytes()
    try:
        return tomllib.loads(raw.decode("utf-8-sig"))
    except UnicodeDecodeError:
        return tomllib.loads(raw.decode("utf-8", errors="replace"))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"TOML 语法错误：{exc}") from exc


_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def write_toml(data: Any, path: Path, opts: Options) -> None:
    if not isinstance(data, dict):
        raise ValueError("TOML 的顶层结构必须是键值对（字典）")
    lines: list[str] = []
    _toml_table(data, lines, "")
    write_text(path, "\n".join(lines).strip() + "\n", opts.encoding or "utf-8")


def _toml_key(key: Any) -> str:
    text = str(key)
    return text if _KEY_RE.match(text) else json.dumps(text, ensure_ascii=False)


def _toml_table(table: dict, lines: list[str], prefix: str) -> None:
    scalars: dict[str, Any] = {}
    subtables: dict[str, dict] = {}
    array_tables: dict[str, list] = {}
    for key, value in table.items():
        if isinstance(value, dict):
            subtables[str(key)] = value
        elif isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
            array_tables[str(key)] = value
        else:
            scalars[str(key)] = value
    for key, value in scalars.items():
        lines.append(f"{_toml_key(key)} = {_toml_value(value)}")
    for key, items in array_tables.items():
        for item in items:
            if lines and lines[-1] != "":
                lines.append("")
            lines.append(f"[[{prefix}{_toml_key(key)}]]")
            _toml_table(item, lines, f"{prefix}{_toml_key(key)}.")
    for key, sub in subtables.items():
        if lines and lines[-1] != "":
            lines.append("")
        lines.append(f"[{prefix}{_toml_key(key)}]")
        _toml_table(sub, lines, f"{prefix}{_toml_key(key)}.")


def _toml_value(value: Any) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return '""'
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return repr(value) if isinstance(value, float) else str(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    text = str(value)
    return json.dumps(text, ensure_ascii=False)


# --------------------------------------------------------------------------
# XML
# --------------------------------------------------------------------------
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else str(tag)


def read_xml(path: Path, opts: Options | None = None) -> Any:
    raw = Path(path).read_bytes()
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"XML 语法错误：{exc}") from exc
    return {_local(root.tag): _xml_to_obj(root)}


_NUM_RE = re.compile(r"^[-+]?\d+$")
_FLOAT_NUM_RE = re.compile(r"^[-+]?\d*\.\d+$")


def _coerce(text: str) -> Any:
    stripped = text.strip()
    if stripped in ("true", "false"):
        return stripped == "true"
    if _NUM_RE.match(stripped):
        try:
            return int(stripped)
        except ValueError:
            return stripped
    if _FLOAT_NUM_RE.match(stripped):
        try:
            return float(stripped)
        except ValueError:
            return stripped
    return stripped


def _xml_to_obj(element) -> Any:
    children = list(element)
    obj: dict[str, Any] = {}
    for key, value in element.attrib.items():
        obj["@" + _local(key)] = value
    if children:
        for child in children:
            tag = _local(child.tag)
            value = _xml_to_obj(child)
            if tag in obj:
                if isinstance(obj[tag], list):
                    obj[tag].append(value)
                else:
                    obj[tag] = [obj[tag], value]
            else:
                obj[tag] = value
        text = (element.text or "").strip()
        if text:
            obj["#text"] = _coerce(text)
        return obj
    text = (element.text or "").strip()
    if obj:
        if text:
            obj["#text"] = _coerce(text)
        return obj
    return _coerce(text) if text else None


def write_xml(data: Any, path: Path, opts: Options) -> None:
    root_tag = str(opts.extra.get("root", "") or "")
    if isinstance(data, dict) and len(data) == 1 and not root_tag:
        root_tag = str(next(iter(data)))
        payload = data[root_tag]
    else:
        root_tag = root_tag or "root"
        payload = data
    root = ET.Element(root_tag)
    _obj_to_xml(root, payload)
    ET.indent(root, space="  ")
    body = ET.tostring(root, encoding="unicode")
    write_text(path, '<?xml version="1.0" encoding="UTF-8"?>\n' + body + "\n", "utf-8")


def _obj_to_xml(parent, value: Any, tag: str = "") -> None:
    if isinstance(value, dict):
        element = ET.SubElement(parent, tag) if tag else parent
        for key, item in value.items():
            if key.startswith("@"):
                element.set(key[1:], _xml_attr(item))
            elif key == "#text":
                element.text = _xml_attr(item)
            elif isinstance(item, list):
                for entry in item:
                    _obj_to_xml(element, entry, str(key))
            else:
                _obj_to_xml(element, item, str(key))
    elif isinstance(value, list):
        for item in value:
            _obj_to_xml(parent, item, tag)
    else:
        element = ET.SubElement(parent, tag) if tag else parent
        if tag:
            element.text = _xml_attr(value)
        else:
            parent.text = _xml_attr(value)


def _xml_attr(value: Any) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return ""
    return str(value)


# --------------------------------------------------------------------------
# INI
# --------------------------------------------------------------------------
def read_ini(path: Path, opts: Options | None = None) -> Any:
    text, _ = read_text(path, (opts.encoding if opts else "") or "")
    data: dict[str, Any] = {}
    section = "DEFAULT"
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", ";")):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1].strip() or "DEFAULT"
            data.setdefault(section, {})
            continue
        if "=" in stripped:
            key, _, value = stripped.partition("=")
        elif ":" in stripped:
            key, _, value = stripped.partition(":")
        else:
            continue
        bucket = data.setdefault(section, {})
        bucket[key.strip()] = _coerce(value.strip())
    if set(data) == {"DEFAULT"}:
        return data["DEFAULT"]
    return data


def write_ini(data: Any, path: Path, opts: Options) -> None:
    if not isinstance(data, dict):
        raise ValueError("INI 的顶层结构必须是键值对（字典）")
    top: dict[str, Any] = {}
    sections: dict[str, dict] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            sections[str(key)] = value
        else:
            top[str(key)] = value
    lines: list[str] = []
    if top:
        for key, value in top.items():
            lines.append(f"{key} = {_ini_value(value)}")
        lines.append("")
    if not sections:
        sections["settings"] = {}
    for name, table in sections.items():
        lines.append(f"[{name}]")
        for key, value in _flatten(table).items():
            lines.append(f"{key} = {_ini_value(value)}")
        lines.append("")
    write_text(path, "\n".join(lines).rstrip() + "\n", opts.encoding or "utf-8")


def _flatten(table: dict, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in table.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            out.update(_flatten(value, f"{name}."))
        elif isinstance(value, list):
            out[name] = ", ".join(str(item) for item in value)
        else:
            out[name] = value
    return out


def _ini_value(value: Any) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return ""
    return str(value)


# --------------------------------------------------------------------------
# 数据 <-> 表格
# --------------------------------------------------------------------------
def _data_to_dataset(data: Any, _out=None, _opts=None) -> Dataset:
    table = _data_to_table(data)
    if table is None:
        raise ValueError("这份数据不是表格结构，无法转换成表格（需要「对象数组」或「列名->列值」）")
    return Dataset([table])


def _data_to_table(data: Any) -> TableData | None:
    if isinstance(data, list) and data and all(isinstance(item, dict) for item in data):
        columns: list[str] = []
        for item in data:
            for key in item:
                if str(key) not in columns:
                    columns.append(str(key))
        rows = [[_cell(item.get(col, "")) for col in columns] for item in data]
        return TableData(columns=columns, rows=rows, name="Sheet1")
    if isinstance(data, list) and data and all(isinstance(item, list) for item in data):
        width = max(len(item) for item in data)
        rows = [[_cell(v) for v in item] + [""] * (width - len(item)) for item in data]
        columns = [f"列{i + 1}" for i in range(width)]
        return TableData(columns=columns, rows=rows, name="Sheet1")
    if isinstance(data, dict):
        # {"a": [1,2], "b": [3,4]} 形式
        if data and all(isinstance(v, list) for v in data.values()):
            columns = [str(k) for k in data]
            length = max(len(v) for v in data.values())
            rows = [
                [_cell(data[col][i]) if i < len(data[col]) else "" for col in data]
                for i in range(length)
            ]
            return TableData(columns=columns, rows=rows, name="Sheet1")
        # {"a": 1, "b": 2} 直接当成一行
        if data and not any(isinstance(v, (dict, list)) for v in data.values()):
            return TableData(columns=["键", "值"], rows=[[str(k), _cell(v)] for k, v in data.items()])
        # {"表1": [...], "表2": [...]} 取第一张
        for key, value in data.items():
            if isinstance(value, list):
                table = _data_to_table(value)
                if table is not None:
                    table.name = str(key)[:31]
                    return table
    return None


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (list, tuple)):
        return "; ".join(str(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(_jsonable(value), ensure_ascii=False)
    return str(value)


def _dataset_to_data(dataset: Dataset, _out=None, _opts=None) -> Any:
    tables = dataset.tables
    if not tables:
        return []
    if len(tables) > 1:
        return {
            table.name: [
                {col: row[i] if i < len(row) else "" for i, col in enumerate(table.columns)}
                for row in table.rows
            ]
            for table in tables
        }
    table = tables[0]
    return [
        {col: row[i] if i < len(row) else "" for i, col in enumerate(table.columns)}
        for row in table.rows
    ]


# --------------------------------------------------------------------------
# 注册
# --------------------------------------------------------------------------
def register() -> None:
    from .base import data_reader, data_writer

    data_reader("json", read_json, label="解析 JSON")
    data_writer("json", write_json, label="生成 JSON")
    data_reader("yaml", read_yaml, label="解析 YAML")
    data_writer("yaml", write_yaml, label="生成 YAML")
    data_reader("toml", read_toml, label="解析 TOML")
    data_writer("toml", write_toml, label="生成 TOML")
    data_reader("xml", read_xml, label="解析 XML")
    data_writer("xml", write_xml, label="生成 XML")
    data_reader("ini", read_ini, label="解析 INI")
    data_writer("ini", write_ini, label="生成 INI")

    registry.register(
        DATA,
        DATASET,
        lambda value, _out, _opts: _data_to_dataset(value),
        label="数据对象 -> 表格模型",
    )
    registry.register(
        DATASET,
        DATA,
        lambda value, _out, _opts: _dataset_to_data(value),
        label="表格模型 -> 数据对象",
    )
