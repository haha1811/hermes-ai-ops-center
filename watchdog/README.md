# Hermes AI Team Watchdog

Read-only、script-only 的 Hermes Kanban Agent Team runtime health watchdog。

這個目錄目前是 Watchdog MVP / Ops 文件與本機執行素材；它不代表已經安裝或啟用任何 systemd timer、Hermes cron job、WhatsApp/Telegram/Discord/Email alert、Caddy/firewall/systemd 變更。

## 1. 安全邊界（先讀）

Watchdog 的設計目標是「一次 bounded 檢查」而不是長駐 agent loop：

- 只讀 Kanban DB：SQLite 以 `mode=ro` 開啟，或讀取 `--fixture` 測試資料。
- 不寫入 Kanban DB。
- 不呼叫 LLM；不消耗推理 token。
- 不 spawn agent。
- 不 dispatch / reclaim / reassign / unblock / kill worker / restart gateway；不自動 re-dispatch。
- 不修改 Caddy、firewall/nftables、systemd unit、Docker、public exposure 或 secrets。
- 預設只把狀態寫到呼叫者指定的 local state/log 檔案。
- 由外層呼叫者用 `/usr/bin/timeout` 限制 runtime，避免卡住。
- 排程與外送告警都需要班長明確授權後才能啟用；文件中的 systemd / cron 片段是草案，不要直接當作已部署狀態。

## 2. 檔案

- `watchdog.py`：單次 read-only health probe。
- `README.md`：使用者操作與告警處理說明。
- `OPS_SYSTEMD_TIMER_ALERT_PLAN.md`：Ops 部署、timer、alert、rollback 規劃草案。
- `AI_PRODUCER_WORKFLOW_RUNTIME_ROLLOUT.md`：Workflow Runtime / AI Producer 分階段 rollout、metrics、kill switch 與 operator inspection runbook。
- `fixtures/*.json`：dry-run 用異常 fixture。
- `state.json`：最新 local watchdog state，執行後產生。
- `watchdog.log`：每輪 JSONL summary log，執行後產生。
- `watchdog.alerts.log`：非 OK 狀態的 JSONL alert log，執行後產生。

## 3. 從零開始：手動執行一次檢查

在 repo root 執行：

```bash
cd /mnt/ssd/hermes/hermes-agent
```

先看 CLI 參數：

```bash
venv/bin/python local/team_dashboard/watchdog/watchdog.py --help
```

建議先用不寫檔的人類可讀模式：

```bash
/usr/bin/timeout 20s venv/bin/python local/team_dashboard/watchdog/watchdog.py \
  --once \
  --no-write-state
```

需要 machine-readable JSON 與 local state/log 時：

```bash
/usr/bin/timeout 20s venv/bin/python local/team_dashboard/watchdog/watchdog.py \
  --once --json \
  --state local/team_dashboard/watchdog/state.json \
  --log local/team_dashboard/watchdog/watchdog.log \
  --alert-log local/team_dashboard/watchdog/watchdog.alerts.log
```

若 production DB 不在預設位置，可明確指定 read-only 來源：

```bash
/usr/bin/timeout 20s venv/bin/python local/team_dashboard/watchdog/watchdog.py \
  --once --json \
  --db /mnt/ssd/hermes/kanban.db \
  --state-db /mnt/ssd/hermes/state.db \
  --state local/team_dashboard/watchdog/state.json \
  --log local/team_dashboard/watchdog/watchdog.log \
  --alert-log local/team_dashboard/watchdog/watchdog.alerts.log
```

## 4. Dry-run：不用 live DB 驗證異常輸出

Fixture dry-run 不讀 live Kanban DB，也不需要 gateway/dispatcher 真的故障。建議 reviewer / operator 先用這些指令熟悉輸出。

Queue 卡住：

```bash
venv/bin/python local/team_dashboard/watchdog/watchdog.py \
  --once --json \
  --fixture local/team_dashboard/watchdog/fixtures/queue_stalled.json \
  --no-write-state
```

Blocked pileup：

```bash
venv/bin/python local/team_dashboard/watchdog/watchdog.py \
  --once --json \
  --fixture local/team_dashboard/watchdog/fixtures/blocked_pileup.json \
  --no-write-state
```

Dispatcher / gateway missing：

```bash
venv/bin/python local/team_dashboard/watchdog/watchdog.py \
  --once --json \
  --fixture local/team_dashboard/watchdog/fixtures/dispatcher_missing.json \
  --no-write-state
```

只看人類摘要時移除 `--json`：

```bash
venv/bin/python local/team_dashboard/watchdog/watchdog.py \
  --once \
  --fixture local/team_dashboard/watchdog/fixtures/queue_stalled.json \
  --no-write-state
```

## 5. 如何看結果

人類可讀輸出大致包含：

```text
Hermes Watchdog <OK|UNKNOWN|WARN|CRITICAL> @ <timestamp>
counts: todo=<n> ready=<n> running=<n> blocked=<n> done=<n>
[Hermes Watchdog] <severity>: <signal_codes> todo=... ready=... running=... blocked=... done=...
- <severity> <signal_code>: <message>
suggested actions:
- <action>
```

JSON 輸出重要欄位：

- `overall_status`：整體狀態，取所有 signals 的最高嚴重度。
- `kanban.counts`：todo / ready / running / blocked / done / triage 數量。
- `processes.gateway_present`：是否看到 Hermes gateway process。
- `token_trend.status`：session-level token trend 是否可讀；task-level token mapping 目前刻意為 `UNKNOWN`。
- `trend.deltas`：與前一次 `state.json` 相比的 counts 變化。
- `signals[]`：偵測到的 signal，每筆含 `code`、`status`、`message`、`data`。
- `alert_message`：可外送的短摘要；不包含 raw task body、secrets、完整 traceback 或完整 log。
- `suggested_actions[]`：人工處置建議。
- `safety`：本輪是否 read-only、是否呼叫 LLM、是否 spawn agent、是否寫入 local 檔案；JSON/state/live 輸出會將 `/home`、`/mnt`、`/tmp` 等本機絕對路徑改成 `<path>`。

狀態語意：

- `OK`：沒有 signal 跨過 threshold。
- `UNKNOWN`：某個 read-only 來源缺失或不能安全判斷；不等於系統故障，但需要知道可觀測性不足。
- `WARN`：已跨警戒 threshold，但還不足以判定團隊無法前進。
- `CRITICAL`：dispatcher / queue / worker / blocked / crash 等訊號顯示團隊可能無法正常前進。

Exit code：

- `0`：成功產生 `OK` / `WARN` / `UNKNOWN`。
- `2`：偵測到 `CRITICAL`，可用 `--critical-exit-code` 調整。
- `124`：外層 `/usr/bin/timeout` 逾時。
- 其他非 0：Python/runtime/wrapper 失敗，不屬於正常 health classification。

## 6. Signals 與預設 thresholds

目前 MVP 使用 `watchdog.py` 內的 `DEFAULT_THRESHOLDS`。此版 CLI 只允許直接覆寫 `--lookback-seconds`；其他 thresholds 若要調整，需修改程式或後續新增設定檔支援，並經 review。

| Threshold key | 預設 | 用途 |
|---|---:|---|
| `lookback_seconds` | 24h | 近期 events / bad runs / token trend 查詢窗口；可用 `--lookback-seconds` 調整。 |
| `dispatch_warn_seconds` | 10m | ready/todo backlog 且 running=0 時的 queue stalled WARN。 |
| `dispatch_critical_seconds` | 30m | backlog、running=0、且沒有近期 dispatch evidence 時的 queue stalled CRITICAL。 |
| `no_progress_warn_seconds` | 30m | 與前次 state 相比，長時間沒有 DONE 增加且 backlog 未降的 WARN。 |
| `no_progress_critical_seconds` | 2h | 上述 no-progress 的 CRITICAL。 |
| `running_heartbeat_warn_seconds` | 20m | running task heartbeat 過舊的 WARN。 |
| `running_heartbeat_critical_seconds` | 60m | running task heartbeat 過舊的 CRITICAL。 |
| `blocked_warn_count` | 3 | blocked task pileup WARN。 |
| `blocked_critical_count` | 8 | blocked task pileup CRITICAL。 |
| `bad_runs_warn_count` | 1 | 近期 worker crash/timeout/spawn failure WARN。 |
| `bad_runs_critical_count` | 2 | 多個近期 worker crash/timeout/spawn failure CRITICAL。 |
| `token_spike_warn_tokens_per_hour` | 500,000 | session-level token hourly peak WARN。 |
| `token_spike_critical_tokens_per_hour` | 1,500,000 | session-level token hourly peak CRITICAL。 |

Signal 對照：

| Signal code | 代表意思 | 常見狀態 |
|---|---|---|
| `DISPATCHER_MISSING` | 沒看到 Hermes gateway process，或 gateway 存在但 Kanban dispatcher loop/process 不存在；Kanban dispatcher 可能無法推進。 | WARN / CRITICAL |
| `QUEUE_STALLED` | todo/ready backlog 存在、running=0、dispatch evidence 太舊或缺失。 | WARN / CRITICAL |
| `NO_PROGRESS_DONE` | 有 backlog，但與前次 state 相比 DONE 沒增加。 | WARN / CRITICAL |
| `TODO_NOT_DECREASING` | 有 backlog，但 TODO 沒下降且 DONE 沒增加。 | WARN / CRITICAL |
| `BLOCKED_PILEUP` | blocked 卡片數超過門檻。 | WARN / CRITICAL |
| `STALE_RUNNING` | running task 超過 max_runtime、claim 過期或 heartbeat 太舊。 | WARN / CRITICAL |
| `WORKER_CRASH_OR_TIMEOUT` | 近期 task_runs 有 crash、timeout、spawn_failed、gave_up。 | WARN / CRITICAL |
| `TOKEN_TREND_UNKNOWN` | 無法安全取得 token trend 或 task-level mapping。 | UNKNOWN |
| `TOKEN_SPIKE` | session-level token usage hourly peak 過高。 | WARN / CRITICAL |
| `DB_READ_ERROR` | Kanban read-only source 讀取錯誤。 | UNKNOWN |
| `PROCESS_SCAN_ERROR` | /proc process scan 部分失敗。 | UNKNOWN |

## 7. 常見 incident 處理

### Queue 卡死 / `QUEUE_STALLED`

判斷：`todo + ready > 0`，但 `running=0`，ready age 或 last dispatch evidence 超過門檻。

先做：

```bash
hermes kanban stats --json
hermes gateway status
journalctl --user -u hermes-gateway -n 120 --no-pager
```

人工檢查：

- Dashboard / Kanban board 上是否大量 ready。
- task_events 是否仍有 `claimed` / `spawned` / `promoted`。
- gateway 是否還在跑 dispatcher loop。
- 是否所有 worker profile 都因 spawn failure 或 credential/config 問題無法啟動。

不要讓 watchdog 自動 dispatch、reclaim、unblock 或 restart gateway；若需要操作，先由人類確認範圍。

### Worker crash / timeout / spawn failure / `WORKER_CRASH_OR_TIMEOUT`

判斷：近期 `task_runs` outcome 包含 `crashed`、`timed_out`、`spawn_failed`、`gave_up`。

先做：

```bash
hermes kanban stats --json
journalctl --user -u hermes-gateway -n 160 --no-pager
```

人工檢查：

- 失敗 run 的 `profile` 與錯誤摘要。
- 是否是 profile config、缺少 credential、PATH/venv、workspace 權限、OOM 或 max_runtime 太短。
- 是否已有 reviewer comment 或 block reason 指出同一問題。

不要自動重跑高風險任務；先修 profile/env 或縮小任務，再由人類重新派工。

### Blocked pileup / `BLOCKED_PILEUP`

判斷：blocked task 數量達到 `blocked_warn_count` 或 `blocked_critical_count`。

先做：

```bash
hermes kanban stats --json
# 需要逐張打開 blocked 卡片時，由人工在 dashboard 或 CLI 查看 task thread。
```

人工處置：

- 優先處理等待人類決策、credential、scope approval、review-required 的卡片。
- 對重複 blocker 做合併或由 orchestrator 重新拆卡。
- reviewer approve 後再 unblock；不要由 watchdog 自動 unblock。

### 長時間 no DONE / `NO_PROGRESS_DONE`、`TODO_NOT_DECREASING`

判斷：與前次 `state.json` 相比，超過 no-progress threshold 仍沒有 DONE 增加，且 backlog 沒下降。

先做：

```bash
/usr/bin/timeout 20s venv/bin/python local/team_dashboard/watchdog/watchdog.py \
  --once --json \
  --state local/team_dashboard/watchdog/state.json \
  --log local/team_dashboard/watchdog/watchdog.log \
  --alert-log local/team_dashboard/watchdog/watchdog.alerts.log
```

人工檢查：

- 是否大量卡在 `blocked` 或 `running`。
- 是否 parent dependency 沒完成，導致 todo/ready 不動。
- 是否 dispatcher 有派工但 worker 都 crash/timeout。
- 是否只是大任務正在正常執行；長任務應有 heartbeat。

### Dispatch loop stop / `DISPATCHER_MISSING`

判斷：process scan 沒看到 gateway，且 backlog/running 狀態顯示需要 dispatcher。

先做：

```bash
hermes gateway status
systemctl --user status hermes-gateway.service --no-pager
journalctl --user -u hermes-gateway -n 160 --no-pager
```

人工處置：

- 先確認是不是維護中、profile 切換、或 gateway 以不同 HERMES_HOME 啟動。
- 若真的停掉，需由人類決定是否 restart；watchdog 不自動 restart。
- restart 後重新跑一次 watchdog，確認 `gateway_present` 與 dispatch events 恢復。

### Token spike / `TOKEN_SPIKE`

判斷：`state.db` session-level hourly token aggregate 超過 `token_spike_warn_tokens_per_hour` 或 `token_spike_critical_tokens_per_hour`。這不是 task-level attribution；目前 read-only MVP 無法可靠指出是哪張 Kanban task 消耗 token。

先做：

```bash
hermes insights --days 1 || true
hermes sessions list | head -n 20
hermes kanban stats --json
```

人工處置：

- 先確認是否為預期中的大量 review/build/research 工作，而不是 runaway loop。
- 檢查近期 running / blocked / bad_runs 是否顯示同一 profile 反覆失敗。
- 若要暫停高成本工作、調整 model/provider/token policy，必須由人類決定；watchdog 不自動改模型、不自動停派工。

## 8. Alert 解讀與外送規範

`alert_message` 是短摘要，例如：

```text
[Hermes Watchdog] CRITICAL: QUEUE_STALLED todo=4 ready=2 running=0 blocked=1 done=42
```

解讀方式：

1. 先看 severity：`CRITICAL` 優先於 `WARN`，`UNKNOWN` 代表可觀測性不足。
2. 看 signal code：決定先查 queue、worker、blocked、dispatcher 或 DB/process/token source。
3. 看 counts：判斷是 backlog、running、blocked 還是 done progression 問題。
4. 看 `suggested_actions[]`：只做人工診斷；不要把它當成自動修復指令。
5. 打開 `watchdog.alerts.log` / `watchdog.log` / `state.json` 看完整但已 sanitized 的上下文。

外送告警規範：

- Phase 1 預設 local-only：stdout、`watchdog.log`、`watchdog.alerts.log`、systemd journal。
- Hermes cron `no_agent=True` 或 WhatsApp/Telegram/Discord/Email 外送需要明確批准與 explicit deliver target；不要使用未驗證的 `deliver=origin`。
- 外送內容保持 1–5 行，包含 severity、signal code、counts、建議人工檢查點與 log path。
- 不外送 secrets、raw task body、完整 traceback、完整 log、token/API key、credential path 內容。
- OK/WARN 是否外送需另行決定；建議只有 CRITICAL/runtime error 才外送，避免噪音。

## 9. 排程啟用建議（未啟用）

詳細草案在 `OPS_SYSTEMD_TIMER_ALERT_PLAN.md`。以下命令只作為安裝 runbook；除非班長明確批准，不要建立 unit、enable timer、建立 cron 或外送 alert。

### systemd user timer 安裝流程（批准後）

1. 先完成 preflight：

```bash
cd /mnt/ssd/hermes/hermes-agent
venv/bin/python -m py_compile local/team_dashboard/watchdog/watchdog.py
/usr/bin/timeout 20s venv/bin/python local/team_dashboard/watchdog/watchdog.py \
  --once --json --no-write-state
```

2. 將 `OPS_SYSTEMD_TIMER_ALERT_PLAN.md` 第 4、5 節的 service/timer 草案寫入：

```bash
mkdir -p /home/haha/.config/systemd/user
# install -m 0644 /tmp/hermes-team-watchdog.service /home/haha/.config/systemd/user/hermes-team-watchdog.service
# install -m 0644 /tmp/hermes-team-watchdog.timer /home/haha/.config/systemd/user/hermes-team-watchdog.timer
systemctl --user daemon-reload
systemctl --user start hermes-team-watchdog.service
systemctl --user show hermes-team-watchdog.service -p ActiveState -p SubState -p ExecMainStatus -p Result --no-pager
systemctl --user enable --now hermes-team-watchdog.timer
systemctl --user list-timers --all | grep hermes-team-watchdog
```

3. 回滾方式：

```bash
systemctl --user disable --now hermes-team-watchdog.timer || true
systemctl --user stop hermes-team-watchdog.service || true
systemctl --user reset-failed hermes-team-watchdog.service || true
rm -f /home/haha/.config/systemd/user/hermes-team-watchdog.service
rm -f /home/haha/.config/systemd/user/hermes-team-watchdog.timer
systemctl --user daemon-reload
```

### Hermes cron / no_agent alert（批准後）

只在已確認 explicit delivery target 時使用，不要猜 chat id，也不要使用不可靠的 `deliver=origin`。建議 script 行為：OK/WARN/UNKNOWN 靜默或只寫 local log；CRITICAL / runtime error 才輸出 1–5 行 sanitized alert。

建議分階段：

1. Phase 0：手動 dry-run fixture 與 live single-run。
2. Phase 1：經批准後使用 systemd user timer + bounded script，local-only state/log，不外送。
3. Phase 2：觀察 24 小時後，若有明確 delivery target，再加 Hermes cron `no_agent=True` 或其他外送 wrapper。
4. Phase 3：任何 auto-remediation（restart、reclaim、redispatch、unblock、kill worker、改 model/provider/token policy）都必須另開 scope 並取得批准。

排程時仍需保持：

- `flock` 避免重入。
- `/usr/bin/timeout` 限制單次 runtime。
- `Restart=no` 或等效策略，避免告警迴圈。
- log rotation / retention 有上限。
- rollback 指令與停用方式已驗證。

## 10. Dashboard / CLI 顯示建議（read-only only）

若後續要接 Dashboard，建議只讀 `state.json` 或 `watchdog.log` 最新一筆，顯示：

- badge：`overall_status`。
- counts：todo / ready / running / blocked / done。
- top 3 `signals[].code`。
- 最新 `alert_message`。
- `timestamp` 與 `runtime_seconds`。
- safety flags：`calls_llm=false`、`spawns_agents=false`、`auto_recovers=false`。

不要在本階段新增會寫 Kanban DB、觸發 dispatcher、建立 cron job、restart gateway 或外送訊息的 UI 按鈕。若需要實作 UI，不在本文件 scope 內，需先取得 scope approval。

## 11. 後續維運建議與 NOC roadmap

### 閾值調整

- 先以預設 threshold local-only 觀察至少 24 小時，收集 `watchdog.log` 中的 false positive / false negative。
- 調整順序建議：先調 `blocked_warn_count`、`blocked_critical_count` 與 no-progress 時間，再調 token spike；避免把單次尖峰誤判成 runaway。
- token threshold 目前是 session-level aggregate；若要 task-level attribution，需後續在 Kanban run/session metadata 建立穩定關聯，不能由 watchdog 猜測。
- 每次 threshold 變更都應附上原因、前後值、觀察窗口與 rollback 值。

### 週期檢查

- 每日：檢查 `watchdog.alerts.log` 是否有 CRITICAL/runtime error，確認 log 沒有持續成長異常。
- 每週：抽查 `state.json` schema 是否仍符合 dashboard/README 描述，並跑一次三個 fixture dry-run。
- 每月：檢查 `OPS_SYSTEMD_TIMER_ALERT_PLAN.md` 中的 systemd、cron/no_agent、rollback 指令是否仍與實際 Hermes CLI/config 相容。
- 每次 Hermes Agent 升級後：重新跑 `py_compile`、fixture、live `--once --json --no-write-state`，確認 SQLite schema / sessions token columns 未破壞 read-only probe。

### Dashboard / NOC 後續路線圖

1. Phase A：Dashboard 只讀 `state.json`，顯示 badge、counts、top signals、最後檢查時間與 log path。
2. Phase B：新增 local history chart，來源只讀 `watchdog.log` JSONL，不查 raw secrets/log body。
3. Phase C：NOC alert routing，僅在 explicit target 與 rate limit 批准後啟用 CRITICAL delivery。
4. Phase D：人工 runbook shortcut，例如「打開相關 Kanban task / log 指令」，但仍不做自動 restart/re-dispatch/unblock。
5. Phase E：若要 auto-remediation，另開高風險設計與 review；預設不屬於 watchdog MVP。
