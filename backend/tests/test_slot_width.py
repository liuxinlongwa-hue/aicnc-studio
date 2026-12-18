import unittest

from fastapi.testclient import TestClient

from app.main import app


class TestSlotWidthNotOversized(unittest.TestCase):
    """直槽 25×4.5 用 Ø4 刀：修复前 max(d+0.4) 会把刀心撑到 4.4 → 实际切宽 8.4。"""

    def test_slot_cut_width_matches_design(self) -> None:
        part = {
            'id': 'p', 'name': 't', 'source': 'image_ai', 'part_shape': 'rectangular',
            'length_x': 46, 'width_y': 46, 'thickness_z': 5, 'has_body': True, 'has_stock': True,
            'stock_shape': 'rectangular', 'stock_x': 50, 'stock_y': 50, 'stock_z': 6.5,
            'stock_top_allowance': 1, 'origin_mode': 'top_center', 'material_id': 'a3_steel',
            'dimensions_verified': True,
            'features': [
                {'id': 'f_top', 'name': '顶面飞面', 'type': 'top_face', 'x': 23, 'y': 23,
                 'length': 46, 'width': 46, 'depth': 1, 'enabled': True},
                {'id': 'sl', 'name': '直槽 25×4.5', 'type': 'slot', 'x': 23, 'y': 9, 'length': 25,
                 'width': 4.5, 'depth': 3, 'through': False, 'corner_radius': 2.25,
                 'hole_strategy': 'auto', 'slot_strategy': 'auto', 'enabled': True,
                 'wall_finish_allowance': 0.15, 'floor_finish_allowance': 0.1, 'chamfer': 0,
                 'anti_witness_mark': True},
            ],
        }
        client = TestClient(app)
        tools = client.get('/api/presets').json()['default_tools']
        res = client.post('/api/plan', json={'part': part, 'machine_id': 'mitsubishi_m70_manual', 'tools': tools}).json()
        slot = next(o for o in res['operations'] if o['feature_id'] == 'sl')
        segs = [s for s in res['toolpath_segments'] if s['op_id'] == slot['id']]
        ys = [s['y1'] for s in segs if s['kind'] != 'rapid'] + [s['y2'] for s in segs if s['kind'] != 'rapid']
        removed_w = (max(ys) - min(ys)) + slot['tool_diameter']
        self.assertLessEqual(removed_w, 4.5 + 0.4, f'切宽 {removed_w} 超出设计槽宽 4.5')


if __name__ == '__main__':
    unittest.main()
