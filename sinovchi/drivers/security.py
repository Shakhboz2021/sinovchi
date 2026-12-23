"""Xavfsizlik prob'lari: 401 (tokensiz/yaroqsiz token), 403 (rol × operatsiya matritsasi),
IDOR (boshqa foydalanuvchining obyekti), 400 (noto'g'ri kirish), rate limit (limit+1 → 429).

Faqat [safety] allowed_hosts dagi host'ga. Yozuvchi (POST/PUT/PATCH/DELETE) prob'lar faqat [api] allow_writes = true bo'lsa;
istisno — [[security.rate_limit]] ga aniq yozilgan operatsiya (masalan login).
"""
from urllib.parse import quote

from .. import openapi
from .apictx import INVALID_TOKEN, ApiContext, body_hint, case
from .rfc import tokens


def _writes_ok(ctx, op) -> bool:
    return not op.is_write or ctx.api.allow_writes


def _server_error(r):
    return r.status >= 500


def probe_unauth(ctx: ApiContext) -> list:
    out = []
    expect = ctx.sec.unauth_status
    for op in ctx.ops:
        if not ctx.requires_auth(op):
            continue
        name = f"401 · {op.key}"
        if not _writes_ok(ctx, op):
            out.append(case(name, True, "yozuvchi operatsiya — allow_writes = false", status="skipped"))
            continue
        pv, _ = ctx.path_values(op, fallback=True)
        q = ctx.query_values(op)
        problems = []
        for label, token in (("tokensiz", None), ("yaroqsiz token", INVALID_TOKEN)):
            r = ctx.send(op, token=token, path_values=pv, query=q, body=ctx.body_for(op) if op.is_write else None)
            if r.status == 0:
                out.append(case(name, False, r.error, status="error"))
                problems = None
                break
            if r.status not in expect:
                problems.append(f"{label}: {r.status} (kutilgan {'/'.join(map(str, expect))}){body_hint(r)}")
        if problems is None:
            continue
        out.append(case(name, not problems, "; ".join(problems)))
    return out


def _rule_for(ctx, op):
    for pat, roles in ctx.sec.matrix.items():
        if openapi.matches(pat, op):
            return pat, roles
    return None, None


def probe_roles(ctx: ApiContext) -> list:
    out = []
    if not ctx.sec.matrix:
        return out
    for op in ctx.ops:
        pat, roles = _rule_for(ctx, op)
        if pat is None:
            continue
        if not _writes_ok(ctx, op):
            out.append(case(f"403 · {op.key}", True, "yozuvchi operatsiya — allow_writes = false", status="skipped"))
            continue
        pv, _ = ctx.path_values(op, fallback=True)
        q = ctx.query_values(op)
        for uname, u in ctx.sec.users.items():
            allowed = u.role in roles
            name = f"{'ruxsat' if allowed else '403'} · {op.key} · {uname} ({u.role})"
            r = ctx.send(op, user=uname, path_values=pv, query=q, body=ctx.body_for(op) if op.is_write else None)
            if r.status == 0:
                out.append(case(name, False, r.error, status="error"))
            elif _server_error(r):
                out.append(case(name, False, f"server xatosi {r.status}{body_hint(r)}"))
            elif allowed:
                ok = r.status not in (401, 403)
                out.append(case(name, ok, f"{r.status}" + ("" if ok else f" — '{pat}' bo'yicha {u.role} ga ruxsat bor")))
            else:
                ok = r.status in ctx.sec.forbidden_status
                out.append(case(name, ok, f"{r.status}" + ("" if ok else
                                f" — '{pat}' faqat {', '.join(roles)} uchun; kutilgan "
                                f"{'/'.join(map(str, ctx.sec.forbidden_status))}")))
    return out


def probe_idor(ctx: ApiContext) -> list:
    out = []
    for o in ctx.sec.ownership:
        op = openapi.find(ctx.ops, o["op"])
        base = f"IDOR · {o['op']}"
        if op is None:
            out.append(case(base, False, "operatsiya OpenAPI'da topilmadi", status="error"))
            continue
        if not _writes_ok(ctx, op):
            out.append(case(base, True, "yozuvchi operatsiya — allow_writes = false", status="skipped"))
            continue
        pv, missing = ctx.path_values(op, explicit=o["params"])
        if missing:
            out.append(case(base, False, f"params da yo'q: {', '.join(missing)}", status="error"))
            continue
        q = ctx.query_values(op, o["params"])
        owner = o["owner"]
        r = ctx.send(op, user=owner, path_values=pv, query=q)
        if r.status == 0 or not (200 <= r.status < 300):
            out.append(case(f"{base} · egasi {owner}", False,
                            f"egasi ham ocha olmadi: {r.status or r.error} — params yoki tokenni tekshiring", status="error"))
            continue
        role = ctx.sec.users[owner].role
        others = o["others"] if o["others"] is not None else [
            n for n, u in ctx.sec.users.items() if n != owner and u.role == role]
        if not others:
            out.append(case(base, False, f"tekshiradigan boshqa foydalanuvchi yo'q (rol {role}) — others ni yozing",
                            status="error"))
            continue
        for other in others:
            name = f"{base} · {other} → {owner} obyekti"
            r2 = ctx.send(op, user=other, path_values=pv, query=q)
            if r2.status == 0:
                out.append(case(name, False, r2.error, status="error"))
            elif _server_error(r2):
                out.append(case(name, False, f"server xatosi {r2.status}{body_hint(r2)}"))
            else:
                ok = r2.status in ctx.sec.idor_status
                out.append(case(name, ok, f"{r2.status}" + ("" if ok else
                                f" — boshqa foydalanuvchi obyektini oldi (kutilgan {'/'.join(map(str, ctx.sec.idor_status))})")))
    return out


def _bad_value(schema):
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), None)
    if t in ("integer", "number"):
        return "sinovchi-xato"
    if t == "boolean":
        return "sinovchi-xato"
    if schema.get("enum"):
        return "sinovchi-yoq-qiymat"
    if schema.get("format") in ("uuid", "date", "date-time"):
        return "sinovchi-xato"
    return None


def probe_invalid(ctx: ApiContext) -> list:
    out = []
    user = ctx.default_user()
    expect = ctx.sec.invalid_status
    for op in ctx.ops:
        if not _writes_ok(ctx, op):
            continue
        needs = ctx.requires_auth(op)
        if needs and not user:
            continue
        who = user if needs else None
        pv, missing = ctx.path_values(op, fallback=True)
        q = ctx.query_values(op)
        body = ctx.body_for(op) if op.is_write else None
        probes = []
        for p in op.params:
            loc, pname = p.get("in"), p.get("name")
            schema = openapi.deref(ctx.doc, p.get("schema") or {})
            bad = _bad_value(schema)
            if loc == "path" and bad is not None:
                probes.append((f"{pname}={bad}", dict(pv, **{pname: bad}), q, body,
                               expect + [404]))
            elif loc == "query" and bad is not None:
                probes.append((f"{pname}={bad}", pv, dict(q, **{pname: bad}), body, expect))
            if loc == "query" and p.get("required"):
                q2 = {k: v for k, v in q.items() if k != pname}
                probes.append((f"{pname} yo'q (majburiy)", pv, q2, body, expect))
        if op.is_write and op.body_schema is not None:
            sch = openapi.deref(ctx.doc, op.body_schema)
            if sch.get("required"):
                probes.append(("bo'sh JSON {}", pv, q, b"{}", expect))
            probes.append(("buzuq JSON", pv, q, b"{", expect))
        for label, pvals, qv, b, ok_codes in probes:
            name = f"400 · {op.key} · {label}"
            r = ctx.send(op, user=who, path_values=pvals, query=qv, body=b)
            if r.status == 0:
                out.append(case(name, False, r.error, status="error"))
            elif _server_error(r):
                out.append(case(name, False, f"server xatosi {r.status} — noto'g'ri kirish 4xx bilan rad etilishi kerak"
                                             f"{body_hint(r)}"))
            else:
                ok = r.status in ok_codes
                out.append(case(name, ok, f"{r.status}" + ("" if ok else f" (kutilgan {'/'.join(map(str, ok_codes))})")))
    return out


def probe_rate_limit(ctx: ApiContext) -> list:
    out = []
    for rl in ctx.sec.rate_limit:
        name = f"rate limit · {rl['op']} · {rl['limit']}+1"
        method, path = rl["op"].split(None, 1)
        op = openapi.find(ctx.ops, rl["op"])
        for k, v in rl["params"].items():
            path = path.replace("{" + k + "}", quote(v, safe=""))
        if "{" in path:
            out.append(case(name, False, f"yo'l parametri qiymati yo'q: {path}", status="error"))
            continue
        url = ctx.api.base_url + path
        body = rl["body"].encode() if rl["body"] is not None else (ctx.body_for(op) if op and op.is_write else None)
        got, last, n = False, None, 0
        for n in range(1, rl["limit"] + 2):
            r = ctx.send(method, raw_url=url, user=rl["user"], body=body)
            last = r
            if r.status == 0:
                break
            if r.status == 429:
                got = True
                break
            if _server_error(r):
                break
        if last is not None and last.status == 0:
            out.append(case(name, False, last.error, status="error"))
        elif got:
            out.append(case(name, True, f"{n}-so'rovda 429"))
        elif last is not None and _server_error(last):
            out.append(case(name, False, f"{n}-so'rovda server xatosi {last.status}{body_hint(last)}"))
        else:
            out.append(case(name, False, f"{rl['limit'] + 1} ta so'rovda 429 yo'q (oxirgisi {last.status if last else '-'})"))
    return out


def run(ctx: ApiContext) -> tuple:
    if ctx.sec is None:
        return [], "[security] bo'limi yo'q"
    cases = probe_unauth(ctx) + probe_roles(ctx) + probe_idor(ctx) + probe_invalid(ctx) + probe_rate_limit(ctx) + tokens(ctx)
    notes = []
    if not ctx.security_declared:
        notes.append("OpenAPI'da security e'lon qilinmagan — public ro'yxatidan tashqari hammasi himoyalangan deb olindi")
    if not ctx.sec.ownership:
        notes.append("IDOR tekshirilmadi: [[security.ownership]] yo'q")
    if not ctx.sec.matrix:
        notes.append("rol matritsasi yo'q: [security.matrix]")
    if not ctx.sec.rate_limit:
        notes.append("rate limit tekshirilmadi: [[security.rate_limit]] yo'q")
    notes.append(f"so'rovlar: {ctx.requests}")
    return cases, "; ".join(notes)
