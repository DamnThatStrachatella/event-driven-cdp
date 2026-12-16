# Architecture and tradeoffs

## Local visual adapter

`crm_core.dashboard` supplies scripted synthetic inputs to the existing pipeline; decisions, ingestion receipts, attribution and revenue are computed by the Python core. SQLite files live in a temporary directory, removed when the server closes. Requests are serial; each operation opens and closes its database connection.

The default customer journey and original Event Lab have separate shared local sessions. App selection preserves both scopes; scenario selection resets both apps inside its own session. The journey uses welcome-flow for both its simulated send and subsequent click. The original Event Lab intentionally uses historical spring-offer clicks separate from its welcome-flow intent. Neither clicks nor simulated receipts imply live provider delivery. The fixed clock makes boundary outcomes reproducible.

`local_http.py` binds only to IPv4 loopback and serves an exact asset allowlist. It validates Host, a per-server request token and same-origin action requests, bounded JSON bodies and fixed action fields. These are local browser safeguards, not user authentication or a production API security design.

## Animated customer journey

JourneySession supplies a bounded sequence of synthetic inputs to the unchanged
Pipeline. The browser advances real HTTP transitions, reads back scoped SQLite
state and animates the affected stages. Autoplay merely schedules those same
transitions; it does not fabricate outcomes or calculate the revenue itself.
Both app scopes start empty. A signup remains anonymous until explicit identity
linking; the same stored event then participates in audience selection.

The successful send timestamp precedes its click and purchase. Guard scenarios
change consent or record a purchase after queueing but before dispatch. Replay
adds a new source receipt for a duplicate business order without creating a
canonical order or another send. The display has no invented delivery/open
facts, conversion-rate estimates or causal uplift.

The JSON export contains both synthetic scopes, event history and computed
attribution. This is a fixed educational scenario, not arbitrary event input,
a live stream visualization or a production campaign editor. See
[JOURNEY-DEMO.md](JOURNEY-DEMO.md) for reproduction.

## One scoped write boundary

Tenant and app are part of every identity, consent, source receipt, business order and message-intent key. Scope comes from a trusted caller. This library does not establish who the caller is or which scope they may request.

Ingestion validates exact event fields and bounded values before opening a transaction. An event receipt reserves its source ID and payload digest. A separate business-order digest prevents double counting when the upstream source retries a purchase with a different event ID. The canonical event log contains one copy of each accepted fact; duplicate-order attempts still reserve their source IDs. A conflicting retry rolls back.

The small reference implementation is designed for serial use with one SQLite connection. It is not a Kafka consumer and has no offset/checkpoint protocol, distributed worker leases, schema migration system or retention policy.

## Identity and time

Installations map to users within a tenant/app scope. Multiple installations may map to the same user. A conflicting reassignment is rejected; account merging and identity correction require a separate reviewed workflow.

Identity is resolved when a segment or attribution report is computed. This lets a late identity link resolve older facts without rewriting them. It also means results are current projections: event-time as_of does not freeze ingestion time or identity history. Audit-grade historical reporting would require versioned identities and persisted report snapshots.

Future-dated events are ignored until the supplied event-time cutoff. Event timestamps are bounded but not checked against a trusted server clock. A deployed gateway must enforce clock/skew and source authenticity policies.

## Campaign intent, not network delivery

The only built-in segment is signed up, not purchased, and consented. Campaign IDs identify intent generations; changing a segment definition requires a new campaign ID. An intent is unique by tenant/app/campaign/user. Neither a suppressed nor a completed intent is automatically requeued.

Dispatch locks the local transaction and rechecks consent and purchase status before recording a simulated receipt. It never calls a provider. The simulated effect and receipt are atomic inside SQLite; this is not an exactly-once claim about real email or push delivery.

A live integration would need durable queued commands, provider idempotency where supported, uncertain-result handling and reconciliation. Consent changes racing an external send cannot be eliminated by wrapping a network call in this database transaction.

## Attribution and money

For each canonical purchase, find clicks for the resolved user in the same scope at or before purchase time. Choose the latest click first; ties use lexical source ID. Then check the chosen channel's window, inclusively. Do not search backward for another eligible channel.

The report records the considered click even when it is outside the window. Reasons distinguish unresolved identity, no preceding click and an expired window. Late arrival does not change chronological ordering, but it can change a newly computed report.

Positive purchase amounts are integer minor units. Totals remain separate per supported currency. Refunds, chargebacks, net revenue, conversion-rate denominators, delivery/open events, multi-touch models and causal lift are outside this version.

## Read-only operations handoff

The consultation layer must name the app; absence never defaults to a production scope. The inspector only uses caller-allowed scopes and snapshots inside an explicit freshness window. Missing, stale, future or unknown evidence cannot become a healthy verdict.

No instruction or urgency in chat can turn inspection into restart or repair. No repair adapter exists here. Delivery errors accept exact adapter codes; arbitrary text containing unregistered is not enough to invalidate a registration.

This demonstrates routing and permission boundaries with deterministic Python, not model reasoning, live infrastructure diagnosis or autonomous remediation.
