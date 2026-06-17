"""
第三层: 滚动复盘引擎
36笔窗口 / 12笔最小样本 / 360分钟冷却
分析胜率、盈亏、最差币种/标签，生成动作建议
"""
import json, os, tempfile
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
EXIT_FILE = os.path.join(BASE_DIR, "exit_memory.json")
REVIEW_FILE = os.path.join(BASE_DIR, "review_history.json")

# 复盘参数
REVIEW_WINDOW = 36       # 滚动窗口大小
MIN_SAMPLES = 8          # 最小样本数(降低，12太高冷启动慢)
COOLDOWN_MINUTES = 120   # 冷却时间(分钟) - 降低到2小时(之前6小时太长)


def _load_exits():
    try:
        with open(EXIT_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _load_reviews():
    try:
        with open(REVIEW_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _save_review(review):
    reviews = _load_reviews()
    reviews.append(review)
    # 只保留最近20次复盘
    reviews = reviews[-20:]
    fd, tmp = tempfile.mkstemp(dir=BASE_DIR, suffix='.tmp')
    with os.fdopen(fd, 'w') as f:
        json.dump(reviews, f, indent=2, ensure_ascii=False)
    os.replace(tmp, REVIEW_FILE)


def run_review() -> dict:
    """执行滚动复盘"""
    exits = _load_exits()
    if len(exits) < MIN_SAMPLES:
        return {"status": "insufficient_data", "count": len(exits), "min_required": MIN_SAMPLES}

    # 检查冷却
    reviews = _load_reviews()
    if reviews:
        last_review_time = reviews[-1].get("timestamp", "")
        if last_review_time:
            try:
                last_dt = datetime.fromisoformat(last_review_time)
                elapsed = (datetime.now() - last_dt).total_seconds() / 60
                if elapsed < COOLDOWN_MINUTES:
                    return {"status": "cooldown", "elapsed_min": round(elapsed), "cooldown_min": COOLDOWN_MINUTES}
            except (ValueError, TypeError):
                pass

    # 取最近N笔
    window = exits[-REVIEW_WINDOW:]
    now = datetime.now().isoformat()

    # 基础统计
    total = len(window)
    wins = [t for t in window if (t.get("pnl_pct") or 0) > 0]
    losses = [t for t in window if (t.get("pnl_pct") or 0) < 0]
    breakeven = [t for t in window if (t.get("pnl_pct") or 0) == 0]

    win_rate = len(wins) / total * 100 if total > 0 else 0
    total_pnl = sum(t.get("pnl_usd", 0) for t in window)
    avg_pnl = total_pnl / total if total > 0 else 0
    avg_win = sum(t.get("pnl_usd", 0) for t in wins) / len(wins) if wins else 0
    avg_loss = sum(t.get("pnl_usd", 0) for t in losses) / len(losses) if losses else 0

    # 按方向统计
    longs = [t for t in window if t.get("direction") == "LONG"]
    shorts = [t for t in window if t.get("direction") == "SHORT"]
    long_wr = len([t for t in longs if (t.get("pnl_pct") or 0) > 0]) / len(longs) * 100 if longs else 0
    short_wr = len([t for t in shorts if (t.get("pnl_pct") or 0) > 0]) / len(shorts) * 100 if shorts else 0
    long_pnl = sum(t.get("pnl_usd", 0) for t in longs)
    short_pnl = sum(t.get("pnl_usd", 0) for t in shorts)

    # 按币种统计
    symbol_stats = {}
    for t in window:
        sym = t.get("symbol", "?")
        if sym not in symbol_stats:
            symbol_stats[sym] = {"count": 0, "wins": 0, "pnl": 0}
        symbol_stats[sym]["count"] += 1
        symbol_stats[sym]["pnl"] += t.get("pnl_usd", 0)
        if (t.get("pnl_pct") or 0) > 0:
            symbol_stats[sym]["wins"] += 1

    # 最差币种
    worst_symbols = sorted(symbol_stats.items(), key=lambda x: x[1]["pnl"])[:5]

    # 按标签统计
    tag_stats = {}
    for t in window:
        tags = t.get("loss_tags", [])
        for tag in tags:
            if tag not in tag_stats:
                tag_stats[tag] = {"count": 0, "losses": 0}
            tag_stats[tag]["count"] += 1
            if (t.get("pnl_pct") or 0) < 0:
                tag_stats[tag]["losses"] += 1

    # 高频亏损标签
    loss_tags = {k: v for k, v in tag_stats.items() if v["losses"] >= 3}
    loss_tags_sorted = sorted(loss_tags.items(), key=lambda x: x[1]["losses"], reverse=True)

    # 生成动作建议
    actions = []

    # 1. 币种扣分: 连续亏损2次以上的币种
    for sym, stats in symbol_stats.items():
        if stats["count"] >= 3 and stats["wins"] == 0:  # 至少3连亏才扣分(之前2太敏感)
            actions.append({
                "type": "penalize_symbol",
                "symbol": sym,
                "reason": f"{sym} {stats['count']}连亏, 累计{stats['pnl']:+.1f}U",
                "severity": "high" if stats["count"] >= 3 else "medium"
            })

    # 2. 方向降权: 某方向胜率过低
    if len(longs) >= 8 and long_wr < 25:  # 至少8笔且胜率<25%(之前6/30太敏感)
        actions.append({
            "type": "reduce_direction",
            "direction": "LONG",
            "reason": f"做多胜率{long_wr:.0f}%过低({len(longs)}笔样本)",
            "severity": "high"
        })
    if len(shorts) >= 8 and short_wr < 25:  # 至少8笔且胜率<25%
        actions.append({
            "type": "reduce_direction",
            "direction": "SHORT",
            "reason": f"做空胜率{short_wr:.0f}%过低({len(shorts)}笔样本)",
            "severity": "high"
        })

    # 3. 高频亏损标签 → 针对性过滤
    for tag, stats in loss_tags_sorted[:3]:
        if tag == "quick_loss" and stats["losses"] >= 6:  # 至少6次(之前4太敏感)
            actions.append({
                "type": "tighten_entry",
                "reason": f"快速亏损{stats['losses']}次, 需收紧入场",
                "severity": "medium"
            })
        elif tag == "chase_high" and stats["losses"] >= 5:  # 至少5次
            actions.append({
                "type": "anti_chase",
                "reason": f"追高{stats['losses']}次, 启用反追高过滤",
                "severity": "medium"
            })
        elif tag == "false_breakout" and stats["losses"] >= 5:  # 至少5次
            actions.append({
                "type": "false_breakout_filter",
                "reason": f"假突破{stats['losses']}次, 启用假突破过滤",
                "severity": "medium"
            })
        elif tag == "funding_headwind" and stats["losses"] >= 5:  # 至少5次
            actions.append({
                "type": "reduce_factor_weight",
                "factor": "funding",
                "reason": f"资金费逆风{stats['losses']}次",
                "severity": "medium"
            })

    # 4. 整体胜率过低 → 防守模式
    if win_rate < 20 and total >= MIN_SAMPLES:  # 胜率<20%才防守(之前30太激进)
        actions.append({
            "type": "defensive_mode",
            "reason": f"整体胜率{win_rate:.0f}%过低({total}笔), 启用防守模式",
            "severity": "high"
        })

    # 构建复盘结果
    review = {
        "status": "reviewed",
        "timestamp": now,
        "window": total,
        "win_rate": round(win_rate, 1),
        "total_pnl": round(total_pnl, 2),
        "avg_pnl": round(avg_pnl, 2),
        "avg_win": round(avg_win, 2),
        "avg_loss": round(avg_loss, 2),
        "long": {"count": len(longs), "win_rate": round(long_wr, 1), "pnl": round(long_pnl, 2)},
        "short": {"count": len(shorts), "win_rate": round(short_wr, 1), "pnl": round(short_pnl, 2)},
        "worst_symbols": [{"symbol": s, **st} for s, st in worst_symbols],
        "loss_tags": {k: v for k, v in loss_tags_sorted},
        "actions": actions,
    }

    _save_review(review)
    return review


def get_review_summary() -> str:
    """获取最近一次复盘的TG摘要"""
    reviews = _load_reviews()
    if not reviews:
        return "📊 暂无复盘数据"

    r = reviews[-1]
    lines = [
        f"📊 <b>滚动复盘 ({r.get('window', 0)}笔)</b>",
        f"",
        f"胜率: {r.get('win_rate', 0):.0f}% | 盈亏: {r.get('total_pnl', 0):+.1f}U",
        f"均盈: {r.get('avg_win', 0):+.1f}U | 均亏: {r.get('avg_loss', 0):+.1f}U",
        f"",
        f"做多: {r.get('long', {}).get('count', 0)}笔 胜率{r.get('long', {}).get('win_rate', 0):.0f}% {r.get('long', {}).get('pnl', 0):+.1f}U",
        f"做空: {r.get('short', {}).get('count', 0)}笔 胜率{r.get('short', {}).get('win_rate', 0):.0f}% {r.get('short', {}).get('pnl', 0):+.1f}U",
    ]

    actions = r.get("actions", [])
    if actions:
        lines.append(f"")
        lines.append(f"⚡ 动作建议 ({len(actions)}项):")
        for a in actions[:5]:
            emoji = "🔴" if a.get("severity") == "high" else "🟡"
            lines.append(f"  {emoji} {a.get('reason', '')}")

    return "\n".join(lines)


def get_review_for_feedback() -> dict:
    """获取最近复盘结果供L4使用"""
    reviews = _load_reviews()
    return reviews[-1] if reviews else {}
