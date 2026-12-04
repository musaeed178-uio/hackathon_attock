"""Model call trace.

Every real provider response is recorded once, in order, together with the
actual input and output text and the token counts reported by the provider.
Nothing in this module estimates or invents token usage.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from .facts import AREAS

# "reading" is used for the language-understanding call; the other tags follow
# the six operational areas so the UI can group calls by area.
TRACE_AREAS = ("reading",) + AREAS

_TRACE: list[dict] = []


def reset_trace() -> None:
    """Forget all recorded calls (used when a new initial run starts)."""
    _TRACE.clear()


def restore_trace(entries) -> None:
    """Restore a trace saved earlier so an update appends to it."""
    _TRACE.clear()
    for entry in entries or []:
        if isinstance(entry, dict):
            _TRACE.append(copy.deepcopy(entry))


def record_call(
    model,
    area,
    input_text,
    output_text,
    input_tokens=0,
    output_tokens=0,
    total_tokens=None,
    usage_source="provider",
    duration_seconds=None,
    note="",
):
    """Append one provider response to the trace and return the entry.

    ``input_tokens``/``output_tokens`` must come from the provider response.
    When the provider reports a total, it is stored unchanged.  When it does
    not, the total is the arithmetic sum of the reported parts and
    ``usage_source`` says so.
    """
    area = area if area in TRACE_AREAS else "reading"
    input_tokens = _as_token_count(input_tokens)
    output_tokens = _as_token_count(output_tokens)

    if total_tokens is None:
        total_tokens = input_tokens + output_tokens
        if usage_source == "provider":
            usage_source = "provider_parts_summed"
    total_tokens = _as_token_count(total_tokens)

    entry = {
        "call_number": len(_TRACE) + 1,
        "model": str(model or "unknown"),
        "area": area,
        "input": input_text if isinstance(input_text, str) else json.dumps(input_text, ensure_ascii=False, default=str),
        "output": output_text if isinstance(output_text, str) else json.dumps(output_text, ensure_ascii=False, default=str),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        # Extra, additive information used by the UI and by the judges.
        "usage_source": usage_source,
    }
    if duration_seconds is not None:
        entry["duration_seconds"] = round(float(duration_seconds), 2)
    if note:
        entry["note"] = note

    _TRACE.append(entry)
    return copy.deepcopy(entry)


def _as_token_count(value) -> int:
    """Return a non-negative integer token count without inventing a value."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return max(number, 0)


def get_trace() -> list[dict]:
    """Return a copy of the recorded model calls."""
    return copy.deepcopy(_TRACE)


def trace_totals(entries=None) -> dict:
    """Aggregate calls and token counts for the dashboard."""
    entries = _TRACE if entries is None else entries
    models: dict[str, int] = {}
    for entry in entries:
        model = entry.get("model", "unknown")
        models[model] = models.get(model, 0) + 1
    return {
        "calls": len(entries),
        "input_tokens": sum(int(e.get("input_tokens") or 0) for e in entries),
        "output_tokens": sum(int(e.get("output_tokens") or 0) for e in entries),
        "total_tokens": sum(int(e.get("total_tokens") or 0) for e in entries),
        "models": models,
    }


def save_trace(path) -> None:
    """Save the full trace as JSON."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as handle:
        json.dump(get_trace(), handle, ensure_ascii=False, indent=2)
