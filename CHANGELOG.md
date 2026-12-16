# Changelog

## v0.5.8 — 2026-12-17

### 草图「拉伸为零件本体」不再覆盖已有原件
- 已有 3D 本体时隐藏「拉伸为零件本体」按钮（避免把圆形法兰外形替换成新拉的矩形/圆）
- 明确混合设计：保留「拉伸凸台」=加料（并集）与「拉伸切除」=去料（差集），并提示二者会保留原零件
- 兜底 window.confirm 提醒；重做整体外形仍可用「空白草图起步」

### 圆形外轮廓补清余料
- 圆形法兰 + 方毛坯：外轮廓增加多道同心圆向外清角，修复只切一圈导致四角残留大块毛坯
- 新增「四角是否被刀路覆盖」回归测试

### 回退禁用 contour 的判断
- 禁用的手工 contour 不再压掉自动外轮廓，保证 can_export=true 时外形确实被切出

## v0.5.7 — 2026-12-17

### 形状一致性审计：2D 草图的特征底图也按真实形状画
- 圆形凸台此前因没有 length/width 在 2D 草图完全看不见；现在按 boss_shape/diameter 画圆
- 六边形/星形/多边形型腔、圆弧槽、旋转槽、贯通槽等有 polygon_points 的特征，按真实 polygon 绘制，不再拿外接矩形
- 圆形件的 2D 倒角参考线改为圆；2D 尺寸标注显示 Ø100 而不是 X/Y

## v0.5.6 — 2026-12-17

### 2D 草图的外轮廓按 part_shape 绘制
- 原来 2D 草图背景一律画矩形，圆形法兰只看到「矩形 + 孔」；现在按 part_shape 画 圆形 / L 型 / 抱箍 / 自由异形轮廓
- 虚线画出毛坯轮廓，实线画成品外形；圆形毛坯也按圆绘制

## v0.5.5 — 2026-12-17

### 外轮廓自动补全覆盖所有形状
- 不再只限圆形/异形：矩形件只要毛坯四周有余量，也自动补「外轮廓（自动补全）」把毛坯切成成品尺寸
- 覆盖全部 part_shape：rectangular（有余量时）/ circular / l_shaped / clamp_profile / freeform
- 圆柱毛坯 + 圆形件直径一致时不空切；已有 contour 特征不重复添加
- 新增所有形状 × 有余量/无余量 的回归测试

## v0.5.4 — 2026-12-17

### 圆形 / 异形件自动补外轮廓工序
- 当 part_shape 为 circular / l_shaped / clamp_profile / freeform、有矩形毛坯、且没有 contour 特征时：自动补一道「外轮廓（自动补全）」contour_finish 工序
- 修复「圆形法兰仿真只钻了孔，矩形毛坯外圈没切」：自动按 part_shape 把外形铣出来；已有手动 contour 时不重复加

## v0.5.3 — 2026-12-17

### 凸台毛坯高度检查（解释“凸台只剩薄薄一层”）
- 新增 chk_boss_stock：凸台高度 > 毛坯顶面余量时拦截导出，并提示到第 2 步把顶面余量调到 ≥ 凸台高度
- 仿真底部 DRO 现在显示「当前特征名 · 刀路段」；Step4 说明补充“仿真=毛坯被刀路切后的样子”

## v0.5.2 — 2026-12-17

### 仿真图新手说明
- Step4 新增「看不懂刀路？30 秒看懂仿真」折叠说明：细线是刀路不是成品、粗切圈是临时形状、最后精修才走最终轮廓、中心小圆多为螺旋/斜坡下刀轨迹、当前刀路段可看底部数显

## v0.5.1 — 2026-12-17

### 进给参数更全面 + AI 一键推荐
- OperationOverride 增加 feed_ramp（斜插进给）与 max_feed_xy（最高进给上限）
- Step3 工序卡新增「下刀进给 Fz」「斜插进给 Framp」「最大进给上限 Fmax」「步距 ae」
- AI 审查 / Agent / 全局 AI 白名单同步支持；AI 一键推荐按钮按 机床主轴 + 冷却 + 材料 + 刀 综合计算

### 全局 AI 支持 @ 引用
- 全局 AI 输入框输入 @ 可选 刀具 / 特征 / 机床 / 材料（可重复 @ 多个）

### 桌面机 Ø16 刀盘飞面放行
- 0.75kW 桌面钢件飞面不再一刀切禁用 >Ø6 刀：≤Ø20 小刀盘可自动选用；Ø16 2刃刀盘按浅切轻载生成刀路

### 修正型腔“最后一步四角突然吃刀”
- 粗切环角半径与最终精修轮廓不一致：粗切环固定导 R≈0.3d，最后精修却按实际 corner_radius 走直角 → 四角突然补切一大块；现粗切环角半径按最终 R（扣刀半径/余量）对齐

## v0.5.0 — 2026-12-17

### 全局 AI 助手（任何步骤都可用）
- 顶栏新增「全局 AI」：一句大白话修改 机床 / 材料 / 后处理开关 / 工艺参数 / 跳转步骤
- 新增 /api/ai/global-command：只返回候选（machine_id / material_id / settings / overrides / goto_step），必须点「应用」

### 聊天框 @ 引用刀具与特征
- AI 聊天输入框输入 @ 弹出候选菜单：可选刀具（可多次 @ 引用多把刀）或特征
- 引用通过 mentions 传给 AI；AI 把相关特征的 preferred_tool_id 设为该刀，选刀时优先生效

### 贯通槽延伸长度可控
- OperationOverride 新增 overshoot_mm；Step3 贯通槽多一个「通槽两端延伸 (mm)」输入（留空 = 刀半径+2mm）
- AI 可用一句话 / override 设置 overshoot_mm

## v0.4.3 — 2026-12-17

### 贯通槽刀路两端超程
- 贯通槽（span_axis）刀路两端各超程「刀半径 + 2mm」：不再正好停在工件边界上，槽壁可干净导出到边界外
- 保留分层斜坡切入（ramp）与全宽平行偏置刀路

## v0.4.2 — 2026-12-17

### 修复：宽通槽中间留两道未削带
- 槽宽远大于刀径时，原刀路只走中心线 + 两侧壁各一刀（如 20mm 宽槽用 Ø4 刀，中间会留两道未削带）
- 现在按 step_over 在整槽宽度排满平行偏置刀路并蛇形往返，全宽 100% 被覆盖（新增覆盖度回归测试）

## v0.4.1 — 2026-12-17

### 工业 / 桌面参数分开校验
- 3D 曲面开粗的层高/行距放大只对工业 BT 主轴生效，小型桌面电主轴沿用保守参数
- 水线精加工层距只向下收紧，不再把桌面机切深抬到 0.2mm
- 新增跨全部机床×材料的参数合理性测试（rpm 在机床范围内、进给<快移、切深<刃长、步距<刀径）

## v0.4.0 — 2026-12-17

### 3D 曲面加工（Beta）
- 新增 3D 曲面等高开粗 surface_rough（分层扫掉毛坯余料，留精修余量）
- 新增 waterline 等高（水线）精加工 surface_waterline（marching-squares 等高轮廓）
- 导入 STL/STEP 后提供 3 种曲面策略的白话选择器 + 「一键推荐：开粗 → 等高精加工」
- AI 建模也支持 surface_rough / surface_waterline 的 shape 参数

### 后处理与攻丝
- Haas 开启高速平滑时输出 G187 P3 E0.02（结尾 G187 P1 恢复），不再误用 G05.1
- 螺纹孔自动在攻丝前加 C 角（防崩牙）
- 默认刀库补 M4~M12 标准底孔钻头，螺纹流程开箱可用

## v0.3.3 — 2026-12-17

### 安全与智能
- 新增「刀柄/夹头碰撞检查」：刀具悬伸不足或粗柄深窄槽会触发导出拦截
- 多步 Agent 现在能看到完整安检详情与刀具悬伸/刃长/刀柄直径，可自行换刀或减切深

### 机床兼容
- 后处理器方言重构为数据驱动（dialect.py），新增 Siemens 840D（ISO 模式）方言与预设

### 机床管理
- 自定义机床支持编辑（新增/编辑/删除均可），机床列表更灵活

## v0.3.2 — 2026-12-17

### 交互与界面
- 底部状态栏的机床/材料可直接点击，一键跳转到「机床与毛坯」切换
- 右侧属性面板标题条新增步骤徽标（N/5）、顶部分隔渐变与标题/副标题叠排

### 更多机床兼容
- 新增 新代 Syntec 6M、Haas VF-2、LinuxCNC 改造机、Mach3 桌面改造 四台预设与控制器方言
- 后处理器按控制器输出正确文件名标签（不再把非三菱控制器统一写成 M70）

### 仓库整洁
- 精简仓库文档：移除内部审阅/路线图草稿，仅保留架构说明与产品截图

## v0.3.1 — 2026-12-17

### 工程化
- 前端接入 Vitest，提取 applyPatchesToPart / formatPatchCompact 为独立模块，补 11 条前端单测

### AI 后处理与工艺覆盖
- 多步 Agent 支持读取/建议后处理参数（use_arcs、use_line_numbers、use_hsm_smoothing、include_flip_setup、work_rotation_deg、include_dry_run_trace、include_soft_jaw_fixture、minimize_tool_changes、cut_aggressiveness、tool_change_mode），应用方案时自动回写 UI
- OperationOverride 新增 feed_finish（精修进给）与 corner_decel_pct（拐角减速）覆盖：贯通 AI 审查/Agent 白名单与钳制、Step3 手动手动输入、前端风险门槛、白话术语说明

## v0.3.0 — 2026-12-17

### AI 安全门槛与自主 Agent
- 默认关闭 AI 自动应用（一次迁移旧默认 true）；删除特征/超机床 rpm/大幅改参数升级为高风险，需浏览器确认
- 新增 /api/ai/agent-plan 多步自主工艺 Agent：每轮执行操作→CAM/安检复核→反馈修复（最多 5 轮），只返回候选，需手动应用
- 新增 AIAgentDialog 弹窗（目标、轮数、执行轨迹、候选应用）和顶部 AI Agent 入口

### 多机床 / 3D 曲面 / 小白说明
- 新增 FANUC 0i-MF 与 GRBL 1.1 预设及控制器方言；GRBL 自动展开固定循环、禁用 G41/G43/M06
- 新增 3D 自由曲面精加工（Beta）：surface_finish + 网格高度场平行行切 + 导入页一键添加 + AI shape=surface
- Step5 增加后处理白话说明：G54/G90/S/F/M03/M08 含义、ATC/无刀库差异、6步上机流程
- 文档：项目结构审计 docs/STRUCTURE_REVIEW.md、成熟度路线图 docs/MATURITY_ROADMAP.md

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
