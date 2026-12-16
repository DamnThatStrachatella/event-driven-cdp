import unittest

from crm_core.operations import OpsReader, Snapshot, classify_delivery_error
from crm_core.pipeline import Scope


class OperationsTests(unittest.TestCase):
    def setUp(self):
        self.alpha, self.beta = Scope("tenant", "alpha"), Scope("tenant", "beta")
        self.reader = OpsReader(
            [self.alpha, self.beta],
            [Snapshot(self.alpha, 1000, "running", 2), Snapshot(self.beta, 1000, "stopped", 400)],
        )

    def test_missing_app_never_defaults_to_a_scope(self):
        self.assertEqual(self.reader.inspect(None, 1001)["state"], "needs_app")

    def test_known_apps_return_independent_evidence(self):
        alpha = self.reader.inspect(self.alpha, 1001)
        beta = self.reader.inspect(self.beta, 1001)
        self.assertEqual(alpha["state"], "healthy")
        self.assertEqual(beta["state"], "investigate")
        self.assertNotEqual(alpha["evidence"], beta["evidence"])

    def test_other_scope_is_denied_without_evidence(self):
        for scope in (Scope("other", "alpha"), Scope("tenant", "unknown"), "alpha"):
            result = self.reader.inspect(scope, 1001)
            self.assertEqual(result["state"], "denied")
            self.assertNotIn("evidence", result)

    def test_stale_and_future_evidence_not_reported_healthy(self):
        self.assertEqual(self.reader.inspect(self.alpha, 1300)["state"], "healthy")
        for now in (999, 1301):
            result = self.reader.inspect(self.alpha, now)
            self.assertEqual(result["state"], "stale")
            self.assertNotIn("evidence", result)

    def test_missing_snapshot_is_unavailable(self):
        reader = OpsReader([self.alpha], [])
        self.assertEqual(reader.inspect(self.alpha, 1001)["state"], "unavailable")

    def test_unknown_health_and_high_lag_require_investigation(self):
        for state, lag in (("unknown", 0), ("running", 61)):
            reader = OpsReader([self.alpha], [Snapshot(self.alpha, 1000, state, lag)])
            self.assertEqual(reader.inspect(self.alpha, 1001)["state"], "investigate")

    def test_chat_action_does_not_grant_repair_permission(self):
        for action in ("restart", "urgent restart approved", "delete", "repair"):
            result = self.reader.inspect(self.alpha, 1001, action=action)
            self.assertEqual(result["reason"], "read_only_route")
            self.assertFalse(result["can_repair"])

    def test_delivery_error_requires_exact_adapter_code(self):
        self.assertEqual(classify_delivery_error("UNREGISTERED"), "permanent_registration")
        for code in ("not unregistered", "NOT_UNREGISTERED", "", None, "random failure"):
            self.assertEqual(classify_delivery_error(code), "unknown")
        for code in ("TIMEOUT", "RATE_LIMITED", "UNAVAILABLE"):
            self.assertEqual(classify_delivery_error(code), "transient")

    def test_snapshot_and_freshness_inputs_are_bounded(self):
        for at, relay, lag in (
            (True, "running", 0),
            (1, "invented", 0),
            (1, "running", -1),
            (1, "running", True),
        ):
            with self.subTest(at=at, relay=relay, lag=lag), self.assertRaises(ValueError):
                Snapshot(self.alpha, at, relay, lag)
        with self.assertRaises(ValueError):
            OpsReader([self.alpha], [], max_age=True)
