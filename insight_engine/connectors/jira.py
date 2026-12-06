"""Jira Cloud: Agile REST 1.0 for boards/sprints, REST v3 /search/jql (changelog + worklogs) for issues."""
from __future__ import annotations

from typing import Any

import pandas as pd

from insight_engine.connectors.base import Connector, register
from insight_engine.schema import Frames

FIELDS = ["summary", "issuetype", "status", "assignee", "created", "duedate", "timeoriginalestimate", "labels",
          "issuelinks", "worklog", "resolutiondate"]


@register("jira")
class JiraConnector(Connector):
    def fetch(self) -> dict[str, Any]:
        auth = (self.src["auth"]["email"], self.src["auth"]["token"]) if not self.demo else None
        self.transport = self.make_transport(auth=auth)
        sp, sf = self.src["fields"]["story_points"], self.src["fields"]["sprint"]
        out: dict[str, Any] = {}
        for b in self.src["boards"]:
            sprints, start = [], 0
            while True:
                body, _ = self.transport.get(f"/rest/agile/1.0/board/{b['board_id']}/sprint", {"startAt": str(start)})
                sprints += body["values"]
                if body.get("isLast", True):
                    break
                start += body.get("maxResults", 50)
            jql = f"project = {b['project']} AND sprint in ({', '.join(str(s['id']) for s in sprints)}) ORDER BY key"
            issues, token = [], None
            while True:
                req = {"jql": jql, "fields": FIELDS + [sp, sf], "expand": "changelog", "maxResults": 50}
                if token:
                    req["nextPageToken"] = token
                body, _ = self.transport.post("/rest/api/3/search/jql", req)
                for iss in body["issues"]:
                    wl = iss["fields"].get("worklog") or {}
                    if wl.get("total", 0) > len(wl.get("worklogs", [])):      # page through long worklog lists
                        more, _ = self.transport.get(f"/rest/api/3/issue/{iss['key']}/worklog", {"maxResults": "5000"})
                        wl["worklogs"] = more["worklogs"]
                    issues.append(iss)
                token = body.get("nextPageToken")
                if body.get("isLast", True) or not token:
                    break
            out[b["project"]] = {"board": b, "sprints": sprints, "issues": issues}
        return out

    def normalize(self, raw: dict[str, Any]) -> Frames:
        sp, sf = self.src["fields"]["story_points"], self.src["fields"]["sprint"]
        smap = self.src["status_map"]
        base = self.src.get("base_url", "").rstrip("/")
        rows: dict[str, list] = {k: [] for k in ("sprints", "issues", "membership", "events", "worklogs")}
        for project, block in raw.items():
            team = block["board"]["team"]
            names = {}
            for s in block["sprints"]:
                sid = f"jira:{s['id']}"
                names[s["name"]] = sid
                rows["sprints"].append({"team": team, "sprint_id": sid, "name": s["name"], "start": s.get("startDate"),
                                        "end": s.get("endDate"), "state": s.get("state"), "goal": s.get("goal", ""),
                                        "source": self.name})
            for iss in block["issues"]:
                f, key = iss["fields"], iss["key"]
                blocked_by = ", ".join(l["inwardIssue"]["key"] for l in f.get("issuelinks", [])
                                       if l.get("type", {}).get("inward") == "is blocked by" and "inwardIssue" in l)
                rows["issues"].append({
                    "key": key, "team": team, "title": f.get("summary"), "type": (f.get("issuetype") or {}).get("name"),
                    "points": f.get(sp), "estimate_h": (f.get("timeoriginalestimate") or 0) / 3600 or None,
                    "assignee": (f.get("assignee") or {}).get("displayName", "Unassigned"), "due": f.get("duedate"),
                    "created": f.get("created"), "url": f"{base}/browse/{key}", "labels": ",".join(f.get("labels") or []),
                    "blocked_by": blocked_by, "source": self.name})
                # sprint membership over time, from the Sprint field history
                hist = sorted(iss.get("changelog", {}).get("histories", []), key=lambda h: h["created"])
                sprint_changes = [(h["created"], it) for h in hist for it in h["items"] if it.get("fieldId") == sf or it["field"] == "Sprint"]
                current = [s["name"] for s in (f.get(sf) or [])]
                if not sprint_changes:
                    for nm in current:
                        rows["membership"].append({"key": key, "sprint_id": names.get(nm), "added_at": f.get("created"),
                                                   "removed_at": None, "carried": False})
                else:
                    first_from = [x.strip() for x in (sprint_changes[0][1].get("fromString") or "").split(",") if x.strip()]
                    for nm in first_from:
                        rows["membership"].append({"key": key, "sprint_id": names.get(nm), "added_at": f.get("created"),
                                                   "removed_at": None, "carried": False})
                    for ts, it in sprint_changes:
                        before = {x.strip() for x in (it.get("fromString") or "").split(",") if x.strip()}
                        after = [x.strip() for x in (it.get("toString") or "").split(",") if x.strip()]
                        for nm in after:
                            if nm not in before:
                                rows["membership"].append({"key": key, "sprint_id": names.get(nm), "added_at": ts,
                                                           "removed_at": None, "carried": bool(before)})
                # status transitions
                rows["events"].append({"key": key, "ts": f.get("created"), "status": "todo", "raw_status": "Created",
                                       "author": None})
                for h in hist:
                    for it in h["items"]:
                        if it["field"] == "status":
                            rows["events"].append({"key": key, "ts": h["created"], "status": smap.get(it.get("toString")),
                                                   "raw_status": it.get("toString"),
                                                   "author": (h.get("author") or {}).get("displayName")})
                for w in (f.get("worklog") or {}).get("worklogs", []):
                    rows["worklogs"].append({"key": key, "started": w["started"], "ts": None,
                                             "hours": w["timeSpentSeconds"] / 3600,
                                             "author": (w.get("author") or {}).get("displayName"), "source": self.name})
        fr = Frames.build(**rows)
        fr.worklogs["ts"] = (fr.worklogs["started"] + pd.to_timedelta(fr.worklogs["hours"], unit="h")).dt.as_unit("ns")
        return fr
