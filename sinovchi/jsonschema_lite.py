"""JSON Schema'ning kichik qismi (draft 2020-12 dan): type, enum, const, required, properties,
additionalProperties, items, minimum, minLength, pattern, $ref (#/$defs/...). Tashqi paketsiz."""
import re

_TYPES = {
    "object": dict, "array": list, "string": str, "boolean": bool, "null": type(None),
}


def _is_type(v, t):
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    return isinstance(v, _TYPES[t])


def validate(value, schema, root=None, path="$"):
    """Xatolar ro'yxati ([] — to'g'ri)."""
    root = root if root is not None else schema
    errs = []
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            return [f"{path}: faqat ichki $ref qo'llanadi"]
        node = root
        for part in ref[2:].split("/"):
            node = node[part]
        return validate(value, node, root, path)
    t = schema.get("type")
    if t is not None:
        types = t if isinstance(t, list) else [t]
        if not any(_is_type(value, x) for x in types):
            return [f"{path}: tur {'/'.join(types)} bo'lishi kerak"]
    if "const" in schema and value != schema["const"]:
        errs.append(f"{path}: {schema['const']!r} bo'lishi kerak")
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: ruxsat etilgan qiymatlardan biri emas")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errs.append(f"{path}: juda qisqa")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errs.append(f"{path}: naqshga mos emas")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and "minimum" in schema:
        if value < schema["minimum"]:
            errs.append(f"{path}: {schema['minimum']} dan kichik")
    if isinstance(value, dict):
        for k in schema.get("required", []):
            if k not in value:
                errs.append(f"{path}: '{k}' majburiy")
        props = schema.get("properties", {})
        addl = schema.get("additionalProperties", True)
        for k, v in value.items():
            if k in props:
                errs += validate(v, props[k], root, f"{path}.{k}")
            elif addl is False:
                errs.append(f"{path}: ortiqcha kalit '{k}'")
            elif isinstance(addl, dict):
                errs += validate(v, addl, root, f"{path}.{k}")
    if isinstance(value, list) and "items" in schema:
        for i, v in enumerate(value):
            errs += validate(v, schema["items"], root, f"{path}[{i}]")
    return errs
