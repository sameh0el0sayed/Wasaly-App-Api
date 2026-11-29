"""Marks the current asyncio task tree as a stress-test run: every outbound side effect (PCC events, traffic API, live activity) is skipped."""
from contextvars import ContextVar

is_test_ctx: ContextVar[bool] = ContextVar("is_test_ctx", default=False)
