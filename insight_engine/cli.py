"""Command line.

    python -m insight_engine demo                 # generate demo data, run the weekly report, validate
    python -m insight_engine run [--demo] [--cadence daily|weekly] [--as-of 2026-12-07T07:00+11:00] [--deliver slack,email]
    python -m insight_engine validate [--demo] [--manual validation/manual_delays.csv]
    python -m insight_engine schedule [--demo] [--list]
    python -m insight_engine serve [--port 8080]
    python -m insight_engine audit verify | show <run_id>
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys

import pandas as pd

from insight_engine.config import Config


def _cfg(a) -> Config:
    return Config.load(a.config)


def cmd_run(a) -> None:
    from insight_engine.pipeline import run
    as_of = pd.Timestamp(a.as_of).to_pydatetime() if a.as_of else None
    res = run(_cfg(a), demo=a.demo, as_of=as_of, cadence=a.cadence, outputs=tuple(a.outputs.split(",")),
              deliver=tuple(x for x in (a.deliver or "").split(",") if x))
    r = res["report"]
    print(f"\n  {r['headline']}\n")
    for t in r["teams"]:
        print(f"  {t['team']:<26} {t['status']:<9} on time {t['forecast']['p_on_time']:.0%}  P50 {t['forecast']['finish_p50_date']}")
    print(f"\n  {r['portfolio']['findings']} findings · {r['portfolio']['actions']} actions · audit seq {res['audit']['seq']}")
    for k, v in res["paths"].items():
        print(f"  {k:<5} {v}")


def cmd_validate(a) -> None:
    from insight_engine.analysis.engine import Engine
    from insight_engine.validation import validate
    cfg = _cfg(a)
    eng = Engine(cfg, demo=a.demo).load()
    res = validate(eng, cfg.resolve(a.manual), cfg.resolve(a.out))
    print(f"\n  Window      {res['window']['from'][:10]} → {res['window']['to'][:10]} ({res['window']['runs']} daily runs)")
    print(f"  Recall      {res['flagged_before_due']}/{res['tracked_delays']} = {res['recall']:.0%}  (target ≥ 90 %: {'PASS' if res['acceptance']['passed'] else 'FAIL'})")
    print(f"  Precision   {res['flagged_and_late']}/{res['flagged_items']} = {res['precision']:.0%}")
    print(f"  Lead time   median {res['median_lead_days']} business days before the due date")
    print(f"  Actionable  {res['actionable_rate']:.0%} of flagged delays had an owner + deadline in the same report\n")
    for m in res["missed"]:
        print(f"  missed: {m['issue']} {m['summary']} ({m['category']})")
    sys.exit(0 if res["acceptance"]["passed"] else 1)


def cmd_schedule(a) -> None:
    from insight_engine.scheduler import build_scheduler, describe
    cfg = _cfg(a)
    for j in describe(cfg):
        print(f"  {j['id']:<14} {j['cron']:<18} next {j['next_run']}  outputs={','.join(j['outputs'])} deliver={','.join(j['deliver'])}")
    if not a.list:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
        build_scheduler(cfg, demo=a.demo).start()


def cmd_serve(a) -> None:
    import uvicorn
    os.environ["INSIGHT_CONFIG"] = a.config
    os.environ["INSIGHT_DEMO"] = "1" if a.demo else "0"
    uvicorn.run("insight_engine.api:app", host=a.host, port=a.port)


def cmd_audit(a) -> None:
    from insight_engine.audit import AuditLog
    cfg = _cfg(a)
    log = AuditLog(cfg.resolve(cfg["engine"]["audit_log"]))
    if a.action == "verify":
        print(json.dumps(log.verify(), indent=1))
    else:
        print(json.dumps(log.find(a.run_id), indent=1, ensure_ascii=False))


def cmd_demo(a) -> None:
    from insight_engine.demo.generate import write_all
    cfg = _cfg(a)
    print("  generating synthetic Jira / GitLab / timesheet data ...")
    print("  ", write_all(cfg.resolve("data/demo"), cfg.resolve("validation")))
    a.demo = True
    for as_of, cadence in [("2026-11-30T07:00+11:00", "weekly"), ("2026-12-01T07:00+11:00", "daily"), ("2026-12-02T07:00+11:00", "daily"),
                           ("2026-12-03T07:00+11:00", "daily"), ("2026-12-04T07:00+11:00", "daily"), ("2026-12-07T07:00+11:00", "weekly")]:
        a.as_of, a.cadence = as_of, cadence
        a.outputs = "json,html,pdf" if cadence == "weekly" else "json,html"
        cmd_run(a)
    try:
        cmd_validate(a)
    except SystemExit:
        pass


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="insight", description="Manager-level delivery insight engine")
    p.add_argument("--config", default="config/insight.yaml")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--demo", action="store_true")
    r.add_argument("--cadence", default="weekly", choices=["daily", "weekly"])
    r.add_argument("--as-of", dest="as_of")
    r.add_argument("--outputs", default="json,html,pdf")
    r.add_argument("--deliver", default="")
    r.set_defaults(fn=cmd_run)
    v = sub.add_parser("validate")
    v.add_argument("--demo", action="store_true")
    v.add_argument("--manual", default="validation/manual_delays.csv")
    v.add_argument("--out", default="validation/result.json")
    v.set_defaults(fn=cmd_validate)
    s = sub.add_parser("schedule")
    s.add_argument("--demo", action="store_true")
    s.add_argument("--list", action="store_true")
    s.set_defaults(fn=cmd_schedule)
    sv = sub.add_parser("serve")
    sv.add_argument("--demo", action="store_true")
    sv.add_argument("--host", default="0.0.0.0")
    sv.add_argument("--port", type=int, default=8080)
    sv.set_defaults(fn=cmd_serve)
    au = sub.add_parser("audit")
    au.add_argument("action", choices=["verify", "show"])
    au.add_argument("run_id", nargs="?")
    au.set_defaults(fn=cmd_audit)
    d = sub.add_parser("demo")
    d.add_argument("--manual", default="validation/manual_delays.csv")
    d.add_argument("--out", default="validation/result.json")
    d.add_argument("--deliver", default="")
    d.set_defaults(fn=cmd_demo)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
