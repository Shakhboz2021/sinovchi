"""Soxta backend API (stdlib http.server) — xavfsizlik va contract tekshiruvlari uchun.

Ataylab qoldirilgan teshiklar (testlar ularni topishi kerak):
- GET /api/noauth-leak       — tokensiz ham 200 (401 teshigi)
- GET /api/admin/leak        — oddiy foydalanuvchiga ham 200 (403 teshigi)
- GET /api/applications/{id} — boshqa foydalanuvchi arizasini ham beradi (IDOR)
- GET /api/items?limit=abc   — 400 o'rniga 500
- POST /auth/login           — rate limit yo'q
- GET /api/me                — `id` sxemada integer, javobda matn (contract)
To'g'ri ishlaydiganlari: /api/health, /api/secure-applications/{id}, /api/admin/stats, /api/orders/{id}, /auth/login2, POST /api/notes.

Tokenlar va identifikatorlar — sintetik.
"""
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKENS = {"tok-alice": ("alice", "user"), "tok-bob": ("bob", "user"), "tok-admin": ("admin", "admin")}
APPS = {"a-1": "alice", "a-2": "bob"}

BEARER = [{"bearer": []}]
OPENAPI = {
    "openapi": "3.0.3",
    "info": {"title": "demo", "version": "1"},
    "security": BEARER,
    "components": {
        "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}},
        "schemas": {
            "Me": {"type": "object", "required": ["id", "name"],
                   "properties": {"id": {"type": "integer"}, "name": {"type": "string"}}},
            "App": {"type": "object", "required": ["id", "owner"],
                    "properties": {"id": {"type": "string"}, "owner": {"type": "string"},
                                   "note": {"type": "string", "nullable": True}}},
            "Note": {"type": "object", "required": ["text"], "properties": {"text": {"type": "string"}}},
        },
    },
    "paths": {
        "/api/health": {"get": {"security": [], "responses": {"200": {"description": "ok", "content": {
            "application/json": {"schema": {"type": "object", "properties": {"status": {"type": "string"}}}}}}}}},
        "/api/me": {"get": {"responses": {"200": {"description": "ok", "content": {
            "application/json": {"schema": {"$ref": "#/components/schemas/Me"}}}}, "401": {"description": "x"}}}},
        "/api/noauth-leak": {"get": {"responses": {"200": {"description": "ok"}, "401": {"description": "x"}}}},
        "/api/applications/{appId}": {"get": {
            "parameters": [{"name": "appId", "in": "path", "required": True, "schema": {"type": "string"}}],
            "responses": {"200": {"description": "ok", "content": {"application/json": {
                "schema": {"$ref": "#/components/schemas/App"}}}}, "404": {"description": "x"}}}},
        "/api/secure-applications/{appId}": {"get": {
            "parameters": [{"name": "appId", "in": "path", "required": True, "schema": {"type": "string"}}],
            "responses": {"200": {"description": "ok", "content": {"application/json": {
                "schema": {"$ref": "#/components/schemas/App"}}}}, "404": {"description": "x"}}}},
        "/api/admin/stats": {"get": {"responses": {"200": {"description": "ok"}, "403": {"description": "x"}}}},
        "/api/admin/leak": {"get": {"responses": {"200": {"description": "ok"}, "403": {"description": "x"}}}},
        "/api/items": {"get": {
            "parameters": [{"name": "limit", "in": "query", "schema": {"type": "integer"}}],
            "responses": {"200": {"description": "ok", "content": {"application/json": {
                "schema": {"type": "array", "items": {"type": "string"}}}}}, "400": {"description": "x"}}}},
        "/api/orders/{orderId}": {"get": {
            "parameters": [{"name": "orderId", "in": "path", "required": True, "schema": {"type": "integer"}}],
            "responses": {"200": {"description": "ok"}, "400": {"description": "x"}, "404": {"description": "x"}}}},
        "/api/notes": {"post": {
            "requestBody": {"required": True, "content": {"application/json": {
                "schema": {"$ref": "#/components/schemas/Note"}}}},
            "responses": {"201": {"description": "ok"}, "400": {"description": "x"}}}},
        "/auth/login": {"post": {"security": [], "requestBody": {"content": {"application/json": {"schema": {
            "type": "object", "properties": {"username": {"type": "string"}, "password": {"type": "string"}}}}}},
            "responses": {"200": {"description": "ok"}, "401": {"description": "x"}, "429": {"description": "x"}}}},
        "/auth/login2": {"post": {"security": [], "requestBody": {"content": {"application/json": {"schema": {
            "type": "object"}}}}, "responses": {"401": {"description": "x"}, "429": {"description": "x"}}}},
    },
}


class Handler(BaseHTTPRequestHandler):
    login2_count = 0
    lock = threading.Lock()

    def log_message(self, *a):
        pass

    def _send(self, code, obj=None):
        body = b"" if obj is None else json.dumps(obj).encode()
        self.send_response(code)
        if obj is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _user(self):
        h = self.headers.get("Authorization", "")
        if h.startswith("Bearer ") and h[7:] in TOKENS:
            return TOKENS[h[7:]]
        return None

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            return json.loads(raw or b"null")
        except ValueError:
            return ValueError

    def do_GET(self):
        path, _, query = self.path.partition("?")
        q = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
        if path == "/v3/api-docs":
            return self._send(200, OPENAPI)
        if path == "/api/health":
            return self._send(200, {"status": "UP"})
        if path == "/api/noauth-leak":
            return self._send(200, {"ok": True})  # teshik: tekshiruv yo'q
        u = self._user()
        if not u:
            return self._send(401, {"error": "unauthorized"})
        name, role = u
        if path == "/api/me":
            return self._send(200, {"id": "u-" + name, "name": name})  # teshik: id matn
        m = re.fullmatch(r"/api/applications/([^/]+)", path)
        if m:
            app = m.group(1)
            if app not in APPS:
                return self._send(404, {"error": "not found"})
            return self._send(200, {"id": app, "owner": APPS[app], "note": None})  # teshik: egasi tekshirilmaydi
        m = re.fullmatch(r"/api/secure-applications/([^/]+)", path)
        if m:
            app = m.group(1)
            if APPS.get(app) != name:
                return self._send(404, {"error": "not found"})
            return self._send(200, {"id": app, "owner": name, "note": "x"})
        if path == "/api/admin/stats":
            return self._send(200, {"n": 1}) if role == "admin" else self._send(403, {"error": "forbidden"})
        if path == "/api/admin/leak":
            return self._send(200, {"n": 1})  # teshik: rol tekshirilmaydi
        if path == "/api/items":
            limit = int(q.get("limit", "2"))  # teshik: noto'g'ri qiymat → 500
            return self._send(200, ["a", "b"][:limit])
        m = re.fullmatch(r"/api/orders/([^/]+)", path)
        if m:
            if not m.group(1).isdigit():
                return self._send(400, {"error": "bad id"})
            return self._send(200, {"id": int(m.group(1))}) if m.group(1) == "1" else self._send(404, {"error": "nf"})
        return self._send(404, {"error": "nf"})

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except ValueError:
            try:
                self._send(500, {"error": "internal"})
            except OSError:
                pass

    def do_POST(self):
        path = self.path.partition("?")[0]
        body = self._body()
        if path == "/auth/login":
            return self._send(401, {"error": "bad credentials"})  # teshik: limit yo'q
        if path == "/auth/login2":
            with Handler.lock:
                Handler.login2_count += 1
                n = Handler.login2_count
            return self._send(429, {"error": "too many"}) if n > 3 else self._send(401, {"error": "bad"})
        if not self._user():
            return self._send(401, {"error": "unauthorized"})
        if path == "/api/notes":
            if body is ValueError or not isinstance(body, dict) or not isinstance(body.get("text"), str):
                return self._send(400, {"error": "text required"})
            return self._send(201, {"ok": True})
        return self._send(404, {"error": "nf"})


def start():
    """(server, base_url) — fon oqimida."""
    Handler.login2_count = 0
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"
