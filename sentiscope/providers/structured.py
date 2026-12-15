"""Shared character budgets and evidence checks for structured model responses."""
import json


def serialized(items):
    return json.dumps([[i, *v] for i, v in enumerate(items)], ensure_ascii=False)


def batches(pending, size, chars, single, measure):
    if size < 1 or chars < 1 or single < chars:
        raise ValueError('invalid batch limits')
    current = []
    for key, item in pending.items():
        length = measure([item])
        if length > single:
            continue
        if current and (len(current) >= size or measure([pending[k] for k in current]+[item]) > chars):
            yield current
            current = []
        if length > chars:
            yield [key]
        else:
            current.append(key)
    if current:
        yield current


def quote_ok(quote, text, limit, required=False):
    return (isinstance(quote, str) and len(quote) <= limit
            and '[中段省略]' not in quote and (not required or bool(quote.strip()))
            and (not quote or quote in text))
