import pytest_asyncio
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from mongomock_motor import AsyncMongoMockClient

from healthbridge.app import create_app
from healthbridge.config import Settings


@pytest_asyncio.fixture
async def client():
    app = create_app(
        Settings(
            mongo_uri="mongodb://not-used",
            mongo_database="healthbridge_test",
            auth_disabled=True,
        ),
        mongo_client_factory=lambda _: AsyncMongoMockClient(),
    )
    async with LifespanManager(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client
