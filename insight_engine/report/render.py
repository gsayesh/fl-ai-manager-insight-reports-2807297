"""HTML dashboard + print layout (Jinja2) and the A4 PDF (headless Chrome)."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pandas as pd
from jinja2 import Environment, FileSystemLoader, select_autoescape

from insight_engine.report import charts

TEMPLATES = Path(__file__).parent / "templates"


def compact_json(o, ind: int = 0, width: int = 80, lead: int = 0) -> str:
    """Pretty JSON that keeps small objects/arrays on one line (used for audit excerpts in the dashboard)."""
    one = json.dumps(o, ensure_ascii=False, default=str)
    if lead + len(one) + 1 <= width or not isinstance(o, (dict, list)):
        return one
    pad = " " * (ind + 2)
    if isinstance(o, dict):
        rows = [f"{pad}{json.dumps(k)}: {compact_json(v, ind + 2, width, ind + 4 + len(json.dumps(k)))}" for k, v in o.items()]
        return "{\n" + ",\n".join(rows) + "\n" + " " * ind + "}"
    rows = [pad + compact_json(v, ind + 2, width, ind + 2) for v in o]
    return "[\n" + ",\n".join(rows) + "\n" + " " * ind + "]"


def _env() -> Environment:
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "j2"]),
                      trim_blocks=True, lstrip_blocks=True)
    env.filters["pct"] = lambda p: f"{p:.0%}" if isinstance(p, (int, float)) else "–"
    env.filters["day"] = lambda d: "–" if not d else f"{pd.Timestamp(d):%a} {pd.Timestamp(d).day} {pd.Timestamp(d):%b}"
    env.filters["longdate"] = lambda d: f"{pd.Timestamp(d):%A} {pd.Timestamp(d).day} {pd.Timestamp(d):%B %Y}"
    env.filters["hm"] = lambda d: f"{pd.Timestamp(d):%H:%M}"
    env.filters["num"] = lambda v: f"{v:,.0f}" if isinstance(v, (int, float)) else v
    env.filters["short"] = lambda s, n=12: (s or "")[:n]
    env.filters["tojson_pretty"] = lambda o: json.dumps(o, indent=2, ensure_ascii=False, default=str)
    env.filters["tojson_compact"] = compact_json
    env.globals.update(burndown=charts.burndown_svg, velocity=charts.velocity_svg, spark=charts.spark_svg,
                       ring=charts.prob_ring, contrib=charts.contrib_bars)
    return env


def week_no(ts) -> int:
    return int(pd.Timestamp(ts).isocalendar().week)


def context(report: dict, audit_preview: dict | None = None, chain: list | None = None) -> dict:
    teams = report["teams"]
    order = {"at_risk": 0, "watch": 1, "on_track": 2}
    focus = sorted(teams, key=lambda t: (order[t["status"]], t["forecast"].get("p_on_time") or 0))[0]
    short = {t["team"]: t["sprint"].split(" Sprint")[0] for t in teams}
    src_of = {}
    for s in report["sources"]:
        src_of[s["source"]] = s
    issue_findings = [f for f in report["findings"] if f["level"] == "issue"]
    return {"r": report, "teams": teams, "focus": focus, "short": short, "issue_findings": issue_findings,
            "week": week_no(report["as_of"]), "audit": audit_preview or {},
            "today": report["as_of"][:10], "kinds": sorted({f["kind"] for f in report["findings"]}), "chain": chain or [],
            "issue_reason": _reason_excerpt(audit_preview)}


def _reason_excerpt(audit_preview: dict | None) -> dict | None:
    r = next((r for r in (audit_preview or {}).get("reasoning", []) if r.get("key")), None)
    if r is None:
        return None
    keep = ("finding_id", "kind", "key", "severity", "confidence", "rules", "evidence", "model_probability")
    out = {k: r.get(k) for k in keep}
    out["feature_contributions"] = [{"label": c["label"], "value": c["value"], "contribution": c["contribution"]}
                                    for c in (r.get("feature_contributions") or [])]
    out["action_id"] = r.get("action_id")
    return out


def render_dashboard(report: dict, out: Path, audit_preview: dict | None = None, chain: list | None = None,
                     has_pdf: bool = True) -> Path:
    html = _env().get_template("dashboard.html.j2").render(**context(report, audit_preview, chain), has_pdf=has_pdf)
    out = Path(out)
    out.write_text(html)
    return out


def render_print_html(report: dict, out: Path) -> Path:
    html = _env().get_template("report.html.j2").render(**context(report))
    out = Path(out)
    out.write_text(html)
    return out


def chrome_binary() -> str | None:
    """CHROME_PATH wins; then Playwright's bundled Chromium; then whatever Chromium/Chrome is on PATH."""
    import glob
    import os
    env = os.environ.get("CHROME_PATH")
    if env and Path(env).exists():
        return env
    for pat in ("~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome",
                "~/Library/Caches/ms-playwright/chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium"):
        hits = sorted(glob.glob(os.path.expanduser(pat)))
        if hits:
            return hits[-1]
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome"):
        p = shutil.which(name)
        if p:
            return p
    return None


def render_pdf(report: dict, out: Path) -> Path:
    """Two-page A4 via headless Chrome (--print-to-pdf). Docker image ships Chromium."""
    out = Path(out)
    html_path = render_print_html(report, out.with_suffix(".print.html"))
    chrome = chrome_binary()
    if not chrome:
        raise RuntimeError("headless Chrome/Chromium not found (install chromium or set PATH)")
    with tempfile.TemporaryDirectory() as prof:
        cmd = [chrome, "--headless=new", "--no-sandbox", "--no-first-run", "--disable-extensions", "--no-pdf-header-footer", f"--user-data-dir={prof}",
               "--run-all-compositor-stages-before-draw", "--virtual-time-budget=8000",
               f"--print-to-pdf={out}", html_path.resolve().as_uri()]
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
    if not out.exists() or out.stat().st_size == 0:
        raise RuntimeError("Chrome produced no PDF")
    return out
