"""
Flood Relief Command Center - Streamlit frontend.

What this file does
-------------------
Builds the complete user interface described in FRONTEND.md:

    1. Dashboard Overview
    2. Six Operational Areas (Shelter, Food, Transport, Medical, Budget, Shifts)
    3. Message Management
    4. AI Execution Trace
    5. Rejected Messages and Conflicts
    6. File Operations (initial run, updates, downloads)

What this file deliberately does NOT do
---------------------------------------
No relief arithmetic, no constraint validation, no fact extraction. Every
number, plan, violation and model call shown here is read from the state
dictionary that the backend returns through the two shared functions in
CONTRACTS.md section 6:

    run_initial(messages_path) -> state
    process_update(new_messages, state) -> state

If those functions are missing or raise an exception, the UI shows the
problem and keeps running instead of crashing.

Why the imports are defensive
-----------------------------
This branch is built in parallel with the backend branch, so engine/
pipeline.py and engine/reader.py may still be empty. The try/except blocks
below let the app start anyway and report exactly which function is missing.
"""

import json
import os
import time
from collections import Counter

import pandas as pd
import streamlit as st

# Page config must be the first Streamlit command in the script.
st.set_page_config(page_title="Flood Relief Command Center", layout="wide")

# A small theme layer keeps the existing Streamlit interface readable and
# consistent without changing its components or backend behavior.
st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,600&family=Hanken+Grotesk:wght@400;600&display=swap');
    :root { color-scheme: dark; --foam:#f4fffc; --mute:#c3dfdf; --silt:#ffd166; --coral:#ff6b57; --reed:#4ee3a1; }
    html, body, .stApp, [data-testid="stAppViewContainer"] {
        font-family: "Hanken Grotesk", system-ui, sans-serif;
        color: var(--foam);
    }
    .stApp {
        background: radial-gradient(120% 80% at 50% -10%, #13677a, #0a2f3b 45%, #03121a);
        background-attachment: fixed;
    }
    [data-testid="stAppViewContainer"] { background: transparent; }
    [data-testid="stHeader"] { background: rgba(4, 22, 28, 0.8); backdrop-filter: blur(10px); }
    [data-testid="stSidebar"] { background: #04161c; border-right: 1px solid rgba(255,255,255,.08); }
    .main .block-container { max-width: 1280px; padding-top: 2rem; padding-bottom: 4rem; }
    h1, h2, h3 { font-family: Fraunces, Georgia, serif; font-weight: 600; color: var(--foam); line-height: 1.1; }
    h1 { font-size: clamp(2.2rem, 5vw, 3.6rem); }
    h2 { margin-top: 1.8rem; }
    [data-testid="stCaptionContainer"] { color: var(--mute); }
    [data-testid="stMetric"] {
        background: #04202b;
        border: 1px solid #3f8795;
        border-bottom: 4px solid #13677a;
        border-radius: 16px;
        padding: 1rem 1.1rem;
        box-shadow: 0 12px 30px rgba(0,0,0,.35);
    }
    [data-testid="stMetricLabel"] { color: var(--mute); }
    [data-testid="stMetricValue"] { font-family: Fraunces, Georgia, serif; color: var(--foam); }
    [data-testid="stExpander"] details {
        background: linear-gradient(160deg, #134c5a, #0b3441);
        border: 1px solid #3f8795;
        border-radius: 16px;
    }
    [data-testid="stDataFrame"] { border: 1px solid #3f8795; border-radius: 14px; overflow: hidden; }
    [data-testid="stAlert"] { border-radius: 14px; }
    .stButton > button, [data-testid="stDownloadButton"] button {
        border: 1px solid rgba(255,255,255,.25);
        border-radius: 99px;
        min-height: 2.8rem;
        padding: 0 1.6rem;
        font-weight: 600;
        transition: transform .15s;
    }
    .stButton > button:active { transform: scale(.95); }
    .stButton > button[kind="primary"] { background: var(--silt); border-color: var(--silt); color: #2a1d05; }
    .stButton > button:hover, [data-testid="stDownloadButton"] button:hover { border-color: var(--foam); color: var(--foam); }
    .stButton > button[kind="primary"]:hover { color: #2a1d05; filter: brightness(1.08); }
    input, textarea, [data-baseweb="select"] > div {
        background-color: #04202b !important;
        border-color: #5aa0ad !important;
        border-radius: 14px !important;
    }
    :focus-visible { outline: 3px solid var(--foam) !important; outline-offset: 2px; }
    hr { border-color: rgba(255,255,255,.12); }
    a { color: var(--silt) !important; }
    @media (max-width: 700px) {
        .main .block-container { padding: 1.2rem 1rem 2rem; }
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# ---------------------------------------------------------------------------
# Backend integration (defensive - see module docstring)
# ---------------------------------------------------------------------------

try:
    from engine import pipeline as backend_pipeline
except Exception as exc:  # missing package, broken syntax inside engine/, etc.
    backend_pipeline = None
    BACKEND_IMPORT_ERROR = f"{type(exc).__name__}: {exc}"
else:
    BACKEND_IMPORT_ERROR = ""

try:
    # Only used to detect messages that were appended to the messages file
    # after the initial run. Reading files is the backend reader's job, so
    # we call the contract function instead of re-implementing it here.
    from engine.reader import read_messages
except Exception:
    read_messages = None


def get_backend_function(name):
    """Return one public function from engine.pipeline plus an error reason.

    Returns (function, "") when available, or (None, reason) when the
    backend has not implemented it yet. Used everywhere so a missing or
    broken backend produces a clear message instead of a traceback.
    """
    if backend_pipeline is None:
        return None, f"Could not import engine.pipeline ({BACKEND_IMPORT_ERROR})"
    function = getattr(backend_pipeline, name, None)
    if not callable(function):
        return None, f"engine.pipeline does not provide {name}() yet."
    return function, ""


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_MESSAGES_PATH = "data/messages.txt"

# The six operational areas of the plan, in display order (ARCHITECTURE.md).
AREA_SECTIONS = [
    ("shelter", "Shelter"),
    ("food", "Food"),
    ("transport", "Transport"),
    ("medical", "Medical"),
    ("budget", "Budget"),
    ("shifts", "Volunteer Shifts"),
]

# Keys that can hold validation problems. The contract fixes the six area
# names but not where the validator stores its results, so both a top-level
# list on the state and a per-area list inside the plan are tolerated.
VIOLATION_KEYS = ("violations", "validation_errors", "constraint_violations", "validation")
WARNING_KEYS = ("warnings", "alerts", "issues", "conflicts")

# Display order for message and fact statuses. Unknown statuses still show,
# they are simply appended after these in alphabetical order.
STATUS_ORDER = ["accepted", "outdated", "irrelevant", "rejected", "pending"]

# Candidate field names for the two headline numbers on the overview.
# The backend is free to name them differently; we read whichever exists
# and never calculate these figures ourselves.
FAMILY_KEYS = ("total_families", "displaced_families", "sheltered_families", "families", "family_count")
PEOPLE_KEYS = ("total_people", "displaced_people", "total_persons", "persons", "people", "total_population", "population")


# ---------------------------------------------------------------------------
# Session state
# ---------------------------------------------------------------------------

if "plan_state" not in st.session_state:
    st.session_state.plan_state = None
if "message_queue" not in st.session_state:
    st.session_state.message_queue = []
if "ui_message_counter" not in st.session_state:
    st.session_state.ui_message_counter = 0
if "last_action" not in st.session_state:
    st.session_state.last_action = ""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def as_text(value):
    """Convert any backend value (str, dict, list, number) to display text."""
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    try:
        return json.dumps(value, indent=2, ensure_ascii=False, default=str)
    except Exception:
        return str(value)


def truncate(text, limit=120):
    """Shorten text for table cells; full text stays available in details."""
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def humanize(key):
    """Turn backend field names into readable labels: total_families -> Total Families."""
    return str(key).replace("_", " ").title()


def to_number(value):
    """Extract a number from a backend value, or None. Never guesses."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, dict):
        # {"value": 120, "unit": "families"} style facts.
        return to_number(value.get("value"))
    if isinstance(value, str):
        try:
            return float(value.replace(",", "").strip())
        except ValueError:
            return None
    return None


def format_value(value):
    """Format a single backend value for a metric or caption."""
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, dict) and "value" in value:
        text = format_value(value.get("value"))
        unit = value.get("unit")
        return f"{text} {unit}".strip() if unit else str(text)
    return str(value)


def first_of(mapping, keys):
    """Return the first non-empty value among candidate keys, or None.

    The exact key names for rejected messages and conflicts are not fixed
    by CONTRACTS.md, so the UI accepts the common spellings and falls back
    to showing the raw record when none match.
    """
    for key in keys:
        value = mapping.get(key)
        if value not in (None, "", [], {}):
            return value
    return None


def render_metrics(pairs):
    """Render (label, value) pairs as rows of Streamlit metrics, 4 per row."""
    if not pairs:
        return
    for start in range(0, len(pairs), 4):
        columns = st.columns(4)
        for column, (label, value) in zip(columns, pairs[start:start + 4]):
            column.metric(label, value)


# ---------------------------------------------------------------------------
# State readers - all of these only READ what the backend produced
# ---------------------------------------------------------------------------

def get_plan(state):
    plan = state.get("plan") if isinstance(state, dict) else None
    return plan if isinstance(plan, dict) else {}


def collect_violations(state):
    """Gather constraint violations from anywhere the backend may store them.

    Found items get their area tagged when they came from inside a plan
    area, so the display can always say which area broke which rule.
    """
    if not isinstance(state, dict):
        return []
    found = []
    for key in VIOLATION_KEYS:
        value = state.get(key)
        if isinstance(value, list):
            found.extend(item for item in value if isinstance(item, dict))
    for area_key, area_data in get_plan(state).items():
        if not isinstance(area_data, dict):
            continue
        for key in VIOLATION_KEYS:
            value = area_data.get(key)
            if isinstance(value, list):
                for item in value:
                    if isinstance(item, dict):
                        tagged = dict(item)
                        tagged.setdefault("area", area_key)
                        found.append(tagged)
    return found


def area_has_alerts(area_data):
    """True when an area carries violations or warnings (used to auto-expand it)."""
    if not isinstance(area_data, dict):
        return False
    for key in VIOLATION_KEYS + WARNING_KEYS:
        value = area_data.get(key)
        if isinstance(value, list) and value:
            return True
        if value and not isinstance(value, list):
            return True
    return False


def overall_status(state):
    """Classify the plan from backend-reported data only.

    Returns (label, kind) where kind is one of: empty, ok, warn, bad.
    When no violations are visible we say "Plan generated" - we never
    claim the backend validated anything it did not report.
    """
    if not isinstance(state, dict):
        return "Not generated", "empty"
    if not any(isinstance(v, dict) and v for v in get_plan(state).values()):
        return "Not generated", "empty"
    violations = collect_violations(state)
    conflicts = state.get("unresolved_conflicts") or []
    if violations:
        return f"Issues found ({len(violations)})", "bad"
    if conflicts:
        return f"Review needed ({len(conflicts)})", "warn"
    return "Plan generated", "ok"


def find_total(state, candidate_keys):
    """Look up a headline number the backend already produced.

    Plan fields are checked first because the planner is the component
    that computes totals; accepted facts are the fallback (for example one
    fact per camp, which are summed for display). This function never
    derives a number on its own - if the backend did not produce one,
    the caller shows a dash.
    """
    if not isinstance(state, dict):
        return None, ""
    for area_key, area_data in get_plan(state).items():
        for key in candidate_keys:
            number = to_number(area_data.get(key))
            if number is not None:
                return number, f"Plan field plan.{area_key}.{key}"
    facts = state.get("facts") if isinstance(state.get("facts"), list) else []
    values = []
    for fact in facts:
        if not isinstance(fact, dict):
            continue
        if str(fact.get("status", "")).lower() != "accepted":
            continue
        if fact.get("fact_type") in candidate_keys:
            number = to_number(fact.get("value"))
            if number is not None:
                values.append(number)
    if not values:
        return None, ""
    if len(values) == 1:
        return values[0], "Accepted fact"
    return sum(values), f"Sum of {len(values)} accepted facts"


def processed_message_counts(state):
    """(messages marked processed, total messages). Statuses come from the backend."""
    messages = state.get("messages") if isinstance(state, dict) else None
    if not isinstance(messages, list):
        return 0, 0
    processed = 0
    for message in messages:
        if isinstance(message, dict) and str(message.get("status", "pending")).lower() != "pending":
            processed += 1
    return processed, len(messages)


def trace_summary(state):
    """(call count, token total or None, how many calls reported tokens).

    Tokens are only summed from values the provider actually reported;
    a call without token data is never counted as zero silently.
    """
    trace = state.get("trace") if isinstance(state, dict) else None
    if not isinstance(trace, list):
        return 0, None, 0
    total = 0
    reported = 0
    for entry in trace:
        if not isinstance(entry, dict):
            continue
        # The backend uses zero placeholders in the trace schema when a
        # provider omits usage. The usage_source flag distinguishes that case
        # from a genuine provider-reported zero.
        if entry.get("usage_source") == "not_reported":
            continue
        value = entry.get("total_tokens")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            total += value
            reported += 1
    return len(trace), (total if reported else None), reported


def ordered_statuses(counts):
    """Status labels in a stable display order, unknown ones appended."""
    known = [status for status in STATUS_ORDER if status in counts]
    unknown = sorted(status for status in counts if status not in STATUS_ORDER)
    return known + unknown


# ---------------------------------------------------------------------------
# Renderers
# ---------------------------------------------------------------------------

def render_overview(state):
    """Section 1 - Dashboard Overview (FRONTEND.md)."""
    st.header("Dashboard Overview")

    status_label, status_kind = overall_status(state)
    families, families_help = find_total(state, FAMILY_KEYS)
    people, people_help = find_total(state, PEOPLE_KEYS)
    processed, total_messages = processed_message_counts(state)
    calls, tokens, reported_calls = trace_summary(state)

    has_state = isinstance(state, dict)
    dash = "—"

    top = st.columns(3)
    top[0].metric(
        "Total displaced families",
        format_value(families) if has_state else dash,
        help=families_help or "Not reported by the backend yet.",
    )
    top[1].metric(
        "Total displaced people",
        format_value(people) if has_state else dash,
        help=people_help or "Not reported by the backend yet.",
    )
    top[2].metric("Overall plan status", status_label)

    bottom = st.columns(3)
    bottom[0].metric(
        "Messages processed",
        processed if has_state else dash,
        help=f"{processed} of {total_messages} loaded messages are marked processed by the backend.",
    )
    bottom[1].metric(
        "Model calls",
        calls if has_state else dash,
        help="Recorded in the AI execution trace.",
    )
    if not has_state:
        bottom[2].metric("Total tokens", dash)
    elif tokens is None and calls > 0:
        bottom[2].metric(
            "Total tokens",
            "Not reported",
            help=f"{calls} call(s) recorded, but none of them reported token counts.",
        )
    else:
        bottom[2].metric(
            "Total tokens",
            tokens if tokens is not None else 0,
            help=f"Provider-reported totals for {reported_calls} of {calls} call(s).",
        )

    # Colored status banner so problems are visible without scrolling.
    if status_kind == "bad":
        st.error(
            f"The backend reported {len(collect_violations(state))} constraint violation(s). "
            "Open the affected area sections below for the rule and reason."
        )
    elif status_kind == "warn":
        st.warning(
            f"The backend flagged {len(state.get('unresolved_conflicts') or [])} unresolved conflict(s) for review. "
            "They were not silently applied to the plan."
        )
    elif status_kind == "ok":
        st.success("The backend reported no constraint violations and no unresolved conflicts.")
    else:
        st.info("No plan has been generated yet. Use File Operations at the bottom of the page to run the initial plan.")


def render_violation(item):
    """One constraint violation: rule, reason and source messages."""
    if not isinstance(item, dict):
        st.error(str(item))
        return
    area = item.get("area")
    rule = first_of(item, ("rule", "constraint", "name")) or "Rule not stated"
    reason = first_of(item, ("reason", "message", "detail")) or ""
    sources = item.get("source_message_ids") or []
    title = f"{humanize(area)} — {rule}" if area else str(rule)
    st.error(f"**{title}**" + (f": {reason}" if reason else ""))
    if isinstance(sources, list) and sources:
        st.caption("Source messages: " + ", ".join(str(source) for source in sources))


def render_warning_item(item):
    """One warning (non-blocking problem) reported for an area."""
    if not isinstance(item, dict):
        st.warning(str(item))
        return
    area = item.get("area")
    rule = first_of(item, ("rule", "warning", "constraint", "name")) or "Warning"
    reason = first_of(item, ("reason", "message", "detail")) or ""
    title = f"{humanize(area)} — {rule}" if area else str(rule)
    st.warning(f"**{title}**" + (f": {reason}" if reason else ""))


def render_mapping(data, depth=0):
    """Render one plan area (or nested section) exactly as the backend sent it.

    Layout rules:
    - violations / warnings render first, as error and warning boxes
    - lists of records render as tables
    - nested dicts render as expandable sub-sections
    - short scalar values render as metrics, long text renders as captions
    Nothing here computes or re-validates a value.
    """
    if depth > 5:
        # Safety net against pathological nesting; show raw data instead.
        st.json(data)
        return

    scalar_pairs = []
    for key, value in data.items():
        if key in VIOLATION_KEYS:
            for item in value if isinstance(value, list) else []:
                render_violation(item)
            continue
        if key in WARNING_KEYS:
            if isinstance(value, list):
                for item in value:
                    render_warning_item(item)
            elif value:
                render_warning_item(value)
            continue

        if isinstance(value, dict):
            if not value:
                continue
            # {"value": ..., "unit": ...} reads better as one metric.
            if "value" in value and set(value.keys()) <= {"value", "unit", "source_message_ids"}:
                scalar_pairs.append((humanize(key), format_value(value)))
            else:
                with st.expander(humanize(key), expanded=False):
                    render_mapping(value, depth + 1)
            continue

        if isinstance(value, list):
            if not value:
                continue
            st.markdown(f"**{humanize(key)}**")
            if all(isinstance(entry, dict) for entry in value):
                st.dataframe(pd.DataFrame(value), width="stretch", hide_index=True)
            else:
                st.write(value)
            continue

        # Scalar value.
        if isinstance(value, str) and len(value) > 70:
            st.caption(f"**{humanize(key)}:** {value}")
        else:
            scalar_pairs.append((humanize(key), format_value(value)))

    render_metrics(scalar_pairs)


def render_areas(state):
    """Section 2 - the six expandable operational areas (FRONTEND.md)."""
    st.header("Operational Areas")
    st.caption(
        "Every value below was produced by the backend. Expand a section to inspect "
        "calculations, allocations, constraints and warnings. Areas with violations open automatically."
    )
    plan = get_plan(state)
    if not plan:
        st.info("No plan data yet. Generate an initial plan in File Operations.")
        return

    for area_key, area_title in AREA_SECTIONS:
        area_data = plan.get(area_key)
        if not isinstance(area_data, dict):
            area_data = {}
        with st.expander(area_title, expanded=area_has_alerts(area_data)):
            if not area_data:
                st.info(f"No {area_title} data has been generated yet.")
            else:
                render_mapping(area_data)


def message_rows(messages):
    """Table rows for message lists. Unknown extra fields are kept in details."""
    rows = []
    for message in messages:
        if isinstance(message, dict):
            rows.append({
                "ID": str(message.get("id", "")),
                "Status": str(message.get("status", "")),
                "Sender": str(message.get("sender", "") or "—"),
                "Date": str(message.get("date", message.get("timestamp", "")) or "—"),
                "Content": str(message.get("content", "")),
            })
        else:
            rows.append({"ID": "—", "Status": "—", "Sender": "—", "Date": "—", "Content": str(message)})
    return rows


def render_fact_ledger(state):
    """Fact ledger with status filter (accepted / outdated / irrelevant / rejected)."""
    st.subheader("Extracted fact ledger")
    facts = state.get("facts") if isinstance(state, dict) else None
    if not isinstance(facts, list) or not facts:
        st.caption("No facts have been extracted yet.")
        return

    counts = Counter(str(fact.get("status", "unknown")) for fact in facts if isinstance(fact, dict))
    status_options = ["All"] + ordered_statuses(counts)
    selected = st.selectbox("Show facts with status", status_options, key="fact_status_filter")

    visible = [
        fact for fact in facts
        if isinstance(fact, dict) and (selected == "All" or str(fact.get("status", "")) == selected)
    ]
    rows = []
    for fact in visible:
        value = fact.get("value")
        rows.append({
            "Area": str(fact.get("area", "")),
            "Fact": str(fact.get("fact_type", "")),
            "Value": truncate(as_text(value), 60) if not isinstance(value, (int, float)) else value,
            "Unit": str(fact.get("unit", "") or "—"),
            "Status": str(fact.get("status", "")),
            "Sources": ", ".join(str(source) for source in fact.get("source_message_ids", []) or []),
            "Reason": str(fact.get("reason", "") or "—"),
        })
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    st.caption("Reasons explain why each fact was accepted, superseded or rejected.")


def render_queue(state):
    """Queue of newly received messages waiting for an update run."""
    st.subheader("Newly received messages")
    queue = st.session_state.message_queue
    if not queue:
        st.caption("No new messages queued. Add them below or check the messages file in File Operations.")
    else:
        st.dataframe(pd.DataFrame(message_rows(queue)), width="stretch", hide_index=True)
        st.caption(f"{len(queue)} message(s) waiting to be processed.")


def render_messages(state):
    """Section 3 - Message Management (FRONTEND.md)."""
    st.header("Message Management")

    messages = state.get("messages") if isinstance(state, dict) else None
    if not isinstance(messages, list):
        messages = []

    # Status counters: accepted, outdated, irrelevant, rejected, pending...
    counts = Counter(str(message.get("status", "unknown")) for message in messages if isinstance(message, dict))
    if counts:
        statuses = ordered_statuses(counts)
        columns = st.columns(min(len(statuses), 5))
        for column, status in zip(columns, statuses[:5]):
            column.metric(status.title(), counts[status])
        if len(statuses) > 5:
            st.caption("Also present: " + ", ".join(f"{status} ({counts[status]})" for status in statuses[5:]))

    if messages:
        st.dataframe(pd.DataFrame(message_rows(messages)), width="stretch", hide_index=True)
        st.caption(f"{len(messages)} message(s) loaded from the backend state.")
    else:
        st.info("No messages loaded yet. Generate an initial plan in File Operations.")

    render_fact_ledger(state)
    render_queue(state)

    # Free-text input so updates can be demonstrated without editing the file.
    with st.expander("Add new messages to the update queue", expanded=False):
        st.caption(
            "Enter one message per line. The backend accepts English and Roman Urdu. "
            "Messages queued here are sent to process_update() in File Operations."
        )
        new_text = st.text_area("New messages", height=150, key="new_message_input")
        col_add, col_clear = st.columns(2)
        if col_add.button("Add to update queue", key="queue_add_button"):
            lines = [line.strip() for line in new_text.splitlines() if line.strip()]
            if not lines:
                st.warning("Type at least one message first.")
            else:
                for line in lines:
                    st.session_state.ui_message_counter += 1
                    st.session_state.message_queue.append({
                        "id": f"ui-{st.session_state.ui_message_counter:03d}",
                        "content": line,
                        "status": "pending",
                    })
                st.rerun()
        if col_clear.button("Clear queue", key="queue_clear_button"):
            st.session_state.message_queue = []
            st.rerun()


def trace_token_value(entry, key):
    """Show missing provider usage as unknown, never as a zero count."""
    if entry.get("usage_source") == "not_reported":
        return "Not reported"
    value = entry.get(key)
    return value if value is not None else "—"


def render_trace(state):
    """Section 4 - AI Execution Trace (FRONTEND.md)."""
    st.header("AI Execution Trace")
    trace = state.get("trace") if isinstance(state, dict) else None
    if not isinstance(trace, list) or not trace:
        st.info("No model calls have been recorded yet.")
        return

    calls, tokens, reported_calls = trace_summary(state)
    summary = st.columns(3)
    summary[0].metric("Model calls", calls)
    summary[1].metric(
        "Total tokens",
        tokens if tokens is not None else "Not reported",
        help=f"Provider-reported token counts for {reported_calls} of {calls} call(s).",
    )
    areas_used = sorted({str(entry.get("area", "")) for entry in trace if isinstance(entry, dict) and entry.get("area")})
    summary[2].metric("Areas covered", len(areas_used))
    if areas_used:
        st.caption("Areas: " + ", ".join(areas_used))

    rows = []
    for index, entry in enumerate(trace):
        if not isinstance(entry, dict):
            continue
        rows.append({
            "Call": entry.get("call_number", index + 1),
            "Model": str(entry.get("model", "—")),
            "Area": str(entry.get("area", "—")),
            "Input": truncate(as_text(entry.get("input", ""))),
            "Output": truncate(as_text(entry.get("output", ""))),
            "Input tokens": trace_token_value(entry, "input_tokens"),
            "Output tokens": trace_token_value(entry, "output_tokens"),
            "Total tokens": trace_token_value(entry, "total_tokens"),
        })
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    st.caption(
        "Token counts use provider-reported usage. Missing usage is shown as Not reported; "
        "nothing is estimated."
    )

    # Full input/output viewer for a single call.
    selectable = [index for index, entry in enumerate(trace) if isinstance(entry, dict)]
    if selectable:
        st.subheader("Call details")
        selected = st.selectbox(
            "Select a model call",
            selectable,
            format_func=lambda index: (
                f"Call {trace[index].get('call_number', index + 1)} — "
                f"{trace[index].get('model', 'unknown model')} ({trace[index].get('area', 'unknown area')})"
            ),
            key="trace_call_selector",
        )
        entry = trace[selected]
        st.markdown("**Input**")
        st.text(as_text(entry.get("input")) or "(empty)")
        st.markdown("**Output**")
        st.text(as_text(entry.get("output")) or "(empty)")


def render_rejection_item(item, state):
    """One rejected message: original text, rejected fact, rule and reason."""
    if not isinstance(item, dict):
        st.error(str(item))
        return

    # The record may hold the message text or only reference it by id.
    content = first_of(item, ("content", "message", "original_message"))
    if not content:
        message_id = item.get("message_id") or item.get("id")
        if message_id is not None:
            for message in (state.get("messages") or []):
                if isinstance(message, dict) and str(message.get("id")) == str(message_id):
                    content = message.get("content")
                    break

    rejected_fact = first_of(item, (
        "rejected_action", "rejected_fact", "proposed_action", "proposed_change",
        "action", "fact", "decision",
    ))
    rule = first_of(item, ("violated_rule", "rule_violated", "rule", "constraint"))
    reason = first_of(item, ("rejection_reason", "reason", "explanation", "detail"))
    sources = item.get("source_message_ids") or []
    shown = {"content", "message", "original_message", "message_id", "id",
             "rejected_action", "rejected_fact", "proposed_action", "proposed_change",
             "action", "fact", "decision", "violated_rule", "rule_violated", "rule",
             "constraint", "rejection_reason", "reason", "explanation", "detail",
             "source_message_ids"}

    with st.container(border=True):
        st.markdown("**Original message**")
        st.info(str(content) if content else "Message text is not stored with this record.")
        st.markdown(f"**Rejected action or fact:** {rejected_fact if rejected_fact else 'Not stated by the backend'}")
        st.markdown(f"**Violated rule:** {rule if rule else 'Not stated by the backend'}")
        st.markdown(f"**Reason:** {reason if reason else 'Not stated by the backend'}")
        if isinstance(sources, list) and sources:
            st.caption("Source messages: " + ", ".join(str(source) for source in sources))
        extra = {key: value for key, value in item.items() if key not in shown}
        if extra:
            with st.expander("Raw record"):
                st.json(extra)


def render_conflict_item(item):
    """One unresolved conflict flagged for human review."""
    if not isinstance(item, dict):
        st.warning(str(item))
        return

    area = item.get("area")
    fact = first_of(item, ("fact", "description", "conflict", "details", "information"))
    if not fact and item.get("fact_type") is not None:
        fact = f"{item.get('fact_type')} = {format_value(item.get('value'))} {item.get('unit') or ''}".strip()
    reason = first_of(item, ("reason", "explanation", "detail"))
    sources = item.get("source_message_ids") or []

    with st.container(border=True):
        st.markdown(f"**Area:** {humanize(area) if area else 'Not stated'}")
        if fact:
            st.markdown(f"**Conflicting information:** {fact}")
        st.markdown(f"**Reason flagged:** {reason if reason else 'Not stated by the backend'}")
        if isinstance(sources, list) and sources:
            st.caption("Source messages: " + ", ".join(str(source) for source in sources))
        st.caption("Flagged for review — not applied to the plan.")


def render_rejections(state):
    """Section 5 - Rejected Messages and Conflicts (FRONTEND.md)."""
    st.header("Rejected Messages and Conflicts")

    rejected = state.get("rejected_messages") if isinstance(state, dict) else None
    rejected = rejected if isinstance(rejected, list) else []
    conflicts = state.get("unresolved_conflicts") if isinstance(state, dict) else None
    conflicts = conflicts if isinstance(conflicts, list) else []

    st.subheader("Rejected messages")
    if not rejected:
        st.info("No rejected messages recorded.")
    for item in rejected:
        render_rejection_item(item, state if isinstance(state, dict) else {})

    st.subheader("Unresolved conflicts")
    if not conflicts:
        st.info("No unresolved conflicts recorded.")
    for item in conflicts:
        render_conflict_item(item)


def render_file_operations(state):
    """Section 6 - File Operations (FRONTEND.md): run, update, download."""
    st.header("File Operations")
    st.caption(
        "One consistent entry point for processing messages. The initial run is limited to "
        "120 seconds; each update is limited to 5 model calls and 60 seconds (enforced by the backend)."
    )

    run_function, run_error = get_backend_function("run_initial")
    update_function, update_error = get_backend_function("process_update")

    if run_function is None or update_function is None:
        reasons = " | ".join(reason for reason in (run_error, update_error) if reason)
        st.warning(f"Backend not ready: {reasons}")

    st.text_input("Messages file", value=DEFAULT_MESSAGES_PATH, key="messages_path_input")
    messages_path = st.session_state.messages_path_input

    queue = st.session_state.message_queue
    button_run, button_check, button_update = st.columns(3)
    generate_clicked = button_run.button(
        "Generate initial plan", type="primary", width="stretch",
        disabled=run_function is None,
    )
    check_clicked = button_check.button(
        "Check file for new messages", width="stretch",
        disabled=(read_messages is None or not isinstance(state, dict)),
    )
    update_clicked = button_update.button(
        "Process queued messages", width="stretch",
        disabled=(update_function is None or not isinstance(state, dict) or not queue),
    )
    if read_messages is None:
        st.caption("File checking needs engine.reader.read_messages(). Until it exists, paste new messages in Message Management instead.")

    if generate_clicked:
        if run_function is None:
            st.error(run_error)
        elif not os.path.isfile(messages_path):
            st.error(f"Messages file not found: {messages_path}")
        else:
            try:
                with st.spinner(f"Reading {messages_path} and building the plan (limit 120 seconds)..."):
                    started_at = time.time()
                    new_state = run_function(messages_path)
                    elapsed = time.time() - started_at
            except Exception as exc:
                # A backend or model failure must never crash the UI.
                st.error(f"Initial run failed: {type(exc).__name__}: {exc}")
            else:
                if not isinstance(new_state, dict):
                    st.error(f"run_initial() must return a state dictionary, got {type(new_state).__name__}.")
                else:
                    st.session_state.plan_state = new_state
                    st.session_state.message_queue = []
                    st.session_state.last_action = f"Initial plan generated in {elapsed:.1f} seconds."
                    st.rerun()

    if check_clicked:
        if read_messages is None:
            st.warning("engine.reader.read_messages() is not available yet.")
        else:
            try:
                file_messages = read_messages(messages_path)
            except Exception as exc:
                st.error(f"Could not read {messages_path}: {type(exc).__name__}: {exc}")
            else:
                known_ids = {
                    str(message.get("id")) for message in (state.get("messages") or [])
                    if isinstance(message, dict)
                }
                queued_ids = {str(message.get("id")) for message in queue if isinstance(message, dict)}
                added = 0
                for message in file_messages if isinstance(file_messages, list) else []:
                    if not isinstance(message, dict):
                        continue
                    message_id = str(message.get("id"))
                    if message_id in known_ids or message_id in queued_ids:
                        continue
                    if not message.get("status"):
                        message = dict(message, status="pending")
                    queue.append(message)
                    added += 1
                if added:
                    st.session_state.last_action = f"Found {added} new message(s) in {messages_path}."
                    st.rerun()
                else:
                    st.info(f"No new messages found in {messages_path}.")

    if update_clicked:
        if update_function is None:
            st.error(update_error)
        elif not queue:
            st.info("The update queue is empty.")
        else:
            new_messages = [dict(message) for message in queue]
            try:
                with st.spinner("Processing update (limits: 5 model calls, 60 seconds)..."):
                    started_at = time.time()
                    updated_state = update_function(new_messages, state)
                    elapsed = time.time() - started_at
            except Exception as exc:
                st.error(f"Update failed: {type(exc).__name__}: {exc}")
            else:
                if not isinstance(updated_state, dict):
                    st.error(f"process_update() must return a state dictionary, got {type(updated_state).__name__}.")
                else:
                    st.session_state.plan_state = updated_state
                    st.session_state.message_queue = []
                    st.session_state.last_action = f"Update processed in {elapsed:.1f} seconds."
                    st.rerun()

    # Queue preview so the operator sees what will be sent.
    st.markdown("**Update queue**")
    if queue:
        st.dataframe(pd.DataFrame(message_rows(queue)), width="stretch", hide_index=True)
        st.caption(f"{len(queue)} message(s) waiting.")
    else:
        st.caption("Queue is empty.")

    # Downloads: the actual backend results, serialized as JSON.
    st.markdown("**Downloads**")
    download_plan, download_trace = st.columns(2)
    has_state = isinstance(state, dict)
    plan_json = json.dumps(get_plan(state), indent=2, ensure_ascii=False, default=str) if has_state else ""
    trace_json = json.dumps(state.get("trace") or [], indent=2, ensure_ascii=False, default=str) if has_state else ""
    download_plan.download_button(
        "Download final plan (JSON)", data=plan_json,
        file_name="relief_plan.json", mime="application/json",
        disabled=not has_state, width="stretch",
    )
    download_trace.download_button(
        "Download full trace (JSON)", data=trace_json,
        file_name="model_trace.json", mime="application/json",
        disabled=not has_state, width="stretch",
    )
    if not has_state:
        st.caption("Downloads become available once a plan has been generated.")


def render_sidebar():
    """Sidebar: quick status, jump links, optional session API key."""
    with st.sidebar:
        st.markdown("## Command Center")
        state = st.session_state.plan_state
        if isinstance(state, dict):
            calls, _, _ = trace_summary(state)
            st.success(f"Plan state loaded — {calls} model call(s) recorded")
        else:
            st.warning("No plan loaded yet.")

        st.markdown(
            "**Jump to**\n"
            "- [Dashboard Overview](#dashboard-overview)\n"
            "- [Operational Areas](#operational-areas)\n"
            "- [Message Management](#message-management)\n"
            "- [AI Execution Trace](#ai-execution-trace)\n"
            "- [Rejected Messages and Conflicts](#rejected-messages-and-conflicts)\n"
            "- [File Operations](#file-operations)"
        )

        st.divider()
        with st.expander("Model API key (optional)"):
            st.text_input(
                "API key",
                type="password",
                key="api_key_input",
                help="Exported as OPENAI_API_KEY for this session so you can use your own key. "
                     "Leave empty to use the credentials configured in .env.",
            )
            if st.session_state.get("api_key_input"):
                os.environ["OPENAI_API_KEY"] = st.session_state.api_key_input
                st.caption("Key exported as OPENAI_API_KEY for this session.")


def main():
    """Entry point: sidebar first, then the six required sections in order."""
    render_sidebar()

    st.title("Flood Relief Command Center")
    st.caption(
        "HackShpere 2026 — AI-assisted flood relief planning and supply distribution. "
        "Every figure shown comes from the processing engine in engine/."
    )

    # One clear warning if the backend contract is not in place yet.
    run_function, run_error = get_backend_function("run_initial")
    update_function, update_error = get_backend_function("process_update")
    if run_function is None or update_function is None:
        reasons = " | ".join(reason for reason in (run_error, update_error) if reason)
        st.warning(f"Backend not ready: {reasons}")

    if st.session_state.last_action:
        st.caption(f"Last action: {st.session_state.last_action}")

    state = st.session_state.plan_state
    render_overview(state)
    render_areas(state)
    render_messages(state)
    render_trace(state)
    render_rejections(state)
    render_file_operations(state)


main()
