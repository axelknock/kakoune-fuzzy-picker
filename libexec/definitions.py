"""Picker definitions: bundled providers and explicitly selected trusted JSON."""

import json
from pathlib import Path
import re

IDENTIFIER = re.compile(r'[A-Za-z][A-Za-z0-9_-]*\Z')

BUNDLED_PROVIDERS = frozenset(('files', 'buffers'))


# Older custom providers (including deployed Nix configurations) still load.
# Aliases translate to the same action data; they have no execution path.
LEGACY_ACTIONS = {
    'open-file': ('files', {'command': 'edit', 'args': ['-existing', '--', '{selection}']}),
    'switch-buffer': ('buffers', {'command': 'buffer', 'args': ['--', '{selection}']}),
}


def normalize_action(source, name, action):
    if isinstance(action, str) and action in LEGACY_ACTIONS:
        old_source, action_data = LEGACY_ACTIONS[action]
        if source != old_source:
            raise RuntimeError(f'Action {action!r} does not match the picker source')
        return action_data

    if isinstance(action, dict) and action.keys() == {'command', 'args'}:
        command, args = action['command'], action['args']
        if not isinstance(command, str) or not IDENTIFIER.fullmatch(command):
            raise RuntimeError(f'Action {name!r} must name one Kakoune command')
        if (not isinstance(args, list)
                or not all(isinstance(arg, str) and '\0' not in arg for arg in args)
                or args.count('{selection}') != 1):
            raise RuntimeError(f'Action {name!r} args must be strings with exactly one "{{selection}}" entry')
        return action

    if (not isinstance(action, dict) or action.keys() not in ({'command'}, {'command', 'input'})
            or not isinstance(action['command'], str)
            or not action['command'].startswith('native-picker-user-')
            or not IDENTIFIER.fullmatch(action['command'])):
        raise RuntimeError(f'Action {name!r} must name a native-picker-user-* Kakoune command, without arguments')
    if action.get('input', 'arguments') not in ('arguments', 'selections'):
        raise RuntimeError(f'Action {name!r} input must be "arguments" or "selections"')
    if action.get('input') == 'selections' and source != 'files':
        raise RuntimeError(f'Action {name!r} selection input requires a file provider')
    return action


def load(reference):
    if reference in BUNDLED_PROVIDERS:
        path = Path(__file__).with_name('providers') / (reference + '.json')
    else:
        path = Path(reference).expanduser()
        if not path.is_absolute():
            raise RuntimeError('Use an absolute path to a trusted picker definition')
    raw = json.loads(path.read_text(encoding='utf-8'))
    required = {'source', 'preview', 'matching', 'label', 'item', 'actions', 'default'}
    if not isinstance(raw, dict) or required - raw.keys() or raw.keys() - required - {'preview_on_start'}:
        raise RuntimeError('Picker definition requires source, preview, matching, label, item, actions, and default')
    for key, values in (
        ('source', ('files', 'buffers')), ('preview', ('file', 'buffer', 'none')),
        ('matching', ('path', 'text')),
    ):
        if raw[key] not in values:
            raise RuntimeError(f'Invalid picker definition {key}: {raw[key]!r}')
    starts = raw.get('preview_on_start', 'inherit')
    if type(starts) is not bool and starts != 'inherit':
        raise RuntimeError('preview_on_start must be true, false, or "inherit"')
    for key in ('label', 'item'):
        if not isinstance(raw[key], str) or not raw[key].strip() or not raw[key].isprintable():
            raise RuntimeError(f'Picker definition {key} must be nonempty printable text')
    actions = raw['actions']
    if not isinstance(actions, dict) or not actions:
        raise RuntimeError('Picker actions must be a nonempty object')
    for name, action in actions.items():
        if not IDENTIFIER.fullmatch(name):
            raise RuntimeError(f'Invalid picker action name: {name!r}')
        actions[name] = normalize_action(raw['source'], name, action)
    if not isinstance(raw['default'], str) or raw['default'] not in actions:
        raise RuntimeError('The default picker action must name a defined action')
    if raw['preview'] != 'none' and raw['preview'] != {'files': 'file', 'buffers': 'buffer'}[raw['source']]:
        raise RuntimeError('The preview strategy does not match the picker source')
    return dict(raw, preview_on_start=starts)
