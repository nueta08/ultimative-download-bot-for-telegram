from app.models import DownloadJob, JobStatus, MediaSelection


class RedisQueue:
    queue_key = "download_jobs"

    def __init__(self, redis, job_ttl_seconds: int) -> None:
        self.redis = redis
        self.job_ttl_seconds = job_ttl_seconds

    async def enqueue(self, job: DownloadJob) -> None:
        await self.redis.setex(
            self._job_key(job.job_id),
            self.job_ttl_seconds,
            job.model_dump_json(),
        )
        await self.redis.setex(
            self._status_key(job.job_id),
            self.job_ttl_seconds,
            JobStatus.QUEUED.value,
        )
        await self.redis.rpush(self.queue_key, job.job_id)

    async def pop(self, timeout_seconds: int = 30) -> DownloadJob | None:
        result = await self.redis.blpop(self.queue_key, timeout=timeout_seconds)
        if result is None:
            return None
        _queue_name, job_id = result
        if isinstance(job_id, bytes):
            job_id = job_id.decode()
        payload = await self.redis.get(self._job_key(str(job_id)))
        if payload is None:
            return None
        if isinstance(payload, bytes):
            payload = payload.decode()
        return DownloadJob.model_validate_json(payload)

    async def size(self) -> int:
        return int(await self.redis.llen(self.queue_key))

    async def set_status(self, job_id: str, status: JobStatus) -> None:
        await self.redis.setex(self._status_key(job_id), self.job_ttl_seconds, status.value)

    async def get_status(self, job_id: str) -> JobStatus | None:
        value = await self.redis.get(self._status_key(job_id))
        if value is None:
            return None
        if isinstance(value, bytes):
            value = value.decode()
        return JobStatus(str(value))

    async def save_selection(self, selection: MediaSelection) -> None:
        await self.redis.setex(
            self._selection_key(selection.selection_id),
            self.job_ttl_seconds,
            selection.model_dump_json(),
        )

    async def get_selection(self, selection_id: str) -> MediaSelection | None:
        payload = await self.redis.get(self._selection_key(selection_id))
        if payload is None:
            return None
        if isinstance(payload, bytes):
            payload = payload.decode()
        return MediaSelection.model_validate_json(payload)

    async def delete_selection(self, selection_id: str) -> None:
        await self.redis.delete(self._selection_key(selection_id))

    async def cancel_user_jobs(self, user_id: int) -> int:
        """Отменяет все задачи пользователя в очереди и помечает активные как отмененные."""
        cancelled_count = 0

        # Получаем все job_id из очереди
        queue_jobs = await self.redis.lrange(self.queue_key, 0, -1)

        for job_id_bytes in queue_jobs:
            job_id = job_id_bytes.decode() if isinstance(job_id_bytes, bytes) else job_id_bytes
            payload = await self.redis.get(self._job_key(job_id))
            if payload is None:
                continue

            if isinstance(payload, bytes):
                payload = payload.decode()

            job = DownloadJob.model_validate_json(payload)
            if job.user_id == user_id:
                # Удаляем из очереди
                await self.redis.lrem(self.queue_key, 0, job_id)
                # Помечаем как отмененную
                await self.set_status(job_id, JobStatus.FAILED)
                cancelled_count += 1

        # Также помечаем активные задачи пользователя как отмененные
        # (они уже обрабатываются worker'ом, но мы можем пометить их статус)
        cursor = 0
        while True:
            cursor, keys = await self.redis.scan(cursor, match="job:*:status", count=100)
            for key in keys:
                key_str = key.decode() if isinstance(key, bytes) else key
                job_id = key_str.replace("job:", "").replace(":status", "")

                status_value = await self.redis.get(key)
                if status_value is None:
                    continue

                status_str = (
                    status_value.decode() if isinstance(status_value, bytes) else status_value
                )
                status = JobStatus(status_str)

                if status == JobStatus.RUNNING:
                    payload = await self.redis.get(self._job_key(job_id))
                    if payload:
                        if isinstance(payload, bytes):
                            payload = payload.decode()
                        job = DownloadJob.model_validate_json(payload)
                        if job.user_id == user_id:
                            await self.set_status(job_id, JobStatus.FAILED)
                            cancelled_count += 1

            if cursor == 0:
                break

        return cancelled_count

    @staticmethod
    def _job_key(job_id: str) -> str:
        return f"job:{job_id}"

    @staticmethod
    def _status_key(job_id: str) -> str:
        return f"job:{job_id}:status"

    async def set_progress(self, job_id: str, progress: int) -> None:
        await self.redis.setex(self._progress_key(job_id), self.job_ttl_seconds, str(progress))

    async def get_progress(self, job_id: str) -> int | None:
        value = await self.redis.get(self._progress_key(job_id))
        if value is None:
            return None
        if isinstance(value, bytes):
            value = value.decode()
        return int(value)

    @staticmethod
    def _selection_key(selection_id: str) -> str:
        return f"selection:{selection_id}"

    @staticmethod
    def _progress_key(job_id: str) -> str:
        return f"job:{job_id}:progress"
