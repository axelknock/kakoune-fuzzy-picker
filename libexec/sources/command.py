"""Read structured records from an explicitly selected, trusted command."""

import json
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import time

FIELD = re.compile(r'[A-Za-z][A-Za-z0-9_-]*\Z')
MAX_OUTPUT = 16 * 1024 * 1024
TIMEOUT = 10


class CommandCancelled(Exception):
    pass


def read_output(argv, cwd, *, cancel=None, timeout=TIMEOUT, max_output=MAX_OUTPUT):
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
    with subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL,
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


class CommandSource:
    PREVIEW = 'none'
    SELECTION_INPUT = False

    def __init__(self, spec):
        required = {'command', 'fields', 'target'}
        if required - spec.keys() or spec.keys() - required - {'format'}:
            raise RuntimeError('Command source requires command, fields, and target')
        self.argv = spec['command']
        if (not isinstance(self.argv, list) or not self.argv
                or not all(isinstance(arg, str) and '\0' not in arg for arg in self.argv)
                or not self.argv[0]):
            raise RuntimeError('Command source command must be a nonempty argument array')
        fields = spec['fields']
        if (not isinstance(fields, list) or not fields
                or not all(isinstance(f, str) and FIELD.fullmatch(f) and f not in ('id', 'selection')
                           for f in fields)
                or len(fields) != len(set(fields))):
            raise RuntimeError('Command source fields must be distinct names (id and selection are reserved)')
        self.FIELDS = frozenset(fields)
        self.TARGET = spec['target']
        if not isinstance(self.TARGET, str) or self.TARGET not in self.FIELDS:
            raise RuntimeError('Command source target must name a declared field')
        self.DISPLAY = self.TARGET
        self.format = spec.get('format', 'jsonl')
        if self.format not in ('jsonl', 'json'):
            raise RuntimeError('Command source format must be jsonl or json')

    @staticmethod
    def RESOLVE(directory):
        cwd = Path(directory or '.').resolve()
        if not cwd.is_dir():
            raise RuntimeError(f'No such directory: {cwd}')
        return cwd

    def collect(self, state, root):
        try:
            output = read_output(self.argv, state['project'])
            if self.format == 'jsonl':
                return [json.loads(line) for line in output.split('\n') if line.strip()]
            rows = json.loads(output)
            if not isinstance(rows, list):
                raise RuntimeError('Command source JSON must be an array of records')
            return rows
        except (ValueError, RecursionError) as error:
            raise RuntimeError(f'Invalid command source output: {error}') from error
