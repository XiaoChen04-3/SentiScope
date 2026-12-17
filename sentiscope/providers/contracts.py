"""JSON mode contracts shared by research prompts and local validation."""
import json

from jsonschema import Draft202012Validator


def record(**fields):
    return dict(type='object', properties=fields, required=list(fields), additionalProperties=False)


def choice(values):
    return dict(type='string', enum=sorted(values))


def text(limit, minimum=1):
    return dict(type='string', minLength=minimum, maxLength=limit)


def identifiers(values, required=False):
    # An empty enum is not portable. No evidence seen means only [] is legal.
    if not values:
        return dict(type='array', maxItems=0, minItems=int(required))
    return dict(type='array', items=choice(values), uniqueItems=True, minItems=int(required))


def encode(schema):
    return json.dumps(schema, ensure_ascii=False, separators=(',', ':'))


def validate(obj, schema):
    """Report only known field names and constraints, never model-supplied values."""
    if isinstance(obj, dict):
        obj = obj.copy()
        for key in ('metric_ids', 'evidence_ids', 'missing'):
            ids = obj.get(key)
            if isinstance(ids, list) and all(isinstance(v, str) for v in ids):
                obj[key] = list(dict.fromkeys(ids))
    error = next(Draft202012Validator(schema).iter_errors(obj), None)
    if error:
        path = '.'.join(map(str, error.absolute_path)) or 'result'
        if error.validator == 'required' and isinstance(error.instance, dict):
            path += '.' + next(k for k in error.validator_value if k not in error.instance)
        raise ValueError(f'{path}: {error.validator}')
    return obj
