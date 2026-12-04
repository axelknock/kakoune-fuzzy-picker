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
import actions
import previews
import definitions
import records
from sources import resolve
from jobs import LatestJob
from query import source_query

NUCLEO = Path(__file__).with_name('nucleo-helper-util')
PREVIEW_COMMAND = 'fuzzy-picker-event preview'
# A dedicated themed face and heavier glyph keep the boundary visible on blank rows.
PREVIEW_DIVIDER = '┃'
BOTTOM_DIVIDER = '━'
BOTTOM_NAV = 'hook -group fuzzy-picker-bottom buffer NormalKey [jk] %{ fuzzy-picker-skip-preview %val{hook_param} }'

SELECTION = re.compile(r'(\d+)\.(\d+),(\d+)\.(\d+)')


def result_line(line, after, size):
    if line <= after:
        return line
    if line <= after + size:
        return None
    return line - size


def physical_line(line, after, size):
    return line if line <= after else line + size



def filename_selections(paths):
    """Build disjoint selections over raw paths, with the main selection first."""
    ranges = []
    line = 1
    for path in paths:
        prefix = path[:-1]
        last = line + prefix.count('\n')
        column = len(prefix.rsplit('\n', 1)[-1].encode()) + 1
        ranges.append(f'{line}.1,{last}.{column}')
        line += path.count('\n') + 2
    return '\n\n'.join(paths), ' '.join(ranges[-1:] + ranges[:-1])


def selected_target_commands(action, entries):
    """Substitute only whole arguments; fields never become Kakoune code."""
    return [
        action['command'] + ' ' + ' '.join(map(quote, records.action_args(action['args'], entry['fields'])))
        for entry in entries
    ]


def displayed_ranges(row, ranges):
    """Translate matcher UTF-8 offsets into Kakoune's escaped display columns."""
    raw, text = row['match_text'], row['text']
    if not ranges or row.get('display_text', raw) != raw:
        return
    if raw != text:
        offsets = {0: 0}
        source = rendered = 0
        for character in raw:
            source += len(character.encode())
            rendered += len(records.display(character).encode())
            offsets[source] = rendered
        ranges = [(offsets[start], offsets[end]) for start, end in ranges]
    encoded = text.encode()
    for start, end in ranges:
        # Kakoune's inclusive end column points at the last character's start.
        yield start + 1, len(encoded[:end].decode()[:-1].encode()) + 1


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
    byte = len(candidate.encode()) + 1
    for character in candidate:
        if wcswidth(visible + character) > left_width - 2:
            first = len(visible.encode()) + 1
            last = byte - len(candidate[-1].encode())
            # Replace the hidden suffix as one range. The buffer still holds
            # the original text and native selections still use its coordinates.
            specs.append(display_spec(f'{row}.{first},{row}.{last}', '…'))
            visible += '…'
            break
        visible += character
    padding = ' ' * max(0, left_width - wcswidth(visible) - 1)
    # Insert after the newline so the native cursor stays in the candidate area.
    specs.append(display_spec(f'{row}.{byte + 1}+0', padding + f'{{StatusLine}}{PREVIEW_DIVIDER} ' + markup))
    return specs


def start(args):
    reference, directory, session, client, origin, selections, main, limit, preview, *handoff = args
    definition = definitions.load(reference)
    scope, ancestors = None, []
    if handoff and handoff[0]:
        payload = json.loads(Path(handoff[0]).read_text())
        kind = payload['type']
        if definition.get('accepts') != kind:
            raise RuntimeError(f'Picker {reference!r} does not accept {kind!r}')
        scope, ancestors = payload['values'], payload['ancestors']
    resolver = resolve(definition['source']).RESOLVE
    if directory and resolver is None:
        raise RuntimeError('This picker source does not use a directory')
    project = str(resolver(directory)) if resolver else None
    start_policy = definition['preview_on_start']
    preview = definition['preview'] is not None and (preview == 'true' if start_policy == 'inherit' else start_policy)
    if not os.access(NUCLEO, os.X_OK):
        raise RuntimeError('Picker matcher is missing. Reinstall the plugin.')
    try:
        import wcwidth
    except ImportError as error:
        raise RuntimeError('Picker requires the Python wcwidth package.') from error
    limit = max(1, int(limit))
    root = Path(tempfile.mkdtemp(prefix='kak-pick-', dir='/tmp'))
    name = '*fuzzy-picker-' + root.name + '*'
    state = dict(session=session, client=client, origin=origin, selections=selections,
                 main=main, definition=definition, project=project, limit=limit, name=name,
                 preview=preview, scope=scope, ancestors=ancestors)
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
    commands = [f'edit -scratch {quote(name)}', 'set-option buffer filetype fuzzy-picker',
                'set-option buffer readonly true', 'set-option window autocomplete %{}',
                f'set-option buffer fuzzy_picker_socket {quote(root / "socket")}',
                f'set-option buffer fuzzy_picker_owner {quote(client)}',
                'set-option buffer fuzzy_picker_ancestors ' + ' '.join(map(quote, ancestors)),
                'set-option buffer fuzzy_picker_query %{#}',
                'set-option buffer fuzzy_picker_results',
                f"set-option buffer fuzzy_picker_preview_command {quote(PREVIEW_COMMAND if preview else 'nop')}",
                f'set-option buffer fuzzy_picker_title {quote(definition["label"] + "> ")}',
                'set-option buffer fuzzy_picker_status Loading…',
                "set-option window modelinefmt '%opt{fuzzy_picker_title} %opt{fuzzy_picker_status}'",
                'add-highlighter buffer/picker-matches ranges fuzzy_picker_matches',
                'add-highlighter buffer/picker-active-row ranges fuzzy_picker_active_row',
                'add-highlighter buffer/picker-wrap wrap',
                'add-highlighter buffer/picker-preview flag-lines Default fuzzy_picker_preview',
                'add-highlighter buffer/picker-preview-right replace-ranges fuzzy_picker_preview_right',
                "map buffer normal i ':fuzzy-picker-filter<ret>'",
                "map buffer normal <ret> ':fuzzy-picker-accept<ret>'",
                "map buffer normal <esc> ':fuzzy-picker-cancel<ret>'",
                "map buffer normal p ':fuzzy-picker-toggle-preview<ret>'",
                "map buffer normal P ':fuzzy-picker-event cycle-preview-placement<ret>'",
                "hook -group fuzzy-picker buffer NormalIdle .* %{ fuzzy-picker-refresh-preview }",
                "hook -group fuzzy-picker buffer WinResize .* %{ set-option buffer fuzzy_picker_preview_right %val{timestamp}; evaluate-commands -client %opt{fuzzy_picker_owner} %{ fuzzy-picker-refresh-preview } }",
                "hook -once -group fuzzy-picker buffer BufClose .* %{ fuzzy-picker-event abandon }",
                'fuzzy-picker-filter']
    print('\n'.join(commands))


class Picker:
    def __init__(self, root):
        self.root = root
        self.state = json.loads((root / 'state').read_text())
        self.incoming = queue.Queue()
        self.epoch = 0
        self.query = '#'
        self.filtering = False
        self.alive = True
        self.loaded = False
        self.load_started = False
        self.failure = None
        self.definition = self.state["definition"]
        self.source = resolve(self.definition["source"])
        self.error_title = self.definition["item"] + " picker failed"
        self.query_driven = getattr(self.source, 'query_driven', False)
        self.source_key = object()
        self.source_fuzzy = ''
        self.source_pending = False
        self.source_error = None
        self.source_jobs = LatestJob(lambda result: self.incoming.put(('source-result', result)))
        self.dataset_revision = 0
        self.entries = {}
        self.snapshots = {}
        self.revision = 0
        self.preview_target = None
        self.preview_enabled = self.state['preview']
        self.preview_side = 'right'
        self.preview_bottom = False
        self.preview = previews.PreviewContent(
            self.definition['preview'], self.definition['computed'], self.state, self.root,
            lambda result: self.incoming.put(('preview-result', result)))
        self.helper = None
        self.action_pending = None
        self.action_thread = None

    def start_matcher(self):
        self.helper = subprocess.Popen([NUCLEO], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       text=True, encoding='utf-8', bufsize=1)
        threading.Thread(target=self.read_matches, daemon=True).start()

    def rpc(self, commands):
        with tempfile.TemporaryDirectory(dir=self.root) as directory:
            call(self.state, commands, Path(directory))

    def guarded(self, commands, *, epoch=None, revision=None, line=None, selection_state=None,
                action_event=None):
        checks = [f'[ "$kak_bufname" = {shlex.quote(self.state["name"])} ]']
        if epoch is not None:
            checks += ['[ "$kak_opt_fuzzy_picker_filtering" = true ]',
                       f'[ "$kak_opt_fuzzy_picker_epoch" = {epoch} ]']
        if revision is not None:
            checks += [f'[ "$kak_opt_fuzzy_picker_revision" = {shlex.quote(str(revision))} ]']
        if line is not None:
            checks += [f'[ "$kak_cursor_line" = {line} ]']
        if selection_state is not None:
            checks += [f'[ "$kak_selections_desc" = {shlex.quote(selection_state["selections"])} ]',
                       f'[ "$kak_opt_fuzzy_picker_gap_after" = {selection_state["gap_after"]} ]',
                       f'[ "$kak_opt_fuzzy_picker_gap_size" = {selection_state["gap_size"]} ]']
        if action_event is not None:
            checks += ['[ "$kak_opt_fuzzy_picker_filtering" = false ]',
                       f'[ "$kak_opt_fuzzy_picker_epoch" = {action_event["epoch"]} ]']
        with tempfile.TemporaryDirectory(dir=self.root) as directory:
            path = Path(directory) / 'commands'
            path.write_text(commands)
            shell = 'if ' + ' && '.join(checks) + '; then cat ' + shlex.quote(str(path))
            if action_event is not None:
                stale = "fail 'Picker selection changed; run the action again'"
                shell += "; else printf '%s\\n' " + shlex.quote(stale)
            shell += '; fi'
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
            collected = self.source.collect(self.state, self.root)
            entries = records.rows(collected, self.source, self.definition)
            self.incoming.put(('loaded', entries))
        except (OSError, RuntimeError) as error:
            item = self.definition['item']
            self.incoming.put(('error', item + ' listing failed: ' + str(error)))

    def request_query(self):
        query = '#' + self.source_fuzzy if self.query_driven else self.query
        self.write(dict(op='query', id=self.epoch, query=query,
                        paths=self.definition['matching'] == 'path', limit=self.state['limit']))

    def replace_dataset(self, entries):
        if self.helper is None:
            try:
                self.start_matcher()
            except OSError as error:
                self.incoming.put(('error', f'Cannot start matcher: {error}'))
                return
        self.loaded = True
        self.dataset_revision += 1
        self.entries = {entry['id']: entry for entry in entries}
        self.write(dict(op='replace', items=[dict(id=e['id'], text=e['match_text']) for e in entries]))
        if self.filtering:
            self.request_query()

    def refresh_source(self):
        key, self.source_fuzzy = source_query(self.query, fuzzy_prefilter=self.source.fuzzy_prefilter)
        if key == self.source_key:
            if self.source_pending:
                self.guarded('set-option buffer fuzzy_picker_status Searching…', epoch=self.epoch)
            elif self.source_error:
                self.show_source_error()
            elif self.loaded:
                self.request_query()
            return
        self.source_jobs.reset()
        self.source_key = key
        self.source_error = None
        self.source_pending = key is not None
        if key is None:
            self.replace_dataset([])
            return
        self.guarded('set-option buffer fuzzy_picker_status Searching…', epoch=self.epoch)

        def collect(cancel):
            try:
                collected = self.source.collect(self.state, self.root, query=key, cancel=cancel)
                return records.rows(collected, self.source, self.definition), None
            except (OSError, RuntimeError, UnicodeError) as error:
                return [], str(error)

        self.source_jobs.queue(self.source.debounce_ms / 1000, collect)

    def source_ready(self, result):
        generation, (entries, error) = result
        if generation != self.source_jobs.generation:
            return
        self.source_pending = False
        self.source_error = error
        if error is not None:
            if self.filtering:
                self.show_source_error()
        else:
            self.replace_dataset(entries)

    def show_source_error(self):
        message = 'Source error: ' + previews.text_line(self.source_error)[:350]
        self.render(dict(type='query-error', total=0, items=[], message=message))

    def preserve_highlight(self, rows):
        positions = {row['id']: index for index, row in enumerate(rows, 1)}
        cases = []
        for revision, snapshot in self.snapshots.items():
            for before, row in enumerate(snapshot['rows'], 1):
                after = positions.get(row['id'])
                if after:
                    cases.append(f"'{revision}:{before}') line={after} ;;")
        # Read cursor and gap state before replacing the old buffer. The user
        # may have moved after submitting the query, even with preview off.
        return """evaluate-commands %sh{
            old=$kak_cursor_line
            after=$kak_opt_fuzzy_picker_gap_after
            gap=$kak_opt_fuzzy_picker_gap_size
            if [ "$old" -gt "$after" ]; then
                if [ "$old" -le "$((after + gap))" ]; then old=0
                else old=$((old - gap)); fi
            fi
            line=1
            case "$kak_opt_fuzzy_picker_revision:$old" in
""" + '\n'.join(cases) + """
            esac
            printf 'set-option buffer fuzzy_picker_target %s.1,%s.1\n' "$line" "$line"
        }
"""

    def render(self, response):
        rows = [self.entries[row['id']] for row in response['items']]
        self.revision += 1
        revision = str(self.revision)
        matches = []
        targets = ' '.join(quote(row["target"]) for row in rows)
        for number, (row, match) in enumerate(zip(rows, response['items']), 1):
            for start, end in displayed_ranges(row, match['ranges']):
                matches.append((number, start, end))
        total = response['total']
        limit_notice = (f'Showing {len(rows)}/{total} results (use prefix# to refine)'
                        if len(rows) < total else '')
        status = response.get('message') or (
            (limit_notice or f'{len(rows)} / {total} matches')
            + f' · Ctrl+n/p: move · Enter: {self.definition["default"]} · Esc: select'
        )
        preserve = self.preserve_highlight(rows) if self.query_driven else ''
        self.snapshots[revision] = dict(rows=rows, query=self.query, status=status, limit_notice=limit_notice,
                                        valid=response['type'] == 'matches',
                                        dataset_revision=self.dataset_revision, matches=matches)
        commands = preserve + self.replace_rows(rows, matches)
        commands += ('remove-hooks buffer fuzzy-picker-bottom\n'
                     'try %{ add-highlighter buffer/picker-wrap wrap }\n')
        commands += f'''
select {"%opt{fuzzy_picker_target}" if self.query_driven else "1.1,1.1"}
set-option buffer fuzzy_picker_rows {len(rows)}
set-option buffer fuzzy_picker_preview %val{{timestamp}}
set-option buffer fuzzy_picker_preview_right %val{{timestamp}}
set-option buffer fuzzy_picker_revision {quote(revision)}
set-option buffer fuzzy_picker_status {quote(status)}
fuzzy-picker-mark-active
set-option buffer fuzzy_picker_results {targets}
'''
        if self.preview_enabled:
            commands += 'fuzzy-picker-refresh-preview\n'
        self.guarded(commands, epoch=self.epoch)

    def replace_rows(self, rows, matches, after=0, size=0):
        lines = [row['text'] for row in rows]
        lines[after:after] = [''] * size
        contents = self.root / 'contents'
        contents.write_text('\n'.join(lines) + '\n')
        highlights = []
        for row, start, end in matches:
            line = physical_line(row, after, size)
            highlights.append(quote(f'{line}.{start},{line}.{end}|FuzzyPickerMatch'))
        return f'''evaluate-commands -draft -no-hooks -save-regs '"' %{{
set-option buffer readonly false
set-register '"' %file{{{contents}}}
execute-keys '%R'
set-option buffer readonly true
}}
set-option buffer fuzzy_picker_gap_after {after}
set-option buffer fuzzy_picker_gap_size {size}
set-option buffer fuzzy_picker_matches %val{{timestamp}} {' '.join(highlights)}
'''

    def resize_preview_region(self, snapshot, event, after, size, top):
        # Insert blank physical rows instead of overlaying real candidates. Keep
        # the result revision/list unchanged and remap native selection endpoints.
        old_after, old_size = event['gap_after'], event['gap_size']
        if (old_after, old_size) == (after, size):
            return ''
        rows = snapshot['rows']
        commands = self.replace_rows(rows, snapshot['matches'], after, size)

        def map_coord(line, column):
            line = int(line)
            logical = result_line(line, old_after, old_size)
            if logical is None and size:
                line = after + min(line - old_after, size)
            else:
                logical = min(max(1, logical or old_after), max(len(rows), 1))
                line = physical_line(logical, after, size)
            return f'{line}.{column}'

        selections = event['selections'].split()
        if event['main'] in selections:
            selections.remove(event['main'])
            selections.insert(0, event['main'])
        mapped = []
        for desc in selections:
            match = SELECTION.fullmatch(desc)
            if match:
                a, b, c, d = match.groups()
                mapped.append(map_coord(a, b) + ',' + map_coord(c, d))
        commands += 'select ' + ' '.join(mapped or ['1.1,1.1']) + '\n'
        if size:
            # With wrapping off each candidate takes one display row.
            if not old_size:
                commands += BOTTOM_NAV + '\n'
                commands += 'try %{ remove-highlighter buffer/picker-wrap }\n'
            commands += (f'evaluate-commands -draft -no-hooks %{{ select {top}.1,{top}.1; '
                         'execute-keys vt }\n')
        elif old_size:
            commands += ('remove-hooks buffer fuzzy-picker-bottom\n'
                         'try %{ add-highlighter buffer/picker-wrap wrap }\n')
        return commands + 'fuzzy-picker-mark-active\n'

    def invalidate_preview(self):
        self.preview.reset()
        self.preview_target = None

    def preview_lines(self, snapshot, event, line, height):
        revision, rows = event['revision'], snapshot.get('rows', [])
        if line is None or not 1 <= line <= len(rows):
            self.invalidate_preview()
            return ['Preview', 'No candidate on this row']
        row = rows[line - 1]
        return self.preview.lines((revision, row['id']), row['fields'], height,
                                  len(self.selected(event)))

    def show_bottom_preview(self, event):
        revision, line = event['revision'], event['line']
        snapshot = self.snapshots.get(revision)
        if not snapshot:
            return
        height, width = event['height'], min(event['width'], event['text_width'])
        if height < 6 or width < 24:
            self.invalidate_preview()
            self.clear_preview(event)
            return
        percent = max(10, min(70, event['preview_height']))
        lower = max(2, height * percent // 100)
        upper = height - lower
        rows = len(snapshot['rows'])
        old_after, old_size = event['gap_after'], event['gap_size']
        top = result_line(event['top'] + 1, old_after, old_size) or max(1, old_after - upper + 1)
        top = min(max(top, 1), max(1, rows))
        active = result_line(line, old_after, old_size)
        if active is not None and 1 <= active <= rows:
            # If native navigation jumped into the portion beyond the old gap,
            # scroll just far enough to keep the new candidate above the panel.
            top = min(top, active)
            top = max(top, active - upper + 1)
        after = min(rows, top + upper - 1)
        size = top + height - 1 - after
        key = ('bottom', revision, active, top, height, width, lower, old_after, old_size,
               event['selections'])
        if self.preview_target == key:
            return
        self.preview_target = key
        content = self.preview_lines(snapshot, event, active, lower - 1)
        panel_start = top + upper
        flags = [quote(display_spec(f'{panel_start}.1+0', '{StatusLine}' + BOTTOM_DIVIDER * (width - 1)))]
        for offset in range(lower - 1):
            value = content[offset] if offset < len(content) else ''
            markup = literal_markup(fit_column(value, width - 1))
            flags.append(quote(display_spec(f'{panel_start + offset + 1}.1+0', '{Default}' + markup)))
        commands = self.resize_preview_region(snapshot, event, after, size, top)
        commands += ('set-option buffer fuzzy_picker_preview %val{timestamp}\n'
                     'set-option buffer fuzzy_picker_preview_right %val{timestamp} '
                     + ' '.join(flags))
        self.guarded(commands, revision=revision, line=line, selection_state=event)

    def clear_preview(self, event, refresh=False):
        commands = ''
        snapshot = self.snapshots.get(event['revision'])
        if event['gap_size'] and snapshot:
            commands = self.resize_preview_region(snapshot, event, 0, 0, 1)
        commands += 'fuzzy-picker-clear-preview\n'
        if refresh:
            commands += 'fuzzy-picker-refresh-preview\n'
        self.guarded(commands, revision=event['revision'], selection_state=event)

    def show_preview(self, event):
        if self.query_driven and (self.source_pending or not self.current_results(event)):
            return
        if self.preview_bottom:
            self.show_bottom_preview(event)
            return
        if event['gap_size']:
            self.clear_preview(event, refresh=True)
            return
        revision, line = event['revision'], event['line']
        top = max(1, event['top'] + 1)
        side = 'left' if event['preview_side'] == 'left' else 'right'
        if side != self.preview_side:
            self.preview_side = side
            self.preview_target = None
            self.guarded('fuzzy-picker-clear-preview')
            self.guarded('fuzzy-picker-refresh-preview')
            return
        height = event['height']
        width = event['width'] if side == 'left' else min(event['width'], event['text_width'])
        key = (revision, line, top, height, width, event['preview_width'], len(self.selected(event)), side)
        if self.preview_target == key:
            return
        self.preview_target = key
        rows = self.snapshots.get(revision, {}).get('rows', [])
        if width < 24 or height < 3:
            self.invalidate_preview()
            self.guarded('fuzzy-picker-clear-preview', revision=revision)
            return
        column = min(width - 16, max(8, width * max(10, min(70, event['preview_width'])) // 100))
        content = self.preview_lines(self.snapshots.get(revision, {}), event, line, height)
        flags = []
        for offset in range(height):
            value = content[offset] if offset < len(content) else ''
            text = fit_column(value, column - 3)
            markup = literal_markup(text)
            row = top + offset
            if side == 'left':
                flags.append(display_spec(str(row), f'{{Default}}{markup} {{StatusLine}}{PREVIEW_DIVIDER}{{Default}} '))
            else:
                candidate = rows[row - 1]['text'] if row <= len(rows) else ''
                flags.extend(right_preview(row, candidate, width - column, '{Default}' + markup))
        option = 'fuzzy_picker_preview' if side == 'left' else 'fuzzy_picker_preview_right'
        commands = (f'fuzzy-picker-pad-preview {top + height - 1}\n'
                    'set-option buffer fuzzy_picker_preview %val{timestamp}\n'
                    'set-option buffer fuzzy_picker_preview_right %val{timestamp}\n'
                    f'set-option buffer {option} %val{{timestamp}} '
                    + ' '.join(quote(flag) for flag in flags))
        self.guarded(commands, revision=revision, line=line)

    def selected(self, event):
        rows = self.snapshots.get(event['revision'], {}).get('rows', [])
        indices = set()
        after, size = event['gap_after'], event['gap_size']
        for match in SELECTION.finditer(event['selections']):
            first, _, last, _ = map(int, match.groups())
            # Bound iteration to candidate rows plus the preview-only gap.
            for physical in range(max(1, min(first, last)), min(max(first, last), len(rows) + size) + 1):
                logical = result_line(physical, after, size)
                if logical is not None and 1 <= logical <= len(rows):
                    indices.add(logical)
        indices = sorted(indices)
        # Open the main selection last so it becomes the visible target.
        main = result_line(event['line'], after, size)
        if main in indices:
            indices.remove(main)
            indices.append(main)
        return [rows[i - 1] for i in indices]

    def run_on_filename_selections(self, paths, command):
        scratch_name = self.state['name'] + '-selections'
        scratch = quote(scratch_name)
        body, selections = filename_selections(paths)
        prepare = ('edit -scratch ' + scratch + '\n'
                   + 'set-register z ' + quote(body) + '\n'
                   + 'execute-keys ' + quote('"zP') + '\n'
                   + 'select ' + selections + '\n' + command)
        run = 'evaluate-commands -draft -no-hooks -save-regs z ' + quote(prepare)
        remove = f'delete-buffer! -- {scratch}'
        cleanup = 'try ' + quote(remove) + '; fail -- %val{error}'
        return ['try ' + quote(run) + ' catch ' + quote(cleanup), remove]

    def pick_selection(self, entries, provider, kind, field, event, directory=''):
        if kind == 'file-paths':
            kind = 'file-path'
        values = [entry['fields'][field] for entry in entries]
        project = self.state['project']
        if any(not value for value in values):
            raise RuntimeError(f'Cannot pass an empty {field!r} field to a picker')
        if kind == 'file-path':
            if not project and any(not os.path.isabs(value) for value in values):
                raise RuntimeError('Relative paths require a source directory')
            values = [os.path.join(project or '/', value) for value in values]
        payload = dict(type=kind, values=list(dict.fromkeys(values)),
                       ancestors=[*self.state['ancestors'], self.state['name']])
        with tempfile.TemporaryDirectory(dir=self.root) as staging:
            scope = Path(staging) / 'scope.json'
            scope.write_text(json.dumps(payload), encoding='utf-8')
            command = 'fuzzy-picker-start ' + ' '.join(map(quote, (provider, directory or project or '', scope)))
            self.guarded(command, revision=event['revision'], line=event['line'],
                         selection_state=event, action_event=event)
        self.invalidate_preview()

    def pick_destination(self, entries, event):
        provider = event['argument']
        try:
            definition = definitions.load(provider)
        except ValueError as error:
            raise RuntimeError(f'Invalid picker definition: {error}') from error
        kind = definition.get('accepts')
        if not kind:
            raise RuntimeError(f'Picker {provider!r} does not accept selected results')
        fields = [field for field, field_type in getattr(self.source, 'FIELD_TYPES', {}).items()
                  if field_type == kind]
        if not fields:
            raise RuntimeError(f'Current results do not provide {kind!r} values for {provider!r}')
        if len(fields) != 1:
            raise RuntimeError(f'Current results have multiple {kind!r} fields: {", ".join(fields)}')
        self.pick_selection(entries, provider, kind, fields[0], event, event.get('directory', ''))

    def start_action(self, entries, action, event):
        if self.action_pending is not None:
            return
        if 'pick' in action:
            self.pick_selection(entries, action['pick'], action['as'],
                                records.field_ref(action['from']), event)
            return
        needed = actions.computed_arguments(action, self.definition['computed'])
        if not needed:
            self.finish(entries, action)
            return

        cancel = threading.Event()
        self.action_pending = cancel
        self.invalidate_preview()

        def run():
            prepared = error = None
            try:
                prepared = actions.prepare_entries(entries, needed, self.state, self.root, cancel)
            except actions.CommandCancelled:
                pass
            except Exception as failure:
                error = str(failure)
            finally:
                self.incoming.put(('action-ready', (cancel, event, action, prepared, error)))

        self.action_thread = threading.Thread(target=run, daemon=True)
        self.action_thread.start()

    def cancel_action(self):
        if self.action_pending is not None:
            self.action_pending.set()

    def action_ready(self, result):
        cancel, event, action, entries, error = result
        if self.action_pending is not cancel:
            return
        self.action_pending = None
        if cancel.is_set() or self.filtering or not self.current_results(event):
            return
        try:
            if error is not None:
                raise RuntimeError(error)
            self.finish(entries, action, event=event)
        except (OSError, RuntimeError) as failure:
            self.guarded(f'info -- {quote(str(failure))}')
            if self.preview_enabled:
                self.guarded('fuzzy-picker-refresh-preview')

    def finish(self, entries=None, action=None, *, event=None):
        paths = [entry['target'] for entry in entries or []]
        picker = quote(self.state['name'])
        selections = self.state['selections'].split()
        if self.state['main'] in selections:
            selections.remove(self.state['main'])
            selections.insert(0, self.state['main'])
        origin = quote(self.state['origin'])
        restore = f'buffer -- {origin}; select ' + ' '.join(selections)
        if action is None:
            commands = ['remove-hooks buffer fuzzy-picker',
                        f'try {quote(restore)} catch %{{ edit -scratch *scratch* }}']
        else:
            if 'args' in action:
                validate_targets = getattr(self.source, 'validate_targets', None)
                steps = validate_targets(paths) if validate_targets else []
                steps.append('try ' + quote(restore))
                steps.extend(selected_target_commands(action, entries))
                invoke = '\n'.join(steps)
            elif action.get('input') == 'selections':
                check = f'evaluate-commands -no-hooks -draft -buffer {origin} nop'
                steps = self.run_on_filename_selections(paths, action['command'])
                invoke = '\n'.join([check, *steps, restore])
            else:
                invoke = restore + '\n' + action['command'] + ' ' + ' '.join(map(quote, paths))
            # A failing action returns to the same picker, ready for a retry.
            recover = f'try %{{ buffer -- {picker} }}; fail -- %val{{error}}'
            commands = ['try ' + quote(invoke) + ' catch ' + quote(recover),
                        f'evaluate-commands -draft -buffer {picker} %{{ remove-hooks buffer fuzzy-picker }}']
        commands.append(f'delete-buffer! -- {picker}')
        commands = '\n'.join(commands)
        if event is None:
            self.rpc(commands)
        else:
            self.guarded(commands, revision=event['revision'], line=event['line'],
                         selection_state=event, action_event=event)
        self.preview.close()
        self.preview_target = None
        self.alive = False

    def current_results(self, event):
        shown = self.snapshots.get(event['revision'])
        return (shown is not None and shown['valid']
                and shown['query'] == event['query'] == self.query
                and shown['dataset_revision'] == self.dataset_revision
                and not self.source_pending and not self.source_error)

    def handle(self, event):
        if event['client'] != self.state['client']:
            return
        action = event['action']
        if action == 'query':
            self.cancel_action()
            self.filtering = True
            self.epoch, self.query = event['epoch'], event['query']
            shown = self.snapshots.get(event['revision'])
            self.snapshots = {event['revision']: shown} if shown else {}
            if (shown and shown['query'] == self.query
                    and shown['dataset_revision'] == self.dataset_revision
                    and not self.source_pending and not self.source_error):
                # The editor already has these results. Repainting would reset its selection.
                self.guarded(f"set-option buffer fuzzy_picker_status {quote(shown['status'])}",
                             epoch=self.epoch)
                return
            if self.preview_target is not None and not event['gap_size']:
                self.guarded('fuzzy-picker-clear-preview')
            self.invalidate_preview()
            if self.query_driven:
                self.refresh_source()
            elif not self.load_started:
                self.load_started = True
                threading.Thread(target=self.load, daemon=True).start()
            elif self.loaded:
                self.request_query()
        elif action == 'freeze':
            self.filtering = False
            self.epoch = event['epoch']
            status = 'Selection mode · i: filter · Enter: ' + self.definition['default']
            if self.definition['preview'] is not None:
                status += ' · p: preview'
            status += ' · Esc: cancel'
            notice = self.snapshots.get(event['revision'], {}).get('limit_notice')
            if notice:
                status = notice + ' · ' + status
            error = 'Source error: ' + previews.text_line(self.source_error)[:350] if self.source_error else None
            self.guarded(f'set-option buffer fuzzy_picker_status {quote(self.failure or error or status)}')
        elif action in ('accept', 'named-action', 'pick'):
            name = self.definition['default'] if action == 'accept' else event['argument']
            if self.filtering:
                if action == 'pick':
                    raise RuntimeError('Press Escape once before handing off selected rows')
                return
            selected_action = self.definition['actions'].get(name)
            entries = self.selected(event)
            if self.failure:
                self.guarded(f'info -title {quote(self.error_title)} -- {quote(self.failure)}')
            elif action != 'pick' and selected_action is None:
                self.guarded("echo -- " + quote("Unknown picker action: " + repr(name)))
            elif not self.current_results(event):
                self.guarded("echo -markup '{Information}Results are not current; press i and wait for the filter'")
            elif entries:
                if action == 'pick':
                    if self.action_pending is None:
                        self.pick_destination(entries, event)
                else:
                    self.start_action(entries, selected_action, event)
            else:
                self.guarded("echo -markup '{Information}No result selected; press i to filter'")
        elif action == 'cancel':
            self.cancel_action()
            self.finish()
        elif action == 'abandon':
            self.cancel_action()
            self.alive = False
        elif action == 'toggle-preview' and self.definition['preview'] is not None:
            self.preview_enabled = not self.preview_enabled
            self.invalidate_preview()
            command = PREVIEW_COMMAND if self.preview_enabled else 'nop'
            self.guarded(f'set-option buffer fuzzy_picker_preview_command {quote(command)}')
            if self.preview_enabled:
                self.show_preview(event)
            else:
                self.clear_preview(event)
        elif action == 'cycle-preview-placement' and self.preview_enabled:
            self.preview_bottom = not self.preview_bottom
            self.preview_target = None
            self.clear_preview(event, refresh=True)
        elif action == 'preview' and self.preview_enabled and self.action_pending is None:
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
                if kind == 'action-ready':
                    self.action_ready(value)
                    continue
                if self.failure:
                    continue
                if kind == 'preview-result':
                    if self.preview_enabled and self.preview.accept(value):
                        self.preview_target = None
                        # The editor supplies fresh row, size and selection data.
                        self.guarded('fuzzy-picker-refresh-preview')
                elif kind == 'loaded':
                    self.replace_dataset(value)
                elif kind == 'source-result':
                    self.source_ready(value)
                elif kind == 'matches':
                    if (value['type'] in ('matches', 'query-error') and value['id'] == self.epoch
                            and value['revision'] == self.dataset_revision and self.filtering):
                        self.render(value)
                    elif value['type'] == 'error':
                        self.incoming.put(('error', value['message']))
                elif kind == 'error':
                    self.failure = value
                    self.cancel_action()
                    self.source_jobs.reset()
                    self.invalidate_preview()
                    self.loaded = False
                    self.snapshots.clear()
                    message = quote(value)
                    self.guarded(f'set-option buffer fuzzy_picker_status {message}\n'
                                 'set-option buffer fuzzy_picker_rows 0\n'
                                 'set-option buffer fuzzy_picker_results\n'
                                 'set-option buffer fuzzy_picker_preview_command nop\n'
                                 "evaluate-commands -draft -no-hooks -save-regs '\"' "
                                 "%{ set-option buffer readonly false; execute-keys '%d'; set-option buffer readonly true }\n"
                                 f'echo -debug -- {message}\ninfo -title {quote(self.error_title)} -- {message}')
            self.source_jobs.tick()
            self.preview.tick()
            if time.monotonic() - last_check > 2:
                # Disconnects and manually switching away must not leak workers.
                with tempfile.TemporaryDirectory(dir=self.root) as directory:
                    path = Path(directory) / 'buffer'
                    ancestry = Path(directory) / 'ancestors'
                    self.rpc(f'echo -to-file {quote(path)} -- %val{{bufname}}; '
                             f'echo -to-file {quote(ancestry)} -- %opt{{fuzzy_picker_ancestors}}')
                    if (path.read_text().strip() != self.state['name']
                            and self.state['name'] not in ancestry.read_text().split()):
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
            picker.cancel_action()
            if picker.action_thread is not None:
                picker.action_thread.join(timeout=1)
            picker.source_jobs.close()
            picker.preview.close()
            # Scratch buffers belong to the controller, including after disconnects.
            cleanup = (f'evaluate-commands -draft -buffer {quote(picker.state["name"])} '
                       '%{ remove-hooks buffer fuzzy-picker }; '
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
