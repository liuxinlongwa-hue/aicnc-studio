<div align="center">

# AICNC Studio · 智铣工坊

**AI-powered 3-axis CNC programming & process review for beginners**

FastAPI · React 18 · Three.js · OpenCASCADE · LLM

[![License](https://img.shields.io/github/license/liuxinlongwa-hue/aicnc-studio?color=blue)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](backend/requirements.txt)
[![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)](frontend/package.json)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.168-009688?logo=fastapi&logoColor=white)](backend/app/main.py)
[![Three.js](https://img.shields.io/badge/Three.js-r170-black?logo=three.js&logoColor=white)](frontend/package.json)

[简体中文](README.md) | **English**

</div>

![AICNC Studio main screen](docs/screenshots/01-modeling.png)

**AICNC Studio** is a local-first web application for 3-axis CNC programming and process review.
Describe a part in plain language, import a drawing / STEP / STL, get automatic process planning and
toolpaths, run a 3D material-removal simulation, review line-by-line G-code safety, and export
ready-to-run `.nc` files plus a setup sheet.

Built for **Mitsubishi M60/M70 (no ATC)**, **Mitsubishi M80 ATC** and **FluidNC desktop routers**,
with **A3 / Q235 steel** as the default material.

## Screenshots

| ① Modeling & engraving | ② Machine & stock |
| --- | --- |
| ![Modeling](docs/screenshots/01-modeling.png) | ![Machine and stock](docs/screenshots/02-machine-stock.png) |
| **③ Process & toolpath** | **④ 3D simulation & checks** |
| ![Process and toolpath](docs/screenshots/03-process-toolpath.png) | ![3D simulation](docs/screenshots/04-simulation.png) |
| **⑤ G-code export & setup sheet** | |
| ![G-code export](docs/screenshots/05-export-gcode.png) | |

## Highlights

- **Five-step workflow**: Modeling → Machine & stock → Process & toolpath → Simulation & checks → G-code export.
- **Natural-language AI modeling** backed by a deterministic geometry compiler (the LLM does not hand-calculate coordinates):
  - polygons, stars, arc slots, S-curved slots, circular / linear / rectangular patterns, mirror
  - **through slots**: "from the far left to the far right along X" creates a *spanning* `span_axis` slot open at both ends; "three slots" are evenly spread across Y
  - **modify every parameter**: AI edits geometry (diameter, depth, size, position, chamfer, fillet) and process parameters (RPM, feed, step-down, step-over, cut direction, coolant, cutter comp, tool) as `override` patches on top of the live plan
  - **clarifying questions** when the request is ambiguous
  - **regression guard**: a full-part reply cannot silently drop fixtures, stock mode, local fillets, sketches or features the user did not ask to delete
  - **reasoning effort defaults to high** for DeepSeek (configurable in AI settings)
  - **AI safety gate**: AI edits are not auto-applied by default; deletes, out-of-range RPM and large parameter jumps require confirmation
  - **Multi-step Agent (Beta)**: plan → edit → deterministic CAM/safety re-check → fix again, up to 5 rounds; proposals only, apply manually
- **Global AI assistant**: a top-bar "Global AI" available on any step — change machine/material/post-process switches/process parameters with one plain-language sentence (proposal only, apply manually); type @ in the chat to reference tools (multiple allowed) or features
- **More controller dialects**: Mitsubishi M60/M70, Mitsubishi ATC, FluidNC, FANUC 0i-MF, GRBL 1.1, **Syntec 6M, Haas VF-2, LinuxCNC, Mach3, Siemens 840D (ISO)**; GRBL/FluidNC/Siemens expand canned cycles and block G41/G43/M06
- **3D surface machining (Beta)**: from imported STL/STEP mesh — ① roughing ② waterline finishing ③ parallel finishing; beginners get a one-click "rough → waterline" flow and plain-language descriptions
- **Haas G187 smoothing + tap pre-chamfer**: Haas smoothing emits G187 P3 E0.02; threaded holes are auto-chamfered before tapping; default tool library adds M4~M12 pilot drills
- **Plain-language G-code guide**: a beginner panel explaining G54/G90/S/F/M03 and tool-change modes
- **3D solid modeling**: holes, pockets, slots, bosses, contours, chamfers, fillets, text and image engraving, plus a 2D parametric sketch canvas.
- **Complete CAM**: tool selection, speeds & feeds, helical boring, peck drilling, trochoidal slotting, pocket clearing, arc lead-in/out, anti-witness-mark finishing, G41/G42 cutter compensation.
- **Line-by-line G-code safety lint**: travel limits, unsafe G00 moves inside the part, spindle on/off, Mitsubishi decimal-point rule, G41/G42 pairing, fixture exclusion zones, controller-specific syntax.
- **3D material-removal simulation**: continuous height-field (dexel) stock, DRO, seekable playback, overcut / leftover audit.
- **STEP / STL import via OpenCASCADE**: B-Rep hole/pocket/outline extraction and meshing.
  - Large STLs are simplified by **vertex clustering** — surfaces stay contiguous instead of turning into random triangle confetti.
  - Thin 3D-printed parts keep their real thickness (no longer forced to 5 mm).
  - Added Ø3.6 / Ø3.4 / Ø2.5 small-hole drills so 3D-printed holes are no longer rejected as "no tool".
- **Engraving**: single-line engineering font, skeletonized Chinese glyphs, 768 px vector line tracing with contour tracing + Chaikin smoothing, higher-resolution 3D relief.
- **Bring your own LLM**: DeepSeek, OpenAI, Qwen, Zhipu, local Ollama, any OpenAI-compatible endpoint; offline fallback when no key is configured.
- **No-ATC friendly**: split `.nc` per tool (re-zero Z for every tool), single-file M00 pause, or ATC; plus flip setup, dry-run trace and soft-jaw fixture programs.
- **Toolholder collision check + flexible machines**: validates tool stickout/flute/shank against cut depth; custom machines support add / edit / delete

## Quick start

### macOS

```bash
chmod +x start_mac.sh
./start_mac.sh
```

### Windows

Run `start_win.bat` and open `http://127.0.0.1:5173`.

Install dependencies manually (macOS example):

```bash
cd backend && python -m venv .venv && .venv/bin/python -m pip install -r requirements.txt
cd ../frontend && pnpm install
```

> `backend/requirements.lock` is a freeze of the verified macOS / Python 3.12 environment; use `requirements.txt` for cross-platform installs.

## AI configuration

Copy `backend/.env.example` to `backend/.env`:

```env
AI_PROVIDER=deepseek
AI_BASE_URL=https://api.deepseek.com
AI_API_KEY=sk-...
AI_MODEL=deepseek-flash
AI_REASONING_EFFORT=high
```

- If the frontend leaves the API key empty, the server-side key is only reused when **provider and base URL are the same origin as the server config**.
- CORS allows only `http://127.0.0.1:5173` and `http://localhost:5173` by default; extra origins can be added with `CORS_ALLOW_ORIGINS`.
- The backend listens on `127.0.0.1:8000` only. Do not expose it to the public internet. `backend/.env` is git-ignored.

## Tests

```bash
cd backend && .venv/bin/python -m unittest discover -s tests -v
cd frontend && pnpm test && ./node_modules/.bin/tsc --noEmit && ./node_modules/.bin/vite build
```

CI runs on every push/PR via [GitHub Actions](.github/workflows/ci.yml): backend unittest + frontend tsc / Vitest / build.

## Project layout

```
backend/app/main.py             FastAPI routes (/api/plan is the main pipeline)
backend/app/models/schemas.py   Pydantic data contracts
backend/app/services/           ai_service / cad_compiler / cam_engine / post_processor
                                gcode_linter / step_parser / engraving / cadquery_export
backend/tests/                  unittest regression tests
frontend/src/App.tsx            app state, undo/redo, debounced plan recompute
frontend/src/components/        5-step wizard, 3D viewport, 2D sketch, tool dialog ...
frontend/src/utils/             material removal simulation, sketch geometry, bevels, 3D tools
docs/                           screenshots, architecture notes
```

## Documentation

- [AI control architecture](docs/AI_ARCHITECTURE.md)
- [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Code of Conduct](CODE_OF_CONDUCT.md)

## License

Released under the [MIT License](LICENSE).
