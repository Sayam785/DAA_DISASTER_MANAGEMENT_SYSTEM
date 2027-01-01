"""Pure algorithm tests using explicit fixture graphs & catalogs (zero hardcoded global city)."""

from __future__ import annotations

import unittest

from dijkstra_engine import compare_dijkstra_vs_astar
from graph_engine import CityGraph
from optimisation_engine import get_supplies_allocation, knapsack_optimize
from priority_engine import DisasterPriorityQueue
from unionfind_engine import build_connectivity_map, kruskal_mst

FIXTURE_LOCS = {
    "A": {"lat": 30.3254, "lon": 78.0439},
    "B": {"lat": 30.3158, "lon": 78.0322},
    "C": {"lat": 30.3397, "lon": 78.0680},
    "D": {"lat": 30.3512, "lon": 78.0735},
    "E": {"lat": 30.3780, "lon": 78.1120},
    "F": {"lat": 30.3630, "lon": 78.0840},
}
FIXTURE_EDGES = [
    ("A", "B", 3.2), ("A", "C", 3.8), ("B", "C", 5.0),
    ("C", "D", 3.3), ("C", "F", 5.1), ("D", "E", 5.8),
    ("D", "F", 3.9), ("E", "F", 4.2),
    # Intentional reversed duplicate to verify deduplication:
    ("F", "E", 4.2),
]
FIXTURE_SKILLS = {
    "NDRF": {"value": 10, "cost": 5},
    "Medical": {"value": 9, "cost": 4},
    "Rescue": {"value": 8, "cost": 3},
    "Logistics": {"value": 6, "cost": 2},
    "Firefighting": {"value": 9, "cost": 4},
    "Comms": {"value": 6, "cost": 3},
}
FIXTURE_SUPPLIES = {
    "Water": {"value": 9, "weight": 5},
    "First Aid": {"value": 8, "weight": 2},
    "Oxygen": {"value": 10, "weight": 6},
    "Ropes": {"value": 5, "weight": 2},
}


class TestResQFlowAlgorithms(unittest.TestCase):
    def setUp(self):
        self.graph = CityGraph(FIXTURE_LOCS, FIXTURE_EDGES)

    def test_graph_deduplicated(self):
        edges = self.graph.get_unique_edges()
        pairs = {(min(e["from"], e["to"]), max(e["from"], e["to"])) for e in edges}
        self.assertEqual(len(edges), len(pairs))
        self.assertEqual(len(edges), 8)

    def test_dijkstra_equals_astar_on_all_pairs(self):
        nodes = self.graph.get_all_nodes()
        for src in nodes:
            for dst in nodes:
                cmp = compare_dijkstra_vs_astar(self.graph, src, dst)
                self.assertTrue(cmp["paths_equal_cost"], msg=f"Mismatch {src} -> {dst}")
                self.assertLessEqual(cmp["astar"]["nodes_explored"], cmp["dijkstra"]["nodes_explored"])

    def test_blocked_roads_and_tarjan_bridges(self):
        _, rep = build_connectivity_map(self.graph, [("D", "E"), ("E", "F")])
        self.assertFalse(rep["fully_connected"])
        self.assertEqual(rep["total_components"], 2)

        bridges = self.graph.find_critical_roads([("D", "E")])
        bset = {tuple(sorted([b["from"], b["to"]])) for b in bridges}
        self.assertIn(("E", "F"), bset)

    def test_kruskal_mst_optimal_edges(self):
        mst = kruskal_mst(self.graph)
        self.assertTrue(mst["spans_entire_city"])
        self.assertEqual(mst["edge_count"], len(self.graph.get_all_nodes()) - 1)
        self.assertLess(mst["mst_total_km"], mst["full_network_km"])

    def test_knapsack_dp_always_ge_greedy(self):
        vols = [{"id": f"v{i}", "name": g, "group": g} for i, g in enumerate(FIXTURE_SKILLS)]
        for b in (6, 8, 10, 12, 15):
            res = knapsack_optimize(vols, skill_profiles=FIXTURE_SKILLS, preferred_skills={"Firefighting", "Medical"}, budget=b)
            self.assertGreaterEqual(res["total_value"], res["greedy"]["total_value"])
            self.assertLessEqual(res["total_cost"], b)
        sup = get_supplies_allocation(list(FIXTURE_SUPPLIES.keys()), FIXTURE_SUPPLIES, capacity=10)
        self.assertLessEqual(sup["total_weight"], 10)

    def test_priority_heap_order_and_lazy_delete(self):
        pq = DisasterPriorityQueue()
        pq.push({"id": 1, "severity": 8, "is_emergency": False, "timestamp_epoch": 100})
        pq.push({"id": 2, "severity": 4, "is_emergency": True, "timestamp_epoch": 200})
        pq.push({"id": 3, "severity": 9, "is_emergency": True, "timestamp_epoch": 300})
        self.assertEqual([d["id"] for d in pq.get_ordered_list()], [3, 2, 1])
        pq.remove(3)
        self.assertEqual(pq.pop()["id"], 2)


if __name__ == "__main__":
    unittest.main()
