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

    def next_monitoring_id(self, now):
        local = now.astimezone()
        day = local.strftime("%Y%m%d")
        key = "MON:" + day
        with self.connect() as db:
            seq, = db.execute(
                "INSERT INTO sequences VALUES (?,1) ON CONFLICT(day) DO UPDATE "
                "SET value=value+1 RETURNING value", (key,)
            ).fetchone()
        return f"MON-{day}-{seq:04d}"

    def start_monitoring_session(self, sid, at, occupancy=0, mode='Unified Monitoring'):
        stamp = at.astimezone().isoformat()
        with self.connect() as db:
            for row in db.execute("SELECT id, start FROM monitoring_sessions WHERE end IS NULL").fetchall():
                dur = max(0.0, (at.astimezone() - datetime.fromisoformat(row["start"]).astimezone()).total_seconds())
                db.execute(
                    "UPDATE monitoring_sessions SET end=?, duration=?, status='INTERRUPTED' WHERE id=?",
                    (stamp, dur, row["id"]),
                )
            db.execute(
                "INSERT INTO monitoring_sessions(id, start, entries, exits, peak_occupancy, status, violations, mode) "
                "VALUES (?, ?, 0, 0, ?, 'ACTIVE', 0, ?)",
                (sid, stamp, max(0, int(occupancy)), mode),
            )

    def update_monitoring_session(self, sid, *, entries=None, exits=None, peak=None, violations=None):
        if not sid:
            return
        with self.connect() as db:
            row = db.execute("SELECT entries, exits, peak_occupancy, violations FROM monitoring_sessions WHERE id=?", (sid,)).fetchone()
            if not row:
                return
            db.execute(
                "UPDATE monitoring_sessions SET entries=?, exits=?, peak_occupancy=?, violations=? WHERE id=?",
                (
                    row["entries"] if entries is None else int(entries),
                    row["exits"] if exits is None else int(exits),
                    row["peak_occupancy"] if peak is None else max(row["peak_occupancy"], int(peak)),
                    row["violations"] if violations is None else int(violations),
                    sid,
                ),
            )

    def end_monitoring_session(self, sid, at, status="COMPLETED"):
        if not sid:
            return
        local_end = at.astimezone()
        with self.connect() as db:
            row = db.execute("SELECT start FROM monitoring_sessions WHERE id=?", (sid,)).fetchone()
            if not row:
                return
            dur = max(0.0, (local_end - datetime.fromisoformat(row["start"]).astimezone()).total_seconds())
            db.execute(
                "UPDATE monitoring_sessions SET end=?, duration=?, status=? WHERE id=?",
                (local_end.isoformat(), dur, status, sid),
            )

    def link_monitoring_record(self, sid, kind, record_id):
        if not sid or not record_id:
            return
        with self.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO monitoring_session_links VALUES (?, ?, ?)",
                (sid, kind, str(record_id)),
            )

    def mark_monitoring_report(self, sid, path):
        with self.connect() as db:
            db.execute("UPDATE monitoring_sessions SET report=? WHERE id=?", (str(path), sid))

    def monitoring_history(self, search="", start="", end="", status="", mode=""):
        query = "SELECT * FROM monitoring_sessions WHERE instr(lower(id), lower(?))>0"
        params = [search]
        if status:
            query += " AND status=?"
            params.append(status)
        if mode:
            query += " AND mode=?"
            params.append(mode)
        query += " ORDER BY start DESC, id DESC"
        with self.connect() as db:
            rows = [dict(r) for r in db.execute(query, params)]
        filtered = []
        for row in rows:
            local_start = datetime.fromisoformat(row["start"]).astimezone()
            local_date = local_start.date().isoformat()
            if start and local_date < start:
                continue
            if end and local_date > end:
                continue
            if row["end"]:
                local_end = datetime.fromisoformat(row["end"]).astimezone()
                end_date = local_end.date().isoformat()
                end_time = local_end.strftime("%H:%M:%S")
                dur = row["duration"] if row["duration"] is not None else max(0.0, (local_end - local_start).total_seconds())
            else:
                end_date = ""
                end_time = ""
                dur = row["duration"]
            row.update(
                start_date=local_date,
                start_time=local_start.strftime("%H:%M:%S"),
                end_date=end_date,
                end_time=end_time,
                duration_seconds=dur,
                report_available="Available" if row.get("report") and Path(row["report"]).is_file() else "Not generated",
            )
            filtered.append(row)
        return filtered

    def get_monitoring_session(self, sid):
        with self.connect() as db:
            row = db.execute("SELECT * FROM monitoring_sessions WHERE id=?", (sid,)).fetchone()
            if not row:
                return None
            session = dict(row)
            links = db.execute("SELECT kind, record_id FROM monitoring_session_links WHERE session_id=?", (sid,)).fetchall()
            by_kind = {}
            for link in links:
                by_kind.setdefault(link["kind"], []).append(link["record_id"])
            start, end = session["start"], session["end"] or datetime.now().astimezone().isoformat()

            def _fetch(table, kind, time_col="time"):
                ids = by_kind.get(kind, [])
                if ids:
                    marks = ",".join("?" for _ in ids)
                    return [dict(r) for r in db.execute(f"SELECT * FROM {table} WHERE id IN ({marks}) ORDER BY rowid", ids)]
                return [dict(r) for r in db.execute(f"SELECT * FROM {table} WHERE {time_col}>=? AND {time_col}<=? ORDER BY rowid", (start, end))]

            events = _fetch("tracking_events", "event")
            snapshots = _fetch("evidence_records", "evidence")
            reads = _fetch("rfid_reads", "rfid") if session.get('mode') == 'Legacy Monitoring' else [
                dict(r) for r in db.execute("SELECT r.* FROM rfid_reads r JOIN monitoring_session_links l ON l.record_id=r.id AND l.kind='rfid' WHERE l.session_id=? ORDER BY r.time", (sid,))]
            visits = _fetch("visits", "visit", "entry")
            violations = _fetch("violations", "violation")
        return dict(session=session, events=events, snapshots=snapshots, reads=reads, visits=visits, violations=violations)
