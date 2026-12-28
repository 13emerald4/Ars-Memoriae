"""Shared LLM HTTP transport pooling and tolerant structured response parsing."""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import re
import weakref
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx

_REAL_ASYNC_CLIENT = httpx.AsyncClient
_REAL_ASYNC_CLIENT_POST = httpx.AsyncClient.post
_REAL_ASYNC_CLIENT_GET = httpx.AsyncClient.get

# Pooled clients per (event_loop, trust_env) for real runtime calls.
_POOLED_CLIENTS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[bool, httpx.AsyncClient]
] = weakref.WeakKeyDictionary()


class GradingUnavailable(RuntimeError):
    """Raised when grading cannot complete; callers degrade to manual (§4.3)."""

    def __init__(self, message: str = ""):
        super().__init__(message)
        self.message = str(message)


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model_used: str
    usage: dict[str, Any] | None = None


def _is_httpx_mocked(httpx_module: Any = httpx) -> bool:
    client_cls = getattr(httpx_module, "AsyncClient", None)
    if client_cls is not _REAL_ASYNC_CLIENT:
        return True
    return (
        getattr(client_cls, "post", None) is not _REAL_ASYNC_CLIENT_POST
        or getattr(client_cls, "get", None) is not _REAL_ASYNC_CLIENT_GET
    )


@asynccontextmanager
async def borrow_http_client(
    *,
    timeout: float,
    trust_env: bool,
    httpx_module: Any = httpx,
) -> AsyncIterator[httpx.AsyncClient]:
    """Yield a pooled AsyncClient in production, or a fresh instance when httpx is mocked."""
    if _is_httpx_mocked(httpx_module):
        async with httpx_module.AsyncClient(timeout=timeout, trust_env=trust_env) as client:
            yield client
        return

    loop = asyncio.get_running_loop()
    per_loop = _POOLED_CLIENTS.get(loop)
    if per_loop is None:
        per_loop = {}
        _POOLED_CLIENTS[loop] = per_loop
    client = per_loop.get(trust_env)
    if client is None or getattr(client, "is_closed", False):
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=10.0),
            trust_env=trust_env,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
        per_loop[trust_env] = client
    yield client


async def close_shared_http_clients() -> None:
    """Close pooled AsyncClients on app shutdown."""
    for per_loop in list(_POOLED_CLIENTS.values()):
        for client in list(per_loop.values()):
            with contextlib.suppress(Exception):
                await client.aclose()
    _POOLED_CLIENTS.clear()


def _close_unterminated_json(raw: str) -> str | None:
    """Best-effort repair when a model hit a token cap mid-JSON."""
    start = raw.find("{")
    if start == -1:
        return None
    s = raw[start:]
    stack: list[str] = []
    in_str = False
    escaped = False
    for ch in s:
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in ("}", "]") and stack and stack[-1] == ch:
            stack.pop()
    if in_str or not stack:
        return None
    return s.rstrip().rstrip(",") + "".join(reversed(stack))


def parse_json(raw: str) -> dict[str, Any]:
    """Tolerant JSON object extraction — strips think blocks and code fences."""
    if not raw:
        raise GradingUnavailable("empty response")
    text = raw.strip()
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    repaired = _close_unterminated_json(text)
    if repaired:
        try:
            parsed = json.loads(repaired)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    raise GradingUnavailable("unparseable grading response")


def parse_score(raw: Any) -> int:
    """Parse a finite 0-100 integer score, rejecting booleans and NaN/Inf."""
    if isinstance(raw, bool):
        raise GradingUnavailable(f"invalid score {raw!r}")
    if isinstance(raw, str):
        raw = raw.strip().rstrip("%").strip()
    try:
        score = float(raw)
    except (TypeError, ValueError):
        raise GradingUnavailable(f"invalid score {raw!r}") from None
    if not math.isfinite(score):
        raise GradingUnavailable(f"invalid non-finite score {raw!r}")
    return round(min(max(score, 0.0), 100.0))
