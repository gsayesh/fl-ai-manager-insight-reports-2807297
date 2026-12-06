"""Rule-based playbook: one concrete action (owner + deadline) per finding, and a plain-English briefing."""
from __future__ import annotations

import hashlib
from datetime import datetime, time
from pathlib import Path

import pandas as pd
import yaml

from insight_engine.analysis.signals import fmt_day


class _Safe(dict):
    def __missing__(self, k):
        return "{" + k + "}"


def _fmt(v):
    if isinstance(v, float):
        return f"{v:.0f}" if abs(v - round(v)) < 0.05 else f"{v:.1f}"
    return v


class Playbook:
    def __init__(self, path: str | Path, cfg, clock) -> None:
        self.path = Path(path)
        text = self.path.read_text()
        self.sha256 = hashlib.sha256(text.encode()).hexdigest()
        doc = yaml.safe_load(text)
        self.version = str(doc.get("version", "1"))
        self.rules = doc["rules"]
        self.cfg, self.clock = cfg, clock

    def rule_for(self, kind: str) -> dict | None:
        return next((r for r in self.rules if r["when"]["kind"] == kind), None)

    def _deadline(self, as_of: datetime, spec: dict) -> datetime:
        local = pd.Timestamp(as_of).tz_convert(self.clock.tz)
        d = local.date()
        if not self.clock.is_bday(d):
            d = self.clock.add_bdays(d, 0)
        hh, mm = (int(x) for x in spec.get("time", "17:00").split(":"))
        d = self.clock.add_bdays(d, int(spec.get("bdays", 0)))
        due = datetime.combine(d, time(hh, mm), self.clock.tz)
        if due <= local.to_pydatetime():
            due = datetime.combine(self.clock.add_bdays(d, 1), time(hh, mm), self.clock.tz)
        return due

    def actions(self, findings: list[dict], as_of: datetime) -> list[dict]:
        out = []
        for f in findings:
            rule = self.rule_for(f["kind"])
            if rule is None:
                continue
            roles = self.cfg["teams"].get(f["team"], {})
            ctx = _Safe({k: _fmt(v) for k, v in f.get("evidence", {}).items()})
            ctx.update({k: v for k, v in roles.items() if isinstance(v, str) and k != "key"})
            ctx.update({"key": f.get("ref") or f.get("key") or "", "title": f.get("title", ""), "assignee": f.get("assignee") or "",
                        "sprint": f.get("sprint", ""), "team": f["team"]})
            if f["kind"] == "model_risk":
                ctx["probability"] = f"{f['model']['probability']:.0%}"
                ctx["top_factor"] = (f["model"]["top_factors"] or [{"label": "pattern match"}])[0]["label"]
            due = self._deadline(as_of, rule.get("due", {}))
            ctx["due"] = f"{fmt_day(due.date())} {due:%H:%M}"
            owner_role = rule.get("owner", "delivery_lead")
            owner = f.get("assignee") if owner_role == "assignee" and f.get("assignee") else roles.get(owner_role, owner_role)
            text = rule["action"].format_map(ctx)
            out.append({"id": "A-" + f["id"][2:], "finding_id": f["id"], "rule": rule["id"], "team": f["team"], "key": f.get("key"),
                        "ref": f.get("ref") or f.get("key"),
                        "text": text, "owner": owner, "owner_role": "assignee" if owner_role == "assignee" else owner_role.replace("_", " "),
                        "due": due.isoformat(), "due_label": f"{fmt_day(due.date())}, {due:%H:%M}", "priority": rule.get("priority", 3),
                        "severity": f["severity"]})
        sev = {"critical": 0, "high": 1, "medium": 2, "low": 3}
        out.sort(key=lambda a: (a["due"], sev[a["severity"]], a["priority"]))
        return out


# ---------------------------------------------------------------------------- narrative
STATUS_WORD = {"at_risk": "At risk", "watch": "Watch", "on_track": "On track"}


def _pct(p) -> str:
    return f"{p:.0%}" if p is not None else "n/a"


def team_line(t: dict, findings: list[dict]) -> str:
    fc = t["forecast"]
    bits = [f"{_pct(fc.get('p_on_time'))} chance to finish {t['sprint']} on time"]
    slip = fc.get("slip_days_p50")
    if slip and slip > 0:
        bits.append(f"median finish {fmt_day(fc.get('finish_p50_date'))} (+{slip} day{'s' if slip != 1 else ''})")
    tf = [f for f in findings if f["team"] == t["team"]]
    for kind, phrase in (("scope_creep", lambda f: f"{f['evidence']['added_points']} pts added after day 1"),
                         ("velocity_trend", lambda f: f"velocity down {f['evidence']['drop_pct']}% over {f['evidence']['window']} sprints"),
                         ("overcommit", lambda f: f"committed {f['evidence']['committed']} vs {f['evidence']['avg_velocity']} average"),
                         ("blocked", lambda f: f"{f.get('ref')} blocked {f['evidence']['blocked_days']} days"),
                         ("wip", lambda f: f"{f['evidence']['person']} has {f['evidence']['wip']} items in progress")):
        for f in [x for x in tf if x["kind"] == kind][:1]:
            bits.append(phrase(f))
    return "; ".join(bits[:4]) + "."


def rules_narrative(teams: list[dict], findings: list[dict], actions: list[dict], prev: dict | None = None) -> dict:
    n = len(teams)
    at_risk = [t for t in teams if t["status"] == "at_risk"]
    watch = [t for t in teams if t["status"] == "watch"]
    ok = [t for t in teams if t["status"] == "on_track"]
    worst = min(teams, key=lambda t: t["forecast"].get("p_on_time") if t["forecast"].get("p_on_time") is not None else 1)
    p = worst["forecast"].get("p_on_time")
    if at_risk:
        headline = f"{len(at_risk)} of {n} sprints {'is' if len(at_risk) == 1 else 'are'} off track: {worst['team']} has a {_pct(p)} chance of finishing {worst['sprint'].split(' ', 1)[-1]} on time."
    elif watch:
        headline = f"No sprint is off track yet, but {len(watch)} of {n} need{'s' if len(watch) == 1 else ''} a decision this week."
    else:
        headline = f"All {n} sprints are on track; {len(findings)} item{'s' if len(findings) != 1 else ''} to keep an eye on."
    lede = []

    def causes(team: str) -> list[str]:
        out = []
        tf = [f for f in findings if f["team"] == team]
        for f in tf:
            e = f["evidence"]
            if f["kind"] == "overcommit":
                out.append(f"is committed {e['committed']} pts against a recent average of {e['avg_velocity']}")
            elif f["kind"] == "velocity_trend":
                out.append(f"has lost {e['drop_pct']}% of its velocity in {e['window']} sprints")
            elif f["kind"] == "scope_creep":
                out.append(f"took on {e['added_points']} pts of new work after day 1")
            elif f["kind"] == "wip":
                out.append(f"has one developer juggling {e['wip']} items")
        for f in tf:
            if len(out) >= 2:
                break
            if f["kind"] in ("blocked", "stale", "overrun", "review_wait"):
                out.append({"blocked": f"has {f.get('ref')} blocked", "stale": f"has {f.get('ref')} stalled",
                            "overrun": f"has {f.get('ref')} well over estimate", "review_wait": f"has {f.get('ref')} stuck in review"}[f["kind"]])
        return out[:2]

    for t in sorted(at_risk + watch, key=lambda t: t["forecast"].get("p_on_time") or 0):
        c = causes(t["team"])
        if c:
            lede.append(f"{t['team']} " + " and ".join(c) + ".")
    if ok:
        names = [t["team"] for t in ok]
        lede.append((" and ".join(names) if len(names) <= 2 else ", ".join(names[:-1]) + " and " + names[-1]) + (" is" if len(names) == 1 else " are") + " on track.")
    today = [a for a in actions if a["due"][:10] == (actions[0]["due"][:10] if actions else "")]
    changes = []
    if prev:
        prev_ids = {f["id"] for f in prev.get("findings", [])}
        cur_ids = {f["id"] for f in findings}
        new, resolved = len(cur_ids - prev_ids), len(prev_ids - cur_ids)
        changes.append(f"{new} new finding{'s' if new != 1 else ''} and {resolved} resolved since the {prev.get('cadence', 'previous')} report of {fmt_day(prev.get('as_of', '')[:10]) if prev.get('as_of') else 'last run'}.")
        pmap = {t["team"]: t["forecast"].get("p_on_time") for t in prev.get("teams", [])}
        for t in teams:
            a, b = pmap.get(t["team"]), t["forecast"].get("p_on_time")
            if a is not None and b is not None and abs(b - a) >= 0.15:
                changes.append(f"{t['team']} on-time chance {'fell' if b < a else 'rose'} from {_pct(a)} to {_pct(b)}.")
    if today:
        lede.append(f"{len(today)} action{'s' if len(today) != 1 else ''} {'are' if len(today) != 1 else 'is'} due today.")
    return {"mode": "rules", "headline": headline, "lede": " ".join(lede),
            "team_summaries": [{"team": t["team"], "status": STATUS_WORD[t["status"]], "summary": team_line(t, findings)} for t in teams],
            "changes": changes, "actions_due_first_day": len(today)}
