"""Shared FastAPI dependencies and SSE streaming helpers for Desktop Sidecar."""

from __future__ import annotations

from collections.abc import AsyncIterable, Iterable
import hmac
import inspect
import json
import os
from typing import Any

from fastapi import Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from src.core.runtime_adapter import get_active_project_id


def _token_matches(candidate: str | None, expected: str) -> bool:
    """Constant-time token comparison using hmac.compare_digest."""
    if not candidate or not expected:
        return False
    return hmac.compare_digest(candidate.strip().encode("utf-8"), expected.encode("utf-8"))


def is_valid_session_token_request(request: Request) -> bool:
    """Return True if the request carries a valid desktop session token (or if UD_SESSION_TOKEN is unset)."""
    expected = os.environ.get("UD_SESSION_TOKEN", "").strip()
    if not expected:
        return True

    if _token_matches(request.headers.get("X-UD-Token"), expected):
        return True
    if _token_matches(request.headers.get("X-UD-Session-Token"), expected):
        return True
    if _token_matches(request.headers.get("x-ud-token"), expected):
        return True
    if _token_matches(request.headers.get("x-ud-session-token"), expected):
        return True

    auth_header = (request.headers.get("Authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        if _token_matches(auth_header[7:].strip(), expected):
            return True

    if _token_matches(request.query_params.get("token"), expected):
        return True

    return False


def verify_session_token(
    request: Request,
    x_ud_token: str | None = Header(default=None, alias="X-UD-Token"),
    x_ud_session_token: str | None = Header(default=None, alias="X-UD-Session-Token"),
    token: str | None = Query(default=None),
) -> bool:
    """Verify desktop session token when UD_SESSION_TOKEN is configured in env.

    When UD_SESSION_TOKEN is unset or empty (local dev / pytest TestClient default),
    all loopback requests are permitted.
    """
    expected = os.environ.get("UD_SESSION_TOKEN", "").strip()
    if not expected:
        return True

    # Check X-UD-Token, X-UD-Session-Token, ?token=, Authorization: Bearer, and lowercase fallbacks
    if (
        _token_matches(x_ud_token, expected)
        or _token_matches(x_ud_session_token, expected)
        or _token_matches(token, expected)
        or is_valid_session_token_request(request)
    ):
        return True

    raise HTTPException(status_code=401, detail="未授权的桌面会话请求")


def get_current_project_id() -> str:
    """Return the active project workspace ID."""
    return get_active_project_id()


def format_sse_data(item: Any) -> str:
    """Format an arbitrary payload into a valid SSE `data: <json>\\n\\n` frame."""
    if isinstance(item, bytes):
        item = item.decode("utf-8", errors="replace")

    if isinstance(item, str):
        stripped = item.strip()
        if stripped.startswith("data:") or stripped.startswith("event:") or stripped.startswith(":"):
            return stripped + "\n\n"
        if (stripped.startswith("{") and stripped.endswith("}")) or (
            stripped.startswith("[") and stripped.endswith("]")
        ):
            try:
                json.loads(stripped)
                return f"data: {stripped}\n\n"
            except Exception:
                pass
        payload = json.dumps({"type": "token", "content": item, "token": item}, ensure_ascii=False)
        return f"data: {payload}\n\n"

    try:
        payload = json.dumps(item, ensure_ascii=False, default=str)
    except Exception:
        payload = json.dumps({"type": "token", "content": str(item)}, ensure_ascii=False)
    return f"data: {payload}\n\n"


def sse_response(generator: AsyncIterable[Any] | Iterable[Any]) -> StreamingResponse:
    """Wrap a sync or async generator into an SSE StreamingResponse."""

    async def _async_wrapper():
        try:
            if inspect.isasyncgen(generator) or hasattr(generator, "__aiter__"):
                async for item in generator:  # type: ignore[union-attr]
                    if item is not None:
                        yield format_sse_data(item)
            else:
                for item in generator:  # type: ignore[union-attr]
                    if item is not None:
                        yield format_sse_data(item)
        except Exception as exc:
            err_payload = json.dumps(
                {"type": "error", "error": str(exc), "message": f"流式输出中断: {exc}"},
                ensure_ascii=False,
            )
            yield f"data: {err_payload}\n\n"

    return StreamingResponse(
        _async_wrapper(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
