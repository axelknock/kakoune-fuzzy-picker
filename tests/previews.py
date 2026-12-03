"""Verify the reserved preview column, live updates, and native selections."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from support import quote, wait_for


def run(kak, kakrc):
    with tempfile.TemporaryDirectory(prefix='picker-preview-') as directory:
        root = Path(directory).resolve()
        (root / 'kak').mkdir()
        (root / 'kak/kakrc').symlink_to(kakrc)
        source = root / 'first.txt'
        source.write_text('FIRST_PREVIEW\n' + '界 {literal} | \\ text\n' * 20)
        (root / 'second.txt').write_text('SECOND_PREVIEW\n')
        session = 'preview-' + uuid.uuid4().hex[:10]
        env = dict(os.environ, XDG_CONFIG_HOME=str(root))
        events = []
        ready, result = root / 'ready', root / 'result'
        process = subprocess.Popen([kak, '-ui', 'json', '-s', session, '-e',
                                    f'rename-client picker; edit {quote(source)}; echo -to-file {quote(ready)} ready'],
                                   cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)

        def read():
            for line in process.stdout:
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    print('EDITOR:', line.rstrip())

        threading.Thread(target=read, daemon=True).start()

        def send(command):
            subprocess.run([kak, '-p', session], input=f'evaluate-commands -client picker {quote(command)}\n',
                           text=True, check=True, timeout=5)

        def get(value):
            result.unlink(missing_ok=True)
            send(f'echo -to-file {quote(result)} -- {value}')
            wait_for(result.exists)
            return result.read_text().strip()

        def visible():
            draws = [event for event in events if event['method'] == 'draw']
            return json.dumps(draws[-1], ensure_ascii=False) if draws else ''

        def resize(height, width):
            process.stdin.write(json.dumps(dict(jsonrpc='2.0', method='resize', params=[height, width])) + '\n')
            process.stdin.flush()

        def open_picker(query):
            send('fuzzy-picker-files')
            send('execute-keys ' + quote(query))

        def toggle():
            send('execute-keys -with-maps -with-hooks p')

        def move(keys):
            send('execute-keys -with-maps -with-hooks ' + quote(keys))

        try:
            wait_for(ready.exists)
            # Check the editor-side transfer, not just the final UI clipping.
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'libexec'))
            from providers import PREVIEW_ROW_BYTES, disk_preview_rows, live_preview_rows

            fixture = root / 'bounded.fixture'
            fixture.write_text('🌴' * 4096 + '\n\nthird\nfourth\n', encoding='utf-8')
            send(f'edit {quote(fixture)}; buffer {quote(source)}')
            bounded = root / 'bounded'
            bounded.mkdir()
            rows = live_preview_rows(dict(client='picker', session=session),
                                     bounded, str(fixture), 3)
            assert rows == ['🌴' * (PREVIEW_ROW_BYTES // 4), '', 'third'], rows
            assert len(list(bounded.glob('row-*'))) == 3
            assert (bounded / 'row-1').stat().st_size <= PREVIEW_ROW_BYTES + 1
            send(f'delete-buffer -- {quote(fixture)}')
            fixture.unlink()
            print('PASS: live preview transfers only the requested bounded rows')
            subdirectory = root / 'nested'
            subdirectory.mkdir()
            regular = subdirectory / 'preview.fixture'
            regular.write_text('first\n\nthird\n', encoding='utf-8')
            assert disk_preview_rows(root, regular, 2) == ['first', '']
            try:
                disk_preview_rows(root, subdirectory, 2)
            except RuntimeError as error:
                assert 'requires a regular file' in str(error)
            else:
                raise AssertionError('Expected a directory to be refused')
            regular.unlink()
            subdirectory.rmdir()
            print('PASS: disk preview reads regular files and rejects directories')
            resize(30, 120)
            wait_for(lambda: get('%val{window_width}') == '120')
            send('face global StatusLine rgb:123456,default')
            open_picker('.txt')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('2 / 2'))
            assert 'PREVIEW' not in visible()
            move('<esc>')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            toggle()
            wait_for(lambda: 'PREVIEW' in visible())
            draw = [event for event in events if event['method'] == 'draw'][-1]
            header = ''.join(atom['contents'] for atom in draw['params'][0][0])
            assert header.index('.txt') < header.index('┃') < header.index('Preview'), header

            def assert_divider(height):
                draw = [event for event in events if event['method'] == 'draw'][-1]
                for row in draw['params'][0][:height]:
                    divider = [atom for atom in row if '┃' in atom['contents']]
                    assert len(divider) == 1 and '123456' in json.dumps(divider[0]), row
                assert len(draw['params'][0]) >= height, draw

            assert_divider(30)

            def assert_plain_title():
                draw = [event for event in events if event['method'] == 'draw'][-1]
                title = [a for row in draw['params'][0] for a in row if 'Preview' in a['contents']]
                assert len(title) == 1 and title[0]['face']['fg'] == 'default', title

            assert_plain_title()

            def preview_position():
                draw = [event for event in events if event['method'] == 'draw'][-1]
                header = ''.join(atom['contents'] for atom in draw['params'][0][0])
                if 'Preview' not in header or '.txt' not in header:
                    return None
                return 'right' if header.index('Preview') > header.index('.txt') else 'left'
            send('set-option buffer fuzzy_picker_preview_side left')
            move('<c-l>')
            wait_for(lambda: preview_position() == 'left')
            assert_divider(30)
            assert_plain_title()
            send('set-option buffer fuzzy_picker_preview_side right')
            move('<c-l>')
            wait_for(lambda: preview_position() == 'right')
            first = 'FIRST_PREVIEW' if 'FIRST_PREVIEW' in visible() else 'SECOND_PREVIEW'
            second = 'SECOND_PREVIEW' if first == 'FIRST_PREVIEW' else 'FIRST_PREVIEW'
            move('j')
            wait_for(lambda: second in visible())
            send('select 1.1,1.1 2.1,2.1')
            move('<c-l>')
            wait_for(lambda: first in visible() and 'main of 2' in visible())
            assert get('%val{selection_count}') == '2'
            assert any('{literal} |' in json.dumps(event) for event in events)
            assert not any('too many elements' in json.dumps(event) for event in events)
            move(')')
            wait_for(lambda: second in visible() and 'main of 2' in visible())
            assert get('%val{selection_count}') == '2'
            # Preview content is a gutter, never part of selected buffer text.
            body = root / 'body'
            send(f'evaluate-commands -draft %{{ execute-keys %{{%}}; echo -to-file {quote(body)} %val{{selection}} }}')
            wait_for(body.exists)
            assert 'PREVIEW' not in body.read_text()
            assert 'first.txt' in body.read_text() and 'second.txt' in body.read_text()
            assert not any(event['method'] == 'info_show' and 'PREVIEW' in json.dumps(event) for event in events)
            resize(15, 20)
            wait_for(lambda: get('%val{window_width}') == '20')
            wait_for(lambda: 'PREVIEW' not in visible())
            selections = get('%val{selections_desc} %val{selection_desc}')
            resize(15, 60)
            wait_for(lambda: get('%val{window_width}') == '60')
            wait_for(lambda: second in visible())
            toggle()
            wait_for(lambda: 'PREVIEW' not in visible())
            assert get('%val{buf_line_count}') == '2'
            assert get('%val{selections_desc} %val{selection_desc}') == selections
            move(',k')
            time.sleep(0.2)
            assert 'PREVIEW' not in visible(), 'Disabled preview reopened'
            toggle()
            wait_for(lambda: 'PREVIEW' in visible())
            revision = get('%opt{fuzzy_picker_revision}')
            selections = get('%val{selections_desc} %val{selection_desc}')
            move('i')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'true')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('2 / 2'))
            assert get('%opt{fuzzy_picker_revision}') == revision
            assert get('%val{selections_desc} %val{selection_desc}') == selections
            assert 'PREVIEW' in visible()
            send('execute-keys -with-maps <c-n><c-n><c-n>')
            wait_for(lambda: get('%val{cursor_line}') == '2')
            assert get('%val{cursor_line}') == '2', 'Prompt navigation reached preview padding'
            send('execute-keys <c-u>first')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('1 / 1'))
            wait_for(lambda: 'FIRST_PREVIEW' in visible())
            move('<esc>')
            send(f'buffer {quote(source)}')
            wait_for(lambda: get('%val{buffile}') == str(source))
            assert 'Preview' not in visible()
            for action in ('accept', 'cancel'):
                open_picker('.txt')
                wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('2 / 2'))
                move('<esc>')
                wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
                toggle()
                wait_for(lambda: 'PREVIEW' in visible())
                send('fuzzy-picker-' + action)
                wait_for(lambda: not get('%val{bufname}').startswith('*fuzzy-picker-'))
                assert 'Preview' not in visible()
            long_file = root / ('long-' + '界' * 60 + '.txt')
            long_file.write_text('LONG_PREVIEW\n')
            resize(15, 100)
            wait_for(lambda: get('%val{window_width}') == '100')
            open_picker('long-')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('1 / 1'))
            move('<esc>')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            toggle()
            wait_for(lambda: 'LONG_PREVIEW' in visible())
            send(f'select 1.1,1.{len(long_file.name.encode())}')
            move('<c-l>')
            assert get('%val{selection}') == long_file.name
            draw = [event for event in events if event['method'] == 'draw'][-1]
            assert 40 <= draw['params'][1]['column'] < 60, draw
            assert '…' in visible()
            send(f'select 1.{len(long_file.name.encode()) + 1},1.{len(long_file.name.encode()) + 1}')
            move('<c-l>')
            get('%val{selection_desc}')
            draw = [event for event in events if event['method'] == 'draw'][-1]
            assert draw['params'][1]['column'] < 60, draw
            send('fuzzy-picker-accept')
            wait_for(lambda: get('%val{buffile}') == str(long_file))
            for number in range(40):
                (root / f'scroll-{number:02}.txt').write_text('SCROLL_PREVIEW\n')
            resize(15, 100)
            open_picker('scroll-')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('40 / 40'))
            move('<esc>')
            wait_for(lambda: get('%opt{fuzzy_picker_filtering}') == 'false')
            toggle()
            wait_for(lambda: 'SCROLL_PREVIEW' in visible())
            move('ge')
            wait_for(lambda: int(get('%val{window_range}').split()[0]) > 1)
            wait_for(lambda: 'SCROLL_PREVIEW' in visible())
            # Scrolling keeps the preview heading at the top of the reserved area.
            def heading():
                draw = [event for event in events if event['method'] == 'draw'][-1]
                return ''.join(atom['contents'] for atom in draw['params'][0][0])
            wait_for(lambda: 'Preview' in heading())
            send('fuzzy-picker-cancel')
            wait_for(lambda: not get('%val{bufname}').startswith('*fuzzy-picker-'))
            send(f'buffer {quote(source)}; execute-keys iUNSAVED_MARKER<esc>')
            open_picker('first.txt')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('1 / 1'))
            move('<esc>')
            toggle()
            wait_for(lambda: 'UNSAVED_MARKER' in visible())
            assert 'UNSAVED_MARKER' not in source.read_text()
            send('fuzzy-picker-cancel')
            wait_for(lambda: get('%val{buffile}') == str(source))
            send('set-option global fuzzy_picker_preview_on_start true')
            open_picker('first.txt')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('1 / 1'))
            wait_for(lambda: 'UNSAVED_MARKER' in visible())
            assert get('%opt{fuzzy_picker_filtering}') == 'true'
            move('<esc>')
            toggle()
            wait_for(lambda: get('%opt{fuzzy_picker_preview_command}') == 'nop')
            wait_for(lambda: 'UNSAVED_MARKER' not in visible())
            assert get('%opt{fuzzy_picker_preview_on_start}') == 'true'
            send('fuzzy-picker-cancel')
            wait_for(lambda: get('%val{buffile}') == str(source))
            open_picker('first.txt')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('1 / 1'))
            wait_for(lambda: 'UNSAVED_MARKER' in visible())
            send('fuzzy-picker-cancel')
            wait_for(lambda: get('%val{buffile}') == str(source))
            send('set-option buffer fuzzy_picker_preview_on_start false')
            open_picker('first.txt')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('1 / 1'))
            assert get('%opt{fuzzy_picker_preview_command}') == 'nop'
            assert 'UNSAVED_MARKER' not in visible()
            send('fuzzy-picker-cancel')
            wait_for(lambda: get('%val{buffile}') == str(source))
            print('PASS: file preview default, per-instance toggle, reopen, and origin-buffer override')
            send('unset-option buffer fuzzy_picker_preview_on_start')
            resize(14, 100)
            wait_for(lambda: get('%val{window_height}') == '14')
            open_picker('scroll-')
            wait_for(lambda: get('%opt{fuzzy_picker_status}').startswith('40 / 40'))
            move('<esc>')
            wait_for(lambda: 'SCROLL_PREVIEW' in visible())
            first_selection = get('%val{selections_desc} %val{selection_desc}')
            move('P')
            wait_for(lambda: int(get('%opt{fuzzy_picker_gap_size}')) >= 7)
            assert get('%val{selections_desc} %val{selection_desc}') == first_selection

            def bottom_row():
                draw = [event for event in events if event['method'] == 'draw'][-1]
                for index, row in enumerate(draw['params'][0]):
                    if 'Preview' in ''.join(atom['contents'] for atom in row):
                        return index
                return -1

            def assert_bottom_divider(index, width):
                draw = [event for event in events if event['method'] == 'draw'][-1]
                divider = [atom for atom in draw['params'][0][index] if '━' in atom['contents']]
                assert len(divider) == 1 and '123456' in json.dumps(divider[0]), divider
                assert divider[0]['contents'].count('━') == width - 1, divider
                assert '┃' not in visible()
                assert_plain_title()

            wait_for(lambda: bottom_row() == 8)
            assert_bottom_divider(7, 100)
            move('7j')
            wait_for(lambda: int(get('%val{window_range}').split()[0]) > 0)
            wait_for(lambda: bottom_row() == 8)
            resize(18, 110)
            wait_for(lambda: get('%val{window_height} %val{window_width}') == '18 110')
            wait_for(lambda: bottom_row() == 10)
            assert_bottom_divider(9, 110)

            def set_preview_height(percent):
                send(f'set-option buffer fuzzy_picker_preview_height {percent}; fuzzy-picker-refresh-preview')

            set_preview_height(25)
            wait_for(lambda: bottom_row() == 15)
            assert_bottom_divider(14, 110)
            set_preview_height(95)  # clamped to 70%, leaving six result rows
            wait_for(lambda: bottom_row() == 7)
            assert_bottom_divider(6, 110)
            set_preview_height(1)  # divider and preview heading still fit
            wait_for(lambda: bottom_row() == 17)
            assert_bottom_divider(16, 110)
            set_preview_height(50)
            wait_for(lambda: bottom_row() == 10)
            assert_bottom_divider(9, 110)
            after = int(get('%opt{fuzzy_picker_gap_after}'))
            size = int(get('%opt{fuzzy_picker_gap_size}'))
            cursor = int(get('%val{cursor_line}'))
            logical = cursor - size if cursor > after + size else cursor
            move('P')
            wait_for(lambda: get('%opt{fuzzy_picker_gap_size}') == '0')
            assert int(get('%val{cursor_line}')) == logical
            move('P')
            wait_for(lambda: bottom_row() == 10)
            assert_bottom_divider(9, 110)
            after = int(get('%opt{fuzzy_picker_gap_after}'))
            send(f'select {after + 1}.1,{after + 1}.1')
            picker = get('%val{bufname}')
            move('<ret>')
            time.sleep(0.15)
            assert get('%val{bufname}') == picker, 'Preview-only row must not open a candidate'
            move('p')
            wait_for(lambda: get('%opt{fuzzy_picker_gap_size}') == '0')
            wait_for(lambda: 'SCROLL_PREVIEW' not in visible())
            send('fuzzy-picker-cancel')
            wait_for(lambda: get('%val{buffile}') == str(source))
            print('PASS: bottom preview layout, scrolling, resizing, safe rows, and placement toggle')
            print('PASS: live main-selection preview, separate display column, multiple selections, resizing, filtering, and closing')
        except Exception:
            if process.poll() is not None:
                print('STDERR', process.stderr.read())
                raise
            print('CURRENT', get('%val{window_width} %val{window_range} %opt{fuzzy_picker_preview_command} %opt{fuzzy_picker_preview}'))
            print('DRAW', visible())
            raise
        finally:
            subprocess.run([kak, '-p', session], input='kill!\n', text=True, timeout=5)
            process.wait(timeout=5)


if __name__ == '__main__':
    run(sys.argv[1], Path(sys.argv[2]))
