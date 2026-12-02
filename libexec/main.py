"""Native picker controller; Nucleo owns matching, Kakoune owns its interface."""

import json
import os
from pathlib import Path
import queue
import re
import shlex
import signal
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

from transport import KAK, call, quote
import providers

NUCLEO = Path(__file__).with_name('nucleo-helper-util')
PREVIEW_COMMAND = 'native-picker-event preview'


def fit_column(text, width):
    from wcwidth import wcwidth, wcswidth

    if wcswidth(text) <= width:
        return text + ' ' * (width - max(0, wcswidth(text)))
    result = ''
    for character in text:
        if wcswidth(result + character) > width - 1:
            break
        if wcwidth(character) >= 0:
            result += character
    return result + '…' + ' ' * max(0, width - wcswidth(result) - 1)


def display_spec(position, markup):
    # Option tuples and display markup have separate escaping layers.
    return position + '|' + markup.replace('\\', '\\\\').replace('|', '\\|')


def literal_markup(text):
    return text.replace('\\', '\\\\').replace('{', '\\{')


def right_preview(row, candidate, left_width, markup):
    from wcwidth import wcswidth

    specs = []
    visible = ''
    byte = 1
    clipped = False
    for character in candidate:
        if not clipped and wcswidth(visible + character) <= left_width - 2:
            visible += character
        else:
            # Zero-width atoms retain native cursor positions in clipped text.
            specs.append(display_spec(f'{row}.{byte},{row}.{byte}', '\u200b' if clipped else '…'))
            if not clipped:
                visible += '…'
            clipped = True
        byte += len(character.encode())
    padding = ' ' * max(0, left_width - wcswidth(visible) - 1)
    # Insert after the newline so the native cursor stays in the candidate area.
    specs.append(display_spec(f'{row}.{byte + 1}+0', '{+F@Default}' + padding + '│ ' + markup))
    return specs


def start(args):
    kind, directory, session, client, origin, selections, main, limit, preview = args
    preview = preview == 'true'
    if kind not in ('files', 'buffers'):
        raise RuntimeError(f'Unknown picker provider: {kind}')
    project = str(providers.project_root(directory)) if kind == 'files' else None
    if not os.access(NUCLEO, os.X_OK):
        raise RuntimeError('Picker matcher is missing. Reinstall the plugin.')
    try:
        import wcwidth
    except ImportError as error:
        raise RuntimeError('Picker requires the Python wcwidth package.') from error
    limit = max(1, int(limit))
    root = Path(tempfile.mkdtemp(prefix='kak-pick-', dir='/tmp'))
    name = '*native-picker-' + root.name + '*'
    state = dict(session=session, client=client, origin=origin, selections=selections,
                 main=main, kind=kind, project=project, limit=limit, name=name, preview=preview)
    (root / 'state').write_text(json.dumps(state))
    with (root / 'log').open('w') as log:
        # No threads exist yet: reuse this interpreter for the detached worker.
        sys.stdout.flush()
        pid = os.fork()
        if pid == 0:
            os.setsid()
            with open(os.devnull) as null:
                os.dup2(null.fileno(), 0)
            os.dup2(log.fileno(), 1)
            os.dup2(log.fileno(), 2)
            try:
                serve(root)
            finally:
                sys.stdout.flush()
                sys.stderr.flush()
                os._exit(0)
    deadline = time.monotonic() + 3
    while not (root / 'socket').exists():
        exited, _ = os.waitpid(pid, os.WNOHANG)
        if exited or time.monotonic() > deadline:
            if not exited:
                os.kill(pid, signal.SIGTERM)
                os.waitpid(pid, 0)
            log_path = root / 'log'
            message = log_path.read_text() if log_path.exists() else ''
            shutil.rmtree(root, ignore_errors=True)
            raise RuntimeError(message or 'Picker did not start')
        time.sleep(0.005)
    commands = [f'edit -scratch {quote(name)}', 'set-option buffer filetype native-picker',
                'set-option buffer readonly true', 'set-option window autocomplete %{}',
                f'set-option buffer native_picker_socket {quote(root / "socket")}',
                f'set-option buffer native_picker_owner {quote(client)}',
                'set-option buffer native_picker_query %{#}',
                'set-option buffer native_picker_results',
                f"set-option buffer native_picker_preview_command {quote(PREVIEW_COMMAND if preview else 'nop')}",
                f'set-option buffer native_picker_title {quote(kind.title() + "> ")}',
                'set-option buffer native_picker_status Loading…',
                "set-option window modelinefmt '%opt{native_picker_title} %opt{native_picker_status}'",
                'add-highlighter buffer/picker-matches ranges native_picker_matches',
                'add-highlighter buffer/picker-active-row ranges native_picker_active_row',
                'add-highlighter buffer/picker-wrap wrap',
                'add-highlighter buffer/picker-preview flag-lines Default native_picker_preview',
                'add-highlighter buffer/picker-preview-right replace-ranges native_picker_preview_right',
                "map buffer normal i ':native-picker-filter<ret>'",
                "map buffer normal <ret> ':native-picker-accept<ret>'",
                "map buffer normal <esc> ':native-picker-cancel<ret>'",
                "map buffer normal p ':native-picker-toggle-preview<ret>'",
                "hook -group native-picker buffer NormalIdle .* %{ native-picker-refresh-preview }",
                "hook -group native-picker buffer WinResize .* %{ set-option buffer native_picker_preview_right %val{timestamp}; evaluate-commands -client %opt{native_picker_owner} %{ native-picker-refresh-preview } }",
                "hook -once -group native-picker buffer BufClose .* %{ native-picker-event abandon }",
                'native-picker-filter']
    print('\n'.join(commands))


class Picker:
    def __init__(self, root):
        self.root = root
        self.state = json.loads((root / 'state').read_text())
        self.incoming = queue.Queue()
        self.epoch = 0
        self.query = '#'
        self.query_ready = False
        self.filtering = False
        self.alive = True
        self.loaded = False
        self.load_started = False
        self.failure = None
        self.error_title = ("Buffer" if self.state["kind"] == "buffers" else "File") + " picker failed"
        self.dataset_revision = 0
        self.entries = {}
        self.snapshots = {}
        self.revision = 0
        self.preview_target = None
        self.preview_enabled = self.state['preview']
        self.preview_side = 'right'
        self.preview_contents = None
        self.helper = None

    def start_matcher(self):
        self.helper = subprocess.Popen([NUCLEO], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       text=True, encoding='utf-8', bufsize=1)
        threading.Thread(target=self.read_matches, daemon=True).start()

    def rpc(self, commands):
        with tempfile.TemporaryDirectory(dir=self.root) as directory:
            call(self.state, commands, Path(directory))

    def guarded(self, commands, *, epoch=None, revision=None, line=None):
        checks = [f'[ "$kak_bufname" = {shlex.quote(self.state["name"])} ]']
        if epoch is not None:
            checks += ['[ "$kak_opt_native_picker_filtering" = true ]',
                       f'[ "$kak_opt_native_picker_epoch" = {epoch} ]']
        if revision is not None:
            checks += [f'[ "$kak_opt_native_picker_revision" = {shlex.quote(str(revision))} ]']
        if line is not None:
            checks += [f'[ "$kak_cursor_line" = {line} ]']
        with tempfile.TemporaryDirectory(dir=self.root) as directory:
            path = Path(directory) / 'commands'
            path.write_text(commands)
            shell = 'if ' + ' && '.join(checks) + '; then cat ' + shlex.quote(str(path)) + '; fi'
            self.rpc('evaluate-commands %sh{' + shell + '}')

    def write(self, message):
        try:
            self.helper.stdin.write(json.dumps(message) + '\n')
            self.helper.stdin.flush()
        except BrokenPipeError:
            self.incoming.put(('error', 'Matcher closed its input'))

    def read_matches(self):
        try:
            for line in self.helper.stdout:
                self.incoming.put(('matches', json.loads(line)))
        except ValueError as error:
            self.incoming.put(('error', f'Invalid matcher response: {error}'))
        finally:
            self.incoming.put(('error', 'Matcher exited'))

    def load(self):
        try:
            entries = providers.collect(self.state, self.root)
            self.incoming.put(('loaded', entries))
        except (OSError, RuntimeError) as error:
            item = 'Buffer' if self.state['kind'] == 'buffers' else 'File'
            self.incoming.put(('error', item + ' listing failed: ' + str(error)))

    def request_query(self):
        self.write(dict(op='query', id=self.epoch, query=self.query,
                        paths=self.state['kind'] == 'files', limit=self.state['limit']))

    def render(self, response):
        rows = [self.entries[row['id']] for row in response['items']]
        self.revision += 1
        revision = str(self.revision)
        text = '\n'.join(row['text'] for row in rows) + '\n'
        contents = self.root / 'contents'
        contents.write_text(text)
        highlights = []
        targets = ' '.join(quote(row["target"]) for row in rows)
        for number, (row, match) in enumerate(zip(rows, response['items']), 1):
            encoded = row['text'].encode()
            for start, end in match['ranges']:
                last = len(encoded[:end].decode()[:-1].encode()) + 1
                highlights.append(f'{number}.{start + 1},{number}.{last}|NativePickerMatch')
        status = response.get('message') or (
            f'{len(rows)} / {response["total"]} matches · Ctrl+n/p: move · Enter: open · Esc: select'
        )
        self.snapshots[revision] = dict(rows=rows, query=self.query, status=status,
                                        valid=response['type'] == 'matches',
                                        dataset_revision=self.dataset_revision)
        commands = f'''evaluate-commands -draft -no-hooks -save-regs '"' %{{
set-option buffer readonly false
set-register '"' %file{{{contents}}}
execute-keys '%R'
set-option buffer readonly true
}}
select 1.1,1.1
set-option buffer native_picker_rows {len(rows)}
set-option buffer native_picker_preview %val{{timestamp}}
set-option buffer native_picker_preview_right %val{{timestamp}}
set-option buffer native_picker_revision {quote(revision)}
set-option buffer native_picker_status {quote(status)}
set-option buffer native_picker_matches %val{{timestamp}} {' '.join(quote(h) for h in highlights)}
native-picker-mark-active
set-option buffer native_picker_results {targets}
'''
        if self.preview_enabled:
            commands += 'native-picker-refresh-preview\n'
        self.guarded(commands, epoch=self.epoch)

    def show_preview(self, event):
        revision, line = event['revision'], event['line']
        top = max(1, event['top'] + 1)
        side = 'left' if event['preview_side'] == 'left' else 'right'
        if side != self.preview_side:
            self.preview_side = side
            self.preview_target = None
            self.guarded('native-picker-clear-preview')
            self.guarded('native-picker-refresh-preview')
            return
        height = event['height']
        width = event['width'] if side == 'left' else min(event['width'], event['text_width'])
        count = len(self.selected(event))
        key = (revision, line, top, height, width, event['preview_width'], count, side)
        if self.preview_target == key:
            return
        self.preview_target = key
        rows = self.snapshots.get(revision, {}).get('rows', [])
        if width < 24 or height < 3:
            self.guarded('native-picker-clear-preview', revision=revision)
            return
        column = min(width - 16, max(8, width * max(10, min(70, event['preview_width'])) // 100))
        if 1 <= line <= len(rows):
            target = (revision, line, height)
            if self.preview_contents is None or self.preview_contents[0] != target:
                try:
                    title, text = providers.preview(self.state, self.root, rows[line - 1], max_lines=max(1, height - 3))
                except (OSError, RuntimeError) as error:
                    title, text = 'Preview', str(error)
                self.preview_contents = (target, title, text)
            _, title, text = self.preview_contents
            heading = f'Preview · main of {count}' if count > 1 else 'Preview'
            content = [heading, title, '', *text.splitlines()]
        else:
            content = ['Preview', 'No candidate on this row']
        flags = []
        for offset in range(height):
            value = content[offset] if offset < len(content) else ''
            text = fit_column(value, column - 3)
            markup = literal_markup(text)
            face = 'Information' if offset < 2 else 'Default'
            row = top + offset
            if side == 'left':
                flags.append(display_spec(str(row), f'{{{face}}}{markup} {{Default}}│ '))
            else:
                candidate = rows[row - 1]['text'] if row <= len(rows) else ''
                flags.extend(right_preview(row, candidate, width - column, f'{{+F@{face}}}{markup}'))
        option = 'native_picker_preview' if side == 'left' else 'native_picker_preview_right'
        commands = (f'native-picker-pad-preview {top + height - 1}\n'
                    'set-option buffer native_picker_preview %val{timestamp}\n'
                    'set-option buffer native_picker_preview_right %val{timestamp}\n'
                    f'set-option buffer {option} %val{{timestamp}} '
                    + ' '.join(quote(flag) for flag in flags))
        self.guarded(commands, revision=revision, line=line)

    def selected(self, event):
        rows = self.snapshots.get(event['revision'], {}).get('rows', [])
        indices = set()
        for first, last in re.findall(r'(\d+)\.\d+,(\d+)\.\d+', event['selections']):
            indices.update(range(min(int(first), int(last)), max(int(first), int(last)) + 1))
        indices = sorted(i for i in indices if 1 <= i <= len(rows))
        # Open the main selection last so it becomes the visible target.
        if event['line'] in indices:
            indices.remove(event['line'])
            indices.append(event['line'])
        return [rows[i - 1] for i in indices]

    def finish(self, entries=None, restore=True):
        kind = self.state['kind']
        # Resolve all buffer names before switching away from the picker. If a
        # listed buffer has gone away, keep the picker open and report the error.
        commands = [f'evaluate-commands -no-hooks -draft -buffer {quote(entry["target"])} nop'
                    for entry in entries or [] if kind == 'buffers']
        commands.append('remove-hooks buffer native-picker')
        if restore:
            selections = self.state['selections'].split()
            if self.state['main'] in selections:
                selections.remove(self.state['main'])
                selections.insert(0, self.state['main'])
            restore_commands = f'buffer -- {quote(self.state["origin"])}; select ' + ' '.join(selections)
            commands += [f'try {quote(restore_commands)} catch %{{ edit -scratch *scratch* }}']
        for entry in entries or []:
            commands.append(providers.open_command(kind, entry))
        commands.append(f'delete-buffer! -- {quote(self.state["name"])}')
        self.rpc('\n'.join(commands))
        self.alive = False

    def has_unready_filter(self):
        return (not self.query_ready and not self.query.startswith('#')
                and re.search(r'(?<!\\)(?:\\\\)*#', self.query) is not None)

    def handle(self, event):
        if event['client'] != self.state['client']:
            return
        action = event['action']
        if action == 'query':
            self.filtering = True
            self.epoch, self.query = event['epoch'], event['query']
            shown = self.snapshots.get(event['revision'])
            self.snapshots = {event['revision']: shown} if shown else {}
            if (shown and shown['query'] == self.query
                    and shown['dataset_revision'] == self.dataset_revision):
                # The editor already has these results. Repainting would reset its selection.
                self.query_ready = shown['valid']
                self.guarded(f"set-option buffer native_picker_status {quote(shown['status'])}",
                             epoch=self.epoch)
                return
            if self.preview_target is not None:
                self.guarded('native-picker-clear-preview')
            self.preview_target = None
            self.query_ready = False
            if not self.load_started:
                self.load_started = True
                threading.Thread(target=self.load, daemon=True).start()
            elif self.loaded:
                self.request_query()
        elif action == 'freeze':
            self.filtering = False
            self.epoch = event['epoch']
            status = 'Selection mode · i: filter · Enter: open · p: preview · Esc: cancel'
            self.guarded(f'set-option buffer native_picker_status {quote(self.failure or status)}')
        elif action == 'accept':
            entries = self.selected(event)
            if self.failure:
                self.guarded(f'info -title {quote(self.error_title)} -- {quote(self.failure)}')
            elif entries and not self.has_unready_filter():
                self.finish(entries, restore=False)
            else:
                self.guarded("echo -markup '{Information}No result selected; press i to filter'")
        elif action == 'cancel':
            self.finish()
        elif action == 'abandon':
            self.alive = False
        elif action == 'toggle-preview':
            self.preview_enabled = not self.preview_enabled
            self.preview_target = None
            self.preview_contents = None
            command = PREVIEW_COMMAND if self.preview_enabled else 'nop'
            self.guarded(f'set-option buffer native_picker_preview_command {quote(command)}')
            if self.preview_enabled:
                self.show_preview(event)
            else:
                self.guarded('native-picker-clear-preview')
        elif action == 'preview' and self.preview_enabled:
            self.show_preview(event)

    def serve(self, listener):
        last_check = time.monotonic()
        while self.alive:
            try:
                connection, _ = listener.accept()
            except socket.timeout:
                connection = None
            if connection:
                with connection:
                    connection.settimeout(1)
                    data = bytearray()
                    while not data.endswith(b'\n') and len(data) < 1048576:
                        chunk = connection.recv(65536)
                        if not chunk:
                            break
                        data.extend(chunk)
                    if data:
                        try:
                            self.handle(json.loads(data))
                        except (RuntimeError, OSError) as error:
                            self.guarded(f'info -- {quote(str(error))}')
            while self.alive and not self.incoming.empty():
                kind, value = self.incoming.get()
                if self.failure:
                    continue
                if kind == 'loaded':
                    try:
                        self.start_matcher()
                    except OSError as error:
                        self.incoming.put(('error', f'Cannot start matcher: {error}'))
                        continue
                    entries = value
                    self.loaded = True
                    self.dataset_revision += 1
                    self.entries = {entry['id']: entry for entry in entries}
                    self.write(dict(op='replace', items=[dict(id=e['id'], text=e['text']) for e in entries]))
                    if self.filtering:
                        self.request_query()
                elif kind == 'matches':
                    if (value['type'] in ('matches', 'query-error') and value['id'] == self.epoch
                            and value['revision'] == self.dataset_revision and self.filtering):
                        self.query_ready = value['type'] == 'matches'
                        self.render(value)
                    elif value['type'] == 'error':
                        self.incoming.put(('error', value['message']))
                elif kind == 'error':
                    self.failure = value
                    self.loaded = False
                    self.snapshots.clear()
                    message = quote(value)
                    self.guarded(f'set-option buffer native_picker_status {message}\n'
                                 'set-option buffer native_picker_rows 0\n'
                                 'set-option buffer native_picker_results\n'
                                 'set-option buffer native_picker_preview_command nop\n'
                                 "evaluate-commands -draft -no-hooks -save-regs '\"' "
                                 "%{ set-option buffer readonly false; execute-keys '%d'; set-option buffer readonly true }\n"
                                 f'echo -debug -- {message}\ninfo -title {quote(self.error_title)} -- {message}')
            if time.monotonic() - last_check > 2:
                # Disconnects and manually switching away must not leak workers.
                with tempfile.TemporaryDirectory(dir=self.root) as directory:
                    path = Path(directory) / 'buffer'
                    self.rpc(f'echo -to-file {quote(path)} %val{{bufname}}')
                    if path.read_text().strip() != self.state['name']:
                        self.alive = False
                last_check = time.monotonic()


def serve(root):
    picker = None
    try:
        with socket.socket(socket.AF_UNIX) as listener:
            picker = Picker(root)
            listener.bind(str(root / 'socket'))
            listener.listen(16)
            listener.settimeout(0.01)
            picker.serve(listener)
    except Exception as error:
        if picker:
            try:
                picker.guarded(f'info -- {quote(str(error))}')
            except Exception:
                pass
        print(error, file=sys.stderr)
    finally:
        if picker:
            picker.alive = False
            # Scratch buffers belong to the controller, including after disconnects.
            cleanup = (f'evaluate-commands -draft -buffer {quote(picker.state["name"])} '
                       '%{ remove-hooks buffer native-picker }; '
                       f'delete-buffer! -- {quote(picker.state["name"])}')
            try:
                subprocess.run([KAK, '-p', picker.state['session']],
                               input='try ' + quote(cleanup) + '\n', text=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass
            if picker.helper:
                try:
                    picker.helper.stdin.close()
                except BrokenPipeError:
                    pass
                try:
                    picker.helper.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    picker.helper.kill()
                    picker.helper.wait()
            shutil.rmtree(root, ignore_errors=True)


if __name__ == '__main__':
    try:
        start(sys.argv[1:])
    except (OSError, ValueError, RuntimeError) as error:
        print('fail -- ' + quote(str(error)))
