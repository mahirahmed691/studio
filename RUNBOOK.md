# studio runbook

What to run, what to look at, and what to do when something goes wrong. Everything here works from the Mac's
terminal in the studio folder; the System page in the dashboard shows the same picture.

## Set-up (once)

```sh
./studio serve --tunnel studio --install     # the dashboard, always on (launchd), behind the Cloudflare tunnel
./studio watchdog --install                  # uptime checks every minute; alerts your phone; restarts the dashboard
./studio backup ~/Documents/studio-backups   # where the daily backup goes (keep it private: it holds keys)
```

Turn on notifications on your phone (studio from its Home Screen icon → Account → Notifications) so alerts reach you.

## Is it healthy?

| Check | Command | Good |
| --- | --- | --- |
| Alive | `curl 127.0.0.1:7860/healthz` | `"ok": true` and the version you expect |
| Ready to work | `curl 127.0.0.1:7860/readyz` | 200; every check `"ok": true` (disk, ffmpeg, writable, worker) |
| Reachable from outside | `./studio watchdog --once` | `local up`, `public up` |
| Metrics | `curl 127.0.0.1:7860/metrics` | Prometheus text; see below |
| Errors lately | System → Live service, or `grep '"level": "error"' .studio/logs/server.jsonl \| tail` | none, or ones you understand |
| Backups restore | `./studio backup --test` | `restore test passed` (also runs weekly by itself) |

Key metrics: `studio_http_requests_total{code=~"5.."}` (errors), `studio_http_request_duration_seconds` (latency),
`studio_renders_total{outcome}`, `studio_render_duration_seconds`, `studio_render_stage_seconds_total{stage}` (where
render time goes), `studio_jobs{state}` (queue), `studio_disk_free_bytes`, `studio_memory_available_bytes`,
`studio_tunnel_up`, `studio_backup_age_seconds`, `studio_rate_limited_total`, `studio_jobs_requeued_total`.

Every response carries an `X-Request-Id` (Cloudflare's ray id when it came through the tunnel). An error page shows it
too: search for it in `.studio/logs/server.jsonl` to find the request and its stack trace.

A slow render: History → **trace** downloads `trace.json`; open it in https://ui.perfetto.dev to see each stage.

## Releasing a new version

```sh
./studio deploy                  # stage → canary → prod, ~15 min; your phone hears how it went
./studio deploy --status         # what's live, on canary, recent releases
./studio deploy --soak 30 --percent 10   # a longer canary that also takes 10% of visitors
./studio deploy --rollback       # back to the version before the last deploy
./studio deploy --abort          # drop a canary in progress
```

While a canary runs, System → Live service has **try the canary** (admins only) to use the new version yourself.
A deploy refuses to restart in the middle of a render: it waits up to 30 minutes for it to finish.

What makes it stop:
- **stage**: the new version's tests fail, or it doesn't start ready → nothing changes.
- **canary**: over 2% of canary requests fail (once there are 20+), or it stops being ready → canary dropped,
  nothing changes.
- **prod**: not ready on the new version within 90 s, or over 2% errors in the 2 minutes after → automatic rollback
  to the previous commit, restart, verify, and a push alert. `./studio deploy --status` shows it as `failed:prod`.

`./studio update` still works for a quick pull-and-restart, but `deploy` is the safe path for the public dashboard.

## When something goes wrong

**Phone says "studio is down (local)"** — the watchdog has already restarted the dashboard once.
1. `./studio watchdog --once`: still down?
2. `tail -50 ~/Library/Logs/studio/serve.log` for a crash at start-up.
3. `launchctl kickstart -k gui/$(id -u)/com.studio.serve` to restart by hand.
4. If it started after an update: `./studio deploy --rollback`.

**"studio is down (public)" but local is up** — the tunnel or Cloudflare.
1. `./studio tunnel status` and `tail ~/Library/Logs/studio/serve.log | grep -i tunnel`.
2. Error 1033 in the browser means cloudflared isn't connected: restarting the dashboard restarts it.

**Renders failing** — History says why in plain words; **log** has the detail.
- *Not enough disk space*: System → Storage → Clean up, or `./studio clean --all`.
- *Stalled*: a render that writes nothing for 20 minutes is stopped and tried once more automatically.
  `STUDIO_STALL_MIN=40` gives slow machines longer.
- *Interrupted by a restart*: requeued automatically once; a second interruption needs you to press Retry.
- *Low memory*: renders wait up to 3 minutes for memory, then run without AI slow-mo and the subject layer
  (the log says so). Close other apps, or switch to a smaller script model.

**Someone is hammering the sign-in** — they get `429` after 10 tries a minute, and accounts lock after 5 wrong
passwords. `studio_rate_limited_total` and the log's `"code": 429` lines show who (by IP).

**CSP reports in the log** (`"msg": "csp violation"`) — the full policy runs report-only by default. A report from a
browser extension is noise; one for something studio really loads means the policy needs that origin. When the log
has been quiet for a week, set `[security] csp = "enforce"` in studio.toml and restart.

**A backup won't restore** (push: "backup won't restore") — `./studio backup --test` shows why. Make a fresh one with
`./studio backup`, then test it.

## Where things live

| What | Where |
| --- | --- |
| Request and event log (JSON lines, rotates at 5 MB × 5) | `.studio/logs/server.jsonl` |
| Watchdog log and state | `.studio/logs/watchdog.jsonl`, `.studio/watchdog.json` |
| Deploy log, state and history | `.studio/logs/deploy.jsonl`, `.studio/release.json`, `.studio/releases.json` |
| Each render job: output, progress, trace | `.studio/jobs/<id>/` |
| Service logs (launchd) | `~/Library/Logs/studio/serve.log`, `watchdog.log` |
| Last restore test | `.studio/restore-test.json` |
