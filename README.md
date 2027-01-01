# ResQFlow 4.0 — Real-Project Emergency Operations Center (Zero-Hardcode + Photo Proof)

A clean, database-driven, role-segregated emergency response & DAA optimization platform built with **Flask**, **SQLite 3 (WAL + Foreign Keys, PostgreSQL-ready DDL)**, **OpenStreetMap + Leaflet**, and **SHA-256 verified photo evidence**.

## Key Upgrades in 4.0

- **Zero Hardcoded Config, Graph, or Catalogs:** Sectors (`locations`), roads (`roads`), skill costs (`skill_groups`), emergency categories & SLA budgets (`disaster_categories`), supply weights (`supply_catalog`), helplines/speed/photo policy (`app_settings`), and runtime secrets (`.env`) are all DB/env-driven.
- **Secure Photo Proof & Anti-Hoax Verification:**
  - Citizens attach up to `max_evidence_per_report` genuine **JPEG / PNG / WEBP** photos (`report_proof`).
  - Responders attach **on-scene proof photos** (`scene_proof`).
  - Binary **magic-byte signature verification** rejects spoofed `.exe`/`.html`/`.svg` uploads.
  - Stored on disk under random **UUID filenames** (`uploads/`, git-ignored) with **SHA-256 chain-of-custody checksum**.
  - Streamed exclusively via RBAC-gated `GET /api/evidence/<id>` (`nosniff`, `Content-Security-Policy: sandbox`).
  - Admins inspect full-resolution photos in a lightbox modal and either **Verify** or **Reject / False Alarm** with a mandatory audit reason.
- **Strict 3-Role Isolation:**
  - **Citizen (`user`):** Report Emergency (with photo proof), My Reports, Safe Shelters (Dijkstra-ranked), Safety Advisories.
  - **Responder (`volunteer`):** Active Mission, Stage Progression (`En Route` → `On Scene` → `Stabilized`), Safe Route Map, On-Scene Photo Proof Upload, Field SitRep, Referral Shelters.
  - **Admin / EOC (`admin`):** Symmetrical 4×2 Command Overview + charts + CSV SitRep export, Triage & Proof Verification (Max-Heap + SLA), GIS Map, Alerts & Shelters, **Master Data & Settings CRUD** (add sectors, roads, shelters, responders, edit settings live), Pure DAA Lab, Audit Ledger & Live Introspected System Design.

## Modular Architecture

| File | Responsibility |
|---|---|
| `config.py` / `.env.example` | Environment configuration loader |
| `schema.sql` / `db.py` | **17 normalized relational tables**, WAL mode, non-destructive migration, live schema introspection |
| `seed.py` | Isolated bootstrap seed script (runs only on empty tables; zero fake incidents inserted) |
| `evidence.py` | Magic-byte validator, UUID storage, SHA-256 checksum, safe path resolution |
| `graph_engine.py`, `dijkstra_engine.py`, `priority_engine.py`, `unionfind_engine.py`, `optimisation_engine.py` | Pure parameterized algorithms (zero hardcoded city or catalog constants) |
| `app.py` | Flask API factory, strict RBAC, rate limiting, security headers, Master Data CRUD |

## Quick Start

```powershell
copy .env.example .env
python -m pip install -r requirements.txt
python app.py
```

Or double-click `Run_ResQFlow.bat`. Open `http://127.0.0.1:5000`.

### Default Bootstrap Accounts *(created only on empty DB via `seed.py`; override in `.env`)*
- **Admin / EOC:** `admin` / `admin123`
- **Responders:** `v101`–`v120` / `1234`
- **Citizens:** `user1`–`user5` / `1234` *(or self-register)*

## Tests

```powershell
node --check frontend\script.js
python -m compileall -q config.py db.py seed.py evidence.py app.py graph_engine.py dijkstra_engine.py priority_engine.py unionfind_engine.py optimisation_engine.py
python -m unittest discover -s tests -p "test_*.py" -v
```
