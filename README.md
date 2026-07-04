# AutoWeChat — 公众号自动化桌面一体化应用

Electron + Python (FastAPI) 桌面应用，实现采集 → AI 生成 → 质量检查 → 发布的完整工作流。

## 项目结构

```
├── app/                 # 前端 UI（Linear dark 风格）
│   ├── index.html
│   └── js/
│       ├── api.js       # REST API 客户端
│       └── app-controller.js
├── backend/             # Python 后端
│   ├── main.py          # FastAPI 入口
│   ├── database.py      # SQLite
│   ├── crypto_util.py   # 密钥加密
│   ├── api/routes.py    # REST 路由
│   └── services/        # 采集、LLM、质检、发布、调度
├── electron/            # Electron 主进程
├── scripts/             # 启动与集成测试脚本
├── tests/               # pytest 测试
├── data/                # 运行时数据（SQLite、日志）
└── prototype/           # 原始 UI 原型
```

## 快速开始

### 前置要求

- Node.js 18+
- Python 3.10+

### 安装与运行

```bash
cd 公众号自动化软件
npm install          # 安装 Electron + 创建 Python venv
npm start            # 启动后端 + Electron 桌面窗口（或浏览器回退）
```

启动后访问 **http://127.0.0.1:17890/** — 后端同时托管 UI 静态文件与 REST API。

| 模式 | 说明 |
|------|------|
| **Electron 桌面** | `npm install` 成功且已安装 Electron 时，`npm start` 打开原生窗口 |
| **浏览器回退** | Electron 未安装或 `npm install` 下载超时时，自动打开系统浏览器访问上述 URL |

仅启动后端（开发调试）：

```bash
npm run backend
# 浏览器打开 http://127.0.0.1:17890/
```

> **提示**：若 Electron 安装失败（网络超时），可稍后重试 `npm install`，或直接使用浏览器模式，功能完全一致。

### 运行测试

```bash
npm test                      # pytest 全量测试
npm run test:integration      # 端到端集成脚本
```

## 功能概览

| 模块 | 说明 |
|------|------|
| 仪表盘 | KPI、工作流状态、最近文章、外部 API 状态 |
| 账号管理 | 多账号 CRUD，AppSecret/Cookie 加密存储 |
| 任务监控 | 实时进度、暂停/取消、历史记录 |
| 日志查看 | 级别过滤、清空 |
| 系统设置 | 采集/RSS、模型、定时任务(APScheduler)、发布、并发 |
| AI 助手 | 自然语言导航、启停任务、查看状态 |

## 真实 vs Mock

| 功能 | 状态 |
|------|------|
| SQLite 存储 | ✅ 真实 |
| RSS 采集 (feedparser) | ✅ 真实（网络可用时） |
| SimHash 去重 | ✅ 真实 |
| 敏感词质检 | ✅ 真实 |
| APScheduler 定时 | ✅ 真实 |
| 工作流引擎 | ✅ 真实 |
| LLM 改写 | 🔶 Mock 默认；配置 Ollama/OpenAI 后真实 |
| 微信发布 | 🔶 Mock 默认；配置 AppID/Secret 后尝试真实 API |
| 微信 API 代理 | ✅ 默认 `http://api.weixin.linquaner.com`，镜像官方 `/cgi-bin/*` 路径 |
| 封面生成 | 🔶 Mock |
| 代理 IP 池 | 🔶 未启用 |

## 环境变量

| 变量 | 说明 | 默认 |
|------|------|------|
| `AUTOWECHAT_DATA_DIR` | 数据目录 | `./data` |
| `AUTOWECHAT_API_PORT` | API 端口 | `17890` |
| `AUTOWECHAT_MAX_CONCURRENCY` | 最大并发任务 | `2` |
| `AUTOWECHAT_TEST` | 测试模式（跳过发布延迟） | — |
| `OLLAMA_BASE_URL` | Ollama 地址 | `http://127.0.0.1:11434` |
| `OPENAI_API_KEY` | OpenAI API Key | — |
| `WECHAT_APP_ID` | 微信 AppID | — |
| `WECHAT_APP_SECRET` | 微信 AppSecret | — |
| `WECHAT_API_BASE` | 微信 API 代理根地址（覆盖 SQLite 设置） | — |

### 微信 API 代理

国内访问 `api.weixin.qq.com` 可能受限。AutoWeChat 默认通过代理 **`http://api.weixin.linquaner.com`** 调用微信接口，路径与官方一致：

```
{WECHAT_API_BASE}/cgi-bin/token?grant_type=client_credential&appid=...&secret=...
{WECHAT_API_BASE}/cgi-bin/draft/add?access_token=...
```

可在 **设置 → 发布 → 微信 API 代理地址** 修改并持久化到 SQLite；环境变量 `WECHAT_API_BASE` 优先级更高。

## 技术栈

- **桌面**: Electron 28
- **前端**: HTML + Tailwind CSS + Inter 字体
- **后端**: Python 3 + FastAPI + APScheduler
- **数据库**: SQLite + Fernet 加密
