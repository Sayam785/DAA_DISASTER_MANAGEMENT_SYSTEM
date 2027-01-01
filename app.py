"""ResQFlow 4.0 — Zero-Hardcode Emergency Operations Backend (Photo Proof + SHA-256 + 17-Table SQLite + 3-Role RBAC)."""

from __future__ import annotations

import csv
import io
import re
import threading
import time
from collections import defaultdict, deque
from datetime import datetime
from functools import wraps
from typing import Any

from flask import Flask, Response, jsonify, request, send_file, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash

from config import Settings
from db import (
    add_timeline,
    compute_sla_minutes,
    get_app_settings,
    get_blocked_edge_details,
    get_blocked_edges,
    get_db,
    get_disaster_categories,
    get_locations,
    get_setting_bool,
    get_setting_float,
    get_setting_int,
    get_skill_groups,
    get_supply_catalog,
    init_db,
    list_tables_metadata,
    log_audit,
    make_tracking_code,
    serialize_alert,
    serialize_disaster,
    serialize_evidence,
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
from evidence import delete_evidence_files, safe_resolve_evidence_path, validate_and_store_image
from graph_engine import CityGraph, load_graph_from_db
from optimisation_engine import get_supplies_allocation, knapsack_optimize
from priority_engine import DisasterPriorityQueue
from unionfind_engine import build_connectivity_map, check_pair_connectivity, kruskal_mst

_rate_lock = threading.Lock()
_failed_logins: dict[str, deque[float]] = defaultdict(deque)

EDITABLE_SETTINGS_KEYS = {
    "app_name", "region_name", "tracking_prefix", "emergency_speed_kmh",
    "skill_match_boost_km", "helpline_emergency", "helpline_deoc",
    "helpline_ambulance", "helpline_fire", "sla_critical_min",
    "sla_high_min", "sla_standard_min", "require_photo_proof",
    "max_evidence_per_report", "supply_truck_capacity", "default_map_zoom",
}


def _csv_safe(val: Any) -> str:
    s = "" if val is None else str(val)
    return ("'" + s) if (s and s[0] in ("=", "+", "-", "@", "\t", "\r")) else s


def _client_ip() -> str:
    return (request.remote_addr or "local").strip()[:64]


def _check_rate_limit(key: str) -> int:
    now = time.time()
    with _rate_lock:
        q = _failed_logins[key]
        while q and now - q[0] > Settings.LOGIN_RATE_LIMIT_WINDOW_S:
            q.popleft()
        if len(q) >= Settings.LOGIN_RATE_LIMIT_MAX:
            return max(1, int(Settings.LOGIN_RATE_LIMIT_WINDOW_S - (now - q[0])))
    return 0


def _record_login_failure(key: str) -> None:
    with _rate_lock:
        _failed_logins[key].append(time.time())


def _clear_login_failures(key: str) -> None:
    with _rate_lock:
        _failed_logins.pop(key, None)


def _rank_shelters_from(
    graph: CityGraph,
    origin: str,
    shelters: list[dict[str, Any]],
    blocked: list[tuple[str, str]],
    speed_kmh: float,
) -> list[dict[str, Any]]:
    if origin not in graph.adjacency:
        return shelters
    dist_map, prev_map, _ = dijkstra(graph, origin, blocked_edges=blocked)
    enriched: list[dict[str, Any]] = []
    for sh in shelters:
        item = dict(sh)
        d = dist_map.get(sh["location"], float("inf"))
        if d < float("inf"):
            path = [origin] if origin == sh["location"] else reconstruct_path(prev_map, origin, sh["location"])
            item["distance_km"] = round(d, 2)
            item["eta_minutes"] = round((d / max(1.0, speed_kmh)) * 60.0, 1)
            item["route_path"] = path
            item["route_coords"] = [
                {"name": loc, "lat": graph.coordinates[loc]["lat"], "lon": graph.coordinates[loc]["lon"]}
                for loc in path if loc in graph.coordinates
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


def _store_uploaded_evidence(
    conn,
    *,
    disaster_id: int,
    files: list,
    uploaded_by: str,
    uploader_role: str,
    evidence_kind: str,
    caption: str,
    max_count: int,
) -> tuple[list[dict[str, Any]], list[str]]:
    max_bytes = Settings.MAX_UPLOAD_MB * 1024 * 1024
    valid_files = [f for f in files if f and (f.filename or "").strip()]
    if len(valid_files) > max_count:
        raise ValueError(f"You can attach at most {max_count} proof photo(s) at a time.")
    stored_records: list[dict[str, Any]] = []
    stored_filenames: list[str] = []
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        for fobj in valid_files:
            meta = validate_and_store_image(fobj, Settings.UPLOAD_DIR, max_bytes=max_bytes)
            stored_filenames.append(meta["stored_filename"])
            cur = conn.execute(
                """
                INSERT INTO incident_evidence (
                    disaster_id, uploaded_by, uploader_role, stored_filename,
                    original_name, mime_type, byte_size, sha256_hash,
                    evidence_kind, caption, uploaded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    disaster_id, uploaded_by, uploader_role, meta["stored_filename"],
                    meta["original_name"], meta["mime_type"], meta["byte_size"],
                    meta["sha256_hash"], evidence_kind, caption[:200], now,
                ),
            )
            row = conn.execute("SELECT * FROM incident_evidence WHERE id = ?", (int(cur.lastrowid),)).fetchone()
            stored_records.append(serialize_evidence(row))
    except Exception:
        delete_evidence_files(Settings.UPLOAD_DIR, stored_filenames)
        raise
    return stored_records, stored_filenames


def create_app() -> Flask:
    app = Flask(__name__, static_folder=str(Settings.FRONTEND_DIR), static_url_path="")
    app.secret_key = Settings.FLASK_SECRET_KEY
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=Settings.SESSION_COOKIE_SECURE,
        MAX_CONTENT_LENGTH=Settings.MAX_CONTENT_LENGTH,
    )
    init_db()

    @app.after_request
    def security_headers(resp: Response) -> Response:
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if "Content-Security-Policy" not in resp.headers:
            resp.headers["Content-Security-Policy"] = (
                "default-src 'self'; "
                "script-src 'self' https://unpkg.com; "
                "style-src 'self' 'unsafe-inline' https://unpkg.com; "
                "img-src 'self' data: blob: https://tile.openstreetmap.org https://unpkg.com; "
                "connect-src 'self';"
            )
        return resp

    @app.errorhandler(413)
    def payload_too_large(_err):
        return jsonify({"success": False, "error": f"Upload too large. Max photo size is {Settings.MAX_UPLOAD_MB} MB."}), 413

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
        return send_from_directory(str(Settings.FRONTEND_DIR), "index.html")

    # ---- Public Runtime Config (Eliminates ALL Hardcoded UI Constants!) ----
    @app.route("/api/config")
    def public_config():
        with get_db() as conn:
            s = get_app_settings(conn)
        out: dict[str, Any] = {
            "app_name": s.get("app_name", "ResQFlow"),
            "region_name": s.get("region_name", "District"),
            "helplines": {
                "emergency": s.get("helpline_emergency", "112"),
                "deoc": s.get("helpline_deoc", "1077"),
                "ambulance": s.get("helpline_ambulance", "108"),
                "fire": s.get("helpline_fire", "101"),
            },
            "sla_rules": {
                "critical_min": get_setting_int(s, "sla_critical_min", 15),
                "high_min": get_setting_int(s, "sla_high_min", 30),
                "standard_min": get_setting_int(s, "sla_standard_min", 60),
            },
            "evidence": {
                "max_upload_mb": Settings.MAX_UPLOAD_MB,
                "max_files": get_setting_int(s, "max_evidence_per_report", 3),
                "require_photo_proof": get_setting_bool(s, "require_photo_proof", False),
                "allowed_types": ["image/jpeg", "image/png", "image/webp"],
            },
            "min_citizen_password_len": Settings.MIN_CITIZEN_PASSWORD_LEN,
            "default_map_zoom": get_setting_int(s, "default_map_zoom", 12),
            "show_demo_hints": Settings.SHOW_DEMO_HINTS,
        }
        if Settings.SHOW_DEMO_HINTS:
            out["demo_hints"] = {
                "user": "Citizen demo accounts seeded via seed.py (set SHOW_DEMO_HINTS=false in production).",
                "volunteer": "Responder demo accounts seeded via seed.py (v101–v120).",
                "admin": f"Admin account username: {Settings.BOOTSTRAP_ADMIN_USER}",
            }
        return jsonify(out)

    @app.route("/api/health")
    def health():
        with get_db() as conn:
            tables = list_tables_metadata(conn)
            graph = load_graph_from_db(conn)
        return jsonify({
            "ok": True,
            "version": "4.0",
            "db_engine": "SQLite 3 (WAL + FK)",
            "tables": len(tables),
            "nodes": len(graph.get_all_nodes()),
            "edges": len(graph.get_unique_edges()),
        })

    # ---- Auth & Session ----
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
            row = conn.execute("SELECT username, password_hash, role, full_name FROM users WHERE username = ?", (u,)).fetchone()
            if not row or not check_password_hash(row["password_hash"], p):
                _record_login_failure(rate_key)
                log_audit(conn, u or "unknown", "anonymous", "LOGIN_FAILED", u, "Invalid credentials", _client_ip())
                return jsonify({"success": False, "message": "Invalid username or password. Click Show to verify your password."}), 401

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
            return jsonify({"success": False, "message": "Username must be 3–32 safe characters."}), 400
        if len(p) < Settings.MIN_CITIZEN_PASSWORD_LEN:
            return jsonify({"success": False, "message": f"Password must be at least {Settings.MIN_CITIZEN_PASSWORD_LEN} characters."}), 400
        if phone and not re.match(r"^[0-9+\-\s]{7,20}$", phone):
            return jsonify({"success": False, "message": "Enter a valid phone number or leave blank."}), 400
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
                log_audit(conn, uname, role or "user", "LOGOUT", uname, "Session ended", _client_ip())
        session.clear()
        return jsonify({"success": True})

    # ---- Shared DB-Driven Metadata (No DAA/Admin Leaks) ----
    @app.route("/api/portal-meta")
    @login_required
    def portal_meta():
        with get_db() as conn:
            locs = [r["name"] for r in get_locations(conn)]
            cats = list(get_disaster_categories(conn).keys())
            supplies = list(get_supply_catalog(conn).keys())
            alerts = [
                serialize_alert(r)
                for r in conn.execute("SELECT * FROM public_alerts WHERE is_active = 1 ORDER BY CASE severity WHEN 'Critical' THEN 0 WHEN 'Warning' THEN 1 ELSE 2 END, id DESC").fetchall()
            ]
            blocked = get_blocked_edge_details(conn)
        return jsonify({"locations": locs, "disaster_types": cats, "supply_names": supplies, "alerts": alerts, "blocked_roads": blocked})

    @app.route("/api/shelters")
    @login_required
    def list_shelters():
        origin = request.args.get("origin", "").strip()
        with get_db() as conn:
            s = get_app_settings(conn)
            speed = get_setting_float(s, "emergency_speed_kmh", 35.0)
            graph = load_graph_from_db(conn)
            shelters = [serialize_shelter(r) for r in conn.execute("SELECT * FROM shelters ORDER BY kind, name").fetchall()]
            blocked = get_blocked_edges(conn)
        if origin:
            shelters = _rank_shelters_from(graph, origin, shelters, blocked, speed)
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

    # ---- Incidents (Strictly Role-Scoped + Photo Proof!) ----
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
        closed: list[dict[str, Any]] = []
        for r in rows:
            item = serialize_disaster(r, conn, include_internal=include_internal)
            if item["status"] in ("Resolved", "Rejected"):
                closed.append(item)
            else:
                pq.push(item)
        closed.sort(key=lambda x: x.get("resolved_at") or x.get("timestamp") or "", reverse=True)
        return pq.get_ordered_list() + closed

    @app.route("/api/disasters")
    @login_required
    def list_disasters():
        uname, role = current_user()
        with get_db() as conn:
            return jsonify(_ordered_disasters(conn, role=role or "user", uname=uname or ""))

    @app.route("/api/report", methods=["POST"])
    @role_required("user", "admin")
    def report_disaster():
        is_multipart = (request.content_type or "").lower().startswith("multipart/form-data")
        data = request.form if is_multipart else (request.get_json(silent=True) or {})
        files = request.files.getlist("photos") if is_multipart else []
        valid_files = [f for f in files if f and (f.filename or "").strip()]

        loc = str(data.get("location", "")).strip()
        dtype = str(data.get("type", "")).strip()
        desc = str(data.get("description", "")).strip()[:1000]
        raw_emg = str(data.get("is_emergency", "")).lower() in ("1", "true", "yes", "on") if is_multipart else bool(data.get("is_emergency"))
        try:
            sev = max(1, min(10, int(data.get("severity", 5))))
            vn = max(1, min(20, int(data.get("volunteers_needed", 1))))
            people = max(0, min(50000, int(data.get("people_affected", 1))))
        except (TypeError, ValueError):
            return jsonify({"success": False, "error": "Severity, people affected, and responders must be whole numbers."}), 400
        if len(desc) < 5:
            return jsonify({"success": False, "error": "Describe the situation clearly (at least 5 characters)."}), 400

        uname, role = current_user()
        now_dt = datetime.now()
        now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")

        with get_db(commit=True) as conn:
            settings = get_app_settings(conn)
            locs = {r["name"] for r in get_locations(conn)}
            cats = get_disaster_categories(conn)
            if loc not in locs:
                return jsonify({"success": False, "error": "Select a valid sector from the database."}), 400
            if dtype not in cats:
                return jsonify({"success": False, "error": "Select an active emergency category."}), 400

            if role == "user" and get_setting_bool(settings, "require_photo_proof", False) and not valid_files:
                return jsonify({"success": False, "error": "At least one genuine scene photo proof (JPEG/PNG/WEBP) is required by policy."}), 400

            sla = compute_sla_minutes(settings, sev, raw_emg, cats[dtype]["default_sla_min"])
            cur = conn.execute(
                """
                INSERT INTO disasters (
                    type, severity, is_emergency, people_affected, volunteers_needed,
                    supplies_needed, description, reported_by, location, status,
                    sla_minutes, created_at, created_epoch
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending', ?, ?, ?)
                """,
                (
                    dtype, sev, 1 if raw_emg else 0, people, vn,
                    str(data.get("supplies_needed", "")).strip()[:300],
                    desc, uname, loc, sla, now_str, now_dt.timestamp(),
                ),
            )
            did = int(cur.lastrowid)
            tcode = make_tracking_code(settings, did, now_dt.year)
            conn.execute("UPDATE disasters SET tracking_code = ? WHERE id = ?", (tcode, did))

            max_ev = get_setting_int(settings, "max_evidence_per_report", 3)
            stored_files: list[str] = []
            try:
                ev_records, stored_files = _store_uploaded_evidence(
                    conn,
                    disaster_id=did,
                    files=valid_files,
                    uploaded_by=uname or "unknown",
                    uploader_role=role or "user",
                    evidence_kind="report_proof",
                    caption=str(data.get("evidence_caption", "Citizen report proof"))[:200],
                    max_count=max_ev,
                )
            except ValueError as exc:
                conn.rollback()
                return jsonify({"success": False, "error": str(exc)}), 400

            proof_note = f"{len(ev_records)} photo proof(s) attached (SHA-256 verified)." if ev_records else "No photo proof attached — awaiting EOC verification."
            add_timeline(conn, did, "Pending", uname or "unknown", role or "user", f"Logged {tcode} (SLA {sla} min). {proof_note}")
            log_audit(conn, uname or "unknown", role or "user", "REPORT_INCIDENT", tcode, f"{dtype} @ {loc} | Sev {sev} | Photos={len(ev_records)}", _client_ip())

        return jsonify({
            "success": True,
            "disaster_id": did,
            "tracking_code": tcode,
            "sla_minutes": sla,
            "evidence_count": len(ev_records),
            "message": f"Report filed: {tcode} (SLA {sla} min, {len(ev_records)} photo proof(s) attached).",
        }), 201

    # ---- Secure Photo Proof Upload & RBAC-Gated Streaming ----
    @app.route("/api/incidents/<int:did>/evidence", methods=["POST"])
    @login_required
    def upload_incident_evidence(did: int):
        uname, role = current_user()
        files = request.files.getlist("photos")
        if not [f for f in files if f and (f.filename or "").strip()]:
            return jsonify({"success": False, "error": "Select at least one JPEG, PNG, or WEBP photo."}), 400
        with get_db(commit=True) as conn:
            drow = conn.execute("SELECT tracking_code, reported_by FROM disasters WHERE id = ?", (did,)).fetchone()
            if not drow:
                return jsonify({"success": False, "error": "Incident not found."}), 404
            if role == "user" and drow["reported_by"] != uname:
                return jsonify({"success": False, "error": "Forbidden."}), 403
            if role == "volunteer":
                if not conn.execute("SELECT 1 FROM disaster_assignments WHERE disaster_id = ? AND volunteer_id = ?", (did, uname)).fetchone():
                    return jsonify({"success": False, "error": "You can only attach proof to your assigned mission."}), 403
            kind = "report_proof" if role == "user" else ("scene_proof" if role == "volunteer" else "closure_proof")
            settings = get_app_settings(conn)
            max_ev = get_setting_int(settings, "max_evidence_per_report", 3)
            try:
                ev_records, _ = _store_uploaded_evidence(
                    conn,
                    disaster_id=did,
                    files=files,
                    uploaded_by=uname or "",
                    uploader_role=role or "user",
                    evidence_kind=kind,
                    caption=str(request.form.get("caption", "")).strip()[:200],
                    max_count=max_ev,
                )
            except ValueError as exc:
                return jsonify({"success": False, "error": str(exc)}), 400
            tcode = drow["tracking_code"] or str(did)
            log_audit(conn, uname or "", role or "user", "UPLOAD_EVIDENCE", tcode, f"Added {len(ev_records)} {kind} file(s)", _client_ip())
        return jsonify({"success": True, "evidence": ev_records, "message": f"Uploaded {len(ev_records)} verified photo(s)."}), 201

    @app.route("/api/evidence/<int:eid>")
    @login_required
    def get_evidence_file(eid: int):
        uname, role = current_user()
        with get_db() as conn:
            row = conn.execute(
                """
                SELECT e.stored_filename, e.mime_type, e.disaster_id, d.reported_by
                FROM incident_evidence e
                JOIN disasters d ON d.id = e.disaster_id
                WHERE e.id = ?
                """,
                (eid,),
            ).fetchone()
            if not row:
                return jsonify({"error": "Evidence not found."}), 404
            if role == "user" and row["reported_by"] != uname:
                return jsonify({"error": "Forbidden."}), 403
            if role == "volunteer":
                ok = conn.execute(
                    "SELECT 1 FROM disaster_assignments WHERE disaster_id = ? AND volunteer_id = ?",
                    (row["disaster_id"], uname),
                ).fetchone()
                if not ok:
                    return jsonify({"error": "Forbidden."}), 403

        fpath = safe_resolve_evidence_path(Settings.UPLOAD_DIR, row["stored_filename"])
        if not fpath:
            return jsonify({"error": "Evidence file unavailable."}), 404
        resp = send_file(str(fpath), mimetype=row["mime_type"], as_attachment=False)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Content-Security-Policy"] = "sandbox"
        return resp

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
                return jsonify({"success": False, "error": "Cannot cancel after verification or dispatch."}), 409
            ev_files = [r[0] for r in conn.execute("SELECT stored_filename FROM incident_evidence WHERE disaster_id = ?", (did,)).fetchall()]
            tcode = row["tracking_code"] or str(did)
            conn.execute("UPDATE volunteers SET is_available = 1, assigned_to = NULL, mission_stage = 'Standby', admin_message = NULL WHERE assigned_to = ?", (did,))
            conn.execute("DELETE FROM disasters WHERE id = ?", (did,))
            log_audit(conn, uname or "", role or "user", "DELETE_INCIDENT", tcode, f"Removed incident #{did}", _client_ip())
        delete_evidence_files(Settings.UPLOAD_DIR, ev_files)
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
            settings = get_app_settings(conn)
            speed = get_setting_float(settings, "emergency_speed_kmh", 35.0)
            graph = load_graph_from_db(conn)
            blocked = get_blocked_edges(conn)
            out = serialize_volunteer(vrow)
            out["available_locations"] = graph.get_all_nodes()
            out["blocked_roads"] = get_blocked_edge_details(conn)
            if vrow["assigned_to"]:
                drow = conn.execute("SELECT * FROM disasters WHERE id = ?", (vrow["assigned_to"],)).fetchone()
                if drow:
                    dd = serialize_disaster(drow, conn, include_internal=True)
                    out["disaster_details"] = dd
                    out["team_members"] = [x for x in dd.get("assigned_volunteers", []) if x != vid]
                    out["recommended_route"] = find_shortest_path(graph, vrow["location"], dd["location"], blocked_edges=blocked, algorithm="dijkstra", speed_kmh=speed)
                    shelters = [serialize_shelter(r) for r in conn.execute("SELECT * FROM shelters WHERE status = 'Open'").fetchall()]
                    out["nearest_shelters"] = _rank_shelters_from(graph, dd["location"], shelters, blocked, speed)[:3]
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
            return jsonify({"success": False, "error": "Invalid mission stage."}), 400
        uname, role = current_user()
        vid = str(d.get("volunteer_id", "")).strip() if role == "admin" else uname
        with get_db(commit=True) as conn:
            vrow = conn.execute("SELECT assigned_to FROM volunteers WHERE id = ?", (vid,)).fetchone()
            if not vrow or not vrow["assigned_to"]:
                return jsonify({"success": False, "error": "No active mission assigned."}), 409
            did = int(vrow["assigned_to"])
            conn.execute("UPDATE volunteers SET mission_stage = ? WHERE id = ?", (stage, vid))
            drow = conn.execute("SELECT tracking_code, status FROM disasters WHERE id = ?", (did,)).fetchone()
            tcode = drow["tracking_code"] if drow else str(did)
            if stage == "OnScene" and drow and drow["status"] in ("Pending", "Verified", "InProgress"):
                conn.execute("UPDATE disasters SET status = 'OnScene' WHERE id = ?", (did,))
            add_timeline(conn, did, stage, vid or "", role or "volunteer", f"{vid} updated field status to {stage}.")
            log_audit(conn, uname or "", role or "volunteer", "MISSION_STAGE", tcode, f"{vid} -> {stage}", _client_ip())
        return jsonify({"success": True, "stage": stage, "message": f"Mission status updated to {stage}."})

    @app.route("/api/volunteer-location", methods=["POST"])
    @role_required("volunteer", "admin")
    def vol_location():
        d = request.get_json(silent=True) or {}
        loc = str(d.get("location", "")).strip()
        uname, role = current_user()
        vid = str(d.get("volunteer_id", "")).strip() if role == "admin" else uname
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with get_db(commit=True) as conn:
            row = conn.execute("SELECT lat, lon FROM locations WHERE name = ?", (loc,)).fetchone()
            if not row:
                return jsonify({"success": False, "error": "Select a valid sector."}), 400
            cur = conn.execute(
                "UPDATE volunteers SET location = ?, gps_lat = ?, gps_lon = ?, gps_updated_at = ? WHERE id = ?",
                (loc, row["lat"], row["lon"], now, vid),
            )
            if cur.rowcount == 0:
                return jsonify({"success": False, "error": "Responder not found."}), 404
            log_audit(conn, uname or "", role or "volunteer", "RESPONDER_CHECKIN", vid or "", f"Sector updated to {loc}", _client_ip())
        return jsonify({"success": True, "location": loc, "message": f"Check-in updated to {loc}."})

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
            return jsonify({"success": False, "error": "SitRep notes are required."}), 400
        uname, role = current_user()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with get_db(commit=True) as conn:
            drow = conn.execute("SELECT tracking_code FROM disasters WHERE id = ?", (did,)).fetchone()
            if not drow:
                return jsonify({"success": False, "error": "Incident not found."}), 404
            if role == "volunteer":
                if not conn.execute("SELECT 1 FROM disaster_assignments WHERE disaster_id = ? AND volunteer_id = ?", (did, uname)).fetchone():
                    return jsonify({"success": False, "error": "You can only post SitReps for your assigned mission."}), 403
            conn.execute(
                "INSERT INTO volunteer_updates (disaster_id, volunteer_id, priority, description, created_at) VALUES (?, ?, ?, ?, ?)",
                (did, uname, prio, desc, now),
            )
            log_audit(conn, uname or "", role or "volunteer", "FIELD_SITREP", drow["tracking_code"] or str(did), f"[{prio}] {desc[:120]}", _client_ip())
        return jsonify({"success": True, "message": "Field SitRep saved."})

    # ---- EOC Admin Console ----
    @app.route("/api/map-data")
    @role_required("admin")
    def map_data():
        with get_db() as conn:
            graph = load_graph_from_db(conn)
            blocked = get_blocked_edges(conn)
            settings = get_app_settings(conn)
            cats = list(get_disaster_categories(conn).keys())
            skills = list(get_skill_groups(conn).keys())
            dis_rows = conn.execute("SELECT * FROM disasters WHERE status NOT IN ('Resolved', 'Rejected')").fetchall()
            vol_rows = conn.execute("SELECT * FROM volunteers ORDER BY id").fetchall()
            sh_rows = conn.execute("SELECT * FROM shelters ORDER BY kind, name").fetchall()
            disasters = []
            for r in dis_rows:
                item = serialize_disaster(r, conn, include_internal=True)
                c = graph.get_coordinates(item["location"])
                if c:
                    item["lat"], item["lon"] = c["lat"], c["lon"]
                    disasters.append(item)
            volunteers = []
            for r in vol_rows:
                item = serialize_volunteer(r)
                c = graph.get_coordinates(item["location"])
                if c:
                    item["lat"], item["lon"] = c["lat"], c["lon"]
                    volunteers.append(item)
            shelters = []
            for r in sh_rows:
                item = serialize_shelter(r)
                c = graph.get_coordinates(item["location"])
                if c:
                    item["lat"], item["lon"] = c["lat"], c["lon"]
                    shelters.append(item)
        return jsonify({
            "locations": graph.get_all_nodes(),
            "disaster_types": cats,
            "skill_groups": skills,
            "graph": graph.to_dict(blocked),
            "blocked_roads": [{"from": a, "to": b} for a, b in blocked],
            "disasters": disasters,
            "volunteers": volunteers,
            "shelters": shelters,
            "center": graph.get_center(),
            "zoom": get_setting_int(settings, "default_map_zoom", 12),
        })

    @app.route("/api/admin/overview")
    @role_required("admin")
    def admin_overview():
        with get_db() as conn:
            graph = load_graph_from_db(conn)
            dis_all = [serialize_disaster(r, conn, include_internal=True) for r in conn.execute("SELECT * FROM disasters").fetchall()]
            vols = conn.execute("SELECT is_available FROM volunteers").fetchall()
            sh_rows = [serialize_shelter(r) for r in conn.execute("SELECT * FROM shelters").fetchall()]
            active_alerts = conn.execute("SELECT COUNT(*) FROM public_alerts WHERE is_active = 1").fetchone()[0]
            blocked_n = conn.execute("SELECT COUNT(*) FROM blocked_roads").fetchone()[0]
            blocked = get_blocked_edges(conn)
            ev_count = conn.execute("SELECT COUNT(*) FROM incident_evidence").fetchone()[0]
            recent_audit = [dict(r) for r in conn.execute("SELECT actor, actor_role, action, target, details, created_at FROM audit_logs ORDER BY id DESC LIMIT 10").fetchall()]

        active = [x for x in dis_all if x["status"] not in ("Resolved", "Rejected")]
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
                "unverified_no_proof": sum(1 for x in active if x["status"] == "Pending" and not x["has_photo_proof"]),
                "sla_breached": sum(1 for x in active if x["sla_breached"]),
                "responders_available": sum(1 for v in vols if v["is_available"]),
                "responders_total": len(vols),
                "shelter_available_beds": max(0, total_cap - total_occ),
                "shelter_total_beds": total_cap,
                "active_alerts": int(active_alerts),
                "blocked_roads": int(blocked_n),
                "critical_bridges": len(graph.find_critical_roads(blocked)),
                "photo_proofs_stored": int(ev_count),
            },
            "by_type": dict(sorted(by_type.items())),
            "by_status": dict(sorted(by_status.items())),
            "shelters_summary": [{"name": s["name"], "occupied": s["occupied"], "capacity": s["capacity"], "occupancy_pct": s["occupancy_pct"]} for s in sh_rows],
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
            tcode = row["tracking_code"] or str(did)
            conn.execute("UPDATE disasters SET status = 'Verified', verified_by = ? WHERE id = ?", (uname, did))
            add_timeline(conn, did, "Verified", uname or "admin", "admin", "Verified as genuine by EOC Duty Officer.")
            log_audit(conn, uname or "admin", "admin", "VERIFY_INCIDENT", tcode, "Pending -> Verified", _client_ip())
        return jsonify({"success": True, "message": f"Incident {tcode} verified for dispatch."})

    @app.route("/api/reject", methods=["POST"])
    @role_required("admin")
    def reject_incident():
        """Anti-hoax workflow: reject fake/duplicate reports with mandatory reason and release assigned units."""
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Valid disaster_id required."}), 400
        reason = str(d.get("reason", "")).strip()[:300]
        if len(reason) < 4:
            return jsonify({"success": False, "error": "Provide a clear rejection reason (e.g., Duplicate report / No photo proof / False alarm)."}), 400
        uname, _ = current_user()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with get_db(commit=True) as conn:
            row = conn.execute("SELECT tracking_code, status FROM disasters WHERE id = ?", (did,)).fetchone()
            if not row:
                return jsonify({"success": False, "error": "Incident not found."}), 404
            if row["status"] in ("Resolved", "Rejected"):
                return jsonify({"success": False, "error": f"Incident is already {row['status']}."}), 409
            tcode = row["tracking_code"] or str(did)
            conn.execute(
                "UPDATE disasters SET status = 'Rejected', verified_by = ?, rejection_reason = ?, resolved_at = ? WHERE id = ?",
                (uname, reason, now, did),
            )
            conn.execute("UPDATE volunteers SET is_available = 1, assigned_to = NULL, mission_stage = 'Standby', admin_message = NULL WHERE assigned_to = ?", (did,))
            conn.execute("DELETE FROM disaster_assignments WHERE disaster_id = ?", (did,))
            add_timeline(conn, did, "Rejected", uname or "admin", "admin", f"Rejected: {reason}")
            log_audit(conn, uname or "admin", "admin", "REJECT_INCIDENT", tcode, reason, _client_ip())
        return jsonify({"success": True, "message": f"Incident {tcode} marked Rejected."})

    @app.route("/api/assign", methods=["POST"])
    @role_required("admin")
    def assign():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
            vid = str(d["volunteer_id"]).strip()
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "disaster_id and volunteer_id required."}), 400
        msg = str(d.get("deployment_message", "Proceed via safe corridor.")).strip()[:300]
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            dis = conn.execute("SELECT tracking_code, status, volunteers_needed FROM disasters WHERE id = ?", (did,)).fetchone()
            vol = conn.execute("SELECT is_available FROM volunteers WHERE id = ?", (vid,)).fetchone()
            if not dis or not vol:
                return jsonify({"success": False, "error": "Incident or responder not found."}), 404
            if dis["status"] in ("Resolved", "Rejected"):
                return jsonify({"success": False, "error": f"Cannot assign to a {dis['status']} incident."}), 409
            if not vol["is_available"]:
                return jsonify({"success": False, "error": f"{vid} is already deployed."}), 409
            assigned_n = conn.execute("SELECT COUNT(*) FROM disaster_assignments WHERE disaster_id = ?", (did,)).fetchone()[0]
            if assigned_n >= dis["volunteers_needed"]:
                return jsonify({"success": False, "error": "All responder slots are filled."}), 409
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            tcode = dis["tracking_code"] or str(did)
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
            if not dis or dis["status"] in ("Resolved", "Rejected"):
                return jsonify({"success": False, "error": "Active incident not found."}), 404
            assigned_n = conn.execute("SELECT COUNT(*) FROM disaster_assignments WHERE disaster_id = ?", (did,)).fetchone()[0]
            slots = int(dis["volunteers_needed"]) - int(assigned_n)
            if slots <= 0:
                return jsonify({"success": False, "error": "All slots are filled."}), 409
            settings = get_app_settings(conn)
            speed = get_setting_float(settings, "emergency_speed_kmh", 35.0)
            boost_km = get_setting_float(settings, "skill_match_boost_km", 3.0)
            cats = get_disaster_categories(conn, active_only=False)
            preferred = cats.get(dis["type"], {}).get("preferred_skills", set())
            graph = load_graph_from_db(conn)
            blocked = get_blocked_edges(conn)
            avail_rows = conn.execute("SELECT id, skill_group, location FROM volunteers WHERE is_available = 1").fetchall()
            vol_locs = {r["id"]: r["location"] for r in avail_rows}
            vol_groups = {r["id"]: r["skill_group"] for r in avail_rows}
            ranked = rank_volunteers_by_distance(graph, dis["location"], vol_locs, blocked_edges=blocked, speed_kmh=speed)
            if not ranked:
                return jsonify({"success": False, "error": "No reachable responders (check closed roads)."}), 409
            ranked.sort(key=lambda r: (float(r["distance_km"]) - (boost_km if vol_groups.get(str(r["volunteer_id"])) in preferred else 0.0), float(r["distance_km"])))
            chosen = ranked[:slots]
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            tcode = dis["tracking_code"] or str(did)
            chosen_ids = []
            for c in chosen:
                vid = str(c["volunteer_id"])
                chosen_ids.append(vid)
                conn.execute("INSERT INTO disaster_assignments (disaster_id, volunteer_id, assigned_at) VALUES (?, ?, ?)", (did, vid, now))
                conn.execute("UPDATE volunteers SET is_available = 0, assigned_to = ?, mission_stage = 'EnRoute', admin_message = ? WHERE id = ?", (did, msg, vid))
            conn.execute("UPDATE disasters SET status = CASE WHEN status = 'OnScene' THEN 'OnScene' ELSE 'InProgress' END, verified_by = COALESCE(verified_by, ?) WHERE id = ?", (uname, did))
            add_timeline(conn, did, "InProgress", uname or "admin", "admin", f"Smart-dispatched {', '.join(chosen_ids)}.")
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
            if conn.execute("DELETE FROM disaster_assignments WHERE disaster_id = ? AND volunteer_id = ?", (did, vid)).rowcount == 0:
                return jsonify({"success": False, "error": "Assignment not found."}), 404
            conn.execute("UPDATE volunteers SET is_available = 1, assigned_to = NULL, mission_stage = 'Standby', admin_message = NULL WHERE id = ?", (vid,))
            row = conn.execute("SELECT tracking_code FROM disasters WHERE id = ?", (did,)).fetchone()
            tcode = row["tracking_code"] if row else str(did)
            rem = conn.execute("SELECT COUNT(*) FROM disaster_assignments WHERE disaster_id = ?", (did,)).fetchone()[0]
            if rem == 0:
                conn.execute("UPDATE disasters SET status = 'Verified' WHERE id = ? AND status NOT IN ('Resolved', 'Rejected')", (did,))
            add_timeline(conn, did, "Verified" if rem == 0 else "InProgress", uname or "admin", "admin", f"Recalled {vid} to standby.")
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
            if not row or row["status"] in ("Resolved", "Rejected"):
                return jsonify({"success": False, "error": "Active incident not found."}), 404
            tcode = row["tracking_code"] or str(did)
            conn.execute("UPDATE disasters SET status = 'Resolved', closure_notes = ?, resolved_at = ? WHERE id = ?", (notes, now, did))
            conn.execute("UPDATE volunteers SET is_available = 1, assigned_to = NULL, mission_stage = 'Standby', admin_message = NULL WHERE assigned_to = ?", (did,))
            conn.execute("DELETE FROM disaster_assignments WHERE disaster_id = ?", (did,))
            add_timeline(conn, did, "Resolved", uname or "admin", "admin", notes)
            log_audit(conn, uname or "admin", "admin", "RESOLVE_INCIDENT", tcode, notes, _client_ip())
        return jsonify({"success": True, "message": f"Incident {tcode} resolved and responders released."})

    # ---- Alerts, Roads & Shelters ----
    @app.route("/api/alerts", methods=["POST"])
    @role_required("admin")
    def create_alert():
        d = request.get_json(silent=True) or {}
        title = str(d.get("title", "")).strip()[:120]
        message = str(d.get("message", "")).strip()[:500]
        severity = str(d.get("severity", "Warning")).strip()
        target = str(d.get("target_location", "All Sectors")).strip()
        if len(title) < 4 or len(message) < 8:
            return jsonify({"success": False, "error": "Title and advisory text are required."}), 400
        if severity not in ("Info", "Warning", "Critical"):
            return jsonify({"success": False, "error": "Invalid severity."}), 400
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            locs = {r["name"] for r in get_locations(conn)}
            if target != "All Sectors" and target not in locs:
                return jsonify({"success": False, "error": "Select All Sectors or an existing sector."}), 400
            cur = conn.execute(
                "INSERT INTO public_alerts (title, message, severity, target_location, issued_by, is_active, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
                (title, message, severity, target, uname, now),
            )
            aid = int(cur.lastrowid)
            log_audit(conn, uname or "admin", "admin", "ISSUE_ALERT", f"ALERT-{aid}", f"[{severity}] {title}", _client_ip())
        return jsonify({"success": True, "alert_id": aid, "message": f"Advisory broadcast to {target}."}), 201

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
            log_audit(conn, uname or "admin", "admin", "TOGGLE_ALERT", f"ALERT-{alert_id}", f"active={bool(new_state)}", _client_ip())
        return jsonify({"success": True, "is_active": bool(new_state)})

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
                return jsonify({"success": False, "error": "Occupied beds must be a number."}), 400
            status = str(d.get("status", row["status"])).strip()
            if status not in ("Open", "Full", "Closed"):
                return jsonify({"success": False, "error": "Invalid status."}), 400
            if occ >= cap and status == "Open":
                status = "Full"
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.execute("UPDATE shelters SET occupied = ?, status = ?, updated_at = ? WHERE id = ?", (occ, status, now, shelter_id))
            log_audit(conn, uname or "admin", "admin", "UPDATE_SHELTER", row["name"], f"{occ}/{cap} {status}", _client_ip())
        return jsonify({"success": True, "message": f"Updated {row['name']} ({occ}/{cap}, {status})."})

    @app.route("/api/block-road", methods=["POST"])
    @role_required("admin")
    def block_road():
        d = request.get_json(silent=True) or {}
        a, b = str(d.get("from", "")).strip(), str(d.get("to", "")).strip()
        reason = str(d.get("reason", "Hazard / Emergency closure")).strip()[:200]
        u, v = (a, b) if a < b else (b, a)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            graph = load_graph_from_db(conn)
            if not graph.has_edge(a, b):
                return jsonify({"success": False, "error": f"No direct road connects '{a}' and '{b}'."}), 400
            if conn.execute("SELECT 1 FROM blocked_roads WHERE loc_a = ? AND loc_b = ?", (u, v)).fetchone():
                return jsonify({"success": False, "error": "Road is already closed."}), 409
            conn.execute("INSERT INTO blocked_roads (loc_a, loc_b, blocked_by, reason, blocked_at) VALUES (?, ?, ?, ?, ?)", (u, v, uname, reason, now))
            log_audit(conn, uname or "admin", "admin", "BLOCK_ROAD", f"{u} <-> {v}", reason, _client_ip())
        return jsonify({"success": True, "message": f"Closed road {u} ↔ {v}."})

    @app.route("/api/unblock-road", methods=["POST"])
    @role_required("admin")
    def unblock_road():
        d = request.get_json(silent=True) or {}
        a, b = str(d.get("from", "")).strip(), str(d.get("to", "")).strip()
        u, v = (a, b) if a < b else (b, a)
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            if conn.execute("DELETE FROM blocked_roads WHERE loc_a = ? AND loc_b = ?", (u, v)).rowcount == 0:
                return jsonify({"success": False, "error": "Road was not closed."}), 404
            log_audit(conn, uname or "admin", "admin", "UNBLOCK_ROAD", f"{u} <-> {v}", "Reopened", _client_ip())
        return jsonify({"success": True, "message": f"Reopened road {u} ↔ {v}."})

    # ---- Master Data & Settings CRUD (Admin — Real DB Editing, Zero Code Changes!) ----
    @app.route("/api/admin/master-data")
    @role_required("admin")
    def admin_master_data():
        with get_db() as conn:
            return jsonify({
                "settings": [dict(r) for r in conn.execute("SELECT key, value, description, updated_at FROM app_settings ORDER BY key").fetchall()],
                "locations": get_locations(conn),
                "roads": [dict(r) for r in conn.execute("SELECT loc_a, loc_b, distance_km, road_type FROM roads ORDER BY loc_a, loc_b").fetchall()],
                "skill_groups": list(get_skill_groups(conn).values()),
                "categories": [
                    {"name": c["name"], "default_budget": c["default_budget"], "default_sla_min": c["default_sla_min"], "preferred_skills": sorted(c["preferred_skills"]), "is_active": c["is_active"]}
                    for c in get_disaster_categories(conn, active_only=False).values()
                ],
                "supplies": list(get_supply_catalog(conn).values()),
                "shelters": [serialize_shelter(r) for r in conn.execute("SELECT * FROM shelters ORDER BY name").fetchall()],
            })

    @app.route("/api/admin/settings", methods=["POST"])
    @role_required("admin")
    def update_settings():
        d = request.get_json(silent=True) or {}
        updates = d.get("settings") or d
        if not isinstance(updates, dict):
            return jsonify({"success": False, "error": "Invalid settings payload."}), 400
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        changed = []
        with get_db(commit=True) as conn:
            for k, v in updates.items():
                if k not in EDITABLE_SETTINGS_KEYS:
                    continue
                val_s = str(v).strip()[:120]
                if not val_s:
                    continue
                conn.execute("UPDATE app_settings SET value = ?, updated_at = ? WHERE key = ?", (val_s, now, k))
                changed.append(f"{k}={val_s}")
            if not changed:
                return jsonify({"success": False, "error": "No valid settings provided."}), 400
            log_audit(conn, uname or "admin", "admin", "UPDATE_SETTINGS", "app_settings", ", ".join(changed)[:450], _client_ip())
        return jsonify({"success": True, "message": f"Updated {len(changed)} setting(s)."})

    @app.route("/api/admin/locations", methods=["POST"])
    @role_required("admin")
    def add_location():
        d = request.get_json(silent=True) or {}
        name = str(d.get("name", "")).strip()[:60]
        zone = str(d.get("zone_code", "")).strip()[:16]
        try:
            lat, lon = float(d["lat"]), float(d["lon"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Name, latitude, and longitude are required."}), 400
        if len(name) < 2 or not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
            return jsonify({"success": False, "error": "Enter a valid sector name and lat/lon coordinates."}), 400
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            if conn.execute("SELECT 1 FROM locations WHERE name = ?", (name,)).fetchone():
                return jsonify({"success": False, "error": "Sector already exists."}), 409
            conn.execute("INSERT INTO locations (name, lat, lon, zone_code, created_at) VALUES (?, ?, ?, ?, ?)", (name, lat, lon, zone, now))
            log_audit(conn, uname or "admin", "admin", "ADD_LOCATION", name, f"({lat}, {lon}) {zone}", _client_ip())
        return jsonify({"success": True, "message": f"Added sector '{name}'."}), 201

    @app.route("/api/admin/roads", methods=["POST"])
    @role_required("admin")
    def add_road():
        d = request.get_json(silent=True) or {}
        a, b = str(d.get("loc_a", "")).strip(), str(d.get("loc_b", "")).strip()
        rtype = str(d.get("road_type", "Arterial")).strip()[:30]
        try:
            dist = float(d["distance_km"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Select two sectors and enter distance_km."}), 400
        if a == b or dist <= 0:
            return jsonify({"success": False, "error": "Sectors must differ and distance must be > 0."}), 400
        u, v = (a, b) if a < b else (b, a)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            if not conn.execute("SELECT 1 FROM locations WHERE name = ?", (u,)).fetchone() or not conn.execute("SELECT 1 FROM locations WHERE name = ?", (v,)).fetchone():
                return jsonify({"success": False, "error": "Both sectors must exist in locations table."}), 400
            conn.execute(
                "INSERT INTO roads (loc_a, loc_b, distance_km, road_type, created_at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(loc_a, loc_b) DO UPDATE SET distance_km = excluded.distance_km, road_type = excluded.road_type",
                (u, v, round(dist, 2), rtype, now),
            )
            log_audit(conn, uname or "admin", "admin", "UPSERT_ROAD", f"{u} <-> {v}", f"{dist} km ({rtype})", _client_ip())
        return jsonify({"success": True, "message": f"Saved road {u} ↔ {v} ({dist} km)."}), 201

    @app.route("/api/admin/shelters", methods=["POST"])
    @role_required("admin")
    def add_shelter():
        d = request.get_json(silent=True) or {}
        name = str(d.get("name", "")).strip()[:100]
        kind = str(d.get("kind", "Shelter")).strip()
        loc = str(d.get("location", "")).strip()
        phone = str(d.get("contact_phone", "")).strip()[:24]
        try:
            cap = int(d["capacity"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Capacity must be a positive number."}), 400
        if len(name) < 3 or kind not in ("Shelter", "Hospital", "Relief Camp") or cap <= 0:
            return jsonify({"success": False, "error": "Enter valid name, kind, and capacity > 0."}), 400
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            if not conn.execute("SELECT 1 FROM locations WHERE name = ?", (loc,)).fetchone():
                return jsonify({"success": False, "error": "Sector does not exist."}), 400
            if conn.execute("SELECT 1 FROM shelters WHERE name = ?", (name,)).fetchone():
                return jsonify({"success": False, "error": "Shelter name already exists."}), 409
            conn.execute(
                "INSERT INTO shelters (name, kind, location, capacity, occupied, contact_phone, status, updated_at) VALUES (?, ?, ?, ?, 0, ?, 'Open', ?)",
                (name, kind, loc, cap, phone, now),
            )
            log_audit(conn, uname or "admin", "admin", "ADD_SHELTER", name, f"{kind} @ {loc} cap={cap}", _client_ip())
        return jsonify({"success": True, "message": f"Added facility '{name}'."}), 201

    @app.route("/api/admin/responders", methods=["POST"])
    @role_required("admin")
    def add_responder():
        d = request.get_json(silent=True) or {}
        rid = str(d.get("id", "")).strip()
        rname = str(d.get("name", "")).strip()[:80]
        grp = str(d.get("skill_group", "")).strip()
        loc = str(d.get("location", "")).strip()
        pw = str(d.get("password", ""))
        if not re.match(r"^[A-Za-z0-9_.-]{2,24}$", rid) or len(pw) < 4 or not rname:
            return jsonify({"success": False, "error": "Enter valid ID, name, and password (>= 4 chars)."}), 400
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            if not conn.execute("SELECT 1 FROM skill_groups WHERE name = ?", (grp,)).fetchone():
                return jsonify({"success": False, "error": "Select a valid skill group."}), 400
            if not conn.execute("SELECT 1 FROM locations WHERE name = ?", (loc,)).fetchone():
                return jsonify({"success": False, "error": "Select a valid base sector."}), 400
            if conn.execute("SELECT 1 FROM users WHERE username = ?", (rid,)).fetchone() or conn.execute("SELECT 1 FROM volunteers WHERE id = ?", (rid,)).fetchone():
                return jsonify({"success": False, "error": "Responder ID already exists."}), 409
            conn.execute("INSERT INTO users (username, password_hash, role, full_name, phone, created_at) VALUES (?, ?, 'volunteer', ?, '', ?)", (rid, generate_password_hash(pw), rname, now))
            conn.execute("INSERT INTO volunteers (id, name, skill_group, location, is_available, mission_stage) VALUES (?, ?, ?, ?, 1, 'Standby')", (rid, rname, grp, loc))
            log_audit(conn, uname or "admin", "admin", "ADD_RESPONDER", rid, f"{rname} ({grp}) @ {loc}", _client_ip())
        return jsonify({"success": True, "message": f"Added responder {rid} ({grp})."}), 201

    # ---- Audit Log, CSV Export & Live Introspected System Design ----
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
            log_audit(conn, uname or "admin", "admin", "EXPORT_SITREP_CSV", f"{len(rows)} rows", "Downloaded CSV report", _client_ip())
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["Tracking Code", "Type", "Sector", "Severity", "Emergency", "People Affected", "Photo Proofs", "Status", "SLA (min)", "SLA Breached", "Assigned", "Reported By", "Created At", "Resolved At", "Notes / Rejection Reason"])
        for x in rows:
            writer.writerow([
                _csv_safe(x["tracking_code"]), _csv_safe(x["type"]), _csv_safe(x["location"]),
                x["severity"], "YES" if x["is_emergency"] else "NO", x["people_affected"],
                len(x.get("evidence", [])), _csv_safe(x["status"]), x["sla_minutes"],
                "YES" if x["sla_breached"] else "NO", _csv_safe(", ".join(x.get("assigned_volunteers", []))),
                _csv_safe(x["reported_by"]), _csv_safe(x["timestamp"]), _csv_safe(x.get("resolved_at") or ""),
                _csv_safe(x.get("rejection_reason") or x.get("closure_notes") or ""),
            ])
        csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
        fname = f"SitRep_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
        return Response(csv_bytes, mimetype="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{fname}"'})

    @app.route("/api/admin/system-design")
    @role_required("admin")
    def system_design():
        with get_db() as conn:
            tables = list_tables_metadata(conn)
            s = get_app_settings(conn)
            graph = load_graph_from_db(conn)
        return jsonify({
            "db_path": Settings.DB_PATH.name,
            "db_engine": "SQLite 3 (WAL mode, Foreign Keys enforced, parameterized SQL)",
            "graph_stats": {"sectors": len(graph.get_all_nodes()), "roads": len(graph.get_unique_edges())},
            "tables": tables,
            "sla_rules": {
                "critical_min": get_setting_int(s, "sla_critical_min", 15),
                "high_min": get_setting_int(s, "sla_high_min", 30),
                "standard_min": get_setting_int(s, "sla_standard_min", 60),
                "require_photo_proof": get_setting_bool(s, "require_photo_proof", False),
                "max_upload_mb": Settings.MAX_UPLOAD_MB,
            },
            "security_controls": [
                "Werkzeug salted PBKDF2 password hashing",
                "HttpOnly + SameSite=Lax server sessions",
                "Strict per-endpoint RBAC (@role_required)",
                f"Login brute-force throttling ({Settings.LOGIN_RATE_LIMIT_MAX} failures / {int(Settings.LOGIN_RATE_LIMIT_WINDOW_S)}s -> HTTP 429)",
                "Image magic-byte verification (JPEG/PNG/WEBP), UUID storage & SHA-256 chain-of-custody",
                "RBAC-gated evidence streaming with CSP sandbox & nosniff",
                "Anti-hoax rejection workflow with mandatory reason & audit trail",
                "CSP, X-Frame-Options: DENY, X-Content-Type-Options: nosniff, CSV formula guard",
            ],
            "algorithms": [
                {"name": "Max-Heap Priority Queue", "complexity": "O(log n) push/pop", "purpose": "Incident triage ordering"},
                {"name": "Dijkstra Shortest Path", "complexity": "O((V+E) log V)", "purpose": "Safe responder & shelter routing"},
                {"name": "A* Search (Haversine)", "complexity": "O((V+E) log V) pruned", "purpose": "Admissible heuristic route comparison"},
                {"name": "Kruskal MST + Union-Find", "complexity": "O(E log E)", "purpose": "Minimum backbone network & connectivity"},
                {"name": "Tarjan Bridge Finding", "complexity": "O(V+E)", "purpose": "Critical single-point-of-failure corridors"},
                {"name": "0/1 Knapsack DP vs Greedy", "complexity": "O(n × W)", "purpose": "DB-driven responder & relief budget allocation"},
            ],
        })

    # ---- DAA Optimization Lab Endpoints (Admin Only, 100% DB-Driven!) ----
    @app.route("/api/compare-routing", methods=["POST"])
    @role_required("admin")
    def compare_routing():
        d = request.get_json(silent=True) or {}
        src, dst = str(d.get("from", "")).strip(), str(d.get("to", "")).strip()
        with get_db() as conn:
            graph = load_graph_from_db(conn)
            speed = get_setting_float(get_app_settings(conn), "emergency_speed_kmh", 35.0)
            blocked = get_blocked_edges(conn)
        return jsonify(compare_dijkstra_vs_astar(graph, src, dst, blocked_edges=blocked, speed_kmh=speed))

    @app.route("/api/optimize", methods=["POST"])
    @role_required("admin")
    def optimize():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "Valid disaster_id required."}), 400
        with get_db() as conn:
            dis = conn.execute("SELECT type, location, supplies_needed FROM disasters WHERE id = ?", (did,)).fetchone()
            if not dis:
                return jsonify({"error": "Incident not found."}), 404
            settings = get_app_settings(conn)
            cats = get_disaster_categories(conn, active_only=False)
            skills = get_skill_groups(conn)
            supplies_cat = get_supply_catalog(conn)
            vols = [serialize_volunteer(r) for r in conn.execute("SELECT * FROM volunteers WHERE is_available = 1").fetchall()]
        cat = cats.get(dis["type"], {"default_budget": 10, "preferred_skills": set()})
        budget = int(d["budget"]) if d.get("budget") not in (None, "", 0) else cat["default_budget"]
        ks = knapsack_optimize(vols, skill_profiles=skills, preferred_skills=cat["preferred_skills"], budget=budget)
        sup_items = [s.strip() for s in (dis["supplies_needed"] or "").split(",") if s.strip()]
        cap = get_setting_int(settings, "supply_truck_capacity", 20)
        sup_res = get_supplies_allocation(sup_items, supplies_cat, capacity=cap) if sup_items else None
        return jsonify({"disaster_id": did, "disaster_type": dis["type"], "disaster_location": dis["location"], "knapsack": ks, "supplies": sup_res})

    @app.route("/api/mst", methods=["GET", "POST"])
    @role_required("admin")
    def mst():
        with get_db() as conn:
            graph = load_graph_from_db(conn)
            blocked = get_blocked_edges(conn)
        return jsonify(kruskal_mst(graph, blocked))

    @app.route("/api/connectivity", methods=["GET", "POST"])
    @role_required("admin")
    def connectivity():
        with get_db() as conn:
            graph = load_graph_from_db(conn)
            blocked = get_blocked_edges(conn)
        _, report = build_connectivity_map(graph, blocked)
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
            graph = load_graph_from_db(conn)
            v = conn.execute("SELECT location FROM volunteers WHERE id = ?", (vid,)).fetchone()
            dis = conn.execute("SELECT location FROM disasters WHERE id = ?", (did,)).fetchone()
            blocked = get_blocked_edges(conn)
        if not v or not dis:
            return jsonify({"error": "Responder or incident not found."}), 404
        return jsonify(check_pair_connectivity(graph, v["location"], dis["location"], blocked))

    return app


app = create_app()

if __name__ == "__main__":
    print(f"\n  ResQFlow 4.0 running -> http://{Settings.FLASK_HOST}:{Settings.FLASK_PORT}\n")
    app.run(host=Settings.FLASK_HOST, port=Settings.FLASK_PORT, debug=Settings.FLASK_DEBUG, threaded=True)
