"""Report JSON, HTML, audit chain, LLM guard and the 90 % recall acceptance test."""
import json

from insight_engine.audit import AuditLog
from insight_engine.narrative.llm import guard
from insight_engine.pipeline import build_report
from insight_engine.report.render import render_dashboard
from insight_engine.validation import validate


def test_report_json_is_versioned_and_serialisable(engine):
    report, audit = build_report(engine)
    assert report["schema"].startswith("insight-report/")
    json.dumps(report, default=str)
    assert len(audit["reasoning"]) == len(report["findings"])
    assert all(r["action_id"] for r in audit["reasoning"])


def test_dashboard_renders(engine, tmp_path):
    report, audit = build_report(engine)
    out = render_dashboard(report, tmp_path / "d.html", audit)
    html = out.read_text()
    assert report["headline"].split(":")[0] in html and "<svg" in html


def test_audit_chain_detects_tampering(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    for i in range(3):
        log.append({"run_id": f"r{i}", "value": i})
    assert log.verify()["ok"]
    lines = (tmp_path / "a.jsonl").read_text().splitlines()
    lines[1] = lines[1].replace('"value": 1', '"value": 7')
    (tmp_path / "a.jsonl").write_text("\n".join(lines) + "\n")
    assert not log.verify()["ok"]


def test_llm_guard_rejects_invented_numbers():
    facts = {"teams": [{"team": "BiteBuys", "on_time_chance": "45%"}]}
    assert guard({"headline": "BiteBuys has a 45% chance"}, facts) == []
    assert guard({"headline": "BiteBuys has a 60% chance"}, facts) == ["60"]


def test_acceptance_recall_at_least_90_percent(engine, cfg, tmp_path):
    res = validate(engine, cfg.resolve("validation/manual_delays.csv"), tmp_path / "v.json")
    assert res["recall"] >= 0.9
    assert res["actionable_rate"] == 1.0
