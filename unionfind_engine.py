"""Disjoint Set & Essential Road Corridor Network solver (carries real street geometries)."""

from __future__ import annotations

from typing import Iterable

from graph_engine import CityGraph


class UnionFind:
    def __init__(self, nodes: Iterable[str]) -> None:
        self.parent: dict[str, str] = {n: n for n in nodes}
        self.rank: dict[str, int] = {n: 0 for n in self.parent}
        self.component_count = len(self.parent)

    def find(self, x: str) -> str:
        if self.parent[x] != x:
            self.parent[x] = self.find(self.parent[x])
        return self.parent[x]

    def union(self, x: str, y: str) -> bool:
        rx, ry = self.find(x), self.find(y)
        if rx == ry:
            return False
        if self.rank[rx] < self.rank[ry]:
            self.parent[rx] = ry
        elif self.rank[rx] > self.rank[ry]:
            self.parent[ry] = rx
        else:
            self.parent[ry] = rx
            self.rank[rx] += 1
        self.component_count -= 1
        return True

    def connected(self, x: str, y: str) -> bool:
        return (x in self.parent and y in self.parent) and (self.find(x) == self.find(y))

    def get_components(self) -> list[dict[str, object]]:
        groups: dict[str, list[str]] = {}
        for n in self.parent:
            groups.setdefault(self.find(n), []).append(n)
        out = [{"members": sorted(m), "size": len(m)} for m in groups.values()]
        out.sort(key=lambda c: -int(c["size"]))
        return out


def build_connectivity_map(graph: CityGraph, blocked_edges: Iterable[tuple[str, str]] | None = None) -> tuple[UnionFind, dict[str, object]]:
    nodes = graph.get_all_nodes()
    edges = graph.get_unique_edges(blocked_edges)
    uf = UnionFind(nodes)
    active_count = 0
    blocked_count = 0
    for e in edges:
        if e["blocked"]:
            blocked_count += 1
        else:
            uf.union(str(e["from"]), str(e["to"]))
            active_count += 1
    comps = uf.get_components()
    single_access = graph.find_critical_roads(blocked_edges)
    return uf, {
        "total_areas": len(nodes),
        "connected_zones": len(comps),
        "roads_open": active_count,
        "roads_closed": blocked_count,
        "zones": comps,
        "all_areas_reachable": len(comps) == 1,
        "single_access_roads": single_access,
    }


def kruskal_mst(graph: CityGraph, blocked_edges: Iterable[tuple[str, str]] | None = None) -> dict[str, object]:
    """Compute minimum set of open road corridors keeping all reachable areas connected."""
    nodes = graph.get_all_nodes()
    active_edges = [e for e in graph.get_unique_edges(blocked_edges) if not e["blocked"]]
    active_edges.sort(key=lambda e: (float(e["weight"]), str(e["from"]), str(e["to"])))

    uf = UnionFind(nodes)
    corridors: list[dict[str, object]] = []
    total_km = 0.0
    full_km = round(sum(float(e["weight"]) for e in active_edges), 2)

    for e in active_edges:
        u, v, w = str(e["from"]), str(e["to"]), float(e["weight"])
        if uf.union(u, v):
            corridors.append({
                "from": u,
                "to": v,
                "road_name": e.get("road_name", ""),
                "weight": w,
                "geometry": e.get("geometry", []),
            })
            total_km += w

    total_km = round(total_km, 2)
    return {
        "corridors": corridors,
        "corridor_count": len(corridors),
        "all_areas_connected": uf.component_count == 1,
        "essential_km": total_km,
        "total_open_km": full_km,
    }
