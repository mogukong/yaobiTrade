"""
第二层: 离场记忆 - 记录平仓详情和亏损标签
亏损会被自动打标签，系统知道具体是哪类亏
"""
import json, os, tempfile
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MEMORY_FILE = os.path.join(BASE_DIR, "exit_memory.json")

# 亏损标签定义 - 完整版
LOSS_TAGS = {
    # 速度类
    "quick_loss": "快速亏损",           # 入场后很快亏钱
    "small_loss": "小额亏损",           # 小于3%的亏损
    
    # 形态类
    "chase_high": "追高回撤",           # 盈利后回撤变亏
    "false_breakout": "假突破",         # 有盈利但最终亏
    "timeout_loss": "超时亏损",         # 持仓时间过长亏损
    "weak_direction": "弱方向亏损",     # 方向不明确亏损
    
    # 资金流类
    "funding_headwind": "资金流逆风",   # 资金费率不利
    "smart_money_headwind": "聪明钱逆风",  # 聪明钱方向相反
    "oi_divergence": "OI背离亏损",      # OI与价格背离
    
    # 外部因素
    "news_headwind": "新闻逆风",        # 新闻面不利
    "kronos_headwind": "Kronos逆风",    # Kronos预测相反
    "prediction_market_headwind": "预测市场逆风",  # 预测市场相反
    
    # 数据质量类
    "low_coverage_loss": "低数据覆盖亏损",  # 数据不足亏损
    "data_gap_loss": "数据缺口亏损",    # 关键数据缺失
    
    # 执行类
    "high_risk_execution": "执行风险过高",  # 执行风险评分过高
    "slippage_loss": "滑点亏损",        # 滑点导致亏损
    
    # 市场环境类
    "trend_against": "趋势逆风",        # 大亏>8%
    "volatility_spike": "波动率暴增",   # 波动率突然增大
    "liquidity_trap": "流动性陷阱",     # 流动性不足
    "crowd_squeeze": "拥挤踩踏",       # 拥挤交易踩踏
}


def _load():
    try:
        with open(MEMORY_FILE) as f:
            return json.load(f)
    except Exception:
        return []


def _save(data):
    fd, tmp = tempfile.mkstemp(dir=BASE_DIR, suffix='.tmp')
    with os.fdopen(fd, 'w') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, MEMORY_FILE)


def auto_tag_loss(entry_record: dict, pnl_pct: float, hold_hours: float,
                  exit_type: str, peak_pnl: float, market_context: dict = None) -> list:
    """自动给亏损交易打标签"""
    tags = []
    ctx = market_context or {}

    # === 速度类 ===
    # 快速亏损: 入场后很快亏钱
    if pnl_pct < -3 and hold_hours < 4:
        tags.append("quick_loss")
    
    # 小额亏损: 小于3%的亏损
    if -3 < pnl_pct < 0:
        tags.append("small_loss")
    
    # 超时亏损: 持仓超过24小时亏损
    if hold_hours > 24 and pnl_pct < 0:
        tags.append("timeout_loss")

    # === 形态类 ===
    # 追高回撤: 盈利后回撤变亏
    if peak_pnl > 5 and pnl_pct < 0:
        tags.append("chase_high")

    # 假突破: 有盈利但最终亏
    if peak_pnl > 3 and pnl_pct < -2:
        tags.append("false_breakout")

    # === 资金流类 ===
    # 资金流逆风
    if ctx.get("funding_rate", 0) > 0.05 and pnl_pct < 0:
        tags.append("funding_headwind")

    # 聪明钱逆风
    if ctx.get("smart_money_divergence", 0) > 20 and pnl_pct < 0:
        tags.append("smart_money_headwind")
    
    # OI背离
    if ctx.get("oi_divergence", False) and pnl_pct < 0:
        tags.append("oi_divergence")

    # === 外部因素 ===
    # Kronos逆风 (只在数据存在时触发)
    kronos = ctx.get("kronos_score")
    if kronos is not None and kronos < 30 and pnl_pct < 0:
        tags.append("kronos_headwind")
    
    # 预测市场逆风 (只在数据存在时触发)
    pm = ctx.get("prediction_market_score")
    if pm is not None and pm < 30 and pnl_pct < 0:
        tags.append("prediction_market_headwind")

    # === 数据质量类 ===
    # 低数据覆盖
    coverage = entry_record.get("data_coverage", {})
    if coverage.get("score", 100) < 60 and pnl_pct < 0:
        tags.append("low_coverage_loss")
    
    # 数据缺口
    if ctx.get("data_gap", False) and pnl_pct < 0:
        tags.append("data_gap_loss")

    # === 执行类 ===
    # 执行风险过高
    if entry_record.get("execution_risk_score", 0) > 7:
        tags.append("high_risk_execution")
    
    # 滑点亏损
    if ctx.get("slippage_pct", 0) > 0.5 and pnl_pct < 0:
        tags.append("slippage_loss")

    # === 市场环境类 ===
    # 大亏 (趋势逆风)
    if pnl_pct < -8:
        tags.append("trend_against")

    # 波动率暴增
    if ctx.get("volatility_spike", False):
        tags.append("volatility_spike")

    # 流动性陷阱
    if ctx.get("spread_bps", 0) > 10 and pnl_pct < 0:
        tags.append("liquidity_trap")

    return tags


def record_exit(
    trade_id: str,
    symbol: str,
    direction: str,
    entry_price: float,
    exit_price: float,
    pnl_pct: float,
    pnl_usd: float,
    exit_type: str,  # stop_loss, partial_tp, trailing_tp, timeout, weak_exit, score_exit
    hold_hours: float,
    peak_pnl: float = 0,
    entry_record: dict = None,
    market_context: dict = None,
) -> dict:
    """记录一笔离场"""
    entry = entry_record or {}
    tags = []

    if pnl_pct < 0:
        # 转换为百分比形式传给auto_tag_loss (引擎传小数如-0.0441, 标签函数期望-4.41)
        tags = auto_tag_loss(entry, pnl_pct * 100, hold_hours, exit_type, peak_pnl * 100, market_context)

    exit_record = {
        "trade_id": trade_id,
        "exit_time": datetime.now().isoformat(),
        "symbol": symbol,
        "direction": direction,
        "entry_price": entry_price,
        "exit_price": exit_price,
        "pnl_pct": round(pnl_pct * 100, 2),
        "pnl_usd": round(pnl_usd, 2),
        "exit_type": exit_type,
        "hold_hours": round(hold_hours, 1),
        "peak_pnl_pct": round(peak_pnl * 100, 2),
        "loss_tags": tags,
        "loss_tag_labels": [LOSS_TAGS.get(t, t) for t in tags],
        "win": pnl_pct > 0,
        # 入场信息（来自 entry_record，便于复盘分析）
        "entry_score": entry.get("total_score", 0),
        "entry_pattern": entry.get("factor_attribution", "") or entry.get("extra", {}).get("pattern", ""),
        "entry_reasons": entry.get("entry_reasons", []),
        "entry_factors": entry.get("factors", {}),
        "candidate_source": entry.get("candidate_source", ""),
    }

    data = _load()
    data.append(exit_record)
    _save(data)
    return exit_record


def get_recent_exits(n: int = 50) -> list:
    return _load()[-n:]


def get_loss_stats(recent_n: int = 36) -> dict:
    """统计最近N笔的亏损标签分布"""
    exits = _load()[-recent_n:]
    tag_counts = {}
    for e in exits:
        for tag in e.get("loss_tags", []):
            tag_counts[tag] = tag_counts.get(tag, 0) + 1
    return {
        "total_exits": len(exits),
        "losses": sum(1 for e in exits if not e.get("win")),
        "tag_distribution": tag_counts,
    }
