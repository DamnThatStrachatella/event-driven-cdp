# Customer journey: from signal to an inspectable decision

## Run

~~~console
python -B -X utf8 -m crm_core.dashboard
~~~

Open the printed loopback address. Start **Play scenario** or use the next-step button. Pause prevents later transitions; an HTTP operation already accepted by the server may still finish. Inspect a graph stage or journal entry. JSON export includes both synthetic app scopes and the computed evidence.

## Successful path

1. Capture one anonymous signup event.
2. Link installation-1 to user-1 within the selected app. Enable the synthetic consent fixture. The original event is not reingested.
3. Evaluate the signed-up-without-purchase audience and queue one intent. No send yet.
4. Recheck current consent and purchases at dispatch, then record one simulated receipt.
5. Ingest a synthetic push click for the same welcome-flow campaign.
6. Ingest order-1 for USD 39.00; calculate last-prior-click attribution using event time.
7. Replay source retries. Both identical event IDs and the same business order with a new source ID are recognized. Three canonical events and one send remain; a fourth source receipt records the new retry ID. Revenue remains USD 39.00, not USD 78.00 or USD 117.00.

The fixture clock places the simulated send before the click and purchase. Playback pacing is unrelated to these event timestamps and is not a performance measurement. The tiny one-customer sample is not a conversion-rate estimate or evidence of marketing lift.

## Guard branches

- **Purchase before dispatch:** after queueing, record a purchase with no prior click. Dispatch suppresses the message. Order revenue exists, but attributed revenue is zero; the attribution reason is no_prior_click.
- **Consent withdrawn:** after queueing, set current consent to false. Dispatch suppresses the intent. No simulated send, click or purchase is invented.
- **App isolation:** switch alpha/beta. Both have the same fixture identifiers but independent identities, events, consent, intents and revenue. Switching preserves state; changing scenario/reset clears both apps in this journey session.

The original Event Lab at /event-lab remains independent. It covers late/out-of-order historical clicks, attribution-window expiry and read-only infrastructure inspection. Its historical spring-offer clicks should not be confused with the default journey's same-campaign click.

[Purchase-before-dispatch evidence](assets/journey-purchase.png) ·
[Consent-revocation evidence](assets/journey-consent.png)

## What runs

Actual code: Pipeline ingestion/deduplication, identity linking, consent, audience selection, simulated dispatch receipts, attribution and currency-separated revenue aggregation. JourneySession only sequences fixed inputs and emits explanatory records around those actual results. The browser never supplies its own successful receipt or revenue value.

Synthetic/simulated: user events, consent values, the fixed clock and send receipts. No provider, stream broker, warehouse, campaign editor or live AI agent is connected. Delivered/open facts are unavailable, so the interface does not fill them with zeros or claim a complete delivery funnel. Real delivery still requires outbox/provider receipts/reconciliation.

The local safeguards remain: loopback bind, exact asset routes, Host/Origin checks, server token and bounded JSON. Trusted app scope is a fixture, not authentication. Neither this page nor the original Event Lab is a hosted multi-user service.

## Verification and preview reproduction

The release gate has 65 unit/integration tests including 11 journey tests. Coverage includes late identity without reingestion, same-campaign/event-time attribution, source and order retries, both dispatch guards, independent app scopes, invalid transitions, current consent rechecks and HTTP boundaries. Existing mutation and workload checks remain part of the gate.

Optional capture tooling is separate from the Python-standard-library runtime:

~~~console
node tools/check_journey_ui.cjs NEW_OUTPUT_DIRECTORY
python tools/build_journey_gif.py NEW_OUTPUT_DIRECTORY docs/assets/NEW_PREVIEW.gif
~~~

The browser script needs Playwright plus an installed Chromium browser; PYTHON and CRM_BROWSER_EXECUTABLE can select existing runtimes. The encoder needs Pillow. Both refuse to reuse their output destination; neither installs dependencies automatically.

The browser check exercises autoplay/pause, manual stepping, node inspection, successful conversion, replay, independent app switching, both suppression branches, JSON export, the original screen and a 390px mobile viewport. It blocks and counts external requests and records JavaScript errors. Screenshots, frames, a report and server logs are saved locally. This is functional evidence, not a production security/capacity or accessibility audit.

![Customer journey replay](assets/journey-flow.gif)

The GIF above is encoded from the actual successful run and its source replay. Guard-branch screenshots document the blocked paths separately. No paid model calls are needed.
