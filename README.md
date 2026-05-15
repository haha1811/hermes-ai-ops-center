# Hermes AI Ops Center

Anime AI Operations Center and AI team simulation dashboard for Hermes Kanban agents.

This project turns Hermes Kanban agent activity into a lightweight, read-only, game-like command center UI:

- AI Agent Team Simulation
- AI Operations Center
- Virtual AI squad base
- Lightweight 2.5D gamified interaction world
- Anime / neon / hologram-inspired HUD

The goal is not a traditional BI dashboard. It is a visual world model for a Hermes AI Team command center.

## Current status

Phase 1 is implemented:

- Unified Anime AI Ops Center visual language
- Glassmorphism HUD panels
- Neon task wall foundation
- Scene depth, floor grid, floating cards, and depth shadows
- Basic Agent breathing/status animation
- Read-only Kanban state rendering
- Safer `/api/state` output with reduced exposure of internal paths/raw task data
- CORS no longer defaults to wildcard `*`

## Repository contents

```text
.
├── app.py                         # Read-only local dashboard backend
├── index.html                     # Single-page UI
├── personas/                      # Agent persona presentation cards
├── scenes/                        # Scene layout cards
└── OPS_PHASE1_PERFORMANCE_REVIEW.md
```

## Run locally

From this repository:

```bash
python3 app.py
```

Optional host/port override:

```bash
TEAM_DASHBOARD_HOST=127.0.0.1 TEAM_DASHBOARD_PORT=8787 python3 app.py
```

Then open:

```text
http://127.0.0.1:8787/
```

## Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `TEAM_DASHBOARD_HOST` | `0.0.0.0` | Bind host |
| `TEAM_DASHBOARD_PORT` | `8787` | Bind port |
| `TEAM_DASHBOARD_ALLOWED_ORIGINS` | unset | Comma-separated allowed CORS origins. If unset, no wildcard CORS is emitted. |
| `TEAM_DASHBOARD_DEBUG_PATHS` | unset / off | If enabled, may expose debug path info. Keep off for normal use. |

## Safety model

- The dashboard is intended to be read-only.
- Demo/tour mode is visual-only and must not write Kanban state.
- Do not commit credentials, `.env`, SQLite databases, logs, tokens, or private keys.
- Keep public deployments behind an explicitly reviewed reverse proxy/security boundary.

## Verification checklist

```bash
python3 -m py_compile app.py
python3 - <<'PY'
from pathlib import Path
import re
s = Path('index.html').read_text(encoding='utf-8')
m = re.search(r'<script>([\s\S]*)</script>', s)
assert m, 'inline script not found'
Path('/tmp/hermes_ai_ops_center_inline.js').write_text(m.group(1), encoding='utf-8')
print('/tmp/hermes_ai_ops_center_inline.js')
PY
node --check /tmp/hermes_ai_ops_center_inline.js
```

Runtime smoke:

```bash
TEAM_DASHBOARD_HOST=127.0.0.1 TEAM_DASHBOARD_PORT=8787 python3 app.py
curl -i http://127.0.0.1:8787/api/health
curl -s http://127.0.0.1:8787/api/state | python3 -m json.tool | head
```

## Roadmap

### Phase 1: visual foundation

Done:

- Visual style unification
- Shadow/depth/floor treatment
- Glassmorphism HUD
- Agent breathing/status animation foundation
- Security hardening for API state output

### Phase 2: dynamic scenes

Planned:

- Floating clouds
- Water ripples
- Fire flicker
- Office hologram
- Neon light beams
- Screen flicker
- Server breathing lights

### Phase 3: command task wall

Planned:

- Rich TODO / RUNNING / REVIEW / BLOCKED / DONE task wall
- World events
- Real-time notifications
- Hover/focus expanded task cards

### Phase 4: full AI Team Simulation

Planned:

- Agent role stations
- RTS-like squad base flow
- World events and ambient team behavior
- Stronger 2.5D interaction model

## License

MIT is recommended, but no license file has been added yet.
