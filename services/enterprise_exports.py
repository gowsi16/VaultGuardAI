"""Individual audit exports; called exclusively on a report worker."""
import csv
from html import escape
import json
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image


def export(db, kind, reference, destination):
    with db.connect() as conn:
        visit = conn.execute('SELECT * FROM visits WHERE id=?', (reference,)).fetchone()
        jid = visit['journey_id'] if visit else reference
        journey = conn.execute('SELECT * FROM journeys WHERE id=?', (jid,)).fetchone()
        if not journey:
            raise ValueError('Journey not found.')
        sections = {'journey': [dict(journey)]}
        if journey['employee_id']:
            sections['employee'] = [dict(r) for r in conn.execute('SELECT * FROM employees WHERE id=?', (journey['employee_id'],))]
        for table in ('visits', 'tracking_events', 'credential_associations', 'rule_evaluations', 'violations', 'evidence_records'):
            sections[table] = [dict(r) for r in conn.execute(f'SELECT * FROM {table} WHERE journey_id=? ORDER BY rowid', (jid,))]
    target = Path(destination)
    if target.suffix.lower() != '.' + kind:
        raise ValueError('Export file extension does not match the requested format.')
    if kind == 'csv':
        with target.open('w', newline='', encoding='utf-8-sig') as stream:
            writer = csv.writer(stream)
            writer.writerow(['section', 'record'])
            for section, records in sections.items():
                for record in records:
                    writer.writerow([section, json.dumps(record, ensure_ascii=False)])
    elif kind == 'pdf':
        styles = getSampleStyleSheet()
        story = [Paragraph('Vault individual audit report', styles['Title']),
                 Paragraph('SIMULATED / DEVELOPMENT' if journey['simulated'] else 'Production observations', styles['Heading2']),
                 Paragraph('RFID identifies a credential holder; it does not confirm personal identity.', styles['Normal'])]
        for section, records in sections.items():
            story.append(Paragraph(escape(section.replace('_', ' ').title()), styles['Heading2']))
            for record in records:
                for key, value in record.items():
                    story.append(Paragraph(escape(f'{key}: {value}'), styles['Normal']))
                if section == 'evidence_records' and record['available']:
                    path = (db.directory / record['path']).resolve()
                    if path.is_relative_to(db.directory / 'sessions') and path.suffix.lower() == '.jpg' and path.is_file():
                        image = Image(str(path)); image._restrictSize(440, 250); story.append(image)
                    else:
                        story.append(Paragraph('Evidence unavailable; review required.', styles['Normal']))
                story.append(Spacer(1, 8))
        SimpleDocTemplate(str(target)).build(story)
    else:
        raise ValueError('Unsupported export format.')
    db.audit('INDIVIDUAL_EXPORT', reference)
    return str(target)
