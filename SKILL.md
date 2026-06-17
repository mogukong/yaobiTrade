---
name: yaobiTrade
description: 妖币猎手统一系统 - Binance USDT-M 期货多空双向量化交易引擎（多因子评分+三级扫描+自适应止盈止损）
emoji: 👹
version: 1.0.0
author: mogukong
---

# 妖币猎手 yaobiTrade

Binance 期货全自动量化交易引擎。多空双向，多因子评分，三级扫描，分批止盈 + 峰值追踪 ATR 自适应回撤，物理止损单三层保护。

## 策略核心

- **入场**: 多因子评分（OI 资金流 + 成交量 + 趋势 + RSI + 多空比 + 链上聪明钱 + 资金费率），做多门槛 73 / 做空门槛 50。
- **止损**: 开仓附带止损单 + 每轮补挂校验 + 软件兜底强平。
- **止盈**: 分批止盈（浮盈 40% 卖 50%）+ 峰值追踪（按峰值分档回撤 × ATR 波动率自适应）。
- **风控**: 多空独立仓位上限，单日亏损限制，换仓机制，同币种同方向当日亏损≥2次熔断。
- **特殊处理**: 自动识别美股代币(bStocks)，走纯技术评分。

## 一键安装

### 1. 环境要求

```bash
python3 --version          # Python 3.9+
```

### 2. 下载代码

```bash
git clone https://github.com/mogukong/yaobiTrade.git
cd yaobiTrade
```

### 3. 安装依赖

```bash
bash install.sh
# 或手动:
pip3 install -r requirements.txt
```

> 主引擎 `unified_engine.py` 仅用 Python 标准库；`requests`/`pandas`/`Flask` 供回测与看板使用。

### 4. 配置 API 密钥

```bash
cp .env.example .env
nano .env
```

填入：

```env
BINANCE_API_KEY=你的key          # 需开启 USDT-M 期货权限
BINANCE_API_SECRET=你的secret
TELEGRAM_BOT_TOKEN=你的bot_token  # 可选
TG_CHAT_ID=你的chat_id            # 可选
TG_PROXY=http://127.0.0.1:3067    # 可选
```

### 5. 配置策略参数

编辑 `config.json`（参数说明见 README）。关键项：

```json
{
  "modes": {
    "long":  { "leverage": 10, "max_positions": 5, "stop_loss": 0.06, "entry_score": 73 },
    "short": { "leverage": 10, "max_positions": 4, "stop_loss": 0.04, "entry_score": 50 }
  }
}
```

### 6. 启动

```bash
python3 unified_engine.py            # 单次扫描（测试）
python3 unified_engine.py --status   # 查看状态
python3 unified_engine.py --loop     # 持续运行（生产）
```

## 命令行参数

| 命令 | 说明 |
|------|------|
| `python3 unified_engine.py` | 单次扫描后退出（测试用） |
| `python3 unified_engine.py --status` | 打印当前持仓与状态 |
| `python3 unified_engine.py --loop` | 持续循环运行（生产） |

## 环境变量（.env）

| 变量 | 必填 | 说明 |
|------|------|------|
| `BINANCE_API_KEY` | ✅ | Binance 合约 API Key |
| `BINANCE_API_SECRET` | ✅ | Binance 合约 API Secret |
| `TELEGRAM_BOT_TOKEN` | ⬜ | TG 机器人 Token（@BotFather） |
| `TG_CHAT_ID` | ⬜ | TG 聊天 ID（@userinfobot） |
| `TG_PROXY` | ⬜ | TG 代理地址 |
| `OKX_API_KEY` / `OKX_SECRET_KEY` / `OKX_PASSPHRASE` | ⬜ | 仅 smart_money_collector 链上采集用 |

## launchd 守护（macOS 生产部署）

见 `deploy/` 目录模板。替换路径占位符后加载：

```bash
sed -e "s|__INSTALL_DIR__|$(pwd)|g" -e "s|__PYTHON__|$(which python3)|g" \
    deploy/com.yaobi.unified-engine.plist.template \
    > ~/Library/LaunchAgents/com.yaobi.unified-engine.plist
launchctl load ~/Library/LaunchAgents/com.yaobi.unified-engine.plist
```

⚠️ 重启引擎只用 `launchctl kickstart -k gui/$(id -u)/com.yaobi.unified-engine`，
不要 `pkill + nohup`（会导致双进程对同一持仓重复挂止损单 → -4130 错误）。

## 评分加成体系（普通币）

```
基础分(long_mode / short_mode)
  + OI 资金流相位分析（oi_flow_analyzer）
  + 链上聪明钱（smart_money_collector 采集）
  + 多空账户比
  + 资金费率
  + 启动检测
  = 综合评分 → 与入场门槛比较
```

美股代币(EQUITY/TRADIFI_PERPETUAL)跳过上述加密专用加成，走 `calc_equity_score` 纯技术评分。

## 止盈止损流程

```
开仓 → 挂物理止损单(-stop_loss)
  ↓ 浮盈 40%
分批止盈：卖出 50% 仓位
  ↓ 持续盈利
峰值追踪SL：按峰值分档回撤(2%~8%) × ATR系数(0.7~2.0)，钳制 [1.5%, 12%]
  ↓ 回撤触发 / 评分跌破离场阈值
平仓 → 记录 memory → 复盘 → 反馈调参
```

## 常见问题

**Q: 主引擎需要装 pandas 吗？**
A: 不需要，主引擎纯标准库。pandas/requests 仅回测脚本用，Flask 仅看板用。

**Q: 如何查看持仓？**
A: `python3 unified_engine.py --status` 或启动 dashboard。

**Q: 止损单丢失怎么办？**
A: 引擎每轮扫描会校验并补挂；也可手动 `python3 place_stoploss.py`。

**Q: 如何只做多 / 只做空？**
A: 编辑 `config.json` 把对应方向 `enabled` 设为 false。

## 风险警告

⚠️ 期货杠杆高风险，可能损失全部本金。仅供学习研究，风险自负。先用小仓位验证，只用闲置资金。

## 许可证

MIT License
