"""Clean SQLite WAL persistence layer for ResQFlow Production Edition."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

from config import Settings

_init_lock = threading.Lock()


@contextmanager
def get_db(*, commit: bool = False) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(str(Settings.DB_PATH), timeout=15.0)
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


def _add_col_if_missing(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db() -> None:
    with _init_lock:
        Settings.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        Settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        with get_db(commit=True) as conn:
            if Settings.SCHEMA_PATH.is_file():
                conn.executescript(Settings.SCHEMA_PATH.read_text(encoding="utf-8"))
            _add_col_if_missing(conn, "volunteers", "agency_type", "TEXT NOT NULL DEFAULT 'Emergency Unit'")
            _add_col_if_missing(conn, "volunteers", "address", "TEXT NOT NULL DEFAULT ''")
        # Load ONLY verified reference data (locations, real road geometries, hospitals, official rescue agencies, catalogs)
        from seed import seed_reference_data
        seed_reference_data()


def has_admin_account(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0] > 0


def get_app_settings(conn: sqlite3.Connection) -> dict[str, str]:
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM app_settings").fetchall()}


def get_setting_int(settings: dict[str, str], key: str, default: int) -> int:
    try:
        return int(settings.get(key, default))
    except (TypeError, ValueError):
        return default


def get_setting_float(settings: dict[str, str], key: str, default: float) -> float:
    try:
        return float(settings.get(key, default))
    except (TypeError, ValueError):
        return default


def get_setting_bool(settings: dict[str, str], key: str, default: bool = False) -> bool:
    raw = settings.get(key)
    return default if raw is None else raw.strip().lower() in ("1", "true", "yes", "on")


def get_disaster_categories(conn: sqlite3.Connection, *, active_only: bool = True) -> dict[str, dict[str, Any]]:
    sql = "SELECT * FROM disaster_categories" + (" WHERE is_active = 1" if active_only else "") + " ORDER BY name"
    out: dict[str, dict[str, Any]] = {}
    for r in conn.execute(sql).fetchall():
        try:
            prefs = set(json.loads(r["preferred_skills_json"] or "[]"))
        except json.JSONDecodeError:
            prefs = set()
        out[r["name"]] = {
            "name": r["name"],
            "default_budget": int(r["default_budget"]),
            "preferred_skills": prefs,
            "default_sla_min": int(r["default_sla_min"]),
            "is_active": bool(r["is_active"]),
        }
    return out


def get_skill_groups(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    return {
        r["name"]: {"name": r["name"], "value": int(r["value_score"]), "cost": int(r["cost_units"]), "description": r["description"]}
        for r in conn.execute("SELECT * FROM skill_groups ORDER BY name").fetchall()
    }


def get_supply_catalog(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    return {
        r["name"]: {"name": r["name"], "value": int(r["value_score"]), "weight": int(r["weight_units"]), "unit_label": r["unit_label"]}
        for r in conn.execute("SELECT * FROM supply_catalog ORDER BY name").fetchall()
    }


def get_locations(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT name, lat, lon, zone_code, landmark FROM locations ORDER BY name").fetchall()]


def compute_sla_minutes(settings: dict[str, str], severity: int, is_emergency: bool, category_default: int = 60) -> int:
    if is_emergency or severity >= 9:
        return get_setting_int(settings, "sla_critical_min", 15)
    if severity >= 7:
        return get_setting_int(settings, "sla_high_min", 30)
    return min(get_setting_int(settings, "sla_standard_min", 60), category_default)


def make_tracking_code(settings: dict[str, str], disaster_id: int, year: int | None = None) -> str:
    prefix = (settings.get("tracking_prefix") or "DDN").strip().upper()
    return f"{prefix}-{year or datetime.now().year}-{disaster_id:04d}"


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


def serialize_evidence(row: sqlite3.Row) -> dict[str, Any]:
    eid = int(row["id"])
    return {
        "id": eid,
        "disaster_id": int(row["disaster_id"]),
        "uploaded_by": row["uploaded_by"],
        "uploader_role": row["uploader_role"],
        "original_name": row["original_name"],
        "mime_type": row["mime_type"],
        "byte_size": int(row["byte_size"]),
        "sha256_hash": row["sha256_hash"],
        "evidence_kind": row["evidence_kind"],
        "caption": row["caption"],
        "uploaded_at": row["uploaded_at"],
        "url": f"/api/evidence/{eid}",
    }


def serialize_disaster(row: sqlite3.Row, conn: sqlite3.Connection, *, include_internal: bool = True) -> dict[str, Any]:
    did = int(row["id"])
    assigned = [r[0] for r in conn.execute("SELECT volunteer_id FROM disaster_assignments WHERE disaster_id = ? ORDER BY volunteer_id", (did,)).fetchall()]
    updates = [
        {"id": int(u["id"]), "volunteer_id": u["volunteer_id"], "priority": u["priority"], "description": u["description"], "timestamp": u["created_at"]}
        for u in conn.execute("SELECT id, volunteer_id, priority, description, created_at FROM volunteer_updates WHERE disaster_id = ? ORDER BY id DESC", (did,)).fetchall()
    ]
    timeline = [
        {"stage": t["stage"], "actor": t["actor"] if include_internal else t["actor_role"].title(), "actor_role": t["actor_role"], "note": t["note"], "timestamp": t["created_at"]}
        for t in conn.execute("SELECT stage, actor, actor_role, note, created_at FROM incident_timeline WHERE disaster_id = ? ORDER BY id ASC", (did,)).fetchall()
    ]
    evidence = [
        serialize_evidence(e)
        for e in conn.execute("SELECT * FROM incident_evidence WHERE disaster_id = ? ORDER BY id ASC", (did,)).fetchall()
    ]
    created_epoch = float(row["created_epoch"])
    sla_min = int(row["sla_minutes"] or 60)
    elapsed_min = max(0.0, (time.time() - created_epoch) / 60.0)
    is_closed = row["status"] in ("Resolved", "Rejected")

    data: dict[str, Any] = {
        "id": did,
        "tracking_code": row["tracking_code"] or f"DDN-{did:04d}",
        "type": row["type"],
        "severity": int(row["severity"]),
        "is_emergency": bool(row["is_emergency"]),
        "people_affected": int(row["people_affected"] or 1),
        "volunteers_needed": int(row["volunteers_needed"]),
        "assigned_count": len(assigned),
        "supplies_needed": row["supplies_needed"],
        "description": row["description"],
        "reported_by": row["reported_by"],
        "location": row["location"],
        "status": row["status"],
        "sla_minutes": sla_min,
        "sla_remaining_min": round(sla_min - elapsed_min, 1) if not is_closed else 0.0,
        "sla_breached": (not is_closed) and (elapsed_min > sla_min),
        "verified_by": row["verified_by"],
        "rejection_reason": row["rejection_reason"],
        "closure_notes": row["closure_notes"],
        "timestamp": row["created_at"],
        "timestamp_epoch": created_epoch,
        "resolved_at": row["resolved_at"],
        "timeline": timeline,
        "evidence": evidence,
        "has_photo_proof": len(evidence) > 0,
        "updates": updates if include_internal else [
            {"priority": u["priority"], "description": u["description"], "timestamp": u["timestamp"]} for u in updates
        ],
    }
    if include_internal:
        data["assigned_volunteers"] = assigned
    return data


def serialize_volunteer(row: sqlite3.Row, conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    keys = set(row.keys())
    has_login = None
    if conn is not None:
        has_login = conn.execute("SELECT 1 FROM users WHERE username = ?", (row["id"],)).fetchone() is not None
    return {
        "id": row["id"],
        "name": row["name"],
        "group": row["skill_group"],
        "agency_type": row["agency_type"] if "agency_type" in keys else "Emergency Unit",
        "address": row["address"] if "address" in keys else "",
        "location": row["location"],
        "phone": row["phone"] if "phone" in keys else "",
        "is_available": bool(row["is_available"]),
        "assigned_to": row["assigned_to"],
        "mission_stage": row["mission_stage"] or ("Standby" if row["is_available"] else "EnRoute"),
        "admin_message": row["admin_message"],
        "has_login": has_login,
        "gps": {"lat": row["gps_lat"], "lon": row["gps_lon"], "timestamp": row["gps_updated_at"]} if row["gps_lat"] is not None else None,
    }


def serialize_shelter(row: sqlite3.Row) -> dict[str, Any]:
    cap = int(row["capacity"])
    occ = int(row["occupied"])
    keys = set(row.keys())
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "kind": row["kind"],
        "location": row["location"],
        "address": row["address"] if "address" in keys else "",
        "lat": row["lat"] if "lat" in keys else None,
        "lon": row["lon"] if "lon" in keys else None,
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
        {"from": r["loc_a"], "to": r["loc_b"], "reason": r["reason"], "blocked_at": r["blocked_at"]}
        for r in conn.execute("SELECT * FROM blocked_roads ORDER BY loc_a, loc_b").fetchall()
    ]
