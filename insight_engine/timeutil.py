"""Business-time arithmetic: everything the engine says about "days" means working days."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

EPOCH = np.datetime64("2020-01-06")   # a Monday


class BusinessClock:
    def __init__(self, tz: str = "UTC", start: str = "09:00", hours: float = 8.5, holidays: list | None = None):
        self.tz = ZoneInfo(tz)
        h, m = (int(x) for x in start.split(":"))
        self.start = time(h, m)
        self.hours = float(hours)
        self.holidays = np.array([np.datetime64(str(d)) for d in (holidays or [])], dtype="datetime64[D]")

    @classmethod
    def from_config(cls, cfg: dict) -> "BusinessClock":
        e = cfg["engine"]
        return cls(e.get("timezone", "UTC"), e.get("workday_start", "09:00"), e.get("workday_hours", 8.5),
                   e.get("public_holidays", []))

    # coordinate = business days since EPOCH, fractional within the working day
    def coord(self, ts) -> np.ndarray:
        s = pd.to_datetime(pd.Series(ts if isinstance(ts, (list, np.ndarray, pd.Series, pd.Index)) else [ts]), utc=True)
        local = s.dt.tz_convert(self.tz)
        days = local.dt.tz_localize(None).dt.normalize().values.astype("datetime64[D]")
        whole = np.busday_count(EPOCH, days, holidays=self.holidays).astype(float)
        is_bd = np.is_busday(days, holidays=self.holidays)
        start_h = self.start.hour + self.start.minute / 60
        hour = local.dt.hour.values + local.dt.minute.values / 60 + local.dt.second.values / 3600
        frac = np.clip((hour - start_h) / self.hours, 0.0, 1.0)
        return whole + np.where(is_bd, frac, 0.0)

    def bdays(self, t0, t1) -> float:
        return float(self.coord(t1)[0] - self.coord(t0)[0])

    def is_bday(self, d: date) -> bool:
        return bool(np.is_busday(np.datetime64(d), holidays=self.holidays))

    def add_bdays(self, d: date, n: int) -> date:
        return pd.Timestamp(np.busday_offset(np.datetime64(d), n, roll="forward", holidays=self.holidays)).date()

    def end_of(self, d: date) -> datetime:
        return datetime.combine(d, self.start, self.tz) + timedelta(hours=self.hours)

    def start_of(self, d: date) -> datetime:
        return datetime.combine(d, self.start, self.tz)

    def bday_range(self, d0: date, d1: date) -> list[date]:
        days = pd.bdate_range(d0, d1, freq="C", holidays=[pd.Timestamp(h) for h in self.holidays.astype(str)])
        return [x.date() for x in days]

    def local(self, ts) -> datetime:
        return pd.Timestamp(ts).tz_convert(self.tz).to_pydatetime()
