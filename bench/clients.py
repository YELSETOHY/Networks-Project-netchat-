"""Minimal Python clients for both chat protocols.

The benchmark uses them to generate load, and the test suite uses them to
check delivery guarantees. Each received message is put on ``inbox`` as
``(perf_counter_time, message_dict)`` so latency can be measured with a single
clock when sender and receiver run in the same process.
"""

import asyncio
import contextlib
import secrets
import time

import aiohttp

from server.protocols import chat1


async def get_token(http: aiohttp.ClientSession, base: str, username: str, password: str) -> str:
    """Register the user, or log in if the name is already taken."""
    async with http.post(f"{base}/api/register", json={"username": username, "password": password}) as res:
        if res.status == 201:
            return (await res.json())["token"]
    async with http.post(f"{base}/api/login", json={"username": username, "password": password}) as res:
        res.raise_for_status()
        return (await res.json())["token"]


class SendError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


class _Client:
    protocol = "?"

    def __init__(self, http: aiohttp.ClientSession, base: str, token: str):
        self.http = http
        self.base = base.rstrip("/")
        self.token = token
        self.inbox: asyncio.Queue[tuple[float, dict]] = asyncio.Queue()
        self.cursor = 0
        self.sid: str | None = None

    def _received(self, message: dict, at: float) -> None:
        self.cursor = max(self.cursor, message["id"])
        self.inbox.put_nowait((at, message))

    async def receive(self, timeout: float = 5.0) -> dict:
        _, message = await asyncio.wait_for(self.inbox.get(), timeout)
        return message

    def drain(self) -> list[dict]:
        items = []
        while not self.inbox.empty():
            items.append(self.inbox.get_nowait()[1])
        return items


class WsClient(_Client):
    protocol = "ws"

    def __init__(self, http, base, token, answer_pings: bool = True):
        super().__init__(http, base, token)
        self.answer_pings = answer_pings
        self.ws: aiohttp.ClientWebSocketResponse | None = None
        self._acks: dict[str, asyncio.Future] = {}
        self._synced = asyncio.Event()
        self._reader: asyncio.Task | None = None

    async def connect(self, since: int | None = None) -> None:
        self._synced.clear()
        self.ws = await self.http.ws_connect(self.base.replace("http", "ws", 1) + "/ws", autoping=True)
        hello = {"token": self.token, "since": self.cursor if since is None else since}
        await self.ws.send_bytes(chat1.encode("HELLO", hello))
        self._reader = asyncio.create_task(self._read())
        await asyncio.wait_for(self._synced.wait(), 10)

    async def _read(self) -> None:
        async for msg in self.ws:
            if msg.type != aiohttp.WSMsgType.BINARY:
                break
            now = time.perf_counter()
            for frame in chat1.decode_all(msg.data):
                self._handle(frame, now)

    def _handle(self, frame: chat1.Frame, now: float) -> None:
        h = frame.headers
        if frame.command == "MSG":
            message = {"id": int(h["id"]), "cid": h["cid"], "from": h["from"], "to": h["to"],
                       "ts": int(h["ts"]), "body": frame.text}
            self._received(message, now)
        elif frame.command == "ACK":
            future = self._acks.pop(h["cid"], None)
            if future and not future.done():
                future.set_result({"cid": h["cid"], "id": int(h["id"]), "ts": int(h["ts"])})
        elif frame.command == "ERR":
            future = self._acks.pop(h.get("cid", ""), None)
            if future and not future.done():
                future.set_exception(SendError(h.get("code", "?"), frame.text))
        elif frame.command == "WELCOME":
            self.sid = h["sid"]
        elif frame.command == "SYNCED":
            self._synced.set()
        elif frame.command == "PING" and self.answer_pings:
            asyncio.create_task(self._send_raw(chat1.encode("PONG", {"ts": h["ts"]})))

    async def _send_raw(self, data: bytes) -> None:
        with contextlib.suppress(ConnectionError, RuntimeError):
            await self.ws.send_bytes(data)

    async def send(self, to: str, body: str, cid: str | None = None) -> dict:
        cid = cid or secrets.token_hex(8)
        future = asyncio.get_running_loop().create_future()
        self._acks[cid] = future
        await self.ws.send_bytes(chat1.encode("SEND", {"cid": cid, "to": to}, body))
        return await asyncio.wait_for(future, 10)

    async def send_nowait(self, to: str, body: str, cid: str) -> asyncio.Future:
        future = asyncio.get_running_loop().create_future()
        self._acks[cid] = future
        await self.ws.send_bytes(chat1.encode("SEND", {"cid": cid, "to": to}, body))
        return future

    async def close(self) -> None:
        if self.ws is not None:
            await self.ws.close()
        if self._reader is not None:
            self._reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reader


class HttpClient(_Client):
    protocol = "http"

    def __init__(self, http, base, token):
        super().__init__(http, base, token)
        self._poller: asyncio.Task | None = None
        self._send_lock = asyncio.Lock()

    async def connect(self, since: int | None = None) -> None:
        body = {"since": self.cursor if since is None else since}
        headers = {"Authorization": f"Bearer {self.token}"}
        async with self.http.post(f"{self.base}/lp/connect", json=body, headers=headers) as res:
            res.raise_for_status()
            data = await res.json()
        self.sid = data["sid"]
        now = time.perf_counter()
        for message in data["messages"]:
            self._received(message, now)
        self._poller = asyncio.create_task(self._poll())

    async def _poll(self) -> None:
        while True:
            url = f"{self.base}/lp/poll?sid={self.sid}&since={self.cursor}"
            async with self.http.get(url) as res:
                if res.status != 200:
                    return
                data = await res.json()
            now = time.perf_counter()
            for message in data["messages"]:
                self._received(message, now)
            for event in data["events"]:
                if event["type"] == "ping":
                    asyncio.create_task(self._post("/lp/pong", {"sid": self.sid, "ts": event["ts"]}))

    async def _post(self, path: str, body: dict) -> tuple[int, dict | None]:
        async with self.http.post(f"{self.base}{path}", json=body) as res:
            data = await res.json() if res.status != 204 else None
            return res.status, data

    async def send(self, to: str, body: str, cid: str | None = None) -> dict:
        cid = cid or secrets.token_hex(8)
        async with self._send_lock:
            status, data = await self._post("/lp/send", {"sid": self.sid, "cid": cid, "to": to, "body": body})
        if status != 200:
            raise SendError(data["error"]["code"], data["error"]["message"])
        return data["ack"]

    async def close(self) -> None:
        if self._poller is not None:
            self._poller.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._poller
        if self.sid:
            with contextlib.suppress(aiohttp.ClientError):
                await self._post("/lp/bye", {"sid": self.sid})


CLIENTS = {"ws": WsClient, "http": HttpClient}
