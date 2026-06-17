# 妖币猎手统一系统 - 完整工作流程

## 系统架构概览

```
┌─────────────────────────────────────────────────────────────────┐
│                     健康检查系统 (每小时)                          │
│  监控进程 | 自动修复精度错误 | 日志轮转 | 持仓超时告警              │
└─────────────────────────────────────────────────────────────────┘
                              ↓ 监控

┌─────────────────────┐    ┌──────────────────────┐    ┌──────────────┐
│  Smart Money采集器   │    │   Unified Engine     │    │  Notifier    │
│   (每5分钟)         │───▶│   (主引擎, 连续运行)  │───▶│  (TG通知)    │
│                     │    │                      │    │              │
│ • onchainos信号     │    │ • 扫描候选币          │    │ • 开仓通知   │
│ • 聪明钱追踪        │    │ • 评分与过滤          │    │ • 平仓通知   │
│ • OKX跟单数据       │    │ • 入场与止损          │    │ • 健康告警   │
│                     │    │ • 峰值追踪止盈        │    │              │
└─────────────────────┘    └──────────────────────┘    └──────────────┘
                              ↓ 读取
                    smart_money_cache.json
                    trade_memory.json
                    exit_history.json
```

---

## 一、Smart Money 采集器 (后台常驻)

**运行频率**: 每5分钟一次
**进程**: `smart_money_collector.py`
**输出**: `smart_money_cache.json`

### 1.1 数据源

#### onchainos CLI (链上数据)
```bash
# 信号聚合 (Smart Money + Whale买入信号)
onchainos signal list --chain sol/eth/bsc/base --wallet-type 1,3 --limit 50

# 追踪交易 (Smart Money + KOL实际交易)
onchainos tracker activities --tracker-type smart_money/kol --trade-type 1
```

#### OKX 跟单牛人 (CEX数据)
```
GET /api/v5/copytrading/public-current-subpositions
→ 获取CEX牛人持仓(403暂不可用，非关键)
```

### 1.2 数据处理流程

```
采集原始数据
  ↓
过滤有效期 (1小时TTL)
  ↓
按token聚合
  ↓
计算热度评分:
  • Smart Money信号: +10分 (30分钟内x2)
  • Whale信号: +8分
  • KOL信号: +5分
  • 多地址同时买入(>3个): +5分
  • 低卖出率(<20%): +3分
  • Tracker交易活动: +8分(SM) / +4分(KOL)
  ↓
保存到 smart_money_cache.json
```

### 1.3 输出格式

```json
{
  "updated_at": "2026-06-15T14:00:00",
  "updated_ts": 1749964800,
  "token_heat": {
    "ANSEM": {
      "score": 372,
      "signals_count": 15,
      "buy_amount_usd": 250000,
      "wallet_types": ["smart_money", "whale"],
      "chains": ["sol"],
      "addresses": ["0xabc...", "0xdef..."],
      "latest_ts": 1749964500000
    }
  },
  "top_tokens": [["ANSEM", {...}], ["SOL", {...}]]
}
```

---

## 二、Unified Engine (主引擎)

**运行模式**: 连续循环
**进程**: `unified_engine.py`
**扫描频率**: 每5分钟完整扫描一轮

### 2.1 扫描流程

#### Tier1: 混合池扫描 (初筛)
```
1. 获取候选池:
   • 涨幅榜Top200 (24h涨幅排序)
   • 量能榜Top200 (24h成交量排序)
   • 去重 → 约300-320个币种

2. 预筛选:
   • 基础过滤: 价格>0.0001, 量能>100万USDT
   • 随机抽取150个 (降低API负载)

3. 深度评分:
   • 分别计算LONG/SHORT评分
   • 评分>80 → 立即开仓 (爆发模式)
   • 评分60-79 → 加入关注列表
   • 评分<60 → 丢弃
```

#### Tier2: 关注列表扫描 (持续跟踪)
```
每5分钟重新评分关注列表中的币种:
  • 评分>80 → 开仓
  • 评分<50 → 移除
  • 其他 → 继续观察
```

#### Tier3: Top热度扫描 (精选)
```
从量能榜Top100中:
  1. 筛选出评分>70的币种
  2. 取Top5最高分
  3. 评分>80 → 开仓
```

### 2.2 评分系统 v4.0 (按伪造成本分层)

#### 做多评分 (long_mode.py)

**第一层: 核心信号 (60分) - 伪造成本极高**
```python
# OI资金流 + 背离 (25分)
价格涨 + OI涨 > 15% → +25分 (真实买盘)
价格涨 + OI涨 > 8%  → +18分
价格涨 + OI平      → +12分

# OI持续性验证 (新增)
OI增加 + 6h持续一致 → +5分
OI增加 + 方向混乱   → -3分

# Taker买量 (20分)
买量占比 > 60% + 绝对值高 → +20分
买量占比 > 55%            → +15分

# 空头拥挤 (15分)
空头占比 > 65% → +15分 (反弹潜力)
空头占比 > 55% → +10分
```

**第二层: 辅助信号 (20分) - 伪造成本中等**
```python
# 量价配合 (10分)
成交量暴增 + 价格上涨 → +10分
量价齐升            → +8分

# 价格强势 (10分)
4h涨幅 > 15%  → +10分
4h涨幅 > 8%   → +7分
连续3根阳线   → +5分
```

**第三层: 技术过滤 (20分) - 伪造成本低**
```python
# EMA多头排列 (5分)
价格 > EMA20 > EMA50 → +5分

# RSI适中 (5分)
30 < RSI < 70 → +5分
RSI过热/过冷  → -3分

# 布林带突破 (5分)
价格突破上轨 → +5分

# 资金费率 (5分)
费率适中 → +5分
费率过高 → -5分 (多头拥挤)
```

**Smart Money加成 (最多+10分)**
```python
from smart_money_collector import get_token_smart_score

sm = get_token_smart_score(symbol)
if sm['score'] >= 50:  # 超强信号
    score += 10
elif sm['score'] >= 25:  # 强信号
    score += 7
elif sm['score'] >= 15:  # 中等信号
    score += 3
```

#### 做空评分 (short_mode.py)

**核心差异**:
```python
# 1. OI资金流 + 背离
价格跌 + OI涨 > 10% → +25分 (新空头开仓，最强信号)
价格暴涨 > 50% + OI暴增 > 30% → 检查趋势强度:
  • EMA多头排列 + 价格远离EMA20 > 10% → 0分 (强趋势，不做空)
  • 价格靠近EMA20 < 10% → +22分 (真见顶)

# 2. Taker卖量
卖量占比 > 60% → +20分

# 3. 多头拥挤
多头占比 > 65% → +15分

# 4. Smart Money反向信号
if sm['score'] >= 50:  # 链上大量买入
    score -= 8  # 做空扣分(逆势)
elif sm['score'] >= 25:
    score -= 5
```

### 2.3 入场过滤器

评分>80后，还需通过最终过滤:
```python
# 1. 持仓限制
if 当前持仓数 >= 4:
    return False

# 2. 流动性检查
if 24h成交量 < 100万USDT:
    return False

# 3. 冷却期检查
if symbol在冷却期 (亏损后30分钟):
    return False

# 4. 反馈记忆扣分
if symbol最近亏损过:
    score -= 5 * 亏损次数
    if score < 75:
        return False

# 5. OI质量检查
if OI异常 (过度背离):
    return False
```

### 2.4 开仓流程

```
1. 确定开仓
   ↓
2. 设置杠杆 (10x)
   ↓
3. 计算数量 (余额25% * 10x)
   ↓
4. 挂限价单 (回调1%):
   • 做多: 当前价 * 0.99
   • 做空: 当前价 * 1.01
   ↓
5. 记录到 pending_entries
   ↓
6. 等待成交 (10分钟超时)
   ↓
7. 成交后延迟1秒
   ↓
8. 挂止损单 (4-6%):
   • STOP_MARKET条件委托
   • 基于成交价计算
   • workingType: MARK_PRICE
   ↓
9. 记录到 trade_memory.json
   ↓
10. 发送TG通知
```

### 2.5 止盈止损系统

#### 固定止损 (开仓时设置)
```python
stop_loss_pct = 0.04  # 默认4%
if pattern == "surge_top":
    stop_loss_pct = 0.04  # 暴涨见顶
elif pattern == "new_shorts":
    stop_loss_pct = 0.04  # 新空开仓
elif pattern == "trend_weak":
    stop_loss_pct = 0.05  # 趋势转弱

挂单: Binance条件委托 (STOP_MARKET + closePosition)
```

#### 峰值追踪止盈 (动态调整)
```python
每5分钟检查持仓:
  1. 记录历史最高盈利: peak_profit_pct

  2. 触发条件:
     • 盈利 > 2% 才开始追踪

  3. 回撤止盈:
     • 从峰值回撤 30% → 平仓
     • 例: 峰值+10% → 当前+7% → 回撤30% → 平仓

  4. 动态调整止损:
     • 盈利 > 5%  → SL移至入场价 (保本)
     • 盈利 > 10% → SL移至+5% (锁定利润)
     • 盈利 > 20% → SL移至+15%

实现: 取消旧止损 → 挂新止损 (STOP_MARKET)
```

### 2.6 持仓监控

```
每5分钟循环:
  1. 同步Binance持仓
     ↓
  2. 交叉验证:
     • Binance有持仓但memory没记录 → 补录
     • memory有记录但Binance已平仓 → 标记并记录盈亏
     ↓
  3. 检查止损单:
     • 验证所有持仓都有止损保护
     • 丢失则重新挂单
     ↓
  4. 峰值追踪止盈:
     • 检查盈利 > 2% 的持仓
     • 计算回撤并触发平仓
     ↓
  5. 清理过期挂单:
     • 取消10分钟未成交的限价单
     • 取消无持仓的条件委托
```

---

## 三、健康检查系统

**运行频率**: 每1小时
**进程**: `health_check.py`
**功能**: 监控 + 自动修复

### 3.1 检查项目

```
1. 引擎进程检查
   → 停止 → launchctl kickstart重启 → TG通知

2. Smart Money采集器检查
   → 停止 → launchctl kickstart重启 → TG通知

3. 日志错误扫描 (最近1小时)
   → 精度错误 → 重启引擎刷新exchangeInfo → TG通知
   → 止损失败 → 记录(已兜底) → TG通知

4. 持仓超时检查
   → 持仓>24h → TG告警 → 人工判断

5. 日志文件大小
   → 超过100MB → 轮转为.log.bak → TG通知
```

### 3.2 自动修复流程

```
检测到精度错误:
  1. 提取币种列表 (regex: [\w]+USDT)
  2. 重启引擎 (launchctl kickstart)
  3. 等待5秒
  4. 发TG: "🔧 已重启引擎修复精度问题 (影响N个币种)"

检测到进程停止:
  1. launchctl kickstart重启
  2. 检查进程是否恢复
  3. 发TG: "🔧 XXX已停止，已自动重启" 或 "🚨 重启失败"
```

---

## 四、数据流与文件结构

### 4.1 关键文件

```
unified_system/
├── unified_engine.py              # 主引擎
├── smart_money_collector.py       # Smart Money采集器
├── health_check.py                # 健康检查
├── notifier.py                    # TG通知
│
├── modes/
│   ├── long_mode.py              # 做多评分逻辑
│   └── short_mode.py             # 做空评分逻辑
│
├── memory/
│   ├── trade_memory.json         # 持仓记录
│   ├── exit_history.json         # 平仓历史
│   └── feedback_memory.json      # 反馈记忆(亏损扣分)
│
├── smart_money_cache.json        # Smart Money热度缓存
├── engine_stdout.log             # 引擎日志
├── smart_money_collector.log     # 采集器日志
└── health_check.log              # 健康检查日志
```

### 4.2 数据流向

```
onchainos CLI
    ↓
smart_money_collector.py (每5分钟)
    ↓
smart_money_cache.json
    ↓
unified_engine.py (评分时读取)
    ↓
Binance API (开仓/平仓)
    ↓
trade_memory.json + exit_history.json
    ↓
notifier.py (TG通知)
```

---

## 五、完整运行示例

### 时间轴: 2026-06-15 14:00

```
14:00:00  Smart Money Collector 采集周期开始
14:00:05  ├─ onchainos signal list (sol/eth/bsc/base)
14:00:08  ├─ 收集200条信号
14:00:10  ├─ onchainos tracker activities (smart_money + kol)
14:00:13  ├─ 收集200条交易
14:00:15  ├─ OKX跟单API (403失败)
14:00:16  ├─ 聚合热度: 62个代币
14:00:16  └─ 保存 smart_money_cache.json

14:00:20  Unified Engine 扫描周期开始
14:00:21  ├─ Tier1: 涨幅池200 + 量能池200 = 混合池310
14:00:22  ├─ 预筛选150个候选 (LONG)
14:02:30  ├─ 评分完成: WETUSDT 89分 → 爆发开仓
14:02:31  │   ├─ 设置杠杆10x
14:02:32  │   ├─ 挂限价单 @ 0.065260 (回调1%)
14:02:42  │   └─ 记录pending_entries
14:03:00  ├─ 关注列表扫描: 2个币
14:03:05  ├─ Tier3: Top5精选
14:03:10  └─ 扫描完成

14:04:00  WETUSDT 限价单成交
14:04:01  ├─ 延迟1秒等待持仓同步
14:04:02  ├─ 挂止损单 @ 0.062650 (4%)
14:04:03  ├─ 记录trade_memory.json
14:04:04  └─ TG通知: "🎯 开仓 WETUSDT LONG"

14:05:00  持仓监控周期
14:05:01  ├─ 同步Binance: 5个持仓
14:05:02  ├─ GRASSUSDT +2.71% (峰值+3.2%)
14:05:03  ├─ WETUSDT +1.23%
14:05:04  ├─ 验证止损单: 5个都正常
14:05:05  └─ 无需调整

14:05:20  健康检查开始
14:05:21  ├─ 引擎进程: ✓ 运行中
14:05:22  ├─ Smart Money: ✓ 运行中
14:05:23  ├─ 日志扫描: 24条错误 (GRASS止损重复)
14:05:24  ├─ 持仓超时: 无
14:05:25  ├─ 日志大小: 45MB (正常)
14:05:26  └─ TG通知: "⚠️ 1个币种止损失败(已兜底)"

14:10:00  下一个扫描周期开始...
```

---

## 六、关键参数配置

```python
# 引擎配置
SCAN_INTERVAL = 300秒           # 扫描间隔
MAX_POSITIONS = 4               # 最大持仓数
MARGIN_PER_TRADE = 0.25         # 单笔仓位25%
LEVERAGE = 10                   # 杠杆10倍
ENTRY_PULLBACK = 0.01           # 限价单回调1%
LIMIT_ORDER_TTL = 600秒         # 限价单超时10分钟

# 评分阈值
SCORE_OPEN = 80                 # 开仓阈值
SCORE_WATCH = 60                # 关注阈值
SCORE_REMOVE = 50               # 移除阈值

# 止盈止损
STOP_LOSS_PCT = 0.04            # 止损4%
PEAK_TRACK_START = 0.02         # 峰值追踪起点2%
PEAK_TRACK_DRAWDOWN = 0.30      # 峰值回撤30%平仓
BREAKEVEN_PROFIT = 0.05         # 5%盈利移动止损至保本

# Smart Money
COLLECT_INTERVAL = 300秒        # 采集间隔5分钟
SIGNAL_TTL = 3600秒             # 信号有效期1小时
SMART_SCORE_THRESHOLD = 15      # 加分阈值

# 健康检查
HEALTH_CHECK_INTERVAL = 3600秒  # 1小时
LOG_SIZE_LIMIT = 100MB          # 日志轮转阈值
```

---

## 七、系统优势总结

### 7.1 信号质量 (按伪造成本排序)
1. **OI资金流** - 真金白银，伪造成本极高
2. **Taker主动买卖量** - 反映真实意愿
3. **Smart Money链上数据** - 聪明钱买入信号
4. **多空比** - 反向拥挤指标
5. **OI持续性验证** - 过滤脉冲假信号
6. **技术指标** - 低成本，主要用于过滤

### 7.2 风控机制
- 固定止损4-6% (开仓时挂单)
- 峰值追踪止盈 (动态调整)
- 反馈记忆系统 (亏损币种扣分)
- 持仓数量限制 (最多4个)
- 冷却期机制 (亏损后30分钟)
- 健康检查自动修复 (1小时检查一次)

### 7.3 自愈能力
- 进程停止 → 自动重启
- 精度错误 → 自动刷新缓存
- 止损失败 → 兜底市价平仓
- 日志过大 → 自动轮转
- 限价单超时 → 自动取消

### 7.4 性能优化
- exchangeInfo缓存 (减少2-3MB重复请求)
- 混合池去重 (避免重复评分)
- 随机抽样 (降低API负载)
- Smart Money缓存 (5分钟刷新)
- 分层评分 (快速过滤低分币)

---

## 八、监控与调试

### 实时监控
```bash
# 引擎日志
tail -f unified_system/engine_stdout.log

# Smart Money日志
tail -f unified_system/smart_money_collector.log

# 健康检查日志
tail -f unified_system/health_check.log
```

### 查看当前状态
```bash
# 进程状态
launchctl list | grep yaobi

# 持仓记录
cat unified_system/memory/trade_memory.json | jq

# Smart Money缓存
cat unified_system/smart_money_cache.json | jq '.top_tokens[:5]'
```

### 手动触发
```bash
# 手动运行健康检查
python3 unified_system/health_check.py

# 手动采集Smart Money
python3 unified_system/smart_money_collector.py

# 手动测试评分
python3 -c "from unified_engine import calculate_score; ..."
```

---

**系统版本**: v4.0
**最后更新**: 2026-06-15
**状态**: 生产运行中
