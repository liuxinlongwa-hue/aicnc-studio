# AI 控制架构与框架选型

> 2026-12-17 · 本文件解释“AI 控制建模/工艺”的边界：模型负责理解意图，确定性内核负责几何与安全。

## 结论

**没有“接上就完美”的现成框架。** AI 的不智能主要不在“agent 循环”，而在 **语义到几何的确定性翻译**：
模型可以自由说错坐标、把 X/Y 搞反、把通槽缩成中间方块，任何 agent 框架都不会自动纠正。

因此当前选择是：**OpenAI 兼容 Chat Completions + 严格 JSON 协议 + 确定性编译器/校验器**，
不引入一套重型 agent 运行时；同时保留以后接 PydanticAI（类型安全的 tool/structured output）
或 LangGraph（多步有状态流程）的接口边界。

## 当前 AI → 系统 的控制协议

```
用户自然语言 / 选中的 3D 几何
        ↓
ai_service（LLM，默认 reasoning_effort=high）
        ↓  严格 JSON（json_object）
TextToCAD: operations[]  → cad_compiler.compile_parametric_spec / apply_atomic_operations
                           → _sanitize_ai_part / verify_and_repair_part_consistency
Review:    patches[]      → feature / part / add_feature / delete_feature / override
        ↓
PartModel + OperationOverride → cam_engine → post_processor → gcode_linter
```

### 建模原子操作（`build_part_from_prompt` → operations）

| op | 作用 |
|---|---|
| `add_parametric` | 按参数化 spec 添加孔/槽/多边形/星形/弧形槽/弯曲槽（带 pattern） |
| `replace_by_type` | 替换同类旧特征，避免重复叠加 |
| `update_feature` | 改尺寸、坐标、深度、倒角、圆角、螺纹、刀路参数等 |
| `delete_feature` | 按 id/name/type 删除特征 |
| `set_part_edges` | 外圆角、角部 R、顶边圆角、顶边倒角 |
| `set_part_dimensions` | 改长宽厚/材料，同时保留毛坯模式 |
| `duplicate_feature` / `array_feature` / `mirror_feature` | 复制、线性阵列、镜像已有特征 |

**贯通槽**：slot spec 可带 `span_axis: "x"|"y"`。编译器会：

1. 用“超长跑道槽”生成圆头轮廓并裁剪到工件边界（两端真正开口，而非居中短矩形）；
2. 给出贯穿中心线（`engrave_strokes`），CAM 按槽宽左右偏置分层铣削；
3. 强制 `slot_strategy="linear_ramp"`，避免摆线策略忽略方向；
4. `_sanitize_ai_part` 对 `span_axis` 槽不做边界夹紧；前端视口只留 0.05mm 防三角化退化。

**多槽等距**：`pattern: {kind:"linear", count:3, angle_deg:90, spread:true, margin:8}`，
`_expand_pattern_positions` 自动沿垂直方向铺满。所有 prompt 都写明 X/Y 方向约定，防止轴混淆。

### 工艺参数（review 的 `target_scope='override'`）

合法字段：`tool_id, rpm, feed_xy, feed_z, step_down, step_over, hole_strategy, cut_direction,
slot_strategy, anti_witness_mark, spring_pass, use_cutter_comp, spindle_direction, coolant`。

- LLM 上下文里现在包含 `current_operations`（每道工序的当前转速/进给/切深/步距等），
  能“在现状上改”而不是从零猜。
- `current_overrides` 也在上下文里。
- 前端应用补丁时把 override 写入 App 的 `overrides` 状态，随后 150ms 防抖自动重算 plan。
- 未指定的参数不会动；没有选定特征时，prompt 要求 AI 先提问而不是乱改。

## 成熟框架对比（2026-12 检索）

| 方案 | 擅长 | 对本项目的价值 / 代价 |
|---|---|---|
| **OpenAI Agents SDK** | Agent/tools/handoffs/guardrails/structured outputs；官方维护 | 适合多轮 tool calling 与 handoff；仍需要自己实现 CAD 语义/校验 |
| **PydanticAI** | 类型安全依赖注入、结构化输出、工具 schema 校验（Pydantic 生态） | 与本项目 Pydantic 模型最契合，后续可作为 typed agent 层 |
| **LangGraph / LangChain** | 图状态机、checkpoint、human-in-the-loop、长流程编排 | 功能全但抽象重、依赖多；对“轴方向/贯槽几何”没有帮助 |
| **自研 JSON 协议（当前）** | 零新依赖、输出可直接 pydantic 校验、可单元测试、可离线兜底 | 无内置多步 planning；已由确定性编译器和一致性守门员补足 |

参考：OpenAI Agents SDK 文档 <https://openai.github.io/openai-agents-python/> ，
LangGraph 文档 <https://docs.langchain.com/oss/python/langgraph/overview> ，
PydanticAI 文档 <https://ai.pydantic.dev/> ，
2026 框架对比 <https://www.promptise.com/guides/view/python-ai-agent-frameworks-compared> 。

**当前决定**：先把“语义 → 参数化几何 → 确定性校验 → 人工确认”这条最关键链路做对。
等出现真正的多步自主规划需求（例如连续自动修全流程）时，再引入 PydanticAI 作为 typed agent 层，
而不是现在为了“用框架”而引入。

## 鲁棒性边界 / 已知限制

- LLM 的 JSON 仍可能不合格式；所有字段会被 Pydantic 校验，`_sanitize_ai_part` 会做物理一致性修复。
- 复杂自由曲面/装配 STEP 只能提取 2.5D 可加工特征，不做五轴/曲面造型。
- 目前没有多步自动规划器（思考—调用工具—再思考循环）；仍是单轮 JSON + 确定性流水线。
- 上传目前只支持 STEP/STP/STL 与图片，尚不支持 IGES 的完整拓扑提取。


参见：[可直接移植的 AI 开源项目调研](AI_MODULE_OPTIONS.md)
