# ResQFlow 3.0 — Dehradun District Emergency Operations Center (Gov-Grade Edition)

A role-segregated, database-backed disaster response and DAA optimization platform built with **Flask**, **SQLite 3 (WAL + Foreign Keys, PostgreSQL-ready DDL)**, **OpenStreetMap + Leaflet**, and six production graph/optimization algorithms.

## Strict 3-Role Access Control ("Show Only What Each Role Needs")

| Role | Demo Login | Workspace & Allowed Actions | Explicitly Blocked (HTTP 403) |
|---|---|---|---|
| **Citizen (`user`)** | `user1`–`user5` / `1234` (or self-register) | Submit text-only emergency reports (tracking ID `DDN-YYYY-XXXX`, zero photo uploads), track **own** reports & status timeline, find nearest open **shelters/hospitals** via safe road distance, read **public advisories** & road closures | DAA algorithms, MST/Tarjan/Knapsack, responder rosters, other citizens' reports, audit logs, admin controls |
| **Responder (`volunteer`)** | `v101`–`v120` / `1234` | View assigned mission & EOC instructions, update stage (`En Route` → `On Scene` → `Stabilized`), update sector check-in, follow **safe Dijkstra route** avoiding closures, view nearest open referral hospitals/shelters, submit **Field SitReps** | Citizen report form, DAA Lab, road-closure toggles, alert broadcasting, shelter editing, audit logs |
| **Admin / EOC (`admin`)** | `admin` / `admin123` | Command Overview (KPIs + charts + CSV SitRep export), Max-Heap Triage with SLA countdown & breach alerts, Smart Auto-Assign (Dijkstra + skill affinity), Live GIS Command Map, Public Advisories & Shelter Capacity Manager, Network & DAA Lab, Immutable Audit Ledger & live System Design | — |

## Relational Database Schema (`schema.sql` — 10 Tables)

- `users`, `volunteers`, `disasters`, `disaster_assignments`, `volunteer_updates`
- `incident_timeline` (verified stage milestones per incident)
- `blocked_roads` (with closure reason & actor)
- `shelters` (6 Dehradun shelters/hospitals with capacity, occupied beds & status)
- `public_alerts` (sector-targeted civic safety advisories)
- `audit_logs` (immutable authentication & mutation ledger)

Existing ResQFlow 2.0 SQLite databases are upgraded **non-destructively** on startup (preserving all rows and IDs).

## DAA Engines (Admin / EOC Command Lab)

- **Max-Heap Priority Queue** (`priority_engine.py`) — Emergency flag > Severity (1–10) > Report Age
- **Dijkstra & A\* Search** (`dijkstra_engine.py`) — Admissible Haversine heuristic, side-by-side comparison, shelter & responder routing
- **Kruskal MST & Union-Find** (`unionfind_engine.py`) — Minimum road backbone & component connectivity
- **Tarjan Bridge Detection** (`graph_engine.py`) — Single-point-of-failure corridors (`O(V + E)`)
- **0/1 Knapsack DP vs Greedy** (`optimisation_engine.py`) — Optimal responder & relief supply budget allocation

## Security & Hardening

- Salted PBKDF2 password hashing (`Werkzeug`), `HttpOnly` / `SameSite=Lax` sessions
- Role-tab mismatch protection & login brute-force throttling (8 failures / 60s → HTTP 429)
- `CSP`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`
- XSS-escaped DOM rendering, CSV formula-injection neutralization, zero photo/file upload endpoints

## Run Locally (Windows)

Double-click `Run_ResQFlow.bat`, or run:

```powershell
python -m pip install -r requirements.txt
python app.py
```

Open `http://127.0.0.1:5000` (override port with `FLASK_PORT=5050` if port 5000 is busy).

## Tests

```powershell
python -m compileall -q app.py db.py graph_engine.py dijkstra_engine.py priority_engine.py unionfind_engine.py optimisation_engine.py
python -m unittest discover -s tests -p "test_*.py" -v
```
