"""
第四层: 反哺开仓 - 记忆影响下一次开仓
不会因为一两笔亏损就乱改，必须有足够样本、冷却时间、明确模式
"""
import json, os, tempfile, copy
from datetime import datetime, timedelta

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FEEDBACK_FILE = os.path.join(BASE_DIR, "feedback_state.json")

MIN_SAMPLES = 8           # 最少样本数(降低，之前12太高导致冷启动太慢)

# 扣分上限
MAX_SYMBOL_PENALTY = -10   # 单币最大扣分(之前-15太重)
MAX_DIRECTION_PENALTY = -6 # 方向最大扣分(之前-10太重，直接杀死了整个方向)
PENALTY_DECAY_HOURS = 12   # 扣分衰减周期(小时)，每周期+1回到0

# 默认扣分/加分规则
DEFAULT_PENALTIES = {
    "symbol_penalty": {},           # 币种扣分 {symbol: {"penalty": -5, "updated": "..."}}
    "direction_penalty": {},        # 方向扣分 {LONG: {"penalty": -3, "updated": "..."}}
    "tag_penalty": {},              # 亏损类型扣分
    "factor_penalty": {},           # 因子扣分
    "coverage_threshold": 60,       # 数据覆盖最低分
    "defensive_mode": False,        # 防守模式
    "defensive_until": None,
    "score_adjustments": {},        # 自定义分数调整
    "entry_buffer_pct": 0,          # 入场缓冲百分比
    "chase_filter_enabled": False,  # 追高过滤开关
    "false_breakout_filter": False, # 假突破过滤开关
    "weak_direction_exit_hours": 0, # 弱方向提前离场时间
}


# feedback_state.json 内容缓存(按mtime失效)，避免 adjust_score 每个symbol重复读盘
# 返回deepcopy保持"每次_load独立dict"语义，调用方可安全mutate后_save
_fb_cache = {"mtime": None, "data": None}


def _load():
    try:
        mtime = os.path.getmtime(FEEDBACK_FILE)
    except OSError:
        return dict(DEFAULT_PENALTIES)
    if _fb_cache["mtime"] != mtime:
        try:
            with open(FEEDBACK_FILE) as f:
                _fb_cache["data"] = json.load(f)
            _fb_cache["mtime"] = mtime
        except Exception:
            return dict(DEFAULT_PENALTIES)
    return copy.deepcopy(_fb_cache["data"])


def _save(data):
    fd, tmp = tempfile.mkstemp(dir=BASE_DIR, suffix='.tmp')
    with os.fdopen(fd, 'w') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, FEEDBACK_FILE)
    _fb_cache["mtime"] = None  # 失效缓存，下次_load重新读取


def _decay_penalties(fb: dict) -> dict:
    """衰减扣分 - 每 PENALTY_DECAY_HOURS 小时，扣分 +1 回到 0"""
    now = datetime.now()
    
    # 衰减币种扣分
    for sym, entry in list(fb.get("symbol_penalty", {}).items()):
        if isinstance(entry, dict):
            penalty = entry.get("penalty", 0)
            updated = entry.get("updated", "")
            if updated:
                try:
                    last = datetime.fromisoformat(updated)
                    hours_elapsed = (now - last).total_seconds() / 3600
                    decay_steps = int(hours_elapsed / PENALTY_DECAY_HOURS)
                    if decay_steps > 0 and penalty < 0:
                        new_penalty = min(0, penalty + decay_steps)
                        if new_penalty != penalty:
                            entry["penalty"] = new_penalty
                            entry["updated"] = now.isoformat()
                            if new_penalty == 0:
                                del fb["symbol_penalty"][sym]
                except (ValueError, TypeError):
                    pass
        else:
            # 旧格式兼容: 直接是数字，转成新格式
            if entry < 0:
                fb["symbol_penalty"][sym] = {"penalty": entry, "updated": now.isoformat()}
            else:
                del fb["symbol_penalty"][sym]

    # 衰减方向扣分
    for direction, entry in list(fb.get("direction_penalty", {}).items()):
        if isinstance(entry, dict):
            penalty = entry.get("penalty", 0)
            updated = entry.get("updated", "")
            if updated:
                try:
                    last = datetime.fromisoformat(updated)
                    hours_elapsed = (now - last).total_seconds() / 3600
                    decay_steps = int(hours_elapsed / PENALTY_DECAY_HOURS)
                    if decay_steps > 0 and penalty < 0:
                        new_penalty = min(0, penalty + decay_steps)
                        if new_penalty != penalty:
                            entry["penalty"] = new_penalty
                            entry["updated"] = now.isoformat()
                            if new_penalty == 0:
                                del fb["direction_penalty"][direction]
                except (ValueError, TypeError):
                    pass
        else:
            # 旧格式兼容
            if entry < 0:
                fb["direction_penalty"][direction] = {"penalty": entry, "updated": now.isoformat()}
            else:
                del fb["direction_penalty"][direction]

    return fb


def apply_review_feedback(review: dict) -> dict:
    """根据复盘结果调整反馈参数"""
    if not review or review.get("status") != "reviewed":
        return _load()

    fb = _load()
    fb = _decay_penalties(fb)
    actions = review.get("actions", [])
    now = datetime.now().isoformat()

    for action in actions:
        atype = action.get("type")
        severity = action.get("severity", "medium")
        penalty = -3 if severity == "high" else -2  # 降低扣分力度(之前-5/-3)

        # 币种扣分 -> 降低开仓权重
        if atype == "penalize_symbol":
            sym = action.get("symbol", "")
            if sym:
                entry = fb["symbol_penalty"].get(sym, {"penalty": 0, "updated": now})
                if isinstance(entry, (int, float)):
                    entry = {"penalty": entry, "updated": now}
                current = entry.get("penalty", 0)
                new_penalty = max(current + penalty, MAX_SYMBOL_PENALTY)
                fb["symbol_penalty"][sym] = {"penalty": new_penalty, "updated": now}

        # 方向扣分 -> 降低进攻欲望
        elif atype == "reduce_direction":
            direction = action.get("direction", "")
            if direction:
                entry = fb["direction_penalty"].get(direction, {"penalty": 0, "updated": now})
                if isinstance(entry, (int, float)):
                    entry = {"penalty": entry, "updated": now}
                current = entry.get("penalty", 0)
                new_penalty = max(current + penalty, MAX_DIRECTION_PENALTY)
                fb["direction_penalty"][direction] = {"penalty": new_penalty, "updated": now}

        # 提高数据覆盖门槛
        elif atype == "raise_coverage":
            fb["coverage_threshold"] = min(fb.get("coverage_threshold", 60) + 5, 80)

        # 追价过滤和入场缓冲要更严
        elif atype == "tighten_entry":
            fb["score_adjustments"]["quick_loss_penalty"] = max(penalty, -2)  # 限制到-2
            fb["entry_buffer_pct"] = min(fb.get("entry_buffer_pct", 0) + 0.3, 2.0)

        # 弱方向更早减仓
        elif atype == "early_exit_weak":
            fb["weak_direction_exit_hours"] = max(fb.get("weak_direction_exit_hours", 0) - 4, 4)

        # 反追高过滤
        elif atype == "anti_chase":
            fb["score_adjustments"]["chase_penalty"] = max(penalty, -2)
            fb["chase_filter_enabled"] = True

        # 假突破过滤
        elif atype == "false_breakout_filter":
            fb["score_adjustments"]["false_breakout_penalty"] = max(penalty, -2)
            fb["false_breakout_filter"] = True

        # 因子降权
        elif atype == "reduce_factor_weight":
            factor = action.get("factor", "")
            if factor:
                current = fb.get("factor_penalty", {}).get(factor, 0)
                fb.setdefault("factor_penalty", {})[factor] = max(current + penalty, -6)

    # 连续亏损防守(更严格的触发条件)
    if review.get("win_rate", 50) < 20 and review.get("window", 0) >= MIN_SAMPLES:
        fb["defensive_mode"] = True
        fb["defensive_until"] = (datetime.now() + timedelta(hours=4)).isoformat()  # 4小时后自动解除

    _save(fb)
    return fb


def adjust_score(symbol: str, direction: str, base_score: float, 
                 factors: dict = None) -> float:
    """根据记忆反馈调整评分"""
    fb = _load()
    fb = _decay_penalties(fb)
    score = base_score

    # 币种扣分
    sym_entry = fb.get("symbol_penalty", {}).get(symbol, {})
    if isinstance(sym_entry, dict):
        score += sym_entry.get("penalty", 0)
    elif isinstance(sym_entry, (int, float)):
        score += sym_entry

    # 方向扣分
    dir_entry = fb.get("direction_penalty", {}).get(direction, {})
    if isinstance(dir_entry, dict):
        score += dir_entry.get("penalty", 0)
    elif isinstance(dir_entry, (int, float)):
        score += dir_entry

    # 因子扣分
    factors = factors or {}
    for factor, penalty in fb.get("factor_penalty", {}).items():
        if factors.get(f"{factor}_score", 0) > 0:
            score += penalty

    # 通用扣分
    for key, val in fb.get("score_adjustments", {}).items():
        score += val

    # 防守模式额外扣分(限时)
    if fb.get("defensive_mode"):
        until_str = fb.get('defensive_until', '')
        if until_str:
            try:
                until = datetime.fromisoformat(until_str)
                if datetime.now() < until:
                    score -= 3  # 降低防守扣分(之前-5)
                else:
                    fb['defensive_mode'] = False
                    fb['defensive_until'] = None
                    _save(fb)
            except Exception:
                fb['defensive_mode'] = False
                _save(fb)
        else:
            fb['defensive_mode'] = False
            _save(fb)

    return max(score, 0)


def get_entry_filters() -> dict:
    """获取入场过滤器配置"""
    fb = _load()
    return {
        "entry_buffer_pct": fb.get("entry_buffer_pct", 0),
        "chase_filter_enabled": fb.get("chase_filter_enabled", False),
        "false_breakout_filter": fb.get("false_breakout_filter", False),
        "coverage_threshold": fb.get("coverage_threshold", 60),
        "weak_direction_exit_hours": fb.get("weak_direction_exit_hours", 0),
    }


def get_feedback_summary() -> str:
    """获取反馈摘要"""
    fb = _load()
    fb = _decay_penalties(fb)
    lines = ["🧠 <b>记忆反馈状态</b>"]

    if fb.get("symbol_penalty"):
        lines.append("📉 币种扣分:")
        for sym, entry in fb["symbol_penalty"].items():
            if isinstance(entry, dict):
                pen = entry.get("penalty", 0)
            else:
                pen = entry
            if pen < 0:
                lines.append(f"  {sym}: {pen:+d}分")

    if fb.get("direction_penalty"):
        lines.append("📊 方向扣分:")
        for d, entry in fb["direction_penalty"].items():
            if isinstance(entry, dict):
                pen = entry.get("penalty", 0)
            else:
                pen = entry
            if pen < 0:
                lines.append(f"  {d}: {pen:+d}分")

    if fb.get("factor_penalty"):
        lines.append("🔬 因子扣分:")
        for f, pen in fb["factor_penalty"].items():
            if pen < 0:
                lines.append(f"  {f}: {pen:+d}分")

    if fb.get("defensive_mode"):
        lines.append("⚠️ 防守模式已激活")

    if fb.get("chase_filter_enabled"):
        lines.append("🚫 追高过滤已开启")

    if fb.get("false_breakout_filter"):
        lines.append("🚫 假突破过滤已开启")

    lines.append(f"📏 覆盖门槛: {fb.get('coverage_threshold', 60)}")
    lines.append(f"📏 入场缓冲: {fb.get('entry_buffer_pct', 0):.1f}%")
    lines.append(f"🔄 扣分衰减: 每{PENALTY_DECAY_HOURS}h +1回到0")

    return "\n".join(lines)


def reset_all():
    """重置所有L4记忆"""
    _save(dict(DEFAULT_PENALTIES))
    return "已重置所有L4记忆"
