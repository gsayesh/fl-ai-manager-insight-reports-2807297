"""Connectors parse recorded Jira / GitLab / CSV responses into the shared schema."""
from insight_engine.connectors import REGISTRY, build_connectors
from insight_engine.schema import COLUMNS, STATUSES


def test_registry_has_builtin_connectors():
    assert {"jira", "gitlab", "csv_timesheet"} <= set(REGISTRY)


def test_every_source_normalises_to_the_shared_schema(cfg):
    for c in build_connectors(cfg, demo=True):
        frames, meta = c.run()
        assert len(meta["sha256"]) == 64
        for name, cols in COLUMNS.items():
            assert list(getattr(frames, name).columns) == cols, (c.name, name)
        assert set(frames.events["status"].dropna()) <= set(STATUSES)


def test_jira_story_points_and_sprints(cfg):
    jira = next(c for c in build_connectors(cfg, demo=True) if c.type_name == "jira")
    frames, _ = jira.run()
    assert frames.issues["points"].notna().all()
    assert frames.sprints["name"].str.contains("Sprint 8").any()
    assert frames.membership["carried"].any()          # carried-over issues are detected from the Sprint field history


def test_gitlab_time_entries_come_from_timesheet_csv(engine):
    wl = engine.frames.worklogs
    assert (wl["source"] == "timesheets").sum() > 100
    assert any(q["check"] == "worklogs_matched" and q["count"] == 1 for q in engine.quality)
