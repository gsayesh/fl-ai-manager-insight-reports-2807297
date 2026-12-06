# Hand-off guide (45-minute session agenda + annotated walkthrough)

## Agenda

| Time | Topic | You will see |
|---|---|---|
| 0–10 min | The Monday briefing | dashboard: headline, team cards, burndown cone, flagged delays, actions |
| 10–20 min | Why each item was flagged | Findings tab, the evidence chips, model contributions, `GET /audit/{run_id}` |
| 20–30 min | Connect your Jira / GitLab | `.env`, `config/insight.yaml` field IDs and status/label maps, first live run |
| 30–40 min | Schedule, delivery, tuning | cron jobs, Slack/e-mail, thresholds, playbook wording and owners |
| 40–45 min | Validation plan | the two-week run against your delay log, success criteria, next steps |

## 1. Reading the briefing (for managers)

* **Headline + lede** – written by the playbook from computed facts only. The worst sprint and the reasons come first.
* **Team cards** – on-time chance (Monte Carlo), points left, median (P50) finish. Click a card to switch the charts.
* **Burndown** – black: points remaining; dashed grey: ideal; coloured dashed line + cone: P50 and the P10–P90 range of
  10,000 simulated finishes. A cone that crosses *sprint end* means the sprint is unlikely to land on time.
* **Velocity** – completed (solid) vs committed (outline) per sprint, with the 3-sprint mean. *Trend* is the least-squares slope.
* **Flagged delays** – one row per at-risk item: the strongest signal, how many other signals agree, due date, confidence.
* **Actions** – one per finding, with an owner (from `teams:`) and a deadline (from the playbook). Today's actions are dark.

## 2. Trust and transparency (for auditors)

Each run appends one JSON line to `out/audit/audit.jsonl`:

```
seq, run_id, as_of, cadence, engine_version, config_sha256, playbook{version, sha256},
inputs[{source, mode, requests, sha256, rows, archive}], data_quality[...],
model{kind, version, training_rows, holdout_latest_sprint{auc, precision, recall}, importances},
reasoning[{finding_id, kind, key, rules, evidence, model_probability, feature_contributions, action_id}],
actions[...], narrative{mode, prompt, response, accepted}, outputs[{path, sha256}], delivery[...],
prev_sha256, sha256
```

`audit verify` recomputes every hash: an edited, inserted or deleted line breaks the chain. `archive` points at the exact raw
API payload the run used, so any report can be replayed byte-for-byte.

## 3. Connecting your systems (for the admin)

1. Create read-only credentials (Jira bot user + API token; GitLab `read_api` token) and fill `.env`.
2. In `config/insight.yaml` set board IDs / project IDs, the **story-point** and **sprint** custom field IDs, and map every
   workflow status (Jira) or scoped label (GitLab) to `todo | in_progress | review | blocked | done`.
   Unmapped statuses are reported by the `status_mapped` data-quality check – nothing is silently guessed.
3. `python -m insight_engine run --cadence daily` and open the dashboard. Check the Audit tab: request counts and row counts per source.
4. Fill `teams:` with the people who should own actions.

## 4. Tuning without code

* Too many alerts? Raise `stale_days.medium`, `review_days.medium` or `model_flag_probability`.
* Missing a type of delay? Look at the `missed` list from `validate`, add or adjust a detector threshold, re-run `validate`.
* Different wording or owners? Edit `config/playbook.yaml` – every change is versioned by its hash in the audit log.

## 5. What is out of scope / next steps

* Real accuracy can only be measured on your data: run the two-week validation against your own delay log.
* Story-point and sprint field IDs differ per Jira site; they are configured, not hard-coded.
* Possible extensions: Microsoft Teams webhook, Jira Service Management queues, per-epic forecasts, a Linear connector.
