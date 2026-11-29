# lens-note 极简桌面 GUI 与跨平台免安装发行版设计文档

- **日期**: 2026-11-29
- **状态**: 待用户最终审批
- **架构路线**: **Python 统一核心（纯标准库） + Qt (`PySide6`) 跨平台桌面壳 + 预置 ExifTool 免安装压缩包**

---

## 1. 背景与目标（Intent & Why）

目前 `lens-note` 是一个纯 Python CLI 工具：无参数启动会进入黑框终端菜单（`lens_note.py:interactive_menu`），依赖本机已安装 Python 3.9+ 以及外部 ExifTool。这导致普通摄影用户在 GitHub Releases 页面无法直接下载运行。

本次迭代的核心目标是：**采用“Python 统一核心 + Qt 跨平台桌面壳 + 免安装压缩包”架构，在 GitHub Releases 提供高颜值、真正“下载解压即用”的多平台桌面版本**（支持直接拖拽文件夹进窗口，无需预先安装 Python，也无需手动配置 ExifTool）。

### 核心目标 (Goals)
1. **统一无依赖 Python 核心 + 现代 Qt 桌面壳**：
   - 底层扫描、去重、读库、连拍折叠与 HTML 报告构建（`src/` 与 CLI `lens_note.py`）**100% 保留 Python 标准库零依赖**。
   - 桌面交互壳（`src/gui_qt.py`）使用 **PySide6 (Qt 6)**，在 Windows / macOS / Linux 上提供一致的暗房极简视觉、原生 HiDPI/Retina 清晰度、以及**直接将照片文件夹拖入窗口**的原生体验。
2. **真正“下载即用”的免安装压缩包**：
   - Releases 分发便携压缩包（Windows `.zip`、macOS `.app` `.zip`、Linux `.tar.gz`），包内已包含 Python 运行时、精简裁剪后的 Qt 运行库以及对应平台的官方 **ExifTool**，解压后双击直接可用，无需安装向导、无需注册表写入、无需首次联网下组件。
3. **跨平台兼容与目录隔离**：
   - 冻结态（PyInstaller `--onedir`）正确分离只读捆绑资源（`templates/`、`gear_aliases.json`、`tools/`）与可写用户配置/缓存（系统用户数据目录）及输出报告（`~/Documents/lens-note`）。
   - Windows GUI 后台调用 ExifTool 严禁闪黑框（`CREATE_NO_WINDOW`）；macOS 兼容 Finder 启动环境与 ad-hoc 签名提示。
4. **跨平台星标库读库范围（已确认 macOS 方案一）**：
   - macOS 实机支持覆盖 **Lightroom Classic（`.lrcat`）**、**Capture One（`ZMACROOT` + `ZWINROOT`）**、**像素蛋糕（PixCake `~/Library/Application Support/...`）**，外加照片内嵌 EXIF 与 `.xmp` sidecar。
   - PixPretty 与 Luminar Neo 在非 Windows 平台提供通用 POSIX `/` 绝对路径兼容（确保跨平台单元测试全绿），不猜测其未验证的 macOS 私有卷编码。
5. **全自动 GitHub Releases 构建与发布**：
   - 推送 `v*` 标签或手动触发 GitHub Actions 工作流时，自动跑完测试、三平台构建与冒烟校验，并自动上传发布包与 `SHA256SUMS.txt` 到 GitHub Releases。

### 非目标 (Non-Goals)
- 不把交互式 HTML 复盘图表本身嵌进桌面窗口（继续通过系统默认浏览器展示单文件离线 HTML 报告，完整保留 2x PNG 导出与现有交互）。
- 不分别用 C#/WinUI 与 SwiftUI 维护多语言独立原生 UI 工程（单套 Qt 跨平台桌面壳即可覆盖三端体验并避免三端 UI 漂移）。
- 不修改用户的照片文件、Sidecar `.xmp` 或任何修图软件数据库（保持 100% 只读）。
- 不配置商业 EV 代码签名证书或 Apple 公证服务（在 Release 说明中给出未签名提示放行方式；macOS CI 构建后执行 ad-hoc 签名）。

### 反目标 (Anti-Goals)
- **拒绝打包整套重型 Qt 模块**：必须通过 PyInstaller excludes 剔除 `QtWebEngine`、`QtQuick`、`QtQml`、`Qt3D`、`QtMultimedia`、`QtSql`（`sqlite3` 使用 Python 标准库）等无关模块，控制压缩包体量在精简区间（目标约 40–70 MB）。
- **拒绝向只读压缩包或 `.app` 内部写入用户数据**：确保用户覆盖新版压缩包升级时，历史目录配置与增量 EXIF 缓存不丢失、不报权限错误。
- **拒绝在 Releases 压缩包内塞入第二个黑框 CLI 可执行文件**：Windows 压缩包只保留唯一的桌面入口 `LensNote.exe`，避免普通用户误点混淆。

---

## 2. 技术路线对比与选型 (Approaches)

| 方案 | 运行体量 | UI 质感与拖放体验 | 维护成本 | 结论 |
| :--- | :--- | :--- | :--- | :--- |
| **A. Python 纯标准库核心 + Qt (`PySide6`) 壳 + 免安装压缩包** | ~45–70 MB（裁剪 Qt 模块后） | 现代暗房质感、Retina 清晰、**原生支持拖入文件夹** | 单套 Python 代码，三端一致 | **选定** |
| **B. Python 核心 + Tkinter (`stdlib`) + 免安装压缩包** | ~20–25 MB | 控件较复古，不支持原生外部文件夹拖入窗口 | 单套代码，但桌面质感偏工具脚本 | 备选放弃 |
| **C. Python 核心 + WinUI/SwiftUI 分语言原生壳** | ~25–40 MB | 100% 原生 | 需维护多语言 UI + 进程通信管道，成本过重 | 放弃 |
| **D. `pywebview` 内嵌 HTML 看板客户端** | ~50–80 MB | 一体化窗体，但受 WebView2 限制且破坏离线 PNG 导出 | 需改写 HTML 导出桥接 | 放弃 |

---

## 3. 总体架构与核心设计 (Detailed Design)

### 3.1 模块划分与职责

| 模块 | 路径 | 职责与改动 |
| :--- | :--- | :--- |
| 运行时路径管理 | `src/app_paths.py`（新增） | 区分源码态与 PyInstaller 冻结态的只读资源目录、`tools/` 目录、用户配置/缓存目录、报告输出目录 |
| Qt 桌面控制壳 | `src/gui_qt.py`（新增） | 基于 `PySide6`（QtWidgets）的极简暗房风窗口、拖拽文件夹支持、后台 `QThread` / `threading` + Qt 信号进度更新、中英切换 |
| 版本常量 | `src/version.py`（新增） | 统一版本号常量（默认 `"dev"`，构建打包时注入 Release tag 版本） |
| 主入口与打包入口 | `lens_note.py` | 1) 保留纯标准库 CLI 全量功能（参数执行、`--cli` 菜单）；2) 无参或 `--gui` 启动 Qt GUI（缺少 PySide6 时友好提示并可回退 CLI 菜单）；3) 增加非控制台 `--smoke-test <marker_file>` 供 CI 验证打包产物 |
| 扫描引擎 | `src/exif_scanner.py` | 1) 增加可选 `progress_callback` 回调（兼容保留原有 stdout 输出）；2) Windows subprocess 统一加 `CREATE_NO_WINDOW` |
| ExifTool 查找与安装 | `src/exiftool_setup.py` | 1) 优先查找冻结包 `tools/`（Windows `exiftool.exe`；macOS/Linux `exiftool` + `lib/`）；2) 补充 macOS Homebrew 绝对路径兜底；3) 增加 macOS/Linux 官方 `.tar.gz` 安装兜底；4) Windows 子进程加 `CREATE_NO_WINDOW` |
| 多软件星标读库 | `src/rating_sources.py` | 补充 macOS `~/Library/Application Support/` 路径发现（PixCake）；Capture One 自适应 `ZMACROOT` / `ZWINROOT`；修复 PixPretty/Luminar 在 POSIX `/` 路径下的兼容（修复现有单测在 Linux/macOS CI 下失败问题） |
| 双语词条 | `src/i18n.py` | 增补桌面 GUI 文案、拖拽提示、ExifTool 状态、进度阶段与错误弹窗词条 |
| 打包与依赖清单 | `requirements-build.txt`、`packaging/build_release.py`、`packaging/lens_note.spec` | 分离“开发/打包依赖”（`PySide6`、`pyinstaller`）；编写一键拉取官方 ExifTool、裁剪打包 Qt 与封装便携压缩包的脚本 |
| GitHub Actions 发布 | `.github/workflows/release.yml` | 单元测试 Job -> Win/macOS/Linux 三平台构建与冒烟 Job -> Releases 发布 Job |

---

### 3.2 极简 Qt 桌面壳设计 (`src/gui_qt.py`)

#### 交互与视觉规格
- **窗口**：默认 `680 × 560`（最小 `580 × 480`），开启高分屏缩放；支持**直接从桌面/Finder/资源管理器把一个或多个文件夹拖入窗口任意位置**自动加入扫描列表（自动去重并提示非目录项已忽略）。
- **暗房样式表 (QSS)**：
  - 主底色 `#121110`，卡片 `#1C1A17`，分割边框 `#2E2A25`，圆角 `10px`
  - 主文字 `#EDE7DD`，次文字 `#9C9284`，强调琥珀金 `#D4A359`，成功 `#4EA874`，警告 `#D96B52`
  - 字体栈：Windows `Microsoft YaHei UI` / `Segoe UI`，macOS `PingFang SC` / `SF Pro Text`，Linux `Noto Sans CJK SC` / `Sans Serif`
- **布局结构（单屏无滚动、极简 3 段式）**：
  1. **顶栏**：`lens-note · 镜头笔记` + 版本标签（如 `v1.1.0`）+ 右侧 `[ 中文 / EN ]` 语言切换按钮。
  2. **配置卡片**：
     - 照片文件夹列表（显示完整路径，支持多选删除与拖拽放入，附高亮虚线拖放提示区）+ `[ + 添加文件夹 ]`、`[ 移除 ]`、`[ 清空 ]`。
     - 排除关键词输入框（单行逗号分隔，默认占位提示 `backups, lightroom, clip...`）。
     - 选项开关：`[x] 增量 EXIF 缓存`、`[x] 读取修图软件星标库 (Lightroom / Capture One / 像素蛋糕等)`。
     - ExifTool 就绪状态行（预置打包状态下直接亮绿灯 `● ExifTool 已就绪 (vXX.XX)`；仅源码环境缺失时展示 `[ 自动安装 ExifTool ]`）。
  3. **进度与动作栏**：
     - 细长琥珀金进度条 + 单行阶段状态文案（发现文件 -> 缓存匹配 -> ExifTool 并发进度 `done/total` -> 读库合并 -> 完成）。
     - 3 行紧凑摘要框（逻辑照片数、RAW+JPG 去重、打星留用率、耗时与 HTML 输出路径，不堆砌终端日志）。
     - 底部动作按钮：**`生成并打开报告`**（主按钮）、**`强制全量重扫`**、**`打开上次报告`**、**`打开报告目录`**。

#### 线程模型
- 扫描工作放在后台线程（`QThread` 或 `threading.Thread` + `QObject` 信号槽），严禁在工作线程直接操作 Qt 控件。
- 扫描期间锁定目录列表、语言切换与扫描按钮；结束后在主线程刷新摘要并自动打开生成好的 HTML 报告。

---

### 3.3 Windows / macOS / Linux 入口与免安装压缩包规范

#### 入口与流保护 (`lens_note.py`)
- **打包态（`frozen == True`）的流安全**：Windows `--windowed` 下 `sys.stdout` / `sys.stderr` 可能为 `None`。入口在解析前检查若为 `None` 则安全重定向到 `os.devnull`（或内部日志缓冲），确保 `argparse` 等标准库绝不抛出 `AttributeError: 'NoneType' object has no attribute 'write'`。
- **单入口命令行行为（我们的工程决策）**：
  - Releases 免安装压缩包仅提供**唯一桌面主程序**（Windows: `LensNote.exe`，macOS: `LensNote.app`，Linux: `LensNote`）。
  - 双击直接打开桌面 GUI；若把一个或多个照片文件夹直接拖拽到 `LensNote.exe` / 命令行参数传给它，则打开桌面 GUI 并自动把这些文件夹加入当前目录列表（立即可点生成或自动选中）。
  - 源码直接运行 `python lens_note.py`：带目录参数时维持原有终端无头批处理模式；无参数时若已安装 `PySide6` 则打开 GUI，未安装则友好提示并进入现有终端交互菜单 `--cli`。
  - 增加内部非交互参数 `--smoke-test <out_json>`：校验资源文件（`report_template.html`、`gear_aliases.json`）、`resolve_exiftool()` 是否找到预置 ExifTool 并执行 `exiftool -ver`，把结果写入 `<out_json>` 后以退出码 `0` 退出（用于 CI 打包后无需显示器即可做全链路冒烟检查）。

#### 压缩包目录结构（免安装绿色便携）
- **Windows (`lens-note-<tag>-windows-x64.zip`)**：
  ```text
  lens-note/
  ├── LensNote.exe
  ├── _internal/         # 精简后的 Python + PySide6 + templates + gear_aliases.json
  └── tools/             # 预置官方 Windows 64-bit exiftool.exe + exiftool_files/
  ```
- **macOS (`lens-note-<tag>-macos-arm64.zip`)**：
  ```text
  LensNote.app/
  └── Contents/
      ├── Info.plist     # NSHighResolutionCapable=True, CFBundleShortVersionString
      ├── MacOS/LensNote
      ├── Frameworks/    # 精简后的 Python + PySide6
      └── Resources/
          ├── templates/report_template.html
          ├── gear_aliases.json
          └── tools/     # 预置官方 Image-ExifTool 纯 Perl 脚本 + lib/ (0755)
  ```
- **Linux (`lens-note-<tag>-linux-x64.tar.gz`)**：
  ```text
  lens-note/
  ├── LensNote
  ├── _internal/
  └── tools/             # 预置官方 Image-ExifTool + lib/ (0755)
  ```

---

### 3.4 路径解析与数据持久化 (`src/app_paths.py`)

| 数据类型 | 源码态 (`frozen == False`) | 免安装压缩包态 (`frozen == True`) |
| :--- | :--- | :--- |
| 只读内置资源 (`templates/`、`gear_aliases.json`) | `PROJECT_ROOT` | `sys._MEIPASS` / `.app/Contents/Resources` |
| 预置 `tools/` | `PROJECT_ROOT / "tools"` | `exe_dir / "tools"` 或 `.app/Contents/Resources/tools` |
| `config.local.json` 与 `cache/exif_cache.json` | `PROJECT_ROOT` | `%LOCALAPPDATA%\lens-note` (Win) / `~/Library/Application Support/lens-note` (macOS) / `~/.local/share/lens-note` (Linux) |
| 生成的 HTML 报告目录 | `PROJECT_ROOT / "output"` | `~/Documents/lens-note`（找不到则回退至用户数据目录 `/output`） |

---

### 3.5 ExifTool 跨平台预置与 CI 构建流水线

1. **PyInstaller 裁剪清单 (`packaging/lens_note.spec`)**：
   - Excludes：`PySide6.QtWebEngineCore`, `PySide6.QtWebEngineWidgets`, `PySide6.QtQuick`, `PySide6.QtQml`, `PySide6.Qt3DCore`, `PySide6.QtMultimedia`, `PySide6.QtBluetooth`, `PySide6.QtNfc`, `PySide6.QtPositioning`, `PySide6.QtSensors`, `PySide6.QtSerialPort`, `PySide6.QtSql`, `PySide6.QtTest`, `PySide6.QtPdf`, `tkinter`。
2. **ExifTool 预置验证**：
   - Windows 构建机拉取官方 `exiftool-<ver>_64.zip` 解压到 `tools/`。
   - macOS / Linux 构建机拉取官方 `Image-ExifTool-<ver>.tar.gz` 提取 `exiftool` 与 `lib/` 到 `tools/` 并 `chmod 0755`。
3. **GitHub Actions (`.github/workflows/release.yml`)**：
   - `test` job：在 `ubuntu-latest` 与 `windows-latest` 执行 `python -m unittest discover -s tests -v`（确保跨平台测试全绿）。
   - `build` matrix：`windows-latest`、`macos-latest`、`ubuntu-latest` 执行 `python packaging/build_release.py --version <tag>`，解压产物并执行 `LensNote --smoke-test smoke.json` 校验 ExifTool 与资源完整就绪。
   - `release` job：推送 `v*` 标签时生成 `SHA256SUMS.txt`，自动创建 GitHub Release 并附带三平台压缩包与使用说明（含 macOS 未签名放行指引 `右键打开` / `xattr -cr`）。

---

## 4. 我替你先敲定的工程默认项（供审阅核对）

1. **桌面主程序单入口（不附带第二个 CLI exe）**：Windows 压缩包只提供唯一的 `LensNote.exe`，支持把文件夹直接拖进窗口或拖到 `.exe` 上预填；命令行批量工具定位由 `python lens_note.py` 保留。
2. **Qt 模块裁剪**：打包时排除 `QtWebEngine`、`QtQuick`、`QtMultimedia`、`Qt3D` 等重型模块，在保留完整桌面控件和拖放体验下尽量压缩下载体积。
3. **报告输出落点**：免安装版默认将生成的 HTML 报告存入 `~/Documents/lens-note`（我的文档/文稿下），并在 GUI 提供「打开上次报告」和「打开报告目录」按钮，避免埋在隐藏的 `AppData`/`Library` 目录里找不到。
4. **POSIX 跨平台星标测试修复**：同步修复 `src/rating_sources.py` 与 `tests/test_suite.py` 中对 Windows 盘符的硬编码假设，确保 GitHub Actions 的 Linux 与 macOS 测试矩阵顺利通过。

---

## 5. 留给实施阶段的细节 (Left to the Builder)

- `src/gui_qt.py` 的精细布局边距、拖拽高亮动效与图标生成（可选构建期用纯 Python/Qt 绘制简约相机光圈图标 `.ico` / `.icns`）。
- PyInstaller spec 对各平台 Qt 插件的必要保留列表（如 Windows `qwindows.dll` / macOS `qcocoa.dylib` / Linux `libqxcb.so`）并在 CI 冒烟环节校验。
- 为新增路径解析、进度回调、Capture One `ZMACROOT`、ExifTool 多平台发现与 GUI 状态逻辑补充自动化单元测试（CI 无头环境下可稳定运行）。
