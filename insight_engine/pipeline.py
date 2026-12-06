"""One run: ingest -> analyse -> playbook -> narrative -> report (JSON / HTML / PDF) -> audit record -> delivery."""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from datetime import datetime
from pathlib import Path

import pandas as pd

from insight_engine import REPORT_SCHEMA, __version__
from insight_engine.analysis.engine import Engine
from insight_engine.audit import AuditLog
from insight_engine.narrative.llm import LLMNarrator, facts_for_llm
from insight_engine.narrative.playbook import Playbook, rules_narrative


def sha256_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def latest_report(out_dir: Path, before: str | None = None) -> dict | None:
    reps = sorted(out_dir.glob("reports/*/report.json"))
    best = None
    for p in reps:
        try:
            r = json.loads(p.read_text())
        except Exception:
            continue
        if before is None or r.get("as_of", "") < before:
            best = r if best is None or r["as_of"] > best["as_of"] else best
    return best


def build_report(engine: Engine, as_of: datetime | None = None, cadence: str = "weekly", run_id: str | None = None,
                 prev: dict | None = None) -> tuple[dict, dict]:
    cfg = engine.cfg
    t0 = time.perf_counter()
    res = engine.analyze(as_of)
    as_of_ts = pd.Timestamp(res["as_of"])
    run_id = run_id or f"r-{as_of_ts:%Y%m%d-%H%M}-{uuid.uuid4().hex[:4]}"
    playbook = Playbook(cfg.resolve(cfg["playbook"]), cfg, engine.clock)
    actions = playbook.actions(res["findings"], as_of_ts.to_pydatetime())
    narrative = rules_narrative(res["teams"], res["findings"], actions, prev)
    llm_audit = {"mode": "rules", "prompt": None, "response": None}
    ncfg = cfg.get("narrative", {})
    if ncfg.get("mode") == "llm":
        narrative, llm_audit = LLMNarrator(ncfg.get("llm", {})).write(facts_for_llm(res["teams"], res["findings"], actions), narrative)
    act_by_f = {a["finding_id"]: a["id"] for a in actions}
    for f in res["findings"]:
        f["action_id"] = act_by_f.get(f["id"])
    teams = res["teams"]
    counts = {"projects": len(teams), "at_risk": sum(t["status"] == "at_risk" for t in teams),
              "watch": sum(t["status"] == "watch" for t in teams), "on_track": sum(t["status"] == "on_track" for t in teams),
              "findings": len(res["findings"]), "issue_findings": sum(f["level"] == "issue" for f in res["findings"]),
              "critical": sum(f["severity"] == "critical" for f in res["findings"]),
              "high": sum(f["severity"] == "high" for f in res["findings"]), "actions": len(actions),
              "issues_analysed": int(sum(t["open_items"] for t in teams)),
              "issues_in_history": int(len(engine.frames.issues)),
              "events_in_history": int(len(engine.frames.events)), "worklogs_in_history": int(len(engine.frames.worklogs))}
    report = {
        "schema": REPORT_SCHEMA, "engine_version": __version__, "run_id": run_id, "cadence": cadence,
        "generated_at": (pd.Timestamp(res["as_of"]) + pd.Timedelta(milliseconds=int((time.perf_counter() - t0) * 1000))).isoformat(timespec="seconds")
        if engine.demo else datetime.now(engine.clock.tz).isoformat(timespec="seconds"), "as_of": res["as_of"],
        "demo_data": engine.demo, "headline": narrative["headline"], "narrative": narrative, "portfolio": counts,
        "teams": teams, "findings": res["findings"], "actions": actions,
        "model": {k: v for k, v in res["model"].items() if k != "features"},
        "sources": res["sources"], "data_quality": res["quality"],
        "playbook": {"version": playbook.version, "sha256": playbook.sha256},
        "config_sha256": cfg.fingerprint(),
    }
    reasoning = [{"finding_id": f["id"], "kind": f["kind"], "team": f["team"], "key": f.get("key"), "severity": f["severity"],
                  "confidence": f["confidence"], "rules": f["rules"], "evidence": f["evidence"],
                  "model_probability": (f.get("model") or {}).get("probability"),
                  "feature_contributions": (f.get("model") or {}).get("top_factors"), "action_id": f.get("action_id")}
                 for f in res["findings"]]
    audit = {"run_id": run_id, "ts": report["generated_at"], "as_of": res["as_of"], "cadence": cadence,
             "engine_version": __version__, "config_sha256": report["config_sha256"],
             "playbook": report["playbook"], "inputs": res["sources"], "data_quality": res["quality"],
             "model": report["model"], "reasoning": reasoning,
             "actions": [{"id": a["id"], "rule": a["rule"], "owner": a["owner"], "due": a["due"]} for a in actions],
             "narrative": {"mode": narrative["mode"], **{k: v for k, v in llm_audit.items() if k != "mode"}},
             "duration_ms": int((time.perf_counter() - t0) * 1000)}
    return report, audit


def run(cfg, demo: bool = False, as_of: datetime | None = None, cadence: str = "weekly",
        outputs: tuple[str, ...] = ("json", "html", "pdf"), deliver: tuple[str, ...] = (), engine: Engine | None = None) -> dict:
    """Full scheduled run. Returns {report, paths, audit}."""
    from insight_engine.delivery import deliver_report
    from insight_engine.report.render import render_dashboard, render_pdf

    engine = engine or Engine(cfg, demo=demo).load()
    out_dir = cfg.resolve(cfg["engine"].get("output_dir", "out"))
    as_of_ts = pd.Timestamp(as_of) if as_of else pd.Timestamp(engine.default_as_of())
    prev = latest_report(out_dir, before=as_of_ts.isoformat())
    report, audit_rec = build_report(engine, as_of_ts.to_pydatetime(), cadence, prev=prev)
    log = AuditLog(cfg.resolve(cfg["engine"]["audit_log"]), cfg.resolve(cfg["engine"].get("snapshot_dir", "out/snapshots")))
    for src in audit_rec["inputs"]:
        raw = engine.raw.get(src["source"], b"")
        if raw:
            sha, path = log.archive(raw)
            src["archive"] = str(Path(path).relative_to(cfg.root)) if str(path).startswith(str(cfg.root)) else path
    day_dir = out_dir / "reports" / f"{pd.Timestamp(report['as_of']):%Y-%m-%d}-{cadence}"
    day_dir.mkdir(parents=True, exist_ok=True)
    paths = {}
    if "json" in outputs:
        p = day_dir / "report.json"
        p.write_text(json.dumps(report, indent=1, ensure_ascii=False, default=str))
        paths["json"] = p
    if "html" in outputs:
        chain = [{"seq": r["seq"], "run_id": r["run_id"], "as_of": r["as_of"], "cadence": r["cadence"], "sha256": r["sha256"],
                  "prev": r["prev_sha256"], "findings": len(r.get("reasoning", []))} for r in log.records()]
        paths["html"] = render_dashboard(report, day_dir / "dashboard.html", audit_preview=audit_rec, chain=chain,
                                         has_pdf="pdf" in outputs)
    if "pdf" in outputs:
        try:
            paths["pdf"] = render_pdf(report, day_dir / "report.pdf")
        except Exception as e:  # PDF needs headless Chrome; the run still succeeds without it
            audit_rec.setdefault("warnings", []).append(f"pdf: {e}")
    audit_rec["outputs"] = [{"type": k, "path": str(v.relative_to(cfg.root)), "sha256": sha256_file(v)} for k, v in paths.items()]
    audit_rec["delivery"] = deliver_report(cfg, report, paths, deliver) if deliver else []
    rec = log.append(audit_rec)
    return {"report": report, "paths": paths, "audit": rec}
