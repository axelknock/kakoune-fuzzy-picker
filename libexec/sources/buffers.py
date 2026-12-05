"""Open buffer records, preserving exact Kakoune names."""

from pathlib import Path
import shlex
import tempfile

from transport import call, quote

FIELDS = frozenset(('name', 'filetype', 'path'))
FIELD_TYPES = {'path': 'file-path'}
ACCEPTS = frozenset(('file-path',))
TARGET = 'name'
DISPLAY = 'name'
PREVIEW = 'buffer'
RESOLVE = None
SELECTION_INPUT = False


def collect(state, root):
    with tempfile.TemporaryDirectory(dir=root) as directory:
        directory = Path(directory)
        records = directory / 'buffers'
        records.touch()
        # Kakoune's shell variables preserve exact names; unlike a printed
        # buffer list, NUL-delimited records also preserve embedded newlines.
        shell = (r'printf "%s\0%s\0%s\0" "$kak_bufname" "$kak_opt_filetype" "$kak_buffile" >> '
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
    scope = state.get('scope')
    paths = set(scope) if scope is not None else None
    for name, filetype, path in zip(fields[::3], fields[1::3], fields[2::3], strict=True):
        if name and filetype != 'fuzzy-picker' and (paths is None or path in paths):
            entries[name] = dict(id=name, name=name, filetype=filetype, path=path)
    return sorted(entries.values(), key=lambda entry: entry['name'] != state['origin'])


def validate_targets(names):
    # Check every buffer before running an action, without changing focus.
    return ['evaluate-commands -no-hooks -draft ' + quote(f'buffer -- {quote(name)}')
            for name in names]
