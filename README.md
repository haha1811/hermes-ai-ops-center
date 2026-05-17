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

Phase 2 is now implemented as a presentation-only visual/interaction layer:

- Hologram capacity/signal overlays for the Team Capacity / mission wall area
- Outdoor ambient motion: subtle cloud wisps, water shimmer/ripple, and campfire ember/flicker treatment
- Office ambient motion: server rack breathing lights, terminal glow/flicker, and weak busy/idle visual linkage from sanitized dashboard summary counts
- Role-specific agent station badges/props for orchestrator, researcher, coder, reviewer, and ops
- Mission wall hover/focus expansion with sanitized task IDs/assignees/ages only; no raw task bodies/results/errors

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

## Scene layer / mode model

The browser keeps the old prototype world as fallback, but switches the scene root (`#sceneStage`) to `data-scene-mode="cinematic"` after a safe `/api/assets` background image successfully loads.

- `background-layer`: official scene background via `--asset-scene-bg`, or CSS fallback background when no asset is available.
- `environment-layer` / `props-layer` with `fallback-layer`: CSS mountains, clouds, river/lake, tree, office floor/path/zones/desks/whiteboard/rack/screens. Hidden in cinematic mode.
- `agent-layer`: team actors/personas. Always retained.
- `effects-layer`: official foreground/hologram/runtime effects. CSS ambient fallback effects are marked `fallback-layer` and hidden in cinematic mode.
- `hud-layer`: mission wall and capacity HUD. Always retained.

Allowed modes are `fallback`, `hybrid`, and `cinematic`; the current implementation auto-selects `cinematic` only after a URL-relative `/assets/...` scene background has loaded, otherwise it stays in `fallback`.

## Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `TEAM_DASHBOARD_HOST` | `0.0.0.0` | Bind host |
| `TEAM_DASHBOARD_PORT` | `8787` | Bind port |
| `TEAM_DASHBOARD_ALLOWED_ORIGINS` | unset | Comma-separated allowed CORS origins. If unset, no wildcard CORS is emitted. |
| `TEAM_DASHBOARD_DEBUG_PATHS` | unset / off | If enabled, may expose debug path info. Keep off for normal use. |

## Read-only APIs

- `/api/state` returns the full sanitized dashboard snapshot, including `team`.
- `/api/team` returns the Phase 1 Team State API only: roles, profile mapping, state (`idle`, `thinking`, `running`, `blocked`, `reviewing`, `waiting`, `done`), current sanitized task, dialogue line, pose, and last update.
- `/api/noc`, `/api/recovery`, `/api/assets`, and `/api/health` remain read-only helper endpoints.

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
m = re.search(r'<script>([\s\S]*?)</script>', s)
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
