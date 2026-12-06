"""YAML configuration with ${ENV_VAR} interpolation. Secrets live in the environment, never in the file."""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

import yaml

_ENV = re.compile(r"\$\{([A-Z0-9_]+)(?::-([^}]*))?\}")


def _interpolate(value: Any) -> Any:
    if isinstance(value, str):
        return _ENV.sub(lambda m: os.environ.get(m.group(1), m.group(2) or ""), value)
    if isinstance(value, list):
        return [_interpolate(v) for v in value]
    if isinstance(value, dict):
        return {k: _interpolate(v) for k, v in value.items()}
    return value


class Config(dict):
    """Plain dict with a project root, so relative paths in the YAML resolve predictably."""

    root: Path

    @classmethod
    def load(cls, path: str | Path = "config/insight.yaml") -> "Config":
        path = Path(path).resolve()
        raw = yaml.safe_load(path.read_text())
        cfg = cls(_interpolate(raw))
        cfg.root = path.parent.parent
        cfg.path = path
        cfg.raw = raw
        return cfg

    def resolve(self, p: str | Path) -> Path:
        p = Path(p)
        return p if p.is_absolute() else self.root / p

    @property
    def tz(self) -> str:
        return self["engine"].get("timezone", "UTC")

    def fingerprint(self) -> str:
        """Hash of the config *as written* (pre-interpolation) - secrets never reach the audit log."""
        return hashlib.sha256(json.dumps(self.raw, sort_keys=True, default=str).encode()).hexdigest()

    def redacted(self) -> dict:
        def red(o: Any, key: str = "") -> Any:
            if isinstance(o, dict):
                return {k: red(v, k) for k, v in o.items()}
            if isinstance(o, list):
                return [red(v) for v in o]
            if any(s in key.lower() for s in ("token", "password", "secret", "webhook")) and o:
                return "***"
            return o
        return red(self.raw)
