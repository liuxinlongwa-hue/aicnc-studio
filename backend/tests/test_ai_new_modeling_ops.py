import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

from app.models.schemas import AIProviderConfig, FeatureItem, PartModel, SketchEntity
from app.services import ai_service


def _resp(content: dict):
    class _R:
        status_code = 200
        def json(self):
            return {"model": "deepseek-flash", "choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}]}
    return _R()


CFG = AIProviderConfig(provider='deepseek', base_url='https://api.deepseek.com', api_key='k', model='deepseek-flash')


class TestAiNewModelingOps(unittest.TestCase):
    def test_ai_boolean_features_atomic_op(self) -> None:
        p = PartModel(id='p', name='p', length_x=100, width_y=80, thickness_z=10, has_stock=False,
                      features=[
                          FeatureItem(id='p1', name='p1', type='pocket', x=50, y=40, length=40, width=30, depth=10),
                          FeatureItem(id='p2', name='p2', type='pocket', x=60, y=50, length=40, width=30, depth=10),
                      ])
        reply = {'summary': '已合并两个型腔', 'operations': [
            {'op': 'boolean_features', 'target_id': 'p1', 'tool_id': 'p2', 'mode': 'union'}]}
        mock = AsyncMock(return_value=_resp(reply))
        with patch.object(ai_service, '_post_chat_completions_with_retry', mock):
            res = asyncio.run(ai_service.build_part_from_prompt('把两个型腔合并', p, CFG))
        self.assertEqual(len(res.part.features), 1)
        self.assertGreaterEqual(len(res.part.features[0].polygon_points), 3)

    def test_ai_add_sketch_constraint_atomic_op_and_solve(self) -> None:
        p = PartModel(id='p', name='p', length_x=100, width_y=80, thickness_z=10, has_stock=False,
                      sketch_entities=[SketchEntity(id='a', kind='line', x1=0, y1=0, x2=10, y2=5)])
        reply = {'summary': '加水平约束', 'operations': [
            {'op': 'add_sketch_constraint', 'kind': 'horizontal', 'a': 'a'}]}
        mock = AsyncMock(return_value=_resp(reply))
        with patch.object(ai_service, '_post_chat_completions_with_retry', mock):
            res = asyncio.run(ai_service.build_part_from_prompt('让这条线水平', p, CFG))
        self.assertEqual(len(res.part.sketch_constraints), 1)
        self.assertEqual(res.part.sketch_entities[0].y2, res.part.sketch_entities[0].y1)

    def test_ai_full_part_keeps_parent_link_fields(self) -> None:
        reply = {'summary': '加孔', 'part': {
            'name': 'p', 'length_x': 100, 'width_y': 80, 'thickness_z': 10,
            'features': [
                {'id': 'h1', 'name': 'h1', 'type': 'hole', 'x': 20, 'y': 20, 'diameter': 5, 'depth': 10, 'through': True},
                {'id': 'h2', 'name': 'h2', 'type': 'hole', 'x': 30, 'y': 20, 'diameter': 5, 'depth': 10, 'through': True,
                 'parent_id': 'h1', 'link_position': True, 'link_diameter': True},
            ],
        }}
        mock = AsyncMock(return_value=_resp(reply))
        with patch.object(ai_service, '_post_chat_completions_with_retry', mock):
            res = asyncio.run(ai_service.build_part_from_prompt('再加一个联动孔', None, CFG))
        h2 = [f for f in res.part.features if f.id == 'h2'][0]
        self.assertEqual(h2.parent_id, 'h1')
        self.assertTrue(h2.link_position)
        self.assertTrue(h2.link_diameter)

    def test_ai_full_part_sketch_constraints(self) -> None:
        cur = PartModel(id='p', name='p', length_x=100, width_y=80, thickness_z=10, has_stock=False,
                        sketch_entities=[SketchEntity(id='a', kind='line', x1=0, y1=0, x2=10, y2=5)],
                        features=[FeatureItem(id='h1', name='h1', type='hole', x=20, y=20, diameter=5, depth=10, through=True)])
        reply = {'summary': '带约束', 'part': {
            'name': 'p', 'length_x': 100, 'width_y': 80, 'thickness_z': 10,
            'sketch_constraints': [{'id': 'c1', 'kind': 'horizontal', 'a': 'a'}],
            'features': [{'id': 'h1', 'name': 'h1', 'type': 'hole', 'x': 20, 'y': 20, 'diameter': 5, 'depth': 10, 'through': True}]}}
        mock = AsyncMock(return_value=_resp(reply))
        with patch.object(ai_service, '_post_chat_completions_with_retry', mock):
            res = asyncio.run(ai_service.build_part_from_prompt('让这条线水平', cur, CFG))
        self.assertEqual(len(res.part.sketch_constraints), 1)
        self.assertEqual(res.part.sketch_entities[0].y2, res.part.sketch_entities[0].y1)


if __name__ == '__main__':
    unittest.main()
