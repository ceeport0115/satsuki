"""所有案例均使用自行產生的短期檔案，避免觸碰使用者資料。"""
from pathlib import Path
import io
import os
import stat
import struct
import subprocess
import tarfile
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile
import zlib

import engine as e


def legacy_zip(name, codec, payload=b'caption'):
    raw = name.encode(codec)
    holder = b'a' * len(raw)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as z:
        z.writestr(holder.decode(), payload)
    return stream.getvalue().replace(holder, raw)


def tiny_rar():
    text=b'satsuki-rar'
    name=b'SAMPLE.TXT'
    def header(kind, flags, fields):
        block=struct.pack('<BHH',kind, flags, 7+len(fields))+fields
        return struct.pack('<H',zlib.crc32(block) & 0xffff)+block
    data=b'Rar!\x1a\x07\0' + header(0x73,0,b'\0'*6)
    filehdr=struct.pack('<IIBIIBBHI',len(text),len(text),2,zlib.crc32(text),0,20,0x30,len(name),32)
    return data + header(0x74,0x8000,filehdr+name) + text + header(0x7b,0,b'')


def tiny_iso():
    text=b'satsuki-iso'
    b=2048
    data=bytearray(24*b)
    def h(v): return struct.pack('<H',v)+struct.pack('>H',v)
    def i(v): return struct.pack('<I',v)+struct.pack('>I',v)
    def item(name,sector=20,size=b,flags=2):
        n=33+len(name)+(len(name)%2==0)
        return (bytes([n,0])+i(sector)+i(size)+bytes([126,12,20,10,11,12,0,flags,0,0])+h(1)+
                bytes([len(name)])+name).ljust(n,b'\0')
    def put(pos,src):
        data[pos:pos+len(src)]=src
    put(16*b,b'\1CD001\1')
    put(16*b+8,b' '*32+b'SATSUKI'.ljust(32))
    put(16*b+80,i(24))
    put(16*b+120,h(1)+h(1)+h(b)+i(10)+struct.pack('<II',18,0)+struct.pack('>II',19,0))
    put(16*b+156,item(b'\0'))
    put(16*b+881,b'\1')
    put(17*b,b'\xffCD001\1')
    put(18*b,struct.pack('<BBIHH',1,0,20,1,0))
    put(19*b,struct.pack('>BBIHH',1,0,20,1,0))
    put(20*b,item(b'\0')+item(b'\1')+item(b'SAMPLE.TXT;1',21,len(text),0))
    put(21*b,text)
    return bytes(data)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dest = self.root / '展開'
        self.src = self.root / '測試集'
        self.src.mkdir()
        (self.src / '空資料夾').mkdir()
        (self.src / '字幕.srt').write_bytes(b'1\n00:00\nHello')
        (self.src / '空白.txt').write_bytes(b'')
        (self.src / '圖像.png').write_bytes(b'png')
        (self.src / 'app.exe').write_bytes(b'demo')

    def make_zip(self, name, files):
        path = self.root / name
        with zipfile.ZipFile(path, 'w') as z:
            for key, value in files.items():
                z.writestr(key, value)
        return path

    def roundtrip(self, fmt, password=''):
        path = self.root / ('測試.' + fmt)
        events = []
        e.compress([self.src], path, password=password, progress=lambda *x: events.append(x))
        self.assertTrue(path.exists())
        info = e.inspect(path, password=password)
        self.assertEqual(events[-1][:2], (info.total, info.total))
        self.assertEqual(info.encrypted, bool(password))
        self.assertEqual(len(info.entries), 6)
        self.assertTrue(info.warnings)
        self.assertEqual([x.name for x in info.entries if x.suspicious], ['測試集/app.exe'])
        self.assertEqual(e.preview(path, '測試集/字幕.srt', password=password),
                         (self.src / '字幕.srt').read_bytes())
        if password:
            with self.assertRaises(e.PasswordRequired):
                e.extract(path, self.dest, password='密碼錯了')
            with self.assertRaises(e.PasswordRequired):
                e.extract(path, self.dest)
            self.assertFalse(list(self.dest.iterdir()))
        destination = e.extract(path, self.dest, password=password,
                                progress=lambda *x: events.append(x))
        self.assertEqual(events[-1][:2], (info.total, info.total))
        self.assertTrue((destination / '測試集/空資料夾').is_dir())
        for f in self.src.iterdir():
            if f.is_file():
                self.assertEqual(f.read_bytes(), (destination / '測試集' / f.name).read_bytes())

    def test_zip(self):
        self.roundtrip('zip')

    @unittest.skipUnless(e.pyzipper, '需要選用的 pyzipper')
    def test_zip_aes(self):
        self.roundtrip('zip', '測試🍊123')

    @unittest.skipUnless(e.sevenzip(), '需要 7-Zip')
    def test_7z(self):
        self.roundtrip('7z')

    @unittest.skipUnless(e.sevenzip(), '需要 7-Zip')
    def test_7z_password(self):
        secret = '平假名あいう'
        with patch.object(e.subprocess, 'Popen', wraps=subprocess.Popen) as popen:
            self.roundtrip('7z', secret)
        for call in popen.call_args_list:
            self.assertNotIn(secret, repr(call))

    def test_legacy_names(self):
        for codec, name in [('cp932', '日本.srt'), ('big5', '臺灣測試.srt'),
                            ('utf-8', '繁體中文.srt'), ('cp932', '第十二話 ひらがな.srt')]:
            with self.subTest(codec=codec):
                p = self.root / '文字.zip'
                p.write_bytes(legacy_zip(name, codec))
                self.assertEqual(e.inspect(p).encoding, codec)
                self.assertEqual(e.inspect(p).entries[0].name, name)
                self.assertEqual(e.preview(p, name, encoding=codec), b'caption')
                self.assertEqual((e.extract(p, self.dest) / name).read_bytes(), b'caption')
        with self.assertRaises(e.ArchiveError):
            e.inspect(p, encoding='utf-8')

    def test_duplicate_batches(self):
        archives = [self.make_zip(f'第{i}集.zip', {'字幕.srt': str(i)}) for i in (1, 2)]
        outputs = [e.extract(p, self.dest) for p in archives]
        copy = e.extract(archives[0], self.dest)
        self.assertEqual((outputs[0] / '字幕.srt').read_text(), '1')
        self.assertEqual((outputs[1] / '字幕.srt').read_text(), '2')
        self.assertEqual(copy.name, '第1集 (2)')

    def test_unsafe(self):
        examples = ('../unsafe', r'..\unsafe', 'C:/Windows/t', '/etc/hosts', '//network/file',
                    'a:stream', 'CON', 'Lpt1.txt', 'cmd\u202e.txt', 'a/b.', 'a. /b', 'a//b')
        for name in examples:
            with self.subTest(name=name):
                path = self.make_zip('danger.zip', {name: 'x'})
                with self.assertRaises(e.ArchiveError):
                    e.extract(path, self.dest)
        self.assertFalse(list(self.dest.iterdir()))

    def test_duplicate_and_link(self):
        symlink = zipfile.ZipInfo('link')
        symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
        for files in ({'abc.txt': 'x', 'ABC.txt': 'y'}, {'file': 'x', 'file/test': 'y'},
                      {'DIR/abc': 'x', 'dir': 'y'}, {symlink: 'target'}):
            path = self.make_zip('dup.zip', files)
            with self.assertRaises(e.ArchiveError):
                e.inspect(path)

    def test_tar_formats(self):
        for ext, mode in [('tar','w'), ('tgz','w:gz'), ('tar.bz2','w:bz2'), ('tar.xz','w:xz')]:
            with self.subTest(ext=ext):
                path = self.root / ('文字.' + ext)
                with tarfile.open(path, mode) as tar:
                    tar.add(self.src, arcname='測試集')
                self.assertEqual(e.preview(path, '測試集/圖像.png'), b'png')
                target = e.extract(path, self.dest)
                self.assertEqual((target / '測試集/圖像.png').read_bytes(), b'png')

    def test_tar_link(self):
        path = self.root / 'link.tar'
        with tarfile.open(path, 'w') as tar:
            item = tarfile.TarInfo('link')
            item.type = tarfile.SYMTYPE
            item.linkname = 'test'
            tar.addfile(item)
        with self.assertRaises(e.ArchiveError):
            e.extract(path, self.dest)

    def test_abort(self):
        event = threading.Event()
        path = self.make_zip('stop.zip', {'x': b'test'})
        with self.assertRaises(e.Cancelled):
            e.extract(path, self.dest, cancel=event, progress=lambda *x: event.set())
        self.assertFalse(list(self.dest.iterdir()))
        event.clear()
        output = self.root / 'cancel.zip'
        with self.assertRaises(e.Cancelled):
            e.compress([self.src], output, cancel=event, progress=lambda *x: event.set())
        self.assertFalse(output.exists())
        self.assertFalse(list(self.root.glob('.satsuki-*')))

    def test_nested_and_publish(self):
        sub = self.make_zip('第一集.zip', {'字幕.srt':'1'})
        full = self.make_zip('整季.zip', {sub.name: sub.read_bytes()})
        seen = []

        def check_before(temp_root):
            self.assertFalse((self.dest / '整季').exists())
            self.assertEqual((temp_root / '第一集/字幕.srt').read_text(), '1')
            seen.append(temp_root)

        output = e.extract(full, self.dest, nested=True, before_publish=check_before)
        self.assertEqual(len(seen), 1)
        self.assertFalse(seen[0].exists())
        self.assertEqual((output / '第一集/字幕.srt').read_text(), '1')
        self.assertTrue((output / sub.name).is_file())

    def test_damaged(self):
        path = self.make_zip('damaged.zip', {'a.txt': 'realdata'})
        path.write_bytes(path.read_bytes().replace(b'realdata', b'badbytes'))
        with self.assertRaises(e.ArchiveError):
            e.extract(path, self.dest)
        self.assertFalse(list(self.dest.iterdir()))

    def test_limits(self):
        path = self.make_zip('info.zip', {'字幕.txt': 'abc'})
        with self.assertRaises(e.ArchiveError):
            e.preview(path, '字幕.txt', limit=1)
        with patch.object(e, 'MAX_BYTES', 2), self.assertRaises(e.ArchiveError):
            e.extract(path, self.dest)
        with patch.object(e.shutil, 'disk_usage', return_value=type('Disk', (), {'free': 2})):
            with self.assertRaises(e.ArchiveError):
                e.extract(path, self.dest)
        with self.assertRaises(e.ArchiveError):
            e._safe_size(100 * e.MIB, 50)
        self.assertFalse(list(self.dest.iterdir()))

    def test_smart(self):
        data = e.estimate([self.src])
        self.assertEqual(data['files'], 4)
        self.assertEqual(data['format'], 'zip')
        self.assertGreater(data['estimated'], 0)
        path = e.compress([self.src], self.root / 'media.zip')
        with zipfile.ZipFile(path) as z:
            self.assertEqual(z.getinfo('測試集/圖像.png').compress_type, zipfile.ZIP_STORED)
            self.assertEqual(z.getinfo('測試集/字幕.srt').compress_type, zipfile.ZIP_DEFLATED)
        with self.assertRaises(e.ArchiveError):
            e.compress([self.src], path)
        with self.assertRaises(e.ArchiveError):
            e.compress([self.src], self.src / 'loop.zip')

    @unittest.skipUnless(e.sevenzip(), '需要 7-Zip')
    def test_split_and_mixed_parents(self):
        more = self.root / 'other.txt'
        more.write_text('hello')
        e.compress([self.src / '字幕.srt', more], self.root / 'mixed.7z')
        for fmt in ('zip', '7z'):
            with self.subTest(fmt=fmt):
                p = e.compress([self.src / '字幕.srt', more], self.root / ('vol.'+fmt))
                data = p.read_bytes()
                p.unlink()
                for i in range(0, len(data), 95):
                    (self.root / f'vol.{fmt}.{i//95+1:03}').write_bytes(data[i:i+95])
                archive = self.root / f'vol.{fmt}.001'
                self.assertEqual(e.preview(archive, 'other.txt'), b'hello')
                out = e.extract(archive, self.dest)
                self.assertEqual((out / 'other.txt').read_bytes(), b'hello')
                self.assertEqual((out / '字幕.srt').read_bytes(), (self.src / '字幕.srt').read_bytes())

    @unittest.skipUnless(e.sevenzip(), '需要 7-Zip')
    def test_rar_iso(self):
        for ext, factory in [('rar', tiny_rar), ('iso', tiny_iso)]:
            with self.subTest(ext=ext):
                archive = self.root / ('test.' + ext)
                archive.write_bytes(factory())
                expected = ('satsuki-' + ext).encode()
                self.assertEqual(e.preview(archive, 'SAMPLE.TXT'), expected)
                output = e.extract(archive, self.dest)
                self.assertEqual((output / 'SAMPLE.TXT').read_bytes(), expected)


if __name__ == '__main__':
    unittest.main()
