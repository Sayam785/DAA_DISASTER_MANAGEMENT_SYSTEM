# Dehradun District Emergency Operations Center (ResQFlow)

A clean, production-oriented emergency reporting, verification, dispatch, and live road-routing portal designed for district emergency operations centers — built with **Flask**, **SQLite 3 (WAL + Foreign Keys)**, **OpenStreetMap + Leaflet**, and **real Dehradun driving route geometries**.

## Key Features

- **Clean First-Run Setup (Zero Hardcoded Passwords / Zero Dummy Data):**
  - Fresh installations start with **0 fake users, 0 dummy incidents, 0 random advisories, and 0 fake occupied beds**.
  - On first launch, an **Initial System Configuration** screen lets the agency create its primary administrator account and permanently locks afterward.
- **Verified Real Dehradun Map & Street-Level Routes (`data/dehradun_network.json`):**
  - **13 verified Dehradun areas** (`Clock Tower`, `Railway Station`, `ISBT Dehradun`, `Ballupur Chowk`, `Prem Nagar`, `Clement Town`, `Survey Chowk`, `Dalanwala`, `Rispana Bridge`, `Raipur`, `Jakhan`, `Malsi / Rajpur`, `Sahastradhara`).
  - **22 real Dehradun arterial road corridors** (`Gandhi Road`, `Rajpur Road`, `Chakrata Road`, `Haridwar Bypass`, `Ring Road`, `Sahastradhara Road`, etc.) with real curved street polylines, real road distances, and travel times fetched via OSRM.
  - **6 verified hospitals & staging grounds** with real addresses & phone numbers (Govt. Doon Medical College Hospital, Coronation Hospital, Shri Mahant Indiresh Hospital, Max Super Speciality Hospital, CMI Hospital, Parade Ground Staging Area).
  - **Official helplines:** `112` (National Emergency), `1077` / `0135-2726066` (Dehradun DEOC), `108` (Ambulance), `101` (Fire & Rescue), `0135-2664317` (USDMA).
- **Strict 3-Role Workspaces (Plain Government Language — Zero Technical Jargon):**
  - **Citizen Portal:** Report an emergency with scene photo proof, track own cases, locate nearest open hospitals with real driving directions, view official advisories & road closures.
  - **Field Unit Console:** View assigned mission, update status (`En Route` → `On Scene` → `Stabilized`), **share live browser GPS**, follow real curved open route map, upload on-scene photos, log field updates, check nearest referral hospitals.
  - **Operations Officer (Admin) Console:** Operations Dashboard, Incident Queue (search & status filters, priority-ordered, photo verification lightbox, Verify / Dismiss / Dispatch Nearest Qualified / Resolve), **Live Operations Map with Live Unit Tracking Sidebar** (labeled unit markers, active mission routes, live GPS badges, optional 10s auto-refresh, road-closure mission impact warnings), Route & Resource Planner, Alerts/Roads/Facilities management, Units & Directory (login status badges, delete idle units/facilities, add areas & roads, edit settings), and searchable Activity Log.
- **Photo Evidence Verification & Security:**
  - Accepts genuine **JPEG / PNG / WEBP** photos verified via binary file signatures, stored under random UUID filenames (`uploads/`, git-ignored) with **SHA-256** integrity checksums and role-gated serving (`nosniff`, `CSP: sandbox`).
  - PBKDF2 salted password hashing, `HttpOnly` / `SameSite=Lax` sessions, login/registration/report rate limiting, strict role guards, full XSS escaping (including Leaflet tooltips), reusable in-app confirmation/input modals, and CSV formula protection.

## Quick Start (Local)

```powershell
python -m pip install -r requirements.txt
python app.py
```

Or double-click `Run_ResQFlow.bat`, open `http://127.0.0.1:5000`, and create your administrator account on the first-run setup screen.

## Production Hosting

This repository includes ready-to-deploy configs (`wsgi.py`, `Procfile`, `render.yaml`, `Dockerfile`):

- **Windows Server (Waitress WSGI):** `python wsgi.py`
- **Render (One-Click Blueprint):** Push to GitHub and connect `render.yaml` (`gunicorn wsgi:app` with `/api/health` check). Attach a persistent disk mounted at `/opt/render/project/src/data` if you want SQLite records and uploads to persist across redeploys.
- **Docker:** `docker build -t resqflow . && docker run -p 5000:5000 -e FLASK_SECRET_KEY=<strong-random-key> resqflow`

## Running Automated Tests

```powershell
node --check frontend\script.js
python -m compileall -q config.py db.py seed.py evidence.py app.py wsgi.py graph_engine.py dijkstra_engine.py priority_engine.py unionfind_engine.py optimisation_engine.py
python -m unittest discover -s tests -p "test_*.py" -v
```

## Resume Highlights

- Built a **full-stack multi-role emergency dispatch platform** (Flask, SQLite WAL with 17 normalized tables, Leaflet/OpenStreetMap) with **real curved road routing** across 13 Dehradun areas and 22 street corridors.
- Implemented **end-to-end live GPS unit tracking**, active mission route overlays, dynamic road-closure detour impact warnings, and priority-ordered dispatch comparison graphs.
- Engineered **magic-byte + SHA-256 photo evidence verification**, PBKDF2 auth, rate limiting, role-scoped APIs, XSS-safe DOM/map rendering, and production WSGI/Docker/Render deployment.
