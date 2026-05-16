from __future__ import annotations

import importlib.util
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

WATCHDOG = Path(__file__).with_name("watchdog.py")
FIXTURES = Path(__file__).with_name("fixtures")


def load_watchdog_module() -> Any:
    spec = importlib.util.spec_from_file_location("team_dashboard_watchdog", WATCHDOG)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_watchdog(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(WATCHDOG), "--once", "--json", *args],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def test_detects_dispatcher_loop_missing_when_gateway_present() -> None:
    result = run_watchdog(
        "--fixture",
        str(FIXTURES / "dispatcher_loop_missing_but_gateway_present.json"),
        "--no-write-state",
    )

    assert result.returncode == 2, result.stderr
    payload = json.loads(result.stdout)
    signals = {signal["code"]: signal for signal in payload["signals"]}
    assert payload["overall_status"] == "CRITICAL"
    assert signals["DISPATCHER_MISSING"]["status"] == "CRITICAL"
    assert "gateway is present" in signals["DISPATCHER_MISSING"]["message"]


def test_json_output_and_state_redact_local_absolute_paths(tmp_path: Path) -> None:
    state = tmp_path / "state.json"
    log = tmp_path / "watchdog.log"
    alert_log = tmp_path / "alerts.log"
    result = run_watchdog(
        "--fixture",
        str(FIXTURES / "dispatcher_loop_missing_but_gateway_present.json"),
        "--state",
        str(state),
        "--log",
        str(log),
        "--alert-log",
        str(alert_log),
    )

    assert result.returncode == 2, result.stderr
    output = result.stdout
    state_output = state.read_text(encoding="utf-8")
    for text in (output, state_output):
        assert "/home/" not in text
        assert "/mnt/" not in text
        assert "/tmp/" not in text
        assert "<path>" in text


def test_process_scan_does_not_persist_cmdline_secrets_to_outputs(tmp_path: Path) -> None:
    watchdog = load_watchdog_module()
    proc_root = tmp_path / "proc"
    proc = proc_root / "123"
    proc.mkdir(parents=True)
    proc.joinpath("cmdline").write_bytes(
        b"hermes\x00gateway\x00--api-key\x00sk-test\x00--token\x00abc\x00Authorization:\x00Bearer\x00xyz\x00"
    )
    scan = watchdog.scan_processes(proc_root)
    assert scan["gateway_present"] is True
    assert scan["related_processes"] == [{"pid": 123, "role": "gateway", "markers": ["gateway", "hermes"]}]

    fixture = tmp_path / "secret_cmdline_fixture.json"
    fixture.write_text(
        json.dumps(
            {
                "counts": {"todo": 0, "ready": 1, "running": 0, "blocked": 0, "done": 0},
                "oldest_by_status": {"ready": 1},
                "last_dispatch_event_at": None,
                "processes": scan,
                "token_trend": {"status": "OK", "task_level": "UNKNOWN", "hourly": [], "peak_tokens_per_hour": 0},
            }
        ),
        encoding="utf-8",
    )
    state = tmp_path / "state.json"
    log = tmp_path / "watchdog.log"
    alert_log = tmp_path / "alerts.log"
    result = run_watchdog(
        "--fixture",
        str(fixture),
        "--state",
        str(state),
        "--log",
        str(log),
        "--alert-log",
        str(alert_log),
    )

    assert result.returncode == 2, result.stderr
    payload = json.loads(result.stdout)
    assert "cmd" not in payload["processes"]["related_processes"][0]
    combined_outputs = "\n".join(
        [
            result.stdout,
            state.read_text(encoding="utf-8"),
            log.read_text(encoding="utf-8"),
            alert_log.read_text(encoding="utf-8"),
        ]
    )
    for secret in ("sk-test", "--api-key", "abc", "--token", "Authorization:", "Bearer", "xyz"):
        assert secret not in combined_outputs


def test_missing_explicit_db_does_not_create_file(tmp_path: Path) -> None:
    missing_db = tmp_path / "missing" / "kanban.db"

    result = run_watchdog(
        "--db",
        str(missing_db),
        "--no-write-state",
        "--critical-exit-code",
        "0",
    )

    assert result.returncode == 0, result.stderr
    assert not missing_db.exists()
    payload = json.loads(result.stdout)
    assert payload["kanban"]["errors"] == ["kanban.db not found"]


def test_token_spike_evidence_is_aggregate_and_sanitized(tmp_path: Path) -> None:
    kanban_db = tmp_path / "kanban.db"
    with sqlite3.connect(kanban_db) as conn:
        conn.execute(
            "CREATE TABLE tasks ("
            "id TEXT, assignee TEXT, status TEXT, created_at INTEGER, started_at INTEGER, "
            "completed_at INTEGER, claim_expires INTEGER, worker_pid INTEGER, last_heartbeat_at INTEGER, "
            "current_run_id INTEGER, max_runtime_seconds INTEGER)"
        )
        conn.execute("CREATE TABLE task_events (id INTEGER PRIMARY KEY, task_id TEXT, run_id INTEGER, kind TEXT, created_at INTEGER)")
        conn.execute(
            "CREATE TABLE task_runs ("
            "id INTEGER, task_id TEXT, profile TEXT, status TEXT, outcome TEXT, started_at INTEGER, ended_at INTEGER, error TEXT)"
        )
    state_db = tmp_path / "state.db"
    now = 1_700_000_000
    sensitive_title = "deploy /mnt/ssd/secret api_key=abc123"
    with sqlite3.connect(state_db) as conn:
        conn.execute(
            "CREATE TABLE sessions ("
            "id TEXT, title TEXT, source TEXT, model TEXT, started_at INTEGER, "
            "input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER, "
            "cache_write_tokens INTEGER, reasoning_tokens INTEGER)"
        )
        conn.execute(
            "INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                "session-secret-id",
                sensitive_title,
                "telegram-private-chat",
                "provider/private-model",
                now,
                1_600_000,
                25_000,
                0,
                0,
                0,
            ),
        )

    result = run_watchdog(
        "--db",
        str(kanban_db),
        "--state-db",
        str(state_db),
        "--lookback-seconds",
        "999999999",
        "--no-write-state",
    )

    assert result.returncode == 2, result.stderr
    payload = json.loads(result.stdout)
    token = payload["token_trend"]
    assert token["source"] == "state_db"
    assert token["peak_tokens_per_hour"] == 1_625_000
    assert len(token["hourly"]) == 1
    token_json = json.dumps(token, ensure_ascii=False)
    assert "top_sessions" not in token
    assert "session-secret-id" not in token_json
    assert sensitive_title not in token_json
    assert "telegram-private-chat" not in token_json
    assert "provider/private-model" not in token_json
    signals = {signal["code"]: signal for signal in payload["signals"]}
    assert signals["TOKEN_SPIKE"]["data"] == {"peak_tokens_per_hour": 1_625_000, "task_level": "UNKNOWN"}


def test_todo_not_decreasing_uses_stateful_previous_counts(tmp_path: Path) -> None:
    previous_state = tmp_path / "state.json"
    previous_state.write_text(
        json.dumps({
            "timestamp_unix": 1,
            "kanban": {"counts": {"todo": 8, "ready": 3, "running": 0, "blocked": 2, "done": 12}},
        }),
        encoding="utf-8",
    )

    result = run_watchdog(
        "--fixture",
        str(FIXTURES / "queue_stalled.json"),
        "--state",
        str(previous_state),
        "--no-write-state",
    )

    assert result.returncode == 2, result.stderr
    payload = json.loads(result.stdout)
    signals = {signal["code"]: signal for signal in payload["signals"]}
    assert "TODO_NOT_DECREASING" in signals
    assert signals["TODO_NOT_DECREASING"]["data"]["deltas"]["todo"] >= 0
    assert signals["TODO_NOT_DECREASING"]["data"]["deltas"]["done"] <= 0
