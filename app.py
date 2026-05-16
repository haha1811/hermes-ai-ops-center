#!/usr/bin/env python3
"""Standalone LAN-only read-only dashboard for the 小哈 team.

No writes to Hermes/Kanban state. Serves:
  /              static pixel-idle dashboard
  /api/state     JSON snapshot from Hermes profiles + Kanban DB
  /api/health    lightweight health
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import sqlite3
import subprocess
import time
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

APP_DIR = Path(__file__).resolve().parent
INDEX_PATH = APP_DIR / "index.html"
ASSET_LOADER_PATH = APP_DIR / "asset-loader.js"
PERSONA_DIR = APP_DIR / "personas"
SCENE_DIR = APP_DIR / "scenes"
ASSET_DIR = APP_DIR / "assets"
ASSET_CATEGORIES = ("scenes", "agents", "effects", "ui", "hologram")
ASSET_EXTENSIONS = {".png", ".svg", ".webp", ".jpg", ".jpeg", ".gif"}
WATCHDOG_STATE_PATH = Path(os.environ.get("TEAM_DASHBOARD_WATCHDOG_STATE", str(APP_DIR / "watchdog" / "state.json"))).expanduser()
LONG_RUNNING_THRESHOLD_SECONDS = int(os.environ.get("TEAM_DASHBOARD_LONG_RUNNING_SECONDS", "3600"))

TEAM = ["main_hermes", "orchestrator", "researcher", "coder", "reviewer", "ops"]
DEBUG_PATHS = os.environ.get("TEAM_DASHBOARD_DEBUG_PATHS", "").strip().lower() in {"1", "true", "yes", "on"}
ALLOWED_ORIGINS = {
    origin.strip()
    for origin in os.environ.get("TEAM_DASHBOARD_ALLOWED_ORIGINS", "").split(",")
    if origin.strip()
}
PROFILE_BY_ROLE = {
    "main_hermes": "default",
    "orchestrator": "orchestrator",
    "researcher": "researcher",
    "coder": "coder",
    "reviewer": "reviewer",
    "ops": "ops",
}

DEFAULT_TASK_WEIGHT = 20
DEFAULT_TASK_RISK = "normal"
CAPACITY_PROFILES = {
    "default": {
        "role": "generalist",
        "max_parallel_tasks": 1,
        "max_active_weight": 40,
        "reserved_capacity": 0,
        "accepted_roles": ["orchestrator", "researcher", "coder", "reviewer", "ops", "generalist"],
        "status": "available",
    },
    "orchestrator": {
        "role": "orchestrator",
        "max_parallel_tasks": 2,
        "max_active_weight": 80,
        "reserved_capacity": 0,
        "accepted_roles": ["orchestrator"],
        "status": "available",
    },
    "researcher": {
        "role": "researcher",
        "max_parallel_tasks": 2,
        "max_active_weight": 80,
        "reserved_capacity": 0,
        "accepted_roles": ["researcher"],
        "status": "available",
    },
    "coder": {
        "role": "coder",
        "max_parallel_tasks": 1,
        "max_active_weight": 100,
        "reserved_capacity": 0,
        "accepted_roles": ["coder"],
        "status": "available",
    },
    "reviewer": {
        "role": "reviewer",
        "max_parallel_tasks": 3,
        "max_active_weight": 60,
        "reserved_capacity": 0,
        "accepted_roles": ["reviewer"],
        "status": "available",
    },
    "ops": {
        "role": "ops",
        "max_parallel_tasks": 1,
        "max_active_weight": 60,
        "reserved_capacity": 20,
        "accepted_roles": ["ops"],
        "status": "available",
    },
}

SENSITIVE_STATE_KEYS = {"body", "result", "error", "payload"}
PATH_LIKE_PATTERNS = (
    re.compile(r"/(?:mnt|home)/[^\s\"'<>|,)}\\]+"),
    re.compile(r"\blocal/team_dashboard[^\s\"'<>|,)}\\]*"),
    re.compile(r"\bhermes-webui[^\s\"'<>|,)}\\]*"),
)

STATIONS = {
    "main_hermes": "小狐狸指揮台",
    "orchestrator": "任務卡片櫃",
    "researcher": "菇菇資料花園",
    "coder": "豆芽工坊",
    "reviewer": "貓耳檢查哨",
    "ops": "LAN 機櫃巡邏區",
}

ACTION_BY_MOOD = {
    "working": "忙碌採集中",
    "blocked": "卡關等班長",
    "queued": "排隊等派工",
    "done": "剛收工發光",
    "offline": "角色未上線",
    "idle": "放置待命中",
}

ACTION_BY_STATE = {
    "offline": "角色未上線",
    "idle": "沙發放置待命",
    "ready": "待命區等派工",
    "meeting": "同步任務卡",
    "working": "工作站執行中",
    "blocked": "白板卡關求救",
    "celebrating": "完成區收工發光",
}

PERSONAS: dict[str, dict[str, Any]] = {
    "main_hermes": {
        "display_name": "小哈",
        "archetype": "LAN 守望小管家 / 放置遊戲助手",
        "emoji": "🦊",
        "sprite": "foxbot",
        "look": "圓滾滾 16-bit 像素小狐狸機器人，短耳朵像 Wi‑Fi 天線，胸口有發光 H 徽章。",
        "colors": ["#F8E7C8", "#F59E0B", "#67E8F9", "#86EFAC", "#1E293B"],
        "idle_animation": "尾巴輕晃、Wi‑Fi 耳朵點點閃、H 徽章呼吸發光。",
        "working_animation": "打開小終端面板敲鍵盤，工具包冒出小齒輪與像素星星。",
        "status_line": "小哈正在 LAN 裡安靜巡邏，資料只讀、安全展示中。",
    },
    "orchestrator": {
        "display_name": "像素班長小哈",
        "archetype": "可愛放置遊戲公會長 / 任務指揮官",
        "emoji": "🎮",
        "sprite": "captain",
        "look": "戴貓耳耳機與小指揮帽，披短斗篷，手拿迷你 Kanban 看板。",
        "colors": ["#FFF7D6", "#7DD3A8", "#FFB7C5", "#22304F", "#FBBF24"],
        "idle_animation": "原地微彈跳，三張小卡片慢慢浮起再收回。",
        "working_animation": "揮動指揮棒，把任務小卡拖到不同 lane。",
        "status_line": "只讀觀察、拆工派卡、可愛但不越權。",
    },
    "researcher": {
        "display_name": "小哈菇菇偵察員",
        "archetype": "資料採集小精靈",
        "emoji": "🍄",
        "sprite": "mushroom",
        "look": "小小蘑菇帽、圓眼睛、斜背迷你筆記包，手拿發光放大鏡。",
        "colors": ["#FFF1D6", "#E85D75", "#7DD3A8", "#243447", "#FFE66D"],
        "idle_animation": "蘑菇帽輕彈，放大鏡閃一顆小星星。",
        "working_animation": "翻開像素筆記本，旁邊浮出資料方塊，放大鏡掃描線左右移動。",
        "status_line": "在 LAN 小花園裡安靜巡邏，幫大家整理可讀資訊。",
    },
    "coder": {
        "display_name": "小哈豆芽工匠",
        "archetype": "像素放置工坊工程師",
        "emoji": "🛠️",
        "sprite": "builder",
        "look": "倉鼠耳小工匠，戴迷你護目鏡與藍色連帽披風，手拿發光扳手。",
        "colors": ["#F7DFA6", "#7CC7FF", "#8EF0C4", "#B9783A", "#FFE66D"],
        "idle_animation": "尾巴輕晃，工具包冒出一顆像素星星。",
        "working_animation": "敲打發光扳手，0/1 方塊組成小型網頁面板。",
        "status_line": "正在安靜打磨 LAN 只讀動態頁面。",
    },
    "reviewer": {
        "display_name": "像素檢查員小哈",
        "archetype": "放置工坊貓耳審稿守門員",
        "emoji": "🔍",
        "sprite": "inspector",
        "look": "貓耳圓臉、半透明護目鏡、深藍短斗篷，身旁漂浮打勾清單。",
        "colors": ["#1E2A5A", "#FFF2CC", "#7EE6A8", "#FFB347", "#8A93A6"],
        "idle_animation": "貓耳輕抖，清單浮標上下漂浮，放大鏡柔光掃描。",
        "working_animation": "快速翻清單，通過時冒出薄荷綠星星；阻塞時閃橘光。",
        "status_line": "巡邏正確性、範圍、驗證與可回復性。",
    },
    "ops": {
        "display_name": "小哈值班貓",
        "archetype": "LAN 守門放置系統貓",
        "emoji": "🐈‍⬛",
        "sprite": "ops-cat",
        "look": "32x32 小黑貓工程師，戴安全帽與護目鏡，尾巴末端像網路狀態燈。",
        "colors": ["#1E1E2E", "#89DCEB", "#A6E3A1", "#F9E2AF", "#F38BA8"],
        "idle_animation": "尾巴每 2 秒擺動，機櫃小燈慢速閃爍，偶爾冒出 Z 像素。",
        "working_animation": "敲小鍵盤，尾巴狀態燈快速閃爍，浮出小封包與勾勾圖示。",
        "status_line": "LAN-only patrol: read-only, calm, verified.",
    },
}


def load_persona_card(role: str) -> dict[str, Any]:
    """Load a per-role persona JSON card, falling back to built-in defaults.

    The dashboard is still read-only for Hermes/Kanban state; these JSON cards
    are local presentation files. They are re-read on every /api/state request
    so edits appear in the browser on the next 5-second poll without restarting.
    """
    card = dict(PERSONAS.get(role, {}))
    path = PERSONA_DIR / f"{role}.json"
    source = "built-in"
    issue = None
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key, value in raw.items():
                    if key in {"schema_version", "custom_note"}:
                        continue
                    if value is not None:
                        card[key] = value
                source = "json"
            else:
                issue = "persona card root is not an object"
        except Exception as exc:
            issue = str(exc)
    card.setdefault("role", role)
    card.setdefault("profile", PROFILE_BY_ROLE.get(role))
    card.setdefault("station", STATIONS.get(role, "小隊營地"))
    card.setdefault("mood_line", card.get("status_line", ""))
    card["persona_source"] = source
    if issue:
        card["persona_issue"] = issue
    if DEBUG_PATHS:
        card["debug"] = {"persona_file": str(path)}
    return card


DEFAULT_SCENE: dict[str, Any] = {
    "schema_version": "1.0",
    "id": "office",
    "name": "辦公室協作基地",
    "title": "辦公室協作基地",
    "subtitle": "角色會依任務狀態在辦公室中走到工作桌、會議桌、白板或沙發。",
    "legend": "● 工作中　● 開會討論　● 卡關求救　● 放置待命",
    "theme": "pixel-office",
    "canvas": {"width": 1280, "height": 720},
    "default_scene": "office",
    "available_scenes": ["outdoor", "office"],
    "zones": {
        "idle": {"label": "草地營火", "default_action": "在營火旁待命補魔"},
        "work": {"label": "溪邊工作台", "default_action": "在溪邊專注工作"},
        "meeting": {"label": "大樹會議區", "default_action": "在大樹下開會討論"},
        "blocked": {"label": "山路告示牌", "default_action": "站在告示牌前冒問號"},
    },
    "role_slots": {
        "main_hermes": {"idle": [50, 58], "ready": [42, 65], "working": [50, 52], "meeting": [48, 55], "blocked": [82, 43], "done": [70, 68]},
        "orchestrator": {"idle": [37, 66], "ready": [34, 70], "working": [38, 61], "meeting": [55, 56], "blocked": [78, 45], "done": [72, 72]},
        "researcher": {"idle": [18, 72], "ready": [25, 73], "working": [48, 68], "meeting": [62, 56], "blocked": [75, 45], "done": [76, 70]},
        "coder": {"idle": [31, 74], "ready": [31, 73], "working": [39, 70], "meeting": [44, 58], "blocked": [79, 47], "done": [80, 73]},
        "reviewer": {"idle": [66, 72], "ready": [39, 73], "working": [60, 68], "meeting": [58, 58], "blocked": [83, 47], "done": [84, 70]},
        "ops": {"idle": [84, 67], "ready": [47, 72], "working": [82, 51], "meeting": [64, 59], "blocked": [86, 43], "done": [88, 63]}
    },
    "props": [
        {"id": "cloud-a", "type": "cloud", "x": 12, "y": 12},
        {"id": "cloud-b", "type": "cloud", "x": 68, "y": 20},
        {"id": "mountains", "type": "mountains"},
        {"id": "river", "type": "river"},
        {"id": "campfire", "type": "campfire", "x": 24, "y": 78},
        {"id": "tree", "type": "tree", "x": 68, "y": 55},
    ],
}


def load_scene_card(scene_id: str | None = None) -> dict[str, Any]:
    """Load a scene JSON card with built-in fallback.

    Scene cards are presentation-only and re-read on every /api/state request.
    They never write to Hermes/Kanban state.
    """
    requested = (scene_id or os.environ.get("TEAM_DASHBOARD_SCENE") or "office").strip() or "office"
    path = SCENE_DIR / f"{requested}.json"
    card = json.loads(json.dumps(DEFAULT_SCENE, ensure_ascii=False))
    source = "built-in"
    issue = None
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                card.update({k: v for k, v in raw.items() if k != "custom_note" and v is not None})
                source = "json"
            else:
                issue = "scene card root is not an object"
        except Exception as exc:
            issue = str(exc)
    else:
        # Try built-in/default office card if the requested scene file is absent.
        fallback = SCENE_DIR / "office.json"
        if requested != "office" and fallback.exists():
            try:
                raw = json.loads(fallback.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    card.update({k: v for k, v in raw.items() if k != "custom_note" and v is not None})
                    source = "json"
            except Exception as exc:
                issue = str(exc)
    card.setdefault("id", requested)
    card.setdefault("name", card.get("title", requested))
    card.setdefault("title", card.get("name", requested))
    card.setdefault("available_scenes", ["outdoor", "office"])
    card["scene_source"] = source
    if issue:
        card["scene_issue"] = issue
    if DEBUG_PATHS:
        card["debug"] = {"scene_file": str(path), "scenes_folder": str(SCENE_DIR)}
    return card


def load_scene_catalog(primary: dict[str, Any]) -> dict[str, Any]:
    catalog: dict[str, Any] = {}
    for scene_id in primary.get("available_scenes", ["outdoor", "office"]):
        if isinstance(scene_id, str):
            card = load_scene_card(scene_id)
            card.pop("_dynamic_members", None)
            catalog[scene_id] = card
    if primary.get("id"):
        catalog[str(primary["id"])] = primary
    return catalog


def safe_asset_path(url_path: str) -> Path | None:
    """Resolve /assets/... to a file under ASSET_DIR without leaking paths."""
    if not url_path.startswith("/assets/"):
        return None
    rel = unquote(url_path.removeprefix("/assets/")).strip("/")
    if not rel or "\x00" in rel:
        return None
    candidate = (ASSET_DIR / rel).resolve()
    try:
        candidate.relative_to(ASSET_DIR.resolve())
    except ValueError:
        return None
    if candidate.is_file() and candidate.suffix.lower() in ASSET_EXTENSIONS:
        return candidate
    return None


def asset_catalog() -> dict[str, Any]:
    """Return public asset metadata for the browser-side replacement loader.

    The catalog intentionally exposes only URL-relative paths, never local
    filesystem paths. Dropping a supported image/GIF/SVG into assets/<category>/
    is enough for the frontend loader to pick it up on the next refresh/poll.
    """
    categories: dict[str, list[dict[str, Any]]] = {category: [] for category in ASSET_CATEGORIES}
    for category in ASSET_CATEGORIES:
        root = ASSET_DIR / category
        if not root.exists():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in ASSET_EXTENSIONS:
                continue
            rel = path.relative_to(ASSET_DIR).as_posix()
            categories[category].append(
                {
                    "category": category,
                    "name": path.name,
                    "stem": path.stem,
                    "ext": path.suffix.lower(),
                    "url": f"/assets/{rel}",
                }
            )
    return {
        "schema_version": "1.0",
        "generated_at": now_iso(),
        "read_only": True,
        "version": "0.7",
        "categories": categories,
        "naming": {
            "agents": "agent-{role}-{state}.{png|gif|svg|webp}",
            "scenes": "scene-{scene_id}-{background|foreground}.{png|svg|webp|gif}",
            "effects": "effect-{state}-{variant}.{png|gif|svg|webp}",
            "ui": "ui-{target}-{variant}.{png|svg|webp}",
            "hologram": "hologram-{target}-{variant}.{png|gif|svg|webp}",
        },
    }


def action_state_for(member: dict[str, Any], scene: dict[str, Any]) -> tuple[str, str]:
    mood = member.get("mood", "idle")
    task = member.get("active_task") if isinstance(member.get("active_task"), dict) else None
    kanban_status = (task.get("status") if task else member.get("kanban_status")) or ""
    running = sum(1 for m in scene.get("_dynamic_members", []) if m.get("mood") == "working")
    blocked = sum(1 for m in scene.get("_dynamic_members", []) if m.get("mood") == "blocked")
    role = member.get("role", "")

    # Real Kanban state is the primary driver.  Keep "meeting" only as a
    # coordinator pose when real board pressure exists; ready/todo/triage now
    # map to a distinct dispatch-waiting lane instead of looking like meetings.
    if mood == "offline":
        state = "offline"
    elif kanban_status == "blocked" or mood == "blocked":
        state = "blocked"
    elif kanban_status == "done" or mood == "done":
        state = "celebrating"
    elif kanban_status == "running" or mood == "working":
        state = "working"
    elif kanban_status in {"ready", "todo", "triage"} or mood == "queued":
        state = "ready"
    elif role in {"main_hermes", "orchestrator"} and (running >= 1 or blocked >= 1):
        state = "meeting"
    else:
        state = "idle"
    labels = {
        "offline": "角色未上線，半透明睡眠待命",
        "blocked": "Kanban blocked：白板卡關、冒問號等班長",
        "celebrating": "Kanban done：完成區跳一下並冒出星星",
        "working": member.get("working_animation") or "Kanban running：工作站專注執行",
        "ready": "Kanban ready：待命區等派工，不寫入任務板",
        "meeting": "協調同步：圍桌/大樹下同步任務卡",
        "idle": member.get("idle_animation") or "待命補魔：呼吸、晃尾巴、看雲",
    }
    return state, labels.get(state, ACTION_BY_STATE.get(state, ACTION_BY_MOOD.get(mood, "放置待命中")))


def apply_scene_pose(member: dict[str, Any], scene: dict[str, Any]) -> None:
    action_state, action_label = action_state_for(member, scene)
    role = member.get("role", "")
    slots = scene.get("role_slots", {}) if isinstance(scene.get("role_slots"), dict) else {}
    role_slots = slots.get(role, {}) if isinstance(slots.get(role), dict) else {}
    mood = member.get("mood", "idle")
    slot_key = action_state
    if action_state == "celebrating":
        slot_key = "done"
    pos = role_slots.get(slot_key) or role_slots.get(mood) or role_slots.get("idle") or [50, 60]
    if not isinstance(pos, list) or len(pos) < 2:
        pos = [50, 60]
    zone_by_state = {
        "offline": "idle",
        "idle": "idle",
        "ready": "idle",
        "meeting": "meeting",
        "working": "work",
        "blocked": "blocked",
        "celebrating": "done",
    }
    anim_by_state = {
        "offline": "sleep",
        "idle": "breathe",
        "ready": "waiting",
        "meeting": "talking",
        "working": "working",
        "blocked": "question",
        "celebrating": "sparkle",
    }
    member["action_state"] = action_state
    member["action_label"] = action_label
    member["scene_pose"] = {
        "x": float(pos[0]),
        "y": float(pos[1]),
        "zone": zone_by_state.get(action_state, "idle"),
        "animation": anim_by_state.get(action_state, "breathe"),
        "layer": 3,
    }

def hermes_root() -> Path:
    raw = os.environ.get("HERMES_HOME", "").strip()
    if raw:
        p = Path(raw).expanduser()
        # If a profile home is passed, collapse to shared root.
        if p.parent.name == "profiles":
            return p.parent.parent
        return p
    return Path.home() / ".hermes"


def kanban_db_path(root: Path) -> Path:
    explicit = os.environ.get("HERMES_KANBAN_DB", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    # Prefer the user's normal Hermes home when present; this host keeps the
    # same board mirrored at /mnt/ssd/hermes too, but ~/.hermes is what CLI uses.
    home_db = Path.home() / ".hermes" / "kanban.db"
    if home_db.exists():
        return home_db
    return root / "kanban.db"


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def ts_label(ts: int | None) -> str:
    if not ts:
        return "—"
    return datetime.fromtimestamp(int(ts)).astimezone().strftime("%m/%d %H:%M:%S")


def age_seconds(ts: int | None) -> int | None:
    if not ts:
        return None
    return max(0, int(time.time()) - int(ts))


def short_age(ts: int | None) -> str:
    age = age_seconds(ts)
    if age is None:
        return "—"
    if age < 60:
        return f"{age}s"
    if age < 3600:
        return f"{age // 60}m"
    if age < 86400:
        return f"{age // 3600}h"
    return f"{age // 86400}d"


def redact_state_text(value: str) -> str:
    """Remove local path-like substrings before JSON leaves /api/state."""
    redacted = value
    for pattern in PATH_LIKE_PATTERNS:
        redacted = pattern.sub("[redacted-path]", redacted)
    return redacted


def sanitize_state(value: Any) -> Any:
    """Recursively remove sensitive keys and redact local path strings."""
    if isinstance(value, dict):
        return {
            key: sanitize_state(item)
            for key, item in value.items()
            if str(key).lower() not in SENSITIVE_STATE_KEYS
        }
    if isinstance(value, list):
        return [sanitize_state(item) for item in value]
    if isinstance(value, str):
        return redact_state_text(value)
    return value


def profile_dirs(root: Path) -> set[str]:
    names = {"default"}
    p = root / "profiles"
    if p.exists():
        names |= {x.name for x in p.iterdir() if x.is_dir()}
    # Also account for the canonical ~/.hermes path when service HERMES_HOME differs.
    hp = Path.home() / ".hermes" / "profiles"
    if hp.exists():
        names |= {x.name for x in hp.iterdir() if x.is_dir()}
    return names


def safe_rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    except sqlite3.Error:
        return []


def table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    except sqlite3.Error:
        return set()


def _select_col(columns: set[str], name: str, fallback: str) -> str:
    return name if name in columns else f"{fallback} AS {name}"


def _unfinished_parent_counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = safe_rows(
        conn,
        """
        SELECT l.child_id, COUNT(*) AS unfinished_parent_count
        FROM task_links l
        JOIN tasks p ON p.id = l.parent_id
        WHERE p.status != 'done'
        GROUP BY l.child_id
        """,
    )
    return {str(r["child_id"]): int(r.get("unfinished_parent_count") or 0) for r in rows}


def _capacity_state(task: dict[str, Any], unfinished_parent_count: int = 0) -> dict[str, Any]:
    weight = int(task.get("weight") or DEFAULT_TASK_WEIGHT)
    review_required = bool(task.get("review_required"))
    role_required = str(task.get("role_required") or "").strip().lower()
    status = str(task.get("status") or "")
    state = {
        "class": "queued",
        "active_weight": 0,
        "queued_weight": 0,
        "blocked_weight": 0,
        "review_queue_weight": 0,
        "unfinished_parent_count": unfinished_parent_count,
        "overload_flag": False,
    }
    if status in {"done", "archived"}:
        state["class"] = "done"
    elif status == "running":
        state.update({"class": "running", "active_weight": weight})
        if review_required or role_required == "reviewer":
            state["review_queue_weight"] = weight
    elif unfinished_parent_count > 0 and status in {"todo", "triage"}:
        state.update({"class": "blocked-dependency", "blocked_weight": weight})
    elif status == "blocked":
        if review_required or role_required == "reviewer":
            state.update({"class": "review-waiting", "active_weight": max(1, round(weight * 0.2)), "blocked_weight": weight, "review_queue_weight": weight})
        else:
            state.update({"class": "blocked-human", "active_weight": max(1, round(weight * 0.2)), "blocked_weight": weight})
    else:
        state.update({"class": "queued", "queued_weight": weight})
        if review_required or role_required == "reviewer":
            state["review_queue_weight"] = weight
    return state


def compute_capacity(tasks: list[dict[str, Any]], profiles: set[str]) -> dict[str, Any]:
    profile_names = sorted(set(CAPACITY_PROFILES) | set(profiles) | {str(t.get("assignee")) for t in tasks if t.get("assignee")})
    profile_loads: dict[str, dict[str, Any]] = {}
    for profile in profile_names:
        defaults = CAPACITY_PROFILES.get(profile, CAPACITY_PROFILES["default"])
        profile_loads[profile] = {
            "profile": profile,
            "role": defaults.get("role") or profile,
            "accepted_roles": list(defaults.get("accepted_roles") or []),
            "configured_status": defaults.get("status", "available"),
            "max_parallel_tasks": int(defaults.get("max_parallel_tasks", 1)),
            "max_active_weight": int(defaults.get("max_active_weight", 40)),
            "reserved_capacity": int(defaults.get("reserved_capacity", 0)),
            "current_load": 0,
            "running_count": 0,
            "task_count": 0,
            "open_task_count": 0,
            "queued_weight": 0,
            "blocked_weight": 0,
            "review_queue_weight": 0,
            "available_capacity": 0,
            "parallel_available": 0,
            "computed_status": "available",
        }
    task_states = {}
    for task in tasks:
        state = _capacity_state(task, int(task.get("unfinished_parent_count") or 0))
        task_states[str(task.get("id"))] = state
        task["capacity"] = state
        task["capacity_class"] = state["class"]
        task["active_weight"] = state["active_weight"]
        task["blocked_weight"] = state["blocked_weight"]
        task["review_queue_weight"] = state["review_queue_weight"]
        task["dependency_count"] = state["unfinished_parent_count"]
        assignee = task.get("assignee")
        if assignee not in profile_loads:
            continue
        p = profile_loads[assignee]
        p["task_count"] += 1
        if task.get("status") not in {"done", "archived"}:
            p["open_task_count"] += 1
        p["current_load"] += state["active_weight"]
        p["queued_weight"] += state["queued_weight"]
        p["blocked_weight"] += state["blocked_weight"]
        p["review_queue_weight"] += state["review_queue_weight"]
        if task.get("status") == "running":
            p["running_count"] += 1
    role_loads: dict[str, dict[str, Any]] = {}
    for profile, p in profile_loads.items():
        if p["configured_status"] == "offline":
            p.update({"available_capacity": 0, "parallel_available": 0, "computed_status": "offline"})
        else:
            p["available_capacity"] = max(0, p["max_active_weight"] - p["reserved_capacity"] - p["current_load"])
            p["parallel_available"] = max(0, p["max_parallel_tasks"] - p["running_count"])
            if p["current_load"] > p["max_active_weight"] or p["running_count"] > p["max_parallel_tasks"]:
                p["computed_status"] = "overloaded"
            elif p["available_capacity"] == 0 or p["parallel_available"] == 0:
                p["computed_status"] = "busy"
            else:
                p["computed_status"] = "available"
        role = p["role"] or profile
        role_loads.setdefault(role, {"role": role, "available_capacity": 0, "parallel_available": 0, "profiles": []})
        if p["computed_status"] != "offline":
            role_loads[role]["available_capacity"] += p["available_capacity"]
            role_loads[role]["parallel_available"] += p["parallel_available"]
        role_loads[role]["profiles"].append(profile)
        for accepted in p.get("accepted_roles") or []:
            role_loads.setdefault(accepted, {"role": accepted, "available_capacity": 0, "parallel_available": 0, "profiles": []})
            if p["computed_status"] != "offline":
                role_loads[accepted]["available_capacity"] += p["available_capacity"]
                role_loads[accepted]["parallel_available"] += p["parallel_available"]
            if profile not in role_loads[accepted]["profiles"]:
                role_loads[accepted]["profiles"].append(profile)
    reviewer = role_loads.get("reviewer", {"available_capacity": 0, "parallel_available": 0, "profiles": []})
    review_queue_weight = sum(s["review_queue_weight"] for s in task_states.values())
    review_queue_count = sum(1 for s in task_states.values() if s["review_queue_weight"] > 0)
    reviewer_bottleneck = {
        "review_queue_weight": review_queue_weight,
        "review_queue_count": review_queue_count,
        "reviewer_available_capacity": reviewer.get("available_capacity", 0),
        "reviewer_parallel_available": reviewer.get("parallel_available", 0),
        "is_bottleneck": review_queue_weight > reviewer.get("available_capacity", 0) or review_queue_count > reviewer.get("parallel_available", 0),
    }
    capacity_summary = {
        "team_current_load": sum(p["current_load"] for p in profile_loads.values()),
        "team_max_active_weight": sum(p["max_active_weight"] for p in profile_loads.values() if p["computed_status"] != "offline"),
        "team_available_capacity": sum(p["available_capacity"] for p in profile_loads.values()),
        "team_running_count": sum(p["running_count"] for p in profile_loads.values()),
        "blocked_task_count": sum(1 for s in task_states.values() if s["blocked_weight"] > 0),
        "blocked_weight": sum(s["blocked_weight"] for s in task_states.values()),
        "queued_weight": sum(s["queued_weight"] for s in task_states.values()),
        "review_queue_weight": review_queue_weight,
        "overloaded_profile_count": sum(1 for p in profile_loads.values() if p["computed_status"] == "overloaded"),
        "bottleneck_role": "reviewer" if reviewer_bottleneck["is_bottleneck"] else None,
    }
    for task in tasks:
        assignee = task.get("assignee")
        load = profile_loads.get(assignee) if assignee else None
        task["overload_flag"] = bool(load and load.get("computed_status") == "overloaded")
        if task.get("capacity"):
            task["capacity"]["overload_flag"] = task["overload_flag"]
    return {
        "summary": capacity_summary,
        "profile_loads": profile_loads,
        "role_loads": role_loads,
        "reviewer_bottleneck": reviewer_bottleneck,
        "task_states": task_states,
    }


def load_board(db_path: Path) -> dict[str, Any]:
    empty = {"tasks": [], "runs": [], "events": [], "counts": {}, "db_exists": db_path.exists()}
    if DEBUG_PATHS:
        empty["debug"] = {"kanban_db": str(db_path)}
    if not db_path.exists():
        return empty
    conn = sqlite3.connect(str(db_path), timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        task_cols = table_columns(conn, "tasks")
        select_cols = [
            "id", "title", "assignee", "status", "priority", "created_at", "started_at", "completed_at",
            _select_col(task_cols, "weight", str(DEFAULT_TASK_WEIGHT)),
            _select_col(task_cols, "risk", f"'{DEFAULT_TASK_RISK}'"),
            _select_col(task_cols, "role_required", "NULL"),
            _select_col(task_cols, "review_required", "0"),
            _select_col(task_cols, "max_runtime_seconds", "NULL"),
        ]
        tasks = safe_rows(
            conn,
            f"""
            SELECT {', '.join(select_cols)}
            FROM tasks
            WHERE status != 'archived'
            ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'blocked' THEN 1 WHEN 'ready' THEN 2
                                  WHEN 'todo' THEN 3 WHEN 'triage' THEN 4 WHEN 'done' THEN 5 ELSE 9 END,
                     priority DESC, created_at DESC
            LIMIT 80
            """,
        )
        unfinished_parent_counts = _unfinished_parent_counts(conn)
        runs = safe_rows(
            conn,
            """
            SELECT id,task_id,profile,status,started_at,ended_at,outcome,last_heartbeat_at
            FROM task_runs
            ORDER BY started_at DESC, id DESC
            LIMIT 80
            """,
        )
        events = safe_rows(
            conn,
            """
            SELECT id,task_id,run_id,kind,created_at
            FROM task_events
            ORDER BY id DESC
            LIMIT 30
            """,
        )
        counts = {}
        for r in safe_rows(conn, "SELECT COALESCE(assignee,'unassigned') assignee,status,COUNT(*) n FROM tasks WHERE status != 'archived' GROUP BY assignee,status"):
            counts.setdefault(r["assignee"], {})[r["status"]] = r["n"]
        for t in tasks:
            t["weight"] = int(t.get("weight") or DEFAULT_TASK_WEIGHT)
            t["risk"] = t.get("risk") or DEFAULT_TASK_RISK
            t["review_required"] = bool(t.get("review_required"))
            t["unfinished_parent_count"] = unfinished_parent_counts.get(str(t.get("id")), 0)
            t["created_label"] = ts_label(t.get("created_at"))
            t["started_label"] = ts_label(t.get("started_at"))
            t["completed_label"] = ts_label(t.get("completed_at"))
            t["age_seconds"] = age_seconds(t.get("created_at"))
            t["age_short"] = short_age(t.get("created_at"))
        for e in events:
            e["created_label"] = ts_label(e.get("created_at"))
            e["age_short"] = short_age(e.get("created_at"))
        board = {"tasks": tasks, "runs": runs, "events": events, "counts": counts, "db_exists": True}
        if DEBUG_PATHS:
            board["debug"] = {"kanban_db": str(db_path)}
        return board
    finally:
        conn.close()


def latest_run_summary(profile: str, runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    for run in runs:
        if (run.get("profile") or "") == profile:
            status = str(run.get("status") or "unknown")
            outcome = str(run.get("outcome") or "pending")
            task_id = str(run.get("task_id") or "")
            label = f"{profile} run {status}"
            if outcome and outcome != "pending":
                label = f"{label} / {outcome}"
            if task_id:
                label = f"{label} · {task_id}"
            return {
                "text": label,
                "status": run.get("status"),
                "outcome": run.get("outcome"),
                "task_id": run.get("task_id"),
                "age_short": short_age(run.get("ended_at") or run.get("started_at")),
            }
    return None


def status_for(role: str, tasks: list[dict[str, Any]], runs: list[dict[str, Any]], profiles: set[str]) -> dict[str, Any]:
    profile = PROFILE_BY_ROLE[role]
    role_tasks = [t for t in tasks if (t.get("assignee") or "") == profile]
    active = None
    for preferred in ("running", "blocked", "ready", "todo", "triage", "done"):
        active = next((t for t in role_tasks if t.get("status") == preferred), None)
        if active:
            break
    if profile not in profiles:
        mood, label = "offline", "未建立 profile"
    elif active and active.get("status") == "running":
        mood, label = "working", "工作中"
    elif active and active.get("status") == "blocked":
        mood, label = "blocked", "卡關等待"
    elif active and active.get("status") in {"ready", "todo", "triage"}:
        mood, label = "queued", "排程等待"
    elif active and active.get("status") == "done" and (age_seconds(active.get("completed_at")) or 10**9) < 3600:
        mood, label = "done", "剛完成"
    else:
        mood, label = "idle", "待命中"
    status_counts: dict[str, int] = {}
    for task in role_tasks:
        status = str(task.get("status") or "unknown")
        status_counts[status] = status_counts.get(status, 0) + 1
    kanban_status = str(active.get("status") or "") if active else "idle"
    return {
        "role": role,
        "profile": profile,
        "mood": mood,
        "status_label": label,
        "kanban_status": kanban_status,
        "kanban_assignee": active.get("assignee") if active else profile,
        "state_source": "kanban" if active else "profile",
        "task_status_counts": status_counts,
        "game_action": ACTION_BY_MOOD.get(mood, "放置待命中"),
        "recent_summary": latest_run_summary(profile, runs),
        "active_task": active,
        "task_count": len(role_tasks),
        "open_task_count": sum(1 for t in role_tasks if t.get("status") not in {"done", "archived"}),
    }


def service_hint() -> dict[str, Any]:
    try:
        out = subprocess.run(
            ["systemctl", "--user", "is-active", "hermes-gateway.service"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
        ).stdout.strip()
    except Exception:
        out = "unknown"
    return {"gateway": out or "unknown"}


def duration_label(seconds: int | None) -> str:
    if seconds is None:
        return "UNKNOWN"
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


def load_watchdog_state(path: Path | None = None) -> dict[str, Any] | None:
    """Read the optional local watchdog state without exposing raw paths/errors."""
    state_path = path or WATCHDOG_STATE_PATH
    try:
        if state_path.exists():
            raw = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return sanitize_state(raw)
    except Exception:
        return None
    return None


def _watchdog_signal_summary(watchdog: dict[str, Any] | None) -> list[dict[str, Any]]:
    signals = watchdog.get("signals", []) if isinstance(watchdog, dict) else []
    safe = []
    for signal in signals[:8] if isinstance(signals, list) else []:
        if not isinstance(signal, dict):
            continue
        safe.append({
            "code": str(signal.get("code") or "UNKNOWN"),
            "status": str(signal.get("status") or "UNKNOWN"),
            "message": redact_state_text(str(signal.get("message") or ""))[:180],
        })
    return safe


def build_noc_state(board: dict[str, Any], capacity: dict[str, Any], watchdog: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build a read-only NOC summary from sanitized Kanban/capacity/watchdog data.

    The payload deliberately avoids task body/result/error, local absolute paths,
    worker command lines, PIDs, and raw watchdog internals.
    """
    tasks = board.get("tasks", []) if isinstance(board.get("tasks"), list) else []
    lane_counts = {
        "todo": sum(1 for t in tasks if t.get("status") in {"todo", "ready", "triage"}),
        "running": sum(1 for t in tasks if t.get("status") == "running"),
        "blocked": sum(1 for t in tasks if t.get("status") == "blocked"),
        "done": sum(1 for t in tasks if t.get("status") == "done"),
    }
    queued_ages = [age_seconds(t.get("created_at")) for t in tasks if t.get("status") in {"todo", "ready", "triage"}]
    queued_ages = [age for age in queued_ages if age is not None]
    queue_latency_seconds = max(queued_ages) if queued_ages else None
    running_tasks = [t for t in tasks if t.get("status") == "running"]
    long_running = []
    for task in running_tasks:
        started = task.get("started_at") or task.get("created_at")
        age = age_seconds(started)
        max_runtime = int(task.get("max_runtime_seconds") or LONG_RUNNING_THRESHOLD_SECONDS)
        threshold = max_runtime if max_runtime > 0 else LONG_RUNNING_THRESHOLD_SECONDS
        if age is not None and age >= threshold:
            long_running.append({
                "id": str(task.get("id") or ""),
                "assignee": str(task.get("assignee") or "unassigned"),
                "age_seconds": age,
                "age_label": duration_label(age),
                "threshold_seconds": threshold,
                "threshold_label": duration_label(threshold),
            })
    long_running.sort(key=lambda item: item["age_seconds"], reverse=True)

    profile_loads = capacity.get("profile_loads", {}) if isinstance(capacity.get("profile_loads"), dict) else {}
    agent_health = []
    for name, load in sorted(profile_loads.items()):
        if not isinstance(load, dict):
            continue
        if name not in PROFILE_BY_ROLE.values() and name not in CAPACITY_PROFILES:
            continue
        agent_health.append({
            "profile": str(load.get("profile") or name),
            "role": str(load.get("role") or name),
            "status": str(load.get("computed_status") or load.get("configured_status") or "UNKNOWN"),
            "running_count": int(load.get("running_count") or 0),
            "open_task_count": int(load.get("open_task_count") or 0),
            "current_load": int(load.get("current_load") or 0),
            "available_capacity": int(load.get("available_capacity") or 0),
        })

    watchdog_status = "UNKNOWN"
    watchdog_timestamp = None
    health_source = "derived"
    if isinstance(watchdog, dict):
        watchdog_status = str(watchdog.get("overall_status") or "UNKNOWN")
        watchdog_timestamp = watchdog.get("timestamp")
        health_source = "watchdog_state"
    elif lane_counts["blocked"] or long_running:
        watchdog_status = "WARN"

    token_trend = watchdog.get("token_trend", {}) if isinstance(watchdog, dict) else {}
    token_status = str(token_trend.get("status") or "UNKNOWN") if isinstance(token_trend, dict) else "UNKNOWN"
    token_payload: dict[str, Any] = {
        "status": token_status,
        "task_level": "UNKNOWN",
        "trend": "UNKNOWN",
    }
    if isinstance(token_trend, dict) and token_status == "OK":
        hourly = token_trend.get("hourly") if isinstance(token_trend.get("hourly"), list) else []
        token_payload.update({
            "source": str(token_trend.get("source") or "state_db"),
            "task_level": str(token_trend.get("task_level") or "UNKNOWN"),
            "peak_tokens_per_hour": int(token_trend.get("peak_tokens_per_hour") or 0),
            "recent_hours": [
                {"hour_start": str(h.get("hour_start") or ""), "tokens": int(h.get("tokens") or 0), "sessions": int(h.get("sessions") or 0)}
                for h in hourly[-8:] if isinstance(h, dict)
            ],
            "trend": "session-level",
            "note": "Kanban task-level token mapping is UNKNOWN in read-only MVP.",
        })
    elif isinstance(token_trend, dict):
        token_payload.update({
            "source": str(token_trend.get("source") or "UNKNOWN"),
            "reason": redact_state_text(str(token_trend.get("reason") or "no stable read-only token source"))[:160],
        })
    else:
        token_payload["reason"] = "watchdog token trend unavailable"

    return sanitize_state({
        "schema_version": 1,
        "read_only": True,
        "health": {
            "status": watchdog_status,
            "source": health_source,
            "watchdog_timestamp": watchdog_timestamp,
            "signals": _watchdog_signal_summary(watchdog),
        },
        "lanes": lane_counts,
        "queue_latency": {
            "status": "OK" if queue_latency_seconds is not None else "UNKNOWN",
            "oldest_wait_seconds": queue_latency_seconds,
            "oldest_wait_label": duration_label(queue_latency_seconds),
        },
        "agent_health": agent_health,
        "long_running_tasks": long_running[:12],
        "token_usage": token_payload,
    })


def build_state() -> dict[str, Any]:
    root = hermes_root()
    db = kanban_db_path(root)
    board = load_board(db)
    profiles = profile_dirs(root)
    capacity = compute_capacity(board["tasks"], profiles)
    watchdog = load_watchdog_state()
    noc = build_noc_state(board, capacity, watchdog)
    scene = load_scene_card()
    members = []
    dynamic_members = []
    for role in TEAM:
        persona = load_persona_card(role)
        base = dict(persona)
        dynamic = status_for(role, board["tasks"], board["runs"], profiles)
        base.update(dynamic)
        load = capacity["profile_loads"].get(base.get("profile")) or {}
        base["capacity"] = load
        base["active_weight"] = load.get("current_load", 0)
        base["max_capacity"] = load.get("max_active_weight", 0)
        base["reserved_capacity"] = load.get("reserved_capacity", 0)
        base["available_capacity"] = load.get("available_capacity", 0)
        base["computed_status"] = load.get("computed_status", base.get("status_label"))
        base["review_queue_weight"] = load.get("review_queue_weight", 0)
        base["blocked_weight"] = load.get("blocked_weight", 0)
        dynamic_members.append(dict(base))
        # Keep role-card presentation overrides where present, while dynamic
        # status still drives mood/task counters. JSON may define:
        #   station: string
        #   game_action: string              # global override
        #   game_action_idle: string         # idle-only override
        #   game_actions: {mood: string}     # per-mood override
        base["station"] = persona.get("station") or STATIONS.get(role, "小隊營地")
        raw_actions = persona.get("game_actions")
        actions = raw_actions if isinstance(raw_actions, dict) else {}
        mood = str(base.get("mood", "idle"))
        if actions.get(mood):
            base["game_action"] = actions[mood]
        elif persona.get("game_action"):
            base["game_action"] = persona["game_action"]
        elif mood == "idle" and persona.get("game_action_idle"):
            base["game_action"] = persona["game_action_idle"]
        else:
            base["game_action"] = dynamic.get("game_action") or ACTION_BY_MOOD.get(mood, "放置待命中")
        members.append(base)
    scene["_dynamic_members"] = dynamic_members
    for base in members:
        apply_scene_pose(base, scene)
        task = base.get("active_task")
        if task:
            task["created_label"] = ts_label(task.get("created_at"))
            task["started_label"] = ts_label(task.get("started_at"))
            task["completed_label"] = ts_label(task.get("completed_at"))
            task["age_seconds"] = age_seconds(task.get("created_at"))
            task["age_short"] = short_age(task.get("created_at"))
    scene.pop("_dynamic_members", None)
    open_tasks = [t for t in board["tasks"] if t.get("status") not in {"done", "archived"}]
    state = {
        "generated_at": now_iso(),
        "read_only": True,
        "version": "0.7",
        "theme": scene.get("theme", "cute-pixel-idle-game"),
        "kanban": board,
        "capacity": capacity,
        "noc": noc,
        "scene": scene,
        "scenes": load_scene_catalog(scene),
        "summary": {
            "members": len(members),
            "open_tasks": len(open_tasks),
            "running": sum(1 for t in board["tasks"] if t.get("status") == "running"),
            "blocked": sum(1 for t in board["tasks"] if t.get("status") == "blocked"),
            "done": sum(1 for t in board["tasks"] if t.get("status") == "done"),
            "active_weight": capacity["summary"].get("team_current_load", 0),
            "total_capacity": capacity["summary"].get("team_max_active_weight", 0),
            "available_capacity": capacity["summary"].get("team_available_capacity", 0),
            "blocked_weight": capacity["summary"].get("blocked_weight", 0),
            "review_queue_weight": capacity["summary"].get("review_queue_weight", 0),
            "overloaded_profile_count": capacity["summary"].get("overloaded_profile_count", 0),
            "bottleneck_role": capacity["summary"].get("bottleneck_role"),
            "health_status": noc["health"].get("status"),
            "queue_latency_seconds": noc["queue_latency"].get("oldest_wait_seconds"),
        },
        "profiles": sorted(profiles),
        "services": service_hint(),
        "members": members,
    }
    if DEBUG_PATHS:
        state["debug"] = {
            "hermes_home": str(root),
            "personas_folder": str(PERSONA_DIR),
            "scenes_folder": str(SCENE_DIR),
        }
    return sanitize_state(state)


class Handler(BaseHTTPRequestHandler):
    server_version = "HermesTeamDashboard/0.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        print(f"[{datetime.now().strftime('%H:%M:%S')}] {self.address_string()} {format % args}")

    def _send_cors_headers(self) -> None:
        origin = self.headers.get("Origin")
        if origin and origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self) -> None:  # noqa: N802 - stdlib name
        path = urlparse(self.path).path
        if path in {"/", "/index.html", "/asset-loader.js", "/api/health", "/api/state", "/api/noc", "/api/assets"} or safe_asset_path(path):
            content_type = "text/html; charset=utf-8" if path in {"/", "/index.html"} else "application/json; charset=utf-8"
            if path == "/asset-loader.js":
                content_type = "application/javascript; charset=utf-8"
            asset = safe_asset_path(path)
            if asset:
                content_type = mimetypes.guess_type(asset.name)[0] or "application/octet-stream"
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self._send_cors_headers()
            self.end_headers()
            return
        self.send_response(HTTPStatus.NOT_FOUND)
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802 - stdlib name
        path = urlparse(self.path).path
        if path in {"/", "/index.html"}:
            self._send(HTTPStatus.OK, INDEX_PATH.read_bytes(), "text/html; charset=utf-8")
            return
        if path == "/asset-loader.js":
            self._send(HTTPStatus.OK, ASSET_LOADER_PATH.read_bytes(), "application/javascript; charset=utf-8")
            return
        asset = safe_asset_path(path)
        if asset:
            self._send(HTTPStatus.OK, asset.read_bytes(), mimetypes.guess_type(asset.name)[0] or "application/octet-stream")
            return
        if path == "/api/health":
            self._send(HTTPStatus.OK, json.dumps({"ok": True, "read_only": True, "version": "0.7", "time": now_iso()}, ensure_ascii=False).encode(), "application/json; charset=utf-8")
            return
        if path == "/api/state":
            self._send(HTTPStatus.OK, json.dumps(build_state(), ensure_ascii=False).encode(), "application/json; charset=utf-8")
            return
        if path == "/api/noc":
            state = build_state()
            self._send(HTTPStatus.OK, json.dumps({"generated_at": state.get("generated_at"), "noc": state.get("noc")}, ensure_ascii=False).encode(), "application/json; charset=utf-8")
            return
        if path == "/api/assets":
            self._send(HTTPStatus.OK, json.dumps(asset_catalog(), ensure_ascii=False).encode(), "application/json; charset=utf-8")
            return
        self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain; charset=utf-8")


def main() -> None:
    host = os.environ.get("TEAM_DASHBOARD_HOST", "0.0.0.0")
    port = int(os.environ.get("TEAM_DASHBOARD_PORT", "8789"))
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"小哈團隊動態畫面 listening on http://{host}:{port}")
    print("read-only: true")
    httpd.serve_forever()


if __name__ == "__main__":
    main()
