"""Acceptance test: replay the daily 07:00 runs over a two-week window and score the reports against the
delays a manager tracked by hand.

    recall     = manually tracked delays flagged by a report on or before their due date / all tracked delays
    precision  = flagged items that really finished late / all flagged items
    actionable = flagged delays whose finding carried an action with an owner and a deadline in that same report
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from insight_engine.analysis.engine import Engine
from insight_engine.narrative.playbook import Playbook


def _norm_key(k: str) -> str:
    return str(k).strip()


def validate(engine: Engine, manual_csv: str | Path, out_path: str | Path | None = None) -> dict:
    h = engine.history
    manual = pd.read_csv(manual_csv, dtype=str).fillna("")
    manual["key"] = manual["issue"].map(_norm_key)
    playbook = Playbook(engine.cfg.resolve(engine.cfg["playbook"]), engine.cfg, engine.clock)
    # window = the sprint(s) holding the tracked items; runs at 07:00 every business day
    first_due = pd.Timestamp(manual["due_date"].min()).tz_localize(engine.clock.tz) + pd.Timedelta(hours=12)
    team0 = h.sprints["team"].iloc[0]
    sp = h.sprint_at(team0, first_due.to_pydatetime())
    runs = h.run_times(sp)
    flagged: dict[str, dict] = {}
    per_run = []
    for t in runs:
        res = engine.analyze(t)
        acts = {a["finding_id"]: a for a in playbook.actions(res["findings"], t)}
        n_issue = 0
        for f in res["findings"]:
            if f["level"] != "issue":
                continue
            n_issue += 1
            k = f["key"]
            a = acts.get(f["id"])
            rec = flagged.setdefault(k, {"first_flag": t.isoformat(), "kinds": set(), "actions": [], "max_conf": 0.0,
                                         "severity": f["severity"], "team": f["team"], "title": f["title"]})
            rec["kinds"].add(f["kind"])
            rec["max_conf"] = max(rec["max_conf"], f["confidence"])
            if a and a["owner"] and a["due"]:
                rec["actions"].append({"run": t.isoformat(), "action": a["text"], "owner": a["owner"], "due": a["due_label"]})
        per_run.append({"run": t.isoformat(), "issue_findings": n_issue, "all_findings": len(res["findings"])})
    rows, caught = [], 0
    for _, m in manual.iterrows():
        due_end = engine.clock.end_of(pd.Timestamp(m["due_date"]).date())
        rec = flagged.get(m["key"])
        hit = rec is not None and pd.Timestamp(rec["first_flag"]) <= pd.Timestamp(due_end)
        lead = round(engine.clock.bdays(pd.Timestamp(rec["first_flag"]), due_end), 1) if hit else None
        acted = hit and any(pd.Timestamp(a["run"]) <= pd.Timestamp(due_end) for a in rec["actions"])
        caught += int(hit)
        rows.append({"ref": m["ref"], "team": m["team"], "issue": m["key"], "summary": m["summary"], "category": m["category"],
                     "due_date": m["due_date"], "flagged": bool(hit), "first_flag": rec["first_flag"][:16] if rec else None,
                     "lead_days": lead, "signals": sorted(rec["kinds"]) if rec else [], "action_with_owner": bool(acted),
                     "first_action": (rec["actions"][0] if rec and rec["actions"] else None)})
    now_ns = int(pd.Timestamp(runs[-1]).value) + 10 ** 18          # outcomes known well after the window
    outcomes = {k: h.label_late(k, None) for k in flagged}
    tp = sum(1 for k, v in outcomes.items() if v)
    leads = [r["lead_days"] for r in rows if r["lead_days"] is not None]
    result = {
        "window": {"from": runs[0].isoformat(), "to": runs[-1].isoformat(), "runs": len(runs), "cadence": "daily 07:00"},
        "tracked_delays": int(len(manual)), "flagged_before_due": caught,
        "recall": round(caught / max(len(manual), 1), 3),
        "flagged_items": len(flagged), "flagged_and_late": tp, "precision": round(tp / max(len(flagged), 1), 3),
        "median_lead_days": float(np.median(leads)) if leads else None,
        "actionable_rate": round(sum(r["action_with_owner"] for r in rows if r["flagged"]) / max(caught, 1), 3),
        "acceptance": {"target_recall": 0.9, "passed": caught / max(len(manual), 1) >= 0.9},
        "missed": [r for r in rows if not r["flagged"]],
        "false_alarms": sorted(k for k, v in outcomes.items() if not v),
        "per_run": per_run, "items": rows,
        "generated": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    if out_path:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_text(json.dumps(result, indent=1, default=str, ensure_ascii=False))
    return result
