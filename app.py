"""ResQFlow — District Emergency Operations Center Backend (Production Edition).

Zero hardcoded passwords, zero academic jargon, real Dehradun street-geometry routing,
verified photo evidence with SHA-256 integrity, strict 3-role RBAC, and first-run admin setup.
"""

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
    has_admin_account,
    init_db,
    log_audit,
    make_tracking_code,
    serialize_alert,
    serialize_disaster,
    serialize_evidence,
    serialize_shelter,
    serialize_volunteer,
)
from dijkstra_engine import find_shortest_path, rank_volunteers_by_distance
from evidence import delete_evidence_files, safe_resolve_evidence_path, validate_and_store_image
from graph_engine import CityGraph, load_graph_from_db
from optimisation_engine import get_supplies_allocation, knapsack_optimize
from priority_engine import DisasterPriorityQueue
from unionfind_engine import build_connectivity_map, kruskal_mst

_rate_lock = threading.Lock()
_failed_logins: dict[str, deque[float]] = defaultdict(deque)
_action_hits: dict[str, deque[float]] = defaultdict(deque)


def _check_action_limit(bucket: str, limit: int = 10, window_s: float = 60.0) -> int:
    now = time.time()
    with _rate_lock:
        q = _action_hits[bucket]
        while q and now - q[0] > window_s:
            q.popleft()
        if len(q) >= limit:
            return max(1, int(window_s - (now - q[0])))
        q.append(now)
    return 0

EDITABLE_SETTINGS_KEYS = {
    "app_name", "region_name", "office_address", "tracking_prefix",
    "emergency_speed_kmh", "skill_match_boost_km",
    "helpline_emergency", "helpline_deoc", "helpline_deoc_landline",
    "helpline_ambulance", "helpline_fire", "helpline_usdma",
    "sla_critical_min", "sla_high_min", "sla_standard_min",
    "require_photo_proof", "max_evidence_per_report",
    "supply_truck_capacity", "default_map_zoom",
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


def _rank_facilities_from(
    graph: CityGraph,
    origin: str,
    facilities: list[dict[str, Any]],
    blocked: list[tuple[str, str]],
    speed_kmh: float,
) -> list[dict[str, Any]]:
    if origin not in graph.adjacency:
        return facilities
    enriched: list[dict[str, Any]] = []
    for sh in facilities:
        item = dict(sh)
        rt = find_shortest_path(graph, origin, sh["location"], blocked_edges=blocked, speed_kmh=speed_kmh)
        if rt.get("error"):
            item.update({"distance_km": None, "eta_minutes": None, "route_path": [], "directions": []})
        else:
            item.update({
                "distance_km": rt["distance_km"],
                "eta_minutes": rt["eta_minutes"],
                "route_path": rt["path"],
                "directions": rt["directions"],
            })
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
        raise ValueError(f"You can attach at most {max_count} photo(s) per upload.")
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
        return jsonify({"success": False, "error": f"Photo exceeds max size of {Settings.MAX_UPLOAD_MB} MB."}), 413

    def current_user() -> tuple[str | None, str | None]:
        return session.get("username"), session.get("role")

    def login_required(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not session.get("username"):
                return jsonify({"error": "Please sign in to continue."}), 401
            return fn(*args, **kwargs)
        return wrapper

    def role_required(*roles: str):
        def decorator(fn):
            @wraps(fn)
            def wrapper(*args, **kwargs):
                uname, role = current_user()
                if not uname:
                    return jsonify({"error": "Please sign in to continue."}), 401
                if role not in roles:
                    return jsonify({"error": "You do not have permission for this action."}), 403
                return fn(*args, **kwargs)
            return wrapper
        return decorator

    @app.route("/")
    def index():
        return send_from_directory(str(Settings.FRONTEND_DIR), "index.html")

    # ---- Public Runtime Configuration ----
    @app.route("/api/config")
    def public_config():
        with get_db() as conn:
            s = get_app_settings(conn)
            needs_setup = not has_admin_account(conn)
        return jsonify({
            "app_name": s.get("app_name", "Dehradun DEOC"),
            "region_name": s.get("region_name", "Dehradun District, Uttarakhand"),
            "office_address": s.get("office_address", ""),
            "needs_setup": needs_setup,
            "helplines": {
                "emergency": s.get("helpline_emergency", "112"),
                "deoc": s.get("helpline_deoc", "1077"),
                "deoc_landline": s.get("helpline_deoc_landline", ""),
                "ambulance": s.get("helpline_ambulance", "108"),
                "fire": s.get("helpline_fire", "101"),
                "usdma": s.get("helpline_usdma", ""),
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
            },
            "min_password_len": Settings.MIN_PASSWORD_LEN,
            "default_map_zoom": get_setting_int(s, "default_map_zoom", 12),
        })

    @app.route("/api/health")
    def health():
        with get_db() as conn:
            return jsonify({"ok": True, "needs_setup": not has_admin_account(conn)})

    # ---- One-Time Initial Administrator Setup (permanently locks after first admin!) ----
    @app.route("/api/setup", methods=["POST"])
    def initial_setup():
        d = request.get_json(silent=True) or {}
        u = str(d.get("username", "")).strip()
        full_name = str(d.get("full_name", "")).strip()[:80]
        phone = str(d.get("phone", "")).strip()[:20]
        p = str(d.get("password", ""))
        confirm = str(d.get("confirm_password", p))
        if not re.match(r"^[A-Za-z0-9_.-]{3,32}$", u):
            return jsonify({"success": False, "message": "Username must be 3–32 letters, numbers, dots, underscores, or hyphens."}), 400
        if len(full_name) < 2:
            return jsonify({"success": False, "message": "Enter the officer's full name."}), 400
        if len(p) < Settings.MIN_PASSWORD_LEN:
            return jsonify({"success": False, "message": f"Password must be at least {Settings.MIN_PASSWORD_LEN} characters."}), 400
        if p != confirm:
            return jsonify({"success": False, "message": "Passwords do not match."}), 400
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with get_db(commit=True) as conn:
            if has_admin_account(conn):
                return jsonify({"success": False, "message": "System is already initialized. Please sign in."}), 403
            conn.execute(
                "INSERT INTO users (username, password_hash, role, full_name, phone, created_at, last_login_at) VALUES (?, ?, 'admin', ?, ?, ?, ?)",
                (u, generate_password_hash(p), full_name, phone, now, now),
            )
            log_audit(conn, u, "admin", "System Initialized", u, "Created primary administrator account", _client_ip())
        session.clear()
        session["username"] = u
        session["role"] = "admin"
        return jsonify({"success": True, "username": u, "role": "admin", "full_name": full_name}), 201

    # ---- Authentication ----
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
            return jsonify({"success": False, "message": "Enter both username and password."}), 400

        rate_key = f"{_client_ip()}::{u.lower()}"
        wait_s = _check_rate_limit(rate_key)
        if wait_s > 0:
            return jsonify({"success": False, "message": f"Too many failed attempts. Wait {wait_s} seconds and try again."}), 429

        with get_db(commit=True) as conn:
            row = conn.execute("SELECT username, password_hash, role, full_name FROM users WHERE username = ?", (u,)).fetchone()
            if not row or not check_password_hash(row["password_hash"], p):
                _record_login_failure(rate_key)
                log_audit(conn, u or "unknown", "anonymous", "Sign-in Failed", u, "Incorrect username or password", _client_ip())
                return jsonify({"success": False, "message": "Incorrect username or password."}), 401

            actual_role = row["role"]
            role_labels = {"user": "Citizen", "volunteer": "Field Unit", "admin": "Operations Officer"}
            if expected_role in role_labels and actual_role != expected_role:
                return jsonify({
                    "success": False,
                    "message": f"This account belongs to {role_labels[actual_role]}. Please select the {role_labels[actual_role]} tab.",
                }), 403

            _clear_login_failures(rate_key)
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.execute("UPDATE users SET last_login_at = ? WHERE username = ?", (now, row["username"]))
            log_audit(conn, row["username"], actual_role, "Signed In", row["username"], f"Role: {role_labels[actual_role]}", _client_ip())

        session.clear()
        session["username"] = row["username"]
        session["role"] = actual_role
        return jsonify({"success": True, "username": row["username"], "role": actual_role, "full_name": row["full_name"] or row["username"]})

    @app.route("/api/register", methods=["POST"])
    def register():
        wait_s = _check_action_limit(f"reg::{_client_ip()}", limit=10, window_s=60.0)
        if wait_s > 0:
            return jsonify({"success": False, "message": f"Too many registration attempts. Please wait {wait_s}s."}), 429
        d = request.get_json(silent=True) or {}
        u = str(d.get("username", "")).strip()
        p = str(d.get("password", ""))
        full_name = str(d.get("full_name", "")).strip()[:80]
        phone = str(d.get("phone", "")).strip()[:20]
        if not re.match(r"^[A-Za-z0-9_.-]{3,32}$", u):
            return jsonify({"success": False, "message": "Username must be 3–32 letters, numbers, dots, underscores, or hyphens."}), 400
        if len(full_name) < 2:
            return jsonify({"success": False, "message": "Enter your full name."}), 400
        if len(p) < Settings.MIN_PASSWORD_LEN:
            return jsonify({"success": False, "message": f"Password must be at least {Settings.MIN_PASSWORD_LEN} characters."}), 400
        if phone and not re.match(r"^[0-9+\-\s]{7,20}$", phone):
            return jsonify({"success": False, "message": "Enter a valid phone number or leave blank."}), 400
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with get_db(commit=True) as conn:
            if conn.execute("SELECT 1 FROM users WHERE username = ?", (u,)).fetchone():
                return jsonify({"success": False, "message": "That username is already registered."}), 409
            conn.execute(
                "INSERT INTO users (username, password_hash, role, full_name, phone, created_at, last_login_at) VALUES (?, ?, 'user', ?, ?, ?, ?)",
                (u, generate_password_hash(p), full_name, phone, now, now),
            )
            log_audit(conn, u, "user", "Citizen Registered", u, full_name, _client_ip())
        session.clear()
        session["username"] = u
        session["role"] = "user"
        return jsonify({"success": True, "username": u, "role": "user", "full_name": full_name}), 201

    @app.route("/api/logout", methods=["POST"])
    def logout():
        uname, role = current_user()
        if uname:
            with get_db(commit=True) as conn:
                log_audit(conn, uname, role or "user", "Signed Out", uname, "", _client_ip())
        session.clear()
        return jsonify({"success": True})

    # ---- Shared Portal Metadata ----
    @app.route("/api/portal-meta")
    @login_required
    def portal_meta():
        with get_db() as conn:
            locs = get_locations(conn)
            cats = list(get_disaster_categories(conn).keys())
            supplies = list(get_supply_catalog(conn).keys())
            alerts = [
                serialize_alert(r)
                for r in conn.execute("SELECT * FROM public_alerts WHERE is_active = 1 ORDER BY CASE severity WHEN 'Critical' THEN 0 WHEN 'Warning' THEN 1 ELSE 2 END, id DESC").fetchall()
            ]
            blocked = get_blocked_edge_details(conn)
        return jsonify({
            "locations": [l["name"] for l in locs],
            "location_details": locs,
            "disaster_types": cats,
            "supply_names": supplies,
            "alerts": alerts,
            "blocked_roads": blocked,
        })

    @app.route("/api/shelters")
    @login_required
    def list_shelters():
        origin = request.args.get("origin", "").strip()
        with get_db() as conn:
            speed = get_setting_float(get_app_settings(conn), "emergency_speed_kmh", 35.0)
            graph = load_graph_from_db(conn)
            facilities = [serialize_shelter(r) for r in conn.execute("SELECT * FROM shelters ORDER BY kind, name").fetchall()]
            blocked = get_blocked_edges(conn)
        if origin:
            facilities = _rank_facilities_from(graph, origin, facilities, blocked, speed)
        return jsonify(facilities)

    @app.route("/api/alerts")
    @login_required
    def list_alerts():
        _, role = current_user()
        include_all = role == "admin" and request.args.get("all") == "1"
        with get_db() as conn:
            sql = "SELECT * FROM public_alerts ORDER BY is_active DESC, id DESC" if include_all else "SELECT * FROM public_alerts WHERE is_active = 1 ORDER BY CASE severity WHEN 'Critical' THEN 0 WHEN 'Warning' THEN 1 ELSE 2 END, id DESC"
            rows = conn.execute(sql).fetchall()
        return jsonify([serialize_alert(r) for r in rows])

    # ---- Incidents (Strictly Role-Scoped + Photo Proof) ----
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
        wait_s = _check_action_limit(f"rep::{_client_ip()}::{session.get('username', '')}", limit=10, window_s=60.0)
        if wait_s > 0:
            return jsonify({"success": False, "error": f"Rate limit reached. Please wait {wait_s}s before filing another report."}), 429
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
            return jsonify({"success": False, "error": "Severity, affected persons, and units required must be whole numbers."}), 400
        if len(desc) < 5:
            return jsonify({"success": False, "error": "Provide a clear description of the emergency (at least 5 characters)."}), 400

        uname, role = current_user()
        now_dt = datetime.now()
        now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")

        with get_db(commit=True) as conn:
            settings = get_app_settings(conn)
            locs = {r["name"] for r in get_locations(conn)}
            cats = get_disaster_categories(conn)
            if loc not in locs:
                return jsonify({"success": False, "error": "Select a valid Dehradun area."}), 400
            if dtype not in cats:
                return jsonify({"success": False, "error": "Select a valid emergency category."}), 400
            if role == "user" and get_setting_bool(settings, "require_photo_proof", False) and not valid_files:
                return jsonify({"success": False, "error": "Please attach at least one scene photo (JPEG, PNG, or WEBP)."}), 400

            sla = compute_sla_minutes(settings, sev, raw_emg, cats[dtype]["default_sla_min"])
            cur = conn.execute(
                """
                INSERT INTO disasters (
                    type, severity, is_emergency, people_affected, volunteers_needed,
                    supplies_needed, description, reported_by, location, status,
                    sla_minutes, created_at, created_epoch
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending', ?, ?, ?)
                """,
                (dtype, sev, 1 if raw_emg else 0, people, vn, str(data.get("supplies_needed", "")).strip()[:300], desc, uname, loc, sla, now_str, now_dt.timestamp()),
            )
            did = int(cur.lastrowid)
            tcode = make_tracking_code(settings, did, now_dt.year)
            conn.execute("UPDATE disasters SET tracking_code = ? WHERE id = ?", (tcode, did))

            max_ev = get_setting_int(settings, "max_evidence_per_report", 3)
            try:
                ev_records, _ = _store_uploaded_evidence(
                    conn, disaster_id=did, files=valid_files, uploaded_by=uname or "", uploader_role=role or "user",
                    evidence_kind="report_proof", caption=str(data.get("evidence_caption", "Report photo"))[:200], max_count=max_ev,
                )
            except ValueError as exc:
                conn.rollback()
                return jsonify({"success": False, "error": str(exc)}), 400

            note = f"Report registered ({len(ev_records)} photo(s) attached)." if ev_records else "Report registered without photo attachment."
            add_timeline(conn, did, "Pending", uname or "", role or "user", note)
            log_audit(conn, uname or "", role or "user", "Incident Reported", tcode, f"{dtype} at {loc} (Priority {sev}/10, Photos: {len(ev_records)})", _client_ip())

        return jsonify({
            "success": True,
            "disaster_id": did,
            "tracking_code": tcode,
            "sla_minutes": sla,
            "evidence_count": len(ev_records),
            "message": f"Emergency report filed. Case Reference: {tcode} (Target response: {sla} min).",
        }), 201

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
                return jsonify({"success": False, "error": "Permission denied."}), 403
            if role == "volunteer":
                if not conn.execute("SELECT 1 FROM disaster_assignments WHERE disaster_id = ? AND volunteer_id = ?", (did, uname)).fetchone():
                    return jsonify({"success": False, "error": "You can only upload photos for your assigned mission."}), 403
            kind = "report_proof" if role == "user" else ("scene_proof" if role == "volunteer" else "closure_proof")
            max_ev = get_setting_int(get_app_settings(conn), "max_evidence_per_report", 3)
            try:
                ev_records, _ = _store_uploaded_evidence(
                    conn, disaster_id=did, files=files, uploaded_by=uname or "", uploader_role=role or "user",
                    evidence_kind=kind, caption=str(request.form.get("caption", "")).strip()[:200], max_count=max_ev,
                )
            except ValueError as exc:
                return jsonify({"success": False, "error": str(exc)}), 400
            log_audit(conn, uname or "", role or "user", "Photo Uploaded", drow["tracking_code"] or str(did), f"Added {len(ev_records)} photo(s)", _client_ip())
        return jsonify({"success": True, "evidence": ev_records, "message": f"Uploaded {len(ev_records)} photo(s)."}), 201

    @app.route("/api/evidence/<int:eid>")
    @login_required
    def get_evidence_file(eid: int):
        uname, role = current_user()
        with get_db() as conn:
            row = conn.execute(
                "SELECT e.stored_filename, e.mime_type, e.disaster_id, d.reported_by FROM incident_evidence e JOIN disasters d ON d.id = e.disaster_id WHERE e.id = ?",
                (eid,),
            ).fetchone()
            if not row:
                return jsonify({"error": "Photo not found."}), 404
            if role == "user" and row["reported_by"] != uname:
                return jsonify({"error": "Permission denied."}), 403
            if role == "volunteer":
                if not conn.execute("SELECT 1 FROM disaster_assignments WHERE disaster_id = ? AND volunteer_id = ?", (row["disaster_id"], uname)).fetchone():
                    return jsonify({"error": "Permission denied."}), 403

        fpath = safe_resolve_evidence_path(Settings.UPLOAD_DIR, row["stored_filename"])
        if not fpath:
            return jsonify({"error": "Photo file unavailable."}), 404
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
            return jsonify({"success": False, "error": "Invalid incident reference."}), 400
        uname, role = current_user()
        with get_db(commit=True) as conn:
            row = conn.execute("SELECT tracking_code, reported_by, status FROM disasters WHERE id = ?", (did,)).fetchone()
            if not row:
                return jsonify({"success": False, "error": "Incident not found."}), 404
            if role != "admin" and row["reported_by"] != uname:
                return jsonify({"success": False, "error": "You can only cancel your own report."}), 403
            if role != "admin" and row["status"] != "Pending":
                return jsonify({"success": False, "error": "Reports cannot be cancelled after review or dispatch."}), 409
            ev_files = [r[0] for r in conn.execute("SELECT stored_filename FROM incident_evidence WHERE disaster_id = ?", (did,)).fetchall()]
            tcode = row["tracking_code"] or str(did)
            conn.execute("UPDATE volunteers SET is_available = 1, assigned_to = NULL, mission_stage = 'Standby', admin_message = NULL WHERE assigned_to = ?", (did,))
            conn.execute("DELETE FROM disasters WHERE id = ?", (did,))
            log_audit(conn, uname or "", role or "user", "Incident Removed", tcode, "", _client_ip())
        delete_evidence_files(Settings.UPLOAD_DIR, ev_files)
        return jsonify({"success": True, "message": f"Case {tcode} removed."})

    # ---- Field Unit Console ----
    @app.route("/api/volunteer-mission")
    @role_required("volunteer", "admin")
    def vol_mission():
        uname, role = current_user()
        requested = request.args.get("volunteer_id", "").strip()
        vid = requested if (role == "admin" and requested) else uname
        with get_db() as conn:
            vrow = conn.execute("SELECT * FROM volunteers WHERE id = ?", (vid,)).fetchone()
            if not vrow:
                return jsonify({"error": "Unit profile not found."}), 404
            speed = get_setting_float(get_app_settings(conn), "emergency_speed_kmh", 35.0)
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
                    out["recommended_route"] = find_shortest_path(graph, vrow["location"], dd["location"], blocked_edges=blocked, speed_kmh=speed)
                    facilities = [serialize_shelter(r) for r in conn.execute("SELECT * FROM shelters WHERE status = 'Open'").fetchall()]
                    out["nearest_shelters"] = _rank_facilities_from(graph, dd["location"], facilities, blocked, speed)[:3]
                else:
                    out.update({"disaster_details": None, "team_members": [], "recommended_route": None, "nearest_shelters": []})
            else:
                out.update({"disaster_details": None, "team_members": [], "recommended_route": None, "nearest_shelters": []})
        return jsonify(out)

    @app.route("/api/volunteer-stage", methods=["POST"])
    @role_required("volunteer", "admin")
    def vol_stage():
        d = request.get_json(silent=True) or {}
        stage = str(d.get("stage", "")).strip()
        if stage not in ("EnRoute", "OnScene", "Stabilized"):
            return jsonify({"success": False, "error": "Invalid mission status."}), 400
        uname, role = current_user()
        vid = str(d.get("volunteer_id", "")).strip() if role == "admin" else uname
        with get_db(commit=True) as conn:
            vrow = conn.execute("SELECT assigned_to FROM volunteers WHERE id = ?", (vid,)).fetchone()
            if not vrow or not vrow["assigned_to"]:
                return jsonify({"success": False, "error": "No active mission assigned."}), 409
            did = int(vrow["assigned_to"])
            conn.execute("UPDATE volunteers SET mission_stage = ? WHERE id = ?", (stage, vid))
            drow = conn.execute("SELECT tracking_code, status FROM disasters WHERE id = ?", (did,)).fetchone()
            if stage == "OnScene" and drow and drow["status"] in ("Pending", "Verified", "InProgress"):
                conn.execute("UPDATE disasters SET status = 'OnScene' WHERE id = ?", (did,))
            add_timeline(conn, did, stage, vid or "", role or "volunteer", f"{vid} marked status: {stage}.")
            log_audit(conn, uname or "", role or "volunteer", "Mission Status Updated", drow["tracking_code"] if drow else str(did), f"{vid} -> {stage}", _client_ip())
        return jsonify({"success": True, "stage": stage, "message": f"Status updated to {stage}."})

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
                return jsonify({"success": False, "error": "Select a valid area."}), 400
            if conn.execute("UPDATE volunteers SET location = ?, gps_lat = ?, gps_lon = ?, gps_updated_at = ? WHERE id = ?", (loc, row["lat"], row["lon"], now, vid)).rowcount == 0:
                return jsonify({"success": False, "error": "Unit not found."}), 404
            log_audit(conn, uname or "", role or "volunteer", "Location Updated", vid or "", f"Checked in at {loc}", _client_ip())
        return jsonify({"success": True, "location": loc, "message": f"Current area updated to {loc}."})

    @app.route("/api/volunteer-gps", methods=["POST"])
    @role_required("volunteer", "admin")
    def vol_gps():
        d = request.get_json(silent=True) or {}
        try:
            lat, lon = float(d["lat"]), float(d["lon"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Valid latitude and longitude required."}), 400
        if not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
            return jsonify({"success": False, "error": "GPS coordinates out of range."}), 400
        uname, role = current_user()
        vid = str(d.get("volunteer_id", "")).strip() if role == "admin" else uname
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with get_db(commit=True) as conn:
            if conn.execute("UPDATE volunteers SET gps_lat = ?, gps_lon = ?, gps_updated_at = ? WHERE id = ?", (round(lat, 6), round(lon, 6), now, vid)).rowcount == 0:
                return jsonify({"success": False, "error": "Unit not found."}), 404
            log_audit(conn, uname or "", role or "volunteer", "Live GPS Updated", vid or "", f"{lat:.5f}, {lon:.5f}", _client_ip())
        return jsonify({"success": True, "gps": {"lat": round(lat, 6), "lon": round(lon, 6), "timestamp": now}, "message": "Live GPS position shared with control room."})

    @app.route("/api/volunteer-update", methods=["POST"])
    @role_required("volunteer", "admin")
    def vol_update():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Invalid incident reference."}), 400
        desc = str(d.get("description", "")).strip()[:500]
        prio = str(d.get("priority", "Normal"))
        if prio not in ("Normal", "Crisis", "Casualty"):
            prio = "Normal"
        if not desc:
            return jsonify({"success": False, "error": "Enter field report details."}), 400
        uname, role = current_user()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with get_db(commit=True) as conn:
            drow = conn.execute("SELECT tracking_code FROM disasters WHERE id = ?", (did,)).fetchone()
            if not drow:
                return jsonify({"success": False, "error": "Incident not found."}), 404
            if role == "volunteer":
                if not conn.execute("SELECT 1 FROM disaster_assignments WHERE disaster_id = ? AND volunteer_id = ?", (did, uname)).fetchone():
                    return jsonify({"success": False, "error": "Permission denied."}), 403
            conn.execute("INSERT INTO volunteer_updates (disaster_id, volunteer_id, priority, description, created_at) VALUES (?, ?, ?, ?, ?)", (did, uname, prio, desc, now))
            log_audit(conn, uname or "", role or "volunteer", "Field Update Logged", drow["tracking_code"] or str(did), f"[{prio}] {desc[:120]}", _client_ip())
        return jsonify({"success": True, "message": "Field update recorded."})

    # ---- Operations Officer (Admin) Console ----
    @app.route("/api/map-data")
    @role_required("admin")
    def map_data():
        with get_db() as conn:
            graph = load_graph_from_db(conn)
            blocked = get_blocked_edges(conn)
            settings = get_app_settings(conn)
            cats = list(get_disaster_categories(conn).keys())
            skills = list(get_skill_groups(conn).keys())
            speed = get_setting_float(settings, "emergency_speed_kmh", 35.0)
            dis_by_id: dict[int, dict[str, Any]] = {}
            disasters = []
            for r in conn.execute("SELECT * FROM disasters WHERE status NOT IN ('Resolved', 'Rejected')").fetchall():
                item = serialize_disaster(r, conn, include_internal=True)
                c = graph.get_coordinates(item["location"])
                if c:
                    item["lat"], item["lon"] = c["lat"], c["lon"]
                    disasters.append(item)
                    dis_by_id[item["id"]] = item
            volunteers = []
            for r in conn.execute("SELECT * FROM volunteers ORDER BY id").fetchall():
                item = serialize_volunteer(r, conn)
                if item["gps"]:
                    item["lat"], item["lon"] = item["gps"]["lat"], item["gps"]["lon"]
                    item["is_live_gps"] = True
                else:
                    c = graph.get_coordinates(item["location"])
                    if c:
                        item["lat"], item["lon"] = c["lat"], c["lon"]
                        item["is_live_gps"] = False
                if item.get("assigned_to") and item["assigned_to"] in dis_by_id:
                    tgt = dis_by_id[item["assigned_to"]]
                    rt = find_shortest_path(graph, item["location"], tgt["location"], blocked_edges=blocked, speed_kmh=speed)
                    item["active_route"] = {
                        "target_code": tgt["tracking_code"],
                        "target_area": tgt["location"],
                        "distance_km": rt.get("distance_km"),
                        "eta_minutes": rt.get("eta_minutes"),
                        "geometry": rt.get("geometry") or [],
                        "directions": rt.get("directions") or [],
                        "error": rt.get("error"),
                    }
                else:
                    item["active_route"] = None
                if "lat" in item:
                    volunteers.append(item)
            shelters = []
            for r in conn.execute("SELECT * FROM shelters ORDER BY kind, name").fetchall():
                item = serialize_shelter(r)
                if item["lat"] is None or item["lon"] is None:
                    c = graph.get_coordinates(item["location"])
                    if c:
                        item["lat"], item["lon"] = c["lat"], c["lon"]
                if item["lat"] is not None:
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
            vols = [serialize_volunteer(r) for r in conn.execute("SELECT * FROM volunteers").fetchall()]
            sh_rows = [serialize_shelter(r) for r in conn.execute("SELECT * FROM shelters ORDER BY kind, name").fetchall()]
            active_alerts = conn.execute("SELECT COUNT(*) FROM public_alerts WHERE is_active = 1").fetchone()[0]
            blocked_n = conn.execute("SELECT COUNT(*) FROM blocked_roads").fetchone()[0]
            blocked = get_blocked_edges(conn)
            ev_count = conn.execute("SELECT COUNT(*) FROM incident_evidence").fetchone()[0]
            recent_audit = [dict(r) for r in conn.execute("SELECT actor, actor_role, action, target, details, created_at FROM audit_logs ORDER BY id DESC LIMIT 10").fetchall()]

        active = [x for x in dis_all if x["status"] not in ("Resolved", "Rejected")]
        by_type: dict[str, int] = defaultdict(int)
        by_status: dict[str, int] = defaultdict(int)
        by_agency: dict[str, int] = defaultdict(int)
        for x in dis_all:
            by_type[x["type"]] += 1
            by_status[x["status"]] += 1
        for v in vols:
            if v["is_available"]:
                by_agency[v["agency_type"]] += 1
        total_cap = sum(s["capacity"] for s in sh_rows)
        total_occ = sum(s["occupied"] for s in sh_rows)

        return jsonify({
            "kpis": {
                "active_incidents": len(active),
                "pending_review": sum(1 for x in active if x["status"] == "Pending"),
                "overdue_sla": sum(1 for x in active if x["sla_breached"]),
                "photo_proofs": int(ev_count),
                "units_ready": sum(1 for v in vols if v["is_available"]),
                "units_total": len(vols),
                "beds_available": max(0, total_cap - total_occ),
                "beds_total": total_cap,
                "roads_closed": int(blocked_n),
                "active_alerts": int(active_alerts),
                "single_access_roads": len(graph.find_critical_roads(blocked)),
            },
            "by_type": dict(sorted(by_type.items())),
            "by_status": dict(sorted(by_status.items())),
            "by_agency": dict(sorted(by_agency.items())),
            "facilities_summary": [{"name": s["name"], "occupied": s["occupied"], "capacity": s["capacity"], "occupancy_pct": s["occupancy_pct"]} for s in sh_rows],
            "recent_audit": recent_audit,
        })

    @app.route("/api/verify", methods=["POST"])
    @role_required("admin")
    def verify_incident():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Invalid incident reference."}), 400
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            row = conn.execute("SELECT tracking_code, status FROM disasters WHERE id = ?", (did,)).fetchone()
            if not row or row["status"] != "Pending":
                return jsonify({"success": False, "error": "Incident is not awaiting verification."}), 409
            tcode = row["tracking_code"] or str(did)
            conn.execute("UPDATE disasters SET status = 'Verified', verified_by = ? WHERE id = ?", (uname, did))
            add_timeline(conn, did, "Verified", uname or "", "admin", "Verified by operations officer.")
            log_audit(conn, uname or "", "admin", "Incident Verified", tcode, "Approved for dispatch", _client_ip())
        return jsonify({"success": True, "message": f"Case {tcode} verified."})

    @app.route("/api/reject", methods=["POST"])
    @role_required("admin")
    def reject_incident():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Invalid incident reference."}), 400
        reason = str(d.get("reason", "")).strip()[:300]
        if len(reason) < 4:
            return jsonify({"success": False, "error": "Enter a brief reason for dismissing this report."}), 400
        uname, _ = current_user()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with get_db(commit=True) as conn:
            row = conn.execute("SELECT tracking_code, status FROM disasters WHERE id = ?", (did,)).fetchone()
            if not row or row["status"] in ("Resolved", "Rejected"):
                return jsonify({"success": False, "error": "Incident is already closed."}), 409
            tcode = row["tracking_code"] or str(did)
            conn.execute("UPDATE disasters SET status = 'Rejected', verified_by = ?, rejection_reason = ?, resolved_at = ? WHERE id = ?", (uname, reason, now, did))
            conn.execute("UPDATE volunteers SET is_available = 1, assigned_to = NULL, mission_stage = 'Standby', admin_message = NULL WHERE assigned_to = ?", (did,))
            conn.execute("DELETE FROM disaster_assignments WHERE disaster_id = ?", (did,))
            add_timeline(conn, did, "Rejected", uname or "", "admin", f"Dismissed: {reason}")
            log_audit(conn, uname or "", "admin", "Incident Dismissed", tcode, reason, _client_ip())
        return jsonify({"success": True, "message": f"Case {tcode} dismissed."})

    @app.route("/api/assign", methods=["POST"])
    @role_required("admin")
    def assign():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
            vid = str(d["volunteer_id"]).strip()
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Select an incident and response unit."}), 400
        msg = str(d.get("deployment_message", "Proceed along the recommended open route.")).strip()[:300]
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            dis = conn.execute("SELECT tracking_code, status, volunteers_needed FROM disasters WHERE id = ?", (did,)).fetchone()
            vol = conn.execute("SELECT is_available FROM volunteers WHERE id = ?", (vid,)).fetchone()
            if not dis or not vol:
                return jsonify({"success": False, "error": "Incident or unit not found."}), 404
            if dis["status"] in ("Resolved", "Rejected"):
                return jsonify({"success": False, "error": "Cannot assign units to a closed case."}), 409
            if not vol["is_available"]:
                return jsonify({"success": False, "error": f"{vid} is currently deployed."}), 409
            if conn.execute("SELECT COUNT(*) FROM disaster_assignments WHERE disaster_id = ?", (did,)).fetchone()[0] >= dis["volunteers_needed"]:
                return jsonify({"success": False, "error": "All requested unit slots are already filled."}), 409
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            tcode = dis["tracking_code"] or str(did)
            conn.execute("INSERT INTO disaster_assignments (disaster_id, volunteer_id, assigned_at) VALUES (?, ?, ?)", (did, vid, now))
            conn.execute("UPDATE volunteers SET is_available = 0, assigned_to = ?, mission_stage = 'EnRoute', admin_message = ? WHERE id = ?", (did, msg, vid))
            conn.execute("UPDATE disasters SET status = CASE WHEN status = 'OnScene' THEN 'OnScene' ELSE 'InProgress' END, verified_by = COALESCE(verified_by, ?) WHERE id = ?", (uname, did))
            add_timeline(conn, did, "InProgress", uname or "", "admin", f"Dispatched unit {vid}.")
            log_audit(conn, uname or "", "admin", "Unit Dispatched", tcode, f"Assigned {vid}", _client_ip())
        return jsonify({"success": True, "message": f"Dispatched {vid} to {tcode}."})

    @app.route("/api/auto-assign", methods=["POST"])
    @role_required("admin")
    def auto_assign_nearest():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Select an active incident."}), 400
        msg = str(d.get("deployment_message", "Dispatched as nearest qualified unit.")).strip()[:300]
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            dis = conn.execute("SELECT tracking_code, type, location, status, volunteers_needed FROM disasters WHERE id = ?", (did,)).fetchone()
            if not dis or dis["status"] in ("Resolved", "Rejected"):
                return jsonify({"success": False, "error": "Active incident not found."}), 404
            slots = int(dis["volunteers_needed"]) - conn.execute("SELECT COUNT(*) FROM disaster_assignments WHERE disaster_id = ?", (did,)).fetchone()[0]
            if slots <= 0:
                return jsonify({"success": False, "error": "All requested unit slots are already filled."}), 409
            settings = get_app_settings(conn)
            speed = get_setting_float(settings, "emergency_speed_kmh", 35.0)
            boost_km = get_setting_float(settings, "skill_match_boost_km", 3.0)
            preferred = get_disaster_categories(conn, active_only=False).get(dis["type"], {}).get("preferred_skills", set())
            graph = load_graph_from_db(conn)
            blocked = get_blocked_edges(conn)
            avail = conn.execute("SELECT id, skill_group, location FROM volunteers WHERE is_available = 1").fetchall()
            if not avail:
                return jsonify({"success": False, "error": "No field response units are currently registered or available. Add units under Units & Personnel."}), 409
            ranked = rank_volunteers_by_distance(graph, dis["location"], {r["id"]: r["location"] for r in avail}, blocked_edges=blocked, speed_kmh=speed)
            if not ranked:
                return jsonify({"success": False, "error": "No available unit has an open road route to this area."}), 409
            grp_map = {r["id"]: r["skill_group"] for r in avail}
            ranked.sort(key=lambda r: (float(r["distance_km"]) - (boost_km if grp_map.get(str(r["volunteer_id"])) in preferred else 0.0), float(r["distance_km"])))
            chosen = ranked[:slots]
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            tcode = dis["tracking_code"] or str(did)
            ids = []
            for c in chosen:
                vid = str(c["volunteer_id"])
                ids.append(vid)
                conn.execute("INSERT INTO disaster_assignments (disaster_id, volunteer_id, assigned_at) VALUES (?, ?, ?)", (did, vid, now))
                conn.execute("UPDATE volunteers SET is_available = 0, assigned_to = ?, mission_stage = 'EnRoute', admin_message = ? WHERE id = ?", (did, msg, vid))
            conn.execute("UPDATE disasters SET status = CASE WHEN status = 'OnScene' THEN 'OnScene' ELSE 'InProgress' END, verified_by = COALESCE(verified_by, ?) WHERE id = ?", (uname, did))
            add_timeline(conn, did, "InProgress", uname or "", "admin", f"Dispatched nearest qualified unit(s): {', '.join(ids)}.")
            log_audit(conn, uname or "", "admin", "Auto-Dispatched", tcode, f"Assigned {', '.join(ids)}", _client_ip())
        return jsonify({"success": True, "assigned": ids, "message": f"Dispatched {', '.join(ids)} to {tcode}."})

    @app.route("/api/unassign", methods=["POST"])
    @role_required("admin")
    def unassign():
        d = request.get_json(silent=True) or {}
        try:
            did, vid = int(d["disaster_id"]), str(d["volunteer_id"]).strip()
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Invalid request."}), 400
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
            add_timeline(conn, did, "Verified" if rem == 0 else "InProgress", uname or "", "admin", f"Recalled unit {vid}.")
            log_audit(conn, uname or "", "admin", "Unit Recalled", tcode, f"Released {vid}", _client_ip())
        return jsonify({"success": True, "message": f"Recalled {vid} to standby."})

    @app.route("/api/resolve", methods=["POST"])
    @role_required("admin")
    def resolve():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Select an active incident."}), 400
        notes = str(d.get("closure_notes", "Resolved and cleared.")).strip()[:400]
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            row = conn.execute("SELECT tracking_code, status FROM disasters WHERE id = ?", (did,)).fetchone()
            if not row or row["status"] in ("Resolved", "Rejected"):
                return jsonify({"success": False, "error": "Incident is already closed."}), 409
            tcode = row["tracking_code"] or str(did)
            conn.execute("UPDATE disasters SET status = 'Resolved', closure_notes = ?, resolved_at = ? WHERE id = ?", (notes, now, did))
            conn.execute("UPDATE volunteers SET is_available = 1, assigned_to = NULL, mission_stage = 'Standby', admin_message = NULL WHERE assigned_to = ?", (did,))
            conn.execute("DELETE FROM disaster_assignments WHERE disaster_id = ?", (did,))
            add_timeline(conn, did, "Resolved", uname or "", "admin", notes)
            log_audit(conn, uname or "", "admin", "Incident Resolved", tcode, notes, _client_ip())
        return jsonify({"success": True, "message": f"Case {tcode} marked resolved."})

    # ---- Plain-English Route, Resource & Network Planners (Zero Jargon!) ----
    @app.route("/api/dispatch-options", methods=["POST"])
    @role_required("admin")
    def dispatch_options():
        """Return all available rescue agencies ranked by real road distance/ETA with curved route geometry for visual dispatch support."""
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "Select an active incident."}), 400
        with get_db() as conn:
            dis = conn.execute("SELECT id, tracking_code, type, location, severity, is_emergency FROM disasters WHERE id = ?", (did,)).fetchone()
            if not dis:
                return jsonify({"error": "Incident not found."}), 404
            speed = get_setting_float(get_app_settings(conn), "emergency_speed_kmh", 35.0)
            preferred = get_disaster_categories(conn, active_only=False).get(dis["type"], {}).get("preferred_skills", set())
            graph = load_graph_from_db(conn)
            blocked = get_blocked_edges(conn)
            vols = [serialize_volunteer(r) for r in conn.execute("SELECT * FROM volunteers WHERE is_available = 1 ORDER BY id").fetchall()]
            options = []
            for v in vols:
                rt = find_shortest_path(graph, v["location"], dis["location"], blocked_edges=blocked, speed_kmh=speed)
                if rt.get("error"):
                    continue
                options.append({
                    "id": v["id"],
                    "name": v["name"],
                    "agency_type": v["agency_type"],
                    "specialty": v["group"],
                    "base_area": v["location"],
                    "address": v["address"],
                    "phone": v["phone"],
                    "specialty_match": v["group"] in preferred,
                    "distance_km": rt["distance_km"],
                    "eta_minutes": rt["eta_minutes"],
                    "geometry": rt["geometry"],
                    "directions": rt["directions"],
                })
            options.sort(key=lambda o: (0 if o["specialty_match"] else 1, float(o["eta_minutes"]), float(o["distance_km"])))
            inc_coords = graph.get_coordinates(dis["location"])
        return jsonify({
            "disaster_id": int(dis["id"]),
            "tracking_code": dis["tracking_code"],
            "incident_type": dis["type"],
            "incident_area": dis["location"],
            "incident_coords": inc_coords,
            "options": options,
        })

    @app.route("/api/plan-route", methods=["POST"])
    @role_required("admin")
    def plan_route():
        d = request.get_json(silent=True) or {}
        src, dst = str(d.get("from", "")).strip(), str(d.get("to", "")).strip()
        with get_db() as conn:
            graph = load_graph_from_db(conn)
            speed = get_setting_float(get_app_settings(conn), "emergency_speed_kmh", 35.0)
            blocked = get_blocked_edges(conn)
        return jsonify(find_shortest_path(graph, src, dst, blocked_edges=blocked, speed_kmh=speed))

    @app.route("/api/plan-resources", methods=["POST"])
    @role_required("admin")
    def plan_resources():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "Select an active incident."}), 400
        with get_db() as conn:
            dis = conn.execute("SELECT tracking_code, type, location, supplies_needed FROM disasters WHERE id = ?", (did,)).fetchone()
            if not dis:
                return jsonify({"error": "Incident not found."}), 404
            settings = get_app_settings(conn)
            cat = get_disaster_categories(conn, active_only=False).get(dis["type"], {"default_budget": 10, "preferred_skills": set()})
            skills = get_skill_groups(conn)
            supplies_cat = get_supply_catalog(conn)
            vols = [serialize_volunteer(r) for r in conn.execute("SELECT * FROM volunteers WHERE is_available = 1").fetchall()]
        budget = int(d["budget"]) if d.get("budget") not in (None, "", 0) else cat["default_budget"]
        res = knapsack_optimize(vols, skill_profiles=skills, preferred_skills=cat["preferred_skills"], budget=budget)
        sup_items = [s.strip() for s in (dis["supplies_needed"] or "").split(",") if s.strip()]
        cap = get_setting_int(settings, "supply_truck_capacity", 20)
        sup_res = get_supplies_allocation(sup_items, supplies_cat, capacity=cap) if sup_items else None
        return jsonify({
            "tracking_code": dis["tracking_code"],
            "incident_type": dis["type"],
            "area": dis["location"],
            "budget_limit": res["budget"],
            "budget_used": res["total_cost"],
            "readiness_score": res["total_value"],
            "available_units_checked": res["considered_count"],
            "recommended_units": [
                {"id": v["id"], "name": v["name"], "specialty": v["group"], "area": v["location"], "cost_units": v["cost"], "specialty_match": v["skill_match"]}
                for v in res["selected"]
            ],
            "recommended_supplies": sup_res,
        })

    @app.route("/api/essential-corridors")
    @role_required("admin")
    def essential_corridors():
        with get_db() as conn:
            graph = load_graph_from_db(conn)
            blocked = get_blocked_edges(conn)
        return jsonify(kruskal_mst(graph, blocked))

    @app.route("/api/network-status")
    @role_required("admin")
    def network_status():
        with get_db() as conn:
            graph = load_graph_from_db(conn)
            blocked = get_blocked_edges(conn)
            closed_details = get_blocked_edge_details(conn)
        _, report = build_connectivity_map(graph, blocked)
        report["closed_roads"] = closed_details
        return jsonify(report)

    # ---- Alerts, Road Closures & Facilities ----
    @app.route("/api/alerts", methods=["POST"])
    @role_required("admin")
    def create_alert():
        d = request.get_json(silent=True) or {}
        title, message = str(d.get("title", "")).strip()[:120], str(d.get("message", "")).strip()[:500]
        severity, target = str(d.get("severity", "Warning")).strip(), str(d.get("target_location", "All Areas")).strip()
        if len(title) < 4 or len(message) < 8:
            return jsonify({"success": False, "error": "Enter both a headline and advisory message."}), 400
        if severity not in ("Info", "Warning", "Critical"):
            return jsonify({"success": False, "error": "Invalid alert level."}), 400
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            if target != "All Areas" and target not in {r["name"] for r in get_locations(conn)}:
                return jsonify({"success": False, "error": "Select All Areas or a valid location."}), 400
            aid = int(conn.execute("INSERT INTO public_alerts (title, message, severity, target_location, issued_by, is_active, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)", (title, message, severity, target, uname, now)).lastrowid)
            log_audit(conn, uname or "", "admin", "Advisory Issued", f"ADV-{aid}", f"[{severity}] {title}", _client_ip())
        return jsonify({"success": True, "alert_id": aid, "message": f"Official advisory published for {target}."}), 201

    @app.route("/api/alerts/<int:alert_id>/toggle", methods=["POST"])
    @role_required("admin")
    def toggle_alert(alert_id: int):
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            row = conn.execute("SELECT title, is_active FROM public_alerts WHERE id = ?", (alert_id,)).fetchone()
            if not row:
                return jsonify({"success": False, "error": "Advisory not found."}), 404
            new_state = 0 if row["is_active"] else 1
            conn.execute("UPDATE public_alerts SET is_active = ? WHERE id = ?", (new_state, alert_id))
            log_audit(conn, uname or "", "admin", "Advisory Updated", f"ADV-{alert_id}", "Published" if new_state else "Archived", _client_ip())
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
                return jsonify({"success": False, "error": "Enter a whole number for occupied beds."}), 400
            status = str(d.get("status", row["status"])).strip()
            if status not in ("Open", "Full", "Closed"):
                return jsonify({"success": False, "error": "Invalid facility status."}), 400
            if occ >= cap and status == "Open":
                status = "Full"
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.execute("UPDATE shelters SET occupied = ?, status = ?, updated_at = ? WHERE id = ?", (occ, status, now, shelter_id))
            log_audit(conn, uname or "", "admin", "Facility Updated", row["name"], f"{occ}/{cap} occupied ({status})", _client_ip())
        return jsonify({"success": True, "message": f"Updated {row['name']}."})

    @app.route("/api/block-road", methods=["POST"])
    @role_required("admin")
    def block_road():
        d = request.get_json(silent=True) or {}
        a, b = str(d.get("from", "")).strip(), str(d.get("to", "")).strip()
        reason = str(d.get("reason", "Road closed due to hazard")).strip()[:200]
        u, v = (a, b) if a < b else (b, a)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            graph = load_graph_from_db(conn)
            if not graph.has_edge(a, b):
                return jsonify({"success": False, "error": "No direct road connects those areas."}), 400
            if conn.execute("SELECT 1 FROM blocked_roads WHERE loc_a = ? AND loc_b = ?", (u, v)).fetchone():
                return jsonify({"success": False, "error": "Road is already marked closed."}), 409
            before_blocked = get_blocked_edges(conn)
            conn.execute("INSERT INTO blocked_roads (loc_a, loc_b, blocked_by, reason, blocked_at) VALUES (?, ?, ?, ?, ?)", (u, v, uname, reason, now))
            after_blocked = before_blocked + [(u, v)]
            affected = []
            for row in conn.execute(
                "SELECT v.id, v.name, v.location AS vloc, d.tracking_code, d.location AS dloc FROM volunteers v JOIN disasters d ON d.id = v.assigned_to WHERE v.is_available = 0 AND d.status NOT IN ('Resolved','Rejected')"
            ).fetchall():
                r_before = find_shortest_path(graph, row["vloc"], row["dloc"], blocked_edges=before_blocked)
                r_after = find_shortest_path(graph, row["vloc"], row["dloc"], blocked_edges=after_blocked)
                if r_after.get("error"):
                    affected.append(f"{row['id']} ({row['tracking_code']}): NO OPEN ROUTE")
                elif r_after.get("path") != r_before.get("path"):
                    affected.append(f"{row['id']} ({row['tracking_code']}): detoured to {r_after['distance_km']} km")
            log_audit(conn, uname or "", "admin", "Road Closed", f"{u} – {v}", reason, _client_ip())
        warn = (" Active mission impact: " + "; ".join(affected)) if affected else ""
        return jsonify({"success": True, "impact_warning": warn.strip(), "message": f"Marked {u} – {v} closed.{warn}"})

    @app.route("/api/unblock-road", methods=["POST"])
    @role_required("admin")
    def unblock_road():
        d = request.get_json(silent=True) or {}
        a, b = str(d.get("from", "")).strip(), str(d.get("to", "")).strip()
        u, v = (a, b) if a < b else (b, a)
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            if conn.execute("DELETE FROM blocked_roads WHERE loc_a = ? AND loc_b = ?", (u, v)).rowcount == 0:
                return jsonify({"success": False, "error": "Road is not closed."}), 404
            log_audit(conn, uname or "", "admin", "Road Reopened", f"{u} – {v}", "Traffic restored", _client_ip())
        return jsonify({"success": True, "message": f"Reopened {u} – {v}."})

    # ---- Units, Facilities, Areas & District Settings ----
    @app.route("/api/admin/directory")
    @role_required("admin")
    def admin_directory():
        with get_db() as conn:
            return jsonify({
                "settings": [dict(r) for r in conn.execute("SELECT key, value, description FROM app_settings ORDER BY key").fetchall()],
                "locations": get_locations(conn),
                "skill_groups": list(get_skill_groups(conn).values()),
                "volunteers": [serialize_volunteer(r, conn) for r in conn.execute("SELECT * FROM volunteers ORDER BY id").fetchall()],
                "shelters": [serialize_shelter(r) for r in conn.execute("SELECT * FROM shelters ORDER BY kind, name").fetchall()],
                "roads": [dict(r) for r in conn.execute("SELECT loc_a, loc_b, road_name, distance_km, typical_min FROM roads ORDER BY loc_a, loc_b").fetchall()],
            })

    @app.route("/api/admin/settings", methods=["POST"])
    @role_required("admin")
    def update_settings():
        updates = (request.get_json(silent=True) or {}).get("settings") or {}
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        changed = []
        with get_db(commit=True) as conn:
            for k, v in updates.items():
                if k not in EDITABLE_SETTINGS_KEYS:
                    continue
                val_s = str(v).strip()[:160]
                if not val_s:
                    continue
                conn.execute("UPDATE app_settings SET value = ?, updated_at = ? WHERE key = ?", (val_s, now, k))
                changed.append(k)
            if not changed:
                return jsonify({"success": False, "error": "No valid settings supplied."}), 400
            log_audit(conn, uname or "", "admin", "Settings Updated", f"{len(changed)} setting(s)", ", ".join(changed)[:400], _client_ip())
        return jsonify({"success": True, "message": f"Saved {len(changed)} district setting(s)."})

    @app.route("/api/admin/responders", methods=["POST"])
    @role_required("admin")
    def add_responder():
        d = request.get_json(silent=True) or {}
        rid = str(d.get("id", "")).strip()
        rname = str(d.get("name", "")).strip()[:80]
        grp = str(d.get("skill_group", "")).strip()
        loc = str(d.get("location", "")).strip()
        phone = str(d.get("phone", "")).strip()[:20]
        pw = str(d.get("password", ""))
        if not re.match(r"^[A-Za-z0-9_.-]{2,24}$", rid) or not rname or len(pw) < Settings.MIN_PASSWORD_LEN:
            return jsonify({"success": False, "error": f"Enter a valid unit ID, name, and password (at least {Settings.MIN_PASSWORD_LEN} characters)."}), 400
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            if not conn.execute("SELECT 1 FROM skill_groups WHERE name = ?", (grp,)).fetchone():
                return jsonify({"success": False, "error": "Select a valid specialty."}), 400
            if not conn.execute("SELECT 1 FROM locations WHERE name = ?", (loc,)).fetchone():
                return jsonify({"success": False, "error": "Select a valid base area."}), 400
            if conn.execute("SELECT 1 FROM users WHERE username = ?", (rid,)).fetchone() or conn.execute("SELECT 1 FROM volunteers WHERE id = ?", (rid,)).fetchone():
                return jsonify({"success": False, "error": "A unit with that ID already exists."}), 409
            conn.execute("INSERT INTO users (username, password_hash, role, full_name, phone, created_at) VALUES (?, ?, 'volunteer', ?, ?, ?)", (rid, generate_password_hash(pw), rname, phone, now))
            conn.execute("INSERT INTO volunteers (id, name, skill_group, location, phone, is_available, mission_stage) VALUES (?, ?, ?, ?, ?, 1, 'Standby')", (rid, rname, grp, loc, phone))
            log_audit(conn, uname or "", "admin", "Unit Created", rid, f"{rname} ({grp}) based at {loc}", _client_ip())
        return jsonify({"success": True, "message": f"Created field unit {rid} ({rname})."}), 201

    @app.route("/api/admin/responders/<vid>/password", methods=["POST"])
    @role_required("admin")
    def set_responder_password(vid: str):
        d = request.get_json(silent=True) or {}
        pw = str(d.get("password", ""))
        if len(pw) < Settings.MIN_PASSWORD_LEN:
            return jsonify({"success": False, "error": f"Password must be at least {Settings.MIN_PASSWORD_LEN} characters."}), 400
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            vrow = conn.execute("SELECT name, phone FROM volunteers WHERE id = ?", (vid,)).fetchone()
            if not vrow:
                return jsonify({"success": False, "error": "Unit not found."}), 404
            existing = conn.execute("SELECT 1 FROM users WHERE username = ?", (vid,)).fetchone()
            if existing:
                conn.execute("UPDATE users SET password_hash = ? WHERE username = ?", (generate_password_hash(pw), vid))
            else:
                conn.execute("INSERT INTO users (username, password_hash, role, full_name, phone, created_at) VALUES (?, ?, 'volunteer', ?, ?, ?)", (vid, generate_password_hash(pw), vrow["name"], vrow["phone"] or "", now))
            log_audit(conn, uname or "", "admin", "Unit Login Set", vid, "Field login credentials updated", _client_ip())
        return jsonify({"success": True, "message": f"Login password set for {vid}."})

    @app.route("/api/admin/shelters", methods=["POST"])
    @role_required("admin")
    def add_shelter():
        d = request.get_json(silent=True) or {}
        name, kind, loc = str(d.get("name", "")).strip()[:100], str(d.get("kind", "Shelter")).strip(), str(d.get("location", "")).strip()
        addr, phone = str(d.get("address", "")).strip()[:200], str(d.get("contact_phone", "")).strip()[:24]
        try:
            cap = int(d["capacity"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Enter a valid bed capacity."}), 400
        if len(name) < 3 or kind not in ("Hospital", "Relief Camp", "Shelter", "Staging Ground") or cap <= 0:
            return jsonify({"success": False, "error": "Enter valid facility details."}), 400
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            loc_row = conn.execute("SELECT lat, lon FROM locations WHERE name = ?", (loc,)).fetchone()
            if not loc_row:
                return jsonify({"success": False, "error": "Select a valid area."}), 400
            if conn.execute("SELECT 1 FROM shelters WHERE name = ?", (name,)).fetchone():
                return jsonify({"success": False, "error": "Facility already exists."}), 409
            conn.execute("INSERT INTO shelters (name, kind, location, address, lat, lon, capacity, occupied, contact_phone, status, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, 'Open', ?)", (name, kind, loc, addr, loc_row["lat"], loc_row["lon"], cap, phone, now))
            log_audit(conn, uname or "", "admin", "Facility Added", name, f"{kind} at {loc} (Cap {cap})", _client_ip())
        return jsonify({"success": True, "message": f"Added {name}."}), 201

    @app.route("/api/admin/locations", methods=["POST"])
    @role_required("admin")
    def add_location():
        d = request.get_json(silent=True) or {}
        name, zc, lm = str(d.get("name", "")).strip()[:60], str(d.get("zone_code", "")).strip()[:16], str(d.get("landmark", "")).strip()[:120]
        try:
            lat, lon = float(d["lat"]), float(d["lon"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Enter valid area name and GPS coordinates."}), 400
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            if conn.execute("SELECT 1 FROM locations WHERE name = ?", (name,)).fetchone():
                return jsonify({"success": False, "error": "Area already exists."}), 409
            conn.execute("INSERT INTO locations (name, lat, lon, zone_code, landmark, created_at) VALUES (?, ?, ?, ?, ?, ?)", (name, lat, lon, zc, lm, now))
            log_audit(conn, uname or "", "admin", "Area Added", name, f"({lat}, {lon})", _client_ip())
        return jsonify({"success": True, "message": f"Added area {name}."}), 201

    @app.route("/api/admin/roads", methods=["POST"])
    @role_required("admin")
    def add_road():
        d = request.get_json(silent=True) or {}
        a, b = str(d.get("loc_a", "")).strip(), str(d.get("loc_b", "")).strip()
        rname = str(d.get("road_name", "")).strip()[:80]
        try:
            dist = float(d["distance_km"])
            tmin = float(d.get("typical_min", round((dist / 30.0) * 60.0, 1)))
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Enter valid road distance."}), 400
        if a == b or dist <= 0:
            return jsonify({"success": False, "error": "Select two distinct areas and positive distance."}), 400
        u, v = (a, b) if a < b else (b, a)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            if not conn.execute("SELECT 1 FROM locations WHERE name = ?", (u,)).fetchone() or not conn.execute("SELECT 1 FROM locations WHERE name = ?", (v,)).fetchone():
                return jsonify({"success": False, "error": "Both areas must exist."}), 400
            conn.execute(
                "INSERT INTO roads (loc_a, loc_b, road_name, distance_km, typical_min, geometry_json, created_at) VALUES (?, ?, ?, ?, ?, '[]', ?) "
                "ON CONFLICT(loc_a, loc_b) DO UPDATE SET road_name = excluded.road_name, distance_km = excluded.distance_km, typical_min = excluded.typical_min",
                (u, v, rname, round(dist, 2), max(1.0, round(tmin, 1)), now),
            )
            log_audit(conn, uname or "", "admin", "Road Saved", f"{u} – {v}", f"{rname} ({dist} km)", _client_ip())
        return jsonify({"success": True, "message": f"Saved road {u} – {v}."}), 201

    # ---- Activity Log & CSV Situation Report ----
    @app.route("/api/admin/responders/<vid>", methods=["DELETE"])
    @role_required("admin")
    def delete_responder(vid: str):
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            row = conn.execute("SELECT is_available, name FROM volunteers WHERE id = ?", (vid,)).fetchone()
            if not row:
                return jsonify({"success": False, "error": "Unit not found."}), 404
            if not row["is_available"]:
                return jsonify({"success": False, "error": "Recall this unit from its active mission before deleting."}), 409
            conn.execute("DELETE FROM volunteers WHERE id = ?", (vid,))
            conn.execute("DELETE FROM users WHERE username = ? AND role = 'volunteer'", (vid,))
            log_audit(conn, uname or "", "admin", "Unit Removed", vid, row["name"], _client_ip())
        return jsonify({"success": True, "message": f"Removed unit {vid}."})

    @app.route("/api/admin/shelters/<int:sid>", methods=["DELETE"])
    @role_required("admin")
    def delete_shelter(sid: int):
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            row = conn.execute("SELECT name FROM shelters WHERE id = ?", (sid,)).fetchone()
            if not row:
                return jsonify({"success": False, "error": "Facility not found."}), 404
            conn.execute("DELETE FROM shelters WHERE id = ?", (sid,))
            log_audit(conn, uname or "", "admin", "Facility Removed", row["name"], "", _client_ip())
        return jsonify({"success": True, "message": f"Removed {row['name']}."})

    @app.route("/api/admin/audit-logs")
    @role_required("admin")
    def audit_logs():
        q = request.args.get("q", "").strip().lower()
        try:
            limit = max(20, min(500, int(request.args.get("limit", "100"))))
        except ValueError:
            limit = 100
        with get_db() as conn:
            if q:
                like = f"%{q}%"
                rows = conn.execute(
                    "SELECT id, actor, actor_role, action, target, details, ip_address, created_at FROM audit_logs "
                    "WHERE LOWER(actor) LIKE ? OR LOWER(action) LIKE ? OR LOWER(target) LIKE ? OR LOWER(details) LIKE ? "
                    "ORDER BY id DESC LIMIT ?",
                    (like, like, like, like, limit),
                ).fetchall()
            else:
                rows = conn.execute("SELECT id, actor, actor_role, action, target, details, ip_address, created_at FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return jsonify([dict(r) for r in rows])

    @app.route("/api/admin/export-csv")
    @role_required("admin")
    def export_csv():
        uname, _ = current_user()
        with get_db(commit=True) as conn:
            rows = [serialize_disaster(r, conn, include_internal=True) for r in conn.execute("SELECT * FROM disasters ORDER BY id DESC").fetchall()]
            log_audit(conn, uname or "", "admin", "Report Exported", f"{len(rows)} case(s)", "CSV Situation Report", _client_ip())
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["Case ID", "Category", "Area", "Priority", "Life-Threatening", "Affected", "Photos", "Status", "Target Response (min)", "Overdue", "Assigned Units", "Reported By", "Reported At", "Closed At", "Resolution / Dismissal Notes"])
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
        return Response(csv_bytes, mimetype="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="DEOC_Situation_Report_{datetime.now().strftime("%Y%m%d_%H%M")}.csv"'})

    return app


app = create_app()

if __name__ == "__main__":
    print(f"\n  Dehradun DEOC — ResQFlow running at http://{Settings.FLASK_HOST}:{Settings.FLASK_PORT}\n")
    app.run(host=Settings.FLASK_HOST, port=Settings.FLASK_PORT, debug=Settings.FLASK_DEBUG, threaded=True)
