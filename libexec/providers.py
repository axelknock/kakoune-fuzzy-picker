"""Collect file and buffer candidates and preview them without changing focus."""

import json
from pathlib import Path
import shutil
import shlex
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


def collect_files(project):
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
        entries.append(dict(id=name, text=display(name), target=str(Path(project) / name)))
    return entries


def collect_buffers(state, root):
    with tempfile.TemporaryDirectory(dir=root) as directory:
        directory = Path(directory)
        records = directory / 'buffers'
        records.touch()
        # Kakoune's shell variables preserve exact names; unlike a printed
        # buffer list, NUL-delimited records also preserve embedded newlines.
        shell = (r'printf "%s\0%s\0" "$kak_bufname" "$kak_opt_filetype" >> '
                 + shlex.quote(str(records)))
        record = f'evaluate-commands %sh{{{shell}}}'
        call(state, f'evaluate-commands -no-hooks -draft -buffer * {quote(record)}; '
             f'try %{{ evaluate-commands -no-hooks -draft -buffer {quote("*debug*")} '
             f'{quote(record)} }}', directory)
        try:
            fields = records.read_bytes().decode('utf-8').split('\0')[:-1]
        except UnicodeDecodeError as error:
            raise RuntimeError('A buffer name is not valid UTF-8') from error
    entries = {}
    for name, filetype in zip(fields[::2], fields[1::2]):
        if name and filetype != 'native-picker':
            entries[name] = dict(id=name, text=display(name), target=name)
    return sorted(entries.values(), key=lambda entry: entry['target'] != state['origin'])


def collect(state, root):
    if state['kind'] == 'buffers':
        return collect_buffers(state, root)
    return collect_files(state['project'])


def open_command(kind, entry):
    # Buffer picks must never reopen a file or create a missing buffer.
    command = 'buffer' if kind == 'buffers' else 'edit -existing'
    return f'{command} -- {quote(entry["target"])}'


def preview(state, root, entry, max_lines):
    name = entry['target']
    with tempfile.TemporaryDirectory(dir=root) as directory:
        directory = Path(directory)
        snapshot = directory / 'contents'
        try:
            call(state, f'evaluate-commands -no-hooks -draft -buffer {quote(name)} '
                 f"%{{ execute-keys '%'; echo -to-file {quote(snapshot)} -- %val{{selection}} }}", directory)
            text = snapshot.read_text(errors='replace')
        except RuntimeError as error:
            if state['kind'] == 'buffers':
                raise RuntimeError(f'Buffer is no longer available: {display(name)}') from error
            with open(name, encoding='utf-8', errors='replace') as stream:
                text = stream.read(1024 * 1024)
    lines = text.splitlines()[:max_lines]
    excerpt = '\n'.join(f'  {number:4} {display(line)[:100]}' for number, line in enumerate(lines, 1))
    label = 'buffer' if state['kind'] == 'buffers' else 'file'
    return display(name), excerpt or f'(empty {label})'
