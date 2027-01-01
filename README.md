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
  - **Field Unit Console:** View assigned mission, update status (`En Route` → `On Scene` → `Stabilized`), follow real curved open route map, upload on-scene photos, log field updates, check nearest referral hospitals.
  - **Operations Officer (Admin) Console:** Operations Dashboard, Incident Queue (priority-ordered, photo verification lightbox, Verify / Dismiss / Dispatch Nearest Qualified / Resolve), Live Operations Map, Route & Resource Planner (Emergency Route Planner, Team & Relief Package Planner, Road Network Status, Essential Corridors), Alerts/Roads/Facilities management, Units & Directory (create field units, add hospitals, edit settings), and plain-English Activity Log.
- **Photo Evidence Verification & Security:**
  - Accepts genuine **JPEG / PNG / WEBP** photos verified via binary file signatures, stored under random UUID filenames (`uploads/`, git-ignored) with **SHA-256** integrity checksums and role-gated serving (`nosniff`, `CSP: sandbox`).
  - PBKDF2 salted password hashing, `HttpOnly` / `SameSite=Lax` sessions, login rate limiting, strict role guards, XSS escaping, CSV formula protection.

## Quick Start

```powershell
python -m pip install -r requirements.txt
python app.py
```

Or double-click `Run_ResQFlow.bat`, open `http://127.0.0.1:5000`, and create your administrator account on the first-run setup screen.

## Running Automated Tests

```powershell
node --check frontend\script.js
python -m compileall -q config.py db.py seed.py evidence.py app.py graph_engine.py dijkstra_engine.py priority_engine.py unionfind_engine.py optimisation_engine.py
python -m unittest discover -s tests -p "test_*.py" -v
```
