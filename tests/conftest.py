import socket

import aiohttp
import pytest_asyncio
from aiohttp import web

from bench.clients import CLIENTS, get_token
from server.app import create_app
from server.appkeys import HUB
from server.config import Config


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class RunningServer:
    """A real server on localhost with short heartbeat timings so tests run fast."""

    def __init__(self, db_path, **timings):
        self.db_path = str(db_path)
        self.port = free_port()
        self.timings = {"ping_interval": 0.5, "idle_timeout": 1.5, "poll_hold": 1.0, **timings}
        self.app = None
        self.runner = None

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def hub(self):
        return self.app[HUB]

    async def start(self) -> None:
        config = Config(host="127.0.0.1", port=self.port, db_path=self.db_path, **self.timings)
        self.app = create_app(config)
        self.runner = web.AppRunner(self.app)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", self.port).start()

    async def stop(self) -> None:
        if self.runner is not None:
            await self.runner.cleanup()
            self.runner = None


@pytest_asyncio.fixture
async def server(tmp_path):
    running = RunningServer(tmp_path / "chat.db")
    await running.start()
    yield running
    await running.stop()


@pytest_asyncio.fixture
async def http():
    async with aiohttp.ClientSession() as session:
        yield session


@pytest_asyncio.fixture
async def connect(server, http):
    """connect("alice", "ws") -> a connected client for that user (registered on first use)."""
    opened = []

    async def factory(username: str, protocol: str = "ws", since: int = 0, **options):
        token = await get_token(http, server.base, username, "secret123")
        client = CLIENTS[protocol](http, server.base, token, **options)
        await client.connect(since=since)
        opened.append(client)
        return client

    yield factory
    for client in opened:
        try:
            await client.close()
        except Exception:
            pass
