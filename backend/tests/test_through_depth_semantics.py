import unittest

from fastapi.testclient import TestClient

from app.main import app


class TestThroughDepthSemantics(unittest.TestCase):
    """through=true 就是「通了」：depth 还是旧值（如改板厚后）也要按板厚切穿。"""

    def test_through_hole_uses_full_thickness(self) -> None:
        part = {
            'id': 'p', 'name': 't', 'source': 'image_ai', 'part_shape': 'rectangular',
            'length_x': 46, 'width_y': 46, 'thickness_z': 5, 'has_body': True, 'has_stock': True,
            'stock_shape': 'rectangular', 'stock_x': 50, 'stock_y': 50, 'stock_z': 6.5,
            'stock_top_allowance': 1, 'origin_mode': 'top_center', 'material_id': 'a3_steel',
            'dimensions_verified': True,
            'features': [
                {'id': 'hc', 'name': '中心孔 Ø22', 'type': 'hole', 'x': 23, 'y': 23, 'diameter': 22,
                 'depth': 2, 'through': True, 'corner_radius': 0, 'hole_strategy': 'auto', 'enabled': True},
            ],
        }
        client = TestClient(app)
        tools = client.get('/api/presets').json()['default_tools']
        res = client.post('/api/plan', json={'part': part, 'machine_id': 'mitsubishi_m70_manual', 'tools': tools}).json()
        op = next(o for o in res['operations'] if o['feature_id'] == 'hc')
        segs = [s for s in res['toolpath_segments'] if s['op_id'] == op['id']]
        deepest = min(min(s['z1'], s['z2']) for s in segs)
        self.assertLessEqual(deepest, -5.1, f'depth=2 + through=true 应该切穿板底(-5)，实际 {deepest}')


if __name__ == '__main__':
    unittest.main()
