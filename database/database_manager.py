"""Local journal and normalized session records. Never share SQLite connections across threads."""
from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import sqlite3

from .schema import migrate, MIGRATIONS


class Database:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.directory / "vault.sqlite3"
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if 0 < version < len(MIGRATIONS):
                backup_path = self.directory / f'vault.pre-v{version+1}.{datetime.now().strftime("%Y%m%d%H%M%S%f")}.sqlite3'
                backup = sqlite3.connect(backup_path)
                try:
                    db.backup(backup)
                finally:
                    backup.close()
            migrate(db)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=8)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def next_id(self, now):
        day = now.strftime("%Y%m%d")
        with self.connect() as db:
            seq, = db.execute(
                "INSERT INTO sequences VALUES (?,1) ON CONFLICT(day) DO UPDATE "
                "SET value=value+1 RETURNING value", (day,)
            ).fetchone()
        return f"VLT-{day}-{seq:04d}"

    def save_settings(self, cfg):
        with self.connect() as db:
            for section, table in (("system", "application_settings"), ("roi", "application_settings"),
                                   ("cameras", "camera_settings"), ("models", "model_settings")):
                db.executemany(f"INSERT OR REPLACE INTO {table} VALUES (?,?)",
                               [(section + "." + k, json.dumps(v)) for k, v in cfg[section].items()])

    def save(self, s):
        people = s["persons"]
        sid = s["id"]
        with self.connect() as db:
            db.execute(
                """INSERT INTO sessions(id,start,end,status,compliance,entries,exits,count,cards,faces,
                   branch,device_id,state) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET end=excluded.end,status=excluded.status,
                   compliance=excluded.compliance,entries=excluded.entries,exits=excluded.exits,
                   count=excluded.count,cards=excluded.cards,faces=excluded.faces,state=excluded.state""",
                (sid, s["start"], s["end"], s["status"], s["compliance"], s["entries"], s["exits"],
                 len(people), sum(bool(p["card_path"]) for p in people),
                 sum(bool(p["face_path"]) for p in people), s["branch"], s["device_id"], json.dumps(s)))
            for p in people:
                db.execute("INSERT INTO persons VALUES (?,?,?,?,?) ON CONFLICT(session_id,id) "
                           "DO UPDATE SET person_path=excluded.person_path,status=excluded.status",
                           (sid, p["id"], p["arrived"], p["person_path"], p["status"]))
                for kind in ("face", "card"):
                    if p[kind + "_path"]:
                        db.execute("INSERT OR IGNORE INTO captures VALUES (?,?,?,?,?)",
                                   (sid, p["id"], kind, p[kind + "_time"], p[kind + "_path"]))
            db.executemany("INSERT OR IGNORE INTO sop_events VALUES "
                           "(:id,:session_id,:name,:time,:status,:person,:evidence,:remarks)", s["events"])
            db.executemany("INSERT OR IGNORE INTO entry_exit_events VALUES "
                           "(:id,:session_id,:direction,:time,:track,:evidence,:occupancy,:stay,:reliable)",
                           s["crossings"])
            db.executemany("INSERT OR IGNORE INTO alerts VALUES "
                           "(:id,:session_id,:time,:name,:status,:remarks)", s["alerts"])

    def get(self, sid=None):
        with self.connect() as db:
            row = (db.execute("SELECT state FROM sessions WHERE id=?", (sid,)) if sid
                   else db.execute("SELECT state FROM sessions WHERE status='ACTIVE'")).fetchone()
            return json.loads(row[0]) if row else None

    def history(self, search="", start="", end="", compliance="", status="", alerts=""):
        query = """SELECT id,start,end,status,compliance,entries,exits,count,cards,faces,report,
            (SELECT COUNT(*) FROM alerts WHERE session_id=sessions.id) AS alert_count FROM sessions
            WHERE instr(lower(id),lower(?))>0 AND substr(start,1,10) BETWEEN ? AND ?"""
        params = [search, start, end or "9999-12-31"]
        for key, value in (("compliance", compliance), ("status", status)):
            if value:
                query += f" AND {key}=?"
                params.append(value)
        if alerts:
            query += " AND alert_count" + (">0" if alerts == "With alerts" else "=0")
        with self.connect() as db:
            return [dict(row) for row in db.execute(query + " ORDER BY start DESC, id DESC", params)]

    def alerts(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM alerts ORDER BY rowid DESC")]

    def mark_report(self, sid, path):
        with self.connect() as db:
            db.execute("UPDATE sessions SET report=? WHERE id=?", (str(path), sid))

    def audit(self, action, reference=""):
        with self.connect() as db:
            db.execute("INSERT INTO audit_logs(time,action,reference) VALUES (?,?,?)",
                       (datetime.now().astimezone().isoformat(), action, reference))

    def expired(self, cutoff):
        with self.connect() as db:
            return [row[0] for row in db.execute(
                "SELECT id FROM sessions WHERE julianday(end)<julianday(?)", (cutoff.isoformat(),))]

    def delete_closed(self, sid):
        with self.connect() as db:
            row = db.execute('SELECT state FROM sessions WHERE id=? AND end IS NOT NULL', (sid,)).fetchone()
            if row:
                db.execute('INSERT INTO audit_logs(time,action,reference) VALUES (?,?,?)',
                           (datetime.now().astimezone().isoformat(), 'SESSION_RETENTION_ARCHIVE', row[0]))
            db.execute("DELETE FROM sessions WHERE id=? AND end IS NOT NULL", (sid,))
