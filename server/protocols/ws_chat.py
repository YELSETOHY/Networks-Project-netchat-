"""Protocol A: CHAT/1 frames carried in binary WebSocket messages at /ws.

Handshake:  client sends HELLO(token, since[, resume]) as its first frame.
            server answers WELCOME, replays every stored message newer than
            `since` as MSG frames, then sends SYNCED. After that both sides
            exchange frames freely over the same socket.
"""

import asyncio
import contextlib

from aiohttp import WSMsgType, web

from ..appkeys import ACCOUNTS, HUB
from ..hub import ChatError, Hub, Session
from ..storage import Message
from . import chat1

HANDSHAKE_TIMEOUT = 10.0

# asyncio keeps only a weak reference to a task, so hold on to the close tasks
# started by WsSession.shutdown() until they finish.
_closing: set[asyncio.Task] = set()


def ws_frame_overhead(payload_len: int, masked: bool) -> int:
    """Size of the WebSocket frame header around a payload (RFC 6455 section 5.2)."""
    size = 2 if payload_len < 126 else 4 if payload_len < 65536 else 10
    return size + (4 if masked else 0)


def encode_message(message: Message) -> bytes:
    headers = {
        "id": message.id,
        "cid": message.cid,
        "from": message.sender,
        "to": message.to,
        "ts": message.ts,
    }
    return chat1.encode("MSG", headers, message.body)


def encode_event(event: dict) -> tuple[bytes, int]:
    """Turn a hub event into a frame. Also returns how many chat messages it carries."""
    kind = event["type"]
    if kind == "msg":
        return encode_message(event["message"]), 1
    if kind == "ping":
        return chat1.encode("PING", {"ts": event["ts"]}), 0
    if kind == "presence":
        return chat1.encode("PRESENCE", {"user": event["user"], "online": int(event["online"])}), 0
    if kind == "group":
        group = event["group"]
        headers = {"id": group.id, "name": group.name, "members": ",".join(group.members)}
        return chat1.encode("GROUP", headers), 0
    raise ValueError(f"unknown event {kind!r}")


class WsSession(Session):
    protocol = "ws"

    def __init__(self, ws: web.WebSocketResponse, user: str, addr: str | None, hub: Hub):
        super().__init__(user, addr)
        self.ws = ws
        self.hub = hub
        self.queue: asyncio.Queue[tuple[bytes, int]] = asyncio.Queue()
        self.writer: asyncio.Task | None = None

    def deliver(self, event: dict) -> None:
        data, count = encode_event(event)
        self.send(data, count)

    def send(self, data: bytes, message_count: int = 0) -> None:
        if self.closed:
            return
        # Every session has its own queue and writer task, so a phone that
        # stops reading only backs up its own queue, never anyone else's.
        if self.queue.qsize() >= self.hub.config.max_queued_frames:
            self.hub.detach(self, "client too slow")
            return
        self.queue.put_nowait((data, message_count))

    def start_writer(self) -> None:
        self.writer = asyncio.create_task(self._write_loop())

    async def _write_loop(self) -> None:
        metrics = self.hub.metrics
        while True:
            data, count = await self.queue.get()
            try:
                await self.ws.send_bytes(data)
            except (ConnectionError, RuntimeError):
                self.hub.detach(self, "write failed")
                return
            metrics.sent(len(data) + ws_frame_overhead(len(data), masked=False))
            for _ in range(count):
                metrics.message_delivered()

    def shutdown(self) -> None:
        if self.writer is not None:
            self.writer.cancel()
        if not self.ws.closed:
            task = asyncio.create_task(_close_quietly(self.ws))
            _closing.add(task)
            task.add_done_callback(_closing.discard)


async def handle_ws(request: web.Request) -> web.WebSocketResponse:
    hub: Hub = request.app[HUB]
    ws = web.WebSocketResponse(timeout=2.0, compress=False, max_msg_size=256 * 1024)
    await ws.prepare(request)

    session = await _handshake(ws, request, hub)
    if session is None:
        await _close_quietly(ws)
        return ws

    try:
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                data = msg.data
            elif msg.type == WSMsgType.TEXT:
                data = msg.data.encode("utf-8")
            else:
                break
            session.touch()
            hub.metrics.received(len(data) + ws_frame_overhead(len(data), masked=True))
            _handle_data(hub, session, data)
    finally:
        hub.detach(session, "socket closed")
    return ws


async def _handshake(ws: web.WebSocketResponse, request: web.Request, hub: Hub) -> WsSession | None:
    try:
        msg = await ws.receive(timeout=HANDSHAKE_TIMEOUT)
    except asyncio.TimeoutError:
        return None
    if msg.type not in (WSMsgType.BINARY, WSMsgType.TEXT):
        return None
    data = msg.data if msg.type == WSMsgType.BINARY else msg.data.encode("utf-8")
    hub.metrics.received(len(data) + ws_frame_overhead(len(data), masked=True))

    try:
        frames = chat1.decode_all(data)
    except chat1.FrameError:
        frames = []
    if not frames or frames[0].command != "HELLO":
        await _send_now(ws, chat1.encode("ERR", {"code": "bad_handshake"}, "First frame must be HELLO"))
        return None

    hello = frames[0].headers
    user = request.app[ACCOUNTS].user_for(hello.get("token"))
    if user is None:
        await _send_now(ws, chat1.encode("ERR", {"code": "auth"}, "Invalid or expired token"))
        return None

    session = WsSession(ws, user, request.remote, hub)
    since = _to_int(hello.get("since"))

    # Read the backlog and register the session without awaiting in between.
    # Nothing can be stored in that gap, so every message is either in the
    # backlog or arrives later through the hub, never both and never neither.
    backlog = hub.storage.messages_since(user, since)
    session.send(chat1.encode("WELCOME", {"user": user, "sid": session.sid, "proto": chat1.NAME}))
    batch = hub.config.sync_batch
    for start in range(0, len(backlog), batch):
        chunk = backlog[start:start + batch]
        session.send(b"".join(encode_message(m) for m in chunk), len(chunk))
    cursor = backlog[-1].id if backlog else since
    session.send(chat1.encode("SYNCED", {"count": len(backlog), "cursor": cursor}))
    hub.attach(session, replaces=hello.get("resume"))
    session.start_writer()
    return session


def _handle_data(hub: Hub, session: WsSession, data: bytes) -> None:
    try:
        frames = chat1.decode_all(data)
    except chat1.FrameError as exc:
        session.send(chat1.encode("ERR", {"code": "bad_frame"}, str(exc)))
        return
    for frame in frames:
        _dispatch(hub, session, frame)


def _dispatch(hub: Hub, session: WsSession, frame: chat1.Frame) -> None:
    command = frame.command
    if command == "SEND":
        cid = frame.headers.get("cid", "")
        try:
            message = hub.submit(session, cid, frame.headers.get("to", ""), frame.text)
        except UnicodeDecodeError:
            session.send(chat1.encode("ERR", {"code": "bad_utf8", "cid": cid}, "Body is not valid UTF-8"))
            return
        except ChatError as exc:
            session.send(chat1.encode("ERR", {"code": exc.code, "cid": cid}, exc.message))
            return
        session.send(chat1.encode("ACK", {"cid": cid, "id": message.id, "ts": message.ts}))
    elif command == "PONG":
        hub.record_pong(session, frame.headers.get("ts"))
    elif command == "PING":
        session.send(chat1.encode("PONG", {"ts": frame.headers.get("ts", "")}))
    elif command == "BYE":
        hub.detach(session, "client said bye")
    else:
        session.send(chat1.encode("ERR", {"code": "unknown_command"}, f"Unknown command {command}"))


async def _send_now(ws: web.WebSocketResponse, data: bytes) -> None:
    with contextlib.suppress(ConnectionError, RuntimeError):
        await ws.send_bytes(data)


async def _close_quietly(ws: web.WebSocketResponse) -> None:
    with contextlib.suppress(Exception):
        await ws.close()


def _to_int(value, default: int = 0) -> int:
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return default
