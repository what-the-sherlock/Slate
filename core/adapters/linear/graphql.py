"""One way to call Linear's GraphQL API, shared by sync and actions (ADR-0047).

Linear reports GraphQL errors (rate limits, unknown ids, missing scopes) as an ``errors``
list, usually with HTTP **400**. Mapping the status alone turned a rate limit into a
permanent failure, so the body is read first and its codes decide. An error that isn't
recognised stays an error: it must never be read as "not found", because that would report
a lost write as never applied.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from core.adapters.oauth.api import ProviderApi
from core.adapters.oauth.jsonutil import obj, objs
from core.domain.errors import (
    AppError,
    ConnectorError,
    NeedsCapability,
    NotFound,
    OutcomeUnknown,
    RateLimited,
    ReconnectRequired,
    ValidationFailed,
)

URL = "https://api.linear.app/graphql"
HOSTS = frozenset({"api.linear.app"})
NAME = "Linear"
RATE_LIMIT_WAIT_S = 60


class LinearGraphQL:
    def __init__(self, api: ProviderApi | None = None) -> None:
        self._api = api or ProviderApi(NAME, HOSTS)

    async def run(
        self, token: str, query: str, variables: Mapping[str, Any], *, capability: str | None = None
    ) -> dict[str, Any]:  # reason: GraphQL data is JSON
        """Run a query, or a write when ``capability`` names the permission it needs: a
        write is sent once, and a lost reply is OutcomeUnknown."""
        write = capability is not None
        body = obj(
            await self._api.post(
                token, URL, json={"query": query, "variables": dict(variables)},
                idempotent=not write, errors_in_body=True,
            )
        )  # fmt: skip
        errors = objs(body.get("errors"))
        if errors:
            raise graphql_error(errors[0], capability)
        return obj(body.get("data"))


def graphql_error(err: Mapping[str, Any], capability: str | None) -> AppError:
    ext = obj(err.get("extensions"))
    code = str(ext.get("code") or "").upper()
    message = str(err.get("message") or "").lower()
    if code == "RATELIMITED":
        return RateLimited(
            "Linear's rate limit was reached. Try again in a minute.",
            retry_after_s=RATE_LIMIT_WAIT_S,
        )
    if code == "AUTHENTICATION_ERROR":
        return ReconnectRequired("Linear no longer accepts Slate's access.", connector=NAME)
    if code == "ENTITY_NOT_FOUND" or message.startswith("entity not found"):
        return NotFound("Linear has no such item.")
    if code == "FORBIDDEN" or "invalid scope" in message:
        if capability is not None:
            return NeedsCapability(
                "Linear hasn't allowed Slate to make this change yet.",
                connector="linear", capability=capability,
            )  # fmt: skip
        return ConnectorError(
            "Linear refused access to that. Reconnect and allow every permission.",
            retryable=False, connector=NAME,
        )  # fmt: skip
    if code == "INTERNAL_SERVER_ERROR" and capability is not None:
        return OutcomeUnknown("Linear didn't confirm the change.")
    if code in ("INPUT_ERROR", "INVALID_INPUT", "BAD_USER_INPUT"):
        return ValidationFailed("Linear refused one of the fields. Edit it and try again.")
    return ConnectorError(
        f"Linear refused the request ({code or 'error'}).", retryable=False, connector=NAME
    )
