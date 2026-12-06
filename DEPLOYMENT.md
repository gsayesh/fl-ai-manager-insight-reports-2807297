# Deployment guide

## 1. What you need

| Item | Where it goes |
|---|---|
| Jira Cloud site URL, a read-only bot user e-mail + API token | `JIRA_EMAIL`, `JIRA_API_TOKEN`, `sources[jira].base_url` |
| Jira board IDs and project keys per team | `sources[jira].boards` |
| Custom field IDs for **story points** and **sprint** (Jira → Settings → Issues → Custom fields, or `GET /rest/api/3/field`) | `sources[jira].fields` |
| GitLab URL + access token with `read_api` | `GITLAB_TOKEN`, `sources[gitlab]` |
| GitLab project IDs; your workflow labels (e.g. `workflow::in dev`) | `projects`, `label_map` |
| Time-tracking export (CSV) or API | `sources[timesheets]` (column names are configurable) |
| Team roles: delivery lead, product owner, engineering manager | `teams:` (owners of the actions) |
| Delivery: SMTP host/user, Slack incoming webhook | `.env` |

Secrets are **only** read from environment variables (`${VAR}` in YAML). The audit log stores a hash of the config
as written, never the secret values.

## 2. Run with Docker Compose (recommended)

```bash
cp .env.example .env          # fill in tokens
docker compose up -d --build  # api on :8080 + scheduler
docker compose logs -f scheduler
curl -H "Authorization: Bearer $INSIGHT_API_TOKEN" http://localhost:8080/reports/latest
```

Two containers share `./out` (reports, audit log, raw snapshots): **api** serves reports; **scheduler** runs the cron jobs.
Back up `./out/audit` and `./out/snapshots` – together they let anyone replay and verify any past report.

## 3. Run on a plain VM (systemd or cron)

```bash
python3.11 -m venv /opt/insight/.venv && /opt/insight/.venv/bin/pip install -r requirements.txt
sudo apt-get install -y chromium        # for the PDF
```

Either keep the built-in scheduler running (`python -m insight_engine schedule`, e.g. as a systemd service), **or** use cron:

```cron
CRON_TZ=Australia/Sydney
0 7 * * 1-5  cd /opt/insight && .venv/bin/python -m insight_engine run --cadence daily  --outputs json,html     --deliver slack
0 7 * * 1    cd /opt/insight && .venv/bin/python -m insight_engine run --cadence weekly --outputs json,html,pdf --deliver email,slack
```

## 4. Change the schedule

Edit `schedule.jobs` in `config/insight.yaml` (standard 5-field cron, Sydney time) and restart the scheduler:

```yaml
- {id: daily-digest,  cadence: daily,  cron: "0 7 * * mon-fri", outputs: [json, html],      deliver: [slack]}
- {id: weekly-report, cadence: weekly, cron: "0 7 * * mon",     outputs: [json, html, pdf], deliver: [email, slack]}
```

`python -m insight_engine schedule --list` prints the next run time of every job.

## 5. Tune the detectors

All thresholds live under `thresholds:` (stale / blocked / review days, overrun ratio and z-score, WIP limit, scope-creep %,
on-time probability bands, velocity slope, model flag probability). Actions are edited in `config/playbook.yaml` – wording,
owner role and deadline per finding kind – without touching code. Both files are hashed into every audit record.

## 6. Optional LLM wording

```yaml
narrative:
  mode: llm
  llm: {provider: anthropic, model: claude-opus-5-5, effort: low}     # or provider: ollama for a local model
```

`pip install anthropic` and set `ANTHROPIC_API_KEY`. The model receives only computed facts (no raw tickets), must return
JSON in a fixed schema, and the answer is discarded if it contains any number not present in the facts. Prompt and response
are written to the audit log. If anything fails, the rule-based narrative is used automatically.

## 7. Validation run (acceptance)

1. Keep logging delays as you do today for two weeks; export them to `validation/manual_delays.csv`
   (`ref, team, issue, summary, due_date, delivered, business_days_late, category, logged_by`).
2. `python -m insight_engine validate` replays the 07:00 daily runs over the window and reports recall, precision,
   lead time and whether every flagged delay had an owned action. Exit code 0 = acceptance met (≥ 90 % recall).
3. Missed items are listed with their category, so thresholds or playbook rules can be adjusted and re-validated.

## 8. Operations

* **Health:** `GET /health` (includes audit-chain verification).
* **Audit:** `python -m insight_engine audit verify` / `audit show <run_id>`; `GET /audit/{run_id}`.
* **Rate limits:** the HTTP transport retries 429/5xx with exponential back-off and honours `Retry-After`.
* **Upgrades:** the report JSON carries `schema: insight-report/1.0`; additive changes keep the major version.
