# Insight Engine — manager-level delivery insight

Reads the data you already collect in **Jira**, **GitLab** and your **time tracker**, and on a schedule you configure
(daily digest, weekly report) tells leadership **which sprints and items will slip, why, and who does what by when**.

* **Ingestion** – pluggable connectors (Jira Cloud Agile + REST v3, GitLab v4, any CSV time export) → one shared Pandas schema.
* **Analysis** – burndown + linear trend, Monte Carlo on-time probability (10,000 runs), velocity trend (rolling mean, CV, slope),
  scope creep, over-commitment, WIP, stale / blocked / review-wait / overrun (z-score) / reopened / due-date feasibility detectors,
  plus a **gradient-boosting delay-risk model** trained on your own closed sprints (rule-score fallback).
* **Narrative + actions** – a YAML **playbook** turns every finding into one concrete action with an **owner and a deadline**;
  an **optional LLM adapter** (Claude or a local Ollama model) may reword the briefing but only sees computed facts, must return
  fixed-schema JSON and is rejected if it invents a number.
* **Outputs** – versioned **JSON** report, **HTML executive dashboard**, **2-page A4 PDF**, REST API, e-mail + Slack delivery.
* **Audit** – one hash-chained **JSONL** record per run: input snapshot hashes (raw payloads archived), config + playbook hashes,
  data-quality checks, model version + holdout scores, every finding's rules / evidence / feature contributions, the action it
  produced, and the exact LLM prompt + response when used.
* **Acceptance test** – `validate` replays the daily 07:00 runs over a two-week window and scores them against your manual delay log
  (target ≥ 90 % recall, with an owned action for each flagged delay).

> The repository ships with **synthetic demo data** shaped exactly like Jira / GitLab API responses (four products named after
> the company's sites, 8 sprints, 343 issues). No real data, people or numbers are used.

## Quick start (demo, 2 minutes)

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m insight_engine demo          # generates demo data, runs 6 scheduled reports, validates
python -m pytest -q                    # 14 smoke tests
open out/reports/2026-12-07-weekly/dashboard.html
```

Demo results (Monday 7 Dec 2026, 07:00 AEDT):

```
2 of 4 sprints are off track: BusinessesForSaleWeekly has a 28% chance of finishing Sprint 8 on time.

Window      2026-11-16 → 2026-11-27 (10 daily runs)
Recall      20/20 = 100%  (target ≥ 90 %: PASS)
Precision   26/31 = 84%
Lead time   median 2.0 business days before the due date
Actionable  100% of flagged delays had an owner + deadline in the same report
```

The PDF needs Chromium/Chrome (`CHROME_PATH=/path/to/chrome` if it is not on PATH). Everything else is pure Python.

## Commands

| Command | What it does |
|---|---|
| `python -m insight_engine run --cadence weekly [--deliver email,slack]` | one run now: JSON + HTML + PDF, audit record, delivery |
| `python -m insight_engine schedule [--list]` | long-running APScheduler with the cron jobs from `config/insight.yaml` |
| `python -m insight_engine serve` | REST API (`/reports`, `/reports/{id}/pdf`, `/audit/{id}`, `/audit/verify`, `/schedule`, `POST /runs`) |
| `python -m insight_engine validate --manual validation/manual_delays.csv` | the 90 % recall acceptance test |
| `python -m insight_engine audit verify` | re-hash the JSONL chain; any edited or deleted record is reported |

Add `--demo` to read the recorded demo responses instead of live APIs.

## Architecture

```
 Jira Cloud ─┐  JiraConnector      ┐                ┌ sprint stats ─ Monte Carlo ┐            ┌ report.json  (versioned)
 GitLab v4 ──┼─ GitLabConnector    ┼─► shared  ───► ├ detectors (rules)          ┼─► findings ┼ dashboard.html
 CSV / other ┘  CSVTimesheet + …   ┘   schema       └ GBM delay-risk + reasons   ┘     │      ├ report.pdf (A4, 2 pages)
                (registry)             (Pandas)                                        ▼      └ e-mail · Slack · REST API
                                                                     playbook (owner + deadline) ─ optional LLM wording
 APScheduler (daily / weekly cron) ─────────────────────────────────────────────────────────► audit.jsonl (hash chain)
```

* `insight_engine/connectors/` – `base.py` registry, `jira.py`, `gitlab.py`, `csv_timesheet.py`
* `insight_engine/schema.py` – the shared schema + data-quality checks
* `insight_engine/analysis/` – `history.py` (as-of reconstruction), `sprint.py`, `signals.py`, `model.py`, `engine.py`
* `insight_engine/narrative/` – `playbook.py` (rules → actions + briefing), `llm.py` (optional adapter + guard)
* `insight_engine/report/` – `charts.py` (SVG), `render.py`, `templates/` (dashboard + A4 print layout)
* `insight_engine/audit.py`, `pipeline.py`, `scheduler.py`, `api.py`, `delivery.py`, `validation.py`, `cli.py`
* `config/insight.yaml` – sources, field IDs, status maps, teams/owners, thresholds, model, schedule, delivery
* `config/playbook.yaml` – one rule per finding kind: action template, owner role, deadline

## Adding a data source

```python
from insight_engine.connectors.base import Connector, register
from insight_engine.schema import Frames

@register("linear")
class LinearConnector(Connector):
    def fetch(self):            # call the API through self.make_transport() so raw responses are hashed for the audit
        ...
    def normalize(self, raw):   # return Frames.build(sprints=[...], issues=[...], membership=[...], events=[...], worklogs=[...])
        ...
```

Register the module in `connectors/__init__.py` and add `- {type: linear, ...}` under `sources:`. Analysis, reports and
audit pick it up unchanged. See **DEPLOYMENT.md** for production set-up and **HANDOFF.md** for the walkthrough.
