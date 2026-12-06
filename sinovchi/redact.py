"""Shaxsiy ma'lumot va sirlarni niqoblash. Har log, xabar va hisobot matni shu orqali o'tadi.

Naqshlar O'zbekiston uchun: PINFL (14 raqam), pasport seriyasi (2 lotin harfi + 7 raqam), telefon (+998 …),
bank kartasi (13–19 raqam, Luhn'dan o'tadigan), JWT va Bearer tokenlar, elektron pochta.
"""
import re

MASK = "‹yashirildi:{}›"

_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}")
_BEARER = re.compile(r"(?i)\b(bearer|token|authorization)(\s*[:=]\s*|\s+)(?!‹)([A-Za-z0-9._~+/=-]{12,})")
_SECRET_KV = re.compile(r"(?i)\b(password|passwd|secret|api[_-]?key|access[_-]?key)(\s*[:=]\s*)(?!‹)(\S{4,})")
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE = re.compile(r"(?<![\d+])(?:\+?998)[\s-]?\(?\d{2}\)?[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}(?!\d)")
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_PINFL = re.compile(r"(?<!\d)\d{14}(?!\d)")
_PASSPORT = re.compile(r"\b[A-Z]{2}\d{7}\b")


def luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = ord(ch) - 48
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def _card(m):
    digits = re.sub(r"\D", "", m.group(0))
    if 13 <= len(digits) <= 19 and len(set(digits)) > 1 and luhn_ok(digits):
        return MASK.format("karta")
    return m.group(0)


def redact(text: str) -> str:
    if not text:
        return text
    text = _JWT.sub(MASK.format("token"), text)
    text = _BEARER.sub(lambda m: m.group(1) + m.group(2) + MASK.format("token"), text)
    text = _SECRET_KV.sub(lambda m: m.group(1) + m.group(2) + MASK.format("sir"), text)
    text = _EMAIL.sub(MASK.format("pochta"), text)
    text = _PHONE.sub(MASK.format("telefon"), text)
    text = _CARD.sub(_card, text)
    text = _PINFL.sub(MASK.format("pinfl"), text)
    text = _PASSPORT.sub(MASK.format("pasport"), text)
    return text


def findings(text: str) -> list:
    """Topilgan turlar ro'yxati (qiymatsiz) — skaner uchun."""
    out = []
    masked = redact(text)
    for kind in ("token", "sir", "pochta", "telefon", "karta", "pinfl", "pasport"):
        if MASK.format(kind) in masked and MASK.format(kind) not in text:
            out.append(kind)
    return out
