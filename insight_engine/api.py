"""REST API so stakeholders and other tools can pull reports.

    GET  /health                    liveness + audit chain status
    GET  /reports                   list of reports (newest first)
    GET  /reports/latest            latest report JSON
    GET  /reports/{run_id}          one report (JSON)
    GET  /reports/{run_id}/html     executive dashboard
    GET  /reports/{run_id}/pdf      2-page A4 PDF
    GET  /audit/{run_id}            the run's audit record (inputs, rules, model contributions, prompt/response)
    GET  /audit/verify              re-hash the whole JSONL chain
    GET  /schedule                  configured jobs and next run times
    POST /runs?cadence=weekly       trigger a run now
Bearer token: INSIGHT_API_TOKEN (skipped when unset, e.g. local demo).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from insight_engine import __version__
from insight_engine.audit import AuditLog
from insight_engine.config import Config

CFG = Config.load(os.environ.get("INSIGHT_CONFIG", "config/insight.yaml"))
DEMO = os.environ.get("INSIGHT_DEMO", "0") == "1"
OUT = CFG.resolve(CFG["engine"].get("output_dir", "out"))
app = FastAPI(title="Insight Engine", version=__version__)


def auth(authorization: str | None = Header(default=None)) -> None:
    token = CFG.get("api", {}).get("token")
    if token and authorization != f"Bearer {token}":
        raise HTTPException(401, "missing or wrong bearer token")


def _index() -> list[dict]:
    rows = []
    for p in OUT.glob("reports/*/report.json"):
        r = json.loads(p.read_text())
        rows.append({"run_id": r["run_id"], "as_of": r["as_of"], "cadence": r["cadence"], "headline": r["headline"],
                     "dir": str(p.parent), "portfolio": r["portfolio"]})
    return sorted(rows, key=lambda x: x["as_of"], reverse=True)


def _dir(run_id: str) -> Path:
    for row in _index():
        if row["run_id"] == run_id or (run_id == "latest"):
            return Path(row["dir"])
    raise HTTPException(404, f"no report {run_id}")


@app.get("/health")
def health():
    return {"status": "ok", "version": __version__, "audit": AuditLog(CFG.resolve(CFG["engine"]["audit_log"])).verify()}


@app.get("/reports", dependencies=[Depends(auth)])
def reports():
    return [{k: v for k, v in r.items() if k != "dir"} for r in _index()]


@app.get("/reports/{run_id}", dependencies=[Depends(auth)])
def report(run_id: str):
    return json.loads((_dir(run_id) / "report.json").read_text())


@app.get("/reports/{run_id}/html", dependencies=[Depends(auth)], response_class=HTMLResponse)
def report_html(run_id: str):
    return (_dir(run_id) / "dashboard.html").read_text()


@app.get("/reports/{run_id}/pdf", dependencies=[Depends(auth)])
def report_pdf(run_id: str):
    p = _dir(run_id) / "report.pdf"
    if not p.exists():
        raise HTTPException(404, "this run produced no PDF")
    return FileResponse(p, media_type="application/pdf", filename=f"insight-{run_id}.pdf")


@app.get("/audit/verify", dependencies=[Depends(auth)])
def audit_verify():
    return AuditLog(CFG.resolve(CFG["engine"]["audit_log"])).verify()


@app.get("/audit/{run_id}", dependencies=[Depends(auth)])
def audit(run_id: str):
    rec = AuditLog(CFG.resolve(CFG["engine"]["audit_log"])).find(run_id)
    if rec is None:
        raise HTTPException(404, f"no audit record for {run_id}")
    return rec


@app.get("/schedule", dependencies=[Depends(auth)])
def schedule():
    from insight_engine.scheduler import describe
    return describe(CFG)


@app.post("/runs", dependencies=[Depends(auth)])
def trigger(cadence: str = "weekly"):
    from insight_engine.pipeline import run
    res = run(CFG, demo=DEMO, cadence=cadence)
    return {"run_id": res["report"]["run_id"], "headline": res["report"]["headline"], "audit_seq": res["audit"]["seq"]}
