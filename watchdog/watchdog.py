#!/usr/bin/env python3
"""Read-only Hermes Kanban team watchdog.

Single-shot, bounded runtime health probe for Hermes Kanban agent teams.
It never writes Kanban DB, never calls an LLM, never dispatches/reclaims tasks,
and never restarts services. Persistent writes are limited to the local state/log
paths explicitly passed by the operator.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STATUS_ORDER = ("todo", "ready", "running", "blocked", "done", "triage")
HEALTH_ORDER = {"OK": 0, "UNKNOWN": 1, "WARN": 2, "CRITICAL": 3}
BAD_RUN_OUTCOMES = {"crashed", "timed_out", "spawn_failed", "gave_up"}
DISPATCH_EVENT_KINDS = {"claimed", "spawned", "promoted"}
DEFAULT_THRESHOLDS = {
    "lookback_seconds": 24 * 3600,
    "dispatch_warn_seconds": 10 * 60,
    "dispatch_critical_seconds": 30 * 60,
    "no_progress_warn_seconds": 30 * 60,
    "no_progress_critical_seconds": 2 * 3600,
    "running_heartbeat_warn_seconds": 20 * 60,
    "running_heartbeat_critical_seconds": 60 * 60,
    "blocked_warn_count": 3,
    "blocked_critical_count": 8,
    "bad_runs_warn_count": 1,
    "bad_runs_critical_count": 2,
    "token_spike_warn_tokens_per_hour": 500_000,
    "token_spike_critical_tokens_per_hour": 1_500_000,
}


def utc_iso(ts: float | int | None = None) -> str:
    return datetime.fromtimestamp(ts if ts is not None else time.time(), timezone.utc).isoformat()


def status_max(*statuses: str) -> str:
    best = "OK"
    for status in statuses:
        if HEALTH_ORDER.get(status, 0) > HEALTH_ORDER.get(best, 0):
            best = status
    return best


def safe_int(value: Any, default: int = 0) -> int:
    try:
        if value is None:
            return default
        return int(value)
    except Exception:
        return default


def sanitize_text(value: Any, limit: int = 220) -> str:
    text = str(value or "")
    text = re.sub(r"/[^\s:'\"]+", "<path>", text)
    text = re.sub(r"(?i)(token|api[_-]?key|secret|password)=\S+", r"\1=<redacted>", text)
    text = " ".join(text.split())
    return text[:limit]


def redact_local_paths(value: Any) -> Any:
    """Return a JSON-safe copy with local absolute paths removed.

    Watchdog state can be ingested by dashboard/API surfaces. Keep raw filesystem
    paths only in local CLI arguments used for writes, never in emitted payloads.
    """
    if isinstance(value, dict):
        return {key: redact_local_paths(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_local_paths(item) for item in value]
    if isinstance(value, str):
        text = re.sub(r"(?<!:)/(?:home|mnt|tmp|var|etc|proc|run|Users)/[^\s\"']*", "<path>", value)
        text = re.sub(r"(?i)(token|api[_-]?key|secret|password)=\S+", r"\1=<redacted>", text)
        return text
    return value


def sqlite_ro_connect(path: Path) -> sqlite3.Connection:
    uri = f"file:{path.resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=3)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


def candidate_kanban_db_paths() -> list[Path]:
    paths: list[Path] = []
    for env_name in ("HERMES_KANBAN_DB",):
        value = os.environ.get(env_name)
        if value:
            paths.append(Path(value).expanduser())
    home = os.environ.get("HERMES_HOME")
    if home:
        paths.append(Path(home).expanduser() / "kanban.db")
    paths.extend([
        Path.home() / ".hermes" / "kanban.db",
        Path("/mnt/ssd/hermes/kanban.db"),
    ])
    seen: set[str] = set()
    result: list[Path] = []
    for path in paths:
        key = str(path)
        if key not in seen:
            seen.add(key)
            result.append(path)
    return result


def candidate_state_db_paths() -> list[Path]:
    paths: list[Path] = []
    home = os.environ.get("HERMES_HOME")
    if home:
        paths.append(Path(home).expanduser() / "state.db")
    paths.extend([
        Path.home() / ".hermes" / "state.db",
        Path("/mnt/ssd/hermes/state.db"),
    ])
    seen: set[str] = set()
    result: list[Path] = []
    for path in paths:
        key = str(path)
        if key not in seen:
            seen.add(key)
            result.append(path)
    return result


def resolve_existing(candidates: list[Path]) -> Path | None:
    for path in candidates:
        try:
            if path.exists():
                return path
        except Exception:
            continue
    return None


def fetch_kanban_snapshot(db_path: Path, now: int, lookback: int) -> dict[str, Any]:
    snapshot: dict[str, Any] = {
        "source": "sqlite_ro",
        "db_path": str(db_path),
        "errors": [],
    }
    with sqlite_ro_connect(db_path) as conn:
        counts = {status: 0 for status in STATUS_ORDER}
        for row in conn.execute(
            "SELECT status, COUNT(*) AS c FROM tasks WHERE status != 'archived' GROUP BY status"
        ):
            counts[str(row["status"])] = int(row["c"])
        snapshot["counts"] = counts

        oldest_by_status: dict[str, int | None] = {}
        for status in ("todo", "ready", "running", "blocked"):
            row = conn.execute(
                "SELECT MIN(COALESCE(started_at, created_at)) AS oldest FROM tasks WHERE status = ?",
                (status,),
            ).fetchone()
            oldest_by_status[status] = safe_int(row["oldest"], 0) or None
        snapshot["oldest_by_status"] = oldest_by_status

        recent_events = []
        for row in conn.execute(
            "SELECT id, task_id, run_id, kind, created_at FROM task_events "
            "WHERE created_at >= ? ORDER BY created_at DESC, id DESC LIMIT 300",
            (now - lookback,),
        ):
            recent_events.append(dict(row))
        snapshot["recent_events"] = recent_events

        event_counts = Counter(str(e["kind"]) for e in recent_events)
        snapshot["event_counts_lookback"] = dict(event_counts)
        dispatch_times = [safe_int(e.get("created_at")) for e in recent_events if e.get("kind") in DISPATCH_EVENT_KINDS]
        snapshot["last_dispatch_event_at"] = max(dispatch_times) if dispatch_times else None

        row = conn.execute("SELECT MAX(completed_at) AS ts FROM tasks WHERE status = 'done'").fetchone()
        snapshot["last_completed_at"] = safe_int(row["ts"], 0) or None

        running = []
        for row in conn.execute(
            "SELECT id, assignee, status, started_at, claim_expires, worker_pid, "
            "last_heartbeat_at, current_run_id, max_runtime_seconds FROM tasks "
            "WHERE status = 'running' ORDER BY COALESCE(started_at, created_at) ASC LIMIT 100"
        ):
            item = dict(row)
            item["age_seconds"] = now - safe_int(item.get("started_at"), now)
            if item.get("last_heartbeat_at"):
                item["heartbeat_age_seconds"] = now - safe_int(item.get("last_heartbeat_at"), now)
            running.append(item)
        snapshot["running_tasks"] = running

        blocked = []
        for row in conn.execute(
            "SELECT id, assignee, status, created_at, started_at FROM tasks "
            "WHERE status = 'blocked' ORDER BY COALESCE(started_at, created_at) ASC LIMIT 100"
        ):
            item = dict(row)
            item["age_seconds"] = now - safe_int(item.get("started_at") or item.get("created_at"), now)
            blocked.append(item)
        snapshot["blocked_tasks"] = blocked

        bad_runs = []
        for row in conn.execute(
            "SELECT id, task_id, profile, status, outcome, started_at, ended_at, error "
            "FROM task_runs WHERE started_at >= ? AND (outcome IN ('crashed','timed_out','spawn_failed','gave_up') "
            "OR status IN ('crashed','timed_out','failed')) "
            "ORDER BY COALESCE(ended_at, started_at) DESC LIMIT 100",
            (now - lookback,),
        ):
            item = dict(row)
            item["error_summary"] = sanitize_text(item.pop("error", ""))
            bad_runs.append(item)
        snapshot["bad_runs"] = bad_runs
    return snapshot


def fetch_token_snapshot(state_db_path: Path | None, now: int, lookback: int) -> dict[str, Any]:
    if not state_db_path:
        return {"status": "UNKNOWN", "source": "state_db", "reason": "state.db not found", "task_level": "UNKNOWN"}
    try:
        hourly = []
        with sqlite_ro_connect(state_db_path) as conn:
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(sessions)")}
            required = {"started_at", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens"}
            if not required.issubset(cols):
                return {"status": "UNKNOWN", "source": "state_db", "reason": "sessions token columns unavailable", "task_level": "UNKNOWN"}
            for row in conn.execute(
                "SELECT CAST(started_at / 3600 AS INTEGER) * 3600 AS hour_ts, "
                "SUM(COALESCE(input_tokens,0)+COALESCE(output_tokens,0)+COALESCE(cache_read_tokens,0)+"
                "COALESCE(cache_write_tokens,0)+COALESCE(reasoning_tokens,0)) AS tokens, "
                "COUNT(*) AS sessions "
                "FROM sessions WHERE started_at >= ? GROUP BY hour_ts ORDER BY hour_ts ASC",
                (now - lookback,),
            ):
                hourly.append({
                    "hour_start": utc_iso(row["hour_ts"]),
                    "tokens": safe_int(row["tokens"]),
                    "sessions": safe_int(row["sessions"]),
                })
        if not hourly:
            return {"status": "UNKNOWN", "source": "state_db", "reason": "no recent session token rows", "task_level": "UNKNOWN"}
        peak = max(h["tokens"] for h in hourly)
        return {
            "status": "OK",
            "source": "state_db",
            "task_level": "UNKNOWN",
            "note": "Session-level aggregate only; no reliable Kanban task_id mapping in read-only MVP.",
            "hourly": hourly[-24:],
            "peak_tokens_per_hour": peak,
        }
    except Exception as exc:
        return {"status": "UNKNOWN", "source": "state_db", "reason": sanitize_text(exc), "task_level": "UNKNOWN"}


def _process_role_and_markers(cmd: str) -> tuple[str | None, list[str]]:
    low = cmd.lower()
    markers: set[str] = set()
    role = None
    if "hermes" in low:
        markers.add("hermes")
    if "kanban" in low:
        markers.add("kanban")
    if "gateway" in low and "hermes" in low:
        markers.add("gateway")
        role = "gateway"
    if "kanban" in low and ("dispatch" in low or "dispatcher" in low):
        markers.add("dispatcher")
        role = role or "dispatcher"
    if "kanban-worker" in low or "hermes_kanban_task" in low:
        markers.add("worker")
        role = role or "worker"
    return role, sorted(markers)


def _decode_cmdline(raw: bytes) -> str:
    return " ".join(part.decode("utf-8", "replace") for part in raw.split(b"\x00") if part).strip()


def scan_processes(proc_root: Path = Path("/proc")) -> dict[str, Any]:
    result = {
        "gateway_present": False,
        "dispatcher_process_present": False,
        "related_processes": [],
        "errors": [],
    }
    try:
        for entry in proc_root.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                raw = (entry / "cmdline").read_bytes()
                if not raw:
                    continue
                cmd = _decode_cmdline(raw)
                low = cmd.lower()
                if "hermes" not in low and "kanban" not in low:
                    continue
                role, markers = _process_role_and_markers(cmd)
                if role == "gateway":
                    result["gateway_present"] = True
                if "dispatcher" in markers:
                    result["dispatcher_process_present"] = True
                if role or "hermes" in low:
                    # Never persist /proc/*/cmdline. Command-line arguments often
                    # contain API keys or bearer tokens in argv-aware forms such as
                    # "--api-key sk-..." that are easy to miss with text regexes.
                    result["related_processes"].append({"pid": int(entry.name), "role": role or "hermes", "markers": markers})
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                continue
            except Exception as exc:
                result["errors"].append(sanitize_text(exc))
    except Exception as exc:
        result["errors"].append(sanitize_text(exc))
    result["related_processes"] = result["related_processes"][:40]
    return result


def load_previous_state(path: Path | None) -> dict[str, Any] | None:
    if not path:
        return None
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return None


def write_json(path: Path | None, payload: dict[str, Any]) -> None:
    if not path:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def append_jsonl(path: Path | None, payload: dict[str, Any]) -> None:
    if not path:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")


def evaluate(snapshot: dict[str, Any], previous: dict[str, Any] | None, thresholds: dict[str, int], now: int) -> dict[str, Any]:
    signals: list[dict[str, Any]] = []
    suggested_actions: list[str] = []
    counts = snapshot.get("kanban", {}).get("counts", {})
    todo = safe_int(counts.get("todo"))
    ready = safe_int(counts.get("ready"))
    running = safe_int(counts.get("running"))
    blocked = safe_int(counts.get("blocked"))
    done = safe_int(counts.get("done"))
    backlog = todo + ready

    def add(code: str, status: str, message: str, action: str, data: dict[str, Any] | None = None) -> None:
        signals.append({"code": code, "status": status, "message": message, "data": data or {}})
        if action not in suggested_actions:
            suggested_actions.append(action)

    processes = snapshot.get("processes", {})
    if not processes.get("gateway_present"):
        status = "CRITICAL" if backlog or running else "WARN"
        add(
            "DISPATCHER_MISSING",
            status,
            "No Hermes gateway process was detected; Kanban dispatcher likely cannot advance tasks.",
            "檢查 `hermes gateway status` 與 `journalctl --user -u hermes-gateway`；不要由 watchdog 自動重啟。",
            {"backlog": backlog, "running": running},
        )
    elif processes.get("dispatcher_process_present") is False:
        status = "CRITICAL" if backlog or running else "WARN"
        add(
            "DISPATCHER_MISSING",
            status,
            "Hermes gateway is present but no Kanban dispatcher loop/process was detected.",
            "檢查 gateway 內的 kanban dispatcher loop/process 狀態與 logs；不要由 watchdog 自動重啟。",
            {"backlog": backlog, "running": running, "gateway_present": True},
        )

    oldest_ready = snapshot.get("kanban", {}).get("oldest_by_status", {}).get("ready")
    ready_age = now - safe_int(oldest_ready, now) if oldest_ready else 0
    last_dispatch = snapshot.get("kanban", {}).get("last_dispatch_event_at")
    since_dispatch = now - safe_int(last_dispatch, now) if last_dispatch else None
    if backlog and running == 0:
        if ready_age >= thresholds["dispatch_critical_seconds"] and (since_dispatch is None or since_dispatch >= thresholds["dispatch_critical_seconds"]):
            add(
                "QUEUE_STALLED",
                "CRITICAL",
                "Ready/todo backlog exists but RUNNING=0 and no recent dispatch evidence.",
                "查看 kanban stats/list 與 gateway dispatcher logs；人工判斷是否需 dispatch 診斷。",
                {"backlog": backlog, "ready_age_seconds": ready_age, "since_dispatch_seconds": since_dispatch},
            )
        elif ready_age >= thresholds["dispatch_warn_seconds"]:
            add(
                "QUEUE_STALLED",
                "WARN",
                "Backlog exists with RUNNING=0; dispatch may be idle or delayed.",
                "觀察下一輪 watchdog；若持續，檢查 gateway dispatcher loop。",
                {"backlog": backlog, "ready_age_seconds": ready_age, "since_dispatch_seconds": since_dispatch},
            )

    if blocked >= thresholds["blocked_critical_count"]:
        add(
            "BLOCKED_PILEUP",
            "CRITICAL",
            "Blocked tasks exceed critical threshold.",
            "請人工打開 blocked task，回覆 blocker 或重新規劃；不得自動 unblock。",
            {"blocked": blocked, "sample": snapshot.get("kanban", {}).get("blocked_tasks", [])[:5]},
        )
    elif blocked >= thresholds["blocked_warn_count"]:
        add(
            "BLOCKED_PILEUP",
            "WARN",
            "Blocked tasks exceed warning threshold.",
            "檢查 blocked task 清單，優先處理等待人類決策的卡片。",
            {"blocked": blocked, "sample": snapshot.get("kanban", {}).get("blocked_tasks", [])[:5]},
        )

    for item in snapshot.get("kanban", {}).get("running_tasks", []):
        age = safe_int(item.get("age_seconds"))
        max_runtime = safe_int(item.get("max_runtime_seconds"))
        heartbeat_age = item.get("heartbeat_age_seconds")
        claim_expires = safe_int(item.get("claim_expires"))
        stale_reasons: list[str] = []
        status = "OK"
        if max_runtime and age > max_runtime:
            stale_reasons.append("age exceeds max_runtime_seconds")
            status = "CRITICAL"
        if claim_expires and claim_expires < now:
            stale_reasons.append("claim_expires is in the past")
            status = status_max(status, "WARN")
        if heartbeat_age is not None:
            if heartbeat_age >= thresholds["running_heartbeat_critical_seconds"]:
                stale_reasons.append("heartbeat is critically stale")
                status = "CRITICAL"
            elif heartbeat_age >= thresholds["running_heartbeat_warn_seconds"]:
                stale_reasons.append("heartbeat is stale")
                status = status_max(status, "WARN")
        if stale_reasons:
            add(
                "STALE_RUNNING",
                status,
                f"Running task {item.get('id')} may be stale: {', '.join(stale_reasons)}.",
                "人工檢查該 worker PID/log；不要由 watchdog kill/reassign。",
                {"task_id": item.get("id"), "assignee": item.get("assignee"), "age_seconds": age, "worker_pid": item.get("worker_pid")},
            )

    bad_runs = snapshot.get("kanban", {}).get("bad_runs", [])
    if len(bad_runs) >= thresholds["bad_runs_critical_count"]:
        by_profile = Counter(str(r.get("profile") or "unknown") for r in bad_runs)
        add(
            "WORKER_CRASH_OR_TIMEOUT",
            "CRITICAL",
            "Multiple recent worker crash/timeout/spawn failure outcomes detected.",
            "請 reviewer/ops 檢查最近失敗的 task_runs、profile env 與錯誤摘要；不要自動重跑高風險任務。",
            {"count": len(bad_runs), "by_profile": dict(by_profile), "sample": bad_runs[:5]},
        )
    elif len(bad_runs) >= thresholds["bad_runs_warn_count"]:
        add(
            "WORKER_CRASH_OR_TIMEOUT",
            "WARN",
            "Recent worker crash/timeout/spawn failure detected.",
            "檢查最新 failed run 的錯誤摘要與該 profile 設定。",
            {"count": len(bad_runs), "sample": bad_runs[:3]},
        )

    trend: dict[str, Any] = {"status": "UNKNOWN", "reason": "no previous watchdog state"}
    if previous:
        prev_counts = previous.get("kanban", {}).get("counts", {})
        prev_ts = safe_int(previous.get("timestamp_unix"))
        elapsed = max(0, now - prev_ts) if prev_ts else 0
        deltas = {key: safe_int(counts.get(key)) - safe_int(prev_counts.get(key)) for key in STATUS_ORDER}
        trend = {"status": "OK", "elapsed_seconds": elapsed, "deltas": deltas}
        if elapsed >= thresholds["no_progress_warn_seconds"] and backlog > 0:
            if deltas.get("done", 0) <= 0 and deltas.get("todo", 0) >= 0:
                sev = "CRITICAL" if elapsed >= thresholds["no_progress_critical_seconds"] else "WARN"
                add(
                    "NO_PROGRESS_DONE",
                    sev,
                    "No DONE increase while TODO/READY backlog is not decreasing across watchdog runs.",
                    "檢查 dispatcher/worker 是否卡住；先看 blocked/running 與最新 task_events。",
                    {"elapsed_seconds": elapsed, "deltas": deltas, "backlog": backlog},
                )
            if deltas.get("todo", 0) >= 0 and deltas.get("done", 0) <= 0:
                sev = "CRITICAL" if elapsed >= thresholds["no_progress_critical_seconds"] else "WARN"
                add(
                    "TODO_NOT_DECREASING",
                    sev,
                    "TODO count is not decreasing across watchdog runs while progress is absent.",
                    "確認 ready promotion/parent dependency 是否卡住；人工檢查 Kanban graph。",
                    {"elapsed_seconds": elapsed, "deltas": deltas, "backlog": backlog},
                )

    token = snapshot.get("token_trend", {})
    if token.get("status") == "OK":
        peak = safe_int(token.get("peak_tokens_per_hour"))
        if peak >= thresholds["token_spike_critical_tokens_per_hour"]:
            add(
                "TOKEN_SPIKE",
                "CRITICAL",
                "Session-level token usage peak exceeds critical threshold.",
                "人工檢查高成本 session；不要自動改 model/provider。",
                {"peak_tokens_per_hour": peak, "task_level": token.get("task_level")},
            )
        elif peak >= thresholds["token_spike_warn_tokens_per_hour"]:
            add(
                "TOKEN_SPIKE",
                "WARN",
                "Session-level token usage peak exceeds warning threshold.",
                "觀察 token 趨勢；必要時人工暫停高成本工作。",
                {"peak_tokens_per_hour": peak, "task_level": token.get("task_level")},
            )
    else:
        add(
            "TOKEN_TREND_UNKNOWN",
            "UNKNOWN",
            f"Token trend unavailable: {token.get('reason', 'unknown source')}",
            "接受 UNKNOWN；若需 task-level token，後續需在 session/run metadata 建立關聯，不可由 watchdog 猜測。",
            {"task_level": token.get("task_level", "UNKNOWN")},
        )

    if snapshot.get("kanban", {}).get("errors"):
        add(
            "DB_READ_ERROR",
            "UNKNOWN",
            "Kanban read-only source returned errors.",
            "檢查 DB path/permission/schema；不要由 watchdog 修 DB。",
            {"errors": snapshot.get("kanban", {}).get("errors")},
        )
    if processes.get("errors"):
        add(
            "PROCESS_SCAN_ERROR",
            "UNKNOWN",
            "Process scan had partial errors.",
            "人工檢查 /proc 權限或改用 systemctl status 佐證。",
            {"errors": processes.get("errors")[:5]},
        )

    overall = "OK" if not signals else status_max(*(s["status"] for s in signals))
    alert = None
    if overall in {"WARN", "CRITICAL", "UNKNOWN"}:
        top = [s for s in signals if s["status"] == overall] or signals[:1]
        codes = ",".join(s["code"] for s in top[:3])
        alert = f"[Hermes Watchdog] {overall}: {codes} todo={todo} ready={ready} running={running} blocked={blocked} done={done}"
    return {
        "overall_status": overall,
        "signals": signals,
        "trend": trend,
        "alert_message": alert,
        "suggested_actions": suggested_actions,
    }


def human_summary(payload: dict[str, Any]) -> str:
    counts = payload.get("kanban", {}).get("counts", {})
    lines = [
        f"Hermes Watchdog {payload.get('overall_status')} @ {payload.get('timestamp')}",
        "counts: " + " ".join(f"{k}={safe_int(counts.get(k))}" for k in ("todo", "ready", "running", "blocked", "done")),
    ]
    if payload.get("alert_message"):
        lines.append(payload["alert_message"])
    for signal in payload.get("signals", [])[:8]:
        lines.append(f"- {signal['status']} {signal['code']}: {signal['message']}")
    if payload.get("suggested_actions"):
        lines.append("suggested actions:")
        for action in payload["suggested_actions"][:6]:
            lines.append(f"- {action}")
    return "\n".join(lines)


def load_fixture(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    # Accept either a full snapshot or a compact fixture.
    if "kanban" in data:
        return data
    return {
        "kanban": {
            "counts": data.get("counts", {}),
            "oldest_by_status": data.get("oldest_by_status", {}),
            "last_dispatch_event_at": data.get("last_dispatch_event_at"),
            "last_completed_at": data.get("last_completed_at"),
            "running_tasks": data.get("running_tasks", []),
            "blocked_tasks": data.get("blocked_tasks", []),
            "bad_runs": data.get("bad_runs", []),
            "errors": data.get("kanban_errors", []),
        },
        "processes": data.get("processes", {"gateway_present": True, "dispatcher_process_present": False, "related_processes": [], "errors": []}),
        "token_trend": data.get("token_trend", {"status": "UNKNOWN", "reason": "fixture omitted token data", "task_level": "UNKNOWN"}),
    }


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Read-only Hermes Kanban runtime watchdog")
    parser.add_argument("--once", action="store_true", help="Run one bounded check and exit (default behavior)")
    parser.add_argument("--json", action="store_true", help="Print JSON status instead of human summary")
    parser.add_argument("--state", type=Path, default=Path(__file__).with_name("state.json"), help="Local watchdog state JSON path")
    parser.add_argument("--log", type=Path, default=Path(__file__).with_name("watchdog.log"), help="Append JSONL status log path")
    parser.add_argument("--alert-log", type=Path, default=Path(__file__).with_name("watchdog.alerts.log"), help="Append alert summary log path")
    parser.add_argument("--db", type=Path, help="Kanban DB path; opened with SQLite mode=ro")
    parser.add_argument("--state-db", type=Path, help="Hermes state.db path for session-level token trend; opened read-only")
    parser.add_argument("--fixture", type=Path, help="Load a fixture snapshot instead of live DB/process probes")
    parser.add_argument("--no-write-state", action="store_true", help="Do not update local state/log files")
    parser.add_argument("--lookback-seconds", type=int, default=DEFAULT_THRESHOLDS["lookback_seconds"])
    parser.add_argument("--critical-exit-code", type=int, default=2)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    started = time.monotonic()
    now = int(time.time())
    thresholds = dict(DEFAULT_THRESHOLDS)
    thresholds["lookback_seconds"] = int(args.lookback_seconds)

    previous = load_previous_state(args.state)
    snapshot: dict[str, Any]
    errors: list[str] = []

    if args.fixture:
        snapshot = load_fixture(args.fixture)
        snapshot.setdefault("source", "fixture")
        snapshot["fixture"] = str(args.fixture)
    else:
        kanban_db = args.db or resolve_existing(candidate_kanban_db_paths())
        if not kanban_db or not Path(kanban_db).exists():
            snapshot = {
                "kanban": {"counts": {}, "errors": ["kanban.db not found"]},
                "processes": scan_processes(),
                "token_trend": {"status": "UNKNOWN", "source": "state_db", "reason": "not checked because kanban DB missing", "task_level": "UNKNOWN"},
            }
        else:
            try:
                kanban = fetch_kanban_snapshot(kanban_db, now, thresholds["lookback_seconds"])
            except Exception as exc:
                kanban = {"counts": {}, "errors": [sanitize_text(exc)], "db_path": str(kanban_db)}
                errors.append(sanitize_text(exc))
            state_db = args.state_db or resolve_existing(candidate_state_db_paths())
            snapshot = {
                "kanban": kanban,
                "processes": scan_processes(),
                "token_trend": fetch_token_snapshot(state_db, now, thresholds["lookback_seconds"]),
            }

    snapshot.setdefault("kanban", {}).setdefault("counts", {})
    for status in STATUS_ORDER:
        snapshot["kanban"]["counts"].setdefault(status, 0)
    snapshot.setdefault("processes", {"gateway_present": False, "dispatcher_process_present": False, "related_processes": [], "errors": []})
    snapshot.setdefault("token_trend", {"status": "UNKNOWN", "reason": "token trend not collected", "task_level": "UNKNOWN"})

    evaluation = evaluate(snapshot, previous, thresholds, now)
    payload: dict[str, Any] = {
        "schema_version": 1,
        "timestamp": utc_iso(now),
        "timestamp_unix": now,
        "runtime_seconds": round(time.monotonic() - started, 3),
        "overall_status": evaluation["overall_status"],
        "kanban": snapshot["kanban"],
        "processes": snapshot["processes"],
        "token_trend": snapshot["token_trend"],
        "trend": evaluation["trend"],
        "signals": evaluation["signals"],
        "alert_message": evaluation["alert_message"],
        "suggested_actions": evaluation["suggested_actions"],
        "safety": {
            "read_only_kanban_db": True,
            "calls_llm": False,
            "spawns_agents": False,
            "auto_recovers": False,
            "writes": [str(args.state), str(args.log), str(args.alert_log)] if not args.no_write_state else [],
        },
    }
    if errors:
        payload["runtime_errors"] = errors

    payload = redact_local_paths(payload)

    if not args.no_write_state:
        write_json(args.state, payload)
        append_jsonl(args.log, {
            "timestamp": payload["timestamp"],
            "overall_status": payload["overall_status"],
            "kanban_counts": payload["kanban"].get("counts", {}),
            "alert_message": payload.get("alert_message"),
            "signal_codes": [s["code"] for s in payload.get("signals", [])],
        })
        if payload.get("alert_message"):
            append_jsonl(args.alert_log, {
                "timestamp": payload["timestamp"],
                "overall_status": payload["overall_status"],
                "alert_message": payload["alert_message"],
                "suggested_actions": payload.get("suggested_actions", [])[:6],
            })

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(human_summary(payload))

    if payload["overall_status"] == "CRITICAL":
        return int(args.critical_exit_code)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
