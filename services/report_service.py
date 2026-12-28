"""Build a point-in-time report from a single committed snapshot."""
from datetime import datetime
from io import BytesIO
import os
from pathlib import Path
import tempfile
from xml.sax.saxutils import escape

from PIL import Image
from PIL.JpegImagePlugin import JpegImageFile
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.platypus import (
    Flowable, KeepTogether, LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

from core.occupancy_manager import occupied, seconds
from services.evidence_service import _component, _safe


NAVY = "#142D51"
BLUE = "#255DC4"
SLATE = "#506683"
MUTED = "#EFF4FB"
RULE = "#DDE5F0"
WIDTH = A4[0] - 84
COLORS = {
    **dict.fromkeys(("DONE", "COMPLIANT", "COMPLETED"), "#007452"),
    **dict.fromkeys(("NON-COMPLIANT", "FAILED", "ALERT"), "#BB243B"),
    "SKIPPED": "#A44F05", "REVIEW REQUIRED": "#793CAF", "INTERRUPTED": "#793CAF",
    "IN PROGRESS": BLUE, "ACTIVE": BLUE,
}


def _text(value, size=9, color=NAVY, bold=False, **kwargs):
    style = ParagraphStyle("text", fontName="Helvetica-Bold" if bold else "Helvetica",
                           fontSize=size, leading=size * 1.3, textColor=HexColor(color), **kwargs)
    return Paragraph(escape(str(value)).replace("\n", "<br/>"), style)


def _title(value):
    return _text(value, 13, bold=True, keepWithNext=True, spaceBefore=16, spaceAfter=7)


def _badge(value):
    return _text(value, 8, COLORS.get(value, SLATE), True)


def _duration(total):
    hours, remainder = divmod(max(0, int(total)), 3600)
    return f"{hours:02d}:{remainder // 60:02d}:{remainder % 60:02d}"


def _stamp(value):
    if not value:
        return "Pending"
    dt = datetime.fromisoformat(value)
    return dt.isoformat(sep=" ", timespec="seconds")


def _when(event):
    dt = datetime.fromisoformat(event["time"])
    return dt.isoformat(sep="\n", timespec="milliseconds")


def _grid(data, widths, header=False, padding=7):
    style = [
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), padding),
        ("RIGHTPADDING", (0, 0), (-1, -1), padding),
        ("TOPPADDING", (0, 0), (-1, -1), padding),
        ("BOTTOMPADDING", (0, 0), (-1, -1), padding),
        ("ROWBACKGROUNDS", (0, 0), (-1, -1), [HexColor("#F6F9FD"), white]),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, HexColor(RULE)),
    ]
    if header:
        style.append(("BACKGROUND", (0, 0), (-1, 0), HexColor(MUTED)))
        data[0] = [_text(x, 8, SLATE, True) for x in data[0]]
    return LongTable(data, [WIDTH * w for w in widths], repeatRows=int(header),
                     style=TableStyle(style), splitInRow=1)


def _field(name, value, color=NAVY, size=10):
    return [_text(name.upper(), 7.5, SLATE, True, spaceAfter=3), _text(value, size, color, True)]


def _overview(s):
    people = len(s["persons"])
    cards = sum(bool(p["card_path"]) for p in s["persons"])
    faces = sum(bool(p["face_path"]) for p in s["persons"])
    active = s["status"] == "ACTIVE"
    end = s["end"] or s.get("observed_at") or s["start"]
    at = datetime.fromisoformat(end)
    status, result = s["status"], s["compliance"]
    summary = _grid([
        [_field("Session ID", s["id"]), _field("Session status", status, COLORS.get(status, SLATE)),
         _field("Current SOP result" if active else "Final SOP result", result, COLORS.get(result, SLATE))],
        [_field("Branch", s["branch"]), _field("Device ID", s["device_id"]),
         _field("Monitoring", "Exception session" if s.get("exception") else "Standard session")],
        [_field("Session start", _stamp(s["start"]), size=9),
         _field("Last observation" if active else "Session end", _stamp(end), size=9),
         _field("Total duration", _duration(seconds(s["start"], at)))],
    ], [1 / 3] * 3)
    counts = _grid([
        [_field(label, value, BLUE, 15) for label, value in
         zip(("Persons detected", "ID cards", "Faces", "Entered", "Exited", "Vault occupied"),
             (people, cards, faces, s["entries"], s["exits"], _duration(occupied(s, at))))],
    ], [.20, .14, .13, .14, .14, .25])
    sections = [_text("Vault activity report", 21, bold=True, spaceAfter=12), summary, Spacer(1, 10), counts]
    if active:
        sections.append(_text("Active session. Times and counts reflect the last saved observation.", 9, BLUE,
                              spaceBefore=8))
    if status == "INTERRUPTED":
        sections.append(_text("Recording ended during activity. The end time is the last observation. "
                              "An exit or empty vault could not be confirmed.", 9, SLATE, spaceBefore=8))
    sections.extend([_title("SOP checklist"), _checklist(s, people, cards, faces)])
    return sections


def _checklist(s, people, cards, faces):
    status, entries, exits = s["status"], s["entries"], s["exits"]
    issues = {event["name"] for event in s["alerts"]}
    waiting = {"ACTIVE": "PENDING", "INTERRUPTED": "REVIEW REQUIRED"}.get(status, "SKIPPED")
    arrival = "DONE" if people and not s.get("exception") else "REVIEW REQUIRED"
    noun = "candidate" if people == 1 else "candidates"
    rows = [["Step", "Status", "Recorded outcome"],
            [_text("Entrance confirmation"), _badge(arrival), _text(f"{people} confirmed {noun}")]]
    for title, count in (("ID card", cards), ("Face", faces)):
        missed = f"{title.upper()} CAPTURE MISSED" in issues
        state = "FAILED" if missed else ("DONE" if people and count == people else waiting)
        note = f"{count} of {people} captured" if people else "No confirmed entrance record"
        if missed:
            note += ". Capture missing at entry."
        rows.append([_text(title + " capture"), _badge(state), _text(note)])
    if s.get("exception"):
        match = "REVIEW REQUIRED"
    elif issues & {"ADDITIONAL PERSON DETECTED", "Entrance and vault counts differ"}:
        match = "FAILED"
    else:
        match = "DONE" if entries and entries == people else waiting
    exit_status = "DONE" if exits and exits == entries else waiting
    if any(c["direction"] == "UNMATCHED EXIT" for c in s["crossings"]):
        exit_status = "REVIEW REQUIRED"
    clear = status == "COMPLETED"
    entered = "entry" if entries == 1 else "entries"
    left = "exit" if exits == 1 else "exits"
    rows.extend([
        [_text("Entry count match"), _badge(match), _text(f"{people} {noun}, {entries} {entered}")],
        [_text("Exit confirmation"), _badge(exit_status), _text(f"{exits} {left}, {entries - exits} inside")],
        [_text("Empty vault"), _badge("DONE" if clear else waiting),
         _text("Vacancy confirmed" if clear else "No final vacancy confirmation")],
    ])
    return _grid(rows, [.31, .23, .46], header=True, padding=6)


def _chronology(events):
    return sorted(events, key=lambda event: datetime.fromisoformat(event["time"]))


def _journal(events, alerts=False):
    rows = [["Timestamp", "Event", "Alert" if alerts else "Activity", "Status"]]
    for event in _chronology(events):
        description = [_text(event["name"], 9, bold=True)]
        if event["remarks"]:
            description.append(_text(event["remarks"], 8, SLATE))
        reference = event["id"].rsplit("-", 1)[-1]
        if event.get("person"):
            reference += "\n" + event["person"]
        rows.append([_text(_when(event), 8), _text(reference, 8, SLATE), description, _badge(event["status"])])
    return _grid(rows, [.20, .13, .45, .22], header=True, padding=6)


def _thumbnail(root, sid, relative, width, height):
    """Only decode the session's own JPEGs. Strip metadata and limit PDF image size."""
    path = Path(relative)
    if len(path.parts) != 3 or path.parts[:2] != ("sessions", sid) or path.suffix.lower() != ".jpg":
        return None
    try:
        directory = _safe(_safe(root / "sessions") / _component(sid))
        image_path = _safe(directory / (_component(path.stem) + path.suffix))
        # Open the known format directly. The YOLO library wraps Image.open
        # with a HEIF fallback even for nonexistent or malformed JPEG files.
        with image_path.open("rb") as raw, JpegImageFile(raw) as image:
            size = (round(width * 3), round(height * 3))
            image.draft("RGB", size)
            image.thumbnail(size, Image.Resampling.LANCZOS)
            buffer = BytesIO()
            image.convert("RGB").save(buffer, "JPEG", quality=87)
            buffer.seek(0)
            return ImageReader(buffer)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None


class Evidence(Flowable):
    """Defer reading evidence until its page is rendered."""
    def __init__(self, root, sid, path, width, height):
        super().__init__()
        self.root, self.sid, self.path = root, sid, path
        self.width, self.height = width, height

    def draw(self):
        picture = _thumbnail(self.root, self.sid, self.path, self.width, self.height) if self.path else None
        self.canv.setFillColor(HexColor(MUTED))
        self.canv.roundRect(0, 0, self.width, self.height, 4, stroke=0, fill=1)
        if picture:
            self.canv.drawImage(picture, 0, 0, self.width, self.height, preserveAspectRatio=True, anchor="c")
        else:
            self.canv.setFillColor(HexColor(SLATE))
            self.canv.setFont("Helvetica", 9)
            self.canv.drawCentredString(self.width / 2, self.height / 2,
                                       "Image unavailable" if self.path else "Not captured")


def _evidence(s, root):
    if not s["persons"] and not s["crossings"]:
        return []
    sections = [PageBreak(), _text("Evidence register", 19, bold=True, spaceAfter=5),
                _text("Entrance references (P) and vault tracks (V) are independent. "
                      "These images document capture only. Identity was not verified.", color=SLATE)]
    if s["persons"]:
        sections.append(_title("Entrance camera"))
    for person in s["persons"]:
        row = []
        for key, title in (("person", "Person"), ("card", "ID card"), ("face", "Face")):
            path = person[key + "_path"]
            when = person["arrived"] if key == "person" else person[key + "_time"]
            row.append([_text(title, 9, bold=True, spaceAfter=4),
                        Evidence(root, s["id"], path, WIDTH / 3 - 14, 94),
                        _text(_stamp(when) if when else "No capture time", 8, SLATE, spaceBefore=4)])
        sections.append(KeepTogether([
            _text(f"{person['id']}    /    {person['status']}", 9, BLUE, True, spaceBefore=8, spaceAfter=4),
            _grid([row], [1 / 3] * 3),
        ]))
    if s["crossings"]:
        sections.append(_title("Vault room camera"))
    cells = []
    for event in _chronology(s["crossings"]):
        title = f"{event['id'].rsplit('-', 1)[-1]}    /    V{event['track']}    /    {event['direction']}"
        detail = f"{event['occupancy']} inside"
        if event["direction"] != "ENTRY":
            stay = _duration(event["stay"]) if event["reliable"] and event["stay"] is not None else "Uncertain"
            detail += "    /    Individual stay   " + stay
        cells.append([_text(title, 9, BLUE, True, spaceAfter=4),
                      Evidence(root, s["id"], event["evidence"], WIDTH / 2 - 14, 122),
                      _text(_stamp(event["time"]), 8, SLATE, spaceBefore=4), _text(detail)])
    if len(cells) % 2:
        cells.append("")
    for i in range(0, len(cells), 2):
        sections.append(_grid([cells[i:i + 2]], [.5, .5]))
    return sections


def _build(stream, s, root):
    def frame(canvas, doc):
        width, height = A4
        canvas.saveState()
        canvas.setFillColor(white)
        canvas.rect(0, 0, width, height, fill=1, stroke=0)
        canvas.setFillColor(HexColor(NAVY))
        canvas.rect(0, height - 46, width, 46, fill=1, stroke=0)
        canvas.setFillColor(white)
        canvas.setFont("Helvetica-Bold", 12)
        canvas.drawString(42, height - 28, "VaultGuardAI")
        canvas.setFont("Helvetica-Bold", 8)
        subtitle = "VAULT MONITORING SYSTEM"
        if root.name == "video-tests":
            subtitle += "    /    VIDEO TEST"
        canvas.drawRightString(width - 42, height - 27, subtitle)
        canvas.setStrokeColor(HexColor(RULE))
        canvas.line(42, 40, width - 42, 40)
        canvas.setFillColor(HexColor(SLATE))
        canvas.setFont("Helvetica", 8)
        canvas.drawString(42, 25, "RESTRICTED    /    " + s["id"])
        canvas.drawRightString(width - 42, 25, f"Page {doc.page}")
        canvas.restoreState()

    document = SimpleDocTemplate(stream, pagesize=A4, leftMargin=36, rightMargin=36,
                                 topMargin=61, bottomMargin=43, author="VaultGuardAI",
                                 title=f"Vault activity report - {s['id']}")
    content = _overview(s)
    content.extend([_title(f"Alerts   /   {len(s['alerts'])}"),
                    _journal(s["alerts"], alerts=True) if s["alerts"] else _text("No alerts recorded.", color=SLATE)])
    if s["events"]:
        content.extend([_title("Activity timeline"), _journal(s["events"])])
    content.extend(_evidence(s, root))
    document.build(content, onFirstPage=frame, onLaterPages=frame)


def generate_pdf(db, sid: str, path: Path):
    """Publish atomically so a failed export cannot replace a valid earlier report."""
    _component(sid)
    session = db.get(sid)
    if not session or session["id"] != sid:
        raise ValueError("Session not found.")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            _build(stream, session, db.directory)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return path
