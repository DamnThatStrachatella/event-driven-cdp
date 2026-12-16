# Event-driven CRM

[Business logic and executable coverage](docs/CASE-MAP.md) — what this reference implements, where it is tested, and what remains outside its scope.

**From an anonymous signup to a decision you can explain.**

Follow one customer through identity resolution, audience selection, dispatch checks, a simulated message, a click and an attributed purchase. Then change the conditions and inspect why a message must not be sent.

Python · SQLite · identity resolution · replay-safe ingestion · message intents · read-only operations

![Customer journey: actual pipeline transitions and unchanged revenue after source retries](docs/assets/journey-flow.gif)

Recorded from the runnable interface, paced for readability — not a latency benchmark. Inputs and sends are synthetic; ingestion, identity, audience checks, replay protection and attribution actually run. The animation is a 1,429,168-byte (~1.4 MB) GIF; rendering may vary across clients.

[Full-size conversion evidence](docs/assets/journey-conversion.png) · [Walkthrough and reproduction](docs/JOURNEY-DEMO.md)

## Interactive customer journey

```console
python -B -X utf8 -m crm_core.dashboard
```

Open `http://127.0.0.1:8767`. The browser drives the same Python pipeline against temporary SQLite stores, not hardcoded outcome cards. No installation, API keys or paid calls are required.

- **Conversion:** capture an anonymous signup, resolve the identity, queue an eligible intent, recheck at dispatch, record a synthetic click and purchase. The attribution row names the same welcome-flow campaign.
- **Purchase before dispatch:** a purchase changes eligibility after queueing. The existing intent is suppressed, with no attributed click fabricated.
- **Consent withdrawn:** dispatch checks the current value and suppresses the queued intent.
- **Source retries:** replay both the original purchase event and the same business order under a new event ID. The canonical event count, sends and revenue stay unchanged.

Use **Play scenario**, pause it, or advance one step at a time. Click stages or journal entries and export the underlying JSON. Alpha/Beta have identical fixture IDs but independent data. The graph deliberately has no delivered/open counters: those facts are not collected.

### Original Event Lab

The original screen remains at `/event-lab` in a separate session. Its scenarios additionally show out-of-order historical clicks and attribution-window boundaries:

- **Purchase before send:** queue a welcome intent, record a purchase, then dispatch. Eligibility is rechecked and the send is suppressed. Replay does not add another purchase or send.
- **Consent revoked:** revoke consent after queueing. Dispatch must suppress the existing intent.
- **Attribution window:** a newer push click has expired; an older email click is still inside its window. Inspect why the explicit last-click policy assigns no credit.

Switch Alpha/Beta to inspect independent scopes with identical IDs. Switching preserves state; resetting or choosing a scenario resets both apps. You can also dispatch before changing eligibility to observe a simulated send. The read-only inspector distinguishes fresh evidence from a stale snapshot.

[App isolation](docs/assets/app-isolation.png) · [Consent recheck](docs/assets/consent.png) · [Expired attribution window](docs/assets/attribution-window.png)

This is one shared local session, not a hosted multi-user service. Keep it on loopback; do not expose it through a proxy or tunnel. Historical campaign clicks are synthetic and separate from the welcome intent.

## Run in under a minute

Python 3.10+. Standard library only. No credentials, models or external services.

~~~console
python -B -X utf8 -m crm_core.demo
python -B -X utf8 -m crm_core.demo --scenario operations
~~~

Two synthetic applications share the same user, installation and campaign IDs. Their events and decisions must remain separate.

The first scenario queues welcome messages in both apps. A purchase arrives in alpha before dispatch, so its message is suppressed. Beta still gets one simulated send. Replayed purchases do not inflate revenue; replayed dispatch does not create another send. The purchase is attributed to the latest prior push click, even though an older email click arrived later.

The operations scenario requires an explicit app, checks snapshot freshness and refuses repair instructions. It also distinguishes a real UNREGISTERED adapter code from a negated error description.

## What the code proves

| Boundary | Executable behavior |
| --- | --- |
| Tenant and application | Every store lookup and message intent uses both keys. Shared names do not merge data. |
| Source replay | Same event ID and payload is a duplicate. Different payload with the same ID is rejected. |
| Business replay | A second source event for the same order cannot increase revenue. Its event ID is still reserved against conflicting reuse. |
| Identity | Late installation-to-user links resolve earlier events. Reassignment to another user requires review. |
| Consent and segment | Signup without purchase is eligible only with consent. Consent and purchase status are rechecked at dispatch. |
| Message effect | Unique campaign/user intents record one simulated receipt. Suppressed intents do not silently requeue. |
| Attribution | Event-time last prior click, then channel window. Purchases, reasons and considered click IDs remain inspectable. |
| Operations | Only fresh scoped evidence can support a healthy result. Chat instructions cannot grant repair permission. |

~~~mermaid
flowchart LR
    A[App events] --> B[Scoped ingestion receipts]
    B --> C[Canonical event log]
    I[Installation identity] --> D[User projection]
    C --> D
    D --> E[Consent + segment]
    E --> F[Unique message intent]
    F --> G[Eligibility recheck]
    G --> H[Simulated delivery receipt]
    C --> J[Last-click attribution]
    I --> J
    J --> K[Revenue by currency]
~~~

## Attribution is a policy, not causal lift

Policy: **last prior click, then channel window**, without fallback to an older click. Push has a 24-hour window; email has a 72-hour window. The boundary is inclusive. Equal click times are ordered by source event ID, not ingestion order.

If a newer push click has expired, an older email click is not used even if its window remains open. This choice is deliberate and covered by a regression. It is not presented as the only valid marketing model.

Amounts use positive integer minor units. USD and EUR are reported separately; there is no currency conversion. Attribution does not establish incremental sales. These are synthetic examples, not historical company results.

Reports are current projections filtered by event time, not immutable historical snapshots. Late events and identity links can change a recomputed report. [Architecture and tradeoffs](docs/ARCHITECTURE.md).

## Inspect and verify

- [Pipeline](crm_core/pipeline.py): source receipts, order deduplication, identity, consent, intents and attribution.
- [Operations](crm_core/operations.py): deterministic consultation-to-inspection protocol and exact delivery error codes.
- [Tests](tests/): scope, replay, revocation, late events, window boundaries and offline execution.

~~~console
python -B -X utf8 -m unittest discover -s tests -t . -v
python -B -X utf8 -m eval.mutation
python -B -X utf8 -m eval.load
~~~

The mutation check deliberately breaks app isolation, consent rechecking, attribution windows and registration classification in disposable copies. Each specific regression must fail on behavior, not an import error.

The release gate passes on this code: 71 unit/integration tests, all four guard mutations detected, Ruff and the application Bandit scan. CI runs the same gate on Windows and Linux with Python 3.10/3.12; the exact published commit's run is in the repository's Actions history. Both CLI scenarios also run under a test that denies socket creation. Dashboard tests cover real pipeline transitions, explicit app scope, local request checks and malformed inputs. A headless browser check (`tools/check_journey_ui.cjs`) exercised all three scenarios, replay and app isolation with external requests blocked, including a 390-pixel viewport, during the original author's local verification; it is not part of CI and was not independently re-run for this release.

The consistency workload processes 100 users, 300 canonical events, 100 simulated sends and 200 purchase retries. It verifies stable intent receipts and unduplicated revenue. This is a sequential local workload, not a throughput or production-capacity benchmark.

Shared local/CI gate:

~~~console
python -m pip install ruff==0.17.7 bandit==1.9.4
python tools/release_gate.py --project . --config release-checks.json --output .security/my-run --allow-local-execution
~~~

Choose a new output directory per run. CI checks Windows/Linux with Python 3.10/3.12.

## Scope

A small executable reference pipeline, not a complete CDP or a copy of a deployed platform. It does not include Kafka, ClickHouse, a campaign editor, external delivery, live Slack integrations or LLM agents. Operations are deterministic read-only workflows over synthetic snapshots. Real delivery needs an outbox/receipt reconciliation boundary rather than a database flag around a network send.

Caller scope is trusted, not authentication. Run only on synthetic data. [Security boundaries](SECURITY.md).

## License

No license is granted to this code or its assets. All rights reserved. Contact the repository owner privately for any reuse request.
