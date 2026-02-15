from __future__ import annotations

import contextlib
import uuid
from dataclasses import dataclass

from redis import Redis


_RELEASE_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
else
    return 0
end
"""


@dataclass
class LockResult:
    acquired: bool
    key: str
    token: str


def acquire_lock(redis_client: Redis, key: str, ttl_seconds: int) -> LockResult:
    token = str(uuid.uuid4())
    acquired = bool(redis_client.set(key, token, nx=True, ex=ttl_seconds))
    return LockResult(acquired=acquired, key=key, token=token)


def release_lock(redis_client: Redis, lock_result: LockResult) -> None:
    redis_client.eval(_RELEASE_SCRIPT, 1, lock_result.key, lock_result.token)


@contextlib.contextmanager
def order_lock(redis_client: Redis, order_id: str, ttl_seconds: int):
    key = f"lock:order:{order_id}"
    lock_result = acquire_lock(redis_client, key=key, ttl_seconds=ttl_seconds)
    try:
        yield lock_result.acquired
    finally:
        if lock_result.acquired:
            release_lock(redis_client, lock_result)
