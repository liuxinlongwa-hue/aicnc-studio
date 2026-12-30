"""AI 建模增量操作 DSL（替代「整份 JSON part 重吐」的核心原语）。

设计目标：
- LLM 只输出简短、确定性的增量操作（operations），不再重吐几百行完整 PartModel JSON：
  token 消耗显著降低，不易因 reasoning 耗尽 max_tokens 而截断，也天然杜绝「漏旧特征/误复原」。
- 几何合法性校验、ID 分配、边界检查与 has_body 维护全部由确定性内核负责，
  并返回结构化执行结果与错误信息（errors），供后续自主修正。

支持的操作原语（op）：
- create_plate: 设置板料尺寸/材质/外形（可选择 clear_existing）
- add_hole_pattern: 新增单孔 / 矩形阵列 / 圆周阵列孔
- add_pocket: 新增矩形或圆角型腔
- add_slot: 新增直槽 / 腰形槽（支持 rotation_deg）
- modify_feature: 按 feature_id 修改已有特征参数（支持 dx/dy 相对偏移）
- delete_feature: 按 feature_id 删除指定特征
- set_cam_override: 设置单工序 CAM 覆盖参数（进给/转速/切深/策略/刀具）
"""
from __future__ import annotations

import math
from typing import Any, Optional

from app.models.schemas import FeatureItem, PartModel
from app.services.ai_geometry_guard import _infer_has_body

# 单一权威源：供全局 AI 助手等模块自动感知当前支持的建模 DSL 原语
SUPPORTED_DSL_OPS: tuple[str, ...] = (
    "create_plate",
    "add_hole_pattern",
    "add_pocket",
    "add_slot",
    "add_boss",
    "add_engrave_text",
    "add_shell",
    "add_freeform",
    "add_revolve",
    "add_sweep",
    "add_loft",
    "set_part_edges",
    "modify_feature",
    "delete_feature",
    "set_cam_override",
    "scale_part",
    "clear_document",
)


def _unique_id(prefix: str, used: set[str]) -> str:
    idx = 1
    while f"{prefix}_{idx}" in used:
        idx += 1
    fid = f"{prefix}_{idx}"
    used.add(fid)
    return fid


def scale_part_uniformly(part: PartModel, factor: float) -> PartModel:
    """等比例缩放整个工件、毛坯、外边圆角/倒角、全部特征与 2D 草图图元。"""
    s = float(factor)
    if not (0.1 <= s <= 10.0) or abs(s - 1.0) < 1e-6:
        return part
    r3 = lambda v: round(float(v) * s, 3)
    out = part.model_copy(deep=True)
    out.length_x = max(5.0, r3(out.length_x))
    out.width_y = max(5.0, r3(out.width_y))
    out.thickness_z = max(0.5, r3(out.thickness_z))
    out.stock_x = max(out.length_x, r3(out.stock_x))
    out.stock_y = max(out.width_y, r3(out.stock_y))
    out.stock_z = max(out.thickness_z, r3(out.stock_z))
    out.stock_top_allowance = r3(out.stock_top_allowance) if out.stock_top_allowance else 0.0
    if out.stock_diameter is not None:
        out.stock_diameter = r3(out.stock_diameter)
    out.edge_fillet = r3(out.edge_fillet) if out.edge_fillet else 0.0
    out.top_fillet = r3(out.top_fillet) if out.top_fillet else 0.0
    out.edge_chamfer = r3(out.edge_chamfer) if out.edge_chamfer else 0.0
    if out.corner_fillets:
        out.corner_fillets = {k: r3(v) for k, v in out.corner_fillets.items()}
    if out.top_edge_fillets:
        out.top_edge_fillets = {k: r3(v) for k, v in out.top_edge_fillets.items()}
    if out.outline_points:
        out.outline_points = [[r3(p[0]), r3(p[1])] for p in out.outline_points if len(p) >= 2]
    for f in out.features:
        f.x = r3(f.x)
        f.y = r3(f.y)
        for fld in ("diameter", "length", "width", "depth", "corner_radius", "chamfer", "top_fillet", "bottom_chamfer", "bottom_fillet", "engrave_font_size"):
            val = getattr(f, fld, None)
            if val is not None and val != 0:
                setattr(f, fld, r3(val))
        if f.polygon_points:
            f.polygon_points = [[r3(p[0]), r3(p[1])] for p in f.polygon_points if len(p) >= 2]
    for e in out.sketch_entities:
        for fld in ("x1", "y1", "x2", "y2", "mid_x", "mid_y", "cx", "cy", "radius", "width", "height", "diameter", "corner_radius"):
            val = getattr(e, fld, None)
            if val is not None and val != 0:
                setattr(e, fld, r3(val))
        if e.points:
            e.points = [[r3(p[0]), r3(p[1])] for p in e.points if len(p) >= 2]
    return out


def _norm_hole_strategy(raw_val: Any) -> str:
    v = str(raw_val or "auto").strip().lower()
    if v in ("auto", "peck_drill", "helical_bore"):
        return v
    if v in ("drill", "drilling", "peck", "g83", "spot_drill"):
        return "peck_drill"
    if v in ("helix", "helical", "spiral", "bore", "boring", "mill"):
        return "helical_bore"
    return "auto"


def _norm_slot_strategy(raw_val: Any) -> str:
    v = str(raw_val or "auto").strip().lower()
    if v in ("auto", "trochoidal", "linear_ramp"):
        return v
    if v in ("ramp", "zigzag", "line"):
        return "linear_ramp"
    if v in ("adaptive", "dynamic", "cycloidal"):
        return "trochoidal"
    return "auto"


def _norm_pocket_strategy(raw_val: Any) -> str:
    v = str(raw_val or "ring").strip().lower()
    if v in ("ring", "adaptive"):
        return v
    if v in ("trochoidal", "dynamic", "hsl", "hem"):
        return "adaptive"
    return "ring"


def apply_ai_dsl_ops(
    base_part: Optional[PartModel],
    ops: list[dict[str, Any]],
) -> tuple[PartModel, list[str], list[str], list[dict[str, Any]]]:
    """顺序执行 AI 增量操作 DSL。

    返回：(updated_part, applied_notes, errors, cam_overrides)
    - errors 非空时仍保留所有成功执行的操作，方便调用方把结构化错误回喂给 AI 修正。
    """
    if base_part is None:
        part = PartModel(
            id="p_dsl",
            name="AI 参数化零件",
            source="image_ai",
            length_x=100.0,
            width_y=80.0,
            thickness_z=20.0,
            stock_x=104.0,
            stock_y=84.0,
            stock_z=21.5,
            stock_top_allowance=1.0,
            origin_mode="top_center",
            material_id="a3_steel",
            has_body=True,
            has_stock=True,
            features=[],
        )
    else:
        part = base_part.model_copy(deep=True)

    used_ids = {f.id for f in part.features}
    notes: list[str] = []
    errors: list[str] = []
    cam_overrides: list[dict[str, Any]] = []

    for i, raw in enumerate(ops or []):
        if not isinstance(raw, dict):
            errors.append(f"op[{i}]: 非法对象（必须是 dict）")
            continue
        op = str(raw.get("op") or "").strip().lower()
        try:
            if op == "create_plate":
                _dia_raw = raw.get("diameter")
                lx = float(raw.get("length_x", _dia_raw if _dia_raw is not None else part.length_x))
                ly = float(raw.get("width_y", _dia_raw if _dia_raw is not None else part.width_y))
                lz = float(raw.get("thickness_z", part.thickness_z))
                if lx < 5 or ly < 5 or lz < 0.5:
                    errors.append(f"op[{i}] create_plate: 尺寸过小 ({lx}×{ly}×{lz})")
                    continue
                part.length_x = lx
                part.width_y = ly
                part.thickness_z = lz
                if raw.get("part_shape"):
                    part.part_shape = str(raw["part_shape"])
                if part.part_shape == "circular":
                    part.stock_shape = "cylindrical"
                    part.stock_diameter = max(lx, ly) + 4.0
                part.stock_x = max(lx + 4.0, float(raw.get("stock_x", lx + 4.0)))
                part.stock_y = max(ly + 4.0, float(raw.get("stock_y", ly + 4.0)))
                part.stock_z = max(lz, float(raw.get("stock_z", lz + float(part.stock_top_allowance or 0.0))))
                if raw.get("material_id"):
                    part.material_id = str(raw["material_id"])
                if raw.get("name"):
                    part.name = str(raw["name"])
                if raw.get("clear_existing"):
                    part.features = []
                    used_ids.clear()
                part.has_body = True
                part.has_stock = True
                notes.append(f"已设定板料 {lx:g}×{ly:g}×{lz:g}mm（{part.material_id}）")

            elif op == "add_hole_pattern":
                diam = float(raw.get("diameter", 8.0))
                if diam <= 0.2:
                    errors.append(f"op[{i}] add_hole_pattern: 孔径非法 {diam}")
                    continue
                has_explicit_dep = raw.get("depth") is not None
                raw_through = bool(raw.get("through", False))
                if has_explicit_dep:
                    dep = max(0.2, float(raw["depth"]))
                    # 明确给了孔深且小于板厚时，绝不允许被模板/误填的 through=true 强行打穿到底面
                    through = raw_through and (dep >= part.thickness_z - 0.5)
                else:
                    through = raw_through
                    dep = part.thickness_z if through else min(10.0, part.thickness_z * 0.5)
                cx = float(raw.get("cx", raw.get("x", part.length_x / 2.0)))
                cy = float(raw.get("cy", raw.get("y", part.width_y / 2.0)))
                pattern = str(raw.get("pattern") or "single").lower()
                pts: list[tuple[float, float]] = []
                if pattern == "circular":
                    count = max(1, int(raw.get("count", 4)))
                    bcd = float(raw.get("bcd", min(part.length_x, part.width_y) * 0.5))
                    start_deg = float(raw.get("start_deg", 0.0))
                    r = bcd / 2.0
                    for k in range(count):
                        a = math.radians(start_deg + 360.0 * k / count)
                        pts.append((round(cx + r * math.cos(a), 3), round(cy + r * math.sin(a), 3)))
                elif pattern == "rectangular":
                    nx = max(1, int(raw.get("nx", 2)))
                    ny = max(1, int(raw.get("ny", 2)))
                    dx = float(raw.get("dx", 20.0))
                    dy = float(raw.get("dy", 20.0))
                    x0 = cx - (nx - 1) * dx / 2.0
                    y0 = cy - (ny - 1) * dy / 2.0
                    for iy in range(ny):
                        for ix in range(nx):
                            pts.append((round(x0 + ix * dx, 3), round(y0 + iy * dy, 3)))
                else:
                    pts.append((round(cx, 3), round(cy, 3)))

                added = 0
                base_name = str(raw.get("name") or f"Ø{diam:g} 孔")
                for k, (hx, hy) in enumerate(pts):
                    hr = diam / 2.0
                    if hx - hr < -0.01 or hx + hr > part.length_x + 0.01 or hy - hr < -0.01 or hy + hr > part.width_y + 0.01:
                        errors.append(f"op[{i}] add_hole_pattern: 孔 ({hx}, {hy}) Ø{diam:g} 超出板料边界")
                        continue
                    fid = _unique_id("f_dsl_h", used_ids)
                    part.features.append(
                        FeatureItem(
                            id=fid,
                            name=f"{base_name}" if len(pts) == 1 else f"{base_name} #{k + 1}",
                            type="hole",
                            x=hx,
                            y=hy,
                            diameter=diam,
                            depth=part.thickness_z if through else min(dep, part.thickness_z),
                            through=through,
                            thread_spec=raw.get("thread_spec"),
                            chamfer=float(raw.get("chamfer", 0.0) or 0.0),
                            top_fillet=float(raw.get("top_fillet", 0.0) or 0.0),
                            bottom_chamfer=float(raw.get("bottom_chamfer", 0.0) or 0.0) if through else 0.0,
                            bottom_fillet=float(raw.get("bottom_fillet", 0.0) or 0.0) if through else 0.0,
                            hole_strategy=_norm_hole_strategy(raw.get("hole_strategy")),
                            enabled=True,
                        )
                    )
                    added += 1
                if added:
                    part.has_body = True
                    notes.append(f"已添加 {added} 个 {base_name}（{pattern}）")

            elif op == "add_pocket":
                w = float(raw.get("length", 20.0))
                h = float(raw.get("width", 15.0))
                dep = float(raw.get("depth", min(5.0, part.thickness_z * 0.4)))
                cx = float(raw.get("x", part.length_x / 2.0))
                cy = float(raw.get("y", part.width_y / 2.0))
                if w <= 0.5 or h <= 0.5 or dep <= 0.1:
                    errors.append(f"op[{i}] add_pocket: 尺寸非法 ({w}×{h}×{dep})")
                    continue
                fid = _unique_id("f_dsl_pk", used_ids)
                part.features.append(
                    FeatureItem(
                        id=fid,
                        name=str(raw.get("name") or f"型腔 {w:g}×{h:g}"),
                        type="pocket",
                        x=round(cx, 3),
                        y=round(cy, 3),
                        length=w,
                        width=h,
                        depth=min(dep, part.thickness_z),
                        through=bool(raw.get("through", False)),
                        corner_radius=max(0.0, float(raw.get("corner_radius", 2.0) or 0.0)),
                        pocket_strategy=_norm_pocket_strategy(raw.get("pocket_strategy")),
                        enabled=True,
                    )
                )
                part.has_body = True
                notes.append(f"已添加型腔 {w:g}×{h:g} 深{dep:g}mm")

            elif op == "add_slot":
                w = float(raw.get("length", 24.0))
                h = float(raw.get("width", 6.0))
                dep = float(raw.get("depth", min(5.0, part.thickness_z * 0.4)))
                cx = float(raw.get("x", part.length_x / 2.0))
                cy = float(raw.get("y", part.width_y / 2.0))
                if w <= 0.5 or h <= 0.5 or dep <= 0.1:
                    errors.append(f"op[{i}] add_slot: 尺寸非法 ({w}×{h}×{dep})")
                    continue
                rc = float(raw.get("corner_radius", h / 2.0) or 0.0)
                fid = _unique_id("f_dsl_sl", used_ids)
                part.features.append(
                    FeatureItem(
                        id=fid,
                        name=str(raw.get("name") or f"直槽 {w:g}×{h:g}"),
                        type="slot",
                        x=round(cx, 3),
                        y=round(cy, 3),
                        length=w,
                        width=h,
                        depth=min(dep, part.thickness_z),
                        through=bool(raw.get("through", False)),
                        corner_radius=max(0.0, min(rc, min(w, h) / 2.0)),
                        slot_strategy=_norm_slot_strategy(raw.get("slot_strategy")),
                        enabled=True,
                    )
                )
                part.has_body = True
                notes.append(f"已添加直槽 {w:g}×{h:g} 深{dep:g}mm")

            elif op == "modify_feature":
                fid = str(raw.get("feature_id") or "")
                ftype = str(raw.get("feature_type") or "")
                fname = str(raw.get("feature_name") or "")
                if fid:
                    targets = [f for f in part.features if f.id == fid]
                elif ftype or fname:
                    targets = [
                        f for f in part.features
                        if (not ftype or f.type == ftype) and (not fname or fname in f.name)
                    ]
                else:
                    targets = []
                if not targets:
                    errors.append(f"op[{i}] modify_feature: 未找到特征 {fid or ftype or fname}")
                    continue
                for target in targets:
                    if "dx" in raw:
                        target.x = round(target.x + float(raw["dx"]), 3)
                    if "dy" in raw:
                        target.y = round(target.y + float(raw["dy"]), 3)
                    for field in ("x", "y", "diameter", "length", "width", "depth", "corner_radius", "chamfer", "top_fillet", "bottom_chamfer", "bottom_fillet"):
                        if field in raw and raw[field] is not None:
                            setattr(target, field, float(raw[field]))
                    for field in ("through", "enabled"):
                        if field in raw and raw[field] is not None:
                            setattr(target, field, bool(raw[field]))
                    for field in ("name", "thread_spec", "hole_strategy", "slot_strategy", "pocket_strategy", "preferred_tool_id"):
                        if field in raw and raw[field] is not None:
                            setattr(target, field, str(raw[field]))
                notes.append(
                    f"已修改特征 {targets[0].name}（{fid}）" if len(targets) == 1 else f"已批量修改 {len(targets)} 个特征"
                )

            elif op == "delete_feature":
                fid = str(raw.get("feature_id") or "")
                before = len(part.features)
                part.features = [f for f in part.features if f.id != fid]
                if len(part.features) == before:
                    errors.append(f"op[{i}] delete_feature: 未找到特征 {fid}")
                else:
                    used_ids.discard(fid)
                    notes.append(f"已删除特征 {fid}")

            elif op == "set_cam_override":
                fid = str(raw.get("feature_id") or "")
                if not fid:
                    errors.append(f"op[{i}] set_cam_override: 缺少 feature_id")
                    continue
                cam_overrides.append(dict(raw))
                notes.append(f"已记录工艺覆盖参数（{fid}）")

            elif op == "scale_part":
                factor = float(raw.get("factor", raw.get("scale", 1.0)))
                if not (0.1 <= factor <= 10.0):
                    errors.append(f"op[{i}] scale_part: 缩放倍数超出安全范围 0.1~10 ({factor})")
                    continue
                part = scale_part_uniformly(part, factor)
                notes.append(f"已将整个模型等比例缩放 ×{factor:g}（含全部特征/孔径/深度/圆角/草图）")

            elif op == "clear_document":
                part.features = []
                part.sketch_entities = []
                part.datum_planes = []
                part.has_body = False
                part.has_stock = False
                used_ids.clear()
                notes.append("已清空全部特征与草图（保留空白坐标系）")

            elif op == "add_boss":
                shape = str(raw.get("boss_shape") or "circle").lower()
                h = float(raw.get("depth", raw.get("height", 5.0)))
                cx = float(raw.get("x", part.length_x / 2.0))
                cy = float(raw.get("y", part.width_y / 2.0))
                if h <= 0.1:
                    errors.append(f"op[{i}] add_boss: 凸台高度非法 {h}")
                    continue
                fid = _unique_id("f_dsl_bs", used_ids)
                if shape == "rect":
                    w = float(raw.get("length", 20.0))
                    wd = float(raw.get("width", 16.0))
                    part.features.append(
                        FeatureItem(
                            id=fid,
                            name=str(raw.get("name") or f"矩形凸台 {w:g}×{wd:g}"),
                            type="boss",
                            boss_shape="rect",
                            x=round(cx, 3),
                            y=round(cy, 3),
                            length=w,
                            width=wd,
                            depth=h,
                            corner_radius=max(0.0, float(raw.get("corner_radius", 0.0) or 0.0)),
                            enabled=True,
                        )
                    )
                else:
                    diam = float(raw.get("diameter", 20.0))
                    part.features.append(
                        FeatureItem(
                            id=fid,
                            name=str(raw.get("name") or f"圆形凸台 Ø{diam:g}"),
                            type="boss",
                            boss_shape="circle",
                            x=round(cx, 3),
                            y=round(cy, 3),
                            diameter=diam,
                            depth=h,
                            enabled=True,
                        )
                    )
                part.has_body = True
                notes.append(f"已添加凸台（高 {h:g}mm）")

            elif op == "add_engrave_text":
                text = str(raw.get("text") or "").strip()
                if not text:
                    errors.append(f"op[{i}] add_engrave_text: 缺少 text")
                    continue
                cx = float(raw.get("x", part.length_x / 2.0))
                cy = float(raw.get("y", part.width_y / 2.0))
                dep = max(0.05, min(3.0, float(raw.get("depth", 0.3))))
                fsize = max(2.0, float(raw.get("font_size", 10.0)))
                fid = _unique_id("f_dsl_eg", used_ids)
                part.features.append(
                    FeatureItem(
                        id=fid,
                        name=str(raw.get("name") or f"雕刻文字「{text[:8]}」"),
                        type="engrave_text",
                        x=round(cx, 3),
                        y=round(cy, 3),
                        depth=dep,
                        engrave_text=text,
                        engrave_font_size=fsize,
                        enabled=True,
                    )
                )
                part.has_body = True
                notes.append(f"已添加雕刻文字「{text}」（深 {dep:g}mm）")

            elif op == "set_part_edges":
                for field in ("edge_fillet", "top_fillet", "edge_chamfer"):
                    if field in raw and raw[field] is not None:
                        setattr(part, field, max(0.0, float(raw[field])))
                if isinstance(raw.get("corner_fillets"), dict):
                    part.corner_fillets = {str(k): max(0.0, float(v)) for k, v in raw["corner_fillets"].items()}
                if isinstance(raw.get("top_edge_fillets"), dict):
                    part.top_edge_fillets = {str(k): max(0.0, float(v)) for k, v in raw["top_edge_fillets"].items()}
                notes.append("已更新零件外边圆角/倒角参数")

            elif op == "add_shell":
                wall = float(raw.get("wall_thickness", raw.get("depth", 2.0)))
                if wall < 0.4:
                    errors.append(f"op[{i}] add_shell: 壁厚过小 {wall}")
                    continue
                fid = _unique_id("f_dsl_sh", used_ids)
                part.features.append(
                    FeatureItem(
                        id=fid,
                        name=str(raw.get("name") or f"抽壳 壁厚{wall:g}mm"),
                        type="shell",
                        x=part.length_x / 2.0,
                        y=part.width_y / 2.0,
                        depth=wall,
                        enabled=True,
                    )
                )
                part.has_body = True
                notes.append(f"已添加抽壳（壁厚 {wall:g}mm）")

            elif op == "add_freeform":
                pts_raw = raw.get("outline_points") or raw.get("polygon_points") or []
                pts = [[float(p[0]), float(p[1])] for p in pts_raw if isinstance(p, (list, tuple)) and len(p) >= 2]
                if len(pts) < 3:
                    errors.append(f"op[{i}] add_freeform: 轮廓至少需要 3 个顶点")
                    continue
                part.part_shape = "freeform"
                part.outline_points = pts
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                part.length_x = max(5.0, round(max(xs) - min(xs), 2))
                part.width_y = max(5.0, round(max(ys) - min(ys), 2))
                if raw.get("thickness_z"):
                    part.thickness_z = max(0.5, float(raw["thickness_z"]))
                part.has_body = True
                part.has_stock = True
                notes.append(f"已设定自由轮廓外形（{len(pts)} 顶点）")

            elif op == "add_revolve":
                pts_raw = raw.get("polygon_points") or []
                pts = [[float(p[0]), float(p[1])] for p in pts_raw if isinstance(p, (list, tuple)) and len(p) >= 2]
                if len(pts) < 3:
                    errors.append(f"op[{i}] add_revolve: 剖面至少需要 3 个顶点")
                    continue
                fid = _unique_id("f_dsl_rv", used_ids)
                _rv_op = str(raw.get("revolve_op") or "add").lower()
                _rv_axis = str(raw.get("revolve_axis") or "y").lower()
                part.features.append(
                    FeatureItem(
                        id=fid,
                        name=str(raw.get("name") or "旋转特征"),
                        type="revolve",
                        x=float(raw.get("x", part.length_x / 2.0)),
                        y=float(raw.get("y", part.width_y / 2.0)),
                        depth=max(0.5, float(raw.get("depth", part.thickness_z))),
                        polygon_points=pts,
                        revolve_op="cut" if _rv_op == "cut" else "add",
                        revolve_axis="x" if _rv_axis == "x" else "y",
                        revolve_axis_pos=float(raw["revolve_axis_pos"]) if raw.get("revolve_axis_pos") is not None else None,
                        revolve_angle=float(raw["revolve_angle"]) if raw.get("revolve_angle") is not None else 360.0,
                        enabled=True,
                    )
                )
                part.has_body = True
                notes.append("已添加旋转特征")

            elif op == "add_sweep":
                path_raw = raw.get("sweep_path") or []
                path = [[float(p[0]), float(p[1]), float(p[2]) if len(p) >= 3 else 0.0] for p in path_raw if isinstance(p, (list, tuple)) and len(p) >= 2]
                if len(path) < 2:
                    errors.append(f"op[{i}] add_sweep: 扫掠路径至少需要 2 个点")
                    continue
                diam = max(0.5, float(raw.get("sweep_diameter", raw.get("diameter", 6.0))))
                fid = _unique_id("f_dsl_sw", used_ids)
                _sw_op = str(raw.get("sweep_op") or "add").lower()
                part.features.append(
                    FeatureItem(
                        id=fid,
                        name=str(raw.get("name") or f"扫掠特征 Ø{diam:g}"),
                        type="sweep",
                        x=part.length_x / 2.0,
                        y=part.width_y / 2.0,
                        diameter=diam,
                        depth=diam,
                        sweep_op="cut" if _sw_op == "cut" else "add",
                        sweep_diameter=diam,
                        sweep_path=path,
                        enabled=True,
                    )
                )
                part.has_body = True
                notes.append(f"已添加扫掠特征（Ø{diam:g}）")

            elif op == "add_loft":
                secs_raw = raw.get("loft_sections") or []
                secs = [
                    [[float(p[0]), float(p[1])] for p in sec if isinstance(p, (list, tuple)) and len(p) >= 2]
                    for sec in secs_raw
                    if isinstance(sec, (list, tuple))
                ]
                secs = [s for s in secs if len(s) >= 3]
                if len(secs) < 2:
                    errors.append(f"op[{i}] add_loft: 放样至少需要 2 个截面（每截面≥3顶点）")
                    continue
                h = max(0.5, float(raw.get("loft_height", raw.get("depth", 10.0))))
                fid = _unique_id("f_dsl_lf", used_ids)
                _lf_op = str(raw.get("loft_op") or "add").lower()
                part.features.append(
                    FeatureItem(
                        id=fid,
                        name=str(raw.get("name") or f"放样特征 高{h:g}"),
                        type="loft",
                        x=part.length_x / 2.0,
                        y=part.width_y / 2.0,
                        depth=h,
                        loft_op="cut" if _lf_op == "cut" else "add",
                        loft_height=h,
                        loft_sections=secs,
                        enabled=True,
                    )
                )
                part.has_body = True
                notes.append(f"已添加放样特征（高 {h:g}mm）")

            else:
                errors.append(f"op[{i}]: 未知操作类型 {op!r}")
        except (TypeError, ValueError) as exc:
            errors.append(f"op[{i}] {op}: 参数解析失败 ({exc})")

    part = _infer_has_body(part)
    return part, notes, errors, cam_overrides
