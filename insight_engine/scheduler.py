"""Daily / weekly report jobs from config/insight.yaml (APScheduler, cron syntax, Australia/Sydney time).

    insight schedule            # long-running; one job per entry under schedule.jobs
    insight schedule --list     # print the next fire times and exit
"""
from __future__ import annotations

import logging

from insight_engine.pipeline import run

log = logging.getLogger("insight.scheduler")


def build_scheduler(cfg, demo: bool = False, blocking: bool = True):
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.schedulers.blocking import BlockingScheduler
    from apscheduler.triggers.cron import CronTrigger

    sc = cfg["schedule"]
    sched = (BlockingScheduler if blocking else BackgroundScheduler)(timezone=sc.get("timezone", "UTC"))
    for job in sc["jobs"]:
        trigger = CronTrigger.from_crontab(job["cron"], timezone=sc.get("timezone", "UTC"))

        def fire(job=job):
            res = run(cfg, demo=demo, cadence=job["cadence"], outputs=tuple(job.get("outputs", ["json", "html"])),
                      deliver=tuple(job.get("deliver", [])))
            log.info("%s done: %s (%s)", job["id"], res["report"]["headline"], res["audit"]["run_id"])

        sched.add_job(fire, trigger, id=job["id"], name=f"{job['cadence']} report", max_instances=1, coalesce=True,
                      misfire_grace_time=3600)
    return sched


def describe(cfg) -> list[dict]:
    """Next fire time of every configured job (used by `insight schedule --list` and GET /schedule)."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from apscheduler.triggers.cron import CronTrigger

    tz = ZoneInfo(cfg["schedule"].get("timezone", "UTC"))
    now = datetime.now(tz)
    out = []
    for job in cfg["schedule"]["jobs"]:
        t = CronTrigger.from_crontab(job["cron"], timezone=tz)
        nxt = t.get_next_fire_time(None, now)
        out.append({"id": job["id"], "cadence": job["cadence"], "cron": job["cron"], "next_run": nxt.isoformat() if nxt else None,
                    "outputs": job.get("outputs", []), "deliver": job.get("deliver", [])})
    return out
