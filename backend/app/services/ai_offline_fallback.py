"""从 ai_service.py 拆出的离线演示 / 规则回退建模模块（无 LLM Key 时使用）。"""
from __future__ import annotations

import re
import time
from typing import Optional

from app.models.schemas import FeatureItem, ImageAnalyzeResponse, PartModel, TextToCADResponse
from app.services.ai_geometry_guard import (
    _enrich_feature_count_from_prompt,
    _guard_rebuild_against_regression,
    _infer_has_body,
    _sanitize_ai_part,
    _sync_sketches_with_features,
)
from app.services.cad_compiler import compile_parametric_spec


def _offline_image_demo_part(filename: str) -> ImageAnalyzeResponse:
    part = PartModel(
        id=f"img_demo_{abs(hash(filename)) % 10000}",
        name=f"图纸识别件（{filename.rsplit('.', 1)[0]}）",
        source="image_ai",
        length_x=130.0,
        width_y=85.0,
        thickness_z=18.0,
        stock_x=135.0,
        stock_y=90.0,
        stock_z=20.0,
        stock_top_allowance=1.0,
        origin_mode="top_front_left",
        material_id="a3_steel",
        dimensions_verified=False,
        features=[
            FeatureItem(id="f_top", name="顶面飞面找平", type="top_face", x=65.0, y=42.5, length=130.0, width=85.0, depth=1.0),
            FeatureItem(
                id="f_pocket_img",
                name="主安装型腔（待核对 R 角）",
                type="pocket",
                x=65.0,
                y=42.5,
                length=62.0,
                width=40.0,
                depth=9.0,
                corner_radius=2.5,
                notes="图纸识别内 R 角 2.5mm，建议选中后让 AI 审查当前刀库是否能清根",
            ),
            FeatureItem(id="f_hole_c", name="中心大孔 Ø16（建议螺旋镗孔）", type="hole", x=65.0, y=42.5, diameter=16.0, depth=18.0, through=True, hole_strategy="auto"),
            FeatureItem(id="f_hole_a", name="固定孔 A (Ø8)", type="hole", x=18.0, y=18.0, diameter=8.0, depth=18.0, through=True),
            FeatureItem(id="f_hole_b", name="固定孔 B (Ø8)", type="hole", x=112.0, y=18.0, diameter=8.0, depth=18.0, through=True),
            FeatureItem(id="f_hole_d", name="固定孔 C (Ø8)", type="hole", x=18.0, y=67.0, diameter=8.0, depth=18.0, through=True),
            FeatureItem(id="f_hole_e", name="固定孔 D (Ø8)", type="hole", x=112.0, y=67.0, diameter=8.0, depth=18.0, through=True),
            FeatureItem(id="f_contour", name="外轮廓四周精修", type="contour", x=65.0, y=42.5, length=130.0, width=85.0, depth=14.0, corner_radius=4.0),
        ],
    )
    return ImageAnalyzeResponse(
        used_live_ai=False,
        provider_label="离线演示识图（未配置 API Key）",
        part=part,
        confidence_notes=[
            "当前未检测到有效 API Key，已生成高精度演示重建模型供您体验全流程。",
            "已自动初始化毛坯 135×90×20mm，成品 130×85×18mm，顶面留 1.0mm 飞面余量。",
        ],
        items_to_verify=[
            "请核对工件总厚度（18mm）与毛坯厚度（20mm）是否与您的实物一致。",
            "请重点核对主型腔内圆角 R2.5 是否允许放大至 R3.5（可减少一次手动换刀）。",
        ],
    )


def _offline_text_to_cad(prompt: str, current_part: Optional[PartModel]) -> TextToCADResponse:
    """断网/无 Key 时的增强中文大白话正则建模兜底（支持多轮相对偏移与纯撤销/重做）。"""
    if current_part is not None:
        if any(k in prompt for k in ("撤销", "撤回", "回到上一步")) and not any(k in prompt for k in ("但保留", "只撤", "删掉")):
            return TextToCADResponse(
                used_live_ai=False,
                provider_label="离线自然语言解析引擎",
                part=current_part,
                summary="已撤销上一步操作",
                parsed_steps=[],
                undo_steps=1,
                redo_steps=0,
            )
        if any(k in prompt for k in ("重做", "恢复撤销")) or prompt.strip().lower() == "redo":
            return TextToCADResponse(
                used_live_ai=False,
                provider_label="离线自然语言解析引擎",
                part=current_part,
                summary="已重做上一步操作",
                parsed_steps=[],
                undo_steps=0,
                redo_steps=1,
            )

        # 针对已有零件的相对追问（例如 “刚才那个孔再往右移 10mm / 再加深 4mm”）
        shift_r = re.search(r"(?:往右|向右|右移)[移动]?\s*(\d+(?:\.\d+)?)", prompt)
        shift_l = re.search(r"(?:往左|向左|左移)[移动]?\s*(\d+(?:\.\d+)?)", prompt)
        shift_u = re.search(r"(?:往上|向上|上移|往后)[移动]?\s*(\d+(?:\.\d+)?)", prompt)
        shift_d = re.search(r"(?:往下|向下|下移|往前)[移动]?\s*(\d+(?:\.\d+)?)", prompt)
        delta_dep = re.search(r"(?:再加深|加深了?|深增加)\s*(\d+(?:\.\d+)?)", prompt)
        delta_dia = re.search(r"(?:再大|加大|放大|扩孔|扩)\s*(\d+(?:\.\d+)?)", prompt)
        if any((shift_r, shift_l, shift_u, shift_d, delta_dep, delta_dia)):
            next_p = current_part.model_copy(deep=True)
            targets = [f for f in next_p.features if f.type != "top_face"]
            if targets:
                tgt = targets[-1]
                dx = (float(shift_r.group(1)) if shift_r else 0.0) - (float(shift_l.group(1)) if shift_l else 0.0)
                dy = (float(shift_u.group(1)) if shift_u else 0.0) - (float(shift_d.group(1)) if shift_d else 0.0)
                tgt.x = round(max(4.0, min(next_p.length_x - 4.0, tgt.x + dx)), 2)
                tgt.y = round(max(4.0, min(next_p.width_y - 4.0, tgt.y + dy)), 2)
                if delta_dep:
                    tgt.depth = round(min(next_p.thickness_z, tgt.depth + float(delta_dep.group(1))), 2)
                    tgt.through = tgt.depth >= next_p.thickness_z - 0.3
                if delta_dia and tgt.type in ("hole", "boss"):
                    tgt.diameter = round((tgt.diameter or 10.0) + float(delta_dia.group(1)), 2)
                next_p, _ = _sanitize_ai_part(next_p)
                next_p = _sync_sketches_with_features(next_p)
                next_p = _infer_has_body(next_p)
                return TextToCADResponse(
                    used_live_ai=False,
                    provider_label="离线自然语言解析引擎",
                    part=next_p,
                    summary=f"已调整 {tgt.name} 参数",
                    parsed_steps=[f"{tgt.name} → ({tgt.x:g},{tgt.y:g}) 深{tgt.depth:g}"],
                )

    dim_m = re.search(r"(\d+(?:\.\d+)?)\s*[xX×\*]\s*(\d+(?:\.\d+)?)(?:\s*[xX×\*厚]\s*(\d+(?:\.\d+)?))?", prompt)
    thick_m = re.search(r"(?:厚|厚度)\s*(\d+(?:\.\d+)?)", prompt)
    face_m = re.search(r"(?:飞面|铣面|洗下去|铣下去|平顶)\s*(\d+(?:\.\d+)?)", prompt)
    r_m = re.search(r"[Rr]\s*(\d+(?:\.\d+)?)", prompt)
    # 兼容 “30毫米直径 / 直径30 / Ø30 / 30mm孔” 等所有口语顺序
    dia_m = (
        re.search(r"(?:直径|孔径|螺旋镗|镗孔|镗|钻|Ø|ø)\s*[ØøDd]?\s*(\d+(?:\.\d+)?)", prompt)
        or re.search(r"(\d+(?:\.\d+)?)\s*(?:mm|毫米)?\s*(?:的)?(?:直径|孔径|大孔|盲孔|通孔|圆孔)", prompt)
    )
    depth_m = (
        re.search(r"(?:深|深度|挖深|扎深)\s*(\d+(?:\.\d+)?)", prompt)
        or re.search(r"(\d+(?:\.\d+)?)\s*(?:mm|毫米)?\s*(?:的)?(?:深|深度)", prompt)
    )
    txt_m = re.search(r"(?:刻字|刻上|雕刻文字|刻)\s*[「『'\"“]?([A-Za-z0-9\u4e00-\u9fff\-_.#]+)[」』'\"”]?", prompt)

    # 识别孔数量（两个/2个/三个/3个/四个/4个）
    cn_num = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6}
    cnt_m = re.search(r"([一两二三四五六]|\d+)\s*个?\s*(?:直径|深|盲|通|圆|安装|定位|螺旋|大|小)?\s*孔", prompt)
    hole_count = 1
    if "四角" in prompt:
        hole_count = 4
    elif cnt_m:
        raw_c = cnt_m.group(1)
        hole_count = cn_num.get(raw_c, int(raw_c) if raw_c.isdigit() else 1)
        hole_count = max(1, min(8, hole_count))

    lx = float(dim_m.group(1)) if dim_m else (current_part.length_x if current_part else 120.0)
    ly = float(dim_m.group(2)) if dim_m else (current_part.width_y if current_part else 80.0)
    lz = float(dim_m.group(3)) if (dim_m and dim_m.group(3)) else (float(thick_m.group(1)) if thick_m else (current_part.thickness_z if current_part else 20.0))
    top_al = float(face_m.group(1)) if face_m else (current_part.stock_top_allowance if current_part else 1.0)
    corner_r = float(r_m.group(1)) if r_m else 4.0

    is_round = any(k in prompt for k in ("圆盘", "法兰", "圆棒", "圆形"))
    p_upper = prompt.upper()
    if "304" in prompt or "不锈钢" in prompt:
        mat_id = "ss_304"
    elif "铸铁" in prompt or "HT250" in p_upper:
        mat_id = "cast_iron"
    elif "7075" in prompt or "航空铝" in prompt:
        mat_id = "al_7075"
    elif "铝" in prompt or "6061" in prompt:
        mat_id = "al_6061"
    elif "铜" in prompt or "H59" in p_upper:
        mat_id = "brass_h59"
    elif "45" in prompt:
        mat_id = "steel_45"
    elif "塑料" in prompt or "POM" in p_upper or "赛钢" in prompt:
        mat_id = "pom"
    else:
        mat_id = current_part.material_id if current_part else "a3_steel"

    feats: list[FeatureItem] = (
        [f.model_copy(deep=True) for f in current_part.features]
        if current_part and not dim_m
        else [FeatureItem(id="f_top", name=f"顶面飞面 {top_al:g}mm", type="top_face", x=lx / 2.0, y=ly / 2.0, length=lx, width=ly, depth=top_al)]
    )
    steps = [f"零件与毛坯尺寸：{lx:g} × {ly:g} × {lz:g} mm，顶面飞面 {top_al:g}mm"]

    # 离线贯槽解析：用户说“沿 X 轴从最左到最右 / 左右贯通/通槽”时不能只画中间一个型腔
    p_low = prompt.lower()
    span_axis = ""
    _axis_x = any(k in p_low for k in ("x轴", "x 轴", "x方向", "x 方向", "横向"))
    _axis_y = any(k in p_low for k in ("y轴", "y 轴", "y方向", "y 方向", "纵向"))
    _span_words = any(k in p_low for k in ("最左", "最右", "从左到右", "从左端到右端", "从左边到右边", "左右贯通", "左右通槽", "贯穿左右", "最上", "最下", "从上到下", "上下贯通", "上下通槽", "贯穿上下", "通槽", "贯槽", "贯穿", "贯通"))
    if _axis_x and _span_words:
        span_axis = "x"
    elif _axis_y and _span_words:
        span_axis = "y"
    slot_count_m = re.search(r"([一两二三四五六]|\d+)\s*(?:个|条|道)?\s*槽", prompt)
    slot_count = 1
    if slot_count_m:
        raw_sc = slot_count_m.group(1)
        slot_count = cn_num.get(raw_sc, int(raw_sc) if raw_sc.isdigit() else 1)
        slot_count = max(1, min(10, slot_count))
    slot_width_m = re.search(r"(?:槽宽|宽度|宽)\s*(?:为|是|=|约)?\s*(\d+(?:\.\d+)?)", prompt)

    if any(k in prompt for k in ("槽", "型腔", "挖槽")):
        p_dep = float(depth_m.group(1)) if depth_m else round(min(lz * 0.45, 8.0), 1)
        if "槽" in prompt and span_axis:
            slot_sw = float(slot_width_m.group(1)) if slot_width_m else 8.0
            spec = {
                "shape": "slot",
                "span_axis": span_axis,
                "width": slot_sw,
                "depth": p_dep,
                "pattern": {
                    "kind": "linear",
                    "count": slot_count,
                    "angle_deg": 90.0 if span_axis == "x" else 0.0,
                    "spread": True,
                    "margin": 8.0,
                },
            }
            tmp_layout = PartModel(id="_layout", length_x=lx, width_y=ly, thickness_z=lz)
            span_feats = compile_parametric_spec(spec, tmp_layout, id_prefix=f"f_nl_span_{len(feats)+1}")
            feats.extend(span_feats)
            steps.append(f"添加 {len(span_feats)} 条 {span_axis.upper()} 轴贯通槽（宽 {slot_sw:g} 深 {p_dep:g}mm，两端开口）")
        else:
            feats.append(
                FeatureItem(
                    id=f"f_nl_pocket_{len(feats)+1}",
                    name=f"型腔槽（内 R{corner_r:g} 深{p_dep:g}）",
                    type="pocket",
                    x=lx / 2.0,
                    y=ly / 2.0,
                    length=round(lx * 0.45, 1),
                    width=round(ly * 0.42, 1),
                    depth=p_dep,
                    corner_radius=corner_r,
                )
            )
            steps.append(f"添加型腔特征（深 {p_dep:g}mm，内圆角 R{corner_r:g}）")

    if dia_m or "孔" in prompt:
        hd = float(dia_m.group(1)) if dia_m else 10.0
        h_dep = float(depth_m.group(1)) if depth_m else lz
        is_through = ("通孔" in prompt or "打穿" in prompt) or (h_dep >= lz - 0.5)
        if not is_through and h_dep >= lz:
            lz = round(h_dep + 8.0, 1)
        strat = "helical_bore" if (hd > 12.5 or "螺旋" in prompt or "镗" in prompt) else "auto"
        for i in range(hole_count):
            if hole_count == 4 and "四角" in prompt:
                m_off = min(15.0, lx * 0.16, ly * 0.2)
                hx, hy = [(m_off, m_off), (lx - m_off, m_off), (m_off, ly - m_off), (lx - m_off, ly - m_off)][i]
            else:
                hx = round(lx * (i + 1) / (hole_count + 1), 1)
                hy = round(ly / 2.0, 1)
            feats.append(
                FeatureItem(
                    id=f"f_nl_h{len(feats)+1}",
                    name=f"{'通孔' if is_through else '盲孔'} H{i+1} (Ø{hd:g}×深{h_dep:g})",
                    type="hole",
                    x=hx,
                    y=hy,
                    diameter=hd,
                    depth=h_dep,
                    through=is_through,
                    hole_strategy=strat,
                )
            )
        steps.append(f"添加 {hole_count} 个 Ø{hd:g} × 深{h_dep:g}mm {'通孔' if is_through else '盲孔'}")

    if txt_m:
        engrave_str = txt_m.group(1)
        feats.append(
            FeatureItem(
                id=f"f_nl_text_{len(feats)+1}",
                name=f"刻字「{engrave_str}」",
                type="engrave_text",
                x=round(lx * 0.5, 1),
                y=round(ly * 0.16, 1),
                depth=0.25,
                engrave_text=engrave_str,
                engrave_font_size=8.0,
            )
        )
        steps.append(f"顶面雕刻文字「{engrave_str}」（深 0.25mm）")

    keep_inc = bool(current_part and not dim_m)
    if keep_inc and current_part is not None:
        # 增量兜底：先完整复制原零件（毛坯/夹具/圆角/网格/草纸都在），只覆盖本轮明确解析出的字段，
        # 绝不能再从零构造 PartModel（那会把用户已有模型“复原”掉）。
        part = current_part.model_copy(deep=True)
        part.length_x, part.width_y, part.thickness_z = lx, ly, lz
        part.features = feats
        part.material_id = mat_id
        part.stock_top_allowance = top_al
        if is_round:
            part.part_shape = "circular"
    else:
        part = PartModel(
            id=current_part.id if keep_inc and current_part else f"nl_{abs(hash(prompt + str(time.time()))) % 100000}",
            name=current_part.name if keep_inc and current_part else "大白话自定义零件",
            source="preset",
            part_shape="circular" if is_round else (current_part.part_shape if keep_inc and current_part else "rectangular"),
            length_x=lx,
            width_y=ly,
            thickness_z=lz,
            stock_shape="cylindrical" if is_round else (current_part.stock_shape if keep_inc and current_part else "rectangular"),
            stock_x=lx + 4.0,
            stock_y=ly + 4.0,
            stock_z=lz + top_al + 0.5,
            stock_diameter=(max(lx, ly) + 8.0) if is_round else None,
            stock_top_allowance=top_al,
            origin_mode="top_center",
            material_id=mat_id,
            dimensions_verified=True,
            edge_fillet=current_part.edge_fillet if keep_inc and current_part else 0.0,
            edge_chamfer=current_part.edge_chamfer if keep_inc and current_part else 0.0,
            corner_fillets=dict(current_part.corner_fillets) if keep_inc and current_part else {},
            edge_chamfers=dict(current_part.edge_chamfers) if keep_inc and current_part else {},
            sketch_entities=list(current_part.sketch_entities) if keep_inc and current_part else [],
            features=feats,
        )
    if current_part is not None:
        part, guard_notes = _guard_rebuild_against_regression(current_part, part, prompt)
        steps.extend(guard_notes)
    part, count_notes = _enrich_feature_count_from_prompt(part, prompt)
    steps.extend(count_notes)
    part, san_notes = _sanitize_ai_part(part)
    part = _sync_sketches_with_features(part)
    part = _infer_has_body(part)
    steps.extend([f"[几何校验] {n}" for n in san_notes])
    return TextToCADResponse(
        used_live_ai=False,
        provider_label="离线自然语言解析引擎",
        part=part,
        summary=f"已按描述生成 {part.length_x:g}×{part.width_y:g}×{part.thickness_z:g}mm 零件（共 {len(part.features)} 道特征）。",
        parsed_steps=steps,
    )
