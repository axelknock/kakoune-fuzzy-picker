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
        entries.append(dict(id=name, match_text=name, text=display(name), target=str(Path(project) / name)))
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
            entries[name] = dict(id=name, match_text=name, text=display(name), target=name)
    return sorted(entries.values(), key=lambda entry: entry['target'] != state['origin'])



SOURCES = {
    'files': (project_root, lambda state, root: collect_files(state['project'])),
    'buffers': (None, collect_buffers),
}


def collect(state, root):
    return SOURCES[state['definition']['source']][1](state, root)


PREVIEW_MAX_ROWS = 128
PREVIEW_TEXT_WIDTH = 100
# UTF-8 requires at most four bytes per displayed code point.
PREVIEW_ROW_BYTES = PREVIEW_TEXT_WIDTH * 4


def live_preview_rows(state, directory, name, count):
    commands = directory / 'rows.kak'
    # Select a short byte range on each requested line, not the entire buffer.
    # A column beyond the end of its line clamps to that line's newline.
    snapshots = [directory / f'row-{line}' for line in range(1, count + 1)]
    commands.write_text(''.join(
        f'select {line}.1,{line}.{PREVIEW_ROW_BYTES}; '
        f'echo -to-file {quote(snapshot)} -- %val{{selection}}\n'
        for line, snapshot in enumerate(snapshots, 1)), encoding='utf-8')
    # Kakoune stops at the actual line count so it never repeats the last row.
    call(state, f'evaluate-commands -no-hooks -draft -buffer {quote(name)} '
         f'%{{ evaluate-commands %sh{{ head -n "$kak_buf_line_count" < '
         f'{shlex.quote(str(commands))} }} }}', directory)
    return [snapshot.read_bytes()[:PREVIEW_ROW_BYTES].rstrip(b'\r\n')
            .decode('utf-8', errors='replace') for snapshot in snapshots if snapshot.exists()]


def preview(state, root, entry, max_lines):
    strategy = state['definition']['preview']
    name = entry['target']
    max_lines = max(1, min(PREVIEW_MAX_ROWS, max_lines))
    with tempfile.TemporaryDirectory(dir=root) as directory:
        directory = Path(directory)
        try:
            lines = live_preview_rows(state, directory, name, max_lines)
        except RuntimeError as error:
            if strategy == 'buffer':
                raise RuntimeError(f'Buffer is no longer available: {display(name)}') from error
            with open(name, encoding='utf-8', errors='replace') as stream:
                lines = stream.read(1024 * 1024).splitlines()[:max_lines]
    excerpt = '\n'.join(f'  {number:4} {display(line)[:PREVIEW_TEXT_WIDTH]}'
                        for number, line in enumerate(lines, 1))
    return display(name), excerpt or f'(empty {strategy})'
