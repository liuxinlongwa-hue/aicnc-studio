# 贡献指南 / Contributing

欢迎 Issue、文档改进与 Pull Request。

1. Fork 仓库并新建分支（如 `feat/your-feature`）。
2. 后端：Python 3.12，`cd backend && python -m venv .venv && .venv/bin/pip install -r requirements.txt`。
3. 前端：Node 20+ 与 pnpm，`cd frontend && pnpm install`。
4. 提交前请运行：

```bash
cd backend && .venv/bin/python -m unittest discover -s tests -v
cd frontend && ./node_modules/.bin/tsc --noEmit && ./node_modules/.bin/vite build
```

- 新功能请附带回归测试（`backend/tests/test_*.py`，unittest 风格）。
- 涉及几何/刀路参数时，请同步更新 `frontend/src/types/cnc.ts` 与 `backend/app/models/schemas.py`。
- 提交信息建议使用 Conventional Commits（`fix:`、`feat:`、`docs:`）。
- 请勿提交 `backend/.env`、API Key、私人图纸或未获授权的 STL/STEP 文件。

---

_English: fork, branch, add a unit test for every behavior change, run the two commands above, and open a PR. Do not commit secrets or private drawings._
