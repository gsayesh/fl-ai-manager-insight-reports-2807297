"""Light ML: a gradient-boosting delay-risk model trained on the team's own closed sprints.

* Training rows: every open issue at 07:00 on every business day of every closed sprint (time-based, no leakage).
* Label: the issue finished after its due date (or not at all).
* Holdout: the most recent closed sprint is scored by a model trained on the sprints before it.
* Explanations: per-issue occlusion contributions (probability change when one feature is set to its training median).
* Fallback: if scikit-learn is unavailable or history is thin, a transparent rule score is used instead.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime

import numpy as np
import pandas as pd

from insight_engine.analysis.history import FEATURE_LABELS, FEATURES, History, SprintRef, ns


def auc(y: np.ndarray, p: np.ndarray) -> float | None:
    pos, neg = p[y == 1], p[y == 0]
    if len(pos) == 0 or len(neg) == 0:
        return None
    ranks = pd.Series(np.concatenate([pos, neg])).rank().to_numpy()
    return float((ranks[: len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def rule_score(X: pd.DataFrame) -> np.ndarray:
    """Transparent fallback: a hand-weighted logistic score over the same features."""
    z = (-2.2 + 1.1 * np.clip(X["feasibility_gap"], -2, 3) + 0.9 * np.clip(X["days_since_activity"] - 1, 0, 4)
         + 1.6 * X["st_blocked"] + 0.8 * np.clip(X["logged_ratio"] - 1.1, 0, 2) + 0.7 * X["reopen_count"]
         + 0.5 * np.clip(X["days_in_status"] - 1.5, 0, 4) * X["st_review"])
    return 1 / (1 + np.exp(-z))


class TrainingSet:
    """Feature rows for closed sprints, cached per sprint because closed outcomes never change."""

    def __init__(self, h: History) -> None:
        self.h = h
        self._cache: dict[str, pd.DataFrame] = {}

    def sprint_rows(self, sp_row: pd.Series, known_at_ns: int) -> pd.DataFrame:
        sid = sp_row["sprint_id"]
        if sid in self._cache:
            return self._cache[sid]
        sp = SprintRef(sp_row["team"], sid, sp_row["name"], sp_row["start"], sp_row["end"], sp_row["goal"], sp_row["state"])
        frames = []
        for t in self.h.run_times(sp)[1:]:
            snap = self.h.snapshot(sp, t)
            if snap.empty:
                continue
            snap = snap[snap["days_to_due"] > -0.01]          # only issues not yet past due
            if snap.empty:
                continue
            snap = snap.assign(run=t, label=[self.h.label_late(k, known_at_ns) for k in snap["key"]])
            frames.append(snap)
        df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        df = df[df["label"].notna()] if len(df) else df
        self._cache[sid] = df
        return df

    def rows(self, as_of: datetime) -> pd.DataFrame:
        parts = []
        for team in self.h.sprints["team"].unique():
            for _, s in self.h.closed_sprints(team, as_of).iterrows():
                parts.append(self.sprint_rows(s, ns(as_of)).assign(sprint_end=s["end"]))
        parts = [p for p in parts if len(p)]
        return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


class DelayRiskModel:
    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self.kind = "rules-fallback"
        self.clf = None
        self.medians: pd.Series | None = None
        self.meta: dict = {}

    def _make(self):
        from sklearn.ensemble import GradientBoostingClassifier
        return GradientBoostingClassifier(**self.cfg.get("params", {}))

    def fit(self, data: pd.DataFrame) -> "DelayRiskModel":
        n = len(data)
        self.meta = {"training_rows": n, "features": FEATURES}
        if not self.cfg.get("enabled", True) or n < self.cfg.get("min_training_rows", 250):
            self.meta["reason"] = "not enough closed-sprint history"
            return self
        y = data["label"].astype(int).to_numpy()
        if y.min() == y.max():
            self.meta["reason"] = "history has a single class"
            return self
        try:
            X = data[FEATURES].astype(float)
            # holdout = the latest closed sprint end in the data
            last_end = data["sprint_end"].max()
            tr, te = data["sprint_end"] < last_end, data["sprint_end"] == last_end
            ho = {}
            if tr.sum() > 100 and te.sum() > 20 and len(set(y[te.to_numpy()])) == 2:
                m = self._make().fit(X[tr], y[tr.to_numpy()])
                p = m.predict_proba(X[te])[:, 1]
                yt = y[te.to_numpy()]
                thr = self.cfg.get("flag_probability", 0.62)
                flag = p >= thr
                ho = {"auc": round(auc(yt, p) or 0, 3), "rows": int(te.sum()), "positives": int(yt.sum()),
                      "precision": round(float((flag & (yt == 1)).sum() / max(flag.sum(), 1)), 3),
                      "recall": round(float((flag & (yt == 1)).sum() / max((yt == 1).sum(), 1)), 3)}
            self.clf = self._make().fit(X, y)
            self.medians = X.median()
            self.kind = "gradient_boosting"
            imp = sorted(zip(FEATURES, self.clf.feature_importances_), key=lambda t: -t[1])
            self.meta.update({"positive_rate": round(float(y.mean()), 3), "holdout_latest_sprint": ho,
                              "importances": {k: round(float(v), 3) for k, v in imp[:8]}})
        except ImportError:
            self.meta["reason"] = "scikit-learn not installed"
        self.meta["kind"] = self.kind
        blob = json.dumps({"k": self.kind, "p": self.cfg.get("params"), "n": n,
                           "imp": self.meta.get("importances")}, sort_keys=True, default=str)
        self.meta["version"] = "gbm-" + hashlib.sha256(blob.encode()).hexdigest()[:10]
        return self

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        if X.empty:
            return np.array([])
        Xf = X[FEATURES].astype(float)
        if self.clf is None:
            return rule_score(Xf)
        return self.clf.predict_proba(Xf)[:, 1]

    def explain(self, X: pd.DataFrame, top: int = 3) -> list[list[dict]]:
        """Occlusion attribution: how much each feature moves this issue's probability vs a typical value."""
        if X.empty:
            return []
        Xf = X[FEATURES].astype(float).reset_index(drop=True)
        base = self.predict(Xf)
        med = self.medians if self.medians is not None else Xf.median()
        contrib = np.zeros((len(Xf), len(FEATURES)))
        for j, f in enumerate(FEATURES):
            Z = Xf.copy()
            Z[f] = med[f]
            contrib[:, j] = base - self.predict(Z)
        out = []
        for i in range(len(Xf)):
            order = np.argsort(-np.abs(contrib[i]))[:top]
            out.append([{"feature": FEATURES[j], "label": FEATURE_LABELS[FEATURES[j]], "value": round(float(Xf.iloc[i][FEATURES[j]]), 2),
                         "contribution": round(float(contrib[i, j]), 3)} for j in order if abs(contrib[i, j]) >= 0.005])
        return out
