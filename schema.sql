-- ResQFlow 3.0 — Government-Grade Relational Schema (SQLite 3 WAL / PostgreSQL-ready DDL)
-- 10 normalized tables with strict foreign keys, CHECK constraints, and covering indexes.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    username       TEXT PRIMARY KEY,
    password_hash  TEXT NOT NULL,
    role           TEXT NOT NULL CHECK(role IN ('admin', 'volunteer', 'user')),
    full_name      TEXT NOT NULL DEFAULT '',
    phone          TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL,
    last_login_at  TEXT
);

CREATE TABLE IF NOT EXISTS volunteers (
    id             TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    skill_group    TEXT NOT NULL,
    location       TEXT NOT NULL,
    is_available   INTEGER NOT NULL DEFAULT 1 CHECK(is_available IN (0, 1)),
    assigned_to    INTEGER,
    mission_stage  TEXT NOT NULL DEFAULT 'Standby' CHECK(mission_stage IN ('Standby', 'EnRoute', 'OnScene', 'Stabilized')),
    admin_message  TEXT,
    gps_lat        REAL,
    gps_lon        REAL,
    gps_updated_at TEXT
);

CREATE TABLE IF NOT EXISTS disasters (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    tracking_code     TEXT UNIQUE,
    type              TEXT NOT NULL,
    severity          INTEGER NOT NULL CHECK(severity BETWEEN 1 AND 10),
    is_emergency      INTEGER NOT NULL DEFAULT 0 CHECK(is_emergency IN (0, 1)),
    people_affected   INTEGER NOT NULL DEFAULT 1 CHECK(people_affected >= 0),
    volunteers_needed INTEGER NOT NULL DEFAULT 1 CHECK(volunteers_needed BETWEEN 1 AND 50),
    supplies_needed   TEXT NOT NULL DEFAULT '',
    description       TEXT NOT NULL DEFAULT '',
    reported_by       TEXT NOT NULL,
    location          TEXT NOT NULL,
    status            TEXT NOT NULL DEFAULT 'Pending' CHECK(status IN ('Pending', 'Verified', 'InProgress', 'OnScene', 'Resolved')),
    sla_minutes       INTEGER NOT NULL DEFAULT 60,
    verified_by       TEXT,
    closure_notes     TEXT,
    created_at        TEXT NOT NULL,
    created_epoch     REAL NOT NULL,
    resolved_at       TEXT
);

CREATE TABLE IF NOT EXISTS disaster_assignments (
    disaster_id   INTEGER NOT NULL REFERENCES disasters(id) ON DELETE CASCADE,
    volunteer_id  TEXT NOT NULL REFERENCES volunteers(id) ON DELETE CASCADE,
    assigned_at   TEXT NOT NULL,
    PRIMARY KEY (disaster_id, volunteer_id)
);

CREATE TABLE IF NOT EXISTS volunteer_updates (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    disaster_id   INTEGER NOT NULL REFERENCES disasters(id) ON DELETE CASCADE,
    volunteer_id  TEXT NOT NULL,
    priority      TEXT NOT NULL DEFAULT 'Normal' CHECK(priority IN ('Normal', 'Crisis', 'Casualty')),
    description   TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS incident_timeline (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    disaster_id   INTEGER NOT NULL REFERENCES disasters(id) ON DELETE CASCADE,
    stage         TEXT NOT NULL,
    actor         TEXT NOT NULL,
    actor_role    TEXT NOT NULL,
    note          TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS blocked_roads (
    loc_a       TEXT NOT NULL,
    loc_b       TEXT NOT NULL,
    blocked_by  TEXT NOT NULL,
    reason      TEXT NOT NULL DEFAULT 'Administrative closure',
    blocked_at  TEXT NOT NULL,
    PRIMARY KEY (loc_a, loc_b)
);

CREATE TABLE IF NOT EXISTS shelters (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL UNIQUE,
    kind          TEXT NOT NULL CHECK(kind IN ('Shelter', 'Hospital', 'Relief Camp')),
    location      TEXT NOT NULL,
    capacity      INTEGER NOT NULL CHECK(capacity > 0),
    occupied      INTEGER NOT NULL DEFAULT 0 CHECK(occupied >= 0),
    contact_phone TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'Open' CHECK(status IN ('Open', 'Full', 'Closed')),
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS public_alerts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    title           TEXT NOT NULL,
    message         TEXT NOT NULL,
    severity        TEXT NOT NULL CHECK(severity IN ('Info', 'Warning', 'Critical')),
    target_location TEXT NOT NULL DEFAULT 'All Sectors',
    issued_by       TEXT NOT NULL,
    is_active       INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
    created_at      TEXT NOT NULL,
    expires_at      TEXT
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    actor       TEXT NOT NULL,
    actor_role  TEXT NOT NULL,
    action      TEXT NOT NULL,
    target      TEXT NOT NULL DEFAULT '',
    details     TEXT NOT NULL DEFAULT '',
    ip_address  TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);

-- Indexes for fast operational queries
CREATE INDEX IF NOT EXISTS idx_disasters_status ON disasters(status);
CREATE INDEX IF NOT EXISTS idx_disasters_reported_by ON disasters(reported_by);
CREATE INDEX IF NOT EXISTS idx_timeline_disaster ON incident_timeline(disaster_id, id);
CREATE INDEX IF NOT EXISTS idx_updates_disaster ON volunteer_updates(disaster_id, id);
CREATE INDEX IF NOT EXISTS idx_alerts_active ON public_alerts(is_active, created_at);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs(id DESC);
