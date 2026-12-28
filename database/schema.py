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


def migrate(conn):
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > len(MIGRATIONS):
        raise RuntimeError("Database created with a newer version of this application")
    for number, sql in enumerate(MIGRATIONS[version:], start=version + 1):
        conn.executescript(f"BEGIN IMMEDIATE;\n{sql}\nPRAGMA user_version={number};\nCOMMIT;")
