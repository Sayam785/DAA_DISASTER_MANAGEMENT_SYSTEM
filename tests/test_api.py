"""End-to-end production tests: clean first-run setup, real Dehradun road geometries, photo proof & RBAC."""

from __future__ import annotations

import hashlib
import io
import os
import tempfile
import unittest
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="resqflow-prod-test-"))
os.environ["RESQFLOW_DB_PATH"] = str(_TMP / "deoc.db")
os.environ["RESQFLOW_UPLOAD_DIR"] = str(_TMP / "uploads")

from app import create_app

VALID_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


class TestProductionDEOC(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def test_full_clean_lifecycle(self):
        # 1. Fresh DB starts with zero admins, zero incidents, zero advisories
        cfg = self.client.get("/api/config").get_json()
        self.assertTrue(cfg["needs_setup"])
        self.assertEqual(self.client.get("/api/disasters").status_code, 401)

        # 2. First-run administrator setup succeeds ONCE and permanently locks afterward
        s = self.client.post("/api/setup", json={
            "full_name": "Control Officer", "username": "ddmo_admin", "phone": "0135-2726066",
            "password": "StrongPassword99", "confirm_password": "StrongPassword99",
        })
        self.assertEqual(s.status_code, 201)
        self.assertFalse(self.client.get("/api/config").get_json()["needs_setup"])
        self.assertEqual(self.client.post("/api/setup", json={"full_name": "Intruder", "username": "bad", "password": "StrongPassword99"}).status_code, 403)

        # 3. Verified Dehradun reference data loaded (13 real areas, 22 curved real street corridors, 6 hospitals/staging at 0 occupied)
        md = self.client.get("/api/map-data").get_json()
        self.assertEqual(len(md["locations"]), 13)
        self.assertEqual(len(md["graph"]["edges"]), 22)
        self.assertGreater(len(md["graph"]["edges"][0]["geometry"]), 10)
        self.assertEqual(len(md["disasters"]), 0)
        self.assertEqual(len(md["volunteers"]), 7)  # 7 verified official Dehradun rescue agencies
        self.assertEqual(len(md["shelters"]), 6)
        self.assertTrue(all(f["occupied"] == 0 for f in md["shelters"]))
        self.assertEqual(len(self.client.get("/api/alerts?all=1").get_json()), 0)

        # 4. Route planner returns real curved polyline + road names
        rt = self.client.post("/api/plan-route", json={"from": "ISBT Dehradun", "to": "Sahastradhara"}).get_json()
        self.assertGreater(len(rt["geometry"]), 20)
        self.assertGreater(len(rt["directions"]), 0)
        self.assertGreater(rt["distance_km"], 5.0)

        # 5. Admin creates a real response unit
        u_res = self.client.post("/api/admin/responders", json={
            "id": "unit-01", "name": "SDRF Team Alpha", "skill_group": "SDRF / Heavy Rescue",
            "location": "Survey Chowk", "password": "UnitPassword99",
        })
        self.assertEqual(u_res.status_code, 201)

        # 6. Citizen registers, spoofed file rejected, valid PNG photo proof accepted
        self.client.post("/api/logout")
        self.assertEqual(self.client.post("/api/register", json={"username": "resident1", "full_name": "Resident One", "password": "UserPassword99"}).status_code, 201)
        self.assertEqual(self.client.post("/api/plan-route", json={"from": "Clock Tower", "to": "Jakhan"}).status_code, 403)
        spoof = self.client.post("/api/report", data={"type": "Road Accident", "location": "Clock Tower", "severity": "7", "description": "Fake file test", "photos": (io.BytesIO(b"<html>bad</html>"), "proof.jpg")}, content_type="multipart/form-data")
        self.assertEqual(spoof.status_code, 400)
        rep = self.client.post("/api/report", data={"type": "Road Accident", "location": "Clock Tower", "severity": "9", "is_emergency": "true", "description": "Real vehicle collision on Rajpur Road", "photos": (io.BytesIO(VALID_PNG), "scene.png")}, content_type="multipart/form-data")
        self.assertEqual(rep.status_code, 201)
        did = rep.get_json()["disaster_id"]
        ev = self.client.get("/api/disasters").get_json()[0]["evidence"][0]
        self.assertEqual(ev["sha256_hash"], hashlib.sha256(VALID_PNG).hexdigest())

        # Unrelated citizen gets 403 on evidence photo
        self.client.post("/api/logout")
        self.client.post("/api/register", json={"username": "resident2", "full_name": "Resident Two", "password": "UserPassword99"})
        self.assertEqual(self.client.get(ev["url"]).status_code, 403)

        # 7. Admin verifies, runs resource planner, dispatches nearest unit, inspects photo, exports CSV
        self.client.post("/api/logout")
        self.assertEqual(self.client.post("/api/login", json={"username": "ddmo_admin", "password": "StrongPassword99", "expected_role": "admin"}).status_code, 200)
        with self.client.get(ev["url"]) as r_ev:
            self.assertEqual(r_ev.status_code, 200)
            self.assertEqual(r_ev.headers["X-Content-Type-Options"], "nosniff")
        rp = self.client.post("/api/plan-resources", json={"disaster_id": did}).get_json()
        self.assertGreaterEqual(len(rp["recommended_units"]), 1)
        dopt = self.client.post("/api/dispatch-options", json={"disaster_id": did}).get_json()
        self.assertEqual(len(dopt["options"]), 8)  # 7 seeded agencies + unit-01
        self.assertGreater(len(dopt["options"][0]["geometry"]), 5)
        self.assertEqual(self.client.post("/api/admin/responders/FIRE-DDN-01/password", json={"password": "FirePassword99"}).status_code, 200)
        self.assertEqual(self.client.post("/api/verify", json={"disaster_id": did}).status_code, 200)
        self.assertEqual(self.client.post("/api/auto-assign", json={"disaster_id": did}).status_code, 200)
        self.assertTrue(self.client.get("/api/network-status").get_json()["all_areas_reachable"])
        self.assertTrue(self.client.get("/api/essential-corridors").get_json()["all_areas_connected"])

        # 8. Check unrecognized supply garbage is NOT faked & assigned unit logs OnScene
        from optimisation_engine import get_supplies_allocation
        s_chk = get_supplies_allocation(["1234", "First Aid Kits"], {"First Aid Kits": {"value": 9, "weight": 2}}, capacity=20)
        self.assertEqual(s_chk["unrecognized_items"], ["1234"])
        self.assertEqual(s_chk["selected_supplies"], ["First Aid Kits"])
        self.client.post("/api/logout")
        self.assertEqual(self.client.post("/api/login", json={"username": "ddmo_admin", "password": "StrongPassword99", "expected_role": "admin"}).status_code, 200)
        assigned_vid = self.client.get("/api/disasters").get_json()[0]["assigned_volunteers"][0]
        if assigned_vid == "unit-01":
            upw = "UnitPassword99"
        else:
            self.client.post(f"/api/admin/responders/{assigned_vid}/password", json={"password": "AgencyPassword99"})
            upw = "AgencyPassword99"
        self.client.post("/api/logout")
        self.assertEqual(self.client.post("/api/login", json={"username": assigned_vid, "password": upw, "expected_role": "volunteer"}).status_code, 200)
        with self.client.get(ev["url"]) as r_ev2:
            self.assertEqual(r_ev2.status_code, 200)
        mission = self.client.get("/api/volunteer-mission").get_json()
        self.assertGreaterEqual(len(mission["recommended_route"]["geometry"]), 1)
        self.assertEqual(self.client.post("/api/volunteer-stage", json={"stage": "OnScene"}).status_code, 200)
        gps_r = self.client.post("/api/volunteer-gps", json={"lat": 30.3285, "lon": 78.0462})
        self.assertEqual(gps_r.status_code, 200)
        self.assertAlmostEqual(gps_r.get_json()["gps"]["lat"], 30.3285, places=4)

        # 9. Admin inspects live GPS + active route on map, tests road-closure impact warning, audit search & directory deletes
        self.client.post("/api/logout")
        self.client.post("/api/login", json={"username": "ddmo_admin", "password": "StrongPassword99", "expected_role": "admin"})
        md_live = self.client.get("/api/map-data").get_json()
        tracked = next(v for v in md_live["volunteers"] if v["id"] == assigned_vid)
        self.assertTrue(tracked["is_live_gps"])
        self.assertTrue(tracked["has_login"])
        self.assertIsNotNone(tracked["active_route"])

        # Blocking a road checks active missions and returns impact_warning (reopen right after)
        edges = md_live["graph"]["edges"]
        e0 = edges[0]
        br = self.client.post("/api/block-road", json={"from": e0["from"], "to": e0["to"], "reason": "Test hazard"})
        self.assertEqual(br.status_code, 200)
        self.assertIn("impact_warning", br.get_json())
        self.assertEqual(self.client.post("/api/unblock-road", json={"from": e0["from"], "to": e0["to"]}).status_code, 200)

        # Deleting a deployed unit is rejected (409)
        self.assertEqual(self.client.delete(f"/api/admin/responders/{assigned_vid}").status_code, 409)

        # Audit search returns matching live GPS event
        aud = self.client.get("/api/admin/audit-logs?q=live+gps&limit=50").get_json()
        self.assertGreaterEqual(len(aud), 1)

        # 10. Resolve incident, delete idle unit + facility, verify CSV export
        self.assertEqual(self.client.post("/api/resolve", json={"disaster_id": did, "closure_notes": "Road cleared and injured shifted to Doon Hospital."}).status_code, 200)
        self.assertEqual(self.client.delete("/api/admin/responders/unit-01").status_code, 200)
        sh_id = self.client.get("/api/admin/directory").get_json()["shelters"][0]["id"]
        self.assertEqual(self.client.delete(f"/api/admin/shelters/{sh_id}").status_code, 200)
        csv_resp = self.client.get("/api/admin/export-csv")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("Case ID", csv_resp.data.decode("utf-8-sig"))


if __name__ == "__main__":
    unittest.main()
