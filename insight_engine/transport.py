"""HTTP transports. Connectors only ever call transport.get/post with real REST paths.

HttpTransport     live calls with auth, retries and rate-limit back-off
FixtureTransport  replays recorded responses ("cassettes") - used for the demo, tests and offline replays
Both keep a copy of every raw response so the run can hash and archive its exact inputs (audit trail).
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any


class Transport:
    def __init__(self) -> None:
        self.recorded: list[dict] = []

    def _keep(self, method: str, path: str, params: dict | None, status: int, body: Any, headers: dict | None = None) -> None:
        self.recorded.append({"request": {"method": method, "path": path, "params": params or {}},
                              "response": {"status": status, "headers": headers or {}, "body": body}})

    def snapshot_bytes(self) -> bytes:
        return json.dumps(self.recorded, sort_keys=True, ensure_ascii=False, default=str).encode()

    def snapshot_sha256(self) -> str:
        return hashlib.sha256(self.snapshot_bytes()).hexdigest()


class HttpTransport(Transport):
    def __init__(self, base_url: str, headers: dict | None = None, auth: tuple | None = None,
                 timeout: float = 30.0, retries: int = 4) -> None:
        super().__init__()
        import requests  # imported lazily so the demo runs without network libraries configured

        self.base = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json", **(headers or {})})
        if auth:
            self.session.auth = auth
        self.timeout, self.retries = timeout, retries

    def request(self, method: str, path: str, params: dict | None = None, json_body: dict | None = None) -> tuple[Any, dict]:
        delay = 1.0
        for attempt in range(self.retries + 1):
            r = self.session.request(method, self.base + path, params=params if method == "GET" else None,
                                     json=json_body if method != "GET" else None, timeout=self.timeout)
            if r.status_code == 429 or r.status_code >= 500:
                if attempt == self.retries:
                    r.raise_for_status()
                time.sleep(float(r.headers.get("Retry-After", delay)))
                delay *= 2
                continue
            r.raise_for_status()
            body = r.json()
            self._keep(method, path, params or json_body, r.status_code, body, dict(r.headers))
            return body, dict(r.headers)
        raise RuntimeError("unreachable")

    def get(self, path: str, params: dict | None = None) -> tuple[Any, dict]:
        return self.request("GET", path, params=params)

    def post(self, path: str, body: dict) -> tuple[Any, dict]:
        return self.request("POST", path, json_body=body)


class FixtureTransport(Transport):
    """Matches method + path, and every *recorded* param against the request (extra request params are fine)."""

    def __init__(self, cassette: str | Path) -> None:
        super().__init__()
        self.path = Path(cassette)
        data = json.loads(self.path.read_text())
        self.recorded_at = data.get("recorded_at")
        self.interactions = data["interactions"]

    def _match(self, method: str, path: str, params: dict) -> tuple[Any, dict]:
        params = {k: str(v) for k, v in (params or {}).items()}
        for it in self.interactions:
            rq = it["request"]
            if rq["method"] != method or rq["path"] != path:
                continue
            if all(params.get(k) == str(v) for k, v in rq.get("params", {}).items()):
                if "nextPageToken" in params and "nextPageToken" not in rq.get("params", {}):
                    continue
                if "page" in params and params["page"] != "1" and "page" not in rq.get("params", {}):
                    continue
                resp = it["response"]
                self._keep(method, path, params, resp.get("status", 200), resp["body"], resp.get("headers"))
                return resp["body"], resp.get("headers", {})
        if method == "GET" and path.endswith(("_events",)):
            self._keep(method, path, params, 200, [], {})
            return [], {}
        raise KeyError(f"no recorded response for {method} {path} {params}")

    def get(self, path: str, params: dict | None = None) -> tuple[Any, dict]:
        return self._match("GET", path, params or {})

    def post(self, path: str, body: dict) -> tuple[Any, dict]:
        return self._match("POST", path, body or {})
