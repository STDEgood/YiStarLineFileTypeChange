"""转换注册中心。

转换器注册成图的边：``源格式 -> 目标格式``。格式之外还有几个"虚拟节点"，
它们代表中间模型，从而用少量注册实现大量转换路径：

* ``@doc``     文档中间模型 :class:`yslconvert.model.Doc`
* ``@dataset`` 表格中间模型 :class:`yslconvert.model.Dataset`
* ``@data``    结构化数据（Python 对象）
* ``@image``   图片中间对象

例如 ``xlsx -> pdf`` 会自动规划为 ``xlsx -> @dataset -> @doc -> pdf``。
"""

from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from . import formats

#: 虚拟中间节点
DOC = "@doc"
DATASET = "@dataset"
DATA = "@data"
IMAGE = "@image"
VIRTUAL_NODES = (DOC, DATASET, DATA, IMAGE)

#: 代价模型：让"直接转换"优先于"绕经中间模型"
#: * 两个模型节点之间（纯数据搬运）最便宜
#: * 真实格式 <-> 模型节点 是读写，算半次转换
#: * 真实格式 <-> 真实格式 直转，算一次转换
BRIDGE_COST = 0.1
HALF_COST = 0.45
DIRECT_COST = 0.8


@dataclass
class Options:
    """转换选项，贯穿所有转换器。"""

    quality: int = 85            # JPEG / WebP / PDF 图片质量
    dpi: int = 150               # 图片转 PDF 时使用的 DPI
    encoding: str = ""           # 文本输出编码，空表示 UTF-8（带 BOM 供 Excel）
    delimiter: str = ""          # CSV 分隔符，空表示自动
    page_size: str = "a4"        # 纸张：a4 / a3 / a5 / letter / b5
    font_size: float = 11.0      # 正文字号（pt）
    margin: float = 2.0          # 页边距（厘米）
    font: str = ""               # 字体名，空表示自动
    sheet: str = ""              # 只导出指定工作表
    overwrite: bool = False      # 允许覆盖同名文件
    extra: dict[str, Any] = field(default_factory=dict)

    def get(self, key: str, default: Any = None) -> Any:
        if hasattr(self, key):
            return getattr(self, key)
        return self.extra.get(key, default)

    def merged(self, **changes: Any) -> "Options":
        data = {
            "quality": self.quality,
            "dpi": self.dpi,
            "encoding": self.encoding,
            "delimiter": self.delimiter,
            "page_size": self.page_size,
            "font_size": self.font_size,
            "margin": self.margin,
            "font": self.font,
            "sheet": self.sheet,
            "overwrite": self.overwrite,
            "extra": dict(self.extra),
        }
        data.update(changes)
        return Options(**data)


#: 转换函数签名：``func(源文件, 目标文件, 选项) -> None``
ConverterFunc = Callable[[Path, Path, Options], None]


@dataclass
class Edge:
    src: str
    dst: str
    func: ConverterFunc
    label: str = ""
    cost: float = DIRECT_COST

    @property
    def virtual(self) -> bool:
        return self.src in VIRTUAL_NODES or self.dst in VIRTUAL_NODES

    def describe(self) -> str:
        return self.label or f"{_node_name(self.src)} -> {_node_name(self.dst)}"


def _node_name(node: str) -> str:
    return {
        DOC: "文档模型",
        DATASET: "表格模型",
        DATA: "数据对象",
        IMAGE: "图片对象",
    }.get(node, node.upper())


class Registry:
    """转换图。"""

    def __init__(self) -> None:
        self._edges: dict[tuple[str, str], Edge] = {}
        self._from: dict[str, list[Edge]] = {}
        self._normalizers: dict[str, ConverterFunc] = {}

    # -- 同格式"重新整理" --------------------------------------------------
    def register_normalizer(self, fmt: str, func: ConverterFunc) -> None:
        """登记「同格式重写」函数，例如 Python 代码格式化、JSON 美化。"""
        self._normalizers[formats.normalize(fmt)] = func

    def get_normalizer(self, fmt: str) -> ConverterFunc | None:
        return self._normalizers.get(formats.normalize(fmt))

    # -- 注册 -------------------------------------------------------------
    def register(
        self,
        src: str,
        dst: str,
        func: ConverterFunc,
        *,
        label: str = "",
        cost: float | None = None,
        overwrite: bool = True,
    ) -> None:
        src_key = src if src in VIRTUAL_NODES else formats.normalize(src)
        dst_key = dst if dst in VIRTUAL_NODES else formats.normalize(dst)
        if not src_key or not dst_key or src_key == dst_key:
            return
        key = (src_key, dst_key)
        if key in self._edges and not overwrite:
            return
        if cost is None:
            src_virtual = src_key in VIRTUAL_NODES
            dst_virtual = dst_key in VIRTUAL_NODES
            if src_virtual and dst_virtual:
                cost = BRIDGE_COST
            elif src_virtual or dst_virtual:
                cost = HALF_COST
            else:
                cost = DIRECT_COST
        edge = Edge(src_key, dst_key, func, label=label, cost=cost)
        if key in self._edges:
            old = self._edges[key]
            bucket = self._from.get(old.src, [])
            if old in bucket:
                bucket.remove(old)
        self._edges[key] = edge
        self._from.setdefault(src_key, []).append(edge)

    def register_many(
        self,
        sources: Iterable[str],
        targets: Iterable[str],
        func: ConverterFunc,
        *,
        label: str = "",
    ) -> None:
        for src in sources:
            for dst in targets:
                if formats.normalize(src) != formats.normalize(dst):
                    self.register(src, dst, func, label=label)

    # -- 查询 -------------------------------------------------------------
    def get(self, src: str, dst: str) -> Edge | None:
        key = (formats.normalize(src) if src not in VIRTUAL_NODES else src,
               formats.normalize(dst) if dst not in VIRTUAL_NODES else dst)
        return self._edges.get(key)

    def out_edges(self, node: str) -> list[Edge]:
        return list(self._from.get(node, ()))

    def direct_pairs(self) -> list[tuple[str, str]]:
        return [(e.src, e.dst) for e in self._edges.values() if not e.virtual]

    def find_path(self, src: str, dst: str, max_cost: float = 2.6) -> list[Edge] | None:
        """Dijkstra 求最短转换路径；找不到返回 ``None``。"""
        start = formats.normalize(src) if src not in VIRTUAL_NODES else src
        goal = formats.normalize(dst) if dst not in VIRTUAL_NODES else dst
        if not start or not goal:
            return None
        if start == goal:
            return []
        best: dict[str, float] = {start: 0.0}
        prev: dict[str, Edge] = {}
        counter = itertools.count()
        heap: list[tuple[float, int, str]] = [(0.0, next(counter), start)]
        while heap:
            cost, _, node = heapq.heappop(heap)
            if node == goal:
                break
            if cost > best.get(node, float("inf")) + 1e-9:
                continue
            for edge in self._from.get(node, ()):
                new_cost = cost + edge.cost
                if new_cost > max_cost + 1e-9:
                    continue
                if new_cost < best.get(edge.dst, float("inf")) - 1e-9:
                    best[edge.dst] = new_cost
                    prev[edge.dst] = edge
                    heapq.heappush(heap, (new_cost, next(counter), edge.dst))
        if goal not in prev:
            return None
        path: list[Edge] = []
        node = goal
        while node != start:
            edge = prev[node]
            path.append(edge)
            node = edge.src
        path.reverse()
        return path

    def can_convert(self, src: str, dst: str, max_cost: float = 2.6) -> bool:
        return self.find_path(src, dst, max_cost) is not None

    def find_normalize_path(self, fmt: str) -> list[Edge] | None:
        """同格式转换：找一条「读入模型再写回」的路径，用于重新整理文件。"""
        key = formats.normalize(fmt)
        best_cost = float("inf")
        best: list[Edge] | None = None
        for edge in self._from.get(key, ()):
            if edge.dst not in (DOC, DATASET, DATA):
                continue
            back = self.get(edge.dst, key)
            if back is None:
                continue
            total = edge.cost + back.cost
            if total < best_cost:
                best_cost = total
                best = [edge, back]
        return best

    def targets(self, src: str, max_cost: float = 2.6) -> list[str]:
        """所有可达目标格式（真实格式，不含虚拟节点），按名称排序。"""
        start = formats.normalize(src)
        reachable: set[str] = set()
        best: dict[str, float] = {start: 0.0}
        counter = itertools.count()
        heap: list[tuple[float, int, str]] = [(0.0, next(counter), start)]
        while heap:
            cost, _, node = heapq.heappop(heap)
            if cost > best.get(node, float("inf")) + 1e-9:
                continue
            for edge in self._from.get(node, ()):
                new_cost = cost + edge.cost
                if new_cost > max_cost + 1e-9:
                    continue
                if new_cost < best.get(edge.dst, float("inf")) - 1e-9:
                    best[edge.dst] = new_cost
                    heapq.heappush(heap, (new_cost, next(counter), edge.dst))
        for node in best:
            if node not in VIRTUAL_NODES and node != start:
                reachable.add(node)
        return sorted(reachable, key=lambda e: (formats.family_of(e), e))

    def sources(self, dst: str, max_cost: float = 2.6) -> list[str]:
        """所有能转成 ``dst`` 的来源格式。"""
        target = formats.normalize(dst)
        found = [ext for ext in formats.all_exts() if self.can_convert(ext, target, max_cost)]
        return sorted(found, key=lambda e: (formats.family_of(e), e))

    def describe_path(self, path: list[Edge]) -> str:
        if not path:
            return "无需转换"
        nodes = [path[0].src] + [e.dst for e in path]
        return " -> ".join(_node_name(n) for n in nodes)


#: 全局注册表
registry = Registry()


def converter(src: str, dst: str, *, label: str = "", cost: float | None = None):
    """装饰器：把一个函数注册成 ``src -> dst`` 的转换器。"""

    def wrapper(func: ConverterFunc) -> ConverterFunc:
        registry.register(src, dst, func, label=label, cost=cost)
        return func

    return wrapper


def register_reader(fmt: str, func: ConverterFunc, *, label: str = "") -> None:
    """注册读取器 ``fmt -> @doc``。"""
    registry.register(fmt, DOC, func, label=label or f"读取 {fmt.upper()}")


def register_writer(fmt: str, func: ConverterFunc, *, label: str = "") -> None:
    """注册写入器 ``@doc -> fmt``。"""
    registry.register(DOC, fmt, func, label=label or f"写入 {fmt.upper()}")


def register_table_reader(fmt: str, func: ConverterFunc, *, label: str = "") -> None:
    registry.register(fmt, DATASET, func, label=label or f"读取 {fmt.upper()} 表格")


def register_table_writer(fmt: str, func: ConverterFunc, *, label: str = "") -> None:
    registry.register(DATASET, fmt, func, label=label or f"写入 {fmt.upper()} 表格")
