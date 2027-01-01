"""ResQFlow 3.0 — Government-Grade Emergency Operations Backend (Strict 3-Role RBAC + SQLite WAL + DAA)."""

from __future__ import annotations

import csv
import io
import os
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, request, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash

from db import (
    ALERT_SEVERITIES,
    DB_PATH,
    DISASTER_TYPES,
    GROUPS,
    SHELTER_KINDS,
    add_timeline,
    compute_sla_minutes,
    get_blocked_edge_details,
    get_blocked_edges,
    get_db,
    init_db,
    log_audit,
    make_tracking_code,
    serialize_alert,
    serialize_disaster,
    serialize_shelter,
    serialize_volunteer,
)
from dijkstra_engine import (
    compare_dijkstra_vs_astar,
    dijkstra,
    find_shortest_path,
    rank_volunteers_by_distance,
    reconstruct_path,
)
from graph_engine import CITY_GRAPH, DEHRADUN_LOCATIONS
from optimisation_engine import DISASTER_SKILL_AFFINITY, get_supplies_allocation, knapsack_optimize
from priority_engine import DisasterPriorityQueue
from unionfind_engine import build_connectivity_map, check_pair_connectivity, kruskal_mst

FRONTEND_DIR = Path(__file__).resolve().parent / "frontend"

# Thread-safe login brute-force protection (8 failures per 60s window per IP+username)
_rate_lock = threading.Lock()
_failed_logins: dict[str, deque[float]] = defaultdict(deque)
RATE_LIMIT_MAX = 8
RATE_LIMIT_WINDOW_S = 60.0

SYSTEM_TABLES = [
    "users", "volunteers", "disasters", "disaster_assignments",
    "volunteer_updates", "incident_timeline", "blocked_roads",
    "shelters", "public_alerts", "audit_logs",
]


def _csv_safe(val: Any) -> str:
    s = "" if val is None else str(val)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def _client_ip() -> str:
    return (request.remote_addr or "local").strip()[:64]


def _check_rate_limit(key: str) -> int:
    now = time.time()
    with _rate_lock:
        q = _failed_logins[key]
        while q and now - q[0] > RATE_LIMIT_WINDOW_S:
            q.popleft()
        if len(q) >= RATE_LIMIT_MAX:
            return max(1, int(RATE_LIMIT_WINDOW_S - (now - q[0])))
    return 0


def _record_login_failure(key: str) -> None:
    with _rate_lock:
        _failed_logins[key].append(time.time())


def _clear_login_failures(key: str) -> None:
    with _rate_lock:
        _failed_logins.pop(key, None)


def _rank_shelters_from(origin: str, shelters: list[dict[str, Any]], blocked: list[tuple[str, str]]) -> list[dict[str, Any]]:
    if origin not in DEHRADUN_LOCATIONS:
        return shelters
    dist_map, prev_map, _ = dijkstra(CITY_GRAPH, origin, blocked_edges=blocked)
    enriched: list[dict[str, Any]] = []
    for sh in shelters:
        item = dict(sh)
        d = dist_map.get(sh["location"], float("inf"))
        if d < float("inf"):
            path = [origin] if origin == sh["location"] else reconstruct_path(prev_map, origin, sh["location"])
            item["distance_km"] = round(d, 2)
            item["eta_minutes"] = round((d / 35.0) * 60.0, 1)
            item["route_path"] = path
            item["route_coords"] = [
                {"name": loc, "lat": DEHRADUN_LOCATIONS[loc]["lat"], "lon": DEHRADUN_LOCATIONS[loc]["lon"]}
                for loc in path if loc in DEHRADUN_LOCATIONS
            ]
        else:
            item["distance_km"] = None
            item["eta_minutes"] = None
            item["route_path"] = []
            item["route_coords"] = []
        enriched.append(item)
    enriched.sort(key=lambda x: (
        0 if x["status"] == "Open" and x["available_beds"] > 0 else 1,
        x["distance_km"] if x["distance_km"] is not None else 9999.0,
        -x["available_beds"],
    ))
    return enriched


def create_app() -> Flask:
    app = Flask(__name__, static_folder=str(FRONTEND_DIR), static_url_path="")
    app.secret_key = os.getenv("FLASK_SECRET_KEY") or secrets.token_hex(32)
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=1 * 1024 * 1024,
    )
    init_db()

    @app.after_request
    def security_headers(resp: Response) -> Response:
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' https://unpkg.com; "
            "style-src 'self' 'unsafe-inline' https://unpkg.com; "
            "img-src 'self' data: https://tile.openstreetmap.org https://unpkg.com; "
            "connect-src 'self';"
        )
        return resp

    def current_user() -> tuple[str | None, str | None]:
        return session.get("username"), session.get("role")

    def login_required(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not session.get("username"):
                return jsonify({"error": "Authentication required."}), 401
            return fn(*args, **kwargs)
        return wrapper

    def role_required(*roles: str):
        def decorator(fn):
            @wraps(fn)
            def wrapper(*args, **kwargs):
                uname, role = current_user()
                if not uname:
                    return jsonify({"error": "Authentication required."}), 401
                if role not in roles:
                    return jsonify({"error": f"Forbidden: requires {' or '.join(roles)} access."}), 403
                return fn(*args, **kwargs)
            return wrapper
        return decorator

    @app.route("/")
    def index():
        return send_from_directory(str(FRONTEND_DIR), "index.html")

    # ---- Health & Auth ----
    @app.route("/api/health")
    def health():
        with get_db() as conn:
            d_cnt = conn.execute("SELECT COUNT(*) FROM disasters").fetchone()[0]
            v_cnt = conn.execute("SELECT COUNT(*) FROM volunteers").fetchone()[0]
            s_cnt = conn.execute("SELECT COUNT(*) FROM shelters").fetchone()[0]
            b_cnt = conn.execute("SELECT COUNT(*) FROM blocked_roads").fetchone()[0]
        return jsonify({
            "ok": True,
            "version": "3.0",
            "db_engine": "SQLite 3 (WAL + FK)",
            "tables": len(SYSTEM_TABLES),
            "nodes": len(CITY_GRAPH.get_all_nodes()),
            "edges": len(CITY_GRAPH.get_unique_edges()),
            "disasters": d_cnt,
            "volunteers": v_cnt,
            "shelters": s_cnt,
            "blocked_roads": b_cnt,
        })

    @app.route("/api/me")
    def me():
        uname, role = current_user()
        if not uname:
            return jsonify({"authenticated": False}), 200
        with get_db() as conn:
            row = conn.execute("SELECT full_name, phone, last_login_at FROM users WHERE username = ?", (uname,)).fetchone()
        return jsonify({
            "authenticated": True,
            "username": uname,
            "role": role,
            "full_name": row["full_name"] if row else uname,
            "last_login_at": row["last_login_at"] if row else None,
        })

    @app.route("/api/login", methods=["POST"])
    def login():
        d = request.get_json(silent=True) or {}
        u = str(d.get("username", "")).strip()
        p = str(d.get("password", ""))
        expected_role = str(d.get("expected_role", "")).strip().lower()
        if not u or not p:
            return jsonify({"success": False, "message": "Username and password are required."}), 400

        rate_key = f"{_client_ip()}::{u.lower()}"
        wait_s = _check_rate_limit(rate_key)
        if wait_s > 0:
            return jsonify({"success": False, "message": f"Too many failed attempts. Try again in {wait_s}s."}), 429

        with get_db(commit=True) as conn:
            row = conn.execute(
                "SELECT username, password_hash, role, full_name FROM users WHERE username = ?",
                (u,),
            ).fetchone()
            if not row or not check_password_hash(row["password_hash"], p):
                _record_login_failure(rate_key)
                log_audit(conn, u or "unknown", "anonymous", "LOGIN_FAILED", u, "Invalid credentials", _client_ip())
                return jsonify({"success": False, "message": "Invalid username or password. Check Caps Lock or click Show to verify."}), 401

            actual_role = row["role"]
            role_labels = {"user": "Citizen", "volunteer": "Responder", "admin": "Admin / EOC"}
            if expected_role in role_labels and actual_role != expected_role:
                return jsonify({
                    "success": False,
                    "message": f"Account '{u}' is registered as {role_labels[actual_role]}. Switch to the {role_labels[actual_role]} tab to sign in.",
                }), 403

            _clear_login_failures(rate_key)
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.execute("UPDATE users SET last_login_at = ? WHERE username = ?", (now, row["username"]))
            log_audit(conn, row["username"], actual_role, "LOGIN_SUCCESS", row["username"], f"Signed in as {actual_role}", _client_ip())

        session.clear()
        session["username"] = row["username"]
        session["role"] = actual_role
        return jsonify({"success": True, "username": row["username"], "role": actual_role, "full_name": row["full_name"] or row["username"]})

    @app.route("/api/register", methods=["POST"])
    def register():
        d = request.get_json(silent=True) or {}
        u = str(d.get("username", "")).strip()
        p = str(d.get("password", ""))
        full_name = str(d.get("full_name", "")).strip()[:80]
        phone = str(d.get("phone", "")).strip()[:20]
        if not re.match(r"^[A-Za-z0-9_.-]{3,32}$", u):
            return jsonify({"success": False, "message": "Username must be 3–32 letters, numbers, dots, underscores, or hyphens."}), 400
        if len(p) < 6:
            return jsonify({"success": False, "message": "Password must be at least 6 characters for citizen account safety."}), 400
        if phone and not re.match(r"^[0-9+\-\s]{7,20}$", phone):
            return jsonify({"success": False, "message": "Enter a valid phone number or leave it blank."}), 400
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with get_db(commit=True) as conn:
            if conn.execute("SELECT 1 FROM users WHERE username = ?", (u,)).fetchone():
                return jsonify({"success": False, "message": "Username is already registered."}), 409
            conn.execute(
                "INSERT INTO users (username, password_hash, role, full_name, phone, created_at, last_login_at) VALUES (?, ?, 'user', ?, ?, ?, ?)",
                (u, generate_password_hash(p), full_name or u, phone, now, now),
            )
            log_audit(conn, u, "user", "REGISTER_CITIZEN", u, "New citizen account created", _client_ip())
        session.clear()
        session["username"] = u
        session["role"] = "user"
        return jsonify({"success": True, "username": u, "role": "user", "full_name": full_name or u}), 201

    @app.route("/api/logout", methods=["POST"])
    def logout():
        uname, role = current_user()
        if uname:
            with get_db(commit=True) as conn:
                log_audit(conn, uname, role or "user", "LOGOUT", uname, "Session terminated", _client_ip())
        session.clear()
        return jsonify({"success": True})

    # ---- Shared Citizen/Responder Safe Portal Metadata (Zero DAA/Admin Leak) ----
    @app.route("/api/portal-meta")
    @login_required
    def portal_meta():
        with get_db() as conn:
            alerts = [serialize_alert(r) for r in conn.execute("SELECT * FROM public_alerts WHERE is_active = 1 ORDER BY CASE severity WHEN 'Critical' THEN 0 WHEN 'Warning' THEN 1 ELSE 2 END, id DESC").fetchall()]
            blocked = get_blocked_edge_details(conn)
        return jsonify({
            "locations": list(DEHRADUN_LOCATIONS.keys()),
            "disaster_types": DISASTER_TYPES,
            "helpline": {"emergency": "112", "deoc": "1077", "ambulance": "108", "fire": "101"},
            "alerts": alerts,
            "blocked_roads": blocked,
        })

    # ---- Shelters & Hospitals (All Roles — Nearest Open via Dijkstra) ----
    @app.route("/api/shelters")
    @login_required
    def list_shelters():
        origin = request.args.get("origin", "").strip()
        with get_db() as conn:
            rows = conn.execute("SELECT * FROM shelters ORDER BY kind, name").fetchall()
            shelters = [serialize_shelter(r) for r in rows]
            blocked = get_blocked_edges(conn)
        if origin:
            shelters = _rank_shelters_from(origin, shelters, blocked)
        return jsonify(shelters)

    @app.route("/api/alerts")
    @login_required
    def list_alerts():
        _, role = current_user()
        include_all = role == "admin" and request.args.get("all") == "1"
        with get_db() as conn:
            if include_all:
                rows = conn.execute("SELECT * FROM public_alerts ORDER BY is_active DESC, id DESC").fetchall()
            else:
                rows = conn.execute("SELECT * FROM public_alerts WHERE is_active = 1 ORDER BY CASE severity WHEN 'Critical' THEN 0 WHEN 'Warning' THEN 1 ELSE 2 END, id DESC").fetchall()
        return jsonify([serialize_alert(r) for r in rows])

    # ---- Incidents (Strictly Role-Scoped!) ----
    def _ordered_disasters(conn, *, role: str, uname: str) -> list[dict[str, Any]]:
        if role == "user":
            rows = conn.execute("SELECT * FROM disasters WHERE reported_by = ?", (uname,)).fetchall()
            include_internal = False
        elif role == "volunteer":
            v = conn.execute("SELECT assigned_to FROM volunteers WHERE id = ?", (uname,)).fetchone()
            if not v or not v["assigned_to"]:
                return []
            rows = conn.execute("SELECT * FROM disasters WHERE id = ?", (v["assigned_to"],)).fetchall()
            include_internal = True
        else:
            rows = conn.execute("SELECT * FROM disasters").fetchall()
            include_internal = True

        pq = DisasterPriorityQueue()
        resolved: list[dict[str, Any]] = []
        for r in rows:
            item = serialize_disaster(r, conn, include_internal=include_internal)
            if item["status"] == "Resolved":
                resolved.append(item)
            else:
                pq.push(item)
        resolved.sort(key=lambda x: x.get("resolved_at") or "", reverse=True)
        return pq.get_ordered_list() + resolved

    @app.route("/api/disasters")
    @login_required
    def list_disasters():
        uname, role = current_user()
        with get_db() as conn:
            return jsonify(_ordered_disasters(conn, role=role or "user", uname=uname or ""))

    @app.route("/api/report", methods=["POST"])
    @role_required("user", "admin")
    def report_disaster():
        d = request.get_json(silent=True) or {}
        loc = str(d.get("location", "")).strip()
        dtype = str(d.get("type", "")).strip()
        if loc not in DEHRADUN_LOCATIONS:
            return jsonify({"success": False, "error": "Select a valid Dehradun sector."}), 400
        if dtype not in DISASTER_TYPES:
            return jsonify({"success": False, "error": "Select a valid emergency type."}), 400
        try:
            sev = max(1, min(10, int(d.get("severity", 5))))
            vn = max(1, min(20, int(d.get("volunteers_needed", 1))))
            people = max(0, min(50000, int(d.get("people_affected", 1))))
        except (TypeError, ValueError):
            return jsonify({"success": False, "error": "Severity, people affected, and responders must be numbers."}), 400
        desc = str(d.get("description", "")).strip()[:1000]
        if len(desc) < 5:
            return jsonify({"success": False, "error": "Please briefly describe the situation (at least 5 characters)."}), 400
        emg = 1 if bool(d.get("is_emergency")) else 0
        sla = compute_sla_minutes(sev, bool(emg))
        now_dt = datetime.now()
        now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        uname, role = current_user()

        with get_db(commit=True) as conn:
            cur = conn.execute(
                """
                INSERT INTO disasters (
                    type, severity, is_emergency, people_affected, volunteers_needed,
                    supplies_needed, description, reported_by, location, status,
                    sla_minutes, created_at, created_epoch
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending', ?, ?, ?)
                """,
                (
                    dtype, sev, emg, people, vn,
                    str(d.get("supplies_needed", "")).strip()[:300],
                    desc, uname, loc, sla, now_str, now_dt.timestamp(),
                ),
            )
            did = int(cur.lastrowid)
            tcode = make_tracking_code(did, now_dt.year)
            conn.execute("UPDATE disasters SET tracking_code = ? WHERE id = ?", (tcode, did))
            add_timeline(conn, did, "Pending", uname or "unknown", role or "user", f"Incident logged ({tcode}) with {sla}-min SLA target.")
            log_audit(conn, uname or "unknown", role or "user", "REPORT_INCIDENT", tcode, f"{dtype} @ {loc} (Sev {sev}, Emergency={bool(emg)})", _client_ip())

        return jsonify({
            "success": True,
            "disaster_id": did,
            "tracking_code": tcode,
            "sla_minutes": sla,
            "message": f"Emergency report submitted. Tracking Code: {tcode} (target response SLA: {sla} min).",
        }), 201

    @app.route("/api/delete-disaster", methods=["POST"])
    @role_required("user", "admin")
    def delete_disaster():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Valid disaster_id required."}), 400
        uname, role = current_user()
        with get_db(commit=True) as conn:
            row = conn.execute("SELECT tracking_code, reported_by, status FROM disasters WHERE id = ?", (did,)).fetchone()
            if not row:
                return jsonify({"success": False, "error": "Incident not found."}), 404
            if role != "admin" and row["reported_by"] != uname:
                return jsonify({"success": False, "error": "You can only cancel your own report."}), 403
            if role != "admin" and row["status"] != "Pending":
                return jsonify({"success": False, "error": "Reports cannot be cancelled after verification or dispatch."}), 409
            tcode = row["tracking_code"] or make_tracking_code(did)
            conn.execute("UPDATE volunteers SET is_available = 1, assigned_to = NULL, mission_stage = 'Standby', admin_message = NULL WHERE assigned_to = ?", (did,))
            conn.execute("DELETE FROM disasters WHERE id = ?", (did,))
            log_audit(conn, uname or "unknown", role or "user", "DELETE_INCIDENT", tcode, f"Removed incident #{did}", _client_ip())
        return jsonify({"success": True, "message": f"Incident {tcode} removed."})

    # ---- Responder Tactical Console ----
    @app.route("/api/volunteer-mission")
    @role_required("volunteer", "admin")
    def vol_mission():
        uname, role = current_user()
        requested = request.args.get("volunteer_id", "").strip()
        vid = requested if (role == "admin" and requested) else uname
        with get_db() as conn:
            vrow = conn.execute("SELECT * FROM volunteers WHERE id = ?", (vid,)).fetchone()
            if not vrow:
                return jsonify({"error": "Responder record not found."}), 404
            blocked = get_blocked_edges(conn)
            blocked_details = get_blocked_edge_details(conn)
            out = serialize_volunteer(vrow)
            out["available_locations"] = list(DEHRADUN_LOCATIONS.keys())
            out["blocked_roads"] = blocked_details
            if vrow["assigned_to"]:
                drow = conn.execute("SELECT * FROM disasters WHERE id = ?", (vrow["assigned_to"],)).fetchone()
                if drow:
                    dd = serialize_disaster(drow, conn, include_internal=True)
                    out["disaster_details"] = dd
                    out["team_members"] = [x for x in dd.get("assigned_volunteers", []) if x != vid]
                    out["recommended_route"] = find_shortest_path(vrow["location"], dd["location"], blocked_edges=blocked, algorithm="dijkstra")
                    shelters = [serialize_shelter(r) for r in conn.execute("SELECT * FROM shelters WHERE status = 'Open'").fetchall()]
                    out["nearest_shelters"] = _rank_shelters_from(dd["location"], shelters, blocked)[:3]
                else:
                    out["disaster_details"] = None
                    out["team_members"] = []
                    out["recommended_route"] = None
                    out["nearest_shelters"] = []
            else:
                out["disaster_details"] = None
                out["team_members"] = []
                out["recommended_route"] = None
                out["nearest_shelters"] = []
        return jsonify(out)

    @app.route("/api/volunteer-stage", methods=["POST"])
    @role_required("volunteer", "admin")
    def vol_stage():
        d = request.get_json(silent=True) or {}
        stage = str(d.get("stage", "")).strip()
        if stage not in ("EnRoute", "OnScene", "Stabilized"):
            return jsonify({"success": False, "error": "Stage must be EnRoute, OnScene, or Stabilized."}), 400
        uname, role = current_user()
        vid = str(d.get("volunteer_id", "")).strip() if role == "admin" else uname
        with get_db(commit=True) as conn:
            vrow = conn.execute("SELECT assigned_to FROM volunteers WHERE id = ?", (vid,)).fetchone()
            if not vrow or not vrow["assigned_to"]:
                return jsonify({"success": False, "error": "No active mission assigned."}), 409
            did = int(vrow["assigned_to"])
            conn.execute("UPDATE volunteers SET mission_stage = ? WHERE id = ?", (stage, vid))
            drow = conn.execute("SELECT tracking_code, status FROM disasters WHERE id = ?", (did,)).fetchone()
            tcode = drow["tracking_code"] if drow else make_tracking_code(did)
            if stage == "OnScene" and drow and drow["status"] in ("Pending", "Verified", "InProgress"):
                conn.execute("UPDATE disasters SET status = 'OnScene' WHERE id = ?", (did,))
                add_timeline(conn, did, "OnScene", vid or "", role or "volunteer", f"{vid} arrived on scene.")
            else:
                add_timeline(conn, did, stage, vid or "", role or "volunteer", f"{vid} updated field status to {stage}.")
            log_audit(conn, uname or "", role or "volunteer", "MISSION_STAGE", tcode, f"{vid} -> {stage}", _client_ip())
        return jsonify({"success": True, "stage": stage, "message": f"Mission status updated to {stage}."})

    @app.route("/api/volunteer-location", methods=["POST"])
    @role_required("volunteer", "admin")
    def vol_location():
        d = request.get_json(silent=True) or {}
        loc = str(d.get("location", "")).strip()
        if loc not in DEHRADUN_LOCATIONS:
            return jsonify({"success": False, "error": "Select a valid Dehradun sector."}), 400
        uname, role = current_user()
        vid = str(d.get("volunteer_id", "")).strip() if role == "admin" else uname
        coords = DEHRADUN_LOCATIONS[loc]
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with get_db(commit=True) as conn:
            cur = conn.execute(
                "UPDATE volunteers SET location = ?, gps_lat = ?, gps_lon = ?, gps_updated_at = ? WHERE id = ?",
                (loc, coords["lat"], coords["lon"], now, vid),
            )
            if cur.rowcount == 0:
                return jsonify({"success": False, "error": "Responder not found."}), 404
            log_audit(conn, uname or "", role or "volunteer", "RESPONDER_CHECKIN", vid or "", f"Updated sector to {loc}", _client_ip())
        return jsonify({"success": True, "location": loc, "message": f"Check-in updated to {loc}. Safe route recalculated."})

    @app.route("/api/volunteer-update", methods=["POST"])
    @role_required("volunteer", "admin")
    def vol_update():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Valid disaster_id required."}), 400
        desc = str(d.get("description", "")).strip()[:500]
        prio = str(d.get("priority", "Normal"))
        if prio not in ("Normal", "Crisis", "Casualty"):
            prio = "Normal"
        if not desc:
            return jsonify({"success": False, "error": "Field SitRep description is required."}), 400
        uname, role = current_user()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with get_db(commit=True) as conn:
            drow = conn.execute("SELECT tracking_code FROM disasters WHERE id = ?", (did,)).fetchone()
            if not drow:
                return jsonify({"success": False, "error": "Incident not found."}), 404
            if role == "volunteer":
                assigned = conn.execute("SELECT 1 FROM disaster_assignments WHERE disaster_id = ? AND volunteer_id = ?", (did, uname)).fetchone()
                if not assigned:
                    return jsonify({"success": False, "error": "You can only post SitReps for your assigned incident."}), 403
            conn.execute(
                "INSERT INTO volunteer_updates (disaster_id, volunteer_id, priority, description, created_at) VALUES (?, ?, ?, ?, ?)",
                (did, uname, prio, desc, now),
            )
            log_audit(conn, uname or "", role or "volunteer", "FIELD_SITREP", drow["tracking_code"] or str(did), f"[{prio}] {desc[:120]}", _client_ip())
        return jsonify({"success": True, "message": "Field SitRep recorded."})

    # ---- EOC Commander / Admin Console (STRICTLY ADMIN-ONLY) ----
    @app.route("/api/map-data")
    @role_required("admin")
    def map_data():
        with get_db() as conn:
            blocked = get_blocked_edges(conn)
            dis_rows = conn.execute("SELECT * FROM disasters WHERE status != 'Resolved'").fetchall()
            vol_rows = conn.execute("SELECT * FROM volunteers ORDER BY id").fetchall()
            sh_rows = conn.execute("SELECT * FROM shelters ORDER BY kind, name").fetchall()
            disasters = []
            for r in dis_rows:
                item = serialize_disaster(r, conn, include_internal=True)
                c = DEHRADUN_LOCATIONS.get(item["location"])
                if c:
                    item["lat"], item["lon"] = c["lat"], c["lon"]
                    disasters.append(item)
            volunteers = []
            for r in vol_rows:
                item = serialize_volunteer(r)
                c = DEHRADUN_LOCATIONS.get(item["location"])
                if c:
                    item["lat"], item["lon"] = c["lat"], c["lon"]
                    volunteers.append(item)
            shelters = []
            for r in sh_rows:
                item = serialize_shelter(r)
                c = DEHRADUN_LOCATIONS.get(item["location"])
                if c:
                    item["lat"], item["lon"] = c["lat"], c["lon"]
                    shelters.append(item)
        return jsonify({
            "locations": list(DEHRADUN_LOCATIONS.keys()),
            "disaster_types": DISASTER_TYPES,
            "skill_groups": GROUPS,
            "graph": CITY_GRAPH.to_dict(blocked),
            "blocked_roads": [{"from": a, "to": b} for a, b in blocked],
            "disasters": disasters,
            "volunteers": volunteers,
            "shelters": shelters,
            "center": DEHRADUN_LOCATIONS["Clock Tower"],
        })

    @app.route("/api/admin/overview")
    @role_required("admin")
    def admin_overview():
        with get_db() as conn:
            dis_all = [serialize_disaster(r, conn, include_internal=True) for r in conn.execute("SELECT * FROM disasters").fetchall()]
            vols = conn.execute("SELECT is_available FROM volunteers").fetchall()
            sh_rows = [serialize_shelter(r) for r in conn.execute("SELECT * FROM shelters").fetchall()]
            active_alerts = conn.execute("SELECT COUNT(*) FROM public_alerts WHERE is_active = 1").fetchone()[0]
            blocked_n = conn.execute("SELECT COUNT(*) FROM blocked_roads").fetchone()[0]
            blocked = get_blocked_edges(conn)
            recent_audit = [
                dict(r) for r in conn.execute("SELECT actor, actor_role, action, target, details, created_at FROM audit_logs ORDER BY id DESC LIMIT 10").fetchall()
            ]

        active = [x for x in dis_all if x["status"] != "Resolved"]
        by_type: dict[str, int] = defaultdict(int)
        by_status: dict[str, int] = defaultdict(int)
        for x in dis_all:
            by_type[x["type"]] += 1
            by_status[x["status"]] += 1
        total_cap = sum(s["capacity"] for s in sh_rows)
        total_occ = sum(s["occupied"] for s in sh_rows)

        return jsonify({
            "kpis": {
                "active_incidents": len(active),
                "critical_emergencies": sum(1 for x in active if x["is_emergency"]),
                "sla_breached": sum(1 for x in active if x["sla_breached"]),
                "responders_available": sum(1 for v in vols if v["is_available"]),
                "responders_total": len(vols),
                "shelter_available_beds": max(0, total_cap - total_occ),
                "shelter_total_beds": total_cap,
                "active_alerts": int(active_alerts),
                "blocked_roads": int(blocked_n),
                "critical_bridges": len(CITY_GRAPH.find_critical_roads(blocked)),
            },
            "by_type": dict(sorted(by_type.items())),
            "by_status": dict(sorted(by_status.items())),
            "shelters_summary": [{"name": s["name"], "kind": s["kind"], "occupied": s["occupied"], "capacity": s["capacity"], "occupancy_pct": s["occupancy_pct"], "status": s["status"]} for s in sh_rows],
            "recent_audit": recent_audit,
        })

    @app.route("/api/volunteers")
    @role_required("admin")
    def list_volunteers():
        with get_db() as conn:
            return jsonify([serialize_volunteer(r) for r in conn.execute("SELECT * FROM volunteers ORDER BY id").fetchall()])

    @app.route("/api/verify", methods=["POST"])
    @role_required("admin")
    def verify_incident():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Valid disaster_id required."}), 400
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            row = conn.execute("SELECT tracking_code, status FROM disasters WHERE id = ?", (did,)).fetchone()
            if not row:
                return jsonify({"success": False, "error": "Incident not found."}), 404
            if row["status"] != "Pending":
                return jsonify({"success": False, "error": f"Incident is already {row['status']}."}), 409
            tcode = row["tracking_code"] or make_tracking_code(did)
            conn.execute("UPDATE disasters SET status = 'Verified', verified_by = ? WHERE id = ?", (uname, did))
            add_timeline(conn, did, "Verified", uname or "admin", "admin", "Verified by EOC Duty Officer for dispatch.")
            log_audit(conn, uname or "admin", "admin", "VERIFY_INCIDENT", tcode, "Status Pending -> Verified", _client_ip())
        return jsonify({"success": True, "message": f"Incident {tcode} verified for dispatch."})

    @app.route("/api/assign", methods=["POST"])
    @role_required("admin")
    def assign():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
            vid = str(d["volunteer_id"]).strip()
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "disaster_id and volunteer_id required."}), 400
        msg = str(d.get("deployment_message", "Proceed via recommended safe route.")).strip()[:300]
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            dis = conn.execute("SELECT tracking_code, status, volunteers_needed FROM disasters WHERE id = ?", (did,)).fetchone()
            vol = conn.execute("SELECT is_available FROM volunteers WHERE id = ?", (vid,)).fetchone()
            if not dis or not vol:
                return jsonify({"success": False, "error": "Incident or responder not found."}), 404
            if dis["status"] == "Resolved":
                return jsonify({"success": False, "error": "Incident is already resolved."}), 409
            if not vol["is_available"]:
                return jsonify({"success": False, "error": f"{vid} is already deployed."}), 409
            assigned_n = conn.execute("SELECT COUNT(*) FROM disaster_assignments WHERE disaster_id = ?", (did,)).fetchone()[0]
            if assigned_n >= dis["volunteers_needed"]:
                return jsonify({"success": False, "error": "All responder slots are already filled."}), 409
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            tcode = dis["tracking_code"] or make_tracking_code(did)
            conn.execute("INSERT INTO disaster_assignments (disaster_id, volunteer_id, assigned_at) VALUES (?, ?, ?)", (did, vid, now))
            conn.execute("UPDATE volunteers SET is_available = 0, assigned_to = ?, mission_stage = 'EnRoute', admin_message = ? WHERE id = ?", (did, msg, vid))
            conn.execute("UPDATE disasters SET status = CASE WHEN status = 'OnScene' THEN 'OnScene' ELSE 'InProgress' END, verified_by = COALESCE(verified_by, ?) WHERE id = ?", (uname, did))
            add_timeline(conn, did, "InProgress", uname or "admin", "admin", f"Dispatched responder {vid}.")
            log_audit(conn, uname or "admin", "admin", "ASSIGN_RESPONDER", tcode, f"Manual assign {vid}", _client_ip())
        return jsonify({"success": True, "message": f"Dispatched {vid} to {tcode}."})

    @app.route("/api/auto-assign", methods=["POST"])
    @role_required("admin")
    def smart_auto_assign():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Valid disaster_id required."}), 400
        msg = str(d.get("deployment_message", "Smart auto-dispatch (nearest reachable + skill match).")).strip()[:300]
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            dis = conn.execute("SELECT tracking_code, type, location, status, volunteers_needed FROM disasters WHERE id = ?", (did,)).fetchone()
            if not dis or dis["status"] == "Resolved":
                return jsonify({"success": False, "error": "Active incident not found."}), 404
            assigned_n = conn.execute("SELECT COUNT(*) FROM disaster_assignments WHERE disaster_id = ?", (did,)).fetchone()[0]
            slots = int(dis["volunteers_needed"]) - int(assigned_n)
            if slots <= 0:
                return jsonify({"success": False, "error": "All responder slots are already filled."}), 409
            blocked = get_blocked_edges(conn)
            avail_rows = conn.execute("SELECT id, skill_group, location FROM volunteers WHERE is_available = 1").fetchall()
            vol_locs = {r["id"]: r["location"] for r in avail_rows}
            vol_groups = {r["id"]: r["skill_group"] for r in avail_rows}
            ranked = rank_volunteers_by_distance(dis["location"], vol_locs, blocked_edges=blocked)
            if not ranked:
                return jsonify({"success": False, "error": "No reachable available responders (check blocked roads)."}), 409
            preferred = DISASTER_SKILL_AFFINITY.get(dis["type"], set())
            ranked.sort(key=lambda r: (float(r["distance_km"]) - (3.0 if vol_groups.get(str(r["volunteer_id"])) in preferred else 0.0), float(r["distance_km"])))
            chosen = ranked[:slots]
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            tcode = dis["tracking_code"] or make_tracking_code(did)
            chosen_ids = []
            for c in chosen:
                vid = str(c["volunteer_id"])
                chosen_ids.append(vid)
                conn.execute("INSERT INTO disaster_assignments (disaster_id, volunteer_id, assigned_at) VALUES (?, ?, ?)", (did, vid, now))
                conn.execute("UPDATE volunteers SET is_available = 0, assigned_to = ?, mission_stage = 'EnRoute', admin_message = ? WHERE id = ?", (did, msg, vid))
            conn.execute("UPDATE disasters SET status = CASE WHEN status = 'OnScene' THEN 'OnScene' ELSE 'InProgress' END, verified_by = COALESCE(verified_by, ?) WHERE id = ?", (uname, did))
            add_timeline(conn, did, "InProgress", uname or "admin", "admin", f"Smart-dispatched {', '.join(chosen_ids)} via Dijkstra + skill affinity.")
            log_audit(conn, uname or "admin", "admin", "SMART_AUTO_ASSIGN", tcode, f"Assigned {', '.join(chosen_ids)}", _client_ip())
        return jsonify({
            "success": True,
            "assigned": [{"volunteer_id": c["volunteer_id"], "distance_km": c["distance_km"], "skill_match": vol_groups.get(str(c["volunteer_id"])) in preferred} for c in chosen],
            "message": f"Smart-assigned {', '.join(chosen_ids)} to {tcode}.",
        })

    @app.route("/api/unassign", methods=["POST"])
    @role_required("admin")
    def unassign():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
            vid = str(d["volunteer_id"]).strip()
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "disaster_id and volunteer_id required."}), 400
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            cur = conn.execute("DELETE FROM disaster_assignments WHERE disaster_id = ? AND volunteer_id = ?", (did, vid))
            if cur.rowcount == 0:
                return jsonify({"success": False, "error": "Assignment not found."}), 404
            conn.execute("UPDATE volunteers SET is_available = 1, assigned_to = NULL, mission_stage = 'Standby', admin_message = NULL WHERE id = ?", (vid,))
            row = conn.execute("SELECT tracking_code FROM disasters WHERE id = ?", (did,)).fetchone()
            tcode = row["tracking_code"] if row else make_tracking_code(did)
            rem = conn.execute("SELECT COUNT(*) FROM disaster_assignments WHERE disaster_id = ?", (did,)).fetchone()[0]
            if rem == 0:
                conn.execute("UPDATE disasters SET status = 'Verified' WHERE id = ? AND status != 'Resolved'", (did,))
            add_timeline(conn, did, "Verified" if rem == 0 else "InProgress", uname or "admin", "admin", f"Recalled responder {vid} to standby.")
            log_audit(conn, uname or "admin", "admin", "RECALL_RESPONDER", tcode, f"Released {vid}", _client_ip())
        return jsonify({"success": True, "message": f"Recalled {vid} to standby."})

    @app.route("/api/resolve", methods=["POST"])
    @role_required("admin")
    def resolve():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Valid disaster_id required."}), 400
        notes = str(d.get("closure_notes", "Resolved and verified by EOC.")).strip()[:400]
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            row = conn.execute("SELECT tracking_code, status FROM disasters WHERE id = ?", (did,)).fetchone()
            if not row or row["status"] == "Resolved":
                return jsonify({"success": False, "error": "Incident not found or already resolved."}), 404
            tcode = row["tracking_code"] or make_tracking_code(did)
            conn.execute("UPDATE disasters SET status = 'Resolved', closure_notes = ?, resolved_at = ? WHERE id = ?", (notes, now, did))
            conn.execute("UPDATE volunteers SET is_available = 1, assigned_to = NULL, mission_stage = 'Standby', admin_message = NULL WHERE assigned_to = ?", (did,))
            conn.execute("DELETE FROM disaster_assignments WHERE disaster_id = ?", (did,))
            add_timeline(conn, did, "Resolved", uname or "admin", "admin", notes)
            log_audit(conn, uname or "admin", "admin", "RESOLVE_INCIDENT", tcode, notes, _client_ip())
        return jsonify({"success": True, "message": f"Incident {tcode} closed and responders released."})

    # ---- Alerts & Shelter Management (Admin) ----
    @app.route("/api/alerts", methods=["POST"])
    @role_required("admin")
    def create_alert():
        d = request.get_json(silent=True) or {}
        title = str(d.get("title", "")).strip()[:120]
        message = str(d.get("message", "")).strip()[:500]
        severity = str(d.get("severity", "Warning")).strip()
        target = str(d.get("target_location", "All Sectors")).strip()
        if len(title) < 4 or len(message) < 8:
            return jsonify({"success": False, "error": "Title and advisory message are required."}), 400
        if severity not in ALERT_SEVERITIES:
            return jsonify({"success": False, "error": "Invalid severity level."}), 400
        if target != "All Sectors" and target not in DEHRADUN_LOCATIONS:
            return jsonify({"success": False, "error": "Select All Sectors or a valid sector."}), 400
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            cur = conn.execute(
                "INSERT INTO public_alerts (title, message, severity, target_location, issued_by, is_active, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
                (title, message, severity, target, uname, now),
            )
            aid = int(cur.lastrowid)
            log_audit(conn, uname or "admin", "admin", "ISSUE_ALERT", f"ALERT-{aid}", f"[{severity}] {title} ({target})", _client_ip())
        return jsonify({"success": True, "alert_id": aid, "message": f"Public advisory broadcast to {target}."}), 201

    @app.route("/api/alerts/<int:alert_id>/toggle", methods=["POST"])
    @role_required("admin")
    def toggle_alert(alert_id: int):
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            row = conn.execute("SELECT title, is_active FROM public_alerts WHERE id = ?", (alert_id,)).fetchone()
            if not row:
                return jsonify({"success": False, "error": "Alert not found."}), 404
            new_state = 0 if row["is_active"] else 1
            conn.execute("UPDATE public_alerts SET is_active = ? WHERE id = ?", (new_state, alert_id))
            log_audit(conn, uname or "admin", "admin", "TOGGLE_ALERT", f"ALERT-{alert_id}", f"{row['title']} -> active={bool(new_state)}", _client_ip())
        return jsonify({"success": True, "is_active": bool(new_state), "message": f"Advisory {'activated' if new_state else 'archived'}."})

    @app.route("/api/shelters/<int:shelter_id>/update", methods=["POST"])
    @role_required("admin")
    def update_shelter(shelter_id: int):
        d = request.get_json(silent=True) or {}
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            row = conn.execute("SELECT * FROM shelters WHERE id = ?", (shelter_id,)).fetchone()
            if not row:
                return jsonify({"success": False, "error": "Facility not found."}), 404
            cap = int(row["capacity"])
            try:
                occ = max(0, min(cap, int(d.get("occupied", row["occupied"]))))
            except (TypeError, ValueError):
                return jsonify({"success": False, "error": "Occupied beds must be a whole number."}), 400
            status = str(d.get("status", row["status"])).strip()
            if status not in ("Open", "Full", "Closed"):
                return jsonify({"success": False, "error": "Status must be Open, Full, or Closed."}), 400
            if occ >= cap and status == "Open":
                status = "Full"
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.execute("UPDATE shelters SET occupied = ?, status = ?, updated_at = ? WHERE id = ?", (occ, status, now, shelter_id))
            log_audit(conn, uname or "admin", "admin", "UPDATE_SHELTER", row["name"], f"Occupied {occ}/{cap}, status={status}", _client_ip())
        return jsonify({"success": True, "message": f"Updated {row['name']} ({occ}/{cap}, {status})."})

    @app.route("/api/block-road", methods=["POST"])
    @role_required("admin")
    def block_road():
        d = request.get_json(silent=True) or {}
        a, b = str(d.get("from", "")).strip(), str(d.get("to", "")).strip()
        reason = str(d.get("reason", "Hazard / Emergency closure")).strip()[:200]
        if not CITY_GRAPH.has_edge(a, b):
            return jsonify({"success": False, "error": f"No direct road connects '{a}' and '{b}'."}), 400
        u, v = (a, b) if a < b else (b, a)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            if conn.execute("SELECT 1 FROM blocked_roads WHERE loc_a = ? AND loc_b = ?", (u, v)).fetchone():
                return jsonify({"success": False, "error": "Road is already blocked."}), 409
            conn.execute("INSERT INTO blocked_roads (loc_a, loc_b, blocked_by, reason, blocked_at) VALUES (?, ?, ?, ?, ?)", (u, v, uname, reason, now))
            log_audit(conn, uname or "admin", "admin", "BLOCK_ROAD", f"{u} <-> {v}", reason, _client_ip())
        return jsonify({"success": True, "message": f"Closed road {u} ↔ {v} and issued rerouting alert."})

    @app.route("/api/unblock-road", methods=["POST"])
    @role_required("admin")
    def unblock_road():
        d = request.get_json(silent=True) or {}
        a, b = str(d.get("from", "")).strip(), str(d.get("to", "")).strip()
        u, v = (a, b) if a < b else (b, a)
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            cur = conn.execute("DELETE FROM blocked_roads WHERE loc_a = ? AND loc_b = ?", (u, v))
            if cur.rowcount == 0:
                return jsonify({"success": False, "error": "Road was not blocked."}), 404
            log_audit(conn, uname or "admin", "admin", "UNBLOCK_ROAD", f"{u} <-> {v}", "Road reopened", _client_ip())
        return jsonify({"success": True, "message": f"Reopened road {u} ↔ {v}."})

    # ---- Audit Log, CSV SitRep Export & Live System Design Metadata (Admin) ----
    @app.route("/api/admin/audit-logs")
    @role_required("admin")
    def audit_logs():
        with get_db() as conn:
            rows = conn.execute("SELECT id, actor, actor_role, action, target, details, ip_address, created_at FROM audit_logs ORDER BY id DESC LIMIT 100").fetchall()
        return jsonify([dict(r) for r in rows])

    @app.route("/api/admin/export-csv")
    @role_required("admin")
    def export_csv():
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            rows = [serialize_disaster(r, conn, include_internal=True) for r in conn.execute("SELECT * FROM disasters ORDER BY id DESC").fetchall()]
            log_audit(conn, uname or "admin", "admin", "EXPORT_SITREP_CSV", f"{len(rows)} rows", "Downloaded official CSV report", _client_ip())
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["Tracking Code", "Type", "Sector", "Severity", "Emergency", "People Affected", "Status", "SLA (min)", "SLA Breached", "Assigned Responders", "Reported By", "Created At", "Resolved At", "Closure Notes"])
        for x in rows:
            writer.writerow([
                _csv_safe(x["tracking_code"]), _csv_safe(x["type"]), _csv_safe(x["location"]),
                x["severity"], "YES" if x["is_emergency"] else "NO", x["people_affected"],
                _csv_safe(x["status"]), x["sla_minutes"], "YES" if x["sla_breached"] else "NO",
                _csv_safe(", ".join(x.get("assigned_volunteers", []))), _csv_safe(x["reported_by"]),
                _csv_safe(x["timestamp"]), _csv_safe(x.get("resolved_at") or ""), _csv_safe(x.get("closure_notes") or ""),
            ])
        csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
        fname = f"ResQFlow_SitRep_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
        return Response(csv_bytes, mimetype="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{fname}"'})

    @app.route("/api/admin/system-design")
    @role_required("admin")
    def system_design():
        table_stats = []
        with get_db() as conn:
            for tbl in SYSTEM_TABLES:
                cnt = conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
                fks = [
                    f"{fk['from']} -> {fk['table']}({fk['to']})"
                    for fk in conn.execute(f"PRAGMA foreign_key_list({tbl})").fetchall()
                ]
                pks = [c["name"] for c in conn.execute(f"PRAGMA table_info({tbl})").fetchall() if c["pk"] > 0]
                table_stats.append({"table": tbl, "rows": int(cnt), "primary_key": pks, "foreign_keys": fks})
        return jsonify({
            "db_path": DB_PATH.name,
            "db_engine": "SQLite 3 (WAL mode, Foreign Keys enforced, parameterized SQL)",
            "tables": table_stats,
            "security_controls": [
                "Werkzeug salted PBKDF2 password hashing",
                "HttpOnly + SameSite=Lax server sessions",
                "Per-endpoint strict RBAC decorators (@role_required)",
                "Login brute-force throttling (8 failures / 60s -> HTTP 429)",
                "CSP, X-Frame-Options: DENY, X-Content-Type-Options: nosniff",
                "XSS-escaped DOM rendering + CSV formula-injection neutralization",
                "Zero file/photo upload attack surface",
                "Immutable audit_logs ledger for every state mutation & auth event",
            ],
            "sla_matrix": [
                {"tier": "Critical / Emergency (Sev 9–10 or flag)", "target_min": 15, "escalation": "Immediate EOC Commander alert + Smart Auto-Dispatch"},
                {"tier": "High Priority (Sev 7–8)", "target_min": 30, "escalation": "Priority Heap elevation + Team Lead dispatch"},
                {"tier": "Standard (Sev 1–6)", "target_min": 60, "escalation": "Scheduled sector unit response"},
            ],
            "algorithms": [
                {"name": "Max-Heap Priority Queue", "complexity": "O(log n) push/pop", "purpose": "Incident triage ordering (Emergency > Severity > Age)"},
                {"name": "Dijkstra Shortest Path", "complexity": "O((V+E) log V)", "purpose": "Guaranteed safe responder & shelter routing"},
                {"name": "A* Search (Haversine)", "complexity": "O((V+E) log V) pruned", "purpose": "Faster point-to-point route evaluation (admissible heuristic)"},
                {"name": "Kruskal MST + Union-Find", "complexity": "O(E log E)", "purpose": "Minimum backbone road network & sector connectivity"},
                {"name": "Tarjan Bridge Finding", "complexity": "O(V+E)", "purpose": "Single-point-of-failure bridge/corridor identification"},
                {"name": "0/1 Knapsack DP vs Greedy", "complexity": "O(n × W)", "purpose": "Optimal responder & relief supply budget allocation"},
            ],
        })

    # ---- DAA Optimization Lab Endpoints (Strictly Admin-Only!) ----
    @app.route("/api/route", methods=["POST"])
    @role_required("admin")
    def route():
        d = request.get_json(silent=True) or {}
        algo = str(d.get("algorithm", "dijkstra")).lower()
        try:
            did = int(d["disaster_id"])
            vid = str(d["volunteer_id"]).strip()
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "volunteer_id and disaster_id required."}), 400
        with get_db() as conn:
            v = conn.execute("SELECT location FROM volunteers WHERE id = ?", (vid,)).fetchone()
            dis = conn.execute("SELECT location FROM disasters WHERE id = ?", (did,)).fetchone()
            blocked = get_blocked_edges(conn)
        if not v or not dis:
            return jsonify({"error": "Responder or incident not found."}), 404
        res = find_shortest_path(v["location"], dis["location"], blocked_edges=blocked, algorithm=algo)
        res.update({"volunteer_id": vid, "disaster_id": did, "from": v["location"], "to": dis["location"]})
        return jsonify(res)

    @app.route("/api/compare-routing", methods=["POST"])
    @role_required("admin")
    def compare_routing():
        d = request.get_json(silent=True) or {}
        src = str(d.get("from", "")).strip()
        dst = str(d.get("to", "")).strip()
        with get_db() as conn:
            blocked = get_blocked_edges(conn)
        return jsonify(compare_dijkstra_vs_astar(src, dst, blocked_edges=blocked))

    @app.route("/api/nearest-volunteer", methods=["POST"])
    @role_required("admin")
    def nearest_vol():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "Valid disaster_id required."}), 400
        with get_db() as conn:
            dis = conn.execute("SELECT location FROM disasters WHERE id = ?", (did,)).fetchone()
            if not dis:
                return jsonify({"error": "Incident not found."}), 404
            blocked = get_blocked_edges(conn)
            avail = {r["id"]: r["location"] for r in conn.execute("SELECT id, location FROM volunteers WHERE is_available = 1").fetchall()}
        ranked = rank_volunteers_by_distance(dis["location"], avail, blocked_edges=blocked)
        if not ranked:
            return jsonify({"error": "No reachable available responders."}), 404
        return jsonify({"disaster_id": did, "disaster_location": dis["location"], "nearest": ranked[0], "top_5": ranked[:5]})

    @app.route("/api/optimize", methods=["POST"])
    @role_required("admin")
    def optimize():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "Valid disaster_id required."}), 400
        budget = int(d["budget"]) if d.get("budget") not in (None, "", 0) else None
        with get_db() as conn:
            dis = conn.execute("SELECT type, location, supplies_needed FROM disasters WHERE id = ?", (did,)).fetchone()
            if not dis:
                return jsonify({"error": "Incident not found."}), 404
            vols = [serialize_volunteer(r) for r in conn.execute("SELECT * FROM volunteers WHERE is_available = 1").fetchall()]
        ks = knapsack_optimize(vols, dis["type"], max_budget=budget)
        sup_items = [s.strip() for s in (dis["supplies_needed"] or "").split(",") if s.strip()]
        sup_res = get_supplies_allocation(sup_items) if sup_items else None
        return jsonify({"disaster_id": did, "disaster_type": dis["type"], "disaster_location": dis["location"], "knapsack": ks, "supplies": sup_res})

    @app.route("/api/mst", methods=["GET", "POST"])
    @role_required("admin")
    def mst():
        with get_db() as conn:
            blocked = get_blocked_edges(conn)
        return jsonify(kruskal_mst(CITY_GRAPH, blocked))

    @app.route("/api/connectivity", methods=["GET", "POST"])
    @role_required("admin")
    def connectivity():
        with get_db() as conn:
            blocked = get_blocked_edges(conn)
        _, report = build_connectivity_map(CITY_GRAPH, blocked)
        report["blocked_roads"] = [{"from": a, "to": b} for a, b in blocked]
        return jsonify(report)

    @app.route("/api/reachability", methods=["POST"])
    @role_required("admin")
    def reachability():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
            vid = str(d["volunteer_id"]).strip()
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "volunteer_id and disaster_id required."}), 400
        with get_db() as conn:
            v = conn.execute("SELECT location FROM volunteers WHERE id = ?", (vid,)).fetchone()
            dis = conn.execute("SELECT location FROM disasters WHERE id = ?", (did,)).fetchone()
            blocked = get_blocked_edges(conn)
        if not v or not dis:
            return jsonify({"error": "Responder or incident not found."}), 404
        return jsonify(check_pair_connectivity(CITY_GRAPH, v["location"], dis["location"], blocked))

    return app


app = create_app()

if __name__ == "__main__":
    host = os.getenv("FLASK_HOST", "127.0.0.1")
    port = int(os.getenv("FLASK_PORT", "5000"))
    debug = os.getenv("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
    print(f"\n  ResQFlow 3.0 running -> http://{host}:{port}\n")
    app.run(host=host, port=port, debug=debug, threaded=True)
