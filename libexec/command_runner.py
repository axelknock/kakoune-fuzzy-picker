"""Capture bounded output from sources and computed fields."""

import os
import selectors
import signal
import subprocess
import time


class CommandCancelled(Exception):
    pass


def read_output(argv, cwd, *, cancel=None, timeout, max_output, stdin=subprocess.DEVNULL):
    def remaining():
        if cancel is not None and cancel.is_set():
            raise CommandCancelled()
        delay = deadline - time.monotonic()
        if delay <= 0:
            raise subprocess.TimeoutExpired(argv, timeout)
        return delay

    if cancel is not None and cancel.is_set():
        raise CommandCancelled()
    # Keep the worker responsive even if a producer never exits or floods a pipe.
    deadline = time.monotonic() + timeout
    with subprocess.Popen(argv, cwd=cwd, stdin=stdin,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          start_new_session=True) as child, selectors.DefaultSelector() as selector:
        output = [bytearray(), bytearray()]
        for index, pipe in enumerate((child.stdout, child.stderr)):
            selector.register(pipe, selectors.EVENT_READ, index)
        try:
            while selector.get_map():
                delay = remaining()
                for key, _ in selector.select(min(delay, .05) if cancel is not None else delay):
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        selector.unregister(key.fd)
                    else:
                        output[key.data].extend(chunk)
                        if sum(map(len, output)) > max_output:
                            raise RuntimeError('Command exceeded its output limit')
            while True:
                delay = remaining()
                try:
                    status = child.wait(timeout=min(delay, .05) if cancel is not None else delay)
                    break
                except subprocess.TimeoutExpired:
                    if cancel is None:
                        raise
        except BaseException as error:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            if isinstance(error, subprocess.TimeoutExpired):
                raise RuntimeError(f'Command timed out after {timeout} seconds') from error
            raise
    if status != 0:
        reason = output[1][:1024].decode('utf-8', errors='replace').strip()
        raise RuntimeError(f'Command source exited with status {status}' +
                           (f': {reason}' if reason else ''))
    return output[0].decode('utf-8')
