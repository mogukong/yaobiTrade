"""
第三层: 滚动复盘记忆 - 最近24笔交易聚合分析
至少12笔有效样本才触发调整，冷却360分钟
"""
import json, os, time
from datetime import datetime
from collections import defaultdict

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
REVIEW_FILE = os.path.join(BASE_DIR, "review_memory.json")
TRADE_FILE = os.path.join(BASE_DIR, "trade_memory.json")
EXIT_FILE = os.path.join(BASE_DIR, "exit_memory.json")

REVIEW_WINDOW = 24  # 最近24笔
MIN_SAMPLES = 8     # 至少8笔有效样本(降低，12冷启动太慢)
COOLDOWN_SECONDS = 120 * 60  # 120分钟冷却(之前360太长)


def _load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []


def _save(path, data):
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix='.tmp')
    with os.fdopen(fd, 'w') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def run_review() -> dict:
    """执行一次滚动复盘"""
    exits = _load(EXIT_FILE)
    trades = _load(TRADE_FILE)

    if len(exits) < MIN_SAMPLES:
        return {"status": "insufficient_data", "count": len(exits), "min_required": MIN_SAMPLES}

    # 冷却检查
    reviews = _load(REVIEW_FILE)
    if reviews:
        last_review_time = reviews[-1].get("timestamp", "")
        if last_review_time:
            try:
                last_ts = datetime.fromisoformat(last_review_time).timestamp()
                if time.time() - last_ts < COOLDOWN_SECONDS:
                    remaining = int((COOLDOWN_SECONDS - (time.time() - last_ts)) / 60)
                    return {"status": "cooldown", "remaining_minutes": remaining}
            except (ValueError, TypeError):
                pass

    recent_exits = exits[-REVIEW_WINDOW:]
    recent_trade_ids = {e.get("trade_id") for e in recent_exits}
    recent_trades = [t for t in trades if t.get("trade_id") in recent_trade_ids]

    # === 基础统计 ===
    total = len(recent_exits)
    wins = [e for e in recent_exits if e.get("win")]
    losses = [e for e in recent_exits if not e.get("win")]
    total_pnl = sum(e.get("pnl_usd", 0) for e in recent_exits)
    win_rate = len(wins) / total * 100 if total > 0 else 0

    # === 多空表现 ===
    long_exits = [e for e in recent_exits if e.get("direction") == "LONG"]
    short_exits = [e for e in recent_exits if e.get("direction") == "SHORT"]
    long_wr = sum(1 for e in long_exits if e.get("win")) / len(long_exits) * 100 if long_exits else 0
    short_wr = sum(1 for e in short_exits if e.get("win")) / len(short_exits) * 100 if short_exits else 0
    long_pnl = sum(e.get("pnl_usd", 0) for e in long_exits)
    short_pnl = sum(e.get("pnl_usd", 0) for e in short_exits)

    # === 按币种统计 ===
    by_symbol = defaultdict(lambda: {"wins": 0, "losses": 0, "pnl": 0, "avg_hold": 0, "hold_count": 0})
    for e in recent_exits:
        sym = e.get("symbol", "")
        by_symbol[sym]["pnl"] += e.get("pnl_usd", 0)
        by_symbol[sym]["hold_count"] += 1
        by_symbol[sym]["avg_hold"] += e.get("hold_hours", 0)
        if e.get("win"):
            by_symbol[sym]["wins"] += 1
        else:
            by_symbol[sym]["losses"] += 1
    
    # 计算平均持仓时间
    for sym_data in by_symbol.values():
        if sym_data["hold_count"] > 0:
            sym_data["avg_hold"] = sym_data["avg_hold"] / sym_data["hold_count"]

    # 找出拖累最大的币 (按盈亏排序)
    worst_symbols = sorted(by_symbol.items(), key=lambda x: x[1]["pnl"])[:3]

    # === 退出类型统计 ===
    exit_type_stats = defaultdict(lambda: {"count": 0, "wins": 0, "losses": 0, "pnl": 0})
    for e in recent_exits:
        et = e.get("exit_type", "unknown")
        exit_type_stats[et]["count"] += 1
        exit_type_stats[et]["pnl"] += e.get("pnl_usd", 0)
        if e.get("win"):
            exit_type_stats[et]["wins"] += 1
        else:
            exit_type_stats[et]["losses"] += 1

    # 找出失败最多的退出类型
    worst_exit_types = sorted(
        [(et, stats) for et, stats in exit_type_stats.items() if stats["losses"] > 0],
        key=lambda x: x[1]["losses"],
        reverse=True
    )[:3]

    # === 亏损模式分析 ===
    loss_tags = defaultdict(int)
    for e in recent_exits:
        for tag in e.get("loss_tags", []):
            loss_tags[tag] += 1
    
    # 最常见的亏损形态
    common_loss_patterns = sorted(loss_tags.items(), key=lambda x: x[1], reverse=True)[:5]

    # === 数据缺口分析 ===
    data_gaps = defaultdict(int)
    for t in recent_trades:
        coverage = t.get("data_coverage", {})
        if coverage.get("score", 100) < 60:
            data_gaps["low_coverage"] += 1
        factors = t.get("factors", {})
        if not factors.get("oi_change_pct"):
            data_gaps["missing_oi"] += 1
        if not factors.get("funding_rate"):
            data_gaps["missing_funding"] += 1
        if not factors.get("smart_money_score"):
            data_gaps["missing_smart_money"] += 1

    # === 生成复盘报告 ===
    review = {
        "timestamp": datetime.now().isoformat(),
        "window": total,
        "win_rate": round(win_rate, 1),
        "total_pnl": round(total_pnl, 2),
        "long": {"count": len(long_exits), "win_rate": round(long_wr, 1), "pnl": round(long_pnl, 2)},
        "short": {"count": len(short_exits), "win_rate": round(short_wr, 1), "pnl": round(short_pnl, 2)},
        "worst_symbols": [{"symbol": s, **d} for s, d in worst_symbols],
        "worst_exit_types": [{"type": et, **stats} for et, stats in worst_exit_types],
        "loss_patterns": dict(common_loss_patterns),
        "data_gaps": dict(data_gaps),
        "exit_type_stats": dict(exit_type_stats),
        "actions": [],
    }

    # === 生成优化建议 ===
    actions = []
    
    # 低覆盖信号亏损偏多 -> 提高数据覆盖门槛
    if loss_tags.get("low_coverage_loss", 0) > 5:
        actions.append({
            "type": "raise_coverage",
            "severity": "high",
            "reason": f"低覆盖信号亏损{loss_tags['low_coverage_loss']}次，提高数据覆盖门槛"
        })
    
    # 快速亏损偏多 -> 追价过滤和入场缓冲要更严
    if loss_tags.get("quick_loss", 0) > 6:  # 至少6次(之前3太敏感)
        actions.append({
            "type": "tighten_entry",
            "severity": "high",
            "reason": f"快速亏损{loss_tags['quick_loss']}次，追价过滤和入场缓冲要更严"
        })
    
    # 超时亏损偏多 -> 弱方向更早减仓
    if loss_tags.get("timeout_loss", 0) > 5:  # 至少5次
        actions.append({
            "type": "early_exit_weak",
            "severity": "medium",
            "reason": f"超时亏损{loss_tags['timeout_loss']}次，弱方向更早减仓"
        })
    
    # 某个币持续拖累 -> 降低开仓权重
    for sym_data in worst_symbols:
        if sym_data[1]["pnl"] < -80:  # 亏损>80U才扣分(之前-50太敏感)
            actions.append({
                "type": "penalize_symbol",
                "symbol": sym_data[0],
                "severity": "high",
                "reason": f"{sym_data[0]}持续拖累({sym_data[1]['pnl']:+.2f}U)，降低开仓权重"
            })
    
    # 某个方向持续亏 -> 降低进攻欲望
    if long_wr < 25 and len(long_exits) >= 8:  # 胜率<25%且至少8笔
        actions.append({
            "type": "reduce_direction",
            "direction": "LONG",
            "severity": "medium",
            "reason": f"做多胜率仅{long_wr:.1f}%({len(long_exits)}笔)，降低进攻欲望"
        })
    if short_wr < 25 and len(short_exits) >= 8:  # 胜率<25%且至少8笔
        actions.append({
            "type": "reduce_direction",
            "direction": "SHORT",
            "severity": "medium",
            "reason": f"做空胜率仅{short_wr:.1f}%({len(short_exits)}笔)，降低进攻欲望"
        })
    
    # 某类因子经常逆风 -> 下一轮同类信号降权
    if loss_tags.get("funding_headwind", 0) > 5:  # 至少5次
        actions.append({
            "type": "reduce_factor_weight",
            "factor": "funding",
            "severity": "medium",
            "reason": f"资金流逆风{loss_tags['funding_headwind']}次，下一轮同类信号降权"
        })
    if loss_tags.get("smart_money_headwind", 0) > 5:  # 至少5次
        actions.append({
            "type": "reduce_factor_weight",
            "factor": "smart_money",
            "severity": "medium",
            "reason": f"聪明钱逆风{loss_tags['smart_money_headwind']}次，下一轮同类信号降权"
        })
    
    # 追高回撤偏多 -> 反追高过滤
    if loss_tags.get("chase_high", 0) > 5:  # 至少5次
        actions.append({
            "type": "anti_chase",
            "severity": "high",
            "reason": f"追高回撤{loss_tags['chase_high']}次，加强反追高过滤"
        })
    
    # 假突破偏多 -> 假突破过滤
    if loss_tags.get("false_breakout", 0) > 5:  # 至少5次
        actions.append({
            "type": "false_breakout_filter",
            "severity": "high",
            "reason": f"假突破{loss_tags['false_breakout']}次，加强假突破过滤"
        })

    review["actions"] = actions
    review["status"] = "reviewed"

    # 保存复盘结果
    reviews.append(review)
    _save(REVIEW_FILE, reviews)

    return review


def get_review_summary() -> str:
    """获取复盘摘要"""
    reviews = _load(REVIEW_FILE)
    if not reviews:
        return "暂无复盘数据"

    r = reviews[-1]
    lines = [
        f"📊 <b>复盘报告</b> | {r.get('timestamp', '')[:16]}",
        f"窗口: {r.get('window')}笔 | 胜率: {r.get('win_rate')}%",
        f"总盈亏: {r.get('total_pnl'):+.2f}U",
        "",
        f"📈 做多: {r.get('long', {}).get('count')}笔 | 胜率{r.get('long', {}).get('win_rate')}% | {r.get('long', {}).get('pnl'):+.2f}U",
        f"📉 做空: {r.get('short', {}).get('count')}笔 | 胜率{r.get('short', {}).get('win_rate')}% | {r.get('short', {}).get('pnl'):+.2f}U",
    ]

    # 拖累最大的币
    worst = r.get("worst_symbols", [])
    if worst:
        lines.append("")
        lines.append("❌ 拖累最大的币:")
        for w in worst:
            lines.append(f"  {w['symbol']}: {w['pnl']:+.2f}U ({w['wins']}胜{w['losses']}负)")

    # 最常见的亏损形态
    patterns = r.get("loss_patterns", [])
    if patterns:
        lines.append("")
        lines.append("🏷️ 常见亏损形态:")
        for tag, count in patterns[:3]:
            lines.append(f"  {tag}: {count}次")

    # 优化建议
    actions = r.get("actions", [])
    if actions:
        lines.append("")
        lines.append("💡 优化建议:")
        for a in actions[:3]:
            lines.append(f"  • {a.get('reason', '')}")

    return "\n".join(lines)
