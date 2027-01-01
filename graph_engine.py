"""Pure weighted undirected city graph engine (zero hardcoded city data — loaded from SQLite)."""

from __future__ import annotations

import math
from collections import deque
from threading import RLock
from typing import Any, Iterable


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
    """Thread-safe adjacency-list graph built dynamically from DB locations & roads (or test fixtures)."""

    def __init__(
        self,
        locations: dict[str, dict[str, Any]] | None = None,
        edges: Iterable[tuple[str, str, float]] | None = None,
    ) -> None:
        self._lock = RLock()
        self.coordinates: dict[str, dict[str, Any]] = {}
        self.adjacency: dict[str, list[tuple[str, float]]] = {}
        self._build_graph(locations or {}, edges or [])

    def _build_graph(self, locations: dict[str, dict[str, Any]], edges: Iterable[tuple[str, str, float]]) -> None:
        with self._lock:
            self.coordinates = {
                str(name): {"lat": float(meta["lat"]), "lon": float(meta["lon"]), "zone_code": str(meta.get("zone_code", ""))}
                for name, meta in locations.items()
            }
            self.adjacency = {loc: [] for loc in self.coordinates}
            seen: set[tuple[str, str]] = set()
            for u, v, w in edges:
                if u not in self.coordinates or v not in self.coordinates or u == v:
                    continue
                key = (u, v) if u < v else (v, u)
                if key in seen:
                    continue
                seen.add(key)
                c1, c2 = self.coordinates[u], self.coordinates[v]
                # Guarantee road weight >= straight-line km so Haversine remains admissible for A*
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

    def get_coordinates(self, location: str) -> dict[str, Any] | None:
        return self.coordinates.get(location)

    def get_center(self) -> dict[str, float]:
        if not self.coordinates:
            return {"lat": 0.0, "lon": 0.0}
        lats = [c["lat"] for c in self.coordinates.values()]
        lons = [c["lon"] for c in self.coordinates.values()]
        return {"lat": round(sum(lats) / len(lats), 6), "lon": round(sum(lons) / len(lons), 6)}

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
        """Tarjan's Bridge-Finding Algorithm — O(V + E). Identifies single-point-of-failure corridors."""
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
                {"id": loc, "lat": coords["lat"], "lon": coords["lon"], "zone_code": coords.get("zone_code", "")}
                for loc, coords in self.coordinates.items()
            ],
            "edges": self.get_unique_edges(blocked_edges),
            "critical_roads": self.find_critical_roads(blocked_edges),
        }


def load_graph_from_db(conn: Any) -> CityGraph:
    """Build a fresh CityGraph directly from SQLite `locations` and `roads` tables."""
    locs = {
        r["name"]: {"lat": r["lat"], "lon": r["lon"], "zone_code": r["zone_code"]}
        for r in conn.execute("SELECT name, lat, lon, zone_code FROM locations ORDER BY name").fetchall()
    }
    edges = [
        (r["loc_a"], r["loc_b"], float(r["distance_km"]))
        for r in conn.execute("SELECT loc_a, loc_b, distance_km FROM roads ORDER BY loc_a, loc_b").fetchall()
    ]
    return CityGraph(locs, edges)
