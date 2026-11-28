"""Create a local Python environment and install the selected dependency group."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import venv


GROUPS = {
    'core': ('requirements.txt', ['requests', 'gmssl', 'tqdm', 'Crypto', 'PIL']),
    'face': ('requirements-face.txt', ['numpy', 'onnxruntime']),
    'video': ('requirements-video.txt', ['cv2']),
    'proxy': ('requirements-proxy.txt', ['mitmproxy']),
    'dev': ('requirements-dev.txt', ['pytest']),
}


def environment_python(directory):
    return directory / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')


def valid_environment(python, directory):
    if not python.is_file():
        return False
    code = ('import pathlib,sys; '
            'sys.exit(not(sys.version_info >= (3,10) and '
            'pathlib.Path(sys.prefix).resolve() == pathlib.Path(sys.argv[1]).resolve()))')
    try:
        result = subprocess.run([str(python), '-I', '-c', code, str(directory)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return False
    return result.returncode == 0


def dependency_check(python, group):
    imports = GROUPS['core'][1] + (GROUPS[group][1] if group != 'core' else [])
    code = ('import importlib,importlib.metadata; '
            f'[importlib.import_module(n) for n in {imports!r}]; '
            'assert importlib.metadata.version("gmssl") == "3.2.2"')
    return subprocess.run([str(python), '-I', '-c', code],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def prepare(root, group='core', check_only=False, venv_dir=None):
    root = Path(root).resolve()
    directory = Path(venv_dir).resolve() if venv_dir is not None else root/'.venv'
    python = environment_python(directory)
    if not valid_environment(python, directory):
        if check_only:
            raise RuntimeError('项目虚拟环境缺失、失效或 Python 版本低于 3.10。')
        if directory.exists():
            # Keep the copied environment; never delete user files to repair it.
            stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
            backup = directory.parent/(directory.name+'.backup-'+stamp)
            directory.rename(backup)
            print('旧虚拟环境已保留为：'+backup.name, flush=True)
        print('正在使用本机 Python 创建 .venv ...', flush=True)
        venv.EnvBuilder(with_pip=True).create(directory)
        if not valid_environment(python, directory):
            raise RuntimeError('新虚拟环境未能启动，请检查本机 Python 的 venv/ensurepip 组件。')
    marker = directory/'.cloudsport-dependencies.json'
    try:
        installed = json.loads(marker.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        installed = {}
    requirement = root/GROUPS[group][0]
    inputs = [root/'requirements.txt']
    if group != 'core':
        inputs.append(requirement)
    digest = hashlib.sha256(b'\0'.join(p.read_bytes() for p in inputs)).hexdigest()
    healthy = dependency_check(python, group)
    if check_only:
        if not healthy or installed.get(group) != digest:
            raise RuntimeError('依赖缺失或清单已更新，请运行 scripts/setup.bat '+group)
        return python
    if not healthy or installed.get(group) != digest:
        print('正在安装依赖组：'+group+'（首次使用需要联网）', flush=True)
        subprocess.run([str(python), '-m', 'pip', 'install', '--disable-pip-version-check',
                        '-r', str(requirement)], cwd=root, check=True)
        if not dependency_check(python, group):
            raise RuntimeError('依赖安装后仍无法导入，请查看上方安装错误。')
        installed[group] = digest
        # Optional groups include the base requirements too.
        installed['core'] = hashlib.sha256((root/'requirements.txt').read_bytes()).hexdigest()
        marker.write_text(json.dumps(installed, indent=2)+'\n', encoding='utf-8')
    return python


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--group', choices=GROUPS, default='core')
    parser.add_argument('--check-only', action='store_true')
    args = parser.parse_args()
    if sys.version_info < (3, 10):
        parser.exit(1, '请安装 Python 3.10 或更新版本。\n')
    try:
        python = prepare(Path(__file__).resolve().parents[1], args.group, args.check_only,
                         Path(__file__).resolve().parents[2]/'.venv')
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f'环境准备失败：{exc}\n请检查 Python、网络及 pip 错误后重试。\n')
    print('Python 就绪：'+str(python))


if __name__ == '__main__':
    main()
