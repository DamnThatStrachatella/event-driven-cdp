# Business case and executable coverage

The historical work combined a self-hosted CDP, campaign operations, attribution
and internal support agents. This repository demonstrates an event-driven core,
not the complete platform or the two historical agents.

| Business requirement | Current implementation | Behavioral evidence |
| --- | --- | --- |
| Receive repeated app events without inflating orders | Scoped event digest and business-order deduplication | test_business_order_deduplicates_distinct_source_events |
| Link an anonymous installation to a known user | link/identify and late identity resolution | test_late_identity_resolves_old_events_without_reingestion |
| Select an eligible audience and cancel outdated sends | enqueue then dispatch rechecks consent and purchase | test_consent_revocation_after_queue_suppresses_send; test_purchase_after_queue_suppresses_send |
| Separate seven-app-style workloads by explicit app/tenant | Scope on events, identity, intents and attribution | test_same_identifiers_are_isolated_by_app_and_tenant |
| Explain communication-to-purchase attribution | Event-time last prior click, per-channel window, currency-separated totals | test_latest_click_uses_event_time_not_arrival_order; test_currency_totals_use_integer_minor_units_separately |
| Ask for the app before diagnosing a failure | OpsReader uses scoped, fresh snapshots; chat cannot grant repair | test_missing_app_never_defaults_to_a_scope; test_chat_action_does_not_grant_repair_permission |

The default screen now demonstrates a same-campaign customer journey: anonymous
signup → identity → audience → consent/purchase recheck → simulated send → click
→ purchase → inspectable attribution. Purchase-before-send and consent-revoked
branches suppress the message; source/business retries preserve canonical
counts. Two applications retain independent state with identical fixture IDs.

[Journey contract and reproduction](JOURNEY-DEMO.md) ·
[Journey regressions](../tests/test_journey.py). The original Event Lab remains
at /event-lab with its separate historical-click scenarios.

## Not represented yet

There is no campaign editor, stream broker, ClickHouse ingestion, real push/email
provider, operational delivery reconciliation, or complete send/deliver/open/click
funnel. The consultation/inspection route is deterministic and read-only; it is
not a live two-agent knowledge-to-diagnostics-to-repair workflow.

The demo uses explicit 24-hour push and 72-hour email attribution windows. These
are demonstration policy choices, not a claim that the original production
configuration used those exact windows. Attribution is not causal revenue lift.

Before adding real delivery, preserve the current dispatch checks but introduce
an outbox and adapter receipts/reconciliation. A database flag around a network
send is not evidence that a provider actually delivered a message.

[Pipeline](../crm_core/pipeline.py) · [Operations](../crm_core/operations.py) ·
[Pipeline regressions](../tests/test_pipeline.py) · [Operations regressions](../tests/test_operations.py)
