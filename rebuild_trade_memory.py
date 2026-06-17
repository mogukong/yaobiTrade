#!/usr/bin/env python3
"""
重建trade_memory.json - 从币安实际持仓和日志恢复
"""
import json, os, sys, time, hmac, hashlib
from datetime import datetime
from urllib.request import urlopen, Request
from urllib.parse import urlencode

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

# 加载.env
BINANCE_API_KEY = ""
BINANCE_API_SECRET = ""

def _load_env():
    global BINANCE_API_KEY, BINANCE_API_SECRET
    env_path = os.path.join(BASE_DIR, ".env")
    if not os.path.exists(env_path):
        env_path = os.path.join(os.path.dirname(BASE_DIR), ".env")
    try:
        with open(env_path) as f:
            for line in f:
                line = line.strip()
                if line.startswith("BINANCE_API_KEY="):
                    BINANCE_API_KEY = line.split("=", 1)[1].strip().strip('"').strip("'")
                elif line.startswith("BINANCE_API_SECRET="):
                    BINANCE_API_SECRET = line.split("=", 1)[1].strip().strip('"').strip("'")
    except:
        pass

_load_env()

BASE_URL = "https://fapi.binance.com"

def sign_request(params):
    """签名请求参数"""
    query = urlencode(params)
    sig = hmac.new(BINANCE_API_SECRET.encode(), query.encode(), hashlib.sha256).hexdigest()
    return query + "&signature=" + sig

def api_get(endpoint, params=None):
    """API GET请求"""
    if params is None:
        params = {}
    params["timestamp"] = int(time.time() * 1000)
    params["recvWindow"] = 60000  # 60秒窗口，防止网络波动导致-1021
    query = sign_request(params)
    url = f"{BASE_URL}{endpoint}?{query}"
    req = Request(url, headers={"X-MBX-APIKEY": BINANCE_API_KEY})

    try:
        with urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode())
    except Exception as e:
        print(f"❌ 请求失败 {endpoint}: {e}")
        return None

def get_positions():
    """获取当前持仓"""
    data = api_get("/fapi/v2/positionRisk")
    if not data:
        return []

    positions = []
    for p in data:
        amt = float(p.get("positionAmt", 0))
        if abs(amt) > 0:
            positions.append({
                "symbol": p["symbol"],
                "side": "LONG" if amt > 0 else "SHORT",
                "amount": abs(amt),
                "entry_price": float(p.get("entryPrice", 0)),
                "leverage": int(p.get("leverage", 10)),
                "unrealized_pnl": float(p.get("unRealizedProfit", 0))
            })
    return positions

def parse_log_entry(symbol, side):
    """从日志解析入场时间和价格"""
    log_path = os.path.join(BASE_DIR, "engine_log.txt")
    if not os.path.exists(log_path):
        return None, None

    # 倒序查找最近的开仓记录
    try:
        with open(log_path, 'r', encoding='utf-8') as f:
            lines = f.readlines()

        for line in reversed(lines[-10000:]):  # 只看最近10000行
            if f"开仓成功: {symbol}" in line or f"关注开仓成功: {symbol}" in line or f"爆发开仓成功: {symbol}" in line:
                # 解析时间戳 [2026-06-16 22:21:22]
                if line.startswith("[") and "]" in line:
                    ts_str = line[1:line.index("]")]
                    try:
                        dt = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
                        timestamp = dt.timestamp()
                        return timestamp, None  # 时间找到了，价格从持仓获取
                    except:
                        pass
    except:
        pass

    return None, None

def rebuild_memory():
    """重建trade_memory.json"""
    print("🔄 开始重建trade_memory...")

    # 1. 获取币安实际持仓
    positions = get_positions()
    if not positions:
        print("⚠️  没有持仓或获取失败")
        return

    print(f"📊 找到{len(positions)}个持仓:")
    for p in positions:
        print(f"  {p['symbol']} {p['side']}: {p['amount']} @ {p['entry_price']}")

    # 2. 构建trade_memory条目
    trades = []
    now = time.time()

    for p in positions:
        symbol = p["symbol"]
        side = p["side"]

        # 从日志解析入场时间
        entry_time, _ = parse_log_entry(symbol, side)
        if not entry_time:
            # 如果找不到，使用当前时间-1小时作为估算
            entry_time = now - 3600
            print(f"  ⚠️  {symbol} 未找到日志，估算入场时间为1小时前")

        trade = {
            "symbol": symbol,
            "side": side,
            "entry_time": entry_time,
            "entry_price": p["entry_price"],
            "amount": p["amount"],
            "leverage": p["leverage"],
            "entry_score": 80,  # 默认评分
            "reasons": ["从持仓重建"],
            "status": "open"
        }
        trades.append(trade)

        dt = datetime.fromtimestamp(entry_time).strftime("%Y-%m-%d %H:%M:%S")
        print(f"  ✅ {symbol} {side}: 入场时间={dt}, 价格={p['entry_price']}")

    # 3. 保存到trade_memory.json
    memory_path = os.path.join(BASE_DIR, "memory", "trade_memory.json")
    backup_path = memory_path + ".before_rebuild"

    # 备份旧文件
    if os.path.exists(memory_path):
        os.rename(memory_path, backup_path)
        print(f"📦 旧文件备份到: {backup_path}")

    # 写入新文件
    with open(memory_path, 'w', encoding='utf-8') as f:
        json.dump(trades, f, ensure_ascii=False, indent=2)

    print(f"✅ trade_memory.json重建完成: {len(trades)}条记录")
    print(f"📁 文件路径: {memory_path}")

    # 4. 验证
    with open(memory_path, 'r') as f:
        verify = json.load(f)
    print(f"✅ 验证成功: {len(verify)}条记录可读取")

if __name__ == "__main__":
    rebuild_memory()
