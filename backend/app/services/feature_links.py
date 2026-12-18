"""父子特征联动（v1）：FeatureItem.parent_id + link_position / link_diameter。

在上一版（prev）到新版（part）的变化里，父特征 x/y 移动或直径变化 → 子特征跟随。
"""
from __future__ import annotations

from app.models.schemas import PartModel


def propagate_feature_links(part: PartModel, prev: PartModel | None):
    if prev is None:
        return part, []
    old = {f.id: f for f in prev.features}
    new = {f.id: f for f in part.features}
    notes: list[str] = []
    for f in part.features:
        pid = getattr(f, "parent_id", None)
        if not pid or pid not in old or pid not in new:
            continue
        po, pn = old[pid], new[pid]
        if getattr(f, "link_position", False):
            dx = (pn.x or 0.0) - (po.x or 0.0)
            dy = (pn.y or 0.0) - (po.y or 0.0)
            if abs(dx) > 1e-9 or abs(dy) > 1e-9:
                f.x = round((f.x or 0.0) + dx, 3)
                f.y = round((f.y or 0.0) + dy, 3)
                notes.append(f"{f.name} 跟随父特征 {pid} 位移 ({dx:+g},{dy:+g})")
        if getattr(f, "link_diameter", False) and f.diameter is not None and po.diameter and pn.diameter:
            if abs(pn.diameter - po.diameter) > 1e-9:
                f.diameter = round(pn.diameter, 3)
                notes.append(f"{f.name} 直径跟随父孔 Ø{pn.diameter:g}")
    return part, notes
