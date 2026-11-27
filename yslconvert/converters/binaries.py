"""可执行文件与安装包：EXE / DLL / APK / IPA / JAR / AAB。

这些格式没法"翻译"成文档内容，但可以给出**结构化分析报告**（架构、依赖、
权限、版本……），报告本身是文档模型，因此能再转成 PDF / Word / Markdown / JSON / Excel。

* ``exe`` / ``dll``：解析 PE 头、节区表、导入表（依赖的 DLL）
* ``apk``：解析 ZIP 结构 + 二进制 AndroidManifest.xml（AXML）
* ``ipa``：解析 ZIP + Info.plist
* ``jar`` / ``aab``：解析 ZIP + MANIFEST.MF
"""

from __future__ import annotations

import datetime as dt
import io
import plistlib
import re
import struct
import zipfile
from pathlib import Path
from typing import Any

from ..model import Block, Doc
from ..registry import DATA, DOC, Options, registry
from ..util import file_size, human_size

_MACHINE = {
    0x014C: "x86 (32 位)", 0x8664: "x64 (64 位)", 0x01C0: "ARM",
    0x01C4: "ARMv7", 0xAA64: "ARM64", 0x0200: "Itanium", 0x0EBC: "EFI",
}
_SUBSYSTEM = {
    1: "Native", 2: "Windows GUI", 3: "Windows 控制台", 5: "OS/2 控制台",
    7: "POSIX 控制台", 9: "Windows CE", 10: "EFI 应用", 11: "EFI 驱动",
    14: "Xbox", 16: "Windows 引导应用",
}


# --------------------------------------------------------------------------
# PE（exe / dll）
# --------------------------------------------------------------------------
def parse_pe(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise ValueError("不是有效的 Windows 可执行文件（缺少 MZ 头）")
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if e_lfanew + 24 > len(data) or data[e_lfanew:e_lfanew + 4] != b"PE\0\0":
        raise ValueError("不是有效的 PE 文件（缺少 PE 签名）")
    coff = e_lfanew + 4
    machine, section_count, timestamp, _, _, opt_size, characteristics = struct.unpack_from(
        "<HHIIIHH", data, coff
    )
    opt = coff + 20
    magic = struct.unpack_from("<H", data, opt)[0] if opt + 2 <= len(data) else 0
    pe32_plus = magic == 0x20B
    if magic not in (0x10B, 0x20B):
        raise ValueError("无法识别的 PE 可选头")
    entry = struct.unpack_from("<I", data, opt + 16)[0]
    image_base = struct.unpack_from("<Q" if pe32_plus else "<I", data, opt + (24 if pe32_plus else 28))[0]
    subsystem = struct.unpack_from("<H", data, opt + 68)[0]
    is_dll = bool(characteristics & 0x2000)
    dir_offset = opt + (112 if pe32_plus else 96)
    directories: list[tuple[int, int]] = []
    try:
        count = struct.unpack_from("<I", data, dir_offset - 4)[0]
        for index in range(min(count, 16)):
            directories.append(struct.unpack_from("<II", data, dir_offset + index * 8))
    except struct.error:
        pass

    sections: list[list[str]] = []
    section_headers: list[tuple[int, int, int]] = []
    sec_pos = opt + opt_size
    for index in range(min(section_count, 96)):
        base = sec_pos + index * 40
        if base + 40 > len(data):
            break
        raw_name = data[base:base + 8].rstrip(b"\0").decode("latin-1")
        virtual_size, virtual_address, raw_size, raw_pointer = struct.unpack_from("<IIII", data, base + 8)
        chars = struct.unpack_from("<I", data, base + 36)[0]
        flags = "".join(
            letter for letter, mask in (("R", 0x40000000), ("W", 0x80000000), ("X", 0x20000000))
            if chars & mask
        )
        sections.append([raw_name or "(无名)", _hex(virtual_size), _hex(raw_size), flags or "-"])
        section_headers.append((virtual_address, virtual_size or raw_size, raw_pointer))

    imports: list[str] = []
    if len(directories) > 1 and directories[1][0]:
        try:
            imports = _read_imports(data, directories[1][0], section_headers)
        except Exception:
            imports = []

    is_dotnet = len(directories) > 14 and directories[14][1] > 0
    created = ""
    if 0 < timestamp < 4102444800:
        created = dt.datetime.fromtimestamp(timestamp, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    info: dict[str, Any] = {
        "文件类型": ("动态链接库 (DLL)" if is_dll else "可执行程序 (EXE)"),
        "PE 格式": "PE32+（64 位）" if pe32_plus else "PE32（32 位）",
        "目标架构": _MACHINE.get(machine, f"未知 (0x{machine:04X})"),
        "子系统": _SUBSYSTEM.get(subsystem, f"未知 ({subsystem})"),
        "入口地址": _hex(entry),
        "镜像基址": _hex(image_base),
        "编译时间": created or "未知",
        ".NET 程序": "是" if is_dotnet else "否",
        "节区数量": section_count,
        "文件大小": human_size(file_size(path)),
    }
    if sections:
        info["节区表"] = [["名称", "虚拟大小", "原始大小", "权限"]] + sections
    if imports:
        info["依赖的 DLL"] = imports
    return info


def _hex(value: int) -> str:
    return f"0x{value:X}"


def _rva_to_offset(rva: int, sections: list[tuple[int, int, int]]) -> int | None:
    for virtual_address, size, pointer in sections:
        if virtual_address <= rva < virtual_address + max(size, 1):
            return pointer + (rva - virtual_address)
    return None


def _read_imports(data: bytes, rva: int, sections: list[tuple[int, int, int]]) -> list[str]:
    offset = _rva_to_offset(rva, sections)
    if offset is None:
        return []
    names: list[str] = []
    for index in range(256):
        base = offset + index * 20
        if base + 20 > len(data):
            break
        entry = struct.unpack_from("<IIIII", data, base)
        if not any(entry):
            break
        name_rva = entry[3]
        if not name_rva:
            continue
        name_offset = _rva_to_offset(name_rva, sections)
        if name_offset is None:
            continue
        end = data.find(b"\0", name_offset)
        if end < 0:
            continue
        names.append(data[name_offset:end].decode("latin-1", "replace"))
    return names


# --------------------------------------------------------------------------
# AXML（二进制 AndroidManifest.xml）
# --------------------------------------------------------------------------
_ATTR_IDS = {
    0x01010003: "name", 0x01010001: "label", 0x01010002: "icon",
    0x0101021B: "versionName", 0x0101021C: "versionCode",
    0x0101020C: "minSdkVersion", 0x01010270: "targetSdkVersion",
    0x01010010: "permission", 0x01010000: "theme",
    0x0101000F: "debuggable", 0x0101000E: "enabled", 0x01010018: "exported",
}


def parse_axml(data: bytes) -> list[dict[str, Any]]:
    """解析二进制 XML，返回元素列表（含层级与属性）。"""
    if len(data) < 8:
        raise ValueError("AXML 数据太短")
    file_type, header_size, file_size = struct.unpack_from("<HHI", data, 0)
    if file_type != 0x0003:
        raise ValueError("不是 Android 二进制 XML")
    strings: list[str] = []
    resource_ids: list[int] = []
    events: list[dict[str, Any]] = []
    stack: list[dict[str, Any]] = []
    pos = header_size
    limit = min(file_size or len(data), len(data))
    while pos + 8 <= limit:
        chunk_type, chunk_header, chunk_size = struct.unpack_from("<HHI", data, pos)
        if chunk_size < 8:
            break
        chunk = data[pos:pos + chunk_size]
        if chunk_type == 0x0001:
            strings, resource_ids = _parse_string_pool(chunk)
        elif chunk_type == 0x0102:
            element = _parse_start_element(chunk, strings, resource_ids)
            if element:
                element["depth"] = len(stack)
                events.append(element)
                stack.append(element)
        elif chunk_type == 0x0103:
            if stack:
                stack.pop()
        pos += chunk_size
    return events


def _parse_string_pool(chunk: bytes) -> tuple[list[str], list[int]]:
    header_size, = struct.unpack_from("<H", chunk, 2)
    string_count, style_count, flags, strings_start, _styles_start = struct.unpack_from(
        "<IIIII", chunk, 8
    )
    utf8 = bool(flags & 0x100)
    offsets = [struct.unpack_from("<I", chunk, 28 + index * 4)[0] for index in range(string_count)]
    base = strings_start or header_size
    strings: list[str] = []
    for offset in offsets:
        start = base + offset
        try:
            if utf8:
                length, cursor = _read_len8(chunk, start)
                _byte_len, cursor = _read_len8(chunk, cursor)
                strings.append(chunk[cursor:cursor + length].decode("utf-8", "replace"))
            else:
                length, cursor = _read_len16(chunk, start)
                strings.append(chunk[cursor:cursor + length * 2].decode("utf-16-le", "replace"))
        except Exception:
            strings.append("")
    return strings, []


def _read_len8(data: bytes, pos: int) -> tuple[int, int]:
    value = data[pos]
    pos += 1
    if value & 0x80:
        return ((value & 0x7F) << 8) | data[pos], pos + 1
    return value, pos


def _read_len16(data: bytes, pos: int) -> tuple[int, int]:
    value = struct.unpack_from("<H", data, pos)[0]
    pos += 2
    if value & 0x8000:
        low = struct.unpack_from("<H", data, pos)[0]
        return ((value & 0x7FFF) << 16) | low, pos + 2
    return value, pos


def _parse_start_element(chunk: bytes, strings: list[str], _ids: list[int]) -> dict[str, Any] | None:
    try:
        name_index = struct.unpack_from("<I", chunk, 20)[0]
        name = strings[name_index] if name_index < len(strings) else ""
        attr_start, attr_size, attr_count = struct.unpack_from("<HHH", chunk, 24)
    except struct.error:
        return None
    attrs: dict[str, str] = {}
    base = 36
    for index in range(min(attr_count, 128)):
        offset = base + index * (attr_size or 20)
        if offset + 20 > len(chunk):
            break
        ns_index, attr_name_index, raw_index = struct.unpack_from("<III", chunk, offset)
        data_type = chunk[offset + 15]
        value_data = struct.unpack_from("<I", chunk, offset + 16)[0]
        attr_name = strings[attr_name_index] if attr_name_index < len(strings) else ""
        if not attr_name:
            attr_name = f"attr{index}"
        if raw_index >= 0 and raw_index < len(strings):
            value = strings[raw_index]
        elif data_type == 0x03 and value_data < len(strings):
            value = strings[value_data]
        elif data_type in (0x10, 0x11):
            value = str(value_data if value_data < 0x80000000 else value_data - 0x100000000)
        elif data_type == 0x12:
            value = "true" if value_data else "false"
        elif data_type == 0x01:
            value = f"@0x{value_data:08X}"
        else:
            value = str(value_data)
        attrs[attr_name] = value
    return {"tag": name, "attrs": attrs}


# --------------------------------------------------------------------------
# APK / IPA / JAR / AAB
# --------------------------------------------------------------------------
def parse_apk(path: Path) -> dict[str, Any]:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        info: dict[str, Any] = {
            "包格式": "Android 应用包 (APK)",
            "文件大小": human_size(file_size(path)),
            "压缩包条目": len(names),
            "DEX 文件数": sum(1 for n in names if n.endswith(".dex")),
            "资源文件数": sum(1 for n in names if n.startswith("res/")),
            "原生库架构": sorted({n.split("/")[1] for n in names if n.startswith("lib/") and n.count("/") > 1}),
            "签名文件": [n for n in names if n.startswith("META-INF/") and n.upper().endswith((".RSA", ".DSA", ".EC", ".SF"))],
        }
        if "AndroidManifest.xml" in names:
            try:
                manifest = _manifest_summary(archive.read("AndroidManifest.xml"))
                info.update(manifest)
            except Exception as exc:
                info["清单解析"] = f"未能解析（{exc}）"
    return info


def _manifest_summary(data: bytes) -> dict[str, Any]:
    if data[:2] != b"\x03\x00":
        text = data.decode("utf-8", "replace")
        result: dict[str, Any] = {"清单格式": "明文 XML"}
        for key in ("package", "versionName", "versionCode"):
            match = re.search(rf'{key}="([^"]+)"', text)
            if match:
                result[key] = match.group(1)
        result["权限"] = re.findall(r'uses-permission[^>]*name="([^"]+)"', text)
        return result
    events = parse_axml(data)
    result: dict[str, Any] = {"清单格式": "二进制 AXML"}
    permissions: list[str] = []
    activities: list[str] = []
    for event in events:
        tag = event["tag"]
        attrs = event["attrs"]
        if tag == "manifest":
            for key in ("package", "versionName", "versionCode"):
                if key in attrs:
                    result[key] = attrs[key]
        elif tag == "uses-sdk":
            if "minSdkVersion" in attrs:
                result["最低 SDK"] = attrs["minSdkVersion"]
            if "targetSdkVersion" in attrs:
                result["目标 SDK"] = attrs["targetSdkVersion"]
        elif tag in ("uses-permission", "uses-permission-sdk-23"):
            if attrs.get("name"):
                permissions.append(attrs["name"])
        elif tag in ("activity", "service", "receiver", "provider"):
            name = attrs.get("name", "")
            if name:
                activities.append(f"{tag}: {name}")
        elif tag == "application":
            if attrs.get("debuggable") == "true":
                result["可调试"] = "是（存在安全风险）"
            if attrs.get("label"):
                result["应用名称"] = attrs["label"]
    if permissions:
        result["权限"] = sorted(set(permissions))
        result["权限数量"] = len(set(permissions))
    if activities:
        result["组件"] = activities[:40]
        result["组件数量"] = len(activities)
    return result


def parse_ipa(path: Path) -> dict[str, Any]:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        info: dict[str, Any] = {
            "包格式": "iOS 应用包 (IPA)",
            "文件大小": human_size(file_size(path)),
            "压缩包条目": len(names),
        }
        plist_name = next(
            (n for n in names if n.startswith("Payload/") and n.endswith(".app/Info.plist")),
            "",
        )
        if not plist_name:
            raise ValueError("IPA 里找不到 Payload/*.app/Info.plist")
        plist = plistlib.loads(archive.read(plist_name))
        family = plist.get("UIDeviceFamily") or []
        devices = {1: "iPhone", 2: "iPad", 3: "Apple TV", 6: "Apple Watch"}
        info.update({
            "应用标识": plist.get("CFBundleIdentifier", ""),
            "应用名称": plist.get("CFBundleDisplayName") or plist.get("CFBundleName", ""),
            "版本号": plist.get("CFBundleShortVersionString", ""),
            "构建号": plist.get("CFBundleVersion", ""),
            "最低系统": plist.get("MinimumOSVersion", ""),
            "可执行文件": plist.get("CFBundleExecutable", ""),
            "支持设备": "、".join(devices.get(int(f), str(f)) for f in family) or "未知",
            "SDK 版本": plist.get("DTSDKName", ""),
            "URL Schemes": list((plist.get("CFBundleURLTypes") or [{}])[0].get("CFBundleURLSchemes", [])),
            "框架": sorted({n.split("/")[2][:-4] for n in names
                            if n.startswith("Payload/") and n.count("/") > 2 and n.endswith(".dylib")})[:20],
        })
    return info


def parse_jar(path: Path) -> dict[str, Any]:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        info: dict[str, Any] = {
            "包格式": "Java 归档包 (JAR)",
            "文件大小": human_size(file_size(path)),
            "压缩包条目": len(names),
            "类文件数": sum(1 for n in names if n.endswith(".class")),
        }
        if "META-INF/MANIFEST.MF" in names:
            text = archive.read("META-INF/MANIFEST.MF").decode("utf-8", "replace")
            entries: dict[str, str] = {}
            for line in text.splitlines():
                if line.startswith(" ") and entries:
                    continue
                if ": " in line:
                    key, _, value = line.partition(": ")
                    entries[key.strip()] = value.strip()
            for key, label in (("Main-Class", "主类"), ("Implementation-Version", "版本"),
                              ("Implementation-Title", "名称"), ("Created-By", "构建工具")):
                if key in entries:
                    info[label] = entries[key]
    return info


def parse_package(path: Path, opts: Options | None = None) -> dict[str, Any]:
    ext = _ext(path)
    if ext in ("exe", "dll"):
        return parse_pe(path)
    if ext == "apk":
        return parse_apk(path)
    if ext == "ipa":
        return parse_ipa(path)
    if ext in ("jar", "aab"):
        return parse_jar(path)
    raise ValueError(f"不支持的安装包类型 .{ext}")


def _ext(path: Path | str) -> str:
    from .. import formats

    return formats.ext_of(path)


# --------------------------------------------------------------------------
# 报告
# --------------------------------------------------------------------------
def info_to_doc(info: dict[str, Any], title: str) -> Doc:
    doc = Doc(title=title)
    doc.add(Block.heading(title, 1))
    doc.add_heading("基本信息", 2)
    scalars = [(k, v) for k, v in info.items() if not isinstance(v, (list, dict))]
    doc.add(Block.table([["项目", "值"]] + [[k, str(v)] for k, v in scalars]))
    for key, value in info.items():
        if isinstance(value, list) and value and isinstance(value[0], list):
            doc.add(Block.heading(key, 2))
            doc.add(Block.table(value))
        elif isinstance(value, list):
            doc.add(Block.heading(key, 2))
            if value:
                for item in value:
                    doc.add(Block.list_item(str(item)))
            else:
                doc.add(Block.paragraph("（无）"))
        elif isinstance(value, dict):
            doc.add(Block.heading(key, 2))
            doc.add(Block.table([["项目", "值"]] + [[k, str(v)] for k, v in value.items()]))
    return doc


def _report_reader(ext: str, label: str):
    def read(path: Path, _out=None, _opts=None) -> Doc:
        info = parse_package(path)
        return info_to_doc(info, path.name)

    return read


def _package_to_data(path: Path, _out=None, _opts=None) -> Any:
    return parse_package(path)


def repackage_zip(src: Path, dst: Path, opts: Options) -> None:
    """把安装包原样重打包成标准 ZIP（等价于解压后重新压缩）。"""
    with zipfile.ZipFile(src) as source, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as target:
        for item in source.infolist():
            if item.is_dir():
                continue
            target.writestr(item.filename, source.read(item))


# --------------------------------------------------------------------------
# 注册
# --------------------------------------------------------------------------
def register() -> None:
    from .base import direct

    labels = {
        "exe": "Windows 程序", "dll": "Windows 动态库", "apk": "Android 安装包",
        "ipa": "iOS 安装包", "jar": "Java 归档包", "aab": "Android App Bundle",
    }
    for ext, label in labels.items():
        registry.register(ext, DOC, _report_reader(ext, label), label=f"分析 {label}")
        registry.register(
            ext, DATA,
            lambda value, _out, opts, _e=ext: parse_package(value),
            label=f"{label} -> 数据对象",
        )
    for ext in ("apk", "ipa", "jar", "aab", "apkproj", "ipaproj"):
        direct(ext, "zip", repackage_zip, label=f"{ext.upper()} -> ZIP")
