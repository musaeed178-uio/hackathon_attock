"""Deterministic constraint validation for a built plan.

Every violation names the area, the rule and a specific reason, and keeps the
source message ids that produced the numbers involved.  Missing information is
reported as a warning rather than silently treated as valid.
"""

from __future__ import annotations

import copy

from . import facts as ledger
from .planner import HORIZON_DAYS

MEDICAL_ROLE_WORDS = ("doctor", "nurse", "medical", "paramedic", "health", "mbbs", "compounder")


def validate_plan(plan, facts) -> list[dict]:
    """Return every constraint violation found in ``plan``."""
    plan = plan or {}
    facts = facts or []
    violations: list[dict] = []
    seen: set[tuple] = set()

    def add(area, rule, reason, sources=None, severity="error"):
        key = (area, rule, reason)
        if key in seen:
            return
        seen.add(key)
        violations.append(
            {
                "area": area,
                "rule": rule,
                "reason": reason,
                "source_message_ids": ledger.collect_sources(sources),
                "severity": severity,
            }
        )

    shelter = plan.get("shelter") or {}
    food = plan.get("food") or {}
    medical = plan.get("medical") or {}
    transport = plan.get("transport") or {}
    budget = plan.get("budget") or {}
    shifts = plan.get("shifts") or {}

    _check_shelter(add, shelter, facts)
    _check_food(add, food, facts)
    _check_transport(add, transport, facts)
    _check_medical(add, medical, facts)
    _check_budget(add, budget, plan)
    _check_shifts(add, shifts, facts)
    _check_ledger(add, facts)

    return violations


def attach_violations(plan, violations) -> dict:
    """Return a copy of the plan with violations and a per-area status."""
    attached = copy.deepcopy(plan) if plan else {}
    for area in ledger.AREAS:
        area_plan = attached.setdefault(area, {})
        area_violations = [violation for violation in violations if violation.get("area") == area]
        area_plan["violations"] = area_violations

        errors = [v for v in area_violations if v.get("severity") == "error"]
        warnings = [v for v in area_violations if v.get("severity") != "error"]

        if errors:
            area_plan["status"] = "invalid"
        elif area_plan.get("missing_information"):
            area_plan["status"] = "incomplete"
        elif warnings:
            area_plan["status"] = "review"
        else:
            area_plan["status"] = "complete"
    return attached


# ---------------------------------------------------------------------------
# Individual area checks
# ---------------------------------------------------------------------------


def _check_shelter(add, shelter, facts) -> None:
    people = shelter.get("total_people")
    capacity = shelter.get("capacity_people")
    gap = shelter.get("capacity_gap_people")
    capacity_sources = ledger.facts_of(facts, "shelter", "shelter_capacity") + ledger.facts_of(
        facts, "shelter", "shelter_site_capacity"
    )
    people_sources = ledger.facts_of(facts, "shelter", "affected_people") + ledger.facts_of(
        facts, "shelter", "affected_families"
    )

    if people is None:
        add(
            "shelter",
            "missing_information",
            "The number of people needing shelter is unknown, so capacity cannot be checked.",
            people_sources,
            "warning",
        )
    elif capacity is None:
        add(
            "shelter",
            "missing_information",
            "No shelter capacity is recorded, so the population cannot be verified as housed.",
            capacity_sources,
            "warning",
        )
    elif capacity < people:
        add(
            "shelter",
            "shelter_capacity_exceeded",
            f"Shelter capacity is {capacity:g} people but {people:g} people need shelter "
            f"(shortfall {abs(people - capacity):g}).",
            capacity_sources + people_sources,
        )

    if gap is not None and gap > 0 and shelter.get("additional_sites_needed") is None:
        add(
            "shelter",
            "shelter_gap_unplanned",
            f"A capacity gap of {gap:g} people exists and no capacity for an extra site is stated, "
            "so additional sites cannot be planned.",
            capacity_sources,
            "warning",
        )

    if shelter.get("separation_required"):
        separated_capacity = shelter.get("separated_capacity_people")
        separation_people = shelter.get("separation_people")
        separation_sources = ledger.facts_of(facts, "shelter", "separate_facilities_required") + ledger.facts_of(
            facts, "shelter", "separated_shelter_capacity"
        )
        if separated_capacity is None:
            add(
                "shelter",
                "shelter_separation_unverified",
                "Separated shelter is required, but no separated capacity is recorded; separation cannot be confirmed.",
                separation_sources,
            )
        elif separation_people is not None and separated_capacity < separation_people:
            add(
                "shelter",
                "shelter_separation_shortfall",
                f"Separated shelter capacity is {separated_capacity:g} but {separation_people:g} people "
                "need separated shelter.",
                separation_sources,
            )

    duration = shelter.get("duration_days")
    if duration is not None and float(duration) != HORIZON_DAYS:
        add(
            "shelter",
            "planning_horizon_mismatch",
            f"Messages describe a {duration:g}-day requirement but the project plan covers {HORIZON_DAYS} days.",
            shelter.get("source_message_ids"),
            "warning",
        )


def _check_food(add, food, facts) -> None:
    if food.get("beneficiaries") is None:
        add(
            "food",
            "missing_information",
            "No food beneficiary count is available, so rations cannot be sized.",
            food.get("source_message_ids"),
            "warning",
        )

    for item in food.get("items", []):
        if item.get("shortfall") and item.get("cost") is None:
            add(
                "food",
                "food_shortfall_unpriced",
                f"{item['item']} is short by {item['shortfall']:g} {item.get('unit', '')}, "
                "but no usable unit cost is recorded, so the purchase cannot be budgeted.",
                item.get("source_message_ids"),
                "warning",
            )
        if item.get("required") is None and item.get("stock") is not None:
            add(
                "food",
                "food_requirement_unknown",
                f"Stock of {item['item']} is recorded but the requirement could not be computed.",
                item.get("source_message_ids"),
                "warning",
            )

    for diet in food.get("special_diets", []):
        if diet.get("people"):
            add(
                "food",
                "special_diet_allocation_unplanned",
                f"{diet['people']:g} people need a special diet ({diet['group']}); "
                "the plan records the requirement but does not allocate separate stock for it.",
                diet.get("source_message_ids"),
                "warning",
            )


def _check_transport(add, transport, facts) -> None:
    cargo = transport.get("cargo_kg")
    vehicles_available = transport.get("vehicles_available")
    vehicles_needed = transport.get("vehicles_needed")
    vehicle_types = transport.get("vehicle_types", [])
    routes = transport.get("routes", [])

    if cargo is None:
        add(
            "transport",
            "missing_information",
            "Relief cargo in kg could not be computed, so vehicle load planning is incomplete.",
            transport.get("source_message_ids"),
            "warning",
        )
        return

    if cargo > 0 and not vehicle_types:
        add(
            "transport",
            "no_vehicles",
            "Cargo must move but no vehicle type or capacity is recorded.",
            transport.get("source_message_ids"),
        )
        return

    if cargo > 0 and vehicles_available == 0:
        add(
            "transport",
            "no_vehicles",
            "Cargo must move but no vehicle is available.",
            transport.get("source_message_ids"),
        )
        return

    if vehicles_needed is not None and vehicles_available is not None and vehicles_needed > vehicles_available:
        add(
            "transport",
            "insufficient_vehicles",
            f"{vehicles_needed:g} vehicles are needed but only {vehicles_available:g} are available.",
            ledger.facts_of(facts, "transport", "vehicle_available"),
        )

    if transport.get("total_trips_needed_per_day") is None and cargo > 0:
        add(
            "transport",
            "trip_plan_unavailable",
            "Cargo must move but trips per day could not be computed from the recorded capacities.",
            transport.get("source_message_ids"),
            "warning",
        )

    weight_limited_routes = [route for route in routes if route.get("weight_limit_kg")]
    for vehicle in vehicle_types:
        if str(vehicle.get("capacity_unit", "")).lower() != "kg":
            continue
        capacity = vehicle.get("capacity")
        if not capacity:
            continue
        for route in weight_limited_routes:
            limit = route.get("weight_limit_kg")
            if limit and capacity > limit:
                add(
                    "transport",
                    "road_weight_limit_exceeded",
                    f"A fully loaded {vehicle['type']} weighs {capacity:g} kg, above the "
                    f"{limit:g} kg limit on route {route['route']}.",
                    vehicle.get("source_message_ids", []) + route.get("source_message_ids", []),
                )

    closed_routes = [route for route in routes if route.get("closed") is True]
    for route in closed_routes:
        add(
            "transport",
            "route_closed",
            f"Route {route['route']} is reported closed and must be avoided.",
            route.get("source_message_ids"),
            "warning",
        )
    if routes and len(closed_routes) == len(routes):
        add(
            "transport",
            "all_routes_closed",
            "Every recorded route is closed, so no delivery route is usable.",
            transport.get("source_message_ids"),
        )


def _check_medical(add, medical, facts) -> None:
    staff = medical.get("staff", [])
    supplies = medical.get("supplies", [])

    if not staff and not supplies:
        add(
            "medical",
            "missing_information",
            "No medical staffing, supply or capacity information is recorded.",
            medical.get("source_message_ids"),
            "warning",
        )

    for member in staff:
        if member.get("shortfall"):
            add(
                "medical",
                "medical_staff_shortfall",
                f"{member['role']} coverage is short by {member['shortfall']:g} "
                f"(required {member['required']:g}, available {member['available']:g}).",
                member.get("source_message_ids"),
            )
        elif member.get("required") is None and member.get("available") is not None:
            add(
                "medical",
                "medical_coverage_unverified",
                f"{member['role']} staff are recorded but no requirement or coverage ratio is stated, "
                "so medical coverage cannot be verified.",
                member.get("source_message_ids"),
                "warning",
            )

    for item in supplies:
        coverage = item.get("coverage_days")
        if coverage is not None and coverage < HORIZON_DAYS and item.get("procurement_needed"):
            add(
                "medical",
                "medical_supply_shortfall",
                f"{item['item']} covers {coverage:g} of {HORIZON_DAYS} days; "
                f"{item['procurement_needed']:g} {item.get('unit', '')} must be procured.",
                item.get("source_message_ids"),
                "warning",
            )

    for chain in medical.get("cold_chain", []):
        if chain.get("verified"):
            continue
        if chain.get("store_max_temp") is None:
            add(
                "medical",
                "cold_chain_unverified",
                f"{chain['item']} requires storage at or below {chain.get('required_max_temp')} C, "
                "but no cold storage capability is recorded.",
                chain.get("source_message_ids"),
            )
        else:
            add(
                "medical",
                "cold_chain_temperature_exceeded",
                f"{chain['item']} requires {chain.get('required_max_temp')} C but "
                f"{chain.get('store')} can only hold {chain.get('store_max_temp')} C.",
                chain.get("source_message_ids"),
            )

    for chain in medical.get("cold_chain", []):
        capacity = chain.get("storage_capacity")
        quantity = chain.get("quantity_to_store")
        if capacity is not None and quantity is not None and quantity > capacity:
            add(
                "medical",
                "cold_chain_capacity_exceeded",
                f"{chain['item']}: {quantity:g} units need cold storage but capacity is {capacity:g}.",
                chain.get("source_message_ids"),
            )

    patients = medical.get("patients_expected_per_day")
    clinic_capacity = medical.get("clinic_capacity_per_day")
    if patients is not None and clinic_capacity is not None and patients > clinic_capacity:
        add(
            "medical",
            "clinic_capacity_exceeded",
            f"{patients:g} patients are expected per day but clinic capacity is {clinic_capacity:g}.",
            ledger.facts_of(facts, "medical", "medical_patients_expected")
            + ledger.facts_of(facts, "medical", "clinic_capacity_per_day"),
        )


def _check_budget(add, budget, plan) -> None:
    available = budget.get("available_funds")
    planned = budget.get("total_planned_cost")
    complete = budget.get("cost_complete", False)
    budget_sources = ledger.collect_sources(
        budget, plan.get("shelter"), plan.get("food"), plan.get("transport"), plan.get("medical")
    )

    if available is None:
        if planned:
            add(
                "budget",
                "budget_missing",
                f"Planned spending of {planned:g} has no recorded budget or donation to draw from.",
                budget_sources,
            )
        return

    if not complete:
        add(
            "budget",
            "budget_incomplete",
            "Some planned spending has no recorded price, so the budget total cannot be verified.",
            budget_sources,
            "warning",
        )

    if planned is not None and planned > available:
        add(
            "budget",
            "budget_exceeded",
            f"Planned spending is {planned:g} against available funds of {available:g} "
            f"(over by {planned - available:g}).",
            budget_sources,
        )

    for pool in budget.get("restricted_pools", []):
        if pool.get("within_limit") is False:
            add(
                "budget",
                "restricted_budget_exceeded",
                f"{pool['amount']:g} is restricted to {pool['purpose']} but "
                f"{pool['planned_spend']:g} is planned for it.",
                pool.get("source_message_ids"),
            )

    for limit in budget.get("category_limits", []):
        if limit.get("within_limit") is False:
            add(
                "budget",
                "category_limit_exceeded",
                f"{limit['category']} has a limit of {limit['amount']:g} but "
                f"{limit['planned_spend']:g} is planned.",
                limit.get("source_message_ids"),
            )


def _check_shifts(add, shifts, facts) -> None:
    duration = shifts.get("shift_duration_hours")
    max_hours = shifts.get("max_hours_per_volunteer_per_day")
    hours_per_day = shifts.get("volunteer_hours_per_day")
    shift_sources = ledger.facts_of(facts, "shifts", "shift_duration_hours") + ledger.facts_of(
        facts, "shifts", "max_hours_per_volunteer_per_day"
    )

    if duration is not None and max_hours is not None and duration > max_hours:
        add(
            "shifts",
            "shift_hours_exceeded",
            f"A {duration:g}-hour shift exceeds the {max_hours:g}-hour daily limit per volunteer.",
            shift_sources,
        )

    if hours_per_day is not None and max_hours is not None and hours_per_day > max_hours:
        add(
            "shifts",
            "volunteer_hours_exceeded",
            f"Covering every shift needs {hours_per_day:g} hours per volunteer per day, "
            f"above the {max_hours:g}-hour limit.",
            shift_sources,
        )

    total_volunteers = shifts.get("total_volunteers") or 0
    if not total_volunteers and (shifts.get("coverage") or shifts.get("unstaffed_shifts")):
        add(
            "shifts",
            "no_volunteers",
            "Shift coverage is required but no volunteers are available.",
            shifts.get("source_message_ids"),
        )

    for member in shifts.get("coverage", []):
        if member.get("shortfall"):
            medical_role = any(word in str(member.get("role", "")).lower() for word in MEDICAL_ROLE_WORDS)
            rule = "medical_coverage_shortfall" if medical_role else "volunteer_coverage_shortfall"
            add(
                "shifts",
                rule,
                f"{member['role']} needs {member['required_per_shift']:g} per shift but only "
                f"{member['available_per_shift']:g} are available.",
                member.get("source_message_ids"),
            )

    if shifts.get("unstaffed_shifts"):
        add(
            "shifts",
            "unstaffed_shifts",
            f"{shifts['unstaffed_shifts']:g} shift(s) per day cannot be staffed with "
            f"{total_volunteers:g} volunteers.",
            shifts.get("source_message_ids"),
        )


def _check_ledger(add, facts) -> None:
    """Surface unresolved conflicts and schema-external facts for review."""
    for fact in facts:
        if fact.get("status") == "conflict":
            add(
                fact.get("area", ""),
                "unresolved_conflict",
                fact.get("reason") or "Conflicting values need review.",
                fact.get("source_message_ids"),
                "warning",
            )
        elif fact.get("status") == "review":
            add(
                fact.get("area", ""),
                "unsupported_fact_type",
                fact.get("reason") or "Fact type is outside the operational schema.",
                fact.get("source_message_ids"),
                "warning",
            )
