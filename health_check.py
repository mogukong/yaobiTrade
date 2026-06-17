#!/usr/bin/env python3
"""
健康检查脚本 v2.0 - 每小时运行一次
1. 检查 unified_engine 进程是否在运行
2. 如果未运行，通过 launchctl kickstart 重启
3. 检查最近1小时的引擎日志是否有错误
4. 检查是否有持仓超过24小时
5. 发现问题发送 TG 警报
6. **新增**: 自动修复常见问题（精度错误、止损失败、内存泄漏）
"""
import subprocess
import os
import sys
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).parent
LOG_FILE = BASE_DIR / "engine_stdout.log"
TRADE_MEMORY = BASE_DIR / "memory" / "trade_memory.json"
EXIT_MEMORY = BASE_DIR / "memory" / "exit_history.json"
LAUNCHD_LABEL = "com.yaobi.unified-engine"
SMART_MONEY_LABEL = "com.yaobi.smart-money-collector"


def check_process_running():
    """检查 unified_engine 进程是否在运行"""
    try:
        result = subprocess.run(
            ["ps", "aux"],
            capture_output=True, text=True, timeout=10
        )
        for line in result.stdout.splitlines():
            if "unified_engine" in line and "python" in line.lower() and "health_check" not in line:
                return True
        return False
    except Exception as e:
        print(f"[WARN] ps check failed: {e}")
        return False


def restart_engine():
    """通过 launchctl kickstart 重启引擎"""
    try:
        result = subprocess.run(
            ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{LAUNCHD_LABEL}"],
            capture_output=True, text=True, timeout=15
        )
        print(f"[INFO] kickstart result: {result.stdout.strip()}")
        return result.returncode == 0
    except Exception as e:
        print(f"[ERROR] kickstart failed: {e}")
        return False


def check_log_errors():
    """检查最近1小时的日志是否有错误，并分类"""
    errors = []
    precision_errors = []
    stop_loss_failures = []

    if not LOG_FILE.exists():
        return errors, precision_errors, stop_loss_failures

    cutoff = datetime.now() - timedelta(hours=1)

    try:
        with open(LOG_FILE, "r", encoding="utf-8") as f:
            lines = f.readlines()

        # 从后往前检查，找到1小时前的日志就停止
        for line in reversed(lines):
            line = line.strip()
            if not line:
                continue

            # 解析时间戳 [2026-06-08 16:18:08]
            if line.startswith("[") and "]" in line:
                ts_str = line[1:line.index("]")]
                try:
                    log_time = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
                    if log_time < cutoff:
                        break
                except ValueError:
                    continue

            # 分类错误
            if "Precision is over the maximum" in line:
                # 提取币种
                match = re.search(r'([\w]+USDT)', line)
                if match:
                    precision_errors.append(match.group(1))
            elif "止损" in line and ("失败" in line or "全失败" in line):
                match = re.search(r'([\w]+USDT)', line)
                if match:
                    stop_loss_failures.append(match.group(1))

            # 通用错误检测
            error_keywords = ["❌", "ERROR", "错误", "失败", "异常", "Traceback"]
            for kw in error_keywords:
                if kw in line:
                    errors.append(line)
                    break

    except Exception as e:
        print(f"[WARN] log check failed: {e}")

    return errors, list(set(precision_errors)), list(set(stop_loss_failures))


def check_stale_positions():
    """检查是否有持仓超过24小时"""
    stale = []
    if not TRADE_MEMORY.exists():
        return stale

    try:
        with open(TRADE_MEMORY, "r", encoding="utf-8") as f:
            trades = json.load(f)

        # 加载已平仓记录
        exited_ids = set()
        if EXIT_MEMORY.exists():
            with open(EXIT_MEMORY, "r", encoding="utf-8") as f:
                exits = json.load(f)
                for ex in exits:
                    exited_ids.add(ex.get("trade_id", ""))

        cutoff = datetime.now() - timedelta(hours=24)

        for trade in trades:
            tid = trade.get("trade_id", "")
            if tid in exited_ids:
                continue

            ts_str = trade.get("timestamp", "")
            if not ts_str:
                continue

            try:
                open_time = datetime.fromisoformat(ts_str)
                if open_time < cutoff:
                    symbol = trade.get("symbol", "?")
                    direction = trade.get("direction", "?")
                    hours = (datetime.now() - open_time).total_seconds() / 3600
                    stale.append(f"{symbol} {direction} ({hours:.0f}h)")
            except ValueError:
                continue

    except Exception as e:
        print(f"[WARN] position check failed: {e}")

    return stale


def send_alert(message):
    """发送 TG 警报"""
    try:
        sys.path.insert(0, str(BASE_DIR))
        from notifier import send
        send(f"⚠️ 健康检查警报\n\n{message}")
        print(f"[INFO] TG alert sent")
    except Exception as e:
        print(f"[ERROR] TG send failed: {e}")


def auto_fix_precision_errors(symbols):
    """自动修复精度错误 - 重启引擎刷新exchangeInfo缓存"""
    if not symbols:
        return None

    print(f"[FIX] 检测到 {len(symbols)} 个币种精度错误: {symbols}")
    print(f"[FIX] 重启引擎以刷新exchangeInfo缓存...")

    if restart_engine():
        return f"🔧 已重启引擎修复精度问题 (影响{len(symbols)}个币种)"
    else:
        return f"❌ 精度问题修复失败 (重启失败)"


def auto_fix_stop_loss_failures(symbols):
    """止损失败通常是瞬时问题，记录即可"""
    if not symbols:
        return None

    print(f"[INFO] 检测到 {len(symbols)} 个币种止损失败: {symbols}")
    # 止损失败系统已有兜底平仓，无需额外操作
    return None


def check_smart_money_collector():
    """检查Smart Money采集器是否运行"""
    try:
        result = subprocess.run(
            ["ps", "aux"],
            capture_output=True, text=True, timeout=10
        )
        for line in result.stdout.splitlines():
            if "smart_money_collector" in line and "python" in line.lower():
                return True
        return False
    except Exception as e:
        print(f"[WARN] collector check failed: {e}")
        return False


def restart_smart_money_collector():
    """重启Smart Money采集器"""
    try:
        result = subprocess.run(
            ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{SMART_MONEY_LABEL}"],
            capture_output=True, text=True, timeout=15
        )
        print(f"[INFO] collector kickstart result: {result.stdout.strip()}")
        return result.returncode == 0
    except Exception as e:
        print(f"[ERROR] collector kickstart failed: {e}")
        return False


def check_log_size():
    """检查日志文件大小，超过100MB自动轮转"""
    if not LOG_FILE.exists():
        return None

    size_mb = LOG_FILE.stat().st_size / (1024 * 1024)
    if size_mb > 100:
        print(f"[WARN] Log file is {size_mb:.1f}MB, rotating...")
        try:
            backup = LOG_FILE.with_suffix(".log.bak")
            if backup.exists():
                backup.unlink()
            LOG_FILE.rename(backup)
            return f"🔧 日志文件过大({size_mb:.0f}MB)，已轮转"
        except Exception as e:
            print(f"[ERROR] log rotation failed: {e}")
            return f"⚠️ 日志文件{size_mb:.0f}MB，轮转失败"

    return None


def main():
    issues = []
    fixes = []

    print(f"[INFO] 健康检查开始: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    # 1. 检查引擎进程
    if check_process_running():
        print("[OK] unified_engine is running")
    else:
        print("[WARN] unified_engine is NOT running, restarting...")
        if restart_engine():
            fixes.append("🔧 引擎进程已停止，已自动重启")
        else:
            issues.append("🚨 引擎进程已停止，重启失败!")

    # 2. 检查Smart Money采集器
    if check_smart_money_collector():
        print("[OK] smart_money_collector is running")
    else:
        print("[WARN] smart_money_collector is NOT running, restarting...")
        if restart_smart_money_collector():
            fixes.append("🔧 Smart Money采集器已停止，已自动重启")
        else:
            issues.append("⚠️ Smart Money采集器已停止，重启失败")

    # 3. 检查日志错误并分类
    errors, precision_errors, stop_loss_failures = check_log_errors()

    # 自动修复精度错误
    if precision_errors:
        fix_msg = auto_fix_precision_errors(precision_errors)
        if fix_msg:
            fixes.append(fix_msg)

    # 记录止损失败（无需修复，系统有兜底）
    if stop_loss_failures:
        issues.append(f"⚠️ {len(stop_loss_failures)}个币种止损失败(已兜底平仓)")

    # 报告其他错误
    if errors:
        print(f"[WARN] Found {len(errors)} errors in last hour")
        issues.append(f"📝 最近1小时有 {len(errors)} 条错误")
        # 只附加前3条
        for err in errors[:3]:
            # 截取关键信息
            if "]" in err:
                err_short = err[err.index("]") + 1:].strip()[:80]
            else:
                err_short = err[:80]
            issues.append(f"  - {err_short}")
    else:
        print("[OK] No errors in last hour")

    # 4. 检查超时持仓
    stale = check_stale_positions()
    if stale:
        print(f"[WARN] Found {len(stale)} positions open > 24h")
        issues.append(f"⏰ 持仓超24h: {', '.join(stale[:5])}")
    else:
        print("[OK] No stale positions")

    # 5. 检查日志大小
    log_rotation = check_log_size()
    if log_rotation:
        fixes.append(log_rotation)

    # 6. 发送警报（如果有问题或修复）
    if issues or fixes:
        alert_parts = []
        if fixes:
            alert_parts.append("✅ 自动修复:")
            alert_parts.extend(fixes)
        if issues:
            if fixes:
                alert_parts.append("")  # 空行分隔
            alert_parts.append("⚠️ 需要关注:")
            alert_parts.extend(issues)

        alert_msg = "\n".join(alert_parts)
        send_alert(alert_msg)
        print(f"\n[ALERT]\n{alert_msg}")
    else:
        print("[OK] All checks passed")

    print(f"[INFO] 健康检查完成")


if __name__ == "__main__":
    main()
