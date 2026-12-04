"""Deterministic planner for the six operational areas.

The language model only supplies facts.  Every number in the plan is computed
here with plain Python so the result can be explained and checked by hand.
The plan covers the five-day operation required by the project brief; a
duration stated in the messages overrides the brief and is flagged.
"""

from __future__ import annotations

import math

from . import facts as ledger

HORIZON_DAYS = 5
CAMP_HOURS_ASSUMED = 24


def build_plan(facts) -> dict:
    """Build the complete six-area plan from the fact ledger."""
    plan: dict = {}
    plan["shelter"] = _build_shelter(facts)
    plan["food"] = _build_food(facts, plan["shelter"])
    plan["medical"] = _build_medical(facts, plan["shelter"])
    plan["transport"] = _build_transport(facts, plan["food"], plan["medical"])
    plan["budget"] = _build_budget(facts, plan)
    plan["shifts"] = _build_shifts(facts, plan["shelter"])
    return plan


# ---------------------------------------------------------------------------
# Shelter
# ---------------------------------------------------------------------------


def _build_shelter(facts) -> dict:
    missing: list[str] = []
    assumptions: list[str] = []
    used: list[dict] = []

    people_fact = ledger.one(facts, "shelter", "affected_people")
    families_fact = ledger.one(facts, "shelter", "affected_families")
    household_fact = ledger.one(facts, "shelter", "people_per_family")
    duration_fact = ledger.one(facts, "shelter", "shelter_duration_days")
    used.extend([people_fact, families_fact, household_fact, duration_fact])

    people = ledger.numeric(people_fact)
    families = ledger.numeric(families_fact)
    household = ledger.numeric(household_fact)

    if people is None and families is not None and household:
        people = families * household
        assumptions.append(
            f"Displaced people estimated as {families:g} families x {household:g} people per family."
        )
    if families is None and people is not None and household:
        families = people / household
        assumptions.append(f"Displaced families estimated from people and average household size.")

    if people is None:
        missing.append("No message states how many people need shelter.")
    if families is None:
        missing.append("No message states how many families need shelter.")

    capacity_facts = ledger.facts_of(facts, "shelter", "shelter_capacity")
    site_capacity_facts = ledger.facts_of(facts, "shelter", "shelter_site_capacity")
    used.extend(capacity_facts + site_capacity_facts)

    sites = [
        {
            "site": fact.get("subject") or "unnamed site",
            "capacity": _round(ledger.numeric(fact)),
            "source_message_ids": fact.get("source_message_ids", []),
        }
        for fact in site_capacity_facts
    ]

    capacity = None
    if capacity_facts:
        capacity = sum(ledger.numeric(fact) or 0 for fact in capacity_facts)
        if site_capacity_facts:
            assumptions.append(
                "Combined shelter capacity was stated explicitly; per-site capacities are shown for information."
            )
    elif site_capacity_facts:
        capacity = sum(ledger.numeric(fact) or 0 for fact in site_capacity_facts)
    else:
        missing.append("No verified shelter capacity is reported.")

    gap = None
    if people is not None and capacity is not None:
        gap = people - capacity

    new_capacity_fact = ledger.one(facts, "shelter", "new_site_capacity")
    used.append(new_capacity_fact)
    new_site_capacity = ledger.numeric(new_capacity_fact)

    additional_sites = None
    if gap is not None and gap <= 0:
        additional_sites = 0
    elif gap is not None and gap > 0 and new_site_capacity:
        additional_sites = math.ceil(gap / new_site_capacity)
    elif gap is not None and gap > 0:
        missing.append("Capacity is short and no capacity for an additional site is stated.")

    separation_fact = ledger.one(facts, "shelter", "separate_facilities_required")
    separation_people_fact = ledger.one(facts, "shelter", "separation_people")
    separated_capacity_fact = ledger.one(facts, "shelter", "separated_shelter_capacity")
    used.extend([separation_fact, separation_people_fact, separated_capacity_fact])

    separation_required = bool(separation_fact and separation_fact.get("value") is True)
    separation_people = ledger.numeric(separation_people_fact)
    separated_capacity = ledger.numeric(separated_capacity_fact)

    if separation_required and separation_people is None:
        missing.append("Separated shelter is required but the number of people needing it is not stated.")
    if separation_required and separated_capacity is None:
        missing.append("Separated shelter is required but no separated capacity is reported.")

    items = [
        {
            "item": fact.get("subject") or "unspecified",
            "quantity": _round(ledger.numeric(fact)),
            "unit": fact.get("unit", ""),
            "source_message_ids": fact.get("source_message_ids", []),
        }
        for fact in ledger.facts_of(facts, "shelter", "shelter_item")
    ]
    conditions = [
        {
            "site": fact.get("subject") or "unspecified",
            "condition": fact.get("value", ""),
            "source_message_ids": fact.get("source_message_ids", []),
        }
        for fact in ledger.facts_of(facts, "shelter", "shelter_condition")
    ]

    duration = ledger.numeric(duration_fact)
    if duration is None:
        duration = HORIZON_DAYS
        assumptions.append("The five-day planning horizon from the project brief is used (no duration was stated).")
    used.extend(ledger.facts_of(facts, "shelter", "shelter_item"))
    used.extend(ledger.facts_of(facts, "shelter", "shelter_condition"))

    plan = _shell("shelter", missing, assumptions, used)
    plan.update(
        {
            "total_people": _round(people, 0),
            "total_families": _round(families, 0),
            "average_household_size": _round(household),
            "capacity_people": _round(capacity, 0),
            "capacity_gap_people": _round(gap, 0),
            "additional_sites_needed": additional_sites,
            "new_site_capacity": _round(new_site_capacity, 0),
            "duration_days": _round(duration, 0),
            "sites": sites,
            "separation_required": separation_required,
            "separation_people": _round(separation_people, 0),
            "separated_capacity_people": _round(separated_capacity, 0),
            "items": items,
            "conditions": conditions,
        }
    )
    plan["cost"] = _shelter_cost(facts, additional_sites)
    return plan


def _shelter_cost(facts, additional_sites):
    if additional_sites == 0:
        return 0
    if not additional_sites:
        return None
    unit_costs = _unit_cost_map(facts)
    unit_cost = unit_costs.get("shelter site") or unit_costs.get("shelter")
    price = ledger.numeric(unit_cost)
    if price is None:
        return None
    return _round(additional_sites * price)


# ---------------------------------------------------------------------------
# Food
# ---------------------------------------------------------------------------


def _build_food(facts, shelter) -> dict:
    missing: list[str] = []
    assumptions: list[str] = []
    used: list[dict] = []

    people = shelter.get("total_people")
    families = shelter.get("total_families")

    beneficiaries_fact = ledger.one(facts, "food", "food_beneficiaries")
    used.append(beneficiaries_fact)
    if beneficiaries_fact:
        beneficiaries = ledger.numeric(beneficiaries_fact)
    elif people is not None:
        beneficiaries = float(people)
        assumptions.append("Food beneficiaries assumed equal to the displaced people count.")
    else:
        beneficiaries = None
        missing.append("No food beneficiary count is available.")

    per_person_day = ledger.by_subject(facts, "food", "ration_per_person_per_day")
    per_family_day = ledger.by_subject(facts, "food", "ration_per_family_per_day")
    per_person_total = ledger.by_subject(facts, "food", "ration_per_person_total")
    stock = ledger.by_subject(facts, "food", "food_stock")
    used.extend(list(per_person_day.values()) + list(per_family_day.values()))
    used.extend(list(per_person_total.values()) + list(stock.values()))

    item_names = sorted(set(per_person_day) | set(per_family_day) | set(per_person_total) | set(stock))
    unit_costs = _unit_cost_map(facts)
    items = []
    unpriced = False
    missing_people_noted = False

    for item_name in item_names:
        label = item_name or "unspecified"
        required = None
        unit = ""

        person_rate = per_person_day.get(item_name)
        family_rate = per_family_day.get(item_name)
        total_rate = per_person_total.get(item_name)

        if person_rate:
            unit = person_rate.get("unit", "")
            if beneficiaries is not None:
                required = (ledger.numeric(person_rate) or 0) * beneficiaries * HORIZON_DAYS
            elif not missing_people_noted:
                missing.append("A per-person ration is stated but the number of beneficiaries is unknown.")
                missing_people_noted = True
        if family_rate and required is None:
            unit = unit or family_rate.get("unit", "")
            if families is not None:
                required = (ledger.numeric(family_rate) or 0) * families * HORIZON_DAYS
            elif not missing_people_noted:
                missing.append("A per-family ration is stated but the number of families is unknown.")
                missing_people_noted = True
        if total_rate and required is None:
            unit = unit or total_rate.get("unit", "")
            if beneficiaries is not None:
                required = (ledger.numeric(total_rate) or 0) * beneficiaries
            elif not missing_people_noted:
                missing.append("A total ration is stated but the number of beneficiaries is unknown.")
                missing_people_noted = True

        stock_fact = stock.get(item_name)
        stock_quantity = ledger.numeric(stock_fact) if stock_fact else None
        if stock_fact and not unit:
            unit = stock_fact.get("unit", "")

        shortfall = None
        if required is not None and stock_quantity is not None:
            shortfall = max(required - stock_quantity, 0)

        cost, cost_note = (None, None)
        if shortfall:
            cost, cost_note = _cost_for(unit_costs, item_name, unit, shortfall)
            if cost is None:
                unpriced = True
                if cost_note:
                    missing.append(cost_note)

        items.append(
            {
                "item": label,
                "required": _round(required, 0),
                "unit": unit,
                "stock": _round(stock_quantity, 0),
                "shortfall": _round(shortfall, 0),
                "unit_cost": _round(ledger.numeric(unit_costs.get(item_name.strip().lower()))),
                "cost": _round(cost),
                "source_message_ids": ledger.collect_sources(
                    person_rate, family_rate, total_rate, stock_fact,
                    unit_costs.get(item_name.strip().lower()),
                ),
            }
        )

    meals_fact = ledger.one(facts, "food", "meals_per_person_per_day")
    used.append(meals_fact)
    meals_per_day = ledger.numeric(meals_fact)
    total_meals = None
    if meals_per_day is not None and beneficiaries is not None:
        total_meals = meals_per_day * beneficiaries * HORIZON_DAYS
    elif meals_per_day is not None:
        missing.append("A meal requirement is stated but the number of beneficiaries is unknown.")

    special_diets = [
        {
            "group": fact.get("subject") or "unspecified",
            "people": _round(ledger.numeric(fact), 0),
            "source_message_ids": fact.get("source_message_ids", []),
        }
        for fact in ledger.facts_of(facts, "food", "special_diet_requirement")
    ]
    used.extend(ledger.facts_of(facts, "food", "special_diet_requirement"))

    total_cost = None
    if items:
        costs = [item["cost"] for item in items if item["shortfall"]]
        if all(cost is not None for cost in costs):
            total_cost = sum(costs)
        else:
            total_cost = None
    else:
        total_cost = 0

    plan = _shell("food", missing, assumptions, used)
    plan.update(
        {
            "beneficiaries": _round(beneficiaries, 0),
            "meals_per_person_per_day": _round(meals_per_day),
            "total_meals": _round(total_meals, 0),
            "items": items,
            "special_diets": special_diets,
        }
    )
    plan["cost"] = _round(total_cost)
    plan["cost_complete"] = total_cost is not None
    return plan


# ---------------------------------------------------------------------------
# Medical
# ---------------------------------------------------------------------------


def _build_medical(facts, shelter) -> dict:
    missing: list[str] = []
    assumptions: list[str] = []
    used: list[dict] = []

    people = shelter.get("total_people")
    available = ledger.by_subject(facts, "medical", "medical_staff")
    explicit_required = ledger.by_subject(facts, "medical", "medical_staff_required")
    ratios = ledger.by_subject(facts, "medical", "medical_staff_coverage_ratio")
    used.extend(list(available.values()) + list(explicit_required.values()) + list(ratios.values()))

    roles = sorted(set(available) | set(explicit_required) | set(ratios))
    staff = []
    for role in roles:
        available_count = ledger.numeric(available.get(role))
        required_count = ledger.numeric(explicit_required.get(role))
        ratio = ledger.numeric(ratios.get(role))
        if required_count is None and ratio and people is not None:
            required_count = math.ceil(people / ratio)
        elif required_count is None and ratio and people is None:
            missing.append("A medical coverage ratio is stated but the population is unknown.")
        shortfall = None
        if required_count is not None and available_count is not None:
            shortfall = max(required_count - available_count, 0)
        staff.append(
            {
                "role": role or "unspecified",
                "available": _round(available_count, 0),
                "required": _round(required_count, 0),
                "shortfall": _round(shortfall, 0),
                "source_message_ids": ledger.collect_sources(
                    available.get(role), explicit_required.get(role), ratios.get(role)
                ),
            }
        )

    if not roles:
        missing.append("No medical staffing requirement or coverage ratio is stated.")

    stock = ledger.by_subject(facts, "medical", "medical_supply")
    per_day = ledger.by_subject(facts, "medical", "medical_supply_per_day")
    used.extend(list(stock.values()) + list(per_day.values()))
    unit_costs = _unit_cost_map(facts)
    supply_items = sorted(set(stock) | set(per_day))
    supplies = []
    procurement_unpriced = False

    for item_name in supply_items:
        stock_fact = stock.get(item_name)
        per_day_fact = per_day.get(item_name)
        stock_quantity = ledger.numeric(stock_fact)
        daily_use = ledger.numeric(per_day_fact)
        unit = (stock_fact or per_day_fact or {}).get("unit", "")

        coverage_days = None
        procurement = None
        if stock_quantity is not None and daily_use:
            coverage_days = stock_quantity / daily_use
        if daily_use is not None:
            procurement = max(daily_use * HORIZON_DAYS - (stock_quantity or 0), 0)

        cost = None
        if procurement:
            cost, cost_note = _cost_for(unit_costs, item_name, unit, procurement)
            if cost is None:
                procurement_unpriced = True
                if cost_note:
                    missing.append(cost_note)
        elif procurement == 0:
            cost = 0

        supplies.append(
            {
                "item": item_name or "unspecified",
                "stock": _round(stock_quantity, 0),
                "per_day": _round(daily_use, 0),
                "coverage_days": _round(coverage_days),
                "procurement_needed": _round(procurement, 0),
                "unit": unit,
                "cost": _round(cost),
                "source_message_ids": ledger.collect_sources(stock_fact, per_day_fact),
            }
        )

    procurement_costs = [item["cost"] for item in supplies if item["procurement_needed"]]
    if procurement_costs and all(cost is not None for cost in procurement_costs):
        procurement_cost = sum(procurement_costs)
    elif procurement_costs:
        procurement_cost = None
    else:
        procurement_cost = 0

    requirements = ledger.facts_of(facts, "medical", "cold_chain_requirement")
    store_temps = ledger.by_subject(facts, "medical", "cold_storage_temp_capability")
    store_caps = ledger.by_subject(facts, "medical", "cold_storage_capacity")
    used.extend(requirements + list(store_temps.values()) + list(store_caps.values()))

    cold_chain = []
    for requirement in requirements:
        item_name = requirement.get("subject") or "unspecified"
        required_temp = ledger.numeric(requirement)

        store_name = ""
        store_temp = None
        store_capacity = None
        if item_name in store_temps:
            store_name = item_name
            store_temp = ledger.numeric(store_temps[item_name])
            store_capacity = ledger.numeric(store_caps.get(item_name))
        elif store_temps:
            # No name match: use the coldest available store (lowest max temperature).
            store_name = min(store_temps, key=lambda name: ledger.numeric(store_temps[name]) or float("inf"))
            store_temp = ledger.numeric(store_temps[store_name])
            store_capacity = ledger.numeric(store_caps.get(store_name))

        storage_quantity = ledger.numeric(stock.get(item_name)) if stock.get(item_name) else None
        cold_chain.append(
            {
                "item": item_name,
                "required_max_temp": _round(required_temp),
                "store": store_name or "none recorded",
                "store_max_temp": _round(store_temp),
                "storage_capacity": _round(store_capacity),
                "quantity_to_store": _round(storage_quantity),
                "verified": bool(store_temp is not None and required_temp is not None and store_temp <= required_temp),
                "source_message_ids": ledger.collect_sources(
                    requirement, store_temps.get(store_name), store_caps.get(store_name)
                ),
            }
        )

    patients_fact = ledger.one(facts, "medical", "medical_patients_expected")
    clinic_fact = ledger.one(facts, "medical", "clinic_capacity_per_day")
    vaccination_fact = ledger.one(facts, "medical", "vaccination_target")
    used.extend([patients_fact, clinic_fact, vaccination_fact])

    if not roles and not supplies:
        missing.append("No medical capacity, staff or supplies are reported.")

    plan = _shell("medical", missing, assumptions, used)
    plan.update(
        {
            "staff": staff,
            "supplies": supplies,
            "cold_chain": cold_chain,
            "patients_expected_per_day": _round(ledger.numeric(patients_fact), 0),
            "clinic_capacity_per_day": _round(ledger.numeric(clinic_fact), 0),
            "vaccination_target": _round(ledger.numeric(vaccination_fact), 0),
        }
    )
    plan["cost"] = _round(procurement_cost)
    plan["cost_complete"] = procurement_cost is not None and not procurement_unpriced
    return plan


# ---------------------------------------------------------------------------
# Transport
# ---------------------------------------------------------------------------


def _build_transport(facts, food, medical) -> dict:
    missing: list[str] = []
    assumptions: list[str] = []
    used: list[dict] = []

    explicit_cargo = ledger.one(facts, "transport", "total_cargo_kg")
    used.append(explicit_cargo)

    computed_cargo = 0.0
    cargo_known = False
    for item in food.get("items", []):
        if str(item.get("unit", "")).strip().lower() == "kg" and item.get("required") is not None:
            computed_cargo += float(item["required"])
            cargo_known = True
    for item in medical.get("supplies", []):
        if str(item.get("unit", "")).strip().lower() == "kg":
            quantity = item.get("stock")
            if quantity is None:
                quantity = item.get("procurement_needed")
            if quantity is not None:
                computed_cargo += float(quantity)
                cargo_known = True

    if explicit_cargo is not None:
        cargo_kg = ledger.numeric(explicit_cargo)
        assumptions.append("Total cargo comes from an explicit message rather than a computed sum.")
        cargo_known = True
    else:
        cargo_kg = computed_cargo if cargo_known else None

    daily_cargo = cargo_kg / HORIZON_DAYS if cargo_kg is not None else None

    available = ledger.by_subject(facts, "transport", "vehicle_available")
    capacities = ledger.by_subject(facts, "transport", "vehicle_capacity")
    trips_per_day = ledger.by_subject(facts, "transport", "trips_per_day")
    used.extend(list(available.values()) + list(capacities.values()) + list(trips_per_day.values()))

    names = sorted(set(available) | set(capacities) | set(trips_per_day))
    vehicle_types = []
    total_trips = 0
    total_vehicles_needed = 0
    total_vehicles_available = 0
    trips_complete = bool(names)
    vehicles_complete = bool(names)

    for name in names:
        count = ledger.numeric(available.get(name))
        capacity_fact = capacities.get(name)
        capacity = ledger.numeric(capacity_fact)
        capacity_unit = (capacity_fact or {}).get("unit", "kg") or "kg"
        trips = ledger.numeric(trips_per_day.get(name))
        if trips is None and capacity is not None:
            trips = 1
            assumptions.append(
                f"Assumed one trip per day for vehicle type {name or 'unspecified'} (no trips-per-day value stated)."
            )

        trips_needed = None
        vehicles_needed = None
        if daily_cargo is not None and capacity and capacity_unit.lower() == "kg":
            trips_needed = math.ceil(daily_cargo / capacity)
            if trips:
                vehicles_needed = math.ceil(trips_needed / trips)
        elif capacity_unit.lower() != "kg":
            missing.append(
                f"Vehicle type {name or 'unspecified'} has capacity in {capacity_unit}; cargo trip planning needs kg capacity."
            )

        if count is not None:
            total_vehicles_available += count
        if trips_needed is None:
            trips_complete = False
        else:
            total_trips += trips_needed
        if vehicles_needed is None:
            vehicles_complete = False
        else:
            total_vehicles_needed += vehicles_needed

        vehicle_types.append(
            {
                "type": name or "unspecified",
                "available": _round(count, 0),
                "capacity": _round(capacity),
                "capacity_unit": capacity_unit,
                "trips_per_day": _round(trips),
                "trips_needed_per_day": trips_needed,
                "vehicles_needed": vehicles_needed,
                "source_message_ids": ledger.collect_sources(
                    available.get(name), capacity_fact, trips_per_day.get(name)
                ),
            }
        )

    if cargo_kg is None:
        missing.append("Total relief cargo in kg cannot be computed from the messages.")
    if not names:
        missing.append("No vehicles or vehicle capacity are reported.")
    elif any(vehicle["trips_needed_per_day"] is None for vehicle in vehicle_types):
        missing.append("Vehicle capacity or cargo weight is missing, so trips could not be computed.")

    routes = []
    for name, fact in ledger.by_subject(facts, "transport", "route_weight_limit").items():
        routes.append(
            {
                "route": name or "unspecified",
                "weight_limit_kg": _round(ledger.numeric(fact)),
                "closed": None,
                "distance_km": None,
                "restriction": "",
                "source_message_ids": fact.get("source_message_ids", []),
            }
        )
    route_index = {route["route"]: route for route in routes}

    for name, fact in ledger.by_subject(facts, "transport", "route_closed").items():
        route = route_index.setdefault(
            name or "unspecified",
            {
                "route": name or "unspecified",
                "weight_limit_kg": None,
                "closed": None,
                "distance_km": None,
                "restriction": "",
                "source_message_ids": [],
            },
        )
        route["closed"] = bool(fact.get("value"))
        route["source_message_ids"] = ledger.collect_sources(route, fact)

    for name, fact in ledger.by_subject(facts, "transport", "route_distance_km").items():
        route = route_index.setdefault(
            name or "unspecified",
            {
                "route": name or "unspecified",
                "weight_limit_kg": None,
                "closed": None,
                "distance_km": None,
                "restriction": "",
                "source_message_ids": [],
            },
        )
        route["distance_km"] = _round(ledger.numeric(fact))
        route["source_message_ids"] = ledger.collect_sources(route, fact)

    for name, fact in ledger.by_subject(facts, "transport", "route_restriction").items():
        route = route_index.setdefault(
            name or "unspecified",
            {
                "route": name or "unspecified",
                "weight_limit_kg": None,
                "closed": None,
                "distance_km": None,
                "restriction": "",
                "source_message_ids": [],
            },
        )
        route["restriction"] = str(fact.get("value") or "")
        route["source_message_ids"] = ledger.collect_sources(route, fact)

    routes = sorted(route_index.values(), key=lambda route: route["route"])
    used.extend(ledger.facts_of(facts, "transport", "route_weight_limit"))
    used.extend(ledger.facts_of(facts, "transport", "route_closed"))
    used.extend(ledger.facts_of(facts, "transport", "route_distance_km"))
    used.extend(ledger.facts_of(facts, "transport", "route_restriction"))

    fuel_quantities = {vehicle["type"]: vehicle.get("trips_needed_per_day") for vehicle in vehicle_types}
    hire_quantities = {vehicle["type"]: vehicle.get("vehicles_needed") for vehicle in vehicle_types}
    fuel_cost = _transport_component_cost(facts, "fuel_cost_per_trip", fuel_quantities)
    hire_cost = _transport_component_cost(
        facts, "vehicle_cost_per_day", hire_quantities, horizon=HORIZON_DAYS
    )

    if cargo_kg == 0:
        total_cost = 0
    elif fuel_cost is None and hire_cost is None:
        total_cost = None
    else:
        total_cost = (fuel_cost or 0) + (hire_cost or 0)
        if fuel_cost is None or hire_cost is None:
            assumptions.append(
                "Transport cost includes only the cost components that the messages record."
            )

    plan = _shell("transport", missing, assumptions, used)
    plan.update(
        {
            "cargo_kg": _round(cargo_kg, 0),
            "daily_cargo_kg": _round(daily_cargo, 0),
            "vehicle_types": vehicle_types,
            "total_trips_needed_per_day": total_trips if trips_complete and names else None,
            "vehicles_needed": total_vehicles_needed if vehicles_complete and names else None,
            "vehicles_available": total_vehicles_available if names else None,
            "routes": routes,
            "fuel_cost": _round(fuel_cost),
            "hire_cost": _round(hire_cost),
        }
    )
    plan["cost"] = _round(total_cost)
    plan["cost_complete"] = total_cost is not None
    return plan


def _transport_component_cost(facts, fact_type, quantities, horizon=1):
    """Cost per vehicle type from a recorded price, or ``None`` if unknown.

    A price with no subject applies to every vehicle type.  When any required
    quantity or price is missing the component is reported as unknown rather
    than guessed.
    """
    costs = ledger.by_subject(facts, "transport", fact_type)
    if not quantities or not costs:
        return None

    generic = ledger.numeric(costs.get(""))
    if generic is not None:
        if any(quantity is None for quantity in quantities.values()):
            return None
        return sum(quantities.values()) * generic * horizon

    total = 0.0
    matched = False
    for name, quantity in quantities.items():
        price_fact = costs.get(name)
        if price_fact is None or quantity is None:
            return None
        price = ledger.numeric(price_fact)
        if price is None:
            return None
        total += price * quantity * horizon
        matched = True
    return total if matched else None


# ---------------------------------------------------------------------------
# Budget
# ---------------------------------------------------------------------------


def _build_budget(facts, plan) -> dict:
    missing: list[str] = []
    assumptions: list[str] = []
    used: list[dict] = []

    total_fact = ledger.one(facts, "budget", "total_budget")
    donations = ledger.facts_of(facts, "budget", "donation")
    used.append(total_fact)
    used.extend(donations)

    total_budget = ledger.numeric(total_fact)
    donation_total = sum(ledger.numeric(fact) or 0 for fact in donations)
    if total_budget is not None:
        available = total_budget
    elif donations:
        available = donation_total
        assumptions.append("No total budget was stated; recorded donations are treated as the available pool.")
    else:
        available = None
        missing.append("No total budget or donation is reported.")

    planned_costs = {
        "shelter": plan["shelter"].get("cost"),
        "food": plan["food"].get("cost"),
        "transport": plan["transport"].get("cost"),
        "medical": plan["medical"].get("cost"),
    }
    incomplete_costs = [area for area, cost in planned_costs.items() if cost is None]

    if incomplete_costs:
        total_planned = sum(cost for cost in planned_costs.values() if cost is not None)
        missing.append(
            "Spending cannot be fully costed; missing prices for: " + ", ".join(incomplete_costs) + "."
        )
    else:
        total_planned = sum(planned_costs.values())

    remaining = None
    if available is not None and not incomplete_costs:
        remaining = available - total_planned

    restricted_pools = []
    for purpose, fact in ledger.by_subject(facts, "budget", "restricted_budget").items():
        area = _area_for_purpose(purpose)
        spend = planned_costs.get(area) if area else None
        amount = ledger.numeric(fact)
        restricted_pools.append(
            {
                "purpose": purpose or "unspecified",
                "amount": _round(amount),
                "matched_area": area,
                "planned_spend": _round(spend),
                "within_limit": None if amount is None or spend is None else spend <= amount,
                "source_message_ids": fact.get("source_message_ids", []),
            }
        )
        used.append(fact)

    category_limits = []
    for category, fact in ledger.by_subject(facts, "budget", "expense_category_limit").items():
        area = _area_for_purpose(category)
        spend = planned_costs.get(area) if area else None
        amount = ledger.numeric(fact)
        category_limits.append(
            {
                "category": category or "unspecified",
                "amount": _round(amount),
                "matched_area": area,
                "planned_spend": _round(spend),
                "within_limit": None if amount is None or spend is None else spend <= amount,
                "source_message_ids": fact.get("source_message_ids", []),
            }
        )
        used.append(fact)

    if available is None and total_planned:
        missing.append("Spending is planned but no budget pool is recorded.")

    plan_shell = _shell("budget", missing, assumptions, used)
    plan_shell.update(
        {
            "available_funds": _round(available),
            "total_budget": _round(total_budget),
            "donations": _round(donation_total),
            "donation_sources": [
                {
                    "donor": fact.get("subject") or "unspecified",
                    "amount": _round(ledger.numeric(fact)),
                    "source_message_ids": fact.get("source_message_ids", []),
                }
                for fact in donations
            ],
            "planned_costs": {area: _round(cost) for area, cost in planned_costs.items()},
            "total_planned_cost": _round(total_planned),
            "remaining_funds": _round(remaining),
            "restricted_pools": restricted_pools,
            "category_limits": category_limits,
            "cost_complete": not incomplete_costs,
        }
    )
    plan_shell["cost"] = 0
    return plan_shell


def _area_for_purpose(purpose):
    text_value = str(purpose or "").strip().lower()
    if text_value in ledger.AREAS:
        return text_value
    return ledger.AREA_ALIASES.get(text_value)


# ---------------------------------------------------------------------------
# Volunteer shifts
# ---------------------------------------------------------------------------


def _build_shifts(facts, shelter) -> dict:
    missing: list[str] = []
    assumptions: list[str] = []
    used: list[dict] = []

    volunteer_facts = ledger.by_subject(facts, "shifts", "volunteer_count")
    used.extend(volunteer_facts.values())
    volunteers = [
        {
            "role": role or "general",
            "count": _round(ledger.numeric(fact), 0),
            "source_message_ids": fact.get("source_message_ids", []),
        }
        for role, fact in sorted(volunteer_facts.items())
    ]
    total_volunteers = sum((ledger.numeric(fact) or 0) for fact in volunteer_facts.values())

    max_hours_fact = ledger.one(facts, "shifts", "max_hours_per_volunteer_per_day")
    duration_fact = ledger.one(facts, "shifts", "shift_duration_hours")
    camp_hours_fact = ledger.one(facts, "shifts", "camp_operating_hours_per_day")
    used.extend([max_hours_fact, duration_fact, camp_hours_fact])

    max_hours = ledger.numeric(max_hours_fact)
    shift_duration = ledger.numeric(duration_fact)
    camp_hours = ledger.numeric(camp_hours_fact)

    if shift_duration is None:
        missing.append("No shift length is stated.")
    if max_hours is None:
        missing.append("No maximum hours per volunteer per day is stated.")
    if camp_hours is None and shift_duration:
        camp_hours = CAMP_HOURS_ASSUMED
        assumptions.append("Camp assumed to need staffing 24 hours a day; no operating hours were stated.")
    if not volunteer_facts:
        missing.append("No volunteer numbers are stated.")

    shifts_per_day = None
    if camp_hours and shift_duration:
        shifts_per_day = math.ceil(camp_hours / shift_duration)

    volunteers_per_shift = None
    volunteer_hours_per_day = None
    unstaffed_shifts = None
    if shifts_per_day and total_volunteers:
        volunteers_per_shift = math.floor(total_volunteers / shifts_per_day)
        shifts_per_volunteer = math.ceil(shifts_per_day / total_volunteers)
        volunteer_hours_per_day = _round(shift_duration * shifts_per_volunteer, 2)
        unstaffed_shifts = max(shifts_per_day - total_volunteers, 0)
    elif shifts_per_day is not None:
        volunteers_per_shift = 0
        unstaffed_shifts = shifts_per_day

    coverage_facts = ledger.by_subject(facts, "shifts", "shift_coverage_requirement")
    role_requirements = ledger.by_subject(facts, "shifts", "volunteer_role_requirement")
    used.extend(list(coverage_facts.values()) + list(role_requirements.values()))

    roles = sorted(set(volunteer_facts) | set(coverage_facts) | set(role_requirements))
    coverage = []
    for role in roles:
        count = ledger.numeric(volunteer_facts.get(role))
        required_per_shift = ledger.numeric(coverage_facts.get(role))
        if required_per_shift is None and role_requirements.get(role):
            total_required = ledger.numeric(role_requirements[role])
            if total_required is not None and shifts_per_day:
                required_per_shift = math.ceil(total_required / shifts_per_day)
        available_per_shift = None
        if count is not None and shifts_per_day:
            available_per_shift = math.floor(count / shifts_per_day)
        shortfall = None
        if required_per_shift is not None and available_per_shift is not None:
            shortfall = max(required_per_shift - available_per_shift, 0)
        coverage.append(
            {
                "role": role or "general",
                "available_total": _round(count, 0),
                "available_per_shift": _round(available_per_shift, 0),
                "required_per_shift": _round(required_per_shift, 0),
                "shortfall": _round(shortfall, 0),
                "source_message_ids": ledger.collect_sources(
                    volunteer_facts.get(role), coverage_facts.get(role), role_requirements.get(role)
                ),
            }
        )

    plan = _shell("shifts", missing, assumptions, used)
    plan.update(
        {
            "volunteers": volunteers,
            "total_volunteers": _round(total_volunteers, 0),
            "camp_operating_hours_per_day": _round(camp_hours),
            "shift_duration_hours": _round(shift_duration),
            "max_hours_per_volunteer_per_day": _round(max_hours),
            "shifts_per_day": shifts_per_day,
            "volunteers_per_shift": _round(volunteers_per_shift, 0),
            "volunteer_hours_per_day": volunteer_hours_per_day,
            "unstaffed_shifts": unstaffed_shifts,
            "coverage": coverage,
        }
    )
    plan["cost"] = 0
    return plan


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _shell(area, missing, assumptions, used) -> dict:
    return {
        "area": area,
        "status": "incomplete" if missing else "complete",
        "source_message_ids": ledger.collect_sources(used),
        "assumptions": list(dict.fromkeys(assumptions)),
        "missing_information": list(dict.fromkeys(missing)),
        "violations": [],
    }


def _unit_cost_map(facts) -> dict:
    """Unit costs keyed by lower-case subject."""
    return {
        (fact.get("subject") or "").strip().lower(): fact
        for fact in ledger.facts_of(facts, "budget", "unit_cost")
    }


def _cost_for(unit_costs, subject, unit, quantity):
    """Cost for ``quantity`` units, only when the price unit matches."""
    fact = unit_costs.get((subject or "").strip().lower())
    if not fact:
        return None, None
    price = ledger.numeric(fact)
    if price is None:
        return None, None

    price_unit = str(fact.get("unit") or "").strip().lower()
    item_unit = str(unit or "").strip().lower()
    if price_unit and item_unit and price_unit not in (item_unit, f"per {item_unit}", f"per_{item_unit}", "unit"):
        return None, (
            f"Unit cost for {subject} is recorded per {price_unit} but the requirement is in {item_unit}."
        )
    return price * quantity, None


def _round(value, digits=2):
    if value is None:
        return None
    try:
        rounded = round(float(value), int(digits))
    except (TypeError, ValueError):
        return None
    # Whole numbers are stored as integers so plans and JSON outputs read cleanly.
    return int(rounded) if float(rounded).is_integer() else rounded
