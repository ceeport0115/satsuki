"""Local, per-user operation journal, protected by Windows DPAPI."""
import contextlib
import hashlib
import json
import os
import sqlite3
import stat
import sys
import time
from pathlib import Path

import win32crypt
import winreg

ROOT = Path(os.environ["LOCALAPPDATA"]) / "SatsukiArchive"
MENU_KEY = r"Software\Classes\{}\shell\SatsukiArchive"
MENU_CLASSES = ('*', 'Directory')


@contextlib.contextmanager
def db():
    ROOT.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(ROOT / 'local.db', timeout=20)) as conn:
        with conn:
            conn.execute("CREATE TABLE IF NOT EXISTS secrets (name TEXT PRIMARY KEY,data BLOB)")
            conn.execute("CREATE TABLE IF NOT EXISTS actions (id INTEGER PRIMARY KEY,date TEXT,summary TEXT,data BLOB)")
            yield conn


def seal(data):
    raw = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode()
    return win32crypt.CryptProtectData(raw, 'Satsuki Archive', None, None, None, 1)


def open_seal(data):
    return json.loads(win32crypt.CryptUnprotectData(data, None, None, None, 1)[1])


def secrets():
    with db() as c:
        return [r[0] for r in c.execute("SELECT name FROM secrets ORDER BY name")]


def password(key):
    with db() as c:
        record = c.execute("SELECT data FROM secrets WHERE name=?", (key,)).fetchone()
        if not record:
            raise ValueError('找不到這組密碼')
        return open_seal(record[0])


def remember(key, value):
    if not key.strip() or not value or len(key) > 100:
        raise ValueError('請填寫名稱和密碼，名稱限 100 個字。')
    with db() as c:
        c.execute("INSERT INTO secrets VALUES (?,?)", (key.strip(), seal(value)))


def forget(key):
    with db() as c:
        c.execute('DELETE FROM secrets WHERE name=?', (key,))


def link(p):
    s = p.lstat()
    return stat.S_ISLNK(s.st_mode) or bool(getattr(s, 'st_file_attributes', 0) & 0x400)


def fingerprint(p, cancel=None):
    a = p.stat(follow_symlinks=False)
    if not stat.S_ISREG(a.st_mode) or link(p):
        raise ValueError('無法記錄連結或裝置')
    digest = hashlib.sha256()
    with p.open('rb') as src:
        while block := src.read(1024*1024):
            if cancel and cancel.is_set():
                raise InterruptedError('已取消')
            digest.update(block)
    b = p.stat(follow_symlinks=False)
    if (a.st_ino,a.st_size,a.st_mtime_ns) != (b.st_ino,b.st_size,b.st_mtime_ns):
        raise ValueError('建立紀錄時檔案已變動')
    return [str(b.st_ino), b.st_size, b.st_mtime_ns, digest.hexdigest()]


def snapshot(root, cancel=None):
    root = Path(root)
    listing = {}
    for folder, dirs, files in os.walk(root):
        d = Path(folder)
        if link(d) or any(link(d / n) for n in dirs):
            raise ValueError('無法記錄連結')
        listing[str(d.relative_to(root))] = str(d.lstat().st_ino)
        for name in files:
            p = d / name
            listing[str(p.relative_to(root))] = fingerprint(p, cancel)
    return listing


def record(label, root, listing):
    # Only data explicitly created by this operation may enter the journal.
    data = seal([str(Path(root).absolute()), listing])
    with db() as c:
        c.execute('INSERT INTO actions(date, summary, data) VALUES(?,?,?)',
                  (time.strftime('%Y/%m/%d  %H:%M'),label,data))
        c.execute('DELETE FROM actions WHERE id NOT IN (SELECT id FROM actions ORDER BY id DESC LIMIT 60)')


def history():
    with db() as c:
        return c.execute('SELECT id,date,summary FROM actions ORDER BY id DESC').fetchall()


def clear_history():
    with db() as c:
        c.execute('DELETE FROM actions')


def read_action(index):
    with db() as c:
        row = c.execute('SELECT data FROM actions WHERE id=?', (index,)).fetchone()
        if not row:
            raise ValueError('這筆紀錄已移除')
        path, items = open_seal(row[0])
        return Path(path), items


def undo(index):
    root, entries = read_action(index)
    if not root.is_absolute() or root == Path(root.anchor) or '.' not in entries:
        raise ValueError('復原位置無效。')
    if any(link(x) for x in [root, *root.parents] if x.parent != x):
        raise ValueError('已停止，資料夾路徑中有連結。')
    removed, skipped = 0, 0
    for relative in sorted(entries, key=lambda s: len(Path(s).parts), reverse=True):
        p = root / relative
        expected = entries[relative]
        try:
            if p != root and (not p.is_relative_to(root) or '..' in Path(relative).parts):
                raise ValueError()
            folder = p if isinstance(expected, str) else p.parent
            while True:
                if link(folder) or str(folder.lstat().st_ino) != entries.get(str(folder.relative_to(root))):
                    raise ValueError()
                if folder == root:
                    break
                folder = folder.parent
            if isinstance(expected, str):
                p.rmdir()  # leaves extra and edited files intact
            elif fingerprint(p) == expected:
                p.unlink()
                removed += 1
            else:
                skipped += 1
        except (OSError, ValueError):
            if not isinstance(expected, str):
                skipped += 1
    with db() as c:
        c.execute('DELETE FROM actions WHERE id=?', (index,))
    return removed, skipped


def menu_enabled():
    try:
        for cls in MENU_CLASSES:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, MENU_KEY.format(cls)+r'\command') as k:
                if winreg.QueryValueEx(k, '')[0] != f'"{sys.executable}" "%1"':
                    return False
        return True
    except OSError:
        return False


def set_menu(enabled):
    if not getattr(sys,'frozen',False):
        raise RuntimeError('從正式 EXE 才能設定右鍵選單。')
    for cls in MENU_CLASSES:
        key = MENU_KEY.format(cls)
        if enabled:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
                for name,value in [('','用皐月壓縮管理員開啟'),('Icon',f'"{sys.executable}",0')]:
                    winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
                with winreg.CreateKey(k,'command') as cmd:
                    winreg.SetValueEx(cmd,'',0,winreg.REG_SZ,f'"{sys.executable}" "%1"')
        else:
            with contextlib.suppress(FileNotFoundError):
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key+r'\command') as k:
                    if winreg.QueryValueEx(k,'')[0] != f'"{sys.executable}" "%1"':
                        continue
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key+r'\command')
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
