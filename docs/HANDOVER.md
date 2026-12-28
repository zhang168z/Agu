# Agu 权威交接文档（HANDOVER）

> 更新时间：2026-12-28 · 对应仓库：`zhang168z/Agu`（`main` 分支）  
> 核心定位：**本地优先的 A 股 AI 研究与模拟复盘工作台**（绝不接入实盘券商自动下单）。

---

## 一、核心工程原则（不可违背）

1. **只研究与模拟复盘，绝不自动实盘下单**。
2. **缺失不填零（Fail-closed）**：缺少行情、复权因子、分类规则或财报公告日时显式返回 `None` 或告警，不以 0 或估算值掩盖。
3. **严格 Point-in-Time（PIT）防未来函数**：历史回测与审计默认保留 `source_asof` / `ingested_at` / `announcement_at` 双重时点约束；日常复盘模式与严格 PIT 回放模式在前端显式分离。
4. **读写分离（ADR-002）**：
   - **DuckDB（Schema v17）+ 分区 Parquet**：只存分析型历史行情与不可变版本表；
   - **SQLite WAL（`agu_meta.sqlite3`）**：存高频可变业务状态（分层自选池、盘前交易剧本、交易复盘标签、同步任务日志），彻底避免 DuckDB 写锁冲突。
5. **隐私与资源守门**：持仓/账户/成交明细默认留在本机，不发往外部模型；DuckDB 限制内存、线程与最小磁盘安全余量。

---

## 二、模块清单

| 领域 | 模块路径 | 说明 |
|---|---|---|
| 数据存储与迁移 | `src/agu/storage.py` | DuckDB Schema v17、资源与磁盘余量守门 |
| 可变元数据存储 | `src/agu/meta_store.py` | SQLite WAL（自选池、剧本、任务日志、复盘标签） |
| 免费数据导入 | `src/agu/free_data_importers.py` | 涨跌停规则、双层板块分类（`inferred_code_rule` 历史板块 + 当前 ST 快照）、BaoStock 财报（丢弃无 `pubDate` 行）、AkShare 行业板块 |
| 行情与复盘 API | `src/agu/api/market_data.py` | `summary`（含 `latest_trade_date`/`latest_source_asof`/`instrument_coverage`）、广度、涨跌停、连板梯队、行业轮动、扫描、技术/基本面分析 |
| 选股扫描器 | `src/agu/market_scanner.py` | 多条件扫描 + 20 日均成交额流动性门槛 + `low_liquidity_20d`/`limit_up_chase`/`earnings_window` 风险标签 |
| 情绪与行业轮动 | `src/agu/market_sentiment.py`, `src/agu/sector_rotation.py` | 涨跌停代理数、冲高回落大面数、5/20 日量比、板块成交额占比（`turnover_share_pct`） |
| 模拟交易与风控 | `src/agu/paper_trading.py`, `src/agu/api/paper_trading.py` | Lot 级 FIFO T+1（支持老仓做 T）、科创板 200 股起买、R 倍数以损定仓计算器 |
| 工作台与归因 API | `src/agu/api/workbench.py` | 分层自选池、If-Then 剧本、同步任务日志、交割单模式/纪律标签与胜率归因 |
| AI 投研架构 | `src/agu/research_agents.py`, `src/agu/llm_magpie.py` | `research_agents.py` = 确定性 Fact Pack 证据引擎；`llm_magpie.py` = 可选 OpenAI 兼容网关适配器 |
| 前端工作台 | `frontend/src/App.tsx`, `frontend/src/components/WorkbenchNav.tsx` | React + TypeScript + Vite + ECharts，6 大实战导航模块 + 日常/PIT 双模式 + 样本池口径提示 |

---

## 三、数据覆盖边界与口径说明

1. **样本池口径 vs 全市场口径**：
   - 当 `daily_bars` 覆盖标的数量 / `instrument_master` 股票总数 `< 20%` 时，`/api/v1/market-data/summary` 返回 `instrument_coverage.is_sample_pool = true`，前端显式展示 **「样本池口径」** 横幅，防止将自选股样本误读为全市场广度。
2. **双层板块分类策略**：
   - 代码静态决定的板块归属（主板/创业板/科创板/北交所）从对应现代涨跌停制度生效日（或上市日）回填至 `capture_date - 1`，标记 `source='inferred_code_rule'` 且 `security_status='NORMAL'`（**绝不将当前 ST 状态回写历史**）；
   - 当前动态风险警示状态（`NORMAL`/`ST`/`*ST`）从 `capture_date` 起生效，标记 `source='agu_master_rules'`。
3. **日线数据局限**：
   - 日线 OHLCV 无法还原真实盘中开板次数、封单量或精确封板时间；相关统计均在界面与文档中标注为基于日线可证实的代理指标。

---

## 四、Windows 本机启停、日更与灾备 SOP

### 1. 停止服务
关闭运行 `Start-Local.ps1` 的终端窗口或确认 `8000` 端口已释放。

### 2. 备份数据库（升级/迁移前必做）
```powershell
Set-ExecutionPolicy -Scope Process Bypass -Force
.\scripts\Backup-Local.ps1 -DataDirectory "F:\AguData"
```
备份会生成带 SHA-256 校验侧车文件的快照；恢复使用 `.\scripts\Restore-Local.ps1`。

### 3. 更新代码与构建前端
```powershell
git checkout main
git pull --ff-only
.venv\Scripts\python.exe -m pip install -e ".[dev]"
Push-Location frontend
npm install --no-audit --no-fund
npm run build
Pop-Location
```

### 4. 启动本地工作台
```powershell
.\scripts\Start-Local.ps1
```
访问 `http://127.0.0.1:8000`（仅绑定本机回环地址，勿暴露至公网）。

### 5. 常用数据同步脚本
```powershell
# 同步涨跌停规则与双层板块分类
.\scripts\Sync-FreeData.ps1 -SeedRules
# 同步行业板块与成分股
.\scripts\Sync-FreeData.ps1 -SyncSectors
# 同步财报（仅保留含真实 pubDate 的记录）
.\scripts\Sync-FreeData.ps1 -SyncFinancials
```

---

## 五、已知限制

- 完整全市场历史行情、无幸存者偏差证券池、分红送转精确持仓调整及券商级队列撮合仍需持牌数据源支持；
- 外部 LLM 网关（`AGU_MAGPIE_ENABLED`）默认关闭，开启前请确认不发送敏感持仓明细。
