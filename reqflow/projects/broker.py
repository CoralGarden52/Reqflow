"""Confirmed RabbitMQ delivery; SQLite jobs remain authoritative."""
import json

QUEUES = {"document": "documents", "wiki": "wiki", "query": "wiki",
          "governance": "governance", "notification": "notifications"}


class RabbitBroker:
    def __init__(self, url, namespace, prefetch=2):
        self.url, self.namespace, self.prefetch = url, namespace, prefetch
        self.connection = None
        self.channel = None
        self.queues = {}

    async def open(self):
        import aio_pika

        self.connection = await aio_pika.connect_robust(self.url, timeout=5, heartbeat=30)
        self.channel = await self.connection.channel(publisher_confirms=True, on_return_raises=True)
        await self.channel.set_qos(prefetch_count=self.prefetch)
        dead = await self.channel.declare_exchange(f"reqflow.{self.namespace}.dead", aio_pika.ExchangeType.DIRECT, durable=True)
        for category in sorted(set(QUEUES.values())):
            name = f"reqflow.{self.namespace}.{category}"
            self.queues[category] = await self.channel.declare_queue(name, durable=True,
                arguments={"x-dead-letter-exchange": dead.name})
            dead_queue = await self.channel.declare_queue(name + ".dead", durable=True)
            await dead_queue.bind(dead, routing_key=name)

    async def publish(self, job):
        import aio_pika

        await self.channel.default_exchange.publish(aio_pika.Message(
            body=json.dumps({"job_id": job["job_id"]}).encode(), message_id=job["job_id"],
            content_type="application/json", delivery_mode=aio_pika.DeliveryMode.PERSISTENT),
            routing_key=self.queues[QUEUES[job["kind"]]].name, mandatory=True, timeout=5)

    async def close(self):
        if self.connection is not None:
            await self.connection.close()
