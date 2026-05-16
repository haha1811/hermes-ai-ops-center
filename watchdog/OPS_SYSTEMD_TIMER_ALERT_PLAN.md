# Hermes AI Team Watchdog — Ops systemd/timer/alert 維運規劃

任務：t_20bc5130
父任務：t_822b6e96
狀態：規劃草案；未安裝、未啟用、未改 systemd/gateway/dispatcher/Caddy/firewall/secrets。

## 0. 安全邊界

Phase 1/2 預設只做 read-only health check 與告警輸出：

- 不寫入 Kanban DB；只允許 `hermes kanban stats --json` 或 SQLite `mode=ro`。
- 不呼叫 LLM、不 spawn agent、不 dispatch/reclaim/reassign/unblock/re-dispatch。
- 不自動重啟 `hermes-gateway`、dispatcher、Docker、Caddy、firewall。
- auto re-dispatch 預設關閉；只能列為 Phase 3 optional，且需班長人工批准、audit log、單次上限與 risk guard。
- WhatsApp alert 預設不啟用；先寫 local log / stdout / dashboard badge。若要 WhatsApp，需明確指定 deliver target 後再開。
- token trend 沒有穩定 read-only 來源時必須回報 `UNKNOWN`，不可估算。

## 1. 建議部署方式

首選：systemd user timer + bounded script。

原因：
- 不依賴 Hermes LLM runtime；避免 watchdog 自身消耗 token。
- systemd 提供 timer、timeout、journal、failure exit 狀態與 enable/disable/rollback。
- 可用 `flock` 做互斥，避免重入。
- log / state 固定在 repo-local `local/team_dashboard/watchdog/`，低風險、可回復。

備選：Hermes cron no_agent script。

適用情境：
- 需要把非空 stdout 直接送到 gateway target。
- 已有明確 delivery target，例如 `whatsapp:<chat_id>`，且接受由 Hermes scheduler 管理。

不建議作為 Phase 1/2 預設：
- Hermes cron delivery 若用 `origin` 可能沒有可解析 target。
- alert 發送路徑可能與 gateway/dispatcher 同故障域。

## 2. 目錄與檔案規劃

建議 runtime 檔案：

- `/mnt/ssd/hermes/hermes-agent/local/team_dashboard/watchdog/watchdog.py`
- `/mnt/ssd/hermes/hermes-agent/local/team_dashboard/watchdog/state.json`
- `/mnt/ssd/hermes/hermes-agent/local/team_dashboard/watchdog/watchdog.log`
- `/mnt/ssd/hermes/hermes-agent/local/team_dashboard/watchdog/watchdog.alerts.log`
- `/mnt/ssd/hermes/hermes-agent/local/team_dashboard/watchdog/watchdog.lock`
- `/mnt/ssd/hermes/hermes-agent/local/team_dashboard/watchdog/OPS_SYSTEMD_TIMER_ALERT_PLAN.md`

systemd user units：

- `/home/haha/.config/systemd/user/hermes-team-watchdog.service`
- `/home/haha/.config/systemd/user/hermes-team-watchdog.timer`

logrotate user config：

- `/home/haha/.config/logrotate.d/hermes-team-watchdog`

## 3. 執行頻率、timeout、互斥

建議 Phase 1/2：

- timer：每 2 分鐘執行一次，開機/登入後延遲 1 分鐘。
- `RandomizedDelaySec=15s`：避免與 dispatcher interval 完全同相位。
- watchdog script timeout：15 秒。
- systemd service `TimeoutStartSec=25s`：給 shell wrapper / Python 啟動緩衝。
- lock：`flock -n watchdog.lock`，若前次未結束，立即跳過並寫 `SKIP_LOCKED`。
- exit code：
  - `0`：OK / WARN / UNKNOWN，已輸出狀態。
  - `2`：CRITICAL，需 alert。
  - `3`：watchdog runtime error / DB read error / CLI unavailable。

注意：systemd 預設不會因 exit 2/3 自動 restart；這是預期，避免告警迴圈或自動修復。

## 4. systemd user service 草案

檔案：`~/.config/systemd/user/hermes-team-watchdog.service`

```ini
[Unit]
Description=Hermes AI Team Watchdog read-only health check
Documentation=file:/mnt/ssd/hermes/hermes-agent/local/team_dashboard/watchdog/OPS_SYSTEMD_TIMER_ALERT_PLAN.md
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
WorkingDirectory=/mnt/ssd/hermes/hermes-agent
Environment=HERMES_HOME=/mnt/ssd/hermes
Environment=PYTHONUNBUFFERED=1
# 只做一次 bounded read-only 檢查；不重啟 gateway/dispatcher，不寫 Kanban DB。
ExecStart=/usr/bin/flock -n /mnt/ssd/hermes/hermes-agent/local/team_dashboard/watchdog/watchdog.lock /usr/bin/timeout 20s /mnt/ssd/hermes/hermes-agent/venv/bin/python /mnt/ssd/hermes/hermes-agent/local/team_dashboard/watchdog/watchdog.py --once --json --state /mnt/ssd/hermes/hermes-agent/local/team_dashboard/watchdog/state.json --log /mnt/ssd/hermes/hermes-agent/local/team_dashboard/watchdog/watchdog.log --alert-log /mnt/ssd/hermes/hermes-agent/local/team_dashboard/watchdog/watchdog.alerts.log
TimeoutStartSec=25s
Nice=10
IOSchedulingClass=best-effort
IOSchedulingPriority=7
# read-only watchdog 不需要 restart；timer 下一輪會再執行。
Restart=no

[Install]
WantedBy=default.target
```

若 builder 最終 CLI 參數不同，Ops 安裝前需以 `watchdog.py --help` 對齊。

## 5. systemd user timer 草案

檔案：`~/.config/systemd/user/hermes-team-watchdog.timer`

```ini
[Unit]
Description=Run Hermes AI Team Watchdog every 2 minutes

[Timer]
OnBootSec=1min
OnUnitActiveSec=2min
RandomizedDelaySec=15s
AccuracySec=10s
Persistent=false
Unit=hermes-team-watchdog.service

[Install]
WantedBy=timers.target
```

`Persistent=false` 是刻意選擇：主機離線期間不要補跑大量 watchdog 檢查。

## 6. local alert wrapper 草案（可選）

若希望 CRITICAL 時 stdout 給 systemd journal，同時寫 alert log，可由 `watchdog.py` 直接支援；若不支援，可加 wrapper：

檔案：`local/team_dashboard/watchdog/run_watchdog_once.sh`

```bash
#!/usr/bin/env bash
set -euo pipefail
ROOT=/mnt/ssd/hermes/hermes-agent
WD="$ROOT/local/team_dashboard/watchdog"
PY="$ROOT/venv/bin/python"
mkdir -p "$WD"

set +e
/usr/bin/flock -n "$WD/watchdog.lock" /usr/bin/timeout 20s "$PY" "$WD/watchdog.py" \
  --once --json \
  --state "$WD/state.json" \
  --log "$WD/watchdog.log" \
  --alert-log "$WD/watchdog.alerts.log"
rc=$?
set -e

case "$rc" in
  0) exit 0 ;;
  1) echo "WARN: watchdog exited 1; inspect $WD/watchdog.log" | tee -a "$WD/watchdog.alerts.log"; exit 1 ;;
  2) echo "CRITICAL: watchdog detected critical health issue; inspect $WD/watchdog.alerts.log" | tee -a "$WD/watchdog.alerts.log"; exit 2 ;;
  124) echo "CRITICAL: watchdog timeout after 20s" | tee -a "$WD/watchdog.alerts.log"; exit 3 ;;
  *) echo "CRITICAL: watchdog runtime failure rc=$rc" | tee -a "$WD/watchdog.alerts.log"; exit 3 ;;
esac
```

若使用 wrapper，service `ExecStart` 改為：

```ini
ExecStart=/mnt/ssd/hermes/hermes-agent/local/team_dashboard/watchdog/run_watchdog_once.sh
```

## 7. log rotation / 保留策略

建議使用 user crontab 或每日手動 logrotate；不建議為此新增 root/system logrotate。

檔案：`~/.config/logrotate.d/hermes-team-watchdog`

```conf
/mnt/ssd/hermes/hermes-agent/local/team_dashboard/watchdog/watchdog.log
/mnt/ssd/hermes/hermes-agent/local/team_dashboard/watchdog/watchdog.alerts.log {
    size 2M
    rotate 5
    compress
    delaycompress
    missingok
    notifempty
    copytruncate
    dateext
}
```

低風險執行方式（每日一次）：

```bash
mkdir -p /home/haha/.config/logrotate.d /home/haha/.local/state/logrotate
/usr/sbin/logrotate -s /home/haha/.local/state/logrotate/hermes-team-watchdog.status /home/haha/.config/logrotate.d/hermes-team-watchdog
```

若要排程 logrotate，使用 idempotent crontab rewrite，不盲目 append：

```bash
tmp=$(mktemp)
(crontab -l 2>/dev/null | grep -v 'hermes-team-watchdog.status' || true) > "$tmp"
printf '%s\n' '17 3 * * * /usr/sbin/logrotate -s /home/haha/.local/state/logrotate/hermes-team-watchdog.status /home/haha/.config/logrotate.d/hermes-team-watchdog >/dev/null 2>&1' >> "$tmp"
crontab "$tmp"
rm -f "$tmp"
crontab -l | grep 'hermes-team-watchdog.status'
```

## 8. alert delivery 設計

### Phase 1：local only（預設）

- `watchdog.log`：每輪 JSONL summary，供 dashboard ingestion。
- `watchdog.alerts.log`：WARN/CRITICAL/UNKNOWN 摘要，人工 tail。
- systemd journal：`journalctl --user -u hermes-team-watchdog.service`。
- dashboard badge：後續 NOC 只讀 `state.json` / JSON endpoint 顯示 health badge。

### Phase 2：Hermes cron no_agent（需明確批准）

概念：no_agent script 只在 CRITICAL 時輸出一行告警；空 stdout 則靜默。

建立範例（不要直接執行，需先指定真實 deliver target）：

```python
cronjob(
    action="create",
    name="hermes-team-watchdog-alert",
    schedule="every 2m",
    repeat=None,
    no_agent=True,
    script="/home/haha/.hermes/profiles/ops/scripts/hermes_team_watchdog_alert.sh",
    deliver="whatsapp:<explicit_chat_id>"
)
```

script 行為：
- 呼叫 watchdog `--once --json`。
- OK/WARN/UNKNOWN：可選擇空 stdout 或只寫 local log。
- CRITICAL/runtime error：stdout 輸出 1-5 行 sanitized 摘要。
- 不印出 secrets、raw task body、完整 traceback、完整 log。

### Phase 3：WhatsApp alert（手動批准後）

前置驗證：

```bash
hermes gateway status
# 若要查 target，先用 send_message list 或 gateway 平台設定確認；不要猜 chat id。
```

發送內容格式建議：

```text
[Hermes Watchdog] CRITICAL: QUEUE_STALLED
ready_age=742s running=0 blocked=3 done_delta=0
建議：檢查 hermes gateway status；查看 dashboard blocked/running；不要自動 restart。
log=/mnt/ssd/hermes/hermes-agent/local/team_dashboard/watchdog/watchdog.alerts.log
```

## 9. 異常分類與建議動作

| 分類 | 判斷 | 建議動作 | 禁止自動動作 |
|---|---|---|---|
| DISPATCHER_MISSING | gateway/dispatcher process 不存在 | 人工查 `hermes gateway status`、`journalctl --user -u hermes-gateway` | 不自動 restart |
| QUEUE_STALLED | ready age > threshold 且 running=0 | 看 dashboard / kanban stats，人工 dry-run dispatch 診斷 | 不自動 dispatch/reclaim |
| NO_PROGRESS_DONE | DONE 長時間未增加且 TODO/ready 堆積 | 檢查 worker logs、最新 task_events | 不自動派新 agent |
| BLOCKED_PILEUP | blocked 數增加或超過門檻 | 列 task id/assignee/age，請人類回覆 blocker | 不自動 unblock |
| STALE_RUNNING | running 超過 max_runtime/claim TTL | 檢查該 worker PID/log | 不自動 kill/reassign |
| WORKER_CRASH_OR_TIMEOUT | recent runs 連續 crashed/timed_out | reviewer/ops 檢查錯誤摘要與 profile env | 不自動重跑高風險任務 |
| TOKEN_TREND_UNKNOWN | 無穩定 read-only token source | 顯示 UNKNOWN；不當成 OK | 不估算 token |
| TOKEN_SPIKE | token source 可用且超門檻 | 暫停新高成本工作需人工決策 | 不自動改 model/provider |
| DB_READ_ERROR | CLI/SQLite read-only 失敗 | 檢查 DB path/permission/schema | 不修 DB |
| LOG_READ_ERROR | gateway/worker log 讀取失敗 | 回報 log path 不可讀 | 不 chmod/chown |

## 10. 安裝命令草案（需人工批准後才執行）

Preflight：

```bash
cd /mnt/ssd/hermes/hermes-agent
pwd
git status --short
test -x venv/bin/python && venv/bin/python --version
venv/bin/hermes kanban stats --json >/tmp/hermes-kanban-stats.json && head -c 500 /tmp/hermes-kanban-stats.json
venv/bin/python -m py_compile local/team_dashboard/watchdog/watchdog.py
venv/bin/python local/team_dashboard/watchdog/watchdog.py --once --json --state local/team_dashboard/watchdog/state.json
systemctl --user status hermes-gateway --no-pager || true
```

安裝 user unit：

```bash
mkdir -p /home/haha/.config/systemd/user
install -m 0644 /tmp/hermes-team-watchdog.service /home/haha/.config/systemd/user/hermes-team-watchdog.service
install -m 0644 /tmp/hermes-team-watchdog.timer /home/haha/.config/systemd/user/hermes-team-watchdog.timer
systemctl --user daemon-reload
systemctl --user start hermes-team-watchdog.service
systemctl --user status hermes-team-watchdog.service --no-pager
systemctl --user enable --now hermes-team-watchdog.timer
systemctl --user list-timers --all | grep hermes-team-watchdog
```

注意：上述 `/tmp/*.service` 應由 reviewer/ops 確認內容後再 install。

## 11. 驗證命令

單次執行驗證：

```bash
cd /mnt/ssd/hermes/hermes-agent
/usr/bin/flock -n local/team_dashboard/watchdog/watchdog.lock /usr/bin/timeout 20s venv/bin/python local/team_dashboard/watchdog/watchdog.py --once --json --state local/team_dashboard/watchdog/state.json --log local/team_dashboard/watchdog/watchdog.log --alert-log local/team_dashboard/watchdog/watchdog.alerts.log
rc=$?; echo "watchdog rc=$rc"
test -s local/team_dashboard/watchdog/state.json
python -m json.tool local/team_dashboard/watchdog/state.json >/tmp/watchdog-state.pretty.json
 tail -n 20 local/team_dashboard/watchdog/watchdog.log
```

systemd 驗證：

```bash
systemctl --user daemon-reload
systemctl --user start hermes-team-watchdog.service
systemctl --user show hermes-team-watchdog.service -p ActiveState -p SubState -p ExecMainStatus -p Result --no-pager
journalctl --user -u hermes-team-watchdog.service -n 80 --no-pager
systemctl --user list-timers --all | grep hermes-team-watchdog
```

互斥驗證：

```bash
cd /mnt/ssd/hermes/hermes-agent
(
  flock -n local/team_dashboard/watchdog/watchdog.lock sleep 15
) &
sleep 1
systemctl --user start hermes-team-watchdog.service || true
journalctl --user -u hermes-team-watchdog.service -n 40 --no-pager
wait
```

期望：第二次執行因 lock unavailable 快速跳過或非 0，但不產生重入。

告警驗證（fixture/dry-run，需 builder 支援）：

```bash
venv/bin/python local/team_dashboard/watchdog/watchdog.py --once --fixture tests/fixtures/watchdog/dispatcher_missing.json --json
venv/bin/python local/team_dashboard/watchdog/watchdog.py --once --fixture tests/fixtures/watchdog/queue_stalled.json --json
venv/bin/python local/team_dashboard/watchdog/watchdog.py --once --fixture tests/fixtures/watchdog/blocked_pileup.json --json
```

## 12. 回滾命令

停用 timer/service：

```bash
systemctl --user disable --now hermes-team-watchdog.timer || true
systemctl --user stop hermes-team-watchdog.service || true
systemctl --user reset-failed hermes-team-watchdog.service || true
systemctl --user daemon-reload
systemctl --user list-timers --all | grep hermes-team-watchdog || true
```

移除 units：

```bash
rm -f /home/haha/.config/systemd/user/hermes-team-watchdog.service
rm -f /home/haha/.config/systemd/user/hermes-team-watchdog.timer
systemctl --user daemon-reload
```

移除 logrotate 排程：

```bash
tmp=$(mktemp)
(crontab -l 2>/dev/null | grep -v 'hermes-team-watchdog.status' || true) > "$tmp"
crontab "$tmp"
rm -f "$tmp"
crontab -l | grep 'hermes-team-watchdog.status' || true
```

保留 state/log 以供事後分析；若班長確認可刪：

```bash
rm -f /mnt/ssd/hermes/hermes-agent/local/team_dashboard/watchdog/watchdog.lock
# 不預設刪 state/log；需要時人工備份後刪除。
```

## 13. Ops preflight / 變更 / 驗證 / 風險摘要

Preflight：
- 確認 repo：`/mnt/ssd/hermes/hermes-agent`。
- 確認 watchdog.py 已由 builder 建置並通過 py_compile / fixture。
- 確認 `venv/bin/hermes kanban stats --json` 可用。
- 確認不需 Caddy/firewall/public exposure/secrets 變更。
- 確認班長是否批准安裝 systemd user timer 與是否啟用 WhatsApp alert。

變更：
- Phase 1 建議只新增 systemd user service/timer 與 logrotate config。
- 不改 gateway/dispatcher service unit。
- 不改 production Caddy/firewall/nftables。

驗證：
- 單次 watchdog 在 20 秒內結束。
- `state.json` 為合法 JSON。
- `watchdog.log` 追加 JSONL。
- systemd service oneshot 可手動 start。
- timer 出現在 `systemctl --user list-timers --all`。
- lock 測試證明不重入。
- fixture/dry-run 可覆蓋 OK/WARN/CRITICAL/UNKNOWN。

風險：
- 若 watchdog.py 尚未完成，units 只能作為草案不可安裝。
- 若 WhatsApp alert 目標未明確，cron/no_agent delivery 不可啟用。
- 若 gateway 故障，Hermes cron/gateway alert 可能同時失效；local log 與 systemd journal 是最低依賴告警面。
- 若閾值過低可能造成告警疲勞；建議先 local-only 觀察 24 小時再開外送告警。
