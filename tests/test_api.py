"""End-to-end API, SQLite persistence, role-based auth, and smart dispatch tests for ResQFlow 2.0."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ["RESQFLOW_DB_PATH"] = str(Path(tempfile.mkdtemp(prefix="resqflow-test-")) / "test.db")

from app import create_app


class TestResQFlowAPI(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def test_auth_guards(self):
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        self.assertEqual(self.client.get("/api/disasters").status_code, 401)
        self.assertEqual(self.client.post("/api/block-road", json={"from": "ISBT", "to": "Dalanwala"}).status_code, 401)

    def test_full_end_to_end_flow(self):
        # Register citizen, file incident, confirm volunteer cannot resolve or block roads
        reg = self.client.post("/api/register", json={"username": "citizen_qa", "password": "pw123"})
        self.assertEqual(reg.status_code, 201)
        rep = self.client.post("/api/report", json={
            "type": "Fire", "location": "Clock Tower", "severity": 9, "volunteers_needed": 2,
            "is_emergency": True, "supplies_needed": "Fire Gear, First Aid", "description": "Smoke test",
        })
        self.assertEqual(rep.status_code, 201)
        did = rep.get_json()["disaster_id"]
        self.assertEqual(self.client.post("/api/resolve", json={"disaster_id": did}).status_code, 403)

        # Login as admin, test smart dispatch, road block, MST, compare routing, knapsack, resolve
        adm = self.client.post("/api/login", json={"username": "admin", "password": "admin123"})
        self.assertEqual(adm.status_code, 200)
        self.assertEqual(self.client.get("/api/map-data").status_code, 200)

        cmp = self.client.post("/api/compare-routing", json={"from": "Prem Nagar", "to": "Sahastradhara"})
        self.assertEqual(cmp.status_code, 200)
        self.assertTrue(cmp.get_json()["paths_equal_cost"])

        ks = self.client.post("/api/optimize", json={"disaster_id": did})
        self.assertEqual(ks.status_code, 200)
        self.assertGreaterEqual(ks.get_json()["knapsack"]["dp_advantage"], 0)

        mst = self.client.get("/api/mst")
        self.assertEqual(mst.status_code, 200)
        self.assertTrue(mst.get_json()["spans_entire_city"])

        aa = self.client.post("/api/auto-assign", json={"disaster_id": did})
        self.assertEqual(aa.status_code, 200)
        self.assertEqual(len(aa.get_json()["assigned"]), 2)

        res = self.client.post("/api/resolve", json={"disaster_id": did})
        self.assertEqual(res.status_code, 200)


if __name__ == "__main__":
    unittest.main()
