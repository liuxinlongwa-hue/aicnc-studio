"""无 Key / 离线模式下的规则式特征审查与修改兜底（从 ai_service.py 抽离）。"""
from __future__ import annotations

import re
import time
from typing import Optional

from app.models.schemas import (
    FeatureItem,
    FeaturePatch,
    FeatureReviewFinding,
    FeatureReviewResponse,
    MachineProfile,
    MaterialPreset,
    OperationOverride,
    OperationPlan,
    PartModel,
    SelectedGeomRef,
    ToolItem,
)
from app.services.feature_links import propagate_feature_links
from app.services.sketch_solver import solve_sketch_constraints

def _rule_based_review_and_modify(
    part: PartModel,
    selected: list[FeatureItem],
    geom_refs: list[SelectedGeomRef],
    user_prompt: str,
    mode: str,
    machine: MachineProfile,
    material: MaterialPreset,
    tools: list[ToolItem],
) -> FeatureReviewResponse:
    findings: list[FeatureReviewFinding] = []
    patches: list[FeaturePatch] = []
    prompt = user_prompt.strip()

    dia_m = re.search(r"(?:直径|孔径|孔|Ø|ø|D|d)\s*(?:改成|改为|设为|调成|=|到)?\s*(\d+(?:\.\d+)?)", prompt)
    depth_m = re.search(r"(?:深度|深|切深|扎深)\s*(?:改成|改为|设为|调成|=|到)?\s*(\d+(?:\.\d+)?)", prompt)
    r_m = re.search(r"(?:R角|r角|内圆角|外圆角|倒圆角|圆角|R|r)\s*(?:改成|改为|设为|调成|倒|=|到)?\s*[Rr]?\s*(\d+(?:\.\d+)?)", prompt)
    c_m = re.search(r"(?:倒斜角|斜角|倒角|去毛刺|C|c)\s*(?:改成|改为|设为|调成|倒|=|到)?\s*[Cc]?\s*(\d+(?:\.\d+)?)", prompt)
    thick_m = re.search(r"(?:厚度|加厚|减薄|厚)\s*(?:改成|改为|设为|调成|=|到)?\s*(\d+(?:\.\d+)?)", prompt)
    len_m = re.search(r"(?:长度|加长|拉长|X方向|长)\s*(?:改成|改为|设为|调成|=|到)?\s*(\d+(?:\.\d+)?)", prompt)
    wid_m = re.search(r"(?:宽度|加宽|拉宽|Y方向|宽)\s*(?:改成|改为|设为|调成|=|到)?\s*(\d+(?:\.\d+)?)", prompt)
    allow_m = re.search(r"(?:余量)\s*(?:改成|改为|设为|调成|=|到)?\s*(\d+(?:\.\d+)?)", prompt)
    want_clear = any(k in prompt for k in ("取消", "清零", "直角", "去掉圆角", "去掉倒角"))
    want_delete = any(k in prompt for k in ("删掉", "删除", "移除", "去掉这个", "撤掉这个", "不要这个")) and not any(
        k in prompt for k in ("去掉圆角", "去掉倒角")
    )
    want_helical = any(k in prompt for k in ("螺旋", "镗孔", "铣孔", "helical"))
    want_drill = any(k in prompt for k in ("啄钻", "麻花钻", "钻孔", "drill")) and not want_helical

    if any(k in prompt for k in ("撤销", "撤回", "回到上一步")) and not any(k in prompt for k in ("但保留", "只撤", "删掉")):
        return FeatureReviewResponse(
            used_live_ai=False,
            provider_label="内置 CNC 工艺引擎",
            summary="已撤销上一步操作",
            findings=[],
            patches=[],
            undo_steps=1,
            redo_steps=0,
        )
    if any(k in prompt for k in ("重做", "恢复撤销")) or prompt.lower() == "redo":
        return FeatureReviewResponse(
            used_live_ai=False,
            provider_label="内置 CNC 工艺引擎",
            summary="已重做上一步操作",
            findings=[],
            patches=[],
            undo_steps=0,
            redo_steps=1,
        )

    # 相对增量偏移解析（如“往右移 10mm / 左移 5 / 上移 6 / 再加深 3mm / 再大 2mm”）
    shift_right_m = re.search(r"(?:往右|向右|右移)[移动]?\s*(\d+(?:\.\d+)?)", prompt)
    shift_left_m = re.search(r"(?:往左|向左|左移)[移动]?\s*(\d+(?:\.\d+)?)", prompt)
    shift_up_m = re.search(r"(?:往上|向上|上移|往后)[移动]?\s*(\d+(?:\.\d+)?)", prompt)
    shift_down_m = re.search(r"(?:往下|向下|下移|往前)[移动]?\s*(\d+(?:\.\d+)?)", prompt)
    delta_depth_m = re.search(r"(?:再加深|加深了?|深增加)\s*(\d+(?:\.\d+)?)", prompt)
    delta_dia_m = re.search(r"(?:再大|加大|放大|扩孔|扩)\s*(\d+(?:\.\d+)?)", prompt)
    shift_dx = (float(shift_right_m.group(1)) if shift_right_m else 0.0) - (float(shift_left_m.group(1)) if shift_left_m else 0.0)
    shift_dy = (float(shift_up_m.group(1)) if shift_up_m else 0.0) - (float(shift_down_m.group(1)) if shift_down_m else 0.0)

    is_modify_intent = (mode == "modify") or bool(
        dia_m or depth_m or r_m or c_m or thick_m or len_m or wid_m or allow_m or want_clear or want_delete or want_helical or want_drill
        or shift_dx != 0.0 or shift_dy != 0.0 or delta_depth_m or delta_dia_m
    )

    # 先处理用户在 3D 中选中的「角 / 边 / 面」(SelectedGeomRef)
    sel_corners = [g for g in geom_refs if g.kind == "corner"]
    sel_edges = [g for g in geom_refs if g.kind == "edge"]
    sel_faces = [g for g in geom_refs if g.kind == "face"]
    pos_x_m = re.search(r"[Xx]\s*(?:移到|改到|改成|改为|设为|=|到)?\s*(\d+(?:\.\d+)?)", prompt)
    pos_y_m = re.search(r"[Yy]\s*(?:移到|改到|改成|改为|设为|=|到)?\s*(\d+(?:\.\d+)?)", prompt)
    coord_m = re.search(r"(?:移到|坐标|位置|搬到|放到)\s*[（(]?\s*(\d+(?:\.\d+)?)\s*[,，\s]\s*(\d+(?:\.\d+)?)\s*[）)]?", prompt)
    want_through = any(k in prompt for k in ("通孔", "打穿", "穿透", "贯通"))

    if sel_corners:
        outer_corner_keys = [g.id.replace("corner_", "") for g in sel_corners if g.id in ("corner_fl", "corner_fr", "corner_br", "corner_bl")]
        pocket_corners = [g for g in sel_corners if g.id.startswith("corner_pocket_") and g.linked_feature_id]
        corner_names = "、".join(g.label for g in sel_corners)
        if is_modify_intent and (r_m or want_clear):
            new_r = 0.0 if want_clear and not r_m else min(float(r_m.group(1)), min(part.length_x, part.width_y) * 0.4)
            if outer_corner_keys:
                base_map = {
                    "fl": part.corner_fillets.get("fl", part.edge_fillet),
                    "fr": part.corner_fillets.get("fr", part.edge_fillet),
                    "br": part.corner_fillets.get("br", part.edge_fillet),
                    "bl": part.corner_fillets.get("bl", part.edge_fillet),
                }
                next_map = dict(base_map)
                for ck in outer_corner_keys:
                    if ck in next_map:
                        next_map[ck] = round(new_r, 2)
                patches.append(
                    FeaturePatch(
                        target_scope="part",
                        feature_id="__part__",
                        feature_name=f"所选 {len(outer_corner_keys)} 个外棱角 ({corner_names})",
                        field="corner_fillets",
                        field_label="局部外圆角 R (mm)",
                        old_value=base_map,
                        new_value=next_map,
                        reason=f"仅将选中的「{corner_names}」倒圆角修改为 R{new_r:g}mm，其余未选角保持不变。",
                    )
                )
            seen_pk_ids: set[str] = set()
            for pc in pocket_corners:
                fid_pk = pc.linked_feature_id or ""
                if fid_pk in seen_pk_ids:
                    continue
                seen_pk_ids.add(fid_pk)
                pk_feat = next((f for f in part.features if f.id == fid_pk), None)
                if pk_feat:
                    patches.append(
                        FeaturePatch(
                            target_scope="feature",
                            feature_id=pk_feat.id,
                            feature_name=pk_feat.name,
                            field="corner_radius",
                            field_label="型腔内圆角 R (mm)",
                            old_value=pk_feat.corner_radius,
                            new_value=round(new_r, 2),
                            reason=f"按选中的内角将 {pk_feat.name} 的内 R 角改为 R{new_r:g}mm。",
                        )
                    )
        findings.append(
            FeatureReviewFinding(
                feature_id=sel_corners[0].id,
                feature_name=corner_names,
                severity="ok",
                title=f"已识别选中 {len(sel_corners)} 个棱角",
                explanation="外轮廓与型腔内部竖直圆角均由立铣刀圆弧插补一次成型；内 R 角越大越不容易振刀断小刀。",
                recommendation="可指定倒 R3~R12 圆角消除尖角应力，或清零恢复 90° 直角。",
            )
        )

    if sel_edges:
        outer_edge_keys = [g.id.replace("edge_", "") for g in sel_edges if g.id.startswith("edge_top_")]
        has_circular_top_edge = any(g.id in ("edge_outer_top_circle", "edge_circular_top") for g in sel_edges)
        linked_edges = [g for g in sel_edges if g.linked_feature_id]
        edge_names = "、".join(g.label for g in sel_edges)
        want_round_top = any(k in prompt for k in ("圆角", "圆润", "弧", "圆边", "R", "r")) and not (c_m or "斜角" in prompt)
        want_chamfer_top = bool(c_m or "斜角" in prompt or "毛刺" in prompt or ("倒角" in prompt and not want_round_top))

        if is_modify_intent and (want_round_top or want_chamfer_top or want_clear):
            if want_clear and not r_m and not c_m:
                if outer_edge_keys:
                    base_tef = {k: part.top_edge_fillets.get(k, part.top_fillet) for k in ("top_front", "top_back", "top_left", "top_right")}
                    next_tef = {**base_tef, **{ek: 0.0 for ek in outer_edge_keys}}
                    base_ec = {k: part.edge_chamfers.get(k, part.edge_chamfer) for k in ("top_front", "top_back", "top_left", "top_right")}
                    next_ec = {**base_ec, **{ek: 0.0 for ek in outer_edge_keys}}
                    patches.append(FeaturePatch(target_scope="part", feature_id="__part__", feature_name=edge_names, field="top_edge_fillets", field_label="顶边圆润 R", old_value=base_tef, new_value=next_tef, reason="取消所选顶边圆角。"))
                    patches.append(FeaturePatch(target_scope="part", feature_id="__part__", feature_name=edge_names, field="edge_chamfers", field_label="顶边斜角 C", old_value=base_ec, new_value=next_ec, reason="取消所选顶边斜角。"))
                elif has_circular_top_edge:
                    patches.append(FeaturePatch(target_scope="part", feature_id="__part__", feature_name="圆形顶边", field="top_fillet", field_label="顶边圆润 R", old_value=part.top_fillet, new_value=0.0, reason="取消圆边倒圆。"))
                    patches.append(FeaturePatch(target_scope="part", feature_id="__part__", feature_name="圆形顶边", field="edge_chamfer", field_label="顶边斜角 C", old_value=part.edge_chamfer, new_value=0.0, reason="取消圆边斜角。"))
                for he in linked_edges:
                    hf = next((f for f in part.features if f.id == (he.linked_feature_id or "")), None)
                    if hf:
                        patches.append(FeaturePatch(target_scope="feature", feature_id=hf.id, feature_name=hf.name, field="chamfer", field_label="倒斜角 C", old_value=hf.chamfer, new_value=0.0, reason="取消斜角。"))
                        patches.append(FeaturePatch(target_scope="feature", feature_id=hf.id, feature_name=hf.name, field="top_fillet", field_label="倒圆角 R", old_value=hf.top_fillet, new_value=0.0, reason="取消圆角。"))
            elif want_round_top:
                new_rf = min(6.0, max(0.4, float(r_m.group(1)) if r_m else 2.5))
                if outer_edge_keys:
                    base_tef = {k: part.top_edge_fillets.get(k, part.top_fillet) for k in ("top_front", "top_back", "top_left", "top_right")}
                    next_tef = {**base_tef, **{ek: round(new_rf, 2) for ek in outer_edge_keys}}
                    patches.append(FeaturePatch(target_scope="part", feature_id="__part__", feature_name=f"所选 {len(outer_edge_keys)} 条顶面边", field="top_edge_fillets", field_label="顶边圆润 R (mm)", old_value=base_tef, new_value=next_tef, reason=f"给「{edge_names}」倒 R{new_rf:g} 圆润圆弧角（T09 球头刀 3D 分层扫掠）。"))
                elif has_circular_top_edge:
                    patches.append(FeaturePatch(target_scope="part", feature_id="__part__", feature_name="圆形外顶边", field="top_fillet", field_label="顶边圆润 R (mm)", old_value=part.top_fillet, new_value=round(new_rf, 2), reason=f"给圆形顶边倒 R{new_rf:g} 圆润圆角。"))
                seen_le_ids: set[str] = set()
                for he in linked_edges:
                    fid_le = he.linked_feature_id or ""
                    if fid_le in seen_le_ids:
                        continue
                    seen_le_ids.add(fid_le)
                    hf = next((f for f in part.features if f.id == fid_le), None)
                    if hf:
                        patches.append(FeaturePatch(target_scope="feature", feature_id=hf.id, feature_name=hf.name, field="top_fillet", field_label="孔口/边圆润 R (mm)", old_value=hf.top_fillet, new_value=round(min(new_rf, (hf.diameter or 20) * 0.35), 2), reason=f"为 {hf.name} 口部倒 R{new_rf:g} 圆润圆角。"))
            else:
                new_c = min(3.5, max(0.2, float(c_m.group(1)) if c_m else 1.0))
                if outer_edge_keys:
                    base_ec = {k: part.edge_chamfers.get(k, part.edge_chamfer) for k in ("top_front", "top_back", "top_left", "top_right")}
                    next_ec = {**base_ec, **{ek: round(new_c, 2) for ek in outer_edge_keys}}
                    patches.append(FeaturePatch(target_scope="part", feature_id="__part__", feature_name=f"所选 {len(outer_edge_keys)} 条顶面边", field="edge_chamfers", field_label="局部顶面倒斜角 C (mm)", old_value=base_ec, new_value=next_ec, reason=f"仅对选中的「{edge_names}」倒 45° 斜角 C{new_c:g}mm，自动联动 T08 90° 倒角刀。"))
                elif has_circular_top_edge:
                    patches.append(FeaturePatch(target_scope="part", feature_id="__part__", feature_name="圆形外顶边", field="edge_chamfer", field_label="顶边倒斜角 C (mm)", old_value=part.edge_chamfer, new_value=round(new_c, 2), reason=f"圆形顶边倒 45° 斜角 C{new_c:g}mm。"))
                seen_le_ids = set()
                for he in linked_edges:
                    fid_le = he.linked_feature_id or ""
                    if fid_le in seen_le_ids:
                        continue
                    seen_le_ids.add(fid_le)
                    hf = next((f for f in part.features if f.id == fid_le), None)
                    if hf:
                        patches.append(FeaturePatch(target_scope="feature", feature_id=hf.id, feature_name=hf.name, field="chamfer", field_label="轮廓/孔口倒斜角 C (mm)", old_value=hf.chamfer, new_value=round(new_c, 2), reason=f"为 {hf.name} 边缘增加 C{new_c:g}mm 45° 去毛刺倒角。"))
        findings.append(
            FeatureReviewFinding(
                feature_id=sel_edges[0].id,
                feature_name=edge_names,
                severity="ok",
                title=f"已识别选中 {len(sel_edges)} 条棱边",
                explanation="三轴 CNC 支持两种顶边加工：① 圆润弧面 R 角（T09 球头刀 3D 分层扫掠或内R成型刀）；② 45° 去毛刺斜角 C（T08 90° 倒角刀侧刃一刀走边）。",
                recommendation="想要圆润手感建议改倒 R2~R3 圆角；仅需去毛刺划手建议用 C0.5~C1.0 斜角。",
            )
        )

    if sel_faces:
        face_names = "、".join(g.label for g in sel_faces)
        has_side = any(g.id in ("face_front", "face_back", "face_left", "face_right") for g in sel_faces)
        linked_face_feats: list[FeatureItem] = []
        seen_lff: set[str] = set()
        for gf in sel_faces:
            if gf.linked_feature_id and gf.linked_feature_id not in seen_lff:
                lf = next((f for f in part.features if f.id == gf.linked_feature_id), None)
                if lf:
                    seen_lff.add(lf.id)
                    linked_face_feats.append(lf)

        if is_modify_intent:
            # 1) 若选中的是孔内壁/盲孔底/型腔壁/型腔底/凸台面且指令是在修改该特征参数，直接改该特征（并自动联动 2D 草图）
            for lf in linked_face_feats:
                if coord_m:
                    nx, ny = float(coord_m.group(1)), float(coord_m.group(2))
                    if nx != lf.x:
                        patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="x", field_label="X 坐标 (mm)", old_value=lf.x, new_value=nx, reason=f"整体移动 {lf.name} 至 X={nx:g}mm。"))
                    if ny != lf.y:
                        patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="y", field_label="Y 坐标 (mm)", old_value=lf.y, new_value=ny, reason=f"整体移动 {lf.name} 至 Y={ny:g}mm。"))
                else:
                    if pos_x_m:
                        nx = float(pos_x_m.group(1))
                        if nx != lf.x:
                            patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="x", field_label="X 坐标 (mm)", old_value=lf.x, new_value=nx, reason=f"整体移动 {lf.name} 至 X={nx:g}mm。"))
                    if pos_y_m:
                        ny = float(pos_y_m.group(1))
                        if ny != lf.y:
                            patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="y", field_label="Y 坐标 (mm)", old_value=lf.y, new_value=ny, reason=f"整体移动 {lf.name} 至 Y={ny:g}mm。"))

                if dia_m and lf.type in ("hole", "boss") and not ("加" in prompt or "打" in prompt or "掏" in prompt):
                    nd = float(dia_m.group(1))
                    if nd != lf.diameter:
                        patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="diameter", field_label="直径 Ø (mm)", old_value=lf.diameter, new_value=nd, reason=f"修改 {lf.name} 直径为 Ø{nd:g}mm。"))
                if want_through and lf.type == "hole":
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="depth", field_label="加工深度 (mm)", old_value=lf.depth, new_value=part.thickness_z, reason=f"将 {lf.name} 打穿为通孔（深 {part.thickness_z:g}mm）。"))
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="through", field_label="通孔", old_value=lf.through, new_value=True, reason="设为通孔。"))
                elif depth_m and not ("加" in prompt or "打" in prompt or "掏" in prompt):
                    ndep = min(part.thickness_z, max(0.5, float(depth_m.group(1))))
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="depth", field_label="加工深度 (mm)", old_value=lf.depth, new_value=ndep, reason=f"修改 {lf.name} 深度为 {ndep:g}mm。"))
                    if lf.type == "hole" and ndep < part.thickness_z - 0.3 and lf.through:
                        patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="through", field_label="通孔", old_value=lf.through, new_value=False, reason="深度小于板厚，转为盲孔。"))
                if want_helical and lf.type == "hole" and lf.hole_strategy != "helical_bore":
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="hole_strategy", field_label="孔加工方式", old_value=lf.hole_strategy, new_value="helical_bore", reason="改用螺旋镗孔，圆度更高且少换刀。"))
                if r_m and lf.type in ("hole", "pocket", "slot", "boss") and not ("内" in prompt):
                    nrf = min(4.0, max(0.3, float(r_m.group(1))))
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="top_fillet", field_label="顶口圆润倒圆 R (mm)", old_value=lf.top_fillet, new_value=nrf, reason=f"给 {lf.name} 顶口倒 R{nrf:g} 圆润圆角。"))
                elif (c_m or "斜角" in prompt or "毛刺" in prompt) and lf.type in ("hole", "pocket", "slot", "boss"):
                    ncf = min(3.5, max(0.2, float(c_m.group(1)) if c_m else 1.0))
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="chamfer", field_label="顶口倒斜角 C (mm)", old_value=lf.chamfer, new_value=ncf, reason=f"给 {lf.name} 顶口倒 C{ncf:g} 45° 斜角。"))
                if allow_m and lf.type in ("pocket", "slot"):
                    nal = float(allow_m.group(1))
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="wall_finish_allowance", field_label="侧壁精修余量 (mm)", old_value=lf.wall_finish_allowance, new_value=nal, reason=f"调整 {lf.name} 侧壁精修余量为 {nal:g}mm。"))
                if len_m and lf.type in ("pocket", "slot", "boss"):
                    nl = max(4.0, float(len_m.group(1)))
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="length", field_label="长度 (mm)", old_value=lf.length, new_value=nl, reason=f"调整 {lf.name} 长度为 {nl:g}mm。"))
                if wid_m and lf.type in ("pocket", "slot", "boss"):
                    nw = max(4.0, float(wid_m.group(1)))
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="width", field_label="宽度 (mm)", old_value=lf.width, new_value=nw, reason=f"调整 {lf.name} 宽度为 {nw:g}mm。"))

            # 2) 若选中的是零件外表面（未绑定局部特征），直接修改零件外形尺寸或飞面余量
            if not linked_face_feats:
                is_outer_cyl = any(g.id == "face_outer_cyl" for g in sel_faces) or (
                    part.part_shape == "circular" and any(g.id in ("face_top", "face_bottom") for g in sel_faces)
                )
                if is_outer_cyl and dia_m and not any(k in prompt for k in ("加", "掏", "打", "钻", "孔")):
                    ndia = max(12.0, float(dia_m.group(1)))
                    patches.append(
                        FeaturePatch(
                            target_scope="part",
                            feature_id="__part__",
                            feature_name="圆形外轮廓",
                            field="length_x",
                            field_label="圆盘外径 Ø (X)",
                            old_value=part.length_x,
                            new_value=ndia,
                            reason=f"同步调整圆形工件外径为 Ø{ndia:g}mm。",
                        )
                    )
                    patches.append(
                        FeaturePatch(
                            target_scope="part",
                            feature_id="__part__",
                            feature_name="圆形外轮廓",
                            field="width_y",
                            field_label="圆盘外径 Ø (Y)",
                            old_value=part.width_y,
                            new_value=ndia,
                            reason=f"同步调整圆形工件外径为 Ø{ndia:g}mm。",
                        )
                    )
                if thick_m:
                    nv = max(3.0, float(thick_m.group(1)))
                    patches.append(
                        FeaturePatch(
                            target_scope="part",
                            feature_id="__part__",
                            feature_name=face_names,
                            field="thickness_z",
                            field_label="零件厚度 Z (mm)",
                            old_value=part.thickness_z,
                            new_value=nv,
                            reason=f"按指令将零件厚度调整为 {nv:g}mm。",
                        )
                    )
                if len_m:
                    nv = max(10.0, float(len_m.group(1)))
                    patches.append(
                        FeaturePatch(
                            target_scope="part",
                            feature_id="__part__",
                            feature_name=face_names,
                            field="length_x",
                            field_label="零件长度 X (mm)",
                            old_value=part.length_x,
                            new_value=nv,
                            reason=f"按指令将零件长度调整为 {nv:g}mm。",
                        )
                    )
                if wid_m:
                    nv = max(10.0, float(wid_m.group(1)))
                    patches.append(
                        FeaturePatch(
                            target_scope="part",
                            feature_id="__part__",
                            feature_name=face_names,
                            field="width_y",
                            field_label="零件宽度 Y (mm)",
                            old_value=part.width_y,
                            new_value=nv,
                            reason=f"按指令将零件宽度调整为 {nv:g}mm。",
                        )
                    )
            if allow_m and any(g.id == "face_top" for g in sel_faces):
                nv = max(0.0, min(5.0, float(allow_m.group(1))))
                patches.append(
                    FeaturePatch(
                        target_scope="part",
                        feature_id="__part__",
                        feature_name="顶面 (Z=0)",
                        field="stock_top_allowance",
                        field_label="顶面飞面余量 (mm)",
                        old_value=part.stock_top_allowance,
                        new_value=nv,
                        reason=f"将顶面飞面找平余量调整为 {nv:g}mm。",
                    )
                )
            # 在选中的顶面/型腔底面/凸台顶面快速加孔
            if ("加" in prompt or "掏" in prompt or "打" in prompt) and ("孔" in prompt) and dia_m:
                f0 = sel_faces[0]
                cx = f0.position[0] if len(f0.position) >= 2 else part.length_x / 2.0
                cy = f0.position[1] if len(f0.position) >= 2 else part.width_y / 2.0
                z_drop = abs(f0.position[2]) if len(f0.position) >= 3 and f0.position[2] < 0 else 0.0
                d_val = float(dia_m.group(1))
                is_th = "通孔" in prompt or "穿透" in prompt or "打穿" in prompt
                raw_dep = float(depth_m.group(1)) if depth_m else (part.thickness_z if is_th else 10.0)
                abs_dep = part.thickness_z if is_th else min(part.thickness_z, z_drop + raw_dep)
                nf = FeatureItem(
                    id=f"f_face_h_{int(time.time()) % 10000}",
                    name=f"{f0.label.split(' ')[0]} Ø{d_val:g}×{abs_dep:g}",
                    type="hole",
                    x=round(cx, 2),
                    y=round(cy, 2),
                    diameter=d_val,
                    depth=round(abs_dep, 2),
                    through=is_th or abs_dep >= part.thickness_z - 0.2,
                    hole_strategy="helical_bore" if d_val > 12 else "auto",
                    notes=f"由 AI 根据所选面「{f0.label}」生成",
                )
                patches.append(
                    FeaturePatch(
                        target_scope="add_feature",
                        feature_id=nf.id,
                        feature_name=nf.name,
                        field="feature",
                        field_label="在所选面新增孔特征",
                        old_value="无",
                        new_value=nf.model_dump(),
                        reason=f"在「{f0.label}」中心新增 Ø{d_val:g} 深 {abs_dep:g}mm 孔。",
                    )
                )
        findings.append(
            FeatureReviewFinding(
                feature_id=sel_faces[0].id,
                feature_name=face_names,
                severity="warn" if has_side else "ok",
                title=f"已识别选中 {len(sel_faces)} 个面" + ("（含侧面）" if has_side else ""),
                explanation=(
                    "三轴 CNC 主轴沿 Z 轴向下加工：顶面与型腔底面可直接一次性钻铣掏空；若需在侧面钻孔/开槽，需在第二序翻面立夹。"
                    if has_side
                    else "所选水平面可直接三轴钻铣或在此面新建 2D 草图进行拉伸掏空/建凸台。"
                ),
                recommendation="可直接在下方输入修改尺寸/加孔指令，或点击「在此面新建 2D 草图」手动绘制掏空。",
            )
        )

    end_mills = [t for t in tools if t.type == "end_mill" and t.suitable_for_steel]
    drills = [t for t in tools if t.type == "drill" and t.suitable_for_steel]
    smallest_em = min(end_mills, key=lambda t: t.diameter) if end_mills else None

    for feat in selected:
        if is_modify_intent:
            if want_delete and feat.type != "top_face":
                patches.append(
                    FeaturePatch(
                        target_scope="delete_feature",
                        feature_id=feat.id,
                        feature_name=feat.name,
                        field="delete",
                        field_label="删除特征",
                        old_value=feat.name,
                        new_value="已移除",
                        reason=f"按指令删除 {feat.name}。",
                    )
                )
                continue
            if shift_dx != 0.0:
                nx = round(max(4.0, min(part.length_x - 4.0, feat.x + shift_dx)), 2)
                if nx != feat.x:
                    patches.append(FeaturePatch(feature_id=feat.id, feature_name=feat.name, field="x", field_label="X 坐标 (mm)", old_value=feat.x, new_value=nx, reason=f"X 坐标{'右' if shift_dx > 0 else '左'}移至 {nx:g}mm。"))
            if shift_dy != 0.0:
                ny = round(max(4.0, min(part.width_y - 4.0, feat.y + shift_dy)), 2)
                if ny != feat.y:
                    patches.append(FeaturePatch(feature_id=feat.id, feature_name=feat.name, field="y", field_label="Y 坐标 (mm)", old_value=feat.y, new_value=ny, reason=f"Y 坐标{'上' if shift_dy > 0 else '下'}移至 {ny:g}mm。"))
            if delta_dia_m and feat.type in ("hole", "boss") and not dia_m:
                new_d = round((feat.diameter or 10.0) + float(delta_dia_m.group(1)), 2)
                patches.append(FeaturePatch(feature_id=feat.id, feature_name=feat.name, field="diameter", field_label="孔径 Ø (mm)", old_value=feat.diameter, new_value=new_d, reason=f"孔径增加至 Ø{new_d:g}mm。"))
            if delta_depth_m and not depth_m:
                new_dep = round(min(part.thickness_z, feat.depth + float(delta_depth_m.group(1))), 2)
                if new_dep != feat.depth:
                    patches.append(FeaturePatch(feature_id=feat.id, feature_name=feat.name, field="depth", field_label="加工深度 (mm)", old_value=feat.depth, new_value=new_dep, reason=f"深度增加至 {new_dep:g}mm。"))
            if dia_m and feat.type == "hole":
                new_d = float(dia_m.group(1))
                if new_d != feat.diameter:
                    patches.append(
                        FeaturePatch(
                            feature_id=feat.id,
                            feature_name=feat.name,
                            field="diameter",
                            field_label="孔径 Ø (mm)",
                            old_value=feat.diameter,
                            new_value=new_d,
                            reason=f"按指令将 {feat.name} 孔径修改为 Ø{new_d:g}mm。",
                        )
                    )
            if depth_m:
                new_dep = float(depth_m.group(1))
                if new_dep != feat.depth:
                    patches.append(
                        FeaturePatch(
                            feature_id=feat.id,
                            feature_name=feat.name,
                            field="depth",
                            field_label="加工深度 (mm)",
                            old_value=feat.depth,
                            new_value=new_dep,
                            reason=f"按指令将 {feat.name} 深度调整为 {new_dep:g}mm。",
                        )
                    )
            if r_m and feat.type in ("pocket", "slot", "contour"):
                new_r = float(r_m.group(1))
                if new_r != feat.corner_radius:
                    patches.append(
                        FeaturePatch(
                            feature_id=feat.id,
                            feature_name=feat.name,
                            field="corner_radius",
                            field_label="内/外 R 角 (mm)",
                            old_value=feat.corner_radius,
                            new_value=new_r,
                            reason=f"将 {feat.name} 的 R 角调整为 R{new_r:g}。",
                        )
                    )
            if feat.type in ("hole", "boss"):
                if r_m or (any(k in prompt for k in ("圆角", "圆润", "弧")) and not (c_m or "斜角" in prompt)):
                    nrf = min(4.0, max(0.3, float(r_m.group(1)) if r_m else 1.5))
                    patches.append(
                        FeaturePatch(
                            feature_id=feat.id,
                            feature_name=feat.name,
                            field="top_fillet",
                            field_label="顶口圆润 R (mm)",
                            old_value=feat.top_fillet,
                            new_value=nrf,
                            reason=f"给 {feat.name} 顶口倒 R{nrf:g} 圆润圆角。",
                        )
                    )
                elif c_m or "斜角" in prompt or "倒角" in prompt or "毛刺" in prompt:
                    ncf = min(3.5, max(0.2, float(c_m.group(1)) if c_m else 1.0))
                    patches.append(
                        FeaturePatch(
                            feature_id=feat.id,
                            feature_name=feat.name,
                            field="chamfer",
                            field_label="顶口倒斜角 C (mm)",
                            old_value=feat.chamfer,
                            new_value=ncf,
                            reason=f"给 {feat.name} 顶口倒 C{ncf:g} 45° 斜角。",
                        )
                    )
            if allow_m and feat.type in ("pocket", "slot", "contour"):
                new_al = float(allow_m.group(1))
                patches.append(
                    FeaturePatch(
                        feature_id=feat.id,
                        feature_name=feat.name,
                        field="wall_finish_allowance",
                        field_label="侧壁精修余量 (mm)",
                        old_value=feat.wall_finish_allowance,
                        new_value=new_al,
                        reason=f"将精加工余量调整为 {new_al:g}mm。",
                    )
                )
            if want_helical and feat.type == "hole" and feat.hole_strategy != "helical_bore":
                patches.append(
                    FeaturePatch(
                        feature_id=feat.id,
                        feature_name=feat.name,
                        field="hole_strategy",
                        field_label="孔加工方式",
                        old_value=feat.hole_strategy,
                        new_value="helical_bore",
                        reason="改用立铣刀螺旋镗孔，无需单独换钻头且圆度更高。",
                    )
                )
            if want_drill and feat.type == "hole" and feat.hole_strategy != "peck_drill":
                patches.append(
                    FeaturePatch(
                        feature_id=feat.id,
                        feature_name=feat.name,
                        field="hole_strategy",
                        field_label="孔加工方式",
                        old_value=feat.hole_strategy,
                        new_value="peck_drill",
                        reason="切换为麻花钻啄钻排屑模式。",
                    )
                )

        if feat.type == "hole":
            d = feat.diameter or 8.0
            has_drill = any(abs(t.diameter - d) <= 0.15 for t in drills)
            findings.append(
                FeatureReviewFinding(
                    feature_id=feat.id,
                    feature_name=feat.name,
                    severity="warn" if not has_drill else "ok",
                    title=f"无 Ø{d:g} 钻头，推荐螺旋镗孔" if not has_drill else f"Ø{d:g} 孔参数合理",
                    explanation="当前刀库无对应钻头时用立铣刀螺旋镗孔可减少手动换刀并提升圆度。" if not has_drill else "刀库刀具与深度匹配正常。",
                    recommendation="可使用螺旋镗孔或按当前啄钻方案加工。",
                )
            )
        elif feat.type in ("pocket", "slot"):
            r_c = feat.corner_radius
            too_small = smallest_em is not None and r_c > 0 and r_c < smallest_em.diameter / 2.0 + 0.3
            findings.append(
                FeatureReviewFinding(
                    feature_id=feat.id,
                    feature_name=feat.name,
                    severity="warn" if too_small else "ok",
                    title=f"内 R 角 R{r_c:g} 偏小" if too_small else f"型腔深度 {feat.depth:g}mm 与 R{r_c:g} 匹配良好",
                    explanation="建议 R 角 ≥ 3.5mm 以便 Ø6 钢用铣刀顺畅清角并减少换刀。" if too_small else "可采用中心螺旋下刀 + 自适应恒负载开粗。",
                    recommendation="若装配允许可放大内 R 角至 R3.5 或 R4.0。" if too_small else "参数安全，可直接加工。",
                )
            )
        else:
            findings.append(
                FeatureReviewFinding(
                    feature_id=feat.id,
                    feature_name=feat.name,
                    severity="ok",
                    title=f"{feat.name} 检查正常",
                    explanation="特征尺寸与当前机床刚性匹配。",
                    recommendation="可直接生成刀路。",
                )
            )

    all_labels = [g.label for g in geom_refs] + [f.name for f in selected]
    names = "、".join(all_labels[:2]) + (f" 等 {len(all_labels)} 处" if len(all_labels) > 2 else "")
    if is_modify_intent and patches:
        findings = [fd for fd in findings if fd.severity != "ok"]
        short_changes = " · ".join(f"{p.field_label.split(' ')[0]}→{p.new_value}" for p in patches[:2] if not isinstance(p.new_value, dict))
        summary_txt = f"已修改 {names}" + (f"（{short_changes}）" if short_changes else "")
    else:
        summary_txt = f"已识别「{names}」并完成工艺审查。"
    return FeatureReviewResponse(
        used_live_ai=False,
        provider_label="内置 CNC 工艺引擎",
        summary=summary_txt,
        findings=findings,
        patches=patches,
    )

