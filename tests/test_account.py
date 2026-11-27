"""YiStarLine Account 接入测试。

一部分用例直接打本机真实的 SSO 服务（8600 端口）；服务没启动时自动跳过。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from yslconvert import account as acc  # noqa: E402


class AccountCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self._old_session = os.environ.get("YSL_SESSION")
        os.environ["YSL_SESSION"] = str(self.dir / "session.json")

    def tearDown(self) -> None:
        if self._old_session is None:
            os.environ.pop("YSL_SESSION", None)
        else:
            os.environ["YSL_SESSION"] = self._old_session
        self._tmp.cleanup()

    def write_session(self, payload: dict) -> None:
        (self.dir / "session.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )


class PathTests(AccountCase):
    def test_session_path_uses_env(self) -> None:
        self.assertEqual(acc.session_path(), self.dir / "session.json")

    def test_install_candidates_include_home(self) -> None:
        candidates = [str(path) for path in acc.install_candidates()]
        self.assertTrue(any("YiStarLineAccount" in item for item in candidates))

    def test_find_install(self) -> None:
        install = acc.find_install()
        if install is None:
            self.skipTest("本机没有安装 YiStarLine Account")
        self.assertTrue((install / "app").is_dir() or (install / "data").is_dir())

    def test_sdk_loadable(self) -> None:
        sdk = acc.load_sdk()
        self.assertIsNotNone(sdk, "找不到 yistarline_sso 客户端")
        self.assertTrue(hasattr(sdk, "YiStarLineSSO"))
        self.assertTrue(hasattr(sdk, "discover"))


class StateTests(AccountCase):
    def test_not_logged_in(self) -> None:
        account = acc.load_account()
        self.assertFalse(account.logged_in)
        self.assertTrue(account.is_guest)
        self.assertEqual(account.name, "未登录")
        self.assertIn("未登录", account.summary())

    def test_session_roundtrip(self) -> None:
        self.write_session({
            "user_id": "u1",
            "username": "ystar",
            "display_name": "Ystar",
            "email": "y@example.com",
            "app_id": "ylc_test",
            "app_secret": "ylsec_test",
            "access_token": "yla_token",
            "expires_at": int(time.time()) + 86400 * 3,
        })
        account = acc.load_account()
        self.assertEqual(account.username, "ystar")
        self.assertEqual(account.name, "Ystar")
        self.assertEqual(account.email, "y@example.com")
        self.assertEqual(account.app_id, "ylc_test")
        self.assertEqual(account.days_left, 3)
        self.assertEqual(account.initial, "Y")

    def test_expired_token_is_dropped(self) -> None:
        self.write_session({
            "username": "old",
            "access_token": "yla_old",
            "expires_at": int(time.time()) - 10,
        })
        account = acc.load_account()
        self.assertFalse(account.logged_in)
        self.assertEqual(account.access_token, "")

    def test_save_keeps_preferences(self) -> None:
        account = acc.Account(username="a", access_token="t",
                              expires_at=int(time.time()) + 3600)
        account.preferences = {"target": "pdf", "quality": 88}
        self.assertTrue(account.save())
        reloaded = acc.load_account()
        self.assertEqual(reloaded.preferences.get("target"), "pdf")

    def test_apply_login_maps_payload(self) -> None:
        account = acc.Account()
        account.apply_login({
            "access_token": "yla_x",
            "expires_at": int(time.time()) + 100,
            "user": {"id": "u9", "username": "demo", "display_name": "演示", "email": "d@e.f"},
            "app": {"name": "文件格式转换器"},
        })
        self.assertEqual(account.name, "演示")
        self.assertEqual(account.username, "demo")
        self.assertEqual(account.app_name, "文件格式转换器")
        self.assertTrue(account.logged_in)


class LiveServiceTests(AccountCase):
    """需要本机 YiStarLine Account 正在运行，否则跳过。"""

    def setUp(self) -> None:
        super().setUp()
        self.info = acc.health()
        if not self.info.get("ok"):
            self.skipTest("YiStarLine Account 服务未运行")

    def test_health(self) -> None:
        self.assertEqual(self.info.get("app"), "YiStarLine Account")
        self.assertIn("version", self.info)

    def test_load_account_detects_service(self) -> None:
        account = acc.load_account()
        self.assertTrue(account.service_ok)
        self.assertTrue(account.base_url.startswith("http://127.0.0.1:"))

    def test_developer_url(self) -> None:
        account = acc.load_account()
        url = acc.developer_url(account)
        self.assertTrue(url.startswith("http://"))
        self.assertTrue(url.endswith("/#/developer"))

    def test_login_with_bad_app_fails_cleanly(self) -> None:
        account = acc.load_account()
        account.app_id = "ylc_does_not_exist"
        account.app_secret = "ylsec_does_not_exist"
        with self.assertRaises(acc.AccountError) as ctx:
            acc.login(account, "nobody", "wrong-password")
        self.assertEqual(ctx.exception.code, "invalid_client")
        self.assertTrue(ctx.exception.message)

    def test_missing_app_credentials(self) -> None:
        from unittest import mock

        with mock.patch.object(acc, "DEFAULT_APP_ID", ""), \
                mock.patch.object(acc, "DEFAULT_APP_SECRET", ""):
            account = acc.Account(app_id="", app_secret="")
            with self.assertRaises(acc.AccountError) as ctx:
                acc.login(account, "u", "p")
        self.assertEqual(ctx.exception.code, "missing_app")


class BuiltinAppTests(AccountCase):
    """内置应用凭证必须真的能通过 YAUA 校验。"""

    def test_defaults_are_set(self) -> None:
        self.assertTrue(acc.DEFAULT_APP_ID.startswith("ylc_"))
        self.assertTrue(acc.DEFAULT_APP_SECRET.startswith("ylsec_"))
        account = acc.load_account()
        self.assertEqual(account.app_id, acc.DEFAULT_APP_ID)
        self.assertEqual(account.app_secret, acc.DEFAULT_APP_SECRET)

    def test_builtin_credentials_verify(self) -> None:
        if not acc.health().get("ok"):
            self.skipTest("YiStarLine Account 服务未运行")
        account = acc.Account()
        info = acc.verify_app(account)
        self.assertTrue(info.get("ok"))
        self.assertEqual(info["app"]["name"], "YiStarLine File Type Change")
        self.assertIn("http://127.0.0.1:47830/sso/callback",
                      info["app"].get("redirect_uris", []))


class BrowserCallbackTests(AccountCase):
    """浏览器授权的本地回调服务（不需要真实应用凭证）。"""

    def setUp(self) -> None:
        super().setUp()
        info = acc.health()
        if not info.get("ok"):
            self.skipTest("YiStarLine Account 服务未运行")
        self.account = acc.Account(app_id="ylc_test_callback", app_secret="ylsec_test",
                                   base_url=acc.base_url_from_install(acc.find_install()))
        self.session = None

    def tearDown(self) -> None:
        if self.session is not None:
            self.session.close()
        super().tearDown()

    def _start(self) -> "acc.BrowserLoginSession":
        session = acc.BrowserLoginSession(self.account, timeout=6)
        session.start()
        self.session = session
        return session

    def test_callback_url_and_authorize_url(self) -> None:
        session = self._start()
        self.assertIn(session.port, acc.CALLBACK_PORTS)
        self.assertTrue(session.redirect_uri.startswith("http://127.0.0.1:"))
        self.assertTrue(session.redirect_uri.endswith("/sso/callback"))
        self.assertIn("/sso/authorize", session.url)
        self.assertIn("redirect_uri=", session.url)
        self.assertIn(f"state={session.state}", session.url)

    def test_receives_ticket(self) -> None:
        import threading
        import urllib.request

        session = self._start()

        def fire() -> None:
            time.sleep(0.3)
            target = f"{session.redirect_uri}?ticket=ylt_demo&state={session.state}"
            with urllib.request.urlopen(target, timeout=5) as response:
                self.assertIn("登录成功", response.read().decode("utf-8"))

        thread = threading.Thread(target=fire, daemon=True)
        thread.start()
        thread.join(6)
        self.assertTrue(session._done.wait(4))
        self.assertEqual(session.ticket, "ylt_demo")

    def test_rejects_bad_state(self) -> None:
        import threading
        import urllib.request

        session = self._start()

        def fire() -> None:
            time.sleep(0.3)
            target = f"{session.redirect_uri}?ticket=ylt_evil&state=wrong-state"
            with urllib.request.urlopen(target, timeout=5) as response:
                response.read()

        thread = threading.Thread(target=fire, daemon=True)
        thread.start()
        thread.join(6)
        self.assertTrue(session._done.wait(4))
        self.assertEqual(session.ticket, "")
        self.assertIn("state", session.error)

    def test_callback_page_text(self) -> None:
        ok_page = acc._callback_page(True, "")
        self.assertIn("登录成功", ok_page)
        err_page = acc._callback_page(False, "access_denied")
        self.assertIn("取消", err_page)


if __name__ == "__main__":
    unittest.main(verbosity=2)
