"""Split a query-driven source's regex from the local fuzzy query."""

import re


def split_query(query):
    # Same delimiter and escaping as the static matcher protocol.
    escaped = False
    for index, char in enumerate(query):
        if char == '#' and not escaped:
            pattern = query[:index].replace(r'\#', '#') if index else None
            return pattern, query[index + 1:].lstrip()
        escaped = not escaped if char == '\\' else False
    return None, query


def loose_regex(fuzzy):
    """Take a positive term without requiring the other terms to be in order."""
    terms = []
    for term in re.split(r'(?<!\\) ', fuzzy):
        if term.startswith('!'):
            continue
        if term.startswith(r'\!'):
            term = term[1:]
        if term.startswith(('^', "'")):
            term = term[1:]
        elif term.startswith((r'\^', r"\'")):
            term = term[1:]
        if term.endswith(r'\$'):
            term = term[:-2] + '$'
        elif term.endswith('$'):
            term = term[:-1]
        terms.append(term.replace(r'\ ', ' '))
    term = max(terms, key=len, default='')
    # Escape only actual regex metacharacters, not punctuation or whitespace
    # which some regex engines reject when escaped.
    return '.*'.join('\\' + ch if ch in r'\.^$|?*+()[]{}' else ch for ch in term)


def source_query(query, *, fuzzy_prefilter=False):
    pattern, fuzzy = split_query(query)
    if pattern is not None:
        return pattern, fuzzy
    if not fuzzy.strip():
        return None, fuzzy
    return (loose_regex(fuzzy) if fuzzy_prefilter else ''), fuzzy
