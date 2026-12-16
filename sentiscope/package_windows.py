"""Build a Windows desktop release from the locked desktop extra."""
import argparse
import hashlib
import importlib.metadata as metadata
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED


def lock_desktop(root):
    """Run in the Windows build-tools environment with the build extra installed."""
    subprocess.run([sys.executable, '-m', 'piptools', 'compile', '--extra', 'desktop',
        '--allow-unsafe', '--no-annotate', '--no-header', '--strip-extras',
        '--no-emit-index-url', '--no-emit-trusted-host', '--output-file',
        'requirements-desktop.lock.txt', 'pyproject.toml'], cwd=root, check=True)


def locked_distributions(root):
    from packaging.requirements import Requirement
    lock = root/'requirements-desktop.lock.txt'
    packages = []
    for line in lock.read_text('utf8').splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        req = Requirement(line)
        if req.marker and not req.marker.evaluate():
            continue
        pkg = metadata.distribution(req.name)
        if pkg.version not in req.specifier:
            raise ValueError(f'{req.name} 版本与桌面锁定清单不符')
        packages.append(pkg)
    return packages


def collect_licenses(packages, folder):
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(sys.base_prefix)/'LICENSE.txt', folder/'Python.txt')
    missing = []
    for pkg in packages:
        name = pkg.metadata['Name']
        files = [f for f in pkg.files or [] if '.dist-info' in str(f)
                 and f.name.lower().startswith(('license', 'copying', 'notice'))]
        if not files:
            missing.append(name)
        for i, file in enumerate(files):
            shutil.copyfile(pkg.locate_file(file), folder/f'{name}-{i}-{file.name}')
    if missing:
        (folder/'missing-license-files.txt').write_text('\n'.join(missing), 'utf8')
    return missing


def release(root, build_dir, packages):
    dist = build_dir/'dist/SentiScope'
    subprocess.run([str(dist/'SentiScope.exe'), '--self-test'], timeout=90, check=True)
    collect_licenses(packages, dist/'_internal/licenses')
    shutil.copyfile(root/'requirements-desktop.lock.txt', dist/'requirements-desktop.lock.txt')
    archive = build_dir/'SentiScope-win-x64.zip'
    with ZipFile(archive, 'w', ZIP_DEFLATED, compresslevel=5) as z:
        for file in sorted(dist.rglob('*')):
            if file.is_file():
                if file.suffix in {'.db', '.jsonl', '.csv', '.dat'}:
                    raise ValueError('发布目录包含运行数据')
                z.write(file, 'SentiScope-win-x64/'+file.relative_to(dist).as_posix())
    with ZipFile(archive) as z:
        if z.testzip() is not None:
            raise ValueError('压缩包校验失败')
    print(archive, archive.stat().st_size, hashlib.sha256(archive.read_bytes()).hexdigest())
    return archive


def build():
    if sys.platform != 'win32':
        raise ValueError('桌面发布需要 Windows')
    root = Path(__file__).resolve().parents[1]
    packages = locked_distributions(root)
    scratch = root/'.work'
    scratch.mkdir(exist_ok=True)
    build_dir = Path(tempfile.mkdtemp(prefix='release-', dir=scratch))
    args = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onedir', '--windowed',
            '--name', 'SentiScope', '--specpath', str(build_dir),
            '--workpath', str(build_dir/'build'), '--distpath', str(build_dir/'dist'), '--paths', str(root)]
    for file in ('template.html', 'style.css', 'report.js', 'chart.js', 'text.js', 'text.css'):
        args.extend(['--add-data', str(root/'sentiscope/reporting'/file)+':sentiscope/reporting'])
    subprocess.run([*args, 'sentiscope/desktop.py'], cwd=root, check=True)
    return release(root, build_dir, packages)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lock', action='store_true', help='重新解析桌面依赖并更新锁定清单')
    args = parser.parse_args()
    if args.lock:
        lock_desktop(Path(__file__).resolve().parents[1])
    else:
        build()
