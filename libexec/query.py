"""Split a query-driven source's regex from the local fuzzy query."""


def split_query(query):
    # Same delimiter and escaping as the static matcher protocol.
    escaped = False
    for index, char in enumerate(query):
        if char == '#' and not escaped:
            pattern = query[:index].replace(r'\#', '#') if index else None
            return pattern, query[index + 1:].lstrip()
        escaped = not escaped if char == '\\' else False
    return None, query


def source_query(query):
    pattern, fuzzy = split_query(query)
    # None is idle; the empty string is an explicit request for a fuzzy corpus.
    return (pattern if pattern is not None else '' if fuzzy.strip() else None), fuzzy
