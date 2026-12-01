#!/bin/zsh
cd "$(dirname "$0")" || exit 1
export LANG=zh_CN.UTF-8
export LC_ALL=zh_CN.UTF-8
export PYTHONUTF8=1

echo "============================================================"
echo "  正在启动 Mac 采集报价协同服务端 (UTF-8 / LAN)..."
echo "============================================================"

if ! command -v python3 >/dev/null 2>&1; then
  echo "[错误] 未检测到 python3，请先安装 Python 3 后重试。"
  read -r "?按回车键关闭窗口..."
  exit 1
fi

if ! python3 -c "import aiohttp, openpyxl, defusedxml, playwright"; then
  echo ""
  echo "[错误] 缺少必要的 Python 依赖库 (aiohttp / openpyxl / defusedxml / playwright)。"
  echo "请先执行: python3 -m pip install aiohttp openpyxl defusedxml playwright"
  read -r "?按回车键关闭窗口..."
  exit 1
fi

python3 server.py --show-ak
EXIT_CODE=$?
if [ $EXIT_CODE -ne 0 ]; then
  echo ""
  echo "[错误] 服务端异常退出 (退出码: $EXIT_CODE)。请检查端口 8888 是否被占用或上方报错日志。"
  read -r "?按回车键关闭窗口..."
  exit $EXIT_CODE
fi
