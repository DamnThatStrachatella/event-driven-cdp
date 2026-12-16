"""Run synthetic CRM events and read-only operations without network access."""

import argparse
import json
from dataclasses import asdict

from .operations import OpsReader, Snapshot, classify_delivery_error
from .pipeline import Pipeline, Scope

NOW = 1_800_000_000


def emit(event, data):
    print(json.dumps(dict(event=event, data=data), ensure_ascii=False))


def populate(pipeline):
    alpha, beta = Scope("demo", "alpha"), Scope("demo", "beta")
    for scope in (alpha, beta):
        pipeline.link(scope, "installation-1", "user-1")
        pipeline.set_consent(scope, "user-1", True)
        pipeline.ingest(
            scope, dict(id="signup-1", kind="signup", installation="installation-1", at=NOW - 1000)
        )
    # Clicks arrive out of order. All reports use event time, not insertion order.
    for event in [
        dict(
            id="click-latest",
            kind="click",
            installation="installation-1",
            at=NOW - 100,
            channel="push",
            campaign="welcome",
        ),
        dict(
            id="click-earlier",
            kind="click",
            installation="installation-1",
            at=NOW - 200,
            channel="email",
            campaign="welcome",
        ),
    ]:
        pipeline.ingest(alpha, event)
    emit(
        "queued_before_purchase",
        dict(
            alpha=pipeline.enqueue(alpha, "welcome", NOW - 50),
            beta=pipeline.enqueue(beta, "welcome", NOW - 50),
        ),
    )
    purchase = dict(
        id="purchase-1",
        kind="purchase",
        installation="installation-1",
        at=NOW - 10,
        order="order-1",
        amount_minor=3900,
        currency="USD",
    )
    pipeline.ingest(alpha, purchase)
    emit("source_replay", pipeline.ingest(alpha, purchase))
    emit("business_order_replay", pipeline.ingest(alpha, {**purchase, "id": "purchase-retry"}))
    # Eligibility changed after enqueue; alpha must not receive the welcome message.
    emit("alpha_dispatch", pipeline.dispatch(alpha, "welcome", NOW))
    emit("beta_dispatch", pipeline.dispatch(beta, "welcome", NOW))
    emit("beta_dispatch_replay", pipeline.dispatch(beta, "welcome", NOW))
    emit("alpha_attribution", pipeline.attribution(alpha, NOW))
    emit("beta_attribution", pipeline.attribution(beta, NOW))
    emit("synthetic_revenue_minor_units", pipeline.revenue(alpha, NOW))
    return alpha, beta


def run_operations():
    alpha, beta = Scope("demo", "alpha"), Scope("demo", "beta")
    reader = OpsReader(
        [alpha, beta],
        [Snapshot(alpha, NOW - 20, "running", 4), Snapshot(beta, NOW - 800, "stopped", 400)],
    )
    emit("missing_scope", reader.inspect(None, NOW))
    emit("alpha_inspection", reader.inspect(alpha, NOW))
    emit("beta_stale_evidence", reader.inspect(beta, NOW))
    emit("repair_from_chat", reader.inspect(alpha, NOW, action="restart"))
    emit("negated_registration_error", classify_delivery_error("NOT_UNREGISTERED"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=("pipeline", "operations"), default="pipeline")
    args = parser.parse_args()
    if args.scenario == "operations":
        run_operations()
        return
    pipeline = Pipeline()
    try:
        emit("mode", dict(synthetic=True, external_calls=0))
        alpha, beta = populate(pipeline)
        emit("isolated_scopes", [asdict(alpha), asdict(beta)])
    finally:
        pipeline.close()


if __name__ == "__main__":
    main()
