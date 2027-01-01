"""Weighted undirected road-network engine carrying real street names, travel times, and GeoJSON geometries."""

from __future__ import annotations

import json
import math
from collections import deque
from threading import RLock
from typing import Any, Iterable


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def normalize_blocked_set(blocked_edges: Iterable[tuple[str, str]] | None) -> set[tuple[str, str]]:
    blocked: set[tuple[str, str]] = set()
    for u, v in blocked_edges or []:
        blocked.add((u, v))
        blocked.add((v, u))
    return blocked


class CityGraph:
    """Thread-safe road network loaded dynamically from SQLite with real street polylines."""

    def __init__(
        self,
        locations: dict[str, dict[str, Any]] | None = None,
        edges: Iterable[dict[str, Any] | tuple[str, str, float]] | None = None,
    ) -> None:
        self._lock = RLock()
        self.coordinates: dict[str, dict[str, Any]] = {}
        self.adjacency: dict[str, list[tuple[str, float]]] = {}
        self.edge_meta: dict[tuple[str, str], dict[str, Any]] = {}
        self._build_graph(locations or {}, edges or [])

    def _build_graph(
        self,
        locations: dict[str, dict[str, Any]],
        edges: Iterable[dict[str, Any] | tuple[str, str, float]],
    ) -> None:
        with self._lock:
            self.coordinates = {
                str(name): {
                    "lat": float(meta["lat"]),
                    "lon": float(meta["lon"]),
                    "zone_code": str(meta.get("zone_code", "")),
                    "landmark": str(meta.get("landmark", "")),
                }
                for name, meta in locations.items()
            }
            self.adjacency = {loc: [] for loc in self.coordinates}
            self.edge_meta = {}
            for raw in edges:
                if isinstance(raw, dict):
                    u, v = str(raw["loc_a"]), str(raw["loc_b"])
                    dist_w = float(raw["distance_km"])
                    rname = str(raw.get("road_name", ""))
                    tmin = float(raw.get("typical_min", round((dist_w / 30.0) * 60.0, 1)))
                    geom = raw.get("geometry") or []
                else:
                    u, v, dist_w = str(raw[0]), str(raw[1]), float(raw[2])
                    rname, tmin, geom = "", round((dist_w / 30.0) * 60.0, 1), []

                if u not in self.coordinates or v not in self.coordinates or u == v:
                    continue
                key = (u, v) if u < v else (v, u)
                if key in self.edge_meta:
                    continue
                c1, c2 = self.coordinates[u], self.coordinates[v]
                safe_w = max(dist_w, round(haversine_km(c1["lat"], c1["lon"], c2["lat"], c2["lon"]), 2))
                if not geom:
                    geom = [[c1["lat"], c1["lon"]], [c2["lat"], c2["lon"]]]
                self.edge_meta[key] = {
                    "road_name": rname,
                    "distance_km": safe_w,
                    "typical_min": tmin,
                    "geometry": geom,
                }
                self.adjacency[u].append((v, safe_w))
                self.adjacency[v].append((u, safe_w))

    def get_edge_meta(self, u: str, v: str) -> dict[str, Any]:
        key = (u, v) if u < v else (v, u)
        return self.edge_meta.get(key, {"road_name": "", "distance_km": 0.0, "typical_min": 0.0, "geometry": []})

    def get_edge_geometry_oriented(self, u: str, v: str) -> list[list[float]]:
        """Return street polyline oriented from u -> v."""
        key = (u, v) if u < v else (v, u)
        geom = list(self.edge_meta.get(key, {}).get("geometry") or [])
        if len(geom) < 2:
            c1, c2 = self.coordinates.get(u), self.coordinates.get(v)
            return [[c1["lat"], c1["lon"]], [c2["lat"], c2["lon"]]] if (c1 and c2) else []
        if u > v:
            geom.reverse()
        return geom

    def get_all_nodes(self) -> list[str]:
        return list(self.adjacency.keys())

    def get_neighbors(self, node: str, blocked_edges: Iterable[tuple[str, str]] | None = None) -> list[tuple[str, float]]:
        blocked = normalize_blocked_set(blocked_edges)
        return [(nbr, w) for nbr, w in self.adjacency.get(node, []) if (node, nbr) not in blocked]

    def get_unique_edges(self, blocked_edges: Iterable[tuple[str, str]] | None = None) -> list[dict[str, object]]:
        blocked = normalize_blocked_set(blocked_edges)
        out: list[dict[str, object]] = []
        for (u, v), meta in self.edge_meta.items():
            out.append({
                "from": u,
                "to": v,
                "road_name": meta["road_name"],
                "weight": meta["distance_km"],
                "typical_min": meta["typical_min"],
                "geometry": meta["geometry"],
                "blocked": (u, v) in blocked,
            })
        return out

    def has_edge(self, u: str, v: str) -> bool:
        return any(nbr == v for nbr, _ in self.adjacency.get(u, []))

    def get_coordinates(self, location: str) -> dict[str, Any] | None:
        return self.coordinates.get(location)

    def get_center(self) -> dict[str, float]:
        if not self.coordinates:
            return {"lat": 30.3243, "lon": 78.0419}
        lats = [c["lat"] for c in self.coordinates.values()]
        lons = [c["lon"] for c in self.coordinates.values()]
        return {"lat": round(sum(lats) / len(lats), 6), "lon": round(sum(lons) / len(lons), 6)}

    def heuristic_km(self, u: str, v: str) -> float:
        c1, c2 = self.coordinates.get(u), self.coordinates.get(v)
        if not c1 or not c2:
            return 0.0
        return haversine_km(c1["lat"], c1["lon"], c2["lat"], c2["lon"])

    def bfs_distances_hops(self, source: str, blocked_edges: Iterable[tuple[str, str]] | None = None) -> dict[str, int]:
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
        """Identifies single-access road corridors that lack any alternate detour if closed."""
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
                        meta = self.get_edge_meta(u, v)
                        bridges.append({"from": u, "to": v, "road_name": meta["road_name"]})
                else:
                    low[u] = min(low[u], disc[v])

        for node in self.get_all_nodes():
            if node not in disc:
                dfs(node, None)
        return bridges

    def to_dict(self, blocked_edges: Iterable[tuple[str, str]] | None = None) -> dict[str, object]:
        return {
            "nodes": [
                {"id": loc, "lat": c["lat"], "lon": c["lon"], "zone_code": c.get("zone_code", ""), "landmark": c.get("landmark", "")}
                for loc, c in self.coordinates.items()
            ],
            "edges": self.get_unique_edges(blocked_edges),
            "critical_roads": self.find_critical_roads(blocked_edges),
        }


def load_graph_from_db(conn: Any) -> CityGraph:
    locs = {
        r["name"]: {"lat": r["lat"], "lon": r["lon"], "zone_code": r["zone_code"], "landmark": r["landmark"] if "landmark" in r.keys() else ""}
        for r in conn.execute("SELECT * FROM locations ORDER BY name").fetchall()
    }
    edges = []
    for r in conn.execute("SELECT * FROM roads ORDER BY loc_a, loc_b").fetchall():
        keys = set(r.keys())
        try:
            geom = json.loads(r["geometry_json"]) if ("geometry_json" in keys and r["geometry_json"]) else []
        except json.JSONDecodeError:
            geom = []
        edges.append({
            "loc_a": r["loc_a"],
            "loc_b": r["loc_b"],
            "road_name": r["road_name"] if "road_name" in keys else "",
            "distance_km": float(r["distance_km"]),
            "typical_min": float(r["typical_min"]) if ("typical_min" in keys and r["typical_min"]) else 5.0,
            "geometry": geom,
        })
    return CityGraph(locs, edges)
