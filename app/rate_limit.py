from enum import StrEnum


class RateLimitDecision(StrEnum):
    ALLOWED = "allowed"
    COOLDOWN = "cooldown"
    TOO_MANY_ACTIVE_JOBS = "too_many_active_jobs"


class RateLimiter:
    def __init__(self, redis, cooldown_seconds: int, max_active_jobs_per_user: int) -> None:
        self.redis = redis
        self.cooldown_seconds = cooldown_seconds
        self.max_active_jobs_per_user = max_active_jobs_per_user

    async def check_user(self, user_id: int) -> RateLimitDecision:
        was_set = await self.redis.set(
            self._cooldown_key(user_id),
            1,
            ex=self.cooldown_seconds,
            nx=True,
        )
        return RateLimitDecision.ALLOWED if was_set else RateLimitDecision.COOLDOWN

    async def check_active_jobs(self, user_id: int) -> RateLimitDecision:
        value = await self.redis.get(self._active_key(user_id))
        if value is not None and int(value) >= self.max_active_jobs_per_user:
            return RateLimitDecision.TOO_MANY_ACTIVE_JOBS
        return RateLimitDecision.ALLOWED

    async def reserve_job(self, user_id: int) -> None:
        value = await self.redis.incr(self._active_key(user_id))
        if value == 1:
            await self.redis.expire(self._active_key(user_id), 3600)

    async def release_job(self, user_id: int) -> None:
        value = await self.redis.decr(self._active_key(user_id))
        if value < 0:
            await self.redis.set(self._active_key(user_id), 0, ex=3600)

    @staticmethod
    def _cooldown_key(user_id: int) -> str:
        return f"rate:user:{user_id}:cooldown"

    @staticmethod
    def _active_key(user_id: int) -> str:
        return f"rate:user:{user_id}:active"
