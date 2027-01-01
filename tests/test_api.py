"""End-to-end API tests: zero-hardcode config, 17-table DB, photo proof + SHA-256, anti-hoax, RBAC & Master Data CRUD."""

from __future__ import annotations

import hashlib
import io
import os
import tempfile
import unittest
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="resqflow-v4-test-"))
os.environ["RESQFLOW_DB_PATH"] = str(_TMP / "test.db")
os.environ["RESQFLOW_UPLOAD_DIR"] = str(_TMP / "uploads")
os.environ["SHOW_DEMO_HINTS"] = "false"

from app import create_app

# Minimal genuine 1x1 PNG binary
VALID_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


class TestResQFlowV4(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def test_public_config_and_17_table_schema(self):
        cfg = self.client.get("/api/config").get_json()
        self.assertIn("helplines", cfg)
        self.assertNotIn("demo_hints", cfg)  # SHOW_DEMO_HINTS=false hides demo hints
        h = self.client.get("/api/health").get_json()
        self.assertTrue(h["ok"])
        self.assertEqual(h["tables"], 17)
        self.assertEqual(self.client.get("/api/evidence/1").status_code, 401)

    def test_photo_proof_spoof_rejection_rbac_and_master_crud(self):
        # 1. Citizen registers & tests spoofed fake image rejection
        self.assertEqual(
            self.client.post("/api/register", json={"username": "cit_a", "password": "Password1", "full_name": "Citizen A"}).status_code,
            201,
        )
        spoof = self.client.post(
            "/api/report",
            data={
                "type": "Accident", "location": "Clock Tower", "severity": "8", "people_affected": "2",
                "description": "Collision near roundabout",
                "photos": (io.BytesIO(b"<script>alert(1)</script>"), "fake.jpg"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(spoof.status_code, 400)
        self.assertIn("genuine", spoof.get_json()["error"].lower())

        # 2. Valid PNG photo proof upload succeeds & computes SHA-256
        rep = self.client.post(
            "/api/report",
            data={
                "type": "Accident", "location": "Clock Tower", "severity": "9", "people_affected": "3",
                "is_emergency": "true", "description": "Real vehicle collision with blocked lane",
                "evidence_caption": "Front lane impact",
                "photos": (io.BytesIO(VALID_PNG), "scene_photo.png"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(rep.status_code, 201)
        did = rep.get_json()["disaster_id"]
        self.assertEqual(rep.get_json()["evidence_count"], 1)

        mine = self.client.get("/api/disasters").get_json()
        ev = mine[0]["evidence"][0]
        self.assertEqual(ev["sha256_hash"], hashlib.sha256(VALID_PNG).hexdigest())
        with self.client.get(ev["url"]) as r_own:
            self.assertEqual(r_own.status_code, 200)

        # 3. Unrelated citizen CANNOT view cit_a's evidence photo (HTTP 403!)
        self.client.post("/api/logout")
        self.client.post("/api/register", json={"username": "cit_b", "password": "Password1"})
        self.assertEqual(self.client.get(ev["url"]).status_code, 403)
        self.assertEqual(self.client.get("/api/admin/master-data").status_code, 403)

        # 4. Admin views photo, verifies headers (nosniff + CSP sandbox), smart-assigns, tests anti-hoax reject on second report
        self.client.post("/api/logout")
        self.assertEqual(self.client.post("/api/login", json={"username": "admin", "password": "admin123", "expected_role": "admin"}).status_code, 200)
        with self.client.get(ev["url"]) as img_resp:
            self.assertEqual(img_resp.status_code, 200)
            self.assertEqual(img_resp.headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(img_resp.headers["Content-Security-Policy"], "sandbox")

        self.assertEqual(self.client.post("/api/verify", json={"disaster_id": did}).status_code, 200)
        aa = self.client.post("/api/auto-assign", json={"disaster_id": did})
        self.assertEqual(aa.status_code, 200)
        vid = aa.get_json()["assigned"][0]["volunteer_id"]

        # Assigned responder CAN view the photo & upload scene_proof photo
        self.client.post("/api/logout")
        self.client.post("/api/login", json={"username": vid, "password": "1234", "expected_role": "volunteer"})
        with self.client.get(ev["url"]) as r_own:
            self.assertEqual(r_own.status_code, 200)
        up2 = self.client.post(
            f"/api/incidents/{did}/evidence",
            data={"caption": "Responder arrival", "photos": (io.BytesIO(VALID_PNG), "onscene.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(up2.status_code, 201)

        # 5. Admin Master Data CRUD: add sector, road, shelter, responder, toggle require_photo_proof
        self.client.post("/api/logout")
        self.client.post("/api/login", json={"username": "admin", "password": "admin123", "expected_role": "admin"})
        self.assertEqual(self.client.post("/api/admin/locations", json={"name": "Patel Nagar", "lat": 30.311, "lon": 78.021, "zone_code": "Z-11"}).status_code, 201)
        self.assertEqual(self.client.post("/api/admin/roads", json={"loc_a": "Patel Nagar", "loc_b": "ISBT", "distance_km": 2.4, "road_type": "Arterial"}).status_code, 201)
        self.assertEqual(self.client.post("/api/admin/shelters", json={"name": "Patel Nagar Relief Hall", "kind": "Shelter", "location": "Patel Nagar", "capacity": 100}).status_code, 201)
        self.assertEqual(self.client.post("/api/admin/responders", json={"id": "v201", "name": "Unit 201", "skill_group": "Medical", "location": "Patel Nagar", "password": "pw1234"}).status_code, 201)
        self.assertEqual(self.client.post("/api/admin/settings", json={"settings": {"require_photo_proof": "true"}}).status_code, 200)

        # Now citizen report WITHOUT photo proof must be blocked with 400!
        self.client.post("/api/logout")
        self.client.post("/api/login", json={"username": "cit_b", "password": "Password1", "expected_role": "user"})
        no_photo = self.client.post("/api/report", json={"type": "Fire", "location": "ISBT", "severity": 6, "description": "No photo attached"})
        self.assertEqual(no_photo.status_code, 400)

        # Admin anti-hoax rejection & restore require_photo_proof=false
        self.client.post("/api/logout")
        self.client.post("/api/login", json={"username": "admin", "password": "admin123", "expected_role": "admin"})
        self.assertEqual(self.client.post("/api/admin/settings", json={"settings": {"require_photo_proof": "false"}}).status_code, 200)
        hoax = self.client.post("/api/report", json={"type": "Other", "location": "ISBT", "severity": 3, "description": "Unverified tip"}).get_json()["disaster_id"]
        self.assertEqual(self.client.post("/api/reject", json={"disaster_id": hoax, "reason": "Duplicate false alarm"}).status_code, 200)

        self.assertEqual(len(self.client.get("/api/admin/system-design").get_json()["tables"]), 17)
        self.assertTrue(self.client.get("/api/mst").get_json()["spans_entire_city"])


if __name__ == "__main__":
    unittest.main()
