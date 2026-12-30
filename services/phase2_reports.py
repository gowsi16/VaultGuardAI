"""PDFs generated only from persisted observations; no external delivery."""
from datetime import datetime, timedelta
from pathlib import Path
from html import escape
import json
import os
import tempfile

from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,TableStyle,Image,PageBreak
from core.visit_details import visit_details


def export(db,kind,reference,path):
    styles=getSampleStyleSheet()
    story=[Paragraph('VaultGuardAI',styles['Title']),Paragraph(escape(kind.title()+' report — '+reference),styles['Heading2']),
        Paragraph('Generated '+datetime.now().astimezone().isoformat(),styles['Normal']),Spacer(1,12)]
    with db.connect() as conn:
        if kind=='monitoring':
            details=db.get_monitoring_session(reference)
            if not details:raise ValueError('Monitoring session not found.')
            session=details['session']
            start,end=session['start'],session['end'] or datetime.now().astimezone().isoformat()
            story.append(Paragraph(escape(
                f"Session {session['id']} | Mode: {session['mode']} | Status: {session['status']} | "
                f"Start: {datetime.fromisoformat(session['start']).astimezone().strftime('%Y-%m-%d %H:%M:%S %z')} | "
                f"End: {datetime.fromisoformat(session['end']).astimezone().strftime('%Y-%m-%d %H:%M:%S %z') if session['end'] else 'Active'} | "
                f"Entries: {session['entries']} | Exits: {session['exits']} | Peak occupancy: {session['peak_occupancy']}"
            ), styles['Normal']))
            visits=details['visits']
            events=details['events']
            violations=details['violations']
            evidence=details['snapshots']
            reads=details['reads']
            videos=[dict(r) for r in conn.execute('SELECT * FROM recordings WHERE start<=? AND (end IS NULL OR end>=?)',(end,start))]
            health=[dict(r) for r in conn.execute('SELECT * FROM phase2_health_events WHERE time>=? AND time<=? ORDER BY time',(start,end))]
        elif kind=='combined':
            session=conn.execute('SELECT * FROM combined_sessions WHERE id=?',(reference,)).fetchone()
            if not session:raise ValueError('Combined session not found.')
            visits=[dict(r) for r in conn.execute('SELECT v.* FROM visits v JOIN visit_sessions s ON s.visit_id=v.id WHERE s.session_id=?',(reference,))]
            start,end=session['start'],session['end'] or datetime.now().astimezone().isoformat()
            story.append(Paragraph(escape(json.dumps(dict(session),ensure_ascii=False)),styles['Normal']))
            story.append(Paragraph('Combined duration: '+str(round((datetime.fromisoformat(end)-datetime.fromisoformat(start)).total_seconds()))+' seconds',styles['Normal']))
        elif kind=='visit':
            visits=[dict(r) for r in conn.execute('SELECT * FROM visits WHERE id=?',(reference,))]
            if not visits:raise ValueError('Visit not found.')
            start,end=visits[0]['entry'],visits[0]['exit'] or datetime.now().astimezone().isoformat()
        else:
            date=datetime.fromisoformat(reference)
            if kind=='weekly':until=date+timedelta(days=7)
            elif kind=='monthly':until=(date.replace(day=28)+timedelta(days=4)).replace(day=1)
            else:until=date+timedelta(days=1)
            start,end=date.date().isoformat(),until.date().isoformat()
            visits=[dict(r) for r in conn.execute('SELECT * FROM visits WHERE entry>=? AND entry<?',(start,end))]
        if kind!='monitoring':
            events=[dict(r) for r in conn.execute('SELECT time,camera_id,journey_id,event,payload FROM tracking_events WHERE time>=? AND time<=? ORDER BY time',(start,end))]
            reads=[dict(r) for r in conn.execute('SELECT * FROM rfid_reads WHERE time>=? AND time<=? ORDER BY time',(start,end))]
            violations=[dict(r) for r in conn.execute('SELECT * FROM violations WHERE time>=? AND time<=? ORDER BY time',(start,end))]
            evidence=[dict(r) for r in conn.execute('SELECT e.*,s.camera_id,s.score FROM evidence_records e LEFT JOIN evidence_samples s ON s.evidence_id=e.id WHERE e.time>=? AND e.time<=? ORDER BY s.score DESC,e.time',(start,end))]
            videos=[dict(r) for r in conn.execute('SELECT * FROM recordings WHERE start<=? AND (end IS NULL OR end>=?)',(end,start))]
            health=[dict(r) for r in conn.execute('SELECT * FROM phase2_health_events WHERE time>=? AND time<=? ORDER BY time',(start,end))]
        zones=[dict(r) for r in conn.execute('SELECT id,name,config FROM zones')]
    # Scope person-specific reports to their recorded associations, retaining unresolved exits.
    if kind=='visit':
        journey=visits[0]['journey_id']
        events=[r for r in events if r['journey_id']==journey]
        violations=[r for r in violations if r['journey_id']==journey]
        evidence=[r for r in evidence if r['journey_id']==journey]
        reads=[r for r in reads if r['uid']==visits[0]['credential']]

    def section(title,rows,keys):
        story.append(Paragraph(title,styles['Heading2']))
        if not rows:
            story.append(Paragraph('No persisted records available for this interval.',styles['Normal']));return
        for row in rows:
            text='<br/>'.join('<b>'+escape(key.replace('_',' ').title())+':</b> '+escape(str(row.get(key) if row.get(key) is not None else 'Unknown / unavailable')) for key in keys)
            story.append(Paragraph(text,styles['BodyText']));story.append(Spacer(1,6))
    section('Camera and zone references',zones,['id','name','config'])
    section('Individual vault visits — temporary references; identity not verified',
        visit_details(visits, evidence, events),
        ['visit_id','person_id','zone_id','camera_id','entry','exit','total_dwell_time',
         'state','entry_path','exit_path','credential','status','compliance'])
    section('Chronological event timeline',events,['time','camera_id','journey_id','event','payload'])
    section('RFID observations',reads,['time','reader_id','uid','status','payload'])
    section('Violation evidence: expected and observed conditions',violations,
        ['time','rule_id','rule_version','zone_id','camera_id','journey_id','expected','actual','status'])
    section('Video references',videos,['camera_id','start','end','path','kind','status','dropped'])
    section('System health',health,['component','status','time','details'])
    story.append(Paragraph('Snapshot evidence',styles['Heading2']))
    if not evidence:story.append(Paragraph('No snapshot evidence available.',styles['Normal']))
    for record in evidence:
        story.append(Paragraph(escape(f"{record['kind']} | {record['time']} | camera {record.get('camera_id') or 'see journey event'} | score {record.get('score')}"),styles['Normal']))
        image=(db.directory/record['path']).resolve()
        if record['available'] and image.is_relative_to(db.directory/'sessions') and image.suffix.lower()=='.jpg' and image.is_file():
            try:
                item=Image(str(image));item._restrictSize(4*inch,2.5*inch);story.append(item)
            except Exception:story.append(Paragraph('Image cannot be decoded.',styles['Normal']))
        else:story.append(Paragraph('Evidence unavailable: '+escape(record['path']),styles['Normal']))
    target=Path(path);target.parent.mkdir(parents=True,exist_ok=True)
    fd,temp=tempfile.mkstemp(suffix='.pdf',dir=target.parent);os.close(fd)
    try:
        SimpleDocTemplate(temp,title='VaultGuardAI',author='VaultGuardAI').build(story)
        os.replace(temp,target)
    finally:Path(temp).unlink(missing_ok=True)
    if kind=='combined':
        with db.connect() as conn:conn.execute('UPDATE combined_sessions SET report=? WHERE id=?',(str(target),reference))
    elif kind=='monitoring':
        db.mark_monitoring_report(reference, target)
    db.audit('REPORT_EXPORTED',kind+':'+reference)
    return str(target)


def automatic(db):
    from services.operational_settings import load
    settings=load(db)['reports']
    with db.connect() as conn:
        completed=[r[0] for r in conn.execute("SELECT id FROM combined_sessions WHERE end IS NOT NULL AND report IS NULL LIMIT 5")]
        mon_completed=[r[0] for r in conn.execute("SELECT id FROM monitoring_sessions WHERE end IS NOT NULL AND report IS NULL LIMIT 5")]
    for sid in completed:export(db,'combined',sid,db.directory/'reports'/(sid+'.pdf'))
    for sid in mon_completed:export(db,'monitoring',sid,db.directory/'reports'/(sid+'.pdf'))
    from services.retention import cleanup
    cleanup(db)
    now=datetime.now().astimezone()
    if settings['daily_enabled'] and now.hour>=settings['daily_hour']:
        day=now.date().isoformat();key='phase2.daily.'+day
        with db.connect() as conn:done=conn.execute('SELECT 1 FROM application_settings WHERE name=?',(key,)).fetchone()
        if not done:
            export(db,'daily',day,db.directory/'reports'/('daily-'+day+'.pdf'))
            with db.connect() as conn:conn.execute('INSERT OR IGNORE INTO application_settings VALUES (?,?)',(key,now.isoformat()))
