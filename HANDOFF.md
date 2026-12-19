# AICNC Studio 交接文档（2026-12-20，v0.9.117）

> 交接范围：上一任 AI 接手时仓库在 **v0.9.76**（commit `721b11b`），现在 **v0.9.117**（commit `00005ea`）。
> 期间新增：**41 个 commit、47 个文件、+5137 / −299 行**。

## 0. 一眼看全

| 项 | 值 |
|---|---|
| 本地目录 | /Users/shashademac/Desktop/AICNC |
| 远端 | https://github.com/liuxinlongwa-hue/aicnc-studio.git（main） |
| 当前版本 | frontend/package.json & backend FastAPI **0.9.128**；tag `v0.9.128`（已清理旧历史 tag，仅保留最新稳定版） |
| 技术栈 | 前端 React 18 + TS + Vite + three.js；后端 FastAPI + pydantic + shapely 2.2.0（+ OCC 实体内核可选） |
| 测试 | 前端 vitest 30 文件 / **121 条**（~1s）；后端 unittest **221 条**（实测 **~8-9s**） |
| 本地服务 | Vite dev http://127.0.0.1:5173；uvicorn 127.0.0.1:8000（无 --reload） |
| AI | 后端 .env 里有 DeepSeek key（deepseek-flash，AI 参数优化 / 流式建模会真调） |

## 1. 常用命令 / 发布流程

```bash
cd frontend && npx tsc --noEmit && npx vitest run && npx vite build --outDir /tmp/aicnc_build_checkNN --emptyOutDir
cd backend && .venv/bin/python -m unittest discover -s tests

# 每版：CHANGELOG.md 顶部插新段 + frontend/package.json version +1 → git commit/tag/push → gh release create
# 后端改动后必须重启（没有 --reload；旧的 nohup 进程可能不在 job 列表里）
PID=$(lsof -ti tcp:8000 -sTCP:LISTEN | head -1); kill $PID
cd backend && nohup .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 > /tmp/aicnc_uvicorn.log 2>&1 &
curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/api/health   # 要 200
```

> Playwright 冒烟脚本在 /private/tmp/aicnc_pw（playwright-core 1.66.0，channel chrome headless）；关键数据：user_part_full.json（45×58×5 件）、p2_workspace_ok.json（18 把刀）。

## 2. 本次新增功能（v0.9.77 → v0.9.117 逐版）

### 2.1 刀路显示 / 3D 交互拾取
- v0.9.77 快移线开关、按工序分色+悬停只亮该工序、已切更亮/未切更淡
- v0.9.83 修按钮右半边点不动（ViewCube 容器 pointer-events）；点击阈值 5→8px；孔口环收窄
- v0.9.84 面拾取板铺满整面；v0.9.85 边/角命中范围、高亮管/球调细 + 任意可拾取对象 hover 变色
- v0.9.86 长圆槽不再生成「型腔内角」拾取体；v0.9.87 slot 圆角弧顶边补拾取
- v0.9.88 遮挡优先：顶面拾取板按孔/槽挖洞 + getHit 最近距离优先（≤0.8mm 才比 pickPriority）；整圈侧壁 / 整圈顶口边 geomRef 合一
- v0.9.89-0.92 slot 顶口边闭环 Tube、内壁整圈 ribbon、内缩 0.08 消 z-fighting
- v0.9.93 螺纹孔 3/4 圈绿线图例（GB/T 4459.1）
- v0.9.94 底面拾取板按通孔挖洞
- v0.9.95-0.103 跨边界孔洞裁剪（SH → shapely）、polygon_points 真实轮廓、底面镜像 scale(1,-1,1)、polygon 侧壁按轮廓等
- v0.9.116 facePlateGeometry.ts holes 冲突检测（重叠/交叉/包含→跳过）+ polygonOffset
- v0.9.117 共面高亮 z-fight 闪烁：6 处高亮材质统一 makeFacePlateHighlightMaterial（polygonOffset −4/−4）、型腔底面按圆角轮廓

### 2.2 AI 建模 / AI 推荐
- v0.9.79 AI 参数优化上下文加 status/warnings
- v0.9.80 AI 推荐扩到选刀+策略：suggested_tools（一键加刀）、item 可带 slot_strategy / hole_strategy / tool_id 变 overrides、tools 上下文补 id
- v0.9.81 近满刀切槽 → 后端确定性 suggested_tools（Ø0.72×槽宽）
- v0.9.112 AI 流式建模状态行过滤原始 JSON delta（streamPreview.ts）
- v0.9.114 清空后 has_body 没补回 true → _infer_has_body / partBodyState.ts；deepseek reasoning 吃光 token → low + 8192 重试
- v0.9.115 「至少20个特征」只回3个：重试阶梯 high4096→low8192→low16384→low32768；_requested_feature_count 解析「至少N个特征」；在线/离线确定性补齐；_sanitize_ai_part 局部避让
- v0.9.116 尺寸变更后仍把旧特征补回 → 42 特征 holes 重叠 earcut 炸：_guard_rebuild_against_regression 尺寸变化>0.5mm 视作整件重做

### 2.3 几何 / 刀路算法（shapely 化）
- v0.9.104 sketch_clipped 刀路 polygon 裁到工件边界（不再走完整圆）
- v0.9.105 _clip_poly_rect 改 shapely intersection；v0.9.108 MultiPolygon 取最大块
- v0.9.106 ring 策略边界开口许可区 → 内尖角残料 4.30 → 0.1255 mm²；v0.9.107 adaptive 摆线同样修
- v0.9.108 圆弧弦高 ≤0.01mm 自适应采样：frontend/src/utils/arcSampling.ts + backend/app/services/arc_sampling.py；_clip_poly_rect 弧段圆拟合重采样；buffer quad_segs 自适应
- v0.9.110 slot_trochoidal 精修按 corner_radius 走圆角；cavLiner 的 slot 轮廓改 corner_radius

### 2.4 仿真（dexel stock sim）
- v0.9.109 simCavityLiner.ts：型腔 liner 轮廓裁回工件边界 + 顶口 rim 条带（盖 dexel aaRim 过渡带）
- v0.9.110 materialRemoval cutState 修复（同深度精修不刷新 state → 槽底绿斑混色）；陡坡平滑只许压低
- v0.9.111 cavLiner 已切深度白名单补 slot_trochoidal；liner 按 currentTopSurfaceY() 贴真实顶面
- v0.9.113 清空后 has_body=false 网格不贴坐标系 → viewportGrid.ts（空文档 grid y=−0.05）
- v0.9.82 「多层 dexel 倒扣体检」自动运行；v0.9.78/82 常驻提醒降级不涂黄；v0.9.77 toolMesh 看门狗

### 2.5 UI / 体验
- v0.9.100 2D 草图底部 AI 条默认折叠
- v0.9.113 AI 聊天文字挤成一团 → AIChatMessageContent.tsx（flex-col / break-words / min-w-0）

## 3. 期间新增关键文件
- backend/app/services/arc_sampling.py；测试 test_arc_resolution.py、test_sketch_clipped_pocket_corner.py、test_slot_trochoidal_corner.py、test_clear_then_build_has_body.py、test_feature_count_retry.py、test_messy20_guard.py 等
- frontend/src/utils/: arcSampling.ts、simCavityLiner.ts、facePlateGeometry.ts（+fixture/test）、partBodyState.ts、viewportGrid.ts、streamPreview.ts
- frontend/src/components/AIChatMessageContent.tsx

## 4. 关键概念
- PartModel: features、has_body、has_stock、thickness_z、stock_z、stock_top_allowance、origin_mode
- FeatureItem: type(hole/slot/pocket/boss/top_face/engrave…)、x/y/diameter/length/width/depth/through/corner_radius、**polygon_points**（绝对模型坐标）、**sketch_clipped**（超边裁剪）、sketch_plane_is_side、enabled、thread_spec…
- 有启用实体特征 → has_body 必须 true（_infer_has_body / inferHasBody）
- 拾取：faceDefs、makeFacePlateGeo（ShapeGeometry holes）、getHit（先距离最近，≤0.8mm 内再比 pickPriority）、geomRef 统一 id、hover __hovSaved、polygonOffset 防 z-fight
- 仿真：materialRemoval 的 carveChord/cutState(0/1/4)、stockSimRef、cavLiners、aaRim 需 rim 条带盖
- AI: /api/ai/build-from-prompt[/stream]、/api/ai/optimize-params、suggested_tools、overrides(slot_strategy/hole_strategy/tool_id)、_guard_rebuild_against_regression、_enrich_feature_count_from_prompt

## 5. 血泪教训
1. 改完跑全量测试（前端 tsc+vitest、后端 unittest `100s）
2. 别做全局字符串替换——v0.9.95 把 shape.holes.push(hp) 在 helper 内也替成自调用 → 无限递归白屏（v0.9.96 热修）
3. 3D 拾取问题多来自共面 z-fight、earcut holes 重叠、裁剪不一致、priority 不分远近
4. shapely intersection 可能 MultiPolygon/空 → 取最大块 + 处理空
5. 仿真锯齿来源：polygon_points 离散精度、dexel aaRim、cavLiner 白名单、liner 是否被 sketch_clipped 裁剪
6. deepseek-flash reasoning 吃光 max_tokens → content 空 (finish_reason=length) → 阶梯重试 + 离线兜底；JSON-object 流式 delta 是原始 JSON，别直接显示
7. 改完发布后重启 uvicorn（8000），curl /api/health 200；Vite 5173 有 HMR
8. 每次发版：tag v0.9.XXX + gh release + CHANGELOG + package.json version
9. Playwright 用 1500×1000 视口；用户是 2560×1430@2x → CSS 宽 1280，有布局问题只在 1280 复现

## 6. 已知遗留 / 风险
- `clip_poly_rect_full` 已支持 MultiPolygon 与内孔（`interiors`）；旧 `_clip_poly_rect` 仍保留取最大块以兼容调用方
- 型腔底↔槽底交界 dexel aaRim 法线混色带仍有一点台阶（着色法线，非轮廓）
- 尚未统一为完整 shapely 几何内核（顶面拾取板 TS ShapeGeometry，后端 shapely/Python 未共用一份轮廓）
- 生产可用性：试制级。没有第三方 G-code 验证器、无工艺追溯、仅 3 轴、仅 FluidNC 750W + 三菱 M60/M70 验过。上生产前需黄金样件 + 外部验证 + 首件试切
- CI：仓库已配置 `.github/workflows/ci.yml`（push/PR 自动跑后端 unittest 与前端 tsc/vitest/build）
