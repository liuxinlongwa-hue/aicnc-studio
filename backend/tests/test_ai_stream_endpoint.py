import json
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.models.schemas import TextToCADResponse
from app.data.presets import DEFAULT_BLANK_PART


class TestBuildStreamEndpoint(unittest.TestCase):
    def test_stream_emits_delta_then_result(self) -> None:
        async def fake_build(*args, **kwargs):
            on_delta = kwargs.get('on_delta')
            if on_delta:
                on_delta('{"summary"')
            return TextToCADResponse(used_live_ai=True, provider_label='mock', part=DEFAULT_BLANK_PART,
                                     summary='ok', parsed_steps=[])

        with patch('app.main.build_part_from_prompt', new=fake_build):
            c = TestClient(app)
            with c.stream('POST', '/api/ai/build-from-prompt/stream', json={'prompt': 'x'}) as r:
                self.assertEqual(r.status_code, 200)
                lines = list(r.iter_lines())
        ev = [json.loads(l) for l in lines if l.strip()]
        self.assertTrue(any(e.get('type') == 'delta' for e in ev))
        self.assertEqual(ev[-1]['type'], 'result')
        self.assertEqual(ev[-1]['data']['summary'], 'ok')


if __name__ == '__main__':
    unittest.main()
