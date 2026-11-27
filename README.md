# YiStarLine 文件格式转换器

[![tests](https://github.com/STDEgood/YiStarLineFileTypeChange/actions/workflows/tests.yml/badge.svg)](https://github.com/STDEgood/YiStarLineFileTypeChange/actions/workflows/tests.yml)
[![license](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![python](https://img.shields.io/badge/python-3.10%2B-3776ab.svg)](requirements.txt)

一个纯 Python 实现、开箱即用的文件格式转换工具：命令行 + 图形界面双入口，
覆盖**文档、表格、图片、数据、源代码、安装包、数据库、字幕、日历联系人、压缩包**十大类
共 **85 种格式**、**3788 组可转换方向**。

**普通用户请看 [`发布/`](发布) 目录 —— 那里有双击就能用的 exe，不用装任何东西。**
（`发布/` 是构建产物，不在仓库里；克隆后运行 `python tools/build_exe.py` 即可生成）

---

## 两种用法

| 你是谁 | 用哪个 | 需要什么 |
| --- | --- | --- |
| 只想转文件 | `发布\YiStarLine转换器.exe` | 什么都不用装，双击即用 |
| 想改代码 / 扩展格式 | `main.py` + `requirements.txt` | Python 3.10+ 与几个依赖库 |

### 免安装版（给普通用户）

双击 **`发布\YiStarLine转换器.exe`** 即可。第一次启动会先看到蓝色启动画面（约 5 秒，
程序在自解压），随后进入主界面。详细图文说明见 [`使用说明.txt`](使用说明.txt)。

发给别人时，直接把 `发布` 文件夹（或 `dist\YiStarLine文件格式转换器-免安装版.zip`）
发过去就行，对方解压后双击运行，不需要 Python、不需要 Office、不需要联网。

---

## 接入 YiStarLine Account

对接的是**本机真实的 YAUA 单点登录服务**（`http://127.0.0.1:8600`，端口顺延时自动探测
8600–8629），用的是官方 Python 客户端 `integration/python/yistarline_sso.py`
（程序内也内置了一份副本，安装目录搬走也能用）。

### 用法

应用身份已经**内置在程序里**（`ylc_UUlkA7XfqUyxiY7V` / 应用名 `YiStarLine File Type Change`），
用户不需要去开发者页面创建应用，也不需要填任何应用信息：

1. 启动 YiStarLine Account 并登录；
2. 主界面点右上角头像，二选一：
   - **用浏览器登录**（推荐）：程序在 47830 起本地回调服务，打开浏览器进入
     `/sso/authorize`，你在 YAUA 页面上点「允许」后，票据自动回传到本地服务并兑换令牌；
   - **用户名密码登录**：把用户名密码交给 `/api/v1/auth/login`。

> 内置应用的回调白名单登记的是 `http://127.0.0.1:47830/sso/callback`。
> 想换成自己创建的应用：展开登录窗口里的「▸ 应用凭证」，填入自己的 `app_id` / `app_secret`，
> 并把同样的回调地址登记到新应用上。
>
> ⚠️ 回调地址**不要**写成 `http://127.0.0.1:{port}/...`：YAUA 的 `{port}` 占位符展开的是
> **它自己的端口**（8600），不是调用方的端口，只有 YAUA 自己托管的页面才有意义。
> 桌面程序必须登记一个自己监听的固定端口。
>
> 内置的 `app_secret` 是**产品身份**而非用户密钥（等价于 OAuth 的 client secret），
> 随程序分发是安装型应用的常规做法；它只用于证明"这是哪个应用"，
> 权限始终取决于登录用户本人。若怀疑泄露，可在 YAUA 里轮换密钥并发布新版程序。

凭证与令牌保存在 `%APPDATA%\YiStarLine\converter-session.json`（权限 600），
之后每次启动会用它自动续上登录状态。

### 界面上会体现为

| 位置 | 表现 |
| --- | --- |
| 右上角账号卡片 | 头像（昵称首字）、昵称、`@用户名 · 令牌剩 N 天`，点开是登录/资料面板 |
| 底部状态栏 | 绿点「已登录」/ 黄点「服务就绪待登录」/ 红点「服务未连接」，右侧显示服务地址 |
| 账号面板 | 用户名、邮箱、本应用、令牌到期、服务地址、安装目录；未登录时直接给登录表单 |
| 登录成功后 | 令牌 30 天有效，到期自动回落到「未登录」，重新登录即可 |
| 退出登录 | 调用 `/api/v1/logout` 立即作废令牌，并清除本地会话 |
| 服务没起 | 面板里给一个「启动服务」按钮，直接拉起安装目录里的 `run/start-app.vbs` |

没登录也能用全部转换功能，只是显示「未登录」。

命令行同样可用（密码用 `getpass` 交互输入，不会留在历史记录里）：

```bat
python main.py account                       :: 查看服务、安装目录、登录状态
python main.py account --browser --app-id ylc_xxx           :: 浏览器授权登录（推荐）
python main.py account --login --app-id ylc_xxx --app-secret ylsec_xxx
python main.py account --logout              :: 作废令牌并退出
```

---

## 界面

主界面分四块，常用操作都在第一屏能点到：

- **顶部**：标题 + 账号卡片（点开账号与配额）；
- **左侧**：文件列表，带「添加文件 / 文件夹 / 移除 / 清空」工具条和「开始转换」按钮；
  列表为空时显示引导区和四个常用转换快捷入口（Word→PDF、图片→PDF、表格→Excel、网页→EXE）；
- **右侧**：目标格式（含实时路径提示）、输出目录、质量、纸张、字号、覆盖开关；
- **底部**：转换进度、日志（双击日志行可直接打开结果文件）、状态栏。

快捷键：`Ctrl+O` 添加文件、`Ctrl+Enter` 开始转换、`Ctrl+Y` 账号、`Delete` 移除选中。

---

## 核心特点

| 特点 | 说明 |
| --- | --- |
| 零额外依赖 | 只用 Python 标准库 + Pillow / python-docx / openpyxl / python-pptx / lxml，无需安装 Office、Pandoc、ImageMagick、LibreOffice |
| 自研 PDF 引擎 | PDF 生成与文字提取都是自己实现的，支持中文（Type0 / UniGB-UCS2-H）、表格、图片、语法高亮、页码 |
| 智能选路 | 任意两种格式之间自动规划转换路径，例如 `xlsx → pdf`、`png → docx`、`csv → json`、`py → pdf` |
| 双入口 | 图形界面适合日常使用，命令行适合批处理与脚本调用 |
| 可扩展 | 新增一种格式通常只需要写一个「读取器」或「写入器」 |

---

## 快速开始

### 方式一：图形界面（推荐）

* **普通用户**：双击 `发布\YiStarLine转换器.exe`（免安装，见上一节）。
* **开发环境**：双击 `启动转换器.bat`，用本机 Python 运行源码。

> 也可以把文件直接拖到 exe / bat 图标上，程序会带着这些文件启动。

界面操作只有三步：

1. 点「添加文件」或「添加文件夹」把文件放进列表（可多选、可批量）；
2. 在右侧「目标格式」里选择要转成什么（下拉框只列出当前文件支持的格式）；
3. 选择输出目录，点「开始转换」。

小技巧：

- 双击列表中的行 → 打开文件或转换结果；
- 右键列表 → 打开文件所在位置 / 移除；
- 双击日志里的某一行 → 直接打开生成的文件；
- 菜单「工具 → 查看转换方案」可以看到每个文件实际会走哪条转换路径。

### 方式二：命令行

打包后的 exe 同样支持命令行（会自动接管当前控制台）：

```bat
:: 查看支持的格式
"YiStarLine转换器.exe" list

:: 单个文件：把 Word 转成 PDF
"YiStarLine转换器.exe" 报告.docx -t pdf

:: 批量
"YiStarLine转换器.exe" *.md -t docx -o 输出
```

开发环境下把 `"YiStarLine转换器.exe"` 换成 `python main.py` 即可：

```bat
python main.py --help
python main.py 报告.docx -t pdf
python main.py *.md -t docx -o 输出
python main.py script.py -t pdf          :: 源码转成带高亮的 PDF
python main.py list --from md            :: 查看某个格式能转成什么
python main.py info 报告.docx             :: 查看文件信息
```

---

## 支持的格式

| 类别 | 格式 | 说明 |
| --- | --- | --- |
| 文档 | `txt` `md` `html` `docx` `pdf` `rtf` `epub` `pptx` | 8 种格式两两互转 |
| 表格 | `csv` `tsv` `xlsx` | 多工作表、编码识别、分隔符自动嗅探 |
| 图片 | `png` `jpg` `webp` `bmp` `gif` `tif` `ico` `ppm` `tga` `jp2` `avif` `psd` | PSD 仅支持读取 |
| 数据 | `json` `yaml` `toml` `xml` `ini` | 结构化数据互转 |
| 源代码 | `py` `java` `c` `cpp` `h` `hpp` `cs` `js` `ts` `go` `rs` `php` `rb` `kt` `swift` `sql` `sh` `ps1` `lua` `scala` `vb` `dart` | 22 种语言，带语法高亮 |
| 安装包 | `exe` `dll` `apk` `ipa` `jar` `aab` | 解析出结构报告，APK/IPA/JAR 可解包成 ZIP |
| 打包目标 | `exe` `apkproj` `ipaproj` | 把内容打成可运行程序 / 可构建的工程包 |
| 数据库 | `sqlite`（`db`） | 每张表当一个工作表，可转 Excel/CSV/JSON |
| 字幕 | `srt` `vtt` `ass` | 互转 + 转文档 |
| 日历联系人 | `ics` `vcf` | 转文档表格 / JSON / CSV |
| 压缩包 | `zip` `tar` `tar.gz` `gz` `bz2` `xz` | 打包格式互转 + 单文件重新压缩 |
| 音视频 | `mp3` `wav` `m4a` `aac` `flac` `ogg` `opus` `wma` `mp4` `mkv` `avi` `mov` `webm` `wmv` `flv` | **需要系统里安装 ffmpeg**，缺省自动隐藏 |

### 跨类转换是怎么回事

同类别内部是两两互转；跨类别则通过统一的「中间模型」自动打通：

```
任意文档格式 ──读取──> 文档模型(Doc) ──写出──> 任意文档格式
                        │
表格格式 ──读取──> 表格模型(Dataset) ──写出──> 表格格式
                        │
数据格式 ──解析──> 数据对象 ──生成──> 数据格式
```

所以下面这些"看似不相关"的转换都能直接用：

| 你想要的 | 自动规划出的路径 |
| --- | --- |
| `xlsx` → `pdf` | Excel → 表格模型 → 文档模型 → PDF |
| `csv` → `docx` | CSV → 表格模型 → 文档模型 → Word |
| `md` → `xlsx` | Markdown → 文档模型 → 表格模型 → Excel |
| `png` → `docx` | PNG → 文档模型 → Word |
| `py` → `pdf` | Python → 文档模型 → PDF（带语法高亮） |
| `apk` → `json` | APK → 数据对象 → JSON（包名、版本、权限……） |
| `exe` → `md` | EXE → 文档模型 → Markdown（架构、节区、依赖 DLL） |
| `sqlite` → `xlsx` | SQLite → 表格模型 → Excel（每张表一个工作表） |
| `srt` → `docx` | SRT → 文档模型 → Word（带时间码） |
| `yaml` → `ini` | YAML → 数据对象 → INI |
| `png` → `exe` | 图片 → 打包成可双击运行的 Windows 程序 |
| `html` → `apkproj` | 网页 → 可直接构建 APK 的 Android 工程 |

---

## 打包成 EXE / 安卓 / 苹果

除了「换格式」，工具还能把内容**装进一个能双击运行的东西里**：

| 目标格式 | 产物 | 需要什么 |
| --- | --- | --- |
| `exe` | 真正的 Windows 可执行程序 | 系统自带 .NET Framework（Win10/11 默认有） |
| `apkproj` | 完整 Android Gradle 工程（ZIP） | Android Studio（构建 APK 时用） |
| `ipaproj` | Swift 源码 + 资源（ZIP） | macOS + Xcode（构建 IPA 时用） |

**EXE 是怎么做出来的？** 不是套壳，是真的编译：工具会生成一段 C# WinForms 查看器源码，
调用系统自带的 `csc.exe` 编译成原生 PE 程序，再把内容追加到程序尾部（尾部是
`[扩展名 4 字节][长度 8 字节][标记 YSLPAYLOAD]`）。生成的 exe 只有几十 KB，
双击即开，可以单独发给别人；这个尾部也让工具能把自己的产物**反解回来**再换平台打包。

```
python main.py 海报.png -t exe        # 得到一个图片查看器 exe
python main.py 网页.html -t exe       # 得到一个网页查看器 exe
python main.py 报告.md  -t exe        # Markdown 先转网页再打包
python main.py 演示.mp4 -t exe        # 解压后用系统播放器打开
python main.py 课件.pptx -t exe       # 得到一个能放映的演示程序（见下）
```

**APK / IPA 为什么给的是"工程包"？** 安卓安装包必须经 `aapt2 + d8 + apksigner` 编译签名，
iOS 必须经 Apple 的签名链路；这两套工具链没法在纯 Python 里伪造。所以工具生成的是
**可以一键构建出安装包的完整工程**（Gradle 工程 / Swift 源码），而不是一个装不上的假包。

### PPT(X) → 能放映的 EXE / APK

不是把幻灯片压成大纲，而是按原始坐标重建成**可放映的网页**，再封进程序：

| 保留什么 | 怎么做的 |
| --- | --- |
| 版式 | 形状/图片按 EMU 坐标绝对定位，整页按窗口等比缩放 |
| 文字 | 字号、粗斜体、颜色、对齐、项目符号层级；占位符位置从 slideLayout 继承 |
| 图片 | `ppt/media` 抽出后内联成 data URI（PNG/JPEG/GIF/BMP/WebP/SVG） |
| 表格 | `a:tbl` 还原成 HTML 表格 |
| 超链接 | 外部链接保留为可点击链接；站内链接跳到对应幻灯片 |
| 切换 | `p:transition` 的 fade/push/wipe/cover 映射成 CSS 过渡 |
| 入场动画 | 从 `p:timing` 的动画树算出每个形状的链式延迟，映射成 `animation-delay` |
| 交互 | ←/→/空格/Home/End 翻页、点击左右半屏翻页、页码、按 N 看备注 |

放映页的脚本只用 ES5 + CSS3，因为 EXE 里的 WebBrowser 控件是 IE11 内核；
同一份页面扔进 Android WebView 也能跑，所以 EXE 和 APK 共用一套内容。

> 动画是**尽力还原**：淡入/飞入这类 `p:animEffect` 能算准时间轴，
> 但 PPT 里路径动画、触发器交互、平滑切换（Morph）这类效果没法用 CSS 等价表达，
> 会被降级成简单的淡入。

### EXE ⇄ APK ⇄ IPA 一次互转

工具的三种产物是「同一份内容 + 不同平台外壳」，所以可以**一次互转**，不用回到原始文件：

```
python main.py 课件.exe      -t apkproj   # EXE → Android 工程
python main.py 课件.apkproj  -t exe       # Android 工程 → EXE
python main.py 课件.exe      -t ipaproj   # EXE → iOS 工程
python main.py 课件.apkproj  -t ipaproj   # Android 工程 → iOS 工程
```

互转时会从产物里把内容取出来（exe 读尾部载荷，工程包读 `assets/index.html`），
再按目标平台重新封装，内容字节级不变。

> 注意：这**只对本工具生成的文件有效**。随便一个别人做的 exe 转 apk 没有意义
> （就像不能把 .doc 转成 .mp3）——那种情况工具会明确报错，而不是产出一个坏包。
> 任意 exe/apk/ipa 仍然可以「拆开分析」：转成报告（md/json/html）或解包成 ZIP。

---

---

## 源代码转换：能做到什么、不能做到什么

**能可靠做到**

- 22 种语言的源码 → 任意文档格式（Markdown / HTML / PDF / Word / EPUB / RTF / TXT），
  PDF 与 HTML 里带**真正的语法高亮**（关键字、字符串、注释、数字、函数名分别着色）。
- 同语言转换 = **规范化重排**：Python 用标准库 `ast` 解析后重新生成（等价于一次格式化），
  其他语言做行尾空白、空行折叠等清理。
- 跨语言转换 = **结构骨架迁移**：提取类名、继承关系、函数签名、注释与文档字符串，
  按目标语言语法生成骨架（Python / Java / C / C++ / C# / JavaScript / TypeScript 有专门生成器，
  其他语言生成结构化注释骨架）。

**不能做到（也请别指望）**

- 不会把业务逻辑"翻译"成另一种语言。骨架里的函数体是 `TODO` 占位，
  因为这是编译器的活儿，不是格式转换的活儿。它的定位是**迁移时的起点**，不是成品。
- 如果目标语言没有专门生成器，输出是注释形式的骨架，方便人工照着写。

---

## 安装包 / 可执行文件：转换成什么

这些是二进制，没法变成"文档内容"，所以本工具转换成的是**结构化分析报告**：

| 输入 | 报告内容 |
| --- | --- |
| `exe` / `dll` | PE32/PE32+、目标架构（x86/x64/ARM64）、子系统、入口地址、镜像基址、编译时间、是否 .NET、节区表、**导入的 DLL 列表** |
| `apk` | 包名、版本号/版本码、最低与目标 SDK、**权限清单**、组件清单、DEX 数量、原生库架构、签名文件 |
| `ipa` | Bundle ID、应用名、版本号、构建号、最低系统、支持设备、SDK、URL Scheme、动态库 |
| `jar` / `aab` | 条目数、类文件数、MANIFEST 里的主类与版本 |

报告本身是文档模型，所以能继续转成 `md` / `txt` / `json` / `docx` / `pdf` / `xlsx`；
`apk` / `ipa` / `jar` / `aab` 还能直接**重打包成 ZIP**（等价于解包）。

---

## 常用选项

命令行参数与图形界面选项一一对应：

| 参数 | 说明 | 默认 |
| --- | --- | --- |
| `-t, --to` | 目标格式 | 必填 |
| `-o, --out` | 输出目录；若带已知后缀则视为输出文件名 | 源文件同目录 |
| `-Q, --quality` | 图片质量 / PDF 图片质量，1–100 | 85 |
| `--page-size` | 纸张：`a4` `a3` `a5` `b5` `letter` `legal` | a4 |
| `--font-size` | 正文字号（pt） | 11 |
| `--margin` | 页边距（cm） | 2.0 |
| `-e, --encoding` | 文本输出编码 | UTF-8 |
| `--delimiter` | CSV 分隔符 | 自动识别 |
| `--sheet` | 只转换指定工作表 / 数据表 | 全部 |
| `-f, --force` | 允许覆盖同名文件 | 否（自动改名 `xxx (1).pdf`） |
| `-n, --dry-run` | 只显示转换方案 | — |
| `-q, --quiet` | 精简输出 | — |

---

## 转换质量与已知限制

**文档类**

- Word → 其他：标题层级、粗体/斜体/下划线/删除线、超链接、列表、表格、引用都能保留；
  图片会作为图片块保留（转到 PDF/HTML 时可显示）。
- PDF 读取：只提取**文字**并还原成段落，不保留字体、颜色、图片、表格结构。
  扫描件（纯图片 PDF）无法提取，会给出明确提示。
- PPTX：以「每页标题 + 要点」的粒度映射；复杂版式、动画、母版不保留。
- EPUB：生成符合 EPUB 3.0 结构的电子书（未压缩 mimetype + OPF + NAV + 每章 XHTML）。

**表格 / 数据库**

- 编码自动识别（UTF-8 / UTF-8-BOM / GB18030 / Big5 / CP1252）。
- 只支持 `.xlsx`，不支持老式 `.xls`（需要额外装 `xlrd`）。
- SQLite 读取是只读打开；写库时会按列内容推断 INTEGER / REAL / TEXT 类型。

**其他**

- 图片：自动处理 EXIF 方向、透明通道（转 JPEG 时垫白底）、GIF/WebP 动图转换。
- 压缩包：只做重新打包/重新压缩，不解包到磁盘。
- 安装包：只做静态分析，不反编译、不运行、不脱壳；加固/加壳的 APK 可能解析不到清单。
- 音视频：需要 ffmpeg，未安装时相关格式不会出现在可选列表里。
- YAML：内置了简化解析器（覆盖常见配置文件语法）；如果装了 `PyYAML` 会自动优先使用。

---

## 项目结构

```
YiStarLineFileTypeChange/
├── main.py                    程序入口（GUI / 命令行 / 打包后的 console 接管）
├── 启动转换器.bat             Windows 下一键启动（用本机 Python 跑源码）
├── 使用说明.txt               给普通用户的图文说明（会一起打进发布包）
├── requirements.txt           依赖清单
├── assets/                    应用图标与启动画面
├── 发布/                      发布目录：免安装 exe + 说明书 + 示例文件
├── dist/                      编译产物（exe 与发布压缩包）
├── tools/
│   ├── build_exe.py           一键构建免安装 exe 与发布包
│   └── make_icon.py           生成图标与启动画面
├── samples/                   示例文件
│   ├── 示例文档.md            文档、表格、配置、数据、图片、字幕、源码示例
│   ├── 示例代码/              C / C++ / Java / C# 四个版本的任务清单
│   ├── 示例文档.pdf           已生成的效果预览（Markdown 转 PDF）
│   └── 示例脚本.pdf           已生成的效果预览（Python 转 PDF，带语法高亮）
├── tests/                     单元测试与集成测试
│   ├── test_core.py           格式表、注册表、工具函数、YAML
│   ├── test_convert.py        文档 / 表格 / 数据 / 图片 / 压缩包 / 命令行
│   └── test_extended.py       源码 / 安装包 / 数据库 / 字幕 / 日历联系人
└── yslconvert/
    ├── formats.py             格式定义（85 种）
    ├── registry.py            转换图：注册、选路（Dijkstra）、代价模型
    ├── model.py               统一中间模型 Doc / Dataset
    ├── runner.py              识别格式 → 规划路径 → 执行转换
    ├── account.py             YiStarLine Account（YAUA SSO）接入
    ├── cli.py                 命令行界面
    ├── gui.py                 图形界面（Tkinter）
    ├── util.py                编码识别、路径处理等
    ├── vendor/
    │   └── yistarline_sso.py  官方 SSO 客户端的内置副本
    └── converters/
        ├── base.py            注册辅助函数
        ├── bridges.py         文档模型 ↔ 表格模型
        ├── textfmt.py         TXT / RTF
        ├── markdown.py        Markdown 解析与渲染
        ├── htmlfmt.py         HTML 解析与生成（含代码高亮渲染）
        ├── docx_io.py         Word 读写
        ├── pptx_io.py         PowerPoint 读写
        ├── pdffmt.py          PDF 生成 + PDF 文字提取
        ├── epub.py            EPUB 读写
        ├── tabular.py         CSV / TSV / XLSX
        ├── datafmt.py         JSON / YAML / TOML / XML / INI
        ├── yamlmini.py        内置简化 YAML 解析器
        ├── images.py          图片转换（Pillow）
        ├── archives.py        压缩包互转
        ├── media.py           音视频（ffmpeg，可选）
        ├── code.py            22 种源码：高亮、结构解析、骨架生成
        ├── binaries.py        PE / APK(AXML) / IPA / JAR 分析
        ├── sqlitedb.py        SQLite 读写
        ├── subtitles.py       SRT / VTT / ASS
        ├── pim.py             iCalendar / vCard
        └── packaging.py       打包成 EXE / Android 工程 / iOS 工程
```

---

## 构建发布版

```bat
python tools\build_exe.py
```

脚本会自动完成：

1. 找到本机的 PyInstaller（装在别的 Python 里也能借用），把它的纯 Python 依赖
   复制到 `build\_pylibs`，避免污染运行环境；
2. 用 PyInstaller 打包成**单文件、无控制台、带启动画面**的 exe；
3. 把 exe、`使用说明.txt`、示例文件整理进 `发布\`；
4. 生成 `dist\YiStarLine文件格式转换器-免安装版.zip`（约 27 MB）。

打包后的 exe 有两种行为：

* **双击**（无参数）→ 只弹图形界面，不出现黑色控制台；
* **在命令行带参数**（如 `exe list`）→ 自动 `AttachConsole` 接管父控制台，正常输出文字。

构建时特意做了隔离：早期版本因为 PyInstaller 从另一个 Python 安装里抓到了不兼容的
Pillow / lxml，导致打包后图片和 Word 功能失效；现在依赖只从运行环境里取，
并显式 `--collect-all lxml`、`--collect-data docx/pptx/openpyxl` 以带上 C 扩展和模板文件。

---

## 运行测试

```bat
python -m unittest discover -s tests -v
```

当前覆盖：格式识别与选路、文档链往返、表格链、数据链、图片链、压缩包链、
源码高亮与结构转换（含人工构造的二进制 AXML 验证）、PE/IPA/JAR 分析、
SQLite 往返、字幕与日历联系人、打包成 EXE / Android / iOS 工程、
命令行参数、各种错误输入。
全部 **91 个用例通过**。

---

## 如何扩展新格式

以「增加 ODS 表格读写」为例，只需要三步：

1. 在 `yslconvert/formats.py` 的 `_SPECS` 里登记：

```python
("ods", "OpenDocument 表格", "table", "table", "LibreOffice 表格"),
```

2. 在 `converters/tabular.py` 里实现读写并注册：

```python
def read_ods(path, opts): ...      # 返回 Dataset
def write_ods(dataset, path, opts): ...

def register():
    ...
    table_reader("ods", read_ods)
    table_writer("ods", write_ods)
```

3. 完成。`ods → pdf`、`ods → json`、`csv → ods` 等所有路径会自动出现在
选路结果、命令行 `list` 和图形界面下拉框里。

---

## 常见问题

**Q：双击 bat 没反应 / 报 "No Python with required packages was found"？**

说明系统里找不到装好依赖的 Python。请先安装 Python 3.10+，然后在项目目录执行：

```bat
pip install -r requirements.txt
```

如果 Python 装在非标准位置，可以设置环境变量 `YSL_PYTHON` 指向 `python.exe` 的完整路径。

**Q：转换出来的 CSV 用 Excel 打开中文乱码？**

CSV 默认输出为带 BOM 的 UTF-8（Excel 能正确识别）。若仍乱码，可以显式指定编码：
`python main.py a.xlsx -t csv -e gbk`。

**Q：PDF 转换后是空的？**

源 PDF 很可能是扫描件（页面里只有图片没有文字层）。这种情况需要先做 OCR，本工具不做 OCR。

**Q：Python 转 Java 出来的代码跑不了？**

这是预期行为。跨语言只做结构骨架，函数体是 TODO，需要人工补全（原因见上文
「源代码转换：能做到什么、不能做到什么」）。

**Q：想转音频 / 视频？**

安装 ffmpeg 并把它加到 PATH，重新打开程序即可，相关格式会自动出现。

---

## 许可

本项目为个人工具，可自由使用和修改。
