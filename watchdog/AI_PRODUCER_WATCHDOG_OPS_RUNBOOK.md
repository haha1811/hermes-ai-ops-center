# AI Producer / Workflow Watchdog — Ops 監控與回復 Runbook

任務：t_f96a924a
父任務：t_8a6d71ee
狀態：Ops 規劃與操作 runbook；本任務未安裝、未啟用、未修改 Caddy/firewall/nftables/public exposure/production systemd/secrets。

## 0. Scope 與安全原則

本文件定義 AI Producer / Workflow Watchdog 的本機優先運維模型。它的目標是發現 Hermes Kanban 工作流死鎖、review-required 無法收斂、dispatcher starvation、blocked chain、stale running、queue pressure 與 token burn risk，並產出可稽核 recovery action。

硬性安全邊界：

- Phase 1 預設 `WATCHDOG_MODE=dry-run`；只讀 live Kanban DB 或 fixture，僅寫本機 state/log，不改 Kanban DB。
- Phase 2 若啟用 mutate，也只能在明確批准後執行「低風險、可去重、可驗證」的 recovery action；預設仍關閉。
- 不自動 unblock 任意 blocked task。
- 不自動重啟 gateway、dispatcher、Docker、Caddy、firewall/nftables 或 systemd production unit。
- 不 create reviewer task loop；同一 implementation/review target 只允許一條 reviewer recovery path。
- 不重複 heal 同一 task；需受 cooldown、max attempts、max actions per scan 限制。
- 所有 action 都必須有 rule id、finding id、action id/idempotency key、task id、前後狀態與 verification result。
- Dashboard/API 只能 read-only observability；mutation API 或 public exposure 需另案批准。

## 1. 建議 runtime knobs

最小必要 knobs：

```bash
WATCHDOG_MODE=dry-run                 # dry-run | mutate；預設 dry-run
WATCHDOG_DISABLE_AUTO_HEAL=1          # emergency stop；1 時即使 mode=mutate 也不得變更 Kanban DB
WATCHDOG_MAX_ACTIONS_PER_SCAN=2       # 每輪最多套用幾個 mutation；建議 Phase 2 上限 1-2
WATCHDOG_RULE_COOLDOWN_SECONDS=3600   # 同一 rule/finding/action 的 cooldown
WATCHDOG_MAX_ATTEMPTS_PER_TASK=1      # 同一 task 同一 rule 的最多 healing 次數；超過改 escalated
WATCHDOG_SCAN_TIMEOUT_SECONDS=20      # 外層 timeout，不讓 watchdog 長跑
WATCHDOG_LOOKBACK_SECONDS=86400       # 事件/失敗/Token trend 查詢窗口
WATCHDOG_STATE_DIR=local/team_dashboard/watchdog
```

建議 hard stop 判斷順序：

1. `WATCHDOG_DISABLE_AUTO_HEAL=1`：強制 read-only，所有 proposed actions 只記錄，不執行。
2. `WATCHDOG_MODE!=mutate`：dry-run，只輸出 findings/proposals。
3. global cap：`WATCHDOG_MAX_ACTIONS_PER_SCAN` 已達上限則 suppress 後續 action。
4. per-rule cooldown：同一 `rule_id + task_id + target_id` 在 cooldown 內 suppress。
5. per-task attempts：超過 `WATCHDOG_MAX_ATTEMPTS_PER_TASK` 轉 `escalated`。
6. confidence/safety gate：缺 reviewer profile、缺 parent/child edge、block reason 不明、可能 reviewer loop、需要人類決策時，一律 escalate，不 mutate。

## 2. Operational monitoring metrics

每輪 scan 應輸出一筆 JSON summary 到 local JSONL log，並更新 latest state。建議欄位：

| 類別 | Metric | 來源 | 狀態用途 |
|---|---|---|---|
| runtime | `scan_started_at`, `scan_duration_ms`, `exit_code` | watchdog process | 偵測 watchdog 自身卡住或 timeout |
| runtime | `cpu_seconds_user`, `cpu_seconds_system`, `max_rss_kb` | `resource.getrusage()` 或外層 wrapper | 限制 Pi5 上 CPU/記憶體消耗 |
| queue | `counts.todo/ready/running/blocked/done/triage` | Kanban DB read-only | queue pressure 與 deadlock 判斷 |
| queue | `oldest_ready_age_seconds`, `oldest_todo_age_seconds` | Kanban DB | dispatcher starvation 門檻 |
| dispatcher | `last_dispatch_event_age_seconds` | task_events：claimed/spawned/promoted | 判斷 dispatcher 是否有推進 evidence |
| progress | `last_done_age_seconds`, `done_delta_since_last_scan` | tasks/state.json | no progress / recovery latency |
| stale | `stale_running_count`, `max_running_age_seconds`, `heartbeat_age_seconds` | tasks/runs/events | worker 卡住或 heartbeat 過舊 |
| review | `waiting_review_count`, `missing_reviewer_count`, `reviewer_child_existing_count` | comments/events/task_links | review-required 是否有 reviewer path |
| recovery | `findings_count`, `proposed_actions_count`, `actions_applied_count` | analyzer output | 追蹤 recovery volume |
| guardrail | `actions_suppressed_by_cooldown`, `actions_suppressed_by_cap`, `actions_suppressed_by_disable_switch` | guardrail layer | 防 storm/loop 證據 |
| escalation | `escalations_count`, `escalation_reasons[]` | analyzer output | 需要人類處理的 queue |
| token | `session_tokens_per_hour_peak`, `task_token_mapping_status` | state.db read-only / UNKNOWN | token burn risk，不可臆測 |

CPU/RSS 建議 threshold：

- OK：單次 scan < 5 秒，CPU < 3 秒，RSS < 150 MB。
- WARN：scan >= 10 秒或 CPU >= 8 秒或 RSS >= 300 MB。
- CRITICAL：外層 timeout、scan >= 20 秒、RSS >= 600 MB、連續 3 次 runtime error。

Token burn risk：

- 若沒有穩定 read-only token source 或無法 map 到 task，狀態必須是 `UNKNOWN`，不可當 OK。
- WARN：session-level peak >= 500k tokens/hour 或同一 workflow 連續 3 輪 recovery 都需要 LLM review。
- CRITICAL：session-level peak >= 1.5M tokens/hour、或 watchdog 若被設計成 LLM agent loop 而非 script-only，應立即停用 auto-heal。

## 3. Detection rules 與 action policy

| Rule ID | Finding | Threshold / 條件 | Recovery action policy |
|---|---|---|---|
| `dispatcher_starvation` | ready/todo 有 backlog、running=0、近期無 dispatch evidence | WARN：>10m；CRITICAL：>30m | dry-run 只提出診斷；不得自動 restart/dispatch/reclaim |
| `workflow_deadlock` | ready=0、running=0，但 blocked/todo chain 無法因 parent 狀態前進 | CRITICAL：持續 >15m 且 blocked/todo 非空 | 只標 `recovery-required`/escalate；不得自動 unblock |
| `missing_review` | implementation 有 `review-required` handoff，但無非 archived reviewer child linked | WARN：首次發現；CRITICAL：>30m | Phase 2 唯一可考慮 mutation：deduped reviewer child creation；需 profile 存在、idempotency key、父子 edge 驗證 |
| `review_convergence_waiting` | task blocked solely for review-required，reviewer path 已存在 | WARN：>10m | 可記錄 waiting-review；不得 arbitrary unblock；只有 reviewer 完成後才由人類/既有流程 unblock |
| `stale_running` | running 超過 max_runtime/claim TTL/heartbeat threshold | WARN：heartbeat >20m；CRITICAL：>60m 或 max_runtime 超過 | 人工檢查 PID/log；watchdog 不 kill、不 reassign |
| `blocked_pileup` | blocked count 超門檻或持續增加 | WARN：>=3；CRITICAL：>=8 | 產出 task id/assignee/age；需要人類回答 blocker，不自動 unblock |
| `worker_failure_cluster` | 近期 crash/timed_out/spawn_failed/gave_up | WARN：>=1；CRITICAL：>=2 | escalate 到 ops/reviewer；不自動重跑高風險任務 |
| `action_loop_risk` | 同一 finding/action 被 suppress 多次或 attempts exceeded | CRITICAL：attempt > cap 或 cooldown hit >=3 | 停止 auto-heal，要求人工 root cause |

Finding key 建議：

```text
workflow:<rule_id>:<task_id>:<target_id-or-none>
```

Action idempotency key 建議：

```text
watchdog:<rule_id>:<task_id>:<target_id-or-none>:v1
```

## 4. Safe scheduling/deployment model

### Phase 1：local-first dry-run（建議預設）

執行方式：手動或 systemd user timer 草案；不在本任務安裝。

- `watchdog.py --once --json --no-write-state`：純 dry-run，不寫檔。
- `watchdog.py --once --json --state ... --log ... --alert-log ...`：只寫 repo-local state/log。
- 外層必須用 `/usr/bin/timeout`，建議 20 秒。
- 外層應用 `flock -n`，避免 timer 重入。
- `Nice=10` / `IOSchedulingPriority=7`，避免影響 Pi5 上其他服務。

### Phase 2：scheduled dry-run + local alert

可選方案，需人工批准後才安裝：

1. systemd user timer：最佳本機穩定性；journal、timeout、disable/rollback 清楚。
2. Hermes cron `no_agent=True` script：只在 CRITICAL 時 stdout 外送；需 explicit deliver target，避免 `origin` 解析失敗。
3. OS cron fallback：只在 systemd user timer 不適用時使用；必須 idempotent crontab rewrite，不盲目 append。

Phase 2 仍不做 mutation；只把 alert 寫 local log 或送到明確 target。

### Phase 3：bounded mutate（需另案批准）

只允許非常有限的 auto-heal：

- `missing_review` 產生 deduped reviewer child。
- 若 reviewer child 已存在，只更新 audit/comment，不再 create。
- 任何 blocked unblock、dispatcher restart、profile/env repair、service restart 都不屬於自動範圍。

Mutation 前置條件：

- `WATCHDOG_MODE=mutate`
- `WATCHDOG_DISABLE_AUTO_HEAL=0`
- reviewer profile 存在且 assignee 明確。
- idempotency key 尚未成功執行過。
- cooldown 未命中，attempts 未超限，scan cap 未達上限。
- re-read DB 後仍符合 finding；避免 stale scan 導致誤修。

Mutation 後驗證：

- re-read DB。
- 確認 reviewer child 存在且非 archived。
- 確認 parent edge 正確。
- 確認 audit event/comment 記錄完整。
- 若 verification failed，立刻 escalated，不能重試到 storm。

## 5. Alert thresholds 與 cooldown

建議初始值：

| Signal | WARN | CRITICAL | Cooldown |
|---|---:|---:|---:|
| `dispatcher_starvation` | 10m | 30m | 30m |
| `workflow_deadlock` | 15m | 30m | 60m |
| `missing_review` | first scan | 30m | 60m per task |
| `stale_running_heartbeat` | 20m | 60m | 30m per task |
| `blocked_pileup` | 3 blocked | 8 blocked | 30m |
| `worker_failure_cluster` | 1 bad run | 2 bad runs | 30m per profile |
| `token_spike` | 500k/h | 1.5M/h | 60m |
| `watchdog_runtime` | scan >10s | timeout / scan >20s | 15m |

告警內容限制：

- 最多 5 行摘要。
- 包含：severity、rule id、task id、counts、age/threshold、log/state path。
- 不包含：raw task body、secrets、完整 traceback、完整 prompt、完整 session transcript。
- 若是 recovery action，需附 action idempotency key 與 verification result。

Cooldown 行為：

- 同一 `rule_id + task_id + target_id` 在 cooldown 內不重複外送 alert。
- suppressed 次數要寫入 state/log，方便知道不是沒有偵測到。
- cooldown 連續命中 >=3 次且仍 CRITICAL，升級為 `escalated`，但不要自動擴大修復。

## 6. Recovery-required / deadlocked / escalated runbook

### A. `recovery-required`

定義：watchdog 找到可能可修復狀態，但 mutation gate 未開、資料不足或需要人類批准。

Operator 步驟：

```bash
cd /mnt/ssd/hermes/hermes-agent
venv/bin/python local/team_dashboard/watchdog/watchdog.py --once --json --no-write-state
hermes kanban show <task_id> --json
hermes kanban stats --json
```

判斷：

- 若缺 reviewer child：確認 implementation handoff 是否真的是 review-required，且 reviewer profile 可用。
- 若 blocked reason 不明：詢問原 worker / 班長，不自行 unblock。
- 若 worker env/config 問題：另開 ops/coder follow-up，不讓 watchdog 即時修。

### B. `deadlocked`

定義：ready=0、running=0，blocked/todo chain 存在，且沒有可以自然 promoted/spawned 的 task。

Operator 步驟：

1. 查 counts 與 task graph。
2. 找最短 blocker chain：從 blocked/todo 往 parent 追溯。
3. 確認是否缺 reviewer child、缺 assignee/profile、或 human blocker。
4. 若需要修 code/schema，由 orchestrator/coder/reviewer 另開 task；Ops 不直接 scope creep。

禁止動作：

- 不因死鎖而直接 unblock blocked tasks。
- 不手動修改 DB edge/status。
- 不重啟 dispatcher 作為第一反應；除非 gateway/dispatcher process 本身確定故障且班長批准。

### C. `escalated`

定義：watchdog 已達 attempt cap/cooldown cap、confidence 低、可能 loop/storm、或需要人類決策。

Operator 必做：

- 保存 latest state/log。
- 在 Kanban comment 留下 sanitized 摘要：rule id、task id、evidence、已 suppression/action 次數、需要的決策。
- 若 auto-heal 已開，先設定 emergency stop：`WATCHDOG_DISABLE_AUTO_HEAL=1`，再調查。

Escalation template：

```text
[Watchdog Escalated]
rule=<rule_id> task=<task_id> target=<target_id>
finding=<finding_id> action=<action_id/idempotency_key>
evidence=<counts/age/threshold/prior_events summary>
latest_state=<path>
needed_decision=<one sentence>
```

## 7. Rollback / disable switch

立即停用 auto-heal：

```bash
export WATCHDOG_DISABLE_AUTO_HEAL=1
```

若用 env file 或 systemd user unit，rollback 草案：

```bash
systemctl --user disable --now hermes-team-watchdog.timer || true
systemctl --user stop hermes-team-watchdog.service || true
systemctl --user reset-failed hermes-team-watchdog.service || true
systemctl --user daemon-reload
systemctl --user list-timers --all | grep hermes-team-watchdog || true
```

若使用 Hermes cron no_agent：

```bash
hermes cron list
# 找到正確 job_id 後再 pause/remove，不猜 id
hermes cron pause <job_id>
```

保留：

- `local/team_dashboard/watchdog/state.json`
- `local/team_dashboard/watchdog/watchdog.log`
- `local/team_dashboard/watchdog/watchdog.alerts.log`

不要預設刪除上述檔案；它們是 incident root cause evidence。

## 8. Audit trail 與 root-cause prompts 檢查方式

每個 finding/action 必須可從三處追查：

1. `watchdog.log` JSONL：完整 sanitized scan summary。
2. `state.json`：latest status、cooldown/attempt counters、last findings/actions。
3. Kanban audit/comment/event：只有在 mutation 或 escalation 時寫入，並包含 action id/idempotency key。

建議 audit payload shape：

```json
{
  "kind": "watchdog_recovery_action",
  "rule_id": "missing_review",
  "finding_id": "workflow:missing_review:t_impl:t_review_target",
  "action_id": "watchdog:missing_review:t_impl:t_review_target:v1",
  "mode": "dry-run|mutate",
  "task_id": "t_impl",
  "target_id": "t_review_target",
  "prior_state": {"status": "blocked", "children": []},
  "action": "create_reviewer_child",
  "suppressed": false,
  "suppression_reason": null,
  "verification": {"ok": true, "reviewer_child_id": "t_xxx", "edge_ok": true},
  "operator_visible_summary": "created one deduped reviewer child for review-required handoff"
}
```

Root-cause prompt inspection 原則：

- Prompt/log 只可用 sanitized 摘要；不要把 secrets、raw task body、完整 user transcript 寫入 alert。
- Operator 若要查完整上下文，使用 `kanban_show` 或 dashboard 權限內檢視，不透過外送告警攜帶。
- 每次 recovery 都要能回答：為什麼偵測、為什麼允許/不允許 action、執行後驗證結果、如何 rollback。

## 9. Preflight / 變更 / 驗證 / 風險

Preflight：

- Repo/path：`/mnt/ssd/hermes/hermes-agent`。
- 目前僅寫入 repo-local 文件，不改 production unit、Caddy、firewall、secrets。
- 現有 `local/team_dashboard/watchdog/watchdog.py` 是 read-only probe；本 runbook 不要求立即擴充 mutation。
- 若未來啟用 scheduling，需先人工批准 deployment target 與 alert target。

本任務變更：

- 新增本文件：`local/team_dashboard/watchdog/AI_PRODUCER_WATCHDOG_OPS_RUNBOOK.md`。
- 沒有安裝 timer/cron/service。
- 沒有寫 Kanban DB mutation script。

驗證清單：

- Markdown 文件存在且可讀。
- 文件涵蓋：CPU/runtime、dispatcher starvation、recovery latency、queue pressure、token burn risk。
- 文件涵蓋：local-first scheduling、systemd/Hermes cron/OS cron 比較。
- 文件涵蓋：recovery-required/deadlocked/escalated runbook。
- 文件涵蓋：thresholds/cooldowns、disable switch、audit/root-cause inspection。
- 既有 watchdog py_compile / pytest 可作為 runtime sanity check；若測試失敗需回報，不在本任務擴大修 code。

風險：

- 文件中的 Phase 3 mutate 是政策草案，不代表已授權啟用。
- 若 builder 實作的 CLI/env 參數與本文件不同，啟用前需由 ops/reviewer 對齊。
- Token per-task attribution 目前可能只有 UNKNOWN；不可用估算值自動做成本決策。
- 太低 threshold 會造成 alert fatigue；建議先 dry-run/local-only 觀察至少 24 小時。
