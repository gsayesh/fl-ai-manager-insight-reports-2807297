"""Dependency-free SVG charts (crisp in browsers, e-mail clients and the PDF)."""
from __future__ import annotations

from datetime import date, timedelta
from html import escape

import pandas as pd

COL = {"ink": "#141A26", "ink2": "#4A5263", "ink3": "#8A90A0", "rule": "#E6E3DB", "grid": "#EEEBE4",
       "at_risk": "#C2412D", "watch": "#B7791F", "on_track": "#2E7D5B", "accent": "#2B4ACB", "paper": "#FBFAF7"}


def _nice_axis(v: float, ticks: int = 5) -> tuple[float, float]:
    """(max, step) with round steps, e.g. 47 -> (50, 10), 62 -> (70, 10), 80 -> (80, 20)."""
    for step in (1, 2, 5, 10, 20, 25, 50, 100, 200):
        top = step * -(-v // step)
        if top / step <= ticks:
            return (top if top > v * 1.02 else top + step), step
    return v * 1.1, v / 4


def _nice_max(v: float) -> float:
    return _nice_axis(v)[0]


def _bdays(start: date, n: int) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def burndown_svg(t: dict, w: int = 600, h: int = 250, compact: bool = False) -> str:
    """Actual remaining (solid), ideal (dashed), scope steps, Monte Carlo P10-P90 cone + P50 path from today."""
    status_col = COL[t.get("status", "watch")]
    bd = t["burndown"]
    total = t["days_total"]
    fc = t["forecast"]
    cone = fc.get("cone") or {}
    p50, p10, p90 = cone.get("p50", []), cone.get("p10", []), cone.get("p90", [])
    today = t["day"]
    horizon = max(total, today + len(p50) - 1)
    horizon = min(horizon, total + 5)
    ml, mr, mt, mb = (34, 14, 14, 28) if not compact else (2, 2, 4, 4)
    pw, ph = w - ml - mr, h - mt - mb
    ymax, ystep = _nice_axis(max([r["scope"] for r in bd] + [t["committed"], 1]))
    X = lambda d: ml + pw * d / horizon
    Y = lambda v: mt + ph * (1 - v / ymax)
    s = [f'<svg class="chart" viewBox="0 0 {w} {h}" width="{w}" height="{h}" xmlns="http://www.w3.org/2000/svg" role="img" '
         f'aria-label="Burndown for {escape(t["sprint"])}">']
    if not compact:
        v = 0.0
        while v <= ymax + 1e-6:
            s.append(f'<line x1="{ml}" x2="{w - mr}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" stroke="{COL["grid"]}" stroke-width="1"/>')
            s.append(f'<text x="{ml - 8}" y="{Y(v) + 4:.1f}" text-anchor="end" class="ax">{v:.0f}</text>')
            v += ystep
        start = pd.Timestamp(t["start"]).date()
        days = _bdays(start, horizon + 1)          # mark 0 = sprint start, mark i = end of business day i-1
        for d in range(0, horizon + 1):
            day = days[max(d - 1, 0)]
            lbl = "start" if d == 0 else (f"{day.day} {day:%b}" if d in (total, horizon) else f"{day.day}")
            s.append(f'<text x="{X(d):.1f}" y="{h - 8}" text-anchor="middle" class="ax{" ax-strong" if d in (0, total) else ""}">{lbl}</text>')
        # beyond-sprint shading
        if horizon > total:
            s.append(f'<rect x="{X(total):.1f}" y="{mt}" width="{X(horizon) - X(total):.1f}" height="{ph}" fill="#F6F1EA"/>')
            s.append(f'<text x="{X(total) + 6:.1f}" y="{mt + 12}" class="ax ax-tag">after sprint end</text>')
        s.append(f'<line x1="{X(total):.1f}" x2="{X(total):.1f}" y1="{mt}" y2="{mt + ph}" stroke="{COL["ink2"]}" stroke-width="1" stroke-dasharray="2 3"/>')
    # ideal
    s.append(f'<line x1="{X(0):.1f}" y1="{Y(t["committed"]):.1f}" x2="{X(total):.1f}" y2="{Y(0):.1f}" stroke="{COL["ink3"]}" '
             f'stroke-width="{1.2 if not compact else 1}" stroke-dasharray="5 4"/>')
    # scope steps (only if scope changed)
    if any(r["scope"] != bd[0]["scope"] for r in bd) and not compact:
        pts = []
        for i, r in enumerate(bd):
            if i:
                pts.append(f"{X(r['day']):.1f},{Y(bd[i - 1]['scope']):.1f}")
            pts.append(f"{X(r['day']):.1f},{Y(r['scope']):.1f}")
        s.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{COL["ink3"]}" stroke-width="1" />')
        last = bd[-1]
        s.append(f'<text x="{X(last["day"]) + 6:.1f}" y="{Y(last["scope"]) - 6:.1f}" class="ax ax-tag">scope {last["scope"]:.0f} pts</text>')
    # cone
    if p50 and today < horizon + 1:
        n = min(len(p50), horizon - today + 1)
        up = [f"{X(today + i):.1f},{Y(p90[i]):.1f}" for i in range(n)]
        lo = [f"{X(today + i):.1f},{Y(p10[i]):.1f}" for i in range(n)][::-1]
        s.append(f'<polygon points="{" ".join(up + lo)}" fill="{status_col}" fill-opacity="0.13" stroke="none"/>')
        s.append(f'<polyline points="{" ".join(up)}" fill="none" stroke="{status_col}" stroke-opacity="0.35" stroke-width="1"/>')
        m = next((i for i in range(n) if p50[i] <= 0), n - 1) + 1
        s.append(f'<polyline points="{" ".join(f"{X(today + i):.1f},{Y(p50[i]):.1f}" for i in range(m))}" fill="none" '
                 f'stroke="{status_col}" stroke-width="{2 if not compact else 1.6}" stroke-dasharray="6 4" stroke-linecap="round"/>')
    # actual
    pts = " ".join(f"{X(r['day']):.1f},{Y(r['remaining']):.1f}" for r in bd)
    s.append(f'<polyline points="{pts}" fill="none" stroke="{COL["ink"]}" stroke-width="{2.4 if not compact else 1.8}" stroke-linejoin="round" stroke-linecap="round"/>')
    if not compact:
        for r in bd:
            s.append(f'<circle cx="{X(r["day"]):.1f}" cy="{Y(r["remaining"]):.1f}" r="2.6" fill="{COL["ink"]}"/>')
        last = bd[-1]
        s.append(f'<circle cx="{X(last["day"]):.1f}" cy="{Y(last["remaining"]):.1f}" r="5" fill="#fff" stroke="{COL["ink"]}" stroke-width="2"/>')
        s.append(f'<line x1="{X(today):.1f}" x2="{X(today):.1f}" y1="{mt}" y2="{mt + ph}" stroke="{COL["ink"]}" stroke-width="1" stroke-opacity="0.18"/>')
        s.append(f'<text x="{X(today) - 6:.1f}" y="{mt + 12}" text-anchor="end" class="ax ax-strong">now</text>')
        s.append(f'<text x="{X(total) - 6:.1f}" y="{mt + 12}" text-anchor="end" class="ax">sprint end</text>' if total - today >= 2 else "")
        # P50 finish marker
        f50 = fc.get("finish_p50")
        if f50:
            fx = min(today + f50, horizon)
            s.append(f'<circle cx="{X(fx):.1f}" cy="{Y(0):.1f}" r="4.5" fill="{status_col}"/>')
            lab = f"P50 finish {pd.Timestamp(fc['finish_p50_date']):%a} {pd.Timestamp(fc['finish_p50_date']).day} {pd.Timestamp(fc['finish_p50_date']):%b}"
            anchor = "end" if X(fx) > w - 170 else "start"
            dx = -10 if anchor == "end" else 10
            s.append(f'<rect x="{X(fx) + (dx - 118 if anchor == "end" else dx - 4):.1f}" y="{Y(0) - 27:.1f}" width="122" height="18" rx="4" fill="#fff" fill-opacity="0.92"/>')
            s.append(f'<text x="{X(fx) + dx:.1f}" y="{Y(0) - 14:.1f}" text-anchor="{anchor}" class="ax ax-call" fill="{status_col}">{lab}</text>')
    s.append("</svg>")
    return "".join(s)


def velocity_svg(t: dict, w: int = 380, h: int = 200) -> str:
    rows = t["velocity"]["table"]
    v = t["velocity"]
    ml, mr, mt, mb = 30, 8, 16, 26
    pw, ph = w - ml - mr, h - mt - mb
    ymax, ystep = _nice_axis(max([max(r["committed"] + r["added"], r["completed"]) for r in rows] + [1]), 4)
    n = len(rows)
    bw = pw / n * 0.56
    X = lambda i: ml + pw * (i + 0.5) / n
    Y = lambda val: mt + ph * (1 - val / ymax)
    s = [f'<svg class="chart" viewBox="0 0 {w} {h}" width="{w}" height="{h}" xmlns="http://www.w3.org/2000/svg">']
    val = 0.0
    while val <= ymax + 1e-6:
        s.append(f'<line x1="{ml}" x2="{w - mr}" y1="{Y(val):.1f}" y2="{Y(val):.1f}" stroke="{COL["grid"]}"/>')
        s.append(f'<text x="{ml - 6}" y="{Y(val) + 4:.1f}" text-anchor="end" class="ax">{val:.0f}</text>')
        val += ystep
    for i, r in enumerate(rows):
        x = X(i) - bw / 2
        cur = not r["closed"]
        commit = r["committed"] + r["added"]
        s.append(f'<rect x="{x:.1f}" y="{Y(commit):.1f}" width="{bw:.1f}" height="{Y(0) - Y(commit):.1f}" fill="none" '
                 f'stroke="{COL["ink3"]}" stroke-width="1" stroke-dasharray="{"3 2" if cur else "0"}" rx="2"/>')
        fill = COL["ink"] if not cur else COL[t.get("status", "watch")]
        s.append(f'<rect x="{x + 3:.1f}" y="{Y(r["completed"]):.1f}" width="{bw - 6:.1f}" height="{Y(0) - Y(r["completed"]):.1f}" '
                 f'fill="{fill}" fill-opacity="{0.86 if not cur else 0.9}" rx="1.5"/>')
        s.append(f'<text x="{X(i):.1f}" y="{h - 8}" text-anchor="middle" class="ax{" ax-strong" if cur else ""}">S{r["name"].split()[-1]}</text>')
    roll = v.get("rolling3") or []
    pts = [(X(i), Y(val)) for i, val in enumerate(roll) if val is not None]
    if len(pts) > 1:
        s.append(f'<polyline points="{" ".join(f"{a:.1f},{b:.1f}" for a, b in pts)}" fill="none" stroke="{COL["accent"]}" stroke-width="1.8"/>')
        for a, b in pts:
            s.append(f'<circle cx="{a:.1f}" cy="{b:.1f}" r="2.4" fill="#fff" stroke="{COL["accent"]}" stroke-width="1.5"/>')
    s.append("</svg>")
    return "".join(s)


def spark_svg(values: list[float], status: str, w: int = 96, h: int = 30) -> str:
    if not values:
        return ""
    lo, hi = min(values) * 0.85, max(values) * 1.05
    X = lambda i: 2 + (w - 4) * i / max(len(values) - 1, 1)
    Y = lambda v: 2 + (h - 4) * (1 - (v - lo) / max(hi - lo, 1e-6))
    pts = " ".join(f"{X(i):.1f},{Y(v):.1f}" for i, v in enumerate(values))
    return (f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" xmlns="http://www.w3.org/2000/svg">'
            f'<polyline points="{pts}" fill="none" stroke="{COL["ink2"]}" stroke-width="1.5" stroke-linejoin="round"/>'
            f'<circle cx="{X(len(values) - 1):.1f}" cy="{Y(values[-1]):.1f}" r="2.6" fill="{COL[status]}"/></svg>')


def prob_ring(p: float | None, status: str, size: int = 64, stroke: int = 7) -> str:
    import math
    r = (size - stroke) / 2
    c = 2 * math.pi * r
    frac = 0 if p is None else max(0.0, min(1.0, p))
    return (f'<svg viewBox="0 0 {size} {size}" width="{size}" height="{size}" xmlns="http://www.w3.org/2000/svg">'
            f'<circle cx="{size / 2}" cy="{size / 2}" r="{r}" fill="none" stroke="{COL["grid"]}" stroke-width="{stroke}"/>'
            f'<circle cx="{size / 2}" cy="{size / 2}" r="{r}" fill="none" stroke="{COL[status]}" stroke-width="{stroke}" '
            f'stroke-dasharray="{c * frac:.1f} {c:.1f}" stroke-linecap="round" transform="rotate(-90 {size / 2} {size / 2})"/></svg>')


def contrib_bars(factors: list[dict], w: int = 300) -> str:
    if not factors:
        return ""
    mx = max(abs(f["contribution"]) for f in factors) or 1
    rows = []
    for f in factors:
        bw = (w - 150) * abs(f["contribution"]) / mx
        col = COL["at_risk"] if f["contribution"] > 0 else COL["on_track"]
        rows.append(f'<div class="cb"><span class="cb-l">{escape(f["label"])}</span>'
                    f'<span class="cb-b" style="width:{bw:.0f}px;background:{col}"></span>'
                    f'<span class="cb-v">{f["contribution"]:+.2f}</span></div>')
    return "".join(rows)
