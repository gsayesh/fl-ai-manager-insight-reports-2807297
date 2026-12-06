"""Synthetic demo data generator. Every person, issue and number here is made up.

It writes *recorded API responses* ("cassettes") in the exact shapes returned by
  * Jira Cloud  - Agile REST 1.0 (board sprints) + REST v3 /search/jql (changelog, worklogs)
  * GitLab v4   - milestones, issues (weight, time_stats), resource label/state/milestone events, MRs
  * a timesheet CSV export (time tracking for the GitLab teams, read by the CSV connector)
so the production connectors parse them unchanged through a FixtureTransport.

It also writes validation/manual_delays.csv: the delays a delivery manager logged by hand
during Sprint 7 (16-27 Nov 2026), used by `insight validate` for the 90 % recall acceptance test.

    python -m insight_engine.demo.generate --out data/demo
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random

import numpy as np
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Australia/Sydney")
NOW = datetime(2026, 12, 7, 7, 0, tzinfo=TZ)          # Monday 07:00 AEDT - the weekly run
SPRINT1_START = date(2026, 8, 24)                      # Monday
N_SPRINTS = 8
DAY_HOURS = 6.5                                        # focused hours a developer logs per day

TEAMS: dict[str, dict] = {
    "AAW": dict(name="AutoAuctionsWeekly", source="jira", board=12, project_id="10012",
                devs=["Liam Chen", "Sofia Marić", "Josh Pearce", "Hannah Lee", "Mateo Silva"],
                velocity=[40, 43, 41, 44, 42, 45, 43, None], commit8=44, seed=11,
                stems=["Bid increment rules for reserve auctions", "Auction countdown websocket reconnect",
                       "Seller listing photo uploader v2", "Watchlist email digest", "Dealer bulk CSV import",
                       "Vehicle condition report PDF", "Saved search alerts", "Reserve price reveal animation",
                       "Buyer premium calculator", "Auction results archive page", "Finance pre-approval widget",
                       "Odometer field validation", "Lot image CDN migration", "Seller payout statements",
                       "Mobile bid sheet redesign", "Search ranking: ending-soon boost"]),
    "BFS": dict(name="BusinessesForSaleWeekly", source="jira", board=14, project_id="10014",
                devs=["Aisha Rahman", "Ben Carter", "Chloe Nguyen", "Ethan Brooks"],
                velocity=[40, 41, 39, 40, 37, 34, 31, None], commit8=40, seed=23,
                stems=["Listing valuation calculator", "NDA e-sign flow for buyer enquiries",
                       "Broker dashboard: enquiry pipeline", "Search filters: industry & turnover",
                       "Prospectus PDF upload", "Premium listing upgrade checkout", "Franchise category pages",
                       "Seller verification badges", "Enquiry spam scoring", "Weekly newsletter builder",
                       "Map view for listings", "Broker CRM export", "Listing expiry reminders",
                       "Data room access log", "Price history chart", "Industry benchmark report"]),
    "BITE": dict(name="BiteBuys", source="gitlab", project_id=311, path="bitebuys/marketplace",
                 devs=["Noah Williams", "Zara Ahmed", "Lucas Martin", "Mia Johnson", "Ravi Patel"],
                 velocity=[44, 52, 38, 49, 41, 55, 39, None], commit8=32, seed=37,
                 stems=["Seller onboarding KYC", "Delivery slot picker", "Promo codes engine", "Menu import from CSV",
                        "Order tracking push notifications", "Allergen filter", "Seller ratings & reviews",
                        "Basket recovery emails", "Kitchen display app sync", "Refund workflow",
                        "Seller storefront themes", "Search: cuisine facets", "Courier hand-off QR codes",
                        "Dietary badges on menu items", "Seller payout schedule", "Group order links"]),
    "RLW": dict(name="RugbyLeagueWeekly", source="gitlab", project_id=318, path="rlw/web",
                devs=["Jack Murphy", "Ella Wilson", "Isaac Hughes"],
                velocity=[27, 29, 28, 30, 29, 31, 30, None], commit8=30, seed=41,
                stems=["Live match centre scores feed", "Ladder table auto-update", "Tipping competition leaderboard",
                       "Article paywall metering", "Fixture calendar export (ICS)", "Team pages SEO schema",
                       "Player stats comparison", "Podcast episode pages", "Comment moderation queue",
                       "Push alerts for team news", "Match report template", "Video highlights carousel",
                       "Newsletter signup A/B test", "Club history timeline", "Injury list widget"]),
}

# ----------------------------------------------------------------------------- calendar
def sprint_start(k: int) -> date:
    return SPRINT1_START + timedelta(days=14 * (k - 1))


def bday(k: int, j: int) -> date:
    """Business day j of sprint k; j may run past 9 (next sprints) or below 0 (earlier sprints)."""
    idx = (k - 1) * 10 + j
    k, j = idx // 10 + 1, idx % 10
    week, d = divmod(j, 5)
    return sprint_start(k) + timedelta(days=7 * week + d)


def at(k: int, x: float) -> datetime:
    """Sprint-day coordinate -> wall clock. x=2.5 is 13:15 on the 3rd business day."""
    j = int(math.floor(x + 1e-9))
    frac = min(max(x - j, 0.0), 0.999)
    return datetime.combine(bday(k, j), time(9, 0), TZ) + timedelta(hours=8.5 * frac)


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds")


# ----------------------------------------------------------------------------- model
@dataclass
class Item:
    team: str
    sprint: int
    num: int
    title: str
    kind: str
    points: int | None
    estimate_h: float
    assignee: str
    added: float = -0.4                       # sprint-day coordinate the item joined the sprint
    segments: list[tuple[float, str]] = field(default_factory=list)   # (x, status) transitions
    work: list[tuple[float, float]] = field(default_factory=list)      # (from, to) logged-work intervals
    due_x: float = 9.0
    due: date | None = None
    pattern: str | None = None
    carried_from: int | None = None
    origin: int = 0
    blocker: str | None = None
    labels: list[str] = field(default_factory=list)

    @property
    def done_x(self) -> float | None:
        return self.segments[-1][0] if self.segments and self.segments[-1][1] == "done" else None

    @property
    def due_date(self) -> date:
        return self.due or bday(self.sprint, int(math.floor(self.due_x)))

    def late(self) -> bool:
        d = self.done_x
        return d is None or bday(self.sprint, int(math.floor(d))) > self.due_date


PATTERN_CATEGORY = {
    "blocked": "Blocked by dependency", "stale": "Stalled - assignee pulled to incidents",
    "overrun": "Underestimated", "late_start": "Started too late", "reopened": "Failed QA / reopened",
    "review_stall": "Waiting for code review", "silent": "External outage on due date",
}


def build_timeline(it: Item, rng: random.Random, s: float, d: float, r: float, pattern: str | None, k: float = 2.2) -> None:
    """Fill segments/work for one item starting at s with dev time d and review time r."""
    seg = [(it.added, "todo")]
    work: list[tuple[float, float]] = []
    if pattern == "blocked":
        w = rng.uniform(0.6, 1.0)
        b = rng.uniform(3.0, 4.2)
        seg += [(s, "in_progress"), (s + w, "blocked"), (s + w + b, "in_progress")]
        work += [(s, s + w), (s + w + b, s + b + d)]
        t = s + b + d
        seg += [(t, "review"), (t + r, "done")]
    elif pattern == "stale":
        w = rng.uniform(0.5, 0.9)
        g = rng.uniform(3.0, 4.0)
        seg += [(s, "in_progress")]
        work += [(s, s + w), (s + w + g, s + g + d)]
        t = s + g + d
        seg += [(t, "review"), (t + r, "done")]
    elif pattern == "overrun":
        seg += [(s, "in_progress")]
        work += [(s, s + d * k)]
        t = s + d * k
        seg += [(t, "review"), (t + r, "done")]
    elif pattern == "reopened":
        seg += [(s, "in_progress"), (s + d, "review"), (s + d + r, "done")]
        work += [(s, s + d)]
        t = s + d + r + 0.3
        fix = rng.uniform(2.0, 2.8)
        seg += [(t, "in_progress"), (t + fix, "review"), (t + fix + 0.6, "done")]
        work += [(t, t + fix)]
    elif pattern == "review_stall":
        seg += [(s, "in_progress"), (s + d, "review")]
        work += [(s, s + d)]
        R = rng.uniform(3.6, 4.2)
        seg += [(s + d + R, "done")]
    elif pattern == "silent":
        seg += [(s, "in_progress"), (s + d, "review")]
        work += [(s, s + d)]
        seg += [(it.due_x + 0.75, "blocked"), (it.due_x + 2.6, "done")]
    else:  # normal (also late_start - the lateness comes from s)
        seg += [(s, "in_progress"), (s + d, "review"), (s + d + r, "done")]
        work += [(s, s + d)]
    it.segments = seg
    it.work = work


def plan_sprint(team: str, k: int, rng: random.Random, carry_in: list[Item], counter: list[int],
                planted: list[str], noise: list[str], target_points: int, fill_to_velocity: bool) -> list[Item]:
    """Plan + simulate one sprint. Carried-over items keep their own (shifted) timelines."""
    cfg = TEAMS[team]
    devs = cfg["devs"]

    def new_item(points: int, pattern: str | None) -> Item:
        counter[0] += 1
        stem = cfg["stems"][(counter[0] * 7 + k) % len(cfg["stems"])]
        kind = rng.choices(["Story", "Bug", "Task"], [0.62, 0.22, 0.16])[0]
        if kind == "Bug":
            title = rng.choice(["{s}: fix Safari layout break", "{s}: fix timeout under load", "{s}: fix wrong totals",
                                "{s}: fix duplicate notifications", "{s}: fix error on empty state"]).format(s=stem)
        elif kind == "Task":
            title = rng.choice(["{s}: monitoring & alerts", "{s}: test coverage", "Refactor {s}", "{s}: analytics events"]
                               ).format(s=stem if not stem[0].isupper() or stem.startswith(("PPSR", "SEO")) else stem[0].lower() + stem[1:]) \
                if False else rng.choice(["{s}: monitoring & alerts", "{s}: test coverage", "{s}: analytics events"]).format(s=stem)
        else:
            title = stem
        est = round(points * 4.5 * rng.uniform(0.85, 1.15) * 2) / 2
        return Item(team, k, 100 + counter[0], title, kind, points, est, devs[counter[0] % len(devs)],
                    pattern=pattern, origin=k)

    def simulate(it: Item) -> None:
        """Every item gets its due date from the same planning rule; patterns only change what then happens,
        so nothing about a future delay is visible at planning time (no label leakage into the model)."""
        pts = it.points or 2
        d = pts * 0.62 * rng.uniform(0.8, 1.2)
        r = rng.uniform(0.3, 0.7)
        latest = max(0.0, 8.6 - d - r)
        s = rng.uniform(0.0, latest)
        it.due_x = min(9.0, math.floor(s + d + r + rng.uniform(0.4, 1.4)) + 1)
        p = it.pattern
        if p == "late_start":
            build_timeline(it, rng, s + rng.uniform(2.8, 3.6), d, r, None)
        elif p == "overrun":
            build_timeline(it, rng, s, d, r, "overrun", k=max(rng.uniform(2.0, 2.4), 1 + 2.7 / d))
        elif p == "silent":
            day = math.floor(it.due_x)
            s2 = day - 0.3 - d
            it.segments = [(it.added, "todo"), (s2, "in_progress"), (s2 + d, "review"), (day + 0.35, "blocked"), (day + 2.5, "done")]
            it.work = [(s2, s2 + d)]
        elif p and p.startswith("noise_"):
            kind = p[6:]
            if kind == "stale":        # quiet for ~1.7 days, then catches up inside the buffer
                it.due_x = min(9.0, math.floor(s + d + r + 2.4) + 1)
                it.work = [(s, s + 0.4), (s + 2.1, s + d + 1.5)]
                it.segments = [(it.added, "todo"), (s, "in_progress"), (s + d + 1.5, "review"), (s + d + 1.5 + r, "done")]
            elif kind == "overrun":    # logs ~40 % over estimate but the buffer absorbs it
                it.due_x = min(9.0, math.floor(s + d * 1.4 + r + 0.6) + 1)
                build_timeline(it, rng, s, d * 1.4, r, None)
            elif kind == "blocked":    # blocked for half a day only
                it.due_x = min(9.0, math.floor(s + d + r + 1.6) + 1)
                it.segments = [(it.added, "todo"), (s, "in_progress"), (s + 0.4, "blocked"), (s + 0.9, "in_progress"),
                               (s + d + 0.5, "review"), (s + d + 0.5 + r, "done")]
                it.work = [(s, s + 0.4), (s + 0.9, s + d + 0.5)]
            it.pattern = None
            it.labels.append("noise")
        else:
            build_timeline(it, rng, s, d, r, p)
        if p == "blocked":
            it.blocker = "vendor"
        it.due = bday(k, int(math.floor(it.due_x)))

    pts_choices = [1, 2, 3, 5, 8]
    weights = [0.12, 0.3, 0.3, 0.2, 0.08]
    pool: list[Item] = []
    for p in planted:
        pts = {"late_start": rng.choice([5, 8]), "overrun": rng.choice([5, 5, 8]), "silent": 2}.get(p, rng.choice([2, 3, 5]))
        pool.append(new_item(pts, p))
    for p in noise:
        pool.append(new_item(rng.choice([2, 3, 5]), "noise_" + p))
    total = sum(i.points or 0 for i in pool) + sum(i.points or 0 for i in carry_in)
    while total < target_points:
        pts = rng.choices(pts_choices, weights)[0]
        pts = min(pts, max(1, target_points - total)) if total + pts > target_points + 1 else pts
        pts = max(c for c in pts_choices if c <= pts)
        pool.append(new_item(pts, None))
        total += pts
    for it in pool:
        simulate(it)

    def completed() -> int:
        return sum(i.points or 0 for i in pool + carry_in if i.done_x is not None and i.done_x < 9.999)

    if fill_to_velocity:          # slipped items do not count: top up with ordinary work until the target is met
        while completed() < target_points:
            gap = target_points - completed()
            pts = max(c for c in pts_choices if c <= max(1, min(gap, 5)))
            it = new_item(pts, None)
            simulate(it)
            if it.done_x is not None and it.done_x < 9.999:
                pool.append(it)
    return pool


def carry_over(items: list[Item], k: int) -> list[Item]:
    """Jira/GitLab move unfinished work into the next sprint: shift the timeline into sprint k+1 coordinates."""
    out = []
    for it in items:
        if it.done_x is None or it.done_x >= 9.999:
            it.segments = [(x - 10, s) for x, s in it.segments]
            it.work = [(a - 10, b - 10) for a, b in it.work]
            it.added -= 10
            it.due_x -= 10
            it.carried_from, it.sprint = k, k + 1
            out.append(it)
    return out


# ----------------------------------------------------------------------------- scenario
def scenario() -> dict[str, list[Item]]:
    """Plant the delay patterns per team and sprint and simulate every issue's lifecycle."""
    out: dict[str, list[Item]] = {}
    validation_plan = {   # Sprint 7: the 20 delays the delivery manager tracked by hand
        "AAW": ["blocked", "stale", "overrun", "review_stall", "late_start"],
        "BFS": ["stale", "overrun", "late_start", "blocked", "reopened"],
        "BITE": ["overrun", "blocked", "reopened", "review_stall", "silent"],
        "RLW": ["stale", "late_start", "review_stall", "overrun", "blocked"],
    }
    noise_plan = {"AAW": ["stale"], "BFS": ["overrun"], "BITE": ["blocked", "stale"], "RLW": ["overrun"]}
    history_patterns = ["blocked", "stale", "overrun", "late_start", "reopened", "review_stall"]
    for team, cfg in TEAMS.items():
        rng = random.Random(cfg["seed"])
        counter = [0]
        items_all: list[Item] = []
        carry: list[Item] = []
        for k in range(1, N_SPRINTS + 1):
            if k <= 6:
                planted = rng.sample(history_patterns, rng.choice([2, 3, 3, 4]))
                noise = rng.sample(["stale", "overrun", "blocked"], rng.choice([1, 2]))
            elif k == 7:
                planted, noise = validation_plan[team], noise_plan[team]
            else:
                planted, noise = [], []
            if k < N_SPRINTS:
                new = plan_sprint(team, k, rng, carry, counter, planted, noise, cfg["velocity"][k - 1], True)
            else:
                new = plan_sprint(team, k, rng, carry, counter, [], [], cfg["commit8"], False)
            items_all += new
            sprint_items = new + carry
            carry = carry_over(sprint_items, k) if k < N_SPRINTS else []
        out[team] = items_all
    live_sprint8(out)
    return out


def live_sprint8(out: dict[str, list[Item]]) -> None:
    """Shape the running Sprint 8 (30 Nov - 11 Dec) so the Monday 7 Dec run has a real story to tell."""
    rng = random.Random(808)

    def s8(team: str) -> list[Item]:
        return [i for i in out[team] if i.sprint == 8 and i.carried_from is None]

    def pick(team: str, n: int, pts: tuple[int, ...] = (2, 3, 5, 8)) -> list[Item]:
        cand = [i for i in s8(team) if (i.points or 0) in pts and not i.labels]
        cand.sort(key=lambda i: i.num)
        return cand[:n]

    def retitle(it: Item, title: str, points: int | None = None, assignee: str | None = None) -> None:
        it.title = title
        if points is not None:
            it.points = points
            it.estimate_h = round(points * 4.5 * 2) / 2
        if assignee:
            it.assignee = assignee
        it.labels.append("story")

    # --- AutoAuctionsWeekly: healthy, one vendor-blocked integration
    a = pick("AAW", 2, (3, 5))
    retitle(a[0], "PPSR vehicle-history check at checkout", 5, "Josh Pearce")
    a[0].due_x = 6
    build_timeline(a[0], rng, 1.2, 2.6, 0.5, "blocked")
    a[0].blocker = "vendor"
    a[0].segments = [(-0.4, "todo"), (1.2, "in_progress"), (2.1, "blocked")]
    a[0].work = [(1.2, 2.1)]
    retitle(a[1], "Auction countdown websocket reconnect", 3, "Liam Chen")
    a[1].segments = [(-0.4, "todo"), (2.0, "in_progress")]
    a[1].work = [(2.0, 4.99)]
    a[1].estimate_h = 14.0
    a[1].due_x = 6

    # --- BusinessesForSaleWeekly: over-committed, stalled work, a large story not started
    b = pick("BFS", 3, (3, 5, 8))
    retitle(b[0], "Premium listing upgrade checkout", 5, "Ben Carter")
    b[0].segments = [(-0.4, "todo"), (0.6, "in_progress")]
    b[0].work = [(0.6, 1.3)]
    b[0].due_x = 6
    retitle(b[1], "Listing valuation calculator v2", 8, "Chloe Nguyen")
    b[1].segments = [(-0.4, "todo")]
    b[1].work = []
    b[1].due_x = 8
    retitle(b[2], "NDA e-sign flow for buyer enquiries", 3, "Aisha Rahman")
    b[2].segments = [(-0.4, "todo"), (0.4, "in_progress"), (1.9, "review")]
    b[2].work = [(0.4, 1.9)]
    b[2].due_x = 5

    # --- BiteBuys: late scope, overloaded developer, an overrun and a QA reopen
    c = pick("BITE", 4, (2, 3, 5, 8))
    retitle(c[0], "Split payments across sellers", 5, "Noah Williams")
    c[0].estimate_h = 18.0
    c[0].segments = [(-0.4, "todo"), (0.3, "in_progress")]
    c[0].work = [(0.3, 4.99)]
    c[0].due_x = 6
    retitle(c[1], "Delivery slot picker", 3, "Mia Johnson")
    c[1].segments = [(-0.4, "todo"), (0.5, "in_progress"), (2.0, "review"), (2.6, "done"), (3.5, "in_progress")]
    c[1].work = [(0.5, 2.0), (3.5, 4.99)]
    c[1].due_x = 5
    retitle(c[2], "Seller onboarding KYC", 3, "Zara Ahmed")
    c[2].segments = [(-0.4, "todo"), (1.0, "in_progress")]
    c[2].work = [(1.0, 1.6), (3.9, 4.3)]
    c[2].due_x = 7
    retitle(c[3], "Promo codes engine", 5, "Zara Ahmed")
    c[3].segments = [(-0.4, "todo"), (1.5, "in_progress")]
    c[3].work = [(1.5, 2.4), (4.4, 4.7)]
    c[3].due_x = 8
    # late scope: payment-provider migration landed on day 2-3
    counter = max(i.num for i in out["BITE"]) + 1
    for n, (title, pts, who, day, st) in enumerate([
        ("Migrate seller payouts to new payment provider", 8, "Zara Ahmed", 2.2, 2.4),
        ("Payment webhooks: retry & idempotency keys", 3, "Lucas Martin", 2.3, 2.6),
        ("Payout reconciliation report", 3, "Zara Ahmed", 3.1, 3.4),
        ("Provider sandbox certification checklist", 2, "Ravi Patel", 3.2, None),
    ]):
        it = Item("BITE", 8, counter + n, title, "Story", pts, round(pts * 4.5 * 2) / 2, who, added=day,
                  labels=["scope-added"], origin=8)
        it.segments = [(day, "todo")] + ([(st, "in_progress")] if st else [])
        it.work = [(st, 4.99)] if st else []
        it.due_x = 9
        out["BITE"].append(it)

    # --- RugbyLeagueWeekly: on track, one merge request waiting on review
    r = pick("RLW", 1, (2, 3))
    retitle(r[0], "Live match centre: score feed failover", 3, "Ella Wilson")
    r[0].segments = [(-0.4, "todo"), (0.3, "in_progress"), (1.9, "review")]
    r[0].work = [(0.3, 1.9)]
    r[0].due_x = 6

    # pace each team's first week so the Monday forecast tells a clear story (points done by Friday night)
    done_by_friday = {"AAW": 23, "BFS": 18, "BITE": 20, "RLW": 16}
    for team, target in done_by_friday.items():
        items = [i for i in out[team] if i.sprint == 8]
        done = sum(i.points or 0 for i in items if i.done_x is not None and i.done_x < 4.95)
        normal = sorted([i for i in items if not i.labels and i.carried_from is None and (i.done_x or 99) >= 4.95],
                        key=lambda i: i.done_x or 99)
        for it in normal:
            if done >= target:
                break
            first = next((x for x, st in it.segments if st == "in_progress"), None)
            if first is None or it.done_x is None:
                continue
            span = it.done_x - first
            if span > 4.6:
                continue
            shift = (4.7 - span) * rng.uniform(0.3, 1.0) - first
            it.segments = [(x + shift if st != "todo" else x, st) for x, st in it.segments]
            it.work = [(a + shift, b + shift) for a, b in it.work]
            it.due_x = min(9.0, math.floor(it.done_x + 0.6) + 1)
            done += it.points or 0

    for team in out:
        seen: set[str] = set()
        for it in sorted([i for i in out[team] if i.sprint == 8], key=lambda i: "story" not in i.labels):
            if it.title in seen:
                it.title = f"{it.title} (part 2)"
            seen.add(it.title)
        for it in out[team]:
            if it.sprint == 8 and not it.carried_from:
                it.due = bday(8, int(math.floor(it.due_x)))


# ----------------------------------------------------------------------------- serialisers
def visible(items: list[Item]) -> list[Item]:
    """Only what had happened by NOW is in the API (future work is unknown)."""
    vis = []
    for it in items:
        if at(it.sprint, it.added) > NOW:
            continue
        cp = Item(**{**it.__dict__})
        cp.segments = [(x, s) for x, s in it.segments if at(it.sprint, x) <= NOW]
        cp.work = [(a, min(b, _x_of_now(it.sprint))) for a, b in it.work if at(it.sprint, a) <= NOW]
        vis.append(cp)
    return vis


def _x_of_now(k: int) -> float:
    for j in range(0, 40):
        if bday(k, j) >= NOW.date():
            return j - 0.001 if NOW.time() < time(9, 0) else j
    return 40.0


def worklogs(it: Item, rng: random.Random) -> list[dict]:
    rows = []
    for a, b in it.work:
        x = a
        while x < b - 1e-6:
            j = math.floor(x)
            seg_end = min(b, j + 1)
            frac = seg_end - x
            hours = round(DAY_HOURS * frac * rng.uniform(0.85, 1.15) * 4) / 4
            if hours >= 0.25:
                rows.append({"start": at(it.sprint, x), "hours": hours, "author": it.assignee})
            x = seg_end
    return rows


JIRA_STATUS = {"todo": ("To Do", "new"), "in_progress": ("In Progress", "indeterminate"),
               "review": ("In Review", "indeterminate"), "blocked": ("Blocked", "indeterminate"),
               "done": ("Done", "done")}
GITLAB_LABEL = {"in_progress": "workflow::in dev", "review": "workflow::in review", "blocked": "workflow::blocked"}


def account_id(name: str) -> str:
    return "5f" + format(abs(hash_str(name)) % (16 ** 22), "022x")


def hash_str(s: str) -> int:
    h = 0
    for ch in s:
        h = (h * 131 + ord(ch)) % (2 ** 61 - 1)
    return h


def jira_sprint_obj(team: str, k: int) -> dict:
    cfg = TEAMS[team]
    start = datetime.combine(sprint_start(k), time(9, 0), TZ)
    end = datetime.combine(bday(k, 9), time(17, 30), TZ)
    state = "closed" if end < NOW else ("active" if start <= NOW else "future")
    board = cfg.get("board", 0)
    o = {"id": board * 100 + k, "self": f"https://demo-pm.atlassian.net/rest/agile/1.0/sprint/{board * 100 + k}",
         "state": state, "name": f"{team} Sprint {k}", "startDate": iso(start), "endDate": iso(end),
         "originBoardId": board, "goal": SPRINT_GOALS[team][k - 1]}
    if state == "closed":
        o["completeDate"] = iso(end + timedelta(minutes=12))
    return o


SPRINT_GOALS = {
    "AAW": ["Reserve auctions MVP", "Seller photo uploader", "Dealer bulk import", "Watchlist digest",
            "Condition reports", "Finance widget", "Payout statements", "Vehicle-history checks"],
    "BFS": ["Valuation calculator", "Broker dashboard", "NDA e-sign beta", "Industry filters", "Premium listings",
            "Data room", "Newsletter builder", "Premium upgrades"],
    "BITE": ["Seller KYC", "Delivery slots", "Promo codes", "Menu import", "Order tracking", "Refunds",
             "Storefront themes", "Split payments"],
    "RLW": ["Match centre v2", "Ladder automation", "Tipping comp", "Paywall metering", "Fixture export",
            "SEO schema", "Podcast pages", "Finals live coverage"],
}


def jira_issue(it: Item, rng: random.Random) -> dict:
    team = TEAMS[it.team]
    key = f"{it.team}-{it.num}"
    sprints = [jira_sprint_obj(it.team, k) for k in ([it.carried_from] if it.carried_from else []) + [it.sprint]]
    histories = []
    hid = hash_str(key) % 900000
    prev = "todo"
    if it.carried_from:
        histories.append({"id": str(hid), "author": {"displayName": "Jira Automation"},
                          "created": iso(datetime.combine(bday(it.carried_from, 9), time(17, 42), TZ)),
                          "items": [{"field": "Sprint", "fieldtype": "custom", "fieldId": "customfield_10020",
                                     "fromString": f"{it.team} Sprint {it.carried_from}",
                                     "toString": f"{it.team} Sprint {it.carried_from}, {it.team} Sprint {it.sprint}"}]})
    elif it.added > 0:
        histories.append({"id": str(hid + 1), "author": {"displayName": "Tom Whitfield"}, "created": iso(at(it.sprint, it.added)),
                          "items": [{"field": "Sprint", "fieldtype": "custom", "fieldId": "customfield_10020",
                                     "fromString": "", "toString": f"{it.team} Sprint {it.sprint}"}]})
    for n, (x, st) in enumerate(it.segments[1:]):
        histories.append({"id": str(hid + 10 + n), "author": {"displayName": it.assignee, "accountId": account_id(it.assignee)},
                          "created": iso(at(it.sprint, x)),
                          "items": [{"field": "status", "fieldtype": "jira",
                                     "fromString": JIRA_STATUS[prev][0], "toString": JIRA_STATUS[st][0]}]})
        prev = st
    cur = it.segments[-1][1] if it.segments else "todo"
    wl = [{"id": str(hid * 10 + n), "author": {"displayName": w["author"], "accountId": account_id(w["author"])},
           "started": iso(w["start"]).replace("+11:00", "+1100"), "timeSpentSeconds": int(w["hours"] * 3600),
           "issueId": str(hid)} for n, w in enumerate(worklogs(it, rng))]
    created = at(it.origin or it.sprint, -1.6) if it.added <= 0 else at(it.sprint, it.added - 0.05)
    fields = {
        "summary": it.title, "issuetype": {"name": it.kind}, "project": {"key": it.team, "name": team["name"]},
        "status": {"name": JIRA_STATUS[cur][0], "statusCategory": {"key": JIRA_STATUS[cur][1]}},
        "assignee": {"displayName": it.assignee, "accountId": account_id(it.assignee)},
        "created": iso(created), "updated": iso(max([created] + [at(it.sprint, x) for x, _ in it.segments])),
        "resolutiondate": iso(at(it.sprint, it.done_x)) if cur == "done" else None,
        "duedate": it.due_date.isoformat(), "timeoriginalestimate": int(it.estimate_h * 3600),
        "timespent": sum(w["timeSpentSeconds"] for w in wl) or None,
        "customfield_10016": it.points, "customfield_10020": sprints, "labels": [l for l in it.labels if l not in ("noise", "story")],
        "priority": {"name": "High" if (it.points or 0) >= 5 else "Medium"},
        "issuelinks": ([{"type": {"name": "Blocks", "inward": "is blocked by"},
                         "inwardIssue": {"key": "VEND-27" if it.team == "AAW" else "OPS-88",
                                         "fields": {"summary": "Vendor sandbox credentials" if it.team == "AAW" else "Shared payments API change",
                                                    "status": {"name": "Waiting for vendor"}}}}] if it.blocker else []),
        "worklog": {"startAt": 0, "maxResults": 20, "total": len(wl), "worklogs": wl[:20]},
    }
    return {"id": str(hid), "key": key, "self": f"https://demo-pm.atlassian.net/rest/api/3/issue/{hid}",
            "fields": fields, "changelog": {"startAt": 0, "maxResults": 100, "total": len(histories), "histories": histories}}


def gitlab_payloads(team: str, items: list[Item], rng: random.Random) -> tuple[list[dict], list[dict]]:
    cfg = TEAMS[team]
    pid = cfg["project_id"]
    interactions: list[dict] = []
    milestones = []
    for k in range(1, N_SPRINTS + 1):
        o = jira_sprint_obj(team, k)
        milestones.append({"id": pid * 1000 + k, "iid": k, "project_id": pid, "title": f"Sprint {k}",
                           "description": o["goal"], "state": "closed" if o["state"] == "closed" else "active",
                           "start_date": sprint_start(k).isoformat(), "due_date": bday(k, 9).isoformat(),
                           "created_at": iso(datetime.combine(sprint_start(k) - timedelta(days=3), time(10, 0), TZ)),
                           "web_url": f"https://gitlab.demo.internal/{cfg['path']}/-/milestones/{k}"})
    interactions.append({"request": {"method": "GET", "path": f"/api/v4/projects/{pid}/milestones", "params": {}},
                         "response": {"status": 200, "headers": {"X-Next-Page": ""}, "body": milestones}})
    issues, timesheet = [], []
    for it in items:
        ms = milestones[it.sprint - 1]
        cur = it.segments[-1][1] if it.segments else "todo"
        wl = worklogs(it, rng)
        spent = int(sum(w["hours"] for w in wl) * 3600)
        created = at(it.origin or it.sprint, -1.6) if it.added <= 0 else at(it.sprint, it.added - 0.05)
        labels = [GITLAB_LABEL[cur]] if cur in GITLAB_LABEL else []
        labels += [l for l in it.labels if l not in ("noise", "story")]
        labels.append("type::" + it.kind.lower())
        weight = it.points
        if it.sprint == 2 and it.num % 9 == 0:
            weight = None                    # a few unweighted issues -> data-quality check
        iss = {"id": pid * 10000 + it.num, "iid": it.num, "project_id": pid, "title": it.title,
               "state": "closed" if cur == "done" else "opened", "created_at": iso(created),
               "updated_at": iso(max([created] + [at(it.sprint, x) for x, _ in it.segments])),
               "closed_at": iso(at(it.sprint, it.done_x)) if cur == "done" else None,
               "labels": labels, "milestone": {"id": ms["id"], "iid": ms["iid"], "title": ms["title"],
                                               "start_date": ms["start_date"], "due_date": ms["due_date"]},
               "assignees": [{"username": it.assignee.lower().replace(" ", "."), "name": it.assignee}],
               "weight": weight, "due_date": it.due_date.isoformat(),
               "time_stats": {"time_estimate": int(it.estimate_h * 3600), "total_time_spent": spent,
                              "human_time_estimate": f"{it.estimate_h:g}h", "human_total_time_spent": f"{spent / 3600:g}h"},
               "references": {"full": f"{cfg['path']}#{it.num}"},
               "web_url": f"https://gitlab.demo.internal/{cfg['path']}/-/issues/{it.num}"}
        issues.append(iss)
        # label events (workflow), state events (close / reopen), milestone events (scope changes)
        lev, sev, mev = [], [], []
        prev_label = None
        eid = hash_str(f"{team}{it.num}") % 10 ** 7
        for n, (x, st) in enumerate(it.segments[1:]):
            ts = iso(at(it.sprint, x))
            user = {"username": it.assignee.lower().replace(" ", "."), "name": it.assignee}
            if prev_label:
                lev.append({"id": eid + 2 * n, "created_at": ts, "user": user, "resource_type": "Issue",
                            "resource_id": iss["id"], "label": {"name": prev_label}, "action": "remove"})
                prev_label = None
            if st in GITLAB_LABEL:
                lev.append({"id": eid + 2 * n + 1, "created_at": ts, "user": user, "resource_type": "Issue",
                            "resource_id": iss["id"], "label": {"name": GITLAB_LABEL[st]}, "action": "add"})
                prev_label = GITLAB_LABEL[st]
            if st == "done":
                sev.append({"id": eid + 500 + n, "created_at": ts, "user": user, "resource_type": "Issue",
                            "resource_id": iss["id"], "state": "closed"})
            elif any(s == "done" for _, s in it.segments[1:n + 1]):
                sev.append({"id": eid + 500 + n, "created_at": ts, "user": user, "resource_type": "Issue",
                            "resource_id": iss["id"], "state": "reopened"})
        if it.carried_from:
            prev_ms = milestones[it.carried_from - 1]
            moved = iso(datetime.combine(bday(it.carried_from, 9), time(17, 45), TZ))
            mev += [{"id": eid + 898, "created_at": iso(created), "resource_type": "Issue", "resource_id": iss["id"],
                     "action": "add", "milestone": {"id": prev_ms["id"], "title": prev_ms["title"]}},
                    {"id": eid + 899, "created_at": moved, "resource_type": "Issue", "resource_id": iss["id"],
                     "action": "remove", "milestone": {"id": prev_ms["id"], "title": prev_ms["title"]}},
                    {"id": eid + 900, "created_at": moved, "resource_type": "Issue", "resource_id": iss["id"],
                     "action": "add", "milestone": {"id": ms["id"], "title": ms["title"]}}]
        elif it.added > 0:
            mev.append({"id": eid + 901, "created_at": iso(at(it.sprint, it.added)), "resource_type": "Issue",
                        "resource_id": iss["id"], "action": "add", "milestone": {"id": ms["id"], "title": ms["title"]}})
        base = f"/api/v4/projects/{pid}/issues/{it.num}"
        for suffix, body in (("resource_label_events", lev), ("resource_state_events", sev), ("resource_milestone_events", mev)):
            interactions.append({"request": {"method": "GET", "path": f"{base}/{suffix}", "params": {}},
                                 "response": {"status": 200, "headers": {"X-Next-Page": ""}, "body": body}})
        for w in wl:
            timesheet.append({"date": w["start"].date().isoformat(), "person": w["author"], "project": cfg["path"],
                              "issue": f"#{it.num}", "hours": f"{w['hours']:.2f}", "note": it.title[:40]})
    # issues are paged 100 per page per milestone query
    page = 1
    for i in range(0, len(issues), 100):
        chunk = issues[i:i + 100]
        nxt = str(page + 1) if i + 100 < len(issues) else ""
        interactions.append({"request": {"method": "GET", "path": f"/api/v4/projects/{pid}/issues",
                                         "params": {"page": str(page)}},
                             "response": {"status": 200, "headers": {"X-Next-Page": nxt}, "body": chunk}})
        page += 1
    # merge requests: one per issue that reached review
    mrs = []
    for n, it in enumerate([i for i in items if any(s == "review" for _, s in i.segments)]):
        rv = next(x for x, s in it.segments if s == "review")
        done = it.done_x
        mrs.append({"iid": 40 + n + 1, "project_id": pid, "title": f"{it.title} (#{it.num})",
                    "description": f"Closes #{it.num}", "state": "merged" if done is not None else "opened",
                    "created_at": iso(at(it.sprint, rv)), "merged_at": iso(at(it.sprint, done)) if done is not None else None,
                    "author": {"name": it.assignee}, "reviewers": [], "user_notes_count": rng.randint(0, 6),
                    "web_url": f"https://gitlab.demo.internal/{cfg['path']}/-/merge_requests/{40 + n + 1}"})
    interactions.append({"request": {"method": "GET", "path": f"/api/v4/projects/{pid}/merge_requests", "params": {}},
                         "response": {"status": 200, "headers": {"X-Next-Page": ""}, "body": mrs}})
    return interactions, timesheet


def write_all(out_dir: Path, validation_dir: Path) -> dict:
    sim = scenario()
    out_dir.mkdir(parents=True, exist_ok=True)
    validation_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(2026)
    stats = {}
    # --- Jira cassette (both Jira boards live on the same Jira Cloud site)
    jira = []
    for team in ("AAW", "BFS"):
        cfg = TEAMS[team]
        vis = visible(sim[team])
        sprints = [jira_sprint_obj(team, k) for k in range(1, N_SPRINTS + 1)]
        jira.append({"request": {"method": "GET", "path": f"/rest/agile/1.0/board/{cfg['board']}/sprint", "params": {"startAt": "0"}},
                     "response": {"status": 200, "body": {"maxResults": 50, "startAt": 0, "isLast": True, "values": sprints}}})
        issues = [jira_issue(it, rng) for it in vis]
        jql = f"project = {team} AND sprint in ({', '.join(str(s['id']) for s in sprints)}) ORDER BY key"
        for p in range(0, len(issues), 50):
            token = None if p == 0 else f"tok-{team}-{p // 50}"
            nxt = f"tok-{team}-{p // 50 + 1}" if p + 50 < len(issues) else None
            params = {"jql": jql}
            if token:
                params["nextPageToken"] = token
            body = {"issues": issues[p:p + 50], "isLast": nxt is None}
            if nxt:
                body["nextPageToken"] = nxt
            jira.append({"request": {"method": "POST", "path": "/rest/api/3/search/jql", "params": params}, "response": {"status": 200, "body": body}})
        stats[team] = len(issues)
    (out_dir / "jira_cloud.cassette.json").write_text(json.dumps(
        {"recorded_with": "insight_engine.demo.generate (synthetic)", "base_url": "https://demo-pm.atlassian.net",
         "recorded_at": iso(NOW), "interactions": jira}, ensure_ascii=False, indent=1))
    # --- GitLab cassettes + timesheet CSV
    sheet: list[dict] = []
    for team in ("BITE", "RLW"):
        vis = visible(sim[team])
        inter, ts = gitlab_payloads(team, vis, rng)
        sheet += ts
        (out_dir / f"gitlab_{TEAMS[team]['path'].split('/')[0]}.cassette.json").write_text(json.dumps(
            {"recorded_with": "insight_engine.demo.generate (synthetic)", "base_url": "https://gitlab.demo.internal",
             "recorded_at": iso(NOW), "interactions": inter}, ensure_ascii=False, indent=1))
        stats[team] = len(vis)
    sheet.sort(key=lambda r: (r["date"], r["person"]))
    sheet.insert(17, {"date": "2026-09-02", "person": "Ravi Patel", "project": "bitebuys/marketplace", "issue": "",
                      "hours": "1.50", "note": "Team offsite prep"})          # unmatched row -> data-quality check
    with (out_dir / "timesheets_export.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["date", "person", "project", "issue", "hours", "note"])
        w.writeheader()
        w.writerows(sheet)
    # --- the delivery manager's own delay log for Sprint 7 (validation input)
    def bidx(d: date) -> int:
        return int(np.busday_count(SPRINT1_START, d))

    rows = []
    n = 0
    for team in TEAMS:
        for it in sim[team]:
            if it.origin == 7 and it.late():
                n += 1
                key = f"{team}-{it.num}" if TEAMS[team]["source"] == "jira" else f"{TEAMS[team]['path']}#{it.num}"
                done = it.done_x
                done_d = bday(it.sprint, int(math.floor(done))) if done is not None else None
                if done_d is not None and datetime.combine(done_d, time(0, 0), TZ) <= NOW:
                    delivered, late_days = done_d.isoformat(), bidx(done_d) - bidx(it.due_date)
                else:
                    delivered, late_days = "", ""
                rows.append({"ref": f"DL-{n:02d}", "team": TEAMS[team]["name"], "issue": key, "summary": it.title,
                             "due_date": it.due_date.isoformat(), "delivered": delivered, "business_days_late": late_days,
                             "category": PATTERN_CATEGORY.get(it.pattern or "", "Other"), "logged_by": "Delivery manager"})
    with (validation_dir / "manual_delays.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    stats["manual_delays"] = len(rows)
    return stats


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default="data/demo")
    ap.add_argument("--validation", default="validation")
    a = ap.parse_args()
    print(json.dumps(write_all(Path(a.out), Path(a.validation)), indent=1))


if __name__ == "__main__":
    main()
