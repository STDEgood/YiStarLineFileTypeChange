"""接入 YiStarLine Account（本机 SSO 服务）。

这是对官方 **YiStarLine Account Unified App (YAUA)** 的真实接入，不是自造的配置格式：

* 服务地址：``http://127.0.0.1:8600``（端口顺延时按 8600–8629 自动探测，
  也可以从安装目录的 ``data/runtime.json`` 里读到 ``base_url``）
* 协议：v1，一次性票据 / 访问令牌 / 应用密钥
* SDK：优先使用安装目录里的 ``integration/python/yistarline_sso.py``，
  找不到时退回程序内置的副本（``yslconvert/vendor/yistarline_sso.py``）

登录方式采用「用户名 + 密码」，需要先在 YAUA 的**开发者**页面创建本应用，
拿到 ``app_id``（ylc_…）和 ``app_secret``（ylsec_…）。凭证只保存在本机的
会话文件里，登录成功后拿到的是 30 天有效的 ``access_token``。

找不到服务或没配置应用时不会报错，程序进入「未登录」状态，功能照常可用。
"""

from __future__ import annotations

import importlib.util
import json
import os
import secrets
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urlsplit

APP_NAME = "YiStarLine 文件格式转换器"
SDK_RELATIVE = Path("integration") / "python" / "yistarline_sso.py"
RUNTIME_RELATIVE = Path("data") / "runtime.json"

#: 本产品在 YiStarLine Account 里登记的应用身份。
#: 这是「产品身份」而不是用户密钥——随程序一起分发，用来让 YAUA 认出是哪个应用；
#: 用户只需要登录自己的 YAUA 账号，不用填任何应用信息。
#: 若密钥泄露或想换应用，到 YAUA 开发者页面轮换即可，新版程序替换这两个常量。
DEFAULT_APP_ID = "ylc_UUlkA7XfqUyxiY7V"
DEFAULT_APP_SECRET = "ylsec_5M_Z39O-xLgZOiuujOKc0H6mfMsVae-vj5XKdg"

#: 浏览器授权时本程序监听的本地端口（回调地址必须与 YAUA 里登记的一字不差）
CALLBACK_PORTS = (47830, 47831, 47832)
CALLBACK_PATH = "/sso/callback"


def callback_urls() -> list[str]:
    return [f"http://127.0.0.1:{port}{CALLBACK_PATH}" for port in CALLBACK_PORTS]


# --------------------------------------------------------------------------
# 位置探测
# --------------------------------------------------------------------------
def install_candidates() -> list[Path]:
    """YiStarLine Account 的安装目录候选。"""
    candidates: list[Path] = []
    env = os.environ.get("YSL_ACCOUNT_DIR", "").strip()
    if env:
        candidates.append(Path(env))
    home = Path.home()
    candidates.append(home / "YiStarLineAccount")
    userprofile = os.environ.get("USERPROFILE", "")
    if userprofile:
        candidates.append(Path(userprofile) / "YiStarLineAccount")
    localappdata = os.environ.get("LOCALAPPDATA", "")
    if localappdata:
        candidates.append(Path(localappdata) / "Programs" / "YiStarLineAccount")
    for drive in ("C:", "D:"):
        candidates.append(Path(drive) / "YiStarLineAccount")
    return candidates


def find_install() -> Path | None:
    for candidate in install_candidates():
        try:
            if (candidate / RUNTIME_RELATIVE).is_file() or (candidate / "app").is_dir():
                return candidate
        except OSError:
            continue
    return None


def session_path() -> Path:
    env = os.environ.get("YSL_SESSION", "").strip()
    if env:
        return Path(env)
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        return Path(appdata) / "YiStarLine" / "converter-session.json"
    return Path.home() / ".yistarline" / "converter-session.json"


def base_url_from_install(install: Path | None) -> str:
    if install is None:
        return ""
    runtime = install / RUNTIME_RELATIVE
    try:
        data = json.loads(runtime.read_text(encoding="utf-8-sig"))
        return str(data.get("base_url") or "").rstrip("/")
    except (OSError, ValueError):
        return ""


# --------------------------------------------------------------------------
# SDK 加载
# --------------------------------------------------------------------------
def load_sdk():
    """返回 yistarline_sso 模块；内置副本保证离线也能用。"""
    module_name = "yistarline_sso"
    if module_name in sys.modules:
        return sys.modules[module_name]
    install = find_install()
    if install is not None:
        sdk_file = install / SDK_RELATIVE
        if sdk_file.is_file():
            spec = importlib.util.spec_from_file_location("yistarline_sso", sdk_file)
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                try:
                    spec.loader.exec_module(module)
                    sys.modules[module_name] = module
                    return module
                except Exception:
                    pass
    try:
        from .vendor import yistarline_sso as vendored  # type: ignore

        sys.modules[module_name] = vendored
        return vendored
    except Exception:
        return None


# --------------------------------------------------------------------------
# 会话数据
# --------------------------------------------------------------------------
@dataclass
class Account:
    """当前登录状态。未登录时 ``logged_in`` 为 False，其余字段为空。"""

    user_id: str = ""
    username: str = ""
    display_name: str = ""
    email: str = ""
    app_id: str = DEFAULT_APP_ID
    app_secret: str = DEFAULT_APP_SECRET
    app_name: str = APP_NAME
    access_token: str = ""
    expires_at: int = 0
    base_url: str = ""
    install: Path | None = None
    service_ok: bool = False
    error: str = ""
    preferences: dict[str, Any] = field(default_factory=dict)

    # -- 状态 -------------------------------------------------------------
    @property
    def logged_in(self) -> bool:
        return bool(self.access_token) and not self.expired

    @property
    def is_guest(self) -> bool:
        return not self.logged_in

    @property
    def expired(self) -> bool:
        return bool(self.expires_at) and self.expires_at <= time.time()

    @property
    def name(self) -> str:
        return self.display_name or self.username or "未登录"

    @property
    def initial(self) -> str:
        name = (self.name or "游").strip()
        return name[:1].upper()

    @property
    def days_left(self) -> int:
        if not self.expires_at:
            return 0
        remaining = self.expires_at - time.time()
        if remaining <= 0:
            return 0
        return max(1, int(-(-remaining // 86400)))

    @property
    def plan_label(self) -> str:
        if self.logged_in:
            return f"已登录 · 剩 {self.days_left} 天"
        if self.service_ok:
            return "未登录 · 点此登录"
        return "服务未连接"

    @property
    def plan_color(self) -> str:
        if self.logged_in:
            return "#0B66D9"
        return "#B7791F" if self.service_ok else "#6B7480"

    def summary(self) -> str:
        if self.logged_in:
            account = f"@{self.username}" if self.username else ""
            return f"{self.name} {account}".strip()
        return "未登录 YiStarLine Account"

    # -- 持久化 -----------------------------------------------------------
    def save(self) -> bool:
        path = session_path()
        payload = {
            "user_id": self.user_id,
            "username": self.username,
            "display_name": self.display_name,
            "email": self.email,
            "app_id": self.app_id,
            "app_secret": self.app_secret,
            "app_name": self.app_name,
            "access_token": self.access_token,
            "expires_at": self.expires_at,
            "base_url": self.base_url,
            "preferences": self.preferences,
        }
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            return True
        except OSError:
            return False

    def apply_login(self, payload: dict) -> None:
        user = payload.get("user") or {}
        app = payload.get("app") or {}
        self.user_id = str(user.get("id") or "")
        self.username = str(user.get("username") or "")
        self.display_name = str(user.get("display_name") or user.get("username") or "")
        self.email = str(user.get("email") or "")
        self.access_token = str(payload.get("access_token") or "")
        self.expires_at = int(payload.get("expires_at") or 0)
        if app.get("name"):
            self.app_name = str(app["name"])
        self.error = ""

    def apply_userinfo(self, payload: dict) -> None:
        user = payload.get("user") or payload
        if not isinstance(user, dict):
            return
        self.user_id = str(user.get("id") or self.user_id)
        self.username = str(user.get("username") or self.username)
        self.display_name = str(user.get("display_name") or self.display_name)
        self.email = str(user.get("email") or self.email)


def _read_session() -> dict:
    path = session_path()
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


# --------------------------------------------------------------------------
# 服务调用
# --------------------------------------------------------------------------
class AccountError(Exception):
    def __init__(self, message: str, code: str = "", hint: str = ""):
        super().__init__(message)
        self.message = message
        self.code = code
        self.hint = hint


def _client(account: Account, timeout: float = 8.0):
    sdk = load_sdk()
    if sdk is None:
        raise AccountError(
            "找不到 YiStarLine Account 客户端 SDK",
            code="sdk_missing",
            hint="请确认 YiStarLine Account 已正确安装（integration/python/yistarline_sso.py）。",
        )
    base = _default_base(account)
    return sdk, sdk.YiStarLineSSO(
        app_id=account.app_id or "ylc_unsigned",
        app_secret=account.app_secret,
        base_url=base,
        timeout=timeout,
    )


def _default_base(account: Account | None = None) -> str:
    """当前应该连的地址：会话里记的 -> runtime.json 里的 -> 默认 8600。"""
    if account is not None and account.base_url:
        return account.base_url.rstrip("/")
    return base_url_from_install(find_install()) or "http://127.0.0.1:8600"


#: 健康探测结果缓存，避免服务没开时每次刷新都等超时
_HEALTH_TTL_OK = 5.0
_HEALTH_TTL_FAIL = 10.0
_health_cache: dict[str, tuple[float, dict, bool]] = {}


def health(account: Account | None = None, timeout: float = 0.8,
           force: bool = False) -> dict:
    """探一下服务是否在线。

    只测**已经知道的那个地址**，不做 8600-8629 全端口扫描：
    服务没启动时扫 30 个端口会白等十几秒，而端口本来就写在 runtime.json 里。
    结果会缓存几秒，连按刷新也不会每下都等超时。
    """
    sdk = load_sdk()
    if sdk is None:
        return {}
    base = _default_base(account)
    now = time.time()
    if not force and base in _health_cache:
        stamp, cached, ok = _health_cache[base]
        if now - stamp < (_HEALTH_TTL_OK if ok else _HEALTH_TTL_FAIL):
            return dict(cached)
    try:
        import urllib.request

        with urllib.request.urlopen(base + "/api/v1/health", timeout=timeout) as response:
            info = json.loads(response.read().decode("utf-8"))
        _health_cache[base] = (now, info, bool(info.get("ok")))
        return info
    except Exception:
        _health_cache[base] = (now, {}, False)
        return {}


def login(account: Account, username: str, password: str,
          app_id: str = "", app_secret: str = "") -> Account:
    """用户名 + 密码登录，成功后返回同一个（已更新的）Account。"""
    account.app_id = (app_id or account.app_id or DEFAULT_APP_ID).strip()
    account.app_secret = (app_secret or account.app_secret or DEFAULT_APP_SECRET).strip()
    if not account.app_id or not account.app_secret:
        raise AccountError(
            "还没有配置应用 ID / 应用密钥",
            code="missing_app",
            hint="程序内置了一份应用凭证，如果你手动清空了，请在「高级」里恢复默认值。",
        )
    sdk, client = _client(account)
    try:
        payload = client.login(username, password)
    except sdk.SSOError as exc:
        hints = {
            "invalid_client": "应用 ID 或应用密钥不对（程序内置的凭证可能已被轮换），"
                              "请到开发者页面取最新的填进「高级」。",
            "invalid_credentials": "用户名或密码不对。",
            "too_many_attempts": "失败次数过多，已临时锁定，请稍后再试。",
        }
        raise AccountError(exc.message, code=exc.code, hint=hints.get(exc.code, "")) from None
    except OSError as exc:
        raise AccountError(
            "连不上 YiStarLine Account 服务",
            code="service_unavailable",
            hint=f"请先启动 YiStarLine Account（{exc}）。",
        ) from None
    account.base_url = client.base_url
    account.service_ok = True
    account.apply_login(payload)
    account.save()
    return account


def verify_app(account: Account) -> dict:
    sdk, client = _client(account)
    try:
        return client.verify()
    except sdk.SSOError as exc:
        raise AccountError(exc.message, code=exc.code) from None
    except OSError:
        raise AccountError("连不上 YiStarLine Account 服务", code="service_unavailable") from None


def refresh(account: Account, timeout: float = 2.5) -> bool:
    """用已保存的 access_token 拉一次用户资料；失败返回 False。"""
    if not account.access_token:
        return False
    try:
        sdk, client = _client(account, timeout=timeout)
        payload = client.userinfo(account.access_token)
    except Exception:
        return False
    account.apply_userinfo(payload)
    account.service_ok = True
    account.save()
    return True


def logout(account: Account) -> None:
    token = account.access_token
    if token:
        try:
            sdk, client = _client(account, timeout=2.0)
            client.logout(token)
        except Exception:
            pass
    account.access_token = ""
    account.expires_at = 0
    account.save()


# --------------------------------------------------------------------------
# 浏览器授权（标准桌面 SSO 流程）
# --------------------------------------------------------------------------
class _CallbackHandler(BaseHTTPRequestHandler):
    """接收 YAUA 302 回来的 ticket。"""

    session: "BrowserLoginSession"

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 约定
        parsed = urlsplit(self.path)
        if parsed.path != CALLBACK_PATH:
            self.send_response(404)
            self.end_headers()
            return
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        session = self.session
        if query.get("state") and query["state"] != session.state:
            session.error = "state 不匹配，已拒绝这次回调"
        else:
            session.ticket = query.get("ticket", "")
            session.error = query.get("error", "")
        body = _callback_page(bool(session.ticket), session.error).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        session._done.set()

    def log_message(self, *_args) -> None:  # 静默，避免污染控制台
        return


def _callback_page(ok: bool, error: str) -> str:
    if ok:
        title, color, text = "登录成功", "#1A7F37", "已收到授权，可以关闭这个页面回到 YiStarLine 转换器了。"
    else:
        title, color = "授权未完成", "#C62828"
        mapping = {
            "login_required": "你还没有登录 YiStarLine Account，请先登录后重试。",
            "consent_required": "需要先在授权页点击「允许」。",
            "access_denied": "你取消了这次授权。",
        }
        text = mapping.get(error, error or "没有拿到票据，请回到程序重试。")
    return (
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        f"<title>{title}</title><style>body{{margin:0;height:100vh;display:flex;"
        "align-items:center;justify-content:center;font-family:'Microsoft YaHei UI',sans-serif;"
        "background:#F3F5F7;color:#1F2328;}"
        f"div{{text-align:center;padding:40px 56px;background:#fff;border-radius:14px;"
        "box-shadow:0 8px 28px rgba(15,35,70,.08);}"
        f"h1{{font-size:22px;color:{color};margin:0 0 12px;}}p{{color:#6B7480;font-size:14px;}}"
        "</style></head><body><div>"
        f"<h1>{title}</h1><p>{text}</p></div></body></html>"
    )


class BrowserLoginSession:
    """一次浏览器授权：起本地回调服务 → 打开授权页 → 等 ticket → 兑换令牌。"""

    def __init__(self, account: Account, timeout: float = 180.0,
                 on_url: Callable[[str], None] | None = None) -> None:
        self.account = account
        self.timeout = timeout
        self.on_url = on_url
        self.state = secrets.token_hex(16)
        self.ticket = ""
        self.error = ""
        self.port = 0
        self.redirect_uri = ""
        self.url = ""
        self._done = threading.Event()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    # -- 启动 -------------------------------------------------------------
    def start(self) -> str:
        """绑定本地端口并返回授权页地址。"""
        if not self.account.app_id:
            raise AccountError(
                "还没有配置应用 ID",
                code="missing_app",
                hint="到 YAUA 开发者页面创建应用，把 ylc_… 填进登录框。",
            )
        last_error: Exception | None = None
        for port in CALLBACK_PORTS:
            try:
                server = ThreadingHTTPServer(("127.0.0.1", port), _CallbackHandler)
            except OSError as exc:
                last_error = exc
                continue
            _CallbackHandler.session = self
            self._server = server
            self.port = port
            self.redirect_uri = f"http://127.0.0.1:{port}{CALLBACK_PATH}"
            break
        if self._server is None:
            raise AccountError(
                f"本地回调端口都被占用了（{'/'.join(map(str, CALLBACK_PORTS))}）",
                code="port_busy",
                hint=f"关掉占用端口的程序后重试（{last_error}）。",
            )
        self._server.timeout = 1.0
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

        sdk, client = _client(self.account)
        self.url = client.authorize_url(self.redirect_uri, state=self.state)
        if self.on_url:
            try:
                self.on_url(self.url)
            except Exception:
                pass
        return self.url

    def open_browser(self) -> bool:
        try:
            return webbrowser.open(self.url)
        except Exception:
            return False

    # -- 等待 -------------------------------------------------------------
    def wait(self) -> Account:
        """阻塞等待回调，成功后兑换令牌并写回会话。"""
        self._done.wait(self.timeout)
        self.close()
        if not self._done.is_set():
            raise AccountError(
                "等待授权超时",
                code="timeout",
                hint="请重新点一次浏览器登录，并在浏览器里完成确认。",
            )
        if not self.ticket:
            raise AccountError(
                self.error or "没有收到授权票据",
                code=self.error or "no_ticket",
                hint="请确认在授权页点击了「允许」。",
            )
        sdk, client = _client(self.account)
        try:
            payload = client.redeem(self.ticket)
        except sdk.SSOError as exc:
            hints = {
                "invalid_ticket": "票据 90 秒内有效且只能用一次，请重新登录一次。",
                "invalid_redirect": f"回调地址 {self.redirect_uri} 不在应用白名单里，"
                                    "请到 YAUA 开发者页面把它加进「回调地址」。",
                "invalid_client": "应用凭证失效，请在「高级」里更新应用 ID / 密钥。",
            }
            raise AccountError(exc.message, code=exc.code,
                               hint=hints.get(exc.code, "")) from None
        self.account.base_url = client.base_url
        self.account.service_ok = True
        self.account.apply_login(payload)
        self.account.save()
        return self.account

    def close(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
            except Exception:
                pass
            try:
                self._server.server_close()
            except Exception:
                pass
            self._server = None


def browser_login(account: Account, timeout: float = 180.0,
                  open_browser: bool = True,
                  on_url: Callable[[str], None] | None = None) -> Account:
    """同步版浏览器登录（命令行用）。"""
    session = BrowserLoginSession(account, timeout=timeout, on_url=on_url)
    session.start()
    if open_browser:
        session.open_browser()
    return session.wait()


# --------------------------------------------------------------------------
# 对外入口
# --------------------------------------------------------------------------
def load_account(force_health: bool = False) -> Account:
    """读取本地会话；不联网失败也不会抛异常。"""
    data = _read_session()
    install = find_install()
    account = Account(
        user_id=str(data.get("user_id") or ""),
        username=str(data.get("username") or ""),
        display_name=str(data.get("display_name") or ""),
        email=str(data.get("email") or ""),
        app_id=str(data.get("app_id") or DEFAULT_APP_ID),
        app_secret=str(data.get("app_secret") or DEFAULT_APP_SECRET),
        app_name=str(data.get("app_name") or APP_NAME),
        access_token=str(data.get("access_token") or ""),
        expires_at=int(data.get("expires_at") or 0),
        base_url=str(data.get("base_url") or "") or base_url_from_install(install),
        install=install,
        preferences=dict(data.get("preferences") or {}),
    )
    info = health(account, force=force_health)
    account.service_ok = bool(info.get("ok"))
    if account.access_token and account.expired:
        # 过期的令牌一律丢弃，和是不是连得上服务无关
        account.access_token = ""
        account.expires_at = 0
    account.base_url = account.base_url or _default_base(account)
    if not account.service_ok:
        account.error = "未检测到 YiStarLine Account 服务"
    elif account.access_token:
        refresh(account)
    return account


def developer_url(account: Account) -> str:
    base = _default_base(account)
    return base.rstrip("/") + "/#/developer"


def home_url(account: Account) -> str:
    base = _default_base(account)
    return base.rstrip("/") + "/"


def start_service(account: Account) -> bool:
    """尝试拉起本机服务（安装目录里的 run/start-app.vbs）。"""
    install = account.install or find_install()
    if install is None:
        return False
    script = install / "run" / "start-app.vbs"
    if not script.is_file():
        return False
    try:
        os.startfile(str(script))  # type: ignore[attr-defined]
        return True
    except Exception:
        return False
