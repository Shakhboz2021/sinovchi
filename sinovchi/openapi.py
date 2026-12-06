"""OpenAPI 3 (JSON) — operatsiyalar ro'yxati, $ref yechish, namunaviy qiymatlar, yo'l naqshlari."""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, urlencode

from . import http

WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")
_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")


class OpenApiError(Exception):
    pass


@dataclass
class Operation:
    method: str
    path: str
    params: list = field(default_factory=list)      # yechilgan parameter obyektlari
    body_schema: dict | None = None
    body_required: bool = False
    responses: dict = field(default_factory=dict)   # "200" | "default" → schema | None
    requires_auth: bool = False

    @property
    def key(self) -> str:
        return f"{self.method} {self.path}"

    @property
    def is_write(self) -> bool:
        return self.method in WRITE_METHODS


def load(source: str, allowed_hosts, timeout=10, base: Path | None = None) -> dict:
    if re.match(r"^https?://", source):
        r = http.request("GET", source, allowed_hosts, timeout=timeout)
        if r.status != 200:
            raise OpenApiError(f"OpenAPI olinmadi: {source} → {r.status or r.error}")
        doc = r.json()
    else:
        p = Path(source).expanduser()
        if not p.is_absolute() and base is not None:
            p = base / p
        if p.suffix.lower() in (".yaml", ".yml"):
            raise OpenApiError("YAML hozircha qo'llanmaydi — JSON bering (springdoc: /v3/api-docs)")
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise OpenApiError(f"OpenAPI o'qilmadi: {p}: {e}") from None
    if not isinstance(doc, dict) or not str(doc.get("openapi", "")).startswith("3"):
        raise OpenApiError("OpenAPI 3 hujjati emas")
    return doc


def deref(doc: dict, node):
    seen = 0
    while isinstance(node, dict) and "$ref" in node:
        ref = node["$ref"]
        if not ref.startswith("#/"):
            raise OpenApiError(f"tashqi $ref qo'llanmaydi: {ref}")
        cur = doc
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            if not isinstance(cur, dict) or part not in cur:
                raise OpenApiError(f"$ref topilmadi: {ref}")
            cur = cur[part]
        node = cur
        seen += 1
        if seen > 32:
            raise OpenApiError(f"$ref aylanib qoldi: {ref}")
    return node


def _json_schema(doc, content) -> dict | None:
    if not isinstance(content, dict):
        return None
    for ctype, media in content.items():
        if "json" in ctype.lower():
            return (media or {}).get("schema") or {}
    return None


def _needs_auth(sec) -> bool:
    if not sec:
        return False
    return not any(isinstance(x, dict) and not x for x in sec)  # [{}] — ixtiyoriy


def operations(doc: dict) -> list:
    out = []
    global_sec = doc.get("security", [])
    for path, item in (doc.get("paths") or {}).items():
        item = deref(doc, item)
        common = item.get("parameters", [])
        for m in _METHODS:
            op = item.get(m)
            if not isinstance(op, dict):
                continue
            params = {}
            for p in list(common) + list(op.get("parameters", [])):
                p = deref(doc, p)
                params[(p.get("in"), p.get("name"))] = p
            body = deref(doc, op.get("requestBody")) if op.get("requestBody") else None
            responses = {}
            for code, resp in (op.get("responses") or {}).items():
                resp = deref(doc, resp)
                responses[str(code)] = _json_schema(doc, resp.get("content"))
            out.append(Operation(
                method=m.upper(), path=path, params=list(params.values()),
                body_schema=_json_schema(doc, body.get("content")) if body else None,
                body_required=bool(body and body.get("required")),
                responses=responses,
                requires_auth=_needs_auth(op.get("security", global_sec)),
            ))
    return out


def response_schema(op: Operation, status: int):
    """(hujjatlanganmi, schema|None)."""
    s = str(status)
    for key in (s, f"{s[0]}XX", f"{s[0]}xx", "default"):
        if key in op.responses:
            return True, op.responses[key]
    return False, None


def _pattern_rx(pattern_path: str):
    out, i = "", 0
    while i < len(pattern_path):
        if pattern_path.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern_path[i] == "*":
            out += "[^/]*"
            i += 1
        else:
            out += re.escape(pattern_path[i])
            i += 1
    return re.compile("^" + out + "$")


def matches(pattern: str, op: Operation) -> bool:
    """'GET /api/admin/**' yoki '* /api/x/{id}' naqshi operatsiyaga mosmi."""
    method, path = pattern.split(None, 1)
    if method != "*" and method != op.method:
        return False
    return path == op.path or bool(_pattern_rx(path).match(op.path))


def find(ops, key: str):
    for op in ops:
        if op.key == key:
            return op
    return None


def sample(doc: dict, schema, depth=0):
    schema = deref(doc, schema or {})
    for k in ("example", "default"):
        if k in schema:
            return schema[k]
    if schema.get("enum"):
        return schema["enum"][0]
    for k in ("allOf", "oneOf", "anyOf"):
        if schema.get(k):
            if k == "allOf":
                merged = {}
                for part in schema[k]:
                    v = sample(doc, part, depth + 1)
                    if isinstance(v, dict):
                        merged.update(v)
                return merged
            return sample(doc, schema[k][0], depth + 1)
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), None)
    fmt = schema.get("format", "")
    if t == "integer":
        return max(1, int(schema.get("minimum", 1)))
    if t == "number":
        return float(schema.get("minimum", 1))
    if t == "boolean":
        return True
    if t == "array":
        return [] if depth > 4 else [sample(doc, schema.get("items", {}), depth + 1)]
    if t == "object" or "properties" in schema:
        if depth > 4:
            return {}
        props = schema.get("properties", {})
        return {k: sample(doc, props[k], depth + 1) for k in schema.get("required", []) if k in props}
    if fmt == "date":
        return "2026-01-01"
    if fmt == "date-time":
        return "2026-01-01T00:00:00Z"
    if fmt == "uuid":
        return "00000000-0000-0000-0000-000000000000"
    return "sinov"


def build_url(base_url: str, op: Operation, path_values: dict, query: dict) -> str:
    path = op.path
    for k, v in path_values.items():
        path = path.replace("{" + k + "}", quote(str(v), safe=""))
    url = base_url.rstrip("/") + path
    if query:
        url += "?" + urlencode({k: (str(v).lower() if isinstance(v, bool) else v) for k, v in query.items()})
    return url
