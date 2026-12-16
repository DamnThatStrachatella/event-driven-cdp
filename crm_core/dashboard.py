"""An interactive synthetic CRM lab backed by the actual pipeline."""

import argparse
import json
import tempfile
import uuid
from contextlib import contextmanager, suppress
from pathlib import Path

from .demo import NOW
from .local_http import LocalServer
from .operations import OpsReader, Snapshot
from .pipeline import Pipeline, Scope

SCENARIOS = {
    "purchase": "Queue a welcome message. A purchase arrives before dispatch; eligibility must be checked again.",
    "consent": "Queue while consent is valid. Revoke it before dispatch; the queued message must be suppressed.",
    "window": "The last push click is outside 24 hours. An older email is still inside 72 hours, but this policy does not fall back.",
}
APPS = ("alpha", "beta")
CAMPAIGN = "welcome-flow"


class DemoSession:
    def __init__(self):
        self.temp = tempfile.TemporaryDirectory(prefix="crm-demo-")
        self.reset("purchase")

    @contextmanager
    def opened(self):
        pipeline = Pipeline(self.path)
        try:
            yield pipeline
        finally:
            pipeline.close()

    def reset(self, scenario):
        if scenario not in SCENARIOS:
            raise ValueError("unknown scenario")
        self.scenario, self.selected = scenario, "alpha"
        self.path = Path(self.temp.name) / (uuid.uuid4().hex + ".db")
        self.changed = dict.fromkeys(APPS, False)
        self.replayed = dict.fromkeys(APPS, False)
        self.inspections = dict.fromkeys(APPS, None)
        self.history = {app: [] for app in APPS}
        with self.opened() as pipeline:
            for app in APPS:
                scope = Scope("demo", app)
                pipeline.link(scope, "installation-1", "user-1")
                pipeline.set_consent(scope, "user-1", True)
                pipeline.ingest(
                    scope,
                    dict(
                        id="signup-1", kind="signup", installation="installation-1", at=NOW - 200000
                    ),
                )
                self.note(
                    app,
                    "Profile resolved",
                    "Signup linked to user-1. Consent is on. The other app has the same IDs but separate records.",
                )

    def note(self, app, title, detail):
        self.history[app].append(dict(title=title, detail=detail))

    def purchase(self):
        return dict(
            id="purchase-1",
            kind="purchase",
            installation="installation-1",
            at=NOW - 10,
            order="order-1",
            amount_minor=3900,
            currency="USD",
        )

    def app_state(self, pipeline, app):
        scope = Scope("demo", app)
        events = pipeline.events(scope)
        intents = pipeline.intents(scope, CAMPAIGN)
        state = intents[0]["state"] if intents else "ready"
        count = pipeline.db.execute(
            "SELECT COUNT(*) FROM ingest_receipts WHERE tenant=? AND app=?",
            (scope.tenant, scope.app),
        ).fetchone()[0]
        return dict(
            app=app,
            events=events,
            receipts=count,
            user=pipeline.identify(scope, "installation-1"),
            consent=pipeline.permitted(scope, "user-1"),
            intents=[
                {**r, "receipt": json.loads(r["receipt"]) if r["receipt"] else None}
                for r in intents
            ],
            state=state,
            sent=sum(r["state"] == "simulated_sent" for r in intents),
            attribution=pipeline.attribution(scope, NOW),
            revenue=pipeline.revenue(scope, NOW),
            history=self.history[app],
            inspection=self.inspections[app],
            controls=dict(
                queue=not intents,
                purchase=state == "queued" and not self.changed[app] and self.scenario != "consent",
                revoke=state == "queued" and not self.changed[app] and self.scenario == "consent",
                dispatch=state == "queued",
                replay=state in ("suppressed", "simulated_sent") and not self.replayed[app],
                inspect=self.inspections[app] is None,
            ),
        )

    def snapshot(self):
        with self.opened() as pipeline:
            apps = {app: self.app_state(pipeline, app) for app in APPS}
        return dict(
            scenario=self.scenario,
            description=SCENARIOS[self.scenario],
            selected=self.selected,
            now=NOW,
            campaign=CAMPAIGN,
            apps=apps,
        )

    def action(self, request):
        action = request["action"]
        if action == "reset":
            if set(request) - {"action", "scenario"}:
                raise ValueError("reset accepts only scenario")
            self.reset(request.get("scenario", self.scenario))
            return self.snapshot()
        if action == "select":
            if set(request) != {"action", "app"} or request["app"] not in APPS:
                raise ValueError("select an explicit known app")
            self.selected = request["app"]
            return self.snapshot()
        if set(request) != {"action", "app"} or request["app"] not in APPS:
            raise ValueError("an explicit known app is required for every operation")
        app = request["app"]
        if not self.snapshot()["apps"][app]["controls"].get(action, False):
            raise ValueError("action unavailable in the current state")
        scope = Scope("demo", app)
        with self.opened() as pipeline:
            if action == "queue":
                count = pipeline.enqueue(scope, CAMPAIGN, NOW)
                self.note(
                    app,
                    "Intent queued",
                    f"{count} welcome message queued. No delivery has been attempted.",
                )
            elif action == "purchase":
                offsets = (86500, 108000) if self.scenario == "window" else (100, 200)
                for event_id, channel, offset in (
                    ("click-newer", "push", offsets[0]),
                    ("click-older", "email", offsets[1]),
                ):
                    pipeline.ingest(
                        scope,
                        dict(
                            id=event_id,
                            kind="click",
                            installation="installation-1",
                            at=NOW - offset,
                            channel=channel,
                            campaign="spring-offer",
                        ),
                    )
                pipeline.ingest(scope, self.purchase())
                self.changed[app] = True
                self.note(
                    app,
                    "Purchase recorded",
                    "Two historical spring-offer clicks arrived out of order, followed by a $39 purchase. Event time, not arrival order, controls attribution.",
                )
            elif action == "revoke":
                pipeline.set_consent(scope, "user-1", False)
                self.changed[app] = True
                self.note(
                    app,
                    "Consent revoked",
                    "The intent remains queued. Dispatch must check current consent, not its earlier value.",
                )
            elif action == "dispatch":
                rows = pipeline.dispatch(scope, CAMPAIGN, NOW)
                state = rows[0]["state"]
                self.note(
                    app,
                    "Eligibility rechecked",
                    "The message was suppressed. No send was recorded."
                    if state == "suppressed"
                    else "One simulated send recorded. No external provider was called.",
                )
            elif action == "replay":
                outcomes = []
                if any(e["kind"] == "purchase" for e in pipeline.events(scope)):
                    outcomes.append(pipeline.ingest(scope, self.purchase()))
                    outcomes.append(
                        pipeline.ingest(scope, {**self.purchase(), "id": "purchase-retry"})
                    )
                pipeline.enqueue(scope, CAMPAIGN, NOW)
                pipeline.dispatch(scope, CAMPAIGN, NOW)
                self.replayed[app] = True
                self.note(
                    app,
                    "Replay checked",
                    "No additional send or purchase. Source outcomes: "
                    + (", ".join(outcomes) or "no purchase in this scenario")
                    + ".",
                )
            elif action == "inspect":
                reader = OpsReader(
                    [Scope("demo", a) for a in APPS],
                    [
                        Snapshot(Scope("demo", "alpha"), NOW - 20, "running", 4),
                        Snapshot(Scope("demo", "beta"), NOW - 900, "stopped", 400),
                    ],
                )
                self.inspections[app] = reader.inspect(scope, NOW)
                self.note(
                    app,
                    "Read-only inspection",
                    "Synthetic infrastructure evidence checked. This route cannot repair or restart services.",
                )
        return self.snapshot()

    def close(self):
        self.temp.cleanup()


class ShowcaseSession(DemoSession):
    def __init__(self):
        from .journey import JourneySession

        super().__init__()
        self.journey = JourneySession()

    def close(self):
        super().close()
        self.journey.close()


class DemoServer(LocalServer):
    def __init__(self, address=("127.0.0.1", 8767)):
        super().__init__(address, ShowcaseSession, Path(__file__).parent / "web")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8767)
    args = parser.parse_args()
    with DemoServer(("127.0.0.1", args.port)) as server:
        print(server.origin, flush=True)
        print("Synthetic local CRM demo. No external calls. Ctrl+C to stop.", flush=True)
        with suppress(KeyboardInterrupt):
            server.serve_forever()


if __name__ == "__main__":
    main()
