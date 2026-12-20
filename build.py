"""Build a single-file Windows release. Does not replace a good EXE until acceptance passes."""
import os
import sys
import json
from pathlib import Path
import subprocess
import tempfile
from PySide6.QtWidgets import QApplication
from PIL import Image
from style import sakura
from prepare_7zip import FILES, verify

HERE=Path(__file__).resolve().parent
OUT=HERE.parent/'outputs'
NAME='皐月壓縮管理員'
os.chdir(HERE)
for name, digest in FILES.items():
    verify(HERE/'bin'/name, digest)
OUT.mkdir(exist_ok=True)
app=QApplication([])
with tempfile.TemporaryDirectory(dir=HERE,prefix='package-') as td:
    scratch=Path(td)
    logo=scratch/'satsuki.png'
    icon=scratch/'satsuki.ico'
    assert sakura(256,True).save(str(logo))
    with Image.open(logo) as src:
        src.save(icon,sizes=[(s,s) for s in (16,24,32,48,64,128,256)])
    args=[sys.executable,'-B','-m','PyInstaller','--noconfirm','--clean','--onefile','--windowed',
          '--noupx','--log-level','WARN','--icon',str(icon),'--name',NAME,
          '--workpath',str(scratch/'work'),'--distpath',td,'--specpath',td,
          *(item for name in FILES for item in ('--add-data',str(HERE/'bin'/name)+os.pathsep+'bin')),
          '--add-data',str(HERE/'icons')+os.pathsep+'icons',
          '--add-data',str(HERE/'guide.txt')+os.pathsep+'.',
          '--collect-all','pyzipper','--hidden-import','PySide6.QtPdf',
          '--hidden-import','PySide6.QtSvg','--hidden-import','win32timezone']
    for mod in ('numpy','torch','IPython','PyQt6','PyQt5','tkinter','matplotlib','pandas','pytest','scipy','PIL'):
        args.extend(['--exclude-module',mod])
    subprocess.run(args+[str(HERE/'app.py')],check=True)
    exe=scratch/(NAME+'.exe')
    env=dict(os.environ,TEMP=td,TMP=td)
    p=subprocess.Popen([str(exe),'--satsuki-self-test'],creationflags=subprocess.CREATE_NO_WINDOW,env=env)
    code=p.wait(timeout=150)
    # Onefile starts a child process, whose PID may differ from its launcher's PID.
    results=list(scratch.glob('satsuki-qa-*.json'))
    if not results:
        raise RuntimeError(f'EXE did not return acceptance report, exit {code}')
    report=json.loads(results[0].read_text('utf-8'))
    print(report,flush=True)
    if code or 'error' in report or len(report.get('passed',[]))<26:
        raise RuntimeError('EXE acceptance failed')
    os.replace(exe,OUT/exe.name)
    print(OUT/exe.name,flush=True)
