# launchd 部署模板（macOS）

将占位符替换为你的实际路径后安装为常驻守护进程。

占位符：
- `__INSTALL_DIR__` → 仓库绝对路径（`pwd`）
- `__PYTHON__` → python3 绝对路径（`which python3`）

## 安装步骤

```bash
cd /path/to/yaobiTrade

for svc in unified-engine health-check smart-money-collector; do
  sed -e "s|__INSTALL_DIR__|$(pwd)|g" \
      -e "s|__PYTHON__|$(which python3)|g" \
      deploy/com.yaobi.$svc.plist.template \
      > ~/Library/LaunchAgents/com.yaobi.$svc.plist
  launchctl load ~/Library/LaunchAgents/com.yaobi.$svc.plist
done
```

## 常用命令

```bash
# 重启引擎（务必用 kickstart，勿用 pkill+nohup）
launchctl kickstart -k gui/$(id -u)/com.yaobi.unified-engine

# 查看是否在跑
ps aux | grep "unified_engine.py --loop" | grep -v grep   # 应只有 1 个

# 停止 / 卸载
launchctl unload ~/Library/LaunchAgents/com.yaobi.unified-engine.plist
```

## 服务说明

| 服务 | 作用 | 调度 |
|------|------|------|
| `com.yaobi.unified-engine` | 主交易引擎 | KeepAlive 常驻 |
| `com.yaobi.health-check` | 健康检查+自动修复 | 每 3600 秒 |
| `com.yaobi.smart-money-collector` | 链上聪明钱采集 | KeepAlive 常驻 |
