"""Small, scalable line icons rendered by Qt."""
from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPixmap, QPainter
from PySide6.QtSvg import QSvgRenderer

_PATHS = {
    "users": '<circle cx="9" cy="8" r="3.2"/><path d="M2 20v-1a7 6 0 0 1 14 0v1 M16 5a3.2 3.2 0 0 1 0 6.2M18 14q4 1 4 6"/>',
    "card": '<rect x="2" y="4" width="20" height="16" rx="3"/><circle cx="8" cy="10" r="2"/><path d="M5 16q3-5 6 0 M14 10h5 M14 14h3"/>',
    "face": '<path d="M3 8V4h5M16 4h5v4M3 16v4h5M16 20h5v-4M9 10v1M15 10v1M9 14q3 4 6 0"/>',
    "enter": '<path d="M13 3h6q2 0 2 2v14q0 2-2 2h-6 M2 12h13 M10 7l5 5-5 5"/>',
    "inside": '<path d="M3 21V9l9-6 9 6v12z M8 18q4-6 8 0"/><circle cx="12" cy="11" r="2.3"/>',
    "exit": '<path d="M11 3H5q-2 0-2 2v14q0 2 2 2h6M9 12h13M17 7l5 5-5 5"/>',
    "expand": '<path d="M9 4H4v5M4 15v5h5M15 4h5v5M20 15v5h-5"/>',
    "layers": '<path d="M2 8l10-5 10 5-10 5zM2 12l10 5 10-5M2 16l10 5 10-5"/>',
    "camera": '<rect x="2" y="5" width="20" height="15" rx="3"/><circle cx="12" cy="12.5" r="4"/><path d="M9 5V3h6v2"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
    "check": '<path d="M4 12l5 5L20 6"/>',
    "lock": '<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 1 1 8 0v3M12 14v3"/>',
    "activity": '<path d="M2 12h5l3-8 4 16 3-8h5"/>',
    "eye": '<path d="M2 12q10-15 20 0-10 15-20 0z"/><circle cx="12" cy="12" r="3"/>',
    "alert": '<path d="M12 3L1.5 21h21zM12 9v5 M12 17v.2"/>',
    "video": '<rect x="2" y="5" width="14" height="14" rx="3"/><path d="M16 10l6-4v12l-6-4"/>',
    "close": '<path d="M5 5l14 14M19 5L5 19"/>',
    "shield": '<path d="M12 2l9 3v6q0 7-9 11-9-4-9-11V5z M8 12l3 3 5-6"/>',
    "live": '<rect x="2" y="4" width="20" height="14" rx="2"/><path d="M8 21h8M12 18v3M5 11h3l2-4 4 8 2-4h3"/>',
    "history": '<path d="M3 5v5h5M3 10a9 9 0 1 1 1 7M12 7v5l3.5 2"/>',
    "settings": '<path d="M4 6h4m4 0h8M4 12h10m4 0h2M4 18h2m4 0h10"/><circle cx="10" cy="6" r="2"/><circle cx="16" cy="12" r="2"/><circle cx="8" cy="18" r="2"/>',
    "model": '<rect x="5" y="5" width="14" height="14" rx="2"/><path d="M9 9h6v6H9z M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3M19 9h3m-3 6h3"/>',
    "about": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 7.5V8"/>',
    "pin": '<path d="M12 22Q4 14 4 10a8 8 0 1 1 16 0q0 4-8 12z"/><circle cx="12" cy="10" r="3"/>',
}


def icon(name, color="#50637f", size=20):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
           f'fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" '
           f'stroke-linejoin="round">{_PATHS[name]}</svg>')
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)
