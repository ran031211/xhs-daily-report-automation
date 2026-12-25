# 小红书投流日报自动化流水线 (`xhs-daily-report-automation`)

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Playwright](https://img.shields.io/badge/Playwright-Browser%20Automation-2EAD33?logo=playwright&logoColor=white)
![Feishu](https://img.shields.io/badge/Feishu-Sheets%20%26%20lark--cli-3370FF)
![Tests](https://img.shields.io/badge/Tests-10%2F10%20Passing-16A34A)
![License](https://img.shields.io/badge/License-MIT-64748B)

一套面向小红书聚光（Juguang）效果投放团队的**端到端投流日报自动化流水线**：每日由 Windows 计划任务定时拉起，自动完成 **Playwright 持久化会话三表导出 → Python 数据清洗与跨期执行表关联 → 飞书表格写入与 `LOOKUP` 动态公式下推 → 消费核对与 `#N/A` 回读校验 → 日报文本自动生成**，实现日报生产**零人工抄数、零公式错漏**。

> **隐私与脱敏说明**：本公开仓库为生产系统的脱敏架构展示版，已彻底移除真实品牌名、子账号 ID、飞书表格 Token、历史投放数据与浏览器登录态，内置完整离线 `--demo` 模拟数据集与单元测试，可直接克隆运行体验。

---

## 执行审计与日报输出预览（`--demo` 离线实跑生成）

![Pipeline Execution Audit & Daily Briefing Preview](docs/preview-pipeline-report.png)

---

## 系统架构

```mermaid
flowchart LR
    A["Windows 计划任务<br/>每日 10:10 自动触发"] --> B["Playwright 持久化会话<br/>juguang_exporter.py"]
    B -->|"独立会话防细分串态<br/>精确 24 列勾选序"| C["三源表 CSV<br/>投流 / 搜索词 / 人群定向"]
    C --> D["Python 清洗关联引擎<br/>cleaner.py"]
    E["飞书多期执行表<br/>12月 / 11月 / 10月"] -->|"按笔记 ID 跨期关联<br/>缺列索引兜底"| D
    D -->|"去合计 · 剔零消费<br/>位置过滤 · 表头保护"| F["飞书表格写入与自愈<br/>syncer.py + lark-cli"]
    F -->|"写前自动备份<br/>清尾部残留行"| G["LOOKUP 动态公式下推<br/>品线 / 投放 TA"]
    G --> H["回读双重校验<br/>verifier.py"]
    H -->|"行数 & 消费合计比对<br/>#N/A 异常扫描"| I["下游日报文本生成<br/>generator.py"]
    I --> J["飞书群汇报文本 +<br/>HTML 审计看板"]
```

---

## 1 分钟快速体验（无需账号 / 无需浏览器 / 零第三方依赖）

核心清洗、飞书模拟器、公式回读与日报生成引擎仅依赖 Python 3.10+ 标准库：

```bash
git clone https://github.com/ran031211/xhs-daily-report-automation.git
cd xhs-daily-report-automation

# 1. 运行端到端离线 Demo（自动清洗 3 张模拟导出表、模拟飞书写入与 LOOKUP 公式计算、校验并输出日报与 HTML 看板）
python run_pipeline.py --demo

# 2. 运行全部 10 项单元测试与 CLI 回归测试
python -m unittest discover -s tests -v
```

运行完成后，查看终端打印的清洗统计、消费核对、公式 `#N/A` 审计结果与自动生成的日报文本，同时打开 `output/demo_pipeline_report.html` 即可查看可视化执行看板。

---

## 核心工程亮点与生产护栏

| 生产痛点 | 工程化解决方案 | 实现位置 |
|---|---|---|
| **聚光导出列序随勾选顺序变化** | 保留维度锚点列 `creativityImage`，先清空其余勾选再按固定 24 列顺序逐项勾选，下载后立即校验列数（27/28 列）、`笔记跳转链接` 拆分列与末列 | [`src/fetcher/juguang_exporter.py`](src/fetcher/juguang_exporter.py) |
| **「细分模式」面板跨次导出残留** | 3 份细分报表（`main`/`search`/`crowd`）每次启动独立持久化上下文，天然重置下拉框为「请选择」；同时兼容本地失效代理直连与登录/人脸认证 `NeedHuman` 退出码（`rc=2`） | [`src/fetcher/juguang_exporter.py`](src/fetcher/juguang_exporter.py) |
| **跨期执行表关联与旧表缺列** | 按月倒序读取多期执行表，按去空白后的 `笔记ID` 匹配 `内容类型 / 产品`；旧月份缺少表头时自动按配置列索引兜底 | [`src/pipeline/cleaner.py`](src/pipeline/cleaner.py) |
| **覆盖写表误清空公式表头 & 残留尾行** | `header_overrides` 在构建 CSV 时强制保护公式列表头；写前查询网格高度并自动备份，若新表行数变少则自动 `cells-clear` 清理旧尾行 | [`src/pipeline/syncer.py`](src/pipeline/syncer.py) |
| **`LOOKUP` 优先级冲突 & `#N/A` 漏检** | 采用 `LOOKUP(,-FIND({词库},cell),{返回值})` 末项优先匹配规则，自动 `--copy-to-range` 下推；写后回读校验**行数 + 消费合计（误差 < 0.02）**与 **`#N/A` 零异常** | [`src/pipeline/verifier.py`](src/pipeline/verifier.py) |
| **周一跨周末汇报 & 素材误判止损** | 自动识别周一汇总上周五至周日 3 天数据；素材分级内置 **CPE ≤ 3 互动保护机制**，避免高互动低 CTR 蓄水笔记被误判关停 | [`src/report/generator.py`](src/report/generator.py) |

更多设计细节见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)。

---

## 项目目录结构

```text
xhs-daily-report-automation/
├── run_pipeline.py                 # 统一 CLI 入口（--demo / --fetch-only / --sync-only / --dry-run / 全链路）
├── config.example.json             # 脱敏配置模板（三表 Schema、LOOKUP 公式、跨期执行表、日报阈值）
├── paths.example.json              # 可选的 Node.js / lark-cli 路径覆盖配置
├── src/
│   ├── config_loader.py            # 配置加载与占位符 Token 防误跑校验
│   ├── fetcher/
│   │   └── juguang_exporter.py     # Playwright 持久化会话三表导出与列结构自检
│   ├── feishu/
│   │   ├── larkenv.py              # 5 级跨机器 Node.js / @larksuite/cli 自动发现
│   │   └── client.py               # 飞书 lark-cli 并发重试客户端 + 离线 Mock 模拟器（含 LOOKUP 求值）
│   ├── pipeline/
│   │   ├── cleaner.py              # 多编码读取、去合计/零消费/位置过滤、跨期关联与表头保护
│   │   ├── syncer.py               # 写前备份、CSV 覆盖、尾行清理、公式下推与消费核对
│   │   └── verifier.py             # #N/A 回读巡检与表头一键恢复
│   └── report/
│       ├── generator.py            # 周一三日汇总 + 分品线 FEED/SEM + TA/素材分级日报文本生成
│       └── html_preview.py         # 执行审计与日报 HTML 看板生成器
├── tools/
│   ├── verify_formulas.py          # 独立公式列 #N/A 巡检工具
│   └── restore_headers.py          # 独立表头自愈恢复工具（支持 --dry-run）
├── scripts/
│   ├── daily_schedule.cmd          # 计划任务执行脚本（按月落盘日志，区分人工介入 rc=2）
│   └── setup_task.cmd              # 一键注册 Windows 每日 10:10 计划任务
├── demo/                           # 完全脱敏的 3 源表 CSV 与跨期执行表 JSON
├── tests/
│   └── test_pipeline.py            # 10 项单元测试 + 端到端 CLI 回归测试
└── docs/
    ├── ARCHITECTURE.md             # 架构与生产护栏深度说明
    └── preview-pipeline-report.png # 离线 Demo 渲染的 2x 高清执行看板预览图
```

---

## 生产环境部署指南

1. **安装依赖**：
   ```bash
   pip install -r requirements.txt
   npm i -g @larksuite/cli
   python src/feishu/larkenv.py    # 验证自动发现 Node.js 与 lark-cli
   ```
2. **准备配置文件**（已被 `.gitignore` 严格忽略，不会提交到仓库）：
   ```bash
   cp config.example.json config.json
   # 填入你的 juguang.seller_id 与飞书 spreadsheet_token / sheet_id
   ```
3. **验证与日常运行**：
   ```bash
   python run_pipeline.py --sync-only --dir data/raw --dry-run   # 本地清洗试跑
   python run_pipeline.py                                        # 全链路执行
   python tools/verify_formulas.py                               # 独立公式巡检
   python tools/restore_headers.py --dry-run                     # 表头巡检/恢复
   ```
4. **开启 Windows 每日定时跑批**：
   右键以管理员身份运行 `scripts/setup_task.cmd`，即可在 Windows 任务计划程序中注册每日 `10:10` 自动跑批任务。

---

## 关联项目

- **盘中实时行业大盘监控看板**：[`ran031211/xhs-benchmark-monitor`](https://github.com/ran031211/xhs-benchmark-monitor)（小红书竞价行业大盘 × 聚光品线当日红绿预警监控 + AI Agent Playwright MCP SOP）
