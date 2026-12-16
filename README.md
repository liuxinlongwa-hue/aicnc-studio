<div align="center">

# 智铣工坊 · AICNC Studio

**面向新手的 AI 三轴 CNC 编程与工艺审查系统**

FastAPI · React 18 · Three.js · OpenCASCADE · LLM

[![License](https://img.shields.io/github/license/liuxinlongwa-hue/aicnc-studio?color=blue)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](backend/requirements.txt)
[![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)](frontend/package.json)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.168-009688?logo=fastapi&logoColor=white)](backend/app/main.py)
[![Three.js](https://img.shields.io/badge/Three.js-r170-black?logo=three.js&logoColor=white)](frontend/package.json)

[简体中文](README.md) | [English](README_EN.md)

[界面预览](#界面预览) · [快速启动](#快速启动) · [AI 能力](#ai-能力) · [测试](#测试) · [许可](#许可)

</div>

![智铣工坊主界面](docs/screenshots/01-modeling.png)

**智铣工坊（AICNC）** 是一个本地运行的三轴 CNC 编程与工艺审查 Web 应用：说大白话建模、导入图纸/STEP/STL、
自动排工艺与刀路、3D 实时切削仿真、逐行 G 代码安检，最后导出可直接上机的 `.nc` 程序与装夹作业单。
主要面向 **三菱 M60/M70（无刀库）**、**三菱 M80 ATC**、**FluidNC 桌面机**，默认以 **A3 钢（Q235）** 钻铣为例。

## 界面预览

| ① 建模与雕刻 | ② 机床与毛坯 |
| --- | --- |
| ![建模与雕刻](docs/screenshots/01-modeling.png) | ![机床与毛坯](docs/screenshots/02-machine-stock.png) |
| **③ 工艺与刀路** | **④ 3D 仿真与体检** |
| ![工艺与刀路](docs/screenshots/03-process-toolpath.png) | ![3D 仿真与体检](docs/screenshots/04-simulation.png) |
| **⑤ G 代码导出与装夹作业单** | |
| ![G 代码导出](docs/screenshots/05-export-gcode.png) | |

## 核心特点

- **五步向导**：建模与雕刻 → 机床与毛坯 → 工艺与刀路 → 仿真与体检 → G 代码导出
- **大白话 AI 建模**：自然语言 → 确定性几何内核（不是让模型手算坐标）
  - 正多边形 / 星形 / 圆弧槽 / S 形弯曲槽 / 阵列 / 镜像
  - **贯通槽**：说「沿 X 轴从最左到最右」→ 生成两端开口、横贯整件的 `span_axis` 槽；「三个槽」自动沿 Y 等距铺开
  - **改全部参数**：AI 能改孔径、孔深、长宽、坐标、倒角/圆角，也能改转速/进给/切深/步距/刀路策略/冷却/刀补（`override` 层），并基于当前工序值对话修改
  - **主动澄清**：指令有歧义时会先提问给选项，而不是瞎猜
  - **防“模型复原”**：整份 part 重吐时保护已有夹具、毛坯模式、局部倒角、草图与特征；没让删的特征不会被静默删掉
  - **思考深度默认高**：DeepSeek `reasoning_effort` 默认 `high`，可在 AI 设置中改
  - **AI 安全门槛**：默认不再自动应用 AI 修改；删除、超范围转速、大幅修改参数会升级为“高风险”并要求确认
  - **多步自主 Agent（Beta）**：计划→修改→CAM 安检复核→再修正，最多 5 轮；只给候选方案，必须点“应用方案”
- **进给全面可调**：Step3 每道工序可改 进给 F / 下刀 Fz / 斜插 Framp / 最大进给上限 Fmax / 步距 ae；AI 一键按机床主轴、冷却、材料、刀综合推荐
- **全局 AI 助手**：任意步骤顶栏点「全局 AI」，一句话改机床/材料/后处理开关/工艺参数（候选方案，需手动应用）；聊天框输 @ 可选刀具（可多把）或特征
- **更多控制器方言**：Mitsubishi M60/M70、Mitsubishi ATC、FluidNC、FANUC 0i-MF、GRBL 1.1、**新代 Syntec 6M、Haas VF-2、LinuxCNC、Mach3、Siemens 840D(ISO)**；GRBL/FluidNC/Siemens 自动展开固定循环并禁用 G41/G43/M06
- **3D 曲面加工（Beta）**：导入 STL/STEP 网格后可做 ① 等高开粗 ② 水线（等高）精加工 ③ 平行精加工；新手有「一键推荐：先开粗 → 等高精加工」和逐项白话解释
- **Haas G187 平滑 + 攻丝前倒角**：Haas 开启高速平滑自动用 G187 P3 E0.02；带螺纹的孔自动加倒角再攻丝；默认刀库补 M4~M12 底孔钻头
- **后处理白话说明**：Step5 内置 G 代码小白解读面板，说明 G54/G90/S/F/M03 与换刀方式
- **3D 实体建模**：圆孔 / 型腔 / 槽 / 凸台 / 外轮廓 / 倒角 / 圆角 / 文字 / 图片雕刻；2D 参数化草图与尺寸约束
- **完整 CAM**：选刀、转速进给、螺旋镗孔、啄钻、摆线铣槽、型腔环切、切向圆弧进退刀、防接刀纹精修、G41/G42 刀补
- **逐行 G 代码安检**：行程、G00 防撞、主轴启停、三菱 M60 小数点、G41/G42 配对、夹具禁区、控制器不支持的指令
- **3D 切削仿真**：连续高度场（Dexel）材料去除、DRO、逐段回放、过切/残留热力体检
- **STEP / STL 导入**：OpenCASCADE B-Rep 解析孔/型腔/轮廓并提取真实三角网格
  - 大型 STL 用**顶点聚类简化**保持连续表面，不再出现“花哨、很乱”的随机三角面
  - 3D 打印薄件保留真实厚度（不再强制抬到 5mm）
  - 新增 Ø3.6 / Ø3.4 / Ø2.5 小孔钻头，3D 打印件的小孔可正常排刀
- **雕刻**：中英文单线字体、骨架化中文、768px 矢量线稿、OpenCV 轮廓 + Chaikin 平滑、高分辨率 3D 浮雕
- **多模型 AI 对接**：DeepSeek、OpenAI、通义千问、智谱、本地 Ollama、任意 OpenAI 兼容服务；无 Key 时走离线兜底
- **无刀库友好**：按刀拆分 .nc（每把重对 Z0）、单文件 M00 暂停、ATC 自动换刀；还能生成翻面、试走、软爪治具
- **刀柄 / 夹头防撞 + 灵活机床**：自动校验刀具悬伸/刃长/刀柄直径是否够加工深度；自定义机床支持新增、编辑、删除

## 快速启动

### macOS

```bash
chmod +x start_mac.sh
./start_mac.sh
```

### Windows

双击运行 `start_win.bat`。浏览器打开 `http://127.0.0.1:5173`。

首次手动安装依赖（macOS 示例）：

```bash
cd backend && python -m venv .venv && .venv/bin/python -m pip install -r requirements.txt
cd ../frontend && pnpm install
```

> `backend/requirements.lock` 是 macOS / Python 3.12 验证环境的冻结版本；跨平台首次安装请用 `requirements.txt`。

## AI 配置

复制 `backend/.env.example` 为 `backend/.env`，填写：

```env
AI_PROVIDER=deepseek
AI_BASE_URL=https://api.deepseek.com
AI_API_KEY=sk-...
AI_MODEL=deepseek-flash
AI_REASONING_EFFORT=high
```

- 前端留空 API Key 时，只有 **provider 相同且 base_url 与服务端同源** 才会复用服务端 Key，防止 Key 外发。
- CORS 默认只允许 `http://127.0.0.1:5173` 与 `http://localhost:5173`；可用 `CORS_ALLOW_ORIGINS` 逗号分隔追加。
- 后端只应监听 `127.0.0.1:8000`，**不要暴露公网**。`backend/.env` 已被 `.gitignore` 忽略。

## 测试

```bash
# 后端全量单测（unittest）
cd backend && .venv/bin/python -m unittest discover -s tests -v

# 前端类型检查 + 生产构建
cd frontend && pnpm test && ./node_modules/.bin/tsc --noEmit && ./node_modules/.bin/vite build
```

仓库自带 [GitHub Actions CI](.github/workflows/ci.yml)：push/PR 时自动跑后端 unittest 与前端 tsc / Vitest / build。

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
docs/                           截图、架构说明
```

## 相关文档

- [AI 控制架构](docs/AI_ARCHITECTURE.md)
- [贡献指南](CONTRIBUTING.md) · [安全政策](SECURITY.md) · [行为准则](CODE_OF_CONDUCT.md)

## 许可

本项目以 [MIT License](LICENSE) 开源。

**关键词 / Keywords**：三轴 CNC、CNC 编程、AI CAM、AI 建模、G 代码生成、刀路、切削仿真、雕刻、STEP、STL、OpenCASCADE、CadQuery、三菱 M60 M70、FluidNC、FastAPI、React、Three.js、3-axis CNC, CNC programming, CAM, G-code, toolpath, CNC simulation, engraving, STEP, STL, AI agent, LLM.
