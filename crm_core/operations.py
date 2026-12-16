"""Read-only operations handoff with explicit app scope and fresh evidence."""

from dataclasses import dataclass

from .pipeline import Scope, timestamp


@dataclass(frozen=True)
class Snapshot:
    scope: Scope
    observed_at: int
    relay: str
    lag_seconds: int

    def __post_init__(self):
        timestamp(self.observed_at)
        if self.relay not in ("running", "stopped", "unknown"):
            raise ValueError("unsupported relay state")
        if type(self.lag_seconds) is not int or not 0 <= self.lag_seconds <= 86400:
            raise ValueError("lag must be integer seconds between 0 and 86400")


class OpsReader:
    """Deterministic consultation-to-inspection protocol, not an LLM agent."""

    def __init__(self, allowed_scopes, snapshots, max_age=300):
        if type(max_age) is not int or not 1 <= max_age <= 3600:
            raise ValueError("invalid freshness limit")
        self.allowed = frozenset(allowed_scopes)
        if any(not isinstance(scope, Scope) for scope in self.allowed):
            raise ValueError("trusted Scope objects required")
        self.snapshots = {s.scope: s for s in snapshots}
        self.max_age = max_age

    def inspect(self, scope, now, action="inspect"):
        timestamp(now)
        # A question, urgency or chat instruction cannot grant an operation permission.
        if action != "inspect":
            return dict(state="denied", reason="read_only_route", can_repair=False)
        if scope is None:
            return dict(state="needs_app", reason="explicit_app_required", can_repair=False)
        if not isinstance(scope, Scope) or scope not in self.allowed:
            return dict(state="denied", reason="scope_not_allowed", can_repair=False)
        snapshot = self.snapshots.get(scope)
        if snapshot is None:
            return dict(state="unavailable", reason="no_snapshot", can_repair=False)
        age = now - snapshot.observed_at
        if age < 0 or age > self.max_age:
            return dict(state="stale", reason="snapshot_outside_freshness_limit", can_repair=False)
        evidence = dict(
            observed_at=snapshot.observed_at,
            age_seconds=age,
            relay=snapshot.relay,
            lag_seconds=snapshot.lag_seconds,
        )
        healthy = snapshot.relay == "running" and snapshot.lag_seconds <= 60
        return dict(
            state="healthy" if healthy else "investigate",
            app=scope.app,
            evidence=evidence,
            can_repair=False,
        )


def classify_delivery_error(code):
    """Only exact adapter codes may permanently invalidate a push registration."""
    if code == "UNREGISTERED":
        return "permanent_registration"
    if code in ("TIMEOUT", "RATE_LIMITED", "UNAVAILABLE"):
        return "transient"
    return "unknown"
