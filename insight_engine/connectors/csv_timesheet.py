"""Generic CSV time-tracking connector (Clockify / Harvest / Tempo exports). Column names come from config."""
from __future__ import annotations

import hashlib

import pandas as pd

from insight_engine.connectors.base import Connector, register
from insight_engine.schema import Frames


@register("csv_timesheet")
class CSVTimesheetConnector(Connector):
    def fetch(self) -> pd.DataFrame:
        path = self.cfg.resolve(self.src["path"])
        self.raw_bytes = path.read_bytes()
        return pd.read_csv(path, dtype=str).fillna("")

    def run(self):
        raw = self.fetch()
        self.raw_sha256 = hashlib.sha256(self.raw_bytes).hexdigest()
        frames = self.normalize(raw)
        return frames, {"source": self.name, "type": self.type_name, "mode": "file", "requests": 1,
                        "sha256": self.raw_sha256, "rows": frames.counts()}

    def normalize(self, df: pd.DataFrame) -> Frames:
        c = self.src["columns"]
        tmpl = self.src.get("issue_key", "{issue}")
        hh, mm = (int(x) for x in self.src.get("timestamp", "17:00").split(":"))
        rows = []
        for _, r in df.iterrows():
            if not r[c["issue"]]:
                key = ""      # kept so the data-quality check can count unmatched entries
            else:
                key = tmpl.format(project=r[c["project"]], issue=r[c["issue"]])
            hours = float(r[c["hours"]] or 0)
            end = pd.Timestamp(r[c["date"]]).tz_localize(self.cfg.tz) + pd.Timedelta(hours=hh, minutes=mm)
            rows.append({"key": key, "started": end - pd.Timedelta(hours=hours), "ts": end, "hours": hours,
                         "author": r[c["person"]], "source": self.name})
        return Frames.build(worklogs=rows)
