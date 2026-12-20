"""取得 Windows x64 版所需的三個 7-Zip 檔案。只在手動執行時下載。"""
from pathlib import Path
import hashlib
import os
import subprocess
import tempfile
import urllib.request

BASE = 'https://github.com/ip7z/7zip/releases/download/26.06/'
DOWNLOADS = {
    '7zr.exe': 'e80db2dad715a6c5adabe292d31ed54e11f4e9b99ca349827b50573b175891bc',
    '7z2606-x64.exe': '9b697f65ecc2d9b0152f5ee96d72dde522a7827690349d9307935dacf40f42ec',
}
FILES = {
    '7z.exe': 'dc0493429fe28136fcb177a0e77c9875cbb3b0bff5f2f8eeba4df302e98cef76',
    '7z.dll': '500db9eb17f3c21b729ba41dd02ecfe1823da05028c7e4ba129084cc74cc364e',
    'License.txt': '519ac0a4bded9c18ea02e0afb71f663d8c47373bd9facd3ac96a79f51d77765d',
}


def verify(path, expected):
    if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f'{path.name} 未通過 SHA-256 核對。')


def prepare(dest):
    if os.name != 'nt':
        raise SystemExit('此步驟適用於 Windows x64。')
    if dest.is_symlink() or dest.is_junction():
        raise ValueError('bin 不能是連結。')
    dest.mkdir(exist_ok=True)
    missing = []
    for name, digest in FILES.items():
        target = dest / name
        if os.path.lexists(target):
            verify(target, digest)
        else:
            missing.append(name)
    if missing:
        with tempfile.TemporaryDirectory(dir=dest.parent, prefix='package-7z-') as folder:
            work = Path(folder)
            for name,digest in DOWNLOADS.items():
                with urllib.request.urlopen(BASE + name, timeout=60) as response:
                    (work/name).write_bytes(response.read(8 * 1024**2))
                verify(work/name,digest)
            subprocess.run([str(work/'7zr.exe'),'e','7z2606-x64.exe',*FILES,'-y'],
                           cwd=work,check=True,timeout=45,stdout=subprocess.DEVNULL)
            for name,digest in FILES.items():
                verify(work/name,digest)
            for name in missing:
                (work/name).rename(dest/name)
    print('7-Zip 26.06 x64 已就緒。')


if __name__=='__main__':
    prepare(Path(__file__).resolve().parent/'bin')
