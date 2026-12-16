"""A fixed, inspectable customer journey backed by the existing SQLite pipeline."""

import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

from .demo import NOW
from .pipeline import Pipeline, Scope

SCENARIOS = {"conversion", "purchase", "consent"}
APPS = ("alpha", "beta")
CAMPAIGN = "welcome-flow"


class JourneySession:
    def __init__(self):
        self.temp = tempfile.TemporaryDirectory(prefix="crm-journey-")
        self.reset("conversion")

    @contextmanager
    def opened(self):
        pipeline = Pipeline(self.path)
        try:
            yield pipeline
        finally:
            pipeline.close()

    def reset(self, scenario):
        if scenario not in SCENARIOS:
            raise ValueError("unknown journey scenario")
        self.path = Path(self.temp.name) / (uuid.uuid4().hex + ".db")
        self.scenario, self.selected = scenario, "alpha"
        self.phase = dict.fromkeys(APPS, "ready")
        self.replayed = dict.fromkeys(APPS, False)
        self.history = {app: [] for app in APPS}
        with self.opened():
            pass

    def event(self, kind):
        common = dict(id=kind + "-1", kind=kind, installation="installation-1", at=NOW - 300)
        if kind == "click":
            common.update(at=NOW - 20, channel="push", campaign=CAMPAIGN)
        if kind == "purchase":
            common.update(at=NOW - 10, order="order-1", amount_minor=3900, currency="USD")
        return common

    def note(self, app, stage, title, detail, outcome="accepted"):
        self.history[app].append(
            dict(
                id=len(self.history[app]) + 1,
                stage=stage,
                title=title,
                detail=detail,
                outcome=outcome,
            )
        )

    def app_state(self, pipeline, app):
        scope = Scope("demo", app)
        phase = self.phase[app]
        events, intents = pipeline.events(scope), pipeline.intents(scope, CAMPAIGN)
        attribution, revenue = pipeline.attribution(scope, NOW), pipeline.revenue(scope, NOW)
        counts = {
            kind: sum(e["kind"] == kind for e in events) for kind in ("signup", "click", "purchase")
        }
        receipts = pipeline.db.execute(
            "SELECT COUNT(*) FROM ingest_receipts WHERE tenant=? AND app=?",
            (scope.tenant, scope.app),
        ).fetchone()[0]
        return dict(
            app=app,
            phase=phase,
            user=pipeline.identify(scope, "installation-1"),
            consent=pipeline.permitted(scope, "user-1"),
            events=events,
            intents=intents,
            attribution=attribution,
            revenue=revenue,
            counts=counts,
            source_receipts=receipts,
            sent=sum(r["state"] == "simulated_sent" for r in intents),
            suppressed=sum(r["state"] == "suppressed" for r in intents),
            history=list(self.history[app]),
            controls=dict(
                capture=phase == "ready",
                resolve=phase == "captured",
                queue=phase == "resolved",
                change=phase == "queued" and self.scenario != "conversion",
                dispatch=(phase == "queued" and self.scenario == "conversion")
                or phase == "changed",
                click=phase == "sent",
                buy=phase == "clicked",
                replay=phase in ("complete", "suppressed") and not self.replayed[app],
            ),
        )

    def snapshot(self):
        with self.opened() as pipeline:
            apps = {app: self.app_state(pipeline, app) for app in APPS}
        return dict(
            scenario=self.scenario,
            selected=self.selected,
            campaign=CAMPAIGN,
            apps=apps,
            mode="synthetic events; simulated sends; actual scoped pipeline and attribution",
        )

    def action(self, request):
        action = request["action"]
        if action == "reset":
            if set(request) - {"action", "scenario"}:
                raise ValueError("reset accepts only scenario")
            self.reset(request.get("scenario", self.scenario))
            return self.snapshot()
        if set(request) != {"action", "app"} or request["app"] not in APPS:
            raise ValueError("explicit known app required")
        app = request["app"]
        if action == "select":
            self.selected = app
            return self.snapshot()
        if not self.snapshot()["apps"][app]["controls"].get(action, False):
            raise ValueError("action unavailable in the current journey state")
        scope = Scope("demo", app)
        with self.opened() as pipeline:
            if action == "capture":
                result = pipeline.ingest(scope, self.event("signup"))
                self.phase[app] = "captured"
                self.note(
                    app,
                    "event",
                    "Application event received",
                    "signup-1: "
                    + result
                    + ". Installation is still anonymous; no message intent exists.",
                )
            elif action == "resolve":
                pipeline.link(scope, "installation-1", "user-1")
                pipeline.set_consent(scope, "user-1", True)
                self.phase[app] = "resolved"
                self.note(
                    app,
                    "identity",
                    "Identity resolved in this app",
                    "installation-1 → user-1. Synthetic consent fixture enabled; no other app is linked.",
                )
            elif action == "queue":
                count = pipeline.enqueue(scope, CAMPAIGN, NOW - 120)
                self.phase[app] = "queued"
                self.note(
                    app,
                    "audience",
                    "Audience evaluated; intent queued",
                    str(count)
                    + " intent added for a signed-up user without a purchase and with consent. Not sent yet.",
                )
            elif action == "change":
                if self.scenario == "purchase":
                    result = pipeline.ingest(scope, self.event("purchase"))
                    self.note(
                        app,
                        "purchase",
                        "Purchase arrives before dispatch",
                        result
                        + ": order-1 / USD 39.00. No prior click; dispatch must recheck eligibility.",
                    )
                else:
                    pipeline.set_consent(scope, "user-1", False)
                    self.note(
                        app,
                        "consent",
                        "Consent withdrawn",
                        "Consent is now false, while the message is still queued. A cached audience decision is insufficient.",
                    )
                self.phase[app] = "changed"
            elif action == "dispatch":
                as_of = NOW - 100 if self.scenario == "conversion" else NOW
                rows = pipeline.dispatch(scope, CAMPAIGN, as_of)
                state = rows[0]["state"]
                self.phase[app] = "suppressed" if state == "suppressed" else "sent"
                self.note(
                    app,
                    "consent",
                    "Eligibility rechecked at dispatch",
                    "Checked current consent and purchases in the same scope.",
                    state,
                )
                self.note(
                    app,
                    "message",
                    "Message suppressed" if state == "suppressed" else "Simulated send recorded",
                    "No provider called. "
                    + (
                        "The queued message was blocked; send count = 0."
                        if state == "suppressed"
                        else "One local simulated receipt. Delivery/open status is not observed."
                    ),
                    state,
                )
            elif action == "click":
                pipeline.ingest(scope, self.event("click"))
                self.phase[app] = "clicked"
                self.note(
                    app,
                    "click",
                    "Synthetic push click recorded",
                    "welcome-flow / push. Timestamp is event time, not browser playback time.",
                )
            elif action == "buy":
                pipeline.ingest(scope, self.event("purchase"))
                self.phase[app] = "complete"
                self.note(
                    app,
                    "purchase",
                    "Purchase recorded once",
                    "order-1 / USD 39.00. Integer minor units stored; duplicate orders cannot inflate revenue.",
                )
                row = pipeline.attribution(scope, NOW)[0]
                self.note(
                    app,
                    "revenue",
                    "Attribution calculated from events",
                    "Policy: latest prior click, then channel window. "
                    + row["reason"]
                    + ". Attribution is not causal revenue lift.",
                    "attributed" if row["attributed"] else "unattributed",
                )
            elif action == "replay":
                outcomes = [pipeline.ingest(scope, self.event("signup"))]
                if any(e["kind"] == "purchase" for e in pipeline.events(scope)):
                    outcomes.extend(
                        (
                            pipeline.ingest(scope, self.event("purchase")),
                            pipeline.ingest(
                                scope, {**self.event("purchase"), "id": "purchase-retry"}
                            ),
                        )
                    )
                pipeline.enqueue(scope, CAMPAIGN, NOW)
                pipeline.dispatch(scope, CAMPAIGN, NOW)
                self.replayed[app] = True
                self.note(
                    app,
                    "event",
                    "Source retries replayed",
                    ", ".join(outcomes)
                    + ". Canonical orders, revenue and simulated send count remain unchanged.",
                    "deduplicated",
                )
        return self.snapshot()

    def close(self):
        self.temp.cleanup()
