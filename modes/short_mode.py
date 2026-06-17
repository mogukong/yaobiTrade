"""
做空模式评分逻辑 v4.0
按伪造成本分层 — 庄家越难伪造的信号权重越高

设计原则:
- 第一层(60分): OI资金流/Taker卖量/多头拥挤 — 真金白银，伪造成本极高
- 第二层(20分): 量价模式/价格弱势 — 中等伪造成本
- 第三层(20分): EMA/MACD/RSI/布林/费率 — 低成本，主要否决功能
- 总分100分制，不再使用乘数膨胀
"""

# 做空模式 — 仅用于分类和止损差异化
SHORT_PATTERNS = {
    "surge_top":   {"stop_loss": 0.04, "desc": "暴涨见顶"},
    "new_shorts":  {"stop_loss": 0.04, "desc": "新空开仓"},
    "trend_weak":  {"stop_loss": 0.05, "desc": "趋势转弱"},
    "panic_sell":  {"stop_loss": 0.06, "desc": "恐慌抛售"},
}


def calc_short_score_v2(symbol: str, klines: dict, funding: dict, oi_data: dict,
                        ls_ratio: dict, taker: dict, ema_data: dict = None) -> tuple:
    """
    计算做空评分 v4.0 — 按伪造成本分层
    核心信号(伪造成本高): OI资金流 + Taker卖量 + 多头拥挤 = 60分
    辅助信号(伪造成本中): 量价模式 + 价格弱势/见顶 = 20分
    技术过滤(伪造成本低): EMA/MACD/RSI/布林/费率 = 最多20分，主要用于否决
    返回: (score, details, reasons, pattern, stop_loss_pct)
    """
    score = 0
    details = {}
    reasons = []
    pattern = "none"

    # ============================================================
    # 第一层: 核心信号 — 伪造成本高 (60分)
    # ============================================================

    # === 1. OI资金流 + 背离 (25分) — 最核心指标 ===
    oi_change = oi_data.get("oi_change_24h", 0) if oi_data else 0
    oi_change_4h = oi_data.get("oi_change_4h", 0) if oi_data else 0
    price_change_24h = klines.get("price_change_24h", 0)
    price_change_4h = klines.get("price_change_4h", 0)

    oi_score = 0
    # 价格跌 + OI升 = 新空头开仓（最强做空信号）
    if price_change_24h < 0 and oi_change > 10:
        oi_score = 25
        reasons.append(f"价跌OI+{oi_change:.0f}% 新空开仓🔥")
        pattern = "new_shorts"
    elif price_change_24h < 0 and oi_change > 5:
        oi_score = 18
        reasons.append(f"价跌OI+{oi_change:.0f}% 空头进场")
        pattern = "new_shorts"
    elif price_change_24h < 0 and oi_change > 0:
        oi_score = 12
        reasons.append(f"价跌OI+{oi_change:.0f}%")
        pattern = "trend_weak"
    # 价格暴涨 + OI暴增 = 见顶信号（过热）
    # 但需要排除强趋势: 如果EMA多头排列 + 连续上涨，视为趋势延续而非见顶
    # 门槛>30%(原50%): price_change_24h修正为真24h后,原50%对真24h偏严(全市场仅1个够得着),下调还原灵敏度
    elif price_change_24h > 30 and oi_change > 30:
        # 检查趋势强度
        is_strong_trend = False
        if ema_data:
            ema20 = ema_data.get("ema20", 0)
            ema50 = ema_data.get("ema50", 0)
            current_price = klines.get("close", 0)
            # 多头排列: 价格 > EMA20 > EMA50 且价格远离EMA20
            if ema20 > 0 and ema50 > 0 and current_price > ema20 > ema50:
                distance_from_ema20 = (current_price - ema20) / ema20
                if distance_from_ema20 > 0.10:  # 价格高出EMA20超过10% = 强趋势
                    is_strong_trend = True

        if is_strong_trend:
            # 强趋势延续，不给做空分，但记录观察
            oi_score = 0
            reasons.append(f"⚠️暴涨{price_change_24h:.0f}%但强趋势(EMA多排)")
        else:
            # 确实见顶
            oi_score = 22
            reasons.append(f"暴涨{price_change_24h:.0f}%+OI+{oi_change:.0f}% 见顶🔥")
            pattern = "surge_top"
    elif price_change_24h > 15 and oi_change > 20:
        # 同样检查趋势
        is_strong_trend = False
        if ema_data:
            ema20 = ema_data.get("ema20", 0)
            ema50 = ema_data.get("ema50", 0)
            current_price = klines.get("close", 0)
            if ema20 > 0 and ema50 > 0 and current_price > ema20 > ema50:
                distance_from_ema20 = (current_price - ema20) / ema20
                if distance_from_ema20 > 0.08:  # 8%以上距离
                    is_strong_trend = True

        if is_strong_trend:
            oi_score = 0
            reasons.append(f"⚠️涨{price_change_24h:.0f}%但趋势未破")
        else:
            oi_score = 16
            reasons.append(f"涨{price_change_24h:.0f}%+OI+{oi_change:.0f}% 可能见顶")
            pattern = "surge_top"
    # 价格跌 + OI跌 = 多头平仓
    elif price_change_24h < 0 and oi_change < -5:
        oi_score = 8
        reasons.append("价跌OI跌=多头平仓")
        pattern = "panic_sell"
    # OI暴增但价格平 = 筹码堆积
    elif oi_change > 30:
        oi_score = 10
        reasons.append(f"OI暴增{oi_change:.0f}% 筹码堆积")
    elif oi_change > 15:
        oi_score = 6
    else:
        oi_score = 0

    # OI 持续性验证: 检查6h方向一致性
    oi_trend_6h = oi_data.get("oi_trend_6h", "mixed")
    oi_consistency = oi_data.get("oi_consistency", 0.5)
    if oi_change > 0 and oi_trend_6h == "rising":
        oi_score += 5
        reasons.append(f"OI持续增加(6h一致{oi_consistency:.0%})")
    elif oi_change > 0 and oi_trend_6h == "rising_weak":
        oi_score += 3
        reasons.append(f"OI增加偏持续(4/6h)")
    elif oi_change > 5 and oi_trend_6h in ("mixed", "falling_weak", "falling"):
        oi_score -= 3
        reasons.append("OI持续性弱(可能脉冲)")
    elif oi_change > 5 and oi_change_4h > 5:
        oi_score += 3  # fallback: 4h确认
        reasons.append(f"OI持续增加(4h+{oi_change_4h:.0f}%)")

    score += min(oi_score, 25)
    details["oi_change_24h"] = oi_change
    details["oi_change_4h"] = oi_change_4h

    # === 2. Taker Sell Volume 趋势 (20分) ===
    volume_ratio = taker.get("volume_ratio", 1)
    taker_buy_ratio = taker.get("buy_ratio", 0.5)
    taker_sell_ratio = 1 - taker_buy_ratio  # 主动卖出占比

    taker_score = 0
    # 量比: 真实成交放大
    if volume_ratio > 5:
        taker_score += 10
        reasons.append(f"量比{volume_ratio:.1f}x 极度恐慌")
    elif volume_ratio > 3:
        taker_score += 8
        reasons.append(f"量比{volume_ratio:.1f}x 恐慌放量")
    elif volume_ratio > 2:
        taker_score += 6
        reasons.append(f"量比{volume_ratio:.1f}x 显著放量")
    elif volume_ratio > 1.5:
        taker_score += 3
    elif volume_ratio < 0.5:
        taker_score -= 3
        reasons.append("极度缩量")

    # Taker sell ratio: 主动卖出占比（>0.55=卖方主导）
    if taker_sell_ratio > 0.6:
        taker_score += 10
        reasons.append(f"主动卖出{taker_sell_ratio*100:.0f}% 强力卖压")
    elif taker_sell_ratio > 0.55:
        taker_score += 7
        reasons.append(f"卖方主导{taker_sell_ratio*100:.0f}%")
    elif taker_sell_ratio > 0.5:
        taker_score += 3
    elif taker_sell_ratio < 0.4:
        taker_score -= 5
        reasons.append(f"买方强势{taker_buy_ratio*100:.0f}% 不宜做空")
    elif taker_sell_ratio < 0.45:
        taker_score -= 2

    score += max(0, min(taker_score, 20))
    details["volume_ratio"] = volume_ratio
    details["taker_buy_ratio"] = taker_buy_ratio
    details["taker_sell_ratio"] = taker_sell_ratio

    # === 3. 多头拥挤 (15分) — 筹码结构指标 ===
    long_ratio = ls_ratio.get("long_ratio", 50)
    if long_ratio > 70:
        score += 15
        reasons.append(f"多头{long_ratio:.0f}% 极度拥挤 → 踩踏潜力")
    elif long_ratio > 65:
        score += 12
        reasons.append(f"多头{long_ratio:.0f}% 拥挤")
    elif long_ratio > 60:
        score += 8
        reasons.append(f"多头{long_ratio:.0f}% 偏多")
    elif long_ratio > 55:
        score += 4
    elif long_ratio < 40:
        score -= 5
        reasons.append(f"多头{long_ratio:.0f}% 空头拥挤⚠️")
    elif long_ratio < 45:
        score -= 2
    details["long_ratio"] = long_ratio

    # ============================================================
    # 第二层: 辅助信号 — 伪造成本中等 (20分)
    # ============================================================

    # === 4. 量价配合模式 (10分) ===
    vol_pattern = klines.get("vol_pattern", "normal")
    if vol_pattern == "vol_divergence_top":
        score += 10
        reasons.append("量价顶背离 做空信号🔥")
    elif vol_pattern == "vol_panic":
        score += 8
        reasons.append("恐慌放量")
    elif vol_pattern == "vol_breakout" and price_change_24h > 30:
        score += 5
        reasons.append("暴涨后放量 可能见顶")
    elif vol_pattern == "vol_shrink_pullback":
        score -= 4
        reasons.append("缩量回调=健康调整⚠️")
    elif vol_pattern == "vol_expansion" and price_change_24h > 0:
        score -= 3
        reasons.append("放量上涨⚠️")
    elif vol_pattern == "vol_divergence_bottom":
        score -= 6
        reasons.append("量价底背离⚠️")
    details["vol_pattern"] = vol_pattern

    # === 5. 价格弱势/见顶确认 (10分) ===
    price_score = 0
    if price_change_24h < -10:
        price_score = 10
        reasons.append(f"24h跌{price_change_24h:.1f}% 弱势")
    elif price_change_24h < -5:
        price_score = 7
    elif price_change_24h < -2:
        price_score = 4
    elif price_change_24h < 0:
        price_score = 2
    # 暴涨需要确认信号才给分（避免和做多冲突）
    elif price_change_24h > 50:
        macd_cross = klines.get("macd_cross", "none")
        if macd_cross == "death_cross" or price_change_4h < -5:
            price_score = 8
            reasons.append(f"暴涨{price_change_24h:.0f}%+见顶确认")
        else:
            price_score = 2  # 无确认，只给基础分
    elif price_change_24h > 20:
        price_score = 3  # 涨幅大但需确认
    score += min(price_score, 10)
    details["price_change_24h"] = price_change_24h
    details["price_change_4h"] = price_change_4h

    # ============================================================
    # 第三层: 技术过滤 — 伪造成本低 (最多+20分，主要否决功能)
    # ============================================================

    ema_trend = klines.get("ema_trend", "neutral")
    macd_cross = klines.get("macd_cross", "none")
    rsi = klines.get("rsi", 50)
    bb_pct_b = klines.get("bb_pct_b", 0.5)
    funding_rate = funding.get("rate", 0) if funding else 0
    ob_imbalance = klines.get("ob_imbalance", 1.0)

    tech_score = 0

    # EMA趋势 (确认+5 / 否决-8)
    if ema_trend == "bearish":
        tech_score += 5
        reasons.append("EMA空头排列")
    elif ema_trend == "weakening":
        tech_score += 2
    elif ema_trend == "bullish":
        tech_score -= 8
        reasons.append("EMA多头排列⚠️ 逆势")
    elif ema_trend == "recovering":
        tech_score -= 3

    # MACD (确认+5 / 否决-8)
    if macd_cross == "death_cross":
        tech_score += 5
        reasons.append("MACD死叉")
    elif macd_cross == "golden_cross":
        tech_score -= 8
        reasons.append("MACD金叉⚠️")

    # RSI (确认+3 / 否决-10)
    if rsi > 80:
        tech_score += 3
        reasons.append(f"RSI{rsi:.0f} 极度超买")
    elif rsi > 70:
        tech_score += 2
    elif rsi < 25:
        tech_score -= 10
        reasons.append(f"RSI{rsi:.0f} 极度超卖⚠️")
    elif rsi < 35:
        tech_score -= 5
        reasons.append(f"RSI{rsi:.0f} 超卖")

    # 布林带 (确认+3 / 否决-5)
    if bb_pct_b > 0.95:
        tech_score += 3
        reasons.append("布林上轨超买")
    elif bb_pct_b < 0.1:
        tech_score -= 5
        reasons.append("布林下轨超卖⚠️")

    # 资金费率 (确认+4 / 否决-4) — 高费率有利做空(收费率)
    if funding_rate > 0.003:
        tech_score += 4
        reasons.append(f"高费率{funding_rate*100:.2f}% 有利做空")
    elif funding_rate > 0.001:
        tech_score += 2
    elif funding_rate < -0.001:
        tech_score -= 4
        reasons.append("负费率⚠️ 空头拥挤")

    # 订单簿 (确认+4 / 否决-4)
    if ob_imbalance < 0.5:
        tech_score += 4
        reasons.append(f"卖盘强势 OB比{ob_imbalance:.1f}")
    elif ob_imbalance < 0.67:
        tech_score += 2
    elif ob_imbalance > 2.0:
        tech_score -= 4
        reasons.append(f"买盘支撑强 OB比{ob_imbalance:.1f}")
    elif ob_imbalance > 1.5:
        tech_score -= 2

    # 技术分正面贡献封顶20分，负面不封顶（否决功能）
    score += min(tech_score, 20)
    details["ema_trend"] = ema_trend
    details["macd_cross"] = macd_cross
    details["rsi"] = rsi
    details["bb_pct_b"] = bb_pct_b
    details["funding_rate"] = funding_rate
    details["ob_imbalance"] = ob_imbalance
    details["tech_score"] = tech_score

    # ============================================================
    # 止损 & 组合否决
    # ============================================================

    # 止损由模式决定
    if pattern in SHORT_PATTERNS:
        stop_loss_pct = SHORT_PATTERNS[pattern]["stop_loss"]
    else:
        stop_loss_pct = 0.04  # 默认4%

    # 组合否决: 多个看多信号同时出现 → 额外惩罚
    if macd_cross == "golden_cross" and vol_pattern == "vol_divergence_bottom":
        score -= 10
        reasons.append("MACD金叉+底背离 双重看多⚠️")

    if bb_pct_b < 0.1 and ema_trend == "bullish":
        score -= 8
        reasons.append("布林超卖+EMA多头 强势反弹⚠️")

    # 空头极度拥挤 → 不宜做空
    if long_ratio < 35:
        score -= 10
        reasons.append(f"多头仅{long_ratio:.0f}% 空头过度拥挤")

    details["pattern"] = pattern
    return min(max(0, score), 100), details, reasons, pattern, stop_loss_pct


def get_entry_reasons_v2(details: dict) -> list:
    """获取入场理由 v4.0"""
    reasons = []

    # 模式
    pattern = details.get("pattern", "none")
    pattern_desc = {
        "surge_top": "暴涨见顶(强)",
        "new_shorts": "新空开仓(最强)",
        "trend_weak": "趋势转弱(中等)",
        "panic_sell": "恐慌抛售(弱)",
    }
    if pattern in pattern_desc:
        reasons.append(f"模式: {pattern_desc[pattern]}")

    if details.get("price_change_24h", 0) < -5:
        reasons.append("弱势下跌")
    elif details.get("price_change_24h", 0) > 20:
        reasons.append("暴涨后")
    if details.get("oi_change_24h", 0) > 10:
        reasons.append(f"OI增{details['oi_change_24h']:.0f}%")
    if details.get("funding_rate", 0) > 0.001:
        reasons.append("高费率")
    if details.get("long_ratio", 50) > 60:
        reasons.append("多头拥挤")
    if details.get("volume_ratio", 1) > 2:
        reasons.append("放量")

    ema_trend = details.get("ema_trend", "neutral")
    if ema_trend == "bearish":
        reasons.append("EMA空头排列")
    elif ema_trend == "weakening":
        reasons.append("EMA死叉形成中")

    macd_cross = details.get("macd_cross", "none")
    if macd_cross == "death_cross":
        reasons.append("MACD死叉")

    bb_pct_b = details.get("bb_pct_b", 0.5)
    if bb_pct_b > 0.85:
        reasons.append("布林上轨超买")

    vol_pattern = details.get("vol_pattern", "normal")
    if vol_pattern == "vol_divergence_top":
        reasons.append("量价顶背离")
    elif vol_pattern == "vol_panic":
        reasons.append("恐慌放量")

    return reasons