#!/bin/bash
# 妖币猎手 yaobiTrade - 一键安装脚本
# Usage: bash install.sh

set -e

echo "👹 妖币猎手 yaobiTrade 安装脚本"
echo "================================"

# 1. 检查 Python 版本
echo "检查 Python 版本..."
if ! command -v python3 >/dev/null 2>&1; then
    echo "❌ 未找到 python3，请先安装 Python 3.9+"
    exit 1
fi
python_version=$(python3 --version 2>&1 | awk '{print $2}')
echo "Python 版本: $python_version"

# 2. 安装依赖
if [ -f "requirements.txt" ]; then
    echo "安装 Python 依赖..."
    python3 -m pip install -r requirements.txt
fi

# 3. 创建 .env
if [ ! -f ".env" ]; then
    echo "创建配置文件 .env ..."
    cp .env.example .env
    chmod 600 .env
    echo ""
    echo "⚠️  请编辑 .env 填入你的 API 密钥:"
    echo "    nano .env"
    echo ""
else
    echo ".env 已存在，跳过。"
fi

echo ""
echo "✅ 安装完成!"
echo ""
echo "下一步:"
echo "1. 编辑密钥:   nano .env"
echo "2. 测试运行:   python3 unified_engine.py"
echo "3. 查看状态:   python3 unified_engine.py --status"
echo "4. 生产运行:   python3 unified_engine.py --loop"
echo ""
echo "📖 详细文档见 SKILL.md / README.md"
echo "⚠️  风险警告: 期货杠杆交易高风险，请谨慎使用!"
