# AICNC Studio (智铣工坊) — AGENTS.md

## Tech Stack
- **Backend**: Python 3.12, FastAPI, Pydantic, Shapely, OpenCASCADE (OCP / optional), CadQuery, OpenAI-compatible LLM API (`backend/app/`)
- **Frontend**: React 18, TypeScript 5.6, Vite 6, TailwindCSS 3.4, Three.js r170 (`three-bvh-csg`), Vitest (`frontend/src/`)

## Build, Test & Run Commands
- **Start locally**: `./start_mac.sh` (Backend `127.0.0.1:8000` without `--reload`, Frontend `127.0.0.1:5173`)
- **Backend tests**: `cd backend && .venv/bin/python -m unittest discover -s tests`
- **Frontend tests**: `cd frontend && pnpm test`
- **Frontend typecheck & build**: `cd frontend && ./node_modules/.bin/tsc --noEmit && ./node_modules/.bin/vite build`
- **Health check**: `curl -s http://127.0.0.1:8000/api/health`

## Core Directory Map
- `backend/app/main.py`: FastAPI routes (`/api/plan` main pipeline, `/api/ai/*`, `/api/export/*`)
- `backend/app/models/schemas.py` & `backend/app/data/presets.py`: Pydantic contracts, machine/material/tool presets
- `backend/app/services/ai_*.py`, `agent_service.py`, `global_assistant.py`, `cad_compiler.py`: AI NL-to-CAD/CAM, DSL, guards, fallbacks
- `backend/app/services/cam_*.py`, `surface_toolpath.py`, `post_processor.py`, `gcode_linter.py`: CAM planning, IPW, linking, G-code generation & linting
- `backend/app/services/sketch_solver.py`, `solid_kernel.py`, `step_parser.py`, `dxf_io.py`: 2D sketch solver & 3D B-Rep / mesh I/O
- `frontend/src/App.tsx`: Global state, history stack, plan scheduling, dialog orchestration
- `frontend/src/components/`: 5-step wizard (`Step1Import`–`Step5Export`), `Viewport3D.tsx`, `SketchCanvas2D.tsx`, `ToolLibraryDialog.tsx`, AI dialogs
- `frontend/src/utils/` & `frontend/src/workers/`: Dexel material removal (`materialRemoval.ts`), patch/guard logic, geometry & sim helpers

## Critical Constraints & Off-Limits
- **Security & Network**: Backend must stay bound to `127.0.0.1:8000`; never commit `backend/.env` or expose API keys.
- **Process Restart**: Uvicorn runs without `--reload`; restart the port 8000 process after backend changes.
- **Verification**: Always run full backend unittest + frontend `tsc --noEmit` + `pnpm test` + `vite build` after edits.
- **Geometry & Safety**: Never relax G-code safety checks (rapid collisions, travel limits, spindle/coolant/G41-G42 pairing); test layouts at CSS width `1280px` (macOS 2560×1430@2x).
