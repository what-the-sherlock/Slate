"""Domain error hierarchy.

Adapters translate vendor exceptions into these (``raise X(...) from e``); the API
maps each one to an RFC 9457 problem response in a single handler. ``code`` is the
stable identifier used in the problem ``type`` URI, so clients can rely on it.
"""

from __future__ import annotations

from collections.abc import Mapping


class AppError(Exception):
    """Base class for every expected, typed failure."""

    code: str = "app-error"
    title: str = "Application error"
    retryable: bool = False

    def __init__(self, detail: str, *, extra: Mapping[str, object] | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.extra: dict[str, object] = dict(extra or {})


class NotFound(AppError):
    code = "not-found"
    title = "Not found"


class PermissionDenied(AppError):
    code = "permission-denied"
    title = "Permission denied"


class Unauthenticated(AppError):
    code = "unauthenticated"
    title = "Authentication required"


class ValidationFailed(AppError):
    code = "validation-failed"
    title = "Validation failed"


class UnreadableFile(ValidationFailed):
    """A file that can't be read, and why: ``encrypted``, ``empty`` (no text layer),
    ``too_large`` or ``unreadable``. Still a ValidationFailed for existing callers."""

    def __init__(self, message: str, *, reason: str = "unreadable") -> None:
        super().__init__(message)
        self.reason = reason


class Conflict(AppError):
    code = "conflict"
    title = "Conflict"


class RateLimited(AppError):
    code = "rate-limited"
    title = "Too many requests"
    retryable = True

    def __init__(self, detail: str, *, retry_after_s: int | None = None) -> None:
        super().__init__(detail, extra={"retry_after_s": retry_after_s})
        self.retry_after_s = retry_after_s


class UpstreamUnavailable(AppError):
    code = "upstream-unavailable"
    title = "Upstream service unavailable"
    retryable = True


class OutcomeUnknown(UpstreamUnavailable):
    """A write was sent but its result never came back (timeout, network error, 5xx): the
    provider may or may not have applied it. Never retried blindly; the caller verifies by
    the write's idempotency key instead (ADR-0046)."""

    code = "outcome-unknown"
    title = "Outcome unknown"
    retryable = False


class BudgetExceeded(AppError):
    code = "budget-exceeded"
    title = "Monthly AI budget exceeded"


class ConnectorError(AppError):
    code = "connector-error"
    title = "Connector error"

    def __init__(self, detail: str, *, retryable: bool, connector: str) -> None:
        super().__init__(detail, extra={"connector": connector})
        self.retryable = retryable
        self.connector = connector


class ReconnectRequired(ConnectorError):
    """A connection's grant is gone for good (revoked, expired): the user must sign in
    again. Never retried (ADR-0032)."""

    code = "reconnect-required"
    title = "Reconnect needed"

    def __init__(self, detail: str, *, connector: str) -> None:
        super().__init__(detail, retryable=False, connector=connector)


class NeedsCapability(ConnectorError):
    """The connection can read but hasn't granted the scope this action needs; the user can
    grant it with incremental consent (ADR-0046)."""

    code = "needs-capability"
    title = "Permission needed"

    def __init__(self, detail: str, *, connector: str, capability: str) -> None:
        super().__init__(detail, retryable=False, connector=connector)
        self.capability = capability
        self.extra["capability"] = capability
