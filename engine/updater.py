"""Incremental update processing.

Only new messages are sent to the model.  Facts from earlier messages are
kept, re-resolved against the new information, and only affected plans are
recalculated.  An update that would break a hard constraint has its proposed
facts rejected with the specific rule and reason.
"""

from __future__ import annotations

import copy
import time

from . import facts as ledger
from . import llm, planner, reader, trace, validator

MAX_UPDATE_CALLS = 5
UPDATE_TIME_LIMIT_SECONDS = 60

# Which plans must be recalculated when an area changes.  A budget change can
# include a unit price, which every costed area consumes, so it is conservative.
DEPENDENCIES = {
    "shelter": {"food", "shifts", "transport"},
    "food": {"transport", "budget"},
    "medical": {"transport", "budget", "shifts"},
    "transport": {"budget"},
    "budget": {"shelter", "food", "transport", "medical"},
    "shifts": {"budget"},
}

# Only these constraint breaches can be fixed by rejecting the new proposal.
REJECTABLE_RULES = {
    "budget_exceeded",
    "restricted_budget_exceeded",
    "category_limit_exceeded",
    "shelter_capacity_exceeded",
    "shelter_separation_shortfall",
    "insufficient_vehicles",
    "road_weight_limit_exceeded",
    "medical_staff_shortfall",
    "cold_chain_temperature_exceeded",
    "cold_chain_capacity_exceeded",
    "clinic_capacity_exceeded",
    "shift_hours_exceeded",
    "volunteer_hours_exceeded",
    "medical_coverage_shortfall",
    "volunteer_coverage_shortfall",
    "unstaffed_shifts",
}


def empty_state() -> dict:
    """A new state that follows the shared state contract exactly."""
    return {
        "messages": [],
        "facts": [],
        "plan": {
            "shelter": {},
            "food": {},
            "transport": {},
            "medical": {},
            "budget": {},
            "shifts": {},
        },
        "rejected_messages": [],
        "unresolved_conflicts": [],
        "trace": [],
    }


def process_update(new_messages, state) -> dict:
    """Process only newly received messages and return the updated state."""
    state = copy.deepcopy(state) if state else empty_state()
    _ensure_state_keys(state)

    # A state loaded from disk carries its trace; continue it instead of
    # starting a new one so the run keeps one sequential record.
    if not trace.get_trace() and state.get("trace"):
        trace.restore_trace(state["trace"])

    incoming = _coerce_messages(new_messages, state["messages"])
    if not incoming:
        state["trace"] = trace.get_trace()
        return state

    state["messages"].extend(incoming)

    started = time.monotonic()
    remaining = UPDATE_TIME_LIMIT_SECONDS - (time.monotonic() - started)
    extraction = llm.extract_facts(
        incoming,
        area="reading",
        max_calls=min(MAX_UPDATE_CALLS, 2),
        time_budget_seconds=max(5.0, remaining),
    )

    new_facts = apply_extraction(state, incoming, extraction)
    merged_facts, unresolved = ledger.resolve_facts(state["facts"])
    state["facts"] = merged_facts
    state["unresolved_conflicts"] = merge_conflicts(
        unresolved, extraction.get("conflicts"), state["facts"]
    )

    previous_plan = state.get("plan") or {}
    had_previous_plan = bool(previous_plan) and all(area in previous_plan for area in ledger.AREAS)
    previous_violations = _stored_violation_keys(previous_plan)

    changed_areas = {fact.get("area") for fact in new_facts if fact.get("area")}
    changed_areas |= _assessment_areas(state, incoming)
    affected = _with_dependents(changed_areas)

    rebuilt = planner.build_plan(state["facts"])
    current_plan = _merge_plan(previous_plan, rebuilt, affected)
    violations = validator.validate_plan(current_plan, state["facts"])

    if had_previous_plan:
        introduced = [
            violation
            for violation in violations
            if (violation.get("area"), violation.get("rule")) not in previous_violations
        ]
        rejected_any = _reject_offending_facts(state, incoming, introduced)
        if rejected_any:
            merged_facts, unresolved = ledger.resolve_facts(state["facts"])
            state["facts"] = merged_facts
            state["unresolved_conflicts"] = merge_conflicts(
                unresolved, extraction.get("conflicts"), state["facts"]
            )
            affected = _with_dependents(
                affected
                | {fact.get("area") for fact in state["facts"] if fact.get("status") == "rejected"}
            )
            rebuilt = planner.build_plan(state["facts"])
            current_plan = _merge_plan(previous_plan, rebuilt, affected)
            violations = validator.validate_plan(current_plan, state["facts"])

    state["plan"] = validator.attach_violations(current_plan, violations)
    ledger.finalise_messages(state["messages"], state["facts"], state["unresolved_conflicts"])
    state["trace"] = trace.get_trace()
    return state


# ---------------------------------------------------------------------------
# Shared extraction application (also used by pipeline.run_initial)
# ---------------------------------------------------------------------------


def apply_extraction(state, messages, extraction) -> list[dict]:
    """Attach assessments, validate extracted facts and extend the ledger."""
    assessments = {}
    for assessment in extraction.get("message_assessments") or []:
        if isinstance(assessment, dict) and assessment.get("message_id"):
            assessments[str(assessment["message_id"])] = assessment

    for message in messages:
        assessment = assessments.get(message.get("id"))
        if assessment:
            message["assessment"] = {
                "status": assessment.get("status") or "",
                "reason": assessment.get("reason") or "",
                "areas": _clean_areas(assessment.get("areas")),
                "authority": attr_lower(assessment.get("authority")),
            }
            message["areas"] = _clean_areas(assessment.get("areas"))

    model_error = extraction.get("model_error")
    if model_error:
        _record_model_failure(state, messages, model_error)
        return []

    _record_assessment_rejections(state, messages, assessments)

    new_facts, rejections = ledger.normalise_extracted_facts(
        extraction.get("facts") or [],
        messages,
        start_sequence=_next_sequence(state["facts"]),
    )
    _enrich_rejections(rejections, messages)
    state["rejected_messages"].extend(rejections)
    state["facts"].extend(new_facts)
    return new_facts


def merge_conflicts(resolved_conflicts, model_conflicts, facts) -> list[dict]:
    """Combine Python-resolved conflicts with conflicts the model reported."""
    merged = list(resolved_conflicts or [])
    known_keys = {
        (entry.get("area"), entry.get("fact_type"), entry.get("subject") or "")
        for entry in merged
    }
    accepted_keys = {
        (fact.get("area"), fact.get("fact_type"), fact.get("subject") or "")
        for fact in facts or []
        if fact.get("status") == "accepted"
    }

    for entry in model_conflicts or []:
        if not isinstance(entry, dict):
            continue
        area = _normalise_area(entry.get("area"))
        fact_type = str(entry.get("fact_type") or "").strip().lower()
        subject = str(entry.get("subject") or "").strip()
        key = (area, fact_type, subject)
        if key in known_keys or key in accepted_keys:
            continue

        sources = entry.get("source_message_ids")
        if isinstance(sources, str):
            sources = [sources]
        merged.append(
            {
                "area": area or "",
                "fact_type": fact_type,
                "subject": subject,
                "rule": "model_reported_conflict",
                "reason": str(entry.get("reason") or "The model reported a conflict."),
                "source_message_ids": [str(source) for source in (sources or [])],
                "candidates": [],
            }
        )
        known_keys.add(key)

    return merged


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _coerce_messages(new_messages, existing_messages) -> list[dict]:
    if new_messages is None:
        return []
    if isinstance(new_messages, (str, dict)):
        new_messages = [new_messages]

    existing_ids = {message.get("id") for message in existing_messages}
    existing_content = {" ".join(str(message.get("content", "")).split()) for message in existing_messages}

    coerced = []
    for item in new_messages:
        if isinstance(item, str):
            messages = reader.messages_from_texts(
                [item], existing_messages=list(existing_messages) + coerced
            )
            for message in messages:
                existing_ids.add(message["id"])
                existing_content.add(" ".join(str(message.get("content", "")).split()))
            coerced.extend(messages)
            continue

        message = reader.ensure_message(item, existing_messages=existing_messages)
        if not message.get("content"):
            continue
        if message["id"] in existing_ids:
            continue
        if " ".join(message["content"].split()) in existing_content:
            continue
        existing_ids.add(message["id"])
        existing_content.add(" ".join(message["content"].split()))
        coerced.append(message)

    return coerced


def _ensure_state_keys(state) -> None:
    blank = empty_state()
    for key, value in blank.items():
        if key not in state or state[key] is None:
            state[key] = copy.deepcopy(value)
    if not isinstance(state.get("plan"), dict):
        state["plan"] = copy.deepcopy(blank["plan"])
    for area in ledger.AREAS:
        state["plan"].setdefault(area, {})


def _next_sequence(facts) -> int:
    sequences = [int(fact.get("sequence") or 0) for fact in facts or []]
    return (max(sequences) if sequences else 0) + 1


def _clean_areas(areas) -> list[str]:
    if not isinstance(areas, list):
        return []
    cleaned = []
    for area in areas:
        normalised = _normalise_area(area)
        if normalised and normalised not in cleaned:
            cleaned.append(normalised)
    return cleaned


def _normalise_area(value):
    if value is None:
        return None
    text_value = str(value).strip().lower().replace("-", "_")
    if text_value in ledger.AREAS:
        return text_value
    return ledger.AREA_ALIASES.get(text_value)


def attr_lower(value) -> str:
    text_value = str(value or "").strip().lower()
    return text_value if text_value in ledger.AUTHORITY_RANK else "unknown"


def _assessment_areas(state, messages) -> set[str]:
    areas: set[str] = set()
    for message in messages:
        for area in message.get("areas") or []:
            if area in ledger.AREAS:
                areas.add(area)
    return areas


def _stored_violation_keys(plan) -> set[tuple]:
    keys = set()
    for area in ledger.AREAS:
        area_plan = (plan or {}).get(area) or {}
        for violation in area_plan.get("violations") or []:
            keys.add((violation.get("area"), violation.get("rule")))
    return keys


def _with_dependents(areas) -> set[str]:
    result = {area for area in areas if area in ledger.AREAS}
    pending = list(result)
    while pending:
        current = pending.pop()
        for dependent in DEPENDENCIES.get(current, set()):
            if dependent not in result:
                result.add(dependent)
                pending.append(dependent)
    return result


def _merge_plan(previous_plan, rebuilt_plan, affected) -> dict:
    merged = copy.deepcopy(previous_plan) if previous_plan else {}
    for area in ledger.AREAS:
        existing = merged.get(area)
        if not existing or area in affected:
            merged[area] = copy.deepcopy(rebuilt_plan.get(area) or {})
    return merged


def _reject_offending_facts(state, incoming, introduced_violations) -> bool:
    """Reject new facts that introduced a hard violation; return True if any."""
    incoming_ids = {message.get("id") for message in incoming}
    rejected_any = False

    for violation in introduced_violations:
        if violation.get("severity") != "error":
            continue
        if violation.get("rule") not in REJECTABLE_RULES:
            continue

        violation_sources = set(violation.get("source_message_ids") or [])
        culprits = [
            fact
            for fact in state["facts"]
            if fact.get("status") == "accepted"
            and set(fact.get("source_message_ids") or []) & incoming_ids
            and (
                fact.get("area") == violation.get("area")
                or set(fact.get("source_message_ids") or []) & violation_sources
            )
        ]
        if not culprits:
            continue

        reason = (
            f"Rejected because it would break the {violation.get('rule')} constraint: "
            f"{violation.get('reason')}"
        )
        for fact in culprits:
            fact["status"] = "rejected"
            fact["reason"] = reason
            rejected_any = True

        offending_messages = sorted(
            {source for fact in culprits for source in fact.get("source_message_ids") or []} & incoming_ids
        )
        for message_id in offending_messages:
            message = next((item for item in incoming if item.get("id") == message_id), None)
            state["rejected_messages"].append(
                {
                    "message_id": message_id,
                    "content": (message or {}).get("content", ""),
                    "action": f"proposed {violation.get('area')} change",
                    "area": violation.get("area", ""),
                    "rule": violation.get("rule", ""),
                    "reason": reason,
                    "source_message_ids": [message_id],
                }
            )
        # One violation is enough per pass; later facts are re-validated below.
        break

    return rejected_any


def _record_model_failure(state, messages, model_error) -> None:
    for message in messages:
        message["assessment"] = {"status": "rejected", "reason": model_error, "areas": []}
    state["rejected_messages"].append(
        {
            "message_id": "",
            "content": "",
            "action": "model extraction",
            "area": "reading",
            "rule": "model_unavailable",
            "reason": model_error,
            "source_message_ids": [message.get("id") for message in messages],
        }
    )


def _record_assessment_rejections(state, messages, assessments) -> None:
    for message in messages:
        assessment = assessments.get(message.get("id"))
        if not assessment or assessment.get("status") != "rejected":
            continue
        state["rejected_messages"].append(
            {
                "message_id": message.get("id"),
                "content": message.get("content", ""),
                "action": "message assessed as not actionable",
                "area": ", ".join(_clean_areas(assessment.get("areas"))),
                "rule": "message_rejected",
                "reason": assessment.get("reason") or "The model rejected this message.",
                "source_message_ids": [message.get("id")],
            }
        )


def _enrich_rejections(rejections, messages) -> None:
    by_id = {message.get("id"): message for message in messages}
    for rejection in rejections:
        message_id = rejection.get("message_id")
        message = by_id.get(message_id)
        if message:
            rejection["content"] = message.get("content", "")
        elif rejection.get("source_message_ids"):
            message = by_id.get(rejection["source_message_ids"][0])
            if message:
                rejection["message_id"] = message.get("id")
                rejection["content"] = message.get("content", "")
