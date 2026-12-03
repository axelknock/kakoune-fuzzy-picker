"""Resolve explicit action arguments without closing the picker."""

from previews import resolve_value
from records import field_ref
from sources.command import CommandCancelled


def computed_arguments(action, computed):
    names = dict.fromkeys(map(field_ref, action.get('args', ())))
    return {name: computed[name] for name in names if name in computed}


def prepare_entries(entries, needed, state, root, cancel):
    prepared = []
    for entry in entries:
        fields = dict(entry['fields'])
        for name, spec in needed.items():
            if cancel.is_set():
                raise CommandCancelled()
            fields[name] = resolve_value(spec, state, root, entry['fields'], cancel=cancel)
        prepared.append(dict(entry, fields=fields))
    return prepared
