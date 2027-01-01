"""Normalized SQLite WAL persistence for ResQFlow 3.0 with non-destructive migrations and audit ledger."""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from werkzeug.security import generate_password_hash

from graph_engine import DEHRADUN_LOCATIONS

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("RESQFLOW_DB_PATH", str(BASE_DIR / "resqflow.db")))
SCHEMA_PATH = BASE_DIR / "schema.sql"
_init_lock = threading.Lock()

GROUPS = ["Medical", "NDRF", "Rescue", "Logistics", "Firefighting", "Search", "Transport", "Comms"]
DISASTER_TYPES = ["Fire", "Flood", "Earthquake", "Landslide", "Medical", "Accident", "Other"]
MISSION_STAGES = ["Standby", "EnRoute", "OnScene", "Stabilized"]
SHELTER_KINDS = ["Shelter", "Hospital", "Relief Camp"]
ALERT_SEVERITIES = ["Info", "Warning", "Critical"]


def compute_sla_minutes(severity: int, is_emergency: bool) -> int:
    """Government SLA target response time in minutes based on triage level."""
    if is_emergency or severity >= 9:
        return 15
    if severity >= 7:
        return 30
    return 60


def make_tracking_code(disaster_id: int, year: int | None = None) -> str:
    yr = year or datetime.now().year
    return f"DDN-{yr}-{disaster_id:04d}"


@contextmanager
def get_db(*, commit: bool = False) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(str(DB_PATH), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 10000")
    try:
        yield conn
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _add_col_if_missing(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    if column not in _table_columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _migrate_disasters_schema(conn: sqlite3.Connection) -> None:
    """Non-destructively upgrade legacy disasters table (expanding status CHECK and adding new fields)."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='disasters'").fetchone()
    if not row:
        return
    sql_txt = row["sql"] or ""
    cols = _table_columns(conn, "disasters")
    needs_rebuild = ("'Verified'" not in sql_txt) or ("'OnScene'" not in sql_txt) or ("tracking_code" not in cols)
    if not needs_rebuild:
        return

    # Safe SQLite table rebuild preserving every existing incident row and primary key ID
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        """
        CREATE TABLE disasters_v3 (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            tracking_code     TEXT UNIQUE,
            type              TEXT NOT NULL,
            severity          INTEGER NOT NULL CHECK(severity BETWEEN 1 AND 10),
            is_emergency      INTEGER NOT NULL DEFAULT 0 CHECK(is_emergency IN (0, 1)),
            people_affected   INTEGER NOT NULL DEFAULT 1 CHECK(people_affected >= 0),
            volunteers_needed INTEGER NOT NULL DEFAULT 1 CHECK(volunteers_needed BETWEEN 1 AND 50),
            supplies_needed   TEXT NOT NULL DEFAULT '',
            description       TEXT NOT NULL DEFAULT '',
            reported_by       TEXT NOT NULL,
            location          TEXT NOT NULL,
            status            TEXT NOT NULL DEFAULT 'Pending' CHECK(status IN ('Pending', 'Verified', 'InProgress', 'OnScene', 'Resolved')),
            sla_minutes       INTEGER NOT NULL DEFAULT 60,
            verified_by       TEXT,
            closure_notes     TEXT,
            created_at        TEXT NOT NULL,
            created_epoch     REAL NOT NULL,
            resolved_at       TEXT
        )
        """
    )
    existing = conn.execute("SELECT * FROM disasters ORDER BY id").fetchall()
    for r in existing:
        rkeys = set(r.keys())
        did = int(r["id"])
        sev = int(r["severity"])
        emg = 1 if int(r["is_emergency"]) else 0
        tcode = (r["tracking_code"] if "tracking_code" in rkeys and r["tracking_code"] else make_tracking_code(did))
        sla = int(r["sla_minutes"]) if "sla_minutes" in rkeys and r["sla_minutes"] else compute_sla_minutes(sev, bool(emg))
        conn.execute(
            """
            INSERT INTO disasters_v3 (
                id, tracking_code, type, severity, is_emergency, people_affected,
                volunteers_needed, supplies_needed, description, reported_by, location,
                status, sla_minutes, verified_by, closure_notes, created_at, created_epoch, resolved_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                did, tcode, r["type"], sev, emg,
                int(r["people_affected"]) if "people_affected" in rkeys and r["people_affected"] is not None else 1,
                int(r["volunteers_needed"]), r["supplies_needed"] or "", r["description"] or "",
                r["reported_by"], r["location"], r["status"], sla,
                r["verified_by"] if "verified_by" in rkeys else None,
                r["closure_notes"] if "closure_notes" in rkeys else None,
                r["created_at"], float(r["created_epoch"]), r["resolved_at"],
            ),
        )
    conn.execute("DROP TABLE disasters")
    conn.execute("ALTER TABLE disasters_v3 RENAME TO disasters")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_disasters_status ON disasters(status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_disasters_reported_by ON disasters(reported_by)")
    conn.execute("PRAGMA foreign_keys = ON")


def init_db() -> None:
    with _init_lock:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        with get_db(commit=True) as conn:
            # First run base schema for fresh DBs (and new tables for existing DBs)
            if SCHEMA_PATH.is_file():
                ddl = SCHEMA_PATH.read_text(encoding="utf-8")
                # Only skip index creation on disasters if legacy disasters lacks new columns (we create after migration)
                conn.executescript(ddl)

            # Non-destructive upgrades for existing databases from ResQFlow 2.0
            _add_col_if_missing(conn, "users", "full_name", "TEXT NOT NULL DEFAULT ''")
            _add_col_if_missing(conn, "users", "phone", "TEXT NOT NULL DEFAULT ''")
            _add_col_if_missing(conn, "users", "last_login_at", "TEXT")
            _add_col_if_missing(conn, "volunteers", "mission_stage", "TEXT NOT NULL DEFAULT 'Standby'")
            _add_col_if_missing(conn, "blocked_roads", "reason", "TEXT NOT NULL DEFAULT 'Administrative closure'")
            _migrate_disasters_schema(conn)

            # Backfill tracking_code for any row still missing it
            for r in conn.execute("SELECT id, created_at FROM disasters WHERE tracking_code IS NULL OR tracking_code = ''").fetchall():
                yr = int(str(r["created_at"])[:4]) if str(r["created_at"])[:4].isdigit() else datetime.now().year
                conn.execute("UPDATE disasters SET tracking_code = ? WHERE id = ?", (make_tracking_code(int(r["id"]), yr), int(r["id"])))

            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            # Seed users only on empty users table
            if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
                admin_pw = os.getenv("RESQFLOW_ADMIN_PASS", "admin123")
                demo_pw = os.getenv("RESQFLOW_DEMO_PASS", "1234")
                conn.execute(
                    "INSERT INTO users (username, password_hash, role, full_name, phone, created_at) VALUES (?, ?, 'admin', ?, ?, ?)",
                    ("admin", generate_password_hash(admin_pw), "District EOC Commander", "1077", now),
                )
                for i in range(1, 6):
                    conn.execute(
                        "INSERT INTO users (username, password_hash, role, full_name, phone, created_at) VALUES (?, ?, 'user', ?, ?, ?)",
                        (f"user{i}", generate_password_hash(demo_pw), f"Citizen User {i}", "", now),
                    )
                for i in range(101, 121):
                    conn.execute(
                        "INSERT INTO users (username, password_hash, role, full_name, phone, created_at) VALUES (?, ?, 'volunteer', ?, ?, ?)",
                        (f"v{i}", generate_password_hash(demo_pw), f"Responder {i}", "", now),
                    )

            # Seed 20 responders only when empty
            if conn.execute("SELECT COUNT(*) FROM volunteers").fetchone()[0] == 0:
                locs = list(DEHRADUN_LOCATIONS.keys())
                for i in range(101, 121):
                    vid = f"v{i}"
                    grp = GROUPS[i % len(GROUPS)]
                    loc = locs[i % len(locs)]
                    conn.execute(
                        "INSERT INTO volunteers (id, name, skill_group, location, is_available, mission_stage) VALUES (?, ?, ?, ?, 1, 'Standby')",
                        (vid, f"Personnel {i}", grp, loc),
                    )

            # Seed 3 initial incidents once on a brand-new DB
            if conn.execute("SELECT COUNT(*) FROM disasters").fetchone()[0] == 0:
                epoch = time.time()
                samples = [
                    ("Flood", 9, 1, 18, 3, "Water, First Aid, Ropes, Flashlights", "Waterlogging near Sahastradhara bridge; evacuation assistance needed.", "user1", "Sahastradhara", epoch - 1800),
                    ("Fire", 7, 0, 6, 2, "Fire Gear, Oxygen, First Aid", "Electrical short-circuit fire in commercial building near Clock Tower.", "user2", "Clock Tower", epoch - 900),
                    ("Landslide", 8, 1, 11, 2, "Ropes, Stretchers, First Aid, Food", "Minor slope slip blocking uphill lane toward Jakhan.", "user1", "Jakhan", epoch - 300),
                ]
                for dt, sev, emg, people, vn, sup, desc, rep, loc, ep in samples:
                    ts = datetime.fromtimestamp(ep).strftime("%Y-%m-%d %H:%M:%S")
                    sla = compute_sla_minutes(sev, bool(emg))
                    cur = conn.execute(
                        """
                        INSERT INTO disasters (
                            type, severity, is_emergency, people_affected, volunteers_needed,
                            supplies_needed, description, reported_by, location, status,
                            sla_minutes, created_at, created_epoch
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending', ?, ?, ?)
                        """,
                        (dt, sev, emg, people, vn, sup, desc, rep, loc, sla, ts, ep),
                    )
                    did = int(cur.lastrowid)
                    tcode = make_tracking_code(did)
                    conn.execute("UPDATE disasters SET tracking_code = ? WHERE id = ?", (tcode, did))
                    conn.execute(
                        "INSERT INTO incident_timeline (disaster_id, stage, actor, actor_role, note, created_at) VALUES (?, 'Pending', ?, 'user', ?, ?)",
                        (did, rep, f"Incident logged ({tcode}) via citizen portal.", ts),
                    )

            # Seed 6 realistic Dehradun emergency shelters & hospitals once
            if conn.execute("SELECT COUNT(*) FROM shelters").fetchone()[0] == 0:
                shelter_seed = [
                    ("Doon Medical College Hospital", "Hospital", "Clock Tower", 240, 148, "0135-2726000", "Open"),
                    ("ISBT Emergency Relief Camp", "Relief Camp", "ISBT", 320, 95, "0135-2641077", "Open"),
                    ("Rajpur Govt. School Shelter", "Shelter", "Rajpur Road", 180, 42, "0135-2734100", "Open"),
                    ("Prem Nagar Community Hall", "Shelter", "Prem Nagar", 150, 28, "0135-2770200", "Open"),
                    ("Sahastradhara Transit Camp", "Relief Camp", "Sahastradhara", 120, 84, "0135-2785100", "Open"),
                    ("Raipur PHC & Trauma Center", "Hospital", "Raipur", 90, 31, "0135-2788108", "Open"),
                ]
                for name, kind, loc, cap, occ, phone, status in shelter_seed:
                    conn.execute(
                        "INSERT INTO shelters (name, kind, location, capacity, occupied, contact_phone, status, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (name, kind, loc, cap, occ, phone, status, now),
                    )

            # Seed 2 baseline civic safety advisories once
            if conn.execute("SELECT COUNT(*) FROM public_alerts").fetchone()[0] == 0:
                alerts_seed = [
                    ("Monsoon Waterlogging Advisory", "Avoid low-lying stretches near Sahastradhara bridge until drainage teams clear waterlogging. Use Raipur or Rajpur Road alternate corridors.", "Warning", "Sahastradhara", "admin", now),
                    ("State Helpline Active (24x7)", "For immediate life-threatening emergencies call 1077 (DEOC) or 112. File structured reports here for rapid team dispatch.", "Info", "All Sectors", "admin", now),
                ]
                for title, message, sev, tgt, by, ts in alerts_seed:
                    conn.execute(
                        "INSERT INTO public_alerts (title, message, severity, target_location, issued_by, is_active, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
                        (title, message, sev, tgt, by, ts),
                    )


def log_audit(conn: sqlite3.Connection, actor: str, actor_role: str, action: str, target: str = "", details: str = "", ip_address: str = "") -> None:
    conn.execute(
        "INSERT INTO audit_logs (actor, actor_role, action, target, details, ip_address, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (actor, actor_role, action, str(target)[:120], str(details)[:500], str(ip_address)[:64], datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )


def add_timeline(conn: sqlite3.Connection, disaster_id: int, stage: str, actor: str, actor_role: str, note: str = "") -> None:
    conn.execute(
        "INSERT INTO incident_timeline (disaster_id, stage, actor, actor_role, note, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (disaster_id, stage, actor, actor_role, str(note)[:300], datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )


def serialize_disaster(row: sqlite3.Row, conn: sqlite3.Connection, *, include_internal: bool = True) -> dict[str, Any]:
    rkeys = set(row.keys())
    did = int(row["id"])
    assigned = [r[0] for r in conn.execute("SELECT volunteer_id FROM disaster_assignments WHERE disaster_id = ? ORDER BY volunteer_id", (did,)).fetchall()]
    updates = [
        {
            "id": int(u["id"]),
            "volunteer_id": u["volunteer_id"],
            "priority": u["priority"],
            "description": u["description"],
            "timestamp": u["created_at"],
        }
        for u in conn.execute("SELECT id, volunteer_id, priority, description, created_at FROM volunteer_updates WHERE disaster_id = ? ORDER BY id DESC", (did,)).fetchall()
    ]
    timeline = [
        {
            "stage": t["stage"],
            "actor": t["actor"] if include_internal else t["actor_role"].title(),
            "actor_role": t["actor_role"],
            "note": t["note"],
            "timestamp": t["created_at"],
        }
        for t in conn.execute("SELECT stage, actor, actor_role, note, created_at FROM incident_timeline WHERE disaster_id = ? ORDER BY id ASC", (did,)).fetchall()
    ]
    created_epoch = float(row["created_epoch"])
    sla_min = int(row["sla_minutes"]) if "sla_minutes" in rkeys and row["sla_minutes"] else compute_sla_minutes(int(row["severity"]), bool(row["is_emergency"]))
    elapsed_min = max(0.0, (time.time() - created_epoch) / 60.0)
    is_resolved = row["status"] == "Resolved"
    remaining_min = round(sla_min - elapsed_min, 1) if not is_resolved else 0.0

    data: dict[str, Any] = {
        "id": did,
        "tracking_code": row["tracking_code"] if "tracking_code" in rkeys and row["tracking_code"] else make_tracking_code(did),
        "type": row["type"],
        "severity": int(row["severity"]),
        "is_emergency": bool(row["is_emergency"]),
        "people_affected": int(row["people_affected"]) if "people_affected" in rkeys and row["people_affected"] is not None else 1,
        "volunteers_needed": int(row["volunteers_needed"]),
        "assigned_count": len(assigned),
        "supplies_needed": row["supplies_needed"],
        "description": row["description"],
        "reported_by": row["reported_by"],
        "location": row["location"],
        "status": row["status"],
        "sla_minutes": sla_min,
        "sla_remaining_min": remaining_min,
        "sla_breached": (not is_resolved) and (elapsed_min > sla_min),
        "verified_by": row["verified_by"] if "verified_by" in rkeys else None,
        "closure_notes": row["closure_notes"] if "closure_notes" in rkeys else None,
        "timestamp": row["created_at"],
        "timestamp_epoch": created_epoch,
        "resolved_at": row["resolved_at"],
        "timeline": timeline,
        "updates": updates if include_internal else [
            {"priority": u["priority"], "description": u["description"], "timestamp": u["timestamp"]} for u in updates
        ],
    }
    if include_internal:
        data["assigned_volunteers"] = assigned
    return data


def serialize_volunteer(row: sqlite3.Row) -> dict[str, Any]:
    rkeys = set(row.keys())
    return {
        "id": row["id"],
        "name": row["name"],
        "group": row["skill_group"],
        "location": row["location"],
        "is_available": bool(row["is_available"]),
        "assigned_to": row["assigned_to"],
        "mission_stage": row["mission_stage"] if "mission_stage" in rkeys and row["mission_stage"] else ("Standby" if row["is_available"] else "EnRoute"),
        "admin_message": row["admin_message"],
        "gps": {"lat": row["gps_lat"], "lon": row["gps_lon"], "timestamp": row["gps_updated_at"]} if row["gps_lat"] is not None else None,
    }


def serialize_shelter(row: sqlite3.Row) -> dict[str, Any]:
    cap = int(row["capacity"])
    occ = int(row["occupied"])
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "kind": row["kind"],
        "location": row["location"],
        "capacity": cap,
        "occupied": occ,
        "available_beds": max(0, cap - occ),
        "occupancy_pct": round((occ / cap) * 100.0, 1) if cap > 0 else 0.0,
        "contact_phone": row["contact_phone"],
        "status": row["status"],
        "updated_at": row["updated_at"],
    }


def serialize_alert(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "title": row["title"],
        "message": row["message"],
        "severity": row["severity"],
        "target_location": row["target_location"],
        "issued_by": row["issued_by"],
        "is_active": bool(row["is_active"]),
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
    }


def get_blocked_edges(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    return [(r["loc_a"], r["loc_b"]) for r in conn.execute("SELECT loc_a, loc_b FROM blocked_roads ORDER BY loc_a, loc_b").fetchall()]


def get_blocked_edge_details(conn: sqlite3.Connection) -> list[dict[str, str]]:
    return [
        {"from": r["loc_a"], "to": r["loc_b"], "reason": r["reason"] if "reason" in r.keys() else "", "blocked_at": r["blocked_at"]}
        for r in conn.execute("SELECT * FROM blocked_roads ORDER BY loc_a, loc_b").fetchall()
    ]
