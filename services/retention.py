"""Opt-in category retention; never remove observations or active-session files."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from services.evidence_service import _safe
from services.operational_settings import load


def cleanup(db,at=None):
    policy=load(db)['storage']
    if not policy['cleanup_enabled']:return 0
    at=at or datetime.now(timezone.utc)
    removed=0
    with db.connect() as conn:
        evidence=conn.execute('SELECT e.* FROM evidence_records e WHERE available=1 AND NOT EXISTS '
            '(SELECT 1 FROM visits v WHERE v.journey_id=e.journey_id AND v.exit IS NULL) ORDER BY e.time LIMIT 200').fetchall()
        videos=conn.execute("SELECT * FROM recordings r WHERE status='COMPLETE' AND NOT EXISTS "
            '(SELECT 1 FROM combined_sessions s WHERE s.id=r.session_id AND s.end IS NULL) ORDER BY start LIMIT 200').fetchall()
    def expired(stamp,days):
        when=datetime.fromisoformat(stamp)
        if when.tzinfo is None:return False
        return when<at-timedelta(days=days)
    def remove(relative,folder):
        raw=Path(relative)
        if raw.is_absolute():
            try:raw=raw.relative_to(db.directory)
            except ValueError:return False
        if '..' in raw.parts or not raw.parts or raw.parts[0]!=folder:return False
        path=db.directory
        for part in raw.parts:path=_safe(path/part)
        path.unlink(missing_ok=True)
        return True
    for item in evidence:
        days=policy['violation_days'] if item['kind']=='violation' else policy['normal_days']
        if expired(item['time'],days) and remove(item['path'],'sessions'):
            with db.connect() as conn:conn.execute('UPDATE evidence_records SET available=0 WHERE id=?',(item['id'],))
            db.audit('RETENTION_EVIDENCE_EXPIRED',item['id']);removed+=1
    for item in videos:
        days=policy['annotated_days'] if item['kind']=='ANNOTATED' else policy['original_days']
        if item['end'] and expired(item['end'],days) and remove(item['path'],'sessions'):
            with db.connect() as conn:conn.execute("UPDATE recordings SET status='EXPIRED' WHERE id=?",(item['id'],))
            db.audit('RETENTION_VIDEO_EXPIRED',item['id']);removed+=1
    with db.connect() as conn:
        reports=conn.execute('SELECT id,end,report FROM combined_sessions WHERE end IS NOT NULL AND report IS NOT NULL').fetchall()
    for item in reports:
        if expired(item['end'],policy['report_days']) and Path(item['report']).is_file() and remove(item['report'],'reports'):
            db.audit('RETENTION_REPORT_EXPIRED',item['id']);removed+=1
    return removed
