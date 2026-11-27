"""源代码文件：读取、语法高亮、跨语言结构转换。

本模块把 22 种编程语言当作「文档的一种」来处理，因此源码可以直接转成
Markdown / HTML / PDF / Word / EPUB 等阅读格式（带语法高亮）。

同语言之间是**规范化**（Python 用 ``ast.unparse`` 真正重排代码）；
不同语言之间是**结构骨架转换**：提取类名、方法签名、注释与文档字符串，
按目标语言语法生成骨架，函数体留 TODO —— 这是迁移时可用起点，但不会
凭空翻译业务逻辑（那需要编译器或 AI）。
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

from ..model import Block, Doc, Run, merge_runs
from ..registry import Options
from ..util import read_text, write_text

# --------------------------------------------------------------------------
# 语言定义
# --------------------------------------------------------------------------
C_BASE = (
    "auto bool break case catch char class const constexpr continue default delete do double "
    "else enum extern false float for friend goto if inline int long namespace new operator "
    "private protected public register return short signed sizeof static struct switch "
    "template this throw true try typedef union unsigned using virtual void volatile while nullptr"
)
JAVA_KW = C_BASE + (
    " abstract assert boolean byte extends final finally implements import instanceof interface "
    "native package strictfp super synchronized throws transient"
)
CS_BASE = (
    " abstract as async await base bool break byte case catch char checked class const continue "
    " decimal default delegate do double else enum event explicit extern false finally fixed float "
    " for foreach get goto if implicit in int interface internal is lock long namespace new null "
    " object operator out override params private protected public readonly ref return sbyte "
    " sealed set short sizeof stackalloc static string struct switch this throw true try typeof "
    " uint ulong unchecked unsafe ushort using var virtual void volatile while"
)
JS_BASE = (
    " async await break case catch class const continue debugger default delete do else export "
    " extends false finally for from function get if import in instanceof let new null of return "
    " set static super switch this throw true try typeof undefined var void while with yield "
    " interface type enum implements readonly public private protected declare"
)
PY_BASE = (
    " and as assert async await break class continue def del elif else except False finally for "
    " from global if import in is lambda None nonlocal not or pass raise return True try while "
    " with yield match case self cls print super"
)
GO_BASE = (
    " break case chan const continue default defer else fallthrough for func go goto if import "
    " interface map package range return select struct switch type var nil true false iota "
    " string int int64 float64 bool byte rune error make new len cap append copy delete panic"
)
RS_BASE = (
    " as async await break const continue crate dyn else enum extern false fn for if impl in let "
    " loop match mod move mut pub ref return self Self static struct super trait true type unsafe "
    " use where while String Vec Option Result Some None Ok Err Box"
)
PHP_BASE = (
    " abstract and array as break callable case catch class clone const continue declare default "
    " do echo else elseif empty enddeclare endfor endforeach endif endswitch endwhile eval exit "
    " extends final finally fn for foreach function global goto if implements include instanceof "
    " insteadof interface isset list match namespace new or print private protected public "
    " readonly require return static switch throw trait true false try unset use var while yield null"
)
RB_BASE = (
    " alias and begin break case class def defined do else elsif end ensure false for if in module "
    " next nil not or redo rescue retry return self super then true undef unless until when while "
    " yield require attr_accessor puts lambda proc"
)
KT_BASE = (
    " abstract actual annotation as break by catch class companion const constructor continue "
    " crossinline data delegate do dynamic else enum expect external false final finally for fun "
    " get if import in infix init inline inner interface internal is lateinit noinline null object "
    " open operator out override package private protected public reified return sealed set "
    " super suspend tailrec this throw true try typealias val var vararg when where while"
)
SWIFT_BASE = (
    " associatedtype break case catch class continue default defer deinit do else enum extension "
    " fallthrough false fileprivate for func guard if import in init inout internal is let nil "
    " open operator override private protocol public repeat rethrows return self Self static "
    " struct subscript super switch throw throws true try typealias var where while async await"
)
SQL_KW = (
    " ALTER AND AS ASC BETWEEN BY CASE CAST CHECK COLUMN CONSTRAINT CREATE CROSS DATABASE DEFAULT "
    " DELETE DESC DISTINCT DROP ELSE END EXISTS FOREIGN FROM FULL GROUP HAVING IN INDEX INNER "
    " INSERT INTO IS JOIN KEY LEFT LIKE LIMIT NOT NULL OFFSET ON OR ORDER OUTER PRIMARY REFERENCES "
    " RIGHT ROW SELECT SET TABLE THEN UNION UNIQUE UPDATE USING VALUES VIEW WHEN WHERE WITH"
)
SH_KW = (
    " if then else elif fi for while do done case esac function return in local export readonly "
    " source alias unset shift exit echo cd read set unset trap test eval exec"
)
PS_KW = (
    " begin break catch continue data do dynamicparam else elseif end exit filter finally for foreach "
    " from function if in param process return switch throw trap try until using var while workflow"
)
LUA_KW = (
    " and break do else elseif end false for function goto if in local nil not or repeat return "
    " then true until while self require print pairs ipairs table"
)
SCALA_KW = (
    " abstract case catch class def do else extends false final finally for forSome if implicit "
    " import lazy match new null object override package private protected return sealed super "
    " this throw trait try true type val var while with yield"
)
VB_KW = (
    " AddHandler As Boolean ByRef ByVal Call Case Catch Class Const Continue Declare Default Delegate "
    " Dim DirectCast Do Each Else ElseIf End Enum Erase Error Event Exit False Finally For Friend "
    " Function Get Global GoSub GoTo Handles If Implements Imports In Inherits Interface Is Let Loop "
    " Me Mod Module MustInherit MustOverride MyBase MyClass Namespace New Next Nothing Not Nothing "
    " Object On Option Optional Or Overloads Overridable Overrides ParamArray Partial Private Property "
    " Protected Public RaiseEvent ReadOnly ReDim Rem RemoveHandler Resume Return Select Set Shadows "
    " Shared Static Step Stop Structure Sub SyncLock Then Throw To True Try TryCast TypeOf Unicode "
    " Until Variant Wend While With WithEvents WriteOnly Xor"
)
DART_KW = (
    " abstract as assert async await break case catch class const continue covariant default deferred "
    " do dynamic else enum export extends extension external factory false final finally for Function "
    " get hide if implements import in interface is late library mixin new null on operator part "
    " required rethrow return set show static super switch sync this throw true try typedef var void "
    " while with yield"
)

_COMMENT_C = r"//[^\n]*"
_COMMENT_CB = r"/\*[\s\S]*?\*/"
_COMMENT_HASH = r"#[^\n]*"
_COMMENT_SQL = r"--[^\n]*"
_COMMENT_VB = r"'[^\n]*"
_COMMENT_LUA = r"--\[\[[\s\S]*?\]\]|--[^\n]*"

_STR_C = r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\''
_STR_PY = r'"""(?:\\.|[\s\S])*?"""|\'\'\'(?:\\.|[\s\S])*?\'\'\'|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\''
_STR_JS = r'`(?:\\.|[^`\\])*`|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\''
_STR_SQL = r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\""


@dataclass(frozen=True)
class Lang:
    name: str
    keywords: tuple[str, ...]
    comment: str
    string: str = _STR_C
    line_prefix: str = "//"

    @property
    def keyword_set(self) -> frozenset[str]:
        if self.keywords and isinstance(self.keywords, tuple):
            return frozenset(k for k in self.keywords if k and not k.isspace())
        return frozenset()


def _words(text: str) -> tuple[str, ...]:
    return tuple(word for word in text.split() if word)


LANG_INFO: dict[str, Lang] = {
    "py": Lang("Python", _words(PY_BASE), _COMMENT_HASH, _STR_PY, "#"),
    "java": Lang("Java", _words(JAVA_KW), f"{_COMMENT_C}|{_COMMENT_CB}"),
    "c": Lang("C", _words(C_BASE), f"{_COMMENT_C}|{_COMMENT_CB}"),
    "cpp": Lang("C++", _words(C_BASE), f"{_COMMENT_C}|{_COMMENT_CB}"),
    "h": Lang("C 头文件", _words(C_BASE), f"{_COMMENT_C}|{_COMMENT_CB}"),
    "hpp": Lang("C++ 头文件", _words(C_BASE), f"{_COMMENT_C}|{_COMMENT_CB}"),
    "cs": Lang("C#", _words(CS_BASE), f"{_COMMENT_C}|{_COMMENT_CB}"),
    "js": Lang("JavaScript", _words(JS_BASE), f"{_COMMENT_C}|{_COMMENT_CB}", _STR_JS),
    "ts": Lang("TypeScript", _words(JS_BASE), f"{_COMMENT_C}|{_COMMENT_CB}", _STR_JS),
    "go": Lang("Go", _words(GO_BASE), f"{_COMMENT_C}|{_COMMENT_CB}", _STR_JS),
    "rs": Lang("Rust", _words(RS_BASE), f"{_COMMENT_C}|{_COMMENT_CB}", _STR_JS),
    "php": Lang("PHP", _words(PHP_BASE), f"{_COMMENT_C}|{_COMMENT_CB}|{_COMMENT_HASH}"),
    "rb": Lang("Ruby", _words(RB_BASE), _COMMENT_HASH, _STR_PY, "#"),
    "kt": Lang("Kotlin", _words(KT_BASE), f"{_COMMENT_C}|{_COMMENT_CB}"),
    "swift": Lang("Swift", _words(SWIFT_BASE), f"{_COMMENT_C}|{_COMMENT_CB}"),
    "sql": Lang("SQL", _words(SQL_KW), f"{_COMMENT_SQL}|{_COMMENT_CB}", _STR_SQL, "--"),
    "sh": Lang("Shell", _words(SH_KW), _COMMENT_HASH, _STR_PY, "#"),
    "ps1": Lang("PowerShell", _words(PS_KW), _COMMENT_HASH, _STR_PY, "#"),
    "lua": Lang("Lua", _words(LUA_KW), _COMMENT_LUA, _STR_C, "--"),
    "scala": Lang("Scala", _words(SCALA_KW), f"{_COMMENT_C}|{_COMMENT_CB}"),
    "vb": Lang("Visual Basic", _words(VB_KW), _COMMENT_VB, _STR_C + r"|\"(?:\"\"|[^\"\n])*\"", "'"),
    "dart": Lang("Dart", _words(DART_KW), f"{_COMMENT_C}|{_COMMENT_CB}"),
}

CODE_COLORS = {
    "comment": "#6A737D",
    "string": "#032F62",
    "number": "#005CC5",
    "keyword": "#D73A49",
    "function": "#6F42C1",
    "builtin": "#005CC5",
}
PLAIN_COLOR = "#24292E"


# --------------------------------------------------------------------------
# 语法高亮
# --------------------------------------------------------------------------
def highlight_runs(text: str, lang: str) -> list[Run]:
    """把源码切成带颜色的片段，供 HTML / PDF 渲染。"""
    spec = LANG_INFO.get(lang)
    if spec is None:
        return [Run(text)]
    keyword_set = spec.keyword_set
    pattern = re.compile(
        r"(?P<comment>" + spec.comment + r")"
        r"|(?P<string>" + spec.string + r")"
        r"|(?P<number>\b0[xX][0-9a-fA-F]+\b|\b\d+(?:\.\d+)?(?:[eE][-+]?\d+)?\b)"
        r"|(?P<ident>[A-Za-z_$][\w$]*)"
        r"|(?P<other>[\s\S])"
    )
    runs: list[Run] = []
    for match in pattern.finditer(text):
        kind = match.lastgroup or "other"
        piece = match.group(0)
        if kind == "ident":
            if piece in keyword_set:
                color = CODE_COLORS["keyword"]
            elif _next_is_call(text, match.end()):
                color = CODE_COLORS["function"]
            elif piece[:1].isupper() and len(piece) > 1:
                color = CODE_COLORS["function"]
            else:
                color = ""
        elif kind == "comment":
            color = CODE_COLORS["comment"]
        elif kind == "string":
            color = CODE_COLORS["string"]
        elif kind == "number":
            color = CODE_COLORS["number"]
        else:
            color = ""
        runs.append(Run(piece, color=color))
    return merge_runs([r for r in runs if r.text])


def _next_is_call(text: str, index: int) -> bool:
    rest = text[index:index + 3].lstrip()
    return rest.startswith("(")


# --------------------------------------------------------------------------
# 读取 / 写出
# --------------------------------------------------------------------------
def read_code(path: Path, opts: Options | None = None) -> Doc:
    text, _ = read_text(path, (opts.encoding if opts else "") or "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lang = _ext(path)
    spec = LANG_INFO.get(lang)
    name = spec.name if spec else lang.upper()
    doc = Doc(title=path.name)
    doc.add_heading(path.name, 1)
    lines = text.count("\n") + (0 if text.endswith("\n") else 1)
    doc.add(Block.paragraph(
        f"语言：{name}　行数：{lines}　字符数：{len(text)}　编码：UTF-8"
    ))
    doc.add(Block("code", runs=highlight_runs(text, lang), lang=lang))
    return doc


def write_code(doc: Doc, path: Path, opts: Options) -> None:
    blocks = [b for b in doc.blocks if b.kind == "code"]
    if blocks:
        text = "\n\n".join(b.text.rstrip("\n") for b in blocks)
    else:
        text = doc.plain_text()
    write_text(path, text.rstrip("\n") + "\n", (opts.encoding or "utf-8"))


def _ext(path: Path | str) -> str:
    from .. import formats

    return formats.ext_of(path)


# --------------------------------------------------------------------------
# 结构模型
# --------------------------------------------------------------------------
@dataclass
class FuncDef:
    name: str
    params: list[str] = field(default_factory=list)
    returns: str = ""
    doc: str = ""
    #: 与 params 一一对应的类型标注（可能为空串）
    types: list[str] = field(default_factory=list)


@dataclass
class TypeDef:
    name: str
    kind: str = "class"
    bases: list[str] = field(default_factory=list)
    doc: str = ""
    methods: list[FuncDef] = field(default_factory=list)
    #: 类的字段（名称, 类型）
    fields: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class Unit:
    lang: str
    module_doc: str = ""
    imports: list[str] = field(default_factory=list)
    types: list[TypeDef] = field(default_factory=list)
    funcs: list[FuncDef] = field(default_factory=list)


def parse_unit(text: str, lang: str) -> Unit:
    if lang in ("py", "pyw"):
        return _parse_python(text)
    return _parse_generic(text, lang)


def _parse_python(text: str) -> Unit:
    unit = Unit("py")
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return unit
    unit.module_doc = ast.get_docstring(tree) or ""
    for node in tree.body:
        if isinstance(node, ast.Import):
            unit.imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            unit.imports.append(node.module or "")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            unit.funcs.append(_py_func(node))
        elif isinstance(node, ast.ClassDef):
            type_def = TypeDef(
                name=node.name,
                doc=ast.get_docstring(node) or "",
                bases=[_unparse(base) for base in node.bases],
            )
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    type_def.methods.append(_py_func(child))
                elif isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name):
                    type_def.fields.append(
                        (child.target.id, _unparse(child.annotation) if child.annotation else "")
                    )
            unit.types.append(type_def)
    return unit


def _py_func(node) -> FuncDef:
    args = node.args
    params: list[str] = []
    types: list[str] = []
    for arg in list(getattr(args, "posonlyargs", [])) + list(args.args):
        params.append(arg.arg)
        types.append(_unparse(arg.annotation) if arg.annotation is not None else "")
    if args.vararg:
        params.append("*" + args.vararg.arg)
        types.append("")
    for arg in args.kwonlyargs:
        params.append(arg.arg)
        types.append(_unparse(arg.annotation) if arg.annotation is not None else "")
    if args.kwarg:
        params.append("**" + args.kwarg.arg)
        types.append("")
    returns = _unparse(node.returns) if node.returns is not None else ""
    doc = ast.get_docstring(node) or ""
    return FuncDef(node.name, params, returns, doc, types)


def _unparse(node) -> str:
    try:
        return ast.unparse(node)
    except Exception:  # pragma: no cover - 极老语法
        return ""


_CLASS_RE = re.compile(
    r"^\s*(?:export\s+|public\s+|private\s+|internal\s+|abstract\s+|final\s+|sealed\s+|static\s+|open\s+|data\s+)*"
    r"(?:class|interface|struct|enum|record|trait|object|protocol|extension)\s+([A-Za-z_$][\w$]*)"
    r"(?:\s*[<(]([^>{()]*)[>)]?)?",
    re.M,
)
_FUNC_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|static|final|abstract|virtual|override|inline|async|"
    r"export|default|synchronized|native|internal|open|suspend|const|extern|explicit)\s+)*"
    r"(?:(?P<ret>[A-Za-z_$][\w$<>\[\],.?*&]*)\s+)?"
    r"(?P<name>[A-Za-z_$][\w$]*)\s*\((?P<params>[^()]*)\)\s*"
    r"(?::\s*(?P<colon_ret>[\w<>\[\],.?\s]+?))?\s*(?:\s*const)?\s*(?:\{|=>|throws\b)",
    re.M,
)
_NOT_FUNC = {
    "if", "for", "while", "switch", "catch", "return", "new", "sizeof", "print", "else",
    "foreach", "using", "lock", "typeof", "nameof", "delete", "throw", "super", "this",
    "assert", "synchronized", "do", "try", "finally", "case", "when",
}

_QUALIFIERS = re.compile(
    r"\b(const|volatile|static|final|readonly|unsigned|signed|register|struct|class|typename)\b"
)


def _normalize_type(raw: str) -> str:
    text = _QUALIFIERS.sub(" ", raw or "")
    text = text.replace("&", " ").replace("*", " ").replace("std::", " ").replace("System.", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _split_param(text: str) -> tuple[str, str]:
    """把 "const std::string &title" / "name: str" 拆成 (类型, 名称)。"""
    text = text.strip().split("=")[0].strip()
    if not text:
        return "", ""
    if ":" in text:
        name_part, _, type_part = text.partition(":")
        name_part = name_part.strip().lstrip("*&")
        if re.fullmatch(r"[A-Za-z_$][\w$]*", name_part):
            return type_part.strip(), name_part
    tokens = [token for token in re.split(r"\s+", text.replace("*", " * ").replace("&", " & ")) if token]
    if len(tokens) >= 2:
        name = tokens[-1].lstrip("*&").strip()
        if re.fullmatch(r"[A-Za-z_$][\w$]*", name):
            return " ".join(tokens[:-1]), name
    return "", text.lstrip("*&")


def _parse_generic(text: str, lang: str) -> Unit:
    unit = Unit(lang)
    spans: list[tuple[int, int, TypeDef]] = []
    for match in _CLASS_RE.finditer(text):
        bases = []
        if match.group(2):
            bases = [item.strip() for item in re.split(r"[,\s]+", match.group(2)) if item.strip()]
        type_def = TypeDef(name=match.group(1), bases=bases[:4],
                           doc=_doc_before(text, match.start(), lang))
        spans.append((match.start(), _block_end(text, match.end()), type_def))
        unit.types.append(type_def)

    seen: set[str] = set()
    for match in _FUNC_RE.finditer(text):
        name = match.group("name")
        if name in _NOT_FUNC or name in seen:
            continue
        seen.add(name)
        params: list[str] = []
        types: list[str] = []
        for raw in match.group("params").split(","):
            typ, param_name = _split_param(raw)
            if param_name and param_name not in ("void", "..."):
                params.append(param_name)
                types.append(typ)
        returns = (match.group("ret") or match.group("colon_ret") or "").strip()
        func = FuncDef(name, params, returns, _doc_before(text, match.start(), lang), types)
        owner = _innermost(text, match.start(), spans)
        if owner is not None:
            owner.methods.append(func)
        else:
            unit.funcs.append(func)
    return unit


def _block_end(text: str, from_pos: int) -> int:
    brace = text.find("{", from_pos)
    if brace < 0:
        return from_pos
    depth = 0
    for index in range(brace, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
    return len(text)


def _innermost(text: str, position: int, spans: list[tuple[int, int, TypeDef]]) -> TypeDef | None:
    best: tuple[int, TypeDef] | None = None
    for start, end, type_def in spans:
        if start < position < end:
            if best is None or start > best[0]:
                best = (start, type_def)
    return best[1] if best else None


def _doc_before(text: str, position: int, lang: str) -> str:
    lines = text[:position].rstrip().split("\n")
    collected: list[str] = []
    for line in reversed(lines[-6:]):
        stripped = line.strip()
        if stripped.startswith(("//", "#", "--", "'")):
            collected.append(stripped.lstrip("/#-'\t "))
        elif stripped.startswith(("*", "/*", "*/")):
            collected.append(stripped.strip("*/ \t"))
        else:
            break
    return " ".join(reversed([c for c in collected if c]))[:160]


# --------------------------------------------------------------------------
# 生成骨架
# --------------------------------------------------------------------------
_EMITTERS = ("py", "java", "cpp", "c", "cs", "js", "ts")
_TARGET_NAMES = {
    "py": "Python", "java": "Java", "cpp": "C++", "c": "C", "cs": "C#",
    "js": "JavaScript", "ts": "TypeScript", "go": "Go", "rs": "Rust",
    "php": "PHP", "rb": "Ruby", "kt": "Kotlin", "swift": "Swift", "scala": "Scala",
    "lua": "Lua", "sql": "SQL", "sh": "Shell", "ps1": "PowerShell",
    "vb": "Visual Basic", "dart": "Dart", "h": "C 头文件", "hpp": "C++ 头文件",
}


def convert_code(src: Path, dst: Path, opts: Options) -> None:
    source_lang = _ext(src)
    target_lang = _ext(dst)
    text, _ = read_text(src, opts.encoding or "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if source_lang == target_lang:
        output = normalize_code(text, source_lang)
    else:
        unit = parse_unit(text, source_lang)
        output = emit_code(unit, target_lang)
    write_text(dst, output.rstrip("\n") + "\n", opts.encoding or "utf-8")


def normalize_code(text: str, lang: str) -> str:
    """同语言规范化：Python 真正重排，其他语言做通用清理。"""
    if lang == "py":
        try:
            return ast.unparse(ast.parse(text))
        except SyntaxError:
            pass
    lines = [line.rstrip() for line in text.split("\n")]
    cleaned: list[str] = []
    blank = 0
    for line in lines:
        if line.strip():
            blank = 0
            cleaned.append(line)
        else:
            blank += 1
            if blank <= 2:
                cleaned.append("")
    return "\n".join(cleaned).strip("\n")


def emit_code(unit: Unit, target: str) -> str:
    source_name = _TARGET_NAMES.get(unit.lang, unit.lang.upper())
    if target in _EMITTERS:
        body = _EMITTERS_MAP[target](unit)
    else:
        body = _emit_comment_skeleton(unit, target)
    header = _banner(target, source_name)
    return header + body


def _banner(target: str, source_name: str) -> str:
    prefix = LANG_INFO.get(target, LANG_INFO["py"]).line_prefix
    lines = [
        f"本文件由 YiStarLine 文件格式转换器从 {source_name} 源代码提取结构后生成。",
        "只保留了类 / 函数签名与注释，函数体是占位代码，业务逻辑需要人工补全。",
    ]
    return "\n".join(f"{prefix} {line}" for line in lines) + "\n\n"


def _emit_py(unit: Unit) -> str:
    out: list[str] = []
    if unit.module_doc:
        out.append(f'"""{unit.module_doc}"""\n')
    for name in unit.imports:
        out.append(f"# import {name}" if name else "# import")
    if unit.imports:
        out.append("")
    for func in unit.funcs:
        out.append(_py_func_code(func, 0))
    for type_def in unit.types:
        bases = ", ".join(type_def.bases) if type_def.bases else "object"
        out.append(f"class {type_def.name}({bases}):")
        if type_def.doc:
            out.append(f'    """{type_def.doc}"""')
        if not type_def.methods:
            out.append("    pass")
        for method in type_def.methods:
            out.extend("    " + line for line in _py_func_code(method, 1, in_class=True).split("\n"))
        out.append("")
    return "\n".join(out).strip() + "\n"


def _py_func_code(func: FuncDef, indent: int, in_class: bool = False) -> str:
    pad = "    " * indent
    params = list(func.params)
    if in_class and (not params or params[0] not in ("self", "cls")):
        params.insert(0, "self")
    returns = f" -> {func.returns}" if func.returns else ""
    lines = [f"{pad}def {func.name}({', '.join(params)}){returns}:"]
    if func.doc:
        lines.append(f"{pad}    \"\"\"{func.doc}\"\"\"")
    lines.append(f'{pad}    raise NotImplementedError("TODO: 由 YiStarLine 生成的骨架")')
    return "\n".join(lines)


def _params_without_self(params: Sequence[str]) -> list[str]:
    return [p for p in params if p not in ("self", "cls")]


#: 各目标语言的类型映射
_TYPE_MAP: dict[str, dict[str, str]] = {
    "java": {
        "none": "void", "void": "void", "str": "String", "string": "String",
        "int": "int", "float": "double", "bool": "boolean", "boolean": "boolean",
        "bytes": "byte[]", "object": "Object", "any": "Object", "list": "List<Object>",
        "dict": "Map<String, Object>",
    },
    "cs": {
        "none": "void", "void": "void", "str": "string", "string": "string",
        "int": "int", "float": "double", "bool": "bool", "boolean": "bool",
        "bytes": "byte[]", "object": "object", "any": "object", "list": "List<object>",
        "dict": "Dictionary<string, object>",
    },
    "cpp": {
        "none": "void", "void": "void", "str": "std::string", "string": "std::string",
        "int": "int", "float": "double", "bool": "bool", "boolean": "bool",
        "bytes": "std::string", "object": "void*", "any": "void*",
    },
    "c": {
        "none": "void", "void": "void", "str": "const char*", "string": "const char*",
        "int": "int", "float": "double", "bool": "int", "boolean": "int",
        "object": "void*", "any": "void*",
    },
    "js": {},
}
_GENERIC_FALLBACK = {
    "java": "Object", "cs": "object", "cpp": "auto", "c": "int", "js": "",
}


def _map_type(text: str, style: str) -> str:
    raw = (text or "").strip()
    table = _TYPE_MAP.get(style, {})
    if not raw:
        return _GENERIC_FALLBACK.get(style, "")
    normalized = _normalize_type(raw) or raw
    low = normalized.lower()
    if low in table:
        return table[low]
    generic = re.match(r"^(list|list<|array\[|array<|vector<|set<|set\[)", low)
    if generic:
        inner_raw = re.sub(r"^[^<\[\[\(]*[<\[\(]", "", normalized).rstrip(">)]")
        inner = _map_type(inner_raw, style)
        return {
            "java": f"List<{inner}>", "cs": f"List<{inner}>",
            "cpp": f"std::vector<{inner}>", "c": f"{inner}*", "js": "Array",
        }.get(style, "Object")
    if low.startswith(("dict", "map", "mapping", "dictionary", "hashmap")):
        return {
            "java": "Map<String, Object>", "cs": "Dictionary<string, object>",
            "cpp": "std::map<std::string, void*>", "c": "void*", "js": "Object",
        }.get(style, "Object")
    if low.startswith("optional") and normalized.endswith("]"):
        return _map_type(normalized[normalized.index("[") + 1:-1], style)
    if style == "js":
        return ""
    if re.fullmatch(r"[A-Za-z_][\w.]*", normalized) and normalized[0].isupper():
        return normalized
    return _GENERIC_FALLBACK.get(style, "Object")


def _return_type(func: FuncDef, style: str) -> str:
    mapped = _map_type(func.returns, style)
    if style in ("java", "cs", "c", "cpp") and not mapped:
        return "void"
    return mapped


def _signature(func: FuncDef, style: str) -> str:
    names = _params_without_self(func.params)
    types = func.types if len(func.types) == len(func.params) else [""] * len(func.params)
    kept_types = [t for name, t in zip(func.params, types) if name not in ("self", "cls")]
    parts: list[str] = []
    for name, typ in zip(names, kept_types):
        clean = name.lstrip("*")
        if style == "js":
            parts.append(clean)
        elif style in ("java", "cs"):
            parts.append(f"{_map_type(typ, style) or _GENERIC_FALLBACK[style]} {clean}")
        else:
            parts.append(f"{_map_type(typ, style) or 'auto'} {clean}")
    return ", ".join(parts)


def _emit_java(unit: Unit) -> str:
    out: list[str] = []
    if unit.module_doc:
        out.append(f"/** {unit.module_doc} */")
    out.append("public class ConvertedModule {")
    for func in unit.funcs:
        out.extend(_brace_method(func, "java", 1))
    for type_def in unit.types:
        extends = f" extends {type_def.bases[0]}" if type_def.bases else ""
        out.append(f"    public static class {type_def.name}{extends} {{")
        for name, typ in type_def.fields:
            out.append(f"        public {_map_type(typ, 'java')} {name};")
        for method in type_def.methods:
            out.extend(_brace_method(method, "java", 2, type_def.name))
        out.append("    }")
    out.append("}")
    return "\n".join(out) + "\n"


def _brace_method(func: FuncDef, style: str, indent: int, class_name: str = "") -> list[str]:
    pad = "    " * indent
    is_ctor = (
        bool(class_name)
        and (func.name == "__init__" or func.name == class_name)
        and style in ("java", "cs", "cpp", "js")
    )
    name = class_name if is_ctor else func.name
    signature = _signature(func, style)
    returns = "" if is_ctor else _return_type(func, style)
    modifier = "public " if style in ("java", "cs") and indent > 0 else ""
    prefix = f"{modifier}{returns}".strip()
    declaration = f"{name}({signature})"
    head = pad + (f"{prefix} {declaration}" if prefix else declaration)

    todo = "TODO: 由 YiStarLine 生成的骨架，请补全逻辑"
    if style == "java":
        return [head + " {", f'{pad}    throw new UnsupportedOperationException("{todo}");', f"{pad}}}"]
    if style == "cs":
        return [head + " {", f'{pad}    throw new NotImplementedException("{todo}");', f"{pad}}}"]
    if style == "js":
        return [head + " {", f'{pad}    throw new Error("{todo}");', f"{pad}}}"]
    lines = [head + " {", f"{pad}    // {todo}"]
    if returns and returns != "void":
        lines.append(f"{pad}    return {'nullptr' if returns.endswith('*') else ('{}' if style == 'cpp' else '0')};")
    lines.append(f"{pad}}}")
    return lines


def _emit_cpp(unit: Unit) -> str:
    out: list[str] = []
    for func in unit.funcs:
        out.extend(_brace_method(func, "cpp", 0))
        out.append("")
    for type_def in unit.types:
        bases = f" : public {type_def.bases[0]}" if type_def.bases else ""
        out.append(f"class {type_def.name}{bases} {{")
        out.append("public:")
        for name, typ in type_def.fields:
            out.append(f"    {_map_type(typ, 'cpp') or 'auto'} {name};")
        for method in type_def.methods:
            out.extend(_brace_method(method, "cpp", 1, type_def.name))
        out.append("};")
        out.append("")
    return "\n".join(out).strip() + "\n"


def _emit_c(unit: Unit) -> str:
    out: list[str] = []
    for type_def in unit.types:
        out.append(f"typedef struct {type_def.name} {{")
        for name, typ in type_def.fields:
            out.append(f"    {_map_type(typ, 'c') or 'int'} {name};")
        if not type_def.fields:
            out.append("    int placeholder;")
        out.append(f"}} {type_def.name};")
        out.append("")
    for func in unit.funcs:
        out.extend(_brace_method(func, "c", 0))
        out.append("")
    return "\n".join(out).strip() + "\n"


def _emit_cs(unit: Unit) -> str:
    out = ["public class ConvertedModule", "{"]
    for func in unit.funcs:
        out.extend(_brace_method(func, "cs", 1))
    for type_def in unit.types:
        bases = f" : {type_def.bases[0]}" if type_def.bases else ""
        out.append(f"    public class {type_def.name}{bases}")
        out.append("    {")
        for name, typ in type_def.fields:
            out.append(f"        public {_map_type(typ, 'cs')} {name};")
        for method in type_def.methods:
            out.extend(_brace_method(method, "cs", 2, type_def.name))
        out.append("    }")
    out.append("}")
    return "\n".join(out) + "\n"


def _emit_js(unit: Unit) -> str:
    out: list[str] = []
    for func in unit.funcs:
        out.extend(_brace_method(func, "js", 0))
        out.append("")
    for type_def in unit.types:
        extends = f" extends {type_def.bases[0]}" if type_def.bases else ""
        out.append(f"class {type_def.name}{extends} {{")
        for method in type_def.methods:
            out.extend(_brace_method(method, "js", 1, type_def.name))
        out.append("}")
        out.append("")
    return "\n".join(out).strip() + "\n"


_EMITTERS_MAP = {
    "py": _emit_py,
    "java": _emit_java,
    "cpp": _emit_cpp,
    "hpp": _emit_cpp,
    "c": _emit_c,
    "h": _emit_c,
    "cs": _emit_cs,
    "js": _emit_js,
    "ts": _emit_js,
}


def _emit_comment_skeleton(unit: Unit, target: str) -> str:
    prefix = LANG_INFO.get(target, LANG_INFO["py"]).line_prefix
    lines: list[str] = []
    if unit.module_doc:
        lines.append(f"{prefix} {unit.module_doc}")
        lines.append("")
    for name in unit.imports:
        lines.append(f"{prefix} import {name}")
    if unit.imports:
        lines.append("")
    for func in unit.funcs:
        lines.append(f"{prefix} 函数 {func.name}({', '.join(func.params)})"
                     + (f" -> {func.returns}" if func.returns else ""))
        if func.doc:
            lines.append(f"{prefix}   {func.doc}")
    for type_def in unit.types:
        bases = f"({', '.join(type_def.bases)})" if type_def.bases else ""
        lines.append(f"{prefix} 类 {type_def.name}{bases}")
        if type_def.doc:
            lines.append(f"{prefix}   {type_def.doc}")
        for method in type_def.methods:
            lines.append(f"{prefix}   方法 {method.name}({', '.join(method.params)})"
                         + (f" -> {method.returns}" if method.returns else ""))
    if not lines:
        lines.append(f"{prefix} （源文件中没有解析到类或函数）")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# 注册
# --------------------------------------------------------------------------
def register() -> None:
    from .base import pair_matrix, reader, writer
    from ..registry import registry

    exts = list(LANG_INFO)
    for ext in exts:
        reader(ext, read_code, label=f"读取 {LANG_INFO[ext].name} 源码")
        writer(ext, write_code, label=f"写入 {LANG_INFO[ext].name} 源码")
        registry.register_normalizer(ext, convert_code)
    pair_matrix(exts, exts, convert_code, label="{src} -> {dst} 代码转换")
