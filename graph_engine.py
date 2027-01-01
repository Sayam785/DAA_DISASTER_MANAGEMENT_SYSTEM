"""Weighted undirected city graph for Dehradun with Haversine distance, BFS, and Tarjan bridge detection."""

from __future__ import annotations

import math
from collections import deque
from threading import RLock
from typing import Iterable

DEHRADUN_LOCATIONS: dict[str, dict[str, float]] = {
    "Clock Tower":   {"lat": 30.3254, "lon": 78.0439},
    "ISBT":          {"lat": 30.3158, "lon": 78.0322},
    "Rajpur Road":   {"lat": 30.3397, "lon": 78.0680},
    "Prem Nagar":    {"lat": 30.3078, "lon": 77.9946},
    "Jakhan":        {"lat": 30.3512, "lon": 78.0735},
    "Sahastradhara": {"lat": 30.3780, "lon": 78.1120},
    "Ballupur":      {"lat": 30.3290, "lon": 78.0795},
    "Clement Town":  {"lat": 30.2910, "lon": 78.0120},
    "Dalanwala":     {"lat": 30.3189, "lon": 78.0580},
    "Raipur":        {"lat": 30.3630, "lon": 78.0840},
}

# Deduplicated undirected road network (17 unique edges; previously had 2 duplicate reversed edges).
CITY_GRAPH_EDGES: list[tuple[str, str, float]] = [
    ("Clock Tower", "ISBT",        3.2),
    ("Clock Tower", "Rajpur Road", 3.8),
    ("Clock Tower", "Dalanwala",   1.5),
    ("Clock Tower", "Ballupur",    4.1),
    ("ISBT", "Prem Nagar",         5.6),
    ("ISBT", "Clement Town",       6.2),
    ("ISBT", "Dalanwala",          2.8),
    ("Rajpur Road", "Jakhan",      3.3),
    ("Rajpur Road", "Ballupur",    2.5),
    ("Rajpur Road", "Raipur",      5.1),
    ("Jakhan", "Sahastradhara",    5.8),
    ("Jakhan", "Raipur",           3.9),
    ("Sahastradhara", "Raipur",    4.2),
    ("Prem Nagar", "Clement Town", 4.8),
    ("Ballupur", "Dalanwala",      2.9),
    ("Ballupur", "Raipur",         4.6),
    ("Dalanwala", "Rajpur Road",   3.1),
]


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in km (used as admissible A* heuristic; road km >= straight-line km)."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def normalize_blocked_set(blocked_edges: Iterable[tuple[str, str]] | None) -> set[tuple[str, str]]:
    blocked: set[tuple[str, str]] = set()
    for u, v in blocked_edges or []:
        blocked.add((u, v))
        blocked.add((v, u))
    return blocked


class CityGraph:
    """Thread-safe adjacency-list representation of Dehradun's weighted undirected road network."""

    def __init__(self) -> None:
        self._lock = RLock()
        self.adjacency: dict[str, list[tuple[str, float]]] = {}
        self.coordinates: dict[str, dict[str, float]] = dict(DEHRADUN_LOCATIONS)
        self._build_graph()

    def _build_graph(self) -> None:
        self.adjacency = {loc: [] for loc in self.coordinates}
        seen: set[tuple[str, str]] = set()
        for u, v, w in CITY_GRAPH_EDGES:
            key = (u, v) if u < v else (v, u)
            if key in seen or u == v:
                continue
            seen.add(key)
            # Ensure edge weight >= straight-line km so Haversine stays admissible for A*
            c1, c2 = self.coordinates[u], self.coordinates[v]
            safe_w = max(float(w), round(haversine_km(c1["lat"], c1["lon"], c2["lat"], c2["lon"]), 2))
            self.adjacency[u].append((v, safe_w))
            self.adjacency[v].append((u, safe_w))

    def get_all_nodes(self) -> list[str]:
        return list(self.adjacency.keys())

    def get_neighbors(self, node: str, blocked_edges: Iterable[tuple[str, str]] | None = None) -> list[tuple[str, float]]:
        blocked = normalize_blocked_set(blocked_edges)
        return [(nbr, w) for nbr, w in self.adjacency.get(node, []) if (node, nbr) not in blocked]

    def get_unique_edges(self, blocked_edges: Iterable[tuple[str, str]] | None = None) -> list[dict[str, object]]:
        blocked = normalize_blocked_set(blocked_edges)
        seen: set[tuple[str, str]] = set()
        out: list[dict[str, object]] = []
        for u, nbrs in self.adjacency.items():
            for v, w in nbrs:
                key = (u, v) if u < v else (v, u)
                if key in seen:
                    continue
                seen.add(key)
                out.append({"from": u, "to": v, "weight": w, "blocked": (u, v) in blocked})
        return out

    def has_edge(self, u: str, v: str) -> bool:
        return any(nbr == v for nbr, _ in self.adjacency.get(u, []))

    def get_coordinates(self, location: str) -> dict[str, float] | None:
        return self.coordinates.get(location)

    def heuristic_km(self, u: str, v: str) -> float:
        c1, c2 = self.coordinates.get(u), self.coordinates.get(v)
        if not c1 or not c2:
            return 0.0
        return haversine_km(c1["lat"], c1["lon"], c2["lat"], c2["lon"])

    def bfs_distances_hops(self, source: str, blocked_edges: Iterable[tuple[str, str]] | None = None) -> dict[str, int]:
        """Unweighted BFS hop count from source — O(V + E)."""
        if source not in self.adjacency:
            return {}
        dist = {source: 0}
        q = deque([source])
        while q:
            u = q.popleft()
            for nbr, _ in self.get_neighbors(u, blocked_edges):
                if nbr not in dist:
                    dist[nbr] = dist[u] + 1
                    q.append(nbr)
        return dist

    def find_critical_roads(self, blocked_edges: Iterable[tuple[str, str]] | None = None) -> list[dict[str, str]]:
        """Tarjan's Bridge-Finding Algorithm — O(V + E). Finds roads whose failure disconnects the network."""
        disc: dict[str, int] = {}
        low: dict[str, int] = {}
        timer = 0
        bridges: list[dict[str, str]] = []

        def dfs(u: str, parent: str | None) -> None:
            nonlocal timer
            disc[u] = low[u] = timer
            timer += 1
            for v, _ in self.get_neighbors(u, blocked_edges):
                if v == parent:
                    continue
                if v not in disc:
                    dfs(v, u)
                    low[u] = min(low[u], low[v])
                    if low[v] > disc[u]:
                        bridges.append({"from": u, "to": v})
                else:
                    low[u] = min(low[u], disc[v])

        for node in self.get_all_nodes():
            if node not in disc:
                dfs(node, None)
        return bridges

    def to_dict(self, blocked_edges: Iterable[tuple[str, str]] | None = None) -> dict[str, object]:
        return {
            "nodes": [
                {"id": loc, "lat": coords["lat"], "lon": coords["lon"]}
                for loc, coords in self.coordinates.items()
            ],
            "edges": self.get_unique_edges(blocked_edges),
            "critical_roads": self.find_critical_roads(blocked_edges),
        }


CITY_GRAPH = CityGraph()
