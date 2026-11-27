"""极简 YAML 读写实现。

本工具不强制依赖 PyYAML，因此内置了覆盖常见配置文件的 YAML 子集：
块状映射 / 序列、行内 ``[]`` ``{}``、引号字符串、``|`` 与 ``>`` 块文本、
注释、以及基本的 null / 布尔 / 数字推断。如果环境里装了 PyYAML，
``datafmt`` 会优先使用 PyYAML。
"""

from __future__ import annotations

import re
from typing import Any


class YamlError(ValueError):
    """YAML 解析失败。"""


_INT_RE = re.compile(r"^[-+]?(0|[1-9]\d*)$")
_FLOAT_RE = re.compile(r"^[-+]?(\d+\.\d*|\.\d+|\d+)([eE][-+]?\d+)?$")
_NULLS = {"null", "~", "Null", "NULL", ""}
_TRUES = {"true", "True", "TRUE", "yes", "Yes", "YES", "on", "On", "ON"}
_FALSES = {"false", "False", "FALSE", "no", "No", "NO", "off", "Off", "OFF"}


# --------------------------------------------------------------------------
# 解析
# --------------------------------------------------------------------------
class _Line:
    __slots__ = ("indent", "text", "raw", "number")

    def __init__(self, indent: int, text: str, raw: str, number: int) -> None:
        self.indent = indent
        self.text = text
        self.raw = raw
        self.number = number


def loads(text: str) -> Any:
    lines: list[_Line] = []
    for index, raw in enumerate(text.replace("\r\n", "\n").split("\n"), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped in ("---", "..."):
            continue
        if stripped.startswith("%"):  # 指令行
            continue
        body = _strip_comment(raw)
        if not body.strip():
            continue
        indent = len(body) - len(body.lstrip(" "))
        lines.append(_Line(indent, body.strip(), raw, index))
    if not lines:
        return None
    value, _ = _parse_node(lines, 0, lines[0].indent)
    return value


def _strip_comment(raw: str) -> str:
    """去掉行尾注释（不在引号内的 #）。"""
    quote = ""
    for index, ch in enumerate(raw):
        if quote:
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'":
            quote = ch
        elif ch == "#" and (index == 0 or raw[index - 1] in " \t"):
            return raw[:index]
    return raw


def _parse_node(lines: list[_Line], index: int, indent: int) -> tuple[Any, int]:
    if index >= len(lines):
        return None, index
    text = lines[index].text
    if text == "-" or text.startswith("- "):
        return _parse_sequence(lines, index, indent)
    if _is_mapping_start(text):
        return _parse_mapping(lines, index, indent)
    # 顶层标量
    return _parse_scalar(text, lines, index)


def _is_mapping_start(text: str) -> bool:
    if text.startswith(("-", "[", "{", "|", ">")):
        return False
    quote = ""
    for index, ch in enumerate(text):
        if quote:
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'":
            quote = ch
        elif ch == ":":
            if index + 1 >= len(text) or text[index + 1] in (" ", "\t"):
                return index > 0
    return False


def _split_key(text: str) -> tuple[str, str]:
    quote = ""
    for index, ch in enumerate(text):
        if quote:
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'":
            quote = ch
        elif ch == ":" and (index + 1 >= len(text) or text[index + 1] in (" ", "\t")):
            key = text[:index].strip()
            rest = text[index + 1:].strip()
            if key.startswith(("'", '"')) and key.endswith(("'", '"')) and len(key) >= 2:
                key = key[1:-1]
            return key, rest
    return text.strip(), ""


def _parse_mapping(lines: list[_Line], index: int, indent: int) -> tuple[dict, int]:
    result: dict[str, Any] = {}
    while index < len(lines):
        line = lines[index]
        if line.indent < indent:
            break
        if line.indent > indent:
            raise YamlError(f"第 {line.number} 行缩进不正确")
        if line.text.startswith("- "):
            break
        key, rest = _split_key(line.text)
        if not key:
            break
        index += 1
        if rest in ("|", "|-", "|+", ">", ">-", ">+"):
            value, index = _parse_block_scalar(lines, index, indent, fold=rest.startswith(">"))
            result[key] = value
        elif rest == "":
            if index < len(lines) and lines[index].indent > indent:
                value, index = _parse_node(lines, index, lines[index].indent)
            elif index < len(lines) and lines[index].indent == indent and lines[index].text.startswith("- "):
                value, index = _parse_sequence(lines, index, indent)
            else:
                value = None
            result[key] = value
        else:
            value, index = _parse_inline(rest, lines, index, indent)
            result[key] = value
    return result, index


def _parse_sequence(lines: list[_Line], index: int, indent: int) -> tuple[list, int]:
    result: list[Any] = []
    while index < len(lines):
        line = lines[index]
        if line.indent != indent or not (line.text == "-" or line.text.startswith("- ")):
            if line.indent < indent:
                break
            if line.indent == indent:
                break
            raise YamlError(f"第 {line.number} 行缩进不正确")
        content = line.text[1:].strip()
        index += 1
        if not content:
            if index < len(lines) and lines[index].indent > indent:
                value, index = _parse_node(lines, index, lines[index].indent)
            else:
                value = None
            result.append(value)
        elif _is_mapping_start(content):
            # "- key: value" 就地把这一行当作缩进后的映射来解析
            line.text = content
            line.indent = indent + 2
            value, index = _parse_mapping(lines, index - 1, indent + 2)
            result.append(value)
        elif content.startswith("- "):
            line.text = content
            line.indent = indent + 2
            value, index = _parse_sequence(lines, index - 1, indent + 2)
            result.append(value)
        else:
            value, index = _parse_inline(content, lines, index, indent)
            result.append(value)
    return result, index


def _parse_inline(text: str, lines: list[_Line], index: int, indent: int) -> tuple[Any, int]:
    if text.startswith(("[", "{")):
        # 支持跨行的行内结构
        buffer = text
        while _unbalanced(buffer) and index < len(lines):
            buffer += " " + lines[index].text
            index += 1
        return _parse_flow(buffer), index
    return _parse_scalar(text, lines, index)


def _unbalanced(text: str) -> bool:
    depth = 0
    quote = ""
    for ch in text:
        if quote:
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'":
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
    return depth > 0


def _parse_block_scalar(lines: list[_Line], index: int, parent_indent: int, fold: bool) -> tuple[str, int]:
    collected: list[str] = []
    block_indent = None
    while index < len(lines):
        line = lines[index]
        if line.indent <= parent_indent:
            break
        if block_indent is None:
            block_indent = line.indent
        collected.append(line.raw[block_indent:] if len(line.raw) >= block_indent else "")
        index += 1
    text = (" ".join(part.strip() for part in collected) if fold else "\n".join(collected))
    return text, index


def _parse_scalar(text: str, lines: list[_Line], index: int) -> tuple[Any, int]:
    return _convert(text), index


def _convert(text: str) -> Any:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        inner = text[1:-1]
        if text[0] == '"':
            return inner.replace('\\"', '"').replace("\\\\", "\\").replace("\\n", "\n").replace("\\t", "\t")
        return inner.replace("''", "'")
    if text in _NULLS or text == "~":
        return None
    if text in _TRUES:
        return True
    if text in _FALSES:
        return False
    if _INT_RE.match(text):
        try:
            return int(text)
        except ValueError:
            return text
    if _FLOAT_RE.match(text) and any(c in text for c in ".eE"):
        try:
            return float(text)
        except ValueError:
            return text
    return text


def _parse_flow(text: str) -> Any:
    text = text.strip()
    if not text:
        return None
    if text.startswith("["):
        inner = _slice_brackets(text, "[", "]")
        return [_parse_flow(item) for item in _split_flow(inner)]
    if text.startswith("{"):
        inner = _slice_brackets(text, "{", "}")
        result: dict[str, Any] = {}
        for item in _split_flow(inner):
            if not item.strip():
                continue
            if ":" in item:
                key, _, value = item.partition(":")
                result[str(_convert(key.strip()))] = _parse_flow(value.strip())
            else:
                result[str(_convert(item.strip()))] = None
        return result
    return _convert(text)


def _slice_brackets(text: str, opening: str, closing: str) -> str:
    depth = 0
    start = text.index(opening)
    for index in range(start, len(text)):
        ch = text[index]
        if ch == opening:
            depth += 1
        elif ch == closing:
            depth -= 1
            if depth == 0:
                return text[start + 1: index]
    return text[start + 1:]


def _split_flow(text: str) -> list[str]:
    items: list[str] = []
    depth = 0
    quote = ""
    current: list[str] = []
    for ch in text:
        if quote:
            current.append(ch)
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'":
            quote = ch
            current.append(ch)
        elif ch in "[{":
            depth += 1
            current.append(ch)
        elif ch in "]}":
            depth -= 1
            current.append(ch)
        elif ch == "," and depth == 0:
            items.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
    if current:
        items.append("".join(current).strip())
    return items


# --------------------------------------------------------------------------
# 生成
# --------------------------------------------------------------------------
def dumps(data: Any, indent: int = 2) -> str:
    lines = _dump_node(data, 0, indent)
    return "\n".join(lines) + ("\n" if lines else "")


def _dump_node(data: Any, level: int, step: int) -> list[str]:
    pad = " " * (level * step)
    if isinstance(data, dict):
        if not data:
            return [pad + "{}"]
        out: list[str] = []
        for key, value in data.items():
            key_text = _dump_key(key)
            if isinstance(value, dict) and value:
                out.append(f"{pad}{key_text}:")
                out.extend(_dump_node(value, level + 1, step))
            elif isinstance(value, list) and value:
                out.append(f"{pad}{key_text}:")
                out.extend(_dump_node(value, level + 1, step))
            else:
                out.append(f"{pad}{key_text}: {_dump_scalar(value)}")
        return out
    if isinstance(data, list):
        if not data:
            return [pad + "[]"]
        out = []
        for item in data:
            if isinstance(item, dict) and item:
                child = _dump_node(item, level + 1, step)
                first = child[0].lstrip()
                out.append(f"{pad}- {first}")
                out.extend(child[1:])
            elif isinstance(item, list) and item:
                child = _dump_node(item, level + 1, step)
                out.append(f"{pad}-")
                out.extend(child)
            else:
                out.append(f"{pad}- {_dump_scalar(item)}")
        return out
    return [pad + _dump_scalar(data)]


def _dump_key(key: Any) -> str:
    text = str(key)
    if re.fullmatch(r"[A-Za-z_][\w.-]*", text) and text.lower() not in ("true", "false", "null", "yes", "no"):
        return text
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _dump_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return repr(value) if isinstance(value, float) else str(value)
    text = str(value)
    if not text:
        return '""'
    if "\n" in text:
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    needs_quote = (
        text.strip() != text
        or text[0] in "-?:,[]{}#&*!|>'\"%@`"
        or ": " in text
        or " #" in text
        or text.lower() in ("true", "false", "null", "yes", "no", "on", "off", "~")
        or _INT_RE.match(text) is not None
        or _FLOAT_RE.match(text) is not None
    )
    if needs_quote:
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return text


def load_file(path) -> Any:
    from pathlib import Path

    return loads(Path(path).read_text(encoding="utf-8-sig"))


def dump_file(path, data) -> None:
    from pathlib import Path

    Path(path).write_text(dumps(data), encoding="utf-8")
