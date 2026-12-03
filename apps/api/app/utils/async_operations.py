"""Cancellation boundaries for bounded side effects that must be joined before release."""

import asyncio
from collections.abc import Callable, Coroutine
from functools import wraps
from typing import Any


def finish_before_exit[**P, T](
    operation: Callable[P, Coroutine[Any, Any, T]],
) -> Callable[P, Coroutine[Any, Any, T]]:
    """Delay caller cancellation until the operation and its durable bookkeeping finish."""

    @wraps(operation)
    async def joined(*args: P.args, **kwargs: P.kwargs) -> T:
        task = asyncio.create_task(operation(*args, **kwargs))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    continue
            if not task.cancelled():
                task.result()
            raise

    return joined


joined_thread = finish_before_exit(asyncio.to_thread)
