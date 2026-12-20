"""皐月壓縮管理員共用引擎。所有檔案都先寫入專用暫存區，驗收後才交付。"""
from __future__ import annotations

import ctypes
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
import errno
import io
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import unicodedata
import zipfile
import zlib

try:
    import pyzipper
except ImportError:
    pyzipper = None

MIB = 1024 * 1024
CHUNK = 256 * 1024
MAX_ENTRIES = 100_000
MAX_BYTES = 128 * 1024 * MIB
MAX_LIST = 48 * MIB
MAX_RATIO = 1500
MAX_NESTED = 24
SUFFIXES = (
    '.tar.gz', '.tar.bz2', '.tar.xz', '.tar.lzma', '.tgz', '.tbz2', '.tbz',
    '.txz', '.tar', '.zip', '.7z', '.rar', '.iso', '.001',
)
RISK = frozenset((
    '.exe .com .bat .cmd .ps1 .vbs .vbe .js .jse .wsf .wsh .msi .msp .reg '
    '.lnk .url .scf .inf .dll .sys .scr .hta .cpl .jar .sh .desktop .appimage '
    '.chm .docm .xlsm .pptm .appx .msix .pif .application'
).split())
PACKED = frozenset((
    '.7z .rar .zip .gz .bz2 .xz .zst .mp3 .m4a .flac .aac .ogg .opus .mp4 '
    '.m4v .mkv .webm .mov .heic .jpg .jpeg .png .webp .avif .gif .docx .pptx .xlsx'
).split())
RESERVED = re.compile(r'^(con|aux|prn|nul|conin\$|conout\$|(?:lpt|com)[0-9¹²³])$', re.I)
BAD_CHARS = re.compile(r'[\x00-\x1f\x7f<>:"|?*\u202a-\u202e\u2066-\u2069]')


class ArchiveError(Exception):
    """無法安全完成這次操作。"""


class PasswordRequired(ArchiveError):
    pass


class Cancelled(ArchiveError):
    pass


@dataclass
class Entry:
    name: str
    size: int
    is_dir: bool
    suspicious: bool
    encrypted: bool = False
    _index: int = field(default=-1, repr=False)
    _crc: int | None = field(default=None, repr=False)
    _original: str = field(default='', repr=False)


@dataclass
class Info:
    entries: list[Entry]
    total: int
    encoding: str
    warnings: list[str]
    kind: str
    _backend: str = field(default='', repr=False)

    @property
    def encrypted(self):
        return any(e.encrypted for e in self.entries)


def is_archive(path):
    return str(path).casefold().endswith(SUFFIXES)


def _check(cancel):
    if cancel is not None and (cancel() if callable(cancel) else cancel.is_set()):
        raise Cancelled('已取消，沒有交付未完成的檔案。')


def _password(password):
    if not password:
        return b''
    if any(ch in password for ch in '\0\r\n') or len(password.encode()) > 512:
        raise ArchiveError('密碼不可包含換行、空字元，編碼後長度上限 512 位元組。')
    return password.encode('utf-8')


def _local(path):
    path = Path(path).absolute()
    try:
        s = path.lstat()
    except OSError as exc:
        raise ArchiveError(f'無法讀取「{path.name}」，請確認檔案存在且可正常開啟。') from exc
    if (stat.S_ISLNK(s.st_mode) or getattr(s, 'st_file_attributes', 0) & 0x400
            or not (stat.S_ISDIR(s.st_mode) or stat.S_ISREG(s.st_mode))):
        raise ArchiveError(f'不支援連結或特殊檔案「{path.name}」。')
    return s


def _path(name):
    parts = name.replace('\\', '/').split('/')
    while parts and parts[0] == '.':
        parts.pop(0)
    if parts and parts[-1] == '':
        parts.pop()
    if not parts or len(parts) > 96 or len(name) > 1200:
        raise ArchiveError('封存的路徑空白、過長或目錄層次過多。')
    for part in parts:
        if (not part or part in ('.', '..') or part.endswith((' ', '.'))
                or BAD_CHARS.search(part) or len(part.encode('utf-16-le')) > 510
                or RESERVED.fullmatch(part.split('.', 1)[0].rstrip(' '))):
            raise ArchiveError(f'已攔下不安全或無法在 Windows 使用的路徑「{name[:120]!r}」。')
    return '/'.join(parts)


def _safe_size(total, packed):
    if total > MAX_BYTES:
        raise ArchiveError('解壓縮總量超過 128 GiB 上限。')
    if total > 64 * MIB and total > max(packed, 1) * MAX_RATIO:
        raise ArchiveError('預計解壓縮量與壓縮檔大小相差過大，已停止。')


class _Listing:
    def __init__(self, size):
        self.packed = size
        self.entries = []
        self.seen = {}
        self.dirs = set()
        self.total = 0
        self.text_size = 0
        self.warnings = []

    def append(self, name, size, folder=False, encrypted=False, index=-1, crc=None):
        if folder and name.rstrip('/') in ('.', './.'):
            return
        original = name
        name = _path(name)
        self.text_size += len(name)
        if self.text_size > MAX_LIST // 2 or len(self.entries) >= MAX_ENTRIES:
            raise ArchiveError('壓縮檔項目過多或檔名清單過大。')
        key = unicodedata.normalize('NFC', name).casefold()
        if key in self.seen or (not folder and key in self.dirs):
            raise ArchiveError(f'檔名重複或撞名，未覆寫「{name}」。')
        parent = key
        while '/' in parent:
            parent = parent.rsplit('/', 1)[0]
            if self.seen.get(parent) is False:
                raise ArchiveError('檔案與資料夾名稱衝突。')
            self.dirs.add(parent)
            if len(self.dirs) > MAX_ENTRIES:
                raise ArchiveError('目錄項目數量超過上限。')
        self.seen[key] = folder
        if size < 0 or (folder and size):
            raise ArchiveError('項目容量不合理。')
        self.total += size
        _safe_size(self.total, self.packed)
        risk = not folder and Path(name).suffix.casefold() in RISK
        self.entries.append(Entry(name, size, folder, risk, encrypted, index, crc, original))

    def finish(self, encoding, kind, backend):
        hazards = sum(e.suspicious for e in self.entries)
        if hazards:
            self.warnings.append(f'有 {hazards} 個可能執行程式或指令的檔案，請先確認來源。')
        if self.total > 512 * MIB and self.total > self.packed * 100:
            self.warnings.append('解壓縮容量超過原檔 100 倍。')
        if any(e.encrypted for e in self.entries):
            self.warnings.append('含加密檔案，請使用自己的密碼。')
        return Info(self.entries, self.total, encoding, self.warnings, kind, backend)


def _encoding(raw_names, requested):
    forced = (requested or 'auto').lower()
    if forced != 'auto':
        if forced not in {'cp932', 'big5', 'utf-8', 'cp437', 'cp950', 'shift_jis'}:
            raise ArchiveError('不支援這個檔名編碼。')
        return forced
    if not raw_names:
        return 'utf-8'
    for name in raw_names:
        try:
            name.decode('utf-8')
        except UnicodeDecodeError:
            break
    else:
        return 'utf-8'
    scores = {}
    for codec in ('cp932', 'big5', 'cp950', 'cp437'):
        score = 0
        for name in raw_names:
            try:
                text = name.decode(codec)
            except UnicodeDecodeError:
                break
            for c in text:
                if c.isascii():
                    continue
                if '\u3041' <= c <= '\u30ff':
                    score += 5 if codec == 'cp932' else 1
                elif '\u4e00' <= c <= '\u9fff':
                    score += 3
                elif '\uff61' <= c <= '\uff9f':
                    score -= 1
                elif '\ue000' <= c <= '\uf8ff' or '\u2500' <= c <= '\u259f':
                    score -= 5
                else:
                    score -= 2
        else:
            scores[codec] = score
    result = max(scores, key=scores.get)
    return 'big5' if result == 'cp950' else result


def _unicode_zip_name(item, raw):
    # Unicode Path Extra Field 0x7075 只有通過原始檔名 CRC 比對才能採信。
    data = item.extra
    pos = 0
    while pos + 4 <= len(data):
        tag, size = struct.unpack_from('<HH', data, pos)
        pos += 4
        if tag == 0x7075 and size >= 5 and pos + size <= len(data):
            block = data[pos:pos + size]
            if block[0] == 1 and int.from_bytes(block[1:5], 'little') == zlib.crc32(raw):
                with suppress(UnicodeDecodeError):
                    return block[5:].decode('utf-8')
        pos += size
    return None


def _zip_info(path, listing, encoding, password, cancel):
    # zipfile 在建構時已分配整份中央目錄，先限制記憶體用量。
    with path.open('rb') as fp:
        end = zipfile._EndRecData(fp)
        if not end or end[zipfile._ECD_SIZE] > MAX_LIST or end[zipfile._ECD_ENTRIES_TOTAL] > MAX_ENTRIES:
            raise ArchiveError('ZIP 檔尾不完整，或檔名清單超過上限。')
        if end[zipfile._ECD_DISK_NUMBER]:
            return _external_info(path, listing, password, cancel, 'zip')
    with zipfile.ZipFile(path) as z:
        items = z.infolist()
        raw = {}
        names = {}
        aes = False
        for i, item in enumerate(items):
            _check(cancel)
            if item.compress_type == 99:
                aes = True
            elif item.compress_type not in (0, 8, 12, 14):
                return _external_info(path, listing, password, cancel, 'zip')
            if item.flag_bits & 0x800:
                names[i] = item.orig_filename
            else:
                buf = item.orig_filename.encode('cp437')
                unicode_name = _unicode_zip_name(item, buf)
                if unicode_name or buf.isascii():
                    names[i] = unicode_name or item.orig_filename
                else:
                    raw[i] = buf
        codec = _encoding(raw.values(), encoding)
        if aes and pyzipper is None:
            return _external_info(path, listing, password, cancel, 'zip')
        if raw and (encoding or 'auto') == 'auto':
            listing.warnings.append(f'推測舊式 ZIP 檔名為 {codec}，請先核對清單，必要時手動切換。')
        for i, item in enumerate(items):
            mode = stat.S_IFMT(item.external_attr >> 16)
            if mode not in (0, stat.S_IFREG, stat.S_IFDIR) or item.external_attr & 0x400:
                raise ArchiveError('ZIP 內含連結或特殊檔案。')
            try:
                name = names[i] if i in names else raw[i].decode('cp950' if codec == 'big5' else codec)
            except UnicodeDecodeError as exc:
                raise ArchiveError('檔名無法用指定編碼解讀，請改選其他編碼。') from exc
            folder = item.is_dir() or mode == stat.S_IFDIR or bool(item.external_attr & 0x10)
            listing.append(name, item.file_size, folder, bool(item.flag_bits & 1), i)
        return listing.finish(codec, 'zip', 'aes' if aes else 'zip')


class _TarMember(tarfile.TarInfo):
    """在 tarfile 配置延伸標頭的緩衝區前就限制大小。"""
    def _proc_member(self, archive):
        if self.type == tarfile.GNUTYPE_SPARSE:
            raise ArchiveError('不支援稀疏檔。')
        if self.type in (tarfile.GNUTYPE_LONGNAME, tarfile.GNUTYPE_LONGLINK,
                         tarfile.XHDTYPE, tarfile.XGLTYPE, tarfile.SOLARIS_XHDTYPE):
            archive._header_size = getattr(archive, '_header_size', 0) + self.size
            if not 0 <= self.size <= MIB or archive._header_size > MAX_LIST:
                raise ArchiveError('TAR 附加資訊超過容量上限。')
        return super()._proc_member(archive)


def _tar_info(path, listing, cancel):
    with tarfile.open(path, 'r:*', tarinfo=_TarMember) as tar:
        for i, item in enumerate(tar):
            _check(cancel)
            if not (item.isfile() or item.isdir()) or item.issparse():
                raise ArchiveError('TAR 包含連結、稀疏檔或特殊裝置。')
            listing.append(item.name, item.size, item.isdir(), index=i)
    return listing.finish('utf-8', 'tar', 'tar')


def sevenzip():
    """可供介面查詢的 7-Zip 位置。"""
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).absolute().parent))
    for exe in ('7z.exe', '7zz', '7z'):
        candidate = base / 'bin' / exe
        if candidate.is_file() and (os.name == 'nt') == exe.endswith('.exe'):
            return str(candidate)
    if os.name == 'nt':
        for env in ('ProgramFiles', 'ProgramW6432'):
            candidate = Path(os.environ.get(env, 'C:/Program Files')) / '7-Zip/7z.exe'
            if candidate.is_file():
                return str(candidate)
        return None
    return shutil.which('7zz') or shutil.which('7z')


@contextmanager
def _run7(args, password, cancel=None, cwd=None):
    _check(cancel)
    exe = sevenzip()
    if not exe:
        raise ArchiveError('此格式需要 7-Zip。請安裝 7zz 或 7z。')
    pwd = _password(password)
    flags = [] if '-bsp1' in args else ['-bd', '-bsp0']
    proc = subprocess.Popen(
        [exe, '-sccUTF-8', '-spd', *flags, *args],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    err = bytearray()
    stop = threading.Event()

    def read_err():
        while chunk := proc.stderr.read(4096):
            if len(err) < 65536:
                err.extend(chunk)

    def watch():
        while not stop.wait(0.15):
            try:
                _check(cancel)
            except Cancelled:
                with suppress(OSError):
                    proc.kill()
                return

    errors = threading.Thread(target=read_err, daemon=True)
    errors.start()
    if cancel is not None:
        threading.Thread(target=watch, daemon=True).start()
    try:
        # 只能透過輸入管道交給提示欄，避免密碼出現在程序清單、檔名或紀錄中。
        with suppress(BrokenPipeError, OSError):
            proc.stdin.write((pwd + b'\n') * 2)
            proc.stdin.close()
        yield proc.stdout
        code = proc.wait()
        errors.join()
        _check(cancel)
        if code:
            if b'password' in err.lower() or b'encrypted' in err.lower():
                raise PasswordRequired('需要正確密碼，或加密內容已損壞。')
            raise ArchiveError('7-Zip 處理失敗，請確認檔案完整、所有分割檔都在同一資料夾。')
    finally:
        stop.set()
        if proc.poll() is None:
            with suppress(OSError):
                proc.kill()
            proc.wait()
        errors.join()
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            with suppress(OSError):
                stream.close()


def _external_info(path, listing, password, cancel, kind):
    with _run7(['l', '-slt', '-ba', '--', str(path)], password, cancel) as pipe:
        data = pipe.read(MAX_LIST + 1)
        if len(data) > MAX_LIST:
            raise ArchiveError('清單超過容量上限。')
    lines = data.decode('utf-8').replace('\r', '').split('\n')
    fields = {}
    started = False
    for line in (*lines, ''):
        _check(cancel)
        if not started and (not line or line.startswith('Enter password')):
            continue
        started = True
        if line:
            key, sep, value = line.partition(' = ')
            if not sep or not key or key in fields:
                raise ArchiveError('壓縮檔的項目格式有誤，無法安全列出。')
            fields[key] = value
            continue
        if not fields:
            continue
        if 'Path' not in fields or not fields.get('Size', '').isdigit():
            raise ArchiveError('無法確認壓縮檔中的項目或容量。')
        attrs = fields.get('Attributes', '')
        if (any(fields.get(k, '') not in ('', '-') for k in
                ('Symbolic Link', 'Hard Link', 'Reparse', 'Alternate Stream', 'Anti'))
                or re.search(r'(^| )[lcbps][rwx\-]{3}', attrs)):
            raise ArchiveError('壓縮檔內含連結或特殊檔案。')
        folder = (fields.get('Folder') == '+' or attrs.startswith('D')
                  or bool(re.search(r'(^| )d[rwx\-]{3}', attrs)))
        crc = fields.get('CRC')
        listing.append(fields['Path'], int(fields['Size']), folder,
                       fields.get('Encrypted') == '+', crc=int(crc, 16) if crc else None)
        fields.clear()
    return listing.finish('utf-8', kind, '7z')


@contextmanager
def _guard():
    try:
        yield
    except ArchiveError:
        raise
    except (RuntimeError, ValueError, EOFError, OSError, struct.error, zipfile.BadZipFile,
            OverflowError, IndexError, NotImplementedError,
            tarfile.TarError, zlib.error) as exc:
        if 'password' in str(exc).lower():
            raise PasswordRequired('需要正確密碼。') from exc
        if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
            raise ArchiveError('剩餘空間不足。') from exc
        raise ArchiveError('無法完成，請檢查壓縮檔完整性、路徑長度和存取權限。') from exc
    except Exception as exc:
        if pyzipper and isinstance(exc, pyzipper.BadZipFile):
            raise ArchiveError('ZIP 驗證失敗，請確認檔案完整。') from exc
        raise


def inspect(path, encoding='auto', password='', cancel=None):
    """列出經過路徑檢查的項目，不會寫入硬碟。"""
    _check(cancel)
    path = Path(path).absolute()
    size = _local(path).st_size
    if not path.is_file() or not is_archive(path):
        raise ArchiveError('請選擇 ZIP、TAR、7Z、RAR、ISO 或第一個分割檔。')
    lower = path.name.casefold()
    suffix = next(s for s in SUFFIXES if lower.endswith(s))
    with _guard():
        if suffix == '.001':
            for i in range(2, 10001):
                volume = path.with_suffix(f'.{i:03}')
                if not volume.is_file():
                    break
                size += _local(volume).st_size
        listing = _Listing(size)
        if suffix == '.zip':
            return _zip_info(path, listing, encoding, password, cancel)
        if suffix in {'.7z', '.001', '.rar', '.iso'}:
            if suffix == '.001':
                suffix = path.with_suffix('').suffix.casefold() or '.split'
            return _external_info(path, listing, password, cancel, suffix[1:])
        return _tar_info(path, listing, cancel)


def _transfer(reader, writer, entry, state, progress, cancel, checksum=False):
    todo = entry.size
    crc = 0
    while todo:
        _check(cancel)
        chunk = reader.read(min(CHUNK, todo))
        if not chunk:
            return False
        writer.write(chunk)
        if checksum:
            crc = zlib.crc32(chunk, crc)
        todo -= len(chunk)
        state[0] += len(chunk)
        if progress:
            progress(*state, entry.name)
    if checksum and entry._crc is not None and entry._crc != crc:
        raise ArchiveError('資料驗證失敗，請檢查壓縮檔完整性及密碼。')
    return True


def _read(path, info, writer, password, progress, cancel, selection=None):
    state = [0, selection.size if selection else info.total]
    entries = [selection] if selection else info.entries
    pwd = _password(password)
    if not pwd and any(e.encrypted for e in entries):
        raise PasswordRequired('這個檔案需要密碼。')
    if info._backend == '7z':
        # 一律由程式自行建立通過檢查的檔名。7-Zip 只允許輸出內容到管道。
        args = ['x', '-so', '-bso0', '-ssc', '-mmt2']
        if selection:
            args.append('-i!' + selection._original)
        with _run7([*args, '--', str(path)], password, cancel) as pipe:
            complete = True
            for e in entries:
                _check(cancel)
                if e.is_dir:
                    writer(e)
                else:
                    with writer(e) as out:
                        if not _transfer(pipe, out, e, state, progress, cancel, True):
                            complete = False
                            break
            if pipe.read(1):
                raise ArchiveError('7-Zip 輸出超出預期容量，已停止。')
        if not complete:
            raise ArchiveError('檔案內容不完整，請確認所有分割檔皆已取得。')
    elif info._backend in ('zip', 'aes'):
        ctor = pyzipper.AESZipFile if info._backend == 'aes' else zipfile.ZipFile
        with ctor(path) as z:
            items = z.infolist()
            for e in entries:
                _check(cancel)
                if e.is_dir:
                    writer(e)
                    continue
                with z.open(items[e._index], pwd=pwd or None) as reader, writer(e) as out:
                    if not _transfer(reader, out, e, state, progress, cancel) or reader.read(1):
                        raise ArchiveError('ZIP 項目內容與清單不符。')
    else:
        # 循序解讀 TAR，避免預覽以外的重複搜尋及解壓縮。
        with tarfile.open(path, 'r:*', tarinfo=_TarMember) as tar:
            requested = {e._index: e for e in entries}
            for i, item in enumerate(tar):
                _check(cancel)
                if i not in requested:
                    continue
                e = requested.pop(i)
                if item.name != e._original or not (item.isdir() if e.is_dir else item.isfile()):
                    raise ArchiveError('TAR 已變更，請重新選取檔案。')
                if e.is_dir:
                    writer(e)
                else:
                    with tar.extractfile(item) as reader, writer(e) as out:
                        if not _transfer(reader, out, e, state, progress, cancel) or reader.read(1):
                            raise ArchiveError('TAR 項目內容與清單不符。')
                if not requested:
                    break
            if requested:
                raise ArchiveError('TAR 的內容與清單不符。')
    _check(cancel)
    if progress:
        progress(*state, path.name)


def preview(path, name, encoding='auto', password='', limit=8 * MIB, cancel=None):
    """只把選取的檔案讀進記憶體，不寫到檔案系統。"""
    path = Path(path).absolute()
    info = inspect(path, encoding, password, cancel)
    entry = next((e for e in info.entries if e.name == name and not e.is_dir), None)
    if not entry:
        raise ArchiveError('找不到指定檔案。')
    if entry.size > limit or entry.size > 64 * MIB:
        raise ArchiveError('檔案過大，超過預覽容量上限。')
    data = io.BytesIO()

    @contextmanager
    def sink(_):
        yield data

    with _guard():
        _read(path, info, sink, password, None, cancel, selection=entry)
    return data.getvalue()


def _space(directory, required):
    if shutil.disk_usage(directory).free < required + 4 * MIB:
        raise ArchiveError(f'磁碟空間不足，這次至少需要 {required / MIB:.1f} MiB 加上預留空間。')


def _directory(dest):
    dest = Path(dest).absolute()
    dest.mkdir(parents=True, exist_ok=True)
    if not stat.S_ISDIR(_local(dest).st_mode):
        raise ArchiveError('請選擇可寫入的資料夾。')
    return dest.resolve()


def _publish(source, target):
    # Windows 的 rename 本身就拒絕覆寫。Linux 使用原子化「已有目標就失敗」。
    if os.name == 'nt':
        source.rename(target)
    elif sys.platform.startswith('linux') and hasattr(ctypes.CDLL(None), 'renameat2'):
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.renameat2(-100, os.fsencode(source), -100, os.fsencode(target), 1):
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err), str(target))
    elif source.is_file():
        os.link(source, target)
        source.unlink()
    else:
        if os.path.lexists(target):
            raise FileExistsError
        source.rename(target)


def _stem(path):
    stem = path.name
    if stem.lower().endswith('.001'):
        stem = stem[:-4]
    stem = re.sub(r'(?i)\.part0*1\.rar$', '.rar', stem)
    for suffix in SUFFIXES:
        if stem.casefold().endswith(suffix):
            stem = stem[:-len(suffix)]
            break
    stem = stem[:160].rstrip(' .')
    try:
        return _path(stem) if '\\' not in stem else '已解壓縮'
    except ArchiveError:
        return '已解壓縮'


def _expand(path, dest, encoding, password, nested, progress, cancel, budget, depth, before_publish=None):
    info = inspect(path, encoding, password, cancel)
    budget[0] += info.total
    budget[1] += len(info.entries)
    budget[2] += 1
    if (budget[0] > MAX_BYTES or budget[1] > MAX_ENTRIES or budget[2] > MAX_NESTED
            or (depth and budget[0] > max(256 * MIB, budget[3] * MAX_RATIO))):
        raise ArchiveError('多層壓縮檔的合計容量、檔案數或封存數超過上限。')
    _space(dest, info.total + 4096 * len(info.entries))
    with tempfile.TemporaryDirectory(dir=dest, prefix='.satsuki-') as scratch:
        stage = Path(scratch) / 'data'
        stage.mkdir()

        def sink(e):
            target = stage / e.name
            if e.is_dir:
                target.mkdir(parents=True, exist_ok=True)
                return None
            target.parent.mkdir(parents=True, exist_ok=True)
            return target.open('xb')

        _read(path, info, sink, password, progress, cancel)
        if nested and depth < 3:
            for e in info.entries:
                _check(cancel)
                number = re.search(r'(?i)\.part(\d+)\.rar$', e.name)
                if (not e.is_dir and is_archive(e.name)
                        and (not number or int(number[1]) == 1)):
                    child = stage / e.name
                    _expand(child, child.parent, encoding, password, True, progress, cancel, budget, depth + 1)
        if depth == 0 and before_publish is not None:
            _check(cancel)
            before_publish(stage)
        stem = _stem(path)
        for i in range(1, 10001):
            _check(cancel)
            output = dest / (stem if i == 1 else f'{stem} ({i})')
            try:
                _publish(stage, output)
            except FileExistsError:
                continue
            return output
        raise ArchiveError('同名資料夾太多，請指定其他目的地。')


def extract(path, dest, encoding='auto', password='', nested=False, progress=None, cancel=None,
            before_publish=None):
    """建立專用新子資料夾，不覆寫舊資料。巢狀解壓縮限另展開三層，保留原封存。"""
    path = Path(path).absolute()
    _check(cancel)
    with _guard():
        return _expand(path, _directory(dest), encoding, password, nested, progress, cancel,
                       [0, 0, 0, _local(path).st_size], 0, before_publish)


def _sources(paths, cancel=None):
    if isinstance(paths, (Path, str)):
        paths = [paths]
    seen = _Listing(MAX_BYTES)
    sources = []

    def visit(path, name):
        _check(cancel)
        status = _local(path)
        folder = stat.S_ISDIR(status.st_mode)
        if '\\' in path.name or not path.name:
            raise ArchiveError('請選擇一般檔案或資料夾。')
        seen.append(name, 0 if folder else status.st_size, folder)
        sources.append((path, seen.entries[-1]))
        if folder:
            for child in sorted(path.iterdir(), key=lambda p: p.name):
                visit(child, name + '/' + child.name)

    for arg in paths:
        path = Path(arg).absolute()
        visit(path, path.name)
    if not sources:
        raise ArchiveError('請選擇要壓縮的檔案或資料夾。')
    return sources, seen.total


def _stored(path):
    return path.suffix.casefold() in PACKED


def estimate(paths, cancel=None):
    """按副檔名和最多 4 MiB 樣本估算。輸出可能因檔頭、密碼與演算法而不同。"""
    with _guard():
        sources, total = _sources(paths, cancel)
        amount = 0
        files = 0
        samples = 4 * MIB
        for path, e in sources:
            _check(cancel)
            amount += 84 + 2 * len(e.name.encode())
            if e.is_dir:
                continue
            files += 1
            factor = 1 if _stored(path) else .80
            if samples and factor < 1:
                with path.open('rb') as fp:
                    buf = fp.read(min(samples, CHUNK))
                samples -= len(buf)
                if buf:
                    factor = min(1, len(zlib.compress(buf, 3)) / len(buf))
            amount += round(e.size * factor)
        recommended = '7z' if sevenzip() and total > MIB and amount < .85 * total else 'zip'
        return {'total': total, 'estimated': amount + 22, 'format': recommended, 'files': files}


def _zip_write(sources, total, out, pwd, progress, cancel):
    if pwd and not pyzipper:
        raise ArchiveError('ZIP 加密需要 pyzipper。也可以選用 7z 加密。')
    ctor = pyzipper.AESZipFile if pwd else zipfile.ZipFile
    cls = ctor.zipinfo_cls if pwd else zipfile.ZipInfo
    state = [0, total]
    with ctor(out, 'x', compression=zipfile.ZIP_DEFLATED) as z:
        if pwd:
            z.setpassword(pwd)
            z.setencryption(pyzipper.WZ_AES, nbits=256)
        for path, e in sources:
            _check(cancel)
            _local(path)
            item = cls.from_file(path, e.name, strict_timestamps=False)
            if e.is_dir:
                z.writestr(item, b'')
            else:
                item.compress_type = zipfile.ZIP_STORED if _stored(path) else zipfile.ZIP_DEFLATED
                with path.open('rb') as fp, z.open(item, 'w', force_zip64=e.size >= 2**31) as sink:
                    if not _transfer(fp, sink, e, state, progress, cancel) or fp.read(1):
                        raise ArchiveError('壓縮期間檔案已變更，請重新執行。')


def _seven_write(sources, total, out, password, progress, cancel):
    if not sevenzip():
        raise ArchiveError('7z 壓縮需要 7-Zip。')
    work = out.parent
    roots = [(p, e) for p, e in sources if '/' not in e.name]
    base = roots[0][0].parent
    mixed = any(p.parent != base for p, e in roots)
    if mixed:
        _space(work, total * 2)
        base = work / 'source'
        base.mkdir()
        state = [0, total * 2]
        for path, e in sources:
            _check(cancel)
            target = base / e.name
            if e.is_dir:
                target.mkdir()
            else:
                _local(path)
                with path.open('rb') as reader, target.open('xb') as sink:
                    if not _transfer(reader, sink, e, state, progress, cancel) or reader.read(1):
                        raise ArchiveError('壓縮期間檔案已變更。')
                shutil.copystat(path, target)
    packed = all(_stored(p) for p, e in sources if not e.is_dir)
    # 使用 UTF-8 清單避免參數長度不足，且絕不記錄密碼。
    names = work / 'items.txt'
    names.write_text(''.join(e.name + '\n' for p, e in roots), encoding='utf-8')
    options = ['a', '-t7z', '-mmt2', '-mx0' if packed else '-mx5', '-sse', '-scsUTF-8',
               '-bso0', '-bsp1']
    if password:
        options.extend(['-p', '-mhe=on'])
    with _run7([*options, str(out), '@' + str(names)], password, cancel, cwd=base) as pipe:
        partial = b''
        while block := pipe.read1(4096):
            _check(cancel)
            if progress:
                data = partial + block
                for match in re.finditer(rb'(\d{1,3})%', data):
                    percent = min(int(match[1]), 100)
                    progress((total if mixed else 0) + total * percent // 100, total * (2 if mixed else 1), '壓縮中')
                partial = data[-3:]
    # 再讀一次封存清單，避免 7-Zip 套用不同的路徑規則或收錄變動中的檔案。
    report = inspect(out, password=password, cancel=cancel)
    if ({(e.name, e.size, e.is_dir) for e in report.entries}
            != {(e.name, e.size, e.is_dir) for p, e in sources}):
        raise ArchiveError('壓縮後清單與原始項目不符，請確認來源未被修改。')


def compress(paths, output, fmt='auto', password='', progress=None, cancel=None):
    """以輸出副檔名選擇封存格式，拒絕覆寫或把封存寫入來源樹。"""
    _check(cancel)
    pwd = _password(password)
    output = Path(output).absolute()
    _path(output.name)
    fmt = (fmt or 'auto').lower()
    if fmt == 'auto':
        fmt = output.suffix.lstrip('.').lower()
    if fmt not in ('zip', '7z'):
        raise ArchiveError('請選擇 ZIP 或 7z 壓縮格式。')
    if output.suffix.lower() != '.' + fmt:
        output = output.with_name(output.name + '.' + fmt)
    with _guard():
        sources, total = _sources(paths, cancel)
        if os.path.lexists(output):
            raise ArchiveError('已經有同名檔案，請另選名稱。')
        parent = output.parent.resolve()
        for p, e in sources:
            if '/' not in e.name and e.is_dir and parent.is_relative_to(p.resolve()):
                raise ArchiveError('請將壓縮檔存放在來源資料夾之外。')
        parent = _directory(output.parent)
        _space(parent, total + 512 * len(sources))
        with tempfile.TemporaryDirectory(dir=parent, prefix='.satsuki-') as scratch:
            temp = Path(scratch) / ('archive.' + fmt)
            if fmt == 'zip':
                _zip_write(sources, total, temp, pwd, progress, cancel)
            else:
                _seven_write(sources, total, temp, password, progress, cancel)
            _check(cancel)
            if progress:
                progress(total, total, output.name)
            _check(cancel)
            _publish(temp, output)
        return output
