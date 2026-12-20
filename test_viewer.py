"""使用記憶體與臨時目錄測試唯讀預覽，不會開啟可見視窗。"""
import io
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import zipfile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPdfWriter, QPainter
from PySide6.QtWidgets import QApplication

import engine
import style
import viewer


def make_pdf():
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    doc = QPdfWriter(buf)
    painter = QPainter(doc)
    painter.drawText(120, 300, 'page one')
    doc.newPage()
    painter.drawText(120, 300, 'second page')
    painter.end()
    del doc
    buf.close()
    return bytes(buf.data())


def make_image(width=96, height=70):
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    image = QImage(width, height, QImage.Format_RGB32)
    image.fill(Qt.red)
    assert image.save(buf, 'PNG')
    return bytes(buf.data())


def make_docx(xml):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('word/document.xml', xml)
    return buf.getvalue()


class ViewerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.previous = cls.app.styleSheet()
        cls.app.setStyleSheet(style.css(True))

    @classmethod
    def tearDownClass(cls):
        cls.app.setStyleSheet(cls.previous)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / '範例.zip'

    def launch(self, items):
        with zipfile.ZipFile(self.path, 'w') as z:
            for key, data in items.items():
                z.writestr(key, data)
        b = viewer.Browser(None, self.path, engine.inspect(self.path), 'auto', '')
        b.setAttribute(Qt.WA_DontShowOnScreen)
        b.show()
        self.addCleanup(b.close)
        return b

    def wait_for(self, condition, timeout=3):
        stop = time.monotonic() + timeout
        while time.monotonic() < stop:
            self.app.processEvents()
            if condition():
                return
            time.sleep(.01)
        self.fail('等候預覽結果逾時')

    def test_search_and_codecs(self):
        b = self.launch({'第一集.srt': '你好', '第二集.txt': '日本語'.encode('cp932'),
                         'third.txt': '臺灣測試'.encode('cp950')})
        self.wait_for(lambda: b.plain.toPlainText() == '你好')
        b.search.setText('第二集 TXT')
        self.wait_for(lambda: b.plain.toPlainText() == '日本語')
        self.assertEqual(b.model.rowCount(), 1)
        self.assertEqual(b.status.value, 'Shift-JIS')
        b.search.setText('third')
        self.wait_for(lambda: b.plain.toPlainText() == '臺灣測試')
        self.assertEqual(b.status.value, 'Big5')
        b.codec.setCurrentIndex(b.codec.findData('utf-8-sig'))
        self.wait_for(lambda: '可切換編碼' in b.status.value)
        b.codec.setCurrentIndex(b.codec.findData('cp950'))
        self.wait_for(lambda: b.plain.toPlainText() == '臺灣測試')
        b.search.setText('找不到這個檔案')
        self.wait_for(lambda: not b.current)
        self.assertEqual(b.model.rowCount(), 0)
        self.assertEqual(b.plain.toPlainText(), '')
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_image(self):
        b = self.launch({'圖片.png': make_image(2400, 1200)})
        self.wait_for(lambda: b.picture.source is not None)
        self.assertEqual(b.picture.source.width(), 1800)
        self.assertEqual(b.picture.source.height(), 900)
        self.assertIn('2,400', b.status.value)
        self.assertGreater(b.picture.pixmap().width(), 0)
        with self.assertRaises(engine.ArchiveError):
            viewer._picture(b'<svg></svg>', '.png')

    def test_pdf(self):
        b = self.launch({'文件.pdf': make_pdf()})
        self.wait_for(lambda: b.pages == 2)
        self.assertFalse(b.back.isEnabled())
        b.forward.click()
        self.wait_for(lambda: b.status.value == '第 2 / 2 頁')
        self.assertFalse(b.forward.isEnabled())
        self.assertTrue(b.back.isEnabled())
        b.back.click()
        self.wait_for(lambda: b.status.value == '第 1 / 2 頁')
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_docx(self):
        xml = ('<w:document xmlns:w="word"><w:p><w:r><w:t>第一段</w:t>'
               '</w:r></w:p><w:p><w:r><w:t>第二段</w:t></w:r></w:p></w:document>')
        b = self.launch({'文件.docx': make_docx(xml)})
        self.wait_for(lambda: b.plain.toPlainText() == '第一段\n第二段')
        with self.assertRaises(engine.ArchiveError):
            viewer._docx(make_docx('<!DOCTYPE doc><doc/>'))

    def test_rejection(self):
        with patch.object(engine, 'preview') as read:
            b = self.launch({'程式.exe': b'MZ', '過大.txt': b'0' * (2 * viewer.MIB + 1)})
            self.assertIn('停用', b.message.text())
            b.table.setCurrentIndex(b.model.index(1, 0))
            self.assertIn('限制', b.message.text())
            self.assertIsNone(b.job)
            self.assertFalse(read.called)
        with self.assertRaises(engine.ArchiveError):
            viewer._text(b'MZ\x90\x00', 'auto')

    def test_close(self):
        started = threading.Event()
        stopped = threading.Event()

        def slow(*args, cancel, **kwargs):
            started.set()
            if cancel.wait(2):
                stopped.set()
            raise engine.Cancelled()

        with patch.object(engine, 'preview', slow):
            b = self.launch({'長檔案.txt': '測試取消'})
            self.wait_for(started.is_set)
            b.close()
            self.assertTrue(stopped.wait(.5))
            self.assertTrue(b.stopped)


if __name__ == '__main__':
    unittest.main()
