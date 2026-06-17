"""
Smart Money 数据采集器 v1.0
=========================
后台进程，每5分钟从 OKX OnchainOS 采集聪明钱信号，
结果写入 JSON 缓存供评分引擎读取。

数据源:
1. onchainos signal list — 聪明钱/KOL/巨鲸聚合买入信号
2. onchainos tracker activities — 聪明钱实际交易流水

架构:
  smart_money_collector.py (每5分钟) → smart_money_cache.json
  unified_engine.py (每次评分) ← 读取 smart_money_cache.json

伪造成本分析:
  - Smart Money 信号: 极高 (需要链上真金白银建仓)
  - KOL 交易: 高 (需要真实交易历史)
  - 巨鲸动向: 高 (需要大额资金)
"""

import json
import os
import subprocess
import time
import traceback
from datetime import datetime
from urllib.request import urlopen, Request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_FILE = os.path.join(BASE_DIR, "smart_money_cache.json")
LOG_FILE = os.path.join(BASE_DIR, "smart_money_collector.log")

# 加载 .env
_env_path = os.path.join(BASE_DIR, "..", ".env")
if os.path.exists(_env_path):
    with open(_env_path) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())

OKX_API_KEY = os.environ.get("OKX_API_KEY", "")
OKX_SECRET_KEY = os.environ.get("OKX_SECRET_KEY", "")
OKX_PASSPHRASE = os.environ.get("OKX_PASSPHRASE", "")

# 采集间隔(秒)
COLLECT_INTERVAL = 300  # 5分钟

# 信号有效期(秒) — 超过此时间的信号不再参与评分
SIGNAL_TTL = 3600  # 1小时

# 支持的链 (专注主流链)
SIGNAL_CHAINS = ["sol", "eth", "bsc", "base"]


def log(msg):
    """简单日志"""
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    try:
        with open(LOG_FILE, "a") as f:
            f.write(line + "\n")
    except OSError:
        pass


def run_onchainos_cmd(args: list, timeout: int = 30) -> dict:
    """
    执行 onchainos CLI 命令并解析 JSON 输出
    返回解析后的 dict 或 None
    """
    cmd = ["onchainos"] + args
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=os.path.join(BASE_DIR, ".."),
        )
        if result.returncode != 0:
            log(f"  CMD失败 {' '.join(args[:3])}: {result.stderr[:200]}")
            return None

        # onchainos 输出可能包含非JSON前缀，找到第一个 { 或 [
        stdout = result.stdout.strip()
        json_start = -1
        for i, c in enumerate(stdout):
            if c in ('{', '['):
                json_start = i
                break

        if json_start < 0:
            log(f"  无JSON输出: {stdout[:100]}")
            return None

        return json.loads(stdout[json_start:])
    except subprocess.TimeoutExpired:
        log(f"  超时: {' '.join(args[:3])}")
        return None
    except json.JSONDecodeError as e:
        log(f"  JSON解析失败: {e}")
        return None
    except FileNotFoundError:
        log("  onchainos CLI未安装")
        return None
    except Exception as e:
        log(f"  异常: {e}")
        return None


# === PLACEHOLDER_COLLECT_FUNCTIONS ===


def okx_api_get(path: str, params: dict = None) -> dict:
    """
    OKX REST API 调用 (公开接口不需签名)
    用于获取 CEX 侧的跟单牛人持仓数据
    """
    try:
        query = ""
        if params:
            query = "?" + "&".join(f"{k}={v}" for k, v in params.items())
        url = f"https://www.okx.com{path}{query}"
        req = Request(url)
        req.add_header("Content-Type", "application/json")

        with urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
            if data.get("code") == "0":
                return data.get("data", [])
            else:
                log(f"  OKX API错误: code={data.get('code')} {data.get('msg', '')}")
                return None
    except Exception as e:
        log(f"  OKX API异常: {e}")
        return None


def collect_okx_copytrading_positions() -> list:
    """
    采集 OKX 跟单牛人当前持仓 (CEX smart money)
    公开接口: /api/v5/copytrading/public-current-subpositions
    """
    activities = []
    data = okx_api_get("/api/v5/copytrading/public-current-subpositions", {
        "instType": "SWAP",
        "sortType": "0",  # 按收益排序
        "limit": "50",
    })
    if not data:
        return activities

    for item in data:
        try:
            inst_id = item.get("instId", "")  # e.g. BTC-USDT-SWAP
            symbol = inst_id.split("-")[0] if "-" in inst_id else inst_id
            activities.append({
                "token": symbol,
                "token_address": "",
                "chain": "okx_cex",
                "direction": "buy" if item.get("posSide") == "long" else "sell",
                "amount_usd": float(item.get("openAvgPx", 0)) * float(item.get("subPos", 0)),
                "wallet_address": item.get("uniqueCode", "")[:10],
                "pnl": float(item.get("pnl", 0)),
                "tracker_type": "smart_money",
                "timestamp": int(item.get("openTime", time.time() * 1000)),
                "source": "okx_copytrading",
            })
        except (ValueError, TypeError, KeyError):
            continue

    log(f"  OKX跟单牛人: {len(activities)}个持仓")
    return activities


def collect_smart_money_signals() -> list:
    """
    采集聪明钱聚合买入信号 (signal list)
    返回: [{token, chain, wallet_type, amount_usd, address_count, sold_ratio, timestamp}, ...]
    """
    all_signals = []
    for chain in SIGNAL_CHAINS:
        data = run_onchainos_cmd([
            "signal", "list",
            "--chain", chain,
            "--wallet-type", "1,3",  # Smart Money + Whale
            "--limit", "50",
        ])
        if not data:
            continue

        # 兼容不同数据结构: 可能是 list 或 dict with "trades"/"data" key
        if isinstance(data, dict):
            items = data.get("trades", data.get("data", []))
            if isinstance(items, dict):
                items = items.get("trades", [])
        elif isinstance(data, list):
            items = data
        else:
            items = []
        if not isinstance(items, list):
            items = []

        for item in items:
            try:
                # signal list 格式: {token: {symbol, ...}, amountUsd, ...}
                token_info = item.get("token", {})
                if isinstance(token_info, dict):
                    token_symbol = token_info.get("symbol", token_info.get("tokenSymbol", "UNKNOWN"))
                    token_addr = token_info.get("tokenContractAddress", token_info.get("address", ""))
                else:
                    token_symbol = item.get("tokenSymbol", item.get("symbol", "UNKNOWN"))
                    token_addr = item.get("tokenAddress", item.get("tokenContractAddress", ""))

                signal = {
                    "token": token_symbol,
                    "token_address": token_addr,
                    "chain": chain,
                    "wallet_type": _parse_wallet_type(item.get("walletType", item.get("type", "1"))),
                    "amount_usd": float(item.get("amountUsd", item.get("amount", 0))),
                    "address_count": int(item.get("addressCount", item.get("triggerCount", 1))),
                    "sold_ratio": float(item.get("soldRatioPercent", item.get("soldRatio", 0))),
                    "timestamp": int(item.get("timestamp", item.get("createTime", time.time() * 1000))),
                    "source": "onchainos_signal",
                }
                all_signals.append(signal)
            except (ValueError, TypeError, KeyError):
                continue

    log(f"  Signal采集完成: {len(all_signals)}条 ({'/'.join(SIGNAL_CHAINS)})")
    return all_signals


def collect_tracker_activities() -> list:
    """
    采集聪明钱实际交易动态 (tracker activities)
    返回: [{token, chain, direction, amount_usd, wallet_address, pnl, timestamp}, ...]
    """
    activities = []

    for tracker_type in ["smart_money", "kol"]:
        data = run_onchainos_cmd([
            "tracker", "activities",
            "--tracker-type", tracker_type,
            "--trade-type", "1",  # 只看买入
        ])
        if not data:
            continue

        # 兼容不同数据结构: 可能是 list 或 dict with "trades"/"data" key
        if isinstance(data, dict):
            items = data.get("trades", data.get("data", []))
            if isinstance(items, dict):
                items = items.get("trades", [])
        elif isinstance(data, list):
            items = data
        else:
            items = []
        if not isinstance(items, list):
            items = []

        for item in items:
            try:
                activity = {
                    "token": item.get("tokenSymbol", item.get("symbol", "UNKNOWN")),
                    "token_address": item.get("tokenContractAddress", item.get("tokenAddress", "")),
                    "chain": _chain_index_to_name(item.get("chainIndex", "")),
                    "direction": "buy" if str(item.get("tradeType", "1")) == "1" else "sell",
                    "amount_usd": float(item.get("quoteTokenAmount", item.get("amountUsd", 0))),
                    "wallet_address": item.get("txHash", item.get("walletAddress", ""))[:10],
                    "pnl": float(item.get("realizedPnlUsd", item.get("realizedPnl", 0))),
                    "tracker_type": tracker_type,
                    "timestamp": int(item.get("tradeTime", item.get("createTime", time.time() * 1000))),
                    "source": "onchainos_tracker",
                }
                activities.append(activity)
            except (ValueError, TypeError, KeyError):
                continue

    log(f"  Tracker采集完成: {len(activities)}条交易")
    return activities


def _parse_wallet_type(wt) -> str:
    """解析钱包类型"""
    mapping = {"1": "smart_money", "2": "kol", "3": "whale"}
    return mapping.get(str(wt), f"type_{wt}")


def _chain_index_to_name(chain_index) -> str:
    """OKX chain index → 名称"""
    mapping = {"1": "eth", "56": "bsc", "501": "sol", "8453": "base", "42161": "arb", "137": "polygon"}
    return mapping.get(str(chain_index), f"chain_{chain_index}")


# === PLACEHOLDER_AGGREGATE ===


def aggregate_token_heat(signals: list, activities: list) -> dict:
    """
    聚合所有信号，按 token 生成热度评分
    返回: {token_symbol: {score, signals_count, buy_amount_usd, wallet_types, chains, latest_ts}}

    评分逻辑:
    - 每个独立 smart_money 信号: +10分
    - 每个 kol 信号: +5分
    - 每个 whale 信号: +8分
    - address_count > 3: 额外 +5分 (多个聪明钱地址同时买入)
    - sold_ratio < 20%: +3分 (还没卖，看好)
    - 最近30分钟内的信号权重 x2
    """
    token_map = {}  # token_symbol -> aggregated data
    now_ms = int(time.time() * 1000)
    ttl_ms = SIGNAL_TTL * 1000

    # 处理 signal 数据
    for sig in signals:
        # 过期检查
        if now_ms - sig.get("timestamp", 0) > ttl_ms:
            continue

        token = sig["token"].upper()
        if token not in token_map:
            token_map[token] = {
                "score": 0,
                "signals_count": 0,
                "buy_amount_usd": 0,
                "wallet_types": set(),
                "chains": set(),
                "latest_ts": 0,
                "addresses": set(),
                "token_address": sig.get("token_address", ""),
            }

        t = token_map[token]
        t["signals_count"] += 1
        t["buy_amount_usd"] += sig.get("amount_usd", 0)
        t["wallet_types"].add(sig.get("wallet_type", "unknown"))
        t["chains"].add(sig.get("chain", "unknown"))
        t["latest_ts"] = max(t["latest_ts"], sig.get("timestamp", 0))

        # 评分
        wt = sig.get("wallet_type", "")
        base_score = {"smart_money": 10, "kol": 5, "whale": 8}.get(wt, 3)

        # 新鲜度加成: 30分钟内 x2
        age_ms = now_ms - sig.get("timestamp", 0)
        if age_ms < 1800000:  # 30min
            base_score *= 2

        t["score"] += base_score

        # 多地址同时买入加成
        if sig.get("address_count", 1) > 3:
            t["score"] += 5

        # 低卖出率加成
        if sig.get("sold_ratio", 100) < 20:
            t["score"] += 3

    # 处理 tracker 数据
    for act in activities:
        if now_ms - act.get("timestamp", 0) > ttl_ms:
            continue

        token = act["token"].upper()
        if token not in token_map:
            token_map[token] = {
                "score": 0,
                "signals_count": 0,
                "buy_amount_usd": 0,
                "wallet_types": set(),
                "chains": set(),
                "latest_ts": 0,
                "addresses": set(),
                "token_address": act.get("token_address", ""),
            }

        t = token_map[token]
        t["buy_amount_usd"] += act.get("amount_usd", 0)
        t["wallet_types"].add(act.get("tracker_type", "unknown"))
        t["chains"].add(act.get("chain", "unknown"))
        t["addresses"].add(act.get("wallet_address", "")[:10])
        t["latest_ts"] = max(t["latest_ts"], act.get("timestamp", 0))

        # Tracker 活动评分
        tracker_score = {"smart_money": 8, "kol": 4}.get(act.get("tracker_type", ""), 3)
        age_ms = now_ms - act.get("timestamp", 0)
        if age_ms < 1800000:
            tracker_score *= 2
        t["score"] += tracker_score

    # 转换 set 为 list (JSON序列化)
    result = {}
    for token, data in token_map.items():
        data["wallet_types"] = list(data["wallet_types"])
        data["chains"] = list(data["chains"])
        data["addresses"] = list(data["addresses"])
        result[token] = data

    return result


def save_cache(token_heat: dict, signals: list, activities: list):
    """保存到缓存文件"""
    cache = {
        "updated_at": datetime.now().isoformat(),
        "updated_ts": int(time.time()),
        "token_heat": token_heat,
        "raw_signals_count": len(signals),
        "raw_activities_count": len(activities),
        "top_tokens": sorted(
            token_heat.items(),
            key=lambda x: x[1]["score"],
            reverse=True
        )[:30],  # 保留前30个热门代币
    }
    try:
        with open(CACHE_FILE, "w") as f:
            json.dump(cache, f, ensure_ascii=False, indent=2)
        log(f"  缓存已写入: {len(token_heat)}个代币, top={cache['top_tokens'][:3] if cache['top_tokens'] else 'none'}")
    except OSError as e:
        log(f"  缓存写入失败: {e}")


def load_cache() -> dict:
    """
    供评分引擎调用: 加载 smart money 缓存
    返回: {token_heat: {...}, updated_ts: int, ...} 或空 dict
    """
    try:
        if not os.path.exists(CACHE_FILE):
            return {}
        with open(CACHE_FILE) as f:
            cache = json.load(f)
        # 检查数据新鲜度 (超过15分钟视为过期)
        if time.time() - cache.get("updated_ts", 0) > 900:
            return {}
        return cache
    except (json.JSONDecodeError, OSError):
        return {}


def get_token_smart_score(symbol: str) -> dict:
    """
    供评分引擎调用: 获取单个代币的 smart money 评分
    返回: {score: int, wallet_types: list, signals_count: int, ...} 或空 dict

    用法 (在 long_mode.py/short_mode.py 中):
        from smart_money_collector import get_token_smart_score
        sm = get_token_smart_score("BTC")
        if sm.get("score", 0) > 20:
            # 有强烈聪明钱信号
    """
    cache = load_cache()
    if not cache:
        return {}
    token_heat = cache.get("token_heat", {})
    # 尝试匹配: 先精确，再去掉USDT后缀
    clean_sym = symbol.upper().replace("USDT", "").replace("PERP", "")
    return token_heat.get(clean_sym, token_heat.get(symbol.upper(), {}))


# === PLACEHOLDER_MAIN ===


def collect_once():
    """单次采集周期"""
    log("🔍 Smart Money 采集开始...")
    signals = collect_smart_money_signals()
    activities = collect_tracker_activities()

    # OKX CEX 跟单牛人数据
    okx_positions = collect_okx_copytrading_positions()
    activities.extend(okx_positions)

    token_heat = aggregate_token_heat(signals, activities)
    save_cache(token_heat, signals, activities)
    log(f"✅ 采集完成: {len(token_heat)}个代币有聪明钱活动")
    return token_heat


def main():
    """主循环"""
    log("🚀 Smart Money Collector 启动")
    log(f"   采集间隔: {COLLECT_INTERVAL}s | 信号有效期: {SIGNAL_TTL}s")
    log(f"   监控链: {SIGNAL_CHAINS}")

    while True:
        try:
            collect_once()
        except Exception as e:
            log(f"❌ 采集异常: {e}")
            traceback.print_exc()

        time.sleep(COLLECT_INTERVAL)


if __name__ == "__main__":
    main()
