"""Preview requests are generations, not row IDs or queued cursor stops."""

import queue
import sys
import threading
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'libexec'))
from definitions import parse_template
from jobs import LatestJob
from previews import PreviewContent, interpolate
from command_runner import CommandCancelled, read_output


def wait_job(jobs):
    jobs.running[1].join(timeout=2)
    assert not jobs.running[1].is_alive()


def run():
    result = queue.Queue()
    jobs = LatestJob(result.put)
    started, release = threading.Event(), threading.Event()

    def stubborn_a(cancel):
        started.set()
        assert release.wait(2)
        assert cancel.is_set()
        return {'diff': 'stale A'}

    jobs.reset()
    old_a = jobs.generation
    jobs.queue(0, stubborn_a)
    jobs.tick()
    assert started.wait(2)
    jobs.reset()
    jobs.queue(0, lambda _: {'diff': 'B must not run'})
    jobs.reset()
    new_a = jobs.generation
    jobs.queue(0, lambda _: {'diff': 'fresh A'})
    jobs.tick()
    assert result.empty()
    release.set()
    wait_job(jobs)
    assert result.get(timeout=2) == (old_a, {'diff': 'stale A'})
    assert old_a != jobs.generation
    jobs.tick()
    wait_job(jobs)
    assert result.get(timeout=2) == (new_a, {'diff': 'fresh A'})
    jobs.reset()
    jobs.queue(1, lambda _: {'diff': 'closed preview must not run'})
    jobs.close()
    jobs.tick()
    assert result.empty()
    parts = parse_template('Message: {message}\n{diff}', {'message', 'diff'})
    assert interpolate(parts, {'message': '{diff}', 'diff': '+ useful'}) == 'Message: {diff}\n+ useful'
    cancel = threading.Event()
    cancel.set()
    try:
        read_output([sys.executable, '-c', 'raise AssertionError'], None, cancel=cancel, timeout=1, max_output=1024)
    except CommandCancelled:
        pass
    else:
        raise AssertionError('Cancelled preview started a subprocess')
    updates = queue.Queue()
    layout = dict(title=parse_template('{message}', {'message'}),
                  template=parse_template('{diff}', {'diff'}), debounce_ms=0)
    model = PreviewContent(layout, {'diff': {'argv': ['test']}}, {}, None, updates.put)
    key, fields = ('1', 'row'), {'message': 'subject'}
    with patch('previews.resolve_value', return_value='patch') as resolve:
        assert 'Loading diff…' in model.lines(key, fields, 8, 1)
        model.tick()
        result = updates.get(timeout=2)
        assert model.accept(result)
        assert 'patch' in model.lines(key, fields, 18, 2)
        model.tick()
        assert resolve.call_count == 1
        model.reset()
        assert not model.accept(result)
    model.close()
    print('PASS: preview collapse, superseded request generations, template fields, and cancellation')


if __name__ == '__main__':
    run()
