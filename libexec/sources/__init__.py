"""Built-in source registry.

A source declares its string fields (FIELDS), action default (TARGET), display
default (DISPLAY), supported preview (PREVIEW), and whether it accepts a
project directory (RESOLVE, or None). collect(state, root) returns plain,
JSON-compatible dictionaries: a stable string id plus the declared fields.
The picker, not the source, chooses what to show, match, or pass to actions.
"""

from . import buffers, files

SOURCES = {'files': files, 'buffers': buffers}


def resolve(spec):
    if isinstance(spec, dict):
        from .command import CommandSource

        return CommandSource(spec)
    if isinstance(spec, str) and spec in SOURCES:
        return SOURCES[spec]
    raise RuntimeError(f'Invalid picker definition source: {spec!r}')
