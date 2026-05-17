# Kanban Recovery Report Watcher Ops Runbook

Status: prepared, not scheduled in this run because no WhatsApp delivery target was discoverable from the current tool context.

Scope:
- Phase 0 report-only monitoring for `scripts/kanban_recovery_analyzer.py`.
- No Kanban mutations: no complete/unblock/archive/reassign/comment calls.
- No Caddy/systemd/firewall/public-route/secrets changes.
- Alerts are emitted only when the watcher sees a changed recovery snapshot, stale signals, or high-confidence cleanup suggestions. Empty stdout means no alert in no-agent cron mode.

Files:
- Watcher script: `scripts/kanban_recovery_report_watcher.py`
- Analyzer script: `scripts/kanban_recovery_analyzer.py`
- Local state file: `/home/haha/.hermes/state/kanban_recovery_report_watcher.json`

Manual verification:
```bash
cd /mnt/ssd/hermes/hermes-agent
python -m py_compile scripts/kanban_recovery_report_watcher.py scripts/kanban_recovery_analyzer.py
python scripts/kanban_recovery_report_watcher.py --force
python scripts/kanban_recovery_report_watcher.py   # expected: exit 0 and empty stdout if unchanged
python - <<'PY'
import json, pathlib, time
p = pathlib.Path('/home/haha/.hermes/state/kanban_recovery_report_watcher.json')
st = json.loads(p.read_text())
print('state_file', p)
print('last_checked_at', st.get('last_checked_at'))
print('state_age_seconds', int(time.time()) - int(st.get('last_checked_at', 0)))
print('last_signal_counts', st.get('last_signal_counts'))
PY
```

Prepared Hermes cron command after a real WhatsApp delivery target is available:
```bash
hermes cron create 'every 30m' \
  --name 'Kanban recovery Phase 0 report-only watcher' \
  --deliver 'whatsapp:<chat_id_or_home_target>' \
  --script '/mnt/ssd/hermes/hermes-agent/scripts/kanban_recovery_report_watcher.py' \
  --no-agent \
  --workdir '/mnt/ssd/hermes/hermes-agent'
```

Post-create verification:
```bash
hermes cron list
hermes cron run <job_id>
hermes cron list
```
Expected:
- `Deliver:` is explicit WhatsApp, not `origin`.
- `Mode:` is `no-agent`.
- `Last run:` is `ok` after manual/first run.
- `Delivery failed:` is absent.
- The state file `last_checked_at` is fresh.

Disable / rollback:
```bash
hermes cron pause <job_id>
# permanent rollback if needed:
hermes cron remove <job_id>
# optional local watcher-state reset:
rm /home/haha/.hermes/state/kanban_recovery_report_watcher.json
```

Notes:
- Do not set `--deliver origin` for this job. CLI-created cron jobs can lack origin binding.
- Do not add mutation commands to the watcher. Future auto-healing belongs to a later explicitly approved phase.
- The watcher alert intentionally omits raw task bodies/results/errors/event payloads and local paths.
