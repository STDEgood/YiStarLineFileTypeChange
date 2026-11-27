"""日历与联系人：iCalendar(.ics) / vCard(.vcf)。

两者都是纯文本的「属性: 值」结构，读取后既可以变成文档表格（再转 PDF /
Word / Markdown），也可以变成数据对象（再导出 JSON / CSV / Excel）。
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any

from ..model import Block, Doc
from ..registry import DATA, DOC, Options, registry
from ..util import read_text


# --------------------------------------------------------------------------
# 通用解析
# --------------------------------------------------------------------------
def _unfold(text: str) -> list[str]:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    for raw in text.split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _split_property(line: str) -> tuple[str, dict[str, str], str]:
    if ":" not in line:
        return "", {}, ""
    head, _, value = line.partition(":")
    params: dict[str, str] = {}
    parts = head.split(";")
    name = parts[0].upper()
    for item in parts[1:]:
        if "=" in item:
            key, _, val = item.partition("=")
            params[key.upper()] = val.strip('"')
    return name, params, value


def _blocks(lines: list[str], kind: str) -> list[list[tuple[str, dict[str, str], str]]]:
    result: list[list[tuple[str, dict[str, str], str]]] = []
    current: list[tuple[str, dict[str, str], str]] | None = None
    for line in lines:
        upper = line.strip().upper()
        if upper.startswith(f"BEGIN:{kind}"):
            current = []
        elif upper.startswith(f"END:{kind}"):
            if current is not None:
                result.append(current)
            current = None
        elif current is not None and line.strip():
            name, params, value = _split_property(line)
            if name:
                current.append((name, params, value))
    return result


def _unescape(value: str) -> str:
    return (
        value.replace("\\N", "\n").replace("\\n", "\n")
        .replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")
    )


def _fmt_datetime(value: str, params: dict[str, str]) -> str:
    raw = value.strip()
    match = re.match(r"^(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})(Z)?)?$", raw)
    if not match:
        return raw
    year, month, day, hour, minute, second, zulu = match.groups()
    if hour is None:
        return f"{year}-{month}-{day}"
    suffix = " UTC" if zulu else f" ({params.get('TZID', '本地时间')})" if params.get("TZID") else ""
    return f"{year}-{month}-{day} {hour}:{minute}:{second}{suffix}"


# --------------------------------------------------------------------------
# iCalendar
# --------------------------------------------------------------------------
_ICS_LABELS = {
    "SUMMARY": "标题", "DTSTART": "开始", "DTEND": "结束", "LOCATION": "地点",
    "DESCRIPTION": "说明", "ORGANIZER": "发起人", "ATTENDEE": "参与人",
    "RRULE": "重复规则", "STATUS": "状态", "UID": "唯一标识", "CATEGORIES": "分类",
}


def parse_ics(text: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for block in _blocks(_unfold(text), "VEVENT"):
        item: dict[str, Any] = {}
        for name, params, value in block:
            label = _ICS_LABELS.get(name)
            if not label:
                continue
            if name in ("DTSTART", "DTEND"):
                item[label] = _fmt_datetime(value, params)
            elif name == "ATTENDEE":
                item.setdefault(label, [])
                item[label].append(value.replace("mailto:", ""))
            else:
                item[label] = _unescape(value)
        if item:
            events.append(item)
    return events


def read_ics_doc(path: Path, opts: Options | None = None) -> Doc:
    text, _ = read_text(path, (opts.encoding if opts else "") or "")
    events = parse_ics(text)
    if not events:
        raise ValueError("这个日历文件里没有事件（VEVENT）")
    doc = Doc(title=path.name)
    doc.add(Block.heading(path.name, 1))
    doc.add(Block.paragraph(f"共 {len(events)} 个日程"))
    columns = ["标题", "开始", "结束", "地点", "说明", "重复规则"]
    rows = [[str(event.get(column, "")) for column in columns] for event in events]
    doc.add(Block.table([columns] + rows))
    return doc


# --------------------------------------------------------------------------
# vCard
# --------------------------------------------------------------------------
_VCF_LABELS = {
    "FN": "姓名", "N": "姓名（分段）", "ORG": "公司", "TITLE": "职位",
    "TEL": "电话", "EMAIL": "邮箱", "ADR": "地址", "NOTE": "备注",
    "BDAY": "生日", "URL": "网址", "ROLE": "角色", "NICKNAME": "昵称",
}


def parse_vcf(text: str) -> list[dict[str, Any]]:
    contacts: list[dict[str, Any]] = []
    for block in _blocks(_unfold(text), "VCARD"):
        item: dict[str, Any] = {}
        for name, params, value in block:
            label = _VCF_LABELS.get(name)
            if not label:
                continue
            kind = params.get("TYPE", "")
            if name in ("TEL", "EMAIL") and kind:
                label = f"{label}（{kind}）"
            cleaned = _unescape(value.replace(";", " ").strip())
            if label in item:
                item[label] = f"{item[label]} / {cleaned}"
            else:
                item[label] = cleaned
        if item:
            contacts.append(item)
    return contacts


def read_vcf_doc(path: Path, opts: Options | None = None) -> Doc:
    text, _ = read_text(path, (opts.encoding if opts else "") or "")
    contacts = parse_vcf(text)
    if not contacts:
        raise ValueError("这个名片文件里没有联系人（VCARD）")
    doc = Doc(title=path.name)
    doc.add(Block.heading(path.name, 1))
    doc.add(Block.paragraph(f"共 {len(contacts)} 位联系人"))
    columns: list[str] = []
    for contact in contacts:
        for key in contact:
            if key not in columns:
                columns.append(key)
    rows = [[str(contact.get(column, "")) for column in columns] for contact in contacts]
    doc.add(Block.table([columns] + rows))
    return doc


# --------------------------------------------------------------------------
# 数据接口 & 注册
# --------------------------------------------------------------------------
def _ics_data(path: Path, _out=None, _opts=None) -> Any:
    text, _ = read_text(path, "")
    return parse_ics(text)


def _vcf_data(path: Path, _out=None, _opts=None) -> Any:
    text, _ = read_text(path, "")
    return parse_vcf(text)


def register() -> None:
    from .base import reader

    reader("ics", read_ics_doc, label="读取 iCalendar 日历")
    reader("vcf", read_vcf_doc, label="读取 vCard 联系人")
    registry.register("ics", DATA, _ics_data, label="日历 -> 数据对象")
    registry.register("vcf", DATA, _vcf_data, label="联系人 -> 数据对象")
