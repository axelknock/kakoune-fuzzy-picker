"""Project source records into picker rows and exact Kakoune arguments."""

import json
import os
import re

FIELD_REF = re.compile(r'\{([A-Za-z][A-Za-z0-9_-]*)\}\Z')


def field_ref(value):
    match = FIELD_REF.fullmatch(value) if isinstance(value, str) else None
    return match[1] if match else None


def display(value):
    """Show one safe, printable row even when its field contains newlines."""
    return json.dumps(str(value), ensure_ascii=False)[1:-1]


def rows(collected, source, definition):
    seen = set()
    result = []
    for index, record in enumerate(collected, 1):
        if not isinstance(record, dict):
            raise RuntimeError(f'Record {index} must be an object')
        for field in ('id', *sorted(source.FIELDS)):
            value = record.get(field)
            if not isinstance(value, str) or '\0' in value:
                raise RuntimeError(f'Record {index} field {field!r} must be a string without NUL')
            try:
                value.encode('utf-8')
            except UnicodeEncodeError as error:
                raise RuntimeError(f'Record {index} field {field!r} must be valid UTF-8') from error
        key = record['id']
        if not key or key in seen:
            raise RuntimeError(f'Record {index} must have a nonempty, unique id')
        seen.add(key)
        result.append(row(record, source, definition))
    return result


def row(record, source, definition):
    fields = {key: record[key] for key in source.FIELDS}
    target = fields[source.TARGET]
    fields['selection'] = target
    display_text = fields[definition['display']]
    return dict(id=record['id'], fields=fields, target=target,
                match_text=fields[definition['match_on']], display_text=display_text,
                text=display(display_text))


def action_args(arguments, fields):
    return [fields[field] if (field := field_ref(argument)) else argument
            for argument in arguments]


def handoff_values(entries, kind, field, project):
    # Validate all selected records before launching a destination. Empty
    # fields are fine on a row (e.g. a scratch buffer), not in a handoff.
    values = []
    for entry in entries:
        value = entry['fields'].get(field)
        if value is None or value == '':
            label = entry.get('text', entry['id'])
            raise RuntimeError(f'Cannot pass an empty {field!r} field from {label!r} to a picker')
        if kind == 'file-path':
            if not project and not os.path.isabs(value):
                raise RuntimeError('Relative paths require a source directory')
            value = os.path.realpath(os.path.join(project or '/', value))
        values.append(value)
    return list(dict.fromkeys(values))
