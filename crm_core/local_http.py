"""Small loopback-only transport for one shared synthetic demo session."""

import hmac
import json
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer


class LocalServer(HTTPServer):
    def __init__(self, address, session_factory, web_root):
        if address[0] != "127.0.0.1":
            raise ValueError("this demo only binds to IPv4 loopback")
        super().__init__(address, Handler)
        self.origin = "http://127.0.0.1:" + str(self.server_port)
        self.token = secrets.token_urlsafe(32)
        self.web_root = web_root
        self.session = session_factory()

    def server_close(self):
        super().server_close()
        if hasattr(self, "session"):
            self.session.close()


class Handler(BaseHTTPRequestHandler):
    server_version = "CRMReference/1.0"

    def log_message(self, *_):
        pass

    def send(self, code, body, content_type="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def trusted_host(self):
        return self.headers.get_all("Host") == [self.server.origin.removeprefix("http://")]

    def authorized(self):
        token = self.headers.get("X-Demo-Token", "")
        return hmac.compare_digest(token.encode("utf-8"), self.server.token.encode("ascii"))

    def reject(self, code, error):
        # Drain only a bounded, unambiguous body so Windows can receive the
        # rejection before close. Never parse rejected data or call a session.
        self.close_connection = True
        lengths = self.headers.get_all("Content-Length", [])
        if not self.headers.get("Transfer-Encoding") and len(lengths) == 1:
            try:
                length = int(lengths[0])
                if 0 < length <= 65536:
                    self.rfile.read(length)
            except (ValueError, OSError):
                pass
        self.send(code, dict(error=error))

    def do_GET(self):
        if not self.trusted_host():
            self.send(403, dict(error="untrusted host"))
            return
        if self.path in ("/api/state", "/api/journey/state"):
            if not self.authorized():
                self.send(403, dict(error="local session token required"))
            else:
                session = (
                    self.server.session.journey
                    if self.path == "/api/journey/state"
                    else self.server.session
                )
                self.send(200, session.snapshot())
            return
        files = {
            "/": ("journey.html", "text/html; charset=utf-8"),
            "/event-lab": ("index.html", "text/html; charset=utf-8"),
            "/journey.js": ("journey.js", "text/javascript; charset=utf-8"),
            "/journey.css": ("journey.css", "text/css; charset=utf-8"),
            "/app.js": ("app.js", "text/javascript; charset=utf-8"),
            "/style.css": ("style.css", "text/css; charset=utf-8"),
        }
        if self.path not in files:
            self.send(404, dict(error="not found"))
            return
        name, content_type = files[self.path]
        body = (self.server.web_root / name).read_bytes()
        if name in ("index.html", "journey.html"):
            body = body.replace(b"__DEMO_TOKEN__", self.server.token.encode("ascii"))
        self.send(200, body, content_type)

    def do_POST(self):
        self.connection.settimeout(3)
        if (
            not self.trusted_host()
            or not self.authorized()
            or self.headers.get("Origin") != self.server.origin
            or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
        ):
            self.reject(403, "same-origin local session required")
            return
        if self.path not in ("/api/action", "/api/journey/action"):
            self.reject(404, "not found")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if (
            self.headers.get("Transfer-Encoding")
            or len(lengths) != 1
            or self.headers.get("Content-Type") != "application/json"
        ):
            self.reject(400, "expected bounded JSON request")
            return
        try:
            length = int(lengths[0])
            if not 0 < length <= 2048:
                self.reject(400, "request body must be 1..2048 bytes")
                return
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("incomplete request")
            data = json.loads(raw)
            if not isinstance(data, dict) or set(data) - {"action", "scenario", "app"}:
                raise ValueError("expected action and optional scenario/app")
            if "action" not in data or any(not isinstance(value, str) for value in data.values()):
                raise ValueError("action, scenario and app must be strings")
            session = (
                self.server.session.journey
                if self.path == "/api/journey/action"
                else self.server.session
            )
            result = session.action(data)
        except (ValueError, KeyError, TimeoutError) as exc:
            self.send(400, dict(error=str(exc)))
            return
        self.send(200, result)
