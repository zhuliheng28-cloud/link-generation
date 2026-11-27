# Link Generation · 跨境采集报价与 AK 链接自动生成系统

基于 **Mac 中央处理枢纽 + 同局域网 Windows 零安装 UI 客户端** 的跨平台协同采集系统：
Windows 端提交 1688 / 淘宝等商品链接及成本/克重（或直接报价）→ 自动套用《新报价表20230504(3).xlsm》公式算价 → Mac 自动完成马帮采集、英文标题/纯英文变体清洗、SKU 生成及 AK Dropshipping 上架 → 生成 AK 前台商品链接后自动回传同步到 Windows 本地。

---

## 系统架构

```text
┌───────────────────────────────┐        LAN HTTP / SSE (UTF-8)        ┌────────────────────────────────────┐
│  Windows 局域网客户端          │ ────────────────────────────────────► │  Mac 中央调度服务端 (server.py)     │
│  - 网页工作台 (web/)           │   提交链接 / 上传 .xlsm/.xlsx/.csv     │  - SQLite WAL 持久队列 (storage.py)  │
│  - 免安装同步脚本 & WinForms   │ ◄──────────────────────────────────── │  - 报价核算引擎 (quote_engine.py)    │
└───────────────────────────────┘   实时推送 AK 链接 + 导出 BOM CSV/XLSX └─────────────────┬──────────────────┘
                                                                                         │ Playwright (Chrome)
                                                                                         ▼
                                                                           ┌──────────────────────────┐
                                                                           │ 马帮 ERP 采集翻译与推送   │
                                                                           │  → AK 同步报价并上架取链  │
                                                                           └──────────────────────────┘
```

## 目录结构

| 文件 / 目录 | 说明 |
| --- | --- |
| [`server.py`](server.py) | Mac 局域网 HTTP/SSE 服务端、文件解析接口、任务队列调度与终端控制台 |
| [`config.py`](config.py) | 零依赖 `.env` 本地环境配置加载器 |
| [`storage.py`](storage.py) | SQLite WAL 持久化队列（服务重启自动恢复未完成任务） |
| [`quote_engine.py`](quote_engine.py) | 与 `templates/新报价表20230504(3).xlsm` VBA `Sub js()` 公式一致的报价引擎与安全导入导出 |
| [`pipeline_worker.py`](pipeline_worker.py) | 马帮 ERP 采集、1688 登录/验证拦截、SKU 与纯英文变体清洗自动化 |
| [`ak_publisher.py`](ak_publisher.py) | AK Dropshipping 产品库同步、智能分类推断、批量报价与前台链接回传 |
| [`win_client_builder.py`](win_client_builder.py) | 生成带 UTF-8 BOM 与 ZIP `0x800` 标志的 Windows 免安装分发包 |
| [`web/`](web/) | Windows/Mac 通用无构建响应式协同工作台（HTML + CSS + Vanilla JS） |
| [`templates/`](templates/) | 物流费率基准报价表模板 `新报价表20230504(3).xlsm` |
| [`tests/test_system.py`](tests/test_system.py) | 报价精度、UTF-8/GBK 上传、安全校验、Playwright UI 与自动化回归测试 |
| [`启动Mac服务端.command`](启动Mac服务端.command) | Mac 一键启动入口（含依赖检查与 UTF-8 环境变量） |

---

## 快速开始

### 1. Mac 服务端配置与启动

```bash
# 1) 安装依赖
python3 -m pip install -r requirements.txt
# 如本地已安装 Google Chrome 可直接复用 channel="chrome"，否则执行：
# python3 -m playwright install chromium

# 2) 配置本地环境变量与账号（切勿提交 .env 到 Git）
cp .env.example .env
# 编辑 .env 填写 MABANG_COLLECT_URL / AK_USERNAME / AK_PASSWORD

# 3) 启动 Mac 中央服务端（或直接双击 启动Mac服务端.command）
python3 server.py
```

服务端启动后会自动在终端打印当前局域网地址（例如 `http://<Mac-LAN-IP>:8888`）及 Windows 客户端构建目录 `dist_client/` 与 `mabang_client_win.zip`。

### 2. 单独构建 Windows 分发包

```bash
python3 win_client_builder.py --url http://192.168.3.166:8888
```

Windows 电脑在同一局域网内打开 `http://<Mac-LAN-IP>:8888/download/client.zip` 下载解压即可使用：
- **`1_打开工作台并开启自动同步.bat`**：打开工作台并开启 `待上传报价表\` → Mac → `已完成结果\` 双向自动同步；
- **`2_独立桌面窗口客户端.bat`**：Windows 原生 WinForms 桌面端，支持批量粘贴链接、实时算价预览、表格上传与结果回传。

---

## 工程测试

```bash
python3 -m unittest discover -s tests -v
```
