"""统一的 CAM Leads & Linking 管道（刀路连接、避让高度与空移统计）。

设计目标：
- 把原本散落在各 op_type 分支里的「零长度段清理 / 安全抬刀降到最小避让高度 / 空移占比统计」
  收口到统一管道中，为后续二次开粗（IPW 残料追踪）与多轴安全连接铺路。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from app.models.schemas import ToolpathSegment


@dataclass
class LinkingStats:
    total_segments: int
    removed_zero_length: int
    lowered_retracts: int
    rapid_distance_mm: float
    cut_distance_mm: float

    @property
    def rapid_ratio(self) -> float:
        total = self.rapid_distance_mm + self.cut_distance_mm
        return round(self.rapid_distance_mm / total, 4) if total > 1e-9 else 0.0


def _seg_length(seg: ToolpathSegment) -> float:
    return math.sqrt((seg.x2 - seg.x1) ** 2 + (seg.y2 - seg.y1) ** 2 + (seg.z2 - seg.z1) ** 2)


def run_linking_pipeline(
    segs: list[ToolpathSegment],
    safe_z: float,
    clear_z: float,
    eps: float = 1e-4,
) -> tuple[list[ToolpathSegment], LinkingStats]:
    """执行统一刀路连接与清理管道。

    1. 剔除起终点重合的零长度冗余段（保留圆弧整圆，因为圆弧起终点可能相同）；
    2. 同一工序内且水平跨度不大时的安全高度抬刀，自动降到 clear_z（不低于 2.0mm）；
    3. 统计快移/切削总行程与空移占比。
    """
    cleaned: list[ToolpathSegment] = []
    removed = 0
    for s in segs:
        if s.kind not in ("arc_cw", "arc_ccw", "helix") and _seg_length(s) < eps:
            removed += 1
            continue
        cleaned.append(s)

    target_clear = max(2.0, min(clear_z, safe_z))
    lowered = 0

    def _at_safe(z: float) -> bool:
        return abs(z - safe_z) < 0.01

    def _is_vertical(s: ToolpathSegment) -> bool:
        return abs(s.x1 - s.x2) < 0.01 and abs(s.y1 - s.y2) < 0.01

    n = len(cleaned)
    i = 0
    while i < n - 1:
        cur = cleaned[i]
        nxt = cleaned[i + 1]
        if cur.op_id != nxt.op_id or cur.kind != "rapid" or nxt.kind != "rapid":
            i += 1
            continue
        # 纯垂直抬刀至 safe_z 后紧接水平快移(safe_z)：同步降 cur.z2、nxt.z1、nxt.z2（以及若紧随垂直下刀则同步降 nxt2.z1），杜绝三轴斜拉
        if (
            _is_vertical(cur)
            and _at_safe(cur.z2)
            and cur.z2 > target_clear + 0.05
            and _at_safe(nxt.z1)
            and _at_safe(nxt.z2)
            and abs(nxt.x1 - cur.x2) < 0.01
            and abs(nxt.y1 - cur.y2) < 0.01
        ):
            cur.z2 = target_clear
            nxt.z1 = target_clear
            nxt.z2 = target_clear
            if (
                i + 2 < n
                and cleaned[i + 2].op_id == cur.op_id
                and _is_vertical(cleaned[i + 2])
                and _at_safe(cleaned[i + 2].z1)
                and abs(cleaned[i + 2].x1 - nxt.x2) < 0.01
                and abs(cleaned[i + 2].y1 - nxt.y2) < 0.01
            ):
                cleaned[i + 2].z1 = target_clear
                i += 2
            else:
                i += 1
            lowered += 1
            continue
        i += 1

    rapid_dist = 0.0
    cut_dist = 0.0
    for s in cleaned:
        d = _seg_length(s)
        if s.kind == "rapid":
            rapid_dist += d
        else:
            cut_dist += d

    return cleaned, LinkingStats(
        total_segments=len(cleaned),
        removed_zero_length=removed,
        lowered_retracts=lowered,
        rapid_distance_mm=round(rapid_dist, 3),
        cut_distance_mm=round(cut_dist, 3),
    )
