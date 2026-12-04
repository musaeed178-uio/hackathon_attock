"""Public engine interface.

The Streamlit app only needs three calls::

    from engine.pipeline import run_initial, process_update, load_state

    state = run_initial("data/messages.txt")
    state = process_update(["new message text"], state)

``run_initial`` reads the message file, performs the single language-
understanding call, resolves conflicts, builds and validates the plan and
writes the JSON outputs.  ``process_update`` does the same for new messages
only, keeping unaffected plans unchanged.
"""

from __future__ import annotations

import copy
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from . import facts as ledger
from . import llm, planner, reader, trace, updater, validator

DEFAULT_MESSAGES_PATH = "data/messages.txt"
DEFAULT_STATE_PATH = "data/state.json"
DEFAULT_OUTPUT_DIR = "output"
INITIAL_TIME_LIMIT_SECONDS = 120


def run_initial(messages_path=DEFAULT_MESSAGES_PATH, output_dir=DEFAULT_OUTPUT_DIR) -> dict:
    """Run the complete initial pipeline and return the shared state."""
    started = time.monotonic()
    trace.reset_trace()
    state = updater.empty_state()

    try:
        messages = reader.read_messages(messages_path)
    except FileNotFoundError:
        messages = []
        state["rejected_messages"].append(
            _file_problem("messages_file_missing", f"Messages file not found: {messages_path}")
        )
    except OSError as error:
        messages = []
        state["rejected_messages"].append(
            _file_problem("messages_file_unreadable", f"Could not read {messages_path}: {error}")
        )

    state["messages"] = messages

    remaining = INITIAL_TIME_LIMIT_SECONDS - (time.monotonic() - started)
    extraction = llm.extract_facts(
        messages,
        area="reading",
        max_calls=2,
        time_budget_seconds=max(10.0, remaining - 10),
    )

    updater.apply_extraction(state, messages, extraction)
    resolved, unresolved = ledger.resolve_facts(state["facts"])
    state["facts"] = resolved
    state["unresolved_conflicts"] = updater.merge_conflicts(
        unresolved, extraction.get("conflicts"), state["facts"]
    )

    plan = planner.build_plan(state["facts"])
    state["plan"] = validator.attach_violations(plan, validator.validate_plan(plan, state["facts"]))
    ledger.finalise_messages(state["messages"], state["facts"], state["unresolved_conflicts"])
    state["trace"] = trace.get_trace()

    save_outputs(state, output_dir)
    return state


def process_update(new_messages, state, output_dir=DEFAULT_OUTPUT_DIR) -> dict:
    """Process newly received messages, save outputs and return the new state."""
    updated = updater.process_update(new_messages, state)
    save_outputs(updated, output_dir)
    return updated


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------


def save_outputs(state, output_dir=DEFAULT_OUTPUT_DIR) -> None:
    """Write the state, plan, facts, trace and a readable report to disk."""
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)

    _write_json(directory / "state.json", state)
    _write_json(directory / "plan.json", state.get("plan") or {})
    _write_json(directory / "facts.json", state.get("facts") or [])
    trace.save_trace(directory / "trace.json")
    (directory / "report.md").write_text(render_report(state), encoding="utf-8")


def save_state(state, path=DEFAULT_STATE_PATH) -> None:
    """Persist the state so the Streamlit app can reload it after a rerun."""
    _write_json(Path(path), state)


def load_state(path=DEFAULT_STATE_PATH):
    """Load a saved state, or return ``None`` when there is none."""
    target = Path(path)
    if not target.exists():
        return None
    try:
        with target.open("r", encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(state, dict):
        return None

    blank = updater.empty_state()
    for key, value in blank.items():
        if key not in state or state[key] is None:
            state[key] = copy.deepcopy(value)
    if not isinstance(state.get("plan"), dict):
        state["plan"] = copy.deepcopy(blank["plan"])
    for area in ledger.AREAS:
        state["plan"].setdefault(area, {})
    return state


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2, default=str)


def _file_problem(rule: str, reason: str) -> dict:
    return {
        "message_id": "",
        "content": "",
        "action": "read messages",
        "area": "reading",
        "rule": rule,
        "reason": reason,
        "source_message_ids": [],
    }


# ---------------------------------------------------------------------------
# Helpers for the Streamlit dashboard
# ---------------------------------------------------------------------------


def collect_violations(state) -> list[dict]:
    """All violations currently attached to the plan."""
    violations = []
    for area in ledger.AREAS:
        area_plan = (state.get("plan") or {}).get(area) or {}
        violations.extend(area_plan.get("violations") or [])
    return violations


def overall_status(state) -> str:
    """Worst status across the six areas."""
    statuses = [
        ((state.get("plan") or {}).get(area) or {}).get("status")
        for area in ledger.AREAS
    ]
    for level in ("invalid", "incomplete", "review", "complete"):
        if level in statuses:
            return level
    return "incomplete"


def plan_summary(state) -> dict:
    """Compact numbers for the dashboard overview section."""
    state = state or {}
    shelter = ((state.get("plan") or {}).get("shelter") or {})
    violations = collect_violations(state)
    totals = trace.trace_totals(state.get("trace") or [])
    messages = state.get("messages") or []

    return {
        "total_families": shelter.get("total_families"),
        "total_people": shelter.get("total_people"),
        "plan_status": overall_status(state),
        "messages": len(messages),
        "messages_processed": sum(1 for message in messages if message.get("status") != "pending"),
        "model_calls": totals["calls"],
        "input_tokens": totals["input_tokens"],
        "output_tokens": totals["output_tokens"],
        "total_tokens": totals["total_tokens"],
        "violations": len(violations),
        "errors": sum(1 for violation in violations if violation.get("severity") == "error"),
        "warnings": sum(1 for violation in violations if violation.get("severity") != "error"),
        "unresolved_conflicts": len(state.get("unresolved_conflicts") or []),
        "rejected_messages": len(state.get("rejected_messages") or []),
    }


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def render_report(state) -> str:
    """Render a readable Markdown report of the current state."""
    state = state or {}
    plan = state.get("plan") or {}
    summary = plan_summary(state)
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    lines = [
        "# Flood Relief Operation Plan",
        "",
        f"Generated: {generated}",
        "",
        "## Overview",
        "",
        f"- Plan status: **{summary['plan_status']}**",
        f"- Displaced families: {_show(summary['total_families'])}",
        f"- Displaced people: {_show(summary['total_people'])}",
        f"- Messages processed: {summary['messages_processed']} of {summary['messages']}",
        f"- Model calls: {summary['model_calls']}",
        f"- Total tokens: {summary['total_tokens']}",
        f"- Constraint errors: {summary['errors']}",
        f"- Warnings: {summary['warnings']}",
        "",
    ]

    shelter = plan.get("shelter") or {}
    lines += [
        "## Shelter",
        "",
        f"- Status: {shelter.get('status', 'not built')}",
        f"- People: {_show(shelter.get('total_people'))}",
        f"- Families: {_show(shelter.get('total_families'))}",
        f"- Capacity: {_show(shelter.get('capacity_people'))} people",
        f"- Capacity gap: {_show(shelter.get('capacity_gap_people'))} people",
        f"- Duration: {_show(shelter.get('duration_days'))} days",
        f"- Additional sites needed: {_show(shelter.get('additional_sites_needed'))}",
        f"- Separated shelter required: {'yes' if shelter.get('separation_required') else 'no'}",
        "",
    ]
    lines += _table(shelter.get("sites"), ["site", "capacity"], ["Site", "Capacity"])

    food = plan.get("food") or {}
    lines += [
        "## Food",
        "",
        f"- Status: {food.get('status', 'not built')}",
        f"- Beneficiaries: {_show(food.get('beneficiaries'))}",
        f"- Meals per person per day: {_show(food.get('meals_per_person_per_day'))}",
        f"- Total meals over the operation: {_show(food.get('total_meals'))}",
        f"- Estimated purchase cost: {_show(food.get('cost'))}",
        "",
    ]
    lines += _table(
        food.get("items"),
        ["item", "required", "unit", "stock", "shortfall", "cost"],
        ["Item", "Required", "Unit", "Stock", "Shortfall", "Cost"],
    )

    transport = plan.get("transport") or {}
    lines += [
        "## Transport",
        "",
        f"- Status: {transport.get('status', 'not built')}",
        f"- Total cargo: {_show(transport.get('cargo_kg'))} kg",
        f"- Daily cargo: {_show(transport.get('daily_cargo_kg'))} kg",
        f"- Vehicles needed: {_show(transport.get('vehicles_needed'))}",
        f"- Vehicles available: {_show(transport.get('vehicles_available'))}",
        f"- Estimated transport cost: {_show(transport.get('cost'))}",
        "",
    ]
    lines += _table(
        transport.get("vehicle_types"),
        ["type", "available", "capacity", "trips_per_day", "vehicles_needed"],
        ["Vehicle type", "Available", "Capacity", "Trips/day", "Needed"],
    )
    lines += _table(
        transport.get("routes"),
        ["route", "weight_limit_kg", "closed", "restriction"],
        ["Route", "Weight limit (kg)", "Closed", "Restriction"],
    )

    medical = plan.get("medical") or {}
    lines += [
        "## Medical",
        "",
        f"- Status: {medical.get('status', 'not built')}",
        f"- Patients expected per day: {_show(medical.get('patients_expected_per_day'))}",
        f"- Clinic capacity per day: {_show(medical.get('clinic_capacity_per_day'))}",
        f"- Estimated procurement cost: {_show(medical.get('cost'))}",
        "",
    ]
    lines += _table(
        medical.get("staff"),
        ["role", "available", "required", "shortfall"],
        ["Role", "Available", "Required", "Shortfall"],
    )
    lines += _table(
        medical.get("supplies"),
        ["item", "stock", "per_day", "coverage_days", "procurement_needed"],
        ["Item", "Stock", "Per day", "Coverage (days)", "Procurement"],
    )
    lines += _table(
        medical.get("cold_chain"),
        ["item", "required_max_temp", "store", "store_max_temp", "verified"],
        ["Item", "Required max C", "Store", "Store max C", "Verified"],
    )

    budget = plan.get("budget") or {}
    lines += [
        "## Budget",
        "",
        f"- Status: {budget.get('status', 'not built')}",
        f"- Available funds: {_show(budget.get('available_funds'))}",
        f"- Planned spending: {_show(budget.get('total_planned_cost'))}",
        f"- Remaining funds: {_show(budget.get('remaining_funds'))}",
        "",
    ]
    planned_costs = budget.get("planned_costs") or {}
    if planned_costs:
        lines.append("| Area | Planned cost |")
        lines.append("| --- | --- |")
        for area, cost in planned_costs.items():
            lines.append(f"| {area} | {_show(cost)} |")
        lines.append("")
    lines += _table(
        budget.get("restricted_pools"),
        ["purpose", "amount", "planned_spend", "within_limit"],
        ["Restricted pool", "Amount", "Planned spend", "Within limit"],
    )

    shifts = plan.get("shifts") or {}
    lines += [
        "## Volunteer shifts",
        "",
        f"- Status: {shifts.get('status', 'not built')}",
        f"- Total volunteers: {_show(shifts.get('total_volunteers'))}",
        f"- Shifts per day: {_show(shifts.get('shifts_per_day'))}",
        f"- Shift length: {_show(shifts.get('shift_duration_hours'))} hours",
        f"- Volunteers per shift: {_show(shifts.get('volunteers_per_shift'))}",
        f"- Unstaffed shifts per day: {_show(shifts.get('unstaffed_shifts'))}",
        "",
    ]
    lines += _table(
        shifts.get("coverage"),
        ["role", "available_per_shift", "required_per_shift", "shortfall"],
        ["Role", "Per shift", "Required", "Shortfall"],
    )

    violations = collect_violations(state)
    lines += ["## Constraint checks", ""]
    if violations:
        for violation in violations:
            severity = "ERROR" if violation.get("severity") == "error" else "WARNING"
            lines.append(
                f"- **{severity}** `{violation.get('area')}/{violation.get('rule')}`: "
                f"{violation.get('reason')}"
            )
    else:
        lines.append("- No constraint violations detected.")
    lines.append("")

    assumptions = [
        (area, assumption)
        for area in ledger.AREAS
        for assumption in (plan.get(area) or {}).get("assumptions") or []
    ]
    lines += ["## Assumptions", ""]
    lines += [f"- {area}: {assumption}" for area, assumption in assumptions] or ["- None."]
    lines.append("")

    if state.get("unresolved_conflicts"):
        lines += ["## Unresolved conflicts", ""]
        for conflict in state["unresolved_conflicts"]:
            lines.append(
                f"- {conflict.get('area')}/{conflict.get('fact_type')}: {conflict.get('reason')}"
            )
        lines.append("")

    if state.get("rejected_messages"):
        lines += ["## Rejected messages and actions", ""]
        for rejection in state["rejected_messages"]:
            lines.append(
                f"- `{rejection.get('rule')}` ({rejection.get('area') or 'general'}): "
                f"{rejection.get('reason')}"
            )
        lines.append("")

    lines += [
        "## Model usage",
        "",
        "| Call | Model | Area | Input tokens | Output tokens | Total tokens |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for entry in state.get("trace") or []:
        lines.append(
            f"| {entry.get('call_number')} | {entry.get('model')} | {entry.get('area')} | "
            f"{entry.get('input_tokens')} | {entry.get('output_tokens')} | {entry.get('total_tokens')} |"
        )
    lines.append("")

    return "\n".join(lines)


def _table(rows, keys, headers) -> list[str]:
    if not rows:
        return []
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for row in rows:
        cells = []
        for key in keys:
            value = row.get(key)
            if isinstance(value, bool):
                cells.append("yes" if value else "no")
            else:
                cells.append(_show(value))
        lines.append("| " + " | ".join(cells) + " |")
    lines.append("")
    return lines


def _show(value) -> str:
    if value is None:
        return "not stated"
    if isinstance(value, float):
        return f"{value:,.2f}".rstrip("0").rstrip(".")
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Run the flood relief planning engine.")
    parser.add_argument("messages", nargs="?", default=DEFAULT_MESSAGES_PATH)
    parser.add_argument("--output", default=DEFAULT_OUTPUT_DIR)
    arguments = parser.parse_args()

    final_state = run_initial(arguments.messages, output_dir=arguments.output)
    print(json.dumps(plan_summary(final_state), indent=2, ensure_ascii=False))
