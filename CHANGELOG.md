# Changelog

## v0.9.128 — 2026-12-20

### 里程碑稳定版：IPW 残料追踪、统一几何权威源、AI DSL 全原语与自检零误报
- **AI 模块全面加固**：
  - `ai_dsl.py` 补齐 `add_freeform` / `add_revolve` / `add_sweep` / `add_loft` 复杂 3D 原语，策略近义词自动归一化防丢特征；
  - `self_check_part_against_prompt` 修复孔数量累加与局部特征尺寸误报。
- **非法 `machine_id` 严格拦截**：`/api/plan` 对未知 `machine_id` 返回 HTTP 400（修复 `test_cad_compiler_eval.py` 错误预设 ID `mitsubishi_m70_vmc`）。
- **IPW 毛坯残料追踪**：新增 `cam_ipw.py` 并接入 `cam_engine.py`，自动检查型腔清除率与剩余残料面积并提示二次清角。
- **前后端几何单一权威源**：后端新增 `POST /api/geometry/part-profile`（保留 MultiPolygon + 内孔），前端 `client.ts` 新增 `fetchUnifiedPartProfile` 与 `previewVCarveEngrave`。
- 清理全部旧历史 tag，仅保留本最新稳定版 tag **`v0.9.128`**。

## v0.9.127 — 2026-12-20

### 全覆盖建模与刀路矩阵端到端回归测试
- 新增 `backend/tests/test_full_machining_matrix.py`，真实跑通 `/api/plan` 全链路：
  - 普通建模：飞面铣刀盘(`face_mill`) + 钻头(`peck_drill`) + 螺旋镗(`helical_bore`) + 倒角(`chamfer_mill`) + 外轮廓清边(`contour_finish`) + 去刀痕/弹簧光刀(`finish`/`spring`)；
  - 复杂零件：常规/摆线型腔(`pocket_adaptive`) + 摆线直槽(`slot_trochoidal`) + 凸台(`boss_mill`) + 刻字(`engrave_text`)；
  - 螺纹加工：工业机三菱 M70 `M6`/`M8` 攻丝 vs 桌面机 `fluidnc_servo_750w` 自动转螺纹铣刀（严禁 `G84`）。
- 全部场景零 NaN/Inf、G 代码非空；后端 `218/218 OK`（`8.542s`），前端 `tsc` + `30 files / 121 passed` 全通过。

## v0.9.126 — 2026-12-20

### 真实 DeepSeek 多场景回归修复策略别名丢特征 + 新手大白话术语
- **真实冒烟抓出并修复线上面向 bug（`ai_dsl.py`）**：`deepseek-flash` 返回 `hole_strategy='drill'` 曾触发 Pydantic `literal_error`，导致整组 4 个安装孔被丢弃；现新增 `_norm_hole_strategy` / `_norm_slot_strategy` / `_norm_pocket_strategy` 安全归一化近义词，复测「100×60×10 铝板 + 4 孔 + 槽」**1.21s** 完整生成 5 特征、`self_check=[]`。
- **新手术语白话化（`frontend/src/data/glossary.ts`）**：新增 `vcarve_engrave`「尖角立体雕刻（自动收尖）」，用大白话解释窄处抬浅、宽处扎深的 V 型刀雕刻原理。
- 验证：后端 `215/215 OK`（`8.411s`），前端 `tsc` + `30 files / 121 passed` + `vite build` 全通过。

## v0.9.125 — 2026-12-20

### AI DSL 原语全覆盖 + 真实 DeepSeek 冒烟通过
- **`ai_dsl.py`**：补齐 `clear_document`、`add_boss`（圆/矩形）、`add_engrave_text`（对齐 `engrave_text`/`engrave_font_size` schema）、`set_part_edges`、`add_shell` 原语，同步更新 `ai_service.py` `system_prompt` 与 `test_ai_dsl.py`。
- **真实 DeepSeek 冒烟实测**：`deepseek-flash` 对“120×80×12 铝板 + 四角 Ø6 阵列 + 圆角型腔 + 刻字 AICNC”**单次 2.09s 命中 `（DSL）`**，6 个特征全部生成、`self_check=[]`。
- 核查确认 `gcode_linter.py` 已具备空刀路/断连检查、通孔切到底自检、逐行状态机与夹具三维碰撞拦截。
- 验证：后端 `214/214 OK`（`8.308s`），前端 `tsc` + `30 files / 121 passed` + `vite build` 全通过。

## v0.9.124 — 2026-12-20

### AI DSL 示例切换、去重冗余几何 helper 与集成测试
- **`ai_service.py`**：将 `system_prompt` 末尾默认输出示例从完整 `part` JSON 切换为紧凑 `dsl_ops` 示例，仅在 `freeform`/`revolve`/`sweep`/`loft`/`shell`/`engrave_text` 或清空文档时回退完整 `part`，降低输出 token 与截断/误复原概率。
- **`facePlateGeometry.ts`**：删除重复实现的 `createPolygonPathCW`，统一复用 `viewportGeometry.ts` 导出。
- 新增 `backend/tests/test_ai_dsl_integration.py` 验证 `build_part_from_prompt` 走 `dsl_ops` 时单次调用、零 schema 自修重试、保留既有特征。
- 验证：后端 `213/213 OK`（`8.703s`），前端 `tsc` + `30 files / 121 passed` + `vite build` 全通过。

## v0.9.123 — 2026-12-20

### V-Carve API、AI DSL 提示词启用与仿真 Worker 客户端封装
- **后端 `POST /api/engrave/vcarve`（`main.py`）**：暴露 V 型刀变深中轴雕刻 3D 笔画接口（含输入轮廓校验），新增端点单测。
- **AI 建模提示词（`ai_service.py`）**：明确引导模型在常规新建板料/加孔阵列/型腔/槽/改尺寸/删特征/改工艺参数时优先输出极简增量 `dsl_ops`。
- **前端 `stockSimClient.ts`**：为 `stockSim.worker.ts` 增加轻量客户端封装（`available` 探测、请求-响应 `snapshot` Promise、`onProgress` 回调与安全 `dispose`），新增 `stockSimClient.test.ts`。
- 验证：后端 `212/212 OK`（`8.267s`），前端 `tsc` + `30 files / 121 passed` + `vite build` 全通过。

## v0.9.122 — 2026-12-20

### 新架构底座接入主链路
- **CAM 出口**：`cam_engine.py` 的 `generate_operations_and_toolpaths` 出口接入 `run_linking_pipeline`（自动清理零长度冗余段并把同工序内安全抬刀降至 `clear_z`）。
- **AI 建模主链路**：`ai_service.py` 支持 LLM 返回 `dsl_ops` 时直接走 `apply_ai_dsl_ops`（跳过整份 JSON `part` 校验、保留既有特征、结构化错误写入 `self_check`），同时 100% 兼容原有 `part` / `operations` 路径。
- **雕刻模块**：`engraving.py` 新增 `generate_vcarve_engrave_strokes`，调用 `vcarve.generate_vcarve_medial_passes` 输出标准 3D `[x, y, z]` 变深 V-Carve 雕刻笔画。
- 后端全量测试增至 `211/211 OK`（`8.279s`）。

## v0.9.121 — 2026-12-20

### 面向 Fusion 360 / UG 的五大架构底座升级
- **AI 增量操作 DSL（`backend/app/services/ai_dsl.py`）**：新增 `apply_ai_dsl_ops`，支持 `create_plate` / `add_hole_pattern` / `add_pocket` / `add_slot` / `modify_feature` / `delete_feature` / `set_cam_override` 增量操作与结构化错误返回，替代整份 JSON 重吐。
- **几何内核 MultiPolygon + 内孔全支持（`surface_toolpath.py`）**：新增 `clip_poly_rect_full`，完整保留所有分块与 `interiors` 内孔（旧 `_clip_poly_rect` 保持兼容，关闭 `HANDOFF.md` §6 遗留）。
- **CAM 统一 Leads & Linking 管道（`backend/app/services/cam_linking.py`）**：收口零长度段清理（保留整圆圆弧）、同工序最小避让高度 `clear_z` 降低与快移/切削行程统计。
- **雕刻 V-Carve 变深核心（`backend/app/services/vcarve.py`）**：基于 Shapely 多级等距内缩距离场估算 V 型刀变深中轴路径（尖角自动收尖、宽处自动压深）。
- **仿真 Web Worker 底座（`frontend/src/workers/stockSim.worker.ts` + `stockSimProtocol.ts`）**：建立主线程/Worker 解耦消息协议与网格有界计算。
- 新增单测：后端 +6（`210/210 OK`，`8.416s`），前端 +1（`29 files / 120 passed`），`tsc` 与 `vite build` 全通过。

## v0.9.120 — 2026-12-20

### 第二轮模块拆分与 AST 静态检查加固
- **后端 `cam_tooling.py`**（从 `cam_engine.py` 抽离 807 行）：集中刀具选择、工步校验与切削参数计算；`cam_engine.py` 降至 3,248 行（较最初 4,220 行减重 23%）。
- **后端 `ai_sketch_ops.py`**（从 `ai_service.py` 抽离 710 行）：集中 2D 草图 AI 操作执行引擎与几何变换辅助。
- **后端 `ai_rules_fallback.py`**（从 `ai_service.py` 抽离 591 行）：集中无 Key / 离线模式下的规则式特征审查与修改兜底；`ai_service.py` 降至 2,456 行（较最初 4,472 行减重 45%）。
- 对全部 5 个新抽离模块完成 Python AST 静态符号检查（`missing=[]` 清零，补齐 `HAS_SHAPELY`/`ShapelyPolygon`/`time`/`ClarificationOption`/`ClarificationPrompt`/`_clip_polygon_to_rect`/`build_rotated_slot_polygon` 等隐藏分支导入），后端 204 条测试全通过。

## v0.9.119 — 2026-12-20

### 大文件模块化拆分与性能优化
- **前端 `viewportGeometry.ts`**（从 `Viewport3D.tsx` 抽离 384 行）：集中侧面/顶面 CSG 体积构建、工件原点偏置、圆角矩形/多边形路径与外轮廓 Shape，`Viewport3D.tsx` 降至 5,438 行。
- **后端 `surface_toolpath.py`**（从 `cam_engine.py` 抽离 206 行）：集中曲面三角网格、高度场投影、marching squares 等高线、统一 Z 分层与 `_clip_poly_rect`；等高线前插改为 `collections.deque`（O(1)），消除长轮廓 O(n²) 开销；`cam_engine.py` 降至 4,023 行。
- **后端 `ai_geometry_guard.py`**（从 `ai_service.py` 抽离 789 行）：集中正多边形推断、几何清洗 `_sanitize_ai_part`、草图同步、防复原守卫、`has_body` 自愈、特征数量解析/补齐与 prompt 自检；`ai_service.py` 降至 3,699 行。
- 所有旧导入路径保持 100% 兼容，后端 204 条（~9.1s）、前端 `tsc` + 119 条单测 + `vite build` 全通过。

## v0.9.118 — 2026-12-20

### 接手体检与综合修复
- **测试性能/内存**：`test_sketch_clipped_pocket_corner.py` 与 `test_adaptive_pocket.py` 的 `_swept_cover`/`_swept_area` 改为按 XY 去重后逐段 `buffer(..., quad_segs=12)` 再 `union_all`，消除此前单文件 >40s 且 RSS 暴涨至 4.4GB 的问题（两文件合计降至 ~0.5s）。
- **CAM 刀路**：`cam_engine.py` 的 `adaptive` 摆线 `sketch_clipped` 边界开口许可区拆分为粗切（`tool_r + wall`）与精修（`tool_r`），避免粗切啃掉精加工余量；`slot_trochoidal` 精修在 `use_arcs=False` 时改为弦高自适应折线圆角（不再退回直角方头槽）。
- **3D 高亮与拾取**：`Viewport3D.tsx` 型腔/槽底面高亮 `floorGeo` 补上 `sketch_clipped` 裁剪；多边形侧壁拾取统一走 `makeFacePlateHighlightMaterial`（`-4/-4`）并清理遗留死代码 `shrunk`；`facePlateGeometry.ts` 允许带 `corner_radius` 的 `pocket` 按圆角挖洞并统一为顺时针（CW）绕序。
- **AI 守卫与流式断连**：`_guard_rebuild_against_regression` 增加 `part_shape` 外形变化判定（同尺寸矩形改圆盘不再补回旧特征）；`/api/ai/build-from-prompt/stream` 增加断连 `finally` 取消后台任务；FastAPI 版本号同步至 `0.9.118`；修正 `HANDOFF.md` 中 CI 与测试耗时说明。

## v0.9.117 — 2026-12-20

### 型腔底面等共面高亮闪动（z-fight）
- 用户截图是 500×500 壳体型腔底面（face_pocket_*）高亮，不是顶面；该拾取板材质没有 polygonOffset，深度分辨率 0.144mm > 0.14mm 抬升 → 同深度桶 z-fight 白条闪动
- 6 处共面高亮材质统一用 makeFacePlateHighlightMaterial（-4/-4）；型腔底面拾取板按 corner_radius−0.3 圆角轮廓
- 前端 119 tests(+3)，后端 204 OK

## v0.9.116 — 2026-12-20

### 20 特征后「花里胡哨」+ 顶面白线
- 根因：改了尺寸(→600×200×20)后 _guard_rebuild_against_regression 仍把 20 个旧尺寸特征补回 → 42 特征/41 holes 重叠 → earcut 炸出 1695 三角大面积蓝黄片
- 修：尺寸变化 >0.5mm 视作整件重做，不补旧特征（同尺寸仍保护）
- 新 facePlateGeometry.ts：拾取板 holes 冲突检测（重叠/交叉/包含→跳过冲突）+ 跨边界裁剪
- 白线 = 0.14mm 高亮板与顶面 depth z-fight → 材质 polygonOffset -4/-4（亮线像素 608→0）
- 前端 116 tests，后端 204 OK

## v0.9.115 — 2026-12-20

### 「至少20个特征」只生成3个 → reasoning 吃光 token 空 content 与离线不解析数量
- 重试阶梯 high4096 → low8192 → low16384 → low32768（空 content 或 finish_reason=length 都重试）；stream meta 记录 usage/finish_reason
- _requested_feature_count 解析「至少十几个/20个特征」；在线/离线共用确定性补齐（45×58×5 3→20 特征，2D 避让、不重叠）
- self_check 加数量下限；_sanitize_ai_part 冲突孔改局部避让（不再全排到中心线）
- 后端 199 tests OK（+14）

## v0.9.114 — 2026-12-20

### 清空后 AI 建模看不到 / 草图完成又没了 → has_body 没补回 true
- 清空后 has_body=false；离线增量建模填了 features 但 has_body 仍 false → Viewport3D 不建实体；草图里看到轮廓是 sketch 参考线
- 后端 _infer_has_body / 前端 inferHasBody：有启用实体特征 → has_body=true；接进增量/相对修改/live/updatePartWithHistory/存档自愈
- 草图 AI extrude_body 支持 circle/polygon；deepseek reasoning 把 token 用完导致 content 空 → 降 reasoning_effort=low + max_tokens=8192 重试一次
- 前端 107 tests，后端 185 OK

## v0.9.113 — 2026-12-20

### AI 聊天文字挤成一团 + 清空后网格不贴坐标系
- 新增 AIChatMessageContent.tsx：正文/自检纵向 flex-col、min-w-0 break-words whitespace-pre-wrap；流式状态行状态文案上、预览下，去掉 truncate/nowrap；滚动依赖加 streamPreview
- 新增 viewportGrid.ts：has_body=false 时 grid y=-0.05（贴 XY 基准面 y=0），有实体仍用原公式；x/z 中心保持 G54 原点
- 前端 98 tests（+13），后端 174 OK

## v0.9.112 — 2026-12-20

### AI 流式建模状态行泄露原始 JSON → 只显示中文人话
- v0.9.69 流式 delta 是 json_object 原始 JSON token，被 Step1Import 直接拼进 streamPreview → 界面出现 titles":[],"datum_planes":...
- 新增 streamPreview.ts：过滤 JSON 符号/纯 ASCII token，只放行中文片段；限 90 字；完成后清空
- 新增 5 条回归；前端 85 条测试通过

## v0.9.111 — 2026-12-20

### 仿真槽圆角顶口仍有阶梯锯齿：slot_trochoidal 漏出 cavLiner 切深白名单 + liner 未贴真实顶面
- 根因 1（主因）：Viewport3D 用 featCutDepth 决定 cavLiner 显隐（d>0.25），其工序白名单只有 helical_bore / peck_drill / pocket_adaptive / slot_mill，漏了 slot_trochoidal → 槽已切深度恒 0 → wall / rim / edgeRing 永远 visible=false。v0.9.109 的 rim 其实已按 corner_radius 3.5 生成（584 顶点 / 1752 索引，槽轮廓未被裁剪），只是没显示 → 顶口仍露 dexel aaRim 阶梯锯齿。修：白名单抽到 simCavityLiner.CAVITY_LINER_OP_TYPES + computeLinerCutDepths，补 slot_trochoidal（单测锁定）
- 根因 2：cavLiner 的 rim y=0.04 / 墙顶 y=0 只对「已飞面、顶面=0」成立。没做顶面飞面时顶面还停在 stock_top_allowance（默认 1mm）→ rim 埋在 1mm 残料下面，顶口照旧锯齿。修：currentTopSurfaceY（当前 zTop 最大值，飞面后≈0 归零）→ 墙顶 / rim / edgeRing / 孔 liner 都贴到真实顶面
- 几何核对：cavLiner 轮廓 = 设计 corner_radius 3.5（非腰形 6），实际切削过渡带（aaRim 0.2545，网格 0.221）最远到 r=3.87（+0.37）< rim 外沿 4.32（余量 0.45），0.82 宽度盖得住
- 新增回归：simCavityLiner.test.ts +4（slot_trochoidal 计入切深 / 其他工序照旧 / frac 插值 / topY）；前端 80、后端 174 全过

## v0.9.110 — 2026-12-20

### 仿真长槽槽底「锯齿状绿色斑块」：state 着色刷新 + slot_trochoidal 圆角
- 根因 1（槽底绿色斑块）：`materialRemoval.carveChord` 只在「这一刀把 z 压低 >0.002」的瞬间才写 state。槽底被粗切到 -4 后，精修环 z 也是 -4 不再压低 → 不刷新 state：粗切绿(1) / 毛坯灰(0) / 精修亮绿(4) 混色成锯齿斑块。另外精修后的 lead_in 切入段 cutState=1 会把已精修面涂回粗切绿，slot_mill 的圆角弧 pass_role='corner' 也被算成粗切绿
- 根因 2（槽端锯齿/残留）：slot_trochoidal 的精修环是纯矩形、无视 corner_radius → 实际切成「圆角=刀半径」的方头槽；cavLiner 对 slot 硬用 width/2（腰形）→ 与设计轮廓/实体 CSG 差 2.5mm，槽端露残料锯齿。修：精修按 corner_radius−刀半径走真实圆弧（和 slot_mill 一致）；cavLiner 的 slot 轮廓改用 f.corner_radius
- 根因 3（槽端小尖刺）：flushDirtyRegion 的陡坡保边平滑会把过渡点 -3.63 平均到 -2.21（+1.42mm）→ 改为「只许压低」；THREE.Shape.getPoints 的重复弧端点让墙/rim 出退化三角形 → dedupeConsecutive 去重
- 新增回归：materialRemovalState.test.ts 4 条（旧代码 4/4 失败）、simCavityLiner 去重 1 条、test_slot_trochoidal_corner.py 3 条；前端 76、后端 174 全过

## v0.9.109 — 2026-12-20

### 仿真型腔侧壁锯齿：sketch_clipped 轮廓裁剪 + 顶口解析 rim 条带
- 根因 1：型腔 liner 直接用 polygon_points（sketch_clipped 的带外扩清角段，超出工件）→ 半圆型腔仿真多出一圈 U 形悬空墙；改为 clipCavityLinerContour 裁回 [0,lx]×[0,ly]，与实体 CSG 一致
- 根因 2：型腔 liner 只有竖直墙、没有圆孔那种顶口 rim → dexel aaRim 过渡带锯齿露在顶口；新增 buildCavityRimGeometry 沿轮廓外扩 0.82mm 斜接 rim（y=0.04，sketch_clipped 外扩点夹回工件边界，xray 隐藏）
- 新增 frontend/src/utils/simCavityLiner.ts + simCavityLiner.test.ts（4 条回归）；前端 71、后端 171 全过

## v0.9.108 — 2026-12-20

### 圆弧离散锯齿全链路修：弦高 ≤0.01mm 自适应采样
- 前端新增 arcSampling.ts（ARC_CHORD_TOL_MM=0.01）：圆/弧、端点帽、多边形圆角全部自适应采样（r24 圆 64→109 点）
- 后端 arc_sampling.py：_clip_poly_rect 裁剪后弧段圆拟合重采样（弦高 0.029→0.0125mm）；非 clipped polygon 型腔也统一平滑；buffer quad_segs 按半径自适应；圆角矩形/抱箍轮廓/旋转槽端帽等低分辨率源一并修
- _clip_poly_rect 支持 MultiPolygon 取最大块
- 新增 18 条回归（后端 171、前端 67 全过）

## v0.9.107 — 2026-12-20

### 自适应摆线 pocket 的超边内尖角残料修复
- pocket_strategy='adaptive' 的许可区并上「边界开口」区（工件矩形 − (工件矩形−型腔).buffer(刀半径, round)）→ 摆线行/精修环可排到边界内角
- 新增回归测试 test_clipped_circle_pocket_adaptive_strategy_residual_below_one_mm2：刀心不越界且 max(x)>49.5，残料 0.1255 mm²
- 161 条测试通过

## v0.9.106 — 2026-12-20

### sketch_clipped 型腔内尖角残料：Shapely 边界开口许可区
- 裁剪后的半圆缺口，圆弧与工件边界相交形成内尖角，刀心到该处距离不足刀半径 → 留残料
- 修：对贴边的 sketch_clipped polygon 型腔，许可区并上「工件矩形 − (工件矩形 − 型腔).buffer(刀半径, round)」→ 刀心可走到边界为止（不越界），逐环清除覆盖内尖角
- 新增回归测试 test_sketch_clipped_pocket_corner.py：残料 4.30 → 0.125 mm²；160 条测试通过

## v0.9.105 — 2026-12-19

### 统一几何内核第一步：_clip_poly_rect 改用 Shapely
- 手写 Sutherland-Hodgman → shapely Polygon.intersection(工件矩形)（后端已有 2.2.0）

## v0.9.104 — 2026-12-19

### sketch_clipped 超边特征：刀路不再走完整圆，裁到工件边界
- 之前为「越界清角」故意保留原始完整圆轮廓 → 工件只有半圆，刀路却走整圆（用户明确：不行）
- 现在 cam_engine 生成刀路前用 Sutherland-Hodgman 把 sketch_clipped 的 polygon_points 裁到 [0,lx]×[0,ly]
- 更新测试：超边轮廓刀路必须 ≤ 工件边界

## v0.9.103 — 2026-12-19

### sketch_clipped 的弧形缺口：高亮/拾取显示整个圆 → 按裁剪后轮廓
- 超边裁剪（sketch_clipped）的多边形特征，实体是裁剪后的半圆，但拾取用的 polygon_points 是未裁的原始圆 → 选中显示整个圆
- 加 clipPolygonToPartRect（Sutherland-Hodgman 裁到 [0,lx]×[0,ly]）→ floor / 整圈侧壁 / 顶口边 / 顶面挖洞都用裁剪后的轮廓

## v0.9.102 — 2026-12-19

### 底面选中后高亮镜像（洞的位置反了）
- face_bottom 的 rot 是 rotX(+90°)，会把 ShapeGeometry 的 localY 映射到 +Z（顶面 rotX(-90°) 是 -Z）→ 挖洞的底面拾取板是镜像的
- 修：face_bottom 的 fGeo 做 scale(1,-1,1) 镜像回来 → 洞位置正确

## v0.9.101 — 2026-12-19

### polygon 侧壁部分不蓝（凹多边形缩放内缩失效）→ 原轮廓 + polygonOffset
- 上版 polygon 侧壁 ribbon 用「向质心缩放 0.08」内缩 → 对凹多边形（香蕉形）部分边被推到实体里 → 只有几段显蓝
- 改：ribbon 用原轮廓，材质加 polygonOffset（-1/-1）避免 z-fighting → 整圈都选中/高亮

## v0.9.100 — 2026-12-19

### 2D 草图底部 AI 条遮挡 → 默认折叠成小按钮
- 原来「用大白话指挥 AI 自动调用全套草图工具」条 absolute bottom-3 一直展开 → 盖住右侧草图参数面板（草图直线 / 草图转 3D 的深度、凸台高…）
- 现在默认折叠为左下角「AI 草图助手（点击展开）」小按钮；展开后有「收起 ✕」

## v0.9.99 — 2026-12-19

### polygon 轮廓的型腔/槽：侧壁、顶口边也按真实轮廓 + 去贴边细线
- 上版只把顶面挖洞改成 polygon_points 真实轮廓；侧壁 ribbon / 顶口圆边仍按 length×width 矩形
- 现在 polygon 特征：floor 用 createPolygonShapeCCW 真形状；矩形内壁/角/边/槽 ribbon 全部跳过；新增 polygon 整圈侧壁 ribbon（内缩 0.08）+ 顶口整圈边 tube
- 跨边界裁剪 HX 从 sw/2-0.01 → sw/2（不然边界留 0.01mm 细条线）

## v0.9.98 — 2026-12-19

### 顶面挖洞按 polygon_points 真实弧形轮廓（之前用 length×width 矩形）
- 草图多边形（弧形缺口/任意形状）的 pocket/slot：makeFacePlateGeo 之前只用 length×width 的矩形 → 挖出来的是矩形
- 现在有 polygon_points 时用 createPolygonPathCW 的真实轮廓 → 裁剪/挖洞都是弧形

## v0.9.97 — 2026-12-19

### 跨边界缺口终于被正确挖掉（裁剪 hole，不再被顶面高亮盖住）
- v0.9.95 为躲 earcut 三角翼把跨边界孔洞直接「不挖」→ 缺口区域被顶面盖住
- 现在：跨边界孔洞用 Sutherland-Hodgman 裁到顶面矩形内 → 裁剪后的多边形照样当 hole → 既挖对洞又不出三角翼
- Node 验证：bbox 回到 22.50；缺口内 probe 0 hit、外部 1 hit

## v0.9.96 — 2026-12-19

### 热修 v0.9.95 白屏：addHoleIfInside 无限递归
- v0.9.95 全局替换 shape.holes.push(hp) 时把 addHoleIfInside 函数内部那句也换成了自调用 → 栈溢出 → 整个页面白屏
- 已把函数内部改回 shape.holes.push(hp)

## v0.9.95 — 2026-12-19

### 顶面选中出现三角翼/破面 → 跨边界的孔洞不塞进 ShapeGeometry.holes
- 根因：孔/槽跨出顶面矩形边界时 earcut 三角化炸了 → 边外冒出三角片（bbox 从 22.5 跑到 27.5）
- 修：makeFacePlateGeo 加 addHoleIfInside 过滤——只把「完全在顶面矩形内」的孔洞加入 holes；跨边界/贴边的槽不挖

## v0.9.94 — 2026-12-19

### 底面拾取板也按通孔挖洞
- 之前只把【顶面】拾取板按孔/槽挖洞，底面仍是完整矩形 → 从通孔中间往下点会命中「面：底面 (Z=-5)」
- 修：makeFacePlateGeo 增加 throughOnly → face_bottom 只挖通孔（盲孔底面/型腔底保持完整）
- 验证：底面 hit 落在孔内次数 0；点通孔中间 → 孔内圆柱壁面 / 中心孔（不再是底面）

## v0.9.93 — 2026-12-19

### 螺纹孔 3/4 圈绿线加图例（国标画法说明）
- 绿色 3/4 圈 = GB/T 4459.1 螺纹孔符号（牙顶圆 3/4 细实线圆）→ M4 螺纹底孔周围那圈就是它
- 尺寸标牌下方新增图例「3/4 圈绿线 = 螺纹孔（国标画法）」（有螺纹孔时才显示）

## v0.9.92 — 2026-12-19

### 选中内壁蓝色闪动（z-fighting）→ ribbon 往槽内缩 0.08mm
- 上版 ribbon 正好贴在实体槽壁面上 → 同位置两个面深度打架（蓝色一块块闪）
- 修：ribbon 轮廓内缩 0.08mm（rc-0.08、直壁也收 0.08）→ 不再与实体壁面共面

## v0.9.91 — 2026-12-19

### slot 内壁拼接缝 → 整圈 ribbon 一整张面
- 之前 slot 内壁 = 4 块平面壁 + 2 个半圆柱弧壁（各自独立拼接）→ 接缝明显
- 现在沿圆角矩形轮廓采样一圈、从 Z=0 向下挤出 → 一张连续 BufferGeometry ribbon（4 直段 + 4 圆角弧段，闭合）
- slot 不再生成 4 块平面壁（pocket 保持原样）；geomRef 仍是 face_pocket_wall_<id>（整圈）

## v0.9.90 — 2026-12-19

### 槽整圈顶口边改成一条连续闭环 Tube → 拼接缝消失
- 之前是 4 条直边 Tube + 4 段圆弧 Tube 各自独立 → 端点法兰对不上，出现明显锯齿缝
- 现在沿圆角矩形边界采样整圈点 → 一条 closed CatmullRom + TubeGeometry(260段, r0.35, closed=true)
- slot 不再单独建 4 条直边（只留整圈闭环）；pocket 仍用直边

## v0.9.89 — 2026-12-19

### 槽顶口圆弧「不圆」的方形缺口修掉
- 直线顶口边用了 rIn（被 hh*0.45 夹到 0.945）截断，但槽圆弧用真实 corner_radius 2.02 画 → 直线超出圆弧起点 1mm，出现方角缺口
- 改成 slot 的直线边也按 edgeTrim = min(corner_radius, hw*.99, hh*.99) = 2.02 截断 → 直线端点 = 圆弧起点，严丝合缝

## v0.9.88 — 2026-12-19

### 真·遮挡优先：点顶面不再被「型腔侧壁/孔内壁」抢走
- 根因：getHit 只按 pickPriority 排（内壁 14/16 < 顶面 52）→ 射线穿过槽口打到更远的侧壁，也会判成侧壁
- 修：顶面拾取板按孔/槽/型腔挖洞（ShapeGeometry holes）+ getHit 先按真实距离取最近，≤0.8mm 内的候选才比 priority
- 型腔侧壁合成「整圈侧壁」一个 geomRef（4 直壁 + 2 弧端壁共用 → 点任意一处 = 选中整圈）
- 型腔顶口边合成「顶口整圈边」一个 geomRef（4 直边 + 4 圆角弧边）

## v0.9.87 — 2026-12-19

### 槽圆角端的顶口边现在能选中；修壁宽浮点尾巴
- 长圆槽两端的圆角弧之前没有「顶口边」拾取体 → 点到的是「型腔侧壁」面
- 补 4 段圆角弧顶边 Tube 拾取（R=corner_radius，管径 0.35，priority 11）→ 点圆角边 = 「型腔顶边：… 前右圆边」
- 壁宽 23.599999999999998 → 23.6（四舍五入 2 位）

## v0.9.86 — 2026-12-19

### 修：点槽口边却选中「型腔内角」
- 长圆槽（slot）两端是半圆弧，没有 4 个内角；之前按 pocket 的 4 个 bounding box 角也给 slot 建了「内角」拾取柱 → 抢在槽口边前面被点中
- 现在 slot 不再建 4 个「型腔内角」拾取体（pocket 不受影响）
- 验证：槽区域 hover 到「内角」0 次、「型腔顶边」仍可 hover（4 个点）

## v0.9.85 — 2026-12-19

### 边/角点高亮变细 + 拾取范围收窄 + 所有对象 hover 变色
- 边命中管 1.8→0.5mm（孔口/型腔边 1.5→0.5、角点 2.4/2.0→0.85/0.75）→ 点窄面靠边不再直接判成边
- 选中边高亮管 1.15→0.40（孔口 torus 0.9→0.35、型腔边 1.0→0.35）；角点竖柱 1.35→0.50、顶球 2.4→1.0（未选 1.7→0.7）
- 新增 hover 变色：鼠标停留任何可拾取对象（面 / 边 / 孔内圆柱壁 / 型腔壁 / 角点…）→ 琥珀色高亮 + 原本 0.002 透明的拾取片显形 0.22；离开恢复

## v0.9.84 — 2026-12-19

### 选中面高亮留一圈 → 改为铺满整面；窄面更好点
- 6 个面拾取 plate 尺寸原来缩小了：top/bottom (lx-3, ly-3)、侧面 (lx-3, lz-2) → 改成整面 (lx, ly)/(lx, lz)
  - 选中蓝色高亮贴满整面，不再留 1~1.5mm 的边
  - 窄侧面（如 5mm 厚侧壁）以前只有中间 3mm 可点 → 现在整面都能点，不会轻易判成边
- 结合 v0.9.83：点击阈值 5→8px、孔口高亮环收窄（r+0.75→r+0.30）

## v0.9.83 — 2026-12-19

### 修：右半边按钮点不动（被右上 ViewCube 容器透明层盖住）
- 右上角 viewcube 容器（absolute right-2.5 z-10）没有 pointer-events-none → 宽屏/Retina（CSS 宽 ~1280）时它盖住「按工序分色」「过切/残留热力体检」按钮右半边
- 修：容器 pointer-events-none，仅 ViewCube 本体 pointer-events-auto（复测 1280 宽：按钮右半边可点、ViewCube 仍可点）

### 3D 点选容错
- 点击判定阈值 5px → 8px（触控板轻微的 5px 抖动会被判「拖动」→ 点了没反应）
- 孔口高亮环外径 r+0.75 → r+0.30（环太宽 → 点旁边的面时容易误选到孔）

## v0.9.82 — 2026-12-19

### 两条常驻提醒不再报黄 + 多层 dexel 倒扣体检自动运行
- chk_toolchange「无刀库手动换刀保护」status warn→ok：是「你选的换刀方式」的常驻提醒，不是缺陷
- chk_vise「通孔与虎钳防撞提醒」warn→ok：只要有通孔就会提示（常驻），改为灰色提示文字
- 第 4 步「多层 dexel 倒扣体检」进入即自动运行（part 变化后 400ms 再跑）→ 不用手动点；按钮变「重新体检」
- Playwright 实测：进第4步 2.5s 内自动出「✅ 多层 dexel 检查通过：2517 列都是单值高度场」

## v0.9.81 — 2026-12-19

### 确定性补刀建议：近满刀切槽不再只等 LLM 听话
- 之前 suggested_tools 全靠 LLM 输出（不听话就没有）
- 现在 AI 优化返回后，后端扫 warnings：若含「近满刀切槽」且 LLM 没给 suggested_tools → 自动算 Ø(0.72×槽宽) 小刀建议
  - 槽宽 4.2 → Ø3.0 4刃钢用立铣刀（只占 71%，可走摆线铣槽）
- 第3步出现「AI 建议补一把刀」+「+ 一键添加这把刀」→ 加刀 → 该槽自动 slot_trochoidal（warn→0）
- 新增测试：窄槽 4.2 + Ø4 → 必须有 suggested_tools

## v0.9.80 — 2026-12-19

### AI 推荐扩到「选刀 + 工艺策略」并可一键应用
- AI 优化返回新增 `suggested_tools`：如「槽宽4.2→建议 Ø3 4刃立铣刀走摆线铣槽」
  - 第3步 AI 结果里显示「AI 建议补一把刀」+「+ 一键添加这把刀」按钮 → 自动加刀（t号、启用）→ 重新算刀路
  - 实测：加上 Ø3 后该槽自动 slot_trochoidal，warn 1→0
- AI 的 items 现在可带 slot_strategy / hole_strategy / tool_id → 直接变成 overrides 应用（AI 能改策略/换用库里已有刀）
- 优化上下文 tools 补 id（AI 才能点名换刀）
- prompt 补 suggested_tools 与策略字段说明/示例

## v0.9.79 — 2026-12-19

### AI 参数优化的上下文补上「工序警告」warnings/status
- 之前 AI 看不到 op.messages 里的警告（近满刀切槽等）→ 只会调参数，不知道有选刀/策略问题
- 现在 context.operations[] 加 status + warnings；提示词：若警告属选刀/策略问题（换小刀、摆线铣槽），在 summary 或 reason 里直接给中文建议
- 测试：断言 optimize-params 的 LLM payload 必须含 warnings/status

## v0.9.78 — 2026-12-19

### 自动补偿说明不再报黄（warn → 普通提示）
- 「轻载主轴（0.75kW）加工 A3 钢：已自动压低切深与进给…」、飞面刀盘自动压低 ap、自动改用立铣刀轻载飞面
  → 这些都是系统已经自动处理好的说明，不再把工序/安检涂黄（status 保持 ok，文字仍留在 messages）
- 用户件 + FluidNC 750W：warn 6 → 1（只剩真警告：Ø4 接近槽宽 4.2 mm 的近满刀切槽）
- test_round3 对应断言同步更新

## v0.9.77 — 2026-12-18

### 刀路显示三项 + 仿真刀具消失防护
- 【快移线 开/关】按钮：隐藏/显示 G00 快移红线（仿真与工艺刀路视图都有）
- 【按工序分色】：每道工序一个颜色 + 工序编号 chips；鼠标悬停某编号只看该道工序的刀路
- 仿真亮度：已切 opacity 1.0；未切改浅灰 0.20（原来 0.36 太抢眼）
- 刀具消失（有时吃刀但刀具/主轴不见）防护：
  - 看门狗：viewMode=simulate 且 simCursor 有效时 toolMesh.visible 必须 true（每次动画帧检查）
  - rebuild 加 try/catch：buildRealisticToolAssembly 失败退回默认刀，不再留下空 toolGroup
  - children 为空时兜底重建

## v0.9.76 — 2026-12-18

### 刀路线显示升级 + 图例修正
- 刀路线改用 LineSegments2/LineMaterial（像素宽 2.0，快移 1.4）→ 粗线、抗锯齿；不再永远是 1px 的细线
  - LineMaterial.resolution 随 ResizeObserver 更新；depthWrite=false 防 z 冲突
- 圆弧细分：固定 18/rad、上限64 → 弦差自适应（弦高 ≤1.5µm，最多256步）→ 大圆弧不再折线
- 非仿真（工艺与刀路）图例改为正确配色：切削蓝 / 螺旋青 / 下刀橙 / 雕刻紫 / 快移红
  （以前错用仿真色 已切绿 / 未切灰）

## v0.9.75 — 2026-12-18

### 机床列表整理：默认折叠 + 搜索 + 可隐藏内置机床
- 默认只显示「当前机床」；其余收进「展开其他机床（N 台）」按钮（以前 11 台平铺很乱）
- 加「搜索机床（名称/型号）」输入框，边打边过滤
- 每台（非当前）机床加 EyeOff「从列表里隐藏（可恢复）」→ localStorage（aicnc_hidden_machines_v1）持久化
  - 底部「已隐藏 N 台机床 · 恢复显示」一键恢复
  - 内置机床是服务端 preset 不能真删 → 用隐藏；自定义机床的编辑/删除照旧

## v0.9.74 — 2026-12-18

### 修：3D 视口里零件「浮空」
- 根因：工作台网格 grid.position.y 固定 -28（three.js 坐标），而零件底面在 -thickness（5mm 板 = -5）→ 与网格差 23mm 看着像浮空
- 修：动画循环里把网格贴到零件/毛坯底面（zBottomWorld = min(-thickness, stock_top_allowance - stock_z) - 0.05）
- 只改显示参照物，零件坐标不变（顶面 z=0 的约定没动）

## v0.9.73 — 2026-12-18

### 修：AI 参数优化 500 NameError（v0.9.66 引入）
- `optimize_cutting_params_with_ai` 的上下文里引用了不存在的 `tools`（该函数没有此参数）→ NameError → 端点 500
- 修：tools 改用 valid_ops 派生（tool_number/tool_name/tool_diameter/flute_length/stickout/shank_diameter）
- 新增 test_ai_optimize_endpoint.py：mock LLM 调 /api/ai/optimize-params 必须 200
- Playwright 实测：点「AI 一键推荐合理进给」→ 200 → 「已直接应用 1 道保守参数」，console errors 空
- 扫描 onClick/onChange 直传的带参 handler：0 处；symtable undefined-name 检查：0 个

## v0.9.72 — 2026-12-18

### 修：AI「一键推荐合理进给」报 Converting circular structure to JSON
- 根因：v0.9.69 给 handleRequestAIOptimizeParams 加了可选 part 参数，但它被 onClick={...} 直接引用 → React 把 MouseEvent 传进来 → 被当成 part 塞进 JSON.stringify → 循环引用崩
- 修：拆出 runAIOptimizeParams(targetPart: PartModel)；handleRequestAIOptimizeParams 改回无参 onClick 回调（内部用当前 part）
- onAfterAiBuild 自动配参改调 runAIOptimizeParams(nextPart)
- 扫描其余 onClick/onChange 直传的带参 handler：0 处同类隐患

## v0.9.71 — 2026-12-18

### 把建模三件套真正接进 AI（v0.9.70 只接了布尔）
- 修：AI 全量返回 part 时 sketch_constraints 会被丢 → 现在解析 SketchConstraint 并自动求解
- 修：FeatureItem 构造漏传 parent_id / link_position / link_diameter → 已补
- 新增 atomic op `add_sketch_constraint`（AI 说「给这条线加水平约束」）
- update_feature 支持 parent_id / link_position / link_diameter
- prompt 补 sketch_constraints / add_sketch_constraint 说明
- 新增 test_ai_new_modeling_ops.py 4 条（AI 端到端：布尔 / 加约束 / 父子字段 / 草图约束）

## v0.9.70 — 2026-12-18

### 建模三件套 v1：草图几何约束求解 + 通用布尔 + 父子特征联动
- 草图约束：`PartModel.sketch_constraints`，8 种（水平/垂直/平行/垂直90°/等长/同心/重合/相切）
  - `sketch_solver.solve_sketch_constraints()` 3 轮不动点迭代；`POST /api/sketch/solve`
  - SketchCanvas2D 工具栏加「约束…」下拉（选 1~2 个图元后选约束）
- 通用布尔：`boolean_ops.boolean_combine()`（Shapely）union/difference/intersect
  - `POST /api/model/boolean`；AI 原子操作 `boolean_features`
- 父子特征联动：`FeatureItem.parent_id` + `link_position` / `link_diameter`
  - `feature_links.propagate_feature_links()`；AI 建模流程里自动调用
- AI prompt 补 3 项能力说明；新增 5 条测试

## v0.9.69 — 2026-12-18

### AI 建模流式返回 + 建模后自动 AI 参数建议
- 新端点 `/api/ai/build-from-prompt/stream`：NDJSON 事件流 — delta(token) → result(TextToCADResponse)
  - `_post_chat_completions_stream`：httpx SSE stream，逐块回调 on_delta；build_part_from_prompt 加 on_delta 参数
- 前端：`buildPartFromPromptStream(payload, onDelta)` 读流；Step1Import 的 busy 行显示实时生成预览
- 建模成功后自动调用 AI 参数优化（有 API Key 时）→ 直接应用 overrides（handleRequestAIOptimizeParams 支持传入新 part）
- 新增 test_ai_stream_endpoint.py；后端 148 测试

## v0.9.68 — 2026-12-18

### AI 建模：结构校验→报错回喂自修 / 上下文瘦身 / 按官方文档做多轮对话
- 新增 `_ai_model_schema_problems()` 本地 JSON 结构校验（尺寸正数、type 合法、hole 有 diameter、id 不重复…）
  → 不过时按官方多轮对话规范：把「模型原回复 + 校验报错」追加进 messages，让模型自修 1 轮
- 上下文瘦身：`_prune_empty()` 递归去掉 None/""/[]/{}（current_part dump 明显变小）
- 官方文档「多轮对话 / 上下文硬盘缓存」：
  - system 里的动态内容（可用刀具目录、@引用说明）搬到 user payload 的 dynamic_note → system 前缀固定
  - 历史 10→20 轮、每条 320→1200 字（完整拼接含 assistant 回复）
- 图纸识别 analyze-image prompt 加 16 种材料标准目录
- 新增 test_ai_modeling_repair.py（3 条）；后端 147 测试

## v0.9.67 — 2026-12-18

### AI 建模 prompt 修复 + 加强
- 材料枚举从写死 11 种 → 自动由 MATERIALS 生成：含新 5 种材料，并带 推荐刃数/线速/每齿进给，防名单过期
- 可用刀具目录补全：类型/刃数/刃长/柄径/R角/涂层（及 available_tools JSON 同字段）
- 旧测试 test_ai_prompt_lists_all_eleven_materials 改成检查 _material_catalog_text() 覆盖全部材料

## v0.9.66 — 2026-12-18

### AI 上下文补全「中间过程参数」：所有进给/转速/切深/负载/刀几何全带上
- review 的 current_operations 从 11 个 key → 40+ 个：feed_finish/feed_ramp/ramp_angle_deg/corner_decel_pct/vc_m_min/fz_mm/torque_nm/load_percent/estimated_seconds/coolant/spring_pass/anti_witness_mark/drill_mode/peck_q/thread_*/overshoot_mm 等
- AI 参数优化 operations 全部字段带 baseline_ 前缀；新增 tools 列表与 total_estimated_seconds
- 多步 Agent 的 evaluation.operations 同样补全（feed_finish/feed_ramp/vc/fz/torque/load/estimated_seconds…）
- tools 上下文补 flutes/corner_radius/shank_diameter/coating/material

## v0.9.65 — 2026-12-18

### AI（审查 / 参数优化 / 多步Agent）上下文注入材料标准数据 + 机床全参数
- 新增 `_material_std_ctx()`：把 vc_range_text / fz_range_text / recommended_flutes / recommended_tool / ap_ratio / ae_ratio / kc 等塞进 AI 上下文
- 三处 AI 上下文（特征审查、AI 参数优化、多步 Agent）统一改用它；并补全 machine 的 spindle_type / rigidity_factor / coolant_mode / min_rpm
- 提示词加约束：推荐 rpm 由 1000×Vc÷(π×D) 算，step_down/step_over 不超标准比例，再按 machine.category（工业机/桌面机）+ spindle_kw + rigidity_factor 修正
- 新增 test_ai_material_standard_ctx.py（3 条）；后端 143 测试

## v0.9.64 — 2026-12-18

### 修材料卡「线速 线速 …」重复前缀

## v0.9.63 — 2026-12-18

### 材料标准文案中文化（去英文）
- vc_range_text：去掉 SFM 与英文材料名 → 「6061 铝合金：线速 244–305 m/min」
- fz_range_text：去掉英寸括号 → 「Ø6 刀 0.076–0.127 mm/齿」
- recommended_tool：TiAlN/AlTiN → 氮化钛铝涂层；DLC → 类金刚石涂层
- docs/CUTTING_STANDARDS.md 表格材料名中文化

## v0.9.62 — 2026-12-18

### 材料切削标准库：22 条公开数据 + 推荐刀具/刃数/线速/每齿进给
- MaterialPreset 新增 recommended_flutes / recommended_tool / vc_range_text / fz_range_text；第2步材料卡显示
- 按 RivCut/NS Tool/Maritool 数据：6061 800–1000 SFM, 7075 600–800, 1018 300–400, 4140 200–300, 304 100–150, 316 80–120, TC4 60–100, 黄铜 400–600, POM 500–800, PEEK 200–400
- 新增 5 个材料：ss_316 / steel_40cr / ti_tc4 / al_6063 / peek（VALID_MATERIAL_IDS 同步）
- ss_304 vc 55→45 m/min（180 SFM 超出 100–150 SFM 标准区间）
- 新增 docs/CUTTING_STANDARDS.md（含来源链接 + 刃长/柄径/R角/刃数/侧铣最大切深标准）

## v0.9.61 — 2026-12-18

### 第 5 步加「单文件 NC」快捷入口
- 第 5 步当前为「按刀拆分为多个 .nc」(split_by_tool) 时：显示提示条 + 「改成单文件 NC」按钮
  → 一键换刀方式改为 manual_m00 → 生成一个 ALL_OPS.nc（换刀处 M00 暂停）
- manual_m00 时显示绿色提示：全部工序在同一个 ALL_OPS.nc；空走描边/翻面程序可按需关
- 说明：之前 Step 5 只突出「打包下载全部 ZIP」，单文件模式入口藏在第 2 步 → 不好找

## v0.9.60 — 2026-12-18

### 修：穿通余量设 0 后 4 个 Ø3.3 钻头孔不透（钻尖锥面）
- 钻头有 118° 锥尖：只切到板底 = 钻尖刚碰底 → 孔口一圈还是锥面（仿真 zTop −4.49，> zPunch −4.88）
- 依 Fusion「Drill Tip Through Bottom」标准：通孔 peck_drill 加「钻尖长度」= (d/2)/tan(59°)
  - Ø3.4 → +1.02mm（= 直径 30%，与 NSB 通孔「超 20~30% D」一致）
  - z = −(5 + 1.02) = −6.02；用户另设的穿通余量照加
- 实测：4 个 Ø3.3 deepest −6.02 → 仿真对账 ✅ 6 个通孔/通槽全打穿

## v0.9.59 — 2026-12-18

### 对照其他 CAM 标准，修正两处硬编码默认
- 贯通槽端部越界：旧 `max(3.0, d/2+2.0)` 拍脑袋 → **标准 = 刀半径 d/2**（刀具中心过端面，刃口刚好扫清端部）
  - 新增 `GlobalCutParams.slot_overshoot_mm`（全局工艺参数·高级「贯通槽端部越界」），不填=刀半径
- 空程下刀进给 `max(feed_z*2, 240)` → `feed_z`
- 研究参照：Fusion 360「Drill Tip Through Bottom」/ Bottom Height Offset；钻头厂商通孔钻深 20–30%×D；常规开粗 stepover 40–60%×D

## v0.9.58 — 2026-12-18

### 审计第一批：把「被静默钳大的步距」改回按用户/系统算出的真实值
- cam_engine `ap = max(op.step_down, 0.2)` → 下限 0.01；`ae = max(op.step_over, 0.3)` → 0.01
  （FluidNC step_down 0.17 之前被悄悄变成 0.2；用户设 0.1 也会被改成 0.2）
- helical pitch `max(0.35, min(ap,1.2))` → 直接用 ap；大孔 radial_step 下限 0.5 → 0.05
- slot trochoidal step_advance 下限 0.4 → 0.05；cover_step 下限 0.2 → 0.02
- 螺旋说明里的 `min(step_down,1.2)` 同步改回 step_down
- 复核：FluidNC 750W（0.17）→ 2881 段，中心孔最深 −5.0，自检通过

## v0.9.57 — 2026-12-18

### 穿通余量改成用户可设参数（默认 0 = 板厚多少切多少）
- 前几版的 `_through_breakthrough(part)` 是写死在代码里的（1.2 → 0.2~0.5 自适应）——删掉
- 新 `GlobalCutParams.through_allowance`：全局工艺参数 · 高级 → 「通孔穿通余量」(mm)
  - 默认 null / 0 → z_bottom = −板厚（5mm 板 → −5.0）
  - 填 0.2~0.5 → 板底以下再切 0.2~0.5，保证破边
- cam_engine `_build_operation_toolpath(through_allowance=...)` 与 peck_drill drill_depth 都走这个值
- 通孔深度自检阈值 = 板底本身（−thickness），allowance=0 也合法不误报
- 实测：用户件 + FluidNC 750W，默认 → 2426 段 · minz −5.0；allow 0.2 → 2533 段 · minz −5.2

## v0.9.56 — 2026-12-18

### 穿通余量 1.2mm → 自适应 0.2~0.5mm（打通后不再大段空切）
- 旧：through 的 z_bottom 固定 = 板厚 + 1.2mm；FluidNC 0.2 步距 → 板底以下还要空切 6 整层（544 段 / 2.9m XY 空行程）
- 新：`_through_breakthrough(part)` = clamp(板厚×5%, 0.2, 0.5) → 5mm 板 = 0.25mm（z_bottom = −5.25）
- 实测（用户件 + FluidNC 750W）：总段数 2996→2624；板底以下空切 544→187 段；2.9m→1.0m；预计 66→59 分钟
- 通孔深度自检阈值同步改成「至少过板底 0.1mm」

## v0.9.55 — 2026-12-18

### 防再犯：统一 Z 分层 helper + 通孔「切到底」自检
- 新增 `cam_engine._depth_layer_zs(z_bottom, ap, z_top=0)`：全 cam_engine 统一分层入口，最后一层精确 = z_bottom
  - 大孔 helical_bore 分支、带岛 pocket_adaptive 分支改用该 helper（删掉各自 ceil 公式）
  - 杜绝「ceil(depth/max(ap,0.4)) 分母被钳 → 层数变少 → 没切到底」这一类 bug
- `gcode_linter.through_depth_violations`：每个 through 的 hole/slot/pocket 检查刀路最深 z ≤ -(max(depth,thickness)+1.0)
  - 没到 → safety_checks 新增 chk_through_depth warn「通孔/通槽深度自检未通过：刀路没切到板底」
- 新增 test_through_depth_selfcheck.py（3 条）；后端 140 测试

## v0.9.54 — 2026-12-18

### 根因找到：大孔 helical_bore 在 step_down<0.4 时层数算少了 → 只切到 −3.2，没打穿
- 分支：`hole_d > 1.85 × 刀径` 的「大孔防中心残料孤岛」螺旋镗孔
- 旧代码：`layers = ceil(total_depth / max(ap, 0.4))`，但 z = −li × ap（用的是实际 ap）
  - ap（step_down）在 FluidNC 750W 机床 preset 下是 **0.17** → layers=16 → 最深 16×0.17≈ −2.7~−3.2，孔深 6.2 没到底
  - mitsubishi 机床 ap=0.63 → 10 层 → 正好到 −6.2 → 之前没暴露
- 为什么别的能透：4 个 Ø3.3 用的是 peck_drill `while z_cur > z_bottom` 循环；槽是 slot_mill —— 只有 Ø22 中心孔走这个分支
- 修：layers 按实际 ap 算（ceil(total_depth / ap)），且最后一层强制 `z_layer = z_bottom`
- 同时修 island pocket_adaptive 分支同样的 max(0.2, ap) 少层数隐患
- 回归测试 test_helical_bore_small_stepdown.py；后端 137 测试
- 端到端：用户真实 part + FluidNC 750W 设置 → 2546 段旧→修复后 2996 段，中心孔 −6.2 → 对账 ✅
- 移除临时 PLANDBG 日志

## v0.9.53 — 2026-12-18

### 对账诊断追加 段数/操作数；后端日志带回完整 part
- 诊断行追加 `段数=N 操作=M`，可与服务端日志对比确认前端拿到的是哪份 plan
- 后端 PLANDBG 日志打印完整 PARTJSON（临时诊断，修复后删除）

## v0.9.52 — 2026-12-18

### 对账失败附「刀路最深 z vs 仿真 zTop」诊断
- 中心孔没打穿时，浮条会显示：`诊断：中心孔 Ø22 通: 刀路最深Z=X / 仿真zTop=Y`
  - 刀路最深Z=-6.2 → 刀路正确、是仿真没切到
  - 刀路最深Z=-3.2 → 刀路本身没到 -6.2（through 归一没生效），问题在 plan

## v0.9.51 — 2026-12-18

### 重新算刀路：8 秒超时保护 + 提示
- 点「🔄 重新算刀路」后如果 8 秒内新 plan 没回来 → 按钮解锁，浮条上显示「重算超时（8s 没等到新刀路）→ 请 Ctrl/⌘⇧R 硬刷新页面」
- 不会再无限卡在「⏳ 重算中…」

## v0.9.50 — 2026-12-18

### 「🔄 重新算刀路」点击反馈
- 点击后按钮变「⏳ 重算中…」→ 新 plan 到达后自动恢复（避免以为没反应）
- 版本 0.9.50 顶栏可见

## v0.9.49 — 2026-12-18

### 顶栏版本号徽标
- TopStepperBar 品牌旁显示 v{package.json.version}（如 v0.9.49）——刷新后看这里就知道加载的是哪版
- 排查「重新算刀路没反应」时，先确认版本号是否已经是最新

## v0.9.48 — 2026-12-18

### 修 bug：「🔄 重新算刀路」点了没反应
- `generatePlan` 前端有响应缓存 `planResponseCache`（按 payload JSON 当 key）
- 点重新算刀路 → planReloadNonce++ → effect 重跑 → `generatePlan(payload)` 直接命中旧缓存 → 不发请求，还是旧 plan
- 修：plan effect 调 generatePlan 时传 `{ bypassCache: planReloadNonce > 0 }` → 强制重新请求 /api/plan 并刷新缓存
- 新增 client.test.ts 验证 bypassCache；前端 59 测试

## v0.9.47 — 2026-12-18

### 修 bug：重算刀路后仿真还是旧结果（旧 checkpoint 没清）
- `StockSimulator.reset()` 只重置 zTop，没清 checkpoints / checkpointStride
- → 改参数 / 重算刀路后（进度还是 100%）大跳时会 restore「上一版刀路」的 zTop 快照 → 仿真还是旧结果
  （例如 through 归一后 z 仍显示 -3.2 没打穿）
- 修：reset() 里 checkpoints.clear(); checkpointStride = 0
- 新增 materialRemovalReset.test.ts

### 对账失败浮条：一键「🔄 重新算刀路」
- 仿真对账失败时浮条上带「🔄 重新算刀路」按钮 → planReloadNonce++ 重新生成刀路并重新对账
- 前端 58 测试通过

## v0.9.46 — 2026-12-18

### 所见即所得：仿真 100% 自动对账
- 新增 `frontend/src/utils/simReconcile.ts`：把模型里所有「通」的孔/槽/型腔逐个采样（孔：中心 + 8 个 0.55r 环点；槽/腔：中心 + 四向），
  检查仿真实测 zTop 是否都 ≤ zPunch → 有一个没打穿就点名报出
- Viewport3D 在仿真到 100% 时自动对账：
  - ✅ 仿真对账通过：6 个通孔/通槽都已打穿，与 3D 模型一致
  - ⚠ 仿真对账：中心孔 Ø22 没打穿（3/9 采样点，最高 z=…) → 直接指名道姓
  - 进度没到 100% / 重建毛坯 → 对账浮条自动消失
- 新增 simReconcile.test.ts（通过 / 没打穿）

### through 归一：标了「通」就一定按板厚切穿
- cam_engine：`through=true` 时 z_bottom 取 max(depth, thickness_z)+1.2（之前直接用 depth+1.2）
  —— 改过板厚/直径后 depth 还是旧值时 hole 只会切半截（through 说是通的却没透）
- peck_drill 的 drill_depth 同步归一
- 新增 test_through_depth_semantics.py；后端 136 测试 / 前端 57 测试通过

## v0.9.45 — 2026-12-18

### 多层 dexel · 倒扣体检（第一步）
- 新增 `frontend/src/utils/undercutCheck.ts`：用 solid_kernel 三角网格在 XY 布采样网格，沿 Z 竖直射线求交 →
  每列得到「实体 z 区间」（dexel 线），逐列判定：同列多层（>1 区间）或悬空（底不到底）→ 倒扣
- Step4「仿真与体检」新增「多层 dexel 倒扣体检」面板（运行倒扣体检 → 调用 /api/solid/mesh）
  - 通过：✅ 3084 列都是单值高度场，3 轴自上而下可加工
  - 倒扣：⚠ 128 / 3160 列（4.1%），最高 2 层 → 3 轴自上而下铣不到（实测旋转件）
- 新增 `undercutCheck.test.ts`（方块通过 / T 形悬空 / 同列两层）；前端 55 测试通过

## v0.9.44 — 2026-12-18

### 修 bug：通孔/通槽仿真「没铣透」，底部看是封死的
- **① 垂直 plunge 用错 z**：`carveChord` 里垂直段 len2=0 时 t 恒为 0 → `zt=z1`（这一刀的下刀起点），永远切不到这一刀的下端 z2
  - 啄钻每刀只切到「本刀起点」：最后只到 −5.32（板厚 5）→ 孔底还留一层
  - 修：`zt = len2 > 1e-8 ? z1+(z2−z1)*t : Math.min(z1, z2)`
  - 实测 hole h1 中心 zTop：−5.30 → −5.75（floorLimit）；孔内 ≤ zPunch 格数 98 → 526
- **② 底面封板永远不被打穿**：矩形毛坯底面原是一整块 2 三角形的封板（只在构造时建一次）
  - 修：矩形底面改为与顶面同分辨率的「底面网格」，跟着同一套 punched 掩码挖掉（`writeBottomQuadIndices`）
  - 实测：从底部 Raycaster 打中心孔：命中 2 → 0；底视图能看到 Ø22 中心孔 + 4×Ø3.3 孔
- 新增 `materialRemovalPlunge.test.ts`、`materialRemovalBottomPunch.test.ts`；前端 52 测试通过

## v0.9.43 — 2026-12-18

### 修 bug：直槽加工后变宽一圈（图2 槽 4.5mm → 仿真切出约 8mm）
- 根因：slot_mill 走通用型腔环切时 `pw/ph = max(d + 0.4, 尺寸 − d − 2×余量)`
  —— 槽宽 4.5、刀 Ø4：本来刀心轨迹应只有 0.5 宽，却被 max(d+0.4)=4.4 硬撑 → 实际切宽 4.4+4=8.4
- 修：`op.op_type == "slot_mill"` 时按真实 `(槽宽 − 刀径 − 2×余量)` 算刀心轨迹，不再被 max(d+0.4) 夹取
- 实测 25×4.5 直槽：刀心轨迹 0.6 → 切出 4.6（设计 4.5）；之前 8.4
- 新增直槽过切回归测试；后端 135 测试通过

## v0.9.42 — 2026-12-18

### 3D CAM 接内核网格
- cam_engine `_surface_heightfield` 回落：没有 `custom_mesh_positions` 时用 solid_kernel 的 OCC B-Rep 三角化（tessellate_part）
- surface_finish / surface_waterline / surface_rough 三个 op 的守卫从「必须有导入网格」改为 `_has_surface_mesh()`
- Step1「3D 曲面加工（Beta）」卡片对含 3D 建模特征（revolve / sweep / loft / shell）的零件也开放（在 图纸 / STEP tab）
- 实测：revolve 件 + surface_finish → plan 生成 10625 段曲面刀路

### AI 干完活自检（self_check）+ 方阵自检修复
- 新增 `self_check_part_against_prompt`：对照用户话里的 孔数 / Ø / 尺寸 / 方阵 / 螺纹 与实际几何，返回不一致问题
- TextToCADResponse.self_check → 前端 AI 消息下方显示「🔍 自检通过」或「⚠ 自检：4 个 Ø3.3 孔排成一条线，不是 31×31 方阵」
- verify_and_repair: 发现 4 个同径孔排成一条线但用户要 31×31 方阵 → 自动重排成 2×2 方阵（并写进 repair 日志）

### 42 步进电机（NEMA17）固定板标准模板
- Step1 AI 快车道：说「42步进电机固定板/安装板」→ 直接出 46×46×5 板，4×Ø3.3 孔 31×31 方阵 + 中心 Ø22 让位孔（可带尺寸 46×46×5）
- system prompt 补 NEMA17 标准：31×31 方阵用 add_parametric pattern rectangular nx=2 ny=2 dx=31 dy=31
- 后端 134 测试通过

## v0.9.41 — 2026-12-18

### 修 bug：AI 说「已清空」但工件还在
- 根因：AI 建模路径把 has_body 硬编码 True，且 features 为空时会自动补 top_face → 清空后的 part 又被当成有实体
- 前端 Step1 AI 加确定性意图快车道：「整体清空 / 清空全部 / 全空文档…」→ 直接 handleClearAll（has_body=false、has_stock=false、features/sketch/datum/fixtures 全清、保留尺寸；可撤销）
- 后端 build_part_from_prompt 同样加确定性清空分支（直接返回 has_body=false 的空白 part）
- 后端尊重 raw_p 的 has_body：has_body=false 时不再自动补 top_face
- 「只删毛坯 / 不要毛坯」→ 直接走 handleDeleteStock

### AI 能力（不靠 LLM 也能操作）
- 高频工艺快车道：型腔自适应开粗 / 改回环切 / M3~M12 螺纹 / 抽壳 Nmm
- AI system prompt 补上 pocket_strategy(adaptive)、shell/revolve/sweep/loft 建模特征字段、清空语义

### AI 操作特效（魔法感）
- 3D 视口：AI 建模完成后 partGroup 自下而上生长（z 从 -thickness 到 0，ease）
- 顶部浮层：👆 ✨ AI 正在搭建模型…（2.2s 淡出）
- AI 审查改补丁 → ⚡ AI 正在修改模型…；清空 → 🧹 已清空实体与毛坯
- 新增 CSS keyframes ai-fx-pop / ai-fx-cursor

- 后端 129 测试 / 前端 48 测试通过

## v0.9.40 — 2026-12-18

### 第 3 步收尾：3D 放样特征（Loft）
- 新增 FeatureType `loft`（loft_op add/cut、loft_height、loft_sections 多截面点列）
- 草图里多选 2 个闭合轮廓 → 多选面板出现「放样（Loft）· 两个闭合轮廓渐变」→ 填放样高度 → 放样切除 / 放样凸台
- solid_kernel：BRepOffsetAPI_ThruSections 放样多截面（截面统一逆时针绕向）→ Fuse / Cut
  - 凸台向上（z=0 → +h）、切除向下（z=0 → -h）
- cam_engine：loft 为建模特征，过滤掉不生成 3 轴工序
- 实测：矩形 + 圆两截面 → 放样凸台 高10 → f_loft_20035；内核 valid，体积 89005.67 → 91187.46
- 后端 127 测试通过

## v0.9.39 — 2026-12-18

### 第 3 步续：3D 扫掠特征（Sweep 圆管）
- 新增 FeatureType `sweep`（sweep_op add/cut、sweep_diameter、sweep_path）
- 草图里选 直线 / 圆弧 / 中心线 作为路径 → 单选面板「沿路径扫掠圆管（Sweep）」→ 管径 Ø + 扫掠切除 / 扫掠凸台
- solid_kernel：沿路径逐段造 OCC 圆柱 + 节点补球（capsule 拼法）→ Fuse/Cut
  - 试过 BRepOffsetAPI_MakePipeShell：在直线/折角路径会产出无效实体（BRepCheck False、布尔无效），改用稳定的圆柱+球拼法
- cam_engine：sweep 建模特征跳过
- 实测：基准面草图 直线(30,20)-(60,20) → 扫掠凸台 Ø8 → f_swp_* 生成；p2 件体积 89005.67 → 90566.74，valid
- 后端 126 测试通过

## v0.9.38 — 2026-12-18

### 第 3 步续：3D 旋转特征（Revolve 360°）
- 新增 FeatureType `revolve`：FeatureItem 加 revolve_op(add/cut) / revolve_axis / revolve_axis_pos / revolve_angle
- 草图选中闭合轮廓（多边形/矩形/圆/线弧闭环）→ 单选面板「旋转 360° · 竖直轴 X=…」→「旋转切除 / 旋转凸台」
- solid_kernel：polygon_points 面 → BRepPrimAPI_MakeRevol 绕竖直轴（x=revolve_axis_pos）360° → fuse / cut
- 轮廓跨轴 / 全在轴上 → 拒绝提示
- cam_engine：revolve 作为建模特征跳过（不生成 3 轴切削工序）
- 实测：画 50..60×20..40 矩形 → 旋转凸台 轴X=40 → 生成 f_rev；体积 106283（原 100000）valid
- 后端 125 测试通过

## v0.9.37 — 2026-12-18

### 第 3 步续：3D 抽壳（Shell）特征
- 新增 FeatureType `shell`（FeatureItem.depth = 壁厚，顶面开口）
- solid_kernel：用 OpenCASCADE `BRepOffsetAPI_MakeThickSolid` 做等壁厚抽壳
- Step1 手动微调区加「抽壳壁厚 (mm) · 顶面开口」输入；shell 特征默认插在特征树最前（先抽壳再挖孔/型腔）
- 抽壳失败（几何太复杂）→ stats.notes 提示「用 ↑↓ 把抽壳特征移到特征树最前」
- cam_engine：raw_active 过滤 shell（建模特征，不产生 3 轴切削工序）
- 实测：80×60×20 带型腔 + 孔的件，先抽壳 2mm → 体积 19.28 cm³（原 89.0），valid
- 后端 124 测试通过（新增 shell 体积测试）

## v0.9.36 — 2026-12-18

### 特征「圆形（极坐标）阵列」
- 选中特征 → 批量改特征 →「圆形阵列…」：中心 X/Y（默认零件中心）、数量 2~24、总角度 1~360°
- 360° → 等分满圆（step = 360/count）；<360° → 扇形含首尾均布（step = total/(count-1)）
- 副本的 x/y、polygon_points、engrave_strokes 一起绕中心旋转；越界 / 全在旋转中心 → 拒绝并提示
- 端到端实测：Ø8.5 孔 (60,30) 绕中心 (40,30) 6 等分 → 5 个副本落在 Ø40 分度圆上
- 前端 48 测试通过（新增 6 条圆形阵列单测）

## v0.9.35 — 2026-12-18

### 第 2 步：基准面（任意 Z 高度）草图 + 特征树布尔顺序
- 新增 PartModel.datum_planes（DatumPlane {id, name, offset}）
- Step1「基准面 · 任意 Z 高度草图」面板：填 Z（0=顶面，往下为负）→ 新建基准面 →「在此面画草图」
- 3D 视口橙色线框显示基准面；草图 zOffset = 基准面高度，拉伸深度自动衔接（planeDrop + extrudeDepth）
- BrowserTree：特征行加 ∪ / − 布尔标记，悬停出现 ↑↓ 调整特征树顺序（实体按顺序做并/差）
- 端到端实测：Z=-5 基准面画 20×20 矩形 → 拉伸切除 →「草图型腔 20×20 深13」，sketch_plane_id=datum:xxx
- 前端 42 测试通过

## v0.9.34 — 2026-12-18

### 统一内核补丁：圆角型腔 / 腰形槽按 corner_radius 造实体
- 原来 STEP 导出 / solid_kernel 对矩形型腔只造直角方盒，corner_radius 被忽略
- 现在按 corner_radius 生成圆角矩形轮廓棱柱做布尔切除（体积/网格都对）
- 验证：100×50×20，型腔 30×20×5 圆角 R4 → 97070.3 mm³，与解析值 97068.7 相差 0.002%
- 后端 123 测试通过

## v0.9.33 — 2026-12-18

### 统一建模内核（OpenCASCADE B-Rep）第一步
- 新增 `backend/app/services/solid_kernel.py`：PartModel → TopoDS_Shape 唯一入口（带几何哈希缓存）
  - `build_solid` / `solid_stats`（体积、表面积、包围盒、面/边/实体数、BRepCheck 拓扑有效性）
  - `tessellate_part`：BRepMesh 三角化 → positions / normals / indices 回传前端
- STEP 导出 `build_step_bytes_from_part` 改为复用 solid_kernel（删掉重复的 280 行实体构建 if 链）
- 新 API：`POST /api/solid/mesh` → 统计 + 三角网格
- 前端 Step1 新增「实体内核体检」卡片：体积 / 面积 / 面数 / 拓扑有效性 / 网格点数
- 3D 视口左上角新增「内核实体」开关：OCC 三角化网格叠加到视口，核对建模结果
- 后端 122 测试 / 前端 38 测试通过

## v0.9.32 — 2026-12-18

### P2 四项
1. **G 代码预览升级** — 行号 + 语法高亮（G00 红 / G01 白 / G02-G03 青 / T·M 琥珀）+ 虚拟滚动（3 万行不卡）+「只看关键行」
2. **自定义后处理片段（高级）** — Step5 折叠区：程序开头 / 结尾可追加自己的 G 代码（CustomGCode），随工程保存，也参与安检扫描
3. **仿真 3D 刀体碰撞** — 仿真时按毛坯高度场实时检查刀柄（比刀刃粗的部分）是否撞到还没切掉的毛坯，撞上弹红色告警条
4. **装夹向导** — Step2 按厚度给出虎钳 / 压板推荐步骤，一键布置装夹禁区
- 后端 118 测试 / 前端 38 测试通过

## v0.9.31 — 2026-12-18

### 型腔「自适应摆线开粗」
- 新增 FeatureItem.pocket_strategy：ring（常规环切，默认）/ adaptive（自适应摆线清腔）
- 选中型腔 → SelectionAIBar「型腔开粗」下拉 → 自适应摆线（小切宽）
- 算法：Shapely 内缩核心区 → 行扫 + 摆线环（G02/G03）逐行清腔 → 最后一层沿边界精修去掉 wall_finish_allowance
- 空间不足（刀大/腔窄）自动回退常规环切并在工序消息 / 描述里提示
- 实测 30×20 R4 型腔覆盖率 99.97%、过切 0；新增 3 条后端回归测试
- 后端 115 测试、前端 34 测试通过

## v0.9.30 — 2026-12-18

### 一键攻丝 / 螺纹铣：孔特征加「螺纹规格」下拉
- 选中孔特征 → SelectionAIBar 多一行「螺纹（选中孔）」：无螺纹 / M3~M12（标注底孔直径）
- 选 M6 → 设 thread_spec=M6 并把底孔直径同步为 Ø5.0；取消螺纹 → 还原
- 后端自动加一道工序：工业机 rigid_tap（M29+G84 刚性攻丝）/ 桌面机 thread_mill（单牙螺纹铣）
- 之前 thread_spec 只有 AI 能设，前端没有入口

## v0.9.29 — 2026-12-18

### 草图尺寸标注持久化（尺寸驱动不再一关草图就丢）
- 原来尺寸标注只存在 SketchCanvas2D 的临时 useState 里：关掉草图 / 刷新就没了
- 现在写进 part.sketch_dimensions（随工程保存/恢复），重进草图、刷新后仍在，并可继续改数值驱动
- 每条标注带 sketch_plane_id，多个面的标注互不串（按面过滤显示）
- 改数值仍走 applyDimensionValue → 草图 / 3D / 刀路一起更新

## v0.9.28 — 2026-12-18

### 阵列 / 镜像 / 复制特征的图形化入口（不用再靠 AI 口令）
- 选中特征后 SelectionAIBar 出现「阵列… / 左右镜像 / 上下镜像 / 复制一份」按钮
- 阵列：方向 X/Y、数量（含原特征，2~20）、间距 mm；超出零件范围会拒绝并提示
- 镜像：关于零件中心线左右/上下镜像；阵列、镜像都同步平移/翻转 polygon_points 与 engrave_strokes
- 新增纯函数 utils/featureArray.ts + 6 条 Vitest 单测（34 前端测试通过）

## v0.9.27 — 2026-12-18

### Step3 层级梳理（解决「整体乱」）
- 页头加一行「顺序」提示：机床与毛坯 → A 全局设置 → B 每道工序微调 → 仿真与体检 → G代码导出
- 顶部加「当前配置一览」状态条：机床 / 材料 / 毛坯尺寸 / 启用刀数 / 全局参数（默认 或 已改 N 项）
- 内容拆成两块：A · 全局设置（吃刀风格 + 全局工艺参数）；B · 每道工序微调（可选）

## v0.9.26 — 2026-12-18

### 合并「手感倍率」到全局工艺参数面板（去重）
- 删除 Step2 机床配置里的「本机试切手感总倍率」（旧 feed_scale），避免和 Step3 全局面板两处改同一件事
- 旧工程若设过 feed_scale，加载时自动折合成全局 Fxy/Fz/Ffinish 倍率，不再有隐藏的旧倍率残留
- Step2 原位置改为说明文字，指向 Step3「全局工艺参数」

## v0.9.25 — 2026-12-17

### 新增「全局工艺参数」面板（一个位置设整个零件的进给/转速/切深/步距）
- 后端新增 GlobalCutParams：先套倍率（转速 S / 横向进给 Fxy / 下刀 Fz / 精修 Ffinish / 切深 ap / 步距 ae），再支持「高级」直接指定绝对值
- 每道工序的单独 override 仍优先于全局；面板会提示「有工序单独设定会覆盖全局」，并提供一键「清除全部单独设定」
- 面板放在 Step3 顶部：新手按 50%~200% 倍率安全微调，不用再逐道工序点开改
- 全局参数随工程持久化到本地，刷新/重新打开不丢
- 后端 112 测试 + 前端 28 测试通过

## v0.9.24 — 2026-12-17

### 仿真刀具 ER 锁紧螺母改纯圆（不再有棱角）
- 桌面机 ER 锁紧螺母原为 6 边六角柱、工业机 ER32 为 12 边 → 旋转时棱角反光一闪一闪
- 改为 64 段圆柱（纯圆）；夹头、刀柄锥身、法兰环等旋转件径向分段也同步 20~28 → 48~64
- 新增单测：黑色 ER 螺母顶点角度最大间隔 < 0.2rad（64 段≈0.098，六角=1.047）

## v0.9.23 — 2026-12-17

### 补上 v0.9.22 漏掉的倍速改动（当时只写进了 CHANGELOG，代码没生效）
- 补上 0.25× 最慢档
- 默认倍速 3× → 1× 真正生效（平均每帧位移约 4.8mm → 1.9mm，看着更顺）
- 「默认」标签改跟到 1× 上

## v0.9.22 — 2026-12-17

### 仿真播放 / 拖动进度条更顺
- StockSimulator 新增「刀路段 checkpoint 快照」：按刀路段存 zTop/state（全程约 12 个），往回拖或大跳时从最近快照恢复再补切，不再 reset 后从第 0 段重跑
  - 100%→90% 拖动：148ms → 24ms；90%→80%：145ms → 20ms
  - 新增回退一致性单测：checkpoint 回退的切削状态与全新前向模拟逐点一致
- 进度条步长 0.002 → 0.0005，百分比显示 1 位小数
- 默认倍速 3× → 1×（3× 平均每帧跳 4.8mm 看着顿；1× 约 1.9mm 更顺）

### 倍速调整方式：下拉选择 + 全程时长提示
- 新增 SimSpeedSelect：0.25× 最慢 / 0.5× 慢放 / 1× / 3× / 10× / 30× / 60×，每档直接标注「全程约 X 分钟」
- Step4 右侧面板和底部 DRO 悬浮条两处都能选，不再靠循环点「3x」按钮

### 仿真毛坯“没有底”修复
- 圆形 / L 形 / 异形毛坯原来只有顶面 + 四周裙墙、没有底面封板 → 用三角化补齐底部封板
- 从底部往上看时地面网格会挡在底面之前（看起来像镂空）→ 相机低于毛坯底时自动隐藏地面网格

### 验证
- 26 前端 Vitest（新增 checkpoint 一致性与 4 种毛坯封底 5 条）、tsc、vite build、111 后端测试

## v0.9.21 — 2026-12-17

### Viewport3D 选择高亮层拆分：选中不再重建主实体（118ms → 13ms）
- 原主 effect 依赖 selectedFeatureIds / selectedGeomRefs / highlightedOpFeatureId：点选特征或面/边/角会整棵重建（重跑 Extrude + CSG 布尔 + 法线平滑）
- 把「特征高亮 + 面/边/角拾取层」拆成独立 overlay effect，挂在 overlayGroup；主实体 effect 只依赖 part / 视图模式等
- pickables 拆成 base + overlay 两份合并（拾取行为不变）；选择高亮的着色/轮廓随选中即时重建
- 实测用户工程建模步骤点选异形凸台（CDP CPU Profile）：主线程 JS 118ms → 13ms

### 仿真进度改外部 store（simClock）：播放时不再每帧重渲染整个 App
- simProgress 原来放在 App 的 useState：60fps 的 rAF 每帧都让 2500 行 App 重渲染
- 新增 utils/simClock.ts（useSyncExternalStore）：只有 Viewport3D 与 Step4SimulateCheck 订阅；App 不再持有 simProgress state
- 实测用户工程 2s 仿真播放（dev）：主线程 JS 598ms → 239ms；生产构建 150ms
- 去掉 App 里已不需要的 startTransition 包装

### 实测结论：StockSimulator 不做 Web Worker
- 2s 仿真播放里 StockSimulator 只占约 8ms（flushDirtyRegion + updateSkirtPositions），Worker 化没有收益，未做
- 新增 simClock 单元测试（21 前端测试）

## v0.9.20 — 2026-12-17

### 仿真播放：进度更新标为 React transition
- simProgress 的每帧 setState 包 startTransition：低优先级、可被点击/输入打断，减少播放时界面阻塞

## v0.9.19 — 2026-12-17

### 加载时清理孤儿草图
- 旧工作区里 linked_feature_id 指向已删除 feature 的草图（黄色/幽灵轮廓）在加载时自动丢弃，不再挡住点击

## v0.9.18 — 2026-12-17

### 删除草图图元 / 删除特征 双向同步（修“删完还留幽灵凸台/变黄点不动”）
- 2D 草图删除（Delete 键 / 删除按钮）有 linked_feature_id 的图元时：同步删除 part.features 里的关联 3D 特征，不再留幽灵凸台
- 3D/工程树删除特征时：同步删掉 linked_feature_id 关联的草图实体；并清掉 selectedFeatureIds / selectedGeomRefs 中指向已删特征的选中态（修“变黄无法交互”）
- 草图 onChangePart 后自动清掉被删除特征的选中状态

## v0.9.17 — 2026-12-17

### 前端小幅重渲染优化
- Viewport3D 的 toolpathSegments 空数组改模块常量：plan 未就绪时不再每帧传入新数组导致依赖它的 effect 重跑
- plan 重算防抖 150→280ms：连续拖参数/输入时减少无效重算

## v0.9.16 — 2026-12-17

### 凸台超过毛坯改为 error 爆红拦截（不再绕过）
- chk_boss_stock: status warn → error；标题「凸台高度超过毛坯 — 无法加工」；can_export=false
- 去掉“抬Z避开/建议加余量”的软化说明；直接说明毛坯没料做不出来，并给出改毛坯的数值或降凸台高
- 已停用侧面凸台仍不计入

## v0.9.15 — 2026-12-17

### 凸台毛坯高度检查修正
- chk_boss_stock 排除已停用侧面凸台（之前把旧侧面 boss 也计入“共 2 个凸台不够高”）
- 文案明确：凸台模型高度完整保留、刀路会抬 Z 避开；是毛坯顶只有1mm、凸台 z=1~5 无料，不是刀路把凸台削成1mm
- 建议给出毛坯厚 Z 应改的数值（按当前 stock_z + 差额，如 21.5→25.5）

## v0.9.14 — 2026-12-17

### 请求层/传输层性能优化
- 前端 plan 请求加 AbortController：参数连续变时取消旧请求，不再让旧重算白跑
- 前端 generatePlan 响应缓存（按 payload 字符串，LRU 4）→ 同参数不重复请求
- 后端 /api/plan LRU 缓存（按 PlanRequest sha256，最多 6 条）：同请求第二次 0.83s → 0.02s
- GZipMiddleware：用户工程 /api/plan 响应 6.28MB JSON → 压缩传输约 0.34MB（zlib 估算）

## v0.9.13 — 2026-12-17

### 残料自检去重提速
- cProfile 发现 v0.9.11 加的 `_sweep_cover` 对每层重复刀路段全部做 Shapely union（0.98s / 总1.36s）
- 对 cut/plunge/helix/arc 按 (kind, 坐标, i,j) 去重后再 union：20k 段→数百段
- 用户保存工程 `/api/plan` 实测：1.36s → 0.74s（29,357 段，残料仍 0.14mm²）

## v0.9.12 — 2026-12-17

### 顶面飞面的非矩形凸台障碍改用真实 polygon（修掉三角残料）
- 用户 134.65×98 工程里的五边形凸台：face_mill 的 boss_obstacles 用 bbox 矩形当障碍，bbox 在凸台外的大块三角区（45mm²）因此被跳过；boss_mill 只沿凸台周边扫一圈 → 留下三角
- 改为用 Shapely 真实凸台 polygon 外扩刀半径（quad_segs=16）作为飞面障碍，按 y 行求交区间；不再拿 bbox
- 用保存的工程重放：顶面总残料 50.1mm² → 0.12mm²（数值误差级）
- boss_mill 轮廓 buffer 精度同步 4→16；新增该五边形 boss 飞面回归测试

## v0.9.11 — 2026-12-17

### 残料自检 + 自动补刀（按刀半径算真实扫掠覆盖）
- 多边形 pocket 环切完成后按实际刀路（cut/arc/plunge）以刀半径扫掠，求 P − 已切削面积 的真实残料
- 残料 > max(0.25mm², 0.2%) 时，对每个残料块取 representative point，按每层自动补点下刀（整刀盘覆盖），最多 4 轮
- 步距严格 ≤ min(ae, 0.5×刀径)；buffer 圆弧精化到 quad_segs=16；修正环间 rapid 的 z 起点连续性
- 新增覆盖回归：L 形环切后残料 26.98mm² → 自动补刀后 0.009mm²

## v0.9.10 — 2026-12-17

### 多边形 pocket 通用“完整覆盖”算法（按刀半径 + 吃刀量计算）
- 旧算法按质心到最近顶点算圈数，且 erosion 后只取最大 Polygon 的 exterior → 凹多边形/分叉会大面积漏切（实测 L 形残留 7.2%，星形 43%，U 形 48%）
- 改为：允许刀心区 = 多边形 buffer(-刀半径)；步距 = min(吃刀量 ae, 0.5×刀径)；逐圈 buffer(-步距) 直到为空
- 每层所有 Polygon 分量 + 内环都输出；从内部代表点开始斜坡下刀（不再用可能落在材料里的质心）；圈间抬刀安全高度连接；最外圈最后一层用精修进给
- 新回归测试：L 形多边形残料率从 7.24% 降到 2.20%（<5% 通过）

## v0.9.9 — 2026-12-17

### 超边清角改为“只外延一个刀半径”，不再整圆空刀
- v0.9.8 把原始完整圆放回刀路 → 越出边界的那一大块圆都在空跑
- 改为把原轮廓只裁到「面边界外扩一个刀半径+0.5」：只留一条窄带让刀心能出去清掉边界尖角，其余外部空刀全部去掉
- 外延量取已启用立铣刀最大半径（无刀时默认 5.5mm）；旧超边数据迁移同样只外延一个刀半径
- 实测同样清角（残留 0.13mm² 为圆离散误差），外部空走区域 399 → 215mm²

## v0.9.8 — 2026-12-17

### 旧“超边裁剪”特征自动恢复完整轮廓（无需重画）
- v0.9.6 的“刀路用原始完整轮廓”只对新拉伸的超边特征生效；旧工作区里保存的仍是裁剪后的多边形 → 角落仍留三角
- 加载工作区时自动检测 sketch_clipped：从仍保留的 linked sketch（circle/rect/slot/polygon）恢复原始完整轮廓并更新 x/y/length/width；旧圆自动恢复 64 点整圆
- 刀路重新能越出边界清角，旧工作区不用删特征重画；新增迁移单测（18 frontend tests）

## v0.9.7 — 2026-12-17

### 侧面只保留向内拉伸切除（凹），停用侧面凸台
- 侧面草图右键/单选面板/批量面板不再显示「拉伸凸台」，只留「拉伸切除」；面板提示「侧面草图只支持向内拉伸切除（凹）；侧面凸台已停用」
- 旧的侧面 boss 数据在 CAM、3D CSG 和侧面叠层中全部忽略，不再生成 boss_mill / 不再外轮廓绕行 / 不再投成顶面障碍
- 删除侧面凸台按 Z 层的绕行逻辑，简化路径生成

## v0.9.6 — 2026-12-17

### 顶面飞面不再把侧面凸台投影成顶面矩形岛
- boss_obstacles 过滤 sketch_plane_is_side：之前把侧面凸台当顶面障碍，顶面飞面避开其投影 → 顶面留下白色矩形岛

### 超边廓形刀路越界清角
- sketch_clipped 特征刀路保留原始完整轮廓（如整个 64 点圆），让刀心可以越出零件边界清掉边界尖角残料（原裁剪后多边形会导致 2mm² 三角残料）
- 3D 实体仍由 CSG 按真实零件裁剪，不会因此过切到零件外

## v0.9.5 — 2026-12-17

### 侧面凸台绕行按 Z 分层：不要在凸台上方/下方整列让开
- 之前外轮廓 union 整个凸台 XY 投影后，所有 Z 层都按凸出轮廓绕行，结果凸台上下一整列都少了刀
- 现在按凸台在侧草图里的高度范围 vMin~vMax 过滤：只有当前 Z 层落在凸台高度内才 union 凸台绕行；上/下层仍贴原外轮廓
- 实测：y=10、Ø8 的正侧凸台（Z 6~14）只在 z=-6.3~-12.6 层绕到 -50.15；上方 -4.7 及下方 -14.2 层回到 -45.15

## v0.9.4 — 2026-12-17

### 侧面凸台不再“跑到顶面”，外轮廓会绕过去
- 修复侧边特征跳过时，红色警告轮廓按顶面 x/y 再画一遍（看起来像侧面特征又出现在顶部/出现两个）→ 侧面 skip 不再画顶面 warning_paths
- 外轮廓（清侧边毛坯余量）用 Shapely union 把侧面凸台在 XY 的投影并进基准轮廓：刀路遇到凸台向外绕出去，过了之后回到原轮廓继续切
- 新增侧凸台轮廓绕行测试（凸台处 y 多绕出 5mm 到 -50.1，其余回到 -45.1）

## v0.9.3 — 2026-12-17

### 侧边切除/凸台真正从实体挖出（three-bvh-csg）
- 引入 three-bvh-csg + three-mesh-bvh；侧面 hole/pocket/slot/boss 真实布尔：切除真的凹进去、凸台真的长出来，不再只是半透明圈
- 修复共面布尔保留原面：刀体外伸 0.5mm；修复负行列式刀体三角绕序翻转导致 front/right 面“布尔无效”
- 布尔后重算法线；并去掉布尔实体上的 EdgesGeometry 三角杂线
- 顶面超边裁剪（sketch_clipped）不再用 Earcut 触边孔（会留 0.35mm 薄壳+碎三角线），改走 CSG 减料，能切穿外边界、无薄壳

## v0.9.2 — 2026-12-17

### 超边草图轮廓裁剪：能掏多少掏多少
- 拉伸切除前检查轮廓是否超出本面边界：超出就先用 Sutherland-Hodgman 裁剪，保留边界内部分生成 pocket（圆形→裁剪多边形；矩形/多边形同样支持）
- 不再因为 insidePartBounds 整块丢弃；新增 sketch_clipped 标记，裁剪产生的的边界直角不会被“内角圆弧不足”误跳过
- 实测：100×80 顶面画超出右边界约一半的圆 → 边界内半圆正常切除；不再只剩一个轮廓
- 侧面派生特征仍红标跳过（三轴不能侧向下刀）

## v0.9.1 — 2026-12-17

### 修掉“明明有侧面特征却说暂无加工工序”
- chk_no_ops：如果操作全被跳过，不再说“尚未添加特征”；改为「当前 N 道工序全被跳过（如侧面 2D 草图特征：三轴不能侧向下刀）」，并列出跳过原因
- 侧面的 isSideFace 判定补 normal/标签：导入 STL/STEP 模型的侧面也识别为侧面（此前只认 face_front 等内置面，会当成顶面草图）

## v0.9.0 — 2026-12-17

### 侧面草图特征不再跑到顶面
- 所有顶面类渲染循环跳过 sketch_plane_is_side 的特征，不再按顶面投影显示
- 新增侧面特征显示：按所选面（前/后=YZ-XZ，左/右=Y-Z 坐标）在侧面画体积——切除=蓝色半透明向里、凸台=橙色半透明向外；圆/矩形/圆角/多边形/槽都支持
- 超边轮廓用 Sutherland-Hodgman 裁剪到该面 120×120 边界内，剩余部分继续显示（不再整块消失）
- 侧面 CAM 仍按此前规则红标跳过（三轴立式不能侧向下刀），建模保留

## v0.8.2 — 2026-12-17

### 建模自由：侧面草图允许拉伸切除/凸台；做不了刀路就红标跳过
- 撤回 v0.8.1 的“侧面拉伸禁止”：侧面草图可正常画、可拉伸切除/拉伸凸台
- 侧面草图生成的特征带 sketch_plane_id + sketch_plane_is_side；CAM 遇到侧向特征 → 红轮廓 + skipped（chk_skipped 警告），不生成 G 代码、不阻断其余工序；提示翻面/换装夹后加工
- 顶面飞面仍把凸台当障碍抬 Z 绕过（包括侧面草图生成的 boss）
- 水平面（孔底/型腔底等）草图不算侧面，不误跳过

## v0.8.1 — 2026-12-17

### 修正面绑定 2D 草图的尺寸/坐标轴
- 2D 画板按所选面用真实尺寸：顶/底 X×Y（100×80）、前/后 X×Z（100×20）、左/右 Y×Z（80×20）；尺寸文字与坐标轴联动
- 侧面草图隐藏顶视特征/毛坯底图；竖直 3 轴不能直接侧向下刀 → 侧面点拉伸会明确提示（不再错误按顶面向下切）
- 双击面改为 pointerup 450ms 同面判定，修双击侧面不进入草图的 bug
- 3D→2D 过渡改 0.62s 多段缓动（56°→12°→3°→0），不再硬切
- BrowserTree 层级提到 z-50：2D 草图打开后左侧工程树展开不再被遮挡

## v0.8.0 — 2026-12-17

### 面绑定 2D 草图工作流
- 2D草图入口（「2D 草图画板」「2D 草图」「工程树」）必须先选中一个面：没选面只提示「请先在 3D 视口点选要画草图的面…」，不直接进草图
- 双击 3D 面（内置面或导入模型面）→ 直接进入该面的 2D 草图
- 3D→2D 铺平过渡动画（perspective rotateX，0.44s）；退出也有回缩动画
- 多面草图：SketchEntity 新增 sketch_plane_id；打开某面只显示该面的草图（没有归属的旧草图兼容显示），写回/撤销时保留其它面的草图；自定义模型竖向面 id 加 x/y 区分

## v0.7.5 — 2026-12-17

### 修复：STL 外壳自动 3D 曲面导致重算很久/页面卡死
- 自动添加的 3D 曲面默认改粗步距（开粗 step_down/step_over ≥ 2mm、水线 step_down ≥ 1mm；用户手动改的 override 优先）
- 60×40×20 外壳样例：60,894 段 / 12.9MB → 11,204 段 / 2.4MB；重算 0.9s → 0.17s，浏览器加载约 1.1s
- 底部「重算刀路… 已 Ns」实时已用时；超过 5s 提示 3D 曲面会久一点、请勿关闭页面

## v0.7.4 — 2026-12-17

### STL/STEP 3D 外壳导入不再只洗边
- 之前 STL 导入默认只有 top_face + 包围盒外轮廓（只有飞面+洗边）；3D 曲面加工只在第1步「3D 曲面加工(Beta)」里手动加
- 现在：导入带三角网格的零件后检测高度场起伏，有起伏（开口外壳/凹腔）且没有 2.5D 孔/型腔特征 → 自动追加「3D 曲面等高开粗 surface_rough」+「3D 等高（水线）精加工 surface_waterline」，notes 给出提示
- 平顶盒子/薄板（高度场平坦）不会误加；有孔/型腔/凸台的 STEP 仍走原 2.5D 自动识别，可手动点一键推荐
- 提醒：3D 曲面是高度场近似（每个 XY 只取最高 Z），适合开口朝上的外壳；封闭内腔/倒扣/多值曲面仍做不了

## v0.7.3 — 2026-12-17

### 纠正 v0.7.2：凸台不是跳过工序，而是飞面到凸台处抬 Z 避开
- 撤回 0.7.2 的 boss_mill skipped：凸台工序仍生成并按轮廓走刀，不再画红/跳过
- 凸台高 > 顶面 +Z 时，顶面飞面仍按各层抬 Z 避让（不切平凸台）；只是毛坯顶高度不够，凸台最多保留约 top_allow 高
- chk_boss_stock 保持 warning（不 error、不拦导出）：明确提示「飞面已抬 Z 避开，但凸台只能保留约 X mm」；要完整凸台就把「顶面 +Z」调到 ≥ 凸台高

## v0.7.2 — 2026-12-17

### 毛坯顶面不够高：自动跳过凸台，不再报错拦整单
- 凸台高 > 第2步「顶面 +Z」时：不再 chk_boss_stock error/can_export=false；改为 boss_mill 工序 skipped（红色轮廓 + 已跳过原因），顶面飞面不再避让该凸台、照常飞平（不会留残柱）
- chk_skipped / chk_boss_stock 改 warning；底部与 Step4 显示黄色「有 N 项已跳过 · 可导出其余（未完整加工）」，不再显示「安检通过」；导出前仍弹确认
- 其余可加工工序仍可导出

## v0.7.1 — 2026-12-17

### 凸台高度报错说明对齐 UI
- chk_boss_stock 的文案改为用户实际看得到的「第 2 步 顶面 +Z」，并说明：刀路避让只是不切凸台，不代表毛坯顶有足够高的料
- 提示固定尺寸模式改「毛坯厚 Z」不会自动改「顶面 +Z」，两处要一起改

## v0.7.0 — 2026-12-17

### 剩余形状一致性修复
- 多边形/圆角凸台 boss_mill 按真实轮廓（Shapely 向外偏置刀半径）走，不再用外接矩形
- 型腔内有凸台（岛）会避让：Shapely 轮廓并行环切 + 每圈抬刀，不会切到岛；无空间时报错
- L 型/异形外轮廓按「毛坯角到轮廓最大距离」铺满清余料圈，凹口不再留下未切材料
- 多边形 pocket 改用 Shapely 真等距内缩，替代「向质心等比缩放」（圆角矩形线弧型腔不再过切）
- 飞面凸台避让按 z 层判定：z 高于凸台顶时可整面飞过，只有低于凸台顶的层绕岛（矮凸台不会被留成整柱）
- 草图多边形「切除型腔内 R 角」真正生效：按 R 生成圆角 polygon_points（R=0 仍是尖角并跳过）

### AI
- AI 建模请求现传当前刀具目录；文字点名「用 T5 刀 / Ø6 立铣刀」不再必须 @ 才生效

## v0.6.5 — 2026-12-17

### 其他形状审计修复
- 圆弧槽 / 旋转槽 / 弯曲路径槽：之前 slot_strategy=auto 会误走「X 向直槽摆线」分支导致形状变直；带 engrave_strokes/polygon_points 的槽现在走 slot_mill 的真实曲线路径
- 圆角矩形 pocket：取消 R 的 45% 上限（之前 60×40 R15 只切出 R≈11.8）；现在精修圆角按 R-刀半径 走准
- AI Agent / 全局 AI 的 override 提示词补上 feed_ramp / max_feed_xy / ramp_angle_deg

## v0.6.4 — 2026-12-17

### 修复「已跳过却显示安检通过·可导出」
- chk_skipped 从 warning 升级为 error：只要有工序被跳过，can_export=false，底部状态显示「存在 N 项拦截 · 点击查看」，第 4 步显示「已拦截导出」，导出接口也会拒绝
- 被跳过区域没加工，绝不能算安检通过；修好特征（换小刀 / 内角 R≥刀半径）后再导出
- 多边形特征只按真实 polygon + 开运算判定，不再受旧 corner_radius 误标影响

## v0.6.3 — 2026-12-17

### 为什么尖角三角形仍然走刀：草图多边形 corner_radius 被误标为 4
- 草图「多边形型腔」错误继承了 extruder 默认圆角 R=4，但 polygon_points 实际是尖角 → 之前只看 corner_radius 的检查被绕过，仍生成圆角三角形
- 多边形特征 corner_radius 改为 0；后端用 Shapely 开运算（内缩刀半径再外扩）校验真实可切形状：尖角/小 R 角会被切圆 → 判定内角圆弧不足并跳过
- 旧工程里已存 corner_radius=4 的尖角多边形也能被识别跳过

## v0.6.2 — 2026-12-17

### 「已跳过」不再静默提示
- Step3 顶部红色横幅：列出全部被跳过工序及原因（不生成 G 代码）；工序卡加「已跳过」徽标并常显原因，不再需要点图标才看到
- 导出 G 代码前若有被跳过工序 → 弹窗确认（取消则不导出）；第 4 步的已跳过警告与红线图例保留

## v0.6.1 — 2026-12-17

### 尖角型腔不再强行切圆角三角形
- 修正：`corner_radius=0` 的尖角此前绕过了“内圆角不足”检查，圆刀会把它切成圆角三角形 → 现在 R=0 或 R < 刀半径都判定为无法与建模一致，跳过该工序并红色轮廓提示
- 大三角形只要还是尖角也一样跳过（不是只看放不放得下刀）；若设计要圆角，请把内角 R 设到 ≥ 刀半径

## v0.6.0 — 2026-12-17

### 进给参数再补全：斜插角度 + 转角进给读数
- OperationOverride 新增 ramp_angle_deg（0.5~45°）；Step3 型腔工序卡新增「斜插角度 (°)」，按角度反算螺旋/斜插坡道半径（留空=自动）
- 「拐角减速 %（转角进给）」现在直接显示 ≈ 实际转角进给 F = 精修进给 × 百分比
- AI 审查 / Agent / 全局 AI 白名单支持 ramp_angle_deg

### 空刀路 / 无法连接路径的警告
- 新增 chk_toolpath_health：空刀路（0 段切削移动）或相邻切削段首尾不相接 → Step4 黄色警告，不让它冒充已加工
- 空刀路只警告不阻断其余有效工序导出；Step4 读图说明补充「红色轮廓=已跳过」

## v0.5.9 — 2026-12-17

### 无法加工的小特征：跳过 + 红色轮廓
- 多边形型腔「内切空间不足」（小三角形等）不再强行生成刀路/不再过切：标记 skipped，用红色轮廓 + 图例「已跳过(红)」提示
- 被跳过工序不进入 G 代码 / 仿真，其余工序可继续导出；第 4 步体检新增「已跳过的无法加工工序」警告

### 凸台避让（顶面飞面）
- 顶面飞面行切遇到凸台自动断开、抬刀跨过，不再从凸台顶面扫过去将其整平

### 矩形外轮廓带 R 角
- 矩形 edge_fillet / corner_fillets > 0 时，外轮廓改用真实圆角路径（Shapely offset），不再切尖角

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
