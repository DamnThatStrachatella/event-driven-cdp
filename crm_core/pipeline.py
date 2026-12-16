"""Scoped event ingestion, consent-aware message intents and explicit attribution."""

import hashlib
import json
import sqlite3
from dataclasses import dataclass

CHANNELS = {"email": 72 * 3600, "push": 24 * 3600}
KINDS = {"signup", "click", "purchase"}
MAX_TIMESTAMP = 4102444800


def text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 160:
        raise ValueError("expected a nonempty string of at most 160 characters")
    return value


def timestamp(value):
    if type(value) is not int or not 0 <= value <= MAX_TIMESTAMP:
        raise ValueError("expected integer Unix seconds between 0 and 2100")
    return value


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


@dataclass(frozen=True)
class Scope:
    tenant: str
    app: str

    def __post_init__(self):
        text(self.tenant)
        text(self.app)


class Pipeline:
    """Trusted scoped caller, one SQLite writer. No network or provider adapters."""

    def __init__(self, path=":memory:"):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS identities (
                tenant TEXT, app TEXT, installation TEXT, user TEXT,
                PRIMARY KEY (tenant, app, installation));
            CREATE TABLE IF NOT EXISTS consent (
                tenant TEXT, app TEXT, user TEXT, allowed INTEGER,
                PRIMARY KEY (tenant, app, user));
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY, tenant TEXT, app TEXT, id TEXT,
                payload TEXT, digest TEXT,
                UNIQUE (tenant, app, id));
            CREATE TABLE IF NOT EXISTS orders (
                tenant TEXT, app TEXT, id TEXT, digest TEXT,
                PRIMARY KEY (tenant, app, id));
            CREATE TABLE IF NOT EXISTS ingest_receipts (
                tenant TEXT, app TEXT, id TEXT, digest TEXT,
                PRIMARY KEY (tenant, app, id));
            CREATE TABLE IF NOT EXISTS intents (
                tenant TEXT, app TEXT, campaign TEXT, user TEXT,
                state TEXT, receipt TEXT,
                PRIMARY KEY (tenant, app, campaign, user));
        """)

    def link(self, scope, installation, user):
        text(installation)
        text(user)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute(
                "SELECT user FROM identities WHERE tenant=? AND app=? AND installation=?",
                (scope.tenant, scope.app, installation),
            ).fetchone()
            if row and row["user"] != user:
                raise ValueError("identity collision; explicit review required")
            self.db.execute(
                "INSERT OR IGNORE INTO identities VALUES (?, ?, ?, ?)",
                (scope.tenant, scope.app, installation, user),
            )

    def identify(self, scope, installation):
        row = self.db.execute(
            "SELECT user FROM identities WHERE tenant=? AND app=? AND installation=?",
            (scope.tenant, scope.app, installation),
        ).fetchone()
        return row["user"] if row else None

    def set_consent(self, scope, user, allowed):
        text(user)
        if type(allowed) is not bool:
            raise ValueError("consent must be a boolean")
        with self.db:
            self.db.execute(
                "INSERT INTO consent VALUES (?, ?, ?, ?) ON CONFLICT(tenant, app, user) "
                "DO UPDATE SET allowed=excluded.allowed",
                (scope.tenant, scope.app, user, int(allowed)),
            )

    def permitted(self, scope, user):
        row = self.db.execute(
            "SELECT allowed FROM consent WHERE tenant=? AND app=? AND user=?",
            (scope.tenant, scope.app, user),
        ).fetchone()
        return bool(row and row["allowed"])

    def ingest(self, scope, event):
        if not isinstance(event, dict):
            raise ValueError("event must be an object")
        common = {"id", "kind", "installation", "at"}
        kind = event.get("kind")
        if not isinstance(kind, str) or kind not in KINDS:
            raise ValueError("unsupported event kind")
        required = common | ({"campaign", "channel"} if kind == "click" else set())
        if kind == "purchase":
            required |= {"order", "amount_minor", "currency"}
        if set(event) != required:
            raise ValueError("unexpected or missing event fields")
        for field in required - {"at", "amount_minor"}:
            text(event[field])
        timestamp(event["at"])
        if kind == "click" and event["channel"] not in CHANNELS:
            raise ValueError("unsupported channel")
        if kind == "purchase":
            amount, currency = event["amount_minor"], event["currency"]
            if type(amount) is not int or not 0 < amount <= 10**12:
                raise ValueError("positive bounded integer minor units required")
            if currency not in ("USD", "EUR"):
                raise ValueError("unsupported currency")
        fingerprint = digest(event)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            previous = self.db.execute(
                "SELECT digest FROM ingest_receipts WHERE tenant=? AND app=? AND id=?",
                (scope.tenant, scope.app, event["id"]),
            ).fetchone()
            if previous:
                if previous["digest"] != fingerprint:
                    raise ValueError("event ID reused with a different payload")
                return "duplicate_event"
            if kind == "purchase":
                # Deduplicate the business order even if the source changes event IDs.
                order_digest = digest({k: v for k, v in event.items() if k != "id"})
                previous = self.db.execute(
                    "SELECT digest FROM orders WHERE tenant=? AND app=? AND id=?",
                    (scope.tenant, scope.app, event["order"]),
                ).fetchone()
                if previous:
                    if previous["digest"] != order_digest:
                        raise ValueError("order ID reused with conflicting purchase data")
                    self.db.execute(
                        "INSERT INTO ingest_receipts VALUES (?, ?, ?, ?)",
                        (scope.tenant, scope.app, event["id"], fingerprint),
                    )
                    return "duplicate_order"
                self.db.execute(
                    "INSERT INTO orders VALUES (?, ?, ?, ?)",
                    (scope.tenant, scope.app, event["order"], order_digest),
                )
            self.db.execute(
                "INSERT INTO events (tenant, app, id, payload, digest) VALUES (?, ?, ?, ?, ?)",
                (scope.tenant, scope.app, event["id"], canonical(event), fingerprint),
            )
            self.db.execute(
                "INSERT INTO ingest_receipts VALUES (?, ?, ?, ?)",
                (scope.tenant, scope.app, event["id"], fingerprint),
            )
        return "accepted"

    def events(self, scope):
        return [
            json.loads(row[0])
            for row in self.db.execute(
                "SELECT payload FROM events WHERE tenant=? AND app=? ORDER BY seq",
                (scope.tenant, scope.app),
            )
        ]

    def enqueue(self, scope, campaign, as_of):
        """A minimal signup-without-purchase segment; re-evaluated at dispatch."""
        text(campaign)
        timestamp(as_of)
        joined, purchased = set(), set()
        for event in self.events(scope):
            user = self.identify(scope, event["installation"])
            if user is None or event["at"] > as_of:
                continue
            if event["kind"] == "signup":
                joined.add(user)
            elif event["kind"] == "purchase":
                purchased.add(user)
        added = 0
        with self.db:
            for user in sorted(joined - purchased):
                if not self.permitted(scope, user):
                    continue
                added += self.db.execute(
                    "INSERT OR IGNORE INTO intents VALUES (?, ?, ?, ?, 'queued', NULL)",
                    (scope.tenant, scope.app, campaign, user),
                ).rowcount
        return added

    def dispatch(self, scope, campaign, as_of):
        """Atomically record simulated sends only, after checking current eligibility."""
        text(campaign)
        timestamp(as_of)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            rows = self.db.execute(
                "SELECT user FROM intents WHERE tenant=? AND app=? AND campaign=? AND state='queued'",
                (scope.tenant, scope.app, campaign),
            ).fetchall()
            purchased = {
                self.identify(scope, e["installation"])
                for e in self.events(scope)
                if e["kind"] == "purchase" and e["at"] <= as_of
            }
            for row in rows:
                user = row["user"]
                state = (
                    "suppressed"
                    if user in purchased or not self.permitted(scope, user)
                    else "simulated_sent"
                )
                receipt = canonical(dict(simulated=True, at=as_of, state=state))
                self.db.execute(
                    "UPDATE intents SET state=?, receipt=? "
                    "WHERE tenant=? AND app=? AND campaign=? AND user=? AND state='queued'",
                    (state, receipt, scope.tenant, scope.app, campaign, user),
                )
        return self.intents(scope, campaign)

    def intents(self, scope, campaign):
        return [
            dict(row)
            for row in self.db.execute(
                "SELECT user, state, receipt FROM intents WHERE tenant=? AND app=? AND campaign=? ORDER BY user",
                (scope.tenant, scope.app, campaign),
            )
        ]

    def attribution(self, scope, as_of):
        """Latest prior click, then channel window; no fallback to older eligible clicks."""
        timestamp(as_of)
        events = [e for e in self.events(scope) if e["at"] <= as_of]
        clicks = [e for e in events if e["kind"] == "click"]
        rows = []
        for purchase in sorted(
            (e for e in events if e["kind"] == "purchase"), key=lambda e: (e["at"], e["id"])
        ):
            user = self.identify(scope, purchase["installation"])
            prior = [
                c
                for c in clicks
                if user is not None
                and self.identify(scope, c["installation"]) == user
                and c["at"] <= purchase["at"]
            ]
            # Equal timestamps use source event ID, not ingestion order.
            click = max(prior, key=lambda e: (e["at"], e["id"])) if prior else None
            eligible = (
                click is not None and purchase["at"] - click["at"] <= CHANNELS[click["channel"]]
            )
            rows.append(
                dict(
                    order=purchase["order"],
                    user=user,
                    amount_minor=purchase["amount_minor"],
                    currency=purchase["currency"],
                    attributed=eligible,
                    campaign=click["campaign"] if eligible else None,
                    channel=click["channel"] if eligible else None,
                    reason="within_window"
                    if eligible
                    else "unresolved_identity"
                    if user is None
                    else "outside_window"
                    if click
                    else "no_prior_click",
                    considered_click=click["id"] if click else None,
                )
            )
        return rows

    def revenue(self, scope, as_of):
        totals = {}
        for row in self.attribution(scope, as_of):
            amount = totals.setdefault(row["currency"], dict(total_minor=0, attributed_minor=0))
            amount["total_minor"] += row["amount_minor"]
            if row["attributed"]:
                amount["attributed_minor"] += row["amount_minor"]
        return totals

    def close(self):
        self.db.close()
