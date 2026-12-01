"""ToolModel over OpenAI function calling (ADR-0046): strict JSON schemas, one call at a
time (``parallel_tool_calls=False``), temperature 0.1.

The only module besides ``chat.py`` that imports the OpenAI SDK for chat (rule 6). The SDK
retries the request itself; vendor errors become domain errors. Never logs prompts,
arguments or output (they hold document text).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import openai
from openai import AsyncOpenAI

from core.adapters.openai.chat import DEFAULT_MODEL, MAX_RETRIES, TIMEOUT
from core.domain.agent import AgentMessage, ToolCall, ToolSpec, ToolTurn
from core.domain.chat import Usage
from core.domain.errors import RateLimited, UpstreamUnavailable


class OpenAIToolModel:
    def __init__(
        self, api_key: str, *, model: str = DEFAULT_MODEL, client: AsyncOpenAI | None = None
    ) -> None:
        self._model = model
        self._client = client or AsyncOpenAI(
            api_key=api_key, timeout=TIMEOUT, max_retries=MAX_RETRIES
        )

    @property
    def model(self) -> str:
        return self._model

    async def complete(
        self, messages: Sequence[AgentMessage], tools: Sequence[ToolSpec], *, max_tokens: int,
        allow_tools: bool = True,
    ) -> tuple[ToolTurn, Usage]:  # fmt: skip
        payload: list[Any] = [_message(m) for m in messages]
        specs: list[Any] = [_tool(t) for t in tools]
        try:
            response = await self._client.chat.completions.create(
                model=self._model,
                messages=payload,
                max_tokens=max_tokens,
                temperature=0.1,
                tools=specs if specs else openai.omit,
                parallel_tool_calls=False if specs else openai.omit,
                tool_choice="none" if specs and not allow_tools else openai.omit,
            )
        except openai.RateLimitError as e:
            raise RateLimited("The AI service is busy. Try again shortly.") from e
        except (openai.AuthenticationError, openai.BadRequestError) as e:
            err = UpstreamUnavailable(f"The AI service rejected the request ({e.status_code}).")
            err.retryable = False
            raise err from e
        except (openai.APITimeoutError, openai.APIConnectionError, openai.InternalServerError) as e:
            raise UpstreamUnavailable("The AI service is unavailable right now.") from e
        except openai.APIStatusError as e:
            raise UpstreamUnavailable(f"The AI service failed ({e.status_code}).") from e
        choice = response.choices[0].message
        calls = tuple(
            ToolCall(id=c.id, name=c.function.name, arguments=c.function.arguments or "{}")
            for c in (choice.tool_calls or [])
            if c.type == "function"
        )
        used = response.usage
        usage = Usage(
            model=self._model,
            tokens_in=used.prompt_tokens if used else 0,
            tokens_out=used.completion_tokens if used else 0,
        )
        return ToolTurn(text=choice.content or "", calls=calls), usage


def _tool(t: ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": t.name, "description": t.description, "parameters": t.parameters,
            "strict": True,
        },
    }  # fmt: skip


def _message(m: AgentMessage) -> dict[str, Any]:
    if m.role == "tool":
        return {"role": "tool", "tool_call_id": m.call_id, "content": m.content}
    if m.role == "assistant" and m.calls:
        return {
            "role": "assistant",
            "content": m.content or None,
            "tool_calls": [
                {"id": c.id, "type": "function",
                 "function": {"name": c.name, "arguments": c.arguments}}
                for c in m.calls
            ],
        }  # fmt: skip
    return {"role": m.role, "content": m.content}
