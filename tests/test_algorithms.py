"""Unit tests for the pure routing, prioritization, connectivity, and resource-planning engines."""

from __future__ import annotations

import unittest

from dijkstra_engine import find_shortest_path
from graph_engine import CityGraph
from optimisation_engine import get_supplies_allocation, knapsack_optimize
from priority_engine import DisasterPriorityQueue
from unionfind_engine import build_connectivity_map, kruskal_mst

LOCS = {
    "A": {"lat": 30.3243, "lon": 78.0419},
    "B": {"lat": 30.3139, "lon": 78.0336},
    "C": {"lat": 30.3248, "lon": 78.0518},
    "D": {"lat": 30.3626, "lon": 78.0628},
    "E": {"lat": 30.3871, "lon": 78.1293},
    "F": {"lat": 30.3110, "lon": 78.0898},
}
EDGES = [
    ("A", "B", 1.9), ("A", "C", 1.4), ("B", "C", 2.8),
    ("C", "D", 5.8), ("C", "F", 4.5), ("D", "E", 10.6),
    ("D", "F", 7.2), ("E", "F", 12.4),
    ("F", "E", 12.4),  # duplicate reversed edge should deduplicate
]
SKILLS = {
    "Medical & Trauma": {"value": 9, "cost": 4},
    "SDRF / Heavy Rescue": {"value": 10, "cost": 5},
    "Fire & Hazmat": {"value": 9, "cost": 4},
    "Relief & Logistics": {"value": 6, "cost": 2},
}
SUPPLIES = {
    "Drinking Water": {"value": 9, "weight": 5},
    "First Aid Kits": {"value": 9, "weight": 2},
    "Oxygen Cylinders": {"value": 10, "weight": 6},
    "Rescue Ropes": {"value": 7, "weight": 2},
}


class TestRoutingAndPlanningEngines(unittest.TestCase):
    def setUp(self):
        self.graph = CityGraph(LOCS, EDGES)

    def test_edges_deduplicated(self):
        self.assertEqual(len(self.graph.get_unique_edges()), 8)

    def test_astar_matches_dijkstra_on_all_pairs(self):
        for s in self.graph.get_all_nodes():
            for t in self.graph.get_all_nodes():
                r_dj = find_shortest_path(self.graph, s, t, algorithm="dijkstra")
                r_as = find_shortest_path(self.graph, s, t, algorithm="astar")
                self.assertEqual(r_dj["distance_km"], r_as["distance_km"])

    def test_road_closure_and_single_access(self):
        _, rep = build_connectivity_map(self.graph, [("D", "E"), ("E", "F")])
        self.assertFalse(rep["all_areas_reachable"])
        self.assertEqual(rep["connected_zones"], 2)
        single = self.graph.find_critical_roads([("D", "E")])
        self.assertIn(("E", "F"), {tuple(sorted([x["from"], x["to"]])) for x in single})

    def test_essential_corridors_connect_all(self):
        res = kruskal_mst(self.graph)
        self.assertTrue(res["all_areas_connected"])
        self.assertEqual(res["corridor_count"], len(self.graph.get_all_nodes()) - 1)
        self.assertLess(res["essential_km"], res["total_open_km"])

    def test_resource_allocation_within_budget(self):
        vols = [{"id": f"u{i}", "name": g, "group": g} for i, g in enumerate(SKILLS)]
        for budget in (6, 8, 10, 12):
            res = knapsack_optimize(vols, skill_profiles=SKILLS, preferred_skills={"Fire & Hazmat", "Medical & Trauma"}, budget=budget)
            self.assertGreaterEqual(res["total_value"], res["greedy"]["total_value"])
            self.assertLessEqual(res["total_cost"], budget)
        sup = get_supplies_allocation(list(SUPPLIES.keys()), SUPPLIES, capacity=10)
        self.assertLessEqual(sup["total_weight"], 10)

    def test_priority_queue_ordering(self):
        pq = DisasterPriorityQueue()
        pq.push({"id": 1, "severity": 8, "is_emergency": False, "timestamp_epoch": 100})
        pq.push({"id": 2, "severity": 4, "is_emergency": True, "timestamp_epoch": 200})
        pq.push({"id": 3, "severity": 9, "is_emergency": True, "timestamp_epoch": 300})
        self.assertEqual([d["id"] for d in pq.get_ordered_list()], [3, 2, 1])


if __name__ == "__main__":
    unittest.main()
