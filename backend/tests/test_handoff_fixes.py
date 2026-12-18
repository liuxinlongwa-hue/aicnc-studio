"""接手审阅后的回归测试：AI Key 同源守卫、CORS、材料白名单、ZIP 安检门、CadQuery 导出。

运行：cd backend && .venv/bin/python -m unittest discover -s tests -v
"""

from __future__ import annotations

import asyncio
import io
import unittest
import zipfile
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.data.presets import DEFAULT_BLANK_PART, MATERIALS
from app.main import app
from app.models.schemas import AIProviderConfig, FeatureItem, PartModel
from app.services import ai_service
from app.services.ai_service import VALID_MATERIAL_IDS, _resolve_effective_config, build_part_from_prompt
from app.services.cadquery_export import build_cadquery_script


def _fake_server_cfg() -> AIProviderConfig:
    return AIProviderConfig(
        provider="deepseek",
        base_url="https://api.deepseek.com",
        api_key="sk-test-server-key",
        model="deepseek-flash",
    )


class TestAIKeySameOriginGuard(unittest.TestCase):
    """服务端 .env 的 Key 只能发给同源的服务端 Base URL，不能随用户传入的 base_url 外发。"""

    def test_same_origin_uses_server_key(self) -> None:
        with patch.object(ai_service, "get_server_default_ai_config", return_value=_fake_server_cfg()):
            _, url, key, _, _ = _resolve_effective_config(
                AIProviderConfig(provider="deepseek", base_url="https://api.deepseek.com", api_key="", model="x")
            )
        self.assertEqual(key, "sk-test-server-key")
        self.assertEqual(url, "https://api.deepseek.com")

    def test_same_origin_with_v1_path_still_uses_server_key(self) -> None:
        with patch.object(ai_service, "get_server_default_ai_config", return_value=_fake_server_cfg()):
            _, _, key, _, _ = _resolve_effective_config(
                AIProviderConfig(provider="deepseek", base_url="https://api.deepseek.com/v1", api_key="", model="x")
            )
        self.assertEqual(key, "sk-test-server-key")

    def test_attacker_base_url_never_receives_server_key(self) -> None:
        for evil in (
            "https://attacker.example/v1",
            "https://api.deepseek.com.attacker.example",
            "https://api.deepseek.com@attacker.example/v1",
            "http://api.deepseek.com",
            "https://api.deepseek.com:8443",
        ):
            with self.subTest(evil=evil):
                with patch.object(ai_service, "get_server_default_ai_config", return_value=_fake_server_cfg()):
                    _, _, key, _, _ = _resolve_effective_config(
                        AIProviderConfig(provider="deepseek", base_url=evil, api_key="", model="x")
                    )
                self.assertEqual(key, "", f"{evil} 不应拿到服务端 Key")

    def test_explicit_client_key_is_kept(self) -> None:
        with patch.object(ai_service, "get_server_default_ai_config", return_value=_fake_server_cfg()):
            _, _, key, _, _ = _resolve_effective_config(
                AIProviderConfig(provider="deepseek", base_url="https://my-proxy.example", api_key="client-own-key", model="x")
            )
        self.assertEqual(key, "client-own-key")

    def test_other_provider_never_gets_server_key(self) -> None:
        with patch.object(ai_service, "get_server_default_ai_config", return_value=_fake_server_cfg()):
            _, _, key, _, _ = _resolve_effective_config(
                AIProviderConfig(provider="openai", base_url="https://api.openai.com/v1", api_key="", model="x")
            )
        self.assertEqual(key, "")


class TestCorsAllowlist(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def _preflight(self, origin: str):
        return self.client.options(
            "/api/ai/test",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )

    def test_local_vite_origin_allowed(self) -> None:
        res = self._preflight("http://127.0.0.1:5173")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers.get("access-control-allow-origin"), "http://127.0.0.1:5173")

    def test_arbitrary_web_origin_blocked(self) -> None:
        res = self._preflight("https://evil.example")
        self.assertNotEqual(res.status_code, 200)
        self.assertIsNone(res.headers.get("access-control-allow-origin"))

        # 简单 GET 也不应回显任意 Origin
        res2 = self.client.get("/api/presets", headers={"Origin": "https://evil.example"})
        self.assertIsNone(res2.headers.get("access-control-allow-origin"))


class TestMaterialWhitelist(unittest.TestCase):
    def test_valid_material_ids_cover_all_presets(self) -> None:
        self.assertEqual(set(VALID_MATERIAL_IDS), set(MATERIALS))
        for must in ("acrylic", "wood_hard", "wood_mdf"):
            self.assertIn(must, VALID_MATERIAL_IDS)

    def test_ai_prompt_lists_all_materials(self) -> None:
        # 材料列表由 _material_catalog_text() 从 MATERIALS 自动生成（新增材料不会再漏）
        from app.services.ai_service import _material_catalog_text

        txt = _material_catalog_text()
        for m in MATERIALS.values():
            self.assertIn(m.id, txt)
        self.assertIn("acrylic", txt)
        self.assertIn("wood_mdf", txt)


class TestZipExportGate(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def test_blocked_when_can_export_false(self) -> None:
        p = DEFAULT_BLANK_PART.model_copy(deep=True)
        p.features = []
        p.stock_top_allowance = 0.0
        p.stock_x, p.stock_y, p.stock_z = p.length_x, p.width_y, p.thickness_z
        plan = self.client.post(
            "/api/plan",
            json={"part": p.model_dump(), "machine_id": "mitsubishi_m70_manual", "tool_change_mode": "split_by_tool"},
        ).json()
        self.assertFalse(plan["can_export"])
        res = self.client.post(
            "/api/export-zip",
            json={"part": p.model_dump(), "machine_id": "mitsubishi_m70_manual", "tool_change_mode": "split_by_tool"},
        )
        self.assertEqual(res.status_code, 409)

    def test_default_part_zip_still_works(self) -> None:
        body = {
            "part": DEFAULT_BLANK_PART.model_dump(),
            "machine_id": "mitsubishi_m70_manual",
            "tool_change_mode": "split_by_tool",
        }
        res = self.client.post("/api/export-zip", json=body)
        self.assertEqual(res.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
            names = zf.namelist()
        self.assertTrue(any(n.endswith(".nc") for n in names))
        self.assertIn("00_上机装夹与对刀作业单.txt", names)


class TestDefaultBlankPartRegression(unittest.TestCase):
    def test_clarification_path_without_current_part_does_not_nameerror(self) -> None:
        """接手审阅发现 DEFAULT_BLANK_PART 未导入：current_part=None 的歧义澄清路径会 NameError。"""
        with patch.object(ai_service, "get_server_default_ai_config", return_value=AIProviderConfig(
            provider="deepseek", base_url="https://api.deepseek.com", api_key="", model="deepseek-flash"
        )):
            res = asyncio.run(build_part_from_prompt("倒角 1 mm", None, None))
        self.assertTrue(res.needs_clarification)
        self.assertIsNotNone(res.part)
        self.assertGreaterEqual(len(res.clarification.options), 2)


class TestCadQueryExport(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)
        self.part = PartModel(
            id="p_cq",
            name="CadQuery 测试板",
            length_x=100,
            width_y=80,
            thickness_z=20,
            features=[
                FeatureItem(id="h1", name="通孔", type="hole", x=25, y=20, diameter=8, depth=10, through=True),
                FeatureItem(id="p1", name="圆角型腔", type="pocket", x=50, y=40, length=24, width=18, depth=6, corner_radius=4),
            ],
        )

    def test_script_is_valid_python_and_has_absolute_coordinates(self) -> None:
        script, warnings = build_cadquery_script(self.part)
        compile(script, "<cadquery_export>", "exec")
        self.assertEqual(warnings, [])
        self.assertNotIn("pushPoints", script)
        self.assertNotIn("faces('>Z').workplane()", script)
        self.assertIn("_cyl(25.0, 20.0,", script)  # 孔位必须是绝对坐标 (25,20)，不能是面中心相对坐标
        self.assertIn("_rounded_rect_points(50.0, 40.0, 24.0, 18.0, 4.0)", script)

    def test_unsupported_features_are_disclosed(self) -> None:
        p = self.part.model_copy(deep=True)
        p.edge_fillet = 2.0
        p.features.append(
            FeatureItem(id="e1", name="铭牌", type="engrave_text", x=50, y=70, depth=0.3, engrave_text="A1")
        )
        script, warnings = build_cadquery_script(p)
        self.assertTrue(any("雕刻" in w for w in warnings), warnings)
        self.assertTrue(any("倒角/倒圆角" in w for w in warnings), warnings)
        self.assertIn("未写入", script)

    def test_endpoint_returns_script_warnings(self) -> None:
        res = self.client.post("/api/export/cadquery", json=self.part.model_dump())
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("script", data)
        self.assertEqual(data["warnings"], [])
        self.assertFalse(data["is_full_brep"])


if __name__ == "__main__":
    unittest.main()
