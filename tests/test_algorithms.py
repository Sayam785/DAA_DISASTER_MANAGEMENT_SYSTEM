"""Comprehensive algorithm tests for ResQFlow 2.0."""

from __future__ import annotations

import unittest

from dijkstra_engine import compare_dijkstra_vs_astar, find_shortest_path, rank_volunteers_by_distance
from graph_engine import CITY_GRAPH
from optimisation_engine import get_supplies_allocation, knapsack_optimize
from priority_engine import DisasterPriorityQueue
from unionfind_engine import UnionFind, build_connectivity_map, kruskal_mst


class TestResQFlowAlgorithms(unittest.TestCase):
    def test_graph_deduplicated(self):
        edges = CITY_GRAPH.get_unique_edges()
        pairs = {(min(e["from"], e["to"]), max(e["from"], e["to"])) for e in edges}
        self.assertEqual(len(edges), len(pairs))
        self.assertEqual(len(edges), 17)

    def test_dijkstra_equals_astar_on_all_pairs(self):
        nodes = CITY_GRAPH.get_all_nodes()
        for src in nodes:
            for dst in nodes:
                cmp = compare_dijkstra_vs_astar(src, dst)
                self.assertTrue(cmp["paths_equal_cost"], msg=f"Mismatch {src} -> {dst}: {cmp}")
                self.assertLessEqual(cmp["astar"]["nodes_explored"], cmp["dijkstra"]["nodes_explored"])

    def test_blocked_roads_and_tarjan_bridges(self):
        # Blocking both roads out of Sahastradhara isolates it
        blocked = [("Jakhan", "Sahastradhara"), ("Sahastradhara", "Raipur")]
        _, rep = build_connectivity_map(CITY_GRAPH, blocked)
        self.assertFalse(rep["fully_connected"])
        self.assertEqual(rep["total_components"], 2)

        # Blocking only one leaves the other as a Tarjan critical bridge!
        bridges = CITY_GRAPH.find_critical_roads([("Jakhan", "Sahastradhara")])
        bset = {tuple(sorted([b["from"], b["to"]])) for b in bridges}
        self.assertIn(("Raipur", "Sahastradhara"), bset)

    def test_kruskal_mst_optimal_edges(self):
        mst = kruskal_mst(CITY_GRAPH)
        self.assertTrue(mst["spans_entire_city"])
        self.assertEqual(mst["edge_count"], len(CITY_GRAPH.get_all_nodes()) - 1)
        self.assertLess(mst["mst_total_km"], mst["full_network_km"])

    def test_knapsack_dp_always_ge_greedy(self):
        vols = [
            {"id": "v1", "name": "A", "group": "NDRF"},
            {"id": "v2", "name": "B", "group": "Medical"},
            {"id": "v3", "name": "C", "group": "Rescue"},
            {"id": "v4", "name": "D", "group": "Logistics"},
            {"id": "v5", "name": "E", "group": "Firefighting"},
            {"id": "v6", "name": "F", "group": "Comms"},
        ]
        for b in (6, 8, 10, 12, 15):
            res = knapsack_optimize(vols, "Fire", max_budget=b)
            self.assertGreaterEqual(res["total_value"], res["greedy"]["total_value"])
            self.assertLessEqual(res["total_cost"], b)
        sup = get_supplies_allocation(["Water", "First Aid", "Oxygen", "Ropes"], capacity=10)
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
