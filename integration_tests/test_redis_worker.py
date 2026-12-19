import asyncio
import os
import typing
import uuid

from modern_di import Container, Group, Scope, providers
from taskiq import TaskiqMessage
from taskiq.receiver import Receiver
from taskiq_redis import ListQueueBroker, RedisAsyncResultBackend

from modern_di_taskiq import FromDI, setup_di


async def test_redis_worker_resolves_and_finalizes_resources() -> None:
    url = os.environ["TASKIQ_TEST_REDIS_URL"]
    queue = f"di-{uuid.uuid4().hex}"

    class Root:
        pass

    class Resource:
        def __init__(self, root: Root, message: TaskiqMessage) -> None:
            self.root = root
            self.message = message

    finalized: list[Resource] = []
    root_closed: list[Root] = []
    resolved: dict[str, Resource] = {}

    class Dependencies(Group):
        root = providers.Factory(Root, scope=Scope.APP, cache=providers.CacheSettings(finalizer=root_closed.append))
        resource = providers.Factory(
            Resource,
            scope=Scope.REQUEST,
            cache=providers.CacheSettings(finalizer=finalized.append),
        )

    worker = ListQueueBroker(url, queue_name=queue).with_result_backend(RedisAsyncResultBackend(url))
    worker.is_worker_process = True
    client = ListQueueBroker(url, queue_name=queue).with_result_backend(RedisAsyncResultBackend(url))
    container = Container(groups=[Dependencies])
    container.close_sync()
    setup_di(worker, container)

    @worker.task(task_name="integration.work")
    async def work(label: str, resource: typing.Annotated[Resource, FromDI(Resource)]) -> str:
        resolved[label] = resource
        if label == "fail":
            msg = "task failure"
            raise ValueError(msg)
        return label

    @client.task(task_name="integration.work")
    async def submit(label: str) -> str:
        return label

    finish = asyncio.Event()
    receiver = Receiver(worker, max_async_tasks=2)
    listener = asyncio.create_task(receiver.listen(finish))
    await client.startup()
    try:
        success, failure = await asyncio.gather(submit.kiq("success"), submit.kiq("fail"))
        success_result, failure_result = await asyncio.wait_for(
            asyncio.gather(success.wait_result(), failure.wait_result()), timeout=20
        )
        assert success_result.return_value == "success"
        assert failure_result.is_err
        assert isinstance(failure_result.error, ValueError)
        assert resolved["success"].message.task_id == success.task_id
        assert resolved["fail"].message.task_id == failure.task_id
        assert resolved["success"] is not resolved["fail"]
        assert resolved["success"].root is resolved["fail"].root
        assert {id(resource) for resource in finalized} == {id(resource) for resource in resolved.values()}
        assert root_closed == []
    finally:
        finish.set()
        try:
            await asyncio.wait_for(listener, timeout=15)
        finally:
            await worker.shutdown()
            await client.shutdown()

    assert container.closed
    assert root_closed == [resolved["success"].root]
