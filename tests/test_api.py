"""End-to-end API, SQLite schema, strict 3-role RBAC, SLA, shelters, alerts & audit tests for ResQFlow 3.0."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ["RESQFLOW_DB_PATH"] = str(Path(tempfile.mkdtemp(prefix="resqflow-v3-test-")) / "test.db")

from app import create_app


class TestResQFlowV3(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def test_health_and_unauthenticated_guards(self):
        h = self.client.get("/api/health")
        self.assertEqual(h.status_code, 200)
        self.assertEqual(h.get_json()["tables"], 10)
        self.assertEqual(self.client.get("/api/disasters").status_code, 401)
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 401)
        self.assertEqual(self.client.get("/api/shelters").status_code, 401)

    def test_full_three_role_rbac_and_government_lifecycle(self):
        # 1. Citizen registration & strict isolation
        reg = self.client.post("/api/register", json={
            "username": "cit_qa3", "password": "Password1", "full_name": "QA Citizen", "phone": "9876543210",
        })
        self.assertEqual(reg.status_code, 201)

        # Citizen must NOT access Admin/DAA endpoints
        for forbidden in ["/api/mst", "/api/connectivity", "/api/map-data", "/api/volunteers", "/api/admin/overview", "/api/admin/audit-logs", "/api/admin/system-design", "/api/admin/export-csv"]:
            self.assertEqual(self.client.get(forbidden).status_code, 403, f"Citizen leaked access to {forbidden}")
        self.assertEqual(self.client.post("/api/optimize", json={"disaster_id": 1}).status_code, 403)
        self.assertEqual(self.client.post("/api/block-road", json={"from": "ISBT", "to": "Dalanwala"}).status_code, 403)

        # Citizen submits emergency report -> receives DDN tracking code + SLA target
        rep = self.client.post("/api/report", json={
            "type": "Fire", "location": "Clock Tower", "severity": 9, "people_affected": 12,
            "is_emergency": True, "supplies_needed": "Fire Gear, Oxygen", "description": "Smoke in market block",
        })
        self.assertEqual(rep.status_code, 201)
        rjson = rep.get_json()
        did = rjson["disaster_id"]
        self.assertTrue(rjson["tracking_code"].startswith("DDN-"))
        self.assertEqual(rjson["sla_minutes"], 15)

        # Citizen sees ONLY own report & no internal assigned_volunteers list
        cd = self.client.get("/api/disasters").get_json()
        self.assertEqual(len(cd), 1)
        self.assertNotIn("assigned_volunteers", cd[0])

        # Citizen finds nearest shelters ranked by Dijkstra distance
        sh = self.client.get("/api/shelters?origin=Clock%20Tower").get_json()
        self.assertGreaterEqual(len(sh), 6)
        self.assertIsNotNone(sh[0]["distance_km"])

        # Role tab mismatch protection on login
        self.client.post("/api/logout")
        mismatch = self.client.post("/api/login", json={"username": "admin", "password": "admin123", "expected_role": "user"})
        self.assertEqual(mismatch.status_code, 403)

        # 2. Admin / EOC flow: verify -> smart assign -> alert -> shelter -> road -> DAA -> overview -> system design
        adm = self.client.post("/api/login", json={"username": "admin", "password": "admin123", "expected_role": "admin"})
        self.assertEqual(adm.status_code, 200)
        self.assertEqual(self.client.post("/api/verify", json={"disaster_id": did}).status_code, 200)
        aa = self.client.post("/api/auto-assign", json={"disaster_id": did})
        self.assertEqual(aa.status_code, 200)
        assigned_vid = aa.get_json()["assigned"][0]["volunteer_id"]

        # Alert broadcast + toggle
        al = self.client.post("/api/alerts", json={"title": "Smoke Exclusion Zone", "severity": "Critical", "target_location": "Clock Tower", "message": "Keep 200m clear of market lane."})
        self.assertEqual(al.status_code, 201)
        aid = al.get_json()["alert_id"]
        self.assertEqual(self.client.post(f"/api/alerts/{aid}/toggle").status_code, 200)

        # Shelter update
        sid = sh[0]["id"]
        self.assertEqual(self.client.post(f"/api/shelters/{sid}/update", json={"occupied": 50, "status": "Open"}).status_code, 200)

        # DAA & overview & system design & audit & CSV export
        self.assertTrue(self.client.post("/api/compare-routing", json={"from": "Prem Nagar", "to": "Sahastradhara"}).get_json()["paths_equal_cost"])
        self.assertGreaterEqual(self.client.post("/api/optimize", json={"disaster_id": did}).get_json()["knapsack"]["dp_advantage"], 0)
        self.assertTrue(self.client.get("/api/mst").get_json()["spans_entire_city"])
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 200)
        self.assertEqual(len(self.client.get("/api/admin/system-design").get_json()["tables"]), 10)
        self.assertGreater(len(self.client.get("/api/admin/audit-logs").get_json()), 3)
        csv_resp = self.client.get("/api/admin/export-csv")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("Tracking Code", csv_resp.data.decode("utf-8-sig"))

        # 3. Responder flow: strict RBAC, safe route, nearest shelters, stage -> OnScene, check-in, SitRep
        self.client.post("/api/logout")
        vlogin = self.client.post("/api/login", json={"username": assigned_vid, "password": "1234", "expected_role": "volunteer"})
        self.assertEqual(vlogin.status_code, 200)
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 403)
        self.assertEqual(self.client.get("/api/mst").status_code, 403)
        self.assertEqual(self.client.post("/api/report", json={"type": "Fire", "location": "ISBT", "description": "no"}).status_code, 403)

        mission = self.client.get("/api/volunteer-mission").get_json()
        self.assertEqual(mission["disaster_details"]["id"], did)
        self.assertIn("recommended_route", mission)
        self.assertGreaterEqual(len(mission["nearest_shelters"]), 1)
        self.assertEqual(self.client.post("/api/volunteer-stage", json={"stage": "OnScene"}).status_code, 200)
        self.assertEqual(self.client.post("/api/volunteer-location", json={"location": "Dalanwala"}).status_code, 200)
        self.assertEqual(self.client.post("/api/volunteer-update", json={"disaster_id": did, "priority": "Crisis", "description": "Fire contained on ground floor."}).status_code, 200)

        # 4. Admin closes incident with notes & releases responder
        self.client.post("/api/logout")
        self.client.post("/api/login", json={"username": "admin", "password": "admin123", "expected_role": "admin"})
        res = self.client.post("/api/resolve", json={"disaster_id": did, "closure_notes": "Hazard neutralized and cleared."})
        self.assertEqual(res.status_code, 200)


if __name__ == "__main__":
    unittest.main()
