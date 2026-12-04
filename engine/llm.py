"""Language model integration.

One language-understanding call extracts structured facts from all messages.
The provider's reported token usage is stored unchanged in the trace; model
errors, HTTP failures and malformed JSON are returned as data, never raised.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import trace
from .facts import describe_schema

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"

# Set by configure_model() so the Streamlit app can offer its own key/endpoint.
_config = {"api_key": None, "model": None, "base_url": None}
_dotenv_loaded = False

SYSTEM_PROMPT = """You are the language-understanding component of a flood relief planning system.

Your job is to read messages about a flood-affected district and extract the operational facts they state.
Messages may be written in English, Roman Urdu or a mixture of both.

Rules:
1. Extract only information that is explicitly stated in the messages. Never guess and never invent numbers.
2. Do not do arithmetic. Copy each number exactly as it is reported, in base units (write 2500000, never "2.5 million").
3. Use only the fact types listed below. If a message contains something operationally useful that does not fit,
   leave it out rather than forcing it into the wrong type.
4. One fact per reported value. Put the named entity (site, item, vehicle type, role, route, donor) in "subject".
5. Every fact must copy one or more exact message ids from the input into "source_message_ids".
6. Use "correction": true only when the message explicitly corrects an earlier value, and list the corrected
   message ids in "supersedes".
7. authority: "high" for district administration, NDMA/PDMA or an official order; "medium" for an NGO or
   coordinating agency; "low" for an individual or volunteer report; "unknown" when the sender is unclear.
8. Never silently choose between conflicting values. If two messages state different values and nothing in the
   messages says which one is right, add an entry to "conflicts" and still report both facts.
9. If a message contains no operational information, mark it "irrelevant" with a short reason.
10. Reply with one JSON object only. No prose, no markdown fences.

Operational fact schema (area: fact_type (value kind, unit): meaning):
{schema}

Reply with exactly this structure:
{{
  "message_assessments": [
    {{"message_id": "...", "status": "relevant|irrelevant|rejected",
      "reason": "...", "areas": ["shelter"], "authority": "high|medium|low|unknown"}}
  ],
  "facts": [
    {{"area": "food", "fact_type": "...", "subject": "...", "value": 0,
      "unit": "...", "source_message_ids": ["..."], "authority": "unknown",
      "correction": false, "supersedes": [], "confidence": 0.0,
      "evidence": "short quote from the message"}}
  ],
  "conflicts": [
    {{"area": "...", "fact_type": "...", "subject": "...", "reason": "...",
      "source_message_ids": ["..."]}}
  ]
}}"""


def configure_model(api_key=None, model=None, base_url=None) -> None:
    """Override model settings (used by the Streamlit "own API key" option)."""
    if api_key:
        _config["api_key"] = str(api_key).strip()
    if model:
        _config["model"] = str(model).strip()
    if base_url:
        _config["base_url"] = str(base_url).strip()


def model_config() -> dict:
    """Public, secret-free view of the model configuration."""
    api_key, model, base_url = _resolve_config()
    return {
        "model": model,
        "base_url": base_url,
        "has_api_key": bool(api_key),
        "api_key_source": _api_key_source(),
    }


def extract_facts(messages, area="reading", max_calls=2, time_budget_seconds=110) -> dict:
    """Extract facts from messages with one or two model calls.

    Returns a dictionary with ``facts``, ``message_assessments``,
    ``conflicts``, ``model``, ``model_error`` and ``calls``.  A configuration
    or provider failure produces an empty result with a specific
    ``model_error`` instead of an exception.
    """
    messages = [message for message in (messages or []) if message]
    empty = {
        "facts": [],
        "message_assessments": [],
        "conflicts": [],
        "model": _resolve_config()[1],
        "model_error": None,
        "calls": 0,
    }
    if not messages:
        return empty

    api_key, model, base_url = _resolve_config()
    empty["model"] = model
    if not api_key:
        empty["model_error"] = (
            "No model API key is configured. Set LLM_API_KEY (or OPENAI_API_KEY) in .env, "
            "or pass a key to engine.llm.configure_model()."
        )
        return empty

    url = _chat_completions_url(base_url)
    deadline = time.monotonic() + max(5.0, float(time_budget_seconds))
    max_calls = max(1, int(max_calls))
    attempts = 0
    last_error = ""
    repair_note = ""
    last_output = ""

    while attempts < max_calls:
        remaining = deadline - time.monotonic()
        if remaining <= 3:
            last_error = last_error or "The model time budget was exhausted before a reply arrived."
            break

        payload = _build_payload(messages, repair_note, last_output)
        attempts += 1
        started = time.monotonic()

        try:
            response = _post_json(url, api_key, payload, timeout=min(90.0, remaining))
        except urllib.error.HTTPError as error:
            detail = _read_error_body(error)
            last_error = f"HTTP {error.code} from the model provider: {detail}"
            if _is_retryable(error.code) and attempts < max_calls and deadline - time.monotonic() > 5:
                time.sleep(min(2.0, max(0.0, deadline - time.monotonic() - 3)))
                continue
            break
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            last_error = f"Could not reach the model provider: {error}"
            if attempts < max_calls and deadline - time.monotonic() > 5:
                time.sleep(min(2.0, max(0.0, deadline - time.monotonic() - 3)))
                continue
            break
        except ValueError as error:
            last_error = f"The model provider returned a response that is not JSON: {error}"
            break

        content, reported_model, usage = _read_response(response)
        if content is None:
            last_error = "The model provider response did not contain an assistant message."
            break

        trace.record_call(
            model=reported_model or model,
            area=area,
            input_text=_input_text(payload),
            output_text=content,
            input_tokens=usage["input_tokens"],
            output_tokens=usage["output_tokens"],
            total_tokens=usage["total_tokens"],
            usage_source=usage["usage_source"],
            duration_seconds=time.monotonic() - started,
        )

        parsed, parse_error = _parse_model_json(content)
        if parsed is not None:
            result = empty.copy()
            result.update(
                {
                    "facts": parsed.get("facts") or [],
                    "message_assessments": parsed.get("message_assessments") or [],
                    "conflicts": parsed.get("conflicts") or [],
                    "model": reported_model or model,
                    "model_error": None,
                    "calls": attempts,
                }
            )
            return result

        last_output = content
        last_error = f"The model reply was not valid extraction JSON: {parse_error}"
        repair_note = (
            "Your previous reply could not be parsed. Return only the JSON object described in the "
            "instructions, with no markdown fences or commentary."
        )

    result = empty.copy()
    result["model_error"] = last_error or "The model did not return a usable reply."
    result["calls"] = attempts
    return result


# ---------------------------------------------------------------------------
# Provider transport (replaceable in tests)
# ---------------------------------------------------------------------------


def _post_json(url, api_key, payload, timeout=60.0) -> dict:
    """POST a JSON payload and return the parsed JSON response."""
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            # Some providers (Groq via Cloudflare) reject Python's default User-Agent with 403.
            "User-Agent": "flood-relief-planner/1.0",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8", errors="replace")
    return json.loads(raw)


def _read_error_body(error) -> str:
    try:
        body = error.read().decode("utf-8", errors="replace")
    except Exception:  # pragma: no cover - defensive, the body may be gone
        return "no error body"
    body = " ".join(body.split())
    return body[:400] or "no error body"


def _read_response(response):
    """Return ``(content, model, usage)`` from a chat-completions response."""
    if not isinstance(response, dict):
        return None, "", _usage_from(None)

    reported_model = str(response.get("model") or "")
    choices = response.get("choices") or []
    if not choices:
        return None, reported_model, _usage_from(response.get("usage"))

    message = choices[0].get("message") or {}
    content = message.get("content")

    # Some providers return content as a list of parts.
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict):
                parts.append(str(part.get("text") or ""))
            elif part is not None:
                parts.append(str(part))
        content = "".join(parts)

    if content is None and choices[0].get("text") is not None:
        content = choices[0].get("text")

    return (str(content) if content is not None else None), reported_model, _usage_from(response.get("usage"))


def _usage_from(usage) -> dict:
    """Read token counts exactly as the provider reports them."""
    if not isinstance(usage, dict):
        return {"input_tokens": 0, "output_tokens": 0, "total_tokens": None, "usage_source": "not_reported"}

    input_tokens = usage.get("prompt_tokens")
    if input_tokens is None:
        input_tokens = usage.get("input_tokens")
    output_tokens = usage.get("completion_tokens")
    if output_tokens is None:
        output_tokens = usage.get("output_tokens")
    total_tokens = usage.get("total_tokens")

    if input_tokens is None and output_tokens is None and total_tokens is None:
        return {"input_tokens": 0, "output_tokens": 0, "total_tokens": None, "usage_source": "not_reported"}

    return {
        "input_tokens": input_tokens or 0,
        "output_tokens": output_tokens or 0,
        "total_tokens": total_tokens,
        "usage_source": "provider",
    }


# ---------------------------------------------------------------------------
# Prompt building and parsing
# ---------------------------------------------------------------------------


def _build_payload(messages, repair_note="", last_output=""):
    system_prompt = SYSTEM_PROMPT.format(schema=describe_schema())
    user_payload = {
        "messages": [
            {
                "id": message.get("id"),
                "sender": message.get("sender") or "",
                "date": message.get("date") or "",
                "content": _limit_text(message.get("content") or "", 6000),
            }
            for message in messages
        ]
    }
    user_text = json.dumps(user_payload, ensure_ascii=False, indent=2)
    if repair_note:
        user_text += (
            "\n\nPrevious reply (invalid JSON, do not repeat it):\n"
            + _limit_text(last_output, 2000)
            + "\n\n"
            + repair_note
        )
    return {
        "model": _resolve_config()[1],
        "temperature": 0,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ],
    }


def _input_text(payload) -> str:
    """The exact message input recorded in the trace."""
    return json.dumps(payload.get("messages", []), ensure_ascii=False)


def _parse_model_json(content):
    """Parse a JSON object from model output; return ``(object, error)``."""
    text = (content or "").strip()
    if not text:
        return None, "empty reply"

    if text.startswith("```"):
        lines = text.split("\n")
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    candidate = _first_json_object(text)
    if candidate is None:
        return None, "no JSON object found"

    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError as error:
        return None, str(error)

    if isinstance(parsed, list):
        parsed = {"facts": parsed}
    if not isinstance(parsed, dict):
        return None, "JSON reply is not an object"
    if not isinstance(parsed.get("facts"), list):
        return None, "JSON reply has no 'facts' list"

    for key in ("message_assessments", "conflicts"):
        if parsed.get(key) is None:
            parsed[key] = []
        elif not isinstance(parsed[key], list):
            parsed[key] = []

    return parsed, None


def _first_json_object(text):
    """Return the first complete JSON object in text, respecting strings."""
    start = text.find("{")
    if start == -1:
        return None

    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        character = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
        elif character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return None


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def _resolve_config():
    _load_dotenv_once()
    api_key = (
        _config.get("api_key")
        or os.environ.get("LLM_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or ""
    )
    model = (
        _config.get("model")
        or os.environ.get("LLM_MODEL")
        or os.environ.get("OPENAI_MODEL")
        or DEFAULT_MODEL
    )
    base_url = (
        _config.get("base_url")
        or os.environ.get("LLM_BASE_URL")
        or os.environ.get("OPENAI_BASE_URL")
        or DEFAULT_BASE_URL
    )
    return str(api_key).strip(), str(model).strip(), str(base_url).strip()


def _api_key_source() -> str:
    if _config.get("api_key"):
        return "configure_model"
    if os.environ.get("LLM_API_KEY"):
        return "LLM_API_KEY"
    if os.environ.get("OPENAI_API_KEY"):
        return "OPENAI_API_KEY"
    return "none"


def _chat_completions_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def _load_dotenv_once() -> None:
    """Load a project .env when python-dotenv is installed (optional)."""
    global _dotenv_loaded
    if _dotenv_loaded:
        return
    _dotenv_loaded = True
    try:
        from dotenv import load_dotenv  # type: ignore

        env_path = Path(__file__).resolve().parent.parent / ".env"
        if env_path.exists():
            load_dotenv(env_path, override=False)
    except Exception:
        # python-dotenv is optional; environment variables still work.
        return


def _limit_text(text: str, limit: int) -> str:
    text = str(text)
    if len(text) <= limit:
        return text
    return text[:limit] + "... [truncated]"


def _is_retryable(status_code: int) -> bool:
    return status_code in (408, 409, 425, 429) or status_code >= 500
