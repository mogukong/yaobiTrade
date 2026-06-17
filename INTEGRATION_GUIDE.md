# 做空模式 v2.0 集成指南

## 概述

基于 RIVER/RAVE/H/SAHARA/OPN 复盘优化的做空评分系统，新增以下功能：

### 新增功能

1. **EMA趋势判断** (15分)
   - EMA20+50双线下方：+15分
   - 仅EMA20下方：+10分
   - 趋势已转弱时做空更安全

2. **价格涨+OI暴增见顶信号** (18分)
   - 24h涨幅>20% + OI增>30%：+18分
   - 24h涨幅>10% + OI增>20%：+12分
   - 暴涨后见顶是最强做空信号

3. **四种做空模式识别**
   - 暴涨后见顶 (权重1.3x)
   - 趋势转弱 (权重1.2x)
   - OI背离 (权重1.25x)
   - 恐慌性抛售 (权重1.1x)

4. **动态止损设置**
   - 根据模式自动调整止损比例
   - 暴涨后见顶：5%
   - 趋势转弱：6%
   - OI背离：6%
   - 恐慌性抛售：8%

5. **仓位大小优化**
   - 强信号(≥80)：20%保证金
   - 中等信号(60-79)：15%保证金
   - 弱信号(40-59)：10%保证金
   - 极弱信号(<40)：5%保证金

---

## 集成步骤

### 步骤1: 备份当前系统

```bash
cd ~/yaobiTrade
cp unified_system/modes/short_mode.py unified_system/modes/short_mode_backup.py
```

### 步骤2: 更新主引擎

在 `unified_engine.py` 中修改导入：

```python
# 旧导入
from modes.short_mode import calc_short_score, get_entry_reasons as short_reasons

# 新导入
from modes.short_mode_v2 import calc_short_score_v2, get_entry_reasons_v2 as short_reasons
```

### 步骤3: 修改扫描逻辑

在扫描循环中，添加EMA数据获取：

```python
def get_ema_data(klines):
    """计算EMA数据"""
    closes = [k['close'] for k in klines]
    
    # 计算EMA20
    ema20 = calculate_ema(closes, 20)
    
    # 计算EMA50
    ema50 = calculate_ema(closes, 50)
    
    return {
        "ema20": ema20,
        "ema50": ema50,
    }

def calculate_ema(prices, period):
    """计算EMA"""
    if len(prices) < period:
        return prices[-1] if prices else 0
    
    multiplier = 2 / (period + 1)
    ema = prices[0]
    
    for price in prices[1:]:
        ema = (price - ema) * multiplier + ema
    
    return ema
```

### 步骤4: 更新评分调用

```python
# 旧调用
score, details, reasons = calc_short_score(
    symbol, klines, funding, oi_data, ls_ratio, taker
)

# 新调用
ema_data = get_ema_data(klines)
score, details, reasons, pattern, stop_loss_pct = calc_short_score_v2(
    symbol, klines, funding, oi_data, ls_ratio, taker, ema_data
)
```

### 步骤5: 更新开仓逻辑

```python
def open_short_position(symbol, score, details, reasons, pattern, stop_loss_pct):
    """开空仓"""
    # 计算仓位大小
    balance = get_balance()
    position = calculate_position_size(balance['available'], score)
    
    # 获取当前价格
    current_price = get_current_price(symbol)
    
    # 计算止损价格
    stop_loss_price = get_stop_loss_price(current_price, stop_loss_pct, "SHORT")
    
    # 开仓
    result = open_position(
        symbol=symbol,
        direction="SHORT",
        margin_usd=position['margin'],
        leverage=10,
        price=current_price,
        score=score,
        reasons=reasons,
        details=details
    )
    
    if result:
        # 设置止损单
        place_stop_loss(symbol, stop_loss_price, "SHORT")
        
        # 记录交易
        record_entry(
            symbol=symbol,
            direction="SHORT",
            entry_price=current_price,
            stop_loss_price=stop_loss_price,
            pattern=pattern,
            score=score,
            details=details
        )
    
    return result
```

### 步骤6: 更新TG报告

在TG报告中添加模式信息：

```python
def format_short_report(symbol, score, details, reasons, pattern):
    """格式化做空报告"""
    lines = []
    
    # 模式信息
    if pattern:
        pattern_name = SHORT_PATTERNS[pattern]['name']
        lines.append(f"🎯 模式: {pattern_name}")
    
    # 评分
    lines.append(f"📊 评分: {score}/100")
    
    # 详细维度
    lines.append(f"  价格弱势: {details.get('price_change_24h', 0):.1f}%")
    lines.append(f"  EMA状态: {details.get('ema_status', 'N/A')}")
    lines.append(f"  OI变化: {details.get('oi_change_24h', 0):.1f}%")
    lines.append(f"  资金费率: {details.get('funding_rate', 0)*100:.2f}%")
    lines.append(f"  多空比: {details.get('long_ratio', 50):.1f}%")
    lines.append(f"  量比: {details.get('volume_ratio', 1):.1f}x")
    
    # 入场理由
    lines.append(f"  理由: {', '.join(reasons)}")
    
    return '\n'.join(lines)
```

---

## 测试验证

### 测试1: 暴涨后见顶模式

```python
# 模拟OPN暴跌前数据
test_klines = {
    "close": 0.15,
    "price_change_24h": 145.33,
    "price_change_4h": 20.5,
    "rsi": 75,
}

test_oi = {
    "oi_change_24h": 184.76,
    "oi_change_4h": 45.2,
}

test_funding = {"rate": 0.0097}
test_ls_ratio = {"long_ratio": 68}
test_taker = {"volume_ratio": 1.8, "taker_sell_ratio": 55}

score, details, reasons, pattern, sl_pct = calc_short_score_v2(
    "OPNUSDT", test_klines, test_funding, test_oi, test_ls_ratio, test_taker
)

print(f"评分: {score}")
print(f"模式: {pattern}")
print(f"止损: {sl_pct*100}%")
print(f"理由: {reasons}")
```

预期输出：
```
评分: 85-95
模式: surge_top
止损: 5.0%
理由: ['🎯暴涨后见顶', '价涨OI暴增=见顶', 'RSI75超买', ...]
```

### 测试2: 趋势转弱模式

```python
# 模拟RAVE暴跌前数据
test_klines = {
    "close": 0.35,
    "price_change_24h": -8.5,
    "price_change_4h": -5.2,
    "rsi": 45,
}

test_ema = {
    "ema20": 0.38,
    "ema50": 0.40,
}

score, details, reasons, pattern, sl_pct = calc_short_score_v2(
    "RAVEUSDT", test_klines, test_funding, test_oi, test_ls_ratio, test_taker, test_ema
)

print(f"评分: {score}")
print(f"模式: {pattern}")
```

预期输出：
```
评分: 60-75
模式: trend_weak
止损: 6.0%
```

---

## 回测验证

在部署前，建议用历史数据回测验证：

```bash
cd ~/yaobiTrade
python3 backtest/backtest_short_v2.py --symbols RIVER,RAVE,H,SAHARA,OPN --days 30
```

回测指标：
- 胜率 > 45%
- 平均盈利 > 15%
- 最大回撤 < 30%
- 盈亏比 > 1.5

---

## 部署检查清单

### 部署前
- [ ] 备份当前系统
- [ ] 运行单元测试
- [ ] 回测验证通过
- [ ] 检查API权限

### 部署中
- [ ] 更新导入语句
- [ ] 修改扫描逻辑
- [ ] 更新开仓逻辑
- [ ] 更新TG报告格式

### 部署后
- [ ] 检查日志输出
- [ ] 验证评分计算
- [ ] 测试开仓流程
- [ ] 监控首次交易

---

## 风险提示

1. **回测不代表未来表现** - 历史数据可能有过拟合风险
2. **妖币波动极大** - 单日涨跌50%以上常见
3. **做空风险高于做多** - 理论上损失无限
4. **严格止损** - 入场必须立即挂止损单
5. **仓位控制** - 单笔止损<10%，日亏损<50%

---

## 文件清单

```
unified_system/
├── modes/
│   ├── short_mode.py          # 旧版做空评分
│   ├── short_mode_v2.py       # 新版做空评分（待集成）
│   └── short_mode_backup.py   # 备份文件
├── config/
│   └── short_mode_v2.json     # 新版配置文件
└── INTEGRATION_GUIDE.md       # 本集成指南
```

---

## 联系支持

如有问题，请查看：
1. 日志文件：`engine_log.txt`
2. 状态文件：`engine_state.json`
3. 配置文件：`config.json`

---

**最后更新**: 2026年6月9日
**版本**: v2.0
**状态**: 待集成
