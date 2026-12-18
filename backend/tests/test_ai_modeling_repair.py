import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

from app.models.schemas import AIProviderConfig
from app.services import ai_service


def _resp(content: dict):
    class _R:
        status_code = 200
        def json(self):
            return {"model": "deepseek-flash", "choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}]}
    return _R()


GOOD = {
    "summary": "已建 Ø5 通孔",
    "part": {"name": "p", "length_x": 100, "width_y": 60, "thickness_z": 20,
             "features": [{"id": "h1", "type": "hole", "x": 10, "y": 10,
                            "diameter": 5, "depth": 20, "through": True}]},
}


class TestAiModelingRepair(unittest.TestCase):
    def test_schema_problems(self) -> None:
        self.assertTrue(ai_service._ai_model_schema_problems({}))
        self.assertEqual(ai_service._ai_model_schema_problems(GOOD), [])
        bad = json.loads(json.dumps(GOOD))
        bad['part']['features'][0].pop('diameter')
        self.assertTrue(ai_service._ai_model_schema_problems(bad))
        dup = json.loads(json.dumps(GOOD))
        dup['part']['features'].append(dict(dup['part']['features'][0]))
        self.assertTrue(any('重复' in p for p in ai_service._ai_model_schema_problems(dup)))

    def test_prune_empty(self) -> None:
        p = ai_service._prune_empty({'a': None, 'b': '', 'c': [], 'd': {}, 'e': 0, 'f': False, 'g': [1, None]})
        self.assertEqual(p, {'e': 0, 'f': False, 'g': [1]})

    def test_repair_roundtrip(self) -> None:
        bad = json.loads(json.dumps(GOOD))
        bad['part']['features'][0].pop('diameter')
        mock = AsyncMock(side_effect=[_resp(bad), _resp(GOOD)])
        cfg = AIProviderConfig(provider='deepseek', base_url='https://api.deepseek.com', api_key='k', model='deepseek-flash')
        with patch.object(ai_service, '_post_chat_completions_with_retry', mock):
            res = asyncio.run(ai_service.build_part_from_prompt('打个 Ø5 通孔', None, cfg))
        self.assertEqual(mock.call_count, 2)
        msgs = mock.call_args_list[1].args[2]['messages']
        self.assertTrue(any('你上次返回的 JSON 没通过本地结构校验' in (m.get('content') or '') for m in msgs))
        self.assertEqual(res.part.features[0].diameter, 5)


if __name__ == '__main__':
    unittest.main()
