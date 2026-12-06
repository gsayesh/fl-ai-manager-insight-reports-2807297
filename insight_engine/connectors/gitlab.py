"""GitLab REST v4: milestones as sprints, issue weight as points, scoped workflow labels as status,
resource label/state/milestone events as history, time_stats for estimates. Time entries come from
the timesheet connector (or GraphQL timelogs on GitLab Premium)."""
from __future__ import annotations

from typing import Any

import pandas as pd

from insight_engine.connectors.base import Connector, register
from insight_engine.schema import Frames


@register("gitlab")
class GitLabConnector(Connector):
    def _pages(self, path: str, params: dict | None = None) -> list:
        out, page = [], 1
        while True:
            body, headers = self.transport.get(path, {**(params or {}), "per_page": "100", "page": str(page)})
            out += body
            nxt = headers.get("X-Next-Page") or headers.get("x-next-page")
            if not nxt:
                return out
            page = int(nxt)

    def fetch(self) -> dict[str, Any]:
        self.transport = self.make_transport(headers={"PRIVATE-TOKEN": self.src.get("token", "")} if not self.demo else None)
        out = {}
        for p in self.src["projects"]:
            pid = p["project_id"]
            milestones = self._pages(f"/api/v4/projects/{pid}/milestones")
            issues = self._pages(f"/api/v4/projects/{pid}/issues", {"scope": "all", "state": "all"})
            history = {}
            for iss in issues:
                base = f"/api/v4/projects/{pid}/issues/{iss['iid']}"
                history[iss["iid"]] = {k: self._pages(f"{base}/{k}") for k in
                                       ("resource_label_events", "resource_state_events", "resource_milestone_events")}
            mrs = self._pages(f"/api/v4/projects/{pid}/merge_requests", {"state": "all"})
            out[p["path"]] = {"project": p, "milestones": milestones, "issues": issues, "history": history, "mrs": mrs}
        return out

    def normalize(self, raw: dict[str, Any]) -> Frames:
        lmap = self.src["label_map"]
        rows: dict[str, list] = {k: [] for k in ("sprints", "issues", "membership", "events", "worklogs")}
        for path, block in raw.items():
            team = block["project"]["team"]
            ms_ids = {}
            for m in block["milestones"]:
                sid = f"gitlab:{m['id']}"
                ms_ids[m["id"]] = sid
                start = pd.Timestamp(m["start_date"]).tz_localize(self.cfg.tz) + pd.Timedelta(hours=9)
                end = pd.Timestamp(m["due_date"]).tz_localize(self.cfg.tz) + pd.Timedelta(hours=17, minutes=30)
                short = self.cfg.get("teams", {}).get(team, {}).get("key", path.split("/")[0])
                rows["sprints"].append({"team": team, "sprint_id": sid, "name": f"{short} {m['title']}",
                                        "start": start, "end": end, "state": m["state"], "goal": m.get("description", ""),
                                        "source": self.name})
            for iss in block["issues"]:
                key = iss["references"]["full"]
                labels = iss.get("labels", [])
                rows["issues"].append({
                    "key": key, "team": team, "title": iss["title"],
                    "type": next((l.split("::")[1].title() for l in labels if l.startswith("type::")), "Issue"),
                    "points": iss.get("weight"), "estimate_h": (iss.get("time_stats") or {}).get("time_estimate", 0) / 3600 or None,
                    "assignee": (iss.get("assignees") or [{}])[0].get("name", "Unassigned"), "due": iss.get("due_date"),
                    "created": iss["created_at"], "url": iss.get("web_url"),
                    "labels": ",".join(l for l in labels if not l.startswith(("workflow::", "type::"))),
                    "blocked_by": "", "source": self.name})
                h = block["history"].get(iss["iid"], {})
                mev = sorted(h.get("resource_milestone_events", []), key=lambda e: e["created_at"])
                if mev:
                    open_ = {}
                    for e in mev:
                        sid = ms_ids.get(e["milestone"]["id"])
                        if e["action"] == "add":
                            open_[sid] = {"key": key, "sprint_id": sid, "added_at": e["created_at"], "removed_at": None,
                                          "carried": any(x["action"] == "remove" and x["created_at"] == e["created_at"] for x in mev)}
                            rows["membership"].append(open_[sid])
                        elif e["action"] == "remove" and sid in open_:
                            pass      # a carried issue stays part of the old sprint's history (as unfinished)
                elif iss.get("milestone"):
                    rows["membership"].append({"key": key, "sprint_id": ms_ids.get(iss["milestone"]["id"]),
                                               "added_at": iss["created_at"], "removed_at": None, "carried": False})
                # status timeline = workflow label + open/closed state
                evs = [(e["created_at"], "label", e) for e in h.get("resource_label_events", [])] + \
                      [(e["created_at"], "state", e) for e in h.get("resource_state_events", [])]
                evs.sort(key=lambda x: (x[0], 0 if x[1] == "label" and x[2]["action"] == "remove" else 1))
                rows["events"].append({"key": key, "ts": iss["created_at"], "status": "todo", "raw_status": "opened", "author": None})
                label, closed, last = None, False, "todo"
                for ts, kind, e in evs:
                    if kind == "label":
                        name = e["label"]["name"]
                        if name not in lmap:
                            continue
                        label = name if e["action"] == "add" else (None if label == name else label)
                    else:
                        closed = e["state"] == "closed"
                    status = "done" if closed else lmap.get(label, "todo") if label else ("in_progress" if last == "done" else "todo")
                    if status != last:
                        rows["events"].append({"key": key, "ts": ts, "status": status,
                                               "raw_status": label or ("closed" if closed else "opened"),
                                               "author": (e.get("user") or {}).get("name")})
                        last = status
        return Frames.build(**rows)
