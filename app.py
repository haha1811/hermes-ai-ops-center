#!/usr/bin/env python3
"""Standalone LAN-only read-only dashboard for the 小哈 team.

No writes to Hermes/Kanban state. Serves:
  /              static pixel-idle dashboard
  /api/state     JSON snapshot from Hermes profiles + Kanban DB
  /api/health    lightweight health
"""
from __future__ import annotations

import json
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
from urllib.parse import urlparse

APP_DIR = Path(__file__).resolve().parent
INDEX_PATH = APP_DIR / "index.html"
PERSONA_DIR = APP_DIR / "personas"
SCENE_DIR = APP_DIR / "scenes"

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


def load_board(db_path: Path) -> dict[str, Any]:
    empty = {"tasks": [], "runs": [], "events": [], "counts": {}, "db_exists": db_path.exists()}
    if DEBUG_PATHS:
        empty["debug"] = {"kanban_db": str(db_path)}
    if not db_path.exists():
        return empty
    conn = sqlite3.connect(str(db_path), timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        tasks = safe_rows(
            conn,
            """
            SELECT id,title,assignee,status,priority,created_at,started_at,completed_at
            FROM tasks
            WHERE status != 'archived'
            ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'blocked' THEN 1 WHEN 'ready' THEN 2
                                  WHEN 'todo' THEN 3 WHEN 'triage' THEN 4 WHEN 'done' THEN 5 ELSE 9 END,
                     priority DESC, created_at DESC
            LIMIT 80
            """,
        )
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


def build_state() -> dict[str, Any]:
    root = hermes_root()
    db = kanban_db_path(root)
    board = load_board(db)
    profiles = profile_dirs(root)
    scene = load_scene_card()
    members = []
    dynamic_members = []
    for role in TEAM:
        persona = load_persona_card(role)
        base = dict(persona)
        dynamic = status_for(role, board["tasks"], board["runs"], profiles)
        base.update(dynamic)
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
        "version": "0.6",
        "theme": scene.get("theme", "cute-pixel-idle-game"),
        "kanban": board,
        "scene": scene,
        "scenes": load_scene_catalog(scene),
        "summary": {
            "members": len(members),
            "open_tasks": len(open_tasks),
            "running": sum(1 for t in board["tasks"] if t.get("status") == "running"),
            "blocked": sum(1 for t in board["tasks"] if t.get("status") == "blocked"),
            "done": sum(1 for t in board["tasks"] if t.get("status") == "done"),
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
        if path in {"/", "/index.html", "/api/health", "/api/state"}:
            content_type = "text/html; charset=utf-8" if path in {"/", "/index.html"} else "application/json; charset=utf-8"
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
        if path == "/api/health":
            self._send(HTTPStatus.OK, json.dumps({"ok": True, "read_only": True, "time": now_iso()}, ensure_ascii=False).encode(), "application/json; charset=utf-8")
            return
        if path == "/api/state":
            self._send(HTTPStatus.OK, json.dumps(build_state(), ensure_ascii=False).encode(), "application/json; charset=utf-8")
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
