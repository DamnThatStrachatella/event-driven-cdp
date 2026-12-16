import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from crm_core.demo import NOW, populate, run_operations
from crm_core.pipeline import Pipeline, Scope


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.pipeline = Pipeline()
        self.addCleanup(self.pipeline.close)
        self.scope = Scope("tenant", "alpha")
        self.other = Scope("tenant", "beta")
        self.pipeline.link(self.scope, "install", "user")
        self.pipeline.set_consent(self.scope, "user", True)

    def signup(self, scope=None, **changes):
        event = dict(id="signup", kind="signup", installation="install", at=100)
        return self.pipeline.ingest(scope or self.scope, {**event, **changes})

    def click(self, **changes):
        event = dict(
            id="click",
            kind="click",
            installation="install",
            at=200,
            channel="push",
            campaign="welcome",
        )
        return self.pipeline.ingest(self.scope, {**event, **changes})

    def purchase(self, **changes):
        event = dict(
            id="sale",
            kind="purchase",
            installation="install",
            at=300,
            order="order",
            amount_minor=3900,
            currency="USD",
        )
        return self.pipeline.ingest(self.scope, {**event, **changes})

    def test_scopes_are_nonempty_and_bounded(self):
        for tenant, app in (("", "alpha"), ("tenant", ""), ("x" * 161, "alpha")):
            with self.subTest(tenant=tenant, app=app), self.assertRaises(ValueError):
                Scope(tenant, app)

    def test_event_replay_and_conflicting_reuse(self):
        self.assertEqual(self.signup(), "accepted")
        self.assertEqual(self.signup(), "duplicate_event")
        with self.assertRaises(ValueError):
            self.signup(at=101)
        self.assertEqual(len(self.pipeline.events(self.scope)), 1)

    def test_business_order_deduplicates_distinct_source_events(self):
        self.purchase()
        self.assertEqual(self.purchase(id="retry"), "duplicate_order")
        self.assertEqual(len(self.pipeline.events(self.scope)), 1)
        self.assertEqual(self.pipeline.revenue(self.scope, 500)["USD"]["total_minor"], 3900)

    def test_duplicate_order_still_reserves_source_event_identity(self):
        self.purchase()
        self.assertEqual(self.purchase(id="retry"), "duplicate_order")
        self.assertEqual(self.purchase(id="retry"), "duplicate_event")
        with self.assertRaises(ValueError):
            self.purchase(id="retry", order="different-order")
        self.assertEqual(len(self.pipeline.events(self.scope)), 1)

    def test_conflicting_order_rolls_back(self):
        self.purchase()
        with self.assertRaises(ValueError):
            self.purchase(id="other", amount_minor=4000)
        self.assertEqual(len(self.pipeline.events(self.scope)), 1)

    def test_same_identifiers_are_isolated_by_app_and_tenant(self):
        self.signup()
        self.signup(self.other)
        third = Scope("another", "alpha")
        self.signup(third)
        self.assertEqual(len(self.pipeline.events(self.scope)), 1)
        self.assertEqual(len(self.pipeline.events(self.other)), 1)
        self.assertEqual(len(self.pipeline.events(third)), 1)
        self.assertIsNone(self.pipeline.identify(self.other, "install"))
        self.assertFalse(self.pipeline.permitted(self.other, "user"))

    def test_identity_collision_requires_review(self):
        self.pipeline.link(self.scope, "install", "user")
        with self.assertRaises(ValueError):
            self.pipeline.link(self.scope, "install", "other-user")
        self.assertEqual(self.pipeline.identify(self.scope, "install"), "user")

    def test_late_identity_resolves_old_events_without_reingestion(self):
        self.click(installation="late")
        self.purchase(installation="late")
        before = self.pipeline.attribution(self.scope, 500)[0]
        self.assertEqual(before["reason"], "unresolved_identity")
        self.pipeline.link(self.scope, "late", "late-user")
        after = self.pipeline.attribution(self.scope, 500)[0]
        self.assertTrue(after["attributed"])
        self.assertEqual(len(self.pipeline.events(self.scope)), 2)

    def test_multiple_installations_join_to_same_user(self):
        self.pipeline.link(self.scope, "second-install", "user")
        self.click()
        self.purchase(installation="second-install")
        self.assertTrue(self.pipeline.attribution(self.scope, 500)[0]["attributed"])

    def test_consent_defaults_off_and_must_be_boolean(self):
        self.signup()
        self.pipeline.set_consent(self.scope, "user", False)
        self.assertEqual(self.pipeline.enqueue(self.scope, "welcome", 500), 0)
        self.assertFalse(self.pipeline.permitted(self.scope, "unknown"))
        with self.assertRaises(ValueError):
            self.pipeline.set_consent(self.scope, "user", "yes")

    def test_no_signup_or_unresolved_identity_does_not_enqueue(self):
        self.assertEqual(self.pipeline.enqueue(self.scope, "welcome", 500), 0)
        self.signup(installation="unknown")
        self.assertEqual(self.pipeline.enqueue(self.scope, "welcome", 500), 0)

    def test_campaign_enqueue_and_dispatch_replays_are_idempotent(self):
        self.signup()
        self.assertEqual(self.pipeline.enqueue(self.scope, "welcome", 500), 1)
        self.assertEqual(self.pipeline.enqueue(self.scope, "welcome", 500), 0)
        sent = self.pipeline.dispatch(self.scope, "welcome", 500)
        self.assertEqual(sent[0]["state"], "simulated_sent")
        self.assertEqual(sent, self.pipeline.dispatch(self.scope, "welcome", 600))
        self.assertEqual(self.pipeline.enqueue(self.scope, "welcome", 600), 0)
        self.assertEqual(len(self.pipeline.intents(self.scope, "welcome")), 1)

    def test_consent_revocation_after_queue_suppresses_send(self):
        self.signup()
        self.pipeline.enqueue(self.scope, "welcome", 500)
        self.pipeline.set_consent(self.scope, "user", False)
        result = self.pipeline.dispatch(self.scope, "welcome", 600)
        self.assertEqual(result[0]["state"], "suppressed")

    def test_purchase_after_queue_suppresses_send(self):
        self.signup()
        self.pipeline.enqueue(self.scope, "welcome", 200)
        self.purchase()
        self.assertEqual(
            self.pipeline.dispatch(self.scope, "welcome", 500)[0]["state"], "suppressed"
        )

    def test_purchase_before_queue_excludes_user(self):
        self.signup()
        self.purchase()
        self.assertEqual(self.pipeline.enqueue(self.scope, "welcome", 500), 0)

    def test_future_purchase_does_not_change_earlier_segment(self):
        self.signup()
        self.purchase(at=1000)
        self.assertEqual(self.pipeline.enqueue(self.scope, "welcome", 500), 1)
        self.assertEqual(
            self.pipeline.dispatch(self.scope, "welcome", 500)[0]["state"], "simulated_sent"
        )

    def test_dispatch_cannot_drain_another_app_queue(self):
        self.signup()
        self.pipeline.enqueue(self.scope, "welcome", 500)
        self.assertEqual(self.pipeline.dispatch(self.other, "welcome", 500), [])
        self.assertEqual(self.pipeline.intents(self.scope, "welcome")[0]["state"], "queued")

    def test_latest_click_uses_event_time_not_arrival_order(self):
        self.click(id="newer", at=250, channel="push")
        self.click(id="older", at=200, channel="email")
        self.purchase()
        result = self.pipeline.attribution(self.scope, 500)[0]
        self.assertEqual(result["considered_click"], "newer")
        self.assertEqual(result["channel"], "push")

    def test_tied_clicks_have_documented_source_id_tiebreak(self):
        self.click(id="z", channel="email")
        self.click(id="a", channel="push")
        self.purchase()
        self.assertEqual(self.pipeline.attribution(self.scope, 500)[0]["considered_click"], "z")

    def test_push_window_boundary_and_no_fallback_to_older_email(self):
        self.click(id="email", at=100, channel="email")
        self.click(id="push", at=200)
        self.purchase(at=200 + 86400)
        self.assertTrue(self.pipeline.attribution(self.scope, 100000)[0]["attributed"])
        self.purchase(id="later", order="later", at=201 + 86400)
        later = self.pipeline.attribution(self.scope, 100000)[1]
        self.assertFalse(later["attributed"])
        self.assertEqual(later["considered_click"], "push")
        self.assertEqual(later["reason"], "outside_window")

    def test_email_window_is_72_hours(self):
        self.click(channel="email")
        self.purchase(at=200 + 72 * 3600)
        self.assertTrue(self.pipeline.attribution(self.scope, 300000)[0]["attributed"])

    def test_later_click_and_future_sale_are_not_attributed_early(self):
        self.click(at=400)
        self.purchase()
        self.assertEqual(self.pipeline.attribution(self.scope, 500)[0]["reason"], "no_prior_click")
        self.assertEqual(self.pipeline.attribution(self.scope, 250), [])

    def test_app_and_tenant_clicks_never_cross_attribute(self):
        self.click()
        for scope in (self.other, Scope("other", "alpha")):
            self.pipeline.link(scope, "install", "user")
            self.pipeline.ingest(
                scope,
                dict(
                    id="sale",
                    kind="purchase",
                    installation="install",
                    at=300,
                    order="order",
                    amount_minor=100,
                    currency="USD",
                ),
            )
            self.assertEqual(self.pipeline.attribution(scope, 500)[0]["reason"], "no_prior_click")

    def test_currency_totals_use_integer_minor_units_separately(self):
        self.click()
        self.purchase(amount_minor=101)
        self.purchase(id="eur", order="eur", amount_minor=202, currency="EUR")
        totals = self.pipeline.revenue(self.scope, 500)
        self.assertEqual(
            totals,
            {
                "USD": {"total_minor": 101, "attributed_minor": 101},
                "EUR": {"total_minor": 202, "attributed_minor": 202},
            },
        )

    def test_reattribution_is_a_current_projection_not_historical_snapshot(self):
        self.purchase()
        self.assertFalse(self.pipeline.attribution(self.scope, 500)[0]["attributed"])
        self.click()  # A late-arriving prior click changes a recomputed report.
        self.assertTrue(self.pipeline.attribution(self.scope, 500)[0]["attributed"])

    def test_invalid_events_leave_store_unchanged(self):
        event = dict(
            id="sale",
            kind="purchase",
            installation="install",
            at=300,
            order="order",
            amount_minor=100,
            currency="USD",
        )
        changes = [
            {"amount_minor": True},
            {"amount_minor": 1.5},
            {"amount_minor": -1},
            {"at": True},
            {"at": -1},
            {"at": 4102444801},
            {"currency": "INVALID"},
            {"extra": "field"},
            {"installation": ""},
            {"kind": []},
        ]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.pipeline.ingest(self.scope, {**event, **change})
        self.assertEqual(self.pipeline.events(self.scope), [])

    def test_sql_metacharacters_are_data_not_queries(self):
        self.signup(id="x'; DROP TABLE events; --")
        self.assertEqual(len(self.pipeline.events(self.scope)), 1)

    def test_persistence_survives_reopen(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "crm.db"
            first = Pipeline(path)
            first.link(self.scope, "install", "user")
            first.ingest(self.scope, dict(id="s", kind="signup", installation="install", at=100))
            first.close()
            second = Pipeline(path)
            try:
                self.assertEqual(len(second.events(self.scope)), 1)
                self.assertEqual(second.identify(self.scope, "install"), "user")
            finally:
                second.close()

    def test_all_demo_scenarios_run_without_network(self):
        output = io.StringIO()
        with (
            patch("socket.socket", side_effect=AssertionError("network denied")),
            contextlib.redirect_stdout(output),
        ):
            populate(self.pipeline)
            run_operations()
        rows = [json.loads(line) for line in output.getvalue().splitlines()]
        emitted = {r["event"]: r["data"] for r in rows}
        self.assertEqual(emitted["alpha_dispatch"][0]["state"], "suppressed")
        self.assertEqual(emitted["beta_dispatch"][0]["state"], "simulated_sent")
        self.assertEqual(emitted["synthetic_revenue_minor_units"]["USD"]["attributed_minor"], 3900)
        self.assertEqual(emitted["beta_stale_evidence"]["state"], "stale")
        self.assertFalse(emitted["repair_from_chat"]["can_repair"])
        self.assertGreater(NOW, 0)
