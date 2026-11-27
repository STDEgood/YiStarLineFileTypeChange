"""自定义异常。

统一异常层级，方便命令行与图形界面展示友好的中文错误信息。
"""

from __future__ import annotations


class ConverterError(Exception):
    """所有转换相关异常的基类。"""

    def __init__(self, message: str, *, hint: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint

    def __str__(self) -> str:  # pragma: no cover - 仅用于展示
        return self.message


class UnsupportedFormatError(ConverterError):
    """源格式或目标格式不被认识。"""


class ConversionNotSupportedError(ConverterError):
    """两种格式之间没有可用转换路径。"""


class ConverterMissingError(ConverterError):
    """依赖的第三方库或外部程序缺失。"""


class ConversionFailedError(ConverterError):
    """转换过程中出现错误。"""


class InvalidInputError(ConverterError):
    """输入文件不存在、为空或内容无法解析。"""
