"""Compatibility check between the committed OpenAPI contract and the specification the app generates.

Within a major version the gateway may add things. It may not:

* remove a path, a method, a response status or a response field the contract lists;
* change the type of a field the contract lists;
* stop accepting a request field or enum value the contract lists;
* add a required request field the contract does not list as required;
* stop guaranteeing a response field the contract lists as required.

``breaking_changes`` returns one plain sentence per violation; an empty list means compatible.
"""

from __future__ import annotations

from typing import Any

Schema = dict[str, Any]
JSON_MEDIA = "application/json"
MAX_DEPTH = 12


def _resolve(spec: Schema, schema: Schema) -> Schema:
    """Follow ``$ref`` pointers inside one specification."""
    seen = 0
    while "$ref" in schema:
        node: Any = spec
        for part in str(schema["$ref"]).removeprefix("#/").split("/"):
            node = node[part]
        schema = node
        seen += 1
        if seen > MAX_DEPTH:
            raise ValueError("reference loop in specification")
    return schema


def _variants(spec: Schema, schema: Schema) -> list[Schema]:
    schema = _resolve(spec, schema)
    for key in ("anyOf", "oneOf"):
        if key in schema:
            out: list[Schema] = []
            for member in schema[key]:
                out.extend(_variants(spec, member))
            return out
    if "allOf" in schema and len(schema["allOf"]) == 1:
        return _variants(spec, schema["allOf"][0])
    return [schema]


def _types(spec: Schema, schema: Schema) -> set[str]:
    found: set[str] = set()
    for variant in _variants(spec, schema):
        declared = variant.get("type")
        if isinstance(declared, list):
            found.update(str(item) for item in declared)
        elif declared is not None:
            found.add(str(declared))
        elif "properties" in variant:
            found.add("object")
    return found


def _main_variant(spec: Schema, schema: Schema) -> Schema:
    """The non-null variant of a schema (``X | null`` is treated as ``X`` for structure checks)."""
    for variant in _variants(spec, schema):
        if variant.get("type") != "null":
            return variant
    return {}


def _enum(spec: Schema, schema: Schema) -> set[str] | None:
    variant = _main_variant(spec, schema)
    if "enum" in variant:
        return {str(value) for value in variant["enum"]}
    if "const" in variant:
        return {str(variant["const"])}
    return None


def _compare(
    contract: Schema,
    c_schema: Schema,
    actual: Schema,
    a_schema: Schema,
    where: str,
    direction: str,
    depth: int = 0,
) -> list[str]:
    """Compare one schema. ``direction`` is ``request`` or ``response``."""
    if depth > MAX_DEPTH:
        return []
    problems: list[str] = []
    c_types = _types(contract, c_schema)
    a_types = _types(actual, a_schema)
    if direction == "request":
        # Everything the contract accepts must still be accepted.
        missing = c_types - a_types
        if missing and a_types:
            problems.append(f"{where}: no longer accepts type {sorted(missing)}")
    else:
        # The response may not start returning a type the contract does not list.
        extra = a_types - c_types
        if extra and c_types:
            problems.append(f"{where}: may now return type {sorted(extra)}, contract says {sorted(c_types)}")

    c_main = _main_variant(contract, c_schema)
    a_main = _main_variant(actual, a_schema)

    if direction == "request":
        c_enum = _enum(contract, c_schema)
        a_enum = _enum(actual, a_schema)
        if c_enum is not None and a_enum is not None and not c_enum <= a_enum:
            problems.append(f"{where}: no longer accepts value(s) {sorted(c_enum - a_enum)}")

    if "items" in c_main:
        if "items" not in a_main:
            problems.append(f"{where}: is no longer an array of the contract's item type")
        else:
            problems.extend(
                _compare(contract, c_main["items"], actual, a_main["items"], f"{where}[]", direction, depth + 1)
            )

    c_props: Schema = c_main.get("properties", {})
    a_props: Schema = a_main.get("properties", {})
    for name, c_prop in c_props.items():
        if name not in a_props:
            verb = "is no longer accepted" if direction == "request" else "is no longer returned"
            problems.append(f"{where}.{name}: field {verb}")
            continue
        problems.extend(_compare(contract, c_prop, actual, a_props[name], f"{where}.{name}", direction, depth + 1))

    c_required = set(c_main.get("required", []))
    a_required = set(a_main.get("required", []))
    if direction == "request":
        for name in sorted(a_required - c_required):
            problems.append(f"{where}.{name}: new required request field")
    else:
        for name in sorted(c_required - a_required):
            if name in a_props:
                problems.append(f"{where}.{name}: response field is no longer guaranteed")
    return problems


def _json_schema(body: Schema | None) -> Schema | None:
    if not body:
        return None
    schema = body.get("content", {}).get(JSON_MEDIA, {}).get("schema")
    return schema if isinstance(schema, dict) else None


def breaking_changes(contract: Schema, actual: Schema) -> list[str]:
    """Every way ``actual`` breaks ``contract``. Empty means backward compatible."""
    problems: list[str] = []
    actual_paths: Schema = actual.get("paths", {})
    for path, c_item in contract.get("paths", {}).items():
        if path not in actual_paths:
            problems.append(f"{path}: path removed")
            continue
        for method, c_op in c_item.items():
            a_op = actual_paths[path].get(method)
            where = f"{method.upper()} {path}"
            if a_op is None:
                problems.append(f"{where}: method removed")
                continue
            c_request = _json_schema(c_op.get("requestBody"))
            a_request = _json_schema(a_op.get("requestBody"))
            if c_request is not None:
                if a_request is None:
                    problems.append(f"{where}: request body removed")
                else:
                    problems.extend(_compare(contract, c_request, actual, a_request, f"{where} request", "request"))
            a_responses: Schema = a_op.get("responses", {})
            for status, c_response in c_op.get("responses", {}).items():
                if status not in a_responses:
                    problems.append(f"{where}: response {status} removed")
                    continue
                c_body = _json_schema(c_response)
                a_body = _json_schema(a_responses[status])
                if c_body is None:
                    continue
                if a_body is None:
                    problems.append(f"{where}: response {status} has no JSON body")
                    continue
                problems.extend(_compare(contract, c_body, actual, a_body, f"{where} response {status}", "response"))
    return problems
