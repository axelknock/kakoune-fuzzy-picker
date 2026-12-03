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


class PreviewContent:
    """Load one row independently of how and where the editor paints it."""

    def __init__(self, layout, computed, state, root, notify):
        self.layout = layout
        self.state = state
        self.root = root
        self.jobs = LatestPreview(notify)
        required = needed([*layout['title'], *layout['template']]) if layout else ()
        self.commands = {name: computed[name] for name in required
                         if name in computed and 'argv' in computed[name]}
        self.builtins = {name: computed[name] for name in required
                         if name in computed and 'builtin' in computed[name]}
        self._clear()

    def _clear(self):
        self.key = None
        self.values = {}
        self.builtin_rows = 0

    def reset(self):
        self.jobs.reset()
        self._clear()

    def close(self):
        self.jobs.close()
        self._clear()

    def tick(self):
        self.jobs.tick()

    def accept(self, result):
        generation, values = result
        if self.key is None or generation != self.jobs.generation:
            return False
        self.values.update(values)
        return True

    def _resolve(self, specs, fields, *, cancel=None, max_lines=128):
        result = {}
        for name, spec in specs.items():
            try:
                result[name] = resolve_value(spec, self.state, self.root, fields,
                                             cancel=cancel, max_lines=max_lines)
            except (OSError, RuntimeError, UnicodeError) as error:
                result[name] = f'Preview error ({name}): {error}' if 'argv' in spec else str(error)
        return result

    def lines(self, key, fields, height, count):
        if self.key != key:
            self.reset()
            self.key = key
            if self.commands:
                self.jobs.queue(self.layout['debounce_ms'] / 1000,
                                lambda cancel: self._resolve(self.commands, fields, cancel=cancel))

        size = max(1, height - 3)
        if size > self.builtin_rows:
            self.values.update(self._resolve(self.builtins, fields, max_lines=size))
            self.builtin_rows = size

        values = dict(fields, **self.values)
        for name in self.commands:
            values.setdefault(name, f'Loading {name}…')
        title = interpolate(self.layout['title'], values)
        body = interpolate(self.layout['template'], values)
        heading = f'Preview · main of {count}' if count > 1 else 'Preview'
        return [heading, text_line(title[:512]), '',
                *(text_line(line[:512]) for line in body.split('\n', height)[:height])]
