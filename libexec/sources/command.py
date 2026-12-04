"""Read structured records from an explicitly selected, trusted command."""

import json
from pathlib import Path
import re
import tempfile

from command_runner import read_output


FIELD = re.compile(r'[A-Za-z][A-Za-z0-9_-]*\Z')
MAX_OUTPUT = 16 * 1024 * 1024
TIMEOUT = 10


class CommandSource:
    PREVIEW = 'none'
    SELECTION_INPUT = False

    def __init__(self, spec):
        required = {'command', 'fields', 'target'}
        if required - spec.keys() or spec.keys() - required - {'format', 'debounce_ms', 'fuzzy_prefilter'}:
            raise RuntimeError('Command source requires command, fields, and target')
        self.argv = spec['command']
        if (not isinstance(self.argv, list) or not self.argv
                or not all(isinstance(arg, str) and '\0' not in arg for arg in self.argv)
                or not self.argv[0]):
            raise RuntimeError('Command source command must be a nonempty argument array')
        if self.argv[0] == '{query}':
            raise RuntimeError('Command source executable must be literal')
        self.query_driven = '{query}' in self.argv
        self.debounce_ms = spec.get('debounce_ms', 200)
        if (type(self.debounce_ms) is not int or not 0 <= self.debounce_ms <= 5000
                or ('debounce_ms' in spec and not self.query_driven)):
            raise RuntimeError('Command source debounce_ms requires {query} and must be an integer from 0 to 5000')
        self.fuzzy_prefilter = spec.get('fuzzy_prefilter', False)
        if (type(self.fuzzy_prefilter) is not bool
                or ('fuzzy_prefilter' in spec and not self.query_driven)):
            raise RuntimeError('Command source fuzzy_prefilter requires {query} and a boolean')
        fields = spec['fields']
        self.FIELD_TYPES = dict(fields) if isinstance(fields, dict) else {}
        if not all(isinstance(kind, str) and FIELD.fullmatch(kind)
                   for kind in self.FIELD_TYPES.values()):
            raise RuntimeError('Command source field types must be nonempty identifiers')
        if isinstance(fields, dict):
            fields = list(fields)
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

    def collect(self, state, root, *, query='', cancel=None):
        argv = [query if arg == '{query}' else arg for arg in self.argv]
        try:
            scope = state.get('scope')
            kwargs = dict(cancel=cancel, timeout=TIMEOUT, max_output=MAX_OUTPUT)
            if scope is None:
                output = read_output(argv, state['project'], **kwargs)
            else:
                # A file avoids pipe backpressure if the provider does not read stdin.
                with tempfile.TemporaryFile(dir=root) as inputs:
                    inputs.write(json.dumps(scope).encode('utf-8'))
                    inputs.seek(0)
                    output = read_output(argv, state['project'], stdin=inputs, **kwargs)
            if self.format == 'jsonl':
                return [json.loads(line) for line in output.split('\n') if line.strip()]
            rows = json.loads(output)
            if not isinstance(rows, list):
                raise RuntimeError('Command source JSON must be an array of records')
            return rows
        except (ValueError, RecursionError) as error:
            raise RuntimeError(f'Invalid command source output: {error}') from error
