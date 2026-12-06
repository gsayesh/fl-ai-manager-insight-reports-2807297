"""Build the presentation images from the REAL outputs of the demo run (no hand-typed numbers).

    CHROME_PATH=... python tools/make_boards.py
writes entries/assets/dashboard.png, pages/report-p1.png, pages/report-p2.png, pages/audit-trail.png,
entries/entry-1.html (hero), entries/entry-1-detail.html (how it works), index.html (GitHub Pages demo).
"""
from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd
from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from insight_engine.report.render import chrome_binary  # noqa: E402

RUN = ROOT / "out" / "reports" / "2026-12-07-weekly"
ENV = Environment(loader=FileSystemLoader(ROOT / "tools" / "templates"))
ENV.filters["d"] = lambda s: f"{pd.Timestamp(s).day} {pd.Timestamp(s):%b}"


def shoot(url: str, out: Path, w: int, h: int, scale: float = 2) -> None:
    with tempfile.TemporaryDirectory() as prof:
        subprocess.run([chrome_binary(), "--headless=new", "--no-sandbox", "--hide-scrollbars", "--no-first-run", "--disable-extensions",
                        "--allow-file-access-from-files", "--run-all-compositor-stages-before-draw", "--virtual-time-budget=6000",
                        f"--user-data-dir={prof}", f"--window-size={w},{h}", f"--force-device-scale-factor={scale}",
                        f"--screenshot={out}", url], check=True, capture_output=True, timeout=120)


# ------------------------------------------------------------------ architecture diagram (SVG)
def arch_svg() -> str:
    W, H = 1424, 436
    s = [f'<svg viewBox="0 0 {W} {H}" width="{W}" height="{H}" xmlns="http://www.w3.org/2000/svg">',
         '<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
         '<path d="M0 0 10 5 0 10z" fill="#8A90A0"/></marker></defs>']

    def box(x, y, w, h, title, lines=(), kind="n"):
        stroke = {"n": "#D9D5CB", "ml": "#2B4ACB", "dash": "#B9BDC8", "src": "#D9D5CB", "out": "#D9D5CB"}[kind]
        fill = {"n": "#FFFFFF", "ml": "#F3F5FD", "dash": "#FBFAF7", "src": "#FFFFFF", "out": "#FFFFFF"}[kind]
        dash = ' stroke-dasharray="5 4"' if kind == "dash" else ""
        s.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{fill}" stroke="{stroke}" stroke-width="{1.4 if kind == "ml" else 1}"{dash}/>')
        s.append(f'<text x="{x + 12}" y="{y + 21}" font-size="13" font-weight="600" fill="#141A26">{html.escape(title)}</text>')
        for i, ln in enumerate(lines):
            s.append(f'<text x="{x + 12}" y="{y + 39 + i * 15}" font-size="11.2" fill="#4A5263">{html.escape(ln)}</text>')

    def arrow(d, dashed=False):
        s.append(f'<path d="{d}" fill="none" stroke="#8A90A0" stroke-width="1.4"{" stroke-dasharray=\"4 3\"" if dashed else ""} marker-end="url(#ah)"/>')

    # scheduler band
    s.append('<rect x="240" y="0" width="1184" height="40" rx="8" fill="#E9EDFB"/>')
    s.append('<text x="256" y="25" font-size="12.5" font-weight="600" fill="#2B4ACB">APScheduler</text>')
    s.append('<text x="344" y="25" font-size="12.5" fill="#2B4ACB">daily digest Mon–Fri 07:00 · weekly report Mon 07:00 · Australia/Sydney · cron set in YAML</text>')
    s.append('<text x="1408" y="25" font-size="12" text-anchor="end" fill="#2B4ACB">or POST /runs on demand</text>')
    arrow("M338 40 L338 78")
    heads = [(0, "SOURCES"), (240, "INGEST"), (476, "SHARED SCHEMA"), (692, "ANALYSIS"), (994, "REASONING"), (1234, "OUTPUTS")]
    for x, t in heads:
        s.append(f'<text x="{x}" y="66" font-size="10.5" font-weight="600" letter-spacing="1.4" fill="#868C9B">{t}</text>')
    srcs = [("Jira Cloud", ["Agile sprints · search/jql", "changelog · worklogs"]), ("GitLab v4", ["milestones · issues · MRs", "label / state events"]),
            ("Timesheet CSV", ["Clockify · Harvest · Tempo", "column names in YAML"]), ("+ next source", ["@register(\"linear\")", "one class + one YAML line"])]
    for i, (t, l) in enumerate(srcs):
        y = 80 + i * 72
        box(0, y, 200, 60, t, l, "dash" if i == 3 else "src")
        arrow(f"M200 {y + 30} L238 {y + 30}", dashed=(i == 3))
    box(240, 80, 196, 276, "Connector registry", ["JiraConnector", "GitLabConnector", "CSVTimesheetConnector", "",
                                                   "HTTP: auth · paging · retry", "back-off on 429 / 5xx", "fixture replay for tests", "",
                                                   "raw payload → SHA-256", "→ archived for audit"])
    arrow("M436 218 L474 218")
    box(476, 80, 176, 44, "Pandas frames")
    for i, t in enumerate(["sprints", "issues", "membership", "events", "worklogs"]):
        y = 132 + i * 38
        s.append(f'<rect x="476" y="{y}" width="176" height="30" rx="6" fill="#F4F2ED" stroke="#E4E0D7"/>')
        s.append(f'<text x="488" y="{y + 19}" font-size="11.5" font-family="JetBrains Mono, monospace" fill="#141A26">{t}</text>')
    s.append('<rect x="476" y="322" width="176" height="34" rx="6" fill="#E3F1EA"/>')
    s.append('<text x="488" y="343" font-size="11.5" font-weight="600" fill="#2E7D5B">✓ data-quality checks</text>')
    an = [("Statistics", ["burndown + linear trend", "Monte Carlo, 10,000 runs", "velocity mean · CV · slope"], "n"),
          ("Detectors (rules)", ["blocked · stale · review wait", "overrun z-score · reopened", "due-date feasibility · WIP"], "n"),
          ("Light ML", ["gradient boosting, own sprints", "per-item reasons (occlusion)", "rule-score fallback"], "ml")]
    for i, (t, l, k) in enumerate(an):
        y = 80 + i * 96
        box(692, y, 262, 84, t, l, k)
        arrow(f"M652 {y + 42} L690 {y + 42}")
        arrow(f"M954 {y + 42} C976 {y + 42} 972 115 992 115")
    box(994, 80, 200, 70, "Findings", ["severity · confidence", "evidence for every flag"])
    box(994, 168, 200, 84, "Playbook (YAML)", ["one action per finding", "owner + deadline", "rule ID kept for audit"])
    box(994, 270, 200, 86, "Optional LLM", ["Claude or local model", "facts only · JSON schema", "rejects invented numbers"], "dash")
    arrow("M1094 150 L1094 166")
    arrow("M1094 252 L1094 268", dashed=True)
    outs = [("report.json + API", ["/reports · /audit · /runs"]), ("Executive dashboard", ["HTML · drill-down"]),
            ("A4 PDF report", ["2 pages · headless Chrome"]), ("E-mail · Slack", ["SMTP · incoming webhook"])]
    for i, (t, l) in enumerate(outs):
        y = 80 + i * 72
        box(1234, y, 190, 60, t, l, "out")
        arrow(f"M1194 210 C1214 210 1212 {y + 30} 1232 {y + 30}")
    # audit band
    s.append('<rect x="0" y="392" width="1424" height="44" rx="8" fill="#141A26"/>')
    s.append('<text x="16" y="419" font-size="12.5" font-weight="600" fill="#FFFFFF">audit.jsonl</text>')
    s.append('<text x="104" y="419" font-size="12" fill="#AEB6C8">one hash-chained record per run: input SHA-256s · config + playbook hash · data quality · model card · '
             'rules, evidence and feature contributions per finding · action IDs · LLM prompt + response · output hashes</text>')
    for x in (100, 338, 564, 823, 1094, 1329):
        s.append(f'<line x1="{x}" y1="358" x2="{x}" y2="390" stroke="#141A26" stroke-width="1.2" stroke-dasharray="2 3"/>')
        s.append(f'<circle cx="{x}" cy="390" r="2.5" fill="#141A26"/>')
    s.append("</svg>")
    return "".join(s)


# ------------------------------------------------------------------ validation lead-time strip
def strip_svg(v: dict) -> str:
    items = v["items"]
    runs = [pd.Timestamp(r["run"]) for r in v["per_run"]]
    days = [r.date() for r in runs]
    W, x0, top, rh = 812, 248, 30, 15.6
    dw = (W - x0 - 46) / len(days)
    H = top + len(items) * rh + 34
    s = [f'<svg viewBox="0 0 {W} {H:.0f}" width="{W}" height="{H:.0f}" xmlns="http://www.w3.org/2000/svg">']
    for i, d in enumerate(days):
        x = x0 + i * dw
        s.append(f'<text x="{x + dw / 2:.1f}" y="14" text-anchor="middle" font-size="10.5" fill="#868C9B" font-weight="500">{d:%a} {d.day}</text>')
        s.append(f'<line x1="{x:.1f}" y1="{top - 8}" x2="{x:.1f}" y2="{H - 30:.0f}" stroke="{"#C9C5BB" if i == 5 else "#EEEBE4"}" stroke-width="1"/>')
    s.append(f'<line x1="{x0 + len(days) * dw:.1f}" y1="{top - 8}" x2="{x0 + len(days) * dw:.1f}" y2="{H - 30:.0f}" stroke="#EEEBE4"/>')
    for j, it in enumerate(items):
        y = top + j * rh + rh / 2
        ref = it["issue"]
        if "#" in ref:
            ref = {"bitebuys": "BITE", "rlw": "RLW"}[ref.split("/")[0]] + "#" + ref.split("#")[1]
        cat = it["category"].split(" - ")[0].replace("Failed QA / reopened", "Failed QA, reopened")
        s.append(f'<text x="0" y="{y + 4:.1f}" font-size="11" font-family="JetBrains Mono, monospace" fill="#141A26">{ref}</text>')
        s.append(f'<text x="84" y="{y + 4:.1f}" font-size="11" fill="#868C9B">{html.escape(cat[:27])}</text>')
        due = pd.Timestamp(it["due_date"]).date()
        di = days.index(due) if due in days else len(days) - 1
        xd = x0 + (di + 1) * dw - 3
        if it["flagged"]:
            fi = days.index(pd.Timestamp(it["first_flag"]).date())
            xf = x0 + fi * dw + 3
            s.append(f'<rect x="{xf:.1f}" y="{y - 3:.1f}" width="{max(xd - xf, 4):.1f}" height="6" rx="3" fill="#C2412D" fill-opacity="0.22"/>')
            s.append(f'<circle cx="{xf:.1f}" cy="{y:.1f}" r="4.2" fill="#C2412D"/>')
            s.append(f'<text x="{xd + 8:.1f}" y="{y + 4:.1f}" font-size="10.5" fill="#4A5263" font-weight="500">{it["lead_days"]:.0f} d</text>')
        s.append(f'<rect x="{xd - 1:.1f}" y="{y - 6:.1f}" width="2.6" height="12" fill="#141A26"/>')
    ly = H - 10
    s.append(f'<circle cx="{x0 + 4}" cy="{ly - 4}" r="4.2" fill="#C2412D"/><text x="{x0 + 14}" y="{ly}" font-size="11" fill="#4A5263">first flagged by the 07:00 run</text>')
    s.append(f'<rect x="{x0 + 214}" y="{ly - 10}" width="2.6" height="12" fill="#141A26"/><text x="{x0 + 224}" y="{ly}" font-size="11" fill="#4A5263">end of due date</text>')
    s.append(f'<rect x="{x0 + 336}" y="{ly - 7}" width="26" height="6" rx="3" fill="#C2412D" fill-opacity="0.22"/><text x="{x0 + 368}" y="{ly}" font-size="11" fill="#4A5263">warning time (business days)</text>')
    s.append("</svg>")
    return "".join(s)


# ------------------------------------------------------------------ code excerpts
def compact(o, ind: int = 0, width: int = 64, lead: int = 0) -> str:
    """JSON with small objects/arrays kept on one line; `lead` = characters already on the line (indent + key)."""
    one = json.dumps(o, ensure_ascii=False)
    if lead + len(one) + 1 <= width or not isinstance(o, (dict, list)):
        return one
    pad = " " * (ind + 2)
    if isinstance(o, dict):
        items = []
        for k, v in o.items():
            key = f"{json.dumps(k)}: "
            items.append(f"{pad}{key}{compact(v, ind + 2, width, ind + 2 + len(key))}")
        return "{\n" + ",\n".join(items) + "\n" + " " * ind + "}"
    items = [pad + compact(v, ind + 2, width, ind + 2) for v in o]
    return "[\n" + ",\n".join(items) + "\n" + " " * ind + "]"


def hl(text: str) -> str:
    t = html.escape(text)
    t = re.sub(r'(&quot;[^&]*?&quot;)(\s*:)', r'<span class="k1">\1</span>\2', t)
    t = re.sub(r'(:\s*|\[\s*|,\s*)(&quot;[^&]*?&quot;)', r'\1<span class="s1">\2</span>', t)
    t = re.sub(r'(:\s)(-?\d+(?:\.\d+)?)(?=[,}\]\s])', r'\1<span class="n1">\2</span>', t)
    t = re.sub(r'(//[^\n]*)', r'<span class="c1">\1</span>', t)
    return t


def yaml_hl(text: str) -> str:
    out = []
    for line in html.escape(text).splitlines():
        line = re.sub(r"(#.*)$", r'<span class="c1">\1</span>', line)
        line = re.sub(r"^(\s*-?\s*)([a-z_]+):", r'\1<span class="k1">\2</span>:', line)
        line = re.sub(r"(&quot;.*?&quot;)", r'<span class="s1">\1</span>', line)
        out.append(line)
    return "\n".join(out)


def main() -> None:
    rep = json.loads((RUN / "report.json").read_text())
    v = json.loads((ROOT / "validation" / "result.json").read_text())
    audit = [json.loads(l) for l in (ROOT / "out" / "audit" / "audit.jsonl").read_text().splitlines() if l.strip()]
    last = audit[-1]
    (ROOT / "entries" / "assets").mkdir(parents=True, exist_ok=True)
    (ROOT / "pages").mkdir(exist_ok=True)

    # 1. screenshots of the real dashboard and the real PDF pages
    shoot((RUN / "dashboard.html").resolve().as_uri(), ROOT / "entries" / "assets" / "dashboard.png", 1440, 1096)
    shoot((RUN / "dashboard.html").resolve().as_uri() + "?view=audit", ROOT / "pages" / "audit-trail.png", 1440, 968, 1.25)
    import pymupdf
    doc = pymupdf.open(RUN / "report.pdf")
    for i, page in enumerate(doc):
        zoom = 1600 / page.rect.width
        page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).save(ROOT / "pages" / f"report-p{i + 1}.png")

    # 2. trace of one finding (raw Jira data straight from the recorded API response)
    ref = "BFS-172"
    f = next(x for x in rep["findings"] if x.get("ref") == ref)
    a = next(x for x in rep["actions"] if x["finding_id"] == f["id"])
    cas = json.loads((ROOT / "data" / "demo" / "jira_cloud.cassette.json").read_text())
    iss = next(i for it in cas["interactions"] if isinstance(it["response"]["body"], dict)
               for i in it["response"]["body"].get("issues", []) if i["key"] == ref)
    fmt = lambda ts: f"{pd.Timestamp(ts):%a} {pd.Timestamp(ts).day} {pd.Timestamp(ts):%b %H:%M}"
    lines = []
    for h in iss["changelog"]["histories"]:
        for itm in h["items"]:
            if itm["field"] == "status":
                lines.append(f'{fmt(h["created"])}  <b>{itm["fromString"]} → {itm["toString"]}</b>')
    for w in iss["fields"]["worklog"]["worklogs"]:
        lines.append(f'{fmt(w["started"])}  worklog <b>{w["timeSpentSeconds"] / 3600:g} h</b> · {w["author"]["displayName"]}')
    lines.append(f'Mon 7 Dec 07:00  <b>no activity for {f["evidence"]["stale_days"]} business days</b>')
    mx = max(abs(c["contribution"]) for c in f["model"]["top_factors"][:2])
    tr = {"ref": f"{ref} · {f['title']}", "team": f["team"], "lines": lines, "signals": f["signals"],
          "meta": f"{f['points']:.0f} pts · {f['assignee']} · due {pd.Timestamp(f['due']):%a} {pd.Timestamp(f['due']).day} {pd.Timestamp(f['due']):%b}",
          "prob": f"{f['model']['probability']:.0%}",
          "factors": [{**c, "w": max(4, int(170 * abs(c["contribution"]) / mx))} for c in f["model"]["top_factors"][:2]],
          "rule": a["rule"], "action": a["text"], "owner": a["owner"], "role": a["owner_role"], "due": a["due_label"],
          "seq": last["seq"], "run": last["run_id"], "sha": last["sha256"], "prev": last["prev_sha256"]}

    # 3. code excerpts (abbreviated, real values)
    team = next(t for t in rep["teams"] if t["team"] == f["team"])
    fi = next(i for i, x in enumerate(rep["findings"]) if x["id"] == f["id"])
    rec = next(r for r in last["reasoning"] if r["finding_id"] == f["id"])
    q = lambda v: json.dumps(v, ensure_ascii=False)
    ev = f["evidence"]
    jt = f"""{{
  "run_id": {q(rep["run_id"])},
  "as_of": {q(rep["as_of"])},
  "findings": [   // item {fi + 1} of {len(rep["findings"])}
    {{
      "ref": {q(f["ref"])},
      "kind": {q(f["kind"])},
      "severity": {q(f["severity"])},
      "confidence": {f["confidence"]},
      "rules": {q(f["rules"])},
      "evidence": {{"stale_days": {ev["stale_days"]}, "days_left": {ev["days_left"]}}},
      "model": {{"probability": {f["model"]["probability"]}}},
      "action_id": {q(f["action_id"])}
    }}, …
  ]
}}"""
    srcs = ",\n".join(f'  {{"source": {q(i["source"])}, "sha256": {q(i["sha256"][:12] + "…")}}}' for i in last["inputs"][:3])
    at = f"""{{
 "seq": {last["seq"]},
 "run_id": {q(last["run_id"])},
 "inputs": [
{srcs}, …
 ],
 "model": {{"version": {q(last["model"]["version"])}, "holdout_auc": {last["model"]["holdout_latest_sprint"]["auc"]}}},
 "reasoning": [ …,
  {{"finding_id": {q(rec["finding_id"])}, "rules": {q(rec["rules"])},
   "model_probability": {rec["model_probability"]}, "action_id": {q(rec["action_id"])}}}, …
 ],
 "prev_sha256": {q(last["prev_sha256"][:16] + "…")},
 "sha256": {q(last["sha256"][:16] + "…")}
}}"""
    yaml_ex = """schedule:
  timezone: Australia/Sydney
  jobs:
    - id: daily-digest
      cron: "0 7 * * mon-fri"
      outputs: [json, html]
      deliver: [slack]
    - id: weekly-report
      cron: "0 7 * * mon"
      outputs: [json, html, pdf]
      deliver: [email, slack]
narrative:
  mode: rules        # or llm
  llm: {provider: anthropic,
        model: claude-opus-5-5}"""
    deliver = [("Python package", "Jira, GitLab and CSV connectors, shared schema, statistics, detectors and the risk model"),
               ("Scheduled reports", "JSON, HTML dashboard and 2-page A4 PDF; daily and weekly cron; e-mail and Slack"),
               ("Audit trail", "hash-chained JSONL, archived raw inputs, replay of any report, REST /audit"),
               ("Acceptance kit", "validate scores recall against your own delay log (target 90 % or more)"),
               ("DEPLOYMENT.md", "Docker Compose, cron or systemd, env-var tokens, how to add a connector"),
               ("Hand-off", "45-minute walkthrough agenda, HANDOFF.md, 14 passing tests, sample outputs")]
    (ROOT / "entries" / "entry-1-detail.html").write_text(ENV.get_template("detail.html.j2").render(
        arch=arch_svg(), v=v, strip=strip_svg(v), tr=tr, json_ex=hl(jt), audit_ex=hl(at), yaml_ex=yaml_hl(yaml_ex),
        schema=rep["schema"], deliver=deliver))
    (ROOT / "entries" / "entry-1.html").write_text(ENV.get_template("hero.html.j2").render())

    # 4. GitHub Pages demo: the real dashboard with links into the sample outputs
    page = (RUN / "dashboard.html").read_text()
    base = "out/reports/2026-12-07-weekly/"
    page = page.replace('href="report.pdf"', f'href="{base}report.pdf"').replace('href="report.json"', f'href="{base}report.json"')
    (ROOT / "index.html").write_text(page)
    print("boards written")


if __name__ == "__main__":
    main()
