"""Operational fact schema, normalisation and deterministic conflict resolution.

The language model supplies the *values*; this module defines the operational
schema (which areas and fact types exist) and the rules that decide which
reported value is accepted.  No sample-message facts are stored here.

Fact lifecycle
--------------
``accepted``   the current value for one (area, fact_type, subject) identity
``duplicate``  a second message reporting the same value (supporting evidence)
``superseded`` an older or lower-authority value replaced by the accepted one
``conflict``   conflicting values that no rule could resolve safely
``review``     a valid extraction whose fact type is outside the schema
``rejected``   an invalid extraction (missing/unknown source, bad value)
"""

from __future__ import annotations

import json
import re
from datetime import datetime

AREAS = ("shelter", "food", "transport", "medical", "budget", "shifts")

AREA_ALIASES = {
    "shelter": "shelter",
    "shelters": "shelter",
    "housing": "shelter",
    "camp": "shelter",
    "camps": "shelter",
    "accommodation": "shelter",
    "food": "food",
    "rations": "food",
    "nutrition": "food",
    "meals": "food",
    "transport": "transport",
    "transportation": "transport",
    "logistics": "transport",
    "vehicles": "transport",
    "supply chain": "transport",
    "supply_chain": "transport",
    "medical": "medical",
    "health": "medical",
    "healthcare": "medical",
    "health care": "medical",
    "budget": "budget",
    "finance": "budget",
    "financial": "budget",
    "funds": "budget",
    "funding": "budget",
    "shifts": "shifts",
    "shift": "shifts",
    "volunteers": "shifts",
    "volunteer": "shifts",
    "volunteer_shifts": "shifts",
    "volunteer shifts": "shifts",
    "staffing": "shifts",
    "human resources": "shifts",
}

# fact_type -> (value kind, default unit, description given to the model)
FACT_TYPES = {
    "shelter": {
        "affected_people": ("number", "people", "Number of displaced people who need shelter"),
        "affected_families": ("number", "families", "Number of displaced families"),
        "people_per_family": ("number", "people", "Average household size used to convert families to people"),
        "shelter_capacity": ("number", "people", "Verified shelter capacity for all sites combined"),
        "shelter_site_capacity": ("number", "people", "Capacity of one named shelter site (subject = site name)"),
        "shelter_site": ("text", "", "A named shelter site that is available or proposed (subject = site name)"),
        "separate_facilities_required": ("boolean", "", "Whether separated shelter is required (e.g. women and children)"),
        "separation_people": ("number", "people", "People who must be placed in separated shelter"),
        "separated_shelter_capacity": ("number", "people", "Separated shelter capacity that is available"),
        "new_site_capacity": ("number", "people", "Capacity of one additional site that could be opened"),
        "shelter_item": ("number", "units", "Shelter item quantity (subject = item, unit = item unit)"),
        "shelter_duration_days": ("number", "days", "Number of days shelter is required"),
        "shelter_condition": ("text", "", "Condition or restriction for a site (subject = site)"),
    },
    "food": {
        "food_beneficiaries": ("number", "people", "People who must receive food"),
        "ration_per_person_per_day": ("number", "kg", "Ration per person per day (subject = item, unit = item unit)"),
        "ration_per_family_per_day": ("number", "kg", "Ration per family per day (subject = item, unit = item unit)"),
        "ration_per_person_total": ("number", "kg", "Ration per person for the whole operation (subject = item)"),
        "food_stock": ("number", "kg", "Food already in stock (subject = item, unit = item unit)"),
        "meals_per_person_per_day": ("number", "meals", "Cooked meals per person per day"),
        "special_diet_requirement": ("number", "people", "People needing a special diet (subject = diet/group)"),
    },
    "transport": {
        "vehicle_available": ("number", "vehicles", "Vehicles available (subject = vehicle type)"),
        "vehicle_capacity": ("number", "kg", "Payload per trip (subject = vehicle type, unit = kg or people)"),
        "trips_per_day": ("number", "trips", "Trips one vehicle can make per day (subject = vehicle type)"),
        "total_cargo_kg": ("number", "kg", "Total relief cargo to move during the operation"),
        "route_restriction": ("text", "", "Road restriction described in words (subject = route)"),
        "route_weight_limit": ("number", "kg", "Maximum allowed vehicle weight on a route (subject = route)"),
        "route_closed": ("boolean", "", "Whether a route is closed (subject = route)"),
        "route_distance_km": ("number", "km", "One-way distance of a route (subject = route)"),
        "fuel_cost_per_trip": ("number", "currency", "Fuel cost for one trip (subject = vehicle type)"),
        "vehicle_cost_per_day": ("number", "currency", "Hire cost per vehicle per day (subject = vehicle type)"),
    },
    "medical": {
        "medical_staff": ("number", "people", "Medical staff available (subject = role)"),
        "medical_staff_required": ("number", "people", "Medical staff required (subject = role)"),
        "medical_staff_coverage_ratio": ("number", "people", "People served by one staff member (subject = role)"),
        "medical_supply": ("number", "units", "Medical supply in stock (subject = item, unit = item unit)"),
        "medical_supply_per_day": ("number", "units", "Medical supply used per day (subject = item)"),
        "medical_patients_expected": ("number", "patients", "Patients expected per day"),
        "clinic_capacity_per_day": ("number", "patients", "Patients a clinic can treat per day"),
        "cold_chain_requirement": ("number", "celsius", "Maximum storage temperature allowed for a supply (subject = item)"),
        "cold_storage_temp_capability": ("number", "celsius", "Maximum temperature a cold store can hold (subject = store)"),
        "cold_storage_capacity": ("number", "units", "Cold storage capacity (subject = store, unit = item unit)"),
        "vaccination_target": ("number", "people", "People targeted for vaccination"),
    },
    "budget": {
        "total_budget": ("number", "currency", "Total funds available for the operation"),
        "donation": ("number", "currency", "Donation received (subject = donor)"),
        "restricted_budget": ("number", "currency", "Funds restricted to one purpose (subject = purpose/area)"),
        "unit_cost": ("number", "currency", "Cost of one unit of an item or service (subject = item/area)"),
        "expense_category_limit": ("number", "currency", "Spending limit for a category (subject = category/area)"),
    },
    "shifts": {
        "volunteer_count": ("number", "people", "Volunteers available (subject = role or skill)"),
        "max_hours_per_volunteer_per_day": ("number", "hours", "Maximum hours one volunteer may work per day"),
        "shift_duration_hours": ("number", "hours", "Length of one shift"),
        "camp_operating_hours_per_day": ("number", "hours", "Hours per day the camp must be staffed"),
        "shift_coverage_requirement": ("number", "people", "Volunteers of a role needed per shift (subject = role)"),
        "volunteer_role_requirement": ("number", "people", "Volunteers of a role needed in total (subject = role)"),
    },
}

AUTHORITY_RANK = {"high": 3, "medium": 2, "low": 1, "unknown": 0}


def describe_schema() -> str:
    """Compact schema text used in the extraction prompt."""
    lines = []
    for area in AREAS:
        lines.append(f"{area}:")
        for name, (kind, unit, description) in FACT_TYPES[area].items():
            unit_text = f", unit {unit}" if unit else ""
            lines.append(f"  - {name} ({kind}{unit_text}): {description}")
    return "\n".join(lines)


def normalise_extracted_facts(raw_facts, messages, start_sequence=1):
    """Validate model output and turn it into ledger facts.

    Returns ``(facts, rejections)``.  A rejection is a dictionary ready for
    ``state["rejected_messages"]``; the caller fills in the message text.
    Malformed entries never raise.
    """
    messages_by_id = {message["id"]: message for message in messages if message.get("id")}
    facts: list[dict] = []
    rejections: list[dict] = []
    sequence = int(start_sequence)

    if not isinstance(raw_facts, list):
        return facts, rejections

    for raw in raw_facts:
        fact, rejection = _normalise_one(raw, messages_by_id, sequence)
        if fact is not None:
            facts.append(fact)
            sequence += 1
        if rejection is not None:
            rejections.append(rejection)

    return facts, rejections


def _normalise_one(raw, messages_by_id, sequence):
    if not isinstance(raw, dict):
        return None, _rejection(
            "", "invalid_model_fact", "The model returned a fact that is not a JSON object."
        )

    area = _normalise_area(raw.get("area"))
    raw_type = str(raw.get("fact_type") or raw.get("type") or "").strip().lower()
    if area is None:
        inferred = _area_for_fact_type(raw_type)
        area = inferred
    if area is None:
        return None, _rejection(
            "", "invalid_model_fact", f"Fact has an unknown operational area: {raw.get('area')!r}."
        )

    fact_type = _normalise_fact_type(area, raw_type)
    source_ids = _normalise_sources(raw)
    if not source_ids:
        return None, _rejection(
            area, "missing_source", "Extracted fact had no source message id and was rejected."
        )
    unknown_ids = [source_id for source_id in source_ids if source_id not in messages_by_id]
    if unknown_ids:
        return None, _rejection(
            area,
            "unknown_source",
            "Extracted fact cites message id(s) that do not exist: " + ", ".join(unknown_ids),
            source_ids,
        )

    subject = str(raw.get("subject") or "").strip()
    first_message = messages_by_id[source_ids[0]]
    sender, message_date = _metadata_from_sources(source_ids, messages_by_id)
    authority = _authority(raw, first_message)
    supersedes = _normalise_sources({"source_message_ids": raw.get("supersedes")}, lenient=True)
    correction = _as_bool(raw.get("correction"))
    confidence = _as_confidence(raw.get("confidence"))
    evidence = str(raw.get("evidence") or "").strip()

    if fact_type is None:
        value = raw.get("value")
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False, sort_keys=True)
        return (
            {
                "area": area,
                "fact_type": raw_type or "unknown",
                "value": value,
                "unit": str(raw.get("unit") or "").strip(),
                "source_message_ids": source_ids,
                "status": "review",
                "reason": (
                    f"Fact type {raw_type!r} is outside the operational schema; "
                    "kept for review and excluded from calculations."
                ),
                "subject": subject,
                "sender": sender,
                "message_date": message_date,
                "authority": authority,
                "confidence": confidence,
                "evidence": evidence,
                "correction": correction,
                "supersedes": supersedes,
                "sequence": sequence,
            },
            None,
        )

    value_kind, default_unit, _ = FACT_TYPES[area][fact_type]
    value, error = _coerce_value(raw.get("value"), value_kind)
    if error:
        return None, _rejection(
            area, "invalid_value", f"{fact_type}: {error}", source_ids
        )

    unit = str(raw.get("unit") or "").strip()
    unit_defaulted = False
    if not unit and default_unit:
        unit = default_unit
        unit_defaulted = True

    fact = {
        "area": area,
        "fact_type": fact_type,
        "value": value,
        "unit": unit,
        "source_message_ids": source_ids,
        "status": "accepted",
        "reason": "",
        "subject": subject,
        "sender": sender,
        "message_date": message_date,
        "authority": authority,
        "confidence": confidence,
        "evidence": evidence,
        "correction": correction,
        "supersedes": supersedes,
        "sequence": sequence,
    }
    if unit_defaulted:
        fact["unit_defaulted"] = True
    return fact, None


def resolve_facts(facts):
    """Recompute the status of every valid fact identity.

    Identities are ``(area, fact_type, subject)``.  One fact per identity is
    ``accepted``; identical reports become ``duplicate``; conflicting reports
    are resolved by explicit supersession, explicit corrections, reporting
    authority, then message dates.  Anything left is flagged, never guessed.

    Returns ``(facts, unresolved_conflicts)``.
    """
    kept = [fact for fact in facts if fact.get("status") in ("rejected", "review")]
    groups: dict[tuple, list] = {}

    for fact in facts:
        if fact.get("status") in ("rejected", "review"):
            continue
        key = (fact.get("area"), fact.get("fact_type"), fact.get("subject") or "")
        groups.setdefault(key, []).append(fact)

    resolved: list[dict] = []
    unresolved: list[dict] = []

    for (area, fact_type, subject), group in groups.items():
        group = sorted(group, key=lambda item: item.get("sequence", 0))
        conflict = _resolve_group(area, fact_type, subject, group)
        resolved.extend(group)
        if conflict:
            unresolved.append(conflict)

    ordered = sorted(kept + resolved, key=lambda item: item.get("sequence", 0))
    unresolved.sort(key=lambda entry: (entry.get("area", ""), entry.get("fact_type", ""), entry.get("subject", "")))
    return ordered, unresolved


def _resolve_group(area, fact_type, subject, group):
    if _all_same_value(group):
        representative = _representative(group)
        for fact in group:
            if fact is representative:
                fact["status"] = "accepted"
                fact["reason"] = (
                    f"Accepted; value agrees across {len(group)} report(s) "
                    f"from message(s) {', '.join(_all_sources(group))}."
                )
            else:
                fact["status"] = "duplicate"
                fact["reason"] = (
                    "Same value already accepted from message(s) "
                    f"{', '.join(representative['source_message_ids'])}; kept as supporting evidence."
                )
        return None

    winner_facts, rule = _choose_winner(group)

    if winner_facts is None:
        reason = _conflict_reason(area, fact_type, subject, group)
        for fact in group:
            fact["status"] = "conflict"
            fact["reason"] = reason
        return {
            "area": area,
            "fact_type": fact_type,
            "subject": subject,
            "rule": "unresolved_conflict",
            "reason": reason,
            "source_message_ids": _all_sources(group),
            "candidates": [
                {
                    "value": fact.get("value"),
                    "unit": fact.get("unit", ""),
                    "source_message_ids": fact.get("source_message_ids", []),
                    "sender": fact.get("sender", ""),
                    "message_date": fact.get("message_date", ""),
                    "authority": fact.get("authority", "unknown"),
                    "status": fact.get("status", ""),
                }
                for fact in group
            ],
        }

    winning_value = winner_facts[0]
    winning_sources = ", ".join(_all_sources(winner_facts))
    for fact in group:
        if fact in winner_facts:
            fact["status"] = "accepted"
            fact["reason"] = f"Accepted from message(s) {', '.join(fact['source_message_ids'])} ({rule})."
        elif _same_value(fact, winning_value):
            fact["status"] = "duplicate"
            fact["reason"] = (
                f"Same value already accepted from message(s) {winning_sources}; "
                "kept as supporting evidence."
            )
        else:
            fact["status"] = "superseded"
            fact["reason"] = f"Superseded by message(s) {winning_sources} ({rule})."
    return None


def _choose_winner(group):
    """Return ``(winning facts, rule text)`` or ``(None, None)`` if unresolved."""
    all_ids = set(_all_sources(group))

    # 1. A message that explicitly says it replaces another message's value.
    superseders = [
        fact
        for fact in group
        if set(fact.get("supersedes") or []) & (all_ids - set(fact.get("source_message_ids") or []))
    ]
    if superseders:
        if _all_same_value(superseders):
            return superseders, "explicit supersession stated in the message"
        return None, None

    # 2. An explicit correction, but only from a sender at least as authoritative.
    corrections = [fact for fact in group if fact.get("correction")]
    if corrections:
        highest_rank = max(_rank(fact) for fact in group)
        corrections = [fact for fact in corrections if _rank(fact) >= highest_rank]
        if corrections:
            if _all_same_value(corrections):
                return corrections, "explicit correction from an authoritative sender"
            return None, None

    # 3. Reporting authority (official order beats an individual report).
    highest_rank = max(_rank(fact) for fact in group)
    top = [fact for fact in group if _rank(fact) == highest_rank]
    if _all_same_value(top):
        return top, "highest reporting authority"

    # 4. Dates, only between senders of equal authority.
    if all(parse_date(fact.get("message_date")) for fact in top):
        latest_date = max(parse_date(fact.get("message_date")) for fact in top)
        latest = [fact for fact in top if parse_date(fact.get("message_date")) == latest_date]
        if _all_same_value(latest):
            return latest, "equal authority, later dated message"

    return None, None


def _conflict_reason(area, fact_type, subject, group) -> str:
    subject_text = f" ({subject})" if subject else ""
    parts = []
    for fact in group:
        parts.append(
            f"{fact.get('value')} {fact.get('unit', '')} "
            f"[{', '.join(fact.get('source_message_ids', []))}; "
            f"authority {fact.get('authority', 'unknown')}; date {fact.get('message_date') or 'unknown'}]"
        )
    return (
        f"Conflicting values for {area}/{fact_type}{subject_text}: "
        + "; ".join(parts)
        + ". No supersession, authority or date rule resolves them safely; flagged for review."
    )


# ---------------------------------------------------------------------------
# Read helpers used by the planner, validator and UI
# ---------------------------------------------------------------------------


def accepted(facts, area=None) -> list[dict]:
    """All currently accepted facts, optionally limited to one area."""
    return [
        fact
        for fact in facts or []
        if fact.get("status") == "accepted" and (area is None or fact.get("area") == area)
    ]


def facts_of(facts, area, fact_type) -> list[dict]:
    """Accepted facts of one type in one area."""
    return [
        fact
        for fact in accepted(facts, area)
        if fact.get("fact_type") == fact_type
    ]


def one(facts, area, fact_type, subject=None):
    """The accepted fact of one type (optionally one subject), newest first."""
    matches = facts_of(facts, area, fact_type)
    if subject is not None:
        matches = [fact for fact in matches if (fact.get("subject") or "") == subject]
    if not matches:
        return None
    return max(matches, key=lambda item: item.get("sequence", 0))


def by_subject(facts, area, fact_type) -> dict:
    """Accepted facts of one type keyed by their subject."""
    return {
        fact.get("subject") or "": fact
        for fact in facts_of(facts, area, fact_type)
    }


def supporting(facts, area, fact_type) -> list[dict]:
    """Accepted and duplicate facts, i.e. every current report of a value."""
    return [
        fact
        for fact in facts or []
        if fact.get("area") == area
        and fact.get("fact_type") == fact_type
        and fact.get("status") in ("accepted", "duplicate")
    ]


def numeric(fact):
    """Numeric value of a fact, or ``None``."""
    if not fact:
        return None
    value = fact.get("value")
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def text(fact) -> str:
    if not fact:
        return ""
    value = fact.get("value")
    return "" if value is None else str(value)


def total(facts, area, fact_type):
    """Sum the accepted numeric values of one fact type, or ``None``."""
    matches = facts_of(facts, area, fact_type)
    values = [numeric(fact) for fact in matches]
    values = [value for value in values if value is not None]
    if not values:
        return None
    return sum(values)


def collect_sources(*items) -> list[str]:
    """Collect every source message id from facts, fact lists or plan dicts."""
    ids: set[str] = set()

    def take(item):
        if item is None:
            return
        if isinstance(item, dict):
            for source_id in item.get("source_message_ids") or []:
                ids.add(str(source_id))
            return
        if isinstance(item, (list, tuple, set)):
            for sub_item in item:
                take(sub_item)

    for item in items:
        take(item)
    return sorted(ids)


def parse_date(value):
    """Parse the date formats messages commonly use; ``None`` when unclear."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value.date()
    text_value = str(value).strip()
    if not text_value:
        return None
    for date_format in ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%d/%m/%y", "%d.%m.%Y", "%d.%m.%y"):
        try:
            return datetime.strptime(text_value, date_format).date()
        except ValueError:
            continue
    return None


def finalise_messages(messages, facts, unresolved_conflicts=None) -> None:
    """Set each message status from the facts it produced.

    Statuses are: pending, accepted, outdated, conflict, review, irrelevant,
    rejected, processed.
    """
    conflict_sources = {
        source_id
        for entry in (unresolved_conflicts or [])
        for source_id in entry.get("source_message_ids", [])
    }
    facts_by_message: dict[str, list[dict]] = {}
    for fact in facts or []:
        for source_id in fact.get("source_message_ids") or []:
            facts_by_message.setdefault(str(source_id), []).append(fact)

    for message in messages or []:
        related = facts_by_message.get(message.get("id"), [])
        assessment = message.get("assessment") or {}
        statuses = {fact.get("status") for fact in related}

        if "accepted" in statuses:
            status = "accepted"
            reason = "Its information is part of the current facts."
        elif "duplicate" in statuses:
            status = "accepted"
            reason = "It reports a value that another message also reports."
        elif "superseded" in statuses:
            status = "outdated"
            reason = "Its value was replaced by a better-supported message."
        elif "conflict" in statuses or message.get("id") in conflict_sources:
            status = "conflict"
            reason = "Its value conflicts with another message and needs review."
        elif "review" in statuses:
            status = "review"
            reason = "It contains information outside the operational schema."
        elif "rejected" in statuses:
            status = "rejected"
            reason = "Its extracted facts failed validation."
        elif assessment.get("status") == "irrelevant":
            status = "irrelevant"
            reason = assessment.get("reason") or "No operationally relevant information."
        elif assessment.get("status") == "rejected":
            status = "rejected"
            reason = assessment.get("reason") or "The message was rejected."
        elif message.get("status") in ("pending", None):
            status = "processed"
            reason = "No usable operational fact was extracted."
        else:
            status = message.get("status", "processed")
            reason = message.get("status_reason", "")

        message["status"] = status
        message["status_reason"] = reason
        if assessment:
            message["areas"] = assessment.get("areas", [])


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _rejection(area, rule, reason, source_ids=None) -> dict:
    return {
        "message_id": (source_ids or [""])[0] if source_ids else "",
        "content": "",
        "action": "fact extraction",
        "area": area or "",
        "rule": rule,
        "reason": reason,
        "source_message_ids": list(source_ids or []),
    }


def _normalise_area(value):
    if value is None:
        return None
    text_value = str(value).strip().lower().replace("-", "_")
    if text_value in AREAS:
        return text_value
    return AREA_ALIASES.get(text_value)


def _area_for_fact_type(raw_type):
    text_value = _normalise_type_name(raw_type)
    for area, types in FACT_TYPES.items():
        if text_value in types:
            return area
    return None


def _normalise_fact_type(area, raw_type):
    if not raw_type:
        return None
    text_value = _normalise_type_name(raw_type)
    if text_value in FACT_TYPES.get(area, {}):
        return text_value
    if _area_for_fact_type(text_value) == area:
        return text_value
    return None


def _normalise_type_name(raw_type) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(raw_type or "").strip().lower()).strip("_")


def _normalise_sources(raw, lenient=False) -> list[str]:
    if not isinstance(raw, dict):
        return []
    value = raw.get("source_message_ids")
    if value is None:
        value = raw.get("source_message_id")
    if value is None:
        value = raw.get("message_id")
    if value is None:
        return []

    if isinstance(value, (str, int)):
        values = [value]
    elif isinstance(value, (list, tuple, set)):
        values = list(value)
    else:
        return []

    sources: list[str] = []
    for item in values:
        if isinstance(item, dict):
            item = item.get("id") or item.get("message_id")
        text_value = str(item or "").strip()
        if text_value and text_value not in sources:
            sources.append(text_value)

    if not lenient and not sources:
        return []
    return sources


def _metadata_from_sources(source_ids, messages_by_id):
    sender = ""
    dates = []
    for source_id in source_ids:
        message = messages_by_id.get(source_id, {})
        if not sender and message.get("sender"):
            sender = str(message.get("sender"))
        parsed = parse_date(message.get("date"))
        if parsed:
            dates.append(parsed)
    message_date = max(dates).isoformat() if dates else ""
    return sender, message_date


def _authority(raw, message) -> str:
    candidates = [raw.get("authority")]
    assessment = message.get("assessment") or {}
    candidates.append(assessment.get("authority"))
    for candidate in candidates:
        text_value = str(candidate or "").strip().lower()
        if text_value in AUTHORITY_RANK:
            return text_value
    return "unknown"


def _coerce_value(value, kind):
    if kind == "number":
        return _to_number(value)
    if kind == "boolean":
        return _to_boolean(value)
    return _to_text(value)


def _to_number(value):
    if isinstance(value, bool):
        return None, "expected a number, received a boolean"
    if isinstance(value, (int, float)):
        if value != value or value in (float("inf"), float("-inf")):
            return None, "number is not finite"
        return (int(value) if float(value).is_integer() else float(value)), None
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "")
        cleaned = re.sub(
            r"^(?:pkr|rs\.?|inr|usd|sar|aed|\$|₨|£|€)\s*", "", cleaned, flags=re.IGNORECASE
        ).strip()
        if re.fullmatch(r"-?\d+(?:\.\d+)?", cleaned):
            number = float(cleaned)
            return (int(number) if number.is_integer() else number), None
        return None, (
            f"value {value!r} is not a plain number in base units "
            "(convert abbreviations such as 'million' before extraction)"
        )
    return None, f"value {value!r} is not numeric"


def _to_boolean(value):
    if isinstance(value, bool):
        return value, None
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value), None
    text_value = str(value or "").strip().lower()
    if text_value in {"true", "yes", "1", "required", "needed"}:
        return True, None
    if text_value in {"false", "no", "0", "not required", "none", "not needed"}:
        return False, None
    return None, f"value {value!r} is not a clear yes/no value"


def _to_text(value):
    if value is None:
        return "", None
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True), None
    return str(value).strip(), None


def _as_bool(value) -> bool:
    parsed, _ = _to_boolean(value)
    return bool(parsed) if parsed is not None else False


def _as_confidence(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if 0.0 <= number <= 1.0 else None


def _same_value(first, second) -> bool:
    if _unit_key(first) != _unit_key(second):
        return False
    a, b = first.get("value"), second.get("value")
    if isinstance(a, (int, float)) and not isinstance(a, bool) and isinstance(b, (int, float)) and not isinstance(b, bool):
        return abs(float(a) - float(b)) <= 1e-9
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    return str(a).strip().lower() == str(b).strip().lower()


def _unit_key(fact) -> str:
    return str(fact.get("unit") or "").strip().lower()


def _all_same_value(group) -> bool:
    return all(_same_value(group[0], fact) for fact in group[1:])


def _rank(fact) -> int:
    return AUTHORITY_RANK.get(str(fact.get("authority") or "unknown").strip().lower(), 0)


def _representative(group):
    return max(
        group,
        key=lambda fact: (
            _rank(fact),
            parse_date(fact.get("message_date")) or datetime.min.date(),
            fact.get("sequence", 0),
        ),
    )


def _all_sources(group) -> list[str]:
    sources: set[str] = set()
    for fact in group:
        for source_id in fact.get("source_message_ids") or []:
            sources.add(str(source_id))
    return sorted(sources)
