"""Sprint statistics: burndown + linear projection, Monte Carlo forecast, velocity trend, scope change."""
from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from insight_engine.analysis.history import History, SprintRef, ns


def day_marks(h: History, sp: SprintRef) -> list[pd.Timestamp]:
    """Sprint start, then the end of each business day (17:30 local)."""
    days = h.clock.bday_range(pd.Timestamp(sp.start).tz_convert(h.clock.tz).date(),
                              pd.Timestamp(sp.end).tz_convert(h.clock.tz).date())
    return [pd.Timestamp(sp.start)] + [pd.Timestamp(h.clock.end_of(d)) for d in days]


def burndown(h: History, sp: SprintRef, as_of: datetime) -> pd.DataFrame:
    """Scope, done and remaining points at each day mark up to as_of."""
    marks = day_marks(h, sp)
    mem = h.members(sp.sprint_id)
    pts = h.issues["points"].to_dict()
    rows = []
    t_lim = pd.Timestamp(as_of)
    for i, t in enumerate(marks):
        if t > t_lim and i > 0:
            break
        t_ns = ns(t)
        live = mem[mem["n_added"] <= t_ns]
        scope = sum(pts.get(k, 0) or 0 for k in live["key"])
        done = sum(pts.get(k, 0) or 0 for k in live["key"] if h.status_at(k, t_ns) == "done")
        rows.append({"day": i, "ts": t, "scope": scope, "done": done, "remaining": scope - done})
    return pd.DataFrame(rows)


def daily_throughput(h: History, sp_row: pd.Series) -> np.ndarray:
    """Points finished on each of the 10 business days of a closed sprint."""
    sp = SprintRef(sp_row["team"], sp_row["sprint_id"], sp_row["name"], sp_row["start"], sp_row["end"], sp_row["goal"], sp_row["state"])
    bd = burndown(h, sp, sp.end + pd.Timedelta(hours=1))
    d = bd["done"].to_numpy(dtype=float)
    out = np.diff(d)
    return np.clip(out, 0, None)[:10] if len(out) >= 10 else np.pad(np.clip(out, 0, None), (0, 10 - len(out)))


def velocity_table(h: History, team: str, as_of: datetime) -> pd.DataFrame:
    rows = []
    pts = h.issues["points"].to_dict()
    for _, s in h.team_sprints(team).iterrows():
        if s["start"] > pd.Timestamp(as_of) + pd.Timedelta(hours=26):
            continue
        mem = h.members(s["sprint_id"])
        start_ns = ns(s["start"]) + 4 * 3600 * 10 ** 9
        end_ns = min(ns(s["end"]), ns(as_of))
        committed = sum(pts.get(k, 0) or 0 for k, a in zip(mem["key"], mem["n_added"]) if a <= start_ns)
        added = sum(pts.get(k, 0) or 0 for k, a in zip(mem["key"], mem["n_added"]) if start_ns < a <= end_ns)
        done = 0.0
        for k in mem["key"]:
            d = h.done_at(k, end_ns)
            if d is not None and d >= ns(s["start"]) - 3600 * 10 ** 9:
                done += pts.get(k, 0) or 0
        closed = s["end"] < pd.Timestamp(as_of)
        rows.append({"sprint_id": s["sprint_id"], "name": s["name"], "start": s["start"], "end": s["end"],
                     "committed": committed, "added": added, "completed": done, "closed": closed})
    return pd.DataFrame(rows)


def velocity_stats(vt: pd.DataFrame) -> dict:
    closed = vt[vt["closed"]]
    v = closed["completed"].to_numpy(dtype=float)
    if len(v) < 3:
        return {"n": int(len(v)), "mean": float(v.mean()) if len(v) else 0.0}
    last6 = v[-6:]
    x = np.arange(len(last6), dtype=float)
    slope, intercept = np.polyfit(x, last6, 1)
    pred = slope * x + intercept
    ss_res = float(((last6 - pred) ** 2).sum())
    ss_tot = float(((last6 - last6.mean()) ** 2).sum()) or 1e-9
    roll3 = pd.Series(v).rolling(3).mean().to_numpy()
    peak4 = float(v[-4:].max())
    return {
        "n": int(len(v)), "series": [float(a) for a in v], "rolling3": [None if np.isnan(a) else round(float(a), 1) for a in roll3],
        "mean": round(float(v.mean()), 1), "mean3": round(float(v[-3:].mean()), 1), "cv": round(float(v[-6:].std(ddof=1) / v[-6:].mean()), 3),
        "slope": round(float(slope), 2), "slope_pct": round(float(slope / last6.mean()), 3), "r2": round(1 - ss_res / ss_tot, 2),
        "last": float(v[-1]), "drop_pct": round(float((peak4 - v[-1]) / peak4), 3) if peak4 else 0.0,
        "reliability3": round(float(closed["completed"].tail(3).sum() / max(closed["committed"].tail(3).sum(), 1)), 2),
    }


def monte_carlo(remaining: float, positions: list[int], hist: np.ndarray, runs: int = 10000, seed: int = 42,
                extra_days: int = 15) -> dict:
    """Resample each remaining day's throughput from the same day of past sprints (keeps end-of-sprint loading).

    Returns P(finish by sprint end), finish-day percentiles (in business days after now) and a P10-P90 cone."""
    rng = np.random.default_rng(seed)
    n_hist = hist.shape[0]
    if n_hist == 0:
        return {"p_on_time": None}
    if len(positions):
        idx = rng.integers(0, n_hist, size=(runs, len(positions)))
        samp = hist[idx, np.array(positions)[None, :]]
    else:
        samp = np.zeros((runs, 0))
    flat = hist.flatten()
    over = flat[rng.integers(0, flat.size, size=(runs, extra_days))]
    allp = np.concatenate([samp, over], axis=1)
    cum = allp.cumsum(axis=1)
    rem_path = np.clip(remaining - cum, 0, None)
    in_sprint = len(positions)
    p_on_time = float((cum[:, in_sprint - 1] >= remaining - 1e-9).mean()) if in_sprint else float(remaining <= 0)
    finished = cum >= remaining - 1e-9
    finish_day = np.where(finished.any(axis=1), finished.argmax(axis=1) + 1, allp.shape[1] + 1)
    horizon = int(min(allp.shape[1], max(in_sprint, np.percentile(finish_day, 90))))
    cone = {
        "p10": [round(float(remaining), 1)] + [round(float(x), 1) for x in np.percentile(rem_path[:, :horizon], 10, axis=0)],
        "p50": [round(float(remaining), 1)] + [round(float(x), 1) for x in np.percentile(rem_path[:, :horizon], 50, axis=0)],
        "p90": [round(float(remaining), 1)] + [round(float(x), 1) for x in np.percentile(rem_path[:, :horizon], 90, axis=0)],
    }
    cap80 = float(np.percentile(cum[:, in_sprint - 1], 20)) if in_sprint else 0.0
    return {"p_on_time": round(p_on_time, 3), "capacity_p80": round(cap80, 1), "finish_p50": int(np.percentile(finish_day, 50)),
            "finish_p85": int(np.percentile(finish_day, 85)), "days_in_sprint": in_sprint, "cone": cone, "runs": runs}


def linear_projection(bd: pd.DataFrame, days_total: int) -> dict:
    if len(bd) < 3:
        return {"slope": None}
    x, y = bd["day"].to_numpy(float), bd["remaining"].to_numpy(float)
    slope, intercept = np.polyfit(x, y, 1)
    pred = slope * x + intercept
    ss_res = float(((y - pred) ** 2).sum())
    ss_tot = float(((y - y.mean()) ** 2).sum()) or 1e-9
    zero = (-intercept / slope) if slope < -1e-6 else None
    return {"slope": round(float(slope), 2), "intercept": round(float(intercept), 1), "r2": round(1 - ss_res / ss_tot, 2),
            "zero_day": round(float(zero), 1) if zero is not None else None,
            "slip_days": round(float(zero - days_total), 1) if zero is not None else None}


def sprint_analysis(h: History, sp: SprintRef, as_of: datetime, mc_cfg: dict) -> dict:
    bd = burndown(h, sp, as_of)
    marks = day_marks(h, sp)
    total_days = len(marks) - 1
    elapsed = int(bd["day"].max()) if len(bd) else 0
    remaining = float(bd["remaining"].iloc[-1]) if len(bd) else 0.0
    closed = h.closed_sprints(sp.team, as_of)
    hist = np.array([daily_throughput(h, r) for _, r in closed.tail(8).iterrows()]) if len(closed) else np.zeros((0, 10))
    positions = list(range(elapsed, total_days))
    mc = monte_carlo(remaining, positions, hist, mc_cfg.get("runs", 10000), mc_cfg.get("seed", 42))
    lin = linear_projection(bd, total_days)
    vt = velocity_table(h, sp.team, as_of)
    vs = velocity_stats(vt)
    cur = vt[vt["sprint_id"] == sp.sprint_id]
    committed = float(cur["committed"].iloc[0]) if len(cur) else float(bd["scope"].iloc[0])
    added = float(bd["scope"].iloc[-1] - bd["scope"].iloc[0]) if len(bd) else 0.0
    done = float(bd["done"].iloc[-1]) if len(bd) else 0.0
    days_left = total_days - elapsed
    burn_actual = done / elapsed if elapsed else 0.0
    burn_needed = remaining / days_left if days_left else remaining
    end_date = pd.Timestamp(sp.end).tz_convert(h.clock.tz).date()
    after_now = lambda n: h.clock.add_bdays(pd.Timestamp(as_of).tz_convert(h.clock.tz).date(), max(n - 1, 0))
    return {
        "team": sp.team, "sprint_id": sp.sprint_id, "sprint": sp.name, "goal": sp.goal,
        "start": pd.Timestamp(sp.start).tz_convert(h.clock.tz).date().isoformat(), "end": end_date.isoformat(),
        "day": elapsed, "days_total": total_days, "days_left": days_left,
        "committed": committed, "added": added, "scope": float(bd["scope"].iloc[-1]) if len(bd) else committed,
        "done": done, "remaining": remaining, "burn_actual": round(burn_actual, 1), "burn_needed": round(burn_needed, 1),
        "burndown": [{"day": int(r.day), "scope": float(r.scope), "done": float(r.done), "remaining": float(r.remaining)} for r in bd.itertuples()],
        "forecast": {**mc, "finish_p50_date": after_now(mc["finish_p50"]).isoformat() if mc.get("finish_p50") else None,
                     "finish_p85_date": after_now(mc["finish_p85"]).isoformat() if mc.get("finish_p85") else None,
                     "slip_days_p50": (mc["finish_p50"] - days_left) if mc.get("finish_p50") else None,
                     "linear": lin, "history_sprints": int(hist.shape[0])},
        "velocity": {**vs, "table": [{"name": r["name"], "committed": r["committed"], "added": r["added"],
                                       "completed": r["completed"], "closed": bool(r["closed"])} for _, r in vt.iterrows()]},
    }
