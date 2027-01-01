"""0/1 Knapsack Dynamic Programming vs Greedy ratio comparison for optimal personnel & supplies."""

from __future__ import annotations

from typing import Any

VOLUNTEER_SKILL_COSTS: dict[str, dict[str, int]] = {
    "Medical":      {"value": 9, "cost": 4},
    "NDRF":         {"value": 10, "cost": 5},
    "Rescue":       {"value": 8, "cost": 3},
    "Logistics":    {"value": 6, "cost": 2},
    "Firefighting": {"value": 9, "cost": 4},
    "Search":       {"value": 7, "cost": 3},
    "Transport":    {"value": 5, "cost": 2},
    "Comms":        {"value": 6, "cost": 3},
}

DISASTER_SKILL_AFFINITY: dict[str, set[str]] = {
    "Fire":       {"Firefighting", "Medical", "Rescue"},
    "Flood":      {"NDRF", "Rescue", "Logistics", "Medical"},
    "Earthquake": {"NDRF", "Rescue", "Search", "Medical"},
    "Medical":    {"Medical", "Transport", "Comms"},
    "Landslide":  {"Search", "Rescue", "NDRF", "Transport"},
    "Accident":   {"Medical", "Rescue", "Transport"},
}

DISASTER_RESOURCE_BUDGETS: dict[str, int] = {
    "Fire": 12, "Flood": 15, "Earthquake": 18, "Medical": 10, "Landslide": 14, "Accident": 8, "Default": 10,
}

SUPPLY_PROFILES: dict[str, dict[str, int]] = {
    "Water": {"value": 9, "weight": 5}, "Blankets": {"value": 6, "weight": 3},
    "First Aid": {"value": 8, "weight": 2}, "Food": {"value": 7, "weight": 4},
    "Ropes": {"value": 5, "weight": 2}, "Flashlights": {"value": 6, "weight": 1},
    "Stretchers": {"value": 8, "weight": 4}, "Fire Gear": {"value": 9, "weight": 5},
    "Oxygen": {"value": 10, "weight": 6}, "Sandbags": {"value": 7, "weight": 5},
}


def _score_items(volunteers: list[dict[str, Any]], disaster_type: str) -> list[dict[str, Any]]:
    preferred = DISASTER_SKILL_AFFINITY.get(disaster_type, set())
    items = []
    for v in volunteers:
        prof = VOLUNTEER_SKILL_COSTS.get(v["group"], {"value": 5, "cost": 2})
        bonus = 3 if v["group"] in preferred else 0
        items.append({
            "id": v["id"],
            "name": v["name"],
            "group": v["group"],
            "location": v.get("location", ""),
            "value": prof["value"] + bonus,
            "skill_match": v["group"] in preferred,
            "cost": prof["cost"],
            "ratio": round((prof["value"] + bonus) / prof["cost"], 2),
        })
    return items


def greedy_knapsack(items: list[dict[str, Any]], budget: int) -> dict[str, Any]:
    """Greedy heuristic sorted by value/cost ratio — O(n log n), NOT guaranteed optimal for 0/1."""
    ordered = sorted(items, key=lambda x: (-x["ratio"], -x["value"], x["cost"], x["id"]))
    selected, used, val = [], 0, 0
    for it in ordered:
        if used + it["cost"] <= budget:
            selected.append(it)
            used += it["cost"]
            val += it["value"]
    return {"selected": selected, "total_value": val, "total_cost": used, "budget": budget}


def knapsack_optimize(volunteers: list[dict[str, Any]], disaster_type: str, max_budget: int | None = None) -> dict[str, Any]:
    """0/1 Knapsack DP (O(n * W)) with side-by-side Greedy heuristic comparison."""
    budget = int(max_budget) if max_budget and max_budget > 0 else DISASTER_RESOURCE_BUDGETS.get(disaster_type, DISASTER_RESOURCE_BUDGETS["Default"])
    if not volunteers:
        return {"selected": [], "total_value": 0, "total_cost": 0, "budget": budget, "dp_cells": 0, "greedy": {"selected": [], "total_value": 0, "total_cost": 0}, "dp_advantage": 0}

    items = _score_items(volunteers, disaster_type)
    n = len(items)
    dp = [[0] * (budget + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        cost, val = items[i - 1]["cost"], items[i - 1]["value"]
        for w in range(budget + 1):
            skip = dp[i - 1][w]
            take = (dp[i - 1][w - cost] + val) if cost <= w else -1
            dp[i][w] = take if take > skip else skip

    selected: list[dict[str, Any]] = []
    w = budget
    for i in range(n, 0, -1):
        if dp[i][w] != dp[i - 1][w]:
            selected.append(items[i - 1])
            w -= items[i - 1]["cost"]
    selected.reverse()

    dp_val = dp[n][budget]
    dp_cost = sum(x["cost"] for x in selected)
    gr = greedy_knapsack(items, budget)
    return {
        "selected": selected,
        "total_value": dp_val,
        "total_cost": dp_cost,
        "budget": budget,
        "dp_cells": n * (budget + 1),
        "considered_count": n,
        "greedy": gr,
        "dp_advantage": dp_val - gr["total_value"],
    }


def get_supplies_allocation(supplies_list: list[str], capacity: int = 20) -> dict[str, Any]:
    items = []
    for raw in supplies_list:
        s = raw.strip()
        if not s:
            continue
        prof = SUPPLY_PROFILES.get(s, {"value": 5, "weight": 2})
        items.append({"name": s, **prof})
    n, cap = len(items), max(1, int(capacity))
    if n == 0:
        return {"selected_supplies": [], "total_weight": 0, "total_value": 0, "capacity": cap}
    dp = [[0] * (cap + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        wt, val = items[i - 1]["weight"], items[i - 1]["value"]
        for w in range(cap + 1):
            dp[i][w] = max(dp[i - 1][w], dp[i - 1][w - wt] + val) if wt <= w else dp[i - 1][w]
    selected, w = [], cap
    for i in range(n, 0, -1):
        if dp[i][w] != dp[i - 1][w]:
            selected.append(items[i - 1])
            w -= items[i - 1]["weight"]
    selected.reverse()
    return {
        "selected_supplies": [x["name"] for x in selected],
        "total_weight": sum(x["weight"] for x in selected),
        "total_value": dp[n][cap],
        "capacity": cap,
    }
