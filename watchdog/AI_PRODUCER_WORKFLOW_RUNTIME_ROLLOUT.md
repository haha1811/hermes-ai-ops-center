# AI Producer Workflow Runtime — staged rollout runbook

Task: t_479fb25d
Parent hardening: t_a16dfb00
Scope: operational rollout plan only. This task does not install, enable, restart, or modify Caddy, firewall/nftables, public exposure, production systemd units, Docker, or secrets.

## 0. Preflight and safety gates

Before every phase:

```bash
cd /mnt/ssd/hermes/hermes-agent
pwd
git status --short
venv/bin/python -m hermes_cli.workflow_watchdog --help
venv/bin/python -m hermes_cli.workflow_watchdog --json --known-assignee reviewer --max-actions 0 >/tmp/workflow-watchdog-dry-run.json
python -m json.tool /tmp/workflow-watchdog-dry-run.json >/dev/null
```

Required operator confirmations:

- Target DB is the current Hermes Kanban DB; do not create or migrate a missing DB as part of rollout.
- `kanban.workflow_watchdog.mutation_enabled` remains unset/false until the explicit mutation phase.
- Reviewer assignee/profile name is known and spawnable, normally `reviewer`.
- Max actions are bounded and deterministic.
- Audit events/comments are retained; no evidence log is deleted during rollback.
- No infra/public exposure work is included in this rollout.

Hard stop conditions:

- Unknown reviewer assignee.
- Missing structured review-required handoff evidence.
- Block reason is not exactly a trusted `review-required:` handoff.
- Parent implementation profile is not trusted for this rule.
- Proposed action count exceeds phase cap.
- Repeated cooldown/max-attempt suppression on same action key.
- Watchdog runtime exceeds CPU/time budget.

## 1. Rollout phases

### Phase 0 — dry-run only, no mutation

Goal: prove detection quality and runtime cost without touching Kanban rows.

Allowed actions:

- Read-only scan through `hermes_cli.workflow_watchdog`.
- Local JSON capture under `/tmp` or repo-local watchdog state/log if a wrapper is used.
- Operator review of findings/action keys.

Commands:

```bash
cd /mnt/ssd/hermes/hermes-agent
/usr/bin/timeout 20s venv/bin/python -m hermes_cli.workflow_watchdog \
  --json \
  --known-assignee reviewer \
  --max-actions 0 \
  >/tmp/workflow-watchdog-phase0.json
python -m json.tool /tmp/workflow-watchdog-phase0.json >/dev/null
python - <<'PY'
import json
p=json.load(open('/tmp/workflow-watchdog-phase0.json'))
r=p['report']; a=p['apply']
print('dry_run=', r['dry_run'], 'findings=', len(r['findings']), 'applied=', len(a['applied']), 'suppressed=', len(a['suppressed']), 'failed=', len(a['failed']))
for f in r['findings'][:10]:
    print(f.get('severity'), f.get('rule'), f.get('task_id'), f.get('workflow_status'), [x.get('key') for x in f.get('actions', [])])
PY
```

Promotion criteria to Phase 1:

- 24 hours or at least 10 manual scans show no DB writes and no runtime budget breach.
- Findings match actual Kanban state when spot-checked with `hermes kanban show <task_id> --json`.
- No forged/non-review block is proposed for mutation.
- Suppressed duplicate counts are visible and understandable.

Exit/rollback: no rollback needed; remove `/tmp/workflow-watchdog-phase0.json` only if not needed for incident evidence.

### Phase 1 — single-rule mutation for review-required convergence only

Goal: allow the runtime to converge a trusted `review-required:` implementation handoff into dispatcher-compatible state when a reviewer path exists or is created by the same bounded rule. This is the first and only initial mutation rule.

Mutation gate:

- Config must explicitly set `kanban.workflow_watchdog.mutation_enabled=true`.
- CLI must be invoked with `--mutate`.
- `--max-actions 1` is mandatory.
- Reviewer assignee is explicit.
- Operator runs a dry-run immediately before the mutate command and verifies the exact action key.

Allowed action kinds in this phase:

- `complete-review-required-parent` when a valid reviewer child already exists.
- `create-reviewer-child` only if implementation parent is a trusted review-required candidate and the runtime will also converge parent for reviewer gate.

Not allowed:

- Arbitrary `unblock_task`.
- Dispatcher/gateway restart.
- Manual DB edge/status edits.
- Any non-review blocked task repair.

Commands:

```bash
cd /mnt/ssd/hermes/hermes-agent
# Inspection dry-run: verify exactly one intended unsuppressed action key first.
venv/bin/python -m hermes_cli.workflow_watchdog \
  --json --known-assignee reviewer --reviewer-assignee reviewer --max-actions 1 \
  >/tmp/workflow-watchdog-phase1-pre.json
python - <<'PY'
import json
p=json.load(open('/tmp/workflow-watchdog-phase1-pre.json'))
for f in p['report']['findings']:
    for a in f.get('actions', []):
        if not a.get('suppressed_reason'):
            print(a['kind'], a['key'], 'task=', a['task_id'])
PY

# Enable config only after explicit human approval; keep this command as the auditable gate.
# hermes config set kanban.workflow_watchdog.mutation_enabled true

# Mutate one action maximum.
/usr/bin/timeout 20s venv/bin/python -m hermes_cli.workflow_watchdog \
  --mutate --json --known-assignee reviewer --reviewer-assignee reviewer --max-actions 1 \
  >/tmp/workflow-watchdog-phase1-apply.json
python -m json.tool /tmp/workflow-watchdog-phase1-apply.json >/dev/null
```

Post-apply verification:

```bash
python - <<'PY'
import json
p=json.load(open('/tmp/workflow-watchdog-phase1-apply.json'))
print('applied=', p['apply']['applied'])
print('suppressed=', p['apply']['suppressed'])
print('failed=', p['apply']['failed'])
PY
# For each applied parent task id:
hermes kanban show <parent_task_id> --json
# Confirm task_events includes kind=workflow_watchdog_action and parent comment names the action key.
```

Promotion criteria to Phase 2:

- No failed post-mutation verification.
- Applied actions are <= 1 per scan.
- No duplicate reviewer children for the same idempotency key.
- Reviewer child is ready/promotable and `review_required=false`.
- Parent completion metadata includes `workflow_watchdog=true`, action key, reviewer child id, and transition reason.

### Phase 2 — missing-review child creation

Goal: enable deduped reviewer-child creation for safe missing-review cases beyond the first observed item, still bounded and local-first.

Allowed actions:

- `create-reviewer-child` for trusted implementation parents only.
- Existing reviewer child detection and convergence.

Phase caps:

- Start with `--max-actions 1` for 3 clean scans.
- Raise to `--max-actions 2` only if suppressed-by-cap is the only reason queue drains slowly.
- Never exceed 2 without a separate approval.

Operational checks:

```bash
cd /mnt/ssd/hermes/hermes-agent
venv/bin/python -m hermes_cli.workflow_watchdog --json \
  --known-assignee coder --known-assignee reviewer \
  --reviewer-assignee reviewer --max-actions 2 \
  >/tmp/workflow-watchdog-phase2-pre.json
python - <<'PY'
import json, collections
p=json.load(open('/tmp/workflow-watchdog-phase2-pre.json'))
keys=[]; suppressed=collections.Counter()
for f in p['report']['findings']:
    for a in f.get('actions', []):
        keys.append(a['key'])
        if a.get('suppressed_reason'):
            suppressed[a['suppressed_reason']]+=1
print('actions=', len(keys), 'unique=', len(set(keys)), 'suppressed=', dict(suppressed))
assert len(keys)==len(set(keys)), 'duplicate action key in one scan'
PY
```

Promotion criteria to Phase 3:

- At least 7 days of dry-run/limited mutate evidence or an incident-driven explicit approval.
- Duplicate suppression and cooldown counters behave as expected.
- No reviewer-task loop: auto-generated reviewer tasks never themselves become review-required recovery candidates.
- Escalations are actionable and not noisy.

### Phase 3 — broader stale/deadlock escalation only

Goal: broaden detection and operator escalation; do not broaden mutation.

Allowed automated outputs:

- `deadlock`, `stale-task`, `blocked-escalation`, `db-unavailable`, `worker_failure_cluster` style findings.
- Sanitized Kanban comments only when an escalation needs durable operator attention and is not repeated within cooldown.
- Local alert/log entries.

Not allowed without a new task and explicit approval:

- Restart dispatcher/gateway/systemd service.
- Kill/reclaim running workers.
- Unblock non-review tasks.
- Rewrite parent/child links.
- Enable public dashboards or Caddy routes.

Phase 3 thresholds should be conservative and should prefer human escalation over mutation.

## 2. Metrics and initial thresholds

| Metric | Source | OK | WARN | CRITICAL / stop |
|---|---|---:|---:|---:|
| dispatcher starvation duration | counts + last dispatch/progress evidence | <10m | >=10m | >=30m or no ready/running with backlog |
| recovery latency | finding first seen to applied/escalated | <30m | >=30m | >=2h for review-required without convergence |
| actions per scan | apply result | 0 dry-run, <=1 Phase 1 | cap hit once | cap hit >=3 consecutive scans |
| suppressed duplicate actions | action suppression counters | visible, low | same key suppressed 2x | same key suppressed >=3x or max-attempts |
| escalation count | findings by `workflow_status=escalated` | 0-2 | 3-7 | >=8 or growing for 3 scans |
| token burn risk | session/token accounting if available | <500k tokens/hour | >=500k/h | >=1.5M/h or UNKNOWN plus LLM-loop watchdog design |
| watchdog scan runtime | wrapper/time + process exit | <5s | >=10s | timeout or >=20s |
| watchdog CPU budget | `time -v`/resource stats | <3 CPU sec | >=8 CPU sec | repeated timeout or Pi5 load impact |
| watchdog RSS budget | `time -v`/resource stats | <150MB | >=300MB | >=600MB |
| failed apply verification | apply result + kanban show | 0 | any single failure | any failure while mutate remains enabled |

If token source cannot be mapped to task/workflow, report `UNKNOWN`; do not treat unknown as OK and do not automate spend decisions from estimates.

## 3. Kill switch and rollback

Immediate kill switch:

```bash
cd /mnt/ssd/hermes/hermes-agent
hermes config set kanban.workflow_watchdog.mutation_enabled false
# Verify persisted config; do not print secrets.
python - <<'PY'
from hermes_cli.config import load_config
cfg=load_config().get('kanban',{}).get('workflow_watchdog',{})
print('mutation_enabled=', bool(cfg.get('mutation_enabled')))
PY
```

If a scheduler/timer was installed in a later approved task, disable it before further investigation:

```bash
systemctl --user disable --now hermes-team-watchdog.timer || true
systemctl --user stop hermes-team-watchdog.service || true
systemctl --user reset-failed hermes-team-watchdog.service || true
systemctl --user list-timers --all | grep hermes-team-watchdog || true
```

If Hermes cron was used, never guess job ids:

```bash
hermes cron list
# then pause/remove the exact job_id shown by the list output
```

Rollback principles:

- Do not delete audit events/comments/logs; they are root-cause evidence.
- If an incorrect reviewer child was created, archive or supersede it through normal Kanban operation after human review; do not edit SQLite manually.
- If parent convergence was incorrect, create an explicit remediation/review task with the action key and evidence; do not silently reopen in a loop.
- Keep mutation disabled until a reviewer signs off on the root cause.

## 4. Operator inspection commands

Board and task inspection:

```bash
hermes kanban stats --json
hermes kanban show <task_id> --json
sqlite3 ~/.hermes/kanban.db \
  "select id,title,assignee,status,review_required,idempotency_key from tasks where id='<task_id>';"
sqlite3 ~/.hermes/kanban.db \
  "select kind,payload,created_at from task_events where task_id='<task_id>' order by id desc limit 10;"
sqlite3 ~/.hermes/kanban.db \
  "select parent_id,child_id from task_links where parent_id='<task_id>' or child_id='<task_id>';"
```

Workflow watchdog inspection:

```bash
cd /mnt/ssd/hermes/hermes-agent
venv/bin/python -m py_compile hermes_cli/workflow_watchdog.py
venv/bin/python -m hermes_cli.workflow_watchdog --json --known-assignee reviewer --max-actions 0
venv/bin/python -m pytest tests/hermes_cli/test_workflow_watchdog.py -q
```

Runtime budget probe:

```bash
cd /mnt/ssd/hermes/hermes-agent
/usr/bin/time -v /usr/bin/timeout 20s venv/bin/python -m hermes_cli.workflow_watchdog \
  --json --known-assignee reviewer --max-actions 0 \
  >/tmp/workflow-watchdog-budget.json
```

Audit verification after any mutation:

```bash
python - <<'PY'
import json
p=json.load(open('/tmp/workflow-watchdog-phase1-apply.json'))
for key in p['apply']['applied']:
    print('applied_action_key=', key)
PY
hermes kanban show <parent_task_id> --json
```

Check that:

- Parent has a workflow watchdog completion summary/metadata only for review-required convergence.
- Reviewer child exists, is linked, is non-archived, and has `role_required=reviewer` plus `review_required=false`.
- `task_events.kind=workflow_watchdog_action` contains the same action key.
- Parent comments mention the reviewer child id and action key.

## 5. Risk notes

- Phase 1 and Phase 2 mutate Kanban DB only after explicit config gate and CLI `--mutate`; default remains dry-run.
- The current runtime intentionally keeps derived workflow statuses in findings/audit trail rather than adding dispatcher states.
- Existing code can complete a trusted review-required parent as part of convergence; treat this as a narrow dispatcher-compatibility transition, not a generic unblock.
- Broad stale/deadlock handling remains escalation-only to avoid incorrect unblock, task storms, and token burn loops.
- This plan performs no systemd/Caddy/firewall/public exposure change. Any scheduling or alert delivery deployment requires a separate approved task.
