import http.client
import json
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from crm_core.dashboard import DemoServer, DemoSession


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.demo = DemoSession()
        self.addCleanup(self.demo.close)

    def act(self, action, app="alpha"):
        return self.demo.action(dict(action=action, app=app))["apps"][app]

    def test_purchase_suppresses_queued_intent_and_replay_does_not_inflate_revenue(self):
        self.act("queue")
        purchased = self.act("purchase")
        self.assertEqual(purchased["state"], "queued")
        self.assertEqual(purchased["revenue"]["USD"]["attributed_minor"], 3900)
        state = self.act("dispatch")
        self.assertEqual(state["state"], "suppressed")
        self.assertEqual(state["sent"], 0)
        replay = self.act("replay")
        self.assertEqual(replay["events"], state["events"])
        self.assertEqual(replay["revenue"], state["revenue"])
        self.assertEqual(replay["intents"], state["intents"])
        self.assertEqual(replay["receipts"], 5)

    def test_other_app_is_independent_and_can_send(self):
        self.act("queue")
        self.act("purchase")
        self.act("dispatch")
        selected = self.demo.action(dict(action="select", app="beta"))
        self.assertEqual(selected["selected"], "beta")
        self.assertEqual(selected["apps"]["beta"]["state"], "ready")
        self.assertEqual(selected["apps"]["beta"]["revenue"], {})
        self.act("queue", "beta")
        sent = self.act("dispatch", "beta")
        replay = self.act("replay", "beta")
        self.assertEqual(sent["sent"], 1)
        self.assertEqual(replay["intents"], sent["intents"])
        self.assertEqual(self.demo.snapshot()["apps"]["alpha"]["sent"], 0)

    def test_revocation_is_rechecked_after_queue(self):
        self.demo.action(dict(action="reset", scenario="consent"))
        self.act("queue")
        revoked = self.act("revoke")
        self.assertFalse(revoked["consent"])
        self.assertEqual(revoked["state"], "queued")
        state = self.act("dispatch")
        self.assertEqual(state["state"], "suppressed")
        self.assertEqual(state["revenue"], {})

    def test_expired_last_push_does_not_fall_back_to_email(self):
        self.demo.action(dict(action="reset", scenario="window"))
        self.act("queue")
        state = self.act("purchase")
        result = state["attribution"][0]
        self.assertEqual(result["considered_click"], "click-newer")
        self.assertEqual(result["reason"], "outside_window")
        self.assertFalse(result["attributed"])
        self.assertEqual(state["revenue"]["USD"], dict(total_minor=3900, attributed_minor=0))

    def test_operations_show_fresh_and_stale_evidence_without_repairs(self):
        alpha = self.act("inspect")["inspection"]
        beta = self.act("inspect", "beta")["inspection"]
        self.assertEqual(alpha["state"], "healthy")
        self.assertEqual(beta["state"], "stale")
        self.assertFalse(alpha["can_repair"])
        self.assertFalse(beta["can_repair"])
        with self.assertRaises(ValueError):
            self.act("restart")

    def test_scope_and_transition_errors_do_not_mutate_state(self):
        state = self.demo.snapshot()
        for request in (
            dict(action="queue"),
            dict(action="select", app="unknown"),
            dict(action="queue", app="unknown"),
            dict(action="dispatch", app="alpha"),
            dict(action="queue", app="alpha", scenario="purchase"),
            dict(action="reset", scenario="unknown"),
        ):
            with self.subTest(request=request), self.assertRaises(ValueError):
                self.demo.action(request)
        self.assertEqual(self.demo.snapshot(), state)

    def test_reset_clears_both_apps_but_select_preserves_state(self):
        self.act("queue")
        self.act("purchase")
        self.demo.action(dict(action="select", app="beta"))
        self.assertEqual(len(self.demo.snapshot()["apps"]["alpha"]["events"]), 4)
        state = self.demo.action(dict(action="reset", scenario="consent"))
        for app in state["apps"].values():
            self.assertEqual(len(app["events"]), 1)
            self.assertEqual(app["intents"], [])
            self.assertEqual(app["revenue"], {})


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.server = DemoServer(("127.0.0.1", 0))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.thread.join(timeout=3)
        self.server.server_close()

    def request(self, route="/api/state", body=None, headers=None):
        all_headers = {"X-Demo-Token": self.server.token}
        if body is not None:
            all_headers.update({"Origin": self.server.origin, "Content-Type": "application/json"})
        all_headers.update(headers or {})
        return urlopen(
            Request(self.server.origin + route, data=body, headers=all_headers), timeout=5
        )

    def rejected(self, route, body, headers, code):
        with self.assertRaises(HTTPError) as error:
            self.request(route, body, headers)
        self.assertEqual(error.exception.code, code)
        error.exception.close()

    def test_assets_and_api_have_security_headers(self):
        for route in ("/", "/app.js", "/style.css", "/api/state"):
            with self.subTest(route=route), self.request(route) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
                self.assertIsNone(response.headers.get("Access-Control-Allow-Origin"))
                if route == "/":
                    page = response.read().decode()
                    self.assertIn(self.server.token, page)
                    self.assertNotIn("__DEMO_TOKEN__", page)

    def test_actual_purchase_flow_over_http(self):
        for action in ("queue", "purchase", "dispatch", "replay"):
            with self.request(
                "/api/action", json.dumps(dict(action=action, app="alpha")).encode()
            ) as response:
                state = json.load(response)
        self.assertEqual(state["apps"]["alpha"]["state"], "suppressed")
        self.assertEqual(state["apps"]["alpha"]["revenue"]["USD"]["total_minor"], 3900)
        self.assertEqual(state["apps"]["beta"]["state"], "ready")

    def test_token_and_host_fail_closed(self):
        for headers in ({"X-Demo-Token": ""}, {"X-Demo-Token": "é"}, {"Host": "evil.test"}):
            self.rejected("/api/state", None, headers, 403)

    def test_origin_fetch_site_and_content_type(self):
        body = b'{"action":"queue","app":"alpha"}'
        for headers in (
            {"Origin": "http://evil.test"},
            {"Sec-Fetch-Site": "cross-site"},
            {"X-Demo-Token": "wrong"},
        ):
            self.rejected("/api/action", body, headers, 403)
        self.rejected("/api/action", body, {"Content-Type": "text/plain"}, 400)
        self.assertEqual(self.server.session.snapshot()["apps"]["alpha"]["state"], "ready")

    def test_payload_types_size_and_unsupported_fields(self):
        for body in (
            b"not json",
            b"[]",
            b'{"action":[]}',
            b'{"action":"queue","app":null}',
            b'{"action":"queue","extra":1}',
            b"x" * 2049,
        ):
            self.rejected("/api/action", body, {}, 400)

    def test_traversal_and_arbitrary_files_not_served(self):
        for route in (
            "/SECURITY.md",
            "/../pyproject.toml",
            "/%2e%2e/pyproject.toml",
            "/api/state?x=1",
        ):
            self.rejected(route, None, {}, 404)

    def test_duplicate_lengths_and_transfer_encoding_rejected(self):
        for extra in (("Transfer-Encoding", "chunked"), ("Content-Length", "2")):
            conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
            try:
                conn.putrequest("POST", "/api/action")
                for name, value in (
                    ("Origin", self.server.origin),
                    ("X-Demo-Token", self.server.token),
                    ("Content-Type", "application/json"),
                    ("Content-Length", "2"),
                    extra,
                ):
                    conn.putheader(name, value)
                conn.endheaders(b"{}")
                response = conn.getresponse()
                self.assertEqual(response.status, 400)
                response.read()
            finally:
                conn.close()

    def test_api_does_not_accept_scope_defaults_or_repairs(self):
        for payload in (dict(action="queue"), dict(action="restart", app="alpha")):
            self.rejected("/api/action", json.dumps(payload).encode(), {}, 400)

    def test_non_loopback_bind_rejected(self):
        with self.assertRaises(ValueError):
            DemoServer(("0.0.0.0", 0))
