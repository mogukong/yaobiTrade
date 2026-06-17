# 👹 妖币猎手 yaobiTrade

**全自动 Binance USDT-M 期货量化交易引擎 · 多空双向 · 三级扫描 · 自适应止盈止损**

[![Python](https://img.shields.io/badge/Python-3.9+-blue.svg)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/Platform-macOS%20launchd-lightgrey.svg)](#部署运行)

> 统一交易系统（unified_system）。基于多因子评分，多空双向开仓，分批止盈 + 峰值追踪 + ATR 自适应回撤，物理止损单三层保护。

---

## ✨ 核心特性

- 🎯 **多因子评分** — OI 资金流 + 成交量 + 趋势(EMA/SuperTrend) + RSI + 多空比 + 链上聪明钱 + 资金费率
- ↕️ **多空双向** — long/short 独立门槛与仓位管理，做空专用形态识别（暴涨见顶/OI 背离/趋势转弱）
- 🪜 **三级扫描** — Tier1(15min,300币) → Tier2(10min,50币) → Tier3(5min,5币) + 爆发检测 + 关注列表
- 🛡️ **三层止损** — 开仓附带止损单 + 每轮补挂校验 + 软件兜底强平
- 💰 **自适应止盈** — 分批止盈(40%卖50%) + 峰值追踪 + 按峰值分档回撤 × ATR 波动率自适应
- 🏦 **美股代币识别** — 自动区分 bStocks(EQUITY)，走纯技术评分，跳过加密专用因子
- 📱 **Telegram 推送** — 开/平仓、止盈、移动止损、每半小时持仓报告
- 🔁 **健康自愈** — 健康检查每小时自动重启崩溃进程、修复精度错误、轮转大日志
- 📊 **可视化看板** — Flask Dashboard 查看持仓与历史

---

## 🚀 快速开始

### 1. 环境要求

```bash
python3 --version      # 需要 Python 3.9+
```

### 2. 下载与安装

```bash
git clone https://github.com/mogukong/yaobiTrade.git
cd yaobiTrade
bash install.sh        # 创建 .env、安装依赖
```

### 3. 配置 API 密钥

```bash
cp .env.example .env
nano .env              # 填入 BINANCE_API_KEY / BINANCE_API_SECRET（及可选 TG 推送）
```

### 4. 启动

```bash
# 单次扫描（测试）
python3 unified_engine.py

# 查看当前状态
python3 unified_engine.py --status

# 持续运行（生产）
python3 unified_engine.py --loop
```

> macOS 推荐用 launchd 守护进程常驻运行，见 [部署运行](#部署运行)。

---

## 🔄 运行流程

```
                    ┌─────────────────────────────────────────┐
                    │          unified_engine.py --loop        │
                    └─────────────────────────────────────────┘
                                       │
          ┌────────────────────────────┼────────────────────────────┐
          ▼                            ▼                            ▼
   Tier1 扫描(15min)            Tier2 扫描(10min)            Tier3 扫描(5min)
   涨幅榜 Top300                 Tier1 筛出 Top50              Tier2 筛出 Top5
   粗筛流动性/费率                 中度评分                    精细评分+开仓决策
          │                            │                            │
          └────────────┬───────────────┴────────────┬───────────────┘
                       ▼                            ▼
              爆发检测(5min)                  关注列表(5min)
              异常放量瞬时入场                动态候选池(TTL 30min)
                       │
                       ▼
        ┌──────────────────────────────────────────┐
        │ calculate_score(symbol)                   │
        │  ├─ 美股代币? → calc_equity_score(纯技术)  │
        │  └─ 普通币: 基础分(long/short_mode)        │
        │       + OI资金流 + 链上聪明钱 + 多空比     │
        │       + 资金费率 + 启动检测                │
        └──────────────────────────────────────────┘
                       │ 评分 ≥ 入场门槛
                       ▼
        开仓 → 挂物理止损单 → 分批止盈 → 峰值追踪SL(分档×ATR) → 平仓
                       │
                       ▼
        memory/ 记录交易 → 复盘引擎 → 反馈调参 → Telegram 推送
```

辅助进程：
- **smart_money_collector.py** — 每 5 分钟采集链上聪明钱数据（评分加成来源）
- **health_check.py** — 每小时健康检查 + 自动修复
- **daily_review.py / review_coins.py** — 交易复盘与反馈
- **dashboard/app.py** — Flask 可视化看板

---

## ⚙️ 策略参数（config.json）

### 做多 / 做空（modes）

| 参数 | 做多默认 | 做空默认 | 说明 |
|------|---------|---------|------|
| `enabled` | true | true | 是否启用该方向 |
| `leverage` | 10 | 10 | 杠杆倍数 |
| `max_positions` | 5 | 4 | 最大同时持仓数 |
| `stop_loss` | 0.06 | 0.04 | 初始止损比例 |
| `entry_score` | 73 | 50 | 入场最低评分 |
| `tp1_pct` | 0.40 | 0.40 | 第一批止盈触发(浮盈40%) |
| `tp1_sell` | 0.50 | 0.50 | 第一批卖出比例(50%) |
| `replace_enabled` | true | true | 是否允许换仓 |
| `replace_threshold` | 20 | 20 | 换仓评分差阈值 |
| `replace_abs_score` | 80 | 80 | 换仓绝对评分门槛 |
| `replace_min_hold_hours` | 2.0 | 2.0 | 换仓前最小持仓时长 |

### 美股代币 bStocks（equity）

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `enabled` | true | 是否交易美股代币 |
| `entry_score_long` | 72 | 做多门槛 |
| `entry_score_short` | 70 | 做空门槛 |
| `stop_loss_long` | 0.05 | 做多止损 |
| `stop_loss_short` | 0.04 | 做空止损 |

> 美股代币走纯技术评分（价格动量+成交量+技术形态），跳过链上/OI/多空比/资金费率。

### 三级扫描（scan.tiered）

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `tier1_interval` | 900 | Tier1 扫描间隔(秒) |
| `tier2_interval` | 600 | Tier2 扫描间隔(秒) |
| `tier3_interval` | 300 | Tier3 扫描间隔(秒) |
| `tier1_top_n` | 300 | Tier1 涨幅榜取数 |
| `tier1_filter` | 150 | Tier1 筛选后保留 |
| `tier2_filter` | 50 | Tier2 筛选后保留 |
| `tier3_filter` | 5 | Tier3 精评保留 |
| `burst_interval` | 300 | 爆发检测间隔(秒) |
| `watchlist_interval` | 300 | 关注列表扫描间隔(秒) |
| `watchlist_threshold` | 45 | 进入关注列表的评分 |
| `watchlist_ttl` | 1800 | 关注列表有效期(秒) |
| `volume_anomaly_threshold` | 2.0 | 放量异常倍数 |
| `liquidity_min_ratio` | 0.3 | 最低流动性比例 |
| `funding_max_long` | 0.005 | 做多最大可接受费率 |
| `funding_max_short` | -0.005 | 做空最大可接受费率 |

### 风控（risk）

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `daily_loss_limit_pct` | 1.0 | 单日亏损限制 |
| `max_consecutive_losses` | 999 | 最大连续亏损 |
| `liquidity_stop` | true | 低流动性强制止损 |
| `funding_alert` | true | 资金费率异常告警 |

### 峰值追踪止盈（代码内置，分档 × ATR 自适应）

| 峰值浮盈 | 基础回撤 | 说明 |
|---------|---------|------|
| ≥ 50% | 8% | 超级行情，给足空间 |
| ≥ 30% | 6% | 大行情 |
| ≥ 20% | 5% | |
| ≥ 10% | 3.5% | |
| ≥ 5% | 2.5% | |
| ≥ 3% | 2% | 小幅锁利 |
| < 3% | 不启动 | |

> 实际回撤 = 基础回撤 × ATR系数（`max(0.7, min(ATR%/2%, 2.0))`），并限制在 [1.5%, 12%]。波动大的币给更大回撤空间，波动小的收紧。

---

## 📁 文件结构

```
yaobiTrade/
├── unified_engine.py          # ★ 主交易引擎（扫描+评分+开平仓+止损止盈）
├── notifier.py                # Telegram 推送
├── health_check.py            # 健康检查 + 自动修复
├── smart_money_collector.py   # 链上聪明钱采集
├── daily_review.py            # 每日复盘
├── review_coins.py            # 币种复盘
├── send_review.py             # 复盘推送
├── backfill_today.py          # 当日交易回填
├── backfill_exits.py          # 平仓记录回填
├── place_stoploss.py          # 手动补挂止损单工具
├── rebuild_trade_memory.py    # 重建交易记忆
├── config.json                # ★ 策略参数配置
├── .env.example               # 密钥配置模板
├── requirements.txt           # Python 依赖
├── install.sh                 # 一键安装脚本
├── modes/                     # 评分模块
│   ├── long_mode.py           #   做多评分
│   ├── short_mode.py          #   做空评分
│   ├── short_mode_v2.py       #   做空评分 v2（形态识别）
│   └── oi_flow_analyzer.py    #   OI 资金流相位分析
├── memory/                    # 记忆/复盘/反馈（运行时数据）
│   ├── trade_memory.py        #   持仓记忆
│   ├── exit_memory.py         #   平仓记忆
│   ├── review_*.py            #   复盘
│   ├── feedback_engine.py     #   反馈调参
│   └── sqlite_memory.py       #   SQLite 存储
├── config/
│   └── short_mode_v2.json     #   做空 v2 形态配置
├── dashboard/                 # Flask 可视化看板
│   ├── app.py
│   ├── database.py
│   └── start.sh
├── deploy/                    # launchd 部署模板（见下）
└── backtest_*.py              # 回测脚本
```

---

## 🖥️ 部署运行

### 直接运行

```bash
python3 unified_engine.py --loop
```

### macOS launchd 守护（推荐生产环境）

`deploy/` 目录提供 launchd plist 模板，将占位符替换为你的实际路径后安装：

```bash
# 1. 复制模板并替换路径占位符
#    __INSTALL_DIR__   → 仓库绝对路径，如 ~/yaobiTrade
#    __PYTHON__        → python3 绝对路径（which python3）
#    __UID__           → id -u
sed -e "s|__INSTALL_DIR__|$(pwd)|g" \
    -e "s|__PYTHON__|$(which python3)|g" \
    deploy/com.yaobi.unified-engine.plist.template \
    > ~/Library/LaunchAgents/com.yaobi.unified-engine.plist

# 2. 加载并启动
launchctl load ~/Library/LaunchAgents/com.yaobi.unified-engine.plist
launchctl kickstart -k gui/$(id -u)/com.yaobi.unified-engine

# 3. 查看日志
tail -f engine_stdout.log
```

可选守护服务：`com.yaobi.health-check`（每小时）、`com.yaobi.smart-money-collector`（每5分钟）、`com.yaobi.dashboard`。

> ⚠️ 重启引擎务必用 `launchctl kickstart`，不要用 `pkill + nohup`，否则会出现双进程对同一持仓重复挂止损单。

---

## 📱 Telegram 通知

配置 `TELEGRAM_BOT_TOKEN` 与 `TG_CHAT_ID` 后自动推送：

| 事件 | 内容 |
|------|------|
| 🟢 开仓 | 币种 + 方向 + 价格 + 评分 + 仓位 + 止损 |
| 🔴 平仓/止损 | 币种 + 盈亏 + 原因 |
| 🎯 分批止盈 | 币种 + 浮盈% + 卖出比例 |
| 🔒 峰值追踪 | 峰值 + 锁利 + 回撤 + ATR系数 |
| 📊 持仓报告 | 每 30 分钟全部持仓 |
| ⚠️ 健康告警 | 进程/精度/止损/超时持仓 |

---

## ⚠️ 风险警告

**期货杠杆交易高风险，可能损失全部本金。**

1. 本软件仅供学习与研究，使用风险自负，作者不对任何交易损失负责。
2. 10 倍杠杆下 1% 价格波动 = 10% 盈亏。
3. 物理止损单可能因网络/交易所故障无法触发。
4. 历史回测不代表未来表现。
5. 请只用闲置资金，先用小仓位验证。

---

## 📄 许可证

MIT License

---

**说明**: 本仓库为去敏发布版，交易记忆/密钥/日志均已清空，需自行配置 `.env` 后使用。
