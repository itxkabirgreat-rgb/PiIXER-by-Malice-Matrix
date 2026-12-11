"""Cross-platform asyncio event loop factory compatible with psycopg v3 async."""

from __future__ import annotations

import asyncio


def create_selector_event_loop() -> asyncio.AbstractEventLoop:
    """Return a SelectorEventLoop instance required by psycopg async on Windows."""
    return asyncio.SelectorEventLoop()
