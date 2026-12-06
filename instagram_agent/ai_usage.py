"""Opt-in provider-reported token counts; no request or response content."""

import json
import os
import sys


def record(provider: str, operation: str, reply: object) -> None:
    if os.environ.get("JARVIS_AI_USAGE_LOG") != "1" or not isinstance(reply, dict):
        return
    usage = reply.get("usage")
    if not isinstance(usage, dict):
        return
    counts = {}
    for field in ("prompt_tokens", "completion_tokens", "input_tokens", "output_tokens", "total_tokens"):
        value = usage.get(field)
        if type(value) is int and 0 <= value < 2**63:
            counts[field] = value
    details = usage.get("prompt_tokens_details")
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    if type(cached) is int and 0 <= cached < 2**63:
        counts["cached_prompt_tokens"] = cached
    if counts:
        try:
            print(
                "jarvis_ai_usage " + json.dumps({"provider": provider, "operation": operation, **counts}),
                file=sys.stderr,
            )
        except (OSError, ValueError):
            pass
