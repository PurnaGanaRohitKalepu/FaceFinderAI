from collections import defaultdict, deque
import threading
import time

from fastapi import HTTPException, Request, status
import redis

from app.core.config import get_settings


class InMemoryRateLimiter:
    """Thread-safe sliding window rate limiter fallback when Redis is unavailable."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, max_requests: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            q = self._buckets[key]
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= max_requests:
                retry_after = max(1, int(window_seconds - (now - q[0])))
                return False, retry_after
            q.append(now)
            return True, 0


_fallback_limiter = InMemoryRateLimiter()


def rate_limit(scope: str, max_requests: int, window_seconds: int = 60):
    """FastAPI dependency enforcing per-IP sliding-window rate limits (Redis + fallback)."""

    def _dependency(request: Request) -> None:
        client_ip = request.client.host if request.client else "unknown"
        key = f"rl:{scope}:{client_ip}"
        settings = get_settings()

        allowed = True
        retry_after = 0

        use_redis = bool(settings.redis_url) and not (
            settings.app_env == "production" and "localhost" in settings.redis_url
        )
        if use_redis:
            try:
                client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=0.5)
                pipe = client.pipeline()
                pipe.incr(key)
                pipe.expire(key, window_seconds, nx=True)
                count, _ = pipe.execute()
                if int(count) > max_requests:
                    ttl = client.ttl(key)
                    allowed = False
                    retry_after = max(1, int(ttl if ttl and ttl > 0 else window_seconds))
            except Exception:
                allowed, retry_after = _fallback_limiter.check(key, max_requests, window_seconds)
        else:
            allowed, retry_after = _fallback_limiter.check(key, max_requests, window_seconds)

        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Please try again shortly.",
                headers={"Retry-After": str(retry_after)},
            )

    return _dependency
