"""命令行界面。

用法示例::

    python main.py 报告.docx -t pdf
    python main.py a.md b.md c.md -t docx -o 输出目录
    python main.py 图片.png -t pdf -o 结果.pdf
    python main.py list
    python main.py list --from md
    python main.py info 图片.png
    python main.py gui
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from . import __version__, formats, runner
from .errors import ConverterError
from .registry import Options
from .util import human_size, pad, replace_ext

_OPTION_FIELDS = (
    "quality",
    "encoding",
    "delimiter",
    "page_size",
    "font_size",
    "margin",
    "sheet",
    "font",
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="YiStarLine 文件格式转换器 —— 文档、表格、图片、数据、压缩包等格式互转",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python main.py 报告.docx -t pdf\n"
            "  python main.py *.md -t docx -o 输出\n"
            "  python main.py 照片.png -t pdf -o 照片.pdf\n"
            "  python main.py list --from md\n"
            "  python main.py gui\n"
        ),
    )
    parser.add_argument(
        "-v", "--version", action="version",
        version=f"YiStarLine 文件格式转换器 {__version__}",
    )
    sub = parser.add_subparsers(dest="command")

    convert = sub.add_parser("convert", help="转换文件（默认命令）")
    convert.add_argument("files", nargs="+", help="要转换的文件")
    convert.add_argument("-t", "--to", default="", help="目标格式，如 pdf / docx / png / json")
    convert.add_argument(
        "-o", "--out", default="",
        help="输出目录；若以已知格式后缀结尾则视为输出文件名（仅单个源文件时有效）",
    )
    convert.add_argument("-Q", "--quality", type=int, default=85, help="图片/PDF 质量 1-100（默认 85）")
    convert.add_argument("-e", "--encoding", default="", help="输出文本编码（默认 UTF-8）")
    convert.add_argument("--delimiter", default="", help="CSV 分隔符，例如 , ; 或 \\t")
    convert.add_argument("--page-size", default="a4", help="纸张 a4/a3/a5/b5/letter（默认 a4）")
    convert.add_argument("--font-size", type=float, default=11.0, help="正文字号 pt（默认 11）")
    convert.add_argument("--margin", type=float, default=2.0, help="页边距 cm（默认 2.0）")
    convert.add_argument("--sheet", default="", help="只转换指定的工作表")
    convert.add_argument("-f", "--force", action="store_true", help="允许覆盖同名文件")
    convert.add_argument("-n", "--dry-run", action="store_true", help="只显示转换方案，不写入文件")
    convert.add_argument("-q", "--quiet", action="store_true", help="精简输出")

    listing = sub.add_parser("list", help="列出支持的格式与转换能力")
    listing.add_argument("--from", dest="from_ext", default="", help="查看某个格式能转成什么")
    listing.add_argument("--to", dest="to_ext", default="", help="查看什么格式能转成它")
    listing.add_argument("--all", action="store_true", help="显示全部格式说明")

    info = sub.add_parser("info", help="查看文件信息与可用转换目标")
    info.add_argument("files", nargs="+", help="文件路径")

    account = sub.add_parser("account", help="查看 / 登录 YiStarLine Account")
    account.add_argument("--login", action="store_true", help="用用户名密码登录（交互输入）")
    account.add_argument("--browser", action="store_true", help="用浏览器授权登录（推荐，需要回调地址已登记）")
    account.add_argument("--logout", action="store_true", help="退出登录并作废令牌")
    account.add_argument("--app-id", default="", help="应用 ID（ylc_…）")
    account.add_argument("--app-secret", default="", help="应用密钥（ylsec_…）")
    account.add_argument("--username", default="", help="账号用户名")
    account.add_argument("--password", default="", help="账号密码（不填则交互输入）")

    gui = sub.add_parser("gui", help="打开图形界面")
    gui.add_argument("files", nargs="*", help="启动时预先加入的文件")
    return parser


def options_from_args(args: argparse.Namespace) -> Options:
    values = {}
    for key in _OPTION_FIELDS:
        value = getattr(args, key, None)
        if value not in (None, ""):
            values[key] = value
    values["quality"] = max(1, min(100, int(values.get("quality", 85))))
    values.setdefault("page_size", "a4")
    values.setdefault("font_size", 11.0)
    values.setdefault("margin", 2.0)
    return Options(overwrite=bool(getattr(args, "force", False)), **values)


# --------------------------------------------------------------------------
# 子命令
# --------------------------------------------------------------------------
def cmd_convert(args: argparse.Namespace) -> int:
    files = [Path(item) for item in args.files]
    out = Path(args.out) if args.out else None
    to = formats.normalize(args.to) if args.to else ""

    # -o 指定的是「文件」还是「目录」？
    out_is_file = False
    if out is not None and len(files) == 1:
        suffix = formats.ext_of(out.name)
        if suffix and formats.get(suffix) and not out.is_dir():
            out_is_file = True
            if not to:
                to = suffix

    if not to:
        print("请用 -t 指定目标格式（例如 -t pdf），或让 -o 指向带后缀的文件名。", file=sys.stderr)
        return 2
    if not formats.get(to):
        print(f"不认识的目标格式：.{to}\n用 `python main.py list` 查看所有支持的格式。", file=sys.stderr)
        return 2
    if out_is_file and out is not None and not out.parent.exists():
        print(f"输出目录不存在：{out.parent}", file=sys.stderr)
        return 2

    opts = options_from_args(args)
    failures = 0
    started = time.time()
    for index, path in enumerate(files, start=1):
        prefix = f"[{index}/{len(files)}] " if len(files) > 1 else ""
        if args.dry_run:
            try:
                src_ext = runner.detect(path)
                route = runner.plan(src_ext, to)
                print(f"{prefix}{path.name}: {src_ext.upper()} -> {to.upper()}　{_route_text(route)}")
            except ConverterError as exc:
                failures += 1
                print(f"{prefix}{path.name}: 无法转换 —— {exc}", file=sys.stderr)
            continue
        destination = out if out_is_file else (out / replace_ext(path, to).name if out else None)
        result = runner.safe_convert(path, target=destination, to=to, options=opts)
        if result.ok:
            print(
                f"{prefix}成功  {path.name} -> {result.target.name}"
                f"  ({human_size(result.target_size)}, {result.elapsed:.2f}s)"
            )
            if not args.quiet:
                print(f"       {result.route}")
                print(f"       {result.target}")
        else:
            failures += 1
            print(f"{prefix}失败  {path.name}: {result.error}", file=sys.stderr)
            if result.hint:
                print(f"       提示: {result.hint}", file=sys.stderr)
    if len(files) > 1:
        print(
            f"\n共 {len(files)} 个文件：成功 {len(files) - failures}，失败 {failures}，"
            f"用时 {time.time() - started:.2f}s"
        )
    return 0 if failures == 0 else 1


def _route_text(route) -> str:
    if not route:
        return "无需转换"
    from .registry import VIRTUAL_NODES

    names = []
    for node in [route[0].src] + [edge.dst for edge in route]:
        if node in VIRTUAL_NODES:
            names.append({"@doc": "文档模型", "@dataset": "表格模型", "@data": "数据对象",
                          "@image": "图片对象"}.get(node, node))
        else:
            names.append(node.upper())
    return " -> ".join(names)


def cmd_list(args: argparse.Namespace) -> int:
    if args.from_ext:
        source = formats.normalize(args.from_ext)
        if not formats.get(source):
            print(f"不认识的格式：{args.from_ext}", file=sys.stderr)
            return 2
        targets = runner.supported_targets(source)
        fmt = formats.get(source)
        print(f"{fmt.label} 可以转换为 {len(targets)} 种格式：\n")
        _print_grouped(targets)
        return 0
    if args.to_ext:
        target = formats.normalize(args.to_ext)
        if not formats.get(target):
            print(f"不认识的格式：{args.to_ext}", file=sys.stderr)
            return 2
        sources = runner.supported_sources(target)
        fmt = formats.get(target)
        print(f"可以转换为 {fmt.label} 的来源格式共 {len(sources)} 种：\n")
        _print_grouped(sources)
        return 0

    print(f"YiStarLine 文件格式转换器 {__version__}")
    print(f"已注册转换路径 {len(runner.registry.direct_pairs())} 条\n")
    for family, items in runner.formats_by_family().items():
        name = formats.FAMILY_NAMES.get(family, family)
        exts = [item.ext for item in items]
        sample = "  ".join(f".{ext}" for ext in exts[:14])
        more = f"  …等 {len(exts)} 种" if len(exts) > 14 else ""
        print(f"{name}\n  {sample}{more}")
    print("\n用 `list --from md` 查看某个格式能转成什么；`list --all` 查看全部格式说明。")
    if not runner.registry.can_convert("mp3", "wav"):
        print("提示：音视频转换需要系统里安装 ffmpeg，当前未检测到。")
    if args.all:
        print()
        for ext in formats.all_exts():
            fmt = formats.FORMATS[ext]
            print(f"  {('.' + ext):10s} {pad(fmt.name, 18)} {fmt.note}")
    missing = runner.dependency_report()
    if missing:
        print("\n以下模块未启用：")
        for name, reason in missing.items():
            print(f"  - {name}: {reason}")
    return 0


def _print_grouped(exts: list[str]) -> None:
    grouped: dict[str, list[str]] = {}
    for ext in exts:
        grouped.setdefault(formats.family_of(ext), []).append(ext)
    for family, items in grouped.items():
        name = formats.FAMILY_NAMES.get(family, family)
        print(f"{name}: " + "  ".join(f".{ext}" for ext in items))
    print()


def cmd_info(args: argparse.Namespace) -> int:
    code = 0
    for item in args.files:
        path = Path(item)
        if not path.exists():
            print(f"文件不存在：{path}", file=sys.stderr)
            code = 1
            continue
        print(f"文件  {path}")
        print(f"  大小    {human_size(path.stat().st_size)}")
        try:
            ext = runner.detect(path)
        except ConverterError as exc:
            print(f"  格式    无法识别（{exc}）\n")
            code = 1
            continue
        fmt = formats.get(ext)
        if fmt:
            print(f"  格式    {fmt.name} (.{ext})　{fmt.family_name}")
        else:
            print(f"  格式    .{ext}")
        targets = runner.supported_targets(ext)
        print(f"  可转出  {len(targets)} 种：{' '.join('.' + t for t in targets[:20])}"
              f"{' …' if len(targets) > 20 else ''}")
        print()
    return code


def cmd_account(args: argparse.Namespace) -> int:
    from . import account as account_mod

    acc = account_mod.load_account()
    if args.logout:
        if not acc.logged_in:
            print("当前没有登录。")
            return 0
        account_mod.logout(acc)
        print("已退出登录，访问令牌已作废。")
        return 0

    if args.login or args.browser:
        import getpass

        if args.app_id:
            acc.app_id = args.app_id
        if args.app_secret:
            acc.app_secret = args.app_secret

        if args.browser:
            print("本程序的回调地址（内置应用已登记）：")
            for url in account_mod.callback_urls():
                print("   ", url)
            print("正在打开浏览器授权页，完成确认后会自动回到命令行…")

            def show_url(url: str) -> None:
                print(f"如果浏览器没有自动打开，请手动访问：\n    {url}")

            try:
                account_mod.browser_login(acc, on_url=show_url)
            except account_mod.AccountError as exc:
                print(f"登录失败：{exc.message}", file=sys.stderr)
                if exc.hint:
                    print(f"提示：{exc.hint}", file=sys.stderr)
                return 1
            print(f"登录成功：{acc.name}（@{acc.username}）")
            return 0

        if not acc.app_secret:
            print("密码登录需要应用密钥（程序内置了一份，可用 --app-secret 覆盖）")
            return 2
        try:
            username = args.username or input("用户名: ").strip()
            password = args.password or getpass.getpass("密码: ")
        except (EOFError, KeyboardInterrupt):
            print("\n没有读到输入。请在命令行里补上 --username 和 --password，例如：", file=sys.stderr)
            print("    YiStarLine转换器.exe account --login --username 你的用户名 --password 你的密码",
                  file=sys.stderr)
            return 2
        try:
            account_mod.login(acc, username, password)
        except account_mod.AccountError as exc:
            print(f"登录失败：{exc.message}", file=sys.stderr)
            if exc.hint:
                print(f"提示：{exc.hint}", file=sys.stderr)
            return 1
        print(f"登录成功：{acc.name}（@{acc.username}）")
        return 0

    print("YiStarLine Account")
    print(f"  服务      {acc.base_url or '未连接'}"
          + ("（正常）" if acc.service_ok else "（未检测到）"))
    print(f"  安装目录  {acc.install or '未找到'}")
    print(f"  会话文件  {account_mod.session_path()}")
    if acc.logged_in:
        print(f"  状态      已登录")
        print(f"  用户      {acc.name}（@{acc.username}）")
        print(f"  邮箱      {acc.email or '—'}")
        print(f"  应用      {acc.app_name}（{acc.app_id or '—'}）")
        print(f"  令牌到期  {time.strftime('%Y-%m-%d %H:%M', time.localtime(acc.expires_at))}"
              f"　剩 {acc.days_left} 天")
    else:
        print("  状态      未登录")
        print(f"  应用      {acc.app_id}（程序内置）")
        print("  提示      直接执行 `account --login` 用你的 YAUA 账号登录，"
              "或用 `account --browser` 走浏览器授权。")
        print(f"  开发者    {account_mod.developer_url(acc)}")
    if acc.error:
        print(f"  备注      {acc.error}")
    return 0


def cmd_gui(args: argparse.Namespace) -> int:
    from .gui import launch

    return launch([Path(item) for item in args.files])


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------
_COMMANDS = {"convert", "list", "info", "account", "gui"}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        from .gui import launch

        return launch([])
    if argv[0] in ("-h", "--help"):
        build_parser().print_help()
        return 0
    if argv[0] in ("-v", "--version"):
        print(f"YiStarLine 文件格式转换器 {__version__}")
        return 0
    if argv[0] not in _COMMANDS:
        argv.insert(0, "convert")
    args = build_parser().parse_args(argv)
    handlers = {
        "convert": cmd_convert,
        "list": cmd_list,
        "info": cmd_info,
        "account": cmd_account,
        "gui": cmd_gui,
    }
    handler = handlers.get(args.command or "convert", cmd_convert)
    try:
        return handler(args)
    except KeyboardInterrupt:
        print("\n已取消", file=sys.stderr)
        return 130
    except ConverterError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        hint = getattr(exc, "hint", "")
        if hint:
            print(f"提示：{hint}", file=sys.stderr)
        return 1
