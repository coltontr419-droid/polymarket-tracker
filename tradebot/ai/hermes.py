"""Hermes client — proposes strategy configurations from past results.

Hermes is typically served behind an OpenAI-compatible API (vLLM, LM Studio,
Ollama, OpenRouter, …). Set HERMES_BASE_URL / HERMES_API_KEY / HERMES_MODEL in
.env and this will ask the model to suggest the next batch of params to try.

Safety note: the model proposes *parameters* for vetted strategy templates — it
never emits code that gets executed. That keeps the self-improvement loop from
turning into an arbitrary-code-execution hole while still letting the AI explore
the full search space intelligently.
"""
from __future__ import annotations

import json

from config import HERMES_BASE_URL, HERMES_API_KEY, HERMES_MODEL


class HermesProposer:
    def __init__(self):
        if not HERMES_BASE_URL or not HERMES_MODEL:
            raise RuntimeError(
                "Hermes not configured. Set HERMES_BASE_URL and HERMES_MODEL in "
                ".env, or use RandomSearchProposer."
            )
        try:
            from openai import OpenAI
        except ImportError as e:
            raise RuntimeError("Run: pip install openai") from e
        self._client = OpenAI(base_url=HERMES_BASE_URL, api_key=HERMES_API_KEY)

    def propose(self, strategy_name: str, param_space: dict,
                leaderboard: list[dict], n: int) -> list[dict]:
        """Ask Hermes for `n` new param dicts, informed by what's worked."""
        prompt = (
            "You are tuning a futures trading strategy to maximize a "
            "risk-adjusted score (higher is better).\n\n"
            f"Strategy: {strategy_name}\n"
            f"Allowed parameters (pick values ONLY from these lists):\n"
            f"{json.dumps(param_space, indent=2)}\n\n"
            f"Best results so far (params -> score):\n"
            f"{json.dumps(leaderboard[:10], indent=2)}\n\n"
            f"Propose {n} NEW parameter sets likely to score higher. Explore "
            "near the best but also try diverse combinations.\n"
            'Reply with ONLY a JSON array of objects, e.g. '
            '[{"fast":10,"slow":50,"size":2}].'
        )
        resp = self._client.chat.completions.create(
            model=HERMES_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.8,
        )
        text = resp.choices[0].message.content or "[]"
        return self._parse(text, param_space)

    @staticmethod
    def _parse(text: str, param_space: dict) -> list[dict]:
        start, end = text.find("["), text.rfind("]")
        if start == -1 or end == -1:
            return []
        try:
            raw = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return []
        # Keep only values that are actually allowed.
        clean = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            params = {k: item[k] for k in param_space if k in item
                      and item[k] in param_space[k]}
            if len(params) == len(param_space):
                clean.append(params)
        return clean
