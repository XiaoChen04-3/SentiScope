"""Build from a dedicated Windows virtualenv with requirements-desktop.txt."""
import hashlib
import importlib.metadata as metadata
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZipFile, ZIP_DEFLATED


def build():
    root=Path(__file__).resolve().parents[1]
    scratch=root/'.work'
    scratch.mkdir(exist_ok=True)
    args=[sys.executable,'-m','PyInstaller','--noconfirm','--onedir','--windowed',
          '--name','SentiScope','--specpath','.work','--workpath','.work/build',
          '--distpath','.work/dist','--paths','.']
    for f in ('template.html','style.css','report.js'):
        args.extend(['--add-data',str(root/'sentiscope/reporting'/f)+':sentiscope/reporting'])
    subprocess.run([*args,'sentiscope/desktop.py'],cwd=root,check=True)
    release(root)


def release(root):
    dist=root/'.work/dist/SentiScope'
    subprocess.run([str(dist/'SentiScope.exe'),'--self-test'],timeout=90,check=True)
    licenses=dist/'_internal/licenses'
    licenses.mkdir(exist_ok=True)
    shutil.copyfile(Path(sys.base_prefix)/'LICENSE.txt',licenses/'Python.txt')
    for dep in (root/'requirements-desktop.txt').read_text('ascii').splitlines():
        pkg=metadata.distribution(dep.split('==')[0])
        for file in pkg.files or []:
            if 'dist-info' in str(file) and file.name.lower().startswith(('license','copying','notice')):
                shutil.copyfile(pkg.locate_file(file),licenses/(dep+'-'+file.name))
    folder=root/'dist'
    folder.mkdir(exist_ok=True)
    name='SentiScope-win-x64'
    archive=folder/(name+'.zip')
    with ZipFile(archive,'w',ZIP_DEFLATED,compresslevel=5) as z:
        for f in sorted(dist.rglob('*')):
            if f.is_file():
                if f.suffix in {'.db','.jsonl','.csv','.dat'} or 'settings.dat' in f.parts:
                    raise ValueError(f)
                z.write(f,name+'/'+f.relative_to(dist).as_posix())
    with ZipFile(archive) as z:
        assert z.testzip() is None
    print(archive,archive.stat().st_size,hashlib.sha256(archive.read_bytes()).hexdigest())


if __name__=='__main__':
    build()
