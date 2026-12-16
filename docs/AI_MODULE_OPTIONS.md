# 可直接移植的 AI 模块/开源项目调研（2026-12）

结论先说：**没有可直接、无损移植到 AICNC 的“成熟 AI 模块”。** 最有用的是借鉴 MillBill 的
“几何反馈闭环”以及 NumCraft 的多智能体分工；工程框架可考虑 PydanticAI（本项目的 Pydantic 栈）。
直接整包搬进来不会解决“中文语义 → 精确几何 → CAM → 安检”的本地语义问题。

| 项目 | 星/许可/活跃 | 内容 | 能否直接用 |
|---|---|---|---|
| [kulibinai/MillBill](https://github.com/kulibinai/MillBill)（[论文](https://arxiv.org/abs/2611.22565)） | 19★ · MIT · 2026-11 活跃 | 用本地开源 LLM 改工艺计划；几何测试台写刀路、模拟材料去除并返回表面偏差，模型**从不写坐标/G-code**；支持 indexed 3-axis 多装夹 | 设计最接近我们，但依赖 FreeCAD（freecadcmd）、AAGNet 特征识别；不能直接用于我们的纯 Python/OCP 栈。只能移植理念 |
| [hanshiyingbing/numcraft](https://github.com/hanshiyingbing/numcraft) | 28★ · MIT · 2026-03 活跃 | LangGraph 1.0 五智能体（工艺/刀具/路径/G代码/安全），FANUC 生成，Python 3.12 | 可以借角色拆分与 prompt；实际代码基于 LangGraph，且只做 2.5D 简单特征；不能直接替换我们的确定性 CAM |
| [jmwright/cadquery-llm-skill](https://github.com/jmwright/cadquery-llm-skill) | 14★ · Apache-2.0 | 教 LLM 写 CadQuery/BRep 的 skill | 是 prompt/skill 资料，可借鉴，不是运行时 agent |
| [Query2CAD](https://arxiv.org/abs/2406.00144) | 研究代码（Zenodo）| LLM 生成 CADQuery 宏、几何反馈 | 学术原型，无维护；只适合看思路 |
| [PydanticAI](https://ai.pydantic.dev/) / [OpenAI Agents SDK](https://openai.github.io/openai-agents-python/) | 成熟框架 · 主流许可 | typed tools / structured output / handoff / guardrails / state | **推荐作为以后 typed agent 的外壳**，不解决 CAM 语义 |
| [LangGraph](https://docs.langchain.com/oss/python/langgraph/overview) | 主流 | 图状态机、checkpoint、human-in-the-loop | 适合长流程编排；对当前单轮 JSON + 引擎反馈是重依赖 |

## 我们应该借鉴什么

1. **MillBill 的“geometric feedback”**：我们这一轮 `/api/ai/agent-plan` 已按它的闭环思路实现：
   Agent 每轮 → 执行 operations → 跑真实 cam_engine + gcode_linter → 把 error 发回去再修。下一步可以接我们的
   前端 Dexel 仿真/偏差审计结果作为 feedback（现在只接 lint 错误）。
2. **NumCraft 的角色分离**：把 Agent prompt 拆成工艺规划 / 选刀 / 参数 / 安全四段角色，仍由我们的确定性
   内核负责几何与刀路；只有大方向采用多 sub-agent。
3. **PydanticAI 的 typed tool schema**：后续可把 `operations`/`overrides` 定义成 PydanticAI 工具；
   但这只是工程壳，核心还是我们的 `cad_compiler` / `cam_engine` / `gcode_linter`。

## 不建议直接整包移植的原因

- **数据模型不匹配**：MillBill 以 B-Rep + FreeCAD 为先，我们用 PartModel/FeatureItem（2.5D + mesh heightfield）。
- **环境依赖冲突**：MillBill 需要 FreeCAD/AAGNet；我们的环境是 OCP/CadQuery（cadquery-ocp，无 FreeCAD）。
- **质量/维护**：两个 CNC 项目都是几十 star 的研究/个人项目（2026 年底仍活跃但小），直接当核心依赖风险高。
- **安全责任**：G-code 是否正确必须由我们的确定性 linter/仿真兜底；不能把输出交回 LLM 臆断。

**建议**：继续保持“我们自己的确定性内核 + 结构化 AI 协议 + 多步 Agent”的架构；
用 PydanticAI 做可选的外层 typed tool 改造；把 MillBill/NumCraft 当作设计参考，不复制代码。
