# lens-note · 镜头笔记

<p align="center">
  <strong>拍了那么多照片，到底哪支镜头真在出片？每拍一张照片，你的器材折旧多少钱？</strong>
</p>

<p align="center">
  <a href="README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="https://github.com/AlterDarkaling/lens-note/releases">下载最新版</a>
</p>

**lens-note（镜头笔记）** 是一款面向摄影师的本地摄影复盘与器材资产管理工具。指向你的照片目录，即可一键生成**离线可交互的摄影数据复盘报告**，并在浏览器中打开**器材资产工作台**，帮你算清出片率、焦段习惯、器材保值率与单张拍摄成本。

---

## 界面预览

### 1. 摄影数据复盘报告
> 统计有效构图、出片率、年度拍摄热力图、焦段分布与镜头「真香 vs 吃灰」四象限，支持暗黑 / 浅色画报切换与长图导出。

![摄影数据复盘报告](docs/screenshots/shooting-recap.png)

### 2. 器材资产与单张成本工作台
> 浏览器本地工作台：记录购入价、现值与卖出回血，自动生成保值榜、回本榜、资产构成环图与效率象限，支持右侧多选联动筛选。

![器材资产与单张成本工作台](docs/screenshots/gear-workbench.png)

---

## 核心功能

### 摄影数据复盘（Shooting Recap）
- **出片率洞察**：结合星标与留用旗标，看清真正帮你出片的机身、镜头、焦段与单次拍摄。
- **连拍归组 & RAW+JPG 去重**：自动识别相机连拍与包围曝光并合并为 1 次有效构图（支持一键切换回原始快门数）；同目录同名 `RAW + JPG + XMP` 自动去重，绝不重复计数。
- **多软件星标融合**：自动读取图片内嵌星标、`.xmp` 边车，以及 **Lightroom Classic**（`.lrcat`）、**Capture One**、**像素蛋糕**、**酷雀 (PixPretty)**、**Luminar Neo** 中的打星与留用标记。
- **多目录汇总 & 多设备支持**：可同时汇总多个年份文件夹（如 `2025` + `2026`），自动适配相机、无人机、云台相机（如 Pocket 3）、运动相机与手机，支持变焦镜头内部焦段热力图钻取。
- **一键分享导出**：单文件离线 HTML 报告，支持 **暗黑 ↔ 浅色画报**、**中文 ↔ English** 切换与高清长图 PNG 导出。

### 器材资产工作台（Gear Workbench）
- **浏览器交互台账**：桌面端扫描照片后一键在默认浏览器打开工作台，直接行内编辑购入价、现值 / 卖出回血价、购入/卖出日期（支持 `yyyymmdd` 自动转为 `YYYY/MM/DD`）与备注。
- **单张成本与折旧分析**：自动统计总投入、当前估值、已回血、净折旧、日均损耗以及**毛 / 净单张成本**（支持按「每张」或「每成片」切换）。
- **多维榜单与可视化**：内置 **保值榜**、**单张回本榜**、**折旧与盘活预警**，以及自适应高度的**资产构成环图**与**器材效率象限**。
- **非 EXIF 器材一并记账**：支持手动录入闪光灯、控光附件、三脚架、滤镜等无 EXIF 器材，并可按「关联机身/镜头」「全库摊销」或「估算张数」参与成本分摊。
- **右侧统一多选联动筛选**：支持按关键词、持有状态、器材分类（多选）、数据来源进行筛选，顶部指标、榜单、图表与明细台账实时同步刷新；支持金额隐私打码与离线 HTML 快照导出。

---

## 快速上手

### 方式一：下载免安装版（推荐）

前往 [**GitHub Releases**](https://github.com/AlterDarkaling/lens-note/releases) 下载对应系统的压缩包（已内置运行时与 ExifTool，解压即用）：

1. **Windows (`windows-x64.zip`)**：解压后双击 `lens-note\LensNote.exe`，将照片文件夹拖入窗口即可开始扫描。
2. **macOS Apple Silicon (`macos-arm64.zip`)**：解压后将 `LensNote.app` 拖入「应用程序」。首次打开如遇系统提示，请 **右键 → 打开**，或在终端执行 `xattr -cr /Applications/LensNote.app`。
3. **Linux (`linux-x64.tar.gz`)**：解压后运行 `./lens-note/LensNote`。

> 生成的报告默认保存在个人目录的 `Documents/lens-note`（源码运行则在 `output/`），生成后会自动在默认浏览器中打开。

### 方式二：从源码运行

1. 确保系统已安装 **Python 3.9+**（源码模式需先安装 ExifTool，可执行 `python lens_note.py --install-exiftool` 自动安装）。
2. **零依赖命令行模式**：直接将照片文件夹拖到 `Start-LensNote.bat`，或在终端运行：
   ```bash
   python lens_note.py "D:\Photos\2025" "D:\Photos\2026"
   ```
3. **启动桌面 GUI 界面**：
   ```bash
   pip install -r requirements-build.txt
   python lens_note.py --gui
   ```

---

## 命令行与开发说明

<details>
<summary>点击展开常用 CLI 参数、打包脚本与测试命令</summary>

```bash
# 自动下载并安装 ExifTool
python lens_note.py --install-exiftool

# 多目录汇总生成复盘报告
python lens_note.py "D:\Photos\2025" "D:\Photos\2026"

# 跳过修图软件数据库，仅读取图片内嵌与 .xmp 星标
python lens_note.py "D:\Photos\2026" --no-db

# 忽略增量缓存，强制全量重扫
python lens_note.py "D:\Photos\2026" --no-cache

# 仅启动浏览器器材工作台服务端
python lens_note.py --gear-web

# 进入交互式终端菜单
python lens_note.py --cli

# 本地打包便携发行版
pip install -r requirements-build.txt
python scripts/build_release.py --version v1.2.0

# 运行单元测试
python -m unittest discover -s tests -v
```

</details>

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
