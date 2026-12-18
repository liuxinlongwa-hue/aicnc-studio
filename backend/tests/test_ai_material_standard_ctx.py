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


    def test_agent_operation_rows_have_full_params(self) -> None:
        from app.data.presets import DEFAULT_TOOLS, MACHINES, DEFAULT_BLANK_PART
        from app.services.agent_service import evaluate_agent_state
        ev = evaluate_agent_state(DEFAULT_BLANK_PART, MACHINES['mitsubishi_m70_manual'], MATERIALS['a3_steel'], DEFAULT_TOOLS, [])
        self.assertTrue(ev['operations'])
        keys = set(ev['operations'][0].keys())
        for k in ('feed_finish', 'feed_ramp', 'ramp_angle_deg', 'corner_decel_pct', 'vc_m_min',
                  'fz_mm', 'torque_nm', 'load_percent', 'estimated_seconds', 'coolant', 'overshoot_mm'):
            self.assertIn(k, keys)


if __name__ == '__main__':
    unittest.main()
