"""Shortest-path engines: Dijkstra O((V+E) log V), A* Search with Haversine heuristic, and side-by-side comparison."""

from __future__ import annotations

import heapq
from typing import Iterable

from graph_engine import CITY_GRAPH, CityGraph


def reconstruct_path(prev: dict[str, str | None], source: str, target: str) -> list[str]:
    path: list[str] = []
    cur: str | None = target
    while cur is not None:
        path.append(cur)
        cur = prev.get(cur)
    path.reverse()
    return path if (path and path[0] == source) else []


def _path_coords(graph: CityGraph, path: list[str]) -> list[dict[str, object]]:
    out = []
    for loc in path:
        c = graph.get_coordinates(loc)
        if c:
            out.append({"name": loc, "lat": c["lat"], "lon": c["lon"]})
    return out


def dijkstra(
    graph: CityGraph,
    source: str,
    *,
    target: str | None = None,
    blocked_edges: Iterable[tuple[str, str]] | None = None,
) -> tuple[dict[str, float], dict[str, str | None], list[str]]:
    nodes = graph.get_all_nodes()
    dist = {n: float("inf") for n in nodes}
    prev: dict[str, str | None] = {n: None for n in nodes}
    dist[source] = 0.0
    heap: list[tuple[float, str]] = [(0.0, source)]
    visited: set[str] = set()
    explored_order: list[str] = []

    while heap:
        d, u = heapq.heappop(heap)
        if u in visited:
            continue
        visited.add(u)
        explored_order.append(u)
        if target is not None and u == target:
            break
        for nbr, w in graph.get_neighbors(u, blocked_edges):
            if nbr in visited:
                continue
            nd = d + w
            if nd < dist[nbr]:
                dist[nbr] = nd
                prev[nbr] = u
                heapq.heappush(heap, (nd, nbr))
    return dist, prev, explored_order


def astar(
    graph: CityGraph,
    source: str,
    target: str,
    *,
    blocked_edges: Iterable[tuple[str, str]] | None = None,
) -> tuple[float, dict[str, str | None], list[str]]:
    """A* search with admissible Haversine distance heuristic (guaranteed optimal shortest path)."""
    nodes = graph.get_all_nodes()
    g_score = {n: float("inf") for n in nodes}
    prev: dict[str, str | None] = {n: None for n in nodes}
    g_score[source] = 0.0
    heap: list[tuple[float, float, str]] = [(graph.heuristic_km(source, target), 0.0, source)]
    closed: set[str] = set()
    explored_order: list[str] = []

    while heap:
        _, g_u, u = heapq.heappop(heap)
        if u in closed:
            continue
        closed.add(u)
        explored_order.append(u)
        if u == target:
            return g_u, prev, explored_order
        for nbr, w in graph.get_neighbors(u, blocked_edges):
            if nbr in closed:
                continue
            tentative = g_u + w
            if tentative < g_score[nbr]:
                g_score[nbr] = tentative
                prev[nbr] = u
                f = tentative + graph.heuristic_km(nbr, target)
                heapq.heappush(heap, (f, tentative, nbr))
    return float("inf"), prev, explored_order


def find_shortest_path(
    source: str,
    target: str,
    *,
    blocked_edges: Iterable[tuple[str, str]] | None = None,
    algorithm: str = "dijkstra",
    graph: CityGraph = CITY_GRAPH,
) -> dict[str, object]:
    if source not in graph.adjacency or target not in graph.adjacency:
        return {"error": f"Unknown location(s): '{source}' -> '{target}'", "path": [], "distance_km": None, "coordinates": []}

    algo = (algorithm or "dijkstra").lower().strip()
    if algo == "astar":
        total, prev, explored = astar(graph, source, target, blocked_edges=blocked_edges)
    else:
        algo = "dijkstra"
        dist, prev, explored = dijkstra(graph, source, target=target, blocked_edges=blocked_edges)
        total = dist[target]

    path = [source] if source == target else reconstruct_path(prev, source, target)
    if not path:
        return {
            "algorithm": algo,
            "error": f"No open path between '{source}' and '{target}' (roads may be blocked).",
            "path": [],
            "distance_km": None,
            "coordinates": [],
            "nodes_explored": len(explored),
            "explored_order": explored,
        }
    return {
        "algorithm": algo,
        "path": path,
        "distance_km": round(total, 2),
        "eta_minutes": round((total / 35.0) * 60.0, 1),  # assumes 35 km/h emergency response speed
        "coordinates": _path_coords(graph, path),
        "steps": len(path) - 1,
        "nodes_explored": len(explored),
        "explored_order": explored,
    }


def compare_dijkstra_vs_astar(
    source: str,
    target: str,
    *,
    blocked_edges: Iterable[tuple[str, str]] | None = None,
    graph: CityGraph = CITY_GRAPH,
) -> dict[str, object]:
    dj = find_shortest_path(source, target, blocked_edges=blocked_edges, algorithm="dijkstra", graph=graph)
    ast = find_shortest_path(source, target, blocked_edges=blocked_edges, algorithm="astar", graph=graph)
    if dj.get("error"):
        return {"error": dj["error"], "dijkstra": dj, "astar": ast}
    d_n, a_n = int(dj["nodes_explored"]), int(ast["nodes_explored"])
    saved_pct = round(((d_n - a_n) / d_n) * 100.0, 1) if d_n > 0 else 0.0
    return {
        "source": source,
        "target": target,
        "dijkstra": dj,
        "astar": ast,
        "paths_equal_cost": dj["distance_km"] == ast["distance_km"],
        "astar_nodes_saved": d_n - a_n,
        "astar_reduction_pct": saved_pct,
    }


def rank_volunteers_by_distance(
    disaster_location: str,
    volunteer_locations: dict[str, str],
    *,
    blocked_edges: Iterable[tuple[str, str]] | None = None,
    graph: CityGraph = CITY_GRAPH,
) -> list[dict[str, object]]:
    """Run one single-source Dijkstra from disaster site to rank all reachable volunteers O((V+E) log V)."""
    if not volunteer_locations or disaster_location not in graph.adjacency:
        return []
    dist_map, prev_map, _ = dijkstra(graph, disaster_location, blocked_edges=blocked_edges)
    ranked: list[dict[str, object]] = []
    for vid, vloc in volunteer_locations.items():
        if vloc not in graph.adjacency:
            continue
        d = dist_map.get(vloc, float("inf"))
        if d == float("inf"):
            continue
        path = reconstruct_path(prev_map, disaster_location, vloc)
        path.reverse()
        ranked.append({
            "volunteer_id": vid,
            "location": vloc,
            "distance_km": round(d, 2),
            "eta_minutes": round((d / 35.0) * 60.0, 1),
            "path": path,
            "coordinates": _path_coords(graph, path),
        })
    ranked.sort(key=lambda x: (float(x["distance_km"]), str(x["volunteer_id"])))
    return ranked


def find_nearest_volunteer_location(
    disaster_location: str,
    volunteer_locations: dict[str, str],
    *,
    blocked_edges: Iterable[tuple[str, str]] | None = None,
    graph: CityGraph = CITY_GRAPH,
) -> dict[str, object] | None:
    ranked = rank_volunteers_by_distance(disaster_location, volunteer_locations, blocked_edges=blocked_edges, graph=graph)
    return ranked[0] if ranked else None
