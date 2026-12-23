"""API va xavfsizlik drayverlari uchun umumiy kontekst: OpenAPI, foydalanuvchi tokenlari, so'rov yuborish."""
import json
import os
from urllib.parse import urlsplit

from .. import http, openapi
from ..config import Config
from ..redact import redact
from ..results import MSG_LIMIT, Case
from .rfc import Seen

INVALID_TOKEN = "sinovchi-yaroqsiz-token"


class ContextError(Exception):
    pass


class ApiContext:
    def __init__(self, cfg: Config):
        if cfg.api is None:
            raise ContextError("[api] bo'limi yo'q")
        self.cfg = cfg
        self.api = cfg.api
        self.sec = cfg.security
        try:
            http.check_host(self.api.base_url, cfg.allowed_hosts)
            base = cfg.source.parent if cfg.source else None
            self.doc = openapi.load(self.api.spec, cfg.allowed_hosts, self.api.timeout, base)
            self.ops = openapi.operations(self.doc)
        except (http.HostNotAllowed, openapi.OpenApiError) as e:
            raise ContextError(str(e)) from None
        # Hujjatda xavfsizlik umuman e'lon qilinmagan bo'lsa (springdoc'da tez-tez) — hammasi himoyalangan deb olinadi.
        self.security_declared = bool(self.doc.get("security")) or any(
            "security" in op_obj for item in (self.doc.get("paths") or {}).values() if isinstance(item, dict)
            for op_obj in item.values() if isinstance(op_obj, dict))
        self.requests = 0
        self.seen = Seen()

    # --- foydalanuvchilar ---
    def token(self, user: str):
        """(token | None, xato)."""
        if not self.sec or user not in self.sec.users:
            return None, f"foydalanuvchi '{user}' [security.users] da yo'q"
        env = self.sec.users[user].token_env
        if not env:
            return None, f"'{user}' uchun token_env yo'q"
        val = os.environ.get(env)
        if not val:
            return None, f"token yo'q: muhit o'zgaruvchisi {env} o'rnatilmagan"
        return val, ""

    def default_user(self):
        if self.api.user:
            return self.api.user
        if self.sec and self.sec.users:
            return next(iter(self.sec.users))
        return None

    def is_public(self, op) -> bool:
        return bool(self.sec) and any(openapi.matches(p, op) for p in self.sec.public)

    def requires_auth(self, op) -> bool:
        if self.is_public(op):
            return False
        return op.requires_auth if self.security_declared else True

    # --- qiymatlar ---
    def path_values(self, op, explicit=None, fallback=False):
        """(qiymatlar, yetishmaganlar). fallback=True — auth tekshiruvlari uchun namunaviy qiymat qo'yiladi."""
        explicit = explicit or {}
        vals, missing = {}, []
        for p in op.params:
            if p.get("in") != "path":
                continue
            name = p.get("name")
            schema = openapi.deref(self.doc, p.get("schema") or {})
            if name in explicit:
                vals[name] = explicit[name]
            elif name in self.api.params:
                vals[name] = self.api.params[name]
            elif any(k in schema for k in ("example", "default", "enum")) or "example" in p:
                vals[name] = p.get("example", openapi.sample(self.doc, schema))
            elif fallback:
                vals[name] = openapi.sample(self.doc, schema)
            else:
                missing.append(name)
        return vals, missing

    def query_values(self, op, explicit=None):
        explicit = explicit or {}
        q = {}
        for p in op.params:
            if p.get("in") != "query":
                continue
            name = p.get("name")
            if name in explicit:
                q[name] = explicit[name]
            elif p.get("required"):
                q[name] = self.api.params.get(name, p.get("example", openapi.sample(self.doc, p.get("schema") or {})))
        return q

    def body_for(self, op):
        if op.body_schema is None:
            return None
        return json.dumps(openapi.sample(self.doc, op.body_schema)).encode()

    # --- yuborish ---
    def send(self, op_or_method, path_or_none=None, *, user=None, token=None, path_values=None, query=None,
             body=None, raw_url=None):
        if raw_url:
            method, url = op_or_method, raw_url
        else:
            op = op_or_method
            method = op.method
            url = openapi.build_url(self.api.base_url, op, path_values or {}, query or {})
        headers = dict(self.api.headers)
        if token is None and user is not None:
            token, err = self.token(user)
            if err:
                return http.Response(0, {}, b"", error=err)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.requests += 1
        r = http.request(method, url, self.cfg.allowed_hosts, headers=headers, body=body, timeout=self.api.timeout)
        self.seen.response(path_or_none or (op_or_method.key if not raw_url else f"{method} {urlsplit(raw_url).path}"), r)
        return r


def case(name: str, ok: bool, message: str = "", status: str | None = None) -> Case:
    return Case(name=name, status=status or ("passed" if ok else "failed"), message=redact(message)[:MSG_LIMIT])


def body_hint(resp) -> str:
    if not resp.body:
        return ""
    text = resp.body[:300].decode("utf-8", "replace").replace("\n", " ")
    return f" · javob: {redact(text)}"


# --- check plaginlari (plugins/api.toml) ---

def _check(ctx, which: str):
    from . import api, security
    try:
        if "api" not in ctx.cache:              # bitta yugurishda API spec bir marta yuklanadi
            ctx.cache["api"] = ApiContext(ctx.config)
        c = ctx.cache["api"]
        c.seen = Seen()
        cases, msg = (api.run if which == "api" else security.run)(c)
        return cases + (c.seen.cases() if cases else []), msg
    except ContextError as e:
        return {"status": "error", "message": str(e)}


def check_api(ctx):
    return _check(ctx, "api")


def check_security(ctx):
    return _check(ctx, "security")
