"""打包：把图片 / 视频 / 文本 / 网页 / 文档做成可运行的程序或工程包。

这是「转换」之外的另一半能力 —— 不是把内容换成另一种格式，而是把内容
**装进一个能双击运行的东西**里：

============================  ==============================================
目标                          产物
============================  ==============================================
``exe``                       真正的 Windows 可执行程序（用系统自带的 csc
                              编译 C# WinForms 查看器，内容作为嵌入资源）
``apkproj``                   完整的 Android Gradle 工程包（ZIP），用
                              Android Studio 打开即可一键构建 APK
``ipaproj``                   iOS 源码与资源包（ZIP），拖进 Xcode 即可构建
============================  ==============================================

没有安装 Android SDK / Xcode 的情况下无法直接产出可安装的 APK / IPA，
所以这里给出的是「能一键构建出安装包的工程」，而不是伪造一个装不上的包。
"""

from __future__ import annotations

import base64
import html as html_lib
import os
import re
import shutil
import subprocess
import struct
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from .. import formats
from ..registry import Options, registry
from ..util import read_text, safe_filename

MEDIA_EXTS = {"mp4", "mkv", "avi", "mov", "webm", "wmv", "flv",
              "mp3", "wav", "m4a", "aac", "flac", "ogg", "opus", "wma"}
IMAGE_EXTS = {"png", "jpg", "webp", "bmp", "gif", "tif", "ico", "ppm", "tga", "jp2", "avif"}
_MIME = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".webp": "image/webp", ".bmp": "image/bmp", ".svg": "image/svg+xml", ".tif": "image/tiff",
    ".mp4": "video/mp4", ".webm": "video/webm", ".mp3": "audio/mpeg", ".wav": "audio/wav",
    ".css": "text/css", ".js": "text/javascript",
}


# --------------------------------------------------------------------------
# 工具链探测
# --------------------------------------------------------------------------
def find_csc() -> str | None:
    """找 .NET Framework 自带的 C# 编译器（Windows 10/11 默认存在）。"""
    roots = [
        os.environ.get("WINDIR", r"C:\Windows"),
        r"C:\Windows",
    ]
    candidates: list[str] = []
    for root in roots:
        for arch in ("Framework64", "Framework"):
            candidates.append(os.path.join(root, "Microsoft.NET", arch, "v4.0.30319", "csc.exe"))
    candidates.append(shutil.which("csc.exe") or "")
    for path in candidates:
        if path and os.path.exists(path):
            return path
    return None


def find_java_tools() -> tuple[str, str] | None:
    javac = shutil.which("javac.exe") or shutil.which("javac")
    jar = shutil.which("jar.exe") or shutil.which("jar")
    if javac and jar:
        return javac, jar
    return None


# --------------------------------------------------------------------------
# 内容收集：把任意输入变成"一个 html 文件 + 一份媒体文件"
# --------------------------------------------------------------------------
def _collect(src: Path, workdir: Path, opts: Options) -> tuple[Path, str]:
    """返回 (载荷文件, 展示模式)，模式是 ``html`` 或 ``media``。"""
    ext = formats.ext_of(src)
    if ext in MEDIA_EXTS:
        return src, "media"
    base_dir = src.parent
    if ext in IMAGE_EXTS:
        target = workdir / "content.html"
        target.write_text(_image_page(src, opts), encoding="utf-8")
    elif ext == "html":
        target = workdir / "content.html"
        target.write_text(read_text(src)[0], encoding="utf-8")
    else:
        target = workdir / "content.html"
        from .. import runner

        runner.convert(src, target=target, to="html", options=opts.merged(overwrite=True))
        base_dir = workdir
    bundled = _inline_assets(target, workdir, base_dir)
    return bundled, "html"


def _image_page(src: Path, opts: Options) -> str:
    mime = _MIME.get("." + formats.ext_of(src), "image/png")
    data = base64.b64encode(src.read_bytes()).decode("ascii")
    return (
        "<!DOCTYPE html>\n<html lang=\"zh-CN\"><head><meta charset=\"utf-8\">\n"
        "<meta http-equiv=\"X-UA-Compatible\" content=\"IE=edge\">\n"
        f"<title>{html_lib.escape(src.name)}</title>\n"
        "<style>html,body{margin:0;height:100%;background:#1b1f24;}\n"
        "body{display:flex;align-items:center;justify-content:center;}\n"
        "img{max-width:100vw;max-height:100vh;object-fit:contain;}</style></head>\n"
        f"<body><img src=\"data:{mime};base64,{data}\" alt=\"{html_lib.escape(src.name)}\"></body></html>\n"
    )


_ASSET_RE = re.compile(
    r'(?P<attr>\b(?:src|href))\s*=\s*"(?P<url>[^"]+)"', re.IGNORECASE
)


def _inline_assets(page: Path, workdir: Path, base_dir: Path | None = None) -> Path:
    """把 HTML 里引用的本地图片 / 样式表 / 脚本内联成 data URI，做成单文件。"""
    text = page.read_text(encoding="utf-8", errors="replace")
    base = base_dir or page.parent

    def replace(match: re.Match) -> str:
        attr, url = match.group("attr"), match.group("url")
        if url.startswith(("data:", "http:", "https:", "//", "#", "mailto:")):
            return match.group(0)
        candidate = (base / url).resolve()
        if not candidate.is_file():
            return match.group(0)
        try:
            raw = candidate.read_bytes()
        except OSError:
            return match.group(0)
        if len(raw) > 24 * 1024 * 1024:
            return match.group(0)
        mime = _MIME.get(candidate.suffix.lower(), "application/octet-stream")
        encoded = base64.b64encode(raw).decode("ascii")
        return f'{attr}="data:{mime};base64,{encoded}"'

    text = _ASSET_RE.sub(replace, text)
    if "http-equiv=\"X-UA-Compatible\"" not in text:
        text = text.replace("<head>", "<head>\n<meta http-equiv=\"X-UA-Compatible\" content=\"IE=edge\">", 1)
    if "<meta charset" not in text.lower():
        text = text.replace("<head>", "<head>\n<meta charset=\"utf-8\">", 1)
    out = workdir / "payload.html"
    out.write_text(text, encoding="utf-8")
    return out


def _title_of(src: Path, opts: Options) -> str:
    custom = str(opts.extra.get("title", "") or "").strip()
    return custom or src.stem


def _app_name(src: Path, opts: Options) -> str:
    name = safe_filename(_title_of(src, opts), "app")
    return name or "app"


def _package_id(src: Path) -> str:
    slug = re.sub(r"[^a-z0-9]+", "", _title_of(src, Options()).lower())[:24]
    return "com.yistarline." + (slug or "app")


# --------------------------------------------------------------------------
# EXE：编译一个真正的 Windows 查看器
# --------------------------------------------------------------------------
_VIEWER_CS = r"""using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

static class Program
{
    const string AppTitle = "__TITLE__";
    const string Mode = "__MODE__";

    // 载荷直接追加在 exe 末尾，尾部是 [ext(4)][size(8)][magic(10)]
    static string Extract()
    {
        try
        {
            string self = Application.ExecutablePath;
            using (FileStream fs = new FileStream(self, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
            {
                long len = fs.Length;
                if (len < 22) return null;
                byte[] magic = new byte[10];
                fs.Seek(len - 10, SeekOrigin.Begin);
                fs.Read(magic, 0, 10);
                if (Encoding.ASCII.GetString(magic) != "YSLPAYLOAD") return null;
                byte[] head = new byte[12];
                fs.Seek(len - 22, SeekOrigin.Begin);
                fs.Read(head, 0, 12);
                string ext = Encoding.ASCII.GetString(head, 0, 4).Trim();
                long size = BitConverter.ToInt64(head, 4);
                if (size <= 0 || size > len - 22) return null;
                fs.Seek(len - 22 - size, SeekOrigin.Begin);
                byte[] data = new byte[size];
                int read = 0;
                while (read < data.Length)
                {
                    int n = fs.Read(data, read, data.Length - read);
                    if (n <= 0) break;
                    read += n;
                }
                string path = Path.Combine(Path.GetTempPath(),
                    "yslpack_" + Guid.NewGuid().ToString("N") + "." + ext);
                File.WriteAllBytes(path, data);
                return path;
            }
        }
        catch (Exception)
        {
            return null;
        }
    }

    [STAThread]
    static void Main()
    {
        string file = Extract();
        if (file == null)
        {
            MessageBox.Show("内嵌内容缺失，文件可能已损坏。", AppTitle,
                MessageBoxButtons.OK, MessageBoxIcon.Error);
            return;
        }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Form form = new Form();
        form.Text = AppTitle;
        form.StartPosition = FormStartPosition.CenterScreen;
        form.Icon = SystemIcons.Application;

        if (Mode == "media")
        {
            form.Width = 560;
            form.Height = 230;
            form.FormBorderStyle = FormBorderStyle.FixedDialog;
            form.MaximizeBox = false;
            Label label = new Label();
            label.Dock = DockStyle.Fill;
            label.TextAlign = ContentAlignment.MiddleCenter;
            label.Text = "正在用系统默认程序打开：\r\n\r\n" + Path.GetFileName(file)
                + "\r\n\r\n关闭此窗口即可退出。";
            form.Controls.Add(label);
            form.Shown += delegate
            {
                try
                {
                    Process.Start(new ProcessStartInfo(file) { UseShellExecute = true });
                }
                catch (Exception ex)
                {
                    MessageBox.Show(ex.Message, AppTitle);
                }
            };
        }
        else
        {
            form.WindowState = FormWindowState.Maximized;
            WebBrowser browser = new WebBrowser();
            browser.Dock = DockStyle.Fill;
            browser.ScriptErrorsSuppressed = true;
            browser.AllowWebBrowserDrop = false;
            browser.IsWebBrowserContextMenuEnabled = false;
            browser.Navigate(new Uri(file));
            form.Controls.Add(browser);
        }
        Application.Run(form);
    }
}
"""


def _csharp_literal(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


#: 追加在 exe 末尾的载荷标记： [ext(4)][size(8)][magic(10)]
PAYLOAD_MAGIC = b"YSLPAYLOAD"
TRAILER_SIZE = 10 + 4 + 8


def append_payload(exe_path: Path, payload: bytes, ext: str) -> None:
    ext_bytes = ext.lstrip(".")[:4].encode("ascii", "replace").ljust(4, b" ")
    trailer = ext_bytes + struct.pack("<Q", len(payload)) + PAYLOAD_MAGIC
    with exe_path.open("ab") as handle:
        handle.write(payload)
        handle.write(trailer)


def extract_payload(exe_path: Path) -> tuple[bytes, str] | None:
    """从本工具生成的 exe 里取出载荷；不是我们的产物则返回 None。"""
    data = Path(exe_path).read_bytes()
    if len(data) < TRAILER_SIZE or data[-10:] != PAYLOAD_MAGIC:
        return None
    ext = data[-22:-18].decode("ascii", "replace").strip()
    size = struct.unpack("<Q", data[-18:-10])[0]
    if size <= 0 or size > len(data) - TRAILER_SIZE:
        return None
    start = len(data) - TRAILER_SIZE - size
    return data[start:start + size], ext


def _compile_exe(payload_path: Path, payload_ext: str, dst: Path, title: str, mode: str) -> None:
    csc = find_csc()
    if not csc:
        raise RuntimeError(
            "系统中找不到 C# 编译器（csc.exe），无法生成 EXE。"
            "它通常随 .NET Framework 一起安装在 C:\\Windows\\Microsoft.NET 下。"
        )
    with tempfile.TemporaryDirectory(prefix="ysl-pack-") as tmp:
        work = Path(tmp)
        source = work / "viewer.cs"
        source.write_text(
            _VIEWER_CS.replace("__TITLE__", _csharp_literal(title)).replace("__MODE__", mode),
            encoding="utf-8-sig",
        )
        command = [csc, "/nologo", "/target:winexe", "/optimize+", f"/out:{dst}", str(source)]
        completed = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180
        )
        if completed.returncode != 0 or not dst.exists():
            detail = (completed.stderr or completed.stdout or "").strip().splitlines()
            raise RuntimeError("编译 EXE 失败：" + (detail[0] if detail else "未知错误"))
    append_payload(dst, payload_path.read_bytes(), payload_ext)


def pack_exe(src: Path, dst: Path, opts: Options) -> None:
    """把内容打包成真正的 Windows 可执行文件。"""
    title = _title_of(src, opts)
    with tempfile.TemporaryDirectory(prefix="ysl-pack-") as tmp:
        work = Path(tmp)
        payload, mode = _collect(src, work, opts)
        payload_ext = "html" if mode == "html" else formats.ext_of(src)
        _compile_exe(payload, payload_ext, dst, title, mode)


# --------------------------------------------------------------------------
# Android 工程包
# --------------------------------------------------------------------------
_ANDROID_MAIN = """package __PACKAGE__;

import android.app.Activity;
import android.os.Bundle;
import android.view.KeyEvent;
import android.webkit.WebSettings;
import android.webkit.WebView;

/**
 * 由 YiStarLine 文件格式转换器生成的 WebView 容器。
 * 网页内容位于 assets/index.html。
 */
public class MainActivity extends Activity {

    private WebView webView;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        webView = new WebView(this);
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(true);
        settings.setAllowContentAccess(true);
        webView.setBackgroundColor(0xFF1B1F24);
        webView.loadUrl("file:///android_asset/index.html");
        setContentView(webView);
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        if (keyCode == KeyEvent.KEYCODE_BACK && webView != null && webView.canGoBack()) {
            webView.goBack();
            return true;
        }
        return super.onKeyDown(keyCode, event);
    }
}
"""

_ANDROID_MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android">

    <application
        android:allowBackup="true"
        android:label="@string/app_name"
        android:supportsRtl="true"
        android:theme="@android:style/Theme.NoTitleBar">
        <activity
            android:name=".MainActivity"
            android:configChanges="orientation|screenSize|keyboardHidden"
            android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
"""

_ANDROID_APP_GRADLE = """plugins {
    id 'com.android.application'
}

android {
    namespace '__PACKAGE__'
    compileSdk 34

    defaultConfig {
        applicationId "__PACKAGE__"
        minSdk 21
        targetSdk 34
        versionCode 1
        versionName "1.0"
    }

    buildTypes {
        release {
            minifyEnabled false
        }
    }

    compileOptions {
        sourceCompatibility JavaVersion.VERSION_1_8
        targetCompatibility JavaVersion.VERSION_1_8
    }
}
"""

_ANDROID_ROOT_GRADLE = """// 顶层构建文件（由 YiStarLine 生成）
buildscript {
    repositories {
        google()
        mavenCentral()
    }
    dependencies {
        classpath 'com.android.tools.build:gradle:8.1.4'
    }
}

allprojects {
    repositories {
        google()
        mavenCentral()
    }
}
"""

_ANDROID_SETTINGS = """pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.PREFER_SETTINGS)
    repositories {
        google()
        mavenCentral()
    }
}

rootProject.name = "__NAME__"
include ':app'
"""

_ANDROID_STRINGS = """<?xml version="1.0" encoding="utf-8"?>
<resources>
    <string name="app_name">__NAME__</string>
</resources>
"""

_ANDROID_README = """这个文件夹是可直接构建的 Android 工程，由 YiStarLine 文件格式转换器生成。

构建步骤
--------
1. 安装 Android Studio（自带 JDK 与 SDK）。
2. 打开 Android Studio -> Open，选择本文件夹。
3. 等待 Gradle 同步完成后点 Run，或执行：
       gradlew assembleDebug
   生成的 APK 位于 app/build/outputs/apk/debug/app-debug.apk

说明
----
* 页面内容位于 app/src/main/assets/index.html，替换它即可换内容。
* 包名在 app/build.gradle 与 MainActivity.java 中，可自行修改。
* 首次构建需要联网下载 Gradle 与 Android 依赖。
"""


def write_android_project(dst: Path, html_text: str, name: str,
                          package: str = "", extra_assets: dict[str, bytes] | None = None) -> None:
    """把一段 HTML 写成一个完整的 Android Gradle 工程（ZIP）。"""
    package = package or _slug_package(name)
    package_path = package.replace(".", "/")
    files: dict[str, bytes | str] = {
        "README.txt": _ANDROID_README,
        "settings.gradle": _ANDROID_SETTINGS.replace("__NAME__", name),
        "build.gradle": _ANDROID_ROOT_GRADLE,
        "gradle.properties": "android.useAndroidX=true\norg.gradle.jvmargs=-Xmx2048m\n",
        "app/build.gradle": _ANDROID_APP_GRADLE.replace("__PACKAGE__", package),
        "app/src/main/AndroidManifest.xml": _ANDROID_MANIFEST,
        f"app/src/main/java/{package_path}/MainActivity.java":
            _ANDROID_MAIN.replace("__PACKAGE__", package),
        "app/src/main/res/values/strings.xml": _ANDROID_STRINGS.replace("__NAME__", name),
        "app/src/main/assets/index.html": html_text,
    }
    for asset_name, content in (extra_assets or {}).items():
        files[f"app/src/main/assets/{asset_name}"] = content
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=7) as archive:
        for name_in_zip, content in files.items():
            archive.writestr(f"{name}/{name_in_zip}", content)


def _slug_package(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "", (name or "").lower())[:24]
    return "com.yistarline." + (slug or "app")


def pack_android(src: Path, dst: Path, opts: Options) -> None:
    """生成完整的 Android 工程包（ZIP）。"""
    name = _app_name(src, opts)
    with tempfile.TemporaryDirectory(prefix="ysl-apk-") as tmp:
        work = Path(tmp)
        payload, mode = _collect(src, work, opts)
        extra: dict[str, bytes] = {}
        if mode == "media":
            html_text = _media_page(src, payload.name)
            extra[payload.name] = payload.read_bytes()
        else:
            html_text = payload.read_text(encoding="utf-8")
        write_android_project(dst, html_text, name, _package_id(src), extra)
    return


def _media_page(src: Path, media_name: str) -> str:
    mime = _MIME.get("." + formats.ext_of(src), "application/octet-stream")
    tag = "video" if mime.startswith("video/") else "audio"
    return (
        "<!DOCTYPE html>\n<html lang=\"zh-CN\"><head><meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<title>{html_lib.escape(src.stem)}</title>\n"
        "<style>html,body{margin:0;height:100%;background:#101317;color:#e6edf3;"
        "font-family:sans-serif;display:flex;flex-direction:column;"
        "align-items:center;justify-content:center;gap:16px;}"
        f"{tag}{{width:100%;max-height:80vh;}}</style></head>\n"
        f"<body><{tag} controls autoplay src=\"{html_lib.escape(media_name)}\"></{tag}>\n"
        f"<p>{html_lib.escape(src.name)}</p></body></html>\n"
    )


# --------------------------------------------------------------------------
# iOS 工程包
# --------------------------------------------------------------------------
_IOS_APP_DELEGATE = """import UIKit

@main
class AppDelegate: UIResponder, UIApplicationDelegate {

    var window: UIWindow?

    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        let window = UIWindow(frame: UIScreen.main.bounds)
        window.rootViewController = ViewController()
        window.makeKeyAndVisible()
        self.window = window
        return true
    }
}
"""

_IOS_VIEW_CONTROLLER = """import UIKit
import WebKit

/// 由 YiStarLine 文件格式转换器生成的 WebView 容器。
/// 网页内容位于 WebContent/index.html。
class ViewController: UIViewController {

    private var webView: WKWebView!

    override func loadView() {
        let configuration = WKWebViewConfiguration()
        configuration.allowsInlineMediaPlayback = true
        webView = WKWebView(frame: .zero, configuration: configuration)
        webView.isOpaque = false
        webView.backgroundColor = UIColor(red: 0.11, green: 0.12, blue: 0.14, alpha: 1)
        view = webView
    }

    override func viewDidLoad() {
        super.viewDidLoad()
        guard let url = Bundle.main.url(forResource: "index", withExtension: "html",
                                        subdirectory: "WebContent") else {
            return
        }
        webView.loadFileURL(url, allowingReadAccessTo: url.deletingLastPathComponent())
    }

    override var prefersStatusBarHidden: Bool { return true }
}
"""

_IOS_INFO_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDisplayName</key>
    <string>__NAME__</string>
    <key>CFBundleIdentifier</key>
    <string>$(PRODUCT_BUNDLE_IDENTIFIER)</string>
    <key>CFBundleName</key>
    <string>__NAME__</string>
    <key>CFBundleShortVersionString</key>
    <string>1.0</string>
    <key>CFBundleVersion</key>
    <string>1</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>LSRequiresIPhoneOS</key>
    <true/>
    <key>UILaunchStoryboardName</key>
    <string></string>
    <key>UISupportedInterfaceOrientations</key>
    <array>
        <string>UIInterfaceOrientationPortrait</string>
        <string>UIInterfaceOrientationLandscapeLeft</string>
    </array>
    <key>UIViewControllerBasedStatusBarAppearance</key>
    <true/>
</dict>
</plist>
"""

_IOS_README = """这个文件夹是 iOS 工程源码，由 YiStarLine 文件格式转换器生成。

构建步骤
--------
1. 在 macOS 上打开 Xcode，新建一个 App 工程（Storyboard 或 SwiftUI 均可）。
2. 把本文件夹里的 AppDelegate.swift、ViewController.swift、Info.plist 拖入工程，
   并把 WebContent 文件夹以 "Create folder references" 的方式加入 Bundle。
3. 删除 Xcode 模板自带的 AppDelegate/ViewController，避免重名冲突。
4. 配置 Bundle Identifier 与开发者签名后即可 Run / Archive 出 IPA。

说明
----
* 网页内容位于 WebContent/index.html，替换它即可换内容。
* iOS 无法签名未授权设备，真机运行需要 Apple 开发者账号；
  模拟器只需 Xcode 即可。
"""


def write_ios_project(dst: Path, html_text: str, name: str,
                      extra_assets: dict[str, bytes] | None = None) -> None:
    """把一段 HTML 写成 iOS 源码与资源包（ZIP）。"""
    files: dict[str, bytes | str] = {
        "README.txt": _IOS_README,
        "App/AppDelegate.swift": _IOS_APP_DELEGATE,
        "App/ViewController.swift": _IOS_VIEW_CONTROLLER,
        "App/Info.plist": _IOS_INFO_PLIST.replace("__NAME__", html_lib.escape(name)),
        "App/WebContent/index.html": html_text,
    }
    for asset_name, content in (extra_assets or {}).items():
        files[f"App/WebContent/{asset_name}"] = content
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=7) as archive:
        for name_in_zip, content in files.items():
            archive.writestr(f"{name}/{name_in_zip}", content)


def pack_ios(src: Path, dst: Path, opts: Options) -> None:
    """生成 iOS 源码与资源包（ZIP）。"""
    name = _app_name(src, opts)
    with tempfile.TemporaryDirectory(prefix="ysl-ios-") as tmp:
        work = Path(tmp)
        payload, mode = _collect(src, work, opts)
        if mode == "media":
            html_text = _media_page(src, payload.name)
            extra = {payload.name: payload.read_bytes()}
        else:
            html_text = payload.read_text(encoding="utf-8")
            extra = {}
        write_ios_project(dst, html_text, name, extra)


# --------------------------------------------------------------------------
# exe / apkproj / ipaproj 之间互转
# --------------------------------------------------------------------------
def extract_bundle(path: Path) -> tuple[str, dict[str, bytes]]:
    """从本工具生成的 exe / apkproj / ipaproj 里取出 (html, 附带资源)。"""
    ext = formats.ext_of(path)
    if ext == "exe":
        found = extract_payload(path)
        if found is None:
            raise RuntimeError(
                "这个 exe 不是本工具打包的，无法反解出内容。"
                "请用它转换前的原始文件（PPT/PDF/网页等）重新打包。"
            )
        data, payload_ext = found
        if payload_ext in ("html", "htm"):
            return data.decode("utf-8", "replace"), {}
        media_name = f"payload.{payload_ext}"
        page = _media_page(Path(media_name), media_name)
        return page, {media_name: data}

    if ext == "apkproj":
        prefix, marker = "app/src/main/assets/", "index.html"
    elif ext == "ipaproj":
        prefix, marker = "App/WebContent/", "index.html"
    else:
        raise RuntimeError(f"不支持从 .{ext} 反解内容")

    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        target = next((n for n in names if n.endswith(prefix + marker)), None)
        if target is None:
            raise RuntimeError("这个工程包里找不到 assets/index.html，可能是别的工具生成的")
        base = target[: -len(marker)]
        html_text = archive.read(target).decode("utf-8", "replace")
        assets = {
            name[len(base):]: archive.read(name)
            for name in names
            if name.startswith(base) and name != target and not name.endswith("/")
        }
    return html_text, assets


def _inline_bundle(html_text: str, assets: dict[str, bytes], work: Path) -> Path:
    page = work / "bundle.html"
    page.write_text(html_text, encoding="utf-8")
    for name, content in assets.items():
        target = work / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return _inline_assets(page, work, work)


def _convert_package(src: Path, dst: Path, target: str) -> None:
    html_text, assets = extract_bundle(src)
    name = _app_name(src, Options())
    with tempfile.TemporaryDirectory(prefix="ysl-conv-") as tmp:
        work = Path(tmp)
        if target == "exe":
            if assets:
                page = _inline_bundle(html_text, assets, work)
            else:
                # 自包含页面（放映页、图片页…）原样内嵌，避免重新序列化改动内容
                page = work / "bundle.html"
                # newline="" 保留原始换行，往返转换后字节完全一致
                page.write_text(html_text, encoding="utf-8", newline="")
            _compile_exe(page, "html", dst, name, "html")
        elif target == "apkproj":
            write_android_project(dst, html_text, name, extra_assets=assets)
        elif target == "ipaproj":
            write_ios_project(dst, html_text, name, extra_assets=assets)
        else:
            raise RuntimeError(f"不支持转换成 .{target}")


def exe_to_android(src: Path, dst: Path, opts: Options) -> None:
    _convert_package(src, dst, "apkproj")


def android_to_exe(src: Path, dst: Path, opts: Options) -> None:
    _convert_package(src, dst, "exe")


def exe_to_ios(src: Path, dst: Path, opts: Options) -> None:
    _convert_package(src, dst, "ipaproj")


def ios_to_exe(src: Path, dst: Path, opts: Options) -> None:
    _convert_package(src, dst, "exe")


def android_to_ios(src: Path, dst: Path, opts: Options) -> None:
    _convert_package(src, dst, "ipaproj")


def ios_to_android(src: Path, dst: Path, opts: Options) -> None:
    _convert_package(src, dst, "apkproj")


# --------------------------------------------------------------------------
# 状态查询（供界面显示）
# --------------------------------------------------------------------------
def capabilities() -> dict[str, bool]:
    return {"exe": find_csc() is not None, "apkproj": True, "ipaproj": True}


# --------------------------------------------------------------------------
# 注册
# --------------------------------------------------------------------------
def register() -> None:
    from .base import direct

    packers = {"exe": pack_exe, "apkproj": pack_android, "ipaproj": pack_ios}
    for target, func in packers.items():
        for ext in formats.all_exts():
            if ext == target:
                continue
            family = formats.family_of(ext)
            if family in ("package", "archive"):
                continue
            if family == "media" or registry.can_convert(ext, "html"):
                direct(ext, target, func, label=f"{ext.upper()} -> {target.upper()} 打包")

    # 一次互转：exe ⇄ Android 工程 ⇄ iOS 工程
    mutual = (
        ("exe", "apkproj", exe_to_android),
        ("apkproj", "exe", android_to_exe),
        ("exe", "ipaproj", exe_to_ios),
        ("ipaproj", "exe", ios_to_exe),
        ("apkproj", "ipaproj", android_to_ios),
        ("ipaproj", "apkproj", ios_to_android),
    )
    for src, dst, func in mutual:
        direct(src, dst, func, label=f"{src.upper()} -> {dst.upper()} 一次互转")
