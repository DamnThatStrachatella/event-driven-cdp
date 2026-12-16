"""A bounded sequential consistency workload, not a capacity benchmark."""

import json
import time

from crm_core.pipeline import Pipeline, Scope


def main():
    start = time.perf_counter()
    pipeline = Pipeline()
    scope = Scope("synthetic", "load")
    try:
        for i in range(100):
            installation, user = f"install-{i}", f"user-{i}"
            pipeline.link(scope, installation, user)
            pipeline.set_consent(scope, user, True)
            pipeline.ingest(
                scope, dict(id=f"signup-{i}", kind="signup", installation=installation, at=100)
            )
        assert pipeline.enqueue(scope, "welcome", 200) == 100
        first = pipeline.dispatch(scope, "welcome", 200)
        assert len(first) == 100 and all(r["state"] == "simulated_sent" for r in first)
        assert pipeline.dispatch(scope, "welcome", 300) == first
        assert pipeline.enqueue(scope, "welcome", 300) == 0
        for i in range(100):
            pipeline.ingest(
                scope,
                dict(
                    id=f"click-{i}",
                    kind="click",
                    installation=f"install-{i}",
                    at=400,
                    campaign="welcome",
                    channel="email",
                ),
            )
            purchase = dict(
                id=f"sale-{i}",
                kind="purchase",
                installation=f"install-{i}",
                at=500,
                order=f"order-{i}",
                amount_minor=100,
                currency="USD",
            )
            assert pipeline.ingest(scope, purchase) == "accepted"
            assert pipeline.ingest(scope, purchase) == "duplicate_event"
            assert pipeline.ingest(scope, {**purchase, "id": f"retry-{i}"}) == "duplicate_order"
        assert pipeline.revenue(scope, 600) == {
            "USD": {"total_minor": 10000, "attributed_minor": 10000}
        }
        assert len(pipeline.events(scope)) == 300
        print(
            json.dumps(
                dict(
                    users=100,
                    canonical_events=300,
                    simulated_sends=100,
                    purchase_retries=200,
                    duplicated_revenue=0,
                    seconds=round(time.perf_counter() - start, 3),
                )
            )
        )
    finally:
        pipeline.close()


if __name__ == "__main__":
    main()
