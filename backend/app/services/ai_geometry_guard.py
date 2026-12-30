"""AI 建模几何清洗、防复原守卫、特征数量解析与自检（从 ai_service.py 抽离）。"""
from __future__ import annotations

import math
import re
from typing import Optional

from app.data.presets import MATERIALS
from app.models.schemas import (
    ClarificationOption,
    ClarificationPrompt,
    FeatureItem,
    PartModel,
    SketchEntity,
)
from app.services.cad_compiler import (
    _clip_polygon_to_rect,
    build_rotated_slot_polygon,
    compile_parametric_spec,
)

def _infer_regular_polygon_sides(text: str) -> Optional[int]:
    """从特征名称、备注或用户描述中识别正多边形边数（防止 LLM 只写“六角盲腔”却漏掉 polygon_points）。"""
    if not text:
        return None
    low = text.lower()
    if any(k in low for k in ("六角", "六边", "hex", "hexagon")):
        return 6
    if any(k in low for k in ("八角", "八边", "oct", "octagon")):
        return 8
    if any(k in low for k in ("五角", "五边", "pent", "pentagon")):
        return 5
    if any(k in low for k in ("三角", "三边", "triangle")):
        return 3
    m = re.search(r"正?\s*(\d+)\s*(?:边形|角形)", text)
    if m:
        n = int(m.group(1))
        if 3 <= n <= 16:
            return n
    return None


def _build_regular_polygon_points(
    cx: float,
    cy: float,
    radius: float,
    sides: int,
    rotation_deg: float = 0.0,
) -> list[list[float]]:
    """按外接圆半径与边数确定性生成逆时针正多边形顶点 [[x, y], ...]，零三角计算误差。"""
    n = max(3, min(16, int(sides)))
    r = max(1.0, float(radius))
    rot = math.radians(rotation_deg)
    return [
        [
            round(cx + r * math.cos(rot + 2.0 * math.pi * k / n), 2),
            round(cy + r * math.sin(rot + 2.0 * math.pi * k / n), 2),
        ]
        for k in range(n)
    ]


def _sanitize_ai_part(part: PartModel) -> tuple[PartModel, list[str]]:
    """
    AI 建模后置几何与物理一致性核验（确定性几何内核守门员）：
    1. 盲孔 vs 通孔强校验（depth < thickness_z - 0.6 强制 through=False）；
    2. 大孔（> Ø12mm）自动默认 helical_bore；
    3. 多边形/六角形自动合成与顶点同步：凡特征为正多边形但缺少 polygon_points，确定性生成精确 N 边形顶点，并在坐标收敛时同步平移顶点；
    4. 坐标边界、圆角半径与最小壁厚保护 + 自动错开重合的多孔。
    """
    notes: list[str] = []
    holes = [f for f in part.features if f.type == "hole"]

    # 检查大孔是否导致工件过小放不下（例如两个 Ø30 孔至少需要 2*30 + 24 = 84mm 长、30 + 16 = 46mm 宽）
    if holes:
        max_d = max((h.diameter or 8.0) for h in holes)
        min_needed_y = max_d + 16.0
        min_needed_x = max_d + 16.0
        if len(holes) == 2:
            d_sum = sum((h.diameter or 8.0) for h in holes)
            min_needed_x = max(min_needed_x, d_sum + 26.0)
        if part.length_x < min_needed_x:
            part.length_x = round(min_needed_x + 10.0, 1)
            part.stock_x = max(part.stock_x, part.length_x + 4.0)
            notes.append(f"为保证孔间与边缘安全壁厚，已自动将零件长度调整至 {part.length_x:g}mm。")
        if part.width_y < min_needed_y:
            part.width_y = round(min_needed_y + 10.0, 1)
            part.stock_y = max(part.stock_y, part.width_y + 4.0)
            notes.append(f"为保证孔径边缘安全壁厚，已自动将零件宽度调整至 {part.width_y:g}mm。")

    lx, ly, lz = part.length_x, part.width_y, part.thickness_z

    # 修复盲孔/通孔标记、大孔螺旋策略及单孔越界
    for f in part.features:
        if f.type == "hole":
            d = max(1.0, float(f.diameter or 8.0))
            f.diameter = d
            if f.depth >= lz - 0.5:
                f.depth = lz
                f.through = True
            else:
                f.through = False
            if d > 12.5 and f.hole_strategy == "auto":
                f.hole_strategy = "helical_bore"
            margin = d / 2.0 + 4.0
            f.x = round(min(max(f.x, margin), max(margin, lx - margin)), 2)
            f.y = round(min(max(f.y, margin), max(margin, ly - margin)), 2)
        elif f.type in ("pocket", "slot", "boss"):
            inferred_sides = _infer_regular_polygon_sides(f"{f.name} {f.notes}") if f.type in ("pocket", "boss") else None
            base_dim = max(float(f.diameter or 0.0), float(f.length or 0.0), float(f.width or 0.0))
            if inferred_sides and len(f.polygon_points) < 3:
                dia = min(min(lx, ly) - 8.0, max(4.0, base_dim or 20.0))
                f.length = round(dia, 2)
                f.width = round(dia, 2)
                f.corner_radius = 0.0
                f.polygon_points = _build_regular_polygon_points(f.x, f.y, dia / 2.0, inferred_sides)
                if f.type == "boss":
                    f.boss_shape = "polygon"
                notes.append(f"已自动按精确正{inferred_sides}边形几何补全「{f.name}」顶点。")
            if f.type == "boss":
                if len(f.polygon_points) >= 3:
                    f.boss_shape = "polygon"
                f.depth = max(0.5, min(60.0, f.depth))
                f.through = False
            else:
                if f.type == "slot" and f.span_axis in ("x", "y"):
                    # 贯通槽：保持横贯整件的完整几何，绝不做边界内缩/居中夹紧（否则会变回中间短矩形）
                    axis = f.span_axis
                    sw = round(min(max(2.0, float(f.width or 8.0)), max(2.0, (ly if axis == "x" else lx) - 2.0)), 2)
                    f.width = sw
                    f.depth = min(lz, max(0.5, f.depth))
                    f.through = f.depth >= lz - 0.4
                    f.slot_strategy = "linear_ramp"
                    if axis == "x":
                        f.x, f.y = round(lx / 2.0, 2), round(min(max(f.y, sw / 2.0 + 0.1), max(sw / 2.0 + 0.1, ly - sw / 2.0 - 0.1)), 2)
                        f.length = round(lx, 2)
                        stroke = [[0.0, f.y, 0.0], [round(lx, 2), f.y, 0.0]]
                        if len(f.polygon_points) < 3:
                            raw = build_rotated_slot_polygon(lx / 2.0, f.y, lx + sw, sw, 0.0)
                            f.polygon_points = _clip_polygon_to_rect(raw, lx, ly)
                    else:
                        f.x, f.y = round(min(max(f.x, sw / 2.0 + 0.1), max(sw / 2.0 + 0.1, lx - sw / 2.0 - 0.1)), 2), round(ly / 2.0, 2)
                        f.length = round(ly, 2)
                        stroke = [[f.x, 0.0, 0.0], [f.x, round(ly, 2), 0.0]]
                        if len(f.polygon_points) < 3:
                            raw = build_rotated_slot_polygon(f.x, ly / 2.0, ly + sw, sw, 90.0)
                            f.polygon_points = _clip_polygon_to_rect(raw, lx, ly)
                    if not f.engrave_strokes:
                        f.engrave_strokes = [stroke]
                    continue
                pw = min(lx - 8.0, max(4.0, float(f.length or 30.0)))
                ph = min(ly - 8.0, max(4.0, float(f.width or 20.0)))
                f.length = round(pw, 2)
                f.width = round(ph, 2)
                f.depth = min(lz, max(0.5, f.depth))
                f.through = f.depth >= lz - 0.4
                old_x, old_y = f.x, f.y
                f.x = round(min(max(f.x, pw / 2.0 + 3.0), max(pw / 2.0 + 3.0, lx - pw / 2.0 - 3.0)), 2)
                f.y = round(min(max(f.y, ph / 2.0 + 3.0), max(ph / 2.0 + 3.0, ly - ph / 2.0 - 3.0)), 2)
                if len(f.polygon_points) >= 3:
                    dx, dy = f.x - old_x, f.y - old_y
                    if abs(dx) > 1e-4 or abs(dy) > 1e-4:
                        f.polygon_points = [[round(pt[0] + dx, 2), round(pt[1] + dy, 2)] for pt in f.polygon_points]
                else:
                    max_r = min(pw, ph) * 0.48
                    if f.corner_radius > max_r:
                        f.corner_radius = round(max_r, 2)
        elif f.type in ("top_face", "contour"):
            f.x = round(lx / 2.0, 2)
            f.y = round(ly / 2.0, 2)
            f.length = lx
            f.width = ly

    # 检测并自动排开相互重叠的孔（常见 AI 失误：把两个孔都放在中心点）
    # 只对比启用孔：清空后残留的 enabled=false 占位不算实体，也不该把真实孔位挤走。
    active_holes = [h for h in holes if h.enabled]

    def _hole_overlap(a: FeatureItem, b: FeatureItem) -> bool:
        dist = math.hypot(a.x - b.x, a.y - b.y)
        return dist < ((a.diameter or 8.0) + (b.diameter or 8.0)) / 2.0 + 3.0

    if len(active_holes) >= 2:
        has_overlap = any(
            _hole_overlap(active_holes[i], active_holes[j])
            for i in range(len(active_holes))
            for j in range(i + 1, len(active_holes))
        )
        if has_overlap:
            # 旧版一有冲突就把全部孔沿中心线重新排成一列（15 个孔间距 2.8mm 全叠一起）——太粗暴。
            # 先只挪冲突孔：绕原位按 3mm 环、24 方向找最近可放位置（避让其他孔与型腔/槽），
            # 找不到才退回旧的整列排布。
            _block_boxes = [b for b in (
                _feature_bbox_2d(f) for f in part.features if f.enabled and f.type != "hole"
            ) if b is not None]
            moved = 0
            for h in active_holes:
                if not any(_hole_overlap(h, o) for o in active_holes if o is not h):
                    continue
                r = (h.diameter or 8.0) / 2.0
                m = r + 4.0
                spot = None
                for ring in range(1, 20):
                    rad = ring * 3.0
                    for k in range(24):
                        ang = 2.0 * math.pi * k / 24.0
                        cx = round(h.x + rad * math.cos(ang), 2)
                        cy = round(h.y + rad * math.sin(ang), 2)
                        if cx < m or cy < m or cx > lx - m or cy > ly - m:
                            continue
                        if any(o is not h and math.hypot(cx - o.x, cy - o.y) < r + (o.diameter or 8.0) / 2.0 + 3.0 for o in active_holes):
                            continue
                        if any(not _boxes_clear((cx - r, cy - r, cx + r, cy + r), ob, 1.0) for ob in _block_boxes):
                            continue
                        spot = (cx, cy)
                        break
                    if spot is not None:
                        break
                if spot is not None:
                    h.x, h.y = spot
                    moved += 1
            if moved:
                notes.append(f"检测到孔重叠，已将 {moved} 个冲突孔移到最近可用位置。")
            still = any(
                _hole_overlap(active_holes[i], active_holes[j])
                for i in range(len(active_holes))
                for j in range(i + 1, len(active_holes))
            )
            if still:
                n = len(active_holes)
                for idx, h in enumerate(active_holes):
                    h.x = round(lx * (idx + 1) / (n + 1), 2)
                    h.y = round(ly / 2.0, 2)
                notes.append(f"检测到 AI 初始排布的 {n} 个孔存在重叠，已自动沿中心线均匀错开排布。")

    # 同步毛坯形状与尺寸，避免矩形工件残留圆形棒料毛坯（“圆套长方体”）
    if part.part_shape == "rectangular" and part.stock_shape == "cylindrical":
        part.stock_shape = "rectangular"
        part.stock_diameter = None
    elif part.part_shape == "circular" and part.stock_shape == "cylindrical":
        d_stock = max(lx, ly) + 6.0
        part.stock_diameter = max(part.stock_diameter or 0.0, d_stock)
        part.stock_x = part.stock_diameter
        part.stock_y = part.stock_diameter

    part.stock_x = max(part.stock_x, lx)
    part.stock_y = max(part.stock_y, ly)
    part.stock_z = max(part.stock_z, lz + part.stock_top_allowance)
    return part, notes


def _sync_sketches_with_features(part: PartModel) -> PartModel:
    """参数化草图与 3D 特征双向同步：跟随特征位置/尺寸变化并自动清理已失效的残留草图印子。"""
    if not part.sketch_entities:
        return part
    feat_map = {f.id: f for f in part.features}
    next_sk: list[SketchEntity] = []
    changed = False
    for sk in part.sketch_entities:
        if not sk.linked_feature_id:
            next_sk.append(sk)
            continue
        feat = feat_map.get(sk.linked_feature_id)
        if feat is None:
            changed = True
            continue
        if sk.kind == "circle":
            nd = feat.diameter if feat.diameter is not None else (sk.diameter or 10.0)
            ncx, ncy = round(feat.x, 2), round(feat.y, 2)
            if sk.cx != ncx or sk.cy != ncy or sk.diameter != nd:
                changed = True
                next_sk.append(sk.model_copy(update={"cx": ncx, "cy": ncy, "diameter": nd, "label": f"圆 Ø{nd:g}"}))
            else:
                next_sk.append(sk)
        elif sk.kind in ("rect", "slot"):
            nw = feat.length if feat.length is not None else (sk.width or 20.0)
            nh = feat.width if feat.width is not None else (sk.height or 16.0)
            ncx, ncy = round(feat.x, 2), round(feat.y, 2)
            nr = feat.corner_radius
            if sk.cx != ncx or sk.cy != ncy or sk.width != nw or sk.height != nh or sk.corner_radius != nr:
                changed = True
                next_sk.append(sk.model_copy(update={"cx": ncx, "cy": ncy, "width": nw, "height": nh, "corner_radius": nr}))
            else:
                next_sk.append(sk)
        elif sk.kind == "polygon" and len(sk.points) >= 3:
            xs = [p[0] for p in sk.points]
            ys = [p[1] for p in sk.points]
            dx = feat.x - (min(xs) + max(xs)) / 2.0
            dy = feat.y - (min(ys) + max(ys)) / 2.0
            if math.hypot(dx, dy) > 0.05:
                changed = True
                next_sk.append(sk.model_copy(update={"points": [[round(p[0] + dx, 2), round(p[1] + dy, 2)] for p in sk.points]}))
            else:
                next_sk.append(sk)
        else:
            next_sk.append(sk)
    return part.model_copy(update={"sketch_entities": next_sk}) if changed else part


def _detect_prompt_ambiguity(
    prompt: str,
    current_part: Optional[PartModel],
) -> Optional[ClarificationPrompt]:
    """
    在真正修改 3D 模型前，先识别高频 CNC 工程歧义（如多孔“边缘距离”究竟指两孔之间还是距工件边缘、
    “倒角”究竟指 45° C 斜角还是圆润 R 圆角），主动返回可点击选项请用户确认，避免 AI 盲目猜测。
    """
    p = (prompt or "").strip()
    if not p:
        return None
    # 若本身是明确澄清后的指令、撤销/删除指令、或用户明确表示“你定/按默认”，直接放行
    if any(k in p for k in ("撤销", "撤回", "重做", "清空", "删掉", "删除", "明确按", "你定", "按默认", "默认就行", "随便", "直接做")):
        return None

    # 歧义 1：多孔 + 模糊“边缘距离 / 边距 / 距离边缘 X mm”
    has_multi_holes = bool(re.search(r"([2-9两二三四五六七八]\s*个?孔|多孔|阵列孔|对孔|双孔|两孔|四孔)", p))
    m_edge_dist = re.search(r"(?:空?边缘距离|距离边缘|边缘距|边距)\s*[为是约]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?", p)
    has_explicit_ref = any(
        k in p
        for k in (
            "两孔之间",
            "两个孔之间",
            "两个孔的边缘",
            "两孔的边缘",
            "孔与孔",
            "孔间",
            "孔净距",
            "孔边缘净距",
            "距离工件边",
            "距工件边",
            "距板边",
            "距外边",
            "距离外边",
            "工件边缘",
            "圆心距",
            "中心距",
            "不是距离工件",
        )
    )
    if has_multi_holes and m_edge_dist and not has_explicit_ref:
        dist_val = m_edge_dist.group(1)
        return ClarificationPrompt(
            question=f"你提到的「边缘距离 {dist_val} mm」具体指哪一种？点选即可直接生成：",
            options=[
                ClarificationOption(
                    label=f"两个孔之间的边缘净距 {dist_val} mm",
                    description=f"孔与孔之间留 {dist_val} mm 实体壁厚（中心距 = 孔径 + {dist_val} mm），整体居中排布",
                    resolved_prompt=f"{p}（明确按：两孔之间的边缘净距为 {dist_val}mm，中心距=孔径+{dist_val}mm，整体居中排布）",
                ),
                ClarificationOption(
                    label=f"孔边缘距离工件外边缘 {dist_val} mm",
                    description=f"每个孔外边贴近零件四周外边，留 {dist_val} mm 边距",
                    resolved_prompt=f"{p}（明确按：孔边缘距离工件外边缘 {dist_val}mm）",
                ),
                ClarificationOption(
                    label=f"两孔圆心中心距为 {dist_val} mm",
                    description=f"孔圆心到孔圆心直接相距 {dist_val} mm（仅适合小孔）",
                    resolved_prompt=f"{p}（明确按：两孔圆心中心距为 {dist_val}mm）",
                ),
            ],
        )

    # 歧义 2：倒角相关歧义（盲孔要求底面/正反面倒角、没给尺寸/形状、或给了尺寸没给 C/R）
    _is_cancel_bevel = bool(re.search(r"取消|去掉|删掉|不要|清零|归零", p))
    _mentions_bevel = bool(re.search(r"倒角|倒斜角|倒圆角", p)) and not _is_cancel_bevel
    if _mentions_bevel:
        _want_bottom = bool(re.search(r"正反面|正反两面|双面|两面|上下两面|上下都|底面|反面|背面|底部", p))
        # 2a. 物理冲突：要求对孔做底面/正反面倒角，但当前零件的孔里存在盲孔（底面未贯通）
        if _want_bottom and current_part is not None:
            _active_holes = [f for f in current_part.features if f.enabled and f.type == "hole"]
            _blind_holes = [
                h for h in _active_holes
                if not h.through and h.depth < current_part.thickness_z - 0.5
            ]
            if _active_holes and _blind_holes and len(_blind_holes) == len(_active_holes):
                return ClarificationPrompt(
                    question="当前零件的圆孔都是盲孔（未打穿），反面没有孔口。你希望怎么处理？",
                    options=[
                        ClarificationOption(
                            label="改成通孔并正反面都倒角（推荐）",
                            description="把圆孔设为贯通全板厚，同时给正面和底面孔口倒角",
                            resolved_prompt=f"{p}（明确按：先把圆孔改为通孔，再正反面同时倒45°直斜角 C1.0）",
                        ),
                        ClarificationOption(
                            label="保持盲孔，仅正面（顶面）倒角",
                            description="不改孔深，只对正面顶口倒角去毛刺",
                            resolved_prompt=f"{p}（明确按：保持盲孔不变，仅对正面顶口倒45°直斜角 C1.0）",
                        ),
                    ],
                )

        # 2b. 说了“倒角 X mm”但未指明 C 45° 斜角还是 R 圆润圆角
        m_bevel = re.search(r"倒角\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?", p)
        has_bevel_kind = bool(
            re.search(r"([CcRr]\s*\d|斜角|45|圆角|圆润|弧角|沉孔|倒圆|圆弧)", p)
        )
        if m_bevel and not has_bevel_kind:
            bv = m_bevel.group(1)
            return ClarificationPrompt(
                question=f"你说的「倒角 {bv} mm」需要哪种加工形状？",
                options=[
                    ClarificationOption(
                        label=f"45° 直斜角（C{bv}）",
                        description="标准机械 45° 斜面去毛刺，用倒角刀加工",
                        resolved_prompt=f"{p}（明确按：45°直斜角 C{bv}）",
                    ),
                    ClarificationOption(
                        label=f"圆润圆弧角（R{bv}）",
                        description="光滑顺手的圆弧过渡，自动配球头刀精修",
                        resolved_prompt=f"{p}（明确按：圆润圆角 R{bv}）",
                    ),
                ],
            )

        # 2c. 只说了“倒角”但既没给倒角尺寸、也没给 C/R 规格
        has_any_bevel_size = bool(re.search(r"(?:[CcRr]\s*\d|\d+(?:\.\d+)?\s*(?:mm|毫米))", p))
        if not has_any_bevel_size and not has_bevel_kind:
            return ClarificationPrompt(
                question="你希望倒多大的角、什么形状？点选即可直接执行：",
                options=[
                    ClarificationOption(
                        label="45° 直斜角 C0.5（常规去毛刺，推荐）",
                        description="机械加工最常用去毛刺规格，手感不割手、不影响配合尺寸",
                        resolved_prompt=f"{p}（明确按：45°直斜角 C0.5）",
                    ),
                    ClarificationOption(
                        label="45° 直斜角 C1.0（明显斜角）",
                        description="清晰可见的 1mm 45° 倒角，适合装配导向与结构件",
                        resolved_prompt=f"{p}（明确按：45°直斜角 C1.0）",
                    ),
                    ClarificationOption(
                        label="圆润倒圆角 R1.0（圆弧过渡）",
                        description="光滑圆弧倒角，适合外观件或防刮手场景",
                        resolved_prompt=f"{p}（明确按：圆润圆角 R1.0）",
                    ),
                ],
            )

    # 歧义 3：在已有零件上明确要求打/钻具体规格的孔（带孔径或数量），但既没说通孔/打穿，也没给深度或螺纹规格
    _add_hole_m = re.search(r"(?:打|钻|加|挖|开|新增|添加)\s*[0-9一二两三四五六七八九十]*\s*个?[^，。；]{0,14}?孔", p)
    _has_hole_size_or_multi = bool(
        re.search(r"(?:Ø|φ|Φ|直径|孔径)\s*\d|[2-9两二三四五六七八九十]\s*个[^，。；]{0,8}?孔", p)
    )
    _has_hole_depth_spec = bool(
        re.search(r"通孔|贯通|打穿|穿孔|穿透|盲孔|深|沉孔|螺纹|攻丝|联动|镜像|复制|阵列|\bM\d|步进电机|NEMA", p, re.IGNORECASE)
    )
    if current_part is not None and _add_hole_m and _has_hole_size_or_multi and not _has_hole_depth_spec and not re.search(r"倒角|倒圆", p):
        half_z = round((current_part.thickness_z if current_part else 20.0) * 0.5, 1)
        return ClarificationPrompt(
            question="这些圆孔需要打穿（通孔）还是做成盲孔？点选即可直接生成：",
            options=[
                ClarificationOption(
                    label="通孔（直接打穿，推荐）",
                    description="贯穿整个板厚，适合过螺栓或定位销",
                    resolved_prompt=f"{p}（明确按：通孔，贯穿整个板厚）",
                ),
                ClarificationOption(
                    label=f"盲孔（深 {half_z:g} mm）",
                    description=f"不打穿底面，孔深取板厚一半（{half_z:g}mm）",
                    resolved_prompt=f"{p}（明确按：盲孔，深 {half_z:g}mm）",
                ),
                ClarificationOption(
                    label="浅盲孔（深 5 mm）",
                    description="浅定位孔/沉头让位，孔深 5mm",
                    resolved_prompt=f"{p}（明确按：盲孔，深 5mm）",
                ),
            ],
        )

    # 歧义 3.5：用户明确给出盲孔深度（如“5毫米深”且没说通孔/打穿），但当前零件厚度 ≤ 该深度（会直接打穿到反面）
    _m_blind_dep = (
        re.search(r"(?:深|深度|挖深|钻深|扎深)\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?", p)
        or re.search(r"(\d+(?:\.\d+)?)\s*(?:mm|毫米)?\s*(?:的)?(?:深|深度)", p)
    )
    if (
        current_part is not None
        and _m_blind_dep
        and ("孔" in p)
        and not re.search(r"通孔|贯通|打穿|穿孔|穿透|倒角|倒圆", p)
    ):
        req_dep = float(_m_blind_dep.group(1))
        if req_dep >= current_part.thickness_z - 0.5 and not re.search(r"(?:厚|厚度)\s*\d", p):
            rec_z = round(max(12.0, req_dep + 8.0), 1)
            return ClarificationPrompt(
                question=f"当前零件厚度只有 {current_part.thickness_z:g} mm，钻 {req_dep:g} mm 深会直接打穿到反面！你希望怎么处理？",
                options=[
                    ClarificationOption(
                        label=f"加厚零件至 {rec_z:g} mm，做成 {req_dep:g} mm 盲孔（推荐）",
                        description=f"保留 {rec_z - req_dep:g} mm 底部壁厚，确保反面完全封死不打穿",
                        resolved_prompt=f"{p}（明确按：把零件厚度加厚到 {rec_z:g}mm，只从正面钻 {req_dep:g}mm 深盲孔，不打穿）",
                    ),
                    ClarificationOption(
                        label="直接按当前厚度打穿（通孔）",
                        description=f"保持 {current_part.thickness_z:g} mm 厚度不变，将孔直接打穿成通孔",
                        resolved_prompt=f"{p}（明确按：直接打穿成通孔）",
                    ),
                ],
            )

    return None




def _guard_rebuild_against_regression(old_part: PartModel, new_part: PartModel, prompt: str) -> tuple[PartModel, list[str]]:
    """防止 AI 整份重吐 part 时“莫名其妙把模型复原”/静默丢掉已有状态。

    - 始终保留 AI 声称之外但不应丢失的状态：夹具、基准孔、原始网格、草图纸、毛坯模式等。
    - 若用户没有说删除/清空/重做/替换，却少了旧特征，就把缺失的旧特征补回。
    """
    notes: list[str] = []
    if old_part.fixtures:
        new_part.fixtures = [f.model_copy(deep=True) for f in old_part.fixtures]
    if old_part.datum_hole_id and not new_part.datum_hole_id:
        new_part.datum_hole_id = old_part.datum_hole_id
    if old_part.custom_mesh_positions and not new_part.custom_mesh_positions:
        new_part.custom_mesh_positions = list(old_part.custom_mesh_positions)
    if old_part.sketch_entities and not new_part.sketch_entities:
        new_part.sketch_entities = [s.model_copy(deep=True) for s in old_part.sketch_entities]
    if not old_part.has_stock:
        new_part.has_stock = False
        new_part.stock_x, new_part.stock_y, new_part.stock_z = new_part.length_x, new_part.width_y, new_part.thickness_z
        new_part.stock_top_allowance = 0.0
    destructive = any(k in (prompt or "") for k in (
        "删除", "删掉", "删了", "去掉", "移除", "清空", "重做", "重置", "从头", "换成", "替换", "不要了",
    ))
    if not destructive:
        known = {f.id for f in new_part.features}
        missing = [f for f in old_part.features if f.id not in known and f.id not in (prompt or "") and f.name not in (prompt or "")]
        _envelope_changed = any(
            abs(a - b) > 0.5
            for a, b in (
                (old_part.length_x, new_part.length_x),
                (old_part.width_y, new_part.width_y),
                (old_part.thickness_z, new_part.thickness_z),
            )
        )
        _shape_changed = old_part.part_shape != new_part.part_shape
        if missing and (_envelope_changed or _shape_changed):
            # 整件尺寸或外形变了（如 90×116×10 → 600×200×20，或同尺寸矩形改圆盘）：
            # 旧特征坐标是相对旧毛坯算的，直接补回会和新件特征大面积重叠，按整件重做处理。
            reason = (
                f"零件外形已由 {old_part.part_shape} 变为 {new_part.part_shape}"
                if _shape_changed and not _envelope_changed
                else f"零件尺寸已由 {old_part.length_x:g}×{old_part.width_y:g}×{old_part.thickness_z:g} "
                     f"变为 {new_part.length_x:g}×{new_part.width_y:g}×{new_part.thickness_z:g}"
            )
            notes.append(
                f"{reason}，按整件重做处理：未沿用 {len(missing)} 个旧特征（旧坐标已不适用，避免与新特征重叠）"
            )
        elif missing:
            new_part.features.extend(f.model_copy(deep=True) for f in missing)
            names = "、".join(f.name for f in missing[:3])
            notes.append(f"已阻止疑似复原：保留了 {len(missing)} 个既有特征（{names}）")
    return new_part, notes


# 不是「会生成 3D 实体」的特征：top_face 只是飞面工序，chamfer_edge / fillet_edge 只是边修饰；
# 清空后残留的禁用占位特征（enabled=false）也不算本体。与前端 partBodyState.ts 的判定保持一致。
_NON_BODY_FEATURE_TYPES = frozenset({"top_face", "chamfer_edge", "fillet_edge"})


def _part_has_enabled_body_geometry(part: PartModel) -> bool:
    """是否存在真正会生成 3D 实体的启用特征（清空后残留的禁用占位特征不算）。"""
    return any(
        f.enabled is not False and f.type not in _NON_BODY_FEATURE_TYPES
        for f in part.features
    )


def _infer_has_body(part: PartModel) -> PartModel:
    """清空（has_body=false）后 AI 建模/草图拉伸新增了启用几何特征 → 自动把本体标志补回 true。

    根因：清空会把 has_body/has_stock 置 false；离线兜底增量分支直接 current_part.model_copy()，
    新特征塞进 part.features 了但 has_body 还是 false；前端 Viewport3D 只在 has_body !== false 时
    渲染实体 → 用户看到「空坐标系（待草图拉伸）」。这里做确定性兜底：只要有启用几何特征就必须有本体。
    """
    if part.has_body is False and _part_has_enabled_body_geometry(part):
        part.has_body = True
    return part

_FEATURE_COUNT_NUM_RE = r"(?:[0-9]+|十几|二十几|三十几|四十几|五十几|几十|[零一二两三四五六七八九十]+)"
_FEATURE_COUNT_AFTER_RE = re.compile(
    rf"({_FEATURE_COUNT_NUM_RE})\s*(?:多)?\s*(?:个|道|条|项)?\s*(?:以上|左右)?\s*(?:的)?\s*(?:加工)?特征"
)
_FEATURE_COUNT_BEFORE_RE = re.compile(
    rf"特征[^0-9零一二两三四五六七八九十\n]{{0,18}}?({_FEATURE_COUNT_NUM_RE})\s*(?:个|道|条|项)"
)


def _feature_count_token_to_int(token: str) -> Optional[int]:
    """把「20 / 二十 / 十几」这类特征数量词转成整数（失败返回 None）。"""
    tok = (token or "").strip()
    if not tok:
        return None
    if tok.isdigit():
        return int(tok)
    fuzzy = {"十几": 15, "二十几": 25, "三十几": 35, "四十几": 45, "五十几": 55, "几十": 40}
    if tok in fuzzy:
        return fuzzy[tok]
    digits = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    if "十" in tok:
        tens_s, _, ones_s = tok.partition("十")
        if tens_s and tens_s not in digits:
            return None
        if ones_s and ones_s not in digits:
            return None
        tens = digits[tens_s] if tens_s else 1
        return tens * 10 + (digits[ones_s] if ones_s else 0)
    return digits.get(tok) if len(tok) == 1 else None


def _requested_feature_count(prompt: str) -> Optional[int]:
    """解析「特征太少了…至少需要十几个、20 个特征吧」这类诉求的目标特征数量。

    没提具体数量但明显嫌少（「特征太少 / 多一点 / 再多来点特征」）→ 默认补到 12 道。
    不涉及特征数量的普通建模话术返回 None，避免误伤既有离线解析。
    """
    txt = prompt or ""
    if "特征" not in txt:
        return None
    vals: list[int] = []
    for rx in (_FEATURE_COUNT_AFTER_RE, _FEATURE_COUNT_BEFORE_RE):
        for m in rx.finditer(txt):
            v = _feature_count_token_to_int(m.group(1))
            if v is not None and v >= 2:
                vals.append(v)
    if vals:
        return min(200, max(vals))
    if re.search(r"特征.{0,4}(?:太少|不够|太少|多一点|多点|多一些|多些|要多)|(?:多点|多一些|多来点|多来些|再加点|增加).{0,3}特征", txt):
        return 12
    return None


def _feature_bbox_2d(f: FeatureItem) -> Optional[tuple[float, float, float, float]]:
    """离线补特征时用于避让的 2D 包围盒；不占平面位置（飞面/外轮廓/边修饰等）返回 None。"""
    if f.type in (
        "top_face", "contour", "chamfer_edge", "fillet_edge",
        "surface_rough", "surface_waterline", "surface_finish",
        "shell", "revolve", "sweep", "loft",
    ):
        return None
    if f.polygon_points and len(f.polygon_points) >= 3:
        xs = [float(p[0]) for p in f.polygon_points if isinstance(p, (list, tuple)) and len(p) >= 2]
        ys = [float(p[1]) for p in f.polygon_points if isinstance(p, (list, tuple)) and len(p) >= 2]
        if xs and ys:
            return (min(xs), min(ys), max(xs), max(ys))
    if f.type == "hole" or (f.type == "boss" and f.boss_shape == "circle"):
        r = float(f.diameter or 0.0) / 2.0
        if r > 0:
            return (f.x - r, f.y - r, f.x + r, f.y + r)
        return None
    w = float(f.length or f.diameter or 0.0)
    h = float(f.width or f.diameter or 0.0)
    if w > 0 and h > 0:
        return (f.x - w / 2.0, f.y - h / 2.0, f.x + w / 2.0, f.y + h / 2.0)
    return None


def _boxes_clear(a: tuple[float, float, float, float], b: tuple[float, float, float, float], gap: float) -> bool:
    return (
        a[2] + gap <= b[0] or b[2] + gap <= a[0]
        or a[3] + gap <= b[1] or b[3] + gap <= a[1]
    )


def _enrich_feature_count_from_prompt(part: PartModel, prompt: str) -> tuple[PartModel, list[str]]:
    """按用户「至少 N 个特征」的诉求确定性补齐数量（离线兜底与在线结果共用）。

    用户说「特征太少了，至少需要十几个、20 个特征吧」时：
    - 离线正则解析原本只认识孔/槽/刻字关键词 → 原样复制上一轮 3 道特征；
    - 在线模型也可能只给 16 道，不到用户要的下限。
    这里按尺寸确定性补：四角螺纹安装孔 → 边缘定位孔 → 直槽 → 型腔/六角腔 → 网格工艺孔。
    候选全部做 2D 包围盒避让（孔-孔留 ≥3mm、其他 ≥1.5mm）和边界留白（孔 d/2+4、腔槽 3mm），
    保证不动既有特征、不被 _sanitize_ai_part 再挪位 / 触发全孔重排。放不下就换位置，补到目标为止。
    """
    target = _requested_feature_count(prompt)
    if target is None or len(part.features) >= target:
        return part, []

    target = min(120, target)
    part = part.model_copy(deep=True)
    lx, ly, lz = float(part.length_x), float(part.width_y), float(part.thickness_z)
    boxes = [b for b in (_feature_bbox_2d(f) for f in part.features) if b is not None]
    added: list[FeatureItem] = []
    used_ids = {f.id for f in part.features}
    seq = 0

    def _remaining() -> int:
        return target - len(part.features) - len(added)

    def _add(cand: FeatureItem) -> bool:
        nonlocal seq
        if _remaining() <= 0:
            return False
        b = _feature_bbox_2d(cand)
        if b is None:
            return False
        edge = 4.0 if cand.type == "hole" else 3.0
        if b[0] < edge - 1e-6 or b[1] < edge - 1e-6 or b[2] > lx - edge + 1e-6 or b[3] > ly - edge + 1e-6:
            return False
        for ob in boxes:
            if not _boxes_clear(b, ob, 3.0 if cand.type == "hole" else 1.5):
                return False
        seq += 1
        fid = f"f_nl_add_{seq}"
        while fid in used_ids:
            seq += 1
            fid = f"f_nl_add_{seq}"
        cand.id = fid
        used_ids.add(fid)
        added.append(cand)
        boxes.append(b)
        return True

    # ① 四角螺纹安装孔（标准 M4 底孔 Ø3.3，板小用 M3）
    if _remaining() > 0 and min(lx, ly) >= 26:
        tap_d, tap_spec = (3.3, "M4") if min(lx, ly) >= 30 else (2.5, "M3")
        m_tap = tap_d / 2.0 + 4.0
        for cx, cy in ((m_tap, m_tap), (lx - m_tap, m_tap), (m_tap, ly - m_tap), (lx - m_tap, ly - m_tap)):
            if _remaining() <= 0:
                break
            _add(FeatureItem(
                id="", name=f"四角 {tap_spec} 螺纹安装孔", type="hole",
                x=round(cx, 2), y=round(cy, 2), diameter=tap_d, depth=lz, through=True,
                thread_spec=tap_spec, hole_strategy="peck_drill", chamfer=0.3,
            ))

    # ② 直槽：1mm 步进扫中轴/侧带找空位（横槽在上下空带，纵槽在左右空带；最多补 4 条）
    if _remaining() > 0 and lx >= 30 and ly >= 30:
        slot_w = round(max(4.0, min(6.0, min(lx, ly) * 0.12)), 2)
        slot_len = round(min(lx * 0.45, ly * 0.45, 22.0), 1)
        slot_dep = round(max(0.8, min(lz - 0.8, lz * 0.45)), 2)
        _n_slot = 0
        for _cy in range(int(3 + slot_w / 2.0), int(ly - 3 - slot_w / 2.0) + 1):
            if _remaining() <= 0 or _n_slot >= 4:
                break
            if _add(compile_parametric_spec(
                {"shape": "slot", "length": slot_len, "width": slot_w, "depth": slot_dep,
                 "x": lx / 2.0, "y": float(_cy), "name": f"横向直槽 {slot_len:g}×{slot_w:g}"},
                part, id_prefix="tmp_slot_h",
            )[0]):
                _n_slot += 1
        for _cx in range(int(3 + slot_w / 2.0), int(lx - 3 - slot_w / 2.0) + 1):
            if _remaining() <= 0 or _n_slot >= 4:
                break
            _rot_slot = compile_parametric_spec(
                {"shape": "slot", "length": slot_len, "width": slot_w, "depth": slot_dep,
                 "x": float(_cx), "y": ly / 2.0, "rotation_deg": 90.0,
                 "name": f"纵向直槽 {slot_len:g}×{slot_w:g}"},
                part, id_prefix="tmp_slot_v",
            )[0]
            # _sanitize_ai_part 的槽边界钳制按 length/width 当作 X/Y 包络；旋转 90° 后要交换回来，
            # 否则纵向槽会被当成 20mm 宽的横槽强行夹到中间，落点与避让判断全错位。
            _rot_slot.length, _rot_slot.width = _rot_slot.width, _rot_slot.length
            if _add(_rot_slot):
                _n_slot += 1

    # ③ 小矩形浅腔（扫描空位，最多补 2 个）
    if _remaining() > 0 and lx >= 30 and ly >= 30:
        pkt_len = round(min(8.0, min(lx, ly) * 0.14), 1)
        pkt_wid = pkt_len
        pkt_dep = round(max(0.8, min(lz * 0.4, 2.5)), 2)
        _n_pkt = 0
        for _cy in range(int(3 + pkt_wid / 2.0), int(ly - 3 - pkt_wid / 2.0) + 1, 2):
            if _remaining() <= 0 or _n_pkt >= 2:
                break
            for _cx in range(int(3 + pkt_len / 2.0), int(lx - 3 - pkt_len / 2.0) + 1, 2):
                if _remaining() <= 0 or _n_pkt >= 2:
                    break
                if _add(FeatureItem(
                    id="", name=f"矩形浅腔 {pkt_len:g}×{pkt_wid:g} 深{pkt_dep:g}", type="pocket",
                    x=float(_cx), y=float(_cy),
                    length=pkt_len, width=pkt_wid, depth=pkt_dep, corner_radius=2.0,
                )):
                    _n_pkt += 1
                    break

    # ④ 六角盲腔（参数化内核精确生成顶点）
    if _remaining() > 0 and min(lx, ly) >= 28:
        hex_d = round(min(8.0, min(lx, ly) * 0.18), 1)
        _n_hex = 0
        for _cy in range(int(3 + hex_d / 2.0), int(ly - 3 - hex_d / 2.0) + 1, 2):
            if _remaining() <= 0 or _n_hex >= 1:
                break
            for _cx in range(int(3 + hex_d / 2.0), int(lx - 3 - hex_d / 2.0) + 1, 2):
                if _add(compile_parametric_spec(
                    {"shape": "polygon", "sides": 6, "diameter": hex_d,
                     "depth": round(max(0.8, min(lz * 0.4, 2.0)), 2),
                     "x": float(_cx), "y": float(_cy), "name": f"六角盲腔 Ø{hex_d:g}"},
                    part, id_prefix="tmp_hex",
                )[0]):
                    _n_hex += 1
                    break

    # ⑤ 网格工艺孔：前面结构特征放完后，1mm 步进找剩余空位补足数量
    #    先用大孔，占满后再退到 Ø2.5 / Ø2.0 小定位孔，保证「至少 N 个特征」尽量补满。
    if _remaining() > 0:
        for gd in (3.3 if min(lx, ly) >= 30 else 2.5, 2.5, 2.0):
            if _remaining() <= 0:
                break
            gm = gd / 2.0 + 4.0
            for _gy in range(int(round(gm)), int(ly - gm) + 1):
                if _remaining() <= 0:
                    break
                for _gx in range(int(round(gm)), int(lx - gm) + 1):
                    if _remaining() <= 0:
                        break
                    _add(FeatureItem(
                        id="", name=f"工艺定位孔 Ø{gd:g}", type="hole",
                        x=float(_gx), y=float(_gy),
                        diameter=gd, depth=round(max(0.8, min(lz - 0.8, 2.4)), 2),
                        through=False, hole_strategy="peck_drill",
                    ))

    if added:
        part.features.extend(added)
        type_counts: dict[str, int] = {}
        for f in added:
            type_counts[f.type] = type_counts.get(f.type, 0) + 1
        detail = "、".join(f"{k}×{v}" for k, v in type_counts.items())
        notes = [f"按「特征多一点」要求自动补充 {len(added)} 道特征（{detail}），共 {len(part.features)} 道"]
        return part, notes
    return part, []


def self_check_part_against_prompt(part: PartModel, prompt: str) -> list[str]:
    """AI 干完活自检：用户话里的数量 / 孔径 / 尺寸 / 方阵要求 vs 实际几何，返回不一致问题列表（空=通过）。"""
    issues: list[str] = []
    txt = prompt or ""
    holes = [f for f in part.features if f.type == "hole" and f.enabled]

    # 1) 方阵 / 孔距核对
    if re.search(r"方阵|方形|正方形|孔距", txt) and holes:
        mm = re.search(r"(\d+(?:\.\d+)?)\s*[×xX*]\s*(\d+(?:\.\d+)?)", txt)
        if mm:
            sq_dx, sq_dy = float(mm.group(1)), float(mm.group(2))
            from collections import defaultdict as _dd
            _groups: dict[float, list] = _dd(list)
            for h in holes:
                _groups[round(h.diameter or 0.0, 1)].append(h)
            checked = False
            for _dia, grp in _groups.items():
                if len(grp) != 4:
                    continue
                checked = True
                xs = sorted({round(h.x, 1) for h in grp})
                ys = sorted({round(h.y, 1) for h in grp})
                if len(xs) < 2 or len(ys) < 2:
                    issues.append(f"4 个 Ø{_dia:g} 孔排成一条线，不是 {sq_dx:g}×{sq_dy:g} 方阵")
                else:
                    sx = round(xs[-1] - xs[0], 1)
                    sy = round(ys[-1] - ys[0], 1)
                    if abs(sx - sq_dx) > 1.0 or abs(sy - sq_dy) > 1.0:
                        issues.append(f"4 孔间距 {sx:g}×{sy:g}，与要求的 {sq_dx:g}×{sq_dy:g} 不符")
                break
            if not checked and len(holes) < 4:
                issues.append(f"要求 {sq_dx:g}×{sq_dy:g} 方阵，但只有 {len(holes)} 个孔")

    # 2) 孔数量（累加所有 N 个 ... 孔，避免「1个中心孔 + 6个圆周孔」误报成「说1个实际7个」）
    _cn = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
    _hole_matches = re.findall(r"([0-9]+|[一二两三四五六七八九十])\s*个\s*[^，。；、]{0,8}?孔", txt)
    if _hole_matches and holes:
        total_exp = sum(int(t) if t.isdigit() else _cn.get(t, 0) for t in _hole_matches)
        if total_exp > 0 and len(holes) < total_exp:
            issues.append(f"要求 {total_exp} 个孔，实际只有 {len(holes)} 个")

    # 3) 直径核对（要求提到 ØX 但没有任何孔匹配）
    if holes:
        for md in re.finditer(r"(?:Ø|φ|Φ)\s*([0-9]+(?:\.[0-9]+)?)", txt):
            want_d = float(md.group(1))
            if want_d < 0.5:
                continue
            if not any(abs((h.diameter or 0.0) - want_d) <= 0.15 for h in holes):
                got = sorted({round(h.diameter or 0.0, 1) for h in holes})
                issues.append(f"要求 Ø{want_d:g} 的孔，实际孔径是 {got}")
                break

    # 4) 外框尺寸（长×宽×厚）——排除局部特征（型腔/槽/凸台/孔距）的 2D 尺寸误报
    for mdims in re.finditer(r"(\d+(?:\.\d+)?)\s*[×xX*]\s*(\d+(?:\.\d+)?)\s*(?:[×xX*]\s*(\d+(?:\.\d+)?))?", txt):
        dl = float(mdims.group(1))
        dw = float(mdims.group(2))
        dh = float(mdims.group(3)) if mdims.group(3) else None
        ctx_after = txt[mdims.end(): mdims.end() + 14]
        ctx_before = txt[max(0, mdims.start() - 12): mdims.start()]
        is_local = bool(re.search(r"孔距|方阵|孔间|间距|型腔|直槽|槽|凸台|盲腔|凹槽|内腔|再加|新增", ctx_before + ctx_after))
        if is_local or dl < 10 or dw < 10:
            continue
        dims_ok = (abs(dl - part.length_x) <= 0.8 and abs(dw - part.width_y) <= 0.8) or (
            abs(dl - part.width_y) <= 0.8 and abs(dw - part.length_x) <= 0.8
        )
        if not dims_ok:
            issues.append(f"说 {dl:g}×{dw:g}，实际板子 {part.length_x:g}×{part.width_y:g}")
        if dh is not None and dh >= 1 and abs(dh - part.thickness_z) > 0.5:
            issues.append(f"说厚 {dh:g}，实际厚 {part.thickness_z:g}")
        break

    # 5) 螺纹规格
    mt = re.search(r"\b(M(?:3|4|5|6|8|10|12))\b", txt, re.IGNORECASE)
    if mt and any(k in txt for k in ("螺纹", "攻丝", "牙孔")):
        ts = mt.group(1).upper()
        if not any((h.thread_spec or "").upper() == ts for h in holes):
            issues.append(f"要求 {ts} 螺纹孔，但孔没设 thread_spec")

    # 6) 特征总数下限：用户明确要「至少 N 个特征」时核对实际数量
    _want_n = _requested_feature_count(txt)
    if _want_n and len(part.features) < _want_n:
        issues.append(f"要求至少 {_want_n} 个特征，实际只有 {len(part.features)} 个")

    # 7) 正反面 / 底面孔口倒角核对（杜绝“底面没倒却显示自检通过”）
    _cancel_b = bool(re.search(r"取消|去掉|删掉|不要|清零|归零", txt))
    _want_b = bool(re.search(r"倒角|倒斜角|倒圆角|倒\s*[CcRr]\s*\d|去毛刺", txt)) and not _cancel_b
    if _want_b and holes:
        _want_both = bool(re.search(r"正反面|正反两面|双面|两面|上下两面|上下都", txt))
        _want_bot = _want_both or bool(re.search(r"底面|反面|背面|底部", txt))
        if _want_bot:
            _has_bot = any((h.bottom_chamfer or 0.0) >= 0.15 or (h.bottom_fillet or 0.0) >= 0.15 for h in holes)
            if not _has_bot:
                issues.append("要求反面/正反面倒角，但模型未写入底面倒角（bottom_chamfer/bottom_fillet 仍为 0）")
            if _want_both:
                _has_top = any((h.chamfer or 0.0) >= 0.15 or (h.top_fillet or 0.0) >= 0.15 for h in holes)
                if not _has_top:
                    issues.append("要求正反面倒角，但模型未写入正面（顶面）倒角")
        elif "孔" in txt:
            _has_any_h = any(
                (h.chamfer or 0.0) >= 0.15
                or (h.top_fillet or 0.0) >= 0.15
                or (h.bottom_chamfer or 0.0) >= 0.15
                or (h.bottom_fillet or 0.0) >= 0.15
                for h in holes
            )
            if not _has_any_h:
                issues.append("要求给孔倒角，但所有孔的倒角参数仍为 0")

    # 8) 盲孔深度与防误打穿核对：用户明确说了「X 毫米深」且未提「通孔/打穿」时，绝不能出现全是通孔或深度不符
    _m_dep_sc = (
        re.search(r"(?:深|深度|挖深|钻深|扎深)\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?", txt)
        or re.search(r"(\d+(?:\.\d+)?)\s*(?:mm|毫米)?\s*(?:的)?(?:深|深度)", txt)
    )
    if (
        _m_dep_sc
        and "孔" in txt
        and holes
        and not re.search(r"通孔|贯通|打穿|穿孔|穿透|直接打穿", txt)
    ):
        want_dep = float(_m_dep_sc.group(1))
        if want_dep > 0.2 and want_dep < part.thickness_z - 0.5:
            if not any((not h.through) and abs(h.depth - want_dep) <= 0.5 for h in holes):
                issues.append(f"要求 {want_dep:g}mm 深盲孔，但实际孔深/通孔标记不符")

    return issues

