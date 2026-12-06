"""The one shared schema every connector writes into. Analysis code never sees a vendor format.

    sprints      team, sprint_id, name, start, end, state, goal, source
    issues       key, team, title, type, points, estimate_h, assignee, due, created, url, labels, blocked_by, source
    membership   key, sprint_id, added_at, removed_at, carried          (issue <-> sprint over time)
    events       key, ts, status, raw_status, author                     (status ∈ todo|in_progress|review|blocked|done)
    worklogs     key, started, ts, hours, author, source                 (ts = end of the logged work)
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

STATUSES = ("todo", "in_progress", "review", "blocked", "done")

COLUMNS = {
    "sprints": ["team", "sprint_id", "name", "start", "end", "state", "goal", "source"],
    "issues": ["key", "team", "title", "type", "points", "estimate_h", "assignee", "due", "created", "url", "labels",
               "blocked_by", "source"],
    "membership": ["key", "sprint_id", "added_at", "removed_at", "carried"],
    "events": ["key", "ts", "status", "raw_status", "author"],
    "worklogs": ["key", "started", "ts", "hours", "author", "source"],
}
TIME_COLUMNS = {"sprints": ["start", "end"], "issues": ["created"], "membership": ["added_at", "removed_at"],
                "events": ["ts"], "worklogs": ["started", "ts"]}


def empty(name: str) -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype="object") for c in COLUMNS[name]})


@dataclass
class Frames:
    sprints: pd.DataFrame = field(default_factory=lambda: empty("sprints"))
    issues: pd.DataFrame = field(default_factory=lambda: empty("issues"))
    membership: pd.DataFrame = field(default_factory=lambda: empty("membership"))
    events: pd.DataFrame = field(default_factory=lambda: empty("events"))
    worklogs: pd.DataFrame = field(default_factory=lambda: empty("worklogs"))

    @staticmethod
    def build(**rows: list[dict]) -> "Frames":
        f = Frames()
        for name, data in rows.items():
            df = pd.DataFrame(data, columns=COLUMNS[name]) if data else empty(name)
            setattr(f, name, df)
        return f.coerce()

    def coerce(self) -> "Frames":
        for name, cols in TIME_COLUMNS.items():
            df = getattr(self, name)
            for c in cols:
                # pandas 3 keeps the parsed resolution (often µs); the engine compares int64 nanoseconds everywhere
                df[c] = pd.to_datetime(df[c], utc=True, errors="coerce", format="mixed").dt.as_unit("ns")
        self.issues["points"] = pd.to_numeric(self.issues["points"], errors="coerce")
        self.issues["estimate_h"] = pd.to_numeric(self.issues["estimate_h"], errors="coerce")
        self.issues["due"] = pd.to_datetime(self.issues["due"], errors="coerce").dt.date
        self.worklogs["hours"] = pd.to_numeric(self.worklogs["hours"], errors="coerce")
        return self

    @staticmethod
    def concat(parts: list["Frames"]) -> "Frames":
        out = Frames()
        for name in COLUMNS:
            dfs = [getattr(p, name) for p in parts if len(getattr(p, name))]
            setattr(out, name, pd.concat(dfs, ignore_index=True) if dfs else empty(name))
        for name, cols in TIME_COLUMNS.items():
            for c in cols:
                df = getattr(out, name)
                df[c] = pd.to_datetime(df[c], utc=True).dt.as_unit("ns")
        out.events = out.events.sort_values(["key", "ts"], kind="stable").reset_index(drop=True)
        out.worklogs = out.worklogs.sort_values(["key", "ts"], kind="stable").reset_index(drop=True)
        return out

    def counts(self) -> dict[str, int]:
        return {name: int(len(getattr(self, name))) for name in COLUMNS}


def quality_checks(f: Frames) -> list[dict]:
    """Data-quality findings recorded in the audit log. Fixes are explicit and reported, never silent."""
    out: list[dict] = []
    issues = f.issues
    missing_pts = issues["points"].isna()
    if missing_pts.any():
        med = issues.groupby("team")["points"].transform("median").fillna(3)
        issues.loc[missing_pts, "points"] = med[missing_pts]
        out.append({"check": "story_points_present", "status": "fixed", "count": int(missing_pts.sum()),
                    "detail": "missing story points / weight set to the team median",
                    "keys": issues.loc[missing_pts, "key"].head(8).tolist()})
    else:
        out.append({"check": "story_points_present", "status": "pass", "count": 0})
    missing_est = issues["estimate_h"].isna() | (issues["estimate_h"] <= 0)
    if missing_est.any():
        issues.loc[missing_est, "estimate_h"] = issues.loc[missing_est, "points"] * 4.5
        out.append({"check": "estimate_present", "status": "fixed", "count": int(missing_est.sum()),
                    "detail": "missing original estimate set to 4.5 h per point"})
    else:
        out.append({"check": "estimate_present", "status": "pass", "count": 0})
    known = set(issues["key"])
    orphan = ~f.worklogs["key"].isin(known)
    out.append({"check": "worklogs_matched", "status": "warn" if orphan.any() else "pass", "count": int(orphan.sum()),
                "detail": "time entries that match no issue were excluded" if orphan.any() else ""})
    f.worklogs = f.worklogs[~orphan].reset_index(drop=True)
    bad = f.worklogs["hours"].isna() | (f.worklogs["hours"] <= 0) | (f.worklogs["hours"] > 16)
    out.append({"check": "worklog_hours_valid", "status": "warn" if bad.any() else "pass", "count": int(bad.sum())})
    f.worklogs = f.worklogs[~bad].reset_index(drop=True)
    unknown_status = f.events["status"].isna()
    out.append({"check": "status_mapped", "status": "warn" if unknown_status.any() else "pass",
                "count": int(unknown_status.sum()),
                "detail": "unmapped workflow statuses: add them to status_map" if unknown_status.any() else ""})
    f.events = f.events[~unknown_status].reset_index(drop=True)
    dup = issues["key"].duplicated()
    out.append({"check": "issue_keys_unique", "status": "fixed" if dup.any() else "pass", "count": int(dup.sum())})
    f.issues = issues[~dup].reset_index(drop=True)
    return out
