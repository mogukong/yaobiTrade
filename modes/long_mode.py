"""
做多模式评分逻辑 v4.0
按伪造成本分层 — 庄家越难伪造的信号权重越高

设计原则:
- 第一层(60分): OI持续性/Taker买量/多空比 — 真金白银，伪造成本极高
- 第二层(20分): 量价模式/价格动量 — 中等伪造成本
- 第三层(20分): EMA/MACD/RSI/布林 — 低成本，主要否决功能
- 总分100分制，不再使用乘数膨胀
"""


# OI/价格四象限模式 — 仅用于分类和止损差异化，不再做评分乘数
LONG_PATTERNS = {
    "new_capital":   {"stop_loss": 0.05, "desc": "新资金进场"},     # OI↑ + 价格↑
    "short_squeeze": {"stop_loss": 0.05, "desc": "空头清算"},       # OI↓ + 价格↑
    "dip_buying":    {"stop_loss": 0.06, "desc": "多头抄底"},       # OI↑ + 价格↓
    "capital_out":   {"stop_loss": 0.07, "desc": "资金撤离上涨"},   # OI↓ + 价格↓(但仍涨)
}


def calc_long_score_v2(symbol: str, klines: dict, funding: dict, oi_data: dict,
                       ls_ratio: dict, taker: dict) -> tuple:
    """
    计算做多评分 v4.0 — 按伪造成本分层
    核心信号(伪造成本高): OI持续性 + Taker buy趋势 + 多空比 = 60分
    辅助信号(伪造成本中): 量价配合 + 价格动量 = 20分
    技术过滤(伪造成本低): EMA/MACD/RSI/布林带 = 最多20分，主要用于否决
    返回: (score, details, reasons, pattern, stop_loss_pct)
    """
    score = 0
    details = {}
    reasons = []
    pattern = "none"

    # ============================================================
    # 第一层: 核心信号 — 伪造成本高 (60分)
    # ============================================================

    # === 1. OI资金流 + 持续性 (30分) — 最核心指标 ===
    oi_change = oi_data.get("oi_change_pct", 0)
    oi_change_4h = oi_data.get("oi_change_4h_pct", 0)
    price_change = klines.get("price_change_24h", 0)
    price_change_4h = klines.get("price_change_4h", 0)

    # OI/价格四象限
    oi_score = 0
    if oi_change > 0 and price_change > 0:
        # 新资金进场 — 最强信号
        if oi_change > 10:
            oi_score = 25
            reasons.append(f"OI+{oi_change:.1f}% 新资金涌入🔥")
        elif oi_change > 5:
            oi_score = 20
            reasons.append(f"OI+{oi_change:.1f}% 新资金进场")
        else:
            oi_score = 14
            reasons.append(f"OI+{oi_change:.1f}% 资金流入")
        pattern = "new_capital"
    elif oi_change < 0 and price_change > 0:
        # 空头清算
        oi_score = 22
        reasons.append(f"OI{oi_change:+.1f}% 空头清算")
        pattern = "short_squeeze"
    elif oi_change > 0 and price_change < 0:
        # 多头抄底
        oi_score = 10
        reasons.append(f"OI+{oi_change:.1f}% 多头抄底")
        pattern = "dip_buying"
    elif oi_change < 0 and price_change < 0:
        pattern = "capital_out"
        oi_score = 2
        reasons.append("资金撤离")
    else:
        pattern = "neutral"
        oi_score = 2

    # OI 持续性验证：检查方向一致性（6h内多少根是增的）
    oi_trend_6h = oi_data.get("oi_trend_6h", "mixed")
    oi_consistency = oi_data.get("oi_consistency", 0.5)
    if oi_change > 0 and oi_trend_6h == "rising":
        oi_score += 5
        reasons.append(f"OI持续流入(6h一致{oi_consistency:.0%})")
    elif oi_change > 0 and oi_trend_6h == "rising_weak":
        oi_score += 3
        reasons.append(f"OI流入偏持续(4/6h)")
    elif oi_change > 0 and oi_trend_6h in ("mixed", "falling_weak", "falling"):
        oi_score -= 3
        reasons.append("OI持续性弱(方向混乱)")
    elif oi_change > 0 and oi_change_4h <= 0:
        oi_score -= 3  # fallback: 4h无确认
        reasons.append("OI持续性弱(4h无确认)")

    score += min(oi_score, 30)
    details["oi_change"] = oi_change
    details["oi_change_4h"] = oi_change_4h
    details["oi_pattern"] = pattern

    # === 2. Taker Buy Volume 趋势 (20分) ===
    volume_ratio = taker.get("volume_ratio", 1)
    taker_buy_ratio = taker.get("buy_ratio", 0.5)

    taker_score = 0
    # 量比: 真实成交放大
    if volume_ratio > 3:
        taker_score += 10
        reasons.append(f"量比{volume_ratio:.1f}x 异常放量")
    elif volume_ratio > 2:
        taker_score += 7
        reasons.append(f"量比{volume_ratio:.1f}x 显著放量")
    elif volume_ratio > 1.5:
        taker_score += 4
    elif volume_ratio < 0.5:
        taker_score -= 3
        reasons.append("极度缩量")

    # Taker buy ratio: 主动买入占比（>0.55=买方主导）
    if taker_buy_ratio > 0.6:
        taker_score += 10
        reasons.append(f"主动买入占比{taker_buy_ratio*100:.0f}% 强力买压")
    elif taker_buy_ratio > 0.55:
        taker_score += 7
        reasons.append(f"买方主导{taker_buy_ratio*100:.0f}%")
    elif taker_buy_ratio > 0.5:
        taker_score += 3
    elif taker_buy_ratio < 0.4:
        taker_score -= 5
        reasons.append(f"主动卖出{(1-taker_buy_ratio)*100:.0f}% 卖压沉重")
    elif taker_buy_ratio < 0.45:
        taker_score -= 2

    score += max(0, min(taker_score, 20))
    details["volume_ratio"] = volume_ratio
    details["taker_buy_ratio"] = taker_buy_ratio

    # === 3. 多空比 (10分) — 筹码结构指标 ===
    long_ratio = ls_ratio.get("long_ratio", 50)
    if long_ratio < 40:
        score += 10
        reasons.append(f"多头{long_ratio:.0f}% 极度空头拥挤 → 逼空潜力")
    elif long_ratio < 45:
        score += 7
        reasons.append(f"多头{long_ratio:.0f}% 空头拥挤")
    elif long_ratio < 50:
        score += 4
    elif long_ratio > 65:
        score -= 5
        reasons.append(f"多头{long_ratio:.0f}% 过热⚠️")
    elif long_ratio > 60:
        score -= 2
    details["long_ratio"] = long_ratio

    # ============================================================
    # 第二层: 辅助信号 — 伪造成本中等 (20分)
    # ============================================================

    # === 4. 量价配合模式 (10分) ===
    vol_pattern = klines.get("vol_pattern", "normal")
    if vol_pattern == "vol_breakout":
        score += 10
        reasons.append("放量突破🔥")
    elif vol_pattern == "vol_shrink_pullback":
        score += 8
        reasons.append("缩量回调 健康调整")
    elif vol_pattern == "vol_expansion":
        score += 6
        reasons.append("放量上涨")
    elif vol_pattern == "vol_divergence_bottom":
        score += 4
        reasons.append("底背离 抛压衰竭")
    elif vol_pattern == "vol_divergence_top":
        score -= 6
        reasons.append("量价顶背离⚠️")
    elif vol_pattern == "vol_panic":
        score -= 8
        reasons.append("恐慌放量⚠️")
    details["vol_pattern"] = vol_pattern

    # === 5. 价格动量 (10分) — 降权，因为小币容易操纵 ===
    if price_change > 10:
        score += 10
        reasons.append(f"24h涨{price_change:.1f}% 强势")
    elif price_change > 5:
        score += 7
    elif price_change > 2:
        score += 4
    elif price_change > 0:
        score += 2
    # 负涨幅不加分也不扣分（由其他指标判断是否是入场机会）
    details["price_change_24h"] = price_change
    details["price_change_4h"] = price_change_4h

    # ============================================================
    # 第三层: 技术过滤 — 伪造成本低 (最多+20分，主要否决功能)
    # ============================================================
    # 这些指标庄家用少量资金就能操纵，所以：
    # - 正面信号给小分（确认作用）
    # - 负面信号给大扣分（否决作用）

    ema_trend = klines.get("ema_trend", "neutral")
    macd_cross = klines.get("macd_cross", "none")
    rsi = klines.get("rsi", 50)
    bb_pct_b = klines.get("bb_pct_b", 0.5)
    ob_imbalance = klines.get("ob_imbalance", 1.0)

    tech_score = 0

    # EMA趋势 (确认+5 / 否决-8)
    if ema_trend == "bullish":
        tech_score += 5
        reasons.append("EMA多头排列")
    elif ema_trend == "recovering":
        tech_score += 2
    elif ema_trend == "bearish":
        tech_score -= 8
        reasons.append("EMA空头排列⚠️ 逆势")
    elif ema_trend == "weakening":
        tech_score -= 3

    # MACD (确认+5 / 否决-8)
    if macd_cross == "golden_cross":
        tech_score += 5
        reasons.append("MACD金叉")
    elif macd_cross == "death_cross":
        tech_score -= 8
        reasons.append("MACD死叉⚠️")

    # RSI (确认+3 / 否决-10)
    if rsi < 35:
        tech_score += 3
        reasons.append(f"RSI{rsi:.0f} 超卖区")
    elif rsi > 80:
        tech_score -= 10
        reasons.append(f"RSI{rsi:.0f} 极度过热⚠️")
    elif rsi > 70:
        tech_score -= 5
        reasons.append(f"RSI{rsi:.0f} 过热")

    # 布林带 (确认+3 / 否决-5)
    if bb_pct_b < 0.15:
        tech_score += 3
        reasons.append("布林下轨超卖")
    elif bb_pct_b > 0.95:
        tech_score -= 5
        reasons.append("布林上轨超买")

    # 订单簿 (确认+4 / 否决-4) — 伪造成本低但短期有效
    if ob_imbalance > 2.0:
        tech_score += 4
        reasons.append(f"买盘厚度{ob_imbalance:.1f}x")
    elif ob_imbalance > 1.5:
        tech_score += 2
    elif ob_imbalance < 0.5:
        tech_score -= 4
        reasons.append("卖盘压制")
    elif ob_imbalance < 0.67:
        tech_score -= 2

    # 技术分正面贡献封顶20分，负面不封顶（否决功能）
    score += min(tech_score, 20)
    details["ema_trend"] = ema_trend
    details["macd_cross"] = macd_cross
    details["rsi"] = rsi
    details["bb_pct_b"] = bb_pct_b
    details["ob_imbalance"] = ob_imbalance
    details["tech_score"] = tech_score

    # ============================================================
    # 止损 & 组合否决
    # ============================================================

    # 止损由模式决定
    if pattern in LONG_PATTERNS:
        stop_loss_pct = LONG_PATTERNS[pattern]["stop_loss"]
    else:
        stop_loss_pct = 0.06

    # 组合否决: 多个技术信号同时看空 → 额外惩罚
    if macd_cross == "death_cross" and vol_pattern == "vol_divergence_top":
        score -= 10
        reasons.append("MACD死叉+量价顶背离 双重看空")

    if bb_pct_b > 0.9 and ema_trend == "bearish":
        score -= 8
        reasons.append("布林超买+EMA空头 趋势转弱")

    # 多头极度拥挤 → 额外惩罚（与第一层的 long_ratio>65 扣分叠加）
    if long_ratio > 70:
        score -= 10
        reasons.append(f"多头{long_ratio:.0f}% 极度拥挤")

    return min(max(0, score), 100), details, reasons, pattern, stop_loss_pct


def get_entry_reasons_v2(details: dict) -> list:
    """获取入场理由 v3.0"""
    reasons = []
    
    pattern = details.get("oi_pattern", "none")
    pattern_desc = {
        "new_capital": "新资金进场(最强)",
        "short_squeeze": "空头清算(强势)",
        "dip_buying": "多头抄底(中等)",
        "capital_out": "资金撤离上涨(弱势)",
    }
    if pattern in pattern_desc:
        reasons.append(f"模式: {pattern_desc[pattern]}")
    
    if details.get("price_change_24h", 0) > 5:
        reasons.append("强势上涨")
    if details.get("oi_change", 0) > 5:
        reasons.append(f"OI增{details['oi_change']:.1f}%")
    if details.get("funding_rate", 0) < 0:
        reasons.append("负费率有利")
    if details.get("long_ratio", 50) < 45:
        reasons.append("空头拥挤")
    if details.get("volume_ratio", 1) > 2:
        reasons.append("放量上涨")
    if details.get("rsi", 50) < 40:
        reasons.append("RSI偏低")
    
    # v3.0 新增理由
    ema_trend = details.get("ema_trend", "neutral")
    if ema_trend == "bullish":
        reasons.append("EMA多头排列")
    elif ema_trend == "recovering":
        reasons.append("EMA金叉形成中")
    
    macd_cross = details.get("macd_cross", "none")
    if macd_cross == "golden_cross":
        reasons.append("MACD金叉")
    
    bb_pct_b = details.get("bb_pct_b", 0.5)
    if bb_pct_b < 0.2:
        reasons.append("布林下轨超卖")
    
    vol_pattern = details.get("vol_pattern", "normal")
    if vol_pattern == "vol_shrink_pullback":
        reasons.append("缩量回调=健康")
    elif vol_pattern == "vol_breakout":
        reasons.append("放量突破")
    
    sr_pos = details.get("sr_position", 50)
    if sr_pos < 25:
        reasons.append("接近支撑位")
    
    box_status = details.get("box_status", "")
    if box_status == "breaking_up":
        reasons.append("箱体突破")
    
    return reasons
