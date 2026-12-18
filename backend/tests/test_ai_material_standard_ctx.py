import unittest

from app.data.presets import MATERIALS
from app.services.ai_service import _material_std_ctx


class TestAiMaterialStandardContext(unittest.TestCase):
    def test_context_has_standard_fields(self) -> None:
        c = _material_std_ctx(MATERIALS['al_6061'])
        for k in ('vc_range_text', 'fz_range_text', 'recommended_flutes', 'recommended_tool',
                  'ap_ratio_industrial', 'ae_ratio_industrial', 'ap_ratio_desktop', 'ae_ratio_desktop'):
            self.assertIn(k, c)
            self.assertTrue(c[k], f'{k} 不能为空')
        self.assertIn('6061', c['vc_range_text'])

    def test_context_is_json_serializable(self) -> None:
        import json
        for m in MATERIALS.values():
            json.dumps(_material_std_ctx(m), ensure_ascii=False)

    def test_prompts_mention_standard_data(self) -> None:
        import inspect
        from app.services import ai_service
        src = inspect.getsource(ai_service)
        self.assertIn('标准切削数据', src)


if __name__ == '__main__':
    unittest.main()
