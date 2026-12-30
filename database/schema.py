"""Versioned SQLite migrations. Each upgrade is applied as one transaction."""

MIGRATIONS = [
    """
    CREATE TABLE sequences (day TEXT PRIMARY KEY, value INTEGER NOT NULL);
    CREATE TABLE sessions (
        id TEXT PRIMARY KEY, start TEXT NOT NULL, end TEXT, status TEXT NOT NULL,
        compliance TEXT NOT NULL, entries INTEGER, exits INTEGER, count INTEGER,
        cards INTEGER, faces INTEGER, branch TEXT, device_id TEXT, state TEXT NOT NULL,
        report TEXT, CHECK (entries >= exits AND exits >= 0)
    );
    CREATE UNIQUE INDEX only_active ON sessions(status) WHERE status='ACTIVE';
    CREATE INDEX sessions_start ON sessions(start DESC);
    CREATE TABLE persons (
        session_id TEXT REFERENCES sessions ON DELETE CASCADE, id TEXT,
        arrived TEXT, person_path TEXT, status TEXT, PRIMARY KEY(session_id,id)
    );
    CREATE TABLE captures (
        session_id TEXT, person_id TEXT, kind TEXT, captured TEXT NOT NULL, path TEXT NOT NULL,
        PRIMARY KEY(session_id,person_id,kind),
        FOREIGN KEY(session_id,person_id) REFERENCES persons ON DELETE CASCADE
    );
    CREATE TABLE sop_events (
        id TEXT PRIMARY KEY, session_id TEXT REFERENCES sessions ON DELETE CASCADE,
        name TEXT, time TEXT, status TEXT, person TEXT, evidence TEXT, remarks TEXT
    );
    CREATE INDEX sop_session ON sop_events(session_id);
    CREATE TABLE entry_exit_events (
        id TEXT PRIMARY KEY REFERENCES sop_events ON DELETE CASCADE,
        session_id TEXT REFERENCES sessions ON DELETE CASCADE, direction TEXT, time TEXT,
        track INTEGER, evidence TEXT, occupancy INTEGER, stay REAL, reliable INTEGER
    );
    CREATE TABLE alerts (
        id TEXT PRIMARY KEY, session_id TEXT REFERENCES sessions ON DELETE CASCADE,
        time TEXT, name TEXT, status TEXT, remarks TEXT
    );
    CREATE INDEX alerts_session ON alerts(session_id);
    CREATE TABLE camera_settings (name TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE application_settings (name TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE model_settings (name TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE audit_logs (
        id INTEGER PRIMARY KEY, time TEXT, action TEXT, reference TEXT
    );
    """
]


from .enterprise_schema import SQL

MIGRATIONS.append(SQL)

# Phase 2 operational configuration.  These tables are deliberately additive:
# legacy sessions and enterprise records remain untouched and readable.
MIGRATIONS.append("""
CREATE TABLE phase2_camera_config(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, zone_id TEXT, config TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1, created TEXT NOT NULL, updated TEXT NOT NULL
);
CREATE TABLE phase2_zone_config(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, zone_type TEXT NOT NULL,
    camera_id TEXT UNIQUE, rfid_reader_id TEXT, config TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1, created TEXT NOT NULL, updated TEXT NOT NULL
);
CREATE TABLE phase2_roi_config(
    id TEXT PRIMARY KEY, camera_id TEXT NOT NULL, zone_id TEXT NOT NULL,
    kind TEXT NOT NULL, points TEXT NOT NULL, updated TEXT NOT NULL
);
CREATE TABLE phase2_rfid_config(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, zone_id TEXT, config TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1, updated TEXT NOT NULL
);
CREATE TABLE phase2_health_events(
    id TEXT PRIMARY KEY, component TEXT NOT NULL, status TEXT NOT NULL,
    observed TEXT NOT NULL, details TEXT NOT NULL, time TEXT NOT NULL
);
CREATE TABLE phase2_manual_corrections(
    id TEXT PRIMARY KEY, subject TEXT NOT NULL, previous_value TEXT NOT NULL,
    corrected_value TEXT NOT NULL, reason TEXT NOT NULL, operator TEXT NOT NULL,
    time TEXT NOT NULL, evidence TEXT NOT NULL DEFAULT ''
);
CREATE INDEX phase2_health_time ON phase2_health_events(time);
""")


MIGRATIONS.append("""
CREATE TABLE combined_sessions(
 id TEXT PRIMARY KEY, zone_id TEXT NOT NULL, start TEXT NOT NULL, end TEXT,
 entries INTEGER NOT NULL DEFAULT 0, exits INTEGER NOT NULL DEFAULT 0,
 peak INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, report TEXT
);
CREATE UNIQUE INDEX combined_active ON combined_sessions(zone_id) WHERE end IS NULL;
CREATE TABLE visit_sessions(visit_id TEXT PRIMARY KEY REFERENCES visits(id), session_id TEXT REFERENCES combined_sessions(id));
CREATE TABLE occupancy_baselines(zone_id TEXT PRIMARY KEY REFERENCES zones(id), value INTEGER NOT NULL CHECK(value>=0), known INTEGER NOT NULL, time TEXT NOT NULL);
CREATE TABLE tag_registry(uid TEXT PRIMARY KEY REFERENCES rfid_credentials(uid), label TEXT NOT NULL, enabled INTEGER NOT NULL);
CREATE TABLE rfid_presence(reader_id TEXT NOT NULL REFERENCES rfid_readers(id), uid TEXT NOT NULL,
 first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, read_count INTEGER NOT NULL,
 status TEXT NOT NULL, antenna TEXT, strength REAL, PRIMARY KEY(reader_id,uid));
CREATE TABLE evidence_samples(evidence_id TEXT PRIMARY KEY REFERENCES evidence_records(id),
 camera_id TEXT NOT NULL, score REAL NOT NULL, digest TEXT NOT NULL, event_id TEXT,
 UNIQUE(event_id,camera_id,digest));
CREATE TABLE configuration_history(id TEXT PRIMARY KEY, subject TEXT NOT NULL, time TEXT NOT NULL, config TEXT NOT NULL);
""")


MIGRATIONS.append("""
CREATE TABLE recordings(id TEXT PRIMARY KEY, session_id TEXT, camera_id TEXT NOT NULL,
 start TEXT NOT NULL, end TEXT, path TEXT NOT NULL, status TEXT NOT NULL,
 kind TEXT NOT NULL, dropped INTEGER NOT NULL DEFAULT 0);
CREATE INDEX recording_session ON recordings(session_id);
""")


MIGRATIONS.append("""
CREATE TABLE monitoring_sessions(
    id TEXT PRIMARY KEY,
    start TEXT NOT NULL,
    end TEXT,
    duration REAL,
    entries INTEGER NOT NULL DEFAULT 0,
    exits INTEGER NOT NULL DEFAULT 0,
    peak_occupancy INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    violations INTEGER NOT NULL DEFAULT 0,
    report TEXT
);
CREATE INDEX monitoring_sessions_start ON monitoring_sessions(start DESC);
CREATE TABLE monitoring_session_links(
    session_id TEXT NOT NULL REFERENCES monitoring_sessions(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    record_id TEXT NOT NULL,
    PRIMARY KEY(session_id, kind, record_id)
);
""")


MIGRATIONS.append("""
CREATE INDEX IF NOT EXISTS rfid_reads_time_reader ON rfid_reads(time DESC,reader_id);
CREATE INDEX IF NOT EXISTS rfid_reads_uid_time ON rfid_reads(uid,time DESC);
CREATE INDEX IF NOT EXISTS rfid_presence_status ON rfid_presence(reader_id,status,last_seen);
""")

MIGRATIONS.append("""
ALTER TABLE monitoring_sessions ADD COLUMN mode TEXT NOT NULL DEFAULT 'Legacy Monitoring';
CREATE INDEX monitoring_sessions_mode_start ON monitoring_sessions(mode,start DESC);
""")

def migrate(conn):
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > len(MIGRATIONS):
        raise RuntimeError("Database created with a newer version of this application")
    for number, sql in enumerate(MIGRATIONS[version:], start=version + 1):
        conn.executescript(f"BEGIN IMMEDIATE;\n{sql}\nPRAGMA user_version={number};\nCOMMIT;")
