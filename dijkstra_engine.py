"""Pure shortest-path routing with real street-level geometry, road names, and travel times."""

from __future__ import annotations

import heapq
from typing import Iterable

from graph_engine import CityGraph


def reconstruct_path(prev: dict[str, str | None], source: str, target: str) -> list[str]:
    path: list[str] = []
    cur: str | None = target
    while cur is not None:
        path.append(cur)
        cur = prev.get(cur)
    path.reverse()
    return path if (path and path[0] == source) else []


def _route_geometry_and_steps(graph: CityGraph, path: list[str]) -> tuple[list[list[float]], list[dict[str, object]], float]:
    """Assemble real curved street polyline and road-by-road steps along `path`."""
    poly: list[list[float]] = []
    steps: list[dict[str, object]] = []
    total_min = 0.0
    for i in range(len(path) - 1):
        u, v = path[i], path[i + 1]
        meta = graph.get_edge_meta(u, v)
        seg = graph.get_edge_geometry_oriented(u, v)
        if seg:
            poly.extend(seg if i == 0 else seg[1:])
        steps.append({
            "from": u,
            "to": v,
            "road_name": meta.get("road_name") or f"{u} – {v}",
            "distance_km": meta["distance_km"],
            "typical_min": meta["typical_min"],
        })
        total_min += float(meta["typical_min"])
    if not poly and path:
        c = graph.get_coordinates(path[0])
        if c:
            poly = [[c["lat"], c["lon"]]]
    return poly, steps, round(total_min, 1)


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
    if source not in graph.adjacency:
        return dist, prev, []
    dist[source] = 0.0
    heap: list[tuple[float, str]] = [(0.0, source)]
    visited: set[str] = set()
    explored: list[str] = []

    while heap:
        d, u = heapq.heappop(heap)
        if u in visited:
            continue
        visited.add(u)
        explored.append(u)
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
    return dist, prev, explored


def astar(
    graph: CityGraph,
    source: str,
    target: str,
    *,
    blocked_edges: Iterable[tuple[str, str]] | None = None,
) -> tuple[float, dict[str, str | None], list[str]]:
    nodes = graph.get_all_nodes()
    g_score = {n: float("inf") for n in nodes}
    prev: dict[str, str | None] = {n: None for n in nodes}
    if source not in graph.adjacency or target not in graph.adjacency:
        return float("inf"), prev, []
    g_score[source] = 0.0
    heap: list[tuple[float, float, str]] = [(graph.heuristic_km(source, target), 0.0, source)]
    closed: set[str] = set()
    explored: list[str] = []

    while heap:
        _, g_u, u = heapq.heappop(heap)
        if u in closed:
            continue
        closed.add(u)
        explored.append(u)
        if u == target:
            return g_u, prev, explored
        for nbr, w in graph.get_neighbors(u, blocked_edges):
            if nbr in closed:
                continue
            tentative = g_u + w
            if tentative < g_score[nbr]:
                g_score[nbr] = tentative
                prev[nbr] = u
                heapq.heappush(heap, (tentative + graph.heuristic_km(nbr, target), tentative, nbr))
    return float("inf"), prev, explored


def find_shortest_path(
    graph: CityGraph,
    source: str,
    target: str,
    *,
    blocked_edges: Iterable[tuple[str, str]] | None = None,
    algorithm: str = "astar",
    speed_kmh: float = 35.0,
) -> dict[str, object]:
    if source not in graph.adjacency or target not in graph.adjacency:
        return {"error": "Select valid origin and destination areas.", "path": [], "distance_km": None, "geometry": [], "directions": []}

    if algorithm == "dijkstra":
        dist, prev, _ = dijkstra(graph, source, target=target, blocked_edges=blocked_edges)
        total = dist[target]
    else:
        total, prev, _ = astar(graph, source, target, blocked_edges=blocked_edges)

    path = [source] if source == target else reconstruct_path(prev, source, target)
    if not path:
        return {
            "error": f"No open driving route available between {source} and {target} due to active road closures.",
            "path": [],
            "distance_km": None,
            "geometry": [],
            "directions": [],
        }

    geometry, directions, road_min = _route_geometry_and_steps(graph, path)
    eta = road_min if road_min > 0 else round((total / max(1.0, speed_kmh)) * 60.0, 1)
    return {
        "from": source,
        "to": target,
        "path": path,
        "distance_km": round(total, 2),
        "eta_minutes": round(eta, 1),
        "coordinates": _path_coords(graph, path),
        "geometry": geometry,
        "directions": directions,
        "segments": len(directions),
    }


def rank_volunteers_by_distance(
    graph: CityGraph,
    incident_location: str,
    volunteer_locations: dict[str, str],
    *,
    blocked_edges: Iterable[tuple[str, str]] | None = None,
    speed_kmh: float = 35.0,
) -> list[dict[str, object]]:
    if not volunteer_locations or incident_location not in graph.adjacency:
        return []
    dist_map, prev_map, _ = dijkstra(graph, incident_location, blocked_edges=blocked_edges)
    ranked: list[dict[str, object]] = []
    for vid, vloc in volunteer_locations.items():
        if vloc not in graph.adjacency:
            continue
        d = dist_map.get(vloc, float("inf"))
        if d == float("inf"):
            continue
        path = reconstruct_path(prev_map, incident_location, vloc)
        path.reverse()
        _, _, road_min = _route_geometry_and_steps(graph, path)
        eta = road_min if road_min > 0 else round((d / max(1.0, speed_kmh)) * 60.0, 1)
        ranked.append({
            "volunteer_id": vid,
            "location": vloc,
            "distance_km": round(d, 2),
            "eta_minutes": round(eta, 1),
            "path": path,
        })
    ranked.sort(key=lambda x: (float(x["distance_km"]), str(x["volunteer_id"])))
    return ranked
