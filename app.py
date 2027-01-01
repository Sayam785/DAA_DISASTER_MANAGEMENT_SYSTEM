"""ResQFlow 2.0 — Flask backend combining SQLite persistence, role-based auth, and 6 DAA engines."""

from __future__ import annotations

import os
import re
import secrets
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash

from db import (
    DISASTER_TYPES, GROUPS, get_blocked_edges, get_db, init_db,
    serialize_disaster, serialize_volunteer,
)
from dijkstra_engine import compare_dijkstra_vs_astar, find_shortest_path, rank_volunteers_by_distance
from graph_engine import CITY_GRAPH, DEHRADUN_LOCATIONS
from optimisation_engine import DISASTER_SKILL_AFFINITY, get_supplies_allocation, knapsack_optimize
from priority_engine import DisasterPriorityQueue
from unionfind_engine import build_connectivity_map, check_pair_connectivity, kruskal_mst

FRONTEND_DIR = Path(__file__).resolve().parent / "frontend"


def create_app() -> Flask:
    app = Flask(__name__, static_folder=str(FRONTEND_DIR), static_url_path="")
    app.secret_key = os.getenv("FLASK_SECRET_KEY") or secrets.token_hex(32)
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=1 * 1024 * 1024,
    )
    init_db()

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
                    return jsonify({"error": f"Forbidden: requires {' or '.join(roles)} role."}), 403
                return fn(*args, **kwargs)
            return wrapper
        return decorator

    @app.route("/")
    def index():
        return send_from_directory(str(FRONTEND_DIR), "index.html")

    # ---- Auth & Session ----
    @app.route("/api/health")
    def health():
        with get_db() as conn:
            d_cnt = conn.execute("SELECT COUNT(*) FROM disasters").fetchone()[0]
            v_cnt = conn.execute("SELECT COUNT(*) FROM volunteers").fetchone()[0]
            b_cnt = conn.execute("SELECT COUNT(*) FROM blocked_roads").fetchone()[0]
        return jsonify({
            "ok": True,
            "nodes": len(CITY_GRAPH.get_all_nodes()),
            "edges": len(CITY_GRAPH.get_unique_edges()),
            "disasters": d_cnt,
            "volunteers": v_cnt,
            "blocked_roads": b_cnt,
        })

    @app.route("/api/me")
    def me():
        uname, role = current_user()
        if not uname:
            return jsonify({"authenticated": False}), 200
        return jsonify({"authenticated": True, "username": uname, "role": role})

    @app.route("/api/login", methods=["POST"])
    def login():
        d = request.get_json(silent=True) or {}
        u = str(d.get("username", "")).strip()
        p = str(d.get("password", ""))
        if not u or not p:
            return jsonify({"success": False, "message": "Username and password required."}), 400
        with get_db() as conn:
            row = conn.execute("SELECT username, password_hash, role FROM users WHERE username = ?", (u,)).fetchone()
        if not row or not check_password_hash(row["password_hash"], p):
            return jsonify({"success": False, "message": "Invalid credentials."}), 401
        session.clear()
        session["username"] = row["username"]
        session["role"] = row["role"]
        return jsonify({"success": True, "username": row["username"], "role": row["role"]})

    @app.route("/api/register", methods=["POST"])
    def register():
        d = request.get_json(silent=True) or {}
        u = str(d.get("username", "")).strip()
        p = str(d.get("password", ""))
        if not re.match(r"^[A-Za-z0-9_.-]{3,32}$", u):
            return jsonify({"success": False, "message": "Username must be 3-32 safe characters."}), 400
        if len(p) < 4:
            return jsonify({"success": False, "message": "Password must be at least 4 characters."}), 400
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with get_db(commit=True) as conn:
            if conn.execute("SELECT 1 FROM users WHERE username = ?", (u,)).fetchone():
                return jsonify({"success": False, "message": "Username already taken."}), 409
            conn.execute(
                "INSERT INTO users (username, password_hash, role, created_at) VALUES (?, ?, 'user', ?)",
                (u, generate_password_hash(p), now),
            )
        session.clear()
        session["username"] = u
        session["role"] = "user"
        return jsonify({"success": True, "username": u, "role": "user"}), 201

    @app.route("/api/logout", methods=["POST"])
    def logout():
        session.clear()
        return jsonify({"success": True})

    # ---- Meta / Map Data ----
    @app.route("/api/map-data")
    @login_required
    def map_data():
        with get_db() as conn:
            blocked = get_blocked_edges(conn)
            dis_rows = conn.execute("SELECT * FROM disasters WHERE status != 'Resolved'").fetchall()
            vol_rows = conn.execute("SELECT * FROM volunteers ORDER BY id").fetchall()
            disasters = []
            for r in dis_rows:
                item = serialize_disaster(r, conn)
                coords = DEHRADUN_LOCATIONS.get(item["location"])
                if coords:
                    item["lat"], item["lon"] = coords["lat"], coords["lon"]
                    disasters.append(item)
            volunteers = []
            for r in vol_rows:
                item = serialize_volunteer(r)
                coords = DEHRADUN_LOCATIONS.get(item["location"])
                if coords:
                    item["lat"], item["lon"] = coords["lat"], coords["lon"]
                    volunteers.append(item)
        return jsonify({
            "locations": list(DEHRADUN_LOCATIONS.keys()),
            "disaster_types": DISASTER_TYPES,
            "skill_groups": GROUPS,
            "graph": CITY_GRAPH.to_dict(blocked),
            "blocked_roads": [{"from": a, "to": b} for a, b in blocked],
            "disasters": disasters,
            "volunteers": volunteers,
            "center": DEHRADUN_LOCATIONS["Clock Tower"],
        })

    # ---- Disasters (Heap-Ordered!) ----
    def _ordered_disasters(conn, reporter_filter: str | None = None) -> list[dict[str, Any]]:
        if reporter_filter:
            rows = conn.execute("SELECT * FROM disasters WHERE reported_by = ?", (reporter_filter,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM disasters").fetchall()
        pq = DisasterPriorityQueue()
        resolved: list[dict[str, Any]] = []
        for r in rows:
            item = serialize_disaster(r, conn)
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
        filt = uname if role == "user" else None
        with get_db() as conn:
            return jsonify(_ordered_disasters(conn, filt))

    @app.route("/api/report", methods=["POST"])
    @role_required("user", "admin")
    def report_disaster():
        d = request.get_json(silent=True) or {}
        loc = str(d.get("location", "")).strip()
        dtype = str(d.get("type", "")).strip()
        if loc not in DEHRADUN_LOCATIONS:
            return jsonify({"success": False, "error": "Select a valid city location."}), 400
        if dtype not in DISASTER_TYPES:
            return jsonify({"success": False, "error": "Select a valid disaster type."}), 400
        try:
            sev = max(1, min(10, int(d.get("severity", 5))))
            vn = max(1, min(20, int(d.get("volunteers_needed", 1))))
        except (TypeError, ValueError):
            return jsonify({"success": False, "error": "Severity and volunteers_needed must be integers."}), 400
        now_dt = datetime.now()
        with get_db(commit=True) as conn:
            cur = conn.execute(
                """
                INSERT INTO disasters (type, severity, is_emergency, volunteers_needed, supplies_needed,
                                       description, reported_by, location, status, created_at, created_epoch)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Pending', ?, ?)
                """,
                (
                    dtype, sev, 1 if bool(d.get("is_emergency")) else 0, vn,
                    str(d.get("supplies_needed", "")).strip()[:300],
                    str(d.get("description", "")).strip()[:1000],
                    session["username"], loc, now_dt.strftime("%Y-%m-%d %H:%M:%S"), now_dt.timestamp(),
                ),
            )
            did = int(cur.lastrowid)
        return jsonify({"success": True, "disaster_id": did, "message": f"Incident #{did} reported and added to priority heap."}), 201

    @app.route("/api/delete-disaster", methods=["POST"])
    @login_required
    def delete_disaster():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Valid disaster_id required."}), 400
        uname, role = current_user()
        with get_db(commit=True) as conn:
            row = conn.execute("SELECT reported_by, status FROM disasters WHERE id = ?", (did,)).fetchone()
            if not row:
                return jsonify({"success": False, "error": "Incident not found."}), 404
            if role != "admin" and row["reported_by"] != uname:
                return jsonify({"success": False, "error": "Only the reporter or admin can delete this report."}), 403
            if role != "admin" and row["status"] != "Pending":
                return jsonify({"success": False, "error": "Cannot delete once responders are assigned."}), 409
            conn.execute("UPDATE volunteers SET is_available = 1, assigned_to = NULL, admin_message = NULL WHERE assigned_to = ?", (did,))
            conn.execute("DELETE FROM disasters WHERE id = ?", (did,))
        return jsonify({"success": True, "message": f"Incident #{did} deleted."})

    @app.route("/api/resolve", methods=["POST"])
    @role_required("admin")
    def resolve():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Valid disaster_id required."}), 400
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with get_db(commit=True) as conn:
            row = conn.execute("SELECT status FROM disasters WHERE id = ?", (did,)).fetchone()
            if not row or row["status"] == "Resolved":
                return jsonify({"success": False, "error": "Incident not found or already resolved."}), 404
            conn.execute("UPDATE disasters SET status = 'Resolved', resolved_at = ? WHERE id = ?", (now, did))
            conn.execute("UPDATE volunteers SET is_available = 1, assigned_to = NULL, admin_message = NULL WHERE assigned_to = ?", (did,))
            conn.execute("DELETE FROM disaster_assignments WHERE disaster_id = ?", (did,))
        return jsonify({"success": True, "message": f"Incident #{did} resolved and responders released."})

    # ---- Volunteers & Smart Dispatch ----
    @app.route("/api/volunteers")
    @login_required
    def list_volunteers():
        with get_db() as conn:
            return jsonify([serialize_volunteer(r) for r in conn.execute("SELECT * FROM volunteers ORDER BY id").fetchall()])

    @app.route("/api/assign", methods=["POST"])
    @role_required("admin")
    def assign():
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
            vid = str(d["volunteer_id"]).strip()
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "disaster_id and volunteer_id required."}), 400
        msg = str(d.get("deployment_message", "Deployment initiated.")).strip()[:300]
        with get_db(commit=True) as conn:
            dis = conn.execute("SELECT status, volunteers_needed FROM disasters WHERE id = ?", (did,)).fetchone()
            vol = conn.execute("SELECT is_available FROM volunteers WHERE id = ?", (vid,)).fetchone()
            if not dis or not vol:
                return jsonify({"success": False, "error": "Incident or volunteer not found."}), 404
            if dis["status"] == "Resolved":
                return jsonify({"success": False, "error": "Incident is already resolved."}), 409
            if not vol["is_available"]:
                return jsonify({"success": False, "error": f"{vid} is already deployed."}), 409
            assigned_n = conn.execute("SELECT COUNT(*) FROM disaster_assignments WHERE disaster_id = ?", (did,)).fetchone()[0]
            if assigned_n >= dis["volunteers_needed"]:
                return jsonify({"success": False, "error": "All slots are already filled."}), 409
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.execute("INSERT INTO disaster_assignments (disaster_id, volunteer_id, assigned_at) VALUES (?, ?, ?)", (did, vid, now))
            conn.execute("UPDATE volunteers SET is_available = 0, assigned_to = ?, admin_message = ? WHERE id = ?", (did, msg, vid))
            conn.execute("UPDATE disasters SET status = 'InProgress' WHERE id = ?", (did,))
        return jsonify({"success": True, "message": f"Assigned {vid} to Incident #{did}."})

    @app.route("/api/auto-assign", methods=["POST"])
    @role_required("admin")
    def smart_auto_assign():
        """Rank reachable available volunteers by Dijkstra road distance + skill match bonus."""
        d = request.get_json(silent=True) or {}
        try:
            did = int(d["disaster_id"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False, "error": "Valid disaster_id required."}), 400
        msg = str(d.get("deployment_message", "Smart auto-deployment (nearest matching skill).")).strip()[:300]
        with get_db(commit=True) as conn:
            dis = conn.execute("SELECT type, location, status, volunteers_needed FROM disasters WHERE id = ?", (did,)).fetchone()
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
                return jsonify({"success": False, "error": "No reachable available volunteers (check blocked roads)."}), 409
            preferred = DISASTER_SKILL_AFFINITY.get(dis["type"], set())
            # Combine distance with a 3 km effective preference boost for matching skill groups
            ranked.sort(key=lambda r: (float(r["distance_km"]) - (3.0 if vol_groups.get(str(r["volunteer_id"])) in preferred else 0.0), float(r["distance_km"])))
            chosen = ranked[:slots]
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            for c in chosen:
                vid = str(c["volunteer_id"])
                conn.execute("INSERT INTO disaster_assignments (disaster_id, volunteer_id, assigned_at) VALUES (?, ?, ?)", (did, vid, now))
                conn.execute("UPDATE volunteers SET is_available = 0, assigned_to = ?, admin_message = ? WHERE id = ?", (did, msg, vid))
            conn.execute("UPDATE disasters SET status = 'InProgress' WHERE id = ?", (did,))
        return jsonify({
            "success": True,
            "assigned": [{"volunteer_id": c["volunteer_id"], "distance_km": c["distance_km"], "skill_match": vol_groups.get(str(c["volunteer_id"])) in preferred} for c in chosen],
            "message": f"Smart-assigned {len(chosen)} nearest reachable responder(s) to Incident #{did}.",
        })

    @app.route("/api/volunteer-mission")
    @role_required("volunteer", "admin")
    def vol_mission():
        vid = request.args.get("volunteer_id") or session["username"]
        with get_db() as conn:
            vrow = conn.execute("SELECT * FROM volunteers WHERE id = ?", (vid,)).fetchone()
            if not vrow:
                return jsonify({"error": "Volunteer not found."}), 404
            out = serialize_volunteer(vrow)
            if vrow["assigned_to"]:
                drow = conn.execute("SELECT * FROM disasters WHERE id = ?", (vrow["assigned_to"],)).fetchone()
                out["disaster_details"] = serialize_disaster(drow, conn) if drow else None
                out["team_members"] = [x for x in (out["disaster_details"] or {}).get("assigned_volunteers", []) if x != vid]
            else:
                out["disaster_details"] = None
                out["team_members"] = []
        return jsonify(out)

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
            return jsonify({"success": False, "error": "Update description required."}), 400
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with get_db(commit=True) as conn:
            if not conn.execute("SELECT 1 FROM disasters WHERE id = ?", (did,)).fetchone():
                return jsonify({"success": False, "error": "Incident not found."}), 404
            conn.execute(
                "INSERT INTO volunteer_updates (disaster_id, volunteer_id, priority, description, created_at) VALUES (?, ?, ?, ?, ?)",
                (did, session["username"], prio, desc, now),
            )
        return jsonify({"success": True})

    # ---- DAA Algorithm Endpoints ----
    @app.route("/api/route", methods=["POST"])
    @login_required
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
            return jsonify({"error": "Volunteer or incident not found."}), 404
        res = find_shortest_path(v["location"], dis["location"], blocked_edges=blocked, algorithm=algo)
        res.update({"volunteer_id": vid, "disaster_id": did, "from": v["location"], "to": dis["location"]})
        return jsonify(res)

    @app.route("/api/compare-routing", methods=["POST"])
    @login_required
    def compare_routing():
        d = request.get_json(silent=True) or {}
        src = str(d.get("from", "")).strip()
        dst = str(d.get("to", "")).strip()
        with get_db() as conn:
            blocked = get_blocked_edges(conn)
        return jsonify(compare_dijkstra_vs_astar(src, dst, blocked_edges=blocked))

    @app.route("/api/nearest-volunteer", methods=["POST"])
    @login_required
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
            return jsonify({"error": "No reachable available volunteers."}), 404
        return jsonify({"disaster_id": did, "disaster_location": dis["location"], "nearest": ranked[0], "top_5": ranked[:5]})

    @app.route("/api/optimize", methods=["POST"])
    @login_required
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
    @login_required
    def mst():
        with get_db() as conn:
            blocked = get_blocked_edges(conn)
        return jsonify(kruskal_mst(CITY_GRAPH, blocked))

    @app.route("/api/connectivity", methods=["GET", "POST"])
    @login_required
    def connectivity():
        with get_db() as conn:
            blocked = get_blocked_edges(conn)
        _, report = build_connectivity_map(CITY_GRAPH, blocked)
        report["blocked_roads"] = [{"from": a, "to": b} for a, b in blocked]
        return jsonify(report)

    @app.route("/api/reachability", methods=["POST"])
    @login_required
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
            return jsonify({"error": "Volunteer or incident not found."}), 404
        return jsonify(check_pair_connectivity(CITY_GRAPH, v["location"], dis["location"], blocked))

    @app.route("/api/block-road", methods=["POST"])
    @role_required("admin")
    def block_road():
        d = request.get_json(silent=True) or {}
        a, b = str(d.get("from", "")).strip(), str(d.get("to", "")).strip()
        if not CITY_GRAPH.has_edge(a, b):
            return jsonify({"success": False, "error": f"No direct road connects '{a}' and '{b}'."}), 400
        u, v = (a, b) if a < b else (b, a)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with get_db(commit=True) as conn:
            if conn.execute("SELECT 1 FROM blocked_roads WHERE loc_a = ? AND loc_b = ?", (u, v)).fetchone():
                return jsonify({"success": False, "error": "Road is already blocked."}), 409
            conn.execute("INSERT INTO blocked_roads (loc_a, loc_b, blocked_by, blocked_at) VALUES (?, ?, ?, ?)", (u, v, session["username"], now))
        return jsonify({"success": True, "message": f"Blocked road {u} ↔ {v}."})

    @app.route("/api/unblock-road", methods=["POST"])
    @role_required("admin")
    def unblock_road():
        d = request.get_json(silent=True) or {}
        a, b = str(d.get("from", "")).strip(), str(d.get("to", "")).strip()
        u, v = (a, b) if a < b else (b, a)
        with get_db(commit=True) as conn:
            cur = conn.execute("DELETE FROM blocked_roads WHERE loc_a = ? AND loc_b = ?", (u, v))
            if cur.rowcount == 0:
                return jsonify({"success": False, "error": "Road was not blocked."}), 404
        return jsonify({"success": True, "message": f"Restored road {u} ↔ {v}."})

    return app


app = create_app()

if __name__ == "__main__":
    host = os.getenv("FLASK_HOST", "127.0.0.1")
    port = int(os.getenv("FLASK_PORT", "5000"))
    debug = os.getenv("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
    print(f"\n  ResQFlow 2.0 running -> http://{host}:{port}\n")
    app.run(host=host, port=port, debug=debug, threaded=True)
