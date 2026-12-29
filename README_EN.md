<div align="center">

# AICNC Studio · 智铣工坊

**AI-powered 3-axis CNC CAD/CAM & G-code safety review studio**

FastAPI · React 18 · Three.js · OpenCASCADE · CadQuery · LLM

[![License](https://img.shields.io/github/license/liuxinlongwa-hue/aicnc-studio?color=blue)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](backend/requirements.txt)
[![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)](frontend/package.json)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.168-009688?logo=fastapi&logoColor=white)](backend/app/main.py)
[![Three.js](https://img.shields.io/badge/Three.js-r170-black?logo=three.js&logoColor=white)](frontend/package.json)

[简体中文](README.md) | **English**

[Screenshots](#screenshots) · [Features](#features) · [AI Architecture & Guardrails](#ai-architecture--guardrails) · [Quick Start](#quick-start) · [Tests](#tests) · [License](#license)

</div>

![AICNC Studio main screen](docs/screenshots/01-modeling.png)

**AICNC Studio** is a local-first web application for 3-axis CNC modeling, CAM toolpath planning, and pre-machining safety verification.
Describe a part in plain language, sketch with 2D constraints, or import DXF / STEP / STL models; get automatic tool selection, operation sequencing, 3D toolpaths, **real-time Dexel material-removal simulation**, and **line-by-line G-code linting**; then export ready-to-run `.nc` files alongside a shop-floor setup sheet.

Built for **Mitsubishi M60/M70 (no ATC)**, **Mitsubishi M80 ATC**, **FluidNC**, **Haas VF-2**, **FANUC 0i-MF**, **Syntec 6M**, **GRBL 1.1**, **LinuxCNC**, **Mach3**, and **Siemens 840D (ISO)**, with built-in cutting data for **6061 Aluminum, A3/Q235 Steel, 45# Steel, 304 Stainless, Brass, and POM**.

---

## Screenshots

| ① Plain-Language AI Modeling & 3D Solid | ② Machine, Material & Stock Origin |
| --- | --- |
| ![Modeling](docs/screenshots/01-modeling.png) | ![Machine and stock](docs/screenshots/02-machine-stock.png) |
| **③ Process Planning & 3D Toolpaths** | **④ Dexel 3D Simulation & Safety Checklist** |
| ![Process and toolpath](docs/screenshots/03-process-toolpath.png) | ![3D simulation](docs/screenshots/04-simulation.png) |
| **⑤ Setup Sheet & Syntax-Highlighted G-Code** | **⑥ Proactive AI Clarification & Double-Sided Chamfer** |
| ![G-code export](docs/screenshots/05-export-gcode.png) | ![AI clarification and bottom chamfer](docs/screenshots/06-ai-clarify-bottom-chamfer.png) |

---

## Features

### 1. Industrial Workbench & 5-Step Wizard
- **Dark workstation top bar**: `File` menu (New blank / Open & Save project / Export `.STEP`), Undo/Redo (`Ctrl/Cmd+Z/Y`), live 5-step status dots (green/amber/red), Tool Library, `AI` menu (AI Settings / Global AI Assistant / Multi-step Agent), and collapsible left Feature Browser.
- **Closed-loop workflow**: `① Modeling & Engraving` → `② Machine & Stock` → `③ Process & Toolpaths` → `④ Simulation & Checks` → `⑤ G-Code Export`.

### 2. Parametric 3D Modeling, 2D Sketch & CAD Import/Export
- **Rich geometry primitives**: through/blind/metric-tapped holes (`M3–M12` auto pilot drill + tap pre-chamfer or thread milling), rounded pockets, straight/through (`span_axis`)/arc/S-curved slots, regular polygons & stars, bosses, shell, revolve, sweep, loft, and freeform contours.
- **Top & bottom (double-sided) hole bevels**: through holes independently or symmetrically support top (`chamfer` / `top_fillet`) and bottom (`bottom_chamfer` / `bottom_fillet`) 45° chamfers or fillets across Three.js 3D collars, OpenCASCADE B-Rep solids, `.STEP` export, and OP2 flip reminders in CAM.
- **2D parametric sketch canvas**: sketch on top face, arbitrary Z datum planes, or side planes with geometric constraints (horizontal, vertical, parallel, perpendicular, equal length, concentric, coincident, tangent), constraint solver, and **DXF I/O**.
- **OpenCASCADE B-Rep & CadQuery export**: one-click B-Rep solid verification; **STEP / STL import** with vertex-clustering decimation for large meshes, real thickness preservation for thin parts, small drills (`Ø2.5 / Ø3.4 / Ø3.6`), and **3D surface roughing / waterline / parallel finishing (Beta)**.
- **Engraving & V-Carve**: single-line engineering text, skeletonized Chinese glyphs, 768 px vector tracing with Chaikin smoothing, 3D relief, and medial-axis variable-depth **V-Carve** engraving (`/api/engrave/vcarve`).

### 3. Complete CAM Planning & IPW Rest-Material Tracking
- **Smart sequencing & tool validation**: tool-grouped ordering, stickout/flute/shank clearance checks, peck drilling, helical boring, **adaptive trochoidal pocketing**, **trochoidal slotting**, tangential arc lead-in/out, anti-witness-mark finishing, spring passes, and **G41/G42** cutter compensation.
- **Cross-operation IPW tracking**: tracks remaining stock envelope across operations and flags leftover pocket corners with smaller end-mill rest-machining suggestions.
- **Unified Leads & Linking pipeline**: removes zero-length clutter and drops intra-operation retracts to `clear_z` when no fixture obstacle exists.
- **Fine-grained speed & feed control**: 3 machining profiles (`Conservative / Standard / Productive`), per-operation overrides (`S`, `F`, `Fz`, `Framp`, `Fmax`, `ap`, `ae`, coolant, cutter comp), and one-click AI feed/speed recommendation.

### 4. Dexel 3D Simulation & Line-by-Line G-Code Linter
- **Continuous height-field (Dexel) simulation**: real-time stock removal with 3D toolholder assembly, recent path trail, unmachined preview, live **DRO**, and **overcut / leftover heatmap audit**.
- **State-machine G-code safety linter**: validates machine travel limits, internal `G00` collision moves, spindle state, Mitsubishi decimal-point rules, `G41/G42` pairing, 3D fixture exclusion zones, through-hole cut-through depth, and controller-specific restrictions (expanding canned cycles and blocking `G41/G43/M06` on GRBL/FluidNC/Siemens).

### 5. Multi-Controller Post-Processing & Shop Setup Sheet
- **10 controller dialects**: Mitsubishi M60/M70, Mitsubishi M80 ATC, FluidNC, Haas VF-2 (`G187 P3 E0.02` smoothing), FANUC 0i-MF, Syntec 6M, GRBL 1.1, LinuxCNC, Mach3, Siemens 840D (ISO).
- **No-ATC friendly exports**: split `.nc` per tool (re-zero Z per tool), single-file `M00` tool-change pause, or ATC; includes **G54 setup sheet**, ordered tool list, **00 dry-run boundary trace**, **OP2 flip program**, **soft-jaw fixture program**, and a built-in **plain-language G-code explainer**.

---

## AI Architecture & Guardrails

1. **Incremental DSL + deterministic geometry compiler**: the LLM emits compact `dsl_ops` or atomic `operations` compiled by Python geometry kernels—never hand-calculating polygon vertices or array coordinates.
2. **Proactive engineering clarification**: when requests lack key bevel sizes/types (`C`/`R`), omit through vs. blind hole depth, have edge-distance ambiguity, or hit physical conflicts (e.g., asking for double-sided chamfers on blind holes), the AI presents **2–4 clickable engineering options** with plain-language trade-offs instead of guessing.
3. **Anti-hallucination verifier & strict self-check**: cross-checks the AI summary and user request against the actual `PartModel` (e.g., syncing `bottom_chamfer` on through holes, verifying hole counts/diameters/patterns) and blocks false "self-check passed" badges.
4. **Regression guard**: full-part updates preserve existing fixtures, stock mode, local fillets/chamfers, sketches, and untouched features.
5. **Global AI Assistant & Multi-step Agent (Beta)**: accessible from any step via the top bar; supports `@` mentions for tools, machines, materials, and features; the multi-step Agent iterates plan → edit → CAM/safety re-check → refine (up to 5 rounds) and requires explicit user confirmation before applying.
6. **Multi-provider LLM + offline rule fallback**: DeepSeek (`reasoning_effort=high` by default), OpenAI, Qwen, Zhipu, local Ollama, or any OpenAI-compatible endpoint, with deterministic rule fallback when no API key is configured.

---

## Quick Start

### macOS

```bash
chmod +x start_mac.sh
./start_mac.sh
```

### Windows

Run `start_win.bat` and open `http://127.0.0.1:5173`.

Manual dependency setup (macOS / Linux example):

```bash
cd backend && python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt
cd ../frontend && pnpm install
```

> `backend/requirements.lock` freezes the verified macOS / Python 3.12 environment; use `requirements.txt` for cross-platform installs.

## AI Configuration

Copy `backend/.env.example` to `backend/.env`:

```env
AI_PROVIDER=deepseek
AI_BASE_URL=https://api.deepseek.com
AI_API_KEY=sk-...
AI_MODEL=deepseek-flash
AI_REASONING_EFFORT=high
```

- When the frontend API key is left blank, the server-side key is reused only if **provider and base_url share the same origin as the server config**.
- CORS allows `http://127.0.0.1:5173` and `http://localhost:5173` by default (`CORS_ALLOW_ORIGINS` adds extra comma-separated origins).
- The backend binds to `127.0.0.1:8000` only; never expose it publicly. `backend/.env` is git-ignored.

## Tests

```bash
# Backend unit tests (240 tests)
cd backend && .venv/bin/python -m unittest discover -s tests -v

# Frontend typecheck + Vitest (32 files / 124 tests) + production build
cd frontend && ./node_modules/.bin/tsc --noEmit && pnpm test && ./node_modules/.bin/vite build
```

[GitHub Actions CI](.github/workflows/ci.yml) runs the full backend `unittest` suite and frontend `tsc` / `Vitest` / `vite build` on every push and PR.

## Project Layout

```
backend/app/main.py                FastAPI routes (/api/plan, /api/ai/*, /api/export/*)
backend/app/models/schemas.py      Pydantic contracts (PartModel / FeatureItem / PlanResponse)
backend/app/services/
  ├── ai_service / ai_dsl / cad_compiler / ai_geometry_guard / ai_rules_fallback / ai_offline_fallback
  ├── agent_service / global_assistant / global_actions / ai_param_optimizer / ai_sketch_ops
  ├── cam_engine / cam_basic_ops / cam_pocket_ops / cam_finish_ops / cam_tooling / cam_ipw / cam_linking
  ├── post_processor / dialect / gcode_linter / surface_toolpath / engraving / vcarve
  └── solid_kernel / step_parser / sketch_solver / dxf_io / boolean_ops / feature_links / cadquery_export
backend/tests/                     unittest regression suite (240 tests)
frontend/src/App.tsx               App state, undo/redo, debounced plan scheduling
frontend/src/components/           5-step wizard (Step1–Step5), Viewport3D, SketchCanvas2D, AI & tool dialogs
frontend/src/utils/ & workers/     Dexel simulation, Worker protocol, bevel geometry, sketch & 3D tool builders
docs/                              Screenshots, AI architecture, cutting standards
```

## Documentation

- [AI control architecture](docs/AI_ARCHITECTURE.md)
- [Cutting standards](docs/CUTTING_STANDARDS.md)
- [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Code of Conduct](CODE_OF_CONDUCT.md)

## License

Released under the [MIT License](LICENSE).
