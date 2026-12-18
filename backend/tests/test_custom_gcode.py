import unittest

from fastapi.testclient import TestClient

from app.main import app
from tests.test_adaptive_pocket import _adaptive_part


class TestCustomGCode(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)
        cls.tools = cls.client.get("/api/presets").json()["default_tools"]

    def _plan(self, extra: dict | None = None) -> dict:
        payload = {"part": _adaptive_part("ring"), "machine_id": "mitsubishi_m70_manual", "tools": self.tools}
        if extra:
            payload.update(extra)
        r = self.client.post("/api/plan", json=payload)
        self.assertEqual(r.status_code, 200)
        return r.json()

    def test_header_footer_injected_into_gcode(self) -> None:
        res = self._plan({"custom_gcode": {"header": "( CUSTOM-HEADER-XYZ )", "footer": "( CUSTOM-FOOTER-XYZ )"}})
        self.assertTrue(res["gcode_files"])
        for gf in res["gcode_files"]:
            if gf["filename"].startswith("99_"):
                continue  # 翻面文件不含自定义片段
            self.assertIn("CUSTOM-HEADER-XYZ", gf["content"] )
            self.assertIn("CUSTOM-FOOTER-XYZ", gf["content"])
            self.assertEqual(gf["line_count"], len(gf["content"].split("\n")) - 1)

    def test_no_custom_gcode_unchanged(self) -> None:
        res = self._plan()
        self.assertNotIn("CUSTOM-HEADER-XYZ", "".join(gf["content"] for gf in res["gcode_files"]))

    def test_empty_custom_gcode_is_noop(self) -> None:
        a = self._plan()
        b = self._plan({"custom_gcode": {"header": "", "footer": ""}})
        self.assertEqual([gf["line_count"] for gf in a["gcode_files"]], [gf["line_count"] for gf in b["gcode_files"]])


if __name__ == "__main__":
    unittest.main()
