"""600×200×20 花乱三角回归：整件重做 guard 不补回旧尺寸特征 + 600×200 补齐特征不重叠、不越界。

真实复现（v0.9.115）：90×116×10 旧件的 20 个特征经 _guard_rebuild_against_regression 被整批补进
600×200×20 新底盘（22 个新特征），共 42 特征；顶面拾取板 makeFacePlateGeo 收集 41 个互相重叠的
holes → ShapeGeometry earcut 吐满屏大三角片。
"""
from __future__ import annotations

import math
import unittest

from app.models.schemas import FeatureItem, PartModel
from app.services import ai_service

PROMPT_20 = "特征太少了，我需要特征多一点，至少需要十几个、20个特征吧"
PROMPT_REBUILD = "我需要你建模一个小玩具车底盘的工件，孔和槽都要规整，大小的话200*600*20"


def _old_90x116x10() -> PartModel:
    """90×116×10 旧件：20 个特征（含 82×108「顶面飞面」型腔/旧孔/旧槽，本来就相互重叠）。"""
    feats: list[FeatureItem] = [
        FeatureItem(id="f_op7_1", name="顶面飞面", type="pocket", x=45, y=58, length=82, width=108,
                    depth=1.5, through=False, corner_radius=3),
        FeatureItem(id="f_op9_1", name="中心阶梯腔 外圈", type="pocket", x=45, y=58, length=26, width=26,
                    depth=2.5, through=False, corner_radius=4),
        FeatureItem(id="f_op10_1", name="中心阶梯腔 内腔", type="pocket", x=45, y=58, length=16, width=16,
                    depth=5, through=False, corner_radius=3),
        FeatureItem(id="f_op11_1", name="中心 Ø14 通孔", type="hole", x=45, y=58, diameter=14, depth=10, through=True),
        FeatureItem(id="f_op13_1", name="横向贯槽 #1", type="slot", x=45, y=22, length=90, width=8, depth=5,
                    through=True, corner_radius=4, polygon_points=[[90, 18], [90, 26], [0, 26], [0, 18]]),
        FeatureItem(id="f_op13_2", name="横向贯槽 #2", type="slot", x=45, y=94, length=90, width=8, depth=5,
                    through=True, corner_radius=4, polygon_points=[[90, 90], [90, 98], [0, 98], [0, 90]]),
    ]
    for i, (cx, cy) in enumerate(((12, 12), (12, 104), (78, 12), (78, 104)), start=1):
        feats.append(FeatureItem(id=f"f_op8_{i}", name=f"四角 M8 螺纹通孔 #{i}", type="hole",
                                 x=cx, y=cy, diameter=6.8, depth=10, through=True, thread_spec="M8"))
    for i, (cx, cy) in enumerate(((64.05, 69), (45, 80), (25.95, 69), (25.95, 47), (45, 36), (64.05, 47)), start=1):
        feats.append(FeatureItem(id=f"f_op12_{i}", name=f"M5 环阵螺纹盲孔 #{i}", type="hole",
                                 x=cx, y=cy, diameter=4.2, depth=8, through=False, thread_spec="M5"))
    # 4 条圆弧槽占位（真实数据是 ~150 点 polygon；这里用等价 bbox 的简单 polygon 即可）
    for i, (cx, cy) in enumerate(((62.95, 75.94), (27.05, 75.94), (27.05, 40.05), (62.95, 40.05)), start=1):
        feats.append(FeatureItem(id=f"f_op{13 + i}_aslot_1", name=f"圆弧槽 {chr(64 + i)}", type="slot",
                                 x=cx, y=cy, length=21.73, width=5, depth=3, through=False, corner_radius=2.5,
                                 polygon_points=[[cx - 10.8, cy - 10.8], [cx + 10.8, cy - 10.8],
                                                 [cx + 10.8, cy + 10.8], [cx - 10.8, cy + 10.8]]))
    assert len(feats) == 20, len(feats)
    return PartModel(id="p_old90", name="旧 90×116 件", length_x=90, width_y=116, thickness_z=10,
                     has_body=True, has_stock=False, stock_x=90, stock_y=116, stock_z=10,
                     stock_top_allowance=0.0, edge_fillet=2.0, features=feats)


def _new_600x200x20() -> PartModel:
    """600×200×20 新底盘：22 个规整特征（f_top + 4×M6 + 4×Ø28 + Ø50 + 2 轴槽 + ...）。"""
    feats: list[FeatureItem] = [
        FeatureItem(id="f_top", name="顶面飞面", type="top_face", x=300, y=100, length=600, width=200, depth=1.5),
    ]
    for i, (cx, cy) in enumerate(((25, 25), (575, 25), (25, 175), (575, 175)), start=1):
        feats.append(FeatureItem(id=f"f_m6_{i}", name=f"角部 M6 螺纹通孔 #{i}", type="hole",
                                 x=cx, y=cy, diameter=5, depth=20, through=True, thread_spec="M6"))
    for i, cx in enumerate((120, 220, 380, 480), start=1):
        feats.append(FeatureItem(id=f"f_d28_{i}", name=f"中线 Ø28 通孔 #{i}", type="hole",
                                 x=cx, y=100, diameter=28, depth=20, through=True))
    feats.append(FeatureItem(id="f_center", name="中心 Ø50 通孔", type="hole", x=300, y=100,
                             diameter=50, depth=20, through=True))
    for i, cy in enumerate((45, 155), start=1):
        feats.append(FeatureItem(id=f"f_slot_{i}", name=f"X向贯通轴槽 #{i}", type="slot",
                                 x=300, y=cy, length=600, width=10, depth=6, through=False, corner_radius=3.5,
                                 span_axis="x", polygon_points=[[600, cy - 5], [600, cy + 5], [0, cy + 5], [0, cy - 5]]))
    for i, (cx, cy) in enumerate(((100, 25), (500, 25), (100, 175), (500, 175)), start=1):
        feats.append(FeatureItem(id=f"f_m5_{i}", name=f"前边 M5 螺纹盲孔 #{i}", type="hole",
                                 x=cx, y=cy, diameter=4.2, depth=12, through=False, thread_spec="M5"))
    for i, cy in enumerate((25, 175), start=1):
        feats.append(FeatureItem(id=f"f_pin_{i}", name=f"定位销孔 Ø6 #{i}", type="hole",
                                 x=300, y=cy, diameter=6, depth=20, through=True))
    for i, (cx, cy) in enumerate(((200, 65), (400, 65), (200, 135), (400, 135)), start=1):
        feats.append(FeatureItem(id=f"f_d18_{i}", name=f"减重通孔 Ø18 #{i}", type="hole",
                                 x=cx, y=cy, diameter=18, depth=20, through=True))
    assert len(feats) == 22, len(feats)
    return PartModel(id="p_new600", name="玩具车底盘", length_x=600, width_y=200, thickness_z=20,
                     has_body=True, has_stock=False, stock_x=600, stock_y=200, stock_z=20,
                     stock_top_allowance=0.0, edge_fillet=3.0, features=feats)


def _bbox(f: FeatureItem) -> tuple[float, float, float, float]:
    if f.polygon_points and len(f.polygon_points) >= 3:
        xs = [p[0] for p in f.polygon_points]
        ys = [p[1] for p in f.polygon_points]
        return (min(xs), min(ys), max(xs), max(ys))
    if f.type == "hole":
        r = (f.diameter or 0.0) / 2.0
        return (f.x - r, f.y - r, f.x + r, f.y + r)
    w = float(f.length or 0.0) / 2.0
    h = float(f.width or 0.0) / 2.0
    return (f.x - w, f.y - h, f.x + w, f.y + h)


class TestGuardEnvelopeChange(unittest.TestCase):
    def test_redesign_size_change_does_not_readd_20_old_features(self) -> None:
        old = _old_90x116x10()
        new = _new_600x200x20()
        got, notes = ai_service._guard_rebuild_against_regression(old, new, PROMPT_REBUILD)
        ids = [f.id for f in got.features]
        self.assertEqual(len(got.features), 22, "整件重做后不应再把 20 个旧特征补回来")
        self.assertFalse(any(i.startswith("f_op") for i in ids), ids[:5])
        self.assertTrue(any("未沿用 20 个旧特征" in n for n in notes), notes)
        self.assertFalse(any("疑似复原" in n for n in notes), notes)

    def test_same_envelope_modify_still_protects_missing_feature(self) -> None:
        old = _new_600x200x20()
        new = old.model_copy(deep=True)
        new.features = new.features[:-1]  # 模拟 AI 漏了一个 Ø18 孔（同尺寸修改）
        got, notes = ai_service._guard_rebuild_against_regression(old, new, "把中心孔改成 Ø40")
        self.assertEqual(len(got.features), 22)
        self.assertTrue(any("疑似复原" in n for n in notes), notes)

    def test_size_change_with_small_rounding_tolerance_still_counts_as_same(self) -> None:
        old = _new_600x200x20()
        new = old.model_copy(deep=True)
        new.length_x = old.length_x + 0.2  # 浮点噪声，不应触发「整件重做」判断
        new.features = new.features[:-1]
        got, notes = ai_service._guard_rebuild_against_regression(old, new, "把孔改大一点")
        self.assertEqual(len(got.features), 22)
        self.assertTrue(any("疑似复原" in n for n in notes), notes)


class TestEnrich600x200Geometry(unittest.TestCase):
    def _base(self) -> PartModel:
        return PartModel(
            id="p600base", name="600×200 底板", length_x=600, width_y=200, thickness_z=20,
            has_body=True, has_stock=False, stock_x=600, stock_y=200, stock_z=20, stock_top_allowance=0.0,
            edge_fillet=3.0,
            features=[
                FeatureItem(id="f_top", name="顶面飞面", type="top_face", x=300, y=100,
                            length=600, width=200, depth=1.5),
                FeatureItem(id="h1", name="中心孔", type="hole", x=300, y=100, diameter=50, depth=20, through=True),
                FeatureItem(id="s1", name="X槽", type="slot", x=300, y=45, length=600, width=10, depth=6,
                            span_axis="x", polygon_points=[[600, 40], [600, 50], [0, 50], [0, 40]]),
            ],
        )

    def test_enrich_600x200_to_20_features_without_overlap_or_out_of_bounds(self) -> None:
        res = ai_service._offline_text_to_cad(PROMPT_20, self._base())
        part = res.part
        self.assertEqual(len(part.features), 20)
        enabled = [f for f in part.features if f.enabled and f.type in ("hole", "slot", "pocket")]
        self.assertGreaterEqual(len(enabled), 17)
        boxes = [(f, _bbox(f)) for f in enabled]
        for f, (x0, y0, x1, y1) in boxes:
            self.assertGreaterEqual(x0, -1e-6, f"{f.name} 越出左边界")
            self.assertGreaterEqual(y0, -1e-6, f"{f.name} 越出下边界")
            self.assertLessEqual(x1, 600 + 1e-6, f"{f.name} 越出右边界")
            self.assertLessEqual(y1, 200 + 1e-6, f"{f.name} 越出上边界")
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                f1, a = boxes[i]
                f2, b = boxes[j]
                overlap = not (a[2] <= b[0] + 1e-6 or b[2] <= a[0] + 1e-6 or a[3] <= b[1] + 1e-6 or b[3] <= a[1] + 1e-6)
                self.assertFalse(overlap, f"补齐特征重叠：{f1.name} {a} <-> {f2.name} {b}")

    def test_enriched_features_all_stay_inside_with_edge_margin(self) -> None:
        part = ai_service._offline_text_to_cad(PROMPT_20, self._base()).part
        added = [f for f in part.features if f.id.startswith("f_nl_add_")]
        self.assertEqual(len(added), 17)
        for f in added:
            x0, y0, x1, y1 = _bbox(f)
            margin = 4.0 if f.type == "hole" else 3.0
            self.assertGreaterEqual(x0, margin - 1e-6, f.name)
            self.assertGreaterEqual(y0, margin - 1e-6, f.name)
            self.assertLessEqual(x1, 600 - margin + 1e-6, f.name)
            self.assertLessEqual(y1, 200 - margin + 1e-6, f.name)


if __name__ == "__main__":
    unittest.main()
