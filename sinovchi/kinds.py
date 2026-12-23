"""Test turlari ro'yxati. ID barqaror — natija fayllari va adapterlar shu ID'ga tayanadi."""

KINDS = {
    "be.unit": {"area": "backend", "title": "Backend: unit"},
    "be.integration": {"area": "backend", "title": "Backend: integratsion"},
    "be.api": {"area": "backend", "title": "Backend: API / contract"},
    "be.security": {"area": "backend", "title": "Backend: xavfsizlik"},
    "be.load": {"area": "backend", "title": "Backend: yuklama"},
    "be.static": {"area": "backend", "title": "Backend: statik tahlil"},
    "mob.unit": {"area": "mobile", "title": "Mobile: unit"},
    "mob.widget": {"area": "mobile", "title": "Mobile: widget"},
    "mob.contract": {"area": "mobile", "title": "Mobile: contract"},
    "mob.golden": {"area": "mobile", "title": "Mobile: golden"},
    "mob.e2e": {"area": "mobile", "title": "Mobile: E2E"},
    "mob.i18n": {"area": "mobile", "title": "Mobile: ko'p tillilik"},
    "mob.static": {"area": "mobile", "title": "Mobile: statik tahlil"},
    "app.audit": {"area": "app", "title": "Ilova: audit (apk/aab/ipa)"},
    "web.unit": {"area": "web", "title": "Web: unit"},
    "web.static": {"area": "web", "title": "Web: statik tahlil"},
    "web.e2e": {"area": "web", "title": "Web: brauzer E2E"},
    "acceptance": {"area": "common", "title": "Qabul ssenariylari (AC)"},
    "regression": {"area": "common", "title": "Regressiya"},
    "manual": {"area": "common", "title": "Qo'lda QA"},
}


def base(kid: str) -> str:
    """Konfiguratsiya kaliti → tur ID: «be.unit:api» → «be.unit» (bir tur bir nechta repo'da)."""
    return kid.split(":", 1)[0]


def all_kinds() -> dict:
    """Ichki turlar + plaginlar e'lon qilgan turlar (`[kinds_catalog]`)."""
    from .plugins import registry
    return {**KINDS, **registry().kinds()}


def title(kind: str) -> str:
    return all_kinds().get(base(kind), {}).get("title", kind)
