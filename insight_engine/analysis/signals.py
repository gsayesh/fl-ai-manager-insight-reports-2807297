"""Detectors -> findings. Every finding carries severity, confidence and the evidence that triggered it."""
from __future__ import annotations

import hashlib
from datetime import date

import numpy as np
import pandas as pd

SEV_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1}
KIND_PRIORITY = ["overdue", "blocked", "stale", "overrun", "reopened", "review_wait", "due_risk", "model_risk"]
STATUS_LABEL = {"todo": "To do", "in_progress": "In progress", "review": "In review", "blocked": "Blocked", "done": "Done"}


def fid(*parts) -> str:
    return "F-" + hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:8]


def fmt_day(d) -> str:
    if d is None or (isinstance(d, float) and np.isnan(d)):
        return "-"
    d = pd.Timestamp(d).date() if not isinstance(d, date) else d
    return f"{d:%a} {d.day} {d:%b}"


def _strength(v: float, med: float, high: float) -> float:
    return float(np.clip((v - med) / max(high - med, 1e-6), 0, 1))


def issue_signals(r: pd.Series, th: dict, team_ratios: np.ndarray) -> list[dict]:
    out = []
    st = r["status"]
    due_txt = fmt_day(r["due"])
    if r["days_to_due"] < 0 and st != "done":
        late = -r["days_to_due"]
        carried = " and carried over from the last sprint" if r.get("carried") else ""
        out.append({"kind": "overdue", "rule": "R-OVERDUE", "severity": "high", "strength": _strength(late, 0, 3),
                    "text": f"Overdue since {due_txt} ({late:.1f} days){carried}; now {STATUS_LABEL[st].lower()}",
                    "evidence": {"overdue_days": round(late, 1), "due_date": due_txt}})
        return out
    if st == "blocked" and r["days_in_status"] >= th["blocked_days"]["medium"]:
        d = r["days_in_status"]
        sev = "high" if d >= th["blocked_days"]["high"] or r["days_left"] <= 2 else "medium"
        by = f" by {r['blocked_by']}" if r.get("blocked_by") else ""
        out.append({"kind": "blocked", "rule": "R-BLOCKED", "severity": sev, "strength": _strength(d, 0.25, 2.0),
                    "text": f"Blocked {d:.1f} days{by}; due {due_txt}", "evidence": {"blocked_days": round(d, 1), "blocker": r.get("blocked_by") or "the blocking dependency"}})
    if st == "in_progress" and r["days_since_activity"] >= th["stale_days"]["medium"]:
        d = r["days_since_activity"]
        sev = "high" if d >= th["stale_days"]["high"] else "medium"
        out.append({"kind": "stale", "rule": "R-STALE", "severity": sev, "strength": _strength(d, 1.5, 3.5),
                    "text": f"In progress, no worklog or status change for {d:.1f} days", "evidence": {"stale_days": round(d, 1)}})
    if st == "review" and r["days_in_status"] >= th["review_days"]["medium"]:
        d = r["days_in_status"]
        sev = "high" if d >= th["review_days"]["high"] or r["days_left"] <= 1 else "medium"
        out.append({"kind": "review_wait", "rule": "R-REVIEW", "severity": sev, "strength": _strength(d, 1.5, 3.0),
                    "text": f"Waiting {d:.1f} days for code review; due {due_txt}", "evidence": {"review_days": round(d, 1)}})
    if st in ("in_progress", "review", "blocked") and r["logged_ratio"] >= th["overrun_ratio"]["medium"]:
        mu, sd = float(team_ratios.mean()), float(team_ratios.std(ddof=1) if len(team_ratios) > 2 else 0.25)
        z = (r["logged_ratio"] - mu) / max(sd, 0.05)
        sev = "high" if r["logged_ratio"] >= th["overrun_ratio"]["high"] or z >= th["overrun_z"] + 1 else "medium"
        out.append({"kind": "overrun", "rule": "R-OVERRUN", "severity": sev, "strength": _strength(r["logged_ratio"], 1.25, 2.0),
                    "text": f"{r['logged_h']:.1f}h logged vs {r['estimate_h']:.1f}h estimate ({r['logged_ratio']:.1f}×, z = {z:.1f})",
                    "evidence": {"logged_h": round(r["logged_h"], 1), "estimate_h": round(r["estimate_h"], 1),
                                 "ratio": round(r["logged_ratio"], 2), "z": round(z, 1), "team_mean_ratio": round(mu, 2)}})
    if r["reopen_count"] >= 1 and st in ("in_progress", "todo", "review"):
        out.append({"kind": "reopened", "rule": "R-REOPEN", "severity": "medium", "strength": 0.6,
                    "text": f"Reopened after QA ({int(r['reopen_count'])}×); now {STATUS_LABEL[st].lower()}", "evidence": {"reopened": int(r["reopen_count"])}})
    if st in ("todo", "in_progress") and r["feasibility_gap"] > th.get("feasibility_slack", 0.0) and r["logged_ratio"] < th["overrun_ratio"]["medium"]:
        gap = r["feasibility_gap"]
        sev = "high" if gap >= 1.0 else "medium"
        lead = "Not started" if st == "todo" else "In progress"
        out.append({"kind": "due_risk", "rule": "R-DUE", "severity": sev, "strength": _strength(gap, 0, 2.5),
                    "text": f"{lead}: needs ~{r['needed_days']:.1f} days, {r['days_left']:.1f} left before {due_txt}",
                    "evidence": {"needed_days": round(r["needed_days"], 1), "days_left": round(r["days_left"], 1), "due_date": due_txt}})
    return out


def merge_issue_findings(snap: pd.DataFrame, probs: np.ndarray, expl: list, th: dict, team_ratios: np.ndarray,
                         sprint_name: str) -> list[dict]:
    findings = []
    flag_p = th.get("model_flag_probability", 0.62)
    for i, (_, r) in enumerate(snap.iterrows()):
        sig = issue_signals(r, th, team_ratios)
        p = float(probs[i]) if len(probs) else None
        if not sig and p is not None and p >= flag_p:
            top = expl[i][0]["label"] if expl and expl[i] else "pattern match"
            sig.append({"kind": "model_risk", "rule": "M-GBM", "severity": "medium" if p < 0.8 else "high", "strength": p,
                        "text": f"Risk model: {p:.0%} likely to miss {fmt_day(r['due'])} (driven by {top})",
                        "evidence": {"probability": f"{p:.0%}", "top_factor": top}})
        if not sig:
            continue
        sig.sort(key=lambda s: (-SEV_RANK[s["severity"]], KIND_PRIORITY.index(s["kind"])))
        main = sig[0]
        conf_rule = 0.55 + 0.4 * max(s["strength"] for s in sig)
        conf = conf_rule if p is None else 1 - (1 - conf_rule) * (1 - 0.6 * p)
        if main["kind"] == "model_risk":
            conf = p
        sev = main["severity"]
        if sev == "high" and r["days_left"] <= 1.0 and r["points"] >= 5:
            sev = "critical"
        ev = {"status": STATUS_LABEL[r["status"]], "points": r["points"], "due": str(r["due"]), "days_left": round(r["days_left"], 1),
              "logged_h": round(r["logged_h"], 1), "estimate_h": round(r["estimate_h"], 1)}
        for s in sig:
            ev.update(s["evidence"])
        findings.append({
            "id": fid(main["kind"], r["key"], r["sprint_id"]), "level": "issue", "kind": main["kind"], "severity": sev,
            "confidence": round(float(min(conf, 0.97)), 2), "team": r["team"], "sprint": sprint_name, "key": r["key"], "ref": r["ref"],
            "title": r["title"], "assignee": r["assignee"], "url": r["url"], "due": str(r["due"]), "points": r["points"],
            "headline": main["text"], "signals": [{"rule": s["rule"], "kind": s["kind"], "severity": s["severity"], "text": s["text"]} for s in sig],
            "rules": [s["rule"] for s in sig], "evidence": ev,
            "model": {"probability": round(p, 3) if p is not None else None, "top_factors": expl[i] if expl else []},
        })
    return findings


def wip_findings(snap: pd.DataFrame, th: dict, sprint_name: str, team: str) -> list[dict]:
    out = []
    if snap.empty:
        return out
    act = snap[snap["status"].isin(["in_progress", "blocked"])]
    for person, g in act.groupby("assignee"):
        if len(g) > th["wip_limit"]:
            hand = g.sort_values(["logged_ratio", "points"]).iloc[0]
            out.append({"id": fid("wip", team, person, sprint_name), "level": "person", "kind": "wip", "severity": "medium",
                        "confidence": 0.9, "team": team, "sprint": sprint_name, "key": None, "title": person, "assignee": person,
                        "headline": f"{person} has {len(g)} items in progress (WIP limit {th['wip_limit']})",
                        "rules": ["R-WIP"], "signals": [], "evidence": {"person": person, "wip": int(len(g)), "limit": th["wip_limit"],
                                                                      "items": g["ref"].tolist(), "handover_key": hand["ref"]},
                        "model": {}})
    return out


def sprint_findings(sa: dict, snap: pd.DataFrame, th: dict, probs: np.ndarray) -> list[dict]:
    out = []
    team, name = sa["team"], sa["sprint"]
    fc = sa["forecast"]
    p = fc.get("p_on_time")
    pth = th["on_time_probability"]
    if p is not None and p < pth["medium"] and sa["remaining"] > 0:
        sev = "critical" if p < 0.35 else ("high" if p < pth["high"] else "medium")
        # what would restore the target? cut the riskiest open items until remaining fits the P50 throughput
        target = 0.8
        need = max(sa["remaining"] - (fc.get("capacity_p80") or 0), 0)
        cut_keys, cut_pts = [], 0.0
        if not snap.empty and need > 0:
            order = {"todo": 0, "blocked": 1, "in_progress": 2}
            cand = snap.assign(p=probs if len(probs) == len(snap) else 0.0)
            cand = cand[cand["status"].isin(list(order))]
            cand = cand.assign(o=cand["status"].map(order)).sort_values(["o", "p", "points"], ascending=[True, False, False])
            for _, r in cand.iterrows():
                if cut_pts >= need:
                    break
                cut_keys.append(r["ref"])
                cut_pts += r["points"]
        slip = fc.get("slip_days_p50")
        out.append({"id": fid("forecast", team, name), "level": "sprint", "kind": "forecast", "severity": sev,
                    "confidence": round(1 - abs(0.5 - p) * 0.4, 2) if p is not None else 0.6, "team": team, "sprint": name,
                    "key": None, "title": name,
                    "headline": f"{p:.0%} chance to finish {name} on time; median finish {fmt_day(fc.get('finish_p50_date'))}"
                                + (f" (+{slip} day{'s' if slip != 1 else ''})" if slip and slip > 0 else ""),
                    "rules": ["S-FORECAST"], "signals": [],
                    "evidence": {"p_on_time": p, "remaining": sa["remaining"], "days_left": sa["days_left"],
                                 "burn_actual": sa["burn_actual"], "burn_needed": sa["burn_needed"],
                                 "finish_p50": fc.get("finish_p50_date"), "finish_p85": fc.get("finish_p85_date"),
                                 "linear_slope": fc["linear"].get("slope"), "linear_slip_days": fc["linear"].get("slip_days"),
                                 "cut_points": int(round(cut_pts)), "cut_keys": ", ".join(cut_keys[:3]) or "lowest-value items",
                                 "target": int(target * 100), "sprint": name, "mc_runs": fc.get("runs")},
                    "model": {}})
    if sa["committed"] > 0 and sa["added"] / sa["committed"] >= th["scope_creep_pct"]["medium"]:
        pct = sa["added"] / sa["committed"]
        added_keys = snap[snap["added_late"] > 0]["ref"].tolist() if not snap.empty else []
        out.append({"id": fid("scope", team, name), "level": "sprint", "kind": "scope_creep",
                    "severity": "high" if pct >= th["scope_creep_pct"]["high"] else "medium", "confidence": 0.95,
                    "team": team, "sprint": name, "key": None, "title": name,
                    "headline": f"{sa['added']:.0f} pts (+{pct:.0%}) added to {name} after day 1",
                    "rules": ["S-SCOPE"], "signals": [],
                    "evidence": {"committed": sa["committed"], "added_points": int(sa["added"]), "added_pct": round(pct, 2),
                                 "added_keys": ", ".join(added_keys[:4]) or "the added items", "sprint": name}, "model": {}})
    v = sa["velocity"]
    if v.get("n", 0) >= 4 and v.get("slope_pct", 0) <= th["velocity_slope_pct"] and v["last"] < v["mean"]:
        s = v["series"]
        # length of the current decline
        run = 1
        for a, b in zip(s[::-1][1:], s[::-1]):
            if a > b:
                run += 1
            else:
                break
        window = max(run, 3)
        start_v = s[-window]
        drop = (start_v - s[-1]) / start_v if start_v else 0
        out.append({"id": fid("velocity", team), "level": "team", "kind": "velocity_trend",
                    "severity": "high" if drop >= 0.2 else "medium", "confidence": round(min(0.95, 0.6 + 0.35 * v.get("r2", 0)), 2),
                    "team": team, "sprint": name, "key": None, "title": team,
                    "headline": f"Velocity down {window - 1} sprints in a row: {start_v:.0f} → {s[-1]:.0f} pts (−{drop:.0%})",
                    "rules": ["S-VELOCITY"], "signals": [],
                    "evidence": {"series": s[-6:], "slope": v["slope"], "slope_pct": v["slope_pct"], "r2": v["r2"], "cv": v["cv"],
                                 "drop_pct": int(round(drop * 100)), "window": window - 1}, "model": {}})
    if v.get("mean3") and sa["committed"] > th["overcommit_ratio"] * v["mean3"]:
        out.append({"id": fid("overcommit", team, name), "level": "sprint", "kind": "overcommit", "severity": "medium",
                    "confidence": 0.85, "team": team, "sprint": name, "key": None, "title": name,
                    "headline": f"Committed {sa['committed']:.0f} pts vs a 3-sprint average of {v['mean3']:.0f}",
                    "rules": ["S-OVERCOMMIT"], "signals": [],
                    "evidence": {"committed": int(sa["committed"]), "avg_velocity": int(round(v["mean3"])), "sprint": name}, "model": {}})
    return out
