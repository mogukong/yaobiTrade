"""
第一层: 交易记忆 - 记录每笔开仓的完整上下文
不只记赚亏，把开仓时的所有信息都写进日志
"""
import json, os, tempfile
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MEMORY_FILE = os.path.join(BASE_DIR, "trade_memory.json")


def _load():
    try:
        with open(MEMORY_FILE) as f:
            return json.load(f)
    except FileNotFoundError:
        return []
    except json.JSONDecodeError as e:
        print(f"⚠️ trade_memory.json损坏: {e}")
        return []


def _save(data):
    fd, tmp = tempfile.mkstemp(dir=BASE_DIR, suffix='.tmp')
    with os.fdopen(fd, 'w') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, MEMORY_FILE)


def record_entry(
    # 基础信息
    symbol: str,
    direction: str,  # "LONG" or "SHORT"
    strategy_version: str,
    leverage: int,
    margin_usd: float,
    notional_usd: float,
    entry_price: float,
    quantity: float,
    
    # 评分体系
    total_score: float,
    data_coverage_score: float = 0,  # 数据覆盖分
    professional_score: float = 0,   # 专业评分
    market_quality_score: float = 0, # 行情质量分
    entry_timing_score: float = 0,   # 入场时机分
    funding_flow_score: float = 0,   # 资金流分
    execution_risk_score: float = 0, # 执行风险分
    resonance_count: int = 0,        # 共振数量
    
    # 候选来源和理由
    candidate_source: str = "",
    entry_reasons: list = None,
    
    # 详细因子
    factors: dict = None,
    # factors 包含:
    # - atr_volatility: ATR波动
    # - trend_strength: 趋势强度
    # - sentiment_score: 情绪分
    # - oi_change_pct: OI变化
    # - news_score: 新闻分
    # - smart_money_score: 聪明钱分
    # - prediction_market_score: 预测市场分
    # - kronos_score: Kronos分
    
    # 预估指标
    estimated_ev: float = 0,         # 预估EV
    estimated_win_rate: float = 0,   # 预估胜率
    estimated_rr: float = 0,         # 预估盈亏比
    position_scale: float = 1.0,     # 仓位缩放系数
    factor_attribution: str = "",    # 因子归因摘要
    
    # 数据覆盖
    data_coverage: dict = None,
    
    # 额外上下文
    extra: dict = None,
) -> dict:
    """记录一笔开仓交易的完整上下文"""

    trade_id = f"T{datetime.now().strftime('%Y%m%d%H%M%S%f')[:17]}"  # 含毫秒
    entry = {
        # 基础信息
        "trade_id": trade_id,
        "timestamp": datetime.now().isoformat(),
        "symbol": symbol,
        "direction": direction,
        "strategy_version": strategy_version,
        "leverage": leverage,
        "margin_usd": round(margin_usd, 2),
        "notional_usd": round(notional_usd, 2),
        "entry_price": entry_price,
        "quantity": quantity,
        
        # 评分体系
        "total_score": round(total_score, 1),
        "data_coverage_score": round(data_coverage_score, 1),
        "professional_score": round(professional_score, 1),
        "market_quality_score": round(market_quality_score, 1),
        "entry_timing_score": round(entry_timing_score, 1),
        "funding_flow_score": round(funding_flow_score, 1),
        "execution_risk_score": round(execution_risk_score, 1),
        "resonance_count": resonance_count,
        
        # 候选来源和理由
        "candidate_source": candidate_source,
        "entry_reasons": entry_reasons or [],
        
        # 详细因子
        "factors": factors or {},
        
        # 预估指标
        "estimated_ev": round(estimated_ev, 4),
        "estimated_win_rate": round(estimated_win_rate, 4),
        "estimated_rr": round(estimated_rr, 2),
        "position_scale": round(position_scale, 2),
        "factor_attribution": factor_attribution,
        
        # 数据覆盖
        "data_coverage": data_coverage or {},
        
        # 额外上下文
        "extra": extra or {},
    }

    data = _load()
    data.append(entry)
    _save(data)
    return entry


def get_open_trades() -> list:
    """获取所有未平仓交易"""
    return _load()


def update_trade(trade_id: str, updates: dict):
    """更新交易记录"""
    data = _load()
    for trade in data:
        if trade.get("trade_id") == trade_id:
            trade.update(updates)
            break
    _save(data)
