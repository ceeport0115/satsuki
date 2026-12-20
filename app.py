"""皐月壓縮管理員 • Windows UI"""
from __future__ import annotations
import sys
import os
import time
import threading
import re
from pathlib import Path

from PySide6.QtCore import (Qt, QThreadPool, QObject, QRunnable, Signal, QSize, QSettings,
                           QTimer, QUrl, Slot)
from PySide6.QtGui import (QIcon, QDesktopServices, QPalette, QColor, QShortcut, QKeySequence,
                          QImageReader, QPainter, QFont)
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QFrame, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QButtonGroup, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
    QLineEdit, QStackedWidget, QComboBox, QCheckBox, QMessageBox, QProgressBar, QFileDialog,
    QInputDialog, QDialog, QPlainTextEdit, QSpinBox, QStyleFactory)
import engine
import localdata as db
import pairing
from style import css, glyph, sakura

APP = '皐月壓縮管理員'
ENCODINGS={'自動辨識':'auto','日文  Shift-JIS':'cp932','繁中  Big5':'big5',
           '通用  UTF-8':'utf-8','舊版  CP437':'cp437'}
ALL_ARCHIVES='壓縮檔 ('+' '.join('*'+p for p in engine.SUFFIXES)+');;所有檔案 (*)'
LIMIT=max(1,min(3,(os.cpu_count() or 2)//2))


def human(value):
    for u in ('B','KiB','MiB','GiB','TiB'):
        if value < 1024 or u=='TiB':
            return (f'{int(value):,}' if u=='B' else f'{value:,.1f}')+' '+u
        value/=1024


def label(text='',name=''):
    w=QLabel()
    w.setTextFormat(Qt.PlainText)
    w.setText(text)
    w.setObjectName(name)
    return w


def row(*items):
    layout=QHBoxLayout()
    layout.setSpacing(10)
    for item in items:
        if isinstance(item,int):
            layout.addStretch(item)
        elif isinstance(item,tuple):
            layout.addWidget(*item)
        else:
            layout.addWidget(item)
    return layout


def box(parent=None, pad=0,gap=14):
    layout=QVBoxLayout(parent)
    layout.setContentsMargins(pad,pad,pad,pad)
    layout.setSpacing(gap)
    return layout


def btn(title,action,icon=None,name=''):
    w=QPushButton(title)
    w.setObjectName(name)
    w.setCursor(Qt.PointingHandCursor)
    if icon:
        w.setIcon(glyph(icon,'#ffe0e8' if name in ('nav','cta') else '#cd607f'))
        w.setIconSize(QSize(19,19))
    w.clicked.connect(lambda _=False: action())
    return w


class FileGrid(QTableWidget):
    def __init__(self,cols):
        super().__init__(0,cols)
        self.hint=''

    def paintEvent(self,event):
        super().paintEvent(event)
        if not self.hint or self.rowCount():
            return
        surface=self.viewport()
        if surface.height()<78:
            return
        painter=QPainter(surface)
        rect=surface.rect()
        painter.setPen(QColor('#cc7189'))
        font=QFont('Microsoft JhengHei UI',11)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(rect.translated(0,-14),Qt.AlignCenter,self.hint)
        painter.setPen(QColor('#928799'))
        painter.setFont(QFont('Microsoft JhengHei UI',10))
        painter.drawText(rect.translated(0,15),Qt.AlignCenter,'拖曳到視窗，或按 Ctrl + O 選取檔案')
        painter.end()


def table(names, widths):
    w=FileGrid(len(names))
    w.setHorizontalHeaderLabels(names)
    w.setEditTriggers(QAbstractItemView.NoEditTriggers)
    w.setSelectionBehavior(QAbstractItemView.SelectRows)
    w.setSelectionMode(QAbstractItemView.ExtendedSelection)
    w.setShowGrid(False)
    w.setWordWrap(False)
    w.setAlternatingRowColors(True)
    w.setTextElideMode(Qt.ElideMiddle)
    w.verticalHeader().hide()
    w.verticalHeader().setDefaultSectionSize(40)
    w.horizontalHeader().setDefaultAlignment(Qt.AlignLeft|Qt.AlignVCenter)
    for i,width in enumerate(widths):
        if width:
            w.setColumnWidth(i,width)
        else:
            w.horizontalHeader().setSectionResizeMode(i,QHeaderView.Stretch)
    return w


def cell(grid,r,c,text,tip=None):
    item=QTableWidgetItem(str(text))
    item.setToolTip(str(tip or text))
    grid.setItem(r,c,item)
    return item


def msg(parent,title,detail,question=False):
    d=QMessageBox(parent)
    d.setTextFormat(Qt.PlainText)
    d.setWindowTitle(APP)
    d.setText(str(title))
    d.setInformativeText(str(detail)[:3000])
    if question:
        d.setStandardButtons(QMessageBox.Yes|QMessageBox.No)
        d.button(QMessageBox.Yes).setText('確定')
        d.button(QMessageBox.No).setText('取消')
        d.setDefaultButton(QMessageBox.No)
    else:
        d.setStandardButtons(QMessageBox.Ok)
        d.button(QMessageBox.Ok).setText('知道了')
    return d.exec()==QMessageBox.Yes


class Events(QObject):
    report=Signal(object)
    finished=Signal(object)


class Runner(QRunnable):
    def __init__(self,fn,stop):
        super().__init__()
        self.events=Events()
        self.fn=fn
        self.stop=stop

    def run(self):
        stamp=[0.]
        def tick(done,total,name):
            now=time.monotonic()
            if now-stamp[0]>.12:
                self.events.report.emit((done,total,str(name)))
                stamp[0]=now
        try:
            if self.stop.is_set():
                raise InterruptedError('已取消')
            v=self.fn(tick,self.stop)
        except Exception as e:
            self.events.finished.emit((None,str(e) or type(e).__name__))
        else:
            self.events.finished.emit((v,None))


class Belts(QObject):
    """Bound slots give every widget callback affinity to the GUI thread."""
    def __init__(self,done,update):
        super().__init__()
        self.complete=done
        self.update=update

    @Slot(object)
    def report(self,o):
        self.update(*o)

    @Slot(object)
    def finish(self,o):
        self.complete(*o)


class View(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings=QSettings(str(db.ROOT/'preferences.ini'),QSettings.IniFormat)
        self.dark=self.settings.value('dark',False,type=bool)
        self.setWindowTitle(APP+'    •    Satsuki Archive')
        self.setWindowIcon(QIcon(sakura(256,True)))
        self.setAcceptDrops(True)
        self.resize(1100,730)
        self.setMinimumSize(926,640)
        self.pool=QThreadPool(self)
        self.pool.setMaxThreadCount(min(LIMIT,max(1,self.settings.value('workers',LIMIT,type=int))))
        self.workers=set()
        self.stop=threading.Event()
        self.busy=False
        self.last=None
        self.results={}
        self.paths=[[],[],[]]
        self.tables=[]
        self.plan=[]
        self.nav=[]
        self.guard=[]
        self.password=QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText('密碼（選填）')
        self.password.setClearButtonEnabled(True)
        self.password.setMaxLength(256)
        self.picker=QComboBox()
        self.picker.addItems(ENCODINGS)
        self.picker.setToolTip('舊式 ZIP 的檔名編碼，切換後重新預覽即可比對。')
        self.mode=QStackedWidget()
        root=QWidget()
        pane=QHBoxLayout(root)
        pane.setContentsMargins(0,0,0,0)
        pane.setSpacing(0)
        self.setCentralWidget(root)
        side=QFrame()
        side.setObjectName('side')
        side.setFixedWidth(196)
        pane.addWidget(side)
        layout=box(side,17,8)
        mark=label()
        mark.setPixmap(sakura(66,True))
        layout.addSpacing(7)
        layout.addWidget(mark)
        layout.addWidget(label('皐月壓縮','brand'))
        layout.addWidget(label('SATSUKI ARCHIVE','english'))
        layout.addSpacing(25)
        self.group=QButtonGroup(self)
        self.group.setExclusive(True)
        for idx,(title,icon) in enumerate(zip(['解壓縮','建立壓縮檔','字幕配對','復原紀錄','偏好設定'],
                                           ['open','pack','sub','history','settings'])):
            w=btn('   '+title,lambda i=idx:self.go(i),icon,'nav')
            w.setCheckable(True)
            self.group.addButton(w,idx)
            self.nav.append(w)
            layout.addWidget(w)
            self.guard.append(w)
        layout.addStretch()
        self.theme=btn('   深色外觀',self.toggle,'moon','nav')
        layout.addWidget(self.theme)
        layout.addWidget(label('   v2.0    /    本機處理','navnote'))
        page=QWidget()
        page.setObjectName('page')
        pane.addWidget(page,1)
        out=box(page,25,13)
        self.heading=label('','headline')
        self.clear=btn('清空',self.empty,'trash')
        self.remove=btn('移除選取',self.remove_selection)
        out.addLayout(row(self.heading,1,self.remove,self.clear))
        self.guard.extend([self.clear,self.remove])
        out.addWidget(self.mode,1)
        self.choose_pages()
        self.history_page()
        self.config_page()
        self.actions=QFrame()
        self.actions.setObjectName('card')
        opts=box(self.actions,15,12)
        self.nested=QCheckBox('展開內層')
        self.nested.setToolTip('勾選後會將包裡的壓縮檔再解開，原壓縮包仍保留。')
        self.codec=label('檔名')
        self.format=QComboBox()
        self.format.addItems(['智慧選擇','ZIP','7z'])
        vault=btn('取用',self.use_secret,'key')
        vault.setToolTip('從已儲存的密碼選一組')
        self.mask=btn('',self.show_password,'eye')
        self.mask.setToolTip('顯示或隱藏密碼')
        opts.addLayout(row(self.codec,self.picker,self.format,self.nested,(self.password,1),self.mask,vault))
        self.where=QLineEdit()
        self.where.setReadOnly(True)
        self.where.setPlaceholderText('原壓縮檔旁，各自建立新資料夾')
        self.pickdir=btn('選擇位置',self.location,'folder')
        self.resetdir=btn('重設',self.where.clear)
        self.target=label('輸出')
        opts.addLayout(row(self.target,(self.where,1),self.pickdir,self.resetdir))
        self.guard.append(self.actions)
        out.addWidget(self.actions)
        self.bar=QProgressBar()
        self.bar.setTextVisible(False)
        self.status=label('','status')
        self.status.setMinimumWidth(1)
        self.status.setWordWrap(True)
        self.openbtn=btn('開啟位置',self.open_last,'folder')
        self.cancel=btn('取消',self.stop_work,'close')
        self.extra=btn('預覽內容',self.aux,'eye')
        self.go_btn=btn('開始解壓縮',self.run_action,'go','cta')
        self.guard.extend([self.extra,self.go_btn])
        out.addWidget(self.bar)
        out.addLayout(row((self.status,1),self.openbtn,self.cancel,self.extra,self.go_btn))
        self.password.textChanged.connect(self.invalidate)
        self.picker.currentIndexChanged.connect(self.invalidate)
        self.picker.currentIndexChanged.connect(self.code_changed)
        self.apply_theme()
        self.go(0)
        self.bar.hide()
        self.cancel.hide()
        self.openbtn.hide()
        QShortcut(QKeySequence('Ctrl+O'),self,activated=self.choose)
        QShortcut(QKeySequence('Delete'),self,activated=self.remove_selection)
        QShortcut(QKeySequence('Escape'),self,activated=self.stop_work)

    def choose_pages(self):
        descriptions=[
            ('拖曳壓縮檔到這裡','ZIP、7z、RAR、TAR、ISO 與分割檔第一包'),
            ('加入檔案或資料夾','可混合拖入多個項目，先估算壓縮後的大小'),
            ('一起拖入影片和字幕','可加入資料夾或字幕壓縮包，配對後再確認複製')]
        self.drops=[]
        self.grids=[]
        for i,(headline,sub) in enumerate(descriptions):
            page=QWidget()
            page.setObjectName('page')
            self.mode.addWidget(page)
            layout=box(page)
            drop=QFrame()
            drop.setObjectName('drop')
            il=QHBoxLayout(drop)
            il.setContentsMargins(19,13,17,13)
            mark=label()
            mark.setPixmap(sakura(82))
            il.addWidget(mark)
            words=box(gap=5)
            words.addWidget(label(headline,'section'))
            line=label(sub,'small')
            line.setWordWrap(True)
            words.addWidget(line)
            il.addLayout(words,1)
            if i!=0:
                il.addWidget(btn('資料夾',lambda:self.choose(True),'folder'))
            il.addWidget(btn('選取檔案',self.choose,'add'))
            layout.addWidget(drop)
            self.drops.append(drop)
            self.guard.append(drop)
            headers=['檔案名稱','大小','狀態'] if i!=2 else ['影片或來源','配對結果','預定檔名']
            grid=table(headers,[0,116,206] if i!=2 else [0,160,0])
            grid.hint=['選好壓縮檔後，按兩下就能預覽內容','先加入要收藏的檔案，再試算可以省下多少空間','加入同一季的影片與字幕'][i]
            grid.setAcceptDrops(False)
            grid.cellDoubleClicked.connect(lambda r,c:self.double(r))
            layout.addWidget(grid,1)
            self.tables.append(grid)
            if i==2:
                self.pairtip=label('先按「分析集數」。只複製已勾選的字幕，保留原始檔與既有字幕。','small')
                self.pairtip.setWordWrap(True)
                layout.addWidget(self.pairtip)

    def history_page(self):
        page=QWidget()
        page.setObjectName('page')
        self.mode.addWidget(page)
        layout=box(page)
        intro=label('只會移除由皐月解開而且未變更的檔案。新增或編輯過的檔案會留下，原始壓縮包也會保留。','small')
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.logged=table(['時間','解壓縮作業'],[176,0])
        self.logged.setSelectionMode(QAbstractItemView.SingleSelection)
        self.logged.cellDoubleClicked.connect(lambda *_:self.open_history())
        layout.addWidget(self.logged)
        layout.addLayout(row(btn('清除紀錄',self.clear_log,'trash'),1,
                             btn('檢視位置',self.open_history,'folder'),btn('復原選取作業',self.undo,'history','cta')))
        self.guard.append(page)

    def config_page(self):
        page=QWidget()
        page.setObjectName('page')
        self.mode.addWidget(page)
        l=box(page)
        panel=QFrame()
        panel.setObjectName('card')
        p=box(panel,18,10)
        p.addWidget(label('密碼保管','section'))
        note=label('只儲存你主動加入的密碼，透過 Windows 使用者帳戶加密。名稱會顯示在清單裡，請勿用密碼當名稱。','small')
        note.setWordWrap(True)
        p.addWidget(note)
        self.vault=QComboBox()
        p.addLayout(row((self.vault,1),btn('新增密碼',self.new_secret,'add'),btn('移除',self.delete_secret,'trash')))
        l.addWidget(panel)
        pref=QFrame()
        pref.setObjectName('card')
        p=box(pref,18)
        self.parallel=QSpinBox()
        self.parallel.setRange(1,LIMIT)
        self.parallel.setValue(self.pool.maxThreadCount())
        self.parallel.valueChanged.connect(self.set_parallel)
        p.addLayout(row(label('同時解壓縮的數量','section'),1,self.parallel,label('包')))
        p.addWidget(label('同一顆外接硬碟同時讀寫時，可調成 1 包，減少磁頭來回移動。','small'))
        self.menu=QCheckBox('加入檔案總管右鍵選單（僅此帳戶）')
        self.menu.setChecked(db.menu_enabled())
        self.menu.clicked.connect(self.switch_menu)
        p.addWidget(self.menu)
        note=label('Windows 11 可在「顯示其他選項」看到入口。移動或刪除 EXE 前，先取消勾選。','small')
        note.setWordWrap(True)
        p.addWidget(note)
        l.addWidget(pref)
        l.addLayout(row(label('皐月 2.0   •   內含 7-Zip','small'),1,btn('使用說明及授權',self.help)))
        l.addStretch()
        self.guard.append(page)

    def apply_theme(self):
        app=QApplication.instance()
        pal=QStyleFactory.create('Fusion').standardPalette()
        if self.dark:
            for role,col in [(QPalette.Window,'#201d29'),(QPalette.WindowText,'#faeff3'),
                 (QPalette.Base,'#282230'),(QPalette.Text,'#fff2f4'),(QPalette.Button,'#393142'),
                 (QPalette.ButtonText,'#f5eaf1'),(QPalette.PlaceholderText,'#c7bacc')]:
                pal.setColor(role,QColor(col))
        pal.setColor(QPalette.Highlight,QColor('#b5395b'))
        app.setPalette(pal)
        app.setStyleSheet(css(self.dark))
        self.theme.setText('   淺色外觀' if self.dark else '   深色外觀')
        self.theme.setIcon(glyph('light' if self.dark else 'moon','#ffd5df'))

    def toggle(self):
        self.dark=not self.dark
        self.settings.setValue('dark',self.dark)
        self.apply_theme()

    def set_parallel(self,n):
        self.settings.setValue('workers',n)
        self.pool.setMaxThreadCount(n)

    def switch_menu(self,on):
        try:
            db.set_menu(on)
        except Exception as e:
            msg(self,'右鍵選單設定未完成',e)
        self.menu.setChecked(db.menu_enabled())

    def help(self):
        d=QDialog(self)
        d.setWindowTitle('操作方式與授權')
        l=box(d,20)
        area=QPlainTextEdit()
        area.setReadOnly(True)
        base=Path(__file__).parent
        area.setPlainText('\n\n'.join(p.read_text('utf-8-sig',errors='replace') for p in
             [base/'guide.txt',base/'bin'/'License.txt'] if p.exists()))
        l.addWidget(area)
        d.resize(670,490)
        d.exec()

    def use_secret(self):
        choices=db.secrets()
        if not choices:
            msg(self,'還沒有儲存密碼','到「偏好設定」新增一組密碼，之後可用名稱取用。')
            return
        name,ok=QInputDialog.getItem(self,'取用密碼','選擇這次要使用的密碼',choices,0,False)
        if ok:
            try:
                self.password.setText(db.password(name))
            except Exception:
                msg(self,'無法解密','請使用儲存這組密碼時的 Windows 帳戶。')

    def new_secret(self):
        key,ok=QInputDialog.getText(self,'新增密碼','顯示名稱')
        if ok and key.strip():
            if key.strip() in db.secrets():
                return msg(self,'名稱已存在','請改用其他名稱。')
            value,ok=QInputDialog.getText(self,'新增密碼','密碼',QLineEdit.Password)
            if ok:
                try:
                    db.remember(key,value)
                    self.refresh_secrets()
                except Exception as e:
                    msg(self,'未儲存密碼',e)

    def delete_secret(self):
        key=self.vault.currentText()
        if key and msg(self,'移除這組儲存的密碼？',key,True):
            db.forget(key)
            self.refresh_secrets()

    def refresh_secrets(self):
        self.vault.clear()
        self.vault.addItems(db.secrets())

    def show_password(self):
        shown=self.password.echoMode()==QLineEdit.Normal
        self.password.setEchoMode(QLineEdit.Password if shown else QLineEdit.Normal)

    def go(self,i):
        if self.busy:
            return
        self.nav[i].setChecked(True)
        self.mode.setCurrentIndex(i)
        self.heading.setText(['解壓縮','建立壓縮檔','字幕配對','復原紀錄','偏好設定'][i])
        self.notes=['每包各自解開，同名自動另存。','以檔案樣本估算，實際大小依內容而定。',
                    '支援 S01E02、EP02、[02] 及第 2 集。','保留最近 60 筆解壓縮紀錄。','密碼與設定只保留在這台電腦。']
        self.say(self.notes[i])
        for w in [self.remove,self.clear,self.actions,self.extra,self.go_btn]:
            w.setVisible(i<3)
        for w in [self.where,self.pickdir,self.resetdir,self.target]:
            w.setVisible(i==0)
        self.nested.setVisible(i==0)
        self.picker.setVisible(i!=1)
        self.format.setVisible(i==1)
        self.codec.setText('格式' if i==1 else '檔名')
        self.openbtn.hide()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.clear()
        if i<3:
            self.extra.setText(['預覽內容','估算大小','分析集數'][i])
            self.go_btn.setText(['開始解壓縮','儲存壓縮檔','複製字幕'][i])
        if i==3:
            self.refresh_log()
        if i==4:
            self.refresh_secrets()

    def say(self,text):
        self.status.setToolTip(text)
        self.status.setText(text if len(text)<=58 else text[:54]+'…')

    def invalidate(self,*_):
        if self.plan:
            self.plan=[]
            self.render(2)

    def code_changed(self):
        self.render(0)

    def location(self):
        d=QFileDialog.getExistingDirectory(self,'解壓縮到',self.where.text())
        if d:
            self.where.setText(str(Path(d)))

    def choose(self,folder=False):
        if self.busy or self.mode.currentIndex()>2:
            return
        if folder:
            p=QFileDialog.getExistingDirectory(self,'加入資料夾')
            if p:
                self.add([Path(p)])
        else:
            paths,_=QFileDialog.getOpenFileNames(self,'選取檔案','',ALL_ARCHIVES if self.mode.currentIndex()==0 else '所有檔案 (*)')
            if paths:
                self.add([Path(p) for p in paths])

    def dragEnterEvent(self,e):
        if not self.busy and e.mimeData().hasUrls() and all(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self,e):
        if not self.busy:
            self.add([Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()])
            e.acceptProposedAction()

    def add(self,paths):
        i=self.mode.currentIndex()
        if not paths or self.busy:
            return
        if i>2:
            i=0
        if i==0:
            # Ignore additional volumes when the user drops a full set.
            def extra(p):
                if re.search(r'\.\d{3}$',p.name) and p.suffix!='.001':
                    return p.with_suffix('.001') in sources
                if re.search(r'(?i)\.z\d{2}$',p.name):
                    return p.with_suffix('.zip') in sources
                match=re.match(r'(?i)(.*\.part)(\d+)\.rar$',p.name)
                if match and int(match[2])>1:
                    return p.with_name(match[1]+'1'.zfill(len(match[2]))+'.rar') in sources
                return False
            sources=set(paths)
            paths=[p for p in paths if not extra(p)]
            if any(not engine.is_archive(p) or p.is_dir() for p in paths):
                i=2 if any(p.suffix.lower() in pairing.VIDEOS|pairing.SUBTITLES for p in paths) else 1
        if i!=self.mode.currentIndex():
            self.go(i)
        self.invalidate()
        for p in paths:
            if p not in self.paths[i]:
                self.paths[i].append(p)
        self.render(i)
        self.say(f'已加入 {len(self.paths[i])} 個項目。'+self.notes[i])
        self.openbtn.hide()

    def render(self,i):
        grid=self.tables[i]
        grid.setRowCount(0)
        grid.setRowCount(len(self.paths[i]))
        for r,p in enumerate(self.paths[i]):
            cell(grid,r,0,p.name or str(p),p)
            try:
                size='資料夾' if p.is_dir() else human(p.stat().st_size)
            except OSError:
                size='找不到檔案'
            cell(grid,r,1,size)
            cell(grid,r,2,'等待處理' if i!=2 else '待分析')
        if self.paths[i]:
            grid.selectRow(0)

    def remove_selection(self):
        i=self.mode.currentIndex()
        if self.busy or i>2 or self.password.hasFocus():
            return
        grid=self.tables[i]
        if i==2 and self.plan:
            self.invalidate()
            self.say('已回到來源清單，請再選擇要移除的檔案。')
            return
        for r in sorted({p.row() for p in grid.selectedIndexes()},reverse=True):
            del self.paths[i][r]
        self.render(i)
        self.openbtn.hide()
        self.say(f'還有 {len(self.paths[i])} 個項目。')

    def empty(self):
        i=self.mode.currentIndex()
        if not self.busy and i<3:
            self.paths[i].clear()
            self.invalidate()
            self.render(i)
            self.password.clear()
            self.say(self.notes[i])
            self.openbtn.hide()

    def double(self,r):
        if self.busy:
            return
        if self.mode.currentIndex()==0:
            self.aux()
        elif self.mode.currentIndex()==2 and self.plan:
            item=self.plan[r]
            msg(self,'字幕配對',f'{item.source}\n\n{item.target or item.issue}')

    def stop_work(self):
        if self.busy:
            self.stop.set()
            self.cancel.setEnabled(False)
            self.say('正在停止，已完成的檔案會保留。')

    def running(self,state,message=''):
        self.busy=state
        if state:
            self.stop=threading.Event()
            self.openbtn.hide()
            self.bar.setRange(0,0)
        self.cancel.setEnabled(state)
        for w in self.guard:
            w.setEnabled(not state)
        self.bar.setVisible(state)
        self.cancel.setVisible(state)
        self.say(message)

    def submit(self,fn,complete,progress=lambda *_:None):
        worker=Runner(fn,self.stop)
        def finish(result,error):
            self.workers.discard(worker)
            try:
                complete(result,error)
            except Exception as e:
                self.running(False,'操作未完成')
                msg(self,'操作未完成',e)
            finally:
                worker.fn=None
                worker.receiver=None
        worker.receiver=Belts(finish,progress)
        worker.events.finished.connect(worker.receiver.finish,Qt.QueuedConnection)
        worker.events.report.connect(worker.receiver.report,Qt.QueuedConnection)
        self.workers.add(worker)
        self.pool.start(worker)

    def once(self,fn,complete,message='正在處理…',can_stop=True):
        self.running(True,message)
        self.cancel.setVisible(can_stop)
        start=time.monotonic()
        def tick(count,total,name):
            self.bar.setRange(0,1000)
            self.bar.setValue(int(count*1000/max(1,total)))
            self.say(f'{human(count)} / {human(total)}   •   {human(count/max(.1,time.monotonic()-start))}/s')
        def finish(value,error):
            self.running(False)
            if error:
                self.say('已取消' if self.stop.is_set() else '未完成，可調整後重試。')
                if not self.stop.is_set():
                    msg(self,'操作未完成',error)
            else:
                complete(value)
        self.submit(fn,finish,tick)

    def options(self):
        return ENCODINGS[self.picker.currentText()],self.password.text()

    def aux(self):
        i=self.mode.currentIndex()
        if self.busy or i>2:
            return
        items=self.paths[i][:]
        if not items:
            return self.choose()
        enc,pw=self.options()
        if i==0:
            grid=self.tables[i]
            r=max(0,grid.currentRow())
            p=items[r]
            def show(info):
                from viewer import Browser
                word=f'{len(info.entries):,} 項   •   {human(info.total)}'
                cell(grid,r,2,word,'\n'.join(info.warnings) or info.encoding)
                self.say(f'{info.kind}   •   {info.encoding}   •   {word}')
                Browser(self,p,info,enc,pw).exec()
            self.once(lambda _,stop:engine.inspect(p,enc,pw,cancel=stop),show,'讀取內容清單…')
        elif i==1:
            self.once(lambda _,stop:engine.estimate(items,cancel=stop),self.show_size,'取樣估算中…')
        else:
            self.once(lambda _,stop:pairing.plan(items,enc,pw,cancel=stop),self.show_plan,'正在比對影片、字幕和集數…')

    def show_size(self,result):
        src,dst=result['total'],result['estimated']
        desc=f"建議 {result['format'].upper()}   •   {human(src)} → 約 {human(dst)}"
        self.say(desc)
        return desc

    def show_plan(self,matches):
        if not matches:
            self.say('找不到字幕，請加入字幕檔或字幕壓縮包。')
            return
        self.plan=matches
        grid=self.tables[2]
        grid.setRowCount(0)
        grid.setRowCount(len(matches))
        count=0
        for r,m in enumerate(matches):
            tip=f'{m.source}\n→ {m.target or m.issue}'
            name=str(m.source).split(' › ')[-1]
            choice=cell(grid,r,0,Path(name).name,tip)
            cell(grid,r,1,m.issue or '可配對',tip)
            cell(grid,r,2,m.target.name if m.target else '—',tip)
            if m.target and not m.issue:
                choice.setCheckState(Qt.Checked)
                count+=1
        self.say(f'可複製 {count} 筆，略過 {len(matches)-count} 筆。按兩下查看路徑。')

    def run_action(self):
        i=self.mode.currentIndex()
        if self.busy or i>2:
            return
        items=self.paths[i][:]
        if not items:
            return self.choose()
        enc,pw=self.options()
        if i==0:
            def ready(reports):
                warnings=[p.name+'  •  '+w for p,info in reports.items()
                          if info for w in info.warnings if w!='含加密檔案，請使用自己的密碼。']
                if warnings and not msg(self,'開始前請確認這些項目','\n'.join(warnings[:10])+
                                        '\n\n要繼續解壓縮嗎？不會自動執行任何檔案。',True):
                    self.say('已停下，按兩下檔案可先預覽。')
                    return
                self.unpack(items,enc,pw,reports)
            def review(_,stop):
                reports={}
                for path in items:
                    if stop.is_set():
                        raise InterruptedError('已取消')
                    try:
                        reports[path]=engine.inspect(path,enc,pw,cancel=stop)
                    except engine.Cancelled:
                        raise
                    except (OSError,engine.ArchiveError):
                        reports[path]=None  # let each job report its own failure
                return reports
            self.once(review,ready,'正在檢查壓縮檔清單…')
        elif i==1:
            if pw:
                verify,ok=QInputDialog.getText(self,'加密壓縮','再輸入一次密碼，確認無誤',QLineEdit.Password)
                if not ok:
                    return
                if verify!=pw:
                    return msg(self,'兩次輸入不同','請確認密碼後重試。')
            choice=self.format.currentIndex()
            if choice==0:
                def decide(result):
                    self.show_size(result)
                    self.compress(items,result['format'],pw)
                self.once(lambda _,stop:engine.estimate(items,cancel=stop),decide,'正在選擇壓縮方式…')
            else:
                self.compress(items,['auto','zip','7z'][choice],pw)
        elif not self.plan:
            self.aux()
        else:
            matches=[m for r,m in enumerate(self.plan) if not m.issue and m.target and
                     self.tables[2].item(r,0).checkState()==Qt.Checked]
            if not matches:
                return msg(self,'沒有選取項目','請勾選可以配對的字幕。')
            if not msg(self,'複製這些字幕到影片旁？',f'將新增 {len(matches)} 個外掛字幕，既有檔案和原始字幕都會保留。',True):
                return
            def applied(answer):
                written,errors=answer
                self.invalidate()
                if written:
                    self.completed(written[0].parent)
                self.say(f'已複製 {len(written)} 筆，略過 {len(errors)} 筆。')
                if errors:
                    msg(self,'部分字幕已略過','\n'.join(str(e) for e in errors[:10]))
            self.once(lambda _,stop:pairing.apply(matches,enc,pw,cancel=stop),applied,'正在複製字幕…')

    def compress(self,items,fmt,pw,output=None):
        default=items[0].parent/((items[0].stem if len(items)==1 else '皐月封存')+'.'+fmt)
        if output is None:
            name,_=QFileDialog.getSaveFileName(self,'另存新壓縮檔',str(default),f'{fmt.upper()} (*.{fmt})',
                                             options=QFileDialog.DontConfirmOverwrite)
            if not name:
                return
            output=Path(name)
        def done(path):
            self.completed(path.parent)
            self.say(f'已建立 {path.name}   •   {human(path.stat().st_size)}')
            for i in range(len(items)):
                cell(self.tables[1],i,2,'已收錄',str(path))
        self.once(lambda tick,stop:engine.compress(items,output,fmt,pw,tick,stop),done,'開始壓縮…')

    def unpack(self,items,enc,pw,reports):
        grid=self.tables[0]
        where=self.where.text()
        nested=self.nested.isChecked()
        self.running(True,'正在檢查封存內容與可用空間…')
        self.results.clear()
        start=time.monotonic()
        current=[(0,1)]*len(items)
        errors=[]
        finished=[]
        caution=[]
        def refresh():
            done=sum(a for a,b in current)
            ratio=sum(a/max(b,1) for a,b in current)/len(items)
            self.bar.setRange(0,1000)
            self.bar.setValue(int(1000*min(ratio,1)))
            speed=human(done/max(.1,time.monotonic()-start))
            self.say(f'已處理 {len(finished)} / {len(items)} 包   •   {speed}/s')
        def job(r,path):
            cell(grid,r,2,'等待處理')
            def work(tick,stop):
                records={}
                def before(base):
                    tick(0,1,'建立復原紀錄')
                    records.update(db.snapshot(base,stop))
                report=reports[path] or engine.inspect(path,enc,pw,cancel=stop)
                dest=engine.extract(path,Path(where) if where else path.parent,
                    enc,pw,nested,tick,stop,before_publish=before)
                warnings=[]
                try:
                    db.record(dest.name,dest,records)
                except Exception:
                    warnings.append('檔案已解開，無法儲存復原紀錄。請保留原始壓縮檔。')
                return dest,warnings,report.total
            def tick(a,b,name):
                if name=='建立復原紀錄':
                    cell(grid,r,2,name)
                else:
                    current[r]=(a,b)
                    cell(grid,r,2,f'{a/max(1,b):.0%}   {name}')
                    refresh()
            def done(result,error):
                finished.append(r)
                if error:
                    cell(grid,r,2,'已取消' if self.stop.is_set() else '未完成   '+error,error)
                    errors.append(f'{path.name}  •  {error}')
                    current[r]=(1,1)
                else:
                    dest,warnings,total=result
                    current[r]=(max(1,total),max(1,total))
                    self.results[r]=dest
                    caution.extend([path.name+'  •  '+str(w) for w in warnings])
                    cell(grid,r,2,'完成，請留意提示' if warnings else '已解壓縮',str(dest))
                refresh()
                if len(finished)==len(items):
                    self.running(False,f'已解開 {len(self.results)} 包，未完成 {len(errors)} 包。')
                    if self.results:
                        self.completed(self.results[min(self.results)])
                    details=errors+caution
                    if details and not self.stop.is_set():
                        msg(self,'本次解壓縮提醒','\n'.join(details[:12]))
            self.submit(work,done,tick)
        for r,p in enumerate(items):
            job(r,p)

    def completed(self,p):
        self.last=p
        self.openbtn.show()

    def open_last(self):
        p=self.last
        if self.mode.currentIndex()==0:
            p=self.results.get(self.tables[0].currentRow(),p)
        if p and Path(p).is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def refresh_log(self):
        entries=db.history()
        self.logged.setRowCount(len(entries))
        for i,(key,stamp,summary) in enumerate(entries):
            cell(self.logged,i,0,stamp).setData(Qt.UserRole,key)
            cell(self.logged,i,1,summary)
        if entries:
            self.logged.selectRow(0)

    def selected_log(self):
        r=self.logged.currentRow()
        if r<0:
            msg(self,'沒有選取紀錄','請選取一筆已完成的解壓縮作業。')
            return None,None
        key=self.logged.item(r,0).data(Qt.UserRole)
        try:
            return key,db.read_action(key)[0]
        except Exception as e:
            msg(self,'無法讀取這筆紀錄',e)
            return None,None

    def open_history(self):
        key,p=self.selected_log()
        if p and p.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))
        elif p:
            msg(self,'找不到原來的位置',p)

    def clear_log(self):
        if msg(self,'清除所有復原紀錄？','檔案會保留，之後無法用這些紀錄復原。',True):
            db.clear_history()
            self.refresh_log()

    def undo(self):
        key,p=self.selected_log()
        if key and msg(self,'復原這次解壓縮？',f'{p}\n\n將永久移除這次新增且內容未變的檔案。原壓縮檔、修改過或後來新增的檔案都會保留。',True):
            def done(result):
                self.refresh_log()
                self.say(f'已移除 {result[0]} 個未變更檔案，略過 {result[1]} 個。')
            self.once(lambda *_:db.undo(key),done,'正在比對檔案內容…',False)

    def closeEvent(self,event):
        if self.busy:
            event.ignore()
            self.say('請等作業完成，或按「取消」後再關閉。')
            return
        self.pool.waitForDone()
        event.accept()


def start(args):
    app=QApplication([sys.argv[0]])
    app.setStyle('Fusion')
    app.setApplicationName(APP)
    QImageReader.setAllocationLimit(96)
    view=View()
    if args:
        view.add([Path(p).absolute() for p in args if Path(p).exists()])
    view.show()
    return app.exec()


if __name__=='__main__':
    if sys.argv[1:]==['--satsuki-self-test']:
        from acceptance import standalone
        sys.exit(standalone(sys.modules[__name__]))
    sys.exit(start(sys.argv[1:]))
