"""Verified Dehradun reference data ONLY:
- 13 real areas & 22 real curved road corridors (OSRM street geometry)
- 6 verified hospitals & staging grounds (0 occupied)
- 7 verified official rescue agencies (Fire, SDRF, NDRF RRC, 108 Ambulance, Police 112, DEOC, QRT)
  NOTE: zero hardcoded login passwords — admin sets field-unit logins anytime in Units & Directory.
- Zero dummy incidents, zero fake citizen users, zero random advisories.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from db import get_db

NETWORK_JSON = Path(__file__).resolve().parent / "data" / "dehradun_network.json"

DEFAULT_SETTINGS: list[tuple[str, str, str]] = [
    ("app_name", "Dehradun DEOC", "Operations portal display title"),
    ("region_name", "Dehradun District, Uttarakhand", "Operational jurisdiction"),
    ("office_address", "Collectorate Compound, Dehradun – 248001", "District Emergency Operations Center address"),
    ("tracking_prefix", "DDN", "Case reference prefix"),
    ("emergency_speed_kmh", "35", "Fallback emergency vehicle speed (km/h)"),
    ("skill_match_boost_km", "3.0", "Priority preference (km equivalent) for matching response specialty"),
    ("helpline_emergency", "112", "National Emergency Response Support System"),
    ("helpline_deoc", "1077", "District Emergency Operations Center (Toll-Free)"),
    ("helpline_deoc_landline", "0135-2726066", "Dehradun Collectorate Control Room"),
    ("helpline_ambulance", "108", "Emergency Medical Ambulance"),
    ("helpline_fire", "101", "Fire & Rescue Services"),
    ("helpline_usdma", "0135-2664317", "Uttarakhand State Disaster Management Authority"),
    ("sla_critical_min", "15", "Target response time for life-threatening incidents (minutes)"),
    ("sla_high_min", "30", "Target response time for high-severity incidents (minutes)"),
    ("sla_standard_min", "60", "Target response time for standard incidents (minutes)"),
    ("require_photo_proof", "false", "Require at least one scene photo when citizens file reports"),
    ("max_evidence_per_report", "3", "Maximum proof photos allowed per upload"),
    ("supply_truck_capacity", "20", "Standard relief vehicle load capacity (units)"),
    ("default_map_zoom", "12", "Initial map zoom level"),
]

# Verified Dehradun hospitals & civic staging ground (occupied starts at 0)
VERIFIED_FACILITIES: list[tuple[str, str, str, str, float, float, int, str]] = [
    ("Govt. Doon Medical College Hospital", "Hospital", "Clock Tower", "New Road, Race Course, Dehradun – 248001", 30.3165, 78.0443, 500, "0135-2726020"),
    ("Pt. Deen Dayal Upadhyaya (Coronation) Hospital", "Hospital", "Survey Chowk", "Curzon Road, Dalanwala, Dehradun – 248001", 30.3204, 78.0519, 250, "0135-2653984"),
    ("Shri Mahant Indiresh Hospital", "Hospital", "Railway Station", "Patel Nagar, Dehradun – 248001", 30.3160, 78.0322, 600, "0135-6672600"),
    ("Max Super Speciality Hospital", "Hospital", "Malsi / Rajpur", "Mussoorie Diversion Rd, Malsi, Dehradun – 248001", 30.3642, 78.0785, 220, "0135-7193333"),
    ("CMI Hospital (Combined Medical Institute)", "Hospital", "Dalanwala", "54 Haridwar Road, Race Course, Dehradun – 248001", 30.3135, 78.0531, 140, "0135-2720238"),
    ("Parade Ground Emergency Staging Area", "Staging Ground", "Survey Chowk", "Lansdowne Chowk / Parade Ground, Dehradun – 248001", 30.3245, 78.0481, 1000, "0135-2726066"),
]

# Verified official Dehradun life-saving rescue agencies (dispatchable immediately, no fake login passwords!)
VERIFIED_RESCUE_AGENCIES: list[tuple[str, str, str, str, str, str, str]] = [
    ("FIRE-DDN-01", "Dehradun Central Fire Station", "Fire & Hazmat", "Fire Service", "Clock Tower", "Gandhi Road, near Tehsil Chowk, Dehradun – 248001", "0135-2716242"),
    ("SDRF-UK-01", "Uttarakhand SDRF Rescue Team", "SDRF / Heavy Rescue", "SDRF", "Sahastradhara", "SDRF HQ / Jolly Grant & Sahastradhara staging, Dehradun", "0135-2410197"),
    ("NDRF-RRC-01", "NDRF 15th Bn Regional Response Centre", "SDRF / Heavy Rescue", "NDRF", "ISBT Dehradun", "NDRF RRC Dehradun (under 15th Bn Rudrapur), Uttarakhand", "05949-231199"),
    ("AMB-108-HQ", "108 Emergency Ambulance (Coronation Hub)", "Medical & Trauma", "Ambulance Service", "Survey Chowk", "Coronation Hospital Premises, Curzon Road, Dehradun", "108"),
    ("POL-PCR-112", "Dehradun Police Control Room (112)", "Traffic & Access", "Police", "Survey Chowk", "12 Subhash Road, Police HQ, Dehradun – 248001", "0135-2712685"),
    ("DEOC-LOG-01", "Dehradun DEOC Relief & Logistics", "Relief & Logistics", "DEOC", "Dalanwala", "Collectorate Compound, Dehradun – 248001", "0135-2726066"),
    ("QRT-WEST-01", "Chakrata Road Quick Response Team", "Search & Evacuation", "Emergency Unit", "Prem Nagar", "Prem Nagar / Chakrata Rd Corridor, Dehradun", "112"),
]

DEFAULT_SKILL_GROUPS: list[tuple[str, int, int, str]] = [
    ("Medical & Trauma", 9, 4, "EMT, ambulance triage, and first response"),
    ("SDRF / Heavy Rescue", 10, 5, "Collapse, flood, and landslide extraction"),
    ("Fire & Hazmat", 9, 4, "Fire suppression and hazardous material response"),
    ("Search & Evacuation", 8, 3, "Missing-person search and evacuation"),
    ("Relief & Logistics", 6, 2, "Food, water, shelter, and supply distribution"),
    ("Traffic & Access", 5, 2, "Road clearance and corridor control"),
    ("Communications", 6, 3, "Field radio and control-room coordination"),
]

DEFAULT_CATEGORIES: list[tuple[str, int, list[str], int]] = [
    ("Road Accident", 10, ["Medical & Trauma", "Traffic & Access", "SDRF / Heavy Rescue"], 15),
    ("Fire Emergency", 14, ["Fire & Hazmat", "Medical & Trauma", "SDRF / Heavy Rescue"], 15),
    ("Flood / Waterlogging", 16, ["SDRF / Heavy Rescue", "Search & Evacuation", "Relief & Logistics", "Medical & Trauma"], 15),
    ("Landslide / Slope Failure", 15, ["SDRF / Heavy Rescue", "Search & Evacuation", "Traffic & Access"], 20),
    ("Earthquake / Collapse", 18, ["SDRF / Heavy Rescue", "Search & Evacuation", "Medical & Trauma", "Communications"], 15),
    ("Medical Emergency", 10, ["Medical & Trauma", "Traffic & Access"], 15),
    ("Fallen Tree / Road Block", 8, ["Traffic & Access", "Relief & Logistics"], 30),
    ("Public Safety / Other", 10, ["Relief & Logistics", "Communications"], 60),
]

DEFAULT_SUPPLIES: list[tuple[str, int, int, str]] = [
    ("Drinking Water", 9, 5, "crate"),
    ("First Aid Kits", 9, 2, "kit"),
    ("Oxygen Cylinders", 10, 6, "cylinder"),
    ("Stretchers", 8, 4, "unit"),
    ("Fire Suppression Gear", 9, 5, "set"),
    ("Dry Ration Packs", 7, 4, "pack"),
    ("Blankets", 6, 3, "bundle"),
    ("Rescue Ropes", 7, 2, "coil"),
    ("Emergency Lighting", 6, 1, "unit"),
    ("Sandbags", 7, 5, "bundle"),
]


def seed_reference_data() -> None:
    """Idempotently load verified Dehradun reference geography, real hospitals, and real rescue agencies."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_db(commit=True) as conn:
        for k, v, desc in DEFAULT_SETTINGS:
            conn.execute("INSERT OR IGNORE INTO app_settings (key, value, description, updated_at) VALUES (?, ?, ?, ?)", (k, v, desc, now))

        if conn.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == 0 and NETWORK_JSON.is_file():
            net = json.loads(NETWORK_JSON.read_text(encoding="utf-8"))
            for loc in net.get("locations", []):
                conn.execute("INSERT INTO locations (name, lat, lon, zone_code, landmark, created_at) VALUES (?, ?, ?, ?, ?, ?)", (loc["name"], loc["lat"], loc["lon"], loc.get("zone_code", ""), loc.get("landmark", ""), now))
            for rd in net.get("roads", []):
                u, v = (rd["loc_a"], rd["loc_b"]) if rd["loc_a"] < rd["loc_b"] else (rd["loc_b"], rd["loc_a"])
                conn.execute("INSERT OR IGNORE INTO roads (loc_a, loc_b, road_name, distance_km, typical_min, geometry_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)", (u, v, rd.get("road_name", ""), float(rd["distance_km"]), float(rd.get("typical_min", 5.0)), json.dumps(rd.get("geometry", [])), now))

        for name, val, cost, desc in DEFAULT_SKILL_GROUPS:
            conn.execute("INSERT OR IGNORE INTO skill_groups (name, value_score, cost_units, description) VALUES (?, ?, ?, ?)", (name, val, cost, desc))
        for name, budget, prefs, sla in DEFAULT_CATEGORIES:
            conn.execute("INSERT OR IGNORE INTO disaster_categories (name, default_budget, preferred_skills_json, default_sla_min, is_active) VALUES (?, ?, ?, ?, 1)", (name, budget, json.dumps(prefs), sla))
        for name, val, wt, unit in DEFAULT_SUPPLIES:
            conn.execute("INSERT OR IGNORE INTO supply_catalog (name, value_score, weight_units, unit_label) VALUES (?, ?, ?, ?)", (name, val, wt, unit))

        if conn.execute("SELECT COUNT(*) FROM shelters").fetchone()[0] == 0:
            for name, kind, loc, addr, lat, lon, cap, phone in VERIFIED_FACILITIES:
                conn.execute("INSERT INTO shelters (name, kind, location, address, lat, lon, capacity, occupied, contact_phone, status, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, 'Open', ?)", (name, kind, loc, addr, lat, lon, cap, phone, now))

        # Seed verified official Dehradun rescue agencies cleanly (INSERT OR IGNORE keeps existing assignments intact!)
        for uid, uname, grp, atype, loc, addr, phone in VERIFIED_RESCUE_AGENCIES:
            conn.execute(
                "INSERT OR IGNORE INTO volunteers (id, name, skill_group, agency_type, location, address, phone, is_available, mission_stage) VALUES (?, ?, ?, ?, ?, ?, ?, 1, 'Standby')",
                (uid, uname, grp, atype, loc, addr, phone),
            )
