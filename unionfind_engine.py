"""Disjoint Set Union (Path Compression + Union by Rank) & Kruskal's Minimum Spanning Tree."""

from __future__ import annotations

from typing import Iterable

from graph_engine import CityGraph


class UnionFind:
    """Disjoint Set Union supporting amortized O(alpha(n)) find/union operations."""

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
        out = [{"root": r, "members": sorted(m), "size": len(m)} for r, m in groups.items()]
        out.sort(key=lambda c: (-int(c["size"]), str(c["root"])))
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
    bridges = graph.find_critical_roads(blocked_edges)
    return uf, {
        "total_nodes": len(nodes),
        "total_components": len(comps),
        "edges_active": active_count,
        "edges_blocked": blocked_count,
        "components": comps,
        "fully_connected": len(comps) == 1,
        "critical_roads": bridges,
    }


def check_pair_connectivity(
    graph: CityGraph,
    location_a: str,
    location_b: str,
    blocked_edges: Iterable[tuple[str, str]] | None = None,
) -> dict[str, object]:
    uf, report = build_connectivity_map(graph, blocked_edges)
    return {
        "location_a": location_a,
        "location_b": location_b,
        "connected": uf.connected(location_a, location_b),
        "connectivity_report": report,
    }


def kruskal_mst(graph: CityGraph, blocked_edges: Iterable[tuple[str, str]] | None = None) -> dict[str, object]:
    """Kruskal's MST using Union-Find — O(E log E). Computes minimum emergency road backbone."""
    nodes = graph.get_all_nodes()
    active_edges = [e for e in graph.get_unique_edges(blocked_edges) if not e["blocked"]]
    active_edges.sort(key=lambda e: (float(e["weight"]), str(e["from"]), str(e["to"])))

    uf = UnionFind(nodes)
    mst_edges: list[dict[str, object]] = []
    total_km = 0.0
    total_network_km = round(sum(float(e["weight"]) for e in active_edges), 2)

    for e in active_edges:
        u, v, w = str(e["from"]), str(e["to"]), float(e["weight"])
        if uf.union(u, v):
            c1, c2 = graph.get_coordinates(u), graph.get_coordinates(v)
            mst_edges.append({"from": u, "to": v, "weight": w, "coords": [c1, c2] if (c1 and c2) else []})
            total_km += w

    total_km = round(total_km, 2)
    return {
        "edges": mst_edges,
        "edge_count": len(mst_edges),
        "components": uf.component_count,
        "spans_entire_city": uf.component_count == 1,
        "mst_total_km": total_km,
        "full_network_km": total_network_km,
        "distance_saved_km": round(max(0.0, total_network_km - total_km), 2),
    }
