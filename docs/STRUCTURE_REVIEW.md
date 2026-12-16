# 项目结构审计（2026-12-17）

当前规模：backend 13,611 行（app + tests），frontend 23,507 行 TS/TSX，共约 3.7 万行。

## 判断

**总体分层是对的**：FastAPI 路由 → Pydantic schema → 领域服务（cad_compiler / cam_engine /
post_processor / gcode_linter / step_parser / engraving / ai_service / agent_service） → 前端
api client → React。数据只通过 Pydantic/TS 类型契约流动，没有隐式全局存储（除 localStorage），
所以后续可以渐进式拆分，不必推倒重来。

但**确实开始偏臃肿**：有 5 个超过 3000 行的核心文件、若干 500+ 行的单函数。
新手功能持续叠加时，修改一个功能要跨很多分支，回归成本高。

## 主要臃肿点

| 位置 | 行数 | 问题 |
|---|---:|---|
| `frontend/src/components/Viewport3D.tsx` | 4,782 | 渲染、拾取、仿真、标注、右键、提示、选择状态全混在单个组件 |
| `frontend/src/components/SketchCanvas2D.tsx` | 4,062 | 2D 草图工具 + 约束 + 标注 + 绘制全部一个文件 |
| `backend/app/services/ai_service.py` | 3,531 | HTTP 客户端、prompt、JSON 解析、离线正则、几何处理、特征审查看齐全部在一起 |
| `backend/app/services/cam_engine.py` | 2,890 | 最长函数 `_build_operation_toolpath` 约 1,338 行、`generate_operations_and_toolpaths` 570 行，按 op_type 巨型 if 链 |
| `frontend/src/App.tsx` | 2,470 | 全局 state（40+ useState）、撤销历史、AI 补丁应用、自动重算、快捷键、弹窗都在一起 |
| `backend/app/services/step_parser.py` | 774 | STEP 解析 / STEP 导出 / STL / mesh 简化混在一起 |

其他长函数：`_rule_based_review_and_modify` 567 行、`_execute_sketch_ops` 515 行、
`compile_parametric_spec` 355 行、`build_step_bytes_from_part` 308 行。
`backend/app/main.py` 现在已经超过 500 行并持续增加，路由也开始混。

## 建议的渐进式重构（不一次性重写）

### P0（先做“边界”不破坏行为）
1. 把 `ai_service.py` 拆成：
   - `ai_client.py`（httpx 重试、JSON 提取、provider/base_url 同源校验）
   - `prompts.py`（全部 prompt 常量）
   - `ai_text_to_cad.py` / `ai_review.py` / `ai_fallback_offline.py`
   - 行为级测试已经覆盖（47 条），拆时只移动代码、不改签名。
2. `main.py` 的 AI 路由拆到 `api/routers/ai.py`；计划路由拆到 `api/routers/plan.py`。
   保留同 path，纯粹是组织改动。

### P1
3. `cam_engine._build_operation_toolpath` 按 op_type 移进 `toolpaths/` 子模块（其依赖 add_seg 需要抽成上下文对象）。
4. `post_processor` 按 controller dialect 拆 `post/dialects/{mitsubishi,fluidnc,grbl,fanuc}.py`；
   当前用 `controller in ("fluidnc","grbl")` 的判断已经在 28 处复制，应改成语义能力 helper
   `dialect.supports_canned_cycles / force_decimal / arc_format`。
5. React 状态集中到 `useWorkspaceReducer`；`Viewport3D` 拆出 `usePicking`、`useSimulationCursor`、
   `buildStockGeometry.ts`、`buildFeatureMeshes.ts` 等纯函数模块。

### P2
6. 用 `pyproject.toml` 统一 Python 配置/格式工具（ruff），加 GitHub Actions。
7. 前端加 Vitest（至少测 aiGuard、applyPatchesToPart、demo 计算）。
8. 给 API 加响应时间预算 + 并发上限（FastAPI worker pool），避免大网格的请求阻塞另一个请求。

## 本轮的边界与取舍

为了不破坏已经通过的 47 条测试与用户流程，本轮只做**增量模块**：
`agent_service.py`、`frontend/src/utils/aiGuard.ts`、`components/AIAgentDialog.tsx`，
并新增了 3D 曲面高度场函数 `_surface_heightfield`（仍留在 cam_engine 作为一种新 op 的临时插入点）。
没有做大规模文件移动。后续要拆，按 P0→P1 顺序做、每次只搬一个文件并跑全量测试即可。
