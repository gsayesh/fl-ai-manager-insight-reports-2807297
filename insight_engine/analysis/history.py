"""As-of reconstruction: what did every issue look like at time T? Used for live runs, replays and training.

All durations are business days (BusinessClock coordinates), so weekends never inflate "stale" or "blocked".
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from insight_engine.schema import Frames
from insight_engine.timeutil import BusinessClock

FEATURES = ["points", "estimate_h", "logged_ratio", "days_in_status", "days_since_activity", "blocked_days",
            "reopen_count", "days_to_due", "feasibility_gap", "elapsed_frac", "assignee_wip", "added_late",
            "carried", "st_todo", "st_in_progress", "st_review", "st_blocked"]

FEATURE_LABELS = {
    "points": "story size", "estimate_h": "estimate", "logged_ratio": "time logged vs estimate",
    "days_in_status": "days in current status", "days_since_activity": "days without activity",
    "blocked_days": "days blocked", "reopen_count": "reopened after QA", "days_to_due": "days left to due date",
    "feasibility_gap": "work left vs days left", "elapsed_frac": "sprint elapsed", "assignee_wip": "assignee WIP",
    "added_late": "added after sprint start", "carried": "carried over", "st_todo": "not started",
    "st_in_progress": "in progress", "st_review": "in review", "st_blocked": "blocked",
}


def ns(ts) -> int:
    return int(pd.Timestamp(ts).value)


@dataclass
class SprintRef:
    team: str
    sprint_id: str
    name: str
    start: pd.Timestamp
    end: pd.Timestamp
    goal: str
    state: str


class History:
    def __init__(self, frames: Frames, clock: BusinessClock, focus_hours: float = 6.5) -> None:
        self.f, self.clock, self.focus = frames, clock, focus_hours
        self.issues = frames.issues.set_index("key", drop=False)
        sp = frames.sprints.copy()
        sp["c_start"] = clock.coord(sp["start"])
        sp["c_end"] = clock.coord(sp["end"])
        self.sprints = sp.sort_values(["team", "start"]).reset_index(drop=True)
        self.ev: dict[str, tuple[np.ndarray, list[str], np.ndarray]] = {}
        ev = frames.events.dropna(subset=["ts"]).sort_values(["key", "ts"], kind="stable")
        ev_c = clock.coord(ev["ts"]) if len(ev) else np.array([])
        ev = ev.assign(c=ev_c, n=ev["ts"].astype("int64"))
        for k, g in ev.groupby("key", sort=False):
            self.ev[k] = (g["n"].to_numpy(), g["status"].tolist(), g["c"].to_numpy())
        self.wl: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
        wl = frames.worklogs.dropna(subset=["ts"]).sort_values(["key", "ts"], kind="stable")
        wl = wl.assign(c=clock.coord(wl["ts"]) if len(wl) else [], n=wl["ts"].astype("int64"))
        for k, g in wl.groupby("key", sort=False):
            self.wl[k] = (g["n"].to_numpy(), g["hours"].cumsum().to_numpy(), g["c"].to_numpy())
        self.mem = frames.membership.dropna(subset=["sprint_id"]).copy()
        self.mem["n_added"] = self.mem["added_at"].astype("int64")
        self.due_end_c = {}
        for k, d in self.issues["due"].items():
            if isinstance(d, date):
                self.due_end_c[k] = float(self.clock.coord(self.clock.end_of(d))[0])
        self._team_ratio: dict[str, np.ndarray] = {}
        self.refs: dict[str, str] = {}          # display reference, e.g. bitebuys/marketplace#192 -> BITE#192

    # ------------------------------------------------------------------ sprints
    def team_sprints(self, team: str) -> pd.DataFrame:
        return self.sprints[self.sprints["team"] == team]

    def sprint_at(self, team: str, as_of: datetime) -> SprintRef | None:
        sp = self.team_sprints(team)
        t = pd.Timestamp(as_of)
        cur = sp[(sp["start"] <= t + pd.Timedelta(hours=26)) & (sp["end"] >= t)]
        if cur.empty:
            return None
        r = cur.iloc[0]
        return SprintRef(team, r["sprint_id"], r["name"], r["start"], r["end"], r["goal"], r["state"])

    def closed_sprints(self, team: str, as_of: datetime) -> pd.DataFrame:
        sp = self.team_sprints(team)
        return sp[sp["end"] < pd.Timestamp(as_of)]

    def members(self, sprint_id: str, at: datetime | None = None) -> pd.DataFrame:
        m = self.mem[self.mem["sprint_id"] == sprint_id]
        if at is not None:
            m = m[m["n_added"] <= ns(at)]
        return m.drop_duplicates("key", keep="last")

    # ------------------------------------------------------------------ issue state at T
    def status_at(self, key: str, t_ns: int) -> str:
        e = self.ev.get(key)
        if e is None:
            return "todo"
        i = int(np.searchsorted(e[0], t_ns, side="right")) - 1
        return e[1][i] if i >= 0 else "todo"

    def done_at(self, key: str, t_ns: int) -> int | None:
        """Timestamp (ns) the issue last became done, if it is done at t."""
        e = self.ev.get(key)
        if e is None:
            return None
        i = int(np.searchsorted(e[0], t_ns, side="right")) - 1
        if i < 0 or e[1][i] != "done":
            return None
        return int(e[0][i])

    def final_done(self, key: str) -> int | None:
        e = self.ev.get(key)
        if e is None or e[1][-1] != "done":
            return None
        return int(e[0][-1])

    def logged(self, key: str, t_ns: int) -> tuple[float, float | None]:
        w = self.wl.get(key)
        if w is None:
            return 0.0, None
        i = int(np.searchsorted(w[0], t_ns, side="right")) - 1
        return (float(w[1][i]), float(w[2][i])) if i >= 0 else (0.0, None)

    def team_overrun_ratios(self, team: str, before_ns: int) -> np.ndarray:
        """logged/estimate of the team's finished issues - the baseline for overrun z-scores."""
        cache_key = f"{team}:{before_ns // (86400 * 10 ** 9)}"
        if cache_key in self._team_ratio:
            return self._team_ratio[cache_key]
        iss = self.issues[self.issues["team"] == team]
        vals = []
        for k, est in iss["estimate_h"].items():
            d = self.final_done(k)
            if d is not None and d < before_ns and est and est > 0:
                vals.append(self.logged(k, d)[0] / est)
        arr = np.array(vals) if vals else np.array([1.0])
        self._team_ratio[cache_key] = arr
        return arr

    def snapshot(self, sprint: SprintRef, as_of: datetime, include_done: bool = False) -> pd.DataFrame:
        """One row per sprint member at as_of with the features used by rules and the model."""
        t_ns = ns(as_of)
        t_c = float(self.clock.coord(as_of)[0])
        s_c = float(self.clock.coord(sprint.start)[0])
        e_c = float(self.clock.coord(sprint.end)[0])
        mem = self.members(sprint.sprint_id, as_of)
        rows = []
        for _, m in mem.iterrows():
            key = m["key"]
            if key not in self.issues.index:
                continue
            iss = self.issues.loc[key]
            e = self.ev.get(key, (np.array([0]), ["todo"], np.array([s_c])))
            i = int(np.searchsorted(e[0], t_ns, side="right")) - 1
            status = e[1][i] if i >= 0 else "todo"
            if status == "done" and not include_done:
                continue
            since_c = float(e[2][i]) if i >= 0 else s_c
            if status == "todo":                    # waiting time only counts once the sprint has started
                since_c = max(since_c, s_c)
            reopen = blocked = 0.0
            for j in range(1, i + 1):
                if e[1][j - 1] == "done" and e[1][j] != "done" and e[0][j] >= ns(sprint.start) - 86400 * 10 ** 9 * 14:
                    reopen += 1
                if e[1][j - 1] == "blocked":
                    blocked += float(e[2][j] - e[2][j - 1])
            if status == "blocked":
                blocked += t_c - since_c
            logged, last_wl_c = self.logged(key, t_ns)
            est = float(iss["estimate_h"] or (iss["points"] or 3) * 4.5)
            last_act = max(since_c, last_wl_c or -1e9) if status != "todo" else t_c
            due_c = self.due_end_c.get(key, e_c)
            days_left = max(due_c - t_c, 0.0)
            remaining_h = max(est - logged, 0.15 * est)
            needed = remaining_h / self.focus + (0.5 if status in ("todo", "in_progress", "blocked") else 0.0)
            if status == "review":
                needed = 0.3
            rows.append({
                "key": key, "ref": self.refs.get(key, key), "team": sprint.team, "sprint_id": sprint.sprint_id, "title": iss["title"],
                "assignee": iss["assignee"], "status": status, "points": float(iss["points"] or 0), "estimate_h": est,
                "logged_h": round(logged, 2), "logged_ratio": logged / est if est else 0.0,
                "days_in_status": max(t_c - since_c, 0.0), "days_since_activity": max(t_c - last_act, 0.0),
                "blocked_days": blocked, "reopen_count": reopen, "days_to_due": due_c - t_c,
                "days_left": days_left, "needed_days": needed, "feasibility_gap": needed - days_left,
                "elapsed_frac": float(np.clip((t_c - s_c) / max(e_c - s_c, 1e-6), 0, 1)),
                "added_late": float(m["n_added"] > ns(sprint.start) + 4 * 3600 * 10 ** 9),
                "carried": float(bool(m.get("carried"))), "due": iss["due"], "url": iss["url"],
                "blocked_by": iss.get("blocked_by", ""), "labels": iss.get("labels", ""),
                "st_todo": float(status == "todo"), "st_in_progress": float(status == "in_progress"),
                "st_review": float(status == "review"), "st_blocked": float(status == "blocked"),
            })
        df = pd.DataFrame(rows)
        if df.empty:
            return pd.DataFrame(columns=FEATURES + ["key", "status", "assignee"])
        wip = df[df["status"].isin(["in_progress", "blocked"])].groupby("assignee").size()
        df["assignee_wip"] = df["assignee"].map(wip).fillna(0).astype(float)
        return df

    def label_late(self, key: str, as_of_ns: int | None = None) -> bool | None:
        """Ground truth for training/validation: finished after its due date (or not finished at all).
        Returns None while the outcome is still unknown at as_of."""
        due_c = self.due_end_c.get(key)
        if due_c is None:
            return None
        done = self.final_done(key)
        if as_of_ns is not None and done is not None and done > as_of_ns:
            done = None
        if done is not None:
            return bool(float(self.clock.coord(pd.Timestamp(done, tz="UTC"))[0]) > due_c + 1e-6)
        now_c = float(self.clock.coord(pd.Timestamp(as_of_ns, tz="UTC"))[0]) if as_of_ns else None
        if now_c is not None and now_c <= due_c:
            return None
        return True

    def run_times(self, sprint: SprintRef, hour: int = 7) -> list[datetime]:
        """07:00 on every business day of the sprint - the daily-digest schedule, used for replays."""
        days = self.clock.bday_range(pd.Timestamp(sprint.start).tz_convert(self.clock.tz).date(),
                                     pd.Timestamp(sprint.end).tz_convert(self.clock.tz).date())
        return [datetime.combine(d, datetime.min.time(), self.clock.tz) + timedelta(hours=hour) for d in days]
