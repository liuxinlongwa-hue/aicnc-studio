# 智铣工坊 · AI 三轴 CNC 新手编程与工艺审查系统

面向新手的跨平台（macOS / Windows）三轴 CNC 编程系统，主要面向 **三菱 M60/M70（无刀库）**、**三菱 M80 ATC**、**FluidNC 桌面机**，默认以 **A3 钢（Q235）** 钻铣加工为例。

## 核心亮点

1. **精密工业五步向导界面**
   - `① 建模与雕刻` → `② 机床与毛坯` → `③ 工艺与刀路` → `④ 仿真与体检` → `⑤ G 代码导出`
   - 鼠标悬停任意 `?` 图标弹出白话图文提示卡片；内置聚光灯新手引导。
2. **草图识图精确建模 & 3D 模型导入**
   - 支持上传工程图/草图，由多模态模型提取尺寸、毛坯、孔、型腔、R 角并在 3D 画布重建，需人工核对尺寸；
   - 支持 STEP / STL 导入与 OpenCASCADE (OCP) 的 STEP 导出；
   - 另可导出 `CadQuery` **基础重建脚本**（覆盖基础外形、孔、型腔/槽、凸台；未覆盖的倒角/圆角/雕刻等会在脚本头部与界面明确提示），需要完整几何请使用 **导出 .STEP**。
3. **3D 部位单选/多选 + AI 精准工艺审查与修改**
   - 在 3D 画布单选或按住 `Shift` 同时选中多个孔、面、型腔与 R 角，用白话让 AI 审查或修改（改孔径深度、切换**螺旋镗孔**、放大内 R 角等），修改前给出对比补丁，支持一键应用与撤销。
4. **多模型 AI 自由对接**
   - 原生支持 DeepSeek、OpenAI、通义千问、智谱、本地 Ollama 及任意 OpenAI 兼容协议（统一使用一个多模态 `model` 字段）；未配置 API Key 时走内置离线兜底引擎。
5. **无刀库安全换刀 & 逐行 G 代码静态安检**
   - 三菱 M60/M70 无刀库与 FluidNC 桌面机默认推荐**按刀拆分独立 `.nc` 文件**（每换一把刀重新对 Z0 防撞机），也支持单文件 `M00` 暂停手动换刀与工业 ATC 自动换刀。
   - FluidNC 后处理器把 `G81/G73/G83` 展开为分段 `G00/G01` 啄钻动作。
   - 导出前逐行状态机扫描行程、工件内 `G00` 危险快移、主轴启停与控制器非法代码；后端 ZIP 导出同样执行 `can_export` 拦截。

## 环境要求

- Python 3.12（已在 3.12.13 验证）
- Node.js 20+（已在 v26 验证）与 pnpm
- macOS / Windows

## 快速启动

### macOS
```bash
chmod +x start_mac.sh
./start_mac.sh
```

### Windows
双击运行 `start_win.bat`。

浏览器打开 `http://127.0.0.1:5173`。

首次安装依赖（macOS 示例）：

```bash
cd backend && python -m venv .venv && .venv/bin/python -m pip install -r requirements.txt
cd ../frontend && pnpm install
```

> `backend/requirements.lock` 是本机验证环境（macOS / Python 3.12）的冻结版本，跨平台首次安装请用 `requirements.txt`。

## AI 配置与本地安全

- 复制 `backend/.env.example` 为 `backend/.env`，填写 `AI_PROVIDER / AI_BASE_URL / AI_API_KEY / AI_MODEL`。`.env` 已被 `.gitignore` 忽略，**不要提交真实 Key**。
- 前端留空 API Key 时，只有 **provider 相同且 base_url 与服务端同源** 才会自动使用 `.env` 里的服务端 Key（防 Key 被自定义地址外发）。
- CORS 默认只允许本机 `http://127.0.0.1:5173` 与 `http://localhost:5173`；如需其它来源，用 `CORS_ALLOW_ORIGINS`（逗号分隔）追加。后端仅监听 `127.0.0.1:8000`，**不要暴露到公网**。
- `backend/.env` 目前只在本地存在；仓库中只提供占位的 `.env.example`。

## 开发与测试

```bash
# 后端全量单测（unittest，无需另装 pytest）
cd backend && .venv/bin/python -m unittest discover -s tests -v

# 前端类型检查与生产构建
cd frontend && ./node_modules/.bin/tsc --noEmit && ./node_modules/.bin/vite build
```

2026-12-17 接手审阅与加固记录见 [docs/接手审阅报告.md](docs/接手审阅报告.md)。

## 目录结构

```
backend/app/main.py             FastAPI 路由入口（/api/plan 为主链路）
backend/app/models/schemas.py   Pydantic 数据契约
backend/app/services/           ai_service / cad_compiler / cam_engine / post_processor
                                gcode_linter / step_parser / engraving / cadquery_export
backend/tests/                  unittest 回归测试
frontend/src/App.tsx            全局状态、撤销重做、自动重算 plan
frontend/src/components/        五步向导、3D 视口、2D 草图、刀具/设置等
frontend/src/utils/             材料去除仿真、草图几何、倒角几何、刀具 3D 模型
```

## 后续接入工业 B-Rep 内核

后端已依赖 `cadquery-ocp`（OpenCASCADE）完成 STEP 解析与导出；需要运行导出的 CadQuery 脚本时，请另行安装 `cadquery`（`pip install cadquery`，或 `conda install -c conda-forge cadquery`）。
