"""Resolve lazy row values and schedule only the current asynchronous preview."""

import threading
import time

import providers
from records import action_args
from sources.command import CommandCancelled, read_output


def needed(parts):
    return dict.fromkeys(field for _, field in parts if field is not None)


def interpolate(parts, fields):
    return ''.join(literal + (fields[field] if field is not None else '')
                   for literal, field in parts)


def text_line(value):
    # Retain normal Unicode and spaces without emitting terminal controls.
    return ''.join(c if c.isprintable() or c == '\u200d' else ' ' if c == '\t' else f'\\u{ord(c):04x}'
                   for c in value)


def resolve_value(spec, state, root, fields, *, max_lines=128, cancel=None):
    if 'builtin' in spec:
        argument, = action_args(spec['args'], fields)
        return providers.builtin_preview(state, root, spec['builtin'], argument, max_lines)
    try:
        value = read_output(action_args(spec['argv'], fields), state.get('project'),
                            cancel=cancel, timeout=3, max_output=128 * 1024)
    except UnicodeDecodeError as error:
        raise RuntimeError('Computed command output is not valid UTF-8') from error
    if '\0' in value:
        raise RuntimeError('Computed command output contains NUL')
    return value.rstrip('\r\n')


class LatestPreview:
    """One cancellable running job and one replaceable pending request."""

    def __init__(self, notify):
        self.notify = notify
        self.generation = 0
        self.pending = None
        self.running = None

    def reset(self):
        self.generation += 1
        self.pending = None
        if self.running:
            self.running[0].set()

    def queue(self, delay, resolve):
        self.pending = (self.generation, time.monotonic() + delay, resolve)

    def tick(self):
        if self.running:
            if self.running[1].is_alive():
                return
            self.running = None
        if self.pending is None or time.monotonic() < self.pending[1]:
            return
        ident, _, resolve = self.pending
        self.pending = None
        cancel = threading.Event()

        def run():
            try:
                values = resolve(cancel)
            except CommandCancelled:
                return
            self.notify((ident, values))

        thread = threading.Thread(target=run, daemon=True)
        self.running = (cancel, thread)
        thread.start()

    def close(self):
        self.reset()
        if self.running:
            self.running[1].join(timeout=1)
