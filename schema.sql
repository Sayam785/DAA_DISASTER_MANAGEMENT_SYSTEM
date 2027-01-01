-- ResQFlow Production Schema — Dehradun District Emergency Operations Center
-- 17 normalized relational tables with strict foreign keys, CHECK constraints, and indexes.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS app_settings (
    key          TEXT PRIMARY KEY,
    value        TEXT NOT NULL,
    description  TEXT NOT NULL DEFAULT '',
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS locations (
    name        TEXT PRIMARY KEY,
    lat         REAL NOT NULL CHECK(lat BETWEEN -90 AND 90),
    lon         REAL NOT NULL CHECK(lon BETWEEN -180 AND 180),
    zone_code   TEXT NOT NULL DEFAULT '',
    landmark    TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS roads (
    loc_a          TEXT NOT NULL REFERENCES locations(name) ON DELETE CASCADE,
    loc_b          TEXT NOT NULL REFERENCES locations(name) ON DELETE CASCADE,
    road_name      TEXT NOT NULL DEFAULT '',
    distance_km    REAL NOT NULL CHECK(distance_km > 0),
    typical_min    REAL NOT NULL DEFAULT 5.0 CHECK(typical_min > 0),
    geometry_json  TEXT NOT NULL DEFAULT '[]',
    created_at     TEXT NOT NULL,
    CHECK(loc_a < loc_b),
    PRIMARY KEY (loc_a, loc_b)
);

CREATE TABLE IF NOT EXISTS skill_groups (
    name         TEXT PRIMARY KEY,
    value_score  INTEGER NOT NULL CHECK(value_score > 0),
    cost_units   INTEGER NOT NULL CHECK(cost_units > 0),
    description  TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS disaster_categories (
    name                  TEXT PRIMARY KEY,
    default_budget        INTEGER NOT NULL DEFAULT 10 CHECK(default_budget > 0),
    preferred_skills_json TEXT NOT NULL DEFAULT '[]',
    default_sla_min       INTEGER NOT NULL DEFAULT 60 CHECK(default_sla_min > 0),
    is_active             INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1))
);

CREATE TABLE IF NOT EXISTS supply_catalog (
    name          TEXT PRIMARY KEY,
    value_score   INTEGER NOT NULL CHECK(value_score > 0),
    weight_units  INTEGER NOT NULL CHECK(weight_units > 0),
    unit_label    TEXT NOT NULL DEFAULT 'kit'
);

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
    agency_type    TEXT NOT NULL DEFAULT 'Emergency Unit',
    location       TEXT NOT NULL,
    address        TEXT NOT NULL DEFAULT '',
    phone          TEXT NOT NULL DEFAULT '',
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
    status            TEXT NOT NULL DEFAULT 'Pending' CHECK(status IN ('Pending', 'Verified', 'InProgress', 'OnScene', 'Resolved', 'Rejected')),
    sla_minutes       INTEGER NOT NULL DEFAULT 60,
    verified_by       TEXT,
    rejection_reason  TEXT,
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

CREATE TABLE IF NOT EXISTS incident_evidence (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    disaster_id      INTEGER NOT NULL REFERENCES disasters(id) ON DELETE CASCADE,
    uploaded_by      TEXT NOT NULL,
    uploader_role    TEXT NOT NULL CHECK(uploader_role IN ('user', 'volunteer', 'admin')),
    stored_filename  TEXT NOT NULL UNIQUE,
    original_name    TEXT NOT NULL,
    mime_type        TEXT NOT NULL CHECK(mime_type IN ('image/jpeg', 'image/png', 'image/webp')),
    byte_size        INTEGER NOT NULL CHECK(byte_size > 0),
    sha256_hash      TEXT NOT NULL,
    evidence_kind    TEXT NOT NULL CHECK(evidence_kind IN ('report_proof', 'scene_proof', 'closure_proof')),
    caption          TEXT NOT NULL DEFAULT '',
    uploaded_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS blocked_roads (
    loc_a       TEXT NOT NULL,
    loc_b       TEXT NOT NULL,
    blocked_by  TEXT NOT NULL,
    reason      TEXT NOT NULL DEFAULT 'Road closed',
    blocked_at  TEXT NOT NULL,
    PRIMARY KEY (loc_a, loc_b)
);

CREATE TABLE IF NOT EXISTS shelters (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL UNIQUE,
    kind          TEXT NOT NULL CHECK(kind IN ('Hospital', 'Relief Camp', 'Shelter', 'Staging Ground')),
    location      TEXT NOT NULL,
    address       TEXT NOT NULL DEFAULT '',
    lat           REAL,
    lon           REAL,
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
    target_location TEXT NOT NULL DEFAULT 'All Areas',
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

CREATE INDEX IF NOT EXISTS idx_disasters_status ON disasters(status);
CREATE INDEX IF NOT EXISTS idx_disasters_reported_by ON disasters(reported_by);
CREATE INDEX IF NOT EXISTS idx_timeline_disaster ON incident_timeline(disaster_id, id);
CREATE INDEX IF NOT EXISTS idx_updates_disaster ON volunteer_updates(disaster_id, id);
CREATE INDEX IF NOT EXISTS idx_evidence_disaster ON incident_evidence(disaster_id, id);
CREATE INDEX IF NOT EXISTS idx_alerts_active ON public_alerts(is_active, created_at);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs(id DESC);
