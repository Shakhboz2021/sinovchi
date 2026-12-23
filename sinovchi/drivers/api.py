"""API / contract: har operatsiyaga namunaviy so'rov — status hujjatlanganmi, javob OpenAPI sxemasiga mosmi."""
from .. import openapi
from ..jsonschema_lite import validate
from .apictx import ApiContext, body_hint, case
from .rfc import formats


def run(ctx: ApiContext) -> tuple:
    """(cases, xabar)."""
    cases = []
    user = ctx.default_user()
    for op in ctx.ops:
        name = f"contract · {op.key}"
        if op.is_write and not ctx.api.allow_writes:
            cases.append(case(name, True, "yozuvchi operatsiya — [api] allow_writes = false", status="skipped"))
            continue
        pv, missing = ctx.path_values(op)
        if missing:
            cases.append(case(name, True, f"yo'l parametri qiymati yo'q: {', '.join(missing)} — [api.params] ga qo'shing",
                              status="skipped"))
            continue
        needs = ctx.requires_auth(op)
        if needs and not user:
            cases.append(case(name, True, "himoyalangan — [security.users] va [api] user kerak", status="skipped"))
            continue
        r = ctx.send(op, user=user if needs else None, path_values=pv, query=ctx.query_values(op),
                     body=ctx.body_for(op) if op.is_write else None)
        if r.status == 0:
            cases.append(case(name, False, r.error, status="error"))
            continue
        if r.status >= 500:
            cases.append(case(name, False, f"server xatosi {r.status}{body_hint(r)}"))
            continue
        documented, schema = openapi.response_schema(op, r.status)
        if not documented:
            cases.append(case(name, False, f"hujjatlanmagan status {r.status} (OpenAPI responses: "
                                           f"{', '.join(op.responses) or 'yo‘q'})"))
            continue
        if schema:
            data = r.json()
            if data is None and r.body:
                cases.append(case(name, False, f"{r.status}: javob JSON emas"))
                continue
            errs = validate(data, schema, root=ctx.doc) if r.body else ["javob bo'sh"]
            if errs:
                more = f" (+{len(errs) - 5})" if len(errs) > 5 else ""
                cases.append(case(name, False, f"{r.status}: javob sxemaga mos emas: " + "; ".join(errs[:5]) + more))
                continue
            formats(data, schema, ctx.doc, ctx.seen, op.key)
        cases.append(case(name, True, f"{r.status}"))
    msg = "" if ctx.ops else "OpenAPI'da operatsiya yo'q"
    return cases, msg
