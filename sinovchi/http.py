"""Kichik HTTP mijoz: faqat ruxsat etilgan host'larga, yo'naltirishlarga ergashmaydi, javobni cheklangan hajmda o'qiydi."""
import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import urlsplit

BODY_LIMIT = 2 * 1024 * 1024


class HostNotAllowed(Exception):
    pass


@dataclass
class Response:
    status: int
    headers: dict
    body: bytes
    error: str = ""
    cookies: list = field(default_factory=list)       # har Set-Cookie alohida (headers da faqat oxirgisi)

    def json(self):
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None

    @property
    def is_json(self) -> bool:
        return "json" in (self.headers.get("content-type") or "").lower()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def check_host(url: str, allowed) -> None:
    host = (urlsplit(url).hostname or "").lower()
    ok = any(host == h.lower() or (h.startswith("*.") and host.endswith(h[1:].lower())) for h in allowed)
    if not ok:
        raise HostNotAllowed(f"host '{host}' ruxsat ro'yxatida yo'q ([safety] allowed_hosts)")


def request(method: str, url: str, allowed, headers=None, body: bytes | None = None, timeout=10) -> Response:
    check_host(url, allowed)
    h = {"Accept": "application/json", "User-Agent": "sinovchi"}
    h.update(headers or {})
    if body is not None and "Content-Type" not in h:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            return Response(r.status, {k.lower(): v for k, v in r.headers.items()}, r.read(BODY_LIMIT),
                            cookies=r.headers.get_all("Set-Cookie") or [])
    except urllib.error.HTTPError as e:
        try:
            data = e.read(BODY_LIMIT)
        except OSError:
            data = b""
        finally:
            e.close()
        return Response(e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, data,
                        cookies=(e.headers.get_all("Set-Cookie") or []) if e.headers else [])
    except (urllib.error.URLError, OSError, ValueError) as e:
        reason = getattr(e, "reason", e)
        return Response(0, {}, b"", error=f"ulanib bo'lmadi: {reason}")
