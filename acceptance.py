"""User-data-free application smoke test. All writes are scoped to a new temporary directory."""
from pathlib import Path
import tempfile
import time
import sys
import os
import zipfile
import json


def run(ui):
    from PySide6.QtGui import QFontMetrics
    import viewer
    import engine
    import localdata as db
    from PySide6.QtCore import Qt, QTimer
    passed=[]
    original=db.ROOT
    original_msg=ui.msg
    errors=[]
    def message(parent,title,detail,question=False):
        if question:
            return True
        errors.append(str(title)+' '+str(detail))
        return False

    def check(condition,label):
        if not condition:
            raise AssertionError(label+' '+str(errors))
        passed.append(label)

    def wait():
        until=time.monotonic()+35
        while f.busy and time.monotonic()<until:
            q.processEvents()
            time.sleep(.01)
        q.processEvents()
        if f.busy:
            f.stop_work()
            raise TimeoutError('作業尚未完成')
        if errors:
            raise AssertionError(errors)

    with tempfile.TemporaryDirectory(prefix='satsuki-accept-') as temp:
        root=Path(temp)
        db.ROOT=root/'settings'
        ui.msg=message
        f=None
        try:
            q=ui.QApplication.instance() or ui.QApplication([])
            q.setStyle('Fusion')
            f=ui.View()
            f.setAttribute(Qt.WA_DontShowOnScreen)
            f.show()
            q.processEvents()
            check(QFontMetrics(f.heading.font()).inFont('皐'),'font')
            check(Path(engine.sevenzip()).absolute().parent==Path(engine.__file__).absolute().parent/'bin','bundled-7z')
            for i in range(5):
                f.go(i)
                q.processEvents()
                check(f.mode.currentIndex()==i and not f.grab().isNull(),f'page-{i}')
            f.toggle()
            f.toggle()
            db.remember('測試','風の秘密')
            check(db.password('測試')=='風の秘密' and db.secrets()==['測試'],'dpapi')
            db.forget('測試')
            check(not db.secrets(),'forget')
            src=root/'原檔'
            src.mkdir()
            (src/'歌詞.txt').write_text('遠くへ。',encoding='utf-8')
            (src/'字幕.srt').write_text('測試一',encoding='utf-8')
            f.go(1)
            f.add([src])
            f.aux()
            wait()
            check('建議' in f.status.text(),'estimate')
            paths=[]
            for fmt in ['zip','7z']:
                output=root/('加密.'+fmt)
                f.compress([src],fmt,'風の秘密',output)
                wait()
                check(output.is_file() and engine.preview(output,'原檔/字幕.srt',password='風の秘密').decode()=='測試一',fmt+'-password')
                paths.append(output)
            f.go(0)
            f.add(paths)
            f.password.setText('風の秘密')
            f.run_action()
            wait()
            check(len(f.results)==2 and f.results[0]!=f.results[1],'parallel-nonoverwrite')
            check(all((p/'原檔'/'歌詞.txt').read_text('utf8')=='遠くへ。' for p in f.results.values()),'extracted')
            b=viewer.Browser(f,paths[0],engine.inspect(paths[0],password='風の秘密'),'auto','風の秘密')
            b.setAttribute(Qt.WA_DontShowOnScreen)
            QTimer.singleShot(400,b.accept)
            b.exec()
            check(True,'viewer')
            f.go(3)
            check(f.logged.rowCount()==2,'journal')
            key=db.history()[0][0]
            extracted=db.read_action(key)[0]/'原檔'
            (extracted/'歌詞.txt').write_text('我改過了',encoding='utf8')
            extra=extracted/'新檔.txt'
            extra.write_text('新增',encoding='utf8')
            f.undo()
            wait()
            check(extra.exists() and (extracted/'歌詞.txt').read_text('utf8')=='我改過了' and not (extracted/'字幕.srt').exists(),'preserve-edits')
            f.undo()
            wait()
            check(len(db.history())==0 and all(p.exists() for p in paths),'undo')
            f.go(2)
            sub=root/'整季.zip'
            videos=[]
            with zipfile.ZipFile(sub,'w') as z:
                for i in range(1,13):
                    v=root/f'Show S01E{i:02d}.mkv'
                    v.write_bytes(b'test')
                    videos.append(v)
                    z.writestr(f'Show S01E{i:02d}.zh-TW.srt',str(i))
            f.password.clear()
            f.add([*videos,sub])
            f.aux()
            wait()
            check(sum(bool(m.target) for m in f.plan)==12,'plan-12')
            f.run_action()
            wait()
            check(len(list(root.glob('Show *.srt')))==12 and sub.exists(),'copy-12')
            f.go(0)
            f.empty()
            f.add([root/'test.7z.001',root/'test.7z.002',root/'test.7z.003'])
            check(f.paths[0]==[root/'test.7z.001'],'first-volume')
            f.empty()
            legacy=root/'日本.zip'
            with zipfile.ZipFile(legacy,'w') as z:
                z.writestr('zzzz.srt','測試')
            legacy.write_bytes(legacy.read_bytes().replace(b'zzzz','日本'.encode('cp932')))
            f.add([legacy])
            f.run_action()
            wait()
            check((f.results[0]/'日本.srt').read_text('utf-8')=='測試','legacy-zip')
            check(all((Path(ui.__file__).parent/'icons'/n).exists() for n in ['expand.svg','tick.svg']),'icon-files')
            if getattr(sys,'frozen',False):
                import uuid
                import winreg
                # This root is isolated from the actual Explorer registrations.
                test_key='Software\\Satsuki-QA-'+uuid.uuid4().hex
                saved_key=db.MENU_KEY
                db.MENU_KEY=test_key+'\\{}'
                try:
                    db.set_menu(True)
                    check(db.menu_enabled(),'menu-register')
                    db.set_menu(False)
                    check(not db.menu_enabled(),'menu-unregister')
                finally:
                    db.set_menu(False)
                    db.MENU_KEY=saved_key
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER,test_key)
            check(not errors,'no-error')
        finally:
            if f is not None:
                f.close()
                q.processEvents()
            db.ROOT=original
            ui.msg=original_msg
    return passed


def standalone(ui):
    import traceback
    try:
        results=run(ui)
        report={'passed':results}
        code=0
    except BaseException:
        report={'error':traceback.format_exc()}
        code=1
    if getattr(sys,'frozen',False):
        log=Path(tempfile.gettempdir())/f'satsuki-qa-{os.getpid()}.json'
        with log.open('x',encoding='utf8') as f:
            json.dump(report,f,ensure_ascii=False)
    else:
        print(report)
    return code
