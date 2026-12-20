"""壓縮檔內容瀏覽。檔案只讀到記憶體，不啟動外部程式或寫出檔案。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import io
from pathlib import Path
import re
import threading
from xml.parsers import expat
import zipfile

from PySide6.QtCore import (
    QAbstractTableModel, QBuffer, QIODevice, QModelIndex, QSize, QTimer, Qt,
)
from PySide6.QtGui import QColor, QImageReader, QPixmap, QTextOption
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFrame, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSizePolicy, QSplitter,
    QStackedWidget, QTableView, QVBoxLayout, QWidget,
)

import engine
import style


MIB = 1024 * 1024
MAX_CHARS = 120_000
PICTURES = {'.png': b'png', '.jpg': b'jpeg', '.jpeg': b'jpeg', '.bmp': b'bmp',
            '.gif': b'gif', '.webp': b'webp'}
SUBTITLES = {'.srt', '.ssa', '.ass', '.vtt', '.lrc', '.smi', '.sbv', '.ttml'}
TEXT = {'.txt', '.log', '.csv', '.tsv', '.md', '.json', '.yaml', '.yml', '.xml',
        '.ini', '.toml', '.cfg', '.html', '.htm', '.css', '.rst', '.nfo', '.cue'}
TEXT_NAMES = {'readme', 'license', 'notice', 'changes', 'changelog', 'authors'}
CODECS = (('自動辨識', 'auto'), ('UTF-8', 'utf-8-sig'), ('日文 Shift-JIS', 'cp932'),
          ('繁體中文 Big5', 'cp950'), ('UTF-16 LE', 'utf-16-le'),
          ('UTF-16 BE', 'utf-16-be'), ('西歐語文', 'cp1252'))
KINDS = {'image': '圖片', 'text': '純文字', 'subtitle': '字幕',
         'pdf': 'PDF', 'docx': 'Word', 'folder': '資料夾', 'risk': '需留意'}
LIMITS = {'image': 12 * MIB, 'text': 2 * MIB, 'subtitle': 2 * MIB,
          'pdf': 16 * MIB, 'docx': 8 * MIB}


def _size(n):
    if n < 1024:
        return f'{n} B'
    for unit in ('KiB', 'MiB', 'GiB', 'TiB'):
        n /= 1024
        if n < 1024:
            return f'{n:.1f} {unit}'
    return f'{n:.1f} TiB'


def _kind(entry):
    if entry.is_dir:
        return 'folder'
    if entry.suspicious:
        return 'risk'
    basename = entry.name.rsplit('/', 1)[-1].casefold()
    ext = basename[basename.rfind('.'):] if '.' in basename else ''
    if ext in PICTURES:
        return 'image'
    if ext in SUBTITLES:
        return 'subtitle'
    if ext in TEXT or basename in TEXT_NAMES:
        return 'text'
    if ext in {'.pdf', '.docx'}:
        return ext[1:]
    return 'other'


def _text(data, codec):
    if data.startswith((b'MZ\x90\x00', b'\x7fELF', b'PK\x03\x04', b'%PDF-')):
        raise engine.ArchiveError('內容與文字副檔名不符，已停止預覽。')
    if codec == 'auto':
        if data.startswith((b'\xff\xfe', b'\xfe\xff')):
            codec = 'utf-16'
        else:
            codec = engine._encoding([data[:65536]], 'auto') if len(data) < 65536 else ''
            if not codec or codec == 'cp437':
                for candidate in ('utf-8', 'cp932', 'cp950'):
                    try:
                        data.decode(candidate)
                        codec = candidate
                        break
                    except UnicodeDecodeError:
                        continue
                else:
                    codec = 'utf-8'
            codec = {'utf-8': 'utf-8-sig', 'big5': 'cp950'}.get(codec, codec)
    decoded = data.decode(codec, errors='replace').removeprefix('\ufeff')
    sample = decoded[:4096]
    if '\0' in sample or sum(c < ' ' and c not in '\r\n\t\f' for c in sample) > len(sample) * .02:
        raise engine.ArchiveError('內容不像純文字，請檢查編碼。')
    codec_name = {'utf-8-sig': 'UTF-8', 'cp950': 'Big5', 'cp932': 'Shift-JIS'}.get(codec, codec.upper())
    return decoded, codec_name


def _docx(data):
    # 只讀 word/document.xml。絕不解析外部關聯、巨集或嵌入的物件。
    src = io.BytesIO(data)
    end = zipfile._EndRecData(src)
    if (not end or end[zipfile._ECD_SIZE] > MIB
            or end[zipfile._ECD_ENTRIES_TOTAL] > 4000):
        raise engine.ArchiveError('Word 文件的內容清單異常或過大。')
    with zipfile.ZipFile(src) as z:
        part = z.getinfo('word/document.xml')
        if part.file_size > 4 * MIB or part.compress_type not in (0, 8):
            raise engine.ArchiveError('Word 本文過大，或使用不支援的壓縮方法。')
        blob = z.read(part)
    xml = expat.ParserCreate(namespace_separator='|')
    xml.buffer_text = True
    text = io.StringIO()
    in_text = False
    depth = 0

    def deny(*_):
        raise engine.ArchiveError('文件含有不允許的 XML 宣告。')

    def start(tag, attrs):
        nonlocal in_text, depth
        depth += 1
        if depth > 128:
            raise engine.ArchiveError('文件結構過深。')
        local = tag.rsplit('|', 1)[-1]
        in_text = local == 't'
        if local in ('br', 'cr', 'tab'):
            text.write('\t' if local == 'tab' else '\n')

    def end_tag(tag):
        nonlocal in_text, depth
        depth -= 1
        in_text = False
        if tag.rsplit('|', 1)[-1] == 'p':
            text.write('\n')

    def append(chunk):
        if in_text:
            text.write(chunk)

    xml.StartDoctypeDeclHandler = deny
    xml.ExternalEntityRefHandler = deny
    xml.StartElementHandler = start
    xml.EndElementHandler = end_tag
    xml.CharacterDataHandler = append
    xml.Parse(blob, True)
    return text.getvalue().strip() or '這份文件沒有可顯示的文字。'


def _buffer(data):
    buf = QBuffer()
    buf.setData(data)
    buf.open(QIODevice.ReadOnly)
    return buf


def _picture(data, ext):
    signature = {b'jpeg': b'\xff\xd8\xff', b'png': b'\x89PNG\r\n\x1a\n', b'gif': b'GIF8',
                 b'bmp': b'BM', b'webp': b'RIFF'}[PICTURES[ext]]
    if not data.startswith(signature) or (ext == '.webp' and data[8:12] != b'WEBP'):
        raise engine.ArchiveError('圖片內容與副檔名不符。')
    buf = _buffer(data)
    reader = QImageReader(buf, PICTURES[ext])
    reader.setAutoDetectImageFormat(False)
    reader.setAutoTransform(True)
    size = reader.size()
    w, h = size.width(), size.height()
    if w < 1 or h < 1 or w * h > 25_000_000 or max(w, h) > 16384:
        raise engine.ArchiveError('圖片尺寸過大，或格式與副檔名不符。')
    if max(w, h) > 1800:
        reader.setScaledSize(size.scaled(QSize(1800, 1800), Qt.KeepAspectRatio))
    result = reader.read()
    if result.isNull():
        raise engine.ArchiveError('無法讀取這張圖片。')
    return result, f'{w:,} × {h:,}' + (' · 首張畫面' if reader.supportsAnimation() else '')


def _pdf(data, page):
    buf = _buffer(data)
    doc = QPdfDocument(None)
    try:
        doc.load(buf)
        if doc.status() != QPdfDocument.Status.Ready:
            raise engine.ArchiveError('無法載入這份 PDF，可能需要文件密碼或檔案不完整。')
        pages = doc.pageCount()
        if not 0 <= page < pages or pages > 2000:
            raise engine.ArchiveError('PDF 頁碼無效或超過 2,000 頁的預覽限制。')
        points = doc.pagePointSize(page)
        if not (1 <= points.width() <= 14400 and 1 <= points.height() <= 14400):
            raise engine.ArchiveError('PDF 頁面尺寸異常。')
        target = points.toSize().scaled(QSize(1400, 1800), Qt.KeepAspectRatio)
        image = doc.render(page, target)
        if image.isNull():
            raise engine.ArchiveError('無法繪製此頁。')
        return image, pages
    finally:
        doc.close()
        buf.close()


@dataclass
class _Result:
    kind: str
    content: object
    caption: str
    raw: bytes | None = None
    pages: int = 0


def _render(path, entry, encoding, password, codec, page, cancel, raw=None):
    kind = _kind(entry)
    if kind not in LIMITS or entry.size > LIMITS[kind]:
        raise engine.ArchiveError('檔案類型或容量超出限制。')
    if raw is None:
        raw = engine.preview(path, entry.name, encoding, password, limit=LIMITS[kind], cancel=cancel)
    if cancel.is_set():
        raise engine.Cancelled()
    if kind == 'image':
        image, caption = _picture(raw, Path(entry.name).suffix.casefold())
        return _Result(kind, image, caption)
    if kind == 'pdf':
        image, pages = _pdf(raw, page)
        return _Result(kind, image, f'第 {page + 1} / {pages} 頁', raw, pages)
    if kind == 'docx':
        text, details = _docx(raw), 'Word 本文 · 純文字'
        raw = None
    else:
        text, details = _text(raw, codec)
        if '\ufffd' in text:
            details += ' · 可切換編碼'
    shown = text[:MAX_CHARS]
    if shown.count('\n') > 4000:
        shown = '\n'.join(shown.split('\n', 4000)[:4000])
    if len(shown) < len(text):
        details += ' · 僅顯示開頭'
    shown = re.sub(r'([^\n]{3000})(?=[^\n])', r'\1\n', shown)
    return _Result(kind, shown, details, raw)


def _label(text='', name=''):
    label = QLabel()
    label.setObjectName(name)
    label.setTextFormat(Qt.PlainText)
    label.setText(text)
    return label


def _button(text, fn, name=''):
    button = QPushButton(text)
    button.setObjectName(name)
    button.setAutoDefault(False)
    button.clicked.connect(fn)
    return button


class _Elide(QLabel):
    def __init__(self, name):
        super().__init__()
        self.value = ''
        self.setTextFormat(Qt.PlainText)
        self.setObjectName(name)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def show_text(self, value):
        self.value = value
        self.setToolTip(value)
        self.setText(self.fontMetrics().elidedText(value, Qt.ElideMiddle, self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.show_text(self.value)


class _Model(QAbstractTableModel):
    def __init__(self, entries, parent):
        super().__init__(parent)
        self.entries = entries
        self.keys = tuple(e.name.casefold() for e in entries)
        self.kinds = tuple(_kind(e) for e in entries)
        self.matches = list(range(len(entries)))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.matches)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 3

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return ('名稱與路徑', '類型', '大小')[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or index.row() >= len(self.matches):
            return None
        row = self.matches[index.row()]
        entry = self.entries[row]
        col = index.column()
        if role == Qt.DisplayRole:
            if col == 0:
                return entry.name + ('/' if entry.is_dir else '')
            if col == 1:
                return KINDS.get(self.kinds[row], '其他')
            return '—' if entry.is_dir else _size(entry.size)
        if role == Qt.TextAlignmentRole:
            return (Qt.AlignLeft if col == 0 else Qt.AlignCenter) | Qt.AlignVCenter
        if role == Qt.ToolTipRole:
            return entry.name + ('　·　已加密' if entry.encrypted else '')
        if role == Qt.ForegroundRole and col == 1 and entry.suspicious:
            return QColor('#d16050')
        return None

    def apply(self, query, category):
        terms = query.casefold().split()
        self.beginResetModel()
        self.matches = [i for i, key in enumerate(self.keys)
                        if (not terms or all(term in key for term in terms))
                        and (not category or self.kinds[i] in category)]
        self.endResetModel()


class _Picture(QLabel):
    def __init__(self):
        super().__init__()
        self.source = None
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.redraw = QTimer(self, interval=60, singleShot=True)
        self.redraw.timeout.connect(self._fit)

    def set_image(self, image=None):
        self.source = image
        self.clear()
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.redraw.start()

    def _fit(self):
        if self.source is not None and self.width() and self.height():
            ratio = self.devicePixelRatioF()
            size = self.size() * ratio
            display = QPixmap.fromImage(self.source).scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            display.setDevicePixelRatio(ratio)
            self.setPixmap(display)


class Browser(QDialog):
    """預覽對話框。背景工作只回傳記憶體資料，不跨執行緒更新介面。"""
    def __init__(self, parent, path, info, encoding='auto', password=''):
        super().__init__(parent)
        self.path = Path(path)
        self.info = info
        self.encoding = encoding
        self.password = password
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='SatsukiPreview')
        self.job = self.cancel = self.raw = self.current = None
        self.stopped = False
        self.page = self.pages = 0
        self.setWindowTitle(f'內容預覽　·　{self.path.name}')
        if parent is not None:
            self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMinimumSize(790, 495)
        self.resize(1070, 680)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self._layout()
        self.wait_filter = QTimer(self, interval=100, singleShot=True)
        self.wait_filter.timeout.connect(self._filter)
        self.delay = QTimer(self, interval=100, singleShot=True)
        self.delay.timeout.connect(self._load)
        self.poll = QTimer(self, interval=45)
        self.poll.timeout.connect(self._read_result)
        self.search.textChanged.connect(lambda: self.wait_filter.start())
        self.category.currentIndexChanged.connect(self._filter)
        self.table.selectionModel().currentRowChanged.connect(self._select)
        self.codec.currentIndexChanged.connect(self._change_codec)
        self._filter()
        self.search.setFocus()

    def _layout(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(14)
        header = QHBoxLayout()
        header.setSpacing(14)
        emblem = _label()
        emblem.setPixmap(style.sakura(52))
        header.addWidget(emblem)
        titles = QVBoxLayout()
        titles.setSpacing(3)
        titles.addWidget(_label('壓縮檔預覽', 'headline'))
        archive = _Elide('small')
        archive.show_text(self.path.name)
        titles.addWidget(archive)
        header.addLayout(titles, 1)
        header.addWidget(_label(f'{self.info.kind.upper()}   ·   {_size(self.info.total)}', 'accent'))
        root.addLayout(header)
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setHandleWidth(14)
        self.splitter.setChildrenCollapsible(False)
        root.addWidget(self.splitter, 1)
        left = QWidget()
        left.setMinimumWidth(304)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(10)
        row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜尋檔名或副檔名')
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName('搜尋壓縮檔項目')
        self.search.addAction(style.glyph('eye'), QLineEdit.LeadingPosition)
        row.addWidget(self.search, 1)
        self.category = QComboBox()
        self.category.setAccessibleName('篩選類型')
        for name, keys in (('全部項目', ()), ('可預覽', tuple(LIMITS)), ('圖片', ('image',)),
                           ('文件', ('text', 'pdf', 'docx')), ('字幕', ('subtitle',)),
                           ('需留意', ('risk',))):
            self.category.addItem(name, list(keys))
        row.addWidget(self.category)
        left_layout.addLayout(row)
        self.table = QTableView()
        self.table.setAccessibleName('內容清單')
        self.model = _Model(self.info.entries, self)
        self.table.setModel(self.model)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(37)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.Fixed)
        hh.setSectionResizeMode(2, QHeaderView.Fixed)
        self.table.setColumnWidth(1, 76)
        self.table.setColumnWidth(2, 96)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        left_layout.addWidget(self.table, 1)
        self.splitter.addWidget(left)

        card = QFrame()
        card.setObjectName('card')
        card.setMinimumWidth(370)
        body = QVBoxLayout(card)
        body.setSpacing(10)
        body.setContentsMargins(16, 16, 16, 16)
        row = QHBoxLayout()
        self.title = _Elide('section')
        self.size_label = _label('', 'small')
        row.addWidget(self.title, 1)
        row.addWidget(self.size_label)
        body.addLayout(row)
        self.stack = QStackedWidget()
        self.stack.setStyleSheet('QStackedWidget {background:transparent;}')
        self.stack.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.message = _label('', 'small')
        self.message.setAlignment(Qt.AlignCenter)
        self.message.setWordWrap(True)
        self.message.setContentsMargins(18, 10, 18, 10)
        self.stack.addWidget(self.message)
        self.plain = QPlainTextEdit()
        self.plain.setReadOnly(True)
        self.plain.setUndoRedoEnabled(False)
        self.plain.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.plain.setAcceptDrops(False)
        self.stack.addWidget(self.plain)
        self.picture = _Picture()
        self.stack.addWidget(self.picture)
        body.addWidget(self.stack, 1)
        actions = QHBoxLayout()
        self.status = _Elide('small')
        actions.addWidget(self.status, 1)
        self.codec = QComboBox()
        self.codec.setAccessibleName('文字內容編碼')
        for name, key in CODECS:
            self.codec.addItem(name, key)
        self.back = _button('上一頁', lambda: self._turn(-1))
        self.forward = _button('下一頁', lambda: self._turn(1))
        for item in (self.codec, self.back, self.forward):
            actions.addWidget(item)
            item.hide()
        body.addLayout(actions)
        self.splitter.addWidget(card)
        self.splitter.setSizes([445, 568])

        footer = QHBoxLayout()
        self.count_label = _label('', 'accent')
        footer.addWidget(self.count_label)
        footer.addSpacing(8)
        footer.addWidget(_label('只讀取選取項目，預覽不會寫出檔案。', 'small'))
        footer.addStretch()
        close = _button('關閉', self.accept, 'cta')
        footer.addWidget(close)
        root.addLayout(footer)

    def _filter(self, *_):
        self.wait_filter.stop()
        self._stop_read()
        self.model.apply(self.search.text(), self.category.currentData())
        matches = self.model.matches
        self.count_label.setText(f'顯示 {len(matches):,} / {len(self.info.entries):,} 項')
        if not matches:
            self._select(QModelIndex())
            return
        index = next((i for i, row in enumerate(matches)
                      if self.model.kinds[row] in LIMITS
                      and self.info.entries[row].size <= LIMITS[self.model.kinds[row]]
                      and (not self.info.entries[row].encrypted or self.password)), 0)
        self.table.setCurrentIndex(self.model.index(index, 0))

    def _select(self, index, *_):
        self._stop_read()
        self.raw = None
        self.current = None
        self.page = self.pages = 0
        self.plain.clear()
        self.picture.set_image()
        self.codec.blockSignals(True)
        self.codec.setCurrentIndex(0)
        self.codec.blockSignals(False)
        self.codec.hide()
        self.back.hide()
        self.forward.hide()
        self.title.show_text('預覽')
        self.status.show_text('')
        self.size_label.setText('')
        if not index.isValid():
            self._notice('沒有符合條件的項目。' if self.info.entries else '這個壓縮檔是空的。')
            return
        row = self.model.matches[index.row()]
        self.current = entry = self.info.entries[row]
        kind = self.model.kinds[row]
        self.title.show_text(entry.name)
        self.size_label.setText('' if entry.is_dir else _size(entry.size))
        self.status.show_text(KINDS.get(kind, ''))
        if kind == 'folder':
            self._notice('這是資料夾。選取清單中的檔案即可預覽。')
        elif kind == 'risk':
            self._notice('這個檔案可能執行程式或指令，已停用預覽。')
        elif kind not in LIMITS:
            self._notice('這類檔案暫不支援預覽。\n目前可查看圖片、文字、字幕、PDF 和 Word 本文。')
        elif entry.size > LIMITS[kind]:
            self._notice(f'檔案超過 {_size(LIMITS[kind])} 的預覽限制。')
        elif entry.encrypted and not self.password:
            self._notice('這個檔案已加密。請回到主畫面輸入密碼再預覽。')
        else:
            self._notice('正在讀取…')
            self.delay.start()

    def _notice(self, text):
        self.message.setText(text)
        self.stack.setCurrentWidget(self.message)

    def _stop_read(self):
        self.delay.stop()
        self.poll.stop()
        if self.cancel is not None:
            self.cancel.set()
        if self.job is not None:
            self.job.cancel()
        self.job = self.cancel = None

    def _load(self):
        if self.stopped or not self.current:
            return
        self._stop_read()
        self.cancel = threading.Event()
        self.job = self.pool.submit(_render, self.path, self.current, self.encoding,
                                    self.password, self.codec.currentData(), self.page,
                                    self.cancel, self.raw)
        self.poll.start()

    def _read_result(self):
        if self.job is None or not self.job.done():
            return
        self.poll.stop()
        job, self.job = self.job, None
        try:
            result = job.result()
        except engine.ArchiveError as exc:
            self._notice(str(exc))
            self.codec.setVisible(_kind(self.current) in {'text', 'subtitle'})
            return
        except Exception:
            self._notice('無法顯示這個檔案，請確認檔案格式及完整性。')
            return
        self.raw = result.raw
        self.status.show_text(result.caption)
        self.codec.setVisible(result.kind in {'text', 'subtitle'})
        self.pages = result.pages
        self.back.setVisible(self.pages > 1)
        self.forward.setVisible(self.pages > 1)
        self.back.setEnabled(self.page > 0)
        self.forward.setEnabled(self.page + 1 < self.pages)
        if result.kind in ('pdf', 'image'):
            self.stack.setCurrentWidget(self.picture)
            self.picture.set_image(result.content)
        else:
            self.plain.setPlainText(result.content or '空白檔案')
            self.stack.setCurrentWidget(self.plain)

    def _change_codec(self, *_):
        if self.current and _kind(self.current) in ('text', 'subtitle'):
            self._load()

    def _turn(self, change):
        if 0 <= self.page + change < self.pages:
            self.page += change
            self._notice('正在載入頁面…')
            self.back.setEnabled(False)
            self.forward.setEnabled(False)
            self._load()

    def done(self, result):
        if not self.stopped:
            self.stopped = True
            self.wait_filter.stop()
            self._stop_read()
            self.pool.shutdown(wait=False, cancel_futures=True)
            self.raw = None
            self.password = ''
            self.picture.set_image()
            self.plain.clear()
        super().done(result)
