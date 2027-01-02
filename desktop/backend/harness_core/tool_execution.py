"""Bounded tool calls. A deadline ends the wait, never forcibly kills Python code."""
from __future__ import annotations

from contextvars import ContextVar, copy_context
from copy import deepcopy
from dataclasses import dataclass, field, replace
from threading import Event, Lock, Thread
from time import monotonic
from typing import Any

from src.core.runtime_adapter import bind_project

from .tool_registry import ToolContext, ToolDef


class ToolInterrupted(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


@dataclass
class _Run:
    deadline: float
    writes: bool
    wake: Event = field(default_factory=Event)
    stopped: str = ""
    committing: bool = False
    finished: bool = False
    error: BaseException | None = None
    result: Any = None

    def check(self) -> None:
        if not self.committing and monotonic() >= self.deadline and not self.stopped:
            self.stopped = "TOOL_TIMEOUT"
        if self.stopped:
            reason = "工具执行超时" if self.stopped == "TOOL_TIMEOUT" else "会话已取消"
            if self.writes:
                reason += "，请核对工程和任务记录，勿自动重复提交"
            raise ToolInterrupted(self.stopped, reason)


# Retain the slot until the worker actually exits, even after the waiter leaves.
_MAX_RUNNING = 8
_lock = Lock()
_active: dict[tuple[str, str, str], _Run] = {}
_current: ContextVar[_Run | None] = ContextVar("active_tool_run", default=None)


def check_tool_active() -> None:
    if run := _current.get():
        with _lock:
            run.check()


def begin_tool_commit() -> None:
    """The last cancellable point, immediately before an irreversible operation."""
    if run := _current.get():
        with _lock:
            run.check()
            run.committing = True


def cancel_session_tools(project_id: str, session_id: str) -> None:
    with _lock:
        for (pid, sid, _), run in _active.items():
            if (pid, sid) == (project_id, session_id) and not run.committing and not run.stopped:
                run.stopped = "TOOL_CANCELLED"
                run.wake.set()


def run_handler(tool: ToolDef, ctx: ToolContext, args: dict[str, Any], *,
                call_id: str, timeout_s: float, writes: bool) -> Any:
    run = _Run(monotonic() + timeout_s, writes)
    key = (ctx.project_id, ctx.session_id or "", call_id)
    local = replace(ctx, extra=deepcopy(ctx.extra), approved_call_ids=set(ctx.approved_call_ids))
    # Keep per-session tool visibility private until the call has succeeded.
    if ctx.agent_tools is not None:
        local.agent_tools = deepcopy(ctx.agent_tools, {id(ctx.agent_tools.registry): ctx.agent_tools.registry})
    context = copy_context()

    def worker() -> None:
        try:
            _current.set(run)
            with bind_project(ctx.project_id):
                check_tool_active()
                run.result = tool.handler(local, deepcopy(args))
        except BaseException as exc:
            run.error = exc
        finally:
            with _lock:
                if not run.committing and monotonic() >= run.deadline and not run.stopped:
                    run.stopped = "TOOL_TIMEOUT"
                run.finished = True
                del _active[key]
                run.wake.set()

    with _lock:
        if len(_active) >= _MAX_RUNNING or key in _active or (
            writes and any(k[0] == ctx.project_id and v.writes for k, v in _active.items())
        ):
            raise ToolInterrupted("TOOL_BUSY", "工具执行资源正忙或工程仍有写入任务，请核对任务状态。")
        _active[key] = run
    try:
        Thread(target=context.run, args=(worker,), name=f"ud-tool-{tool.name}", daemon=True).start()
    except BaseException:
        with _lock:
            del _active[key]
        raise
    run.wake.wait(max(0.0, run.deadline - monotonic()))
    with _lock:
        if not run.finished and not run.stopped:
            run.stopped = "TOOL_TIMEOUT"
        if run.stopped:
            run.check()
    if run.error is not None:
        raise run.error
    ctx.extra.clear()
    ctx.extra.update(local.extra)
    if ctx.agent_tools is not None and local.agent_tools is not None:
        vars(ctx.agent_tools).update(vars(local.agent_tools))
    return run.result
