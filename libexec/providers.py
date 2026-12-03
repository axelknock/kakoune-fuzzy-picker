"""Preview picker targets without changing focus."""

import os
from pathlib import Path
import shlex
import stat
import tempfile

from records import display
from transport import call, quote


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


def disk_preview_rows(project, name, count):
    try:
        relative = Path(name).relative_to(project)
    except ValueError as error:
        raise RuntimeError('Preview target is outside the project files') from error
    if not relative.parts or '..' in relative.parts:
        raise RuntimeError('Preview target is outside the project files')
    # Open relative to the project without following substituted symlinks.
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(project, directory_flags)
    try:
        for part in relative.parts[:-1]:
            child = os.open(part, directory_flags, dir_fd=parent)
            os.close(parent)
            parent = child
        leaf = relative.parts[-1]
        before = os.stat(leaf, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode):
            raise RuntimeError(f'Preview requires a regular file: {display(name)}')

        # Validate the opened file as well. O_NONBLOCK keeps open from waiting
        # if a nonregular file replaces the candidate after the first check.
        fd = os.open(leaf, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
        try:
            opened = os.fstat(fd)
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise RuntimeError(f'Preview file changed while opening: {display(name)}')
            with os.fdopen(fd, 'rb', closefd=False) as stream:
                text = stream.read(1024 * 1024).decode('utf-8', errors='replace')
        finally:
            os.close(fd)
    finally:
        os.close(parent)
    return text.splitlines()[:count]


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
            lines = disk_preview_rows(state['project'], name, max_lines)
    excerpt = '\n'.join(f'  {number:4} {display(line)[:PREVIEW_TEXT_WIDTH]}'
                        for number, line in enumerate(lines, 1))
    return display(name), excerpt or f'(empty {strategy})'
