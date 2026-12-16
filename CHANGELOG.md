# Changelog

## v0.2.0 — 2026-12-17

### 接受审阅后的安全加固
- 服务端 `.env` AI Key 仅对同源 base_url 生效；CORS 收紧为本机 Vite 允许列表
- `/api/export-zip` 增加后端 `can_export` 门禁（409）
- 材料白名单补齐 11 种；修复 `DEFAULT_BLANK_PART` 未导入的 NameError
- CadQuery 导出改为绝对坐标基础重建脚本并明确 warnings；更新 README、.env.example、requirements.lock

### AI 理解与鲁棒性
- 新增 **贯通槽 span_axis**（沿 X/最左→最右 → 两端开口、横贯整件）
- 多槽等距铺开 `pattern.spread`；X/Y 轴约定写入系统提示词
- 防“模型复原”：整份 part 重建保留夹具/毛坯/圆角/草纸/网格；未要求删除的既有特征自动补回
- 离线兜底保留现有状态，不再从零构造 PartModel
- AI 审查支持 `target_scope='override'`：修改转速/进给/切深/步距/刀路策略/冷却/刀补/换刀等全部工艺参数
- 审查上下文加入 current_operations 与 current_overrides；歧义时主动提问
- DeepSeek `reasoning_effort` 默认 **high**（AI 设置中可调）
- 新增 duplicate_feature / array_feature / mirror_feature 原子操作；`update_feature` 支持所有特征几何字段

### 导入 / 仿真 / 雕刻
- STL 大网格改为顶点聚类简化（不再逐三角随机抽样造成“花哨乱面”）
- STL / STEP 薄件保留真实厚度；3D 打印常见小孔钻头 Ø3.6 / Ø3.4 / Ø2.5 加入默认刀库
- 雕刻：768px 线稿采样、Chaikin 平滑、更多轮廓细节、更高分辨率 3D 浮雕
- 上传：拖拽文件、上传进度文案、文件大小限制、可见错误提示
- localStorage 大网格保存阈值提升，避免刷新后网格丢失

### 仓库专业化
- MIT License、双语文档 README.md / README_EN.md、5 张产品截图
- CONTRIBUTING / SECURITY / CODE_OF_CONDUCT、Issue & PR 模板
- 仓库 topics / description 关键词覆盖

## v0.1.0 — 接手基线（2026-12-17）
- 初始接手审阅；17 项后端回归测试基线
