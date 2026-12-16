import json
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from crm_core.dashboard import DemoServer
from crm_core.journey import JourneySession
from crm_core.pipeline import Scope


class JourneyTests(unittest.TestCase):
    def setUp(self):
        self.demo = JourneySession()
        self.addCleanup(self.demo.close)

    def act(self, action, app="alpha"):
        return self.demo.action(dict(action=action, app=app))["apps"][app]

    def queued(self, scenario="conversion", app="alpha"):
        self.demo.action(dict(action="reset", scenario=scenario))
        for action in ("capture", "resolve", "queue"):
            result = self.act(action, app)
        return result

    def test_identity_is_resolved_after_capture_without_reingestion(self):
        state = self.act("capture")
        self.assertIsNone(state["user"])
        self.assertEqual(len(state["events"]), 1)
        state = self.act("resolve")
        self.assertEqual(state["user"], "user-1")
        self.assertEqual(len(state["events"]), 1)
        self.assertEqual(self.demo.snapshot()["apps"]["beta"]["events"], [])

    def test_full_journey_attributes_same_campaign_and_event_time(self):
        queued = self.queued()
        self.assertEqual(queued["sent"], 0)
        self.assertEqual(len(queued["intents"]), 1)
        for action in ("dispatch", "click", "buy"):
            result = self.act(action)
        self.assertEqual((result["phase"], result["sent"]), ("complete", 1))
        self.assertEqual(result["revenue"]["USD"], dict(total_minor=3900, attributed_minor=3900))
        self.assertEqual(result["attribution"][0]["campaign"], "welcome-flow")
        sent_at = json.loads(result["intents"][0]["receipt"])["at"]
        click_at = next(e["at"] for e in result["events"] if e["kind"] == "click")
        self.assertLess(sent_at, click_at)

    def test_source_and_order_replay_do_not_inflate_sends_or_revenue(self):
        self.queued()
        for action in ("dispatch", "click", "buy"):
            before = self.act(action)
        after = self.act("replay")
        for key in ("events", "intents", "revenue", "sent", "counts"):
            self.assertEqual(after[key], before[key])
        self.assertEqual(after["source_receipts"], 4)
        self.assertIn(
            "duplicate_event, duplicate_event, duplicate_order", after["history"][-1]["detail"]
        )
        self.assertFalse(after["controls"]["replay"])

    def test_purchase_guard_has_no_false_click_attribution(self):
        self.queued("purchase")
        self.act("change")
        result = self.act("dispatch")
        self.assertEqual((result["phase"], result["sent"]), ("suppressed", 0))
        self.assertEqual(result["attribution"][0]["reason"], "no_prior_click")
        self.assertEqual(result["revenue"]["USD"]["attributed_minor"], 0)
        self.assertEqual(self.act("replay")["sent"], 0)

    def test_consent_guard_is_checked_again_at_dispatch(self):
        self.queued("consent")
        self.act("change")
        result = self.act("dispatch")
        self.assertFalse(result["consent"])
        self.assertEqual((result["sent"], result["suppressed"]), (0, 1))
        self.assertEqual(result["revenue"], {})
        self.assertEqual(self.act("replay")["sent"], 0)

    def test_same_ids_can_complete_independently_in_other_app(self):
        self.queued()
        for action in ("dispatch", "click", "buy"):
            self.act(action)
        for action in ("capture", "resolve", "queue", "dispatch", "click", "buy"):
            self.act(action, "beta")
        result = self.demo.snapshot()
        for app in ("alpha", "beta"):
            self.assertEqual(result["apps"][app]["sent"], 1)
            self.assertEqual(result["apps"][app]["revenue"]["USD"]["attributed_minor"], 3900)

    def test_invalid_scope_transition_or_reset_cannot_mutate_state(self):
        before = self.demo.snapshot()
        for request in (
            {"action": "capture"},
            {"action": "capture", "app": "unknown"},
            {"action": "buy", "app": "alpha"},
            {"action": "reset", "scenario": "unknown"},
            {"action": "capture", "app": "alpha", "scenario": "conversion"},
        ):
            with self.subTest(request=request), self.assertRaises((ValueError, KeyError)):
                self.demo.action(request)
        self.assertEqual(self.demo.snapshot(), before)

    def test_pipeline_rechecks_consent_even_without_ui_change_step(self):
        self.queued()
        with self.demo.opened() as pipeline:
            pipeline.set_consent(Scope("demo", "alpha"), "user-1", False)
        self.assertEqual(self.act("dispatch")["sent"], 0)


class JourneyHttpTests(unittest.TestCase):
    def setUp(self):
        self.server = DemoServer(("127.0.0.1", 0))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.thread.join(timeout=3)
        self.server.server_close()

    def request(self, route, payload=None, **headers):
        headers = {"X-Demo-Token": self.server.token, **headers}
        if payload is not None:
            headers.setdefault("Origin", self.server.origin)
            headers["Content-Type"] = "application/json"
        return urlopen(
            Request(
                self.server.origin + route,
                data=json.dumps(payload).encode() if payload is not None else None,
                headers=headers,
            ),
            timeout=5,
        )

    def test_assets_and_original_lab_remain_available(self):
        for route in ("/", "/journey.js", "/journey.css", "/event-lab"):
            with self.subTest(route=route), self.request(route) as response:
                self.assertEqual(response.status, 200)
                if route in ("/", "/event-lab"):
                    self.assertIn(self.server.token, response.read().decode())

    def test_scoped_http_journey_is_separate_from_original_lab(self):
        for action in ("capture", "resolve", "queue", "dispatch", "click", "buy", "replay"):
            with self.request("/api/journey/action", dict(action=action, app="alpha")) as response:
                state = json.load(response)
        self.assertEqual(state["apps"]["alpha"]["sent"], 1)
        self.assertEqual(self.server.session.snapshot()["apps"]["alpha"]["sent"], 0)

    def test_token_origin_and_explicit_scope_are_required(self):
        for route, payload, headers, code in (
            ("/api/journey/state", None, {"X-Demo-Token": "wrong"}, 403),
            (
                "/api/journey/action",
                {"action": "capture", "app": "alpha"},
                {"Origin": "http://evil.test"},
                403,
            ),
            ("/api/journey/action", {"action": "capture"}, {}, 400),
        ):
            with self.subTest(route=route), self.assertRaises(HTTPError) as error:
                self.request(route, payload, **headers)
            self.assertEqual(error.exception.code, code)
            error.exception.close()
        self.assertEqual(self.server.session.journey.snapshot()["apps"]["alpha"]["phase"], "ready")
