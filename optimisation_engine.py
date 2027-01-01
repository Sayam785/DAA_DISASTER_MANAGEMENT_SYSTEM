"""Pure resource-planning optimizer (catalogs loaded from SQLite, ignores invalid supply text)."""

from __future__ import annotations

from typing import Any


def _score_items(
    volunteers: list[dict[str, Any]],
    skill_profiles: dict[str, dict[str, int]],
    preferred_skills: set[str],
    affinity_bonus: int = 3,
) -> list[dict[str, Any]]:
    items = []
    for v in volunteers:
        prof = skill_profiles.get(v["group"], {"value": 5, "cost": 2})
        bonus = affinity_bonus if v["group"] in preferred_skills else 0
        cost = max(1, int(prof["cost"]))
        val = int(prof["value"]) + bonus
        items.append({
            "id": v["id"],
            "name": v["name"],
            "group": v["group"],
            "location": v.get("location", ""),
            "value": val,
            "skill_match": v["group"] in preferred_skills,
            "cost": cost,
            "ratio": round(val / cost, 2),
        })
    return items


def greedy_knapsack(items: list[dict[str, Any]], budget: int) -> dict[str, Any]:
    ordered = sorted(items, key=lambda x: (-x["ratio"], -x["value"], x["cost"], x["id"]))
    selected, used, val = [], 0, 0
    for it in ordered:
        if used + it["cost"] <= budget:
            selected.append(it)
            used += it["cost"]
            val += it["value"]
    return {"selected": selected, "total_value": val, "total_cost": used, "budget": budget}


def knapsack_optimize(
    volunteers: list[dict[str, Any]],
    *,
    skill_profiles: dict[str, dict[str, int]],
    preferred_skills: set[str],
    budget: int,
    affinity_bonus: int = 3,
) -> dict[str, Any]:
    safe_budget = max(1, int(budget))
    if not volunteers:
        return {
            "selected": [], "total_value": 0, "total_cost": 0, "budget": safe_budget,
            "dp_cells": 0, "considered_count": 0,
            "greedy": {"selected": [], "total_value": 0, "total_cost": 0, "budget": safe_budget},
            "dp_advantage": 0,
        }

    items = _score_items(volunteers, skill_profiles, preferred_skills, affinity_bonus=affinity_bonus)
    n = len(items)
    dp = [[0] * (safe_budget + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        cost, val = items[i - 1]["cost"], items[i - 1]["value"]
        for w in range(safe_budget + 1):
            skip = dp[i - 1][w]
            take = (dp[i - 1][w - cost] + val) if cost <= w else -1
            dp[i][w] = take if take > skip else skip

    selected: list[dict[str, Any]] = []
    w = safe_budget
    for i in range(n, 0, -1):
        if dp[i][w] != dp[i - 1][w]:
            selected.append(items[i - 1])
            w -= items[i - 1]["cost"]
    selected.reverse()

    dp_val = dp[n][safe_budget]
    dp_cost = sum(x["cost"] for x in selected)
    gr = greedy_knapsack(items, safe_budget)
    return {
        "selected": selected,
        "total_value": dp_val,
        "total_cost": dp_cost,
        "budget": safe_budget,
        "dp_cells": n * (safe_budget + 1),
        "considered_count": n,
        "greedy": gr,
        "dp_advantage": dp_val - gr["total_value"],
    }


def get_supplies_allocation(
    supplies_list: list[str],
    supply_profiles: dict[str, dict[str, int]],
    *,
    capacity: int = 20,
) -> dict[str, Any]:
    """Match requested items strictly against the real supply catalog (ignores invalid garbage strings)."""
    lookup = {k.lower(): k for k in supply_profiles}
    items = []
    unrecognized = []
    seen = set()
    for raw in supplies_list:
        s = raw.strip()
        if not s:
            continue
        canonical = lookup.get(s.lower())
        if not canonical:
            unrecognized.append(s)
            continue
        if canonical in seen:
            continue
        seen.add(canonical)
        prof = supply_profiles[canonical]
        items.append({"name": canonical, "value": int(prof["value"]), "weight": max(1, int(prof["weight"]))})

    n, cap = len(items), max(1, int(capacity))
    if n == 0:
        return {"selected_supplies": [], "total_weight": 0, "total_value": 0, "capacity": cap, "unrecognized_items": unrecognized}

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
        "selected_details": selected,
        "total_weight": sum(x["weight"] for x in selected),
        "total_value": dp[n][cap],
        "capacity": cap,
        "unrecognized_items": unrecognized,
    }
