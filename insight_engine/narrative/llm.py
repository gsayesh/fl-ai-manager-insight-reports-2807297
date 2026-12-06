"""Optional LLM wording layer. It never decides anything:

* it receives ONLY computed facts (numbers already rounded and labelled) - no raw tickets, no personal data beyond names;
* it must return JSON in a fixed schema (structured outputs);
* a guard rejects any answer that contains a number not present in the facts;
* on any failure (no key, refusal, schema or guard failure) the rule-based narrative is used and the reason is audited.
"""
from __future__ import annotations

import hashlib
import json
import re

NARRATIVE_SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string", "description": "One sentence, at most 140 characters."},
        "lede": {"type": "string", "description": "Two or three sentences for executives."},
        "team_summaries": {"type": "array", "items": {
            "type": "object",
            "properties": {"team": {"type": "string"}, "summary": {"type": "string"}},
            "required": ["team", "summary"], "additionalProperties": False}},
    },
    "required": ["headline", "lede", "team_summaries"],
    "additionalProperties": False,
}

SYSTEM = (
    "You write the weekly delivery briefing for a company's leadership team. "
    "Use only the facts in the user message. Do not add numbers, dates, names or causes that are not in the facts. "
    "Be concise and specific; lead with the decision leadership must make. Australian English."
)


def facts_for_llm(teams: list[dict], findings: list[dict], actions: list[dict]) -> dict:
    return {
        "teams": [{"team": t["team"], "sprint": t["sprint"], "status": t["status"],
                   "on_time_chance": f"{t['forecast']['p_on_time']:.0%}" if t["forecast"].get("p_on_time") is not None else None,
                   "median_finish": t["forecast"].get("finish_p50_date"), "remaining_points": t["remaining"],
                   "days_left": t["days_left"], "points_added_after_day_1": t["added"]} for t in teams],
        "top_findings": [{"team": f["team"], "item": f.get("key"), "severity": f["severity"], "fact": f["headline"]} for f in findings[:10]],
        "actions": [{"owner": a["owner"], "due": a["due_label"], "action": a["text"]} for a in actions[:8]],
    }


def _numbers(text: str) -> set[str]:
    return {n.lstrip("0") or "0" for n in re.findall(r"\d+(?:\.\d+)?", text)}


def guard(answer: dict, facts: dict) -> list[str]:
    allowed = _numbers(json.dumps(facts, ensure_ascii=False))
    used = _numbers(json.dumps(answer, ensure_ascii=False))
    return sorted(used - allowed)


class LLMNarrator:
    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg

    def _anthropic(self, prompt: str) -> str:
        import anthropic  # optional dependency: pip install anthropic

        client = anthropic.Anthropic()          # reads ANTHROPIC_API_KEY from the environment
        resp = client.beta.messages.create(
            model=self.cfg.get("model", "claude-opus-5-5"),
            max_tokens=int(self.cfg.get("max_tokens", 4000)),
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",                 # server-side fallback if the request is declined
            output_config={"effort": self.cfg.get("effort", "low"),
                           "format": {"type": "json_schema", "schema": NARRATIVE_SCHEMA}},
            system=SYSTEM,
            messages=[{"role": "user", "content": prompt}],
        )
        if resp.stop_reason == "refusal":
            raise RuntimeError("model declined the request")
        return next(b.text for b in resp.content if b.type == "text")

    def _ollama(self, prompt: str) -> str:
        import requests

        r = requests.post(f"{self.cfg.get('ollama_url', 'http://localhost:11434')}/api/chat", timeout=120, json={
            "model": self.cfg.get("ollama_model", "llama3.1:8b"), "stream": False, "format": NARRATIVE_SCHEMA,
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]})
        r.raise_for_status()
        return r.json()["message"]["content"]

    def write(self, facts: dict, fallback: dict) -> tuple[dict, dict]:
        prompt = "Facts (JSON):\n" + json.dumps(facts, ensure_ascii=False, indent=1) + \
                 "\n\nWrite the headline, a short lede and one summary per team."
        audit = {"mode": "llm", "provider": self.cfg.get("provider", "anthropic"),
                 "model": self.cfg.get("model") if self.cfg.get("provider", "anthropic") == "anthropic" else self.cfg.get("ollama_model"),
                 "prompt": prompt, "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()}
        try:
            raw = self._anthropic(prompt) if audit["provider"] == "anthropic" else self._ollama(prompt)
            audit["response"] = raw
            answer = json.loads(raw)
            missing = [k for k in NARRATIVE_SCHEMA["required"] if k not in answer]
            if missing:
                raise ValueError(f"schema: missing {missing}")
            bad = guard(answer, facts)
            if bad:
                raise ValueError(f"guard: numbers not in facts {bad}")
            audit["accepted"] = True
            return {**fallback, **answer, "mode": "llm"}, audit
        except Exception as e:  # any failure -> deterministic rules narrative
            audit.update({"accepted": False, "error": f"{type(e).__name__}: {e}"[:300]})
            return {**fallback, "mode": "rules (llm fallback)"}, audit
