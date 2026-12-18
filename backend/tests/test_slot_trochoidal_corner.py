import math
import unittest

from fastapi.testclient import TestClient

from app.main import app


def _part(corner_radius: float) -> dict:
    return {
        'id': 'p_slot_rc', 'name': '直槽圆角', 'source': 'image_ai', 'part_shape': 'rectangular',
        'length_x': 100, 'width_y': 80, 'thickness_z': 20, 'has_body': True, 'has_stock': True,
        'stock_shape': 'rectangular', 'stock_x': 104, 'stock_y': 84, 'stock_z': 21.5,
        'stock_top_allowance': 1, 'origin_mode': 'top_center', 'material_id': 'a3_steel',
        'dimensions_verified': True,
        'features': [
            {'id': 'sl', 'name': '长槽 60×12', 'type': 'slot', 'x': 50, 'y': 40, 'length': 60,
             'width': 12, 'depth': 4, 'through': False, 'corner_radius': corner_radius,
             'hole_strategy': 'auto', 'slot_strategy': 'auto', 'enabled': True,
             'wall_finish_allowance': 0.15, 'floor_finish_allowance': 0.1, 'chamfer': 0,
             'anti_witness_mark': True},
        ],
    }


class TestSlotTrochoidalCorner(unittest.TestCase):
    """slot_trochoidal 的精修环要按 corner_radius 走真实圆弧（旧版是纯矩形 → 槽端圆角=刀半径）。"""

    def _slot_plan(self, corner_radius: float):
        client = TestClient(app)
        tools = client.get('/api/presets').json()['default_tools']
        res = client.post('/api/plan', json={
            'part': _part(corner_radius), 'machine_id': 'mitsubishi_m70_manual', 'tools': tools,
        }).json()
        op = next(o for o in res['operations'] if o['feature_id'] == 'sl')
        segs = [s for s in res['toolpath_segments'] if s['op_id'] == op['id']]
        return op, segs

    def test_rounded_rect_slot_corner_arcs_use_corner_radius(self) -> None:
        op, segs = self._slot_plan(3.5)
        self.assertEqual(op['op_type'], 'slot_trochoidal')
        arcs = [s for s in segs if s.get('pass_role') == 'corner' and s['kind'] in ('arc_ccw', 'arc_cw')]
        self.assertEqual(len(arcs), 4, '应输出 4 段槽端圆角 G02/G03 弧')
        for a in arcs:
            rad = math.hypot(a.get('i') or 0.0, a.get('j') or 0.0)
            # 刀心圆角半径 = 设计 corner_radius - 刀半径(3)
            self.assertAlmostEqual(rad, 3.5 - 3.0, places=6)
            cx = a['x1'] + (a.get('i') or 0.0)
            cy = a['y1'] + (a.get('j') or 0.0)
            # 圆心 = 设计圆角中心 (50±26.5, 40±2.5)（世界坐标：以 top_center 为原点）
            self.assertAlmostEqual(abs(cx), 26.5, places=6)
            self.assertAlmostEqual(abs(cy), 2.5, places=6)

    def test_stadium_slot_corner_arcs_match_half_width(self) -> None:
        # 草图直槽：corner_radius = 槽宽/2 = 6 → 端部应为全圆端（刀心弧半径 6 - 3 = 3）
        op, segs = self._slot_plan(6.0)
        self.assertEqual(op['op_type'], 'slot_trochoidal')
        arcs = [s for s in segs if s.get('pass_role') == 'corner' and s['kind'] in ('arc_ccw', 'arc_cw')]
        self.assertEqual(len(arcs), 4)
        for a in arcs:
            rad = math.hypot(a.get('i') or 0.0, a.get('j') or 0.0)
            self.assertAlmostEqual(rad, 6.0 - 3.0, places=6)

    def test_finish_boundary_never_exceeds_design_contour(self) -> None:
        # 精修环所有点 + 刀半径 必须 <= 设计圆角矩形（不能像旧矩形环那样把角切圆成 r=刀半径）
        _, segs = self._slot_plan(3.5)
        pts = [(s['x1'], s['y1']) for s in segs] + [(s['x2'], s['y2']) for s in segs]
        for px, py in pts:
            # 圆角矩形（半长 30、半宽 6、圆角 3.5）的圆角中心在 (±26.5, ±2.5)
            cx = (26.5 if px > 0 else -26.5) if abs(px) > 26.5 else 0.0
            cy = (2.5 if py > 0 else -2.5) if abs(py) > 2.5 else 0.0
            if cx != 0.0 and cy != 0.0:
                d = math.hypot(px - cx, py - cy) + 3.0
                self.assertLessEqual(d, 3.5 + 1e-6, f'精修刀心 ({px},{py}) 超出设计圆角: {d}')


if __name__ == '__main__':
    unittest.main()