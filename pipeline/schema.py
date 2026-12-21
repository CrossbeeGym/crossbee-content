"""The JSON Schema subset that snapshot-v1.schema.json uses, standard library only.

An unknown keyword raises SchemaError instead of being skipped, so a schema edit can never be silently unchecked.
"""
from __future__ import annotations

import datetime
import re

ANNOTATIONS = {"$schema", "$id", "$comment", "$defs", "title", "description", "examples", "default"}
TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
}
DATE_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")


class SchemaError(Exception):
    pass


def _valid_format(fmt: str, value: str) -> bool:
    if fmt == "date":
        try:
            return re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is not None and bool(datetime.date.fromisoformat(value))
        except ValueError:
            return False
    if fmt == "date-time":
        if not DATE_TIME.match(value):
            return False
        try:
            datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
            return True
        except ValueError:
            return False
    raise SchemaError(f"unsupported format {fmt!r}")


def validate(instance, schema: dict) -> list[str]:
    """Returns error messages as `path: problem`; an empty list means valid."""
    return validate_against(instance, schema, schema)


def _resolve(root: dict, ref: str) -> dict:
    if not ref.startswith("#/"):
        raise SchemaError(f"only local $ref is supported: {ref}")
    node = root
    for part in ref[2:].split("/"):
        node = node[part]
    return node


def _check(value, schema: dict, root: dict, path: str, errors: list[str]) -> None:
    for key in schema:
        if key not in ANNOTATIONS and key not in HANDLED:
            raise SchemaError(f"unsupported keyword {key!r} at {path}")

    if "$ref" in schema:
        _check(value, _resolve(root, schema["$ref"]), root, path, errors)

    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(TYPES[t](value) for t in types):
            errors.append(f"{path}: expected {' or '.join(types)}, got {type(value).__name__}")
            return
    if "const" in schema and (value != schema["const"] or type(value) is not type(schema["const"])):
        errors.append(f"{path}: must be {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} is not one of {schema['enum']}")

    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{path}: shorter than {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: {value!r} does not match {schema['pattern']}")
        if "format" in schema and not _valid_format(schema["format"], value):
            errors.append(f"{path}: {value!r} is not a valid {schema['format']}")
    if TYPES["number"](value):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: below {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: above {schema['maximum']}")

    if isinstance(value, dict):
        for name in schema.get("required", []):
            if name not in value:
                errors.append(f"{path}: missing {name!r}")
        props = schema.get("properties", {})
        for name, item in value.items():
            if name in props:
                _check(item, props[name], root, f"{path}.{name}", errors)
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected property {name!r}")
            elif isinstance(schema.get("additionalProperties"), dict):
                _check(item, schema["additionalProperties"], root, f"{path}.{name}", errors)

    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{path}: fewer than {schema['minItems']} items")
        if "items" in schema:
            for index, item in enumerate(value):
                _check(item, schema["items"], root, f"{path}[{index}]", errors)

    if "oneOf" in schema:
        passing = sum(1 for option in schema["oneOf"] if not validate_against(value, option, root))
        if passing != 1:
            errors.append(f"{path}: matches {passing} of the oneOf options, expected exactly 1")
    if "if" in schema:
        branch = "then" if not validate_against(value, schema["if"], root) else "else"
        if branch in schema:
            _check(value, schema[branch], root, path, errors)


def validate_against(value, schema: dict, root: dict) -> list[str]:
    errors: list[str] = []
    _check(value, schema, root, "$", errors)
    return errors


HANDLED = {
    "$ref", "type", "const", "enum", "minLength", "pattern", "format", "minimum", "maximum", "required",
    "properties", "additionalProperties", "minItems", "items", "oneOf", "if", "then", "else",
}
