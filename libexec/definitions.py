"""Picker definitions: bundled providers and explicitly selected trusted JSON."""

import json
import os
from pathlib import Path
import re
from string import Formatter

from records import field_ref
from sources import resolve

IDENTIFIER = re.compile(r'[A-Za-z][A-Za-z0-9_-]*\Z')

BUNDLED_PROVIDERS = frozenset(('files', 'buffers'))


# Older custom providers (including deployed Nix configurations) still load.
# Aliases translate to the same action data; they have no execution path.
LEGACY_ACTIONS = {
    'open-file': ('files', {'command': 'edit', 'args': ['-existing', '--', '{selection}']}),
    'switch-buffer': ('buffers', {'command': 'buffer', 'args': ['--', '{selection}']}),
}


def argv_list(args):
    return isinstance(args, list) and all(isinstance(a, str) and '\0' not in a for a in args)


def parse_template(template, fields):
    if not isinstance(template, str) or '\0' in template:
        raise RuntimeError('Preview template must be text')
    try:
        parts = []
        for literal, name, spec, conversion in Formatter().parse(template):
            if name is not None and (name not in fields or spec or conversion):
                raise RuntimeError(f'Invalid preview template field: {name!r}')
            parts.append((literal, name))
        return parts
    except ValueError as error:
        raise RuntimeError(f'Invalid preview template: {error}') from error


def validate_arguments(args, fields):
    for arg in args:
        field = field_ref(arg)
        if field and field not in fields:
            raise RuntimeError(f'Unknown argument field {field!r}')


def normalize_computed(raw, source, fields):
    if not isinstance(raw, dict):
        raise RuntimeError('computed must be an object of named values')
    for name, producer in raw.items():
        if not IDENTIFIER.fullmatch(name) or name in fields or name == 'id':
            raise RuntimeError(f'Invalid computed field: {name!r}')
        if not isinstance(producer, dict):
            raise RuntimeError(f'Expected a producer for computed field {name!r}')
        if producer.keys() == {'argv'}:
            args = producer['argv']
            if not argv_list(args) or not args or not args[0] or field_ref(args[0]):
                raise RuntimeError('Computed argv must start with a literal executable')
        elif (producer.keys() == {'builtin', 'args'}
              and producer['builtin'] in ('file-preview', 'buffer-preview')
              and argv_list(producer['args']) and len(producer['args']) == 1
              and field_ref(producer['args'][0])
              and producer['builtin'] == source.PREVIEW + '-preview'):
            args = producer['args']
        else:
            raise RuntimeError(f'Invalid producer for computed field {name!r}')
        # Producers can depend on source fields, never on one another.
        validate_arguments(args, fields)
    return raw


def normalize_preview(raw, fields, display):
    if isinstance(raw, str):
        if raw == 'none':
            return None
        if not field_ref(raw):
            raise RuntimeError('Preview shorthand must name one field')
        raw = {'template': raw}
    if not isinstance(raw, dict) or 'template' not in raw or raw.keys() - {'title', 'template', 'debounce_ms'}:
        raise RuntimeError('Preview requires a template and may set title and debounce_ms')
    debounce = raw.get('debounce_ms', 200)
    if type(debounce) is not int or not 0 <= debounce <= 5000:
        raise RuntimeError('debounce_ms must be an integer from 0 to 5000')
    return dict(title=parse_template(raw.get('title', '{' + display + '}'), fields),
                template=parse_template(raw['template'], fields), debounce_ms=debounce)


def normalize_action(source_spec, source, name, action, fields):
    if isinstance(action, dict) and 'pick' in action:
        if action.keys() != {'pick', 'as', 'from'} or not all(
                isinstance(action[key], str) for key in action):
            raise RuntimeError(f'Picker action {name!r} requires pick, as, and from')
        provider = action['pick']
        if ('\0' in provider or not (IDENTIFIER.fullmatch(provider)
                                        or Path(provider).expanduser().is_absolute())
                or not IDENTIFIER.fullmatch(action['as'])
                or field_ref(action['from']) not in source.FIELDS | {'selection'}):
            raise RuntimeError(f'Picker action {name!r} needs a provider, input type, and source field')
        return action

    if isinstance(action, dict) and action.keys() == {'kakoune'}:
        argv = action['kakoune']
        if not argv_list(argv) or not argv or not IDENTIFIER.fullmatch(argv[0]):
            raise RuntimeError(f'Action {name!r} must start with one Kakoune command')
        validate_arguments(argv[1:], fields)
        return dict(command=argv[0], args=argv[1:])

    if isinstance(action, str) and action in LEGACY_ACTIONS:
        old_source, action_data = LEGACY_ACTIONS[action]
        if source_spec != old_source:
            raise RuntimeError(f'Action {action!r} does not match the picker source')
        return action_data

    if isinstance(action, dict) and action.keys() == {'command', 'args'}:
        command, args = action['command'], action['args']
        if not isinstance(command, str) or not IDENTIFIER.fullmatch(command):
            raise RuntimeError(f'Action {name!r} must name one Kakoune command')
        if (not isinstance(args, list)
                or not all(isinstance(arg, str) and '\0' not in arg for arg in args)
                or not any(field_ref(arg) for arg in args)):
            raise RuntimeError(f'Action {name!r} args must include a whole field reference such as "{{selection}}"')
        validate_arguments(args, fields)
        return action

    if (not isinstance(action, dict) or action.keys() not in ({'command'}, {'command', 'input'})
            or not isinstance(action['command'], str)
            or not action['command'].startswith('fuzzy-picker-user-')
            or not IDENTIFIER.fullmatch(action['command'])):
        raise RuntimeError(f'Action {name!r} must name a fuzzy-picker-user-* Kakoune command, without arguments')
    if action.get('input', 'arguments') not in ('arguments', 'selections'):
        raise RuntimeError(f'Action {name!r} input must be "arguments" or "selections"')
    if action.get('input') == 'selections' and not source.SELECTION_INPUT:
        raise RuntimeError(f'Action {name!r} selection input requires a file provider')
    return action


def provider_directories():
    config_home = Path(os.environ.get('XDG_CONFIG_HOME', ''))
    if not config_home.is_absolute():
        config_home = Path.home() / '.config'
    config_dirs = (os.environ.get('XDG_CONFIG_DIRS') or '/etc/xdg').split(os.pathsep)
    for directory in (config_home, *map(Path, config_dirs)):
        # Empty and relative entries must not make the project a config root.
        if directory.is_absolute():
            yield directory / 'kfp' / 'providers'


def provider_names():
    names = set(BUNDLED_PROVIDERS)
    for directory in provider_directories():
        try:
            for candidate in directory.iterdir():
                if (candidate.suffix == '.json' and IDENTIFIER.fullmatch(candidate.stem)
                        and candidate.is_file()):
                    names.add(candidate.stem)
        except OSError:
            continue
    return sorted(names)


def provider_path(reference):
    path = Path(reference).expanduser()
    if path.is_absolute():
        return path
    if not IDENTIFIER.fullmatch(reference):
        raise RuntimeError('Use a picker name or an absolute path to a trusted definition')

    filename = reference + '.json'
    for directory in provider_directories():
        candidate = directory / filename
        try:
            candidate.lstat()
        except FileNotFoundError:
            continue
        return candidate  # A broken or invalid override should fail, not fall through.
    if reference in BUNDLED_PROVIDERS:
        return Path(__file__).with_name('providers') / filename
    raise RuntimeError(f'Unknown picker provider: {reference!r}')


def load(reference):
    raw = json.loads(provider_path(reference).read_text(encoding='utf-8'))
    required = {'source', 'preview', 'matching', 'label', 'item', 'actions', 'default'}
    if not isinstance(raw, dict) or required - raw.keys() or raw.keys() - required - {'preview_on_start', 'display', 'match_on', 'computed', 'accepts'}:
        raise RuntimeError('Picker definition requires source, preview, matching, label, item, actions, and default')
    source = resolve(raw['source'])
    if 'accepts' in raw:
        kind = raw['accepts']
        if kind == 'file-paths':  # Older XDG definitions used the plural spelling.
            kind = 'file-path'
        supported = getattr(source, 'ACCEPTS', None)
        if (not isinstance(kind, str) or not IDENTIFIER.fullmatch(kind)
                or (supported is not None and kind not in supported)):
            raise RuntimeError('accepts must name an input type supported by the source')
        raw['accepts'] = kind
    if raw['matching'] not in ('path', 'text'):
        raise RuntimeError(f'Invalid picker definition matching: {raw["matching"]!r}')
    for key, default in (('display', source.DISPLAY), ('match_on', source.DISPLAY)):
        if key in raw:
            field = field_ref(raw[key])
            if field not in source.FIELDS:
                raise RuntimeError(f'{key} must reference a field from {raw["source"]}: {raw[key]!r}')
            raw[key] = field
        else:
            raw[key] = default
    source_fields = source.FIELDS | {'selection'}
    computed = normalize_computed(raw.get('computed', {}), source, source_fields)
    preview = raw['preview']
    if preview in ('file', 'buffer'):
        if preview != source.PREVIEW:
            raise RuntimeError('The preview strategy does not match the picker source')
        name = 'legacy-preview'
        while name in source_fields or name in computed:
            name += '-'
        computed[name] = {'builtin': preview + '-preview', 'args': ['{selection}']}
        preview = {'title': '{selection}', 'template': '{' + name + '}', 'debounce_ms': 0}
    fields = source_fields | computed.keys()
    raw['preview'] = normalize_preview(preview, fields, raw['display'])
    raw['computed'] = computed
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
        actions[name] = normalize_action(raw['source'], source, name, action, fields)
    if not isinstance(raw['default'], str) or raw['default'] not in actions:
        raise RuntimeError('The default picker action must name a defined action')
    return dict(raw, preview_on_start=starts)


if __name__ == '__main__':
    print(*provider_names(), sep='\n')
