<div align="center">

# 智铣工坊 · AICNC Studio

**面向新手与工程师的 AI 三轴 CNC 建模、CAM 刀路规划与工艺安检系统**

FastAPI · React 18 · Three.js · OpenCASCADE · CadQuery · LLM

[![License](https://img.shields.io/github/license/liuxinlongwa-hue/aicnc-studio?color=blue)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](backend/requirements.txt)
[![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)](frontend/package.json)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.168-009688?logo=fastapi&logoColor=white)](backend/app/main.py)
[![Three.js](https://img.shields.io/badge/Three.js-r170-black?logo=three.js&logoColor=white)](frontend/package.json)

[简体中文](README.md) | [English](README_EN.md)

[界面预览](#界面预览) · [核心功能](#核心功能) · [AI 能力与安全护栏](#ai-能力与安全护栏) · [快速启动](#快速启动) · [测试](#测试) · [许可](#许可)

</div>

![智铣工坊主界面](docs/screenshots/01-modeling.png)

**智铣工坊（AICNC Studio）** 是一个本地优先（Local-First）的三轴 CNC 建模、CAM 刀路生成与上机安全审查桌面级 Web 应用：
支持用**大白话自然语言建模**、**2D 参数化草图约束**或**导入 DXF / STEP / STL**，自动完成选刀、工艺排序、刀路规划、**Dexel 3D 实时切削仿真**与**逐行 G 代码安检**，最终一键导出可直接上机的 `.nc` 程序包与**上机装夹对刀作业单**。

原生适配 **三菱 M60/M70（无刀库）**、**三菱 M80 ATC**、**FluidNC 桌面机**、**Haas VF-2**、**FANUC 0i-MF**、**新代 Syntec 6M**、**GRBL 1.1**、**LinuxCNC**、**Mach3** 与 **Siemens 840D (ISO)**，默认支持 **6061 铝合金 / A3 钢（Q235）/ 45# 钢 / 304 不锈钢 / 黄铜 / POM** 等材料线速与刀具匹配。

---

## 界面预览

| ① 大白话 AI 建模与 3D 实体 | ② 机床、材料与毛坯零点 |
| --- | --- |
| ![建模与雕刻](docs/screenshots/01-modeling.png) | ![机床与毛坯](docs/screenshots/02-machine-stock.png) |
| **③ 自动工艺排序与 3D 刀路** | **④ Dexel 3D 切削仿真与逐项体检** |
| ![工艺与刀路](docs/screenshots/03-process-toolpath.png) | ![3D 仿真与体检](docs/screenshots/04-simulation.png) |
| **⑤ 装夹作业单与语法高亮 G 代码导出** | **⑥ AI 主动工程追问与正反面孔口倒角** |
| ![G 代码导出](docs/screenshots/05-export-gcode.png) | ![AI 主动追问与底面倒角](docs/screenshots/06-ai-clarify-bottom-chamfer.png) |

---

## 核心功能

### 1. 工业级深色工作台与五步向导
- **深石墨工作站顶栏**：集成 `文件` 菜单（新建空白工程 / 打开与保存工程 / 导出 `.STEP`）、撤销重做（`Ctrl/Cmd+Z/Y`）、五步阶段状态灯（绿/黄/红实时联动）、`刀库`、`AI` 菜单（AI 设置 / 全局 AI 助手 / 多步自主 Agent）与左侧可收折 `工程浏览器`。
- **五步闭环流程**：`① 建模与雕刻` → `② 机床与毛坯` → `③ 工艺与刀路` → `④ 仿真与体检` → `⑤ G 代码导出`。

### 2. 参数化 3D 建模、2D 草图与导入导出
- **丰富几何特征**：通孔 / 盲孔 / 公制螺纹孔（M3–M12 自动配底孔 + 倒角 + 攻丝或桌面机螺纹铣削）、圆角型腔、直槽 / 贯通槽（`span_axis`）/ 圆弧槽 / S 形弯曲槽、正多边形 / 星形、凸台、抽壳（Shell）、旋转（Revolve）、扫掠（Sweep）、放样（Loft）及自由异形轮廓。
- **正反面（双面）孔口倒角**：通孔支持正面（`chamfer` / `top_fillet`）与反面底口（`bottom_chamfer` / `bottom_fillet`）独立或同步倒 45° 斜角 C / 圆弧倒圆角 R；Three.js 实时领圈、OpenCASCADE B-Rep 实体与 STEP 导出同步生效，并在 CAM 工序与作业单中自动提示 OP2 翻面加工。
- **2D 参数化草图画板**：支持在顶面、任意 Z 高度基准面或侧面建草图，内置水平/竖直/平行/垂直/等长/同心/重合/相切几何约束与求解器，以及 **DXF 导入/导出**。
- **OpenCASCADE B-Rep 实体内核 & CadQuery 导出**：一键运行后端 B-Rep 实体体检与三角化叠加核对；支持导入 **STEP / STL**（大图自动顶点聚类简化、保留 3D 打印薄件真实厚度、补齐 Ø2.5 / Ø3.4 / Ø3.6 小孔钻头）并支持 **3D 曲面开粗 / 等高水线精加工 / 平行精加工（Beta）**。
- **雕刻与 V-Carve 变深雕刻**：支持单线工程字体、骨架化汉字、768px 矢量线稿提取、Chaikin 平滑、高分辨率浮雕以及基于距离场的 V 型刀尖角收尖立体雕刻（`/api/engrave/vcarve`）。

### 3. 完整 CAM 刀路规划与残料追踪
- **智能工艺排序与刀具匹配**：按刀分组减少换刀，自动校验刃长、悬伸与刀柄直径防撞；支持 **啄钻 / 螺旋镗孔**、**自适应摆线清腔（`adaptive`）**、**摆线铣槽（`trochoidal`）**、**切向圆弧进退刀**、**防接刀纹全刃精修**、**弹簧光刀** 与 **G41/G42 刀具半径补偿**。
- **跨工序 IPW 毛坯残料追踪**：实时追踪已切削毛坯包络，识别型腔拐角未切残料面积并推荐更小直径立铣刀二次清角。
- **Leads & Linking 统一连接管线**：清理冗余零长度段，并在无夹具障碍时自动降低同工序内抬刀高度至 `clear_z`，大幅减少空走刀。
- **全面可调切削参数**：支持「保守安全 / 标准车间 / 高效生产」三档风格、每道工序独立覆盖（`S` / `F` / `Fz` / `Framp` / `Fmax` / `ap` / `ae` / 冷却 / 刀补），以及 **AI 一键按机床主轴+冷却+材料+刀具综合推算进给**。

### 4. Dexel 3D 实时切削仿真与逐行 G 代码安检
- **连续高度场（Dexel）仿真**：在 Web Worker / 本地加速下实时切削毛坯，展示 3D 刀柄+刀具装配体走刀动画、近期尾迹、未切预览、实时三轴坐标 **DRO**，以及 **过切 / 残留热力体检**。
- **逐行状态机 G 代码安检**：严格检查三轴行程、内部 `G00` 快移防撞、主轴启停与转向、夹具虎钳禁区三维碰撞、三菱 M60 小数点规范、`G41/G42` 配对、通孔切穿深度以及各控制器禁用指令（如 GRBL/FluidNC 展开固定循环并禁用 `G41/G43/M06`）。

### 5. 多控制器后处理与装夹作业单
- **10 种控制器方言**：Mitsubishi M60/M70、Mitsubishi M80 ATC、FluidNC、Haas VF-2（支持 `G187 P3 E0.02` 高速平滑）、FANUC 0i-MF、新代 Syntec 6M、GRBL 1.1、LinuxCNC、Mach3、Siemens 840D (ISO)。
- **无刀库友好输出**：支持按刀拆分 `.nc`（每把刀重对 Z0）、单文件 `M00` 停刀换刀、ATC 自动换刀；自动附带 **G54 对刀作业单**、装刀顺序表、**00 边界试走程序**、**OP2 翻面程序**、**软爪治具程序** 以及内置 **新手 G 代码小白解读面板**。

---

## AI 能力与安全护栏

1. **增量 DSL + 参数化编译器（不让 LLM 手算坐标）**：优先输出极简增量 `dsl_ops` 与原子操作 `operations`，由后端确定性几何内核精确编译多边形、阵列、圆弧槽、S 形槽与父子特征联动（`parent_id`），彻底避免大模型算错三角函数或输出截断。
2. **AI 主动工程追问（绝不瞎猜）**：遇到缺失关键尺寸/倒角规格（`C`/`R`）、未知通孔/盲孔深度、孔边距基准歧义、或 **盲孔却要求正反面倒角** 等物理冲突时，主动弹出 **2–4 个工程可点选卡片**（附推荐项与工艺解释），点一下即可执行；若说「你定 / 按默认」则直接按推荐执行。
3. **言行一致守门员 & 严格自检**：返回结果前交叉核验「AI 摘要 + 用户原话」与实际几何模型（补齐正反面通孔倒角、螺纹底孔、方阵孔位、多边形顶点），并逐项自检；任何漏项直接拦截提示，绝不给出虚假的「自检通过」。
4. **防“模型复原”回归保护**：整份零件重吐时自动保留已有夹具、毛坯模式、局部倒角、草图与未要求删除的特征。
5. **全局 AI 助手 & 多步自主 Agent（Beta）**：顶栏随时呼出「全局 AI」，支持在聊天框输入 `@` 精准引用刀具、机床、材料或特征；多步 Agent 可自主执行「规划 → 修改 → CAM 安检复核 → 修复」（最多 5 轮），所有高风险修改均给出候选方案并由用户确认后应用。
6. **多模型对接 + 离线规则兜底**：支持 DeepSeek（默认 `reasoning_effort=high`）、OpenAI、通义千问、智谱、本地 Ollama 及任意 OpenAI 兼容接口；无 Key 时自动降级至确定性规则解析。

---

## 快速启动

### macOS

```bash
chmod +x start_mac.sh
./start_mac.sh
```

### Windows

双击运行 `start_win.bat`。服务就绪后浏览器打开 `http://127.0.0.1:5173`。

首次手动安装依赖（macOS / Linux 示例）：

```bash
cd backend && python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt
cd ../frontend && pnpm install
```

> `backend/requirements.lock` 为 macOS / Python 3.12 验证环境的锁定版本；跨平台首次安装请使用 `requirements.txt`。

## AI 配置

复制 `backend/.env.example` 为 `backend/.env`，填写配置：

```env
AI_PROVIDER=deepseek
AI_BASE_URL=https://api.deepseek.com
AI_API_KEY=sk-...
AI_MODEL=deepseek-flash
AI_REASONING_EFFORT=high
```

- 前端留空 API Key 时，仅在 **provider 相同且 base_url 与服务端同源** 时复用服务端 Key，防止密钥意外外发。
- CORS 默认仅允许 `http://127.0.0.1:5173` 与 `http://localhost:5173`（可用 `CORS_ALLOW_ORIGINS` 逗号分隔追加）。
- 后端默认仅绑定 `127.0.0.1:8000`，**请勿直接暴露至公网**。`backend/.env` 已由 `.gitignore` 忽略。

## 测试

```bash
# 后端全量单元测试（240 条）
cd backend && .venv/bin/python -m unittest discover -s tests -v

# 前端类型检查 + Vitest 单元测试（32 文件 / 124 条）+ 生产构建
cd frontend && ./node_modules/.bin/tsc --noEmit && pnpm test && ./node_modules/.bin/vite build
```

仓库已配置 [GitHub Actions CI](.github/workflows/ci.yml)，每次 `push` / `PR` 自动运行完整后端 `unittest` 与前端 `tsc` / `Vitest` / `vite build`。

## 目录结构

```
backend/app/main.py                FastAPI 路由入口（/api/plan 主链路、/api/ai/*、/api/export/*）
backend/app/models/schemas.py      Pydantic 数据契约（PartModel / FeatureItem / PlanResponse）
backend/app/services/
  ├── ai_service / ai_dsl / cad_compiler / ai_geometry_guard / ai_rules_fallback / ai_offline_fallback
  ├── agent_service / global_assistant / global_actions / ai_param_optimizer / ai_sketch_ops
  ├── cam_engine / cam_basic_ops / cam_pocket_ops / cam_finish_ops / cam_tooling / cam_ipw / cam_linking
  ├── post_processor / dialect / gcode_linter / surface_toolpath / engraving / vcarve
  └── solid_kernel / step_parser / sketch_solver / dxf_io / boolean_ops / feature_links / cadquery_export
backend/tests/                     unittest 回归测试（240 条）
frontend/src/App.tsx               全局状态、撤销重做、异步规划调度
frontend/src/components/           五步向导（Step1~Step5）、Viewport3D、SketchCanvas2D、AI 弹窗、刀库等
frontend/src/utils/ & workers/     Dexel 材料去除仿真、Worker 协议、倒角几何、草图与 3D 刀具模型
docs/                              界面截图、AI 架构说明、切削规范
```

## 相关文档

- [AI 控制架构](docs/AI_ARCHITECTURE.md)
- [切削参数规范](docs/CUTTING_STANDARDS.md)
- [贡献指南](CONTRIBUTING.md) · [安全政策](SECURITY.md) · [行为准则](CODE_OF_CONDUCT.md)

## 许可

本项目以 [MIT License](LICENSE) 开源。

**关键词 / Keywords**：三轴 CNC、CNC 编程、AI CAM、AI 建模、G 代码生成、刀路、切削仿真、正反面倒角、雕刻、STEP、STL、OpenCASCADE、CadQuery、三菱 M60 M70、FluidNC、Haas、FastAPI、React、Three.js、3-axis CNC, CNC programming, CAM, G-code, toolpath, CNC simulation, engraving, STEP, STL, AI agent, LLM.
