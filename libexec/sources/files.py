"""File records from a project's ripgrep listing."""

from pathlib import Path
import shutil
import subprocess

FIELDS = frozenset(('path', 'parent', 'name', 'relative_path'))
TARGET = 'path'
DISPLAY = 'relative_path'
PREVIEW = 'file'
SELECTION_INPUT = True


def project_root(directory):
    if directory:
        root = Path(directory).resolve()
        if not root.is_dir():
            raise RuntimeError(f'No such directory: {root}')
        return root
    if shutil.which('git'):
        result = subprocess.run(['git', 'rev-parse', '--show-toplevel'], capture_output=True)
        if result.returncode == 0:
            return Path(result.stdout.removesuffix(b'\n').decode('utf-8'))
    return Path.cwd()


RESOLVE = project_root


def collect(state, root):
    project = Path(state['project'])
    result = subprocess.run(['rg', '--no-config', '--files', '--hidden', '--glob', '!.git', '-0'],
                            cwd=project, capture_output=True)
    if result.returncode not in (0, 1):
        raise RuntimeError(result.stderr.decode('utf-8', errors='replace').strip()
                           or f'ripgrep exited with status {result.returncode}')
    entries = []
    for raw in result.stdout.split(b'\0'):
        if not raw:
            continue
        try:
            name = raw.decode('utf-8')
        except UnicodeDecodeError as error:
            raise RuntimeError(f'filename is not valid UTF-8: {raw!r}') from error
        path = project / name
        entries.append(dict(id=name, path=str(path), parent=str(path.parent),
                            name=path.name, relative_path=name))
    return entries
