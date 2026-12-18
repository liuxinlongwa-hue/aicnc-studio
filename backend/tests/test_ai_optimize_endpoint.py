import json
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.models.schemas import FeatureItem, PartModel
from app.data.presets import DEFAULT_TOOLS


def _part():
    return PartModel(id='p', name='p', length_x=50, width_y=50, thickness_z=10, has_stock=False,
                     features=[FeatureItem(id='h1', name='h1', type='hole', x=25, y=25, diameter=8,
                                            depth=10, through=True)])


class _Resp:
    status_code = 200
    def json(self):
        return {'model': 'deepseek-flash', 'choices': [{'message': {'content': json.dumps(
            {'summary': 'ok', 'items': [], 'safety_principles': [],
             'suggested_tools': [{'name': 'Ø3 4刃钢用立铣刀', 'type': 'end_mill', 'diameter': 3.0,
                                  'flutes': 4, 'flute_length': 12, 'stickout': 24,
                                  'coating': 'AlTiN', 'suitable_for_steel': True,
                                  'reason': '槽宽4.2→Ø3 摆线铣槽'}]})}}]}


class TestAiOptimizeEndpoint(unittest.TestCase):
    def test_optimize_params_endpoint_200_with_mocked_llm(self) -> None:
        payload = {'part': _part().model_dump(), 'machine_id': 'mitsubishi_m70_manual',
                   'tools': [t.model_dump() for t in DEFAULT_TOOLS],
                   'ai_config': {'provider': 'deepseek', 'base_url': 'https://api.deepseek.com',
                                 'api_key': 'k', 'model': 'deepseek-flash'}}
        mock = AsyncMock(return_value=_Resp())
        with patch('app.services.ai_service._post_chat_completions_with_retry', mock):
            r = TestClient(app).post('/api/ai/optimize-params', json=payload)
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertIn('overrides', r.json())
        # AI 上下文里必须带工序 warnings/status（如「近满刀切槽」）才能给出选刀/策略建议
        sent = str(mock.call_args.args[2]['messages'][-1]['content'])
        self.assertIn('warnings', sent)
        self.assertIn('status', sent)
        self.assertIn('suggested_tools', str(mock.call_args.args[2]['messages'][0]['content']))
        st = r.json().get('suggested_tools') or []
        self.assertEqual(len(st), 1)
        self.assertAlmostEqual(st[0]['diameter'], 3.0)


if __name__ == '__main__':
    unittest.main()
