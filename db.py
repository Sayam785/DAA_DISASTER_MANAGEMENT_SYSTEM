"""Thread-safe SQLite persistence for ResQFlow with Werkzeug-hashed passwords."""

from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from werkzeug.security import generate_password_hash

from graph_engine import DEHRADUN_LOCATIONS

DB_PATH = Path(os.getenv("RESQFLOW_DB_PATH", str(Path(__file__).resolve().parent / "resqflow.db")))
_init_lock = threading.Lock()

GROUPS = ["Medical", "NDRF", "Rescue", "Logistics", "Firefighting", "Search", "Transport", "Comms"]
DISASTER_TYPES = ["Fire", "Flood", "Earthquake", "Landslide", "Medical", "Accident", "Other"]


@contextmanager
def get_db(*, commit: bool = False) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(str(DB_PATH), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        yield conn
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with _init_lock:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        with get_db(commit=True) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('admin', 'volunteer', 'user')),
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS volunteers (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    skill_group TEXT NOT NULL,
                    location TEXT NOT NULL,
                    is_available INTEGER NOT NULL DEFAULT 1,
                    assigned_to INTEGER,
                    admin_message TEXT,
                    gps_lat REAL,
                    gps_lon REAL,
                    gps_updated_at TEXT
                );
                CREATE TABLE IF NOT EXISTS disasters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    type TEXT NOT NULL,
                    severity INTEGER NOT NULL CHECK(severity BETWEEN 1 AND 10),
                    is_emergency INTEGER NOT NULL DEFAULT 0,
                    volunteers_needed INTEGER NOT NULL DEFAULT 1,
                    supplies_needed TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    reported_by TEXT NOT NULL,
                    location TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'Pending' CHECK(status IN ('Pending', 'InProgress', 'Resolved')),
                    created_at TEXT NOT NULL,
                    created_epoch REAL NOT NULL,
                    resolved_at TEXT
                );
                CREATE TABLE IF NOT EXISTS disaster_assignments (
                    disaster_id INTEGER NOT NULL REFERENCES disasters(id) ON DELETE CASCADE,
                    volunteer_id TEXT NOT NULL REFERENCES volunteers(id) ON DELETE CASCADE,
                    assigned_at TEXT NOT NULL,
                    PRIMARY KEY (disaster_id, volunteer_id)
                );
                CREATE TABLE IF NOT EXISTS volunteer_updates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    disaster_id INTEGER NOT NULL REFERENCES disasters(id) ON DELETE CASCADE,
                    volunteer_id TEXT NOT NULL,
                    priority TEXT NOT NULL DEFAULT 'Normal',
                    description TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS blocked_roads (
                    loc_a TEXT NOT NULL,
                    loc_b TEXT NOT NULL,
                    blocked_by TEXT NOT NULL,
                    blocked_at TEXT NOT NULL,
                    PRIMARY KEY (loc_a, loc_b)
                );
                """
            )
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            # Seed demo users with hashed passwords only if users table is empty
            if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
                admin_pw = os.getenv("RESQFLOW_ADMIN_PASS", "admin123")
                demo_pw = os.getenv("RESQFLOW_DEMO_PASS", "1234")
                conn.execute(
                    "INSERT INTO users (username, password_hash, role, created_at) VALUES (?, ?, ?, ?)",
                    ("admin", generate_password_hash(admin_pw), "admin", now),
                )
                for i in range(1, 6):
                    conn.execute(
                        "INSERT INTO users (username, password_hash, role, created_at) VALUES (?, ?, ?, ?)",
                        (f"user{i}", generate_password_hash(demo_pw), "user", now),
                    )
                for i in range(101, 121):
                    conn.execute(
                        "INSERT INTO users (username, password_hash, role, created_at) VALUES (?, ?, ?, ?)",
                        (f"v{i}", generate_password_hash(demo_pw), "volunteer", now),
                    )

            # Seed 20 volunteers spread evenly across Dehradun graph nodes & skill groups
            if conn.execute("SELECT COUNT(*) FROM volunteers").fetchone()[0] == 0:
                locs = list(DEHRADUN_LOCATIONS.keys())
                for i in range(101, 121):
                    vid = f"v{i}"
                    grp = GROUPS[i % len(GROUPS)]
                    loc = locs[i % len(locs)]
                    conn.execute(
                        "INSERT INTO volunteers (id, name, skill_group, location, is_available) VALUES (?, ?, ?, ?, 1)",
                        (vid, f"Personnel {i}", grp, loc),
                    )

            # Seed 3 realistic initial incidents once on a brand-new DB so the map & algorithms work immediately
            if conn.execute("SELECT COUNT(*) FROM disasters").fetchone()[0] == 0:
                epoch = datetime.now().timestamp()
                samples = [
                    ("Flood", 9, 1, 3, "Water, First Aid, Ropes, Flashlights", "Waterlogging near Sahastradhara bridge; evacuation assistance needed.", "user1", "Sahastradhara", epoch - 1800),
                    ("Fire", 7, 0, 2, "Fire Gear, Oxygen, First Aid", "Electrical short-circuit fire in commercial building near Clock Tower.", "user2", "Clock Tower", epoch - 900),
                    ("Landslide", 8, 1, 2, "Ropes, Stretchers, First Aid, Food", "Minor slope slip blocking uphill lane toward Jakhan.", "user1", "Jakhan", epoch - 300),
                ]
                for dt, sev, emg, vn, sup, desc, rep, loc, ep in samples:
                    conn.execute(
                        """
                        INSERT INTO disasters (type, severity, is_emergency, volunteers_needed, supplies_needed,
                                               description, reported_by, location, status, created_at, created_epoch)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Pending', ?, ?)
                        """,
                        (dt, sev, emg, vn, sup, desc, rep, loc, datetime.fromtimestamp(ep).strftime("%Y-%m-%d %H:%M:%S"), ep),
                    )


def serialize_disaster(row: sqlite3.Row, conn: sqlite3.Connection) -> dict[str, Any]:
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
    return {
        "id": did,
        "type": row["type"],
        "severity": int(row["severity"]),
        "is_emergency": bool(row["is_emergency"]),
        "volunteers_needed": int(row["volunteers_needed"]),
        "assigned_count": len(assigned),
        "assigned_volunteers": assigned,
        "supplies_needed": row["supplies_needed"],
        "description": row["description"],
        "reported_by": row["reported_by"],
        "location": row["location"],
        "status": row["status"],
        "timestamp": row["created_at"],
        "timestamp_epoch": float(row["created_epoch"]),
        "resolved_at": row["resolved_at"],
        "updates": updates,
    }


def serialize_volunteer(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "group": row["skill_group"],
        "location": row["location"],
        "is_available": bool(row["is_available"]),
        "assigned_to": row["assigned_to"],
        "admin_message": row["admin_message"],
        "gps": {"lat": row["gps_lat"], "lon": row["gps_lon"], "timestamp": row["gps_updated_at"]} if row["gps_lat"] is not None else None,
    }


def get_blocked_edges(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    return [(r["loc_a"], r["loc_b"]) for r in conn.execute("SELECT loc_a, loc_b FROM blocked_roads ORDER BY loc_a, loc_b").fetchall()]
