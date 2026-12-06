"""Connector registry. Adding a source = one class with fetch() + normalize(), registered by type name.

    @register("linear")
    class LinearConnector(Connector): ...

then add `- {type: linear, ...}` under `sources:` in config/insight.yaml. Nothing else changes.
"""
from __future__ import annotations

from insight_engine.connectors.base import REGISTRY, Connector, register  # noqa: F401
from insight_engine.connectors import jira, gitlab, csv_timesheet  # noqa: F401  (registers the built-ins)


def build_connectors(cfg, demo: bool = False) -> list[Connector]:
    out = []
    for src in cfg["sources"]:
        cls = REGISTRY.get(src["type"])
        if cls is None:
            raise ValueError(f"unknown source type {src['type']!r}; registered: {sorted(REGISTRY)}")
        out.append(cls(src, cfg, demo=demo))
    return out
