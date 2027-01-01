"""Isolated bootstrap seed script for ResQFlow 4.0.

Populates master/config tables ONLY when empty — zero seed constants leak into runtime engines or UI.
Run standalone via: `python seed.py`
"""

from __future__ import annotations

import json
import secrets
import time
from datetime import datetime

from werkzeug.security import generate_password_hash

from config import Settings
from db import get_db

DEFAULT_SETTINGS: list[tuple[str, str, str]] = [
    ("app_name", "ResQFlow", "Platform display name"),
    ("region_name", "Dehradun District", "Operational jurisdiction label"),
    ("tracking_prefix", "DDN", "Prefix for generated incident tracking codes"),
    ("emergency_speed_kmh", "35", "Assumed emergency dispatch speed for ETA estimates"),
    ("skill_match_boost_km", "3.0", "Effective distance boost for skill-matched responders"),
    ("helpline_emergency", "112", "Primary national emergency helpline"),
    ("helpline_deoc", "1077", "District Emergency Operations Center helpline"),
    ("helpline_ambulance", "108", "Emergency ambulance helpline"),
    ("helpline_fire", "101", "Fire and rescue helpline"),
    ("sla_critical_min", "15", "SLA target (minutes) for critical/emergency incidents"),
    ("sla_high_min", "30", "SLA target (minutes) for high-severity incidents (7-8)"),
    ("sla_standard_min", "60", "SLA target (minutes) for standard incidents (1-6)"),
    ("require_photo_proof", "false", "Require at least one proof photo when citizens submit reports"),
    ("max_evidence_per_report", "3", "Maximum proof photos allowed per report"),
    ("supply_truck_capacity", "20", "Default supply knapsack capacity in weight units"),
    ("default_map_zoom", "12", "Initial Leaflet GIS map zoom level"),
]

DEFAULT_LOCATIONS: list[tuple[str, float, float, str]] = [
    ("Clock Tower",   30.3254, 78.0439, "Z-01"),
    ("ISBT",          30.3158, 78.0322, "Z-02"),
    ("Rajpur Road",   30.3397, 78.0680, "Z-03"),
    ("Prem Nagar",    30.3078, 77.9946, "Z-04"),
    ("Jakhan",        30.3512, 78.0735, "Z-05"),
    ("Sahastradhara", 30.3780, 78.1120, "Z-06"),
    ("Ballupur",      30.3290, 78.0795, "Z-07"),
    ("Clement Town",  30.2910, 78.0120, "Z-08"),
    ("Dalanwala",     30.3189, 78.0580, "Z-09"),
    ("Raipur",        30.3630, 78.0840, "Z-10"),
]

DEFAULT_ROADS: list[tuple[str, str, float, str]] = [
    ("Clock Tower", "ISBT", 3.2, "Arterial"),
    ("Clock Tower", "Rajpur Road", 3.8, "Arterial"),
    ("Clock Tower", "Dalanwala", 1.5, "Collector"),
    ("Clock Tower", "Ballupur", 4.1, "Arterial"),
    ("ISBT", "Prem Nagar", 5.6, "Highway"),
    ("ISBT", "Clement Town", 6.2, "Highway"),
    ("ISBT", "Dalanwala", 2.8, "Collector"),
    ("Rajpur Road", "Jakhan", 3.3, "Arterial"),
    ("Rajpur Road", "Ballupur", 2.5, "Collector"),
    ("Rajpur Road", "Raipur", 5.1, "Arterial"),
    ("Jakhan", "Sahastradhara", 5.8, "Hill Road"),
    ("Jakhan", "Raipur", 3.9, "Connector"),
    ("Sahastradhara", "Raipur", 4.2, "Hill Road"),
    ("Prem Nagar", "Clement Town", 4.8, "Bypass"),
    ("Ballupur", "Dalanwala", 2.9, "Collector"),
    ("Ballupur", "Raipur", 4.6, "Arterial"),
    ("Dalanwala", "Rajpur Road", 3.1, "Collector"),
]

DEFAULT_SKILL_GROUPS: list[tuple[str, int, int, str]] = [
    ("Medical", 9, 4, "EMT, triage, and trauma stabilization"),
    ("NDRF", 10, 5, "Heavy rescue, collapse, and flood response"),
    ("Rescue", 8, 3, "General extraction and evacuation"),
    ("Logistics", 6, 2, "Relief distribution and staging"),
    ("Firefighting", 9, 4, "Fire suppression and hazmat containment"),
    ("Search", 7, 3, "Missing persons and landslide search"),
    ("Transport", 5, 2, "Evacuation vehicles and ambulance shuttle"),
    ("Comms", 6, 3, "Field radio and DEOC relay"),
]

DEFAULT_CATEGORIES: list[tuple[str, int, list[str], int]] = [
    ("Fire", 12, ["Firefighting", "Medical", "Rescue"], 15),
    ("Flood", 15, ["NDRF", "Rescue", "Logistics", "Medical"], 15),
    ("Earthquake", 18, ["NDRF", "Rescue", "Search", "Medical"], 15),
    ("Landslide", 14, ["Search", "Rescue", "NDRF", "Transport"], 30),
    ("Medical", 10, ["Medical", "Transport", "Comms"], 15),
    ("Accident", 8, ["Medical", "Rescue", "Transport"], 15),
    ("Other", 10, ["Rescue", "Logistics"], 60),
]

DEFAULT_SUPPLIES: list[tuple[str, int, int, str]] = [
    ("Water", 9, 5, "crate"),
    ("Blankets", 6, 3, "pack"),
    ("First Aid", 8, 2, "kit"),
    ("Food", 7, 4, "ration"),
    ("Ropes", 5, 2, "coil"),
    ("Flashlights", 6, 1, "unit"),
    ("Stretchers", 8, 4, "unit"),
    ("Fire Gear", 9, 5, "set"),
    ("Oxygen", 10, 6, "cylinder"),
    ("Sandbags", 7, 5, "bundle"),
]

DEFAULT_SHELTERS: list[tuple[str, str, str, int, int, str]] = [
    ("Doon Medical College Hospital", "Hospital", "Clock Tower", 240, 148, "0135-2726000"),
    ("ISBT Emergency Relief Camp", "Relief Camp", "ISBT", 320, 95, "0135-2641077"),
    ("Rajpur Govt. School Shelter", "Shelter", "Rajpur Road", 180, 42, "0135-2734100"),
    ("Prem Nagar Community Hall", "Shelter", "Prem Nagar", 150, 28, "0135-2770200"),
    ("Sahastradhara Transit Camp", "Relief Camp", "Sahastradhara", 120, 84, "0135-2785100"),
    ("Raipur PHC & Trauma Center", "Hospital", "Raipur", 90, 31, "0135-2788108"),
]


def seed_if_empty() -> None:
    """Seed configuration & reference catalogs only where empty; never overwrites user/live data."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_db(commit=True) as conn:
        for k, v, desc in DEFAULT_SETTINGS:
            conn.execute(
                "INSERT OR IGNORE INTO app_settings (key, value, description, updated_at) VALUES (?, ?, ?, ?)",
                (k, v, desc, now),
            )

        if conn.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == 0:
            for name, lat, lon, zc in DEFAULT_LOCATIONS:
                conn.execute(
                    "INSERT INTO locations (name, lat, lon, zone_code, created_at) VALUES (?, ?, ?, ?, ?)",
                    (name, lat, lon, zc, now),
                )

        if conn.execute("SELECT COUNT(*) FROM roads").fetchone()[0] == 0:
            for a, b, dist, rtype in DEFAULT_ROADS:
                u, v = (a, b) if a < b else (b, a)
                conn.execute(
                    "INSERT OR IGNORE INTO roads (loc_a, loc_b, distance_km, road_type, created_at) VALUES (?, ?, ?, ?, ?)",
                    (u, v, dist, rtype, now),
                )

        if conn.execute("SELECT COUNT(*) FROM skill_groups").fetchone()[0] == 0:
            for name, val, cost, desc in DEFAULT_SKILL_GROUPS:
                conn.execute(
                    "INSERT INTO skill_groups (name, value_score, cost_units, description) VALUES (?, ?, ?, ?)",
                    (name, val, cost, desc),
                )

        if conn.execute("SELECT COUNT(*) FROM disaster_categories").fetchone()[0] == 0:
            for name, budget, prefs, sla in DEFAULT_CATEGORIES:
                conn.execute(
                    "INSERT INTO disaster_categories (name, default_budget, preferred_skills_json, default_sla_min, is_active) VALUES (?, ?, ?, ?, 1)",
                    (name, budget, json.dumps(prefs), sla),
                )

        if conn.execute("SELECT COUNT(*) FROM supply_catalog").fetchone()[0] == 0:
            for name, val, wt, unit in DEFAULT_SUPPLIES:
                conn.execute(
                    "INSERT INTO supply_catalog (name, value_score, weight_units, unit_label) VALUES (?, ?, ?, ?)",
                    (name, val, wt, unit),
                )

        if conn.execute("SELECT COUNT(*) FROM shelters").fetchone()[0] == 0:
            for name, kind, loc, cap, occ, phone in DEFAULT_SHELTERS:
                conn.execute(
                    "INSERT INTO shelters (name, kind, location, capacity, occupied, contact_phone, status, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'Open', ?)",
                    (name, kind, loc, cap, occ, phone, now),
                )

        if conn.execute("SELECT COUNT(*) FROM public_alerts").fetchone()[0] == 0:
            conn.execute(
                "INSERT INTO public_alerts (title, message, severity, target_location, issued_by, is_active, created_at) VALUES (?, ?, 'Info', 'All Sectors', ?, 1, ?)",
                ("24x7 Emergency Operations Active", "For immediate life-threatening emergencies call 112 or 1077. Attach clear scene photo proof when submitting reports for faster verification.", Settings.BOOTSTRAP_ADMIN_USER, now),
            )

        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            admin_pw = Settings.BOOTSTRAP_ADMIN_PASS or "admin123"
            demo_pw = Settings.BOOTSTRAP_DEMO_PASS or "1234"
            if not Settings.BOOTSTRAP_ADMIN_PASS:
                print(f"  [seed] Initialized default admin '{Settings.BOOTSTRAP_ADMIN_USER}' (set RESQFLOW_ADMIN_PASS in .env to override).")
            conn.execute(
                "INSERT INTO users (username, password_hash, role, full_name, phone, created_at) VALUES (?, ?, 'admin', 'District EOC Commander', '1077', ?)",
                (Settings.BOOTSTRAP_ADMIN_USER, generate_password_hash(admin_pw), now),
            )
            for i in range(1, 6):
                conn.execute(
                    "INSERT INTO users (username, password_hash, role, full_name, phone, created_at) VALUES (?, ?, 'user', ?, '', ?)",
                    (f"user{i}", generate_password_hash(demo_pw), f"Citizen User {i}", now),
                )
            for i in range(101, 121):
                conn.execute(
                    "INSERT INTO users (username, password_hash, role, full_name, phone, created_at) VALUES (?, ?, 'volunteer', ?, '', ?)",
                    (f"v{i}", generate_password_hash(demo_pw), f"Responder {i}", now),
                )

        if conn.execute("SELECT COUNT(*) FROM volunteers").fetchone()[0] == 0:
            groups = [r[0] for r in conn.execute("SELECT name FROM skill_groups ORDER BY name").fetchall()]
            locs = [r[0] for r in conn.execute("SELECT name FROM locations ORDER BY name").fetchall()]
            if groups and locs:
                for i in range(101, 121):
                    conn.execute(
                        "INSERT INTO volunteers (id, name, skill_group, location, is_available, mission_stage) VALUES (?, ?, ?, ?, 1, 'Standby')",
                        (f"v{i}", f"Personnel {i}", groups[i % len(groups)], locs[i % len(locs)]),
                    )


if __name__ == "__main__":
    from db import init_db
    init_db()
    seed_if_empty()
    print("Seed completed cleanly (existing rows preserved).")
