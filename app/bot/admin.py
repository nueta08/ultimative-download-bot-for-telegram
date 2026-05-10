from __future__ import annotations


class AdminService:
    users_key = "bot:users"
    admins_key = "bot:admins"

    def __init__(self, redis, config_admin_ids: list[int]) -> None:
        self.redis = redis
        self.config_admin_ids = set(config_admin_ids)

    async def track_user(self, user_id: int) -> None:
        await self.redis.sadd(self.users_key, user_id)

    async def count_users(self) -> int:
        return int(await self.redis.scard(self.users_key))

    async def is_admin(self, user_id: int) -> bool:
        if user_id in self.config_admin_ids:
            return True
        return bool(await self.redis.sismember(self.admins_key, user_id))

    async def list_admins(self) -> tuple[list[int], list[int]]:
        raw = await self.redis.smembers(self.admins_key)
        dynamic = sorted(int(value) for value in raw)
        config = sorted(self.config_admin_ids)
        return config, dynamic

    async def add_admin(self, user_id: int) -> bool:
        if user_id in self.config_admin_ids:
            return False
        added = await self.redis.sadd(self.admins_key, user_id)
        return bool(added)

    async def remove_admin(self, user_id: int) -> tuple[bool, bool]:
        if user_id in self.config_admin_ids:
            return False, True
        removed = await self.redis.srem(self.admins_key, user_id)
        return bool(removed), False
