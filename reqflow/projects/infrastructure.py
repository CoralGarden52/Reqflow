"""Optional Redis read cache and cross-process project invalidations."""
import asyncio
import hashlib
import json
import os
import time
from uuid import uuid4

from reqflow.utils.log import logger


class ProjectInfrastructure:
    def __init__(self, store, redis_url=None):
        self.store = store
        self.redis_url = redis_url if redis_url is not None else os.getenv("REQFLOW_REDIS_URL")
        self.cache = None
        self.bus = None
        self.tasks = []
        self.loop = None
        self.queue = asyncio.Queue(maxsize=256)
        self.origin = uuid4().hex
        self.hits = 0
        self.misses = 0
        self.cache_retry_at = 0
        if self.redis_url:
            import redis
            import redis.asyncio
            from redis.backoff import NoBackoff
            from redis.retry import Retry

            self.cache = redis.Redis.from_url(self.redis_url, socket_connect_timeout=.2,
                                             socket_timeout=.2, decode_responses=True, retry=Retry(NoBackoff(), 0))
            self.bus = redis.asyncio.Redis.from_url(self.redis_url, socket_connect_timeout=1,
                                                   socket_timeout=2, decode_responses=True)
        namespace, _ = self.store.cache_stamp()
        self.channel = f"reqflow:projects:{namespace}"

    def start(self):
        if self.bus is None or self.tasks:
            return
        self.loop = asyncio.get_running_loop()
        self.store.updates.forward = self.publish
        self.tasks = [asyncio.create_task(self.listen()), asyncio.create_task(self.send())]

    def publish(self):
        def enqueue():
            if not self.queue.full():
                self.queue.put_nowait(self.origin)
        self.loop.call_soon_threadsafe(enqueue)

    async def listen(self):
        from redis.exceptions import RedisError

        while True:
            try:
                async with self.bus.pubsub() as subscription:
                    await subscription.subscribe(self.channel)
                    async for message in subscription.listen():
                        if message["type"] == "message" and message["data"] != self.origin:
                            self.store.updates.publish(remote=True)
            except RedisError:
                logger.warning("Project Redis subscription unavailable; SSE cursor catch-up remains enabled")
                await asyncio.sleep(1)

    async def send(self):
        from redis.exceptions import RedisError

        while True:
            origin = await self.queue.get()
            try:
                await self.bus.publish(self.channel, origin)
            except RedisError:
                logger.warning("Project Redis invalidation unavailable; clients can catch up from the database")
            finally:
                self.queue.task_done()

    def read(self, method, *args):
        return self.read_at(self.store.cache_stamp(), method, *args)

    def read_at(self, stamp, method, *args):
        if self.cache is None or time.monotonic() < self.cache_retry_at:
            return method(*args)
        from redis.exceptions import RedisError

        namespace, revision = stamp
        digest = hashlib.sha256(json.dumps([method.__name__, args], sort_keys=True).encode()).hexdigest()
        key = f"reqflow:cache:{namespace}:{revision}:{digest}"
        try:
            value = self.cache.get(key)
        except RedisError:
            self.cache_retry_at = time.monotonic() + 5
            logger.warning("Project Redis cache unavailable; reading the database")
            return method(*args)
        if value is not None:
            self.hits += 1
            return json.loads(value)
        self.misses += 1
        result = method(*args)
        try:
            self.cache.set(key, json.dumps(result, ensure_ascii=False), ex=30)
        except RedisError:
            logger.warning("Project Redis cache write unavailable")
        return result

    async def close(self):
        self.store.updates.forward = None
        for task in self.tasks:
            task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()
        if self.bus is not None:
            await self.bus.aclose()
        if self.cache is not None:
            await asyncio.to_thread(self.cache.close)
