from __future__ import annotations

import io
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

try:
    import cv2

    HAS_CV2 = True
except Exception:
    cv2 = None  # type: ignore[assignment]
    HAS_CV2 = False

# 单线 CNC 矢量工程字体（归一化坐标系 x:[0..1], y:[0..1]，原点在左下角）
# 适合 V 型尖刀与小径球头刀在 A3 钢 / 铝合金上刻编号、铭牌与标号，绝不走重复回程刀
_SINGLE_LINE_FONT: dict[str, list[list[tuple[float, float]]]] = {
    "0": [[(0.15, 0.0), (0.85, 0.0), (0.85, 1.0), (0.15, 1.0), (0.15, 0.0)], [(0.2, 0.15), (0.8, 0.85)]],
    "1": [[(0.25, 0.78), (0.52, 1.0), (0.52, 0.0)], [(0.22, 0.0), (0.82, 0.0)]],
    "2": [[(0.12, 0.78), (0.28, 1.0), (0.72, 1.0), (0.88, 0.78), (0.88, 0.58), (0.12, 0.0), (0.9, 0.0)]],
    "3": [[(0.15, 0.85), (0.35, 1.0), (0.75, 1.0), (0.88, 0.8), (0.75, 0.52), (0.4, 0.52)], [(0.75, 0.52), (0.9, 0.25), (0.75, 0.0), (0.28, 0.0), (0.12, 0.18)]],
    "4": [[(0.7, 0.0), (0.7, 1.0), (0.1, 0.34), (0.92, 0.34)]],
    "5": [[(0.85, 1.0), (0.18, 1.0), (0.15, 0.56), (0.72, 0.56), (0.88, 0.35), (0.88, 0.16), (0.7, 0.0), (0.22, 0.0), (0.12, 0.14)]],
    "6": [[(0.82, 0.88), (0.65, 1.0), (0.3, 1.0), (0.14, 0.75), (0.14, 0.15), (0.3, 0.0), (0.74, 0.0), (0.88, 0.18), (0.88, 0.42), (0.72, 0.56), (0.14, 0.56)]],
    "7": [[(0.12, 1.0), (0.88, 1.0), (0.38, 0.0)]],
    "8": [[(0.3, 0.52), (0.16, 0.7), (0.16, 0.88), (0.32, 1.0), (0.68, 1.0), (0.84, 0.88), (0.84, 0.7), (0.7, 0.52), (0.3, 0.52), (0.12, 0.34), (0.12, 0.14), (0.3, 0.0), (0.7, 0.0), (0.88, 0.14), (0.88, 0.34), (0.7, 0.52)]],
    "9": [[(0.86, 0.48), (0.26, 0.48), (0.12, 0.62), (0.12, 0.84), (0.28, 1.0), (0.72, 1.0), (0.86, 0.84), (0.86, 0.2), (0.68, 0.0), (0.25, 0.0)]],
    "A": [[(0.08, 0.0), (0.5, 1.0), (0.92, 0.0)], [(0.24, 0.34), (0.76, 0.34)]],
    "B": [[(0.15, 0.0), (0.15, 1.0), (0.68, 1.0), (0.85, 0.86), (0.85, 0.66), (0.68, 0.52), (0.15, 0.52)], [(0.68, 0.52), (0.88, 0.38), (0.88, 0.14), (0.68, 0.0), (0.15, 0.0)]],
    "C": [[(0.88, 0.82), (0.7, 1.0), (0.32, 1.0), (0.12, 0.78), (0.12, 0.22), (0.32, 0.0), (0.7, 0.0), (0.88, 0.18)]],
    "D": [[(0.15, 0.0), (0.15, 1.0), (0.62, 1.0), (0.88, 0.75), (0.88, 0.25), (0.62, 0.0), (0.15, 0.0)]],
    "E": [[(0.85, 1.0), (0.15, 1.0), (0.15, 0.0), (0.85, 0.0)], [(0.15, 0.52), (0.72, 0.52)]],
    "F": [[(0.85, 1.0), (0.15, 1.0), (0.15, 0.0)], [(0.15, 0.52), (0.72, 0.52)]],
    "G": [[(0.88, 0.82), (0.7, 1.0), (0.3, 1.0), (0.12, 0.78), (0.12, 0.22), (0.3, 0.0), (0.76, 0.0), (0.88, 0.18), (0.88, 0.48), (0.55, 0.48)]],
    "H": [[(0.15, 0.0), (0.15, 1.0)], [(0.85, 0.0), (0.85, 1.0)], [(0.15, 0.52), (0.85, 0.52)]],
    "I": [[(0.28, 1.0), (0.72, 1.0)], [(0.5, 1.0), (0.5, 0.0)], [(0.28, 0.0), (0.72, 0.0)]],
    "J": [[(0.25, 1.0), (0.82, 1.0)], [(0.68, 1.0), (0.68, 0.2), (0.5, 0.0), (0.25, 0.0), (0.12, 0.18)]],
    "K": [[(0.15, 0.0), (0.15, 1.0)], [(0.85, 1.0), (0.15, 0.45), (0.88, 0.0)]],
    "L": [[(0.18, 1.0), (0.18, 0.0), (0.88, 0.0)]],
    "M": [[(0.1, 0.0), (0.1, 1.0), (0.5, 0.42), (0.9, 1.0), (0.9, 0.0)]],
    "N": [[(0.15, 0.0), (0.15, 1.0), (0.85, 0.0), (0.85, 1.0)]],
    "O": [[(0.3, 0.0), (0.7, 0.0), (0.88, 0.22), (0.88, 0.78), (0.7, 1.0), (0.3, 1.0), (0.12, 0.78), (0.12, 0.22), (0.3, 0.0)]],
    "P": [[(0.15, 0.0), (0.15, 1.0), (0.68, 1.0), (0.86, 0.84), (0.86, 0.62), (0.68, 0.48), (0.15, 0.48)]],
    "Q": [[(0.3, 0.0), (0.7, 0.0), (0.88, 0.22), (0.88, 0.78), (0.7, 1.0), (0.3, 1.0), (0.12, 0.78), (0.12, 0.22), (0.3, 0.0)], [(0.58, 0.24), (0.92, -0.06)]],
    "R": [[(0.15, 0.0), (0.15, 1.0), (0.68, 1.0), (0.86, 0.84), (0.86, 0.62), (0.68, 0.48), (0.15, 0.48)], [(0.55, 0.48), (0.88, 0.0)]],
    "S": [[(0.85, 0.86), (0.7, 1.0), (0.3, 1.0), (0.14, 0.84), (0.14, 0.66), (0.3, 0.54), (0.72, 0.46), (0.88, 0.32), (0.88, 0.14), (0.7, 0.0), (0.28, 0.0), (0.12, 0.16)]],
    "T": [[(0.08, 1.0), (0.92, 1.0)], [(0.5, 1.0), (0.5, 0.0)]],
    "U": [[(0.15, 1.0), (0.15, 0.22), (0.32, 0.0), (0.68, 0.0), (0.85, 0.22), (0.85, 1.0)]],
    "V": [[(0.1, 1.0), (0.5, 0.0), (0.9, 1.0)]],
    "W": [[(0.06, 1.0), (0.26, 0.0), (0.5, 0.55), (0.74, 0.0), (0.94, 1.0)]],
    "X": [[(0.12, 1.0), (0.88, 0.0)], [(0.88, 1.0), (0.12, 0.0)]],
    "Y": [[(0.12, 1.0), (0.5, 0.48), (0.88, 1.0)], [(0.5, 0.48), (0.5, 0.0)]],
    "Z": [[(0.12, 1.0), (0.88, 1.0), (0.12, 0.0), (0.88, 0.0)]],
    "-": [[(0.2, 0.5), (0.8, 0.5)]],
    "_": [[(0.1, 0.0), (0.9, 0.0)]],
    ".": [[(0.45, 0.0), (0.55, 0.0), (0.55, 0.1), (0.45, 0.1), (0.45, 0.0)]],
    "/": [[(0.2, 0.0), (0.8, 1.0)]],
    "#": [[(0.32, 0.0), (0.42, 1.0)], [(0.62, 0.0), (0.72, 1.0)], [(0.12, 0.68), (0.88, 0.68)], [(0.08, 0.34), (0.84, 0.34)]],
    "+": [[(0.5, 0.2), (0.5, 0.8)], [(0.2, 0.5), (0.8, 0.5)]],
    "Ø": [[(0.3, 0.05), (0.7, 0.05), (0.86, 0.26), (0.86, 0.74), (0.7, 0.95), (0.3, 0.95), (0.14, 0.74), (0.14, 0.26), (0.3, 0.05)], [(0.14, 0.0), (0.86, 1.0)]],
}


def _find_system_cjk_font() -> str | None:
    """查找 macOS / Windows 系统自带的清秀细体中文字体，用于把中文文字提取为清晰单线雕刻刀路。"""
    candidates = [
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/Supplemental/Songti.ttc",
        "C:/Windows/Fonts/msyhl.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simsun.ttc",
        "C:/Windows/Fonts/simhei.ttf",
    ]
    import os

    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def _zhang_suen_thinning(binary_bool: np.ndarray) -> np.ndarray:
    """
    向量化 Zhang-Suen 细化算法：将二值字形精确收敛为 1 像素宽单线中心骨架。
    相比双线外轮廓，复杂汉字（如「鲨」「锻」「铣」）每画只走一条中心线，清晰疏朗不拥挤。
    """
    img = binary_bool.astype(np.uint8).copy()
    # 留 1px 安全边框
    img[0, :] = 0
    img[-1, :] = 0
    img[:, 0] = 0
    img[:, -1] = 0

    for _ in range(40):
        changed = False
        for step in (0, 1):
            p2 = img[:-2, 1:-1]
            p3 = img[:-2, 2:]
            p4 = img[1:-1, 2:]
            p5 = img[2:, 2:]
            p6 = img[2:, 1:-1]
            p7 = img[2:, :-2]
            p8 = img[1:-1, :-2]
            p9 = img[:-2, :-2]
            c = img[1:-1, 1:-1]

            neighbors = p2 + p3 + p4 + p5 + p6 + p7 + p8 + p9
            transitions = (
                ((p2 == 0) & (p3 == 1)).astype(np.uint8)
                + ((p3 == 0) & (p4 == 1)).astype(np.uint8)
                + ((p4 == 0) & (p5 == 1)).astype(np.uint8)
                + ((p5 == 0) & (p6 == 1)).astype(np.uint8)
                + ((p6 == 0) & (p7 == 1)).astype(np.uint8)
                + ((p7 == 0) & (p8 == 1)).astype(np.uint8)
                + ((p8 == 0) & (p9 == 1)).astype(np.uint8)
                + ((p9 == 0) & (p2 == 1)).astype(np.uint8)
            )
            if step == 0:
                cond = (
                    (c == 1)
                    & (neighbors >= 2)
                    & (neighbors <= 6)
                    & (transitions == 1)
                    & ((p2 * p4 * p6) == 0)
                    & ((p4 * p6 * p8) == 0)
                )
            else:
                cond = (
                    (c == 1)
                    & (neighbors >= 2)
                    & (neighbors <= 6)
                    & (transitions == 1)
                    & ((p2 * p4 * p8) == 0)
                    & ((p2 * p6 * p8) == 0)
                )
            if np.any(cond):
                img[1:-1, 1:-1][cond] = 0
                changed = True
        if not changed:
            break
    return img


def _rdp_simplify_2d(pts: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    """二维折线 Douglas-Peucker 平滑抽稀。"""
    if len(pts) <= 2:
        return pts
    ax, ay = pts[0]
    bx, by = pts[-1]
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    max_d = -1.0
    max_i = 0
    for i in range(1, len(pts) - 1):
        px, py = pts[i]
        if denom < 1e-9:
            d = math.hypot(px - ax, py - ay)
        else:
            t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / denom))
            d = math.hypot(px - (ax + t * dx), py - (ay + t * dy))
        if d > max_d:
            max_d = d
            max_i = i
    if max_d > eps:
        left = _rdp_simplify_2d(pts[: max_i + 1], eps)
        right = _rdp_simplify_2d(pts[max_i:], eps)
        return left[:-1] + right
    return [pts[0], pts[-1]]


def _trace_skeleton_polylines(skel: np.ndarray, min_len_px: int = 3) -> list[list[tuple[float, float]]]:
    """从 1px 单线骨架图中追踪出干净的连续笔画折线（先端点/分叉点，再闭合环）。"""
    ys, xs = np.nonzero(skel)
    if len(xs) == 0:
        return []
    nodes: set[tuple[int, int]] = set(zip(xs.tolist(), ys.tolist()))
    adj: dict[tuple[int, int], list[tuple[int, int]]] = {}
    offsets = [(-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)]
    for x, y in nodes:
        nbs = []
        for ox, oy in offsets:
            nb = (x + ox, y + oy)
            if nb in nodes:
                nbs.append(nb)
        adj[(x, y)] = nbs

    visited_edges: set[tuple[tuple[int, int], tuple[int, int]]] = set()

    def edge_key(a: tuple[int, int], b: tuple[int, int]) -> tuple[tuple[int, int], tuple[int, int]]:
        return (a, b) if a <= b else (b, a)

    polylines: list[list[tuple[float, float]]] = []

    # 1. 从所有非 2 度节点（端点 deg=1 或 交叉点 deg>=3）出发追踪每一段笔画
    specials = [p for p, nbs in adj.items() if len(nbs) != 2]
    for start in specials:
        for nxt in adj[start]:
            ek = edge_key(start, nxt)
            if ek in visited_edges:
                continue
            visited_edges.add(ek)
            path = [start, nxt]
            cur = nxt
            prev = start
            while len(adj[cur]) == 2:
                n0, n1 = adj[cur]
                cand = n1 if n0 == prev else n0
                ek2 = edge_key(cur, cand)
                if ek2 in visited_edges:
                    break
                visited_edges.add(ek2)
                path.append(cand)
                prev, cur = cur, cand
            if len(path) >= min_len_px:
                polylines.append([(float(px), float(py)) for px, py in path])

    # 2. 追踪剩余的纯闭合环（如“口”“日”“田”外框）
    for p, nbs in adj.items():
        for nxt in nbs:
            ek = edge_key(p, nxt)
            if ek in visited_edges:
                continue
            visited_edges.add(ek)
            path = [p, nxt]
            cur = nxt
            prev = p
            while True:
                found = None
                for cand in adj[cur]:
                    if cand == prev and len(adj[cur]) > 1:
                        continue
                    ek2 = edge_key(cur, cand)
                    if ek2 not in visited_edges:
                        found = cand
                        visited_edges.add(ek2)
                        break
                if found is None:
                    break
                path.append(found)
                prev, cur = cur, found
            if len(path) >= min_len_px:
                polylines.append([(float(px), float(py)) for px, py in path])

    return polylines


def _sort_strokes_nearest(strokes: list[list[list[float]]]) -> list[list[list[float]]]:
    """贪心最近邻路径排序（自动翻转首尾更近的曲线），大幅减少雕刻抬刀空走。"""
    if len(strokes) <= 1:
        return strokes
    remaining = list(strokes)
    ordered: list[list[list[float]]] = []
    cur_x, cur_y = 0.0, 0.0
    while remaining:
        best_i = 0
        best_d = 1e18
        best_rev = False
        for i, s in enumerate(remaining):
            d_start = (s[0][0] - cur_x) ** 2 + (s[0][1] - cur_y) ** 2
            d_end = (s[-1][0] - cur_x) ** 2 + (s[-1][1] - cur_y) ** 2
            if d_start < best_d:
                best_d = d_start
                best_i = i
                best_rev = False
            if d_end < best_d:
                best_d = d_end
                best_i = i
                best_rev = True
        chosen = remaining.pop(best_i)
        if best_rev:
            chosen = list(reversed(chosen))
        ordered.append(chosen)
        cur_x, cur_y = chosen[-1][0], chosen[-1][1]
    return ordered


def _chaikin_smooth_closed(pts: list[list[float]], iterations: int = 1) -> list[list[float]]:
    """一次 Chaikin 割角平滑：消除矢量轮廓的像素锯齿，不改变闭合拓扑。"""
    out = [list(p) for p in pts]
    for _ in range(max(0, iterations)):
        if len(out) < 3:
            break
        nxt: list[list[float]] = []
        for i in range(len(out)):
            a = out[i]
            b = out[(i + 1) % len(out)]
            nxt.append([round(a[0] * 0.75 + b[0] * 0.25, 3), round(a[1] * 0.75 + b[1] * 0.25, 3), a[2]])
            nxt.append([round(a[0] * 0.25 + b[0] * 0.75, 3), round(a[1] * 0.25 + b[1] * 0.75, 3), a[2]])
        out = nxt
    return out


def _contours_to_world_strokes(
    binary_u8: np.ndarray,
    w_mm: float,
    h_mm: float,
    z_cut: float,
    eps_mm: float = 0.14,
    max_strokes: int = 280,
    min_perimeter_px: float = 8.0,
) -> list[list[list[float]]]:
    """使用 OpenCV findContours + Douglas-Peucker (approxPolyDP) 提取真实平滑矢量曲线（彻底告别假横线）。"""
    assert HAS_CV2 and cv2 is not None
    rows, cols = binary_u8.shape
    contours, _ = cv2.findContours(binary_u8, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return []

    px_per_mm = max(cols / max(w_mm, 1.0), rows / max(h_mm, 1.0))
    eps_px = max(0.75, eps_mm * px_per_mm)

    # 按轮廓弧长从长到短优先保留主体细节，滤除孤立噪点
    scored = []
    for cnt in contours:
        peri = float(cv2.arcLength(cnt, True))
        if peri < min_perimeter_px or len(cnt) < 4:
            continue
        scored.append((peri, cnt))
    scored.sort(key=lambda item: item[0], reverse=True)

    strokes: list[list[list[float]]] = []
    z_r = round(z_cut, 3)
    for _, cnt in scored[:max_strokes]:
        approx = cv2.approxPolyDP(cnt, eps_px, True)
        if len(approx) < 2:
            continue
        pts: list[list[float]] = []
        for p in approx:
            cx, cy = float(p[0][0]), float(p[0][1])
            wx = round((cx / max(1, cols - 1) - 0.5) * w_mm, 3)
            wy = round((0.5 - cy / max(1, rows - 1)) * h_mm, 3)
            pts.append([wx, wy, z_r])
        # 闭合真实轮廓曲线
        if len(pts) >= 3 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) > 0.05:
            pts.append(list(pts[0]))
        if len(pts) >= 5:
            pts = _chaikin_smooth_closed(pts[:-1], 1) + [list(pts[0])]
        if len(pts) >= 2:
            strokes.append(pts)

    return _sort_strokes_nearest(strokes)


def _simplify_3d_row(pts: list[list[float]], z_tol: float = 0.025) -> list[list[float]]:
    """对 3D 浮雕扫描行做 Z 高度变化压缩：平坦背景合并为长直线，细节起伏完整保留。"""
    if len(pts) <= 3:
        return pts
    out = [pts[0]]
    for i in range(1, len(pts) - 1):
        p_prev = out[-1]
        p_cur = pts[i]
        p_next = pts[i + 1]
        dx_total = p_next[0] - p_prev[0]
        if abs(dx_total) < 1e-6:
            out.append(p_cur)
            continue
        t = (p_cur[0] - p_prev[0]) / dx_total
        z_interp = p_prev[2] + t * (p_next[2] - p_prev[2])
        if abs(p_cur[2] - z_interp) > z_tol:
            out.append(p_cur)
    out.append(pts[-1])
    return out


def generate_text_engrave_strokes(
    text: str,
    font_size_mm: float,
    depth_mm: float,
) -> tuple[list[list[list[float]]], float, float]:
    """
    将中英文文字转换为以文字中心为 (0, 0) 的 3D 雕刻笔画路径 [[[x,y,z], ...], ...]。
    - 纯英文/数字/编号：走单线 CNC 工程矢量字体（极快、单笔无重刀、适合 A3 钢打标）
    - 含中文汉字：高分辨率字形渲染 + OpenCV 矢量轮廓提取，刻出真实书法字形外框！
    """
    clean = (text or "NC-01").strip()
    h = max(3.0, float(font_size_mm))
    z_cut = -max(0.08, abs(float(depth_mm)))

    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in clean)
    if has_cjk:
        return _rasterize_cjk_text_to_strokes(clean, h, z_cut)

    upper = clean.upper()
    char_w = h * 0.68
    gap = h * 0.22
    total_w = max(char_w, len(upper) * char_w + max(0, len(upper) - 1) * gap)
    start_x = -total_w / 2.0
    start_y = -h / 2.0

    strokes: list[list[list[float]]] = []
    cur_x = start_x
    for ch in upper:
        if ch == " ":
            cur_x += char_w * 0.7 + gap
            continue
        glyph = _SINGLE_LINE_FONT.get(ch)
        if glyph:
            for poly in glyph:
                pts = [[round(cur_x + px * char_w, 3), round(start_y + py * h, 3), round(z_cut, 3)] for px, py in poly]
                if len(pts) >= 2:
                    strokes.append(pts)
        cur_x += char_w + gap

    return strokes, round(total_w, 2), round(h, 2)


def _rasterize_cjk_text_to_strokes(
    text: str,
    font_size_mm: float,
    z_cut: float,
) -> tuple[list[list[list[float]]], float, float]:
    """
    将中英文混排文字逐字独立排版，并把汉字精确提取为「单线中心骨架」矢量笔画：
    - 相比双线外轮廓，复杂汉字（如「鲨」「锻」）每画仅走 1 条中心线，清晰疏朗绝不糊成一团；
    - 逐字留出 0.26×字高 的舒适字间距，视觉清晰美观。
    """
    px_font = 120
    font_path = _find_system_cjk_font()
    try:
        font = ImageFont.truetype(font_path, px_font) if font_path else ImageFont.load_default()
    except Exception:
        font = ImageFont.load_default()

    h = max(4.0, float(font_size_mm))
    gap_mm = h * 0.26
    z_r = round(z_cut, 3)

    # 先逐字生成局部归一化笔画 (x:[0..char_w], y:[0..h])，再整体居中
    glyph_items: list[tuple[float, list[list[tuple[float, float]]]]] = []
    for ch in text:
        if ch == " ":
            glyph_items.append((h * 0.45, []))
            continue
        upper_ch = ch.upper()
        if not ("\u4e00" <= ch <= "\u9fff") and upper_ch in _SINGLE_LINE_FONT:
            cw = h * 0.68
            polys = [[(px * cw, py * h) for px, py in poly] for poly in _SINGLE_LINE_FONT[upper_ch]]
            glyph_items.append((cw, polys))
            continue

        # 单个汉字独立高分辨率渲染 + Zhang-Suen 单线骨架细化
        canvas_sz = int(px_font * 1.45)
        img = Image.new("L", (canvas_sz, canvas_sz), 255)
        draw = ImageDraw.Draw(img)
        bbox = draw.textbbox((0, 0), ch, font=font)
        gw = max(1, bbox[2] - bbox[0])
        gh = max(1, bbox[3] - bbox[1])
        ox = (canvas_sz - gw) // 2 - bbox[0]
        oy = (canvas_sz - gh) // 2 - bbox[1]
        draw.text((ox, oy), ch, fill=0, font=font)

        arr = np.array(img, dtype=np.uint8)
        binary = arr < 145
        ys, xs = np.nonzero(binary)
        if len(xs) == 0:
            glyph_items.append((h * 0.85, []))
            continue

        x0, x1 = int(xs.min()), int(xs.max())
        y0, y1 = int(ys.min()), int(ys.max())
        pad = 3
        crop = binary[
            max(0, y0 - pad) : min(canvas_sz, y1 + pad + 1),
            max(0, x0 - pad) : min(canvas_sz, x1 + pad + 1),
        ]
        skel = _zhang_suen_thinning(crop)
        raw_polys = _trace_skeleton_polylines(skel, min_len_px=3)

        ch_h_px = max(1.0, float(y1 - y0))
        ch_w_px = max(1.0, float(x1 - x0))
        # 按标准汉字比例映射到毫米：高度固定 h，宽度按真实宽高比并保证不窄于 0.85*h
        char_w_mm = max(h * 0.82, min(h * 1.15, h * (ch_w_px / max(ch_h_px, px_font * 0.72))))
        scale_y = h / max(ch_h_px, px_font * 0.72)
        scale_x = char_w_mm / max(ch_w_px, px_font * 0.72)
        scale = min(scale_x, scale_y)

        crop_y0 = max(0, y0 - pad)
        crop_x0 = max(0, x0 - pad)
        real_w = ch_w_px * scale
        real_h = ch_h_px * scale
        off_x = (char_w_mm - real_w) * 0.5
        off_y = (h - real_h) * 0.5

        eps_px = max(1.15, 0.018 * px_font)
        char_polys: list[list[tuple[float, float]]] = []
        for poly in raw_polys:
            simp = _rdp_simplify_2d(poly, eps_px)
            if len(simp) < 2:
                continue
            pts_mm: list[tuple[float, float]] = []
            for px_c, py_c in simp:
                mx = off_x + (px_c + crop_x0 - x0) * scale
                my = off_y + (y1 - (py_c + crop_y0)) * scale
                pts_mm.append((mx, my))
            # 过滤极短毛刺线段（< 0.35mm）
            seg_len = sum(
                math.hypot(pts_mm[i + 1][0] - pts_mm[i][0], pts_mm[i + 1][1] - pts_mm[i][1])
                for i in range(len(pts_mm) - 1)
            )
            if seg_len >= max(0.35, h * 0.045):
                char_polys.append(pts_mm)

        glyph_items.append((char_w_mm, char_polys))

    total_w = sum(w for w, _ in glyph_items) + gap_mm * max(0, len(glyph_items) - 1)
    total_w = max(h, total_w)
    cur_x = -total_w / 2.0
    base_y = -h / 2.0

    all_strokes: list[list[list[float]]] = []
    for cw, polys in glyph_items:
        for poly in polys:
            all_strokes.append([[round(cur_x + px, 3), round(base_y + py, 3), z_r] for px, py in poly])
        cur_x += cw + gap_mm

    ordered = _sort_strokes_nearest(all_strokes)
    return ordered, round(total_w, 2), round(h, 2)


def process_image_to_engrave_strokes(
    image_bytes: bytes,
    target_width_mm: float,
    target_height_mm: float,
    max_depth_mm: float,
    mode: str = "line_trace",
) -> tuple[list[list[list[float]]], float, float, dict]:
    """
    专业级图片转 CNC 雕刻刀路引擎（基于 OpenCV 矢量轮廓追踪 + 双边滤波浮雕）：
    - mode == "line_trace"：真实矢量曲线雕刻（CLAHE 对比度增强 + 双边去噪 + Otsu/自适应 Canny +
      cv2.findContours 轮廓追踪 + Douglas-Peucker 曲线平滑 + 最近邻排刀），保留完整内外细节，绝不画假横线！
    - mode == "relief_raster"：高精度 3D 灰度浮雕（双边保边滤波 + CLAHE 立体增强 + 高密扫描 + Z 剖面压缩）。
    """
    pil_img = Image.open(io.BytesIO(image_bytes))
    # 若带透明通道（常见 PNG Logo），合成到纯白底色上防止透明背景变黑块
    if pil_img.mode in ("RGBA", "LA") or (pil_img.mode == "P" and "transparency" in pil_img.info):
        rgba = pil_img.convert("RGBA")
        white_bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        white_bg.paste(rgba, mask=rgba.split()[3])
        img = white_bg.convert("L")
    else:
        img = pil_img.convert("L")

    orig_w, orig_h = img.size
    aspect = orig_w / max(1, orig_h)
    w_mm = max(8.0, float(target_width_mm))
    h_mm = max(8.0, float(target_height_mm))
    if w_mm / h_mm > aspect:
        w_mm = h_mm * aspect
    else:
        h_mm = w_mm / aspect

    depth = max(0.1, abs(float(max_depth_mm)))

    if mode == "relief_raster":
        # 高精度 3D 浮雕：提升采样分辨率并做保边滤波 + Z 剖面压缩
        cols = min(200, max(64, int(w_mm * 3.2)))
        rows = min(132, max(40, int(h_mm * 2.2)))
        small = img.resize((cols, rows), Image.Resampling.LANCZOS)
        gray = np.array(small, dtype=np.uint8)
        if HAS_CV2 and cv2 is not None:
            clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
            gray = clahe.apply(gray)
            gray = cv2.bilateralFilter(gray, 5, 35, 35)
        arr = gray.astype(np.float32) / 255.0

        strokes: list[list[list[float]]] = []
        for r in range(rows):
            y = (0.5 - r / max(1, rows - 1)) * h_mm
            xs = range(cols) if r % 2 == 0 else range(cols - 1, -1, -1)
            row_pts: list[list[float]] = []
            for c in xs:
                x = (c / max(1, cols - 1) - 0.5) * w_mm
                z = -depth * (1.0 - float(arr[r, c]))
                row_pts.append([round(x, 3), round(y, 3), round(z, 3)])
            row_pts = _simplify_3d_row(row_pts, z_tol=max(0.015, depth * 0.025))
            if len(row_pts) >= 2:
                strokes.append(row_pts)

        meta = {
            "mode": "relief_raster",
            "engine": "OpenCV 保边双边滤波 + 3D浮雕" if HAS_CV2 else "Pillow 浮雕",
            "scan_lines": len(strokes),
            "points": sum(len(s) for s in strokes),
        }
        return strokes, round(w_mm, 2), round(h_mm, 2), meta

    # line_trace：基于 OpenCV 的真实矢量曲线追踪（Logo / 线稿 / 照片素描）
    if HAS_CV2 and cv2 is not None:
        max_side = 768
        if orig_w >= orig_h:
            proc_w = min(max_side, max(240, orig_w))
            proc_h = max(64, int(round(proc_w / max(0.1, aspect))))
        else:
            proc_h = min(max_side, max(240, orig_h))
            proc_w = max(64, int(round(proc_h * aspect)))
        resized = img.resize((proc_w, proc_h), Image.Resampling.LANCZOS)
        gray = np.array(resized, dtype=np.uint8)

        # 判断是高对比度 Logo/线稿 还是 连续色调照片
        hist = cv2.calcHist([gray], [0], None, [16], [0, 256]).flatten()
        hist_norm = hist / max(1.0, float(hist.sum()))
        extreme_mass = float(hist_norm[:3].sum() + hist_norm[-3:].sum())
        is_graphic_logo = extreme_mass > 0.62

        if is_graphic_logo:
            # Logo / 线稿 / 图标模式：轻柔去噪 + Otsu 自动二值化（自动识别白底黑图或黑底白图）
            smooth = cv2.GaussianBlur(gray, (3, 3), 0)
            _, bin_inv = cv2.threshold(smooth, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
            # 若黑底白图（反转后白色占 >65%），自动反相
            if float(np.mean(bin_inv > 127)) > 0.65:
                bin_inv = cv2.bitwise_not(bin_inv)
            kernel = np.ones((2, 2), np.uint8)
            clean_mask = cv2.morphologyEx(bin_inv, cv2.MORPH_OPEN, kernel)
            strokes = _contours_to_world_strokes(
                clean_mask,
                w_mm,
                h_mm,
                -depth,
                eps_mm=max(0.06, min(0.18, w_mm * 0.0022)),
                max_strokes=420,
                min_perimeter_px=10.0,
            )
            style_tag = "OpenCV 矢量轮廓追踪 (Logo/线稿)"
        else:
            # 照片 / 复杂渐变图模式：CLAHE 局部对比增强 + 双边滤波 + 自适应 Canny 多细节线稿提取
            clahe = cv2.createCLAHE(clipLimit=2.4, tileGridSize=(8, 8))
            enh = clahe.apply(gray)
            smooth = cv2.bilateralFilter(enh, 7, 50, 50)
            med = float(np.median(smooth))
            lo = int(max(20, 0.66 * med))
            hi = int(min(240, max(lo + 35, 1.33 * med)))
            edges = cv2.Canny(smooth, lo, hi)
            # 轻度闭运算连接断裂线条，同时保留丰富内部五官/纹理细节
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
            edges_closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel)
            strokes = _contours_to_world_strokes(
                edges_closed,
                w_mm,
                h_mm,
                -depth,
                eps_mm=max(0.08, min(0.22, w_mm * 0.0026)),
                max_strokes=480,
                min_perimeter_px=14.0,
            )
            style_tag = "OpenCV Canny 素描矢量追踪 (照片/复杂图)"

        if strokes:
            meta = {
                "mode": "line_trace",
                "engine": style_tag,
                "stroke_count": len(strokes),
                "points": sum(len(s) for s in strokes),
            }
            return strokes, round(w_mm, 2), round(h_mm, 2), meta

    # 兜底：无 OpenCV 时的回退
    cols = min(96, max(32, int(w_mm * 1.8)))
    rows = min(72, max(24, int(h_mm * 1.5)))
    resized = img.resize((cols, rows), Image.Resampling.LANCZOS)
    edges = resized.filter(ImageFilter.FIND_EDGES)
    arr_gray = np.array(resized)
    arr_edge = np.array(edges)
    dark_ratio = float(np.mean(arr_gray < 140))
    mask = ((arr_gray < 145) | (arr_edge > 55)) if (0.02 <= dark_ratio <= 0.65) else (arr_edge > 45)
    strokes = _binary_array_to_scan_strokes(mask, w_mm, h_mm, -depth, row_step=2)
    meta = {"mode": "line_trace", "engine": "Pillow 回退扫描", "stroke_count": len(strokes), "points": sum(len(s) for s in strokes)}
    return strokes, round(w_mm, 2), round(h_mm, 2), meta


def _binary_array_to_scan_strokes(
    mask: np.ndarray,
    w_mm: float,
    h_mm: float,
    z_cut: float,
    row_step: int = 2,
) -> list[list[list[float]]]:
    """无 OpenCV 时的简单扫描回退。"""
    rows, cols = mask.shape
    strokes: list[list[list[float]]] = []
    for r in range(0, rows, max(1, row_step)):
        y = round((0.5 - r / max(1, rows - 1)) * h_mm, 3)
        row = mask[r]
        in_run = False
        c_start = 0
        runs: list[tuple[int, int]] = []
        for c in range(cols):
            if row[c] and not in_run:
                in_run = True
                c_start = c
            elif not row[c] and in_run:
                in_run = False
                runs.append((c_start, c - 1))
        if in_run:
            runs.append((c_start, cols - 1))

        if (r // max(1, row_step)) % 2 == 1:
            runs.reverse()

        for c1, c2 in runs:
            x1 = round((c1 / max(1, cols - 1) - 0.5) * w_mm, 3)
            x2 = round((c2 / max(1, cols - 1) - 0.5) * w_mm, 3)
            if abs(x2 - x1) < 0.15:
                x2 = round(x1 + 0.2, 3)
            if (r // max(1, row_step)) % 2 == 1:
                strokes.append([[x2, y, round(z_cut, 3)], [x1, y, round(z_cut, 3)]])
            else:
                strokes.append([[x1, y, round(z_cut, 3)], [x2, y, round(z_cut, 3)]])
    return strokes


def generate_vcarve_engrave_strokes(
    outer_contour: list[tuple[float, float]],
    angle_deg: float = 60.0,
    max_depth_mm: float = 2.0,
    step_mm: float = 0.25,
    holes: list[list[tuple[float, float]]] | None = None,
) -> list[list[list[float]]]:
    """基于 vcarve 变深中轴核心，把闭合轮廓转为带精确 Z 值的 3D V-Carve 雕刻笔画。"""
    from app.services.vcarve import generate_vcarve_medial_passes

    passes = generate_vcarve_medial_passes(
        outer=outer_contour,
        angle_deg=angle_deg,
        max_depth_mm=max_depth_mm,
        step_mm=step_mm,
        holes=holes,
    )
    return [[[p.x, p.y, p.z] for p in path] for path in passes if len(path) >= 2]
