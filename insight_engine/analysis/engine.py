"""Engine: load every source once, then analyse the portfolio as of any moment (live run or replay)."""
from __future__ import annotations

import time
from datetime import datetime

import numpy as np
import pandas as pd

from insight_engine.analysis.history import History
from insight_engine.analysis.model import DelayRiskModel, TrainingSet
from insight_engine.analysis.signals import SEV_RANK, merge_issue_findings, sprint_findings, wip_findings
from insight_engine.analysis.sprint import sprint_analysis
from insight_engine.connectors import build_connectors
from insight_engine.schema import Frames, quality_checks
from insight_engine.timeutil import BusinessClock


class Engine:
    def __init__(self, cfg, demo: bool = False) -> None:
        self.cfg, self.demo = cfg, demo
        self.clock = BusinessClock.from_config(cfg)
        self.sources: list[dict] = []
        self.quality: list[dict] = []
        self.raw: dict[str, bytes] = {}
        self.history: History | None = None
        self.training: TrainingSet | None = None
        self.recorded_at: str | None = None
        self._models: dict[str, DelayRiskModel] = {}

    def load(self) -> "Engine":
        t0 = time.perf_counter()
        parts = []
        for c in build_connectors(self.cfg, demo=self.demo):
            frames, meta = c.run()
            parts.append(frames)
            self.sources.append(meta)
            self.raw[c.name] = c.raw_bytes
            rec = getattr(c.transport, "recorded_at", None)
            self.recorded_at = self.recorded_at or rec
        frames = Frames.concat(parts)
        self.quality = quality_checks(frames)
        self.frames = frames
        self.history = History(frames, self.clock, self.cfg["engine"].get("focus_hours_per_day", 6.5))
        teams = self.cfg.get("teams", {})
        for k, team in zip(frames.issues["key"], frames.issues["team"]):
            if "#" in k:
                self.history.refs[k] = f"{teams.get(team, {}).get('key', k.split('#')[0])}#{k.split('#')[-1]}"
        self.training = TrainingSet(self.history)
        self.load_seconds = round(time.perf_counter() - t0, 2)
        return self

    def default_as_of(self) -> datetime:
        if self.demo and self.recorded_at:
            return pd.Timestamp(self.recorded_at).to_pydatetime()
        return datetime.now(self.clock.tz)

    def model_for(self, as_of: datetime) -> DelayRiskModel:
        h = self.history
        closed_ids = tuple(sorted(sid for team in h.sprints["team"].unique() for sid in h.closed_sprints(team, as_of)["sprint_id"]))
        key = "|".join(closed_ids)
        if key not in self._models:
            mcfg = {**self.cfg.get("model", {}), "flag_probability": self.cfg["thresholds"].get("model_flag_probability", 0.62)}
            self._models[key] = DelayRiskModel(mcfg).fit(self.training.rows(as_of))
        return self._models[key]

    def analyze(self, as_of: datetime | None = None, teams: list[str] | None = None) -> dict:
        as_of = as_of or self.default_as_of()
        h, th = self.history, self.cfg["thresholds"]
        model = self.model_for(as_of)
        team_out, findings = [], []
        for team in teams or list(self.cfg["teams"].keys()):
            sp = h.sprint_at(team, as_of)
            if sp is None:
                continue
            sa = sprint_analysis(h, sp, as_of, self.cfg.get("monte_carlo", {}))
            snap = h.snapshot(sp, as_of)
            probs = model.predict(snap) if not snap.empty else np.array([])
            expl = model.explain(snap) if not snap.empty else []
            ratios = h.team_overrun_ratios(team, int(pd.Timestamp(as_of).value))
            f_issue = merge_issue_findings(snap, probs, expl, th, ratios, sp.name)
            f_sprint = sprint_findings(sa, snap, th, probs)
            f_wip = wip_findings(snap, th, sp.name, team)
            # late-added items are already explained by the scope finding: fold model-only flags into it
            scope = next((f for f in f_sprint if f["kind"] == "scope_creep"), None)
            if scope is not None:
                late_keys = set(snap.loc[snap["added_late"] > 0, "key"])
                folded = [f for f in f_issue if f["kind"] == "model_risk" and f["key"] in late_keys]
                f_issue = [f for f in f_issue if f not in folded]
                scope["evidence"]["added_items_at_risk"] = [{"key": f["key"], "title": f["title"], "probability": f["model"]["probability"]}
                                                            for f in folded]
            tf = f_sprint + f_wip + f_issue
            p = sa["forecast"].get("p_on_time")
            pth = th["on_time_probability"]
            status = "at_risk" if (p is not None and p < pth["high"]) else (
                "watch" if (p is not None and p < pth["medium"]) or any(f["severity"] == "critical" for f in tf) else "on_track")
            sa.update({"status": status, "open_items": int(len(snap)), "findings": len(tf),
                       "risk_scores": {k: round(float(v), 3) for k, v in zip(snap["key"], probs)} if len(snap) else {}})
            team_out.append(sa)
            findings += tf
        findings.sort(key=lambda f: (-SEV_RANK[f["severity"]], -f["confidence"]))
        return {"as_of": pd.Timestamp(as_of).tz_convert(self.clock.tz).isoformat(), "teams": team_out, "findings": findings,
                "model": model.meta, "sources": self.sources, "quality": self.quality}
