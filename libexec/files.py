"""Enumerate files and preview the open buffer or its contents on disk."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from transport import call, quote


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


def display(value):
    return json.dumps(str(value), ensure_ascii=False)[1:-1]


def collect(project):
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
        entries.append(dict(id=name, text=display(name), file=str(Path(project) / name)))
    return entries


def preview(state, root, entry, max_lines):
    name = entry['file']
    with tempfile.TemporaryDirectory(dir=root) as directory:
        directory = Path(directory)
        snapshot = directory / 'contents'
        try:
            call(state, f'evaluate-commands -no-hooks -draft -buffer {quote(name)} '
                 f"%{{ execute-keys '%'; echo -to-file {quote(snapshot)} -- %val{{selection}} }}", directory)
            text = snapshot.read_text(errors='replace')
        except RuntimeError:
            with open(name, encoding='utf-8', errors='replace') as stream:
                text = stream.read(1024 * 1024)
    lines = text.splitlines()[:max_lines]
    excerpt = '\n'.join(f'  {number:4} {display(line)[:100]}' for number, line in enumerate(lines, 1))
    return display(name), excerpt or '(empty file)'
