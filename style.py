from pathlib import Path
from PySide6.QtCore import Qt,QSize
from PySide6.QtGui import QIcon,QPixmap,QPainter,QColor
from PySide6.QtSvg import QSvgRenderer

GLYPHS = {
'open':'M12 3v12m-5-5 5 5 5-5 M4 15v5h16v-5',
'pack':'M4 9l8-5 8 5v9l-8 4-8-4Z M4 9l8 5 8-5m-8 5v8 M8 6l8 5',
'sub':'M3 5h18v14H3Z M6 12h3m3 0h6M6 15h7m3 0h2',
'history':'M3 11a9 9 0 1 1 2 7 M3 5v6h6 M12 7v6l3 2',
'key':'M13 9a5 5 0 1 1 2 4L8 20H4v-4l3-3h3Z M17.5 7.5v.2',
'folder':'M2 7V5h8l2 3h10v11H2Z',
'add':'M5 12h14M12 5v14',
'trash':'M3 6h18 M9 6V3h6v3 M5 6l1 15h12l1-15M10 10v7m4 0v7',
'eye':'M1 12Q12 -3 23 12Q12 27 1 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z',
'go':'M4 12h16m-6-6 6 6-6 6',
'moon':'M20 14A9 9 0 0 1 10 3a9 9 0 1 0 10 11Z',
'light':'M16 12a4 4 0 1 0-8 0 4 4 0 0 0 8 0ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1',
'close':'M6 6l12 12M18 6L6 18',
'settings':'M4 7h6m4 0h6M4 17h2m4 0h10 M14 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0M10 17a2 2 0 1 1-4 0 2 2 0 1 1 4 0'
}

def svg(src, size):
    pm=QPixmap(size,size)
    pm.fill(Qt.transparent)
    painter=QPainter(pm)
    QSvgRenderer(src.encode()).render(painter)
    painter.end()
    return pm


def glyph(name,col='#ac4864'):
    return QIcon(svg(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path stroke="{col}" stroke-width="1.7" fill="none" stroke-linejoin="round" stroke-linecap="round" d="{GLYPHS[name]}"/></svg>',48))


def sakura(size=128,app=False):
    petals = ''.join(f'<path transform="rotate({i*72} 74 68)" d="M74 69Q54 52 70 43L74 47L78 43Q94 52 74 69Z" fill="#fff6ef"/>' for i in range(5))
    return svg(f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120">
    <defs><linearGradient id="sun" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#fc9a90"/><stop offset="1" stop-color="#c5456d"/></linearGradient></defs>
    {'<rect x="2" y="2" width="116" height="116" rx="27" fill="#332538"/>' if app else '<circle cx="60" cy="61" r="52" fill="#f9d4d6" opacity=".45"/>'}
    <g transform="rotate(-6 60 62)">
    <path fill="#973951" d="M15 37q0-11 11-11h26l10 10h33q10 0 10 10v40q0 11-10 11H25q-10 0-10-10Z"/>
    <rect x="22" y="39" width="76" height="37" rx="5" fill="#ffeedb"/>
    <path fill="url(#sun)" d="M12 55q0-9 9-9h78q10 0 10 10l-5 32q-1 9-10 9H25q-9 0-9-9Z"/>
    <path d="M36 46v30" stroke="#833551" stroke-width="8" stroke-dasharray="3 2"/>
    <rect x="30" y="72" width="12" height="16" rx="4" fill="#ffe2a5"/><rect x="34" y="80" width="4" height="5" rx="1.5" fill="#b35a54"/>
    {petals}<circle cx="74" cy="68" r="4" fill="#ffbf61"/></g>
    <path fill="#e6a25b" d="M98 10l3 9 8 3-8 3-3 9-3-9-9-3 9-3Z"/>
    </svg>""", size)


def css(dark):
    icons=(Path(__file__).resolve().parent/'icons').as_posix()
    bg,card,ink,sub,stroke,soft,accent,select = (
       ('#201d29','#2e2937','#f7f0f3','#c9becf','#4b4354','#403040','#ffa3b8','#583446') if dark else
       ('#faf7f5','#ffffff','#332939','#736979','#e7dfe1','#fcecee','#a13558','#f9dfe5'))
    return f"""
    QWidget {{color:{ink};font:10.5pt "Microsoft JhengHei UI";}}
    QMainWindow,QDialog,QMessageBox,QMenu,QWidget#page,QStackedWidget {{background:{bg}}}
    QFrame#side {{background:#292333;border:none}}
    QLabel#brand {{font: bold 16pt "Microsoft JhengHei UI";color:#fff7f2}}
    QLabel#english {{color:#e2a4b5;font:bold 8pt 'Segoe UI';letter-spacing:2px}}
    QLabel#navnote {{color:#b9adbf;font-size:9pt}}
    QLabel#headline {{font:bold 19pt "Microsoft JhengHei UI"}}
    QLabel#small,QLabel#status {{color:{sub};font-size:9.5pt}}
    QLabel#section {{font:bold 11pt 'Microsoft JhengHei UI'}}
    QLabel#accent {{color:{accent};font-weight:bold}}
    QFrame#card,QFrame#drop {{background:{card};border:1px solid {stroke};border-radius:16px}}
    QFrame#drop {{background:{soft};border:1px dashed {accent};border-radius:14px}}
    QFrame#card QLabel,QFrame#drop QLabel {{background:transparent;border:none}}
    QPushButton,QComboBox,QLineEdit,QSpinBox,QTextEdit,QPlainTextEdit,QListWidget {{background:{card};border:1px solid {stroke};border-radius:8px;padding:8px 10px}}
    QPushButton {{font-weight:bold;padding:8px 14px;min-height:20px}}
    QPushButton:hover,QPushButton:focus,QComboBox:hover,QLineEdit:focus {{background:{soft};border-color:{accent}}}
    QPushButton:disabled {{color:{sub};border-color:{stroke};background:{bg}}}
    QPushButton#cta {{background:#b5395b;color:white;border:1px solid #b5395b;padding:10px 21px}}
    QPushButton#cta:hover {{background:#9e2d4d}}
    QPushButton#cta:disabled {{background:#907582;border-color:#907582;color:white}}
    QPushButton#nav {{background:transparent;border:none;color:#e0d7e6;text-align:left;padding:13px 12px;border-radius:10px}}
    QPushButton#nav:hover {{background:#3b3147}}
    QPushButton#nav:checked {{background:#57354a;color:#ffd5df}}
    QTableWidget,QTableView {{border:1px solid {stroke};background:{card};alternate-background-color:{bg};border-radius:12px;outline:0;selection-background-color:{select};selection-color:{ink}}}
    QTableWidget::item,QTableView::item {{padding:6px}}
    QHeaderView::section {{background:{card};color:{sub};padding:9px;border:none;border-bottom:1px solid {stroke};font-size:9.5pt;font-weight:bold}}
    QProgressBar {{background:{stroke};border:none;border-radius:4px;height:8px;max-height:8px}}
    QProgressBar::chunk {{background:#df6882;border-radius:4px}}
    QCheckBox {{spacing:7px}}
    QCheckBox::indicator,QTableView::indicator {{width:14px;height:14px;border-radius:4px;background:{card};border:1px solid #ad95a0}}
    QCheckBox::indicator:checked,QTableView::indicator:checked {{background:#be4467;border-color:#be4467;image:url("{icons}/tick.svg")}}
    QComboBox::down-arrow {{width:13px;height:13px;image:url("{icons}/expand.svg")}}
    QComboBox::drop-down {{border:none;width:23px}}
    QComboBox {{padding-right:21px}}
    QComboBox QAbstractItemView,QMenu::item:selected {{background:{card};color:{ink};selection-background-color:{select};selection-color:{ink}}}
    QToolTip {{background:#382b40;color:white;border:none;padding:6px}}
    QScrollBar:vertical {{width:11px;background:transparent}}
    QScrollBar::handle:vertical {{background:{stroke};min-height:25px;border-radius:5px}}
    QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0}}
    """
