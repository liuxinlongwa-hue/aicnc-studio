import unittest

from fastapi.testclient import TestClient

from app.main import app


class TestHelicalBoreSmallStepDown(unittest.TestCase):
    """大孔 helical_bore 层数 bug：旧代码 layers=ceil(depth/max(ap,0.4)) → ap<0.4 时只切到 -3.2 没打穿。"""

    def test_small_step_down_reaches_bottom(self) -> None:
        part = {
            'id': 'p', 'name': 't', 'source': 'preset', 'part_shape': 'rectangular',
            'length_x': 45, 'width_y': 58, 'thickness_z': 5, 'has_body': True, 'has_stock': False,
            'stock_shape': 'rectangular', 'stock_x': 45, 'stock_y': 58, 'stock_z': 5,
            'stock_top_allowance': 0, 'origin_mode': 'top_center', 'material_id': 'a3_steel',
            'dimensions_verified': True,
            'features': [{'id': 'f_c', 'name': '中心孔 Ø22 通', 'type': 'hole', 'x': 22.5, 'y': 29,
                          'diameter': 22, 'depth': 5, 'through': True, 'hole_strategy': 'helical_bore',
                          'enabled': True, 'wall_finish_allowance': 0.15, 'floor_finish_allowance': 0.1}],
        }
        client = TestClient(app)
        tools = client.get('/api/presets').json()['default_tools']
        res = client.post('/api/plan', json={
            'part': part, 'machine_id': 'fluidnc_servo_750w', 'tools': tools,
            'overrides': [{'feature_id': 'f_c', 'step_down': 0.2}],
            'global_cut': {'through_allowance': 0.2},
        }).json()
        op = next(o for o in res['operations'] if o['feature_id'] == 'f_c')
        self.assertEqual(op['op_type'], 'helical_bore')
        segs = [s for s in res['toolpath_segments'] if s['op_id'] == op['id'] and s['kind'] != 'rapid']
        deepest = min(min(s['z1'], s['z2']) for s in segs)
        self.assertLessEqual(deepest, -5.2, f'ap=0.2 + through_allowance=0.2 应到 -5.2，实际 {deepest}')


if __name__ == '__main__':
    unittest.main()
