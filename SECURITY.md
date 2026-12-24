# Security

This is an offline reference implementation. Use synthetic data only.

The optional dashboard binds only to `127.0.0.1`. It checks Host, a random per-server token, Origin and fetch-site for actions; rejects transfer encoding, duplicate lengths and oversized/non-JSON requests; and serves a fixed asset allowlist with a restrictive CSP. It makes no external deliveries or model calls. The token is available to the local page: it is not user authentication. State is shared by every browser using that process. Do not tunnel, reverse-proxy or publish this development server. Temporary databases are deleted on normal server closure, not guaranteed after forced termination.

- Scope is a trusted caller context, not an authorization token. An exposed API would need authenticated tenant/app grants.
- Inputs have exact schemas, bounded strings, timestamps, channels, amounts and currencies. SQL uses bound parameters.
- Source event IDs and order IDs are checked independently. Conflicting reuse is rejected, not silently merged.
- Consent defaults to off and is rechecked at simulated dispatch. This is a technical fixture, not a complete privacy/compliance implementation.
- Operations have no write or repair executor. Public text cannot grant privileges; stale evidence fails closed.
- Databases are plaintext. Encryption, deletion/retention, access auditing and authenticated sources are not implemented.
- No model/provider calls, production credentials or source archives are included.
- The release gate runs trusted local commands. It is not an OS sandbox for hostile dependencies or code.

Do not submit secrets or personal data in issues. Report security concerns privately through this repository's Security tab: <https://github.com/DamnThatStrachatella/event-driven-cdp/security/advisories>. Private vulnerability reporting is enabled for this repository.
