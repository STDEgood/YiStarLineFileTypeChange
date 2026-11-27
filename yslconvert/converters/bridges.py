"""把文档中间模型 Doc 与表格模型 Dataset 互相桥接。

有了这两条桥，``xlsx -> pdf``、``csv -> docx``、``md -> xlsx`` 这类跨类转换
都不需要单独实现。
"""

from __future__ import annotations

from pathlib import Path

from ..model import Block, Dataset, Doc, Run, TableData
from ..registry import DATASET, DOC, registry


def _doc_to_dataset(doc: Doc, _out, _opts) -> Dataset:
    tables = doc.tables()
    if tables:
        return Dataset(
            [TableData.from_block(block, name=f"Sheet{i + 1}") for i, block in enumerate(tables)]
        )
    # 没有表格时，把每段文本当成一行的单列表格，避免直接报错
    rows = []
    for block in doc.blocks:
        if block.kind in ("heading", "paragraph", "list_item", "quote"):
            text = block.text.strip()
            if text:
                rows.append([text])
    if not rows:
        raise ValueError("文档里没有可以转换成表格的内容")
    return Dataset([TableData(columns=["内容"], rows=rows, name="Sheet1")])


def _dataset_to_doc(dataset: Dataset, _out, _opts) -> Doc:
    return dataset.to_doc()


def register() -> None:
    registry.register(
        DOC,
        DATASET,
        lambda value, out, opts: _doc_to_dataset(value, out, opts),
        label="文档模型 -> 表格模型",
    )
    registry.register(
        DATASET,
        DOC,
        lambda value, out, opts: _dataset_to_doc(value, out, opts),
        label="表格模型 -> 文档模型",
    )
