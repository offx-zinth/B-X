"""Background Connector Sync Scheduler.

Runs as a lightweight asyncio background loop inside FastAPI lifespan so
connectors configured with `sync_mode` of `hourly` or `daily` genuinely sync on
schedule, update `next_sync_at`, record `integration_runs` with `trigger="scheduled"`,
and snapshot BI time-series metrics.
"""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone

from ..core.store import scan

_TASK: asyncio.Task | None = None
_LAST_TICK: str | None = None
_RUNS_TRIGGERED: int = 0
_STOP = False


def status() -> dict:
    return {
        "running": bool(_TASK is not None and not _TASK.done()),
        "last_tick_at": _LAST_TICK,
        "scheduled_runs_triggered": _RUNS_TRIGGERED,
    }


def _run_due_syncs_locked() -> int:
    global _LAST_TICK, _RUNS_TRIGGERED
    now = datetime.now(timezone.utc)
    _LAST_TICK = now.isoformat()
    triggered = 0
    try:
        from ..routers.integrations import sync_connector_internal
        from ..services import connectors as live_conn
        conns = scan("integrations")
    except Exception:
        return 0

    for c in conns:
        if not c.get("enabled", True):
            continue
        mode = str(c.get("sync_mode") or "manual")
        if mode not in ("every_15m", "hourly", "daily"):
            continue
        if c.get("provider_key") not in live_conn.LIVE_FETCHERS:
            continue
        next_at = c.get("next_sync_at")
        due = False
        if not next_at:
            due = False  # Don't spam immediately on uninitialized rows without next_sync_at
        else:
            try:
                due_dt = datetime.fromisoformat(str(next_at).replace("Z", "+00:00"))
                due = due_dt <= now
            except Exception:
                due = False
        if not due:
            continue
        ctx = {
            "tenant_id": c["tenant_id"],
            "user_id": "scheduler:bx",
            "email": "scheduler@bx-nexus.internal",
            "role": "Admin",
        }
        try:
            sync_connector_internal(ctx, c["id"], trigger="scheduled")
            triggered += 1
            _RUNS_TRIGGERED += 1
        except Exception as exc:
            print(f"[scheduler] scheduled sync failed for {c.get('id')}: {exc}", flush=True)
    return triggered


def run_due_syncs_once() -> int:
    """Synchronously check all connectors and run any due scheduled live syncs."""
    from ..core import store
    try:
        pool = store._connect()
    except RuntimeError:
        return 0
    if pool is not None:
        with pool.connection() as lock_conn:
            with lock_conn.transaction():
                locked = lock_conn.execute("SELECT pg_try_advisory_lock(8842101)").fetchone()[0]
            if not locked:
                return 0
            try:
                return _run_due_syncs_locked()
            finally:
                try:
                    with lock_conn.transaction():
                        lock_conn.execute("SELECT pg_advisory_unlock(8842101)")
                except Exception:
                    pass
    return _run_due_syncs_locked()


async def _loop(interval_seconds: int = 60) -> None:
    while not _STOP:
        try:
            await asyncio.sleep(interval_seconds)
            if _STOP:
                break
            await asyncio.to_thread(run_due_syncs_once)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            print(f"[scheduler] tick error: {exc}", flush=True)


def start(interval_seconds: int = 60) -> None:
    global _TASK, _STOP
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    if _TASK is not None and not _TASK.done():
        return
    _STOP = False
    _TASK = asyncio.create_task(_loop(interval_seconds))


async def stop() -> None:
    global _TASK, _STOP
    _STOP = True
    if _TASK is not None and not _TASK.done():
        _TASK.cancel()
        try:
            await _TASK
        except asyncio.CancelledError:
            pass
    _TASK = None
