# 器材资产估值与单张成本页设计文档（Gear Ledger & Cost Estimator）

## 1. 背景与目标（Intent & Why）

`lens-note` 目前已经能够从照片 EXIF 与本地修图数据库中提取各相机机身、镜头的拍摄张数、高星/Pick 出片数与服役时间线，但摄影师在盘点装备、决定“留还是出”、以及衡量灯光/三脚架等辅助投入时，仍缺乏财务与成本维度。

本特性在 `lens-note` 中新增一套**本地器材资产账本与独立成本评估页面**：
- 录入各类摄影器材的**购入价**、**当前估值（或已出掉的回血价格）**、**购入/出手日期**；
- 除 EXIF 自动识别的机身/镜头外，支持手动添加**灯具、控光附件、三脚架、配件**等非 EXIF 器材；
- 同时从**投入占用**、**真实净折旧损耗**、**日均/年化持有成本**三个视角，计算单品及全局的单张拍摄成本与单张成片成本；
- 全程保持**价格隐私隔离**：资产价格保存在本地独立账本，仅在桌面端资产页与单独生成的《器材估值与成本报告》HTML 中展示，不进入原本用于分享的年度摄影复盘 HTML。

## 2. 范围约束（Goals / Non-Goals / Anti-Goals）

### Goals
1. **免手动录入 EXIF 器材**：自动同步扫描快照（`gear_usage_snapshot.json`）及增量缓存（`cache/exif_cache.json` + `user_aliases.json`）中的规范化机身与镜头名单及张数/成片数，用户只需补填价格与日期。
2. **支持非 EXIF 器材（灯具/附件）**：支持手动新增与分类管理（`lighting` 常亮灯/闪光灯、`modifier` 柔光箱/灯罩/引闪、`support` 三脚架/云台、`accessory` 滤镜/存储卡/其他），并支持三种成本归属方式：计入全库资产总池（默认）、关联至指定机身/镜头、或手动填估算张数。
3. **双口径成本 + 持有时长指标**：
   - 区分「购入占用单张成本」与「真实净折旧单张成本（含保值率、浮盈浮亏、已出回血）」；
   - 基于购入日期（及出手日期或报告生成日）计算持有天数、日均/月均折旧与年化折旧率（持有满 30 天以上显示，避免短时持有产生畸高百分比）。
4. **零重复计价的资产汇总**：单张照片同时消耗机身与镜头，绝不将各单品的“单张成本”简单相加；全局资产单张成本一律使用 `总投入或总净折旧 ÷ 全局去重逻辑张数/出片数`。
5. **独立界面与离线单文件输出**：
   - Qt 桌面端顶部增加页面切换（`扫描与生成` | `器材资产`），延续现有 4 套主题与中英文切换；
   - 可一键生成独立离线 HTML 文件 `lens-note-gear-ledger.html`（跟随现有 `get_output_dir()` 输出路径）。

### Non-Goals（首版明确不做）
- 不接入任何在线二手行情爬取、电商价格 API 或汇率接口（保持 100% 离线，支持自定义单币种符号，默认 `¥`）。
- 不做按单张照片手工标记“本张是否开灯/用了哪盏灯”的功能，也不做商业接单收支/税费流水管理。
- 不给独立《器材估值与成本页》HTML 增加社交分享 PNG 海报导出（财务明细定位为个人私密盘点，而非公开发朋友圈）。
- 不改动现有图片文件、XMP、修图软件数据库，也不修改现有主年度报告 `templates/report_template.html` 的结构与数据。

### Anti-Goals
- 禁止把任何购入价/估值字段写入原有 `report_template.html` 报告 JSON。
- 禁止在未去重/未折叠口径混用时误导用户，应在桌面端与独立 HTML 中保持一致的「连拍折叠 / 原始快门」口径切换。

## 3. 方案对比与选定（Approaches）

| 方案 | 架构方式 | 优点 | 缺点 / 风险 | 结论 |
| :--- | :--- | :--- | :--- | :--- |
| **方案 A（选定）** | 桌面端独立「器材资产」Tab 管理本地 `gear_ledger.json`，并输出独立离线 HTML《器材估值与成本页》 | 1. 价格与分享向主报告物理隔离，不误泄隐私<br>2. 自动同步扫描到的机身/镜头免手打<br>3. 既可在桌面端直接增删改算，又有一份可随时双击归档查看的独立可视化 HTML | 需要新增一套轻量的资产报告 HTML 模板 | **采用** |
| 方案 B | 集成在现有主 HTML 报告顶部做第二个 Tab，通过桌面端开关决定是否写入价格 | 全库只需维护单一 HTML 文件 | 有把含价格版本误发给他人的隐私风险；多份历史报告之间价格难统一同步 | 放弃 |
| 方案 C | 仅在 Qt 桌面端内置资产计算表，不输出 HTML | 实现最省事，无需维护第二套前端模板 | Qt 表格缺乏丰富的可视化图表，也无法脱离主程序独立留档或全屏浏览 | 放弃 |

## 4. 数据模型与持久化设计

所有数据文件均存于 `src/app_paths.py` 定义的 `get_app_data_dir()` 目录（开发模式为项目根目录，打包模式为 OS 用户应用数据目录）：

### 4.1 `gear_ledger.json`（`get_gear_ledger_path()`）
```json
{
  "version": 1,
  "currency": "¥",
  "updated_at": "2026-12-12T22:30:00",
  "items": [
    {
      "id": "exif_lens:Sony FE 35mm f/1.4 GM",
      "name": "Sony FE 35mm f/1.4 GM",
      "source": "exif_lens",
      "exif_key": "Sony FE 35mm f/1.4 GM",
      "category": "lens",
      "status": "owned",
      "purchase_price": 9800.0,
      "current_value": 7900.0,
      "purchase_date": "2024-05-12",
      "sold_date": "",
      "allocation_mode": "exif",
      "linked_exif_keys": [],
      "custom_shots": 0,
      "custom_keepers": 0,
      "notes": ""
    },
    {
      "id": "manual:a1b2c3d4",
      "name": "Godox AD300Pro",
      "source": "manual",
      "exif_key": "",
      "category": "lighting",
      "status": "owned",
      "purchase_price": 2600.0,
      "current_value": 1900.0,
      "purchase_date": "2025-01-18",
      "sold_date": "",
      "allocation_mode": "global",
      "linked_exif_keys": [],
      "custom_shots": 0,
      "custom_keepers": 0,
      "notes": "外拍主灯"
    }
  ]
}
```
关键字段约束：
- `source`：`"exif_camera"` | `"exif_lens"` | `"manual"`。
- `exif_key`：对应 `GearNormalizer` 规范化后的显示名（与报告中的相机/镜头名称一致）。若同一物理器材在别名合并前已有条目，保留用户条目；同步时按 `(source, exif_key)` 精确匹配新增项，不覆盖用户已填的价格、日期和状态。
- `category`：`"camera"` | `"lens"` | `"lighting"` | `"modifier"` | `"support"` | `"accessory"`。从 EXIF 同步的新增机身默认 `"camera"`（对于 `drone`/`gimbal`/`action`/`phone` 类型统一归类到 `"camera"` 机身主体或按细分标签保留 `gear_type` 辅助说明，镜头对应 `"lens"`）。
- `status`：`"owned"`（持有中）| `"sold"`（已出掉）。当 `status == "sold"` 时，`current_value` 表示**实际出手回血金额**。
- `allocation_mode`：
  - `"exif"`：EXIF 原生机身/镜头使用，直接读取快照中该器材的张数/出片数；
  - `"global"`：非 EXIF 器材默认模式，仅计入全局资产总览，并可在单品卡片显示“全库分摊参考值（全库张数/出片数）”，不单独充当物理机身/镜头排名；
  - `"linked_exif"`：非 EXIF 器材关联到一个或多个 EXIF 器材（`linked_exif_keys`，格式为 `["camera:<name>", "lens:<name>"]`），其可用张数/出片数按关联器材集合覆盖的照片数合并或取主挂器材统计（**设计明确**：多选关联器材时，若在 `gear_usage_snapshot.json` 中不保存每张照片明细，只能累加或取最大值会导致交叉重复，因此 **“关联器材”在界面上限定为单选 1 个核心机身或 1 支常用镜头**，实现 100% 精确不重复）；
  - `"custom_shots"`：非 EXIF 器材手动填入估算使用张数 `custom_shots` 与估算成片数 `custom_keepers`（若成片数未填或为 0，仅计算单张使用成本，成片成本显示 `—`）。

### 4.2 `gear_usage_snapshot.json`（`get_gear_snapshot_path()`）
由扫描流程写入聚合统计，结构轻量（仅聚合数字，不含照片路径）：
- `scanned_at`, `roots`, `source_mode` (`"scan"` | `"cache_fallback"`)
- `totals`:
  - `raw`: `{"shots": int, "keepers": int}`（逻辑张数：已按 RAW+JPG 去重，未折叠连拍）
  - `folded`: `{"shots": int, "keepers": int}`（连拍折叠后张数与折叠继承出片数）
- `cameras`: `{ "<normalized_camera>": {"gear_type": str, "raw_shots": int, "raw_keepers": int, "folded_shots": int, "folded_keepers": int, "first_date": str, "last_date": str, "active_days": int} }`
- `lenses`: `{ "<normalized_lens>": {"gear_type": str, "raw_shots": int, "raw_keepers": int, "folded_shots": int, "folded_keepers": int, "first_date": str, "last_date": str, "active_days": int} }`

**[设计拍板] 快照覆盖范围与防误覆盖规则**：
- GUI 扫描（始终针对已配置图库）完成后更新 `gear_usage_snapshot.json`。
- CLI（`lens_note.py`）扫描仅在以下三种条件之一满足时更新 `gear_usage_snapshot.json`：
  1. `gear_usage_snapshot.json` 尚不存在；
  2. 本次扫描路径集合（规范化绝对路径）与 `config.local.json` 中的 `PhotoRoots` 一致（或配置 `PhotoRoots` 为空）；
  3. 显式传入 `--update-gear-snapshot`。
- 这样单次临时扫描某趟外拍子文件夹时，不会冲掉全库历史张数与资产成本基线。

**[设计拍板] 同步、空值过滤、忽略恢复与别名迁移规则**：
- 排除 `"Unknown Camera"` 与空镜头名 `""`，不写入 `gear_ledger.json` 条目列表（但其拍摄张数仍完整计入 `totals`，确保全库摊薄基数准确）。
- `gear_ledger.json` 顶层增加 `"ignored_exif_keys": []`（如 `"exif_camera:iPhone 15"`）。用户删除 EXIF 同步项时将其加入忽略列表，后续同步不再自动复活；同时在同步按钮旁/菜单提供「恢复已忽略器材」入口。手动添加的 `manual` 项删除即物理移除。
- 执行 `sync_snapshot_to_ledger()` 时，先对现有 `exif_camera` / `exif_lens` 条目运行一次当前 `GearNormalizer`（含 `user_aliases.json`）：若旧 `exif_key` 现已合并为新名称 `new_key` 且新名称尚不在 `items` 中，则自动迁移 `id`、`exif_key` 与 `name` 并完整保留用户价格/日期；若 `new_key` 已存在独立条目，则不自动覆盖价格，交由用户手动确认合并/删除。

**[设计拍板] 冷启动兜底（`exif_cache.json` Bootstrap Fallback）**：
- 抽取出纯聚合函数 `aggregate_gear_usage_snapshot(photos, scanned_roots, source_mode="scan")` 供正常扫描后写入及冷启动兜底共用。
- 当 `gear_usage_snapshot.json` 不存在、但 `cache/exif_cache.json` 存在时，按 `config.local.json` 的 `PhotoRoots`（非空时过滤前缀）与 `ExcludeFolders` / `DEFAULT_EXCLUDE_DIRS` 过滤缓存记录，跳过 `.xmp`，执行与正式扫描一致的 `(dir_norm, stem)` 去重（同一逻辑张不重复计数），再走 `GearNormalizer` 与 `_apply_burst_folding` 得出一致的 `raw` / `folded` 基线；同时在界面顶部提示“当前张数来自基础 EXIF 缓存，点击重新扫描可同步 Lightroom/Capture One 等星级融合数据”。

## 5. 成本与估值核心算法（`src/gear_ledger.py`）

定义默认出片口径为“任意有效打星或 Pick”（即与主报告默认一致：`rating >= 1 or pick > 0`；在快照中已记录该全局口径）。所有除零均安全返回 `None`（UI 渲染为 `—`）：

1. **单品基础财务指标**（对每件 `purchase_price is not None` 的器材）：
   - `purchase = float(purchase_price)`（允许为 `0`，如赠品/随附配件）
   - `valuation = float(current_value)`（若未填现价，默认显示估值缺失，不强行假定现价为 0，以免误算成“100% 全亏”；只有用户明确填了 `0` 才按残值 `0` 计算折旧）
   - `net_depreciation = purchase - valuation`（仅当 `purchase` 与 `valuation` 均填写时计算；正数=净折旧/亏损，负数=增值/盈利）
   - `retention_rate = valuation / purchase`（仅当 `purchase > 0` 且 `valuation` 已填时计算）

2. **单品单张成本指标**（按当前所选口径 `folded` 或 `raw` 获取该器材 `shots`, `keepers`）：
   - `gross_cost_per_shot = purchase / shots`（`shots > 0`）
   - `gross_cost_per_keeper = purchase / keepers`（`keepers > 0`）
   - `net_cost_per_shot = net_depreciation / shots`（`net_depreciation` 存在且 `shots > 0`）
   - `net_cost_per_keeper = net_depreciation / keepers`（`net_depreciation` 存在且 `keepers > 0`）
   - 归属规则：
     - `exif_camera` / `exif_lens`：直接取 `snapshot` 中对应器材的 `shots` / `keepers`；
     - `manual` + `global`：在全局总池中计入财务总额；单行成本列标注「全局摊销」并使用全局 `totals[mode]` 作为参考分母（带徽标区分，不与物理镜头直接混排争夺“最佳镜头”）；
     - `manual` + `linked_exif`：取所关联单个 EXIF 机身/镜头在快照中的 `shots` / `keepers`；
     - `manual` + `custom_shots`：直接取用户手填的 `custom_shots` / `custom_keepers`（该模式不随 `raw/folded` 切换变化）。

3. **持有时长与日均/年化指标**（基于传入的基准日期 `as_of_date`，默认 `date.today()`）：
   - 若填写了合法 `purchase_date`（`YYYY-MM-DD`）：
     - `end_date = sold_date`（若 `status == "sold"` 且 `sold_date` 合法）else `as_of_date`；
     - `held_days = max(1, (end_date - purchase_date).days + 1)`；
     - 若存在 `net_depreciation`：
       - `daily_cost = net_depreciation / held_days`
       - `monthly_cost = daily_cost * 30.4375`
       - `annualized_depreciation_rate = (net_depreciation / purchase) / (held_days / 365.0)`（仅当 `purchase > 0` 且 `held_days >= 30` 时返回数值；`< 30` 天返回 `None`，UI 提示 `< 30 天`）；
     - 若仅填了 `purchase_price` 未填 `current_value`：只计算 `held_days` 与 `gross_daily_hold = purchase / held_days`（作参考），不伪造折旧。

4. **全库与筛选视图汇总（Portfolio Totals & Filter KPIs，严格防重复计算）**：
   - **[设计拍板] 筛选联动与摊薄分母规则**（Qt 桌面端与独立 HTML 共用同一计算口径）：
     - 顶部 KPI 汇总随当前的 **状态筛选（全部 / 持有中 / 已出）** 与 **分类筛选（全部 / 相机 / 镜头 / 灯具控光…）** 实时重算财务金额（所见即所得）；
     - 而 KPI 中的**全库分摊单张/成片成本**始终以全局图库总张数 `totals[mode].shots`（及 `totals[mode].keepers`）为分母，在筛选到子分类（如仅看“镜头”或“灯具”）时明确标注`摊薄至全库 N 张`，保证各分类单张成本严格可加（机身 + 镜头 + 灯光 = 全局总单张成本）且绝不重复计算多件器材共拍的同一张照片。
   - **分组财务汇总（基于当前筛选集合）**：
     - `owned_purchase_sum`、`owned_current_sum`（仅统计已填 `purchase_price` 项，估值累加已填 `current_value` 项）；
     - `sold_purchase_sum`、`sold_recovered_sum`、`realized_loss = sold_purchase_sum - sold_recovered_sum`；
     - **有效配对净折旧** `paired_net_dep = sum(purchase - valuation for items where both purchase_price and current_value are not None)`（另记录 `missing_valuation_count`，绝不把未填现价默默当成 `0` 造成虚高亏损）。
   - **[设计拍板] 整体保值率与日均持有损耗公式**：
     - **整体保值率 `overall_retention_rate`**：`paired_valuation_sum / paired_purchase_sum`（其中 `paired_valuation_sum` 为当前筛选集中“持有中现价 + 已出回血价”与购入价双全项的估值之和，分母为对应配对项购入价之和；当 `paired_purchase_sum <= 0` 时返回 `None`）。
     - **日均持有损耗 `portfolio_daily_cost`**：对当前筛选集中**同时填了合法 `purchase_date` 且价格配对完整**的所有项，累加各自 `daily_cost`（同一时间段同时持有机身+多颗镜头+多盏灯，每天实际发生的总折旧正是各件日均折旧之和）；在未单独筛选状态时额外给出 `active_owned_daily_cost`（仅统计 `status == "owned"` 仍在持续损耗中的器材），并统计 `missing_date_count` 在 UI 做覆盖率提示（不拿 `first_date` 伪造购入日）。
     - **全局单张投入 / 净折旧**：`total_purchase_priced_items / totals[mode].shots` 与 `paired_net_dep / totals[mode].shots`（成片成本分母换为 `totals[mode].keepers`）。

## 6. 界面与交互设计

### 6.1 Qt 桌面端（`src/gui_qt.py`）
1. **顶部导航切换**：
   - 在现有 Header 左下或标题栏右侧增加分段切换按钮（`扫描与生成` | `器材资产`），内部用 `QStackedWidget` 切换两个主视图，共享同一套 Header 状态胶囊（ExifTool 状态、主题切换、中英文切换）与窗口大小/主题 QSS。
2. **「器材资产」页面布局**：
   - **顶部 4 张汇总迷你卡片**（复用现有 `#StatCard` 风格）：
     - 卡片 1：总购入投入（含现持有 / 已出件数）
     - 卡片 2：当前总估值 + 已出回血
     - 卡片 3：累计净折旧 & 整体保值率（含未估值提醒）
     - 卡片 4：全局单张成片成本（显示净折旧/张 · 投入/张）
   - **工具条**：
     - 按钮：`同步扫描器材`、`+ 添加灯具/配件`、`币种设置`、`生成资产报告 (HTML)`、`打开资产报告`
     - 筛选与口径：分类下拉/分段（全部 / 相机 / 镜头 / 灯具控光 / 支架附件）、状态筛选（全部 / 持有中 / 已出）、口径开关（折叠连拍 / 原始快门）
   - **资产列表视图**：
     - 采用清晰可排序的 `QTableWidget`（列：器材名称 & 来源徽标 | 分类 | 状态 | 购入价 | 现价/回血 | 净折旧(保值率) | 持有天数(日均) | 拍摄/成片 | 单张成本(净/投入) | 操作）。
     - **双击任意行或点击操作按钮**打开紧凑的 `EditGearAssetDialog` 对话框完成所有字段编辑（避免表格内嵌大量输入框导致跨平台 DPI 错位与键盘导航混乱），同时提供删除按钮（对手动添加项直接删除；对 EXIF 同步项提供“清空价格/隐藏不计入”或移除条目）。
3. **打包与配置路径兼容**：
   - 更新 `scripts/lens_note.spec`，把 `templates/gear_report_template.html` 一并加入 `datas`；
   - 在 `src/app_paths.py` 新增 `get_gear_ledger_path()`、`get_gear_snapshot_path()`、`get_gear_template_path()`。

### 6.2 独立离线 HTML 页面（`templates/gear_report_template.html`）
延续主报告的高级感审美，支持 **暗房 / 宣纸浅色切换** 与 **EN / 中文实时切换**，内置完整交互逻辑（100% 离线，无外部 CDN）：
1. **顶部状态与口径切换栏**：展示货币符号、统计口径切换（`连拍折叠` / `原始快门`）、状态过滤（`全部器材` / `仅持有中` / `含已出掉`）、分类过滤与搜索框。
2. **核心资产 KPI 组**：总投入、总现值/已回血、净折旧与保值率、全局单张投入成本、全局单张净折旧、全局成片折旧成本、日均总持有损耗。
3. **分类资产构成图（SVG）**：对比各分类（机身 / 镜头 / 灯具与控光 / 支架与配件）的购入投入柱 vs 现值/回血柱，直观看清钱主要花在镜头还是灯光、哪类掉价最多。
4. **单张成本与保值排行 / 象限图（SVG）**：
   - 展示有独立张数归属的相机、镜头及指定/关联附件：**横轴=成片数（或拍摄数），纵轴=单张净折旧成本**，快速认出：
     - **超值主力（高频低折旧）**
     - **保值理财（增值或极低损耗）**
     - **高成本低产（高折旧少出片，优先考虑是否出掉）**
5. **非 EXIF 器材（灯具/附件）专题区**：列出所有灯光、控光、三脚架等配件的投入、现值、分摊方式与日均持有成本。
6. **完整器材财务明细表**：支持按任意指标列点击排序（购入价、现价、净折旧、保值率、持有天数、日均损耗、年化折旧%、张数、成片数、单张净折旧、单张成片折旧），以及清晰标出“未填现价”和“< 30 天不估算年化”的提示。

## 7. 测试与验证规划

- **单元测试（`tests/test_suite.py`）**：
  - `gear_ledger` 计算引擎测试：验证含未填现价项的汇总不误算、已出掉 (`sold`) 回血逻辑、负折旧（保值增值）、`<30 天` 年化保护、全局不重复计价、三种非 EXIF 分摊方式（`global` / `linked_exif` / `custom_shots`）、`raw` vs `folded` 切换；
  - 快照写入与冷启动兜底测试：扫描完成后自动生成 `gear_usage_snapshot.json`，无快照时从 `exif_cache.json` 正确提取基线；
  - 独立 HTML 生成测试：确保生成 `lens-note-gear-ledger.html` 包含安全内联数据且**原有主报告生成逻辑完全不读取/不写入任何价格字段**；
  - Qt GUI offscreen 冒烟测试：切换至「器材资产」Tab、同步器材、新增手工灯具条目、编辑保存并生成资产报告 HTML；
  - 打包 Spec 测试：更新 `TestPackagingSpec` 验证 `gear_report_template.html` 被纳入 `lens_note.spec`。
