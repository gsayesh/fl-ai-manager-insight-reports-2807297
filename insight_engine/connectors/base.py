from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from typing import Any

from insight_engine.schema import Frames
from insight_engine.transport import FixtureTransport, HttpTransport, Transport

REGISTRY: dict[str, type["Connector"]] = {}


def register(name: str):
    def deco(cls):
        REGISTRY[name] = cls
        cls.type_name = name
        return cls
    return deco


class Connector(ABC):
    type_name = "base"

    def __init__(self, src: dict, cfg, demo: bool = False) -> None:
        self.src, self.cfg, self.demo = src, cfg, demo
        self.name = src.get("name", self.type_name)
        self.transport: Transport | None = None
        self.raw_sha256: str | None = None
        self.raw_bytes: bytes = b""

    def make_transport(self, headers: dict | None = None, auth: tuple | None = None) -> Transport:
        if self.demo:
            return FixtureTransport(self.cfg.resolve(self.src["fixture"]))
        return HttpTransport(self.src["base_url"], headers=headers, auth=auth)

    @abstractmethod
    def fetch(self) -> Any:
        """Pull raw payloads from the source API (paginated)."""

    @abstractmethod
    def normalize(self, raw: Any) -> Frames:
        """Map raw payloads into the shared schema."""

    def run(self) -> tuple[Frames, dict]:
        raw = self.fetch()
        if self.transport is not None:
            self.raw_bytes = self.transport.snapshot_bytes()
        self.raw_sha256 = hashlib.sha256(self.raw_bytes).hexdigest()
        frames = self.normalize(raw)
        meta = {"source": self.name, "type": self.type_name, "mode": "fixture" if self.demo else "live",
                "requests": len(self.transport.recorded) if self.transport else 0,
                "sha256": self.raw_sha256, "rows": frames.counts()}
        return frames, meta
