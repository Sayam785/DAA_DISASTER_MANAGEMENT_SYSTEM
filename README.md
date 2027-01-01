# ResQFlow 2.0

[![CI](https://github.com/Sayam785/DAA_DISASTER_MANAGEMENT_SYSTEM/actions/workflows/ci.yml/badge.svg)](https://github.com/Sayam785/DAA_DISASTER_MANAGEMENT_SYSTEM/actions/workflows/ci.yml)

End-to-end disaster response and route optimization platform built for **Dehradun's road network** using **Python Flask**, **SQLite (WAL)**, **Leaflet**, and classical **Design & Analysis of Algorithms**.

## Algorithms Implemented (Integrated End to End)
| Algorithm | Module | Complexity | Role in ResQFlow |
|---|---|---|---|
| Weighted Undirected Graph (Adjacency List) | `graph_engine.py` | `O(V + E)` space | Deduplicated 10-node, 17-edge Dehradun city network |
| Max-Heap Priority Queue (lazy deletion) | `priority_engine.py` | `O(log n)` push/pop | Orders active incidents by Emergency > Severity > Time |
| Dijkstra Shortest Path | `dijkstra_engine.py` | `O((V + E) log V)` | Optimal volunteer-to-incident routes & smart auto-dispatch |
| A\* Search (Haversine heuristic) | `dijkstra_engine.py` | `O((V + E) log V)` worst | Side-by-side comparison vs Dijkstra (nodes explored & path cost) |
| 0/1 Knapsack DP vs Greedy Ratio | `optimisation_engine.py` | `O(n · W)` vs `O(n log n)` | Optimal responder/supply selection under budget with optimality gap |
| Disjoint Set Union (Path Compression + Rank) | `unionfind_engine.py` | `O(α(n))` amortized | Live connectivity & isolated-zone detection during road blocks |
| Kruskal's Minimum Spanning Tree | `unionfind_engine.py` | `O(E log E)` | Minimum-km emergency backbone drawn directly on the map |
| Tarjan's Bridge Finding | `graph_engine.py` | `O(V + E)` | Highlights single-point-of-failure roads on the live map |

## Key Engineering Upgrades (v2.0)
- **Persistent SQLite database** (`resqflow.db` auto-seeded on first start) replacing volatile in-memory dicts.
- **Role-based authentication** (`admin`, `volunteer`, `user`) with **Werkzeug password hashing**, `HttpOnly`/`SameSite=Lax` sessions, and registration.
- **Smart auto-assignment**: dispatches the nearest reachable available responders ranked by **Dijkstra road distance + skill-group affinity**.
- **Security fixes**: removed hardcoded `debug=True`/`0.0.0.0`, added server-side role checks, and escaped all user content in the frontend to prevent XSS.
- **Cleanup**: removed duplicate graph edges, unused CSS, and stray unrelated files (`pranav.html`, `.vscode/settings.json`).

## Quick Start
```powershell
pip install -r requirements.txt
python app.py
```
Open **`http://127.0.0.1:5000`** *(or double-click `Run_ResQFlow.bat` on Windows)*.

### Demo Accounts (seeded once on empty DB)
- **Admin:** `admin` / `admin123`
- **Volunteers:** `v101`–`v120` / `1234`
- **Citizens:** `user1`–`user5` / `1234` *(or register a new account)*

## Running Tests
```powershell
python -m unittest discover -s tests -p "test_*.py" -v
```
