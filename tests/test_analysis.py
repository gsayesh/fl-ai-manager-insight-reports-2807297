"""Statistics, detectors, model and playbook on the demo portfolio (Monday 7 Dec 2026, 07:00 AEDT)."""
from insight_engine.narrative.playbook import Playbook


def test_portfolio_forecasts(engine):
    res = engine.analyze()
    teams = {t["team"]: t for t in res["teams"]}
    assert len(teams) == 4
    for t in teams.values():
        assert 0 <= t["forecast"]["p_on_time"] <= 1
        assert t["day"] == 5 and t["days_total"] == 10
    assert teams["BusinessesForSaleWeekly"]["status"] == "at_risk"
    assert teams["BusinessesForSaleWeekly"]["velocity"]["slope_pct"] < 0


def test_every_finding_has_severity_confidence_and_evidence(engine):
    res = engine.analyze()
    assert res["findings"]
    for f in res["findings"]:
        assert f["severity"] in {"critical", "high", "medium", "low"}
        assert 0 < f["confidence"] <= 1
        assert f["evidence"] and f["rules"]


def test_known_planted_signals_are_found(engine):
    kinds = {(f["kind"], f.get("ref")) for f in engine.analyze()["findings"]}
    assert ("blocked", "AAW-190") in {(k, r) for k, r in kinds if k == "blocked"}
    assert any(k == "scope_creep" for k, _ in kinds)
    assert any(k == "wip" for k, _ in kinds)


def test_model_is_trained_on_closed_sprints_only(engine):
    m = engine.model_for(engine.default_as_of())
    assert m.kind == "gradient_boosting"
    assert m.meta["training_rows"] > 1000
    assert 0.5 < m.meta["holdout_latest_sprint"]["auc"] <= 1


def test_playbook_gives_every_finding_an_owner_and_deadline(engine, cfg):
    res = engine.analyze()
    pb = Playbook(cfg.resolve(cfg["playbook"]), cfg, engine.clock)
    acts = pb.actions(res["findings"], engine.default_as_of())
    assert len(acts) == len(res["findings"])
    for a in acts:
        assert a["owner"] and a["due"] and "{" not in a["text"]
